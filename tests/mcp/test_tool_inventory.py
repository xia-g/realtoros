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

# Declared expected inventory (29 tools). Update deliberately when the tool
# surface changes — this list is the review gate, not a copy of production.
EXPECTED = {
    # project docs / context
    "search_project",
    "search_project_memory",
    "get_project_document",
    "project_vision",
    "project_architecture",
    "project_entities",
    "project_roadmap",
    "project_status",
    "development_rules",
    "all_skills",
    "project_context",
    "domain_context",
    # knowledge (Phase 4B, async)
    "knowledge_revision",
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


def _decorated_tool_nodes() -> list[ast.FunctionDef | ast.AsyncFunctionDef]:
    """Return top-level ``@mcp.tool``-decorated function nodes."""
    tree = ast.parse(MAIN_PY.read_text(encoding="utf-8"))
    nodes: list[ast.FunctionDef | ast.AsyncFunctionDef] = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for dec in node.decorator_list:
                ident = dec.attr if isinstance(dec, ast.Attribute) else getattr(dec, "id", None)
                if ident == "tool":
                    nodes.append(node)
    return nodes


def _registered_tool_names() -> set[str]:
    """Extract ``@mcp.tool``-decorated function names from the server source.

    Counts both ``def`` and ``async def`` — async tools (e.g.
    ``knowledge_revision``) are registered exactly like sync ones.
    """
    return {node.name for node in _decorated_tool_nodes()}


def _async_tool_names() -> set[str]:
    """Names of ``@mcp.tool``-decorated ``async def`` functions."""
    return {
        node.name
        for node in _decorated_tool_nodes()
        if isinstance(node, ast.AsyncFunctionDef)
    }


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
    assert len(_registered_tool_names()) == 29


def test_knowledge_revision_is_registered():
    """Phase 4B: the async knowledge tool must be part of the inventory."""
    assert "knowledge_revision" in _registered_tool_names()


def test_exactly_one_async_tool_is_registered():
    """Only ``knowledge_revision`` is async; any new async tool needs review."""
    assert _async_tool_names() == {"knowledge_revision"}


def test_inventory_set_difference_fails_on_drift():
    """Retain explicit set-difference drift detection (added/removed)."""
    actual = _registered_tool_names()
    added = actual - EXPECTED
    removed = EXPECTED - actual
    assert not added, f"unexpected newly registered tools (update EXPECTED): {added}"
    assert not removed, f"declared tools no longer registered: {removed}"
