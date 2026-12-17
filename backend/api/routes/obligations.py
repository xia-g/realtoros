"""Obligations & calendar — payment due dates, tax deadlines, compliance dates.

Schema: public.obligations
Tracks: payment type, amount, due date, status, linked document/event/company.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from backend.accounting.db.pool import get_pool
from backend.api.dependencies import TenantContext, get_active_tenant_context
from backend.api.tenant_accounting import resolve_accounting_companies

router = APIRouter(prefix="/obligations", tags=["Obligations"])


async def _org_company_ids(tenant: TenantContext) -> list[str]:
    """Все компании организации; пусто → компания не привязана (fail closed)."""
    mappings = await resolve_accounting_companies(tenant.organization_id)
    if not mappings:
        raise HTTPException(status_code=403, detail="ACCOUNTING_TENANT_UNMAPPED")
    return [cid for cid, _ in mappings]

OBLIGATION_TYPES = [
    "vat_payable",        # НДС к уплате
    "vat_deduction",      # НДС к вычету
    "tax_usn",            # УСН налог
    "tax_property",       # Налог на имущество
    "tax_land",           # Земельный налог
    "insurance",          # Страховые взносы
    "salary_tax",         # НДФЛ
    "loan_payment",       # Платеж по кредиту
    "rent",               # Аренда
    "utility",            # Коммунальные
    "counterparty",       # Контрагенту
    "other",              # Прочее
]


@router.get("")
async def list_obligations(
    company_id: str | None = None,
    status: str | None = None,
    obligation_type: str | None = None,
    deal_id: str | None = None,
    limit: int = 50,
    tenant: TenantContext = Depends(get_active_tenant_context),
):
    """List obligations with optional filters (scoped to the caller's organization)."""
    allowed = await _org_company_ids(tenant)
    if company_id and company_id not in allowed:
        raise HTTPException(status_code=403, detail="TENANT_COMPANY_MISMATCH")
    pool = await get_pool()
    async with pool.acquire() as conn:
        where = ["o.company_id = ANY($1::uuid[])"]
        params: list[Any] = [[uuid.UUID(c) for c in allowed]]
        idx = 2

        if company_id:
            where.append(f"o.company_id = ${idx}")
            params.append(company_id)
            idx += 1
        if status:
            where.append(f"o.status = ${idx}")
            params.append(status)
            idx += 1
        if obligation_type:
            where.append(f"o.obligation_type = ${idx}")
            params.append(obligation_type)
            idx += 1
        # Обязанности одной сделки: карточка сделки ссылается сюда, поэтому фильтр
        # нужен и по прямой привязке (linked_entity), и по документам сделки.
        if deal_id:
            where.append(
                f"(o.linked_entity_type = 'deal' AND o.linked_entity_id = ${idx}::uuid"
                f" OR o.document_id IN (SELECT document_id FROM app.documents WHERE deal_id = ${idx}::uuid))"
            )
            params.append(deal_id)
            idx += 1

        query = f"""
            SELECT o.*, c.name as company_name
            FROM public.obligations o
            JOIN public.companies c ON c.id = o.company_id
            WHERE {' AND '.join(where)}
            ORDER BY o.due_date ASC, o.created_at DESC
            LIMIT ${idx}
        """
        params.append(limit)

        rows = await conn.fetch(query, *params)
        return [dict(r) for r in rows]


@router.post("")
async def create_obligation(body: dict, tenant: TenantContext = Depends(get_active_tenant_context)):
    """Create a new obligation in the caller's organization."""
    required = ["company_id", "obligation_type", "title", "amount", "due_date"]
    for field in required:
        if field not in body:
            raise HTTPException(400, f"Missing required field: {field}")
    allowed = await _org_company_ids(tenant)
    if body["company_id"] not in allowed:
        raise HTTPException(status_code=403, detail="TENANT_COMPANY_MISMATCH")

    pool = await get_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """INSERT INTO public.obligations
               (company_id, obligation_type, title, description, amount, due_date,
                linked_entity_type, linked_entity_id, recurrence, reminder_days, notes)
               VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11)
               RETURNING *""",
            body["company_id"],
            body["obligation_type"],
            body["title"],
            body.get("description", ""),
            body["amount"],
            body["due_date"],
            body.get("linked_entity_type"),
            body.get("linked_entity_id"),
            body.get("recurrence", "one_time"),
            body.get("reminder_days", 7),
            body.get("notes", ""),
        )
        return dict(row)


@router.patch("/{obligation_id}")
async def update_obligation(obligation_id: str, body: dict, tenant: TenantContext = Depends(get_active_tenant_context)):
    """Update obligation status, amount, dates."""
    allowed = await _org_company_ids(tenant)
    pool = await get_pool()
    async with pool.acquire() as conn:
        owned = await conn.fetchrow(
            "SELECT company_id FROM public.obligations WHERE id = $1", obligation_id
        )
        if not owned or str(owned["company_id"]) not in allowed:
            raise HTTPException(404, "Obligation not found")
        # Build SET clause from provided fields
        setters: list[str] = []
        params: list[Any] = []
        idx = 1

        for field in ("status", "paid_amount", "paid_date", "title", "description",
                       "amount", "due_date", "notes", "reminder_days"):
            if field in body:
                setters.append(f"{field} = ${idx}")
                params.append(body[field])
                idx += 1

        if not setters:
            raise HTTPException(400, "No fields to update")

        setters.append("updated_at = now()")
        params.append(obligation_id)

        row = await conn.fetchrow(
            f"UPDATE public.obligations SET {', '.join(setters)} WHERE id = ${idx} RETURNING *",
            *params,
        )
        if not row:
            raise HTTPException(404, "Obligation not found")
        return dict(row)


@router.get("/overdue")
async def overdue_obligations(days: int = 30, tenant: TenantContext = Depends(get_active_tenant_context)):
    """Upcoming and overdue obligations across all companies of the organization."""
    allowed = await _org_company_ids(tenant)
    pool = await get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """SELECT o.*, c.name as company_name,
                      CASE
                          WHEN o.due_date < CURRENT_DATE AND o.status = 'pending' THEN 'overdue'
                          WHEN o.due_date <= CURRENT_DATE + $1::integer AND o.status = 'pending' THEN 'upcoming'
                          ELSE o.status
                      END as calendar_status
               FROM public.obligations o
               JOIN public.companies c ON c.id = o.company_id
               WHERE o.company_id = ANY($2::uuid[])
                 AND o.status IN ('pending', 'overdue')
                 AND o.due_date <= CURRENT_DATE + $1::integer
               ORDER BY o.due_date ASC
            """,
            days,
            [uuid.UUID(c) for c in allowed],
        )
        return [dict(r) for r in rows]


@router.delete("/{obligation_id}", status_code=204)
async def delete_obligation(obligation_id: str, tenant: TenantContext = Depends(get_active_tenant_context)):
    """Delete an obligation from the caller's organization."""
    allowed = await _org_company_ids(tenant)
    pool = await get_pool()
    async with pool.acquire() as conn:
        result = await conn.execute(
            "DELETE FROM public.obligations WHERE id = $1 AND company_id = ANY($2::uuid[])",
            obligation_id,
            [uuid.UUID(c) for c in allowed],
        )
        if result == "DELETE 0":
            raise HTTPException(404, "Obligation not found")


@router.get("/types")
async def obligation_types():
    """List available obligation types."""
    return OBLIGATION_TYPES
