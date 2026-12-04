"""Pytest configuration and fixtures for PostgreSQL integration testing.

Two DSNs, no implicit fallback:

* ``DATABASE_URL`` for ordinary integration tests (may be a privileged role).
* ``REALTOROS_RLS_DSN`` for every test marked ``rls`` — a login role with
  NOSUPERUSER NOBYPASSRLS. A superuser reads every tenant's rows regardless of
  policy, so such a run cannot prove isolation and is refused.
"""
import os
from typing import AsyncGenerator
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

ADMIN_ENV_VAR = "DATABASE_URL"
RLS_ENV_VAR = "REALTOROS_RLS_DSN"


def _as_asyncpg(dsn: str) -> str:
    """Accept both plain and driver-qualified PostgreSQL DSNs."""
    if dsn.startswith("postgresql://"):
        return "postgresql+asyncpg://" + dsn[len("postgresql://") :]
    if dsn.startswith("postgres+asyncpg://"):
        return "postgresql+asyncpg://" + dsn[len("postgres+asyncpg://") :]
    return dsn


def _dsn_for(request: pytest.FixtureRequest) -> str:
    env_var = RLS_ENV_VAR if request.node.get_closest_marker("rls") else ADMIN_ENV_VAR
    value = os.environ.get(env_var)
    if not value:
        pytest.fail(
            f"{env_var} is not set. "
            + (
                "Tenant isolation must be checked as a NOBYPASSRLS role; "
                "a superuser run is not evidence."
                if env_var == RLS_ENV_VAR
                else "Integration tests need an explicit PostgreSQL DSN."
            ),
            pytrace=False,
        )
    return _as_asyncpg(value)


async def _assert_unprivileged(engine: AsyncEngine) -> None:
    async with engine.connect() as conn:
        row = (
            await conn.execute(
                text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user")
            )
        ).one()
    if row.rolsuper or row.rolbypassrls:
        pytest.fail(
            f"{RLS_ENV_VAR} points at a privileged role (rolsuper={row.rolsuper}, "
            f"rolbypassrls={row.rolbypassrls}); a superuser/BYPASSRLS run cannot prove isolation",
            pytrace=False,
        )


@pytest.fixture
def db_url(request: pytest.FixtureRequest) -> str:
    return _dsn_for(request)


@pytest_asyncio.fixture
async def pg_engine(request: pytest.FixtureRequest) -> AsyncGenerator[AsyncEngine, None]:
    engine = create_async_engine(_dsn_for(request), poolclass=NullPool)
    if request.node.get_closest_marker("rls"):
        await _assert_unprivileged(engine)
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture
async def session_factory(pg_engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(pg_engine, class_=AsyncSession, expire_on_commit=False)


@pytest_asyncio.fixture
async def privileged_session_factory(
    request: pytest.FixtureRequest,
) -> AsyncGenerator[async_sessionmaker[AsyncSession], None]:
    """Sessions that bypass RLS, for tables whose only defence is a trigger.

    ``audit.audit_records`` refuses UPDATE in its trigger, but the runtime role
    holds no UPDATE/DELETE privilege at all, so the attempt is rejected with 42501
    long before any trigger runs. The trigger path can therefore only be observed
    from a privileged session. Skips — never fails — when ``DATABASE_URL`` itself
    is unprivileged.
    """
    dsn = os.environ.get(ADMIN_ENV_VAR)
    if not dsn:
        pytest.skip(f"{ADMIN_ENV_VAR} is not set; no privileged session is available")
    engine = create_async_engine(_as_asyncpg(dsn), poolclass=NullPool)
    try:
        async with engine.connect() as conn:
            row = (
                await conn.execute(
                    text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user")
                )
            ).one()
        if not (row.rolsuper or row.rolbypassrls):
            pytest.skip(
                f"{ADMIN_ENV_VAR} is not a privileged role; the 42501 trigger path is "
                "unreachable under RLS and is covered by the RLS scenario instead"
            )
        yield async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    finally:
        await engine.dispose()


@pytest_asyncio.fixture
async def provisioning_session_factory(
    request: pytest.FixtureRequest,
) -> AsyncGenerator[async_sessionmaker[AsyncSession], None]:
    """Sessions that may create tenants, for test setup only.

    ``public.tenants`` is RLS-protected and lifecycle changes are admin-only, so
    seeding a tenant from the runtime DSN of an ``rls`` test is no longer a
    supported path. Provisioning therefore always uses ``DATABASE_URL`` and
    fails — never skips — when that role is not privileged, because a run that
    silently lost its setup path would report isolation it never checked.
    """
    dsn = os.environ.get(ADMIN_ENV_VAR)
    if not dsn:
        pytest.fail(
            f"{ADMIN_ENV_VAR} is not set; tenant provisioning needs a privileged session",
            pytrace=False,
        )
    engine = create_async_engine(_as_asyncpg(dsn), poolclass=NullPool)
    try:
        async with engine.connect() as conn:
            row = (
                await conn.execute(
                    text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user")
                )
            ).one()
        if not (row.rolsuper or row.rolbypassrls):
            pytest.fail(
                f"{ADMIN_ENV_VAR} points at an unprivileged role (rolsuper={row.rolsuper}, "
                f"rolbypassrls={row.rolbypassrls}); tenant provisioning requires admin rights",
                pytrace=False,
            )
        yield async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    finally:
        await engine.dispose()


@pytest_asyncio.fixture
async def seeded_tenants_and_users(
    provisioning_session_factory: async_sessionmaker[AsyncSession],
):
    tenant_a = uuid4()
    tenant_b = uuid4()
    user_a = uuid4()
    user_b = uuid4()

    async with provisioning_session_factory() as session:
        await session.execute(
            text(
                """
                INSERT INTO public.tenants (tenant_id, name, tenant_type, status)
                VALUES (:t1, 'Test Tenant Alpha', 'AGENCY', 'ACTIVE'),
                       (:t2, 'Test Tenant Beta', 'AGENCY', 'ACTIVE')
                ON CONFLICT (tenant_id) DO NOTHING;
                """
            ),
            {"t1": str(tenant_a), "t2": str(tenant_b)},
        )
        await session.execute(
            text(
                """
                INSERT INTO public.users (user_id, email, first_name, last_name, is_active, is_verified)
                VALUES (:u1, :e1, 'Alpha', 'User', true, true),
                       (:u2, :e2, 'Beta', 'User', true, true)
                ON CONFLICT (user_id) DO NOTHING;
                """
            ),
            {
                "u1": str(user_a),
                "e1": f"alpha_{tenant_a.hex[:6]}@example.com",
                "u2": str(user_b),
                "e2": f"beta_{tenant_b.hex[:6]}@example.com",
            },
        )
        await session.commit()

    return {
        "tenant_a": tenant_a,
        "tenant_b": tenant_b,
        "user_a": user_a,
        "user_b": user_b,
    }
