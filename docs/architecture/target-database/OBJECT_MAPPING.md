# OBJECT_MAPPING — current object → target object

**Date:** 2026-12-02
**Deliverable:** final object mapping for the Owner-approved target architecture (D-1 … D-7).
**Status:** design only. No DDL, no migration, no drop, no commit. Actions are target-state statements to be
authorised separately.

Columns: **Current** object in the live database → **Target** object (schema-qualified) → **Action** →
**Data preservation** (what happens to the rows that exist today) → **Integrity / RLS requirement** in the
target.

Partition children (`_y2026m11`, `_default`, …) follow their parent in every row below: whatever the parent
gains, each child gains, and each child carries the same RLS policies and grants. Live row counts are from
the inventory of 2026-12-02 and are quoted only where they are non-zero.

---

## 1. `public` — identity, membership, reference

| Current | Target | Action | Data preservation | Integrity / RLS |
|---|---|---|---|---|
| `public.tenants` | `public.tenants` | keep | 666 rows, untouched | no RLS by design (tenant root); SELECT for the runtime role only |
| `public.users` | `public.users` | keep | unchanged | add explicit policies (self-row; admin read through membership), not "open to any role" |
| `public.user_credentials` | `public.user_credentials` | keep | unchanged | self-row policy; no cross-user read |
| `public.user_sessions` | `public.user_sessions` | keep | unchanged | self-row policy; expiry index |
| `public.user_mfa_devices` | `public.user_mfa_devices` | keep | unchanged | self-row policy |
| `public.user_recovery_tokens` | `public.user_recovery_tokens` | keep | unchanged | self-row policy; single-use constraint stays |
| `public.organization_members` | `public.organization_members` | keep (only membership model) | 96 rows | `role_code` CHECK on known codes; fail-closed for unknown codes; audit trigger stays |
| `public.system_settings` | `public.system_settings` | keep | rows unchanged | global-only; write = admin |
| `public.tenant_configurations` | `public.tenant_configurations` | keep | rows unchanged | tenant-scoped policy on `tenant_id` |
| `public.companies` | `accounting.accounting_entity` | **retire** (source of entity identity) | 90 rows: the ones with confirmed requisites become entities; no automatic creation (D-2) | entity unique per INN/OGRN where present; no placeholder rows |
| `public.obligations` | `accounting.obligation` | **retire** (move) | rows moved verbatim | `tenant_id` + `entity_id` NOT NULL, FORCE RLS, FK to entity |
| `public.knowledge_revisions` | `app.knowledge_revisions` | **retire** (duplicate) | verify both stores before any move; `app` side is authoritative | tenant RLS stays on the surviving table |
| `public.projection_store` | — (excluded from MVP target) | **excluded, not dropped** (D-7) | 0 rows; unaffected | no owner, no RLS, no DDL: must not be an MVP dependency; if it is ever adopted it needs `tenant_id` + RLS first |
| `public.alembic_version` | `public.alembic_version` | keep as history | unchanged | never a source of truth; canonical path is DDL |

## 2. `accounting` — Accounting Entities and accounting overlay (rebuilt, D-1)

The schema is dropped and recreated from target DDL, then reseeded. "Reseed" is data preservation done
explicitly: export → recreate → re-insert → compare count and row hash.

| Current | Target | Action | Data preservation | Integrity / RLS |
|---|---|---|---|---|
| — (new) | `accounting.accounting_entity` | **create** | n/a — created only from confirmed requisites (D-2) | `UNIQUE (organization_id)`; fiscal ids unique where present; audit trigger |
| — (new) | `accounting.entity_access` | **create** | n/a | PK `(entity_id, membership_id)`; FKs to entity and `public.organization_members`; tenant + entity RLS |
| `accounting.chart_of_accounts` | `app.chart_of_accounts` (template rows) | **retire table, reseed 24 rows as template** (D-3) | 24 rows → template; the 6 canonical rows reconciled into them (all 6 codes already present, not copied) | template rows `entity_id IS NULL`; `UNIQUE (entity_id, account_code)`; type CHECK `asset\|liability\|income\|expense`; `parent_code` added on the `app` side |
| `accounting.tax_period` | `accounting.tax_period` | recreate + reseed | **4 rows** preserved, hash-checked | `tenant_id` + `entity_id` NOT NULL, FK, FORCE RLS; overlap constraint per entity |
| `accounting.tax_regime` | `accounting.tax_regime` | recreate | 0 rows | `entity_id` (from `company_id`), enum `usn_income·usn_income_expense·osno·psn`, `valid_from`/`valid_to`, **`UNIQUE (entity_id) WHERE is_active`** (D-4) |
| `accounting.tax_policy`, `tax_policy_version`, `tax_rule` | same names | recreate | 0 rows | tenant + entity, FK, FORCE RLS |
| `accounting.ledger_entry`, `ledger_line` | views `accounting.v_ledger_entry`, `v_posting_leg` over `app` | **retire tables** (ADR-056: no second ledger) | 0 rows | read-only views; no grants beyond SELECT |
| `accounting.accounting_event`, `accounting_batch`, `accounting_decision`, `approval_workflow`, `control_action`, `decision_explanation`, `event_document`, `event_transaction`, `posting_batch`, `posting_decision_link`, `recognition_snapshot`, `reconciliation_explanation`, `reconciliation_gap`, `reconciliation_item`, `reconciliation_match`, `reconciliation_run`, `report_audit_finding`, `report_audit_result`, `report_cell`, `report_draft`, `report_template`, `report_template_version`, `submission_package`, `system_state`, `system_metrics_snapshot`, `tax_assignment`, `tax_explanation`, `tax_register`, `tax_register_entry` (29 tables) | same names | recreate (0 rows each) | 0 rows; no loss | `tenant_id` + `entity_id` NOT NULL, FK to `accounting_entity`, FORCE RLS with restrictive tenant **and** entity policies, `tenant_id`-leading index |
| `accounting.v_entity_balance` | view | **create** | n/a | derives from `app.posting_legs`; SELECT for the runtime role |
| — (created at runtime by `backend/accounting/orchestrator/execution_budget.py`, absent from the database today) | `accounting.execution_budget_reservation` | **create from DDL (no runtime DDL)** | none | as every accounting table |

## 3. `app` — CRM, operational domain, D9 Core

### 3.1 CRM and operational tables — keep (49)

| Current | Target | Action | Data preservation | Integrity / RLS |
|---|---|---|---|---|
| `clients`, `client_preferences`, `client_qualification_history`, `counterparties`, `deals`, `deal_parties`, `deal_slas`, `deal_timeline_events`, `deal_workflow_instances`, `deal_document_packages`, `documents`, `document_versions`, `document_access_grants`, `document_class_schemas`, `document_requirements`, `extracted_data_records`, `extracted_field_items`, `properties`, `property_rights`, `listings`, `cadastral_references`, `tasks`, `task_activities`, `task_reminders`, `interactions`, `notifications`, `invitations`, `teams`, `organizations`, `sla_definitions`, `stage_definitions`, `process_definitions`, `workflow_templates`, `metrics`, `risk_scores`, `relationships`, `delegations`, `feature_flags`, `integration_adapters`, `ai_agents`, `ai_policies`, `ai_actions`, `ai_approval_gates`, `ai_call_log`, `automation_rules`, `automation_execution_logs`, `compliance_check_results`, `consumer_dedup_log`, `knowledge_articles` | same names in `app` | keep | unchanged (`deals` 68, others as inventoried) | existing FORCE RLS + restrictive tenant policy; **`deals` and `documents` receive no `entity_id`** (D-5, frozen) |

### 3.2 D9 Core and financial attribution

| Current | Target | Action | Data preservation | Integrity / RLS |
|---|---|---|---|---|
| `app.ledger_entries` (22 rows) | `app.ledger_entries` | keep, **no column change** | 22 rows untouched | existing immutability + balance triggers; entity derived through `financial_intents` |
| `app.posting_legs` | `app.posting_legs` | keep, **no column change** | unchanged | deferred balance trigger stays; FK to `ledger_entries` |
| `app.financial_intents` | `app.financial_intents` | **keep + `entity_id UUID NOT NULL`** | rows backfilled from tenant → organization → entity where unambiguous; otherwise left for explicit selection | entity FK; resolution server-side; override needs `entity_access` + audit row; `deal_id` validated against the caller's tenant |
| `app.chart_of_accounts` (6 rows) | `app.chart_of_accounts` | keep + **`entity_id` (nullable)** + **`parent_code`**; 24-row template seeded | 6 rows reconciled into the 24-row template: no new codes, spelling and vocabulary are taken from the 24 | `UNIQUE (entity_id, account_code)`; `NULL entity_id` = template readable by every tenant; type CHECK; audit trigger |

### 3.3 Kept with a tenant column added

| Current | Target | Action | Data preservation | Integrity / RLS |
|---|---|---|---|---|
| `app.compliance_audits` (+5 partitions) | `app.compliance_audits` | **retain** + `tenant_id NOT NULL` (D-6) | 0 rows — nothing to backfill | FORCE RLS + restrictive tenant predicate on parent and every partition; tenant-leading index; audit stays |
| `app.agent_tool_calls` (+5 partitions) | `app.agent_tool_calls` | keep + `tenant_id NOT NULL` | 0 rows | as above |

### 3.4 Moved in

| Current | Target | Action | Data preservation | Integrity / RLS |
|---|---|---|---|---|
| `automation.automation_schedules` | `app.automation_schedules` | move (0 rows) | none | tenant RLS |
| `knowledge.graph_nodes` (15), `knowledge.graph_edges` (0) | `app.knowledge_graph_nodes`, `app.knowledge_graph_edges` | move | 15 + 0 rows moved verbatim | tenant RLS |
| `compliance.organization_profiles` (1) | requisites → `accounting.accounting_entity`; remainder dropped | split, then retire | 1 row's requisites preserved in the entity; the rest was not used by code | entity constraints apply |
| `compliance.company_organization_mapping` (1) | — | **retire** | 1 row read before retirement; MVP is 1:1 so no mapping table | had no FKs; nothing to preserve integrity-wise |
| `app.workspaces`, `app.business_ownership`, `app.memberships`, `app.tax_regimes`, `app.tenants` (view) | `app.teams`, `delegations`/`document_access_grants`, `public.organization_members`, `accounting.tax_regime`, `public.tenants` | **retire** | 0, 0, 2, 0, view rows — the 2 `memberships` rows are checked against `organization_members` before retirement | single membership model; single tax model; single tenant name |

## 4. Bindings: `outbox`, `audit`

| Current | Target | Action | Data preservation | Integrity / RLS |
|---|---|---|---|---|
| `outbox.outbox_events` (+5), `outbox_dead_letter`, `outbox.event_dedup`, `outbox.aggregate_sequences`, `outbox.partition_maintenance_log` | same | keep; apply `092` (`action VARCHAR(32)`) | unchanged | existing forced RLS; no redesign |
| `audit.audit_records` (+3) | same | keep; **revoke `UPDATE`/`DELETE` from the runtime role** | unchanged | append-only by privilege + tamper trigger; INSERT/SELECT only |

## 5. Retired schemas

| Current | Target | Action | Data preservation | Integrity / RLS |
|---|---|---|---|---|
| `analytics` | — | drop (0 objects) | none | n/a |
| `knowledge` | — | fold into `app` | after the move | n/a |
| `compliance` | — | fold into `accounting` / drop | requisites preserved | n/a |
| `automation` | — | fold into `app` | 0 rows | n/a |

## 6. Summary of actions

| Action | Count (logical objects) | Notes |
|---|---|---|
| keep unchanged | 61 | CRM/operational, `ledger_entries`, `posting_legs`, outbox, audit |
| keep + columns or policies | 10 | `app.chart_of_accounts`, `app.financial_intents`, `app.compliance_audits`, `app.agent_tool_calls`, and `public.users`, `user_credentials`, `user_sessions`, `user_mfa_devices`, `user_recovery_tokens`, `organization_members` (policies / CHECK only) |
| rebuild + reseed (accounting) | 34 | 28 rows total preserved: 24 chart rows reseeded into `app.chart_of_accounts` as the template, 4 `tax_period` rows reseeded in place |
| create new | 2 | `accounting.accounting_entity`, `accounting.entity_access` |
| move | 4 | `automation_schedules`, `knowledge_graph_nodes`, `knowledge_graph_edges`, `obligations` |
| retire | 13 | `public.companies`, `public.obligations`, `public.knowledge_revisions`, `accounting.chart_of_accounts`, `accounting.ledger_entry`, `accounting.ledger_line`, `app.workspaces`, `app.business_ownership`, `app.memberships`, `app.tax_regimes`, `app.tenants` (view), `compliance.organization_profiles`, `compliance.company_organization_mapping` |
| excluded from MVP, kept | 1 | `public.projection_store` (not retired, D-7) |

Check: 61 + 10 + 34 + 4 + 13 + 1 = 123 live logical objects, plus the 2 new tables created in the target.

Row counts are the acceptance baseline: after each step the counts must match the inventory of 2026-12-02
plus the deliberate additions, and the 24 + 4 accounting rows must match by hash, not by eye.
