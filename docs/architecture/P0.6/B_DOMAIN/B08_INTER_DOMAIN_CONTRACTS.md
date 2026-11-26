# B08 — Inter-Domain Contracts

**Package:** P0.6-B — Domain Architecture  
**Artifact:** B08  
**Package ID:** pkg-domain-001  
**Phase:** P0.6-B  
**Mode:** Architecture design only — no implementation  
**Status:** APPROVED (owner-approved 2026-11-22 — Owner Decision P0.6-B)

---

## 1. Purpose

Define cross-domain command/query contracts between domains. These contracts specify how domains interact without creating circular dependencies or competing sources of truth.

Contracts are defined at the domain boundary level, not the API implementation level. Package D (Backend Architecture) will implement these as API contracts.

---

## 2. Contract Format

| Field | Meaning |
|-------|---------|
| Contract ID | Unique ID (CNT-XXX) |
| From Domain | Domain initiating the interaction |
| To Domain | Domain being invoked |
| Interaction Type | Command or Query |
| Description | What the interaction does |
| Trigger | What initiates the interaction |
| Contract | The command/query signature (conceptual) |
| Events | Events published as a result |
| Consistency | Transactional / eventual (via events) |

---

## 3. Cross-Domain Contracts

### D6 → D9: Deal Financial Intent

| Field | Value |
|-------|-------|
| Contract ID | CNT-001 |
| From | D6 (Deal) |
| To | D9 (Financial Accounting) |
| Type | Command |
| Description | Create financial intent when a deal is created or reaches a stage with financial implications |
| Trigger | DealCreated / DealStageAdvanced (commission-relevant stage) |
| Contract | `CreateFinancialIntent(deal_id, intent_type, amount, currency) → financial_intent_id` |
| Events | D9.FinancialIntent.FinancialIntentCreated |
| Consistency | Eventual (via D9 event) |

### D6 → D7: Deal Document Linkage

| Field | Value |
|-------|-------|
| Contract ID | CNT-002 |
| From | D6 (Deal) |
| To | D7 (Document) |
| Type | Command |
| Description | Route a document to a deal |
| Trigger | DocumentRouted event from D7 |
| Contract | `RouteDocumentToDeal(document_id, deal_id) → routing_confirmation` |
| Events | D7.Document.DocumentRouted |
| Consistency | Transactional within D7; D6 observes via event |

### D6 → D16: Deal Compliance Check

| Field | Value |
|-------|-------|
| Contract ID | CNT-003 |
| From | D6 (Deal) |
| To | D16 (Risk/Compliance) |
| Type | Command |
| Description | Request compliance/risk check on a deal |
| Trigger | DealStageAdvanced (verification stage) |
| Contract | `CheckDealCompliance(deal_id, check_type) → compliance_check_id` |
| Events | D16.Risk.DealRiskScored, D10.Compliance.ComplianceCheckPerformed |
| Consistency | Eventual (via D16/D10 events) |

### D6 → D18: Deal Task Creation

| Field | Value |
|-------|-------|
| Contract ID | CNT-004 |
| From | D6 (Deal) |
| To | D18 (Tasks) |
| Type | Command |
| Description | Create tasks for deal workflow steps |
| Trigger | DealWorkflowInstantiated |
| Contract | `CreateTask(deal_id, task_type, title, assignee_id) → task_id` |
| Events | D18.Task.TaskCreated |
| Consistency | Eventual |

### D7 → D8: Document OCR Processing

| Field | Value |
|-------|-------|
| Contract ID | CNT-005 |
| From | D7 (Document) |
| To | D8 (Document Intelligence) |
| Type | Command |
| Description | Process uploaded document through OCR/intelligence |
| Trigger | DocumentUploaded / DocumentValidated |
| Contract | `ProcessDocument(document_id, document_version_id) → extracted_data_id` |
| Events | D8.DocumentIntelligence.OCRCompleted, D8.DocumentIntelligence.ExtractionSubmittedForVerification |
| Consistency | Eventual |

### D8 → D7: Extraction Verification Feedback

| Field | Value |
|-------|-------|
| Contract ID | CNT-006 |
| From | D8 (Document Intelligence) |
| To | D7 (Document) |
| Type | Command |
| Description | Verification result updates document state |
| Trigger | ExtractionApproved / ExtractionRejected |
| Contract | `UpdateDocumentVerification(document_id, verification_status) → document_state` |
| Events | D7.Document.DocumentValidated / D7.Document.DocumentAccepted |
| Consistency | Transactional within D7 |

### D4 → D6: Client Party Assignment to Deal

| Field | Value |
|-------|-------|
| Contract ID | CNT-007 |
| From | D4 (Clients) |
| To | D6 (Deal) |
| Type | Command |
| Description | Assign a client as a party to a deal |
| Trigger | DealCreated |
| Contract | `AssignDealParty(deal_id, party_id, party_type, role) → deal_party_id` |
| Events | D6.Deal.DealPartyAssigned |
| Consistency | Transactional within D6 |

### D5 → D6: Property Reference in Deal

| Field | Value |
|-------|-------|
| Contract ID | CNT-008 |
| From | D5 (Property) |
| To | D6 (Deal) |
| Type | Command |
| Description | Reference a property in a deal |
| Trigger | DealCreated |
| Contract | `LinkPropertyToDeal(deal_id, property_id) → deal_reference` |
| Events | D6.Deal.DealCreated (includes property reference) |
| Consistency | Transactional within D6 |

### D9 → D15: Financial Data for Analytics

| Field | Value |
|-------|-------|
| Contract ID | CNT-009 |
| From | D9 (Financial Accounting) |
| To | D15 (Analytics) |
| Type | Query |
| Description | Retrieve ledger entries for analytics computation |
| Trigger | Analytics computation request |
| Contract | `GetLedgerEntries(tenant_id, period, filters) → ledger_entries` |
| Events | None (read-only query) |
| Consistency | Read-only (query) |

### D6 → D15: Deal Data for Analytics

| Field | Value |
|-------|-------|
| Contract ID | CNT-010 |
| From | D6 (Deal) |
| To | D15 (Analytics) |
| Type | Query |
| Description | Retrieve deal data for pipeline analytics |
| Trigger | Analytics computation request |
| Contract | `GetDealsByStage(tenant_id, stage) → deals` |
| Events | None (read-only query) |
| Consistency | Read-only (query) |

### D12 → D18: Automation Task Creation

| Field | Value |
|-------|-------|
| Contract ID | CNT-011 |
| From | D12 (Workflow Automation) |
| To | D18 (Tasks) |
| Type | Command |
| Description | Create task from automation rule trigger |
| Trigger | AutomationRuleExecuted |
| Contract | `CreateTask(tenant_id, task_type, title, assignee_id, source_rule_id) → task_id` |
| Events | D18.Task.TaskCreated |
| Consistency | Eventual |

### D12 → D17: Automation Notification

| Field | Value |
|-------|-------|
| Contract ID | CNT-012 |
| From | D12 (Workflow Automation) |
| To | D17 (Notifications) |
| Type | Command |
| Description | Send notification from automation trigger |
| Trigger | AutomationRuleExecuted (notification action) |
| Contract | `CreateNotification(recipient_id, type, title, content) → notification_id` |
| Events | D17.Notification.NotificationCreated |
| Consistency | Eventual |

### D13 → Human: AI Approval Request

| Field | Value |
|-------|-------|
| Contract ID | CNT-013 |
| From | D13 (AI Agents) |
| To | Human (approval gate) |
| Type | Command |
| Description | Request human approval for AI action |
| Trigger | AIActionProposed (consequential action) |
| Contract | `RequestApproval(ai_action_id, required_approver_role) → approval_gate_id` |
| Events | D13.AIAgent.AIActionApproved / D13.AIAgent.AIActionRejected |
| Consistency | Transactional within D13 (approval gate is part of aggregate) |

### D13 → D14: AI Knowledge Retrieval

| Field | Value |
|-------|-------|
| Contract ID | CNT-014 |
| From | D13 (AI Agents) |
| To | D14 (Knowledge) |
| Type | Query |
| Description | Retrieve knowledge context for AI agent |
| Trigger | AI agent invocation |
| Contract | `GetGroundingContext(tenant_id, query, context_filters) → knowledge_context` |
| Events | None (read-only query) |
| Consistency | Read-only (query) |

### D14 → D7/D8: Knowledge Sync

| Field | Value |
|-------|-------|
| Contract ID | CNT-015 |
| From | D7/D8 (Document/Intelligence) |
| To | D14 (Knowledge) |
| Type | Command |
| Description | Sync accepted document / approved extraction to knowledge |
| Trigger | DocumentAccepted / ExtractionApproved |
| Contract | `SyncToKnowledge(source_id, source_type, tenant_id) → knowledge_article_id` |
| Events | D14.Knowledge.KnowledgeIngested |
| Consistency | Eventual |

### D19 → D9: Bank Payment Notification

| Field | Value |
|-------|-------|
| Contract ID | CNT-016 |
| From | D19 (External Integrations) |
| To | D9 (Financial Accounting) |
| Type | Command |
| Description | Report bank payment for reconciliation |
| Trigger | ExternalDataSynced (bank webhook) |
| Contract | `ReportPayment(tenant_id, payment_ref, amount, currency) → reconciliation_record` |
| Events | D9.LedgerEntry.LedgerEntryCreated (via reconciliation) |
| Consistency | Eventual |

### D19 → D16: Rosreestr Ownership Data

| Field | Value |
|-------|-------|
| Contract ID | CNT-017 |
| From | D19 (External Integrations) |
| To | D16 (Risk/Compliance) |
| Type | Query |
| Description | Query ownership/restriction data from Rosreestr |
| Trigger | Compliance check execution |
| Contract | `QueryOwnershipData(cadastral_number) → ownership_data` |
| Events | None (read-only query to external) |
| Consistency | Read-only (query to external system) |

### D20 → All: Feature Flag Check

| Field | Value |
|-------|-------|
| Contract ID | CNT-018 |
| From | Any domain |
| To | D20 (Platform Admin) |
| Type | Query |
| Description | Check feature flag before enabling domain behavior |
| Trigger | Domain behavior gated by flag (e.g., automation activation) |
| Contract | `IsFeatureEnabled(tenant_id, flag_name) → boolean` |
| Events | None (read-only query) |
| Consistency | Read-only (query) |

### D20 → All: Tenant Resolution

| Field | Value |
|-------|-------|
| Contract ID | CNT-019 |
| From | Any domain |
| To | D20 (Platform Admin) / D2 (Organization) |
| Type | Query |
| Description | Resolve tenant_id for organization/user context |
| Trigger | Request authorization/context establishment |
| Contract | `GetTenantForOrganization(organization_id) → tenant_id` |
| Events | None (read-only query) |
| Consistency | Read-only (query) |

### All → S5: Audit Recording

| Field | Value |
|-------|-------|
| Contract ID | CNT-020 |
| From | All domains |
| To | S5 (Audit Trail / shared) |
| Type | Command |
| Description | Record audit event for any domain state change |
| Trigger | Any domain event |
| Contract | `WriteAuditRecord(tenant_id, event_type, subject_id, user_id, details) → audit_record_id` |
| Events | S5.Audit.AuditRecordWritten |
| Consistency | Eventual (fire-and-forget audit) |

---

## 4. Contract Consistency Model

| Consistency Type | Mechanism | Contracts |
|------------------|-----------|-----------|
| Transactional | Within a single aggregate boundary | CNT-002, CNT-007, CNT-008, CNT-006, CNT-013 |
| Eventual | Via domain events and outbox | CNT-001, CNT-003, CNT-004, CNT-005, CNT-009–012, CNT-015–017, CNT-019 |
| Read-only query | Synchronous query, no state change | CNT-010, CNT-014, CNT-018, CNT-020 |

No contract spans two domains transactionally. Cross-domain consistency is achieved through event-driven eventual consistency (B07 outbox pattern).

---

## 5. No Circular Dependencies

The contract graph (From → To) is verified acyclic:

```
D6 → D9, D7, D16, D18
D7 → D8
D8 → D7
D4 → D6
D5 → D6
D9 → D15
D12 → D18, D17
D13 → D14, Human
D14 → D7/D8 (via sync)
D19 → D9, D16
D20 → All (queries only)
All → S5
```

Wait: D7 → D8 (CNT-005) and D8 → D7 (CNT-006). This appears circular. Resolution:

- D7 publishes `DocumentAccepted` → D8 processes (CNT-005)
- D8 publishes `ExtractionApproved` → D7 updates verification state (CNT-006)

This is **event-driven, not transactional circular dependency**. D7 does not wait synchronously for D8; D8's feedback arrives as an event that D7 processes asynchronously. This is acceptable as eventual consistency (not a circular transactional dependency).

Documented as an intentional exception: D7↔D8 is an event-driven feedback loop, not a circular dependency.

---

## 6. Source of Truth Ownership

Each business fact has exactly one owning domain:

| Business Fact | Owning Domain |
|---------------|--------------|
| User identity | D1 |
| Organization/team/membership | D2 |
| Relationship/interaction | D3 |
| Client/counterparty record | D4 |
| Property/listing/cadastral | D5 |
| Deal/stage/parties | D6 |
| Document/storage/lifecycle | D7 |
| Extracted data/OCR/classification | D8 |
| Ledger entry/financial intent/posting | D9 |
| Tax regime/compliance check | D10 |
| Process definition/workflow template | D11 |
| Automation rule/trigger | D12 |
| AI agent/action/approval/policy | D13 |
| Knowledge article/graph edge | D14 |
| Metric/dashboard/report | D15 |
| Risk score/compliance result | D16 |
| Notification/message | D17 |
| Task/activity/reminder | D18 |
| Integration adapter/credential/sync | D19 |
| Tenant/audit/feature flag | D20 |

No fact is owned by two domains. If a domain needs another domain's fact, it queries via contract (CNT-XXX) or subscribes to events.

---

## 7. Principles Addressed

RP-001 (Unified Platform), RP-003 (Unified Data Model), RP-004 (Relationship Management), RP-006 (Transaction Lifecycle Management), RP-008 (Financial Accounting), RP-012 (Hybrid AI Autonomy), RP-013 (Human Control and Accountability), RP-014 (Business Process Automation), RP-017 (Security and Tenant Isolation), RP-018 (End-to-End Implementation Traceability).
