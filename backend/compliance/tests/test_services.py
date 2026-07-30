"""Tests for OrganizationProfileService — application layer.

Uses in-memory repository for testing without database.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from uuid import UUID, uuid4

import pytest

from compliance.application.commands import (
    ArchiveOrganizationCommand,
    CreateOrganizationCommand,
    UpdateOrganizationCommand,
)
from compliance.application.interfaces import (
    Clock,
    IOrganizationProfileRepository,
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
    OrganizationArchivedError,
    OrganizationNotFoundError,
)
from compliance.domain.models import OrganizationProfile


# ── In-Memory Repository ─────────────────────────────────────────


class InMemoryOrganizationProfileRepository(IOrganizationProfileRepository):
    """In-memory repository for testing.

    Simulates a database with dict storage.
    """

    def __init__(self) -> None:
        self._store: dict[UUID, OrganizationProfile] = {}
        self._inn_index: dict[str, UUID] = {}

    async def add(self, profile: OrganizationProfile) -> OrganizationProfile:
        self._store[profile.organization_id] = profile
        self._inn_index[profile.inn] = profile.organization_id
        return profile

    async def update(self, profile: OrganizationProfile) -> OrganizationProfile:
        if profile.organization_id not in self._store:
            raise OrganizationNotFoundError(profile.organization_id)
        old = self._store[profile.organization_id]
        if old.inn != profile.inn:
            self._inn_index.pop(old.inn, None)
            self._inn_index[profile.inn] = profile.organization_id
        self._store[profile.organization_id] = profile
        return profile

    async def archive(self, organization_id: UUID) -> None:
        if organization_id in self._store:
            from datetime import datetime, timezone

            old = self._store[organization_id]
            archived = OrganizationProfile(
                organization_id=old.organization_id,
                name=old.name,
                entity_type=old.entity_type,
                inn=old.inn,
                tax_regime=old.tax_regime,
                has_employees=old.has_employees,
                has_vat=old.has_vat,
                region_code=old.region_code,
                region_system=old.region_system,
                reporting_period=old.reporting_period,
                settings=old.settings,
                version=old.version + 1,
                status=OrganizationStatus.ARCHIVED,
                archived_at=datetime.now(timezone.utc),
                created_at=old.created_at,
                updated_at=datetime.now(timezone.utc),
                created_by=old.created_by,
                updated_by=old.updated_by,
                source=old.source,
            )
            self._store[organization_id] = archived

    async def get(self, organization_id: UUID) -> OrganizationProfile | None:
        return self._store.get(organization_id)

    async def get_or_raise(self, organization_id: UUID) -> OrganizationProfile:
        profile = self._store.get(organization_id)
        if profile is None:
            raise OrganizationNotFoundError(organization_id)
        return profile

    async def find_by_inn(self, inn: str) -> OrganizationProfile | None:
        org_id = self._inn_index.get(inn)
        if org_id is None:
            return None
        return self._store.get(org_id)

    async def exists(self, organization_id: UUID) -> bool:
        profile = self._store.get(organization_id)
        if profile is None:
            return False
        return profile.archived_at is None

    async def list(
        self, limit: int = 100, offset: int = 0
    ) -> list[OrganizationProfile]:
        all_profiles = sorted(
            self._store.values(), key=lambda p: p.name
        )
        return all_profiles[offset : offset + limit]


class TestClock(Clock):
    """Clock implementation for tests — returns fixed time."""

    def __init__(self, fixed_time: datetime | None = None) -> None:
        self._fixed = fixed_time or datetime(2026, 7, 23, 10, 0, 0, tzinfo=timezone.utc)

    def now(self) -> datetime:
        return self._fixed


# ── Fixtures ─────────────────────────────────────────────────────


@pytest.fixture
def repo() -> InMemoryOrganizationProfileRepository:
    return InMemoryOrganizationProfileRepository()


@pytest.fixture
def clock() -> TestClock:
    return TestClock()


@pytest.fixture
def service(repo: InMemoryOrganizationProfileRepository, clock: TestClock) -> OrganizationProfileService:
    return OrganizationProfileService(repo=repo, clock=clock)


@pytest.fixture
def create_cmd() -> CreateOrganizationCommand:
    return CreateOrganizationCommand(
        name='ООО "Риэлторос"',
        entity_type=EntityType.LEGAL,
        inn="7812345678",
        tax_regime=TaxRegime.USN_INCOME,
        has_employees=True,
        has_vat=False,
        region_code="78",
        region_system=RegionSystem.OKATO,
        reporting_period=ReportingPeriod.YEARLY,
        settings={"usn_rate": 6.0},
        created_by="test@example.com",
        source="api",
    )


# ── Test: Create ─────────────────────────────────────────────────


class TestCreateOrganization:
    """Tests for create organization use case."""

    async def test_create_success(self, service: OrganizationProfileService, create_cmd: CreateOrganizationCommand):
        profile = await service.create(create_cmd)
        assert profile.name == 'ООО "Риэлторос"'
        assert profile.inn == "7812345678"
        assert profile.version == 1
        assert profile.status == OrganizationStatus.ACTIVE
        assert profile.created_by == "test@example.com"
        assert profile.source == "api"
        assert profile.created_at == profile.updated_at

    async def test_create_generates_id(self, service: OrganizationProfileService):
        cmd = CreateOrganizationCommand(
            name="Test",
            entity_type=EntityType.LEGAL,
            inn="1234567890",
            tax_regime=TaxRegime.OSN,
            created_by="user",
        )
        profile = await service.create(cmd)
        assert profile.organization_id is not None
        assert isinstance(profile.organization_id, UUID)

    async def test_create_uses_provided_id(self, service: OrganizationProfileService):
        org_id = uuid4()
        cmd = CreateOrganizationCommand(
            name="Test",
            entity_type=EntityType.LEGAL,
            inn="1111111111",
            tax_regime=TaxRegime.OSN,
            organization_id=org_id,
            created_by="user",
        )
        profile = await service.create(cmd)
        assert profile.organization_id == org_id

    async def test_create_duplicate_inn_raises(
        self,
        service: OrganizationProfileService,
        create_cmd: CreateOrganizationCommand,
    ):
        await service.create(create_cmd)
        with pytest.raises(DuplicateInnError):
            await service.create(create_cmd)

    async def test_create_invalid_inn_raises(
        self,
        service: OrganizationProfileService,
    ):
        cmd = CreateOrganizationCommand(
            name="Test",
            entity_type=EntityType.LEGAL,
            inn="123",  # too short
            tax_regime=TaxRegime.OSN,
            created_by="user",
        )
        with pytest.raises(InvalidInnError):
            await service.create(cmd)

    async def test_create_individual_ip_12_digits(
        self,
        service: OrganizationProfileService,
    ):
        cmd = CreateOrganizationCommand(
            name="ИП Иванов",
            entity_type=EntityType.INDIVIDUAL,
            inn="123456789012",
            tax_regime=TaxRegime.SELF_EMPLOYED,
            created_by="user",
        )
        profile = await service.create(cmd)
        assert profile.inn == "123456789012"
        assert profile.entity_type == EntityType.INDIVIDUAL


# ── Test: Get ────────────────────────────────────────────────────


class TestGetOrganization:
    """Tests for get organization use case."""

    async def test_get_success(
        self,
        service: OrganizationProfileService,
        create_cmd: CreateOrganizationCommand,
    ):
        created = await service.create(create_cmd)
        fetched = await service.get(created.organization_id)
        assert fetched.organization_id == created.organization_id
        assert fetched.name == created.name

    async def test_get_not_found_raises(
        self,
        service: OrganizationProfileService,
    ):
        with pytest.raises(OrganizationNotFoundError):
            await service.get(uuid4())


# ── Test: Update ─────────────────────────────────────────────────


class TestUpdateOrganization:
    """Tests for update organization use case."""

    async def test_update_success(
        self,
        service: OrganizationProfileService,
        create_cmd: CreateOrganizationCommand,
    ):
        created = await service.create(create_cmd)
        cmd = UpdateOrganizationCommand(
            name="Новое название",
            updated_by="admin@example.com",
        )
        updated = await service.update(created.organization_id, cmd)
        assert updated.name == "Новое название"
        assert updated.version == 2
        assert updated.updated_by == "admin@example.com"
        assert updated.organization_id == created.organization_id

    async def test_update_partial(
        self,
        service: OrganizationProfileService,
        create_cmd: CreateOrganizationCommand,
    ):
        created = await service.create(create_cmd)
        cmd = UpdateOrganizationCommand(
            has_vat=True,
            updated_by="admin",
        )
        updated = await service.update(created.organization_id, cmd)
        assert updated.name == created.name  # unchanged
        assert updated.has_vat is True  # changed
        assert updated.version == 2

    async def test_update_not_found_raises(
        self,
        service: OrganizationProfileService,
    ):
        cmd = UpdateOrganizationCommand(name="Test", updated_by="user")
        with pytest.raises(OrganizationNotFoundError):
            await service.update(uuid4(), cmd)


# ── Test: Archive ────────────────────────────────────────────────


class TestArchiveOrganization:
    """Tests for archive (soft-delete) use case."""

    async def test_archive_success(
        self,
        service: OrganizationProfileService,
        create_cmd: CreateOrganizationCommand,
    ):
        created = await service.create(create_cmd)
        cmd = ArchiveOrganizationCommand(
            organization_id=created.organization_id,
            updated_by="admin",
        )
        archived = await service.archive(cmd)
        assert archived.status == OrganizationStatus.ARCHIVED
        assert archived.archived_at is not None
        assert archived.version == 2

    async def test_archive_twice_raises(
        self,
        service: OrganizationProfileService,
        create_cmd: CreateOrganizationCommand,
    ):
        created = await service.create(create_cmd)
        cmd = ArchiveOrganizationCommand(
            organization_id=created.organization_id,
        )
        await service.archive(cmd)
        with pytest.raises(OrganizationArchivedError):
            await service.archive(cmd)

    async def test_archive_not_found_raises(
        self,
        service: OrganizationProfileService,
    ):
        cmd = ArchiveOrganizationCommand(organization_id=uuid4())
        with pytest.raises(OrganizationNotFoundError):
            await service.archive(cmd)


# ── Test: List ───────────────────────────────────────────────────


class TestListOrganizations:
    """Tests for list organizations use case."""

    async def test_list_empty(self, service: OrganizationProfileService):
        profiles = await service.list()
        assert profiles == []

    async def test_list_with_data(
        self,
        service: OrganizationProfileService,
        create_cmd: CreateOrganizationCommand,
    ):
        await service.create(create_cmd)
        cmd2 = CreateOrganizationCommand(
            name="ООО Тест",
            entity_type=EntityType.LEGAL,
            inn="1111111111",
            tax_regime=TaxRegime.OSN,
            created_by="user",
        )
        await service.create(cmd2)
        profiles = await service.list()
        assert len(profiles) == 2

    async def test_list_pagination(
        self,
        service: OrganizationProfileService,
    ):
        for i in range(5):
            await service.create(
                CreateOrganizationCommand(
                    name=f"Company {i}",
                    entity_type=EntityType.LEGAL,
                    inn=f"{1234567890 + i}",
                    tax_regime=TaxRegime.OSN,
                    created_by="user",
                )
            )
        page1 = await service.list(limit=2, offset=0)
        assert len(page1) == 2
        page2 = await service.list(limit=2, offset=2)
        assert len(page2) == 2
        page3 = await service.list(limit=2, offset=4)
        assert len(page3) == 1
