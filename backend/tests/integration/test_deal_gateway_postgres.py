"""Real-PostgreSQL test — SQLAlchemyDealGateway (I17/I24, tenant isolation).

Why this exists: the gateway used to read ``SELECT tenant_id ... FROM deals``
(unqualified, so it could not resolve ``app.deals``) and return ``tenant_id``
as ``organization_id``. Tenant ids and organization ids are different UUID
spaces, so the AssignmentCandidateProvider's org comparison could never pass.
This test runs the gateway against the canonical schema under a NON-superuser
NOBYPASSRLS role with ``app.current_tenant_id`` bound, and asserts:

- the organization comes from ``app.organizations`` (never from the tenant id),
  and a soft-deleted organization is never used;
- a tenant without an active organization yields the org-less snapshot;
- RLS keeps every other tenant's deals and organizations invisible.
"""

from __future__ import annotations

import uuid

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from backend.infrastructure.automation import SQLAlchemyDealGateway
from backend.tests.integration.test_deal_knowledge_sync_postgres import (
    _async_dsn,
    _sync,
    _to_async,
    _with_password,
)

TEST_ROLE = "deal_gateway_rls_test"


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
            cur.execute(
                "SELECT to_regclass('app.deals'), to_regclass('app.organizations')"
            )
            if any(entry is None for entry in cur.fetchone()):
                pytest.skip("canonical schema not present in this database")
    finally:
        conn.close()
    return dsn


@pytest.fixture
def seeded(pg_dsn):
    """Tenant A (active + soft-deleted org), tenant B (active org), tenant C (none)."""
    import psycopg2

    tenant_a, tenant_b, tenant_c = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    org_a, org_b, org_stale = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    user_id = uuid.uuid4()
    password = uuid.uuid4().hex
    deals = {
        "deal_a": uuid.uuid4(),
        "deal_a_with_stale_org": uuid.uuid4(),
        "deal_b": uuid.uuid4(),
        "deal_c": uuid.uuid4(),
    }

    admin = psycopg2.connect(pg_dsn)
    admin.autocommit = True
    try:
        with admin.cursor() as cur:
            cur.execute("SELECT set_config('app.current_actor_type', 'SERVICE', false)")
            # An interrupted earlier run leaves rows behind (assertions run after
            # commit); purge its tenants so INN uniqueness stays deterministic.
            cur.execute(
                "SELECT tenant_id FROM public.tenants "
                "WHERE name LIKE 'Deal Gateway Tenant%'"
            )
            for (stale_tenant,) in cur.fetchall():
                cur.execute(
                    "SELECT set_config('app.current_tenant_id', %s, false)",
                    (str(stale_tenant),),
                )
                cur.execute(
                    "DELETE FROM app.deals WHERE tenant_id = %s", (str(stale_tenant),)
                )
                cur.execute(
                    "DELETE FROM app.properties WHERE tenant_id = %s",
                    (str(stale_tenant),),
                )
                cur.execute(
                    "DELETE FROM app.organizations WHERE tenant_id = %s",
                    (str(stale_tenant),),
                )
                cur.execute(
                    "DELETE FROM public.tenants WHERE tenant_id = %s",
                    (str(stale_tenant),),
                )
            cur.execute(
                "SELECT set_config('app.current_tenant_id', %s, false)", (str(tenant_a),)
            )
            cur.execute("SELECT set_config('app.current_actor_type', 'SERVICE', false)")
            for tid in (tenant_a, tenant_b, tenant_c):
                cur.execute(
                    "INSERT INTO public.tenants (tenant_id, name, tenant_type, status) "
                    "VALUES (%s, %s, 'AGENCY', 'ACTIVE')",
                    (str(tid), f"Deal Gateway Tenant {tid.hex[:8]}"),
                )
            cur.execute(
                "INSERT INTO public.users (user_id, email, first_name, last_name) "
                "VALUES (%s, %s, 'Deal', 'Gateway')",
                (str(user_id), f"gw-{user_id.hex[:8]}@example.test"),
            )

            def _org(org_id, tenant_id, name, inn, deleted=False):
                cur.execute(
                    "SELECT set_config('app.current_tenant_id', %s, false)",
                    (str(tenant_id),),
                )
                cur.execute(
                    "INSERT INTO app.organizations (organization_id, tenant_id, name, "
                    "legal_name, inn, legal_form, legal_address, deleted_at) "
                    "VALUES (%s, %s, %s, %s, %s, 'LLC', '{\"city\": \"Moscow\"}'::jsonb, "
                    "CASE WHEN %s THEN now() ELSE NULL END)",
                    (str(org_id), str(tenant_id), name, f"{name} LLC", inn, deleted),
                )

            _org(org_a, tenant_a, "Tenant A active org", f"77{tenant_a.int % 10**8:08d}")
            _org(
                org_stale,
                tenant_a,
                "Tenant A old org",
                f"78{org_stale.int % 10**8:08d}",
                deleted=True,
            )
            _org(org_b, tenant_b, "Tenant B active org", f"77{tenant_b.int % 10**8:08d}")

            def _property(property_id, tenant_id):
                cur.execute(
                    "SELECT set_config('app.current_tenant_id', %s, false)",
                    (str(tenant_id),),
                )
                cur.execute(
                    "INSERT INTO app.properties (property_id, tenant_id, property_type, "
                    "address_raw, address_parsed, total_area) "
                    "VALUES (%s, %s, 'APARTMENT', 'Gateway street 1', '{}'::jsonb, 64.0)",
                    (str(property_id), str(tenant_id)),
                )

            def _deal(deal_id, tenant_id):
                property_id = uuid.uuid4()
                _property(property_id, tenant_id)
                cur.execute(
                    "SELECT set_config('app.current_tenant_id', %s, false)",
                    (str(tenant_id),),
                )
                cur.execute(
                    "INSERT INTO app.deals (deal_id, tenant_id, deal_number, deal_stage, "
                    "property_id, lead_agent_id, transaction_price, created_by) "
                    "VALUES (%s, %s, %s, 'INITIATION', %s, %s, 100, %s)",
                    (
                        str(deal_id),
                        str(tenant_id),
                        f"D-{deal_id.hex[:8]}",
                        str(property_id),
                        str(user_id),
                        str(user_id),
                    ),
                )

            _deal(deals["deal_a"], tenant_a)
            _deal(deals["deal_a_with_stale_org"], tenant_a)
            _deal(deals["deal_b"], tenant_b)
            _deal(deals["deal_c"], tenant_c)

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
            cur.execute(f"GRANT SELECT ON app.deals, app.organizations TO {TEST_ROLE}")
    finally:
        admin.close()

    yield {
        "tenant_a": tenant_a,
        "tenant_b": tenant_b,
        "tenant_c": tenant_c,
        "org_a": org_a,
        "org_b": org_b,
        "user_id": user_id,
        "role_dsn": _to_async(_with_password(pg_dsn, TEST_ROLE, password)),
        **deals,
    }

    admin = psycopg2.connect(pg_dsn)
    admin.autocommit = True
    try:
        with admin.cursor() as cur:
            for tid in (tenant_a, tenant_b, tenant_c):
                cur.execute(
                    "SELECT set_config('app.current_tenant_id', %s, false)", (str(tid),)
                )
                cur.execute(
                    "SELECT set_config('app.current_actor_type', 'SERVICE', false)"
                )
                cur.execute("DELETE FROM app.deals WHERE tenant_id = %s", (str(tid),))
                cur.execute(
                    "DELETE FROM app.properties WHERE tenant_id = %s", (str(tid),)
                )
                cur.execute(
                    "DELETE FROM app.organizations WHERE tenant_id = %s", (str(tid),)
                )
                cur.execute("DELETE FROM public.tenants WHERE tenant_id = %s", (str(tid),))
            cur.execute("DELETE FROM public.users WHERE user_id = %s", (str(user_id),))
            cur.execute(f"DROP OWNED BY {TEST_ROLE}")
            cur.execute(f"DROP ROLE IF EXISTS {TEST_ROLE}")
    finally:
        admin.close()


@pytest_asyncio.fixture
async def session_factory(seeded):
    engine = create_async_engine(seeded["role_dsn"])
    yield async_sessionmaker(bind=engine, expire_on_commit=False)
    await engine.dispose()


async def _bound(maker: async_sessionmaker, tenant_id) -> AsyncSession:
    session = maker()
    await session.execute(
        text("SELECT app.bind_session(CAST(:t AS uuid), NULL, 'SERVICE', 'gateway-test')"),
        {"t": str(tenant_id)},
    )
    return session


async def test_gateway_returns_real_organization_under_rls(seeded, session_factory):
    session = await _bound(session_factory, seeded["tenant_a"])
    try:
        gateway = SQLAlchemyDealGateway(session)
        ref = await gateway.get_deal(seeded["deal_a"])
        assert ref is not None
        assert ref.organization_id == seeded["org_a"]
        assert ref.organization_id != seeded["tenant_a"]
        assert ref.created_by == seeded["user_id"]
        # The soft-deleted organization is never used even though it shares the
        # tenant id: only the active row may be returned.
        stale = await gateway.get_deal(seeded["deal_a_with_stale_org"])
        assert stale is not None
        assert stale.organization_id == seeded["org_a"]
    finally:
        await session.close()


async def test_gateway_hides_other_tenants(seeded, session_factory):
    session = await _bound(session_factory, seeded["tenant_a"])
    try:
        gateway = SQLAlchemyDealGateway(session)
        assert await gateway.get_deal(seeded["deal_b"]) is None
        assert await gateway.get_deal(seeded["deal_c"]) is None
        deals = await session.execute(text("SELECT count(*) FROM app.deals"))
        assert deals.scalar_one() == 2, "RLS leaked deals across tenants"
        orgs = await session.execute(text("SELECT count(*) FROM app.organizations"))
        # Tenant A sees only its own active organization: tenant B's org and the
        # soft-deleted row of tenant A stay hidden.
        assert orgs.scalar_one() == 1, "RLS leaked organizations across tenants"
    finally:
        await session.close()

    session_b = await _bound(session_factory, seeded["tenant_b"])
    try:
        gateway = SQLAlchemyDealGateway(session_b)
        assert await gateway.get_deal(seeded["deal_a"]) is None
        ref = await gateway.get_deal(seeded["deal_b"])
        assert ref is not None
        assert ref.organization_id == seeded["org_b"]
    finally:
        await session_b.close()


async def test_gateway_org_less_deal_when_tenant_has_no_organization(
    seeded, session_factory
):
    session = await _bound(session_factory, seeded["tenant_c"])
    try:
        ref = await SQLAlchemyDealGateway(session).get_deal(seeded["deal_c"])
        assert ref is not None
        assert ref.organization_id is None
    finally:
        await session.close()
