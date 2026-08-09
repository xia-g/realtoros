"""B5 ND4 — Notification delivery runtime: flags, dependency matrix, bounded loops.

The delivery runtime drives ``NotificationDeliveryService`` (ND2/ND3) from the
scheduler layer — mirror of the S5c ``AutomationSchedulerRuntime`` pattern
(``scheduler.py``) and the P6b hard-dependency matrix convention
(``system_schedules.py``):

1. **``NotificationDeliveryRuntimeFlags`` + dependency matrix** — the delivery
   worker is NOT a standalone feature: it only runs when the whole S5 scheduler
   stack (scheduler + leader election + reconciliation) AND the delivery domain
   flags (delivery + claiming + recovery, the ``NOTIFICATION_DELIVERY_*``
   settings) are on. Partial enablement is impossible by declaration:
   ``evaluate_notification_delivery_dependencies`` reports the missing env-var
   names, and the runtime exposes ``matrix`` for the wiring/observability
   decision (no silent "delivery enabled but nothing ever fires" state).

2. **``NotificationDeliveryDispatchLoop`` / ``NotificationDeliveryRecoveryLoop``**
   — bounded cycles, one ``run_once`` = one batch (no endless loop, no sleep),
   leadership re-verified at cycle time (S2: never dispatch on a stale
   in-memory flag), gated by the delivery/claiming/recovery flags with an
   EXPLICIT ``skipped_reason`` (disabled is a declared no-op, never a silent
   drop). ``dispatch_now`` → ``execute_due_notifications(batch)``;
   ``recover_now`` → ``recover_expired(batch)``. The loops NEVER call a
   provider directly and NEVER emit events themselves — they delegate to the
   service, which owns the provider boundary (ND3) and the outbox events (ND4,
   Transaction B).

3. **``NotificationDeliveryRuntime``** — leader-gated facade, constructible
   WITHOUT starting (production wiring, tests, disabled deployments): a
   follower is a no-op (every cycle re-verifies ``is_leader``), and with the
   flags off the runtime stays inert. ``acquire()`` starts the (shared) leader
   election when scheduler + election flags are on; on leadership the internal
   APScheduler jobs (``automation:internal:notification_delivery_*``, outside
   the reconciler's local-job namespace) are bootstrapped idempotently —
   bounded cadence, coalesce=True, max_instances=1, misfire grace 300 s
   (M8). ``_dispatch_tick`` / ``_recovery_tick`` are the absolute backstops: a
   callback failure is logged + counted and NEVER raises into the APScheduler
   loop/thread.

Logging rule (S6 regression guard): every log call uses ONLY ``%s`` message
args — never arbitrary keyword arguments.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import StrEnum
from typing import TYPE_CHECKING

from apscheduler.triggers.interval import IntervalTrigger

from backend.services.automation.leadership import LeaderElection, WorkerId
from backend.services.automation.notification_delivery_service import (
    DeliveryExecutionResult,
    DeliveryRecoveryResult,
    NotificationDeliveryService,
)
from backend.services.automation.observability import AutomationMetrics
from backend.services.automation.ports import Clock, UTCClock
from backend.services.automation.reconciliation import SchedulerPolicy

if TYPE_CHECKING:
    from backend.services.automation.reconciliation import JobScheduler

logger = logging.getLogger("automation.notification_delivery_runtime")

#: APScheduler internal-job ids — OUTSIDE the reconciler's local-job namespace
#: (``automation:schedule:system:``), so reconciliation never touches them, and
#: distinct from the S5c internal jobs (``automation:internal:dispatch`` /
#: ``automation:internal:recovery``).
INTERNAL_JOB_ID_DELIVERY_DISPATCH = "automation:internal:notification_delivery_dispatch"
INTERNAL_JOB_ID_DELIVERY_RECOVERY = "automation:internal:notification_delivery_recovery"

#: Hard dependency (attr, env-var) pairs of the ND4 matrix — every one must be
#: ON for the delivery runtime to do anything (no partial enablement).
_HARD_DEPS: tuple[tuple[str, str], ...] = (
    ("scheduler_enabled", "AUTOMATION_SCHEDULER_ENABLED"),
    ("leader_election_enabled", "AUTOMATION_SCHEDULER_LEADER_ELECTION_ENABLED"),
    ("reconciliation_enabled", "AUTOMATION_SCHEDULER_RECONCILIATION_ENABLED"),
    ("delivery_enabled", "NOTIFICATION_DELIVERY_ENABLED"),
    ("claiming_enabled", "NOTIFICATION_DELIVERY_CLAIMING_ENABLED"),
    ("recovery_enabled", "NOTIFICATION_DELIVERY_RECOVERY_ENABLED"),
)


# --------------------------------------------------------------------------- #
# Flags + dependency matrix (plan §15 / ND1 §10)                                #
# --------------------------------------------------------------------------- #


@dataclass(frozen=True, slots=True)
class NotificationDeliveryRuntimeFlags:
    """Every setting gating the notification delivery runtime (ND4 matrix).

    Attribute names follow the S5c/P6b convention; the env vars are the
    ``AUTOMATION_*`` / ``NOTIFICATION_DELIVERY_*`` settings in config.py:

    - ``scheduler_enabled``       — AUTOMATION_SCHEDULER_ENABLED (S5)
    - ``leader_election_enabled`` — AUTOMATION_SCHEDULER_LEADER_ELECTION_ENABLED (S5a)
    - ``reconciliation_enabled``  — AUTOMATION_SCHEDULER_RECONCILIATION_ENABLED (S5b)
    - ``delivery_enabled``        — NOTIFICATION_DELIVERY_ENABLED (ND1 §10 umbrella)
    - ``claiming_enabled``        — NOTIFICATION_DELIVERY_CLAIMING_ENABLED (ND1 §10)
    - ``recovery_enabled``        — NOTIFICATION_DELIVERY_RECOVERY_ENABLED (ND1 §10)

    All default False (rollback = disable; removal after G6/G7).
    """

    scheduler_enabled: bool = False
    leader_election_enabled: bool = False
    reconciliation_enabled: bool = True
    delivery_enabled: bool = False
    claiming_enabled: bool = False
    recovery_enabled: bool = False


@dataclass(frozen=True, slots=True)
class NotificationDeliveryDependencyMatrix:
    """Evaluated ND4 hard dependency matrix for the delivery runtime.

    - ``ok`` — False when ANY hard dependency is missing. The wiring only
      activates the runtime (internal APScheduler jobs, dispatch/recovery
      cycles) when ``ok`` is True: partial enablement (delivery flag on
      without the S5 scheduler stack) never silently "starts" a worker that
      cannot run.
    - ``missing`` — the env-var names of the unsatisfied hard dependencies, so
      an operator sees exactly what to enable.
    """

    ok: bool
    missing: tuple[str, ...]


def evaluate_notification_delivery_dependencies(
    flags: NotificationDeliveryRuntimeFlags,
) -> NotificationDeliveryDependencyMatrix:
    """Evaluate the ND4 hard dependency matrix."""
    missing = tuple(env for attr, env in _HARD_DEPS if not getattr(flags, attr))
    return NotificationDeliveryDependencyMatrix(ok=not missing, missing=missing)


# --------------------------------------------------------------------------- #
# Bounded dispatch cycle                                                       #
# --------------------------------------------------------------------------- #


class NotificationDeliveryDispatchSkipReason(StrEnum):
    """Why a dispatch cycle did nothing (no claims, no sends)."""

    NOT_LEADER = "not_leader"
    DELIVERY_DISABLED = "delivery_disabled"
    CLAIMING_DISABLED = "claiming_disabled"


@dataclass(frozen=True, slots=True)
class NotificationDeliveryDispatchCycle:
    """Immutable report of ONE bounded delivery dispatch cycle.

    Mirrors the service's ``DeliveryExecutionResult`` buckets; ``skipped_reason``
    is set when the cycle did nothing by policy (leader/flag gate), so a
    disabled cycle is an EXPLICIT empty result — never a silent drop.
    """

    claimed: int = 0
    sent: int = 0
    retryable_failed: int = 0
    permanently_failed: int = 0
    skipped: int = 0
    cas_lost: int = 0
    not_wired: bool = False
    skipped_reason: NotificationDeliveryDispatchSkipReason | None = None

    @property
    def executed(self) -> int:
        """Claims that reached a terminal decision (sent/failed/skipped)."""
        return self.sent + self.retryable_failed + self.permanently_failed + self.skipped

    @classmethod
    def from_execution(cls, result: DeliveryExecutionResult) -> "NotificationDeliveryDispatchCycle":
        return cls(
            claimed=result.claimed,
            sent=result.sent,
            retryable_failed=result.retryable_failed,
            permanently_failed=result.permanently_failed,
            skipped=result.skipped,
            cas_lost=result.cas_lost,
            not_wired=result.not_wired,
        )


class NotificationDeliveryDispatchLoop:
    """One bounded delivery dispatch cycle — claim a batch, send, stop.

    Invariants (freeze S1/S2, ND1 §2/I23):
    - leadership is verified by the caller and re-verified here (``is_leader``
      param) — never dispatch on a stale in-memory flag;
    - the ND dependency matrix is verified BEFORE claiming: both
      ``delivery_enabled`` AND ``claiming_enabled`` must be on;
    - the claim COMMITS inside ``claim_due`` (lease, not tx, protects the
      work); provider sends run OUTSIDE any transaction (the service owns the
      ND3 boundary — this loop NEVER calls a provider directly);
    - execution is bounded by ``batch_size`` — one ``run_once`` = one batch,
      no endless loop, no sleep;
    - the service reports per-item outcomes; a lost ack CAS is counted
      ``cas_lost`` and left to the recovery worker — never an error.
    """

    def __init__(
        self,
        *,
        delivery_service: NotificationDeliveryService,
        batch_size: int = 50,
        lease_seconds: int = 300,
        worker_id: str = "worker:notification-delivery",
        clock: Clock | None = None,
        metrics: AutomationMetrics | None = None,
    ) -> None:
        self._delivery = delivery_service
        self._batch_size = max(1, int(batch_size))
        self._lease_seconds = max(1, int(lease_seconds))
        self._worker_id = worker_id
        self._clock = clock or UTCClock()
        self._metrics = metrics

    @property
    def enabled(self) -> bool:
        """ND dependency matrix: delivery AND claiming must both be on."""
        return bool(self._delivery.delivery_enabled and self._delivery.claiming_enabled)

    async def run_once(self, *, is_leader: bool) -> NotificationDeliveryDispatchCycle:
        """One bounded cycle. Raises ONLY for cycle-level infra failures."""
        if not is_leader:
            return NotificationDeliveryDispatchCycle(
                skipped_reason=NotificationDeliveryDispatchSkipReason.NOT_LEADER
            )
        if not self._delivery.delivery_enabled:
            return NotificationDeliveryDispatchCycle(
                skipped_reason=NotificationDeliveryDispatchSkipReason.DELIVERY_DISABLED
            )
        if not self._delivery.claiming_enabled:
            return NotificationDeliveryDispatchCycle(
                skipped_reason=NotificationDeliveryDispatchSkipReason.CLAIMING_DISABLED
            )

        result = await self._delivery.execute_due_notifications(
            self._batch_size,
            self._worker_id,
            lease_seconds=self._lease_seconds,
        )
        cycle = NotificationDeliveryDispatchCycle.from_execution(result)
        if self._metrics is not None:
            self._metrics.increment("notification_delivery_dispatch_cycles_total")
        logger.info(
            "notification_delivery_dispatch_cycle claimed=%s sent=%s retryable_failed=%s "
            "permanently_failed=%s skipped=%s cas_lost=%s not_wired=%s worker_id=%s",
            cycle.claimed,
            cycle.sent,
            cycle.retryable_failed,
            cycle.permanently_failed,
            cycle.skipped,
            cycle.cas_lost,
            cycle.not_wired,
            self._worker_id,
        )
        return cycle


# --------------------------------------------------------------------------- #
# Bounded recovery cycle                                                       #
# --------------------------------------------------------------------------- #


class NotificationDeliveryRecoverySkipReason(StrEnum):
    """Why a recovery cycle did nothing."""

    NOT_LEADER = "not_leader"
    RECOVERY_DISABLED = "recovery_disabled"


@dataclass(frozen=True, slots=True)
class NotificationDeliveryRecoveryCycle:
    """Immutable report of ONE bounded delivery recovery cycle."""

    scanned: int = 0
    recovered: int = 0
    permanently_failed: int = 0
    skipped: int = 0
    skipped_reason: NotificationDeliveryRecoverySkipReason | None = None

    @classmethod
    def from_recovery(cls, result: DeliveryRecoveryResult) -> "NotificationDeliveryRecoveryCycle":
        return cls(
            scanned=result.scanned,
            recovered=result.recovered,
            permanently_failed=result.permanently_failed,
            skipped=result.skipped,
        )


class NotificationDeliveryRecoveryLoop:
    """One bounded recovery cycle — expired delivery leases back to the queue.

    Leader-gated (S5c): only the leader runs recovery. Gated by
    ``recovery_enabled`` (ND1 §10). Bounded by ``batch_size`` — one
    ``run_once`` = one batch. NEVER executes recovered work inline: recovered
    rows become eligible for the next dispatch cycle (S8 semantics) and the
    provider is NEVER called from recovery.
    """

    def __init__(
        self,
        *,
        delivery_service: NotificationDeliveryService,
        batch_size: int = 50,
        worker_id: str = "worker:notification-delivery:recovery",
        clock: Clock | None = None,
        metrics: AutomationMetrics | None = None,
    ) -> None:
        self._delivery = delivery_service
        self._batch_size = max(1, int(batch_size))
        self._worker_id = worker_id
        self._clock = clock or UTCClock()
        self._metrics = metrics

    @property
    def enabled(self) -> bool:
        """ND1 §10 ``recovery_enabled`` — OFF ⇒ the cycle is an explicit no-op."""
        return bool(self._delivery.recovery_enabled)

    async def run_once(self, *, is_leader: bool) -> NotificationDeliveryRecoveryCycle:
        """One bounded cycle. Raises ONLY for cycle-level infra failures."""
        if not is_leader:
            return NotificationDeliveryRecoveryCycle(
                skipped_reason=NotificationDeliveryRecoverySkipReason.NOT_LEADER
            )
        if not self._delivery.recovery_enabled:
            return NotificationDeliveryRecoveryCycle(
                skipped_reason=NotificationDeliveryRecoverySkipReason.RECOVERY_DISABLED
            )

        result = await self._delivery.recover_expired(
            self._batch_size, recovery_worker_id=self._worker_id
        )
        cycle = NotificationDeliveryRecoveryCycle.from_recovery(result)
        if self._metrics is not None:
            self._metrics.increment("notification_delivery_recovery_cycles_total")
        logger.info(
            "notification_delivery_recovery_cycle scanned=%s recovered=%s "
            "permanently_failed=%s skipped=%s worker_id=%s",
            cycle.scanned,
            cycle.recovered,
            cycle.permanently_failed,
            cycle.skipped,
            self._worker_id,
        )
        return cycle


# --------------------------------------------------------------------------- #
# Runtime facade (leader-gated; APScheduler backstops)                          #
# --------------------------------------------------------------------------- #


class NotificationDeliveryRuntime:
    """Leader-gated delivery runtime facade (ND4).

    Constructed without side effects; nothing starts until ``acquire()`` is
    called with scheduler + election flags enabled. A follower is inert (every
    cycle re-verifies ``is_leader`` — S2). When an APScheduler
    (``scheduler``) is wired, leadership acquisition bootstraps the internal
    jobs (``automation:internal:notification_delivery_dispatch`` /
    ``..._recovery``) and starts it; without one, the runtime only exposes the
    manual ``dispatch_now()`` / ``recover_now()`` cycles (tests, ops).
    """

    def __init__(
        self,
        *,
        leader_election: LeaderElection | None = None,
        worker_id: WorkerId | None = None,
        flags: NotificationDeliveryRuntimeFlags | None = None,
        dispatch_loop: NotificationDeliveryDispatchLoop | None = None,
        recovery_loop: NotificationDeliveryRecoveryLoop | None = None,
        scheduler: JobScheduler | None = None,
        dispatch_interval_seconds: float = 15.0,
        recovery_interval_seconds: float = 60.0,
        leader_interval_seconds: float = 30.0,
        policy: SchedulerPolicy | None = None,
        metrics: AutomationMetrics | None = None,
    ) -> None:
        self._election = leader_election
        self._worker_id = worker_id or WorkerId.generate()
        self._flags = flags or NotificationDeliveryRuntimeFlags()
        self._dispatch_loop = dispatch_loop
        self._recovery_loop = recovery_loop
        self._scheduler = scheduler
        self._dispatch_interval_seconds = dispatch_interval_seconds
        self._recovery_interval_seconds = recovery_interval_seconds
        self._leader_interval_seconds = leader_interval_seconds
        self._policy = policy or SchedulerPolicy()
        self._metrics = metrics
        self._started = False
        self._leader_task: asyncio.Task | None = None
        self._stop_event = asyncio.Event()
        self._internal_jobs_registered = False
        self._scheduler_started = False
        self._was_leader = False
        self._last_dispatch_at: datetime | None = None
        self._last_recovery_at: datetime | None = None

    # ------------------------------------------------------------------ #
    # leadership surface                                                  #
    # ------------------------------------------------------------------ #

    async def acquire(self) -> None:
        """Start leader election — ONLY if scheduler AND election flags are on.

        Disabled flags → documented no-op: the runtime stays constructed but
        inert. The election instance is SHARED with the S5c scheduler runtime
        (one leader per automation domain); ``LeaderElection.start`` is
        idempotent, so both runtimes may call it. The leadership loop
        bootstraps the internal APScheduler jobs on acquisition — a follower
        never starts the scheduler.
        """
        if not self._flags.scheduler_enabled or not self._flags.leader_election_enabled:
            return
        if self._election is None:
            raise RuntimeError("leader election enabled but no LeaderElection wired")
        await self._election.start()
        self._started = True
        self._was_leader = self.is_leader
        self._stop_event = asyncio.Event()
        self._leader_task = asyncio.create_task(
            self._leader_loop(), name="realtoros-notification-delivery-leader"
        )

    async def release(self) -> None:
        """Graceful shutdown: stop the leadership loop, shutdown APScheduler,
        stop the (shared) election. Idempotent. Claimed delivery work is
        recoverable through the recovery cycle — shutdown never waits for
        business work.
        """
        if self._leader_task is not None:
            self._stop_event.set()
            await asyncio.gather(self._leader_task, return_exceptions=True)
            self._leader_task = None
        if self._scheduler is not None and self._scheduler_started:
            try:
                self._scheduler.shutdown(wait=False)
            except Exception:
                logger.exception(
                    "notification_delivery_scheduler_shutdown_failed worker_id=%s",
                    self._worker_id.value,
                )
            self._scheduler_started = False
        if self._election is not None:
            await self._election.stop()
        self._started = False
        self._was_leader = False
        if self._metrics is not None:
            self._metrics.set_gauge("notification_delivery_leader", 0.0)
        logger.info(
            "notification_delivery_runtime_stopped worker_id=%s",
            self._worker_id.value,
        )

    # ------------------------------------------------------------------ #
    # bounded dispatch / recovery cycles (leader + flag gated)            #
    # ------------------------------------------------------------------ #

    async def dispatch_now(self) -> NotificationDeliveryDispatchCycle | None:
        """One bounded delivery dispatch cycle — leadership + scheduler-flag gated.

        Returns ``None`` when the scheduler is disabled, the dispatch loop is
        not wired, or this worker is not the leader. The ND delivery/claiming
        dependency matrix is verified inside ``NotificationDeliveryDispatchLoop``
        (a skipped cycle reports its ``skipped_reason`` — explicit empty when
        disabled). A cycle-level failure is logged, counted
        (``notification_delivery_dispatch_failures_total``) and swallowed —
        never raised into the APScheduler callback.
        """
        if not self._flags.scheduler_enabled or self._dispatch_loop is None:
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
                self._metrics.increment("notification_delivery_dispatch_failures_total")
            logger.exception(
                "notification_delivery_dispatch_cycle_failed worker_id=%s",
                self._worker_id.value,
            )
            return None
        if result.skipped_reason is None:
            self._last_dispatch_at = self._clock_now()
        return result

    async def recover_now(self) -> NotificationDeliveryRecoveryCycle | None:
        """One bounded delivery recovery cycle — leadership + flag gated.

        Returns ``None`` when the scheduler is disabled, the recovery loop is
        not wired, or this worker is not the leader. The ND ``recovery_enabled``
        flag is verified inside ``NotificationDeliveryRecoveryLoop``. Cycle-level
        failures are logged, counted and swallowed.
        """
        if not self._flags.scheduler_enabled or self._recovery_loop is None:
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
                self._metrics.increment("notification_delivery_recovery_failures_total")
            logger.exception(
                "notification_delivery_recovery_cycle_failed worker_id=%s",
                self._worker_id.value,
            )
            return None
        if result.skipped_reason is None:
            self._last_recovery_at = self._clock_now()
        return result

    async def _dispatch_tick(self) -> None:
        """APScheduler internal job — one bounded dispatch cycle; never raises.

        A callback failure must never crash the APScheduler thread/loop —
        ``dispatch_now`` already swallows cycle failures; this wrapper is the
        absolute backstop.
        """
        try:
            await self.dispatch_now()
        except Exception:
            if self._metrics is not None:
                self._metrics.increment("notification_delivery_dispatch_failures_total")
            logger.exception(
                "notification_delivery_dispatch_tick_failed worker_id=%s",
                self._worker_id.value,
            )

    async def _recovery_tick(self) -> None:
        """APScheduler internal job — one bounded recovery cycle; never raises."""
        try:
            await self.recover_now()
        except Exception:
            if self._metrics is not None:
                self._metrics.increment("notification_delivery_recovery_failures_total")
            logger.exception(
                "notification_delivery_recovery_tick_failed worker_id=%s",
                self._worker_id.value,
            )

    # ------------------------------------------------------------------ #
    # internal loop + APScheduler bootstrap                               #
    # ------------------------------------------------------------------ #

    async def _leader_loop(self) -> None:
        """Bounded leadership loop: bootstrap internal jobs while leader.

        The first leader-observed iteration is the leadership-acquisition pass
        (I21a restore semantics); subsequent iterations keep the internal jobs
        bootstrapped (idempotent) and the leader metrics synced. Leadership
        loss skips passes until re-acquisition.
        """
        while not self._stop_event.is_set():
            if self.is_leader:
                self._bootstrap_leader_jobs()
            self._sync_leader_metrics()
            try:
                await asyncio.wait_for(
                    self._stop_event.wait(), timeout=self._leader_interval_seconds
                )
            except asyncio.TimeoutError:
                pass

    def _bootstrap_leader_jobs(self) -> None:
        """Idempotent leadership bootstrap: register internal jobs, start APScheduler.

        Never raises (a failure is logged and retried on the next iteration).
        Non-leader workers never reach it → scheduler-idle.
        """
        if self._scheduler is None:
            return
        if not self._internal_jobs_registered:
            try:
                self._register_internal_jobs()
            except Exception:
                logger.exception(
                    "notification_delivery_internal_job_registration_failed worker_id=%s",
                    self._worker_id.value,
                )
                return  # retried next loop iteration
            self._internal_jobs_registered = True
        if not self._scheduler_started:
            try:
                self._scheduler.start()
                self._scheduler_started = True
                logger.info(
                    "notification_delivery_scheduler_started worker_id=%s",
                    self._worker_id.value,
                )
            except Exception:
                logger.exception(
                    "notification_delivery_scheduler_start_failed worker_id=%s",
                    self._worker_id.value,
                )

    def _register_internal_jobs(self) -> None:
        """Register the ND4 internal jobs (delivery dispatch + recovery).

        Idempotent by construction (guarded by ``_internal_jobs_registered``).
        Policy (M8): UTC, coalesce=True (missed ticks collapse to ONE catch-up
        run — never a burst replay), max_instances=1 (no self-overlap),
        misfire grace 300 s (plan §9). Job ids live OUTSIDE the reconciler's
        local-job namespace and are distinct from the S5c internal jobs. A job
        is registered ONLY when its loop is wired AND enabled (the dependency
        matrix holds — no silent "registered but disabled" state).
        """
        if self._scheduler is None:
            return
        if self._dispatch_loop is not None and self._dispatch_loop.enabled:
            self._scheduler.add_job(
                self._dispatch_tick,
                IntervalTrigger(
                    seconds=int(self._dispatch_interval_seconds),
                    timezone=self._policy.timezone,
                ),
                id=INTERNAL_JOB_ID_DELIVERY_DISPATCH,
                name="notification-delivery-dispatch",
                misfire_grace_time=self._policy.misfire_grace_time,
                coalesce=self._policy.coalesce,
                max_instances=self._policy.max_instances,
            )
        if self._recovery_loop is not None and self._recovery_loop.enabled:
            self._scheduler.add_job(
                self._recovery_tick,
                IntervalTrigger(
                    seconds=int(self._recovery_interval_seconds),
                    timezone=self._policy.timezone,
                ),
                id=INTERNAL_JOB_ID_DELIVERY_RECOVERY,
                name="notification-delivery-recovery",
                misfire_grace_time=self._policy.misfire_grace_time,
                coalesce=self._policy.coalesce,
                max_instances=self._policy.max_instances,
            )

    def _sync_leader_metrics(self) -> None:
        """Reflect leadership transitions in metrics (org-less)."""
        if self._metrics is None:
            return
        leader = self.is_leader
        if leader != self._was_leader:
            self._was_leader = leader
            if leader:
                self._metrics.increment("notification_delivery_leadership_acquired_total")
            else:
                self._metrics.increment("notification_delivery_leadership_lost_total")
        self._metrics.set_gauge("notification_delivery_leader", 1.0 if leader else 0.0)

    def _clock_now(self) -> datetime:
        return datetime.now(timezone.utc)

    # ------------------------------------------------------------------ #
    # read-only state                                                     #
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
    def flags(self) -> NotificationDeliveryRuntimeFlags:
        return self._flags

    @property
    def matrix(self) -> NotificationDeliveryDependencyMatrix:
        """The evaluated hard dependency matrix (ND4)."""
        return evaluate_notification_delivery_dependencies(self._flags)

    @property
    def last_dispatch_at(self) -> datetime | None:
        return self._last_dispatch_at

    @property
    def last_recovery_at(self) -> datetime | None:
        return self._last_recovery_at
