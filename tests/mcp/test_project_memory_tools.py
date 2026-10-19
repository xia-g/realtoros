"""Focused P0-B.1 tests for the MCP project-memory tools (truthfulness).

Covers the P0-B.1 correctness fixes in ``mcp/server/main.py``:

1. ``get_blocked_work`` no longer returns hardcoded architectural "blockers" as
   verified facts — absent live backlog blockers it reports ``UNKNOWN`` and
   states that runtime verification is unavailable.
2. ``get_next_task`` genuinely parses ``Dependencies`` and
   ``Acceptance criteria`` bullet sections from the source file.
3. Missing sections are handled honestly (omitted, not fabricated as ``[]``).
4. Malformed/unrecognised task files do not produce fabricated structured data.
5. ``current_status`` no longer exposes the entire raw source file.
6. Missing, valid-empty, and malformed source data stay distinguishable.
7. ``get_current_phase`` reports only sources it actually read.
8. Unknown/unavailable states stay distinguishable from valid results.

All tests are PURE UNIT tests: they monkeypatch the module-level path constants
to temporary files created under pytest's ``tmp_path``. No database, no network,
no production services are touched.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]


def _prepare_path() -> None:
    """Reorder sys.path and inject the local server dir into mcp.server."""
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


def _load_main():
    """Import the MCP server main module (path prepared first)."""
    _prepare_path()
    import mcp.server.main as main_mod

    return main_mod


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def main_mod():
    return _load_main()


@pytest.fixture()
def memory_tools(main_mod):
    """The FastMCP-free implementation module (Phase 4N)."""
    return main_mod.memory_tools


@pytest.fixture()
def fake_docs(memory_tools, tmp_path, monkeypatch):
    """Redirect all project-memory source paths at a temp directory.

    Phase 4N: the path constants now live in ``memory_tools``; the stdio
    wrappers in ``main`` delegate to that module, so this is where the
    overrides must be applied.
    """
    mvp = tmp_path / "mvp.md"
    status = tmp_path / "project_status.md"
    backlog = tmp_path / "backlog.json"
    next_task = tmp_path / "next-product-task.md"
    monkeypatch.setattr(memory_tools, "MVP_PATH", mvp)
    monkeypatch.setattr(memory_tools, "STATUS_PATH", status)
    monkeypatch.setattr(memory_tools, "BACKLOG_PATH", backlog)
    monkeypatch.setattr(memory_tools, "NEXT_TASK_PATH", next_task)
    return {
        "mvp": mvp,
        "status": status,
        "backlog": backlog,
        "next_task": next_task,
    }


# ---------------------------------------------------------------------------
# 1. Hardcoded blockers must not be returned as verified current facts
# ---------------------------------------------------------------------------


def test_blocked_work_no_hardcoded_architectural_claims(main_mod, fake_docs):
    fake_docs["backlog"].write_text("[]", encoding="utf-8")
    out = main_mod.get_blocked_work()
    assert out["status"] == "UNKNOWN", out
    assert out["data"]["count"] == 0
    assert out["data"]["architectural_blockers_verified"] is False
    # The refuted literals must not appear anywhere in the output.
    blob = json.dumps(out, ensure_ascii=False)
    for stale in (
        "automation_tasks table",
        "no HTTP routes verified",
        "Assignment/claim mechanism not implemented",
        "G4/G5 scheduler gaps",
        "ComplianceService session dependency",
    ):
        assert stale not in blob, f"stale claim leaked: {stale}"
    assert "runtime verification" in out["evidence"].lower()


def test_blocked_work_live_blockers_are_verified(main_mod, fake_docs):
    fake_docs["backlog"].write_text(
        json.dumps([{"id": "b1", "title": "Real blocked item", "status": "blocked"}]),
        encoding="utf-8",
    )
    out = main_mod.get_blocked_work()
    # P0-C.4.1 compatibility change: a live blocker is DOCUMENTED in the backlog,
    # not independently VERIFIED. Presence of data must not imply verification.
    assert out["status"] == "DOCUMENTED", out
    assert out["verified_at"] is None
    assert out["data"]["count"] == 1
    assert out["data"]["blocked_items"][0]["item"] == "Real blocked item"
    # Even with live blockers, architectural claims are flagged unverified.
    assert out["data"]["architectural_blockers_verified"] is False


# ---------------------------------------------------------------------------
# 2. get_next_task genuinely parses dependencies + acceptance criteria
# ---------------------------------------------------------------------------


REPRESENTATIVE_TASK = (
    "NEXT PRODUCT TASK\n"
    "\n"
    "Task: Ship the widget\n"
    "Current status: Almost done\n"
    "Dependencies: \n"
    "  - backend ready\n"
    "  - frontend ready\n"
    "Acceptance criteria:\n"
    "  - tests pass\n"
    "  - docs updated\n"
    "Why this is next: It unblocks the release.\n"
)


def test_next_task_parses_populated_sections(main_mod, fake_docs):
    fake_docs["next_task"].write_text(REPRESENTATIVE_TASK, encoding="utf-8")
    out = main_mod.get_next_task()
    assert out["status"] == "DOCUMENTED", out
    data = out["data"]
    assert data["task"] == "Ship the widget"
    assert data["dependencies"] == ["backend ready", "frontend ready"]
    assert data["acceptance_criteria"] == ["tests pass", "docs updated"]
    assert data["current_status"] == "Almost done"
    assert data["why"] == "It unblocks the release."


def test_next_task_missing_sections_are_omitted_not_fabricated(main_mod, fake_docs):
    fake_docs["next_task"].write_text(
        "Task: Minimal task\nCurrent status: n/a\n", encoding="utf-8"
    )
    out = main_mod.get_next_task()
    data = out["data"]
    assert data["task"] == "Minimal task"
    # Absent sections must be OMITTED, never fabricated as empty lists.
    assert "dependencies" not in data
    assert "acceptance_criteria" not in data


def test_next_task_present_but_empty_section_is_empty_list(main_mod, fake_docs):
    fake_docs["next_task"].write_text(
        "Task: T\nDependencies:\nAcceptance criteria:\n  - only this\n",
        encoding="utf-8",
    )
    out = main_mod.get_next_task()
    data = out["data"]
    # Declared-but-empty != absent: present sections return [].
    assert data["dependencies"] == []
    assert data["acceptance_criteria"] == ["only this"]


def test_next_task_malformed_does_not_fabricate(main_mod, fake_docs):
    # No 'Task:' line, no recognised sections -> falls back, no fabrication.
    fake_docs["next_task"].write_text("just some prose\nno structure here\n", encoding="utf-8")
    out = main_mod.get_next_task()
    data = out["data"]
    assert data["task"] == "just some prose"
    assert "dependencies" not in data
    assert "acceptance_criteria" not in data


# ---------------------------------------------------------------------------
# 3-5. current_status is bounded; empty/missing/malformed distinguishable
# ---------------------------------------------------------------------------


def test_next_task_current_status_is_not_whole_file(main_mod, fake_docs):
    fake_docs["next_task"].write_text(REPRESENTATIVE_TASK, encoding="utf-8")
    out = main_mod.get_next_task()
    cs = out["data"]["current_status"]
    assert cs == "Almost done"
    # The raw file's other lines must NOT bleed into current_status.
    assert "Acceptance criteria" not in (cs or "")
    assert "Dependencies" not in (cs or "")


def test_next_task_missing_file_is_unknown(main_mod, fake_docs):
    # File not created -> explicit UNKNOWN, empty data.
    out = main_mod.get_next_task()
    assert out["status"] == "UNKNOWN"
    assert out["data"] == {}


# ---------------------------------------------------------------------------
# 7. get_current_phase reports only sources it actually read
# ---------------------------------------------------------------------------


def test_current_phase_source_metadata_truthful(main_mod, fake_docs):
    fake_docs["mvp"].write_text("## Current\n\nSprint X\n", encoding="utf-8")
    out = main_mod.get_current_phase()
    assert out["data"]["phase"] == "Sprint X"
    # Source must list ONLY mvp.md — not project_status.md (never read).
    assert out["source"] == "docs/roadmap/mvp.md"
    assert "project_status.md" not in out["source"]


def test_current_phase_missing_section_is_unknown(main_mod, fake_docs):
    fake_docs["mvp"].write_text("# Roadmap\n\nno current section\n", encoding="utf-8")
    out = main_mod.get_current_phase()
    assert out["data"]["phase"] == "UNKNOWN"
    assert out["status"] == "UNKNOWN"


# ---------------------------------------------------------------------------
# 6-8. Missing vs valid-empty vs malformed stay distinguishable (blocked/remaining)
# ---------------------------------------------------------------------------


def test_blocked_work_malformed_backlog_surfaces_error(main_mod, fake_docs):
    fake_docs["backlog"].write_text("{ not valid json", encoding="utf-8")
    out = main_mod.get_blocked_work()
    assert out["status"] == "UNKNOWN"
    # Malformed source is surfaced, not silently treated as an empty backlog.
    assert "error" in out["evidence"].lower()


def test_remaining_tasks_valid_empty_vs_missing_both_unknown(main_mod, fake_docs):
    # Valid empty backlog
    fake_docs["backlog"].write_text("[]", encoding="utf-8")
    empty_out = main_mod.get_remaining_tasks()
    assert empty_out["status"] == "UNKNOWN"
    assert empty_out["data"]["count"] == 0

    # Missing backlog file
    fake_docs["backlog"].unlink()
    missing_out = main_mod.get_remaining_tasks()
    assert missing_out["status"] == "UNKNOWN"
    # The error string distinguishes the missing case from the valid-empty case.
    assert "error" in missing_out["evidence"].lower()
    assert "error" not in empty_out["evidence"].lower()


# ---------------------------------------------------------------------------
# P0-B.2 — freshness reflects evidence age, not the execution date
# ---------------------------------------------------------------------------


def _set_age_days(path, days):
    """Set a file's mtime to ``days`` days in the past (UTC)."""
    import os
    import time

    when = time.time() - days * 86400.0
    os.utime(path, (when, when))


ALL_FIVE = (
    "get_current_phase",
    "get_completed_work",
    "get_remaining_tasks",
    "get_blocked_work",
    "get_next_task",
)


def test_no_tool_stamps_execution_date_as_freshness(main_mod, fake_docs):
    """No tool may report today's date merely because it ran (P0-B.2 core)."""
    from datetime import date

    # Give every source a deliberately old mtime.
    for key in ("mvp", "status", "backlog", "next_task"):
        fake_docs[key].write_text(
            "## Current\n\nX\n" if key == "mvp" else "[]" if key == "backlog"
            else "Task: T\n",
            encoding="utf-8",
        )
        _set_age_days(fake_docs[key], 365)

    today = date.today().isoformat()
    for name in ALL_FIVE:
        out = getattr(main_mod, name)()
        # last_verified must no longer carry the run date.
        assert out["last_verified"] is None, (name, out.get("last_verified"))
        # source_modified_at must not equal today when the source is a year old.
        assert out["source_modified_at"] is not None, name
        assert not out["source_modified_at"].startswith(today), (name, out["source_modified_at"])
        assert out["freshness"] == "STALE", (name, out["freshness"])


def test_fresh_source_classified_fresh(main_mod, fake_docs):
    fake_docs["next_task"].write_text("Task: Fresh\n", encoding="utf-8")
    _set_age_days(fake_docs["next_task"], 0)
    out = main_mod.get_next_task()
    assert out["freshness"] == "FRESH"
    assert out["last_verified"] is None
    assert out["freshness_age_days"] is not None


def test_old_source_classified_stale(main_mod, fake_docs):
    fake_docs["next_task"].write_text("Task: Old\n", encoding="utf-8")
    _set_age_days(fake_docs["next_task"], 30)
    out = main_mod.get_next_task()
    assert out["freshness"] == "STALE"
    assert out["freshness_age_days"] >= 30
    assert out["freshness_threshold_days"] == 14


def test_missing_source_freshness_is_unknown(main_mod, fake_docs):
    # Do not create any source file.
    out = main_mod.get_next_task()
    assert out["freshness"] == "UNKNOWN"
    assert out["source_modified_at"] is None
    # The per-source detail records the missing state.
    assert out["sources"][0]["state"] == "MISSING"


def test_multi_source_aggregation_uses_oldest(main_mod, fake_docs):
    """get_completed_work reads 3 sources; aggregate must be the OLDEST."""
    fake_docs["mvp"].write_text("## Completed ✅\n- a\n", encoding="utf-8")
    fake_docs["status"].write_text("## X → Completed\n- b\n", encoding="utf-8")
    fake_docs["backlog"].write_text(
        json.dumps([{"title": "c", "status": "completed"}]), encoding="utf-8"
    )
    _set_age_days(fake_docs["mvp"], 100)   # oldest
    _set_age_days(fake_docs["status"], 10)
    _set_age_days(fake_docs["backlog"], 0)
    out = main_mod.get_completed_work()
    assert out["freshness"] == "STALE"
    assert out["freshness_age_days"] >= 100
    # All three sources are represented individually.
    assert len(out["sources"]) == 3
    states = {s["state"] for s in out["sources"]}
    assert states == {"AVAILABLE"}
    # The aggregate timestamp equals the oldest source's timestamp.
    oldest = max(out["sources"], key=lambda s: s["age_days"])
    assert out["source_modified_at"] == oldest["modified_at"]


def test_multi_source_partial_availability(main_mod, fake_docs):
    """One available + one missing source: still aggregates; records the miss."""
    fake_docs["mvp"].write_text("## Completed ✅\n- a\n", encoding="utf-8")
    _set_age_days(fake_docs["mvp"], 5)
    # status + backlog intentionally absent
    out = main_mod.get_completed_work()
    assert out["freshness"] == "FRESH"
    states = {s["state"] for s in out["sources"]}
    assert "AVAILABLE" in states and "MISSING" in states


def test_freshness_envelope_fields_present_in_all_tools(main_mod, fake_docs):
    for key in ("mvp", "status", "backlog", "next_task"):
        fake_docs[key].write_text("[]", encoding="utf-8")
    for name in ALL_FIVE:
        out = getattr(main_mod, name)()
        for field in ("freshness", "source_modified_at", "freshness_age_days",
                      "freshness_threshold_days", "sources"):
            assert field in out, (name, field)
        assert out["last_verified"] is None
