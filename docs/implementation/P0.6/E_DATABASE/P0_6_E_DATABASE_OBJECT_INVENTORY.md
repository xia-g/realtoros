# REALTOROS — P0.6-E DATABASE OBJECT INVENTORY

**Package:** `pkg-database-002` / `pkg-backend-002`  
**Phase:** P0.6-E Database Bootstrap & PostgreSQL Implementation  
**Status:** COMPLETE & VERIFIED

---

## 1. Inventory Summary

The canonical REALTOROS PostgreSQL database architecture comprises:
- **Schemas:** 4 (`public`, `app`, `outbox`, `audit`).
- **Domain Aggregates:** 27 aggregates (A-1 through A-27).
- **Aggregate-Owned Tables:** 59 tables.
- **Infrastructure Tables:** 8 tables.
- **Logical Tables:** 67 tables ($59 + 8 = 67$).
- **Physical Partitions:** 8 partition child tables (3 audit + 5 outbox).
- **Total Physical Relations:** 84 physical relations.
- **Extensions:** 3 (`uuid-ossp`, `pgcrypto`, `vector`).
- **Custom Functions & Stored Procedures:** 14 functions (including `app.bind_session` overloads, outbox claim/publish procedures, audit triggers, extraction validators).

---

## 2. Definitive Inventory of All 67 Logical Tables

### 2.1 Public Schema (Identity & Operational Plane — 8 Tables)
1. `public.tenants` (Root for Aggregate A-3 Tenant)
2. `public.tenant_configurations` (Child 1:1 for A-3 Tenant)
3. `public.users` (Root for Aggregate A-1 User)
4. `public.user_credentials` (Child 1:1 for A-1 User)
5. `public.user_sessions` (Child 1:N for A-1 User)
6. `public.user_mfa_devices` (Child 1:N for A-1 User)
7. `public.user_recovery_tokens` (Child 1:N for A-1 User)
8. `public.system_settings` (Infrastructure Operational Table)

### 2.2 App Schema (Business Domain Aggregates — 53 Tables)
- **Organization & Workspaces (A-2):**
  9. `app.organizations` (Root)
  10. `app.teams` (Child)
  11. `app.memberships` (Child)
  12. `app.invitations` (Child)
  13. `app.delegations` (Child)
  14. `app.workspaces` (Child)
  15. `app.business_ownership` (Child)
- **CRM & Counterparties (A-4, A-5):**
  16. `app.clients` (Root A-4)
  17. `app.client_preferences` (Child A-4)
  18. `app.client_qualification_history` (Child A-4)
  19. `app.counterparties` (Root A-5)
- **Relationships & Interactions (A-6):**
  20. `app.relationships` (Root A-6)
  21. `app.interactions` (Child A-6)
- **Property & Listings (A-7, A-8):**
  22. `app.properties` (Root A-7)
  23. `app.cadastral_references` (Child A-7)
  24. `app.property_rights` (Child A-7)
  25. `app.listings` (Root A-8)
- **Deals & Workflow (A-9):**
  26. `app.deals` (Root A-9)
  27. `app.deal_parties` (Child A-9)
  28. `app.deal_workflow_instances` (Child A-9)
- **Documents & Document Intelligence (A-10, A-11):**
  29. `app.documents` (Root A-10)
  30. `app.document_versions` (Child A-10)
  31. `app.document_access_grants` (Child A-10)
  32. `app.extracted_data_records` (Root A-11)
  33. `app.extracted_field_items` (Child A-11)
  34. `app.document_class_schemas` (Infrastructure Template Table)
- **Financial Accounting & Settlement (A-12):**
  35. `app.ledger_entries` (Root A-12, Append-Only)
  36. `app.posting_legs` (Child A-12, Append-Only)
  37. `app.financial_intents` (Sibling A-12)
  38. `app.chart_of_accounts` (Reference A-12)
- **Regulatory, Compliance & Risk (A-13, A-14, A-15 - Gated L-001..L-007):**
  39. `app.tax_regimes` (Root A-13)
  40. `app.compliance_check_results` (Root A-14)
  41. `app.risk_scores` (Root A-15)
- **Process Definitions & Workflows (A-16, A-17, A-18):**
  42. `app.process_definitions` (Root A-16)
  43. `app.stage_definitions` (Child A-16)
  44. `app.sla_definitions` (Child A-16)
  45. `app.workflow_templates` (Root A-17)
  46. `app.automation_rules` (Root A-18)
  47. `app.automation_execution_logs` (Child A-18)
- **AI Agents, Policies & Approvals (A-19, A-20, A-21, A-22):**
  48. `app.ai_policies` (Root A-19)
  49. `app.ai_agents` (Root A-20)
  50. `app.ai_actions` (Root A-21)
  51. `app.ai_approval_gates` (Root A-22)
- **Knowledge, Analytics, Communication, Scheduling & Integrations (A-23..A-27):**
  52. `app.knowledge_articles` (Root A-23)
  53. `app.knowledge_revisions` (Child A-23)
  54. `app.metrics` (Root A-24, Append-Only)
  55. `app.notifications` (Root A-25)
  56. `app.tasks` (Root A-26)
  57. `app.task_activities` (Child A-26)
  58. `app.task_reminders` (Child A-26)
  59. `app.integration_adapters` (Root A-27)
  60. `app.feature_flags` (Sibling A-27)
  61. `app.idempotency_records` (Infrastructure Table)

### 2.3 Outbox Schema (Transactional Messaging Plane — 5 Tables)
62. `outbox.outbox_events` (Partitioned Base Table by `occurred_at`)
63. `outbox.outbox_dead_letter` (Poison Message Storage Table)
64. `outbox.event_dedup` (Global Event ID Deduplication Table)
65. `outbox.aggregate_sequences` (Gapless Per-Aggregate Sequence Allocator Table)
66. `outbox.partition_maintenance_log` (Partition Maintenance Audit Table)

### 2.4 Audit Schema (Regulatory Immutability Plane — 1 Table)
67. `audit.audit_records` (Partitioned Base Table by `recorded_at`)

---

## 3. Physical Partitions (8 Initial Partitions)

1. **`audit.audit_records` Partitions (3):**
   - `audit.audit_records_y2026q4` (Range: 2026-10-01 to 2027-01-01)
   - `audit.audit_records_y2027q1` (Range: 2027-01-01 to 2027-04-01)
   - `audit.audit_records_default` (Catch-all partition)
2. **`outbox.outbox_events` Partitions (5):**
   - `outbox.outbox_events_y2026m11` (Range: 2026-11-01 to 2026-12-01)
   - `outbox.outbox_events_y2026m12` (Range: 2026-12-01 to 2027-01-01)
   - `outbox.outbox_events_y2027m01` (Range: 2027-01-01 to 2027-02-01)
   - `outbox.outbox_events_y2027m02` (Range: 2027-02-01 to 2027-03-01)
   - `outbox.outbox_events_default` (Catch-all partition)

---

## 4. Stored Procedures and Context Helper Functions

1. `app.bind_session(p_tenant_id uuid, p_user_id uuid, p_actor_type text, p_service_id text)` — Primary 4-parameter session context binder (`SECURITY DEFINER`, pinned `search_path`).
2. `app.bind_session(p_tenant_id uuid, p_user_id uuid, p_actor_type text DEFAULT 'USER')` — 3-parameter convenience overload.
3. `app.current_tenant_id()` — Reads session setting `app.current_tenant_id`.
4. `app.current_user_id()` — Reads session setting `app.current_user_id`.
5. `app.current_actor_type()` — Reads session setting `app.current_actor_type`.
6. `app.current_service_id()` — Reads session setting `app.current_service_id`.
7. `app.fn_enforce_optimistic_concurrency()` — Validates and increments `version` column.
8. `app.fn_enforce_double_entry_balance()` — Validates total debit == total credit on `app.ledger_entries`.
9. `app.fn_audit_entity_changes()` — Captures INSERT/UPDATE/DELETE events into `audit.audit_records`.
10. `outbox.claim_batch(p_batch_size int, p_max_attempts int)` — Atomic batch claiming procedure (`FOR UPDATE SKIP LOCKED`).
11. `outbox.mark_published(p_event_ids uuid[])` — Batch status updater to PUBLISHED.
12. `outbox.fn_ensure_partitions(p_months_ahead int)` — Pre-allocates upcoming monthly outbox partitions.
13. `outbox.fn_retire_partition(p_partition_name text)` — Archives/detaches expired outbox partitions.
14. `audit.fn_prevent_mutation()` — Layer 3 trigger function raising SQLSTATE `42501` on direct UPDATE/DELETE on `audit.audit_records`.
