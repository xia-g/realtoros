#!/usr/bin/env bash
#
# Reproducible targeted MCP test command.
#
# Scope: project-memory core (indexes, writer, AST guard, reader contract) plus
# the MCP transport suite. Deliberately NOT `tests/` — Branch A and the wider
# backend have their own state and must not be pulled into this gate.
#
# Usage (from anywhere):
#   scripts/mcp-targeted-tests.sh              # full targeted set
#   scripts/mcp-targeted-tests.sh --memory     # core only
#   scripts/mcp-targeted-tests.sh --transport  # transport only
#   scripts/mcp-targeted-tests.sh -k origin    # extra pytest args pass through
#
# Isolation: all snapshot paths are redirected into a throwaway directory, so a
# run can never touch the real state dir under ~/.local/state/realtoros.

set -uo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="$REPO/venv/bin/python"
[[ -x "$PY" ]] || { echo "missing project python: $PY" >&2; exit 1; }

MEMORY=(
  tests/mcp/test_memory_index.py
  tests/mcp/test_source_index.py
  tests/mcp/test_project_memory_tools_v2.py
  tests/mcp/test_index_persist_guard.py
  tests/mcp/test_snapshot_writer.py
)
TRANSPORT=(
  tests/mcp/test_mcp_protocol_standard.py
  tests/mcp/test_api_bridge_r1r2.py
  tests/mcp/test_http_dispatch_contract.py
  tests/mcp/test_tenant_policy_s2s3.py
  tests/mcp/test_tool_inventory.py
)

case "${1:-}" in
  --memory)    FILES=("${MEMORY[@]}");    shift ;;
  --transport) FILES=("${TRANSPORT[@]}"); shift ;;
  --help|-h)   sed -n '2,20p' "${BASH_SOURCE[0]}"; exit 0 ;;
  *)           FILES=("${MEMORY[@]}" "${TRANSPORT[@]}") ;;
esac

TMPD="$(mktemp -d "${TMPDIR:-/tmp}/realtoros-mcp-tests-XXXXXX")" || exit 1
trap 'rm -rf "$TMPD"' EXIT

export PYTHONPATH="$REPO:$REPO/backend"
export PYTHONDONTWRITEBYTECODE=1
export REALTOROS_MCP_MEMORY_INDEX="$TMPD/index.json"
export REALTOROS_MCP_SOURCE_INDEX="$TMPD/source-index.json"

cd "$REPO" || exit 1
"$PY" -m pytest -q -p no:cacheprovider "${FILES[@]}" "$@"
RC=$?

LEFT="$(find "$TMPD" -type f | wc -l)"
echo "pytest_exit=$RC tmp_files=$LEFT"
exit "$RC"
