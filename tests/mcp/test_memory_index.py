"""P0 provenance/freshness tests for the project-memory index (no DB/network)."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from mcp.server import memory_index
from mcp.server.memory_index import (
    ProjectMemoryIndex,
    build_index,
    get_index,
)


def _git(root: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(root), *args],
        check=True,
        capture_output=True,
        text=True,
    )


def _git_tree(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "docs").mkdir(parents=True)
    (root / "backend").mkdir()
    (root / "docs" / "a.md").write_text("# A\n\nNeedle.\n", encoding="utf-8")
    (root / "backend" / "x.py").write_text("VALUE = 1\n", encoding="utf-8")
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "p0@example.test")
    _git(root, "config", "user.name", "P0")
    _git(root, "add", ".")
    _git(root, "commit", "-q", "-m", "baseline")
    return root


def _clean_cache():
    memory_index.reset_index_cache()


def test_clean_dirty_untracked_provenance(tmp_path):
    root = _git_tree(tmp_path)
    head = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "HEAD"],
        check=True, capture_output=True, text=True,
    ).stdout.strip()

    idx = build_index(root, persist=False)
    doc = idx.get_document("docs/a.md")
    assert doc["provenance"]["state"] == "HEAD"
    assert doc["provenance"]["dirty"] is False
    assert doc["commit"] == head
    assert doc["provenance"]["head_commit"] == head

    (root / "docs" / "a.md").write_text("# A\n\nNeedle changed.\n", encoding="utf-8")
    idx = build_index(root, persist=False)
    doc = idx.get_document("docs/a.md")
    assert doc["provenance"]["state"] == "DIRTY"
    assert doc["provenance"]["dirty"] is True
    assert doc["commit"] is None
    assert doc["provenance"]["head_commit"] is None
    assert idx.status()["freshness"] == "DIRTY_SOURCES"

    (root / "docs" / "new.md").write_text("# New\n\nNeedle new.\n", encoding="utf-8")
    idx = build_index(root, persist=False)
    doc = idx.get_document("docs/new.md")
    assert doc["provenance"]["state"] == "UNTRACKED"
    assert doc["commit"] is None


def test_renamed_and_deleted_documents_do_not_survive(tmp_path):
    root = _git_tree(tmp_path)
    (root / "docs" / "old.md").write_text("# Old\n\nNeedle old.\n", encoding="utf-8")
    _git(root, "add", "docs/old.md")
    _git(root, "commit", "-q", "-m", "add old")
    _git(root, "mv", "docs/old.md", "docs/new.md")

    idx = build_index(root, persist=False)
    paths = {d["path"] for d in idx.documents}
    assert "docs/new.md" in paths
    assert "docs/old.md" not in paths
    assert next(d for d in idx.documents if d["path"] == "docs/new.md")["provenance"]["state"] == "RENAMED"

    _git(root, "rm", "-q", "-f", "docs/new.md")
    idx = build_index(root, persist=False)
    assert "docs/new.md" not in {d["path"] for d in idx.documents}


def test_code_only_change_marks_code_stale_without_docs_rebuild(tmp_path):
    root = _git_tree(tmp_path)
    state = tmp_path / "state" / "index.json"
    _clean_cache()
    first = get_index(root, state, persist=False)
    assert first.status()["docs_freshness"] == "FRESH"
    assert first.status()["code_freshness"] == "FRESH"

    (root / "backend" / "x.py").write_text("VALUE = 2\n", encoding="utf-8")
    second = get_index(root, state, persist=False)
    status = second.status()
    assert second is first
    assert status["docs_freshness"] == "FRESH"
    assert status["code_freshness"] == "STALE"
    assert status["freshness"] == "CODE_STALE"


def test_dirty_sources_and_code_stale_coexist(tmp_path):
    root = _git_tree(tmp_path)
    idx = build_index(root, persist=False)
    (root / "docs" / "a.md").write_text("# A\n\nNeedle dirty.\n", encoding="utf-8")
    (root / "backend" / "x.py").write_text("VALUE = 3\n", encoding="utf-8")
    status = idx.status()
    assert status["docs_freshness"] == "STALE"
    assert status["code_freshness"] == "STALE"
    assert status["freshness"] == "DIRTY_SOURCES"
    assert status["dirty_sources"] >= 1


def test_same_size_same_mtime_change_is_detected(tmp_path):
    root = _git_tree(tmp_path)
    path = root / "docs" / "a.md"
    state = tmp_path / "state" / "index.json"
    idx = ProjectMemoryIndex(root, state, persist=True).build()
    stat = path.stat()
    raw = path.read_bytes()
    assert len(raw) > 1
    path.write_bytes(raw[:-1] + (b"X" if raw[-1:] != b"X" else b"Y"))
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))

    with pytest.raises(ValueError, match="content changed"):
        idx.get_document("docs/a.md")
    assert ProjectMemoryIndex.load_valid(root, state) is None


def test_snapshot_reuse_when_verified_inputs_unchanged(tmp_path):
    root = _git_tree(tmp_path)
    state = tmp_path / "state" / "index.json"
    built = ProjectMemoryIndex(root, state, persist=True).build()
    loaded = ProjectMemoryIndex.load_valid(root, state)
    assert loaded is not None
    assert loaded.counts == built.counts
    assert loaded.worktree_signature == built.worktree_signature


def test_missing_git_metadata_is_unknown(tmp_path):
    root = tmp_path / "repo"
    (root / "docs").mkdir(parents=True)
    (root / "docs" / "a.md").write_text("# A\n\nNeedle.\n", encoding="utf-8")
    idx = build_index(root, persist=False)
    status = idx.status()
    assert idx.get_document("docs/a.md")["provenance"]["state"] == "UNKNOWN"
    assert status["freshness"] == "UNKNOWN"
    assert status["docs_freshness"] == "UNKNOWN"
    assert status["verified_against_sources"] is False


def test_git_command_failure_is_unknown(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    (root / "docs").mkdir(parents=True)
    (root / "docs" / "a.md").write_text("# A\n\nNeedle.\n", encoding="utf-8")

    def _boom(*args, **kwargs):
        raise OSError("git unavailable")

    monkeypatch.setattr(memory_index.subprocess, "run", _boom)
    idx = build_index(root, persist=False)
    assert idx.get_document("docs/a.md")["provenance"]["state"] == "UNKNOWN"
    assert idx.status()["freshness"] == "UNKNOWN"


def test_corrupt_and_foreign_snapshot_rejected(tmp_path):
    root = _git_tree(tmp_path / "one")
    state = tmp_path / "state" / "index.json"
    state.parent.mkdir(parents=True)
    state.write_text("{not json", encoding="utf-8")
    assert ProjectMemoryIndex.load_valid(root, state) is None

    other = _git_tree(tmp_path / "two")
    foreign = build_index(other, persist=False).to_dict()
    state.write_text(json.dumps(foreign), encoding="utf-8")
    assert ProjectMemoryIndex.load_valid(root, state) is None


def test_secret_and_traversal_still_rejected(tmp_path):
    root = _git_tree(tmp_path)
    (root / "docs" / "leak.md").write_text(
        "# Leak\n\nSECRET_KEY=abcdefghijklmnop1234\n", encoding="utf-8"
    )
    idx = build_index(root, persist=False)
    assert "docs/leak.md" not in {d["path"] for d in idx.documents}
    with pytest.raises(ValueError):
        idx.get_document("../etc/passwd")


def test_search_keeps_default_contract_and_adds_provenance(tmp_path):
    root = _git_tree(tmp_path)
    idx = build_index(root, persist=False)
    result = idx.search("needle")
    assert result["total"] == 1
    item = result["items"][0]
    assert item["path"] == "docs/a.md"
    assert item["evidence_level"] == "DOCUMENT_ONLY"
    assert "provenance" in item
    assert item["commit"] is not None


# ── Retained Phase 1 coverage (document allowlist/search/retrieval) ──────────


def _tree(root: Path) -> Path:
    docs = root / "docs"
    (docs / "architecture").mkdir(parents=True)
    (docs / "roadmap").mkdir()
    (docs / "generated").mkdir()
    (root / "test").mkdir()
    (docs / "architecture" / "system.md").write_text(
        "# System\n\nNeedle lives here.\n", encoding="utf-8"
    )
    (docs / "roadmap" / "mvp.md").write_text("# Roadmap\n\nNeedle phase.\n", encoding="utf-8")
    (docs / "generated" / "api.md").write_text("# Generated API\n\nneedle endpoint.\n", encoding="utf-8")
    (root / "README.md").write_text("# Project\n\nNeedle root.\n", encoding="utf-8")
    (root / "test" / "gate.md").write_text("# Gate\n\nNeedle test.\n", encoding="utf-8")
    (docs / "backlog.json").write_text(json.dumps([{"id": "t1", "status": "pending"}]), encoding="utf-8")
    (root / ".env").write_text("SECRET=value", encoding="utf-8")
    (root / "notes.bak").write_text("backup", encoding="utf-8")
    (root / ".hidden.md").write_text("hidden", encoding="utf-8")
    (root / "image.jpg").write_bytes(b"\xff\xd8\xff")
    return root


def test_allowlist_and_exclusions(tmp_path):
    idx = build_index(_tree(tmp_path / "repo"), persist=False)
    assert {d["path"] for d in idx.documents} == {
        "README.md", "test/gate.md", "docs/architecture/system.md",
        "docs/roadmap/mvp.md", "docs/generated/api.md", "docs/backlog.json",
    }
    excluded = {e["path"]: e["reason"] for e in idx.excluded}
    assert excluded[".env"] == "sensitive name"
    assert excluded["notes.bak"] == "excluded file type"
    assert excluded[".hidden.md"] == "hidden file"
    assert excluded["image.jpg"] == "not an allowed document type"


def test_categories(tmp_path):
    idx = build_index(_tree(tmp_path / "repo"), persist=False)
    by_path = {d["path"]: d["category"] for d in idx.documents}
    assert by_path["docs/architecture/system.md"] == "canonical/architecture"
    assert by_path["docs/roadmap/mvp.md"] == "canonical/roadmap"
    assert by_path["docs/generated/api.md"] == "generated"
    assert by_path["docs/backlog.json"] == "planning/backlog"
    assert by_path["README.md"] == "operations"
    assert by_path["test/gate.md"] == "testing/evidence"


def test_search_snippets_and_stable_ranking(tmp_path):
    idx = build_index(_tree(tmp_path / "repo"), persist=False)
    first = idx.search("needle", limit=2, offset=0)
    second = idx.search("needle", limit=2, offset=0)
    assert first["total"] == 5 and len(first["items"]) == 2
    assert first["items"] == second["items"]
    for item in first["items"]:
        assert "needle" in item["snippet"].lower()
        assert item["path"] in {d["path"] for d in idx.documents}
        assert item["score"] > 0


def test_pagination_and_empty_results(tmp_path):
    idx = build_index(_tree(tmp_path / "repo"), persist=False)
    page = idx.search("needle", limit=2, offset=2)
    assert page["total"] == 5 and len(page["items"]) == 2
    assert idx.search("")["total"] == 0
    assert idx.search("absent-term")["items"] == []
    assert idx.search("needle", limit=1000)["limit"] == 100


def test_get_document_and_traversal(tmp_path):
    idx = build_index(_tree(tmp_path / "repo"), persist=False)
    assert "Needle lives here" in idx.get_document("docs/architecture/system.md")["content"]
    for bad in ("../etc/passwd", "/etc/passwd", "docs/../../etc/passwd"):
        with pytest.raises(ValueError):
            idx.get_document(bad)
    with pytest.raises(KeyError):
        idx.get_document("docs/absent.md")


def test_unicode_and_large_document(tmp_path):
    root = tmp_path / "repo"
    (root / "docs").mkdir(parents=True)
    (root / "docs" / "unicode.md").write_text("# Организация\n\nПроверка памяти.\n", encoding="utf-8")
    (root / "docs" / "large.md").write_text(
        "# Large\n\n" + ("filler line\n" * 20000) + "needle at the end\n", encoding="utf-8"
    )
    idx = build_index(root, persist=False)
    assert idx.search("организация")["total"] == 1
    hit = idx.search("needle")
    assert hit["total"] == 1 and hit["items"][0]["path"] == "docs/large.md"


def test_secret_like_content_is_excluded(tmp_path):
    root = tmp_path / "repo"
    (root / "docs").mkdir(parents=True)
    (root / "docs" / "safe.md").write_text("# Safe\n\nnothing secret\n", encoding="utf-8")
    (root / "docs" / "leak.md").write_text("# Leak\n\nSECRET_KEY=abcdefghijklmnop1234\n", encoding="utf-8")
    idx = build_index(root, persist=False)
    assert {d["path"] for d in idx.documents} == {"docs/safe.md"}
    assert {"path": "docs/leak.md", "reason": "secret-like content"} in idx.excluded


def test_reindex_is_idempotent(tmp_path):
    root = _tree(tmp_path / "repo")
    path = tmp_path / "state" / "index.json"
    first = ProjectMemoryIndex(root, path, persist=True).build()
    second = ProjectMemoryIndex(root, path, persist=True).build()
    assert first.counts == second.counts
    assert [d["sha256"] for d in first.documents] == [d["sha256"] for d in second.documents]
    assert [d["indexed_at"] for d in first.documents] == [d["indexed_at"] for d in second.documents]


def test_coverage_accounts_for_every_candidate(tmp_path):
    idx = build_index(_tree(tmp_path / "repo"), persist=False)
    cov = idx.coverage()
    assert cov["discovered"] == cov["included"] + cov["excluded"] + cov["errors"]
    assert cov["eligible"] == cov["included"]
    assert sum(cov["by_category"].values()) == cov["included"]
    assert sum(cov["excluded_reasons"].values()) == cov["excluded"]


def test_existing_search_tool_still_works(tmp_path, monkeypatch):
    root = _tree(tmp_path / "repo")
    from mcp.server import memory as memory_module
    from mcp.server.tools import project_tools

    monkeypatch.setattr(memory_module, "DOCS_DIR", root / "docs")
    result = project_tools.search_project_docs("needle")
    assert isinstance(result, dict)
    assert result["errors"] == []
    assert any(m.endswith("system.md") for m in result["matches"])


# ── safe default: reads never write the snapshot ───────────────────────


def test_get_index_default_does_not_create_snapshot(tmp_path):
    """A call without ``persist`` builds in memory and writes nothing."""
    root = _tree(tmp_path / "repo")
    state = tmp_path / "state" / "index.json"
    _clean_cache()

    idx = get_index(root, state)

    assert idx.counts["included"] >= 1
    assert not state.exists()


def test_get_index_default_does_not_rewrite_existing_snapshot(tmp_path):
    """A read must not refresh a stale snapshot behind the writer's back."""
    root = _tree(tmp_path / "repo")
    state = tmp_path / "state" / "index.json"
    _clean_cache()
    get_index(root, state, persist=True)
    assert state.exists()

    (root / "docs" / "architecture" / "system.md").write_text(
        "# System\n\nNeedle changed after index.\n", encoding="utf-8"
    )
    _clean_cache()
    before = (state.read_bytes(), state.stat().st_mtime_ns)

    idx = get_index(root, state)

    system_doc = idx.get_document("docs/architecture/system.md")
    assert "changed" in system_doc["content"]
    after = (state.read_bytes(), state.stat().st_mtime_ns)
    assert after == before


def test_get_index_explicit_persist_still_writes(tmp_path):
    """Explicit ``persist=True`` is preserved for the future writer."""
    root = _tree(tmp_path / "repo")
    state = tmp_path / "state" / "index.json"
    _clean_cache()

    get_index(root, state, persist=True)

    assert state.exists()


def test_get_index_explicit_persist_false_is_equivalent_to_default(tmp_path):
    root = _tree(tmp_path / "repo")
    state = tmp_path / "state" / "index.json"
    _clean_cache()

    implicit = get_index(root, state)
    _clean_cache()
    explicit = get_index(root, state, persist=False)

    assert implicit.counts == explicit.counts
    assert not state.exists()


def test_published_snapshot_invalidates_warm_memory_cache(tmp_path):
    """A writer publish must be visible to an already-warm process cache."""
    root = _tree(tmp_path / "repo")
    state = tmp_path / "state" / "index.json"
    _clean_cache()

    first = get_index(root, state)          # built in memory: no snapshot on disk
    assert first.origin == "MEMORY"
    assert not state.exists()

    ProjectMemoryIndex(root, state, persist=True).build()   # sanctioned writer publishes

    second = get_index(root, state)
    assert second is not first, "cache must be invalidated by a new snapshot inode"
    assert second.origin == "SNAPSHOT"


def test_cache_still_reused_while_snapshot_unchanged(tmp_path):
    """Publication does not disable caching: an untouched file keeps the cache."""
    root = _tree(tmp_path / "repo")
    state = tmp_path / "state" / "index.json"
    _clean_cache()
    ProjectMemoryIndex(root, state, persist=True).build()

    first = get_index(root, state)
    second = get_index(root, state)
    assert first is second
    assert first.origin == "SNAPSHOT"
