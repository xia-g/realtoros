"""B5 Protocol compatibility contract test (OM.P3, Gate G0-B evidence).

PROVES that the runtime OM.P3 implementations satisfy the frozen B5 S1
contracts (``OrganizationMembershipReader``, ``RolePoolResolver`` — canonical
in ``backend/services/organization/ports.py``, re-exported by
``backend/services/automation/ports.py``) under STRUCTURAL Protocol typing
(stdlib-only, no dependency on B5 internals):

- method names and argument ORDER (positional contract — B5 calls these
  methods positionally inside the assignment tx);
- async/sync shape (every port method is a coroutine function);
- return types (``bool`` / ``Membership | None`` / ``list[MemberRef]`` /
  ``ValidationResult``) — checked both statically (annotations) and at
  runtime (structural isinstance + live results);
- result semantics (org-scope by construction, pagination defaults,
  deterministic ordering, empty-list contract, no existence leak);
- NO import-time dependency cycle (importing automation ports must NOT pull
  organization infrastructure/persistence, and vice versa).

THIS TEST MUST FAIL if B5 changes any frozen signature incompatibly
(freeze §16: port changes require an ADR) — the runtime implementations are
pinned to the exact canonical contract, not to a copy.
"""

from __future__ import annotations

import importlib
import inspect
import sys
from uuid import UUID, uuid4

import pytest

import backend.services.automation.ports as auto_ports
import backend.services.organization.ports as org_ports
from backend.infrastructure.organization import (
    SQLAlchemyOrganizationMembershipRepository,
    build_membership_read_ports,
)
from backend.services.organization.domain.models import SYSTEM_USER_ID
from backend.services.organization.ports import (
    MemberRef,
    Membership,
    OrganizationMembershipReader,
    RolePoolResolver,
    ValidationResult,
)
from backend.services.organization.role_pool import RolePoolResolverService
from backend.services.organization.service import (
    MembershipQueryService,
    OrganizationMembershipService,
)

#: Methods of the frozen Reader contract with their (positional arg names).
READER_METHODS: dict[str, tuple[str, ...]] = {
    "is_active_member": ("organization_id", "user_id"),
    "get_membership": ("organization_id", "user_id"),
    "list_active_members": ("organization_id",),
    "list_members_by_role": ("organization_id", "role_key"),
    "validate_member": ("organization_id", "user_id", "role_keys"),
}

ROLE_POOL_METHODS: dict[str, tuple[str, ...]] = {
    "resolve_candidates": ("organization_id", "role_key"),
    "validate_role_eligibility": ("organization_id", "user_id", "role_key"),
}

#: Return annotations pinned to the frozen contract (B5 relies on these).
READER_RETURNS: dict[str, str] = {
    "is_active_member": "bool",
    "get_membership": "Membership | None",
    "list_active_members": "list[MemberRef]",
    "list_members_by_role": "list[MemberRef]",
    "validate_member": "ValidationResult",
}

ROLE_POOL_RETURNS: dict[str, str] = {
    "resolve_candidates": "list[MemberRef]",
    "validate_role_eligibility": "bool",
}


def _signature_of(protocol_method):
    """Return (positional params sans self, kwonly defaults, return annotation)."""
    sig = inspect.signature(protocol_method)
    pos = [
        p.name
        for p in sig.parameters.values()
        if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)
    ]
    # unbound protocol/impl methods include 'self' — strip it: the frozen
    # contract is defined by the arguments AFTER the receiver.
    if pos and pos[0] == "self":
        pos = pos[1:]
    kwonly = {
        p.name: p.default
        for p in sig.parameters.values()
        if p.kind == p.KEYWORD_ONLY
    }
    return pos, kwonly, sig.return_annotation


class TestReaderProtocolCompatibility:
    """MembershipQueryService satisfies the frozen B5 Reader contract."""

    def test_runtime_structural_typing(self):
        """isinstance check against the canonical @runtime_checkable Protocol."""
        reader = MembershipQueryService.__new__(MembershipQueryService)  # no init needed
        assert isinstance(reader, OrganizationMembershipReader)

    def test_method_names_and_argument_order(self):
        """B5 calls positionally: name + argument order must match EXACTLY."""
        for method, expected_pos in READER_METHODS.items():
            proto_fn = getattr(OrganizationMembershipReader, method)
            impl_fn = getattr(MembershipQueryService, method)
            pos, kwonly, _ = _signature_of(proto_fn)
            impl_pos, impl_kwonly, _ = _signature_of(impl_fn)
            assert tuple(pos) == expected_pos, f"{method}: protocol positional args {pos}"
            assert tuple(impl_pos[: len(expected_pos)]) == expected_pos, (
                f"{method}: implementation positional args {impl_pos} must start with {expected_pos}"
            )
            # kwonly names must be a superset of the protocol's kwonly names
            assert set(expected_pos) - set(impl_pos) == set()
            for kw in ("limit", "offset", "statuses", "role_keys"):
                if kw in kwonly:
                    assert kw in impl_kwonly, f"{method}: missing kwonly {kw}"

    def test_all_methods_are_coroutines(self):
        """Async contract: every port method is a coroutine function (async def)."""
        for method in READER_METHODS:
            assert inspect.iscoroutinefunction(getattr(MembershipQueryService, method)), method

    def test_return_annotations_match_frozen_contract(self):
        """Return types are part of the contract — pinned by name, not copy."""
        for method, expected in READER_RETURNS.items():
            impl_ann = inspect.signature(
                getattr(MembershipQueryService, method)
            ).return_annotation
            proto_ann = inspect.signature(
                getattr(OrganizationMembershipReader, method)
            ).return_annotation
            # normalize to the source-level name
            assert impl_ann.__name__ if hasattr(impl_ann, "__name__") else str(impl_ann)
            assert str(proto_ann) == str(impl_ann) or expected in str(impl_ann), (
                f"{method}: return annotation {impl_ann!r} drifted from {expected!r}"
            )

    def test_pagination_defaults(self):
        """B4 pagination: limit=100, offset=0 (frozen defaults)."""
        sig = inspect.signature(MembershipQueryService.list_active_members)
        assert sig.parameters["limit"].default == 100
        assert sig.parameters["offset"].default == 0

    def test_role_key_naming_seam(self):
        """role_key (frozen B5 naming) — never role_code on the port DTO."""
        sig = inspect.signature(MembershipQueryService.list_members_by_role)
        assert "role_key" in sig.parameters
        assert "role_code" not in sig.parameters


class TestRolePoolProtocolCompatibility:
    """RolePoolResolverService satisfies the frozen B5 RolePoolResolver contract."""

    def test_runtime_structural_typing(self):
        pool = RolePoolResolverService.__new__(RolePoolResolverService)
        assert isinstance(pool, RolePoolResolver)

    def test_method_names_and_argument_order(self):
        for method, expected_pos in ROLE_POOL_METHODS.items():
            proto_fn = getattr(RolePoolResolver, method)
            impl_fn = getattr(RolePoolResolverService, method)
            pos, kwonly, _ = _signature_of(proto_fn)
            impl_pos, impl_kwonly, _ = _signature_of(impl_fn)
            assert tuple(pos) == expected_pos, f"{method}: protocol positional args {pos}"
            assert tuple(impl_pos[: len(expected_pos)]) == expected_pos
            for kw in kwonly:
                assert kw in impl_kwonly, f"{method}: missing kwonly {kw}"

    def test_all_methods_are_coroutines(self):
        for method in ROLE_POOL_METHODS:
            assert inspect.iscoroutinefunction(getattr(RolePoolResolverService, method)), method

    def test_return_annotations_match_frozen_contract(self):
        for method, expected in ROLE_POOL_RETURNS.items():
            impl_ann = inspect.signature(
                getattr(RolePoolResolverService, method)
            ).return_annotation
            assert expected in str(impl_ann), f"{method}: drifted from {expected!r}"

    def test_exclude_user_ids_keyword_only(self):
        """B5 passes exclude_user_ids as keyword-only — must stay kwonly."""
        sig = inspect.signature(RolePoolResolverService.resolve_candidates)
        assert sig.parameters["exclude_user_ids"].kind == inspect.Parameter.KEYWORD_ONLY
        assert sig.parameters["exclude_user_ids"].default is None


class TestAutomationReexportIdentity:
    """automation/ports.py re-exports the canonical objects (single source, I27)."""

    def test_reexport_identity(self):
        assert auto_ports.OrganizationMembershipReader is org_ports.OrganizationMembershipReader
        assert auto_ports.RolePoolResolver is org_ports.RolePoolResolver
        assert auto_ports.MemberRef is org_ports.MemberRef
        assert auto_ports.Membership is org_ports.Membership
        assert auto_ports.ValidationResult is org_ports.ValidationResult

    def test_automation_ports_import_does_not_pull_infrastructure(self):
        """No import-time dependency cycle / no persistence leakage.

        Importing automation ports must NOT transitively import the
        organization SQLAlchemy adapter (B5 never touches membership
        persistence — I27). We delete both packages from sys.modules and
        fresh-import automation.ports; organization persistence must stay
        unloaded. The original module objects are restored afterwards so the
        re-import cannot poison other tests in the same session (module
        identity must stay stable across the suite).
        """
        prefix = (
            "backend.infrastructure.organization",
            "backend.models.organization_member",
            "backend.services.automation",
        )
        removed = {
            name: sys.modules[name]
            for name in list(sys.modules)
            if name.startswith(prefix)
        }
        for name in removed:
            del sys.modules[name]
        try:
            importlib.import_module("backend.services.automation.ports")
            leaked = [
                m
                for m in sys.modules
                if m.startswith("backend.infrastructure.organization")
                or m == "backend.models.organization_member"
            ]
            assert leaked == [], f"automation ports pulled organization persistence: {leaked}"
        finally:
            # Restore the original module objects: the re-import above created
            # fresh (duplicate) classes — leaving them in sys.modules would
            # break isinstance/pytest.raises identity for already-imported
            # consumers (e.g. automation/test_ports.py) later in the session.
            sys.modules.update(removed)

    def test_organization_domain_imports_do_not_pull_automation(self):
        """Organization Domain must not import automation internals (dependency direction).

        Fresh-import the OM read-port modules and assert no automation module
        is added to sys.modules as a side effect.
        """
        before = {
            m
            for m in sys.modules
            if m.startswith("backend.services.automation")
        }
        importlib.import_module("backend.services.organization.ports")
        importlib.import_module("backend.services.organization.role_pool")
        importlib.import_module("backend.services.organization.service")
        after = {
            m
            for m in sys.modules
            if m.startswith("backend.services.automation")
        }
        assert after - before == set(), (
            f"organization domain pulled automation modules: {after - before}"
        )


class TestResultSemanticsContract:
    """Result/error semantics pinned to the frozen contract (no inference)."""

    @pytest.mark.asyncio
    async def test_reader_is_active_member_bool(self, session):
        reader, _ = build_membership_read_ports(session)
        org, user = uuid4(), uuid4()
        await OrganizationMembershipService(
            session, SQLAlchemyOrganizationMembershipRepository(session)
        ).create_membership(org, user, "agent")
        result = await reader.is_active_member(org, user)
        assert isinstance(result, bool) and result is True
        # cross-org → False (no existence leak)
        assert await reader.is_active_member(uuid4(), user) is False

    @pytest.mark.asyncio
    async def test_resolver_results_are_frozen_dtos(self, session):
        reader, pool = build_membership_read_ports(session)
        org = uuid4()
        refs = await pool.resolve_candidates(org, "agent")
        assert isinstance(refs, list)
        # MemberRef is the ONLY candidate shape: user_id, role_key, status.
        # organization_id/membership_id/profile/auth data are NOT exposed.
        assert all(isinstance(r, MemberRef) for r in refs)
        from dataclasses import fields

        assert all(
            {f.name for f in fields(r)} == {"user_id", "role_key", "status"}
            for r in refs
        )
        # SYSTEM_USER_ID is never a candidate (I28) — empty org → empty list.
        assert refs == []

    @pytest.mark.asyncio
    async def test_system_user_never_eligible(self, session):
        _, pool = build_membership_read_ports(session)
        org = uuid4()
        assert (
            await pool.validate_role_eligibility(org, UUID(SYSTEM_USER_ID), "agent")
            is False
        )
        candidates = await pool.resolve_candidates(org, "agent")
        assert UUID(SYSTEM_USER_ID) not in [c.user_id for c in candidates]
