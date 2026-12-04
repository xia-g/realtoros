"""Unit tests for pm_register_decision / pm_update_decision.

Pure unit tests against a temporary ProjectMemoryStore; no database, no network.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from mcp.server.tools.project_memory_store import ProjectMemoryStore
from mcp.server.tools import project_memory_tools as tools


DECISION = {
    "decision_id": "ADR-TEST-001",
    "title": "Test decision",
    "context": "Registration path needs coverage.",
    "decision": "Register through the store-validated tool.",
    "rationale": "One validated write path.",
    "status": "approved",
    "owner_approval": "2026-12-02",
}


@pytest.fixture()
def store(tmp_path: Path) -> ProjectMemoryStore:
    (tmp_path / "ARCHITECTURE_DECISIONS.json").write_text(
        json.dumps(
            {
                "schema_version": "1.0.0",
                "last_updated": "2026-12-02T00:00:00Z",
                "updated_by": "test",
                "data": {"decisions": [], "last_updated": "2026-12-02T00:00:00Z",
                         "updated_by": "test"},
            }
        ),
        encoding="utf-8",
    )
    return ProjectMemoryStore(tmp_path)


def _decisions(store: ProjectMemoryStore) -> list[dict]:
    return json.loads((store.base_dir / "ARCHITECTURE_DECISIONS.json").read_text())["data"][
        "decisions"
    ]


def test_register_decision_persists(store):
    res = tools.register_decision(DECISION, store=store, actor="test")
    assert res["ok"] is True
    stored = _decisions(store)
    assert [d["decision_id"] for d in stored] == ["ADR-TEST-001"]
    assert stored[0]["title"] == "Test decision"
    assert stored[0]["owner_approval"] == "2026-12-02"


def test_register_decision_rejects_duplicate(store):
    tools.register_decision(DECISION, store=store, actor="test")
    res = tools.register_decision(DECISION, store=store, actor="test")
    assert "error" in res
    assert res["error"]["code"] == "CONFLICT"
    assert len(_decisions(store)) == 1


def test_register_decision_requires_fields(store):
    broken = dict(DECISION)
    broken.pop("rationale")
    res = tools.register_decision(broken, store=store, actor="test")
    assert "error" in res
    assert res["error"]["code"] == "INVALID_PARAMS"
    assert _decisions(store) == []


def test_update_decision_changes_only_target(store):
    tools.register_decision(DECISION, store=store, actor="test")
    res = tools.update_decision(
        "ADR-TEST-001", {"status": "superseded", "open_questions": ["q1"]},
        store=store, actor="test")
    assert res["ok"] is True
    stored = _decisions(store)[0]
    assert stored["status"] == "superseded"
    assert stored["open_questions"] == ["q1"]
    assert stored["decision_id"] == "ADR-TEST-001"


def test_update_decision_unknown_id_is_not_found(store):
    res = tools.update_decision("ADR-MISSING", {"status": "approved"}, store=store,
                                actor="test")
    assert "error" in res
    assert res["error"]["code"] == "ENTITY_NOT_FOUND"


def test_update_blocker_reopens_existing(store):
    (store.base_dir / "BLOCKERS.json").write_text(
        json.dumps({"schema_version": "1.0.0", "last_updated": "2026-12-02T00:00:00Z",
                    "updated_by": "test",
                    "data": {"blockers": [{"blocker_id": "blk-x",
                                           "description": "test blocker",
                                           "severity": "high",
                                           "status": "resolved", "owner": "owner",
                                           "affected_tasks": [],
                                           "created_at": "2026-12-01T00:00:00Z"}],
                             "last_updated": "2026-12-02T00:00:00Z", "updated_by": "test"}}),
        encoding="utf-8")
    res = tools.update_blocker("blk-x", {"status": "open", "resolution": "reopened"},
                               store=store, actor="test")
    assert res["ok"] is True
    stored = json.loads((store.base_dir / "BLOCKERS.json").read_text())["data"]["blockers"][0]
    assert stored["status"] == "open"
    assert stored["resolution"] == "reopened"


def test_update_blocker_unknown_id_is_not_found(store):
    (store.base_dir / "BLOCKERS.json").write_text(
        json.dumps({"schema_version": "1.0.0", "last_updated": "2026-12-02T00:00:00Z",
                    "updated_by": "test",
                    "data": {"blockers": [], "last_updated": "2026-12-02T00:00:00Z",
                             "updated_by": "test"}}),
        encoding="utf-8")
    res = tools.update_blocker("blk-missing", {"status": "open"}, store=store, actor="test")
    assert res["error"]["code"] == "ENTITY_NOT_FOUND"
