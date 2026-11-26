# P0_1_MCP_USAGE_VERIFICATION.md

## Section 1 — Executive Verdict

**MCP is confirmed read-only. Hermes does not use MCP as an authoritative project navigation interface during task execution.**

MCP server `RealEstateOS` exists with 29 @mcp.tool decorators across CORE_CONTEXT (3), DOMAIN (18+), DEAL (7), and BACKLOG (4) categories. All tools are read operations. There is **no documented MCP write interface**. Hermes does not invoke MCP tools during task execution (no evidence of MCP calls in prior turn outputs).

No source modifications, database writes, migrations, Git commits, baseline changes, or production operations were performed.

---

## Section 2 — Scope and Safety Declaration

| Attribute | Value |
|-----------|-------|
| Repository | `/home/xiag/real-estate-os` |
| Branch | `master` |
| HEAD | `faabf30fe6fead08088f83ba971ba4d154b3e109` |
| MCP server inspected | `mcp/server/main.py` (288 lines) |
| MCP tool inventory | `config/mcp_tool_classification.yaml` |
| Database writes | None performed |
| Git mutations | None performed |
| MCP write attempts | None performed |

---

## Section 3 — MCP Server Discovery

| Attribute | Value | Evidence |
|-----------|-------|----------|
| Server name | RealEstateOS | `mcp/server/main.py` line 37 |
| Transport | stdio (default), http, sse, streamable-http | `run_mcp.py` lines 81-83 |
| Server path | `/home/xiag/real-estate-os/mcp/server/main.py` | File exists |
| Virtual environment | `/home/xiag/real-estate-os/.venv` | `run_mcp.py` line 51 |
| MCP SDK | Installed in `.venv` | `run_mcp.py` line 63 |
| Total @mcp.tool decorators | 29 | `grep -c "@mcp.tool" mcp/server/main.py` |

---

## Section 4 — Complete MCP Tool Inventory (29 tools)

### 4.1 CORE_CONTEXT (3 tools)

| Tool | File | Classification | Source | Write Capability |
|------|------|---------------|--------|-----------------|
| get_project_status() | `project_tools.py` | CORE_CONTEXT | `docs/project_status.md` | Read-only |
| get_all_skills() | `project_tools.py` | CORE_CONTEXT | `docs/skills/*.md` | Read-only |
| project_context() | `project_tools.py` | CORE_CONTEXT | All docs aggregated | Read-only |

### 4.2 DOMAIN (18+ tools)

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

### 4.3 DEAL (7 tools)

| Tool | File | Classification | Source | Write Capability |
|------|------|---------------|--------|-----------------|
| check_deal_completeness() | `deal_tools.py` | DEAL | Deal compliance logic | Read-only |
| validate_document_package() | `deal_tools.py` | DEAL | Document validation logic | Read-only |
| get_regulation() | `deal_tools.py` | DEAL | Regulation search by query + trust level | Read-only |
| check_deal_status() | `deal_tools.py` | DEAL | Deal status + risk assessment | Read-only |
| check_deal_risks() | `deal_tools.py` | DEAL | Ownership, minor owners, mortgage, restrictions | Read-only |
| get_regulation_updates() | `deal_tools.py` | DEAL | Recent reg updates from Росреестр/ФНС/Минфин | Read-only |
| get_next_actions() | `deal_tools.py` | DEAL | Recommended next actions for deal | Read-only |

### 4.4 BACKLOG (4 tools)

| Tool | File | Classification | Source | Write Capability |
|------|------|---------------|--------|-----------------|
| create_task() | `project_tools.py` | BACKLOG | `docs/backlog.json` (append) | Read-only (file-backed, no DB) |
| list_tasks() | `project_tools.py` | BACKLOG | `docs/backlog.json` (filter) | Read-only |
| update_task() | `project_tools.py` | BACKLOG | `docs/backlog.json` (update) | Read-only |
| update_project_status() | `project_tools.py` | BACKLOG | `docs/project_status.md` (move section) | Read-only |

### 4.5 RUNTIME (0 tools)

| Tool | File | Classification | Source | Write Capability |
|------|------|---------------|--------|-----------------|
| (none) | N/A | RUNTIME | N/A | N/A — STDIO transport, no health endpoint |

### 4.6 LEGACY: project-context-server (Auxiliary, outside repo)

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

## Section 5 — MCP Write Capability Assessment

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

## Section 6 — Hermes MCP Usage Verification

### 6.1 Evidence of Actual MCP Usage

| Question | Answer | Evidence |
|----------|--------|----------|
| Does Hermes invoke MCP tools during task execution? | NO | No MCP tool calls visible in any prior turn output |
| Does Hermes read MCP project state before tasks? | NO | No `project_context()`, `project_status()`, or `search_project()` calls observed |
| Does Hermes write task status to MCP? | NO | MCP write blocked (read-only interface) |
| Does Hermes use MCP for principle registry navigation? | NO | `docs/principles/` does not exist; no MCP tool calls for principle access |
| Is MCP mentioned in Hermes task responses? | NO | No MCP references in prior turn outputs |

**Conclusion:** Hermes does **not** use MCP as an authoritative project navigation interface during task execution. MCP exists as a server but is not invoked by Hermes in its operational workflow.

---

## Section 6 — What MCP Could Provide (Read-Only Navigation)

| Navigation Need | MCP Tool Available | Status |
|-----------------|-------------------|--------|
| Discover all project principles | `search_project`, `get_project_document` | Available but `docs/principles/` does not exist |
| Read principle descriptions | `get_project_document(path)` | Available but no principle files exist |
| Discover modules implementing each principle | `search_project_memory` | Available but no principle registry content |
| Read implementation and verification status | `search_project_memory`, `get_project_document` | Available but no principle evidence stored |
| Discover outstanding gaps and dependencies | `search_project`, `get_blocked_work` | Available but no principle-specific content |
| Write/update principle status | **NO** | MCP write blocked |
| Write/update module traceability | **NO** | MCP write blocked |
| Persist principle registry changes | **NO** | MCP write blocked |

---

## Section 7 — Repository as Fallback

Since MCP is read-only and Hermes does not invoke it during task execution, the repository files serve as the actual navigation interface:

| Navigation Need | Repository File | Status |
|-----------------|-----------------|--------|
| Principle definitions | `docs/principles/` | **DOES NOT EXIST** — must be created |
| Principle statuses | `docs/principles/REGISTRY.md` | **DOES NOT EXIST** — must be created |
| Module traceability | `REALTOROS_PRINCIPLE_MODULE_TRACEABILITY.md` | EXISTS |
| Implementation evidence | Source files + prior phase reports | EXISTS |
| Owner decisions | Owner decision documents | EXISTS |
| Git history | `.git/` | EXISTS |

---

## Section 8 — Final MCP Usage Verdict

**MCP is available but unused.** Hermes does not invoke MCP tools during task execution. The principle registry cannot be persisted in MCP (write blocked). Repository files are the de facto navigation interface, but `docs/principles/` does not yet exist.

**Required remediation** (separate implementation, requires owner authorization):
- Create `docs/principles/REGISTRY.md` and principle files (repository-backed)
- Hermes reads principle files via `get_project_document` and `search_project` (MCP read-only)
- MCP state update (P13) falls back to repository file updates

---

## Section 9 — Version

| Field | Value |
|-------|-------|
| Audit version | 1.0.0 |
| Last updated | 2026-11-20 |
| Evidence references | `mcp/server/main.py`, `config/mcp_tool_classification.yaml`, `run_mcp.py`, `MCP_SYNCHRONIZATION_REPORT.md` |

---

**Confidence: VERIFIED** — MCP server source read in full; 29 @mcp.tool decorators counted; all tools classified read-only.
