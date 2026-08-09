"""Automation service contracts — Protocols for the 8 normalized services
(freeze §3 ownership matrix; b5-3-conditions.md §5.1 normalization) plus the
outbound event payload contracts (freeze §5.2).

Contracts only — no implementation (S1.0). Implementations land in S2–S8:
- TaskOrchestrator (S1), AssignmentService (S2), ReminderService (S3),
  EscalationService (S4), ScheduleService (S5), AutomationExecutionService (S6),
  AutomationPolicyService (S7, v1 = code-level registry in policy.py),
  AutomationRecoveryService (S8).

Stdlib-only. Every service depends on ports (ports.py) and domain primitives,
never on foreign repositories.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol, runtime_checkable
from uuid import UUID

from backend.services.automation.domain.enums import (
    ExecutionAttemptStatus,
    TaskPriority,
)
from backend.services.automation.domain.primitives import (
    CausationId,
    CorrelationId,
    IdempotencyKey,
    OrganizationId,
    SourceIdentity,
    require_utc_aware,
)
from backend.services.automation.ports import (
    AssignmentDecision,
    TaskAssignmentContext,
)

# ===========================================================================
# S1 — TaskOrchestrator
# ===========================================================================


@runtime_checkable
class TaskOrchestrator(Protocol):
    """S1: owns ``automation_tasks`` — create, expire, complete, cancel (CAS, I23).

    Assignment fields belong to AssignmentService (S2) — TaskOrchestrator never
    writes assigned_to/assigned_role. One task + its event = one transaction.
    """

    async def create_task(
        self,
        *,
        task_type: str,
        deal_id: UUID,
        organization_id: OrganizationId,
        priority: TaskPriority,
        title: str,
        description: str | None,
        trigger_event_type: str,
        trigger_event_id: UUID,
        correlation_id: CorrelationId,
        causation_id: CausationId,
        due_date: datetime | None = None,
        job_key: IdempotencyKey,
    ) -> UUID:
        """Create a PENDING task (org snapshot I17; job_key UNIQUE ID5)."""
        ...

    async def expire(
        self,
        *,
        task_id: UUID,
        organization_id: OrganizationId,
        due_date: datetime,
        job_key: IdempotencyKey,
    ) -> None:
        """PENDING → EXPIRED (tick; CAS; emits task.expired)."""
        ...

    async def complete(
        self,
        *,
        task_id: UUID,
        organization_id: OrganizationId,
        completed_by: SourceIdentity,
        notes: str | None = None,
        job_key: IdempotencyKey,
    ) -> None:
        """IN_PROGRESS → COMPLETED (CAS; workflow effects stay in Workflow Engine, W3)."""
        ...

    async def cancel(
        self,
        *,
        task_id: UUID,
        organization_id: OrganizationId,
        cancelled_by: SourceIdentity,
        reason: str,
        job_key: IdempotencyKey,
    ) -> None:
        """PENDING/IN_PROGRESS → CANCELLED (CAS; emits task.cancelled)."""
        ...


# ===========================================================================
# S2 — AssignmentService
# ===========================================================================


@runtime_checkable
class AssignmentService(Protocol):
    """S2: owns assignment fields on ``automation_tasks`` only (freeze §3 S2).

    Recipient resolution happens HERE at creation/reassign time (R6/N3), never
    at delivery. Assignment + ``task.assigned`` = one transaction.
    """

    async def assign(
        self,
        *,
        task_id: UUID,
        organization_id: OrganizationId,
        decision: AssignmentDecision,
        actor: SourceIdentity,
        job_key: IdempotencyKey,
    ) -> None:
        """Assign (CAS ``WHERE assigned_to IS NULL``; emits task.assigned)."""
        ...

    async def reassign(
        self,
        *,
        task_id: UUID,
        organization_id: OrganizationId,
        new_assignee_id: UUID,
        actor: SourceIdentity,
        job_key: IdempotencyKey,
    ) -> None:
        """Reassign (CAS ``WHERE assigned_to = :prev``; emits task.assigned(reassigned_from))."""
        ...

    async def resolve_recipient(
        self, context: TaskAssignmentContext
    ) -> AssignmentDecision:
        """Resolve the assignee via AssignmentCandidateProvider + fallbacks."""
        ...


# ===========================================================================
# S3 — ReminderService
# ===========================================================================


@runtime_checkable
class ReminderService(Protocol):
    """S3: owns ``automation_reminders`` — schedule, send, acknowledge, cancel (CAS)."""

    async def schedule_reminder(
        self,
        *,
        reminder_type: str,
        deal_id: UUID,
        organization_id: OrganizationId,
        recipient_user_id: UUID,
        send_at: datetime,
        trigger_event_type: str,
        trigger_event_id: UUID,
        correlation_id: CorrelationId,
        causation_id: CausationId,
        job_key: IdempotencyKey,
        task_id: UUID | None = None,
    ) -> UUID:
        """Create a PENDING reminder (send_at = SlaDeadline.next_day_start − offset)."""
        ...

    async def send_reminder(
        self,
        *,
        reminder_id: UUID,
        organization_id: OrganizationId,
        job_key: IdempotencyKey,
    ) -> None:
        """PENDING → SENT (CAS; reminder + notification request + event in one tx)."""
        ...

    async def acknowledge(
        self,
        *,
        reminder_id: UUID,
        organization_id: OrganizationId,
        acknowledged_by: SourceIdentity,
        job_key: IdempotencyKey,
    ) -> None:
        """Suppress/acknowledge (CAS; emits reminder.acknowledged)."""
        ...

    async def cancel_reminder(
        self,
        *,
        reminder_id: UUID,
        organization_id: OrganizationId,
        reason: str,
        job_key: IdempotencyKey,
    ) -> None:
        """PENDING → CANCELLED (CAS; deal advanced or stale > grace 24h, M8)."""
        ...


# ===========================================================================
# S4 — EscalationService
# ===========================================================================


@runtime_checkable
class EscalationService(Protocol):
    """S4: owns ``automation_escalations`` — trigger, resolve, dismiss (CAS)."""

    async def trigger_escalation(
        self,
        *,
        deal_id: UUID,
        organization_id: OrganizationId,
        level: int,
        trigger_event_id: UUID,
        correlation_id: CorrelationId,
        causation_id: CausationId,
        escalated_to_user_id: UUID | None,
        job_key: IdempotencyKey,
    ) -> UUID:
        """TRIGGERED (escalation + ESCALATION task + notification request in one tx)."""
        ...

    async def resolve(
        self,
        *,
        escalation_id: UUID,
        organization_id: OrganizationId,
        resolution_type: str,
        resolved_by: SourceIdentity,
        notes: str | None = None,
        job_key: IdempotencyKey,
    ) -> None:
        """TRIGGERED → RESOLVED (CAS; emits escalation.resolved)."""
        ...

    async def dismiss(
        self,
        *,
        escalation_id: UUID,
        organization_id: OrganizationId,
        dismissed_by: SourceIdentity,
        notes: str | None = None,
        job_key: IdempotencyKey,
    ) -> None:
        """TRIGGERED → DISMISSED (CAS; emits escalation.resolved(resolution_type=DISMISSED))."""
        ...


# ===========================================================================
# S5 — ScheduleService
# ===========================================================================


@runtime_checkable
class ScheduleService(Protocol):
    """S5: owns ``automation_schedules`` — tick scans, restore, heartbeat (I20/I21).

    Leader election = per-tick transaction-scoped advisory xact lock; tick only
    touches PENDING rows via owner services (CAS in the same tx, I23/S5).
    """

    async def tick(self) -> None:
        """One scheduler tick: advisory lock → due reminders/expiry/backup scans → heartbeat."""
        ...

    async def restore(self) -> None:
        """Restore schedules from ``automation_schedules`` at startup (I21a)."""
        ...

    async def last_heartbeat(self) -> datetime:
        """Return last_run_at (staleness > 120 s → alert, I21b)."""
        ...


# ===========================================================================
# S6 — AutomationExecutionService
# ===========================================================================


@runtime_checkable
class AutomationExecutionService(Protocol):
    """S6: owns ``automation_job_executions`` — execute_job (I22/ID2/ID3).

    EVERY side-effecting action goes through execute_job with a deterministic
    job_key (ID4 grep-invariant). One tx: execution record + action + finalize
    (no lost-ack window). UNIQUE(job_key, attempt); SUCCESS-check skips repeats.
    """

    async def execute_job(
        self,
        *,
        job_key: IdempotencyKey,
        job_type: str,
        action: object,
        organization_id: UUID | None = None,
    ) -> ExecutionAttemptStatus:
        """Execute an action idempotently (attempt N): PENDING → CLAIMED →
        RUNNING → SUCCEEDED | RETRYABLE_FAILED | PERMANENTLY_FAILED (S6 part 1)."""
        ...


# ===========================================================================
# S8 — AutomationRecoveryService
# ===========================================================================


@runtime_checkable
class AutomationRecoveryService(Protocol):
    """S8: owns ``automation_dead_letters`` — DLQ create/resolve (R2/R4, ID7).

    UNIQUE(job_key) — one DLQ row per job_key. Resolve RETRY → execute_job
    attempt+1 (manual, never an automatic retry loop, R4).
    """

    async def move_to_dead_letter(
        self,
        *,
        job_key: IdempotencyKey,
        job_type: str,
        last_error: str,
        last_error_type: str,
        max_attempts: int = 3,
        organization_id: UUID | None = None,
    ) -> UUID:
        """Create PENDING_REVIEW DLQ row (INSERT … ON CONFLICT DO NOTHING)."""
        ...

    async def resolve(
        self,
        *,
        dead_letter_id: UUID,
        resolution: str,  # RETRY | IGNORE
        resolved_by: SourceIdentity,
        notes: str | None = None,
    ) -> None:
        """PENDING_REVIEW → RESOLVED/IGNORED (CAS); RETRY re-enqueues attempt+1."""
        ...


# ===========================================================================
# Outbound event payload contracts (freeze §5.2, v1)
# ===========================================================================
# All events flow through the Transactional Outbox (I10) with mandatory
# correlation_id (I4) + organization_id (I5). Payload fields mirror freeze §5.2
# tables exactly; producers are the services above.


@dataclass(frozen=True, slots=True)
class AutomationEvent:
    """Base outbound event envelope (freeze §5.2 metadata)."""

    event_type: str
    organization_id: UUID
    correlation_id: str
    occurred_at: datetime

    def __post_init__(self) -> None:
        object.__setattr__(self, "occurred_at", require_utc_aware(self.occurred_at, what="occurred_at"))


@dataclass(frozen=True, slots=True)
class TaskCreatedEvent(AutomationEvent):
    """task.created — producer automation-task-orchestrator (S1)."""

    task_id: UUID
    task_type: str
    priority: str
    status: str
    deal_id: UUID | None
    title: str
    description: str | None
    assigned_to: UUID | None
    assigned_role: str | None
    due_date: datetime | None
    trigger_event_type: str
    trigger_event_id: UUID | None
    created_at: datetime

    def __post_init__(self) -> None:
        AutomationEvent.__post_init__(self)
        if self.created_at is not None:
            object.__setattr__(self, "created_at", require_utc_aware(self.created_at, what="created_at"))


@dataclass(frozen=True, slots=True)
class TaskAssignedEvent(AutomationEvent):
    """task.assigned — producer automation-task-orchestrator (S2).

    ``reassigned_from`` carries the previous assignee for reassignments
    (plan §5.2 previous-metadata preservation; None on first assign).
    ``source`` mirrors ``AssignmentSource`` (EXPLICIT / ROLE_POOL / …) and
    ``actor`` the acting user id — additive provenance fields (event_version
    stays 1: additive only, ADR-006 heritage).
    """

    task_id: UUID
    assignee_id: UUID
    role: str | None
    reassigned_from: UUID | None
    source: str | None = None
    actor: str | None = None


@dataclass(frozen=True, slots=True)
class TaskCompletedEvent(AutomationEvent):
    """task.completed — producer automation-task-orchestrator (S1)."""

    task_id: UUID
    completed_by: str
    completed_at: datetime
    notes: str | None

    def __post_init__(self) -> None:
        AutomationEvent.__post_init__(self)
        object.__setattr__(self, "completed_at", require_utc_aware(self.completed_at, what="completed_at"))


@dataclass(frozen=True, slots=True)
class TaskFailedEvent(AutomationEvent):
    """task.failed — producer automation-task-orchestrator (S1/S6)."""

    task_id: UUID
    error_type: str
    error_message: str
    attempts: int


@dataclass(frozen=True, slots=True)
class TaskCancelledEvent(AutomationEvent):
    """task.cancelled — producer automation-task-orchestrator (S1)."""

    task_id: UUID
    cancelled_by: str
    reason: str


@dataclass(frozen=True, slots=True)
class TaskExpiredEvent(AutomationEvent):
    """task.expired — producer automation-task-orchestrator (S1, tick)."""

    task_id: UUID
    due_date: datetime

    def __post_init__(self) -> None:
        AutomationEvent.__post_init__(self)
        object.__setattr__(self, "due_date", require_utc_aware(self.due_date, what="due_date"))


@dataclass(frozen=True, slots=True)
class ReminderSentEvent(AutomationEvent):
    """reminder.sent — producer automation-reminder-service (S3)."""

    reminder_id: UUID
    deal_id: UUID | None
    channel: str | None
    recipient_user_id: UUID
    sent_at: datetime

    def __post_init__(self) -> None:
        AutomationEvent.__post_init__(self)
        object.__setattr__(self, "sent_at", require_utc_aware(self.sent_at, what="sent_at"))


@dataclass(frozen=True, slots=True)
class ReminderAcknowledgedEvent(AutomationEvent):
    """reminder.acknowledged — producer automation-reminder-service (S3)."""

    reminder_id: UUID
    acknowledged_by: str
    at: datetime

    def __post_init__(self) -> None:
        AutomationEvent.__post_init__(self)
        object.__setattr__(self, "at", require_utc_aware(self.at, what="at"))


@dataclass(frozen=True, slots=True)
class EscalationTriggeredEvent(AutomationEvent):
    """escalation.triggered — producer automation-escalation-service (S4)."""

    escalation_id: UUID
    deal_id: UUID | None
    level: int
    escalated_to_role: str | None
    escalated_to_user: UUID | None
    trigger_event_id: UUID | None


@dataclass(frozen=True, slots=True)
class EscalationResolvedEvent(AutomationEvent):
    """escalation.resolved — producer automation-escalation-service (S4)."""

    escalation_id: UUID
    resolution_type: str
    resolved_by: str
    notes: str | None


# ===========================================================================
# S6 — Execution lifecycle events (durable claiming observability, plan §7.2)
# ===========================================================================
# Frozen outbound contracts for the execution state machine (S6 part 1):
# claimed / started / succeeded / retry_scheduled / permanently_failed /
# recovered / dead_letter.created. Emitted by AutomationExecutionService (S6)
# / AutomationRecoveryService (S8) in the SAME transaction as the state change
# (I10 — Transactional Outbox). organization_id is NULLABLE here (O6): system
# jobs (org-less executions) emit events without an org — the base AutomationEvent
# type is relaxed ONLY for execution events, which are org-preserving.


@dataclass(frozen=True, slots=True)
class ExecutionEvent(AutomationEvent):
    """Base execution-lifecycle event (S6).

    Relaxes ``organization_id`` to nullable (O6): system-wide executions
    (org NULL) emit events without an org scope.
    """

    organization_id: UUID | None


@dataclass(frozen=True, slots=True)
class ExecutionClaimedEvent(ExecutionEvent):
    """execution.claimed — a worker claimed the execution (lease held)."""

    execution_id: UUID
    execution_key: str
    work_type: str
    work_id: str | None
    attempt: int
    claimed_by: str
    claim_expires_at: datetime
    scheduled_for: datetime | None
    handler_version: str

    def __post_init__(self) -> None:
        AutomationEvent.__post_init__(self)
        object.__setattr__(
            self, "claim_expires_at", require_utc_aware(self.claim_expires_at, what="claim_expires_at")
        )
        object.__setattr__(self, "scheduled_for", require_utc_aware(self.scheduled_for, what="scheduled_for"))


@dataclass(frozen=True, slots=True)
class ExecutionStartedEvent(ExecutionEvent):
    """execution.started — handler began running (claim confirmed)."""

    execution_id: UUID
    execution_key: str
    work_type: str
    work_id: str | None
    attempt: int
    claimed_by: str
    started_at: datetime
    handler_version: str

    def __post_init__(self) -> None:
        AutomationEvent.__post_init__(self)
        object.__setattr__(self, "started_at", require_utc_aware(self.started_at, what="started_at"))


@dataclass(frozen=True, slots=True)
class ExecutionSucceededEvent(ExecutionEvent):
    """execution.succeeded — terminal success (SUCCESS-check target, ID3)."""

    execution_id: UUID
    execution_key: str
    work_type: str
    work_id: str | None
    attempt: int
    completed_at: datetime
    handler_version: str

    def __post_init__(self) -> None:
        AutomationEvent.__post_init__(self)
        object.__setattr__(self, "completed_at", require_utc_aware(self.completed_at, what="completed_at"))


@dataclass(frozen=True, slots=True)
class ExecutionRetryScheduledEvent(ExecutionEvent):
    """execution.retry_scheduled — retryable failure; backoff scheduled (R1)."""

    execution_id: UUID
    execution_key: str
    work_type: str
    work_id: str | None
    attempt: int
    retry_at: datetime
    failure_classification: str
    error_summary: str | None
    handler_version: str

    def __post_init__(self) -> None:
        AutomationEvent.__post_init__(self)
        object.__setattr__(self, "retry_at", require_utc_aware(self.retry_at, what="retry_at"))


@dataclass(frozen=True, slots=True)
class ExecutionPermanentlyFailedEvent(ExecutionEvent):
    """execution.permanently_failed — poison / max attempts (R2 → DLQ)."""

    execution_id: UUID
    execution_key: str
    work_type: str
    work_id: str | None
    attempt: int
    failure_classification: str
    error_summary: str | None
    handler_version: str


@dataclass(frozen=True, slots=True)
class ExecutionRecoveredEvent(ExecutionEvent):
    """execution.recovered — recovery (S8) reclaimed/re-queued an expired claim.

    ``recovery_owner`` is the recovery worker that acted; ``recovered_from``
    is the stale state the execution was in (CLAIMED/RUNNING/ABANDONED).
    """

    execution_id: UUID
    execution_key: str
    work_type: str
    work_id: str | None
    attempt: int
    recovery_owner: str
    recovered_from: str
    scheduled_for: datetime | None
    handler_version: str

    def __post_init__(self) -> None:
        AutomationEvent.__post_init__(self)
        # scheduled_for is Optional — None means "no retry scheduled" (recovery
        # abandon path); only validate when a value is present.
        if self.scheduled_for is not None:
            object.__setattr__(
                self, "scheduled_for", require_utc_aware(self.scheduled_for, what="scheduled_for")
            )


@dataclass(frozen=True, slots=True)
class DeadLetterCreatedEvent(ExecutionEvent):
    """dead_letter.created — execution moved to ``automation_dead_letters`` (S8, R2)."""

    execution_id: UUID
    execution_key: str
    work_type: str
    work_id: str | None
    attempt: int
    dead_letter_id: UUID
    failure_classification: str
    error_summary: str | None


# Event type constants (freeze §5.2). Added to backend/core/domain_events.py
# at P8/B5.5 (freeze §5: «Названия добавляются … при B5.5» — NOT before).
EVENT_TASK_CREATED = "task.created"
EVENT_TASK_ASSIGNED = "task.assigned"
EVENT_TASK_COMPLETED = "task.completed"
EVENT_TASK_FAILED = "task.failed"
EVENT_TASK_CANCELLED = "task.cancelled"
EVENT_TASK_EXPIRED = "task.expired"
EVENT_REMINDER_SENT = "reminder.sent"
EVENT_REMINDER_ACKNOWLEDGED = "reminder.acknowledged"
EVENT_ESCALATION_TRIGGERED = "escalation.triggered"
EVENT_ESCALATION_RESOLVED = "escalation.resolved"
EVENT_EXECUTION_CLAIMED = "execution.claimed"
EVENT_EXECUTION_STARTED = "execution.started"
EVENT_EXECUTION_SUCCEEDED = "execution.succeeded"
EVENT_EXECUTION_RETRY_SCHEDULED = "execution.retry_scheduled"
EVENT_EXECUTION_PERMANENTLY_FAILED = "execution.permanently_failed"
EVENT_EXECUTION_RECOVERED = "execution.recovered"
EVENT_DEAD_LETTER_CREATED = "dead_letter.created"
