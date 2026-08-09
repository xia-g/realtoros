"""Execution handler adapters (S6 part 2) — wire work types to owner services.

Each handler is a STATELESS adapter: it receives the immutable
``ExecutionWork`` + ``ExecutionContext`` (domain/execution.py) and delegates to
the OWNER service (freeze §3 ownership matrix) through that service's existing
claim contracts — NEVER duplicating lifecycle logic, NEVER touching the
execution lifecycle (claim/finalize/retry are the AutomationExecutionService's
job), NEVER mutating workflow/assignment aggregates (I24/I25).

- ``ReminderExecutionHandler`` — ``reminder_trigger`` → ReminderService
  (``send_reminder``, S3). The frozen lifecycle has NO separate suppressed
  state (freeze §4.2): CANCELLED IS the suppressed terminal state, and a
  suppressed reminder is NEVER sent. The handler therefore translates the
  service's deterministic ``InvalidLifecycleTransition`` (reminder not
  PENDING) into ``obsolete_or_skipped`` — terminal success, never retried
  (retrying cannot un-suppress). Already-SENT reminders are an idempotent
  no-op inside ReminderService (N4 dedup) — the handler returns success after
  the service's transaction commits ("ack только после reminder tx успеха").
  Org is preserved (I17); the I4 chain for the send path is anchored on the
  deterministic job_key (ReminderService design: correlation_id = job_key).
- ``EscalationExecutionHandler`` — ``escalation_trigger`` →
  EscalationService (``trigger_escalation``, S4). The frozen escalation key
  (ID1: ``escalation:{deal_id}:{stage_key}:{level}:{trigger_event_id}``) is
  the deterministic parameter carrier — the handler PARSES it (never dynamic
  import; the key format is frozen). ``trigger_escalation`` is idempotent on
  the same job_key (duplicate → existing escalation, no second notification
  request); traceability (I4) is preserved from the context with a
  deterministic key-derived fallback (stable across retries).
- ``ScheduleFireExecutionHandler`` — ``schedule_fire`` → schedule repository
  ``touch_heartbeat`` (S5c). SCHEDULER INFRASTRUCTURE ONLY, deliberately NO
  business logic: the generic dispatch callback persists the durable
  occurrence (S5c) and this handler records the I21b heartbeat
  (``last_run_at``) on the canonical ``automation_schedules`` row. A
  missing/inactive schedule row means the fire is stale →
  ``obsolete_or_skipped`` (terminal, never retried); an unwired repository is
  a permanent dependency rejection (poison → DLQ, visible to ops). Business
  consumers register their own work types in later slices.
- ``SLAOverdueScanHandler`` — ``sla_overdue_scan`` (P6a): the backup SLA
  breach scan. System-wide work (O6, organization_id MUST be None); reads
  open ``deal_slas`` candidates through the read gateway in bounded batches,
  applies the I19 boundary (``SlaDeadline``), resolves per-deal org (I17,
  org-less → skip + audit), and emits the SLA-owned ``sla.breached`` event
  through the canonical SLAService path (status-guarded CAS — at most once per
  SLA). Outcomes: succeeded after bounded batches; dependency-not-wired →
  permanent rejection (visible poison); transient DB/emitter failures
  propagate (S6 ``classify_failure`` → retryable). Production instance wiring
  (session-bound reader/emitter/deal gateway) happens in P6b via
  ``handler_instances``.

Both handlers return classified ``ExecutionOutcome`` values; failures are
attributed via ``HandlerFailure`` (failure.py) with sanitized summaries.
"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING
from uuid import UUID

from backend.services.automation.contracts import EscalationService, ReminderService
from backend.services.automation.domain.execution import (
    WORK_TYPE_REGISTRY,
    ExecutionContext,
    ExecutionHandler,
    ExecutionHandlerCls,
    ExecutionOutcome,
    ExecutionWork,
    WorkType,
)
from backend.services.automation.domain.failure import FailureClassification, HandlerFailure
from backend.services.automation.domain.primitives import (
    CausationId,
    CorrelationId,
    IdempotencyKey,
)
from backend.services.automation.errors import AutomationNotFound, InvalidLifecycleTransition
from backend.services.automation.ports import UTCClock
from backend.services.automation.sla.scan import SLAOverdueScanHandler

#: Frozen escalation-key prefix (ID1): ``escalation:{deal_id}:{stage_key}:{level}:{trigger_event_id}``.
ESCALATION_KEY_PREFIX = "escalation"


if TYPE_CHECKING:
    # Annotation-only (``from __future__ import annotations``) — the handler
    # never touches the repository port at import time.
    from backend.services.automation.repositories import AutomationScheduleRepository


def _parse_escalation_job_key(key: str) -> tuple[UUID, str, int, UUID]:
    """Parse the frozen escalation idempotency key (ID1).

    Segments are charset-restricted by ``IdempotencyKey.escalation``
    (``[A-Za-z0-9_-]`` per segment, colons only as separators), so a plain
    ``split(":")`` is unambiguous: prefix / deal_id / stage_key / level /
    trigger_event_id.

    Raises:
        ValueError: the key does not match the frozen format.
    """
    parts = key.split(":")
    if len(parts) != 5 or parts[0] != ESCALATION_KEY_PREFIX:
        raise ValueError(
            f"Escalation job_key must match '{ESCALATION_KEY_PREFIX}:{{deal_id}}:{{stage_key}}:{{level}}:{{trigger_event_id}}' (ID1), got {key!r}"
        )
    deal_id = UUID(parts[1])
    trigger_event_id = UUID(parts[4])
    try:
        level = int(parts[3])
    except ValueError as exc:
        raise ValueError(f"Escalation job_key level is not an int: {parts[3]!r}") from exc
    if level < 1:
        raise ValueError(f"Escalation job_key level must be >= 1, got {level}")
    return deal_id, parts[2], level, trigger_event_id


class ReminderExecutionHandler:
    """``reminder_trigger`` handler — delegates to ReminderService.send_reminder (S3).

    Stateless: constructed with the ReminderService (frozen Protocol); one
    instance may serve any number of executions.
    """

    def __init__(self, *, reminder_service: ReminderService | None = None, **_: object) -> None:
        self._reminders = reminder_service

    async def execute(self, work: ExecutionWork, context: ExecutionContext) -> ExecutionOutcome:
        org = work.organization_id
        if org is None:
            # I17: reminders are org-scoped — org-less reminder work is a caller bug.
            raise HandlerFailure(
                classification=FailureClassification.ORGANIZATION_MISMATCH,
                error_code="REMINDER_WORK_WITHOUT_ORG",
                summary="reminder work requires an organization snapshot (I17)",
            )
        if self._reminders is None:
            raise HandlerFailure(
                classification=FailureClassification.PERMANENT_DEPENDENCY_REJECTION,
                error_code="REMINDER_SERVICE_NOT_WIRED",
                summary="ReminderService is not wired into the execution handler",
            )
        try:
            reminder_id = UUID(work.work_id)
        except (ValueError, TypeError, AttributeError) as exc:
            raise HandlerFailure(
                classification=FailureClassification.INVALID_PAYLOAD,
                error_code="REMINDER_WORK_INVALID_WORK_ID",
                summary=f"work_id is not a UUID: {work.work_id!r}",
            ) from exc
        job_key = IdempotencyKey(work.idempotency_key.value)
        try:
            # PENDING → SENT (CAS) + notification request + reminder.sent, ONE
            # transaction inside ReminderService; returning success here means
            # the reminder transaction COMMITTED (ack after tx success).
            await self._reminders.send_reminder(
                reminder_id=reminder_id,
                organization_id=org,
                job_key=job_key,
            )
        except InvalidLifecycleTransition:
            # Freeze §4.2: CANCELLED == suppressed. A suppressed reminder is
            # never sent — the work is obsolete (terminal skip), NOT retryable.
            return ExecutionOutcome.obsolete()
        return ExecutionOutcome.succeeded()


class EscalationExecutionHandler:
    """``escalation_trigger`` handler — delegates to EscalationService.trigger_escalation (S4).

    Stateless. Parameters travel in the FROZEN idempotency key (ID1) — the
    handler parses them deterministically (no dynamic import, no payload
    column in v1).
    """

    def __init__(self, *, escalation_service: EscalationService | None = None, **_: object) -> None:
        self._escalations = escalation_service

    async def execute(self, work: ExecutionWork, context: ExecutionContext) -> ExecutionOutcome:
        org = work.organization_id
        if org is None:
            raise HandlerFailure(
                classification=FailureClassification.ORGANIZATION_MISMATCH,
                error_code="ESCALATION_WORK_WITHOUT_ORG",
                summary="escalation work requires an organization snapshot (I17)",
            )
        if self._escalations is None:
            raise HandlerFailure(
                classification=FailureClassification.PERMANENT_DEPENDENCY_REJECTION,
                error_code="ESCALATION_SERVICE_NOT_WIRED",
                summary="EscalationService is not wired into the execution handler",
            )
        try:
            deal_id, _stage_key, level, trigger_event_id = _parse_escalation_job_key(
                work.idempotency_key.value
            )
        except (ValueError, TypeError) as exc:
            raise HandlerFailure(
                classification=FailureClassification.INVALID_PAYLOAD,
                error_code="ESCALATION_KEY_UNPARSEABLE",
                summary=str(exc),
            ) from exc
        if work.work_id is not None and work.work_id != str(deal_id):
            raise HandlerFailure(
                classification=FailureClassification.INVALID_PAYLOAD,
                error_code="ESCALATION_WORK_ID_MISMATCH",
                summary=f"work_id {work.work_id!r} does not match the deal_id in the job_key",
            )
        # I4: preserve context traceability; deterministic key-derived fallback
        # (same job_key → same correlation across attempts/retries).
        correlation_id = context.correlation_id or CorrelationId(
            uuid.uuid5(uuid.NAMESPACE_URL, f"automation:{work.idempotency_key.value}")
        )
        causation_id = context.causation_id or CausationId(correlation_id.value)
        job_key = IdempotencyKey(work.idempotency_key.value)
        # TRIGGERED + notification request + escalation.triggered in ONE
        # transaction (S4); duplicate job_key → existing escalation, no second
        # request (ID5/N4) — the escalation is triggered at most once.
        await self._escalations.trigger_escalation(
            deal_id=deal_id,
            organization_id=org,
            level=level,
            trigger_event_id=trigger_event_id,
            correlation_id=correlation_id,
            causation_id=causation_id,
            escalated_to_user_id=None,
            job_key=job_key,
        )
        return ExecutionOutcome.succeeded()


class ScheduleFireExecutionHandler:
    """``schedule_fire`` handler — I21b heartbeat on the canonical schedule row (S5c).

    SCHEDULER INFRASTRUCTURE ONLY — deliberately no business logic (S5c rule:
    business consumers wire their own work types in later slices; the generic
    dispatch callback only persists the durable occurrence). ``work.work_id``
    is the canonical ``schedule_key``; the handler touches ``last_run_at``
    through the schedule repository PORT (never the ORM directly).

    Outcomes:
    - repository unwired → ``PERMANENT_DEPENDENCY_REJECTION`` (poison → DLQ,
      visible to ops — the occurrence can never be processed);
    - canonical row missing / inactive → ``obsolete_or_skipped`` (stale fire,
      terminal, never retried — retrying cannot resurrect a deleted schedule);
    - heartbeat committed → ``succeeded``.
    """

    def __init__(
        self,
        *,
        schedule_repository: AutomationScheduleRepository | None = None,
        **_: object,
    ) -> None:
        self._schedules = schedule_repository

    async def execute(self, work: ExecutionWork, context: ExecutionContext) -> ExecutionOutcome:
        if self._schedules is None:
            raise HandlerFailure(
                classification=FailureClassification.PERMANENT_DEPENDENCY_REJECTION,
                error_code="SCHEDULE_REPOSITORY_NOT_WIRED",
                summary="schedule repository is not wired into the schedule-fire handler",
            )
        try:
            await self._schedules.touch_heartbeat(
                work.work_id,
                last_run_at=(context.clock or UTCClock()).now(),
            )
        except AutomationNotFound:
            # Stale fire: the canonical schedule is gone/inactive — terminal
            # skip, never retried (S5c misfire semantics).
            return ExecutionOutcome.obsolete()
        return ExecutionOutcome.succeeded()


# ---------------------------------------------------------------------------
# Registry wiring (S6 part 2 — replaces the part-1 None stubs)
# ---------------------------------------------------------------------------


def wire_work_type_registry(
    registry: dict[WorkType, ExecutionHandlerCls | None] = WORK_TYPE_REGISTRY,
) -> dict[WorkType, ExecutionHandlerCls | None]:
    """Wire the closed work-type registry to handler CLASSES (no dynamic import).

    Values are handler classes — the AutomationExecutionService instantiates
    them per execution with its dependencies (``**``-tolerant constructors let
    one construction call serve all handlers). Idempotent; runs at import.
    """
    registry[WorkType.REMINDER_TRIGGER] = ReminderExecutionHandler
    registry[WorkType.ESCALATION_TRIGGER] = EscalationExecutionHandler
    registry[WorkType.SCHEDULE_FIRE] = ScheduleFireExecutionHandler
    # P6a — the backup SLA overdue scan (deps injected by P6b wiring or tests).
    registry[WorkType.SLA_OVERDUE_SCAN] = SLAOverdueScanHandler
    return registry


wire_work_type_registry()
