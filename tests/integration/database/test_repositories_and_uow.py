"""Tests for Domain Repositories and PostgresUnitOfWork: CRUD, optimistic concurrency, and soft delete."""
import random
from decimal import Decimal
from uuid import uuid4
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import async_sessionmaker, AsyncSession

from backend.domains.organization.models import Organization
from backend.domains.crm.models import Client
from backend.domains.property.models import Property
from backend.domains.deal.models import Deal
from backend.platform.database.postgres_repository import create_repository
from backend.platform.database.postgres_uow import PostgresUnitOfWork
from backend.platform.errors.base import ConcurrencyError


def _sqlstate(error: DBAPIError) -> str:
    """SQLSTATE of a DBAPI error, across the asyncpg wrapper's attributes."""
    orig = getattr(error, "orig", None)
    return str(getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None) or "")

@pytest.mark.asyncio
async def test_uow_transactional_commit(
    session_factory: async_sessionmaker[AsyncSession],
    seeded_tenants_and_users: dict,
):
    """Verify PostgresUnitOfWork commits state and outbox events atomically."""
    tenant_a = seeded_tenants_and_users["tenant_a"]
    user_a = seeded_tenants_and_users["user_a"]
    org_id = uuid4()
    rand_inn = f"77{random.randint(10000000, 99999999)}"

    org = Organization(
        id=org_id,
        tenant_id=tenant_a,
        version=1,
        name="UOW Test Agency",
        inn=rand_inn,
    )

    class TestEvent:
        def __init__(self, t_id, agg_id):
            self.event_id = uuid4()
            self.tenant_id = t_id
            self.aggregate_type = "Organization"
            self.aggregate_id = agg_id
            self.event_type = "OrganizationCreated"
            self.event_version = "1.0.0"
            self.payload = {"name": "UOW Test Agency"}

    uow = PostgresUnitOfWork(session_factory=session_factory, tenant_id=tenant_a, user_id=user_a)
    async with uow:
        repo = create_repository(uow.session, Organization)
        await repo.save(org)
        uow.stage_event(TestEvent(tenant_a, org_id))
        await uow.commit()

    # Verify aggregate saved
    async with session_factory() as session:
        await session.execute(text("SELECT app.bind_session(:t, :u, 'SERVICE', 'test')"), {"t": str(tenant_a), "u": str(user_a)})
        repo = create_repository(session, Organization)
        loaded = await repo.get_by_id(org_id)
        assert loaded is not None
        assert loaded.name == "UOW Test Agency"

@pytest.mark.asyncio
async def test_uow_rollback_on_exception(
    session_factory: async_sessionmaker[AsyncSession],
    seeded_tenants_and_users: dict,
):
    """Verify PostgresUnitOfWork rolls back all changes if an exception occurs."""
    tenant_a = seeded_tenants_and_users["tenant_a"]
    user_a = seeded_tenants_and_users["user_a"]
    org_id = uuid4()
    rand_inn = f"77{random.randint(10000000, 99999999)}"

    org = Organization(
        id=org_id,
        tenant_id=tenant_a,
        version=1,
        name="Rollback Agency",
        inn=rand_inn,
    )

    try:
        async with PostgresUnitOfWork(session_factory=session_factory, tenant_id=tenant_a, user_id=user_a) as uow:
            repo = create_repository(uow.session, Organization)
            await repo.save(org)
            raise ValueError("Simulated unexpected failure during processing")
    except ValueError:
        pass

    # Verify aggregate was NOT committed
    async with session_factory() as session:
        await session.execute(text("SELECT app.bind_session(:t, :u, 'SERVICE', 'test')"), {"t": str(tenant_a), "u": str(user_a)})
        repo = create_repository(session, Organization)
        loaded = await repo.get_by_id(org_id)
        assert loaded is None, "Rollback failed: aggregate was saved despite exception!"

@pytest.mark.asyncio
async def test_optimistic_concurrency_conflict(
    session_factory: async_sessionmaker[AsyncSession],
    seeded_tenants_and_users: dict,
):
    """Verify optimistic concurrency control raises ConcurrencyError on stale version."""
    tenant_a = seeded_tenants_and_users["tenant_a"]
    user_a = seeded_tenants_and_users["user_a"]
    org_id = uuid4()
    rand_inn = f"77{random.randint(10000000, 99999999)}"

    org = Organization(id=org_id, tenant_id=tenant_a, version=1, name="Original Name", inn=rand_inn)
    async with PostgresUnitOfWork(session_factory=session_factory, tenant_id=tenant_a, user_id=user_a) as uow:
        repo = create_repository(uow.session, Organization)
        await repo.save(org)
        await uow.commit()

    # Attempt to save stale version 1
    stale_update = Organization(id=org_id, tenant_id=tenant_a, version=1, name="Stale Update", inn=rand_inn)
    async with session_factory() as session:
        await session.execute(text("SELECT app.bind_session(:t, :u, 'SERVICE', 'test')"), {"t": str(tenant_a), "u": str(user_a)})
        repo = create_repository(session, Organization)
        with pytest.raises(ConcurrencyError):
            await repo.save(stale_update)

@pytest.mark.rls
@pytest.mark.asyncio
async def test_soft_delete_refused_by_rls_policy(
    session_factory: async_sessionmaker[AsyncSession],
    seeded_tenants_and_users: dict,
):
    """The frozen RLS policy does not permit soft-deleting an organization.

    ``tenant_read_not_deleted`` is a RESTRICTIVE policy whose USING expression
    PostgreSQL applies to the new row of an UPDATE, so setting ``deleted_at``
    violates it and the statement fails with 42501. That is the policy's declared
    behaviour, not a defect of the soft-delete implementation: nothing is written,
    the row keeps its version and stays readable. Permitting the operation needs
    an explicit UPDATE policy and a separate architectural decision.
    """
    tenant_a = seeded_tenants_and_users["tenant_a"]
    user_a = seeded_tenants_and_users["user_a"]
    org_id = uuid4()
    rand_inn = f"77{random.randint(10000000, 99999999)}"

    org = Organization(id=org_id, tenant_id=tenant_a, version=1, name="To Delete Agency", inn=rand_inn)
    async with PostgresUnitOfWork(session_factory=session_factory, tenant_id=tenant_a, user_id=user_a) as uow:
        repo = create_repository(uow.session, Organization)
        await repo.save(org)
        await uow.commit()

    async with session_factory() as session:
        await session.execute(text("SELECT app.bind_session(:t, :u, 'SERVICE', 'test')"), {"t": str(tenant_a), "u": str(user_a)})
        repo = create_repository(session, Organization)
        with pytest.raises(DBAPIError) as excinfo:
            await repo.delete(org_id)
        await session.rollback()

    assert _sqlstate(excinfo.value) == "42501", (
        f"soft delete must be refused by RLS with SQLSTATE 42501, got {excinfo.value!r}"
    )

    async with session_factory() as session:
        await session.execute(text("SELECT app.bind_session(:t, :u, 'SERVICE', 'test')"), {"t": str(tenant_a), "u": str(user_a)})
        row = (await session.execute(text("""
            SELECT deleted_at, version FROM app.organizations WHERE organization_id = :id;
        """), {"id": str(org_id)})).mappings().one()
        assert row["deleted_at"] is None, "the refused UPDATE must not write deleted_at"
        assert row["version"] == 1, "the refused UPDATE must not bump the version"

        repo = create_repository(session, Organization)
        assert await repo.get_by_id(org_id) is not None


@pytest.mark.asyncio
async def test_soft_delete_and_retrieval(
    privileged_session_factory: async_sessionmaker[AsyncSession],
    seeded_tenants_and_users: dict,
):
    """Verify soft deletion writes the canonical ``deleted_at`` column.

    ``app.organizations`` has no ``is_deleted`` column: the contract is
    ``deleted_at TIMESTAMPTZ NULL``. The AOR mapper exposes ``is_deleted``
    only as a Python-side derivation, so the assertion reads the column
    itself, not the derived attribute. Default reads filter the row out;
    ``include_deleted=True`` still returns it.

    Runs in a privileged session: under a NOBYPASSRLS role the frozen policy
    refuses the UPDATE before this behaviour is reached, as proven by
    ``test_soft_delete_refused_by_rls_policy``.
    """
    tenant_a = seeded_tenants_and_users["tenant_a"]
    user_a = seeded_tenants_and_users["user_a"]
    org_id = uuid4()
    rand_inn = f"77{random.randint(10000000, 99999999)}"

    org = Organization(id=org_id, tenant_id=tenant_a, version=1, name="To Delete Agency", inn=rand_inn)
    async with PostgresUnitOfWork(session_factory=privileged_session_factory, tenant_id=tenant_a, user_id=user_a) as uow:
        repo = create_repository(uow.session, Organization)
        await repo.save(org)
        await repo.delete(org_id)
        await uow.commit()

    async with privileged_session_factory() as session:
        await session.execute(text("SELECT app.bind_session(:t, :u, 'SERVICE', 'test')"), {"t": str(tenant_a), "u": str(user_a)})
        repo = create_repository(session, Organization)
        assert await repo.get_by_id(org_id) is None
        with_del = await repo.get_by_id(org_id, include_deleted=True)
        assert with_del is not None
        row = (
            await session.execute(
                text("SELECT deleted_at FROM app.organizations WHERE organization_id = :id"),
                {"id": org_id},
            )
        ).mappings().first()
        assert row is not None
        assert row["deleted_at"] is not None, "soft delete must write canonical deleted_at"


@pytest.mark.asyncio
async def test_deal_repository_round_trip_canonical_columns(
    session_factory: async_sessionmaker[AsyncSession],
    seeded_tenants_and_users: dict,
):
    """Deal persists to app.deals through canonical columns only, with actor attribution."""
    tenant_a = seeded_tenants_and_users["tenant_a"]
    user_a = seeded_tenants_and_users["user_a"]
    property_id = uuid4()

    async with session_factory() as session:
        await session.execute(
            text("SELECT app.bind_session(:t, :u, 'SERVICE', 'test')"),
            {"t": str(tenant_a), "u": str(user_a)},
        )
        await session.execute(
            text(
                """
                INSERT INTO app.properties
                    (property_id, tenant_id, property_type, status, address_raw, address_parsed, created_by, updated_by)
                VALUES (:p, :t, 'APARTMENT', 'DRAFT', 'Москва, ул. Тестовая, 1', '{}'::jsonb, :u, :u)
                """
            ),
            {"p": str(property_id), "t": str(tenant_a), "u": str(user_a)},
        )
        await session.commit()

    deal = Deal(
        tenant_id=tenant_a,
        deal_number=f"D-{property_id.hex[:8]}",
        property_id=property_id,
        lead_agent_id=user_a,
        transaction_price=18500000.0,
    )

    async with session_factory() as session:
        await session.execute(
            text("SELECT app.bind_session(:t, :u, 'SERVICE', 'test')"),
            {"t": str(tenant_a), "u": str(user_a)},
        )
        repo = create_repository(session, Deal, actor_id=user_a)
        await repo.save(deal)
        await session.commit()

    async with session_factory() as session:
        await session.execute(
            text("SELECT app.bind_session(:t, :u, 'SERVICE', 'test')"),
            {"t": str(tenant_a), "u": str(user_a)},
        )
        repo = create_repository(session, Deal, actor_id=user_a)
        loaded = await repo.get_by_id(deal.id)
        assert loaded is not None
        assert loaded.deal_stage == "INITIATION"
        assert loaded.property_id == property_id
        assert loaded.lead_agent_id == user_a
        assert loaded.transaction_price == Decimal("18500000")

        row = (
            await session.execute(
                text(
                    "SELECT deal_stage::text AS deal_stage, created_by, updated_by"
                    " FROM app.deals WHERE deal_id = :d"
                ),
                {"d": str(deal.id)},
            )
        ).mappings().one()
        assert row["deal_stage"] == "INITIATION"
        assert str(row["created_by"]) == str(user_a)
        assert str(row["updated_by"]) == str(user_a)

    async with session_factory() as session:
        await session.execute(
            text("SELECT app.bind_session(:t, :u, 'SERVICE', 'test')"),
            {"t": str(tenant_a), "u": str(user_a)},
        )
        repo = create_repository(session, Deal, actor_id=user_a)
        loaded = await repo.get_by_id(deal.id)
        loaded.transaction_price = Decimal("19000000")
        loaded.increment_version()
        await repo.save(loaded)
        await session.commit()

    async with session_factory() as session:
        await session.execute(
            text("SELECT app.bind_session(:t, :u, 'SERVICE', 'test')"),
            {"t": str(tenant_a), "u": str(user_a)},
        )
        row = (
            await session.execute(
                text(
                    "SELECT deal_stage::text AS deal_stage, transaction_price, version"
                    " FROM app.deals WHERE deal_id = :d"
                ),
                {"d": str(deal.id)},
            )
        ).mappings().one()
        assert row["deal_stage"] == "INITIATION", "no stage transition is approved yet"
        assert row["transaction_price"] == Decimal("19000000")
        assert row["version"] == 2
