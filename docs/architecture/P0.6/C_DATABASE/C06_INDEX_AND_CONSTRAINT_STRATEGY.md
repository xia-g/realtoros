# C06 — Index and Constraint Strategy

**Package:** P0.6-C — Database Architecture  
**Artifact:** C06  
**Package ID:** `pkg-database-002`  
**Phase:** P0.6-C  
**Status:** PROPOSED — R1.7 UNIQUENESS-COVERAGE REWRITE, PENDING INDEPENDENT RE-REVIEW (NOT APPROVED)  
**Baseline:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Engine:** PostgreSQL 17.x

**R1 Remediation:** 2026-11-22 — see R1_REMEDIATION_REPORT.md

---

## 1. Purpose and Index Philosophy

This document owns **uniqueness policy and index coverage** for the package (C03 §8.1). It does not own
table shapes: columns and inline constraints are C03 §7's, and where this document requires a physical
object that C03's DDL does not yet contain, that obligation is registered in §9 as an owed amendment rather
than silently assumed.

Every index costs write amplification on OLTP paths, so coverage here is justified per object, not
per table. Five purposes, and nothing else belongs in this document:

1. **Enforcing invariants** — partial unique indexes for business keys, including under soft deletion (§2,
   §3).
2. **Accelerating RLS-scoped access** — composite B-trees leading with `tenant_id` (§5).
3. **Russian text matching** — GIN with `pg_trgm` for addresses, names, cadastral numbers (§6.1).
4. **JSONB search** — GIN on extracted payloads and notification payloads (§6.2).
5. **Append-log pruning** — BRIN on timestamp columns of partitioned tables (§7), plus the outbox index
   set that C08 §4 owns.

---

## 2. The Uniqueness Rule Under Soft Deletion (F-LOW-B02, ADR-P0.6-C-006)

### 2.1 The rule

> **UQ-1 — A business key is unique among *live* rows only.** Every domain uniqueness constraint on a
> soft-deletable table is a **partial unique index** whose predicate is the table's own live predicate —
> `WHERE deleted_at IS NULL` — never a plain `UNIQUE` constraint.

> **UQ-2 — The live predicate is the table's, not a single global string.** For the 21 soft-deletable roots
> the predicate is `deleted_at IS NULL`. Where a table has no `deleted_at` because its lifecycle is a
> status column, the predicate is that status (`WHERE status <> 'ARCHIVED'`, `WHERE status <> 'archived'`,
> `WHERE status = 'PUBLISHED'`). Where a table has both, a `CHECK` must prove the two agree — the
> precedent is `public.tenants`, where `ck_tenants_deleted_implies_archived` makes `deleted_at IS NULL`
> redundant with `status <> 'ARCHIVED'` and C03 §7.1 relies on the status form (C03 §7.1, `[S5.2]`).

> **UQ-3 — Tenant-scoped keys include `tenant_id`; genuinely global keys do not.** A key is global only
> when the business rule is national or platform-wide, and each global key carries a written justification
> in §3.2. "It was global before R1" is not a justification.

> **UQ-4 — Optional keys need `AND <key> IS NOT NULL`.** `UNIQUE` treats `NULL` as distinct, so an index
> without this clause is not wrong — but the predicate is stated explicitly so that a reader can see the
> key is optional by design rather than by oversight (`snils`, `inn`, `cadastral_number`, `kpp`).

> **UQ-5 — Restore is a uniqueness event.** Un-deleting a row (`deleted_at = NULL`) re-enters it into the
> partial index; if a live row already holds the key, the restore **must fail** with `23505`. The
> application resolves that conflict explicitly (merge, rename, or refuse). The database must never
> silently permit two live rows sharing a business key.

> **UQ-6 — No plain `UNIQUE` on a soft-deletable table, and no `EXCLUDE` that ignores the live
> predicate.** A plain constraint encodes "unique among every row that ever existed", which no domain rule
> in B05 states.

### 2.2 The soft-deletable set — enumerated once, not asserted

The pre-R1 package said "25 soft-deletable aggregates" in this document, in C15 §3.4 and in the report,
while C03 declared `deleted_at` on four aggregates and C02 §4.1 claimed a universal mixin. **Three
artifacts, three answers (PC-OS-09, PC-TH-05).** The set is now the one C03 §4.2 enumerates, and this
document uses no other number:

| Group | Count | Members |
|---|---|---|
| Soft-deletable aggregate **roots** | **21** | A-1, A-2, A-3, A-4, A-5, A-6, A-7, A-8, A-9, A-10, A-11, A-13, A-16, A-17, A-18, A-19, A-20, A-21, A-24, A-25, A-26 |
| Soft-deletable **child tables** (own archival lifecycle) | **5** | `app.teams`, `app.memberships`, `app.invitations`, `app.listings`, `app.chart_of_accounts` |
| **Tables carrying `deleted_at`** | **26** of 59 | the 21 roots + the 5 children above (C03 §4.3) |
| Aggregates **exempt** (soft delete is an `UPDATE`; their immutability triggers reject it) | **6** | A-12 ledger, A-14 compliance results, A-15 risk scores, A-22 metrics, A-23 notifications, A-27 audit |
| Remaining tables without `deleted_at` for other reasons | 33 | C03 §4.3 groups them by reason (composition children, append-only logs, immutable posting, append-only roots) |

**Consequence for this document:** a uniqueness rule stated as "partial, `WHERE deleted_at IS NULL`" is
applicable to 26 tables, not to all 59, and not to "25 aggregates". Every row of §3.2 says which case it
is in. Where a table has no `deleted_at`, the correct answer is an unconditional constraint — and it is
justified by the table's immutability or its cardinality, not by silence.

### 2.3 What a plain `UNIQUE` would do, concretely

```
INSERT INTO app.properties (…, cadastral_number) VALUES (…, '77:01:0001001:1234');
DELETE … -- archived, or the record was created in error and soft-deleted
INSERT INTO app.properties (…, cadastral_number) VALUES (…, '77:01:0001001:1234');
-- ERROR: duplicate key value violates unique constraint "properties_cadastral_number_key"
-- DETAIL: Key (cadastral_number)=(77:01:0001001:1234) already exists.
```

The customer-visible message is "this cadastral number already exists" about a record that is not in any
list, cannot be searched, and belongs to an archived file. The partial index removes the class: the
number is unique **among live properties**, which is what the domain means. The same failure was latent on
six further keys (teams, memberships, relationships, AI agents, integration adapters, feature flags) —
§9.1 registers the conversion.

---

## 3. Business-Key Uniqueness Coverage

### 3.1 How to read the matrix

- **Scope** is `global` (no `tenant_id` in the key) or `tenant` (key includes `tenant_id`). Every `global`
  row has a justification in the last column; UQ-3.
- **Live predicate** is the predicate of the partial index: `deleted_at`, a status expression, or
  `n/a — no deleted_at` where the table is exempt (then the constraint is unconditional by construction).
- **Form** is `partial unique` (this document's object), `unconditional` (a constraint on a table that
  cannot be soft-deleted), or `none — see §3.3` where a key was considered and deliberately not enforced.
- A table absent from the matrix has no business key beyond its primary key. That is a statement, not an
  omission: `app.deal_parties`, `app.posting_legs`, `app.interactions`, `app.task_activities`,
  `app.automation_execution_logs`, `app.ai_actions`, `app.cadastral_references`,
  `app.document_access_grants`, `app.delegations`, `app.property_rights`, `app.extracted_field_items`,
  `app.task_reminders`, `app.mfa`/session/recovery tables and `app.compliance_check_results`,
  `app.risk_scores`, `app.notifications`, `app.ai_policies`, `app.tax_regimes` (its key is the active
  regime, row 23), `app.metrics` (row 30), `audit.audit_records` are keyed by PK + parent identity only.

### 3.2 The matrix

| # | Table (aggregate) | Business key | Scope | Live predicate | Form | Justification |
|---|---|---|---|---|---|---|
| 1 | `public.users` (A-1) | `email` | **global** | `deleted_at IS NULL` | partial unique | Email is the platform login identity, not a tenant property: a user may belong to several tenants (B03). Global is deliberate. A tombstoned user frees the address — 152-FZ erasure means the operator no longer holds it. |
| 2 | `public.users` (A-1) | `created_by`/`updated_by` — *index coverage, not a key* | — | n/a | **no index** | The self-reference points at `public.users.user_id`, which is already the primary key; a second index on the referencing column would duplicate it. Recorded so that a reviewer does not read its absence as missing FK coverage (the constraint exists — C05 row 2–3). |
| 3 | `public.tenants` (A-3) | `owner_user_id` where `tenant_type = 'INDEPENDENT_REALTOR'` | **global** | `status <> 'ARCHIVED'` | partial unique | An independent realtor has exactly one personal tenant. Global because the key is a *user*, and `public.users` is platform-level. Status predicate rather than `deleted_at`: `ck_tenants_deleted_implies_archived` makes them equivalent (UQ-2). |
| 4 | `public.tenants` (A-3) | `tenant_type` where `tenant_type = 'PLATFORM'` | **global** | `tenant_type = 'PLATFORM'` (structural, not a live predicate) | partial unique | The platform tenant is a singleton. The predicate selects the row rather than excluding tombstones; a structural constant, not a business key. |
| 5 | `public.organizations` (A-2) | `tenant_id` | tenant = key | **none** | **unconditional** | 1:1 tenant ⇔ organization is a cardinality invariant, not a re-creatable key: a different legal entity is a different tenant. Re-creating an organization after soft-deleting one would break `uq_organizations_tenant`'s meaning, so the constraint is deliberately *not* partial. |
| 6 | `public.organizations` (A-2) | `inn` | **global** | `deleted_at IS NULL` | partial unique | An INN identifies one legal entity nationally. Two *live* organizations with the same INN in different tenants would be the same legal person counted twice — for tax and 115-FZ reporting that is a defect, not a convenience. Tombstoned organizations do not block (PC-OS-09's re-registration concern is answered by the predicate, not by widening the scope). |
| 7 | `app.teams` (A-2) | `(organization_id, name)` | organization | `deleted_at IS NULL` | **partial unique — conversion owed (§9.1)** | A team name is unique among an organization's *live* teams. Re-forming a disbanded team under the same name is a normal action and must not fail. Currently a plain `UNIQUE` in C03 §7.4. |
| 8 | `app.memberships` (A-2) | `(organization_id, user_id)` | organization | `deleted_at IS NULL` | **partial unique — conversion owed (§9.1)** | One live membership per person per organization; a revoked membership must not block re-invitation. Currently a plain `UNIQUE`. |
| 9 | `app.invitations` (A-2) | `token_hash` | **global** | **none** | **unconditional** | A token is a bearer credential. Reuse of a revoked invitation's hash must be impossible forever, so the uniqueness deliberately spans tombstones. The only key in this document where soft delete must *not* free the value. |
| 10 | `app.workspaces` (A-2) | `(owner_id)` where `workspace_type = 'personal'` | **global** | `status <> 'archived'` | partial unique | B03 §3.4: one personal workspace per user. Global because `owner_id` may be a platform `user_id`. DDL is published once, in C03 §7.5 `[S7.51]`; C06 records coverage and does not restate the definition (a divergent copy of a constraint is a defect generator). |
| 11 | `app.workspaces` (A-2) | `team_id` | tenant | `team_id IS NOT NULL` | partial unique | B03 §3.4: Team 1→1 team workspace. No `deleted_at` on this table (UQ-2): archival is `status`, and a 1:1 companion link must hold for archived rows too, so no status predicate is applied. DDL: C03 §7.5. |
| 12 | `app.workspaces` (A-2) | `(tenant_id, owner_id, name)` where `workspace_type = 'organizational'` | tenant | `status <> 'archived'` | partial unique | An organization cannot have two live organizational workspaces of the same name. DDL: C03 §7.5. |
| 13 | `app.business_ownership` (A-2) | `(tenant_id, owned_record_type, owned_record_id)` | tenant | **none** | **unconditional** | Exactly one owner of record per business record; transfer is an `UPDATE`, never a second row (C03 §7.6). Unconditional because the table has no `deleted_at` by design — there is no tombstone state to exclude. DDL: C03 §7.6 `[S7.52]`. |
| 14 | `app.clients` (A-4) | `(tenant_id, snils)` | tenant | `deleted_at IS NULL AND snils IS NOT NULL` | partial unique | SNILS is one per person; two live client records for the same person is a 152-FZ data-quality defect. Tenant-scoped: the same person may be a client of two agencies, which must stay legal. |
| 15 | `app.clients` (A-4) | `(tenant_id, inn)` | tenant | `deleted_at IS NULL AND inn IS NOT NULL` | partial unique | Same rationale for the self-employed/sole-trader client case. |
| 16 | `app.counterparties` (A-5) | `(tenant_id, inn)` | tenant | `deleted_at IS NULL AND inn IS NOT NULL` | **partial unique — new in R1.7 (§3.3)** | PC-OS-09 named counterparty INN as uncovered. Two live counterparty records with one INN inside one tenant means one bank/developer billed twice. Tenant-scoped because a bank is a counterparty of many agencies. |
| 17 | `app.relationships` (A-6) | `(tenant_id, agent_user_id, client_id)` | tenant | `deleted_at IS NULL` | **partial unique — conversion owed (§9.1)** | One live relationship per agent-client pair; an ended relationship must not block restarting it. Currently a plain `UNIQUE`. |
| 18 | `app.properties` (A-7) | `cadastral_number` | **global** | `deleted_at IS NULL AND cadastral_number IS NOT NULL` | partial unique | INV-017. A cadastral number is nationally unique by Rosreestr's own registry; duplicating it across tenants would let two agencies claim the same object. |
| 19 | `app.listings` (A-7) | `(property_id, listing_type)` where `status = 'PUBLISHED'` | tenant | `deleted_at IS NULL AND status = 'PUBLISHED'` | partial unique | INV-021: one published listing per channel per property. The predicate is a *state* predicate (only published listings compete), which is why it is not a plain key. |
| 20 | `app.deals` (A-8) | `(tenant_id, deal_number)` | tenant | `deleted_at IS NULL` | partial unique | Deal numbers are per-tenant and per-year; a cancelled deal must not consume the number forever. |
| 21 | `app.deal_workflow_instances` (A-8) | `deal_id` | tenant | **none** | **unconditional** | 1:1 running state; 1:1 must hold for every row, and the table has no `deleted_at` (C03 §4.3). |
| 22 | `app.document_versions` (A-9) | `(document_id, version_number)` | tenant | **none** | **unconditional** | Version numbering must be dense and unique per document; rows are immutable and have no `deleted_at`. |
| 23 | `app.chart_of_accounts` (A-12) | `(tenant_id, account_code)` | tenant | **none** | **unconditional (deliberate, §9.2)** | The only soft-deletable table whose key must span tombstones inside an aggregate: `posting_legs.account_code` is a *value* reference (C05 §7), so a retired code that got re-issued would silently retarget historical postings. |
| 24 | `app.tax_regimes` (A-13) | `organization_id` where `is_active` | organization | `deleted_at IS NULL AND is_active = true` | partial unique | INV-040: one active regime per organization. Closing a regime sets `valid_to`/`is_active`; a tombstoned erroneous row must not block the correct one. |
| 25 | `app.stage_definitions` (A-16) | `(process_definition_id, sequence_order)` | tenant | **none** | **unconditional** | Ordering inside a definition; no `deleted_at` (composition child). |
| 26 | `app.sla_definitions` (A-16) | `stage_id` | tenant | **none** | **unconditional** | 1:1 SLA per stage; composition child. |
| 27 | `app.ai_agents` (A-19) | `(tenant_id, agent_code)` | tenant | `deleted_at IS NULL` | **partial unique — conversion owed (§9.1)** | A retired agent's code must be re-usable when the agent is re-provisioned; currently a plain `UNIQUE`. |
| 28 | `app.knowledge_articles` (A-21) | *(no slug column exists)* | — | — | `none — see §3.3` | PC-OS-09 listed "knowledge article slugs"; C03 §7.18 defines no `slug`. Title and category are not keys (two articles may legitimately share a title in different categories). Recorded rather than invented — adding a slug is a table-shape change owned by C03. |
| 29 | `app.knowledge_revisions` (A-21) | `(knowledge_article_id, revision_number)` | tenant | **none** | **unconditional** | Revision numbering per article; rows immutable, no `deleted_at`. |
| 30 | `app.metrics` (A-22) | `(tenant_id, metric_code, period_start, period_end)` | tenant | **none** | **unconditional** | A metric observation per code and closed period. A-22 has no `deleted_at` (recomputing inserts a new row) — the key is the natural one and needs no predicate. |
| 31 | `app.tasks` (A-24) | *(no task-number column exists)* | — | — | `none — see §3.3` | PC-OS-09 listed "task numbers"; C03 §7.20 defines no such column. A task is identified by its PK and, for humans, by title + due date. Recorded, not invented. |
| 32 | `app.integration_adapters` (A-25) | `(tenant_id, provider)` | tenant | `deleted_at IS NULL` | **partial unique — conversion owed (§9.1)** | One live adapter per provider per tenant; a disabled adapter must be replaceable. Currently a plain `UNIQUE` — and because the table is soft-deletable, that plain constraint blocks re-creating a replaced adapter. |
| 33 | `app.feature_flags` (A-26) | `(tenant_id, flag_key)` | tenant | `deleted_at IS NULL` | **partial unique — conversion owed (§9.1)** | A retired flag key must be re-declarable; currently a plain `UNIQUE`. |
| 34 | `public.user_credentials` (A-1) | `user_id` | global | **none** | **unconditional** | 1:1 credential; child table without `deleted_at`. |
| 35 | `public.user_sessions` (A-1) | `refresh_token_hash` | **global** | **none** | **unconditional** | A session token hash must never collide across users or over time. |
| 36 | `public.user_recovery_tokens` (A-1) | `token_hash` | **global** | **none** | **unconditional** | Same as row 9: a bearer credential's hash must be unique forever. |
| 37 | `public.tenant_configurations` (A-3) | `tenant_id` | tenant = key | **none** | **unconditional** | 1:1 configuration row; no `deleted_at`. |
| 38 | `app.client_preferences` (A-4) | `client_id` | tenant | **none** | **unconditional** | 1:1 preferences row; no `deleted_at`. |
| 39 | `app.memberships` *(user-level)* / `app.delegations` | — | — | — | `none` | No business key beyond PK + parent identity; a delegation is an authorization event, not a unique assignment. |

Rows 10–13 are **coverage assertions for objects whose DDL is published once, in C03**. C06 asserts they
exist, are partial where they must be, and are counted; it does not republish their `CREATE` statements.

### 3.3 New partial unique index, and two keys deliberately not enforced

**(a) Added in R1.7 — counterparty INN.** PC-OS-09 named this as an uncovered tenant-scoped key.

```sql
-- New in R1.7. PC-OS-09: counterparty INN had no uniqueness rule at all.
-- Two live counterparty records with one INN inside a tenant = one bank or developer, billed twice.
CREATE UNIQUE INDEX uq_counterparties_tenant_inn
    ON app.counterparties (tenant_id, inn)
    WHERE deleted_at IS NULL AND inn IS NOT NULL;
```

`app.counterparties.kpp` is **deliberately not unique**: one legal entity may have several KPPs (separate
divisions), and `(inn, kpp)` pairs legitimately repeat across counterparty records for different
divisions. Enforcing it would model a constraint the business does not have.

**(b) `app.document_versions.sha256_hash` — deliberately not unique.** PC-OS-09 named "document content
hash". It is a dedup hint, not a business key: the same bytes are legitimately attached to two documents
(the same signed ДКП filed against two deals, or a re-upload that creates a new version). A unique index
would reject a correct transaction. It gets a *non-unique* lookup index instead, so dedup and integrity
checks can still find candidates:

```sql
-- Non-unique by design: identical bytes may legally appear in more than one document.
CREATE INDEX idx_document_versions_sha256
    ON app.document_versions (tenant_id, sha256_hash);
```

**(c) `app.listings.external_portal_ids` is JSONB**, one map per listing (`{cian: …, avito: …}`). A
uniqueness rule over a JSONB map is not expressible as an index in PostgreSQL 17 without a generated
column, and the portal identifier is external state that may be re-issued by the portal. It is not
enforced; the invariant that matters (one *published* listing per channel per property) is row 19.

---

## 4. Soft Deletion and the Intra-Aggregate Cascades (PC-OS-09)

The interaction C06 must state, because it is invisible in both C03 and C05:

> **SDX-1.** If an aggregate root is soft-deleted, its children remain physically present and **live**.
> The FK cascade of C05 never fires, because no `DELETE` occurred. Consequently: (a) a child's own
> business key stays occupied while the parent is only tombstoned; (b) a child's partial unique predicate
> still sees it as live.

Two consequences, both intended, neither handled anywhere else:

| Case | Behaviour | Who resolves it |
|---|---|---|
| Root tombstoned, child carries a key (`teams`, `memberships`, `invitations`, `listings`, `chart_of_accounts`) | The child's key remains occupied. Re-creating the child under a *new* parent is unaffected; re-creating it under the tombstoned parent is blocked. | The archival workflow must tombstone children whose keys should be released. This is not automatic and is not claimed to be. |
| Root hard-deleted | Children are removed by the intra-aggregate cascade (C05 §3.2). Their keys are released by the row physically disappearing, which is the only mechanism that releases them atomically. | The database, at delete time. |

> **SDX-2.** Therefore: **release of a business key happens either by tombstoning the row that holds it,
> or by deleting that row.** It never happens because an ancestor was tombstoned. A workflow that archives
> an organization and expects its teams' names to become available again is wrong, and the fix belongs in
> that workflow, not in the index predicate.

> **SDX-3.** The 33 tables without `deleted_at` (C03 §4.3) never release a key by tombstoning, because they
> cannot be tombstoned. Their keys are released only by physical deletion — which for most of them is
> impossible (immutable ledger, append-only audit). Their uniqueness rules are therefore unconditional by
> construction, and §3.2 marks each one.

---

## 5. High-Performance B-Tree Index Catalogue

Every tenant-scoped query in the package runs under RLS with a `tenant_id` predicate, so composite
B-trees lead with `tenant_id` and range-scan the next column. Indexes on children lead with the FK column
instead — the RLS predicate is already selective through the root.

```sql
-- Deal management
CREATE INDEX idx_deals_tenant_stage_created
    ON app.deals(tenant_id, deal_stage, created_at DESC) WHERE deleted_at IS NULL;
CREATE INDEX idx_deals_tenant_lead_agent
    ON app.deals(tenant_id, lead_agent_id) WHERE deleted_at IS NULL;

-- Property & listings
CREATE INDEX idx_properties_tenant_type_status
    ON app.properties(tenant_id, property_type, status) WHERE deleted_at IS NULL;
CREATE INDEX idx_listings_tenant_price
    ON app.listings(tenant_id, price, status) WHERE deleted_at IS NULL;

-- Client & CRM
CREATE INDEX idx_clients_tenant_qualification
    ON app.clients(tenant_id, qualification_status, assigned_agent_id) WHERE deleted_at IS NULL;
CREATE INDEX idx_relationships_tenant_agent
    ON app.relationships(tenant_id, agent_user_id, stage) WHERE deleted_at IS NULL;
CREATE INDEX idx_interactions_relationship_occurred
    ON app.interactions(relationship_id, occurred_at DESC);      -- no deleted_at on the child

-- Tasks & workflow
CREATE INDEX idx_tasks_tenant_assignee_status_due
    ON app.tasks(tenant_id, assignee_user_id, status, due_date ASC) WHERE deleted_at IS NULL;

-- Documents & verification
CREATE INDEX idx_documents_tenant_deal
    ON app.documents(tenant_id, deal_id, lifecycle_state) WHERE deleted_at IS NULL;
CREATE INDEX idx_document_versions_doc_num
    ON app.document_versions(document_id, version_number DESC);  -- immutable rows, no predicate

-- Extracted data: the FK C05 row 44/45 makes the parent delete refuse, so this lookup is on the hot path
CREATE INDEX idx_extracted_data_records_document
    ON app.extracted_data_records(document_id, document_version_id) WHERE deleted_at IS NULL;

-- Workspaces (C03 §7.5): the two non-unique access paths the partial uniques do not serve
CREATE INDEX idx_workspaces_tenant_type
    ON app.workspaces(tenant_id, workspace_type, status);
CREATE INDEX idx_workspaces_owner
    ON app.workspaces(tenant_id, owner_type, owner_id);

-- Business ownership (C03 §7.6): "who owns this record" is a lookup by the owned identity
CREATE INDEX idx_business_ownership_owner
    ON app.business_ownership(tenant_id, owner_type, owner_id);
```

**FK-referencing columns.** PostgreSQL does **not** index the referencing side of a foreign key. Every FK
column used in a join or in a `RESTRICT`-check path needs its own index; the two that matter most are on
the refusing edges where a parent delete scans children (`extracted_data_records(document_id)`,
`documents(deal_id)`). A parent `DELETE` that has to seq-scan a child table is the difference between a
fast `23503` and a lock held for seconds — which is why C05 §8's lock discipline assumes these exist.

---

## 6. GIN Strategy: Russian Trigram Search and JSONB

### 6.1 `pg_trgm` for Cyrillic text

Russian addresses, names and cadastral lookups need substring matching (`ILIKE '%…%'`), which a B-tree
cannot serve. All three indexes carry the live predicate:

```sql
CREATE INDEX idx_properties_address_trgm
    ON app.properties USING gin (address_raw gin_trgm_ops) WHERE deleted_at IS NULL;

CREATE INDEX idx_clients_name_trgm
    ON app.clients USING gin ((last_name || ' ' || first_name || ' ' || coalesce(middle_name, '')) gin_trgm_ops)
    WHERE deleted_at IS NULL;

CREATE INDEX idx_properties_cadastral_trgm
    ON app.properties USING gin (cadastral_number gin_trgm_ops)
    WHERE deleted_at IS NULL AND cadastral_number IS NOT NULL;

CREATE INDEX idx_counterparties_name_trgm
    ON app.counterparties USING gin (name gin_trgm_ops) WHERE deleted_at IS NULL;
```

Note that `idx_properties_cadastral_trgm` coexists with `uq_properties_cadastral`: one enforces identity,
the other serves partial-match search. Neither substitutes for the other.

### 6.2 JSONB payloads

```sql
CREATE INDEX idx_extracted_data_payload_path
    ON app.extracted_data_records USING gin (extracted_fields_payload jsonb_path_ops);
CREATE INDEX idx_notifications_payload
    ON app.notifications USING gin (payload jsonb_path_ops);
```

No live predicate on either: A-10's payload index is scoped by the RLS predicate and the `document_id`
index; `app.notifications` has no `deleted_at` (C03 §4.3).

---

## 7. BRIN, Partitioned Logs, and the Outbox Index Set

BRIN summarises 128 pages per entry, giving orders of magnitude less disk and cache pressure than a
B-tree on a massive append-only table — and rapid time-range pruning:

```sql
CREATE INDEX idx_outbox_occurred_at_brin
    ON outbox.outbox_events USING brin (occurred_at);
CREATE INDEX idx_audit_records_recorded_at_brin
    ON audit.audit_records USING brin (recorded_at);
```

### 7.1 Outbox index set (authoritative: `C08 §4`, R1.2)

The BRIN index above answers *cold range scans* over historical partitions (audit, backfill, retention
verification). It is **not** the dispatcher's poll index: BRIN cannot serve an equality-plus-order
predicate on the incomplete tail, and it must never be read as the outbox's primary access path. `C08 §4`
(R1.2) is authoritative for the outbox index set, reproduced here so C06 and C08 cannot drift:

```sql
-- Poll index: due PENDING rows in dispatch order (C08 §6.2)
CREATE INDEX idx_outbox_events_pending_ready
    ON outbox.outbox_events (next_attempt_at, occurred_at)
    WHERE status = 'PENDING';

-- Reclaim index: expired leases (C08 §6.3, resolves PC-OS-04)
CREATE INDEX idx_outbox_events_lease_expired
    ON outbox.outbox_events (locked_until, occurred_at)
    WHERE status = 'PROCESSING';

-- Per-aggregate replay / consumer ordering (C08 §11)
CREATE INDEX idx_outbox_events_aggregate_seq
    ON outbox.outbox_events (aggregate_id, aggregate_seq);

-- Tenant-scoped operational queries
CREATE INDEX idx_outbox_events_tenant_occurred
    ON outbox.outbox_events (tenant_id, occurred_at DESC);

-- Event identity gate and its pruning key (C08 §2.2)
CREATE INDEX idx_event_dedup_occurred_at
    ON outbox.event_dedup (occurred_at);
```

Two constraints on this set that matter for review:

1. `UNIQUE (event_id)` and `UNIQUE (aggregate_id, aggregate_seq)` are **illegal** on
   `outbox.outbox_events` — a unique index on a partitioned table must include the partition key
   `occurred_at`. Event identity is enforced on `outbox.event_dedup` (PK on `event_id`); per-aggregate
   uniqueness is enforced on `outbox.aggregate_sequences` (PK on `aggregate_id`). See `C08 §1.3` and
   `§2.3`. No unique index on the partitioned table is missing here; none is possible.
2. `CONCURRENTLY` is unavailable on a partitioned parent, so this DDL belongs to the bootstrap/migration
   path (`C10`), not to a live hotfix.

The soft-delete sections (§2–§4) are unaffected by this clarification.

---

## 8. Invariant Constraints (CHECK, and one EXCLUDE candidate)

Direct translation of Package B invariants to physical PostgreSQL constraints (each also appears in the
C03 `CREATE TABLE`, which is the executable copy):

| Invariant | Constraint |
|---|---|
| **INV-022 (Deal stage)** | `CHECK (deal_stage IN ('INITIATION','VERIFICATION','MORTGAGE','REGISTRATION','CLOSING','COMPLETED','CANCELLED','ARCHIVED'))` |
| **INV-027 (Doc lifecycle)** | `CHECK (lifecycle_state IN ('UPLOADED','VALIDATED','ACCEPTED','PROCESSING','ANALYZED','READY','ROUTED','ARCHIVED'))` |
| **INV-048 / INV-049 (AI autonomy)** | `CHECK (autonomy_level IN ('L0','L1','L2','L3','L4'))` — L5 forbidden |
| **Posting leg direction** | `CHECK (direction IN ('DEBIT','CREDIT'))` |
| **Posting leg positive amount** | `CHECK (amount > 0)` |
| **Risk score bounds** | `CHECK (score_value >= 0.00 AND score_value <= 100.00)` |
| **Confidence bounds** | `CHECK (confidence_score >= 0.0000 AND confidence_score <= 1.0000)` |
| **Tax regime type** | `CHECK (regime_type IN ('USN_INCOME','USN_INCOME_EXPENSE','OSNO','NPD_SELF_EMPLOYED','PATENT'))` |
| **INV-032/033 (review completeness)** | `ck_extracted_review_complete` — an approved extraction carries a reviewer and timestamp, a rejected one carries a reason |
| **Tenant tombstone consistency** | `ck_tenants_deleted_implies_archived` — makes UQ-2's status predicate equivalent to `deleted_at IS NULL` |

**`btree_gist` is declared in C10 §3 but no `EXCLUDE` constraint uses it.** The package extends
`btree_gist` "for exclusion constraints" without specifying one. That is recorded here as an unused
extension dependency: either a future `EXCLUDE` (the plausible candidate is non-overlapping
`tax_regimes` validity ranges or `property_rights` share periods) is specified in Package D, or the
extension is dropped from the bootstrap. No `EXCLUDE` is claimed in this revision, because none is
designed.

---

## 9. Coverage Reconciliation and Owed Amendments

### 9.1 Six plain `UNIQUE` constraints on soft-deletable tables (owed to C03/C10)

Under UQ-1 and UQ-6 these six are non-conformant **as currently written in C03 §7**: they are plain
`UNIQUE` constraints on tables that carry `deleted_at`, so a tombstoned row keeps its key occupied
permanently. The conversion target — a partial unique index — is C06's object; deleting the inline
constraint is a table-shape change owned by C03 §7, and C10 executes it. **C06 states the target and
registers the amendment; it does not claim the package is already conformant.**

| # | Object today | Target | Owed to | User-visible defect if not applied |
|---|---|---|---|---|
| 1 | `uq_teams_org_name` `UNIQUE (organization_id, name)` | `uq_teams_org_name` partial `WHERE deleted_at IS NULL` | C03 §7.4, C10 `[S7.02]` | a disbanded team's name can never be reused |
| 2 | `uq_memberships_org_user` `UNIQUE (organization_id, user_id)` | partial `WHERE deleted_at IS NULL` | C03 §7.4, C10 `[S7.03]` | a revoked member can never be re-invited |
| 3 | `uq_relationships_agent_client` | partial `WHERE deleted_at IS NULL` | C03 §7.10, C10 `[S7.10]` | an ended relationship can never be restarted with the same client |
| 4 | `uq_ai_agents_code` | partial `WHERE deleted_at IS NULL` | C03 §7.17, C10 `[S7.37]` | a retired agent's code is burned permanently |
| 5 | `uq_integration_adapters_provider` | partial `WHERE deleted_at IS NULL` | C03 §7.21, C10 `[S7.47]` | a replaced adapter can never be re-created for the same provider |
| 6 | `uq_feature_flags_key` | partial `WHERE deleted_at IS NULL` | C03 §7.21, C10 `[S7.48]` | a retired flag key can never be re-declared |

Target DDL, one block, valid PostgreSQL 17:

```sql
-- Run only after the identically-named inline UNIQUE constraint is dropped from the CREATE TABLE.
-- (Constraint drop + index create in one migration per table; the name is reused deliberately so that
--  introspecting code sees one object, not two with different predicates.)
CREATE UNIQUE INDEX uq_teams_org_name
    ON app.teams (organization_id, name) WHERE deleted_at IS NULL;

CREATE UNIQUE INDEX uq_memberships_org_user
    ON app.memberships (organization_id, user_id) WHERE deleted_at IS NULL;

CREATE UNIQUE INDEX uq_relationships_agent_client
    ON app.relationships (tenant_id, agent_user_id, client_id) WHERE deleted_at IS NULL;

CREATE UNIQUE INDEX uq_ai_agents_code
    ON app.ai_agents (tenant_id, agent_code) WHERE deleted_at IS NULL;

CREATE UNIQUE INDEX uq_integration_adapters_provider
    ON app.integration_adapters (tenant_id, provider) WHERE deleted_at IS NULL;

CREATE UNIQUE INDEX uq_feature_flags_key
    ON app.feature_flags (tenant_id, flag_key) WHERE deleted_at IS NULL;
```

### 9.2 Four keys that are deliberately **not** partial, and why

Stated explicitly because "make every unique partial" is the over-generalisation this section exists to
prevent. Of these four, only `invitations.token_hash`, `chart_of_accounts.account_code` and
`organizations.tenant_id` sit on tables that carry `deleted_at` — the other two are on child tables that
cannot be tombstoned at all.

| Key | Why unconditional |
|---|---|
| `uq_invitations_token`, `uq_user_recovery_tokens_hash`, `uq_user_sessions_token` | Bearer credentials. A tombstoned or expired row's hash must never become available again: reuse would let an old token authenticate. Uniqueness across tombstones is the security requirement. (`user_recovery_tokens` and `user_sessions` carry no `deleted_at`, so for them this is automatic; `invitations` does, so for it the choice is deliberate.) |
| `uq_chart_of_accounts_code` | `posting_legs.account_code` is a value reference (C05 §7). Re-issuing a retired code would silently retarget historical postings to a different account. The code is burned on retirement by design. |
| `uq_organizations_tenant` | A cardinality invariant (1:1 tenant ⇔ organization), not a re-creatable record key. A different legal entity is a different tenant, so there is nothing to re-create within the same tenant. |

### 9.3 Count reconciliation

| Measure | Count |
|---|---|
| Tables in the package | 59 aggregate-owned + 5 infrastructure (`outbox.*` ×5) + `public.system_settings` |
| Tables carrying `deleted_at` | **26** (C03 §4.3) |
| Tables exempt from soft delete | **33** |
| Business-key rows in §3.2 | **39** — 14 `partial unique` (of which 3 are coverage assertions for C03-published DDL: rows 10–12) + 16 `unconditional` + 6 `conversion owed (§9.1)` + 3 `not enforced / not a key` |
| Partial unique indexes on the package after §9.1 is applied | **20** = 14 (existing form) + 6 (conversions) |
| Uncovered keys named by PC-OS-09 | counterparty INN → **added** (§3.3a); document content hash → **justified as non-unique** (§3.3b); task number / knowledge slug / adapter external id → **no such columns in C03**, recorded (§3.2 rows 28, 31); C03 §7.20 and §7.18 are the owners of any decision to add them |

### 9.4 Read-only probes (unexecuted)

```sql
-- P1: every unique index on a soft-deletable table must be partial.
-- Expect exactly nine rows today: the three intentional exceptions of §9.2
-- (uq_organizations_tenant, uq_invitations_token, uq_chart_of_accounts_code) plus the six of §9.1 that
-- have not yet been converted. Any other row is an unregistered UQ-1 violation.
SELECT i.indrelid::regclass AS table_name, c.relname AS index_name,
       pg_get_constraintdef(con.oid) AS constraint_def
FROM pg_index i
JOIN pg_class c ON c.oid = i.indexrelid
JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attname = 'deleted_at' AND a.attnum > 0
LEFT JOIN pg_constraint con ON con.conindid = i.indexrelid AND con.contype = 'u'
WHERE i.indisunique
  AND i.indpred IS NULL                      -- not partial
  AND i.indexrelid NOT IN (SELECT conindid FROM pg_constraint WHERE contype IN ('p','x'))
ORDER BY 1, 2;

-- P2: every partial unique index, with its predicate, for review.
-- Expect the status- or structure-predicated keys of §3.2 rows 3, 4, 10, 11, 12 and 19; every other
-- partial unique must be predicated on `deleted_at IS NULL` (UQ-1).
SELECT c.relname, pg_get_expr(i.indpred, i.indrelid) AS predicate
FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid
WHERE i.indisunique AND i.indpred IS NOT NULL
ORDER BY 1;

-- P3: two live rows sharing a business key must be impossible — assert the index exists per key.
SELECT indexname, indexdef FROM pg_indexes
WHERE schemaname = 'app' AND indexdef LIKE 'CREATE UNIQUE INDEX%'
ORDER BY tablename, indexname;
```

---

## R1 Changes

**Revision:** R1.7 — soft-delete uniqueness coverage, 2026-11-22. Documentation only; no database was
created, migrated or queried in producing it. Status remains PROPOSED and is not APPROVED.

| Finding | Severity | Resolution in this revision |
|---|---|---|
| **PC-OS-09** (enumeration half) | Medium | §2.2 stops asserting "25 soft-deletable aggregates" and enumerates the real set: **21 roots + 5 lifecycle-bearing children = 26 tables with `deleted_at`**, 6 exempt aggregates, 33 tables without it, each deferring to C03 §4.3 as the single source. The three-artifact disagreement is named rather than papered over. |
| **PC-OS-09** (tenant-scoping half) | Medium | §3.2 gives every key an explicit **scope** column and a justification; the two global keys that survive (`users.email`, `organizations.inn`, plus `properties.cadastral_number`, `tenants.owner_user_id`, `workspaces.owner_id`) each say why global is the business rule. The reviewer's specific concern — a soft-deleted organization's INN blocking re-registration — is answered: the `deleted_at IS NULL` predicate means tombstones do not block. |
| **PC-OS-09** (uncovered keys) | Medium | §3.3: **counterparty INN added** as a partial unique index; **document content hash** shown to be a dedup hint, not a key, and given a non-unique index instead; `external_portal_ids` shown to be JSONB and not index-expressible; **task numbers and knowledge slugs do not exist as columns in C03** and are recorded as such rather than invented. |
| **PC-OS-09** (cascade interaction) | Medium | New §4 (SDX-1…SDX-3): a tombstoned root does **not** release its children's keys, because no `DELETE` fires the cascade; key release happens only by tombstoning the row that holds it or deleting it. States plainly that this is a workflow obligation, not an index predicate. |
| **C03 §8.4 obligation** | — | `app.workspaces`' three partial uniques and `app.business_ownership`'s uniqueness are recorded as coverage assertions (rows 10–13) pointing at C03 §7.5/§7.6 as the single published definition; the `deleted_at` predicates of C03 §7.22 are confirmed consistent with §3.2 rows 15, 18, 20. |
| **R1.7 — rule formalisation** | — | §2.1 states UQ-1…UQ-6, including UQ-2 (the live predicate is the table's own, status-based where there is no `deleted_at`) and UQ-5 (restore is a uniqueness event that must fail on collision). |
| **R1.7 — six non-conformant constraints found** | Medium | §9.1: `teams`, `memberships`, `relationships`, `ai_agents`, `integration_adapters`, `feature_flags` carry **plain `UNIQUE` on soft-deletable tables**, each with a user-visible defect. Target partial-index DDL published; the constraint deletion is registered as owed to C03 §7 / C10 (table-shape authority is C03's, so C06 cannot apply it). |
| **R1.7 — anti-over-generalisation** | — | §9.2 names the four keys that must **not** be made partial (three bearer-credential hashes, chart-of-accounts codes, the tenant⇔organization cardinality) so that the converter does not break security or ledger readability. |
| **R1.7 — unused extension** | Low | §8: `btree_gist` is declared "for exclusion constraints" but no `EXCLUDE` exists in the package. Recorded as an unused dependency with the two dispositions (specify one in Package D, or drop it), rather than silently carried. |
| **R1.7 — probes** | — | §9.4: three read-only queries that detect a non-partial unique on a soft-deletable table, list every partial predicate for review, and enumerate unique indexes. None executed. |

**Not resolved here, deliberately:** the six conversions of §9.1 need a C03 §7 edit and a C10 `[S7.0x]`
edit that this artifact does not own; invariant traceability is C18's (PC-PI-02); and the `EXCLUDE`
question is a Package D design decision, not an index-coverage omission to be guessed at here.
