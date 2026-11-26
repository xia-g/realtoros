"""Ledger API routes for Phase 3."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query

from backend.accounting.db.pool import get_pool
from backend.accounting.ledger.chart.accounts import ACCOUNTS
from backend.accounting.ledger.reversal import reverse_entry
from backend.accounting.ledger.period import close_period, lock_period, open_period
from backend.accounting.ledger.replay import recalculate as posting_replay
from backend.accounting.ledger.posting.engine import PostingEngine
from backend.api.tenant_accounting import (
    AccountingTenant,
    get_accounting_company_id,
    get_accounting_tenant,
    reject_foreign_company,
)

router = APIRouter(
    prefix="/ledger",
    tags=["Ledger"],
    dependencies=[Depends(get_accounting_tenant)],
)


@router.get("/accounts")
async def list_accounts():
    """List chart of accounts."""
    return {"accounts": [{"code": a.code, "name": a.name, "type": a.acct_type} for a in ACCOUNTS]}


@router.post("/post")
async def post_decision(body: dict, tenant: AccountingTenant = Depends(get_accounting_tenant)):
    """Post a single decision to the ledger (tenant-resolved, ownership-checked)."""
    decision_id = body.get("decision_id")
    if not decision_id:
        raise HTTPException(status_code=400, detail="decision_id required")

    # The company is the authenticated tenant's company. A client-supplied value
    # may only narrow an already-authorised scope.
    reject_foreign_company(body.get("company_id"), tenant.company_id)
    company_id = tenant.company_id

    pool = await get_pool()
    async with pool.acquire() as conn:
        owned = await conn.fetchval(
            """SELECT 1 FROM accounting.accounting_decision d
                 JOIN accounting.accounting_event e ON e.id = d.event_id
                WHERE d.id = $1 AND e.company_id = $2""",
            decision_id,
            company_id,
        )
    if not owned:
        # Foreign or unknown decision: never post, never disclose existence.
        raise HTTPException(status_code=404, detail="Decision not found")

    rules_version = body.get("posting_rules_version", "2026.06.15")
    engine = PostingEngine()
    await engine.seed_chart()

    try:
        result = await engine.evaluate(decision_id, rules_version, company_id)
        return {
            "batch_id": result.batch_id,
            "entry_id": result.entry_id,
            "posting_hash": result.posting_hash,
            "lines": result.lines,
            "total_debit": result.total_debit,
            "total_credit": result.total_credit,
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/entries")
async def list_entries(
    company_id: str = Depends(get_accounting_company_id),
    period_id: str | None = None,
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
):
    """List ledger entries."""
    pool = await get_pool()
    async with pool.acquire() as conn:
        where = ["company_id = $1"]
        params = [company_id]
        idx = 2
        if period_id:
            where.append(f"period_id = ${idx}")
            params.append(period_id)
            idx += 1

        w = " AND ".join(where)
        total = await conn.fetchval(f"SELECT count(*) FROM accounting.ledger_entry WHERE {w}", *params)
        rows = await conn.fetch(
            f"""SELECT id, batch_id, company_id, period_id, entry_date, description,
                      is_reversal, reversed_entry_id, posting_hash, created_by, trace_id, created_at
               FROM accounting.ledger_entry WHERE {w}
               ORDER BY created_at DESC LIMIT ${idx} OFFSET ${idx+1}""",
            *params, limit, offset,
        )
        return {"total": total, "items": [dict(r) for r in rows]}


@router.get("/entries/{entry_id}")
async def get_entry(entry_id: str, company_id: str = Depends(get_accounting_company_id)):
    """Get ledger entry with its lines (tenant-scoped)."""
    pool = await get_pool()
    async with pool.acquire() as conn:
        entry = await conn.fetchrow(
            "SELECT * FROM accounting.ledger_entry WHERE id = $1 AND company_id = $2",
            entry_id,
            company_id,
        )
        if not entry:
            raise HTTPException(status_code=404, detail="Entry not found")

        lines = await conn.fetch(
            "SELECT * FROM accounting.ledger_line WHERE entry_id = $1",
            entry_id,
        )
        return {"entry": dict(entry), "lines": [dict(l) for l in lines]}


@router.post("/reverse")
async def reverse(body: dict, company_id: str = Depends(get_accounting_company_id)):
    """Reverse a ledger entry (tenant-scoped)."""
    entry_id = body.get("entry_id")
    reason = body.get("reason", "manual reversal")
    if not entry_id:
        raise HTTPException(status_code=400, detail="entry_id required")

    pool = await get_pool()
    async with pool.acquire() as conn:
        owned = await conn.fetchval(
            "SELECT 1 FROM accounting.ledger_entry WHERE id = $1 AND company_id = $2",
            entry_id,
            company_id,
        )
    if not owned:
        raise HTTPException(status_code=404, detail="Entry not found")
    try:
        result = await reverse_entry(entry_id, reason)
        return result
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/period/{period_id}/close")
async def period_close(period_id: str, company_id: str = Depends(get_accounting_company_id)):
    """Close a period (tenant-scoped)."""
    pool = await get_pool()
    async with pool.acquire() as conn:
        owned = await conn.fetchval(
            "SELECT 1 FROM accounting.tax_period WHERE id = $1 AND company_id = $2",
            period_id,
            company_id,
        )
    if not owned:
        raise HTTPException(status_code=404, detail="Period not found")
    ok = await close_period(period_id)
    if not ok:
        raise HTTPException(status_code=400, detail="Period not found or already closed")
    return {"status": "closed", "period_id": period_id}


@router.post("/period/{period_id}/open")
async def period_open(period_id: str, company_id: str = Depends(get_accounting_company_id)):
    """Open a period (tenant-scoped)."""
    pool = await get_pool()
    async with pool.acquire() as conn:
        owned = await conn.fetchval(
            "SELECT 1 FROM accounting.tax_period WHERE id = $1 AND company_id = $2",
            period_id,
            company_id,
        )
    if not owned:
        raise HTTPException(status_code=404, detail="Period not found")
    ok = await open_period(period_id)
    if not ok:
        raise HTTPException(status_code=400, detail="Period not found or already open")
    return {"status": "open", "period_id": period_id}


@router.post("/replay")
async def replay(body: dict, tenant: AccountingTenant = Depends(get_accounting_tenant)):
    """Recalculate a posting for a replayed decision (tenant-scoped)."""
    decision_id = body.get("decision_id")
    if not decision_id:
        raise HTTPException(status_code=400, detail="decision_id required")

    reject_foreign_company(body.get("company_id"), tenant.company_id)
    company_id = tenant.company_id

    pool = await get_pool()
    async with pool.acquire() as conn:
        owned = await conn.fetchval(
            """SELECT 1 FROM accounting.accounting_decision d
                 JOIN accounting.accounting_event e ON e.id = d.event_id
                WHERE d.id = $1 AND e.company_id = $2""",
            decision_id,
            company_id,
        )
    if not owned:
        raise HTTPException(status_code=404, detail="Decision not found")

    rules_version = body.get("posting_rules_version", "2026.06.15")
    try:
        result = await posting_replay(decision_id, rules_version, company_id)
        return {
            "new_batch_id": result.new_batch_id,
            "new_entry_id": result.new_entry_id,
            "old_entry_id": result.old_entry_id,
            "is_delta": result.is_delta,
            "delta_amount": result.delta_amount,
            "diff": result.diff,
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
