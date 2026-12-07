"""MCP (Model Context Protocol) Router - JSON-RPC 2.0 implementation.

This router integrates the RealtorOS MCP tools into the main FastAPI backend,
providing access via JSON-RPC 2.0 protocol on /api/v1/mcp endpoint.
All tools are callable via JSON-RPC method calls.
"""

from __future__ import annotations

import inspect
import json
import logging
import threading
import time
import uuid
from typing import Any, Dict
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from backend.api.dependencies import (
    assert_tenant_usable,
    get_membership_repository,
    get_session,
    resolve_mcp_tenant_context,
)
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


# ── MCP Streamable HTTP: protocol/session helpers ───────────────────────────

SUPPORTED_PROTOCOL_VERSIONS: tuple[str, ...] = (
    "2025-06-18",
    "2025-03-26",
    "2024-11-05",
)
LATEST_PROTOCOL_VERSION = SUPPORTED_PROTOCOL_VERSIONS[0]
SERVER_INFO = {"name": "realtoros-mcp", "version": "1.0.0"}
SESSION_HEADER = "Mcp-Session-Id"
_SESSION_TTL_SECONDS = 3600
_SESSIONS: dict[str, dict[str, Any]] = {}
_SESSION_LOCK = threading.Lock()


def _prune_sessions(now: float) -> None:
    for sid in [s for s, v in _SESSIONS.items() if now - v["created"] > _SESSION_TTL_SECONDS]:
        _SESSIONS.pop(sid, None)


def _create_session(user: MCPUser) -> str:
    sid = uuid.uuid4().hex
    with _SESSION_LOCK:
        _prune_sessions(time.time())
        _SESSIONS[sid] = {
            "user_id": user.user_id,
            "profile": user.profile,
            "created": time.time(),
        }
    return sid


def _session_profile(session_id: str | None, user: MCPUser) -> tuple[str, str | None]:
    """Resolve profile from a session; no session falls back to token profile."""
    if not session_id:
        return user.profile, None
    with _SESSION_LOCK:
        _prune_sessions(time.time())
        session = _SESSIONS.get(session_id)
    if session is None:
        return "", "unknown session"
    if session["user_id"] != user.user_id:
        return "", "session user mismatch"
    return session["profile"], None


def _json_type(annotation: Any) -> str | None:
    if annotation in (str, "str"):
        return "string"
    if annotation in (int, "int"):
        return "integer"
    if annotation in (float, "number"):
        return "number"
    if annotation in (bool, "bool"):
        return "boolean"
    if annotation in (dict, "dict", Dict, "Dict"):
        return "object"
    if annotation in (list, "list"):
        return "array"
    return None


def _input_schema(func: Any) -> dict[str, Any]:
    """Derive a JSON Schema inputSchema from the callable signature."""
    try:
        signature = inspect.signature(func)
    except (TypeError, ValueError):
        return {"type": "object", "properties": {}}
    properties: dict[str, Any] = {}
    required: list[str] = []
    for name, param in signature.parameters.items():
        if name in {"self", "cls"} or param.kind in (
            inspect.Parameter.VAR_POSITIONAL,
            inspect.Parameter.VAR_KEYWORD,
        ):
            continue
        prop: dict[str, Any] = {}
        json_type = _json_type(param.annotation)
        if json_type:
            prop["type"] = json_type
        if param.default is inspect.Parameter.empty:
            required.append(name)
        elif isinstance(param.default, (str, int, float, bool)) or param.default is None:
            prop["default"] = param.default
        properties[name] = prop
    schema: dict[str, Any] = {"type": "object", "properties": properties}
    if required:
        schema["required"] = required
    return schema


def _tool_descriptor(name: str, func: Any) -> dict[str, Any]:
    doc = inspect.getdoc(func) or f"MCP tool: {name}"
    return {
        "name": name,
        "description": doc.splitlines()[0],
        "inputSchema": _input_schema(func),
    }


def _available_tool_names(profile: str) -> list[str]:
    names = [
        name
        for name in MCP_TOOL_CATALOG
        if callable(MCP_TOOL_REGISTRY.get(name))
        and not (profile == "read-only" and canonical_tool_name(name) in MUTATING_TOOLS)
    ]
    return names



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
    # Project tools (20)
    "project_vision",
    "project_architecture",
    "project_entities",
    "project_roadmap",
    "get_development_rules",
    "search_project_docs",
    "search_project_memory",
    "get_project_document",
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
    response: Response,
    user: MCPUser = Depends(get_current_mcp_user_or_403),
    repo: OrganizationMembershipRepository = Depends(get_membership_repository),
    policy: MCPPolicy = Depends(get_mcp_policy),
    session: AsyncSession = Depends(get_session),
    x_organization_id: str | None = Header(None, alias="X-Organization-ID"),
    mcp_session_id: str | None = Header(None, alias=SESSION_HEADER),
    mcp_protocol_version: str | None = Header(None, alias="MCP-Protocol-Version"),
) -> Any:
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
    
    # P0-C1: the tenant must still be ACTIVE. Checked on every MCP request,
    # not only when a tool happens to resolve a tenant, so a suspended tenant
    # cannot keep using a JWT that was minted while it was active.
    await assert_tenant_usable(session, UUID(user.tenant_id) if user.tenant_id else None)

    # Parse request body
    try:
        body = await request.json()
    except json.JSONDecodeError as e:
        logger.error("Invalid JSON-RPC request: %s", e)
        return JSONRPCResponse(
            jsonrpc="2.0",
            error={"code": -32700, "message": "Parse error"},
            id=None,
        )
    
    # Validate JSON-RPC version
    if body.get("jsonrpc") != "2.0":
        return JSONRPCResponse(
            jsonrpc="2.0",
            error={"code": -32600, "message": "Invalid JSON-RPC version"},
            id=body.get("id"),
        )
    
    # Validate required fields
    if "method" not in body:
        return JSONRPCResponse(
            jsonrpc="2.0",
            error={"code": -32600, "message": "Invalid Request: missing method"},
            id=body.get("id"),
        )
    
    method = body["method"]
    params = body.get("params", {})
    req_id = body.get("id")
    
    logger.info("MCP request: method=%s user=%s req_id=%s", method, user.user_id, req_id)

    params_map = params if isinstance(params, dict) else {}
    profile, session_error = _session_profile(mcp_session_id, user)
    if session_error:
        return JSONResponse(
            status_code=404,
            content={
                "jsonrpc": "2.0",
                "error": {"code": -32001, "message": "Session not found"},
                "id": req_id,
            },
        )
    if mcp_protocol_version and mcp_protocol_version not in SUPPORTED_PROTOCOL_VERSIONS:
        return JSONResponse(
            status_code=400,
            content={
                "jsonrpc": "2.0",
                "error": {"code": -32600, "message": "Unsupported MCP-Protocol-Version"},
                "id": req_id,
            },
        )

    # ── MCP Streamable HTTP lifecycle ─────────────────────────────────────
    if method == "initialize":
        requested = params_map.get("protocolVersion")
        version = requested if requested in SUPPORTED_PROTOCOL_VERSIONS else LATEST_PROTOCOL_VERSION
        session_id = _create_session(user)
        response.headers[SESSION_HEADER] = session_id
        return JSONRPCResponse(
            jsonrpc="2.0",
            result={
                "protocolVersion": version,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": SERVER_INFO,
            },
            id=req_id,
        )

    if method.startswith("notifications/"):
        # notifications/initialized, notifications/cancelled: no JSON-RPC reply.
        return Response(status_code=202)

    if method == "tools/list":
        names = _available_tool_names(profile)
        return JSONRPCResponse(
            jsonrpc="2.0",
            result={"tools": [_tool_descriptor(n, MCP_TOOL_REGISTRY[n]) for n in names]},
            id=req_id,
        )

    if method == "tools/call":
        if not isinstance(params, dict) or "name" not in params:
            return JSONRPCResponse(
                jsonrpc="2.0",
                error={"code": -32602, "message": "Invalid params for tools/call"},
                id=req_id,
            )
        name = params.get("name")
        arguments = params.get("arguments", {})
        if not isinstance(name, str) or not name or not isinstance(arguments, dict):
            return JSONRPCResponse(
                jsonrpc="2.0",
                error={"code": -32602, "message": "Invalid params for tools/call"},
                id=req_id,
            )
        if not callable(MCP_TOOL_REGISTRY.get(name)):
            return JSONRPCResponse(
                jsonrpc="2.0",
                error={"code": -32602, "message": f"Unknown tool: {name}"},
                id=req_id,
            )
        kind, payload = await _authorize_and_run(
            name, arguments, user, repo, policy, x_organization_id, profile, session
        )
        if kind == "error":
            return JSONRPCResponse(jsonrpc="2.0", error=payload, id=req_id)
        if kind == "tool_error":
            text = json.dumps(
                {"error": {"code": "TOOL_ERROR", "message": "Tool execution failed"}},
                ensure_ascii=False,
            )
            is_error = True
        else:
            text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False, default=str)
            is_error = _is_error_result(payload)
        return JSONRPCResponse(
            jsonrpc="2.0",
            result={"content": [{"type": "text", "text": text}], "isError": is_error},
            id=req_id,
        )

    # ── Legacy direct tool dispatch (method == tool name) ────────────────
    kind, payload = await _authorize_and_run(
        method, params_map, user, repo, policy, x_organization_id, profile, session
    )
    if kind == "error":
        return JSONRPCResponse(jsonrpc="2.0", error=payload, id=req_id)
    if kind == "tool_error":
        return JSONRPCResponse(
            jsonrpc="2.0",
            error={"code": -32603, "message": "Internal error"},
            id=req_id,
        )
    return JSONRPCResponse(jsonrpc="2.0", result=payload, id=req_id)


async def _authorize_and_run(
    method: str,
    params_map: dict[str, Any],
    user: MCPUser,
    repo: OrganizationMembershipRepository,
    policy: MCPPolicy,
    organization_id: str | None,
    profile: str,
    session: AsyncSession | None = None,
) -> tuple[str, Any]:
    """Authorize and invoke one registered tool (single policy path)."""
    if method in UNAVAILABLE_TOOL_NAMES:
        return "error", {"code": -32601, "message": f"Tool not implemented: {method}"}

    scope = classify_tool_name(method)
    if scope is None:
        return "error", {"code": -32601, "message": f"Method not found: {method}"}
    canonical = canonical_tool_name(method)

    if profile == "read-only" and scope == "mutating":
        return "error", {"code": -32601, "message": f"Tool not available: {method}"}

    if scope == "mutating":
        tenant = await resolve_mcp_tenant_context(user, repo, organization_id, session)
        if not role_allows_mutation(tenant.role_code):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"MCP tool requires '{MUTATION_ROLE}' organization role: {canonical}",
            )
    elif scope == "tenant":
        tenant = await resolve_mcp_tenant_context(user, repo, organization_id, session)
        if canonical == "knowledge_revision":
            owned = await policy.revision_owned_by(tenant, str(params_map.get("revision_id", "")))
        else:
            owned = await policy.deal_owned_by(tenant, str(params_map.get("deal_id", "")))
        if not owned:
            return "error", {"code": RESOURCE_NOT_FOUND_CODE, "message": "Resource not found"}
    elif organization_id is not None and str(organization_id).strip() != "":
        await resolve_mcp_tenant_context(user, repo, organization_id, session)

    if method not in MCP_TOOL_REGISTRY:
        return "error", {
            "code": -32601,
            "message": (
                f"Tool not implemented: {method}"
                if method in MCP_TOOL_CATALOG
                else f"Method not found: {method}"
            ),
        }

    tool_func = MCP_TOOL_REGISTRY[method]
    if not callable(tool_func):
        return "error", {"code": -32601, "message": f"Tool not implemented: {method}"}

    try:
        signature = inspect.signature(tool_func)
    except (TypeError, ValueError):
        signature = None
    if signature is not None:
        try:
            signature.bind(**params_map)
        except TypeError:
            return "error", {"code": -32602, "message": f"Invalid params for {method}"}

    try:
        result = tool_func(**params_map)
        if inspect.isawaitable(result):
            result = await result
        return "result", result
    except Exception as exc:
        logger.error(
            "MCP tool execution error: method=%s error_type=%s",
            method,
            type(exc).__name__,
        )
        return "tool_error", None


def _is_error_result(result: Any) -> bool:
    if isinstance(result, str):
        try:
            result = json.loads(result)
        except (TypeError, ValueError):
            return False
    return isinstance(result, dict) and "error" in result


@router.get("/")
async def mcp_stream_unsupported(
    user: MCPUser = Depends(get_current_mcp_user_or_403),
) -> Response:
    """Streamable HTTP GET (SSE) is not implemented; POST only."""
    return Response(status_code=405, headers={"Allow": "POST, DELETE"})


@router.delete("/")
async def terminate_mcp_session(
    user: MCPUser = Depends(get_current_mcp_user_or_403),
    mcp_session_id: str | None = Header(None, alias=SESSION_HEADER),
) -> Response:
    """Terminate a Streamable HTTP session."""
    if mcp_session_id:
        with _SESSION_LOCK:
            _SESSIONS.pop(mcp_session_id, None)
    return Response(status_code=204)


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
