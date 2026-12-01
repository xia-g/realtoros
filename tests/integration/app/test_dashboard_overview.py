"""Dashboard overview (P-1) — tenant-scoped aggregate over canonical ``app.*``.

Acceptance from ``docs/agents/board/PLAN_P1.0.md`` (P-1):
  * numbers on the dashboard equal direct queries against ``app.*``;
  * a second tenant never sees the first tenant's numbers.

Runs against the real database from ``DATABASE_URL`` / ``DATABASE_SYNC_URL``
(disposable canonical bootstrap is expected). Skips when no DSN is configured.
"""

from __future__ import annotations

from uuid import UUID, uuid4

import asyncpg
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from backend.config import settings
from backend.api.router import api_router
from backend.api.dependencies import (
    get_current_user_or_403,
    get_verified_tenant_context,
    TenantContext,
)

DSN = settings.DATABASE_SYNC_URL


def _ctx(tenant_id: UUID, user_id: UUID, role_code: str = "admin") -> TenantContext:
    return TenantContext(
        user_id=user_id,
        organization_id=uuid4(),
        role_code=role_code,
        membership_id=uuid4(),
        tenant_id=tenant_id,
    )


async def _seed(conn: asyncpg.Connection, tenant_id: UUID) -> dict:
    user_id, prop_id = uuid4(), uuid4()
    # bind_session sets transaction-local GUCs; the audit trigger on app.deals
    # refuses writes without them, so seeding runs inside one transaction.
    async with conn.transaction():
        await _seed_rows(conn, tenant_id, user_id, prop_id)
    return {"tenant_id": tenant_id, "user_id": user_id, "property_id": prop_id}


async def _seed_rows(conn: asyncpg.Connection, tenant_id: UUID, user_id: UUID, prop_id: UUID) -> None:
    await conn.execute(
        "SELECT app.bind_session($1, $2, 'SERVICE', 'seed')",
        str(tenant_id), str(user_id),
    )
    await conn.execute(
        "INSERT INTO public.tenants (tenant_id, name, tenant_type, status) "
        "VALUES ($1, $2, 'AGENCY', 'ACTIVE')",
        str(tenant_id), f"Tenant {tenant_id.hex[:8]}",
    )
    await conn.execute(
        "INSERT INTO public.users (user_id, email, first_name, last_name, is_active, is_verified) "
        "VALUES ($1, $2, 'Seed', 'User', true, true)",
        str(user_id), f"seed_{tenant_id.hex[:8]}@example.com",
    )
    await conn.execute(
        "INSERT INTO app.properties (property_id, tenant_id, cadastral_number, property_type, "
        "status, address_raw, address_parsed, total_area) "
        "VALUES ($1, $2, $3, 'APARTMENT', 'ACTIVE', 'Seed Address', '{}'::jsonb, 40.0)",
        str(prop_id), str(tenant_id), f"CAD-{prop_id.hex[:12]}",
    )
    for number, stage, price in (("D-1", "INITIATION", 1000000), ("D-2", "CLOSING", 500000)):
        await conn.execute(
            "INSERT INTO app.deals (deal_id, tenant_id, deal_number, deal_stage, property_id, "
            "lead_agent_id, transaction_price) VALUES ($1, $2, $3, $4, $5, $6, $7)",
            str(uuid4()), str(tenant_id), number, stage, str(prop_id), str(user_id), price,
        )
    await conn.execute(
        "INSERT INTO app.clients (client_id, tenant_id, first_name, last_name, phone, "
        "client_type, qualification_status) "
        "VALUES ($1, $2, 'Seed', 'Client', '+10000000000', 'INDIVIDUAL', 'ACTIVE')",
        str(uuid4()), str(tenant_id),
    )
    await conn.execute(
        "INSERT INTO app.tasks (task_id, tenant_id, title, status, priority, assignee_user_id) "
        "VALUES ($1, $2, 'Overdue seed task', 'OPEN', 'HIGH', $3)",
        str(uuid4()), str(tenant_id), str(user_id),
    )
    await conn.execute(
        "UPDATE app.tasks SET due_date = now() - interval '2 days' WHERE tenant_id = $1",
        str(tenant_id),
    )
    await conn.execute(
        "INSERT INTO app.documents (document_id, tenant_id, document_type, title, lifecycle_state) "
        "VALUES ($1, $2, 'CONTRACT', 'Seed doc', 'UPLOADED')",
        str(uuid4()), str(tenant_id),
    )


async def _cleanup(conn: asyncpg.Connection, tenant_id: UUID) -> None:
    async with conn.transaction():
        await conn.execute(
            "SELECT app.bind_session($1, NULL, 'SERVICE', 'cleanup')", str(tenant_id)
        )
        agent_ids = [
            r["lead_agent_id"]
            for r in await conn.fetch(
                "SELECT DISTINCT lead_agent_id FROM app.deals WHERE tenant_id = $1",
                str(tenant_id),
            )
        ]
        for sql in (
            "DELETE FROM app.documents WHERE tenant_id = $1",
            "DELETE FROM app.tasks WHERE tenant_id = $1",
            "DELETE FROM app.clients WHERE tenant_id = $1",
            "DELETE FROM app.deals WHERE tenant_id = $1",
            "DELETE FROM app.properties WHERE tenant_id = $1",
        ):
            await conn.execute(sql, str(tenant_id))
        for agent_id in agent_ids:
            await conn.execute(
                "DELETE FROM public.users WHERE user_id = $1", str(agent_id)
            )
        await conn.execute(
            "DELETE FROM public.tenants WHERE tenant_id = $1", str(tenant_id)
        )


@pytest.fixture
def app() -> FastAPI:
    application = FastAPI()
    application.include_router(api_router)
    return application


@pytest.mark.asyncio
async def test_dashboard_overview_matches_direct_queries(app: FastAPI):
    if not DSN:
        pytest.skip("DATABASE_SYNC_URL is not configured")

    tenant_a, tenant_b = uuid4(), uuid4()
    try:
        conn = await asyncpg.connect(DSN)
    except Exception as exc:  # noqa: BLE001 - environment guard, not a behaviour check
        pytest.skip(f"database is not reachable: {exc}")

    try:
        seed_a = await _seed(conn, tenant_a)
        await _seed(conn, tenant_b)

        ctx = _ctx(seed_a["tenant_id"], seed_a["user_id"])
        app.dependency_overrides[get_verified_tenant_context] = lambda: ctx
        app.dependency_overrides[get_current_user_or_403] = lambda: str(seed_a["user_id"])

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get("/api/v1/dashboard/overview")
            assert response.status_code == 200, response.text
            body = response.json()

        assert body["deals"]["open"]["count"] == 2
        assert body["deals"]["open"]["amount"] == pytest.approx(1500000.0)
        assert body["clients"]["total"] == 1
        assert body["tasks"]["open"] == 1
        assert body["tasks"]["overdue"] == 1
        assert body["documents"]["total"] == 1
        assert body["documents"]["awaiting_review"] == 1
        assert body["money"]["available"] is False
        assert body["money"]["deal_value_from_app_deals"] == pytest.approx(1500000.0)

        stages = {row["stage"]: row["count"] for row in body["deals"]["by_stage"]}
        assert stages == {"INITIATION": 1, "CLOSING": 1}, "tenant B must not leak into A"
    finally:
        try:
            await _cleanup(conn, tenant_a)
            await _cleanup(conn, tenant_b)
        finally:
            await conn.close()


async def _seed_second_tenant(conn: asyncpg.Connection, tenant_id: UUID) -> dict:
    """Tenant B: a deliberately different shape, so any leak is unmistakable."""
    user_id, prop_id = uuid4(), uuid4()
    async with conn.transaction():
        await conn.execute(
            "SELECT app.bind_session($1, $2, 'SERVICE', 'seed')",
            str(tenant_id), str(user_id),
        )
        await conn.execute(
            "INSERT INTO public.tenants (tenant_id, name, tenant_type, status) "
            "VALUES ($1, $2, 'AGENCY', 'ACTIVE')",
            str(tenant_id), f"Tenant B {tenant_id.hex[:8]}",
        )
        await conn.execute(
            "INSERT INTO public.users (user_id, email, first_name, last_name, is_active, is_verified) "
            "VALUES ($1, $2, 'Seed', 'B', true, true)",
            str(user_id), f"seed_b_{tenant_id.hex[:8]}@example.com",
        )
        await conn.execute(
            "INSERT INTO app.properties (property_id, tenant_id, cadastral_number, property_type, "
            "status, address_raw, address_parsed, total_area) "
            "VALUES ($1, $2, $3, 'APARTMENT', 'ACTIVE', 'Seed B Address', '{}'::jsonb, 55.0)",
            str(prop_id), str(tenant_id), f"CAD-B-{prop_id.hex[:12]}",
        )
        # Five deals of tenant B: 3 in MORTGAGE, 2 in CLOSING, 9M total.
        for index in range(5):
            await conn.execute(
                "INSERT INTO app.deals (deal_id, tenant_id, deal_number, deal_stage, property_id, "
                "lead_agent_id, transaction_price) VALUES ($1, $2, $3, $4, $5, $6, $7)",
                str(uuid4()), str(tenant_id), f"B-{index}",
                "MORTGAGE" if index < 3 else "CLOSING",
                str(prop_id), str(user_id), 2000000 if index < 3 else 1500000,
            )
        for index in range(2):
            await conn.execute(
                "INSERT INTO app.clients (client_id, tenant_id, first_name, last_name, phone, "
                "client_type, qualification_status) "
                "VALUES ($1, $2, 'B', $3, $4, 'INDIVIDUAL', 'ACTIVE')",
                str(uuid4()), str(tenant_id), f"Client{index}", f"+2000000000{index}",
            )
    return {"tenant_id": tenant_id, "user_id": user_id}


@pytest.mark.asyncio
async def test_dashboard_overview_never_leaks_the_other_tenant(app: FastAPI):
    """P-4 negative scenario: the caller sees its own tenant only, in both directions.

    Tenant A and tenant B are seeded with different shapes (A: 2 deals / 1.5M,
    B: 5 deals / 9M, different stage set). A request as A must return exactly
    A's numbers and a request as B exactly B's; anything else is a tenant leak.
    """
    if not DSN:
        pytest.skip("DATABASE_SYNC_URL is not configured")

    tenant_a, tenant_b = uuid4(), uuid4()
    try:
        conn = await asyncpg.connect(DSN)
    except Exception as exc:  # noqa: BLE001 - environment guard, not a behaviour check
        pytest.skip(f"database is not reachable: {exc}")

    try:
        seed_a = await _seed(conn, tenant_a)
        seed_b = await _seed_second_tenant(conn, tenant_b)

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            app.dependency_overrides[get_verified_tenant_context] = lambda: _ctx(
                seed_a["tenant_id"], seed_a["user_id"]
            )
            app.dependency_overrides[get_current_user_or_403] = lambda: str(seed_a["user_id"])
            as_a = (await client.get("/api/v1/dashboard/overview")).json()

            app.dependency_overrides[get_verified_tenant_context] = lambda: _ctx(
                seed_b["tenant_id"], seed_b["user_id"]
            )
            app.dependency_overrides[get_current_user_or_403] = lambda: str(seed_b["user_id"])
            as_b = (await client.get("/api/v1/dashboard/overview")).json()

        # A sees its own shape only.
        assert as_a["deals"]["open"]["count"] == 2
        assert as_a["deals"]["open"]["amount"] == pytest.approx(1500000.0)
        assert as_a["clients"]["total"] == 1
        assert as_a["documents"]["total"] == 1
        assert {r["stage"] for r in as_a["deals"]["by_stage"]} == {"INITIATION", "CLOSING"}

        # B sees its own shape only — the MORTGAGE stage exists solely in B.
        assert as_b["deals"]["open"]["count"] == 5
        assert as_b["deals"]["open"]["amount"] == pytest.approx(9000000.0)
        assert as_b["clients"]["total"] == 2
        assert as_b["documents"]["total"] == 0
        assert as_b["tasks"]["open"] == 0
        assert {r["stage"]: r["count"] for r in as_b["deals"]["by_stage"]} == {
            "MORTGAGE": 3,
            "CLOSING": 2,
        }
        assert "INITIATION" not in {r["stage"] for r in as_b["deals"]["by_stage"]}
    finally:
        try:
            await _cleanup(conn, tenant_a)
            await _cleanup(conn, tenant_b)
        finally:
            await conn.close()
