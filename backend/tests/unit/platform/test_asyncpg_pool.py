"""P45-IR-08 — request paths borrow from one bounded pool, never connect ad hoc."""

from __future__ import annotations

import asyncio

import pytest

from backend.platform.database import asyncpg_pool


@pytest.fixture(autouse=True)
def _reset_pool():
    yield
    asyncpg_pool._pool = None
    asyncpg_pool._pool_loop = None
    asyncpg_pool._leased.clear()


@pytest.mark.asyncio
async def test_pool_is_bounded_and_has_timeouts(monkeypatch):
    captured: dict = {}

    class _Pool:
        async def acquire(self):
            return object()

        async def close(self):
            captured["closed"] = True

    async def fake_create_pool(**kwargs):
        captured.update(kwargs)
        return _Pool()

    monkeypatch.setattr(asyncpg_pool.asyncpg, "create_pool", fake_create_pool)
    pool = await asyncpg_pool.get_asyncpg_pool()

    assert captured["max_size"] == asyncpg_pool.POOL_MAX_SIZE
    assert captured["min_size"] == asyncpg_pool.POOL_MIN_SIZE
    assert captured["timeout"] == asyncpg_pool.POOL_ACQUIRE_TIMEOUT
    assert captured["command_timeout"] == asyncpg_pool.POOL_COMMAND_TIMEOUT
    assert await asyncpg_pool.get_asyncpg_pool() is pool


@pytest.mark.asyncio
async def test_acquire_and_release_use_the_shared_pool(monkeypatch):
    released: list = []

    class _Conn:
        pass

    class _Pool:
        def __init__(self):
            self.conn = _Conn()

        async def acquire(self):
            return self.conn

        async def release(self, conn):
            released.append(conn)

    pool = _Pool()

    async def fake_get_pool():
        return pool

    monkeypatch.setattr(asyncpg_pool, "get_asyncpg_pool", fake_get_pool)
    conn = await asyncpg_pool.acquire_connection()
    assert conn is pool.conn
    await asyncpg_pool.release_connection(conn)
    assert released == [pool.conn]
    # Releasing twice is a no-op, not a double release.
    await asyncpg_pool.release_connection(conn)
    assert released == [pool.conn]


@pytest.mark.asyncio
async def test_close_drops_the_pool_and_is_idempotent(monkeypatch):
    closed: list = []

    class _Pool:
        async def close(self):
            closed.append(True)

    async def fake_create_pool(**kwargs):
        return _Pool()

    monkeypatch.setattr(asyncpg_pool.asyncpg, "create_pool", fake_create_pool)
    await asyncpg_pool.get_asyncpg_pool()
    await asyncpg_pool.close_asyncpg_pool()
    await asyncpg_pool.close_asyncpg_pool()
    assert len(closed) == 1
    assert asyncpg_pool._pool is None


@pytest.mark.asyncio
async def test_request_modules_use_the_pool_not_ad_hoc_connect():
    """clients / auth / dashboard borrow through this module."""
    import inspect

    from backend.api import clients
    from backend.api.routes import auth, dashboard

    for module in (clients, auth, dashboard):
        source = inspect.getsource(module)
        assert "asyncpg.connect(" not in source, module.__name__
        assert "asyncpg_pool" in source or "acquire_connection" in source, module.__name__
