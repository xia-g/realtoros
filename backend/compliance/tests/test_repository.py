"""Tests for SQLAlchemyOrganizationProfileRepository.

Integration tests — require asyncpg + SQLAlchemy.
Uses in-memory SQLite for lightweight testing or marks as
skip if no database is available.
"""

from __future__ import annotations

import uuid as uuid_mod
from datetime import datetime, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from compliance.domain.enums import (
    EntityType,
    OrganizationStatus,
    RegionSystem,
    ReportingPeriod,
    TaxRegime,
)
from compliance.domain.errors import OrganizationNotFoundError
from compliance.domain.models import OrganizationProfile
from compliance.infrastructure.persistence.repository import (
    SQLAlchemyOrganizationProfileRepository,
)
from compliance.infrastructure.persistence.tables import Base, OrganizationProfileTable


# ── Fixtures ─────────────────────────────────────────────────────


@pytest.fixture
async def session():
    """Create a fresh in-memory SQLite database for each test."""
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        echo=False,
    )

    # Remove PostgreSQL schema for SQLite compatibility
    for table in list(Base.metadata.tables.values()):
        table.schema = None

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async_session = async_sessionmaker(
        engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )

    async with async_session() as s:
        yield s

    await engine.dispose()


@pytest.fixture
def repo(session: AsyncSession) -> SQLAlchemyOrganizationProfileRepository:
    return SQLAlchemyOrganizationProfileRepository(session)


@pytest.fixture
def sample_profile() -> OrganizationProfile:
    return OrganizationProfile(
        organization_id=uuid_mod.uuid4(),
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
        version=1,
        created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
        created_by="test@example.com",
        updated_by="test@example.com",
        source="api",
    )


# ── Tests ────────────────────────────────────────────────────────


class TestSQLAlchemyRepository:
    """Integration tests for SQLAlchemyOrganizationProfileRepository."""

    async def test_add_and_get(
        self,
        repo: SQLAlchemyOrganizationProfileRepository,
        sample_profile: OrganizationProfile,
    ):
        saved = await repo.add(sample_profile)
        assert saved.organization_id == sample_profile.organization_id

        loaded = await repo.get(sample_profile.organization_id)
        assert loaded is not None
        assert loaded.name == sample_profile.name
        assert loaded.inn == sample_profile.inn
        assert loaded.entity_type == EntityType.LEGAL
        assert loaded.tax_regime == TaxRegime.USN_INCOME
        assert loaded.version == 1
        assert loaded.status == OrganizationStatus.ACTIVE

    async def test_get_or_raise_found(
        self,
        repo: SQLAlchemyOrganizationProfileRepository,
        sample_profile: OrganizationProfile,
    ):
        await repo.add(sample_profile)
        loaded = await repo.get_or_raise(sample_profile.organization_id)
        assert loaded is not None

    async def test_get_or_raise_not_found(
        self,
        repo: SQLAlchemyOrganizationProfileRepository,
    ):
        with pytest.raises(OrganizationNotFoundError):
            await repo.get_or_raise(uuid_mod.uuid4())

    async def test_update(
        self,
        repo: SQLAlchemyOrganizationProfileRepository,
        sample_profile: OrganizationProfile,
    ):
        await repo.add(sample_profile)

        # Create updated version
        now = datetime.now(timezone.utc)
        updated = sample_profile.with_update(
            updated_by="admin",
            updated_at=now,
            name="Новое название",
        )
        result = await repo.update(updated)
        assert result.name == "Новое название"
        assert result.version == 2

        # Verify persistence
        loaded = await repo.get(sample_profile.organization_id)
        assert loaded is not None
        assert loaded.name == "Новое название"
        assert loaded.version == 2

    async def test_update_not_found(
        self,
        repo: SQLAlchemyOrganizationProfileRepository,
        sample_profile: OrganizationProfile,
    ):
        with pytest.raises(OrganizationNotFoundError):
            await repo.update(sample_profile)

    async def test_find_by_inn(
        self,
        repo: SQLAlchemyOrganizationProfileRepository,
        sample_profile: OrganizationProfile,
    ):
        await repo.add(sample_profile)
        found = await repo.find_by_inn("7812345678")
        assert found is not None
        assert found.organization_id == sample_profile.organization_id

        not_found = await repo.find_by_inn("0000000000")
        assert not_found is None

    async def test_list_pagination(
        self,
        repo: SQLAlchemyOrganizationProfileRepository,
    ):
        # Add 3 profiles
        for i in range(3):
            profile = OrganizationProfile(
                organization_id=uuid_mod.uuid4(),
                name=f"Company {i}",
                entity_type=EntityType.LEGAL,
                inn=f"{1234567890 + i:010d}",
                tax_regime=TaxRegime.OSN,
                has_employees=False,
                has_vat=False,
                region_code="50",
                region_system=RegionSystem.OKATO,
                reporting_period=ReportingPeriod.YEARLY,
                settings={},
                version=1,
                created_at=datetime.now(timezone.utc),
                updated_at=datetime.now(timezone.utc),
                created_by="user",
                updated_by="user",
                source="api",
            )
            await repo.add(profile)

        all_items = await repo.list(limit=10, offset=0)
        assert len(all_items) == 3

        # Pagination
        page1 = await repo.list(limit=2, offset=0)
        assert len(page1) == 2

        page2 = await repo.list(limit=2, offset=2)
        assert len(page2) == 1

    async def test_archive(
        self,
        repo: SQLAlchemyOrganizationProfileRepository,
        session: AsyncSession,
        sample_profile: OrganizationProfile,
    ):
        await repo.add(sample_profile)

        # Archive via service-style approach: create a new domain model,
        # then use repo.update() to persist it
        now = datetime.now(timezone.utc)
        archived_profile = sample_profile.archive(
            updated_by="admin",
            archived_at=now,
        )
        result = await repo.update(archived_profile)
        assert result.status == OrganizationStatus.ARCHIVED
        assert result.archived_at is not None
        await session.flush()
        # Force refresh from DB to ensure proper de-serialization
        await session.refresh(
            (await session.get(OrganizationProfileTable, sample_profile.organization_id))
        )

        # Verify archived via exists
        exists = await repo.exists(sample_profile.organization_id)
        assert exists is False

        # Get should still return it (no filter)
        loaded = await repo.get(sample_profile.organization_id)
        assert loaded is not None
        assert loaded.status == OrganizationStatus.ARCHIVED
        assert loaded.archived_at is not None

    async def test_exists(
        self,
        repo: SQLAlchemyOrganizationProfileRepository,
        sample_profile: OrganizationProfile,
    ):
        assert await repo.exists(sample_profile.organization_id) is False

        await repo.add(sample_profile)
        assert await repo.exists(sample_profile.organization_id) is True

    async def test_inn_unique_constraint(
        self,
        repo: SQLAlchemyOrganizationProfileRepository,
        session: AsyncSession,
        sample_profile: OrganizationProfile,
    ):
        # In SQLite, unique constraint is enforced at the DB level
        # Since we use dict-based default, we need to create with different ID but same INN
        await repo.add(sample_profile)
        await session.flush()

        duplicate = OrganizationProfile(
            organization_id=uuid_mod.uuid4(),
            name="Duplicate INN",
            entity_type=EntityType.LEGAL,
            inn="7812345678",  # same INN
            tax_regime=TaxRegime.OSN,
            has_employees=False,
            has_vat=False,
            region_code="50",
            region_system=RegionSystem.OKATO,
            reporting_period=ReportingPeriod.YEARLY,
            settings={},
            version=1,
            created_at=datetime.now(timezone.utc),
            updated_at=datetime.now(timezone.utc),
            created_by="user",
            updated_by="user",
            source="api",
        )

        with pytest.raises(Exception):  # IntegrityError or similar
            await repo.add(duplicate)
            await session.flush()
