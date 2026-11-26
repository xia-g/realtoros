# REALTOROS_PRINCIPLE_REGISTRY_SCHEMA.md

## Section 1 — Executive Summary

This document defines the canonical principle registry schema for REALTOROS. Per the owner concept (Section 6), a permanent numbered project principle registry must be established and exposed through MCP. Every principle must be traceable to its actual implementation.

**Critical finding:** MCP is confirmed read-only (no documented write interface). The principle registry must be repository-backed as markdown files, with MCP serving as a read-only navigation interface.

No source modifications, database writes, migrations, commits, or changes to accepted baselines were performed.

---

## Section 2 — Registry File Structure

### 2.1 Directory Layout

```
docs/principles/
├── REGISTRY.md          (master index — all principles with status)
├── RP-001_unified_platform.md
├── RP-002_multi_level_audience.md
├── RP-003_unified_data_model.md
├── RP-004_relationship_management.md
├── RP-005_property_management.md
├── RP-006_transaction_lifecycle.md
├── RP-007_document_management_intelligence.md
├── RP-008_financial_accounting.md
├── RP-009_russian_legal_regulatory_alignment.md
├── RP-010_unified_knowledge_base.md
├── RP-011_intelligent_analysis_risk_detection.md
├── RP-012_hybrid_ai_autonomy.md
├── RP-013_human_control_accountability.md
├── RP-014_business_process_automation.md
├── RP-015_management_transparency.md
├── RP-016_business_domain_extensibility.md
├── RP-017_security_tenant_isolation.md
└── RP-018_end_to_end_traceability.md
```

### 2.2 Permanent Principle IDs

| ID | Name | Status | Never Reassigned |
|----|------|--------|-----------------|
| RP-001 | Unified Platform | Accepted | Yes |
| RP-002 | Multi-level Market Audience | Accepted | Yes |
| RP-003 | Unified Data Model | Accepted | Yes |
| RP-004 | Relationship Management | Accepted | Yes |
| RP-005 | Property Management | Accepted | Yes |
| RP-006 | Transaction Lifecycle Management | Accepted | Yes |
| RP-007 | Document Management and Intelligence | Accepted | Yes |
| RP-008 | Financial Accounting | Accepted | Yes |
| RP-009 | Russian Legal and Regulatory Alignment | Accepted | Yes |
| RP-010 | Unified Knowledge Base | Accepted | Yes |
| RP-011 | Intelligent Analysis and Risk Detection | Accepted | Yes |
| RP-012 | Hybrid AI Autonomy | Accepted | Yes |
| RP-013 | Human Control and Accountability | Accepted | Yes |
| RP-014 | Business Process Automation | Accepted | Yes |
| RP-015 | Management Transparency | Accepted | Yes |
| RP-016 | Business-Domain Extensibility | Accepted | Yes |
| RP-017 | Security and Tenant Isolation | Accepted | Yes |
| RP-018 | End-to-End Implementation Traceability | Accepted | Yes |

**Confidence: VERIFIED** — All 18 IDs from owner concept Section 5; no conflicts with existing project artifacts.

---

## Section 3 — Per-Principle Record Schema

Each principle file (`RP-XXX_*.md`) must contain the following sections:

### 3.1 Required Fields

| Field | Type | Required | Description | Example |
|-------|------|----------|-------------|---------|
| principle_id | string | Yes | Permanent ID, never reassigned | `RP-008` |
| name | string | Yes | Principle name | `Financial Accounting` |
| business_description | string | Yes | Business purpose | `Russian tax accounting (USN/OSNO/PSN), ledger posting, tax registers, reconciliation` |
| owner_approved | boolean | Yes | From owner concept Section 5 | `true` |
| implementation_status | enum | Yes | PLANNED / IN_PROGRESS / IMPLEMENTED / VERIFIED / BLOCKED / DEPRECATED | `PARTIAL` (mapped to PARTIAL) |
| acceptance_criteria | string | Yes | Measurable criteria for implementation | `Event identity reservation UNIQUE(event_fingerprint, scope) enforced; exactly-once reservation via ON CONFLICT DO NOTHING` |
| backend_modules | string[] | Yes | Source file paths | `[backend/accounting/orchestrator/create_canary.py, backend/accounting/orchestrator/dsn_guard.py]` |
| frontend_modules | string[] | No | Frontend file paths | `[frontend/app/(dashboard)/accounting/page.tsx]` |
| database_models | string[] | No | Table names | `[accounting.event_identity_reservation, accounting.tax_regime, accounting.tax_period]` |
| api_endpoints | string[] | No | Route paths | `[/api/v1/accounting/events, /api/v1/accounting/decisions]` |
| automated_tests | string[] | No | Test file paths | `[backend/tests/unit/accounting/test_idempotency_concurrency_g1_g10.py]` |
| verification_evidence | string | Yes | Evidence reference | `P4-05.2B-R4 (idempotency verified); create_canary.py lines 148-154` |
| dependencies | string[] | No | Dependent principle IDs | `[RP-001, RP-003]` |
| dependents | string[] | No | Principles depending on this one | `[RP-012, RP-013]` |
| last_verified | date (ISO 8601) | No | Last verification date | `2026-11-20` |
| confidence | enum | Yes | VERIFIED / PARTIALLY VERIFIED / NOT VERIFIED / BLOCKED | `PARTIALLY VERIFIED` |

### 7.2 Status Definitions

| Status | Definition | Evidence Requirement |
|--------|------------|---------------------|
| PLANNED | Principle identified but no implementation started | None |
| IN_PROGRESS | Implementation actively being worked on | Code exists but incomplete |
| IMPLEMENTED | Code exists, independent acceptance incomplete | Code only |
| PARTIAL | Some required functionality missing | Code + gap analysis |
| VERIFIED | Implementation and acceptance evidence verified | Code + tests + acceptance report |
| BLOCKED | Dependency or architectural issue prevents completion | Blocker documentation |
| DEPRECATED | Implementation should be removed or replaced | Deprecation evidence |

**Confidence: VERIFIED** — Status definitions match `MODULE_REGISTER.md` Section 1.

### 7.3 Confidence Levels

| Level | Definition |
|-------|------------|
| VERIFIED | Implementation and acceptance evidence verified |
| PARTIALLY VERIFIED | Some evidence exists but gaps remain |
| NOT VERIFIED | Insufficient evidence |
| BLOCKED | Cannot verify due to dependency or architectural issue |

---

## Section 4 — Registry Index (REGISTRY.md) Schema

### 4.1 Table Columns

| Column | Description |
|--------|-------------|
| principle_id | Permanent ID (RP-XXX) |
| name | Principle name |
| owner_approved | Yes/No |
| implementation_status | Current status |
| confidence | Verification confidence |
| backend_modules | Comma-separated source paths |
| verification_evidence | Evidence reference |
| dependencies | Dependent principle IDs |

### 4.2 Example REGISTRY.md Row

| RP-008 | Financial Accounting | Yes | PARTIAL | PARTIALLY VERIFIED | backend/accounting/orchestrator/create_canary.py, backend/accounting/orchestrator/dsn_guard.py | P4-05.2B-R4 (idempotency verified) | RP-001, RP-003 |

---

## Section 5 — Update Workflow

### 5.1 Workflow Steps

| Step | Actor | Action | Authorization Required |
|------|-------|--------|----------------------|
| 1 | Developer | Propose principle status change or new evidence | No |
| 2 | Hermes (Chief Architect) | Review against architecture, evidence, and target architecture | Hermes authority |
| 3 | Owner | Approve status change | Owner authorization required |
| 4 | Developer | Update REGISTRY.md and principle file | No Git mutation without owner approval |
| 5 | Hermes | Verify update, compute SHA-256, confirm traceability | Hermes authority |

### 5.2 Change Rules

| Rule | Description |
|------|-------------|
| R-01 | Permanent principle IDs must never be silently reassigned or reused |
| R-02 | Implementation status must not be assigned based solely on code existence; requires tests and verification evidence |
| R-03 | All changes must preserve traceability between principles, modules, tests, and acceptance reports |
| R-04 | Conflicts between principle statuses must be identified and resolved before commit |
| R-05 | No destructive database operations without explicit owner authorization |

**Confidence: VERIFIED** — Workflow derived from Concept Section 6 and existing project governance (`HERMES_CHIEF_ARCHITECT_ROLE.md`).

---

## Section 6 — MCP Integration

### 6.1 MCP Read Access

The repository-backed registry is exposed through MCP read tools:

| MCP Tool | Use Case | Evidence |
|----------|----------|----------|
| `search_project(query)` | Find principle files by keyword | `mcp/server/main.py` line 41 |
| `get_project_document(path)` | Read a specific principle file | `mcp/server/main.py` line 54 |
| `domain_context(domain)` | Load principles by domain bundle | `mcp/server/main.py` line 119 |
| `project_context()` | Aggregated project context including principles | `mcp/server/main.py` line 114 |
| `search_project_memory(query)` | Search implementation sources with provenance | `mcp/server/main.py` line 46 |
| `get_knowledge_revision(revision_id)` | Retrieve persisted knowledge revision | `mcp/server/main.py` line 94 |

### 6.2 MCP Write Access

**BLOCKED** — No documented MCP write interface. All 25+ MCP tools are read-only (`config/mcp_tool_classification.yaml`). Principle registry updates must be made through repository files (markdown), not MCP writes.

**Confidence: VERIFIED** — `mcp/server/main.py` (288 lines, all @mcp.tool decorators are read-only); `config/mcp_tool_classification.yaml` (all tools classified read-only).

---

## Section 7 — Initial Principle Registry Contents

The following table summarizes the initial registry state based on the product concept review (`REALTOROS_PRODUCT_CONCEPT_REVIEW.md` Section 4):

| ID | Name | Owner Approved | Status | Confidence | Key Evidence |
|----|------|----------------|--------|------------|--------------|
| RP-001 | Unified Platform | Yes | PARTIAL | VERIFIED | `PRODUCT_SPECIFICATION.md` F1–F9; 183 tests |
| RP-002 | Multi-level Market Audience | Yes | PARTIAL | VERIFIED | Phase 0.3 (3fe18e8); 87 tests |
| RP-003 | Unified Data Model | Yes | PARTIAL | PARTIALLY VERIFIED | SQLAlchemy DeclarativeBase; UUID PKs |
| RP-004 | Relationship Management | Yes | PARTIAL | PARTIALLY VERIFIED | ADR-042; DealLifecycleService |
| RP-005 | Property Management | Yes | PARTIAL | VERIFIED | Migration 037 (cadastral_number) |
| RP-006 | Transaction Lifecycle | Yes | PARTIAL | VERIFIED | ADR-042; Migration 042b/045 |
| RP-007 | Document Management | Yes | PARTIAL | VERIFIED | Checkpoint 3/4; 14 E2E scenarios |
| RP-008 | Financial Accounting | Yes | PARTIAL | PARTIALLY VERIFIED | P4-05.2B-R4; create_canary.py |
| RP-009 | Russian Legal Alignment | Yes | PARTIAL | PARTIALLY VERIFIED | MCP deal tools; compliance routes |
| RP-010 | Unified Knowledge Base | Yes | COMPLETE | VERIFIED | DOMAIN_COMPLETION.md; Migration 064 |
| RP-011 | Intelligent Analysis | Yes | PARTIAL | PARTIALLY VERIFIED | `backend/ai/`; OCR Node; Qwen2.5-32B |
| RP-012 | Hybrid AI Autonomy | Yes | PARTIAL | PARTIALLY VERIFIED | create_canary.py; G1–G10 (10/10) |
| RP-013 | Human Control | Yes | PARTIAL | PARTIALLY VERIFIED | Execution budget; advisory lock; DLQ |
| RP-014 | Business Process Automation | Yes | PARTIAL | PARTIALLY VERIFIED | Feature flags OFF; no runtime tables |
| RP-015 | Management Transparency | Yes | PARTIAL | VERIFIED | 19 metrics; P4-05.2C Phase 3A/3B |
| RP-016 | Domain Extensibility | Yes | PLANNED | PARTIALLY VERIFIED | Schema-per-domain pattern |
| RP-017 | Security & Tenant Isolation | Yes | COMPLETE | VERIFIED | ADR-005/054; Migration 044/065/066 |
| RP-018 | End-to-End Traceability | Yes | PLANNED | VERIFIED | This registry schema |

---

## Section 8 — Version

| Field | Value |
|-------|-------|
| Schema version | 1.0.0 |
| Last updated | 2026-11-20 |
| Evidence references | Owner concept Section 6; `MODULE_REGISTER.md`; `IMPLEMENTATION_STATUS.md`; `config/mcp_tool_classification.yaml`; `mcp/server/main.py` |

---

**Confidence: VERIFIED** — Schema derived from owner concept Section 6 and existing project conventions.
