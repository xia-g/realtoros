"""Unit tests — TaskOrchestratorService (B5 assignment slice part 1).

Fake repository / emitter / audit / transaction / assignment service — the
orchestrator owns the transaction boundary and never commits inside
repositories. Coverage:

- create: idempotency (duplicate job_key → existing task, NO second event /
  assignment / audit), invalid org rejected, UTC due enforced (I18), optional
  initial assignment delegated to AssignmentService (S2 seam), source-identity
  validation (ADR-054 §2.9)
- complete / cancel / expire: CAS transitions, idempotent retries on the
  reached terminal state, frozen-transition enforcement (no reopen), stale
  conflicts, not-found under org (I28)
- transaction boundary: commit on success, rollback on ANY failure
- structural Protocol compatibility with the frozen TaskOrchestrator (contracts.py)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest

from backend.services.automation.contracts import TaskOrchestrator
from backend.services.automation.domain.enums import (
    AssignmentSource,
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
    UtcValidationError,
    utc_now,
)
from backend.services.automation.errors import (
    AutomationNotFound,
    CandidateUnavailable,
    DuplicateCommand,
    InvalidActorIdentity,
    InvalidLifecycleTransition,
    SourceOrganizationMissing,
    SystemUserNotAssignable,
)
from backend.services.automation.ports import AssignmentDecision, AuditEntry
from backend.services.automation.repositories import TaskRecord
from backend.services.automation.task_orchestrator import (
    PRODUCER,
    TASK_CANCELLED,
    TASK_COMPLETED,
    TASK_CREATED,
    TASK_EXPIRED,
    TaskOrchestratorService,
)
from backend.services.organization.domain.models import SYSTEM_USER_ID

SYSTEM_UUID = UUID(SYSTEM_USER_ID)


def utc_now_aware() -> datetime:
    return utc_now()


class FakeTaskRepository:
    """In-memory AutomationTaskRepository — records every call."""

    def __init__(self) -> None:
        self._rows: dict[str, TaskRecord] = {}
        self.create_calls: list[TaskRecord] = []
        self.complete_calls: list[tuple[UUID, UUID]] = []
        self.cancel_calls: list[tuple[UUID, UUID]] = []
        self.expire_calls: list[tuple[UUID, UUID]] = []

    def seed(self, record: TaskRecord) -> None:
        self._rows[str(record.id)] = record

    async def create(self, record: TaskRecord) -> TaskRecord:
        self.create_calls.append(record)
        existing = await self.find_by_job_key(record.organization_id, record.job_key)
        if existing is not None:
            raise DuplicateCommand(record.job_key)
        created = TaskRecord(
            id=record.id or uuid4(),
            organization_id=record.organization_id,
            job_key=record.job_key,
            task_type=record.task_type,
            title=record.title,
            trigger_event_type=record.trigger_event_type,
            deal_id=record.deal_id,
            description=record.description,
            priority=record.priority,
            status=record.status,
            due_date=record.due_date,
            trigger_event_id=record.trigger_event_id,
            created_at=utc_now_aware(),
            updated_at=utc_now_aware(),
        )
        self._rows[str(created.id)] = created
        return created

    async def get(self, organization_id: UUID, task_id: UUID) -> TaskRecord | None:
        row = self._rows.get(str(task_id))
        if row is None or row.organization_id != organization_id:
            return None
        return row

    async def find_by_job_key(self, organization_id: UUID, job_key: str) -> TaskRecord | None:
        for row in self._rows.values():
            if row.organization_id == organization_id and row.job_key == job_key:
                return row
        return None

    async def list(self, organization_id, **kw):  # pragma: no cover
        return None

    async def list_overdue(self, organization_id, *, now, limit=200):  # pragma: no cover
        return []

    async def claim(self, organization_id, task_id, *, claimed_at):
        """PENDING → IN_PROGRESS (CAS I23) — mirrors the real repo contract."""
        row = self._rows[str(task_id)]
        if row.status != TaskStatus.PENDING.value:
            raise InvalidLifecycleTransition(
                "automation_task", row.status, TaskStatus.IN_PROGRESS.value
            )
        # TaskRecord has no claim columns (claim metadata lives on
        # JobExecutionRecord) — the task-side effect is just the status CAS.
        return self._transition(task_id, TaskStatus.IN_PROGRESS.value)

    def _transition(self, task_id: UUID, target: str, **values) -> TaskRecord:
        from dataclasses import replace

        row = self._rows[str(task_id)]
        # TaskRecord is slotted (no __dict__) — rebuild via dataclasses.replace.
        updated = replace(row, status=target, **values)
        self._rows[str(task_id)] = updated
        return updated

    async def complete(self, organization_id, task_id, *, completed_by, completed_at):
        self.complete_calls.append((organization_id, task_id))
        row = self._rows[str(task_id)]
        if row.status != TaskStatus.IN_PROGRESS.value:
            raise InvalidLifecycleTransition(
                "automation_task", row.status, TaskStatus.COMPLETED.value
            )
        return self._transition(task_id, TaskStatus.COMPLETED.value, completed_by=completed_by, completed_at=completed_at)

    async def cancel(self, organization_id, task_id, *, cancelled_by, cancelled_at):
        self.cancel_calls.append((organization_id, task_id))
        row = self._rows[str(task_id)]
        if row.status not in (TaskStatus.PENDING.value, TaskStatus.IN_PROGRESS.value):
            raise InvalidLifecycleTransition(
                "automation_task", row.status, TaskStatus.CANCELLED.value
            )
        return self._transition(task_id, TaskStatus.CANCELLED.value, cancelled_by=cancelled_by, cancelled_at=cancelled_at)

    async def expire(self, organization_id, task_id, *, expired_at):
        self.expire_calls.append((organization_id, task_id))
        row = self._rows[str(task_id)]
        if row.status != TaskStatus.PENDING.value:
            raise InvalidLifecycleTransition(
                "automation_task", row.status, TaskStatus.EXPIRED.value
            )
        return self._transition(task_id, TaskStatus.EXPIRED.value, expired_at=expired_at)

    async def fail(self, organization_id, task_id, *, failed_at):  # pragma: no cover
        raise NotImplementedError

    async def update_assignment(self, organization_id, task_id, **kw):  # pragma: no cover
        raise NotImplementedError


@dataclass
class FakeEmitter:
    created: list = field(default_factory=list)
    completed: list = field(default_factory=list)
    cancelled: list = field(default_factory=list)
    expired: list = field(default_factory=list)
    causation: list = field(default_factory=list)
    raise_on_created: bool = False

    async def emit_created(self, event, *, causation_id=None):
        if self.raise_on_created:
            raise RuntimeError("outbox write failed")
        self.created.append(event)
        self.causation.append(causation_id)

    async def emit_completed(self, event, *, causation_id=None):
        self.completed.append(event)

    async def emit_cancelled(self, event, *, causation_id=None):
        self.cancelled.append(event)

    async def emit_expired(self, event, *, causation_id=None):
        self.expired.append(event)


@dataclass
class FakeAudit:
    entries: list = field(default_factory=list)

    async def write(self, entry: AuditEntry) -> None:
        self.entries.append(entry)


@dataclass
class FakeTransaction:
    commits: int = 0
    rollbacks: int = 0

    async def commit(self) -> None:
        self.commits += 1

    async def rollback(self) -> None:
        self.rollbacks += 1


@dataclass
class FakeAssignmentService:
    assign_calls: list = field(default_factory=list)
    raise_on_assign: Exception | None = None

    async def assign(self, *, task_id, organization_id, decision, actor, job_key):
        if self.raise_on_assign is not None:
            raise self.raise_on_assign
        self.assign_calls.append(
            {
                "task_id": task_id,
                "organization_id": organization_id,
                "decision": decision,
                "actor": actor,
                "job_key": job_key,
            }
        )

    async def reassign(self, **kw):  # pragma: no cover
        raise NotImplementedError

    async def resolve_recipient(self, context):  # pragma: no cover
        raise NotImplementedError


class _FixedClock:
    def __init__(self, now: datetime | None = None) -> None:
        self._now = now or utc_now_aware()

    def now(self) -> datetime:
        return self._now


def make_orchestrator(
    *,
    repo: FakeTaskRepository | None = None,
    emitter: FakeEmitter | None = None,
    audit: FakeAudit | None = None,
    tx: FakeTransaction | None = None,
    assignment: FakeAssignmentService | None = None,
    system_user_id: UUID | None = None,
    now: datetime | None = None,
) -> TaskOrchestratorService:
    return TaskOrchestratorService(
        task_repository=repo or FakeTaskRepository(),
        event_emitter=emitter or FakeEmitter(),
        audit_writer=audit or FakeAudit(),
        transaction=tx or FakeTransaction(),
        assignment_service=assignment,
        clock=_FixedClock(now),
        system_user_id=system_user_id,
    )


def make_create_kwargs(**overrides) -> dict:
    base = dict(
        task_type="REVIEW",
        deal_id=uuid4(),
        organization_id=OrganizationId(uuid4()),
        priority=TaskPriority.NORMAL,
        title="Review deal",
        description=None,
        trigger_event_type="document.ready",
        trigger_event_id=uuid4(),
        correlation_id=CorrelationId(uuid4()),
        causation_id=CausationId(uuid4()),
        due_date=utc_now_aware(),
        job_key=IdempotencyKey.task("REVIEW", uuid4(), "stage-a", uuid4()),
    )
    base.update(overrides)
    return base


async def create(orch: TaskOrchestratorService, *, kwargs: dict | None = None, **overrides) -> UUID:
    """Create a task — pass a captured ``kwargs`` dict (org UUID stability)."""
    if kwargs is None:
        kwargs = make_create_kwargs(**overrides)
    return await orch.create_task(**kwargs)


class TestProtocolCompat:
    def test_orchestrator_satisfies_frozen_protocol(self) -> None:
        orch = make_orchestrator()
        assert isinstance(orch, TaskOrchestrator)

    def test_producer_constant(self) -> None:
        assert PRODUCER == "automation-task-orchestrator"


class TestCreateTask:
    def test_creates_pending_task_and_commits(self) -> None:
        repo, emitter, audit, tx = FakeTaskRepository(), FakeEmitter(), FakeAudit(), FakeTransaction()
        orch = make_orchestrator(repo=repo, emitter=emitter, audit=audit, tx=tx)
        kwargs = make_create_kwargs()
        task_id = asyncio_run(create, orch, kwargs=kwargs)
        assert task_id is not None
        row = asyncio_run(repo.get, kwargs["organization_id"].value, task_id)
        assert row is not None
        assert row.status == TaskStatus.PENDING.value
        assert row.organization_id == kwargs["organization_id"].value
        assert len(emitter.created) == 1
        assert len(emitter.completed) == 0
        assert len(audit.entries) == 1
        assert audit.entries[0].event_name == TASK_CREATED
        assert tx.commits == 1
        assert tx.rollbacks == 0

    def test_duplicate_job_key_returns_existing_no_side_effects(self) -> None:
        repo, emitter, audit, tx = FakeTaskRepository(), FakeEmitter(), FakeAudit(), FakeTransaction()
        orch = make_orchestrator(repo=repo, emitter=emitter, audit=audit, tx=tx)
        kwargs = make_create_kwargs()
        first = asyncio_run(orch.create_task, **kwargs)
        second = asyncio_run(orch.create_task, **kwargs)
        assert second == first
        assert len(repo.create_calls) == 1
        assert len(emitter.created) == 1
        assert len(audit.entries) == 1

    def test_duplicate_with_assignment_no_double_assign(self) -> None:
        repo, assignment = FakeTaskRepository(), FakeAssignmentService()
        orch = make_orchestrator(repo=repo, assignment=assignment)
        decision = AssignmentDecision(assignee_user_id=uuid4(), source=AssignmentSource.EXPLICIT)
        kwargs = make_create_kwargs(assignment_decision=decision, assignment_actor=SourceIdentity.user(uuid4()))
        first = asyncio_run(orch.create_task, **kwargs)
        second = asyncio_run(orch.create_task, **kwargs)
        assert second == first
        assert len(assignment.assign_calls) == 1

    def test_initial_assignment_delegated_to_assignment_service(self) -> None:
        repo, assignment = FakeTaskRepository(), FakeAssignmentService()
        orch = make_orchestrator(repo=repo, assignment=assignment)
        actor = SourceIdentity.user(uuid4())
        decision = AssignmentDecision(assignee_user_id=uuid4(), source=AssignmentSource.DEAL_SCOPED)
        kwargs = make_create_kwargs(assignment_decision=decision, assignment_actor=actor)
        task_id = asyncio_run(orch.create_task, **kwargs)
        assert len(assignment.assign_calls) == 1
        call = assignment.assign_calls[0]
        assert call["task_id"] == task_id
        assert call["decision"] == decision
        assert call["actor"] == actor
        assert call["job_key"].value == f"{kwargs['job_key'].value}:assign"

    def test_assignment_requested_without_service_raises(self) -> None:
        orch = make_orchestrator()  # no assignment service wired
        decision = AssignmentDecision(assignee_user_id=uuid4(), source=AssignmentSource.EXPLICIT)
        with pytest.raises(CandidateUnavailable):
            asyncio_run(orch.create_task, **make_create_kwargs(assignment_decision=decision))

    def test_assignment_to_system_user_rejected(self) -> None:
        orch = make_orchestrator(assignment=FakeAssignmentService())
        decision = AssignmentDecision(assignee_user_id=SYSTEM_UUID, source=AssignmentSource.EXPLICIT)
        with pytest.raises(SystemUserNotAssignable):
            asyncio_run(orch.create_task, **make_create_kwargs(assignment_decision=decision))

    def test_missing_org_rejected(self) -> None:
        orch = make_orchestrator()
        with pytest.raises(SourceOrganizationMissing):
            asyncio_run(orch.create_task, **make_create_kwargs(organization_id=None))

    def test_naive_due_date_rejected_utc_enforced(self) -> None:
        orch = make_orchestrator()
        naive = datetime(2026, 8, 6, 12, 0, 0)  # no tzinfo — I18 violation
        with pytest.raises(UtcValidationError):
            asyncio_run(orch.create_task, **make_create_kwargs(due_date=naive))

    def test_non_utc_offset_due_date_normalized_to_utc(self) -> None:
        """I18: any aware datetime is normalized to UTC (T4 — UTC only)."""
        from datetime import timedelta, timezone as tz

        repo = FakeTaskRepository()
        orch = make_orchestrator(repo=repo)
        offset_aware = datetime(2026, 8, 6, 12, 0, 0, tzinfo=tz(timedelta(hours=3)))
        kwargs = make_create_kwargs(due_date=offset_aware)
        task_id = asyncio_run(orch.create_task, **kwargs)
        org = kwargs["organization_id"]
        row = asyncio_run(repo.get, org.value, task_id)
        assert row is not None
        assert row.due_date == offset_aware.astimezone(timezone.utc)

    def test_failure_rolls_back(self) -> None:
        repo, tx = FakeTaskRepository(), FakeTransaction()
        orch = make_orchestrator(repo=repo, tx=tx)
        kwargs = make_create_kwargs()
        # Pre-seed the same job_key — the repository's DuplicateCommand backstop
        # (UNIQUE job_key, ID5) fires on the concurrent-duplicate race.
        repo.seed(
            TaskRecord(
                organization_id=kwargs["organization_id"].value,
                job_key=kwargs["job_key"].value,
                task_type="REVIEW",
                title="x",
                trigger_event_type="t",
            )
        )
        with pytest.raises(DuplicateCommand):
            asyncio_run(orch.create_task, **kwargs)
        assert tx.rollbacks == 1
        assert tx.commits == 0

    def test_emitter_failure_rolls_back_atomic(self) -> None:
        repo, tx = FakeTaskRepository(), FakeTransaction()
        emitter = FakeEmitter(raise_on_created=True)
        orch = make_orchestrator(repo=repo, emitter=emitter, tx=tx)
        with pytest.raises(RuntimeError):
            asyncio_run(create, orch)
        assert tx.rollbacks == 1
        assert tx.commits == 0

    def test_created_event_carries_correlation_and_causation(self) -> None:
        emitter = FakeEmitter()
        orch = make_orchestrator(emitter=emitter)
        kwargs = make_create_kwargs()
        asyncio_run(orch.create_task, **kwargs)
        event = emitter.created[0]
        assert event.event_type == TASK_CREATED
        assert event.correlation_id == str(kwargs["correlation_id"])
        assert emitter.causation[0] == str(kwargs["causation_id"])
        assert event.organization_id == kwargs["organization_id"].value
        assert event.trigger_event_id == kwargs["trigger_event_id"]


class TestComplete:
    def test_complete_in_progress(self) -> None:
        repo, emitter, audit, tx = FakeTaskRepository(), FakeEmitter(), FakeAudit(), FakeTransaction()
        orch = make_orchestrator(repo=repo, emitter=emitter, audit=audit, tx=tx)
        kwargs = make_create_kwargs()
        task_id = asyncio_run(create, orch, kwargs=kwargs)
        asyncio_run(repo.claim, kwargs["organization_id"].value, task_id, claimed_at=utc_now_aware())
        actor = SourceIdentity.user(uuid4())
        asyncio_run(orch.complete, task_id=task_id, organization_id=kwargs["organization_id"], completed_by=actor, notes="done", job_key=IdempotencyKey(f"complete:{task_id}"))
        row = asyncio_run(repo.get, kwargs["organization_id"].value, task_id)
        assert row.status == TaskStatus.COMPLETED.value
        assert row.completed_by == actor.actor_id
        assert len(emitter.completed) == 1
        assert emitter.completed[0].event_type == TASK_COMPLETED
        assert emitter.completed[0].completed_by == str(actor.actor_id)
        assert audit.entries[-1].event_name == TASK_COMPLETED
        assert tx.commits == 2  # create + complete

    def test_complete_pending_stale_conflict(self) -> None:
        orch = make_orchestrator()
        kwargs = make_create_kwargs()
        task_id = asyncio_run(create, orch, kwargs=kwargs)
        with pytest.raises(InvalidLifecycleTransition):
            asyncio_run(orch.complete, task_id=task_id, organization_id=kwargs["organization_id"], completed_by=SourceIdentity.user(uuid4()), job_key=IdempotencyKey("x"))

    def test_complete_already_completed_idempotent(self) -> None:
        repo, emitter = FakeTaskRepository(), FakeEmitter()
        orch = make_orchestrator(repo=repo, emitter=emitter)
        kwargs = make_create_kwargs()
        task_id = asyncio_run(create, orch, kwargs=kwargs)
        asyncio_run(repo.claim, kwargs["organization_id"].value, task_id, claimed_at=utc_now_aware())
        actor = SourceIdentity.user(uuid4())
        org = kwargs["organization_id"]
        asyncio_run(orch.complete, task_id=task_id, organization_id=org, completed_by=actor, job_key=IdempotencyKey("a"))
        before = len(emitter.completed)
        # retry the SAME command → idempotent no-op
        asyncio_run(orch.complete, task_id=task_id, organization_id=org, completed_by=actor, job_key=IdempotencyKey("a"))
        assert len(emitter.completed) == before
        assert len(repo.complete_calls) == 1

    def test_complete_cancelled_frozen_no_reopen(self) -> None:
        orch = make_orchestrator()
        kwargs = make_create_kwargs()
        task_id = asyncio_run(create, orch, kwargs=kwargs)
        org = kwargs["organization_id"]
        asyncio_run(orch.cancel, task_id=task_id, organization_id=org, cancelled_by=SourceIdentity.user(uuid4()), reason="no longer needed", job_key=IdempotencyKey("c"))
        with pytest.raises(InvalidLifecycleTransition):
            asyncio_run(orch.complete, task_id=task_id, organization_id=org, completed_by=SourceIdentity.user(uuid4()), job_key=IdempotencyKey("x"))

    def test_complete_not_found_under_org(self) -> None:
        orch = make_orchestrator()
        with pytest.raises(AutomationNotFound):
            asyncio_run(orch.complete, task_id=uuid4(), organization_id=OrganizationId(uuid4()), completed_by=SourceIdentity.user(uuid4()), job_key=IdempotencyKey("x"))

    def test_complete_system_actor_ok(self) -> None:
        repo = FakeTaskRepository()
        orch = make_orchestrator(repo=repo)
        kwargs = make_create_kwargs()
        task_id = asyncio_run(create, orch, kwargs=kwargs)
        org = kwargs["organization_id"]
        asyncio_run(repo.claim, org.value, task_id, claimed_at=utc_now_aware())
        asyncio_run(orch.complete, task_id=task_id, organization_id=org, completed_by=SourceIdentity.system(), job_key=IdempotencyKey("x"))
        row = asyncio_run(repo.get, org.value, task_id)
        assert row is not None
        assert row.status == TaskStatus.COMPLETED.value
        assert row.completed_by is None  # system actor → NULL column (I28)

    def test_complete_user_without_actor_id_invalid(self) -> None:
        orch = make_orchestrator()
        kwargs = make_create_kwargs()
        task_id = asyncio_run(create, orch, kwargs=kwargs)
        bad = SourceIdentity(actor_type=ActorType.USER, actor_id=None)
        with pytest.raises(InvalidActorIdentity):
            asyncio_run(orch.complete, task_id=task_id, organization_id=kwargs["organization_id"], completed_by=bad, job_key=IdempotencyKey("x"))

    def test_actor_id_system_user_invalid(self) -> None:
        orch = make_orchestrator()
        kwargs = make_create_kwargs()
        task_id = asyncio_run(create, orch, kwargs=kwargs)
        bad = SourceIdentity.user(SYSTEM_UUID)
        with pytest.raises(InvalidActorIdentity):
            asyncio_run(orch.complete, task_id=task_id, organization_id=kwargs["organization_id"], completed_by=bad, job_key=IdempotencyKey("x"))


class TestCancel:
    def test_cancel_pending(self) -> None:
        repo = FakeTaskRepository()
        orch = make_orchestrator(repo=repo)
        kwargs = make_create_kwargs()
        task_id = asyncio_run(create, orch, kwargs=kwargs)
        org = kwargs["organization_id"]
        asyncio_run(orch.cancel, task_id=task_id, organization_id=org, cancelled_by=SourceIdentity.user(uuid4()), reason="deal advanced", job_key=IdempotencyKey("c"))
        row = asyncio_run(repo.get, org.value, task_id)
        assert row is not None
        assert row.status == TaskStatus.CANCELLED.value

    def test_cancel_in_progress(self) -> None:
        repo = FakeTaskRepository()
        orch = make_orchestrator(repo=repo)
        kwargs = make_create_kwargs()
        task_id = asyncio_run(create, orch, kwargs=kwargs)
        org = kwargs["organization_id"]
        asyncio_run(repo.claim, org.value, task_id, claimed_at=utc_now_aware())
        asyncio_run(orch.cancel, task_id=task_id, organization_id=org, cancelled_by=SourceIdentity.user(uuid4()), reason="manual", job_key=IdempotencyKey("c"))
        row = asyncio_run(repo.get, org.value, task_id)
        assert row.status == TaskStatus.CANCELLED.value

    def test_cancel_already_cancelled_idempotent(self) -> None:
        repo, emitter = FakeTaskRepository(), FakeEmitter()
        orch = make_orchestrator(repo=repo, emitter=emitter)
        kwargs = make_create_kwargs()
        task_id = asyncio_run(create, orch, kwargs=kwargs)
        org = kwargs["organization_id"]
        actor = SourceIdentity.user(uuid4())
        asyncio_run(orch.cancel, task_id=task_id, organization_id=org, cancelled_by=actor, reason="r", job_key=IdempotencyKey("a"))
        before = len(emitter.cancelled)
        asyncio_run(orch.cancel, task_id=task_id, organization_id=org, cancelled_by=actor, reason="r", job_key=IdempotencyKey("a"))
        assert len(emitter.cancelled) == before

    def test_cancel_completed_frozen(self) -> None:
        orch = make_orchestrator()
        kwargs = make_create_kwargs()
        task_id = asyncio_run(create, orch, kwargs=kwargs)
        org = kwargs["organization_id"]
        actor = SourceIdentity.user(uuid4())
        asyncio_run(orch._tasks.claim, org.value, task_id, claimed_at=utc_now_aware())
        asyncio_run(orch.complete, task_id=task_id, organization_id=org, completed_by=actor, job_key=IdempotencyKey("c1"))
        with pytest.raises(InvalidLifecycleTransition):
            asyncio_run(orch.cancel, task_id=task_id, organization_id=org, cancelled_by=actor, reason="late", job_key=IdempotencyKey("c2"))

    def test_cancel_emits_event(self) -> None:
        emitter = FakeEmitter()
        orch = make_orchestrator(emitter=emitter)
        kwargs = make_create_kwargs()
        task_id = asyncio_run(create, orch, kwargs=kwargs)
        org = kwargs["organization_id"]
        actor = SourceIdentity.user(uuid4())
        asyncio_run(orch.cancel, task_id=task_id, organization_id=org, cancelled_by=actor, reason="deal advanced", job_key=IdempotencyKey("c"))
        assert len(emitter.cancelled) == 1
        assert emitter.cancelled[0].event_type == TASK_CANCELLED
        assert emitter.cancelled[0].reason == "deal advanced"


class TestExpire:
    def test_expire_pending(self) -> None:
        repo = FakeTaskRepository()
        orch = make_orchestrator(repo=repo)
        kwargs = make_create_kwargs()
        task_id = asyncio_run(create, orch, kwargs=kwargs)
        org = kwargs["organization_id"]
        asyncio_run(orch.expire, task_id=task_id, organization_id=org, due_date=utc_now_aware(), job_key=IdempotencyKey("e"))
        row = asyncio_run(repo.get, org.value, task_id)
        assert row is not None
        assert row.status == TaskStatus.EXPIRED.value
        assert row.expired_at is not None

    def test_expire_already_expired_idempotent(self) -> None:
        repo, emitter = FakeTaskRepository(), FakeEmitter()
        orch = make_orchestrator(repo=repo, emitter=emitter)
        kwargs = make_create_kwargs()
        task_id = asyncio_run(create, orch, kwargs=kwargs)
        org = kwargs["organization_id"]
        asyncio_run(orch.expire, task_id=task_id, organization_id=org, due_date=utc_now_aware(), job_key=IdempotencyKey("e"))
        before = len(emitter.expired)
        asyncio_run(orch.expire, task_id=task_id, organization_id=org, due_date=utc_now_aware(), job_key=IdempotencyKey("e"))
        assert len(emitter.expired) == before

    def test_expire_in_progress_frozen(self) -> None:
        repo = FakeTaskRepository()
        orch = make_orchestrator(repo=repo)
        kwargs = make_create_kwargs()
        task_id = asyncio_run(create, orch, kwargs=kwargs)
        org = kwargs["organization_id"]
        asyncio_run(repo.claim, org.value, task_id, claimed_at=utc_now_aware())
        with pytest.raises(InvalidLifecycleTransition):
            asyncio_run(orch.expire, task_id=task_id, organization_id=org, due_date=utc_now_aware(), job_key=IdempotencyKey("e"))

    def test_expire_emits_event_with_due_date(self) -> None:
        emitter = FakeEmitter()
        orch = make_orchestrator(emitter=emitter)
        kwargs = make_create_kwargs()
        task_id = asyncio_run(create, orch, kwargs=kwargs)
        org = kwargs["organization_id"]
        due = utc_now_aware()
        asyncio_run(orch.expire, task_id=task_id, organization_id=org, due_date=due, job_key=IdempotencyKey("e"))
        assert len(emitter.expired) == 1
        assert emitter.expired[0].event_type == TASK_EXPIRED
        assert emitter.expired[0].due_date == due


class TestTransactionBoundary:
    def test_success_commits_no_rollback(self) -> None:
        tx = FakeTransaction()
        orch = make_orchestrator(tx=tx)
        asyncio_run(create, orch)
        assert tx.commits == 1
        assert tx.rollbacks == 0

    def test_invalid_transition_rolls_back(self) -> None:
        tx = FakeTransaction()
        orch = make_orchestrator(tx=tx)
        kwargs = make_create_kwargs()
        task_id = asyncio_run(create, orch, kwargs=kwargs)
        org = kwargs["organization_id"]
        with pytest.raises(InvalidLifecycleTransition):
            asyncio_run(orch.complete, task_id=task_id, organization_id=org, completed_by=SourceIdentity.user(uuid4()), job_key=IdempotencyKey("x"))
        assert tx.rollbacks == 1

    def test_not_found_rolls_back(self) -> None:
        tx = FakeTransaction()
        orch = make_orchestrator(tx=tx)
        with pytest.raises(AutomationNotFound):
            asyncio_run(orch.complete, task_id=uuid4(), organization_id=OrganizationId(uuid4()), completed_by=SourceIdentity.user(uuid4()), job_key=IdempotencyKey("x"))
        assert tx.rollbacks == 1


def asyncio_run(fn, *args, **kwargs):
    """Run one async orchestrator method (sync tests — fakes are loop-agnostic)."""
    import asyncio

    return asyncio.run(fn(*args, **kwargs))
