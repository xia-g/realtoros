"""API routes for Organization operations (B4 Phase 2).

Thin adapters: validate input → call OrganizationApplicationService → return response.
No business logic in routes (Freeze v2 I7).
All through domain services (OrganizationProfileService) — no raw SQL.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from backend.api.dependencies import get_session
from backend.application.organization_application_service import (
    OrganizationApplicationService,
    OrganizationFilters,
    OrganizationResponse,
    OrganizationUpsertRequest,
    _parse_entity_type,
    _parse_tax_regime,
)
from compliance.domain.enums import RegionSystem, ReportingPeriod
from compliance.domain.errors import (
    DuplicateInnError,
    InvalidInnError,
    InvalidNameError,
    OrganizationArchivedError,
    OrganizationNotFoundError,
)
router = APIRouter(
    prefix="/organizations",
    tags=["Organizations"],
)


# ═══════════════════════════════════════════════════════════════════
# Pydantic models for API
# ═══════════════════════════════════════════════════════════════════


class OrganizationResponseModel(BaseModel):
    """Single organization — API response."""

    organization_id: str = Field(..., description="Organization UUID", examples=["550e8400-e29b-41d4-a716-446655440000"])
    name: str = Field(..., description="Organization legal name", examples=["ООО Ромашка"])
    entity_type: str = Field(..., description="Entity type", examples=["individual", "legal"])
    inn: str = Field(..., description="INN (10-12 digits)", examples=["7701234567"])
    tax_regime: str = Field(..., description="Tax regime", examples=["osn", "usn_income"])
    has_employees: bool = Field(False, description="Whether the organization has employees")
    has_vat: bool = Field(False, description="Whether the organization is VAT-registered")
    region_code: str = Field(..., description="Region code", examples=["77"])
    region_system: str = Field(..., description="Region code system", examples=["okato"])
    reporting_period: str = Field(..., description="Reporting period", examples=["yearly"])
    settings: dict[str, Any] = Field(default_factory=dict, description="Organization settings")
    version: int = Field(..., description="Optimistic-locking version", examples=[1])
    status: str = Field(..., description="Organization status", examples=["active", "archived"])
    archived_at: str | None = Field(None, description="ISO archive timestamp")
    created_at: str = Field("", description="ISO creation timestamp")
    updated_at: str = Field("", description="ISO update timestamp")
    created_by: str = Field("", description="Creating user UUID")
    updated_by: str = Field("", description="Last-updating user UUID")
    source: str = Field("", description="Creation source", examples=["api", "import"])

    class Config:
        from_attributes = True


class OrganizationUpsertRequestModel(BaseModel):
    """PUT /organizations/{id} — request body."""

    name: str = Field(..., min_length=1, max_length=500)
    entity_type: str  # "individual" or "legal"
    inn: str = Field(..., min_length=10, max_length=12)
    tax_regime: str
    has_employees: bool = False
    has_vat: bool = False
    region_code: str = ""
    region_system: str = "okato"
    reporting_period: str = "yearly"
    settings: dict[str, Any] = Field(default_factory=dict)
    created_by: str = ""
    source: str = "api"


class ListOrganizationsResponseModel(BaseModel):
    """GET /organizations — list response (B4 pagination contract).

    Format: ``{"items": [...], "total": N, "limit": N, "offset": N}``
    """

    items: list[OrganizationResponseModel] = Field(..., description="Organizations for the current page")
    total: int = Field(..., description="Total number of organizations matching the filter", examples=[42])
    limit: int = Field(..., description="Page size (items per page)", examples=[100])
    offset: int = Field(..., description="Zero-based offset of the first item", examples=[0])


# ═══════════════════════════════════════════════════════════════════
# Dependency injection
# ═══════════════════════════════════════════════════════════════════


async def get_org_service(
    session: AsyncSession = Depends(get_session),
) -> OrganizationApplicationService:
    """FastAPI dependency — provides OrganizationApplicationService.

    Lazy-imports the centralized DI to avoid module-level coupling
    to concrete infrastructure (SQLAlchemyOrganizationProfileRepository).
    """
    from compliance.api.di import get_organization_service

    domain_svc = await get_organization_service(session=session)
    return OrganizationApplicationService(repo=domain_svc._repo)


# ═══════════════════════════════════════════════════════════════════
# Domain error mapping
# ═══════════════════════════════════════════════════════════════════


def _map_domain_error(exc: Exception) -> HTTPException:
    """Map domain exceptions to HTTP responses."""
    if isinstance(exc, OrganizationNotFoundError):
        return HTTPException(
            status_code=404,
            detail={"detail": str(exc), "code": "organization_not_found"},
        )
    if isinstance(exc, DuplicateInnError):
        return HTTPException(
            status_code=409,
            detail={"detail": str(exc), "code": "duplicate_inn"},
        )
    if isinstance(exc, OrganizationArchivedError):
        return HTTPException(
            status_code=400,
            detail={"detail": str(exc), "code": "organization_archived"},
        )
    if isinstance(exc, InvalidInnError):
        return HTTPException(
            status_code=422,
            detail={"detail": str(exc), "code": "invalid_inn"},
        )
    if isinstance(exc, InvalidNameError):
        return HTTPException(
            status_code=422,
            detail={"detail": str(exc), "code": "invalid_name"},
        )
    if isinstance(exc, ValueError):
        return HTTPException(
            status_code=422,
            detail={"detail": str(exc), "code": "validation_error"},
        )
    return HTTPException(status_code=500, detail="Internal server error")


def _to_response(r: OrganizationResponse) -> OrganizationResponseModel:
    """Convert application DTO to Pydantic response."""
    return OrganizationResponseModel(
        organization_id=r.organization_id,
        name=r.name,
        entity_type=r.entity_type,
        inn=r.inn,
        tax_regime=r.tax_regime,
        has_employees=r.has_employees,
        has_vat=r.has_vat,
        region_code=r.region_code,
        region_system=r.region_system,
        reporting_period=r.reporting_period,
        settings=r.settings,
        version=r.version,
        status=r.status,
        archived_at=r.archived_at,
        created_at=r.created_at,
        updated_at=r.updated_at,
        created_by=r.created_by,
        updated_by=r.updated_by,
        source=r.source,
    )


# ═══════════════════════════════════════════════════════════════════
# Routes
# ═══════════════════════════════════════════════════════════════════


@router.get("", response_model=ListOrganizationsResponseModel)
async def list_organizations(
    page: int = Query(1, ge=1, description="Page number (1-indexed)"),
    page_size: int = Query(100, ge=1, le=500, description="Items per page"),
    service: OrganizationApplicationService = Depends(get_org_service),
) -> ListOrganizationsResponseModel:
    """List all organizations with pagination (B4: ``{items, total, limit, offset}``)."""
    filters = OrganizationFilters(page=page, page_size=page_size)
    profiles = await service.list_organizations(filters)
    return ListOrganizationsResponseModel(
        items=[_to_response(p) for p in profiles],
        total=len(profiles),
        limit=page_size,
        offset=(page - 1) * page_size,
    )


@router.get("/{organization_id}", response_model=OrganizationResponseModel)
async def get_organization(
    organization_id: str,
    service: OrganizationApplicationService = Depends(get_org_service),
) -> OrganizationResponseModel:
    """Get an organization profile by ID."""
    try:
        profile = await service.get_profile(organization_id)
        return _to_response(profile)
    except (
        OrganizationNotFoundError,
        InvalidInnError,
        InvalidNameError,
        ValueError,
    ) as exc:
        raise _map_domain_error(exc)


@router.put("/{organization_id}", response_model=OrganizationResponseModel)
async def upsert_organization(
    organization_id: str,
    body: OrganizationUpsertRequestModel,
    service: OrganizationApplicationService = Depends(get_org_service),
) -> OrganizationResponseModel:
    """Create or update an organization profile."""
    try:
        data = OrganizationUpsertRequest(
            name=body.name,
            entity_type=body.entity_type,
            inn=body.inn,
            tax_regime=body.tax_regime,
            has_employees=body.has_employees,
            has_vat=body.has_vat,
            region_code=body.region_code,
            region_system=body.region_system,
            reporting_period=body.reporting_period,
            settings=body.settings,
            created_by=body.created_by,
            source=body.source,
        )
        profile = await service.upsert_profile(organization_id, data)
        return _to_response(profile)
    except (
        OrganizationNotFoundError,
        DuplicateInnError,
        OrganizationArchivedError,
        InvalidInnError,
        InvalidNameError,
        ValueError,
    ) as exc:
        raise _map_domain_error(exc)
