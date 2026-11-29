"""Shared fixtures for API integration tests.

The app's own session factory uses ``DATABASE_URL`` and may be a privileged
role — fine for exercising the API, useless for proving RLS. Direct-SQL
isolation assertions must use ``rls_session_factory``: a NOBYPASSRLS login
taken from ``REALTOROS_RLS_DSN``, which fails fast when unset or privileged.
The same rule lives in ``tests/integration/database/conftest.py``.
"""
import os
from typing import AsyncGenerator

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

RLS_ENV_VAR = "REALTOROS_RLS_DSN"


def _as_asyncpg(dsn: str) -> str:
    if dsn.startswith("postgresql://"):
        return "postgresql+asyncpg://" + dsn[len("postgresql://") :]
    return dsn


@pytest_asyncio.fixture
async def rls_session_factory() -> AsyncGenerator[async_sessionmaker[AsyncSession], None]:
    dsn = os.environ.get(RLS_ENV_VAR)
    if not dsn:
        pytest.fail(
            f"{RLS_ENV_VAR} is not set. Tenant isolation must be checked as a "
            "NOBYPASSRLS role; a superuser run is not evidence.",
            pytrace=False,
        )
    engine = create_async_engine(_as_asyncpg(dsn), poolclass=NullPool)
    async with engine.connect() as conn:
        row = (
            await conn.execute(
                text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user")
            )
        ).one()
    if row.rolsuper or row.rolbypassrls:
        await engine.dispose()
        pytest.fail(
            f"{RLS_ENV_VAR} points at a privileged role (rolsuper={row.rolsuper}, "
            f"rolbypassrls={row.rolbypassrls}); a superuser/BYPASSRLS run cannot prove isolation",
            pytrace=False,
        )
    yield async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    await engine.dispose()
