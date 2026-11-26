# A08 — Cross-Domain Interaction & Shared Platform Services

**Package:** P0.6-A — Product & Platform Architecture  
**Artifact:** A08  
**Status:** Draft (PROPOSED — pending owner review)  
**Mode:** Architecture design only — no implementation

---

## 1. Purpose

Shared platform capabilities are used across multiple product domains (A05). They are provided as platform services rather than being re-implemented per domain. Business domains consume these services through well-defined interfaces.

---

## 2. Shared Platform Services Catalog

### S1. Unified Search

| Attribute | Description |
|-----------|-------------|
| Purpose | Cross-domain search over clients, properties, deals, documents, knowledge |
| Main users | All users |
| Core responsibilities | Full-text search, filters, facets, result ranking, search across tenants/orgs (scoped) |
| Inputs | Search query, filters, user context |
| Outputs | Search results (ranked, scoped to user's tenant/org) |
| Dependencies | D7 (documents), D4 (clients), D5 (properties), D6 (deals), D14 (knowledge) |
| Classification | Shared Platform Capability |

### S2. Notifications

| Attribute | Description |
|-----------|-------------|
| Purpose | In-app notifications, email, message delivery |
| Main users | All users, clients (portal) |
| Core responsibilities | Notification creation, delivery, preferences, tracking, templates |
| Inputs | Notification events, recipients, content |
| Outputs | Delivered notifications, delivery status |
| Dependencies | D1 (users), D2 (orgs), external email providers |
| Classification | Shared Platform Capability |

### S3. Tasks & Activities

| Attribute | Description |
|-----------|-------------|
| Purpose | Task lifecycle, activities, calendar, reminders |
| Main users | All users, sales managers, team leads |
| Core responsibilities | Task creation, assignment, status, activity logging, calendar, reminders, escalation |
| Inputs | Task data, activity events |
| Outputs | Tasks, activities, calendar entries, reminders |
| Dependencies | D1, D2, D6 |
| Classification | Shared Platform Capability |

### S4. File & Document Infrastructure

| Attribute | Description |
|-----------|-------------|
| Purpose | Document storage, versioning, access, lifecycle |
| Main users | All users |
| Core responsibilities | Object storage, versioning, access control, lifecycle state machine, promotion |
| Inputs | Document files, lifecycle events |
| Outputs | Document records, versions, access URLs |
| Dependencies | D7 (documents), D2 (tenant) |
| Classification | Shared Platform Capability |

### S5. Audit Trail

| Attribute | Description |
|-----------|-------------|
| Purpose | Immutable record of all user and AI actions |
| Main users | Admins, compliance officers, auditors |
| Core responsibilities | Event capture, immutability, querying, export, AI action attribution |
| Inputs | Audit events (user actions, AI actions, system events) |
| Outputs | Audit records, audit reports |
| Dependencies | All domains, D13 (AI actions) |
| Classification | Shared Platform Capability |

### S6. Workflow Engine

| Attribute | Description |
|-----------|-------------|
| Purpose | Process execution, state transitions, workflow orchestration |
| Main users | Process owners, agents, automation |
| Core responsibilities | Workflow definition, instance execution, state transitions, step orchestration |
| Inputs | Process definitions, trigger events |
| Outputs | Workflow instances, state transitions |
| Dependencies | D11 (BPM), D12 (automation), D6 (deal lifecycle) |
| Classification | Shared Platform Capability |

### S7. Permissions

| Attribute | Description |
|-----------|-------------|
| Purpose | Authorization, RBAC, role management, access checks |
| Main users | All users, admins |
| Core responsibilities | Role definition, permission checks, membership-scoped access, delegation |
| Inputs | User, action, resource, context |
| Outputs | Allow/deny decisions |
| Dependencies | D1, D2, A04 model |
| Classification | Shared Platform Capability |

### S8. Event & Integration Mechanisms

| Attribute | Description |
|-----------|-------------|
| Purpose | Event publishing/subscribing, integration adapters, webhooks |
| Main users | External providers, platform services |
| Core responsibilities | Event bus, adapters (banks, Rosreestr, notaries, portals), webhook handling |
| Inputs | Events, external callbacks, webhooks |
| Outputs | Published events, integration results |
| Dependencies | D19 (integrations), A03 boundaries |
| Classification | Shared Platform Capability |

### S9. Shared Reference Data

| Attribute | Description |
|-----------|-------------|
| Purpose | Common reference data (deal stages, document types, tax regimes, regions) |
| Main users | All domains |
| Core responsibilities | Reference data management, versioning, change propagation |
| Inputs | Reference data updates |
| Outputs | Reference data sets |
| Dependencies | D10 (tax regimes), D7 (document types), D6 (deal stages) |
| Classification | Shared Platform Capability |

### S10. Knowledge Retrieval

| Attribute | Description |
|-----------|-------------|
| Purpose | Knowledge base retrieval, grounding for AI |
| Main users | AI agents, users |
| Core responsibilities | Semantic/keyword retrieval, grounding, document-to-knowledge sync |
| Inputs | Queries, context |
| Outputs | Retrieved knowledge, grounded context |
| Dependencies | D14 (knowledge), D7 (documents) |
| Classification | Shared Platform Capability |

### S11. Reporting & Analytics

| Attribute | Description |
|-----------|-------------|
| Purpose | Dashboards, metrics, exports |
| Main users | Management, sales managers |
| Core responsibilities | Metric computation, dashboard generation, report exports |
| Inputs | Deal, financial, activity data |
| Outputs | Dashboards, reports, exports |
| Dependencies | D6, D9, D15 |
| Classification | Shared Platform Capability |

### S12. AI Context Management

| Attribute | Description |
|-----------|-------------|
| Purpose | AI context assembly, grounding, per-user/org context |
| Main users | AI agents, D13 |
| Core responsibilities | Context assembly (user, org, tenant, workspace), grounding retrieval, context scoping |
| Inputs | User context, request |
| Outputs | Assembled AI context |
| Dependencies | D1, D2, A04, D14, D10 |
| Classification | Shared Platform Capability |

---

## 3. Platform Service vs Business Domain Classification

| Capability | Classification | Reason |
|------------|---------------|--------|
| Unified Search (S1) | Shared Platform | Used by all domains |
| Notifications (S2) | Shared Platform | Used by all domains |
| Tasks & Activities (S3) | Shared Platform | Used by deals, CRM, automation |
| File & Document Infrastructure (S4) | Shared Platform | Used by documents, deals, OCR |
| Audit Trail (S5) | Shared Platform | Cross-cutting compliance requirement |
| Workflow Engine (S6) | Shared Platform | Used by deal lifecycle, BPM, automation |
| Permissions (S7) | Shared Platform | Cross-cutting security requirement |
| Event & Integration Mechanisms (S8) | Shared Platform | Used by integrations, automation |
| Shared Reference Data (S9) | Shared Platform | Used by all domains |
| Knowledge Retrieval (S10) | Shared Platform | Used by AI, search, documents |
| Reporting & Analytics (S11) | Shared Platform | Used by management across domains |
| AI Context Management (S12) | Shared Platform | Used by all AI agents |

Business domains (D1–D20 from A05) own their business logic and consume shared services.

---

## 4. Cross-Domain Interaction Example (Deal Journey)

```
Deal Creation (D6)
  → Permissions check (S7)
  → Task creation (S3)
  → Notification (S2)
  → Document upload (S4)
  → OCR processing (D8)
  → Knowledge indexing (S10)
  → Risk check (D16)
  → Financial intent (D9)
  → Ledger entry (D9)
  → Audit record (S5) at each step
  → Event published (S8)
```

---

## 5. Principles Addressed

RP-001 (Unified Platform), RP-003 (Unified Data Model), RP-008 (Financial Accounting), RP-010 (Unified Knowledge Base), RP-014 (Business Process Automation), RP-017 (Security and Tenant Isolation), RP-018 (End-to-End Implementation Traceability).

---

## 6. Packages Responsible

- **A (this package):** Shared platform service catalog (this artifact).
- **D (Backend Architecture):** Service implementation, APIs.
- **C (Database Architecture):** Shared service data (audit, events, reference data).
- **E (AI Architecture):** AI context management service.
- **G (Security & Compliance):** Permissions service, audit trail.
