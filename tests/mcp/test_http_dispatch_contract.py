"""Phase 4B HTTP dispatch contract tests for the backend MCP router.

Pins the JSON-RPC 2.0 behaviour of ``backend/api/routes/mcp.py``:

* sync tools dispatch normally;
* async tools are awaited (never returned as a coroutine / never serialized
  as "coroutine object");
* tool exceptions map to -32603 INTERNAL_ERROR for both sync and async, with
  a generic message (no exception text, no params, no traceback in logs);
* malformed params map to -32602 "Invalid params for <method>";
* unknown methods map to -32601 "Method not found" (no method inventory);
* Phase 4I: dispatch is fail-closed on classification — a name that does not
  classify as tenant/mutating/global is -32601 even when a callable is
  registered under it;
* the 9 canonical-but-unimplemented Phase 7 names map to -32601
  "Tool not implemented: <name>";
* anonymous requests are rejected with 403 before any JSON-RPC envelope;
* ``/tools/list`` is catalog-driven and only reports ``implemented: true``
  for names backed by a callable in ``MCP_TOOL_REGISTRY``.

Isolation: mounts ONLY the MCP router on a minimal FastAPI app (never
``backend.main``), auth requires a locally minted test JWT (no DB), stub tools
are injected directly into ``MCP_TOOL_REGISTRY`` and removed afterwards.
No DB, no network, no production tool is mutated.
"""

from __future__ import annotations

import inspect
import json
import logging
from collections.abc import Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import backend.api.mcp_policy as mcp_policy
import backend.api.routes.mcp as mcp_route
import backend.api.routes.mcp_tools_bridge  # noqa: F401  (populates the registry)

# Stub names live outside MCP_TOOL_CATALOG on purpose: they prove dispatch is
# registry-driven while /tools/list is catalog-driven.
SYNC_OK = "__test_sync_ok"
ASYNC_OK = "__test_async_ok"
SYNC_RAISE = "__test_sync_raise"
ASYNC_RAISE = "__test_async_raise"
NEEDS_ARG = "__test_needs_arg"
STUB_NAMES = (SYNC_OK, ASYNC_OK, SYNC_RAISE, ASYNC_RAISE, NEEDS_ARG)

UNAVAILABLE = (
    "get_project_identity",
    "get_project_context",
    "get_architecture_context",
    "get_adr_context",
    "get_implementation_status",
    "get_runtime_status",
    "get_product_pilot_status",
    "get_evidence",
    "search_project_context",
)


from backend.api.routes.auth_mcp import create_test_jwt_token


@pytest.fixture(scope="module")
def client() -> Iterator[TestClient]:
    app = FastAPI(title="mcp-http-dispatch-contract")
    app.include_router(mcp_route.router)
    token = create_test_jwt_token("test-user-phase4b")
    with TestClient(app, headers={"Authorization": f"Bearer {token}"}) as test_client:
        yield test_client


@pytest.fixture(scope="module")
def anon_client(client: TestClient) -> Iterator[TestClient]:
    """Same app, NO Authorization header (auth must reject before dispatch)."""
    with TestClient(client.app) as test_client:
        yield test_client


@pytest.fixture()
def stub_tools(monkeypatch: pytest.MonkeyPatch):
    """Register sync/async success and failure stubs; always clean up.

    Phase 4I dispatch is fail-closed on unclassified method names, so these
    out-of-catalog stub names are classified as global reads *for the duration
    of the test only* via ``monkeypatch`` — production policy sets are never
    edited.
    """
    monkeypatch.setattr(
        mcp_policy,
        "GLOBAL_READ_TOOLS",
        mcp_policy.GLOBAL_READ_TOOLS | frozenset(STUB_NAMES),
    )

    def _sync_ok():
        return {"ok": True}

    async def _async_ok():
        return {"ok": "async"}

    def _sync_raise():
        raise RuntimeError("sync boom")

    async def _async_raise():
        raise RuntimeError("async boom")

    def _needs_arg(deal_id: str):
        return {"deal_id": deal_id}

    stubs = {
        SYNC_OK: _sync_ok,
        ASYNC_OK: _async_ok,
        SYNC_RAISE: _sync_raise,
        ASYNC_RAISE: _async_raise,
        NEEDS_ARG: _needs_arg,
    }
    mcp_route.MCP_TOOL_REGISTRY.update(stubs)
    try:
        yield stubs
    finally:
        for name in STUB_NAMES:
            mcp_route.MCP_TOOL_REGISTRY.pop(name, None)


def _rpc(client: TestClient, method: str, params: dict | None = None, req_id: int = 1) -> dict:
    response = client.post(
        "/",
        json={
            "jsonrpc": "2.0",
            "id": req_id,
            "method": method,
            "params": params or {},
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


# ── Dispatch ────────────────────────────────────────────────────────────────

def test_sync_tool_returns_result(client: TestClient, stub_tools) -> None:
    body = _rpc(client, SYNC_OK)
    assert body["jsonrpc"] == "2.0"
    assert body["error"] is None
    assert body["result"] == {"ok": True}
    assert body["id"] == 1


def test_async_tool_is_awaited_and_serialized(client: TestClient, stub_tools) -> None:
    body = _rpc(client, ASYNC_OK, req_id=2)
    assert body["error"] is None, body["error"]
    result = body["result"]
    # The handler must await the coroutine before building the JSON-RPC
    # envelope: a dict, never a coroutine or its repr.
    assert isinstance(result, dict)
    assert not inspect.iscoroutine(result)
    assert result == {"ok": "async"}
    assert json.dumps(result) == '{"ok": "async"}'
    assert "coroutine" not in json.dumps(body).lower()


def test_sync_tool_exception_maps_to_internal_error(
    client: TestClient, stub_tools, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.ERROR, logger=mcp_route.__name__)
    body = _rpc(client, SYNC_RAISE, req_id=7)
    assert body["result"] is None
    assert body["error"]["code"] == -32603
    assert body["error"]["message"] == "Internal error"
    # Request id survives the error envelope.
    assert body["id"] == 7
    # SEC-01D: no exception text, no params echo, no extra data blob.
    serialized = json.dumps(body)
    assert "sync boom" not in serialized
    assert "params" not in body["error"]
    assert "data" not in body["error"]
    # Logs carry the failure class only: no message, no traceback.
    assert "RuntimeError" in caplog.text
    assert "sync boom" not in caplog.text
    assert "Traceback" not in caplog.text


def test_async_tool_exception_maps_to_internal_error(
    client: TestClient, stub_tools, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.ERROR, logger=mcp_route.__name__)
    body = _rpc(client, ASYNC_RAISE, req_id=8)
    assert body["result"] is None
    assert body["error"]["code"] == -32603
    assert body["error"]["message"] == "Internal error"
    assert body["id"] == 8
    serialized = json.dumps(body)
    assert "async boom" not in serialized
    assert "params" not in body["error"]
    assert "data" not in body["error"]
    assert "RuntimeError" in caplog.text
    assert "async boom" not in caplog.text
    assert "Traceback" not in caplog.text


def test_unknown_method_returns_32601_method_not_found(client: TestClient) -> None:
    body = _rpc(client, "definitely_not_a_tool", req_id=9)
    assert body["error"]["code"] == -32601
    assert body["error"]["message"] == "Method not found: definitely_not_a_tool"
    assert body["id"] == 9
    # SEC-01D: no registry/method inventory leak.
    assert "data" not in body["error"]
    assert "available_methods" not in json.dumps(body)


def test_registered_but_unclassified_method_is_rejected_before_invocation(
    client: TestClient,
) -> None:
    """Phase 4I: a registry entry alone never makes a method callable."""
    invoked: list[dict] = []

    def _unclassified(**kwargs) -> dict:
        invoked.append(kwargs)
        return {"ok": "must-not-run"}

    mcp_route.MCP_TOOL_REGISTRY["__test_unclassified"] = _unclassified
    try:
        body = _rpc(client, "__test_unclassified", params={"x": "y"}, req_id=14)
    finally:
        mcp_route.MCP_TOOL_REGISTRY.pop("__test_unclassified", None)

    assert body["error"] == {
        "code": -32601,
        "message": "Method not found: __test_unclassified",
    }
    assert body["id"] == 14
    assert invoked == [], "an unclassified callable must never be invoked"


def test_invalid_params_returns_32602_without_echoing_values(
    client: TestClient, stub_tools
) -> None:
    # Missing the required kwarg.
    missing = _rpc(client, NEEDS_ARG, params={}, req_id=10)
    assert missing["result"] is None
    assert missing["error"]["code"] == -32602
    assert missing["error"]["message"] == f"Invalid params for {NEEDS_ARG}"
    assert missing["id"] == 10
    assert "data" not in missing["error"]

    # Wrong kwarg name and a secret-looking value: neither may be echoed.
    wrong = _rpc(client, NEEDS_ARG, params={"secret_value": "s3cr3t-token"}, req_id=11)
    assert wrong["error"]["code"] == -32602
    assert wrong["id"] == 11
    serialized = json.dumps(wrong)
    assert "s3cr3t-token" not in serialized
    assert "secret_value" not in serialized
    assert "deal_id" not in serialized
    assert "missing" not in serialized.lower()
    assert "data" not in wrong["error"]


def test_malformed_params_type_returns_32602(client: TestClient, stub_tools) -> None:
    # JSON-RPC allows a positional array; tools here are keyword-only, so it
    # is invalid params (-32602), not an internal error (-32603).
    response = client.post(
        "/",
        json={"jsonrpc": "2.0", "id": 12, "method": NEEDS_ARG, "params": ["s3cr3t"]},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["error"]["code"] == -32602
    assert body["id"] == 12
    assert "s3cr3t" not in json.dumps(body)


def test_valid_params_still_dispatch(client: TestClient, stub_tools) -> None:
    # Validation must not reject well-formed calls.
    body = _rpc(client, NEEDS_ARG, params={"deal_id": "deal-1"}, req_id=13)
    assert body["error"] is None, body["error"]
    assert body["result"] == {"deal_id": "deal-1"}
    assert body["id"] == 13


def test_anonymous_request_is_403_before_dispatch(anon_client: TestClient) -> None:
    response = anon_client.post(
        "/",
        json={"jsonrpc": "2.0", "id": 1, "method": "definitely_not_a_tool", "params": {}},
    )
    assert response.status_code == 403, response.text
    # Auth rejection happens before the JSON-RPC envelope is built.
    body = response.json()
    assert "jsonrpc" not in body
    assert "result" not in body
    assert isinstance(body.get("detail"), str)


@pytest.mark.parametrize("name", UNAVAILABLE)
def test_unavailable_tool_returns_32601_not_implemented(client: TestClient, name: str) -> None:
    assert name not in mcp_route.MCP_TOOL_REGISTRY, "unavailable tools must stay unregistered"
    body = _rpc(client, name)
    assert body["result"] is None
    assert body["error"]["code"] == -32601
    assert body["error"]["message"] == f"Tool not implemented: {name}"


# ── /tools/list honesty ─────────────────────────────────────────────────────

def test_tools_list_marks_knowledge_revision_implemented(client: TestClient) -> None:
    response = client.get("/tools/list")
    assert response.status_code == 200
    body = response.json()
    by_name = {tool["name"]: tool for tool in body["tools"]}

    assert "knowledge_revision" in by_name
    assert by_name["knowledge_revision"]["implemented"] is True

    # Backward-compatible fields survive.
    for tool in body["tools"]:
        assert set(tool) >= {"name", "description", "category", "implemented"}
        assert isinstance(tool["implemented"], bool)


def test_tools_list_never_reports_non_callable_as_implemented(client: TestClient) -> None:
    body = client.get("/tools/list").json()
    registry = mcp_route.MCP_TOOL_REGISTRY

    for tool in body["tools"]:
        if tool["implemented"]:
            assert callable(registry.get(tool["name"])), (
                f"{tool['name']} advertised implemented without a callable"
            )
        else:
            assert not callable(registry.get(tool["name"]))

    implemented = sum(1 for tool in body["tools"] if tool["implemented"])
    assert body["total"] == len(body["tools"])
    assert body["implemented"] == implemented
    assert body["unavailable"] == body["total"] - implemented
    assert set(UNAVAILABLE) <= {t["name"] for t in body["tools"] if not t["implemented"]}


def test_tools_list_aliases_share_canonical_callables(client: TestClient) -> None:
    body = client.get("/tools/list").json()
    by_name = {tool["name"]: tool for tool in body["tools"]}
    registry = mcp_route.MCP_TOOL_REGISTRY

    aliases = {
        "project_vision": "get_vision",
        "project_architecture": "get_architecture",
        "project_entities": "get_entities",
        "project_roadmap": "get_roadmap",
    }
    for alias, canonical in aliases.items():
        assert by_name[alias]["implemented"] is True
        assert registry[alias] is registry[canonical], (
            f"{alias} must be the SAME callable as {canonical}, not a new one"
        )


def test_tools_list_is_catalog_driven_not_registry_driven(client: TestClient, stub_tools) -> None:
    names = {tool["name"] for tool in client.get("/tools/list").json()["tools"]}
    assert not (set(STUB_NAMES) & names), "stub tools outside the catalog must not be advertised"


# ── Phase 4N: HTTP/stdio memory-tool parity ────────────────────────────────

PHASE4N_MEMORY_TOOLS = (
    "get_current_phase",
    "get_completed_work",
    "get_remaining_tasks",
    "get_blocked_work",
    "get_next_task",
)

PHASE4N_ALIASES = {
    "all_skills": "get_all_skills",
    "project_status": "get_project_status",
    "development_rules": "get_development_rules",
    "search_project": "search_project_docs",
}


@pytest.mark.parametrize("name", PHASE4N_MEMORY_TOOLS)
def test_memory_tools_dispatch_over_http(client: TestClient, name: str) -> None:
    """Each FastMCP-free memory tool is reachable and returns an envelope."""
    body = _rpc(client, name)
    assert body["error"] is None, body
    result = body["result"]
    assert isinstance(result, dict)
    assert "fact" in result, result
    assert "status" in result, result
    assert result["fact"] in {
        "current_phase",
        "completed_work",
        "remaining_tasks",
        "blocked_work",
        "next_task",
    }


@pytest.mark.parametrize(("alias", "canonical"), PHASE4N_ALIASES.items())
def test_stdio_parity_aliases_return_canonical_result(
    client: TestClient, alias: str, canonical: str
) -> None:
    """The four stdio-parity aliases are the SAME callables and same results."""
    registry = mcp_route.MCP_TOOL_REGISTRY
    assert registry[alias] is registry[canonical], (
        f"{alias} must be the SAME callable as {canonical}, not a new one"
    )
    catalog = set(mcp_route.MCP_TOOL_CATALOG)
    assert {alias, canonical} <= catalog

    params = {"query": "architecture"} if alias == "search_project" else {}
    alias_body = _rpc(client, alias, params=params)
    canonical_body = _rpc(client, canonical, params=params)
    assert alias_body["error"] is None, alias_body
    assert canonical_body["error"] is None, canonical_body
    assert alias_body["result"] == canonical_body["result"]


@pytest.mark.parametrize("name", (*PHASE4N_MEMORY_TOOLS, *PHASE4N_ALIASES))
def test_new_http_tools_require_auth(anon_client: TestClient, name: str) -> None:
    response = anon_client.post(
        "/",
        json={"jsonrpc": "2.0", "id": 1, "method": name, "params": {}},
    )
    assert response.status_code == 403, response.text
    body = response.json()
    assert "jsonrpc" not in body
    assert "result" not in body


def test_phase4n_catalog_inventory_is_exact(client: TestClient) -> None:
    """46 catalog = 37 callable + 9 unavailable; no duplicate names."""
    body = client.get("/tools/list").json()
    names = [tool["name"] for tool in body["tools"]]
    assert len(names) == 46
    assert len(set(names)) == 46
    assert body["total"] == 46
    assert body["implemented"] == 37
    assert body["unavailable"] == 9

    by_name = {tool["name"]: tool for tool in body["tools"]}
    for name in (*PHASE4N_MEMORY_TOOLS, *PHASE4N_ALIASES):
        assert by_name[name]["implemented"] is True, name
        assert callable(mcp_route.MCP_TOOL_REGISTRY.get(name)), name

    for name in (*PHASE4N_MEMORY_TOOLS, *PHASE4N_ALIASES):
        assert name in mcp_route.MCP_TOOL_CATALOG

