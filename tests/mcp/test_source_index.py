"""P1 tests for the safe source index (temporary repos only, no DB/network)."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from mcp.server import source_index
from mcp.server.memory_index import build_index as build_docs_index
from mcp.server.source_index import (
    SourceIndex,
    build_source_index,
    get_source_index,
)


def _git(root: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(root), *args],
        check=True,
        capture_output=True,
        text=True,
    )


def _tree(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "docs").mkdir(parents=True)
    (root / "backend" / "migrations" / "versions").mkdir(parents=True)
    (root / "backend" / "tests").mkdir(parents=True)
    (root / "tests").mkdir()
    (root / "docs" / "a.md").write_text("# Docs\n\nNeedle docs.\n", encoding="utf-8")
    (root / "backend" / "app.py").write_text(
        "from fastapi import APIRouter\n\n"
        "router = APIRouter()\n\n"
        "class Service:\n"
        "    def run(self, value: int) -> int:\n"
        "        return value + 1\n\n"
        "@router.get('/items')\n"
        "async def list_items() -> list[int]:\n"
        "    return [1, 2]\n",
        encoding="utf-8",
    )
    (root / "backend" / "config.py").write_text(
        "SECRET_KEY = os.getenv('SECRET_KEY')\n", encoding="utf-8"
    )
    (root / "backend" / "migrations" / "versions" / "001_initial.py").write_text(
        "def upgrade():\n    pass\n", encoding="utf-8"
    )
    (root / "backend" / "tests" / "test_app.py").write_text(
        "def test_smoke():\n    assert True\n", encoding="utf-8"
    )
    (root / "tests" / "test_top.py").write_text(
        "def test_top():\n    assert True\n", encoding="utf-8"
    )
    (root / "alembic.ini").write_text("[alembic]\nscript_location = backend/migrations\n", encoding="utf-8")
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "p1@example.test")
    _git(root, "config", "user.name", "P1")
    _git(root, "add", ".")
    _git(root, "commit", "-q", "-m", "baseline")
    return root


def test_source_kinds_and_ast_symbols(tmp_path):
    root = _tree(tmp_path)
    idx = build_source_index(root, persist=False)
    by_path = {record["path"]: record for record in idx.records}

    assert by_path["backend/app.py"]["kind"] == "code"
    assert by_path["backend/migrations/versions/001_initial.py"]["kind"] == "migration"
    assert by_path["backend/tests/test_app.py"]["kind"] == "test"
    assert by_path["tests/test_top.py"]["kind"] == "test"
    assert by_path["backend/config.py"]["kind"] == "config"
    assert by_path["alembic.ini"]["kind"] == "config"

    app = by_path["backend/app.py"]
    symbols = {symbol["qualname"]: symbol for symbol in app["symbols"]}
    assert symbols["Service"]["line_start"] == 5
    assert symbols["Service"]["line_end"] == 7
    assert symbols["Service.run"]["line_start"] == 6
    assert symbols["list_items"]["line_start"] == 10
    assert any("router.get" in decorator for decorator in symbols["list_items"]["decorators"])
    assert app["parse_status"] == "ok"
    assert any(imp["module"] == "fastapi" for imp in app["imports"])


def test_source_counts_are_accounted_for(tmp_path):
    root = _tree(tmp_path)
    idx = build_source_index(root, persist=False)
    c = idx.counts
    assert c["discovered"] == c["eligible"] + c["excluded"]
    assert c["eligible"] == c["indexed"] + c["errors"]
    assert sum(c["by_kind"].values()) == c["indexed"]
    assert c["parse_errors"] + c["read_errors"] == c["errors"]


def test_clean_dirty_untracked_deleted_renamed(tmp_path):
    root = _tree(tmp_path)
    idx = build_source_index(root, persist=False)
    assert next(r for r in idx.records if r["path"] == "backend/app.py")["provenance"]["state"] == "HEAD"

    (root / "backend" / "app.py").write_text("VALUE = 2\n", encoding="utf-8")
    idx = build_source_index(root, persist=False)
    dirty = next(r for r in idx.records if r["path"] == "backend/app.py")
    assert dirty["provenance"]["state"] == "DIRTY"
    assert dirty["commit"] is None

    (root / "tests" / "untracked.py").write_text("VALUE = 3\n", encoding="utf-8")
    idx = build_source_index(root, persist=False)
    assert next(r for r in idx.records if r["path"] == "tests/untracked.py")["provenance"]["state"] == "UNTRACKED"

    _git(root, "mv", "tests/test_top.py", "tests/test_renamed.py")
    idx = build_source_index(root, persist=False)
    paths = {r["path"] for r in idx.records}
    assert "tests/test_renamed.py" in paths
    assert "tests/test_top.py" not in paths
    assert next(r for r in idx.records if r["path"] == "tests/test_renamed.py")["provenance"]["state"] == "RENAMED"

    _git(root, "rm", "-q", "-f", "tests/test_renamed.py")
    idx = build_source_index(root, persist=False)
    assert "tests/test_renamed.py" not in {r["path"] for r in idx.records}


def test_source_change_does_not_rebuild_docs_index(tmp_path):
    root = _tree(tmp_path)
    docs = build_docs_index(root, persist=False)
    source = build_source_index(root, persist=False)
    docs_fingerprint = docs.fingerprint

    (root / "backend" / "app.py").write_text("VALUE = 99\n", encoding="utf-8")
    status = source.status()
    assert status["freshness"] == "STALE"
    assert docs.fingerprint == docs_fingerprint
    assert docs.status()["docs_freshness"] == "FRESH"


def test_same_size_same_mtime_source_change_detected(tmp_path):
    root = _tree(tmp_path)
    state = tmp_path / "state" / "source.json"
    idx = SourceIndex(root, state, persist=True).build()
    path = root / "backend" / "app.py"
    stat = path.stat()
    raw = path.read_bytes()
    path.write_bytes(raw[:-1] + (b"X" if raw[-1:] != b"X" else b"Y"))
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))

    with pytest.raises(ValueError, match="content changed"):
        idx.get_source("backend/app.py")
    assert idx.search("fastapi")["total"] == 0
    assert SourceIndex.load_valid(root, state) is None


def test_parse_and_read_errors_are_explicit(tmp_path):
    root = _tree(tmp_path)
    (root / "backend" / "broken.py").write_text("def broken(:\n", encoding="utf-8")
    idx = build_source_index(root, persist=False)
    assert any(e["path"] == "backend/broken.py" and e["phase"] == "parse" for e in idx.errors)
    assert idx.counts["parse_errors"] == 1

    if os.geteuid() != 0:
        denied = root / "backend" / "denied.py"
        denied.write_text("VALUE = 1\n", encoding="utf-8")
        denied.chmod(0o000)
        try:
            idx = build_source_index(root, persist=False)
            assert any(e["path"] == "backend/denied.py" and e["phase"] == "read" for e in idx.errors)
        finally:
            denied.chmod(0o644)


def test_secret_fixture_is_quarantined_without_leaking(tmp_path):
    root = _tree(tmp_path)
    secret = "SECRET_KEY = 'abcdefghijklmnop1234'"
    (root / "tests" / "test_secret.py").write_text(secret + "\n", encoding="utf-8")
    idx = build_source_index(root, persist=False)
    record = next(r for r in idx.records if r["path"] == "tests/test_secret.py")
    assert record["security_status"] == "REDACTED"
    assert record["secret_redactions"] >= 1
    assert "abcdefghijklmnop1234" not in record["content"]
    rendered = json.dumps(idx.to_dict())
    assert "abcdefghijklmnop1234" not in rendered
    assert all(item["path"] != "tests/test_secret.py" or "abcdefghijklmnop1234" not in item["snippet"] for item in idx.search("secret")["items"])


def test_excluded_env_backup_binary_and_cache(tmp_path):
    root = _tree(tmp_path)
    (root / "backend" / ".env").write_text("SECRET=value", encoding="utf-8")
    (root / "backend" / "app.py.bak").write_text("backup", encoding="utf-8")
    (root / "backend" / "binary.py").write_bytes(b"\x00\x01\x02")
    cache = root / "backend" / "__pycache__"
    cache.mkdir()
    (cache / "cached.py").write_text("VALUE = 1\n", encoding="utf-8")
    idx = build_source_index(root, persist=False)
    reasons = {item["path"]: item["reason"] for item in idx.excluded}
    assert reasons["backend/.env"] == "sensitive name"
    assert reasons["backend/app.py.bak"] == "excluded file type"
    assert reasons["backend/binary.py"] == "binary content"
    assert not any("__pycache__" in r["path"] for r in idx.records)


def test_traversal_and_absolute_rejected(tmp_path):
    root = _tree(tmp_path)
    idx = build_source_index(root, persist=False)
    for bad in ("../etc/passwd", "/etc/passwd", "backend/../../x.py"):
        with pytest.raises(ValueError):
            idx.get_source(bad)


def test_snapshot_reuse_corrupt_foreign_and_stale(tmp_path):
    root = _tree(tmp_path)
    state = tmp_path / "state" / "source.json"
    built = SourceIndex(root, state, persist=True).build()
    loaded = SourceIndex.load_valid(root, state)
    assert loaded is not None and loaded.counts == built.counts

    state.write_text("{bad json", encoding="utf-8")
    assert SourceIndex.load_valid(root, state) is None

    other = _tree(tmp_path / "other")
    foreign = build_source_index(other, persist=False).to_dict()
    state.write_text(json.dumps(foreign), encoding="utf-8")
    assert SourceIndex.load_valid(root, state) is None

    state.unlink()
    SourceIndex(root, state, persist=True).build()
    assert SourceIndex.load_valid(root, state, expected_fingerprint="not-current") is None


def test_rebuild_is_idempotent(tmp_path):
    root = _tree(tmp_path)
    state = tmp_path / "state" / "source.json"
    first = SourceIndex(root, state, persist=True).build()
    second = SourceIndex(root, state, persist=True).build()
    assert first.counts == second.counts
    assert [r["sha256"] for r in first.records] == [r["sha256"] for r in second.records]
    assert [r["indexed_at"] for r in first.records] == [r["indexed_at"] for r in second.records]


def test_missing_git_and_failure_are_unknown(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    (root / "backend").mkdir(parents=True)
    (root / "backend" / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    idx = build_source_index(root, persist=False)
    assert idx.status()["freshness"] == "UNKNOWN"
    assert idx.records[0]["provenance"]["state"] == "UNKNOWN"

    monkeypatch.setattr(
        source_index,
        "_git_state",
        lambda root: {"available": False, "head": None, "files": {}, "error": "git-failed"},
    )
    idx = build_source_index(root, persist=False)
    assert idx.status()["freshness"] == "UNKNOWN"


def test_source_index_cache_does_not_cross_roots(tmp_path):
    one = _tree(tmp_path / "one")
    two = _tree(tmp_path / "two")
    source_index.reset_source_index_cache()
    a = get_source_index(one, tmp_path / "a.json", persist=False)
    b = get_source_index(two, tmp_path / "b.json", persist=False)
    assert a.root != b.root
    assert a is not b


def test_get_source_index_is_memory_only_by_default(tmp_path):
    root = _tree(tmp_path)
    state = tmp_path / "state" / "source.json"
    source_index.reset_source_index_cache()
    first = get_source_index(root, state)
    assert not state.exists()
    second = get_source_index(root, state)
    assert second is first
    assert not state.exists()


def test_get_source_index_persist_is_explicit_opt_in(tmp_path):
    root = _tree(tmp_path)
    state = tmp_path / "state" / "source.json"
    source_index.reset_source_index_cache()
    first = get_source_index(root, state, persist=False)
    assert not state.exists()
    second = get_source_index(root, state, persist=True)
    assert second is first
    assert state.exists()


def test_preflight_guard_rejects_persistent_user_path(monkeypatch, safe_index_path_guard):
    user_snapshot = Path.home() / ".local" / "state" / "realtoros" / "mcp-memory" / "index.json"
    monkeypatch.setenv("REALTOROS_MCP_MEMORY_INDEX", str(user_snapshot))
    with pytest.raises(RuntimeError, match="persistent user snapshot"):
        safe_index_path_guard()


def test_published_source_snapshot_invalidates_warm_cache(tmp_path):
    """A writer publish must invalidate an already-warm source-index cache."""
    root = _tree(tmp_path)
    state = tmp_path / "state" / "source.json"
    source_index.reset_source_index_cache()

    first = get_source_index(root, state)
    assert first.origin == "MEMORY"
    assert not state.exists()

    SourceIndex(root, state, persist=True).build()

    second = get_source_index(root, state)
    assert second is not first
    assert second.origin == "SNAPSHOT"
