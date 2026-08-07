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
   callbacks — the S5c contract), else the fire time from the injected clock.
   Known limitation (documented, S5d scope): the canonical ``next_run_at`` is
   advanced by the schedule tick (M8 recompute) — until then, consecutive
   fires of a schedule whose persisted anchor never changes collapse onto one
   occurrence key and are deduped by ``create_attempt``. Safe by construction:
   the durable-execution + claiming layers never double-execute.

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
from datetime import datetime, timezone
from enum import StrEnum

from backend.services.automation.domain.execution import (
    ExecutionOutcomeStatus,
    ExecutionWork,
    WorkType,
)
from backend.services.automation.domain.primitives import IdempotencyKey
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
    ) -> None:
        self._execution = execution_service
        self._clock = clock or UTCClock()
        self._metrics = metrics

    async def dispatch(self, request: ScheduleFireRequest) -> None:
        """Persist ONE durable occurrence for the fired schedule.

        Idempotent: a duplicate callback (same request) resolves to the
        existing attempt row — never a second insert (ID2).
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
