# CURRENT_STATE — RealtorOS development database inventory

**Date:** 2026-12-02
**Database:** `realtoros` on `127.0.0.1:5432` (PostgreSQL 18.6), 19 MB — the database the application config points at by default (`backend/config.py:24`).
**Mode:** read-only. No DDL, no migrations, no writes. Nothing in this document was changed by the audit.
**Deliverable:** A of the target-database design pack.

## 1. Method and evidence

Queries were run with `psql` against `pg_namespace`, `pg_class`, `pg_attribute`/`information_schema.columns`,
`pg_constraint`, `pg_indexes`, `pg_policy`/`pg_policies`, `pg_roles`, `aclexplode(namespace.nspacl)`,
`information_schema.role_table_grants`, `information_schema.triggers`, `pg_proc`, `pg_inherits`,
`pg_stat_user_tables`. Full dumps were kept outside the repository (scratch directory, not committed).
Provenance was established by matching every live object name against:

- `backend/migrations/ddl/canonical_schema_bootstrap.sql` — 105 `CREATE TABLE IF NOT EXISTS` (frozen canonical DDL);
- `backend/migrations/ddl/090..093_*.sql` — supported add-on DDL (role/function/log/settings only, no tables);
- `backend/migrations/legacy_archive/*.py` — the archived Alembic chain (40 table-creating revisions);
- `backend/migrations/versions/001_canonical_schema_baseline.py` — the single stamped head;
- `backend/accounting/ddl/accounting_full_schema.sql` — accounting DDL file referenced by application docs;
- `backend/**/*.py` — runtime `CREATE TABLE` statements.

Row counts are `pg_stat_user_tables.n_live_tup` (stats reset was never run on this DB). They are indicative,
not exact, and are used only to separate "empty structure" from "structure in use".

## 2. Totals

| Object kind | Count |
|---|---|
| Schemas (non-system) | 9 |
| Tables (145 regular + partitioned parents) | 145 |
| Partitioned parents | 6 |
| Views | 1 (`app.tenants`) |
| Columns | 1 651 |
| Primary keys | 145 |
| Foreign keys | 253 |
| Unique constraints | 30 |
| CHECK constraints | 178 |
| NOT NULL constraints | 1 163 |
| Indexes | 357 (≈182 are not constraint-backed) |
| RLS-enabled tables | 74, all with `FORCE ROW LEVEL SECURITY` |
| RLS policies | 190 |
| Tables with any RLS | 74 of 145 |
| Trigger bindings | 69 over 8 distinct trigger functions |
| Non-extension functions | 22 (16 `app`, 5 `outbox`, 1 `audit`) |
| Extension functions | 168 (`vector` 118, `pgcrypto` 37, `uuid-ossp` 10, `plpgsql` 3) |
| Login roles | 4 (`realtoros`, `realtoros_rls`, `ubuntu`, plus non-login `outbox_definer`) |

## 3. Schemas

| Schema | Owner | Tables | RLS | Policies | Origin |
|---|---|---|---|---|---|
| `public` | `pg_database_owner` | 14 | none | 0 | canonical (11) + legacy Alembic (2) + unknown (1) |
| `app` | `realtoros` | 75 (incl. 1 view) | 61 force-RLS, 14 none | 151 | canonical only |
| `accounting` | `realtoros` | 37 | **none** | **0** | legacy Alembic only |
| `outbox` | `realtoros` | 10 | 7 force-RLS, 3 none | 21 | canonical |
| `audit` | `realtoros` | 4 | 4 force-RLS | 12 | canonical |
| `knowledge` | `realtoros` | 2 | 2 force-RLS | 6 | canonical |
| `compliance` | `realtoros` | 2 | none | 0 | canonical |
| `automation` | `realtoros` | 1 | none | 0 | canonical |
| `analytics` | `realtoros` | **0** | — | — | canonical schema declaration only |

An `outbox_archive` schema exists only in scratch databases (`co6_maint_v2`, `co6_mode1`). It does **not**
exist in `realtoros`; nothing in the design below depends on it.

## 4. Provenance of every table

### 4.1 Canonical bootstrap (105 tables) — `canonical_schema_bootstrap.sql`

`public` (11): `tenants`, `users`, `user_credentials`, `user_sessions`, `user_mfa_devices`,
`user_recovery_tokens`, `organization_members`, `tenant_configurations`, `system_settings`, `companies`,
`obligations`.

`app` (75, including the `app.tenants` view): `agent_tool_calls` (+5 partitions), `ai_actions`, `ai_agents`,
`ai_approval_gates`, `ai_call_log` (+5 partitions), `ai_policies`, `automation_execution_logs`,
`automation_rules`, `business_ownership`, `cadastral_references`, `chart_of_accounts`, `clients`,
`client_preferences`, `client_qualification_history`, `compliance_audits` (+5 partitions),
`compliance_check_results`, `consumer_dedup_log`, `counterparties`, `deal_document_packages`, `deal_parties`,
`deal_slas`, `deal_timeline_events`, `deal_workflow_instances`, `deals`, `delegations`, `document_access_grants`,
`document_class_schemas`, `document_requirements`, `document_versions`, `documents`, `extracted_data_records`,
`extracted_field_items`, `feature_flags`, `financial_intents`, `integration_adapters`, `interactions`,
`invitations`, `knowledge_articles`, `knowledge_revisions`, `ledger_entries`, `listings`, `memberships`,
`metrics`, `notifications`, `organizations`, `posting_legs`, `process_definitions`, `properties`,
`property_rights`, `relationships`, `risk_scores`, `sla_definitions`, `stage_definitions`, `task_activities`,
`task_reminders`, `tasks`, `tax_regimes`, `teams`, `tenants` (view), `workflow_templates`, `workspaces`.

`outbox` (10): `aggregate_sequences`, `event_dedup`, `outbox_dead_letter`, `outbox_events` (+5 partitions),
`partition_maintenance_log`.

`audit` (4): `audit_records` (+3 partitions).

`knowledge` (2): `graph_nodes`, `graph_edges`.

`compliance` (2): `organization_profiles`, `company_organization_mapping`.

`automation` (1): `automation_schedules`.

Supported add-on DDL `090`–`093` creates no tables. `092` widens `outbox.partition_maintenance_log.action`
to `VARCHAR(32)`; **the live column is still `VARCHAR(16)`**, i.e. 092 was never applied to this database
(verified: `information_schema.columns.character_maximum_length = 16`). This is the known open defect
(`fn_retire_partition` writes a 19-character action name) and it is still present here.

### 4.2 Legacy Alembic (40 tables created; 37 still live in `accounting` + 3 in `public`)

- `accounting.*` — 37 tables, all from the archived chain (`026` schema, `029` ledger, `031`/`033` tax,
  `032` reporting, `034` control plane, `063` document intake): `accounting_batch`, `accounting_decision`,
  `accounting_event`, `approval_workflow`, `chart_of_accounts`, `control_action`, `decision_explanation`,
  `event_document`, `event_transaction`, `ledger_entry`, `ledger_line`, `posting_batch`,
  `posting_decision_link`, `recognition_snapshot`, `reconciliation_explanation`, `reconciliation_gap`,
  `reconciliation_item`, `reconciliation_match`, `reconciliation_run`, `report_audit_finding`,
  `report_audit_result`, `report_cell`, `report_draft`, `report_template`, `report_template_version`,
  `submission_package`, `system_metrics_snapshot`, `system_state`, `tax_assignment`, `tax_explanation`,
  `tax_period`, `tax_policy`, `tax_policy_version`, `tax_regime`, `tax_register`, `tax_register_entry`,
  `tax_rule`.
- `public.alembic_version` — stamped `001_canonical_schema_baseline`.
- `public.knowledge_revisions` — `064_bootstrap_knowledge_revisions.py:42`.
- `public.projection_store` — **no DDL anywhere in the repository** (no `.sql`, no legacy revision, no
  runtime `CREATE TABLE`); only code that reads it (`backend/api/routes/knowledge_explorer.py:147`).
  Classified **unknown origin / direct development DB change**.

One legacy-created table is no longer live: `accounting.migration_068_onboarding_audit`.

`backend/accounting/ddl/accounting_full_schema.sql` re-declares only 9 of the 37 live accounting tables
(`tax_regime`, `tax_period`, `accounting_batch`, `accounting_event`, `accounting_decision`,
`decision_explanation`, `recognition_snapshot`, `event_transaction`, `event_document`) and does **not**
match the live definitions of `chart_of_accounts`, `ledger_entry`, `ledger_line`, `control_action`,
`approval_workflow`. It is a stale partial copy, not the source of the live schema.

### 4.3 Runtime-created

`backend/accounting/orchestrator/execution_budget.py:67` runs
`CREATE TABLE IF NOT EXISTS accounting.execution_budget_reservation (...)` at runtime. That table does not
currently exist in `realtoros`; the first call that hits the budget guard will create an unversioned,
ungranted, un-RLS'd table inside the accounting schema.

### 4.4 Direct development-DB changes

- `public.projection_store` — created outside all DDL (§4.2).
- `outbox.partition_maintenance_log.action` still `VARCHAR(16)`, i.e. 092 not applied although its defect
  is known (a missing change, not an applied one).

No other live object is unaccounted for: 105 canonical + 37 legacy-accounting + 3 legacy-public = 145.

## 5. Table inventory (rows, RLS mode)

`force` = `relrowsecurity AND relforcerowsecurity`; `rls` = enabled only; `-` = none.

### public — 14
`alembic_version(1,-)` `companies(90,-)` `knowledge_revisions(0,-)` `obligations(0,-)`
`organization_members(96,-)` `projection_store(0,-)` `system_settings(0,-)` `tenant_configurations(1,-)`
`tenants(666,-)` `user_credentials(2,-)` `user_mfa_devices(0,-)` `user_recovery_tokens(0,-)`
`user_sessions(0,-)` `users(692,-)`

### app — 75 (incl. view)
`agent_tool_calls(0,-)` `agent_tool_calls_default(0,-)` `agent_tool_calls_y2026m11(0,-)`
`agent_tool_calls_y2026m12(0,-)` `agent_tool_calls_y2027m01(0,-)` `agent_tool_calls_y2027m02(0,-)`
`ai_actions(0,force)` `ai_agents(0,force)` `ai_approval_gates(0,force)` `ai_call_log(0,force)`
`ai_call_log_default(0,force)` `ai_call_log_y2026m11(0,force)` `ai_call_log_y2026m12(0,force)`
`ai_call_log_y2027m01(0,force)` `ai_call_log_y2027m02(0,force)` `ai_policies(0,force)`
`automation_execution_logs(0,force)` `automation_rules(0,force)` `business_ownership(0,force)`
`cadastral_references(0,force)` `chart_of_accounts(6,force)` `clients(97,force)`
`client_preferences(0,force)` `client_qualification_history(0,force)` `compliance_audits(0,-)`
`compliance_audits_default(0,-)` `compliance_audits_y2026m11(0,-)` `compliance_audits_y2026m12(0,-)`
`compliance_audits_y2027m01(0,-)` `compliance_audits_y2027m02(0,-)` `compliance_check_results(0,force)`
`consumer_dedup_log(21,force)` `counterparties(0,force)` `deal_document_packages(4,force)`
`deal_parties(12,force)` `deal_slas(4,force)` `deal_timeline_events(3,force)` `deal_workflow_instances(0,force)`
`deals(68,force)` `delegations(0,force)` `document_access_grants(0,force)` `document_class_schemas(9,-)`
`document_requirements(4,-)` `document_versions(3,force)` `documents(3,force)` `extracted_data_records(0,force)`
`extracted_field_items(0,force)` `feature_flags(4,force)` `financial_intents(0,force)`
`integration_adapters(0,force)` `interactions(0,force)` `invitations(0,force)` `knowledge_articles(0,force)`
`knowledge_revisions(0,force)` `ledger_entries(22,force)` `listings(0,force)` `memberships(2,force)`
`metrics(0,force)` `notifications(0,force)` `organizations(161,force)` `posting_legs(0,force)`
`process_definitions(1,force)` `properties(284,force)` `property_rights(0,force)` `relationships(0,force)`
`risk_scores(0,force)` `sla_definitions(0,force)` `stage_definitions(6,force)` `task_activities(0,force)`
`task_reminders(0,force)` `tasks(0,force)` `tax_regimes(0,force)` `teams(0,force)` `tenants(0,view)`
`workflow_templates(0,force)` `workspaces(0,force)`

### accounting — 37 (no RLS anywhere, 28 rows total)
`accounting_batch(0)` `accounting_decision(0)` `accounting_event(0)` `approval_workflow(0)`
`chart_of_accounts(24)` `control_action(0)` `decision_explanation(0)` `event_document(0)`
`event_transaction(0)` `ledger_entry(0)` `ledger_line(0)` `posting_batch(0)` `posting_decision_link(0)`
`recognition_snapshot(0)` `reconciliation_explanation(0)` `reconciliation_gap(0)` `reconciliation_item(0)`
`reconciliation_match(0)` `reconciliation_run(0)` `report_audit_finding(0)` `report_audit_result(0)`
`report_cell(0)` `report_draft(0)` `report_template(0)` `report_template_version(0)` `submission_package(0)`
`system_metrics_snapshot(0)` `system_state(0)` `tax_assignment(0)` `tax_explanation(0)` `tax_period(4)`
`tax_policy(0)` `tax_policy_version(0)` `tax_regime(0)` `tax_register(0)` `tax_register_entry(0)` `tax_rule(0)`

### outbox — 10
`aggregate_sequences(166,-)` `event_dedup(0,-)` `outbox_dead_letter(9,force)` `outbox_events(0,force)`
`outbox_events_default(0,force)` `outbox_events_y2026m11(57,force)` `outbox_events_y2026m12(0,force)`
`outbox_events_y2027m01(0,force)` `outbox_events_y2027m02(0,force)` `partition_maintenance_log(0,-)`

### audit — 4
`audit_records(0,force)` `audit_records_default(0,force)` `audit_records_y2026q4(1438,force)`
`audit_records_y2027q1(0,force)`

### knowledge / compliance / automation / analytics
`knowledge.graph_edges(0,force)` `knowledge.graph_nodes(15,force)`
`compliance.company_organization_mapping(1,-)` `compliance.organization_profiles(1,-)`
`automation.automation_schedules(0,-)`
`analytics` — empty schema.

## 6. Keys, constraints and relationships

- 253 foreign keys: `app` 193, `accounting` 34, `public` 14, `outbox` 6, `audit` 4, `knowledge` 2,
  `compliance` **0**, `automation` **0**.
- Cross-schema FK edges: `app → public` 134 (79 to `public.users`, 55 to `public.tenants`),
  `audit → public` 4, `outbox → public` 6, `public → app` 1 (`organization_members` →
  `app.organizations`), `accounting → public` **1** (`posting_batch` → `public.companies`).
- `accounting` is otherwise externally disconnected: no FK from any accounting table to `app.*`, and
  `accounting.ledger_line → accounting.ledger_entry → accounting.ledger_entry.company_id` carries no FK
  to `public.companies`.
- `compliance.company_organization_mapping` has 2 unique constraints and **no foreign keys**: its
  `company_id` and `organization_id` are unenforced integers/UUIDs.
- **Corrected fact (2026-12-02):** `accounting.chart_of_accounts` has **no `company_id`** and no entity
  reference of any kind. Its columns are `id, account_code, account_name, account_type, parent_code,
  is_active, effective_from, effective_to, created_at` (`information_schema.columns`). The table that does
  carry `company_id` is `accounting.tax_regime`. An earlier revision of `DECISION_REQUIRED.md` attributed
  `company_id` to the chart of accounts; that was wrong and is fixed there.
- The two charts are not the same shape: `app.chart_of_accounts` has `tenant_id NOT NULL` and no
  `parent_code` (6 rows: 50, 51, 60, 62, 76, 90), while `accounting.chart_of_accounts` has no tenant at all
  and does have `parent_code` (24 rows: 01 … 99 plus 90.01/90.02/90.03/90.09). Their type vocabularies also
  differ (`ASSET/LIABILITY/REVENUE` vs `asset/liability/income/expense`).
- Every live table has a primary key. No table lacks one.
- `public.companies` has no unique constraint on `inn`/`ogrn`; 90 rows, 0 duplicates cannot be ruled out
  by the DB.

## 7. RLS: what is protected and what is not

Enabled + forced on 74 tables: 61 `app`, 7 `outbox`, 4 `audit`, 2 `knowledge`.

Policy pattern (all `TO public`, i.e. any role that reaches the table), counts as the catalog reports them:
- `tenant_isolation_allow` — PERMISSIVE, `ALL`, `(tenant_id = app.require_tenant_id())` — 70 declarations
  (`app` 61, `outbox` 7, `knowledge` 2);
- `tenant_isolation_hard` — RESTRICTIVE, same predicate — 74 declarations (`app` 61, `outbox` 7, `audit` 4,
  `knowledge` 2). On the 70 tables that carry both, it is the same predicate twice — redundant, not harmful;
- `tenant_read_not_deleted` — RESTRICTIVE, `SELECT`, `(deleted_at IS NULL)` — 30 declarations
  (`app` 28, `knowledge` 2);
- `outbox_definer_cross_tenant_access` (7), `audit_read_allow` (4) / `audit_append_allow` (4),
  `p_consumer_dedup_tenant_isolation` (1).

`app.require_tenant_id()` is `SECURITY DEFINER`, `STABLE`, `SET search_path TO pg_catalog, pg_temp`; it reads
`app.current_tenant_id` and raises on a malformed value. An unset GUC yields `NULL`, so the predicate is
`tenant_id = NULL` → false. That is fail-closed for reads and blocks inserts. Correct as designed.

**Tables with no RLS and no tenant column at all:**
- `app.compliance_audits` (+ 5 partitions) — columns key off `deal_id` only; no `tenant_id`. 0 rows today,
  but any role that can reach the table can read every tenant's compliance audits once written.
- `app.agent_tool_calls` (+ 5 partitions) — same shape, no `tenant_id`.
- `app.document_class_schemas` (9 rows), `app.document_requirements` (4 rows) — global catalogs by design,
  but they live in the tenant-scoped `app` schema.

**Whole schemas with no RLS:** `accounting` (37 tables), `compliance` (2), `automation` (1),
`public` (14, including `users`, `user_credentials`, `user_sessions`). `public` is unprotected by design
(identity is global), but nothing limits a compromised application connection from reading all identities.

**No index supports the tenant predicate on 48 of the 74 RLS tables** (no index where `tenant_id` leads);
26 have one.

## 8. Roles and grants

| Role | super | bypassrls | login | Notes |
|---|---|---|---|---|
| `realtoros` | **yes** | no | yes | application connection per `backend/config.py:24` — **superuser bypasses all RLS** |
| `realtoros_rls` | no | no | yes | least-privilege role |
| `outbox_definer` | no | yes | no | owner of outbox definer functions |
| `ubuntu` | yes | no | yes | machine admin |

Schema ACLs: `accounting` = `realtoros_rls: USAGE` only (owner `realtoros`);
`public` additionally grants `USAGE` to `PUBLIC`.

Table grants for `realtoros_rls`: `app` 76 tables DML, `audit` 4, `outbox` 10, `public` 14, **`accounting`
0 tables**. No default privileges (`pg_default_acl` empty).

Consequences, all verified in the catalog:
1. `realtoros_rls` cannot read or write a single accounting table — the accounting context is only
   reachable through the superuser connection, which bypasses RLS.
2. `realtoros_rls` holds `UPDATE`/`DELETE` on `audit.audit_records`; append-only-ness rests solely on
   `audit.fn_prevent_audit_tampering` triggers.
3. `public.users`, `public.user_credentials`, `public.user_sessions` have no RLS and full DML for the
   application role — tenant boundary for identity is enforced only in application code.

### 8.4 Live identity check — 2026-12-02

Read-only, on the connection the application uses by default (`backend/config.py:24`, imported by
`backend/main.py:25`; `realtoros` on the local
database); no credentials captured in this document.

```
current_user | realtoros        session_user | realtoros
rolsuper     | true             rolbypassrls | false
current_setting('role')         | <none>      (no `SET ROLE` in backend/ — grep, 0 hits)
search_path                     | "$user", public
```

Behavioural proof that this is not a theoretical concern — the **same session and the same
`app.current_tenant_id`**, tenant `ff4d5602-edd8-4c7a-8884-dde97ee19df1`:

| Connection used | `select count(*) from app.clients` | Meaning |
|---|---|---|
| `realtoros` (superuser — what the app connects as) | **97** | every tenant's rows |
| `SET LOCAL ROLE realtoros_rls` (same GUC) | **0** | policies work correctly |

`app.clients` holds 97 rows across 666 tenants, so 97 is the unfiltered table. The policies are correct;
the privilege defeats them. This is the **first** runtime gap to close (G-09).

## 9. Functions and triggers

Application functions: `app.require_tenant_id()`, `app.bind_session(uuid,uuid,text)` (+ a 2-argument
wrapper), `app.fn_audit_entity_changes(uuid)`, `app.fn_touch_updated_at()`,
`app.fn_prevent_ledger_mutation()`, `app.fn_verify_ledger_balance()`,
`app.fn_enforce_extraction_verification_invariants()`, `app.fn_sync_extracted_canonical_columns()`,
`app.fn_validate_extraction_payload()`, and the accounting/outbox helper set (5 in `outbox`, incl.
`outbox.mark_published`, `outbox.fn_retire_partition`; 1 in `audit`,
`audit.fn_prevent_audit_tampering`).

Trigger coverage that matters:
- Ledger integrity: `app.ledger_entries` and `app.posting_legs` are immutable on UPDATE/DELETE
  (`trg_ledger_entries_immutable`, `trg_posting_legs_immutable`) and balance-checked on INSERT
  (`trg_verify_ledger_balance_deferred`, deferred constraint trigger). Accounting tables have no equivalent.
- Entity audit: `app.fn_audit_entity_changes` is bound for exactly six entities — `deals`, `documents`,
  `memberships`, `organizations`, `financial_intents`, `extracted_data_records`. `clients`, `properties`,
  `ledger_entries`, `posting_legs` and every accounting table are **not** audited.
- 33 bindings of `app.fn_touch_updated_at()`.
- `audit.audit_records` is protected by `audit.fn_prevent_audit_tampering` on the parent and partitions.

## 10. Duplicate, obsolete and apparently unused structures

Duplicates (same business entity modelled twice):

| # | Pair | Evidence |
|---|---|---|
| D1 | `app.organizations` (161 rows, legal requisites, tenant-scoped) vs `public.companies` (90 rows, legal requisites, global) vs `compliance.organization_profiles` (1 row) | three legal-entity tables; bridged by `compliance.company_organization_mapping` with no FKs |
| D2 | `public.organization_members` (96 rows, `role_code`, lifecycle) vs `app.memberships` (2 rows, `role`, `is_active`) | two membership models |
| D3 | `app.ledger_entries` (22) + `app.posting_legs` (0) vs `accounting.ledger_entry` (0) + `accounting.ledger_line` (0) | two ledger stacks; ADR-056 names the `app` pair canonical |
| D4 | `app.chart_of_accounts` (6) vs `accounting.chart_of_accounts` (24) | two charts of accounts |
| D5 | `app.tax_regimes` (0) vs `accounting.tax_regime` / `tax_policy` (0) | two tax-regime models |
| D6 | `app.knowledge_revisions` (0) vs `public.knowledge_revisions` (0) | two revision stores |
| D7 | `app.tenants` (view) vs `public.tenants` | `canonical_schema_bootstrap.sql:3042`, `CREATE OR REPLACE VIEW app.tenants AS SELECT * FROM public.tenants` |
| D8 | `accounting` DDL in `accounting_full_schema.sql` (9 tables) vs live legacy definitions | definitions diverge |
| D9 | `app.workspaces` (0) vs `app.teams` (0) vs `public.organization_members` | three ways to group members |

Empty-but-structural (0 rows; kept or retired is a design call): the whole `accounting` overlay except
`chart_of_accounts` and `tax_period` (28 rows total), `app.posting_legs`, `app.financial_intents`,
`app.tax_regimes`, `app.workspaces`, `app.business_ownership`, `app.metrics`, `app.risk_scores`,
`automation.automation_schedules`, `public.obligations`, `public.projection_store`.

Obsolete / unknown:
- `public.projection_store` — no DDL in the repository; unknown origin.
- `public.alembic_version` — legacy-chain bookkeeping, retained only as history.
- `analytics` — empty schema, no objects, no grants beyond USAGE.
- `accounting.migration_068_onboarding_audit` — created by the legacy chain, no longer present.

## 11. Integrity issues visible directly in the catalog

1. `accounting` has 37 tables, 0 RLS policies, 0 table grants to the least-privilege role, and exactly
   1 FK to the rest of the database (`posting_batch → public.companies`).
2. Only 10 of 37 accounting tables carry `company_id` at all; `ledger_line`, `ledger_entry`'s line side,
   `chart_of_accounts`, `tax_rule`, `tax_policy` do not. "Every accounting operation belongs to exactly
   one Accounting Entity" is not representable in the current schema.
3. `compliance.company_organization_mapping` has no FK to either side.
4. `app.deals` has `tenant_id` but no `organization_id`; attribution to a legal entity is by convention
   (`uq_organizations_tenant`) only.
5. 48 of 74 RLS tables have no tenant-leading index.
6. `outbox.partition_maintenance_log.action` is `VARCHAR(16)` while `092` requires `VARCHAR(32)`.
