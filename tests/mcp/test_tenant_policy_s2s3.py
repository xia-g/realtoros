"""Phase 4H S2/S3 — resource ownership + per-tool authorization tests.

Covers, with no database and no document writes:

* S2 pure resolution: ``resolve_revision_owner`` (metadata candidate,
  document-intake candidate, agreement, conflict -> CONFLICT, none/invalid).
* S2 SQL adapter logic exercised through a fake async session: deal ownership
  (invalid/missing/NULL/foreign/own) and revision ownership (conflict,
  no candidate, missing profile, own).
* S3: ``role_allows_mutation`` is exactly ``admin``.
* Classification invariants: every callable registry name is in exactly one
  of TENANT_SCOPED_TOOLS / MUTATING_TOOLS / GLOBAL_READ_TOOLS.
* Phase 4I fail-closed classification: an unclassified registered callable and
  an undeclared alias both answer -32601 without being invoked, and
  ``resolve_document_owner`` resolves ALL ``document_intake`` rows for a
  source document (differing/NULL/unparseable owners -> denied).
* Dispatch through the real router with ``FakePolicy`` overrides:
  deal tools (own -> 200, foreign/missing/NULL -> -32004, params
  ``organization_id`` cannot change the outcome), knowledge_revision,
  aliases (global only, policy never consulted), mutating tools (role matrix),
  error hygiene and global reads.

Isolation: mounts only the MCP router on a minimal FastAPI app, overrides
``get_membership_repository`` (in-memory fake) and ``get_mcp_policy`` (fake
policy), and swaps stub callables into ``MCP_TOOL_REGISTRY`` (restored after
each test). No production DB, no docs/backlog.json writes.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import datetime, timezone
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import backend.api.routes.mcp as mcp_route
import backend.api.routes.mcp_tools_bridge  # noqa: F401  (populates the registry)
from backend.api.dependencies import TenantContext, get_membership_repository
from backend.api.mcp_policy import (
    CONFLICT,
    GLOBAL_READ_TOOLS,
    HTTP_BLOCKED_TOOLS,
    MCPPolicy,
    MUTATING_TOOLS,
    MUTATION_ROLE,
    RESOURCE_NOT_FOUND_CODE,
    TENANT_SCOPED_TOOLS,
    TOOL_ALIASES,
    SqlMCPPolicy,
    canonical_tool_name,
    classify_tool_name,
    get_mcp_policy,
    resolve_document_owner,
    resolve_revision_owner,
    role_allows_mutation,
)
from backend.api.routes.auth_mcp import create_test_jwt_token
from backend.services.organization.repositories import OrganizationMembershipRecord

DEAL_TOOLS = (
    "check_deal_completeness",
    "check_deal_status",
    "check_deal_risks",
    "get_next_actions",
)
KNOWLEDGE_TOOL = "knowledge_revision"
MUTATING = tuple(sorted(MUTATING_TOOLS))
ALIASES = tuple(TOOL_ALIASES)

#: Phase 4N stdio-parity aliases (must classify global like their canonicals).
PHASE4N_ALIASES = {
    "all_skills": "get_all_skills",
    "project_status": "get_project_status",
    "development_rules": "get_development_rules",
    "search_project": "search_project_docs",
}

STUB_NAMES = DEAL_TOOLS + (KNOWLEDGE_TOOL,) + MUTATING + ALIASES


# ── Doubles ─────────────────────────────────────────────────────────────────


class FakeMembershipRepository:
    """In-memory ``OrganizationMembershipRepository`` double (read-only)."""

    def __init__(self, records: list[OrganizationMembershipRecord]) -> None:
        self._records = list(records)
        self.calls: list[uuid.UUID] = []

    async def list_active_by_user(self, user_id: uuid.UUID) -> list[OrganizationMembershipRecord]:
        self.calls.append(user_id)
        return [r for r in self._records if r.user_id == user_id]


def _record(user_id: uuid.UUID, org_id: uuid.UUID, role_code: str = "member") -> OrganizationMembershipRecord:
    return OrganizationMembershipRecord(
        id=uuid.uuid4(),
        organization_id=org_id,
        user_id=user_id,
        role_code=role_code,
        status="active",
        joined_at=datetime.now(timezone.utc),
    )


class FakePolicy(MCPPolicy):
    """Deterministic ownership double that records every policy decision."""

    def __init__(self, *, allow_deal: bool = False, allow_revision: bool = False) -> None:
        self.allow_deal = allow_deal
        self.allow_revision = allow_revision
        self.deal_calls: list[tuple[uuid.UUID, str]] = []
        self.revision_calls: list[tuple[uuid.UUID, str]] = []

    async def deal_owned_by(self, tenant: TenantContext, deal_id: str) -> bool:
        self.deal_calls.append((tenant.organization_id, deal_id))
        return self.allow_deal

    async def revision_owned_by(self, tenant: TenantContext, revision_id: str) -> bool:
        self.revision_calls.append((tenant.organization_id, revision_id))
        return self.allow_revision


class _FakeResult:
    """Result double: one canned row (``first``) or many (``all``)."""

    def __init__(self, rows: Any) -> None:
        if rows is None:
            self._rows: list[Any] = []
        elif isinstance(rows, list):
            self._rows = list(rows)
        else:
            self._rows = [rows]

    def first(self) -> Any:
        return self._rows[0] if self._rows else None

    def all(self) -> list[Any]:
        return list(self._rows)


class FakeSession:
    """Minimal async session: returns canned rows in call order (SELECT only)."""

    def __init__(self, rows: list[Any]) -> None:
        self._rows = list(rows)
        self.queries: list[tuple[str, dict[str, Any] | None]] = []

    async def execute(self, statement, params=None) -> _FakeResult:
        self.queries.append((str(statement), params))
        if not self._rows:
            raise AssertionError("FakeSession out of canned rows")
        return _FakeResult(self._rows.pop(0))


# ── Fixtures ────────────────────────────────────────────────────────────────


@pytest.fixture()
def calls() -> Iterator[dict[str, list[dict]]]:
    """Track stub invocations and restore the real registry afterwards."""
    recorded: dict[str, list[dict]] = {name: [] for name in STUB_NAMES}

    def _deal_stub(name: str):
        def _inner(**kwargs) -> dict:
            recorded[name].append(kwargs)
            return {"ok": name}

        return _inner

    async def _knowledge_stub(revision_id: str) -> dict:
        recorded[KNOWLEDGE_TOOL].append({"revision_id": revision_id})
        return {"ok": KNOWLEDGE_TOOL, "revision_id": revision_id}

    def _mutating_stub(name: str):
        def _inner(**kwargs) -> dict:
            recorded[name].append(kwargs)
            return {"ok": name}

        return _inner

    stubs: dict[str, Any] = {name: _deal_stub(name) for name in DEAL_TOOLS}
    stubs[KNOWLEDGE_TOOL] = _knowledge_stub
    stubs.update({name: _mutating_stub(name) for name in MUTATING})
    stubs.update({name: _mutating_stub(name) for name in ALIASES})

    saved = {name: mcp_route.MCP_TOOL_REGISTRY.get(name) for name in STUB_NAMES}
    mcp_route.MCP_TOOL_REGISTRY.update(stubs)
    try:
        yield recorded
    finally:
        for name, original in saved.items():
            if original is None:
                mcp_route.MCP_TOOL_REGISTRY.pop(name, None)
            else:
                mcp_route.MCP_TOOL_REGISTRY[name] = original


def _client(
    records: list[OrganizationMembershipRecord],
    user_id: uuid.UUID,
    policy: MCPPolicy,
) -> tuple[TestClient, FakeMembershipRepository]:
    app = FastAPI(title="mcp-tenant-policy-s2s3")
    app.include_router(mcp_route.router)
    repo = FakeMembershipRepository(records)
    app.dependency_overrides[get_membership_repository] = lambda: repo
    app.dependency_overrides[get_mcp_policy] = lambda: policy
    token = create_test_jwt_token(str(user_id))
    client = TestClient(app, headers={"Authorization": f"Bearer {token}"})
    return client, repo


def _rpc(client: TestClient, method: str, params: dict | None = None, headers: dict | None = None):
    return client.post(
        "/",
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
        headers=headers,
    )


# ── 1. Pure revision-owner resolution ──────────────────────────────────────


def test_resolve_revision_owner_meta_only() -> None:
    org = uuid.uuid4()
    assert resolve_revision_owner(str(org), None) == org


def test_resolve_revision_owner_doc_only() -> None:
    org = uuid.uuid4()
    assert resolve_revision_owner(None, str(org)) == org


def test_resolve_revision_owner_both_equal() -> None:
    org = uuid.uuid4()
    assert resolve_revision_owner(str(org), str(org)) == org


def test_resolve_revision_owner_conflict_fails_closed() -> None:
    assert resolve_revision_owner(str(uuid.uuid4()), str(uuid.uuid4())) is CONFLICT
    assert resolve_revision_owner(str(uuid.uuid4()), str(uuid.uuid4())) is not None


def test_resolve_revision_owner_none_when_no_candidate() -> None:
    assert resolve_revision_owner(None, None) is None
    assert resolve_revision_owner("", "   ") is None


def test_resolve_revision_owner_invalid_strings_are_absent() -> None:
    org = uuid.uuid4()
    assert resolve_revision_owner("not-a-uuid", None) is None
    assert resolve_revision_owner(None, "not-a-uuid") is None
    # A malformed candidate never masks a valid one.
    assert resolve_revision_owner("not-a-uuid", str(org)) == org
    assert resolve_revision_owner(str(org), "not-a-uuid") == org


# ── 2. S3 role rule ────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("role_code", "expected"),
    [
        ("admin", True),
        ("manager", False),
        ("agent", False),
        ("viewer", False),
        ("member", False),
        ("", False),
        ("Admin", False),
    ],
)
def test_role_allows_mutation_is_exactly_admin(role_code: str, expected: bool) -> None:
    assert role_allows_mutation(role_code) is expected


# ── 3. Classification invariants ───────────────────────────────────────────


def test_every_callable_tool_is_in_exactly_one_class() -> None:
    registry = mcp_route.MCP_TOOL_REGISTRY
    assert registry, "bridge did not register any callable tools"

    classes = (TENANT_SCOPED_TOOLS, MUTATING_TOOLS, GLOBAL_READ_TOOLS)
    for name in registry:
        hits = [name in tool_set for tool_set in classes]
        assert sum(hits) == 1, f"{name} must be classified exactly once: {hits}"

    # No classification names an unregistered/unavailable tool.
    classified = TENANT_SCOPED_TOOLS | MUTATING_TOOLS | GLOBAL_READ_TOOLS
    assert classified == set(registry)


def test_tenant_scoped_inventory_is_deal_tools_plus_knowledge() -> None:
    assert TENANT_SCOPED_TOOLS == set(DEAL_TOOLS) | {KNOWLEDGE_TOOL}
    assert MUTATING_TOOLS == set(MUTATING)
    assert HTTP_BLOCKED_TOOLS == MUTATING_TOOLS


def test_aliases_are_global_and_never_dodge_policy() -> None:
    for alias, canonical in TOOL_ALIASES.items():
        assert canonical_tool_name(alias) == canonical
        assert canonical not in MUTATING_TOOLS
        assert canonical not in TENANT_SCOPED_TOOLS
        assert alias in GLOBAL_READ_TOOLS
        assert alias not in TENANT_SCOPED_TOOLS
        assert alias not in MUTATING_TOOLS
    assert canonical_tool_name("check_deal_status") == "check_deal_status"
    assert canonical_tool_name("unknown_tool") == "unknown_tool"


def test_policy_scope_counts_are_frozen() -> None:
    """Phase 4N: tenant 5 / mutating 3 / global 27 (44 minus 9 unavailable)."""
    assert len(TENANT_SCOPED_TOOLS) == 5
    assert len(MUTATING_TOOLS) == 3
    assert len(GLOBAL_READ_TOOLS) == 27


def test_phase4n_aliases_are_global_and_canonicalized() -> None:
    for alias, canonical in PHASE4N_ALIASES.items():
        assert canonical_tool_name(alias) == canonical
        assert classify_tool_name(alias) == "global"
        assert alias in GLOBAL_READ_TOOLS
        assert alias not in TENANT_SCOPED_TOOLS
        assert alias not in MUTATING_TOOLS
        # Canonicals are global reads too — never tenant-scoped/mutating.
        assert classify_tool_name(canonical) == "global"


# ── 4. SqlMCPPolicy (fake session, SELECT-only logic) ──────────────────────


def _tenant(org_id: uuid.UUID | None = None) -> TenantContext:
    return TenantContext(
        user_id=uuid.uuid4(),
        organization_id=org_id or uuid.uuid4(),
        role_code="admin",
        membership_id=uuid.uuid4(),
    )


@pytest.mark.asyncio
async def test_sql_deal_invalid_id_denied_without_query() -> None:
    session = FakeSession([])
    policy = SqlMCPPolicy(session)  # type: ignore[arg-type]
    assert await policy.deal_owned_by(_tenant(), "not-a-uuid") is False
    assert session.queries == []


@pytest.mark.asyncio
@pytest.mark.parametrize("row", [None, (None,)])
async def test_sql_deal_missing_or_null_org_denied(row) -> None:
    session = FakeSession([row])
    policy = SqlMCPPolicy(session)  # type: ignore[arg-type]
    assert await policy.deal_owned_by(_tenant(), str(uuid.uuid4())) is False


@pytest.mark.asyncio
async def test_sql_deal_foreign_org_denied_and_own_org_allowed() -> None:
    tenant = _tenant()
    foreign = FakeSession([(uuid.uuid4(),)])
    assert await SqlMCPPolicy(foreign).deal_owned_by(  # type: ignore[arg-type]
        tenant, str(uuid.uuid4())
    ) is False

    own = FakeSession([(tenant.organization_id,)])
    assert await SqlMCPPolicy(own).deal_owned_by(  # type: ignore[arg-type]
        tenant, str(uuid.uuid4())
    ) is True


@pytest.mark.asyncio
async def test_sql_revision_missing_denied() -> None:
    session = FakeSession([None])
    policy = SqlMCPPolicy(session)  # type: ignore[arg-type]
    assert await policy.revision_owned_by(_tenant(), "rev-1") is False


@pytest.mark.asyncio
async def test_sql_revision_empty_id_denied_without_query() -> None:
    session = FakeSession([])
    policy = SqlMCPPolicy(session)  # type: ignore[arg-type]
    assert await policy.revision_owned_by(_tenant(), "") is False
    assert session.queries == []


@pytest.mark.asyncio
async def test_sql_revision_meta_owner_allowed_only_if_profile_exists() -> None:
    tenant = _tenant()
    ok = FakeSession([(str(tenant.organization_id), None), (1,)])
    assert await SqlMCPPolicy(ok).revision_owned_by(  # type: ignore[arg-type]
        tenant, "rev-1"
    ) is True

    missing_profile = FakeSession([(str(tenant.organization_id), None), None])
    assert await SqlMCPPolicy(missing_profile).revision_owned_by(  # type: ignore[arg-type]
        tenant, "rev-1"
    ) is False


@pytest.mark.asyncio
async def test_sql_revision_doc_owner_allowed() -> None:
    tenant = _tenant()
    session = FakeSession([(None, "doc-1"), (str(tenant.organization_id),), (1,)])
    assert await SqlMCPPolicy(session).revision_owned_by(  # type: ignore[arg-type]
        tenant, "rev-1"
    ) is True
    # revision row -> document_intake row -> organization_profiles row
    assert len(session.queries) == 3


@pytest.mark.asyncio
async def test_sql_revision_conflicting_candidates_denied() -> None:
    tenant = _tenant()
    session = FakeSession(
        [(str(tenant.organization_id), "doc-1"), (str(uuid.uuid4()),)]
    )
    assert await SqlMCPPolicy(session).revision_owned_by(  # type: ignore[arg-type]
        tenant, "rev-1"
    ) is False
    # No profile lookup after a conflict.
    assert len(session.queries) == 2


# ── 5. Deal dispatch (S2) ──────────────────────────────────────────────────


@pytest.mark.parametrize("tool", DEAL_TOOLS)
def test_own_deal_dispatches(tool: str, calls) -> None:
    user_id, org_id = uuid.uuid4(), uuid.uuid4()
    deal_id = str(uuid.uuid4())
    policy = FakePolicy(allow_deal=True)
    client, _ = _client([_record(user_id, org_id)], user_id, policy)

    resp = _rpc(client, tool, {"deal_id": deal_id})

    assert resp.status_code == 200, resp.text
    assert resp.json()["result"] == {"ok": tool}
    assert policy.deal_calls == [(org_id, deal_id)]
    assert calls[tool] == [{"deal_id": deal_id}]


@pytest.mark.parametrize("tool", DEAL_TOOLS)
def test_foreign_deal_answers_resource_not_found(tool: str, calls) -> None:
    user_id, org_id = uuid.uuid4(), uuid.uuid4()
    deal_id = str(uuid.uuid4())
    policy = FakePolicy(allow_deal=False)
    client, _ = _client([_record(user_id, org_id)], user_id, policy)

    resp = _rpc(client, tool, {"deal_id": deal_id})

    assert resp.status_code == 200, resp.text
    assert resp.json()["error"] == {
        "code": RESOURCE_NOT_FOUND_CODE,
        "message": "Resource not found",
    }
    assert resp.json()["result"] is None
    assert policy.deal_calls == [(org_id, deal_id)]
    assert calls[tool] == [], "foreign resource must not reach the tool"


@pytest.mark.parametrize("tool", DEAL_TOOLS)
@pytest.mark.parametrize("deal_id", ["", "not-a-uuid"])
def test_missing_or_null_owned_deal_answers_resource_not_found(
    tool: str, deal_id: str, calls
) -> None:
    user_id, org_id = uuid.uuid4(), uuid.uuid4()
    policy = FakePolicy(allow_deal=False)
    client, _ = _client([_record(user_id, org_id)], user_id, policy)

    resp = _rpc(client, tool, {"deal_id": deal_id})

    assert resp.json()["error"]["code"] == RESOURCE_NOT_FOUND_CODE
    assert policy.deal_calls == [(org_id, deal_id)]
    assert calls[tool] == []


def test_params_organization_id_cannot_change_ownership_outcome(calls) -> None:
    user_id, org_id = uuid.uuid4(), uuid.uuid4()
    deal_id = str(uuid.uuid4())
    foreign = str(uuid.uuid4())

    # Foreign resource: supplying the caller's own org in params cannot flip
    # the decision (params are not policy input).
    deny_policy = FakePolicy(allow_deal=False)
    deny_client, _ = _client([_record(user_id, org_id)], user_id, deny_policy)
    denied = _rpc(deny_client, DEAL_TOOLS[0], {"deal_id": deal_id, "organization_id": str(org_id)})
    assert denied.json()["error"]["code"] == RESOURCE_NOT_FOUND_CODE
    assert deny_policy.deal_calls == [(org_id, deal_id)]

    # Own resource: a foreign org in params neither grants nor blocks.
    allow_policy = FakePolicy(allow_deal=True)
    allow_client, _ = _client([_record(user_id, org_id)], user_id, allow_policy)
    allowed = _rpc(allow_client, DEAL_TOOLS[0], {"deal_id": deal_id, "organization_id": foreign})
    assert allowed.status_code == 200, allowed.text
    assert allow_policy.deal_calls == [(org_id, deal_id)]
    # Params pass through untouched; tenant is never injected.
    assert calls[DEAL_TOOLS[0]][-1] == {"deal_id": deal_id, "organization_id": foreign}


# ── 6. knowledge_revision dispatch (S2) ────────────────────────────────────


def test_owned_knowledge_revision_dispatches(calls) -> None:
    user_id, org_id = uuid.uuid4(), uuid.uuid4()
    policy = FakePolicy(allow_revision=True)
    client, _ = _client([_record(user_id, org_id)], user_id, policy)

    resp = _rpc(client, KNOWLEDGE_TOOL, {"revision_id": "rev-1"})

    assert resp.status_code == 200, resp.text
    assert resp.json()["result"] == {"ok": KNOWLEDGE_TOOL, "revision_id": "rev-1"}
    assert policy.revision_calls == [(org_id, "rev-1")]
    assert calls[KNOWLEDGE_TOOL] == [{"revision_id": "rev-1"}]


def test_foreign_or_missing_knowledge_revision_denied(calls) -> None:
    user_id, org_id = uuid.uuid4(), uuid.uuid4()
    policy = FakePolicy(allow_revision=False)
    client, _ = _client([_record(user_id, org_id)], user_id, policy)

    for revision_id in ("rev-foreign", ""):
        resp = _rpc(client, KNOWLEDGE_TOOL, {"revision_id": revision_id})
        assert resp.json()["error"] == {
            "code": RESOURCE_NOT_FOUND_CODE,
            "message": "Resource not found",
        }
    assert calls[KNOWLEDGE_TOOL] == []


# ── 7. Aliases stay global and never bypass the gate ───────────────────────


@pytest.mark.parametrize("alias", ALIASES)
def test_alias_dispatch_needs_no_membership_and_never_consults_policy(
    alias: str, calls
) -> None:
    user_id = uuid.uuid4()
    policy = FakePolicy(allow_deal=False, allow_revision=False)
    client, repo = _client([], user_id, policy)

    resp = _rpc(client, alias)

    assert resp.status_code == 200, resp.text
    assert resp.json()["result"] == {"ok": alias}
    assert repo.calls == [], "global alias must not resolve a tenant"
    assert policy.deal_calls == [] and policy.revision_calls == []
    assert calls[alias] == [{}]


# ── 8. Mutating tools (S3 role matrix) ─────────────────────────────────────


@pytest.mark.parametrize("tool", MUTATING)
def test_mutating_tool_without_membership_is_403(tool: str, calls) -> None:
    user_id = uuid.uuid4()
    client, repo = _client([], user_id, FakePolicy())

    resp = _rpc(client, tool, {"task_id": "t-1"})

    assert resp.status_code == 403, resp.text
    assert resp.json()["detail"] == "NO_ACTIVE_ORGANIZATION_MEMBERSHIP"
    assert repo.calls == [user_id]
    assert calls[tool] == []


@pytest.mark.parametrize("tool", MUTATING)
@pytest.mark.parametrize("role_code", ["viewer", "agent", "manager", "member"])
def test_mutating_tool_denies_non_admin_roles(tool: str, role_code: str, calls) -> None:
    user_id, org_id = uuid.uuid4(), uuid.uuid4()
    client, _ = _client([_record(user_id, org_id, role_code)], user_id, FakePolicy())

    resp = _rpc(client, tool, {"task_id": "t-1"})

    assert resp.status_code == 403, resp.text
    assert resp.json()["detail"] == f"MCP tool requires '{MUTATION_ROLE}' organization role: {tool}"
    # No tenant/org/task identifiers leak into the denial.
    text = resp.text
    assert str(org_id) not in text and "t-1" not in text
    assert calls[tool] == []


@pytest.mark.parametrize("tool", MUTATING)
def test_mutating_tool_allows_admin(tool: str, calls) -> None:
    user_id, org_id = uuid.uuid4(), uuid.uuid4()
    client, repo = _client([_record(user_id, org_id, "admin")], user_id, FakePolicy())

    resp = _rpc(client, tool, {"task_id": "t-1"})

    assert resp.status_code == 200, resp.text
    assert resp.json()["result"] == {"ok": tool}
    assert repo.calls == [user_id]
    assert calls[tool] == [{"task_id": "t-1"}]


def test_admin_role_without_membership_is_403(calls) -> None:
    """Role comes from the membership record; no record -> 403, no admin."""
    user_id = uuid.uuid4()
    client, _ = _client([], user_id, FakePolicy())

    resp = _rpc(client, MUTATING[0], {"task_id": "t-1"})

    assert resp.status_code == 403, resp.text
    assert resp.json()["detail"] == "NO_ACTIVE_ORGANIZATION_MEMBERSHIP"
    assert calls[MUTATING[0]] == []


# ── 9. Error hygiene ───────────────────────────────────────────────────────


def test_resource_not_found_denial_leaks_nothing(calls) -> None:
    user_id, org_id = uuid.uuid4(), uuid.uuid4()
    deal_id = "deal-secret-6f1c"
    client, _ = _client([_record(user_id, org_id)], user_id, FakePolicy(allow_deal=False))

    resp = _rpc(client, DEAL_TOOLS[0], {"deal_id": deal_id, "organization_id": str(org_id)})

    body = resp.json()
    assert body["error"] == {
        "code": RESOURCE_NOT_FOUND_CODE,
        "message": "Resource not found",
    }
    text = resp.text
    for secret in (deal_id, str(org_id), "organization_id", "FakeSession", "Traceback"):
        assert secret not in text, f"response leaked {secret!r}"


# ── 10. Global reads need no tenant ────────────────────────────────────────


def test_global_read_without_membership_succeeds(calls) -> None:
    user_id = uuid.uuid4()
    policy = FakePolicy(allow_deal=False, allow_revision=False)
    client, repo = _client([], user_id, policy)

    resp = _rpc(client, ALIASES[0])

    assert resp.status_code == 200, resp.text
    assert repo.calls == []
    assert policy.deal_calls == [] and policy.revision_calls == []


# ── 11. Phase 4I: ambiguous document_intake ownership (pure) ──────────────


def test_resolve_document_owner_no_rows_is_none() -> None:
    assert resolve_document_owner([]) is None


@pytest.mark.parametrize("value", [None, "", "   ", "not-a-uuid"])
def test_resolve_document_owner_single_missing_or_invalid_is_none(value) -> None:
    """A single row that carries no usable owner is *absent*, not a conflict."""
    assert resolve_document_owner([value]) is None


def test_resolve_document_owner_single_row() -> None:
    org = uuid.uuid4()
    assert resolve_document_owner([str(org)]) == org


def test_resolve_document_owner_duplicate_rows_same_owner() -> None:
    org = uuid.uuid4()
    assert resolve_document_owner([str(org), str(org)]) == org


def test_resolve_document_owner_ambiguous_rows_conflict() -> None:
    a, b = uuid.uuid4(), uuid.uuid4()
    # Differing owners.
    assert resolve_document_owner([str(a), str(b)]) is CONFLICT
    assert resolve_document_owner([str(a), str(a), str(b)]) is CONFLICT
    # Any NULL/invalid value among several rows is unresolvable -> conflict,
    # even when a well-formed sibling exists.
    assert resolve_document_owner([None, str(a)]) is CONFLICT
    assert resolve_document_owner([str(a), None]) is CONFLICT
    assert resolve_document_owner([str(a), ""]) is CONFLICT
    assert resolve_document_owner(["not-a-uuid", str(a)]) is CONFLICT


# ── 12. Phase 4I: SqlMCPPolicy over ALL document_intake rows ──────────────


@pytest.mark.asyncio
async def test_sql_revision_duplicate_intake_rows_same_owner_allowed() -> None:
    tenant = _tenant()
    owner = str(tenant.organization_id)
    # revision row -> EVERY document_intake row -> organization_profiles row
    session = FakeSession([(None, "doc-1"), [(owner,), (owner,)], (1,)])

    assert await SqlMCPPolicy(session).revision_owned_by(  # type: ignore[arg-type]
        tenant, "rev-1"
    ) is True
    assert len(session.queries) == 3
    assert "document_id = :document_id" in session.queries[1][0]
    assert session.queries[1][1] == {"document_id": "doc-1"}


@pytest.mark.asyncio
async def test_sql_revision_duplicate_intake_rows_different_owners_denied() -> None:
    tenant = _tenant()
    session = FakeSession(
        [
            (None, "doc-1"),
            [(str(tenant.organization_id),), (str(uuid.uuid4()),)],
        ]
    )

    assert await SqlMCPPolicy(session).revision_owned_by(  # type: ignore[arg-type]
        tenant, "rev-1"
    ) is False
    # Ambiguity fails closed before the profile lookup.
    assert len(session.queries) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("null_position", [0, 1])
async def test_sql_revision_duplicate_intake_rows_with_null_denied(
    null_position: int,
) -> None:
    tenant = _tenant()
    rows: list[tuple[Any, ...]] = [(str(tenant.organization_id),), (None,)]
    rows[null_position], rows[1 - null_position] = rows[1 - null_position], rows[null_position]
    session = FakeSession([(None, "doc-1"), rows])

    assert await SqlMCPPolicy(session).revision_owned_by(  # type: ignore[arg-type]
        tenant, "rev-1"
    ) is False
    assert len(session.queries) == 2


@pytest.mark.asyncio
async def test_sql_revision_metadata_vs_intake_conflict_denied() -> None:
    tenant = _tenant()
    session = FakeSession(
        [
            (str(tenant.organization_id), "doc-1"),
            [(str(uuid.uuid4()),)],
        ]
    )

    assert await SqlMCPPolicy(session).revision_owned_by(  # type: ignore[arg-type]
        tenant, "rev-1"
    ) is False
    assert len(session.queries) == 2


@pytest.mark.asyncio
async def test_sql_revision_missing_org_profile_denied() -> None:
    tenant = _tenant()
    owner = str(tenant.organization_id)
    session = FakeSession([(None, "doc-1"), [(owner,), (owner,)], None])

    assert await SqlMCPPolicy(session).revision_owned_by(  # type: ignore[arg-type]
        tenant, "rev-1"
    ) is False
    # The profile lookup was reached (owner resolution agreed).
    assert len(session.queries) == 3


# ── 13. Phase 4I: fail-closed registry classification ─────────────────────

ROGUE_TOOL = "__rogue_tool"
UNDECLARED_ALIAS = "project_vision_shadow"


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("check_deal_status", "tenant"),
        ("knowledge_revision", "tenant"),
        ("create_task", "mutating"),
        ("update_project_status", "mutating"),
        ("get_project_status", "global"),
        ("project_vision", "global"),
        ("definitely_not_a_tool", None),
        (ROGUE_TOOL, None),
        (UNDECLARED_ALIAS, None),
        ("get_implementation_status", None),
    ],
)
def test_classify_tool_name_is_exhaustive(name: str, expected: str | None) -> None:
    assert classify_tool_name(name) == expected


def test_classify_tool_name_canonicalizes_aliases() -> None:
    for alias, canonical in TOOL_ALIASES.items():
        assert classify_tool_name(alias) == classify_tool_name(canonical) == "global"


def test_every_registered_callable_classifies_to_exactly_one_scope() -> None:
    registry = mcp_route.MCP_TOOL_REGISTRY
    assert registry, "bridge did not register any callable tools"

    for name in registry:
        in_tenant = name in TENANT_SCOPED_TOOLS
        in_mutating = name in MUTATING_TOOLS
        in_global = name in GLOBAL_READ_TOOLS
        assert sum((in_tenant, in_mutating, in_global)) == 1, (
            f"{name} must be classified exactly once: "
            f"tenant={in_tenant} mutating={in_mutating} global={in_global}"
        )
        expected = "tenant" if in_tenant else "mutating" if in_mutating else "global"
        assert classify_tool_name(name) == expected


def test_unavailable_names_are_unregistered_unclassified_and_not_callable() -> None:
    for name in mcp_route.UNAVAILABLE_TOOL_NAMES:
        assert name in mcp_route.MCP_TOOL_CATALOG, "honestly advertised by /tools/list"
        assert name not in mcp_route.MCP_TOOL_REGISTRY
        assert not callable(mcp_route.MCP_TOOL_REGISTRY.get(name))
        assert classify_tool_name(name) is None, "unavailable names must never classify"


def test_registry_is_subset_of_policy_and_disjoint_from_unavailable() -> None:
    registry = set(mcp_route.MCP_TOOL_REGISTRY)
    classified = TENANT_SCOPED_TOOLS | MUTATING_TOOLS | GLOBAL_READ_TOOLS

    assert registry, "bridge did not register any callable tools"
    assert registry <= classified
    assert not (set(mcp_route.UNAVAILABLE_TOOL_NAMES) & registry)


def test_unclassified_registered_callable_is_rejected_before_invocation() -> None:
    invoked: list[dict] = []

    def _rogue(**kwargs) -> dict:
        invoked.append(kwargs)
        return {"ok": ROGUE_TOOL}

    mcp_route.MCP_TOOL_REGISTRY[ROGUE_TOOL] = _rogue
    try:
        user_id, org_id = uuid.uuid4(), uuid.uuid4()
        client, repo = _client(
            [_record(user_id, org_id, "admin")], user_id, FakePolicy(allow_deal=True)
        )

        resp = _rpc(client, ROGUE_TOOL, {"deal_id": str(uuid.uuid4())})

        assert resp.status_code == 200, resp.text
        assert resp.json()["error"] == {
            "code": -32601,
            "message": f"Method not found: {ROGUE_TOOL}",
        }
        assert invoked == [], "an unclassified callable must never be invoked"
        # Rejected before tenant resolution and before the policy port.
        assert repo.calls == []
    finally:
        mcp_route.MCP_TOOL_REGISTRY.pop(ROGUE_TOOL, None)


def test_undeclared_alias_name_is_rejected_and_never_invoked() -> None:
    user_id = uuid.uuid4()
    client, repo = _client([], user_id, FakePolicy(allow_deal=True, allow_revision=True))

    # Not a declared alias, not a canonical tool, not registered.
    resp = _rpc(client, UNDECLARED_ALIAS)
    assert resp.json()["error"] == {
        "code": -32601,
        "message": f"Method not found: {UNDECLARED_ALIAS}",
    }
    assert repo.calls == []

    # Even with a callable registered under that name it stays undispatchable:
    # the registry alone never grants callability.
    invoked: list[dict] = []

    def _shadow(**kwargs) -> dict:
        invoked.append(kwargs)
        return {"ok": UNDECLARED_ALIAS}

    mcp_route.MCP_TOOL_REGISTRY[UNDECLARED_ALIAS] = _shadow
    try:
        blocked = _rpc(client, UNDECLARED_ALIAS, {"deal_id": str(uuid.uuid4())})
        assert blocked.json()["error"] == {
            "code": -32601,
            "message": f"Method not found: {UNDECLARED_ALIAS}",
        }
        assert invoked == []
    finally:
        mcp_route.MCP_TOOL_REGISTRY.pop(UNDECLARED_ALIAS, None)

