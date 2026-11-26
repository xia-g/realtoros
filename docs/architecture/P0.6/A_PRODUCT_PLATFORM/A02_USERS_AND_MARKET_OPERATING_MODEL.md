# A02 — Target Users & Market Operating Model

**Package:** P0.6-A — Product & Platform Architecture  
**Artifact:** A02  
**Status:** Draft (PROPOSED — pending owner review)  
**Mode:** Architecture design only — no implementation

---

## 1. User & Stakeholder Landscape

REALTOROS serves the **broader real estate market ecosystem** (owner decision 3.2), not exclusively one agency size or operating model. Users are grouped into six categories:

1. Individual professionals (independent realtors, agents, brokers)
2. Teams (within or across agencies)
3. Agencies (small, medium, large)
4. Agency owners & management
5. Clients & counterparties (buyers, sellers, landlords, tenants, through controlled interfaces)
6. External service providers & integrations (notaries, banks, Rosreestr integrators, listing portals, couriers, inspectors)

The platform does **not** assume every user belongs to an organization. Independent professionals operate as individual accounts without an organization.

---

## 2. User Type Definitions

### 2.1 Independent Professional (Realtor / Agent / Broker)

| Attribute | Description |
|-----------|-------------|
| Goals | Manage clients, properties, deals, documents, accounting, compliance independently; operate without agency overhead |
| Responsibilities | Client acquisition, qualification, relationship development, property sourcing/listing, deal coordination, document preparation, financial tracking, tax compliance |
| Main workflows | Onboarding → lead acquisition → client qualification → property matching → deal initiation → document prep → financial tracking → transaction completion → post-transaction |
| Information needs | Client history, property catalog, deal status, document status, financials, regulatory requirements, tasks/calendar |
| Interaction with others | Clients (direct), counterparties (via controlled interface), external providers (notaries, banks), other professionals (referrals) |
| Permissions & accountability | Full control over own data; personally accountable for all actions; AI actions attributable to them |
| Product capabilities required | Identity/account, CRM, property management, deal management, document intelligence, accounting, tax/regulatory, tasks/calendar, notifications, knowledge |

### 2.2 Team Member (within an agency or independent team)

| Attribute | Description |
|-----------|-------------|
| Goals | Collaborate on shared clients/properties/deals; contribute to team revenue; access team knowledge and templates |
| Responsibilities | Assigned deal tasks, client communication, document handling, activity logging, adherence to team/agency processes |
| Main workflows | Task assignment → client interaction → property viewing → deal coordination → document preparation → reporting |
| Information needs | Team clients/properties, assigned deals, shared documents, team knowledge base, tasks, calendar |
| Interaction with others | Team lead, team members, agency staff, clients, counterparties |
| Permissions & accountability | Scoped to team membership and role; accountable for own actions within team scope; organization-level audit |
| Product capabilities required | Team workspace, CRM (team-scoped), property (team-scoped), deal (team-scoped), document sharing, tasks/activities, calendar, notifications, knowledge |

### 2.3 Agency Owner / Management

| Attribute | Description |
|-----------|-------------|
| Goals | Operational visibility, revenue/performance control, compliance oversight, agent/team management, financial control |
| Responsibilities | Organization setup, role definition, membership management, financial oversight, audit review, regulatory compliance, policy setting |
| Main workflows | Organization creation → team formation → membership/invitation → role assignment → performance monitoring → audit → financial reporting |
| Information needs | Organization-wide dashboard, agent/team performance, deal pipeline, financials, compliance status, audit trails, tenant isolation boundaries |
| Interaction with others | All organization members, external regulators (via reports), external service providers (contracts) |
| Permissions & accountability | Organization-admin scope; accountable for organization compliance and data governance; can delegate but retains oversight |
| Product capabilities required | Organization management, team management, membership/invitation, roles & permissions, analytics & reporting, audit trail, financial controls, administrative oversight |

### 2.4 Sales Manager

| Attribute | Description |
|-----------|-------------|
| Goals | Manage sales pipeline, agent performance, deal conversion, client relationships |
| Responsibilities | Pipeline oversight, agent coaching, deal escalation, client handoff, reporting |
| Main workflows | Pipeline review → deal assignment → escalation handling → client escalation → performance reporting |
| Information needs | Deal pipeline by agent/stage, conversion metrics, client status, deal risks, tasks |
| Interaction with others | Agents, team leads, clients, agency management |
| Permissions & accountability | Scoped to assigned agents/deals; accountable for pipeline accuracy and deal outcomes in scope |
| Product capabilities required | CRM, deal management, analytics/reporting, tasks/activities, notifications, client management |

### 2.5 Client / Counterparty (Buyer, Seller, Landlord, Tenant)

| Attribute | Description |
|-----------|-------------|
| Goals | Transact property, review documents, track deal status, communicate with agent |
| Responsibilities | Provide required information/documents, review and sign documents, make decisions |
| Main workflows | Onboarding (via controlled interface) → property viewing → document review → deal progression → transaction completion |
| Information needs | Own deals, own documents, deal status, next steps, messages from agent |
| Interaction with owners | Own agent/agency (through controlled interface), counterparties indirectly |
| Permissions & accountability | Scoped to own data and own deals only; no access to other clients' data; accountable for own provided information |
| Product capabilities required | Client portal (controlled interface), document review, deal status view, messaging/notifications, identity/account |

### 2.6 External Service Provider / Integration

| Attribute | Description |
|-----------|-------------|
| Goals | Deliver service (notary, banking, registry, inspection, listing) to platform users |
| Responsibilities | Execute service per integration contract, return results/documents, respect platform access controls |
| Main workflows | Integration onboarding → service request → execution → result/document return → billing |
| Information needs | Service requests assigned to them, user/property/deal context (permissioned), result submission channels |
| Interaction with platform | Via integration boundaries/APIs (A03), not direct platform UI |
| Permissions & accountability | Scoped to integration contract and assigned service requests; accountable for service delivery per contract |
| Product capabilities required | External integration interface, event/integration mechanisms, document submission, audit trail |

---

## 3. Cross-Category Interaction Matrix

| From \ To | Independent | Team Member | Agency Mgmt | Sales Manager | Client | External Provider |
|-----------|-------------|-------------|-------------|---------------|--------|-------------------|
| Independent | Referrals, collaboration | Cross-team deals | Client intake | n/a | Direct client relationship | Service requests |
| Team Member | n/a | Team collaboration | Org reporting | Escalation | Client relationship (team-scoped) | Service requests (org) |
| Agency Mgmt | n/a | Org oversight | Org governance | Pipeline oversight | Org-level client view | Integration contracts |
| Sales Manager | n/a | Agent pipeline mgmt | Org reporting | Team pipeline | Client escalation | n/a |
| Client | n/a | n/a | n/a | n/a | Counterparty (other client) | n/a |
| External Provider | Service delivery | Service delivery (org) | Integration mgmt | n/a | n/a | n/a |

---

## 4. Information Needs Summary

| User Type | Core Information Needs |
|-----------|----------------------|
| Independent | Own clients, properties, deals, documents, financials, tasks, calendar |
| Team Member | Team-shared clients/properties/deals, assigned tasks, shared documents, team knowledge |
| Agency Mgmt | Organization-wide pipeline, financials, performance, compliance, audit |
| Sales Manager | Pipeline by agent/stage, conversion, client status, deal risks |
| Client | Own deals, own documents, deal status, agent messages |
| External Provider | Assigned service requests, permissioned context, submission channels |

---

## 5. Permissions & Accountability Model

- **Individual accounts:** Each user has a personal identity/account independent of any organization (A04).
- **Organization-scoped permissions:** When acting within an organization/team, permissions are scoped to that organization and the user's role within it.
- **Multiple memberships:** A user can belong to multiple organizations/teams, with separate permission scopes per membership (A04).
- **Client data ownership:** Clients/counterparties are owned by the organization/professional that created them; sharing requires explicit authorization (RP-004, RP-017).
- **AI accountability:** Every consequential AI action is attributable to a user/organization and requires authorization per the AI autonomy model (A07, RP-012, RP-013).
- **Auditability:** All user and AI actions are recorded in the audit trail (A08, A09).

---

## 6. Product Capabilities Required per User Type

| Capability | Independent | Team Member | Agency Mgmt | Sales Manager | Client | External Provider |
|------------|-------------|-------------|-------------|---------------|--------|-------------------|
| Identity & account | ✓ | ✓ | ✓ | ✓ | ✓ (portal) | (integration) |
| Organizations & teams | (own) | ✓ | ✓ | ✓ | | |
| CRM & relationships | ✓ | ✓ | ✓ | ✓ | (own) | |
| Clients & counterparties | ✓ | ✓ | ✓ | ✓ | (own) | |
| Property & listing | ✓ | ✓ | ✓ | | | |
| Deal & transaction | ✓ | ✓ | ✓ | ✓ | (own) | |
| Document management | ✓ | ✓ | ✓ | | (own review) | (submission) |
| Document intelligence/OCR | ✓ | ✓ | ✓ | | | |
| Financial accounting | ✓ | (org) | ✓ | | | |
| Tax & regulatory | ✓ | (org) | ✓ | | | |
| BPM & workflow automation | ✓ | ✓ | ✓ | | | |
| AI agents & ops | ✓ | ✓ | ✓ | | | |
| Knowledge management | ✓ | ✓ | ✓ | | | |
| Analytics & reporting | ✓ | | ✓ | ✓ | | |
| Risk detection & compliance | ✓ | ✓ | ✓ | | | |
| Communications & notifications | ✓ | ✓ | ✓ | ✓ | ✓ | |
| Tasks/activities/calendar | ✓ | ✓ | | ✓ | | |
| External integrations | ✓ | ✓ | ✓ | | | ✓ |
| Platform admin & governance | | | ✓ | | | |

---

## 7. Principles Addressed

RP-001 (Unified Platform), RP-002 (Multi-level Market Audience), RP-003 (Unified Data Model), RP-004 (Relationship Management), RP-012 (Hybrid AI Autonomy), RP-013 (Human Control and Accountability), RP-014 (Business Process Automation), RP-015 (Management Transparency), RP-017 (Security and Tenant Isolation).

---

## 8. Packages Responsible

- **A (this package):** User types, goals, workflows, permissions (this artifact).
- **B (Domain Architecture):** User, organization, team, client, counterparty domain models.
- **D (Backend Architecture):** Authentication, authorization, role-based access control APIs.
- **F (Frontend Architecture):** User interfaces per user type, client portal.
- **G (Security & Compliance):** Permission model, tenant isolation, audit trail.
