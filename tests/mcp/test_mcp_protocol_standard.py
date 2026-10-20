"""Phase 3: standard MCP Streamable HTTP protocol tests (isolated, no DB)."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import backend.api.routes.mcp as mcp_route
import backend.api.routes.mcp_tools_bridge  # noqa: F401  (registers tools)
from backend.api.routes.auth_mcp import create_test_jwt_token
from mcp.server.memory_index import build_index
from mcp.server.tools import project_tools


@pytest.fixture()
def app() -> FastAPI:
    application = FastAPI()
    application.include_router(mcp_route.router)
    return application


@pytest.fixture()
def client(app: FastAPI) -> Iterator[TestClient]:
    token = create_test_jwt_token("protocol-user")
    with TestClient(app, headers={"Authorization": f"Bearer {token}"}) as c:
        yield c


@pytest.fixture(autouse=True)
def _isolated_index(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    (root / "docs").mkdir(parents=True)
    (root / "docs" / "a.md").write_text("# Alpha\n\nNeedle standard.\n", encoding="utf-8")
    idx = build_index(root, persist=False)
    monkeypatch.setattr(project_tools, "get_index", lambda **kwargs: idx)
    yield


def _call(client: TestClient, method: str, params=None, req_id=1, headers=None):
    return client.post(
        "/",
        json={"jsonrpc": "2.0", "method": method, "params": params or {}, "id": req_id},
        headers=headers or {},
    )


def test_initialize_negotiates_protocol_and_sets_session(client):
    res = _call(
        client,
        "initialize",
        {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "chatgpt", "version": "test"},
        },
    )
    body = res.json()
    assert body["result"]["protocolVersion"] == "2025-03-26"
    assert body["result"]["capabilities"]["tools"]["listChanged"] is False
    assert body["result"]["serverInfo"]["name"] == "realtoros-mcp"
    assert res.headers.get("Mcp-Session-Id")


def test_initialize_unknown_version_falls_back_to_latest(client):
    body = _call(client, "initialize", {"protocolVersion": "1999-01-01"}).json()
    assert body["result"]["protocolVersion"] == mcp_route.LATEST_PROTOCOL_VERSION


def test_notifications_initialized_returns_202(client):
    res = client.post(
        "/", json={"jsonrpc": "2.0", "method": "notifications/initialized"}
    )
    assert res.status_code == 202


def test_tools_list_has_names_descriptions_schemas(client):
    body = _call(client, "tools/list").json()["result"]
    tools = body["tools"]
    assert len(tools) == 37
    by_name = {tool["name"]: tool for tool in tools}
    assert {"search_project_memory", "get_project_document"} <= set(by_name)
    for tool in tools:
        assert tool["name"] and tool["description"]
        assert tool["inputSchema"]["type"] == "object"
    schema = by_name["search_project_memory"]["inputSchema"]
    assert schema["required"] == ["query"]
    assert set(schema["properties"]) == {"query", "limit", "offset", "kinds"}
    assert by_name["get_project_document"]["inputSchema"]["required"] == ["path"]


def test_read_only_profile_hides_mutating_tools(app):
    token = create_test_jwt_token("readonly-user", mcp_profile="read-only")
    with TestClient(app, headers={"Authorization": f"Bearer {token}"}) as c:
        tools = _call(c, "tools/list").json()["result"]["tools"]
        names = {t["name"] for t in tools}
        assert len(tools) == 34
        assert not ({"create_task", "update_task", "update_project_status"} & names)
        res = _call(c, "tools/call", {"name": "create_task", "arguments": {"title": "x"}})
        assert res.json()["error"]["code"] == -32601


def test_tools_call_search_and_get_document(client):
    res = _call(
        client,
        "tools/call",
        {"name": "search_project_memory", "arguments": {"query": "needle"}},
    )
    result = res.json()["result"]
    assert result["isError"] is False
    payload = json.loads(result["content"][0]["text"])
    assert payload["total"] == 1
    assert payload["items"][0]["path"] == "docs/a.md"

    res = _call(
        client,
        "tools/call",
        {"name": "get_project_document", "arguments": {"path": "docs/a.md"}},
    )
    result = res.json()["result"]
    assert result["isError"] is False
    assert "Needle standard" in json.loads(result["content"][0]["text"])["content"]


def _snapshot_state(path: Path):
    if not path.exists():
        return None
    raw = path.read_bytes()
    stat = path.stat()
    return (hashlib.sha256(raw).hexdigest(), stat.st_mtime_ns, stat.st_size)


def test_protocol_tool_call_does_not_touch_user_snapshot(client):
    docs_path = Path.home() / ".local" / "state" / "realtoros" / "mcp-memory" / "index.json"
    source_path = Path.home() / ".local" / "state" / "realtoros" / "mcp-memory" / "source-index.json"
    docs_before = _snapshot_state(docs_path)
    source_before = _snapshot_state(source_path)

    res = _call(
        client,
        "tools/call",
        {"name": "search_project_memory", "arguments": {"query": "needle"}},
    )
    assert res.json()["result"]["isError"] is False

    assert _snapshot_state(docs_path) == docs_before
    assert _snapshot_state(source_path) == source_before


def test_protocol_search_uses_module_get_index_patch(client, tmp_path, monkeypatch):
    root = tmp_path / "patched"
    (root / "docs").mkdir(parents=True)
    (root / "docs" / "a.md").write_text("# A\n\nNeedle patched.\n", encoding="utf-8")
    idx = build_index(root, persist=False)
    calls: list[bool] = []

    def _patched(**kwargs):
        calls.append(True)
        return idx

    monkeypatch.setattr(project_tools, "get_index", _patched)
    res = _call(
        client,
        "tools/call",
        {"name": "search_project_memory", "arguments": {"query": "needle"}},
    )
    payload = json.loads(res.json()["result"]["content"][0]["text"])
    assert calls
    assert payload["total"] == 1
    assert payload["items"][0]["path"] == "docs/a.md"


def test_tools_call_tool_error_and_unknown_tool(client):
    res = _call(
        client,
        "tools/call",
        {"name": "get_project_document", "arguments": {"path": "../x"}},
    )
    assert res.json()["result"]["isError"] is True

    res = _call(client, "tools/call", {"name": "nope", "arguments": {}})
    assert res.json()["error"]["code"] == -32602
    res = _call(client, "tools/call", {"name": "search_project_memory", "arguments": {"limit": 1}})
    assert res.json()["error"]["code"] == -32602


def test_invalid_jsonrpc_and_unknown_method(client):
    bad = client.post("/", content=b"{not json", headers={"Content-Type": "application/json"})
    assert bad.json()["error"]["code"] == -32700
    res = _call(client, "does/not/exist")
    assert res.json()["error"]["code"] == -32601


def test_unsupported_protocol_header_rejected(client):
    res = _call(client, "tools/list", headers={"MCP-Protocol-Version": "1999-01-01"})
    assert res.status_code == 400
    assert res.json()["error"]["code"] == -32600
    ok = _call(client, "tools/list", headers={"MCP-Protocol-Version": "2025-06-18"})
    assert ok.status_code == 200 and ok.json()["result"]["tools"]


def test_legacy_direct_dispatch_still_works(client):
    res = _call(client, "get_current_phase")
    assert "result" in res.json() and res.json()["error"] is None


def test_session_user_mismatch_is_rejected(app):
    a = TestClient(app, headers={"Authorization": f"Bearer {create_test_jwt_token('a')}"})
    b = TestClient(app, headers={"Authorization": f"Bearer {create_test_jwt_token('b')}"})
    sid = _call(a, "initialize", {"protocolVersion": "2025-06-18"}).headers["Mcp-Session-Id"]
    res = _call(b, "tools/list", headers={"Mcp-Session-Id": sid})
    assert res.status_code == 404
    assert res.json()["error"]["code"] == -32001


def test_session_delete_and_get_method(client):
    sid = _call(client, "initialize", {"protocolVersion": "2025-06-18"}).headers["Mcp-Session-Id"]
    assert client.delete("/", headers={"Mcp-Session-Id": sid}).status_code == 204
    assert _call(client, "tools/list", headers={"Mcp-Session-Id": sid}).status_code == 404
    assert client.get("/").status_code == 405
