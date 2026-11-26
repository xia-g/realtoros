# A12 — Open Questions & Assumptions

**Package:** P0.6-A — Product & Platform Architecture  
**Artifact:** A12  
**Status:** Draft (PROPOSED — pending owner review)  
**Mode:** Architecture design only — no implementation

---

## 1. Purpose

Record open questions requiring owner or specialist input, and assumptions made in this architecture. Assumptions are **not** binding requirements until approved.

---

## 2. Open Questions (Requiring Owner Decision)

| ID | Question | Context | Why It Matters | Suggested Owner |
|----|----------|---------|----------------|-----------------|
| Q-001 | Confirm ADR-P0.6-A-001 through ADR-P0.6-A-008 as binding architecture decisions | All 8 decisions are PROPOSED | Architecture cannot be finalized without owner approval | Owner |
| Q-002 | Confirm Russian-market-only scope; no internationalization in target architecture | ADR-P0.6-A-002 | Affects tax regimes, document standards, language | Owner |
| Q-003 | Legal validation of Russian regulatory requirements (152-ФЗ, 115-ФЗ, Rosreestr, ДКП, electronic signatures) | A09 Section 15 | D10 (Tax & Regulatory) and D16 (Risk/Compliance) depend on legal conclusions | Owner + legal specialist |
| Q-004 | Confirm clean target-state: canonical schema redesign independent of migration history (alembic head 068) | ADR-P0.6-A-004 | Package C (Database Architecture) must know whether to preserve migrations | Owner |
| Q-005 | Confirm modular monolith deployment model; no microservices in target architecture | ADR-P0.6-A-005 | Affects package H (Infrastructure) and D (Backend) | Owner |
| Q-006 | Confirm six distinct concepts (user/org/tenant/workspace/team/business ownership) with multiple memberships | ADR-P0.6-A-006 | Affects packages B, C, D, F, G data models | Owner |
| Q-007 | Confirm AI prohibited actions list (money movement, legal judgments, regulatory filings, notarization) | ADR-P0.6-A-008 | Affects package E (AI) authorization enforcement | Owner |
| Q-008 | Data retention periods for documents, deals, financial records per Russian law | A09 Section 13 | Affects archival and deletion design | Owner + legal specialist |
| Q-009 | Data localization requirements for Russian citizen personal data | A09 Section 5 | Affects infrastructure/deployment location | Owner + legal specialist |
| Q-010 | Client portal scope: which deal/document fields are visible to clients | A02 (client portal) | Affects frontend (F) and document access control | Owner |
| Q-011 | Cross-organization sharing: which objects are shareable and at what access levels | A04 Section 11 | Affects permissions (S7) and audit | Owner |
| Q-012 | AI policy defaults per organization: which autonomy levels are enabled by default | A07 | Affects package E (AI) configuration | Owner |

---

## 3. Assumptions (Not Binding Until Approved)

| ID | Assumption | Basis | Risk if Wrong |
|----|-----------|-------|---------------|
| AS-001 | Qwen2.5-32B at localhost:8002 (llama.cpp server) is the platform LLM provider | Current infrastructure evidence | If changed, package E (AI) integration points change |
| AS-002 | OCRNode (Tesseract 5, CPU-only, rus+eng) is the platform OCR provider | Current infrastructure evidence | If changed, package E (AI) and D8 (OCR) change |
| AS-003 | PostgreSQL is the canonical database; tenant isolation via row-level security | Current infrastructure evidence | If changed, package C (Database) redesign |
| AS-004 | FastAPI is the canonical backend framework | Current infrastructure evidence | If changed, package D (Backend) redesign |
| AS-005 | Next.js (App Router) is the canonical frontend framework | Current infrastructure evidence | If changed, package F (Frontend) redesign |
| AS-006 | UUID primary keys are used across all domain entities | Current registry (RP-003 evidence) | If changed, schema changes across packages |
| AS-007 | Document lifecycle states: UPLOADED → VALIDATED → ACCEPTED → PROCESSING → ANALYZED → READY → ROUTED → ARCHIVED | Current project context (.hermes.md) | If changed, D7 and D8 change |
| AS-008 | Organization maps 1:1 to tenant for data isolation | A04 model; current tenant isolation implementation | If changed, isolation model changes |
| AS-009 | AI actions are auditable and attributable to user/organization | RP-012, RP-013 | If relaxed, accountability model weakens |
| AS-010 | Feature flags control automation activation (currently OFF per block-005) | Current blocker block-005 | If flags remain off, D12 (automation) is inactive |

---

## 4. Questions Requiring Specialist Legal Validation

| ID | Question | Domain | Owner Decision Needed Before |
|----|----------|--------|------------------------------|
| L-001 | 152-ФЗ personal data compliance requirements | D10, D16 | Personal data handling implementation |
| L-002 | 115-ФЗ anti-money laundering obligations | D10, D16 | Financial/compliance implementation |
| L-003 | Rosreestr registration requirements | D5, D10 | Property/registration integration |
| L-004 | ДКП/contract document requirements | D7, D8 | Document intelligence implementation |
| L-005 | Electronic document/signature legal validity | D7, D19 | Document signing integration |
| L-006 | Data retention periods per Russian law | A09 Section 13 | Archival/deletion implementation |
| L-007 | Data localization for Russian citizen personal data | A09 Section 5 | Infrastructure location decision |

---

## 5. Principles Addressed (This Artifact)

RP-018 (End-to-End Implementation Traceability) — open questions and assumptions are recorded for traceability. All other principles via their respective artifacts.

---

## 6. Packages Responsible

- **A (this package):** Open questions and assumptions (this artifact).
- **Owner:** Resolves open questions; converts assumptions to decisions or rejects them.
- **Legal specialist:** Validates L-001 through L-007.
- **All packages (B–J):** Depend on resolved questions and approved assumptions.
