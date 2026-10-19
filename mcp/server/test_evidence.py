"""Additive, evidence-based TEST EXECUTION status for MCP project_context.

P0-C.2 slice 3 (+3A hardening). This module answers: do we have a TRUSTWORTHY
machine-readable execution artifact proving what happened when the tests ran?

Design principle: honesty over helpfulness. With no authoritative artifact, the
answer is UNKNOWN — never inferred from test-file existence, filenames,
documentation, or static source inspection.

Evidence source
---------------
TWO artifacts, produced together by ``scripts/run_mcp_tests.sh``:

    .hermes/test-results/junit.xml        — pytest JUnit XML
    .hermes/test-results/junit.meta.json  — execution metadata sidecar

Neither alone is trusted. A JUnit XML file dropped at the canonical path is NOT
authoritative: the sidecar must bind it to a concrete execution and source
revision (see the rules below).

Provenance / freshness rules (ALL must hold for a non-UNKNOWN result)
---------------------------------------------------------------------
  1. Canonical report exists and parses as JUnit XML.
  2. Sidecar exists, parses as JSON, and its ``report_fingerprint`` matches the
     sha256 of the report bytes.
  3. Sidecar is marked ``status == "completed"`` (an interrupted/no-collected
     run is never success).
  4. Sidecar ``exit_code`` is consistent with the report: 0 iff no failures and
     no errors; nonzero iff failures/errors are present.
  5. Sidecar ``source_fingerprint`` matches the CURRENT fingerprint of the MCP
     source tree — proving the report corresponds to the present source state.
  6. Timestamp is valid and within ``MAX_AGE``.
  7. No collection error in the report.
  8. Declared ``scope`` covers the requested test path.
  9. Mapped cases exist and are unambiguous.

If ANY rule fails -> UNKNOWN. Absence from a partial report is never NOT_RUN.

States
------
  PASSED    — all mapped cases successful in a fresh, complete, source-bound run
  FAILED    — a mapped case has a confirmed failure/error in such a run
  NOT_RUN   — a COMPLETE authoritative run explicitly shows the mapped cases were
              not executed (only asserted via a declared full scope)
  UNKNOWN   — everything else (missing/stale/incomplete/unverifiable/unmappable)

Evidence strings are repository-relative and contain no source contents, no
secrets, and no absolute paths.
"""

from __future__ import annotations

import hashlib
import json
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

# Canonical, dedicated location for a trusted pytest run (report + sidecar).
RESULTS_DIR = ROOT / ".hermes" / "test-results"
JUNIT_REPORT = RESULTS_DIR / "junit.xml"
META_SIDECAR = RESULTS_DIR / "junit.meta.json"

# Source tree whose fingerprint must match for the report to be considered
# bound to the current source. Kept narrow — the MCP server package.
SOURCE_ROOT = ROOT / "mcp" / "server"

# A report older than this is treated as stale -> UNKNOWN.
MAX_AGE = timedelta(hours=24)

PASSED = "PASSED"
FAILED = "FAILED"
NOT_RUN = "NOT_RUN"
UNKNOWN = "UNKNOWN"


@dataclass
class TestEvidence:
    state: str
    evidence: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"state": self.state, "evidence": list(self.evidence)}


def _rel(path: Path) -> str:
    try:
        return str(path.relative_to(ROOT))
    except ValueError:
        return path.name


def _parse_timestamp(raw: str | None) -> datetime | None:
    """Parse an ISO-8601 timestamp; returns tz-aware or None."""
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def compute_source_fingerprint(source_root: Path | None = None) -> str:
    """sha256 over the sorted (relpath, content-sha256) list of .py sources.

    Matches the algorithm used by ``scripts/run_mcp_tests.sh`` so the recorded
    and current fingerprints are directly comparable. Deterministic; no git
    dependency.
    """
    root = source_root if source_root is not None else SOURCE_ROOT
    if not root.is_dir():
        return ""
    entries: list[tuple[str, str]] = []
    for path in root.rglob("*.py"):
        if "__pycache__" in path.parts:
            continue
        try:
            data = path.read_bytes()
        except OSError:
            continue
        rel = str(path.relative_to(root.parent.parent)) if root.parent.parent in path.parents else path.name
        entries.append((rel, hashlib.sha256(data).hexdigest()))
    entries.sort()
    h = hashlib.sha256()
    for rel, digest in entries:
        h.update(rel.encode("utf-8"))
        h.update(b" ")
        h.update(digest.encode("utf-8"))
        h.update(b"\n")
    return h.hexdigest()


def _sha256_file(path: Path) -> str | None:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


@dataclass
class _JUnitReport:
    """Parsed facts from a JUnit XML report."""

    timestamp: datetime | None
    cases: dict[str, str] = field(default_factory=dict)
    scope_nodeids: set[str] | None = None
    had_collection_error: bool = False
    failures: int = 0
    errors: int = 0


def _outcome(testcase: ET.Element) -> str:
    for child in testcase:
        if child.tag == "failure":
            return "failed"
        if child.tag == "error":
            return "error"
        if child.tag == "skipped":
            return "skipped"
    return "passed"


def _parse_junit(text: str) -> _JUnitReport | None:
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return None

    if root.tag == "testsuites":
        suites = list(root)
    elif root.tag == "testsuite":
        suites = [root]
    else:
        return None

    timestamp: datetime | None = None
    cases: dict[str, str] = {}
    had_collection_error = False
    total_failures = 0
    total_errors = 0

    for suite in suites:
        if suite.tag != "testsuite":
            continue
        if timestamp is None:
            timestamp = _parse_timestamp(suite.get("timestamp"))
        try:
            errors = int(suite.get("errors") or "0")
            failures = int(suite.get("failures") or "0")
            tests = int(suite.get("tests") or "0")
        except ValueError:
            errors = failures = tests = 0
        total_errors += errors
        total_failures += failures
        if errors > 0 and tests == 0:
            had_collection_error = True

        for case in suite.iter("testcase"):
            classname = case.get("classname") or ""
            name = case.get("name") or ""
            if classname:
                nodeid = f"{classname.replace('.', '/')}.py::{name}"
            else:
                nodeid = name
            cases[nodeid] = _outcome(case)

    return _JUnitReport(
        timestamp=timestamp,
        cases=cases,
        had_collection_error=had_collection_error,
        failures=total_failures,
        errors=total_errors,
    )


def _read_report() -> tuple[str | None, bool]:
    try:
        if not JUNIT_REPORT.exists():
            return None, False
        return JUNIT_REPORT.read_text(encoding="utf-8", errors="ignore"), True
    except OSError:
        return None, True


def _load_meta() -> tuple[dict | None, str]:
    """Load the sidecar. Returns (meta, reason) where reason explains failure."""
    if not META_SIDECAR.exists():
        return None, f"missing metadata sidecar at {_rel(META_SIDECAR)}"
    try:
        meta = json.loads(META_SIDECAR.read_text(encoding="utf-8", errors="ignore"))
    except (OSError, ValueError):
        return None, f"{_rel(META_SIDECAR)}: unreadable or malformed JSON"
    if not isinstance(meta, dict):
        return None, f"{_rel(META_SIDECAR)}: not a JSON object"
    return meta, ""


def _validate_provenance(report: _JUnitReport) -> tuple[bool, str]:
    """Validate sidecar binding + source binding. Returns (ok, reason)."""
    meta, reason = _load_meta()
    if meta is None:
        return False, reason

    # 2. report fingerprint matches the sidecar.
    actual_fp = _sha256_file(JUNIT_REPORT)
    if actual_fp is None:
        return False, f"{_rel(JUNIT_REPORT)}: unreadable for fingerprint check"
    recorded_fp = meta.get("report_fingerprint")
    if recorded_fp != actual_fp:
        return False, (
            f"{_rel(META_SIDECAR)}: report fingerprint mismatch "
            "(artifact not bound to this metadata)"
        )

    if not meta.get("report_present", False):
        return False, f"{_rel(META_SIDECAR)}: report not marked present"

    # 3. execution must be marked complete.
    if meta.get("status") != "completed":
        return False, (
            f"{_rel(META_SIDECAR)}: execution status "
            f"'{meta.get('status')}' is not a completed run"
        )

    # 4. exit code consistent with the report.
    rc = meta.get("exit_code")
    if not isinstance(rc, int):
        return False, f"{_rel(META_SIDECAR)}: exit_code missing or not an integer"
    report_has_failures = report.failures > 0 or report.errors > 0
    if rc == 0 and report_has_failures:
        return False, (
            f"{_rel(META_SIDECAR)}: exit_code=0 but report records "
            f"{report.failures} failure(s)/{report.errors} error(s)"
        )
    if rc != 0 and not report_has_failures:
        return False, (
            f"{_rel(META_SIDECAR)}: exit_code={rc} but report records no "
            "failures/errors (inconsistent)"
        )

    # 5. source fingerprint must match the CURRENT source state.
    recorded_src = meta.get("source_fingerprint")
    current_src = compute_source_fingerprint()
    if not recorded_src:
        return False, f"{_rel(META_SIDECAR)}: no source_fingerprint recorded"
    if recorded_src != current_src:
        return False, (
            "source fingerprint mismatch: the report predates the current "
            "mcp/server source state"
        )

    return True, ""


def assess_test_evidence(
    test_path: str | None = None,
    *,
    now: datetime | None = None,
    require_provenance: bool = True,
) -> TestEvidence:
    """Assess test-execution evidence for a repo-relative test path.

    ``test_path`` (e.g. ``tests/mcp/test_reachability.py``) scopes the query to
    cases under that file. When None, the assessment covers the whole report.

    When ``require_provenance`` is True (default), PASSED/FAILED additionally
    require a valid metadata sidecar bound to the current source state. Tests
    that exercise the parser in isolation may pass ``require_provenance=False``.
    """
    text, exists = _read_report()
    if not exists:
        return TestEvidence(UNKNOWN, [f"no execution report at {_rel(JUNIT_REPORT)}"])
    if text is None:
        return TestEvidence(UNKNOWN, [f"{_rel(JUNIT_REPORT)}: unreadable"])

    report = _parse_junit(text)
    if report is None:
        return TestEvidence(UNKNOWN, [f"{_rel(JUNIT_REPORT)}: not parseable as JUnit XML"])

    if report.timestamp is None:
        return TestEvidence(
            UNKNOWN,
            [f"{_rel(JUNIT_REPORT)}: no run timestamp (provenance unverifiable)"],
        )

    ref = now or datetime.now(tz=timezone.utc)
    age = ref - report.timestamp
    if age > MAX_AGE:
        return TestEvidence(
            UNKNOWN,
            [
                f"{_rel(JUNIT_REPORT)}: report is stale "
                f"(age={age.total_seconds() / 3600:.1f}h > "
                f"{MAX_AGE.total_seconds() / 3600:.0f}h)"
            ],
        )

    if report.had_collection_error:
        return TestEvidence(
            UNKNOWN,
            [f"{_rel(JUNIT_REPORT)}: run contains a collection error (incomplete)"],
        )

    # Provenance validation — required before any positive/negative claim.
    if require_provenance:
        ok, reason = _validate_provenance(report)
        if not ok:
            return TestEvidence(UNKNOWN, [reason])

        # 8. declared scope must cover the requested path.
        meta, _ = _load_meta()
        if test_path is not None and meta is not None:
            declared = str(meta.get("scope") or "").strip()
            if declared:
                # Scope is a directory/glob prefix; the requested path must live
                # inside it. Compare on path components, not raw substring.
                prefix = declared.rstrip("*").rstrip("/")
                if prefix and not (
                    test_path == prefix or test_path.startswith(prefix + "/")
                ):
                    return TestEvidence(
                        UNKNOWN,
                        [f"{test_path} is outside declared scope '{declared}'"],
                    )

    # Select cases relevant to the requested test path.
    if test_path is not None:
        scoped = {
            nodeid: outcome
            for nodeid, outcome in report.cases.items()
            if test_path in nodeid
        }
    else:
        scoped = dict(report.cases)

    if not scoped:
        if report.scope_nodeids is not None and test_path is not None:
            expected_for_path = {n for n in report.scope_nodeids if test_path in n}
            if expected_for_path:
                return TestEvidence(
                    NOT_RUN,
                    [
                        f"{_rel(JUNIT_REPORT)}: complete run declares "
                        f"{len(expected_for_path)} expected case(s) for "
                        f"{test_path}; none executed"
                    ],
                )
        return TestEvidence(
            UNKNOWN,
            [f"no executed cases mapped to '{test_path}' in {_rel(JUNIT_REPORT)}"],
        )

    outcomes = set(scoped.values())
    if outcomes & {"failed", "error"}:
        bad = sorted(n for n, o in scoped.items() if o in {"failed", "error"})
        return TestEvidence(FAILED, [f"{_rel(JUNIT_REPORT)}: failure in {bad[0]}"])
    if outcomes == {"skipped"}:
        return TestEvidence(
            UNKNOWN,
            [f"{_rel(JUNIT_REPORT)}: all mapped cases skipped — result not established"],
        )
    if "passed" in outcomes and outcomes <= {"passed", "skipped"}:
        return TestEvidence(
            PASSED,
            [
                f"{_rel(JUNIT_REPORT)}: {len(scoped)} mapped case(s) passed "
                f"(run {report.timestamp.isoformat()})"
            ],
        )

    return TestEvidence(
        UNKNOWN,
        [f"{_rel(JUNIT_REPORT)}: ambiguous outcome set {sorted(outcomes)}"],
    )


def test_evidence_summary() -> dict:
    """Whole-report evidence summary for the project-context response."""
    text, exists = _read_report()
    if not exists:
        return {
            "state": UNKNOWN,
            "source": _rel(JUNIT_REPORT),
            "present": False,
            "evidence": [f"no execution report at {_rel(JUNIT_REPORT)}"],
        }

    result = assess_test_evidence(None)
    return {
        "state": result.state,
        "source": _rel(JUNIT_REPORT),
        "present": True,
        "evidence": result.evidence,
    }
