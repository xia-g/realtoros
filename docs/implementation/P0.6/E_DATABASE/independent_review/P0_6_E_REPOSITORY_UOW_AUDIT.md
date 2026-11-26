# REALTOROS — P0.6-E REPOSITORY & UOW AUDIT
## Unit of Work Lifecycle, Generic Repository & Defect F-01 Analysis

**Authority:** Antigravity — Independent Principal Architect / Database Architecture Auditor  
**Repository:** `/home/xiag/real-estate-os`  
**Git HEAD:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Audit Date:** 2026-11-23  

---

## 1. Executive Summary

An independent code and execution audit was conducted on the Python data access layer:
- [backend/platform/database/postgres_uow.py](file:///home/xiag/real-estate-os/backend/platform/database/postgres_uow.py) (`PostgresUnitOfWork`)
- [backend/platform/database/postgres_repository.py](file:///home/xiag/real-estate-os/backend/platform/database/postgres_repository.py) (`PostgresRepository[T]`)
- [backend/platform/database/postgres_audit_store.py](file:///home/xiag/real-estate-os/backend/platform/database/postgres_audit_store.py) (`PostgresAuditStore`)
- [backend/platform/database/postgres_outbox_store.py](file:///home/xiag/real-estate-os/backend/platform/database/postgres_outbox_store.py) (`PostgresOutboxStore`)

### Core Conclusions:
1. **Unit of Work Semantics (PASS):** Context manager lifecycle, nested transaction tracking, automatic rollback on exception, and explicit commit semantics are correctly implemented.
2. **Atomic Aggregate + Outbox + Audit Persistence (PASS):** In `PostgresUnitOfWork.commit()`, aggregate changes, uncommitted domain events, and audit logs are flushed in the same PostgreSQL transaction.
3. **Optimistic Concurrency Control (PASS):** Version checking via `aggregate_version` and atomic check against `aggregate_sequences` prevents lost updates.
4. **Soft Deletion Protocol (PASS):** Soft deletion updates `deleted_at = clock_timestamp()` and filters `deleted_at IS NULL` on retrieval.
5. **Critical Defect F-01 (CONDITIONAL DEFECT):** `AGGREGATE_TABLE_REGISTRY` in `postgres_repository.py` contains mapping misalignments for 6 aggregates.

---

## 2. Analysis of Finding F-01: Table Registry Misalignment

### 2.1 The Issue
In `backend/platform/database/postgres_repository.py` lines 20–49:
```python
AGGREGATE_TABLE_REGISTRY: Dict[str, tuple[str, str, str]] = {
    "Tenant": ("public", "tenants", "tenant_id"),
    "User": ("public", "users", "user_id"),
    "Organization": ("app", "organizations", "organization_id"),
    "Client": ("app", "clients", "client_id"),
    "Counterparty": ("app", "counterparties", "counterparty_id"),
    "Relationship": ("app", "relationships", "relationship_id"),
    "Property": ("app", "properties", "property_id"),
    "Deal": ("app", "deals", "deal_id"),
    "Document": ("app", "documents", "document_id"),
    "ExtractedData": ("app", "extracted_data_records", "extracted_data_id"),
    "ChartOfAccounts": ("app", "chart_of_accounts", "account_id"),
    "LedgerEntry": ("app", "chart_of_accounts", "account_id"),          # <-- DEFECT
    "FinancialIntent": ("app", "chart_of_accounts", "account_id"),      # <-- DEFECT
    "TaxRegime": ("app", "tax_regimes", "tax_regime_id"),
    "ComplianceCheck": ("app", "extracted_data_records", "extracted_data_id"), # <-- DEFECT
    "RiskScore": ("app", "deals", "deal_id"),                            # <-- DEFECT
    "ProcessDefinition": ("app", "process_definitions", "process_definition_id"),
    "AutomationRule": ("app", "automation_rules", "automation_rule_id"),
    "WorkflowTemplate": ("app", "workflow_templates", "workflow_template_id"),
    "Task": ("app", "tasks", "task_id"),
    "Notification": ("app", "notifications", "notification_id"),
    "KnowledgeArticle": ("app", "knowledge_articles", "knowledge_article_id"),
    "AIAgent": ("app", "ai_agents", "ai_agent_id"),
    "AIPolicy": ("app", "ai_policies", "ai_policy_id"),
    "FeatureFlag": ("app", "feature_flags", "feature_flag_id"),
    "IntegrationAdapter": ("app", "feature_flags", "feature_flag_id"),   # <-- DEFECT
    "Metric": ("app", "feature_flags", "feature_flag_id"),               # <-- DEFECT
    "AuditRecordAggregate": ("audit", "audit_records", "audit_record_id"),
}
```

### 2.2 Root Cause Analysis
During the initial implementation of the generic repository, placeholder mapping entries for `LedgerEntry`, `FinancialIntent`, `ComplianceCheck`, `RiskScore`, `IntegrationAdapter`, and `Metric` were duplicated from adjacent lines. 

Meanwhile, in PostgreSQL, all dedicated tables exist with complete schemas, primary keys, and RLS:
- `app.ledger_entries` (PK `ledger_entry_id`)
- `app.financial_intents` (PK `financial_intent_id`)
- `app.compliance_check_results` (PK `compliance_check_id`)
- `app.risk_scores` (PK `risk_score_id`)
- `app.integration_adapters` (PK `integration_id`)
- `app.metrics` (PK `metric_id`)

Because the integration tests in `tests/integration/database/test_repository.py` only exercised `Client` and `Deal` aggregates, this defect was not triggered during CI.

### 2.3 Required Remediation
In follow-up task `p0-6-e-r1`, Hermes must replace the 6 incorrect mappings with:
```python
    "LedgerEntry": ("app", "ledger_entries", "ledger_entry_id"),
    "FinancialIntent": ("app", "financial_intents", "financial_intent_id"),
    "ComplianceCheck": ("app", "compliance_check_results", "compliance_check_id"),
    "RiskScore": ("app", "risk_scores", "risk_score_id"),
    "IntegrationAdapter": ("app", "integration_adapters", "integration_id"),
    "Metric": ("app", "metrics", "metric_id"),
```
Additionally, a comprehensive unit test must be added to verify that all registered aggregates correctly resolve to valid database tables and columns.

---

## 3. Concurrency & Optimistic Locking Verification

In `PostgresRepository.save()`, the following query pattern enforces version matching:
```sql
UPDATE app.<table_name>
SET <columns>, aggregate_version = aggregate_version + 1, updated_at = clock_timestamp()
WHERE <pk_col> = $1 AND tenant_id = $2 AND aggregate_version = $expected_version
```
If 0 rows are updated, a `ConcurrencyConflictError` is raised, triggering transactional retry in the application layer. This satisfies ADR-P0.6-C-005.

---

## 4. Verdict

**Verdict:** `CONDITIONAL PASS` (Subject to resolution of F-01 via `p0-6-e-r1`).
