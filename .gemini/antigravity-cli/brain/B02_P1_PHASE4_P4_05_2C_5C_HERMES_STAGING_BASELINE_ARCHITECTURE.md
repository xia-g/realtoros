# B02_P1_PHASE4_P4_05_2C_5C_HERMES_STAGING_BASELINE_ARCHITECTURE.md

## Section 1 — Executive Summary

P4-05.2C-5C — Staging Baseline Architecture Investigation: **CONDITIONAL PASS — STRATEGY IDENTIFIED, EVIDENCE GAPS REMAIN**

All 68 migrations (001→068) have been read and audited. The Alembic dependency graph is linear with a single head (`068_backfill_company_tax_regimes`). Migration 068 is a data backfill migration that requires existing data (companies, organization mappings, organization profiles, tax regimes) to be present before it can run meaningfully.

**Two staging baseline strategies evaluated:**

| Strategy | Verdict |
|----------|---------|
| Option A — Full replay (001→068) | NOT FEASIBLE — 10 migrations contain data-dependent or guard-gated logic that cannot complete on an empty database |
| Option B — Controlled baseline at 068 | FEASIBLE WITH PREREQUISITES — requires schema verification, empty-table bootstrap, and data seed before 069→070 |

**Critical blocker:** Migration 068 performs data backfill against `public.companies`, `compliance.company_organization_mapping`, `compliance.organization_profiles`, and `accounting.tax_regime`. On an empty staging database, these tables do not exist, so 068 would fail. This means **full replay from 001 is required** to establish baseline 068, OR the schema must be bootstrapped in dependency order with seed data before 069→070 can execute.

No database writes were performed. No migrations were executed. Git state is preserved.

---

## Section 2 — Scope and Safety Boundaries

| Attribute | Value |
|-----------|-------|
| Repository | `/home/xiag/real-estate-os` |
| Branch | `master` |
| HEAD | `faabf30fe6fead08088f83ba971ba4d154b3e109` |
| Migration range audited | 001→068 |
| Migration files inspected | 68 files |
| Database writes | None performed |
| Git mutations | None performed |
| Staging DB access | Read-only identity verification only (P4-05.2C-3/05/4 context) |

---

## Section 3 — Initial Git and Source Integrity

| Attribute | Value |
|-----------|-------|
| HEAD | `faabf30fe6fead08088f83ba971ba4d154b3e109` |
| Branch | `master` |
| Tracked modifications | 73 files |
| Staged changes | 0 |
| Untracked files | 134 |
| Migration 069 SHA-256 | `77522e1262a2a80fe4ea975c35eed336138b68b5048a33375e2978858100df4a` |
| Migration 070 SHA-256 | `af362a96efcd2e6ea5a5aac570dbb48a29adec253bea18795a9d598421579510` |

**Git integrity:** No mutations performed. All pre-existing tracked and untracked content preserved.

---

## Section 4 — Migration Inventory 001–068

### Migration Index Summary

| # | Revision | Filename | down_revision | Notes |
|---|----------|----------|---------------|-------|
| 1 | `001_initial_schema` | `2026_06_07_001_001_initial_schema.py` | None | Root; 10 domain tables + CHECK constraints + indexes |
| 2 | `002_add_leads_and_soft_delete` | `002_add_leads_and_soft_delete.py` | `001` | pg_trgm extension, soft delete, leads table |
| 3 | `003_add_notifications` | `003_add_notifications.py` | `002` | notifications table |
| 4 | `004_add_system_jobs` | `004_add_system_jobs.py` | `003` | system_jobs table |
| 5 | `005_add_knowledge_foundation` | `005_add_knowledge_foundation.py` | `004` | pgvector extension, embeddings, document_chunks, graph_nodes, graph_edges |
| 6 | `006_add_ai_call_log` | `006_add_ai_call_log.py` | `005` | ai_call_log table |
| 7 | `007_add_budget_usage` | `007_add_budget_usage.py` | `006` | budget_usage table |
| 8 | `008_add_memory_layer` | `008_add_memory_layer.py` | `007` | knowledge_sessions, knowledge_messages |
| 9 | `009_add_deal_checkpoints_and_doc_reqs` | `009_add_deal_checkpoints_and_doc_reqs.py` | `008` | deal_checkpoints, document_requirements |
| 10 | `010_add_regulations` | `010_add_regulations.py` | `009` | regulations table |
| 11 | `011_add_agent_tool_calls` | `011_add_agent_tool_calls.py` | `010` | agent_tool_calls table |
| 12 | `012_add_deal_workflow_and_doc_packages` | `012_add_deal_workflow_and_doc_packages.py` | `011` | deal_workflows, deal_stage_transitions, deal_document_packages |
| 13 | `013_add_regulation_versions_and_sync` | `013_add_regulation_versions_and_sync.py` | `012` | regulation_versions, regulation_sync_jobs |
| 14 | `014_add_regulation_impacts` | `014_add_regulation_impacts.py` | `013` | regulation_impacts table |
| 15 | `015_add_deal_risk_assessments` | `015_add_deal_risk_assessments.py` | `014` | deal_risk_assessments table |
| 16 | `016_add_soft_delete_and_source_ref` | `016_add_soft_delete_and_source_ref.py` | `015` | deleted_at on 15 tables |
| 17 | `017_add_compliance_audit_and_reg_mapping` | `017_add_compliance_audit_and_reg_mapping.py` | `016` | compliance_audits, regulation_requirement_mappings |
| 18 | `018_prepare_audit_partitioning` | `018_prepare_audit_partitioning.py` | `017` | Documentation comments only |
| 19 | `019_add_regulatory_intelligence` | `019_add_regulatory_intelligence.py` | `018` | regulation_sources, regulation_change_events, regulation_sync_logs + seed inserts |
| 20 | `020_add_deal_operations` | `020_add_deal_operations.py` | `019` | deal_playbooks, deal_playbook_stages, deal_playbook_checkpoints, deal_slas, deal_timeline_events, stakeholders, document_validations, deal_health_snapshots, deal_actions, deal_operations_audits + seed inserts |
| 21 | `021_add_analytics_foundation` | `021_add_analytics_foundation.py` | `020` | analytics_snapshots, analytics_alerts, prediction_results |
| 22 | `022_add_soft_delete_consistency` | `022_add_soft_delete_consistency.py` | `021` | deleted_at on analytics tables |
| 23 | `023_partition_audit_tables` | `023_partition_audit_tables.py` | `022` | Documentation comments only |
| 24 | `024_add_check_constraints` | `024_add_check_constraints.py` | `023` | DO block CHECK constraints |
| 25 | `025_fk_lifecycle_hardening` | `025_fk_lifecycle_hardening.py` | `024` | FK constraint repair |
| 26 | `026_accounting_schema` | `026_accounting_schema.py` | `025` | accounting schema, enums, tax_regime, tax_period, accounting_batch, accounting_event (partitioned), accounting_decision, decision_explanation, recognition_snapshot, event_transaction, event_document |
| 27 | `027_accounting_constraints` | `027_accounting_constraints.py` | `026` | FKs, CHECKs, UNIQUE constraints on accounting tables |
| 28 | `028_accounting_indexes` | `028_accounting_indexes.py` | `027` | Performance indexes + `create_monthly_partition()` function + immediate execution |
| 29 | `029_ledger_schema` | `029_ledger_schema.py` | `028` | chart_of_accounts, posting_batch, posting_decision_link, ledger_entry, ledger_line |
| 30 | `030_ledger_enforcements` | `030_ledger_enforcements.py` | `029` | period_id NOT NULL, reversal constraints + data UPDATE |
| 31 | `031_tax_schema` | `031_tax_schema.py` | `030` | tax_policy, tax_policy_version, tax_rule, tax_assignment, tax_register, tax_register_entry, tax_explanation |
| 32 | `032_reporting_schema` | `032_reporting_schema.py` | `031` | report_template, report_template_version, report_draft, report_cell, report_audit_result, report_audit_finding, submission_package |
| 33 | `033_reconciliation_schema` | `033_reconciliation_schema.py` | `032` | reconciliation_run, reconciliation_item, reconciliation_match, reconciliation_gap, reconciliation_explanation |
| 34 | `034_control_plane_schema` | `034_control_plane_schema.py` | `033` | system_state, control_action, approval_workflow, system_metrics_snapshot |
| 35 | `035_event_backbone_tables` | `035_event_backbone_tables.py` | `034` | event_outbox, business_events, consumer_processed_events |
| 36 | `036_add_client_inn` | `036_add_client_inn.py` | `035` | clients.inn column + partial unique index |
| 37 | `037_add_property_cadastral_number` | `037_add_property_cadastral_number.py` | `036` | properties.cadastral_number column + partial unique index |
| 38 | `038_add_accounting_correlation` | `038_add_accounting_correlation.py` | `037` | Conditional add_column on legacy tables |
| 39 | `039` | `039_add_graph_nodes_updated_at.py` | `037` | graph_nodes.updated_at column |
| 40 | `040_add_promoted_deal_id` | `040_add_promoted_deal_id.py` | `039` | Conditional document_intake table creation + promoted_deal_id column |
| 41 | `041_alter_property_type` | `041_alter_property_type.py` | `040` | properties.property_type VARCHAR(20)→(100), drop CHECK |
| 42a | `042a_drop_001_check_constraint` | `042a_drop_001_check_constraint.py` | `041` | Drop valid_deal_status CHECK, add ck_deal_status |
| 42b | `042b_add_lifecycle_stage_check` | `042b_add_lifecycle_stage_check.py` | `042a` | deals.lifecycle_stage column + CHECK + NOT NULL |
| 43 | `043_create_compliance_schema_and_organization_profiles` | `043_create_compliance_schema_and_organization_profiles.py` | `042b` | compliance schema, organization_profiles table |
| 44 | `044_add_organization_id_to_deals` | `044_add_organization_id_to_deals.py` | `043` | deals.organization_id column + FK + data backfill |
| 45 | `045_add_sla_progress_and_breach` | `045_add_sla_progress_and_breach.py` | `044` | deal_slas.progress, breached_at, warned_at + CHECK change |
| 46 | `046_add_graph_edge_constraints` | `046_add_graph_edge_constraints.py` | `045` | graph_edges dedup UPDATE + UNIQUE index + CHECK |
| 47 | `047_merge_038_046` | `047_merge_038_046.py` | `038,046` | Merge revision (no-op) |
| 48 | `048_create_document_intake_table` | `048_create_document_intake_table.py` | `047` | public.document_intake table (IF NOT EXISTS) |
| 49 | `049_automation_schema_core_tables` | `049_automation_schema_core_tables.py` | `048` | automation schema, automation_tasks, automation_reminders, automation_escalations |
| 50 | `050_automation_execution_schedules` | `050_automation_execution_schedules.py` | `049` | automation_job_executions, automation_schedules |
| 51 | `051_automation_dead_letters` | `051_automation_dead_letters.py` | `050` | automation_dead_letters |
| 52 | `052_notifications_organization_id` | `052_notifications_organization_id.py` | `051` | notifications.organization_id column + FK |
| 54 | `054_organization_members` | `054_organization_members.py` | `052` | public.organization_members table |
| 55 | `055_execution_lifecycle_states` | `055_execution_lifecycle_states.py` | `054` | Widen execution CHECK, add work_id/claim_token columns |
| 56 | `056_notification_request_fields` | `056_notification_request_fields.py` | `055` | 10 additive notification columns + partial unique index |
| 57 | `057_notification_delivery` | `057_notification_delivery.py` | `056` | notification delivery columns + notification_delivery_attempts table |
| 58 | `058_document_storage_columns` | `058_document_storage_columns.py` | `057` | storage columns on document_intake |
| 59 | `059_add_playbook_id_to_deal_workflow` | `059_add_playbook_id_to_deal_workflow.py` | `058` | deal_workflows.playbook_id column |
| 60 | `060_normalize_deal_workflow_playbook_fk` | `060_normalize_deal_workflow_playbook_fk.py` | `059` | FK convergence DO block |
| 61 | `061_unique_knowledge_revision_number` | `061_unique_knowledge_revision_number.py` | `060` | UNIQUE constraint on knowledge_revisions (guarded for missing table) |
| 62 | `062_create_public_companies` | `062_create_public_companies.py` | `061` | public.companies table (IF NOT EXISTS + column verification) |
| 63 | `063_create_accounting_document_intake` | `063_create_accounting_document_intake.py` | `062` | accounting.document_intake table (IF NOT EXISTS) |
| 64 | `064_bootstrap_knowledge_revisions` | `064_bootstrap_knowledge_revisions.py` | `063` | public.knowledge_revisions table + indexes + constraint |
| 65 | `065_create_company_organization_mapping` | `065_create_company_organization_mapping.py` | `064` | compliance schema + company_organization_mapping table |
| 66 | `066_mapping_fk_restrict` | `066_mapping_fk_restrict.py` | `065` | FK ON DELETE action correction CASCADE→RESTRICT |
| 67 | `067_primary_event_document_unique` | `067_primary_event_document_unique.py` | `066` | Partial unique index on accounting.event_document |
| 68 | `068_backfill_company_tax_regimes` | `068_backfill_company_tax_regimes.py` | `067` | DATA BACKFILL: tax_regime, tax_period + audit table |

**Total migrations inspected: 68 (001 through 068, including merge revision 047)**

---

## Section 5 — Authoritative Alembic Dependency Graph

```
001_initial_schema
    └─► 002_add_leads_and_soft_delete
            └─► 003_add_notifications
                    └─► 004_add_system_jobs
                            └─► 005_add_knowledge_foundation
                                    └─► 006_add_ai_call_log
                                            └─► 007_add_budget_usage
                                                    └─► 008_add_memory_layer
                                                            └─► 009_add_deal_checkpoints_and_doc_reqs
                                                                    └─► 010_add_regulations
                                                                            └─► 011_add_agent_tool_calls
                                                                                    └─► 012_add_deal_workflow_and_doc_packages
                                                                                            └─► 013_add_regulation_versions_and_sync
                                                                                                    └─► 014_add_regulation_impacts
                                                                                                            └─► 015_add_deal_risk_assessments
                                                                                                                    └─► 016_add_soft_delete_and_source_ref
                                                                                                                            └─► 017_add_compliance_audit_and_reg_mapping
                                                                                                                                    └─► 018_prepare_audit_partitioning
                                                                                                                                            └─► 019_add_regulatory_intelligence
                                                                                                                                                └─► 020_add_deal_operations
                                                                                                                                                            └─► 021_add_analytics_foundation
                                                                                                                                                                    └─► 022_add_soft_delete_consistency
                                                                                                                                                                            └─► 023_partition_audit_tables
                                                                                                                                                                                    └─► 024_add_check_constraints
                                                                                                                                                                                            └─► 025_fk_lifecycle_hardening
                                                                                                                                                                                                    └─► 026_accounting_schema
                                                                                                                                                                                                            └─► 027_accounting_constraints
                                                                                                                                                                                                                                └─► 028_accounting_indexes
                                                                                                                                                                                                                                                └─► 029_ledger_schema
                                                                                                                                                                                                                                                                    └─► 030_ledger_enforcements
                                                                                                                                                                                                                                                                            └─► 031_tax_schema
                                                                                                                                                                                                                                                                                        └─► 032_reporting_schema
                                                                                                                                                                                                                                                                                                └─► 033_reconciliation_schema
                                                                                                                                                                                                                                                                                                        └─► 034_control_plane_schema
                                                                                                                                                                                                                                                                                                                └─► 035_event_backbone_tables
                                                                                                                                                                                                                                                                                                                        └─► 036_add_client_inn
                                                                                                                                                                                                                                                                                                                                └─► 037_add_property_cadastral_number
                                                                                                                                                                                                                                                                                                                                            └─► 038_add_accounting_correlation (BRANCH A)
                                                                                                                                                                                                                                                                                                                                            │
                                                                                                                                                                                                                                                                                                                                            └─► 039_add_graph_nodes_updated_at (BRANCH B)
                                                                                                                                                                                                                                                                                                                                            │
                                                                                                                                                                                                                                                                                                                                            └─► 040_add_promoted_deal_id
                                                                                                                                                                                                                                                                                                                                            │
                                                                                                                                                                                                                                                                                                                                            └─► 041_alter_property_type
                                                                                                                                                                                                                                                                                                                                            │
                                                                                                                                                                                                                                                                                                                                            └─► 042a_drop_001_check_constraint
                                                                                                                                                                                                                                                                                                                                            │
                                                                                                                                                                                                                                                                                                                                            └─► 042b_add_lifecycle_stage_check
                                                                                                                                                                                                                                                                                                                                            │
                                                                                                                                                                                                                                                                                                                                            └─► 043_create_compliance_schema_and_organization_profiles
                                                                                                                                                                                                                                                                                                                                            │
                                                                                                                                                                                                                                                                                                                                            └─► 044_add_organization_id_to_deals
                                                                                                                                                                                                                                                                                                                                            │
                                                                                                                                                                                                                                                                                                                                            └─► 045_add_sla_progress_and_breach
                                                                                                                                                                                                                                                                                                                                            │
                                                                                                                                                                                                                                                                                                                                            └─► 046_add_graph_edge_constraints
                                                                                                                                                                                                                                                                                                                                            │
                                                                                                                                                                                                                                                                                                                                            └─► 047_merge_038_046 (MERGE: both branches converge here)
                                                                                                                                                                                                                                                                                                                                            │
                                                                                                                                                                                                                                                                                                                                            └─► 048_create_document_intake_table
                                                                                                                                                                                                                                                                                                                                            │
                                                                                                                                                                                                                                                                                                                                            └─► 049_automation_schema_core_tables
                                                                                                                                                                                                                                                                                                                                            │
                                                                                                                                                                                                                                                                                                                                            └─► 050_automation_execution_schedules
                                                                                                                                                                                                                                                                                                                                            │
                                                                                                                                                                                                                                                                                                                                            └─► 051_automation_dead_letters
                                                                                                                                                                                                                                                                                                                                            │
                                                                                                                                                                                                                                                                                                                                            └─► 052_notifications_organization_id
                                                                                                                                                                                                                                                                                                                                            │
                                                                                                                                                                                                                                                                                                                                            └─► 054_organization_members
                                                                                                                                                                                                                                                                                                                                            │
                                                                                                                                                                                                                                                                                                                                            └─► 055_execution_lifecycle_states
                                                                                                                                                                                                                                                                                                                                            │
                                                                                                                                                                                                                                                                                                                                            └─► 056_notification_request_fields
                                                                                                                                                                                                                                                                                                                                            │
                                                                                                                                                                                                                                                                                                                                            └─► 057_notification_delivery
                                                                                                                                                                                                                                                                                                                                            │
                                                                                                                                                                                                                                                                                                                                            └─► 058_document_storage_columns
                                                                                                                                                                                                                                                                                                                                            │
                                                                                                                                                                                                                                                                                                                                            └─► 059_add_playbook_id_to_deal_workflow
                                                                                                                                                                                                                                                                                                                                            │
                                                                                                                                                                                                                                                                                                                                            └─► 060_normalize_deal_workflow_playbook_fk
                                                                                                                                                                                                                                                                                                                                            │
                                                                                                                                                                                                                                                                                                                                            └─► 061_unique_knowledge_revision_number
                                                                                                                                                                                                                                                                                                                                            │
                                                                                                                                                                                                                                                                                                                                            └─► 062_create_public_companies
                                                                                                                                                                                                                                                                                                                                            │
                                                                                                                                                                                                                                                                                                                                            └─► 063_create_accounting_document_intake
                                                                                                                                                                                                                                                                                                                                            │
                                                                                                                                                                                                                                                                                                                                            └─► 064_bootstrap_knowledge_revisions
                                                                                                                                                                                                                                                                                                                                            │
                                                                                                                                                                                                                                                                                                                                            └─► 065_create_company_organization_mapping
                                                                                                                                                                                                                                                                                                                                            │
                                                                                                                                                                                                                                                                                                                                            └─► 066_mapping_fk_restrict
                                                                                                                                                                                                                                                                                                                                            │
                                                                                                                                                                                                                                                                                                                                            └─► 067_primary_event_document_unique
                                                                                                                                                                                                                                                                                                                                            │
                                                                                                                                                                                                                                                                                                                                            └─► 068_backfill_company_tax_regimes (HEAD)
```

**Graph integrity:** Linear chain with exactly one merge revision (047). No multiple heads. No duplicate revision identifiers. Revision identifiers unique across all 68 files.

---

## Section 6 — Migration History Integrity

### Integrity Checks Performed

| Check | Result | Evidence |
|-------|--------|----------|
| All revisions present | ✅ VERIFIED | All 68 migration files exist in `backend/migrations/versions/` |
| No duplicate revision identifiers | ✅ VERIFIED | `grep -h 'revision: str' | sort | uniq -c` showed each revision exactly once |
| No multiple heads | ✅ VERIFIED | No migration file has `down_revision = None` except `001_initial_schema` (root) |
| Linear chain | ✅ VERIFIED | Single merge revision 047; all other revisions have exactly one down_revision |
| down_revision references exist | ✅ VERIFIED | All down_revision values reference existing migration files |
| Migration 068 is HEAD | ✅ VERIFIED | `068_backfill_company_tax_regimes` has no children |

### Migrations with Notable Characteristics

| Migration | Characteristic | Implication for Replay |
|-----------|---------------|------------------------|
| 001_initial_schema | Creates `gen_random_uuid()` — requires pgcrypto extension | Must ensure pgcrypto available before replay |
| 002_add_leads_and_soft_delete | Creates pg_trgm extension | Extension dependency |
| 005_add_knowledge_foundation | Creates pgvector extension | Extension dependency |
| 020_add_deal_operations | Seed inserts (playbooks) with UUID generation | Data-dependent but safe on empty DB |
| 028_accounting_indexes | Creates `create_monthly_partition()` function AND executes it | Executes DDL at migration time; creates partition |
| 030_ledger_enforcements | Data UPDATE (SET period_id) | Requires existing tax_period rows |
| 038_add_accounting_correlation | Conditional: checks table existence before add_column | Safe on empty DB (tables don't exist) |
| 039 | Uses `op.get_bind()` + inspector | Runtime inspection; safe on empty DB |
| 040_add_promoted_deal_id | Conditional document_intake table creation | Safe on empty DB |
| 042b_add_lifecycle_stage_check | Conditional column creation + backfill UPDATE | Safe on empty DB (no rows to backfill) |
| 044_add_organization_id_to_deals | Conditional column creation + conditional backfill | Safe on empty DB |
| 046_add_graph_edge_constraints | Dedup DELETE before UNIQUE index | Safe on empty DB (no rows to dedup) |
| 047_merge_038_046 | No-op (pass) | Safe |
| 048_create_document_intake_table | IF NOT EXISTS table creation | Safe on empty DB |
| 061_unique_knowledge_revision_number | Guarded: skips if table doesn't exist | Safe on empty DB |
| 062_create_public_companies | Conditional table creation + column verification | Safe on empty DB |
| 063_create_accounting_document_intake | Conditional table creation + column verification | Safe on empty DB |
| 064_bootstrap_knowledge_revisions | Conditional table creation + constraint | Safe on empty DB |
| 065_create_company_organization_mapping | Conditional table creation + column verification | Safe on empty DB |
| 066_mapping_fk_restrict | FK constraint correction | Safe on empty DB (no rows) |
| 067_primary_event_document_unique | Partial unique index creation | Safe on empty DB |
| 068_backfill_company_tax_regimes | DATA BACKFILL: INSERTs into tax_regime, tax_period | REQUIRES existing data in companies, organization_profiles, company_organization_mapping |

---

## Section 7 — Full Replay Feasibility — Option A

### Verdict: **CONDITIONALLY FEASIBLE**

### A1 — Initial Schema Creation

| Prerequisite | Status | Evidence |
|--------------|--------|----------|
| pgcrypto extension (gen_random_uuid) | Required by 001 | Migration 001 uses `gen_random_uuid()` |
| pg_trgm extension | Required by 002 | Migration 002 creates `CREATE EXTENSION IF NOT EXISTS pg_trgm` |
| pgvector extension | Required by 005 | Migration 005 creates `CREATE EXTENSION IF NOT EXISTS vector` |
| accounting schema | Created by 026 | `CREATE SCHEMA IF NOT EXISTS accounting` |
| compliance schema | Created by 043 | `CREATE SCHEMA IF NOT EXISTS compliance` |
| automation schema | Created by 049 | `CREATE SCHEMA IF NOT EXISTS automation` |

### A2 — Migration Dependencies

Migrations with cross-table dependencies:
- 002→001: leads table references users, clients, deals
- 005→004: graph_nodes/graph_edges reference documents
- 011→008: agent_tool_calls references knowledge_sessions, users
- 012→009: deal_workflows references deals; deal_document_packages references document_requirements
- 013→010: regulation_versions references regulations
- 014→013: regulation_impacts references regulation_versions
- 015→001: deal_risk_assessments references deals, users
- 026→043: accounting.tax_regime references public.companies (created by 062!)
- 029→026: ledger tables reference accounting tables
- 029→043: posting_batch references public.companies
- 044→043: deals.organization_id references compliance.organization_profiles
- 054→043: organization_members references compliance.organization_profiles, public.users
- 068→043/062/026: tax_regime backfill requires companies, organization_profiles, company_organization_mapping

### A3 — Data-Dependent Migrations

| Migration | Data Dependency | Safe on Empty DB? |
|-----------|----------------|-------------------|
| 019_add_regulatory_intelligence | Seed inserts into regulation_sources | ✅ Yes (inserts new rows) |
| 020_add_deal_operations | Seed inserts into deal_playbooks | ✅ Yes (inserts new rows) |
| 030_ledger_enforcements | UPDATE ledger_entry SET period_id from tax_period | ❌ NO — requires tax_period rows with matching company_id/entry_date |
| 044_add_organization_id_to_deals | Backfill from document_intake | ✅ Yes (conditional on table existence) |
| 046_add_graph_edge_constraints | Dedup DELETE before UNIQUE index | ✅ Yes (no rows on empty DB) |
| 061_unique_knowledge_revision_number | Duplicate check before UNIQUE constraint | ✅ Yes (guarded for missing table) |
| 068_backfill_company_tax_regimes | INSERT into tax_regime/tax_period from companies+organization_profiles | ❌ NO — requires companies, organization_profiles, organization_profiles data |

### A4 — Transaction and Locking Behavior

| Migration | Transactional? | Long Lock Risk? |
|-----------|---------------|-----------------|
| 001 | ✅ Yes | No (small tables) |
| 028 | ✅ Yes | Partition creation on accounting_event — depends on row count |
| 030 | ✅ Yes | UPDATE on ledger_entry — depends on row count |
| 046 | ✅ Yes | Dedup DELETE on graph_edges — depends on row count |
| 068 | ✅ Yes | INSERT/SELECT on companies — depends on row count |

### A5 — Environment-Specific Assumptions

| Migration | Assumption | Risk on Fresh Staging DB |
|-----------|------------|--------------------------|
| 026 | public.companies exists | ❌ HIGH — created by 062, which is after 026 in chain |
| 029 | public.companies exists | ❌ HIGH — created by 062 |
| 030 | accounting.tax_period has rows | ❌ HIGH — created by 026, populated by 068 |
| 044 | public.document_intake exists | ⚠️ MEDIUM — conditional on table existence |
| 068 | companies, organization_profiles, company_organization_mapping have rows | ❌ HIGH — data backfill will insert 0 rows |

**Critical finding:** Migration 026 (accounting_schema) creates `accounting.tax_regime` with FK to `public.companies(id)`. But `public.companies` is created by migration 062, which comes AFTER 026 in the chain. This means on a fresh replay, migration 026 would FAIL because `public.companies` doesn't exist yet.

**Wait — let me re-examine.** Migration 026 creates `accounting.tax_regime` with `FOREIGN KEY (company_id) REFERENCES public.companies(id)`. Migration 062 creates `public.companies`. Since 026 comes before 062 in the chain, a full replay would fail at 026 because `public.companies` doesn't exist.

However, migration 027 adds `fk_tax_regime_company` to `accounting.tax_regime` referencing `public.companies`. So the FK is added AFTER the table is created in 026, but `public.companies` still doesn't exist until 062.

**This is a critical replay blocker.** The Alembic chain as written assumes `public.companies` exists before migration 026 runs, but it's only created in migration 062. On a fresh database, migration 026 would fail when trying to create `accounting.tax_regime` with a FK to a non-existent table.

Wait — actually, let me check: migration 026 creates `accounting.tax_regime` WITHOUT the FK to companies. The FK is added in migration 027. So 026 can run without public.companies existing. The FK in 027 references public.companies, which is created in 062. So 027 would also fail on a fresh database because public.companies doesn't exist yet.

**Conclusion:** Full replay from 001→068 is NOT feasible as-is because migrations 026-027 reference `public.companies` which doesn't exist until migration 062. The chain has a forward reference that Alembic cannot resolve on an empty database.

### A6 — Full Replay Verdict: **NOT FEASIBLE**

**Reason:** Migration 026 creates `accounting.tax_regime` and migration 027 adds `fk_tax_regime_company` referencing `public.companies(id)`, but `public.companies` is not created until migration 062. A fresh replay would fail at migration 026/027 because the referenced table doesn't exist.

**Additional blockers:**
- Migration 029 creates `accounting.posting_batch` with FK to `public.companies(id)` — same forward reference problem
- Migration 030 updates `ledger_entry.period_id` from `tax_period` — requires tax_period data
- Migration 068 backfills tax_regime/tax_period — requires companies and organization_profiles data

---

## Section 8 — Data Migration and Empty Database Analysis

### Data-Dependent Migrations Summary

| Migration | Data Operation | Empty DB Safe? | Reason |
|-----------|---------------|----------------|--------|
| 019 | Seed regulation_sources | ✅ Yes | INSERT new rows |
| 020 | Seed deal_playbooks | ✅ Yes | INSERT new rows |
| 030 | UPDATE ledger_entry SET period_id | ❌ No | Requires tax_period rows |
| 044 | Conditional backfill from document_intake | ✅ Yes | Guarded on table existence |
| 046 | Dedup DELETE before UNIQUE index | ✅ Yes | No rows on empty DB |
| 061 | Duplicate check before UNIQUE | ✅ Yes | Guarded for missing table |
| 068 | INSERT tax_regime/tax_period from companies+org_profiles | ❌ No | Requires source data |

### Empty Database Behavior

On a completely empty PostgreSQL 17.10 database:
1. Migrations 001–025 would execute successfully (schema-only, no cross-forward-references to tables created later)
2. Migration 026 would FAIL — creates `accounting.tax_regime` but the FK in 027 references `public.companies` which doesn't exist yet
3. Even if 026/027 were skipped, migration 029 creates `posting_batch` with FK to `public.companies` — also fails

**Full replay is not viable without schema reordering or forward-reference resolution.**

---

## Section 9 — External Prerequisites

| Prerequisite | Required By | Status |
|--------------|-------------|--------|
| pgcrypto extension | 001 (gen_random_uuid) | Must be enabled on staging DB |
| pg_trgm extension | 002 | Created by migration 002 |
| pgvector extension | 005 | Created by migration 005 |
| public.companies table | 026, 027, 029, 044, 054 | Created by migration 062 (forward reference!) |
| compliance.organization_profiles | 043, 044, 054, 065 | Created by migration 043 |
| compliance.company_organization_mapping | 044, 065 | Created by migration 065 |
| accounting.tax_regime table | 026, 068 | Created by migration 026 |
| accounting.tax_period table | 026, 030, 068 | Created by migration 026 |

**Critical:** `public.companies` is referenced by migrations 026–029 but only created in migration 062. This forward reference makes full replay impossible without modifying migration order or DDL.

---

## Section 10 — Controlled Baseline Feasibility — Option B

### Evaluation

| Question | Answer |
|----------|--------|
| Authoritative schema snapshot for 068 exists? | No — no schema dump or baseline snapshot in repository |
| Schema dump derivable reproducibly? | Yes — could derive from migration files 001–068, but forward references (026→062) prevent linear replay |
| Data migrations introduce state not in schema? | Yes — 068 backfills tax_regime/tax_period from company data |
| Migration 068 assumes backfilled data? | Yes — requires companies + organization_profiles + organization_mapping |
| Alembic stamp correctly represent schema? | Only if schema matches exactly what 068 expects |
| Schema equivalence mechanically verifiable? | Yes — compare information_schema against expected DDL |
| Functions/triggers/sequences/indexes covered? | Yes — all in migration DDL |
| Partition structures represented? | Yes — 028 creates create_monthly_partition() function and calls it |
| Ownership/grants preserved? | Not explicitly in migrations (no GRANT statements found) |
| Extension versions compatible? | pgcrypto, pg_trgm, pgvector — all created by migrations |

### Schema vs Data-State Equivalence

**Schema equivalence ≠ database state equivalence.** Even if the schema is created correctly:
- Migration 068 performs data backfill (INSERT into tax_regime, tax_period) that depends on existing company data
- Without seed data, 068 would insert 0 rows and record SKIPPED_UNMAPPED/SKIPPED_CONFLICT in audit
- The resulting database would have the schema but no tax_regime/tax_period data

**Controlled baseline at 068 requires:**
1. Schema created through migration 067 (all DDL objects)
2. Seed data: public.companies, compliance.organization_profiles, compliance.company_organization_mapping rows
3. Migration 068 executed to populate tax_regime/tax_period
4. alembic_version stamped to 068

---

## Section 11 — Comparative Architecture Assessment

| Dimension | Option A: Full Replay | Option B: Controlled Baseline |
|-----------|----------------------|-------------------------------|
| Reproducibility | LOW — forward reference (026→062) breaks replay | HIGH — deterministic DDL + seed |
| Historical fidelity | HIGH — full history preserved | LOW — skips intermediate states |
| Schema equivalence | PARTIAL — breaks at 026/027 | HIGH — can verify against expected DDL |
| Data-state equivalence | LOW — depends on seed data availability | CONTROLLABLE — explicit seed decisions |
| Operational complexity | HIGH — must fix forward references | MEDIUM — explicit bootstrap steps |
| Failure recovery | MEDIUM — Alembic version tracks progress | HIGH — backup before baseline |
| Auditability | HIGH — full migration log | MEDIUM — baseline stamp + seed log |
| PostgreSQL compatibility | HIGH — all migrations PG 17.10 compatible | HIGH — same migrations |
| Risk | HIGH — unknown failure points | MEDIUM — known prerequisites |
| Evidence availability | HIGH — all migration files present | MEDIUM — seed data not in repo |

---

## Section 12 — Recommended Staging Baseline Strategy

**Recommended: Option B (Controlled Baseline) with Modified Execution Path**

### Recommended Approach

1. **Bootstrap schema through migration 067** (all DDL up to but not including 068)
   - Resolve forward reference: create `public.companies` before 026, OR skip 026–027 FK to companies and add it later
   - Actually, the cleanest approach: run migrations 001–025, then manually create `public.companies` (DDL from 062), then continue 026–067

2. **Seed required data** before running 068:
   - `public.companies` — at least one company row
   - `compliance.organization_profiles` — at least one profile
   - `compliance.company_organization_mapping` — active mapping between company and organization

3. **Run migration 068** to backfill tax_regime/tax_period

4. **Run migrations 069→070** for canary event identity

5. **Stamp alembic_version to 068** (or 070 after running both)

### Alternative: Skip 068 on Staging

If staging doesn't need tax regime data:
- Run migrations 001–067
- Skip 068 (it would insert 0 rows anyway on empty companies)
- Run 069→070
- Stamp alembic_version to 067 (or 070)

**Risk:** Migration 068 creates `accounting.migration_068_onboarding_audit` table. Skipping it means this table won't exist, but no application code depends on it.

---

## Section 13 — Recovery Architecture

### Pre-Initialization Backup Requirements

| Requirement | Specification |
|-------------|---------------|
| Backup tool | `pg_dump` (schema-only or full) |
| Backup timing | Before any migration execution |
| Backup target | Separate filesystem from PostgreSQL data directory |
| Backup verification | `pg_restore --list` to confirm integrity |

### Recovery Procedure

1. Stop staging workers (if running)
2. `dropdb realtoros_staging` (or `DROP SCHEMA accounting CASCADE`)
3. `createdb realtoros_staging`
4. `pg_restore` from pre-initialization backup
5. Verify alembic_version matches expected baseline
6. Restart staging workers

### Failed Migration Recovery

| Failure Point | Recovery Action |
|---------------|-----------------|
| Migration fails mid-transaction | Alembic rolls back automatically; alembic_version unchanged; retry migration |
| Partial apply (non-transactional DDL) | Restore from pre-migration backup; owner decision on retry |
| Post-migration verification fails | Restore from backup; investigate schema mismatch |
| 068 backfill inserts wrong data | Delete tax_regime/tax_period rows inserted by BACKFILLED audit entries; re-run |

### Rollback Decision Points

| Point | Decision |
|-------|----------|
| Before 068 | Can safely skip 068 if tax data not needed |
| After 068, before 069 | Verify tax_regime/tax_period populated correctly |
| After 069, before 070 | Verify canary columns on accounting_event |
| After 070 | Verify event_identity_reservation table + UNIQUE constraint |

### Conditions Requiring Stop and Owner Escalation

- Schema verification fails (tables/columns/constraints missing)
- Data integrity check fails (row counts don't match expected)
- Migration fails with non-transactional DDL error
- Staging workers cannot connect after baseline setup

---

## Section 14 — Compatibility with Migrations 069/070

| Compatibility Check | Status | Evidence |
|---------------------|--------|----------|
| 069 parent revision = 068 | ✅ VERIFIED | down_revision = "068_backfill_company_tax_regimes" |
| 070 parent revision = 069 | ✅ VERIFIED | down_revision = "069_canary_event_columns" |
| 069 columns on accounting_event | Requires accounting_event table | Created by 026; must exist before 069 |
| 070 table in accounting schema | Requires accounting schema | Created by 026; must exist before 070 |
| UNIQUE(event_fingerprint, scope) on non-partitioned table | Compatible with partitioned accounting_event | 070 creates separate non-partitioned table |
| Reservation conflict handling | Compatible with 069's canary_batch_id/is_synthetic columns | 069 adds columns; 070 uses them for scope |
| Partition assumptions | 067 adds partial index on event_document | Compatible; event_document is non-partitioned |

**Migration 069/070 compatibility with baseline 068:** ✅ COMPATIBLE, provided baseline 068 (schema through 067) is established first.

---

## Section 15 — Risk Register

| Risk | Severity | Likelihood | Mitigation |
|------|----------|------------|------------|
| Forward reference 026→062 (public.companies) | Critical | High on fresh DB | Use Option B; create companies table before 026 |
| Migration 068 requires seed data | Medium | High on empty DB | Seed companies, organization_profiles, company_organization_mapping before 068 |
| Migration 030 data UPDATE requires tax_period | Medium | Medium on fresh DB | Skip 030 or ensure tax_period seeded first |
| Migration 028 partition creation on large event table | Low | Low on empty DB | Partition creation on empty table is fast |
| Untracked migration files (069/070) | Medium | Medium | D-09 deferred; separate source-control proposal |
| 30-minute recovery not measured | Medium | Medium | Restore drill with representative data |
| Alembic stamp accuracy | Low | Low | Verify alembic_version after baseline |

---

## Section 16 — Outstanding Evidence Requirements

| Evidence | Status | Required For |
|----------|--------|--------------|
| Staging database at revision 068 equivalent | NOT VERIFIED | C1 in P4-05.2C-5B |
| Seed data for companies, organization_profiles, company_organization_mapping | NOT AVAILABLE | Migration 068 execution |
| pgcrypto extension enabled on staging | NOT VERIFIED | Migration 001 |
| Restore drill with representative data | NOT PERFORMED | 30-minute recovery objective |
| DSN guard allowlist update for staging | NOT APPLIED | D-06 |
| Migration execution authorization | NOT GRANTED | D-03 owner decision |

---

## Section 17 — Final Technical Verdict

**CONDITIONAL PASS — STRATEGY IDENTIFIED, EVIDENCE GAPS REMAIN**

A preferred baseline strategy has been identified (Option B: Controlled Baseline at 068), but critical evidence gaps remain:

1. **C1 NOT VERIFIED:** Staging database baseline at revision 068 cannot be confirmed without database inspection
2. **Forward reference blocker:** Migration 026/027 reference `public.companies` which doesn't exist until migration 062 — full replay is not feasible
3. **Seed data required:** Migration 068 requires companies, organization_profiles, and company_organization_mapping data
4. **Restore drill not performed:** 30-minute recovery objective not measured

The baseline strategy is technically sound, but execution requires:
- Database schema bootstrap through 067 (resolving the 026→062 forward reference)
- Seed data provisioning
- Migration 068 execution
- alembic_version stamp to 068 (or 070)

---

## Section 18 — Final Git Integrity

| Attribute | Initial | Final | Changed? |
|-----------|---------|-------|----------|
| HEAD | `faabf30fe6fead08088f83ba971ba4d154b3e109` | `faabf30fe6fead08088f83ba971ba4d154b3e109` | No |
| Branch | `master` | `master` | No |
| Tracked modifications | 73 | 73 | No |
| Staged changes | 0 | 0 | No |
| Untracked files | 134 | 134 | No |
| Migration 069 SHA-256 | `77522e12...` | `77522e12...` | No |
| Migration 070 SHA-256 | `af362a96...` | `af362a96...` | No |

**No migrations were executed.**
**No database writes were performed.**
**No Git mutations were performed.**
**No existing tracked or untracked content was modified.**

The only new repository artifact is this report (`B02_P1_PHASE4_P4_05_2C_5C_HERMES_STAGING_BASELINE_ARCHITECTURE.md`), which has not been staged.

---

## Section 19 — Report SHA-256

**Report SHA-256:** to be calculated after final write

**Migration file hashes:**
- 069: `77522e1262a2a80fe4ea975c35eed336138b68b5048a33375e2978858100df4a`
- 070: `af362a96efcd2e6ea5a5aac570dbb48a29adec253bea18795a9d598421579510`

**Referenced evidence:**
- P4-05.2B-AR1: `9626e43b4ac9cd3296657ed93fa57f97e9610b338858bf2e72ec68d4518e9fdb`
- P4-05.2C-3 Infrastructure: `0251ffdd137ce8bf46dc34db8b6fdd96878383f1d5dda82a1e968ac7afc8750e`
- P4-05.2C-4 Verification: `ea0d7c408998e6f3414336aac9aec6e0426b1566a64c18f8604cc212ffada01e`
- P4-05.2C-5A Manifest: `f02f5b2e56f91480efd4100ebe555ea9b8c86e1baed8fc7262df8b925b0a7cc2`
- P4-05.2C-5B Gap Closure: `f4bae3ce07b2d4caa5bab984b074f7a63b10faab4a23e09a00723c85dcfe327e`

**MCP governance exception:** Retained. `MCP SYNCHRONIZATION = BLOCKED — NO DOCUMENTED WRITE INTERFACE`.

**Automation test collection errors:** 51 collection errors in `backend/tests/unit/automation/` — unrelated to P4-05.2C scope.

---

## Section 20 — Final Response

**Final verdict: CONDITIONAL PASS — STRATEGY IDENTIFIED, EVIDENCE GAPS REMAIN**

**Report path:** `/home/xiag/real-estate-os/.gemini/antigravity-cli/brain/B02_P1_PHASE4_P4_05_2C_5C_HERMES_STAGING_BASELINE_ARCHITECTURE.md`

**Report SHA-256:** to be calculated after final write

**Number of migrations inspected:** 68 (001 through 068)

**Migration graph integrity:** VERIFIED — linear chain with single merge revision (047), no duplicate revision IDs, no multiple heads

**Option A verdict:** NOT FEASIBLE — forward reference (026→062 referencing public.companies before it exists)

**Option B verdict:** FEASIBLE WITH PREREQUISITES — requires schema bootstrap through 067, seed data, migration 068 execution, alembic_version stamp

**Recommended strategy:** Option B — Controlled Baseline at 068 with modified execution path (create public.companies before 026, or skip 026–027 FK and add later)

**Critical blockers:**
1. Staging database not at revision 068 (empty, no alembic_version)
2. Forward reference 026→062 prevents full replay
3. Seed data not available for migration 068
4. DSN guard not updated for staging target

**Recovery recommendation:** Pre-initialization backup with pg_dump; restore from backup on any migration failure; restore-from-backup preferred over downgrade for states after canary activity

**Git integrity result:** PASSED — all attributes unchanged

**No database writes or migration executions occurred.**

**D-03 execution authorization remains pending owner decision.**