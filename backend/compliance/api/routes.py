"""FastAPI router for Organization Profile endpoints.

Endpoints:
  POST   /api/v1/organizations              — create (201)
  GET    /api/v1/organizations/{id}         — get by ID (200)
  PUT    /api/v1/organizations/{id}         — update (200)
  POST   /api/v1/organizations/{id}/archive — archive (204)
  GET    /api/v1/organizations              — list with pagination (200)
"""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException

from compliance.api.di import get_organization_service
from compliance.api.schemas import (
    CreateOrganizationRequest,
    ErrorResponse,
    ListOrganizationsResponse,
    OrganizationResponse,
    UpdateOrganizationRequest,
)
from compliance.application.commands import (
    ArchiveOrganizationCommand,
    CreateOrganizationCommand,
    UpdateOrganizationCommand,
)
from compliance.application.services import OrganizationProfileService
from compliance.domain.errors import (
    DuplicateInnError,
    InvalidInnError,
    InvalidNameError,
    OrganizationArchivedError,
    OrganizationNotFoundError,
)

router = APIRouter(
    prefix="/api/v1/organizations",
    tags=["Compliance Organizations"],
)


def _to_response(profile) -> OrganizationResponse:
    """Convert domain model to Pydantic response."""
    return OrganizationResponse(
        organization_id=profile.organization_id,
        name=profile.name,
        entity_type=profile.entity_type,
        inn=profile.inn,
        tax_regime=profile.tax_regime,
        has_employees=profile.has_employees,
        has_vat=profile.has_vat,
        region_code=profile.region_code,
        region_system=profile.region_system,
        reporting_period=profile.reporting_period,
        settings=profile.settings,
        version=profile.version,
        status=profile.status,
        archived_at=profile.archived_at,
        created_at=profile.created_at,
        updated_at=profile.updated_at,
        created_by=profile.created_by,
        updated_by=profile.updated_by,
        source=profile.source,
    )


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
    return HTTPException(status_code=500, detail="Internal server error")


@router.post("", response_model=OrganizationResponse, status_code=201)
async def create_organization(
    body: CreateOrganizationRequest,
    service: OrganizationProfileService = Depends(get_organization_service),
) -> OrganizationResponse:
    """Create a new organization profile."""
    try:
        cmd = CreateOrganizationCommand(
            organization_id=body.organization_id,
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
        profile = await service.create(cmd)
        return _to_response(profile)
    except (OrganizationNotFoundError, DuplicateInnError, InvalidInnError, InvalidNameError) as exc:
        raise _map_domain_error(exc)


@router.get("/{organization_id}", response_model=OrganizationResponse)
async def get_organization(
    organization_id: UUID,
    service: OrganizationProfileService = Depends(get_organization_service),
) -> OrganizationResponse:
    """Get a single organization profile by ID."""
    try:
        profile = await service.get(organization_id)
        return _to_response(profile)
    except OrganizationNotFoundError as exc:
        raise _map_domain_error(exc)


@router.put("/{organization_id}", response_model=OrganizationResponse)
async def update_organization(
    organization_id: UUID,
    body: UpdateOrganizationRequest,
    service: OrganizationProfileService = Depends(get_organization_service),
) -> OrganizationResponse:
    """Update an existing organization profile."""
    try:
        cmd = UpdateOrganizationCommand(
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
            updated_by=body.updated_by,
        )
        profile = await service.update(organization_id, cmd)
        return _to_response(profile)
    except (
        OrganizationNotFoundError,
        OrganizationArchivedError,
        InvalidInnError,
        InvalidNameError,
    ) as exc:
        raise _map_domain_error(exc)


@router.post("/{organization_id}/archive", status_code=204)
async def archive_organization(
    organization_id: UUID,
    service: OrganizationProfileService = Depends(get_organization_service),
) -> None:
    """Archive (soft-delete) an organization profile.

    Устанавливает archived_at — физического удаления не происходит.
    """
    try:
        cmd = ArchiveOrganizationCommand(
            organization_id=organization_id,
        )
        await service.archive(cmd)
    except (OrganizationNotFoundError, OrganizationArchivedError) as exc:
        raise _map_domain_error(exc)


@router.get("", response_model=ListOrganizationsResponse)
async def list_organizations(
    limit: int = 100,
    offset: int = 0,
    service: OrganizationProfileService = Depends(get_organization_service),
) -> ListOrganizationsResponse:
    """List all organizations with pagination."""
    profiles = await service.list(limit=limit, offset=offset)
    return ListOrganizationsResponse(
        organizations=[_to_response(p) for p in profiles],
        total=len(profiles),
        limit=limit,
        offset=offset,
    )
