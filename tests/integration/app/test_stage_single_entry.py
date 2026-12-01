"""P45-IR-02 — one stage-change implementation, no second entry point.

``POST /deals/{id}/workflow/advance`` and ``PATCH /deals/{id}/status`` both end
in ``DealApplicationService.advance_status``: same approved graph, same
tenant-scoped lookup, same row + outbox write in the caller's transaction.
The legacy ``/advance-stage`` route is gone (405), not merely unused.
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
from _deal_seed import cleanup_deal, count_outbox, read_deal, seed_deal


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
    from backend.core.error_handlers import register_error_handlers

    application = FastAPI()
    register_error_handlers(application)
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
async def test_workflow_advance_follows_the_same_graph(app: FastAPI):
    conn = await _connect()
    seed = await seed_deal(conn)
    _bind(app, seed)
    try:
        transport = ASGITransport(app=app, raise_app_exceptions=False)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            skipped = await client.post(
                f"/api/v1/deals/{seed['deal_id']}/workflow/advance",
                json={"target": "mortgage"},
            )
            assert skipped.status_code == 422, skipped.text
            assert (await read_deal(conn, seed))["deal_stage"] == "INITIATION"

            allowed = await client.post(
                f"/api/v1/deals/{seed['deal_id']}/workflow/advance",
                json={"target": "verification"},
            )
            assert allowed.status_code == 200, allowed.text
            assert allowed.json()["status"] == "verification"

            # The other public entry point continues from the same state.
            patched = await client.patch(
                f"/api/v1/deals/{seed['deal_id']}/status",
                json={"status": "mortgage"},
            )
            assert patched.status_code == 200, patched.text
        assert (await read_deal(conn, seed))["deal_stage"] == "MORTGAGE"
        assert await count_outbox(conn, seed) == 2
    finally:
        await cleanup_deal(conn, seed)
        await conn.close()


@pytest.mark.asyncio
async def test_workflow_read_reports_allowed_next(app: FastAPI):
    conn = await _connect()
    seed = await seed_deal(conn)
    _bind(app, seed)
    try:
        transport = ASGITransport(app=app, raise_app_exceptions=False)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get(
                f"/api/v1/deals/{seed['deal_id']}/workflow"
            )
        assert response.status_code == 200, response.text
        assert set(response.json()["allowed_next_status"]) == {"verification", "cancelled"}
    finally:
        await cleanup_deal(conn, seed)
        await conn.close()


@pytest.mark.asyncio
async def test_legacy_advance_stage_entry_answers_405():
    """The non-production router keeps the legacy path as an explicit refusal."""
    from fastapi import HTTPException

    from backend.app.router import advance_deal_stage

    with pytest.raises(HTTPException) as exc:
        await advance_deal_stage(uuid4(), object(), ctx=object(), uow=object())
    assert exc.value.status_code == 405
