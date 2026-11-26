# P0_5_R_REMEDIATION_PLAN.md

# REALTOROS — P0.5-R Project Memory Integrity & MCP Operational Remediation

**Role:** Hermes — Permanent Chief Architect / Senior MCP Engineer / Project State Integrity Engineer  
**Repository:** `/home/xiag/real-estate-os`  
**Branch:** `master`  
**Baseline HEAD:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Prerequisite:** P0.5 Independent Acceptance Audit — CONDITIONAL PASS  
**Status:** PLAN (pre-implementation)  
**Do not proceed to P0.6.** Do not commit or push.

---

## 1. EXECUTIVE SUMMARY

The independent P0.5 audit returned CONDITIONAL PASS with three critical defects:

1. **Project Memory referential integrity** — cross-file references between `VERIFICATION_EVIDENCE.json`, `BLOCKERS.json`, `PRODUCTION_READINESS.json`, and `WORK_ITEMS.json` are broken (dangling task IDs).
2. **MCP split-brain divergence** — the active MCP server has zero tools reading/writing `docs/project_memory/`; all current-state reads query legacy files (`docs/roadmap/mvp.md`, `docs/project_status.md`, `docs/backlog.json`), producing a phase P4-03 vs P0.5 contradiction.
3. **Unsafe concurrent Project Memory writes** — existing write path uses raw `Path.write_text()` with no `fcntl.flock` locking, no atomic write-and-replace, no audit history, no idempotency.

This plan remediates all three defects and establishes one reliable, operational Project Memory system used by every authorized agent. No business database changes, no production operations, no Git commits/pushes.

---

## 2. PRE-FLIGHT RECOVERY (P1–P14) — COMPLETED

| ID | Check | Result |
|----|-------|--------|
| P1 | Authoritative MCP project state | Recovered from `docs/project_memory/` (repository snapshot) |
| P2 | Relevant module & current implementation | MCP server (`mcp/server/main.py`), `memory_tools.py`, `project_tools.py`, 9 JSON files |
| P3 | Task against completed work | P0.5 implementation exists (9 JSON files + `.hermes.md` governance) but MCP bridge and write tools not implemented |
| P4 | Accepted architectural decisions | 4 decisions in `ARCHITECTURE_DECISIONS.json` (arch-db-001, arch-governance-001, arch-mcp-001, arch-bootstrap-001) |
| P5 | Duplicate/obsolete work | Legacy backlog (`docs/backlog.json`, `docs/project_status.md`) remains as historical documentation only |
| P6 | Conflicts with target architecture | None — JSON-based Project Memory is the approved architecture (arch-db-001) |
| P7 | Dependencies & execution order | R1 (integrity) → R2 (MCP bridge) → R3 (safe writes) → testing → integration |
| P8 | Unnecessary migrations / backward-compat | No DB migrations involved; legacy files preserved as documentation |
| P9 | Outdated task specs | P0_5_MCP_WRITE_INTERFACE_SPECIFICATION.md used as design basis (adapted to existing conventions) |
| P10 | Implementation conflicts with architecture | None |
| P11 | Corrected implementation instructions | This plan + the 4 implementation reports |
| P12 | Evidence-based acceptance | SHA-256 baselines recorded; tests in isolated temp dirs |
| P13 | MCP task/module status update | Recorded in this plan + reports (repository-backed fallback) |
| P14 | Traceability | Before/after reports, SHA-256 hashes, modified file lists |

**Git state (baseline):**
- HEAD: `faabf30fe6fead08088f83ba971ba4d154b3e109`
- Branch: `master` (ahead of origin/master by 57 commits)
- 74 modified tracked files, 194 untracked (including `docs/project_memory/`)
- Project Memory baseline SHA-256 hashes recorded (see Section 7)

**Legacy sources currently used for project status (to be demoted to historical documentation):**
- `docs/roadmap/mvp.md` — reported phase P4-03 / UAT
- `docs/project_status.md` — reported phase P4-03 / infrastructure freeze
- `docs/backlog.json` — read/write by `create_task`, `update_task`, `list_tasks`, `get_remaining_tasks`, `get_blocked_work`
- `test/next-product-task.md` — reported next task "User Acceptance Testing"

---

## 3. R1 — PROJECT MEMORY REFERENTIAL INTEGRITY

### 3.1 Current Defects (Before State)

| File | Defect | Count |
|------|--------|-------|
| `VERIFICATION_EVIDENCE.json` | All 10 evidence records reference task IDs absent from `WORK_ITEMS.json` | 10/10 dangling |
| `BLOCKERS.json` | 5 of 6 blockers reference tasks absent from `WORK_ITEMS.json` | 5/6 dangling |
| `PRODUCTION_READINESS.json` | 10 of 14 requirements reference tasks absent from `WORK_ITEMS.json` | 10/14 dangling |
| `WORK_ITEMS.json` | `b02-p1-orchestrator-activation-p4-03` and `-p4-04` marked `pending` though completed at baseline | 2 stale statuses |

Dangling evidence task IDs: `p4-05-2b-r4`, `p4-05-2b-ar1`, `p4-05-2c-5e`, `p4-05-2c-5f`, `p4-05-2c-6a`, `p0`, `p0-1`, `p0-2`, `p0-3`, `p0-4`  
Dangling blocker task IDs: `staging-initialization`, `canonical-schema-bootstrap`, `migration-068`, `automation-activation`, `worker-activation`  
Dangling production-readiness task IDs: `p0-architecture-assessment`, `p0-database-design`, `frontend-build`, `ai-pipeline`, `production-deployment`, `testing-suite`, `b02-p1-orchestrator-activation-p4-01`, `b02-p1-orchestrator-activation-p4-02`

### 3.2 Reconciliation Approach

**Principle:** Preserve known facts, mark unknown fields explicitly, do not infer verification status, do not fabricate evidence, recover missing historical tasks only from verifiable repository artifacts.

**Recoverable historical tasks (from verifiable report artifacts present in repo):**

| Task ID | Source Artifact | Status | Verification |
|---------|----------------|--------|--------------|
| `p0` | `MASTER_PROJECT_RECOVERY_REPORT.md` | completed | not_verified (no test evidence) |
| `p0-1` | `P0_1_HERMES_GOVERNANCE_AUDIT.md` | completed | not_verified |
| `p0-2` | `P0_2_GOVERNANCE_BOOTSTRAP_PLAN.md` | completed | not_verified |
| `p0-3` | `P0_3_PRINCIPLE_REGISTRY_BOOTSTRAP_REPORT.md` | completed | not_verified |
| `p0-4` | `P0_4_NEW_SESSION_VERIFICATION.md` | completed | not_verified |
| `p4-05-2b-r4` | `P4-05.2B-R4_FINAL_IDEMPOTENCY_REPORT.md` | completed | passed (evidence ev-001) |
| `p4-05-2b-ar1` | `P4-05.2B-AR1_FINAL_ACCEPTANCE_REVIEW.md` | completed | passed (evidence ev-002) |
| `p4-05-2c-5e` | `B02_P1_PHASE4_P4_05_2C_5E_..._AUDIT.md` | completed | conditional_pass (evidence ev-003) |
| `p4-05-2c-5f` | `B02_P1_PHASE4_P4_05_2C_5F_..._SPECIFICATION.md` | completed | conditional_pass (evidence ev-004) |
| `p4-05-2c-6a` | `B02_P1_PHASE4_P4_05_2C_6A_..._ASSESSMENT.md` | completed | conditional_pass (evidence ev-005) |

**Blocker task references:** `staging-initialization`, `canonical-schema-bootstrap`, `migration-068`, `automation-activation`, `worker-activation` — referenced in `docs/project_status.md` and P0.5 reports; preserved as task references with status markers where verifiable, otherwise kept as references with explicit note that the task is not registered in WORK_ITEMS.

**WORK_ITEMS status corrections:** `b02-p1-orchestrator-activation-p4-03` → `completed`, `b02-p1-orchestrator-activation-p4-04` → `completed` (both committed at baseline `faabf30`).

**No duplicate canonical identifiers** — all existing IDs are unique; recovered tasks use the IDs already referenced in evidence/blockers (no ID migration needed, no alias mapping required).

### 3.3 Deliverable

`P0_5_R_REFERENTIAL_INTEGRITY_REPORT.md` — complete before/after report with SHA-256 hashes.

---

## 4. R2 — MCP SINGLE SOURCE OF TRUTH

### 4.1 Architecture Change

Connect MCP Project Memory operations directly to `docs/project_memory/`:

**Read operations (re-target from legacy → Project Memory):**
- `get_current_phase()` → `PROJECT_STATE.json` (`current_phase`)
- `get_next_task()` → `WORK_ITEMS.json` (next action / pending highest-priority task)
- `list_tasks()` → `WORK_ITEMS.json` (filtered by status/category)
- `get_project_state()` → `PROJECT_STATE.json` (NEW read tool)
- `get_architecture_packages()` → `ARCHITECTURE_PACKAGES.json` (NEW read tool)
- `get_production_readiness()` → `PRODUCTION_READINESS.json` (NEW read tool)
- `get_blockers()` → `BLOCKERS.json` (NEW read tool)
- `get_task()` → `WORK_ITEMS.json` by task_id (NEW read tool)

**Write operations (implement per P0_5_MCP_WRITE_INTERFACE_SPECIFICATION.md, adapted names):**
- `update_project_state()` → `PROJECT_STATE.json`
- `create_task()` → `WORK_ITEMS.json` (Project Memory variant, distinct from backlog `create_task`)
- `update_task_status()` → `WORK_ITEMS.json`
- `update_task_progress()` → `WORK_ITEMS.json`
- `register_blocker()` / `resolve_blocker()` → `BLOCKERS.json`
- `register_verification_evidence()` → `VERIFICATION_EVIDENCE.json`
- `record_agent_activity()` → `AGENT_ACTIVITY.json`
- `update_production_readiness()` → `PRODUCTION_READINESS.json`
- `export_project_state()` → snapshot export (repository-backed)

**Constraints:**
- Read and write the same canonical Project Memory storage (`docs/project_memory/`)
- No independent in-memory project state
- No stale static roadmap as current-state authority
- No contradictory fallback to legacy backlog data
- Clear errors when canonical Project Memory is unavailable or invalid
- Legacy roadmap/backlog files remain as historical documentation only; they must not silently override Project Memory

### 4.2 Source-of-Truth Declaration

Add to MCP documentation: `docs/project_memory/` is the canonical source of truth for current project state. Legacy files (`docs/roadmap/mvp.md`, `docs/project_status.md`, `docs/backlog.json`, `test/next-product-task.md`) are historical documentation only.

### 4.3 Deliverable

`P0_5_R_MCP_INTEGRATION_REPORT.md` — architecture change, tool mapping, source-of-truth declaration, SHA-256 hashes.

---

## 5. R3 — SAFE CONCURRENT WRITES

### 5.1 Storage Layer (new module)

Create `mcp/server/tools/project_memory_store.py` implementing:

**File locking:** `fcntl.flock(LOCK_EX)` around every read-modify-write transaction; `try/finally` guarantees release; block with timeout (default 10s, configurable); failure → explicit `LOCK_TIMEOUT` error.

**Atomic write sequence (per file):**
1. Acquire exclusive lock (`fcntl.flock LOCK_EX`)
2. Read current state under lock
3. Validate current schema (standard envelope + entity-specific schema)
4. Apply update in memory
5. Validate resulting schema + referential integrity
6. Write to temp file in same directory (`tempfile.NamedTemporaryFile(dir=..., delete=False)`)
7. Flush + `os.fsync()` temp file
8. `os.replace(temp, target)` (atomic on same filesystem)
9. `os.fsync()` containing directory file descriptor
10. Release lock (finally block)

**Multi-file operations:** Not natively atomic across files. Implement a transaction journal:
- Journal file under `docs/project_memory/.journal/`
- Record intent (files, old hashes, new content hashes, timestamp) before any write
- Apply per-file atomic writes
- On success, mark journal committed
- On interruption, recovery replays or rolls back using journal
- Never claim cross-file atomicity from individual file atomicity alone

### 5.2 Additional Safety Mechanisms

- **Input validation:** required fields, type checking, status enums, ISO 8601 timestamps, no null injections
- **Stable identifiers:** UUID-based permanent IDs; idempotent create (reject duplicate ID)
- **Audit history:** every write appends an audit entry (actor, timestamp, field changes, SHA-256 before/after)
- **Idempotency:** create operations check existing ID before inserting; update with same content is a no-op success
- **Stale update protection:** compare `updated_at`/content hash; reject with `CONFLICT` if underlying state changed since read
- **Explicit error responses:** `INVALID_PARAMS`, `ENTITY_NOT_FOUND`, `CONFLICT`, `VALIDATION_ERROR`, `PERSISTENCE_ERROR`, `LOCK_TIMEOUT`, `PERMISSION_DENIED`
- **Approved-decision protection:** architecture decision writes require `owner_approval` field; changes to `approved` decisions flagged
- **Recovery for interrupted writes:** temp file cleanup on exception; journal-based recovery for multi-file

### 5.3 Deliverable

`P0_5_R_ATOMIC_WRITE_DESIGN.md` — design, lock strategy, atomic sequence, journal format, SHA-256 hashes.

---

## 6. CONTROLLED TESTING (Isolated, Non-Destructive)

All tests use isolated temporary directories (never live `docs/project_memory/`):

1. Concurrent writers — two processes write simultaneously; verify no lost updates
2. Lock acquisition and release — exclusive lock held, released after write
3. Lock timeout — second writer blocked, then `LOCK_TIMEOUT` error
4. Process interruption — kill mid-write; verify no partial/corrupt JSON; temp file cleaned
5. Atomic replacement — verify target never contains partially written JSON
6. Invalid JSON rejection — malformed target file detected, clear error
7. Invalid schema rejection — missing envelope/fields rejected
8. Dangling reference rejection — evidence/blocker referencing unknown task rejected
9. Idempotent updates — repeated create/update with same content = no-op success
10. Stale update rejection — concurrent modification detected → `CONFLICT`
11. Multi-file recovery — journal replay after interrupted multi-file transaction
12. MCP read-after-write — write via MCP then read returns updated canonical state
13. Fresh-process persistence — new process reads state written by prior process
14. Snapshot export and recovery — export to temp snapshot, restore, verify integrity

### 6.1 Deliverable

Test results recorded in `P0_5_R_VERIFICATION_REPORT.md` (no commit).

---

## 7. HERMES OPERATIONAL INTEGRATION

Verify a fresh Hermes session can:
1. Start fresh, load Chief Architect role (`.hermes.md`)
2. Read Project Memory through MCP (re-targeted tools)
3. Identify current phase (P0.5) and exact task position
4. Retrieve outstanding tasks and blockers
5. Update task progress through MCP
6. Register verification evidence
7. Read back its own update
8. Finish task with synchronized Project Memory
9. On MCP failure, use repository-backed recovery and explicitly report failure

Do not silently use stale legacy roadmap state.

---

## 8. BASELINE SHA-256 HASHES (Pre-Remediation)

| File | SHA-256 |
|------|---------|
| `docs/project_memory/PROJECT_STATE.json` | `7d7364c04ce314d20d8f8857b10c75c7c0d093388ee90b351bfc9f724a95daea` |
| `docs/project_memory/ARCHITECTURE_PACKAGES.json` | `7f05ceb3fcc2c36f6f8baa5426c3c8b02ab537ae8e286cbc35017d0a38edc4fd` |
| `docs/project_memory/WORK_ITEMS.json` | `afd6b00a73c0ff93f32f1c04ff36d04cf5ed6a12dffeba0e5a8b3f1be8508bff` |
| `docs/project_memory/ARCHITECTURE_DECISIONS.json` | `d4f76d842fce3860ecd868b8eee800c1bed9198cb3e029996a8fbd04b9a9967e` |
| `docs/project_memory/BLOCKERS.json` | `d51d2058442bb646de5965608dde82256422ef64d3435c4c2e3d9dd9941c0a6e` |
| `docs/project_memory/VERIFICATION_EVIDENCE.json` | `f042affe057308bf4f3d3055371cde1b61d71fe70e6e14ff58cb8b94a278c423` |
| `docs/project_memory/AGENT_ACTIVITY.json` | `259f9f5d426d318c99f4c9ae14ea999da48c152fee6e283dfdb6eb3b7ac39f8c` |
| `docs/project_memory/PRODUCTION_READINESS.json` | `a80bea0cf6619efa5ac7a5f1789d363613f14d9ec92913287efd261820c01e74` |
| `docs/project_memory/SNAPSHOT_HISTORY.json` | `18b49d3598010252b467c54868e81b8b9147bcd9f7a7fb930769b7aae7c8a50f` |
| `mcp/server/main.py` | (to be computed at implementation) |
| `mcp/server/tools/memory_tools.py` | (to be computed at implementation) |
| `mcp/server/tools/project_tools.py` | (to be computed at implementation) |

---

## 9. SCOPE

**Authorized:** MCP server implementation changes, Project Memory JSON reconciliation, storage/validation code, MCP tests, governance documentation, `.hermes.md` adjustments strictly necessary, repository-backed snapshot/recovery.

**Not authorized:** REALTOROS business database changes, migrations, backend business logic redesign, frontend changes, production access/deployment, destructive DB operations, P0.6 architecture design, Git commits/pushes.

No separate governance database introduced (JSON-based architecture sufficient per arch-db-001).

---

## 10. EXECUTION ORDER

1. Create this remediation plan (`P0_5_R_REMEDIATION_PLAN.md`)
2. R1: Reconcile Project Memory referential integrity → `P0_5_R_REFERENTIAL_INTEGRITY_REPORT.md`
3. R2: Bridge MCP server to `docs/project_memory/` → `P0_5_R_MCP_INTEGRATION_REPORT.md`
4. R3: Implement safe concurrent writes → `P0_5_R_ATOMIC_WRITE_DESIGN.md`
5. Controlled tests in isolated temp dirs
6. Hermes operational integration verification
7. `P0_5_R_IMPLEMENTATION_REPORT.md`, `P0_5_R_VERIFICATION_REPORT.md`, `P0_5_R_FINAL_STATE_SNAPSHOT.md`
8. Final verdict (PASS / CONDITIONAL PASS / FAIL) + next recommended task

---

## 11. ACCEPTANCE CRITERIA (P0.5-R Complete When)

- All known Project Memory references resolve
- No fabricated tasks or evidence exist
- MCP current-state reads use Project Memory
- MCP write operations actually work
- Read-after-write returns the updated canonical state
- Cross-process writes are safe
- Interrupted writes do not corrupt Project Memory
- Isolated concurrency tests pass
- Fresh Hermes session recovers project state
- Fresh session synchronizes a controlled test update
- Repository snapshot export and recovery verified
- Existing P0.5 functionality remains intact
- No business database or production operations occurred

Every unverified criterion reported explicitly. Final verdict: PASS / CONDITIONAL PASS / FAIL.

---

*End of plan.*
