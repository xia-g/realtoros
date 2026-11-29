"""Integration tests proving API endpoints write to real PostgreSQL via
PostgresRepository / PostgresUnitOfWork (not in-memory stubs).

Each test exercises a real FastAPI request through create_app(), then
verifies the row landed in PostgreSQL by direct SQL against the catalog.
"""
from __future__ import annotations

from typing import AsyncGenerator
from uuid import uuid4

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
    """Delete outbox events produced by the API so claimable PENDING work does
    not leak into the outbox publisher suite, which claims any PENDING row."""
    yield
    async with async_session_factory() as session:
        await session.execute(text("SELECT set_config('app.worker_mode', 'true', true);"))
        await session.execute(text("DELETE FROM outbox.outbox_events"))
        await session.commit()


@pytest_asyncio.fixture
async def client() -> AsyncGenerator:
    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


@pytest_asyncio.fixture
async def tenant_and_headers(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
):
    """Seed a tenant + user + property in public/app, issue a JWT, return (tenant_id, headers)."""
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

    resp = await client.post(
        "/api/v1/auth/token",
        json={"tenant_id": str(tid), "user_id": str(uid), "actor_type": "USER", "scopes": ["*"]},
    )
    assert resp.status_code == 200, resp.text
    token = resp.json()["access_token"]
    return tid, str(prop_id), {"Authorization": f"Bearer {token}"}


async def _table_has_row(
    session_factory: async_sessionmaker[AsyncSession],
    schema: str,
    table: str,
    pk_col: str,
    pk_val: str,
    tenant_id=None,
) -> bool:
    async with session_factory() as session:
        if tenant_id is not None:
            await session.execute(
                text("SELECT app.bind_session(:t, :u, 'SERVICE', 'verify')"),
                {"t": str(tenant_id), "u": str(tenant_id)},
            )
        res = await session.execute(
            text(f"SELECT 1 FROM {schema}.{table} WHERE {pk_col} = :v LIMIT 1"),
            {"v": pk_val},
        )
        return res.first() is not None


@pytest.mark.asyncio
async def test_client_api_persists_to_postgres(
    client: AsyncClient,
    tenant_and_headers,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """POST /api/v1/clients must create a row in app.clients visible under RLS."""
    tid, prop_id, headers = tenant_and_headers
    resp = await client.post(
        "/api/v1/clients",
        headers=headers,
        json={"full_name": "Сергей Кузнецов", "phone": "+790****2233", "email": "sergey@example.com"},
    )
    assert resp.status_code == 201, resp.text
    client_id = resp.json()["id"]

    assert await _table_has_row(
        session_factory, "app", "clients", "client_id", client_id, tenant_id=tid
    )


@pytest.mark.asyncio
async def test_deal_api_persists_to_postgres(
    client: AsyncClient,
    tenant_and_headers,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """POST /api/v1/deals must create a row in app.deals visible under RLS."""
    tid, prop_id, headers = tenant_and_headers
    resp = await client.post(
        "/api/v1/deals",
        headers=headers,
        json={"deal_number": "D-2026-001", "transaction_price": 18500000.0, "property_id": prop_id},
    )
    assert resp.status_code == 201, resp.text
    deal_id = resp.json()["id"]

    assert await _table_has_row(
        session_factory, "app", "deals", "deal_id", deal_id, tenant_id=tid
    )


@pytest.mark.asyncio
async def test_accounting_posting_api_persists_to_postgres(
    client: AsyncClient,
    tenant_and_headers,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """POST /api/v1/accounting/postings must create a row in app.ledger_entries visible under RLS."""
    tid, prop_id, headers = tenant_and_headers
    resp = await client.post(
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
    assert resp.status_code == 201, resp.text
    entry_id = resp.json()["id"]

    assert await _table_has_row(
        session_factory, "app", "ledger_entries", "ledger_entry_id", entry_id, tenant_id=tid
    )


@pytest.mark.asyncio
async def test_auth_token_no_db_write(client: AsyncClient) -> None:
    """Auth token issuance must not require DB writes and returns a JWT."""
    tid = uuid4()
    uid = uuid4()
    resp = await client.post(
        "/api/v1/auth/token",
        json={"tenant_id": str(tid), "user_id": str(uid), "actor_type": "USER", "scopes": ["*"]},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert "access_token" in data
