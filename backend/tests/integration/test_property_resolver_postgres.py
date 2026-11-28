"""Real-PostgreSQL test — PropertyResolver creation (Epic 3 enrichment).

The resolver used to insert ``total_area=0`` and a lowercase ``property_type``,
which the canonical schema rejects (``ck_properties_area``, ``ck_properties_type``),
and never set ``tenant_id`` at all — so the deal-enrichment path was dead code.
This test creates a Property through the resolver on the canonical schema under
a NON-superuser NOBYPASSRLS role with ``app.current_tenant_id`` bound:

- the row is stamped with the trusted tenant;
- an unknown area stays NULL while the row is a DRAFT;
- the type is stored in the canonical enum casing;
- another tenant cannot see the row.
"""

from __future__ import annotations

import uuid

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from backend.services.deal_context_resolution.models import ResolutionStatus
from backend.services.deal_context_resolution.property_resolver import PropertyResolver
from backend.tests.integration.test_deal_knowledge_sync_postgres import (
    _async_dsn,
    _sync,
    _to_async,
    _with_password,
)

TEST_ROLE = "property_resolver_rls_test"


@pytest.fixture(scope="function")
def pg_dsn():
    raw = _async_dsn()
    if not raw:
        pytest.skip("no PostgreSQL DSN (set REALTOROS_E2E_DSN or DATABASE_URL)")
    dsn = _sync(raw)
    try:
        import psycopg2

        conn = psycopg2.connect(dsn)
    except Exception as exc:  # pragma: no cover - environment dependent
        pytest.skip(f"PostgreSQL not reachable: {exc}")
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT to_regclass('app.properties')")
            if cur.fetchone()[0] is None:
                pytest.skip("canonical schema not present in this database")
    finally:
        conn.close()
    return dsn


@pytest.fixture
def seeded(pg_dsn):
    import psycopg2

    tenant_a, tenant_b = uuid.uuid4(), uuid.uuid4()
    password = uuid.uuid4().hex
    address = f"ул. Резолверная, {tenant_a.hex[:6]}"

    admin = psycopg2.connect(pg_dsn)
    admin.autocommit = True
    try:
        with admin.cursor() as cur:
            for tid in (tenant_a, tenant_b):
                cur.execute(
                    "SELECT set_config('app.current_tenant_id', %s, false)", (str(tid),)
                )
                cur.execute(
                    "SELECT set_config('app.current_actor_type', 'SERVICE', false)"
                )
                cur.execute(
                    "INSERT INTO public.tenants (tenant_id, name, tenant_type, status) "
                    "VALUES (%s, %s, 'AGENCY', 'ACTIVE')",
                    (str(tid), f"Property Resolver Tenant {tid.hex[:8]}"),
                )
            cur.execute(
                "DO $$ BEGIN "
                f"IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{TEST_ROLE}') THEN "
                f"EXECUTE 'DROP OWNED BY {TEST_ROLE}'; "
                "END IF; END $$"
            )
            cur.execute(f"DROP ROLE IF EXISTS {TEST_ROLE}")
            cur.execute(
                f"CREATE ROLE {TEST_ROLE} LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD '{password}'"
            )
            cur.execute(f"GRANT USAGE ON SCHEMA app, public TO {TEST_ROLE}")
            cur.execute(
                f"GRANT SELECT, INSERT ON app.properties TO {TEST_ROLE}"
            )
            cur.execute(f"GRANT SELECT ON public.tenants TO {TEST_ROLE}")
    finally:
        admin.close()

    yield {
        "tenant_a": tenant_a,
        "tenant_b": tenant_b,
        "address": address,
        "role_dsn": _to_async(_with_password(pg_dsn, TEST_ROLE, password)),
    }

    admin = psycopg2.connect(pg_dsn)
    admin.autocommit = True
    try:
        with admin.cursor() as cur:
            for tid in (tenant_a, tenant_b):
                cur.execute(
                    "SELECT set_config('app.current_tenant_id', %s, false)", (str(tid),)
                )
                cur.execute(
                    "SELECT set_config('app.current_actor_type', 'SERVICE', false)"
                )
                cur.execute(
                    "DELETE FROM app.properties WHERE tenant_id = %s", (str(tid),)
                )
                cur.execute("DELETE FROM public.tenants WHERE tenant_id = %s", (str(tid),))
            cur.execute(f"DROP OWNED BY {TEST_ROLE}")
            cur.execute(f"DROP ROLE IF EXISTS {TEST_ROLE}")
    finally:
        admin.close()


@pytest_asyncio.fixture
async def engine(seeded):
    eng = create_async_engine(seeded["role_dsn"])
    yield eng
    await eng.dispose()


async def _bound(engine, tenant_id) -> AsyncSession:
    session = AsyncSession(bind=engine, expire_on_commit=False)
    await session.execute(
        text("SELECT app.bind_session(CAST(:t AS uuid), NULL, 'SERVICE', 'resolver-test')"),
        {"t": str(tenant_id)},
    )
    return session


async def test_resolver_creates_draft_without_fake_area(seeded, engine):
    session = await _bound(engine, seeded["tenant_a"])
    try:
        result = await PropertyResolver(session).resolve(
            address=seeded["address"], property_type="квартира"
        )
        assert result.created is True
        await session.commit()
    finally:
        await session.close()

    # Read back in a new transaction: the tenant binding is per transaction.
    reader = await _bound(engine, seeded["tenant_a"])
    try:
        row = (
            await reader.execute(
                text(
                    "SELECT tenant_id, status, property_type, total_area, address_raw "
                    "FROM app.properties WHERE property_id = :p"
                ),
                {"p": str(result.entity_id)},
            )
        ).one()
        assert row[0] == seeded["tenant_a"]
        assert row[1] == "DRAFT"
        assert row[2] == "APARTMENT"
        assert row[3] is None, "unknown area must stay NULL, not 0/1.00"
        assert row[4] == seeded["address"]
    finally:
        await reader.close()


async def test_created_property_is_invisible_to_other_tenant(seeded, engine):
    session_a = await _bound(engine, seeded["tenant_a"])
    try:
        result = await PropertyResolver(session_a).resolve(address=seeded["address"])
        assert result.created is True
        await session_a.commit()
    finally:
        await session_a.close()

    session_b = await _bound(engine, seeded["tenant_b"])
    try:
        visible = await session_b.execute(text("SELECT count(*) FROM app.properties"))
        assert visible.scalar_one() == 0, "RLS leaked a property across tenants"
        # Re-resolution under tenant B must create its own row, never reuse A's.
        second = await PropertyResolver(session_b).resolve(address=seeded["address"])
        assert second.entity_id != result.entity_id
    finally:
        await session_b.close()


async def test_unknown_type_and_area_are_draft_only(seeded, engine):
    """An unidentified type creates an UNKNOWN DRAFT and cannot leave DRAFT."""
    session = await _bound(engine, seeded["tenant_a"])
    try:
        result = await PropertyResolver(session).resolve(address=seeded["address"])
        assert result.created is True
        await session.commit()
        property_id = str(result.entity_id)

        with pytest.raises(Exception):
            await session.execute(
                text(
                    "UPDATE app.properties SET status = 'ACTIVE' WHERE property_id = :p"
                ),
                {"p": property_id},
            )
        await session.rollback()
    finally:
        await session.close()

    reader = await _bound(engine, seeded["tenant_a"])
    try:
        row = (
            await reader.execute(
                text("SELECT property_type, status, total_area FROM app.properties "
                     "WHERE property_id = :p"),
                {"p": property_id},
            )
        ).one()
        assert row[0] == "UNKNOWN"
        assert row[1] == "DRAFT"
        assert row[2] is None
    finally:
        await reader.close()


async def test_resolver_refuses_without_tenant_binding(seeded, engine):
    session = await _bound(engine, seeded["tenant_a"])
    await session.execute(text("SELECT set_config('app.current_tenant_id', '', false)"))
    try:
        result = await PropertyResolver(session).resolve(address=seeded["address"])
        assert result.created is False
        assert result.status == ResolutionStatus.NOT_FOUND
        assert result.entity_id is None
    finally:
        await session.close()
