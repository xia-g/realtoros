"""Dedicated connection pool for orchestrator workers.

Provides an isolated asyncpg connection pool with sizing and timeouts
specifically tuned for orchestrator worker lifecycle and batch operations.
"""

from __future__ import annotations

import asyncio
import asyncpg

from backend.accounting.db import get_dsn

_worker_pool: asyncpg.Pool | None = None
_lock = asyncio.Lock()


async def get_worker_pool() -> asyncpg.Pool:
    """Create or return the dedicated orchestrator worker connection pool (singleton).

    Pool configuration:
    - min_size: 2
    - max_size: 5
    - command_timeout: 60.0s
    - timeout (connection acquisition): 5.0s
    """
    global _worker_pool
    if _worker_pool is None or _worker_pool._closed:
        async with _lock:
            if _worker_pool is None or _worker_pool._closed:
                _worker_pool = await asyncpg.create_pool(
                    get_dsn(),
                    min_size=2,
                    max_size=5,
                    command_timeout=60.0,
                    timeout=5.0,
                )
    return _worker_pool


async def get_worker_connection() -> asyncpg.Connection:
    """Acquire a single connection from the dedicated worker pool."""
    pool = await get_worker_pool()
    return await pool.acquire()


async def release_worker_pool() -> None:
    """Gracefully close the dedicated worker connection pool (idempotent)."""
    global _worker_pool
    async with _lock:
        if _worker_pool is not None:
            if not _worker_pool._closed:
                await _worker_pool.close()
            _worker_pool = None
