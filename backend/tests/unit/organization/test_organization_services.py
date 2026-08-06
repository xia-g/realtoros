"""Service tests — OrganizationMembershipService + MembershipQueryService (OM.P2).

Covers (freeze §2/§4/§7, proposal §8/§11, I16–I30):

- create → active (invited deferred), idempotent by (org, user) (I17)
- suspend/revoke/archive via the state machine (I21), timestamps + version (I22)
- invalid transitions rejected (INVALID_LIFECYCLE_TRANSITION); reactivate and
  revoke_role are DEFERRED v2 — deterministic rejection (freeze §4/§7)
- SYSTEM_USER_ID rejected (I28); unknown role codes rejected (I25)
- org-less writes rejected (I23); cross-org lifecycle/role updates fail with
  MEMBERSHIP_NOT_FOUND (404 semantics, never an existence hint)
- optimistic concurrency: caller version precondition (I22)
- events: one event per successful mutation, none on failed/rejected paths,
  correlation/causation propagated (I4/I26)
- transaction behavior: mutation + event atomic, no internal commit
- MembershipQueryService: org-scoped reads implementing the frozen
  OrganizationMembershipReader port (freeze §9.1, I27)
"""

from __future__ import annotations

import json
from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.infrastructure.organization import SQLAlchemyOrganizationMembershipRepository
from backend.services.organization.domain.enums import MembershipSource
from backend.services.organization.domain.errors import (
    ConcurrencyConflictError,
    DuplicateMembershipError,
    InvalidLifecycleTransitionError,
    MembershipNotFoundError,
    MissingOrganizationError,
    RoleNotFoundError,
    UnsupportedSystemActorMembershipError,
)
from backend.services.organization.domain.models import SYSTEM_USER_ID
from backend.services.organization.events import (
    ORG_MEMBER_ARCHIVED,
    ORG_MEMBER_CREATED,
    ORG_MEMBER_REVOKED,
    ORG_MEMBER_ROLE_ASSIGNED,
    ORG_MEMBER_SUSPENDED,
)
from backend.services.organization.service import (
    MembershipQueryService,
    OrganizationMembershipService,
)

from .conftest import NOW, make_record


def make_service(session) -> OrganizationMembershipService:
    repo = SQLAlchemyOrganizationMembershipRepository(session)
    return OrganizationMembershipService(session, repo)


def make_query_service(session) -> MembershipQueryService:
    return MembershipQueryService(SQLAlchemyOrganizationMembershipRepository(session))


async def outbox_rows(session) -> list[dict]:
    result = await session.execute(
        text(
            "SELECT id, event_type, aggregate_type, aggregate_id, payload, metadata, status "
            "FROM event_outbox ORDER BY created_at"
        )
    )
    rows = []
    for r in result.all():
        rows.append(
            {
                "id": r.id,
                "event_type": r.event_type,
                "aggregate_type": r.aggregate_type,
                "aggregate_id": r.aggregate_id,
                "payload": json.loads(r.payload),
                "metadata": json.loads(r.metadata),
                "status": r.status,
            }
        )
    return rows


class TestCreateMembership:
    @pytest.mark.asyncio
    async def test_create_active_with_event(self, session):
        svc = make_service(session)
        org, user, actor = uuid4(), uuid4(), uuid4()
        rec = await svc.create_membership(
            org, user, "manager", actor=actor, source=MembershipSource.IMPORT
        )
        assert rec.status == "active"  # invited deferred (I21)
        assert rec.version == 1
        assert rec.role_code == "manager"
        assert rec.created_by == actor
        assert rec.source == "import"
        assert rec.joined_at is not None

        events = await outbox_rows(session)
        assert len(events) == 1
        ev = events[0]
        assert ev["event_type"] == ORG_MEMBER_CREATED
        assert ev["aggregate_type"] == "OrganizationMembership"
        assert ev["aggregate_id"] == str(rec.id)
        p = ev["payload"]
        assert p["organization_id"] == str(org)
        assert p["membership_id"] == str(rec.id)
        assert p["user_id"] == str(user)
        assert p["role_code"] == "manager"
        assert p["status"] == "active"
        assert p["event_version"] == 1
        assert p["state"] == "active"
        assert p["actor"] == str(actor)
        assert p["source"] == "import"

    @pytest.mark.asyncio
    async def test_create_idempotent_by_org_user(self, session):
        """I17: duplicate (org, user) → existing record returned, NO second event."""
        svc = make_service(session)
        org, user = uuid4(), uuid4()
        first = await svc.create_membership(org, user, "manager")
        second = await svc.create_membership(org, user, "agent")
        assert second.id == first.id
        assert second.role_code == "manager"  # untouched
        events = await outbox_rows(session)
        assert len(events) == 1  # replay-safe: no double-emission

    @pytest.mark.asyncio
    async def test_create_system_actor_rejected(self, session):
        """I28: SYSTEM_USER_ID never receives a membership row."""
        svc = make_service(session)
        with pytest.raises(UnsupportedSystemActorMembershipError) as exc:
            await svc.create_membership(uuid4(), UUID(SYSTEM_USER_ID), "manager")
        assert exc.value.code == "UNSUPPORTED_SYSTEM_ACTOR_MEMBERSHIP"
        assert await outbox_rows(session) == []

    @pytest.mark.asyncio
    async def test_create_unknown_role_rejected(self, session):
        """I25: registry is the only source of org role codes."""
        svc = make_service(session)
        with pytest.raises(RoleNotFoundError) as exc:
            await svc.create_membership(uuid4(), uuid4(), "superadmin")
        assert exc.value.code == "ROLE_NOT_FOUND"
        assert await outbox_rows(session) == []

    @pytest.mark.asyncio
    async def test_create_org_less_rejected(self, session):
        """I23: organization-less writes are rejected."""
        svc = make_service(session)
        with pytest.raises(MissingOrganizationError) as exc:
            await svc.create_membership(None, uuid4(), "manager")  # type: ignore[arg-type]
        assert exc.value.code == "MISSING_ORGANIZATION"


class TestLifecycleTransitions:
    @pytest.mark.asyncio
    async def test_suspend_revoke_archive_chain(self, session):
        svc = make_service(session)
        org, user = uuid4(), uuid4()
        rec = await svc.create_membership(org, user, "manager")

        suspended = await svc.suspend(org, user, actor=uuid4())
        assert suspended.status == "suspended"
        assert suspended.suspended_at is not None
        assert suspended.version == 2

        revoked = await svc.revoke(org, user)
        assert revoked.status == "revoked"
        assert revoked.revoked_at is not None
        assert revoked.version == 3

        archived = await svc.archive(org, user)
        assert archived.status == "archived"
        assert archived.archived_at is not None
        assert archived.revoked_at is not None
        assert archived.version == 4

        types = [e["event_type"] for e in await outbox_rows(session)]
        assert types == [
            ORG_MEMBER_CREATED,
            ORG_MEMBER_SUSPENDED,
            ORG_MEMBER_REVOKED,
            ORG_MEMBER_ARCHIVED,
        ]

    @pytest.mark.asyncio
    async def test_revoke_from_active_directly(self, session):
        """Freeze §7: active → revoked is allowed."""
        svc = make_service(session)
        org, user = uuid4(), uuid4()
        await svc.create_membership(org, user, "manager")
        revoked = await svc.revoke(org, user)
        assert revoked.status == "revoked"

    @pytest.mark.asyncio
    async def test_invalid_transitions_rejected(self, session):
        """I21: transitions outside the frozen state machine are rejected."""
        svc = make_service(session)
        org, user = uuid4(), uuid4()
        await svc.create_membership(org, user, "manager")

        # suspend requires active; row is active → ok first, then invalid
        await svc.suspend(org, user)
        with pytest.raises(InvalidLifecycleTransitionError) as exc:
            await svc.suspend(org, user)  # suspended → suspend: invalid
        assert exc.value.code == "INVALID_LIFECYCLE_TRANSITION"

        # archive requires revoked
        with pytest.raises(InvalidLifecycleTransitionError):
            await svc.archive(org, user)

        # terminal states are final
        await svc.revoke(org, user)
        with pytest.raises(InvalidLifecycleTransitionError):
            await svc.suspend(org, user)  # revoked → suspend: invalid
        with pytest.raises(InvalidLifecycleTransitionError):
            await svc.revoke(org, user)  # revoked → revoke: invalid

        # no events were emitted for the rejected transitions
        types = [e["event_type"] for e in await outbox_rows(session)]
        assert types == [ORG_MEMBER_CREATED, ORG_MEMBER_SUSPENDED, ORG_MEMBER_REVOKED]

    @pytest.mark.asyncio
    async def test_reactivate_deferred_v2(self, session):
        """Freeze §4/§7: reactivate is v2 — deterministic rejection."""
        svc = make_service(session)
        org, user = uuid4(), uuid4()
        await svc.create_membership(org, user, "manager")
        await svc.suspend(org, user)
        with pytest.raises(InvalidLifecycleTransitionError) as exc:
            await svc.reactivate(org, user)
        assert exc.value.code == "INVALID_LIFECYCLE_TRANSITION"
        assert exc.value.details["mutation"] == "reactivate"
        assert exc.value.details["deferred"] == "v2"
        # still suspended, no event
        assert (await svc._repository.get_by_user(org, user)).status == "suspended"  # type: ignore[attr-defined]
        assert [e["event_type"] for e in await outbox_rows(session)] == [
            ORG_MEMBER_CREATED,
            ORG_MEMBER_SUSPENDED,
        ]

    @pytest.mark.asyncio
    async def test_reactivate_unknown_membership_not_found(self, session):
        svc = make_service(session)
        with pytest.raises(MembershipNotFoundError):
            await svc.reactivate(uuid4(), uuid4())

    @pytest.mark.asyncio
    async def test_revoke_role_deferred_v2(self, session):
        """Freeze §7: role_revoked is v2 — assign_role is the only v1 path."""
        svc = make_service(session)
        org, user = uuid4(), uuid4()
        await svc.create_membership(org, user, "manager")
        with pytest.raises(InvalidLifecycleTransitionError) as exc:
            await svc.revoke_role(org, user)
        assert exc.value.code == "INVALID_LIFECYCLE_TRANSITION"
        assert exc.value.details["mutation"] == "revoke_role"
        assert [e["event_type"] for e in await outbox_rows(session)] == [ORG_MEMBER_CREATED]

    @pytest.mark.asyncio
    async def test_unknown_membership_not_found(self, session):
        svc = make_service(session)
        with pytest.raises(MembershipNotFoundError) as exc:
            await svc.suspend(uuid4(), uuid4())
        assert exc.value.code == "MEMBERSHIP_NOT_FOUND"


class TestAssignRole:
    @pytest.mark.asyncio
    async def test_assign_role_emits_role_assigned_with_prev(self, session):
        svc = make_service(session)
        org, user = uuid4(), uuid4()
        await svc.create_membership(org, user, "manager")
        updated = await svc.assign_role(org, user, "agent")
        assert updated.role_code == "agent"
        assert updated.version == 2
        events = await outbox_rows(session)
        assert events[-1]["event_type"] == ORG_MEMBER_ROLE_ASSIGNED
        p = events[-1]["payload"]
        assert p["role_code"] == "agent"
        assert p["prev_role_code"] == "manager"

    @pytest.mark.asyncio
    async def test_assign_role_idempotent_same_code(self, session):
        """Proposal §7: code already assigned → no write, no event."""
        svc = make_service(session)
        org, user = uuid4(), uuid4()
        await svc.create_membership(org, user, "manager")
        again = await svc.assign_role(org, user, "manager")
        assert again.version == 1
        assert [e["event_type"] for e in await outbox_rows(session)] == [ORG_MEMBER_CREATED]

    @pytest.mark.asyncio
    async def test_assign_role_requires_active(self, session):
        svc = make_service(session)
        org, user = uuid4(), uuid4()
        await svc.create_membership(org, user, "manager")
        await svc.suspend(org, user)
        with pytest.raises(InvalidLifecycleTransitionError):
            await svc.assign_role(org, user, "agent")

    @pytest.mark.asyncio
    async def test_assign_role_unknown_code(self, session):
        svc = make_service(session)
        org, user = uuid4(), uuid4()
        await svc.create_membership(org, user, "manager")
        with pytest.raises(RoleNotFoundError):
            await svc.assign_role(org, user, "nope")


class TestConcurrencyAndIsolation:
    @pytest.mark.asyncio
    async def test_stale_caller_version_conflict(self, session):
        """I22: caller-supplied version precondition → ConcurrencyConflictError."""
        svc = make_service(session)
        org, user = uuid4(), uuid4()
        await svc.create_membership(org, user, "manager")
        with pytest.raises(ConcurrencyConflictError) as exc:
            await svc.suspend(org, user, expected_version=99)
        assert exc.value.code == "CONCURRENCY_CONFLICT"
        assert (await svc._repository.get_by_user(org, user)).status == "active"  # type: ignore[attr-defined]
        # no event for the failed command
        assert [e["event_type"] for e in await outbox_rows(session)] == [ORG_MEMBER_CREATED]

    @pytest.mark.asyncio
    async def test_cross_org_suspend_not_found(self, session):
        """I23: cross-org lifecycle update → MEMBERSHIP_NOT_FOUND (404 semantics)."""
        svc = make_service(session)
        org_a, org_b, user = uuid4(), uuid4(), uuid4()
        await svc.create_membership(org_a, user, "manager")
        with pytest.raises(MembershipNotFoundError) as exc:
            await svc.suspend(org_b, user)
        assert exc.value.code == "MEMBERSHIP_NOT_FOUND"
        # untouched
        assert (await svc._repository.get_by_user(org_a, user)).status == "active"  # type: ignore[attr-defined]

    @pytest.mark.asyncio
    async def test_cross_org_assign_role_not_found(self, session):
        """I23: cross-org role assignment fails with not-found."""
        svc = make_service(session)
        org_a, org_b, user = uuid4(), uuid4(), uuid4()
        await svc.create_membership(org_a, user, "manager")
        with pytest.raises(MembershipNotFoundError):
            await svc.assign_role(org_b, user, "agent")
        assert (await svc._repository.get_by_user(org_a, user)).role_code == "manager"  # type: ignore[attr-defined]

    @pytest.mark.asyncio
    async def test_org_less_lifecycle_write_rejected(self, session):
        svc = make_service(session)
        with pytest.raises(MissingOrganizationError) as exc:
            await svc.suspend(None, uuid4())  # type: ignore[arg-type]
        assert exc.value.code == "MISSING_ORGANIZATION"

    @pytest.mark.asyncio
    async def test_events_carry_correlation_and_causation(self, session):
        """I4: correlation_id and causation_id survive into the outbox."""
        svc = make_service(session)
        org, user = uuid4(), uuid4()
        parent = await svc.create_membership(
            org, user, "manager", correlation_id="corr-abc", causation_id="cause-xyz"
        )
        events = await outbox_rows(session)
        assert len(events) == 1
        assert events[0]["payload"]["correlation_id"] == "corr-abc"
        assert events[0]["payload"]["causation_id"] == "cause-xyz"
        assert events[0]["metadata"]["correlation_id"] == "corr-abc"
        assert events[0]["metadata"]["causation_id"] == "cause-xyz"

        await svc.suspend(org, user, correlation_id="corr-abc", causation_id=str(parent.id))
        events = await outbox_rows(session)
        assert events[1]["payload"]["correlation_id"] == "corr-abc"
        assert events[1]["payload"]["causation_id"] == str(parent.id)
        # causation stays in sync with the membership write tx
        assert events[1]["aggregate_id"] == str(parent.id)


class TestTransactionBehavior:
    @pytest.mark.asyncio
    async def test_failed_transition_leaves_no_partial_state(self, session):
        """Failed command → no state change AND no orphan event."""
        svc = make_service(session)
        org, user = uuid4(), uuid4()
        await svc.create_membership(org, user, "manager")
        await svc.suspend(org, user)
        before = await outbox_rows(session)
        with pytest.raises(InvalidLifecycleTransitionError):
            await svc.suspend(org, user)  # suspended → suspend: invalid
        assert await outbox_rows(session) == before  # no event
        assert (await svc._repository.get_by_user(org, user)).status == "suspended"  # type: ignore[attr-defined]

    @pytest.mark.asyncio
    async def test_service_never_commits_internally(self, file_engine):
        """Service writes flush within the caller tx — no internal commit."""
        repo = SQLAlchemyOrganizationMembershipRepository(file_engine)
        svc = OrganizationMembershipService(file_engine, repo)
        async with file_engine.connect() as conn:
            tx = await conn.begin()
            s = AsyncSession(bind=conn, expire_on_commit=False)
            repo = SQLAlchemyOrganizationMembershipRepository(s)
            svc = OrganizationMembershipService(s, repo)
            org, user = uuid4(), uuid4()
            await svc.create_membership(org, user, "manager")
            await svc.suspend(org, user)
            # fresh connection → nothing visible (mutation + event uncommitted)
            async with file_engine.connect() as conn2:
                members = (
                    await conn2.execute(text("SELECT count(*) FROM organization_members"))
                ).scalar_one()
                outbox = (
                    await conn2.execute(text("SELECT count(*) FROM event_outbox"))
                ).scalar_one()
                assert members == 0
                assert outbox == 0
            await tx.rollback()
            await s.close()
        # after rollback nothing persists anywhere
        async with file_engine.connect() as conn3:
            assert (
                await conn3.execute(text("SELECT count(*) FROM organization_members"))
            ).scalar_one() == 0
            assert (
                await conn3.execute(text("SELECT count(*) FROM event_outbox"))
            ).scalar_one() == 0


class TestMembershipQueryService:
    @pytest.mark.asyncio
    async def test_is_active_member(self, session):
        svc = make_query_service(session)
        org, user = uuid4(), uuid4()
        await make_service(session).create_membership(org, user, "manager")
        assert await svc.is_active_member(org, user) is True
        assert await svc.is_active_member(org, uuid4()) is False
        assert await svc.is_active_member(uuid4(), user) is False  # org-scoped

    @pytest.mark.asyncio
    async def test_is_active_member_false_after_suspend(self, session):
        """I24: suspended members are not active candidates."""
        query = make_query_service(session)
        svc = make_service(session)
        org, user = uuid4(), uuid4()
        await svc.create_membership(org, user, "manager")
        await svc.suspend(org, user)
        assert await query.is_active_member(org, user) is False

    @pytest.mark.asyncio
    async def test_get_membership_port_dto(self, session):
        """Freeze §9.1: port DTO uses role_key naming (frozen B5 S1 contract)."""
        query = make_query_service(session)
        org, user = uuid4(), uuid4()
        await make_service(session).create_membership(org, user, "agent")
        m = await query.get_membership(org, user)
        assert m is not None
        assert m.organization_id == org
        assert m.user_id == user
        assert m.role_key == "agent"  # role_key, NOT role_code (ports.py seam)
        assert m.status == "active"
        assert m.version == 1
        assert await query.get_membership(uuid4(), user) is None  # org-scoped

    @pytest.mark.asyncio
    async def test_list_active_members_paginated(self, session):
        query = make_query_service(session)
        svc = make_service(session)
        org = uuid4()
        users = [uuid4() for _ in range(6)]
        for u in users:
            await svc.create_membership(org, u, "manager")
        await svc.suspend(org, users[-1])  # I24: suspended excluded from candidates
        all_members = await query.list_active_members(org)
        assert len(all_members) == 5
        assert users[-1] not in [r.user_id for r in all_members]
        page = await query.list_active_members(org, limit=2, offset=1)
        assert [r.user_id for r in page] == [r.user_id for r in all_members[1:3]]

    @pytest.mark.asyncio
    async def test_list_members_by_role(self, session):
        query = make_query_service(session)
        svc = make_service(session)
        org = uuid4()
        await svc.create_membership(org, uuid4(), "manager")
        agent = uuid4()
        await svc.create_membership(org, agent, "agent")
        await svc.create_membership(uuid4(), uuid4(), "agent")  # other org
        refs = await query.list_members_by_role(org, "agent")
        assert [r.user_id for r in refs] == [agent]
        assert refs[0].role_key == "agent"

    @pytest.mark.asyncio
    async def test_validate_member(self, session):
        query = make_query_service(session)
        svc = make_service(session)
        org = uuid4()
        manager = uuid4()
        await svc.create_membership(org, manager, "manager")
        suspended = uuid4()
        await svc.create_membership(org, suspended, "agent")
        await svc.suspend(org, suspended)

        ok = await query.validate_member(org, manager, role_keys={"manager"})
        assert ok.is_member and ok.is_active and ok.role_ok and ok.reasons == ()

        wrong_role = await query.validate_member(org, manager, role_keys={"agent"})
        assert wrong_role.is_member and wrong_role.is_active
        assert not wrong_role.role_ok
        assert wrong_role.reasons == ("role_mismatch",)

        inactive = await query.validate_member(org, suspended)
        assert inactive.is_member and not inactive.is_active
        assert inactive.role_ok  # no role requirement — activity is the gate
        assert inactive.reasons == ("not_active",)

        inactive_wrong_role = await query.validate_member(org, suspended, role_keys={"manager"})
        assert not inactive_wrong_role.role_ok
        assert set(inactive_wrong_role.reasons) == {"not_active", "role_mismatch"}

        stranger = await query.validate_member(org, uuid4())
        assert not stranger.is_member and not stranger.is_active and not stranger.role_ok

    @pytest.mark.asyncio
    async def test_validate_member_system_user_not_member(self, session):
        """I28: SYSTEM_USER_ID has no membership — validate_member → False."""
        query = make_query_service(session)
        org = uuid4()
        result = await query.validate_member(org, UUID(SYSTEM_USER_ID))
        assert not result.is_member
        assert not result.is_active
        assert await query.is_active_member(org, UUID(SYSTEM_USER_ID)) is False
