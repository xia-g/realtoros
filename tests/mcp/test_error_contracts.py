"""Focused P0-B.3 tests for MCP error-contract unification.

Covers:

Backlog loading (``mcp/server/tools/project_tools.py``):
1. A missing backlog file is a distinct state from a valid empty one.
2. Malformed JSON is surfaced, never converted into a successful empty result.
3. An unreadable file (I/O error) is surfaced distinctly.
4. A valid populated backlog loads normally.
5. Mutating tools (``create_task`` / ``update_task``) REFUSE to write when the
   backlog is malformed/unreadable (must not silently destroy the file).
6. ``list_tasks`` returns a structured error for malformed/unreadable backlog.

Document search (``mcp/server/memory.py``):
7. ``search_docs_detailed`` reports per-file read failures instead of hiding
   them, and never leaks file contents/credentials.
8. ``search_docs`` keeps its backward-compatible list form.

All tests are pure unit tests using temporary files (pytest ``tmp_path``) and
monkeypatched module paths. No database, network, or production service.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]


def _prepare_path() -> None:
    import sys
    import sysconfig

    site_packages = sysconfig.get_paths()["purelib"]
    filtered = [
        entry
        for entry in sys.path
        if entry not in ("", str(REPO_ROOT), site_packages)
    ]
    sys.path[:] = [site_packages, str(REPO_ROOT), *filtered]

    import mcp  # noqa: F401
    import mcp.server as mcp_server

    local_server = str(REPO_ROOT / "mcp" / "server")
    if local_server not in mcp_server.__path__:
        mcp_server.__path__.append(local_server)


def _load_project_tools():
    _prepare_path()
    from mcp.server.tools import project_tools

    return project_tools


def _load_memory():
    _prepare_path()
    from mcp.server import memory

    return memory


@pytest.fixture()
def ptools(tmp_path, monkeypatch):
    """project_tools with BACKLOG_PATH redirected at a temp file."""
    pt = _load_project_tools()
    backlog = tmp_path / "backlog.json"
    monkeypatch.setattr(pt, "BACKLOG_PATH", backlog)
    return pt, backlog


# ---------------------------------------------------------------------------
# Backlog state machine: missing / empty / malformed / unreadable / populated
# ---------------------------------------------------------------------------


def test_missing_backlog_is_distinct_from_empty(ptools):
    pt, backlog = ptools
    # File not created -> "missing"
    tasks, state = pt._load_backlog_state()
    assert state == "missing"
    assert tasks == []


def test_valid_empty_backlog_is_empty_state(ptools):
    pt, backlog = ptools
    backlog.write_text("[]", encoding="utf-8")
    tasks, state = pt._load_backlog_state()
    assert state == "empty"
    assert tasks == []


def test_populated_backlog_loads(ptools):
    pt, backlog = ptools
    backlog.write_text(
        json.dumps([{"id": "a", "title": "T", "status": "pending"}]),
        encoding="utf-8",
    )
    tasks, state = pt._load_backlog_state()
    assert state == "populated"
    assert len(tasks) == 1


def test_malformed_json_is_not_silently_empty(ptools):
    pt, backlog = ptools
    backlog.write_text("{ not valid json", encoding="utf-8")
    tasks, state = pt._load_backlog_state()
    assert state == "malformed"
    assert tasks == []
    # The compat loader must RAISE, not return [].
    with pytest.raises(pt.BacklogError):
        pt._load_backlog()


def test_non_array_json_is_malformed(ptools):
    pt, backlog = ptools
    backlog.write_text('{"not": "a list"}', encoding="utf-8")
    _, state = pt._load_backlog_state()
    assert state == "malformed"


def test_unreadable_file_reports_unreadable(ptools, monkeypatch):
    pt, backlog = ptools
    backlog.write_text("[]", encoding="utf-8")

    def _boom(*a, **kw):
        raise OSError("permission denied")

    monkeypatch.setattr(Path, "read_text", _boom)
    tasks, state = pt._load_backlog_state()
    assert state == "unreadable"
    assert tasks == []


# ---------------------------------------------------------------------------
# Mutating tools must not destroy a corrupt backlog
# ---------------------------------------------------------------------------


def test_create_task_refuses_on_malformed_backlog(ptools):
    pt, backlog = ptools
    original = "{ corrupt"
    backlog.write_text(original, encoding="utf-8")
    out = json.loads(pt.create_task("new task"))
    assert "error" in out
    assert out.get("state") == "malformed"
    # The corrupt file must be left UNTOUCHED (not overwritten with valid JSON).
    assert backlog.read_text(encoding="utf-8") == original


def test_update_task_refuses_on_malformed_backlog(ptools):
    pt, backlog = ptools
    original = "not json at all"
    backlog.write_text(original, encoding="utf-8")
    out = json.loads(pt.update_task("some-id", "completed"))
    assert "error" in out
    assert out.get("state") == "malformed"
    assert backlog.read_text(encoding="utf-8") == original


def test_create_task_succeeds_on_missing_and_empty(ptools):
    pt, backlog = ptools
    # missing -> treated as empty, creation allowed
    out = json.loads(pt.create_task("first"))
    assert out["title"] == "first"
    assert backlog.exists()
    # Now populated; create again
    out2 = json.loads(pt.create_task("second"))
    assert out2["title"] == "second"
    assert len(json.loads(backlog.read_text(encoding="utf-8"))) == 2


def test_list_tasks_returns_error_envelope_for_malformed(ptools):
    pt, backlog = ptools
    backlog.write_text("[[[", encoding="utf-8")
    out = json.loads(pt.list_tasks())
    assert "error" in out
    assert out.get("state") == "malformed"


def test_list_tasks_valid_empty_returns_empty_array(ptools):
    pt, backlog = ptools
    backlog.write_text("[]", encoding="utf-8")
    # A genuinely empty backlog yields "[]" (NOT an error object).
    assert pt.list_tasks() == "[]"


# ---------------------------------------------------------------------------
# search_docs: surface read failures, keep legacy list form
# ---------------------------------------------------------------------------


def test_search_docs_detailed_reports_errors(tmp_path, monkeypatch):
    mem = _load_memory()
    docs = tmp_path / "docs"
    docs.mkdir()
    good = docs / "good.md"
    bad = docs / "bad.md"
    good.write_text("needle here", encoding="utf-8")
    bad.write_text("also needle", encoding="utf-8")

    monkeypatch.setattr(mem, "DOCS_DIR", docs)

    real_read = Path.read_text

    def _flaky(self, *a, **kw):
        if self.name == "bad.md":
            raise OSError("boom")
        return real_read(self, *a, **kw)

    monkeypatch.setattr(Path, "read_text", _flaky)

    out = mem.search_docs_detailed("needle")
    assert out["query"] == "needle"
    assert "good.md" in out["matches"]
    assert len(out["errors"]) == 1
    err = out["errors"][0]
    assert err["path"] == "bad.md"
    assert err["error"] == "OSError"
    # No file contents or absolute paths leaked.
    assert "boom" not in json.dumps(err)
    assert str(tmp_path) not in json.dumps(out)


def test_search_docs_detailed_clean_run_has_no_errors(tmp_path, monkeypatch):
    mem = _load_memory()
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "a.md").write_text("hello world", encoding="utf-8")
    monkeypatch.setattr(mem, "DOCS_DIR", docs)
    out = mem.search_docs_detailed("hello")
    assert out["matches"] == ["a.md"]
    assert out["errors"] == []


def test_search_docs_legacy_list_form_preserved(tmp_path, monkeypatch):
    mem = _load_memory()
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "a.md").write_text("hello", encoding="utf-8")
    monkeypatch.setattr(mem, "DOCS_DIR", docs)
    result = mem.search_docs("hello")
    assert isinstance(result, list)
    assert result == ["a.md"]
