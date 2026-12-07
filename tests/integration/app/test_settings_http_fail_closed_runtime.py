"""Mode 2 acceptance: the settings HTTP endpoint under the real runtime role.

``load_effective_settings_sync`` is covered elsewhere; this test exercises the
HTTP path end to end over a ``NOBYPASSRLS`` login that is connected to a live
database.  With ``SELECT`` on ``public.system_settings`` revoked the endpoint
must fail loudly — answering ``200`` with registry defaults would hide a broken
deployment grant.
"""
from __future__ import annotations

import os
from typing import AsyncIterator
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from backend.api.dependencies import (
    TenantContext,
    get_session,
    get_verified_tenant_context,
)
from backend.api.routes import platform_settings
from backend.core.settings import REGISTRY

ADMIN_ENV_VAR = "DATABASE_URL"
RLS_ENV_VAR = "REALTOROS_RLS_DSN"
SETTINGS_URL = "/api/v1/platform/settings"


def _as_asyncpg(dsn: str) -> str:
    if dsn.startswith("[hidden: stored credential]ql://"):
        return "[hidden: stored credential]ql+asyncpg://" + dsn[len("[hidden: stored credential]ql://") :]
    return dsn


def _env(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        pytest.fail(f"{name} is not set; the fail-closed HTTP check needs a live database", pytrace=False)
    return value


@pytest.mark.asyncio
async def test_settings_endpoint_fails_closed_without_select_grant() -> None:
    admin_engine = create_async_engine(_as_asyncpg(_env(ADMIN_ENV_VAR)), poolclass=NullPool)
    runtime_engine = create_async_engine(_as_asyncpg(_env(RLS_ENV_VAR)), poolclass=NullPool)
    try:
        async with runtime_engine.connect() as conn:
            role = (await conn.execute(text("SELECT current_user"))).scalar_one()
            flags = (
                await conn.execute(
                    text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user")
                )
            ).one()
        assert not flags.rolsuper and not flags.rolbypassrls, (
            f"{RLS_ENV_VAR} must be a NOBYPASSRLS login; {role} is privileged"
        )

        sessions = async_sessionmaker(runtime_engine, class_=AsyncSession, expire_on_commit=False)
        tenant = TenantContext(
            user_id=uuid4(),
            organization_id=uuid4(),
            role_code="admin",
            membership_id=uuid4(),
            tenant_id=uuid4(),
        )

        async def _runtime_session() -> AsyncIterator[AsyncSession]:
            async with sessions() as session:
                # Same GUC the real request path binds before touching tenant-scoped tables.
                await session.execute(
                    text("SELECT set_config('app.current_tenant_id', :tid, true)"),
                    {"tid": str(tenant.tenant_id)},
                )
                yield session

        app = FastAPI()
        app.include_router(platform_settings.router, prefix="/api/v1/platform")
        app.dependency_overrides[get_session] = _runtime_session
        app.dependency_overrides[get_verified_tenant_context] = lambda: tenant

        transport = ASGITransport(app=app, raise_app_exceptions=False)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            allowed = await client.get(SETTINGS_URL)
            assert allowed.status_code == 200, allowed.text
            assert allowed.json()["count"] == len(REGISTRY)

            try:
                async with admin_engine.begin() as conn:
                    await conn.execute(text(f'REVOKE SELECT ON public.system_settings FROM "{role}"'))
                denied = await client.get(SETTINGS_URL)
            finally:
                async with admin_engine.begin() as conn:
                    await conn.execute(text(f'GRANT SELECT ON public.system_settings TO "{role}"'))

            restored = await client.get(SETTINGS_URL)

        assert denied.status_code >= 500, (
            f"settings endpoint answered {denied.status_code} without SELECT on public.system_settings"
        )
        # No registry value may leak: defaults here would look like a working install.
        populated = {key for key in REGISTRY if key in denied.text}
        assert populated == set(), f"registry keys leaked into the failed response: {sorted(populated)[:5]}"
        assert restored.status_code == 200, restored.text
    finally:
        await runtime_engine.dispose()
        await admin_engine.dispose()
