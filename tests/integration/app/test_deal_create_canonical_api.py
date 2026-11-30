"""Integration tests for the canonical Deal Create API (P0.6-G).

Every test hits the deployed ``backend.main:app`` (not ``backend.app``) over a
real PostgreSQL database, then verifies rows with direct SQL:

  1. POST /api/v1/deals persists to ``app.deals`` (not legacy ``public.deals``).
  2. tenant_id and lead_agent_id come from the trusted context, never the body.
  3. Stage stays INITIATION — creation is not a lifecycle transition.
  4. Tenant A cannot create a deal against tenant B's property.
  5. RBAC: a viewer is refused.
  6. Audit records the insert with the acting user.
"""
from __future__ import annotations

from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.database import async_session_factory
from backend.main import app


@pytest.fixture
def session_factory() -> async_sessionmaker[AsyncSession]:
    return async_session_factory


@pytest_asyncio.fixture
async def client():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


async def _seed_org_owner(
    session_factory: async_sessionmaker[AsyncSession], role_code: str
) -> dict:
    """Seed tenant + user + organization (org id != tenant id) + property."""
    tenant_id, user_id, org_id, property_id = uuid4(), uuid4(), uuid4(), uuid4()
    async with session_factory() as session:
        await session.execute(
            text("SELECT app.bind_session(:t, :u, 'SERVICE', 'seed')"),
            {"t": str(tenant_id), "u": str(tenant_id)},
        )
        await session.execute(
            text(
                "INSERT INTO public.tenants (tenant_id, name, tenant_type, status) "
                "VALUES (:t, :n, 'AGENCY', 'ACTIVE')"
            ),
            {"t": str(tenant_id), "n": f"Deal create {tenant_id.hex[:8]}"},
        )
        await session.execute(
            text(
                "INSERT INTO public.users (user_id, email, first_name, last_name, is_active, is_verified) "
                "VALUES (:u, :e, 'Deal', 'Creator', true, true)"
            ),
            {"u": str(user_id), "e": f"deal_{tenant_id.hex[:8]}@example.com"},
        )
        await session.execute(
            text(
                """
                INSERT INTO app.organizations
                    (organization_id, tenant_id, name, legal_name, inn, legal_form,
                     legal_address, created_by, updated_by)
                VALUES (:o, :t, :n, :n, :inn, 'LLC', '{}'::jsonb, :u, :u)
                """
            ),
            {
                "o": str(org_id),
                "t": str(tenant_id),
                "n": f"Org {org_id.hex[:8]}",
                "inn": f"{abs(hash(str(org_id))) % 10**10:010d}",
                "u": str(user_id),
            },
        )
        await session.execute(
            text(
                "INSERT INTO public.organization_members (id, organization_id, user_id, role_code, status) "
                "VALUES (:mid, :o, :u, :r, 'active')"
            ),
            {"mid": str(uuid4()), "o": str(org_id), "u": str(user_id), "r": role_code},
        )
        await session.execute(
            text(
                """
                INSERT INTO app.properties (property_id, tenant_id, cadastral_number, property_type,
                    status, address_raw, address_parsed, total_area)
                VALUES (:p, :t, :cad, 'APARTMENT', 'ACTIVE', 'Canonical create address',
                        '{}'::jsonb, 61.0)
                """
            ),
            {
                "p": str(property_id),
                "t": str(tenant_id),
                "cad": f"77:02:{abs(hash(str(property_id))) % 10**7:07d}:1",
            },
        )
        await session.commit()
    return {
        "tenant_id": tenant_id,
        "user_id": user_id,
        "organization_id": org_id,
        "property_id": property_id,
    }


def _headers(seed: dict) -> dict:
    """Sign with the same key/algorithm the deployed auth path verifies with."""
    import time

    import jwt

    from backend.config import settings

    payload = {
        "tid": str(seed["tenant_id"]),
        "sub": str(seed["user_id"]),
        "actor_type": "USER",
        "scopes": ["*"],
        "iat": int(time.time()),
        "exp": int(time.time()) + 3600,
    }
    token = jwt.encode(payload, settings.SECRET_KEY, algorithm=settings.JWT_ALGORITHM)
    return {"Authorization": f"Bearer {token}"}


async def _seed_org_member(
    session_factory: async_sessionmaker[AsyncSession],
    seed: dict,
    *,
    role_code: str = "agent",
    status: str = "active",
) -> UUID:
    """Seed another user + membership row in the seed's own organization."""
    user_id = uuid4()
    async with session_factory() as session:
        await session.execute(
            text("SELECT app.bind_session(:t, :u, 'SERVICE', 'seed')"),
            {"t": str(seed["tenant_id"]), "u": str(seed["tenant_id"])},
        )
        await session.execute(
            text(
                "INSERT INTO public.users (user_id, email, first_name, last_name, is_active, is_verified) "
                "VALUES (:u, :e, 'Other', 'Member', true, true)"
            ),
            {"u": str(user_id), "e": f"member_{user_id.hex[:8]}@example.com"},
        )
        await session.execute(
            text(
                "INSERT INTO public.organization_members (id, organization_id, user_id, role_code, status) "
                "VALUES (:mid, :o, :u, :r, :s)"
            ),
            {
                "mid": str(uuid4()),
                "o": str(seed["organization_id"]),
                "u": str(user_id),
                "r": role_code,
                "s": status,
            },
        )
        await session.commit()
    return user_id


def _deal_body(seed: dict, **overrides) -> dict:
    body = {
        "deal_number": f"D-{uuid4().hex[:10]}",
        "property_id": str(seed["property_id"]),
        "transaction_price": "7000000.00",
    }
    body.update(overrides)
    return body


async def _fetch_deal(session_factory, deal_id: UUID, tenant_id: UUID):
    async with session_factory() as session:
        await session.execute(
            text("SELECT app.bind_session(:t, :u, 'SERVICE', 'verify')"),
            {"t": str(tenant_id), "u": str(tenant_id)},
        )
        return (
            await session.execute(
                text(
                    "SELECT deal_id, tenant_id, deal_number, deal_stage, property_id, "
                    "lead_agent_id, transaction_price, version "
                    "FROM app.deals WHERE deal_id = :d"
                ),
                {"d": str(deal_id)},
            )
        ).one_or_none()


@pytest.mark.asyncio
async def test_create_deal_persists_canonical_row(client, session_factory):
    seed = await _seed_org_owner(session_factory, "agent")
    deal_number = f"D-{uuid4().hex[:10]}"

    resp = await client.post(
        "/api/v1/deals",
        headers=_headers(seed),
        json={
            "deal_number": deal_number,
            "property_id": str(seed["property_id"]),
            "transaction_price": "12500000.00",
        },
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["deal_stage"] == "INITIATION"
    assert body["tenant_id"] == str(seed["tenant_id"])
    assert body["lead_agent_id"] == str(seed["user_id"])
    assert body["deal_number"] == deal_number

    row = await _fetch_deal(session_factory, UUID(body["deal_id"]), seed["tenant_id"])
    assert row is not None, "deal was not persisted to app.deals"
    assert row.tenant_id == seed["tenant_id"]
    assert row.lead_agent_id == seed["user_id"]
    assert row.property_id == seed["property_id"]
    assert str(row.transaction_price) == "12500000.00"
    assert row.deal_stage == "INITIATION"
    assert row.version == 1


@pytest.mark.asyncio
async def test_create_deal_ignores_body_tenant_and_actor(client, session_factory):
    seed = await _seed_org_owner(session_factory, "manager")

    resp = await client.post(
        "/api/v1/deals",
        headers=_headers(seed),
        json={
            "deal_number": f"D-{uuid4().hex[:10]}",
            "property_id": str(seed["property_id"]),
            "transaction_price": "9000000.00",
            "tenant_id": str(uuid4()),
            "lead_agent_id": str(uuid4()),
        },
    )
    # extra="forbid": the client may not name tenant_id at all
    assert resp.status_code == 422, resp.text
    assert "tenant_id" in resp.text


@pytest.mark.asyncio
async def test_create_deal_rejects_non_positive_price(client, session_factory):
    seed = await _seed_org_owner(session_factory, "agent")

    resp = await client.post(
        "/api/v1/deals",
        headers=_headers(seed),
        json={
            "deal_number": f"D-{uuid4().hex[:10]}",
            "property_id": str(seed["property_id"]),
            "transaction_price": "0",
        },
    )
    assert resp.status_code == 422, resp.text


@pytest.mark.asyncio
async def test_tenant_b_cannot_create_deal_on_tenant_a_property(client, session_factory):
    tenant_a = await _seed_org_owner(session_factory, "agent")
    tenant_b = await _seed_org_owner(session_factory, "agent")

    resp = await client.post(
        "/api/v1/deals",
        headers=_headers(tenant_b),
        json={
            "deal_number": f"D-{uuid4().hex[:10]}",
            "property_id": str(tenant_a["property_id"]),
            "transaction_price": "7000000.00",
        },
    )
    assert resp.status_code == 404, resp.text
    assert "PROPERTY_NOT_FOUND" in resp.text

    async with session_factory() as session:
        await session.execute(
            text("SELECT app.bind_session(:t, :u, 'SERVICE', 'verify')"),
            {"t": str(tenant_a["tenant_id"]), "u": str(tenant_a["tenant_id"])},
        )
        count = (
            await session.execute(
                text(
                    "SELECT count(*) FROM app.deals "
                    "WHERE tenant_id IN (:a, :b)"
                ),
                {"a": str(tenant_a["tenant_id"]), "b": str(tenant_b["tenant_id"])},
            )
        ).scalar_one()
    assert count == 0, "a refused cross-tenant create must not leave a deal"


@pytest.mark.asyncio
async def test_viewer_role_cannot_create_deal(client, session_factory):
    seed = await _seed_org_owner(session_factory, "viewer")

    resp = await client.post(
        "/api/v1/deals",
        headers=_headers(seed),
        json={
            "deal_number": f"D-{uuid4().hex[:10]}",
            "property_id": str(seed["property_id"]),
            "transaction_price": "5000000.00",
        },
    )
    assert resp.status_code == 403, resp.text
    assert "FORBIDDEN" in resp.text


@pytest.mark.asyncio
async def test_create_deal_writes_audit_record(client, session_factory):
    seed = await _seed_org_owner(session_factory, "agent")

    resp = await client.post(
        "/api/v1/deals",
        headers=_headers(seed),
        json={
            "deal_number": f"D-{uuid4().hex[:10]}",
            "property_id": str(seed["property_id"]),
            "transaction_price": "15000000.00",
        },
    )
    assert resp.status_code == 201, resp.text
    deal_id = resp.json()["deal_id"]

    async with session_factory() as session:
        await session.execute(
            text("SELECT app.bind_session(:t, :u, 'SERVICE', 'verify')"),
            {"t": str(seed["tenant_id"]), "u": str(seed["tenant_id"])},
        )
        record = (
            await session.execute(
                text(
                    "SELECT action_type, actor_user_id, actor_type FROM audit.audit_records "
                    "WHERE entity_id = :e AND entity_type = 'deals'"
                ),
                {"e": deal_id},
            )
        ).one_or_none()

    assert record is not None, "deal insert produced no audit record"
    assert record.action_type == "INSERT"
    assert record.actor_type == "USER"
    assert record.actor_user_id == seed["user_id"]


# ── Phase A: deals.assign_lead_agent ─────────────────────────────────────────
# Canonical source of role: public.organization_members.role_code. The JWT
# carries no role; scopes are ignored. Only ``admin`` may name another agent —
# OWNER has no canonical role code yet (ADR-P0.6-G-001).


@pytest.mark.asyncio
@pytest.mark.parametrize("role_code", ["agent", "manager", "viewer"])
async def test_non_admin_roles_cannot_assign_another_agent(client, session_factory, role_code):
    seed = await _seed_org_owner(session_factory, role_code)
    target = await _seed_org_member(session_factory, seed)

    resp = await client.post(
        "/api/v1/deals",
        headers=_headers(seed),
        json=_deal_body(seed, lead_agent_id=str(target)),
    )
    assert resp.status_code == 403, resp.text
    assert "FORBIDDEN" in resp.text

    async with session_factory() as session:
        await session.execute(
            text("SELECT app.bind_session(:t, :u, 'SERVICE', 'verify')"),
            {"t": str(seed["tenant_id"]), "u": str(seed["tenant_id"])},
        )
        count = (
            await session.execute(
                text("SELECT count(*) FROM app.deals WHERE tenant_id = :t"),
                {"t": str(seed["tenant_id"])},
            )
        ).scalar_one()
    assert count == 0, "a refused assignment must not create a deal"


@pytest.mark.asyncio
async def test_non_admin_cannot_escalate_via_jwt_claims(client, session_factory):
    """A custom role claim in the token is not an authorization source."""
    seed = await _seed_org_owner(session_factory, "agent")
    target = await _seed_org_member(session_factory, seed)

    import time

    import jwt

    from backend.config import settings

    payload = {
        "tid": str(seed["tenant_id"]),
        "sub": str(seed["user_id"]),
        "actor_type": "USER",
        "scopes": ["*"],
        "role_code": "admin",
        "role": "OWNER",
        "iat": int(time.time()),
        "exp": int(time.time()) + 3600,
    }
    token = jwt.encode(payload, settings.SECRET_KEY, algorithm=settings.JWT_ALGORITHM)
    headers = {"Authorization": f"Bearer {token}"}

    resp = await client.post(
        "/api/v1/deals",
        headers=headers,
        json=_deal_body(seed, lead_agent_id=str(target)),
    )
    assert resp.status_code == 403, resp.text


@pytest.mark.asyncio
async def test_admin_can_assign_active_member_of_same_organization(client, session_factory):
    seed = await _seed_org_owner(session_factory, "admin")
    target = await _seed_org_member(session_factory, seed, role_code="agent")

    resp = await client.post(
        "/api/v1/deals",
        headers=_headers(seed),
        json=_deal_body(seed, lead_agent_id=str(target)),
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert UUID(body["lead_agent_id"]) == target
    assert body["deal_stage"] == "INITIATION"

    row = await _fetch_deal(session_factory, UUID(body["deal_id"]), seed["tenant_id"])
    assert row is not None
    assert row[5] == target, "lead_agent_id must persist the named agent"


@pytest.mark.asyncio
async def test_admin_cannot_assign_non_active_member(client, session_factory):
    seed = await _seed_org_owner(session_factory, "admin")
    target = await _seed_org_member(session_factory, seed, status="suspended")

    resp = await client.post(
        "/api/v1/deals",
        headers=_headers(seed),
        json=_deal_body(seed, lead_agent_id=str(target)),
    )
    assert resp.status_code == 404, resp.text
    assert "LEAD_AGENT_NOT_FOUND" in resp.text


@pytest.mark.asyncio
async def test_admin_cannot_assign_member_of_another_tenant(client, session_factory):
    seed = await _seed_org_owner(session_factory, "admin")
    other = await _seed_org_owner(session_factory, "admin")
    foreign_target = await _seed_org_member(session_factory, other)

    resp = await client.post(
        "/api/v1/deals",
        headers=_headers(seed),
        json=_deal_body(seed, lead_agent_id=str(foreign_target)),
    )
    assert resp.status_code == 404, resp.text
    assert "LEAD_AGENT_NOT_FOUND" in resp.text


@pytest.mark.asyncio
async def test_admin_may_assign_themselves(client, session_factory):
    seed = await _seed_org_owner(session_factory, "admin")

    resp = await client.post(
        "/api/v1/deals",
        headers=_headers(seed),
        json=_deal_body(seed, lead_agent_id=str(seed["user_id"])),
    )
    assert resp.status_code == 201, resp.text
    assert UUID(resp.json()["lead_agent_id"]) == seed["user_id"]


# ── P0.6-G defects: price range and deal_number idempotency ──────────────────


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "price,expected",
    [
        ("9999999999999.99", 201),  # NUMERIC(15,2) maximum
        ("0.01", 201),  # ck_deals_price > 0: smallest valid amount
        ("0", 422),  # business rule: price must be positive
        ("10000000000000.00", 422),  # 16 digits: wider than the column
        ("-1", 422),
        ("5000000.001", 422),  # more decimal places than the column
        ("9999999999999.999", 422),  # extra precision at the maximum
    ],
)
async def test_transaction_price_matches_numeric_15_2(client, session_factory, price, expected):
    seed = await _seed_org_owner(session_factory, "agent")

    resp = await client.post(
        "/api/v1/deals",
        headers=_headers(seed),
        json=_deal_body(seed, transaction_price=price),
    )
    assert resp.status_code == expected, resp.text


@pytest.mark.asyncio
async def test_repeated_post_with_same_payload_is_idempotent(client, session_factory):
    seed = await _seed_org_owner(session_factory, "agent")
    body = _deal_body(seed)

    first = await client.post("/api/v1/deals", headers=_headers(seed), json=body)
    assert first.status_code == 201, first.text

    second = await client.post("/api/v1/deals", headers=_headers(seed), json=body)
    assert second.status_code == 200, second.text
    assert second.json()["deal_id"] == first.json()["deal_id"]

    async with session_factory() as session:
        await session.execute(
            text("SELECT app.bind_session(:t, :u, 'SERVICE', 'verify')"),
            {"t": str(seed["tenant_id"]), "u": str(seed["tenant_id"])},
        )
        count = (
            await session.execute(
                text("SELECT count(*) FROM app.deals WHERE deal_number = :n"),
                {"n": body["deal_number"]},
            )
        ).scalar_one()
    assert count == 1, "a replay must not create a second deal"


@pytest.mark.asyncio
async def test_repeated_deal_number_with_different_payload_conflicts(client, session_factory):
    seed = await _seed_org_owner(session_factory, "agent")
    body = _deal_body(seed)

    first = await client.post("/api/v1/deals", headers=_headers(seed), json=body)
    assert first.status_code == 201, first.text

    second = await client.post(
        "/api/v1/deals",
        headers=_headers(seed),
        json=_deal_body(seed, deal_number=body["deal_number"], transaction_price="8000000.00"),
    )
    assert second.status_code == 409, second.text
    assert "DEAL_NUMBER_CONFLICT" in second.text
