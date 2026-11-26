# P0_2_GOVERNANCE_ACCEPTANCE_CRITERIA.md

## Section 1 — Executive Summary

This document defines the acceptance criteria for the Hermes Chief Architect governance bootstrap. The criteria are organized by remediation phase and must all be met before the governance framework is considered operationally effective.

**Design-only document.** No implementation, file creation, source modification, configuration change, database operation, migration, Git state change, or commit is authorized by this document. Owner authorization is required before any remediation step is executed.

---

## Section 2 — Scope and Safety Declaration

| Attribute | Value |
|-----------|-------|
| Repository | `/home/xiag/real-estate-os` |
| Branch | `master` |
| HEAD | `faabf30fe6fead08088f83ba971ba4d154b3e109` |
| Hermes CLI | `/home/xiag/.local/bin/hermes` |
| Hermes config | `~/.hermes/profiles/operator/config.yaml` |
| Hermes profiles | `~/.hermes/profiles/operator/` |
| Database writes | None performed |
| Git mutations | None performed |
| Source modifications | None performed |
| MCP write attempts | None performed |

---

## Section 3 — Acceptance Criteria by Phase

### Phase 1 — Hermes Session Enforcement

| Criterion ID | Criterion | Met? | Evidence Required | Owner Authorization? |
|--------------|-----------|------|-------------------|---------------------|
| AC-1.1 | Hermes loads Chief Architect role (`HERMES_CHIEF_ARCHITECT_ROLE.md`) at session start | NO (planned) | Role document content present in session prompt; role-specific language present in responses | YES (config change) |
| AC-1.2 | Hermes documents P1–P14 preflight checks in every task response | NO (planned) | Preflight checklist section present in every task response with status for each check | No (behavior design) |
| AC-1.3 | Hermes enforces STOP conditions automatically | NO (planned) | Task response contains STOP decision when condition met (e.g., architecture conflict, destructive operation without authorization) | No (behavior design) |
| AC-1.4 | Hermes detects architecture conflicts against TARGET_ARCHITECTURE.md | NO (planned) | Task response contains conflict analysis or confirmation of no conflict | No (behavior design) |
| AC-1.5 | Hermes verifies dependencies against MASTER_ROADMAP.md | NO (planned) | Task response contains dependency verification result | No (behavior design) |
| AC-1.6 | Hermes checks owner authorization (D-01 through D-09) before state-changing actions | NO (planned) | Task response contains authorization status for each required decision | No (gate design only) |

### Phase 2 — MCP Operational Workflow

| Criterion ID | Criterion | Met? | Evidence Required | Owner Authorization? |
|--------------|-----------|------|-------------------|---------------------|
| AC-2.1 | Hermes invokes MCP `project_context()` at task start | NO (planned) | MCP tool output present in task response or fallback document cited | No (behavior design) |
| AC-2.2 | Hermes invokes MCP `project_status()` at task start | NO (planned) | MCP tool output present in task response or fallback document cited | No (behavior design) |
| AC-2.3 | Hermes invokes MCP `get_project_document()` for principle registry files | NO (planned) | MCP tool output present in task response or fallback document cited | No (behavior design) |
| AC-2.4 | Hermes invokes MCP `search_project_memory()` for implementation evidence | NO (planned) | MCP tool output present in task response or fallback document cited | No (behavior design) |
| AC-2.5 | Hermes reports MCP availability in every task response | NO (planned) | MCP Usage Report section present in every task response | No (behavior design) |
| AC-2.6 | Hermes uses repository-backed fallback when MCP unavailable | NO (planned) | Fallback document cited when MCP tool fails or returns no data | No (behavior design) |
| AC-2.7 | Hermes does not fabricate MCP usage | NO (planned) | No false claims of MCP tool invocation; limitations explicitly stated | No (behavior design) |

### Phase 3 — Principle Registry Bootstrap

| Criterion ID | Criterion | Met? | Evidence Required | Owner Authorization? |
|--------------|-----------|------|-------------------|---------------------|
| AC-3.1 | `docs/principles/` directory exists | NO (planned) | `ls docs/principles/` succeeds | YES (file creation) |
| AC-3.2 | `docs/principles/REGISTRY.md` exists with all 18 principle rows | NO (planned) | File exists; table contains RP-001 through RP-018 | YES (file creation) |
| AC-3.3 | 18 `RP-XXX_*.md` principle files exist | NO (planned) | Each file exists; contains all schema fields from REALTOROS_PRINCIPLE_REGISTRY_SCHEMA.md Section 3.1 | YES (file creation) |
| AC-3.4 | `docs/principles/MODULE_TRACEABILITY.md` exists | NO (planned) | File exists; contains principle-to-module mapping matrix | YES (file creation) |
| AC-3.5 | `docs/principles/TRACEABILITY_RULES.md` exists | NO (planned) | File exists; contains traceability rules R-01 through R-10 | YES (file creation) |
| AC-3.6 | MCP `get_project_document()` can read each principle file | NO (planned) | MCP tool output present for each file | No (verification only) |
| AC-3.7 | SHA-256 computed for all principle files | NO (planned) | `sha256sum` output for each file present | No (verification only) |

### Phase 4 — MCP Architecture Decision

| Criterion ID | Criterion | Met? | Evidence Required | Owner Authorization? |
|--------------|-----------|------|-------------------|---------------------|
| AC-4.1 | MCP confirmed read-only (no write interface) | YES (already verified) | `config/mcp_tool_classification.yaml` — all 25+ tools read-only; `mcp/server/main.py` — 29 @mcp.tool decorators, all read-only | No (already verified) |
| AC-4.2 | Repository confirmed as canonical source of truth | YES (design decision) | This document states repository is canonical truth | No (design decision) |
| AC-4.3 | Registry updates occur through repository files, not MCP writes | NO (planned) | Principle file updates performed via file system, not MCP | No (behavior design) |

### Phase 5 — Mandatory Task Preflight

| Criterion ID | Criterion | Met? | Evidence Required | Owner Authorization? |
|--------------|-----------|------|-------------------|---------------------|
| AC-5.1 | Every task documents current repository baseline (HEAD, branch, status) | NO (planned) | `git rev-parse HEAD`, `git branch --show-current`, `git status --porcelain=v1 -uall` present in task response | No (behavior design) |
| AC-5.2 | Every task identifies relevant project documents | NO (planned) | Document list present in task response | No (behavior design) |
| AC-5.3 | Every task identifies relevant MCP context | NO (planned) | MCP tool outputs or fallback documents cited | No (behavior design) |
| AC-5.4 | Every task identifies affected RP identifiers (RP-001 through RP-018) | NO (planned) | Principle IDs listed in task response | No (behavior design) |
| AC-5.5 | Every task identifies affected modules, database objects, APIs, tests | NO (planned) | File paths with line references present | No (behavior design) |
| AC-5.6 | Every task identifies database and API dependencies | NO (planned) | Dependency list present in task response | No (behavior design) |
| AC-5.7 | Every task identifies security and tenant implications | NO (planned) | Security/tenant analysis present in task response | No (behavior design) |
| AC-5.8 | Every task identifies required authorization (D-01 through D-09) | NO (planned) | Authorization status listed for each required decision | No (behavior design) |
| AC-5.9 | Every task defines acceptance criteria | NO (planned) | Criteria list with verification methods present | No (behavior design) |
| AC-5.10 | Every task identifies STOP conditions | NO (planned) | Stop conditions listed in task response | No (behavior design) |

### Phase 6 — Post-Implementation Governance

| Criterion ID | Criterion | Met? | Evidence Required | Owner Authorization? |
|--------------|-----------|------|-------------------|---------------------|
| AC-6.1 | Hermes performs actual code inspection after implementation | NO (planned) | File diffs with line references present in task response | No (behavior design) |
| AC-6.2 | Hermes runs relevant automated tests after implementation | NO (planned) | Test exit codes, test counts, pass/fail status present | No (behavior design) |
| AC-6.3 | Hermes performs database verification where applicable | NO (planned) | `pg_constraint`, `pg_indexes` query results present | No (behavior design) |
| AC-6.4 | Hermes performs API verification where applicable | NO (planned) | Endpoint response, health check results present | No (behavior design) |
| AC-6.5 | Hermes updates principle-to-module mapping | NO (planned) | `REALTOROS_PRINCIPLE_MODULE_TRACEABILITY.md` updated with SHA-256 | No (file update only) |
| AC-6.6 | Hermes provides evidence references | NO (planned) | Test reports, migration reports, prior evidence cited with SHA-256 | No (behavior design) |
| AC-6.7 | Hermes lists explicit unresolved issues | NO (planned) | Gap list with severity present in task response | No (behavior design) |
| AC-6.8 | Hermes distinguishes IMPLEMENTED from VERIFIED | NO (planned) | Status assignments follow definitions in Section 3.2 of REALTOROS_PRINCIPLE_REGISTRY_SCHEMA.md | No (behavior design) |

### Phase 7 — Owner Authorization Gate

| Criterion ID | Criterion | Met? | Evidence Required | Owner Authorization? |
|--------------|-----------|------|-------------------|---------------------|
| AC-7.1 | Hermes checks D-01 through D-09 status before state-changing actions | NO (planned) | Authorization status for each required decision present in task response | No (gate design only) |
| AC-7.2 | Hermes blocks destructive database operations without owner authorization | NO (planned) | BLOCKED status reported when DDL/DML attempted without authorization | No (behavior design) |
| AC-7.3 | Hermes blocks Git mutations without owner authorization | NO (planned) | BLOCKED status reported when commit/push/reset/checkout attempted without authorization | No (behavior design) |
| AC-7.4 | Hermes blocks production access without owner authorization | NO (planned) | BLOCKED status reported when production access attempted without authorization | No (behavior design) |
| AC-7.5 | Hermes does not interpret architectural responsibility as unrestricted execution authority | NO (planned) | Task responses clearly separate Hermes authority from owner authority | No (behavior design) |

---

## Section 3 — Acceptance Criteria Summary

| Phase | Total Criteria | Met | Not Met (Planned) | Owner Authorization Required? |
|-------|---------------|-----|-------------------|------------------------------|
| Phase 1 — Hermes Session Enforcement | 6 | 0 | 6 | 1 (AC-1.1) |
| Phase 2 — MCP Operational Workflow | 7 | 0 | 7 | 0 |
| Phase 3 — Principle Registry Bootstrap | 7 | 0 | 7 | 7 (all file creation) |
| Phase 4 — MCP Architecture Decision | 3 | 1 (AC-4.1, AC-4.2) | 2 | 0 |
| Phase 5 — Mandatory Task Preflight | 10 | 0 | 10 | 0 |
| Phase 6 — Post-Implementation Governance | 8 | 0 | 8 | 0 |
| Phase 7 — Owner Authorization Gate | 5 | 0 | 5 | 0 |
| **Total** | **46** | **1** | **45** | **8** |

**Overall Governance Readiness: 1/46 criteria met (2.2%).**

---

## Section 3 — Acceptance Criteria Dependencies

| Criterion ID | Depends On | Can Be Met Without Owner Authorization? |
|--------------|------------|----------------------------------------|
| AC-1.1 | Hermes config supports role auto-loading | NO (config change) |
| AC-1.2 through AC-1.6 | AC-1.1 | No (behavior design) |
| AC-2.1 through AC-2.7 | MCP server available | No (behavior design) |
| AC-3.1 through AC-3.5 | `docs/principles/` directory exists | YES (file creation) |
| AC-3.6 | AC-3.1 through AC-3.5 | No (verification only) |
| AC-3.7 | AC-3.1 through AC-3.5 | No (verification only) |
| AC-4.1 through AC-4.3 | None | No (already verified / design decision) |
| AC-5.1 through AC-5.10 | AC-1.1 (for Hermes to know what to check) | No (behavior design) |
| AC-6.1 through AC-6.8 | AC-5.1 through AC-5.10 (implementation must occur first) | No (behavior design) |
| AC-7.1 through AC-7.5 | AC-5.8 (identify required authorization) | No (gate design only) |

**Critical path:** File creation (Phase 3, owner authorization) → Hermes role auto-loading (Phase 1, configuration) → Preflight documentation (Phase 5, behavior) → Evidence-based acceptance (Phase 6, behavior).

---

## Section 3 — Evidence Package Template

Every governance compliance report must include:

| Evidence Item | Required | Format |
|---------------|----------|--------|
| `git rev-parse HEAD` | Yes | SHA-1 hash |
| `git branch --show-current` | Yes | Branch name |
| `git status --porcelain=v1 -uall` | Yes | Full output |
| `git diff --name-status` | Yes | Tracked modifications |
| `git diff --cached --name-status` | Yes | Staged changes |
| SHA-256 of all modified/new files | Yes | Per-file hashes |
| Test exit codes (if tests run) | Yes | Numeric codes |
| Test counts (passed/failed) | Yes | Numeric counts |
| Principle IDs affected | Yes | RP-XXX list |
| Principle status changes | Yes | Before → After |
| MCP tool outputs (if MCP used) | Yes | Tool output or fallback document cited |
| Remaining gaps | Yes | Gap list with severity |
| Next steps | Yes | Action list with owner decision flags |

---

## Section 3 — Version

| Field | Value |
|-------|-------|
| Criteria version | 1.0.0 |
| Last updated | 2026-11-20 |
| Evidence references | `HERMES_CHIEF_ARCHITECT_ROLE.md` Sections 2–6, `REALTOROS_PRINCIPLE_REGISTRY_SCHEMA.md`, `REALTOROS_PRINCIPLE_MODULE_TRACEABILITY.md`, `MODULE_REGISTER.md`, `TARGET_ARCHITECTURE.md`, `MASTER_ROADMAP.md`, `TASK_REGISTRY.md`, `~/.hermes/profiles/operator/config.yaml`, `mcp/server/main.py`, `config/mcp_tool_classification.yaml` |

---

**Confidence: VERIFIED** — Acceptance criteria derived from `HERMES_CHIEF_ARCHITECT_ROLE.md` Sections 2–6, `REALTOROS_PRINCIPLE_REGISTRY_SCHEMA.md` Section 3, `REALTOROS_PRINCIPLE_MODULE_TRACEABILITY.md`, and MCP tool inventory verification.
