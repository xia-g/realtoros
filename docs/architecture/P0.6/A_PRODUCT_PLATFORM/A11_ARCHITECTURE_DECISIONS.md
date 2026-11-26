# A11 — Architecture Decisions

**Package:** P0.6-A — Product & Platform Architecture  
**Artifact:** A11  
**Status:** Draft (PROPOSED — pending owner review)  
**Mode:** Architecture design only — no implementation

---

## 1. Purpose

Register all material architecture decisions with ID, context, problem, options, decision, rationale, consequences, alternatives, RP principles, affected packages, and status.

**Governance:** Hermes may recommend decisions. Only the owner can approve material product and architecture decisions. All decisions below are PROPOSED pending owner approval.

---

## 2. Decision Register

### ADR-P0.6-A-001: Unified Product Platform (Not CRM/Catalog/etc.)

| Field | Value |
|-------|-------|
| Decision ID | ADR-P0.6-A-001 |
| Title | Unified Product Platform |
| Context | Owner decision 3.4 states REALTOROS must be a unified intelligent operating platform, not merely a CRM, listing catalog, deal tracker, document archive, chatbot, or AI wrapper. |
| Problem | The current implementation risks evolving into a collection of point capabilities without a unifying product architecture. |
| Options considered | (a) CRM-first platform; (b) Listing-catalog-first; (c) Unified operating platform (selected) |
| Decision | REALTOROS is a unified intelligent operating platform for real estate business operations. |
| Rationale | Binding owner decision 3.4; aligns with RP-001 (Unified Platform). |
| Consequences | All 20 domains (A05) are in scope; shared platform services (A08) are required; no single-purpose product positioning. |
| Alternatives rejected | CRM-first, catalog-first — would violate owner decision 3.4. |
| RP principles | RP-001 (primary), RP-016 |
| Affected packages | A, B, C, D, E, F, G, H, I, J |
| Status | PROPOSED (reflects owner decision 3.4 — owner confirmation requested) |

### ADR-P0.6-A-002: Russian Market Focus (Not International)

| Field | Value |
|-------|-------|
| Decision ID | ADR-P0.6-A-002 |
| Title | Russian Market Focus |
| Context | Owner decision 3.1: REALTOROS serves the Russian real estate market; international expansion is not a current requirement. |
| Problem | Avoid building internationalization features (multi-currency, multi-legal-jurisdiction) that add complexity without current business value. |
| Options considered | (a) International-ready from day 1; (b) Russian-only now, international later (selected) |
| Decision | Design for the Russian market only; internationalization is explicitly out of scope for the target architecture. |
| Rationale | Binding owner decision 3.1; avoids premature complexity (RP-016 extensibility without premature abstraction). |
| Consequences | Tax regimes (D10) are Russian-specific; document standards (ДКП) are Russian; language is Russian; no multi-currency or multi-jurisdiction support. |
| Alternatives rejected | International-ready — violates owner decision 3.1 and adds premature complexity. |
| RP principles | RP-009 (primary), RP-001 |
| Affected packages | A, B, C, D, E, G |
| Status | PROPOSED (reflects owner decision 3.1 — owner confirmation requested) |

### ADR-P0.6-A-003: Hybrid AI Autonomy Model

| Field | Value |
|-------|-------|
| Decision ID | ADR-P0.6-A-003 |
| Title | Hybrid AI Autonomy Model |
| Context | Owner decision 3.3: AI autonomously performs authorized low-risk repeatable operations; sensitive/legal/financial/extern consequential/ambiguous/irreversible actions require human authorization; every consequential AI action attributable, auditable, governed by permissions. |
| Problem | Define how AI integrates into the platform without violating human accountability or creating uncontrolled automated actions. |
| Options considered | (a) Full AI autonomy; (b) Human-only (no AI); (c) Hybrid AI autonomy with levels L0–L5 (selected) |
| Decision | Hybrid AI autonomy model with six autonomy levels (L0 human-only through L5 human-only decision); AI recommendation/preparation/execution-with-prior-auth/autonomous-within-policy/human-only modes separated. |
| Rationale | Binding owner decision 3.3; aligns with RP-012 (Hybrid AI Autonomy) and RP-013 (Human Control and Accountability). |
| Consequences | AI permission model required; AI audit trail required; human approval gates for financial/legal/PII/external; AI policy per organization; L5 prohibitions (money movement, legal judgments, regulatory filings, notarization). |
| Alternatives rejected | Full autonomy — violates RP-013 and owner decision 3.3. Human-only — wastes AI potential, violates RP-012. |
| RP principles | RP-012 (primary), RP-013, RP-017 |
| Affected packages | A, D, E, G |
| Status | PROPOSED |

### ADR-P0.6-A-004: Clean Target-State (No Legacy Preservation)

| Field | Value |
|-------|-------|
| Decision ID | ADR-P0.6-A-004 |
| Title | Clean Target-State |
| Context | Owner decision 3.5: no requirement to preserve obsolete implementation patterns, legacy data, or unnecessary backward compatibility; no compatibility requirements without clear business/legal justification. |
| Problem | Current schema and migration history (alembic head 068) may constrain the target architecture if preserved. |
| Options considered | (a) Full backward compatibility with current migrations; (b) Clean target-state redesign (selected) |
| Decision | Design the correct target architecture without being constrained by the current schema or migration history. No compatibility requirements introduced without clear business/legal justification. |
| Rationale | Binding owner decision 3.5. |
| Consequences | Package C (Database Architecture) will design canonical schema independently of migration history; existing migrations are evidence, not constraints. |
| Alternatives rejected | Full backward compatibility — violates owner decision 3.5. |
| RP principles | RP-003 (primary), RP-016 |
| Affected packages | A, B, C |
| Status | PROPOSED (reflects owner decision 3.5 — owner confirmation requested) |

### ADR-P0.6-A-005: Modular Monolith (No Premature Microservices)

| Field | Value |
|-------|-------|
| Decision ID | ADR-P0.6-A-005 |
| Title | Modular Monolith |
| Context | Avoid premature infrastructure complexity; A03 explicitly states avoid premature microservices decomposition. |
| Problem | Determine deployment unit granularity for the target architecture. |
| Options considered | (a) Microservices from day 1; (b) Modular monolith with clear domain boundaries, independently deployable later if needed (selected) |
| Decision | Design as a modular monolith with logical domain boundaries (per B, Domain Architecture) that can be independently deployed later if operational needs justify. |
| Rationale | Owner decision 3.5 (no unnecessary abstraction); avoids infrastructure complexity without demonstrated need. |
| Consequences | Single codebase; logical domain separation preserved; service boundaries can be extracted later without product-architecture changes. |
| Alternatives rejected | Microservices from day 1 — premature complexity, violates owner decision 3.5. |
| RP principles | RP-001, RP-016 |
| Affected packages | A, D, H |
| Status | PROPOSED |

### ADR-P0.6-A-006: Distinct User/Organization/Tenant/Workspace/Team Concepts

| Field | Value |
|-------|-------|
| Decision ID | ADR-P0.6-A-006 |
| Title | Six Distinct Core Concepts |
| Context | A04 requires distinguishing user identity, organization, tenant, workspace, team, business ownership — not collapsing into one entity. |
| Problem | Current implementation may conflate user/organization/tenant; multiple memberships and personal-vs-organizational separation are required. |
| Options considered | (a) Single identity/org entity; (b) Six distinct concepts with explicit relationships (selected) |
| Decision | Six distinct concepts: User identity, Organization, Tenant, Workspace, Team, Business Ownership. User can belong to multiple organizations; personal workspace separate from organizational workspaces; tenant = data isolation boundary per organization. |
| Rationale | Supports RP-002 (multi-level audience), RP-004 (relationship management), RP-017 (security/tenant isolation); enables multiple memberships and cross-organization collaboration. |
| Consequences | More complex data model (memberships, workspaces, tenants); application must enforce workspace context and per-membership permissions. |
| Alternatives rejected | Single entity — cannot support multiple memberships, personal-vs-org separation, or cross-organization collaboration. |
| RP principles | RP-002, RP-004, RP-017 |
| Affected packages | A, B, C, D, F, G |
| Status | PROPOSED |

### ADR-P0.6-A-007: Shared Platform Services Catalog

| Field | Value |
|-------|-------|
| Decision ID | ADR-P0.6-A-007 |
| Title | Shared Platform Services |
| Context | Multiple domains need common capabilities (search, notifications, tasks, files, audit, workflow, permissions, events, reference data, knowledge, reporting, AI context). |
| Problem | Avoid duplicating cross-cutting capabilities in every domain. |
| Options considered | (a) Each domain implements its own; (b) Shared platform services catalog (selected) |
| Decision | 12 shared platform services (S1–S12) provided as platform services; business domains consume them via interfaces. |
| Rationale | RP-001 (Unified Platform); avoids duplication; consistent behavior across domains. |
| Consequences | Platform services must be built before domains can fully depend on them; domain-service interface contracts required. |
| Alternatives rejected | Per-domain duplication — violates DRY and RP-001; inconsistent behavior. |
| RP principles | RP-001, RP-018 |
| Affected packages | A, C, D, E, G |
| Status | PROPOSED |

### ADR-P0.6-A-008: AI Prohibited Actions (L5 Human-Only)

| Field | Value |
|-------|-------|
| Decision ID | ADR-P0.6-A-008 |
| Title | AI Prohibited Actions |
| Context | Financial, legal, personal-data, and externally consequential actions require human authorization (owner decision 3.3). |
| Problem | Define explicit boundaries where AI must never act autonomously. |
| Options considered | (a) AI may act with high confidence; (b) Explicit prohibited action list enforced at platform level (selected) |
| Decision | AI is prohibited from: money movement, legal judgments, regulatory filings, notarization, and any externally consequential act without human authorization. These are L5 human-only. |
| Rationale | RP-012, RP-013; owner decision 3.3; protects against unauthorized financial/legal acts. |
| Consequences | Platform must enforce L5 prohibitions at the action-authorization level; AI cannot bypass. |
| Alternatives rejected | Confidence-based autonomy — insufficient for financial/legal safety; violates RP-013. |
| RP principles | RP-012, RP-013 |
| Affected packages | A, D, E, G |
| Status | PROPOSED |

---

## 3. Decision Status Summary

| Decision ID | Status | Owner Approval Required |
|-------------|--------|------------------------|
| ADR-P0.6-A-001 | PROPOSED | Yes |
| ADR-P0.6-A-002 | PROPOSED | Yes |
| ADR-P0.6-A-003 | PROPOSED | Yes |
| ADR-P0.6-A-004 | PROPOSED | Yes |
| ADR-P0.6-A-005 | PROPOSED | Yes |
| ADR-P0.6-A-006 | PROPOSED | Yes |
| ADR-P0.6-A-007 | PROPOSED | Yes |
| ADR-P0.6-A-008 | PROPOSED | Yes |

All 8 decisions are PROPOSED. None are owner-approved yet.

---

## 4. Principles Addressed (This Artifact)

RP-001 through RP-018 (via decision mappings); RP-018 (End-to-End Implementation Traceability) directly via this decision register.

---

## 5. Packages Responsible

- **A (this package):** Decision register (this artifact).
- **Owner:** Approves or rejects each PROPOSED decision.
