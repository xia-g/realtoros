"""Bridge between backend MCP router and the MCP server tools.

This module imports the actual tool functions from the MCP server
and registers them with the MCP router.

Import contract (R1 fix, 2026-10-12): the MCP server tool modules are
imported as package members — ``mcp.server.tools.project_tools`` and
``mcp.server.tools.deal_tools`` — because they use intra-package relative
imports (``from ..memory import ...``). The previous ``sys.path`` hack
imported them as top-level ``tools.*``, which broke the relative imports
with ``ImportError: attempted relative import beyond top-level package``
and left every tool registered as ``None``.

Two resolution paths, mirroring the maintained ``run_mcp.py`` launcher:

1. Direct: the repository-root ``mcp`` package wins the ``mcp`` name (the
   uvicorn runtime runs with cwd=repo root, and no backend module imports
   the installed ``mcp`` SDK), so ``mcp.server.tools.*`` resolves locally.
2. SDK-first fallback: when the installed ``mcp`` SDK already owns the
   ``mcp`` name (e.g. site-packages precedes the repo root), the local
   ``mcp/server`` directory is appended to ``mcp.server.__path__`` so the
   local tool modules resolve alongside the SDK. This never edits
   ``__init__.py`` files and never inserts bare tool directories on
   ``sys.path``.

If the package import still fails, the failure is logged loudly and the
registry keeps its honest ``None`` values — a silent partial registration
is treated as a defect (integrity guard below).
"""

from __future__ import annotations

import logging
from pathlib import Path

from backend.api.routes.mcp import register_mcp_tool, get_mcp_tool, get_all_mcp_tools

logger = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parents[3]

# Documented tool-name contracts (R1). Module-level so tests can verify the
# registry against them even if the import itself fails.
PROJECT_TOOL_NAMES: tuple[str, ...] = (
    "get_vision",
    "get_architecture",
    "get_entities",
    "get_roadmap",
    "get_project_status",
    "get_development_rules",
    "get_all_skills",
    "project_context",
    "search_project_docs",
    "search_project_memory",
    "get_project_document",
    "domain_context",
    "create_task",
    "list_tasks",
    "update_task",
    "update_project_status",
)
DEAL_TOOL_NAMES: tuple[str, ...] = (
    "check_deal_completeness",
    "validate_document_package",
    "get_regulation",
    "check_deal_status",
    "check_deal_risks",
    "get_regulation_updates",
    "get_next_actions",
)

# Knowledge tools (Phase 4B): the only async MCP server tool today.
KNOWLEDGE_TOOL_NAMES: tuple[str, ...] = ("knowledge_revision",)

# Project-memory tools (Phase 4N): FastMCP-free implementations shared with the
# stdio server. Imported from ``mcp.server.tools.memory_tools`` — never from
# ``mcp.server.main`` (which imports FastMCP, absent from the service venv).
MEMORY_TOOL_NAMES: tuple[str, ...] = (
    "get_current_phase",
    "get_completed_work",
    "get_remaining_tasks",
    "get_blocked_work",
    "get_next_task",
)

# HTTP-surface aliases (Phase 4B). These catalog names map to the SAME
# callables as the canonical get_* tools — they are aliases, not new
# capabilities, and must never grow separate implementations.
PROJECT_TOOL_ALIASES: tuple[tuple[str, str], ...] = (
    ("project_vision", "get_vision"),
    ("project_architecture", "get_architecture"),
    ("project_entities", "get_entities"),
    ("project_roadmap", "get_roadmap"),
    # Phase 4N: parity with the stdio server's memory-tool aliases.
    ("all_skills", "get_all_skills"),
    ("project_status", "get_project_status"),
    ("development_rules", "get_development_rules"),
    ("search_project", "search_project_docs"),
)
TOOL_ALIAS_NAMES: tuple[str, ...] = tuple(alias for alias, _ in PROJECT_TOOL_ALIASES)


def _import_project_tools():
    """Import the MCP server project tools as package members (R1)."""
    from mcp.server.tools.project_tools import (  # noqa: F401  (re-exported below)
        get_vision,
        get_architecture,
        get_entities,
        get_roadmap,
        get_project_status,
        get_development_rules,
        get_all_skills,
        project_context,
        search_project_docs,
        search_project_memory,
        get_project_document,
        domain_context,
        create_task,
        list_tasks,
        update_task,
        update_project_status,
    )

    return {
        "get_vision": get_vision,
        "get_architecture": get_architecture,
        "get_entities": get_entities,
        "get_roadmap": get_roadmap,
        "get_project_status": get_project_status,
        "get_development_rules": get_development_rules,
        "get_all_skills": get_all_skills,
        "project_context": project_context,
        "search_project_docs": search_project_docs,
        "search_project_memory": search_project_memory,
        "get_project_document": get_project_document,
        "domain_context": domain_context,
        "create_task": create_task,
        "list_tasks": list_tasks,
        "update_task": update_task,
        "update_project_status": update_project_status,
    }


def _import_deal_tools():
    """Import the MCP server deal tools as package members (R1)."""
    from mcp.server.tools.deal_tools import (  # noqa: F401  (re-exported below)
        check_deal_completeness,
        validate_document_package,
        get_regulation,
        check_deal_status,
        check_deal_risks,
        get_regulation_updates,
        get_next_actions,
    )

    return {
        "check_deal_completeness": check_deal_completeness,
        "validate_document_package": validate_document_package,
        "get_regulation": get_regulation,
        "check_deal_status": check_deal_status,
        "check_deal_risks": check_deal_risks,
        "get_regulation_updates": get_regulation_updates,
        "get_next_actions": get_next_actions,
    }


def _import_knowledge_tools():
    """Import the MCP server knowledge tools as package members."""
    from mcp.server.tools.project_tools import get_knowledge_revision

    return {
        "knowledge_revision": get_knowledge_revision,
    }


def _import_memory_tools():
    """Import the FastMCP-free project-memory tools as package members."""
    from mcp.server.tools.memory_tools import (
        get_current_phase,
        get_completed_work,
        get_remaining_tasks,
        get_blocked_work,
        get_next_task,
    )

    return {
        "get_current_phase": get_current_phase,
        "get_completed_work": get_completed_work,
        "get_remaining_tasks": get_remaining_tasks,
        "get_blocked_work": get_blocked_work,
        "get_next_task": get_next_task,
    }


def _build_tool_aliases(project_tools: dict[str, object]) -> dict[str, object]:
    """Map alias catalog names onto the SAME callable objects (Phase 4B)."""
    return {alias: project_tools[target] for alias, target in PROJECT_TOOL_ALIASES}


def _ensure_local_server_package_resolvable() -> None:
    """SDK-first fallback: make the local ``mcp/server`` dir resolvable.

    Appends the local server directory to ``mcp.server.__path__`` when the
    installed ``mcp`` SDK owns the top-level ``mcp`` name. No-op when the
    repository-local package already won (the local dir is then already on
    the package's search path via its parent).
    """
    import sys

    if "mcp" not in sys.modules:
        # The direct import below would already resolve locally; nothing to do.
        return

    import mcp.server as mcp_server

    local_server = str(REPO_ROOT / "mcp" / "server")
    if local_server not in getattr(mcp_server, "__path__", []):
        mcp_server.__path__.append(local_server)


# Import the MCP server tools
try:
    project_tools: dict[str, object] | None = None
    deal_tools: dict[str, object] | None = None
    knowledge_tools: dict[str, object] | None = None
    memory_tools: dict[str, object] | None = None
    try:
        project_tools = _import_project_tools()
        deal_tools = _import_deal_tools()
        knowledge_tools = _import_knowledge_tools()
        memory_tools = _import_memory_tools()
    except (ImportError, ModuleNotFoundError):
        # SDK-first context: the installed ``mcp`` SDK owns the ``mcp`` name.
        # Make the local server directory resolvable as ``mcp.server.*`` and
        # retry once (same mechanism as run_mcp.py / tests/mcp _prepare_path).
        _ensure_local_server_package_resolvable()
        project_tools = _import_project_tools()
        deal_tools = _import_deal_tools()
        knowledge_tools = _import_knowledge_tools()
        memory_tools = _import_memory_tools()

    logger.info("MCP server tools imported successfully")

    # Aliases share the canonical callables — no new capabilities.
    alias_tools = _build_tool_aliases(project_tools)

    # Integrity guard (R1, extended in Phase 4B/4N): refuse a silent/partial
    # registration. Every tool function must be callable BEFORE any registry
    # entry is touched.
    _all_tools = {
        **project_tools,
        **deal_tools,
        **knowledge_tools,
        **memory_tools,
        **alias_tools,
    }
    _non_callable = sorted(
        name for name, func in _all_tools.items() if not callable(func)
    )
    if _non_callable:
        raise RuntimeError(
            "MCP server tools failed integrity check; non-callable imports: "
            + ", ".join(_non_callable)
        )

    # Register all project tools
    for name, func in project_tools.items():
        register_mcp_tool(name, func)

    # Register all deal tools
    for name, func in deal_tools.items():
        register_mcp_tool(name, func)

    # Register knowledge tools (async implementations)
    for name, func in knowledge_tools.items():
        register_mcp_tool(name, func)

    # Register project-memory tools (Phase 4N)
    for name, func in memory_tools.items():
        register_mcp_tool(name, func)

    # Register alias names onto the same callables
    for name, func in alias_tools.items():
        register_mcp_tool(name, func)

    # Registry-membership guard (R1): every contracted tool name must exist in
    # the registry with a callable value. register_mcp_tool silently no-ops for
    # names outside the registry — this turns that silent skip into a failure.
    _registry = get_all_mcp_tools()
    _missing = sorted(
        name
        for name in (
            *PROJECT_TOOL_NAMES,
            *DEAL_TOOL_NAMES,
            *KNOWLEDGE_TOOL_NAMES,
            *MEMORY_TOOL_NAMES,
            *TOOL_ALIAS_NAMES,
        )
        if not callable(_registry.get(name))
    )
    if _missing:
        raise RuntimeError(
            "MCP tool registration incomplete; missing/non-callable in registry: "
            + ", ".join(_missing)
        )

    logger.info("All MCP tools registered: %d", len(get_all_mcp_tools()))

except ImportError as e:
    logger.error("Failed to import MCP server tools", exc_info=True)
    logger.warning("MCP tools will be available but not implemented yet")
except Exception as e:
    logger.error("Unexpected error importing MCP tools", exc_info=True)


# Export the bridge for testing
__all__ = [
    "register_mcp_tool",
    "get_mcp_tool",
    "get_all_mcp_tools",
    "PROJECT_TOOL_NAMES",
    "DEAL_TOOL_NAMES",
    "KNOWLEDGE_TOOL_NAMES",
    "MEMORY_TOOL_NAMES",
    "TOOL_ALIAS_NAMES",
]
