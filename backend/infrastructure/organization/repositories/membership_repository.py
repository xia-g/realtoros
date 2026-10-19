"""SQLAlchemy adapter — ``OrganizationMembershipRepository`` (OM.P2, ADR-054 §5.1).

Org isolation (I23): every method requires organization_id; get-by-membership-id
is ALWAYS org-scoped; cross-org callers read back as absent
(``MembershipNotFoundError``, never an existence hint). org/user immutable
(I19): no method accepts a new org/user; the CAS transition never writes them.

CAS (I21/I22): lifecycle writes are ``UPDATE … WHERE id AND org AND
status = :expected_status AND version = :expected_version``; the adapter
distinguishes not-found (``MembershipNotFoundError``) from stale status
(``InvalidLifecycleTransitionError``) and stale version
(``ConcurrencyConflictError``).

Duplicate handling (I17): deterministic lookup-first check via the UNIQUE
business key plus an ``INSERT … ON CONFLICT DO NOTHING`` backstop — both raise
the stable ``DuplicateMembershipError`` WITHOUT poisoning the session.

Transactions: flush only, never commit (the application service owns the tx).
"""

from __future__ import annotations

from dataclasses import asdict
from datetime import datetime, timezone
from uuid import UUID, uuid4

from sqlalchemy import and_, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models.organization_member import OrganizationMember
from backend.services.organization.domain.errors import (
    ConcurrencyConflictError,
    DuplicateMembershipError,
    InvalidLifecycleTransitionError,
    MembershipNotFoundError,
)
from backend.services.organization.repositories import (
    CANDIDATE_STATUSES_AS_STRINGS,
    MAX_PAGE_SIZE,
    OrganizationMembershipRecord,
    Page,
    clamp_page,
)


def _ensure_utc(value: datetime, *, what: str = "datetime") -> datetime:
    """Normalize a DB-read datetime to aware UTC (SQLite returns naive)."""
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _insert_cls(session: AsyncSession):
    dialect = session.get_bind().dialect.name
    if dialect == "sqlite":
        return sqlite_insert
    return pg_insert


class SQLAlchemyOrganizationMembershipRepository:
    """Org-scoped store for ``public.organization_members`` — flush only."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # ------------------------------------------------------------------ #
    # mapping                                                            #
    # ------------------------------------------------------------------ #

    def _to_record(self, row: OrganizationMember) -> OrganizationMembershipRecord:
        return OrganizationMembershipRecord(
            id=row.id,
            organization_id=row.organization_id,
            user_id=row.user_id,
            role_code=row.role_code,
            status=row.status,
            version=row.version,
            joined_at=_ensure_utc(row.joined_at, what="joined_at"),
            suspended_at=_ensure_utc(row.suspended_at) if row.suspended_at else None,
            revoked_at=_ensure_utc(row.revoked_at) if row.revoked_at else None,
            archived_at=_ensure_utc(row.archived_at) if row.archived_at else None,
            source=row.source,
            created_by=row.created_by,
            updated_by=row.updated_by,
            created_at=_ensure_utc(row.created_at) if row.created_at else None,
            updated_at=_ensure_utc(row.updated_at) if row.updated_at else None,
        )

    async def _get_row(
        self, organization_id: UUID, membership_id: UUID
    ) -> OrganizationMember | None:
        result = await self._session.execute(
            select(OrganizationMember).where(
                OrganizationMember.id == membership_id,
                OrganizationMember.organization_id == organization_id,
            )
        )
        return result.scalar_one_or_none()

    # ------------------------------------------------------------------ #
    # writes                                                             #
    # ------------------------------------------------------------------ #

    async def create(
        self, record: OrganizationMembershipRecord
    ) -> OrganizationMembershipRecord:
        """INSERT; duplicate (org, user) → ``DuplicateMembershipError``.

        Deterministic idempotency (I17): lookup-first via the UNIQUE business
        key; the ``INSERT … ON CONFLICT DO NOTHING`` backstop covers the
        concurrent race without a failed flush (session stays clean).
        """
        existing = await self.get_by_user(record.organization_id, record.user_id)
        if existing is not None:
            raise DuplicateMembershipError(
                f"membership already exists for (org, user) — "
                f"{record.organization_id} / {record.user_id} (I17)",
                details={
                    "organization_id": str(record.organization_id),
                    "user_id": str(record.user_id),
                    "membership_id": str(existing.id),
                },
            )
        values = asdict(record)
        # Server-managed columns — never overwrite on insert.
        values.pop("created_at", None)
        values.pop("updated_at", None)
        if values.get("id") is None:
            values["id"] = uuid4()
        stmt = (
            _insert_cls(self._session)(OrganizationMember)
            .values(**values)
            .on_conflict_do_nothing(index_elements=["organization_id", "user_id"])
        )
        result = await self._session.execute(stmt)
        if result.rowcount == 0:
            raise DuplicateMembershipError(
                f"duplicate membership (org, user) — {record.organization_id} / "
                f"{record.user_id} (UNIQUE backstop, I17)",
                details={
                    "organization_id": str(record.organization_id),
                    "user_id": str(record.user_id),
                },
            )
        row = await self._get_row(record.organization_id, values["id"])
        assert row is not None
        return self._to_record(row)

    async def cas_transition(
        self,
        organization_id: UUID,
        membership_id: UUID,
        *,
        expected_status: str,
        expected_version: int,
        values: dict[str, object],
    ) -> OrganizationMembershipRecord:
        """CAS lifecycle write (I21/I22) — flush only.

        ``values`` must NOT contain organization_id/user_id (I19); the adapter
        guards this defensively.
        """
        if "organization_id" in values or "user_id" in values:
            raise ValueError("org/user are immutable in membership (I19)")
        stmt = (
            update(OrganizationMember)
            .where(
                OrganizationMember.id == membership_id,
                OrganizationMember.organization_id == organization_id,
                OrganizationMember.status == expected_status,
                OrganizationMember.version == expected_version,
            )
            .values(**values)
        )
        result = await self._session.execute(stmt)
        if int(result.rowcount or 0) == 1:
            row = await self._get_row(organization_id, membership_id)
            assert row is not None  # just updated under the org scope
            return self._to_record(row)

        # Distinguish not-found from stale (I23/I28: cross-org reads back as absent).
        row = await self._get_row(organization_id, membership_id)
        if row is None:
            raise MembershipNotFoundError(
                f"no membership {membership_id} under org {organization_id}",
                details={
                    "organization_id": str(organization_id),
                    "membership_id": str(membership_id),
                },
            )
        if row.status == expected_status:
            raise ConcurrencyConflictError(
                f"membership version mismatch: expected {expected_version}, "
                f"got {row.version} (I22)",
                details={
                    "organization_id": str(organization_id),
                    "membership_id": str(membership_id),
                    "expected_version": expected_version,
                    "actual_version": row.version,
                },
            )
        raise InvalidLifecycleTransitionError(
            f"invalid transition {row.status} --{expected_status}--> ? (I21): "
            f"row is {row.status}, transition expected {expected_status}",
            details={
                "organization_id": str(organization_id),
                "membership_id": str(membership_id),
                "current_status": row.status,
                "expected_status": expected_status,
                "current_version": row.version,
                "expected_version": expected_version,
            },
        )

    # ------------------------------------------------------------------ #
    # reads                                                              #
    # ------------------------------------------------------------------ #

    async def get(
        self, organization_id: UUID, membership_id: UUID
    ) -> OrganizationMembershipRecord | None:
        """Org-scoped get-by-membership-id (I23)."""
        row = await self._get_row(organization_id, membership_id)
        return self._to_record(row) if row is not None else None

    async def get_by_user(
        self, organization_id: UUID, user_id: UUID
    ) -> OrganizationMembershipRecord | None:
        """Org-scoped get by the business key (org, user)."""
        result = await self._session.execute(
            select(OrganizationMember).where(
                OrganizationMember.organization_id == organization_id,
                OrganizationMember.user_id == user_id,
            )
        )
        row = result.scalar_one_or_none()
        return self._to_record(row) if row is not None else None

    async def list(
        self,
        organization_id: UUID,
        *,
        status: str | None = None,
        role_code: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Page[OrganizationMembershipRecord]:
        """Org-scoped list; deterministic order (joined_at ASC, id ASC)."""
        limit, offset = clamp_page(limit, offset)
        conds = [OrganizationMember.organization_id == organization_id]
        if status is not None:
            conds.append(OrganizationMember.status == status)
        if role_code is not None:
            conds.append(OrganizationMember.role_code == role_code)
        where = and_(*conds)
        total = (
            await self._session.execute(
                select(func.count()).select_from(OrganizationMember).where(where)
            )
        ).scalar_one()
        result = await self._session.execute(
            select(OrganizationMember)
            .where(where)
            .order_by(OrganizationMember.joined_at.asc(), OrganizationMember.id.asc())
            .limit(limit)
            .offset(offset)
        )
        items = [self._to_record(r) for r in result.scalars().all()]
        return Page(items=items, total=int(total), limit=limit, offset=offset)

    async def list_active(self, organization_id: UUID) -> list[OrganizationMembershipRecord]:
        """Active members of org (I24) — candidate source, sorted by joined_at, id."""
        result = await self._session.execute(
            select(OrganizationMember)
            .where(
                OrganizationMember.organization_id == organization_id,
                OrganizationMember.status == "active",
            )
            .order_by(OrganizationMember.joined_at.asc(), OrganizationMember.id.asc())
        )
        return [self._to_record(r) for r in result.scalars().all()]

    async def list_active_by_user(
        self, user_id: UUID
    ) -> list[OrganizationMembershipRecord]:
        """Active memberships for a given user across organizations (for TenantContext resolution).

        Ordered deterministically by joined_at ASC, id ASC.
        """
        result = await self._session.execute(
            select(OrganizationMember)
            .where(
                OrganizationMember.user_id == user_id,
                OrganizationMember.status == "active",
            )
            .order_by(OrganizationMember.joined_at.asc(), OrganizationMember.id.asc())
        )
        return [self._to_record(r) for r in result.scalars().all()]

    async def list_members_by_role(
        self,
        organization_id: UUID,
        role_code: str,
        *,
        statuses: tuple[str, ...] = CANDIDATE_STATUSES_AS_STRINGS,
    ) -> list[OrganizationMembershipRecord]:
        """Org-scoped role-pool source (freeze §5): role + status filter (I24)."""
        result = await self._session.execute(
            select(OrganizationMember)
            .where(
                OrganizationMember.organization_id == organization_id,
                OrganizationMember.role_code == role_code,
                OrganizationMember.status.in_(statuses),
            )
            .order_by(OrganizationMember.joined_at.asc(), OrganizationMember.id.asc())
        )
        return [self._to_record(r) for r in result.scalars().all()]
