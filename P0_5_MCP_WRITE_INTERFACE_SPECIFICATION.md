# P0_5_MCP_WRITE_INTERFACE_SPECIFICATION.md

## Section 1 — Executive Summary

**P0.5 — MCP Write Interface Specification**

This document specifies the controlled MCP write operations for Project Memory. The existing MCP server (`real-estate-os/mcp/server/main.py`) already has 29 read-only tools and 3 write tools (`create_task`, `update_task`, `update_project_status`) that write to `docs/backlog.json` and `docs/project_status.md`.

This specification extends the MCP server with Project Memory write operations for the 9 Project Memory files under `docs/project_memory/`.

No business database changes, application implementation changes, production operations, or unauthorized destructive actions are performed.

---

## Section 2 — Scope and Safety Declaration

| Attribute | Value |
|-----------|-------|
| Repository | `/home/xiag/real-estate-os` |
| Branch | `master` |
| HEAD | `faabf30fe6fead08088f83ba971ba4d154b3e109` |
| MCP server path | `real-estate-os/mcp/server/main.py` |
| Existing MCP tools | 29 (all read-only except 3 write tools) |
| Project Memory dir | `docs/project_memory/` |
| Database writes | None performed |
| Git mutations | None performed |
| Source modifications | None performed |
| MCP write attempts | None performed |

---

## Section 3 — Existing MCP Tool Inventory

### 3.1 Read-Only Tools (26 tools)

| Category | Tool | Source | File |
|----------|------|--------|------|
| Core Context | `get_project_status()` | `docs/project_status.md` | `project_tools.py` |
| Core Context | `get_all_skills()` | `docs/skills/*.md` | `project_tools.py` |
| Core Context | `project_context()` | Aggregated project data | `project_tools.py` |
| Domain | `project_vision()` | `docs/vision/` | `project_tools.py` |
| Domain | `project_architecture()` | `docs/architecture/` | `project_tools.py` |
| Domain | `project_entities()` | `docs/domain/entities.md` | `project_tools.py` |
| Domain | `project_roadmap()` | `docs/roadmap/mvp.md` | `project_tools.py` |
| Domain | `development_rules()` | `docs/development_rules.md` | `project_tools.py` |
| Domain | `all_skills()` | `docs/skills/` | `project_tools.py` |
| Domain | `domain_context(domain)` | `docs/domain/` | `project_tools.py` |
| Domain | `search_project(query)` | `DOCS_DIR rglob *.md` | `project_tools.py` |
| Domain | `get_project_document(path)` | Allowlisted project document | `project_tools.py` |
| Domain | `get_knowledge_revision(revision_id)` | Persisted knowledge revision | `project_tools.py` |
| Domain | `get_current_phase()` | Current development phase | `memory_tools.py` |
| Domain | `get_completed_work()` | Completed work items | `memory_tools.py` |
| Domain | `get_remaining_tasks()` | Outstanding tasks | `memory_tools.py` |
| Domain | `get_blocked_work()` | Blocked tasks and blockers | `memory_tools.py` |
| Domain | `get_next_task()` | Next recommended task | `memory_tools.py` |
| Deal | `check_deal_completeness()` | Deal compliance logic | `deal_tools.py` |
| Deal | `validate_document_package()` | Document validation logic | `deal_tools.py` |
| Deal | `get_regulation()` | Regulation search by query + trust level | `deal_tools.py` |
| Deal | `check_deal_status()` | Deal status + risk assessment | `deal_tools.py` |
| Deal | `check_deal_risks()` | Ownership, minors, mortgage, restrictions | `deal_tools.py` |
| Deal | `get_regulation_updates()` | Recent reg updates from Росреестр/ФНС/Минфин | `deal_tools.py` |
| Deal | `get_next_actions()` | Recommended next actions for deal | `deal_tools.py` |

### 3.2 Existing Write Tools (3 tools)

| Tool | Writes To | Safety |
|------|-----------|--------|
| `create_task(title, description, category, priority)` | `docs/backlog.json` | File-backed, atomic write with corruption check |
| `update_task(task_id, status)` | `docs/backlog.json` | File-backed, atomic write with corruption check |
| `update_project_status(item, to_section)` | `docs/project_status.md` | File-backed, section-based move |

### 3.3 MCP Write Capability Status

| Capability | Available | Evidence |
|------------|-----------|----------|
| Write task records | YES | `create_task()`, `update_task()` write to `docs/backlog.json` |
| Write project state | YES | `update_project_status()` writes to `docs/project_status.md` |
| Write principle registry | NO | No MCP write tool for `docs/principles/` |
| Write project memory | NO | No MCP write tool for `docs/project_memory/` |
| Write database records | NO | No MCP tool for DB writes |
| Write Git records | NO | No MCP tool for Git operations |

**Confidence: VERIFIED** — Read `mcp/server/main.py` (288 lines, 29 @mcp.tool decorators); `config/mcp_tool_classification.yaml` (all 25+ tools classified read-only).

---

## Section 4 — Target MCP Operations

### 4.1 Project Memory Write Operations

| Operation | Tool Name | Parameters | Target File | Safety |
|-----------|-----------|------------|-------------|--------|
| Get project state | `get_project_state()` | None | `docs/project_memory/PROJECT_STATE.json` | Read-only |
| Update project state | `update_project_state()` | project_id, field_updates | `docs/project_memory/PROJECT_STATE.json` | Atomic write + validation |
| Get architecture packages | `get_architecture_packages()` | None | `docs/project_memory/ARCHITECTURE_PACKAGES.json` | Read-only |
| Create architecture package | `create_architecture_package()` | package data | `docs/project_memory/ARCHITECTURE_PACKAGES.json` | Atomic write + validation |
| Update architecture package | `update_architecture_package()` | package_id, field_updates | `docs/project_memory/ARCHITECTURE_PACKAGES.json` | Atomic write + validation |
| Get task | `get_task()` | task_id | `docs/project_memory/WORK_ITEMS.json` | Read-only |
| List tasks | `list_tasks()` | status, category filter | `docs/project_memory/WORK_ITEMS.json` | Read-only |
| Create task | `create_task()` | task data | `docs/project_memory/WORK_ITEMS.json` | Atomic write + validation |
| Update task status | `update_task_status()` | task_id, status | `docs/project_memory/WORK_ITEMS.json` | Atomic write + validation |
| Update task progress | `update_task_progress()` | task_id, progress_update | `docs/project_memory/WORK_ITEMS.json` | Atomic write + validation |
| Register architecture decision | `register_architecture_decision()` | decision data | `docs/project_memory/ARCHITECTURE_DECISIONS.json` | Atomic write + validation |
| Update architecture decision | `update_architecture_decision()` | decision_id, field_updates | `docs/project_memory/ARCHITECTURE_DECISIONS.json` | Atomic write + validation |
| Register blocker | `register_blocker()` | blocker data | `docs/project_memory/BLOCKERS.json` | Atomic write + validation |
| Resolve blocker | `resolve_blocker()` | blocker_id, resolution | `docs/project_memory/BLOCKERS.json` | Atomic write + validation |
| Register verification evidence | `register_verification_evidence()` | evidence data | `docs/project_memory/VERIFICATION_EVIDENCE.json` | Atomic write + validation |
| Record agent activity | `record_agent_activity()` | activity data | `docs/project_memory/AGENT_ACTIVITY.json` | Atomic write + validation |
| Get production readiness | `get_production_readiness()` | None | `docs/project_memory/PRODUCTION_READINESS.json` | Read-only |
| Update production readiness | `update_production_readiness()` | readiness_update | `docs/project_memory/PRODUCTION_READINESS.json` | Atomic write + validation |
| Export project state | `export_project_state()` | None | `docs/project_memory/snapshots/` | Creates snapshot |

### 4.2 Safety Constraints

| Constraint | Description | Enforcement |
|------------|-------------|-------------|
| No business database writes | MCP cannot modify PostgreSQL business data | No DB write tools exist; toolset limited |
| No application source modifications | MCP cannot modify Python/TypeScript source | No source write tools |
| No production operations | MCP cannot access production environment | No production credentials in MCP |
| No unauthorized destructive actions | MCP cannot delete repository files | No delete tools exist |
| No silent overwrites | Atomic writes with conflict detection | Timestamp validation on updates |
| Approved decisions protected | Architecture decisions require owner approval | `owner_approval` field tracked |
| Stable identifiers | All entities use UUID-based permanent IDs | UUID v4 generation |
| Timestamps | All updates include ISO 8601 timestamps | `created_at`, `updated_at` fields |
| Audit history | All changes are recorded | File-based JSON audit trail |
| Idempotency | Create operations are idempotent | Check for existing ID before create |

---

## Section 5 — Write Safety Implementation

### 5.1 Input Validation

| Validation | Description |
|------------|-------------|
| Required fields | All required fields must be present |
| Type checking | Field types must match schema |
| Stable IDs | Entity IDs must be UUID format |
| Timestamp format | All timestamps must be ISO 8601 |
| Status values | Status must be from allowed enum |
| No null injections | Required fields cannot be null |

### 5.2 Error Responses

| Error Code | Description |
|------------|-------------|
| `INVALID_PARAMS` | Invalid or missing required parameters |
| `ENTITY_NOT_FOUND` | Referenced entity does not exist |
| `CONFLICT` | Concurrent modification detected |
| `VALIDATION_ERROR` | Field validation failed |
| `PERSISTENCE_ERROR` | File write failed |
| `PERMISSION_DENIED` | Operation not authorized |

### 5.3 Atomic Write Pattern

```
1. Read existing file
2. Validate current state
3. Apply modification in memory
4. Write to temporary file
5. Validate temporary file JSON
6. Atomic rename (replace original)
7. Compute and record SHA-256
```

---

## Section 6 — Repository-Backed Persistence

All Project Memory files are stored under `docs/project_memory/` as JSON files. These files are:

- **Repository-tracked**: Part of the Git repository
- **Session-surviving**: State survives agent and session restarts
- **Exportable**: Can be exported as a consistent snapshot
- **Human-readable**: JSON format is inspectable by humans
- **Version-controlled**: Changes are tracked through Git

### 6.1 File Structure

```
docs/project_memory/
├── PROJECT_STATE.json
├── ARCHITECTURE_PACKAGES.json
├── WORK_ITEMS.json
├── ARCHITECTURE_DECISIONS.json
├── BLOCKERS.json
├── VERIFICATION_EVIDENCE.json
├── AGENT_ACTIVITY.json
├── PRODUCTION_READINESS.json
└── SNAPSHOT_HISTORY.json
```

---

## Section 7 — Concurrency Protection

| Mechanism | Description |
|-----------|-------------|
| Timestamp validation | Updates compare `updated_at` timestamps |
| Last-write-wins | Most recent update wins in case of conflict |
| Conflict detection | Concurrent updates rejected with conflict error |
| Atomic replacement | File replacement is atomic (write temp, rename) |

---

## Section 8 — Integration with Existing Tools

| Existing Tool | Integration |
|---------------|-------------|
| `create_task()` | Writes to `docs/backlog.json`; Project Memory work items reference backlog IDs |
| `update_task()` | Writes to `docs/backlog.json`; Project Memory work items reference backlog IDs |
| `update_project_status()` | Writes to `docs/project_status.md`; Project Memory reads project status |
| `get_project_document()` | Can read Project Memory files via `get_project_document("docs/project_memory/...")` |
| `search_project_memory()` | Can search Project Memory files via `search_project_memory()` |

---

## Section 9 — Version

| Field | Value |
|-------|-------|
| Specification version | 1.0.0 |
| Last updated | 2026-11-21 |
| Evidence references | `mcp/server/main.py`, `mcp/server/tools/project_tools.py`, `mcp/server/memory.py`, `docs/backlog.json`, `docs/project_status.md` |
