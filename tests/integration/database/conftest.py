"""Pytest configuration and fixtures for PostgreSQL integration testing."""
import asyncio
from typing import AsyncGenerator
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from dotenv import dotenv_values
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool
from sqlalchemy import text

env = dotenv_values("/home/xiag/real-estate-os/.env")
DATABASE_URL: str = env.get(
    "DATABASE_URL", "postgresql+asyncpg://realtoros:realtoros@127.0.0.1:5432/realtoros"
) or "postgresql+asyncpg://realtoros:realtoros@127.0.0.1:5432/realtoros"


@pytest.fixture
def db_url() -> str:
    return DATABASE_URL


@pytest_asyncio.fixture
async def pg_engine() -> AsyncGenerator[AsyncEngine, None]:
    engine = create_async_engine(DATABASE_URL, poolclass=NullPool)
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture
async def session_factory(pg_engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(pg_engine, class_=AsyncSession, expire_on_commit=False)


@pytest_asyncio.fixture
async def seeded_tenants_and_users(session_factory: async_sessionmaker[AsyncSession]):
    tenant_a = uuid4()
    tenant_b = uuid4()
    user_a = uuid4()
    user_b = uuid4()

    async with session_factory() as session:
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
