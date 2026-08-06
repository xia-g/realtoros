"""Unit tests — AssignmentCandidateProviderService (B5 assignment slice part 1).

Covers the B5-owned provider: explicit validation (active / inactive /
foreign-org / SYSTEM_USER_ID), role-pool candidates, deal-scoped resolution
(eligible / inactive / org mismatch / org-less / not-a-member — deals.created_by
is NOT automatic proof of membership), deterministic selection, stable
no-candidate reasons, capability-unavailable fallback, and structural Protocol
compatibility with the frozen ``AssignmentCandidateProvider`` (ports.py).

Fakes only — the provider composes ports, never persistence.
"""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest

from backend.services.automation.assignment_provider import (
    AssignmentCandidateProviderService,
    CandidateSelection,
)
from backend.services.automation.domain.enums import AssignmentSource, TaskPriority
from backend.services.automation.errors import (
    CandidateUnavailable,
    InactiveMember,
    MembershipCapabilityUnavailable,
    MissingRole,
    NoEligibleCandidate,
    SourceOrganizationMissing,
    SourceOrganizationMismatch,
    SystemUserNotAssignable,
)
from backend.services.automation.ports import (
    AssignmentCandidateProvider,
    AssignmentDecision,
    DealRef,
    MemberRef,
    Membership,
    TaskAssignmentContext,
    ValidationResult,
)
from backend.services.organization.domain.models import SYSTEM_USER_ID

SYSTEM_UUID = UUID(SYSTEM_USER_ID)


def _context(**overrides) -> TaskAssignmentContext:
    base = dict(
        task_type="REVIEW",
        deal_id=uuid4(),
        organization_id=uuid4(),
        priority=TaskPriority.NORMAL,
    )
    base.update(overrides)
    return TaskAssignmentContext(**base)


class FakeMembershipReader:
    """In-memory OrganizationMembershipReader with a G0-B capability switch."""

    def __init__(self, *, capability_available: bool = True) -> None:
        self._available = capability_available
        self._memberships: dict[tuple[str, str], Membership] = {}

    def add(
        self,
        org: UUID,
        user: UUID,
        *,
        role_key: str = "agent",
        status: str = "active",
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

    def _require(self) -> None:
        if not self._available:
            raise MembershipCapabilityUnavailable()

    async def is_active_member(self, organization_id, user_id) -> bool:
        self._require()
        m = self._memberships.get((str(organization_id), str(user_id)))
        return m is not None and m.status == "active"

    async def get_membership(self, organization_id, user_id) -> Membership | None:
        self._require()
        return self._memberships.get((str(organization_id), str(user_id)))

    async def list_active_members(self, organization_id, *, limit=100, offset=0) -> list[MemberRef]:
        self._require()
        return [
            MemberRef(user_id=m.user_id, role_key=m.role_key, status=m.status)
            for (org, _u), m in self._memberships.items()
            if org == str(organization_id) and m.status == "active"
        ][offset : offset + limit]

    async def list_members_by_role(self, organization_id, role_key, *, statuses=("active",)) -> list[MemberRef]:
        self._require()
        return [
            MemberRef(user_id=m.user_id, role_key=m.role_key, status=m.status)
            for (org, _u), m in self._memberships.items()
            if org == str(organization_id) and m.role_key == role_key and m.status in statuses
        ]

    async def validate_member(self, organization_id, user_id, role_keys=None) -> ValidationResult:
        self._require()
        m = self._memberships.get((str(organization_id), str(user_id)))
        if m is None:
            return ValidationResult(False, False, False, ("not_a_member",))
        is_active = m.status == "active"
        role_ok = role_keys is None or m.role_key in role_keys
        reasons: list[str] = []
        if not is_active:
            reasons.append("not_active")
        if role_keys is not None and not role_ok:
            reasons.append("role_mismatch")
        return ValidationResult(True, is_active, role_ok, tuple(reasons))


class FakeRolePool:
    """In-memory RolePoolResolver — deterministic order as given."""

    def __init__(self, *, capability_available: bool = True) -> None:
        self._available = capability_available
        self._members: dict[str, list[MemberRef]] = {}

    def set_candidates(self, role_key: str, refs: list[MemberRef]) -> None:
        self._members[role_key] = refs

    async def resolve_candidates(self, organization_id, role_key, *, exclude_user_ids=None) -> list[MemberRef]:
        if not self._available:
            raise MembershipCapabilityUnavailable()
        refs = list(self._members.get(role_key, []))
        if exclude_user_ids:
            refs = [r for r in refs if r.user_id not in exclude_user_ids]
        return refs

    async def validate_role_eligibility(self, organization_id, user_id, role_key) -> bool:
        if not self._available:
            raise MembershipCapabilityUnavailable()
        return any(
            r.user_id == user_id and r.role_key == role_key
            for r in self._members.get(role_key, [])
        )


class FakeDealGateway:
    """In-memory DealGateway."""

    def __init__(self) -> None:
        self._deals: dict[str, DealRef] = {}

    def add(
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

    async def get_deal(self, deal_id: UUID) -> DealRef | None:
        return self._deals.get(str(deal_id))


def make_provider(
    *,
    reader: FakeMembershipReader | None = None,
    role_pool: FakeRolePool | None = None,
    deal_gateway: FakeDealGateway | None = None,
    system_user_id: UUID | None = None,
) -> AssignmentCandidateProviderService:
    return AssignmentCandidateProviderService(
        reader=reader or FakeMembershipReader(),
        role_pool=role_pool or FakeRolePool(),
        deal_gateway=deal_gateway or FakeDealGateway(),
        system_user_id=system_user_id,
    )


class TestProtocolCompat:
    def test_provider_satisfies_frozen_protocol(self) -> None:
        provider = make_provider()
        assert isinstance(provider, AssignmentCandidateProvider)

    def test_resolve_returns_frozen_decision(self) -> None:
        provider = make_provider()
        decision = pytest_async(provider.resolve, _context())
        assert isinstance(decision, AssignmentDecision)


class TestValidateExplicitCandidate:
    def test_active_member_returns_membership(self) -> None:
        org, user = uuid4(), uuid4()
        reader = FakeMembershipReader()
        reader.add(org, user, role_key="manager")
        provider = make_provider(reader=reader)
        membership = pytest_async(provider.validate_explicit_candidate, org, user, role_key="manager")
        assert membership.user_id == user
        assert membership.role_key == "manager"

    def test_inactive_member_raises(self) -> None:
        org, user = uuid4(), uuid4()
        reader = FakeMembershipReader()
        reader.add(org, user, status="suspended")
        provider = make_provider(reader=reader)
        with pytest.raises(InactiveMember):
            pytest_async(provider.validate_explicit_candidate, org, user)

    def test_foreign_org_raises_no_eligible_candidate(self) -> None:
        org, user = uuid4(), uuid4()
        reader = FakeMembershipReader()
        reader.add(uuid4(), user)  # member of a DIFFERENT org
        provider = make_provider(reader=reader)
        with pytest.raises(NoEligibleCandidate):
            pytest_async(provider.validate_explicit_candidate, org, user)

    def test_role_mismatch_raises_no_eligible_candidate(self) -> None:
        org, user = uuid4(), uuid4()
        reader = FakeMembershipReader()
        reader.add(org, user, role_key="agent")
        provider = make_provider(reader=reader)
        with pytest.raises(NoEligibleCandidate):
            pytest_async(provider.validate_explicit_candidate, org, user, role_key="manager")

    def test_system_user_raises(self) -> None:
        org = uuid4()
        provider = make_provider()
        with pytest.raises(SystemUserNotAssignable):
            pytest_async(provider.validate_explicit_candidate, org, SYSTEM_UUID)

    def test_capability_unavailable_propagates(self) -> None:
        org, user = uuid4(), uuid4()
        provider = make_provider(reader=FakeMembershipReader(capability_available=False))
        with pytest.raises(MembershipCapabilityUnavailable):
            pytest_async(provider.validate_explicit_candidate, org, user)


class TestResolveRolePoolCandidates:
    def test_returns_pool_members(self) -> None:
        org = uuid4()
        refs = [MemberRef(user_id=uuid4(), role_key="agent")]
        pool = FakeRolePool()
        pool.set_candidates("agent", refs)
        provider = make_provider(role_pool=pool)
        result = pytest_async(provider.resolve_role_pool_candidates, org, "agent")
        assert result == refs

    def test_missing_role_raises(self) -> None:
        provider = make_provider()
        with pytest.raises(MissingRole):
            pytest_async(provider.resolve_role_pool_candidates, uuid4(), "")

    def test_exclude_user_ids_applied(self) -> None:
        org = uuid4()
        a, b = uuid4(), uuid4()
        pool = FakeRolePool()
        pool.set_candidates("agent", [MemberRef(user_id=a, role_key="agent"), MemberRef(user_id=b, role_key="agent")])
        provider = make_provider(role_pool=pool)
        result = pytest_async(provider.resolve_role_pool_candidates, org, "agent", exclude_user_ids={a})
        assert [r.user_id for r in result] == [b]


class TestResolveDealScopedCandidate:
    def test_eligible_creator_selected(self) -> None:
        org, deal, creator = uuid4(), uuid4(), uuid4()
        reader = FakeMembershipReader()
        reader.add(org, creator, role_key="manager")
        gateway = FakeDealGateway()
        gateway.add(deal, organization_id=org, created_by=creator)
        provider = make_provider(reader=reader, deal_gateway=gateway)
        selection = pytest_async(provider.resolve_deal_scoped_candidate, org, deal)
        assert selection.user_id == creator
        assert selection.source == AssignmentSource.DEAL_SCOPED
        assert selection.matched_role == "manager"
        assert selection.reason == "deal_creator_validated"

    def test_creator_not_a_member_rejected(self) -> None:
        """deals.created_by is NOT automatic proof of membership (G0-B)."""
        org, deal = uuid4(), uuid4()
        gateway = FakeDealGateway()
        gateway.add(deal, organization_id=org, created_by=uuid4())
        provider = make_provider(deal_gateway=gateway)  # empty reader
        selection = pytest_async(provider.resolve_deal_scoped_candidate, org, deal)
        assert selection.user_id is None
        assert selection.rejection_reason == "not_a_member"
        assert selection.reason == "creator_not_a_member"

    def test_inactive_creator_rejected(self) -> None:
        org, deal, creator = uuid4(), uuid4(), uuid4()
        reader = FakeMembershipReader()
        reader.add(org, creator, status="revoked")
        gateway = FakeDealGateway()
        gateway.add(deal, organization_id=org, created_by=creator)
        provider = make_provider(reader=reader, deal_gateway=gateway)
        selection = pytest_async(provider.resolve_deal_scoped_candidate, org, deal)
        assert selection.user_id is None
        assert selection.rejection_reason == "inactive_member"

    def test_creator_role_mismatch_rejected(self) -> None:
        org, deal, creator = uuid4(), uuid4(), uuid4()
        reader = FakeMembershipReader()
        reader.add(org, creator, role_key="agent")
        gateway = FakeDealGateway()
        gateway.add(deal, organization_id=org, created_by=creator)
        provider = make_provider(reader=reader, deal_gateway=gateway)
        selection = pytest_async(provider.resolve_deal_scoped_candidate, org, deal, role_key="manager")
        assert selection.user_id is None
        assert selection.rejection_reason == "role_mismatch"

    def test_deal_not_found_stable_reason(self) -> None:
        provider = make_provider()
        selection = pytest_async(provider.resolve_deal_scoped_candidate, uuid4(), uuid4())
        assert selection.user_id is None
        assert selection.reason == "deal_not_found"

    def test_org_less_deal_raises_source_org_missing(self) -> None:
        deal = uuid4()
        gateway = FakeDealGateway()
        gateway.add(deal, organization_id=None)
        provider = make_provider(deal_gateway=gateway)
        with pytest.raises(SourceOrganizationMissing):
            pytest_async(provider.resolve_deal_scoped_candidate, uuid4(), deal)

    def test_org_mismatch_raises(self) -> None:
        deal, other_org = uuid4(), uuid4()
        gateway = FakeDealGateway()
        gateway.add(deal, organization_id=other_org)
        provider = make_provider(deal_gateway=gateway)
        with pytest.raises(SourceOrganizationMismatch):
            pytest_async(provider.resolve_deal_scoped_candidate, uuid4(), deal)

    def test_capability_unavailable_falls_through_not_raises(self) -> None:
        org, deal, creator = uuid4(), uuid4(), uuid4()
        gateway = FakeDealGateway()
        gateway.add(deal, organization_id=org, created_by=creator)
        provider = make_provider(
            reader=FakeMembershipReader(capability_available=False),
            deal_gateway=gateway,
        )
        selection = pytest_async(provider.resolve_deal_scoped_candidate, org, deal)
        assert selection.user_id is None
        assert selection.capability_unavailable is True
        assert selection.reason == "deal_scoped_capability_unavailable"


class TestSelectCandidateChain:
    def test_explicit_wins(self) -> None:
        org, user = uuid4(), uuid4()
        reader = FakeMembershipReader()
        reader.add(org, user, role_key="manager")
        provider = make_provider(reader=reader)
        selection = pytest_async(
            provider.select_candidate,
            _context(organization_id=org, explicit_assignee_id=user, required_role="manager"),
        )
        assert selection.user_id == user
        assert selection.source == AssignmentSource.EXPLICIT

    def test_explicit_rejected_falls_to_deal(self) -> None:
        org, deal, creator, explicit = uuid4(), uuid4(), uuid4(), uuid4()
        reader = FakeMembershipReader()
        reader.add(org, creator, role_key="manager")
        gateway = FakeDealGateway()
        gateway.add(deal, organization_id=org, created_by=creator)
        provider = make_provider(reader=reader, deal_gateway=gateway)
        selection = pytest_async(
            provider.select_candidate,
            _context(organization_id=org, deal_id=deal, explicit_assignee_id=explicit),
        )
        assert selection.user_id == creator
        assert selection.source == AssignmentSource.DEAL_SCOPED

    def test_deal_rejected_falls_to_role_pool(self) -> None:
        org, deal, pooled = uuid4(), uuid4(), uuid4()
        gateway = FakeDealGateway()
        gateway.add(deal, organization_id=org, created_by=uuid4())  # creator not a member
        pool = FakeRolePool()
        pool.set_candidates("agent", [MemberRef(user_id=pooled, role_key="agent")])
        provider = make_provider(deal_gateway=gateway, role_pool=pool)
        selection = pytest_async(
            provider.select_candidate,
            _context(organization_id=org, deal_id=deal, required_role="agent"),
        )
        assert selection.user_id == pooled
        assert selection.source == AssignmentSource.ROLE_POOL
        assert selection.matched_role == "agent"

    def test_pool_deterministic_first(self) -> None:
        org = uuid4()
        a, b = uuid4(), uuid4()
        pool = FakeRolePool()
        # Pool order is the contract (joined_at ASC, id ASC) — provider picks first.
        pool.set_candidates("agent", [MemberRef(user_id=a, role_key="agent"), MemberRef(user_id=b, role_key="agent")])
        provider = make_provider(role_pool=pool)
        selection = pytest_async(
            provider.select_candidate,
            _context(organization_id=org, required_role="agent"),
        )
        assert selection.user_id == a
        assert selection.source == AssignmentSource.ROLE_POOL

    def test_empty_pool_falls_to_system(self) -> None:
        org = uuid4()
        provider = make_provider(role_pool=FakeRolePool())
        selection = pytest_async(
            provider.select_candidate,
            _context(organization_id=org, required_role="agent", deal_id=None),
        )
        assert selection.user_id == SYSTEM_UUID
        assert selection.source == AssignmentSource.SYSTEM
        assert selection.reason == "system_fallback:role_pool_empty"

    def test_no_role_falls_to_system_missing_role_reason(self) -> None:
        org = uuid4()
        provider = make_provider()
        selection = pytest_async(
            provider.select_candidate,
            _context(organization_id=org),
        )
        assert selection.user_id == SYSTEM_UUID
        assert selection.source == AssignmentSource.SYSTEM
        assert "missing_role" in selection.reason

    def test_capability_unavailable_ends_in_system_fallback_flag(self) -> None:
        org = uuid4()
        provider = make_provider(
            reader=FakeMembershipReader(capability_available=False),
            role_pool=FakeRolePool(capability_available=False),
        )
        selection = pytest_async(
            provider.select_candidate,
            _context(organization_id=org, required_role="agent"),
        )
        assert selection.user_id == SYSTEM_UUID
        assert selection.source == AssignmentSource.SYSTEM
        assert selection.capability_unavailable is True
        assert "capability_unavailable" in selection.reason

    def test_system_user_id_explicit_raises(self) -> None:
        provider = make_provider()
        with pytest.raises(SystemUserNotAssignable):
            pytest_async(
                provider.select_candidate,
                _context(organization_id=uuid4(), explicit_assignee_id=SYSTEM_UUID),
            )

    def test_system_fallback_unavailable_raises_candidate_unavailable(self) -> None:
        org = uuid4()
        provider = make_provider(system_user_id=None)
        # NOTE: constructor defaults system_user_id to SYSTEM_USER_ID; pass None
        # explicitly is impossible via the default — use a sentinel below.
        provider._system_user_id = None  # noqa: SLF001 — test-only
        with pytest.raises(CandidateUnavailable):
            pytest_async(provider.select_candidate, _context(organization_id=org))

    def test_no_candidate_reason_stable(self) -> None:
        """Same inputs → byte-identical reason (deterministic)."""
        org = uuid4()
        provider = make_provider(role_pool=FakeRolePool())
        r1 = pytest_async(provider.select_candidate, _context(organization_id=org, required_role="agent", deal_id=None))
        r2 = pytest_async(provider.select_candidate, _context(organization_id=org, required_role="agent", deal_id=None))
        assert r1.reason == r2.reason == "system_fallback:role_pool_empty"

    def test_resolve_maps_to_decision(self) -> None:
        org, user = uuid4(), uuid4()
        reader = FakeMembershipReader()
        reader.add(org, user, role_key="manager")
        provider = make_provider(reader=reader)
        decision = pytest_async(
            provider.resolve,
            _context(organization_id=org, explicit_assignee_id=user, required_role="manager"),
        )
        assert decision.assignee_user_id == user
        assert decision.source == AssignmentSource.EXPLICIT


def pytest_async(coro_fn, *args, **kwargs):
    """Run one async method of the provider (tests are sync for speed)."""
    import asyncio

    return asyncio.run(coro_fn(*args, **kwargs))
