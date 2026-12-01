"""P45-IR-03 — the workflow read path is tenant-scoped in SQL, not just by RLS.

A deal that belongs to another organization answers 404 on every workflow route,
exactly like a missing deal, on a privileged connection too.
"""

from __future__ import annotations

from uuid import uuid4

import asyncpg
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from backend.api.dependencies import (
    get_current_user_or_403,
    get_verified_tenant_context,
    TenantContext,
)
from backend.api.router import api_router
from backend.core.error_handlers import register_error_handlers
from backend.config import settings
from _deal_seed import OTHER_TENANT_ID, OTHER_USER_ID, cleanup_deal, read_deal, seed_deal


def _bind(app: FastAPI, seed: dict) -> None:
    """Authenticate as the first tenant while the deal lives in the other one."""
    ctx = TenantContext(
        user_id=seed["user_id"],
        organization_id=uuid4(),
        role_code="admin",
        membership_id=uuid4(),
        tenant_id=seed["tenant_id"],
    )
    app.dependency_overrides[get_verified_tenant_context] = lambda: ctx
    app.dependency_overrides[get_current_user_or_403] = lambda: str(seed["user_id"])


@pytest.fixture
def app() -> FastAPI:
    application = FastAPI()
    register_error_handlers(application)
    application.include_router(api_router)
    return application


@pytest.mark.asyncio
async def test_foreign_deal_is_404_on_every_workflow_route(app: FastAPI):
    if not settings.DATABASE_SYNC_URL:
        pytest.skip("database DSN is not configured")
    try:
        conn = await asyncpg.connect(settings.DATABASE_SYNC_URL)
    except Exception as exc:  # noqa: BLE001 - environment guard
        pytest.skip(f"database is not reachable: {exc}")

    foreign = await seed_deal(conn, tenant_id=OTHER_TENANT_ID, user_id=OTHER_USER_ID)
    caller = await seed_deal(conn)  # authenticated tenant, unrelated deal
    _bind(app, caller)
    try:
        transport = ASGITransport(app=app, raise_app_exceptions=False)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            get_resp = await client.get(f"/api/v1/deals/{foreign['deal_id']}/workflow")
            advance_resp = await client.post(
                f"/api/v1/deals/{foreign['deal_id']}/workflow/advance",
                json={"target": "verification"},
            )
            checkpoint_resp = await client.get(
                f"/api/v1/deals/{foreign['deal_id']}/workflow/checkpoint"
            )
        assert get_resp.status_code == 404, get_resp.text
        assert advance_resp.status_code == 404, advance_resp.text
        assert checkpoint_resp.status_code == 404, checkpoint_resp.text

        # The foreign deal is untouched by the refused advance.
        assert (await read_deal(conn, foreign))["deal_stage"] == "INITIATION"
    finally:
        await cleanup_deal(conn, foreign)
        await cleanup_deal(conn, caller)
        await conn.close()
