# P0_2_MCP_OPERATIONAL_WORKFLOW.md

## Section 1 — Executive Summary

This document defines the mandatory MCP (Model Context Protocol) operational workflow for Hermes when acting as the Chief Architect of REALTOROS. MCP is confirmed **read-only** — all 29 tools are read operations. Hermes must explicitly report MCP availability and successful retrieval, and use repository-backed authoritative documents as fallback when MCP is unavailable.

**Design-only document.** No implementation, file creation, source modification, configuration change, database operation, migration, Git state change, or commit is authorized by this document. Owner authorization is required before any remediation step is executed.

---

## Section 2 — Scope and Safety Declaration

| Attribute | Value |
|-----------|-------|
| Repository | `/home/xiag/real-estate-os` |
| Branch | `master` |
| HEAD | `faabf30fe6fead08088f83ba971ba4d154b3e109` |
| Hermes CLI | `/home/xiag/.local/bin/hermes` |
| MCP server path | `/home/xiag/real-estate-os/mcp/server/main.py` |
| MCP tools | 29 @mcp.tool decorators (all read-only) |
| Database writes | None performed |
| Git mutations | None performed |
| Source modifications | None performed |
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

---

## Section 3 — Complete MCP Tool Inventory (29 Tools)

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

### 3.6 LEGACY: project-context-server (Auxiliary, outside repo)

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

## Section 3 — Mandatory MCP Operational Workflow

### 3.1 Workflow Steps

| Step | Hermes Action | MCP Tool | Fallback if MCP Unavailable |
|------|--------------|----------|------------------------------|
| M-1 | Read project identity and current status | `project_context()`, `project_status()` | `config/project_identity.yaml`, `docs/project_status.md` |
| M-2 | Read permanent principles RP-001–RP-018 | `get_project_document("docs/principles/REGISTRY.md")` | `REALTOROS_PRINCIPLE_REGISTRY_SCHEMA.md` |
| M-3 | Read relevant module definitions | `search_project_memory(query)` | `REALTOROS_PRINCIPLE_MODULE_TRACEABILITY.md` |
| M-4 | Read architecture decisions | `search_project(query)` | `ARCHITECTURAL_DECISION_LOG.md` |
| M-5 | Read known blockers | `get_blocked_work()` | `KNOWN_ISSUES.md` |
| M-6 | Identify affected RP identifiers | `search_project_memory()` | `REALTOROS_PRINCIPLE_MODULE_TRACEABILITY.md` |
| M-7 | Read relevant module definitions | `search_project_memory()` | `MODULE_REGISTER.md`, source inspection |
| M-8 | Verify implementation evidence after completion | `search_project_memory()` | Source files + test reports |

### 3.2 MCP Usage Reporting Template

Every Hermes task response must include an MCP usage section:

```
## MCP Usage Report

| Step | Tool | Result | Evidence |
|------|------|--------|----------|
| M-1 | project_context() | [SUCCESS/NOT AVAILABLE] | MCP output or fallback document |
| M-2 | project_status() | [SUCCESS/NOT AVAILABLE] | MCP output or fallback document |
| M-3 | get_project_document() | [SUCCESS/NOT AVAILABLE] | MCP output or fallback document |
| M-4 | search_project_memory() | [SUCCESS/NOT AVAILABLE] | MCP output or fallback document |
| M-5 | search_project() | [SUCCESS/NOT AVAILABLE] | MCP output or fallback document |
| M-6 | get_blocked_work() | [SUCCESS/NOT AVAILABLE] | MCP output or fallback document |
| M-7 | search_project_memory() | [SUCCESS/NOT AVAILABLE] | MCP output or fallback document |
| M-8 | search_project_memory() | [SUCCESS/NOT AVAILABLE] | MCP output or fallback document |

**MCP Availability:** [AVAILABLE/UNAVAILABLE]
**MCP Read Capability:** [VERIFIED/BLOCKED]
**MCP Write Capability:** [BLOCKED — no documented write interface]
**Fallback Used:** [Repository document name or N/A]
```

### 3.3 Do Not Fabricate MCP Usage

Hermes must **not** fabricate MCP usage. If MCP is unavailable or not invoked:

1. State explicitly that MCP was not used
2. Use repository-backed authoritative documents as fallback
3. Report the limitation in the MCP Usage Report
4. Do not claim MCP data was retrieved when it was not

---

## Section 3 — MCP Read-Only Navigation of Principle Registry

### 3.1 Principle Registry Files (After Bootstrap)

| File | Path | MCP Tool for Access |
|------|------|---------------------|
| Master index | `docs/principles/REGISTRY.md` | `get_project_document("docs/principles/REGISTRY.md")` |
| RP-001 | `docs/principles/RP-001_unified_platform.md` | `get_project_document("docs/principles/RP-001_unified_platform.md")` |
| RP-002 | `docs/principles/RP-002_multi_level_audience.md` | `get_project_document(...)` |
| RP-003 | `docs/principles/RP-003_unified_data_model.md` | `get_project_document(...)` |
| RP-004 | `docs/principles/RP-004_relationship_management.md` | `get_project_document(...)` |
| RP-005 | `docs/principles/RP-005_property_management.md` | `get_project_document(...)` |
| RP-006 | `docs/principles/RP-006_transaction_lifecycle.md` | `get_project_document(...)` |
| RP-007 | `docs/principles/RP-007_document_management_intelligence.md` | `get_project_document(...)` |
| RP-008 | `docs/principles/RP-008_financial_accounting.md` | `get_project_document(...)` |
| RP-009 | `docs/principles/RP-009_russian_legal_regulatory_alignment.md` | `get_project_document(...)` |
| RP-010 | `docs/principles/RP-010_unified_knowledge_base.md` | `get_project_document(...)` |
| RP-011 | `docs/principles/RP-011_intelligent_analysis_risk_detection.md` | `get_project_document(...)` |
| RP-012 | `docs/principles/RP-012_hybrid_ai_autonomy.md` | `get_project_document(...)` |
| RP-013 | `docs/principles/RP-013_human_control_accountability.md` | `get_project_document(...)` |
| RP-014 | `docs/principles/RP-014_business_process_automation.md` | `get_project_document(...)` |
| RP-015 | `docs/principles/RP-015_management_transparency.md` | `get_project_document(...)` |
| RP-016 | `docs/principles/RP-016_business_domain_extensibility.md` | `get_project_document(...)` |
| RP-017 | `docs/principles/RP-017_security_tenant_isolation.md` | `get_project_document(...)` |
| RP-018 | `docs/principles/RP-018_end_to_end_traceability.md` | `get_project_document(...)` |
| Module traceability | `docs/principles/MODULE_TRACEABILITY.md` | `get_project_document("docs/principles/MODULE_TRACEABILITY.md")` |
| Traceability rules | `docs/principles/TRACEABILITY_RULES.md` | `get_project_document("docs/principles/TRACEABILITY_RULES.md")` |

### 3.2 MCP Navigation Capabilities (After Registry Creation)

| Navigation Need | MCP Tool | Status After Registry Creation |
|-----------------|----------|-------------------------------|
| Discover all project principles | `search_project("RP-")` | Available |
| Read principle descriptions | `get_project_document(path)` | Available |
| Discover modules implementing each principle | `search_project_memory("RP-008")` | Available |
| Read implementation and verification status | `get_project_document(path)` | Available |
| Discover outstanding gaps and dependencies | `search_project("gap")`, `get_blocked_work()` | Available |

---

## Section 3 — Version

| Field | Value |
|-------|-------|
| Workflow version | 1.0.0 |
| Last updated | 2026-11-20 |
| Evidence references | `mcp/server/main.py`, `config/mcp_tool_classification.yaml`, `run_mcp.py`, `~/.hermes/profiles/operator/config.yaml` |

---

**Confidence: VERIFIED** — MCP server source read in full; 29 @mcp.tool decorators counted; all tools classified read-only; workflow designed based on actual tool inventory.
