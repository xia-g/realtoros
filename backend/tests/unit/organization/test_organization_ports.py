"""Port contract tests — Organization Membership ports (OM.P0, ADR-054 §9.1/§9.2).

Verifies:
- canonical DTOs/Protocols live in backend.services.organization.ports;
- automation/ports.py re-exports the SAME objects (single source of truth, I27);
- runtime_checkable structural typing works with an in-memory fake;
- org-scope by construction (every method requires organization_id);
- system-actor policy (I28): validate_member(org, SYSTEM_USER_ID) → False contract
  via the port signature; SYSTEM_USER_ID constant pinned to config.
"""

from __future__ import annotations

from uuid import uuid4

import pytest

import backend.services.organization.ports as org_ports
import backend.services.automation.ports as auto_ports
from backend.services.organization.domain.models import SYSTEM_USER_ID
from backend.services.organization.ports import (
    MemberRef,
    Membership,
    OrganizationMembershipReader,
    RolePoolResolver,
    ValidationResult,
)


class TestCanonicalOwnership:
    def test_ports_owned_by_organization_not_automation(self):
        """OM owns the contracts; automation re-exports (freeze I27, §16)."""
        for name in (
            "MemberRef",
            "Membership",
            "ValidationResult",
            "OrganizationMembershipReader",
            "RolePoolResolver",
        ):
            org_obj = getattr(org_ports, name)
            auto_obj = getattr(auto_ports, name)
            assert org_obj is auto_obj, f"{name} duplicated across packages"

    def test_automation_ports_reexport_identical(self):
        """Re-export identity — no divergent copies of the automation contract."""
        assert auto_ports.OrganizationMembershipReader is OrganizationMembershipReader
        assert auto_ports.RolePoolResolver is RolePoolResolver
        assert auto_ports.MemberRef is MemberRef
        assert auto_ports.Membership is Membership
        assert auto_ports.ValidationResult is ValidationResult


class TestDtoContracts:
    def test_memberref_fields(self):
        ref = MemberRef(user_id=uuid4(), role_key="agent")
        assert ref.status == "active"
        assert ref.role_key == "agent"

    def test_membership_fields(self):
        m = Membership(organization_id=uuid4(), user_id=uuid4(), role_key="agent")
        assert m.status == "active"
        assert m.version == 1

    def test_validation_result_defaults(self):
        vr = ValidationResult(is_member=True, is_active=True, role_ok=True)
        assert vr.reasons == ()


class TestReaderContract:
    def test_protocol_is_runtime_checkable(self):
        """@runtime_checkable: structural typing suffices for in-memory providers."""
        assert isinstance(_InMemoryReader(), OrganizationMembershipReader)

    def test_org_scope_by_construction(self):
        """I23: every method requires organization_id as first arg — no global lookup."""
        import inspect

        sigs = inspect.signature(OrganizationMembershipReader.is_active_member)
        params = list(sigs.parameters)
        assert params[1] == "organization_id"
        sigs2 = inspect.signature(OrganizationMembershipReader.list_active_members)
        assert list(sigs2.parameters)[1] == "organization_id"
        sigs3 = inspect.signature(OrganizationMembershipReader.list_members_by_role)
        assert list(sigs3.parameters)[1] == "organization_id"
        sigs4 = inspect.signature(OrganizationMembershipReader.validate_member)
        assert list(sigs4.parameters)[1] == "organization_id"
        sigs5 = inspect.signature(OrganizationMembershipReader.get_membership)
        assert list(sigs5.parameters)[1] == "organization_id"

    def test_no_cache_no_pagination_defaults(self):
        """Freeze §9: no cache in v1; B4 pagination defaults."""
        import inspect

        sigs = inspect.signature(OrganizationMembershipReader.list_active_members)
        assert sigs.parameters["limit"].default == 100
        assert sigs.parameters["offset"].default == 0


class TestSystemActorPolicy:
    def test_system_user_id_pinned_to_config(self):
        """I28: domain constant matches config.SYSTEM_USER_ID."""
        from backend.config import Settings

        s = Settings(_env_file=None, SECRET_KEY="t", AI_CHATGPT_API_KEY="t")
        assert SYSTEM_USER_ID == s.SYSTEM_USER_ID

    def test_system_user_never_member_dto(self):
        """I28: no fake membership for SYSTEM_USER_ID — reader returns non-member."""
        import asyncio

        # Port contract: validate_member returns ValidationResult; a compliant
        # implementation MUST NOT fabricate a Membership for the system user.
        reader = _InMemoryReader()
        result = asyncio.run(reader.validate_member(uuid4(), SYSTEM_USER_ID))
        assert not result.is_member
        assert not result.is_active
        assert not result.role_ok


class TestRolePoolResolverContract:
    def test_protocol_is_runtime_checkable(self):
        assert isinstance(_InMemoryRolePool(), RolePoolResolver)

    def test_org_scope_by_construction(self):
        import inspect

        sigs = inspect.signature(RolePoolResolver.resolve_candidates)
        assert list(sigs.parameters)[1] == "organization_id"
        sigs2 = inspect.signature(RolePoolResolver.validate_role_eligibility)
        assert list(sigs2.parameters)[1] == "organization_id"

    def test_resolve_candidates_empty_is_contractual(self):
        """Freeze §5: empty list → caller falls back to system + audit + metric."""
        import asyncio

        pool = _InMemoryRolePool()
        assert asyncio.run(pool.resolve_candidates(uuid4(), "agent")) == []


# --------------------------------------------------------------------------- #
# In-memory providers (structural typing proofs)                             #
# --------------------------------------------------------------------------- #


class _InMemoryReader:
    """Minimal structural implementation of OrganizationMembershipReader."""

    async def is_active_member(self, organization_id, user_id) -> bool:
        return False

    async def get_membership(self, organization_id, user_id):
        return None

    async def list_active_members(self, organization_id, *, limit=100, offset=0):
        return []

    async def list_members_by_role(
        self, organization_id, role_key, *, statuses=("active",)
    ):
        return []

    async def validate_member(self, organization_id, user_id, role_keys=None):
        return ValidationResult(
            is_member=False, is_active=False, role_ok=False,
            reasons=("no_membership",),
        )


class _InMemoryRolePool:
    async def resolve_candidates(
        self, organization_id, role_key, *, exclude_user_ids=None
    ):
        return []

    async def validate_role_eligibility(self, organization_id, user_id, role_key) -> bool:
        return False
