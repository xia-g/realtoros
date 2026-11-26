# A05 — Product Functional Domains

**Package:** P0.6-A — Product & Platform Architecture  
**Artifact:** A05  
**Status:** Draft (PROPOSED — pending owner review)  
**Mode:** Architecture design only — no implementation

---

## 1. Product Capability Map Overview

REALTOROS capabilities are organized into **20 functional domains**. Each domain is classified as:

- **Core Product Domain** — central to the platform's value proposition; always present.
- **Shared Platform Capability** — used across multiple domains; provided as a platform service.
- **Optional Extension** — configurable per organization; not required for all deployments.

Shared platform services (search, notifications, tasks, files, audit, workflow, permissions, events, reference data, knowledge retrieval, reporting, AI context) are detailed in A08.

---

## 2. Capability Domain Details

### D1. Identity, Accounts & Access

| Attribute | Description |
|-----------|-------------|
| Purpose | User authentication, account lifecycle, sessions, MFA, password management |
| Main users | All authenticated users, platform admins |
| Core responsibilities | Registration, login, logout, session management, MFA, account recovery, profile |
| Inputs | Credentials, MFA tokens, recovery requests |
| Outputs | Authenticated sessions, access tokens, account state |
| Dependencies | None (platform foundation) |
| Classification | Core Product Domain |

### D2. Organizations, Agencies & Teams

| Attribute | Description |
|-----------|-------------|
| Purpose | Organization lifecycle, team lifecycle, membership, invitations, delegation |
| Main users | Agency owners, management, team leads, independent professionals |
| Core responsibilities | Org creation, onboarding (tax regime, legal form), team formation, membership management, invitations, roles, delegation |
| Inputs | Org registration data, membership requests, role assignments |
| Outputs | Organizations, teams, memberships, invitations |
| Dependencies | D1 (Identity), A04 model |
| Classification | Core Product Domain |

### D3. CRM & Relationship Management

| Attribute | Description |
|-----------|-------------|
| Purpose | Manage clients, counterparties, relationships, interactions, relationship history |
| Main users | Agents, realtors, sales managers, team members |
| Core responsibilities | Client/counterparty records, relationship tracking, interaction logging, relationship stages, relationship ownership |
| Inputs | Client data, interaction records, relationship events |
| Outputs | Client/counterparty profiles, relationship graphs, interaction history |
| Dependencies | D1, D2, A04 (ownership), D4 |
| Classification | Core Product Domain |

### D4. Clients & Counterparties

| Attribute | Description |
|-----------|-------------|
| Purpose | Client and counterparty management as transaction parties |
| Main users | Agents, sales managers, agency management |
| Core responsibilities | Client onboarding, counterparty identification, role in transaction (buyer/seller/landlord/tenant), document signing parties |
| Inputs | Client/counterparty data, transaction party assignments |
| Outputs | Client/counterparty records, party-role assignments |
| Dependencies | D3, D2 (ownership), D10 (regulatory KYC) |
| Classification | Core Product Domain |

### D5. Property & Listing Management

| Attribute | Description |
|-----------|-------------|
| Purpose | Property records, cadastral data, listings, property matching |
| Main users | Agents, realtors, agency management, clients (view) |
| Core responsibilities | Property intake, cadastral number management, listing creation, property status, matching criteria, listing publication coordination |
| Inputs | Property data, cadastral extracts, listing criteria |
| Outputs | Property records, listings, match results |
| Dependencies | D2 (ownership), D10 (regulatory), D19 (portal integration) |
| Classification | Core Product Domain |

### D6. Deal & Transaction Management

| Attribute | Description |
|-----------|-------------|
| Purpose | Deal lifecycle, stages, negotiation, coordination, completion |
| Main users | Agents, sales managers, agency management, clients (portal view) |
| Core responsibilities | Deal initiation, stage progression, negotiation tracking, transaction coordination, completion, post-transaction |
| Inputs | Deal data, party assignments, property references, document references |
| Outputs | Deal records, stage history, transaction state, completion records |
| Dependencies | D3, D4, D5, D7 (documents), D8 (accounting), D10 (regulatory checks) |
| Classification | Core Product Domain |

### D7. Document Management

| Attribute | Description |
|-----------|-------------|
| Purpose | Document intake, storage, versioning, lifecycle, promotion |
| Main users | All users, clients (portal review) |
| Core responsibilities | Document upload, storage, versioning, lifecycle states (UPLOADED→VALIDATED→ACCEPTED→PROCESSING→ANALYZED→READY→ROUTED→ARCHIVED), promotion, access control |
| Inputs | Document files, version metadata, lifecycle events |
| Outputs | Document records, versions, lifecycle state |
| Dependencies | D1, D2 (tenant), D6 (deal context), D8 (OCR) |
| Classification | Core Product Domain |

### D8. Document Intelligence & OCR

| Attribute | Description |
|-----------|-------------|
| Purpose | OCR processing, document classification, data extraction, verification, ДКП/contract normalization |
| Main users | Agents, transaction coordinators, OCR reviewers |
| Core responsibilities | OCR text extraction (Tesseract 5, CPU-only, rus+eng), document type classification, field extraction, ДКП→contract normalization, verification routing, human review |
| Inputs | Document files, OCR configuration, review decisions |
| Outputs | Extracted text, classified type, extracted fields, verification status |
| Dependencies | D7, OCRNode (external), LLM (external), A07 (AI approval for consequential extraction) |
| Classification | Core Product Domain |

### D9. Financial Accounting

| Attribute | Description |
|-----------|-------------|
| Purpose | Ledger, posting rules, financial intent, tenant-level accounting |
| Main users | Agency management, accountants, agents (own financials) |
| Core responsibilities | Chart of accounts, posting rules, financial intent persistence, ledger entries, tenant-level accounting, reconciliation |
| Inputs | Deal financial intent, posting rules, payment notifications |
| Outputs | Ledger entries, financial statements, reconciliation records |
| Dependencies | D6 (deal context), D2 (tenant/organization), D10 (tax regimes) |
| Classification | Core Product Domain |

### D10. Russian Tax and Regulatory Support

| Attribute | Description |
|-----------|-------------|
| Purpose | Tax regimes, regulatory checks, reporting, compliance |
| Main users | Agency management, accountants, compliance officers |
| Core responsibilities | Tax regime management, regulatory requirement tracking, compliance checking, reporting to authorities, regulation updates |
| Inputs | Transaction data, tax regime config, regulation updates |
| Outputs | Compliance status, regulatory reports, check results |
| Dependencies | D6, D9, external regulation sources |
| Classification | Core Product Domain (Russian market) |

### D11. Business Process Management

| Attribute | Description |
|-----------|-------------|
| Purpose | Process definitions, workflow templates, automation design |
| Main users | Agency management, process owners |
| Core responsibilities | Process definition, workflow templates, stage definitions, role assignments, SLA definitions |
| Inputs | Process models, template definitions |
| Outputs | Process definitions, workflow instances |
| Dependencies | D6 (deal lifecycle), D12 (automation) |
| Classification | Core Product Domain |

### D12. Workflow Automation

| Attribute | Description |
|-----------|-------------|
| Purpose | Trigger-based automation, task creation, escalation, recovery |
| Main users | All users (via automation), agency management (config) |
| Core responsibilities | Event-triggered actions, automatic task creation, escalation on SLA breach, error recovery, feature-flagged activation |
| Inputs | Events, trigger conditions, automation configs |
| Outputs | Automated tasks, notifications, escalations |
| Dependencies | D11 (BPM), D17 (notifications), D18 (tasks), A08 (event mechanisms) |
| Classification | Core Product Domain |

### D13. AI Agents and AI Operations

| Attribute | Description |
|-----------|-------------|
| Purpose | AI agents, tools, autonomy levels, human approval, audit |
| Main users | All users (AI assistance), agency management (AI policy) |
| Core responsibilities | AI agent orchestration, tool authorization, autonomy level enforcement, human approval gates, confidence scoring, risk classification, audit of AI actions |
| Inputs | User requests, context (documents, knowledge, deals), AI policy |
| Outputs | AI recommendations, preparations, executions (authorized), audit records |
| Dependencies | D7, D8, D10 (knowledge), LLM provider, A07 model, A08 (AI context) |
| Classification | Core Product Domain |

### D14. Knowledge Management

| Attribute | Description |
|-----------|-------------|
| Purpose | Knowledge base, retrieval, grounding, graph |
| Main users | All users, AI agents |
| Core responsibilities | Knowledge ingestion, document-to-knowledge sync, retrieval, grounding for AI, knowledge graph, revision tracking |
| Inputs | Documents, deal data, regulation updates, user contributions |
| Outputs | Knowledge articles, graph edges, retrieval results, grounded context |
| Dependencies | D7, D8, D10, A08 (knowledge retrieval service) |
| Classification | Core Product Domain |

### D15. Analytics and Reporting

| Attribute | Description |
|-----------|-------------|
| Purpose | Dashboards, metrics, exports, management transparency |
| Main users | Agency management, sales managers, independent professionals |
| Core responsibilities | Dashboards, deal pipeline metrics, financial reports, agent performance, compliance reporting, data exports |
| Inputs | Deal data, financial data, activity data, user interactions |
| Outputs | Dashboards, reports, exports, metrics |
| Dependencies | D6, D9, D17, D18, A08 (reporting service) |
| Classification | Core Product Domain |

### D16. Risk Detection and Compliance

| Attribute | Description |
|-----------|-------------|
| Purpose | Risk scoring, compliance checking, audit |
| Main users | Compliance officers, agency management, agents |
| Core responsibilities | Deal risk scoring, ownership risk, minor owner detection, mortgage/restriction checks, compliance audit, deal completeness |
| Inputs | Deal data, document data, registry data, client data |
| Outputs | Risk scores, compliance results, audit flags |
| Dependencies | D6, D7, D10, external data sources |
| Classification | Core Product Domain |

### D17. Communications and Notifications

| Attribute | Description |
|-----------|-------------|
| Purpose | In-platform messaging, notifications, email/integration channels |
| Main users | All users, clients (portal) |
| Core responsibilities | In-app notifications, email notifications, message threading, notification preferences, delivery tracking |
| Inputs | Notification events, message content, recipient preferences |
| Outputs | Delivered notifications, messages, delivery status |
| Dependencies | D1, D2, A08 (notifications service), external email providers |
| Classification | Shared Platform Capability |

### D18. Tasks, Activities and Calendar

| Attribute | Description |
|-----------|-------------|
| Purpose | Task lifecycle, activities, calendar, reminders |
| Main users | All users, sales managers, team leads |
| Core responsibilities | Task creation, assignment, status progression, activity logging, calendar view, reminders, escalation |
| Inputs | Task data, activity events, calendar entries |
| Outputs | Tasks, activities, calendar entries, reminders |
| Dependencies | D1, D2, D6, A08 (tasks service) |
| Classification | Shared Platform Capability |

### D19. External Integrations

| Attribute | Description |
|-----------|-------------|
| Purpose | Integration framework, adapters, event publishing/subscribing |
| Main users | Agency management (config), external providers |
| Core responsibilities | Integration onboarding, adapter management (banks, Rosreestr, notaries, listing portals), event publishing, webhook handling, credential management |
| Inputs | Integration configs, external events, webhooks |
| Outputs | Integration results, published events, synced data |
| Dependencies | A03 boundaries, A08 (event mechanisms) |
| Classification | Core Product Domain |

### D20. Platform Administration and Governance

| Attribute | Description |
|-----------|-------------|
| Purpose | Tenant management, audit trail, admin oversight, feature flags |
| Main users | Platform admins, organization admins |
| Core responsibilities | Tenant onboarding, audit trail viewing, feature flag management, system health, admin oversight |
| Inputs | Admin actions, audit queries, feature flag toggles |
| Outputs | Admin reports, audit trails, feature flag states |
| Dependencies | All domains, A08 (audit trail), A09 |
| Classification | Core Product Domain |

---

## 3. Missing Capabilities (Identified, Not Yet Implemented)

1. **Client/counterparty portal** — controlled interface for clients to view own deals/documents (partially implied by D7/D6 but not fully specified)
2. **Cross-organization sharing agreements** — explicit object-level sharing between organizations
3. **AI policy management** — per-organization AI autonomy policies and approval rules
4. **Feature flag management** — per-organization feature flags (e.g., automation activation)
5. **Regulation change management** — tracking and applying Rosreestr/FNS/Minfin updates
6. **Deal completeness scoring** — automated deal readiness scoring (partially in backlog)

---

## 4. Overlapping Domains (Resolved)

| Overlap | Resolution |
|---------|------------|
| D3 (CRM) vs D4 (Clients & Counterparties) | D3 = relationship/interaction layer; D4 = transaction-party records. D4 depends on D3. |
| D6 (Deal) vs D11 (BPM) | D6 = deal-specific lifecycle; D11 = generic process definitions. D6 uses D11 templates. |
| D12 (Workflow Automation) vs D13 (AI Agents) | D12 = rule-based deterministic automation; D13 = AI-based with human approval. Complementary. |
| D17 (Notifications) vs D18 (Tasks) | D17 = message/notification delivery; D18 = task lifecycle. D12 creates tasks, D17 delivers notifications about them. |

---

## 5. Shared Platform Services (from A08)

Used by multiple domains: unified search, notifications, tasks/activities, file/document infrastructure, audit trail, workflow engine, permissions, event/integration mechanisms, shared reference data, knowledge retrieval, reporting/analytics, AI context management.

---

## 6. Domain Dependency Summary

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

## 7. Principles Addressed

RP-001 (Unified Platform), RP-003 (Unified Data Model), RP-004 (Relationship Management), RP-005 (Property Management), RP-006 (Transaction Lifecycle Management), RP-007 (Document Management and Intelligence), RP-008 (Financial Accounting), RP-009 (Russian Legal and Regulatory Alignment), RP-010 (Unified Knowledge Base), RP-011 (Intelligent Analysis and Risk Detection), RP-012 (Hybrid AI Autonomy), RP-013 (Human Control and Accountability), RP-014 (Business Process Automation), RP-015 (Management Transparency), RP-016 (Business-Domain Extensibility), RP-017 (Security and Tenant Isolation).

---

## 8. Packages Responsible

- **A (this package):** Capability map, domain classification, missing/overlap analysis (this artifact).
- **B (Domain Architecture):** Domain entities for each capability.
- **C (Database Architecture):** Schema per domain with tenant isolation.
- **D (Backend Architecture):** APIs/services per domain.
- **E (AI Architecture):** D13 AI agent implementation details.
- **F (Frontend Architecture):** UI per domain.
- **G (Security & Compliance):** Permissions, tenant isolation per domain.
