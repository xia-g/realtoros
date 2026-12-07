"""F-9 contract: POST /api/v1/accounting/postings is complete or rejected.

Exercises the real FastAPI app against PostgreSQL. A complete posting writes
``app.ledger_entries`` together with its ``app.posting_legs``; anything short of
the invariant is answered with 422 ``POSTING_INCOMPLETE`` and leaves no row.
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
    yield
    async with async_session_factory() as session:
        await session.execute(text("SELECT set_config('app.worker_mode', 'true', true);"))
        await session.execute(text("DELETE FROM outbox.outbox_events"))
        await session.commit()


@pytest_asyncio.fixture
async def client() -> AsyncGenerator:
    transport = ASGITransport(app=create_app())
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


@pytest_asyncio.fixture
async def tenant_and_headers(client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]):
    tid = uuid4()
    uid = uuid4()
    async with session_factory() as session:
        await session.execute(
            text("SELECT app.bind_session(:t, :u, 'SERVICE', 'verify')"),
            {"t": str(tid), "u": str(tid)},
        )
        await session.execute(
            text(
                """
                INSERT INTO public.tenants (tenant_id, name, tenant_type, status)
                VALUES (:t, 'F9 Contract Tenant', 'AGENCY', 'ACTIVE')
                ON CONFLICT (tenant_id) DO NOTHING;
                """
            ),
            {"t": str(tid)},
        )
        await session.execute(
            text(
                """
                INSERT INTO public.users (user_id, email, first_name, last_name, is_active, is_verified)
                VALUES (:u, :e, 'F9', 'Tester', true, true)
                ON CONFLICT (user_id) DO NOTHING;
                """
            ),
            {"u": str(uid), "e": f"f9_{tid.hex[:6]}@example.com"},
        )
        await session.commit()

    resp = await client.post(
        "/api/v1/auth/token",
        json={"tenant_id": str(tid), "user_id": str(uid), "actor_type": "USER", "scopes": ["*"]},
    )
    assert resp.status_code == 200, resp.text
    token = resp.json()["access_token"]
    return tid, {"Authorization": f"Bearer {token}"}


def _legs(*pairs: tuple[str, float, float]) -> list[dict]:
    return [
        {"account_number": acc, "debit_amount": d, "credit_amount": c} for acc, d, c in pairs
    ]


async def _post(client: AsyncClient, headers: dict, legs: list[dict]):
    return await client.post(
        "/api/v1/accounting/postings",
        headers=headers,
        json={"description": "contract probe", "legs": legs},
    )


async def _ledger_counts(session_factory, tenant_id) -> tuple[int, int]:
    async with session_factory() as session:
        await session.execute(
            text("SELECT app.bind_session(:t, :u, 'SERVICE', 'verify')"),
            {"t": str(tenant_id), "u": str(tenant_id)},
        )
        entries = (
            await session.execute(
                text("SELECT count(*) FROM app.ledger_entries WHERE tenant_id = :t"),
                {"t": str(tenant_id)},
            )
        ).scalar_one()
        legs = (
            await session.execute(
                text(
                    "SELECT count(*) FROM app.posting_legs l "
                    "JOIN app.ledger_entries e ON e.ledger_entry_id = l.ledger_entry_id "
                    "WHERE e.tenant_id = :t"
                ),
                {"t": str(tenant_id)},
            )
        ).scalar_one()
    return entries, legs


@pytest.mark.asyncio
async def test_complete_posting_persists_entry_and_legs(
    client: AsyncClient, tenant_and_headers, session_factory
) -> None:
    tid, headers = tenant_and_headers
    resp = await _post(
        client, headers, _legs(("51", 500000.0, 0.0), ("76", 0.0, 500000.0))
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["total_debit"] == resp.json()["total_credit"] == 500000.0
    entries, legs = await _ledger_counts(session_factory, tid)
    assert (entries, legs) == (1, 2)


@pytest.mark.asyncio
async def test_single_leg_is_rejected(client: AsyncClient, tenant_and_headers, session_factory) -> None:
    tid, headers = tenant_and_headers
    resp = await _post(client, headers, _legs(("51", 100.0, 0.0)))
    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"]["error"]["code"] == "POSTING_INCOMPLETE"
    assert await _ledger_counts(session_factory, tid) == (0, 0)


@pytest.mark.asyncio
async def test_same_side_legs_are_rejected(client: AsyncClient, tenant_and_headers) -> None:
    _, headers = tenant_and_headers
    resp = await _post(client, headers, _legs(("51", 100.0, 0.0), ("76", 100.0, 0.0)))
    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"]["error"]["code"] == "POSTING_INCOMPLETE"


@pytest.mark.asyncio
async def test_unbalanced_legs_are_rejected(client: AsyncClient, tenant_and_headers) -> None:
    _, headers = tenant_and_headers
    resp = await _post(client, headers, _legs(("51", 100.0, 0.0), ("76", 0.0, 90.0)))
    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"]["error"]["code"] == "POSTING_INCOMPLETE"


@pytest.mark.asyncio
async def test_leg_with_zero_amounts_is_rejected(client: AsyncClient, tenant_and_headers) -> None:
    _, headers = tenant_and_headers
    resp = await _post(client, headers, _legs(("51", 100.0, 0.0), ("76", 0.0, 100.0), ("90", 0.0, 0.0)))
    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"]["error"]["code"] == "POSTING_INCOMPLETE"


@pytest.mark.asyncio
async def test_empty_legs_are_rejected_without_writes(
    client: AsyncClient, tenant_and_headers, session_factory
) -> None:
    tid, headers = tenant_and_headers
    resp = await _post(client, headers, [])
    assert resp.status_code in (400, 422), resp.text
    assert await _ledger_counts(session_factory, tid) == (0, 0)


@pytest.mark.asyncio
async def test_zero_posting_is_rejected_without_writes(
    client: AsyncClient, tenant_and_headers, session_factory
) -> None:
    tid, headers = tenant_and_headers
    resp = await _post(client, headers, _legs(("51", 0.0, 0.0), ("76", 0.0, 0.0)))
    assert resp.status_code == 422, resp.text
    assert await _ledger_counts(session_factory, tid) == (0, 0)
