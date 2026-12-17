"""Canonical accounting reports built on app.ledger_entries / app.posting_legs.

The bank-statement cycle posts into the canonical ledger; these reports read
that ledger directly and do not depend on the legacy ``accounting.*`` schema.
"""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import text

from backend.api.dependencies import (
    TenantContext,
    get_active_tenant_context,
    require_tenant_id,
)
from sqlalchemy.ext.asyncio import AsyncSession

from backend.api.deals import get_bound_deal_session

router = APIRouter(prefix="/reports", tags=["Reports"])


@router.get("/turnover-balance")
async def turnover_balance(
    date_from: date = Query(..., description="Начало периода"),
    date_to: date = Query(..., description="Конец периода"),
    session: AsyncSession = Depends(get_bound_deal_session),
    tenant: TenantContext = Depends(get_active_tenant_context),
):
    """Оборотно-сальдовая ведомость организации по канонической главной книге."""
    if date_to < date_from:
        raise HTTPException(status_code=422, detail="DATE_TO_BEFORE_DATE_FROM")
    tenant_id = str(require_tenant_id(tenant))
    rows = (
        await session.execute(
            text(
                """SELECT leg.account_code,
                          COALESCE(c.name_ru, '') AS name_ru,
                          COALESCE(SUM(CASE WHEN le.entry_date < :date_from THEN
                              CASE WHEN UPPER(leg.direction) = 'DEBIT' THEN leg.amount
                                   ELSE -leg.amount END END), 0) AS opening,
                          COALESCE(SUM(CASE WHEN le.entry_date BETWEEN :date_from AND :date_to
                                             AND UPPER(leg.direction) = 'DEBIT' THEN leg.amount END), 0) AS debit_turnover,
                          COALESCE(SUM(CASE WHEN le.entry_date BETWEEN :date_from AND :date_to
                                             AND UPPER(leg.direction) = 'CREDIT' THEN leg.amount END), 0) AS credit_turnover
                   FROM app.posting_legs leg
                   JOIN app.ledger_entries le ON le.ledger_entry_id = leg.ledger_entry_id
                   LEFT JOIN app.chart_of_accounts c
                          ON c.tenant_id = leg.tenant_id AND c.account_code = leg.account_code
                         AND c.deleted_at IS NULL
                   WHERE leg.tenant_id = CAST(:tenant_id AS uuid)
                     AND le.entry_date <= :date_to
                   GROUP BY leg.account_code, c.name_ru
                   ORDER BY leg.account_code"""
            ),
            {"tenant_id": tenant_id, "date_from": date_from, "date_to": date_to},
        )
    ).mappings().all()
    items = []
    total_debit = 0.0
    total_credit = 0.0
    for row in rows:
        opening = float(row["opening"])
        debit = float(row["debit_turnover"])
        credit = float(row["credit_turnover"])
        total_debit += debit
        total_credit += credit
        items.append(
            {
                "account_code": row["account_code"],
                "name_ru": row["name_ru"],
                "opening_balance": opening,
                "debit_turnover": debit,
                "credit_turnover": credit,
                "closing_balance": opening + debit - credit,
            }
        )
    return {
        "date_from": str(date_from),
        "date_to": str(date_to),
        "rows": items,
        "totals": {
            "debit_turnover": total_debit,
            "credit_turnover": total_credit,
            "balanced": abs(total_debit - total_credit) < 0.01,
        },
    }
