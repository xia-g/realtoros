"""MCP (Model Context Protocol) Router - JSON-RPC 2.0 implementation.

This router integrates the RealtorOS MCP tools into the main FastAPI backend,
providing access via JSON-RPC 2.0 protocol on /api/v1/mcp endpoint.
All tools are callable via JSON-RPC method calls.
"""

from __future__ import annotations

import inspect
import json
import logging
from typing import Any, Dict

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response, status
from pydantic import BaseModel

from backend.api.dependencies import get_membership_repository, resolve_mcp_tenant_context
from backend.api.mcp_policy import (
    HTTP_BLOCKED_TOOLS,
    MCPPolicy,
    MUTATION_ROLE,
    MUTATING_TOOLS,
    RESOURCE_NOT_FOUND_CODE,
    TENANT_SCOPED_TOOLS,
    TOOL_ALIASES,
    canonical_tool_name,
    classify_tool_name,
    get_mcp_policy,
    role_allows_mutation,
)
from backend.api.routes.auth_mcp import get_current_mcp_user_or_403, MCPUser
from backend.config import settings
from backend.services.organization.repositories import OrganizationMembershipRepository

logger = logging.getLogger(__name__)

# NOTE (R3, 2026-10-12): no self-prefix here. The canonical mount lives in
# backend/api/router.py as api_router.include_router(..., prefix="/mcp"),
# which composes the canonical /api/v1/mcp/* paths. A legacy double-prefixed
# alias (/api/v1/mcp/mcp/*) is mounted separately in router.py for
# transition; keeping the prefix here too would duplicate the segment.
router = APIRouter(tags=["MCP"])


# ── JSON-RPC 2.0 Request/Response Models ────────────────────────────────

class JSONRPCRequest(BaseModel):
    jsonrpc: str = "2.0"
    method: str
    params: Dict[str, Any] | None = None
    id: int | str | None = None


class JSONRPCResponse(BaseModel):
    jsonrpc: str = "2.0"
    result: Any | None = None
    error: Dict[str, Any] | None = None
    id: int | str | None = None


class JSONRPCErrorResponse(BaseModel):
    jsonrpc: str = "2.0"
    error: Dict[str, Any]
    id: int | str | None = None


# ── MCP Tool Registry ─────────────────────────────────────────────────────

# Registry invariant (Phase 4B): callable-only. A name is present here only
# when its implementation was actually imported and registered (see
# ``mcp_tools_bridge``). Unimplemented catalog names are NEVER stored as
# ``None`` — they live in ``UNAVAILABLE_TOOL_NAMES`` and are advertised by
# /tools/list with ``implemented: false``.
MCP_TOOL_REGISTRY: Dict[str, callable] = {}

# Canonical Phase 7 names that have NO implementation in this codebase.
# Dispatch answers them with JSON-RPC -32601 "Tool not implemented: <name>";
# they are excluded from the callable registry by design (no fake tools).
UNAVAILABLE_TOOL_NAMES: frozenset[str] = frozenset(
    {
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
)

# Full advertised API catalog (implemented + unavailable), stable order.
# /tools/list is catalog-driven; MCP_TOOL_REGISTRY holds the callables only.
MCP_TOOL_CATALOG: tuple[str, ...] = (
    # Core context tools (3)
    "get_project_status",
    "get_all_skills",
    "project_context",
    # Project tools (18)
    "project_vision",
    "project_architecture",
    "project_entities",
    "project_roadmap",
    "get_development_rules",
    "search_project_docs",
    "domain_context",
    "create_task",
    "list_tasks",
    "update_task",
    "update_project_status",
    "get_vision",
    "get_architecture",
    "get_entities",
    "get_roadmap",
    # Project memory tools (5, Phase 4N — FastMCP-free HTTP/stdio parity)
    "get_current_phase",
    "get_completed_work",
    "get_remaining_tasks",
    "get_blocked_work",
    "get_next_task",
    # Stdio-parity aliases (4, Phase 4N — same callables as their canonicals)
    "all_skills",
    "project_status",
    "development_rules",
    "search_project",
    # Knowledge tools (1)
    "knowledge_revision",
    # Deal tools (7)
    "check_deal_completeness",
    "validate_document_package",
    "get_regulation",
    "check_deal_status",
    "check_deal_risks",
    "get_regulation_updates",
    "get_next_actions",
    # Canonical Phase 7 tools (9, unavailable)
    "get_project_identity",
    "get_project_context",
    "get_architecture_context",
    "get_adr_context",
    "get_implementation_status",
    "get_runtime_status",
    "get_product_pilot_status",
    "get_evidence",
    "search_project_context",
)


# ── Phase 4H S2/S3 HTTP dispatch policy ───────────────────────────────────
#
# The taxonomy and the authorization rules live in ``backend.api.mcp_policy``
# (single source of truth, importable without this router):
#
# * TENANT_SCOPED_TOOLS require an active tenant context AND the addressed
#   resource (deal / knowledge revision) must be owned by that tenant (S2).
# * MUTATING_TOOLS require an active membership with role_code == admin (S3);
#   ``HTTP_BLOCKED_TOOLS`` is the legacy S1 alias of this set.
# * TOOL_ALIASES are canonicalized before the policy check so an alias can
#   never be used to dodge either gate.
#
# Re-exported here for backward compatibility with callers/tests that import
# these names from the route module (imported at the top of this file).


# ── JSON-RPC 2.0 Implementation ────────────────────────────────────────────

@router.post("/")
async def handle_mcp_request(
    request: Request,
    user: MCPUser = Depends(get_current_mcp_user_or_403),
    repo: OrganizationMembershipRepository = Depends(get_membership_repository),
    policy: MCPPolicy = Depends(get_mcp_policy),
    x_organization_id: str | None = Header(None, alias="X-Organization-ID"),
) -> JSONRPCResponse:
    """
    MCP JSON-RPC 2.0 endpoint.
    
    Accepts JSON-RPC 2.0 requests and dispatches to registered MCP tools.
    Authentication is handled via Depends(get_current_mcp_user_or_403).
    Tenant-scoped tools additionally require an active organization
    membership and a resource owned by that organization (Phase 4H S2);
    mutating tools require an active admin membership (Phase 4H S3).
    
    Request format:
    {
      "jsonrpc": "2.0",
      "method": "<tool_name>",
      "params": { ...tool_params... },
      "id": 1
    }
    
    Response format:
    {
      "jsonrpc": "2.0",
      "result": <tool_result>,
      "id": 1
    }
    """
    
    # Parse request body
    try:
        body = await request.json()
    except json.JSONDecodeError as e:
        logger.error("Invalid JSON-RPC request: %s", e)
        return JSONRPCErrorResponse(
            jsonrpc="2.0",
            error={"code": -32700, "message": "Parse error"},
            id=None,
        )
    
    # Validate JSON-RPC version
    if body.get("jsonrpc") != "2.0":
        return JSONRPCErrorResponse(
            jsonrpc="2.0",
            error={"code": -32600, "message": "Invalid JSON-RPC version"},
            id=body.get("id"),
        )
    
    # Validate required fields
    if "method" not in body:
        return JSONRPCErrorResponse(
            jsonrpc="2.0",
            error={"code": -32600, "message": "Invalid Request: missing method"},
            id=body.get("id"),
        )
    
    method = body["method"]
    params = body.get("params", {})
    req_id = body.get("id")
    
    logger.info("MCP request: method=%s user=%s req_id=%s", method, user.user_id, req_id)

    # ── Phase 4I: fail-closed classification, then S2/S3 authorization ────
    #
    # Classification is the single entry point: a method that does not resolve
    # to ``tenant`` / ``mutating`` / ``global`` (aliases canonicalized first) is
    # rejected with -32601 BEFORE any registry lookup, signature binding or
    # tool invocation. Being present in MCP_TOOL_REGISTRY therefore never makes
    # a tool callable on its own.
    #
    # The resolved tenant is intentionally NOT injected into params and NOT
    # passed to the tool: tool signatures stay unchanged.
    params_map = params if isinstance(params, dict) else {}

    # Unimplemented canonical names answer with the honest -32601 envelope.
    # Checked before classification: these names have no callable at all, so
    # they must never require tenant context and never classify.
    if method in UNAVAILABLE_TOOL_NAMES:
        logger.warning("MCP tool not implemented yet: %s", method)
        return JSONRPCErrorResponse(
            jsonrpc="2.0",
            error={
                "code": -32601,
                "message": f"Tool not implemented: {method}",
            },
            id=req_id,
        )

    scope = classify_tool_name(method)
    if scope is None:
        # Fail closed: an unclassified method is not a tool, even if a callable
        # happens to be registered under that name.
        logger.warning("MCP method not found (unclassified): %s", method)
        return JSONRPCErrorResponse(
            jsonrpc="2.0",
            error={
                "code": -32601,
                "message": f"Method not found: {method}",
            },
            id=req_id,
        )

    canonical = canonical_tool_name(method)

    if scope == "mutating":
        # S3: active membership required, role must be exactly admin.
        tenant = await resolve_mcp_tenant_context(user, repo, x_organization_id)
        if not role_allows_mutation(tenant.role_code):
            logger.warning("MCP mutating tool denied by role policy: %s", canonical)
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=(
                    f"MCP tool requires '{MUTATION_ROLE}' "
                    f"organization role: {canonical}"
                ),
            )
    elif scope == "tenant":
        # S2: active membership required AND the addressed resource must be
        # owned by that organization. Absent and foreign resources answer
        # identically (-32004) so cross-tenant existence never leaks.
        tenant = await resolve_mcp_tenant_context(user, repo, x_organization_id)
        if canonical == "knowledge_revision":
            owned = await policy.revision_owned_by(
                tenant, str(params_map.get("revision_id", ""))
            )
        else:
            owned = await policy.deal_owned_by(
                tenant, str(params_map.get("deal_id", ""))
            )
        if not owned:
            logger.warning("MCP resource ownership denied: %s", canonical)
            return JSONRPCErrorResponse(
                jsonrpc="2.0",
                error={
                    "code": RESOURCE_NOT_FOUND_CODE,
                    "message": "Resource not found",
                },
                id=req_id,
            )
    elif x_organization_id is not None and str(x_organization_id).strip() != "":
        # Global read with an explicit tenant header: validate the header
        # against the caller's memberships, but the tool stays org-independent.
        await resolve_mcp_tenant_context(user, repo, x_organization_id)

    # Check if tool is registered (registry is callable-only).
    if method not in MCP_TOOL_REGISTRY:
        if method in MCP_TOOL_CATALOG:
            # Catalog name whose implementation did not register (e.g. the
            # bridge import failed): report honestly, not as "Method not found".
            logger.warning("MCP tool not implemented yet: %s", method)
            return JSONRPCErrorResponse(
                jsonrpc="2.0",
                error={
                    "code": -32601,
                    "message": f"Tool not implemented: {method}",
                },
                id=req_id,
            )

        logger.warning("MCP method not found: %s", method)
        return JSONRPCErrorResponse(
            jsonrpc="2.0",
            error={
                "code": -32601,
                "message": f"Method not found: {method}",
            },
            id=req_id,
        )

    tool_func = MCP_TOOL_REGISTRY[method]

    # Defensive: the registry is callable-only, but never dispatch a non-callable.
    if not callable(tool_func):
        logger.warning("MCP registry entry not callable: %s", method)
        return JSONRPCErrorResponse(
            jsonrpc="2.0",
            error={
                "code": -32601,
                "message": f"Tool not implemented: {method}",
            },
            id=req_id,
        )

    # SEC-01D: validate params against the callable signature BEFORE dispatch
    # and answer malformed calls with JSON-RPC -32602 instead of leaking the
    # TypeError text through -32603. Error text names the method only: no
    # parameter values and no expected-types dump. Signatures that cannot be
    # introspected (builtins/C callables) skip validation, so tool contracts
    # are never changed by this check.
    try:
        signature = inspect.signature(tool_func)
    except (TypeError, ValueError):
        signature = None
    if signature is not None:
        try:
            signature.bind(**(params or {}))
        except TypeError:
            logger.warning("MCP invalid params: method=%s", method)
            return JSONRPCErrorResponse(
                jsonrpc="2.0",
                error={
                    "code": -32602,
                    "message": f"Invalid params for {method}",
                },
                id=req_id,
            )

    # Call the tool (sync and async implementations both supported)
    try:
        result = tool_func(**params)
        if inspect.isawaitable(result):
            result = await result
        
        logger.info(
            "MCP tool executed: method=%s result_type=%s",
            method,
            type(result).__name__,
        )
        
        return JSONRPCResponse(
            jsonrpc="2.0",
            result=result,
            id=req_id,
        )
        
    except Exception as e:
        # SEC-01D: log the failure class only. str(e), tracebacks (exc_info)
        # and params may carry sensitive values and must never reach logs or
        # the JSON-RPC envelope.
        logger.error(
            "MCP tool execution error: method=%s error_type=%s",
            method,
            type(e).__name__,
        )
        
        return JSONRPCErrorResponse(
            jsonrpc="2.0",
            error={
                "code": -32603,
                "message": "Internal error",
            },
            id=req_id,
        )


@router.get("/tools/list")
async def list_mcp_tools(
    user: MCPUser = Depends(get_current_mcp_user_or_403),
) -> Dict[str, Any]:
    """
    List all catalog MCP tools with an honest ``implemented`` flag.

    ``implemented`` is True only when a callable is actually registered for the
    name; unimplemented canonical Phase 7 names are listed but never advertised
    as callable.
    """
    tools = []
    implemented_count = 0
    for name in MCP_TOOL_CATALOG:
        implemented = callable(MCP_TOOL_REGISTRY.get(name))
        if implemented:
            implemented_count += 1
        tools.append(
            {
                "name": name,
                "description": f"MCP tool: {name}",
                "category": "MCP",
                "implemented": implemented,
            }
        )

    total = len(tools)
    return {
        "tools": tools,
        "total": total,
        "implemented": implemented_count,
        "unavailable": total - implemented_count,
    }


@router.get("/health")
async def mcp_health_check(
    user: MCPUser = Depends(get_current_mcp_user_or_403),
) -> Dict[str, Any]:
    """
    MCP endpoint health check.
    """
    return {
        "status": "healthy",
        "mcp_tools_count": len(MCP_TOOL_REGISTRY),
        "authenticated_user": user.user_id,
    }


# ── Initialize Tool Functions (to be populated from MCP server) ───────────────

def register_mcp_tool(name: str, func: callable) -> None:
    """
    Register an MCP tool function.

    Called by the MCP bridge (``mcp_tools_bridge``) to populate the callable
    registry. Only catalog names (or names already present via direct
    registration) are accepted; everything else is a loud no-op.
    """
    if name in MCP_TOOL_CATALOG or name in MCP_TOOL_REGISTRY:
        MCP_TOOL_REGISTRY[name] = func
        logger.info("MCP tool registered: %s", name)
    else:
        logger.warning("MCP tool name not in registry: %s", name)


def get_mcp_tool(name: str) -> callable | None:
    """
    Get a registered MCP tool function.
    """
    return MCP_TOOL_REGISTRY.get(name)


def get_all_mcp_tools() -> Dict[str, callable]:
    """
    Get all registered MCP tools.
    """
    return MCP_TOOL_REGISTRY.copy()


# ── JSON-RPC Notification Handler (for streaming) ─────────────────────────────

@router.post("/notifications")
async def handle_mcp_notifications(
    request: Request,
    user: MCPUser = Depends(get_current_mcp_user_or_403),
) -> Response:
    """
    MCP notifications endpoint (for Server-Sent Events).
    
    This endpoint supports SSE for real-time notifications from MCP tools.
    """
    async def event_generator():
        # Initial connection message
        yield f"data: {json.dumps({'type': 'connected', 'user': user.user_id})}\n\n"
        
        # TODO: Implement real-time notifications from MCP tools
        # This would require integration with the MCP server's event system
    
    return Response(
        content=event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",  # Disable nginx buffering for SSE
        },
    )
