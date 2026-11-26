# B00 — Domain Architecture Overview

**Package:** P0.6-B — Domain Architecture Alignment & Consolidation  
**Artifact:** B00  
**Package ID:** pkg-domain-001  
**Phase:** P0.6-B  
**Mode:** Architecture design only — no implementation  
**Status:** APPROVED (owner-approved 2026-11-22 — Owner Decision P0.6-B)

---

## 1. Purpose

This document is the consolidated entry point for Package B — the REALTOROS Domain Architecture. It establishes a complete, internally consistent domain model that becomes the authoritative foundation for:

- Package C — Database Architecture
- Package D — Backend Architecture
- Package E — AI Architecture
- Package F — Frontend Architecture
- Package G — Security Architecture
- Package H — Infrastructure Architecture
- Package I — Testing Architecture

This is not a superficial review of existing documents. Existing domain specifications were inspected, contradictions identified, incomplete or obsolete elements redesigned, and one authoritative target-state architecture produced.

The approved Package A (pkg-product-001) is binding. Package B turns Package A's product foundation into a precise, coherent, implementable domain architecture.

---

## 2. Binding Baseline — Package A

Package A (pkg-product-001) is completed and owner-approved. Its artifacts are the mandatory starting point:

| Package A Artifact | File | Role in Package B |
|---|---|---|
| A00 Product & Platform Architecture | `docs/architecture/P0.6/A_PRODUCT_PLATFORM/A00_PRODUCT_PLATFORM_ARCHITECTURE.md` | Consolidated product architecture context |
| A01 Product Vision & Positioning | `.../A01_PRODUCT_VISION_AND_POSITIONING.md` | Product mission, boundaries, differentiation |
| A02 Users & Market Operating Model | `.../A02_USERS_AND_MARKET_OPERATING_MODEL.md` | User/stakeholder landscape |
| A03 Platform Context & Boundaries | `.../A03_PLATFORM_CONTEXT_AND_BOUNDARIES.md` | Platform scope, external actors, trust boundaries |
| A04 Organization, Tenant & User Model | `.../A04_ORGANIZATION_TENANT_USER_MODEL.md` | Six distinct core concepts; memberships; workspaces |
| A05 Product Capability Map | `.../A05_PRODUCT_CAPABILITY_MAP.md` | 20 domains D1–D20; shared services S1–S12 |
| A06 End-to-End Business Capabilities | `.../A06_END_TO_END_BUSINESS_CAPABILITIES.md` | 16 journeys J1–J16 |
| A07 AI Autonomy & Operating Model | `.../A07_AI_AUTONOMY_AND_OPERATING_MODEL.md` | L0–L5 autonomy; human approval gates |
| A08 Shared Platform Services | `.../A08_SHARED_PLATFORM_SERVICES.md` | S1–S12 shared platform services |
| A09 Security, Trust & Governance | `.../A09_SECURITY_TRUST_AND_GOVERNANCE.md` | Tenant isolation, permissions, audit, Russian legal |
| A10 RP Traceability Matrix | `.../A10_RP_TRACEABILITY_MATRIX.md` | RP-001–RP-018 → package mapping |
| A11 Architecture Decisions | `.../A11_ARCHITECTURE_DECISIONS.md` | ADR-P0.6-A-001 through ADR-P0.6-A-008 |
| A12 Open Questions & Assumptions | `.../A12_OPEN_QUESTIONS_AND_ASSUMPTIONS.md` | L-001–L-007 legal validation dependencies |
| A13 Cross-Package Dependencies | `.../A13_CROSS_PACKAGE_DEPENDENCIES.md` | Package B–J dependency graph |
| A14 Acceptance Criteria | `.../A14_ACCEPTANCE_CRITERIA.md` | Package A acceptance gate |

### Binding decisions from Package A

- **ADR-P0.6-A-001:** Unified Product Platform (not CRM/catalog/etc.)
- **ADR-P0.6-A-002:** Russian Market Focus
- **ADR-P0.6-A-003:** Hybrid AI Autonomy Model (L0–L5)
- **ADR-P0.6-A-004:** Clean Target-State (no legacy preservation)
- **ADR-P0.6-A-005:** Modular Monolith (no premature microservices)
- **ADR-P0.6-A-006:** Six Distinct Core Concepts
- **ADR-P0.6-A-007:** Shared Platform Services Catalog (S1–S12)
- **ADR-P0.6-A-008:** AI Prohibited Actions (L5 human-only)

All 8 ADRs are OWNER_APPROVED (2026-11-22, Owner Decision P0.6-B). Package B is the authoritative Domain Architecture baseline.

---

## 3. Six Distinct Core Concepts

Package A (A04, ADR-P0.6-A-006) requires these six concepts remain **distinct** and are never collapsed:

| Concept | Definition | Key Attribute |
|---|---|---|
| User identity | Natural person with personal account/credentials | `user_id` |
| Organization | Legal/business entity (agency, brokerage, team-as-org) | `organization_id` |
| Tenant | Data-isolation boundary | `tenant_id` |
| Workspace | Personal or organizational container for work | `workspace_id` |
| Team | Grouping of users within an organization | `team_id` |
| Business Ownership | Legal/operational owner of a record | Owner reference + organization reference |

**Supporting rules:**
- Multiple organization memberships per user supported.
- Personal workspace for independent realtors.
- Business ownership independent of user identity.
- Uniform tenant isolation.
- Personal tenant identity for independent professionals.

---

## 4. Domain Catalog (D1–D20) and Shared Services (S1–S12)

The 20 functional domains from Package A A05:

| ID | Domain | Classification |
|----|--------|---------------|
| D1 | Identity, Accounts & Access | Core |
| D2 | Organizations, Agencies & Teams | Core |
| D3 | CRM & Relationship Management | Core |
| D4 | Clients & Counterparties | Core |
| D5 | Property & Listing Management | Core |
| D6 | Deal & Transaction Management | Core |
| D7 | Document Management | Core |
| D8 | Document Intelligence & OCR | Core |
| D9 | Financial Accounting | Core |
| D10 | Russian Tax and Regulatory Support | Core |
| D11 | Business Process Management | Core |
| D12 | Workflow Automation | Core |
| D13 | AI Agents and AI Operations | Core |
| D14 | Knowledge Management | Core |
| D15 | Analytics and Reporting | Core |
| D16 | Risk Detection and Compliance | Core |
| D17 | Communications and Notifications | Shared Platform |
| D18 | Tasks, Activities and Calendar | Shared Platform |
| D19 | External Integrations | Core |
| D20 | Platform Administration and Governance | Core |

The 12 shared platform services from Package A A08:

| ID | Service |
|----|---------|
| S1 | Unified Search |
| S2 | Notifications |
| S3 | Tasks & Activities |
| S4 | File & Document Infrastructure |
| S5 | Audit Trail |
| S6 | Workflow Engine |
| S7 | Permissions |
| S8 | Event & Integration Mechanisms |
| S9 | Shared Reference Data |
| S10 | Knowledge Retrieval |
| S11 | Reporting & Analytics |
| S12 | AI Context Management |

---

## 5. Business Journeys (J1–J16)

All 16 end-to-end journeys from Package A A06 are preserved and validated:

| ID | Journey | Primary Domains |
|----|---------|----------------|
| J1 | Professional Onboarding (Independent Professional) | D1, D2, D3, D4, D13, D17 |
| J2 | Organization Creation | D2, D10, D19 |
| J3 | Team Formation | D2, D11 |
| J4 | Lead Acquisition | D3, D4, D18, D17 |
| J5 | Client Qualification | D3, D4, D10, D18 |
| J6 | Relationship Development | D3, D5, D18 |
| J7 | Property Acquisition and Listing | D5, D7, D8, D19 |
| J8 | Property Matching | D4, D5, D13, D3, D17 |
| J9 | Deal Initiation | D6, D11, D2, D18, D17 |
| J10 | Negotiation and Transaction Coordination | D3, D6, D7, D8, D16, D12, D17 |
| J11 | Document Preparation and Verification | D7, D8, D6 |
| J12 | Financial Tracking | D9, D19, D15 |
| J13 | Legal and Regulatory Checks | D16, D19, D10 |
| J14 | Transaction Completion | D6, D19, D7, D9 |
| J15 | Post-Transaction Relationship Management | D3, D17, D4, D18 |
| J16 | Management and Performance Analysis | D15, D6, D9, D16, D11, D2 |

---

## 6. AI Governance Baseline

Preserved from Package A A07 / ADR-P0.6-A-003 / ADR-P0.6-A-008:

- **Autonomy levels:** L0 Human-only, L1 AI recommendation, L2 AI preparation, L3 AI execution with prior authorization, L4 AI autonomous execution within granted policy, L5 Human-only decision.
- **L5 prohibitions (AI never acts):** money movement, legal judgments, regulatory filings, notarization, externally consequential acts.
- **G1–G5 human approval gates:** AI cannot receive implicit domain authority merely because it can execute a technical operation. Every consequential AI action is attributable, auditable, governed by permissions.

---

## 7. Permanent Principles (RP-001–RP-018)

All 18 principles remain binding. Every domain in Package B has explicit RP traceability (see B14).

RP-001 Unified Platform · RP-002 Multi-level Market Audience · RP-003 Unified Data Model · RP-004 Relationship Management · RP-005 Property Management · RP-006 Transaction Lifecycle Management · RP-007 Document Management and Intelligence · RP-008 Financial Accounting · RP-009 Russian Legal and Regulatory Alignment · RP-010 Unified Knowledge Base · RP-011 Intelligent Analysis and Risk Detection · RP-012 Hybrid AI Autonomy · RP-013 Human Control and Accountability · RP-014 Business Process Automation · RP-015 Management Transparency · RP-016 Business-Domain Extensibility · RP-017 Security and Tenant Isolation · RP-018 End-to-End Implementation Traceability.

---

## 8. Clean Target-State Rule (ADR-P0.6-A-004)

- Design the desired target domain model.
- Do not preserve legacy entity structures for compatibility.
- Do not design around obsolete migrations.
- Do not carry forward redundant or conflicting abstractions.
- Existing code may be inspected to identify migration and replacement scope only.
- Record what should be removed or replaced in a future controlled implementation plan.

---

## 9. Scope Restrictions (Architecture-Only)

**Allowed:**
- Read source code and existing architecture (evidence of current state only).
- Analyze current database schemas read-only.
- Create and update architecture documentation.
- Create editable Mermaid diagrams.
- Update Project Memory through authorized native MCP tools.
- Register tasks, progress, blockers, decisions and evidence.

**Not allowed:**
- Modify backend or frontend source code.
- Modify tests or runtime configuration.
- Create or modify database schemas.
- Run migrations.
- Modify business data.
- Perform production operations.
- Commit or push Git changes.

---

## 10. Package B Artifact Inventory

| # | Artifact | File | Purpose |
|---|----------|------|---------|
| B00 | Domain Architecture Overview | `B00_DOMAIN_ARCHITECTURE_OVERVIEW.md` | Consolidated entry point (this document) |
| B01 | Domain Inventory | `B01_DOMAIN_INVENTORY.md` | All 20 domains defined |
| B02 | Domain Boundaries | `B02_DOMAIN_BOUNDARIES.md` | Responsibility boundaries, non-responsibilities |
| B03 | Core Domain Model | `B03_CORE_DOMAIN_MODEL.md` | Conceptual model independent of DB |
| B04 | Aggregate Catalog | `B04_AGGREGATE_CATALOG.md` | Aggregate roots, consistency boundaries |
| B05 | Business Invariants | `B05_BUSINESS_INVARIANTS.md` | Critical invariants per domain |
| B06 | Lifecycle State Machines | `B06_LIFECYCLE_STATE_MACHINES.md` | State machines for major objects |
| B07 | Domain Event Catalog | `B07_DOMAIN_EVENT_CATALOG.md` | Event catalog, naming, ownership |
| B08 | Inter-Domain Contracts | `B08_INTER_DOMAIN_CONTRACTS.md` | Cross-domain command/query contracts |
| B09 | Tenancy and Ownership Model | `B09_TENANCY_AND_OWNERSHIP_MODEL.md` | Tenant ownership, isolation rules |
| B10 | AI Domain Interaction Matrix | `B10_AI_DOMAIN_INTERACTION_MATRIX.md` | AI/human boundaries per domain |
| B11 | Domain Security Model | `B11_DOMAIN_SECURITY_MODEL.md` | Domain-level security and isolation |
| B12 | Russian Real Estate Domain Rules | `B12_RUSSIAN_REAL_ESTATE_DOMAIN_RULES.md` | Russian regulatory domain rules |
| B13 | Domain Dependency Map | `B13_DOMAIN_DEPENDENCY_MAP.md` | Domain dependency graph |
| B14 | RP Traceability Matrix | `B14_RP_TRACEABILITY_MATRIX.md` | RP → Domain mappings |
| B15 | Package C Handoff | `B15_PACKAGE_C_HANDOFF.md` | Handoff specification to Package C |
| B16 | Domain Architecture Decisions | `B16_DOMAIN_ARCHITECTURE_DECISIONS.md` | Decision register (OWNER_APPROVED 2026-11-22) |
| B17 | Open Questions and Risks | `B17_OPEN_QUESTIONS_AND_RISKS.md` | Open assumptions and risks |

---

## 11. Diagrams

Editable Mermaid source diagrams:

| Diagram | File | Purpose |
|---------|------|---------|
| Domain context map | `diagram-01-domain-context.mmd` | Platform scope, domains, external actors |
| Domain dependency graph | `diagram-02-domain-dependency.mmd` | D1–D20 dependency graph |
| Core conceptual model | `diagram-03-core-conceptual-model.mmd` | Six concepts, domain entities, relationships |
| Aggregate ownership map | `diagram-04-aggregate-ownership.mmd` | Aggregate roots, owned entities, tenant ownership |
| Business lifecycle overview | `diagram-05-business-lifecycle.mmd` | Lifecycle state machines |
| Domain event interaction map | `diagram-06-domain-events.mmd` | Event flow between domains |
| Tenant and ownership relationship model | `diagram-07-tenant-ownership.mmd` | Tenant, org, workspace, team, business ownership |
| AI and human approval boundaries | `diagram-08-ai-human-boundaries.mmd` | AI autonomy levels, human approval gates |

---

## 12. Consolidated Report

`P0_6_B_DOMAIN_ARCHITECTURE_REPORT.md` at repository root — executive summary and final verdict.

---

## 13. Evidence Manifest

SHA-256 hashes for all deliverables recorded in the evidence manifest.

---

## 14. Status

**Final status:** `READY_FOR_INDEPENDENT_REVIEW` (not APPROVED). Owner approval follows independent Antigravity review.

No architecture decision is falsely marked owner-approved. All 8 Package B decisions are OWNER_APPROVED per Owner Decision P0.6-B (2026-11-22).
