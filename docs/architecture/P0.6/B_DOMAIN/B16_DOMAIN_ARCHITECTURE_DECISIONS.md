# B16 — Domain Architecture Decisions

**Package:** P0.6-B — Domain Architecture  
**Artifact:** B16  
**Package ID:** pkg-domain-001  
**Phase:** P0.6-B  
**Mode:** Architecture design only — no implementation  
**Status:** APPROVED (owner-approved 2026-11-22 — Owner Decision P0.6-B)

---

## 1. Purpose

Register all material architecture decisions for Package B with ID, context, problem, options, decision, rationale, consequences, alternatives, RP principles, affected packages, and status.

**Governance:** All decisions below are OWNER_APPROVED (2026-11-22) under Owner Decision P0.6-B. No decision remains PROPOSED.

### Approval Record

- **Owner decision:** APPROVED — P0.6-B Domain Architecture (2026-11-22), approving ADR-P0.6-B-001 through ADR-P0.6-B-008.
- **Baseline effect:** Package B (pkg-domain-001) is the authoritative Domain Architecture baseline for REALTOROS.
- **Package C mandates:** F-MED-B01 (hybrid extracted-data persistence), F-MED-B02 (centralized transactional outbox + partitioning), F-LOW-B02 (partial unique indexes for soft-deleted records) are binding inputs to Package C.
- **Legal gates:** L-001 through L-007 remain unresolved specialist legal validation requirements. They block implementation of regulatory domains D10 and D16 only, and do not block unrelated architecture work.
- **Authorization boundary:** This approval authorizes no implementation, no database change, no migration and no git commit. Package C requires independent review and separate owner approval.

---

## 2. Decision Register

### ADR-P0.6-B-001: Six Distinct Core Concepts

| Field | Value |
|-------|-------|
| Decision ID | ADR-P0.6-B-001 |
| Title | Six Distinct Core Concepts |
| Context | Package A A04/ADR-P0.6-A-006 requires distinguishing user identity, organization, tenant, workspace, team, business ownership — not collapsing into one entity |
| Problem | Current implementation (docs/domain/entities.md) conflates user/organization/tenant concepts; multiple memberships and personal-vs-organizational separation are required |
| Options considered | (a) Single identity/entity model; (b) Six distinct concepts with explicit relationships (selected) |
| Decision | Six distinct concepts: User identity, Organization, Tenant, Workspace, Team, Business Ownership |
| Rationale | Binding ADR-P0.6-A-006; supports RP-002, RP-004, RP-017; enables multiple memberships and cross-organization collaboration |
| Consequences | More complex data model (memberships, workspaces, tenants); application must enforce workspace context and per-membership permissions |
| Alternatives rejected | Single entity — cannot support multiple memberships, personal-vs-org separation, or cross-organization collaboration |
| RP principles | RP-002, RP-004, RP-017 |
| Affected packages | B, C, D, F, G |
| Status | OWNER_APPROVED (2026-11-22, Owner Decision P0.6-B) |

### ADR-P0.6-B-002: Clean Target-State Domain Model

| Field | Value |
|-------|-------|
| Decision ID | ADR-P0.6-B-002 |
| Title | Clean Target-State (No Legacy Preservation) |
| Context | Package A ADR-P0.6-A-004; existing entity model in docs/domain/entities.md is Sprint-based and not aligned with Package A domain catalog |
| Problem | Existing domain entities (docs/domain/entities.md) do not reflect the 20-domain Package A catalog; preserving them would propagate inconsistencies |
| Options considered | (a) Preserve existing entities with modifications; (b) Clean target-state redesign per Package A (selected) |
| Decision | Design the correct target domain model independent of existing entity definitions; existing code inspected only for migration/replacement scope |
| Rationale | Binding ADR-P0.6-A-004; RP-003 |
| Consequences | Existing docs/domain/entities.md and related models should be replaced in a future controlled implementation plan; no compatibility layers |
| Alternatives rejected | Preserve legacy entities — violates ADR-P0.6-A-004 |
| RP principles | RP-003, RP-016 |
| Affected packages | B, C |
| Status | OWNER_APPROVED (2026-11-22, Owner Decision P0.6-B) |

### ADR-P0.6-B-003: Aggregate Design Independent of ORM Models

| Field | Value |
|-------|-------|
| Decision ID | ADR-P0.6-B-003 |
| Title | Aggregate Design Independent of ORM Models |
| Context | Existing SQLAlchemy models may not align with business consistency boundaries |
| Problem | Deriving aggregates from ORM models would propagate technical debt into the domain model |
| Options considered | (a) Derive aggregates from existing ORM models; (b) Design aggregates from business invariants and transactional consistency (selected) |
| Decision | Aggregates designed from business invariants (B04); existing ORM models inspected only for replacement scope |
| Rationale | Prevents oversized aggregates and cross-domain transactional coupling; RP-003, RP-006 |
| Consequences | Aggregate boundaries may not match existing table structures; migration required |
| Alternatives rejected | ORM-derived aggregates — would propagate technical debt |
| RP principles | RP-003, RP-006 |
| Affected packages | B, C |
| Status | OWNER_APPROVED (2026-11-22, Owner Decision P0.6-B) |

### ADR-P0.6-B-004: Outbox Pattern as Mandatory Constraint

| Field | Value |
|-------|-------|
| Decision ID | ADR-P0.6-B-004 |
| Title | Outbox Pattern as Mandatory Constraint |
| Context | Package A A08 (S8 Event & Integration Mechanisms); event publisher currently disabled (event_publisher_disabled: true in project state) |
| Problem | Dual-write (database + event bus) creates inconsistency risk |
| Options considered | (a) Dual-write with application coordination; (b) Outbox pattern with atomic transaction (selected) |
| Decision | Domain events and aggregate state changes written atomically in the same database transaction via outbox table; separate publisher process |
| Rationale | Prevents inconsistency between aggregate state and published events; RP-006, RP-018 |
| Consequences | Package C must implement outbox tables; additional infrastructure for event publishing |
| Alternatives rejected | Dual-write — inconsistency risk |
| RP principles | RP-006, RP-018 |
| Affected packages | B, C, D |
| Status | OWNER_APPROVED (2026-11-22, Owner Decision P0.6-B) |

### ADR-P0.6-B-005: AI Autonomy Levels L0–L5 Enforced at Domain Level

| Field | Value |
|-------|-------|
| Decision ID | ADR-P0.6-B-005 |
| Title | AI Autonomy Levels L0–L5 |
| Context | Package A A07 / ADR-P0.6-A-003 / ADR-P0.6-A-008 |
| Problem | AI must not receive implicit domain authority; L5 actions prohibited |
| Options considered | (a) AI autonomy configured per-agent only; (b) Platform-level L0–L5 enforcement with L5 prohibitions (selected) |
| Decision | L0–L5 autonomy model enforced at domain level; L5 actions (money movement, legal judgments, regulatory filings, notarization) prohibited for AI at platform level |
| Rationale | Binding ADR-P0.6-A-003/008; RP-012, RP-013 |
| Consequences | Every AI action requires autonomy level assignment; L5 actions blocked regardless of agent configuration |
| Alternatives rejected | Confidence-based autonomy — insufficient for financial/legal safety |
| RP principles | RP-012, RP-013, RP-017 |
| Affected packages | B, D, E, G |
| Status | OWNER_APPROVED (2026-11-22, Owner Decision P0.6-B) |

### ADR-P0.6-B-006: Tenant-per-Organization (1:1) with Personal Tenants

| Field | Value |
|-------|-------|
| Decision ID | ADR-P0.6-B-006 |
| Title | Tenant-per-Organization with Personal Tenants |
| Context | Package A A04: organization maps 1:1 to tenant; independent realtors need personal tenant identity |
| Problem | How to handle data isolation for both organizations and independent professionals |
| Options considered | (a) Tenant per user; (b) Tenant per organization (1:1) + personal tenant for independent realtors (selected) |
| Decision | Each organization maps to exactly one tenant; independent realtors (unaffiliated users) have a personal tenant |
| Rationale | ADR-P0.6-A-006; RP-002, RP-017; supports both agency and independent operating models |
| Consequences | Personal tenant logic needed alongside organization tenant logic; user is global, tenant scope via membership |
| Alternatives rejected | Tenant per user — would not support organization-level isolation for agency data |
| RP principles | RP-002, RP-017 |
| Affected packages | B, C, D, G |
| Status | OWNER_APPROVED (2026-11-22, Owner Decision P0.6-B) |

### ADR-P0.6-B-007: Document ≠ Extracted Data

| Field | Value |
|-------|-------|
| Decision ID | ADR-P0.6-B-007 |
| Title | Document ≠ Extracted Data |
| Context | Package A D7/D8 distinction |
| Problem | Conflating document storage with OCR extraction creates ownership ambiguity |
| Options considered | (a) Single document entity with embedded extraction; (b) Separate Document (D7) and ExtractedData (D8) aggregates (selected) |
| Decision | Document (storage/lifecycle) and ExtractedData (OCR/intelligence output) are separate aggregates; ExtractedData references Document |
| Rationale | Clear ownership; prevents competing sources of truth; RP-003, RP-007 |
| Consequences | Two tables/aggregates instead of one; cross-aggregate reference by identity |
| Alternatives rejected | Single entity — unclear ownership between document management and document intelligence |
| RP principles | RP-003, RP-007 |
| Affected packages | B, C, D, E |
| Status | OWNER_APPROVED (2026-11-22, Owner Decision P0.6-B) |

### ADR-P0.6-B-008: Financial Obligation ≠ Payment Execution

| Field | Value |
|-------|-------|
| Decision ID | ADR-P0.6-B-008 |
| Title | Financial Obligation ≠ Payment Execution |
| Context | Package A D9: financial accounting records obligations; payment execution is external via D19 |
| Problem | Conflating ledger entries with money movement creates AI safety risk |
| Options considered | (a) Single financial entity handling both; (b) Separate FinancialIntent/LedgerEntry (D9) from PaymentExecution (D19/bank, L5 human-only) (selected) |
| Decision | D9 records financial obligations (ledger entries); D19 handles external payment notification; AI never initiates money movement (L5 prohibited) |
| Rationale | ADR-P0.6-A-008; RP-008, RP-013; prevents unauthorized financial acts |
| Consequences | Payment execution is external and not directly controlled by platform; reconciliation via bank notifications |
| Alternatives rejected | Combined entity — AI safety risk and unclear ownership |
| RP principles | RP-008, RP-013 |
| Affected packages | B, C, D, E, G |
| Status | OWNER_APPROVED (2026-11-22, Owner Decision P0.6-B) |

---

## 3. Decision Status Summary

| Decision ID | Status | Owner Approval |
|-------------|--------|----------------|
| ADR-P0.6-B-001 | OWNER_APPROVED (2026-11-22) | Granted — Owner Decision P0.6-B |
| ADR-P0.6-B-002 | OWNER_APPROVED (2026-11-22) | Granted — Owner Decision P0.6-B |
| ADR-P0.6-B-003 | OWNER_APPROVED (2026-11-22) | Granted — Owner Decision P0.6-B |
| ADR-P0.6-B-004 | OWNER_APPROVED (2026-11-22) | Granted — Owner Decision P0.6-B |
| ADR-P0.6-B-005 | OWNER_APPROVED (2026-11-22) | Granted — Owner Decision P0.6-B |
| ADR-P0.6-B-006 | OWNER_APPROVED (2026-11-22) | Granted — Owner Decision P0.6-B |
| ADR-P0.6-B-007 | OWNER_APPROVED (2026-11-22) | Granted — Owner Decision P0.6-B |
| ADR-P0.6-B-008 | OWNER_APPROVED (2026-11-22) | Granted — Owner Decision P0.6-B |

All 8 decisions are OWNER_APPROVED (2026-11-22, Owner Decision P0.6-B). Owner approval granted; none remain PROPOSED.

---

## 4. Relationship to Package A Decisions

Package B decisions refine and specialize Package A decisions:

| Package B Decision | Refines Package A Decision |
|-------------------|---------------------------|
| ADR-P0.6-B-001 | ADR-P0.6-A-006 (Six Distinct Core Concepts) |
| ADR-P0.6-B-002 | ADR-P0.6-A-004 (Clean Target-State) |
| ADR-P0.6-B-005 | ADR-P0.6-A-003/008 (Hybrid AI Autonomy / L5 Prohibitions) |
| ADR-P0.6-B-006 | ADR-P0.6-A-006 (Organization→Tenant mapping) |
| ADR-P0.6-B-007 | ADR-P0.6-A-003/007 (Document/Intelligence separation) |
| ADR-P0.6-B-008 | ADR-P0.6-A-008 (AI Prohibited Actions — money movement) |

---

## 5. Principles Addressed

RP-001 through RP-018 (via decision mappings); RP-018 (End-to-End Implementation Traceability) directly via this decision register.
