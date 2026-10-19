"""Phase 4G S1 (SEC-01A) — HTTP MCP tenant-context policy tests.

Pins the dispatch-time authorization layer added on top of the existing
JSON-RPC contract:

* shared resolver reuse — the MCP path resolves tenant context from the
  already-authenticated ``MCPUser`` (no second JWT decode), with the exact
  B-01A error semantics:
    0 memberships              -> 403 NO_ACTIVE_ORGANIZATION_MEMBERSHIP
    >1 memberships, no header  -> 400 ORGANIZATION_CONTEXT_REQUIRED
    header not a membership    -> 403 ORGANIZATION_MEMBERSHIP_FORBIDDEN
    malformed header           -> 400 INVALID_ORGANIZATION_ID_FORMAT
* fail-closed gating of the 5 tenant-scoped tools (context resolution here;
  resource ownership is covered by test_tenant_policy_s2s3.py);
* S3 mutating-tool authorization: active membership + role_code == admin;
  non-admin members stay 403 and the tool is never invoked;
* alias canonicalization before the policy check;
* global (non tenant-scoped) tools keep working unchanged.

Isolation: mounts ONLY the MCP router on a minimal FastAPI app (never
``backend.main``), overrides ``get_membership_repository`` with an in-memory
fake and ``get_mcp_policy`` with an allow-all fake (no DB session, no DB
driver touched), and injects stub tools into ``MCP_TOOL_REGISTRY`` restoring
the original entries afterwards. No production DB, no writes to
docs/backlog.json or docs/project_status.md.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import datetime, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import backend.api.mcp_policy as mcp_policy
import backend.api.routes.mcp as mcp_route
import backend.api.routes.mcp_tools_bridge  # noqa: F401  (populates the registry)
from backend.api.dependencies import get_membership_repository
from backend.api.mcp_policy import MCPPolicy, get_mcp_policy
from backend.api.routes.auth_mcp import create_test_jwt_token
from backend.services.organization.repositories import OrganizationMembershipRecord

# Stub names: the tenant-scoped stub shadows the real callable under its real
# registry key on purpose (policy is name-based), and is restored afterwards.
STUB_STATUS = "check_deal_status"
GLOBAL_STUB = "__test_global"
MUTATING = ("create_task", "update_task", "update_project_status")
STUB_NAMES = (STUB_STATUS, GLOBAL_STUB) + MUTATING


class FakeAllowAllPolicy(MCPPolicy):
    """Allow-all policy double: S1 tests never touch ownership storage."""

    async def deal_owned_by(self, tenant, deal_id: str) -> bool:
        return True

    async def revision_owned_by(self, tenant, revision_id: str) -> bool:
        return True


class FakeMembershipRepository:
    """In-memory ``OrganizationMembershipRepository`` double (read-only use)."""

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


@pytest.fixture()
def calls(monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, list[dict]]]:
    """Track stub invocations so "blocked before dispatch" is provable.

    ``GLOBAL_STUB`` is outside the production inventory, and Phase 4I rejects
    unclassified methods with -32601, so it is classified as a global read for
    the duration of the test only (monkeypatch; production sets untouched).
    """
    monkeypatch.setattr(
        mcp_policy,
        "GLOBAL_READ_TOOLS",
        mcp_policy.GLOBAL_READ_TOOLS | frozenset({GLOBAL_STUB}),
    )
    recorded: dict[str, list[dict]] = {name: [] for name in STUB_NAMES}

    def _stub_status(deal_id: str, deal_type: str = "SALE_APARTMENT", organization_id: str | None = None) -> dict:
        recorded[STUB_STATUS].append(
            {"deal_id": deal_id, "deal_type": deal_type, "organization_id": organization_id}
        )
        return {"ok": True, "deal_id": deal_id}

    def _stub_global() -> dict:
        recorded[GLOBAL_STUB].append({})
        return {"ok": "global"}

    def _stub_mutating(name: str):
        def _inner(**kwargs) -> dict:
            # Must never run: S1 blocks mutating tools before invocation.
            recorded[name].append(kwargs)
            return {"ok": "should-not-run"}

        return _inner

    stubs = {
        STUB_STATUS: _stub_status,
        GLOBAL_STUB: _stub_global,
        "create_task": _stub_mutating("create_task"),
        "update_task": _stub_mutating("update_task"),
        "update_project_status": _stub_mutating("update_project_status"),
    }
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


def _client(records: list[OrganizationMembershipRecord], user_id: uuid.UUID) -> tuple[TestClient, FakeMembershipRepository]:
    app = FastAPI(title="mcp-tenant-context-s1")
    app.include_router(mcp_route.router)
    repo = FakeMembershipRepository(records)
    app.dependency_overrides[get_membership_repository] = lambda: repo
    app.dependency_overrides[get_mcp_policy] = lambda: FakeAllowAllPolicy()
    token = create_test_jwt_token(str(user_id))
    client = TestClient(app, headers={"Authorization": f"Bearer {token}"})
    return client, repo


def _rpc(client: TestClient, method: str, params: dict | None = None, headers: dict | None = None):
    return client.post(
        "/",
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
        headers=headers,
    )


# ── 1. 0 active memberships -> fail closed ───────────────────────────────────

def test_zero_memberships_denies_tenant_scoped_tool(calls) -> None:
    user_id = uuid.uuid4()
    client, repo = _client([], user_id)

    resp = _rpc(client, STUB_STATUS, {"deal_id": "deal-1"})

    assert resp.status_code == 403, resp.text
    assert resp.json()["detail"] == "NO_ACTIVE_ORGANIZATION_MEMBERSHIP"
    assert repo.calls == [user_id]
    assert calls[STUB_STATUS] == [], "tenant-scoped tool ran without a tenant"


# ── 2. Exactly 1 membership -> auto-selected ─────────────────────────────────

def test_single_membership_allows_tenant_scoped_tool(calls) -> None:
    user_id = uuid.uuid4()
    org_id = uuid.uuid4()
    client, repo = _client([_record(user_id, org_id)], user_id)

    resp = _rpc(client, STUB_STATUS, {"deal_id": "deal-2"})

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["error"] is None
    assert body["result"] == {"ok": True, "deal_id": "deal-2"}
    assert repo.calls == [user_id]
    assert len(calls[STUB_STATUS]) == 1


# ── 3. >1 memberships without header -> deterministic 400 ────────────────────

def test_multiple_memberships_without_header_asks_for_context(calls) -> None:
    user_id = uuid.uuid4()
    org_a, org_b = uuid.uuid4(), uuid.uuid4()
    client, repo = _client(
        [_record(user_id, org_a, "member"), _record(user_id, org_b, "owner")],
        user_id,
    )

    resp = _rpc(client, STUB_STATUS, {"deal_id": "deal-3"})

    assert resp.status_code == 400, resp.text
    assert resp.json()["detail"] == "ORGANIZATION_CONTEXT_REQUIRED"
    body_text = resp.text
    assert str(org_a) not in body_text and str(org_b) not in body_text, "org IDs leaked"
    assert calls[STUB_STATUS] == []


# ── 4. >1 memberships + matching header -> selected tenant ───────────────────

def test_multiple_memberships_with_matching_header_allows_call(calls) -> None:
    user_id = uuid.uuid4()
    org_a, org_b = uuid.uuid4(), uuid.uuid4()
    client, repo = _client(
        [_record(user_id, org_a, "member"), _record(user_id, org_b, "owner")],
        user_id,
    )

    resp = _rpc(client, STUB_STATUS, {"deal_id": "deal-4"}, headers={"X-Organization-ID": str(org_b)})

    assert resp.status_code == 200, resp.text
    assert resp.json()["result"] == {"ok": True, "deal_id": "deal-4"}
    # Resolution happened exactly once, for the JWT subject (no second decode).
    assert repo.calls == [user_id]
    assert [r.organization_id for r in repo._records if r.user_id == user_id] == [org_a, org_b]
    assert len(calls[STUB_STATUS]) == 1


# ── 5. Header org not a membership -> 403 ────────────────────────────────────

def test_header_organization_outside_memberships_is_forbidden(calls) -> None:
    user_id = uuid.uuid4()
    org_id = uuid.uuid4()
    client, _ = _client([_record(user_id, org_id)], user_id)

    resp = _rpc(
        client,
        STUB_STATUS,
        {"deal_id": "deal-5"},
        headers={"X-Organization-ID": str(uuid.uuid4())},
    )

    assert resp.status_code == 403, resp.text
    assert resp.json()["detail"] == "ORGANIZATION_MEMBERSHIP_FORBIDDEN"
    assert calls[STUB_STATUS] == []


# ── 6. Malformed header -> 400 ───────────────────────────────────────────────

def test_malformed_organization_header_is_rejected(calls) -> None:
    user_id = uuid.uuid4()
    client, _ = _client([_record(user_id, uuid.uuid4())], user_id)

    resp = _rpc(
        client,
        STUB_STATUS,
        {"deal_id": "deal-6"},
        headers={"X-Organization-ID": "not-a-uuid"},
    )

    assert resp.status_code == 400, resp.text
    assert resp.json()["detail"] == "INVALID_ORGANIZATION_ID_FORMAT"
    assert calls[STUB_STATUS] == []


# ── 7. Params cannot grant a tenant ──────────────────────────────────────────

def test_params_cannot_grant_tenant_context(calls) -> None:
    user_id = uuid.uuid4()
    client, _ = _client([], user_id)

    resp = _rpc(
        client,
        STUB_STATUS,
        {"deal_id": "deal-7", "organization_id": str(uuid.uuid4())},
    )

    assert resp.status_code == 403, resp.text
    assert resp.json()["detail"] == "NO_ACTIVE_ORGANIZATION_MEMBERSHIP"
    assert calls[STUB_STATUS] == []


# ── 8. Params org is not policy input (server tenant wins) ───────────────────

def test_params_organization_id_is_ignored_for_policy(calls) -> None:
    """S1 policy uses the server-resolved membership only.

    A foreign ``organization_id`` in params neither grants access (see test 7)
    nor blocks a call the authenticated user is entitled to. Params are passed
    through untouched — S2 owns parameter/ownership enforcement.
    """
    user_id = uuid.uuid4()
    org_id = uuid.uuid4()
    foreign = str(uuid.uuid4())
    client, repo = _client([_record(user_id, org_id)], user_id)

    resp = _rpc(
        client,
        STUB_STATUS,
        {"deal_id": "deal-8", "organization_id": foreign},
    )

    assert resp.status_code == 200, resp.text
    assert resp.json()["result"] == {"ok": True, "deal_id": "deal-8"}
    assert repo.calls == [user_id]
    assert calls[STUB_STATUS] == [
        {"deal_id": "deal-8", "deal_type": "SALE_APARTMENT", "organization_id": foreign}
    ]


# ── 9. Mutating tools require an active admin membership (S3) ───────────────

@pytest.mark.parametrize("method", MUTATING)
def test_mutating_tools_deny_non_admin_membership(method: str, calls) -> None:
    user_id = uuid.uuid4()
    org_id = uuid.uuid4()
    client, _ = _client([_record(user_id, org_id, "member")], user_id)

    resp = _rpc(
        client,
        method,
        {"task_id": "t-1", "title": "x", "status": "completed"},
        headers={"X-Organization-ID": str(org_id)},
    )

    assert resp.status_code == 403, resp.text
    assert resp.json()["detail"] == f"MCP tool requires 'admin' organization role: {method}"
    # Registered as a stub, but never invoked.
    assert calls[method] == []


@pytest.mark.parametrize("method", MUTATING)
def test_mutating_tools_allow_admin_membership(method: str, calls) -> None:
    user_id = uuid.uuid4()
    org_id = uuid.uuid4()
    client, repo = _client([_record(user_id, org_id, "admin")], user_id)

    resp = _rpc(
        client,
        method,
        {"task_id": "t-1", "title": "x", "status": "completed"},
        headers={"X-Organization-ID": str(org_id)},
    )

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["error"] is None
    assert body["result"] == {"ok": "should-not-run"}
    assert repo.calls == [user_id]
    # The stub (never the real tool) ran exactly once.
    assert calls[method] == [
        {"task_id": "t-1", "title": "x", "status": "completed"}
    ]


# ── 10. Alias canonicalization ───────────────────────────────────────────────

def test_tool_aliases_canonicalize_before_policy() -> None:
    assert mcp_route.TOOL_ALIASES == {
        "project_vision": "get_vision",
        "project_architecture": "get_architecture",
        "project_entities": "get_entities",
        "project_roadmap": "get_roadmap",
        # Phase 4N stdio-parity aliases.
        "all_skills": "get_all_skills",
        "project_status": "get_project_status",
        "development_rules": "get_development_rules",
        "search_project": "search_project_docs",
    }
    for alias, canonical in mcp_route.TOOL_ALIASES.items():
        assert mcp_route.TOOL_ALIASES.get(alias, alias) == canonical
        assert canonical not in mcp_route.MUTATING_TOOLS
        assert canonical not in mcp_route.TENANT_SCOPED_TOOLS
    # Policy sets are exactly the Phase 4H inventory.
    assert mcp_route.TENANT_SCOPED_TOOLS == {
        "check_deal_completeness",
        "check_deal_status",
        "check_deal_risks",
        "get_next_actions",
        "knowledge_revision",
    }
    assert mcp_route.MUTATING_TOOLS == set(MUTATING)
    # S1 legacy name remains a compatible alias of the mutating set.
    assert mcp_route.HTTP_BLOCKED_TOOLS == mcp_route.MUTATING_TOOLS


# ── 11. Anonymous requests are rejected by auth, not by policy ───────────────

def test_anonymous_tenant_scoped_call_is_rejected_before_dispatch(calls) -> None:
    user_id = uuid.uuid4()
    app = FastAPI(title="mcp-tenant-context-s1-anon")
    app.include_router(mcp_route.router)
    app.dependency_overrides[get_membership_repository] = lambda: FakeMembershipRepository(
        [_record(user_id, uuid.uuid4())]
    )
    app.dependency_overrides[get_mcp_policy] = lambda: FakeAllowAllPolicy()
    with TestClient(app) as client:  # no Authorization header
        resp = _rpc(client, STUB_STATUS, {"deal_id": "deal-11"})

    assert resp.status_code == 403, resp.text
    assert resp.json()["detail"] == "MCP authentication required. Please provide a valid Bearer token."
    assert calls[STUB_STATUS] == []


# ── 12. Global reads are unchanged in S1 ─────────────────────────────────────

def test_global_tool_needs_no_tenant(calls) -> None:
    user_id = uuid.uuid4()
    client, repo = _client([], user_id)

    resp = _rpc(client, GLOBAL_STUB)
    assert resp.status_code == 200, resp.text
    assert resp.json()["result"] == {"ok": "global"}
    assert repo.calls == [], "global read must not touch membership storage"

    # A tenant header on a global tool still asks the resolver to validate it,
    # so a malformed header is rejected consistently instead of being ignored.
    bad = _rpc(client, GLOBAL_STUB, headers={"X-Organization-ID": "not-a-uuid"})
    assert bad.status_code == 400, bad.text
    assert bad.json()["detail"] == "INVALID_ORGANIZATION_ID_FORMAT"
    assert len(calls[GLOBAL_STUB]) == 1
