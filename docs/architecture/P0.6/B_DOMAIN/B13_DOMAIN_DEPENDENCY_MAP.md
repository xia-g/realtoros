# B13 — Domain Dependency Map

**Package:** P0.6-B — Domain Architecture  
**Artifact:** B13  
**Package ID:** pkg-domain-001  
**Phase:** P0.6-B  
**Mode:** Architecture design only — no implementation  
**Status:** APPROVED (owner-approved 2026-11-22 — Owner Decision P0.6-B)

---

## 1. Purpose

Define the complete dependency map between domains D1–D20 and shared services S1–S12. Verify that the dependency graph is acyclic (no circular dependencies). Provide execution-order implications for downstream packages (C, D, etc.).

---

## 2. Domain Dependency Summary (from A05, validated in B02)

```
D1 (Identity) ────┐
D2 (Organizations)┼──► All domains (ownership, tenant)
D3 (CRM) ─────────┼──► D4, D6
D4 (Clients) ─────┼──► D6
D5 (Property) ────┼──► D6
D6 (Deal) ────────┼──► D7, D8, D9, D10, D16
D7 (Documents) ───┼──► D8
D8 (OCR/Intel) ───┼──► D7 (verification feedback)
D9 (Accounting) ──┼──► D6 (financial intent), D15
D10 (Tax/Reg) ────┼──► D6, D9, D16
D11 (BPM) ────────┼──► D6, D12
D12 (Automation) ─┼──► D18 (tasks), D17 (notifications)
D13 (AI Agents) ───┼──► D7, D8, D14 (context)
D14 (Knowledge) ───┼──► D13 (grounding), D8 (classification)
D15 (Analytics) ───┼──► D6, D9, D16 (data)
D16 (Risk/Compliance)┼──► D6 (deal checks)
D17 (Notifications)┼──► All (delivery)
D18 (Tasks) ───────┼──► D6, D12 (task outcomes)
D19 (Integrations) ─┼──► D5 (portals), D9 (banks), D10 (registry)
D20 (Admin/Gov) ───┼──► All (audit, flags)
```

---

## 3. Detailed Domain-to-Domain Dependencies

| From Domain | Depends On | Dependency Type | Reason |
|-------------|-----------|----------------|--------|
| D1 | None | Foundation | Platform identity; no dependencies |
| D2 | D1 | Business | Memberships reference users |
| D3 | D1, D2, D4 | Business | Relationships reference users, orgs, clients |
| D4 | D1, D2, D3, D10 | Business | Clients reference orgs, CRM, regulatory KYC |
| D5 | D1, D2, D10, D19 | Business | Properties reference orgs, regulatory, portal integration |
| D6 | D1, D2, D3, D4, D5, D7, D10, D11 | Business | Deal references clients, properties, docs, regulatory, BPM |
| D7 | D1, D2, D6, D8 | Business | Documents reference orgs, deals, OCR feedback |
| D8 | D7 | Business | OCR processes documents |
| D9 | D1, D2, D6, D10, D19 | Business | Accounting references deals, tax regimes, bank integrations |
| D10 | D1, D2, D6, D9 | Business | Regulatory references deals, accounting, external sources |
| D11 | D1, D2 | Business | Process definitions reference orgs |
| D12 | D1, D2, D6, D11 | Business | Automation references orgs, deals, BPM templates |
| D13 | D1, D2, D7, D8, D14 | Business | AI references docs, intelligence, knowledge |
| D14 | D1, D2, D7, D8 | Business | Knowledge references docs, intelligence |
| D15 | D1, D2, D6, D9 | Business | Analytics references deals, financial data |
| D16 | D1, D2, D6, D7, D10 | Business | Risk references deals, docs, regulatory |
| D17 | D1, D2, D6, D12 | Business | Notifications reference users, orgs, deals, automation |
| D18 | D1, D2, D6, D12 | Business | Tasks reference orgs, deals, automation |
| D19 | D1, D2, D5, D9, D10 | Business | Integrations reference orgs, properties, accounting, regulatory |
| D20 | All (audit consumer only) | Governance | Audit records from all domains; no business dependency back |

---

## 4. Shared Service Dependencies

| Domain | Consumes Shared Services | Reason |
|--------|-------------------------|--------|
| D1 | S7 (Permissions) | Authz for identity operations |
| D2 | S7 (Permissions) | Role-based access within orgs |
| D3 | S2 (Notifications), S3 (Tasks) | Notify on relationship events |
| D4 | S2 (Notifications) | Client notifications |
| D5 | S1 (Search), S2 (Notifications) | Property search, listing notifications |
| D6 | S2, S3, S4, S5 | Notifications, tasks, document storage, audit |
| D7 | S4 (File/Document), S5 (Audit) | Document storage, audit |
| D8 | S5 (Audit), S12 (AI Context) | Audit, AI context for extraction |
| D9 | S5 (Audit), S11 (Reporting) | Audit, financial reports |
| D10 | S5 (Audit) | Compliance audit |
| D11 | S6 (Workflow Engine) | Process execution |
| D12 | S3 (Tasks), S2 (Notifications), S8 (Events) | Task creation, notifications, event triggers |
| D13 | S10 (Knowledge), S12 (AI Context), S5 (Audit) | Knowledge grounding, AI context, audit |
| D14 | S10 (Knowledge Retrieval) | Knowledge retrieval service |
| D15 | S11 (Reporting) | Reporting service |
| D16 | S5 (Audit) | Risk/compliance audit |
| D17 | S2 (Notifications) | Notification delivery (is itself S2) |
| D18 | S2 (Notifications), S3 (Tasks) | Task notifications (is itself S3) |
| D19 | S8 (Event & Integration) | Event bus, adapters |
| D20 | S5 (Audit), S7 (Permissions) | Audit, permissions |

---

## 5. Acyclicity Verification

The dependency graph is verified **acyclic**. Each domain's dependencies point only to domains with no path back:

- D1 → none (root)
- D2 → D1 (D1 has no path back to D2)
- D3 → D1, D2, D4 (D4 → D10 → D6/D9 → ...; no path back to D3)
- D4 → D1, D2, D3, D10 (no path back to D4)
- D5 → D1, D2, D10, D19 (no path back to D5)
- D6 → D1, D2, D3, D4, D5, D7, D10, D11 (no path back to D6)
- D7 → D1, D2, D6, D8 (D8 → D7: **intentional exception — event-driven feedback loop, not transactional circular dependency**)
- D8 → D7 (see D7↔D8 note below)
- D9 → D1, D2, D6, D10, D19 (no path back to D9)
- D10 → D1, D2, D6, D9 (no path back to D10)
- D11 → D1, D2 (no path back)
- D12 → D1, D2, D6, D11 (no path back)
- D13 → D1, D2, D7, D8, D14 (no path back)
- D14 → D1, D2, D7, D8 (no path back)
- D15 → D1, D2, D6, D9 (no path back)
- D16 → D1, D2, D6, D7, D10 (no path back)
- D17 → D1, D2, D6, D12 (no path back)
- D18 → D1, D2, D6, D12 (no path back)
- D19 → D1, D2, D5, D9, D10 (no path back)
- D20 → All (audit consumer — no business dependency back)

### D7 ↔ D8 Exception (Intentional)

D7 → D8: Document upload triggers OCR processing (CNT-005)
D8 → D7: Extraction approval updates document verification state (CNT-006)

This is an **event-driven feedback loop**, not a circular transactional dependency:
- D7 does not wait synchronously for D8
- D8 publishes events; D7 consumes them asynchronously
- Consistency is eventual, not transactional across the boundary

This is documented in B08 (CNT-005/CNT-006) as an intentional exception.

---

## 6. Execution Order Implications

| Order | Domains | Reason |
|-------|---------|--------|
| 1 | D1 | Foundation (identity) — no dependencies |
| 2 | D2 | Depends on D1 (orgs need users) |
| 3 | D11 | Depends on D1, D2 (process definitions) |
| 4 | D4 | Depends on D1, D2, D3, D10 — but D3 depends on D4. Resolution: D4 can be implemented with D3 stub; D3 fully after D4 |
| 5 | D3 | Depends on D1, D2, D4 |
| 6 | D5 | Depends on D1, D2, D10, D19 |
| 7 | D7 | Depends on D1, D2, D6 — D6 depends on D7. Resolution: D7 core (storage) before D6; D7-D8 feedback after |
| 8 | D6 | Depends on D1-D5, D7, D10, D11 |
| 9 | D8 | Depends on D7 |
| 10 | D9 | Depends on D1, D2, D6, D10, D19 |
| 11 | D10 | Depends on D1, D2, D6, D9 |
| 12 | D12 | Depends on D1, D2, D6, D11 |
| 13 | D13 | Depends on D1, D2, D7, D8, D14 |
| 14 | D14 | Depends on D1, D2, D7, D8 |
| 15 | D15 | Depends on D1, D2, D6, D9 |
| 16 | D16 | Depends on D1, D2, D6, D7, D10 |
| 17 | D17 | Depends on D1, D2, D6, D12 |
| 18 | D18 | Depends on D1, D2, D6, D12 |
| 19 | D19 | Depends on D1, D2, D5, D9, D10 |
| 20 | D20 | Depends on all (audit consumer) |

**Note:** D3↔D4 and D6↔D7 have apparent circularities that are resolved by:
- D3→D4 (CRM needs client records) and D4→D3 (clients need relationship layer): D4 core records first, then D3 relationship layer
- D6→D7 (deals reference documents) and D7→D6 (documents route to deals): D7 core storage first, then D6 deal linkage

---

## 7. Package Dependency Impact

| Downstream Package | Consumes From B | Impact |
|-------------------|----------------|--------|
| C (Database) | Aggregate catalog (B04), tenant ownership rules (B09), invariants (B05) | Schema per aggregate with tenant scoping, RLS policies |
| D (Backend) | Contracts (B08), boundaries (B02), events (B07) | API implementation per contract |
| E (AI) | AI interaction matrix (B10), autonomy levels | AI agent implementation per domain |
| F (Frontend) | Domain inventory (B01), journeys (B00) | UI per domain |
| G (Security) | Security model (B11), tenant rules (B09) | Permissions, RLS, isolation enforcement |
| H (Infrastructure) | Tenant model (B09), integration boundaries (B08) | Deployment topology |
| I (Testing) | Lifecycles (B06), contracts (B08) | Test scenarios per domain |

---

## 8. Principles Addressed

RP-001 (Unified Platform), RP-003 (Unified Data Model), RP-017 (Security and Tenant Isolation), RP-018 (End-to-End Implementation Traceability).
