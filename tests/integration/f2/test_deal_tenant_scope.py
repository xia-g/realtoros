"""CO-3 — deal reads and stage transitions carry the trusted tenant predicate.

Covers §7.1 item 2: ``find_all()`` gets a server-side tenant spec, and
``advance_status()`` does a tenant-scoped lookup instead of a bare primary-key
read. Both are asserted through the deployed API on a database where the
connection may bypass RLS (Mode 1), so passing proves the predicate is in SQL,
not only in the policy.
"""

from __future__ import annotations

import uuid

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

from backend.main import app
from backend.config import settings

import jwt as pyjwt
import time


def _make_jwt(tenant_id: uuid.UUID, user_id: uuid.UUID) -> str:
    payload = {
        "tid": str(tenant_id),
        "sub": str(user_id),
        "actor_type": "USER",
        "scopes": ["*"],
        "iat": int(time.time()),
        "exp": int(time.time()) + 3600,
    }
    return pyjwt.encode(payload, settings.SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


async def _seed_deal(session, ctx: dict, number: str) -> uuid.UUID:
    deal_id = uuid.uuid4()
    property_id = uuid.uuid4()
    async with session.begin():
        await session.execute(
            text("SELECT app.bind_session(:t, :u, 'USER', NULL)"),
            {"t": str(ctx["tenant_id"]), "u": str(ctx["user_id"])},
        )
        await session.execute(
            text(
                "INSERT INTO app.properties (property_id, tenant_id, property_type, status, "
                "address_parsed, address_raw, created_by) "
                "VALUES (:p, :t, 'APARTMENT', 'DRAFT', '{}'::jsonb, 'CO-3 test address', :u)"
            ),
            {"p": str(property_id), "t": str(ctx["tenant_id"]), "u": str(ctx["user_id"])},
        )
        await session.execute(
            text(
                "INSERT INTO app.deals (deal_id, tenant_id, deal_number, deal_stage, "
                "property_id, lead_agent_id, transaction_price) "
                "VALUES (:d, :t, :n, 'INITIATION', :p, :u, 100000.00)"
            ),
            {
                "d": str(deal_id),
                "t": str(ctx["tenant_id"]),
                "n": number,
                "p": str(property_id),
                "u": str(ctx["user_id"]),
            },
        )
    return deal_id


@pytest.mark.asyncio
async def test_list_deals_is_tenant_scoped(f2_session, f2_tenant, f2_second_tenant):
    """A foreign ``organization_id`` filter cannot widen the result set."""
    own = await _seed_deal(f2_session, f2_tenant, f"CO3-{uuid.uuid4().hex[:8]}")
    foreign = await _seed_deal(f2_session, f2_second_tenant, f"CO3-{uuid.uuid4().hex[:8]}")

    headers = {"Authorization": f"Bearer {_make_jwt(f2_tenant['tenant_id'], f2_tenant['user_id'])}"}
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        plain = await client.get("/api/v1/deals", headers=headers)
        assert plain.status_code == 200, plain.text
        ids = {item["id"] for item in plain.json()["items"]}
        assert str(own) in ids
        assert str(foreign) not in ids

        widened = await client.get(
            "/api/v1/deals",
            params={"organization_id": str(f2_second_tenant["tenant_id"])},
            headers=headers,
        )
        assert widened.status_code == 200, widened.text
        widened_ids = {item["id"] for item in widened.json()["items"]}
        assert str(foreign) not in widened_ids
        assert widened.json()["total"] == 0


@pytest.mark.asyncio
async def test_advance_status_on_foreign_deal_is_404(f2_session, f2_tenant, f2_second_tenant):
    """Stage advance resolves the deal inside the caller's tenant, never by id alone."""
    own = await _seed_deal(f2_session, f2_tenant, f"CO3-{uuid.uuid4().hex[:8]}")
    foreign = await _seed_deal(f2_session, f2_second_tenant, f"CO3-{uuid.uuid4().hex[:8]}")

    headers = {"Authorization": f"Bearer {_make_jwt(f2_tenant['tenant_id'], f2_tenant['user_id'])}"}
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.patch(
            f"/api/v1/deals/{foreign}/status",
            json={"status": "VERIFICATION"},
            headers=headers,
        )
        assert resp.status_code == 404, resp.text

        # Same tenant: PATCH /status now follows the Owner-approved graph (P-5),
        # so this answers 200 — proof the tenant-scoped lookup found the row.
        same = await client.patch(
            f"/api/v1/deals/{own}/status",
            json={"status": "VERIFICATION"},
            headers=headers,
        )
        assert same.status_code == 200, same.text
        assert same.json()["status"] == "verification"
