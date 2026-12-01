"""Dashboard visibility by organization role (one organization = one legal entity).

Owner decision (2026-12-01): the organization is the legal entity; roles already
exist and an ``agent`` must not see organization-wide figures. The aggregate
therefore scopes rows to the caller: ``admin`` / ``manager`` / ``viewer`` see the
organization, an ``agent`` sees only rows they own, and any unknown code falls
back to the narrow scope (fail-closed).

Two agents share one tenant, so a leak between them is unmistakable: agent 1
owns the INITIATION/CLOSING deals, agent 2 owns the MORTGAGE ones.
"""

from __future__ import annotations

from uuid import UUID, uuid4

import asyncpg
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from backend.api.dependencies import (
    TenantContext,
    get_current_user_or_403,
    get_verified_tenant_context,
)
from backend.api.router import api_router
from backend.config import settings

DSN = settings.DATABASE_SYNC_URL


@pytest.fixture
def app() -> FastAPI:
    application = FastAPI()
    application.include_router(api_router)
    return application


async def _cleanup(conn: asyncpg.Connection, tenant_id: UUID) -> None:
    async with conn.transaction():
        await conn.execute(
            "SELECT app.bind_session($1, NULL, 'SERVICE', 'cleanup')", str(tenant_id)
        )
        await conn.execute("DELETE FROM app.deal_slas WHERE tenant_id = $1", str(tenant_id))
        await conn.execute("DELETE FROM app.documents WHERE tenant_id = $1", str(tenant_id))
        await conn.execute("DELETE FROM app.tasks WHERE tenant_id = $1", str(tenant_id))
        await conn.execute("DELETE FROM app.clients WHERE tenant_id = $1", str(tenant_id))
        await conn.execute("DELETE FROM app.deals WHERE tenant_id = $1", str(tenant_id))
        await conn.execute("DELETE FROM app.properties WHERE tenant_id = $1", str(tenant_id))
        await conn.execute("DELETE FROM public.tenants WHERE tenant_id = $1", str(tenant_id))
        await conn.execute(
            "DELETE FROM public.users WHERE user_id = ANY($1::uuid[])",
            _SEEDED_USERS.get(tenant_id, []),
        )


_SEEDED_USERS: dict[UUID, list[str]] = {}


async def _seed_shared_tenant(conn: asyncpg.Connection, tenant_id: UUID) -> dict:
    agent_one, agent_two, prop_id = uuid4(), uuid4(), uuid4()
    _SEEDED_USERS[tenant_id] = [str(agent_one), str(agent_two)]

    async with conn.transaction():
        await conn.execute(
            "SELECT app.bind_session($1, $2, 'SERVICE', 'seed')",
            str(tenant_id), str(agent_one),
        )
        await conn.execute(
            "INSERT INTO public.tenants (tenant_id, name, tenant_type, status) "
            "VALUES ($1, $2, 'AGENCY', 'ACTIVE')",
            str(tenant_id), f"Scope tenant {tenant_id.hex[:8]}",
        )
        for user_id, tag in ((agent_one, "one"), (agent_two, "two")):
            await conn.execute(
                "INSERT INTO public.users (user_id, email, first_name, last_name, is_active, is_verified) "
                "VALUES ($1, $2, 'Scope', $3, true, true)",
                str(user_id), f"scope_{tag}_{user_id.hex}@example.com", tag,
            )
        await conn.execute(
            "INSERT INTO app.properties (property_id, tenant_id, cadastral_number, property_type, "
            "status, address_raw, address_parsed, total_area) "
            "VALUES ($1, $2, $3, 'APARTMENT', 'ACTIVE', 'Scope Address', '{}'::jsonb, 40.0)",
            str(prop_id), str(tenant_id), f"CAD-{prop_id.hex[:12]}",
        )

        async def deal(number: str, stage: str, price: int, lead: UUID) -> UUID:
            deal_id = uuid4()
            await conn.execute(
                "INSERT INTO app.deals (deal_id, tenant_id, deal_number, deal_stage, property_id, "
                "lead_agent_id, transaction_price) VALUES ($1, $2, $3, $4, $5, $6, $7)",
                str(deal_id), str(tenant_id), number, stage, str(prop_id), str(lead), price,
            )
            return deal_id

        deal_one = await deal("S-1", "INITIATION", 1000000, agent_one)
        await deal("S-2", "CLOSING", 500000, agent_one)
        deals_two = [await deal(f"S-{i + 3}", "MORTGAGE", 2000000, agent_two) for i in range(3)]

        for index, (agent, phone) in enumerate(
            ((agent_one, "+30000000001"), (agent_two, "+30000000002"),
             (agent_two, "+30000000003"))
        ):
            await conn.execute(
                "INSERT INTO app.clients (client_id, tenant_id, first_name, last_name, phone, "
                "client_type, qualification_status, assigned_agent_id) "
                "VALUES ($1, $2, 'Scope', $3, $4, 'INDIVIDUAL', 'ACTIVE', $5)",
                str(uuid4()), str(tenant_id), f"Client{index}", phone, str(agent),
            )

        for agent, title, days_from_now in (
            (agent_one, "Agent one overdue", -2),
            (agent_two, "Agent two overdue", -2),
            (agent_two, "Agent two open", 5),
        ):
            await conn.execute(
                "INSERT INTO app.tasks (task_id, tenant_id, title, status, priority, "
                "assignee_user_id, due_date) "
                "VALUES ($1, $2, $3, 'OPEN', 'HIGH', $4, now() + ($5 || ' days')::interval)",
                str(uuid4()), str(tenant_id), title, str(agent), str(days_from_now),
            )

        # Document 1: created by agent two, but attached to agent one's deal.
        await conn.execute(
            "INSERT INTO app.documents (document_id, tenant_id, document_type, title, "
            "lifecycle_state, deal_id, created_by) "
            "VALUES ($1, $2, 'CONTRACT', 'On agent one deal', 'UPLOADED', $3, $4)",
            str(uuid4()), str(tenant_id), str(deal_one), str(agent_two),
        )
        # Document 2: agent one's own, not attached to a deal.
        await conn.execute(
            "INSERT INTO app.documents (document_id, tenant_id, document_type, title, "
            "lifecycle_state, created_by) "
            "VALUES ($1, $2, 'CONTRACT', 'Agent one own', 'UPLOADED', $3)",
            str(uuid4()), str(tenant_id), str(agent_one),
        )
        # Document 3: agent two's own.
        await conn.execute(
            "INSERT INTO app.documents (document_id, tenant_id, document_type, title, "
            "lifecycle_state, created_by) "
            "VALUES ($1, $2, 'CONTRACT', 'Agent two own', 'VALIDATED', $3)",
            str(uuid4()), str(tenant_id), str(agent_two),
        )

        for deal_id in (deal_one, deals_two[0], deals_two[1]):
            await conn.execute(
                "INSERT INTO app.deal_slas (id, deal_id, tenant_id, stage_key, due_date) "
                "VALUES ($1, $2, $3, 'INITIATION', CURRENT_DATE - 1)",
                str(uuid4()), str(deal_id), str(tenant_id),
            )

    return {"tenant_id": tenant_id, "agent_one": agent_one, "agent_two": agent_two}


def _ctx(tenant_id: UUID, user_id: UUID, role_code: str) -> TenantContext:
    return TenantContext(
        user_id=user_id,
        organization_id=uuid4(),
        role_code=role_code,
        membership_id=uuid4(),
        tenant_id=tenant_id,
    )


@pytest.mark.asyncio
async def test_agent_sees_own_rows_and_manager_sees_the_organization(app: FastAPI):
    if not DSN:
        pytest.skip("DATABASE_SYNC_URL is not configured")
    try:
        conn = await asyncpg.connect(DSN)
    except Exception as exc:  # noqa: BLE001 - environment guard, not a behaviour check
        pytest.skip(f"database is not reachable: {exc}")

    tenant_id = uuid4()
    transport = ASGITransport(app=app)
    try:
        seeded = await _seed_shared_tenant(conn, tenant_id)

        async def overview(user_id: UUID, role_code: str) -> dict:
            app.dependency_overrides[get_verified_tenant_context] = lambda: _ctx(
                tenant_id, user_id, role_code
            )
            app.dependency_overrides[get_current_user_or_403] = lambda: str(user_id)
            async with AsyncClient(transport=transport, base_url="http://test") as client:
                response = await client.get("/api/v1/dashboard/overview")
                assert response.status_code == 200, response.text
                return response.json()

        as_agent = await overview(seeded["agent_one"], "agent")
        as_manager = await overview(seeded["agent_one"], "manager")
        as_viewer = await overview(seeded["agent_one"], "viewer")
        as_unknown = await overview(seeded["agent_one"], "superuser")

        # Agent: only the rows they own, and the answer says so.
        assert as_agent["scope"] == {"visibility": "own", "role": "agent"}
        assert as_agent["deals"]["open"]["count"] == 2
        assert as_agent["deals"]["open"]["amount"] == pytest.approx(1500000.0)
        assert {r["stage"] for r in as_agent["deals"]["by_stage"]} == {"INITIATION", "CLOSING"}
        assert as_agent["clients"]["total"] == 1
        assert as_agent["tasks"]["open"] == 1
        assert as_agent["tasks"]["overdue"] == 1
        assert as_agent["sla"]["overdue"] == 1
        # Own document plus the one attached to their deal.
        assert as_agent["documents"]["total"] == 2
        assert as_agent["money"]["deal_value_from_app_deals"] == pytest.approx(1500000.0)

        # Manager and viewer: the whole organization, labelled as such.
        for body, role in ((as_manager, "manager"), (as_viewer, "viewer")):
            assert body["scope"] == {"visibility": "organization", "role": role}
            assert body["deals"]["open"]["count"] == 5
            assert body["deals"]["open"]["amount"] == pytest.approx(7500000.0)
            assert body["clients"]["total"] == 3
            assert body["tasks"]["open"] == 3
            assert body["tasks"]["overdue"] == 2
            assert body["sla"]["overdue"] == 3
            assert body["documents"]["total"] == 3
            assert body["money"]["deal_value_from_app_deals"] == pytest.approx(7500000.0)

        # Unknown code is not a licence to see everything.
        assert as_unknown["scope"] == {"visibility": "own", "role": "superuser"}
        assert as_unknown["deals"]["open"]["count"] == 2
        assert as_unknown["clients"]["total"] == 1
    finally:
        try:
            await _cleanup(conn, tenant_id)
        finally:
            await conn.close()
