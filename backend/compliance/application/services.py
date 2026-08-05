"""OrganizationProfileService — CRUD use cases for OrganizationProfile.

Application Service управляет транзакцией:
  begin → repo.add/update/archive → commit.
Repository НЕ делает commit() — это ответственность Application Service.
"""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID

from dataclasses import dataclass, field

from compliance.domain.enums import EntityType
from compliance.domain.errors import (
    DuplicateInnError,
    InvalidInnError,
    OrganizationArchivedError,
    OrganizationNotFoundError,
)
from compliance.domain.models import OrganizationProfile
from compliance.application.commands import (
    ArchiveOrganizationCommand,
    CreateOrganizationCommand,
    UpdateOrganizationCommand,
)
from compliance.application.interfaces import (
    Clock,
    IOrganizationProfileRepository,
    UTCClock,
)


class OrganizationProfileService:
    """CRUD use cases for OrganizationProfile.

    Application Service управляет транзакцией:
    begin → repo.add/update/archive → commit.
    Repository НЕ делает commit() — это ответственность Application Service / Unit of Work.
    """

    def __init__(
        self,
        repo: IOrganizationProfileRepository,
        clock: Clock | None = None,
    ) -> None:
        self._repo = repo
        self._clock = clock or UTCClock()

    async def create(self, data: CreateOrganizationCommand) -> OrganizationProfile:
        """Create a new organization profile.

        1. Validate INN
        2. Check uniqueness
        3. Build domain model
        4. Persist
        """
        # 1. Validate INN length (checksum validation is TODO)
        if not self._validate_inn(data.inn, data.entity_type):
            raise InvalidInnError(data.inn)

        # 2. Check INN uniqueness
        existing = await self._repo.find_by_inn(data.inn)
        if existing is not None:
            raise DuplicateInnError(data.inn)

        # 3. Build domain model
        now = self._clock.now()
        profile = OrganizationProfile(
            organization_id=data.get_or_create_id(),
            name=data.name,
            entity_type=data.entity_type,
            inn=data.inn,
            tax_regime=data.tax_regime,
            has_employees=data.has_employees,
            has_vat=data.has_vat,
            region_code=data.region_code,
            region_system=data.region_system,
            reporting_period=data.reporting_period,
            settings=data.settings,
            version=1,
            created_at=now,
            updated_at=now,
            created_by=data.created_by,
            updated_by=data.created_by,
            source=data.source,
        )

        # 4. Persist
        return await self._repo.add(profile)

    async def get(self, organization_id: UUID) -> OrganizationProfile:
        """Get organization by ID. Raises if not found."""
        profile = await self._repo.get(organization_id)
        if profile is None:
            raise OrganizationNotFoundError(organization_id)
        return profile

    async def update(
        self,
        organization_id: UUID,
        data: UpdateOrganizationCommand,
    ) -> OrganizationProfile:
        """Update an existing organization profile.

        Использует dataclasses.replace() вместо setattr
        — frozen dataclass гарантирует immutable identity.
        """
        existing = await self._repo.get_or_raise(organization_id)

        # Check if archived
        if existing.status.value == "archived" or existing.archived_at is not None:
            raise OrganizationArchivedError(organization_id)

        # Apply partial updates
        updated = self._apply_updates(existing, data)
        return await self._repo.update(updated)

    async def archive(self, data: ArchiveOrganizationCommand) -> OrganizationProfile:
        """Soft-delete organization profile (archive, не физическое удаление)."""
        existing = await self._repo.get_or_raise(data.organization_id)

        # Check if already archived
        if existing.archived_at is not None:
            raise OrganizationArchivedError(data.organization_id)

        now = self._clock.now()
        archived = existing.archive(
            updated_by=data.updated_by or existing.updated_by,
            archived_at=now,
        )
        return await self._repo.update(archived)

    async def list(
        self,
        limit: int = 100,
        offset: int = 0,
    ) -> list[OrganizationProfile]:
        """List all organizations with pagination."""
        return await self._repo.list(limit=limit, offset=offset)

    # ── helpers ─────────────────────────────────────────────────

    @staticmethod
    def _validate_inn(inn: str, entity_type: EntityType) -> bool:
        """Validate INN: length + optional checksum.

        TODO: INNValidator.validate_checksum() — реализовать после Stream 1,
        когда будет определён точный алгоритм проверки контрольной суммы.
        """
        if not inn.isdigit():
            return False
        if entity_type == EntityType.LEGAL:
            return len(inn) == 10
        if entity_type == EntityType.INDIVIDUAL:
            return len(inn) == 12
        return False

    @staticmethod
    def _apply_updates(
        existing: OrganizationProfile,
        data: UpdateOrganizationCommand,
    ) -> OrganizationProfile:
        """Apply partial updates using dataclasses.replace().

        Frozen dataclass → immutable identity: не setattr, а replace().
        Version increment — оптимистичная блокировка.
        """
        # Build dict of non-None fields from the command
        updates: dict = {}

        for field_name in data.__dataclass_fields__:
            value = getattr(data, field_name)
            if value is not None:
                updates[field_name] = value

        # updated_by is handled separately — pop it from updates to avoid duplication
        updates.pop("updated_by", None)

        # Version and timestamp are always set
        now = datetime.now(timezone.utc)

        return existing.with_update(
            updated_by=data.updated_by or existing.updated_by,
            updated_at=now,
            **updates,
        )
