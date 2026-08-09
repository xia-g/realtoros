"""Unit tests — deal-scoped fallback + assignment strategy flag (slice 2b).

Covers the AssignmentService strategy command ``assign_deal_scoped``:

- deal creator (``deals.created_by``) validated as an ACTIVE member of the
  deal org (G0-B: ``deals.created_by`` is NOT automatic proof of membership)
  → assigned with source DEAL_SCOPED;
- ineligible creator (inactive / not-a-member / deal missing) → deterministic
  role-pool fallback → stable unassigned outcome (``assignment.no_candidate``
  audit, NO event, NO system-user fallback — I28);
- org-less deal → ``SourceOrganizationMissing``, cross-org deal →
  ``SourceOrganizationMismatch`` (I17 — propagated, never inferred);
- feature flag ``AUTOMATION_ASSIGNMENT_STRATEGY`` (plan §15): default
  ``deal_scoped`` (safe restricted fallback, capability-tolerant), ``membership``
  (G6-gated full chain via the OM-backed resolver; the SYSTEM fallback maps to
  a stable unassigned outcome — SYSTEM_USER_ID is never an assignee);
- one command = one transaction: exactly one update + one ``task.assigned``
  event + one audit entry + one commit (no dual writes); rollback of the flag
  is a pure env/constructor value — no schema changes.

Fakes only — the service composes ports, never persistence.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime
from uuid import UUID, uuid4

import pytest

from backend.services.automation.assignment_provider import CandidateSelection
from backend.services.automation.assignment_service import (
    ASSIGNMENT_NO_CANDIDATE,
    ASSIGNMENT_STRATEGY_DEFAULT,
    AssignmentService,
)
from backend.services.automation.contracts import (
    EVENT_TASK_ASSIGNED,
)
from backend.services.automation.domain.enums import AssignmentSource, TaskStatus
from backend.services.automation.domain.primitives import (
    CausationId,
    CorrelationId,
    SourceIdentity,
    utc_now,
)
from backend.services.automation.errors import (
    AutomationNotFound,
    ConcurrencyConflict,
    InactiveMember,
    MembershipCapabilityUnavailable,
    MissingRole,
    NoEligibleCandidate,
    SourceOrganizationMissing,
    SourceOrganizationMismatch,
    SystemUserNotAssignable,
    UnsupportedAssignmentStrategy,
)
from backend.services.automation.ports import (
    AuditEntry,
    DealRef,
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
    """Two-phase AutomationTaskRepository: pending writes apply ONLY on commit."""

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
    """In-memory AssignmentCandidateProvider — mirrors the real provider's
    chain semantics (explicit → deal-scoped → role-pool → system fallback),
    with a G0-B capability switch for the membership reader."""

    def __init__(self, *, capability_available: bool = True) -> None:
        self._available = capability_available
        self._memberships: dict[tuple[str, str], Membership] = {}
        self._pool: dict[tuple[str, str], list[MemberRef]] = {}
        self._deals: dict[str, DealRef] = {}
        self.deal_calls: list[tuple[UUID, UUID]] = []
        self.pool_calls: list[tuple[UUID, str]] = []
        self.select_calls: list[TaskAssignmentContext] = []

    # -- fixture setup ----------------------------------------------------- #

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

    def add_deal(
        self,
        deal_id: UUID,
        *,
        organization_id: UUID | None,
        created_by: UUID | None = None,
    ) -> None:
        self._deals[str(deal_id)] = DealRef(
            deal_id=deal_id,
            organization_id=organization_id,
            created_by=created_by or uuid4(),
        )

    # -- provider behavior -------------------------------------------------- #

    def _require(self) -> None:
        if not self._available:
            raise MembershipCapabilityUnavailable()

    async def validate_explicit_candidate(
        self,
        organization_id: UUID,
        user_id: UUID,
        *,
        role_key: str | None = None,
    ) -> Membership:
        if user_id == SYSTEM_UUID:
            raise SystemUserNotAssignable(str(user_id))
        self._require()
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
        self.pool_calls.append((organization_id, role_key))
        if not role_key:
            raise MissingRole(organization_id)
        self._require()
        refs = list(self._pool.get((str(organization_id), role_key), []))
        if exclude_user_ids:
            refs = [r for r in refs if r.user_id not in exclude_user_ids]
        return refs

    async def resolve_deal_scoped_candidate(
        self,
        organization_id: UUID,
        deal_id: UUID,
        *,
        role_key: str | None = None,
    ) -> CandidateSelection:
        self.deal_calls.append((organization_id, deal_id))
        ref = self._deals.get(str(deal_id))
        if ref is None:
            return CandidateSelection(
                None, AssignmentSource.DEAL_SCOPED, reason="deal_not_found"
            )
        if ref.organization_id is None:
            raise SourceOrganizationMissing(deal_id=deal_id)
        if ref.organization_id != organization_id:
            raise SourceOrganizationMismatch(
                expected=organization_id, actual=ref.organization_id
            )
        if ref.created_by is None:
            return CandidateSelection(
                None, AssignmentSource.DEAL_SCOPED, reason="deal_creator_missing"
            )
        creator = ref.created_by
        if creator == SYSTEM_UUID:
            return CandidateSelection(
                None,
                AssignmentSource.DEAL_SCOPED,
                reason="deal_creator_is_system_user",
                rejection_reason="system_user_not_assignable",
            )
        try:
            self._require()
            m = self._memberships.get((str(organization_id), str(creator)))
        except MembershipCapabilityUnavailable:
            return CandidateSelection(
                None,
                AssignmentSource.DEAL_SCOPED,
                reason="deal_scoped_capability_unavailable",
                capability_unavailable=True,
            )
        if m is None:
            return CandidateSelection(
                None,
                AssignmentSource.DEAL_SCOPED,
                reason="creator_not_a_member",
                rejection_reason="not_a_member",
            )
        if m.status != "active":
            return CandidateSelection(
                None,
                AssignmentSource.DEAL_SCOPED,
                reason="creator_inactive",
                rejection_reason="inactive_member",
            )
        if role_key and m.role_key != role_key:
            return CandidateSelection(
                None,
                AssignmentSource.DEAL_SCOPED,
                reason="creator_role_mismatch",
                rejection_reason="role_mismatch",
            )
        return CandidateSelection(
            creator,
            AssignmentSource.DEAL_SCOPED,
            matched_role=m.role_key,
            reason="deal_creator_validated",
        )

    async def select_candidate(
        self, context: TaskAssignmentContext
    ) -> CandidateSelection:
        self.select_calls.append(context)
        capability_unavailable = False
        if context.explicit_assignee_id is not None:
            selection = await self._try_explicit(context)
            capability_unavailable = (
                capability_unavailable or selection.capability_unavailable
            )
            if selection.user_id is not None:
                return selection
        if context.deal_id is not None:
            selection = await self.resolve_deal_scoped_candidate(
                context.organization_id,
                context.deal_id,
                role_key=context.required_role,
            )
            capability_unavailable = (
                capability_unavailable or selection.capability_unavailable
            )
            if selection.user_id is not None:
                return selection
        if context.required_role:
            try:
                pool = await self.resolve_role_pool_candidates(
                    context.organization_id, context.required_role
                )
            except MembershipCapabilityUnavailable:
                return CandidateSelection(
                    None,
                    AssignmentSource.ROLE_POOL,
                    reason="role_pool_capability_unavailable",
                    capability_unavailable=True,
                )
            if pool:
                pick = pool[0]
                return CandidateSelection(
                    pick.user_id,
                    AssignmentSource.ROLE_POOL,
                    matched_role=pick.role_key,
                    reason="role_pool_first",
                )
        return CandidateSelection(
            SYSTEM_UUID,
            AssignmentSource.SYSTEM,
            reason="system_fallback",
            capability_unavailable=capability_unavailable,
        )

    async def _try_explicit(
        self, context: TaskAssignmentContext
    ) -> CandidateSelection:
        user_id = context.explicit_assignee_id
        assert user_id is not None
        if user_id == SYSTEM_UUID:
            raise SystemUserNotAssignable(str(user_id))
        try:
            self._require()
            m = self._memberships.get((str(context.organization_id), str(user_id)))
        except MembershipCapabilityUnavailable:
            return CandidateSelection(
                None,
                AssignmentSource.EXPLICIT,
                reason="explicit_capability_unavailable",
                capability_unavailable=True,
            )
        if m is None:
            return CandidateSelection(
                None,
                AssignmentSource.EXPLICIT,
                reason="explicit_not_a_member",
                rejection_reason="not_a_member",
            )
        if m.status != "active":
            return CandidateSelection(
                None,
                AssignmentSource.EXPLICIT,
                reason="explicit_inactive",
                rejection_reason="inactive_member",
            )
        if context.required_role and m.role_key != context.required_role:
            return CandidateSelection(
                None,
                AssignmentSource.EXPLICIT,
                reason="explicit_role_mismatch",
                rejection_reason="role_mismatch",
            )
        return CandidateSelection(
            user_id,
            AssignmentSource.EXPLICIT,
            matched_role=context.required_role or m.role_key,
            reason="explicit_validated",
        )


@dataclass
class FakeEmitter:
    """Two-phase emitter: writes land in ``pending``, visible ONLY on commit."""

    assigned: list = field(default_factory=list)
    causation: list = field(default_factory=list)
    pending: list = field(default_factory=list)

    async def emit_assigned(self, event, *, causation_id=None):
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

    async def write(self, entry: AuditEntry) -> None:
        self.entries.append(entry)


class FakeTransaction:
    """Commit applies pending repo+emitter writes; rollback discards them."""

    def __init__(self, repo: FakeTaskRepository, emitter: FakeEmitter) -> None:
        self._repo = repo
        self._emitter = emitter
        self.commits = 0
        self.rollbacks = 0

    async def commit(self) -> None:
        self.commits += 1
        self._repo.apply_pending()
        self._emitter.apply_pending()

    async def rollback(self) -> None:
        self.rollbacks += 1
        self._repo.discard_pending()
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
    strategy: str = ASSIGNMENT_STRATEGY_DEFAULT,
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
        clock=_FixedClock(),
        strategy=strategy,
    )
    return svc, repo, tx


def make_task(
    org: UUID,
    *,
    status: str = TaskStatus.PENDING.value,
    assigned_to: UUID | None = None,
    assigned_role: str | None = None,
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
        assigned_role=assigned_role or ("agent" if assigned_to is not None else None),
        created_at=utc_now_aware(),
        updated_at=utc_now_aware(),
    )


def org_and_user() -> tuple[UUID, UUID]:
    return uuid4(), uuid4()


def actor_user() -> SourceIdentity:
    return SourceIdentity.user(uuid4())


async def run_deal_scoped(
    svc: AssignmentService,
    org: UUID,
    task_id: UUID,
    deal_id: UUID,
) -> TaskRecord | None:
    return await svc.assign_deal_scoped(
        org,
        task_id,
        deal_id,
        request_id="req-1",
        actor=actor_user(),
        causation_id=CausationId(uuid4()),
        correlation_id=CorrelationId(uuid4()),
    )


# --------------------------------------------------------------------------- #
# deal-scoped fallback (default mode)                                          #
# --------------------------------------------------------------------------- #


class TestAssignDealScoped:
    async def test_eligible_creator_assigned_deal_scoped_no_dual_writes(self) -> None:
        """Eligible deal creator wins over the role pool — one tx, one event."""
        org, creator = org_and_user()
        other = uuid4()
        deal = uuid4()
        task = make_task(org, assigned_role="agent")
        provider = FakeCandidateProvider()
        provider.add_member(org, creator, role_key="agent")
        provider.set_pool(
            org,
            "agent",
            [
                MemberRef(user_id=other, role_key="agent"),
                MemberRef(user_id=creator, role_key="agent"),
            ],
        )
        provider.add_deal(deal, organization_id=org, created_by=creator)
        emitter = FakeEmitter()
        audit = FakeAudit()
        repo = FakeTaskRepository()
        repo.seed(task)
        svc, repo, tx = make_service(
            repo=repo, provider=provider, emitter=emitter, audit=audit
        )

        updated = await run_deal_scoped(svc, org, task.id, deal)

        assert updated.assigned_to == creator  # deal step BEFORE role pool
        assert updated.assigned_role == "agent"
        assert updated.assigned_by is not None
        assert (await repo.get(org, task.id)).assigned_to == creator
        # one command = one transaction: exactly one write, one event, one audit
        assert len(repo.update_calls) == 1
        assert repo.update_calls[0]["assigned_to"] == creator
        assert len(emitter.assigned) == 1
        event = emitter.assigned[0]
        assert event.event_type == EVENT_TASK_ASSIGNED
        assert event.assignee_id == creator
        assert event.source == AssignmentSource.DEAL_SCOPED.value
        assert len(audit.entries) == 1
        assert audit.entries[0].event_name == EVENT_TASK_ASSIGNED
        assert audit.entries[0].details["reason"] == "deal_creator_validated"
        assert tx.commits == 1
        assert tx.rollbacks == 0

    async def test_inactive_creator_no_pool_unassigned_stable_reason(self) -> None:
        """Inactive creator rejected (rejection_reason inactive_member) → task
        stays unassigned with a stable audit reason when the pool is empty."""
        org, creator = org_and_user()
        deal = uuid4()
        task = make_task(org, assigned_role="agent")
        provider = FakeCandidateProvider()
        provider.add_member(org, creator, role_key="agent", status="inactive")
        provider.add_deal(deal, organization_id=org, created_by=creator)
        emitter = FakeEmitter()
        audit = FakeAudit()
        repo = FakeTaskRepository()
        repo.seed(task)
        svc, repo, tx = make_service(
            repo=repo, provider=provider, emitter=emitter, audit=audit
        )

        result = await run_deal_scoped(svc, org, task.id, deal)

        assert result is None  # stable no-candidate result
        assert (await repo.get(org, task.id)).assigned_to is None
        assert len(emitter.assigned) == 0  # NO task.assigned event
        assert len(audit.entries) == 1
        entry = audit.entries[0]
        assert entry.event_name == ASSIGNMENT_NO_CANDIDATE
        assert entry.details["reason"] == "creator_inactive"
        assert entry.details["rejection_reason"] == "inactive_member"
        assert entry.details["source"] == AssignmentSource.DEAL_SCOPED.value
        assert entry.details["strategy"] == "deal_scoped"
        assert tx.commits == 1  # commits — no fallback, no raise

    async def test_creator_not_a_member_unassigned(self) -> None:
        """deals.created_by is NOT automatic proof of membership (G0-B)."""
        org, creator = org_and_user()
        deal = uuid4()
        task = make_task(org, assigned_role="agent")
        provider = FakeCandidateProvider()
        provider.add_deal(deal, organization_id=org, created_by=creator)  # no member
        audit = FakeAudit()
        repo = FakeTaskRepository()
        repo.seed(task)
        svc, repo, tx = make_service(repo=repo, provider=provider, audit=audit)

        result = await run_deal_scoped(svc, org, task.id, deal)

        assert result is None
        assert (await repo.get(org, task.id)).assigned_to is None
        assert audit.entries[0].details["reason"] == "creator_not_a_member"
        assert audit.entries[0].details["rejection_reason"] == "not_a_member"

    async def test_inactive_creator_falls_to_deterministic_pool_first(self) -> None:
        """Role-pool fallback fires after the creator is rejected; the FIRST
        pool candidate (deterministic order) is picked."""
        org, creator = org_and_user()
        first, second = uuid4(), uuid4()
        deal = uuid4()
        task = make_task(org, assigned_role="agent")
        provider = FakeCandidateProvider()
        provider.add_member(org, creator, role_key="agent", status="inactive")
        provider.add_deal(deal, organization_id=org, created_by=creator)
        provider.set_pool(
            org,
            "agent",
            [
                MemberRef(user_id=first, role_key="agent"),
                MemberRef(user_id=second, role_key="agent"),
            ],
        )
        emitter = FakeEmitter()
        repo = FakeTaskRepository()
        repo.seed(task)
        svc, repo, tx = make_service(
            repo=repo, provider=provider, emitter=emitter
        )

        updated = await run_deal_scoped(svc, org, task.id, deal)

        assert updated.assigned_to == first
        assert updated.assigned_role == "agent"
        assert len(emitter.assigned) == 1
        assert emitter.assigned[0].source == AssignmentSource.ROLE_POOL.value
        assert (await repo.get(org, task.id)).assigned_to == first

    async def test_no_role_skips_pool_fallback_unassigned(self) -> None:
        """Without a task role there is no pool to query (I25 — no role
        inference): the chain ends at the stable creator rejection reason."""
        org, creator = org_and_user()
        deal = uuid4()
        task = make_task(org)  # assigned_role=None
        provider = FakeCandidateProvider()
        provider.add_member(org, creator, role_key="agent", status="inactive")
        provider.add_deal(deal, organization_id=org, created_by=creator)
        provider.set_pool(
            org, "agent", [MemberRef(user_id=uuid4(), role_key="agent")]
        )
        audit = FakeAudit()
        repo = FakeTaskRepository()
        repo.seed(task)
        svc, repo, tx = make_service(repo=repo, provider=provider, audit=audit)

        result = await run_deal_scoped(svc, org, task.id, deal)

        assert result is None
        assert provider.pool_calls == []  # pool never queried
        assert audit.entries[0].details["reason"] == "creator_inactive"

    async def test_org_less_deal_raises_source_org_missing(self) -> None:
        """Org-less deal (deals.organization_id NULL) → SourceOrganizationMissing
        (I17 — org is never inferred)."""
        org, _ = org_and_user()
        deal = uuid4()
        task = make_task(org)
        provider = FakeCandidateProvider()
        provider.add_deal(deal, organization_id=None)
        repo = FakeTaskRepository()
        repo.seed(task)
        svc, repo, tx = make_service(repo=repo, provider=provider)

        with pytest.raises(SourceOrganizationMissing):
            await run_deal_scoped(svc, org, task.id, deal)
        assert (await repo.get(org, task.id)).assigned_to is None
        assert tx.rollbacks == 1

    async def test_deal_org_mismatch_raises_source_org_mismatch(self) -> None:
        """Cross-org deal → SourceOrganizationMismatch (I17)."""
        org, other_org = uuid4(), uuid4()
        deal = uuid4()
        task = make_task(org)
        provider = FakeCandidateProvider()
        provider.add_deal(deal, organization_id=other_org)
        repo = FakeTaskRepository()
        repo.seed(task)
        svc, repo, tx = make_service(repo=repo, provider=provider)

        with pytest.raises(SourceOrganizationMismatch):
            await run_deal_scoped(svc, org, task.id, deal)
        assert tx.rollbacks == 1

    async def test_deal_not_found_stable_unassigned(self) -> None:
        """Unknown deal id → stable no-candidate outcome (deal_not_found)."""
        org, _ = org_and_user()
        task = make_task(org)
        repo = FakeTaskRepository()
        repo.seed(task)
        audit = FakeAudit()
        svc, repo, tx = make_service(
            repo=repo, provider=FakeCandidateProvider(), audit=audit
        )

        result = await run_deal_scoped(svc, org, task.id, uuid4())

        assert result is None
        assert (await repo.get(org, task.id)).assigned_to is None
        assert audit.entries[0].details["reason"] == "deal_not_found"
        assert tx.commits == 1

    async def test_same_assignee_idempotent_no_event(self) -> None:
        """Retry against the already-assigned creator is a no-op (no event)."""
        org, creator = org_and_user()
        deal = uuid4()
        task = make_task(org, assigned_to=creator)
        provider = FakeCandidateProvider()
        provider.add_member(org, creator, role_key="agent")
        provider.add_deal(deal, organization_id=org, created_by=creator)
        emitter = FakeEmitter()
        audit = FakeAudit()
        repo = FakeTaskRepository()
        repo.seed(task)
        svc, repo, tx = make_service(
            repo=repo, provider=provider, emitter=emitter, audit=audit
        )

        result = await run_deal_scoped(svc, org, task.id, deal)

        assert result is not None and result.assigned_to == creator
        assert len(emitter.assigned) == 0
        assert len(audit.entries) == 0
        assert len(repo.update_calls) == 0
        assert tx.commits == 1

    async def test_different_assignee_concurrency_conflict(self) -> None:
        """Already assigned to a DIFFERENT user → deterministic conflict."""
        org, creator, other = uuid4(), uuid4(), uuid4()
        deal = uuid4()
        task = make_task(org, assigned_to=other)
        provider = FakeCandidateProvider()
        provider.add_member(org, creator, role_key="agent")
        provider.add_deal(deal, organization_id=org, created_by=creator)
        repo = FakeTaskRepository()
        repo.seed(task)
        svc, repo, tx = make_service(repo=repo, provider=provider)

        with pytest.raises(ConcurrencyConflict):
            await run_deal_scoped(svc, org, task.id, deal)
        assert (await repo.get(org, task.id)).assigned_to == other
        assert tx.rollbacks == 1

    async def test_capability_unavailable_tolerated_restricted(self) -> None:
        """deal_scoped mode TOLERATES an unavailable membership capability
        (G0-B): stable unassigned outcome with capability_unavailable audited —
        never a hard failure, never an inference."""
        org, _ = org_and_user()
        deal = uuid4()
        task = make_task(org)
        provider = FakeCandidateProvider(capability_available=False)
        provider.add_deal(deal, organization_id=org, created_by=uuid4())
        audit = FakeAudit()
        repo = FakeTaskRepository()
        repo.seed(task)
        svc, repo, tx = make_service(repo=repo, provider=provider, audit=audit)

        result = await run_deal_scoped(svc, org, task.id, deal)

        assert result is None
        assert (await repo.get(org, task.id)).assigned_to is None
        entry = audit.entries[0]
        assert entry.details["capability_unavailable"] is True
        assert entry.details["reason"] == "deal_scoped_capability_unavailable"
        assert tx.commits == 1


# --------------------------------------------------------------------------- #
# strategy flag (AUTOMATION_ASSIGNMENT_STRATEGY, plan §15)                     #
# --------------------------------------------------------------------------- #


class TestAssignmentStrategyFlag:
    async def test_strategy_default_is_deal_scoped(self) -> None:
        """Safe default: the flag defaults to the restricted deal_scoped mode."""
        svc, _, _ = make_service()
        assert ASSIGNMENT_STRATEGY_DEFAULT == "deal_scoped"
        assert svc.strategy == "deal_scoped"

    async def test_strategy_invalid_value_raises(self) -> None:
        """Unknown strategy → deterministic UnsupportedAssignmentStrategy
        (never inferred, errors.py contract)."""
        with pytest.raises(UnsupportedAssignmentStrategy):
            make_service(strategy="least_loaded")

    async def test_membership_mode_role_pool_via_om_resolver(self) -> None:
        """membership mode runs the full membership-backed chain: an ineligible
        deal creator falls through to the OM-backed role pool (deterministic
        first candidate)."""
        org, creator = org_and_user()
        pool_member = uuid4()
        deal = uuid4()
        task = make_task(org, assigned_role="agent")
        provider = FakeCandidateProvider()
        provider.add_deal(deal, organization_id=org, created_by=creator)  # not a member
        provider.set_pool(
            org,
            "agent",
            [MemberRef(user_id=pool_member, role_key="agent")],
        )
        emitter = FakeEmitter()
        repo = FakeTaskRepository()
        repo.seed(task)
        svc, repo, tx = make_service(
            repo=repo, provider=provider, emitter=emitter, strategy="membership"
        )

        updated = await run_deal_scoped(svc, org, task.id, deal)

        assert updated.assigned_to == pool_member
        assert updated.assigned_role == "agent"
        assert len(emitter.assigned) == 1
        assert emitter.assigned[0].source == AssignmentSource.ROLE_POOL.value
        assert provider.select_calls  # full chain was used
        assert tx.commits == 1

    async def test_membership_mode_eligible_creator_assigned(self) -> None:
        """membership mode still assigns an eligible deal creator first."""
        org, creator = org_and_user()
        deal = uuid4()
        task = make_task(org)
        provider = FakeCandidateProvider()
        provider.add_member(org, creator, role_key="manager")
        provider.add_deal(deal, organization_id=org, created_by=creator)
        emitter = FakeEmitter()
        repo = FakeTaskRepository()
        repo.seed(task)
        svc, repo, tx = make_service(
            repo=repo, provider=provider, emitter=emitter, strategy="membership"
        )

        updated = await run_deal_scoped(svc, org, task.id, deal)

        assert updated.assigned_to == creator
        assert updated.assigned_role == "manager"
        assert emitter.assigned[0].source == AssignmentSource.DEAL_SCOPED.value

    async def test_membership_mode_system_fallback_not_assignable(self) -> None:
        """The provider's SYSTEM fallback is never an assignee (I28/ADR-054
        §2.9): membership mode maps it to a stable unassigned outcome."""
        org, _ = org_and_user()
        deal = uuid4()
        task = make_task(org)  # no role, no members anywhere
        provider = FakeCandidateProvider()
        provider.add_deal(deal, organization_id=org, created_by=uuid4())
        audit = FakeAudit()
        emitter = FakeEmitter()
        repo = FakeTaskRepository()
        repo.seed(task)
        svc, repo, tx = make_service(
            repo=repo, provider=provider, emitter=emitter, audit=audit,
            strategy="membership",
        )

        result = await run_deal_scoped(svc, org, task.id, deal)

        assert result is None
        assert (await repo.get(org, task.id)).assigned_to is None
        assert len(emitter.assigned) == 0  # SYSTEM_USER_ID never assigned
        entry = audit.entries[0]
        assert entry.details["reason"] == "system_fallback_not_assignable"
        assert entry.details["source"] == AssignmentSource.SYSTEM.value
        assert tx.commits == 1

    async def test_disabled_mode_restricted_no_system_assign(self) -> None:
        """deal_scoped (disabled/gated mode) NEVER assigns the system user —
        the restricted fallback ends at unassigned with a stable reason."""
        org, _ = org_and_user()
        deal = uuid4()
        task = make_task(org)
        provider = FakeCandidateProvider()
        provider.add_deal(deal, organization_id=org, created_by=uuid4())
        audit = FakeAudit()
        repo = FakeTaskRepository()
        repo.seed(task)
        svc, repo, tx = make_service(repo=repo, provider=provider, audit=audit)

        result = await run_deal_scoped(svc, org, task.id, deal)

        assert result is None
        assert (await repo.get(org, task.id)).assigned_to is None
        assert audit.entries[0].details["source"] == AssignmentSource.DEAL_SCOPED.value
        assert audit.entries[0].details["reason"] == "creator_not_a_member"
        assert audit.entries[0].details["strategy"] == "deal_scoped"

    async def test_rollback_flag_value_no_schema_change(self) -> None:
        """Rollback of the flag is a pure env/constructor value: switching back
        to ``deal_scoped`` on the same fakes restores the restricted fallback —
        no schema changes, no migrations, no new tables."""
        org, creator = org_and_user()
        deal = uuid4()
        provider = FakeCandidateProvider()
        provider.add_member(org, creator, role_key="agent")
        provider.add_deal(deal, organization_id=org, created_by=creator)

        # membership mode first
        svc_membership, repo_m, _ = make_service(provider=provider, strategy="membership")
        assert svc_membership.strategy == "membership"

        # rollback: same provider/repos, safe default value again
        svc_rollback, repo_r, tx_r = make_service(provider=provider)
        assert svc_rollback.strategy == ASSIGNMENT_STRATEGY_DEFAULT == "deal_scoped"

        task = make_task(org)
        repo_r.seed(task)
        updated = await run_deal_scoped(svc_rollback, org, task.id, deal)
        assert updated.assigned_to == creator  # restricted fallback intact
        assert tx_r.commits == 1
        assert tx_r.rollbacks == 0
