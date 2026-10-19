"""Focused P0-C.4.1 tests: truthful status semantics (D19).

A status describes WHAT IS KNOWN — not merely that a document exists. These
tests pin the contract:

  1. Presence alone never yields ``VERIFIED``.
  2. Missing verification evidence yields an honest status + ``verified_at=None``.
  3. A test file existing never yields ``TESTED``.
  4. Configuration alone never yields ``ACTIVATED``.
  5. Conflicting evidence is not silently discarded.

Pure-unit: temp fixtures + monkeypatched module paths. No DB, network, or
application lifespan/scheduler startup.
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
        e for e in sys.path if e not in ("", str(REPO_ROOT), site_packages)
    ]
    sys.path[:] = [site_packages, str(REPO_ROOT), *filtered]

    import mcp  # noqa: F401
    import mcp.server as mcp_server

    local = str(REPO_ROOT / "mcp" / "server")
    if local not in mcp_server.__path__:
        mcp_server.__path__.append(local)


def _load_main():
    _prepare_path()
    import mcp.server.main as main

    return main


@pytest.fixture()
def main_mod(tmp_path, monkeypatch):
    main = _load_main()
    # Phase 4N: paths live in the shared FastMCP-free implementation module.
    prompts = main.memory_tools
    monkeypatch.setattr(prompts, "MVP_PATH", tmp_path / "mvp.md")
    monkeypatch.setattr(prompts, "STATUS_PATH", tmp_path / "status.md")
    monkeypatch.setattr(prompts, "BACKLOG_PATH", tmp_path / "backlog.json")
    monkeypatch.setattr(prompts, "NEXT_TASK_PATH", tmp_path / "next.md")
    return main


ALL_ENVELOPE_TOOLS = (
    "get_current_phase",
    "get_completed_work",
    "get_remaining_tasks",
    "get_blocked_work",
    "get_next_task",
)


def test_scale_documents_all_statuses():
    main = _load_main()
    for st in ("PRESENT", "DOCUMENTED", "IMPLEMENTED", "TESTED",
               "ACTIVATED", "BLOCKED", "CONFLICTING", "SUPERSEDED",
               "UNKNOWN", "VERIFIED"):
        assert st in main._STATUS_SCALE, st


def test_presence_alone_never_yields_verified(main_mod, tmp_path):
    """Every envelope tool with populated sources must not claim VERIFIED."""
    main_mod.memory_tools.MVP_PATH.write_text("## Current\n\nSprint X\n", encoding="utf-8")
    main_mod.memory_tools.STATUS_PATH.write_text("## X → Completed\n- a\n", encoding="utf-8")
    main_mod.memory_tools.BACKLOG_PATH.write_text(
        json.dumps([{"id": "t1", "title": "T", "status": "pending"}]), encoding="utf-8"
    )
    main_mod.memory_tools.NEXT_TASK_PATH.write_text("Task: T\n", encoding="utf-8")

    for name in ALL_ENVELOPE_TOOLS:
        out = getattr(main_mod, name)()
        assert out["status"] != "VERIFIED", (name, out["status"])
        assert out["verified_at"] is None, (name, out["verified_at"])


def test_missing_evidence_is_unknown_with_null_verified_at(main_mod):
    # No source files created.
    for name in ALL_ENVELOPE_TOOLS:
        out = getattr(main_mod, name)()
        assert out["status"] == "UNKNOWN", (name, out["status"])
        assert out["verified_at"] is None, (name, out["verified_at"])


def test_documented_status_for_doc_derived_claim(main_mod):
    main_mod.memory_tools.MVP_PATH.write_text("## Current\n\nSprint X\n", encoding="utf-8")
    out = main_mod.get_current_phase()
    assert out["status"] == "DOCUMENTED"
    assert out["verified_at"] is None


def test_test_file_existence_does_not_yield_tested():
    """The memory tools must never emit TESTED from a test file's presence."""
    main = _load_main()
    for name in ALL_ENVELOPE_TOOLS:
        out = getattr(main, name)()
        assert out["status"] != "TESTED", (name, out["status"])


def test_configuration_alone_does_not_yield_activated():
    """No memory tool may claim ACTIVATED from configuration."""
    main = _load_main()
    for name in ALL_ENVELOPE_TOOLS:
        out = getattr(main, name)()
        assert out["status"] != "ACTIVATED", (name, out["status"])


def test_evidence_status_helper_semantics():
    main = _load_main()
    assert main._evidence_status(False) == "UNKNOWN"
    assert main._evidence_status(True) == "PRESENT"
    assert main._evidence_status(True, documented=True) == "DOCUMENTED"
    # Crucially: the helper can never return VERIFIED.
    for has in (True, False):
        for doc in (True, False):
            assert main._evidence_status(has, documented=doc) != "VERIFIED"


def test_conflicting_sources_not_silently_discarded(main_mod):
    """Two sources disagreeing: both entries must remain visible (no silent pick)."""
    main_mod.memory_tools.STATUS_PATH.write_text("## Section → Completed\n- item-A\n", encoding="utf-8")
    main_mod.memory_tools.MVP_PATH.write_text("## Completed ✅\n- item-B\n", encoding="utf-8")
    out = main_mod.get_completed_work()
    sources = {i["source"] for i in out["data"]["completed_items"]}
    # Both contributing sources are represented, neither dropped.
    assert "docs/roadmap/mvp.md" in sources
    assert "docs/project_status.md" in sources
    assert out["status"] != "VERIFIED"
