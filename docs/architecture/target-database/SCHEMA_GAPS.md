# SCHEMA_GAPS — current state vs target

**Date:** 2026-12-02
**Deliverable:** C of the target-database design pack.
**Owner decisions applied:** D-1 … D-7 (see `DECISION_REQUIRED.md`).
**Reading:** every gap names its evidence in `CURRENT_STATE.md` or a repository path. `Blocks release` means
the target cannot be declared done while the gap exists; it does not mean "fix now" — no DDL is authorized
by this document.

Severity scale: **critical** = breaks tenant/entity isolation, the single-source-of-truth rule, or financial
auditability; **important** = correctness, performance or maintainability with a real failure mode;
**optional** = hygiene, no functional failure today; **obsolete** = structure with no owner that the target
deletes.

## 1. Critical

| ID | Gap | Evidence | Target rule | Blocks release |
|---|---|---|---|---|
| G-01 | The whole `accounting` overlay is outside RLS and outside least privilege: 37 tables, 0 policies, 0 table grants to `realtoros_rls`; only a superuser connection can touch it. | `CURRENT_STATE` §7, §8 | Every accounting table: `tenant_id` + `entity_id` NOT NULL, FORCE RLS with restrictive tenant + entity policies, explicit grants to `realtoros_rls`. | yes |
| G-02 | "Every accounting operation belongs to exactly one Accounting Entity" is not representable: only 10 of 37 accounting tables carry `company_id`; `ledger_line`, `chart_of_accounts`, `tax_rule`, `tax_policy` carry none (verified: `accounting.chart_of_accounts` has no `company_id` — its columns are `id, account_code, account_name, account_type, parent_code, is_active, effective_from, effective_to, created_at`); no FK reaches a legal-entity table except `posting_batch → public.companies`. | `CURRENT_STATE` §6, §11.2; live `information_schema.columns` 2026-12-02 | `accounting.accounting_entity` as the single entity table; `entity_id NOT NULL` on every accounting table with FK. Cardinality 0..1 per organization (D-2), so no placeholder entities are ever needed. | yes |
| G-03 | Two ledger stacks: `app.ledger_entries` + `app.posting_legs` (immutable, balance-checked, 22 rows) and `accounting.ledger_entry` + `accounting.ledger_line` (no triggers, 0 rows). ADR-056 names the `app` pair the single source of truth. | `CURRENT_STATE` §10 D3, §9 | One ledger: `app.ledger_entries` + `app.posting_legs`; `accounting` reads them through views. | yes |
| G-04 | Two charts of accounts with different data **and different shape**: `app.chart_of_accounts` (6 rows: 50, 51, 60, 62, 76, 90; `tenant_id NOT NULL`; no `parent_code`; types `ASSET/LIABILITY/REVENUE`) and `accounting.chart_of_accounts` (24 rows: 01…99 plus the 90.01/90.02/90.03/90.09 subtree; no tenant/entity column at all; `parent_code`; types `asset/liability/income/expense`). | `CURRENT_STATE` §10 D4; both row sets measured 2026-12-02 | One CoA table, entity-scoped: `app.chart_of_accounts` + nullable `entity_id` (`NULL` = template) + `parent_code` + CHECK on `asset\|liability\|income\|expense`; unique `(entity_id, account_code)`. The 24-row set is the template candidate; the 6 canonical rows are reconciled into it and not copied (every one of the six codes already exists in the 24). `accounting.chart_of_accounts` retired (D-3). | yes |
| G-05 | Three legal-entity tables: `app.organizations` (legal requisites, 161 rows), `public.companies` (90 rows), `compliance.organization_profiles` (1 row), bridged by `compliance.company_organization_mapping` (1 row) that has **no foreign keys at all**. | `CURRENT_STATE` §6, §10 D1 | One entity table (`accounting.accounting_entity`); organization keeps identity only; mapping table retired because MVP is 1:1. No automatic entity creation for the 160 unmatched organizations (D-2). | yes |
| G-06 | Two membership models: `public.organization_members` (96 rows, `role_code`, lifecycle) and `app.memberships` (2 rows, `role`, `is_active`, `team_id`). | `CURRENT_STATE` §10 D2 | `public.organization_members` is the only membership; `app.memberships` retired. | yes |
| G-07 | `app.compliance_audits` (+5 partitions) and `app.agent_tool_calls` (+5 partitions) have **no `tenant_id` column**, therefore no RLS and no way to isolate them once populated. | `CURRENT_STATE` §7; live `information_schema.columns`: 0 `tenant_id` in `app.compliance_audits` | `tenant_id UUID NOT NULL` on both parents **and all partitions**, FORCE RLS with the existing restrictive predicate, tenant-leading index. `compliance_audits` is retained, not retired (D-6) and is empty, so the column is added without a backfill guess. | yes |
| G-08 | `audit.audit_records` grants `UPDATE` and `DELETE` to `realtoros_rls`; append-only rests only on the `audit.fn_prevent_audit_tampering` trigger. | `CURRENT_STATE` §8.2 | Grant `INSERT`/`SELECT` only to the runtime role; immutability enforced by privilege *and* trigger. | yes |
| G-09 | **Verified on a live connection 2026-12-02:** the application role `realtoros` is `rolsuper = true`, `rolbypassrls = false`, `SET ROLE` is never issued by the code (`grep -rn "SET ROLE" backend/` → no hits), and `backend/config.py:24` (imported by `backend/main.py:25`) defaults to that role. With `app.current_tenant_id` bound to tenant `ff4d5602-…`, `select count(*) from app.clients` returns **97 rows as `realtoros`** and **0 rows as `realtoros_rls`**. Every RLS policy in the database is bypassed on the application connection. | `CURRENT_STATE` §8.4 (live evidence block) | Runtime connection uses a NOBYPASSRLS role and issues no `SET ROLE`; superuser reserved for migrations; the default DSN in `config.py` is not a superuser and fails closed when unset. | yes |
| G-10 | `accounting.execution_budget_reservation` is created by application code at runtime (`backend/accounting/orchestrator/execution_budget.py:67`), outside DDL, grants and RLS. | `CURRENT_STATE` §4.3 | No runtime DDL; the table is defined in the supported DDL and owned by the accounting context. | yes |
| G-11 | No audit triggers on financial tables: `app.ledger_entries`, `app.posting_legs`, `app.chart_of_accounts` and every `accounting.*` table. Only six entities are audited today (`deals`, `documents`, `memberships`, `organizations`, `financial_intents`, `extracted_data_records`). Entity overrides on `financial_intents` (D-5) must be audited. | `CURRENT_STATE` §9 | Audit triggers on the ledger, posting legs, CoA, accounting events/batches/tax and on `accounting_entity` and `entity_access`. | yes |
| G-12 | `compliance.company_organization_mapping` links a company to an organization with two unique constraints and zero foreign keys. | `CURRENT_STATE` §6 | Retired with the entity consolidation (G-05). | yes |

## 2. Important

| ID | Gap | Evidence | Target rule |
|---|---|---|---|
| G-13 | 48 of the 74 RLS-enabled tables have no index whose leading column is `tenant_id`; every RLS-filtered query scans. | `CURRENT_STATE` §7 | Every RLS table has a `tenant_id`-leading index; accounting adds `entity_id`. |
| G-14 | `public.users`, `public.user_credentials`, `public.user_sessions`, `public.user_mfa_devices`, `public.user_recovery_tokens` have no RLS and full DML for the app role; the tenant boundary for identity is application-code only. | `CURRENT_STATE` §7, §8.3 | Explicit policies (self-row for the session's user; admin read by membership) instead of "open to any role". |
| G-15 | `public.obligations` is financial data keyed by `company_id`, with no `tenant_id`, no RLS, no FK to `public.companies`. | `CURRENT_STATE` §5, §10 | Moves to `accounting.obligation` with `tenant_id` + `entity_id` + RLS. |
| G-16 | `public.projection_store` has no DDL anywhere in the repository (no `.sql`, no legacy revision, no runtime `CREATE TABLE`), 0 rows, and no writer; one reader at `backend/api/routes/knowledge_explorer.py:147`. | `CURRENT_STATE` §4.2, §10 | **Excluded from the MVP target architecture and not physically dropped (D-7).** It therefore has no owner, no RLS and no acceptance test; an MVP route must not depend on it. |
| G-17 | `app.tenants` is a view over `public.tenants` (`canonical_schema_bootstrap.sql:3042`), i.e. a second address for one table. | `CURRENT_STATE` §10 D7 | Dropped; `public.tenants` is the only name. |
| G-18 | Two revision stores: `app.knowledge_revisions` (tenant-scoped, RLS) and `public.knowledge_revisions` (legacy, no tenant, no RLS). | `CURRENT_STATE` §10 D6 | `app.knowledge_revisions` only. |
| G-19 | Two tax-regime models: `app.tax_regimes` (tenant-scoped, 0 rows) and `accounting.tax_regime` (0 rows, plus `tax_policy`, `tax_policy_version`, `tax_rule`). The value space already exists as the enum `tax_regime_type` = `usn_income, usn_income_expense, osno, psn`; live data holds `USN_INCOME` on all 161 organizations and a stray `USN` in `public.companies`. | `CURRENT_STATE` §10 D5; live queries 2026-12-02 | Tax lives in `accounting`; `app.tax_regimes` retired. Keep the four existing codes, do not auto-map `USN`, keep effective-date history, enforce at most one active regime per entity (D-4). |
| G-20 | `outbox.partition_maintenance_log.action` is `VARCHAR(16)` although `092` requires `VARCHAR(32)` and `fn_retire_partition` writes a 19-character action; 092 was never applied to this database. | `CURRENT_STATE` §4.1 | 092 applied; the maintenance function's contract matches the column. |
| G-21 | Money has no single attribution point. `app.deals` and `app.documents` carry `tenant_id` only (no `organization_id`, no `entity_id` by design, and both are frozen), while `app.financial_intents` — the object that precedes every posting — carries `tenant_id` and `deal_id` but **no `entity_id`**. Today, attribution is a convention (`uq_organizations_tenant`) and nothing enforces it. | `CURRENT_STATE` §11.4; live `information_schema.columns` | `entity_id UUID NOT NULL` on `app.financial_intents` (the attribution point), resolved server-side through tenant → organization → entity and only while that path is unambiguous; otherwise explicit selection; overrides need `accounting.entity_access` plus an audit record. **No `entity_id` on `app.deals` / `app.documents`** (D-5). |
| G-22 | On 70 tables the same predicate is declared twice (`tenant_isolation_allow` PERMISSIVE + `tenant_isolation_hard` RESTRICTIVE). Harmless today, but two places to edit and an invitation to drop the wrong one. | `CURRENT_STATE` §7 | One RESTRICTIVE tenant policy per table. |
| G-23 | `organization_members.role_code` is a free `VARCHAR(50)` with no CHECK; the database holds `agent`, `admin`, `viewer`, `manager` — no `owner`, no `accountant`. | `CURRENT_STATE` §5, verified by query | Constrain to the known codes (no new codes introduced) and keep unknown-code handling fail-closed. |
| G-24 | Three schemas with no owner and almost no content: `analytics` (0 objects), `automation` (1 table), `compliance` (2 tables); `knowledge` holds 2 tables that are ordinary tenant-scoped domain data. | `CURRENT_STATE` §3 | Folded into `app` / `accounting`; `analytics` dropped. |
| G-25 | Two unused member-grouping models: `app.workspaces` (0 rows) and `app.business_ownership` (0 rows) alongside `app.teams` (0 rows). | `CURRENT_STATE` §10 D9 | `app.teams` only. |
| G-33 | Entity resolution is not validated: `app.financial_intents.deal_id` is not checked against the caller's tenant before an entity is derived from it, so a foreign deal id could resolve to a valid entity of another tenant. | `backend/` intent writers; live columns | The resolver checks tenant first, then organization, then entity; a foreign `deal_id` is a 404/403 before any entity is computed. |
| G-34 | At most one active tax regime per entity is not enforced anywhere: `accounting.tax_regime` has `is_active` but no partial unique index, and has never held a row. | live `\d accounting.tax_regime` | `UNIQUE (entity_id) WHERE is_active` (and the same shape per tenant if a tenant-wide default is ever added). |
| G-35 | The least-privilege role cannot actually serve the application as-is: `realtoros_rls` has `USAGE` on every schema but **0 table grants in `accounting`**, no credential, and no connection pool configured for it. | `CURRENT_STATE` §8; live `has_table_privilege` counts | A least-privilege runtime role (not a superuser, no `SET ROLE` escalation) with explicit DML/sequence/function grants per schema, provisioned from the Vault; the superuser stays for migrations only. |

## 3. Optional

| ID | Gap | Evidence | Note |
|---|---|---|---|
| G-26 | 182 indexes that are not constraint-backed, with repeated identical column sets across tables (`btree(id)`, `btree(created_at)`, `btree(deal_id)`, …). | `CURRENT_STATE` §2 | Prune only with a usage baseline; `pg_stat_user_indexes` on this database has no meaningful history, so "unused" cannot be proven now. |
| G-27 | 30 tables use `deleted_at` soft delete with a RESTRICTIVE `tenant_read_not_deleted` policy — consistent, no action. | `CURRENT_STATE` §7 | Keep. |
| G-28 | 34 of 37 accounting tables are empty (28 rows total: 24 CoA + 4 tax periods). | `CURRENT_STATE` §5 | No data loss risk from redesign; the tables are kept because the feature is planned, not because the data needs them. The 28 rows are preserved and reseeded, not discarded (D-1). |

## 4. Obsolete

| ID | Object | Why obsolete |
|---|---|---|
| G-29 | `public.alembic_version` | Legacy-chain bookkeeping; the canonical path is DDL-based. Keep as history, never as truth. |
| G-30 | `backend/accounting/ddl/accounting_full_schema.sql` | Stale partial copy (9 of 37 tables) that disagrees with the live definitions; it is a trap for the next reader. |
| G-31 | `app.workspaces`, `app.business_ownership`, `app.memberships`, `app.tax_regimes`, `app.tenants` (view), `public.companies`, `public.obligations`, `public.knowledge_revisions`, `compliance.*`, `knowledge.*`, `automation.*`, `accounting.ledger_entry`, `accounting.ledger_line`, `accounting.chart_of_accounts` | Superseded by a single owner per business entity (§4 of `TARGET_SCHEMA`). `app.financial_intents`, `app.compliance_audits` and `public.projection_store` are **not** on this list: kept, retained and excluded-but-kept respectively (D-5, D-6, D-7). |
| G-32 | `analytics` schema | Declared, never populated, no owner. |

## 5. What blocks the target being declared done

The target is complete only when G-01 … G-12 are closed and verified on a database created from scratch by
the supported DDL path — not by replaying the legacy chain. G-13, G-14, G-20 and G-21 are the four important
gaps that carry a real failure mode (performance, identity isolation, partition maintenance, attribution) and
should be closed in the same step as the critical ones; G-33, G-34 and G-35 belong to the same step because
they are the runtime and data-integrity half of the entity/tax decision. The rest can follow.

No item above is fixed by this document. Gaps that cannot be resolved without the Owner are in
`DECISION_REQUIRED.md`; objects and their target homes are in `OBJECT_MAPPING.md`.
