"""Execution work model (S6) — ``ExecutionWork`` descriptor + work-type registry.

Stdlib-only, frozen, no ORM leakage. Implements the durable-claiming work model
(plan §7.2, freeze I22/I23/I18):

- ``WorkType`` — the CLOSED registry of initial work types. Dispatch is a
  registry lookup keyed by this enum (part 2 wires handlers); NEVER a dynamic
  import by arbitrary string (S6 part 1 scope rule).
- ``ExecutionWork`` — the immutable descriptor for a unit of execution work:
  what to run (work_type / work_id / handler_version), when (scheduled_for),
  under which org (O6: None = approved system-wide), and the idempotency /
  traceability keys (ID1/I4).
- ``ExecutionContext`` / ``ExecutionOutcome`` / ``ExecutionHandler`` — the
  S6 part 2 handler contract: a handler receives the immutable work descriptor
  + execution context (claim token, attempt, actor, clock, traceability) and
  returns a classified outcome. Handlers are stateless adapters; the
  AutomationExecutionService owns the attempt lifecycle around them.

Persistence mapping (migration 055, documented there): ``work_type`` →
``automation_job_executions.job_type``, ``work_id`` → ``work_id``, ``scheduled_for``
→ ``next_attempt_at``, ``idempotency_key`` → ``job_key``, ``execution_key`` is
derived as ``{idempotency_key}#{attempt}`` (UNIQUE(job_key, attempt) identifies
an execution), ``organization_id`` → ``organization_id``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Protocol, runtime_checkable
from uuid import UUID

from backend.services.automation.domain.failure import FailureClassification
from backend.services.automation.domain.primitives import (
    CausationId,
    CorrelationId,
    IdempotencyKey,
    SourceIdentity,
    require_utc_aware,
)
from backend.services.automation.ports import Clock

# ---------------------------------------------------------------------------
# Work-type registry (closed set — no dynamic import by arbitrary string)
# ---------------------------------------------------------------------------


class WorkType(StrEnum):
    """Initial execution work types (S6 part 1 registry).

    Handlers are wired into the registry in S6 part 2 (AutomationExecutionService).
    Any string outside this enum is rejected at ``ExecutionWork`` construction —
    dispatch NEVER resolves work types via import/getattr by name.
    """

    #: Fire a due reminder (handler: ReminderService.send_reminder, part 2).
    REMINDER_TRIGGER = "reminder_trigger"
    #: Fire a due escalation (handler: EscalationService.trigger_escalation, part 2).
    ESCALATION_TRIGGER = "escalation_trigger"
    #: A schedule occurrence fired (handler: ScheduleFireExecutionHandler, S5c —
    #: scheduler-infrastructure heartbeat, NO business logic). Generic dispatch
    #: persists the durable occurrence; business consumers wire their own work
    #: types in later slices.
    SCHEDULE_FIRE = "schedule_fire"
    #: Backup SLA overdue scan (handler: SLAOverdueScanHandler, P6a) — a
    #: system-wide (O6) periodic scan over deal_slas that identifies newly
    #: overdue SLAs per I19 and emits the SLA-owned ``sla.breached`` event
    #: through the canonical SLAService path. Allowlisted system-wide work:
    #: ``organization_id`` MUST be None (the scan is not org-scoped).
    SLA_OVERDUE_SCAN = "sla_overdue_scan"


# ---------------------------------------------------------------------------
# Execution handler contract (S6 part 2)
# ---------------------------------------------------------------------------


class ExecutionOutcomeStatus(StrEnum):
    """Handler outcome kinds (S6 part 2).

    The handler expresses WHAT happened; the AutomationExecutionService decides
    the DB transition (SUCCEEDED / RETRYABLE_FAILED / PERMANENTLY_FAILED):

    - ``SUCCEEDED`` — the work's side effect ran and committed.
    - ``NO_OP_IDEMPOTENT_SUCCESS`` — the work was ALREADY done (duplicate
      delivery / repeated execution): terminal success, nothing to redo.
    - ``OBSOLETE_OR_SKIPPED`` — the work is no longer valid (reminder
      suppressed/cancelled, deal advanced): terminal success, deliberately
      skipped — NEVER retried (retrying cannot un-suppress).
    - ``RETRYABLE_FAILURE`` — failed but retryable (R1 allowlist); the policy
      decides whether a backoff retry is scheduled or the attempt is exhausted.
    - ``PERMANENT_FAILURE`` — poison / non-retryable (R2 → DLQ).
    """

    SUCCEEDED = "succeeded"
    NO_OP_IDEMPOTENT_SUCCESS = "no_op_idempotent_success"
    OBSOLETE_OR_SKIPPED = "obsolete_or_skipped"
    RETRYABLE_FAILURE = "retryable_failure"
    PERMANENT_FAILURE = "permanent_failure"


#: Terminal-success outcome kinds — finalize as SUCCEEDED (no retry).
TERMINAL_SUCCESS_OUTCOMES: frozenset[ExecutionOutcomeStatus] = frozenset(
    {
        ExecutionOutcomeStatus.SUCCEEDED,
        ExecutionOutcomeStatus.NO_OP_IDEMPOTENT_SUCCESS,
        ExecutionOutcomeStatus.OBSOLETE_OR_SKIPPED,
    }
)


@dataclass(frozen=True, slots=True)
class ExecutionOutcome:
    """Classified handler result (S6 part 2).

    Failure details (``failure_classification`` / ``error_code`` /
    ``error_summary`` / ``error_type``) are preserved on retryable and
    permanent outcomes; summaries are sanitized (no secrets/payload dumps,
    see ``sanitize_error_summary``).
    """

    status: ExecutionOutcomeStatus
    failure_classification: FailureClassification | None = None
    error_code: str | None = None
    error_summary: str | None = None
    error_type: str | None = None

    def __post_init__(self) -> None:
        if self.status in (
            ExecutionOutcomeStatus.RETRYABLE_FAILURE,
            ExecutionOutcomeStatus.PERMANENT_FAILURE,
        ) and self.failure_classification is None:
            raise ValueError(
                f"ExecutionOutcome {self.status.value} requires a failure_classification"
            )

    @classmethod
    def succeeded(cls) -> "ExecutionOutcome":
        return cls(status=ExecutionOutcomeStatus.SUCCEEDED)

    @classmethod
    def no_op(cls) -> "ExecutionOutcome":
        return cls(status=ExecutionOutcomeStatus.NO_OP_IDEMPOTENT_SUCCESS)

    @classmethod
    def obsolete(cls) -> "ExecutionOutcome":
        return cls(status=ExecutionOutcomeStatus.OBSOLETE_OR_SKIPPED)

    @classmethod
    def failure(
        cls,
        classification: FailureClassification,
        *,
        error_code: str | None = None,
        error_summary: str | None = None,
        error_type: str | None = None,
    ) -> "ExecutionOutcome":
        from backend.services.automation.domain.failure import (
            is_retryable_classification,
            sanitize_error_summary,
        )

        status = (
            ExecutionOutcomeStatus.RETRYABLE_FAILURE
            if is_retryable_classification(classification)
            else ExecutionOutcomeStatus.PERMANENT_FAILURE
        )
        return cls(
            status=status,
            failure_classification=classification,
            error_code=error_code,
            error_summary=sanitize_error_summary(error_summary),
            error_type=error_type,
        )


@dataclass(frozen=True, slots=True)
class ExecutionContext:
    """Per-execution handler context (S6 part 2).

    - ``claim_token`` — the lease token that authorized this execution (the
      handler MUST NOT re-claim; the service already validated it).
    - ``attempt_number`` — which attempt of the job this is (1-based).
    - ``actor`` — the acting identity (system actor by default, ADR-054 §2.9:
      system actions never impersonate the SYSTEM_USER_ID user row).
    - ``clock`` — UTC time source (I18/T5); handlers never import datetime.now.
    - ``causation_id`` / ``correlation_id`` — I4 traceability. The service
      fills them from the work descriptor; when absent (claim-reconstructed
      work), deterministic derivations from the job_key are supplied so
      handlers always see stable traceability.
    """

    claim_token: str
    attempt_number: int
    actor: SourceIdentity = field(default_factory=SourceIdentity.system)
    clock: Clock | None = None
    causation_id: CausationId | None = None
    correlation_id: CorrelationId | None = None


@runtime_checkable
class ExecutionHandler(Protocol):
    """A unit of execution work (S6 part 2) — stateless, scoped per execution.

    ``execute`` receives the immutable work descriptor + execution context and
    returns a classified ``ExecutionOutcome``. Handlers delegate to the owner
    services (ReminderService / EscalationService, freeze §3) through their
    existing claim contracts; they NEVER touch the execution lifecycle (no
    claim / finalize / retry logic — that is the AutomationExecutionService's
    job) and NEVER mutate workflow/assignment aggregates (I24/I25).

    Failure attribution: raise ``HandlerFailure`` (failure.py) with a stable
    classification + sanitized summary, or return a failure ``ExecutionOutcome``.
    """

    async def execute(self, work: "ExecutionWork", context: ExecutionContext) -> ExecutionOutcome:
        """Run the work; return the classified outcome (never None)."""
        ...


#: Registry value type: the handler CLASS for a work type (instantiated per
#: execution by the AutomationExecutionService with its dependencies). Wired
#: in ``handlers.py`` (S6 part 2) — no dynamic import by string.
ExecutionHandlerCls = type[ExecutionHandler]

#: The registry — every known work type, mapped to its handler class. Values
#: are ``None`` until ``handlers.py`` wiring runs (S6 part 2). Adding a work
#: type = adding a member here (and a handler in part 2) — there is no other
#: path for an execution to reach a handler.
WORK_TYPE_REGISTRY: dict[WorkType, ExecutionHandlerCls | None] = {
    WorkType.REMINDER_TRIGGER: None,
    WorkType.ESCALATION_TRIGGER: None,
    WorkType.SCHEDULE_FIRE: None,
    # Wired in handlers.py (P6a) — SLAOverdueScanHandler.
    WorkType.SLA_OVERDUE_SCAN: None,
}


def resolve_work_type(value: str | WorkType) -> WorkType:
    """Resolve a work-type string against the closed registry.

    Raises:
        ValueError: if ``value`` is not a registered work type (typo, arbitrary
        string, or a work type that has not been added to the registry).
    """
    if isinstance(value, WorkType):
        return value
    try:
        return WorkType(value)
    except ValueError as exc:
        raise ValueError(
            f"Unknown work type {value!r} — registry: "
            f"{sorted(wt.value for wt in WORK_TYPE_REGISTRY)}"
        ) from exc


# ---------------------------------------------------------------------------
# ExecutionWork descriptor
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ExecutionWork:
    """Immutable descriptor of one unit of execution work (S6 part 1).

    Fields:
        work_type: registered work type (closed registry, see ``WorkType``).
        work_id: the aggregate the work refers to (reminder id, escalation id,
            sla id, …) — the handler's target; NOT the idempotency key.
        organization_id: org snapshot (O6); None ONLY for approved system-wide
            work (system rows are queried through the system scope paths).
        scheduled_for: when the work becomes due (UTC, I18); persisted as
            ``next_attempt_at``.
        idempotency_key: deterministic key (freeze ID1) — UNIQUE(job_key,
            attempt) backstop (ID2); the same key + attempt can never run twice.
        execution_key: identity of THIS execution, derived
            ``{idempotency_key}#{attempt}`` when not provided.
        handler_version: version of the handler to run (default ``"v1"``).
        causation_id / correlation_id: traceability (I4) — the trigger event
            id and the correlation chain id.
        payload_ref: reference to the work payload (aggregate read-model or
            event id); v1 keeps the payload in the owner aggregate and stores
            only this reference.
        retry_policy_key: backoff policy (R1: ``"default"`` 1/5/15 min);
            None = the default policy.
    """

    work_type: WorkType
    work_id: str
    organization_id: UUID | None
    scheduled_for: datetime
    idempotency_key: IdempotencyKey
    execution_key: str | None = None
    handler_version: str = "v1"
    causation_id: CausationId | None = None
    correlation_id: CorrelationId | None = None
    payload_ref: str | None = None
    retry_policy_key: str | None = None

    def __post_init__(self) -> None:
        # Work types are a closed registry — reject arbitrary strings early.
        object.__setattr__(self, "work_type", resolve_work_type(self.work_type))
        if not isinstance(self.work_id, str) or not self.work_id:
            raise ValueError("ExecutionWork.work_id must be a non-empty string")
        if not isinstance(self.idempotency_key, IdempotencyKey):
            raise TypeError(
                "ExecutionWork.idempotency_key must be an IdempotencyKey (ID1)"
            )
        object.__setattr__(
            self,
            "scheduled_for",
            require_utc_aware(self.scheduled_for, what="scheduled_for"),
        )
        if self.execution_key is None:
            # Initial execution is attempt 1; UNIQUE(job_key, attempt) identifies it.
            object.__setattr__(
                self,
                "execution_key",
                f"{self.idempotency_key}#1",
            )
