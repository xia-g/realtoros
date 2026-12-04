"""P0.6-F2 integration test fixtures — against the DEPLOYED backend.main:app.

These fixtures exercise the real execution path (uvicorn backend.main:app ->
backend.api.router), NOT the abandoned backend/app/ module.

All DB access uses the existing shared infrastructure:
  - backend.database.async_session_factory (AsyncAdaptedQueuePool engine)
  - app.bind_session / app.clear_session for tenant context
  - JWT issued via backend.platform.auth.token.create_jwt_token

Tenant context is bound BEFORE tenant-scoped writes and cleared on release.
Actor identity comes from the authenticated JWT (sub claim), never from body.
"""

from __future__ import annotations

import uuid
from typing import AsyncGenerator

import os
from pathlib import Path

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.database import async_session_factory as _shared_session_factory
from backend.main import app

from dotenv import dotenv_values

# Environment first (CI, RLS acceptance runs), then this checkout's .env.
# Never a hard-coded path from another machine: that silently fell back to the
# privileged DSN and made "row is invisible" checks pass on a superuser.
_ENV_FILE = Path(__file__).resolve().parents[3] / ".env"
_env = {**dotenv_values(_ENV_FILE), **os.environ}
_DSN = (
    _env.get("DATABASE_URL")
    or "postgresql+asyncpg://realtoros:realtoros@127.0.0.1:5432/realtoros"
)
DSN_ASYNC = _DSN if _DSN.startswith("postgresql+asyncpg://") else _DSN.replace("postgresql://", "postgresql+asyncpg://")


@pytest.fixture
def f2_session_factory() -> async_sessionmaker[AsyncSession]:
    """Shared session factory (production pool), disposed per test loop."""
    yield _shared_session_factory


@pytest_asyncio.fixture
async def f2_engine():
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import AsyncAdaptedQueuePool
    engine = create_async_engine(
        DSN_ASYNC,
        poolclass=AsyncAdaptedQueuePool,
        pool_size=3,
        max_overflow=5,
        pool_pre_ping=True,
        pool_recycle=1800,
    )
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture
async def f2_session(f2_engine) -> AsyncGenerator[AsyncSession, None]:
    async_session = async_sessionmaker(
        f2_engine, class_=AsyncSession, expire_on_commit=False
    )
    async with async_session() as session:
        yield session


_RLS_DSN = _env.get("REALTOROS_RLS_DSN") or ""


@pytest_asyncio.fixture
async def f2_rls_session() -> AsyncGenerator[AsyncSession, None]:
    """Direct-SQL session on a NOBYPASSRLS role, for isolation assertions.

    A privileged ``DATABASE_URL`` (superuser or BYPASSRLS) sees every row, so
    "the row is invisible to the other tenant" would fail against the data and
    prove nothing. This session fails fast instead of asserting on a role that
    can bypass row-level security.
    """
    if not _RLS_DSN:
        pytest.fail(
            "REALTOROS_RLS_DSN is required for direct-SQL isolation assertions "
            "(a NOBYPASSRLS role); refusing to assert on the app DSN"
        )
    dsn = _RLS_DSN if _RLS_DSN.startswith("postgresql+asyncpg://") else _RLS_DSN.replace(
        "postgresql://", "postgresql+asyncpg://"
    )
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import AsyncAdaptedQueuePool

    engine = create_async_engine(
        dsn,
        poolclass=AsyncAdaptedQueuePool,
        pool_size=2,
        max_overflow=0,
        pool_pre_ping=True,
    )
    try:
        async_session = async_sessionmaker(
            engine, class_=AsyncSession, expire_on_commit=False
        )
        async with async_session() as session:
            row = (
                await session.execute(
                    text(
                        "SELECT rolsuper OR rolbypassrls FROM pg_roles "
                        "WHERE rolname = current_user"
                    )
                )
            ).first()
            if row is None or row[0]:
                pytest.fail(
                    "REALTOROS_RLS_DSN points at a privileged role "
                    "(rolsuper or rolbypassrls); isolation assertions need NOBYPASSRLS"
                )
            yield session
    finally:
        await engine.dispose()


def f2_make_jwt(tenant_id: uuid.UUID, user_id: uuid.UUID, actor_type: str = "USER", scopes=None) -> str:
    """Issue a JWT the deployed path accepts (Bearer -> verify via settings.SECRET_KEY)."""
    import time

    import jwt

    from backend.config import settings

    payload = {
        "tid": str(tenant_id),
        "sub": str(user_id),
        "actor_type": actor_type,
        "scopes": scopes or ["*"],
        "iat": int(time.time()),
        "exp": int(time.time()) + 3600,
    }
    return jwt.encode(payload, settings.SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


@pytest_asyncio.fixture
async def f2_client() -> AsyncGenerator[AsyncClient, None]:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


@pytest_asyncio.fixture
async def f2_admin_session(f2_engine):
    """Seeding session on the privileged DSN.

    P0B: tenant lifecycle (``public.tenants`` INSERT) is revoked from the
    runtime role, so fixtures that create a tenant must go through
    ``DATABASE_ADMIN_URL`` and fail loudly when it is missing — a silent skip
    would report isolation that was never exercised.
    """
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import AsyncAdaptedQueuePool

    from backend.config import settings

    admin_dsn = _env.get("DATABASE_ADMIN_URL") or settings.DATABASE_ADMIN_URL
    if not admin_dsn:
        pytest.fail("DATABASE_ADMIN_URL is required to seed tenants (P0B)")
    dsn = admin_dsn if admin_dsn.startswith("[hidden: stored credential]ql+asyncpg://") else admin_dsn.replace(
        "[hidden: stored credential]ql://", "[hidden: stored credential]ql+asyncpg://"
    )
    engine = create_async_engine(
        dsn,
        poolclass=AsyncAdaptedQueuePool,
        pool_size=2,
        max_overflow=1,
        pool_pre_ping=True,
    )
    try:
        factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
        async with factory() as session:
            yield session
    finally:
        await engine.dispose()


@pytest_asyncio.fixture
async def f2_tenant(f2_admin_session):
    """Seed one tenant + one organization + one user + one property.

    ``organization_id`` and ``tenant_id`` are different identifiers:
    ``public.organization_members.organization_id`` references
    ``app.organizations.organization_id``, so the membership must point at a
    real organization row, never at the tenant UUID.
    """
    f2_session = f2_admin_session
    tid = uuid.uuid4()
    oid = uuid.uuid4()
    uid = uuid.uuid4()
    pid = uuid.uuid4()
    async with f2_session.begin():
        await f2_session.execute(
            text("SELECT app.bind_session(:t, :u, 'USER', NULL)"),
            {"t": str(tid), "u": str(uid)},
        )
        await f2_session.execute(
            text(
                """
                INSERT INTO public.tenants (tenant_id, name, tenant_type, status)
                VALUES (:t, 'F2 Test Tenant Alpha', 'AGENCY', 'ACTIVE')
                ON CONFLICT (tenant_id) DO NOTHING;
                """
            ),
            {"t": str(tid)},
        )
        await f2_session.execute(
            text(
                """
                INSERT INTO public.users (user_id, email, first_name, last_name, is_active, is_verified)
                VALUES (:u, :e, 'Alpha', 'User', true, true)
                ON CONFLICT (user_id) DO NOTHING;
                """
            ),
            {"u": str(uid), "e": f"f2_alpha_{tid.hex[:8]}@example.com"},
        )
        await f2_session.execute(
            text(
                """
                INSERT INTO app.organizations (organization_id, tenant_id, name, legal_name,
                    inn, legal_form, legal_address)
                VALUES (:o, :t, 'F2 Alpha Org', 'F2 Alpha Org LLC', :inn, 'LLC', '{}'::jsonb)
                ON CONFLICT (organization_id) DO NOTHING;
                """
            ),
            {"o": str(oid), "t": str(tid), "inn": f"77{tid.int % 10**10:010d}"},
        )
        await f2_session.execute(
            text(
                """
                INSERT INTO public.organization_members (id, organization_id, user_id, role_code, status)
                VALUES (:mid, :o, :u, 'admin', 'active')
                ON CONFLICT DO NOTHING;
                """
            ),
            {"mid": str(uuid.uuid4()), "o": str(oid), "u": str(uid)},
        )
        await f2_session.execute(
            text(
                """
                INSERT INTO app.properties (property_id, tenant_id, cadastral_number, property_type,
                    status, address_raw, address_parsed, total_area)
                VALUES (:p, :t, :cad, 'APARTMENT', 'ACTIVE', 'F2 Address 1', '{}'::jsonb, 54.5)
                ON CONFLICT (property_id) DO NOTHING;
                """
            ),
            {"p": str(pid), "t": str(tid), "cad": f"77:01:{int(pid.hex,16) % 10**7:07d}:1"},
        )
    return {"tenant_id": tid, "organization_id": oid, "user_id": uid, "property_id": pid}


@pytest_asyncio.fixture
async def f2_headers(f2_tenant) -> dict:
    token = f2_make_jwt(f2_tenant["tenant_id"], f2_tenant["user_id"], "USER")
    return {"Authorization": f"Bearer {token}"}


@pytest_asyncio.fixture
async def f2_second_tenant(f2_admin_session):
    """A second tenant (Tenant B) with its own organization, for isolation tests."""
    f2_session = f2_admin_session
    tid = uuid.uuid4()
    oid = uuid.uuid4()
    uid = uuid.uuid4()
    async with f2_session.begin():
        await f2_session.execute(
            text("SELECT app.bind_session(:t, :u, 'USER', NULL)"),
            {"t": str(tid), "u": str(uid)},
        )
        await f2_session.execute(
            text(
                """
                INSERT INTO public.tenants (tenant_id, name, tenant_type, status)
                VALUES (:t, 'F2 Test Tenant Beta', 'AGENCY', 'ACTIVE')
                ON CONFLICT (tenant_id) DO NOTHING;
                """
            ),
            {"t": str(tid)},
        )
        await f2_session.execute(
            text(
                """
                INSERT INTO public.users (user_id, email, first_name, last_name, is_active, is_verified)
                VALUES (:u, :e, 'Beta', 'User', true, true)
                ON CONFLICT (user_id) DO NOTHING;
                """
            ),
            {"u": str(uid), "e": f"f2_beta_{tid.hex[:8]}@example.com"},
        )
        await f2_session.execute(
            text(
                """
                INSERT INTO app.organizations (organization_id, tenant_id, name, legal_name,
                    inn, legal_form, legal_address)
                VALUES (:o, :t, 'F2 Beta Org', 'F2 Beta Org LLC', :inn, 'LLC', '{}'::jsonb)
                ON CONFLICT (organization_id) DO NOTHING;
                """
            ),
            {"o": str(oid), "t": str(tid), "inn": f"78{tid.int % 10**10:010d}"},
        )
        await f2_session.execute(
            text(
                """
                INSERT INTO public.organization_members (id, organization_id, user_id, role_code, status)
                VALUES (:mid, :o, :u, 'admin', 'active')
                ON CONFLICT DO NOTHING;
                """
            ),
            {"mid": str(uuid.uuid4()), "o": str(oid), "u": str(uid)},
        )
    return {"tenant_id": tid, "organization_id": oid, "user_id": uid}


@pytest_asyncio.fixture
async def f2_b_headers(f2_second_tenant) -> dict:
    token = f2_make_jwt(f2_second_tenant["tenant_id"], f2_second_tenant["user_id"], "USER")
    return {"Authorization": f"Bearer {token}"}


async def f2_bind(session: AsyncSession, tenant_id) -> None:
    """Bind the tenant GUC on the direct-SQL session before reading tenant tables.

    The session runs as a NOBYPASSRLS role in the acceptance run, so an unbound
    read sees zero rows — which proves nothing about the data.
    """
    await session.execute(
        text("SELECT app.bind_session(:t, NULL, 'SERVICE', 'integration-test')"),
        {"t": str(tenant_id)},
    )


async def f2_row_exists(session: AsyncSession, schema: str, table: str, pk_col: str, pk_val, tenant_id=None) -> bool:
    if tenant_id is not None:
        await session.execute(
            text("SELECT app.bind_session(:t, NULL, 'SERVICE', 'integration-test')"),
            {"t": str(tenant_id)},
        )
    res = await session.execute(
        text(f"SELECT 1 FROM {schema}.{table} WHERE {pk_col} = :v LIMIT 1"),
        {"v": str(pk_val)},
    )
    return res.first() is not None


async def f2_clear_outbox(session: AsyncSession, tenant_id=None):
    """Clear outbox events for current tenant scope (avoid cross-tenant destruction)."""
    if tenant_id is not None:
        await session.execute(
            text("SELECT app.bind_session(:t, NULL, 'SERVICE', 'integration-test')"),
            {"t": str(tenant_id)},
        )
    await session.execute(text("DELETE FROM outbox.outbox_events"))
    await session.commit()
