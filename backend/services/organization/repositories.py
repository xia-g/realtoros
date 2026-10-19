"""Organization membership repository port — frozen records + Protocol (OM.P2, ADR-054).

Stdlib-only (pattern: backend/services/automation/repositories.py). Application
services depend on THIS interface, never on the SQLAlchemy adapter
(``backend/infrastructure/organization/repositories/``). Records are the
persistence read-model — plain frozen dataclasses, no ORM leakage.

Enforced design rules (freeze I16–I30, proposal §5/§7/§11):

- **Org isolation (I23).** Every method REQUIRES ``organization_id``; there is
  NO unscoped get-by-membership-id on the application boundary. Cross-org
  reads/writes are impossible by construction — a membership addressed with a
  foreign org reads back as absent (``MembershipNotFoundError``, never an
  existence hint).

- **Immutable org/user (I19).** No method accepts a new org/user value; the
  CAS transition values never contain ``organization_id``/``user_id``.

- **CAS lifecycle transitions (I21/I22).** ``cas_transition`` is
  ``UPDATE … WHERE id AND org AND status = :expected AND version = :expected``;
  the adapter distinguishes not-found (``MembershipNotFoundError``) from stale
  status (``InvalidLifecycleTransitionError``) and stale version
  (``ConcurrencyConflictError``). Nothing is silently overwritten.

- **Deterministic duplicate handling (I17).** ``create`` does a lookup-first
  idempotency check (``get_by_user``) AND an ``INSERT … ON CONFLICT DO NOTHING``
  UNIQUE backstop; both paths raise the stable ``DuplicateMembershipError``
  (409 semantics) without poisoning the session.

- **Transactions.** Adapters flush, never commit; the application service owns
  the transaction boundary (convention: ``get_session`` commits).

- **No hard delete (I20).** The interface exposes no delete — final state is
  ``archived``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Generic, Protocol, TypeVar, runtime_checkable
from uuid import UUID

from backend.services.organization.domain.enums import (
    CANDIDATE_STATUSES,
    MembershipSource,
    OrganizationMembershipStatus,
)

#: Candidate statuses as plain strings (I24) — active only in v1.
CANDIDATE_STATUSES_AS_STRINGS: tuple[str, ...] = tuple(
    s.value for s in sorted(CANDIDATE_STATUSES, key=lambda s: s.value)
)

# ===========================================================================
# Pagination (B4 contract shape: {items, total, limit, offset})
# ===========================================================================

T = TypeVar("T")


@dataclass(frozen=True, slots=True)
class Page(Generic[T]):
    """Stable pagination result (B4: items/total/limit/offset)."""

    items: list[T]
    total: int
    limit: int
    offset: int


#: Maximum page size for any list query (no full-table scan APIs).
MAX_PAGE_SIZE: int = 200


def clamp_page(limit: int | None, offset: int | None) -> tuple[int, int]:
    """Clamp pagination args to stable bounds (mirrors automation clamp_page)."""
    return max(1, min(limit if limit is not None else 50, MAX_PAGE_SIZE)), max(
        0, offset if offset is not None else 0
    )


def _utc(value: datetime | None, *, what: str = "datetime") -> datetime | None:
    """I18: reject naive datetimes in record construction."""
    if value is None:
        return None
    if value.tzinfo is None:
        raise ValueError(f"{what} must be timezone-aware UTC (I18): got naive {value!r}")
    return value.astimezone(timezone.utc)


# ===========================================================================
# Records (persistence read-model)
# ===========================================================================


@dataclass(frozen=True, slots=True)
class OrganizationMembershipRecord:
    """``public.organization_members`` read-model (ADR-054 §5.1, freeze I16–I22).

    Mirrors the DDL exactly: org/user immutable, version for optimistic
    concurrency, provenance columns, lifecycle timestamps.
    """

    id: UUID
    organization_id: UUID
    user_id: UUID
    role_code: str
    status: str = OrganizationMembershipStatus.ACTIVE.value
    version: int = 1
    joined_at: datetime | None = None
    suspended_at: datetime | None = None
    revoked_at: datetime | None = None
    archived_at: datetime | None = None
    source: str = MembershipSource.API.value
    created_by: UUID | None = None
    updated_by: UUID | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None

    def __post_init__(self) -> None:
        if self.status not in {s.value for s in OrganizationMembershipStatus}:
            raise ValueError(
                f"invalid status {self.status!r} (CHECK: active/suspended/revoked/archived)"
            )
        object.__setattr__(self, "joined_at", _utc(self.joined_at, what="joined_at"))
        object.__setattr__(self, "suspended_at", _utc(self.suspended_at, what="suspended_at"))
        object.__setattr__(self, "revoked_at", _utc(self.revoked_at, what="revoked_at"))
        object.__setattr__(self, "archived_at", _utc(self.archived_at, what="archived_at"))
        object.__setattr__(self, "created_at", _utc(self.created_at, what="created_at"))
        object.__setattr__(self, "updated_at", _utc(self.updated_at, what="updated_at"))

    @property
    def is_active(self) -> bool:
        """True if the membership is active (I24 candidate semantics)."""
        return self.status == OrganizationMembershipStatus.ACTIVE.value


# ===========================================================================
# Repository port
# ===========================================================================


@runtime_checkable
class OrganizationMembershipRepository(Protocol):
    """Org-scoped store for ``public.organization_members`` (ADR-054 §5.1).

    Sole writer boundary (I18): the only adapter behind this port is used by
    OrganizationMembershipService. Org isolation by construction (I23) — every
    method takes organization_id; there is NO unscoped get-by-membership-id.
    """

    async def create(
        self, record: OrganizationMembershipRecord
    ) -> OrganizationMembershipRecord:
        """INSERT a membership; duplicate (org, user) → ``DuplicateMembershipError``.

        Deterministic: lookup-first via the UNIQUE business key, with an
        ``INSERT … ON CONFLICT DO NOTHING`` backstop for the concurrent race.
        """
        ...

    async def get(
        self, organization_id: UUID, membership_id: UUID
    ) -> OrganizationMembershipRecord | None:
        """Org-scoped get-by-membership-id; None = not found under this org (I23)."""
        ...

    async def get_by_user(
        self, organization_id: UUID, user_id: UUID
    ) -> OrganizationMembershipRecord | None:
        """Org-scoped get by the business key (org, user); the ONLY identity
        addressed by services/API (proposal §4: never by id without org)."""
        ...

    async def list(
        self,
        organization_id: UUID,
        *,
        status: str | None = None,
        role_code: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Page[OrganizationMembershipRecord]:
        """Org-scoped list with optional status/role filters; deterministic
        order (joined_at ASC, id ASC)."""
        ...

    async def list_active(self, organization_id: UUID) -> list[OrganizationMembershipRecord]:
        """Active members of org (I24) — candidate source; sorted by joined_at, id."""
        ...

    async def list_active_by_user(
        self, user_id: UUID
    ) -> list[OrganizationMembershipRecord]:
        """User-scoped active memberships across organizations (for TenantContext resolution)."""
        ...

    async def list_members_by_role(
        self,
        organization_id: UUID,
        role_code: str,
        *,
        statuses: tuple[str, ...] = CANDIDATE_STATUSES_AS_STRINGS,
    ) -> list[OrganizationMembershipRecord]:
        """Org-scoped role-pool source (freeze §5): members with role_code and
        status in ``statuses`` (default active only — I24)."""
        ...

    async def cas_transition(
        self,
        organization_id: UUID,
        membership_id: UUID,
        *,
        expected_status: str,
        expected_version: int,
        values: dict[str, object],
    ) -> OrganizationMembershipRecord:
        """CAS lifecycle write (I21/I22): ``UPDATE … WHERE id AND org AND
        status = :expected_status AND version = :expected_version``.

        ``values`` NEVER contains organization_id/user_id (I19 immutability).

        Raises:
            MembershipNotFoundError: no row under the org scope (cross-org
                callers get not-found, never existence hints).
            InvalidLifecycleTransitionError: row exists but current status !=
                expected_status (transition not allowed from the read state).
            ConcurrencyConflictError: status matches but version differs.
        """
        ...
