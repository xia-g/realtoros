"""P45-IR-01 — the deal row and its outbox event commit in one transaction.

Two properties:
  * a successful ``PATCH /deals/{id}/status`` leaves both the new stage and the
    ``DEAL_STAGE_ADVANCED`` outbox row in the database;
  * a rejected outbox staging rolls the stage change back — no half-applied
    transition.
"""

from __future__ import annotations

from uuid import uuid4

import asyncpg
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from backend.api.dependencies import (
    get_active_tenant_context,
    get_current_user_or_403,
    get_verified_tenant_context,
    TenantContext,
)
from backend.api.router import api_router
from backend.config import settings
from _deal_seed import cleanup_deal, read_deal, seed_deal


def _ctx(seed: dict) -> TenantContext:
    return TenantContext(
        user_id=seed["user_id"],
        organization_id=uuid4(),
        role_code="admin",
        membership_id=uuid4(),
        tenant_id=seed["tenant_id"],
    )


def _bind(app: FastAPI, seed: dict) -> None:
    ctx = _ctx(seed)
    app.dependency_overrides[get_verified_tenant_context] = lambda: ctx
    app.dependency_overrides[get_active_tenant_context] = lambda: ctx
    app.dependency_overrides[get_current_user_or_403] = lambda: str(seed["user_id"])


@pytest.fixture
def app() -> FastAPI:
    application = FastAPI()
    application.include_router(api_router)
    return application


async def _connect():
    if not settings.DATABASE_SYNC_URL:
        pytest.skip("database DSN is not configured")
    try:
        return await asyncpg.connect(settings.DATABASE_SYNC_URL)
    except Exception as exc:  # noqa: BLE001 - environment guard
        pytest.skip(f"database is not reachable: {exc}")


@pytest.mark.asyncio
async def test_status_change_and_outbox_row_commit_together(app: FastAPI):
    conn = await _connect()
    seed = await seed_deal(conn)
    _bind(app, seed)
    try:
        transport = ASGITransport(app=app, raise_app_exceptions=False)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.patch(
                f"/api/v1/deals/{seed['deal_id']}/status",
                json={"status": "verification"},
            )
        assert response.status_code == 200, response.text
        assert response.json()["status"] == "verification"

        row = await read_deal(conn, seed)
        assert row["deal_stage"] == "VERIFICATION"

        async with conn.transaction():
            await conn.execute(
                "SELECT app.bind_session($1, NULL, 'SERVICE', 'read')",
                str(seed["tenant_id"]),
            )
            events = await conn.fetch(
                "SELECT event_type FROM outbox.outbox_events WHERE aggregate_id = $1",
                str(seed["deal_id"]),
            )
        assert [e["event_type"] for e in events] == ["DEAL_STAGE_ADVANCED"]
    finally:
        await cleanup_deal(conn, seed)
        await conn.close()


@pytest.mark.asyncio
async def test_rejected_outbox_rolls_the_stage_change_back(app: FastAPI, monkeypatch):
    conn = await _connect()
    seed = await seed_deal(conn)
    _bind(app, seed)

    import backend.platform.database.tenant_binding as binding

    async def _explode(*args, **kwargs):
        raise RuntimeError("outbox staging refused")

    monkeypatch.setattr(binding, "stage_outbox_event_sqlalchemy", _explode)
    try:
        transport = ASGITransport(app=app, raise_app_exceptions=False)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.patch(
                f"/api/v1/deals/{seed['deal_id']}/status",
                json={"status": "verification"},
            )
        assert response.status_code == 500

        assert (await read_deal(conn, seed))["deal_stage"] == "INITIATION"
        async with conn.transaction():
            await conn.execute(
                "SELECT app.bind_session($1, NULL, 'SERVICE', 'read')",
                str(seed["tenant_id"]),
            )
            assert (
                await conn.fetchval(
                    "SELECT COUNT(*) FROM outbox.outbox_events WHERE aggregate_id = $1",
                    str(seed["deal_id"]),
                )
                == 0
            )
    finally:
        await cleanup_deal(conn, seed)
        await conn.close()
