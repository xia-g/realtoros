"""AutomationSchedulerRuntime — constructible WITHOUT starting (S5a/S5b) + S5c bootstrap.

S5c adds the APScheduler bootstrap and the bounded dispatch/recovery loops to
the S5a skeleton (leader election) + S5b (schedule reconciliation):

- ``reconcile_now()`` — one leadership-gated reconciliation pass (returns
  ``None`` when the scheduler is disabled, reconciliation is disabled, or this
  worker is not the leader);
- while leader, a bounded periodic loop reconciles every
  ``reconcile_interval_seconds`` (first pass immediately on leadership
  acquisition — freeze I21a restore semantics); the loop stops on
  ``release()``;
- **on leadership acquisition** the runtime bootstraps APScheduler
  (idempotent): registers the internal jobs (``automation:internal:*`` —
  ``execution_dispatch`` and ``expired_claim_recovery``, bounded cadence) and
  starts the ``AsyncIOScheduler``. Schedule reconciliation itself is driven by
  the leadership-gated asyncio loop (S5b) — the same reconciliation cadence,
  not a third APScheduler job (one driver per concern; the internal jobs are
  dispatch + recovery only);
- ``dispatch_now()`` / ``recover_now()`` — one bounded, leadership + flag
  gated cycle each (the APScheduler callbacks delegate to them); a callback
  failure is logged + counted and NEVER crashes the APScheduler thread/loop;
- ``release()`` — graceful shutdown: stop the reconcile loop FIRST (no new
  registrations after leadership is gone), shut the APScheduler down with
  ``shutdown(wait=False)`` (in-flight fires abandoned; the next boot restores
  from the canonical table — idempotent, reconciliation.py policy), then the
  election releases the advisory lock explicitly;
- non-leader workers are scheduler-idle: internal jobs fire and no-op (every
  cycle re-verifies ``is_leader`` — never dispatch on a stale in-memory flag,
  S2). A lost dedicated advisory-lock connection flips ``is_leader`` to False
  in the same election tick (S5a) → every following cycle no-ops until
  re-acquisition.

Feature flags (plan §15 / S5c dependency matrix):

- ``scheduler_enabled``          — ``AUTOMATION_SCHEDULER_ENABLED`` (False by
                                  default; the scheduler stays down = rollback)
- ``leader_election_enabled``    — ``AUTOMATION_SCHEDULER_LEADER_ELECTION_ENABLED``
                                  (False by default; off → never leader)
- ``reconciliation_enabled``     — ``AUTOMATION_SCHEDULER_RECONCILIATION_ENABLED``
                                  (True — S5b already shipped reconciliation
                                  under scheduler+leader; the flag is a
                                  hardening knob)
- ``execution_dispatch_enabled`` — ``AUTOMATION_SCHEDULER_DISPATCH_ENABLED``
                                  (False; dispatch ALSO requires the S6
                                  claiming + execution flags — see
                                  ``ExecutionDispatchLoop.enabled``)
- ``recovery_dispatch_enabled``  — ``AUTOMATION_SCHEDULER_RECOVERY_ENABLED``
                                  (False; ALSO requires the S6 recovery flag)

Rules:
- The runtime is ALWAYS constructible without starting (production wiring,
  tests, disabled deployments).
- Leader election does NOT start unless BOTH scheduler + election flags are on.
- ``acquire()`` with disabled flags is a documented no-op (the scheduler stays
  down — rollback = flip the flag, per plan §15).
- Reconciliation/dispatch/recovery NEVER run on a follower: every entry point
  gates on ``is_leader`` (S2).

Observability (plan §17.2, org-less): scheduler_leader (gauge),
leadership_acquired_total / leadership_lost_total / election_failures_total,
reconciliation_total / reconciliation_failures_total, registered_jobs (gauge),
dispatch_cycles_total / dispatch_failures_total, recovery_cycles_total /
recovery_failures_total, last_success_timestamp (gauge), db_connection_state
(gauge). ``health_snapshot()`` builds the org-less ``SchedulerHealthSnapshot``
(NO public endpoint).

Logging rule (S6 regression guard): every log call uses ONLY ``%s`` message
args — never arbitrary keyword arguments (pinned by an AST test).
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import TYPE_CHECKING

from apscheduler.triggers.interval import IntervalTrigger

from backend.services.automation.dispatch import (
    DispatchCycleResult,
    ExecutionDispatchLoop,
    ExpiredClaimRecoveryLoop,
    RecoveryCycleResult,
)
from backend.services.automation.leadership import (
    LeaderElection,
    LeadershipSnapshot,
    LeadershipState,
    WorkerId,
)
from backend.services.automation.observability import AutomationMetrics
from backend.services.automation.reconciliation import (
    ReconcileResult,
    ScheduleReconciler,
    SchedulerPolicy,
)

if TYPE_CHECKING:
    from backend.services.automation.reconciliation import JobScheduler

logger = logging.getLogger("automation.scheduler")

#: APScheduler internal-job ids — OUTSIDE the reconciler's local-job namespace
#: (``automation:schedule:system:``), so reconciliation never touches them.
INTERNAL_JOB_ID_DISPATCH = "automation:internal:dispatch"
INTERNAL_JOB_ID_RECOVERY = "automation:internal:recovery"


@dataclass(frozen=True, slots=True)
class SchedulerFeatureFlags:
    """Plan §15 scheduler flags + S5c dependency matrix — defaults OFF (safe).

    - ``scheduler_enabled``: master switch; OFF → ``acquire()`` no-op, the
      runtime stays constructed but inert.
    - ``leader_election_enabled``: OFF → no election → never leader → nothing
      runs (reconciliation, dispatch, recovery all gate on leadership).
    - ``reconciliation_enabled``: gates the reconcile loop + ``reconcile_now``.
      Default True — S5b already shipped reconciliation under
      scheduler+leader; the flag is a hardening/rollback knob.
    - ``execution_dispatch_enabled``: gates the dispatch cycle. Dispatch ALSO
      requires the S6 flags ``automation.claiming`` AND ``automation.execution``
      (``ExecutionDispatchLoop.enabled``) — the scheduler flag alone never
      claims or executes.
    - ``recovery_dispatch_enabled``: gates the recovery cycle. Recovery ALSO
      requires the S6 flag ``automation.recovery``.
    """

    scheduler_enabled: bool = False
    leader_election_enabled: bool = False
    reconciliation_enabled: bool = True
    execution_dispatch_enabled: bool = False
    recovery_dispatch_enabled: bool = False


@dataclass(frozen=True, slots=True)
class SchedulerHealthSnapshot:
    """Org-less scheduler health (plan §17.3 subset — NO public endpoint).

    Counts/booleans only, never rows: cannot leak tenant data (I28).
    """

    scheduler_enabled: bool
    leader_election_enabled: bool
    execution_dispatch_enabled: bool
    recovery_dispatch_enabled: bool
    runtime_started: bool
    leadership_state: str | None
    is_leader: bool
    leadership_acquired_at: datetime | None
    last_leadership_check_at: datetime | None
    leadership_loss_count: int
    db_lock_healthy: bool
    registered_jobs: int
    last_reconciliation_at: datetime | None
    last_dispatch_at: datetime | None
    last_recovery_at: datetime | None


class AutomationSchedulerRuntime:
    """Scheduler runtime facade (S5a skeleton + S5b reconciliation + S5c bootstrap).

    Constructed without side effects; nothing starts until ``acquire()`` is
    called with scheduler + election flags enabled. When an APScheduler
    (``scheduler``) is wired, leadership acquisition bootstraps the internal
    jobs and starts it; without one, the runtime behaves exactly like S5b
    (reconcile loop only) — internal dispatch/recovery are simply not driven.
    """

    def __init__(
        self,
        *,
        leader_election: LeaderElection | None = None,
        worker_id: WorkerId | None = None,
        flags: SchedulerFeatureFlags | None = None,
        reconciler: ScheduleReconciler | None = None,
        reconcile_interval_seconds: float = 30.0,
        scheduler: JobScheduler | None = None,
        dispatch_loop: ExecutionDispatchLoop | None = None,
        recovery_loop: ExpiredClaimRecoveryLoop | None = None,
        dispatch_interval_seconds: float = 10.0,
        recovery_interval_seconds: float = 30.0,
        policy: SchedulerPolicy | None = None,
        metrics: AutomationMetrics | None = None,
    ) -> None:
        self._election = leader_election
        self._worker_id = worker_id or WorkerId.generate()
        self._flags = flags or SchedulerFeatureFlags()
        self._reconciler = reconciler
        self._reconcile_interval_seconds = reconcile_interval_seconds
        self._scheduler = scheduler
        self._dispatch_loop = dispatch_loop
        self._recovery_loop = recovery_loop
        self._dispatch_interval_seconds = dispatch_interval_seconds
        self._recovery_interval_seconds = recovery_interval_seconds
        self._policy = policy or SchedulerPolicy()
        self._metrics = metrics
        self._started = False
        self._reconcile_task: asyncio.Task | None = None
        self._stop_event = asyncio.Event()
        self._internal_jobs_registered = False
        self._scheduler_started = False
        self._was_leader = False
        self._last_reconciliation_at: datetime | None = None
        self._last_dispatch_at: datetime | None = None
        self._last_recovery_at: datetime | None = None

    # ------------------------------------------------------------------ #
    # leadership surface (S5a)                                          #
    # ------------------------------------------------------------------ #

    async def acquire(self) -> None:
        """Start leader election — ONLY if scheduler AND election flags are on.

        Disabled flags → documented no-op: the runtime stays constructed but
        inert (the scheduler is off; flip the env flag to enable, plan §15).
        When a reconciler is wired, the periodic reconciliation loop starts
        with the election. APScheduler bootstrap (internal jobs + start)
        happens on leadership acquisition inside the loop — a follower never
        starts the scheduler (scheduler-idle).
        """
        if not self._flags.scheduler_enabled or not self._flags.leader_election_enabled:
            return
        if self._election is None:
            raise RuntimeError("leader election enabled but no LeaderElection wired")
        await self._election.start()
        self._started = True
        self._was_leader = self.is_leader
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
        self._sync_leader_metrics()

    async def release(self) -> None:
        """Graceful shutdown: stop reconciliation, shutdown APScheduler, unlock.

        Idempotent. Order matters: the reconcile loop stops FIRST (no new
        registrations after leadership is gone), then the APScheduler is shut
        down with ``shutdown(wait=False)`` (in-flight fires abandoned; the next
        boot restores from the canonical table — idempotent), then the
        election releases the advisory lock explicitly. Claimed work is
        recoverable through S6 recovery — shutdown never waits for business
        work.
        """
        if self._reconcile_task is not None:
            self._stop_event.set()
            await asyncio.gather(self._reconcile_task, return_exceptions=True)
            self._reconcile_task = None
        if self._scheduler is not None and self._scheduler_started:
            try:
                self._scheduler.shutdown(wait=False)
            except Exception:
                logger.exception("scheduler_shutdown_failed worker_id=%s", self._worker_id.value)
            self._scheduler_started = False
        if self._election is not None:
            await self._election.stop()
        self._started = False
        self._was_leader = False
        if self._metrics is not None:
            self._metrics.set_gauge("scheduler_leader", 0.0)
            self._metrics.set_gauge("db_connection_state", 0.0)
        logger.info("scheduler_stopped worker_id=%s", self._worker_id.value)

    # ------------------------------------------------------------------ #
    # reconciliation (S5b)                                              #
    # ------------------------------------------------------------------ #

    async def reconcile_now(self) -> ReconcileResult | None:
        """One reconciliation pass — leadership + reconciliation-flag gated.

        Returns ``None`` when the scheduler is disabled, reconciliation is
        disabled, no reconciler is wired, or this worker is not the current
        leader (S2: never reconcile on a follower).
        """
        if (
            not self._flags.scheduler_enabled
            or not self._flags.reconciliation_enabled
            or self._reconciler is None
        ):
            return None
        if not self.is_leader:
            return None
        try:
            result = await self._reconciler.reconcile()
        except Exception:
            if self._metrics is not None:
                self._metrics.increment("reconciliation_failures_total")
            logger.exception("reconciliation_failed worker_id=%s", self._worker_id.value)
            return None
        self._record_reconcile(result)
        return result

    # ------------------------------------------------------------------ #
    # bounded dispatch / recovery cycles (S5c)                           #
    # ------------------------------------------------------------------ #

    async def dispatch_now(self) -> DispatchCycleResult | None:
        """One bounded dispatch cycle — leadership + scheduler-flag gated.

        Returns ``None`` when the scheduler is disabled, the dispatch loop is
        not wired, the ``execution_dispatch_enabled`` flag is off, or this
        worker is not the leader. The S6 claiming/execution dependency matrix
        is verified inside ``ExecutionDispatchLoop.run_once`` (a skipped cycle
        reports its ``skipped_reason``). A cycle-level failure is logged,
        counted (``dispatch_failures_total``) and swallowed — never raised
        into the APScheduler callback.
        """
        if not self._flags.scheduler_enabled or self._dispatch_loop is None:
            return None
        if not self._flags.execution_dispatch_enabled:
            return None
        if not self.is_leader:
            return None
        self._sync_leader_metrics()
        try:
            # Re-verify leadership at cycle time (S2) — never dispatch on a
            # stale in-memory flag; run_once re-checks is_leader internally.
            result = await self._dispatch_loop.run_once(is_leader=self.is_leader)
        except Exception:
            if self._metrics is not None:
                self._metrics.increment("dispatch_failures_total")
            logger.exception("dispatch_cycle_failed worker_id=%s", self._worker_id.value)
            return None
        if result.skipped_reason is None:
            self._last_dispatch_at = self._clock_now()
            if self._metrics is not None:
                self._metrics.set_gauge(
                    "last_success_timestamp", self._clock_now().timestamp()
                )
        return result

    async def recover_now(self) -> RecoveryCycleResult | None:
        """One bounded recovery cycle — leadership + scheduler-flag gated.

        Returns ``None`` when the scheduler is disabled, the recovery loop is
        not wired, the ``recovery_dispatch_enabled`` flag is off, or this
        worker is not the leader. The S6 ``automation.recovery`` flag is
        verified inside ``ExpiredClaimRecoveryLoop.run_once``. Cycle-level
        failures are logged, counted (``recovery_failures_total``) and
        swallowed.
        """
        if not self._flags.scheduler_enabled or self._recovery_loop is None:
            return None
        if not self._flags.recovery_dispatch_enabled:
            return None
        if not self.is_leader:
            return None
        self._sync_leader_metrics()
        try:
            # Re-verify leadership at cycle time (S2) — never recover on a
            # stale in-memory flag; run_once re-checks is_leader internally.
            result = await self._recovery_loop.run_once(is_leader=self.is_leader)
        except Exception:
            if self._metrics is not None:
                self._metrics.increment("recovery_failures_total")
            logger.exception("recovery_cycle_failed worker_id=%s", self._worker_id.value)
            return None
        if result.skipped_reason is None:
            self._last_recovery_at = self._clock_now()
            if self._metrics is not None:
                self._metrics.set_gauge(
                    "last_success_timestamp", self._clock_now().timestamp()
                )
        return result

    async def _dispatch_tick(self) -> None:
        """APScheduler internal job — one bounded dispatch cycle; never raises.

        A callback failure must never crash the APScheduler thread/process
        (S5c requirement) — ``dispatch_now`` already swallows cycle failures;
        this wrapper is the absolute backstop.
        """
        try:
            await self.dispatch_now()
        except Exception:
            if self._metrics is not None:
                self._metrics.increment("dispatch_failures_total")
            logger.exception("dispatch_tick_failed worker_id=%s", self._worker_id.value)

    async def _recovery_tick(self) -> None:
        """APScheduler internal job — one bounded recovery cycle; never raises."""
        try:
            await self.recover_now()
        except Exception:
            if self._metrics is not None:
                self._metrics.increment("recovery_failures_total")
            logger.exception("recovery_tick_failed worker_id=%s", self._worker_id.value)

    # ------------------------------------------------------------------ #
    # health (plan §17.3 subset — NO public endpoint)                    #
    # ------------------------------------------------------------------ #

    def health_snapshot(self) -> SchedulerHealthSnapshot:
        """Org-less scheduler health record (counts/booleans only, I28)."""
        snap = self.observe()
        registered = 0
        if self._scheduler is not None:
            try:
                registered = len(self._scheduler.get_jobs())
            except Exception:
                registered = 0
        return SchedulerHealthSnapshot(
            scheduler_enabled=self._flags.scheduler_enabled,
            leader_election_enabled=self._flags.leader_election_enabled,
            execution_dispatch_enabled=self._flags.execution_dispatch_enabled,
            recovery_dispatch_enabled=self._flags.recovery_dispatch_enabled,
            runtime_started=self._started,
            leadership_state=snap.state.value if snap is not None else None,
            is_leader=self.is_leader,
            leadership_acquired_at=snap.leadership_acquired_at if snap is not None else None,
            last_leadership_check_at=snap.last_leadership_check_at if snap is not None else None,
            leadership_loss_count=snap.leadership_loss_count if snap is not None else 0,
            db_lock_healthy=bool(snap.db_connectivity) if snap is not None else False,
            registered_jobs=registered,
            last_reconciliation_at=self._last_reconciliation_at,
            last_dispatch_at=self._last_dispatch_at,
            last_recovery_at=self._last_recovery_at,
        )

    # ------------------------------------------------------------------ #
    # internal loop (S5b) + APScheduler bootstrap (S5c)                  #
    # ------------------------------------------------------------------ #

    async def _reconcile_loop(self) -> None:
        """Bounded periodic reconciliation while leader (freeze I21a restore).

        Reconciles on every iteration while this worker is the leader — the
        first leader-observed iteration IS the leadership-acquisition pass
        (I21a restore), subsequent iterations are the periodic convergence
        passes (every ``reconcile_interval_seconds``). The first leader
        iteration also bootstraps the APScheduler (internal jobs + start,
        idempotent). A reconcile failure is swallowed (never kills the loop);
        leadership loss skips passes until re-acquisition.
        """
        while not self._stop_event.is_set():
            if self.is_leader:
                self._bootstrap_leader_jobs()
                await self._safe_reconcile()
            self._sync_leader_metrics()
            try:
                await asyncio.wait_for(
                    self._stop_event.wait(), timeout=self._reconcile_interval_seconds
                )
            except asyncio.TimeoutError:
                pass

    def _bootstrap_leader_jobs(self) -> None:
        """Idempotent leadership bootstrap: register internal jobs, start APScheduler.

        Runs inside the leadership-gated loop; never raises (a failure is
        logged and retried on the next iteration). Non-leader workers never
        reach it → scheduler-idle.
        """
        if self._scheduler is None:
            return
        if not self._internal_jobs_registered:
            try:
                self._register_internal_jobs()
            except Exception:
                logger.exception(
                    "internal_job_registration_failed worker_id=%s", self._worker_id.value
                )
                return  # retried next loop iteration
            self._internal_jobs_registered = True
        if not self._scheduler_started:
            try:
                self._scheduler.start()
                self._scheduler_started = True
                logger.info("scheduler_started worker_id=%s", self._worker_id.value)
            except Exception:
                logger.exception("scheduler_start_failed worker_id=%s", self._worker_id.value)

    def _register_internal_jobs(self) -> None:
        """Register the S5c internal jobs (dispatch + recovery) — ONE driver each.

        Idempotent by construction (guarded by ``_internal_jobs_registered``;
        APScheduler would reject duplicate ids anyway). Policy (M8): UTC,
        coalesce=True (missed ticks collapse to ONE catch-up run — never a
        burst replay), max_instances=1 (no self-overlap), misfire grace 300 s
        (plan §9). Job ids live OUTSIDE the reconciler's local-job namespace.
        """
        if self._scheduler is None:
            return
        if self._dispatch_loop is not None and self._flags.execution_dispatch_enabled:
            self._scheduler.add_job(
                self._dispatch_tick,
                IntervalTrigger(
                    seconds=int(self._dispatch_interval_seconds),
                    timezone=self._policy.timezone,
                ),
                id=INTERNAL_JOB_ID_DISPATCH,
                name="execution-dispatch",
                misfire_grace_time=self._policy.misfire_grace_time,
                coalesce=self._policy.coalesce,
                max_instances=self._policy.max_instances,
            )
        if self._recovery_loop is not None and self._flags.recovery_dispatch_enabled:
            self._scheduler.add_job(
                self._recovery_tick,
                IntervalTrigger(
                    seconds=int(self._recovery_interval_seconds),
                    timezone=self._policy.timezone,
                ),
                id=INTERNAL_JOB_ID_RECOVERY,
                name="expired-claim-recovery",
                misfire_grace_time=self._policy.misfire_grace_time,
                coalesce=self._policy.coalesce,
                max_instances=self._policy.max_instances,
            )

    async def _safe_reconcile(self) -> None:
        if self._reconciler is None or not self._flags.reconciliation_enabled:
            return
        try:
            result = await self._reconciler.reconcile()
        except Exception:
            # Reconciliation must never take the leadership loop down; a
            # failed pass is retried on the next interval.
            if self._metrics is not None:
                self._metrics.increment("reconciliation_failures_total")
            logger.exception("reconciliation_failed worker_id=%s", self._worker_id.value)
            return
        self._record_reconcile(result)

    def _record_reconcile(self, result: ReconcileResult) -> None:
        """Shared reconcile bookkeeping: timestamp + metrics + structured log."""
        self._last_reconciliation_at = self._clock_now()
        if self._metrics is not None:
            self._metrics.increment("reconciliation_total")
        logger.info(
            "reconciliation_completed added=%s updated=%s removed=%s rejected=%s "
            "skipped=%s active_total=%s worker_id=%s",
            result.added,
            result.updated,
            result.removed,
            result.rejected,
            result.skipped,
            result.active_system_total,
            self._worker_id.value,
        )

    def _sync_leader_metrics(self) -> None:
        """Reflect leadership transitions + connection state in metrics (org-less)."""
        if self._metrics is None:
            return
        leader = self.is_leader
        if leader != self._was_leader:
            self._was_leader = leader
            if leader:
                self._metrics.increment("leadership_acquired_total")
            else:
                self._metrics.increment("leadership_lost_total")
                snap = self.observe()
                if snap is not None and snap.state is LeadershipState.DEGRADED:
                    self._metrics.increment("election_failures_total")
        self._metrics.set_gauge("scheduler_leader", 1.0 if leader else 0.0)
        snap = self.observe()
        if snap is not None:
            self._metrics.set_gauge("db_connection_state", 1.0 if snap.db_connectivity else 0.0)
        if self._scheduler is not None:
            try:
                self._metrics.set_gauge("registered_jobs", float(len(self._scheduler.get_jobs())))
            except Exception:
                pass

    def _clock_now(self) -> datetime:
        return datetime.now(timezone.utc)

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
