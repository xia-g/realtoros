"""Tax projection reports built from active payment tax assessments (ADR-060 rev.2)."""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.api.dependencies import (
    TenantContext,
    get_active_tenant_context,
    require_tenant_id,
)
from backend.api.deals import get_bound_deal_session
from backend.application.payment_domain.projection import TaxProjection

router = APIRouter(prefix="/reports", tags=["Reports"])


@router.get("/tax-summary")
async def tax_summary(
    date_from: date = Query(..., description="Начало периода"),
    date_to: date = Query(..., description="Конец периода"),
    session: AsyncSession = Depends(get_bound_deal_session),
    tenant: TenantContext = Depends(get_active_tenant_context),
):
    """Налоговая сводка (УСН) из активных квалификаций платёжного домена."""
    if date_to < date_from:
        raise HTTPException(status_code=422, detail="DATE_TO_BEFORE_DATE_FROM")
    tenant_id = require_tenant_id(tenant)
    summary = await TaxProjection(session).tax_summary(
        tenant_id, date_from=date_from, date_to=date_to
    )
    pending = (
        await session.execute(
            text(
                """SELECT COUNT(*) FROM app.payment_tax_assessments a
                   JOIN app.deal_payments p ON p.payment_id = a.payment_id
                   WHERE a.tenant_id = CAST(:tenant_id AS uuid)
                     AND a.status = 'active'
                     AND p.recording_state = 'classified'
                     AND a.tax_treatment = 'pending_confirmation'"""
            ),
            {"tenant_id": str(tenant_id)},
        )
    ).scalar()
    return {
        "date_from": str(date_from),
        "date_to": str(date_to),
        "income": str(summary["income"]),
        "refunds": str(summary["refunds"]),
        "expense": str(summary["expense"]),
        "usn_tax_base": str(summary["usn_tax_base"]),
        "excluded": str(summary["excluded"]),
        "pending_confirmation_count": int(pending or 0),
    }
