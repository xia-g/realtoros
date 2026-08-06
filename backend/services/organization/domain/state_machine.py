"""Organization membership lifecycle state machine (freeze §4/§7, I21).

v1 statuses: active / suspended / revoked / archived. invited and reactivate
are DEFERRED v2 (freeze §4: "в v1 suspend → только revoke/archive") — the
machine deliberately has NO suspended→active edge, and a reactivate call is an
InvalidLifecycleTransitionError.

Graph (freeze §7):
    create ──▶ active ──suspend──▶ suspended ──revoke──▶ revoked ──archive──▶ archived
                  │                    │
                  └────revoke──────────┘
    change_role: active → active (status unchanged, role_code replaced)

Rules:
- Every mutation returns a NEW frozen OrganizationMembership (I19/I20 immutability).
- version increments on every mutation (I22); with_expected_version() guards CAS.
- Only the corresponding transition sets its timestamp (freeze §4): suspend →
  suspended_at, revoke → revoked_at, archive → archived_at, joined_at on create.
- create → active immediately (invited deferred); system actor rejected (I28).
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Callable
from uuid import UUID

from backend.services.organization.domain.enums import (
    MembershipSource,
    OrganizationMembershipStatus,
)
from backend.services.organization.domain.errors import (
    ConcurrencyConflictError,
    InvalidLifecycleTransitionError,
    UnsupportedSystemActorMembershipError,
)
from backend.services.organization.domain.models import (
    SYSTEM_USER_ID,
    OrganizationMembership,
)
from backend.services.organization.domain.role_registry import OrganizationRoleRegistry


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


#: Allowed status transitions for membership mutations (freeze §7).
#: key: (current_status, mutation) -> target_status
ALLOWED_TRANSITIONS: dict[tuple[OrganizationMembershipStatus, str], OrganizationMembershipStatus] = {
    (OrganizationMembershipStatus.ACTIVE, "suspend"): OrganizationMembershipStatus.SUSPENDED,
    (OrganizationMembershipStatus.ACTIVE, "revoke"): OrganizationMembershipStatus.REVOKED,
    (OrganizationMembershipStatus.SUSPENDED, "revoke"): OrganizationMembershipStatus.REVOKED,
    (OrganizationMembershipStatus.REVOKED, "archive"): OrganizationMembershipStatus.ARCHIVED,
    # change_role keeps status: active -> active (handled separately below).
}


class OrganizationMembershipStateMachine:
    """Pure transition logic for OrganizationMembership (I18/I21/I22)."""

    def __init__(self, registry: OrganizationRoleRegistry | None = None) -> None:
        self._registry = registry or OrganizationRoleRegistry()

    # ------------------------------------------------------------------ #
    # create (freeze §7: create → active; invited deferred)              #
    # ------------------------------------------------------------------ #

    def create(
        self,
        *,
        organization_id: UUID,
        user_id: UUID,
        role_code: str,
        actor: UUID | None = None,
        source: MembershipSource = MembershipSource.API,
        now: datetime | None = None,
    ) -> OrganizationMembership:
        """Create a membership — immediately ACTIVE (invited deferred, I21).

        Raises:
            UnsupportedSystemActorMembershipError: user_id == SYSTEM_USER_ID (I28).
            RoleNotFoundError: role_code not in the registry (I25).
        """
        if str(user_id) == SYSTEM_USER_ID:
            raise UnsupportedSystemActorMembershipError(
                "SYSTEM_USER_ID never receives a membership row (I28)",
                details={"user_id": str(user_id)},
            )
        ts = now or _now_utc()
        self._registry.validate(role_code)
        return OrganizationMembership(
            organization_id=organization_id,
            user_id=user_id,
            role_code=role_code,
            status=OrganizationMembershipStatus.ACTIVE,
            version=1,
            joined_at=ts,
            source=source,
            created_by=actor,
            updated_by=actor,
            created_at=ts,
            updated_at=ts,
        )

    # ------------------------------------------------------------------ #
    # Mutations — every one returns a NEW instance with version+1 (I22)  #
    # ------------------------------------------------------------------ #

    def suspend(
        self,
        membership: OrganizationMembership,
        *,
        actor: UUID | None = None,
        now: datetime | None = None,
    ) -> OrganizationMembership:
        """active → suspended (freeze §7). suspended_at set."""
        return self._transition(
            membership, "suspend", actor=actor, now=now,
            timestamp_attr="suspended_at",
        )

    def revoke(
        self,
        membership: OrganizationMembership,
        *,
        actor: UUID | None = None,
        now: datetime | None = None,
    ) -> OrganizationMembership:
        """{active, suspended} → revoked (freeze §7). revoked_at set. Terminal."""
        return self._transition(
            membership, "revoke", actor=actor, now=now,
            timestamp_attr="revoked_at",
        )

    def archive(
        self,
        membership: OrganizationMembership,
        *,
        actor: UUID | None = None,
        now: datetime | None = None,
    ) -> OrganizationMembership:
        """revoked → archived (freeze §7). archived_at set. Final state."""
        return self._transition(
            membership, "archive", actor=actor, now=now,
            timestamp_attr="archived_at",
        )

    def change_role(
        self,
        membership: OrganizationMembership,
        *,
        new_role_code: str,
        actor: UUID | None = None,
        now: datetime | None = None,
    ) -> OrganizationMembership:
        """active → active with role_code replaced (freeze §7).

        Raises:
            InactiveMembershipError: membership is not active (I24).
            RoleNotFoundError: new role code unknown (I25).
        """
        if membership.status != OrganizationMembershipStatus.ACTIVE:
            raise InvalidLifecycleTransitionError(
                f"change_role requires ACTIVE status, got {membership.status.value} (I24)",
                details={
                    "organization_id": str(membership.organization_id),
                    "user_id": str(membership.user_id),
                    "status": membership.status.value,
                },
            )
        ts = now or _now_utc()
        self._registry.validate(new_role_code)
        return _bumped(
            membership,
            role_code=new_role_code,
            updated_by=actor,
            updated_at=ts,
        )

    # ------------------------------------------------------------------ #
    # Internals                                                          #
    # ------------------------------------------------------------------ #

    def can_transition(self, status: OrganizationMembershipStatus, mutation: str) -> bool:
        """True if the mutation is allowed from the given status (freeze §7)."""
        if mutation == "change_role":
            return status == OrganizationMembershipStatus.ACTIVE
        return (status, mutation) in ALLOWED_TRANSITIONS

    def _transition(
        self,
        membership: OrganizationMembership,
        mutation: str,
        *,
        actor: UUID | None,
        now: datetime | None,
        timestamp_attr: str,
    ) -> OrganizationMembership:
        target = ALLOWED_TRANSITIONS.get((membership.status, mutation))
        if target is None:
            raise InvalidLifecycleTransitionError(
                f"invalid transition {membership.status.value} --{mutation}--> ? (freeze §7, I21)",
                details={
                    "organization_id": str(membership.organization_id),
                    "user_id": str(membership.user_id),
                    "status": membership.status.value,
                    "mutation": mutation,
                },
            )
        ts = now or _now_utc()
        kwargs: dict[str, object] = {
            "status": target,
            "updated_by": actor,
            "updated_at": ts,
        }
        if timestamp_attr == "suspended_at":
            kwargs["suspended_at"] = ts
        elif timestamp_attr == "revoked_at":
            kwargs["revoked_at"] = ts
        elif timestamp_attr == "archived_at":
            kwargs["archived_at"] = ts
        return _bumped(membership, **kwargs)


def _bumped(membership: OrganizationMembership, **kwargs: object) -> OrganizationMembership:
    """Return a new instance with version+1 (I22) and updated_at; never mutates."""
    return OrganizationMembership(
        organization_id=membership.organization_id,
        user_id=membership.user_id,
        role_code=kwargs.get("role_code", membership.role_code),
        status=kwargs.get("status", membership.status),
        version=membership.version + 1,
        joined_at=membership.joined_at,
        suspended_at=kwargs.get("suspended_at", membership.suspended_at),
        revoked_at=kwargs.get("revoked_at", membership.revoked_at),
        archived_at=kwargs.get("archived_at", membership.archived_at),
        source=membership.source,
        created_by=membership.created_by,
        updated_by=kwargs.get("updated_by", membership.updated_by),
        created_at=membership.created_at,
        updated_at=kwargs.get("updated_at", membership.updated_at),
    )


def assert_version(membership: OrganizationMembership, expected_version: int) -> None:
    """Optimistic concurrency guard (I22): raise ConcurrencyConflictError on mismatch."""
    if membership.version != expected_version:
        raise ConcurrencyConflictError(
            f"membership version mismatch: expected {expected_version}, got {membership.version} (I22)",
            details={
                "organization_id": str(membership.organization_id),
                "user_id": str(membership.user_id),
                "expected_version": expected_version,
                "actual_version": membership.version,
            },
        )
