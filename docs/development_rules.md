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
- Tool surfaces (Phase 4N, STATIC/TEST VERIFIED): stdio 27 (26 sync + async `knowledge_revision`); HTTP catalog 44 = 35 callable + 9 unavailable; 35 callable names = 27 unique callables + 8 identity aliases.
- HTTP policy: Bearer JWT required on all MCP endpoints; tenant-scoped tools (4 deal tools + `knowledge_revision`) require an active membership and resource ownership; mutating tools (`create_task`, `update_task`, `update_project_status`) require an active membership with org role `admin`.
- Parity: all 27 stdio tool names are exposed over HTTP; memory tools live in `mcp/server/tools/memory_tools.py` (FastMCP-free).
- Live status: Phase 4P (2026-10-19, PID 1890113) — HTTP catalog 44 LIVE VERIFIED (35 implemented + 9 unavailable). Positive ownership, admin mutation, publisher-on and global read without membership remain unverified; stdio inventory is static/test evidence.

## Frontend

- Next.js 15 App Router, TypeScript strict
- Tailwind v4, shadcn/ui patterns
- TanStack Query for server state, Zustand for client state
- All API calls through typed client in `frontend/lib/api-client.ts`
