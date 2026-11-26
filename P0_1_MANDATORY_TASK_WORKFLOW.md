# P0_1_MANDATORY_TASK_WORKFLOW.md

## Section 1 — Executive Summary

This document defines the mandatory Chief Architect workflow for every Hermes development task on the REALTOROS project. The workflow is derived from `HERMES_CHIEF_ARCHITECT_ROLE.md` Section 2 (P1–P14 preflight checks), Section 3 (decision matrix), Section 4 (enforcement mechanism), and Section 6 (STOP conditions).

**Current operational status:** The workflow is **documented but not operationally enforced**. Hermes does not automatically load the role, execute P1–P14 preflight checks, or document preflight results in task responses. This document formalizes the workflow that Hermes must follow for every development task.

No source modifications, database writes, migrations, Git commits, baseline changes, or production operations were performed.

---

## Section 2 — Mandatory Workflow (12 Steps)

| Step | Actor | Action | Required Evidence | Authorization |
|------|-------|--------|-------------------|---------------|
| 1 | Hermes | Load project context from MCP | `project_context()`, `project_status()`, `search_project_memory()` output | None (MCP read-only) |
| 2 | Hermes | Verify repository state and relevant authoritative documents | `git rev-parse HEAD`, `git branch --show-current`, `git status --porcelain=v1 -uall` | None |
| 3 | Hermes | Identify affected principle IDs (RP-001 through RP-018) | `REALTOROS_PRINCIPLE_REGISTRY_SCHEMA.md`, `REALTOROS_PRINCIPLE_MODULE_TRACEABILITY.md` | None |
| 4 | Hermes | Identify affected modules, database objects, APIs and tests | `MODULE_REGISTER.md`, `DATABASE_BLUEPRINT.md`, source inspection | None |
| 5 | Hermes | Assess architectural impact and dependencies | `TARGET_ARCHITECTURE.md`, `MASTER_ROADMAP.md`, `ARCHITECTURAL_DECISION_LOG.md` | None |
| 6 | Hermes | Define acceptance criteria | Test results, `git status`, SHA-256 verification | None |
| 7 | Hermes | Obtain owner authorization where required | Owner decision record (D-01 through D-09) | Owner |
| 8 | Hermes | Delegate implementation | Subagent task with full context | None (delegation only) |
| 9 | Hermes | Inspect actual implementation | File diffs, SHA-256 hashes, test results | None |
| 10 | Hermes | Run relevant verification | Exit codes, test output, database row counts | None |
| 11 | Hermes | Update repository-backed principle registry | `docs/principles/RP-XXX_*.md`, `REGISTRY.md` | No Git mutation without owner approval |
| 12 | Hermes | Report evidence and remaining gaps | SHA-256 manifest, `git status`, gap analysis | None |

**All 12 steps are mandatory for every development task.** Steps 1–7 are preflight (before implementation). Steps 8–12 are post-implementation (after implementation).

---

## Section 3 — Step-by-Step Workflow Details

### Step 1 — Load Project Context from MCP

**Action:** Invoke MCP read tools to load current project state.

**MCP Tools:**
- `project_context()` — Aggregated project data
- `project_status()` — Current development phase
- `search_project_memory(query)` — Implementation sources with provenance
- `get_project_document(path)` — Read specific project document

**Required Output:** Current project state summary including active phase, completed work, remaining tasks, blocked work, and relevant documents.

**Failure Condition:** If MCP is unavailable or returns no data, Hermes must explicitly report the limitation and fall back to verified repository documents (`docs/project_status.md`, `MASTER_ROADMAP.md`, `TASK_REGISTRY.md`).

**Evidence Required:** MCP tool output or explicit statement that MCP is unavailable.

---

### Step 2 — Verify Repository State

**Action:** Capture Git state before any work.

**Commands:**
```bash
git rev-parse HEAD
git branch --show-current
git status --porcelain=v1 -uall
git diff --name-status
git diff --cached --name-status
```

**Expected Baseline:**
- HEAD: `faabf30fe6fead08088f83ba971ba4d154b3e109`
- Branch: `master`
- 73 tracked modifications (pre-existing, preserved)
- 0 staged changes
- ~158 untracked files (including governance reports)

**Failure Condition:** If HEAD differs from expected, staged changes appear unexpectedly, or existing modifications cannot be preserved, Hermes must STOP and report.

**Evidence Required:** Git command output with SHA-256 of key files.

---

### Step 3 — Identify Affected Principle IDs

**Action:** Map the task to one or more permanent principle IDs (RP-001 through RP-018).

**Reference:** `REALTOROS_PRINCIPLE_REGISTRY_SCHEMA.md` Section 7 (initial registry contents), `REALTOROS_PRINCIPLE_MODULE_TRACEABILITY.md` Section 2 (traceability matrix).

**Required Output:** List of affected principle IDs with rationale for each.

**Failure Condition:** If no principle ID can be identified, the task may be out of scope or require a new principle ID (owner decision required).

**Evidence Required:** Principle IDs with mapping rationale.

---

### Step 4 — Identify Affected Modules, Database Objects, APIs and Tests

**Action:** Map the task to specific implementation artifacts.

**References:**
- `MODULE_REGISTER.md` — Module status and dependencies
- `DATABASE_BLUEPRINT.md` — Schema objects and constraints
- `TARGET_ARCHITECTURE.md` — Target architecture
- Source inspection of `backend/`, `frontend/`, `mcp/`

**Required Output:** List of affected files, database tables, API endpoints, and test files.

**Failure Condition:** If affected artifacts cannot be identified, the task scope is unclear.

**Evidence Required:** File paths with line references.

---

### Step 5 — Assess Architectural Impact and Dependencies

**Action:** Evaluate the task against the target architecture and dependency chain.

**References:**
- `TARGET_ARCHITECTURE.md` — Canonical architecture
- `CURRENT_ARCHITECTURE.md` — Current state
- `MASTER_ROADMAP.md` — Execution sequence
- `ARCHITECTURAL_DECISION_LOG.md` — Accepted decisions
- `config/adr_registry.yaml` — ADR statuses

**Required Output:** Impact assessment with dependency chain and architectural conflict analysis.

**Failure Condition:** If the task conflicts with the target architecture, Hermes must REJECT with explanation (P10).

**Evidence Required:** Architecture section references with conflict analysis.

---

### Step 6 — Define Acceptance Criteria

**Action:** Specify measurable acceptance criteria for the task.

**Criteria Types:**
- Test results (exit codes, test counts)
- Database state (row counts, constraint verification)
- `git status` (no unexpected modifications)
- SHA-256 hashes of key files
- Application behavior (health check, endpoint response)

**Required Output:** Explicit acceptance criteria with verification methods.

**Failure Condition:** If acceptance criteria cannot be defined, the task is not well-scoped.

**Evidence Required:** Criteria list with verification methods.

---

### Step 7 — Obtain Owner Authorization Where Required

**Action:** Check if the task requires owner authorization.

**Authorization-Required Actions:**
- D-02: Staging DSN configuration
- D-03: Migration manifest approval (069→070)
- D-06: DSN guard allowlist update (add staging target)
- D-07: Canary budget approval
- D-08: Canary execution authorization
- Seed data for migration 068
- Production access or deployment
- Git commits, pushes, resets, checkouts, stashes, clean, or restore
- Database modifications (DDL/DML)
- Destructive operations

**Required Output:** Authorization status for each required decision.

**Failure Condition:** If owner authorization is required but not obtained, the task must BLOCK with explicit statement.

**Evidence Required:** Owner decision records or explicit statement that authorization is pending.

---

### Step 8 — Delegate Implementation

**Action:** Delegate implementation to appropriate subagent with full context.

**Context to Pass:** All information from Steps 1–7, including file paths, error messages, constraints, acceptance criteria, and authorization status.

**Failure Condition:** If delegation fails or context is incomplete, the task cannot proceed.

**Evidence Required:** Delegation context summary.

---

### Step 9 — Inspect Actual Implementation

**Action:** Review the implemented changes.

**Verification Methods:**
- File diffs with line references
- SHA-256 hashes of modified files
- `git diff --cached` (staged changes)
- `git status --porcelain=v1 -uall` (tracked modifications)

**Required Output:** Implementation diff summary with file paths and line numbers.

**Failure Condition:** If implementation does not match the specification, Hermes must identify discrepancies.

**Evidence Required:** Diff output with line references.

---

### Step 10 — Run Relevant Verification

**Action:** Execute tests and verification checks.

**Verification Types:**
- Unit tests (`pytest backend/tests/unit/`)
- Integration tests (`pytest backend/tests/integration/`)
- Schema verification (`information_schema` comparison)
- FK constraint validation (`pg_constraint` query)
- Index validation (`pg_indexes` query)
- Application startup (FastAPI health check)
- DSN guard validation (staging DSN accepted, production DSN rejected)

**Required Output:** Exit codes, test counts, pass/fail status.

**Failure Condition:** If verification fails, Hermes must identify the failure and not proceed to step 11.

**Evidence Required:** Exit codes, test output, verification results.

---

### Step 11 — Update Repository-Backed Principle Registry

**Action:** Update `docs/principles/RP-XXX_*.md` and `REGISTRY.md` with implementation results.

**Update Fields:**
- implementation_status (PLANNED → IN_PROGRESS → IMPLEMENTED → VERIFIED → BLOCKED → DEPRECATED)
- verification_evidence (test results, SHA-256 hashes, acceptance report)
- last_verified (ISO 8601 timestamp)
- confidence (VERIFIED / PARTIALLY VERIFIED / NOT VERIFIED / BLOCKED)

**Failure Condition:** If the registry cannot be updated (file permissions, missing directory), Hermes must report the limitation.

**Evidence Required:** Updated principle file content with SHA-256.

**Note:** No Git mutation without owner approval. File updates are file-system operations only.

---

### Step 12 — Report Evidence and Remaining Gaps

**Action:** Provide comprehensive task completion report.

**Required Content:**
- Summary of work performed
- Evidence (SHA-256 hashes, `git status`, test results)
- Principle IDs affected with status changes
- Remaining gaps and blockers
- Next steps with owner authorization requirements

**Failure Condition:** If evidence is incomplete, Hermes must report gaps rather than claim completion.

**Evidence Required:** Complete evidence package with SHA-256 manifest.

---

## Section 4 — Preflight Decision Matrix

| Condition | Action | Evidence Required |
|-----------|--------|-------------------|
| Task conflicts with target architecture | REJECT with explanation | `TARGET_ARCHITECTURE.md` section reference |
| Task duplicates completed work | REJECT or REDIRECT | `IMPLEMENTATION_STATUS.md`, `docs/project_status.md` |
| Task has unmet dependency | BLOCKED until dependency resolved | `MASTER_ROADMAP.md` dependency chain |
| Task requires destructive operation | BLOCKED pending owner authorization | Explicit owner decision record |
| Task modifies database without migration | BLOCKED pending canonical schema | `DATABASE_BLUEPRINT.md` |
| Task modifies DSN guard | BLOCKED pending owner decision D-06 | `dsn_guard.py`, `config/mcp_tool_classification.yaml` |
| Task executes migration 069/070 | BLOCKED pending owner decision D-03 | Migration SHA-256 verification |
| Task executes canary | BLOCKED pending owner decisions D-07, D-08 | Canary budget specification |

---

## Section 5 — STOP Conditions

Hermes MUST STOP and report (rather than assume task is valid) when:

| STOP Condition | Reason | Required Action |
|----------------|--------|-----------------|
| MCP project state cannot be verified | No authoritative baseline to compare against | Report limitation, use repository documents as fallback |
| Task conflicts with approved architecture | Would introduce architectural inconsistency | REJECT with `TARGET_ARCHITECTURE.md` reference |
| Destructive operation without owner authorization | Would violate safety rules | BLOCKED, request owner authorization |
| Task depends on unmet prerequisite | Would fail or produce inconsistent state | BLOCKED, identify unmet dependency |
| MCP write access unavailable and state update required | Cannot preserve traceability | Use repository-backed fallback (`docs/principles/`) |
| Git state differs from expected baseline | Unexpected mutation detected | STOP immediately, report HEAD/branch/status |

---

## Section 6 — Authorization Gate

Hermes must verify owner authorization before any state-changing action:

| Action | Required Authorization | Status |
|--------|----------------------|--------|
| D-02: Staging DSN configuration | Owner | Pending |
| D-03: Migration manifest (069→070) | Owner | Pending C1 resolution |
| D-06: DSN guard allowlist update | Owner | Pending |
| D-07: Canary budget | Owner | Pending |
| D-08: Canary execution | Owner | Pending |
| Seed data for migration 068 | Owner | Pending |
| Production access or deployment | Owner | NOT AUTHORIZED |
| Git commits/pushes/resets/checkouts/stashes | Owner | NOT AUTHORIZED |
| Database modifications (DDL/DML) | Owner | NOT AUTHORIZED |
| Destructive operations | Owner | NOT AUTHORIZED |

**Hermes must not interpret architectural responsibility as unrestricted execution authority.** The owner retains authority over product scope, business priorities, destructive database operations, production changes, security-sensitive changes, and Git commits/releases where owner authorization is required.

---

## Section 7 — Evidence Package Template

Every task completion report must include:

| Evidence Item | Required | Format |
|---------------|----------|--------|
| `git rev-parse HEAD` | Yes | SHA-1 hash |
| `git branch --show-current` | Yes | Branch name |
| `git status --porcelain=v1 -uall` | Yes | Full output |
| `git diff --name-status` | Yes | Tracked modifications |
| `git diff --cached --name-status` | Yes | Staged changes |
| SHA-256 of modified files | Yes | Per-file hashes |
| Test exit codes | Yes | Numeric codes |
| Test counts (passed/failed) | Yes | Numeric counts |
| Principle IDs affected | Yes | RP-XXX list |
| Principle status changes | Yes | Before → After |
| Remaining gaps | Yes | Gap list with severity |
| Next steps | Yes | Action list with owner decision flags |

---

## Section 8 — Workflow Diagram (Text)

```
Task Received
    │
    ▼
Step 1: Load MCP project context
    │
    ▼
Step 2: Verify repository state (HEAD, branch, status)
    │
    ▼
Step 3: Identify affected principle IDs (RP-001–018)
    │
    ▼
Step 4: Identify affected modules, DB objects, APIs, tests
    │
    ▼
Step 5: Assess architectural impact and dependencies
    │
    ▼
Step 6: Define acceptance criteria
    │
    ▼
Step 7: Check owner authorization (D-01–D-09)
    │
    ├─ AUTHORIZED ──► Step 8: Delegate implementation
    │
    ├─ PENDING   ──► BLOCKED: Report owner decision required
    │
    └─ NOT AUTHORIZED ──► BLOCKED: Report not authorized
    │
    ▼
Step 9: Inspect actual implementation
    │
    ▼
Step 10: Run relevant verification (tests, DB, git status)
    │
    ├─ PASS ──► Step 11: Update principle registry
    │
    └─ FAIL ──► BLOCKED: Report failure, do not proceed
    │
    ▼
Step 11: Update docs/principles/RP-XXX_*.md and REGISTRY.md
    │
    ▼
Step 12: Report evidence and remaining gaps
    │
    ▼
Task Complete (with SHA-256 manifest)
```

---

## Section 9 — Version

| Field | Value |
|-------|-------|
| Workflow version | 1.0.0 |
| Last updated | 2026-11-20 |
| Evidence references | `HERMES_CHIEF_ARCHITECT_ROLE.md` Sections 2–6, `REALTOROS_PRINCIPLE_REGISTRY_SCHEMA.md`, `REALTOROS_PRINCIPLE_MODULE_TRACEABILITY.md`, `MODULE_REGISTER.md`, `TARGET_ARCHITECTURE.md`, `MASTER_ROADMAP.md`, `TASK_REGISTRY.md` |

---

**Confidence: VERIFIED** — Workflow derived from `HERMES_CHIEF_ARCHITECT_ROLE.md` Sections 2–6 and existing project governance files.
