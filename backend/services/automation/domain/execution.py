"""Execution work model (S6 part 1) — ``ExecutionWork`` descriptor + work-type registry.

Stdlib-only, frozen, no ORM leakage. Implements the durable-claiming work model
(plan §7.2, freeze I22/I23/I18):

- ``WorkType`` — the CLOSED registry of initial work types. Dispatch is a
  registry lookup keyed by this enum (part 2 wires handlers); NEVER a dynamic
  import by arbitrary string (S6 part 1 scope rule).
- ``ExecutionWork`` — the immutable descriptor for a unit of execution work:
  what to run (work_type / work_id / handler_version), when (scheduled_for),
  under which org (O6: None = approved system-wide), and the idempotency /
  traceability keys (ID1/I4).

Persistence mapping (migration 055, documented there): ``work_type`` →
``automation_job_executions.job_type``, ``work_id`` → ``work_id``, ``scheduled_for``
→ ``next_attempt_at``, ``idempotency_key`` → ``job_key``, ``execution_key`` is
derived as ``{idempotency_key}#{attempt}`` (UNIQUE(job_key, attempt) identifies
an execution), ``organization_id`` → ``organization_id``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from uuid import UUID

from backend.services.automation.domain.primitives import (
    CausationId,
    CorrelationId,
    IdempotencyKey,
    require_utc_aware,
)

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


#: The registry — every known work type, mapped to its handler. Handlers are
#: ``None`` until S6 part 2 wires the AutomationExecutionService dispatch table.
#: Adding a work type = adding a member here (and a handler in part 2) — there
#: is no other path for an execution to reach a handler.
WORK_TYPE_REGISTRY: dict[WorkType, None] = {
    WorkType.REMINDER_TRIGGER: None,
    WorkType.ESCALATION_TRIGGER: None,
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
