"""Deals API — direct asyncpg (bypasses SQLAlchemy session issues)."""

from __future__ import annotations

import os
from uuid import UUID
from datetime import date, datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession
import asyncpg

from backend.database import get_session
from backend.core.exceptions import InvalidTransitionError, TransitionBlocked
from backend.models.deal import Deal
from backend.services.compliance_service import ComplianceService
from backend.services.deal_lifecycle_service import (
    DealLifecycleService,
    DealStatus,
)

router = APIRouter(tags=["deals"])

DSN = os.getenv("DATABASE_URL", "postgresql+asyncpg://realtoros:realtoros15!@127.0.0.1:5432/realtoros")
DSN = DSN.replace("+asyncpg", "")


class DealResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    deal_type: str
    status: str
    property_id: str | None
    title: str
    description: str | None
    price: float | None
    price_currency: str | None
    commission: float | None
    commission_percent: float | None
    deposit_amount: float | None
    start_date: str | None
    end_date: str | None
    closing_date: str | None
    source: str | None
    notes: str | None
    created_by: str | None
    organization_id: str | None
    created_at: str | None
    updated_at: str | None


@router.get("", response_model=list[DealResponse])
async def list_deals(page: int = 1, page_size: int = 50):
    conn = await asyncpg.connect(DSN)
    try:
        offset = (page - 1) * page_size
        rows = await conn.fetch(
            "SELECT * FROM deals WHERE deleted_at IS NULL ORDER BY created_at DESC LIMIT $1 OFFSET $2",
            page_size, offset
        )
        return [_deal(r) for r in rows]
    finally:
        await conn.close()


@router.get("/{deal_id}", response_model=DealResponse)
async def get_deal(deal_id: UUID):
    conn = await asyncpg.connect(DSN)
    try:
        r = await conn.fetchrow(
            "SELECT * FROM deals WHERE id=$1 AND deleted_at IS NULL",
            str(deal_id)
        )
        if not r:
            raise HTTPException(status_code=404, detail="Deal not found")
        return _deal(r)
    finally:
        await conn.close()


def _deal(r) -> DealResponse:
    return DealResponse(
        id=str(r["id"]),
        deal_type=r["deal_type"],
        status=r["status"],
        property_id=str(r["property_id"]) if r.get("property_id") else None,
        title=r["title"],
        description=r.get("description"),
        price=float(r["price"]) if r.get("price") else None,
        price_currency=r.get("price_currency"),
        commission=float(r["commission"]) if r.get("commission") else None,
        commission_percent=float(r["commission_percent"]) if r.get("commission_percent") else None,
        deposit_amount=float(r["deposit_amount"]) if r.get("deposit_amount") else None,
        start_date=r["start_date"].isoformat() if r.get("start_date") else None,
        end_date=r["end_date"].isoformat() if r.get("end_date") else None,
        closing_date=r["closing_date"].isoformat() if r.get("closing_date") else None,
        source=r.get("source"),
        notes=r.get("notes"),
        created_by=str(r["created_by"]) if r.get("created_by") else None,
        organization_id=str(r["organization_id"]) if r.get("organization_id") else None,
        created_at=r["created_at"].isoformat() if r.get("created_at") else None,
        updated_at=r["updated_at"].isoformat() if r.get("updated_at") else None,
    )


# ═══════════════════════════════════════════════════════════════════
# Status Transition (PATCH /deals/{deal_id}/status) — ADR-042
# ═══════════════════════════════════════════════════════════════════


class StatusTransitionRequest(BaseModel):
    """Request body for advancing a deal through the lifecycle state machine."""

    status: str  # Target DealStatus value
    actor: str = "api"
    reason: str = ""


class StatusTransitionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    status: str
    lifecycle_stage: str
    allowed_next: list[str]


@router.patch(
    "/{deal_id}/status",
    response_model=StatusTransitionResponse,
    status_code=200,
)
async def advance_deal_status(
    deal_id: UUID,
    body: StatusTransitionRequest,
    session: AsyncSession = Depends(get_session),
):
    """Advance a deal to the next status via the lifecycle state machine.

    Uses DealLifecycleService.transition() — the canonical source of truth
    for allowed transitions per ADR-042.

    Returns the updated deal with the list of allowed next statuses.
    """
    deal = await session.get(Deal, deal_id)
    if deal is None:
        raise HTTPException(status_code=404, detail=f"Deal {deal_id} not found")

    lifecycle = DealLifecycleService(session)
    compliance = ComplianceService(session)

    # Compliance Gate (B3 Phase 4): pre-transition checks
    result = await compliance.check_transition(deal, body.status)
    if not result.is_allowed:
        raise HTTPException(
            status_code=422,
            detail={
                "error": "TRANSITION_BLOCKED",
                "message": f"Transition blocked: {'; '.join(result.reasons)}",
                "details": {
                    "reasons": result.reasons,
                    "current": deal.status,
                    "target": body.status,
                    "requires_documents": result.requires_documents,
                    "requires_checkpoints": result.requires_checkpoints,
                },
            },
        )

    try:
        await lifecycle.transition(
            deal,
            body.status,
            actor=body.actor,
            reason=body.reason,
        )
    except InvalidTransitionError as exc:
        raise HTTPException(
            status_code=422,
            detail=exc.to_dict(),
        )

    await session.commit()

    return StatusTransitionResponse(
        id=str(deal.id),
        status=deal.status,
        lifecycle_stage=deal.lifecycle_stage,
        allowed_next=lifecycle.allowed_transitions(deal),
    )
