# A00 — Product & Platform Architecture

**Package:** P0.6-A — Product & Platform Architecture  
**Project:** REALTOROS — Real Estate Operating System  
**Repository:** /home/xiag/real-estate-os  
**Branch:** master  
**Status:** Architecture design only — no implementation  
**Governance:** READY_FOR_INDEPENDENT_REVIEW (not owner-approved)

---

## Purpose

This document is the consolidated target architecture for the REALTOROS product and platform. It establishes an internally consistent, complete, extensible product architecture that serves as the authoritative foundation for all subsequent architecture packages (B–J).

Per the owner's binding decision (P0.5 clean target-state strategy), this design does not preserve obsolete implementation patterns, legacy data, or unnecessary backward compatibility. The existing implementation is evidence of current state, not a constraint.

---

## Architecture Package Context

| Attribute | Value |
|-----------|-------|
| Package ID | pkg-product-001 |
| Package name | Product & Platform Architecture |
| Phase | P0.6-A |
| Status | In progress (architecture design only) |
| Owner approval | Pending |
| Dependencies | None (this is the first package of the architecture-first program) |
| Dependent packages | B–J (Domain, Database, Backend, AI, Frontend, Security, Infrastructure, Testing, Governance) |
| Principles | RP-001 through RP-018 all binding |

---

## Binding Product Decisions (Owner-Approved)

These decisions are binding constraints on this architecture:

1. **Market (3.1):** REALTOROS serves the Russian real estate market. International expansion is not a current requirement.
2. **Audience (3.2):** Serves the broader real estate ecosystem — agencies, independent realtors, teams, agency owners/management, sales managers, agents/brokers, clients/counterparties through controlled interfaces, external service providers. Not exclusively for one agency size or operating model.
3. **AI operating model (3.3):** Hybrid AI autonomy — AI autonomously performs authorized low-risk repeatable operations; sensitive/legal/financial/externally consequential/ambiguous/irreversible actions require human authorization; every consequential AI action attributable, auditable, governed by permissions.
4. **Product strategy (3.4):** Unified intelligent operating platform for real estate business operations — not merely a CRM, catalog, deal tracker, document archive, chatbot, or AI wrapper.
5. **Clean target-state (3.5):** No requirement to preserve obsolete patterns, legacy data, or unnecessary backward compatibility. No compatibility requirements without clear business/legal justification.

---

## Artifact Inventory (A00–A14)

| Artifact | File | Status | Purpose |
|----------|------|--------|---------|
| A00 | `A00_PRODUCT_PLATFORM_ARCHITECTURE.md` | Draft | Consolidated architecture (this document) |
| A01 | `A01_PRODUCT_VISION_AND_POSITIONING.md` | Draft | Product mission, vision, value proposition, boundaries, differentiation |
| A02 | `A02_USERS_AND_MARKET_OPERATING_MODEL.md` | Draft | User/stakeholder landscape, goals, workflows, permissions |
| A03 | `A03_PLATFORM_CONTEXT_AND_BOUNDARIES.md` | Draft | Platform scope, external actors, integration boundaries, trust boundaries |
| A04 | `A04_ORGANIZATION_TENANT_USER_MODEL.md` | Draft | Individual accounts, organizations, teams, membership, workspaces, delegation |
| A05 | `A05_PRODUCT_CAPABILITY_MAP.md` | Draft | Complete product capability map across 20+ domains |
| A06 | `A06_END_TO_END_BUSINESS_CAPABILITIES.md` | Draft | Complete business journeys/lifecycle scenarios |
| A07 | `A07_AI_AUTONOMY_AND_OPERATING_MODEL.md` | Draft | AI agents, autonomy levels, human approval, auditability |
| A08 | `A08_SHARED_PLATFORM_SERVICES.md` | Draft | Shared platform services catalog |
| A09 | `A09_SECURITY_TRUST_AND_GOVERNANCE.md` | Draft | Tenant isolation, access control, Russian legal alignment, retention |
| A10 | `A10_RP_TRACEABILITY_MATRIX.md` | Draft | RP-001–RP-018 traceability matrix |
| A11 | `A11_ARCHITECTURE_DECISIONS.md` | Draft | Decision register (PROPOSED / OWNER_APPROVED / REJECTED / SUPERSEDED) |
| A12 | `A12_OPEN_QUESTIONS_AND_ASSUMPTIONS.md` | Draft | Open questions and assumptions |
| A13 | `A13_CROSS_PACKAGE_DEPENDENCIES.md` | Draft | Dependencies on packages B–J |
| A14 | `A14_ACCEPTANCE_CRITERIA.md` | Draft | Package acceptance criteria |

---

## Executive Summary

REALTOROS is being redesigned as a **unified intelligent operating platform for real estate business operations** serving the Russian real estate market. The platform unifies identity & access, organizations & teams, CRM & relationships, property & listing management, deal & transaction management, document management & intelligence, financial accounting, Russian tax/regulatory support, business process automation, AI agents & operations, knowledge management, analytics & reporting, risk detection & compliance, communications & notifications, tasks/activities/calendar, external integrations, and platform administration.

The architecture distinguishes **user identity**, **organization**, **tenant**, **workspace**, **team**, and **business ownership** as separate concepts. Multiple memberships per user are supported. AI is an integrated platform capability with explicit autonomy levels and human-approval boundaries for financial, legal, personal-data, and externally consequential operations.

All 18 permanent principles (RP-001–RP-018) are treated as architectural constraints, each mapped to required capabilities, platform implications, dependencies, acceptance criteria, and the architecture packages responsible for implementation.

No implementation changes are included in this package. The artifacts are submitted for independent Antigravity review and then owner decision.

---

## Governance Notes

- This is **architecture design only**. No business database changes, schema modifications, migrations, backend business logic, frontend implementation, AI agent implementation, production operations, destructive operations, or git commits/pushes are included.
- Material decisions are recorded in A11 with status PROPOSED (pending owner approval).
- No decision is converted to a binding requirement without owner approval.
- Project Memory reflects actual progress via WORK_ITEMS.json tasks p0-6-a through p0-6-a-a10.

---

## Next Step

Independent Antigravity review, followed by owner decision on proposed architecture decisions (A11). Upon owner approval, packages B–J proceed.
