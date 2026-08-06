"""Role pool resolver — frozen ``RolePoolResolver`` port implementation (OM.P3, ADR-054 §9.2).

Implements the B5 S1 frozen ``RolePoolResolver`` protocol
(``backend/services/automation/ports.py`` → canonical
``backend/services/organization/ports.py``) by DELEGATING to
``MembershipQueryService`` — the single read path (I27). The resolver is
**stateless**, holds **no session/repository**, and never touches
automation persistence (``automation_tasks`` etc.) — it is a thin adapter
under the approved dependency path (Organization Domain read ports consumed
by Automation; Organization Domain never imports Automation persistence).

Contract (freeze §9.2 / proposal §9.2, OM.P3):

- ``resolve_candidates(organization_id, role_key)`` — ACTIVE members of the
  org with an ACTIVE matching role, deterministic order (joined_at ASC, id
  ASC — inherited from the repository), org-scoped by construction.
- ``validate_role_eligibility(organization_id, user_id, role_key)`` — True
  iff the user is an active member of the org with the role.

Exclusions (I24, I28): suspended/revoked/archived memberships, and
SYSTEM_USER_ID (never a member by construction — I28 — filtered
defensively; no fake membership). v1 has a single role per membership
(no ``organization_member_roles`` table, no role_expires_at column) — the
"expired role assignment" case is structurally impossible in v1 and stays
empty (documented; multi-role/role-expiry are deferred v2, freeze §14).

Stable results (no fallback): unknown role code → ``[]`` (no inference from
global ``roles``, I25); org without members → ``[]``; non-existent org →
``[]`` (no existence leak, I23); cross-org user → ``False``. The resolver
NEVER falls back to ``deals.created_by`` and performs NO workload/assignment
logic (least-loaded, round-robin, task inspection, notification recipient,
manual fallback are B5-owned and NOT implemented here — freeze §14).

NOT implemented here (B5 territory): least-loaded, round-robin, workload
calculation, assignment creation, task inspection, notification recipient
resolution, manual fallback.
"""

from __future__ import annotations

from uuid import UUID

from backend.services.organization.domain.models import SYSTEM_USER_ID
from backend.services.organization.ports import MemberRef, RolePoolResolver
from backend.services.organization.service import MembershipQueryService

#: SYSTEM_USER_ID as a UUID for membership-id comparisons (I28 defensive filter).
_SYSTEM_USER_UUID = UUID(SYSTEM_USER_ID)


class RolePoolResolverService:
    """Org-scoped role pool on top of ``MembershipQueryService`` (OM.P3).

    Stateless adapter: constructed with the query service (the reader); every
    call delegates to it, so reads see the caller's transaction
    (read-your-writes inside the assignment tx) and the current committed
    state otherwise. No cache (freeze §9: no cache in v1).
    """

    def __init__(self, reader: MembershipQueryService) -> None:
        self._reader = reader

    # ------------------------------------------------------------------ #
    # frozen RolePoolResolver contract                                    #
    # ------------------------------------------------------------------ #

    async def resolve_candidates(
        self,
        organization_id: UUID,
        role_key: str,
        *,
        exclude_user_ids: set[UUID] | None = None,
    ) -> list[MemberRef]:
        """Active members of org with the role, deterministic order.

        Empty list is the CONTRACTUAL result for: no eligible members,
        unknown role code, non-existent org, or all candidates excluded
        (caller falls back to system + audit + metric
        ``automation_role_pool_empty`` — freeze §5/§9.2). Never raises for
        missing org/role; never infers from global roles (I25); never leaks
        foreign-org identifiers (I23).
        """
        refs = await self._reader.list_members_by_role(organization_id, role_key)
        if exclude_user_ids:
            refs = [r for r in refs if r.user_id not in exclude_user_ids]
        # I28: system user is never a candidate — defensive, membership rows
        # for SYSTEM_USER_ID cannot exist (create raises), but the pool
        # contract pins the exclusion regardless.
        refs = [r for r in refs if r.user_id != _SYSTEM_USER_UUID]
        return refs

    async def validate_role_eligibility(
        self,
        organization_id: UUID,
        user_id: UUID,
        role_key: str,
    ) -> bool:
        """True iff user is an active org member with the role (explicit assignee)."""
        if user_id == _SYSTEM_USER_UUID:
            return False  # I28: no fake membership for the system user
        result = await self._reader.validate_member(
            organization_id, user_id, role_keys={role_key}
        )
        return result.is_member and result.is_active and result.role_ok
