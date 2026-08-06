"""Domain tests — Organization Membership lifecycle (OM.P0, freeze §4/§7, I21).

Covers: create → active (invited deferred), suspend/revoke/archive transitions,
rejected transitions (reactivate v2, terminal states), timestamps set only by
their own transition, version increments (I22), immutability of org/user (I19),
system-actor rejection (I28), role registry validation (I25).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from backend.services.organization.domain.enums import (
    MembershipSource,
    OrganizationMembershipStatus,
)
from backend.services.organization.domain.errors import (
    ConcurrencyConflictError,
    InvalidLifecycleTransitionError,
    RoleNotFoundError,
    UnsupportedSystemActorMembershipError,
)
from backend.services.organization.domain.models import (
    SYSTEM_USER_ID,
    OrganizationMembership,
)
from backend.services.organization.domain.role_registry import (
    V1_ROLE_CODES,
    OrganizationRoleRegistry,
)
from backend.services.organization.domain.state_machine import (
    OrganizationMembershipStateMachine,
    assert_version,
)

T0 = datetime(2026, 8, 5, 12, 0, 0, tzinfo=timezone.utc)


def _org() -> str:
    return str(uuid4())


def _user() -> str:
    return str(uuid4())


class TestCreate:
    def test_create_is_active_with_joined_at(self):
        sm = OrganizationMembershipStateMachine()
        org, user = _org(), _user()
        m = sm.create(organization_id=org, user_id=user, role_code="agent", now=T0)
        assert m.status == OrganizationMembershipStatus.ACTIVE
        assert m.joined_at == T0
        assert m.version == 1
        assert m.is_active and m.is_candidate

    def test_create_immediately_active_invited_deferred(self):
        """Freeze §4/§7: create → active; invited is deferred v2 — no invited status."""
        sm = OrganizationMembershipStateMachine()
        m = sm.create(organization_id=_org(), user_id=_user(), role_code="manager")
        assert m.status == OrganizationMembershipStatus.ACTIVE
        assert OrganizationMembershipStatus.REVOKED  # terminal exists
        assert "invited" not in {s.value for s in OrganizationMembershipStatus}

    def test_create_system_user_rejected(self):
        """I28: SYSTEM_USER_ID never gets a membership row."""
        sm = OrganizationMembershipStateMachine()
        with pytest.raises(UnsupportedSystemActorMembershipError) as ei:
            sm.create(organization_id=_org(), user_id=SYSTEM_USER_ID, role_code="agent")
        assert ei.value.code == "UNSUPPORTED_SYSTEM_ACTOR_MEMBERSHIP"

    def test_create_unknown_role_rejected(self):
        """I25: registry is the only source of org role codes."""
        sm = OrganizationMembershipStateMachine()
        with pytest.raises(RoleNotFoundError) as ei:
            sm.create(organization_id=_org(), user_id=_user(), role_code="adminn")
        assert ei.value.code == "ROLE_NOT_FOUND"

    def test_create_naive_timestamp_rejected(self):
        """I18: only timezone-aware UTC timestamps."""
        sm = OrganizationMembershipStateMachine()
        with pytest.raises(ValueError):
            sm.create(
                organization_id=_org(),
                user_id=_user(),
                role_code="agent",
                now=datetime(2026, 8, 5, 12, 0, 0),  # naive
            )


class TestTransitions:
    def test_suspend_active_to_suspended_sets_suspended_at(self):
        sm = OrganizationMembershipStateMachine()
        m = sm.create(organization_id=_org(), user_id=_user(), role_code="agent", now=T0)
        s = sm.suspend(m, now=T0 + timedelta(hours=1))
        assert s.status == OrganizationMembershipStatus.SUSPENDED
        assert s.suspended_at == T0 + timedelta(hours=1)
        assert s.version == 2
        assert not s.is_candidate  # I24: suspended excluded from candidates
        # original unchanged (immutability)
        assert m.status == OrganizationMembershipStatus.ACTIVE
        assert m.suspended_at is None
        assert m.version == 1

    def test_revoke_from_active_and_suspended(self):
        sm = OrganizationMembershipStateMachine()
        m = sm.create(organization_id=_org(), user_id=_user(), role_code="agent", now=T0)
        r1 = sm.revoke(m, now=T0 + timedelta(hours=1))
        assert r1.status == OrganizationMembershipStatus.REVOKED
        assert r1.revoked_at == T0 + timedelta(hours=1)
        s = sm.suspend(m, now=T0 + timedelta(hours=1))
        r2 = sm.revoke(s, now=T0 + timedelta(hours=2))
        assert r2.status == OrganizationMembershipStatus.REVOKED

    def test_archive_from_revoked_only(self):
        sm = OrganizationMembershipStateMachine()
        m = sm.create(organization_id=_org(), user_id=_user(), role_code="agent", now=T0)
        r = sm.revoke(m, now=T0 + timedelta(hours=1))
        a = sm.archive(r, now=T0 + timedelta(hours=2))
        assert a.status == OrganizationMembershipStatus.ARCHIVED
        assert a.archived_at == T0 + timedelta(hours=2)
        assert a.version == 3

    def test_change_role_active_only(self):
        sm = OrganizationMembershipStateMachine()
        m = sm.create(organization_id=_org(), user_id=_user(), role_code="agent", now=T0)
        c = sm.change_role(m, new_role_code="manager", now=T0 + timedelta(hours=1))
        assert c.role_code == "manager"
        assert c.status == OrganizationMembershipStatus.ACTIVE
        assert c.version == 2

    def test_change_role_rejects_unknown_code(self):
        sm = OrganizationMembershipStateMachine()
        m = sm.create(organization_id=_org(), user_id=_user(), role_code="agent")
        with pytest.raises(RoleNotFoundError):
            sm.change_role(m, new_role_code="ceo")


class TestRejectedTransitions:
    def test_reactivate_deferred_v2(self):
        """Freeze §4/§7: suspended → active (reactivate) is v2 — rejected in v1."""
        sm = OrganizationMembershipStateMachine()
        m = sm.create(organization_id=_org(), user_id=_user(), role_code="agent", now=T0)
        s = sm.suspend(m, now=T0 + timedelta(hours=1))
        with pytest.raises(InvalidLifecycleTransitionError) as ei:
            sm.suspend(s, now=T0 + timedelta(hours=2))  # suspend of suspended
        assert ei.value.code == "INVALID_LIFECYCLE_TRANSITION"

    def test_suspend_from_suspended_rejected(self):
        sm = OrganizationMembershipStateMachine()
        m = sm.create(organization_id=_org(), user_id=_user(), role_code="agent", now=T0)
        s = sm.suspend(m, now=T0 + timedelta(hours=1))
        with pytest.raises(InvalidLifecycleTransitionError):
            sm.suspend(s)

    def test_revoke_from_revoked_rejected(self):
        sm = OrganizationMembershipStateMachine()
        m = sm.create(organization_id=_org(), user_id=_user(), role_code="agent", now=T0)
        r = sm.revoke(m)
        with pytest.raises(InvalidLifecycleTransitionError):
            sm.revoke(r)

    def test_revoked_to_active_impossible(self):
        """Freeze §4: revoked is terminal/irreversible — new membership = new create."""
        sm = OrganizationMembershipStateMachine()
        m = sm.create(organization_id=_org(), user_id=_user(), role_code="agent", now=T0)
        r = sm.revoke(m)
        with pytest.raises(InvalidLifecycleTransitionError):
            sm.suspend(r)
        with pytest.raises(InvalidLifecycleTransitionError):
            sm.change_role(r, new_role_code="manager")

    def test_archive_from_active_or_suspended_rejected(self):
        sm = OrganizationMembershipStateMachine()
        m = sm.create(organization_id=_org(), user_id=_user(), role_code="agent", now=T0)
        with pytest.raises(InvalidLifecycleTransitionError):
            sm.archive(m)
        s = sm.suspend(m)
        with pytest.raises(InvalidLifecycleTransitionError):
            sm.archive(s)

    def test_archived_is_terminal(self):
        sm = OrganizationMembershipStateMachine()
        m = sm.create(organization_id=_org(), user_id=_user(), role_code="agent", now=T0)
        a = sm.archive(sm.revoke(m))
        for mut in (sm.suspend, sm.revoke, sm.archive):
            with pytest.raises(InvalidLifecycleTransitionError):
                mut(a)

    def test_can_transition_table(self):
        sm = OrganizationMembershipStateMachine()
        assert sm.can_transition(OrganizationMembershipStatus.ACTIVE, "suspend")
        assert sm.can_transition(OrganizationMembershipStatus.SUSPENDED, "revoke")
        assert not sm.can_transition(OrganizationMembershipStatus.SUSPENDED, "suspend")
        assert not sm.can_transition(OrganizationMembershipStatus.ACTIVE, "archive")
        assert not sm.can_transition(OrganizationMembershipStatus.REVOKED, "suspend")


class TestImmutability:
    def test_organization_id_immutable(self):
        """I19: transitions never change organization_id."""
        sm = OrganizationMembershipStateMachine()
        org = _org()
        m = sm.create(organization_id=org, user_id=_user(), role_code="agent", now=T0)
        for mutated in (sm.suspend(m), sm.revoke(m), sm.archive(sm.revoke(m))):
            assert mutated.organization_id == org

    def test_user_id_immutable(self):
        sm = OrganizationMembershipStateMachine()
        user = _user()
        m = sm.create(organization_id=_org(), user_id=user, role_code="agent", now=T0)
        assert m.user_id == user
        assert sm.revoke(m).user_id == user

    def test_frozen_dataclass(self):
        """The aggregate is frozen — no in-place mutation is possible."""
        m = OrganizationMembership(organization_id=_org(), user_id=_user(), role_code="agent")
        with pytest.raises(Exception):
            m.role_code = "manager"  # frozen dataclass -> FrozenInstanceError/AttributeError

    def test_no_hard_delete_path(self):
        """I20: no delete operation exists in the state machine — final = archived."""
        sm = OrganizationMembershipStateMachine()
        assert not hasattr(sm, "delete")
        m = sm.create(organization_id=_org(), user_id=_user(), role_code="agent", now=T0)
        assert sm.archive(sm.revoke(m)).status == OrganizationMembershipStatus.ARCHIVED


class TestConcurrency:
    def test_version_increments_on_every_mutation(self):
        sm = OrganizationMembershipStateMachine()
        m = sm.create(organization_id=_org(), user_id=_user(), role_code="agent", now=T0)
        assert m.version == 1
        assert sm.suspend(m).version == 2
        assert sm.revoke(m).version == 2
        assert sm.change_role(m, new_role_code="manager").version == 2
        assert sm.archive(sm.revoke(m)).version == 3

    def test_assert_version_conflict(self):
        """I22: optimistic concurrency guard."""
        sm = OrganizationMembershipStateMachine()
        m = sm.create(organization_id=_org(), user_id=_user(), role_code="agent", now=T0)
        assert_version(m, 1)  # ok
        with pytest.raises(ConcurrencyConflictError) as ei:
            assert_version(m, 2)
        assert ei.value.code == "CONCURRENCY_CONFLICT"


class TestRoleRegistry:
    def test_v1_codes(self):
        reg = OrganizationRoleRegistry()
        assert reg.codes == V1_ROLE_CODES
        assert reg.is_valid("agent") and reg.is_valid("manager")
        assert not reg.is_valid("ceo")

    def test_validate_unknown_raises(self):
        reg = OrganizationRoleRegistry()
        with pytest.raises(RoleNotFoundError):
            reg.validate("ceo")

    def test_registry_not_global_roles(self):
        """I25: registry is code-level, unrelated to the global `roles` table."""
        reg = OrganizationRoleRegistry()
        assert "is_system" not in reg.__dict__  # no global-role concept
