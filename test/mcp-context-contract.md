# MCP CONTEXT CONTRACT

## Canonical backend
/ home/xiag/real-estate-os/backend/ — all active Python packages (application, compliance)

## Runtime
PYTHONPATH=/home/xiag/real-estate-os/backend — canonical path for all backend imports

## API
https://api.spcnn.ru — production API boundary

## Authentication
reuse existing backend/API authentication — no second JWT scheme, no MCP-specific passwords, no separate user database

## MCP endpoint
/api/v1/mcp/ — MCP JSON-RPC 2.0 transport via streamable-http on port 8000

## MCP transport
streamable-http — MCP over HTTP with JSON-RPC 2.0 messages

## MCP tools
INDEX over existing backend/API — does NOT copy or move business logic, models, or persistence

## Backend service dependencies
realtoros-api.service — systemd-managed uvicorn on port 8090

## Tests
1204 test suite — unit tests pass; e2e limited; infrastructure verified independently

## Known gaps
1. deal_tools / ComplianceService.init() currently requires a session argument
2. fastmcp package availability depends on the execution environment
3. stale root compliance/ directory remains and is NOT part of the active backend

## Last verified
2026-10-06 — BACKEND GO, MCP GO, infrastructure freeze complete