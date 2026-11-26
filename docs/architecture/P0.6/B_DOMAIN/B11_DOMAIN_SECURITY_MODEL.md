# B11 — Domain Security Model

**Package:** P0.6-B — Domain Architecture  
**Artifact:** B11  
**Package ID:** pkg-domain-001  
**Phase:** P0.6-B  
**Mode:** Architecture design only — no implementation  
**Status:** APPROVED (owner-approved 2026-11-22 — Owner Decision P0.6-B)

---

## 1. Purpose

Define domain-level security and tenant isolation rules. Package G (Security & Compliance Architecture) will implement these at the platform level; Package C will translate them into database constraints and RLS policies.

This document defines what must be protected, not how.

---

## 2. Security Principles

| Principle | Rule |
|-----------|------|
| No implicit cross-tenant access | No application path crosses tenant boundaries without explicit authorization |
| Tenant ownership per record | Every tenant-isolated record has a clearly defined tenant ownership rule (B09) |
| Least privilege | Users receive minimum permissions for their role |
| Mediate all access | Every request is checked against tenant + role + permissions |
| Audit everything | All security-relevant events are recorded (S5) |
| AI cannot bypass | AI execution cannot bypass domain invariants or authorization policies |

---

## 3. Tenant Isolation Rules by Record

| Record Type | Domain | Tenant Rule | Isolation Level |
|-------------|--------|-------------|-----------------|
| User account | D1 | Platform-level (global); scope via membership | Platform |
| Organization | D2 | One tenant per organization | Tenant |
| Team | D2 | Inherits org tenant | Tenant |
| Membership | D2 | Tenant of member's org | Tenant |
| Client | D4 | Tenant of owning org/user | Tenant |
| Counterparty | D4 | Tenant of owning org/user | Tenant |
| Property | D5 | Tenant of owning org/user | Tenant |
| Listing | D5 | Tenant of property | Tenant |
| Deal | D6 | Tenant of deal's org/user | Tenant |
| Document | D7 | Tenant of owning org/user | Tenant |
| Extracted data | D8 | Tenant of source document | Tenant |
| Ledger entry | D9 | Tenant-scoped | Tenant |
| Financial intent | D9 | Tenant-scoped | Tenant |
| Tax regime | D10 | Tenant-scoped | Tenant |
| Compliance result | D10/D16 | Tenant-scoped | Tenant |
| Risk score | D16 | Tenant-scoped | Tenant |
| AI agent/action | D13 | Tenant-scoped | Tenant |
| AI policy | D13 | Tenant-scoped | Tenant |
| Knowledge article | D14 | Tenant-scoped | Tenant |
| Task | D18 | Tenant-scoped | Tenant |
| Notification | D17 | Tenant of recipient | Tenant |
| Integration adapter | D19 | Tenant-scoped | Tenant |
| Feature flag | D20 | Tenant-scoped (per-org) | Tenant |
| Audit record | D20/S5 | Tenant-scoped (platform admin cross-tenant audited) | Tenant |

**Rule:** No record above lacks a tenant isolation rule. Any record added later must define its tenant rule before implementation.

---

## 4. Access Control Model

### 4.1 Authentication (D1)

- User authentication via credentials + MFA (D1)
- Sessions are time-bound; re-authentication for sensitive actions
- Authentication is platform-level (not tenant-scoped); tenant scope applied after auth

### 4.2 Authorization (S7 / D2 / D20)

| Aspect | Rule |
|--------|------|
| RBAC | Roles per organization/team (admin, manager, agent, viewer, etc.) |
| Membership-scoped | Permissions scoped per membership — acting in Org A ≠ Org B access |
| Least privilege | Minimum permissions for role |
| Context-dependent | User's "current workspace" determines visible data |

### 4.3 Tenant Isolation Enforcement

| Layer | Enforcement |
|-------|-------------|
| Application middleware | Tenant scope enforced on every request (A09 requirement) |
| Aggregate boundary | Each aggregate validates tenant_id on mutation |
| Database (Package C) | Row-level security (RLS) policies per tenant |
| API layer | Tenant ID in every request context; validated against user's memberships |

---

## 5. Tenant Types and Isolation

### 5.1 Agency Tenant

- One tenant per organization
- All agency data (clients, properties, deals, documents) isolated within the tenant
- Organization members access data per role
- Cross-agency access prohibited by default

### 5.2 Independent Realtor Personal Tenant

- One personal tenant per independent realtor
- Personal clients, properties, deals, documents isolated
- Same isolation guarantees as agency tenant
- Personal realtor data never commingled with agency data

### 5.3 Platform Admin Cross-Tenant Access

- Platform admin can access across tenants (by design: tenant onboarding, system health)
- All cross-tenant access is audited (S5)
- Platform admin is the only role with controlled cross-tenant access

---

## 6. Cross-Tenant Sharing

| Aspect | Rule |
|--------|------|
| Default | No cross-tenant access |
| Mechanism | Explicit, revocable, auditable object-level sharing |
| Objects | Deal, Document, Property (object-level, not tenant-level) |
| Access levels | Read, Write, Approve |
| Audit | Both organizations' context recorded |
| User identity | User retains home-org identity; operates under receiving org's tenant scope for shared object |

---

## 7. Delegated Access

| Aspect | Rule |
|--------|------|
| Scope | Specific tasks/approvals within same organization/team |
| Time-bound | Yes, expiry |
| Revocable | Yes, by delegating user |
| Attribution | Delegated actions attributable to delegating user (RP-013) |
| Cross-tenant | Prohibited |

---

## 8. AI Service Identities

| Aspect | Rule |
|--------|------|
| Tenant scope | AI agent belongs to one tenant |
| Action scope | AI action inherits tenant from agent |
| Cross-tenant AI | Prohibited |
| AI context | Scoped to user's current workspace/org/tenant (S12) |
| AI permissions | Granted via AI policy per tenant |

---

## 9. Audit Access

| Role | Access | Audit |
|------|--------|-------|
| Platform admin | Cross-tenant (by design) | Fully audited |
| Organization admin | Own tenant | Audited |
| Compliance officer | Own tenant | Audited |
| Auditor (read-only) | Read-only audit trail, scoped per role | Audited |

---

## 10. Security Boundaries by Domain

| Domain | Security Boundary | Protected Assets |
|--------|------------------|------------------|
| D1 Identity | Authentication boundary | Credentials, sessions, MFA |
| D2 Organization | Organization boundary | Org structure, memberships, teams |
| D3 CRM | Relationship boundary | Relationships, interactions |
| D4 Clients | Client record boundary | Client/counterparty data, PII |
| D5 Property | Property boundary | Property records, cadastral data, listings |
| D6 Deal | Deal boundary | Deal records, transaction parties |
| D7 Document | Document boundary | Document content, versions, access |
| D8 OCR/Intel | Extraction boundary | OCR results, extracted data |
| D9 Accounting | Financial boundary | Ledger entries, financial intents, chart of accounts |
| D10 Tax/Reg | Regulatory boundary | Tax regimes, compliance results |
| D11 BPM | Process boundary | Process definitions, templates |
| D12 Automation | Automation boundary | Automation rules, triggers |
| D13 AI | AI boundary | AI agents, actions, policies, approvals |
| D14 Knowledge | Knowledge boundary | Knowledge articles, graph edges |
| D15 Analytics | Analytics boundary | Metrics, dashboards, reports |
| D16 Risk | Risk boundary | Risk scores, compliance results |
| D17 Notifications | Notification boundary | Notifications, messages, delivery |
| D18 Tasks | Task boundary | Tasks, activities, reminders |
| D19 Integrations | Integration boundary | Adapters, credentials, external data |
| D20 Admin | Platform boundary | Tenants, audit, feature flags |

---

## 11. Data Classification

| Classification | Examples | Protection |
|----------------|----------|------------|
| Public | Organization name, public listing details | Standard access control |
| Internal | Team notes, internal task descriptions | Org-scoped access |
| Confidential | Client contact details, deal terms, financial data | Tenant-scoped + role-based |
| Restricted | Personal data (152-ФЗ), cadastral data, credentials | Tenant-scoped + role-based + audit |
| Platform admin | Cross-tenant audit, system health | Platform admin only, fully audited |

---

## 12. Security Violations and Handling

| Violation | Detection | Handling |
|-----------|-----------|----------|
| Cross-tenant data access | Middleware + RLS | Block, log audit, alert |
| Unauthorized role action | Permission check | Deny, log audit |
| AI bypass of invariants | Aggregate validation | Reject, log audit, escalate |
| Credential misuse | Auth failure tracking | Lock account, alert |
| Data exfiltration | Access pattern monitoring | Block, investigate |

---

## 13. Principles Addressed

RP-001 (Unified Platform), RP-002 (Multi-level Market Audience), RP-003 (Unified Data Model), RP-004 (Relationship Management), RP-012 (Hybrid AI Autonomy), RP-013 (Human Control and Accountability), RP-017 (Security and Tenant Isolation), RP-018 (End-to-End Implementation Traceability).
