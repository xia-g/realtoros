"""Focused P0-C.2 slice-3 / 3A tests: evidence-based TEST EXECUTION status.

Covers ``mcp/server/test_evidence.py``. Two layers:

A) PARSER-JUDGEMENT tests (``require_provenance=False``) pin the honesty rules of
   the report interpretation alone:
     * no report -> UNKNOWN; skipped-only -> UNKNOWN (not success);
     * collection error -> UNKNOWN; ambiguous/unmapped -> UNKNOWN;
     * mixed pass+fail -> FAILED; all pass -> PASSED;
     * NOT_RUN only with a complete declared scope.

B) PROVENANCE tests (default) pin that a positive/negative claim additionally
   requires a valid metadata sidecar bound to the current source:
     * missing metadata -> UNKNOWN;
     * report/metadata fingerprint mismatch -> UNKNOWN;
     * incomplete execution status -> UNKNOWN;
     * exit_code inconsistent with the report -> UNKNOWN;
     * source fingerprint mismatch (report predates current source) -> UNKNOWN;
     * stale report -> UNKNOWN; skipped/collection -> never PASSED;
     * test-file existence alone -> UNKNOWN; paths are repo-relative.

All tests are pure-unit: temp files + monkeypatch. No DB/network/service.
"""

from __future__ import annotations

import hashlib
import json
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def _load_test_evidence():
    import sys
    import sysconfig

    site_packages = sysconfig.get_paths()["purelib"]
    filtered = [
        e for e in sys.path if e not in ("", str(REPO_ROOT), site_packages)
    ]
    sys.path[:] = [site_packages, str(REPO_ROOT), *filtered]

    import mcp  # noqa: F401
    import mcp.server as mcp_server

    local_server = str(REPO_ROOT / "mcp" / "server")
    if local_server not in mcp_server.__path__:
        mcp_server.__path__.append(local_server)

    from mcp.server import test_evidence

    return test_evidence


def _junit(timestamp: str, cases: list[tuple[str, str, str]], *, errors: int = 0,
           failures: int = 0, tests: int | None = None) -> str:
    """Build a minimal JUnit XML string.

    ``cases`` is a list of (classname, name, outcome) tuples where outcome is
    one of passed/failed/error/skipped.
    """
    if tests is None:
        tests = len(cases)
    body = []
    for classname, name, outcome in cases:
        if outcome == "passed":
            body.append(f'<testcase classname="{classname}" name="{name}"/>')
        elif outcome == "failed":
            body.append(
                f'<testcase classname="{classname}" name="{name}">'
                f'<failure message="boom"/></testcase>'
            )
        elif outcome == "error":
            body.append(
                f'<testcase classname="{classname}" name="{name}">'
                f'<error message="err"/></testcase>'
            )
        elif outcome == "skipped":
            body.append(
                f'<testcase classname="{classname}" name="{name}">'
                f'<skipped/></testcase>'
            )
    return (
        f'<testsuites>'
        f'<testsuite name="pytest" timestamp="{timestamp}" tests="{tests}" '
        f'errors="{errors}" failures="{failures}">'
        + "".join(body)
        + "</testsuite></testsuites>"
    )


_NOW = datetime(2026, 10, 12, 12, 0, 0, tzinfo=timezone.utc)
_FRESH = (_NOW - timedelta(minutes=10)).isoformat()


# ─── helpers: parser-only vs full-provenance fixtures ─────────────────────


def _write_report(monkeypatch, te, xml: str, *, root: Path):
    """Point the module at a temp report (no sidecar). Parser-only."""
    tmp = root / ".hermes" / "test-results"
    tmp.mkdir(parents=True, exist_ok=True)
    report = tmp / "junit.xml"
    report.write_text(xml, encoding="utf-8")
    monkeypatch.setattr(te, "JUNIT_REPORT", report)
    monkeypatch.setattr(te, "META_SIDECAR", tmp / "junit.meta.json")
    monkeypatch.setattr(te, "ROOT", root)
    return report


def _write_full(monkeypatch, te, xml: str, *, root: Path,
                status: str = "completed", exit_code: int = 0,
                source_fp: str | None = None, report_fp_override: str | None = None,
                scope: str = "tests/mcp/", report_present: bool = True):
    """Write report + matching sidecar. Returns (report_path, meta_path)."""
    tmp = root / ".hermes" / "test-results"
    tmp.mkdir(parents=True, exist_ok=True)
    report = tmp / "junit.xml"
    report.write_text(xml, encoding="utf-8")
    meta = tmp / "junit.meta.json"

    real_fp = hashlib.sha256(report.read_bytes()).hexdigest()
    if source_fp is None:
        source_fp = te.compute_source_fingerprint(REPO_ROOT / "mcp" / "server")
    meta.write_text(json.dumps({
        "schema": 1,
        "scope": scope,
        "started_at": _FRESH,
        "finished_at": _FRESH,
        "status": status,
        "exit_code": exit_code,
        "git_head": "test",
        "source_fingerprint": source_fp,
        "source_fingerprint_scope": "mcp/server/**/*.py",
        "report_present": report_present,
        "report_fingerprint": report_fp_override or real_fp,
    }), encoding="utf-8")

    monkeypatch.setattr(te, "JUNIT_REPORT", report)
    monkeypatch.setattr(te, "META_SIDECAR", meta)
    monkeypatch.setattr(te, "ROOT", root)
    return report, meta


# ══════════════════════════════════════════════════════════════════════════
# A) Parser-judgement tests (require_provenance=False)
# ══════════════════════════════════════════════════════════════════════════


def test_parser_fresh_passing_report_yields_passed(monkeypatch):
    te = _load_test_evidence()
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        _write_report(monkeypatch, te, _junit(
            _FRESH, [("tests/mcp/test_reachability", "test_a", "passed")],
        ), root=root)
        r = te.assess_test_evidence(
            "tests/mcp/test_reachability.py", now=_NOW, require_provenance=False)
        assert r.state == te.PASSED
        assert all(not e.startswith("/") for e in r.evidence)


def test_parser_fresh_failing_report_yields_failed(monkeypatch):
    te = _load_test_evidence()
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        _write_report(monkeypatch, te, _junit(
            _FRESH, [("tests/mcp/test_reachability", "test_a", "failed")],
            failures=1,
        ), root=root)
        r = te.assess_test_evidence(
            "tests/mcp/test_reachability.py", now=_NOW, require_provenance=False)
        assert r.state == te.FAILED


def test_parser_mixed_pass_and_fail_yields_failed(monkeypatch):
    te = _load_test_evidence()
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        _write_report(monkeypatch, te, _junit(_FRESH, [
            ("tests/mcp/test_x", "test_ok", "passed"),
            ("tests/mcp/test_x", "test_bad", "failed"),
        ], failures=1), root=root)
        r = te.assess_test_evidence(
            "tests/mcp/test_x.py", now=_NOW, require_provenance=False)
        assert r.state == te.FAILED


def test_parser_absent_from_partial_report_is_unknown(monkeypatch):
    te = _load_test_evidence()
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        _write_report(monkeypatch, te, _junit(_FRESH, [
            ("tests/mcp/test_other", "test_a", "passed"),
        ]), root=root)
        r = te.assess_test_evidence(
            "tests/mcp/test_reachability.py", now=_NOW, require_provenance=False)
        assert r.state == te.UNKNOWN


def test_parser_notrun_only_with_declared_scope(monkeypatch):
    te = _load_test_evidence()
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        _write_report(monkeypatch, te, _junit(_FRESH, [
            ("tests/mcp/test_other", "test_a", "passed"),
        ]), root=root)
        r = te.assess_test_evidence(
            "tests/mcp/test_reachability.py", now=_NOW, require_provenance=False)
        assert r.state == te.UNKNOWN

        original_parse = te._parse_junit

        def parse_with_scope(text):
            rep = original_parse(text)
            if rep is not None:
                rep.scope_nodeids = {
                    "tests/mcp/test_other.py::test_a",
                    "tests/mcp/test_reachability.py::test_expected",
                }
            return rep

        monkeypatch.setattr(te, "_parse_junit", parse_with_scope)
        r2 = te.assess_test_evidence(
            "tests/mcp/test_reachability.py", now=_NOW, require_provenance=False)
        assert r2.state == te.NOT_RUN
        r3 = te.assess_test_evidence(
            "tests/mcp/test_other.py", now=_NOW, require_provenance=False)
        assert r3.state == te.PASSED


def test_parser_missing_report_yields_unknown(monkeypatch):
    te = _load_test_evidence()
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        monkeypatch.setattr(te, "JUNIT_REPORT", root / "nonexistent" / "junit.xml")
        monkeypatch.setattr(te, "META_SIDECAR", root / "nonexistent" / "junit.meta.json")
        monkeypatch.setattr(te, "ROOT", root)
        r = te.assess_test_evidence(
            "tests/mcp/test_reachability.py", now=_NOW, require_provenance=False)
        assert r.state == te.UNKNOWN
        assert any("no execution report" in e for e in r.evidence)


def test_parser_stale_report_yields_unknown(monkeypatch):
    te = _load_test_evidence()
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        old = (_NOW - timedelta(hours=48)).isoformat()
        _write_report(monkeypatch, te, _junit(
            old, [("tests/mcp/test_reachability", "test_a", "passed")],
        ), root=root)
        r = te.assess_test_evidence(
            "tests/mcp/test_reachability.py", now=_NOW, require_provenance=False)
        assert r.state == te.UNKNOWN
        assert any("stale" in e for e in r.evidence)


def test_parser_timestampless_report_yields_unknown(monkeypatch):
    te = _load_test_evidence()
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        xml = (
            '<testsuites><testsuite name="pytest" tests="1">'
            '<testcase classname="tests/mcp/test_x" name="test_a"/>'
            "</testsuite></testsuites>"
        )
        _write_report(monkeypatch, te, xml, root=root)
        r = te.assess_test_evidence(
            "tests/mcp/test_x.py", now=_NOW, require_provenance=False)
        assert r.state == te.UNKNOWN


def test_parser_unparseable_report_yields_unknown(monkeypatch):
    te = _load_test_evidence()
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        _write_report(monkeypatch, te, "<not-xml", root=root)
        r = te.assess_test_evidence(
            "tests/mcp/test_x.py", now=_NOW, require_provenance=False)
        assert r.state == te.UNKNOWN


def test_parser_collection_error_yields_unknown(monkeypatch):
    te = _load_test_evidence()
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        _write_report(monkeypatch, te, _junit(
            _FRESH, [], errors=1, tests=0,
        ), root=root)
        r = te.assess_test_evidence(
            "tests/mcp/test_x.py", now=_NOW, require_provenance=False)
        assert r.state == te.UNKNOWN
        assert any("collection error" in e for e in r.evidence)


def test_parser_skipped_only_yields_unknown_not_passed(monkeypatch):
    te = _load_test_evidence()
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        _write_report(monkeypatch, te, _junit(_FRESH, [
            ("tests/mcp/test_x", "test_a", "skipped"),
        ]), root=root)
        r = te.assess_test_evidence(
            "tests/mcp/test_x.py", now=_NOW, require_provenance=False)
        assert r.state == te.UNKNOWN
        assert r.state != te.PASSED


def test_parser_error_outcome_is_failed(monkeypatch):
    te = _load_test_evidence()
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        _write_report(monkeypatch, te, _junit(_FRESH, [
            ("tests/mcp/test_x", "test_a", "error"),
        ], errors=1), root=root)
        r = te.assess_test_evidence(
            "tests/mcp/test_x.py", now=_NOW, require_provenance=False)
        assert r.state == te.FAILED


# ══════════════════════════════════════════════════════════════════════════
# B) Provenance tests (default require_provenance=True)
# ══════════════════════════════════════════════════════════════════════════


def test_provenance_full_valid_yields_passed(monkeypatch):
    """Complete, current, source-bound report with passing cases -> PASSED."""
    te = _load_test_evidence()
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        _write_full(monkeypatch, te, _junit(
            _FRESH, [("tests/mcp/test_reachability", "test_a", "passed")],
        ), root=root)
        r = te.assess_test_evidence("tests/mcp/test_reachability.py", now=_NOW)
        assert r.state == te.PASSED


def test_provenance_missing_metadata_yields_unknown(monkeypatch):
    te = _load_test_evidence()
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        _write_report(monkeypatch, te, _junit(
            _FRESH, [("tests/mcp/test_reachability", "test_a", "passed")],
        ), root=root)  # no sidecar written
        r = te.assess_test_evidence("tests/mcp/test_reachability.py", now=_NOW)
        assert r.state == te.UNKNOWN
        assert any("metadata" in e for e in r.evidence)


def test_provenance_report_fingerprint_mismatch_yields_unknown(monkeypatch):
    te = _load_test_evidence()
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        _write_full(monkeypatch, te, _junit(
            _FRESH, [("tests/mcp/test_reachability", "test_a", "passed")],
        ), root=root, report_fp_override="deadbeef" * 8)
        r = te.assess_test_evidence("tests/mcp/test_reachability.py", now=_NOW)
        assert r.state == te.UNKNOWN
        assert any("fingerprint mismatch" in e for e in r.evidence)


def test_provenance_incomplete_execution_yields_unknown(monkeypatch):
    te = _load_test_evidence()
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        _write_full(monkeypatch, te, _junit(
            _FRESH, [("tests/mcp/test_reachability", "test_a", "passed")],
        ), root=root, status="interrupted", exit_code=2)
        r = te.assess_test_evidence("tests/mcp/test_reachability.py", now=_NOW)
        assert r.state == te.UNKNOWN
        assert any("not a completed run" in e for e in r.evidence)


def test_provenance_exit_code_zero_but_failures_yields_unknown(monkeypatch):
    te = _load_test_evidence()
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        # exit_code=0 but report records a failure -> inconsistent.
        _write_full(monkeypatch, te, _junit(
            _FRESH, [("tests/mcp/test_reachability", "test_a", "failed")],
            failures=1,
        ), root=root, exit_code=0)
        r = te.assess_test_evidence("tests/mcp/test_reachability.py", now=_NOW)
        assert r.state == te.UNKNOWN
        assert any("inconsistent" in e or "exit_code" in e for e in r.evidence)


def test_provenance_nonzero_exit_with_failures_yields_failed(monkeypatch):
    te = _load_test_evidence()
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        _write_full(monkeypatch, te, _junit(
            _FRESH, [("tests/mcp/test_reachability", "test_a", "failed")],
            failures=1,
        ), root=root, exit_code=1)
        r = te.assess_test_evidence("tests/mcp/test_reachability.py", now=_NOW)
        assert r.state == te.FAILED


def test_provenance_source_fingerprint_mismatch_yields_unknown(monkeypatch):
    te = _load_test_evidence()
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        _write_full(monkeypatch, te, _junit(
            _FRESH, [("tests/mcp/test_reachability", "test_a", "passed")],
        ), root=root, source_fp="0" * 64)  # stale / wrong source
        r = te.assess_test_evidence("tests/mcp/test_reachability.py", now=_NOW)
        assert r.state == te.UNKNOWN
        assert any("source fingerprint" in e for e in r.evidence)


def test_provenance_stale_report_yields_unknown(monkeypatch):
    te = _load_test_evidence()
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        old = (_NOW - timedelta(hours=48)).isoformat()
        _write_full(monkeypatch, te, _junit(
            old, [("tests/mcp/test_reachability", "test_a", "passed")],
        ), root=root)
        r = te.assess_test_evidence("tests/mcp/test_reachability.py", now=_NOW)
        assert r.state == te.UNKNOWN
        assert any("stale" in e for e in r.evidence)


def test_provenance_skipped_only_never_passed(monkeypatch):
    te = _load_test_evidence()
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        _write_full(monkeypatch, te, _junit(_FRESH, [
            ("tests/mcp/test_x", "test_a", "skipped"),
        ]), root=root)
        r = te.assess_test_evidence("tests/mcp/test_x.py", now=_NOW)
        assert r.state != te.PASSED


def test_provenance_collection_error_never_passed(monkeypatch):
    te = _load_test_evidence()
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        _write_full(monkeypatch, te, _junit(
            _FRESH, [], errors=1, tests=0,
        ), root=root, exit_code=2)
        r = te.assess_test_evidence("tests/mcp/test_x.py", now=_NOW)
        assert r.state != te.PASSED


def test_provenance_evidence_paths_repo_relative(monkeypatch):
    te = _load_test_evidence()
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        _write_full(monkeypatch, te, _junit(
            _FRESH, [("tests/mcp/test_reachability", "test_a", "passed")],
        ), root=root)
        r = te.assess_test_evidence("tests/mcp/test_reachability.py", now=_NOW)
        for e in r.evidence:
            assert not e.startswith("/")
            assert "/home/" not in e


def test_provenance_test_file_existence_alone_yields_unknown(monkeypatch):
    te = _load_test_evidence()
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        monkeypatch.setattr(te, "JUNIT_REPORT", root / "junit.xml")
        monkeypatch.setattr(te, "META_SIDECAR", root / "junit.meta.json")
        monkeypatch.setattr(te, "ROOT", root)
        assert (REPO_ROOT / "tests" / "mcp" / "test_reachability.py").exists()
        r = te.assess_test_evidence("tests/mcp/test_reachability.py", now=_NOW)
        assert r.state == te.UNKNOWN


def test_provenance_scope_mismatch_yields_unknown(monkeypatch):
    """A path outside the declared execution scope cannot be concluded."""
    te = _load_test_evidence()
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        _write_full(monkeypatch, te, _junit(
            _FRESH, [("tests/other/test_y", "test_a", "passed")],
        ), root=root, scope="tests/other/")
        r = te.assess_test_evidence("tests/mcp/test_reachability.py", now=_NOW)
        assert r.state == te.UNKNOWN


# ─── Backward compatibility of project_context ────────────────────────────


def test_project_context_keeps_keys_and_adds_test_evidence():
    import sys
    import sysconfig

    site_packages = sysconfig.get_paths()["purelib"]
    filtered = [
        e for e in sys.path if e not in ("", str(REPO_ROOT), site_packages)
    ]
    sys.path[:] = [site_packages, str(REPO_ROOT), *filtered]
    import mcp  # noqa: F401
    import mcp.server as mcp_server

    local_server = str(REPO_ROOT / "mcp" / "server")
    if local_server not in mcp_server.__path__:
        mcp_server.__path__.append(local_server)

    from mcp.server.tools import project_tools

    parsed = json.loads(project_tools.project_context())
    for key in ("vision", "architecture", "entities", "roadmap",
                "status", "rules", "skills", "reachability"):
        assert key in parsed
    assert "test_evidence" in parsed
    assert parsed["test_evidence"]["state"] in {
        "PASSED", "FAILED", "NOT_RUN", "UNKNOWN",
    }
