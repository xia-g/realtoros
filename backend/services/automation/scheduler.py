"""AutomationSchedulerRuntime — constructible WITHOUT starting (S5a skeleton + S5b reconciliation).

This slice deliberately does NOT bootstrap APScheduler or dispatch anything —
those land in S5c. What S5b adds to the S5a skeleton: schedule reconciliation.
The runtime now accepts a ``ScheduleReconciler`` and drives it under
leadership:

- ``reconcile_now()`` — one leadership-gated reconciliation pass (returns
  ``None`` when the scheduler is disabled or this worker is not the leader);
- while leader, a bounded periodic loop reconciles every
  ``reconcile_interval_seconds`` (first pass immediately on leadership
  acquisition — freeze I21a restore semantics); the loop stops on
  ``release()``.

Feature flags (plan §15):

- ``scheduler_enabled``          — ``AUTOMATION_SCHEDULER_ENABLED`` (False by
                                  default; the scheduler stays down = rollback)
- ``leader_election_enabled``    — ``AUTOMATION_SCHEDULER_LEADER_ELECTION_ENABLED``
                                  (new in S5a; False by default)

Rules:
- The runtime is ALWAYS constructible without starting (production wiring,
  tests, disabled deployments).
- Leader election does NOT start unless BOTH flags are on.
- ``acquire()`` with disabled flags is a documented no-op (the scheduler stays
  down — rollback = flip the flag, per plan §15).
- Reconciliation NEVER runs on a follower: the loop and ``reconcile_now()``
  both gate on ``is_leader`` (never dispatch on a stale in-memory flag, S2).
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

from backend.services.automation.leadership import (
    LeaderElection,
    LeadershipSnapshot,
    WorkerId,
)
from backend.services.automation.reconciliation import ReconcileResult, ScheduleReconciler


@dataclass(frozen=True, slots=True)
class SchedulerFeatureFlags:
    """Plan §15 scheduler flags — all defaults OFF (safe)."""

    scheduler_enabled: bool = False
    leader_election_enabled: bool = False


class AutomationSchedulerRuntime:
    """Minimal scheduler runtime facade (S5a skeleton + S5b reconciliation).

    Constructed without side effects; nothing starts until ``acquire()`` is
    called with both feature flags enabled. S5b attaches schedule
    reconciliation (job registration); S5c will bootstrap APScheduler here.
    """

    def __init__(
        self,
        *,
        leader_election: LeaderElection | None = None,
        worker_id: WorkerId | None = None,
        flags: SchedulerFeatureFlags | None = None,
        reconciler: ScheduleReconciler | None = None,
        reconcile_interval_seconds: float = 30.0,
    ) -> None:
        self._election = leader_election
        self._worker_id = worker_id or WorkerId.generate()
        self._flags = flags or SchedulerFeatureFlags()
        self._reconciler = reconciler
        self._reconcile_interval_seconds = reconcile_interval_seconds
        self._started = False
        self._reconcile_task: asyncio.Task | None = None
        self._stop_event = asyncio.Event()

    # ------------------------------------------------------------------ #
    # leadership surface (S5a)                                          #
    # ------------------------------------------------------------------ #

    async def acquire(self) -> None:
        """Start leader election — ONLY if scheduler AND election flags are on.

        Disabled flags → documented no-op: the runtime stays constructed but
        inert (the scheduler is off; flip the env flag to enable, plan §15).
        When a reconciler is wired, the periodic reconciliation loop starts
        with the election.
        """
        if not self._flags.scheduler_enabled or not self._flags.leader_election_enabled:
            return
        if self._election is None:
            raise RuntimeError("leader election enabled but no LeaderElection wired")
        await self._election.start()
        self._started = True
        if self._reconciler is not None:
            self._stop_event = asyncio.Event()
            self._reconcile_task = asyncio.create_task(
                self._reconcile_loop(), name="realtoros-scheduler-reconcile"
            )

    def observe(self) -> LeadershipSnapshot | None:
        """Current leadership record (None when no election is wired)."""
        return self._election.snapshot() if self._election is not None else None

    async def lose(self) -> None:
        """Force leadership loss (ops): release the lock, re-contend."""
        if self._election is not None:
            await self._election.lose()

    async def release(self) -> None:
        """Graceful shutdown: stop reconciliation, explicit unlock, STOPPED.

        Idempotent. Order matters: the reconcile loop stops FIRST (no new
        registrations after leadership is gone), then the election releases
        the lock explicitly.
        """
        if self._reconcile_task is not None:
            self._stop_event.set()
            await asyncio.gather(self._reconcile_task, return_exceptions=True)
            self._reconcile_task = None
        if self._election is not None:
            await self._election.stop()
        self._started = False

    # ------------------------------------------------------------------ #
    # reconciliation (S5b)                                              #
    # ------------------------------------------------------------------ #

    async def reconcile_now(self) -> ReconcileResult | None:
        """One reconciliation pass — leadership-gated.

        Returns ``None`` when the scheduler is disabled, no reconciler is
        wired, or this worker is not the current leader (S2: never reconcile
        on a follower). Call sites for explicit schedule mutation will invoke
        this hook once ScheduleService (S5c+) exists.
        """
        if not self._flags.scheduler_enabled or self._reconciler is None:
            return None
        if not self.is_leader:
            return None
        return await self._reconciler.reconcile()

    async def _reconcile_loop(self) -> None:
        """Bounded periodic reconciliation while leader (freeze I21a restore).

        Reconciles on every iteration while this worker is the leader — the
        first leader-observed iteration IS the leadership-acquisition pass
        (I21a restore), subsequent iterations are the periodic convergence
        passes (every ``reconcile_interval_seconds``). A reconcile failure is
        swallowed (never kills the loop); leadership loss skips passes until
        re-acquisition.
        """
        while not self._stop_event.is_set():
            if self.is_leader:
                await self._safe_reconcile()
            try:
                await asyncio.wait_for(
                    self._stop_event.wait(), timeout=self._reconcile_interval_seconds
                )
            except asyncio.TimeoutError:
                pass

    async def _safe_reconcile(self) -> None:
        if self._reconciler is None:
            return
        try:
            await self._reconciler.reconcile()
        except Exception:
            # Reconciliation must never take the leadership loop down; a
            # failed pass is retried on the next interval.
            pass

    # ------------------------------------------------------------------ #
    # read-only state                                                   #
    # ------------------------------------------------------------------ #

    @property
    def is_leader(self) -> bool:
        return bool(self._election is not None and self._election.is_leader)

    @property
    def started(self) -> bool:
        return self._started

    @property
    def worker_id(self) -> WorkerId:
        return self._worker_id

    @property
    def flags(self) -> SchedulerFeatureFlags:
        return self._flags
