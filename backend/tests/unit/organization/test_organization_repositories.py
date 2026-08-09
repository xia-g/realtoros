"""Repository integration tests — organization membership store (OM.P2).

Runs on in-memory SQLite (see conftest). Covers the frozen repository
contract (ADR-054 §5.1, freeze I16–I30):

- create/get/get_by_user, org-scoped retrieval, cross-org rejection (I23/I28)
- deterministic duplicate handling (I17): lookup-first AND UNIQUE backstop
- CAS lifecycle transitions (I21/I22): not-found vs stale status vs stale version
- immutability of org/user (I19); no unscoped get-by-membership-id
- list filters + B4 pagination; list_active excludes non-candidates (I24)
- list_members_by_role statuses filter (role-pool source, freeze §5)
- flush-only, no internal commit (separate connection sees nothing)
"""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.infrastructure.organization import SQLAlchemyOrganizationMembershipRepository
from backend.services.organization.domain.errors import (
    ConcurrencyConflictError,
    DuplicateMembershipError,
    InvalidLifecycleTransitionError,
    MembershipNotFoundError,
)
from backend.services.organization.repositories import (
    OrganizationMembershipRecord,
    Page,
    clamp_page,
)

from .conftest import NOW, make_record


class TestCreateAndRead:
    @pytest.mark.asyncio
    async def test_create_and_get_org_scoped(self, session):
        repo = SQLAlchemyOrganizationMembershipRepository(session)
        rec = await repo.create(make_record())
        assert rec.id is not None
        got = await repo.get(rec.organization_id, rec.id)
        assert got is not None
        assert got.status == "active"
        assert got.role_code == rec.role_code
        assert got.version == 1

    @pytest.mark.asyncio
    async def test_get_by_user_business_key(self, session):
        repo = SQLAlchemyOrganizationMembershipRepository(session)
        org, user = uuid4(), uuid4()
        rec = await repo.create(make_record(org=org, user=user))
        got = await repo.get_by_user(org, user)
        assert got is not None and got.id == rec.id
        assert await repo.get_by_user(org, uuid4()) is None

    @pytest.mark.asyncio
    async def test_duplicate_lookup_first_rejected(self, session):
        """I17: UNIQUE(org, user) — deterministic DuplicateMembershipError."""
        repo = SQLAlchemyOrganizationMembershipRepository(session)
        org, user = uuid4(), uuid4()
        await repo.create(make_record(org=org, user=user))
        with pytest.raises(DuplicateMembershipError) as exc:
            await repo.create(make_record(org=org, user=user))
        assert exc.value.code == "DUPLICATE_MEMBERSHIP"
        assert exc.value.details["user_id"] == str(user)

    @pytest.mark.asyncio
    async def test_duplicate_race_unique_backstop(self, session):
        """I17: concurrent race past the lookup — ON CONFLICT DO NOTHING backstop."""
        repo = SQLAlchemyOrganizationMembershipRepository(session)
        org, user = uuid4(), uuid4()
        await repo.create(make_record(org=org, user=user))
        # Simulate the concurrent writer that already committed the same key:
        # the deterministic lookup misses, the UNIQUE backstop must still fire.
        repo.get_by_user = AsyncMock(return_value=None)  # type: ignore[method-assign]
        with pytest.raises(DuplicateMembershipError):
            await repo.create(make_record(org=org, user=user))

    @pytest.mark.asyncio
    async def test_same_user_in_two_orgs_is_two_memberships(self, session):
        """Proposal §4: one user may be a member of N orgs."""
        repo = SQLAlchemyOrganizationMembershipRepository(session)
        user = uuid4()
        a = await repo.create(make_record(org=uuid4(), user=user))
        b = await repo.create(make_record(org=uuid4(), user=user))
        assert a.id != b.id
        assert a.organization_id != b.organization_id


class TestOrgIsolation:
    @pytest.mark.asyncio
    async def test_cross_org_get_returns_none(self, session):
        """I23/I28: a membership addressed with a foreign org reads back absent."""
        repo = SQLAlchemyOrganizationMembershipRepository(session)
        org_a, org_b = uuid4(), uuid4()
        rec = await repo.create(make_record(org=org_a))
        assert await repo.get(org_a, rec.id) is not None
        assert await repo.get(org_b, rec.id) is None

    @pytest.mark.asyncio
    async def test_cross_org_get_by_user_returns_none(self, session):
        repo = SQLAlchemyOrganizationMembershipRepository(session)
        org_a, org_b, user = uuid4(), uuid4(), uuid4()
        await repo.create(make_record(org=org_a, user=user))
        assert await repo.get_by_user(org_b, user) is None

    @pytest.mark.asyncio
    async def test_cross_org_transition_not_found(self, session):
        """I23: cross-org lifecycle update fails with not-found, row untouched."""
        repo = SQLAlchemyOrganizationMembershipRepository(session)
        org_a, org_b = uuid4(), uuid4()
        rec = await repo.create(make_record(org=org_a))
        with pytest.raises(MembershipNotFoundError) as exc:
            await repo.cas_transition(
                org_b,
                rec.id,
                expected_status="active",
                expected_version=1,
                values={"status": "suspended", "version": 2},
            )
        assert exc.value.code == "MEMBERSHIP_NOT_FOUND"
        assert (await repo.get(org_a, rec.id)).status == "active"

    @pytest.mark.asyncio
    async def test_list_never_mixes_orgs(self, session):
        repo = SQLAlchemyOrganizationMembershipRepository(session)
        org_a, org_b = uuid4(), uuid4()
        await repo.create(make_record(org=org_a))
        await repo.create(make_record(org=org_b))
        await repo.create(make_record(org=org_b))
        page = await repo.list(org_b)
        assert page.total == 2
        assert all(r.organization_id == org_b for r in page.items)

    @pytest.mark.asyncio
    async def test_org_immutable_by_construction(self, session):
        """I19: no repo method accepts a new org; CAS values reject org/user keys."""
        repo = SQLAlchemyOrganizationMembershipRepository(session)
        rec = await repo.create(make_record())
        with pytest.raises(ValueError):
            await repo.cas_transition(
                rec.organization_id,
                rec.id,
                expected_status="active",
                expected_version=1,
                values={"organization_id": uuid4(), "version": 2},
            )
        with pytest.raises(ValueError):
            await repo.cas_transition(
                rec.organization_id,
                rec.id,
                expected_status="active",
                expected_version=1,
                values={"user_id": uuid4(), "version": 2},
            )
        refreshed = await repo.get(rec.organization_id, rec.id)
        assert refreshed.organization_id == rec.organization_id
        assert refreshed.user_id == rec.user_id


class TestCasTransitions:
    @pytest.mark.asyncio
    async def test_cas_success_suspends_and_bumps_version(self, session):
        """I21/I22: active → suspended with version+1."""
        repo = SQLAlchemyOrganizationMembershipRepository(session)
        rec = await repo.create(make_record())
        updated = await repo.cas_transition(
            rec.organization_id,
            rec.id,
            expected_status="active",
            expected_version=1,
            values={
                "status": "suspended",
                "suspended_at": NOW + timedelta(hours=1),
                "updated_by": None,
                "updated_at": NOW + timedelta(hours=1),
                "version": 2,
            },
        )
        assert updated.status == "suspended"
        assert updated.version == 2
        assert updated.suspended_at is not None

    @pytest.mark.asyncio
    async def test_cas_stale_status_invalid_transition(self, session):
        """I21: row exists but status differs → InvalidLifecycleTransitionError."""
        repo = SQLAlchemyOrganizationMembershipRepository(session)
        rec = await repo.create(make_record())
        await repo.cas_transition(
            rec.organization_id,
            rec.id,
            expected_status="active",
            expected_version=1,
            values={
                "status": "suspended",
                "suspended_at": NOW + timedelta(hours=1),
                "updated_at": NOW + timedelta(hours=1),
                "version": 2,
            },
        )
        with pytest.raises(InvalidLifecycleTransitionError) as exc:
            await repo.cas_transition(
                rec.organization_id,
                rec.id,
                expected_status="active",  # row is suspended now
                expected_version=2,
                values={
                    "status": "revoked",
                    "revoked_at": NOW + timedelta(hours=2),
                    "updated_at": NOW + timedelta(hours=2),
                    "version": 3,
                },
            )
        assert exc.value.code == "INVALID_LIFECYCLE_TRANSITION"
        assert exc.value.details["current_status"] == "suspended"

    @pytest.mark.asyncio
    async def test_cas_stale_version_concurrency_conflict(self, session):
        """I22: status matches but version differs → ConcurrencyConflictError."""
        repo = SQLAlchemyOrganizationMembershipRepository(session)
        rec = await repo.create(make_record())
        # Concurrent writer bumped the version already.
        await repo.cas_transition(
            rec.organization_id,
            rec.id,
            expected_status="active",
            expected_version=1,
            values={"status": "active", "role_code": "agent", "version": 2},
        )
        with pytest.raises(ConcurrencyConflictError) as exc:
            await repo.cas_transition(
                rec.organization_id,
                rec.id,
                expected_status="active",
                expected_version=1,  # stale — actual is 2
                values={"status": "suspended", "version": 3},
            )
        assert exc.value.code == "CONCURRENCY_CONFLICT"
        assert exc.value.details["actual_version"] == 2

    @pytest.mark.asyncio
    async def test_cas_unknown_membership_not_found(self, session):
        repo = SQLAlchemyOrganizationMembershipRepository(session)
        org = uuid4()
        with pytest.raises(MembershipNotFoundError):
            await repo.cas_transition(
                org,
                uuid4(),
                expected_status="active",
                expected_version=1,
                values={"status": "suspended", "version": 2},
            )


class TestList:
    @pytest.mark.asyncio
    async def test_list_filters_and_pagination(self, session):
        repo = SQLAlchemyOrganizationMembershipRepository(session)
        org = uuid4()
        for i, (role, status) in enumerate(
            [("manager", "active"), ("agent", "active"), ("agent", "suspended"), ("admin", "revoked")]
        ):
            await repo.create(
                make_record(
                    org=org,
                    role_code=role,
                    status=status,
                    joined_at=NOW + timedelta(minutes=i),
                )
            )
        page: Page = await repo.list(org)
        assert page.total == 4
        by_role = await repo.list(org, role_code="agent")
        assert by_role.total == 2
        by_status = await repo.list(org, status="suspended")
        assert by_status.total == 1
        limited = await repo.list(org, limit=2, offset=1)
        assert limited.total == 4
        assert len(limited.items) == 2
        # deterministic order: joined_at ASC, id ASC
        assert [r.joined_at for r in limited.items] == sorted(r.joined_at for r in limited.items)

    @pytest.mark.asyncio
    async def test_list_active_excludes_non_candidates(self, session):
        """I24: revoked/suspended/archived never appear in candidate lists."""
        repo = SQLAlchemyOrganizationMembershipRepository(session)
        org = uuid4()
        active = await repo.create(make_record(org=org, status="active"))
        await repo.create(make_record(org=org, status="suspended"))
        await repo.create(make_record(org=org, status="revoked"))
        await repo.create(make_record(org=org, status="archived"))
        items = await repo.list_active(org)
        assert [r.id for r in items] == [active.id]

    @pytest.mark.asyncio
    async def test_list_members_by_role_statuses_filter(self, session):
        """Freeze §5: role-pool source with status filter (default active)."""
        repo = SQLAlchemyOrganizationMembershipRepository(session)
        org = uuid4()
        active = await repo.create(make_record(org=org, role_code="manager", status="active"))
        await repo.create(make_record(org=org, role_code="manager", status="suspended"))
        await repo.create(make_record(org=org, role_code="agent", status="active"))
        default = await repo.list_members_by_role(org, "manager")
        assert [r.id for r in default] == [active.id]
        with_statuses = await repo.list_members_by_role(
            org, "manager", statuses=("active", "suspended")
        )
        assert len(with_statuses) == 2
        # org-scoped: other orgs' managers are invisible
        other_org = uuid4()
        assert await repo.list_members_by_role(other_org, "manager") == []

    @pytest.mark.asyncio
    async def test_clamp_page_bounds(self):
        assert clamp_page(None, None) == (50, 0)
        assert clamp_page(1000, -5) == (200, 0)
        assert clamp_page(0, 10) == (1, 10)


class TestTransactions:
    @pytest.mark.asyncio
    async def test_create_flushes_but_never_commits(self, file_engine):
        """Flush-only: a separate connection cannot see the uncommitted row."""
        repo = SQLAlchemyOrganizationMembershipRepository(file_engine)
        async with file_engine.connect() as conn:
            tx = await conn.begin()
            s = AsyncSession(bind=conn, expire_on_commit=False)
            repo = SQLAlchemyOrganizationMembershipRepository(s)
            rec = await repo.create(make_record())
            # read-your-writes inside the tx
            assert await repo.get(rec.organization_id, rec.id) is not None
            # fresh connection → nothing (no commit happened)
            async with file_engine.connect() as conn2:
                count = (
                    await conn2.execute(text("SELECT count(*) FROM organization_members"))
                ).scalar_one()
                assert count == 0
            await tx.rollback()
            await s.close()

    @pytest.mark.asyncio
    async def test_commit_makes_row_visible(self, file_engine):
        repo = SQLAlchemyOrganizationMembershipRepository(file_engine)
        async with file_engine.connect() as conn:
            tx = await conn.begin()
            s = AsyncSession(bind=conn, expire_on_commit=False)
            repo = SQLAlchemyOrganizationMembershipRepository(s)
            await repo.create(make_record())
            await tx.commit()
            await s.close()
        async with file_engine.connect() as conn2:
            count = (
                await conn2.execute(text("SELECT count(*) FROM organization_members"))
            ).scalar_one()
            assert count == 1

    @pytest.mark.asyncio
    async def test_rollback_removes_row_and_events(self, engine):
        """Transaction rollback: failed tx leaves no partial state."""
        repo = SQLAlchemyOrganizationMembershipRepository(engine)
        async with engine.connect() as conn:
            tx = await conn.begin()
            s = AsyncSession(bind=conn, expire_on_commit=False)
            repo = SQLAlchemyOrganizationMembershipRepository(s)
            rec = await repo.create(make_record())
            assert await repo.get(rec.organization_id, rec.id) is not None
            await tx.rollback()
            await s.close()
        async with engine.connect() as conn2:
            count = (
                await conn2.execute(text("SELECT count(*) FROM organization_members"))
            ).scalar_one()
            assert count == 0
