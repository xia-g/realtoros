# REALTOROS — P0.6-D2 DOMAIN TO CODE MAPPING

**Package:** `pkg-backend-002`  
**Phase:** P0.6-D Backend Architecture Alignment & Implementation  
**Status:** COMPLETE & VERIFIED

---

## 1. Domain Boundaries and Aggregate Mapping

The table below maps all 20 business domains and 27 aggregates defined in Package B and Package D to their clean target Python source implementations in `backend/domains/` and `backend/platform/`.

| Domain ID | Domain Name | Aggregate ID | Aggregate Root | Python Module | Physical Tables (C03/C10) |
|---|---|---|---|---|---|
| **D01** | Identity & Access | A-1 | `User` | `backend/domains/identity/models.py` | `app.users`, `app.user_credentials`, `app.user_sessions` |
| **D02** | Organization & Tenancy | A-2 | `Organization` | `backend/domains/organization/models.py` | `app.organizations`, `app.teams`, `app.workspaces`, `app.memberships` |
| **D02** | Organization & Tenancy | A-3 | `Tenant` | `backend/domains/organization/models.py` | `app.tenants` |
| **D03** | CRM & Clients | A-4 | `Client` | `backend/domains/crm/models.py` | `app.clients`, `app.client_preferences` |
| **D03** | CRM & Clients | A-5 | `Counterparty` | `backend/domains/crm/models.py` | `app.counterparties` |
| **D04** | Interactions & Relationships | A-6 | `Relationship` | `backend/domains/interaction/models.py` | `app.relationships`, `app.interactions` |
| **D05/D06** | Property & Listing | A-7 | `Property` | `backend/domains/property/models.py` | `app.properties`, `app.cadastral_references`, `app.property_rights`, `app.listings` |
| **D07** | Deal Management | A-8 | `Deal` | `backend/domains/deal/models.py` | `app.deals`, `app.deal_parties`, `app.deal_workflow_instances` |
| **D08** | Business Process Workflow | A-16 | `ProcessDefinition` | `backend/domains/workflow/models.py` | `app.process_definitions`, `app.stage_definitions`, `app.sla_definitions` |
| **D08** | Business Process Workflow | A-17 | `WorkflowTemplate` | `backend/domains/workflow/models.py` | `app.workflow_templates` |
| **D08** | Business Process Workflow | A-18 | `AutomationRule` | `backend/domains/workflow/models.py` | `app.automation_rules` |
| **D09** | Document Management | A-9 | `Document` | `backend/domains/document/models.py` | `app.documents`, `app.document_versions`, `app.document_access_grants` |
| **D10** | Russian Tax & Regulatory Support | A-13 | `TaxRegime` | `backend/domains/regulatory/models.py` | `app.tax_regimes` *(Gated L-001..L-007)* |
| **D11** | Document Intelligence | A-10 | `ExtractedData` | `backend/domains/doc_intelligence/models.py` | `app.extracted_data`, `app.extracted_field_items` |
| **D12** | Financial Settlement | A-11 | `FinancialIntent` | `backend/domains/settlement/models.py` | `app.financial_intents` |
| **D13** | Financial Accounting | A-12 | `LedgerEntry` | `backend/domains/accounting/models.py` | `app.ledger_entries`, `app.posting_legs`, `app.chart_of_accounts` |
| **D14** | Unified Knowledge Base | A-21 | `KnowledgeArticle` | `backend/domains/knowledge/models.py` | `app.knowledge_articles`, `app.knowledge_revisions` |
| **D15** | AI Agents & Policies | A-19 | `AIAgent` | `backend/domains/ai_agents/models.py` | `app.ai_agents`, `app.ai_actions` |
| **D15** | AI Agents & Policies | A-20 | `AIPolicy` | `backend/domains/ai_agents/models.py` | `app.ai_policies` |
| **D16** | Risk Detection & Compliance | A-14 | `ComplianceCheck` | `backend/domains/compliance/models.py` | `app.compliance_checks` *(Gated L-001..L-007)* |
| **D16** | Risk Detection & Compliance | A-15 | `RiskScore` | `backend/domains/compliance/models.py` | `app.risk_scores` *(Gated L-001..L-007)* |
| **D17** | Communication & Notifications | A-23 | `Notification` | `backend/domains/communication/models.py` | `app.notifications` |
| **D18** | Scheduling & Task Automation | A-24 | `Task` | `backend/domains/scheduling/models.py` | `app.tasks`, `app.task_activities`, `app.task_reminders` |
| **D19** | Integrations & Feature Flags | A-25 | `IntegrationAdapter` | `backend/domains/integration/models.py` | `app.integration_adapters` |
| **D19** | Integrations & Feature Flags | A-26 | `FeatureFlag` | `backend/domains/integration/models.py` | `app.feature_flags` |
| **D20** | Platform Administration | A-22 | `Metric` | `backend/domains/platform_admin/models.py` | `app.metrics` |
| **D20** | Platform Administration | A-27 | `AuditRecordAggregate` | `backend/domains/platform_admin/models.py` | `audit.audit_records` |

---

## 2. Shared Aggregate Contracts (`backend/domains/shared/`)

- `Entity`: Base identity (`id: UUID`), creation timestamps (`created_at`).
- `ValueObject`: Immutable dataclasses with value equality semantics.
- `DomainEvent`: Immutable event representation with `(tenant_id, aggregate_type, aggregate_id, event_type, payload, occurred_at)`.
- `AggregateRoot`: Extends `Entity` with:
  - `tenant_id: UUID` (mandatory tenant scoping).
  - `version: int` (optimistic concurrency control VC-1).
  - `deleted_at: Optional[datetime]` (soft-delete indicator).
  - `stage_event()` / `poll_events()` (uncommitted domain event accumulation).
