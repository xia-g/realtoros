"""Automated API integration tests for FastAPI application routes, auth, and error handlers.

All requests go through the real FastAPI app backed by PostgreSQL
(PostgresRepository / PostgresUnitOfWork). FK targets (tenants, users,
properties) are seeded per test so real foreign-key constraints hold.
"""
from __future__ import annotations

from typing import AsyncGenerator, Dict
from uuid import uuid4

import httpx
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app.main import create_app
from backend.database import async_session_factory


@pytest_asyncio.fixture
async def session_factory() -> async_sessionmaker[AsyncSession]:
    yield async_session_factory


@pytest_asyncio.fixture(autouse=True)
async def _release_outbox_events():
    """Delete outbox events produced by API writes so claimable PENDING work
    does not leak into the outbox publisher suite."""
    yield
    async with async_session_factory() as session:
        await session.execute(text("SELECT set_config('app.worker_mode', 'true', true);"))
        await session.execute(text("DELETE FROM outbox.outbox_events"))
        await session.commit()


@pytest_asyncio.fixture
def client_transport():
    app = create_app()
    return ASGITransport(app=app)


async def _seed_tenant_user_property(session_factory: async_sessionmaker[AsyncSession]):
    tid = uuid4()
    uid = uuid4()
    prop_id = uuid4()
    async with session_factory() as session:
        await session.execute(
            text("SELECT app.bind_session(:t, :u, 'SERVICE', 'verify')"),
            {"t": str(tid), "u": str(tid)},
        )
        await session.execute(
            text(
                """
                INSERT INTO public.tenants (tenant_id, name, tenant_type, status)
                VALUES (:t, 'Test Tenant', 'AGENCY', 'ACTIVE')
                ON CONFLICT (tenant_id) DO NOTHING;
                """
            ),
            {"t": str(tid)},
        )
        await session.execute(
            text(
                """
                INSERT INTO public.users (user_id, email, first_name, last_name, is_active, is_verified)
                VALUES (:u, :e, 'Test', 'User', true, true)
                ON CONFLICT (user_id) DO NOTHING;
                """
            ),
            {"u": str(uid), "e": f"test_{tid.hex[:6]}@example.com"},
        )
        await session.execute(
            text(
                """
                INSERT INTO app.properties (property_id, tenant_id, cadastral_number, property_type, status, address_raw, address_parsed, total_area)
                VALUES (:p, :t, :cad, 'APARTMENT', 'ACTIVE', 'Test Address 1', '{}'::jsonb, 54.5)
                ON CONFLICT (property_id) DO NOTHING;
                """
            ),
            {"p": str(prop_id), "t": str(tid), "cad": f"77:01:{prop_id.int % 10**7:07d}:1"},
        )
        await session.commit()
    return tid, uid, str(prop_id)


async def _issue_token(client: AsyncClient, tid, uid, scopes=["*"]):
    resp = await client.post(
        "/api/v1/auth/token",
        json={"tenant_id": str(tid), "user_id": str(uid), "actor_type": "USER", "scopes": scopes},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["access_token"]


@pytest.mark.asyncio
async def test_healthz_endpoint(client_transport):
    async with AsyncClient(transport=client_transport, base_url="http://test") as client:
        resp = await client.get("/healthz")
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "healthy"
        assert data["service"] == "realtoros-backend"


@pytest.mark.asyncio
async def test_auth_token_issuance(client_transport):
    tid = str(uuid4())
    uid = str(uuid4())
    async with AsyncClient(transport=client_transport, base_url="http://test") as client:
        resp = await client.post(
            "/api/v1/auth/token",
            json={
                "tenant_id": tid,
                "user_id": uid,
                "actor_type": "USER",
                "scopes": ["crm:read", "crm:write", "deals:write", "accounting:write", "ai:execute"],
            },
        )
        assert resp.status_code == 200
        data = resp.json()
        assert "access_token" in data
        assert data["token_type"] == "Bearer"
        assert data["expires_in"] == 3600


@pytest.mark.asyncio
async def test_tenant_auth_enforcement_and_unauthorized_rejection(client_transport):
    async with AsyncClient(transport=client_transport, base_url="http://test") as client:
        resp = await client.post(
            "/api/v1/clients",
            json={"full_name": "Тестовый Клиент", "phone": "+799****2233"},
        )
        assert resp.status_code == 401
        data = resp.json()
        assert "detail" in data
        assert "Missing or invalid Bearer authorization header" in data["detail"]


@pytest.mark.asyncio
async def test_crm_and_deal_api_lifecycle(client_transport, session_factory):
    tid, uid, property_id = await _seed_tenant_user_property(session_factory)

    async with AsyncClient(transport=client_transport, base_url="http://test") as client:
        token = await _issue_token(client, tid, uid)
        headers = {"Authorization": f"Bearer {token}"}

        client_res = await client.post(
            "/api/v1/clients",
            headers=headers,
            json={"full_name": "Сергей Кузнецов", "phone": "+790****2233", "email": "sergey@example.com"},
        )
        assert client_res.status_code == 201, client_res.text
        client_data = client_res.json()
        assert client_data["full_name"] == "Сергей Кузнецов"
        assert client_data["status"] == "lead"

        deal_res = await client.post(
            "/api/v1/deals",
            headers=headers,
            json={"deal_number": "D-2026-001", "transaction_price": 18500000.0, "property_id": property_id},
        )
        assert deal_res.status_code == 201, deal_res.text
        deal_data = deal_res.json()
        assert deal_data["deal_number"] == "D-2026-001"
        assert deal_data["transaction_price"] == 18500000.0
        assert deal_data["deal_stage"] == "INITIATION"
        deal_id = deal_data["id"]

        advance_res = await client.post(
            f"/api/v1/deals/{deal_id}/advance-stage",
            headers=headers,
            json={"target_stage": "VERIFICATION"},
        )
        # P-5: INITIATION -> VERIFICATION is on the Owner-approved graph.
        assert advance_res.status_code == 200, advance_res.text
        assert advance_res.json()["deal_stage"] == "VERIFICATION"

        # A skip (VERIFICATION -> CLOSING) is not on the graph and must be refused.
        skip_res = await client.post(
            f"/api/v1/deals/{deal_id}/advance-stage",
            headers=headers,
            json={"target_stage": "CLOSING"},
        )
        assert skip_res.status_code == 422, skip_res.text
        assert "is not approved" in skip_res.text


@pytest.mark.asyncio
async def test_accounting_postings_api_balanced_and_unbalanced(
    client_transport, session_factory
):
    tid, uid, _ = await _seed_tenant_user_property(session_factory)

    async with AsyncClient(transport=client_transport, base_url="http://test") as client:
        token = await _issue_token(client, tid, uid)
        headers = {"Authorization": f"Bearer {token}"}

        balanced_res = await client.post(
            "/api/v1/accounting/postings",
            headers=headers,
            json={
                "description": "Advance commission deposit",
                "legs": [
                    {"account_number": "51", "debit_amount": 500000.0, "credit_amount": 0.0},
                    {"account_number": "76", "debit_amount": 0.0, "credit_amount": 500000.0},
                ],
            },
        )
        assert balanced_res.status_code == 201, balanced_res.text
        assert balanced_res.json()["total_debit"] == 500000.0
        assert balanced_res.json()["total_credit"] == 500000.0

        unbalanced_res = await client.post(
            "/api/v1/accounting/postings",
            headers=headers,
            json={
                "description": "Unbalanced entry",
                "legs": [
                    {"account_number": "51", "debit_amount": 500000.0, "credit_amount": 0.0},
                    {"account_number": "76", "debit_amount": 0.0, "credit_amount": 499999.0},
                ],
            },
        )
        assert unbalanced_res.status_code == 422, unbalanced_res.text
        prob = unbalanced_res.json()
        assert prob["status"] == 422
        assert "domain-invariant-violation" in prob.get("type", "")


@pytest.mark.asyncio
async def test_ai_tool_execution_api_and_legal_gate(client_transport, session_factory):
    tid, uid, _ = await _seed_tenant_user_property(session_factory)

    async with AsyncClient(transport=client_transport, base_url="http://test") as client:
        token = await _issue_token(client, tid, uid)
        headers = {"Authorization": f"Bearer {token}"}

        ungated_res = await client.post(
            "/api/v1/ai/execute-tool",
            headers=headers,
            json={
                "domain_id": "D03",
                "tool_name": "match_buyer_preferences",
                "required_autonomy": "L2",
                "arguments": {"budget_max": 20000000.0},
            },
        )
        assert ungated_res.status_code == 200
        assert ungated_res.json()["status"] == "EXECUTED"

        gated_res = await client.post(
            "/api/v1/ai/execute-tool",
            headers=headers,
            json={
                "domain_id": "D07",
                "tool_name": "submit_deal_to_registration",
                "required_autonomy": "L2",
                "arguments": {"deal_id": str(uuid4())},
                "required_gate": "G3",
            },
        )
        assert gated_res.status_code == 200
        gated_data = gated_res.json()
        assert gated_data["status"] == "SUSPENDED"
        approval_id = gated_data["approval_id"]

        grant_res = await client.post(
            f"/api/v1/ai/approvals/{approval_id}/grant",
            headers=headers,
        )
        assert grant_res.status_code == 200
        assert grant_res.json()["status"] == "GRANTED"

        d10_res = await client.post(
            "/api/v1/ai/execute-tool",
            headers=headers,
            json={
                "domain_id": "D10",
                "tool_name": "calculate_ndfl_withholding",
                "required_autonomy": "L1",
                "arguments": {"cadastral_value": 15000000.0},
            },
        )
        assert d10_res.status_code == 403, d10_res.text
        prob = d10_res.json()
        assert prob["status"] == 403
        assert "legal-gate-blocked" in prob.get("type", "")
