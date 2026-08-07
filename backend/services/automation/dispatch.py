"""S5c scheduler dispatch — generic schedule-fire dispatch + bounded execution/recovery loops.

Three components, one module (all stdlib + automation ports only):

1. **``ScheduleFireDispatcher``** — the generic dispatch callback wired into
   ``SCHEDULE_HANDLER_REGISTRY`` (reconciliation.py) under the canonical
   handler name (``dispatch``). On a schedule fire it ONLY persists the due
   occurrence durably through the S6 execution service (``create_attempt``,
   idempotent on UNIQUE(job_key, attempt), ID2) — it NEVER claims or executes
   inline (callbacks are short; business logic is explicitly out of scope for
   S5c). The bounded, leader-gated ``ExecutionDispatchLoop`` owns claiming and
   execution.

   Occurrence key (plan §8): ``schedule:{schedule_key}:{scheduled_for}`` with
   the timestamp in compact UTC form (``%Y%m%dT%H%M%SZ`` — charset-safe for
   ``IdempotencyKey``). The anchor is the persisted ``next_run_at`` when the
   canonical row carries one (deterministic, idempotent across duplicate
   callback — the S5c contract), else the fire time from the injected clock.
   After the occurrence is durably persisted, the dispatcher ALSO advances the
   persisted anchor (M8 recompute, plan §9): ``next_run_at = max(persisted
   next_run_at, now) + interval`` — so the NEXT fire is a NEW occurrence key
   instead of collapsing onto this window. Duplicate callbacks for the same
   window still dedup (ID2) and the anchor advance is a CAS that only one of
   them wins (the loser sees ``ConcurrencyConflict`` and moves on).

2. **``ExecutionDispatchLoop``** — ONE bounded dispatch cycle (the frozen S1/S2
   layers: leadership ≠ claiming ≠ idempotency). ``run_once(is_leader=...)``:
   verify process leader → verify the S6 dependency matrix (claiming AND
   execution flags) → ``claim_due`` (durable batch, SKIP LOCKED) → execute a
   BOUNDED number of claims through ``execute_claimed_work`` (handler runs
   outside any claim transaction; one slow item never holds DB claim locks;
   per-item errors are isolated — a failing item is counted and skipped, never
   aborts the cycle). No endless loop, no sleep inside the callback: one
   ``run_once`` call = one batch. The caller (runtime / APScheduler) decides
   cadence.

3. **``ExpiredClaimRecoveryLoop``** — ONE bounded recovery cycle:
   ``run_once(is_leader=...)``: leader check + ``automation.recovery`` flag →
   ``recover_expired_claims(batch, worker_id)``. Recovery NEVER runs recovered
   work inline — it returns expired leases to the retry queue (attempt+1,
   R1 backoff) or ABANDONED + DLQ (S8); the recovered rows become eligible for
   the next dispatch cycle.

Metrics (plan §17.2 — NO org labels, I28): the loops record
``dispatch_cycles_total`` / ``recovery_cycles_total`` and increment
``dispatch_failures_total`` / ``recovery_failures_total`` on per-item/cycle
errors; the S6 services already count claimed/succeeded/failed items.

Logging rule (S6 regression guard): every log call uses ONLY ``%s`` message
args — never arbitrary keyword arguments (``logging`` raises TypeError on
unknown kwargs; the AST test in test_scheduler_dispatch.py pins this).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import StrEnum

from backend.services.automation.domain.execution import (
    ExecutionOutcomeStatus,
    ExecutionWork,
    WorkType,
)
from backend.services.automation.domain.primitives import IdempotencyKey
from backend.services.automation.errors import ConcurrencyConflict
from backend.services.automation.execution_service import (
    AutomationExecutionService,
    ExecutionRunStatus,
)
from backend.services.automation.observability import AutomationMetrics
from backend.services.automation.ports import Clock, UTCClock
from backend.services.automation.reconciliation import (
    SCHEDULE_HANDLER_REGISTRY,
    ScheduleFireRequest,
)
from backend.services.automation.repositories import AutomationScheduleRepository
from backend.services.automation.recovery_service import (
    AutomationRecoveryService,
    RecoveryResult,
)

logger = logging.getLogger("automation.scheduler")

#: Plan §8 occurrence-key prefix: ``schedule:{schedule_id}:{scheduled_for}``.
OCCURRENCE_KEY_PREFIX = "schedule"
#: Compact UTC timestamp form — charset-safe for IdempotencyKey segments.
_OCCURRENCE_TS_FORMAT = "%Y%m%dT%H%M%SZ"


def occurrence_job_key(schedule_key: str, occurrence: datetime) -> str:
    """Deterministic per-occurrence job key (plan §8).

    Same inputs → same key in every process: duplicate callbacks for the same
    occurrence collapse onto one durable execution (ID2 backstop).
    """
    ts = occurrence.astimezone(timezone.utc).strftime(_OCCURRENCE_TS_FORMAT)
    return f"{OCCURRENCE_KEY_PREFIX}:{schedule_key}:{ts}"


async def advance_schedule_anchor(
    repository: AutomationScheduleRepository | None,
    *,
    schedule_key: str,
    now: datetime,
) -> datetime | None:
    """M8 anchor advance (plan §9): move the persisted ``next_run_at`` to the
    next interval window AFTER the occurrence for the current window was
    durably persisted.

    ``next_run_at = max(persisted next_run_at, now) + interval`` — the
    ``max`` is the "no replay of missed ticks" guarantee: a schedule that is
    behind (downtime, missed windows) advances to ONE window ahead of now,
    never backfilling skipped intervals (the scan-based recompute reads
    canonical state, so nothing overdue is ever missed).

    Idempotent under duplicate callbacks: the CAS
    (``update_next_run_at`` on ``expected_next_run_at=persisted``) is won by
    exactly one callback; the loser's ``ConcurrencyConflict`` is swallowed —
    the occurrence dedup (ID2) and the advance both converge to one result.

    Returns the new anchor, or ``None`` when there is nothing to advance (no
    repository wired, schedule missing/inactive/not INTERVAL, no persisted
    anchor, or a concurrent callback already advanced). Never raises into the
    fire callback: the occurrence is already durable, and a stuck anchor is
    visible in the canonical row and re-read by the next reconcile.
    """
    if repository is None:
        return None
    record = await repository.get_by_key(schedule_key)
    if (
        record is None
        or not record.is_active
        or record.schedule_type != "INTERVAL"
        or record.interval_seconds is None
        or record.next_run_at is None
    ):
        return None
    next_run_at = max(record.next_run_at, now) + timedelta(seconds=record.interval_seconds)
    try:
        await repository.update_next_run_at(
            schedule_key,
            expected_next_run_at=record.next_run_at,
            next_run_at=next_run_at,
        )
    except ConcurrencyConflict:
        # A duplicate callback already advanced the anchor — the occurrence
        # dedup (ID2) and the advance are both idempotent, nothing to do.
        return None
    logger.info(
        "schedule_anchor_advanced schedule_key=%s next_run_at=%s",
        schedule_key,
        next_run_at.isoformat(),
    )
    return next_run_at


# ---------------------------------------------------------------------------
# 1. Registry wiring — the generic dispatch callback
# ---------------------------------------------------------------------------


class ScheduleFireDispatcher:
    """Generic registry callback: schedule occurrence → durable execution attempt.

    Short by design: persist (idempotent ``create_attempt``), never claim or
    execute inline — the bounded, leader-gated ``ExecutionDispatchLoop`` owns
    claiming/execution. No business logic (S5c scope guard): business
    consumers register their own handlers in later slices.
    """

    def __init__(
        self,
        *,
        execution_service: AutomationExecutionService,
        clock: Clock | None = None,
        metrics: AutomationMetrics | None = None,
        schedule_repository: AutomationScheduleRepository | None = None,
    ) -> None:
        self._execution = execution_service
        self._clock = clock or UTCClock()
        self._metrics = metrics
        self._schedule_repository = schedule_repository

    async def dispatch(self, request: ScheduleFireRequest) -> None:
        """Persist ONE durable occurrence for the fired schedule.

        Idempotent: a duplicate callback (same request) resolves to the
        existing attempt row — never a second insert (ID2). After the
        occurrence is durable, the persisted anchor is advanced (M8
        recompute) so the next fire is a NEW occurrence — see
        ``advance_schedule_anchor``.
        """
        occurrence = (
            request.next_run_at if request.next_run_at is not None else self._clock.now()
        )
        job_key = IdempotencyKey(occurrence_job_key(request.schedule_key, occurrence))
        work = ExecutionWork(
            work_type=WorkType.SCHEDULE_FIRE,
            work_id=request.schedule_key,
            organization_id=None,  # O6: system-wide schedules carry no org
            scheduled_for=occurrence,
            idempotency_key=job_key,
        )
        await self._execution.create_attempt(work)
        # M8 anchor advance (plan §9): once the occurrence is durably
        # persisted, move the persisted anchor to the next interval window —
        # the next fire becomes a NEW occurrence instead of collapsing onto
        # this one. Best-effort and idempotent (CAS + conflict-swallow).
        if self._schedule_repository is not None:
            await advance_schedule_anchor(
                self._schedule_repository,
                schedule_key=request.schedule_key,
                now=self._clock.now(),
            )
        if self._metrics is not None:
            self._metrics.increment("schedule_occurrences_persisted_total")
        logger.info(
            "schedule_occurrence_persisted schedule_key=%s schedule_type=%s job_key=%s",
            request.schedule_key,
            request.schedule_type,
            job_key.value,
        )


def wire_schedule_dispatch(
    dispatcher: ScheduleFireDispatcher,
    *,
    handler_name: str = "dispatch",
) -> None:
    """Register the generic dispatch callback in the allowlist registry.

    MUST run before the ``ScheduleReconciler`` is constructed (the reconciler
    snapshots the registry at construction), or pass ``handler_registry`` to
    the reconciler explicitly. Until this runs, schedules naming ``dispatch``
    are REJECTED by reconciliation (never scheduled against a missing
    callback) — the safe default.
    """
    SCHEDULE_HANDLER_REGISTRY[handler_name] = dispatcher.dispatch


# ---------------------------------------------------------------------------
# 2. Bounded execution dispatch cycle
# ---------------------------------------------------------------------------


class DispatchSkipReason(StrEnum):
    """Why a dispatch cycle did nothing (no claims, no executions)."""

    NOT_LEADER = "not_leader"
    CLAIMING_DISABLED = "claiming_disabled"
    EXECUTION_DISABLED = "execution_disabled"


@dataclass(frozen=True, slots=True)
class DispatchCycleResult:
    """Immutable report of ONE bounded dispatch cycle."""

    claimed: int = 0
    executed: int = 0
    succeeded: int = 0
    retryable_failed: int = 0
    permanently_failed: int = 0
    conflicts: int = 0
    skipped: int = 0
    skipped_reason: DispatchSkipReason | None = None


class ExecutionDispatchLoop:
    """One bounded dispatch cycle — claim a batch, execute it, stop.

    Invariants (freeze S1/S2, plan §7.2):
    - leadership is verified by the caller and re-verified here (``is_leader``
      param) — never dispatch on a stale in-memory flag;
    - the S6 dependency matrix is verified BEFORE claiming: both
      ``automation.claiming`` AND ``automation.execution`` must be on;
    - the claim COMMITS inside ``claim_due`` (lease, not tx, protects the
      work); handlers run OUTSIDE any execution transaction;
    - execution is bounded by ``batch_size`` — one ``run_once`` = one batch,
      no endless loop, no sleep;
    - a failing work item is isolated (counted + logged, never aborts the
      cycle); an item that raises is skipped and the cycle continues.
    """

    def __init__(
        self,
        *,
        execution_service: AutomationExecutionService,
        batch_size: int = 50,
        lease_seconds: int = 120,
        worker_id: str = "worker:automation-dispatch",
        clock: Clock | None = None,
        metrics: AutomationMetrics | None = None,
    ) -> None:
        self._execution = execution_service
        self._batch_size = max(1, int(batch_size))
        self._lease_seconds = max(1, int(lease_seconds))
        self._worker_id = worker_id
        self._clock = clock or UTCClock()
        self._metrics = metrics

    @property
    def enabled(self) -> bool:
        """S6 dependency matrix: claiming AND execution must both be on."""
        return bool(self._execution.claiming_enabled and self._execution.execution_enabled)

    async def run_once(self, *, is_leader: bool) -> DispatchCycleResult:
        """One bounded cycle. Raises ONLY for cycle-level infra failures
        (e.g. the claim transaction itself); per-item errors are isolated."""
        if not is_leader:
            return DispatchCycleResult(skipped_reason=DispatchSkipReason.NOT_LEADER)
        if not self._execution.claiming_enabled:
            return DispatchCycleResult(skipped_reason=DispatchSkipReason.CLAIMING_DISABLED)
        if not self._execution.execution_enabled:
            return DispatchCycleResult(skipped_reason=DispatchSkipReason.EXECUTION_DISABLED)

        claims = await self._execution.claim_due(
            self._batch_size, lease_seconds=self._lease_seconds
        )
        executed = succeeded = retryable_failed = permanently_failed = 0
        conflicts = skipped = 0
        for claim in claims:
            try:
                outcome = await self._execution.execute_claimed_work(claim)
            except Exception:
                # One bad item must never abort the cycle (error isolation).
                skipped += 1
                if self._metrics is not None:
                    self._metrics.increment("dispatch_failures_total")
                logger.exception(
                    "dispatch_item_failed execution_key=%s worker_id=%s",
                    claim.execution_key,
                    self._worker_id,
                )
                continue
            executed += 1
            status = outcome.status
            if status in (
                ExecutionRunStatus.SUCCEEDED,
                ExecutionRunStatus.NO_OP_IDEMPOTENT_SUCCESS,
                ExecutionRunStatus.OBSOLETE_OR_SKIPPED,
            ):
                succeeded += 1
            elif status is ExecutionRunStatus.RETRYABLE_FAILED:
                retryable_failed += 1
            elif status is ExecutionRunStatus.PERMANENTLY_FAILED:
                permanently_failed += 1
            elif status is ExecutionRunStatus.CONFLICT:
                conflicts += 1
            else:  # NOT_FOUND / DISABLED — nothing to do for this claim
                skipped += 1

        result = DispatchCycleResult(
            claimed=len(claims),
            executed=executed,
            succeeded=succeeded,
            retryable_failed=retryable_failed,
            permanently_failed=permanently_failed,
            conflicts=conflicts,
            skipped=skipped,
        )
        if self._metrics is not None:
            self._metrics.increment("dispatch_cycles_total")
        logger.info(
            "dispatch_cycle_completed claimed=%s executed=%s succeeded=%s "
            "retryable_failed=%s permanently_failed=%s conflicts=%s worker_id=%s",
            result.claimed,
            result.executed,
            result.succeeded,
            result.retryable_failed,
            result.permanently_failed,
            result.conflicts,
            self._worker_id,
        )
        return result


# ---------------------------------------------------------------------------
# 3. Bounded expired-claim recovery cycle
# ---------------------------------------------------------------------------


class RecoverySkipReason(StrEnum):
    """Why a recovery cycle did nothing."""

    NOT_LEADER = "not_leader"
    RECOVERY_DISABLED = "recovery_disabled"


@dataclass(frozen=True, slots=True)
class RecoveryCycleResult:
    """Immutable report of ONE bounded recovery cycle."""

    scanned: int = 0
    recovered: int = 0
    abandoned: int = 0
    dead_lettered: int = 0
    skipped: int = 0
    skipped_reason: RecoverySkipReason | None = None

    @classmethod
    def from_recovery(cls, result: RecoveryResult) -> "RecoveryCycleResult":
        return cls(
            scanned=result.scanned,
            recovered=result.recovered,
            abandoned=result.abandoned,
            dead_lettered=result.dead_lettered,
            skipped=result.skipped,
        )


class ExpiredClaimRecoveryLoop:
    """One bounded recovery cycle — expired leases back to the retry queue.

    Leader-gated (S5c): only the leader runs recovery. Gated by
    ``automation.recovery`` (S8). Bounded by ``batch_size`` — one
    ``run_once`` = one batch. NEVER executes recovered work inline: recovered
    rows become eligible for the next dispatch cycle (S8 semantics).
    """

    def __init__(
        self,
        *,
        recovery_service: AutomationRecoveryService,
        batch_size: int = 50,
        worker_id: str = "worker:automation-recovery",
        clock: Clock | None = None,
        metrics: AutomationMetrics | None = None,
    ) -> None:
        self._recovery = recovery_service
        self._batch_size = max(1, int(batch_size))
        self._worker_id = worker_id
        self._clock = clock or UTCClock()
        self._metrics = metrics

    @property
    def enabled(self) -> bool:
        """automation.recovery (S8) — OFF ⇒ the cycle is an explicit no-op."""
        return bool(self._recovery.recovery_enabled)

    async def run_once(self, *, is_leader: bool) -> RecoveryCycleResult:
        """One bounded cycle. Raises ONLY for cycle-level infra failures."""
        if not is_leader:
            return RecoveryCycleResult(skipped_reason=RecoverySkipReason.NOT_LEADER)
        if not self._recovery.recovery_enabled:
            return RecoveryCycleResult(skipped_reason=RecoverySkipReason.RECOVERY_DISABLED)

        result = await self._recovery.recover_expired_claims(
            self._batch_size, worker_id=self._worker_id
        )
        cycle = RecoveryCycleResult.from_recovery(result)
        if self._metrics is not None:
            self._metrics.increment("recovery_cycles_total")
        logger.info(
            "recovery_cycle_completed scanned=%s recovered=%s abandoned=%s "
            "dead_lettered=%s skipped=%s worker_id=%s",
            cycle.scanned,
            cycle.recovered,
            cycle.abandoned,
            cycle.dead_lettered,
            cycle.skipped,
            self._worker_id,
        )
        return cycle
