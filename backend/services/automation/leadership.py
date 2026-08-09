"""Scheduler leader election (S5a) — PostgreSQL advisory-lock leadership.

Pure application-layer component (stdlib + automation ports only; the
PostgreSQL adapter lives in ``backend/infrastructure/automation/postgres_lock.py``).

Design (frozen separation I20–I23: **leader election ≠ job claiming ≠
execution idempotency**):

- **Lock key** — stable, deterministic, environment/database-scoped,
  collision-resistant bigint. ``advisory_lock_key()`` hashes
  ``realtoros:automation:scheduler:v1:{database_name}`` with FNV-1a 64-bit and
  masks to 63 bits (positive signed PostgreSQL ``bigint``). FNV-1a is used
  instead of Python ``hash()`` because the latter is randomized per process
  (PYTHONHASHSEED) — the key MUST be identical across processes/replicas.
  The database name is part of the key because PostgreSQL advisory locks are
  **cluster-wide**: without the database scope, two databases on one shared
  cluster would contend for the same leader lock.
- **Session-level lock on a dedicated long-lived connection** (NOT the
  application request pool, NOT transaction-scoped). The lock survives
  commit/rollback and is released only by explicit unlock, connection close,
  or process death — this is the "persistent leadership" semantics the
  scheduler runtime needs. The per-tick ``pg_try_advisory_xact_lock``
  (freeze S1) remains a separate tick-serialization layer for S5b/S5c.
- **State machine** (task-spec): ``starting → acquiring → leader`` (lock
  won) or ``→ follower`` (lock held elsewhere, periodic bounded re-contend);
  ``leader --health check failed--> degraded`` (leadership lost IMMEDIATELY,
  never dispatch on a stale in-memory flag) ``→ acquiring`` (bounded
  reconnect backoff, re-election); ``stopping → stopped`` (graceful
  shutdown: explicit unlock first).
- **Reconnect storm avoidance**: connection attempts back off exponentially
  (``reconnect_backoff_base`` doubling, capped at ``reconnect_backoff_max``).
  Contention (lock busy) is NOT a failure — the follower retries at the
  steady ``retry_interval`` and resets the failure counter.
- **Worker identity** (``WorkerId``): process identity + instance id (ops
  policy) + hostname + random boot component. Regenerated on every process
  start; NEVER persisted as a security identity, NEVER used for org
  authorization — only for claim/audit/log attribution.

The component is drivable two ways: ``start()`` spawns the asyncio worker
task (production), or tests call ``tick()`` directly for deterministic
single-step assertions.
"""

from __future__ import annotations

import asyncio
import enum
import os
import socket
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Protocol, runtime_checkable

from backend.services.automation.domain.primitives import require_utc_aware
from backend.services.automation.ports import AuditEntry, AuditWriter, Clock, UTCClock

# Stable namespace for the scheduler leadership lock. Changing this string
# changes the lock key — a coordinated rolling deploy would be required
# (old and new processes would otherwise contend on different keys). Bump to
# ``v2`` ONLY as a deliberate re-key operation.
LOCK_NAMESPACE = "realtoros:automation:scheduler:v1"

# FNV-1a 64-bit offset basis / prime (documented constants, stable forever).
_FNV1A_64_OFFSET = 0xCBF29CE484222325
_FNV1A_64_PRIME = 0x100000001B3
_BIGINT_SIGN_MASK = (1 << 63) - 1  # keep the key a POSITIVE signed bigint


def _fnv1a64(data: bytes) -> int:
    """FNV-1a 64-bit hash — deterministic across processes (unlike ``hash()``)."""
    h = _FNV1A_64_OFFSET
    for byte in data:
        h ^= byte
        h = (h * _FNV1A_64_PRIME) & 0xFFFFFFFFFFFFFFFF
    return h


def advisory_lock_key(database_name: str | None, namespace: str = LOCK_NAMESPACE) -> int:
    """Stable, deterministic, database-scoped advisory lock key (positive bigint).

    - deterministic: identical inputs → identical key in every process;
    - database-scoped: includes the database name (PG advisory locks are
      cluster-wide — the scope prevents cross-database contention);
    - collision-resistant: 63-bit space (~9.2e18), FNV-1a avalanche.
    """
    raw = _fnv1a64(f"{namespace}:{database_name or ''}".encode("utf-8"))
    return raw & _BIGINT_SIGN_MASK


class LeadershipState(str, enum.Enum):
    """Leader election state machine (task-spec states)."""

    STARTING = "starting"
    FOLLOWER = "follower"      # lock held by another worker; periodic re-contend
    ACQUIRING = "acquiring"    # connecting / trying to take the lock
    LEADER = "leader"          # session-level advisory lock held
    DEGRADED = "degraded"      # connection/health failure — leadership lost
    STOPPING = "stopping"      # graceful shutdown in progress
    STOPPED = "stopped"        # terminal


@dataclass(frozen=True, slots=True)
class WorkerId:
    """Worker identity for claim/audit/log attribution (NEVER authorization).

    Regenerated on every process start (``boot_id`` = random component); NOT
    persisted; NOT a security identity; NOT org-scoped (O6 system worker).
    """

    hostname: str
    instance_id: str  # ops-policy instance label (env, e.g. "prod-a")
    process_id: int
    boot_id: str  # random per-process-start component

    @classmethod
    def generate(cls, instance_id: str | None = None) -> "WorkerId":
        return cls(
            hostname=socket.gethostname(),
            instance_id=instance_id or os.environ.get("AUTOMATION_WORKER_INSTANCE", "default"),
            process_id=os.getpid(),
            boot_id=uuid.uuid4().hex,
        )

    @property
    def value(self) -> str:
        """Stable string form for claim columns / audit / logs."""
        return f"worker:{self.hostname}:{self.instance_id}:{self.process_id}:{self.boot_id}"


@dataclass(frozen=True, slots=True)
class LeadershipSnapshot:
    """Point-in-time leadership record (task-spec fields)."""

    state: LeadershipState
    is_leader: bool
    worker_id: str
    lock_key: int
    leadership_acquired_at: datetime | None
    last_leadership_check_at: datetime | None
    leadership_loss_count: int
    db_connectivity: bool  # dedicated connection open & last health check OK
    consecutive_failures: int

    def __post_init__(self) -> None:
        for attr in ("leadership_acquired_at", "last_leadership_check_at"):
            value = getattr(self, attr)
            if value is not None:
                object.__setattr__(self, attr, require_utc_aware(value, what=attr))


@dataclass(frozen=True, slots=True)
class ElectionSettings:
    """Bounded timing knobs for the election loop (all seconds)."""

    retry_interval_seconds: float = 5.0          # follower re-contend period
    health_check_interval_seconds: float = 5.0   # leader connection health period
    reconnect_backoff_base_seconds: float = 1.0  # first reconnect delay
    reconnect_backoff_max_seconds: float = 60.0  # reconnect delay cap (storm guard)
    connect_timeout_seconds: float = 5.0         # per-connection attempt bound


@runtime_checkable
class AdvisoryLock(Protocol):
    """DB seam for the election — session-level advisory lock on a dedicated
    long-lived connection (adapter: ``PostgresSessionAdvisoryLock``).

    Contract: ``ensure_connected`` opens/reuses ONE dedicated connection;
    ``try_acquire`` is NON-blocking (``pg_try_advisory_lock`` semantics);
    ``check_health`` verifies the connection is alive (SELECT 1 — a dead
    connection means the lock is gone, PG releases session locks on
    disconnect); ``release`` explicitly unlocks and closes the connection;
    ``close`` closes the connection (crash-death semantics).
    """

    lock_key: int

    async def ensure_connected(self) -> bool: ...
    async def try_acquire(self) -> bool: ...
    async def check_health(self) -> bool: ...
    async def release(self) -> None: ...
    async def close(self) -> None: ...


class LeaderElection:
    """PostgreSQL advisory-lock leader election state machine (S5a).

    Usage (production): ``election = LeaderElection(lock, lock_key=...)`` then
    ``await election.start()`` (spawns the worker task); ``election.snapshot()``
    for observability; ``await election.stop()`` on graceful shutdown (explicit
    unlock BEFORE the connection closes). Tests may drive ``tick()`` manually.

    Invariants:
    - leadership is NEVER derived from a stale in-memory flag: a failed health
      check flips ``is_leader`` to False in the SAME tick (task requirement:
      "lost connection → leadership false СРАЗУ");
    - the lock is session-level: survives commit/rollback, dies only with the
      connection (explicit release, connection close, or process death);
    - reconnect attempts are bounded by exponential backoff (no storm);
      contention is not a failure.
    """

    def __init__(
        self,
        lock: AdvisoryLock,
        *,
        lock_key: int,
        worker_id: WorkerId | None = None,
        settings: ElectionSettings | None = None,
        clock: Clock | None = None,
        audit: AuditWriter | None = None,
    ) -> None:
        self._lock = lock
        self._lock_key = lock_key
        self._worker_id = worker_id or WorkerId.generate()
        self._settings = settings or ElectionSettings()
        self._clock = clock or UTCClock()
        self._audit = audit
        self._state = LeadershipState.STARTING
        self._is_leader = False
        self._lock_held = False
        self._acquired_at: datetime | None = None
        self._last_check: datetime | None = None
        self._loss_count = 0
        self._db_connected = False
        self._consecutive_failures = 0
        self._task: asyncio.Task | None = None
        self._stop_event = asyncio.Event()

    # ------------------------------------------------------------------ #
    # public surface                                                    #
    # ------------------------------------------------------------------ #

    @property
    def is_leader(self) -> bool:
        """Current leadership — False the moment the lock is lost."""
        return self._is_leader

    @property
    def worker_id(self) -> WorkerId:
        return self._worker_id

    @property
    def state(self) -> LeadershipState:
        return self._state

    async def start(self) -> None:
        """Spawn the election worker task (idempotent)."""
        if self._state in (LeadershipState.STOPPING, LeadershipState.STOPPED):
            raise RuntimeError(f"leader election cannot restart from {self._state.value}")
        if self._task is not None and not self._task.done():
            return
        self._stop_event = asyncio.Event()
        self._task = asyncio.create_task(self._run(), name="realtoros-scheduler-leader-election")

    async def stop(self) -> None:
        """Graceful shutdown: explicit unlock, close connection, STOPPED."""
        if self._state is LeadershipState.STOPPED:
            return
        self._state = LeadershipState.STOPPING
        self._stop_event.set()
        if self._task is not None:
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
            # the worker's finally block already released any held lock
        else:
            # manual-tick path (no worker task): release only if a lock is held
            if self._is_leader or self._lock_held:
                await self._explicit_release()
        self._state = LeadershipState.STOPPED

    async def lose(self) -> None:
        """Force leadership loss (ops/test): release the lock, re-contend."""
        if self._is_leader or self._lock_held:
            await self._explicit_release()
            self._loss_count += 1
        self._is_leader = False
        self._state = LeadershipState.FOLLOWER

    def snapshot(self) -> LeadershipSnapshot:
        """Point-in-time record for health/observability."""
        return LeadershipSnapshot(
            state=self._state,
            is_leader=self._is_leader,
            worker_id=self._worker_id.value,
            lock_key=self._lock_key,
            leadership_acquired_at=self._acquired_at,
            last_leadership_check_at=self._last_check,
            leadership_loss_count=self._loss_count,
            db_connectivity=self._db_connected,
            consecutive_failures=self._consecutive_failures,
        )

    # ------------------------------------------------------------------ #
    # worker loop                                                       #
    # ------------------------------------------------------------------ #

    async def _run(self) -> None:
        try:
            while not self._stop_event.is_set():
                await self.tick()
                wait = self._next_wait_seconds()
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=wait)
                except asyncio.TimeoutError:
                    pass
        finally:
            # Defensive: never leave a held lock behind if the loop exits
            # abnormally (e.g. cancelled mid-health-check).
            if self._lock_held or self._is_leader:
                await self._explicit_release()
            self._is_leader = False
            self._state = LeadershipState.STOPPED

    async def tick(self) -> None:
        """One deterministic election step (public for tests and manual driving)."""
        state = self._state
        if state is LeadershipState.STOPPING or state is LeadershipState.STOPPED:
            return
        if state is LeadershipState.STARTING:
            self._state = LeadershipState.ACQUIRING
        if self._state is LeadershipState.DEGRADED:
            # backoff already consumed by the loop's wait — reconnect now
            self._state = LeadershipState.ACQUIRING
        if self._state in (LeadershipState.ACQUIRING, LeadershipState.FOLLOWER):
            await self._attempt_acquire()
        elif self._state is LeadershipState.LEADER:
            await self._health_check()

    async def _attempt_acquire(self) -> None:
        self._state = LeadershipState.ACQUIRING
        if not self._db_connected:
            try:
                connected = await self._lock.ensure_connected()
            except Exception:
                connected = False
            if not connected:
                self._db_connected = False
                self._consecutive_failures += 1
                self._state = LeadershipState.DEGRADED
                return
            self._db_connected = True
        try:
            acquired = await self._lock.try_acquire()
        except Exception:
            # connection died mid-call — close it so the next attempt reconnects
            self._db_connected = False
            self._consecutive_failures += 1
            self._state = LeadershipState.DEGRADED
            await self._safe_close()
            return
        self._last_check = self._clock.now()
        if acquired:
            self._is_leader = True
            self._lock_held = True
            self._acquired_at = self._last_check
            self._consecutive_failures = 0
            self._state = LeadershipState.LEADER
            await self._emit_audit("leadership.acquired")
        else:
            # lock held by another worker — contention is NOT a failure
            self._is_leader = False
            self._lock_held = False
            self._consecutive_failures = 0
            self._state = LeadershipState.FOLLOWER

    async def _health_check(self) -> None:
        try:
            healthy = await self._lock.check_health()
        except Exception:
            healthy = False
        self._last_check = self._clock.now()
        if healthy:
            self._db_connected = True
            self._consecutive_failures = 0
            return
        # Connection lost → the session-level lock is GONE (PG releases it on
        # disconnect). Leadership ends IMMEDIATELY — never dispatch on the
        # stale in-memory flag.
        self._is_leader = False
        self._lock_held = False
        self._db_connected = False
        self._loss_count += 1
        self._consecutive_failures += 1
        self._state = LeadershipState.DEGRADED
        await self._safe_close()
        await self._emit_audit("leadership.lost")

    def _next_wait_seconds(self) -> float:
        if self._state is LeadershipState.LEADER:
            return self._settings.health_check_interval_seconds
        if self._state is LeadershipState.FOLLOWER:
            return self._settings.retry_interval_seconds
        # ACQUIRING / DEGRADED after failures → exponential backoff (storm guard)
        if self._consecutive_failures > 0:
            backoff = self._settings.reconnect_backoff_base_seconds * (
                2 ** (self._consecutive_failures - 1)
            )
            return min(backoff, self._settings.reconnect_backoff_max_seconds)
        return self._settings.retry_interval_seconds

    async def _explicit_release(self) -> None:
        """Unlock + close the dedicated connection (graceful path)."""
        try:
            await self._lock.release()
        except Exception:
            pass
        self._is_leader = False
        self._lock_held = False
        self._db_connected = False

    async def _safe_close(self) -> None:
        try:
            await self._lock.close()
        except Exception:
            pass

    async def _emit_audit(self, event_name: str) -> None:
        if self._audit is None:
            return
        try:
            await self._audit.write(
                AuditEntry(
                    event_name=event_name,
                    details={
                        "worker_id": self._worker_id.value,
                        "lock_key": self._lock_key,
                        "state": self._state.value,
                    },
                )
            )
        except Exception:  # audit must never break the election loop
            pass
