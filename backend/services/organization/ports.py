"""Organization membership integration ports (ADR-054 §9.1/§9.2, freeze §9).

Canonical Organization Domain-owned Protocol definitions. Automation consumes
membership ONLY through these ports (I27) — backend/services/automation/ports.py
re-exports them (single source of truth; signatures are the frozen B5 S1
contract, role_key naming per automation I16–I31 / freeze §16 — changing them
requires an ADR).

Org-isolation by construction (I23): every method REQUIRES organization_id;
there is no global lookup, no membership-id lookup without org scope.

G0-B contract (freeze §9): when the membership capability is not live, port
implementations MUST raise ``MembershipCapabilityUnavailable`` (automation
errors) instead of inferring membership — callers fall back to deal-scoped
resolution + audit + metric ``automation_assignment_fallback``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable
from uuid import UUID


@dataclass(frozen=True, slots=True)
class MemberRef:
    """Reference to an organization member (ADR-054 §9.1)."""

    user_id: UUID
    role_key: str
    status: str = "active"


@dataclass(frozen=True, slots=True)
class Membership:
    """Full membership record (ADR-054 §9.1)."""

    organization_id: UUID
    user_id: UUID
    role_key: str
    status: str = "active"
    version: int = 1


@dataclass(frozen=True, slots=True)
class ValidationResult:
    """Result of ``validate_member`` (ADR-054 §9.1)."""

    is_member: bool
    is_active: bool
    role_ok: bool
    reasons: tuple[str, ...] = ()


@runtime_checkable
class OrganizationMembershipReader(Protocol):
    """Read-only membership port (ADR-054 §9.1).

    Org-scoped by construction — results are ALWAYS filtered by the org_id
    argument; cross-org queries are impossible by design. No cache in v1.
    Called inside the assignment transaction (same session, read-your-writes).

    G0-B: when the membership capability is not live, every method raises
    ``MembershipCapabilityUnavailable`` — the caller (AssignmentService) falls
    back to deal-scoped resolution + audit + metric ``automation_assignment_fallback``.
    """

    async def is_active_member(self, organization_id: UUID, user_id: UUID) -> bool:
        """True if user is an active member of org."""
        ...

    async def get_membership(
        self, organization_id: UUID, user_id: UUID
    ) -> Membership | None:
        """Full membership for (org, user), or None."""
        ...

    async def list_active_members(
        self,
        organization_id: UUID,
        *,
        limit: int = 100,
        offset: int = 0,
    ) -> list[MemberRef]:
        """Active members of org (B4 pagination, sorted by joined_at, id)."""
        ...

    async def list_members_by_role(
        self,
        organization_id: UUID,
        role_key: str,
        *,
        statuses: tuple[str, ...] = ("active",),
    ) -> list[MemberRef]:
        """Members of org with the given role key."""
        ...

    async def validate_member(
        self,
        organization_id: UUID,
        user_id: UUID,
        role_keys: set[str] | None = None,
    ) -> ValidationResult:
        """Membership + activity + role validation for (org, user)."""
        ...


@runtime_checkable
class RolePoolResolver(Protocol):
    """Org-scoped role pool (ADR-054 §9.2, plan §2).

    Implemented on top of OrganizationMembershipReader (OM.P3). Empty candidate
    list → caller falls back to system user + audit + metric
    ``automation_role_pool_empty`` (freeze §5, proposal §9.2).
    """

    async def resolve_candidates(
        self,
        organization_id: UUID,
        role_key: str,
        *,
        exclude_user_ids: set[UUID] | None = None,
    ) -> list[MemberRef]:
        """Active members of org with role; empty list → caller falls back to system."""
        ...

    async def validate_role_eligibility(
        self,
        organization_id: UUID,
        user_id: UUID,
        role_key: str,
    ) -> bool:
        """True if user is an active org member with the role (explicit assignee check)."""
        ...
