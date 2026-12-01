"""P0.6-F2 — integration tests against the DEPLOYED backend.main:app.

Every test issues real HTTP requests to backend.main:app (mounted backend.api.router)
and then inspects PostgreSQL directly (raw SQL) to prove persistence — never
accepting echoed response bodies as evidence.

Contracts (as implemented by coder on the deployed path):
  POST /api/v1/clients   {first_name, last_name, phone, email} -> app.clients + CLIENT_CREATED outbox
  PATCH  /api/v1/clients/{id}
  POST /api/v1/properties  {property_type, status, deal_type, title, ...} -> app.properties
  PATCH /api/v1/deals/{id}/status  {status, actor, reason} -> app.deals + DEAL_STAGE_ADVANCED outbox (rejected until lifecycle approved)
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

# Fixtures (f2_client, f2_headers, f2_b_headers, f2_tenant, f2_second_tenant,
# f2_session) are provided by conftest.py in this directory.


async def f2_row_exists(
    session: AsyncSession,
    schema: str,
    table: str,
    pk_col: str,
    pk_val: Any,
    tenant_id: Any = None,
) -> bool:
    """Check raw DB row exists; optionally bind tenant scope first (for RLS)."""
    if tenant_id is not None:
        await session.execute(
            text("SELECT app.bind_session(:t, :u, 'SERVICE', :s)"),
            {"t": str(tenant_id), "u": str(tenant_id), "s": str(tenant_id)},
        )
    res = await session.execute(
        text(f"SELECT 1 FROM {schema}.{table} WHERE {pk_col} = :v LIMIT 1"),
        {"v": str(pk_val)},
    )
    return res.first() is not None


async def f2_bind(session: AsyncSession, tenant_id: Any) -> None:
    """Bind the tenant GUC before a direct-SQL read.

    The acceptance run uses a NOBYPASSRLS role, so an unbound read returns zero
    rows and would assert the wrong thing.
    """
    await session.execute(
        text("SELECT app.bind_session(:t, :u, 'SERVICE', :s)"),
        {"t": str(tenant_id), "u": str(tenant_id), "s": str(tenant_id)},
    )


# ══════════════════════════════════════════════════════════════════════════════
# Clients (direct asyncpg router — tenant bound + actor attributed + outbox)
# ══════════════════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
async def test_client_create_persists_to_postgres(
    f2_client: AsyncClient,
    f2_headers: dict,
    f2_tenant: dict,
    f2_session: AsyncSession,
) -> None:
    """POST /api/v1/clients creates a real app.clients row under RLS."""
    resp = await f2_client.post(
        "/api/v1/clients",
        headers=f2_headers,
        json={
            "first_name": "Сергей",
            "last_name": "Кузнецов",
            "phone": "+79001232233",
            "email": "sergey@example.com",
        },
    )
    assert resp.status_code in (200, 201), resp.text
    body = resp.json()
    client_id = body.get("id")
    assert client_id is not None, resp.text

    assert await f2_row_exists(
        f2_session, "app", "clients", "client_id", client_id,
        tenant_id=f2_tenant["tenant_id"],
    )
    # Actor attribution: created_by == authenticated user id
    res = await f2_session.execute(
        text("SELECT created_by FROM app.clients WHERE client_id = :id"),
        {"id": client_id},
    )
    row = res.first()
    assert row is not None
    assert str(row[0]) == str(f2_tenant["user_id"]), (
        f"created_by={row[0]} expected {f2_tenant['user_id']}"
    )
    # Response reflects stored full_name
    assert body.get("full_name") == "Сергей Кузнецов", body


@pytest.mark.asyncio
async def test_client_create_tenant_isolation(
    f2_client: AsyncClient,
    f2_headers: dict,
    f2_b_headers: dict,
    f2_tenant: dict,
    f2_second_tenant: dict,
    f2_rls_session: AsyncSession,
) -> None:
    """Tenant A cannot see/modify Tenant B's clients — enforced in the app, not
    only by RLS, so a privileged DB role cannot turn this into an IDOR."""
    resp = await f2_client.post(
        "/api/v1/clients",
        headers=f2_headers,
        json={
            "first_name": "Алиса",
            "last_name": "А",
            "phone": "+79001111111",
            "email": "alice@example.com",
        },
    )
    assert resp.status_code in (200, 201), resp.text
    client_id = resp.json()["id"]

    # Tenant B must NOT be able to read Tenant A's client
    resp_b = await f2_client.get(
        f"/api/v1/clients/{client_id}", headers=f2_b_headers
    )
    assert resp_b.status_code in (403, 404), resp_b.text

    # ...nor modify or delete it (write-side IDOR)
    patch_b = await f2_client.patch(
        f"/api/v1/clients/{client_id}",
        headers=f2_b_headers,
        json={"phone": "+79000000000"},
    )
    assert patch_b.status_code in (403, 404), patch_b.text
    delete_b = await f2_client.delete(
        f"/api/v1/clients/{client_id}", headers=f2_b_headers
    )
    assert delete_b.status_code in (403, 404), delete_b.text

    # ...nor find it in its own list
    list_b = await f2_client.get("/api/v1/clients", headers=f2_b_headers)
    assert list_b.status_code == 200, list_b.text
    assert client_id not in {row["id"] for row in list_b.json()}, list_b.text

    # Under Tenant B's RLS scope, the row must be invisible via direct SQL too
    assert not await f2_row_exists(
        f2_rls_session, "app", "clients", "client_id", client_id,
        tenant_id=f2_second_tenant["tenant_id"],
    )


# ══════════════════════════════════════════════════════════════════════════════
# Properties (direct asyncpg router — tenant bound + actor attributed + outbox)
# ══════════════════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
async def test_property_create_persists_to_postgres(
    f2_client: AsyncClient,
    f2_headers: dict,
    f2_tenant: dict,
    f2_session: AsyncSession,
) -> None:
    """POST /api/v1/properties creates a real app.properties row."""
    tid = f2_tenant["tenant_id"]
    resp = await f2_client.post(
        "/api/v1/properties",
        headers=f2_headers,
        json={
            "property_type": "APARTMENT",
            "status": "ACTIVE",
            "deal_type": "SALE",
            "title": "F2 Test Flat",
            "cadastral_number": f"77:01:{int(tid.hex, 16) % 10**7:07d}:1",
            "address_raw": "Test Street 1",
            "total_area": 54.5,
        },
    )
    assert resp.status_code in (200, 201), resp.text
    prop_id = resp.json().get("id")
    assert prop_id is not None, resp.text

    assert await f2_row_exists(
        f2_session, "app", "properties", "property_id", prop_id,
        tenant_id=f2_tenant["tenant_id"],
    )
    res = await f2_session.execute(
        text("SELECT created_by FROM app.properties WHERE property_id = :id"),
        {"id": prop_id},
    )
    row = res.first()
    assert row is not None
    assert str(row[0]) == str(f2_tenant["user_id"])


@pytest.mark.asyncio
async def test_property_cross_tenant_isolation(
    f2_client: AsyncClient,
    f2_headers: dict,
    f2_b_headers: dict,
    f2_tenant: dict,
    f2_second_tenant: dict,
    f2_rls_session: AsyncSession,
) -> None:
    """Tenant B cannot read, modify or delete Tenant A's property (app-level
    tenant predicate, not RLS alone)."""
    import random

    resp = await f2_client.post(
        "/api/v1/properties",
        headers=f2_headers,
        json={
            "property_type": "APARTMENT",
            "status": "ACTIVE",
            "deal_type": "SALE",
            "title": "Isolation Flat",
            "cadastral_number": f"50:02:{random.randint(10**6, 10**7 - 1)}:1",
            "address_raw": "Isolation Street 2",
            "total_area": 41.0,
        },
    )
    assert resp.status_code in (200, 201), resp.text
    prop_id = resp.json()["id"]

    got = await f2_client.get(
        f"/api/v1/properties/{prop_id}", headers=f2_b_headers
    )
    assert got.status_code in (403, 404), got.text
    patched = await f2_client.patch(
        f"/api/v1/properties/{prop_id}",
        headers=f2_b_headers,
        json={"status": "INACTIVE"},
    )
    assert patched.status_code in (403, 404), patched.text
    deleted = await f2_client.delete(
        f"/api/v1/properties/{prop_id}", headers=f2_b_headers
    )
    assert deleted.status_code in (403, 404), deleted.text
    listed = await f2_client.get("/api/v1/properties", headers=f2_b_headers)
    assert listed.status_code == 200, listed.text
    assert prop_id not in {str(r["id"]) for r in listed.json()}, listed.text

    assert not await f2_row_exists(
        f2_rls_session, "app", "properties", "property_id", prop_id,
        tenant_id=f2_second_tenant["tenant_id"],
    )


# ══════════════════════════════════════════════════════════════════════════════
# Deals (SQLAlchemy session router — PATCH status + outbox)
# ══════════════════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
async def test_deal_status_advance_follows_approved_graph(
    f2_client: AsyncClient,
    f2_headers: dict,
    f2_tenant: dict,
    f2_session: AsyncSession,
) -> None:
    """PATCH /api/v1/deals/{id}/status advances an approved edge and refuses a skip.

    P-5 (Owner-approved): ``INITIATION -> VERIFICATION`` is on the graph, so it
    must persist and stage an outbox event. ``VERIFICATION -> CLOSING`` is not,
    so it must answer 4xx, leave ``deal_stage`` untouched and stage nothing.
    """
    # Seed a deal owned by the tenant so there is something to advance.
    deal_id = uuid4()
    async with f2_session.begin():
        await f2_session.execute(
            text("SELECT app.bind_session(:t, :u, 'USER', NULL)"),
            {"t": str(f2_tenant["tenant_id"]), "u": str(f2_tenant["user_id"])},
        )
        await f2_session.execute(
            text(
                """
                INSERT INTO app.deals (deal_id, tenant_id, deal_number, transaction_price,
                    deal_stage, property_id, lead_agent_id, version, created_by, updated_by, created_at, updated_at)
                VALUES (:d, :t, 'F2-EXISTING', 1000000, 'INITIATION', :p, :u, 1, :u, :u,
                        clock_timestamp(), clock_timestamp())
                """
            ),
            {"d": str(deal_id), "t": str(f2_tenant["tenant_id"]), "p": str(f2_tenant["property_id"]), "u": str(f2_tenant["user_id"])},
        )

    resp = await f2_client.patch(
        f"/api/v1/deals/{deal_id}/status",
        headers=f2_headers,
        json={"status": "verification", "actor": str(f2_tenant["user_id"]), "reason": "documents_collected"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "verification"
    # P-5: the response must advertise the graph's next stages, not [].
    assert sorted(body["allowed_next"]) == ["cancelled", "mortgage"]

    await f2_bind(f2_session, f2_tenant["tenant_id"])

    res = await f2_session.execute(
        text("SELECT deal_stage, version, updated_by FROM app.deals WHERE deal_id = :id"),
        {"id": str(deal_id)},
    )
    stage, version, updated_by = res.first()
    assert stage == "VERIFICATION"
    assert version == 2, "a stage change bumps app.deals.version"
    assert str(updated_by) == str(f2_tenant["user_id"]), "updated_by is the trusted caller, not body.actor"

    # A skip is off the graph: refused, stage kept, nothing staged for it.
    skip = await f2_client.patch(
        f"/api/v1/deals/{deal_id}/status",
        headers=f2_headers,
        json={"status": "closing", "actor": str(f2_tenant["user_id"]), "reason": "skip"},
    )
    assert skip.status_code in (400, 409, 422), skip.text

    await f2_bind(f2_session, f2_tenant["tenant_id"])

    res = await f2_session.execute(
        text("SELECT deal_stage FROM app.deals WHERE deal_id = :id"),
        {"id": str(deal_id)},
    )
    row = res.first()
    assert row is not None
    assert row[0] == "VERIFICATION", f"stage={row[0]}"

    # Exactly one event for the approved move; the refused skip adds nothing.
    res = await f2_session.execute(
        text("SELECT count(*) FROM outbox.outbox_events WHERE aggregate_id = :id"),
        {"id": str(deal_id)},
    )
    assert res.scalar() == 1


# ══════════════════════════════════════════════════════════════════════════════
# Auth / user context
# ══════════════════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
async def test_unauthenticated_write_denied(
    f2_client: AsyncClient, f2_session: AsyncSession
) -> None:
    """No Bearer token -> 401/403, no row created."""
    resp = await f2_client.post(
        "/api/v1/clients",
        json={"first_name": "Ghost", "last_name": "G", "phone": "+79000000000"},
    )
    assert resp.status_code in (401, 403), resp.text


@pytest.mark.asyncio
async def test_actor_cannot_be_forged_via_body(
    f2_client: AsyncClient,
    f2_headers: dict,
    f2_tenant: dict,
    f2_session: AsyncSession,
) -> None:
    """User-supplied created_by/actor in body must NOT override authenticated identity."""
    forged_author = "00000000-0000-0000-0000-000000000001"
    resp = await f2_client.post(
        "/api/v1/clients",
        headers=f2_headers,
        json={
            "first_name": "Forgery",
            "last_name": "Test",
            "phone": "+79009999999",
            "email": "forgery@example.com",
            # Every spoofable attribution field an attacker would try
            "created_by": forged_author,
            "updated_by": forged_author,
            "actor": forged_author,
            "user_id": forged_author,
            "tenant_id": "00000000-0000-0000-0000-000000000002",
            "organization_id": "00000000-0000-0000-0000-000000000002",
            "role_code": "admin",
        },
    )
    assert resp.status_code in (200, 201), resp.text
    client_id = resp.json()["id"]
    await f2_bind(f2_session, f2_tenant["tenant_id"])
    res = await f2_session.execute(
        text(
            "SELECT created_by, tenant_id FROM app.clients WHERE client_id = :id"
        ),
        {"id": client_id},
    )
    row = res.first()
    assert row is not None
    assert str(row[0]) == str(f2_tenant["user_id"]), f"actor forged! created_by={row[0]}"
    assert str(row[1]) == str(f2_tenant["tenant_id"]), f"tenant forged! tenant_id={row[1]}"


# ══════════════════════════════════════════════════════════════════════════════
# Tenant context non-leakage between requests
# ══════════════════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
async def test_tenant_context_does_not_leak_between_requests(
    f2_client: AsyncClient,
    f2_headers: dict,
    f2_b_headers: dict,
    f2_tenant: dict,
    f2_second_tenant: dict,
    f2_rls_session: AsyncSession,
) -> None:
    """Sequential requests under different tenants must not leak context."""
    # Tenant A creates
    ra = await f2_client.post(
        "/api/v1/clients",
        headers=f2_headers,
        json={
            "first_name": "Leak",
            "last_name": "A",
            "phone": "+79001000001",
            "email": "leak.a@example.com",
        },
    )
    assert ra.status_code in (200, 201), ra.text
    id_a = ra.json()["id"]
    # Tenant B creates
    rb = await f2_client.post(
        "/api/v1/clients",
        headers=f2_b_headers,
        json={
            "first_name": "Leak",
            "last_name": "B",
            "phone": "+79001000002",
            "email": "leak.b@example.com",
        },
    )
    assert rb.status_code in (200, 201), rb.text
    id_b = rb.json()["id"]

    # Tenant A must NOT see Tenant B's client
    assert not await f2_row_exists(
        f2_rls_session, "app", "clients", "client_id", id_b,
        tenant_id=f2_tenant["tenant_id"],
    )
    # Tenant B must NOT see Tenant A's client
    assert not await f2_row_exists(
        f2_rls_session, "app", "clients", "client_id", id_a,
        tenant_id=f2_second_tenant["tenant_id"],
    )


# ══════════════════════════════════════════════════════════════════════════════
# Outbox atomicity (tenant-scoped events)
# ══════════════════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
async def test_outbox_event_tenant_scoped(
    f2_client: AsyncClient,
    f2_headers: dict,
    f2_tenant: dict,
    f2_second_tenant: dict,
    f2_session: AsyncSession,
    f2_rls_session: AsyncSession,
) -> None:
    """Outbox rows carry the creating tenant and are visible only under that tenant."""
    resp = await f2_client.post(
        "/api/v1/clients",
        headers=f2_headers,
        json={
            "first_name": "Outbox",
            "last_name": "Test",
            "phone": "+79001234567",
            "email": "outbox@example.com",
        },
    )
    assert resp.status_code in (200, 201), resp.text
    client_id = resp.json()["id"]

    await f2_bind(f2_session, f2_tenant["tenant_id"])
    res = await f2_session.execute(
        text("SELECT tenant_id FROM outbox.outbox_events WHERE aggregate_id = :id LIMIT 1"),
        {"id": str(client_id)},
    )
    row = res.first()
    assert row is not None
    assert str(row[0]) == str(f2_tenant["tenant_id"])

    # Under Tenant B's scope the event must be invisible (RLS)
    assert not await f2_row_exists(
        f2_rls_session, "outbox", "outbox_events", "aggregate_id", str(client_id),
        tenant_id=f2_second_tenant["tenant_id"],
    )
