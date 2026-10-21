# Development Rules

## Architecture

- **AP-1 Zero Hardcode:** All domains via config, never in code
- **AP-2 Domain Registry:** platform_settings table
- **AP-3 Multi-Tenant Ready:** No spcnn.ru binding
- **AP-4 Backend First:** UI uses only public APIs, no direct DB access, no duplicated business logic

## Code Style

- Python 3.13, PEP 8, 4-space indent, type hints on all new functions
- SQLAlchemy 2 ORM with async sessions
- Pydantic v2 for all API schemas
- snake_case for functions/vars, UPPER_SNAKE for config

## git Workflow

- Conventional commits (feat:, fix:, docs:, refactor:, chore:)
- Feature branches → PR → squash merge
- No secrets in commits (use .env)

## MCP Access

- MCP server at `mcp/server/main.py` (FastMCP)
- Documentation in `docs/` — tools read from `docs/vision/`, `docs/architecture/`, `docs/domain/`, `docs/roadmap/`
- Backlog in `docs/backlog.json`
- Status in `docs/project_status.md`
- Tool surfaces (P2 static, 2026-10-20): stdio **29 registrations** (21 non-alias + 8 identity aliases); HTTP registry **37** = 29 stdio names + 8 canonical counterparts; HTTP catalog **46** = 37 + 9 unavailable; `PROJECT_TOOL_NAMES` = 16. **Stdio is the canonical MCP transport**; legacy HTTP `/api/v1/mcp/*` is a compatibility API; standard MCP-over-HTTP (`initialize`, `tools/list`, `tools/call`, `Mcp-Session-Id`; versions 2025-06-18 / 2025-03-26 / 2024-11-05 per `backend/api/routes/mcp.py:74-79`) is implemented in commit `81a5317`.
- HTTP policy: Bearer JWT required on all MCP endpoints; tenant-scoped tools (4 deal tools + `knowledge_revision`) require an active membership and resource ownership; mutating tools (`create_task`, `update_task`, `update_project_status`) require an active membership with org role `admin`.
- Parity: all 29 stdio tool names are exposed by the static HTTP bridge; memory tools live in `mcp/server/tools/memory_tools.py` (FastMCP-free).
- Live status (**HISTORICAL / SUPERSEDED**, P3-A1 2026-10-20, PID 1890113): that process served **44 / 35 implemented / 9 unavailable**, `search_project_memory` and `get_project_document` were absent, and standard `initialize` returned `-32601`. Static registration today: catalog **46** = **37** registry + 9 unavailable, with both memory tools present; standard MCP-over-HTTP implemented in `81a5317`. Runtime after the 2026-10-21 restart was **not re-verified** in this closeout. No production-ready claim.

## Frontend

- Next.js 15 App Router, TypeScript strict
- Tailwind v4, shadcn/ui patterns
- TanStack Query for server state, Zustand for client state
- All API calls through typed client in `frontend/lib/api-client.ts`
