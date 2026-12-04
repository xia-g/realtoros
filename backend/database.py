"""Database engine, session factory, and DeclarativeBase."""

from __future__ import annotations

import logging
from typing import Optional
from uuid import UUID

import jwt
from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.pool import AsyncAdaptedQueuePool

from backend.config import settings
from backend.platform.database.tenant_binding import ActorContext, bind_sqlalchemy_session

logger = logging.getLogger(__name__)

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

# auto_error=False: endpoints that require auth enforce it themselves; an
# unauthenticated request simply gets no tenant context and therefore no rows
# from RLS-protected tables (fail closed).
_bearer = HTTPBearer(auto_error=False)


class Base(DeclarativeBase):
    """Base class for all SQLAlchemy models."""

    pass


async def assert_runtime_identity() -> None:
    """Refuse to serve traffic from a superuser or BYPASSRLS connection.

    FORCE ROW LEVEL SECURITY does not constrain superusers or roles with
    BYPASSRLS, so such a connection would silently return every tenant's rows.
    Checked on the live application connection at startup.
    """
    async with engine.connect() as conn:
        row = (
            await conn.execute(
                text(
                    """
                    SELECT current_user, session_user, r.rolsuper, r.rolbypassrls
                    FROM pg_roles r
                    WHERE r.rolname = current_user
                    """
                )
            )
        ).one()
    current_user, session_user, rolsuper, rolbypassrls = row
    logger.info(
        "runtime_identity current_user=%s session_user=%s rolsuper=%s rolbypassrls=%s",
        current_user,
        session_user,
        rolsuper,
        rolbypassrls,
    )
    if (rolsuper or rolbypassrls) and not settings.ALLOW_SUPERUSER_RUNTIME:
        raise RuntimeError(
            f"Refusing to start: runtime database user {current_user!r} is "
            f"rolsuper={rolsuper} rolbypassrls={rolbypassrls}. "
            "Point DATABASE_URL at the NOSUPERUSER NOBYPASSRLS application role."
        )


def _tenant_from_credentials(
    credentials: Optional[HTTPAuthorizationCredentials],
) -> Optional[ActorContext]:
    """Return the actor bound in the token, or None when there is no valid one."""
    if credentials is None or not credentials.credentials:
        return None
    try:
        claims = jwt.decode(
            credentials.credentials,
            settings.SECRET_KEY,
            algorithms=[settings.JWT_ALGORITHM],
        )
        tenant_id = UUID(str(claims["tid"]))
        user_id = UUID(str(claims["sub"]))
    except Exception:
        return None
    return ActorContext(tenant_id=tenant_id, user_id=user_id, actor_type="USER")


async def get_session(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(_bearer),
) -> AsyncSession:
    """FastAPI dependency — yields an async database session.

    When the request carries a valid access token, the tenant and user from it
    are bound transaction-locally before the route runs. ``app.bind_session``
    writes GUCs with ``is_local=true``, so the context disappears at commit and
    a pooled connection cannot leak one tenant's context into the next request.
    """
    actor = _tenant_from_credentials(credentials)
    async with async_session_factory() as session:
        try:
            if actor is not None:
                await bind_sqlalchemy_session(session, actor)
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()
