"""P45-IR-05 — won/lost is an outcome, not a stage.

``ARCHIVED`` hides whether the deal closed or was cancelled, so the dashboard
classifies an archived row by its closing date: archived with
``actual_closing_date`` is won, archived without one (a cancelled deal) is lost.
"""

from __future__ import annotations

from datetime import date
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
from backend.config import settings
from _deal_seed import cleanup_deal, seed_deal


@pytest.fixture
def app() -> FastAPI:
    application = FastAPI()
    application.include_router(api_router)
    return application


@pytest.mark.asyncio
async def test_archived_deals_split_by_closing_date(app: FastAPI):
    if not settings.DATABASE_SYNC_URL:
        pytest.skip("database DSN is not configured")
    try:
        conn = await asyncpg.connect(settings.DATABASE_SYNC_URL)
    except Exception as exc:  # noqa: BLE001 - environment guard
        pytest.skip(f"database is not reachable: {exc}")

    # A private tenant per run so the aggregate counts only these five deals.
    tenant_id, user_id = uuid4(), uuid4()
    base = await seed_deal(conn, tenant_id=tenant_id, user_id=user_id, stage="CLOSING")
    won_open = await seed_deal(
        conn, tenant_id=tenant_id, user_id=user_id, stage="COMPLETED"
    )
    won_archived = await seed_deal(
        conn, tenant_id=tenant_id, user_id=user_id, stage="ARCHIVED",
        actual_closing_date=date(2026, 11, 15),
    )
    lost_cancelled = await seed_deal(
        conn, tenant_id=tenant_id, user_id=user_id, stage="CANCELLED"
    )
    lost_archived = await seed_deal(
        conn, tenant_id=tenant_id, user_id=user_id, stage="ARCHIVED"
    )

    ctx = TenantContext(
        user_id=base["user_id"],
        organization_id=uuid4(),
        role_code="admin",
        membership_id=uuid4(),
        tenant_id=base["tenant_id"],
    )
    app.dependency_overrides[get_verified_tenant_context] = lambda: ctx
    app.dependency_overrides[get_current_user_or_403] = lambda: str(base["user_id"])

    seeds = [base, won_open, won_archived, lost_cancelled, lost_archived]
    try:
        transport = ASGITransport(app=app, raise_app_exceptions=False)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get("/api/v1/dashboard/overview")
        assert response.status_code == 200, response.text
        deals = response.json()["deals"]

        assert deals["won"]["count"] == 2, deals
        assert deals["lost"]["count"] == 2, deals
        # The archived pair is not silently counted twice in the stage table.
        assert sum(s["count"] for s in deals["by_stage"]) == 5
    finally:
        for seed in seeds:
            await cleanup_deal(conn, seed)
        async with conn.transaction():
            await conn.execute(
                "SELECT app.bind_session($1, NULL, 'SERVICE', 'cleanup')", str(tenant_id)
            )
            await conn.execute("DELETE FROM public.users WHERE user_id = $1", str(user_id))
            await conn.execute(
                "DELETE FROM public.tenants WHERE tenant_id = $1", str(tenant_id)
            )
        await conn.close()
