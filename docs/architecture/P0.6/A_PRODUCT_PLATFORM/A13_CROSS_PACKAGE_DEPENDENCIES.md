# A13 — Cross-Package Dependencies

**Package:** P0.6-A — Product & Platform Architecture  
**Artifact:** A13  
**Status:** Draft (PROPOSED — pending owner review)  
**Mode:** Architecture design only — no implementation

---

## 1. Purpose

Document dependencies between package A (Product & Platform Architecture) and packages B–J. This defines execution order and what each downstream package must consume from A.

---

## 2. Architecture Package Overview

| Package ID | Name | Status | Depends On A? |
|------------|------|--------|---------------|
| pkg-product-001 | Product & Platform Architecture | In progress (this package) | — |
| pkg-domain-001 | Domain Architecture | Completed | Yes |
| pkg-database-001 | Database Architecture | Completed | Yes |
| pkg-backend-001 | Backend Architecture | Completed | Yes |
| pkg-ai-001 | AI Architecture | Completed | Yes |
| pkg-frontend-001 | Frontend Architecture | Completed | Yes |
| pkg-security-001 | Security & Compliance Architecture | Completed | Yes |
| pkg-infrastructure-001 | Infrastructure & Deployment Architecture | Planned | Yes |
| pkg-testing-001 | Testing & Quality Architecture | Completed | Yes |
| pkg-governance-001 | Project Execution & Governance Architecture | In progress | Yes |

**Note:** Packages B–G and I are marked completed based on current implementation evidence. However, since A (Product & Platform Architecture) was not previously completed, those packages were designed without a consolidated product architecture. This package (A) is the **first** in the architecture-first program. Downstream packages B–J should be re-reviewed against A to ensure consistency. Package H (Infrastructure) and J (Governance) are not yet completed and will consume A directly.

---

## 3. Dependencies From A to Downstream Packages

| Downstream Package | What It Consumes From A | Key A Artifacts | Dependency Nature |
|-------------------|------------------------|-----------------|-------------------|
| B (Domain Architecture) | User types, org/tenant/workspace model, capability domains, business journeys | A02, A04, A05, A06 | Domain entities must reflect A's models |
| C (Database Architecture) | Tenant isolation, org-to-tenant mapping, unified data model, clean target-state | A04, A05, ADR-004 | Schema must implement tenant isolation and distinct concepts |
| D (Backend Architecture) | API boundaries, authz/RBAC, AI action authorization, shared platform services | A03, A05, A07, A08, A11 | APIs must implement permissions, AI approval gates, service consumption |
| E (AI Architecture) | AI autonomy model, prohibited actions, AI context, human approval | A07, A08 (S12), A11 (ADR-003, ADR-008) | AI agents must enforce autonomy levels and prohibitions |
| F (Frontend Architecture) | User-type UIs, client portal, workspace switcher, multi-org UI | A02, A04 | Frontend must support all user types and multi-org |
| G (Security & Compliance) | Tenant isolation, permissions, audit, Russian legal requirements | A09, A04, A08 (S5, S7) | Security must enforce isolation, RBAC, audit |
| H (Infrastructure & Deployment) | Deployment topology, integration boundaries, trust boundaries | A03 | Infrastructure must support integration network boundaries |
| I (Testing & Quality) | Test scenarios from business journeys, acceptance criteria | A06, A14 | Tests must cover journeys and acceptance criteria |
| J (Execution & Governance) | Roadmap, phased delivery, decision approval tracking | A01, A11, A12 | Governance tracks decision approvals and roadmap |

---

## 4. Re-Review Required for Completed Packages

Since packages B–G and I were completed before package A existed, they must be **re-reviewed** for consistency with A:

| Package | Re-Review Focus | A Artifacts to Check Against |
|---------|----------------|------------------------------|
| B (Domain) | Domain entities match A04/A05 models | A04, A05 |
| C (Database) | Tenant isolation matches A04; clean target-state | A04, ADR-004 |
| D (Backend) | Authz/RBAC matches A04/A07; AI authorization | A04, A07, A08 (S7) |
| E (AI) | Autonomy levels match A07; prohibited actions enforced | A07, A11 (ADR-003, ADR-008) |
| F (Frontend) | User-type UIs match A02; multi-org matches A04 | A02, A04 |
| G (Security) | Isolation/permissions/audit match A09 | A09, A08 (S5, S7) |
| I (Testing) | Journey-based tests match A06 | A06 |

---

## 5. Dependency Graph

```
A (Product & Platform)
├── B (Domain)           [re-review vs A04, A05]
├── C (Database)         [re-review vs A04, ADR-004]
├── D (Backend)          [re-review vs A04, A07, A08]
├── E (AI)               [re-review vs A07, A11]
├── F (Frontend)         [re-review vs A02, A04]
├── G (Security)         [re-review vs A09]
├── H (Infrastructure)   [new, consumes A03]
├── I (Testing)          [re-review vs A06, A14]
└── J (Governance)       [in progress, consumes A01, A11, A12]
```

---

## 6. Execution Order Recommendation

1. **Package A** — Product & Platform Architecture (this package; owner review pending)
2. **Re-review B–G, I** against A (consistency check)
3. **Package H** — Infrastructure & Deployment (consumes A03)
4. **Package J** — Execution & Governance (consumes A01, A11, A12; roadmap)

---

## 7. Principles Addressed (This Artifact)

RP-018 (End-to-End Implementation Traceability) — cross-package dependencies are documented for traceability.

---

## 8. Packages Responsible

- **A (this package):** Cross-package dependency documentation (this artifact).
- **Package owners (B–J):** Consume A's artifacts; re-review where needed.
