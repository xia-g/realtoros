"""Unit tests — AssignmentService (B5 assignment slice 2a).

Fake repository / candidate provider / emitter / audit / transaction — the
service owns the transaction boundary (commit/rollback; repositories flush
only). The fake repo is two-phase (pending writes become visible ONLY on
commit) so one-command-one-transaction atomicity is observable at unit level:
an emitter/audit failure rolls back BOTH the task mutation and the event.

Coverage:

- explicit assign: success (CAS None → user, source EXPLICIT, event + audit),
  inactive member → InactiveMember, foreign-org → AutomationNotFound,
  SYSTEM_USER_ID → SystemUserNotAssignable, already-assigned-different-user →
  ConcurrencyConflict, same-assignee retry → idempotent no-op (no event)
- role-pool assign: success (1 eligible), deterministic first-of-two pick,
  empty pool → stable no-candidate (unassigned, audit, NO event, no fallback),
  MissingRole on empty role_code
- reassign: CAS expected_assignee → reassigned_from=prev; stale expected →
  ConcurrencyConflict + rollback; same-assignee → no-op
- frozen Protocol compat: assign()/reassign()/resolve_recipient() + isinstance
- transaction: emitter failure rolls back mutation + event; audit failure rolls back
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest

from backend.services.automation.assignment_service import (
    ASSIGNMENT_NO_CANDIDATE,
    AssignmentEventEmitter,
    AssignmentService,
)
from backend.services.automation.contracts import (
    EVENT_TASK_ASSIGNED,
    AssignmentService as AssignmentServiceProtocol,
)
from backend.services.automation.domain.enums import AssignmentSource, TaskStatus
from backend.services.automation.domain.primitives import (
    CausationId,
    CorrelationId,
    IdempotencyKey,
    OrganizationId,
    SourceIdentity,
    utc_now,
)
from backend.services.automation.errors import (
    AutomationNotFound,
    ConcurrencyConflict,
    InactiveMember,
    MissingRole,
    NoEligibleCandidate,
    SystemUserNotAssignable,
)
from backend.services.automation.ports import (
    AssignmentDecision,
    AuditEntry,
    MemberRef,
    Membership,
    TaskAssignmentContext,
)
from backend.services.automation.repositories import TaskRecord
from backend.services.organization.domain.models import SYSTEM_USER_ID

SYSTEM_UUID = UUID(SYSTEM_USER_ID)


def utc_now_aware() -> datetime:
    return utc_now()


# --------------------------------------------------------------------------- #
# fakes                                                                        #
# --------------------------------------------------------------------------- #


class FakeTaskRepository:
    """Two-phase AutomationTaskRepository: pending writes apply ONLY on commit.

    Mirrors the real adapter contract (cas_or_raise):
    - same-assignee short-circuit (assigned_to == expected_assigned_to) → no-op
    - stale CAS guard → ConcurrencyConflict
    - cross-org / unknown → AutomationNotFound
    """

    def __init__(self) -> None:
        self._rows: dict[str, TaskRecord] = {}
        self._pending: dict[str, TaskRecord] = {}
        self.update_calls: list[dict] = []

    def seed(self, record: TaskRecord) -> None:
        self._rows[str(record.id)] = record

    def apply_pending(self) -> None:
        self._rows.update(self._pending)
        self._pending.clear()

    def discard_pending(self) -> None:
        self._pending.clear()

    async def get(self, organization_id: UUID, task_id: UUID) -> TaskRecord | None:
        row = self._rows.get(str(task_id))
        if row is None or row.organization_id != organization_id:
            return None
        return row

    async def find_by_job_key(self, organization_id, job_key):  # pragma: no cover
        return None

    async def create(self, record: TaskRecord) -> TaskRecord:  # pragma: no cover
        raise NotImplementedError

    async def update_assignment(
        self,
        organization_id: UUID,
        task_id: UUID,
        *,
        expected_assigned_to: UUID | None,
        assigned_to: UUID | None,
        assigned_role: str | None = None,
        assigned_by: UUID | None = None,
        assigned_at: datetime | None = None,
    ) -> TaskRecord:
        self.update_calls.append(
            {
                "organization_id": organization_id,
                "task_id": task_id,
                "expected_assigned_to": expected_assigned_to,
                "assigned_to": assigned_to,
                "assigned_role": assigned_role,
                "assigned_by": assigned_by,
                "assigned_at": assigned_at,
            }
        )
        row = self._rows.get(str(task_id))
        if row is None or row.organization_id != organization_id:
            raise AutomationNotFound("automation_task", task_id)
        if assigned_to == expected_assigned_to:
            return row  # same-assignee idempotent no-op — no write
        if row.assigned_to != expected_assigned_to:
            raise ConcurrencyConflict("automation_task", task_id)
        updated = replace(
            row,
            assigned_to=assigned_to,
            assigned_role=assigned_role,
            assigned_by=assigned_by,
            assigned_at=assigned_at,
            reassigned_from=expected_assigned_to,
            updated_at=utc_now_aware(),
        )
        self._pending[str(task_id)] = updated
        return updated


class FakeCandidateProvider:
    """In-memory AssignmentCandidateProvider — strict explicit validation."""

    def __init__(self) -> None:
        self._memberships: dict[tuple[str, str], Membership] = {}
        self._pool: dict[tuple[str, str], list[MemberRef]] = {}
        self.validate_calls: list[tuple[UUID, UUID, str | None]] = []
        self.resolve_calls: list[tuple[UUID, str]] = []
        self.raise_capability = False
        self.resolve_decision: AssignmentDecision | None = None

    def add_member(
        self, org: UUID, user: UUID, *, role_key: str = "agent", status: str = "active"
    ) -> Membership:
        m = Membership(
            organization_id=org,
            user_id=user,
            role_key=role_key,
            status=status,
            version=1,
        )
        self._memberships[(str(org), str(user))] = m
        return m

    def set_pool(self, org: UUID, role_key: str, members: list[MemberRef]) -> None:
        self._pool[(str(org), role_key)] = list(members)

    async def validate_explicit_candidate(
        self,
        organization_id: UUID,
        user_id: UUID,
        *,
        role_key: str | None = None,
    ) -> Membership:
        self.validate_calls.append((organization_id, user_id, role_key))
        if user_id == SYSTEM_UUID:
            raise SystemUserNotAssignable(str(user_id))
        m = self._memberships.get((str(organization_id), str(user_id)))
        if m is None:
            raise NoEligibleCandidate(
                organization_id, user_id, reasons=("not_a_member",)
            )
        if m.status != "active":
            raise InactiveMember(organization_id, user_id)
        if role_key and m.role_key != role_key:
            raise NoEligibleCandidate(
                organization_id, user_id, reasons=("role_mismatch",)
            )
        return m

    async def resolve_role_pool_candidates(
        self,
        organization_id: UUID,
        role_key: str,
        *,
        exclude_user_ids: set[UUID] | None = None,
    ) -> list[MemberRef]:
        self.resolve_calls.append((organization_id, role_key))
        if not role_key:
            raise MissingRole(organization_id)
        return list(self._pool.get((str(organization_id), role_key), []))

    async def resolve(self, context: TaskAssignmentContext) -> AssignmentDecision:
        if self.resolve_decision is None:
            return AssignmentDecision(
                None, source=AssignmentSource.SYSTEM, reason="unset"
            )
        return self.resolve_decision


@dataclass
class FakeEmitter:
    """Two-phase emitter: writes land in ``pending``, visible ONLY on commit.

    Mirrors the Transactional Outbox (I10) — the INSERT is part of the caller's
    transaction, so rollback discards the event too.
    """

    assigned: list = field(default_factory=list)
    causation: list = field(default_factory=list)
    pending: list = field(default_factory=list)
    raise_on_assigned: bool = False

    async def emit_assigned(self, event, *, causation_id=None):
        if self.raise_on_assigned:
            raise RuntimeError("outbox write failed")
        self.pending.append(event)
        self.causation.append(causation_id)

    def apply_pending(self) -> None:
        self.assigned.extend(self.pending)
        self.pending.clear()

    def discard_pending(self) -> None:
        self.pending.clear()


@dataclass
class FakeAudit:
    entries: list = field(default_factory=list)
    raise_on_write: bool = False

    async def write(self, entry: AuditEntry) -> None:
        if self.raise_on_write:
            raise RuntimeError("audit write failed")
        self.entries.append(entry)


class FakeTransaction:
    """Commit applies pending repo+emitter writes; rollback discards them (atomicity)."""

    def __init__(self, repo: FakeTaskRepository, emitter: FakeEmitter | None = None) -> None:
        self._repo = repo
        self._emitter = emitter
        self.commits = 0
        self.rollbacks = 0

    async def commit(self) -> None:
        self.commits += 1
        self._repo.apply_pending()
        if self._emitter is not None:
            self._emitter.apply_pending()

    async def rollback(self) -> None:
        self.rollbacks += 1
        self._repo.discard_pending()
        if self._emitter is not None:
            self._emitter.discard_pending()


class _FixedClock:
    def __init__(self, now: datetime | None = None) -> None:
        self._now = now or utc_now_aware()

    def now(self) -> datetime:
        return self._now


# --------------------------------------------------------------------------- #
# helpers                                                                      #
# --------------------------------------------------------------------------- #


def make_service(
    *,
    repo: FakeTaskRepository | None = None,
    provider: FakeCandidateProvider | None = None,
    emitter: FakeEmitter | None = None,
    audit: FakeAudit | None = None,
    tx: FakeTransaction | None = None,
    now: datetime | None = None,
) -> tuple[AssignmentService, FakeTaskRepository, FakeTransaction]:
    repo = repo or FakeTaskRepository()
    emitter = emitter or FakeEmitter()
    tx = tx or FakeTransaction(repo, emitter)
    svc = AssignmentService(
        task_repository=repo,
        candidate_provider=provider or FakeCandidateProvider(),
        event_emitter=emitter,
        audit_writer=audit or FakeAudit(),
        transaction=tx,
        clock=_FixedClock(now),
    )
    return svc, repo, tx


def make_task(
    org: UUID, *, status: str = TaskStatus.PENDING.value, assigned_to: UUID | None = None
) -> TaskRecord:
    return TaskRecord(
        id=uuid4(),
        organization_id=org,
        job_key=f"task:REVIEW:{uuid4()}",
        task_type="REVIEW",
        title="Review deal",
        trigger_event_type="document.ready",
        deal_id=uuid4(),
        status=status,
        assigned_to=assigned_to,
        assigned_role="agent" if assigned_to is not None else None,
        created_at=utc_now_aware(),
        updated_at=utc_now_aware(),
    )


def org_and_user() -> tuple[UUID, UUID]:
    return uuid4(), uuid4()


def actor_user() -> SourceIdentity:
    return SourceIdentity.user(uuid4())


# --------------------------------------------------------------------------- #
# explicit assign                                                             #
# --------------------------------------------------------------------------- #


class TestAssignExplicit:
    async def test_explicit_assign_success(self) -> None:
        org, user = org_and_user()
        task = make_task(org)
        provider = FakeCandidateProvider()
        provider.add_member(org, user, role_key="agent")
        emitter = FakeEmitter()
        audit = FakeAudit()
        repo = FakeTaskRepository()
        repo.seed(task)
        svc, repo, tx = make_service(
            repo=repo, provider=provider, emitter=emitter, audit=audit
        )
        actor = actor_user()
        now = utc_now_aware()

        updated = await svc.assign_explicit(
            org,
            task.id,
            user,
            request_id="req-1",
            actor=actor,
            causation_id=CausationId(uuid4()),
            correlation_id=CorrelationId(uuid4()),
        )

        assert updated.assigned_to == user
        assert updated.assigned_role == "agent"
        assert updated.assigned_by == actor.actor_id
        assert updated.reassigned_from is None
        # committed → visible through the repo
        assert (await repo.get(org, task.id)).assigned_to == user
        assert len(emitter.assigned) == 1
        event = emitter.assigned[0]
        assert event.event_type == EVENT_TASK_ASSIGNED
        assert event.task_id == task.id
        assert event.assignee_id == user
        assert event.role == "agent"
        assert event.reassigned_from is None
        assert event.source == AssignmentSource.EXPLICIT.value
        assert event.actor == str(actor.actor_id)
        assert len(audit.entries) == 1
        assert audit.entries[0].event_name == EVENT_TASK_ASSIGNED
        assert audit.entries[0].organization_id == org
        assert tx.commits == 1
        assert tx.rollbacks == 0

    async def test_explicit_inactive_member_raises(self) -> None:
        org, user = org_and_user()
        task = make_task(org)
        provider = FakeCandidateProvider()
        provider.add_member(org, user, role_key="agent", status="inactive")
        repo = FakeTaskRepository()
        repo.seed(task)
        svc, repo, tx = make_service(repo=repo, provider=provider)

        with pytest.raises(InactiveMember):
            await svc.assign_explicit(
                org,
                task.id,
                user,
                request_id="req-1",
                actor=actor_user(),
                causation_id=CausationId(uuid4()),
                correlation_id=CorrelationId(uuid4()),
            )
        assert (await repo.get(org, task.id)).assigned_to is None
        assert tx.rollbacks == 1

    async def test_explicit_not_a_member_raises(self) -> None:
        org, user = org_and_user()
        task = make_task(org)
        repo = FakeTaskRepository()
        repo.seed(task)
        svc, repo, tx = make_service(repo=repo, provider=FakeCandidateProvider())

        with pytest.raises(NoEligibleCandidate):
            await svc.assign_explicit(
                org,
                task.id,
                user,
                request_id="req-1",
                actor=actor_user(),
                causation_id=CausationId(uuid4()),
                correlation_id=CorrelationId(uuid4()),
            )
        assert tx.rollbacks == 1

    async def test_explicit_foreign_org_not_found(self) -> None:
        org, user = org_and_user()
        other_org = uuid4()
        task = make_task(org)  # task belongs to org, command scoped to other_org
        provider = FakeCandidateProvider()
        provider.add_member(other_org, user, role_key="agent")
        repo = FakeTaskRepository()
        repo.seed(task)
        svc, repo, tx = make_service(repo=repo, provider=provider)

        with pytest.raises(AutomationNotFound):
            await svc.assign_explicit(
                other_org,
                task.id,
                user,
                request_id="req-1",
                actor=actor_user(),
                causation_id=CausationId(uuid4()),
                correlation_id=CorrelationId(uuid4()),
            )
        assert tx.rollbacks == 1

    async def test_explicit_system_user_raises(self) -> None:
        org, _ = org_and_user()
        task = make_task(org)
        repo = FakeTaskRepository()
        repo.seed(task)
        svc, repo, tx = make_service(repo=repo, provider=FakeCandidateProvider())

        with pytest.raises(SystemUserNotAssignable):
            await svc.assign_explicit(
                org,
                task.id,
                SYSTEM_UUID,
                request_id="req-1",
                actor=actor_user(),
                causation_id=CausationId(uuid4()),
                correlation_id=CorrelationId(uuid4()),
            )
        assert tx.rollbacks == 1

    async def test_explicit_role_key_required_enforced(self) -> None:
        org, user = org_and_user()
        task = make_task(org)
        provider = FakeCandidateProvider()
        provider.add_member(org, user, role_key="manager")  # wrong role for task
        repo = FakeTaskRepository()
        repo.seed(task)
        svc, repo, tx = make_service(repo=repo, provider=provider)

        with pytest.raises(NoEligibleCandidate):
            await svc.assign_explicit(
                org,
                task.id,
                user,
                request_id="req-1",
                actor=actor_user(),
                causation_id=CausationId(uuid4()),
                correlation_id=CorrelationId(uuid4()),
                role_key="agent",
            )
        assert tx.rollbacks == 1

    async def test_explicit_already_assigned_same_user_idempotent(self) -> None:
        org, user = org_and_user()
        task = make_task(org, assigned_to=user)
        provider = FakeCandidateProvider()
        provider.add_member(org, user, role_key="agent")
        emitter = FakeEmitter()
        audit = FakeAudit()
        repo = FakeTaskRepository()
        repo.seed(task)
        svc, repo, tx = make_service(
            repo=repo, provider=provider, emitter=emitter, audit=audit
        )

        result = await svc.assign_explicit(
            org,
            task.id,
            user,
            request_id="req-1",
            actor=actor_user(),
            causation_id=CausationId(uuid4()),
            correlation_id=CorrelationId(uuid4()),
        )

        assert result.assigned_to == user
        assert len(emitter.assigned) == 0  # no duplicate event
        assert len(audit.entries) == 0  # true no-op
        assert len(repo.update_calls) == 0
        assert tx.commits == 1

    async def test_explicit_already_assigned_different_user_conflict(self) -> None:
        org, user = org_and_user()
        other = uuid4()
        task = make_task(org, assigned_to=other)
        provider = FakeCandidateProvider()
        provider.add_member(org, user, role_key="agent")
        repo = FakeTaskRepository()
        repo.seed(task)
        svc, repo, tx = make_service(repo=repo, provider=provider)

        with pytest.raises(ConcurrencyConflict):
            await svc.assign_explicit(
                org,
                task.id,
                user,
                request_id="req-1",
                actor=actor_user(),
                causation_id=CausationId(uuid4()),
                correlation_id=CorrelationId(uuid4()),
            )
        assert (await repo.get(org, task.id)).assigned_to == other
        assert tx.rollbacks == 1

    async def test_explicit_unknown_task_not_found(self) -> None:
        org, user = org_and_user()
        svc, repo, tx = make_service(repo=FakeTaskRepository(), provider=FakeCandidateProvider())
        with pytest.raises(AutomationNotFound):
            await svc.assign_explicit(
                org,
                uuid4(),
                user,
                request_id="req-1",
                actor=actor_user(),
                causation_id=CausationId(uuid4()),
                correlation_id=CorrelationId(uuid4()),
            )
        assert tx.rollbacks == 1


# --------------------------------------------------------------------------- #
# role-pool assign                                                            #
# --------------------------------------------------------------------------- #


class TestAssignRolePool:
    async def test_role_pool_assign_success(self) -> None:
        org, user = org_and_user()
        task = make_task(org)
        provider = FakeCandidateProvider()
        provider.set_pool(org, "agent", [MemberRef(user_id=user, role_key="agent")])
        emitter = FakeEmitter()
        audit = FakeAudit()
        repo = FakeTaskRepository()
        repo.seed(task)
        svc, repo, tx = make_service(
            repo=repo, provider=provider, emitter=emitter, audit=audit
        )

        updated = await svc.assign_role_pool(
            org,
            task.id,
            "agent",
            request_id="req-1",
            actor=actor_user(),
            causation_id=CausationId(uuid4()),
            correlation_id=CorrelationId(uuid4()),
        )

        assert updated is not None
        assert updated.assigned_to == user
        assert updated.assigned_role == "agent"
        assert len(emitter.assigned) == 1
        event = emitter.assigned[0]
        assert event.source == AssignmentSource.ROLE_POOL.value
        assert event.assignee_id == user
        assert event.reassigned_from is None
        assert audit.entries[0].details["reason"] == "role_pool_first"
        assert tx.commits == 1

    async def test_role_pool_deterministic_first_of_two(self) -> None:
        org, _ = org_and_user()
        first, second = uuid4(), uuid4()
        task = make_task(org)
        provider = FakeCandidateProvider()
        # stable pool order — joined_at ASC, id ASC (contract); first wins
        provider.set_pool(
            org,
            "agent",
            [
                MemberRef(user_id=first, role_key="agent"),
                MemberRef(user_id=second, role_key="agent"),
            ],
        )
        repo = FakeTaskRepository()
        repo.seed(task)
        svc, repo, tx = make_service(repo=repo, provider=provider)

        updated = await svc.assign_role_pool(
            org,
            task.id,
            "agent",
            request_id="req-1",
            actor=actor_user(),
            causation_id=CausationId(uuid4()),
            correlation_id=CorrelationId(uuid4()),
        )

        assert updated.assigned_to == first
        assert (await repo.get(org, task.id)).assigned_to == first

    async def test_role_pool_empty_stable_no_candidate(self) -> None:
        org, _ = org_and_user()
        task = make_task(org)
        provider = FakeCandidateProvider()  # empty pool
        emitter = FakeEmitter()
        audit = FakeAudit()
        repo = FakeTaskRepository()
        repo.seed(task)
        svc, repo, tx = make_service(
            repo=repo, provider=provider, emitter=emitter, audit=audit
        )

        result = await svc.assign_role_pool(
            org,
            task.id,
            "agent",
            request_id="req-1",
            actor=actor_user(),
            causation_id=CausationId(uuid4()),
            correlation_id=CorrelationId(uuid4()),
        )

        assert result is None  # stable no-candidate result
        assert (await repo.get(org, task.id)).assigned_to is None  # unassigned
        assert len(emitter.assigned) == 0  # no task.assigned event
        assert len(audit.entries) == 1
        entry = audit.entries[0]
        assert entry.event_name == ASSIGNMENT_NO_CANDIDATE
        assert entry.details["reason"] == "role_pool_empty"
        assert entry.details["role_code"] == "agent"
        assert tx.commits == 1  # commits — no fallback, no raise

    async def test_role_pool_missing_role_raises(self) -> None:
        org, _ = org_and_user()
        task = make_task(org)
        repo = FakeTaskRepository()
        repo.seed(task)
        svc, repo, tx = make_service(repo=repo, provider=FakeCandidateProvider())

        with pytest.raises(MissingRole):
            await svc.assign_role_pool(
                org,
                task.id,
                "",
                request_id="req-1",
                actor=actor_user(),
                causation_id=CausationId(uuid4()),
                correlation_id=CorrelationId(uuid4()),
            )
        assert tx.rollbacks == 1

    async def test_role_pool_task_already_assigned_conflict(self) -> None:
        org, user = org_and_user()
        other = uuid4()
        task = make_task(org, assigned_to=other)
        provider = FakeCandidateProvider()
        provider.set_pool(org, "agent", [MemberRef(user_id=user, role_key="agent")])
        repo = FakeTaskRepository()
        repo.seed(task)
        svc, repo, tx = make_service(repo=repo, provider=provider)

        with pytest.raises(ConcurrencyConflict):
            await svc.assign_role_pool(
                org,
                task.id,
                "agent",
                request_id="req-1",
                actor=actor_user(),
                causation_id=CausationId(uuid4()),
                correlation_id=CorrelationId(uuid4()),
            )
        assert tx.rollbacks == 1


# --------------------------------------------------------------------------- #
# reassign                                                                    #
# --------------------------------------------------------------------------- #


class TestReassignTask:
    async def test_reassign_records_reassigned_from(self) -> None:
        org, prev, new = uuid4(), uuid4(), uuid4()
        task = make_task(org, assigned_to=prev)
        provider = FakeCandidateProvider()
        provider.add_member(org, new, role_key="agent")
        emitter = FakeEmitter()
        audit = FakeAudit()
        repo = FakeTaskRepository()
        repo.seed(task)
        svc, repo, tx = make_service(
            repo=repo, provider=provider, emitter=emitter, audit=audit
        )

        updated = await svc.reassign_task(
            org,
            task.id,
            new,
            prev,
            actor=actor_user(),
            correlation_id=CorrelationId(uuid4()),
            causation_id=CausationId(uuid4()),
        )

        assert updated.assigned_to == new
        assert updated.reassigned_from == prev  # previous-metadata preservation
        assert len(emitter.assigned) == 1
        event = emitter.assigned[0]
        assert event.assignee_id == new
        assert event.reassigned_from == prev
        assert event.source == AssignmentSource.EXPLICIT.value
        assert audit.entries[0].details["reason"] == "reassign"
        assert audit.entries[0].details["reassigned_from"] == str(prev)
        assert tx.commits == 1

    async def test_reassign_stale_expected_concurrency_conflict(self) -> None:
        org, prev, new, actual = uuid4(), uuid4(), uuid4(), uuid4()
        task = make_task(org, assigned_to=actual)  # current != expected(prev)
        provider = FakeCandidateProvider()
        provider.add_member(org, new, role_key="agent")
        repo = FakeTaskRepository()
        repo.seed(task)
        svc, repo, tx = make_service(repo=repo, provider=provider)

        with pytest.raises(ConcurrencyConflict) as exc:
            await svc.reassign_task(
                org,
                task.id,
                new,
                prev,
                actor=actor_user(),
                correlation_id=CorrelationId(uuid4()),
                causation_id=CausationId(uuid4()),
            )
        assert exc.value.details["actual_assigned_to"] == str(actual)
        assert (await repo.get(org, task.id)).assigned_to == actual  # unchanged
        assert tx.rollbacks == 1

    async def test_reassign_same_assignee_idempotent(self) -> None:
        org, user = org_and_user()
        task = make_task(org, assigned_to=user)
        provider = FakeCandidateProvider()
        provider.add_member(org, user, role_key="agent")
        emitter = FakeEmitter()
        repo = FakeTaskRepository()
        repo.seed(task)
        svc, repo, tx = make_service(
            repo=repo, provider=provider, emitter=emitter
        )

        updated = await svc.reassign_task(
            org,
            task.id,
            user,
            user,
            actor=actor_user(),
            correlation_id=CorrelationId(uuid4()),
            causation_id=CausationId(uuid4()),
        )

        assert updated.assigned_to == user
        assert len(emitter.assigned) == 0  # no duplicate event
        assert tx.commits == 1

    async def test_reassign_inactive_new_assignee_raises(self) -> None:
        org, prev, new = uuid4(), uuid4(), uuid4()
        task = make_task(org, assigned_to=prev)
        provider = FakeCandidateProvider()
        provider.add_member(org, new, role_key="agent", status="inactive")
        repo = FakeTaskRepository()
        repo.seed(task)
        svc, repo, tx = make_service(repo=repo, provider=provider)

        with pytest.raises(InactiveMember):
            await svc.reassign_task(
                org,
                task.id,
                new,
                prev,
                actor=actor_user(),
                correlation_id=CorrelationId(uuid4()),
                causation_id=CausationId(uuid4()),
            )
        assert tx.rollbacks == 1


# --------------------------------------------------------------------------- #
# frozen Protocol compatibility + transaction atomicity                       #
# --------------------------------------------------------------------------- #


class TestFrozenProtocol:
    async def test_service_satisfies_frozen_protocol(self) -> None:
        svc, _, _ = make_service()
        assert isinstance(svc, AssignmentServiceProtocol)
        assert isinstance(svc, AssignmentService)

    async def test_assign_delegates_explicit_decision(self) -> None:
        org, user = org_and_user()
        task = make_task(org)
        provider = FakeCandidateProvider()
        provider.add_member(org, user, role_key="agent")
        emitter = FakeEmitter()
        repo = FakeTaskRepository()
        repo.seed(task)
        svc, repo, tx = make_service(
            repo=repo, provider=provider, emitter=emitter
        )
        decision = AssignmentDecision(
            assignee_user_id=user, source=AssignmentSource.EXPLICIT
        )

        await svc.assign(
            task_id=task.id,
            organization_id=OrganizationId(org),
            decision=decision,
            actor=actor_user(),
            job_key=IdempotencyKey(f"command:{org}:req-1"),
        )

        assert (await repo.get(org, task.id)).assigned_to == user
        assert len(emitter.assigned) == 1
        assert tx.commits == 1

    async def test_assign_without_assignee_audits_no_candidate(self) -> None:
        org, _ = org_and_user()
        task = make_task(org)
        emitter = FakeEmitter()
        audit = FakeAudit()
        repo = FakeTaskRepository()
        repo.seed(task)
        svc, repo, tx = make_service(
            repo=repo, provider=FakeCandidateProvider(), emitter=emitter, audit=audit
        )
        decision = AssignmentDecision(
            None, source=AssignmentSource.ROLE_POOL, reason="role_pool_empty"
        )

        await svc.assign(
            task_id=task.id,
            organization_id=OrganizationId(org),
            decision=decision,
            actor=actor_user(),
            job_key=IdempotencyKey(f"command:{org}:req-1"),
        )

        assert (await repo.get(org, task.id)).assigned_to is None  # unassigned
        assert len(emitter.assigned) == 0  # no event
        assert audit.entries[0].event_name == ASSIGNMENT_NO_CANDIDATE
        assert audit.entries[0].details["reason"] == "role_pool_empty"
        assert tx.commits == 1

    async def test_protocol_reassign_reads_current_as_expected(self) -> None:
        org, prev, new = uuid4(), uuid4(), uuid4()
        task = make_task(org, assigned_to=prev)
        provider = FakeCandidateProvider()
        provider.add_member(org, new, role_key="agent")
        emitter = FakeEmitter()
        repo = FakeTaskRepository()
        repo.seed(task)
        svc, repo, tx = make_service(
            repo=repo, provider=provider, emitter=emitter
        )

        await svc.reassign(
            task_id=task.id,
            organization_id=OrganizationId(org),
            new_assignee_id=new,
            actor=actor_user(),
            job_key=IdempotencyKey(f"reassign:{task.id}"),
        )

        row = await repo.get(org, task.id)
        assert row.assigned_to == new
        assert row.reassigned_from == prev
        assert len(emitter.assigned) == 1
        assert emitter.assigned[0].reassigned_from == prev

    async def test_resolve_recipient_delegates_to_provider(self) -> None:
        org, user = org_and_user()
        provider = FakeCandidateProvider()
        provider.resolve_decision = AssignmentDecision(
            user, source=AssignmentSource.DEAL_SCOPED, reason="deal_creator_validated"
        )
        svc, _, _ = make_service(provider=provider)
        context = TaskAssignmentContext(
            task_type="REVIEW", deal_id=uuid4(), organization_id=org
        )

        decision = await svc.resolve_recipient(context)

        assert decision.assignee_user_id == user
        assert decision.source == AssignmentSource.DEAL_SCOPED


class TestTransactionAtomicity:
    async def test_emitter_failure_rolls_back_mutation_and_event(self) -> None:
        org, user = org_and_user()
        task = make_task(org)
        provider = FakeCandidateProvider()
        provider.add_member(org, user, role_key="agent")
        emitter = FakeEmitter(raise_on_assigned=True)
        repo = FakeTaskRepository()
        repo.seed(task)
        svc, repo, tx = make_service(
            repo=repo, provider=provider, emitter=emitter
        )

        with pytest.raises(RuntimeError):
            await svc.assign_explicit(
                org,
                task.id,
                user,
                request_id="req-1",
                actor=actor_user(),
                causation_id=CausationId(uuid4()),
                correlation_id=CorrelationId(uuid4()),
            )

        # rollback discarded the pending mutation — task still unassigned
        assert (await repo.get(org, task.id)).assigned_to is None
        assert len(emitter.assigned) == 0
        assert tx.commits == 0
        assert tx.rollbacks == 1

    async def test_audit_failure_rolls_back_mutation_and_event(self) -> None:
        org, user = org_and_user()
        task = make_task(org)
        provider = FakeCandidateProvider()
        provider.add_member(org, user, role_key="agent")
        emitter = FakeEmitter()
        audit = FakeAudit(raise_on_write=True)
        repo = FakeTaskRepository()
        repo.seed(task)
        svc, repo, tx = make_service(
            repo=repo, provider=provider, emitter=emitter, audit=audit
        )

        with pytest.raises(RuntimeError):
            await svc.assign_explicit(
                org,
                task.id,
                user,
                request_id="req-1",
                actor=actor_user(),
                causation_id=CausationId(uuid4()),
                correlation_id=CorrelationId(uuid4()),
            )

        assert (await repo.get(org, task.id)).assigned_to is None
        assert len(emitter.assigned) == 0
        assert tx.commits == 0
        assert tx.rollbacks == 1

    async def test_role_pool_empty_commit_is_visible(self) -> None:
        org, _ = org_and_user()
        task = make_task(org)
        audit = FakeAudit()
        repo = FakeTaskRepository()
        repo.seed(task)
        svc, repo, tx = make_service(
            repo=repo, provider=FakeCandidateProvider(), audit=audit
        )

        result = await svc.assign_role_pool(
            org,
            task.id,
            "agent",
            request_id="req-1",
            actor=actor_user(),
            causation_id=CausationId(uuid4()),
            correlation_id=CorrelationId(uuid4()),
        )

        assert result is None
        assert (await repo.get(org, task.id)).assigned_to is None
        assert len(audit.entries) == 1  # committed audit entry visible
        assert tx.commits == 1
        assert tx.rollbacks == 0
