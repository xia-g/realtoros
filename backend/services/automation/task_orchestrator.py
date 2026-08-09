"""TaskOrchestrator — S1 application entry point owning ``automation_tasks``.

Stdlib-only application service (contracts.py S1). Implements the frozen
``TaskOrchestrator`` Protocol: create / expire / complete / cancel with CAS
lifecycle transitions (I23), deterministic job_key idempotency (ID5/I22), org
snapshot validation (I17), actor validation (ADR-054 §2.9), outbox events +
audit, and the transaction boundary (commit/rollback — repositories flush only).

Dependencies are PORTS (repositories.py / ports.py) plus three small seams
defined here (stdlib-only, no infrastructure imports):
- ``TaskEventEmitter`` — writes the frozen task.* event payloads into the
  Transactional Outbox (I10) in the SAME transaction (infrastructure adapter
  in ``backend/infrastructure/automation/events.py``).
- ``TransactionBoundary`` — commit/rollback owned by this application service
  (freeze §2 / plan §4; repositories NEVER commit internally).
- ``AssignmentService`` (frozen S2 Protocol) — OPTIONAL initial assignment at
  creation; the orchestrator delegates, it never writes assignment fields
  itself (freeze §3: S2 owns assigned_*; the AssignmentService implementation
  lands in the next slice).

State machine (plan §5.1, frozen — NO reopen in v1): PENDING → IN_PROGRESS
(claim, via repo) → COMPLETED/FAILED; PENDING → EXPIRED/CANCELLED;
IN_PROGRESS → CANCELLED. Terminal states (COMPLETED/FAILED/EXPIRED/CANCELLED)
are frozen: a transition INTO the same terminal state is an idempotent retry
(no event, no write), any other terminal-target transition is an
``InvalidLifecycleTransition``. There is no reopen transition in the freeze —
a completed/cancelled task stays terminal.

Idempotency (ID5): ``create_task`` looks up the deterministic job_key first and
returns the EXISTING task id without a second assignment/event (stable
duplicate result); the repository's UNIQUE(job_key) + ``DuplicateCommand``
backstops the concurrent race. Transitions are idempotent by CAS: a retry
against the already-reached terminal state is a no-op.
"""

from __future__ import annotations

from datetime import datetime
from typing import Protocol, runtime_checkable
from uuid import UUID

from backend.services.automation.contracts import (
    AssignmentService,
    TaskCancelledEvent,
    TaskCompletedEvent,
    TaskCreatedEvent,
    TaskExpiredEvent,
)
from backend.services.automation.domain.enums import (
    TASK_TERMINAL_STATES,
    TaskPriority,
    TaskStatus,
)
from backend.services.automation.domain.primitives import (
    ActorType,
    CausationId,
    CorrelationId,
    IdempotencyKey,
    OrganizationId,
    SourceIdentity,
    require_utc_aware,
    utc_now,
)
from backend.services.automation.errors import (
    AutomationNotFound,
    CandidateUnavailable,
    InvalidActorIdentity,
    InvalidLifecycleTransition,
    SourceOrganizationMissing,
    SystemUserNotAssignable,
)
from backend.services.automation.ports import (
    AssignmentDecision,
    AuditEntry,
    AuditWriter,
    Clock,
    UTCClock,
)
from backend.services.automation.repositories import (
    AutomationTaskRepository,
    TaskRecord,
)
from backend.services.organization.domain.models import SYSTEM_USER_ID

#: producer name stamped into outbox metadata (freeze §5.2).
PRODUCER = "automation-task-orchestrator"

#: event types emitted by this service (freeze §5.2; NOT registered in
#: domain_events.py until B5.5 — freeze §5).
TASK_CREATED = "task.created"
TASK_COMPLETED = "task.completed"
TASK_CANCELLED = "task.cancelled"
TASK_EXPIRED = "task.expired"

#: system user as a UUID — the fallback *recipient* only, never an actor
#: identity and never an explicit assignee (I28, ADR-054 §2.9).
_SYSTEM_USER_UUID: UUID = UUID(SYSTEM_USER_ID)


@runtime_checkable
class TaskEventEmitter(Protocol):
    """Writes task.* events into ``event_outbox`` (Transactional Outbox, I10).

    The emitter INSERTs in the caller's transaction — it never commits; the
    TaskOrchestrator owns the transaction boundary. ``causation_id`` is the
    immediate cause (trigger event id) preserved in outbox metadata (I4).
    """

    async def emit_created(
        self, event: TaskCreatedEvent, *, causation_id: str | None = None
    ) -> None: ...

    async def emit_completed(
        self, event: TaskCompletedEvent, *, causation_id: str | None = None
    ) -> None: ...

    async def emit_cancelled(
        self, event: TaskCancelledEvent, *, causation_id: str | None = None
    ) -> None: ...

    async def emit_expired(
        self, event: TaskExpiredEvent, *, causation_id: str | None = None
    ) -> None: ...


@runtime_checkable
class TransactionBoundary(Protocol):
    """Commit/rollback owned by the application service (freeze §2).

    Repositories and emitters flush only; the orchestrator commits after a
    successful command and rolls back on ANY failure — one command = one
    transaction (task write + events + audit are atomic).
    """

    async def commit(self) -> None: ...

    async def rollback(self) -> None: ...


def _org_uuid(organization_id: OrganizationId | UUID | None) -> UUID | None:
    """Normalize the org snapshot value object to a plain UUID.

    Returns None for a missing org snapshot (I17: automation aggregates ALWAYS
    carry the org snapshot — never inferred).
    """
    if organization_id is None:
        return None
    if isinstance(organization_id, OrganizationId):
        return organization_id.value
    return organization_id


class TaskOrchestratorService:
    """S1 ``TaskOrchestrator`` — application entry point for ``automation_tasks``.

    One command = one transaction: task write + outbox event(s) + audit commit
    atomically; any failure rolls back and propagates.
    """

    def __init__(
        self,
        *,
        task_repository: AutomationTaskRepository,
        event_emitter: TaskEventEmitter,
        audit_writer: AuditWriter,
        transaction: TransactionBoundary,
        assignment_service: AssignmentService | None = None,
        clock: Clock | None = None,
        system_user_id: UUID | None = None,
    ) -> None:
        self._tasks = task_repository
        self._emitter = event_emitter
        self._audit = audit_writer
        self._tx = transaction
        #: Frozen S2 AssignmentService Protocol (contracts.py) — implementation
        #: lands in the next slice; None until wired.
        self._assignment = assignment_service
        self._clock = clock or UTCClock()
        self._system_user_id = system_user_id or _SYSTEM_USER_UUID

    # ------------------------------------------------------------------ #
    # create                                                              #
    # ------------------------------------------------------------------ #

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
        assignment_decision: AssignmentDecision | None = None,
        assignment_actor: SourceIdentity | None = None,
    ) -> UUID:
        """Create a PENDING task (org snapshot I17; job_key UNIQUE ID5).

        Idempotent: a duplicate ``job_key`` returns the EXISTING task id with
        no second event / assignment / audit (stable duplicate result, ID5).
        ``assignment_decision`` (optional) is delegated to the AssignmentService
        (S2) — the orchestrator never writes assignment fields itself.

        Raises:
            SourceOrganizationMissing: no organization snapshot (I17).
            UtcValidationError: ``due_date`` is naive (I18).
            InvalidActorIdentity: ``assignment_actor`` is not a valid identity.
            SystemUserNotAssignable: the decision targets SYSTEM_USER_ID (I28).
            CandidateUnavailable: assignment requested but AssignmentService
                not wired.
        """
        try:
            org = _org_uuid(organization_id)
            if org is None:
                raise SourceOrganizationMissing(
                    details={"reason": "create_task_without_org"}
                )
            if due_date is not None:
                # I18: naive datetimes are rejected — UTC enforced.
                require_utc_aware(due_date, what="due_date")

            # ID5: deterministic job_key — duplicate returns the existing task.
            existing = await self._tasks.find_by_job_key(org, job_key.value)
            if existing is not None and existing.id is not None:
                return existing.id

            if assignment_decision is not None:
                if self._assignment is None:
                    raise CandidateUnavailable(
                        org,
                        details={
                            "reason": "assignment_service_not_wired",
                            "task_type": task_type,
                        },
                    )
                if assignment_decision.assignee_user_id is not None:
                    self._validate_assignable(assignment_decision.assignee_user_id)
                self._validate_actor(assignment_actor or SourceIdentity.system())

            record = TaskRecord(
                organization_id=org,
                job_key=job_key.value,
                task_type=task_type,
                title=title,
                deal_id=deal_id,
                description=description,
                priority=priority.value if isinstance(priority, TaskPriority) else priority,
                status=TaskStatus.PENDING.value,
                due_date=due_date,
                trigger_event_type=trigger_event_type,
                trigger_event_id=trigger_event_id,
            )
            created = await self._tasks.create(record)
            now = self._clock.now()

            if assignment_decision is not None:
                await self._assignment.assign(
                    task_id=created.id,
                    organization_id=org,
                    decision=assignment_decision,
                    actor=assignment_actor or SourceIdentity.system(),
                    job_key=IdempotencyKey(f"{job_key.value}:assign"),
                )

            event = TaskCreatedEvent(
                event_type=TASK_CREATED,
                organization_id=org,
                correlation_id=str(correlation_id),
                occurred_at=now,
                task_id=created.id,
                task_type=task_type,
                priority=created.priority or "NORMAL",
                status=created.status or "PENDING",
                deal_id=deal_id,
                title=title,
                description=description,
                assigned_to=None,  # S2 owns assignment fields
                assigned_role=None,
                due_date=due_date,
                trigger_event_type=trigger_event_type,
                trigger_event_id=trigger_event_id,
                created_at=now,
            )
            await self._emitter.emit_created(
                event, causation_id=str(causation_id)
            )
            await self._audit.write(
                AuditEntry(
                    event_name=TASK_CREATED,
                    occurred_at=now,
                    deal_id=deal_id,
                    organization_id=org,
                    trigger_event_id=trigger_event_id,
                    details={
                        "task_id": str(created.id),
                        "job_key": job_key.value,
                        "task_type": task_type,
                    },
                )
            )
            await self._tx.commit()
            return created.id
        except Exception:
            await self._tx.rollback()
            raise

    # ------------------------------------------------------------------ #
    # expire (tick)                                                       #
    # ------------------------------------------------------------------ #

    async def expire(
        self,
        *,
        task_id: UUID,
        organization_id: OrganizationId,
        due_date: datetime,
        job_key: IdempotencyKey,
    ) -> None:
        """PENDING → EXPIRED (CAS I23; emits task.expired).

        Idempotent: an already-EXPIRED task is a no-op (retried tick). Any
        other state raises ``InvalidLifecycleTransition`` (frozen transitions
        only — IN_PROGRESS tasks are claimed and cannot expire).

        Raises:
            AutomationNotFound: task not found under the org (I28).
        """
        try:
            org = _org_uuid(organization_id)
            current = await self._tasks.get(org, task_id)
            if current is None:
                raise AutomationNotFound("automation_task", task_id)
            if current.status == TaskStatus.EXPIRED.value:
                await self._tx.commit()
                return  # idempotent retry — no event, no write
            if current.status != TaskStatus.PENDING.value:
                raise InvalidLifecycleTransition(
                    "automation_task", current.status, TaskStatus.EXPIRED.value
                )
            now = self._clock.now()
            updated = await self._tasks.expire(
                org, task_id, expired_at=now
            )
            await self._emitter.emit_expired(
                TaskExpiredEvent(
                    event_type=TASK_EXPIRED,
                    organization_id=org,
                    correlation_id=str(job_key),
                    occurred_at=now,
                    task_id=task_id,
                    due_date=due_date,
                ),
                causation_id=None,
            )
            await self._audit.write(
                AuditEntry(
                    event_name=TASK_EXPIRED,
                    occurred_at=now,
                    organization_id=org,
                    details={
                        "task_id": str(task_id),
                        "job_key": job_key.value,
                        "expired_at": updated.expired_at.isoformat()
                        if updated.expired_at
                        else None,
                    },
                )
            )
            await self._tx.commit()
        except Exception:
            await self._tx.rollback()
            raise

    # ------------------------------------------------------------------ #
    # complete                                                            #
    # ------------------------------------------------------------------ #

    async def complete(
        self,
        *,
        task_id: UUID,
        organization_id: OrganizationId,
        completed_by: SourceIdentity,
        notes: str | None = None,
        job_key: IdempotencyKey,
    ) -> None:
        """IN_PROGRESS → COMPLETED (CAS I23; emits task.completed).

        Workflow effects stay in the Workflow Engine (W3) — this service only
        moves the automation task. Idempotent: an already-COMPLETED task is a
        no-op (retried command). Frozen transitions only — PENDING tasks must
        be claimed first; terminal tasks other than COMPLETED raise
        ``InvalidLifecycleTransition`` (no reopen in v1, plan §5.1).

        Raises:
            AutomationNotFound: task not found under the org (I28).
            InvalidActorIdentity: ``completed_by`` is not a valid identity.
        """
        try:
            org = _org_uuid(organization_id)
            self._validate_actor(completed_by)
            current = await self._tasks.get(org, task_id)
            if current is None:
                raise AutomationNotFound("automation_task", task_id)
            if current.status == TaskStatus.COMPLETED.value:
                await self._tx.commit()
                return  # idempotent retry — no event, no write
            if current.status != TaskStatus.IN_PROGRESS.value:
                raise InvalidLifecycleTransition(
                    "automation_task", current.status, TaskStatus.COMPLETED.value
                )
            now = self._clock.now()
            updated = await self._tasks.complete(
                org,
                task_id,
                completed_by=completed_by.actor_id,
                completed_at=now,
            )
            await self._emitter.emit_completed(
                TaskCompletedEvent(
                    event_type=TASK_COMPLETED,
                    organization_id=org,
                    correlation_id=str(job_key),
                    occurred_at=now,
                    task_id=task_id,
                    completed_by=str(completed_by.actor_id)
                    if completed_by.actor_id is not None
                    else "system",
                    completed_at=now,
                    notes=notes,
                ),
                causation_id=None,
            )
            await self._audit.write(
                AuditEntry(
                    event_name=TASK_COMPLETED,
                    occurred_at=now,
                    organization_id=org,
                    details={
                        "task_id": str(task_id),
                        "job_key": job_key.value,
                        "completed_by": str(completed_by.actor_id)
                        if completed_by.actor_id is not None
                        else "system",
                        "notes": notes,
                    },
                )
            )
            await self._tx.commit()
        except Exception:
            await self._tx.rollback()
            raise

    # ------------------------------------------------------------------ #
    # cancel                                                              #
    # ------------------------------------------------------------------ #

    async def cancel(
        self,
        *,
        task_id: UUID,
        organization_id: OrganizationId,
        cancelled_by: SourceIdentity,
        reason: str,
        job_key: IdempotencyKey,
    ) -> None:
        """PENDING/IN_PROGRESS → CANCELLED (CAS I23; emits task.cancelled).

        Idempotent: an already-CANCELLED task is a no-op (retried command).
        Frozen transitions only — a COMPLETED/FAILED/EXPIRED task cannot be
        cancelled (no reopen in v1, plan §5.1) → ``InvalidLifecycleTransition``.

        Raises:
            AutomationNotFound: task not found under the org (I28).
            InvalidActorIdentity: ``cancelled_by`` is not a valid identity.
        """
        try:
            org = _org_uuid(organization_id)
            self._validate_actor(cancelled_by)
            current = await self._tasks.get(org, task_id)
            if current is None:
                raise AutomationNotFound("automation_task", task_id)
            if current.status == TaskStatus.CANCELLED.value:
                await self._tx.commit()
                return  # idempotent retry — no event, no write
            if current.status not in (
                TaskStatus.PENDING.value,
                TaskStatus.IN_PROGRESS.value,
            ):
                raise InvalidLifecycleTransition(
                    "automation_task", current.status, TaskStatus.CANCELLED.value
                )
            now = self._clock.now()
            updated = await self._tasks.cancel(
                org,
                task_id,
                cancelled_by=cancelled_by.actor_id,
                cancelled_at=now,
            )
            await self._emitter.emit_cancelled(
                TaskCancelledEvent(
                    event_type=TASK_CANCELLED,
                    organization_id=org,
                    correlation_id=str(job_key),
                    occurred_at=now,
                    task_id=task_id,
                    cancelled_by=str(cancelled_by.actor_id)
                    if cancelled_by.actor_id is not None
                    else "system",
                    reason=reason,
                ),
                causation_id=None,
            )
            await self._audit.write(
                AuditEntry(
                    event_name=TASK_CANCELLED,
                    occurred_at=now,
                    organization_id=org,
                    details={
                        "task_id": str(task_id),
                        "job_key": job_key.value,
                        "cancelled_by": str(cancelled_by.actor_id)
                        if cancelled_by.actor_id is not None
                        else "system",
                        "reason": reason,
                    },
                )
            )
            await self._tx.commit()
        except Exception:
            await self._tx.rollback()
            raise

    # ------------------------------------------------------------------ #
    # validation                                                          #
    # ------------------------------------------------------------------ #

    def _validate_actor(self, identity: SourceIdentity) -> None:
        """ADR-054 §2.9: USER actors carry users.id; SYSTEM_USER_ID is never an
        actor identity (no fake membership/actor rows)."""
        if identity.actor_type == ActorType.USER and identity.actor_id is None:
            raise InvalidActorIdentity(
                "USER actor requires actor_id (users.id)"
            )
        if (
            identity.actor_id is not None
            and identity.actor_id == self._system_user_id
        ):
            raise InvalidActorIdentity(
                "SYSTEM_USER_ID is never an actor identity (ADR-054 §2.9)"
            )

    def _validate_assignable(self, assignee_id: UUID) -> None:
        """I28: the system user is never a person assignee."""
        if assignee_id == self._system_user_id:
            raise SystemUserNotAssignable(str(assignee_id))
