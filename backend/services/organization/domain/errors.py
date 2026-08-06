"""Organization membership contract errors — stable, stdlib-only.

Stable machine-readable ``code`` per error, used for API mapping (B4) and
structured logging. Pattern: automation/errors.py, compliance/domain/errors.py.

Codes (freeze §8 API constraints + proposal §9):
- MEMBERSHIP_NOT_FOUND        — no membership for (org, user); 404 semantics
- DUPLICATE_MEMBERSHIP        — UNIQUE(org, user) violation on create (I17); 409
- INVALID_LIFECYCLE_TRANSITION — transition not allowed by the v1 state machine (I21); 409
- ORGANIZATION_MISMATCH       — membership addressed with a foreign org (I23); 404
- INACTIVE_MEMBERSHIP         — operation requires active status (I24); 409
- DUPLICATE_ROLE              — role already assigned (v2 multi-role reserved; v1 single role); 409
- ROLE_NOT_FOUND              — role_code unknown to OrganizationRoleRegistry (I25); 422
- CONCURRENCY_CONFLICT        — version mismatch on optimistic mutation (I22); 409
- UNSUPPORTED_SYSTEM_ACTOR_MEMBERSHIP — create for SYSTEM_USER_ID (I28); 409
- MISSING_ORGANIZATION        — membership write without org scope (I23, OM.P2); 422
"""

from __future__ import annotations

from typing import Any


class OrganizationMembershipError(Exception):
    """Base class for all Organization Membership contract errors."""

    code: str = "MEMBERSHIP_ERROR"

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


class MembershipNotFoundError(OrganizationMembershipError):
    code = "MEMBERSHIP_NOT_FOUND"


class DuplicateMembershipError(OrganizationMembershipError):
    code = "DUPLICATE_MEMBERSHIP"


class InvalidLifecycleTransitionError(OrganizationMembershipError):
    code = "INVALID_LIFECYCLE_TRANSITION"


class OrganizationMismatchError(OrganizationMembershipError):
    code = "ORGANIZATION_MISMATCH"


class InactiveMembershipError(OrganizationMembershipError):
    code = "INACTIVE_MEMBERSHIP"


class DuplicateRoleError(OrganizationMembershipError):
    code = "DUPLICATE_ROLE"


class RoleNotFoundError(OrganizationMembershipError):
    code = "ROLE_NOT_FOUND"


class ConcurrencyConflictError(OrganizationMembershipError):
    code = "CONCURRENCY_CONFLICT"


class UnsupportedSystemActorMembershipError(OrganizationMembershipError):
    code = "UNSUPPORTED_SYSTEM_ACTOR_MEMBERSHIP"


class MissingOrganizationError(OrganizationMembershipError):
    """Membership write without an organization scope (I23) — rejected (OM.P2)."""

    code = "MISSING_ORGANIZATION"
