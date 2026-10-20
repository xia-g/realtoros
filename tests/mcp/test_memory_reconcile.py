"""WP3 — deterministic tests for reconcile_knowledge_state contract.

No DB, no production documents: every case uses an isolated tmp_path docs tree.
"""

from __future__ import annotations

import json

import pytest

from mcp.server.memory import reconcile_knowledge_state


def _docs(tmp_path, *, status="## Pending\n- item\n", mvp="## Current\n- item\n", backlog=None):
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "project_status.md").write_text(status, encoding="utf-8")
    (docs / "roadmap").mkdir()
    (docs / "roadmap" / "mvp.md").write_text(mvp, encoding="utf-8")
    if backlog is not None:
        payload = backlog if isinstance(backlog, str) else json.dumps(backlog)
        (docs / "backlog.json").write_text(payload, encoding="utf-8")
    return docs


def test_valid_sources_implemented(tmp_path):
    docs = _docs(tmp_path, backlog=[{"id": "t1", "status": "pending"}])
    result = reconcile_knowledge_state(docs_dir=docs)
    assert result == {"gaps": [], "status": "IMPLEMENTED"}


def test_backlog_empty_list_is_valid(tmp_path):
    docs = _docs(tmp_path, backlog=[])
    assert reconcile_knowledge_state(docs_dir=docs)["status"] == "IMPLEMENTED"


def test_missing_required_document(tmp_path):
    docs = _docs(tmp_path, backlog=[])
    (docs / "project_status.md").unlink()
    result = reconcile_knowledge_state(docs_dir=docs)
    assert result["status"] == "MISSING"
    assert any("project_status.md" in g for g in result["gaps"])


def test_missing_backlog(tmp_path):
    docs = _docs(tmp_path)
    result = reconcile_knowledge_state(docs_dir=docs)
    assert result["status"] == "MISSING"
    assert any("backlog.json" in g for g in result["gaps"])


def test_unreadable_source_is_error(tmp_path):
    docs = _docs(tmp_path, backlog=[])
    (docs / "project_status.md").unlink()
    (docs / "project_status.md").mkdir()  # read_text -> IsADirectoryError (OSError)
    result = reconcile_knowledge_state(docs_dir=docs)
    assert result["status"] == "ERROR"
    assert any("unreadable" in g for g in result["gaps"])


def test_malformed_backlog_is_error(tmp_path):
    docs = _docs(tmp_path, backlog="{not json")
    result = reconcile_knowledge_state(docs_dir=docs)
    assert result["status"] == "ERROR"
    assert any("malformed" in g for g in result["gaps"])


def test_backlog_must_be_array(tmp_path):
    docs = _docs(tmp_path, backlog={"id": "not-a-list"})
    result = reconcile_knowledge_state(docs_dir=docs)
    assert result["status"] == "ERROR"
    assert any("JSON array" in g for g in result["gaps"])


def test_git_diff_is_not_claimed_as_reconciled(tmp_path):
    docs = _docs(tmp_path, backlog=[])
    result = reconcile_knowledge_state(git_diff="--- a/x\n+++ b/x\n+change", docs_dir=docs)
    assert result["status"] == "UNSUPPORTED_INPUT"
    assert any("git_diff" in g for g in result["gaps"])


def test_db_changes_is_not_claimed_as_reconciled(tmp_path):
    docs = _docs(tmp_path, backlog=[])
    result = reconcile_knowledge_state(
        db_changes={"deals": "status_transitioned"}, docs_dir=docs
    )
    assert result["status"] == "UNSUPPORTED_INPUT"
    assert any("db_changes" in g for g in result["gaps"])


def test_empty_changes_are_valid_noops(tmp_path):
    docs = _docs(tmp_path, backlog=[])
    result = reconcile_knowledge_state(git_diff="", db_changes={}, docs_dir=docs)
    assert result == {"gaps": [], "status": "IMPLEMENTED"}


def test_structural_conflict_is_partial(tmp_path):
    docs = _docs(tmp_path, status="# Status\n\n## Notes\n- no lifecycle sections\n", backlog=[])
    result = reconcile_knowledge_state(docs_dir=docs)
    assert result["status"] == "PARTIALLY_IMPLEMENTED"
    assert any("project_status.md" in g for g in result["gaps"])


def test_invalid_argument_types_are_errors(tmp_path):
    docs = _docs(tmp_path, backlog=[])
    assert reconcile_knowledge_state(git_diff=123, docs_dir=docs)["status"] == "ERROR"  # type: ignore[arg-type]
    assert reconcile_knowledge_state(db_changes=["x"], docs_dir=docs)["status"] == "ERROR"  # type: ignore[arg-type]


def test_roadmap_path_regression_uses_roadmap_dir(tmp_path):
    """The F2 bug resolved docs/docs/roadmap/mvp.md; valid roadmap must not gap."""
    docs = _docs(tmp_path, mvp="## Current\n- phase\n", backlog=[])
    result = reconcile_knowledge_state(docs_dir=docs)
    assert result["status"] == "IMPLEMENTED"
    assert not any("roadmap/mvp.md" in g for g in result["gaps"])


def test_error_precedence_over_missing(tmp_path):
    docs = _docs(tmp_path, backlog="{bad")
    (docs / "project_status.md").unlink()
    result = reconcile_knowledge_state(docs_dir=docs)
    assert result["status"] == "ERROR"
