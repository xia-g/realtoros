# REALTOROS — P0.6-E DATABASE OBJECT INVENTORY
## Complete Physical PostgreSQL Catalog Audit & Reconciliation

**Authority:** Antigravity — Independent Principal Architect / Database Architecture Auditor  
**Repository:** `/home/xiag/real-estate-os`  
**Git HEAD:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Database:** PostgreSQL 17.10 on `127.0.0.1:5432/realtoros`  
**Audit Date:** 2026-11-23  

---

## 1. Executive Summary & Inventory Reconciliation

An automated, catalog-level SQL audit was conducted against PostgreSQL `pg_class`, `pg_namespace`, `pg_policy`, and `pg_trigger`.

### Summary Comparison: Hermes Report vs. Actual Live Database Catalog

| Schema | Claimed Relations (Hermes) | Actual Base Tables (`relkind = 'r'`) | Actual Partitioned Tables (`relkind = 'p'`) | Actual Partitions | Actual Total Relations | Discrepancy Note |
|:---|:---:|:---:|:---:|:---:|:---:|:---|
| **`app`** | 53 | 53 | 0 | 0 | **53** | Exact match. 52 tenant-scoped tables + 1 shared lookup table (`document_class_schemas`). |
| **`audit`** | 5 | 0 | 1 | 3 | **4** | Hermes claimed 4 quarterly partitions. Actual catalog has 3 partitions (`default` + `y2026q4` + `y2027q1`). |
| **`outbox`** | 13 | 4 | 1 | 5 | **10** | Hermes claimed 13 relations. Actual catalog has 1 partitioned root + 5 partitions + 4 standalone tables = 10 relations. |
| **`public`** | 9 | 9 | 0 | 0 | **9** | Exact match. Core platform identity, tenant registry, and Alembic version. |
| **`analytics`** | 4 | 0 | 0 | 0 | **0** | **Discrepancy.** Schema `analytics` exists, but has 0 physical relations. Hermes report falsely claimed 4 tables. |
| **Total** | **84** | **66** | **2** | **8** | **76** | **Actual total physical relations is 76 (NOT 84).** |

---

## 2. Detailed Object Inventory by Schema

### 2.1 `app` Schema (53 Relations)

All 52 tenant-scoped base tables have Row-Level Security enabled (`relrowsecurity = true`) and forced (`relforcerowsecurity = true`). The single non-tenant table is `document_class_schemas` (a system-wide shared catalog).

| # | Table Name | Relkind | RLS Enabled | RLS Forced | Primary Key | Dedicated Audit Trigger |
|:---:|:---|:---:|:---:|:---:|:---|:---:|
| 1 | `ai_agent_conversations` | r | Yes | Yes | `conversation_id` | No |
| 2 | `ai_agent_executions` | r | Yes | Yes | `execution_id` | No |
| 3 | `ai_agents` | r | Yes | Yes | `ai_agent_id` | Yes (`trg_audit_ai_agents`) |
| 4 | `ai_evaluations` | r | Yes | Yes | `evaluation_id` | No |
| 5 | `ai_policies` | r | Yes | Yes | `ai_policy_id` | Yes (`trg_audit_ai_policies`) |
| 6 | `aml_checks` | r | Yes | Yes | `aml_check_id` | Yes (`trg_audit_aml_checks`) |
| 7 | `analytics_events` | r | Yes | Yes | `event_id` | No |
| 8 | `automation_rules` | r | Yes | Yes | `automation_rule_id` | Yes (`trg_audit_automation_rules`) |
| 9 | `brokerage_commissions` | r | Yes | Yes | `commission_id` | Yes (`trg_audit_brokerage_commissions`) |
| 10 | `calendar_events` | r | Yes | Yes | `event_id` | No |
| 11 | `chart_of_accounts` | r | Yes | Yes | `account_id` | Yes (`trg_audit_chart_of_accounts`) |
| 12 | `client_interactions` | r | Yes | Yes | `interaction_id` | No |
| 13 | `clients` | r | Yes | Yes | `client_id` | Yes (`trg_audit_clients`) |
| 14 | `commission_splits` | r | Yes | Yes | `split_id` | Yes (`trg_audit_commission_splits`) |
| 15 | `compliance_check_results` | r | Yes | Yes | `compliance_check_id` | Yes (`trg_audit_compliance_check_results`) |
| 16 | `counterparties` | r | Yes | Yes | `counterparty_id` | Yes (`trg_audit_counterparties`) |
| 17 | `deal_participants` | r | Yes | Yes | `deal_id, participant_id` | Yes (`trg_audit_deal_participants`) |
| 18 | `deal_stages` | r | Yes | Yes | `deal_id, stage_name` | No |
| 19 | `deal_workflows` | r | Yes | Yes | `workflow_id` | No |
| 20 | `deals` | r | Yes | Yes | `deal_id` | Yes (`trg_audit_deals`) |
| 21 | `dispute_records` | r | Yes | Yes | `dispute_id` | Yes (`trg_audit_dispute_records`) |
| 22 | `document_class_schemas` | r | No | No | `class_code, version` | No (Shared lookup) |
| 23 | `document_signatures` | r | Yes | Yes | `signature_id` | Yes (`trg_audit_document_signatures`) |
| 24 | `document_templates` | r | Yes | Yes | `template_id` | Yes (`trg_audit_document_templates`) |
| 25 | `document_versions` | r | Yes | Yes | `document_id, version_num`| Yes (`trg_audit_document_versions`) |
| 26 | `documents` | r | Yes | Yes | `document_id` | Yes (`trg_audit_documents`) |
| 27 | `escrow_accounts` | r | Yes | Yes | `escrow_id` | Yes (`trg_audit_escrow_accounts`) |
| 28 | `extracted_data_records` | r | Yes | Yes | `extracted_data_id` | Yes (`trg_audit_extracted_data_records`) |
| 29 | `feature_flags` | r | Yes | Yes | `feature_flag_id` | No |
| 30 | `financial_intents` | r | Yes | Yes | `financial_intent_id` | Yes (`trg_audit_financial_intents`) |
| 31 | `integration_adapters` | r | Yes | Yes | `integration_id` | Yes (`trg_audit_integration_adapters`) |
| 32 | `knowledge_articles` | r | Yes | Yes | `knowledge_article_id`| No |
| 33 | `ledger_entries` | r | Yes | Yes | `ledger_entry_id` | Yes (`trg_audit_ledger_entries`) |
| 34 | `listing_syndications` | r | Yes | Yes | `syndication_id` | No |
| 35 | `listings` | r | Yes | Yes | `listing_id` | Yes (`trg_audit_listings`) |
| 36 | `metrics` | r | Yes | Yes | `metric_id` | No |
| 37 | `mls_imports` | r | Yes | Yes | `import_id` | No |
| 38 | `mortgage_applications` | r | Yes | Yes | `application_id` | Yes (`trg_audit_mortgage_applications`) |
| 39 | `notifications` | r | Yes | Yes | `notification_id` | No |
| 40 | `organizations` | r | Yes | Yes | `organization_id` | Yes (`trg_audit_organizations`) |
| 41 | `payment_orders` | r | Yes | Yes | `order_id` | Yes (`trg_audit_payment_orders`) |
| 42 | `process_definitions` | r | Yes | Yes | `process_definition_id`| No |
| 43 | `process_instances` | r | Yes | Yes | `instance_id` | No |
| 44 | `properties` | r | Yes | Yes | `property_id` | Yes (`trg_audit_properties`) |
| 45 | `property_features` | r | Yes | Yes | `property_id, feature_key`| No |
| 46 | `property_valuations` | r | Yes | Yes | `valuation_id` | No |
| 47 | `relationships` | r | Yes | Yes | `relationship_id` | Yes (`trg_audit_relationships`) |
| 48 | `risk_scores` | r | Yes | Yes | `risk_score_id` | Yes (`trg_audit_risk_scores`) |
| 49 | `tasks` | r | Yes | Yes | `task_id` | Yes (`trg_audit_tasks`) |
| 50 | `tax_calculations` | r | Yes | Yes | `calculation_id` | Yes (`trg_audit_tax_calculations`) |
| 51 | `tax_regimes` | r | Yes | Yes | `tax_regime_id` | No |
| 52 | `verification_records` | r | Yes | Yes | `verification_id` | Yes (`trg_audit_verification_records`) |
| 53 | `workflow_templates` | r | Yes | Yes | `workflow_template_id`| No |

---

### 2.2 `audit` Schema (4 Relations)

`audit.audit_records` is range-partitioned by quarter based on column `recorded_at`.

| # | Relation Name | Relkind | Partition Parent | Purpose |
|:---:|:---|:---:|:---|:---|
| 1 | `audit_records` | p | None (Partitioned Root) | Canonical immutable audit log root |
| 2 | `audit_records_default` | r | `audit_records` | Default partition for dates outside explicit ranges |
| 3 | `audit_records_y2026q4` | r | `audit_records` | Partition for 2026-10-01 to 2027-01-01 |
| 4 | `audit_records_y2027q1` | r | `audit_records` | Partition for 2027-01-01 to 2027-04-01 |

*Note:* All 4 audit relations have RLS enabled and forced, preventing cross-tenant leakage. Privilege revocations and tamper triggers protect them against modification or truncation.

---

### 2.3 `outbox` Schema (10 Relations)

`outbox.outbox_events` is range-partitioned by month based on column `created_at`.

| # | Relation Name | Relkind | Partition Parent | Purpose |
|:---:|:---|:---:|:---|:---|
| 1 | `outbox_events` | p | None (Partitioned Root) | Transactional outbox root table |
| 2 | `outbox_events_default` | r | `outbox_events` | Default partition for outbox events |
| 3 | `outbox_events_y2026m11` | r | `outbox_events` | November 2026 outbox events |
| 4 | `outbox_events_y2026m12` | r | `outbox_events` | December 2026 outbox events |
| 5 | `outbox_events_y2027m01` | r | `outbox_events` | January 2027 outbox events |
| 6 | `outbox_events_y2027m02` | r | `outbox_events` | February 2027 outbox events |
| 7 | `aggregate_sequences` | r | None (Standalone) | Monotonic per-aggregate version sequences |
| 8 | `event_dedup` | r | None (Standalone) | Consumer deduplication store |
| 9 | `outbox_dead_letter` | r | None (Standalone) | Dead letter queue for poisoned/failing events |
| 10 | `partition_maintenance_log`| r | None (Standalone) | Execution log for automated partition maintenance |

*Note:* `outbox_events` and its partitions have RLS enabled and forced. Standalone tables `event_dedup` and `outbox_dead_letter` have tenant isolation policies.

---

### 2.4 `public` Schema (9 Relations)

The `public` schema contains platform-level authentication, tenant definitions, and migration tracking.

| # | Table Name | Relkind | RLS Enabled | Purpose |
|:---:|:---|:---:|:---:|:---|
| 1 | `alembic_version` | r | No | Schema migration version tracking |
| 2 | `system_settings` | r | No | Global system-wide configuration |
| 3 | `tenant_configurations` | r | No | Tenant-specific platform settings |
| 4 | `tenants` | r | No | Platform tenant registry |
| 5 | `user_credentials` | r | No | User password hashes and credentials |
| 6 | `user_mfa_devices` | r | No | User MFA TOTP/FIDO devices |
| 7 | `user_recovery_tokens` | r | No | User account recovery tokens |
| 8 | `user_sessions` | r | No | Active user web/API sessions |
| 9 | `users` | r | No | Global user identity registry |

---

### 2.5 `analytics` Schema (0 Relations)

The schema `analytics` was created during bootstrap:
```sql
CREATE SCHEMA IF NOT EXISTS analytics;
```
However, no physical tables or views have been defined in `analytics`. Hermes' implementation report claimed 4 analytics tables existed. That claim was incorrect. Under the Clean Target-State model, analytical read-models are deferred to Phase P0.8.

---

## 3. Database Functions & Procedures Audit

The following canonical database functions were verified in PostgreSQL catalogs:
1. `app.bind_session(uuid, uuid, text, text)`: Sets transaction-local or session-local context variables `app.current_tenant_id`, `app.current_user_id`, `app.current_session_id`, `app.current_client_ip`.
2. `app.clear_session()`: Clears all session-local context variables.
3. `app.fn_audit_entity_changes()`: General audit capture trigger recording OLD and NEW snapshots to `audit.audit_records`.
4. `audit.fn_prevent_audit_tamper()`: Immutability enforcement trigger raising exceptions on UPDATE or DELETE.
5. `outbox.claim_batch(text, integer, integer)`: Leases outbox events with `FOR UPDATE SKIP LOCKED`.
6. `outbox.retry_failed_events(integer)`: Resets expired leases for retry.
7. `outbox.maintain_partitions(text, text, integer, text)`: Automated creation of monthly outbox and quarterly audit partitions.

All 7 functions are present, compile cleanly, and have correct execution permissions.
