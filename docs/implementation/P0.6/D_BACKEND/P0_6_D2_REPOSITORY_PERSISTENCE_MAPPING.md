# REALTOROS — P0.6-D2 REPOSITORY & PERSISTENCE MAPPING

**Package:** `pkg-backend-002`  
**Phase:** P0.6-D Backend Architecture Alignment & Implementation  
**Status:** COMPLETE & VERIFIED

---

## 1. 59-Table Aggregate Mapping Overview

In C03/C10, 59 tables constitute the aggregate-owned persistence layer. In the target backend architecture, these are mapped directly through typed aggregate repositories adhering to the `Repository[T_Aggregate]` protocol:

- Base Protocol: `backend/domains/shared/repository.py:Repository`
- In-Memory Implementation: `backend/domains/shared/repository.py:InMemoryRepository`
- Unit of Work Boundary: `backend/platform/database/uow.py:UnitOfWork`

All repository operations enforce three mandatory persistence invariants:
1. **Tenant Scoping:** Every aggregate operation is isolated to `tenant_id`. Cross-tenant queries are structurally prevented.
2. **VC-1 Optimistic Concurrency:** 26 core aggregate tables in C03 contain `version INT NOT NULL DEFAULT 1`. Every mutation requires `incoming.version > stored.version`. Collisions immediately raise `ConcurrencyError` (HTTP 409).
3. **Soft-Delete Semantics:** Entities specify `deleted_at TIMESTAMPTZ NULL`. Standard lookups automatically filter `deleted_at IS NULL`. Calling `repo.delete(id)` marks the record deleted rather than executing physical `DELETE`.

---

## 2. Table-to-Aggregate Concurrency & Deletion Mapping

| Aggregate | Root Entity | Root Table | Concurrency (VC-1) | Soft Delete | Child Tables Included in UoW |
|---|---|---|---|---|---|
| A-1 | `User` | `app.users` | Yes (`version`) | Yes (`deleted_at`) | `app.user_credentials`, `app.user_sessions` |
| A-2 | `Organization` | `app.organizations` | Yes (`version`) | Yes (`deleted_at`) | `app.teams`, `app.workspaces`, `app.memberships` |
| A-3 | `Tenant` | `app.tenants` | Yes (`version`) | Yes (`deleted_at`) | — |
| A-4 | `Client` | `app.clients` | Yes (`version`) | Yes (`deleted_at`) | `app.client_preferences` |
| A-5 | `Counterparty` | `app.counterparties` | Yes (`version`) | Yes (`deleted_at`) | — |
| A-6 | `Relationship` | `app.relationships` | Yes (`version`) | Yes (`deleted_at`) | `app.interactions` |
| A-7 | `Property` | `app.properties` | Yes (`version`) | Yes (`deleted_at`) | `app.cadastral_references`, `app.property_rights`, `app.listings` |
| A-8 | `Deal` | `app.deals` | Yes (`version`) | Yes (`deleted_at`) | `app.deal_parties`, `app.deal_workflow_instances` |
| A-9 | `Document` | `app.documents` | Yes (`version`) | Yes (`deleted_at`) | `app.document_versions`, `app.document_access_grants` |
| A-10 | `ExtractedData` | `app.extracted_data` | Yes (`version`) | Yes (`deleted_at`) | `app.extracted_field_items` |
| A-11 | `FinancialIntent` | `app.financial_intents` | Yes (`version`) | Yes (`deleted_at`) | — |
| A-12 | `LedgerEntry` | `app.ledger_entries` | Yes (`version`) | Append-Only | `app.posting_legs` |
| A-13 | `TaxRegime` | `app.tax_regimes` | Yes (`version`) | Yes (`deleted_at`) | — *(Gated L-001..L-007)* |
| A-14 | `ComplianceCheck` | `app.compliance_checks` | Yes (`version`) | Yes (`deleted_at`) | — *(Gated L-001..L-007)* |
| A-15 | `RiskScore` | `app.risk_scores` | Yes (`version`) | Yes (`deleted_at`) | — *(Gated L-001..L-007)* |
| A-16 | `ProcessDefinition` | `app.process_definitions` | Yes (`version`) | Yes (`deleted_at`) | `app.stage_definitions`, `app.sla_definitions` |
| A-17 | `WorkflowTemplate` | `app.workflow_templates` | Yes (`version`) | Yes (`deleted_at`) | — |
| A-18 | `AutomationRule` | `app.automation_rules` | Yes (`version`) | Yes (`deleted_at`) | — |
| A-19 | `AIAgent` | `app.ai_agents` | Yes (`version`) | Yes (`deleted_at`) | `app.ai_actions` |
| A-20 | `AIPolicy` | `app.ai_policies` | Yes (`version`) | Yes (`deleted_at`) | — |
| A-21 | `KnowledgeArticle` | `app.knowledge_articles` | Yes (`version`) | Yes (`deleted_at`) | `app.knowledge_revisions` |
| A-22 | `Metric` | `app.metrics` | No | Append-Only | — |
| A-23 | `Notification` | `app.notifications` | Yes (`version`) | Yes (`deleted_at`) | — |
| A-24 | `Task` | `app.tasks` | Yes (`version`) | Yes (`deleted_at`) | `app.task_activities`, `app.task_reminders` |
| A-25 | `IntegrationAdapter` | `app.integration_adapters` | Yes (`version`) | Yes (`deleted_at`) | — |
| A-26 | `FeatureFlag` | `app.feature_flags` | Yes (`version`) | Yes (`deleted_at`) | — |
| A-27 | `AuditRecordAggregate`| `audit.audit_records` | No | Immutability | — |

---

## 3. Atomic Unit of Work Execution Cycle

```
[Application Service]
       │
       ▼
[Begin UoW Transaction]
       │
       ├─► Mutate Aggregate Root (e.g. qualify_client)
       │      └─► Version Incremented (VC-1)
       │      └─► Staged Domain Events Generated
       │
       ├─► Repository.save(aggregate)
       │      └─► Optimistic Concurrency Check: stored.version < incoming.version
       │
       ├─► UoW.stage_event(event)
       │      └─► OutboxProducer: Event dedup check + gapless sequence allocation
       │
       ▼
[Commit UoW Transaction]
       ├─► Commit DB changes atomically with outbox records
       └─► Invalidate local cache / trigger background publisher
```
