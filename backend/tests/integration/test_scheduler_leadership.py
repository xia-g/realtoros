"""Scheduler leader election (S5a) — REAL PostgreSQL integration tests.

These tests prove the PostgreSQL semantics that no mock can: session-level
advisory locks on a dedicated long-lived connection, cross-session mutual
exclusion, commit survival, connection-death release, backend termination →
immediate leadership loss → re-election on a fresh connection, and bounded
reconnect backoff (no storm).

Runtime: a throwaway PostgreSQL cluster (``/tmp/b5pg``, port 55433, trust
auth) or any reachable PG — override with ``B5_TEST_PG_DSN``. The whole module
skips cleanly when the cluster is unreachable, so CI without PG stays green.

"Second process" semantics: PostgreSQL advisory locks are per-session — two
``PostgresSessionAdvisoryLock`` instances (each with its own dedicated
connection) ARE two processes from the database's point of view. Worker ids
are only attribution.

Each test uses a unique lock key (namespace per test) so a leftover lock from
a failed run can never leak into another test.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import Awaitable, Callable
from typing import TypeVar

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from backend.infrastructure.automation.postgres_lock import PostgresSessionAdvisoryLock
from backend.services.automation.leadership import (
    ElectionSettings,
    LeaderElection,
    LeadershipState,
    WorkerId,
    advisory_lock_key,
)

TEST_PG_DSN = os.environ.get(
    "B5_TEST_PG_DSN", "postgresql+asyncpg://postgres@127.0.0.1:55433/postgres"
)

T = TypeVar("T")


def lock_key(test_name: str) -> int:
    """Per-test lock key — unique namespace per test (no cross-test leakage)."""
    return advisory_lock_key("postgres", namespace=f"realtoros:automation:scheduler:v1:test:{test_name}")


async def _wait_until(predicate: Callable[[], bool], *, timeout: float = 10.0) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        if predicate():
            return
        await asyncio.sleep(0.05)
    raise AssertionError(f"condition not met within {timeout}s")


async def _terminate_backend(dsn: str, pid: int) -> None:
    """Kill a backend from a probe connection (simulates process/connection death)."""
    eng = create_async_engine(dsn, poolclass=NullPool)
    try:
        async with eng.connect() as conn:
            await conn.execute(text("SELECT pg_terminate_backend(:pid)"), {"pid": pid})
            await conn.commit()
    finally:
        await eng.dispose()


@pytest_asyncio.fixture(scope="session")
async def pg_dsn() -> str:
    """Real-PG DSN — skips the whole module when the cluster is unreachable."""
    eng = create_async_engine(TEST_PG_DSN, poolclass=NullPool)
    try:
        async with eng.connect() as conn:
            await conn.execute(text("SELECT 1"))
    except Exception as exc:  # pragma: no cover - environment-dependent
        await eng.dispose()
        pytest.skip(f"PostgreSQL test cluster unavailable ({exc}); set B5_TEST_PG_DSN")
    await eng.dispose()
    return TEST_PG_DSN


# ---------------------------------------------------------------------------
# Session-level advisory lock semantics (adapter level)
# ---------------------------------------------------------------------------


class TestSessionAdvisoryLockSemantics:
    async def test_first_process_acquires_lock(self, pg_dsn: str) -> None:
        key = lock_key("first_acquire")
        lock = PostgresSessionAdvisoryLock(pg_dsn, key)
        try:
            assert await lock.try_acquire() is True
        finally:
            await lock.dispose()

    async def test_second_process_cannot_acquire_same_lock(self, pg_dsn: str) -> None:
        key = lock_key("second_blocked")
        a = PostgresSessionAdvisoryLock(pg_dsn, key)
        b = PostgresSessionAdvisoryLock(pg_dsn, key)
        try:
            assert await a.try_acquire() is True
            assert await b.try_acquire() is False  # exclusive across sessions
        finally:
            await a.dispose()
            await b.dispose()

    async def test_second_acquires_after_first_releases(self, pg_dsn: str) -> None:
        key = lock_key("release_then_acquire")
        a = PostgresSessionAdvisoryLock(pg_dsn, key)
        b = PostgresSessionAdvisoryLock(pg_dsn, key)
        try:
            assert await a.try_acquire() is True
            assert await b.try_acquire() is False
            await a.release()  # explicit unlock (graceful shutdown path)
            assert await b.try_acquire() is True
        finally:
            await a.dispose()
            await b.dispose()

    async def test_lock_released_when_dedicated_connection_closes(self, pg_dsn: str) -> None:
        """Process/connection death: PG frees session locks on disconnect."""
        key = lock_key("conn_death")
        a = PostgresSessionAdvisoryLock(pg_dsn, key)
        b = PostgresSessionAdvisoryLock(pg_dsn, key)
        try:
            assert await a.try_acquire() is True
            assert await b.try_acquire() is False
            await a.close()  # dedicated connection dies — no explicit unlock
            assert await b.try_acquire() is True
        finally:
            await a.dispose()
            await b.dispose()

    async def test_transaction_commit_does_not_release_session_lock(self, pg_dsn: str) -> None:
        """Session-level (NOT transaction-level): the lock survives COMMIT and
        even ROLLBACK — it is released only by unlock or connection death."""
        key = lock_key("tx_commit")
        eng = create_async_engine(pg_dsn, poolclass=NullPool)
        try:
            async with eng.connect() as holder:
                result = await holder.execute(
                    text("SELECT pg_try_advisory_lock(:k)"), {"k": key}
                )
                assert result.scalar() is True
                await holder.commit()  # commit does NOT release a session lock
                await holder.rollback()  # … nor does rollback
                async with eng.connect() as other:
                    result2 = await other.execute(
                        text("SELECT pg_try_advisory_lock(:k)"), {"k": key}
                    )
                    assert result2.scalar() is False  # still held by holder
                    await other.rollback()
                # explicit unlock is the ONLY release
                await holder.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": key})
                await holder.commit()
                async with eng.connect() as third:
                    result3 = await third.execute(
                        text("SELECT pg_try_advisory_lock(:k)"), {"k": key}
                    )
                    assert result3.scalar() is True
                    await third.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": key})
                    await third.commit()
        finally:
            await eng.dispose()

    async def test_application_pool_connection_never_holds_lock(self, pg_dsn: str) -> None:
        """The application request pool (QueuePool) must not accidentally hold
        the leader lock, and closing pooled sessions must not release it."""
        key = lock_key("app_pool")
        leader = PostgresSessionAdvisoryLock(pg_dsn, key)
        app_pool = create_async_engine(pg_dsn, pool_size=2, max_overflow=0)
        try:
            assert await leader.try_acquire() is True
            # ordinary application business on the pooled engine …
            async with app_pool.connect() as app_conn:
                await app_conn.execute(text("SELECT 1"))
                await app_conn.commit()
            # … its pooled connection closed — leader lock untouched
            async with app_pool.connect() as app_conn2:
                result = await app_conn2.execute(
                    text("SELECT pg_try_advisory_lock(:k)"), {"k": key}
                )
                assert result.scalar() is False  # leader still holds
                await app_conn2.rollback()
            # leader releases → a pooled session CAN acquire
            await leader.release()
            async with app_pool.connect() as app_conn3:
                result = await app_conn3.execute(
                    text("SELECT pg_try_advisory_lock(:k)"), {"k": key}
                )
                assert result.scalar() is True
                await app_conn3.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": key})
                await app_conn3.commit()
        finally:
            await leader.dispose()
            await app_pool.dispose()

    async def test_different_lock_key_does_not_conflict(self, pg_dsn: str) -> None:
        a = PostgresSessionAdvisoryLock(pg_dsn, lock_key("key_a"))
        b = PostgresSessionAdvisoryLock(pg_dsn, lock_key("key_b"))
        try:
            assert await a.try_acquire() is True
            assert await b.try_acquire() is True  # independent key → both leaders
        finally:
            await a.dispose()
            await b.dispose()

    async def test_graceful_shutdown_release(self, pg_dsn: str) -> None:
        key = lock_key("graceful")
        a = PostgresSessionAdvisoryLock(pg_dsn, key)
        b = PostgresSessionAdvisoryLock(pg_dsn, key)
        try:
            assert await a.try_acquire() is True
            assert await b.try_acquire() is False
            await a.release()
            assert await b.try_acquire() is True
        finally:
            await a.dispose()
            await b.dispose()


# ---------------------------------------------------------------------------
# LeaderElection state machine on real PostgreSQL
# ---------------------------------------------------------------------------


class TestLeaderElectionOnRealPg:
    async def test_state_machine_full_sequence_real_pg(self, pg_dsn: str) -> None:
        """starting → leader → (backend killed) → degraded (leadership false
        immediately) → acquiring → leader again → stopping → stopped."""
        key = lock_key("sm_real")
        lock = PostgresSessionAdvisoryLock(pg_dsn, key)
        election = LeaderElection(lock, lock_key=key)
        try:
            assert election.snapshot().state is LeadershipState.STARTING
            await election.tick()
            assert election.snapshot().state is LeadershipState.LEADER
            assert election.is_leader is True

            pid = await lock.backend_pid()
            assert pid is not None
            await _terminate_backend(pg_dsn, pid)
            await election.tick()  # next tick's health check → leadership lost immediately
            await _wait_until(
                lambda: election.snapshot().state is LeadershipState.DEGRADED
                and election.is_leader is False,
                timeout=10,
            )
            snap = election.snapshot()
            assert snap.leadership_loss_count == 1
            assert snap.db_connectivity is False

            await election.tick()  # DEGRADED → ACQUIRING → fresh conn → re-acquire
            assert election.snapshot().state is LeadershipState.LEADER
            assert election.is_leader is True
            assert election.snapshot().leadership_loss_count == 1

            await election.stop()
            assert election.snapshot().state is LeadershipState.STOPPED
            assert election.is_leader is False
        finally:
            await lock.dispose()

    async def test_worker_reelects_after_backend_termination(self, pg_dsn: str) -> None:
        """Worker loop: connection killed → leadership lost immediately →
        re-election on a fresh connection (loss counted, no stale leadership)."""
        key = lock_key("reelect")
        lock = PostgresSessionAdvisoryLock(pg_dsn, key)
        settings = ElectionSettings(
            retry_interval_seconds=0.1,
            health_check_interval_seconds=0.1,
            reconnect_backoff_base_seconds=0.1,
            reconnect_backoff_max_seconds=0.3,
        )
        election = LeaderElection(lock, lock_key=key, settings=settings)
        await election.start()
        try:
            await _wait_until(lambda: election.is_leader, timeout=10)
            pid = await lock.backend_pid()
            assert pid is not None
            await _terminate_backend(pg_dsn, pid)
            await _wait_until(
                lambda: election.snapshot().state is LeadershipState.DEGRADED
                and not election.is_leader,
                timeout=10,
            )
            assert election.snapshot().leadership_loss_count >= 1
            await _wait_until(lambda: election.is_leader, timeout=15)
            assert election.snapshot().leadership_loss_count >= 1
        finally:
            await election.stop()
            await lock.dispose()

    async def test_follower_blocks_while_leader_alive(self, pg_dsn: str) -> None:
        """Two elections, same key: first is leader, second stays follower
        (periodic bounded re-contend), and takes over only after release."""
        key = lock_key("follower")
        lock_a = PostgresSessionAdvisoryLock(pg_dsn, key)
        lock_b = PostgresSessionAdvisoryLock(pg_dsn, key)
        settings = ElectionSettings(
            retry_interval_seconds=0.1,
            health_check_interval_seconds=0.2,
            reconnect_backoff_base_seconds=0.1,
            reconnect_backoff_max_seconds=0.3,
        )
        a = LeaderElection(lock_a, lock_key=key, worker_id=worker_id_for_test("A"), settings=settings)
        b = LeaderElection(lock_b, lock_key=key, worker_id=worker_id_for_test("B"), settings=settings)
        await a.start()
        await b.start()
        try:
            await _wait_until(lambda: a.is_leader and not b.is_leader, timeout=10)
            assert b.snapshot().state is LeadershipState.FOLLOWER
            await a.stop()  # graceful release
            await _wait_until(lambda: b.is_leader, timeout=10)
            assert b.snapshot().state is LeadershipState.LEADER
        finally:
            await a.stop()
            await b.stop()
            await lock_a.dispose()
            await lock_b.dispose()

    async def test_reconnect_bounded_retry_no_storm(self) -> None:
        """DB unreachable → bounded exponential backoff, NOT a reconnect storm.

        A naive fixed-interval retry at 0.02 s would make ~30 connect attempts
        in 0.6 s; the backoff (base 0.05 → cap 0.2) allows at most a handful.
        """
        dead_dsn = "postgresql+asyncpg://postgres@127.0.0.1:59999/postgres"  # closed port
        lock = PostgresSessionAdvisoryLock(dead_dsn, 123456, connect_timeout_seconds=0.5)
        settings = ElectionSettings(
            retry_interval_seconds=0.02,
            health_check_interval_seconds=0.02,
            reconnect_backoff_base_seconds=0.05,
            reconnect_backoff_max_seconds=0.2,
            connect_timeout_seconds=0.5,
        )
        election = LeaderElection(lock, lock_key=123456, settings=settings)
        await election.start()
        await asyncio.sleep(0.6)
        await election.stop()
        try:
            assert lock.connect_attempts <= 10, (
                f"reconnect storm: {lock.connect_attempts} attempts in 0.6s"
            )
            assert election.is_leader is False
            assert election.snapshot().state is LeadershipState.STOPPED
        finally:
            await lock.dispose()


def worker_id_for_test(label: str) -> WorkerId:
    """Distinct attribution-only worker identity for a test election."""
    return WorkerId(
        hostname="test",
        instance_id=label,
        process_id=os.getpid(),
        boot_id=f"boot-{label}",
    )
