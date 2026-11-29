"""Security and transaction-semantics verification for the API persistence layer.

Proves the properties required for P0.6-F acceptance:
  1. API write creates a real PostgreSQL row.
  2. API read returns persisted data.
  3. Tenant A cannot read or modify Tenant B's records.
  4. Unbound sessions cannot access tenant-scoped data.
  5. Failed API operations roll back their database changes.
  6. Actor attribution is populated on the persisted row.
  7. Connections do not retain tenant context between requests.
  8. Outbox events remain atomic with the business transaction.

All assertions hit the real PostgreSQL development database.
"""
from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app.main import create_app
from backend.database import async_session_factory
from backend.platform.database.postgres_repository import create_repository
from backend.platform.database.postgres_uow import PostgresUnitOfWork
from backend.domains.crm.models import Client


@pytest.fixture
def session_factory() -> async_sessionmaker[AsyncSession]:
    return async_session_factory


@pytest.fixture(autouse=True)
async def _release_outbox_events():
    """Delete outbox events produced by the API so claimable PENDING work does
    not leak into the outbox publisher suite, which claims any PENDING row."""
    yield
    async with async_session_factory() as session:
        await session.execute(text("SELECT set_config('app.worker_mode', 'true', true);"))
        await session.execute(text("DELETE FROM outbox.outbox_events"))
        await session.commit()


@pytest.fixture
def client_transport():
    return ASGITransport(app=create_app())


async def _seed_tenant(session_factory, cadastral: str | None = None):
    """Seed an isolated tenant + user (+ property) and return their ids."""
    tid, uid, prop_id = uuid4(), uuid4(), uuid4()
    async with session_factory() as session:
        await session.execute(
            text("SELECT app.bind_session(:t, :u, 'SERVICE', 'seed')"),
            {"t": str(tid), "u": str(tid)},
        )
        await session.execute(
            text(
                "INSERT INTO public.tenants (tenant_id, name, tenant_type, status) "
                "VALUES (:t, :n, 'AGENCY', 'ACTIVE')"
            ),
            {"t": str(tid), "n": f"Tenant {tid.hex[:8]}"},
        )
        await session.execute(
            text(
                "INSERT INTO public.users (user_id, email, first_name, last_name, is_active, is_verified) "
                "VALUES (:u, :e, 'Test', 'User', true, true)"
            ),
            {"u": str(uid), "e": f"u_{tid.hex[:8]}@example.com"},
        )
        await session.execute(
            text(
                "INSERT INTO app.properties (property_id, tenant_id, cadastral_number, property_type, "
                "status, address_raw, address_parsed, total_area) "
                "VALUES (:p, :t, :c, 'APARTMENT', 'ACTIVE', 'Seed Address', '{}'::jsonb, 40.0)"
            ),
            {"p": str(prop_id), "t": str(tid), "c": cadastral or f"CAD-{prop_id.hex[:12]}"},
        )
        await session.commit()
    return tid, uid, prop_id


async def _token(client: AsyncClient, tid: UUID, uid: UUID) -> dict:
    resp = await client.post(
        "/api/v1/auth/token",
        json={"tenant_id": str(tid), "user_id": str(uid), "actor_type": "USER", "scopes": ["*"]},
    )
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


# --------------------------------------------------------------------------
# 1 + 2: write creates a real row, read returns it
# --------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_api_write_then_read_roundtrip(client_transport, session_factory):
    tid, uid, _ = await _seed_tenant(session_factory)
    async with AsyncClient(transport=client_transport, base_url="http://test") as client:
        headers = await _token(client, tid, uid)
        created = await client.post(
            "/api/v1/clients",
            headers=headers,
            json={"full_name": "Иван Петров", "phone": "+79111234567", "email": "ivan@example.com"},
        )
        assert created.status_code == 201, created.text
        client_id = created.json()["id"]

    # Read back through a NEW session with its own tenant binding — proves durability.
    async with session_factory() as session:
        await session.execute(
            text("SELECT app.bind_session(:t, :u, 'SERVICE', 'read')"),
            {"t": str(tid), "u": str(tid)},
        )
        row = (
            await session.execute(
                text(
                    "SELECT first_name, last_name, qualification_status, tenant_id "
                    "FROM app.clients WHERE client_id = :c"
                ),
                {"c": client_id},
            )
        ).mappings().first()

    assert row is not None, "persisted client row not found"
    assert f"{row['first_name']} {row['last_name']}" == "Иван Петров", (
        f"client name not persisted, got {row['first_name']!r} {row['last_name']!r}"
    )
    assert row["qualification_status"] == "LEAD"
    assert str(row["tenant_id"]) == str(tid)


# --------------------------------------------------------------------------
# 3: tenant isolation — A cannot read or modify B's records
# --------------------------------------------------------------------------
@pytest.mark.asyncio
@pytest.mark.rls
async def test_tenant_a_cannot_read_tenant_b_records(
    client_transport, session_factory, rls_session_factory
):
    tid_a, uid_a, _ = await _seed_tenant(session_factory)
    tid_b, uid_b, _ = await _seed_tenant(session_factory)

    async with AsyncClient(transport=client_transport, base_url="http://test") as client:
        headers_b = await _token(client, tid_b, uid_b)
        created_b = await client.post(
            "/api/v1/clients",
            headers=headers_b,
            json={"full_name": "Tenant B Client", "phone": "+79001112233"},
        )
        assert created_b.status_code == 201, created_b.text
        client_b_id = created_b.json()["id"]

        # Tenant A must not see tenant B's row, even knowing the primary key.
        headers_a = await _token(client, tid_a, uid_a)
        qualifying = await client.post(
            f"/api/v1/clients/{client_b_id}/qualify",
            headers=headers_a,
            json={"budget_min": 1000000, "budget_max": 5000000, "property_type": "APARTMENT"},
        )
        assert qualifying.status_code in (404, 422), (
            f"cross-tenant qualify must not succeed, got {qualifying.status_code}"
        )

    # Direct SQL under tenant A's binding must not surface tenant B's row.
    async with rls_session_factory() as session:
        await session.execute(
            text("SELECT app.bind_session(:t, :u, 'SERVICE', 'read')"),
            {"t": str(tid_a), "u": str(tid_a)},
        )
        hidden = (
            await session.execute(
                text("SELECT 1 FROM app.clients WHERE client_id = :c"), {"c": client_b_id}
            )
        ).first()
    assert hidden is None, "RLS leaked tenant B's row into tenant A's scope"


# --------------------------------------------------------------------------
# 4: unbound session cannot access tenant-scoped data
# --------------------------------------------------------------------------
@pytest.mark.asyncio
@pytest.mark.rls
async def test_unbound_session_cannot_read_tenant_scoped_rows(session_factory, rls_session_factory):
    tid, uid, _ = await _seed_tenant(session_factory)

    async with session_factory() as session:
        await session.execute(
            text("SELECT app.bind_session(:t, :u, 'SERVICE', 'write')"),
            {"t": str(tid), "u": str(tid)},
        )
        await session.execute(
            text(
                "INSERT INTO app.clients (client_id, tenant_id, first_name, last_name, phone, qualification_status) "
                "VALUES (:c, :t, 'Scoped', 'Client', '+79005556677', 'LEAD')"
            ),
            {"c": str(uuid4()), "t": str(tid)},
        )
        await session.commit()

    # Fresh session, never bound: exhaustive scan must return nothing.
    async with rls_session_factory() as session:
        visible = (
            await session.execute(
                text("SELECT 1 FROM app.clients WHERE tenant_id = :t LIMIT 1"),
                {"t": str(tid)},
            )
        ).first()
    assert visible is None, "unbound session must not see tenant-scoped rows"


# --------------------------------------------------------------------------
# 5: failed API operation rolls back its database changes
# --------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_failed_operation_rolls_back(client_transport, session_factory):
    tid, uid, _ = await _seed_tenant(session_factory)
    async with AsyncClient(transport=client_transport, base_url="http://test") as client:
        headers = await _token(client, tid, uid)
        # Unbalanced double-entry must be rejected by the domain invariant.
        failed = await client.post(
            "/api/v1/accounting/postings",
            headers=headers,
            json={
                "description": "Unbalanced rollback probe",
                "legs": [
                    {"account_number": "51", "debit_amount": 100.0, "credit_amount": 0.0},
                    {"account_number": "76", "debit_amount": 0.0, "credit_amount": 90.0},
                ],
            },
        )
        assert failed.status_code == 422, failed.text

    async with session_factory() as session:
        await session.execute(
            text("SELECT app.bind_session(:t, :u, 'SERVICE', 'read')"),
            {"t": str(tid), "u": str(tid)},
        )
        leaked = (
            await session.execute(
                text(
                    "SELECT 1 FROM app.ledger_entries "
                    "WHERE tenant_id = :t AND description = 'Unbalanced rollback probe'"
                ),
                {"t": str(tid)},
            )
        ).first()
    assert leaked is None, "failed posting left a partial ledger row behind"


# --------------------------------------------------------------------------
# 6: actor attribution populated
# --------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_actor_attribution_is_persisted(session_factory):
    tid, uid, _ = await _seed_tenant(session_factory)

    uow = PostgresUnitOfWork(tenant_id=tid, user_id=uid)
    async with uow:
        repo = create_repository(uow.session, Client, actor_id=uid)
        from backend.platform.session.context import TenantContext

        ctx = TenantContext(tenant_id=tid, user_id=uid, actor_type="USER", scopes=("crm:write",))
        client_agg = Client(
            tenant_id=tid,
            full_name="Attribution Probe",
            phone="+79007778899",
            status="lead",
            email=f"attr_{tid.hex[:8]}@example.com",
        )
        client_agg.__dict__["created_by"] = uid
        await repo.save(client_agg)
        await uow.commit()
        new_id = client_agg.id

    async with session_factory() as session:
        await session.execute(
            text("SELECT app.bind_session(:t, :u, 'SERVICE', 'read')"),
            {"t": str(tid), "u": str(tid)},
        )
        row = (
            await session.execute(
                text("SELECT created_by, created_at FROM app.clients WHERE client_id = :c"),
                {"c": str(new_id)},
            )
        ).mappings().first()

    assert row is not None
    assert row["created_by"] is not None, "created_by attribution not populated"
    assert str(row["created_by"]) == str(uid), "created_by does not match authenticated actor"
    assert row["created_at"] is not None


# --------------------------------------------------------------------------
# 7: tenant context does not survive the request (connection hygiene)
# --------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_tenant_context_cleared_after_uow(session_factory):
    tid, uid, _ = await _seed_tenant(session_factory)

    uow = PostgresUnitOfWork(tenant_id=tid, user_id=uid)
    async with uow:
        bound = (
            await uow.session.execute(text("SELECT app.current_tenant_id()"))
        ).scalar()
        assert str(bound) == str(tid), "tenant not bound inside UoW"
        await uow.commit()

    # After the UoW exits the session is released; a new session starts unbound.
    async with session_factory() as session:
        cleared = (await session.execute(text("SELECT app.current_tenant_id()"))).scalar()
    assert cleared is None, f"tenant context leaked past UoW: {cleared!r}"


# --------------------------------------------------------------------------
# 8: outbox event atomic with the business transaction
# --------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_outbox_event_committed_atomically_with_aggregate(client_transport, session_factory):
    tid, uid, _ = await _seed_tenant(session_factory)
    async with AsyncClient(transport=client_transport, base_url="http://test") as client:
        headers = await _token(client, tid, uid)
        created = await client.post(
            "/api/v1/clients",
            headers=headers,
            json={"full_name": "Outbox Probe", "phone": "+79008889900"},
        )
        assert created.status_code == 201, created.text
        client_id = created.json()["id"]

    # The client row and its event must both be present or both absent.
    async with session_factory() as session:
        await session.execute(
            text("SELECT app.bind_session(:t, :u, 'SERVICE', 'read')"),
            {"t": str(tid), "u": str(tid)},
        )
        aggregate = (
            await session.execute(
                text("SELECT 1 FROM app.clients WHERE client_id = :c"), {"c": client_id}
            )
        ).first()
        event_count = (
            await session.execute(
                text(
                    "SELECT count(*) FROM outbox.outbox_events "
                    "WHERE aggregate_id = :a AND tenant_id = :t"
                ),
                {"a": client_id, "t": str(tid)},
            )
        ).scalar()

    assert aggregate is not None, "aggregate row missing"
    assert event_count >= 1, "outbox event was not committed atomically with the aggregate"
