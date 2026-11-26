# P0_5_PROJECT_EXECUTION_LEDGER_SCHEMA.md

## Section 1 — Executive Summary

This document defines the Project Execution Ledger schema for REALTOROS. The ledger provides a structured, queryable record of all project state: tasks, architecture packages, decisions, blockers, verification evidence, agent activity, and production readiness.

All entities are stored as JSON files under `docs/project_memory/` following the standard schema envelope defined in `P0_5_PROJECT_MEMORY_ARCHITECTURE.md`.

---

## Section 2 — Scope and Safety Declaration

| Attribute | Value |
|-----------|-------|
| Repository | `/home/xiag/real-estate-os` |
| Branch | `master` |
| HEAD | `faabf30fe6fead08088f83ba971ba4d154b3e109` |
| Database writes | None performed |
| Git mutations | None performed |
| Source modifications | None performed |
| MCP write attempts | None performed |

---

## Section 3 — Standard Schema Envelope

Every Project Memory JSON file uses this envelope:

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `schema_version` | string | Yes | Schema version (`1.0.0`) |
| `last_updated` | string | Yes | ISO 8601 timestamp of last update |
| `updated_by` | string | Yes | Actor who made the update (`hermes`, `owner`, `system`) |
| `data` | object | Yes | Entity-specific data |

Example:
```json
{
  "schema_version": "1.0.0",
  "last_updated": "2026-11-21T00:00:00Z",
  "updated_by": "hermes",
  "data": { ... }
}
```

---

## Section 4 — Entity Schemas

### 4.1 Project State

| Field | Type | Required | Description | Example |
|-------|------|----------|-------------|---------|
| `project_id` | string | Yes | Permanent project identifier | `realtoros` |
| `project_name` | string | Yes | Human-readable project name | `Real Estate OS` |
| `repository` | string | Yes | Repository path | `/home/xiag/real-estate-os` |
| `branch` | string | Yes | Current Git branch | `master` |
| `current_head` | string | Yes | Git HEAD SHA-1 | `faabf30fe6...` |
| `current_phase` | string | Yes | Current development phase | `P0.5 Project Memory` |
| `overall_status` | string | Yes | Overall project status | `active` |
| `last_updated` | string | Yes | ISO 8601 timestamp | `2026-11-21T00:00:00Z` |
| `current_architecture_baseline` | string | Yes | Architecture baseline reference | `faabf30fe6...` |
| `current_next_action` | string | Yes | Next recommended action | `Review governance gaps` |
| `production_readiness_status` | string | Yes | Production readiness | `not_ready` |
| `principles_registry` | string | Yes | Path to principle registry | `docs/principles/REGISTRY.md` |

### 4.2 Architecture Packages

| Field | Type | Required | Description | Example |
|-------|------|----------|-------------|---------|
| `package_id` | string | Yes | Permanent package ID | `pkg-database-001` |
| `package_name` | string | Yes | Package name | `Database Architecture` |
| `description` | string | Yes | Package description | `PostgreSQL schema design and migration strategy` |
| `status` | string | Yes | Package status | `planned` |
| `dependencies` | string[] | No | Dependent package IDs | `[]` |
| `decisions` | string[] | No | Related decision IDs | `[]` |
| `deliverables` | string[] | No | Expected deliverables | `[]` |
| `acceptance_criteria` | string[] | No | Acceptance criteria | `[]` |
| `verification_evidence` | string[] | No | Evidence references | `[]` |
| `owner_approval_status` | string | Yes | Owner approval status | `pending` |

Status values: `planned`, `in_progress`, `completed`, `blocked`, `deprecated`

### 4.3 Work Items

| Field | Type | Required | Description | Example |
|-------|------|----------|-------------|---------|
| `task_id` | string | Yes | Permanent task ID | `task-001` |
| `title` | string | Yes | Task title | `Implement MCP write interface` |
| `description` | string | Yes | Task description | `Add controlled write operations to MCP server` |
| `phase` | string | Yes | Development phase | `P0.5` |
| `architecture_package` | string | No | Related package ID | `pkg-mcp-001` |
| `status` | string | Yes | Task status | `pending` |
| `priority` | string | Yes | Task priority | `high` |
| `dependencies` | string[] | No | Dependent task IDs | `[]` |
| `assigned_agent` | string | No | Assigned agent | `hermes` |
| `created_at` | string | Yes | ISO 8601 timestamp | `2026-11-21T00:00:00Z` |
| `updated_at` | string | Yes | ISO 8601 timestamp | `2026-11-21T00:00:00Z` |
| `acceptance_criteria` | string[] | No | Acceptance criteria | `[]` |
| `implementation_summary` | string | No | Implementation summary | `` |
| `verification_status` | string | No | Verification status | `not_verified` |
| `evidence_references` | string[] | No | Evidence references | `[]` |
| `modified_files` | string[] | No | Modified file paths | `[]` |
| `unresolved_issues` | string[] | No | Unresolved issues | `[]` |
| `next_action` | string | No | Next recommended action | `` |

Status values: `pending`, `in_progress`, `completed`, `cancelled`, `blocked`

### 4.4 Architecture Decisions

| Field | Type | Required | Description | Example |
|-------|------|----------|-------------|---------|
| `decision_id` | string | Yes | Permanent decision ID | `arch-001` |
| `title` | string | Yes | Decision title | `Repository-backed project memory` |
| `context` | string | Yes | Decision context | `Need persistent project state across sessions` |
| `decision` | string | Yes | The decision | `Use repository-backed JSON files under docs/project_memory/` |
| `rationale` | string | Yes | Decision rationale | `Survives restarts, exportable, no new infrastructure` |
| `alternatives` | string[] | No | Alternative options | `["MCP-owned storage", "Dedicated database"]` |
| `affected_packages` | string[] | No | Affected package IDs | `[]` |
| `status` | string | Yes | Decision status | `proposed` |
| `owner_approval` | string | Yes | Owner approval | `pending` |
| `created_at` | string | Yes | ISO 8601 timestamp | `2026-11-21T00:00:00Z` |
| `supersedes` | string | No | Superseded decision ID | `` |
| `evidence` | string[] | No | Evidence references | `[]` |

Status values: `proposed`, `approved`, `rejected`, `superseded`

### 4.5 Blockers

| Field | Type | Required | Description | Example |
|-------|------|----------|-------------|---------|
| `blocker_id` | string | Yes | Permanent blocker ID | `block-001` |
| `description` | string | Yes | Blocker description | `MCP write access blocked` |
| `severity` | string | Yes | Severity level | `high` |
| `affected_tasks` | string[] | No | Affected task IDs | `[]` |
| `owner` | string | No | Blocker owner | `hermes` |
| `status` | string | Yes | Blocker status | `open` |
| `resolution` | string | No | Resolution description | `` |
| `created_at` | string | Yes | ISO 8601 timestamp | `2026-11-21T00:00:00Z` |
| `updated_at` | string | Yes | ISO 8601 timestamp | `2026-11-21T00:00:00Z` |

Severity values: `low`, `medium`, `high`, `critical`
Status values: `open`, `resolved`, `mitigated`, `closed`

### 4.6 Verification Evidence

| Field | Type | Required | Description | Example |
|-------|------|----------|-------------|---------|
| `evidence_id` | string | Yes | Permanent evidence ID | `ev-001` |
| `task_id` | string | Yes | Related task ID | `task-001` |
| `evidence_type` | string | Yes | Type of evidence | `test_result` |
| `description` | string | Yes | Evidence description | `10/10 idempotency tests passed` |
| `source_path_or_reference` | string | Yes | Source file path | `P4-05.2B-R4_FINAL_IDEMPOTENCY_REPORT.md` |
| `sha256_if_available` | string | No | SHA-256 hash | `a630fa33...` |
| `verification_date` | string | Yes | ISO 8601 timestamp | `2026-11-21T00:00:00Z` |
| `verification_result` | string | Yes | Verification result | `passed` |
| `verified_by` | string | Yes | Verified by actor | `hermes` |

### 4.7 Agent Activity

| Field | Type | Required | Description | Example |
|-------|------|----------|-------------|---------|
| `activity_id` | string | Yes | Permanent activity ID | `act-001` |
| `task_id` | string | Yes | Related task ID | `task-001` |
| `activity_type` | string | Yes | Activity type | `implementation` |
| `summary` | string | Yes | Activity summary | `Implemented MCP write interface` |
| `timestamp` | string | Yes | ISO 8601 timestamp | `2026-11-21T00:00:00Z` |
| `affected_artifacts` | string[] | No | Affected file paths | `[]` |
| `result` | string | Yes | Activity result | `success` |

### 4.8 Production Readiness

| Field | Type | Required | Description | Example |
|-------|------|----------|-------------|---------|
| `requirement_id` | string | Yes | Permanent requirement ID | `pr-001` |
| `category` | string | Yes | Requirement category | `architecture` |
| `description` | string | Yes | Requirement description | `Canonical schema defined` |
| `status` | string | Yes | Requirement status | `pending` |
| `evidence` | string | Yes | Evidence reference | `` |
| `dependencies` | string[] | No | Dependent requirement IDs | `[]` |
| `blocker` | string | No | Blocker ID | `` |
| `responsible_task` | string | No | Responsible task ID | `task-001` |

Categories: `architecture`, `backend`, `database`, `frontend`, `ai`, `security`, `compliance`, `infrastructure`, `testing`, `operations`, `documentation`
Status values: `pending`, `in_progress`, `completed`, `blocked`

---

## Section 5 — Status Scale

| Status | Meaning |
|--------|---------|
| `pending` | Identified but not started |
| `in_progress` | Actively being worked on |
| `completed` | Work finished, acceptance pending |
| `verified` | Acceptance evidence verified |
| `blocked` | Dependency or architectural issue prevents progress |
| `cancelled` | Task cancelled |
| `proposed` | Decision proposed, awaiting approval |
| `approved` | Decision approved by owner |
| `rejected` | Decision rejected |
| `superseded` | Decision superseded by newer one |
| `open` | Blocker open |
| `resolved` | Blocker resolved |
| `mitigated` | Blocker mitigated |
| `closed` | Blocker closed |
| `not_ready` | Production not ready |
| `partial` | Partial readiness |

---

## Section 6 — Version

| Field | Value |
|-------|-------|
| Schema version | 1.0.0 |
| Last updated | 2026-11-21 |
| Evidence references | `P0_5_PROJECT_MEMORY_ARCHITECTURE.md`, `P0_2_PROJECT_EXECUTION_LEDGER_SCHEMA.md` (conceptual basis) |
