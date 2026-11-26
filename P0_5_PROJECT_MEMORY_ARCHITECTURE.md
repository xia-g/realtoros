# P0_5_PROJECT_MEMORY_ARCHITECTURE.md

## Section 1 — Executive Summary

**P0.5 — Project Memory & Execution Governance Architecture**

This document defines the architecture for a permanent Project Memory & Execution Governance system for REALTOROS. The goal is to ensure that every agent can recover the complete current project state at any moment, regardless of conversation history, context-window limitations, session restarts, or agent changes.

The system uses **repository-backed persistent storage** under `docs/project_memory/` — no new database or external infrastructure is introduced. The existing MCP server (`real-estate-os/mcp/server/`) is extended with controlled write operations for project memory updates.

No business database changes, application implementation changes, production operations, or unauthorized destructive actions are performed.

---

## Section 2 — Scope and Safety Declaration

| Attribute | Value |
|-----------|-------|
| Repository | `/home/xiag/real-estate-os` |
| Branch | `master` |
| HEAD | `faabf30fe6fead08088f83ba971ba4d154b3e109` |
| MCP server | `real-estate-os/mcp/server/main.py` (29 tools) |
| Project Memory dir | `docs/project_memory/` |
| Existing write tools | `create_task`, `update_task`, `update_project_status` (write to `docs/backlog.json`, `docs/project_status.md`) |
| Database writes | None performed |
| Git mutations | None performed |
| Source modifications | None performed |
| MCP write attempts | None performed |

---

## Section 3 — Architecture Overview

### 3.1 Design Principles

| Principle | Description |
|-----------|-------------|
| Repository-backed persistence | All project memory state is stored as JSON/Markdown files under `docs/project_memory/` |
| Session-surviving | State survives agent and session restarts without dependence on conversation history |
| Structured queries | State is queryable through MCP tools |
| Audit trail | All updates are timestamped with stable identifiers |
| Concurrency safety | Atomic file writes with conflict detection |
| Repository export | Project state can be exported as a consistent repository snapshot |
| Separation from business DB | Project memory is completely separate from the REALTOROS business database |
| MCP boundary | MCP remains read-only for business data; write operations only for project memory |

### 3.2 Persistence Architecture

**Option B (Repository-backed structured Project Memory files updated through MCP)** is selected:

| Option | Description | Selected? | Reason |
|--------|-------------|-----------|--------|
| A. MCP-owned persistent storage with repository export | Separate storage managed by MCP | No | Introduces infrastructure not justified by existing setup |
| B. Repository-backed structured Project Memory files updated through MCP | JSON/Markdown files under `docs/project_memory/` | **Yes** | Uses existing file-based persistence, survives restarts, exportable |
| C. Dedicated governance database | New database managed by MCP | No | Unnecessary infrastructure; violates "no new database unless justified" |

### 3.3 Project Memory Directory Structure

```
docs/project_memory/
├── PROJECT_STATE.json          # Current project state snapshot
├── ARCHITECTURE_PACKAGES.json  # Architecture package definitions
├── WORK_ITEMS.json             # Task/Work item definitions
├── ARCHITECTURE_DECISIONS.json # Architecture decision records
├── BLOCKERS.json               # Blocker tracking
├── VERIFICATION_EVIDENCE.json  # Verification evidence records
├── AGENT_ACTIVITY.json         # Agent activity log
├── PRODUCTION_READINESS.json   # Production readiness tracking
└── SNAPSHOT_HISTORY.json       # Repository snapshot export history
```

### 3.4 Existing Infrastructure Integration

| Existing File | Purpose | Integration |
|---------------|---------|-------------|
| `docs/backlog.json` | Task backlog (write via MCP `create_task`, `update_task`) | Project Memory work items reference backlog entries |
| `docs/project_status.md` | Project status (write via MCP `update_project_status`) | Project Memory references project status sections |
| `docs/principles/` | Principle registry (from P0.3) | Project Memory references principle compliance |
| `mcp/server/main.py` | MCP server (29 tools) | Extended with project memory write tools |

---

## Section 4 — Persistence Mechanics

### 4.1 File Format

All Project Memory files use JSON with the following standard envelope:

```json
{
  "schema_version": "1.0.0",
  "last_updated": "2026-11-21T00:00:00Z",
  "updated_by": "hermes",
  "data": { ... }
}
```

### 4.2 Atomic Writes

All file writes follow an atomic pattern:
1. Write to temporary file
2. Validate JSON structure
3. Rename/replace original file atomically
4. Record SHA-256 of resulting file

### 4.3 Concurrency Protection

- Last-write-wins with timestamp comparison
- Read-modify-write cycles include timestamp validation
- Conflicting updates are rejected with a conflict error

### 4.4 Repository Export

Project state can be exported as a snapshot:
- `export_project_state` MCP tool creates a consistent snapshot
- Snapshot includes all Project Memory files + key repository state
- Snapshot stored under `docs/project_memory/snapshots/`

---

## Section 5 — Integration with Existing Systems

| System | Integration Point |
|--------|-------------------|
| `docs/backlog.json` | Project Memory work items reference backlog task IDs |
| `docs/project_status.md` | Project Memory reads/writes project status sections |
| `docs/principles/` | Project Memory validates task compliance against principles |
| MCP server | Extended with project memory write operations |
| `.hermes.md` | Extended with mandatory Project State Recovery |

---

## Section 6 — Version

| Field | Value |
|-------|-------|
| Architecture version | 1.0.0 |
| Last updated | 2026-11-21 |
| Evidence references | `mcp/server/main.py`, `mcp/server/memory.py`, `mcp/server/tools/project_tools.py`, `docs/backlog.json`, `docs/project_status.md` |

---

**Confidence: VERIFIED** — MCP server source read in full; 29 tools counted; existing write tools verified.
