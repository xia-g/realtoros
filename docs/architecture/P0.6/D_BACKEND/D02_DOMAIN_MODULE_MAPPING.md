# D02 — Domain Module Mapping & Boundaries

**Package:** P0.6-D — Backend Architecture  
**Artifact:** D02  
**Package ID:** `pkg-backend-002`  
**Phase:** P0.6-D  
**Status:** PROPOSED — ARCHITECTURE DESIGN COMPLETE (R1 RECONCILED)  
**Baseline:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Decision Alignment:** `ADR-P0.6-D-001`, `ADR-P0.6-D-002`, `ADR-P0.6-D-003`  
**Reconciliation Target:** `C03_AGGREGATE_PERSISTENCE_MAPPING.md` §2.3 (59 aggregate tables + 8 infrastructure tables)

---

## 1. Domain-to-Module 1:1 Mapping Matrix (Exact C03 Conformance)

Every one of the 20 authoritative business domains defined in Package A (`A05_PRODUCT_CAPABILITY_MAP.md`) and Package B (`B01_DOMAIN_INVENTORY.md`) maps to exactly one backend module under `backend/domains/`. 

All physical tables are verified against the authoritative 59-table index in **Package C C03 §2.3** and executable bootstrap specifications in **C10**:

| Domain ID | Domain Name | Target Module Path | Primary Aggregates (B04) | Authoritative DB Tables (C03 §2.3 / C10) |
|---|---|---|---|---|
| **D01** | Identity & Access Management | `backend/domains/identity/` | A-1 `User` | `public.users`, `public.user_credentials`, `public.user_sessions`, `public.user_mfa_devices`, `public.user_recovery_tokens` |
| **D02** | Organization & Tenancy | `backend/domains/organization/` | A-2 `Organization`, A-3 `Tenant` | `app.organizations`, `app.teams`, `app.memberships`, `app.invitations`, `app.delegations`, `app.workspaces`, `app.business_ownership`, `public.tenants`, `public.tenant_configurations` |
| **D03** | Client Relationship Mgmt (CRM) | `backend/domains/crm/` | A-4 `Client`, A-5 `Counterparty` | `app.clients`, `app.client_preferences`, `app.client_qualification_history`, `app.counterparties` |
| **D04** | Interaction & Contact Mgmt | `backend/domains/interaction/` | A-6 `Relationship` | `app.relationships`, `app.interactions` |
| **D05** | Property Asset Management | `backend/domains/property/` | A-7 `Property` | `app.properties`, `app.listings`, `app.cadastral_references`, `app.property_rights` |
| **D06** | Property Listing & MLS | `backend/domains/listing/` | A-7 `Property` *(Listing sub-aggregate)* | `app.listings`, `app.cadastral_references` *(mapped through A-7 composition)* |
| **D07** | Deal & Transaction Mgmt | `backend/domains/deal/` | A-8 `Deal` | `app.deals`, `app.deal_parties`, `app.deal_workflow_instances` |
| **D08** | Transaction Workflow Engine | `backend/domains/workflow/` | A-16 `ProcessDefinition`, A-17 `WorkflowTemplate` | `app.process_definitions`, `app.stage_definitions`, `app.sla_definitions`, `app.workflow_templates` |
| **D09** | Document Lifecycle & Vault | `backend/domains/document/` | A-9 `Document` | `app.documents`, `app.document_versions`, `app.document_access_grants` |
| **D10** | Russian Tax & Regulatory | `backend/domains/regulatory/` | A-13 `TaxRegime` | `app.tax_regimes` *(L-001..L-007 Gated)* |
| **D11** | Doc Intelligence & OCR | `backend/domains/doc_intelligence/` | A-10 `ExtractedData` | `app.extracted_data_records`, `app.extracted_field_items` |
| **D12** | Financial Obligations | `backend/domains/settlement/` | A-11 `FinancialIntent` | `app.financial_intents` |
| **D13** | Double-Entry Accounting | `backend/domains/accounting/` | A-12 `LedgerEntry` | `app.ledger_entries`, `app.posting_legs`, `app.chart_of_accounts` |
| **D14** | Knowledge Graph & Semantics | `backend/domains/knowledge/` | A-21 `KnowledgeArticle` | `app.knowledge_articles`, `app.knowledge_revisions` |
| **D15** | AI Agent Runtime | `backend/domains/ai_agents/` | A-19 `AIAgent`, A-20 `AIPolicy` | `app.ai_agents`, `app.ai_actions`, `app.ai_approval_gates`, `app.ai_policies` |
| **D16** | AML, Risk & Compliance | `backend/domains/compliance/` | A-14 `ComplianceCheck`, A-15 `RiskScore` | `app.compliance_check_results`, `app.risk_scores` *(L-001..L-007 Gated)* |
| **D17** | Communications & Notifs | `backend/domains/communication/` | A-23 `Notification` | `app.notifications` |
| **D18** | Tasks, Scheduling & Calendar | `backend/domains/scheduling/` | A-24 `Task` | `app.tasks`, `app.task_activities`, `app.task_reminders` |
| **D19** | External Integrations | `backend/domains/integration/` | A-25 `IntegrationAdapter`, A-26 `FeatureFlag` | `app.integration_adapters`, `app.feature_flags` |
| **D20** | Platform Administration | `backend/domains/platform_admin/` | A-27 `AuditRecord`, Platform Infra | `public.system_settings`, `audit.audit_records`, `outbox.outbox_events`, `outbox.event_dedup`, `outbox.aggregate_sequences`, `outbox.dead_letter_events` |

---

## 2. Detailed Module Responsibilities & Reconciled Boundaries

### 2.1 Identity & Access Management (`domains/identity/`)
- **Owned Aggregate:** A-1 `User`
- **Tables Owned (C03 §2.3):** `public.users` (root), `public.user_credentials`, `public.user_sessions`, `public.user_mfa_devices`, `public.user_recovery_tokens`.
- **Schema Placement:** Placed in `public` schema by design (identity plane, non-tenant-partitioned).
- **Core Responsibilities:** Global user identity, credential management (Argon2id password hashes), active user sessions, MFA verification, account recovery.
- **Boundary Invariant:** IAM does not manage organizational memberships or tenant workspaces (delegated to D02).

### 2.2 Organization & Tenancy (`domains/organization/`)
- **Owned Aggregates:** A-2 `Organization`, A-3 `Tenant`
- **Tables Owned (C03 §2.3):** `app.organizations`, `app.teams`, `app.memberships`, `app.invitations`, `app.delegations`, `app.workspaces`, `app.business_ownership`, `public.tenants`, `public.tenant_configurations`.
- **Core Responsibilities:** Multi-tenant workspace resolution, organizational team structure, membership lifecycle, invitations, delegations, and formal business ownership relations.
- **Boundary Invariant:** Resolves the authoritative `tenant_id` and membership entitlements required for `platform/session` to invoke `app.bind_session`.

### 2.3 Client Relationship Management (`domains/crm/`)
- **Owned Aggregates:** A-4 `Client`, A-5 `Counterparty`
- **Tables Owned (C03 §2.3):** `app.clients`, `app.client_preferences`, `app.client_qualification_history`, `app.counterparties`.
- **Core Responsibilities:** Client profiles, client preferences, qualification progression history, counterparty registry.
- **Boundary Invariant:** Tracks CRM master records. Does not store transaction parties (delegated to D07 `app.deal_parties`).

### 2.4 Interaction & Contact Management (`domains/interaction/`)
- **Owned Aggregate:** A-6 `Relationship`
- **Tables Owned (C03 §2.3):** `app.relationships`, `app.interactions`.
- **Core Responsibilities:** Relationship state, interaction history stream across all client and property touchpoints.

### 2.5 Property Asset Management (`domains/property/`)
- **Owned Aggregate:** A-7 `Property`
- **Tables Owned (C03 §2.3):** `app.properties`, `app.listings`, `app.cadastral_references`, `app.property_rights`.
- **Core Responsibilities:** Physical real estate asset attributes, property rights composition, cadastral references, and primary listing lifecycle representation.
- **Boundary Invariant:** Unique cadastral numbers enforced via partial unique indexes (`WHERE deleted_at IS NULL`).

### 2.6 Property Listing & MLS (`domains/listing/`)
- **Owned Aggregate:** A-7 `Property` *(Listing projection & syndication)*
- **Tables Mapped:** `app.listings`, `app.cadastral_references`.
- **Core Responsibilities:** Marketing representation, asking price, syndication status (Avito, Cian, Domclick).

### 2.7 Deal & Transaction Management (`domains/deal/`)
- **Owned Aggregate:** A-8 `Deal`
- **Tables Owned (C03 §2.3):** `app.deals`, `app.deal_parties`, `app.deal_workflow_instances`.
- **Core Responsibilities:** Core real estate transactions, transaction parties (buyers, sellers, agents), workflow instance binding.
- **Boundary Invariant:** State transitions emit domain events via Transactional Outbox for cross-domain orchestration.

### 2.8 Transaction Workflow Engine (`domains/workflow/`)
- **Owned Aggregates:** A-16 `ProcessDefinition`, A-17 `WorkflowTemplate`
- **Tables Owned (C03 §2.3):** `app.process_definitions`, `app.stage_definitions`, `app.sla_definitions`, `app.workflow_templates`.
- **Core Responsibilities:** Stage definitions, SLA definitions, workflow templates, process state machines.

### 2.9 Document Lifecycle & Vault (`domains/document/`)
- **Owned Aggregate:** A-9 `Document`
- **Tables Owned (C03 §2.3):** `app.documents`, `app.document_versions`, `app.document_access_grants`.
- **Core Responsibilities:** Document metadata, immutable version storage (SHA-256 hashes), access grant permissions.

### 2.10 Russian Tax & Regulatory Support (`domains/regulatory/`)
- **Owned Aggregate:** A-13 `TaxRegime`
- **Tables Owned (C03 §2.3):** `app.tax_regimes`.
- **Boundary Rule:** **SUBJECT TO LEGAL GATES L-001..L-007.** Autonomous execution strictly prohibited; provides reference calculation formulas for human review.

### 2.11 Document Intelligence & OCR (`domains/doc_intelligence/`)
- **Owned Aggregate:** A-10 `ExtractedData`
- **Tables Owned (C03 §2.3):** `app.extracted_data_records`, `app.extracted_field_items`.
- **Core Responsibilities:** OCR extraction jobs, hybrid storage (typed relational core + validated JSONB payload), field-level confidence scores.

### 2.12 Financial Obligations & Settlement (`domains/settlement/`)
- **Owned Aggregate:** A-11 `FinancialIntent`
- **Tables Owned (C03 §2.3):** `app.financial_intents`.
- **Core Responsibilities:** Financial obligation tracking, settlement intents, payment milestones.

### 2.13 Double-Entry Accounting (`domains/accounting/`)
- **Owned Aggregate:** A-12 `LedgerEntry`
- **Tables Owned (C03 §2.3):** `app.ledger_entries`, `app.posting_legs`, `app.chart_of_accounts`.
- **Core Responsibilities:** Balanced double-entry postings (Debit = Credit), immutable ledger, chart of accounts management.

### 2.14 Knowledge Graph & Semantics (`domains/knowledge/`)
- **Owned Aggregate:** A-21 `KnowledgeArticle`
- **Tables Owned (C03 §2.3):** `app.knowledge_articles`, `app.knowledge_revisions`.
- **Core Responsibilities:** Knowledge base articles, immutable revisions, semantic search grounding.

### 2.15 AI Agent Runtime & Orchestration (`domains/ai_agents/`)
- **Owned Aggregates:** A-19 `AIAgent`, A-20 `AIPolicy`
- **Tables Owned (C03 §2.3):** `app.ai_agents`, `app.ai_actions`, `app.ai_approval_gates`, `app.ai_policies`.
- **Core Responsibilities:** AI agent registry, action proposal log, approval gates (G1-G5), tenant autonomy policies.

### 2.16 AML, Risk & Compliance (`domains/compliance/`)
- **Owned Aggregates:** A-14 `ComplianceCheck`, A-15 `RiskScore`
- **Tables Owned (C03 §2.3):** `app.compliance_check_results`, `app.risk_scores`.
- **Boundary Rule:** **SUBJECT TO LEGAL GATES L-001..L-007.** Compliance check logs and risk evaluations.

### 2.17 Communications & Notifications (`domains/communication/`)
- **Owned Aggregate:** A-23 `Notification`
- **Tables Owned (C03 §2.3):** `app.notifications`.
- **Core Responsibilities:** Multi-channel notifications (in-app, Telegram, SMS, Email).

### 2.18 Tasks, Scheduling & Calendar (`domains/scheduling/`)
- **Owned Aggregate:** A-24 `Task`
- **Tables Owned (C03 §2.3):** `app.tasks`, `app.task_activities`, `app.task_reminders`.
- **Core Responsibilities:** User task assignments, reminder schedules, activity logs.

### 2.19 External Integrations (`domains/integration/`)
- **Owned Aggregates:** A-25 `IntegrationAdapter`, A-26 `FeatureFlag`
- **Tables Owned (C03 §2.3):** `app.integration_adapters`, `app.feature_flags`.
- **Core Responsibilities:** External provider gateway adapters, tenant feature toggles.

### 2.20 Platform Administration (`domains/platform_admin/`)
- **Owned Aggregate:** A-27 `AuditRecord`, Platform Infrastructure
- **Tables Owned (C03 §2.3 / C10):** `public.system_settings`, `audit.audit_records`, `outbox.outbox_events`, `outbox.event_dedup`, `outbox.aggregate_sequences`, `outbox.dead_letter_events`.
- **Core Responsibilities:** Platform-level audit trails, centralized outbox reliability infrastructure, global system settings.
