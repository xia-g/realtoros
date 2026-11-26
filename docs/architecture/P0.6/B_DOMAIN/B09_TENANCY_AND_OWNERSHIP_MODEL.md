# B09 — Tenancy and Ownership Model

**Package:** P0.6-B — Domain Architecture  
**Artifact:** B09  
**Package ID:** pkg-domain-001  
**Phase:** P0.6-B  
**Mode:** Architecture design only — no implementation  
**Status:** APPROVED (owner-approved 2026-11-22 — Owner Decision P0.6-B)

---

## 1. Purpose

Define domain-level ownership and isolation rules. Explicitly address:

- Agency tenants
- Independent realtor personal tenants
- Multiple organization memberships
- Personal workspaces
- Cross-tenant sharing
- Explicit business ownership
- Delegated access
- Team access
- AI service identities
- Audit access

**Rule:** No implicit cross-tenant access. All domain records requiring tenant isolation must have a clearly defined tenant ownership rule.

Package C will translate these rules into database constraints and RLS policies.

---

## 2. Tenant Types

| Tenant Type | Description | Owner | Use Case |
|-------------|-------------|-------|----------|
| Agency tenant | Data isolation boundary for an agency/brokerage | Organization | Agency operations with multiple agents |
| Independent realtor personal tenant | Data isolation boundary for an individual realtor not affiliated with an agency | Individual user | Solo realtor operations |
| Platform tenant | Platform-level administrative data | Platform admin | Platform administration (cross-tenant by design, audited) |

---

## 3. Tenant Ownership Rules

Every domain record requiring tenant isolation has exactly one tenant ownership rule:

| Record Type | Domain | Tenant Ownership Rule | Tenant-Isolated |
|-------------|--------|----------------------|-----------------|
| User account | D1 | Platform-level (not tenant-scoped); tenant scope applied via membership | No |
| Organization | D2 | Owns exactly one tenant; tenant_id on org | Yes (org→tenant) |
| Team | D2 | Inherits tenant from parent organization | Yes |
| Membership | D2 | Tenant of the member's organization | Yes |
| Relationship | D3 | Tenant of the agent's organization / user's personal tenant | Yes |
| Interaction | D3 | Tenant of the relationship | Yes |
| Client | D4 | Tenant of the owning organization or user | Yes |
| Counterparty | D4 | Tenant of the owning organization or user | Yes |
| Property | D5 | Tenant of the owning organization or user | Yes |
| Cadastral reference | D5 | Tenant of the property | Yes |
| Listing | D5 | Tenant of the property | Yes |
| Deal | D6 | Tenant of the deal's organization/user | Yes |
| Deal party | D6 | Tenant of the deal | Yes |
| Document | D7 | Tenant of the owning organization or user | Yes |
| Document version | D7 | Tenant of the document | Yes |
| Extracted data | D8 | Tenant of the source document | Yes |
| OCR result | D8 | Tenant of the source document | Yes |
| Chart of accounts | D9 | Tenant-scoped | Yes |
| Financial intent | D9 | Tenant-scoped | Yes |
| Ledger entry | D9 | Tenant-scoped | Yes |
| Tax regime | D10 | Tenant-scoped | Yes |
| Compliance check result | D10 | Tenant-scoped | Yes |
| Process definition | D11 | Tenant-scoped | Yes |
| Workflow template | D11 | Tenant-scoped | Yes |
| Automation rule | D12 | Tenant-scoped | Yes |
| AI agent | D13 | Tenant-scoped | Yes |
| AI action | D13 | Tenant-scoped | Yes |
| AI approval gate | D13 | Tenant-scoped | Yes |
| AI policy | D13 | Tenant-scoped | Yes |
| Knowledge article | D14 | Tenant-scoped | Yes |
| Knowledge graph edge | D14 | Tenant-scoped | Yes |
| Metric | D15 | Tenant-scoped | Yes |
| Dashboard | D15 | Tenant-scoped | Yes |
| Report | D15 | Tenant-scoped | Yes |
| Risk score | D16 | Tenant-scoped | Yes |
| Compliance result | D16 | Tenant-scoped | Yes |
| Notification | D17 | Tenant of the recipient | Yes |
| Task | D18 | Tenant-scoped | Yes |
| Activity | D18 | Tenant of the task | Yes |
| Reminder | D18 | Tenant of the task | Yes |
| Integration adapter | D19 | Tenant-scoped | Yes |
| External credential | D19 | Tenant-scoped | Yes |
| Feature flag | D20 | Tenant-scoped (per-organization) | Yes |
| Audit record | D20/S5 | Tenant-scoped (platform admin records cross-tenant but audited) | Yes |

**Rule:** No record in the table above lacks a tenant ownership rule. Any new record type added in the future must have a tenant ownership rule defined before implementation.

---

## 4. Core Concept Relationships and Tenancy

### 4.1 User ↔ Organization ↔ Tenant

```
User (platform-level, global identity)
  └─ Membership (role) ─┬─ Organization A ── Tenant A (data boundary)
                        └─ Organization B ── Tenant B (data boundary)
```

**Rules:**
- A user is global (platform-level identity), not tenant-scoped.
- A user's actions are always scoped to a specific tenant via their current membership/workspace context.
- A user acting in Organization A cannot access Organization B's data, even though the same user identity exists in both.

### 4.2 Independent Realtor Personal Tenant

An independent realtor (not affiliated with any organization) operates with:
- A personal user account (D1)
- A personal tenant (tenant_id owned by the user directly)
- A personal workspace (user-owned)
- Personal clients, properties, deals, documents (all in personal tenant)

**Rule:** The personal tenant provides the same isolation guarantees as an agency tenant. Independent realtor data is never commingled with agency data.

### 4.3 Personal Workspace vs Organizational Workspace

| Workspace Type | Owner | Tenant | Access |
|----------------|-------|--------|--------|
| Personal workspace | Individual user | User's personal tenant | User only (plus explicit shares) |
| Organizational workspace | Organization | Organization's tenant | Org members per role |
| Team workspace | Team (within org) | Organization's tenant | Team members |

**Rule:** A user's personal workspace data is isolated from organizational data, even for the same user. Cross-workspace sharing requires explicit authorization.

### 4.4 Multiple Organization Memberships

A user can belong to multiple organizations simultaneously. Each membership has:
- A role within that organization
- A tenant scope (the organization's tenant)
- Separate permissions

**Rule:** Permissions are scoped per membership. Acting in Organization A does not grant access to Organization B's data. The user's "current workspace" context determines which data they see and act upon.

---

## 5. Cross-Tenant Sharing

**Default: No cross-tenant access.**

Cross-tenant sharing is only possible via explicit, revocable, auditable object-level sharing agreements:

| Sharing Type | Objects | Access Levels | Audit |
|--------------|---------|---------------|-------|
| Cross-organization deal sharing | Deal | Read, Write, Approve | Yes (both orgs' context) |
| Cross-organization document sharing | Document | Read, Write | Yes |
| Cross-organization property sharing | Property | Read | Yes |
| Client portal sharing | Client's own deals/documents | Read | Yes |

**Rules:**
- Sharing is object-level, not tenant-level.
- Sharing is explicit (both parties agree), revocable, and auditable.
- A user acting in a cross-organization context retains their home-organization identity but operates under the receiving organization's tenant scope for the shared object.
- All cross-tenant access attempts are logged (S5 audit trail).

---

## 6. Explicit Business Ownership

Business ownership is independent of user identity:

| Record | Can be owned by | Default owner |
|--------|----------------|---------------|
| Client | Organization or user | Creating organization/user |
| Counterparty | Organization or user | Creating organization/user |
| Property | Organization or user | Creating organization/user |
| Deal | Organization or user | Creating organization/user |
| Document | Organization or user | Creating organization/user |
| Knowledge | Organization or user | Creating organization/user |

**Rules:**
- A user may create a record, but the organization owns it (when the user is a member).
- An independent professional owns their personal records (no organization).
- Data can be transferred between personal and organizational ownership with authorization.
- Business ownership determines which tenant the record lives in.

---

## 7. Delegated Access

| Aspect | Rule |
|--------|------|
| Delegation scope | Specific tasks/approvals within same organization/team scope |
| Time-bound | Yes, delegation has an expiry |
| Revocable | Yes, at any time by the delegating user |
| Attribution | Delegated actions remain attributable to the delegating user (RP-013) |
| AI delegation | AI actions can be delegated within granted AI policies |

**Rule:** Delegation does not cross tenant boundaries. A user in Organization A cannot delegate to a user in Organization B.

---

## 8. Team Access

| Aspect | Rule |
|--------|------|
| Team membership | Implies organization membership |
| Team scope | Within one organization only |
| Team workspace | Inherits organization's tenant |
| Team data access | Team members access team-shared data per role |
| Cross-team access | Requires explicit sharing or org-level permissions |

**Rule:** A user can be in multiple teams across organizations, but team data access is always scoped to the team's organization tenant.

---

## 9. AI Service Identities

| Aspect | Rule |
|--------|------|
| AI agent tenant | Tenant-scoped (belongs to one organization's tenant) |
| AI action tenant | Tenant-scoped (inherits from agent) |
| AI context | Scoped to user's current workspace/organization/tenant |
| Cross-tenant AI | Prohibited — AI in Organization A cannot act on Organization B's data |
| AI service identity | Each AI agent has a service identity within its tenant |

**Rule:** AI service identities are tenant-scoped. No AI action crosses tenant boundaries.

---

## 10. Audit Access

| Aspect | Rule |
|--------|------|
| Platform admin audit | Cross-tenant (by design), fully audited |
| Organization admin audit | Scoped to own tenant |
| Compliance officer audit | Scoped to own tenant |
| Auditor (read-only) | Read-only audit trail access, scoped per role |
| Cross-tenant audit queries | Logged and attributed |

**Rule:** Audit access is the only controlled cross-tenant access, and it is always audited. Platform admin cross-tenant access is by design (tenant onboarding, system health) and is recorded in the audit trail.

---

## 11. Tenant Isolation Violations and Handling

| Violation | Detection | Handling |
|-----------|-----------|----------|
| Cross-tenant data read | Middleware check on every request | Block request, log audit event |
| Cross-tenant data write | Middleware check + aggregate tenant_id validation | Reject transaction, log audit event |
| AI cross-tenant action | AI context scoping (S12) | Deny action, log audit event |
| Credential cross-tenant use | Credential tenant validation | Reject, force re-authentication |

**Rule:** Tenant isolation is enforced at two levels:
1. Application layer: middleware enforces tenant scope on every request (A09 requirement)
2. Database layer: Package C will implement row-level security (RLS) policies per tenant

---

## 12. Principles Addressed

RP-001 (Unified Platform), RP-002 (Multi-level Market Audience), RP-003 (Unified Data Model), RP-004 (Relationship Management), RP-013 (Human Control and Accountability), RP-017 (Security and Tenant Isolation), RP-018 (End-to-End Implementation Traceability).
