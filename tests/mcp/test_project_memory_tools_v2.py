"""Phase 2: HTTP/stdio registration and lifecycle for memory tools."""

from __future__ import annotations

import ast
import json
import os
import subprocess
from pathlib import Path

import pytest

from mcp.server import memory_index
from mcp.server.memory_index import build_index, get_index, reset_index_cache
from mcp.server.source_index import build_source_index


@pytest.fixture(autouse=True)
def _clear_cache():
    reset_index_cache()
    yield
    reset_index_cache()


def _docs(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "docs").mkdir(parents=True)
    (root / "docs" / "a.md").write_text("# Alpha\n\nNeedle unicode тест.\n", encoding="utf-8")
    (root / "docs" / "b.md").write_text("# Beta\n\nSecond needle.\n", encoding="utf-8")
    (root / "README.md").write_text("# Root\n\nNeedle root.\n", encoding="utf-8")
    return root


def test_http_registry_and_policy(monkeypatch):
    from backend.api.routes import mcp as mcp_route
    from backend.api.routes import mcp_tools_bridge
    from backend.api import mcp_policy

    registry = mcp_route.MCP_TOOL_REGISTRY
    for name in ("search_project_memory", "get_project_document"):
        assert callable(registry.get(name))
        assert name in mcp_route.MCP_TOOL_CATALOG
        assert name in mcp_policy.GLOBAL_READ_TOOLS
        assert name in mcp_tools_bridge.PROJECT_TOOL_NAMES
    assert len(mcp_route.MCP_TOOL_CATALOG) == 46
    assert len(registry) == 37
    assert len(mcp_policy.GLOBAL_READ_TOOLS) == 29


def test_tool_surface_decomposition():
    from backend.api import mcp_policy
    from backend.api.routes import mcp as mcp_route
    from backend.api.routes import mcp_tools_bridge

    main_py = Path(__file__).resolve().parents[2] / "mcp" / "server" / "main.py"
    tree = ast.parse(main_py.read_text(encoding="utf-8"))
    stdio = {
        node.name
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        for dec in node.decorator_list
        if isinstance(dec, ast.Attribute) and dec.attr == "tool"
    }
    aliases = set(mcp_policy.TOOL_ALIASES)
    targets = set(mcp_policy.TOOL_ALIASES.values())
    registry = set(mcp_route.MCP_TOOL_REGISTRY)
    catalog = set(mcp_route.MCP_TOOL_CATALOG)
    unavailable = catalog - registry

    assert len(stdio) == 29
    assert len(aliases) == 8
    assert len(unavailable) == 9
    assert aliases <= stdio
    assert len(stdio - aliases) == 21
    assert targets.isdisjoint(stdio)
    assert registry == stdio | targets
    assert catalog == registry | unavailable
    assert {"search_project_memory", "get_project_document"} <= stdio
    assert {"search_project_memory", "get_project_document"} <= set(
        mcp_tools_bridge.PROJECT_TOOL_NAMES
    )
    assert {"search_project_memory", "get_project_document"} <= set(
        mcp_policy.GLOBAL_READ_TOOLS
    )
    assert not (
        {"search_project_memory", "get_project_document"} & mcp_policy.MUTATING_TOOLS
    )


def test_stdio_registry_and_arity():
    main_py = Path(__file__).resolve().parents[2] / "mcp" / "server" / "main.py"
    tree = ast.parse(main_py.read_text(encoding="utf-8"))
    funcs = {
        node.name: node
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    assert "search_project_memory" in funcs
    assert "get_project_document" in funcs
    assert [a.arg for a in funcs["search_project_memory"].args.args] == [
        "query",
        "limit",
        "offset",
        "kinds",
    ]
    assert [a.arg for a in funcs["get_project_document"].args.args] == ["path"]


def test_search_tool_result_and_provenance(tmp_path, monkeypatch):
    from mcp.server.tools import project_tools

    root = _docs(tmp_path)
    idx = build_index(root, persist=False)
    monkeypatch.setattr(project_tools, "get_index", lambda **kwargs: idx)

    raw = project_tools.search_project_memory("needle", limit=2, offset=0)
    data = json.loads(raw)
    assert data["total"] == 3
    assert len(data["items"]) == 2
    assert data["index"]["freshness"] == "UNKNOWN"
    assert data["index"]["verified_against_sources"] is False
    assert data["index"]["docs_freshness"] == "UNKNOWN"
    assert data["index"]["code_freshness"] in {"FRESH", "STALE"}
    for item in data["items"]:
        assert item["source_status"] == "INDEXED"
        assert item["evidence_level"] == "DOCUMENT_ONLY"
        assert "provenance" in item
        assert (root / item["path"]).is_file()
        assert len(item["sha256"]) == 64
        assert "snippet" in item and "line" in item and "heading" in item


def test_search_tool_validation_errors(tmp_path, monkeypatch):
    from mcp.server.tools import project_tools

    root = _docs(tmp_path)
    idx = build_index(root, persist=False)
    monkeypatch.setattr(project_tools, "get_index", lambda **kwargs: idx)
    for kwargs in ({"limit": 0}, {"limit": 101}, {"offset": -1}, {"query": ""}):
        data = json.loads(project_tools.search_project_memory(**{"query": "x", **kwargs}))
        assert data["error"]["code"] == "INVALID_PARAMS"


def test_get_document_tool_and_traversal(tmp_path, monkeypatch):
    from mcp.server.tools import project_tools

    root = _docs(tmp_path)
    idx = build_index(root, persist=False)
    monkeypatch.setattr(project_tools, "get_index", lambda **kwargs: idx)

    ok = json.loads(project_tools.get_project_document("docs/a.md"))
    assert "Needle unicode" in ok["content"]
    assert ok["source_status"] == "INDEXED"

    bad = json.loads(project_tools.get_project_document("../etc/passwd"))
    assert bad["error"]["code"] == "PATH_NOT_ALLOWED"
    missing = json.loads(project_tools.get_project_document("docs/nope.md"))
    assert missing["error"]["code"] == "NOT_FOUND"


def test_get_document_stale_content_is_not_returned(tmp_path, monkeypatch):
    from mcp.server.tools import project_tools

    root = _docs(tmp_path)
    idx = build_index(root, persist=False)
    path = root / "docs" / "a.md"
    stat = path.stat()
    raw = path.read_bytes()
    path.write_bytes(raw[:-1] + (b"X" if raw[-1:] != b"X" else b"Y"))
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    monkeypatch.setattr(project_tools, "get_index", lambda **kwargs: idx)

    result = json.loads(project_tools.get_project_document("docs/a.md"))
    assert result["error"]["code"] == "STALE_CONTENT"


def test_get_project_document_uses_readonly_index(tmp_path, monkeypatch):
    from mcp.server.tools import project_tools

    root = _docs(tmp_path)
    idx = build_index(root, persist=False)
    seen = {}

    def _get_index(**kwargs):
        seen.update(kwargs)
        return idx

    monkeypatch.setattr(project_tools, "get_index", _get_index)
    ok = json.loads(project_tools.get_project_document("docs/a.md"))
    assert "Needle unicode" in ok["content"]
    assert seen == {"persist": False}


def test_document_read_does_not_rewrite_dirty_snapshot(tmp_path, monkeypatch):
    from mcp.server.tools import project_tools

    root = _docs(tmp_path)
    state = tmp_path / "state" / "index.json"
    reset_index_cache()
    get_index(root, state, persist=True)
    assert state.exists()

    path = root / "docs" / "a.md"
    path.write_text("# Alpha\n\nNeedle changed after index.\n", encoding="utf-8")
    before = (state.read_bytes(), state.stat().st_mtime_ns)
    reset_index_cache()
    monkeypatch.setattr(
        project_tools,
        "get_index",
        lambda **kwargs: get_index(root, state, **kwargs),
    )

    result = json.loads(project_tools.get_project_document("docs/a.md"))
    assert "Needle changed after index" in result["content"]
    after = (state.read_bytes(), state.stat().st_mtime_ns)
    assert after == before


def _mixed_tree(tmp_path: Path):
    root = _docs(tmp_path)
    (root / "backend" / "migrations" / "versions").mkdir(parents=True)
    (root / "tests").mkdir()
    (root / "backend" / "app.py").write_text(
        "def needle_code():\n    return 'Needle code'\n", encoding="utf-8"
    )
    (root / "backend" / "migrations" / "versions" / "001.py").write_text(
        "def upgrade():\n    # Needle migration\n    pass\n", encoding="utf-8"
    )
    (root / "tests" / "test_mixed.py").write_text(
        "def test_needle():\n    assert 'Needle test'\n", encoding="utf-8"
    )
    (root / "backend" / "config.py").write_text(
        "NEEDLE = 'Needle config'\n", encoding="utf-8"
    )
    return root, build_index(root, persist=False), build_source_index(root, persist=False)


def test_search_default_is_docs_only_and_backward_compatible(tmp_path, monkeypatch):
    from mcp.server.tools import project_tools

    root, docs, source = _mixed_tree(tmp_path)
    monkeypatch.setattr(project_tools, "get_index", lambda **kwargs: docs)
    monkeypatch.setattr(project_tools, "get_source_index", lambda root, **kwargs: source)
    data = json.loads(project_tools.search_project_memory("needle"))
    assert data["source_scope"] == "ALLOWLISTED_DOCS"
    assert all(item["kind"] == "doc" for item in data["items"])
    assert all(item["evidence_level"] == "DOCUMENT_ONLY" for item in data["items"])
    assert data["indices"]["source"] is None
    assert data["index_status"] == "COMPLETE"


def test_explicit_kinds_and_evidence_levels(tmp_path, monkeypatch):
    from mcp.server.tools import project_tools

    root, docs, source = _mixed_tree(tmp_path)
    monkeypatch.setattr(project_tools, "get_index", lambda **kwargs: docs)
    monkeypatch.setattr(project_tools, "get_source_index", lambda root, **kwargs: source)

    code = json.loads(project_tools.search_project_memory("needle", kinds="code"))
    assert code["items"] and all(item["kind"] == "code" for item in code["items"])
    assert all(item["evidence_level"] == "IMPLEMENTATION_FACT" for item in code["items"])
    assert code["source_scope"] == "ALLOWLISTED_SOURCE"

    migration = json.loads(project_tools.search_project_memory("needle", kinds=["migration"]))
    assert all(item["kind"] == "migration" for item in migration["items"])
    assert all(item["evidence_level"] == "SCHEMA_CONTRACT" for item in migration["items"])

    test_source = json.loads(project_tools.search_project_memory("needle", kinds=["test"]))
    assert all(item["evidence_level"] == "TEST_SOURCE" for item in test_source["items"])

    config = json.loads(project_tools.search_project_memory("needle", kinds=["config"]))
    assert all(item["evidence_level"] == "CONFIGURATION_CONTRACT" for item in config["items"])


def test_mixed_search_symbol_lines_dedup_and_pagination(tmp_path, monkeypatch):
    from mcp.server.tools import project_tools

    root, docs, source = _mixed_tree(tmp_path)
    monkeypatch.setattr(project_tools, "get_index", lambda **kwargs: docs)
    monkeypatch.setattr(project_tools, "get_source_index", lambda root, **kwargs: source)
    first = json.loads(project_tools.search_project_memory("needle", kinds=["doc", "code", "migration", "test", "config"], limit=3))
    second = json.loads(project_tools.search_project_memory("needle", kinds=["doc", "code", "migration", "test", "config"], limit=3, offset=3))
    assert first["total"] == 7
    assert len(first["items"]) == 3 and len(second["items"]) == 3
    keys = [(i["path"], i["kind"], i["line"], i.get("symbol") or i.get("heading")) for i in first["items"] + second["items"]]
    assert len(keys) == len(set(keys))
    code = next(i for i in first["items"] + second["items"] if i["kind"] == "code")
    assert code["symbol"] == "needle_code"
    assert code["line_start"] == 1 and code["line_end"] == 2
    assert code["evidence_level"] == "IMPLEMENTATION_FACT"


def test_invalid_kinds_rejected(tmp_path, monkeypatch):
    from mcp.server.tools import project_tools

    root, docs, source = _mixed_tree(tmp_path)
    monkeypatch.setattr(project_tools, "get_index", lambda **kwargs: docs)
    monkeypatch.setattr(project_tools, "get_source_index", lambda root, **kwargs: source)
    for kinds in ("bogus", [], ["doc", "bogus"], 3, {"doc"}):
        data = json.loads(project_tools.search_project_memory("needle", kinds=kinds))
        assert data["error"]["code"] == "INVALID_PARAMS"


def test_source_unavailable_is_explicit_partial(tmp_path, monkeypatch):
    from mcp.server.tools import project_tools

    root, docs, source = _mixed_tree(tmp_path)
    monkeypatch.setattr(project_tools, "get_index", lambda **kwargs: docs)
    monkeypatch.setattr(project_tools, "get_source_index", lambda root, **kwargs: (_ for _ in ()).throw(RuntimeError("source down")))
    mixed = json.loads(project_tools.search_project_memory("needle", kinds=["doc", "code"]))
    assert mixed["partial"] is True
    assert mixed["index_status"] == "PARTIAL"
    assert mixed["indices"]["source"]["available"] is False
    assert mixed["items"]

    only = json.loads(project_tools.search_project_memory("needle", kinds=["code"]))
    assert only["error"]["code"] == "SOURCE_INDEX_UNAVAILABLE"


def test_same_size_source_mutation_not_returned(tmp_path, monkeypatch):
    from mcp.server.tools import project_tools

    root, docs, source = _mixed_tree(tmp_path)
    monkeypatch.setattr(project_tools, "get_index", lambda **kwargs: docs)
    monkeypatch.setattr(project_tools, "get_source_index", lambda root, **kwargs: source)
    path = root / "backend" / "app.py"
    stat = path.stat()
    raw = path.read_bytes()
    path.write_bytes(raw[:-1] + (b"X" if raw[-1:] != b"X" else b"Y"))
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    data = json.loads(project_tools.search_project_memory("needle", kinds=["code"]))
    assert data["total"] == 0
    assert all(item["path"] != "backend/app.py" for item in data["items"])


def test_secret_redaction_remains_effective(tmp_path, monkeypatch):
    from mcp.server.tools import project_tools

    root, docs, source = _mixed_tree(tmp_path)
    (root / "backend" / "leak.py").write_text("SECRET_KEY = 'abcdefghijklmnop1234'\nNEEDLE = 1\n", encoding="utf-8")
    source = build_source_index(root, persist=False)
    monkeypatch.setattr(project_tools, "get_index", lambda **kwargs: docs)
    monkeypatch.setattr(project_tools, "get_source_index", lambda root, **kwargs: source)
    data = json.loads(project_tools.search_project_memory("needle", kinds=["code"]))
    assert "abcdefghijklmnop1234" not in json.dumps(data)
    assert all(item["path"] != "backend/leak.py" or "abcdefghijklmnop1234" not in item["snippet"] for item in data["items"])


def test_dirty_and_untracked_source_provenance_visible(tmp_path, monkeypatch):
    from mcp.server.tools import project_tools

    root, docs, source = _mixed_tree(tmp_path)
    subprocess.run(["git", "-C", str(root), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(root), "config", "user.email", "p2@example.test"], check=True)
    subprocess.run(["git", "-C", str(root), "config", "user.name", "P2"], check=True)
    subprocess.run(["git", "-C", str(root), "add", "."], check=True)
    subprocess.run(["git", "-C", str(root), "commit", "-q", "-m", "base"], check=True)
    source = build_source_index(root, persist=False)
    (root / "backend" / "app.py").write_text("def needle_code():\n    return 'Dirty needle'\n", encoding="utf-8")
    (root / "tests" / "untracked.py").write_text("NEEDLE = 'untracked'\n", encoding="utf-8")
    source = build_source_index(root, persist=False)
    monkeypatch.setattr(project_tools, "get_index", lambda **kwargs: docs)
    monkeypatch.setattr(project_tools, "get_source_index", lambda root, **kwargs: source)
    data = json.loads(project_tools.search_project_memory("needle", kinds=["code"]))
    dirty = next(item for item in data["items"] if item["path"] == "backend/app.py")
    assert dirty["provenance"]["state"] == "DIRTY"
    assert dirty["commit"] is None
    untracked = json.loads(project_tools.search_project_memory("needle", kinds=["test"]))
    assert any(item["provenance"]["state"] == "UNTRACKED" for item in untracked["items"])


def test_stale_source_status_is_explicit(tmp_path, monkeypatch):
    from mcp.server.tools import project_tools

    root, docs, source = _mixed_tree(tmp_path)
    subprocess.run(["git", "-C", str(root), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(root), "config", "user.email", "p2@example.test"], check=True)
    subprocess.run(["git", "-C", str(root), "config", "user.name", "P2"], check=True)
    subprocess.run(["git", "-C", str(root), "add", "."], check=True)
    subprocess.run(["git", "-C", str(root), "commit", "-q", "-m", "base"], check=True)
    source = build_source_index(root, persist=False)
    (root / "backend" / "app.py").write_text("def needle_code():\n    return 'Changed needle'\n", encoding="utf-8")
    monkeypatch.setattr(project_tools, "get_index", lambda **kwargs: docs)
    monkeypatch.setattr(project_tools, "get_source_index", lambda root, **kwargs: source)
    data = json.loads(project_tools.search_project_memory("needle", kinds=["doc", "code"]))
    assert data["partial"] is False
    assert data["indices"]["source"]["freshness"] == "STALE"
    assert data["freshness"]["source"] == "STALE"
    assert all(item["path"] != "backend/app.py" for item in data["items"] if item["kind"] == "code")


def test_code_search_uses_memory_only_source_index(tmp_path, monkeypatch):
    from mcp.server.tools import project_tools

    root, docs, source = _mixed_tree(tmp_path)
    captured = {}

    def _source(root, **kwargs):
        captured.update(kwargs)
        return source

    monkeypatch.setattr(project_tools, "get_index", lambda **kwargs: docs)
    monkeypatch.setattr(project_tools, "get_source_index", _source)
    data = json.loads(project_tools.search_project_memory("needle", kinds=["code"]))
    assert data["items"]
    assert captured.get("persist") is False
    # Isolation check on the *test* snapshot path (never the user's real state,
    # which legitimately exists once the sanctioned writer has published).
    isolated_source = Path(os.environ["REALTOROS_MCP_SOURCE_INDEX"])
    assert not isolated_source.exists()


def test_lifecycle_reuses_cache_until_sources_change(tmp_path):
    root = _docs(tmp_path)
    state = tmp_path / "state" / "index.json"
    first = get_index(root, state, persist=True)
    second = get_index(root, state)
    assert first is second

    (root / "docs" / "a.md").write_text("# Alpha\n\nChanged content needle.\n", encoding="utf-8")
    third = get_index(root, state)
    assert third is not first
    assert "Changed content" in third.get_document("docs/a.md")["content"]


def test_corrupt_and_foreign_snapshot_are_rejected(tmp_path):
    root = _docs(tmp_path / "one")
    state = tmp_path / "state" / "index.json"
    state.parent.mkdir(parents=True)
    state.write_text("{not json", encoding="utf-8")
    built = get_index(root, state, persist=False)
    assert built.counts["included"] == 3

    other = _docs(tmp_path / "two")
    foreign = build_index(other, persist=False)
    state.write_text(json.dumps(foreign.to_dict()), encoding="utf-8")
    reset_index_cache()
    rebuilt = get_index(root, state, persist=False)
    assert rebuilt.root == root.resolve()
    assert rebuilt.counts["included"] == 3


def _isolated_state(tmp_path: Path, monkeypatch) -> Path:
    """Redirect both default snapshots to temporary files and prove the redirect."""
    from mcp.server import memory_index

    state_dir = tmp_path / "state"
    docs_state = state_dir / "index.json"
    source_state = state_dir / "source-index.json"
    monkeypatch.setenv("REALTOROS_MCP_MEMORY_INDEX", str(docs_state))
    monkeypatch.setenv("REALTOROS_MCP_SOURCE_INDEX", str(source_state))
    assert memory_index.default_index_path() == docs_state
    return docs_state


def test_doc_search_requests_non_persisting_index(tmp_path, monkeypatch):
    """Document search must never request a persisting rebuild."""
    from mcp.server.tools import project_tools

    root = _docs(tmp_path)
    _isolated_state(tmp_path, monkeypatch)
    idx = build_index(root, persist=False)
    captured: dict[str, object] = {}

    def _get_index(**kwargs):
        captured.update(kwargs)
        return idx

    monkeypatch.setattr(project_tools, "get_index", _get_index)
    json.loads(project_tools.search_project_memory("needle"))

    assert captured == {"persist": False}


def test_doc_search_does_not_create_snapshot(tmp_path, monkeypatch):
    """Search on a missing snapshot stays in memory and writes nothing."""
    from mcp.server.tools import project_tools

    root = _docs(tmp_path)
    docs_state = _isolated_state(tmp_path, monkeypatch)
    source_state = Path(os.environ["REALTOROS_MCP_SOURCE_INDEX"])
    assert not docs_state.exists()
    reset_index_cache()
    monkeypatch.setattr(
        project_tools,
        "get_index",
        lambda **kwargs: get_index(root, docs_state, **kwargs),
    )

    data = json.loads(project_tools.search_project_memory("needle"))

    assert data["total"] == 3
    assert not docs_state.exists()
    assert not source_state.exists()


def test_doc_search_does_not_rewrite_existing_snapshot(tmp_path, monkeypatch):
    """An existing snapshot survives a search even when sources changed."""
    from mcp.server.tools import project_tools

    root = _docs(tmp_path)
    docs_state = _isolated_state(tmp_path, monkeypatch)
    reset_index_cache()
    get_index(root, docs_state, persist=True)
    assert docs_state.exists()

    (root / "docs" / "a.md").write_text("# Alpha\n\nNeedle changed after index.\n", encoding="utf-8")
    reset_index_cache()
    before = (docs_state.read_bytes(), docs_state.stat().st_mtime_ns)
    monkeypatch.setattr(
        project_tools,
        "get_index",
        lambda **kwargs: get_index(root, docs_state, **kwargs),
    )

    data = json.loads(project_tools.search_project_memory("needle"))

    assert data["total"] == 3
    after = (docs_state.read_bytes(), docs_state.stat().st_mtime_ns)
    assert after == before


# ── reader contract (Stage C): origin + snapshot state ─────────────────


def _read_docs(tmp_path, monkeypatch, *, snapshot: str):
    """Wire project_tools to a temp index built with a given snapshot situation."""
    from mcp.server.tools import project_tools

    root = _docs(tmp_path)
    docs_state = _isolated_state(tmp_path, monkeypatch)
    if snapshot == "valid":
        get_index(root, docs_state, persist=True)
        reset_index_cache()
    elif snapshot == "corrupt":
        docs_state.parent.mkdir(parents=True, exist_ok=True)
        docs_state.write_text("{not json", encoding="utf-8")
        reset_index_cache()
    else:  # none
        reset_index_cache()
    monkeypatch.setattr(
        project_tools,
        "get_index",
        lambda **kwargs: get_index(root, docs_state, **kwargs),
    )
    return project_tools, docs_state


def test_search_reports_memory_origin_when_snapshot_missing(tmp_path, monkeypatch):
    project_tools, state = _read_docs(tmp_path, monkeypatch, snapshot="none")

    data = json.loads(project_tools.search_project_memory("needle"))

    assert data["index_origin"] == {"docs": "MEMORY", "source": None}
    assert data["snapshot_state"] == {"docs": "MISSING", "source": None}
    assert data["index"]["verified_against_sources"] is False
    assert not state.exists()


def test_search_reports_snapshot_origin_when_loaded(tmp_path, monkeypatch):
    project_tools, state = _read_docs(tmp_path, monkeypatch, snapshot="valid")

    data = json.loads(project_tools.search_project_memory("needle"))

    assert data["index_origin"] == {"docs": "SNAPSHOT", "source": None}
    # The fixture is not a git repo, so staleness cannot be proven.
    assert data["snapshot_state"] == {"docs": "UNVERIFIED", "source": None}
    assert data["index_built_at"]["docs"]


def test_snapshot_origin_is_fresh_in_git_repo(tmp_path, monkeypatch):
    """With git available a current snapshot is reported as FRESH."""
    from mcp.server.tools import project_tools

    root = _docs(tmp_path)
    subprocess.run(["git", "-C", str(root), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(root), "config", "user.email", "c@example.test"], check=True)
    subprocess.run(["git", "-C", str(root), "config", "user.name", "C"], check=True)
    subprocess.run(["git", "-C", str(root), "add", "."], check=True)
    subprocess.run(["git", "-C", str(root), "commit", "-q", "-m", "base"], check=True)

    docs_state = _isolated_state(tmp_path, monkeypatch)
    get_index(root, docs_state, persist=True)
    reset_index_cache()
    monkeypatch.setattr(
        project_tools, "get_index", lambda **kwargs: get_index(root, docs_state, **kwargs)
    )

    data = json.loads(project_tools.search_project_memory("needle"))

    assert data["index_origin"] == {"docs": "SNAPSHOT", "source": None}
    assert data["snapshot_state"] == {"docs": "FRESH", "source": None}
    assert data["index"]["verified_against_sources"] is True


def test_memory_build_is_never_verified_even_in_clean_repo(tmp_path, monkeypatch):
    """Fresh sources are not enough: without a snapshot nothing is verified."""
    from mcp.server.tools import project_tools

    root = _docs(tmp_path)
    subprocess.run(["git", "-C", str(root), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(root), "config", "user.email", "c@example.test"], check=True)
    subprocess.run(["git", "-C", str(root), "config", "user.name", "C"], check=True)
    subprocess.run(["git", "-C", str(root), "add", "."], check=True)
    subprocess.run(["git", "-C", str(root), "commit", "-q", "-m", "base"], check=True)

    docs_state = _isolated_state(tmp_path, monkeypatch)
    reset_index_cache()
    monkeypatch.setattr(
        project_tools, "get_index", lambda **kwargs: get_index(root, docs_state, **kwargs)
    )

    data = json.loads(project_tools.search_project_memory("needle"))

    assert data["index_origin"]["docs"] == "MEMORY"
    assert data["snapshot_state"]["docs"] == "MISSING"
    assert data["index"]["docs_freshness"] == "FRESH"  # sources were read correctly...
    assert data["index"]["verified_against_sources"] is False  # ...but nothing was published
    assert not docs_state.exists()


def test_invalid_snapshot_is_reported_not_masked(tmp_path, monkeypatch):
    project_tools, _ = _read_docs(tmp_path, monkeypatch, snapshot="corrupt")

    data = json.loads(project_tools.search_project_memory("needle"))

    assert data["index_origin"] == {"docs": "MEMORY", "source": None}
    assert data["snapshot_state"] == {"docs": "INVALID", "source": None}
    assert data["index"]["verified_against_sources"] is False


def test_document_read_reports_origin_and_built_at(tmp_path, monkeypatch):
    project_tools, _ = _read_docs(tmp_path, monkeypatch, snapshot="valid")

    doc = json.loads(project_tools.get_project_document("docs/a.md"))

    assert doc["index_origin"] == "SNAPSHOT"
    assert doc["snapshot_state"] == "UNVERIFIED"  # fixture is not a git repo
    assert doc["index_built_at"]
    assert doc["index"]["origin"] == "SNAPSHOT"


def test_document_read_reports_memory_origin(tmp_path, monkeypatch):
    project_tools, state = _read_docs(tmp_path, monkeypatch, snapshot="none")

    doc = json.loads(project_tools.get_project_document("docs/a.md"))

    assert doc["index_origin"] == "MEMORY"
    assert doc["snapshot_state"] == "MISSING"
    assert not state.exists()


def test_mixed_search_reports_source_origin(tmp_path, monkeypatch):
    from mcp.server.tools import project_tools

    root, docs, source = _mixed_tree(tmp_path)
    monkeypatch.setattr(project_tools, "get_index", lambda **kwargs: docs)
    monkeypatch.setattr(project_tools, "get_source_index", lambda root_, **kwargs: source)

    data = json.loads(project_tools.search_project_memory("needle", kinds=["doc", "code"]))

    assert set(data["index_origin"]) == {"docs", "source"}
    assert data["index_origin"]["docs"] in {"SNAPSHOT", "MEMORY"}
    assert data["index_origin"]["source"] in {"SNAPSHOT", "MEMORY"}
    assert set(data["snapshot_state"]) == {"docs", "source"}
