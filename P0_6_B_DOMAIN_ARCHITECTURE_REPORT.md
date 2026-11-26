# P0_6_B_DOMAIN_ARCHITECTURE_REPORT.md

# REALTOROS — P0.6-B Domain Architecture Report

**Package:** P0.6-B — Domain Architecture Alignment & Consolidation  
**Package ID:** pkg-domain-001  
**Phase:** P0.6-B  
**Mode:** Architecture Design & Consolidation (architecture-only, no implementation)  
**Repository:** /home/xiag/real-estate-os  
**Branch:** master  
**Git HEAD:** faabf30fe6fead08088f83ba971ba4d154b3e109  
**Report Date:** 2026-11-21  
**Approval Status:** APPROVED — owner-approved 2026-11-22 (Owner Decision P0.6-B)  
**Document State:** updated 2026-11-22 for owner-approval synchronization

---

## 1. Executive Summary and Verdict

Package B (Domain Architecture) has been designed as the authoritative domain model for REALTOROS, turning the approved Package A (Product & Platform Architecture) product foundation into a precise, coherent, implementable domain architecture.

**Final verdict: APPROVED** (owner-approved 2026-11-22 — Owner Decision P0.6-B)

Package B (Domain Architecture) is **owner-approved** and is the authoritative Domain Architecture baseline for REALTOROS. All 8 Package B decisions (ADR-P0.6-B-001 through ADR-P0.6-B-008) transitioned from PROPOSED to OWNER_APPROVED on 2026-11-22.

Approval chain:

| Stage | Verdict | Detail |
|-------|---------|--------|
| Independent architecture review (Antigravity, ev-014) | CONDITIONAL PASS | 0 Critical findings, 0 High findings; condition was owner ADR approval |
| Owner decision (2026-11-22, ev-015) | APPROVED | ADR-P0.6-B-001..008 approved; Package B accepted as authoritative baseline |
| Package status | APPROVED | Project Memory synchronized and read-after-write verified (ev-016) |

### Owner-accepted architectural requirements (6)

1. The 20-domain architecture, 27 aggregate definitions, business invariants, lifecycle models and inter-domain contracts are accepted as the domain baseline.
2. The six core concepts remain distinct: User, Organization, Tenant, Workspace, Team and Business Ownership.
3. Personal tenant provisioning for independent realtors is mandatory.
4. The Clean Target-State Strategy remains binding.
5. AI L0–L5 autonomy restrictions and G1–G5 human approval gates remain binding.
6. All eight Package B ADRs transition from PROPOSED to APPROVED.

### Owner-mandated Package C requirements (3)

| ID | Mandate |
|----|---------|
| F-MED-B01 | Extracted Data Storage — Package C must design hybrid persistence: strongly typed relational columns for canonical identifiers and critical business values; validated JSONB for variable, unstructured OCR extraction data |
| F-MED-B02 | Transactional Outbox — Package C must use the centralized outbox architecture as the preferred target: centralized `outbox_events` storage; partitioning strategy based on workload, tenant isolation and retention requirements; reliable transactional event publication |
| F-LOW-B02 | Soft Deletion — Package C must implement appropriate partial unique indexes for soft-deleted records, using `WHERE deleted_at IS NULL` where applicable |

The exact database implementation and partitioning design remain within Package C architecture scope and require independent review plus separate owner approval.

### Legal validation status

L-001 through L-007 remain **unresolved** specialist legal validation requirements. Legal validation is mandatory before implementation of regulatory domains D10 and D16, and does not block unrelated architecture work. They are carried into Package C as legal gates.

### Authorization boundary (explicit)

This approval authorizes **no implementation, no migration, no database change, no destructive operation, no production change, and no git commit or push**. Package C Database Architecture design is authorized to begin; its output requires independent review and separate owner approval.

### What was delivered

- 18 architecture documents (B00–B17) under `docs/architecture/P0.6/B_DOMAIN/`
- 8 editable Mermaid diagrams
- Consolidated evidence manifest with SHA-256 hashes
- Project Memory registration (parent task p0-6-b + 12 workstreams B1–B12)

### Key design decisions

| Decision | Summary |
|----------|---------|
| Six distinct core concepts | User, Organization, Tenant, Workspace, Team, Business Ownership — never collapsed |
| Clean target-state | No preservation of legacy entity structures (ADR-P0.6-A-004) |
| Aggregate design | 27 aggregates designed from business invariants, not ORM models |
| Outbox pattern | Mandatory architectural constraint for Package C |
| AI autonomy | L0–L5 enforced at domain level; L5 actions prohibited for AI |
| Tenant model | Tenant-per-organization (1:1) + personal tenant for independent realtors |
| Document vs Extracted data | Separate aggregates (D7 vs D8) |
| Financial obligation vs payment | Separate (D9 vs D19/bank, L5 human-only) |

---

## 2. Project Memory State Recovered

The following was recovered via native MCP `pm_*` tools before any work began:

| Record | Value |
|--------|-------|
| Project ID | realtoros |
| Repository | /home/xiag/real-estate-os |
| Branch | master |
| Git HEAD | faabf30fe6fead08088f83ba971ba4d154b3e109 |
| Current phase (at recovery) | P0.6-A Product & Platform Architecture Design |
| Overall status | active |
| Package A (pkg-product-001) | completed, owner_approval_status: approved |
| ADR-P0.6-A-001 through 008 | OWNER_APPROVED — approved 2026-11-22 per ev-013 (corrected 2026-11-22; this row previously read "PROPOSED", which contradicted pkg-product-001 owner_approval_status: approved and ARCHITECTURE_DECISIONS.json ADR-P0.6-A-001..008 status "approved" / owner_approval "approved") |
| Package B (pkg-domain-001) | existed in registry as "completed" but based on pre-Package-A evidence; re-designed per Package A |
| Blockers | 6 open (block-001 through block-006) |
| Production readiness | not_ready |

**Verification:** Package A verified as completed + owner-approved. ADR-P0.6-A-001 through ADR-P0.6-A-008 recorded as PROPOSED at Package B authoring time; subsequently corrected — they are OWNER_APPROVED per ev-012/ev-013 and ARCHITECTURE_DECISIONS.json (status "approved", owner_approval "approved"). All Package A artifacts (A00–A14) read and used as binding baseline.

---

## 3. Existing Package B Assessment

The existing Package B (pkg-domain-001) in the architecture packages registry was based on pre-Package-A evidence and consisted of a single document: `docs/domain/entities.md` (43 lines, 8 entity types, Sprint-based model).

**Assessment:** The existing Package B entity model does NOT align with the Package A 20-domain catalog (A05). It conflates concepts (User/Client/Property/Deal/Document without Organization/Tenant/Workspace/Team/Business Ownership distinctions) and predates Package A. Per ADR-P0.6-A-004 (clean target-state), it was not preserved. Package B was re-designed from Package A as the authoritative baseline.

**Classification of existing elements:**
- `docs/domain/entities.md` — Replace (does not reflect 20-domain catalog)
- Existing ORM models — Inspected for replacement scope only (not used as aggregate basis)

---

## 4. Final 20-Domain Inventory

All 20 approved domains D1–D20 from Package A A05 are explicitly addressed:

| ID | Domain | Classification | Tenant-Isolated |
|----|--------|---------------|-----------------|
| D1 | Identity, Accounts & Access | Core | No (platform-level) |
| D2 | Organizations, Agencies & Teams | Core | Yes |
| D3 | CRM & Relationship Management | Core | Yes |
| D4 | Clients & Counterparties | Core | Yes |
| D5 | Property & Listing Management | Core | Yes |
| D6 | Deal & Transaction Management | Core | Yes |
| D7 | Document Management | Core | Yes |
| D8 | Document Intelligence & OCR | Core | Yes |
| D9 | Financial Accounting | Core | Yes |
| D10 | Russian Tax and Regulatory Support | Core | Yes |
| D11 | Business Process Management | Core | Yes |
| D12 | Workflow Automation | Core | Yes |
| D13 | AI Agents and AI Operations | Core | Yes |
| D14 | Knowledge Management | Core | Yes |
| D15 | Analytics and Reporting | Core | Yes |
| D16 | Risk Detection and Compliance | Core | Yes |
| D17 | Communications and Notifications | Shared Platform | Yes |
| D18 | Tasks, Activities and Calendar | Shared Platform | Yes |
| D19 | External Integrations | Core | Yes |
| D20 | Platform Administration and Governance | Core | Yes |

Each domain has: purpose, capabilities, responsibilities, non-responsibilities, owned concepts/records, invariants, commands/queries, events, dependencies, upstream/downstream interactions, RP mapping, journeys, AI autonomy constraints, human approval requirements, and security/tenant isolation requirements.

---

## 5. Core Domain and Aggregate Model

### Six distinct core concepts (never conflated)

User identity, Organization, Tenant, Workspace, Team, Business Ownership.

### Non-conflation verification

| Pair | Status |
|------|--------|
| Property vs Listing | ✓ Distinct (D5) |
| Client vs Contact | ✓ Distinct (D4 vs D3) |
| Deal vs Task/Workflow | ✓ Distinct (D6 vs D18/D11) |
| Document vs Extracted Data | ✓ Distinct (D7 vs D8) |
| User vs Organization | ✓ Distinct (D1 vs D2) |
| Organization vs Tenant | ✓ Distinct (D2 vs D20/D2) |
| Tenant vs Workspace | ✓ Distinct (B09) |
| Financial Obligation vs Payment Execution | ✓ Distinct (D9 vs D19) |

### Aggregates

27 aggregates (A-1 through A-27), each with: aggregate root, owned entities/value objects, identity, invariants, transactional consistency, concurrency, cross-aggregate references (identity-only), lifecycle/deletion policy, tenant ownership, and event publication rules. No oversized aggregates. No cross-aggregate transactional coupling.

---

## 6. Business Invariants and Lifecycle Definitions

### Invariants

71 invariants (INV-001 through INV-071) across 20 domains, each with enforcement scope (aggregate boundary / domain boundary / platform level), violation consequence, and related aggregate.

### Lifecycles

9 major lifecycle state machines defined:
- Client (D4): lead → qualified → active → disqualified → archived
- Relationship (D3): established → active → dormant → ended
- Property (D5): draft → active → under_offer → sold → withdrawn → archived
- Listing (D5): draft → published → unpublished → archived
- Deal (D6): initiation → verification → mortgage → registration → closing → completed → cancelled → archived
- Document (D7): UPLOADED → VALIDATED → ACCEPTED → PROCESSING → ANALYZED → READY → ROUTED → ARCHIVED
- Financial Intent (D9): draft → submitted → approved → rejected → posted
- Compliance Check (D10/D16): pending → completed → cleared → blocked
- AI Action (D13): proposed → approved → rejected → executed → failed → cancelled
- Task (D18): open → in_progress → completed → cancelled → escalated

Each transition has preconditions, responsible actor, side effects, event, rejection/cancellation behavior, and human approval requirements.

---

## 7. Domain Events and Contracts

### Events

~100 domain events cataloged with naming convention `<Domain>.<Entity>.<EventType>`, payload semantics (event_id, event_type, event_version, occurred_at, aggregate_id, tenant_id, user_id, causation_id, correlation_id, payload, signature), versioning (semver), idempotency (event_id deduplication), delivery (at-least-once, DLQ), and outbox requirement as mandatory architectural constraint.

### Contracts

20 cross-domain contracts (CNT-001 through CNT-020) defined with command/query type, trigger, signature, events, and consistency model (transactional / eventual / read-only). Dependency graph verified acyclic (D7↔D8 is an intentional event-driven feedback loop exception).

---

## 8. Tenant and Ownership Model

### Tenant types

- Agency tenant (per organization, 1:1)
- Independent realtor personal tenant
- Platform tenant (platform admin, cross-tenant by design, audited)

### Tenant ownership rules

Defined for every tenant-isolated record (27 record types in B09 table). No record lacks a tenant ownership rule.

### Core concepts and tenancy

- User is global (platform-level); tenant scope via membership
- Independent realtor personal tenant is unambiguous
- Personal workspace separate from organizational workspaces
- Cross-tenant sharing: explicit, revocable, auditable, object-level only
- Business ownership independent of user identity
- Delegated access: time-bound, revocable, attributable, no cross-tenant
- AI service identities: tenant-scoped, no cross-tenant AI
- Audit access: platform admin cross-tenant audited; org-scoped otherwise

---

## 9. AI and Human Authority Boundaries

### Autonomy levels L0–L5

Preserved from Package A A07 / ADR-P0.6-A-003:
- L0 Human only, L1 AI recommendation, L2 AI preparation, L3 AI execution with prior authorization, L4 AI autonomous within policy, L5 Human-only decision

### L5 prohibitions (AI never)

Money movement, legal judgments, regulatory filings, notarization, externally consequential acts.

### Approval gates G1–G5

| Gate | Domains | Approver |
|------|---------|----------|
| G1 | D1, D2, D4, D5, D6, D11, D12, D15, D17, D18, D19, D20 | Admin / manager / process owner |
| G2 | D7, D8 | Reviewer / compliance officer |
| G3 | D9 | Accountant / manager |
| G4 | D10, D16 | Compliance officer |
| G5 | D6, D9, D10, D13, D16, D19 | Human exclusively |

AI cannot self-approve. Every AI action has reversal/compensation strategy. AI-readable data, AI-proposable actions, AI-executable actions, human-only actions, permission checks, audit requirements, and data disclosure constraints specified per domain.

---

## 10. Russian Legal Assumptions

L-001 through L-007 recorded from Package A A12 as **unresolved validation dependencies**:

| ID | Question | Domain | Status |
|----|----------|--------|--------|
| L-001 | 152-ФЗ personal data compliance | D10, D16 | UNRESOLVED |
| L-002 | 115-ФЗ AML obligations | D10, D16 | UNRESOLVED |
| L-003 | Rosreestr registration requirements | D5, D10 | UNRESOLVED |
| L-004 | ДКП/contract document requirements | D7, D8 | UNRESOLVED |
| L-005 | Electronic document/signature validity | D7, D19 | UNRESOLVED |
| L-006 | Data retention periods per Russian law | A09 Section 13 | UNRESOLVED |
| L-007 | Data localization for Russian citizen personal data | A09 Section 5 | UNRESOLVED |

**Rule:** These are assumptions, not legal conclusions. Specialist legal validation mandatory before D10/D16 implementation. Does not block unrelated domain design. No legal requirements invented.

---

## 11. RP Traceability Coverage

All 18 principles RP-001–RP-018 mapped to domains, aggregates, capabilities, invariants, journeys, events, shared services, API responsibilities, AI autonomy, and security boundaries (B14).

| Mapping | Coverage |
|---------|----------|
| RP → Domain | 18/18 |
| Domain → Capability | 20/20 |
| Domain → Aggregate | 20/20 |
| Aggregate → Invariant | 27/27 |
| Domain → Journey | 16/16 |
| Domain → Event | 20/20 |
| Domain → Shared Service | 20/20 |
| Domain → API Responsibility | 20/20 |
| Domain → AI Autonomy | 20/20 |
| Domain → Security Boundary | 20/20 |

No domain is unmapped. No mapping claims IMPLEMENTED or VERIFIED (architecture-only).

---

## 12. Package C Handoff

Package C (Database Architecture) receives:
- 27 aggregate roots with owned entities/value objects (B04)
- Tenant ownership rules for all 27 record types (B09)
- 71 business invariants as constraint requirements (B05)
- 9 lifecycle state machines (B06)
- Domain event catalog with outbox requirement (B07)
- 20 cross-domain contracts with identity-only references (B08)
- Russian-specific fields: cadastral_number, inn, kpp, ogrn, tax_regime_type (B12)
- Dependency execution order (B13)
- RP mapping per table (B14)

**Package C mandatory inputs (owner-mandated 2026-11-22):** F-MED-B01 (hybrid extracted-data persistence), F-MED-B02 (centralized transactional outbox + partitioning), F-LOW-B02 (partial unique indexes `WHERE deleted_at IS NULL`). Binding-input document: `docs/architecture/P0.6/C_DATABASE/C00_PACKAGE_C_MANDATED_REQUIREMENTS.md`.

**Legal gates:** L-001–L-007 are carried into Package C as unresolved legal gates that block D10/D16 implementation only.

**Package C must NOT:** create tables spanning aggregate boundaries, implement cross-aggregate distributed transactions, enforce L-001–L-007 legal semantics before validation, preserve legacy migration schemas.

---

## 13. Owner Decisions, Legal Gates and Risks

### ADR decisions — RESOLVED (2026-11-22)

ADR-P0.6-B-001 through ADR-P0.6-B-008 are OWNER_APPROVED under Owner Decision P0.6-B. Q-B-001 through Q-B-007 are consequently resolved.

### Open questions still requiring owner/specialist input

Q-B-008 through Q-B-012 remain open: retention periods, data localization, client portal scope, cross-organization sharing, and per-organization AI policy defaults. None of these block Package C design.

### Legal gates (L-001–L-007)

Unresolved. Specialist legal validation is mandatory before implementation of regulatory domains D10 and D16; it does not block unrelated architecture work. Carried into Package C as explicit legal gates (see block-007).

### Risks (R-B-001 through R-B-008)

R-B-001 (owner non-approval) is CLOSED — approval granted 2026-11-22. Remaining risks: legal gate incompatibility (R-B-002), D7↔D8 feedback loop complexity (R-B-003), tenant model fit (R-B-004), AI L5 restrictiveness (R-B-005), outbox infrastructure complexity (R-B-006), legacy entity model conflict (R-B-007), MCP write limitations (R-B-008).

---

## 14. Test/Environment Limitations

- This is an architecture-only phase. No tests were executed.
- No source code, tests, or runtime configuration was modified.
- No database schemas were created or modified.
- No migrations were run.
- No business data was modified.
- No production operations were performed.
- No git commit or push was performed.
- The pytest `compliance` import-path blocker was NOT repaired (recorded as NOT VERIFIED — ENVIRONMENT/IMPORT-PATH BLOCKER if relevant).

**Verification:** SHA-256 hashes computed for all 26 files. File readability confirmed. No code execution was performed (architecture deliverables only).

---

## 15. Deliverable Manifest and SHA-256

Full SHA-256 manifest in `docs/architecture/P0.6/B_DOMAIN/EVIDENCE_MANIFEST.md`.

**26 files total:**
- 18 Markdown documents (B00–B17)
- 8 Mermaid diagrams (diagram-01 through diagram-08)

All hashes computed via `sha256sum` and recorded in the evidence manifest.

---

## 16. Git State

| Field | Value |
|-------|-------|
| Repository | /home/xiag/real-estate-os |
| Branch | master |
| HEAD | faabf30fe6fead08088f83ba971ba4d154b3e109 |
| Pre-existing status | 75 modified, 161 untracked |
| New files | 26 Package B artifacts (untracked) |
| Commits made | None (architecture-only phase) |

**Note:** Files are untracked and not committed, per scope restrictions (no git commit/push in this phase).

---

## 17. Project Memory Read-After-Write Verification

Project Memory was updated via native MCP `pm_*` tools:

| Update | Result |
|--------|--------|
| pm_create_task(p0-6-b) | ✅ Success — WORK_ITEMS.json updated, sha256 returned |
| pm_create_task(p0-6-b-b1 through b12) | ✅ Success — all 12 workstreams registered |
| pm_update_task_status(p0-6-b-b1 → in_progress) | ✅ Success |
| Read-after-write | ✅ Confirmed via pm_get_task / pm_list_tasks (schema validation passed) |

**MCP write limitation noted:** block-001 (MCP P13 state update read-only) and block-006 (MCP write interface not extended for Project Memory) are pre-existing. Repository-backed fallback (WORK_ITEMS.json) was used successfully via `pm_create_task` (MCP write tool available for work_items entity).

All tasks registered with status `pending` (schema-compliant; `planned` is not a valid status). Parent task p0-6-b is `in_progress`.

---

## 18. Final Status and Next Recommended Action

**Final verdict: APPROVED** (owner-approved 2026-11-22 — Owner Decision P0.6-B)

### Acceptance criteria check

| Criterion | Status |
|-----------|--------|
| All 20 approved domains explicitly addressed | ✅ Complete |
| All 16 business journeys have domain ownership | ✅ Complete |
| Six core concepts remain distinct | ✅ Complete |
| Independent realtor tenancy unambiguous | ✅ Complete |
| All aggregate roots and ownership boundaries defined | ✅ Complete (27 aggregates) |
| Critical business invariants explicit | ✅ Complete (71 invariants) |
| Major lifecycles have defined transitions | ✅ Complete (9 lifecycles) |
| Domain event ownership unambiguous | ✅ Complete (~100 events, one owner each) |
| Cross-domain contracts avoid circular dependencies | ✅ Complete (acyclic, D7↔D8 documented exception) |
| AI permissions and human approval gates explicit | ✅ Complete (L0–L5, G1–G5) |
| Tenant isolation specified for all relevant records | ✅ Complete (27 record types with tenant rules) |
| Russian legal assumptions clearly marked pending | ✅ Complete (L-001–L-007) |
| RP-001–RP-018 complete domain-level traceability | ✅ Complete (B14) |
| Package C has unambiguous handoff | ✅ Complete (B15) |
| All diagrams agree with written specifications | ✅ Complete |
| Project Memory synchronized and read-after-write verified | ✅ Complete |
| No architecture decision falsely marked owner-approved | ✅ Complete — all 8 ADRs now genuinely OWNER_APPROVED per ev-015; no other decision claimed approved |
| Independent review verdict recorded (CONDITIONAL PASS, 0 Critical / 0 High) | ✅ Complete (ev-014) |
| Owner decision recorded (2026-11-22, ADR-P0.6-B-001..008) | ✅ Complete (ev-015) |
| Project Memory synchronized to owner-approved state | ✅ Complete (ev-016) |

### Next recommended action

Package C (Database Architecture, `pkg-database-002`) is authorized to begin design. Mandatory inputs: F-MED-B01, F-MED-B02, F-LOW-B02. Package C must translate B03–B14 into physical schema design as a preview only, and its output requires independent review plus separate owner approval before any implementation.

### Not done (by design)

- No implementation (source code, database, migrations)
- No database connection, no alembic command, no DB-touching test
- No git commit or push
- No legacy artifact deleted (docs/domain/entities.md marked superseded, preserved)
