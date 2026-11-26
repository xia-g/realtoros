# A04 — Organization, Tenant & User Operating Model

**Package:** P0.6-A — Product & Platform Architecture  
**Artifact:** A04  
**Status:** Draft (PROPOSED — pending owner review)  
**Mode:** Architecture design only — no implementation

---

## 1. Core Concepts (Distinct Entities)

REALTOROS distinguishes six concepts that are **not** collapsed into a single entity:

| Concept | Definition | Key Attribute |
|---------|-----------|---------------|
| **User identity** | A natural person with a personal account/credentials. Independent of any organization. | `user_id`, personal profile |
| **Organization** | A legal/business entity (agency, team-as-org, brokerage) that owns data and employs/engages users. | `organization_id`, legal form, tax regime |
| **Tenant** | A data-isolation boundary. All data created within a tenant is isolated from other tenants. | `tenant_id`, row-level isolation |
| **Workspace** | A personal or organizational container for work — personal workspace (user-owned) or organizational workspace (org-owned). | `workspace_id`, owner (user or org) |
| **Team** | A grouping of users within an organization for collaboration and work distribution. | `team_id`, within an organization |
| **Business ownership** | Which organization/user legally and operationally owns a client, property, deal, document, or knowledge item. | Owner reference + organization reference |

**Justification for not collapsing:** A user may belong to multiple organizations (e.g., independent realtor affiliated with two agencies). A user has a personal workspace separate from organizational workspaces. Tenant isolation applies at the data level independently of organization structure. Teams are sub-groupings within organizations. Collapsing these would prevent multiple memberships, personal-vs-organizational separation, and cross-organization collaboration.

---

## 2. Relationships

```
User (1) ─────< Membership (N) ───── Organization (1)
                      │
                      ├── Team (N) ─── TeamMembership (N) ─── User
                      └── Workspace (N) ─── (org-owned workspaces)

User (1) ─────< PersonalWorkspace (1) ─── User (owner)
Organization (1) ─────< Tenant (1) ─── data isolation boundary
Client/Property/Deal/Document/Knowledge ─── Organization (owner)
Client/Property/Deal/Document/Knowledge ─── Tenant (isolation)
```

Key rules:
- A **user** can have **multiple memberships** across organizations.
- A **user** can be a member of multiple **teams** (within or across organizations).
- A **user** has exactly one **personal workspace** and can access multiple **organizational workspaces** via memberships.
- An **organization** maps to exactly one **tenant** for data isolation.
- A **team** belongs to exactly one organization.
- **Clients, properties, deals, documents, knowledge** are owned by an organization (or by an individual user when no organization) and live within a tenant.

---

## 3. Individual Accounts

- Every user has a personal account independent of organization membership.
- Independent professionals (realtors, agents, brokers) operate with a personal account and no organization.
- Personal account owns: personal workspace, personal clients/properties/deals/documents (when not affiliated with an organization), personal tasks/calendar.
- A user can later create or join an organization; personal data can be transferred to organization ownership (with authorization).

---

## 4. Organizations & Agencies

- Organization = agency, brokerage, team-as-organization, or any real estate business entity.
- Organization lifecycle: creation → onboarding (tax regime, legal form) → team formation → membership/invitation → operation.
- Organization owns: clients, counterparties, properties, deals, documents, knowledge, financial accounts, feature flags, subscription.
- Organization maps to a tenant for data isolation (RP-017).
- Organization settings: tax regime, document templates, approval workflows, AI policies, integrations.

---

## 5. Teams

- Team = sub-grouping within an organization for collaboration.
- Team membership is distinct from organization membership (a user can be in a team without being in the parent organization? No — team membership implies organization membership, but a user can be in multiple teams across organizations).
- Teams share: team workspace, team clients/properties/deals (org-scoped), team knowledge, team tasks.
- Team lead role: coordinates team work, assigns tasks, reviews team deals.

---

## 6. Memberships & Multiple Memberships

- A user can belong to **multiple organizations** simultaneously.
- Each membership has a **role** within that organization (admin, manager, agent, viewer, etc.).
- Permissions are scoped per membership — acting in Organization A does not grant access to Organization B's data.
- A user can belong to multiple teams (potentially across organizations).
- Invitation flow: organization admin invites user → user accepts → membership created with role.

---

## 7. Workspaces

| Workspace Type | Owner | Scope | Access |
|----------------|-------|-------|--------|
| Personal workspace | Individual user | Personal clients, properties, deals, documents, tasks | User only (plus explicit shares) |
| Organizational workspace | Organization | Organization-owned data | Organization members per role |
| Team workspace | Team (within org) | Team-shared data | Team members |

- A user's "current workspace" context determines which data they see and act upon.
- Cross-workspace sharing requires explicit authorization.

---

## 8. Roles & Responsibilities

| Role | Scope | Responsibilities |
|------|-------|-----------------|
| Organization Admin | Organization | Org settings, membership, billing, feature flags, audit oversight |
| Team Lead | Team | Task assignment, team deal review, team knowledge |
| Agent / Realtor | Organization or Personal | Client management, property listing, deal coordination, document handling |
| Sales Manager | Organization | Pipeline oversight, agent performance, deal escalation |
| Viewer | Organization or Personal | Read-only access to scoped data |
| Client / Counterparty | Personal (portal) | Own deals, own documents, own status |
| External Provider | Integration-scoped | Assigned service requests only |

---

## 9. Delegation

- A user can delegate specific tasks/approvals to another user within the same organization/team scope.
- Delegation is time-bound and revocable.
- Delegated actions are attributable to the delegating user (accountability retained) — supports RP-013 (Human Control and Accountability).
- AI actions can be delegated within granted AI policies (A07).

---

## 10. Ownership of Domain Objects

| Object | Owned By | Isolation | Sharing |
|--------|----------|-----------|---------|
| Client | Organization (or individual) | Tenant | Authorized cross-org |
| Counterparty | Organization (or individual) | Tenant | Authorized cross-org |
| Property | Organization (or individual) | Tenant | Authorized cross-org |
| Deal | Organization (or individual) | Tenant | Authorized cross-org |
| Document | Organization (or individual) | Tenant | Authorized cross-org |
| Knowledge | Organization (or individual) | Tenant | Authorized cross-org |
| Task | User or Organization | Tenant | Assignee-scoped |

---

## 11. Cross-Organization Collaboration

- Two organizations can collaborate on a deal/document via explicit sharing agreements.
- Sharing is object-level (client, property, deal, document) with defined access levels (read, write, approve).
- Cross-organization actions are audited with both organizations' context.
- A user acting in a cross-organization context retains their home-organization identity but operates under the receiving organization's tenant scope for the shared object.

---

## 12. Data Isolation & Authorized Sharing

- **Tenant isolation:** Complete data isolation at the tenant level (database row-level security + application authorization). No cross-tenant data leakage (RP-017).
- **Organization isolation:** Within a tenant, organization-scoped data is isolated between organizations sharing infrastructure.
- **Authorized sharing:** Explicit, revocable, auditable sharing of individual objects across organizations/users.
- **Personal data isolation:** Personal workspace data is isolated from organizational data even for the same user.

---

## 13. Concept Relationship Analysis

| Pair | Relationship | Distinct? | Justification |
|------|-------------|-----------|---------------|
| User identity ↔ Organization | Many-to-many (via membership) | ✓ Yes | User can belong to multiple orgs |
| User identity ↔ Tenant | Indirect (via org membership) | ✓ Yes | Tenant = org data boundary, not user |
| Organization ↔ Tenant | One-to-one | ✓ Yes | Each org maps to one tenant for isolation |
| Organization ↔ Workspace | One-to-many (org workspaces) | ✓ Yes | Org has multiple workspaces (teams) |
| User ↔ Workspace | One-to-one personal + many org | ✓ Yes | Personal workspace separate from org workspaces |
| Team ↔ Organization | Many-to-one | ✓ Yes | Team belongs to one org |
| Team ↔ Tenant | Indirect (via org) | ✓ Yes | Team inherits org's tenant |
| Business ownership ↔ Organization | One-to-many | ✓ Yes | Objects owned by org or individual |

---

## 14. Principles Addressed

RP-001 (Unified Platform), RP-002 (Multi-level Market Audience), RP-003 (Unified Data Model), RP-004 (Relationship Management), RP-012 (Hybrid AI Autonomy), RP-013 (Human Control and Accountability), RP-017 (Security and Tenant Isolation), RP-018 (End-to-End Implementation Traceability).

---

## 15. Packages Responsible

- **A (this package):** Organization/tenant/user/workspace model (this artifact).
- **B (Domain Architecture):** User, Organization, Team, Workspace, Membership domain entities.
- **C (Database Architecture):** Tenant isolation, row-level security, membership/tenant schema.
- **D (Backend Architecture):** Authentication, authorization, membership/team APIs, workspace context.
- **F (Frontend Architecture):** Workspace switcher, org/team UI, multi-org account UI.
- **G (Security & Compliance):** Tenant isolation enforcement, RBAC, audit of cross-org actions.
