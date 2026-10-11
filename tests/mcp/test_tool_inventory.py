"""Focused P0-C.4.1 test: MCP tool inventory drift detection (D17).

The **code** (`mcp/server/main.py`) is authoritative for the registered MCP tool
inventory — the manually maintained `test/master-development-matrix.md` is NOT
proof of registration (it currently lists tools, such as
``get_implementation_status``, that no longer exist).

This test extracts the ``@mcp.tool``-decorated function names from the server
source via AST (framework-version independent — no FastMCP internals) and
compares them against the explicitly declared expected inventory below.

Behaviour when the inventory changes:
  * a tool is ADDED/RENAMED/REMOVED without updating ``EXPECTED`` -> the
    set-equality assertions fail, forcing a deliberate update.
Pure-unit: reads a source file only. No DB, network, or lifespan startup.
"""

from __future__ import annotations

import ast
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
MAIN_PY = REPO_ROOT / "mcp" / "server" / "main.py"

# Declared expected inventory (26 tools). Update deliberately when the tool
# surface changes — this list is the review gate, not a copy of production.
EXPECTED = {
    # project docs / context
    "search_project",
    "project_vision",
    "project_architecture",
    "project_entities",
    "project_roadmap",
    "project_status",
    "development_rules",
    "all_skills",
    "project_context",
    "domain_context",
    # backlog
    "create_task",
    "list_tasks",
    "update_task",
    "update_project_status",
    # deal governance / copilot
    "check_deal_completeness",
    "validate_document_package",
    "get_regulation",
    "check_deal_status",
    "check_deal_risks",
    "get_regulation_updates",
    "get_next_actions",
    # project memory (P0-B.1)
    "get_current_phase",
    "get_completed_work",
    "get_remaining_tasks",
    "get_blocked_work",
    "get_next_task",
}

# Tools that the stale master matrix lists as "operational" but that are NOT
# registered. Kept explicit so the D17 regression is pinned.
MATRIX_ONLY_TOOLS = {
    "get_project_identity",
    "get_project_context",
    "get_architecture_context",
    "get_adr_context",
    "get_implementation_status",
    "get_runtime_status",
    "get_product_pilot_status",
    "get_evidence",
    "search_project_context",
}


def _registered_tool_names() -> set[str]:
    """Extract ``@mcp.tool``-decorated function names from the server source."""
    tree = ast.parse(MAIN_PY.read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.FunctionDef):
            for dec in node.decorator_list:
                ident = dec.attr if isinstance(dec, ast.Attribute) else getattr(dec, "id", None)
                if ident == "tool":
                    names.add(node.name)
    return names


def test_registered_inventory_matches_declared_expected():
    actual = _registered_tool_names()
    assert actual == EXPECTED, (
        f"tool inventory drift:\n  added:   {actual - EXPECTED}\n"
        f"  removed: {EXPECTED - actual}"
    )


def test_no_matrix_only_tools_are_registered():
    """The superseded-generation tools must NOT reappear (D17)."""
    actual = _registered_tool_names()
    resurrected = actual & MATRIX_ONLY_TOOLS
    assert not resurrected, f"superseded tools registered again: {resurrected}"


def test_inventory_is_non_trivial():
    """Guard against a parse regression silently yielding an empty set."""
    assert len(_registered_tool_names()) == 26
