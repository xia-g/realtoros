"""Canonical Deal Create API — ``POST /api/v1/deals`` for ``backend.main:app``.

This is the production deal-create entry point (work item
``p0-6-g-canonical-deal-create-api``). It writes ``app.deals`` only, through the
canonical ``DealApplicationService``; the legacy ``public.deals`` router in
``backend.app:create_app`` is never mounted here.

Trust boundary: ``tenant_id`` is resolved from the authenticated user's active
organization, ``lead_agent_id`` defaults to that user's id, and the client can
never supply either. Stage stays ``INITIATION`` — creating a deal is not a
lifecycle transition, and no transition is approved yet.
"""
from __future__ import annotations

from decimal import Decimal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.api.dependencies import TenantContext, get_active_tenant_context, get_session
from backend.domains.deal.application.deal_service import DealApplicationService
from backend.domains.deal.models import Deal
from backend.platform.database.postgres_repository import create_repository
from backend.platform.database.postgres_uow import PostgresUnitOfWork
from backend.platform.errors.base import DomainInvariantError
from backend.platform.session.context import TenantContext as PlatformTenantContext

router = APIRouter(prefix="/deals", tags=["Deals (canonical)"])

# Org roles (role_registry.V1_ROLE_CODES) allowed to create a deal for their
# organization. A viewer is read-only.
DEAL_CREATE_ROLES: frozenset[str] = frozenset({"admin", "manager", "agent"})


class CanonicalDealCreateRequest(BaseModel):
    """Fields the caller may set. Everything else is derived server-side."""

    model_config = ConfigDict(extra="forbid")

    deal_number: str = Field(min_length=1, max_length=100)
    property_id: UUID
    transaction_price: Decimal = Field(gt=0, max_digits=18, decimal_places=2)
    lead_agent_id: UUID | None = None


class CanonicalDealResponse(BaseModel):
    """The canonical ``app.deals`` projection of a freshly created deal."""

    model_config = ConfigDict(from_attributes=True)

    deal_id: UUID
    tenant_id: UUID
    deal_number: str
    deal_stage: str
    property_id: UUID
    lead_agent_id: UUID
    transaction_price: Decimal
    version: int


async def _resolve_tenant_id(session: AsyncSession, organization_id: UUID) -> UUID:
    """Map the active organization to its tenant; the pair is not always equal."""
    row = (
        await session.execute(
            text(
                "SELECT tenant_id FROM app.organizations "
                "WHERE organization_id = :oid AND deleted_at IS NULL"
            ),
            {"oid": str(organization_id)},
        )
    ).one_or_none()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error": {"code": "ORGANIZATION_NOT_FOUND", "message": "Active organization not found."}},
        )
    return row.tenant_id


async def _assert_property_owned(session: AsyncSession, tenant_id: UUID, property_id: UUID) -> None:
    """A deal may only reference a live property of the caller's own tenant.

    Another tenant's property answers 404, not 403, so the endpoint does not
    confirm that the id exists elsewhere.
    """
    owned = (
        await session.execute(
            text(
                "SELECT 1 FROM app.properties "
                "WHERE property_id = :pid AND tenant_id = :tid AND deleted_at IS NULL"
            ),
            {"pid": str(property_id), "tid": str(tenant_id)},
        )
    ).first()
    if owned is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error": {"code": "PROPERTY_NOT_FOUND", "message": "Property not found."}},
        )


@router.post(
    "",
    response_model=CanonicalDealResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a deal (canonical app.deals)",
)
async def create_canonical_deal(
    req: CanonicalDealCreateRequest,
    ctx: TenantContext = Depends(get_active_tenant_context),
    session: AsyncSession = Depends(get_session),
) -> CanonicalDealResponse:
    if ctx.role_code not in DEAL_CREATE_ROLES:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "error": {
                    "code": "FORBIDDEN",
                    "message": f"Role '{ctx.role_code}' may not create deals.",
                }
            },
        )

    tenant_id = await _resolve_tenant_id(session, ctx.organization_id)
    await _assert_property_owned(session, tenant_id, req.property_id)

    if req.lead_agent_id is not None and req.lead_agent_id not in (ctx.user_id,):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "error": {
                    "code": "FORBIDDEN",
                    "message": "lead_agent_id is assigned from the trusted context; "
                    "a caller may only name themselves.",
                }
            },
        )

    tenant_ctx = PlatformTenantContext(tenant_id=tenant_id, user_id=ctx.user_id, actor_type="USER")
    deal_repo = create_repository(session, Deal, actor_id=ctx.user_id)

    async with PostgresUnitOfWork.from_session(
        session, tenant_id=tenant_id, user_id=ctx.user_id, actor_type="USER"
    ) as uow:
        service = DealApplicationService(deal_repo, uow)
        try:
            deal = await service.create_deal(
                tenant_ctx,
                deal_number=req.deal_number,
                transaction_price=req.transaction_price,
                property_id=req.property_id,
                lead_agent_id=req.lead_agent_id,
            )
        except DomainInvariantError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={"error": {"code": "DEAL_VALIDATION_ERROR", "message": str(exc)}},
            ) from exc

    return CanonicalDealResponse(
        deal_id=deal.id,
        tenant_id=deal.tenant_id,
        deal_number=deal.deal_number,
        deal_stage=deal.deal_stage,
        property_id=deal.property_id,
        lead_agent_id=deal.lead_agent_id,
        transaction_price=deal.transaction_price,
        version=deal.version,
    )
