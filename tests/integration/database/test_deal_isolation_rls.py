"""Tenant isolation for the Deal aggregate, proven under a NOBYPASSRLS role.

A superuser (or any role with BYPASSRLS) reads every tenant's rows regardless of
policy, so a run under such a role says nothing about isolation. These tests
require ``REALTOROS_RLS_DSN`` — a DSN for a login role with NOSUPERUSER
NOBYPASSRLS — and fail loudly if the DSN turns out to be privileged.
"""
import os
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from backend.domains.deal.models import Deal
from backend.platform.database.postgres_repository import create_repository

RLS_DSN = os.getenv("REALTOROS_RLS_DSN")

pytestmark = [
    pytest.mark.skipif(
        not RLS_DSN,
        reason=(
            "REALTOROS_RLS_DSN is not set: tenant isolation must be checked as a "
            "NOBYPASSRLS role; a superuser/BYPASSRLS run is not evidence."
        ),
    ),
    pytest.mark.asyncio,
]


@pytest.fixture
async def rls_session_factory():
    engine = create_async_engine(RLS_DSN, poolclass=NullPool)
    try:
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        await engine.dispose()


async def _bind(session, tenant_id, user_id) -> None:
    await session.execute(
        text("SELECT app.bind_session(:t, :u, 'USER')"),
        {"t": str(tenant_id), "u": str(user_id)},
    )


async def _assert_unprivileged(session) -> None:
    row = (
        await session.execute(
            text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user")
        )
    ).one()
    assert row.rolsuper is False and row.rolbypassrls is False, (
        "REALTOROS_RLS_DSN points at a superuser/BYPASSRLS role; such a run cannot prove isolation"
    )


async def _seed_deal(session_factory, tenant_id, user_id):
    property_id = uuid4()
    deal_id = uuid4()
    async with session_factory() as session:
        await _bind(session, tenant_id, user_id)
        await session.execute(
            text(
                """
                INSERT INTO app.properties
                    (property_id, tenant_id, property_type, status, address_raw, address_parsed,
                     created_by, updated_by)
                VALUES (:p, :t, 'APARTMENT', 'DRAFT', 'Москва, ул. Изоляционная, 1', '{}'::jsonb, :u, :u)
                """
            ),
            {"p": str(property_id), "t": str(tenant_id), "u": str(user_id)},
        )
        await session.execute(
            text(
                """
                INSERT INTO app.deals
                    (deal_id, tenant_id, deal_number, property_id, lead_agent_id,
                     transaction_price, created_by, updated_by)
                VALUES (:d, :t, :n, :p, :u, 1000, :u, :u)
                """
            ),
            {
                "d": str(deal_id),
                "t": str(tenant_id),
                "n": f"D-{deal_id.hex[:8]}",
                "p": str(property_id),
                "u": str(user_id),
            },
        )
        await session.commit()
    return property_id, deal_id


async def test_tenant_b_cannot_read_or_modify_tenant_a_deal(
    session_factory, rls_session_factory, seeded_tenants_and_users
):
    tenant_a = seeded_tenants_and_users["tenant_a"]
    tenant_b = seeded_tenants_and_users["tenant_b"]
    user_a = seeded_tenants_and_users["user_a"]
    user_b = seeded_tenants_and_users["user_b"]

    _, deal_id = await _seed_deal(session_factory, tenant_a, user_a)

    async with rls_session_factory() as session:
        await _assert_unprivileged(session)
        await _bind(session, tenant_b, user_b)

        visible = (
            await session.execute(
                text("SELECT count(*) FROM app.deals WHERE deal_id = :d"), {"d": str(deal_id)}
            )
        ).scalar_one()
        assert visible == 0, "tenant B can read tenant A's deal"

        updated = await session.execute(
            text("UPDATE app.deals SET deal_stage = 'CANCELLED' WHERE deal_id = :d"),
            {"d": str(deal_id)},
        )
        assert updated.rowcount == 0, "tenant B modified tenant A's deal"
        await session.rollback()

    # The repository path must not leak either: get_by_id returns None for a row
    # filtered out by RLS (postgres_repository.py:146-147).
    async with rls_session_factory() as session:
        await _assert_unprivileged(session)
        await _bind(session, tenant_b, user_b)
        repo = create_repository(session, Deal, actor_id=user_b)
        assert await repo.get_by_id(deal_id) is None, "tenant B read tenant A's deal via the repository"
        assert await repo.list_by_tenant(tenant_a) == [], "tenant B listed tenant A's deals"

    async with session_factory() as session:
        await _bind(session, tenant_a, user_a)
        stage = (
            await session.execute(
                text("SELECT deal_stage::text AS deal_stage FROM app.deals WHERE deal_id = :d"),
                {"d": str(deal_id)},
            )
        ).mappings().one()["deal_stage"]
        assert stage == "INITIATION", "tenant A's deal was modified by another tenant"


async def test_tenant_a_reads_its_own_deal_under_rls(
    session_factory, rls_session_factory, seeded_tenants_and_users
):
    """Negative control: the policies must not blind a tenant to its own deal."""
    tenant_a = seeded_tenants_and_users["tenant_a"]
    user_a = seeded_tenants_and_users["user_a"]

    _, deal_id = await _seed_deal(session_factory, tenant_a, user_a)

    async with rls_session_factory() as session:
        await _assert_unprivileged(session)
        await _bind(session, tenant_a, user_a)
        repo = create_repository(session, Deal, actor_id=user_a)
        loaded = await repo.get_by_id(deal_id)
        assert loaded is not None
        assert loaded.id == deal_id
        assert loaded.deal_stage == "INITIATION"


async def test_unbound_session_sees_no_deals(
    session_factory, rls_session_factory, seeded_tenants_and_users
):
    """A session without a bound tenant must not see tenant-scoped rows."""
    await _seed_deal(session_factory, seeded_tenants_and_users["tenant_a"], seeded_tenants_and_users["user_a"])

    async with rls_session_factory() as session:
        await _assert_unprivileged(session)
        count = (await session.execute(text("SELECT count(*) FROM app.deals"))).scalar_one()
        assert count == 0, "an unbound session must not see tenant-scoped deals"


async def test_deals_rls_enabled_and_forced(rls_session_factory):
    """app.deals must have both RLS and FORCE RLS so the table owner cannot bypass it."""
    async with rls_session_factory() as session:
        await _assert_unprivileged(session)
        row = (
            await session.execute(
                text(
                    """
                    SELECT c.relrowsecurity, c.relforcerowsecurity
                    FROM pg_class c
                    JOIN pg_namespace n ON n.oid = c.relnamespace
                    WHERE n.nspname = 'app' AND c.relname = 'deals'
                    """
                )
            )
        ).one()
        assert row.relrowsecurity is True, "RLS is not enabled on app.deals"
        assert row.relforcerowsecurity is True, "FORCE RLS is not set on app.deals"
