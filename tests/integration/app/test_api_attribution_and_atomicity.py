"""P0.6-F remediation tests: prove the properties the original suite only
claimed to prove.

These deliberately target the gaps found during independent review:

  * actor attribution is populated by the *HTTP API path* from the verified
    JWT, not by a test hand-injecting ``created_by`` into an aggregate;
  * a failed operation that has already staged an outbox event leaves neither
    the business row nor the outbox row behind (atomicity on the failure path,
    not just the success path);
  * tenant context does not survive on a reused database connection.

All assertions read persisted state back through SQL.
"""
from __future__ import annotations

from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app.main import create_app
from backend.database import async_session_factory, engine


@pytest.fixture
def session_factory() -> async_sessionmaker[AsyncSession]:
    return async_session_factory


@pytest.fixture(autouse=True)
async def _cleanup(request):
    """Seed tracking: remove every row this module created.

    ``audit.audit_records`` is deliberately immutable (INV-070: a BEFORE
    DELETE/UPDATE trigger raises SQLSTATE 42501). Audit rows produced by these
    tests are therefore *not* deleted — they are the permanent record of who
    did what. Because they reference the seeded users, the seeded user and
    tenant rows are also left in place rather than being resurrected by a
    FK-cascading delete. Only the tenant-scoped business rows and outbox events
    are cleaned up so later suites start from a clean slate.
    """
    created = {"tenants": [], "users": [], "properties": []}
    request.node._p06f_created = created
    yield
    async with async_session_factory() as session:
        await session.execute(text("SELECT set_config('app.worker_mode','true',true);"))
        await session.execute(
            text("DELETE FROM outbox.outbox_events WHERE tenant_id = ANY(:t)"),
            {"t": created["tenants"]},
        )
        for tid in created["tenants"]:
            await session.execute(
                text("SELECT app.bind_session(:t,:u,'SERVICE','cleanup')"),
                {"t": str(tid), "u": str(tid)},
            )
            for table in ("app.posting_legs", "app.ledger_entries", "app.deals", "app.clients"):
                if table == "app.posting_legs":
                    continue  # cascaded with ledger_entries
                await session.execute(
                    text(f"DELETE FROM {table} WHERE tenant_id = :t"), {"t": str(tid)}
                )
            await session.execute(text("SELECT app.clear_session()"))
        await session.commit()


async def _seed(request, session_factory, *, with_property: bool = False):
    tid, uid = uuid4(), uuid4()
    created = request.node._p06f_created
    created["tenants"].append(str(tid))
    created["users"].append(str(uid))
    prop_id = uuid4()
    async with session_factory() as session:
        await session.execute(
            text("SELECT app.bind_session(:t,:u,'SERVICE','seed')"),
            {"t": str(tid), "u": str(tid)},
        )
        await session.execute(
            text(
                "INSERT INTO public.tenants (tenant_id,name,tenant_type,status) "
                "VALUES (:t,:n,'AGENCY','ACTIVE')"
            ),
            {"t": str(tid), "n": f"P06F {tid.hex[:8]}"},
        )
        await session.execute(
            text(
                "INSERT INTO public.users (user_id,email,first_name,last_name,is_active,is_verified) "
                "VALUES (:u,:e,'P06F','Actor',true,true)"
            ),
            {"u": str(uid), "e": f"p06f_{tid.hex[:8]}@example.test"},
        )
        if with_property:
            await session.execute(
                text(
                    "INSERT INTO app.properties (property_id,tenant_id,cadastral_number,property_type,"
                    "status,address_raw,address_parsed,total_area) "
                    "VALUES (:p,:t,:c,'APARTMENT','ACTIVE','Addr','{}'::jsonb,40.0)"
                ),
                {"p": str(prop_id), "t": str(tid), "c": f"P06F-{prop_id.hex[:12]}"},
            )
        await session.commit()
    return tid, uid, prop_id


async def _headers(client: AsyncClient, tid, uid) -> dict:
    resp = await client.post(
        "/api/v1/auth/token",
        json={"tenant_id": str(tid), "user_id": str(uid), "actor_type": "USER", "scopes": ["*"]},
    )
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


@pytest.mark.asyncio
async def test_api_actor_attribution_populated_from_jwt(request, session_factory):
    """created_by must equal the authenticated user id, set by the API path."""
    tid, uid, _ = await _seed(request, session_factory)
    app = create_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        headers = await _headers(client, tid, uid)
        resp = await client.post(
            "/api/v1/clients",
            headers=headers,
            json={"full_name": "Attribution Via Api", "phone": "+79000000100"},
        )
        assert resp.status_code == 201, resp.text
        client_id = resp.json()["id"]

    async with session_factory() as session:
        await session.execute(
            text("SELECT app.bind_session(:t,:u,'SERVICE','read')"),
            {"t": str(tid), "u": str(tid)},
        )
        row = (
            await session.execute(
                text("SELECT created_by FROM app.clients WHERE client_id = :c"),
                {"c": client_id},
            )
        ).scalar()

    assert row is not None, "created_by is NULL — actor attribution was not persisted"
    assert str(row) == str(uid), f"created_by {row} != authenticated user {uid}"


@pytest.mark.asyncio
async def test_deal_api_actor_attribution_and_lead_agent(request, session_factory):
    """A deal created over HTTP must carry created_by and a valid lead_agent_id FK."""
    tid, uid, prop_id = await _seed(request, session_factory, with_property=True)
    app = create_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        headers = await _headers(client, tid, uid)
        resp = await client.post(
            "/api/v1/deals",
            headers=headers,
            json={"deal_number": f"D-{tid.hex[:6]}", "transaction_price": 1.0, "property_id": str(prop_id)},
        )
        assert resp.status_code == 201, resp.text
        deal_id = resp.json()["id"]

    async with session_factory() as session:
        await session.execute(
            text("SELECT app.bind_session(:t,:u,'SERVICE','read')"),
            {"t": str(tid), "u": str(tid)},
        )
        row = (
            await session.execute(
                text("SELECT created_by, lead_agent_id, property_id FROM app.deals WHERE deal_id = :d"),
                {"d": deal_id},
            )
        ).mappings().first()

    assert row is not None
    assert str(row["created_by"]) == str(uid)
    assert str(row["lead_agent_id"]) == str(uid), "lead_agent_id must be the authenticated actor"
    assert str(row["property_id"]) == str(prop_id), "deal must reference the seeded property"


@pytest.mark.asyncio
async def test_failed_operation_leaves_no_outbox_event(request, session_factory):
    """Atomicity on the FAILURE path: an operation that stages an event and then
    fails must leave neither the business row nor the outbox row."""
    tid, uid, _ = await _seed(request, session_factory)
    app = create_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        headers = await _headers(client, tid, uid)
        failed = await client.post(
            "/api/v1/accounting/postings",
            headers=headers,
            json={
                "description": "Atomicity failure probe",
                "legs": [
                    {"account_number": "51", "debit_amount": 100.0, "credit_amount": 0.0},
                    {"account_number": "76", "debit_amount": 0.0, "credit_amount": 90.0},
                ],
            },
        )
        assert failed.status_code == 422, failed.text

    async with session_factory() as session:
        await session.execute(
            text("SELECT app.bind_session(:t,:u,'SERVICE','read')"),
            {"t": str(tid), "u": str(tid)},
        )
        ledger = (
            await session.execute(
                text("SELECT 1 FROM app.ledger_entries WHERE tenant_id = :t"), {"t": str(tid)}
            )
        ).first()
    assert ledger is None, "failed posting persisted a ledger row"

    async with session_factory() as session:
        await session.execute(text("SELECT set_config('app.worker_mode','true',true);"))
        events = (
            await session.execute(
                text("SELECT count(*) FROM outbox.outbox_events WHERE tenant_id = :t"),
                {"t": str(tid)},
            )
        ).scalar()
    assert events == 0, f"failed operation left {events} outbox event(s) behind"


@pytest.mark.asyncio
async def test_tenant_context_not_retained_on_reused_connection(request, session_factory):
    """Tenant context must not survive on the pooled connection.

    Uses a *pinned* connection so the assertion runs against the same physical
    connection that was bound earlier (NullPool would hand back a fresh one and
    make the test vacuous).
    """
    tid, uid, _ = await _seed(request, session_factory)

    async with engine.connect() as conn:
        # Bind inside a transaction, then tear down the way the UoW does.
        trans = await conn.begin()
        await conn.execute(
            text("SELECT app.bind_session(:t,:u,'SERVICE','reuse')"),
            {"t": str(tid), "u": str(uid)},
        )
        bound = (await conn.execute(text("SELECT app.current_tenant_id()"))).scalar()
        assert str(bound) == str(tid)
        await conn.execute(text("SELECT app.clear_session()"))
        await trans.commit()

        # Same physical connection, brand new transaction: must be unbound.
        trans2 = await conn.begin()
        leftover = (await conn.execute(text("SELECT app.current_tenant_id()"))).scalar()
        await trans2.rollback()

    assert leftover is None, f"tenant context leaked on reused connection: {leftover!r}"


@pytest.mark.asyncio
async def test_uow_rejects_user_actor_without_user_id(session_factory):
    """Guards the regression that caused NULL attribution: a USER actor must
    never be silently downgraded to a SERVICE binding."""
    from backend.platform.database.postgres_uow import PostgresUnitOfWork

    uow = PostgresUnitOfWork(tenant_id=uuid4(), user_id=None, actor_type="USER")
    with pytest.raises(ValueError, match="actor_type USER requires user_id"):
        async with uow:
            pass


@pytest.mark.asyncio
async def test_repository_actor_id_overrides_injected_created_by(request, session_factory):
    """Attribution must come from the authenticated actor, never from a value
    the aggregate happens to carry.

    This is the decisive case from the independent test-evidence audit (A4):
    the aggregate is seeded with a *different* ``created_by`` than the
    repository's ``actor_id``. The repository must win, otherwise a stray
    aggregate attribute silently forges attribution.
    """
    from backend.domains.crm.models import Client
    from backend.platform.database.postgres_repository import create_repository
    from backend.platform.database.postgres_uow import PostgresUnitOfWork

    tid, uid, _ = await _seed(request, session_factory)
    other = uuid4()
    request.node._p06f_created["users"].append(str(other))
    async with session_factory() as s:
        await s.execute(
            text("INSERT INTO public.users (user_id,email,first_name,last_name,is_active,is_verified) "
                 "VALUES (:u,:e,'Other','Actor',true,true)"),
            {"u": str(other), "e": f"other_{tid.hex[:8]}@example.test"},
        )
        await s.commit()

    uow = PostgresUnitOfWork(tenant_id=tid, user_id=uid, actor_type="USER")
    async with uow:
        repo = create_repository(uow.session, Client, actor_id=uid)
        agg = Client(tenant_id=tid, full_name="Override Probe", phone="+79000000200", status="lead")
        agg.__dict__["created_by"] = other  # adversarial injection
        await repo.save(agg)
        await uow.commit()
        client_id = agg.id

    async with session_factory() as s:
        await s.execute(
            text("SELECT app.bind_session(:t,:u,'SERVICE','read')"),
            {"t": str(tid), "u": str(tid)},
        )
        got = (
            await s.execute(
                text("SELECT created_by FROM app.clients WHERE client_id = :c"),
                {"c": str(client_id)},
            )
        ).scalar()

    assert str(got) == str(uid), (
        f"injected created_by won over actor_id: persisted {got}, expected {uid}"
    )
    assert str(got) != str(other)
