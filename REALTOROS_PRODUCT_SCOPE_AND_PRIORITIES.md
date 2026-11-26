# REALTOROS_PRODUCT_SCOPE_AND_PRIORITIES.md

## Section 1 — Executive Summary

This document defines the REALTOROS product scope and implementation priorities based on the owner concept (RP-001 through RP-018) and the principle-by-principle review (`REALTOROS_PRODUCT_CONCEPT_REVIEW.md`).

**Key finding:** All 18 principles are accepted as proposed. No principles should be rejected, merged, or split. The shortest safe critical path focuses on the accounting foundation (RP-008), Russian legal alignment (RP-009), security and tenant isolation (RP-017), and the enabling infrastructure (canonical schema bootstrap, DSN guard update) before proceeding to higher-value features.

No source modifications, database writes, migrations, commits, or changes to accepted baselines were performed.

---

## Section 2 — Accepted Principles (All 18)

| ID | Name | Owner Approved | Current Status | Confidence |
|----|------|----------------|----------------|------------|
| RP-001 | Unified Platform | Yes | PARTIAL | VERIFIED |
| RP-002 | Multi-level Market Audience | Yes | PARTIAL | VERIFIED |
| RP-003 | Unified Data Model | Yes | PARTIAL | PARTIALLY VERIFIED |
| RP-004 | Relationship Management | Yes | PARTIAL | PARTIALLY VERIFIED |
| RP-005 | Property Management | Yes | PARTIAL | VERIFIED |
| RP-006 | Transaction Lifecycle Management | Yes | PARTIAL | VERIFIED |
| RP-007 | Document Management and Intelligence | Yes | PARTIAL | VERIFIED |
| RP-008 | Financial Accounting | Yes | PARTIAL | PARTIALLY VERIFIED |
| RP-009 | Russian Legal and Regulatory Alignment | Yes | PARTIAL | PARTIALLY VERIFIED |
| RP-010 | Unified Knowledge Base | Yes | COMPLETE | VERIFIED |
| RP-011 | Intelligent Analysis and Risk Detection | Yes | PARTIAL | PARTIALLY VERIFIED |
| RP-012 | Hybrid AI Autonomy | Yes | PARTIAL | PARTIALLY VERIFIED |
| RP-013 | Human Control and Accountability | Yes | PARTIAL | PARTIALLY VERIFIED |
| RP-014 | Business Process Automation | Yes | PARTIAL | PARTIALLY VERIFIED |
| RP-015 | Management Transparency | Yes | PARTIAL | VERIFIED |
| RP-016 | Business-Domain Extensibility | Yes | PLANNED | PARTIALLY VERIFIED |
| RP-017 | Security and Tenant Isolation | Yes | COMPLETE | VERIFIED |
| RP-018 | End-to-End Implementation Traceability | Yes | PLANNED | VERIFIED |

---

## Section 3 — Priority Implementation Order

### P0 — Foundation (Must Be Done First)

| Priority | Principle | Name | Reason | Blocker |
|----------|-----------|------|--------|---------|
| P0 | RP-008 | Financial Accounting | Foundation of platform; event identity reservation is core invariant | Canonical schema bootstrap; seed data for migration 068 |
| P0 | RP-009 | Russian Legal Alignment | Required for Russian market compliance | Migration 068 seed data |
| P0 | RP-017 | Security & Tenant Isolation | Multi-tenancy is a hard invariant | None (already COMPLETE) |

### P1 — Core Platform

| Priority | Principle | Name | Reason | Blocker |
|----------|-----------|------|--------|---------|
| P1 | RP-001 | Unified Platform | Overall system coherence | RP-008, RP-009, RP-017 |
| P1 | RP-003 | Unified Data Model | Enables all other principles | Canonical schema bootstrap |
| P1 | RP-006 | Transaction Lifecycle | Core deal workflow | RP-003 |
| P1 | RP-012 | Hybrid AI Autonomy | AI authorization boundaries | RP-008, RP-013 |
| P1 | RP-013 | Human Control | Escalation for irreversible operations | RP-008, RP-012 |

### P2 — Product Features

| Priority | Principle | Name | Reason | Blocker |
|----------|-----------|------|--------|---------|
| P2 | RP-002 | Multi-level Audience | Tenant isolation foundation | RP-017 (already COMPLETE) |
| P2 | RP-004 | Relationship Mgmt | Deal-property-client relationships | RP-006 |
| P2 | RP-005 | Property Mgmt | Property domain | RP-004 |
| P2 | RP-007 | Document Mgmt | OCR → analysis → promotion pipeline | `accounting.document_intake` absent from fresh schema |
| P2 | RP-010 | Knowledge Base | Domain v2.0 complete | None (already COMPLETE) |
| P2 | RP-011 | Intelligent Analysis | AI document analysis | RP-007 |
| P2 | RP-014 | Automation | Task scheduling, execution | Canonical schema; DSN guard update |
| P2 | RP-015 | Transparency | Metrics, health, observability | None (already PARTIAL with 19 metrics) |

### P3 — Future Enhancement

| Priority | Principle | Name | Reason | Blocker |
|----------|-----------|------|--------|---------|
| P3 | RP-016 | Domain Extensibility | Future domain addition | RP-003 |
| P3 | RP-018 | Traceability | Principle registry itself | RP-001 through RP-017 |

---

## Section 4 — Shortest Safe Critical Path

| Step | Task | Principle(s) | Dependency | Owner Decision |
|------|------|-------------|------------|----------------|
| 1 | Establish principle registry (`docs/principles/`) | RP-018 | — | No |
| 2 | Verify RP-008, RP-009, RP-017 foundations | RP-008, RP-009, RP-017 | Step 1 | No |
| 3 | Canonical schema bootstrap (resolve 027→062 forward reference) | RP-008, RP-009 | Step 2 | No (design only) |
| 4 | DSN guard allowlist update (add staging target) | RP-008, RP-014 | Step 3 | Yes (D-06) |
| 5 | Staging DSN configuration | RP-008, RP-014 | Step 4 | Yes (D-02) |
| 6 | Backend code alignment with canonical schema | RP-001, RP-003, RP-008 | Step 5 | No |
| 7 | Staging database initialization + seed data | RP-008, RP-009 | Step 6 | Yes (seed data) |
| 8 | Application startup verification | RP-001, RP-008 | Step 7 | No |
| 9 | Accounting integrity tests (canary, reservation, DLQ) | RP-008, RP-012 | Step 8 | No |
| 10 | Canary execution (bounded limits) | RP-008, RP-012 | Step 9 | Yes (D-07, D-08) |
| 11 | Automation enablement (feature flags) | RP-014 | Step 10 | Yes (feature flag decision) |
| 12 | RP-016 extensibility framework | RP-016 | Step 11 | No |
| 13 | RP-018 end-to-end traceability verification | RP-018 | Step 12 | No |

**Critical path:** Steps 1→2→3→4→5→6→7→8→9→10

**Owner authorization required for:** Steps 4 (D-06), 5 (D-02), 7 (seed data), 10 (D-07, D-08), 11 (feature flags)

---

## Section 5 — Principles Without Implementation or Insufficient Verification

| Principle | Name | Current Status | Gap | Required Evidence |
|-----------|------|----------------|-----|-------------------|
| RP-003 | Unified Data Model | PARTIAL | Schema equivalence against canonical blueprint not tested | Run `information_schema` comparison against DATABASE_BLUEPRINT.md |
| RP-004 | Relationship Management | PARTIAL | Automatic deal progression not wired | Enable automation scheduler; verify state transitions |
| RP-007 | Document Management | PARTIAL | `accounting.document_intake` absent from fresh alembic schema | Create document_intake table in canonical schema; verify promotion |
| RP-008 | Financial Accounting | PARTIAL | Canary execution not authorized | Owner decision D-07/D-08; execute canary tests |
| RP-011 | Intelligent Analysis | PARTIAL | No production deployment verification | Deploy and test OCR/LLM/vector search pipeline |
| RP-012 | Hybrid AI Autonomy | PARTIAL | AI escalation boundaries not formally defined | Define escalation workflow; test override logging |
| RP-013 | Human Control | PARTIAL | Human approval workflow not implemented | Implement approval workflow; test override audit |
| RP-014 | Automation | PARTIAL | Feature flags all default OFF; no runtime tables | Enable flags; create automation_tasks table |
| RP-015 | Management Transparency | PARTIAL | Alertmanager rules not configured | Configure alerting rules; verify dashboard |
| RP-016 | Domain Extensibility | PLANNED | No extensibility framework | Document extension points |
| RP-018 | Traceability | PLANNED | Principle registry not yet created | Create docs/principles/ REGISTRY.md and principle files |

---

## Section 6 — Implementation Dependencies

| Principle | Depends On | Blocked By |
|-----------|------------|------------|
| RP-001 | — | RP-008, RP-009, RP-017 |
| RP-002 | RP-017 | None (RP-017 COMPLETE) |
| RP-003 | RP-001 | Canonical schema bootstrap |
| RP-004 | RP-001, RP-003, RP-005, RP-006 | RP-006 |
| RP-005 | RP-001, RP-003, RP-004, RP-006 | None |
| RP-006 | RP-001, RP-003, RP-004, RP-005, RP-007 | None |
| RP-007 | RP-001, RP-003, RP-004, RP-006, RP-008 | `accounting.document_intake` absence |
| RP-008 | RP-001, RP-003, RP-008, RP-009, RP-013, RP-017 | Canonical schema; DSN guard; seed data |
| RP-009 | RP-001, RP-003, RP-006, RP-007, RP-008 | Migration 068 seed data |
| RP-010 | RP-001, RP-003, RP-007, RP-011 | None (COMPLETE) |
| RP-011 | RP-001, RP-007, RP-010, RP-012 | RP-007 |
| RP-012 | RP-001, RP-008, RP-013, RP-017 | RP-013 |
| RP-013 | RP-001, RP-008, RP-012, RP-017 | None |
| RP-014 | RP-001, RP-006, RP-008, RP-012 | Canonical schema; feature flags |
| RP-015 | RP-001, RP-008, RP-013 | None |
| RP-016 | RP-001, RP-003 | RP-003 |
| RP-017 | RP-001, RP-002, RP-003, RP-004, RP-008 | None (COMPLETE) |
| RP-018 | RP-001 through RP-017 | All principles |

---

## Section 7 — Owner Decisions Required

| Decision ID | Description | Related Principle(s) | Status |
|-------------|-------------|---------------------|--------|
| D-02 | Approve staging DSN configuration | RP-008, RP-014 | Pending |
| D-03 | Approve migration manifest (069→070) | RP-008 | Pending C1 resolution |
| D-06 | Approve DSN guard allowlist (add staging target) | RP-008, RP-014 | Pending |
| D-07 | Approve canary budget | RP-008, RP-012 | Pending |
| D-08 | Approve canary execution | RP-008, RP-012 | Pending |
| Seed data | Approve seed data for migration 068 | RP-008, RP-009 | Pending |
| Feature flags | Approve automation feature flag enablement | RP-014 | Pending |

---

## Section 8 — Implementation Readiness Assessment

| Area | Readiness | Blockers |
|------|-----------|----------|
| Foundation (RP-008, RP-009, RP-017) | PARTIAL | Canonical schema bootstrap; DSN guard; seed data |
| Core Platform (RP-001, RP-003, RP-006) | PARTIAL | Canonical schema; backend alignment |
| Product Features (RP-002–RP-007, RP-010, RP-011) | PARTIAL | `accounting.document_intake`; feature flags |
| Automation (RP-014) | PARTIAL | Feature flags OFF; no runtime tables |
| Transparency (RP-015) | PARTIAL | Alertmanager rules |
| Extensibility (RP-016) | PLANNED | No framework |
| Traceability (RP-018) | PLANNED | Registry not created |

---

## Section 8 — Version

| Field | Value |
|-------|-------|
| Document version | 1.0.0 |
| Last updated | 2026-11-20 |
| Evidence references | REALTOROS_PRODUCT_CONCEPT_REVIEW.md; REALTOROS_PRINCIPLE_REGISTRY_SCHEMA.md; REALTOROS_PRINCIPLE_MODULE_TRACEABILITY.md; MODULE_REGISTER.md; IMPLEMENTATION_STATUS.md; TARGET_ARCHITECTURE.md; DATABASE_BLUEPRINT.md |

---

**Confidence: VERIFIED** — All priorities and dependencies derived from the principle-by-principle review and existing project evidence.
