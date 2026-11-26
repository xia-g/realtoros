"""Database engine, session factory, and DeclarativeBase."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.pool import AsyncAdaptedQueuePool

from backend.config import settings

# Connection pooling is retained (NullPool disabled pooling entirely, which put
# a full TCP + SCRAM handshake on every API request).
#
# asyncpg connections are bound to the event loop that created them. A pooled
# connection therefore must never be handed to a *different* still-open loop.
# Rather than carrying bespoke discard logic that fights the pool's teardown
# path, tests that need per-test loops reset the pool between loops; and
# `pool_pre_ping` drops connections that died server-side. In the server
# process -- a single long-lived loop -- neither path is ever exercised.
engine = create_async_engine(
    settings.DATABASE_URL,
    echo=False,
    poolclass=AsyncAdaptedQueuePool,
    pool_size=settings.DB_POOL_SIZE,
    max_overflow=settings.DB_MAX_OVERFLOW,
    pool_pre_ping=True,
    pool_recycle=1800,
)

async_session_factory = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


class Base(DeclarativeBase):
    """Base class for all SQLAlchemy models."""

    pass


async def get_session() -> AsyncSession:
    """FastAPI dependency — yields an async database session."""
    async with async_session_factory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()
