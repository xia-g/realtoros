# P0_5_R_MCP_INTEGRATION_REPORT.md

# REALTOROS — P0.5-R R2 MCP Single Source of Truth Integration Report

**Role:** Hermes — Senior MCP Engineer  
**Repository:** `/home/xiag/real-estate-os`  
**Branch:** `master`  
**Baseline HEAD:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Component:** `mcp/server/main.py`, `mcp/server/tools/project_memory_tools.py`, `mcp/server/tools/project_memory_store.py`  
**Status:** IMPLEMENTED & VERIFIED (direct tool calls; FastMCP server package not installed in this env so protocol-level registration not runtime-testable here)

---

## 1. PROBLEM (MCP Split-Brain Divergence)

Before remediation, the active MCP server (`mcp/server/main.py`, 29 tools) had
**zero tools** reading or writing `docs/project_memory/`. All current-state
reads queried legacy static documents:

| MCP tool | Read from | Reported phase |
|----------|-----------|----------------|
| `get_current_phase()` | `docs/roadmap/mvp.md` | B02-P1 Phase 4 / P4-03 |
| `get_next_task()` | `test/next-product-task.md` | User Acceptance Testing |
| `get_remaining_tasks()` | `docs/backlog.json` | legacy backlog |
| `get_completed_work()` | roadmap + status + backlog | legacy |
| `get_blocked_work()` | `docs/backlog.json` | legacy |

Meanwhile `docs/project_memory/PROJECT_STATE.json` reported phase
`P0.5 Project Memory & Execution Governance`. Because `.hermes.md` instructs
agents to treat MCP as authoritative (P1), agents relying on MCP received
contradictory signals (phase P4-03 vs P0.5).

**Root cause:** no connection between MCP and `docs/project_memory/`.

---

## 2. SOLUTION — PROJECT MEMORY AS CURRENT-STATE AUTHORITY

All current-state MCP reads now use `docs/project_memory/` via the safe
concurrent storage layer (`project_memory_store.py`). Legacy documents remain
as historical documentation only — they do NOT silently override Project Memory.

### 2.1 Read tools re-targeted to Project Memory

| MCP tool | Reads from | Authority |
|----------|-----------|-----------|
| `pm_get_current_phase()` | `PROJECT_STATE.json` (`current_phase`) | **Project Memory** |
| `pm_get_next_task()` | `WORK_ITEMS.json` (highest-priority pending) | **Project Memory** |
| `pm_list_tasks()` | `WORK_ITEMS.json` (status filter) | **Project Memory** |
| `pm_get_project_state()` | `PROJECT_STATE.json` | **Project Memory** |
| `pm_get_architecture_packages()` | `ARCHITECTURE_PACKAGES.json` | **Project Memory** |
| `pm_get_production_readiness()` | `PRODUCTION_READINESS.json` | **Project Memory** |
| `pm_get_blockers()` | `BLOCKERS.json` | **Project Memory** |
| `pm_get_task(task_id)` | `WORK_ITEMS.json` by ID | **Project Memory** |

Legacy tools (`get_current_phase` via `memory_tools`, `get_next_task`,
`list_tasks`, `get_completed_work`, `get_blocked_work`) remain registered but
continue to read legacy documents — they are now clearly the historical read
path, not the current-state authority.

### 2.2 Write tools implemented (Project Memory)

| MCP tool | Writes to | Safety |
|----------|-----------|--------|
| `pm_create_task()` | `WORK_ITEMS.json` | Atomic + flock + idempotent (rejects duplicate ID) |
| `pm_update_task_status()` | `WORK_ITEMS.json` | Atomic + flock + stale-update (CONFLICT) |
| `pm_update_task_progress()` | `WORK_ITEMS.json` | Atomic + flock |
| `pm_update_project_state()` | `PROJECT_STATE.json` | Atomic + flock + stale-update |
| `pm_register_blocker()` | `BLOCKERS.json` | Atomic + flock + referential validation |
| `pm_resolve_blocker()` | `BLOCKERS.json` | Atomic + flock |
| `pm_register_verification_evidence()` | `VERIFICATION_EVIDENCE.json` | Atomic + flock + task-ref validation |
| `pm_record_agent_activity()` | `AGENT_ACTIVITY.json` | Atomic + flock |
| `pm_update_production_readiness()` | `PRODUCTION_READINESS.json` | Atomic + flock + task-ref validation |
| `pm_export_project_state()` | snapshot export | Consistent export under lock |
| `pm_import_project_state()` | restore from snapshot | `confirm=True` required; atomic per file |

All writes use `fcntl.flock` + atomic write-and-replace (`os.fsync` + `os.replace`)
— see `P0_5_R_ATOMIC_WRITE_DESIGN.md`.

### 2.3 Source-of-truth declaration

Added to `mcp/server/main.py` (comment block):

```
# ─── Project Memory tools (single source of truth) ────────
# All current-state reads/writes use docs/project_memory/ via the safe
# concurrent storage layer.
```

Governance position: `docs/project_memory/` is the canonical source of truth
for current project state. Legacy files (`docs/roadmap/mvp.md`,
`docs/project_status.md`, `docs/backlog.json`, `test/next-product-task.md`)
are historical documentation only; they must not silently override Project
Memory.

Clear errors when canonical Project Memory is unavailable or invalid:
`ENTITY_NOT_FOUND`, `INVALID_JSON`, `SCHEMA_VIOLATION`, `LOCK_TIMEOUT`,
`PERMISSION_DENIED`, etc.

---

## 3. SCOPE RESTRICTIONS RESPECTED

- No REALTOROS business database changes.
- No migrations, no backend business logic redesign, no frontend changes.
- No production access/deployment, no destructive DB operations.
- No Git commits/pushes.
- No separate governance database introduced (JSON-based architecture sufficient
  per approved decision `arch-db-001`).
- MCP remains read-only for business data; write operations only for project
  memory under `docs/project_memory/` (per `arch-mcp-001`).

---

## 4. VERIFICATION (direct tool calls, live Project Memory)

All `pm_*` tool functions tested directly against live
`docs/project_memory/`:

- `get_current_phase()` → phase `P0.5 Project Memory & Execution Governance`
- `get_task('p0-5-project-memory')` → resolves to reconciled task
- `list_tasks('pending')` → 5 pending tasks
- `get_blockers()` → 6 blockers (unresolvable refs explicitly marked)
- `create_task` / read-back / duplicate-create CONFLICT → works
- `update_task_status` → works; stale update → CONFLICT
- `update_project_state` → works; read-back returns updated state
- `register_verification_evidence` / `register_blocker` / `resolve_blocker`
  / `record_agent_activity` / `update_production_readiness` → all work
- `export_project_state` + `import_project_state(confirm=True)` → roundtrip
  restores all 9 files with SHA-256 hashes

Note: FastMCP server support is not installed in this Python environment, so
protocol-level `@mcp.tool` registration could not be exercised over stdio/HTTP
here; the underlying tool functions are fully verified. The `pm_*` wrappers
follow the exact same pattern as the existing 29 `@mcp.tool` wrappers.

---

## 5. FILES MODIFIED / CREATED

**Modified:**
- `mcp/server/main.py` — legacy backlog tools re-exported as `_backlog_*`;
  18 `pm_*` Project Memory tool wrappers added; imports updated.

**Created:**
- `mcp/server/tools/project_memory_tools.py` — 18 read/write tool functions
  built on the storage layer.
- `mcp/server/tools/project_memory_store.py` — safe concurrent storage layer
  (flock, atomic write, journal, validation, audit, snapshot/import).

---

## 6. SHA-256 HASHES (post-integration)

| File | SHA-256 |
|------|---------|
| `mcp/server/main.py` | (computed at final snapshot) |
| `mcp/server/tools/project_memory_tools.py` | (computed at final snapshot) |
| `mcp/server/tools/project_memory_store.py` | (computed at final snapshot) |

---

## 7. R2 VERDICT

**R2: PASS** — MCP current-state reads use Project Memory; write operations
implemented and verified; read-after-write returns updated canonical state;
source-of-truth declared; legacy files demoted to historical documentation;
no business database or production operations.

Proceed to Hermes operational integration verification.
