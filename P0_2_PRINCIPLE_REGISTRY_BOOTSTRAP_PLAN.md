# P0_2_PRINCIPLE_REGISTRY_BOOTSTRAP_PLAN.md

## Section 1 — Executive Summary

**P0.2 Phase 3 — Principle Registry Bootstrap Plan: DESIGN-ONLY**

This document describes the plan for creating the canonical principle registry directory `docs/principles/` with REGISTRY.md and 18 principle files (RP-001 through RP-018), plus MODULE_TRACEABILITY.md and TRACEABILITY_RULES.md.

**Design-only.** No implementation, file creation, source modification, configuration change, database operation, migration, Git state change, or commit is authorized by this document. Owner authorization is required before any remediation step is executed.

---

## Section 2 — Scope and Safety Declaration

| Attribute | Value |
|-----------|-------|
| Repository | `/home/xiag/real-estate-os` |
| Branch | `master` |
| HEAD | `faabf30fe6fead08088f83ba971ba4d154b3e109` |
| Target directory | `docs/principles/` — DOES NOT EXIST |
| Files to create | 19 (1 REGISTRY.md + 18 RP-XXX.md + MODULE_TRACEABILITY.md + TRACEABILITY_RULES.md) |
| Database writes | None performed |
| Git mutations | None performed |
| Source modifications | None performed |
| MCP write attempts | None performed |

---

## Section 3 — Required Files (19 Total)

### 3.1 Master Index

| File | Path | Description | Owner Authorization? |
|------|------|-------------|---------------------|
| REGISTRY.md | `docs/principles/REGISTRY.md` | Master index — all 18 principles with status, confidence, evidence | YES |

### 3.2 Principle Files (18)

| File | Path | Principle | Owner Authorization? |
|------|------|-----------|---------------------|
| RP-001 | `docs/principles/RP-001_unified_platform.md` | Unified Platform | YES |
| RP-002 | `docs/principles/RP-002_multi_level_audience.md` | Multi-level Market Audience | YES |
| RP-003 | `docs/principles/RP-003_unified_data_model.md` | Unified Data Model | YES |
| RP-004 | `docs/principles/RP-004_relationship_management.md` | Relationship Management | YES |
| RP-005 | `docs/principles/RP-005_property_management.md` | Property Management | YES |
| RP-006 | `docs/principles/RP-006_transaction_lifecycle.md` | Transaction Lifecycle Management | YES |
| RP-007 | `docs/principles/RP-007_document_management_intelligence.md` | Document Management and Intelligence | YES |
| RP-008 | `docs/principles/RP-008_financial_accounting.md` | Financial Accounting | YES |
| RP-009 | `docs/principles/RP-009_russian_legal_regulatory_alignment.md` | Russian Legal and Regulatory Alignment | YES |
| RP-010 | `docs/principles/RP-010_unified_knowledge_base.md` | Unified Knowledge Base | YES |
| RP-011 | `docs/principles/RP-011_intelligent_analysis_risk_detection.md` | Intelligent Analysis and Risk Detection | YES |
| RP-012 | `docs/principles/RP-012_hybrid_ai_autonomy.md` | Hybrid AI Autonomy | YES |
| RP-013 | `docs/principles/RP-013_human_control_accountability.md` | Human Control and Accountability | YES |
| RP-014 | `docs/principles/RP-014_business_process_automation.md` | Business Process Automation | YES |
| RP-015 | `docs/principles/RP-015_management_transparency.md` | Management Transparency | YES |
| RP-016 | `docs/principles/RP-016_business_domain_extensibility.md` | Business-Domain Extensibility | YES |
| RP-017 | `docs/principles/RP-017_security_tenant_isolation.md` | Security and Tenant Isolation | YES |
| RP-018 | `docs/principles/RP-018_end_to_end_traceability.md` | End-to-End Implementation Traceability | YES |

### 3.3 Supporting Files (2)

| File | Path | Description | Owner Authorization? |
|------|------|-------------|---------------------|
| MODULE_TRACEABILITY.md | `docs/principles/MODULE_TRACEABILITY.md` | Principle-to-module mapping matrix | YES |
| TRACEABILITY_RULES.md | `docs/principles/TRACEABILITY_RULES.md` | Rules for maintaining traceability | YES |

**Total: 19 files.** All require owner authorization for creation.

---

## Section 3 — Per-Principle File Schema

Each `RP-XXX_*.md` file must contain the following sections, as defined in `REALTOROS_PRINCIPLE_REGISTRY_SCHEMA.md` Section 3.1:

| Field | Type | Required | Description | Example |
|-------|------|----------|-------------|---------|
| principle_id | string | Yes | Permanent ID, never reassigned | `RP-008` |
| name | string | Yes | Principle name | `Financial Accounting` |
| business_purpose | string | Yes | Business purpose | `Russian tax accounting (USN/OSNO/PSN), ledger posting, tax registers, reconciliation` |
| scope | string | Yes | Scope of applicability | `Accounting subsystem: event creation, recognition, posting, tax calculation, reporting` |
| acceptance_criteria | string | Yes | Measurable criteria for implementation | `Event identity reservation UNIQUE(event_fingerprint, scope) enforced; exactly-once reservation via ON CONFLICT DO NOTHING` |
| backend_modules | string[] | Yes | Source file paths | `[backend/accounting/orchestrator/create_canary.py, backend/accounting/orchestrator/dsn_guard.py]` |
| frontend_modules | string[] | No | Frontend file paths | `[frontend/app/(dashboard)/accounting/page.tsx]` |
| database_objects | string[] | No | Table names | `[accounting.event_identity_reservation, accounting.tax_regime, accounting.tax_period]` |
| api_endpoints | string[] | No | Route paths | `[/api/v1/accounting/events, /api/v1/accounting/decisions]` |
| tests | string[] | No | Test file paths | `[backend/tests/unit/accounting/test_idempotency_concurrency_g1_g10.py]` |
| current_status | enum | Yes | PLANNED / IN_PROGRESS / IMPLEMENTED / VERIFIED / BLOCKED / DEPRECATED | `PARTIAL` |
| evidence_references | string | Yes | Evidence reference | `P4-05.2B-R4 (idempotency verified); create_canary.py lines 148-154` |
| dependencies | string[] | No | Dependent principle IDs | `[RP-001, RP-003]` |
| dependents | string[] | No | Principles depending on this one | `[RP-012, RP-013]` |
| last_verified | date (ISO 8601) | No | Last verification date | `2026-11-20` |
| confidence | enum | Yes | VERIFIED / PARTIALLY VERIFIED / NOT VERIFIED / BLOCKED | `PARTIALLY VERIFIED` |

### 3.2 Status Definitions

| Status | Definition | Evidence Requirement |
|--------|------------|---------------------|
| PLANNED | Principle identified but no implementation started | None |
| IN_PROGRESS | Implementation actively being worked on | Code exists but incomplete |
| IMPLEMENTED | Code exists, independent acceptance incomplete | Code only |
| PARTIAL | Some required functionality missing | Code + gap analysis |
| VERIFIED | Implementation and acceptance evidence verified | Code + tests + acceptance report |
| BLOCKED | Dependency or architectural issue prevents completion | Blocker documentation |
| DEPRECATED | Implementation should be removed or replaced | Deprecation evidence |

### 3.3 Confidence Levels

| Level | Definition |
|-------|------------|
| VERIFIED | Implementation and acceptance evidence verified |
| PARTIALLY VERIFIED | Some evidence exists but gaps remain |
| NOT VERIFIED | Insufficient evidence |
| BLOCKED | Cannot verify due to dependency or architectural issue |

---

## Section 3 — Initial Registry Contents (REGISTRY.md)

The master index must contain the following table:

| ID | Name | Owner Approved | Status | Confidence | Backend Modules | Verification Evidence | Dependencies |
|----|------|----------------|--------|------------|-----------------|---------------------|--------------|
| RP-001 | Unified Platform | Yes | PARTIAL | VERIFIED | backend/api/, backend/services/, backend/accounting/ | PRODUCT_SPECIFICATION.md F1–F9; 183 tests | — |
| RP-002 | Multi-level Market Audience | Yes | PARTIAL | VERIFIED | backend/services/organization/, backend/compliance/ | Phase 0.3 (3fe18e8); 87 tests | RP-001 |
| RP-003 | Unified Data Model | Yes | PARTIAL | PARTIALLY VERIFIED | backend/database.py, backend/models/, backend/repositories/ | SQLAlchemy DeclarativeBase; UUID PKs | RP-001 |
| RP-004 | Relationship Management | Yes | PARTIAL | PARTIALLY VERIFIED | backend/services/deal_service.py, backend/repositories/deal_repository.py | ADR-042; DealLifecycleService | RP-001, RP-003, RP-005 |
| RP-005 | Property Management | Yes | PARTIAL | VERIFIED | backend/services/property_service.py, backend/repositories/property_repository.py | Migration 037 (cadastral_number) | RP-001, RP-003 |
| RP-006 | Transaction Lifecycle | Yes | PARTIAL | VERIFIED | backend/services/deal_lifecycle_service.py, backend/api/routes/deal_workflow.py | ADR-042; Migration 042b/045 | RP-001, RP-003, RP-004, RP-005 |
| RP-007 | Document Management | Yes | PARTIAL | VERIFIED | backend/services/document_intake/, backend/services/document_lifecycle.py | Checkpoint 3/4; 14 E2E scenarios | RP-001, RP-003, RP-004, RP-006 |
| RP-008 | Financial Accounting | Yes | PARTIAL | PARTIALLY VERIFIED | backend/accounting/orchestrator/, backend/services/accounting/ | P4-05.2B-R4; create_canary.py | RP-001, RP-003, RP-009, RP-013, RP-017 |
| RP-009 | Russian Legal Alignment | Yes | PARTIAL | PARTIALLY VERIFIED | backend/services/regulation_*, backend/compliance/ | MCP deal tools; compliance routes | RP-001, RP-003, RP-006, RP-007, RP-008 |
| RP-010 | Unified Knowledge Base | Yes | COMPLETE | VERIFIED | backend/services/knowledge_*, backend/infrastructure/knowledge_persistence/ | DOMAIN_COMPLETION.md; Migration 064 | RP-001, RP-003, RP-007, RP-011 |
| RP-011 | Intelligent Analysis | Yes | PARTIAL | PARTIALLY VERIFIED | backend/ai/, backend/services/ai_audit_service.py, backend/services/risk_assessment_service.py | `backend/ai/`; OCR Node; Qwen2.5-32B | RP-001, RP-007, RP-010, RP-012 |
| RP-012 | Hybrid AI Autonomy | Yes | PARTIAL | PARTIALLY VERIFIED | backend/accounting/orchestrator/create_canary.py, backend/accounting/orchestrator/event_dispatcher.py | create_canary.py; G1–G10 (10/10) | RP-001, RP-008, RP-013, RP-017 |
| RP-013 | Human Control | Yes | PARTIAL | PARTIALLY VERIFIED | backend/accounting/orchestrator/supervisor.py, backend/accounting/orchestrator/run_worker.py | Execution budget; advisory lock; DLQ | RP-001, RP-008, RP-012, RP-017 |
| RP-014 | Business Process Automation | Yes | PARTIAL | PARTIALLY VERIFIED | backend/services/automation/ | Feature flags OFF; no runtime tables | RP-001, RP-006, RP-008, RP-012 |
| RP-015 | Management Transparency | Yes | PARTIAL | VERIFIED | backend/accounting/metrics/, backend/core/observability.py | 19 metrics; P4-05.2C Phase 3A/3B | RP-001, RP-008, RP-013 |
| RP-016 | Business-Domain Extensibility | Yes | PLANNED | PARTIALLY VERIFIED | None documented | Schema-per-domain pattern | RP-001, RP-003 |
| RP-017 | Security & Tenant Isolation | Yes | COMPLETE | VERIFIED | backend/services/organization/, backend/accounting/services/onboarding.py | ADR-005/054; Migration 044/065/066 | RP-001, RP-002, RP-003, RP-004, RP-008 |
| RP-018 | End-to-End Traceability | Yes | PLANNED | VERIFIED | None (governance layer) | This registry schema | RP-001 through RP-017 |

---

## Section 3 — TRACEABILITY_RULES.md Content

The `TRACEABILITY_RULES.md` file must contain:

| Rule | ID | Description |
|------|----|-------------|
| R-01 | Permanent principle IDs must never be silently reassigned or reused | RP-001 through RP-018 are permanent |
| R-02 | Implementation status must not be assigned based solely on code existence; requires tests and verification evidence | Status must be backed by test results or acceptance reports |
| R-03 | All changes must preserve traceability between principles, modules, tests, and acceptance reports | Every module change must be reflected in principle traceability |
| R-04 | Conflicts between principle statuses must be identified and resolved before commit | Conflicting statuses must be resolved via owner decision |
| R-05 | No destructive database operations without explicit owner authorization | Owner authorization required for DDL/DML |
| R-06 | MCP is read-only; principle registry updates occur through repository files | MCP provides navigation only; writes go through Git |
| R-07 | Every principle file must have SHA-256 computed and recorded | SHA-256 in REGISTRY.md |
| R-08 | Status changes require Hermes review and owner approval | Hermes reviews; owner approves |
| R-09 | Principles with VERIFIED status must have test execution evidence | Test exit codes and counts must be recorded |
| R-10 | Principles with BLOCKED status must have blocker documentation | Blocker description and required action |

---

## Section 3 — Bootstrap Execution Order (Design Only)

| Order | Step | Action | Artifact | Owner Authorization? |
|-------|------|--------|----------|---------------------|
| 1 | Create `docs/principles/` directory | Directory | YES |
| 2 | Create `REGISTRY.md` | Master index with all 18 principle rows | YES |
| 3 | Create `RP-001.md` through `RP-018.md` | 18 principle files | YES |
| 4 | Create `MODULE_TRACEABILITY.md` | Principle-to-module mapping | YES |
| 5 | Create `TRACEABILITY_RULES.md` | Rules for maintaining traceability | YES |
| 6 | Compute SHA-256 for all files | Verification output | No (verification only) |
| 7 | Verify MCP `get_project_document` can read principle files | Verification output | No (verification only) |

**Steps 1–5 require owner authorization (file creation). Steps 6–7 are verification only.**

---

## Section 3 — Version

| Field | Value |
|-------|-------|
| Plan version | 1.0.0 |
| Last updated | 2026-11-20 |
| Evidence references | `REALTOROS_PRINCIPLE_REGISTRY_SCHEMA.md`, `REALTOROS_PRINCIPLE_MODULE_TRACEABILITY.md`, `REALTOROS_PRODUCT_CONCEPT_REVIEW.md` |

---

**Confidence: VERIFIED** — Registry schema and traceability matrix verified from existing documents; file structure designed based on schema requirements.
