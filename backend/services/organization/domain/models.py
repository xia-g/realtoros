"""Organization membership domain model — frozen aggregate + value objects.

Stdlib-only. The aggregate mirrors ADR-054 §5.1 DDL exactly (one row per
membership). Organization_id and user_id are IMMUTABLE (I19) — the frozen
dataclass has no update path for them, and the state machine (state_machine.py)
only ever returns new instances with identical org/user ids.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from uuid import UUID

from backend.services.organization.domain.enums import (
    CANDIDATE_STATUSES,
    MembershipSource,
    OrganizationMembershipStatus,
)

#: SYSTEM_USER_ID (config.py:77) — NEVER receives a membership row (I28).
#: Duplicated here so the domain stays stdlib-only; a test pins equality with
#: config.SYSTEM_USER_ID.
SYSTEM_USER_ID: str = "5055acf6-e7f2-4b9a-82f7-f19eba6caff6"


def require_utc_aware(value: datetime, *, what: str = "datetime") -> datetime:
    """I18 guard: reject naive datetimes; normalize aware datetimes to UTC.

    Raises:
        ValueError: if ``value`` is naive (tzinfo is None) or non-UTC.
    """
    if value.tzinfo is None:
        raise ValueError(f"{what} must be timezone-aware UTC (I18): got naive {value!r}")
    return value.astimezone(timezone.utc)


@dataclass(frozen=True, slots=True)
class OrganizationMembership:
    """Organization membership aggregate (ADR-054 §5.1, freeze I16–I22).

    Immutability (I19/I20): organization_id and user_id never change after
    creation; the only lifecycle changes are status transitions via the state
    machine (state_machine.py), which returns NEW instances.
    """

    organization_id: UUID
    user_id: UUID
    role_code: str
    status: OrganizationMembershipStatus = OrganizationMembershipStatus.ACTIVE
    version: int = 1
    joined_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    suspended_at: datetime | None = None
    revoked_at: datetime | None = None
    archived_at: datetime | None = None
    source: MembershipSource = MembershipSource.API
    created_by: UUID | None = None
    updated_by: UUID | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def __post_init__(self) -> None:
        # I18: all timestamps must be timezone-aware UTC.
        for attr in ("joined_at", "created_at", "updated_at"):
            value = getattr(self, attr)
            object.__setattr__(self, attr, require_utc_aware(value, what=attr))
        for attr in ("suspended_at", "revoked_at", "archived_at"):
            value = getattr(self, attr)
            if value is not None:
                object.__setattr__(self, attr, require_utc_aware(value, what=attr))

    # ------------------------------------------------------------------ #
    # Lifecycle timestamp consistency (freeze §4)                        #
    # ------------------------------------------------------------------ #

    @property
    def is_active(self) -> bool:
        """True if the membership is active (I24 candidate semantics)."""
        return self.status == OrganizationMembershipStatus.ACTIVE

    @property
    def is_candidate(self) -> bool:
        """True if the member may appear in candidate/role-pool queries (I24)."""
        return self.status in CANDIDATE_STATUSES
