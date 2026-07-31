"""OrganizationApplicationService — application service for Organization operations.

B4 Phase 2: Thin wrapper around the compliance OrganizationProfileService (domain).
Provides get_profile, upsert_profile, and list_organizations.
All business logic is delegated to the domain service layer.
No raw SQL in application service (Freeze v2 I7).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from compliance.application.commands import (
    CreateOrganizationCommand,
    UpdateOrganizationCommand,
)
from compliance.application.interfaces import (
    IOrganizationProfileRepository,
    UTCClock,
)
from compliance.application.services import OrganizationProfileService
from compliance.domain.enums import (
    EntityType,
    OrganizationStatus,
    RegionSystem,
    ReportingPeriod,
    TaxRegime,
)
from compliance.domain.errors import (
    DuplicateInnError,
    InvalidInnError,
    InvalidNameError,
    OrganizationArchivedError,
    OrganizationNotFoundError,
)
from compliance.domain.models import OrganizationProfile


# ═══════════════════════════════════════════════════════════════════
# Application DTOs
# ═══════════════════════════════════════════════════════════════════


@dataclass
class OrganizationResponse:
    """Standard organization response — returned by all organization endpoints."""

    organization_id: str
    name: str
    entity_type: str
    inn: str
    tax_regime: str
    has_employees: bool
    has_vat: bool
    region_code: str
    region_system: str
    reporting_period: str
    settings: dict[str, Any] = field(default_factory=dict)
    version: int = 1
    status: str = "active"
    archived_at: str | None = None
    created_at: str = ""
    updated_at: str = ""
    created_by: str = ""
    updated_by: str = ""
    source: str = ""


@dataclass
class OrganizationUpsertRequest:
    """Request to create or update an organization profile."""

    name: str
    entity_type: str  # "individual" or "legal"
    inn: str
    tax_regime: str
    has_employees: bool = False
    has_vat: bool = False
    region_code: str = ""
    region_system: str = "okato"
    reporting_period: str = "yearly"
    settings: dict[str, Any] = field(default_factory=dict)
    created_by: str = ""
    source: str = "api"


@dataclass
class OrganizationFilters:
    """Filters for listing organizations."""

    page: int = 1
    page_size: int = 100


# ═══════════════════════════════════════════════════════════════════
# Helpers
# ═══════════════════════════════════════════════════════════════════


def _profile_to_response(profile: OrganizationProfile) -> OrganizationResponse:
    """Convert domain model to application DTO."""
    return OrganizationResponse(
        organization_id=str(profile.organization_id),
        name=profile.name,
        entity_type=profile.entity_type.value,
        inn=profile.inn,
        tax_regime=profile.tax_regime.value,
        has_employees=profile.has_employees,
        has_vat=profile.has_vat,
        region_code=profile.region_code,
        region_system=profile.region_system.value,
        reporting_period=profile.reporting_period.value,
        settings=profile.settings,
        version=profile.version,
        status=profile.status.value,
        archived_at=profile.archived_at.isoformat() if profile.archived_at else None,
        created_at=profile.created_at.isoformat() if profile.created_at else "",
        updated_at=profile.updated_at.isoformat() if profile.updated_at else "",
        created_by=profile.created_by,
        updated_by=profile.updated_by,
        source=profile.source,
    )


def _parse_entity_type(raw: str) -> EntityType:
    try:
        return EntityType(raw)
    except ValueError:
        raise ValueError(
            f"Invalid entity_type: '{raw}'. Must be 'individual' or 'legal'."
        )


def _parse_tax_regime(raw: str) -> TaxRegime:
    try:
        return TaxRegime(raw)
    except ValueError:
        raise ValueError(
            f"Invalid tax_regime: '{raw}'. "
            "Must be one of: osn, usn_income, usn_income_minus_expenses, eshn, patent, self_employed, npd."
        )


# ═══════════════════════════════════════════════════════════════════
# OrganizationApplicationService
# ═══════════════════════════════════════════════════════════════════


class OrganizationApplicationService:
    """Application service for Organization — thin wrapper around domain services.

    All business logic is delegated to OrganizationProfileService (domain).
    This service exists to provide a consistent application-layer interface
    for API routes to call into.
    """

    def __init__(self, repo: IOrganizationProfileRepository) -> None:
        self._domain_service = OrganizationProfileService(repo=repo, clock=UTCClock())

    # ── Get profile ────────────────────────────────────────────────

    async def get_profile(self, org_id: str) -> OrganizationResponse:
        """Get an organization profile by ID.

        Raises:
            OrganizationNotFoundError: If the organization does not exist.
        """
        profile = await self._domain_service.get(uuid.UUID(org_id))
        return _profile_to_response(profile)

    # ── Upsert profile ─────────────────────────────────────────────

    async def upsert_profile(
        self, org_id: str | None, data: OrganizationUpsertRequest
    ) -> OrganizationResponse:
        """Create or update an organization profile.

        If org_id is provided and the organization exists, it updates it.
        If org_id is None or the organization doesn't exist, it creates a new one.
        All validation is handled by the domain service.
        """
        if org_id:
            # Try update first
            existing = await self._domain_service._repo.get(uuid.UUID(org_id))
            if existing is not None:
                if existing.archived_at is not None:
                    raise OrganizationArchivedError(uuid.UUID(org_id))
                cmd = UpdateOrganizationCommand(
                    name=data.name,
                    entity_type=_parse_entity_type(data.entity_type),
                    inn=data.inn,
                    tax_regime=_parse_tax_regime(data.tax_regime),
                    has_employees=data.has_employees,
                    has_vat=data.has_vat,
                    region_code=data.region_code,
                    region_system=RegionSystem(data.region_system),
                    reporting_period=ReportingPeriod(data.reporting_period),
                    settings=data.settings,
                    updated_by=data.created_by,
                )
                profile = await self._domain_service.update(uuid.UUID(org_id), cmd)
                return _profile_to_response(profile)

        # Create new
        cmd = CreateOrganizationCommand(
            organization_id=uuid.UUID(org_id) if org_id else None,
            name=data.name,
            entity_type=_parse_entity_type(data.entity_type),
            inn=data.inn,
            tax_regime=_parse_tax_regime(data.tax_regime),
            has_employees=data.has_employees,
            has_vat=data.has_vat,
            region_code=data.region_code,
            region_system=RegionSystem(data.region_system),
            reporting_period=ReportingPeriod(data.reporting_period),
            settings=data.settings,
            created_by=data.created_by,
            source=data.source,
        )
        try:
            profile = await self._domain_service.create(cmd)
        except DuplicateInnError:
            raise
        return _profile_to_response(profile)

    # ── List organizations ─────────────────────────────────────────

    async def list_organizations(
        self, filters: OrganizationFilters
    ) -> list[OrganizationResponse]:
        """List all organizations with pagination."""
        profiles = await self._domain_service.list(
            limit=filters.page_size,
            offset=(filters.page - 1) * filters.page_size,
        )
        return [_profile_to_response(p) for p in profiles]
