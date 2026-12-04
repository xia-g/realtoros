# TARGET_SCHEMA — proposed RealtorOS database architecture

**Date:** 2026-12-02
**Status:** OWNER-APPROVED TARGET (design only) — decisions D-1 … D-7, see `DECISION_REQUIRED.md`. No DDL,
no migration, no commit, nothing applied.
**Deliverable:** B of the target-database design pack.

Owner rulings reflected here: accounting overlay rebuilt with the 24 CoA rows and 4 tax-period rows reseeded
(D-1); no automatic Accounting Entity, cardinality **0..1** (D-2); one chart of accounts — canonical
`app.chart_of_accounts`, `accounting.chart_of_accounts` retired from the target (D-3); tax codes
`usn_income · usn_income_expense · osno · psn` preserved, `USN` not auto-mapped, one active regime per entity
(D-4); `entity_id` mandatory on `app.financial_intents`, never added to `app.deals` / `app.documents` (D-5);
`app.compliance_audits` retained with tenant RLS (D-6); `public.projection_store` excluded from MVP and not
dropped (D-7). A live check of the runtime identity (2026-12-02) shows the application connecting as a
**superuser**, which bypasses every RLS policy in this design — see §6.9 and `CURRENT_STATE` §8.4.
**Constraints honoured:** ADR-056 Option 3 (D9 Core stays in `app`, `accounting` is an overlay in the same
database, one transaction, one ledger source of truth, Q1–Q5 as baseline) and ADR-058 B3 (one organization =
one legal entity), plus P-2.2 B4 (Business Group is not an Accounting Entity; every accounting operation
belongs to exactly one Accounting Entity; both spouses reach both IPs and the shared dashboard; accountant
access is entity-scoped).

## 1. Shape

Five schemas. Nothing else.

| Schema | Role | Contents |
|---|---|---|
| `public` | identity, membership, shared reference data | tenants, users, credentials/sessions, the single membership model, member scope, settings, reference catalogs |
| `app` | CRM + canonical operational domain + **D9 Core** | deals, clients, properties, documents, tasks, workflow, AI, automation, ledger, chart of accounts |
| `accounting` | Accounting Entities + accounting overlay | `accounting_entity`, entity access, tax, recognition, posting batches, reconciliation, reporting |
| `outbox` | event delivery | unchanged |
| `audit` | immutable audit trail | unchanged |

Retired schemas: `analytics` (empty, no owner), `automation` (folded into `app`), `compliance` (folded into
`accounting` + `app`), `knowledge` (folded into `app`).

Boundary rule that makes this work: **one direction of dependency** —
`public ← app ← accounting`, `public ← outbox`, `public ← audit`. `app` never references `accounting`;
`accounting` may reference `app` (deals, documents) and `public` (tenants, users, memberships) so that one
transaction can carry an operational fact and its postings. Today `accounting` has 34 FKs and exactly one
leaves the schema; the target keeps that edge count but reverses the direction of dependency so accounting
can be the consumer, not an island.

## 2. Identity, organization and Accounting Entity

Three identifiers, deliberately distinct (they are three different things, not three names for one):

| Identifier | Lives on | Meaning |
|---|---|---|
| `tenant_id` | every table that holds business data | isolation boundary; drives RLS |
| `organization_id` | `app.organizations`, `public.organization_members`, `accounting.accounting_entity` | the workspace = the legal entity for MVP (ADR-058 B3) |
| `entity_id` | `accounting.accounting_entity` and every accounting table | the Accounting Entity: the taxpayer |
| `company_id` | **removed** | today's `public.companies` identity |

Cardinality in MVP: `tenant 1—1 organization 0..1 entity` (`uq_organizations_tenant` already enforces the
first; `UNIQUE (organization_id)` on the nullable column enforces the second). **0..1 is deliberate** (D-2):
160 of 161 organizations have no confirmed legal-entity link and none is invented for them, so an
organization without an entity has no accounting context at all. Because `entity_id` is `NOT NULL` on every
accounting table, a row without an entity cannot exist — entity RLS is therefore never weakened by the
unmatched organizations. Post-MVP a Business Group can span several entities without touching this model,
because every accounting row already carries `entity_id` and nothing keys off organization.

**Attribution path for money (D-5).** `app.deals` and `app.documents` are frozen and get no `entity_id`.
The attribution point is `app.financial_intents.entity_id UUID NOT NULL`, resolved server-side:

```
tenant  (uuid, UNIQUE on app.organizations.tenant_id)
  └─ organization  (UNIQUE on accounting.accounting_entity.organization_id)
       └─ entity
```

Resolution rules: exactly one organization for the tenant **and** exactly one entity for that organization →
use it; anything else → the caller must select the entity explicitly. A caller-supplied `entity_id` that
differs from the resolved one is an **override**: it requires `accounting.entity_access` membership and
writes an `audit.audit_records` row. `app.ledger_entries` and `app.posting_legs` reach the entity through
their intent/posting batch rather than carrying a copy, so the two frozen ledger tables are not altered.

### 2.1 `accounting.accounting_entity`

One row per taxpayer. This is the table the accounting overlay hangs from and the table the accountant's
access is scoped to.

```
entity_id        uuid  PK
tenant_id        uuid  NOT NULL  FK public.tenants(tenant_id)
organization_id  uuid  NOT NULL  FK app.organizations(organization_id)  UNIQUE
entity_type      text  NOT NULL  CHECK IN ('IP','OOO','AO','OTHER')
legal_name       text  NOT NULL
inn              char(12) NOT NULL
kpp              char(9)  NULL          -- NULL for IP
ogrn / ogrnip    char(15)/char(15) NULL
legal_address    text  NULL
tax_regime_type  text  NULL              -- carries the existing app.organizations value, no new catalog
is_active        boolean NOT NULL DEFAULT true
created_at, updated_at
UNIQUE (tenant_id, inn)
```

Deliberately **not** invented here: a tax-regime catalog, a KYC/beneficial-owner model, an RBAC code table.
`tax_regime_type` keeps exactly the value space already in `app.organizations` (see DECISION_REQUIRED D-4).

### 2.2 Entity access without a second membership model

There is one membership model — `public.organization_members`. Entity access is a *scope over that
membership*, not a parallel membership:

```
accounting.entity_access
  entity_id      uuid NOT NULL FK accounting.accounting_entity
  membership_id  uuid NOT NULL FK public.organization_members
  PRIMARY KEY (entity_id, membership_id)
```

Rules (no new role codes are introduced — the database currently holds exactly `admin`, `manager`,
`viewer`, `agent` in `organization_members.role_code`, and `role_code` is a free `VARCHAR(50)` with no
CHECK constraint):
- A membership **without** any `entity_access` row is organization-wide: it sees every entity of its
  organization (today's `admin` / `manager` / `viewer` behaviour, unchanged).
- A membership **with** `entity_access` rows is restricted to exactly those entities. This is how an
  external accountant is scoped to one IP without inventing a role.
- `agent` keeps its existing personal row-level scoping in `app` (owned deals/clients/tasks); entity scoping
  does not widen it.
- Unknown/unrecognised `role_code` values stay narrow, consistent with the fail-closed rule already used by
  `ORG_WIDE_VISIBILITY_ROLES` in `backend/api/routes/dashboard.py`.
- Both spouses hold their own membership; each may be granted both IPs → each sees both entities and the
  consolidated dashboard for the organization.

This is a scope table with 2 columns, not a role system: no `role` column, no lifecycle, no invitations, and
no new role codes.

## 3. RLS model

Unchanged mechanism, extended by one scope:

- `app.require_tenant_id()` stays exactly as it is (fail-closed `NULL` when the GUC is unset).
- New `accounting.require_entity_scope() returns uuid[]` — `SECURITY DEFINER`, `STABLE`, fixed
  `search_path`, reads `app.current_entity_ids` (the entity set bound for this session). If the GUC is
  unset, the function resolves the caller's membership: no `entity_access` rows → all entities of the
  caller's tenant; rows present → exactly those; no membership → empty array. `entity_id = ANY(empty)` →
  no rows. Fail-closed at every step.
- `app.bind_session()` gains a fourth argument `p_entity_ids uuid[]`; the existing 2- and 3-argument
  wrappers keep their current behaviour (today's callers do not break).
- Every accounting table carries `tenant_id NOT NULL` **and** `entity_id NOT NULL`; policies:
  `tenant_isolation_hard` (RESTRICTIVE, tenant predicate) + `entity_scope` (RESTRICTIVE, entity predicate).
  Both restrictive → AND, so a bug in one layer cannot widen the other.
- Every RLS table gets an index whose **leading** column is `tenant_id` (and, in accounting, `entity_id`);
  48 of today's 74 RLS tables lack one.

Storage rule applied to every new table: `tenant_id` is denormalized onto every business table even when it
is derivable through a parent, because the RLS predicate must be evaluable in one row without a join.

## 4. Single source of truth, per business entity

| Business entity | Single table | Tables retired |
|---|---|---|
| Legal entity / taxpayer | `accounting.accounting_entity` | `public.companies`, `compliance.organization_profiles`; legal columns removed from `app.organizations` (it keeps identity: name, status, branding, settings) |
| Organization membership | `public.organization_members` | `app.memberships` |
| Entity access scope | `accounting.entity_access` | — (new, replaces nothing) |
| Ledger | `app.ledger_entries` + `app.posting_legs` (unchanged; entity derived through the posting batch → financial intent) | `accounting.ledger_entry`, `accounting.ledger_line` |
| Chart of accounts | `app.chart_of_accounts` (+ nullable `entity_id`: `NULL` = template, set = that entity's chart; + `parent_code`) | `accounting.chart_of_accounts` (its 24 rows become the template; the 6 canonical rows are reconciled into it, D-3) |
| Entity attribution of money | `app.financial_intents` (+ `entity_id NOT NULL`, D-5) | — (kept, not retired) |
| Tax | `accounting.tax_regime` / `tax_policy` / `tax_rule` (+ tenant, entity, RLS; enum `usn_income · usn_income_expense · osno · psn`, one active regime per entity, D-4) | `app.tax_regimes` |
| Compliance evidence | `app.compliance_audits` (+ `tenant_id NOT NULL`, FORCE RLS, D-6) | — (retained) |
| Knowledge revision | `app.knowledge_revisions` | `public.knowledge_revisions` |
| Tenant view | `public.tenants` | `app.tenants` (drop view) |
| Member grouping | `app.teams` | `app.workspaces`, `app.business_ownership` |
| Document class catalog | `public.document_class_schemas`, `public.document_requirements` | moved out of `app` |
| Financial obligations | `accounting.obligation` (new home) | `public.obligations` |
| Knowledge graph | `app.graph_nodes`, `app.graph_edges` | `knowledge.*` (schema retired) |
| Automation schedules | `app.automation_schedules` | `automation.*` (schema retired) |

Ledger note (ADR-056 compliance): `app.ledger_entries` and `app.posting_legs` remain the only place a
posting is written. `accounting` keeps the *decisions, recognition, batching, reconciliation and reporting*
around postings, and reads postings through `accounting.v_posting_leg` / `accounting.v_ledger_entry`
**views** so no second copy exists. The immutability and balance triggers stay on the `app` tables where they
already are.

## 5. Table-by-table ownership mapping

Every one of the 145 live objects appears exactly once below.

### `public` — identity, membership, reference (target: 12 tables)

**Keep as-is (7):** `tenants`, `users`, `user_credentials`, `user_sessions`, `user_mfa_devices`,
`user_recovery_tokens`, `system_settings`.
**Keep + reshape (2):** `organization_members` (single membership model; `accounting.entity_access` is its
scope), `tenant_configurations` (settings override).
**Move in (2):** `app.document_class_schemas`, `app.document_requirements` → `public.document_class_schemas`,
`public.document_requirements` (global catalogs: they have no `tenant_id` today, and that is correct for a
catalog, but they do not belong in the tenant-scoped schema).
**Retire (3):** `companies` → `accounting.accounting_entity`; `obligations` → `accounting.obligation`;
`knowledge_revisions` → `app.knowledge_revisions`.
**Excluded from MVP, kept physically (1):** `projection_store` — no owner, no RLS, no DDL, 0 rows, one
reader (`backend/api/routes/knowledge_explorer.py:147`) and no writer. Not dropped (D-7); it is not part of
the target and no MVP route may depend on it.
**Not a business object (1):** `alembic_version` — retained as history only.
(7 + 2 + 2 + 1 = the 12 tables that stay in `public`.)

### `app` — CRM, operational domain, D9 Core (target: 55 logical tables; the `app.tenants` view is removed)

**CRM / operational, keep (44):** `deals`, `clients`, `client_preferences`, `client_qualification_history`,
`properties`, `cadastral_references`, `listings`, `property_rights`, `counterparties`, `relationships`,
`interactions`, `deal_parties`, `deal_slas`, `deal_timeline_events`, `deal_document_packages`,
`deal_workflow_instances`, `workflow_templates`, `process_definitions`, `stage_definitions`,
`sla_definitions`, `tasks`, `task_activities`, `task_reminders`, `documents`, `document_versions`,
`document_access_grants`, `extracted_data_records`, `extracted_field_items`, `notifications`,
`invitations`, `teams`, `delegations`, `feature_flags`, `integration_adapters`, `ai_actions`, `ai_agents`,
`ai_approval_gates`, `ai_policies`, `ai_call_log` (+4 partitions + default), `agent_tool_calls`
(+4 partitions + default), `compliance_check_results`, `consumer_dedup_log`, `metrics`, `risk_scores`.
**D9 Core, keep + one change (1):** `chart_of_accounts` gains nullable `entity_id` (`NULL` = canonical
template) and `parent_code`; it is the single chart in the target (D-3). `ledger_entries` and `posting_legs`
are kept **without** column changes — their entity is derived through `posting_batch` → `financial_intents`,
so the two frozen ledger tables are not altered (D-5).
**Knowledge, keep (2):** `knowledge_articles`, `knowledge_revisions`.
**Move in (3):** `knowledge.graph_nodes`, `knowledge.graph_edges`, `automation.automation_schedules`.
(`public.document_class_schemas` / `document_requirements` stay in `public`, §5.1 above.)
**Reshape (1):** `organizations` — keeps identity (name, status, branding, settings pointer); its legal
requisites (`legal_name`, `inn`, `kpp`, `ogrn`, `legal_form`, `tax_regime_type`) move to
`accounting.accounting_entity`.
**Keep + reshape, attribution (2):**
- `financial_intents` — **kept, not retired** (D-5). It is the attribution point for money: gains
  `entity_id UUID NOT NULL`, resolved server-side through tenant → organization → entity, explicit selection
  when that path is ambiguous, and an audited override path. `ledger_entries` / `posting_legs` reach the
  entity through it.
- `compliance_audits` (+ 5 partitions) — **retained** (D-6), gains `tenant_id UUID NOT NULL` on the parent
  and every partition, FORCE RLS with the restrictive tenant predicate, and a tenant-leading index. The
  table is empty, so no backfill guess is needed; it stays under `app`, not moved to `audit`.
**Retire (5):** `memberships` → `public.organization_members`; `workspaces` → `app.teams`;
`business_ownership` → `delegations`/`document_access_grants` cover the real grants;
`tax_regimes` → `accounting.tax_regime`; `tenants` (view) → `public.tenants`.

### `accounting` — entities + overlay (target: 36 logical tables, 3 views)

**New / entity layer (2):** `accounting_entity`, `entity_access`.
**Keep from current accounting (34):** `accounting_batch`, `accounting_event`, `accounting_decision`,
`approval_workflow`, `control_action`, `decision_explanation`, `event_document`, `event_transaction`,
`posting_batch`, `posting_decision_link`, `recognition_snapshot`, `reconciliation_explanation`,
`reconciliation_gap`, `reconciliation_item`, `reconciliation_match`, `reconciliation_run`,
`report_audit_finding`, `report_audit_result`, `report_cell`, `report_draft`, `report_template`,
`report_template_version`, `submission_package`, `system_state`, `system_metrics_snapshot`,
`tax_assignment`, `tax_explanation`, `tax_period`, `tax_policy`, `tax_policy_version`, `tax_regime`,
`tax_register`, `tax_register_entry`, `tax_rule`. All gain `tenant_id NOT NULL` + `entity_id NOT NULL` +
FORCE RLS.
**Move in (2):** `compliance.organization_profiles` (requisites → `accounting_entity`, rest → dropped),
`public.obligations` → `accounting.obligation`.
**Rebuilt, not migrated in place (D-1).** The schema is dropped and recreated from target DDL, then reseeded
with exactly the 24 `chart_of_accounts` rows (into `app.chart_of_accounts` as the template, D-3) and the 4
`tax_period` rows. Acceptance: row count and row hash of the 24 + 4 match the pre-change export; the other 34
tables are empty, so nothing else is at risk. `app.ledger_entries` and `app.posting_legs` are not touched.
**Retire (3):** `ledger_entry`, `ledger_line` (replaced by views over `app`), `chart_of_accounts`
(24 rows become the template in `app.chart_of_accounts`; the table itself is retired, D-3).
**Views (3):** `v_ledger_entry`, `v_posting_leg`, `v_entity_balance` — read-only projections, no storage.

### `outbox` — unchanged (10 tables)
`outbox_events` (+5 partitions), `outbox_dead_letter`, `event_dedup`, `aggregate_sequences`,
`partition_maintenance_log` (with the `action` widening from `092` actually applied).

### `audit` — unchanged (4 tables)
`audit_records` (+3 partitions). Extended in coverage (§6), not in shape.

### Schemas retired
`analytics` (0 objects), `automation` (1 table → `app`), `compliance` (2 tables → `accounting`/dropped),
`knowledge` (2 tables → `app`).

## 6. Invariants the target must enforce in the database

1. **Entity attribution.** `entity_id NOT NULL` on every accounting table and on `app.financial_intents`;
   `accounting_entity.organization_id` UNIQUE (cardinality **0..1** per organization — an organization with
   no entity has no accounting context, and no placeholder entity is ever created, D-2). `app.deals` and
   `app.documents` stay frozen without `entity_id` (D-5).
2. **Ledger immutability and balance.** Existing `app.fn_prevent_ledger_mutation` and
   `app.fn_verify_ledger_balance` stay; posting legs must balance per entry before commit (deferred
   constraint trigger, as today).
3. **One transaction.** Operational fact + posting + decision in `app` and `accounting` share the
   connection and commit together; `posting_batch` → `app.ledger_entries` becomes a real FK.
4. **Audit coverage of financial and access operations.** Trigger-based audit on `accounting_entity`,
   `entity_access`, `ledger_entries`, `posting_legs`, `chart_of_accounts`, `accounting_event`,
   `posting_batch`, `tax_assignment`, `financial_intents` (entity overrides), and on
   `public.organization_members` (today only six entities are audited and no financial table is).
5. **Append-only audit.** `audit.audit_records` must not grant `UPDATE`/`DELETE` to the runtime role;
   immutability by privilege, with the tamper trigger as a second layer. Today the runtime role holds both
   (8 grants) — see G-08.
6. **RLS everywhere business data lives.** `public` identity tables keep an explicit policy set (self-row
   for `users`/`user_sessions`/`user_credentials`) rather than being open to any role; `accounting` carries
   tenant + entity restrictive policies; `compliance_audits` (retained, D-6) and `agent_tool_calls` gain a
   `tenant_id` column on parent **and** partitions, which today does not exist at all.
7. **No unversioned objects.** No runtime `CREATE TABLE`; `execution_budget_reservation` becomes a defined
   accounting table (or is folded into `system_state`).
8. **Least privilege.** The runtime role owns nothing, holds no `SUPERUSER` and no `BYPASSRLS`, receives DML
   explicitly per schema, and the application issues no `SET ROLE`. **This invariant is violated today on a
   live connection** (§6.9): every other policy in this document is inert until it is fixed.
9. **Tax regime.** Enum `usn_income · usn_income_expense · osno · psn` only; `valid_from`/`valid_to` history
   preserved; `UNIQUE (entity_id) WHERE is_active` (at most one active regime per entity); the stray `USN`
   in `public.companies` is never auto-mapped (D-4).
10. **Entity resolution is server-side and fail-closed.** tenant → organization → entity must be singular
    before it is used; otherwise the caller selects explicitly. No client-supplied `entity_id` is trusted;
    a differing value is an override that needs `entity_access` and an audit row. `financial_intents.deal_id`
    is validated against the caller's tenant before any entity is computed.

### 6.9 Runtime identity — measured, not assumed

On a live connection to the development database (2026-12-02):

```
current_user | realtoros     session_user | realtoros
rolsuper     | true          rolbypassrls | false
current_setting('role')      | <none>          (no SET ROLE anywhere in backend/)
```

Same session, `app.current_tenant_id = ff4d5602-…`:

| Connection | `select count(*) from app.clients` |
|---|---|
| `realtoros` (superuser, as the app connects) | **97** (all tenants) |
| `SET LOCAL ROLE realtoros_rls` (same GUC) | **0** (correct isolation) |

So tenant isolation is enforced by policy and defeated by privilege. Every design statement about RLS in
this document is conditional on the runtime identity being fixed first; `backend/config.py:24` (the settings
object `backend/main.py:25` imports) defaults to that superuser, and no credential exists for
`realtoros_rls`. A second, unused config module `backend/app/config.py:27` names a role `app_runtime` that
does not exist in the cluster, so it cannot be the effective configuration.

## 7. What stays exactly as it is

Frozen canonical DDL for the 105 bootstrap objects stays the reference for their definitions, except the
explicit column additions authorised below: `entity_id` + `parent_code` on `app.chart_of_accounts`,
`entity_id` on `app.financial_intents`, `tenant_id` on `agent_tool_calls` and `compliance_audits` (parent
and partitions). `app.ledger_entries`, `app.posting_legs`, `app.deals` and `app.documents` receive **no**
column (D-5). `outbox` and `audit` are not redesigned. No table is dropped in this
design stage; retirement is a target-state statement, implemented later under a separate authorization.
