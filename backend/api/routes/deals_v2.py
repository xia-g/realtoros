"""Canonical Deal Create API — ``POST /api/v1/deals`` for ``backend.main:app``.

This is the production deal-create entry point (work item
``p0-6-g-canonical-deal-create-api``). It writes ``app.deals`` only, through the
canonical ``DealApplicationService``; the legacy ``public.deals`` router in
``backend.app:create_app`` is never mounted here.

Request contract is the frozen DDL, not the transport's convenience:

- ``deal_number``  — ``VARCHAR(64)``;
- ``transaction_price`` — ``NUMERIC(15, 2)`` with ``ck_deals_price`` (> 0).

Tenant ordering (P0.6-G defect 1). ``app.organizations`` is RLS-protected
(``tenant_id = app.require_tenant_id()``), so a read before the tenant GUC is
bound silently returns zero rows and turns every create into a 404. The signed
``tid`` claim therefore binds the transaction GUC *first*; the organization row
is then read **inside** that tenant scope and must actually belong to it. The
``tenant_id`` used for the write comes from that row, never from the body.

Idempotency (P0.6-G defect 3). ``(tenant_id, deal_number)`` is unique
(``uq_deals_tenant_number``). A repeated POST with the same business key and the
same payload returns the existing deal with 200 (replay of an already-committed
create); the same key with a different payload answers 409
``DEAL_NUMBER_CONFLICT``. The conflict is never masked or silently merged.

``lead_agent_id`` (Phase A, ``deals.assign_lead_agent``). A caller may name only
themselves unless their canonical membership role — ``public.organization_members.role_code``
— is ``admin``, the only canonical role code the owner ratified for this
permission (ADR-P0.6-G-002; the canonical role vocabulary has no ``owner``). The
named agent must be an active member of
the caller's own organization; anything else answers 403/404. This permission
covers assigning ``lead_agent_id`` only; it grants no general deal mutation.

Stage stays ``INITIATION`` — creating a deal is not a lifecycle transition, and
no transition is approved yet.
"""
from __future__ import annotations

from decimal import Decimal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.api.dependencies import (
    TenantContext,
    get_active_tenant_context,
    get_session,
    require_tenant_id,
)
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

# Phase A ``deals.assign_lead_agent``: canonical role codes that may name
# another agent. ``admin`` is the canonical code for the owner-approved ADMIN
# row; OWNER has no canonical code in public.organization_members and no new
# code is created (ADR-P0.6-G-002).
LEAD_AGENT_ASSIGNMENT_ROLES: frozenset[str] = frozenset({"admin"})

# app.deals.deal_number VARCHAR(64)
DEAL_NUMBER_MAX_LENGTH = 64


class CanonicalDealCreateRequest(BaseModel):
    """Fields the caller may set. Everything else is derived server-side."""

    model_config = ConfigDict(extra="forbid")

    deal_number: str = Field(min_length=1, max_length=DEAL_NUMBER_MAX_LENGTH)
    property_id: UUID
    # app.deals.transaction_price NUMERIC(15, 2)
    transaction_price: Decimal = Field(gt=0, max_digits=15, decimal_places=2)
    lead_agent_id: UUID | None = None


class CanonicalDealResponse(BaseModel):
    """The canonical ``app.deals`` projection of a deal create."""

    model_config = ConfigDict(from_attributes=True)

    deal_id: UUID
    tenant_id: UUID
    deal_number: str
    deal_stage: str
    property_id: UUID
    lead_agent_id: UUID
    transaction_price: Decimal
    version: int


def _not_found(code: str, message: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail={"error": {"code": code, "message": message}},
    )


def _conflict(deal_id: UUID | None = None) -> HTTPException:
    detail: dict = {
        "error": {
            "code": "DEAL_NUMBER_CONFLICT",
            "message": "deal_number already exists for this tenant with a different payload.",
        }
    }
    if deal_id is not None:
        detail["error"]["deal_id"] = str(deal_id)
    return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=detail)


async def _bind_trusted_tenant(session: AsyncSession, tenant_id: UUID, user_id: UUID) -> None:
    """Bind the transaction-local tenant GUC from the verified claim and actor.

    Must run before any RLS-protected read (``app.organizations``,
    ``app.properties``, ``app.deals``).
    """
    await session.execute(
        text("SELECT app.bind_session(:t, :u, 'USER', NULL)"),
        {"t": str(tenant_id), "u": str(user_id)},
    )


async def _resolve_tenant_id(
    session: AsyncSession, organization_id: UUID, claimed_tenant_id: UUID
) -> UUID:
    """Map the active organization to its tenant inside the claimed tenant scope.

    The pair is not always equal, so both predicates are applied: RLS already
    filters by tenant, and the explicit predicate keeps the rule readable
    (and keeps it true on a BYPASSRLS session). An organization outside the
    caller's tenant answers 404, never 403.
    """
    row = (
        await session.execute(
            text(
                "SELECT tenant_id FROM app.organizations "
                "WHERE organization_id = :oid AND tenant_id = :tid AND deleted_at IS NULL"
            ),
            {"oid": str(organization_id), "tid": str(claimed_tenant_id)},
        )
    ).one_or_none()
    if row is None:
        raise _not_found("ORGANIZATION_NOT_FOUND", "Active organization not found.")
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
        raise _not_found("PROPERTY_NOT_FOUND", "Property not found.")


async def _assert_lead_agent_assignable(
    session: AsyncSession, organization_id: UUID, target_user_id: UUID
) -> None:
    """The named lead agent must be an active member of the same organization.

    Membership is read from the canonical ``public.organization_members`` for the
    caller's own organization, so a user of another organization or tenant is
    indistinguishable from a non-existent one (404).
    """
    member = (
        await session.execute(
            text(
                "SELECT 1 FROM public.organization_members "
                "WHERE organization_id = :oid AND user_id = :uid AND status = 'active'"
            ),
            {"oid": str(organization_id), "uid": str(target_user_id)},
        )
    ).first()
    if member is None:
        raise _not_found("LEAD_AGENT_NOT_FOUND", "Lead agent is not an active member of this organization.")


async def _find_deal_by_number(
    session: AsyncSession, tenant_id: UUID, deal_number: str
) -> dict | None:
    """Read the deal owning a business key, with the columns a replay compares."""
    row = (
        await session.execute(
            text(
                "SELECT deal_id, tenant_id, deal_number, deal_stage, property_id, lead_agent_id, "
                "transaction_price, version "
                "FROM app.deals "
                "WHERE tenant_id = :tid AND deal_number = :num AND deleted_at IS NULL"
            ),
            {"tid": str(tenant_id), "num": deal_number},
        )
    ).mappings().one_or_none()
    return dict(row) if row is not None else None


def _same_create(existing: dict, req: CanonicalDealCreateRequest, lead_agent_id: UUID) -> bool:
    """True when a repeated POST repeats the same create, not a different one."""
    return (
        existing["property_id"] == req.property_id
        and existing["lead_agent_id"] == lead_agent_id
        and Decimal(existing["transaction_price"]) == req.transaction_price
    )


def _row_to_response(existing: dict) -> CanonicalDealResponse:
    return CanonicalDealResponse(
        deal_id=existing["deal_id"],
        tenant_id=existing["tenant_id"],
        deal_number=existing["deal_number"],
        deal_stage=existing["deal_stage"],
        property_id=existing["property_id"],
        lead_agent_id=existing["lead_agent_id"],
        transaction_price=existing["transaction_price"],
        version=existing["version"],
    )


@router.post(
    "",
    response_model=CanonicalDealResponse,
    status_code=status.HTTP_201_CREATED,
    responses={200: {"description": "Idempotent replay of an existing deal"}, 409: {"description": "deal_number conflict"}},
    summary="Create a deal (canonical app.deals)",
)
async def create_canonical_deal(
    req: CanonicalDealCreateRequest,
    response: Response,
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

    claimed_tenant_id = require_tenant_id(ctx)

    # Defect 1: tenant GUC first, RLS-protected reads after.
    await _bind_trusted_tenant(session, claimed_tenant_id, ctx.user_id)
    tenant_id = await _resolve_tenant_id(session, ctx.organization_id, claimed_tenant_id)
    await _assert_property_owned(session, tenant_id, req.property_id)

    effective_lead_agent_id = req.lead_agent_id or ctx.user_id
    if req.lead_agent_id is not None and req.lead_agent_id != ctx.user_id:
        if ctx.role_code not in LEAD_AGENT_ASSIGNMENT_ROLES:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "error": {
                        "code": "FORBIDDEN",
                        "message": "Assigning another lead agent requires the organization "
                        "permission deals.assign_lead_agent (admin only).",
                    }
                },
            )
        await _assert_lead_agent_assignable(session, ctx.organization_id, req.lead_agent_id)

    # Defect 3, fast path: the business key is already committed.
    existing = await _find_deal_by_number(session, tenant_id, req.deal_number)
    if existing is not None:
        if not _same_create(existing, req, effective_lead_agent_id):
            raise _conflict(existing["deal_id"])
        response.status_code = status.HTTP_200_OK
        return _row_to_response(existing)

    tenant_ctx = PlatformTenantContext(tenant_id=tenant_id, user_id=ctx.user_id, actor_type="USER")
    deal_repo = create_repository(session, Deal, actor_id=ctx.user_id)

    try:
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
                    lead_agent_id=effective_lead_agent_id,
                )
            except DomainInvariantError as exc:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail={"error": {"code": "DEAL_VALIDATION_ERROR", "message": str(exc)}},
                ) from exc
    except IntegrityError:
        # Defect 3, race path: a concurrent create won the unique index. The
        # rollback ends the transaction, so the GUC is rebound before the read.
        await session.rollback()
        await _bind_trusted_tenant(session, claimed_tenant_id, ctx.user_id)
        existing = await _find_deal_by_number(session, tenant_id, req.deal_number)
        if existing is None:
            raise
        if not _same_create(existing, req, effective_lead_agent_id):
            raise _conflict(existing["deal_id"])
        response.status_code = status.HTTP_200_OK
        return _row_to_response(existing)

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
