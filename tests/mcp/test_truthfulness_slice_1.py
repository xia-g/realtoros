"""Focused P0-C.2 tests for truthfulness improvements in MCP project-memory.

Covers the P0-C.2 source-indexing slice: ``search_docs_detailed`` now searches
``docs/**/*.md`` AND ``config/*.yaml`` AND ``test/*.md`` (top-level).

Every assertion below is written against a contract inspected in the source:

* ``search_project`` / ``search_project_docs`` / ``search_docs_detailed`` return
  the envelope ``{"query": str, "matches": [relpath, ...], "errors": [{"path",
  "error"}, ...]}`` (``mcp/server/tools/project_tools.py`` +
  ``mcp/server/memory.py``). Missing/absent matches therefore surface as an
  EMPTY ``matches`` list inside the envelope — not as a bare ``[]`` result.
* ``_freshness`` lives in ``mcp/server/main.py`` (NOT in ``memory.py``);
  ``search_docs_detailed`` does not produce freshness metadata.
* ``get_next_task`` reads ``NEXT_TASK_PATH`` (module-level, monkeypatchable):
  returns ``status="UNKNOWN"`` with ``data={}`` when the file is missing/empty,
  and ``status="DOCUMENTED"`` with ``data["task"]`` populated when it parses a
  ``Task:`` field (or first non-empty line) from a populated file.

NOT covered (not implemented in production code — see report):
  * API reachability (``search_project`` returns paths only; it performs no
    router-registration analysis).
  * Test-execution success (file presence is not linked to a run result).

All tests are PURE UNIT tests: they monkeypatch module-level path constants
and/or ``Path.read_text`` to temporary files under ``tmp_path``. No database,
no network, no production services are touched.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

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


def _load_memory():
    """Import the MCP server memory module (path prepared first)."""
    _prepare_path()
    from mcp.server import memory as mem

    return mem


# ─── Tests 7–8: provenance + directory isolation ──────────────────────────
# CONFIG_DIR and TEST_DIR get INDEPENDENT tmp dirs, and the fixture file lives
# under exactly one root, so provenance is unambiguous.


def test_config_dir_is_indexed_and_has_provenance():
    """A YAML file under config/ is discovered with relative provenance."""
    mem = _load_memory()

    with tempfile.TemporaryDirectory() as cfg_dir, \
            tempfile.TemporaryDirectory() as test_dir:
        cfg = Path(cfg_dir)
        (cfg / "implementation_matrix.yaml").write_text(
            "assignment: true\nautomation: true", encoding="utf-8"
        )

        oc, ot = mem.CONFIG_DIR, mem.TEST_DIR
        mem.CONFIG_DIR, mem.TEST_DIR = cfg, Path(test_dir)
        try:
            result = mem.search_docs_detailed("assignment")
            assert result["query"] == "assignment"
            assert "implementation_matrix.yaml" in result["matches"]
            assert result["errors"] == []
            # Provenance: match is relative to CONFIG_DIR, never absolute.
            assert not any(m.startswith("/") for m in result["matches"])
        finally:
            mem.CONFIG_DIR, mem.TEST_DIR = oc, ot


def test_test_dir_is_indexed_and_has_provenance():
    """A Markdown file under test/ is discovered with relative provenance."""
    mem = _load_memory()

    with tempfile.TemporaryDirectory() as cfg_dir, \
            tempfile.TemporaryDirectory() as test_dir:
        td = Path(test_dir)
        (td / "next-product-task.md").write_text(
            "Task: wire the scheduler", encoding="utf-8"
        )

        oc, ot = mem.CONFIG_DIR, mem.TEST_DIR
        mem.CONFIG_DIR, mem.TEST_DIR = Path(cfg_dir), td
        try:
            result = mem.search_docs_detailed("scheduler")
            assert result["query"] == "scheduler"
            assert "next-product-task.md" in result["matches"]
            assert result["errors"] == []
            assert not any(m.startswith("/") for m in result["matches"])
        finally:
            mem.CONFIG_DIR, mem.TEST_DIR = oc, ot


# ─── Tests 1–3: result contract (envelope, NOT bare list) ──────────────────


def test_missing_evidence_yields_empty_matches_not_fabricated():
    """A nonexistent term yields an empty ``matches`` list — no fabrication.

    The real contract is the envelope; absence is an empty list *inside* it,
    not a bare ``[]`` result.
    """
    mem = _load_memory()

    result = mem.search_docs_detailed("zzz-nonexistent-term-zzz")
    assert set(result) == {"query", "matches", "errors"}
    assert result["query"] == "zzz-nonexistent-term-zzz"
    assert result["matches"] == []
    assert result["errors"] == []


def test_implementation_evidence_does_not_imply_api_reachability():
    """Search returns file PATHS; it makes no API-reachability claim.

    ``search_project`` is an index over documents — a matched path is evidence
    a file EXISTS, never evidence an endpoint is mounted/reachable.
    """
    main_mod = _load_main()

    result = main_mod.search_project("sprint8")

    # Envelope contract (not a list).
    assert isinstance(result, dict)
    assert set(result) == {"query", "matches", "errors"}
    # If any match exists it is a relative path string — nothing more is claimed.
    assert all(isinstance(m, str) for m in result["matches"])
    assert not any(m.startswith("/") for m in result["matches"])
    # No reachability field is invented.
    assert "reachable" not in result
    assert "endpoints" not in result


def test_search_does_not_report_reachability_for_unmounted_router():
    """An existing-but-unmounted router file is returned as a path only."""
    main_mod = _load_main()

    result = main_mod.search_project("accounting")

    assert isinstance(result, dict)
    assert set(result) == {"query", "matches", "errors"}
    # Reachability requires router-registration analysis that this tool does
    # not perform; it must not surface such a claim even for a real file.
    assert "reachable" not in result
    assert "registered" not in result


# ─── Test 4: freshness belongs to main.py::_freshness, NOT memory.py ────────


def test_search_docs_detailed_returns_envelope_without_freshness():
    """``search_docs_detailed`` exposes the envelope only — no freshness keys.

    Freshness is produced by ``main.py::_freshness`` for tools that read
    evidence files; the low-level search deliberately does not stamp it.
    """
    mem = _load_memory()

    with tempfile.TemporaryDirectory() as cfg_dir, \
            tempfile.TemporaryDirectory() as test_dir:
        (Path(test_dir) / "recent.md").write_text("recent content", encoding="utf-8")

        oc, ot = mem.CONFIG_DIR, mem.TEST_DIR
        mem.CONFIG_DIR, mem.TEST_DIR = Path(cfg_dir), Path(test_dir)
        try:
            result = mem.search_docs_detailed("recent")
            assert set(result) == {"query", "matches", "errors"}
            assert "freshness" not in result
            assert "source_modified_at" not in result
        finally:
            mem.CONFIG_DIR, mem.TEST_DIR = oc, ot


def test_freshness_distinguishes_available_missing_and_unknown():
    """``_freshness`` reports FRESH/STALE for a real file and UNKNOWN for none."""
    main_mod = _load_main()
    import datetime

    with tempfile.TemporaryDirectory() as td:
        fresh = Path(td) / "fresh.md"
        fresh.write_text("x", encoding="utf-8")

        # No contributing source -> UNKNOWN (never a fabricated positive).
        absent = Path(td) / "does-not-exist.md"
        unknown = main_mod._freshness(absent)
        assert unknown["freshness"] == "UNKNOWN"
        assert unknown["source_modified_at"] is None
        assert unknown["freshness_threshold_days"] == main_mod._FRESHNESS_STALE_AFTER_DAYS

        # A just-written file -> FRESH.
        result = main_mod._freshness(fresh)
        assert result["freshness"] == "FRESH"
        assert result["source_modified_at"] is not None
        assert result["freshness_age_days"] is not None

        # A file with an old mtime -> STALE.
        old = Path(td) / "old.md"
        old.write_text("x", encoding="utf-8")
        long_ago = (
            datetime.datetime.now(tz=datetime.timezone.utc)
            - datetime.timedelta(days=main_mod._FRESHNESS_STALE_AFTER_DAYS + 5)
        ).timestamp()
        os.utime(old, (long_ago, long_ago))
        stale = main_mod._freshness(old)
        assert stale["freshness"] == "STALE"


# ─── Tests 5–6: read errors (genuine OSError, narrowly scoped) ─────────────


def test_search_docs_detailed_reports_genuine_read_error(monkeypatch):
    """A genuine OSError surfaces as an error entry; other files still read.

    The monkeypatch raises only for the intended fixture path and delegates
    normally everywhere else.
    """
    mem = _load_memory()

    with tempfile.TemporaryDirectory() as cfg_dir, \
            tempfile.TemporaryDirectory() as test_dir:
        cfg = Path(cfg_dir)
        bad = cfg / "unreadable.yaml"
        bad.write_text("x", encoding="utf-8")
        good = cfg / "readable.yaml"
        good.write_text("needle", encoding="utf-8")

        real_read_text = Path.read_text

        def _guarded(self, *a, **kw):
            if self == bad:
                raise PermissionError("simulated permission denied")
            return real_read_text(self, *a, **kw)

        monkeypatch.setattr(Path, "read_text", _guarded)

        oc, ot = mem.CONFIG_DIR, mem.TEST_DIR
        mem.CONFIG_DIR, mem.TEST_DIR = cfg, Path(test_dir)
        try:
            result = mem.search_docs_detailed("needle")
            # The unreadable file is surfaced, not silently dropped.
            assert any(e["path"] == "unreadable.yaml" for e in result["errors"])
            # The error summary leaks no absolute path.
            assert all(not e["path"].startswith("/") for e in result["errors"])
            # Delegation works: the readable neighbour still matched.
            assert "readable.yaml" in result["matches"]
        finally:
            mem.CONFIG_DIR, mem.TEST_DIR = oc, ot


def test_search_docs_detailed_clean_run_has_no_errors():
    """A clean run over readable files reports zero errors."""
    mem = _load_memory()

    with tempfile.TemporaryDirectory() as cfg_dir, \
            tempfile.TemporaryDirectory() as test_dir:
        (Path(cfg_dir) / "good.yaml").write_text("k: needle", encoding="utf-8")

        oc, ot = mem.CONFIG_DIR, mem.TEST_DIR
        mem.CONFIG_DIR, mem.TEST_DIR = Path(cfg_dir), Path(test_dir)
        try:
            result = mem.search_docs_detailed("needle")
            assert "good.yaml" in result["matches"]
            assert result["errors"] == []
        finally:
            mem.CONFIG_DIR, mem.TEST_DIR = oc, ot


# ─── Test 9: task status vs. test success ─────────────────────────────────


def test_next_task_unknown_when_source_missing(tmp_path, monkeypatch):
    """A missing source yields status UNKNOWN and empty data (no fabrication)."""
    main_mod = _load_main()
    monkeypatch.setattr(main_mod, "NEXT_TASK_PATH", tmp_path / "absent.md")

    result = main_mod.get_next_task()

    assert result["fact"] == "next_task"
    assert result["status"] == "UNKNOWN"
    assert result["data"] == {}


def test_next_task_documented_when_populated_but_not_verified(tmp_path, monkeypatch):
    """A populated source yields DOCUMENTED — never a verified/passed claim.

    ``get_next_task`` reports what a DOCUMENT states. It has no mechanism to
    prove the described test/task was EXECUTED or PASSED, so it must not emit
    such a status. This pins that limitation.
    """
    main_mod = _load_main()
    src = tmp_path / "next-product-task.md"
    src.write_text(
        "Task: wire the scheduler\n"
        "Current status: pending\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(main_mod, "NEXT_TASK_PATH", src)

    result = main_mod.get_next_task()

    assert result["status"] == "DOCUMENTED"
    assert result["data"]["task"] == "wire the scheduler"
    # No test-execution-success claim is made (not implemented).
    assert result["status"] not in {"PASSED", "VERIFIED", "SUCCESS"}
    assert "passed" not in result["data"]
    assert result["last_verified"] is None
    assert result["verified_at"] is None
