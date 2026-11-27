"""Async connection pool for accounting module.

Provides a shared connection pool with automatic health checks.
The pool is a singleton — created once, reused globally.
"""

from __future__ import annotations

import asyncio

import asyncpg

from backend.accounting.db import get_dsn
from backend.accounting.orchestrator.dsn_guard import validate_or_fail

_pool: asyncpg.Pool | None = None
_pool_loop: asyncio.AbstractEventLoop | None = None
_override_dsn: str | None = None


def set_pool_dsn(dsn: str | None) -> None:
    """Override the DSN used by get_pool(). For testing only."""
    global _override_dsn
    _override_dsn = dsn


async def get_pool() -> asyncpg.Pool:
    """Create or return the shared connection pool (singleton).

    Connections are bound to the event loop that created them. A second loop
    in the same process (a new app lifespan, tests) must not reuse them, so
    the pool is rebuilt whenever the running loop changes.
    """
    global _pool, _pool_loop
    loop = asyncio.get_running_loop()
    if _pool is not None and _pool_loop is not loop:
        stale, _pool = _pool, None
        try:
            await stale.close()
        except Exception:
            # Old loop is gone; its connections will be reaped by the server.
            pass
    if _pool is None or _pool._closed:
        dsn = _override_dsn or get_dsn()
        # Validate DSN target before creating pool
        validate_or_fail(dsn, "API pool")
        _pool = await asyncpg.create_pool(
            dsn,
            min_size=2,
            max_size=10,
            command_timeout=30,
        )
        _pool_loop = loop
    return _pool


async def get_connection() -> asyncpg.Connection:
    """Get a single connection from the pool."""
    pool = await get_pool()
    return await pool.acquire()


async def release_pool() -> None:
    """Close the pool gracefully."""
    global _pool, _pool_loop
    if _pool and not _pool._closed:
        await _pool.close()
    _pool = None
    _pool_loop = None
