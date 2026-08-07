"""Leader election unit tests (S5a) — state machine, worker identity, lock key.

Pure unit tests over a fake ``AdvisoryLock`` (no database): the state machine,
backoff storm guard, snapshot record, WorkerId, and the deterministic lock key.
Real-PostgreSQL semantics (session-level lock, commit survival, connection
death, re-election) are proven in
``backend/tests/integration/test_scheduler_leadership.py``.

Driving convention: ``election.tick()`` is called directly for deterministic
single-step assertions (the worker task is only used where wall-clock timing is
itself under test — the reconnect backoff storm test).
"""

from __future__ import annotations

import asyncio
import os
import time
from datetime import datetime, timezone

import pytest

from backend.services.automation.leadership import (
    LOCK_NAMESPACE,
    ElectionSettings,
    LeaderElection,
    LeadershipState,
    WorkerId,
    advisory_lock_key,
)
from backend.services.automation.scheduler import (
    AutomationSchedulerRuntime,
    SchedulerFeatureFlags,
)

# ---------------------------------------------------------------------------
# Fake advisory lock (shared state simulates cross-session contention)
# ---------------------------------------------------------------------------


class _FakeLockState:
    """Shared cross-session lock table: who currently holds the key."""

    def __init__(self) -> None:
        self.holder: str | None = None


class FakeAdvisoryLock:
    """In-memory ``AdvisoryLock`` double.

    - ``state.holder`` — cross-session contention (None = free).
    - ``connected`` — dedicated connection liveness.
    - ``health_ok`` / ``acquire_ok`` / ``connect_failures_left`` — failure
      injection (connection refused / backend death simulation).
    - ``acquire_delay`` — makes the ACQUIRING state observable mid-tick.
    - Records timestamps of every connect/acquire attempt (storm tests).
    """

    def __init__(
        self,
        *,
        lock_key: int = 424242,
        state: _FakeLockState | None = None,
        connected: bool = True,
        connect_failures_left: int = 0,
        acquire_delay: float = 0.0,
    ) -> None:
        self.lock_key = lock_key
        self.state = state or _FakeLockState()
        self.connected = connected
        self.health_ok = True
        self.acquire_ok = True
        self.connect_failures_left = connect_failures_left
        self.acquire_delay = acquire_delay
        self.raise_on_health = False
        self.connect_times: list[float] = []
        self.acquire_times: list[float] = []
        self.release_calls = 0
        self.close_calls = 0

    async def ensure_connected(self) -> bool:
        self.connect_times.append(time.monotonic())
        if self.connect_failures_left > 0:
            self.connect_failures_left -= 1
            self.connected = False
            return False
        self.connected = True
        return True

    async def try_acquire(self) -> bool:
        self.acquire_times.append(time.monotonic())
        if self.acquire_delay:
            await asyncio.sleep(self.acquire_delay)
        if not self.connected or not self.acquire_ok or self.state.holder is not None:
            return False
        self.state.holder = "this-worker"
        return True

    async def check_health(self) -> bool:
        if self.raise_on_health:
            raise ConnectionError("connection lost")
        return self.connected and self.health_ok

    async def release(self) -> None:
        self.release_calls += 1
        self.state.holder = None
        self.connected = False

    async def close(self) -> None:
        self.close_calls += 1
        # PG frees session-level locks when the session dies
        self.state.holder = None
        self.connected = False


def make_election(
    lock: FakeAdvisoryLock | None = None,
    *,
    lock_key: int = 424242,
    settings: ElectionSettings | None = None,
) -> LeaderElection:
    return LeaderElection(lock or FakeAdvisoryLock(lock_key=lock_key), lock_key=lock_key, settings=settings)


# ---------------------------------------------------------------------------
# Lock key — stable, deterministic, scoped, collision-resistant
# ---------------------------------------------------------------------------


class TestAdvisoryLockKey:
    def test_deterministic_across_calls(self) -> None:
        assert advisory_lock_key("postgres") == advisory_lock_key("postgres")

    def test_positive_signed_bigint(self) -> None:
        for db in ("postgres", "real_estate_os", None, ""):
            assert 0 < advisory_lock_key(db) < (1 << 63)

    def test_database_scoped(self) -> None:
        assert advisory_lock_key("db_a") != advisory_lock_key("db_b")

    def test_namespace_scoped(self) -> None:
        assert advisory_lock_key("postgres") != advisory_lock_key("postgres", namespace="realtoros:automation:scheduler:v2")

    def test_default_namespace_constant(self) -> None:
        assert LOCK_NAMESPACE == "realtoros:automation:scheduler:v1"

    def test_pinned_value_guards_accidental_rekey(self) -> None:
        # Pinned: re-keying the scheduler lock is a coordinated rolling-deploy
        # event — this test fails loudly if the key derivation ever changes.
        assert advisory_lock_key("postgres") == 849701989831280106


# ---------------------------------------------------------------------------
# Worker identity
# ---------------------------------------------------------------------------


class TestWorkerId:
    def test_generate_components(self) -> None:
        worker = WorkerId.generate(instance_id="test-instance")
        assert worker.instance_id == "test-instance"
        assert worker.process_id == os.getpid()
        assert worker.hostname  # socket.gethostname()
        assert len(worker.boot_id) == 32  # uuid4().hex
        assert worker.value == f"worker:{worker.hostname}:test-instance:{os.getpid()}:{worker.boot_id}"

    def test_regenerated_per_process_start(self) -> None:
        a = WorkerId.generate()
        b = WorkerId.generate()
        assert a.boot_id != b.boot_id
        assert a.value != b.value

    def test_default_instance_id(self) -> None:
        assert WorkerId.generate().instance_id == "default"

    def test_never_persisted_identity_shape(self) -> None:
        # Worker id is attribution-only: it must never look like an org/user id.
        assert "worker:" in WorkerId.generate().value


# ---------------------------------------------------------------------------
# State machine (deterministic tick driving)
# ---------------------------------------------------------------------------


class TestStateMachine:
    async def test_initial_state_is_starting(self) -> None:
        election = make_election()
        snap = election.snapshot()
        assert snap.state is LeadershipState.STARTING
        assert snap.is_leader is False
        assert snap.worker_id
        assert snap.lock_key == 424242

    async def test_acquiring_state_observable_mid_tick(self) -> None:
        lock = FakeAdvisoryLock(lock_key=1, acquire_delay=0.1)
        election = LeaderElection(lock, lock_key=1)
        task = asyncio.create_task(election.tick())
        await asyncio.sleep(0.02)
        assert election.state is LeadershipState.ACQUIRING
        await task
        assert election.state is LeadershipState.LEADER
        assert election.is_leader is True

    async def test_first_worker_acquires_and_becomes_leader(self) -> None:
        election = make_election()
        await election.tick()
        snap = election.snapshot()
        assert snap.state is LeadershipState.LEADER
        assert snap.is_leader is True
        assert snap.leadership_acquired_at is not None
        assert snap.leadership_acquired_at.tzinfo is timezone.utc
        assert snap.last_leadership_check_at is not None
        assert snap.leadership_loss_count == 0
        assert snap.db_connectivity is True
        assert snap.consecutive_failures == 0

    async def test_second_worker_cannot_acquire_same_lock(self) -> None:
        state = _FakeLockState()
        a = make_election(FakeAdvisoryLock(lock_key=7, state=state), lock_key=7)
        b = make_election(FakeAdvisoryLock(lock_key=7, state=state), lock_key=7)
        await a.tick()
        assert a.is_leader is True
        await b.tick()
        assert b.is_leader is False
        assert b.snapshot().state is LeadershipState.FOLLOWER
        assert b.snapshot().leadership_acquired_at is None

    async def test_second_acquires_after_first_releases(self) -> None:
        state = _FakeLockState()
        a = make_election(FakeAdvisoryLock(lock_key=7, state=state), lock_key=7)
        b = make_election(FakeAdvisoryLock(lock_key=7, state=state), lock_key=7)
        await a.tick()
        await b.tick()
        assert b.is_leader is False
        await a.lose()  # explicit release
        await b.tick()
        assert b.is_leader is True
        assert b.snapshot().state is LeadershipState.LEADER

    async def test_connection_close_releases_lock_to_next_worker(self) -> None:
        state = _FakeLockState()
        a = make_election(FakeAdvisoryLock(lock_key=7, state=state), lock_key=7)
        b = make_election(FakeAdvisoryLock(lock_key=7, state=state), lock_key=7)
        await a.tick()
        await a._lock.close()  # dedicated connection dies (process-death semantics)
        await b.tick()
        assert b.is_leader is True

    async def test_health_failure_loses_leadership_immediately(self) -> None:
        lock = FakeAdvisoryLock(lock_key=3)
        election = LeaderElection(lock, lock_key=3)
        await election.tick()
        assert election.is_leader is True
        lock.health_ok = False
        await election.tick()  # the SAME tick that detects the failure
        snap = election.snapshot()
        assert snap.state is LeadershipState.DEGRADED
        assert snap.is_leader is False  # never dispatch on a stale flag
        assert snap.leadership_loss_count == 1
        assert snap.db_connectivity is False
        assert lock.close_calls >= 1

    async def test_health_exception_loses_leadership_immediately(self) -> None:
        lock = FakeAdvisoryLock(lock_key=3)
        election = LeaderElection(lock, lock_key=3)
        await election.tick()
        assert election.is_leader is True
        lock.raise_on_health = True
        await election.tick()
        assert election.is_leader is False
        assert election.snapshot().state is LeadershipState.DEGRADED

    async def test_reconnect_requires_reelection(self) -> None:
        lock = FakeAdvisoryLock(lock_key=3)
        election = LeaderElection(lock, lock_key=3)
        await election.tick()
        first_acquired_at = election.snapshot().leadership_acquired_at
        lock.health_ok = False
        await election.tick()  # → DEGRADED, leadership lost
        assert not election.is_leader
        lock.health_ok = True
        await election.tick()  # DEGRADED → ACQUIRING → re-acquire on fresh conn
        assert election.state is LeadershipState.LEADER
        assert election.is_leader is True
        snap = election.snapshot()
        assert snap.leadership_loss_count == 1
        assert snap.leadership_acquired_at >= first_acquired_at

    async def test_different_lock_key_does_not_conflict(self) -> None:
        a = make_election(FakeAdvisoryLock(lock_key=11), lock_key=11)
        b = make_election(FakeAdvisoryLock(lock_key=22), lock_key=22)
        await a.tick()
        await b.tick()
        assert a.is_leader is True and b.is_leader is True

    async def test_full_observable_transition_sequence(self) -> None:
        lock = FakeAdvisoryLock(lock_key=5)
        election = LeaderElection(lock, lock_key=5)
        seen = [election.snapshot().state]  # starting
        await election.tick()
        seen.append(election.snapshot().state)  # leader
        lock.health_ok = False
        await election.tick()
        seen.append(election.snapshot().state)  # degraded
        lock.health_ok = True
        await election.tick()
        seen.append(election.snapshot().state)  # leader (re-elected)
        await election.lose()
        seen.append(election.snapshot().state)  # follower
        await election.stop()
        seen.append(election.snapshot().state)  # stopped
        assert seen == [
            LeadershipState.STARTING,
            LeadershipState.LEADER,
            LeadershipState.DEGRADED,
            LeadershipState.LEADER,
            LeadershipState.FOLLOWER,
            LeadershipState.STOPPED,
        ]

    async def test_stop_from_follower_is_clean(self) -> None:
        state = _FakeLockState()
        state.holder = "other"
        election = make_election(FakeAdvisoryLock(lock_key=7, state=state), lock_key=7)
        await election.tick()  # follower
        assert election.snapshot().state is LeadershipState.FOLLOWER
        await election.stop()
        assert election.snapshot().state is LeadershipState.STOPPED
        assert election.is_leader is False


# ---------------------------------------------------------------------------
# Reconnect backoff — bounded, no storm
# ---------------------------------------------------------------------------


class TestReconnectBackoff:
    async def test_connect_failures_back_off_exponentially(self) -> None:
        lock = FakeAdvisoryLock(lock_key=9, connect_failures_left=10 ** 9)
        settings = ElectionSettings(
            retry_interval_seconds=0.01,
            health_check_interval_seconds=0.01,
            reconnect_backoff_base_seconds=0.05,
            reconnect_backoff_max_seconds=0.2,
        )
        election = LeaderElection(lock, lock_key=9, settings=settings)
        await election.start()
        await asyncio.sleep(0.55)
        await election.stop()
        attempts = lock.connect_times
        # Bounded: base 0.05 doubling → cap 0.2 allows ~5 attempts in 0.55 s.
        # A naive fixed-interval retry (0.01 s) would make ~55. Assert the cap.
        assert len(attempts) <= 9, f"reconnect storm: {len(attempts)} attempts in 0.55s"
        assert election.snapshot().state is LeadershipState.STOPPED
        assert election.is_leader is False
        # Spacing grows (backoff) and is never below the base — storm guard.
        deltas = [b - a for a, b in zip(attempts, attempts[1:])]
        assert len(deltas) >= 2
        assert all(d >= 0.03 for d in deltas)

    async def test_contention_is_not_a_failure(self) -> None:
        """A busy lock (held elsewhere) must NOT grow the failure counter —
        followers re-contend at the steady retry interval, not in backoff."""
        state = _FakeLockState()
        lock = FakeAdvisoryLock(lock_key=9, state=state, connect_failures_left=0)
        state.holder = "other"
        settings = ElectionSettings(
            retry_interval_seconds=0.02,
            health_check_interval_seconds=0.02,
            reconnect_backoff_base_seconds=1.0,
            reconnect_backoff_max_seconds=2.0,
        )
        election = LeaderElection(lock, lock_key=9, settings=settings)
        await election.start()
        await asyncio.sleep(0.1)
        await election.stop()
        assert election.snapshot().consecutive_failures == 0
        assert election.snapshot().leadership_loss_count == 0
        # with retry 0.02 over 0.1 s the follower re-contended several times
        assert len(lock.acquire_times) >= 3


# ---------------------------------------------------------------------------
# Graceful shutdown
# ---------------------------------------------------------------------------


class TestShutdown:
    async def test_stop_releases_lock_explicitly(self) -> None:
        lock = FakeAdvisoryLock(lock_key=4)
        election = LeaderElection(lock, lock_key=4)
        await election.tick()
        assert election.is_leader is True
        await election.stop()
        assert lock.release_calls == 1
        assert lock.state.holder is None
        assert election.snapshot().state is LeadershipState.STOPPED
        assert election.is_leader is False

    async def test_stop_without_start_is_idempotent_noop(self) -> None:
        lock = FakeAdvisoryLock(lock_key=4)
        election = LeaderElection(lock, lock_key=4)
        await election.stop()
        assert lock.release_calls == 0
        assert election.snapshot().state is LeadershipState.STOPPED
        await election.stop()  # double stop is safe

    async def test_restart_after_stop_is_rejected(self) -> None:
        election = make_election()
        await election.stop()
        with pytest.raises(RuntimeError):
            await election.start()

    async def test_worker_loop_ends_cleanly_on_stop(self) -> None:
        lock = FakeAdvisoryLock(lock_key=4)
        election = LeaderElection(lock, lock_key=4)
        await election.start()
        await asyncio.sleep(0.05)
        assert election.is_leader is True
        await election.stop()
        assert election.snapshot().state is LeadershipState.STOPPED
        assert lock.release_calls == 1


# ---------------------------------------------------------------------------
# Runtime skeleton (S5a) — constructible without start, flags gate election
# ---------------------------------------------------------------------------


class TestSchedulerRuntime:
    async def test_constructible_without_start(self) -> None:
        runtime = AutomationSchedulerRuntime()
        assert runtime.started is False
        assert runtime.is_leader is False
        assert runtime.observe() is None
        assert runtime.worker_id.value.startswith("worker:")

    async def test_disabled_flags_acquire_is_noop(self) -> None:
        election = make_election()
        runtime = AutomationSchedulerRuntime(
            leader_election=election,
            flags=SchedulerFeatureFlags(scheduler_enabled=False, leader_election_enabled=True),
        )
        await runtime.acquire()
        assert runtime.started is False
        assert election.state is LeadershipState.STARTING  # never started

    async def test_scheduler_disabled_blocks_election_even_if_flag_on(self) -> None:
        election = make_election()
        runtime = AutomationSchedulerRuntime(
            leader_election=election,
            flags=SchedulerFeatureFlags(scheduler_enabled=False, leader_election_enabled=True),
        )
        await runtime.acquire()
        assert election.state is LeadershipState.STARTING

    async def test_flags_on_starts_election(self) -> None:
        lock = FakeAdvisoryLock(lock_key=13)
        election = LeaderElection(lock, lock_key=13)
        runtime = AutomationSchedulerRuntime(
            leader_election=election,
            flags=SchedulerFeatureFlags(scheduler_enabled=True, leader_election_enabled=True),
        )
        await runtime.acquire()
        assert runtime.started is True
        await asyncio.sleep(0.05)
        assert runtime.is_leader is True
        assert runtime.observe() is not None
        await runtime.release()
        assert runtime.started is False
        assert election.snapshot().state is LeadershipState.STOPPED

    async def test_lose_delegates_to_election(self) -> None:
        lock = FakeAdvisoryLock(lock_key=13)
        election = LeaderElection(lock, lock_key=13)
        runtime = AutomationSchedulerRuntime(
            leader_election=election,
            flags=SchedulerFeatureFlags(scheduler_enabled=True, leader_election_enabled=True),
        )
        await runtime.acquire()
        await asyncio.sleep(0.05)
        assert runtime.is_leader is True
        await runtime.lose()
        assert runtime.is_leader is False
        assert election.snapshot().state is LeadershipState.FOLLOWER
        await runtime.release()

    async def test_release_is_idempotent(self) -> None:
        runtime = AutomationSchedulerRuntime()
        await runtime.release()
        await runtime.release()
        assert runtime.started is False
