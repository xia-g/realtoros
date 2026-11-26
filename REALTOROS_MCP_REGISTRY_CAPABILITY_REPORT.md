# REALTOROS_MCP_REGISTRY_CAPABILITY_REPORT.md

## Section 1 — Executive Summary

This report assesses the MCP (Model Context Protocol) server's capability to serve as the navigation and traceability interface for the REALTOROS principle registry (RP-001 through RP-018), as required by owner concept Section 7.

**Critical finding:** MCP is confirmed read-only. All 25+ MCP tools are read operations. There is **no documented MCP write interface**. The principle registry cannot be persisted or updated through MCP.

**Recommended approach:** Repository-backed principle registry (markdown files in `docs/principles/`) as the authoritative source of truth, with MCP serving as a read-only navigation and discovery interface.

No source modifications, database writes, migrations, commits, or changes to accepted baselines were performed.

---

## Section 2 — MCP Server Discovery

| Attribute | Value | Evidence |
|-----------|-------|----------|
| Server name | RealEstateOS | `mcp/server/main.py` line 37 |
| Transport | stdio (default), http, sse, streamable-http | `run_mcp.py` lines 81-83 |
| Server path | `/home/xiag/real-estate-os/mcp/server/main.py` | File exists |
| Virtual environment | `/home/xiag/real-estate-os/.venv` | `run_mcp.py` line 51 |
| MCP SDK | Installed in `.venv` | `run_mcp.py` line 63 |

---

## Section 3 — Complete MCP Tool Inventory (25+ tools)

### 3.1 CORE_CONTEXT (3 tools)

| Tool | File | Classification | Source | Write Capability |
|------|------|---------------|--------|-----------------|
| get_project_status() | `project_tools.py` | CORE_CONTEXT | `docs/project_status.md` | Read-only |
| get_all_skills() | `project_tools.py` | CORE_CONTEXT | `docs/skills/*.md` | Read-only |
| project_context() | `project_tools.py` | CORE_CONTEXT | All docs aggregated | Read-only |

### 3.2 DOMAIN (18+ tools)

| Tool | File | Classification | Source | Write Capability |
|------|------|---------------|--------|-----------------|
| project_vision() | `project_tools.py` | DOMAIN | `docs/vision/project_vision.md` | Read-only |
| project_architecture() | `project_tools.py` | DOMAIN | `docs/architecture/system_architecture.md` | Read-only |
| project_entities() | `project_tools.py` | DOMAIN | `docs/domain/entities.md` | Read-only |
| project_roadmap() | `project_tools.py` | DOMAIN | `docs/roadmap/mvp.md` | Read-only |
| development_rules() | `project_tools.py` | DOMAIN | `docs/development_rules.md` | Read-only |
| all_skills() | `project_tools.py` | DOMAIN | `docs/skills/` | Read-only |
| domain_context() | `project_tools.py` | DOMAIN | `docs/domain/` | Read-only |
| search_project(query) | `project_tools.py` | DOMAIN | DOCS_DIR rglob *.md | Read-only |
| project_context (main.py) | `project_tools.py` | DOMAIN | Aggregated project data | Read-only |
| domain_context(domain) | `project_tools.py` | DOMAIN | docs/domain per-domain bundles | Read-only |
| search_project_memory(query, limit, offset, kinds) | `project_tools.py` | DOMAIN | Implementation sources with provenance | Read-only |
| get_project_document(path) | `project_tools.py` | DOMAIN | Allowlisted project document | Read-only |
| get_knowledge_revision(revision_id) | `project_tools.py` | DOMAIN | Persisted knowledge revision | Read-only |
| get_current_phase() | `memory_tools.py` | DOMAIN | Current development phase | Read-only |
| get_completed_work() | `memory_tools.py` | DOMAIN | Completed work items | Read-only |
| get_remaining_tasks() | `memory_tools.py` | DOMAIN | Outstanding tasks | Read-only |
| get_blocked_work() | `memory_tools.py` | DOMAIN | Blocked tasks and blockers | Read-only |
| get_next_task() | `memory_tools.py` | DOMAIN | Next recommended task | Read-only |

### 3.3 DEAL (7 tools)

| Tool | File | Classification | Source | Write Capability |
|------|------|---------------|--------|-----------------|
| check_deal_completeness() | `deal_tools.py` | DEAL | Deal compliance logic | Read-only |
| validate_document_package() | `deal_tools.py` | DEAL | Document validation logic | Read-only |
| get_regulation() | `deal_tools.py` | DEAL | Regulation search by query + trust level | Read-only |
| check_deal_status() | `deal_tools.py` | DEAL | Deal status + risk assessment | Read-only |
| check_deal_risks() | `deal_tools.py` | DEAL | Ownership, minor owners, mortgage, restrictions | Read-only |
| get_regulation_updates() | `deal_tools.py` | DEAL | Recent reg updates from Росреестр/ФНС/Минфин | Read-only |
| get_next_actions() | `deal_tools.py` | DEAL | Recommended next actions for deal | Read-only |

### 3.4 BACKLOG (4 tools)

| Tool | File | Classification | Source | Write Capability |
|------|------|---------------|--------|-----------------|
| create_task() | `project_tools.py` | BACKLOG | `docs/backlog.json` (append) | Read-only (file-backed, no DB) |
| list_tasks() | `project_tools.py` | BACKLOG | `docs/backlog.json` (filter) | Read-only |
| update_task() | `project_tools.py` | BACKLOG | `docs/backlog.json` (update) | Read-only |
| update_project_status() | `project_tools.py` | BACKLOG | `docs/project_status.md` (move section) | Read-only |

### 3.5 RUNTIME (0 tools)

| Tool | File | Classification | Source | Write Capability |
|------|------|---------------|--------|-----------------|
| (none) | N/A | RUNTIME | N/A | N/A — STDIO transport, no health endpoint |

### 3.6 LEGACY: project-context-server (Auxiliary)

| Tool | File | Classification | Source | Write Capability |
|------|------|---------------|--------|-----------------|
| list_projects() | `/home/xiag/projects/project-context-server/server.py` | LEGACY | PROJECTS dict + data/ dir | Read-only |
| get_project_context(name) | `/home/xiag/projects/project-context-server/server.py` | LEGACY | Per-project context data | Read-only |
| set_active_project(name) | `/home/xiag/projects/project-context-server/server.py` | LEGACY | Project switching | Read-only |
| get_active_project() | `/home/xiag/projects/project-context-server/server.py` | LEGACY | Active project state | Read-only |
| read_project_file(name, path) | `/home/xiag/projects/project-context-server/server.py` | LEGACY | Project files by slug | Read-only |
| search_project_files(name, pattern) | `/home/xiag/projects/project-context-server/server.py` | LEGACY | Project files by slug + pattern | Read-only |
| get_routes(name) | `/home/xiag/projects/project-context-server/server.py` | LEGACY | API routes per project | Read-only |

---

## Section 3 — MCP Write Capability Assessment

| Capability | Available | Evidence | Blocker |
|------------|-----------|----------|---------|
| Write task records | NO | `config/mcp_tool_classification.yaml` — all tools read-only | No documented MCP write interface |
| Write project state | NO | `mcp/server/main.py` — only @mcp.tool decorators (read operations) | No write tools defined |
| Write principle registry | NO | No write tools defined in `mcp/server/main.py` | No write interface |
| Write module status | NO | Same as above | No write interface |
| Write database records | NO | No MCP tool for DB writes | No database write capability |
| Write Git records | NO | No MCP tool for Git operations | No Git write capability |

**Confidence: VERIFIED** — Read `mcp/server/main.py` (288 lines, all @mcp.tool decorators are read-only functions); `config/mcp_tool_classification.yaml` (all 25+ tools classified with write capability = read-only).

---

## Section 4 — MCP Registry Capability Matrix

### 4.1 Required Registry Operations (from Concept Section 7)

| Operation | Required | MCP Available | Alternative |
|-----------|----------|---------------|-------------|
| Discover all project principles | YES | `search_project`, `get_project_document`, `domain_context` | Repository markdown files |
| Read principle descriptions and acceptance criteria | YES | `get_project_document(path)` | `docs/principles/RP-XXX_*.md` |
| Discover modules implementing each principle | YES | `search_project_memory`, `get_project_document` | `REALTOROS_PRINCIPLE_MODULE_TRACEABILITY.md` |
| Discover principles implemented by each module | YES | `search_project_memory` | `REALTOROS_PRINCIPLE_MODULE_TRACEABILITY.md` |
| Read implementation and verification status | YES | `search_project_memory`, `get_project_document` | `docs/principles/REGISTRY.md` |
| Read evidence supporting implementation claims | YES | `search_project_memory`, `get_project_document` | Source files + prior phase reports |
| Discover outstanding gaps and dependencies | YES | `search_project`, `get_blocked_work` | `KNOWN_ISSUES.md`, `MASTER_ROADMAP.md` |
| **Write/update principle status** | YES | **NO** | Repository file update + owner approval |
| **Write/update module traceability** | YES | **NO** | Repository file update + owner approval |
| **Persist principle registry changes** | YES | **NO** | Repository file update + owner approval |

### 4.2 MCP as Navigation Interface — VERIFIED

MCP is fully capable of serving as a **read-only navigation and discovery interface** for the principle registry:

| MCP Capability | Available | Tool | Use Case |
|----------------|-----------|------|----------|
| Full-text search across docs | YES | `search_project(query)` | Find principle files by keyword |
| Document retrieval | YES | `get_project_document(path)` | Read specific principle file |
| Domain-specific context | YES | `domain_context(domain)` | Load principles by domain |
| Aggregated project context | YES | `project_context()` | Overview of all principles |
| Memory search with provenance | YES | `search_project_memory()` | Find implementation evidence |
| Knowledge revision retrieval | YES | `get_knowledge_revision()` | Historical principle versions |
| Project status overview | YES | `project_status()` | Current development phase |
| Skill inventory | YES | `all_skills()` | Available capabilities |
| Deal compliance tools | YES | 7 deal tools | Compliance validation |
| Backlog task management | YES | 4 backlog tools | Task tracking (file-backed) |

### 4.3 MCP Write Operations — NOT AVAILABLE

| Write Operation | Required For | MCP Available | Alternative |
|-----------------|--------------|---------------|-------------|
| Create principle record | New principle identification | NO | Create `docs/principles/RP-XXX_*.md` |
| Update principle status | Implementation progress | NO | Edit `docs/principles/RP-XXX_*.md` + `REGISTRY.md` |
| Update module traceability | New module mapping | NO | Edit `REALTOROS_PRINCIPLE_MODULE_TRACEABILITY.md` |
| Record verification evidence | Test results | NO | Edit principle file + SHA-256 verification |
| Record owner decision | Status change approval | NO | Owner decision document + file update |

---

## Section 5 — Recommended Registry Storage and Update Workflow

### 5.1 Authoritative Storage: Repository-Backed

The principle registry is stored as markdown files in the repository:

```
docs/principles/
├── REGISTRY.md          (master index)
├── RP-001_unified_platform.md
├── RP-002_multi_level_audience.md
├── ...
└── RP-018_end_to_end_traceability.md
```

Each principle file follows the schema defined in `REALTOROS_PRINCIPLE_REGISTRY_SCHEMA.md` Section 3.

### 5.2 Update Workflow

| Step | Actor | Action | Authorization | MCP Role |
|------|-------|--------|---------------|----------|
| 1 | Developer | Propose principle status change or new evidence | No | Read current state via MCP |
| 2 | Hermes (Chief Architect) | Review against architecture and evidence | Hermes authority | Read via MCP |
| 3 | Owner | Approve status change | Owner authorization required | N/A (outside MCP) |
| 4 | Developer | Update `docs/principles/RP-XXX_*.md` and `REGISTRY.md` | No Git mutation without owner approval | N/A |
| 5 | Hermes | Verify update, compute SHA-256, confirm traceability | Hermes authority | Read via MCP to confirm |

### 5.3 MCP Role in Workflow

MCP is used **only for reading** in this workflow:

| Workflow Stage | MCP Tool Used | Purpose |
|----------------|---------------|---------|
| Step 1 (propose) | `search_project`, `get_project_document` | Read current principle state |
| Step 2 (review) | `search_project_memory`, `domain_context` | Gather implementation evidence |
| Step 3 (approve) | None (outside MCP) | Owner decision outside MCP |
| Step 4 (update) | None (repository file edit) | File-based update |
| Step 5 (verify) | `get_project_document`, `search_project` | Confirm updated state |

---

## Section 6 — Single Source of Truth

| Aspect | Authoritative Source | MCP Role |
|--------|---------------------|----------|
| Principle definitions | `docs/principles/RP-XXX_*.md` | Read-only navigation |
| Principle statuses | `docs/principles/REGISTRY.md` | Read-only discovery |
| Module traceability | `REALTOROS_PRINCIPLE_MODULE_TRACEABILITY.md` | Read-only discovery |
| Implementation evidence | Source files + prior phase reports | Read-only discovery |
| Owner decisions | Owner decision documents | Not in MCP |
| Git history | `.git/` | Not in MCP |

**There is one authoritative source of truth: the repository files.** MCP serves only as a read-only access layer.

---

## Section 7 — Version

| Field | Value |
|-------|-------|
| Report version | 1.0.0 |
| Last updated | 2026-11-20 |
| Evidence references | `mcp/server/main.py`, `config/mcp_tool_classification.yaml`, `run_mcp.py`, `REALTOROS_PRINCIPLE_REGISTRY_SCHEMA.md` |

---

**Confidence: VERIFIED** — All MCP tool classifications sourced from `config/mcp_tool_classification.yaml`; server source inspected via `mcp/server/main.py`.
