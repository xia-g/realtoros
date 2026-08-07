"""AutomationExecutionService (S6 part 2) — sole writer of the execution-attempt lifecycle.

Implements the frozen ``AutomationExecutionService`` Protocol (contracts.py S6,
plan §7.2 / §8, freeze I22/ID2/ID3/R1/R2): every side-effecting action runs as
an execution attempt with a deterministic job_key; UNIQUE(job_key, attempt)
(per-attempt rows = full history, R5) and the SUCCESS-check (ID3) make repeats
idempotent.

Lifecycle around a claimed execution (the durable row-claim protocol, plan
§7.2 step 3 — claim COMMITS in ``claim_due_work``, then this service owns the
rest):

1. **Tx A — mark running** (``CLAIMED → RUNNING``, CAS on status + claim_token
   + claimed_by): proves THIS worker holds the lease, anchors ``started_at``,
   emits ``execution.started`` + audit, commits. A lost CAS is resolved by
   reading the row back: same claim_token + terminal state → idempotent ack of
   the terminal outcome (repeated success ack with the same token is an
   idempotent success — no event, no write); anything else → ``CONFLICT``
   (stale/foreign claim token, another executor holds the lease).
2. **SUCCESS-check (ID3)** — a prior attempt of the same job_key already
   SUCCEEDED → finalize this attempt as SUCCEEDED (no-op) WITHOUT running the
   handler (duplicate delivery is cut before the side effect).
3. **Handler run, OUTSIDE any execution transaction** — the work-type registry
   (``WORK_TYPE_REGISTRY``, handlers.py) resolves a stateless handler; the
   handler delegates to the owner service (ReminderService / EscalationService)
   whose OWN transaction performs the aggregate transition + notification
   request + outbox event atomically (CAS-as-claim, I23). The lease, not a
   long-running tx, protects the work while it executes. Failures are
   classified (failure.py): retryable allowlist (R1) vs permanent poison (R2).
4. **Tx B — acknowledge** (one transaction, rollback on any failure):
   - success / no-op / obsolete → ``finalize(SUCCEEDED)`` + ``execution.succeeded``
     + audit;
   - retryable failure with attempts left → ``finalize(RETRYABLE_FAILED)`` on
     the HISTORY row (``next_attempt_at=NULL`` — never re-claimed) + CREATE the
     attempt+1 row (PENDING, ``next_attempt_at=retry_at`` from the retry policy,
     R1 backoff) + ``execution.retry_scheduled`` + audit;
   - retryable failure exhausted / permanent failure → ``finalize(PERMANENTLY_FAILED)``
     + ``execution.permanently_failed`` + audit, and — when a dead-letter
     writer (S8 seam, part 3 wires ``AutomationRecoveryService``) is present —
     ``move_to_dead_letter`` in the SAME transaction (R2; UNIQUE(job_key)
     prevents duplicates).

Transaction boundaries (documented, per plan §7.2 deviation): the aggregate
transition commits inside the OWNER service's transaction, and the execution
ack is a separate transaction (the handler must not run inside a long-lived
execution tx). The failure window (aggregate committed, ack lost) is covered
by at-least-once + idempotency: the lease expires → recovery re-claims → the
handler re-runs → the owner service's CAS/no-op semantics make the repeat
harmless (already-SENT reminder = no-op; duplicate escalation job_key =
existing row, no second request).

Feature flags (plan §15): ``automation.execution`` / ``automation.claiming`` /
``automation.recovery`` — all DEFAULT OFF. Disabled execution returns
``DISABLED`` without touching rows or handlers; disabled claiming returns an
empty claim batch (``claim_due``); recovery (part 3) gates on
``automation.recovery``. Rollback = turn the flag off; there is no dual
execution path.

Error fields never carry secrets/sensitive payloads: summaries pass through
``sanitize_error_summary`` and handlers are required to raise already-sanitized
``HandlerFailure`` summaries.
"""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Protocol, runtime_checkable
from uuid import UUID

from backend.services.automation.contracts import (
    EVENT_EXECUTION_PERMANENTLY_FAILED,
    EVENT_EXECUTION_RETRY_SCHEDULED,
    EVENT_EXECUTION_STARTED,
    EVENT_EXECUTION_SUCCEEDED,
    DeadLetterCreatedEvent,
    EscalationService,
    ExecutionPermanentlyFailedEvent,
    ExecutionRecoveredEvent,
    ExecutionRetryScheduledEvent,
    ExecutionStartedEvent,
    ExecutionSucceededEvent,
    ReminderService,
)
from backend.services.automation.domain.execution import (
    TERMINAL_SUCCESS_OUTCOMES,
    WORK_TYPE_REGISTRY,
    ExecutionContext,
    ExecutionHandler,
    ExecutionHandlerCls,
    ExecutionOutcome,
    ExecutionOutcomeStatus,
    ExecutionWork,
    WorkType,
    resolve_work_type,
)
from backend.services.automation.domain.failure import (
    FailureClassification,
    HandlerFailure,
    sanitize_error_summary,
)
from backend.services.automation.domain.primitives import (
    CausationId,
    CorrelationId,
    IdempotencyKey,
    SourceIdentity,
)
from backend.services.automation.domain.retry_policy import RetryPolicy, resolve_retry_policy
from backend.services.automation.errors import (
    AutomationNotFound,
    CandidateUnavailable,
    ConcurrencyConflict,
    DuplicateCommand,
    InactiveMember,
    InvalidActorIdentity,
    InvalidLifecycleTransition,
    MissingOrganization,
    NoEligibleCandidate,
    OrganizationMismatch,
    SourceOrganizationMismatch,
    SourceOrganizationMissing,
    SystemUserNotAssignable,
    UnsupportedAssignmentStrategy,
)
from backend.services.automation.handlers import (
    EscalationExecutionHandler,
    ReminderExecutionHandler,
)
from backend.services.automation.observability import AutomationMetrics
from backend.services.automation.ports import (
    AuditEntry,
    AuditWriter,
    Clock,
    UTCClock,
)
from backend.services.automation.repositories import (
    AutomationJobExecutionRepository,
    AutomationScheduleRepository,
    ClaimDescriptor,
    JobExecutionRecord,
)
from backend.services.automation.task_orchestrator import TransactionBoundary
from backend.services.automation.domain.enums import ExecutionAttemptStatus

#: Handler version stamped on execution events (ExecutionWork default "v1").
HANDLER_VERSION = "v1"


# ---------------------------------------------------------------------------
# Feature flags (plan §15 — defaults OFF)
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ExecutionFeatureFlags:
    """Execution feature flags (plan §15; env: ``AUTOMATION_*`` in config.py).

    - ``execution_enabled`` (automation.execution): execute_claimed_work runs
      handlers and mutates attempt rows. OFF → ``DISABLED`` result, no
      handler call, no row mutation. Removal condition: G4 passed (claiming
      crash-tests) and the execution loop operational.
    - ``claiming_enabled`` (automation.claiming): ``claim_due`` performs the
      durable batch claim. OFF → explicit empty batch (nothing claimed).
      Removal condition: G4 passed.
    - ``recovery_enabled`` (automation.recovery): gates the S8 recovery/DLQ
      machinery (part 3). OFF → recovery never mutates rows.
    """

    execution_enabled: bool = False
    claiming_enabled: bool = False
    recovery_enabled: bool = False


# ---------------------------------------------------------------------------
# Service-level run results
# ---------------------------------------------------------------------------


class ExecutionRunStatus(StrEnum):
    """Result of ``execute_claimed_work`` — the service's own vocabulary.

    The handler's ``ExecutionOutcomeStatus`` maps onto the first five;
    ``CONFLICT`` / ``DISABLED`` / ``NOT_FOUND`` are execution-service concerns
    the handler never sees.
    """

    SUCCEEDED = "succeeded"
    NO_OP_IDEMPOTENT_SUCCESS = "no_op_idempotent_success"
    OBSOLETE_OR_SKIPPED = "obsolete_or_skipped"
    RETRYABLE_FAILED = "retryable_failed"
    PERMANENTLY_FAILED = "permanently_failed"
    #: Stale/foreign claim token or another executor holds the lease.
    CONFLICT = "conflict"
    #: automation.execution flag off — nothing was touched.
    DISABLED = "disabled"
    #: The execution row is gone (not found under the claim's org scope).
    NOT_FOUND = "not_found"


@dataclass(frozen=True, slots=True)
class ExecutionRunResult:
    """Immutable result of one ``execute_claimed_work`` call."""

    status: ExecutionRunStatus
    execution_id: UUID | None = None
    execution_key: str | None = None
    attempt: int | None = None
    failure_classification: str | None = None
    error_summary: str | None = None
    retry_at: datetime | None = None


# ---------------------------------------------------------------------------
# Seams (stdlib-only Protocols — infra adapters implement them)
# ---------------------------------------------------------------------------


@runtime_checkable
class ExecutionEventEmitter(Protocol):
    """Writes ``execution.*`` lifecycle events into the Transactional Outbox (I10).

    The emitter INSERTs in the CALLER's transaction — it never commits; the
    AutomationExecutionService owns the transaction boundary. ``causation_id``
    is the immediate cause (the deterministic job_key, I4). ``event_id`` is
    caller-supplied ONLY for replay (idempotent re-emission).
    """

    async def emit_started(
        self, event: ExecutionStartedEvent, *, causation_id: str | None = None, event_id: UUID | None = None
    ) -> None: ...

    async def emit_succeeded(
        self, event: ExecutionSucceededEvent, *, causation_id: str | None = None, event_id: UUID | None = None
    ) -> None: ...

    async def emit_retry_scheduled(
        self, event: ExecutionRetryScheduledEvent, *, causation_id: str | None = None, event_id: UUID | None = None
    ) -> None: ...

    async def emit_permanently_failed(
        self, event: ExecutionPermanentlyFailedEvent, *, causation_id: str | None = None, event_id: UUID | None = None
    ) -> None: ...

    async def emit_recovered(
        self, event: ExecutionRecoveredEvent, *, causation_id: str | None = None, event_id: UUID | None = None
    ) -> None: ...

    async def emit_dead_letter_created(
        self, event: DeadLetterCreatedEvent, *, causation_id: str | None = None, event_id: UUID | None = None
    ) -> None: ...


@runtime_checkable
class DeadLetterWriter(Protocol):
    """S8 seam — moves a poisoned execution to ``automation_dead_letters`` (R2).

    Implemented in part 3 by ``AutomationRecoveryService.move_to_dead_letter``
    (contracts.py S8): UNIQUE(job_key) + lookup-first ⇒ at most one DLQ row per
    job_key (ID7) — a repeated permanent ack cannot create a duplicate.
    Called in the SAME transaction as the ``PERMANENTLY_FAILED`` finalize.
    """

    async def move_to_dead_letter(
        self,
        *,
        job_key: IdempotencyKey,
        job_type: str,
        last_error: str | None,
        last_error_type: str | None,
        max_attempts: int = 3,
        organization_id: UUID | None = None,
        execution_id: UUID | None = None,
        execution_key: str | None = None,
        work_id: str | None = None,
        attempt: int | None = None,
    ) -> UUID: ...


# ---------------------------------------------------------------------------
# Failure classification (stable, NOT everything retryable — failure.py)
# ---------------------------------------------------------------------------


def classify_failure(exc: BaseException) -> FailureClassification:
    """Map an exception to a stable failure class (S6 part 2).

    ``HandlerFailure`` carries its classification. ``AutomationError`` codes
    map deterministically; infrastructure timeouts/connection failures are
    transient; everything else is ``UNKNOWN`` = poison (R2) — the retry policy
    allowlist is the backstop even when a handler misclassifies.
    """
    if isinstance(exc, HandlerFailure):
        return exc.classification
    if isinstance(exc, ConcurrencyConflict):
        return FailureClassification.CONCURRENCY_CONFLICT
    if isinstance(
        exc,
        (SourceOrganizationMissing, SourceOrganizationMismatch, OrganizationMismatch, MissingOrganization),
    ):
        return FailureClassification.ORGANIZATION_MISMATCH
    if isinstance(exc, AutomationNotFound):
        return FailureClassification.MISSING_SOURCE
    if isinstance(
        exc,
        (InvalidActorIdentity, InactiveMember, NoEligibleCandidate, SystemUserNotAssignable, CandidateUnavailable),
    ):
        return FailureClassification.UNAUTHORIZED_OR_INELIGIBLE
    if isinstance(exc, (InvalidLifecycleTransition, DuplicateCommand, UnsupportedAssignmentStrategy)):
        # Leaked lifecycle contradiction — the handler should have translated
        # it (e.g. suppressed reminder → obsolete). Permanent (invariant).
        return FailureClassification.INVARIANT_VIOLATION
    if isinstance(exc, (TimeoutError, asyncio.TimeoutError)):
        return FailureClassification.TIMEOUT
    if isinstance(exc, (ConnectionError, OSError)):
        return FailureClassification.TRANSIENT_DEPENDENCY
    # Infrastructure DB errors — module-name check keeps the domain stdlib-only.
    module = type(exc).__module__ or ""
    if "sqlalchemy" in module or "psycopg" in module or "aiosqlite" in module:
        name = type(exc).__name__
        if any(
            tok in name
            for tok in ("OperationalError", "InterfaceError", "TimeoutError", "DBAPIError", "DatabaseError")
        ):
            return FailureClassification.TRANSIENT_DATABASE
    return FailureClassification.UNKNOWN


# ---------------------------------------------------------------------------
# AutomationExecutionService
# ---------------------------------------------------------------------------


class AutomationExecutionService:
    """S6 execution service — sole writer of ``automation_job_executions``.

    See the module docstring for the lifecycle, transaction boundaries and
    failure-window guarantees. Stateless aside from injected dependencies;
    one instance serves any number of workers.
    """

    def __init__(
        self,
        *,
        execution_repository: AutomationJobExecutionRepository,
        transaction: TransactionBoundary,
        event_emitter: ExecutionEventEmitter,
        audit_writer: AuditWriter,
        clock: Clock | None = None,
        worker_id: str = "worker:automation-execution",
        work_registry: dict[WorkType, ExecutionHandlerCls | None] | None = None,
        reminder_service: ReminderService | None = None,
        escalation_service: EscalationService | None = None,
        schedule_repository: AutomationScheduleRepository | None = None,
        handler_instances: dict[WorkType, ExecutionHandler] | None = None,
        dead_letter_writer: DeadLetterWriter | None = None,
        feature_flags: ExecutionFeatureFlags | None = None,
        metrics: AutomationMetrics | None = None,
    ) -> None:
        self._executions = execution_repository
        self._tx = transaction
        self._emitter = event_emitter
        self._audit = audit_writer
        self._clock = clock or UTCClock()
        # The worker identity that claimed the work — mark_running CASes on it,
        # so a claim receipt executed by a DIFFERENT worker is rejected.
        self._worker_id = worker_id
        self._work_registry = work_registry if work_registry is not None else WORK_TYPE_REGISTRY
        self._reminder_service = reminder_service
        self._escalation_service = escalation_service
        self._schedule_repository = schedule_repository
        self._handler_instances = handler_instances or {}
        self._dead_letter_writer = dead_letter_writer
        self._flags = feature_flags or ExecutionFeatureFlags()
        self._metrics = metrics

    # ------------------------------------------------------------------ #
    # Feature flags (plan §15)                                            #
    # ------------------------------------------------------------------ #

    @property
    def execution_enabled(self) -> bool:
        """automation.execution — OFF ⇒ execute_claimed_work is a DISABLED no-op."""
        return self._flags.execution_enabled

    @property
    def claiming_enabled(self) -> bool:
        """automation.claiming — OFF ⇒ claim_due returns an explicit empty batch."""
        return self._flags.claiming_enabled

    @property
    def recovery_enabled(self) -> bool:
        """automation.recovery — gates the S8 recovery/DLQ machinery (part 3)."""
        return self._flags.recovery_enabled

    # ------------------------------------------------------------------ #
    # Claiming gateway                                                    #
    # ------------------------------------------------------------------ #

    async def claim_due(
        self,
        batch_size: int,
        *,
        lease_seconds: int,
        now: datetime | None = None,
    ) -> list[ClaimDescriptor]:
        """Durable batch claim (plan §7.2 step 1–2) gated by automation.claiming.

        Disabled → explicit empty batch (nothing claimed, no row mutation).
        The claim transaction COMMITS inside ``claim_due_work`` (lease, not
        tx, protects the work while it executes).
        """
        if not self._flags.claiming_enabled:
            return []
        claims = await self._executions.claim_due_work(
            batch_size, self._worker_id, lease_seconds=lease_seconds, now=now
        )
        if self._metrics is not None and claims:
            self._metrics.increment("claimed_total", len(claims))
        return claims

    # ------------------------------------------------------------------ #
    # Attempt creation (idempotent)                                       #
    # ------------------------------------------------------------------ #

    async def create_attempt(self, work: ExecutionWork) -> JobExecutionRecord:
        """Idempotently create/get the execution attempt for ``work`` (ID2/ID5).

        Lookup-first on UNIQUE(job_key, attempt): an existing attempt is
        returned unchanged (stable duplicate result — no second insert, no
        error); otherwise the PENDING attempt row is created with
        ``next_attempt_at = work.scheduled_for``. The SUCCESS-check (ID3) is
        the executor's job (``execute_claimed_work``), not the creator's.
        """
        job_key = work.idempotency_key.value
        attempt = self._attempt_of(work)
        existing = await self._executions.get_by_key_attempt(job_key, attempt)
        if existing is not None:
            return existing
        record = JobExecutionRecord(
            job_key=job_key,
            attempt=attempt,
            job_type=work.work_type.value,
            organization_id=work.organization_id,
            work_id=work.work_id,
            status=ExecutionAttemptStatus.PENDING.value,
            next_attempt_at=work.scheduled_for,
        )
        return await self._executions.create(record)

    @staticmethod
    def _attempt_of(work: ExecutionWork) -> int:
        """Extract the attempt number from the derived execution_key (key#N)."""
        try:
            return int(work.execution_key.rsplit("#", 1)[1])
        except (ValueError, IndexError) as exc:
            raise ValueError(f"execution_key must be '{{job_key}}#{{attempt}}': {work.execution_key!r}") from exc

    # ------------------------------------------------------------------ #
    # Execute a claimed execution (the S6 part 2 core)                    #
    # ------------------------------------------------------------------ #

    async def execute_claimed_work(self, claim: ClaimDescriptor) -> ExecutionRunResult:
        """Execute one claimed execution: mark running → handler → ack.

        See the module docstring for the exact lifecycle. Returns an
        ``ExecutionRunResult``; never raises for handler/classification
        outcomes (only for genuine infrastructure failures of the ack path).
        """
        if not self._flags.execution_enabled:
            return ExecutionRunResult(
                status=ExecutionRunStatus.DISABLED,
                execution_id=claim.execution_id,
                execution_key=claim.execution_key,
                attempt=claim.attempt,
            )

        started_at = self._clock.now()

        # ---- Tx A: CLAIMED → RUNNING (CAS claim_token + claimed_by) ----
        running = await self._mark_running(claim, started_at)
        if running is None:
            result = await self._resolve_mark_running_conflict(claim)
            if result.status == ExecutionRunStatus.NO_OP_IDEMPOTENT_SUCCESS:
                # Idempotent success re-ack — record ack metrics exactly like a
                # committed success (counter + durations), plan §17.2.
                self._record_ack_metrics(result, claim, started_at, self._clock.now())
            return result

        # ---- ID3 SUCCESS-check: a prior attempt already succeeded → no-op ----
        try:
            work = self._build_work(claim)
        except HandlerFailure as exc:
            # Unbuildable descriptor (unknown work type / missing work_id) —
            # poison the attempt via the normal ack path (no handler ran).
            work = None
            outcome = exc.to_outcome()
            return await self._ack_outcome(claim, work, outcome, started_at)

        prior = await self._executions.find_success(work.idempotency_key.value)
        if prior is not None and prior.id != claim.execution_id:
            return await self._ack_noop_success(
                claim, work, started_at, reason="prior_attempt_succeeded"
            )

        # ---- Handler run, OUTSIDE any execution transaction ----
        outcome = await self._run_handler(work, claim)

        # ---- Tx B: acknowledge ----
        return await self._ack_outcome(claim, work, outcome, started_at)

    async def _mark_running(self, claim: ClaimDescriptor, started_at: datetime) -> JobExecutionRecord | None:
        """Tx A: CAS CLAIMED→RUNNING + execution.started + audit, committed."""
        try:
            running = await self._executions.mark_running(
                claim.execution_id,
                claim_token=claim.claim_token,
                worker_id=self._worker_id,
                started_at=started_at,
            )
            if running is not None:
                if self._metrics is not None:
                    self._metrics.increment("started_total")
                await self._emitter.emit_started(
                    ExecutionStartedEvent(
                        event_type=EVENT_EXECUTION_STARTED,
                        organization_id=claim.organization_id,
                        correlation_id=self._job_key_of(claim),
                        occurred_at=started_at,
                        execution_id=claim.execution_id,
                        execution_key=claim.execution_key,
                        work_type=claim.work_type,
                        work_id=claim.work_id,
                        attempt=claim.attempt,
                        claimed_by=claim.claimed_by,
                        started_at=started_at,
                        handler_version=HANDLER_VERSION,
                    ),
                    causation_id=self._job_key_of(claim),
                )
                await self._audit.write(
                    AuditEntry(
                        event_name=EVENT_EXECUTION_STARTED,
                        occurred_at=started_at,
                        organization_id=claim.organization_id,
                        details={
                            "execution_id": str(claim.execution_id),
                            "execution_key": claim.execution_key,
                            "work_type": claim.work_type,
                            "work_id": claim.work_id,
                            "attempt": claim.attempt,
                            "claimed_by": claim.claimed_by,
                            "started_at": started_at.isoformat(),
                        },
                    )
                )
                await self._tx.commit()
            return running
        except Exception:
            await self._tx.rollback()
            raise

    async def _resolve_mark_running_conflict(self, claim: ClaimDescriptor) -> ExecutionRunResult:
        """A lost mark-running CAS: idempotent re-ack vs conflict (token check).

        Same claim_token + terminal state → the outcome of THIS claim is
        already recorded — return it idempotently (no event, no write).
        Same token + active state → another executor holds it. Foreign/stale
        token → conflict. Missing row → NOT_FOUND.
        """
        if claim.organization_id is not None:
            row = await self._executions.get(claim.organization_id, claim.execution_id)
        else:
            row = await self._executions.get_system(claim.execution_id)
        if row is None:
            return ExecutionRunResult(
                status=ExecutionRunStatus.NOT_FOUND,
                execution_id=claim.execution_id,
                execution_key=claim.execution_key,
                attempt=claim.attempt,
            )
        base = dict(
            execution_id=claim.execution_id,
            execution_key=claim.execution_key,
            attempt=claim.attempt,
        )
        if row.claim_token == claim.claim_token:
            if row.status == ExecutionAttemptStatus.SUCCEEDED.value:
                # Repeated success ack with the SAME claim token → idempotent success.
                return ExecutionRunResult(status=ExecutionRunStatus.NO_OP_IDEMPOTENT_SUCCESS, **base)
            if row.status == ExecutionAttemptStatus.RETRYABLE_FAILED.value:
                # The retry was already scheduled by this ack → idempotent.
                return ExecutionRunResult(status=ExecutionRunStatus.RETRYABLE_FAILED, **base)
            if row.status in (
                ExecutionAttemptStatus.PERMANENTLY_FAILED.value,
                ExecutionAttemptStatus.DEAD_LETTERED.value,
                ExecutionAttemptStatus.ABANDONED.value,
            ):
                return ExecutionRunResult(status=ExecutionRunStatus.PERMANENTLY_FAILED, **base)
            # CLAIMED/RUNNING with the same token → another executor is on it.
            self._count_conflict()
            return ExecutionRunResult(status=ExecutionRunStatus.CONFLICT, **base)
        # Foreign/stale claim token — this claim receipt is no longer valid.
        self._count_conflict()
        return ExecutionRunResult(status=ExecutionRunStatus.CONFLICT, **base)

    def _count_conflict(self) -> None:
        """claim_conflict_total — lost mark-running CAS resolved as CONFLICT."""
        if self._metrics is not None:
            self._metrics.increment("claim_conflict_total")

    def _build_work(self, claim: ClaimDescriptor) -> ExecutionWork:
        """Reconstruct the immutable work descriptor from a claim receipt.

        The claim row persists job_key/attempt/work_type/work_id/org/due — the
        traceability ids (I4) are derived deterministically from the job_key
        when the descriptor did not carry them (stable across retries).
        """
        try:
            work_type = resolve_work_type(claim.work_type)
        except ValueError as exc:
            raise HandlerFailure(
                classification=FailureClassification.UNKNOWN,
                error_code="UNKNOWN_WORK_TYPE",
                summary=str(exc),
            ) from exc
        if not claim.work_id:
            raise HandlerFailure(
                classification=FailureClassification.INVALID_PAYLOAD,
                error_code="WORK_WITHOUT_WORK_ID",
                summary="claim carries no work_id",
            )
        job_key = IdempotencyKey(self._job_key_of(claim))
        return ExecutionWork(
            work_type=work_type,
            work_id=claim.work_id,
            organization_id=claim.organization_id,
            scheduled_for=claim.scheduled_for or self._clock.now(),
            idempotency_key=job_key,
            execution_key=claim.execution_key,
            handler_version=HANDLER_VERSION,
        )

    @staticmethod
    def _job_key_of(claim: ClaimDescriptor) -> str:
        return claim.execution_key.rsplit("#", 1)[0]

    def _resolve_handler(self, work_type: WorkType) -> ExecutionHandler | None:
        """Registry dispatch (closed set — no dynamic import by string)."""
        if work_type in self._handler_instances:
            return self._handler_instances[work_type]
        handler_cls = self._work_registry.get(work_type)
        if handler_cls is None:
            return None
        # Both v1 handlers accept their owner service via keyword and ignore
        # the other's kwargs (``**``-tolerant constructors) — one construction
        # call serves the whole registry.
        return handler_cls(
            reminder_service=self._reminder_service,
            escalation_service=self._escalation_service,
            schedule_repository=self._schedule_repository,
        )

    async def _run_handler(
        self, work: ExecutionWork, claim: ClaimDescriptor
    ) -> ExecutionOutcome:
        """Run the work's handler and classify the outcome (never raises)."""
        try:
            handler = self._resolve_handler(work.work_type)
            if handler is None:
                return ExecutionOutcome.failure(
                    FailureClassification.UNKNOWN,
                    error_code="UNKNOWN_WORK_TYPE",
                    error_summary=f"no handler wired for work_type {work.work_type.value!r}",
                    error_type="ExecutionHandlerNotFound",
                )
            context = ExecutionContext(
                claim_token=claim.claim_token,
                attempt_number=claim.attempt,
                actor=SourceIdentity.system(),  # ADR-054 §2.9: never the SYSTEM_USER_ID row
                clock=self._clock,
                causation_id=work.causation_id,
                correlation_id=self._correlation_id(work),
            )
            outcome = await handler.execute(work, context)
            if not isinstance(outcome, ExecutionOutcome):
                raise HandlerFailure(
                    classification=FailureClassification.UNKNOWN,
                    error_code="HANDLER_INVALID_RESULT",
                    summary="handler returned a non-ExecutionOutcome result",
                )
            return outcome
        except HandlerFailure as exc:
            return exc.to_outcome()
        except Exception as exc:  # noqa: BLE001 — classification boundary
            classification = classify_failure(exc)
            return ExecutionOutcome.failure(
                classification,
                error_code="HANDLER_EXCEPTION",
                error_summary=sanitize_error_summary(str(exc)),
                error_type=type(exc).__name__,
            )

    @staticmethod
    def _correlation_id(work: ExecutionWork) -> CorrelationId:
        """I4: preserve the descriptor's correlation; else deterministic key-derived."""
        if work.correlation_id is not None:
            return work.correlation_id
        return CorrelationId(uuid.uuid5(uuid.NAMESPACE_URL, f"automation:{work.idempotency_key.value}"))

    # ------------------------------------------------------------------ #
    # Tx B — acknowledge                                                 #
    # ------------------------------------------------------------------ #

    async def _ack_outcome(
        self,
        claim: ClaimDescriptor,
        work: ExecutionWork | None,
        outcome: ExecutionOutcome,
        started_at: datetime,
    ) -> ExecutionRunResult:
        now = self._clock.now()
        if outcome.status in TERMINAL_SUCCESS_OUTCOMES:
            result = await self._ack_success(claim, work, outcome, now)
        else:
            policy = resolve_retry_policy(work.retry_policy_key if work is not None else None)
            if outcome.status == ExecutionOutcomeStatus.RETRYABLE_FAILURE:
                if policy.should_retry(claim.attempt, outcome.failure_classification):
                    result = await self._ack_retryable(claim, work, outcome, now, policy)
                else:
                    # Exhausted (max attempts) or classification not on the allowlist → poison.
                    result = await self._ack_permanent(claim, work, outcome, now, policy)
            else:
                # PERMANENT_FAILURE
                result = await self._ack_permanent(claim, work, outcome, now, policy)
        # Only reached when the ack transaction COMMITTED (a failure raises and
        # rolls back) — terminal counters + durations count committed outcomes.
        self._record_ack_metrics(result, claim, started_at, now)
        return result

    def _record_ack_metrics(
        self, result: ExecutionRunResult, claim: ClaimDescriptor, started_at: datetime, now: datetime
    ) -> None:
        """Ack-path metrics (plan §17.2): terminal counters + durations.

        ``claim_latency`` = claim → ack turn-around (anchor ``claim.claimed_at``;
        absent on descriptors built without it — skipped). ``execution_duration``
        = ``started_at`` (Tx A anchor) → ack. Counters map the committed result:
        succeeded (incl. ID3 no-op / obsolete), retryable_failed, permanently_failed.
        """
        if self._metrics is None:
            return
        counter = {
            ExecutionRunStatus.SUCCEEDED: "succeeded_total",
            ExecutionRunStatus.NO_OP_IDEMPOTENT_SUCCESS: "succeeded_total",
            ExecutionRunStatus.OBSOLETE_OR_SKIPPED: "succeeded_total",
            ExecutionRunStatus.RETRYABLE_FAILED: "retryable_failed_total",
            ExecutionRunStatus.PERMANENTLY_FAILED: "permanently_failed_total",
        }.get(result.status)
        if counter is not None:
            self._metrics.increment(counter)
        self._metrics.record_duration("execution_duration", (now - started_at).total_seconds())
        if claim.claimed_at is not None:
            self._metrics.record_duration("claim_latency", (now - claim.claimed_at).total_seconds())

    @staticmethod
    def _job_key(claim: ClaimDescriptor, work: ExecutionWork | None) -> str:
        """Deterministic job_key from the work descriptor or the claim receipt."""
        if work is not None:
            return work.idempotency_key.value
        return claim.execution_key.rsplit("#", 1)[0]

    async def _ack_success(
        self,
        claim: ClaimDescriptor,
        work: ExecutionWork | None,
        outcome: ExecutionOutcome,
        now: datetime,
    ) -> ExecutionRunResult:
        job_key = self._job_key(claim, work)
        try:
            await self._executions.finalize(
                claim.execution_id,
                status=ExecutionAttemptStatus.SUCCEEDED.value,
                completed_at=now,
            )
            await self._emitter.emit_succeeded(
                ExecutionSucceededEvent(
                    event_type=EVENT_EXECUTION_SUCCEEDED,
                    organization_id=claim.organization_id,
                    correlation_id=job_key,
                    occurred_at=now,
                    execution_id=claim.execution_id,
                    execution_key=claim.execution_key,
                    work_type=claim.work_type,
                    work_id=claim.work_id,
                    attempt=claim.attempt,
                    completed_at=now,
                    handler_version=HANDLER_VERSION,
                ),
                causation_id=job_key,
            )
            await self._audit.write(
                AuditEntry(
                    event_name=EVENT_EXECUTION_SUCCEEDED,
                    occurred_at=now,
                    organization_id=claim.organization_id,
                    details={
                        "execution_id": str(claim.execution_id),
                        "execution_key": claim.execution_key,
                        "work_type": claim.work_type,
                        "work_id": claim.work_id,
                        "attempt": claim.attempt,
                        "completed_at": now.isoformat(),
                        "outcome": outcome.status.value,
                    },
                )
            )
            await self._tx.commit()
        except Exception:
            await self._tx.rollback()
            raise
        return ExecutionRunResult(
            status=self._run_status(outcome.status),
            execution_id=claim.execution_id,
            execution_key=claim.execution_key,
            attempt=claim.attempt,
        )

    async def _ack_noop_success(
        self,
        claim: ClaimDescriptor,
        work: ExecutionWork,
        started_at: datetime,
        *,
        reason: str,
    ) -> ExecutionRunResult:
        """ID3: prior attempt already SUCCEEDED → finalize no-op, no handler.

        The no-op still records ack metrics (plan §17.2): it is a committed
        outcome of THIS ack and counts as succeeded exactly once.
        """
        now = self._clock.now()
        try:
            await self._executions.finalize(
                claim.execution_id,
                status=ExecutionAttemptStatus.SUCCEEDED.value,
                completed_at=now,
            )
            await self._emitter.emit_succeeded(
                ExecutionSucceededEvent(
                    event_type=EVENT_EXECUTION_SUCCEEDED,
                    organization_id=claim.organization_id,
                    correlation_id=work.idempotency_key.value,
                    occurred_at=now,
                    execution_id=claim.execution_id,
                    execution_key=claim.execution_key,
                    work_type=claim.work_type,
                    work_id=claim.work_id,
                    attempt=claim.attempt,
                    completed_at=now,
                    handler_version=HANDLER_VERSION,
                ),
                causation_id=work.idempotency_key.value,
            )
            await self._audit.write(
                AuditEntry(
                    event_name=EVENT_EXECUTION_SUCCEEDED,
                    occurred_at=now,
                    organization_id=claim.organization_id,
                    details={
                        "execution_id": str(claim.execution_id),
                        "execution_key": claim.execution_key,
                        "work_type": claim.work_type,
                        "work_id": claim.work_id,
                        "attempt": claim.attempt,
                        "completed_at": now.isoformat(),
                        "outcome": ExecutionOutcomeStatus.NO_OP_IDEMPOTENT_SUCCESS.value,
                        "skipped_reason": reason,
                    },
                )
            )
            await self._tx.commit()
        except Exception:
            await self._tx.rollback()
            raise
        result = ExecutionRunResult(
            status=ExecutionRunStatus.NO_OP_IDEMPOTENT_SUCCESS,
            execution_id=claim.execution_id,
            execution_key=claim.execution_key,
            attempt=claim.attempt,
        )
        self._record_ack_metrics(result, claim, started_at, now)
        return result

    async def _ack_retryable(
        self,
        claim: ClaimDescriptor,
        work: ExecutionWork | None,
        outcome: ExecutionOutcome,
        now: datetime,
        policy: RetryPolicy,
    ) -> ExecutionRunResult:
        """Retryable failure with attempts left: history row + attempt+1 row.

        The history row (this attempt) is finalized RETRYABLE_FAILED with
        ``next_attempt_at=NULL`` — it is the audit trail (R5) and is NEVER
        re-claimed (the claimable scan requires ``next_attempt_at <= now``;
        NULL is never due). The attempt+1 row (PENDING, ``next_attempt_at =
        retry_at``) is created in the SAME transaction — atomic, no duplicate
        (UNIQUE(job_key, attempt) + lookup-first).
        """
        job_key = self._job_key(claim, work)
        retry_at = policy.next_retry_at(now, claim.attempt, jitter_seed=claim.execution_key)
        try:
            await self._executions.finalize(
                claim.execution_id,
                status=ExecutionAttemptStatus.RETRYABLE_FAILED.value,
                completed_at=now,
                next_attempt_at=None,  # history row — never re-claimable
                error_message=outcome.error_summary,
                error_type=outcome.failure_classification.value
                if outcome.failure_classification is not None
                else None,
            )
            next_attempt = claim.attempt + 1
            existing = await self._executions.get_by_key_attempt(job_key, next_attempt)
            if existing is None:
                await self._executions.create(
                    JobExecutionRecord(
                        job_key=job_key,
                        attempt=next_attempt,
                        job_type=claim.work_type,
                        organization_id=claim.organization_id,
                        work_id=claim.work_id,
                        status=ExecutionAttemptStatus.PENDING.value,
                        next_attempt_at=retry_at,
                    )
                )
            await self._emitter.emit_retry_scheduled(
                ExecutionRetryScheduledEvent(
                    event_type=EVENT_EXECUTION_RETRY_SCHEDULED,
                    organization_id=claim.organization_id,
                    correlation_id=job_key,
                    occurred_at=now,
                    execution_id=claim.execution_id,
                    execution_key=claim.execution_key,
                    work_type=claim.work_type,
                    work_id=claim.work_id,
                    attempt=claim.attempt,
                    retry_at=retry_at,
                    failure_classification=outcome.failure_classification.value
                    if outcome.failure_classification is not None
                    else FailureClassification.UNKNOWN.value,
                    error_summary=outcome.error_summary,
                    handler_version=HANDLER_VERSION,
                ),
                causation_id=job_key,
            )
            await self._audit.write(
                AuditEntry(
                    event_name=EVENT_EXECUTION_RETRY_SCHEDULED,
                    occurred_at=now,
                    organization_id=claim.organization_id,
                    details={
                        "execution_id": str(claim.execution_id),
                        "execution_key": claim.execution_key,
                        "work_type": claim.work_type,
                        "work_id": claim.work_id,
                        "attempt": claim.attempt,
                        "retry_attempt": next_attempt,
                        "retry_at": retry_at.isoformat(),
                        "failure_classification": outcome.failure_classification.value
                        if outcome.failure_classification is not None
                        else None,
                        "error_code": outcome.error_code,
                        "error_type": outcome.error_type,
                        "error_summary": outcome.error_summary,
                        "policy": policy.key,
                    },
                )
            )
            await self._tx.commit()
        except Exception:
            await self._tx.rollback()
            raise
        return ExecutionRunResult(
            status=ExecutionRunStatus.RETRYABLE_FAILED,
            execution_id=claim.execution_id,
            execution_key=claim.execution_key,
            attempt=claim.attempt,
            failure_classification=outcome.failure_classification.value
            if outcome.failure_classification is not None
            else None,
            error_summary=outcome.error_summary,
            retry_at=retry_at,
        )

    async def _ack_permanent(
        self,
        claim: ClaimDescriptor,
        work: ExecutionWork | None,
        outcome: ExecutionOutcome,
        now: datetime,
        policy: RetryPolicy,
    ) -> ExecutionRunResult:
        """Poison (R2): PERMANENTLY_FAILED + execution.permanently_failed (+ DLQ).

        The dead-letter row is created in the SAME transaction when a
        ``DeadLetterWriter`` (S8 seam) is wired — part 3 wires
        ``AutomationRecoveryService``; UNIQUE(job_key) prevents duplicates.
        """
        job_key = self._job_key(claim, work)
        classification = (
            outcome.failure_classification.value
            if outcome.failure_classification is not None
            else FailureClassification.UNKNOWN.value
        )
        try:
            await self._executions.finalize(
                claim.execution_id,
                status=ExecutionAttemptStatus.PERMANENTLY_FAILED.value,
                completed_at=now,
                error_message=outcome.error_summary,
                error_type=classification,
            )
            await self._emitter.emit_permanently_failed(
                ExecutionPermanentlyFailedEvent(
                    event_type=EVENT_EXECUTION_PERMANENTLY_FAILED,
                    organization_id=claim.organization_id,
                    correlation_id=job_key,
                    occurred_at=now,
                    execution_id=claim.execution_id,
                    execution_key=claim.execution_key,
                    work_type=claim.work_type,
                    work_id=claim.work_id,
                    attempt=claim.attempt,
                    failure_classification=classification,
                    error_summary=outcome.error_summary,
                    handler_version=HANDLER_VERSION,
                ),
                causation_id=job_key,
            )
            await self._audit.write(
                AuditEntry(
                    event_name=EVENT_EXECUTION_PERMANENTLY_FAILED,
                    occurred_at=now,
                    organization_id=claim.organization_id,
                    details={
                        "execution_id": str(claim.execution_id),
                        "execution_key": claim.execution_key,
                        "work_type": claim.work_type,
                        "work_id": claim.work_id,
                        "attempt": claim.attempt,
                        "failure_classification": classification,
                        "error_code": outcome.error_code,
                        "error_type": outcome.error_type,
                        "error_summary": outcome.error_summary,
                        "max_attempts": policy.max_attempts,
                    },
                )
            )
            if self._dead_letter_writer is not None:
                await self._dead_letter_writer.move_to_dead_letter(
                    job_key=IdempotencyKey(job_key),
                    job_type=claim.work_type,
                    last_error=outcome.error_summary,
                    last_error_type=classification,
                    max_attempts=policy.max_attempts,
                    organization_id=claim.organization_id,
                    execution_id=claim.execution_id,
                    execution_key=claim.execution_key,
                    work_id=claim.work_id,
                    attempt=claim.attempt,
                )
            await self._tx.commit()
        except Exception:
            await self._tx.rollback()
            raise
        return ExecutionRunResult(
            status=ExecutionRunStatus.PERMANENTLY_FAILED,
            execution_id=claim.execution_id,
            execution_key=claim.execution_key,
            attempt=claim.attempt,
            failure_classification=classification,
            error_summary=outcome.error_summary,
        )

    # ------------------------------------------------------------------ #
    # helpers                                                             #
    # ------------------------------------------------------------------ #

    @staticmethod
    def _run_status(outcome_status: ExecutionOutcomeStatus) -> ExecutionRunStatus:
        return {
            ExecutionOutcomeStatus.SUCCEEDED: ExecutionRunStatus.SUCCEEDED,
            ExecutionOutcomeStatus.NO_OP_IDEMPOTENT_SUCCESS: ExecutionRunStatus.NO_OP_IDEMPOTENT_SUCCESS,
            ExecutionOutcomeStatus.OBSOLETE_OR_SKIPPED: ExecutionRunStatus.OBSOLETE_OR_SKIPPED,
            ExecutionOutcomeStatus.RETRYABLE_FAILURE: ExecutionRunStatus.RETRYABLE_FAILED,
            ExecutionOutcomeStatus.PERMANENT_FAILURE: ExecutionRunStatus.PERMANENTLY_FAILED,
        }[outcome_status]
