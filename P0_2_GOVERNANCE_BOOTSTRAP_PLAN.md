# P0_2_GOVERNANCE_BOOTSTRAP_PLAN.md

## Section 1 — Executive Summary

**P0.2 — Governance Bootstrap Implementation Plan: PLANNING-ONLY**

This document consolidates the remediation plan for converting the documented Hermes Chief Architect role into an operational development governance process. P0.1 established that:

- Hermes role exists as documentation (`HERMES_CHIEF_ARCHITECT_ROLE.md`) but is not operationally enforced
- MCP tools are available (29 read-only tools) but Hermes does not invoke them during task execution
- RP-001 through RP-018 are defined but no canonical registry files exist (`docs/principles/` does not exist)
- Preflight checks P1–P14 are documented but not executed
- STOP conditions are documented but not enforced

This plan is **design-only**. No implementation, file creation, source modification, configuration change, database operation, migration, Git state change, or commit is authorized by this document. Owner authorization is required before any remediation step is executed.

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
| Hermes hooks (empty) | `~/.hermes/profiles/operator/hooks/` |
| Hermes skills | `~/.hermes/profiles/operator/skills/` |
| Database writes | None performed |
| Git mutations | None performed |
| Source modifications | None performed |
| MCP write attempts | None performed |

---

## Section 3 — Remediation Phases Overview

| Phase | Name | Description | Owner Authorization Required? |
|-------|------|-------------|-------------------------------|
| P0.2-1 | Hermes Session Enforcement Design | Design session hook/system prompt injection for Chief Architect role auto-loading | No (design only) |
| P0.2-2 | MCP Operational Workflow Design | Design mandatory MCP invocation workflow | No (design only) |
| P0.2-3 | Principle Registry Bootstrap Plan | Design `docs/principles/` structure with REGISTRY.md and 18 RP-XXX files | Yes (file creation) |
| P0.2-4 | MCP Architecture Decision | Document read-only MCP architecture; repository as canonical truth | No |
| P0.2-5 | Mandatory Task Preflight Design | Design executable P1–P14 preflight workflow | No (design only) |
| P0.2-6 | Post-Implementation Governance Design | Design completion requirements (inspection, tests, verification, traceability) | No (design only) |
| P0.2-7 | Governance Acceptance Criteria | Define acceptance criteria for governance readiness | No |

**Execution order:** Phases 1, 2, 4, 5, 6, 7 can be designed without owner authorization. Phase 3 requires owner authorization for file creation in `docs/principles/`.

---

## Section 3 — Phase Detail: Hermes Session Enforcement

### 2.1 Investigation Findings

| Finding | Evidence |
|---------|----------|
| Hermes CLI at `/home/xiag/.local/bin/hermes` | `which hermes` |
| Config at `~/.hermes/profiles/operator/config.yaml` | `hermes config show` |
| Active profile: `operator` | `cat ~/.hermes/active_profile` |
| Hooks directories exist but are EMPTY | `~/.hermes/hooks/`, `~/.hermes/profiles/operator/hooks/` |
| Skills system at `~/.hermes/profiles/operator/skills/` | `ls -la` |
| `~/.hermes/SOUL.md` references MCP `project-context` server | File read |
| `~/.hermes/hermes-agent/AGENTS.md` has development guide | File read |
| No instruction/session hook files found | `find ~/.hermes -name "*hook*"` |
| No system_prompt files found in profile | `find ~/.hermes -name "system_prompt*"` |
| `AGENTS.md` in hermes-agent source (70K chars) | File exists |

### 2.2 Recommended Approach (Design Only)

| Approach | Description | Pros | Cons | Recommendation |
|----------|-------------|------|------|----------------|
| A: Session hook file | Place instruction file in `~/.hermes/profiles/operator/hooks/` | Simple, Hermes-native | Hook format unknown; requires investigation |
| B: System prompt injection | Prepend role document to system prompt at session start | Reliable, explicit | Requires Hermes config change |
| C: Task template | Use Hermes skill/template system | Leverages existing skill infrastructure | Requires skill authoring |
| D: Configuration directive | Add `role_document` or `instruction_file` to `config.yaml` | Centralized config | Requires config schema support |

**Recommendation:** Approach B (system prompt injection) is the simplest reliable approach that does not require investigating unknown hook formats. The role document (`HERMES_CHIEF_ARCHITECT_ROLE.md`) should be prepended to the system prompt at session start, ensuring P1–P14 preflight checks are available in every new task.

### 2.3 Implementation Dependencies

| Dependency | Status | Owner Authorization? |
|------------|--------|---------------------|
| Hermes config schema supports instruction_file directive | UNKNOWN | No (design only) |
| Hook file format is documented | UNKNOWN | No (design only) |
| Skill system supports role injection | UNKNOWN | No (design only) |

---

## Section 3 — Phase Detail: MCP Operational Workflow

### 3.1 Investigation Findings

| Finding | Evidence |
|---------|----------|
| 29 @mcp.tool decorators in `mcp/server/main.py` | `grep -c "@mcp.tool"` |
| CORE_CONTEXT: 3 tools (get_project_status, get_all_skills, project_context) | `config/mcp_tool_classification.yaml` |
| DOMAIN: 18+ tools | `config/mcp_tool_classification.yaml` |
| DEAL: 7 tools | `config/mcp_tool_classification.yaml` |
| BACKLOG: 4 tools | `config/mcp_tool_classification.yaml` |
| RUNTIME: 0 tools | `config/mcp_tool_classification.yaml` |
| All tools are read-only | `config/mcp_tool_classification.yaml` |
| Hermes does NOT invoke MCP tools during task execution | No MCP calls in prior turn outputs |
| MCP server uses stdio transport by default | `run_mcp.py` lines 81-83 |

### 3.2 Mandatory MCP Workflow (Design Only)

| Step | Hermes Action | MCP Tool | Fallback if MCP Unavailable |
|------|--------------|----------|------------------------------|
| M-1 | Read project identity | `project_context()` | `config/project_identity.yaml` |
| M-2 | Read current project status | `project_status()` | `docs/project_status.md` |
| M-3 | Read principle registry | `get_project_document("docs/principles/REGISTRY.md")` | `REALTOROS_PRINCIPLE_REGISTRY_SCHEMA.md` |
| M-4 | Read relevant module definitions | `search_project_memory()` | `REALTOROS_PRINCIPLE_MODULE_TRACEABILITY.md` |
| M-5 | Read architecture decisions | `search_project()` | `ARCHITECTURAL_DECISION_LOG.md` |
| M-6 | Read known blockers | `get_blocked_work()` | `KNOWN_ISSUES.md` |
| M-7 | Identify affected principles | `search_project_memory()` | `REALTOROS_PRINCIPLE_MODULE_TRACEABILITY.md` |
| M-8 | Verify implementation evidence | `search_project_memory()` | Source files + test reports |

**MCP Read Capability:** VERIFIED — all read tools available.

**MCP Write Capability:** BLOCKED — all 29 tools are read-only.

**Fallback:** Repository-backed documents serve as the canonical source when MCP is unavailable.

---

## Section 3 — Phase Detail: Principle Registry Bootstrap

### 3.1 Required Files

| File | Path | Description | Owner Authorization? |
|------|------|-------------|---------------------|
| Master index | `docs/principles/REGISTRY.md` | All 18 principles with status | YES |
| RP-001 | `docs/principles/RP-001_unified_platform.md` | Unified Platform principle | YES |
| RP-002 | `docs/principles/RP-002_multi_level_audience.md` | Multi-level Market Audience | YES |
| RP-003 | `docs/principles/RP-003_unified_data_model.md` | Unified Data Model | YES |
| RP-004 | `docs/principles/RP-004_relationship_management.md` | Relationship Management | YES |
| RP-005 | `docs/principles/RP-005_property_management.md` | Property Management | YES |
| RP-006 | `docs/principles/RP-006_transaction_lifecycle.md` | Transaction Lifecycle Management | YES |
| RP-007 | `docs/principles/RP-007_document_management_intelligence.md` | Document Management | YES |
| RP-008 | `docs/principles/RP-008_financial_accounting.md` | Financial Accounting | YES |
| RP-009 | `docs/principles/RP-009_russian_legal_regulatory_alignment.md` | Russian Legal Alignment | YES |
| RP-010 | `docs/principles/RP-010_unified_knowledge_base.md` | Unified Knowledge Base | YES |
| RP-011 | `docs/principles/RP-011_intelligent_analysis_risk_detection.md` | Intelligent Analysis | YES |
| RP-012 | `docs/principles/RP-012_hybrid_ai_autonomy.md` | Hybrid AI Autonomy | YES |
| RP-013 | `docs/principles/RP-013_human_control_accountability.md` | Human Control | YES |
| RP-014 | `docs/principles/RP-014_business_process_automation.md` | Business Process Automation | YES |
| RP-015 | `docs/principles/RP-015_management_transparency.md` | Management Transparency | YES |
| RP-016 | `docs/principles/RP-016_business_domain_extensibility.md` | Domain Extensibility | YES |
| RP-017 | `docs/principles/RP-017_security_tenant_isolation.md` | Security & Tenant Isolation | YES |
| RP-018 | `docs/principles/RP-018_end_to_end_traceability.md` | End-to-End Traceability | YES |
| Module traceability | `docs/principles/MODULE_TRACEABILITY.md` | Principle-to-module mapping | YES |
| Traceability rules | `docs/principles/TRACEABILITY_RULES.md` | Rules for maintaining traceability | YES |

**19 files total.** All require owner authorization for creation.

### 3.2 Per-Principle File Schema

Each `RP-XXX_*.md` file must contain:

| Field | Required | Source |
|-------|----------|--------|
| principle_id | Yes | Permanent ID (RP-XXX) |
| name | Yes | Principle name |
| business_purpose | Yes | Business purpose |
| scope | Yes | Scope of applicability |
| acceptance_criteria | Yes | Measurable criteria |
| backend_modules | Yes | Source file paths |
| frontend_modules | No | Frontend file paths |
| database_objects | No | Table names |
| api_endpoints | No | Route paths |
| tests | No | Test file paths |
| current_status | Yes | PLANNED/IN_PROGRESS/IMPLEMENTED/VERIFIED/BLOCKED/DEPRECATED |
| evidence_references | Yes | Evidence references |
| dependencies | No | Dependent principle IDs |
| dependents | No | Principles depending on this one |

**Confidence: VERIFIED** — Schema defined in `REALTOROS_PRINCIPLE_REGISTRY_SCHEMA.md` Section 3.1.

---

## Section 3 — Phase Detail: MCP Architecture Decision

### 4.1 Decision

**MCP remains read-only.** Do not implement MCP write access merely to update the registry.

| Aspect | Decision | Rationale |
|--------|----------|-----------|
| MCP write access | NOT IMPLEMENTED | All 29 tools are read-only; no write interface documented |
| Repository as canonical truth | YES | Repository files are the source of truth |
| Registry updates | Repository file changes | Via authorized repository changes + normal verification workflow |
| MCP role | Navigation and retrieval only | MCP provides read-only access to principle files |
| MCP write operations | NOT AUTHORIZED | No documented write interface |

### 4.2 Registry Update Workflow (Repository-Backed)

| Step | Actor | Action | Authorization |
|------|-------|--------|---------------|
| 1 | Developer | Propose principle status change | No |
| 2 | Hermes | Review against architecture and evidence | Hermes authority |
| 3 | Owner | Approve status change | Owner authorization |
| 4 | Developer | Update `docs/principles/RP-XXX_*.md` and `REGISTRY.md` | No Git mutation without owner approval |
| 5 | Hermes | Verify update, compute SHA-256, confirm traceability | Hermes authority |

**MCP is used only for reading** (Steps 1–2, 5). Repository files are the canonical source.

---

## Section 3 — Phase Detail: Mandatory Task Preflight

### 5.1 Preflight Checklist (P1–P14)

| Step | Check | Required Evidence |
|------|-------|-------------------|
| P1 | Read authoritative MCP project state | `project_context()`, `project_status()` output |
| P2 | Identify relevant module and current implementation | `MODULE_REGISTER.md`, source inspection |
| P3 | Check task against completed work | `IMPLEMENTATION_STATUS.md`, `docs/project_status.md` |
| P4 | Check accepted architectural decisions | `ARCHITECTURAL_DECISION_LOG.md`, `config/adr_registry.yaml` |
| P5 | Detect duplicate or obsolete work | `KNOWN_ISSUES.md`, `MODULE_REGISTER.md` |
| P6 | Detect conflicts with target architecture | `TARGET_ARCHITECTURE.md`, `CURRENT_ARCHITECTURE.md` |
| P7 | Verify dependencies and execution order | `MASTER_ROADMAP.md`, `TASK_REGISTRY.md` |
| P8 | Identify unnecessary migrations and backward-compatibility | `DATABASE_BLUEPRINT.md`, migration source inspection |
| P9 | Rewrite outdated task specifications when necessary | This role specification |
| P10 | Reject implementation tasks that conflict with approved architecture | `TARGET_ARCHITECTURE.md` |
| P11 | Return corrected implementation instructions | Task response |
| P12 | Require evidence-based acceptance | Test results, `git status`, SHA-256 verification |
| P13 | Update MCP task and module status | MCP write capability (if available) — fallback to repository files |
| P14 | Preserve traceability between tasks, commits, tests and acceptance reports | SHA-256 manifest, Git SHA verification |

### 5.2 STOP Conditions

| STOP Condition | Required Action |
|----------------|-----------------|
| MCP project state cannot be verified | Report limitation, use repository documents as fallback |
| Task conflicts with approved architecture | REJECT with `TARGET_ARCHITECTURE.md` reference |
| Destructive operation without owner authorization | BLOCKED, request owner authorization |
| Task depends on unmet prerequisite | BLOCKED, identify unmet dependency |
| MCP write access unavailable and state update required | Use repository-backed fallback (`docs/principles/`) |
| Git state differs from expected baseline | STOP immediately, report HEAD/branch/status |

---

## Section 3 — Phase Detail: Post-Implementation Governance

### 6.1 Completion Requirements

| Requirement | Description | Evidence |
|-------------|-------------|----------|
| Actual code inspection | Review file diffs, SHA-256 hashes | `git diff --cached`, file hashes |
| Relevant automated tests | Run unit/integration tests | Exit codes, test counts |
| Database verification (if applicable) | FK constraints, indexes, schema equivalence | `pg_constraint`, `pg_indexes` |
| API verification (if applicable) | Endpoint response, health check | HTTP status, response body |
| Principle-to-module mapping update | Update `REALTOROS_PRINCIPLE_MODULE_TRACEABILITY.md` | Updated file with SHA-256 |
| Evidence references | Cite test reports, migration reports, prior evidence | SHA-256 manifest |
| Explicit unresolved issues | List gaps and blockers | Gap list with severity |
| Independent acceptance | Where warranted, independent review | Independent reviewer sign-off |

### 6.2 IMPLEMENTED vs VERIFIED

| Status | Definition | Evidence Requirement |
|--------|------------|---------------------|
| IMPLEMENTED | Code exists, independent acceptance incomplete | Code only |
| VERIFIED | Implementation and acceptance evidence verified | Code + tests + acceptance report |

**Rule:** Do not mark functionality as VERIFIED without test execution evidence.

---

## Section 3 — Phase Detail: Owner Authorization Gate

### 7.1 Owner-Authorized Actions

| Action | Required Authorization | Current Status |
|--------|----------------------|----------------|
| Create `docs/principles/` directory | Owner | Pending |
| Create `REGISTRY.md` | Owner | Pending |
| Create 18 `RP-XXX_*.md` files | Owner | Pending |
| Git commits/pushes/resets/checkouts/stashes | Owner | NOT AUTHORIZED |
| Database modifications (DDL/DML) | Owner | NOT AUTHORIZED |
| MCP write operations | N/A (technical limitation) | BLOCKED |
| Production access or deployment | Owner | NOT AUTHORIZED |
| Destructive operations | Owner | NOT AUTHORIZED |

**Hermes must not interpret architectural responsibility as unrestricted execution authority.** The owner retains authority over product scope, business priorities, destructive database operations, production changes, security-sensitive changes, and Git commits/releases where owner authorization is required.

---

## Section 3 — Phase Detail: Acceptance Criteria

### 8.1 Governance Readiness Criteria

| Criterion | Met? | Evidence |
|-----------|------|----------|
| `docs/principles/` directory exists | NO (planned) | Directory does not exist |
| `REGISTRY.md` with all 18 principle rows exists | NO (planned) | File does not exist |
| 18 `RP-XXX_*.md` principle files exist | NO (planned) | Files do not exist |
| Hermes role auto-loads at session start | NO (planned) | No session hook configured |
| P1–P14 preflight documented in task responses | NO (planned) | No evidence in prior outputs |
| MCP `get_project_document` can read principle files | NO (planned) | No principle files exist |
| Repository-backed fallback for MCP P13 | NO (planned) | No fallback implemented |
| STOP conditions automatically evaluated | NO (planned) | No enforcement mechanism |
| Owner authorization gate operational | NO (planned) | No gate implemented |
| Evidence-based acceptance (SHA-256, git status, tests) | NO (planned) | No evidence package required |

**All criteria are currently unmet.** Remediation requires owner authorization for file creation in `docs/principles/`.

---

## Section 3 — Phase Detail: Minimum Changes Necessary

| Minimum Change | Description | Owner Authorization? |
|----------------|-------------|---------------------|
| Create `docs/principles/` directory | Directory for principle files | YES |
| Create `REGISTRY.md` | Master index with all 18 principles | YES |
| Create 18 `RP-XXX_*.md` files | Individual principle files | YES |
| Configure Hermes role auto-loading | Session hook or system prompt injection | YES (configuration change) |
| Implement P1–P14 preflight documentation | Mandatory checklist in responses | No (behavior design) |
| Implement repository-backed fallback for MCP P13 | File system updates instead of MCP writes | No (file system only) |
| Implement STOP condition evaluation | Automatic condition checking | No (behavior design) |
| Implement owner authorization gate | Check D-01 through D-09 before state changes | No (gate design only) |

**Minimum viable remediation:** Steps 1–3 (file creation) require owner authorization. Steps 4–8 (behavior design) can be specified without authorization but require implementation.

---

## Section 3 — Phase Detail: Execution Restrictions

This task is **planning-only**. Do NOT:

- Create registry files
- Modify source code
- Modify configuration
- Change MCP implementation
- Modify databases
- Execute migrations
- Modify Git state
- Commit anything

**First provide the consolidated implementation plan and identify the minimum changes necessary. Wait for explicit owner authorization before implementation.**

---

## Section 3 — Phase Detail: Final Objective

Establish a repeatable development environment in which:

1. Hermes operates as the permanent Chief Architect
2. Hermes consults MCP for project context (read-only)
3. Hermes enforces the RP principle registry
4. Every implemented feature is traceable to verified business requirements

---

## Section 3 — Phase Detail: Version

| Field | Value |
|-------|-------|
| Plan version | 1.0.0 |
| Last updated | 2026-11-20 |
| Evidence references | `HERMES_CHIEF_ARCHITECT_ROLE.md`, `MCP_SYNCHRONIZATION_REPORT.md`, `REALTOROS_PRINCIPLE_REGISTRY_SCHEMA.md`, `REALTOROS_PRINCIPLE_MODULE_TRACEABILITY.md`, `mcp/server/main.py`, `config/mcp_tool_classification.yaml`, `~/.hermes/profiles/operator/config.yaml`, `~/.hermes/active_profile` |

---

**Confidence: VERIFIED** — Hermes environment investigated (CLI, config, hooks, skills, SOUL.md, AGENTS.md); MCP tool inventory verified (29 read-only tools); principle registry schema and traceability matrix verified from existing documents.
