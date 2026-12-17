"""Deals API — consolidated (B4 Phase 3).

Thin adapters: validate input → call DealApplicationService → return response.
No business logic in routes (Freeze v2 I7).
No raw SQL — all queries through DealRepository (Specification pattern).

OPTION B path: backend.main:app mounts backend.api.router (this module).
All DB-backed write routes bind tenant context (app.bind_session), attribute
the authenticated actor, and stage outbox events atomically with business
writes via the shared SQLAlchemy session.

Endpoints:
  GET  /deals            — List deals with filtering, search, pagination
  GET  /deals/{id}       — Get deal by ID
  PATCH /deals/{id}/status — Status transition via DealLifecycleService
"""

from __future__ import annotations

import json
from datetime import date
from typing import AsyncGenerator, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import text

from backend.api.dependencies import (
    get_session,
    get_current_user_or_403,
    get_active_tenant_context,
    require_tenant_id,
    TenantContext,
)
from backend.platform.database.tenant_binding import (
    ActorContext,
    bind_sqlalchemy_session,
    clear_sqlalchemy_session,
)
from backend.application.deal_application_service import DealApplicationService
from backend.application.dto import (
    DealFilters,
    PaginatedDealResponse,
    StatusTransitionRequest,
)
from backend.core.exceptions import AppError, NotFoundError
from backend.database import get_session as legacy_get_session  # noqa: F811

router = APIRouter(tags=["Deals"])


# ══════════════════════════════════════════════════════════════════════════════
# Pydantic models for API (OpenAPI-annotated)
# ══════════════════════════════════════════════════════════════════════════════


class DealResponse(BaseModel):
    """Single deal — API response."""

    model_config = ConfigDict(from_attributes=True)

    id: str = Field(..., description="Deal UUID", examples=["550e8400-e29b-41d4-a716-446655440000"])
    deal_type: str = Field(..., description="Deal type", examples=["purchase", "payment", "registration"])
    deal_number: str | None = Field(None, description="Deal number", examples=["ДКП №123"])
    deal_stage: str | None = Field(
        None,
        description="Deal stage",
        examples=["INITIATION", "VERIFICATION"],
    )
    status: str = Field(
        ...,
        description="Current deal status (canonical: DealLifecycleService)",
        examples=["initiated", "verification", "mortgage", "registration", "closing", "completed", "cancelled"],
    )
    lifecycle_stage: str | None = Field(
        None,
        description="Lifecycle stage",
        examples=["deal_candidate", "document_review", "ready_for_accounting", "completed"],
    )
    property_id: str | None = Field(None, description="Linked property UUID")
    title: str = Field("", description="Deal title", examples=["Покупка - ООО Ромашка - ДКП №123"])
    description: str | None = Field(None, description="Deal description")
    price: float | None = Field(None, description="Deal price", examples=[5000000.0])
    price_currency: str | None = Field(None, description="Currency code", examples=["RUB"])
    commission: float | None = Field(None, description="Commission amount")
    commission_percent: float | None = Field(None, description="Commission percentage")
    deposit_amount: float | None = Field(None, description="Deposit amount")
    start_date: str | None = Field(None, description="Deal start date (ISO)", examples=["2026-01-15"])
    end_date: str | None = Field(None, description="Deal end date (ISO)")
    closing_date: str | None = Field(None, description="Closing date (ISO)")
    source: str | None = Field(None, description="Deal source", examples=["ocr_ingestion", "manual", "import"])
    notes: str | None = Field(None, description="Free-text notes")
    created_by: str | None = Field(None, description="Creating user UUID")
    organization_id: str | None = Field(None, description="Organization UUID (FK to compliance.organization_profiles)")
    created_at: str | None = Field(None, description="ISO creation timestamp")
    updated_at: str | None = Field(None, description="ISO update timestamp")


class PaginatedDealResponseModel(BaseModel):
    """Unified paginated list response for deals.

    Format: ``{"items": [...], "total": N, "limit": N, "offset": N}``
    All list endpoints use this contract for consistency (B4 Phase 3).
    """

    model_config = ConfigDict(from_attributes=True)

    items: list[DealResponse] = Field(..., description="List of deal items for the current page")
    total: int = Field(..., description="Total number of deals matching the filter", examples=[42])
    limit: int = Field(..., description="Page size (items per page)", examples=[20])
    offset: int = Field(..., description="Zero-based offset of the first item", examples=[0])


class StatusTransitionRequestModel(BaseModel):
    """Request body for advancing a deal through the lifecycle state machine."""

    status: str = Field(
        ...,
        description="Target DealStatus value (canonical: DealLifecycleService)",
        examples=["verification", "mortgage", "registration", "closing", "completed"],
    )
    reason: str = Field("", description="Reason for the transition", examples=["checkpoints_completed:DOCUMENT_COLLECTION→BANK_APPROVAL"])


class StatusTransitionResponseModel(BaseModel):
    """Response from a status transition."""

    model_config = ConfigDict(from_attributes=True)

    id: str = Field(..., description="Deal UUID")
    status: str = Field(..., description="New status after transition")
    lifecycle_stage: str = Field(..., description="Current lifecycle stage")
    allowed_next: list[str] = Field(default_factory=list, description="List of allowed next statuses")


# ══════════════════════════════════════════════════════════════════════════════
# Dependency injection
# ══════════════════════════════════════════════════════════════════════════════


async def get_bound_deal_session(
    session: AsyncSession = Depends(get_session),
    tenant: TenantContext = Depends(get_active_tenant_context),
    user_id: str = Depends(get_current_user_or_403),
) -> AsyncGenerator[AsyncSession, None]:
    """Yield a SQLAlchemy session with tenant + actor context bound.

    The session is committed/rolled back by get_session() in the outer
    dependency; this dependency only adds the tenant/session binding
    (and clears it on release).
    """
    actor = ActorContext(
        tenant_id=require_tenant_id(tenant),
        user_id=UUID(user_id),
        actor_type="USER",
    )
    await bind_sqlalchemy_session(session, actor)
    try:
        yield session
    finally:
        await clear_sqlalchemy_session(session)


async def get_deal_service(session=Depends(get_bound_deal_session)) -> DealApplicationService:
    """FastAPI dependency — provides DealApplicationService with bound tenant context."""
    from sqlalchemy.ext.asyncio import AsyncSession

    if not isinstance(session, AsyncSession):
        from backend.database import get_session as gs

        async for s in gs():
            session = s
            break

    return DealApplicationService(session)


# ══════════════════════════════════════════════════════════════════════════════
# Helpers
# ══════════════════════════════════════════════════════════════════════════════


def _to_deal_response(dto) -> DealResponse:
    """Convert application DTO to Pydantic response."""
    return DealResponse(
        id=dto.id,
        deal_type=dto.deal_type,
        deal_number=dto.deal_number,
        deal_stage=dto.deal_stage,
        status=dto.status,
        lifecycle_stage=dto.lifecycle_stage,
        property_id=dto.property_id,
        title=dto.title,
        description=dto.description,
        price=dto.price,
        price_currency=dto.price_currency,
        commission=dto.commission,
        commission_percent=dto.commission_percent,
        deposit_amount=dto.deposit_amount,
        start_date=dto.start_date,
        end_date=dto.end_date,
        closing_date=dto.closing_date,
        source=dto.source,
        notes=dto.notes,
        created_by=dto.created_by,
        organization_id=dto.organization_id,
        created_at=dto.created_at,
        updated_at=dto.updated_at,
    )


def _to_paginated_response(result: PaginatedDealResponse) -> PaginatedDealResponseModel:
    """Convert PaginatedDealResponse DTO to Pydantic response."""
    return PaginatedDealResponseModel(
        items=[_to_deal_response(item) for item in result.items],
        total=result.total,
        limit=result.limit,
        offset=result.offset,
    )


# ══════════════════════════════════════════════════════════════════════════════
# Routes
# ══════════════════════════════════════════════════════════════════════════════


@router.get("", response_model=PaginatedDealResponseModel)
async def list_deals(
    page: int = Query(1, ge=1, description="Page number (1-indexed)"),
    page_size: int = Query(20, ge=1, le=100, description="Items per page"),
    status: str | None = Query(None, description="Filter by deal status", examples=["verification"]),
    deal_type: str | None = Query(None, description="Filter by deal type", examples=["purchase"]),
    lifecycle_stage: str | None = Query(None, description="Filter by lifecycle stage", examples=["document_review"]),
    organization_id: str | None = Query(None, description="Filter by organization UUID"),
    property_id: str | None = Query(None, description="Filter by property UUID"),
    date_from: date | None = Query(None, description="Filter: created at or after (ISO date)", examples=["2026-01-01"]),
    date_to: date | None = Query(None, description="Filter: created at or before (ISO date)", examples=["2026-12-31"]),
    search: str | None = Query(None, description="Full-text search (title, description, source)", examples=["ДКП №123"]),
    service: DealApplicationService = Depends(get_deal_service),
    tenant: TenantContext = Depends(get_active_tenant_context),
) -> PaginatedDealResponseModel:
    """List deals with filtering, search, and pagination (B4 Phase 3).

    Tenant-scoped: the trusted request tenant is always applied as a
    server-side predicate, so ``organization_id`` narrows within it and can
    never widen the result to another tenant.
    """
    filters = DealFilters(
        page=page,
        page_size=page_size,
        status=status,
        deal_type=deal_type,
        lifecycle_stage=lifecycle_stage,
        organization_id=organization_id,
        property_id=property_id,
        date_from=date_from,
        date_to=date_to,
        search=search,
    )

    result = await service.list_deals(filters, str(require_tenant_id(tenant)))
    return _to_paginated_response(result)


@router.get("/{deal_id}/overview")
async def get_deal_overview(
    deal_id: str,
    service: DealApplicationService = Depends(get_deal_service),
    session: AsyncSession = Depends(get_bound_deal_session),
    tenant: TenantContext = Depends(get_active_tenant_context),
) -> dict:
    """A deal with everything the document brought in.

    The canonical deal row carries a number, a stage and a price; the object, the
    parties and the source documents live in neighbouring tables, so the workspace
    showed an almost empty screen right after "Создать сделку". One call assembles
    what the operator needs to verify the recognition.
    """
    from sqlalchemy import text as _text

    tenant_id = str(require_tenant_id(tenant))
    dto = await service.get_deal(deal_id, tenant_id)

    property_row = (
        await session.execute(
            _text(
                """
                SELECT property_id, cadastral_number, address_raw, property_type,
                       status, total_area, floor, floors_total
                  FROM app.properties
                 WHERE property_id = CAST(:pid AS uuid)
                """
            ),
            {"pid": dto.property_id},
        )
    ).mappings().first() if dto.property_id else None

    party_rows = (
        await session.execute(
            _text(
                """
                SELECT p.role,
                       COALESCE(
                           NULLIF(trim(concat_ws(' ', c.last_name, c.first_name, c.middle_name)), ''),
                           cp.name,
                           d.doc_name,
                           CASE WHEN p.client_id IS NULL AND p.counterparty_id IS NULL
                                THEN 'Наша сторона' END
                       ) AS name,
                       c.inn AS client_inn, cp.inn AS counterparty_inn,
                       CAST(p.client_id AS text) AS client_id,
                       CAST(p.counterparty_id AS text) AS counterparty_id,
                       p.share_percentage
                  FROM app.deal_parties p
                  LEFT JOIN app.clients c ON c.client_id = p.client_id
                  LEFT JOIN app.counterparties cp ON cp.counterparty_id = p.counterparty_id
                  LEFT JOIN LATERAL (
                      SELECT CASE p.role
                                 WHEN 'BUYER' THEN e.buyer_name
                                 WHEN 'SELLER' THEN e.seller_name
                             END AS doc_name
                        FROM app.extracted_data_records e
                        JOIN app.documents d ON d.document_id = e.document_id
                       WHERE d.deal_id = p.deal_id
                         AND d.deleted_at IS NULL
                         AND e.deleted_at IS NULL
                       ORDER BY e.created_at DESC
                       LIMIT 1
                  ) d ON TRUE
                 WHERE p.deal_id = CAST(:deal_id AS uuid)
                 ORDER BY p.created_at
                """
            ),
            {"deal_id": deal_id},
        )
    ).mappings().all()

    document_rows = (
        await session.execute(
            _text(
                """
                SELECT CAST(document_id AS text) AS document_id, title, document_type,
                       lifecycle_state, created_at
                  FROM app.documents
                 WHERE deal_id = CAST(:deal_id AS uuid) AND deleted_at IS NULL
                 ORDER BY created_at
                """
            ),
            {"deal_id": deal_id},
        )
    ).mappings().all()

    obligation_rows = (
        await session.execute(
            _text(
                """
                SELECT o.id::text AS id, o.obligation_type, o.title, o.description,
                       o.amount, o.due_date, o.status, o.reminder_days,
                       CAST(o.document_id AS text) AS document_id
                  FROM public.obligations o
                 WHERE (o.linked_entity_type = 'deal' AND o.linked_entity_id = CAST(:deal_id AS uuid))
                    OR (o.document_id IN (SELECT document_id FROM app.documents
                                           WHERE deal_id = CAST(:deal_id AS uuid)))
                 ORDER BY o.due_date NULLS LAST, o.created_at
                """
            ),
            {"deal_id": deal_id},
        )
    ).mappings().all()

    tax_note_rows = (
        await session.execute(
            _text(
                """
                SELECT pdi.metadata -> 'analysis' AS analysis
                  FROM accounting.document_intake di
                  JOIN public.document_intake pdi ON pdi.document_id = CAST(di.id AS text)
                 WHERE di.canonical_document_id IN (
                           SELECT document_id FROM app.documents
                            WHERE deal_id = CAST(:deal_id AS uuid) AND deleted_at IS NULL)
                   AND pdi.metadata ? 'analysis'
                 ORDER BY di.created_at DESC
                """
            ),
            {"deal_id": deal_id},
        )
    ).scalars().all()

    tax_notes: list[dict] = []
    seen_notes: set[tuple[str, str]] = set()
    for raw_analysis in tax_note_rows:
        analysis = raw_analysis
        if isinstance(analysis, str):
            try:
                analysis = json.loads(analysis)
            except ValueError:
                continue
        if not isinstance(analysis, dict):
            continue
        document_vat = None
        for item in analysis.get("amounts") or []:
            if isinstance(item, dict) and str(item.get("kind")) == "vat":
                document_vat = item.get("amount")
                break
        for note in analysis.get("tax_notes") or []:
            if not isinstance(note, dict):
                continue
            key = (str(note.get("kind") or ""), str(note.get("payer") or ""))
            if key in seen_notes:
                continue
            seen_notes.add(key)
            note = dict(note)
            if note.get("amount") in (None, 0) and note.get("kind") == "vat_agent" and document_vat:
                note["amount"] = document_vat
            tax_notes.append(note)

    return {
        "deal": _to_deal_response(dto).model_dump(),
        "property": dict(property_row) if property_row else None,
        "parties": [dict(r) for r in party_rows],
        "tax_notes": tax_notes,
        "documents": [
            {**dict(r), "created_at": r["created_at"].isoformat() if r["created_at"] else None}
            for r in document_rows
        ],
        "obligations": [
            {
                **dict(r),
                "amount": float(r["amount"]) if r["amount"] is not None else None,
                "due_date": r["due_date"].isoformat() if r["due_date"] else None,
            }
            for r in obligation_rows
        ],
    }


@router.get("/missing-documents")
async def list_missing_deal_documents(
    session: AsyncSession = Depends(get_bound_deal_session),
    tenant: TenantContext = Depends(get_active_tenant_context),
):
    """Что не хватает по сделкам организации: обязательные, но не приложенные документы."""
    tenant_id = str(require_tenant_id(tenant))
    rows = (
        await session.execute(
            text(
                """SELECT d.deal_id, d.deal_number, d.deal_stage,
                          dp.requirement_id, dp.status AS requirement_status,
                          COALESCE(r.label, r.document_type, '') AS label,
                          COALESCE(r.document_type, '') AS document_type
                   FROM app.deal_document_packages dp
                   JOIN app.deals d ON d.deal_id = dp.deal_id
                   LEFT JOIN app.document_requirements r ON r.id = dp.requirement_id
                   WHERE d.tenant_id = CAST(:tenant_id AS uuid)
                     AND d.deleted_at IS NULL
                     AND dp.deleted_at IS NULL
                     AND COALESCE(r.is_required, true)
                     AND dp.document_id IS NULL
                     AND dp.status NOT IN ('verified', 'attached', 'received')
                   ORDER BY d.created_at, r.sort_order"""
            ),
            {"tenant_id": tenant_id},
        )
    ).mappings().all()
    deals: dict[str, dict] = {}
    for row in rows:
        deal_key = str(row["deal_id"])
        bucket = deals.setdefault(
            deal_key,
            {
                "deal_id": deal_key,
                "deal_number": row["deal_number"],
                "deal_stage": row["deal_stage"],
                "missing": [],
            },
        )
        bucket["missing"].append(
            {
                "requirement_id": str(row["requirement_id"]) if row["requirement_id"] else "",
                "label": row["label"],
                "document_type": row["document_type"],
                "status": row["requirement_status"],
            }
        )
    return {"deals": list(deals.values()), "total_deals": len(deals)}


@router.get("/{deal_id}", response_model=DealResponse)
async def get_deal(
    deal_id: str,
    service: DealApplicationService = Depends(get_deal_service),
    tenant: TenantContext = Depends(get_active_tenant_context),
) -> DealResponse:
    """Get a single deal by its UUID.

    Tenant-scoped: ``app.current_tenant`` comes from the trusted context and
    the repository filters on it, so a cross-tenant id answers 404 even when
    the connection is privileged and RLS is bypassed.
    Returns 404 if the deal doesn't exist or is soft-deleted.
    """
    dto = await service.get_deal(deal_id, str(require_tenant_id(tenant)))
    return _to_deal_response(dto)


@router.patch(
    "/{deal_id}/status",
    response_model=StatusTransitionResponseModel,
    status_code=200,
)
async def advance_deal_status(
    deal_id: str,
    body: StatusTransitionRequestModel,
    session: AsyncSession = Depends(get_bound_deal_session),
    tenant: TenantContext = Depends(get_active_tenant_context),
    user_id: str = Depends(get_current_user_or_403),
) -> StatusTransitionResponseModel:
    """Advance a deal to the next status via the lifecycle state machine.

    The whole transition (row change + DEAL_STAGE_ADVANCED outbox event) is
    applied by ``DealApplicationService.advance_status`` on this session and
    committed once by ``get_session``; a rejected event insert rolls the stage
    change back (P45-IR-01, P45-IR-02).
    """
    service = DealApplicationService(session)
    try:
        dto = await service.advance_status(
            deal_id=deal_id,
            target=body.status,
            tenant_id=str(require_tenant_id(tenant)),
            reason=body.reason,
            actor_user_id=user_id,
        )
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except AppError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    return StatusTransitionResponseModel(
        id=dto.id,
        status=dto.status,
        lifecycle_stage=dto.lifecycle_stage,
        allowed_next=dto.allowed_next,
    )
