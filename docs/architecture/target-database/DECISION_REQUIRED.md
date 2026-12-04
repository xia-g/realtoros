# DECISION_REQUIRED → DECISIONS APPROVED

**Date:** 2026-12-02
**Deliverable:** D of the target-database design pack.
**Status:** D-1 … D-7 answered by the Owner on 2026-12-02. Answers are recorded verbatim in substance; no
implementation, DDL, migration, commit or push is authorized by this approval.

Each item below keeps the evidence that produced it, then states the Owner ruling, what it changes in
`TARGET_SCHEMA.md`, and what is still open.

---

## Register

| # | Question | Owner ruling |
|---|---|---|
| D-1 | Rebuild the accounting overlay or migrate in place | **Rebuild.** Preserve and reseed the 24 CoA rows and 4 tax-period rows. |
| D-2 | Accounting Entity for organizations with no company record | **No automatic creation.** One organization may have zero or one Accounting Entity. |
| D-3 | Which chart of accounts, and per entity or per tenant | **Single canonical `app.chart_of_accounts`.** 24-row overlay is the template candidate; reconcile the 6 canonical rows. `accounting.chart_of_accounts` retired. |
| D-4 | Canonical tax-regime value space | **Preserve `usn_income`, `usn_income_expense`, `osno`, `psn`.** Do not auto-map `USN`. Keep effective-date history; at most one active regime per Entity. |
| D-5 | Deal/document attribution to the entity | **Do not add `entity_id` to frozen `app.deals` / `app.documents`.** Mandatory `entity_id` on financial intents; resolve through confirmed unambiguous tenant → organization → entity; otherwise explicit selection; audit overrides. |
| D-6 | Disposition of `app.compliance_audits` | **Retain** with mandatory tenant isolation and RLS. |
| D-7 | `public.projection_store` | **Exclude from MVP target.** Do not physically drop it yet. |

---

## D-1. Rebuild the accounting overlay — APPROVED (rebuild)

**Evidence.** 37 tables in `accounting`, 28 rows in total: 24 `accounting.chart_of_accounts`, 4
`accounting.tax_period`. 34 of 37 tables are empty. The canonical bootstrap creates **no** `accounting.*`
table (`grep -c "CREATE TABLE .*accounting\." canonical_schema_bootstrap.sql` → 0), so "alter" would mean
writing the DDL from zero anyway.

**Ruling.** Drop and recreate the `accounting` schema from target DDL; reseed exactly the 24 CoA rows and
the 4 tax-period rows. `app.ledger_entries`, `app.posting_legs` and every other D9 Core object are not
touched.

**Consequence for the design.** The reseed is a **data migration, not garbage disposal**. "Preserve" means
the 24 rows are exported to a scratch table before any change and re-inserted after, with a row-count and
row-hash comparison as the acceptance check — not "exported and forgotten".

**Open.** What the 4 `tax_period` rows belong to: they have no `tenant_id`/`entity_id` today, so on reseed
each one needs an owner entity. With decision D-2 (no automatic entity creation) they cannot be attributed
unless the corresponding organization is identified first. Tracked as Q-1 below.

---

## D-2. Accounting Entity for organizations without a company record — APPROVED (no auto-creation)

**Evidence (corrected).** `app.organizations` = 161, `public.companies` = 90 (that table has no
`organization_id`), `compliance.company_organization_mapping` = 1 row. So **160** organizations have no
confirmed legal-entity link, not 71 — the earlier figure came from subtracting 90 from 161 and assumed a
1:1 correspondence that does not exist in the data.

**Ruling.** Do not create Accounting Entities automatically. Cardinality is **0..1 entity per organization**,
enforced as `UNIQUE (organization_id)` on a nullable column.

**Consequence for the design.** `entity_id NOT NULL` stays safe on every accounting table, because a row
without an entity simply cannot exist; RLS by entity is not weakened by organizations that have no entity.
An organization without an entity has no accounting context at all — which is the honest state, not a gap
to be papered over with placeholders.

**Open.** 161 organizations have `tax_regime_type = 'USN_INCOME'` and no confirmed requisites. Until an
entity is created for one, no accounting operation is possible for it. That is an operational consequence
of the ruling, not a defect; it needs a UI path (create/confirm entity) before accounting goes live.

---

## D-3. Single chart of accounts — APPROVED (consolidate into `app.chart_of_accounts`)

**Evidence, and a correction to this document's earlier version.** The earlier text claimed
`accounting.chart_of_accounts` "has 24 rows and a `company_id`". **That is false**: its columns are `id,
account_code, account_name, account_type, parent_code, is_active, effective_from, effective_to, created_at`
— no `company_id`, no entity or company reference of any kind (`information_schema.columns`, verified
2026-12-02). The confusion was with `accounting.tax_regime`, which does have `company_id`.

Both row sets, measured:

| | `app.chart_of_accounts` (6) | `accounting.chart_of_accounts` (24) |
|---|---|---|
| tenant/entity | `tenant_id NOT NULL`, all 6 on the zero tenant; no `entity_id` | none |
| hierarchy | no `parent_code` | `parent_code` (90.01/90.02/90.03/90.09 → 90) |
| type vocabulary | `ASSET`, `LIABILITY`, `REVENUE` | `asset`, `liability`, `income`, `expense` |
| codes | 50, 51, 60, 62, 76, 90 | 01, 02, 08, 10, 19, 20, 26, 44, 50, 51, 60, 62, 68, 69, 70, 71, 76, 90, 90.01, 90.02, 90.03, 90.09, 91, 99 |

**Ruling.** One canonical table `app.chart_of_accounts`; the 24-row overlay is the template candidate; the
6 canonical rows are reconciled into it; `accounting.chart_of_accounts` is retired from the target.

**Consequence for the design.** The 24-row set is a superset of the 6 codes, so reconciliation is not a
merge of conflicting codes but of **vocabulary and shape**:
- every one of the 6 codes (50, 51, 60, 62, 76, 90) exists in the 24 with the same number; the canonical
  rows contribute nothing new except a second spelling (`Расчётные счета` vs `Расчетные счета`) — the 24
  spelling wins, the 6 rows are not copied;
- `REVENUE` → `income` (the only vocabulary conflict); `account_type` needs a CHECK on the four target
  values `asset | liability | income | expense`;
- `parent_code` must be added to `app.chart_of_accounts` (the 24 carry a 90.01–90.09 subtree) or the
  subtree collapses — that is a frozen-DDL column addition and needs its own authorization;
- the template is `entity_id IS NULL` rows; an entity's own chart is rows with `entity_id` set, unique on
  `(entity_id, account_code)`. Copying 24 rows per entity is **not** required — settings, analytics and
  balances do not live in the chart.

**Open (accountant sign-off).** Whether the 24-row set is a complete RU working chart (it has no 84
"Нераспределённая прибыль", no 66/67 credits, no 97/98) and whether the 90.0x subtree should be posted to
directly. Tracked as Q-2.

---

## D-4. Tax regime value space — APPROVED (preserve 4 codes, no `USN` mapping)

**Evidence.** The enum `tax_regime_type` already exists with exactly four labels: `usn_income`,
`usn_income_expense`, `osno`, `psn`. Live data: `app.organizations.tax_regime_type` — 161/161
`USN_INCOME` (upper case, not the enum label); `public.companies.tax_regime` — `usn_income` 88, `OSNO` 1,
**`USN` 1**; `accounting.tax_regime` — 0 rows.

**Ruling.** Keep the four existing codes. Do not automatically map `USN`. Preserve effective-date history.
Enforce at most one active regime per Entity.

**Consequence for the design.** `accounting.tax_regime` is migrated, not invented: its columns
(`company_id, regime_type, valid_from, valid_to, settings_json, is_active`) already model history — the
change is `company_id → entity_id` plus a FK to the enum. The at-most-one-active rule is a **partial unique
index** (`UNIQUE (entity_id) WHERE is_active`), which the table does not have today.

**Open.** The single `USN` row in `public.companies` stays unmapped and must be resolved by hand (it is one
row; the ruling forbids guessing which of 6 % / 15 % was meant). 161 organizations carry `USN_INCOME`
without 6 %/15 % distinction, which the schema cannot recover — the split has to be entered per entity.
Tracked as Q-3.

---

## D-5. Entity attribution without touching frozen tables — APPROVED

**Evidence.** `app.deals`: `tenant_id`, no `organization_id`, no `entity_id`. `app.documents`: same.
`app.financial_intents`: `tenant_id`, `deal_id`, no `entity_id`. `app.organizations` has
`UNIQUE (tenant_id)` (`uq_organizations_tenant`). So the only path from an operational row to an entity is
tenant → organization → entity, and it is unambiguous **only while the tenant has exactly one organization
that has an entity**.

**Ruling.** No `entity_id` on `app.deals` or `app.documents`. Mandatory `entity_id` on financial intents.
Resolve through the confirmed unambiguous tenant → organization → entity mapping; otherwise require
explicit selection; audit overrides.

**Consequence for the design.** `app.financial_intents` moves from "retired" to **kept, D9 Core**, gains
`entity_id UUID NOT NULL`, and becomes the single attribution point for money. `app.ledger_entries` and
`app.posting_legs` reach the entity through their intent/batch instead of carrying their own copy — which
also removes the earlier proposal's unauthorised column addition to those two frozen tables.

Resolution predicate, to be implemented server-side (never in the client):
1. `organizations WHERE tenant_id = :tenant` — exactly one row, else explicit selection;
2. `accounting_entity WHERE organization_id = :org` — exactly one row, else explicit selection;
3. the resolved `entity_id` is written into the intent; a caller-supplied value that differs is an
   **override**: it needs `accounting.entity_access` membership plus an `audit.audit_records` entry.

**Open.** The `financial_intents.deal_id` must be validated as belonging to the same tenant (and to the
resolved organization) before its entity is used; today there is no cross-tenant check. Tracked as Q-4.

---

## D-6. `compliance_audits` — APPROVED (retain with RLS)

**Evidence.** 13 columns, none of them `tenant_id` or `entity_id`; only `deal_id`; partitioned
(`y2026m11`, `y2026m12`, `_default`); 0 rows; no RLS.

**Ruling.** Retain, with mandatory tenant isolation and RLS.

**Consequence for the design.** `tenant_id UUID NOT NULL` on the parent **and all 5 partitions**, forced
RLS with the existing restrictive tenant predicate, and a tenant-leading index. Because the table is empty,
the column can be added `NOT NULL` without a backfill guess. `entity_id` is optional here: the audit is
about a deal, and the deal's entity is derivable through the intent; adding a second attribution path would
create the inconsistency D-5 just removed.

---

## D-7. `projection_store` — APPROVED (exclude from MVP, do not drop)

**Evidence.** No DDL anywhere in the repository; lives in `public`; 0 rows; one reader,
`backend/api/routes/knowledge_explorer.py:147`; no writer anywhere.

**Ruling.** Out of the MVP target architecture; not dropped physically.

**Consequence for the design.** The table keeps existing but has no owner, no RLS and no DDL — so it cannot
be part of any acceptance test and must not be described as part of the target. The reader stays as an
environment dependency until the knowledge explorer is either brought into MVP (then it gets DDL,
`tenant_id`, RLS) or removed. Tracked as Q-5, because an MVP route that silently reads an unmanaged table is
a release risk, not a cosmetic one.

---

## Still open after this approval

| # | Question | Default I would apply |
|---|---|---|
| Q-1 | The 4 `accounting.tax_period` rows have no owner column; on reseed, which entity do they belong to? | Seed only after the owning organization is identified; otherwise hold them in the export table. Never assign to the zero tenant. |
| Q-2 | Is the 24-row chart complete for RU reporting, and is the 90.0x subtree postable? Also: `parent_code` / `account_type` CHECK on `app.chart_of_accounts` is a frozen-DDL change needing authorization. | Ship the 24 rows + `parent_code` under a separate DDL authorization, after accountant confirmation. |
| Q-3 | Who resolves the single `USN` company row and the 6 %/15 % split for 161 organizations? | Human data entry per entity; no automatic mapping. |
| Q-4 | Cross-tenant validation of `financial_intents.deal_id` before entity resolution. | Add the check with the service that writes intents; it is a correctness control, not a schema change. |
| Q-5 | Does an MVP route keep reading `projection_store`? | Exclude the reader from MVP; if it stays, treat it as a blocker. |
| Q-6 | No credential exists for `realtoros_rls`; switching the runtime off the superuser needs a secret and a rotation step. | Provision the password from the Vault, never in `config.py`. |
| Q-7 | `realtoros_rls` still holds `UPDATE`/`DELETE` on `audit.audit_records` (8 grants). | Revoke; append-only by privilege, not only by trigger. |
| Q-8 | The default DSN in `backend/config.py:24` is a superuser. It must be removed from the default, not just overridden in production. | Make the default a non-superuser role; fail closed if unset. |

## Not decisions — fixed by approved architecture

| Item | Fixed by |
|---|---|
| `accounting` is a separate schema in the same database, same transaction | ADR-056 Option 3 |
| `app.ledger_entries` + `app.posting_legs` are the only ledger; `accounting` reads them through views | ADR-056 Option 3 ("no second source of truth") |
| `accounting.accounting_entity` carries the taxpayer identity; organization keeps workspace identity | P-2.2 B4 + ADR-058 B3 |
| One membership model: `public.organization_members` | principle "no duplicate membership models" |
| Entity access as a 2-column scope table, no new role codes | B4 "accountant access is entity-scoped" + "do not invent RBAC objects" |
| `tenant_id` + `entity_id` on every accounting table, FORCE RLS, restrictive tenant *and* entity policies | B4 + existing RLS pattern |
| No runtime DDL; no superuser runtime connection | least privilege, `CURRENT_STATE` §8 |
| `analytics` dropped; `automation`, `compliance`, `knowledge` folded into `app`/`accounting` | §4 of `TARGET_SCHEMA` |
| Audit triggers on the ledger and on entity/access changes | auditability of financial and access operations |
