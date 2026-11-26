"""Top-level pytest configuration."""
pytest_plugins = ("pytest_asyncio",)

import pytest_asyncio

from backend.database import engine


@pytest_asyncio.fixture(autouse=True)
async def _dispose_engine_pool_between_loops():
    """Return the shared engine's pool to an empty state after every test.

    ``pytest-asyncio`` rotates the event loop per test while ``backend.database``
    holds one process-wide engine whose asyncpg connections are bound to the
    loop that opened them. Disposing between loops prevents a connection from
    being reused (or closed) on a loop it does not belong to.

    Test-only: the server process runs a single long-lived loop and never
    disposes the engine.
    """
    yield
    await engine.dispose()
