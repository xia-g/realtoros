"""Dedicated connection pool for orchestrator workers.

Provides an isolated asyncpg connection pool with sizing and timeouts
specifically tuned for orchestrator worker lifecycle and batch operations.
"""

from __future__ import annotations

import asyncio
import asyncpg

from backend.accounting.db import get_dsn
from backend.accounting.orchestrator.dsn_guard import validate_or_fail

_worker_pool: asyncpg.Pool | None = None
_lock: asyncio.Lock | None = None
_override_dsn: str | None = None


def _get_lock() -> asyncio.Lock:
    """Lazily initialize lock bound to the currently running event loop (P2-01)."""
    global _lock
    if _lock is None:
        _lock = asyncio.Lock()
    return _lock


def set_worker_pool_dsn(dsn: str | None) -> None:
    """Override the DSN used by get_worker_pool(). For testing only."""
    global _override_dsn
    _override_dsn = dsn


async def get_worker_pool() -> asyncpg.Pool:
    """Create or return the dedicated orchestrator worker connection pool (singleton).

    Pool configuration:
    - min_size: 2 (configurable via ACCOUNTING_WORKERS_DB_POOL_MIN_SIZE)
    - max_size: 10 (configurable via ACCOUNTING_WORKERS_DB_POOL_MAX_SIZE)
    - command_timeout: 60.0s
    - timeout (connection acquisition): 5.0s
    """
    global _worker_pool
    if _worker_pool is None or _worker_pool._closed:
        async with _get_lock():
            if _worker_pool is None or _worker_pool._closed:
                from backend.config import settings
                min_size = getattr(settings, "ACCOUNTING_WORKERS_DB_POOL_MIN_SIZE", 2)
                max_size = getattr(settings, "ACCOUNTING_WORKERS_DB_POOL_MAX_SIZE", 10)
                dsn = _override_dsn or get_dsn()
                # Validate DSN target before creating pool
                validate_or_fail(dsn, "worker pool")
                _worker_pool = await asyncpg.create_pool(
                    dsn,
                    min_size=min_size,
                    max_size=max_size,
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
    global _worker_pool, _lock
    async with _get_lock():
        if _worker_pool is not None:
            if not _worker_pool._closed:
                await _worker_pool.close()
            _worker_pool = None
        _lock = None
