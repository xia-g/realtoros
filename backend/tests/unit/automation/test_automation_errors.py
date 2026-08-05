"""Unit tests — Automation error contract (S1.0).

Errors map stably: every error type exposes a fixed machine-readable ``code``
and a stable ``to_dict()`` shape (AppError-compatible, B4 API mapping later).
"""

from __future__ import annotations

from uuid import uuid4

from backend.services.automation.errors import (
    AutomationError,
    AutomationNotFound,
    ConcurrencyConflict,
    DuplicateCommand,
    InvalidLifecycleTransition,
    MembershipCapabilityUnavailable,
    MissingOrganization,
    OrganizationMismatch,
    UnsupportedAssignmentStrategy,
)

EXPECTED_CODES = {
    MembershipCapabilityUnavailable: "MEMBERSHIP_CAPABILITY_UNAVAILABLE",
    OrganizationMismatch: "ORGANIZATION_MISMATCH",
    MissingOrganization: "MISSING_ORGANIZATION",
    DuplicateCommand: "DUPLICATE_COMMAND",
    InvalidLifecycleTransition: "INVALID_LIFECYCLE_TRANSITION",
    ConcurrencyConflict: "CONCURRENCY_CONFLICT",
    UnsupportedAssignmentStrategy: "UNSUPPORTED_ASSIGNMENT_STRATEGY",
    AutomationNotFound: "NOT_FOUND",
}


class TestErrorCodesStable:
    def test_all_errors_expose_fixed_codes(self) -> None:
        # Instantiate each error with its required args; the fixed per-class
        # code must survive instantiation (never fall back to the class name).
        instances = {
            MembershipCapabilityUnavailable: MembershipCapabilityUnavailable(),
            OrganizationMismatch: OrganizationMismatch(expected=uuid4(), actual=uuid4()),
            MissingOrganization: MissingOrganization(),
            DuplicateCommand: DuplicateCommand("task:abc"),
            InvalidLifecycleTransition: InvalidLifecycleTransition("automation_tasks", "PENDING", "COMPLETED"),
            ConcurrencyConflict: ConcurrencyConflict("automation_tasks", uuid4()),
            UnsupportedAssignmentStrategy: UnsupportedAssignmentStrategy("membership"),
            AutomationNotFound: AutomationNotFound("automation_task", uuid4()),
        }
        for exc_cls, code in EXPECTED_CODES.items():
            assert exc_cls.code == code
            assert instances[exc_cls].code == code

    def test_all_errors_subclass_automation_error(self) -> None:
        for exc_cls in EXPECTED_CODES:
            assert issubclass(exc_cls, AutomationError)

    def test_codes_are_unique(self) -> None:
        codes = list(EXPECTED_CODES.values())
        assert len(codes) == len(set(codes))


class TestErrorSerialization:
    def test_to_dict_shape(self) -> None:
        err = OrganizationMismatch(expected=uuid4(), actual=uuid4())
        d = err.to_dict()
        assert set(d) == {"error", "message", "details"}
        assert d["error"] == "ORGANIZATION_MISMATCH"
        assert isinstance(d["message"], str)
        assert d["details"] == {}

    def test_details_passthrough(self) -> None:
        err = DuplicateCommand("task:abc", details={"attempt": 2})
        assert err.to_dict()["details"] == {"attempt": 2}

    def test_membership_capability_carries_org(self) -> None:
        org_id = uuid4()
        err = MembershipCapabilityUnavailable(org_id)
        assert err.organization_id == org_id
        assert str(org_id) in str(err)

    def test_organization_mismatch_carries_both(self) -> None:
        expected, actual = uuid4(), uuid4()
        err = OrganizationMismatch(expected=expected, actual=actual)
        assert err.expected == expected
        assert err.actual == actual

    def test_missing_organization_mentions_skip_policy(self) -> None:
        err = MissingOrganization(uuid4())
        assert "automation_skip_no_org" in str(err)

    def test_invalid_transition_carries_states(self) -> None:
        err = InvalidLifecycleTransition("automation_tasks", "PENDING", "COMPLETED")
        assert err.current == "PENDING"
        assert err.target == "COMPLETED"
        assert "PENDING -> COMPLETED" in str(err)

    def test_concurrency_conflict_carries_aggregate(self) -> None:
        agg_id = uuid4()
        err = ConcurrencyConflict("automation_tasks", agg_id)
        assert err.aggregate == "automation_tasks"
        assert err.aggregate_id == agg_id

    def test_unsupported_strategy_carries_strategy(self) -> None:
        err = UnsupportedAssignmentStrategy("membership")
        assert err.strategy == "membership"
        assert "G0-B" in str(err)
