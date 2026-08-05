"""Organization membership lifecycle enums (freeze §4/§5, ADR-054 §4/§5).

Values match the frozen DDL (VARCHAR + CHECK, ADR-054 §5.1). Stored as plain
strings — these enums are the application-level contract.

Status set (freeze §4/§7):
- active    — member can be a candidate (assignment, role-pool) and recipient
- suspended — temporarily excluded (NOT a candidate), membership preserved
- revoked   — withdrawn, irreversible (history preserved)
- archived  — final archival state (history, never a candidate)

invited and reactivate are DEFERRED v2 (freeze §4, proposal §7/§12) — NOT
declared here; adding them requires an ADR.
"""

from __future__ import annotations

from enum import StrEnum


class OrganizationMembershipStatus(StrEnum):
    """organization_members.status (freeze §4, ADR-054 §5.1)."""

    ACTIVE = "active"
    SUSPENDED = "suspended"
    REVOKED = "revoked"
    ARCHIVED = "archived"


#: Terminal statuses (freeze §4): revoked is terminal (irreversible);
#: archived is the final archival state. Neither can transition to active.
TERMINAL_STATUSES: frozenset[OrganizationMembershipStatus] = frozenset(
    {OrganizationMembershipStatus.REVOKED, OrganizationMembershipStatus.ARCHIVED}
)

#: Statuses that may appear in candidate/role-pool queries (I24) — active only.
CANDIDATE_STATUSES: frozenset[OrganizationMembershipStatus] = frozenset(
    {OrganizationMembershipStatus.ACTIVE}
)


class MembershipSource(StrEnum):
    """organization_members.source provenance (ADR-054 §5.1)."""

    API = "api"
    IMPORT = "import"
    SYSTEM = "system"
