#!/usr/bin/env bash
#
# P0-C.2 slice 3A — authoritative local MCP test evidence generator.
#
# Runs ONLY the MCP suite (tests/mcp/) with the SDK-first import workaround,
# captures the real pytest exit code, and writes:
#   .hermes/test-results/junit.xml        — JUnit XML (pytest --junitxml)
#   .hermes/test-results/junit.meta.json  — execution metadata sidecar
#
# The sidecar binds the report to a specific execution + source revision so
# mcp/server/test_evidence.py can distinguish a trustworthy run from an
# arbitrary/stale XML file. Completion metadata is written ONLY after pytest
# and the report have finished. A nonzero test exit code is preserved.
#
# Scope: tests/mcp/ only — no DB-mutating / service / integration tests.
# Does NOT modify run_mcp.py, CI, dependencies, .env, or app config.

set -uo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

PY="$ROOT/.venv/bin/python"
OUT_DIR="$ROOT/.hermes/test-results"
JUNIT="$OUT_DIR/junit.xml"
META="$OUT_DIR/junit.meta.json"
TMP_JUNIT="$OUT_DIR/.junit.xml.tmp"
TMP_META="$OUT_DIR/.junit.meta.json.tmp"

SCOPE="tests/mcp/"

if [ ! -x "$PY" ]; then
  echo "ERROR: python interpreter not found at $PY" >&2
  exit 2
fi

mkdir -p "$OUT_DIR"

# --- capture provenance BEFORE the run (so the fingerprint is pre-execution) ---
GIT_HEAD="$(git rev-parse HEAD 2>/dev/null || echo unknown)"
STARTED_AT="$(date -u +%Y-%m-%dT%H:%M:%SZ)"

# Source fingerprint: sha256 over the sorted (relpath, content-sha256) list of
# the MCP server source tree that this suite actually exercises. Narrow and
# deterministic — no git-index dependency.
SRC_FP="$(
  cd "$ROOT" && find mcp/server -type f -name '*.py' ! -path '*/__pycache__/*' \
    | LC_ALL=C sort \
    | while IFS= read -r f; do printf '%s %s\n' "$f" "$(sha256sum "$f" | cut -d' ' -f1)"; done \
    | sha256sum | cut -d' ' -f1
)"

echo "========================================"
echo "MCP test evidence run"
echo "  scope:      $SCOPE"
echo "  git HEAD:   $GIT_HEAD"
echo "  started:    $STARTED_AT"
echo "  src fp:     $SRC_FP"
echo "========================================"

# --- run pytest (SDK-first workaround; do NOT edit run_mcp.py) ---------------
# Pre-import the installed mcp SDK and put site-packages ahead of repo root so
# the repo-local mcp/ package cannot shadow it.
"$PY" - "$ROOT" "$TMP_JUNIT" "$SCOPE" <<'PYEOF'
import sys, sysconfig, pathlib
root = pathlib.Path(sys.argv[1])
tmp_junit = sys.argv[2]
scope = sys.argv[3]
sp = sysconfig.get_paths()["purelib"]
sys.path[:] = [sp, str(root)] + [e for e in sys.path if e not in ("", str(root), sp)]
import mcp, mcp.server  # noqa: F401  (pin SDK before repo shadow)
import pytest
sys.exit(pytest.main([scope, "-q", "-p", "no:cacheprovider", f"--junitxml={tmp_junit}"]))
PYEOF
RC=$?

FINISHED_AT="$(date -u +%Y-%m-%dT%H:%M:%SZ)"

# --- only publish the report if pytest produced one -------------------------
REPORT_FP="null"
REPORT_PRESENT="false"
if [ -f "$TMP_JUNIT" ]; then
  mv "$TMP_JUNIT" "$JUNIT"
  REPORT_PRESENT="true"
  REPORT_FP="\"$(sha256sum "$JUNIT" | cut -d' ' -f1)\""
fi

# Completion status: 'completed' only if pytest ran to completion. A collection
# error or crash still yields a nonzero RC; we never call that 'completed'.
STATUS="completed"
if [ "$RC" -eq 5 ]; then
  # pytest exit 5 = no tests collected -> not a trustworthy completion.
  STATUS="no_tests_collected"
fi

# --- write sidecar AFTER the run and report are final -----------------------
cat > "$TMP_META" <<JSON
{
  "schema": 1,
  "scope": "$SCOPE",
  "started_at": "$STARTED_AT",
  "finished_at": "$FINISHED_AT",
  "status": "$STATUS",
  "exit_code": $RC,
  "git_head": "$GIT_HEAD",
  "source_fingerprint": "$SRC_FP",
  "source_fingerprint_scope": "mcp/server/**/*.py",
  "report_present": $REPORT_PRESENT,
  "report_fingerprint": $REPORT_FP
}
JSON
mv "$TMP_META" "$META"

echo "----------------------------------------"
echo "exit_code:        $RC"
echo "status:           $STATUS"
echo "junit xml:        ${JUNIT#$ROOT/}"
echo "metadata:         ${META#$ROOT/}"
echo "report fp:        $REPORT_FP"
echo "----------------------------------------"

# Preserve the real pytest exit code so callers/CI see the true result.
exit "$RC"
