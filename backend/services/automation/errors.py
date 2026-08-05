"""Automation contract error types.

Stable, stdlib-only, framework-free (pattern: compliance/domain/errors.py).
Each error carries a stable machine-readable ``code`` used for API mapping
(P9/B4) and structured logging.

Error contract (S1, freeze I16–I31):
- G0-B-dependent operations (membership capability) raise
  ``MembershipCapabilityUnavailable`` — never infer membership.
- Org isolation (I17/O3): ``OrganizationMismatch`` / ``MissingOrganization``.
- Idempotency (I22/ID4/ID5): ``DuplicateCommand``.
- Lifecycle CAS (I23): ``InvalidLifecycleTransition`` / ``ConcurrencyConflict``.
- Assignment strategy (G0-B open): ``UnsupportedAssignmentStrategy``.
"""

from __future__ import annotations

from typing import Any

from uuid import UUID


class AutomationError(Exception):
    """Base class for all Automation contract errors."""

    code: str = "AUTOMATION_ERROR"

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        # Fixed per-class code wins; explicit override allowed; never the class name.
        self.code = code or self.__class__.code
        self.details = details or {}
        super().__init__(message)

    def to_dict(self) -> dict[str, Any]:
        """Stable serialization for logs/API mapping."""
        return {"error": self.code, "message": str(self), "details": self.details}


class MembershipCapabilityUnavailable(AutomationError):
    """Organization Membership capability (ADR-054, Gate G0-B) is not live.

    Raised by G0-B-dependent reader operations instead of inferring membership.
    Caller contract (plan §2): deal-scoped fallback + audit + metric
    ``automation_assignment_fallback`` — never fail hard on capability absence.
    """

    code = "MEMBERSHIP_CAPABILITY_UNAVAILABLE"

    def __init__(
        self,
        organization_id: UUID | None = None,
        *,
        details: dict[str, Any] | None = None,
    ) -> None:
        self.organization_id = organization_id
        message = "Organization Membership capability is not available (Gate G0-B open)"
        if organization_id is not None:
            message += f": organization_id={organization_id}"
        super().__init__(message, code=self.code, details=details)


class OrganizationMismatch(AutomationError):
    """Command org does not match the aggregate org snapshot (I17/O3, ADR-005)."""

    code = "ORGANIZATION_MISMATCH"

    def __init__(
        self,
        expected: UUID,
        actual: UUID,
        *,
        details: dict[str, Any] | None = None,
    ) -> None:
        self.expected = expected
        self.actual = actual
        super().__init__(
            f"Organization mismatch: expected {expected}, got {actual}",
            code=self.code,
            details=details,
        )


class MissingOrganization(AutomationError):
    """Org-less deal → automation objects NOT created: skip + audit (O2/I17b)."""

    code = "MISSING_ORGANIZATION"

    def __init__(
        self,
        deal_id: UUID | None = None,
        *,
        details: dict[str, Any] | None = None,
    ) -> None:
        self.deal_id = deal_id
        message = "Deal has no organization_id — automation object skipped (audit automation_skip_no_org)"
        if deal_id is not None:
            message += f": deal_id={deal_id}"
        super().__init__(message, code=self.code, details=details)


class AutomationNotFound(AutomationError):
    """Aggregate/row not found under the required org scope (I28, ADR-005).

    Raised by repositories when an org-scoped get-by-id or CAS update matches
    no row. Cross-org exposure is impossible by construction: the caller that
    lacks the org gets the same result as a caller whose id does not exist
    (404 semantics — existence is never revealed across orgs).
    """

    code = "NOT_FOUND"

    def __init__(
        self,
        aggregate: str,
        aggregate_id: UUID,
        *,
        details: dict[str, Any] | None = None,
    ) -> None:
        self.aggregate = aggregate
        self.aggregate_id = aggregate_id
        super().__init__(
            f"{aggregate} {aggregate_id} not found under org scope",
            code=self.code,
            details=details,
        )


class DuplicateCommand(AutomationError):
    """Idempotency violation — deterministic job_key already processed (ID4/ID5/I22)."""

    code = "DUPLICATE_COMMAND"

    def __init__(
        self,
        job_key: str,
        *,
        details: dict[str, Any] | None = None,
    ) -> None:
        self.job_key = job_key
        super().__init__(f"Duplicate command for job_key={job_key!r}", code=self.code, details=details)


class InvalidLifecycleTransition(AutomationError):
    """CAS transition rejected — status not in expected previous state (I23)."""

    code = "INVALID_LIFECYCLE_TRANSITION"

    def __init__(
        self,
        aggregate: str,
        current: str,
        target: str,
        *,
        details: dict[str, Any] | None = None,
    ) -> None:
        self.aggregate = aggregate
        self.current = current
        self.target = target
        super().__init__(
            f"Invalid lifecycle transition {aggregate}: {current} -> {target}",
            code=self.code,
            details=details,
        )


class ConcurrencyConflict(AutomationError):
    """Optimistic concurrency conflict — CAS rowcount 0 / version mismatch."""

    code = "CONCURRENCY_CONFLICT"

    def __init__(
        self,
        aggregate: str,
        aggregate_id: UUID,
        *,
        details: dict[str, Any] | None = None,
    ) -> None:
        self.aggregate = aggregate
        self.aggregate_id = aggregate_id
        super().__init__(
            f"Concurrency conflict on {aggregate} {aggregate_id}",
            code=self.code,
            details=details,
        )


class UnsupportedAssignmentStrategy(AutomationError):
    """assignment-strategy flag requests a capability that is not available.

    Explicit result for G0-B-dependent strategy (``membership``) while Gate G0-B
    is open — never infer membership. Strategy flag: ``AUTOMATION_ASSIGNMENT_STRATEGY``.
    """

    code = "UNSUPPORTED_ASSIGNMENT_STRATEGY"

    def __init__(
        self,
        strategy: str,
        *,
        details: dict[str, Any] | None = None,
    ) -> None:
        self.strategy = strategy
        super().__init__(
            f"Assignment strategy {strategy!r} is not supported (Gate G0-B open)",
            code=self.code,
            details=details,
        )
