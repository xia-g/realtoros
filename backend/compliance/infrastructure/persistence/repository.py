"""SQLAlchemy repository implementation for IOrganizationProfileRepository.

Единственное место, где ORM.
Repository НЕ делает commit() — транзакция в Application Service.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from compliance.domain.enums import EntityType, OrganizationStatus, RegionSystem, ReportingPeriod, TaxRegime
from compliance.domain.errors import OrganizationNotFoundError
from compliance.domain.models import OrganizationProfile
from compliance.application.interfaces import IOrganizationProfileRepository
from compliance.infrastructure.persistence.tables import (
    OrganizationProfileTable as Table,
)


class SQLAlchemyOrganizationProfileRepository(IOrganizationProfileRepository):
    """SQLAlchemy implementation — единственное место, где ORM."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, profile: OrganizationProfile) -> OrganizationProfile:
        """Insert a new organization profile. Does NOT commit."""
        row = Table(**self._from_domain(profile))
        self._session.add(row)
        # no commit — transaction belongs to Application Service / Unit of Work
        return profile

    async def update(self, profile: OrganizationProfile) -> OrganizationProfile:
        """Update an existing organization profile. Raises if not found."""
        row = await self._session.get(Table, profile.organization_id)
        if not row:
            raise OrganizationNotFoundError(profile.organization_id)
        for field in self._FIELDS:
            setattr(row, field, getattr(profile, field))
        # no commit — transaction belongs to Application Service / Unit of Work
        return profile

    async def archive(self, organization_id: UUID) -> None:
        """Soft-delete — sets archived_at. Does NOT commit."""
        row = await self._session.get(Table, organization_id)
        if row:
            from datetime import datetime, timezone

            row.archived_at = datetime.now(timezone.utc)
            row.status = OrganizationStatus.ARCHIVED.value
            # no commit — transaction belongs to Application Service

    async def get(self, organization_id: UUID) -> OrganizationProfile | None:
        """Get organization by ID. Returns None if not found."""
        row = await self._session.get(Table, organization_id)
        return self._to_domain(row) if row else None

    async def get_or_raise(self, organization_id: UUID) -> OrganizationProfile:
        """Get organization by ID. Raises OrganizationNotFoundError if not found."""
        row = await self._session.get(Table, organization_id)
        if not row:
            raise OrganizationNotFoundError(organization_id)
        return self._to_domain(row)

    async def find_by_inn(self, inn: str) -> OrganizationProfile | None:
        """Find organization by INN. Returns None if not found."""
        stmt = select(Table).where(Table.inn == inn)
        row = (await self._session.execute(stmt)).scalar_one_or_none()
        return self._to_domain(row) if row else None

    async def exists(self, organization_id: UUID) -> bool:
        """Check if organization exists (not archived)."""
        row = await self._session.get(Table, organization_id)
        if row is None:
            return False
        return row.archived_at is None

    async def list(
        self,
        limit: int = 100,
        offset: int = 0,
    ) -> list[OrganizationProfile]:
        """List all organizations with pagination."""
        stmt = (
            select(Table)
            .offset(offset)
            .limit(limit)
            .order_by(Table.name)
        )
        rows = (await self._session.execute(stmt)).scalars().all()
        return [self._to_domain(r) for r in rows]

    # ── mapping helpers ──────────────────────────────────────────

    _FIELDS = [
        "organization_id",
        "name",
        "entity_type",
        "inn",
        "tax_regime",
        "has_employees",
        "has_vat",
        "region_code",
        "region_system",
        "reporting_period",
        "settings",
        "version",
        "status",
        "created_at",
        "updated_at",
        "created_by",
        "updated_by",
        "source",
        "archived_at",
    ]

    @staticmethod
    def _to_domain(row: Table) -> OrganizationProfile:
        """Convert ORM row to domain model."""
        return OrganizationProfile(
            organization_id=row.organization_id,
            name=row.name,
            entity_type=EntityType(row.entity_type),
            inn=row.inn,
            tax_regime=TaxRegime(row.tax_regime),
            has_employees=row.has_employees,
            has_vat=row.has_vat,
            region_code=row.region_code,
            region_system=RegionSystem(row.region_system),
            reporting_period=ReportingPeriod(row.reporting_period),
            settings=row.settings,
            version=row.version,
            status=OrganizationStatus(row.status),
            created_at=row.created_at,
            updated_at=row.updated_at,
            created_by=row.created_by or "",
            updated_by=row.updated_by or "",
            source=row.source or "",
            archived_at=row.archived_at,
        )

    @staticmethod
    def _from_domain(p: OrganizationProfile) -> dict:
        """Convert domain model to ORM-compatible dict."""
        return {
            "organization_id": p.organization_id,
            "name": p.name,
            "entity_type": p.entity_type.value,
            "inn": p.inn,
            "tax_regime": p.tax_regime.value,
            "has_employees": p.has_employees,
            "has_vat": p.has_vat,
            "region_code": p.region_code,
            "region_system": p.region_system.value,
            "reporting_period": p.reporting_period.value,
            "settings": p.settings,
            "version": p.version,
            "status": p.status.value,
            "created_at": p.created_at,
            "updated_at": p.updated_at,
            "created_by": p.created_by,
            "updated_by": p.updated_by,
            "source": p.source,
        }
