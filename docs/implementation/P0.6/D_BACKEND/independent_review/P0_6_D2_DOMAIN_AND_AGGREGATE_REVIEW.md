# REALTOROS — P0.6-D2 Domain and Aggregate Review

**Task:** `p0-6-d2-ar1`  
**Package:** `pkg-backend-002`  
**Date:** 2026-11-23  
**Role:** Antigravity — Independent Acceptance Authority

---

## 1. DOMAIN INVENTORY VERIFICATION (20 Domains)

All 20 domains are represented in `backend/domains/`. Each domain has a `models.py` file defining aggregate roots, entities, value objects, and repository protocols.

| # | Domain ID | Domain Name | Code File | Aggregate Roots | Status |
|---|-----------|-------------|-----------|-----------------|--------|
| 1 | D01 | Identity | backend/domains/identity/models.py | User | IMPLEMENTED |
| 2 | D02 | Organization | backend/domains/organization/models.py | Organization, Tenant | IMPLEMENTED |
| 3 | D03 | CRM | backend/domains/crm/models.py | Client, Counterparty | IMPLEMENTED |
| 4 | D04 | Interaction | backend/domains/interaction/models.py | Relationship | IMPLEMENTED |
| 5 | D05 | Property | backend/domains/property/models.py | Property | IMPLEMENTED |
| 6 | D06 | Listing | backend/domains/property/models.py | Listing (entity, not root) | IMPLEMENTED |
| 7 | D07 | Deal | backend/domains/deal/models.py | Deal | IMPLEMENTED |
| 8 | D08 | Workflow | backend/domains/workflow/models.py | ProcessDefinition, WorkflowTemplate, AutomationRule | IMPLEMENTED |
| 9 | D09 | Document | backend/domains/document/models.py | Document | IMPLEMENTED |
| 10 | D10 | Regulatory | backend/domains/regulatory/models.py | TaxRegime | IMPLEMENTED |
| 11 | D11 | Document Intelligence | backend/domains/doc_intelligence/models.py | ExtractedData | IMPLEMENTED |
| 12 | D12 | Settlement | backend/domains/settlement/models.py | FinancialIntent | IMPLEMENTED |
| 13 | D13 | Accounting | backend/domains/accounting/models.py | LedgerEntry, ChartOfAccounts | IMPLEMENTED |
| 14 | D14 | Knowledge | backend/domains/knowledge/models.py | KnowledgeArticle | IMPLEMENTED |
| 15 | D15 | AI Agents | backend/domains/ai_agents/models.py | AIAgent, AIPolicy | IMPLEMENTED |
| 16 | D16 | Compliance | backend/domains/compliance/models.py | ComplianceCheck, RiskScore | IMPLEMENTED |
| 17 | D17 | Communication | backend/domains/communication/models.py | Notification | IMPLEMENTED |
| 18 | D18 | Scheduling | backend/domains/scheduling/models.py | Task | IMPLEMENTED |
| 19 | D19 | Integration | backend/domains/integration/models.py | IntegrationAdapter, FeatureFlag | IMPLEMENTED |
| 20 | D20 | Platform Admin | backend/domains/platform_admin/models.py | Metric, AuditRecordAggregate | IMPLEMENTED |

**All 20 domain boundaries are represented correctly.**

---

## 2. AGGREGATE VERIFICATION MATRIX (27 Aggregates)

**Key:**
- IMPLEMENTED_AND_TESTED: Aggregate has full model + invariants + tests + PostgreSQL persistence
- PARTIALLY_IMPLEMENTED: Model + invariants + tests exist, but NO PostgreSQL persistence adapter
- IMPLEMENTED_NOT_TESTED: Model exists but no tests
- NOT_IMPLEMENTED: No code
- BLOCKED: Cannot proceed due to dependency

| # | Aggregate | Domain | Model | Invariants | Version (VC-1) | Soft-Delete | Events | Repository Protocol | Tests | Status |
|---|-----------|--------|-------|------------|----------------|-------------|--------|---------------------|-------|--------|
| A-1 | User | D01 | identity/models.py:26 | email format (39-42) | yes (inherited) | yes (inherited) | yes | identity/models.py:49 | test_domain_aggregates.py | PARTIALLY_IMPLEMENTED |
| A-2 | Organization | D02 | organization/models.py:37 | — | yes | yes | yes | organization/models.py:73 | test_domain_aggregates.py | PARTIALLY_IMPLEMENTED |
| A-3 | Tenant | D02 | organization/models.py:61 | — | yes | yes | yes | organization/models.py:78 | test_domain_aggregates.py | PARTIALLY_IMPLEMENTED |
| A-4 | Client | D03 | crm/models.py:19 | qualify() status transition | yes | yes | yes | crm/models.py:49 | test_domain_aggregates.py | PARTIALLY_IMPLEMENTED |
| A-5 | Counterparty | D03 | crm/models.py:39 | — | yes | yes | yes | crm/models.py:54 | test_domain_aggregates.py | PARTIALLY_IMPLEMENTED |
| A-6 | Relationship | D04 | interaction/models.py:19 | log_interaction() | yes | yes | yes | interaction/models.py:33 | test_domain_aggregates.py | PARTIALLY_IMPLEMENTED |
| A-7 | Property | D05 | property/models.py:32 | cadastral format, price>0 | yes | yes | yes | property/models.py:58 | test_domain_aggregates.py | PARTIALLY_IMPLEMENTED |
| A-8 | Deal | D07 | deal/models.py:29 | stage transitions (54-67) | yes | yes | yes | deal/models.py:78 | test_domain_aggregates.py | PARTIALLY_IMPLEMENTED |
| A-9 | Document | D09 | document/models.py:27 | add_version() | yes | yes | yes | document/models.py:48 | test_domain_aggregates.py | PARTIALLY_IMPLEMENTED |
| A-10 | ExtractedData | D11 | doc_intelligence/models.py:18 | add_field() | yes | yes | yes | doc_intelligence/models.py:38 | test_domain_aggregates.py | PARTIALLY_IMPLEMENTED |
| A-11 | FinancialIntent | D12 | settlement/models.py:10 | authorize/settle transitions | yes | yes | yes | settlement/models.py:29 | test_domain_aggregates.py | PARTIALLY_IMPLEMENTED |
| A-12 | LedgerEntry | D13 | accounting/models.py:30 | double-entry balance (40-47) | yes | yes (append-only) | yes | accounting/models.py:60 | test_domain_aggregates.py | PARTIALLY_IMPLEMENTED |
| A-13 | TaxRegime | D10 | regulatory/models.py:9 | — | yes | yes | yes | regulatory/models.py:20 | test_domain_aggregates.py | PARTIALLY_IMPLEMENTED |
| A-14 | ComplianceCheck | D16 | compliance/models.py:11 | append-only inspection | yes | yes | yes | compliance/models.py:34 | test_domain_aggregates.py | PARTIALLY_IMPLEMENTED |
| A-15 | RiskScore | D16 | compliance/models.py:26 | — | yes | yes | yes | compliance/models.py:35 | test_domain_aggregates.py | PARTIALLY_IMPLEMENTED |
| A-16 | ProcessDefinition | D08 | workflow/models.py:23 | — | yes | yes | yes | workflow/models.py:50 | test_domain_aggregates.py | PARTIALLY_IMPLEMENTED |
| A-17 | WorkflowTemplate | D08 | workflow/models.py:32 | — | yes | yes | yes | workflow/models.py:51 | test_domain_aggregates.py | PARTIALLY_IMPLEMENTED |
| A-18 | AutomationRule | D08 | workflow/models.py:40 | — | yes | yes | yes | workflow/models.py:52 | test_domain_aggregates.py | PARTIALLY_IMPLEMENTED |
| A-19 | AIAgent | D15 | ai_agents/models.py:19 | L3 max default | yes | yes | yes | ai_agents/models.py:37 | test_domain_aggregates.py | PARTIALLY_IMPLEMENTED |
| A-20 | AIPolicy | D15 | ai_agents/models.py:29 | L5 disallowed | yes | yes | yes | ai_agents/models.py:38 | test_domain_aggregates.py | PARTIALLY_IMPLEMENTED |
| A-21 | KnowledgeArticle | D14 | knowledge/models.py:20 | create_revision() | yes | yes | yes | knowledge/models.py:40 | test_domain_aggregates.py | PARTIALLY_IMPLEMENTED |
| A-22 | Metric | D20 | platform_admin/models.py:11 | — | yes | yes | yes | platform_admin/models.py:35 | test_domain_aggregates.py | PARTIALLY_IMPLEMENTED |
| A-23 | Notification | D17 | communication/models.py:10 | mark_read() | yes | yes | yes | communication/models.py:24 | test_domain_aggregates.py | PARTIALLY_IMPLEMENTED |
| A-24 | Task | D18 | scheduling/models.py:26 | complete(), add_activity() | yes | yes | yes | scheduling/models.py:47 | test_domain_aggregates.py | PARTIALLY_IMPLEMENTED |
| A-25 | IntegrationAdapter | D19 | integration/models.py:10 | — | yes | yes | yes | integration/models.py:26 | test_domain_aggregates.py | PARTIALLY_IMPLEMENTED |
| A-26 | FeatureFlag | D19 | integration/models.py:19 | — | yes | yes | yes | integration/models.py:27 | test_domain_aggregates.py | PARTIALLY_IMPLEMENTED |
| A-27 | AuditRecordAggregate | D20 | platform_admin/models.py:20 | append-only, no version | no | no | yes | platform_admin/models.py:36 | test_domain_aggregates.py | PARTIALLY_IMPLEMENTED |

**Summary:** 0 IMPLEMENTED_AND_TESTED, 27 PARTIALLY_IMPLEMENTED, 0 IMPLEMENTED_NOT_TESTED, 0 NOT_IMPLEMENTED, 0 BLOCKED.

---

## 3. DETAILED AGGREGATE FINDINGS

### A-1 User (D01 Identity)
**File:** `backend/domains/identity/models.py:26-51`
- Fields: email, full_name, phone, is_active, credentials (List[UserCredential]), sessions (List[UserSession])
- Invariants: change_email validates "@" format; deactivate sets is_active=False
- Concurrency: version inherited from AggregateRoot (incremented on mutation)
- Soft-delete: mark_deleted inherited
- Events: record_event/poll_uncommitted_events inherited
- Repository protocol: `get_by_email` only
- **Assessment:** Genuine implementation. No PostgreSQL adapter.

### A-2 Organization (D02 Organization)
**File:** `backend/domains/organization/models.py:37-45`
- Fields: name, inn, kpp, teams, workspaces, ownership, memberships
- Child entities: Team, Workspace, BusinessOwnership, Membership
- Invariants: add_team/add_workspace increment version
- **Assessment:** Genuine implementation. No PostgreSQL adapter.

### A-3 Tenant (D02 Organization)
**File:** `backend/domains/organization/models.py:61-70`
- Fields: name, slug, is_active, config_settings
- Invariants: update_settings merges config and increments version
- Note: Belongs to public.tenants (global identity plane), tenant_id is global/system
- **Assessment:** Genuine implementation. No PostgreSQL adapter.

### A-4 Client (D03 CRM)
**File:** `backend/domains/crm/models.py:19-35`
- Fields: full_name, phone, email, status, assigned_realtor_id, preferences
- Invariants: qualify() sets status="active" and assigns realtor
- Repository: `get_by_phone(tenant_id, phone)`
- **Assessment:** Genuine implementation. No PostgreSQL adapter.

### A-5 Counterparty (D03 CRM)
**File:** `backend/domains/crm/models.py:39-46`
- Fields: name, counterparty_type, inn, ogrn, contact_person, phone
- Repository: `get_by_inn(tenant_id, inn)`
- **Assessment:** Genuine implementation. No PostgreSQL adapter.

### A-6 Relationship (D04 Interaction)
**File:** `backend/domains/interaction/models.py:19-30`
- Fields: client_id, lead_source, status, interactions
- Invariants: log_interaction() appends and increments version
- Repository: `get_by_client_id(tenant_id, client_id)` returns List
- **Assessment:** Genuine implementation. No PostgreSQL adapter.

### A-7 Property (D05 Property)
**File:** `backend/domains/property/models.py:32-46`
- Fields: address, property_type, total_area_sqm, cadastral_references, property_rights, listings
- Invariants: add_cadastral validates ":" in Russian cadastral format; create_listing requires price > 0
- Child entities: CadastralReference, PropertyRight, Listing
- Repository: `get_by_cadastral(tenant_id, cadastral_number)`
- **Assessment:** Genuine implementation. No PostgreSQL adapter.

### A-8 Deal (D07 Deal)
**File:** `backend/domains/deal/models.py:29-75`
- Fields: deal_number, property_id, agreed_price, status, parties, workflow_instance
- Invariants: advance_stage enforces state machine (intake→verification→escrow→registration→closed/cancelled)
- Child entities: DealParty, DealWorkflowInstance
- Repository: `get_by_deal_number(tenant_id, deal_number)`
- **Assessment:** Genuine implementation with real state machine. No PostgreSQL adapter.

### A-9 Document (D09 Document)
**File:** `backend/domains/document/models.py:27-44`
- Fields: title, document_type, deal_id, versions, access_grants
- Invariants: add_version increments version_number sequentially
- Child entities: DocumentVersion, DocumentAccessGrant
- Repository: `get_by_deal(tenant_id, deal_id)` returns List
- **Assessment:** Genuine implementation. No PostgreSQL adapter.

### A-10 ExtractedData (D11 Document Intelligence)
**File:** `backend/domains/doc_intelligence/models.py:18-35`
- Fields: document_id, ocr_model_version, structured_payload, field_items
- Invariants: add_field adds field_item and updates structured_payload
- Child entities: ExtractedFieldItem
- Repository: `get_by_document(tenant_id, document_id)` returns List
- **Assessment:** Genuine implementation. No PostgreSQL adapter.

### A-11 FinancialIntent (D12 Settlement)
**File:** `backend/domains/settlement/models.py:10-26`
- Fields: deal_id, intent_type, amount, currency, status, payer_client_id, recipient_counterparty_id
- Invariants: authorize() → "authorized"; settle() → "settled"
- Repository: `get_by_deal(tenant_id, deal_id)`
- **Assessment:** Genuine implementation. No PostgreSQL adapter.

### A-12 LedgerEntry (D13 Accounting)
**File:** `backend/domains/accounting/models.py:30-57`
- Fields: deal_id, description, posting_date, legs
- Invariants: validate_double_entry_balance() requires total_debit == total_credit
- Child entities: PostingLeg (immutable posting leg)
- Note: Append-only, no version column per VC-1 (aggregate still has version field from AggregateRoot)
- Repository: `get_by_deal(tenant_id, deal_id)` returns List
- **Assessment:** Genuine implementation with core accounting invariant. No PostgreSQL adapter.

### A-13 TaxRegime (D10 Regulatory)
**File:** `backend/domains/regulatory/models.py:9-22`
- Fields: regime_code, tax_rate_percent, ndfl_deduction_applicable, description
- Repository: `get_by_code(tenant_id, code)`
- **Assessment:** Genuine implementation. No PostgreSQL adapter.

### A-14 ComplianceCheck (D16 Compliance)
**File:** `backend/domains/compliance/models.py:11-22`
- Fields: deal_id, client_id, check_type, verdict, checked_at, findings_summary, evidence_payload
- Invariants: Append-only compliance inspection record
- Repository: protocol only (line 34)
- **Assessment:** Genuine implementation. No PostgreSQL adapter.

### A-15 RiskScore (D16 Compliance)
**File:** `backend/domains/compliance/models.py:26-31`
- Fields: deal_id, overall_score, risk_factors, calculated_at
- Repository: protocol only (line 35)
- **Assessment:** Genuine implementation. No PostgreSQL adapter.

### A-16 ProcessDefinition (D08 Workflow)
**File:** `backend/domains/workflow/models.py:23-28`
- Fields: name, version_tag, stages, sla
- Child entities: StageDefinition, SLADefinition
- Repository: protocol only (line 50)
- **Assessment:** Genuine implementation. No PostgreSQL adapter.

### A-17 WorkflowTemplate (D08 Workflow)
**File:** `backend/domains/workflow/models.py:32-36`
- Fields: title, category, template_graph
- Repository: protocol only (line 51)
- **Assessment:** Genuine implementation. No PostgreSQL adapter.

### A-18 AutomationRule (D08 Workflow)
**File:** `backend/domains/workflow/models.py:40-47`
- Fields: rule_name, trigger_event_type, condition_expression, action_type, action_payload, is_enabled
- Repository: protocol only (line 52)
- **Assessment:** Genuine implementation. No PostgreSQL adapter.

### A-19 AIAgent (D15 AI Agents)
**File:** `backend/domains/ai_agents/models.py:19-25`
- Fields: name, model_identifier, max_autonomy_level (AutonomyLevel.L3 default), is_active, actions
- Invariants: L5 disallowed by policy (AIPolicy.disallowed_autonomy_levels)
- Child entities: AIAction
- Repository: protocol only (line 37)
- **Assessment:** Genuine implementation. No PostgreSQL adapter.

### A-20 AIPolicy (D15 AI Agents)
**File:** `backend/domains/ai_agents/models.py:29-34`
- Fields: policy_name, enforce_legal_gates, allowed_domains, disallowed_autonomy_levels
- Repository: protocol only (line 38)
- **Assessment:** Genuine implementation. No PostgreSQL adapter.

### A-21 KnowledgeArticle (D14 Knowledge)
**File:** `backend/domains/knowledge/models.py:20-37`
- Fields: title, slug, category, revisions
- Invariants: create_revision increments revision_number sequentially
- Child entities: KnowledgeRevision
- Repository: protocol only (line 40)
- **Assessment:** Genuine implementation. No PostgreSQL adapter.

### A-22 Metric (D20 Platform Admin)
**File:** `backend/domains/platform_admin/models.py:11-16`
- Fields: metric_name, metric_value, dimensions, calculated_at
- Repository: protocol only (line 35)
- **Assessment:** Genuine implementation. No PostgreSQL adapter.

### A-23 Notification (D17 Communication)
**File:** `backend/domains/communication/models.py:10-21`
- Fields: recipient_user_id, title, message, channel, is_read, deal_id
- Invariants: mark_read() sets is_read=True and increments version
- Repository: protocol only (line 24)
- **Assessment:** Genuine implementation. No PostgreSQL adapter.

### A-24 Task (D18 Scheduling)
**File:** `backend/domains/scheduling/models.py:26-44`
- Fields: title, assigned_to_user_id, deal_id, due_date, status, activities, reminders
- Invariants: complete() sets status="completed"; add_activity() appends
- Child entities: TaskActivity, TaskReminder
- Repository: protocol only (line 47)
- **Assessment:** Genuine implementation. No PostgreSQL adapter.

### A-25 IntegrationAdapter (D19 Integration)
**File:** `backend/domains/integration/models.py:10-15`
- Fields: adapter_name, is_enabled, credentials_encrypted, config_params
- Repository: protocol only (line 26)
- **Assessment:** Genuine implementation. No PostgreSQL adapter.

### A-26 FeatureFlag (D19 Integration)
**File:** `backend/domains/integration/models.py:19-23`
- Fields: flag_key, is_enabled, rollout_percentage
- Repository: protocol only (line 27)
- **Assessment:** Genuine implementation. No PostgreSQL adapter.

### A-27 AuditRecordAggregate (D20 Platform Admin)
**File:** `backend/domains/platform_admin/models.py:20-33`
- Fields: table_schema, table_name, record_id, action, actor_type, actor_user_id, actor_service_id, statement_metadata
- Invariants: Append-only, immutable. No version column in physical database per VC-1.
- Repository: protocol only (line 36)
- **Assessment:** Genuine model. No PostgreSQL adapter. Immutability not enforced at DB level.

---

## 4. REPOSITORY CONTRACT ANALYSIS

**Base protocol** (`backend/domains/shared/repository.py:11-16`):
```python
class Repository(Protocol[T_Aggregate]):
    async def get_by_id(self, entity_id: UUID) -> Optional[T_Aggregate]: ...
    async def save(self, aggregate: T_Aggregate) -> None: ...
    async def delete(self, entity_id: UUID) -> None: ...
```

**In-memory implementation** (`backend/domains/shared/repository.py:27-70`):
- Enforces tenant isolation via (tenant_id, entity_id) composite key
- VC-1 optimistic concurrency: rejects save if stored.version >= incoming.version
- Soft-delete: delete() calls mark_deleted(); get_by_id filters by default

**Gap:** Zero PostgreSQL repository implementations. All 27 aggregate repository protocols have only `InMemoryRepository` backing.

---

## 5. APPLICATION SERVICES (3 implemented)

| Service | Domain | File | Key Operations |
|---------|--------|------|----------------|
| ClientApplicationService | D03 CRM | backend/domains/crm/application/client_service.py | create_lead, qualify_client |
| DealApplicationService | D07 Deal | backend/domains/deal/application/deal_service.py | create_deal, advance_stage |
| AccountingApplicationService | D13 Accounting | backend/domains/accounting/application/accounting_service.py | record_transaction |
| AIOrchestrationService | D15 AI | backend/domains/ai_agents/application/ai_orchestration_service.py | request_tool_execution, grant_approval |

All services use `UnitOfWork` protocol and stage domain events on commit.

---

## 6. CONCLUSION

**All 20 domain boundaries are correctly represented in code.** All 27 aggregates are genuinely implemented as dataclass models with business invariants, domain events, optimistic concurrency, and soft-delete semantics. However, **all 27 are PARTIALLY_IMPLEMENTED** because zero have PostgreSQL persistence adapters. Repository contracts exist only as protocols backed by `InMemoryRepository`. Production persistence requires Phase P0.6-E.
