"""Platform settings API — read/write contract over the canonical settings tables.

Covers: registry-backed listing, admin-only writes, validation (unknown key,
range, global-only key scoped to a tenant), the tenant override taking
precedence, and role visibility.
"""

from __future__ import annotations

from uuid import uuid4

import asyncpg
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from backend.api.dependencies import (
    TenantContext,
    get_session,
    get_verified_tenant_context,
)
from backend.api.router import api_router
from backend.config import settings
from backend.core.settings import REGISTRY
from backend.core.settings.store import invalidate_settings_cache
from backend.platform.database.tenant_binding import ActorContext, bind_sqlalchemy_session


def _context(tenant_id, user_id, role: str) -> TenantContext:
    return TenantContext(
        user_id=user_id,
        organization_id=uuid4(),
        role_code=role,
        membership_id=uuid4(),
        tenant_id=tenant_id,
    )


async def _seed_actor(conn: asyncpg.Connection, tenant_id, user_id) -> None:
    await conn.execute(
        "INSERT INTO public.tenants (tenant_id, name, tenant_type) "
        "VALUES ($1, $2, 'AGENCY') ON CONFLICT DO NOTHING",
        tenant_id,
        f"settings-test-{tenant_id}",
    )
    await conn.execute(
        "INSERT INTO public.users (user_id, email, first_name, last_name) "
        "VALUES ($1, $2, 'Settings', 'Test') ON CONFLICT DO NOTHING",
        user_id,
        f"settings-{user_id.hex}@example.test",
    )


async def _cleanup(conn: asyncpg.Connection, tenant_id, user_id, originals) -> None:
    for key, value in originals.items():
        if value is None:
            await conn.execute(
                "DELETE FROM public.system_settings WHERE setting_key = $1", key
            )
        else:
            await conn.execute(
                "UPDATE public.system_settings SET setting_value = $2::jsonb WHERE setting_key = $1",
                key,
                value,
            )
    await conn.execute(
        "UPDATE public.system_settings SET updated_by = NULL WHERE updated_by = $1", user_id
    )
    await conn.execute(
        "DELETE FROM public.tenant_configurations WHERE tenant_id = $1", tenant_id
    )
    await conn.execute("DELETE FROM public.tenants WHERE tenant_id = $1", tenant_id)
    await conn.execute("DELETE FROM public.users WHERE user_id = $1", user_id)
    invalidate_settings_cache()


@pytest.fixture
def app() -> FastAPI:
    application = FastAPI()
    application.include_router(api_router)
    return application


@pytest.fixture
async def env(app: FastAPI):
    if not settings.DATABASE_URL or not settings.DATABASE_SYNC_URL:
        pytest.skip("database DSN is not configured")
    if not settings.DATABASE_ADMIN_URL:
        pytest.fail(
            "DATABASE_ADMIN_URL is not set; seeding a tenant needs a privileged "
            "session because public.tenants is RLS-protected and admin-only",
            pytrace=False,
        )
    # Setup and cleanup run as the admin role; the app engine below stays on the
    # NOBYPASSRLS runtime DSN so the API exercises the real policies.
    try:
        conn = await asyncpg.connect(settings.DATABASE_ADMIN_URL.replace("+asyncpg", ""))
    except Exception as exc:  # noqa: BLE001 - environment guard
        pytest.skip(f"database is not reachable: {exc}")
    if await conn.fetchval("SELECT to_regclass('public.tenants')") is None:
        await conn.close()
        pytest.skip("database is not bootstrapped from canonical_schema_bootstrap.sql")

    engine = create_async_engine(settings.DATABASE_URL, future=True)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    async def _client(tenant: TenantContext) -> AsyncClient:
        async def _session():
            # Mirror backend.database.get_session: the tenant is bound before the
            # route runs, so tenant-scoped policies (tenant_configurations) apply
            # to the same tenant the verified context names.
            async with session_factory() as session:
                try:
                    await bind_sqlalchemy_session(
                        session,
                        ActorContext(tenant_id=tenant.tenant_id, user_id=tenant.user_id),
                    )
                    yield session
                    await session.commit()
                except Exception:
                    await session.rollback()
                    raise

        app.dependency_overrides[get_verified_tenant_context] = lambda: tenant
        app.dependency_overrides[get_session] = _session
        return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")

    tenant_id, user_id = uuid4(), uuid4()
    await _seed_actor(conn, tenant_id, user_id)
    originals = {
        key: await conn.fetchval(
            "SELECT setting_value FROM public.system_settings WHERE setting_key = $1", key
        )
        for key in ("retention.outbox_dedup_days", "retention.document_years")
    }

    try:
        yield {
            "client": _client,
            "tenant_id": tenant_id,
            "user_id": user_id,
            "conn": conn,
        }
    finally:
        app.dependency_overrides.clear()
        await _cleanup(conn, tenant_id, user_id, originals)
        await conn.close()
        await engine.dispose()
        invalidate_settings_cache()


@pytest.mark.asyncio
async def test_list_returns_the_whole_registry_with_sources(env):
    async with await env["client"](_context(env["tenant_id"], env["user_id"], "admin")) as client:
        response = await client.get("/api/v1/platform/settings")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["count"] == len(REGISTRY)
    assert set(body["settings"]) == set(REGISTRY)
    assert all(item["source"] in {"default", "global", "tenant"} for item in body["items"])
    assert body["scope"] == {"tenant_id": str(env["tenant_id"]), "role": "admin"}


@pytest.mark.asyncio
async def test_admin_updates_a_global_retention_value(env):
    async with await env["client"](_context(env["tenant_id"], env["user_id"], "admin")) as client:
        before = (await client.get("/api/v1/platform/settings")).json()
        original = before["settings"]["retention.outbox_dedup_days"]

        updated = await client.put(
            "/api/v1/platform/settings",
            json={"scope": "global", "settings": {"retention.outbox_dedup_days": 45}},
        )
        assert updated.status_code == 200, updated.text
        assert updated.json()["updated"] == {"retention.outbox_dedup_days": 45}

        after = (await client.get("/api/v1/platform/settings")).json()
        assert after["settings"]["retention.outbox_dedup_days"] == 45
        item = next(i for i in after["items"] if i["key"] == "retention.outbox_dedup_days")
        assert item["source"] == "global"

        restored = await client.put(
            "/api/v1/platform/settings",
            json={"scope": "global", "settings": {"retention.outbox_dedup_days": original}},
        )
        assert restored.status_code == 200, restored.text


@pytest.mark.asyncio
async def test_unknown_key_and_out_of_range_value_are_rejected(env):
    async with await env["client"](_context(env["tenant_id"], env["user_id"], "admin")) as client:
        unknown = await client.put(
            "/api/v1/platform/settings",
            json={"settings": {"retention.does_not_exist": 1}},
        )
        assert unknown.status_code == 422
        assert unknown.json()["detail"]["code"] == "UNKNOWN_SETTING"

        out_of_range = await client.put(
            "/api/v1/platform/settings",
            json={"settings": {"retention.outbox_dedup_days": 0}},
        )
        assert out_of_range.status_code == 422
        assert out_of_range.json()["detail"]["code"] == "INVALID_SETTING_VALUE"


@pytest.mark.asyncio
async def test_global_only_setting_cannot_be_overridden_per_tenant(env):
    async with await env["client"](_context(env["tenant_id"], env["user_id"], "admin")) as client:
        response = await client.put(
            "/api/v1/platform/settings",
            json={"scope": "tenant", "settings": {"retention.outbox_dedup_days": 30}},
        )
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "INVALID_SETTING_VALUE"


@pytest.mark.asyncio
async def test_tenant_override_wins_for_that_tenant_only(env):
    tenant_ctx = _context(env["tenant_id"], env["user_id"], "admin")
    async with await env["client"](tenant_ctx) as client:
        response = await client.put(
            "/api/v1/platform/settings",
            json={"scope": "tenant", "settings": {"retention.document_years": 7}},
        )
        assert response.status_code == 200, response.text

        mine = (await client.get("/api/v1/platform/settings")).json()
        item = next(i for i in mine["items"] if i["key"] == "retention.document_years")
        assert mine["settings"]["retention.document_years"] == 7
        assert item["source"] == "tenant"

    other_ctx = _context(uuid4(), env["user_id"], "admin")
    async with await env["client"](other_ctx) as client:
        other = (await client.get("/api/v1/platform/settings")).json()
    assert other["settings"]["retention.document_years"] == REGISTRY["retention.document_years"].default


@pytest.mark.asyncio
async def test_roles_gate_reads_and_writes(env):
    async with await env["client"](_context(env["tenant_id"], env["user_id"], "agent")) as client:
        assert (await client.get("/api/v1/platform/settings")).status_code == 403

    tenant_ctx = _context(env["tenant_id"], env["user_id"], "viewer")
    async with await env["client"](tenant_ctx) as client:
        write = await client.put(
            "/api/v1/platform/settings",
            json={"settings": {"retention.lead_expiry_days": 20}},
        )
        assert write.status_code == 403

    manager = _context(env["tenant_id"], env["user_id"], "manager")
    async with await env["client"](manager) as client:
        assert (await client.get("/api/v1/platform/settings")).status_code == 200
        assert (
            await client.put(
                "/api/v1/platform/settings",
                json={"settings": {"retention.lead_expiry_days": 20}},
            )
        ).status_code == 403


@pytest.mark.asyncio
async def test_domains_are_derived_from_settings(env):
    async with await env["client"](_context(env["tenant_id"], env["user_id"], "admin")) as client:
        response = await client.get("/api/v1/platform/settings/domains")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["primary_domain"] == "realtoros.local"
    assert body["domains"]["api"] == "https://api.realtoros.local"
