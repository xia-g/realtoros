"""Unit tests — Automation port contracts (S1.0).

Contract tests with in-memory providers: every Protocol is satisfiable by a
pure-Python fake (structural typing), DTOs validate, and the G0-B contract
(membership capability unavailable → explicit error, never inferred) holds.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import runtime_checkable, Protocol
from uuid import uuid4

import pytest

from backend.services.automation.domain.enums import AssignmentSource
from backend.services.automation.errors import MembershipCapabilityUnavailable
from backend.services.automation.ports import (
    AuditEntry,
    AssignmentCandidateProvider,
    AssignmentDecision,
    Clock,
    MemberRef,
    Membership,
    NotificationGateway,
    NotificationRequest,
    OrganizationMembershipReader,
    RolePoolResolver,
    SLADeadlineReader,
    TaskAssignmentContext,
    UTCClock,
    ValidationResult,
    WorkflowGateway,
)


class TestClockContract:
    def test_clock_protocol_satisfied_by_utcclock(self) -> None:
        assert isinstance(UTCClock(), Clock)

    def test_utcclock_returns_timezone_aware_utc(self) -> None:
        now = UTCClock().now()
        assert now.tzinfo is not None
        assert now.utcoffset() == datetime.now(timezone.utc).utcoffset()


class _InMemoryMembershipReader:
    """In-memory OrganizationMembershipReader — G0-B open → capability error."""

    def __init__(self, *, capability_available: bool = False) -> None:
        self._available = capability_available
        self._members: dict[tuple[str, str], Membership] = {}

    def _require_capability(self) -> None:
        if not self._available:
            raise MembershipCapabilityUnavailable()

    async def is_active_member(self, organization_id, user_id) -> bool:
        self._require_capability()
        m = self._members.get((str(organization_id), str(user_id)))
        return m is not None and m.status == "active"

    async def get_membership(self, organization_id, user_id) -> Membership | None:
        self._require_capability()
        return self._members.get((str(organization_id), str(user_id)))

    async def list_active_members(self, organization_id, *, limit=100, offset=0) -> list[MemberRef]:
        self._require_capability()
        return [MemberRef(user_id=uuid4(), role_key="agent")]

    async def list_members_by_role(self, organization_id, role_key, *, statuses=("active",)) -> list[MemberRef]:
        self._require_capability()
        return []

    async def validate_member(self, organization_id, user_id, role_keys=None) -> ValidationResult:
        self._require_capability()
        return ValidationResult(is_member=True, is_active=True, role_ok=True)


class TestOrganizationMembershipReaderContract:
    def test_in_memory_provider_satisfies_protocol(self) -> None:
        reader = _InMemoryMembershipReader()
        assert isinstance(reader, OrganizationMembershipReader)

    def test_g0b_open_raises_capability_error_not_inference(self) -> None:
        reader = _InMemoryMembershipReader(capability_available=False)
        org_id, user_id = uuid4(), uuid4()
        with pytest.raises(MembershipCapabilityUnavailable):
            import asyncio

            asyncio.run(reader.is_active_member(org_id, user_id))
        with pytest.raises(MembershipCapabilityUnavailable):
            import asyncio

            asyncio.run(reader.validate_member(org_id, user_id))

    def test_capability_available_returns_data(self) -> None:
        reader = _InMemoryMembershipReader(capability_available=True)
        import asyncio

        org_id, user_id = uuid4(), uuid4()
        assert asyncio.run(reader.is_active_member(org_id, user_id)) is False  # no row yet


class _DealScopedProvider:
    """v1 default provider (variant C): deals.created_by anchor."""

    def __init__(self, assignee: object | None = None) -> None:
        self._assignee = assignee

    async def resolve(self, context: TaskAssignmentContext) -> AssignmentDecision:
        if self._assignee is None:
            return AssignmentDecision(
                assignee_user_id=None,
                source=AssignmentSource.ROLE_POOL,
                reason="no candidates",
            )
        return AssignmentDecision(
            assignee_user_id=self._assignee,
            source=AssignmentSource.DEAL_SCOPED,
        )


class TestAssignmentProviderContract:
    def test_provider_satisfies_protocol(self) -> None:
        assert isinstance(_DealScopedProvider(), AssignmentCandidateProvider)

    def test_decision_sources_are_typed(self) -> None:
        ctx = TaskAssignmentContext(
            task_type="REVIEW",
            deal_id=uuid4(),
            organization_id=uuid4(),
            stage_key="verification",
        )
        import asyncio

        assignee = uuid4()
        decision = asyncio.run(_DealScopedProvider(assignee).resolve(ctx))
        assert decision.source is AssignmentSource.DEAL_SCOPED
        assert decision.assignee_user_id == assignee


class _RolePool:
    async def resolve_candidates(self, organization_id, role_key, *, exclude_user_ids=None) -> list[MemberRef]:
        return [MemberRef(user_id=uuid4(), role_key=role_key)]

    async def validate_role_eligibility(self, organization_id, user_id, role_key) -> bool:
        return True


class TestRolePoolContract:
    def test_resolver_satisfies_protocol(self) -> None:
        assert isinstance(_RolePool(), RolePoolResolver)

    def test_candidates_are_org_scoped_by_signature(self) -> None:
        import asyncio

        org_id, role = uuid4(), "agent"
        candidates = asyncio.run(_RolePool().resolve_candidates(org_id, role))
        assert all(isinstance(c, MemberRef) for c in candidates)


class _WorkflowGateway:
    async def is_stage_complete(self, deal_id, stage_key) -> bool:
        return False

    async def required_roles(self, stage_key) -> tuple[str, ...]:
        return ("manager",)


class TestWorkflowGatewayContract:
    def test_gateway_satisfies_protocol(self) -> None:
        assert isinstance(_WorkflowGateway(), WorkflowGateway)

    def test_read_only_queries_only(self) -> None:
        # Contract surface is exactly the two freeze-allowed queries (W2/W4).
        import asyncio

        gw = _WorkflowGateway()
        assert asyncio.run(gw.is_stage_complete(uuid4(), "verification")) is False
        assert asyncio.run(gw.required_roles("verification")) == ("manager",)


class _NotificationGateway:
    async def create_request(self, request: NotificationRequest):
        return uuid4()


class TestNotificationGatewayContract:
    def test_command_only_satisfies_protocol(self) -> None:
        assert isinstance(_NotificationGateway(), NotificationGateway)

    def test_create_request_returns_id(self) -> None:
        import asyncio

        req = NotificationRequest(
            user_id=uuid4(),
            notification_type="reminder",
            title="Due soon",
            organization_id=uuid4(),
        )
        result = asyncio.run(_NotificationGateway().create_request(req))
        assert result is not None


class _SlaReader:
    async def get_due_date(self, deal_id):
        from datetime import date

        return date(2026, 8, 10)


class TestSlaDeadlineReaderContract:
    def test_reader_satisfies_protocol(self) -> None:
        assert isinstance(_SlaReader(), SLADeadlineReader)

    def test_reads_date(self) -> None:
        import asyncio

        d = asyncio.run(_SlaReader().get_due_date(uuid4()))
        assert d is not None
        assert d.isoformat() == "2026-08-10"


class TestAuditEntry:
    def test_rejects_naive_occurred_at(self) -> None:
        from backend.services.automation.domain.primitives import UtcValidationError

        with pytest.raises(UtcValidationError):
            AuditEntry(event_name="automation_skip_no_org", occurred_at=datetime(2026, 8, 5))

    def test_defaults_to_utc_now(self) -> None:
        entry = AuditEntry(event_name="x")
        assert entry.occurred_at.tzinfo is not None
        assert entry.occurred_at.utcoffset() == datetime.now(timezone.utc).utcoffset()


class TestMemberDto:
    def test_membership_and_validation_result(self) -> None:
        org_id, user_id = uuid4(), uuid4()
        m = Membership(organization_id=org_id, user_id=user_id, role_key="agent")
        assert m.status == "active"
        assert m.version == 1
        vr = ValidationResult(is_member=True, is_active=True, role_ok=True)
        assert vr.is_member and vr.is_active and vr.role_ok
        assert vr.reasons == ()


@runtime_checkable
class _ProtocolMarker(Protocol):
    def marker(self) -> None:
        ...


class TestProtocolRuntimeCheckablePattern:
    def test_protocols_are_structurally_checkable(self) -> None:
        # Documenting the in-memory provider test pattern: any class with the
        # right methods satisfies the Protocol (structural typing).
        class Fake:
            def marker(self) -> None:
                pass

        assert isinstance(Fake(), _ProtocolMarker)
