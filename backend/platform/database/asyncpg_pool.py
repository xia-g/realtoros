"""One bounded asyncpg pool for request paths (P45-IR-08).

Request handlers used to open a fresh ``asyncpg.connect`` per call: no cap on
concurrent connections, no server-side timeout, and a connection teardown on
every request. This module owns the single pool those handlers share.

The pool is created lazily on first use and reused; ``close_asyncpg_pool`` runs
from the application shutdown so no connection outlives the process. A pool is
bound to the event loop it was created on, so a different running loop (tests,
a restarted worker) gets a fresh pool instead of a stale one.
"""

from __future__ import annotations

import asyncio

import asyncpg

from backend.config import settings

#: ``command_timeout`` caps any single statement; ``timeout`` caps acquisition.
POOL_MIN_SIZE = 1
POOL_MAX_SIZE = 10
POOL_ACQUIRE_TIMEOUT = 10.0
POOL_COMMAND_TIMEOUT = 30.0

_pool: asyncpg.Pool | None = None
_pool_loop: asyncio.AbstractEventLoop | None = None
_lock: asyncio.Lock | None = None


def _get_lock() -> asyncio.Lock:
    global _lock
    if _lock is None:
        _lock = asyncio.Lock()
    return _lock


async def get_asyncpg_pool() -> asyncpg.Pool:
    """Return the shared pool, creating it once per event loop."""
    global _pool, _pool_loop
    loop = asyncio.get_running_loop()
    if _pool is not None and _pool_loop is loop:
        return _pool
    async with _get_lock():
        if _pool is not None and _pool_loop is not loop:
            # Belongs to a loop that is gone: drop it without awaiting close on
            # the foreign loop, its connections are already unusable.
            _pool = None
        if _pool is None:
            _pool = await asyncpg.create_pool(
                dsn=settings.DATABASE_SYNC_URL,
                min_size=POOL_MIN_SIZE,
                max_size=POOL_MAX_SIZE,
                timeout=POOL_ACQUIRE_TIMEOUT,
                command_timeout=POOL_COMMAND_TIMEOUT,
            )
            _pool_loop = loop
    return _pool


async def close_asyncpg_pool() -> None:
    """Close the shared pool (application shutdown, tests)."""
    global _pool, _pool_loop
    pool, _pool, _pool_loop = _pool, None, None
    _leased.clear()
    if pool is not None:
        await pool.close()


#: Which pool leased a connection, so release returns it to the same pool.
_leased: dict[int, asyncpg.Pool] = {}


async def acquire_connection() -> asyncpg.Connection:
    """Borrow one connection from the shared bounded pool."""
    pool = await get_asyncpg_pool()
    conn = await pool.acquire()
    _leased[id(conn)] = pool
    return conn


async def release_connection(conn: asyncpg.Connection) -> None:
    """Return a borrowed connection (reset on release) to its pool."""
    pool = _leased.pop(id(conn), None)
    if pool is not None:
        await pool.release(conn)
