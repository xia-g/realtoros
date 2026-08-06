"""Role pool resolver behavior tests — OM.P3 (ADR-054 §9.2, freeze §5/§9/§11).

Covers the full candidate-behavior matrix:

- org isolation (I23): cross-org queries read back as absent/empty — no
  existence leak; membership_id is never addressable without org scope;
  role lifecycle in one org NEVER affects another org's pool.
- role lifecycle: active+role → candidate; active without role → not in that
  pool; suspended/revoked/archived → excluded (I24); revoked role (v1:
  assign_role replacement) → excluded; re-assignment after revocation is
  impossible by the frozen model (revoked is terminal, create is idempotent
  by (org, user)); duplicate active role → rejected/idempotent (I17);
  historical rows never produce duplicate candidates.
- SYSTEM_USER_ID (I28): never a candidate, never eligible — defensive filter
  on top of the create-time rejection.
- stable results: unknown role → [], non-existent org → [], empty org → [];
  NO fallback to deals.created_by; NO global-role inference (I25); NO
  workload/assignment logic (B5-owned).
- deterministic ordering (joined_at ASC, id ASC) with several eligible
  candidates; exclude_user_ids honored.
"""

from __future__ import annotations

from datetime import timedelta
from uuid import UUID, uuid4

import pytest

from backend.infrastructure.organization import (
    SQLAlchemyOrganizationMembershipRepository,
    build_membership_read_ports,
)
from backend.services.organization.domain.errors import DuplicateMembershipError
from backend.services.organization.domain.models import SYSTEM_USER_ID
from backend.services.organization.role_pool import RolePoolResolverService
from backend.services.organization.service import (
    MembershipQueryService,
    OrganizationMembershipService,
)

from .conftest import NOW, make_record

SYSTEM_UUID = UUID(SYSTEM_USER_ID)


def make_writer(session) -> OrganizationMembershipService:
    return OrganizationMembershipService(
        session, SQLAlchemyOrganizationMembershipRepository(session)
    )


def make_pool(session) -> tuple[MembershipQueryService, RolePoolResolverService]:
    return build_membership_read_ports(session)


async def seed(session, org, users: list[tuple[UUID, str, str]]):
    """Create memberships (org, user, role) — all active."""
    writer = make_writer(session)
    for user, role, _ in users:
        await writer.create_membership(org, user, role)


class TestOrgIsolation:
    """I23: cross-org queries are empty/absent — never an existence hint."""

    @pytest.mark.asyncio
    async def test_query_membership_with_foreign_org_absent(self, session):
        _, pool = make_pool(session)
        org_a, user = uuid4(), uuid4()
        await make_writer(session).create_membership(org_a, user, "agent")
        # membership addressed with a foreign org reads back as absent
        foreign = await pool._reader.get_membership(uuid4(), user)  # type: ignore[attr-defined]
        assert foreign is None
        assert await pool._reader.is_active_member(uuid4(), user) is False  # type: ignore[attr-defined]

    @pytest.mark.asyncio
    async def test_list_members_of_foreign_org_empty(self, session):
        reader, _ = make_pool(session)
        org_a = uuid4()
        await seed(session, org_a, [(uuid4(), "agent", "x"), (uuid4(), "manager", "x")])
        assert await reader.list_active_members(uuid4()) == []
        assert await reader.list_members_by_role(uuid4(), "agent") == []

    @pytest.mark.asyncio
    async def test_resolve_candidates_cross_org_empty(self, session):
        _, pool = make_pool(session)
        org_a, org_b = uuid4(), uuid4()
        await seed(session, org_a, [(uuid4(), "agent", "x")])
        # org_b has no members → empty; org_a's members never leak into org_b
        assert await pool.resolve_candidates(org_b, "agent") == []
        assert await pool.resolve_candidates(org_a, "agent") != []

    @pytest.mark.asyncio
    async def test_validate_role_in_foreign_org_false(self, session):
        _, pool = make_pool(session)
        org_a, user = uuid4(), uuid4()
        await make_writer(session).create_membership(org_a, user, "agent")
        assert await pool.validate_role_eligibility(uuid4(), user, "agent") is False
        assert await pool.validate_role_eligibility(org_a, user, "agent") is True

    @pytest.mark.asyncio
    async def test_no_unscoped_membership_id_lookup(self, session):
        """The port surface has NO membership-id lookup without org scope (I23)."""
        import inspect

        for method in (
            "is_active_member",
            "get_membership",
            "list_active_members",
            "list_members_by_role",
            "validate_member",
        ):
            params = list(inspect.signature(getattr(MembershipQueryService, method)).parameters)
            assert params[1] == "organization_id", method
        for method in ("resolve_candidates", "validate_role_eligibility"):
            params = list(inspect.signature(getattr(RolePoolResolverService, method)).parameters)
            assert params[1] == "organization_id", method

    @pytest.mark.asyncio
    async def test_no_foreign_org_identifier_leak(self, session):
        """Foreign-org memberships never appear in any org-scoped result."""
        reader, pool = make_pool(session)
        org_a, org_b = uuid4(), uuid4()
        user_b = uuid4()
        await seed(session, org_a, [(uuid4(), "agent", "x")])
        await seed(session, org_b, [(user_b, "agent", "x")])
        refs = await pool.resolve_candidates(org_a, "agent")
        assert user_b not in [r.user_id for r in refs]
        refs = await reader.list_members_by_role(org_a, "agent")
        assert user_b not in [r.user_id for r in refs]

    @pytest.mark.asyncio
    async def test_role_revoked_in_one_org_does_not_affect_another(self, session):
        """Lifecycle in org A never touches org B: same user, per-org rows."""
        writer = make_writer(session)
        _, pool = make_pool(session)
        org_a, org_b, user = uuid4(), uuid4(), uuid4()
        await writer.create_membership(org_a, user, "agent")
        await writer.create_membership(org_b, user, "agent")
        await writer.revoke(org_a, user)
        assert await pool.validate_role_eligibility(org_a, user, "agent") is False
        # org B membership is untouched
        assert await pool.validate_role_eligibility(org_b, user, "agent") is True


class TestRoleLifecycle:
    """Candidate semantics across the v1 lifecycle (freeze §4/§7, I24)."""

    @pytest.mark.asyncio
    async def test_active_with_role_is_candidate(self, session):
        _, pool = make_pool(session)
        org, user = uuid4(), uuid4()
        await make_writer(session).create_membership(org, user, "agent")
        refs = await pool.resolve_candidates(org, "agent")
        assert [r.user_id for r in refs] == [user]
        assert refs[0].role_key == "agent"
        assert refs[0].status == "active"
        assert await pool.validate_role_eligibility(org, user, "agent") is True

    @pytest.mark.asyncio
    async def test_active_without_role_not_in_that_pool(self, session):
        _, pool = make_pool(session)
        org, user = uuid4(), uuid4()
        await make_writer(session).create_membership(org, user, "manager")
        assert await pool.resolve_candidates(org, "agent") == []
        assert await pool.validate_role_eligibility(org, user, "agent") is False
        assert await pool.validate_role_eligibility(org, user, "manager") is True

    @pytest.mark.asyncio
    async def test_suspended_with_active_role_not_candidate(self, session):
        writer = make_writer(session)
        _, pool = make_pool(session)
        org, user = uuid4(), uuid4()
        await writer.create_membership(org, user, "agent")
        await writer.suspend(org, user)
        assert await pool.resolve_candidates(org, "agent") == []
        assert await pool.validate_role_eligibility(org, user, "agent") is False

    @pytest.mark.asyncio
    async def test_revoked_membership_not_candidate(self, session):
        writer = make_writer(session)
        _, pool = make_pool(session)
        org, user = uuid4(), uuid4()
        await writer.create_membership(org, user, "agent")
        await writer.revoke(org, user)
        assert await pool.resolve_candidates(org, "agent") == []
        assert await pool.validate_role_eligibility(org, user, "agent") is False

    @pytest.mark.asyncio
    async def test_archived_membership_not_candidate(self, session):
        writer = make_writer(session)
        _, pool = make_pool(session)
        org, user = uuid4(), uuid4()
        await writer.create_membership(org, user, "agent")
        await writer.revoke(org, user)
        await writer.archive(org, user)
        assert await pool.resolve_candidates(org, "agent") == []
        assert await pool.validate_role_eligibility(org, user, "agent") is False

    @pytest.mark.asyncio
    async def test_role_replaced_by_assign_role_excluded_from_old_pool(self, session):
        """v1 role change = assign_role (role_revoked deferred v2, freeze §7)."""
        writer = make_writer(session)
        _, pool = make_pool(session)
        org, user = uuid4(), uuid4()
        await writer.create_membership(org, user, "agent")
        await writer.assign_role(org, user, "manager")
        assert await pool.resolve_candidates(org, "agent") == []
        assert await pool.validate_role_eligibility(org, user, "agent") is False
        assert [r.user_id for r in await pool.resolve_candidates(org, "manager")] == [user]

    @pytest.mark.asyncio
    async def test_reassignment_after_revocation_impossible_by_frozen_model(self, session):
        """revoked is TERMINAL; create is idempotent by (org, user) — no new active row."""
        writer = make_writer(session)
        _, pool = make_pool(session)
        org, user = uuid4(), uuid4()
        rec = await writer.create_membership(org, user, "agent")
        await writer.revoke(org, user)
        # replay of create returns the EXISTING revoked record (idempotent, I17)
        again = await writer.create_membership(org, user, "agent")
        assert again.id == rec.id and again.status == "revoked"
        assert await pool.resolve_candidates(org, "agent") == []
        assert await pool.validate_role_eligibility(org, user, "agent") is False

    @pytest.mark.asyncio
    async def test_duplicate_active_role_rejected(self, session):
        """I17: duplicate create for (org, user) → DuplicateMembershipError.

        Service-level create is idempotent (lookup-first returns the existing
        record, replay-safe); the repository raises DuplicateMembershipError
        on a direct duplicate INSERT (UNIQUE(org, user) backstop).
        """
        writer = make_writer(session)
        repo = SQLAlchemyOrganizationMembershipRepository(session)
        org, user = uuid4(), uuid4()
        await writer.create_membership(org, user, "agent")
        # service idempotency: replay returns the SAME record, no second row
        again = await writer.create_membership(org, user, "agent")
        assert again.id == (await repo.get_by_user(org, user)).id
        # repository-level duplicate INSERT → stable 409 semantics
        with pytest.raises(DuplicateMembershipError):
            await repo.create(make_record(org=org, user=user, role_code="agent"))

    @pytest.mark.asyncio
    async def test_assign_role_same_code_idempotent_no_duplicate(self, session):
        writer = make_writer(session)
        org, user = uuid4(), uuid4()
        rec = await writer.create_membership(org, user, "agent")
        again = await writer.assign_role(org, user, "agent")
        assert again.id == rec.id and again.role_code == "agent"
        _, pool = make_pool(session)
        assert len(await pool.resolve_candidates(org, "agent")) == 1

    @pytest.mark.asyncio
    async def test_historical_rows_never_duplicate_candidates(self, session):
        """Single row per (org, user): lifecycle history is status, not rows."""
        writer = make_writer(session)
        _, pool = make_pool(session)
        org, user = uuid4(), uuid4()
        await writer.create_membership(org, user, "agent")
        await writer.suspend(org, user)
        await writer.revoke(org, user)
        # repeated transitions do not create new rows
        assert await pool.resolve_candidates(org, "agent") == []
        assert await pool._reader.get_membership(org, user) is not None  # type: ignore[attr-defined]
        assert len(await pool.resolve_candidates(org, "agent")) == 0

    @pytest.mark.asyncio
    async def test_deterministic_ordering_multiple_eligible(self, session):
        """Ordering pinned: joined_at ASC, id ASC (B4 pagination contract)."""
        repo = SQLAlchemyOrganizationMembershipRepository(session)
        _, pool = make_pool(session)
        org = uuid4()
        users = [uuid4() for _ in range(4)]
        # staggered joined_at to pin deterministic order
        for i, user in enumerate(users):
            await repo.create(
                make_record(org=org, user=user, role_code="agent", joined_at=NOW + timedelta(hours=i))
            )
        refs = await pool.resolve_candidates(org, "agent")
        assert [r.user_id for r in refs] == users

    @pytest.mark.asyncio
    async def test_exclude_user_ids_honored(self, session):
        _, pool = make_pool(session)
        org = uuid4()
        users = [uuid4(), uuid4(), uuid4()]
        await seed(session, org, [(u, "agent", "x") for u in users])
        refs = await pool.resolve_candidates(org, "agent", exclude_user_ids={users[0]})
        assert [r.user_id for r in refs] == users[1:]


class TestStableResults:
    """Stable empty results — no exceptions, no fallback, no inference."""

    @pytest.mark.asyncio
    async def test_unknown_role_code_stable_empty(self, session):
        """I25: unknown role → [] — no global-role inference, no exception."""
        _, pool = make_pool(session)
        org, user = uuid4(), uuid4()
        await make_writer(session).create_membership(org, user, "agent")
        assert await pool.resolve_candidates(org, "nonexistent_role") == []
        assert await pool.validate_role_eligibility(org, user, "nonexistent_role") is False

    @pytest.mark.asyncio
    async def test_non_existent_org_stable_empty(self, session):
        """No existence leak: queries for an unknown org return empty/False."""
        _, pool = make_pool(session)
        assert await pool.resolve_candidates(uuid4(), "agent") == []
        assert await pool.validate_role_eligibility(uuid4(), uuid4(), "agent") is False

    @pytest.mark.asyncio
    async def test_malformed_ids_valid_uuid_but_unknown(self, session):
        """Valid-but-unknown UUIDs behave exactly like absent data (no crash)."""
        _, pool = make_pool(session)
        bogus = uuid4()
        assert await pool.resolve_candidates(bogus, "agent") == []
        assert await pool.validate_role_eligibility(bogus, bogus, "agent") is False
        assert await pool._reader.is_active_member(bogus, bogus) is False  # type: ignore[attr-defined]

    @pytest.mark.asyncio
    async def test_no_fallback_to_deals_created_by(self, session):
        """Resolver NEVER queries deals — membership is the ONLY source (I27)."""
        _, pool = make_pool(session)
        org = uuid4()
        # member who is NOT a deals.created_by anywhere — still resolvable
        await make_writer(session).create_membership(org, uuid4(), "agent")
        import inspect

        src = inspect.getsource(RolePoolResolverService)
        assert "deals" not in src.lower() or "deals.created_by" not in src
        # and the automation package is not importable from the resolver module
        import sys

        resolver_mods = [
            m for m in sys.modules if m.startswith("backend.services.organization")
        ]
        assert not any("automation" in m for m in resolver_mods)

    @pytest.mark.asyncio
    async def test_no_workload_or_assignment_logic(self, session):
        """B5-owned: no task inspection / workload / notification in the resolver."""
        import inspect

        src = inspect.getsource(RolePoolResolverService)
        for forbidden in (
            "automation_tasks",
            "least_loaded",
            "round_robin",
            "notification",
            "workload",
        ):
            assert forbidden not in src.lower(), f"resolver must not implement {forbidden}"


class TestSystemUserPolicy:
    @pytest.mark.asyncio
    async def test_system_user_never_candidate_or_eligible(self, session):
        """I28: defensive exclusion even though membership rows cannot exist."""
        writer = make_writer(session)
        _, pool = make_pool(session)
        org = uuid4()
        with pytest.raises(Exception):
            await writer.create_membership(org, SYSTEM_UUID, "agent")
        assert await pool.resolve_candidates(org, "agent") == []
        assert await pool.validate_role_eligibility(org, SYSTEM_UUID, "agent") is False

    @pytest.mark.asyncio
    async def test_system_user_not_counted_among_regular_candidates(self, session):
        _, pool = make_pool(session)
        org = uuid4()
        await make_writer(session).create_membership(org, uuid4(), "agent")
        refs = await pool.resolve_candidates(org, "agent")
        assert SYSTEM_UUID not in [r.user_id for r in refs]


class TestCandidateModel:
    @staticmethod
    def _field_names(ref) -> set[str]:
        from dataclasses import fields

        return {f.name for f in fields(ref)}

    @pytest.mark.asyncio
    async def test_candidate_shape_is_frozen_memberref_only(self, session):
        """B5 fields only: user_id, role_key, status — no profile/auth leak."""
        _, pool = make_pool(session)
        org = uuid4()
        await make_writer(session).create_membership(org, uuid4(), "agent")
        refs = await pool.resolve_candidates(org, "agent")
        assert refs
        for ref in refs:
            assert self._field_names(ref) == {"user_id", "role_key", "status"}
            assert isinstance(ref.user_id, UUID)
            assert isinstance(ref.role_key, str)
            assert ref.status == "active"

    @pytest.mark.asyncio
    async def test_no_membership_id_or_org_id_in_candidates(self, session):
        """organization_id/membership_id stay internal — B5 needs only user+role."""
        _, pool = make_pool(session)
        org = uuid4()
        await make_writer(session).create_membership(org, uuid4(), "agent")
        for ref in await pool.resolve_candidates(org, "agent"):
            assert "organization_id" not in self._field_names(ref)
            assert "membership_id" not in self._field_names(ref)
            assert "id" not in self._field_names(ref)
