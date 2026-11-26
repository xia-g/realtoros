# B17 — Open Questions and Risks

**Package:** P0.6-B — Domain Architecture  
**Artifact:** B17  
**Package ID:** pkg-domain-001  
**Phase:** P0.6-B  
**Mode:** Architecture design only — no implementation  
**Status:** APPROVED (owner-approved 2026-11-22 — Owner Decision P0.6-B)

---

## 1. Purpose

Record open questions requiring owner or specialist input, and assumptions made in this architecture. Assumptions are not binding requirements until approved.

---

## 2. Open Questions Requiring Owner Decision

| ID | Question | Context | Why It Matters | Suggested Owner |
|----|----------|---------|----------------|-----------------|
| Q-B-001 | Confirm ADR-P0.6-B-001 through ADR-P0.6-B-008 as binding architecture decisions | RESOLVED 2026-11-22 — all 8 ADRs OWNER_APPROVED | Closed by Owner Decision P0.6-B | Owner (closed) |
| Q-B-002 | Confirm tenant-per-organization (1:1) + personal tenant model for independent realtors | ADR-P0.6-B-006 | Affects packages B, C, D, G data models | Owner |
| Q-B-003 | Confirm outbox pattern as mandatory constraint for Package C | ADR-P0.6-B-004 | Affects Package C schema design and infrastructure | Owner |
| Q-B-004 | Confirm AI L5 prohibitions enforced at platform level | ADR-P0.6-B-005 | Affects packages D, E, G authorization enforcement | Owner |
| Q-B-005 | Confirm document ≠ extracted data as separate aggregates | ADR-P0.6-B-007 | Affects Package C schema (2 tables vs 1) | Owner |
| Q-B-006 | Confirm financial obligation ≠ payment execution separation | ADR-P0.6-B-008 | Affects Package C/D9 and D19 design | Owner |
| Q-B-007 | Confirm L0–L5 autonomy levels with G1–G5 gates | Package A A07 | Affects package E (AI) and D (authz) | Owner |
| Q-B-008 | Data retention periods for documents, deals, financial records per Russian law | Package A A09 Section 13 | Affects archival and deletion design (B04/B06) | Owner + legal specialist |
| Q-B-009 | Data localization requirements for Russian citizen personal data | Package A A09 Section 5 | Affects infrastructure/deployment location (Package H) | Owner + legal specialist |
| Q-B-010 | Client portal scope: which deal/document fields visible to clients | Package A A02 | Affects frontend (F) and document access control | Owner |
| Q-B-011 | Cross-organization sharing: which objects shareable and at what access levels | Package A A04 Section 11 | Affects permissions (S7) and audit | Owner |
| Q-B-012 | AI policy defaults per organization: which autonomy levels enabled by default | Package A A07 | Affects package E (AI) configuration | Owner |

### Owner Decision Resolution (2026-11-22 — Owner Decision P0.6-B)

The owner decision of 2026-11-22 resolved the Package B decision questions:

- **Q-B-001 through Q-B-007 — RESOLVED by owner.** P0.6-B Domain Architecture is APPROVED and ADR-P0.6-B-001 through ADR-P0.6-B-008 are OWNER_APPROVED, including the tenant-per-organization + personal tenant model (ADR-P0.6-B-006), the mandatory outbox constraint (ADR-P0.6-B-004), platform-level L0–L5 / L5 prohibitions (ADR-P0.6-B-005), Document ≠ ExtractedData (ADR-P0.6-B-007), and Financial Obligation ≠ Payment Execution (ADR-P0.6-B-008).
- **Q-B-008 through Q-B-012 — still open.** Retention periods, data localization, client portal scope, cross-organization sharing and per-organization AI policy defaults remain owner/specialist decisions and are not required to start Package C design.

---

## 3. Legal Assumptions L-001–L-007 (Unresolved Validation Dependencies)

Recorded from Package A (A12). These are **unresolved** — not legal conclusions. Specialist legal validation is mandatory before implementation of regulatory domains D10 and D16, but does not block unrelated domain design.

| ID | Question | Domain | Status | Blocks |
|----|----------|--------|--------|--------|
| L-001 | 152-ФЗ personal data compliance requirements | D10, D16 | UNRESOLVED | Personal data handling implementation |
| L-002 | 115-ФЗ anti-money laundering obligations | D10, D16 | UNRESOLVED | Financial/compliance implementation |
| L-003 | Rosreestr registration requirements | D5, D10 | UNRESOLVED | Property/Rosreestr integration |
| L-004 | ДКП/contract document requirements | D7, D8 | UNRESOLVED | Document intelligence implementation |
| L-005 | Electronic document/signature legal validity | D7, D19 | UNRESOLVED | Document signing integration |
| L-006 | Data retention periods per Russian law | A09 Section 13 | UNRESOLVED | Archival/deletion implementation |
| L-007 | Data localization for Russian citizen personal data | A09 Section 5 | UNRESOLVED | Infrastructure location decision |

**Rule:** L-001–L-007 are recorded as assumptions, not requirements. Package B design proceeds without legal conclusions; legal validation is a prerequisite for D10/D16 implementation.

**Owner decision 2026-11-22:** The owner accepted L-001 through L-007 as **still-unresolved legal validation gates**. They are mandatory before implementation of regulatory domains D10 and D16, and do not block unrelated architecture work. They are therefore grandfathered as an explicit open item into Package C as legal gates, not as design assumptions to be resolved by architecture.

### Owner-Mandated Package C Requirements (2026-11-22)

The following Package B review refinements are now **binding owner mandates** on Package C (Database Architecture), not optional suggestions:

| ID | Mandate | Scope |
|----|---------|-------|
| F-MED-B01 | Extracted Data Storage — Package C must design hybrid persistence: strongly typed relational columns for canonical identifiers and critical business values; validated JSONB for variable, unstructured OCR extraction data | D7/D8, aggregate A-11/A-12 |
| F-MED-B02 | Transactional Outbox — Package C must use the centralized outbox architecture as the preferred target: centralized `outbox_events` storage, partitioning strategy based on workload / tenant isolation / retention, reliable transactional event publication | D8/D9/D13, cross-domain events |
| F-LOW-B02 | Soft Deletion — Package C must implement appropriate partial unique indexes for soft-deleted records, using `WHERE deleted_at IS NULL` where applicable | all tenant-isolated aggregates |

The exact database implementation and partitioning design remain within Package C architecture scope and require independent review plus separate owner approval.

---

## 4. Risks

| Risk ID | Description | Likelihood | Impact | Mitigation |
|---------|-------------|------------|--------|------------|
| R-B-001 | Owner does not approve ADR-P0.6-B-001 through 008 | — | — | **CLOSED 2026-11-22** — Owner Decision P0.6-B approved all 8 ADRs; Package B is the authoritative Domain Architecture baseline |
| R-B-002 | Legal assumptions L-001–L-007 prove incompatible with design | Medium | High | D10/D16 may require redesign; recorded as unresolved, not baked into design |
| R-B-003 | D7↔D8 event-driven feedback loop creates operational complexity | Low | Medium | Documented as intentional exception in B08; monitored in Package C/D |
| R-B-004 | Tenant-per-organization model doesn't fit all agency structures | Low | Medium | Personal tenant option covers independent realtors; cross-org sharing via explicit agreement |
| R-B-005 | AI L5 prohibitions too restrictive for some automation scenarios | Medium | Medium | L3/L4 within policy covers low-risk automation; L5 only for financial/legal/external |
| R-B-006 | Outbox pattern adds infrastructure complexity | Low | Medium | Mandatory constraint documented; Package C implements; publisher disabled by default (current state) |
| R-B-007 | Existing docs/domain/entities.md conflicts with new domain model | High | Low | ADR-P0.6-B-002 clean target-state; existing entities inspected for replacement scope only |
| R-B-008 | MCP write interface limitations (block-001, block-006) affect Project Memory synchronization | Medium | Medium | Repository-backed fallback used; read-after-write verification performed |

---

## 5. Assumptions (Not Binding Until Approved)

| ID | Assumption | Basis | Risk if Wrong |
|----|-----------|-------|---------------|
| AS-B-001 | UUID primary keys on all domain entities | Package A registry (RP-003 evidence) | Schema changes across packages |
| AS-B-002 | PostgreSQL as canonical database with RLS for tenant isolation | Current infrastructure evidence | Package C redesign |
| AS-B-003 | Document lifecycle: UPLOADED → VALIDATED → ACCEPTED → PROCESSING → ANALYZED → READY → ROUTED → ARCHIVED | Current project context (.hermes.md) | D7/D8 change |
| AS-B-004 | Organization maps 1:1 to tenant | Package A A04; current tenant isolation implementation | Isolation model changes |
| AS-B-005 | AI actions auditable and attributable to user/organization | RP-012, RP-013 | Accountability model weakens |
| AS-B-006 | Feature flags control automation activation (currently OFF per block-005) | Current blocker block-005 | D12 inactive if flags remain off |
| AS-B-007 | Qwen2.5-32B at localhost:8002 (llama.cpp) is the platform LLM | Current infrastructure evidence | Package E integration changes |
| AS-B-008 | OCRNode (Tesseract 5, CPU-only, rus+eng) is the platform OCR | Current infrastructure evidence | Package E/D8 changes |

---

## 6. Known Conflicts with Existing Implementation

| Conflict | Description | Resolution in Package B |
|----------|-------------|------------------------|
| docs/domain/entities.md | Sprint-based entity model not aligned with Package A 20-domain catalog | ADR-P0.6-B-002 clean target-state; existing entities inspected for replacement scope only |
| Event publisher disabled | event_publisher_disabled: true in project state | Outbox pattern (ADR-P0.6-B-004) designed for when publisher is enabled |
| Accounting feature flags OFF | block-005 | D12 automation inactive until flags enabled; design assumes flags may be enabled |
| MCP write limitations | block-001, block-006 | Repository-backed fallback for Project Memory |

---

## 7. Decisions Deferred to Owner

| Decision | Deferred Because |
|----------|-----------------|
| ADR-P0.6-B-001 through 008 | **RESOLVED 2026-11-22 — owner approved all 8 ADRs (Owner Decision P0.6-B).** No longer deferred |
| L-001 through L-007 | Require specialist legal validation — remain open as legal gates; block D10/D16 implementation only |
| Q-B-008 through Q-B-009 | Require legal specialist input |
| Q-B-010 through Q-B-012 | Require owner decision |

---

## 8. Principles Addressed

RP-009 (Russian Legal and Regulatory Alignment — via L-001–L-007), RP-012 (Hybrid AI Autonomy), RP-013 (Human Control and Accountability), RP-018 (End-to-End Implementation Traceability).
