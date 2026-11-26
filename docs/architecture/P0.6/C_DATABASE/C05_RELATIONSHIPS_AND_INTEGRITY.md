# C05 — Relationships and Referential Integrity Architecture

**Package:** P0.6-C — Database Architecture  
**Artifact:** C05  
**Package ID:** `pkg-database-002`  
**Phase:** P0.6-C  
**Status:** PROPOSED — R1.4 REFERENTIAL-INTEGRITY REWRITE, PENDING INDEPENDENT RE-REVIEW (NOT APPROVED)  
**Baseline:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Engine:** PostgreSQL 17.x

**R1 Remediation:** 2026-11-22 — see R1_REMEDIATION_REPORT.md

---

## 1. Purpose, Authority and What This Artifact Decides

### 1.1 The question this document answers

Package B fixes 27 aggregates as the only transactional consistency boundaries (`B04`, `B15`). Package C
fixes the physical tables (C03) and their indexes (C06). Between those two statements sits a decision that
neither of them makes: **for every foreign key in the schema, what happens when the parent row is deleted,
and why is that answer the only defensible one?**

That is the whole subject of this document. It publishes:

1. the ownership rule as a normative rule set (§2), not as prose about "tight coupling";
2. an aggregate-boundary register (§3) from which every cascade decision can be checked mechanically;
3. the corrected `Document → ExtractedData` edge (§4) and the corrected `posting_legs` block (§5);
4. a complete referential-integrity catalogue — one row per foreign-key class, with name, class, action
   and justification (§6);
5. the identity-only references that deliberately carry **no** foreign key (§7);
6. the lock discipline that replaces the pre-R1 "lexicographical UUID order" instruction (§8);
7. what `RESTRICT` means for lifecycle and retention (§9).

### 1.2 Authority split — who owns which statement

A referential-integrity decision is only reviewable if it is stated exactly once. This document therefore
obeys the following split and does not restate anything outside its column.

| Statement | Authority | C05's relationship to it |
|---|---|---|
| Which aggregate owns which table; the ownership rules OW-1…OW-4 | **C03 §2** | Derives from it; never contradicts it. C05's class labels (`Cross` / `Intra-C` / `Intra-S`) are the same taxonomy under different names. |
| Table shapes, column types, inline `REFERENCES` clauses, `CREATE TABLE` | **C03 §7**, executed by **C10 step 7** | C05 states the constraint **name** and the **effective action**; it does not publish a second copy of `CREATE TABLE`. |
| The set of soft-deletable aggregates (21) and tables (26) | **C03 §4** / C02 §4.1 | Used, not re-derived. §9 depends on it. |
| Business-key uniqueness and index coverage | **C06** | Referenced only; the `FK` columns of a table are not C06's subject. |
| Execution order and the acyclicity proof | **C10 §2** | C05 supplies the dependency facts C10 orders against. |
| Lock discipline for multi-aggregate transactions | **C08 §2.3** (normative) and **this document §8** | C08 owns the `aggregate_sequences` mechanism; C05 states the transaction-level rule that uses it. |

Where this document and C03 could be read as disagreeing, **C03 §7 is the executable text and the
disagreement is a defect in this document** — except for one deliberate exception: where a cascade action
itself is at issue, §6 of this document is the catalogue of record and C03 §7 must be brought to it
(that is how PC-PI-05 was resolved, in both directions).

### 1.3 The one rule, stated once

> **Every foreign key either (a) points inside its own aggregate, in which case it may cascade, or
> (b) points outside its own aggregate, in which case it must refuse deletion. There is no third
> category, no exception, and no `ON DELETE SET NULL`.**

Everything in §2–§6 is the mechanical consequence of that sentence.

### 1.4 No execution claim

Nothing in this document asserts that any DDL was executed. No database was created, migrated, or
queried in producing this revision. The DDL below is published text for C10 to execute and C12 to verify;
the probes in §11 are read-only and are also unexecuted.

---

## 2. The Ownership Rule, Stated Normatively

### 2.1 The rules

The rules below are C03 §2.1's OW-1…OW-4 restated as referential-integrity obligations, plus the two
obligations that only exist at the FK layer (RI-5, RI-6). They are normative.

> **RI-1 — One owner, established before the FK is written.** Every table has exactly one owning aggregate
> (C03 §2.3, 59 rows, exactly one owner each). An FK decision is made by looking up the owner of the child
> table and the owner of the parent table. Both lookups are against a published table, not against an
> opinion about how closely the two concepts "feel" related.

> **RI-2 — Cross-boundary references refuse deletion.** If the child and the parent have different owning
> aggregates, the constraint is `ON DELETE RESTRICT`. The refusal is the feature: it converts a silent
> destruction of another aggregate's evidence into a `23503 foreign_key_violation` that an erasure or
> retention workflow must resolve deliberately (ADR-P0.6-C-003 §Decision 3, ADR-P0.6-B-007).

> **RI-3 — Composition children cascade.** If the child is owned by the same aggregate **and** its rows
> have no life outside the root (a version, a party list, a stage, a field item), the constraint is
> `ON DELETE CASCADE`. A child in this class is removed only by removing its root; there is no
> "delete the child on its own" operation in the design.

> **RI-4 — Sibling links inside one aggregate do not cascade.** If the child points at another *child* of
> the same aggregate (`memberships.team_id` → `teams`, `workspaces.team_id` → `teams`), the constraint is
> `ON DELETE RESTRICT`. CASCADE here would claim a composition that is false: a membership survives its
> team assignment, and a team workspace survives as archival state.

> **RI-5 — Immutable compositions still refuse deletion.** `app.posting_legs` is a genuine composition of
> `app.ledger_entries` by shape, yet the constraint is `ON DELETE RESTRICT`, because neither row may ever
> be deleted (INV-038: `app.ledger_entries` and `app.posting_legs` are immutable). The composition claim is
> true; the *deletion* is impossible on both sides. `RESTRICT` states that impossibility instead of leaving
> it to the immutability trigger, so the refusal is a declared design property rather than a runtime
> surprise. `app.ledger_entries.reverses_entry_id` (self-reference) is RESTRICT for the same reason.

> **RI-6 — Prohibitions.** No `ON DELETE SET NULL` anywhere: it silently falsifies a reference, which is
> the same failure the pre-R1 cascade exhibited, only quieter. No `ON UPDATE CASCADE` anywhere: every key
> in this schema is an immutable surrogate UUID, so a cascading update has nothing to cascade. No
> `DEFERRABLE` foreign key: deferral would let a transaction commit through an intermediate state that
> violates RI-2, and there is no aggregate that needs it.

### 2.2 The decision procedure (six steps, in order)

A reviewer — or an implementer adding a table in Package D — applies exactly this:

| Step | Question | Source of the answer | If yes |
|---|---|---|---|
| 1 | Which aggregate owns the child table? | C03 §2.3 | record it |
| 2 | Which aggregate owns the parent table? | C03 §2.3 | record it |
| 3 | Do they differ? | steps 1–2 | **RESTRICT** — stop |
| 4 | Is the child's row meaningless without the parent row (root→child composition)? | C03 §2.3 "Role" column | **CASCADE** |
| 5 | Does the child point at a sibling child, not at the root? | C03 §2.3 "Role" column | **RESTRICT** |
| 6 | Are either rows immutable? | C03 §4.2 | **RESTRICT** |

Steps 1–3 settle 44 of the 76 catalogue rows; steps 4–6 settle the remaining 32 (§3.2, §3.3). No row in
§6 was decided by any other criterion.

### 2.3 Worked examples — including the ones that look wrong at first glance

| FK | Child owner | Parent owner | Same? | Shape | Verdict | Why |
|---|---|---|---|---|---|---|
| `document_versions.document_id` | A-9 | A-9 | yes | root→version | **CASCADE** | a version has no existence apart from its document |
| `sla_definitions.stage_id` | A-16 | A-16 | yes | root→child | **CASCADE** | one SLA per stage |
| `memberships.team_id` | A-2 | A-2 | yes | **sibling** | **RESTRICT** | the membership outlives the team; deletion of a team must not delete a person's role |
| `workspaces.team_id` | A-2 | A-2 | yes | **sibling** | **RESTRICT** | archival state must survive the team row |
| `posting_legs.ledger_entry_id` | A-12 | A-12 | yes | root→child | **RESTRICT** | immutable composition (RI-5) |
| `extracted_data_records.document_id` | **A-10** | **A-9** | **no** | cross | **RESTRICT** | ADR-P0.6-B-007 — §4 |
| `extracted_data_records.document_version_id` | **A-10** | **A-9** | **no** | cross (to a child of A-9) | **RESTRICT** | a child of A-9 must not be able to destroy a foreign root — §4 |
| `deals.property_id` | A-8 | A-7 | no | cross | **RESTRICT** | a completed transaction keeps its object of record |
| `tasks.assignee_user_id` | A-24 | A-1 | no | cross | **RESTRICT** | reassignment is explicit, never implicit |

### 2.4 Anti-patterns this rule set forbids, in the exact words that used to appear here

| Pre-R1 statement | Why it was wrong |
|---|---|
| "Relationships between an aggregate root and its owned entities use `ON DELETE CASCADE`" — followed by a `CASCADE` from A-10 into A-9 | The sentence was right; the catalogue applied it across a boundary. A rule that is not checked against an ownership index is not a rule. |
| "Intra-Aggregate Root-to-Version → CASCADE" listed as a *category* rather than as an *edge* | A category invites the reader to classify new edges by analogy. RI-1…RI-6 do not. |
| "Posting legs cascade from LedgerEntry (immutable upon insert)" above `ON DELETE RESTRICT` | PC-PI-07: the comment asserted the opposite of the DDL in the same block. Withdrawn in §5. |
| "acquire row locks in strict lexicographical order of entity type and UUID" | PC-PI-08: not implementable, and not a global order. Replaced in §8. |

---

## 3. Aggregate Boundary Register — the Mechanical Check

### 3.1 The register

Counts are of **foreign-key edges**, not of tables. `CASCADE out` counts edges whose parent is a table of
this aggregate; `RESTRICT intra` counts intra-aggregate edges that are deliberately not cascades (RI-4,
RI-5); `inbound cross` counts edges from *other* aggregates whose parent is a table of this aggregate — all
of which are `RESTRICT` by RI-2.

| A | Root table | Owned children (C03 §2.3) | CASCADE out | RESTRICT intra | Inbound cross (RESTRICT) |
|---|---|---|---|---|---|
| A-1 | `public.users` | `user_credentials`, `user_sessions`, `user_mfa_devices`, `user_recovery_tokens` | 4 | 0 | 23 rows — 21 single-column rows across A-2, A-3, A-4, A-6, A-8, A-9, A-10, A-11, A-12, A-14, A-19, A-21, A-23, A-24, A-27, plus the `created_by` and `updated_by` groups — = 66 constraints |
| A-2 | `app.organizations` | `teams`, `memberships`, `invitations`, `delegations`, `workspaces`, `business_ownership` | 4 | 2 | A-13 `tax_regimes.organization_id` |
| A-3 | `public.tenants` | `tenant_configurations` | 1 | 0 | all 51 tenant-scoped `app` tables |
| A-4 | `app.clients` | `client_preferences`, `client_qualification_history` | 2 | 0 | A-6, A-8, A-9, A-24 |
| A-5 | `app.counterparties` | — | 0 | 0 | A-8 `deal_parties.counterparty_id` |
| A-6 | `app.relationships` | `interactions` | 1 | 0 | none |
| A-7 | `app.properties` | `listings`, `cadastral_references`, `property_rights` | 3 | 0 | A-8, A-9, A-24 |
| A-8 | `app.deals` | `deal_parties`, `deal_workflow_instances` | 2 | 0 | A-9, A-11, A-12, A-14, A-15, A-24 |
| A-9 | `app.documents` | `document_versions`, `document_access_grants` | 2 | 0 | **A-10 ×2** (the corrected edge, §4) |
| A-10 | `app.extracted_data_records` | `extracted_field_items` | 1 | 0 | none |
| A-11 | `app.financial_intents` | — | 0 | 0 | A-12 `ledger_entries.financial_intent_id` |
| A-12 | `app.ledger_entries` | `posting_legs`, `chart_of_accounts` | **0** | **2** (`posting_legs`, `reverses_entry_id`) | none |
| A-13 | `app.tax_regimes` | — | 0 | 0 | none |
| A-14 | `app.compliance_check_results` | — | 0 | 0 | none |
| A-15 | `app.risk_scores` | — | 0 | 0 | none |
| A-16 | `app.process_definitions` | `stage_definitions`, `sla_definitions` | 2 | 0 | A-17 `workflow_templates.process_definition_id` |
| A-17 | `app.workflow_templates` | — | 0 | 0 | none |
| A-18 | `app.automation_rules` | `automation_execution_logs` | 1 | 0 | none |
| A-19 | `app.ai_agents` | `ai_actions`, `ai_approval_gates` | 2 | 0 | none |
| A-20 | `app.ai_policies` | — | 0 | 0 | A-19 `ai_agents.policy_id` |
| A-21 | `app.knowledge_articles` | `knowledge_revisions` | 1 | 0 | none |
| A-22 | `app.metrics` | — | 0 | 0 | none |
| A-23 | `app.notifications` | — | 0 | 0 | none |
| A-24 | `app.tasks` | `task_activities`, `task_reminders` | 2 | 0 | none |
| A-25 | `app.integration_adapters` | — | 0 | 0 | none |
| A-26 | `app.feature_flags` | — | 0 | 0 | none |
| A-27 | `audit.audit_records` | — | 0 | 0 | none (append-only, partitioned, no inbound FK) |
| | **27 aggregates** | **32 child tables** (59 − 27) | **28** | **4** | **44 cross-boundary rows** |

Reconciliation: **28** `CASCADE` + **4** deliberate intra-aggregate refusals (2 sibling links + 2 immutable
compositions) = **32** intra-aggregate edges — which is C03 §5.4's 30 `Intra-C` rows plus its 2 `Intra-S`
rows, with the 4 refusals distributed as 2 of the `Intra-C` rows (53, 54) and both `Intra-S` rows — plus
**44** cross-boundary rows = **76 catalogue rows**. No edge is unaccounted for.

### 3.2 The complete set of 28 `CASCADE` edges

This is the exhaustive list. Anything not on it is `RESTRICT`. Every row satisfies RI-3 or RI-5's inverse:
child and parent carry the same aggregate letter.

| # | CASCADE edge | A | Why it is a composition |
|---|---|---|---|
| 1 | `user_credentials` → `users` | A-1 | 1:1 credential, no identity apart from the user |
| 2 | `user_sessions` → `users` | A-1 | time-bounded possession |
| 3 | `user_mfa_devices` → `users` | A-1 | a possessed secret without an owner is a leak |
| 4 | `user_recovery_tokens` → `users` | A-1 | short-lived possession |
| 5 | `teams` → `organizations` | A-2 | a team has no existence outside its organization |
| 6 | `memberships` → `organizations` | A-2 | the membership *is* the organization's grant |
| 7 | `invitations` → `organizations` | A-2 | issued by exactly one organization |
| 8 | `delegations` → `organizations` | A-2 | the delegation's scope is the organization |
| 9 | `tenant_configurations` → `tenants` | A-3 | 1:1 configuration row |
| 10 | `client_preferences` → `clients` | A-4 | 1:1 preferences row |
| 11 | `client_qualification_history` → `clients` | A-4 | change log meaningless without its client |
| 12 | `interactions` → `relationships` | A-6 | logged against exactly one relationship |
| 13 | `listings` → `properties` | A-7 | the market representation of one property |
| 14 | `cadastral_references` → `properties` | A-7 | the verification log of the property it verified |
| 15 | `property_rights` → `properties` | A-7 | a registered share has no detached meaning |
| 16 | `deal_parties` → `deals` | A-8 | a party row exists only inside one deal |
| 17 | `deal_workflow_instances` → `deals` | A-8 | 1:1 running state of the deal |
| 18 | `document_versions` → `documents` | A-9 | a version has no existence apart from its document |
| 19 | `document_access_grants` → `documents` | A-9 | a grant is scoped to one document |
| 20 | `extracted_field_items` → `extracted_data_records` | A-10 | a field item is part of one extraction payload |
| 21 | `stage_definitions` → `process_definitions` | A-16 | a stage exists only within its definition |
| 22 | `sla_definitions` → `stage_definitions` | A-16 | one SLA per stage (second level, still A-16) |
| 23 | `automation_execution_logs` → `automation_rules` | A-18 | rows describe executions of one rule |
| 24 | `ai_actions` → `ai_agents` | A-19 | a proposal cannot be attributed without its agent |
| 25 | `ai_approval_gates` → `ai_actions` | A-19 | one gate per action (second level, still A-19) |
| 26 | `knowledge_revisions` → `knowledge_articles` | A-21 | revision history of one article |
| 27 | `task_activities` → `tasks` | A-24 | part of the task's history |
| 28 | `task_reminders` → `tasks` | A-24 | a reminder is meaningless without its task |

Two rows (22, 25) are **second-level** cascades: `root → child → grandchild` inside one aggregate. That is
legal under RI-3 because all three tables carry the same owner. A second-level cascade that crossed a
boundary would still be illegal; none exists.

### 3.3 The two intra-aggregate `RESTRICT` edges (RI-4)

| # | Edge | A | Why not CASCADE |
|---|---|---|---|
| 29 | `memberships.team_id` → `teams` | A-2 | a person's role in the organization outlives their team assignment; CASCADE would delete a membership because a team was deleted |
| 30 | `workspaces.team_id` → `teams` | A-2 | the archived team workspace is retained state; removal path is `status = 'archived'` |

Plus the two immutable intra-aggregate RESTRICTs of RI-5 (`posting_legs`, `reverses_entry_id`), which are
counted in `RESTRICT intra` above rather than in this list because they are not sibling links.

### 3.4 The assertion, and how to falsify it

> **Assertion RI-A.** Zero `ON DELETE CASCADE` edges cross an aggregate boundary. Zero `ON DELETE SET NULL`
> edges exist anywhere. Every cross-boundary edge is `RESTRICT`.

This is checkable without reading prose. §11.1 publishes the ownership map as SQL and §11.2 the query that
returns any violating edge. A reviewer who runs both should get zero rows; a non-empty result is a defect in
whichever artifact introduced the edge.

---

## 4. `Document → ExtractedData` — the corrected edge (PC-PI-05)

### 4.1 Why these are two aggregates, and why that decides the FK

`app.documents` (A-9) and `app.extracted_data_records` (A-10) are **separate aggregates** by owner-approved
decision **ADR-P0.6-B-007** ("Document ≠ ExtractedData"). The rationale of that ADR is precisely that
neither may silently destroy the other: a document is a storage/lifecycle artefact under a retention
regime; an extraction is an intelligence output with its own review trail (`INV-032`/`INV-033`), its own
reviewer attribution and its own audit value.

The pre-R1 catalogue declared both of these FKs `ON DELETE CASCADE`:

```sql
-- WITHDRAWN (pre-R1 C05 §3.4). Both cascade across an aggregate boundary. Do not reinstate.
-- ALTER TABLE app.extracted_data_records
--     ADD CONSTRAINT fk_extracted_data_document
--     FOREIGN KEY (document_id) REFERENCES app.documents(document_id) ON DELETE CASCADE;
-- ALTER TABLE app.extracted_data_records
--     ADD CONSTRAINT fk_extracted_data_version
--     FOREIGN KEY (document_version_id) REFERENCES app.document_versions(version_id) ON DELETE CASCADE;
```

Three distinct harms, each sufficient on its own:

1. **It destroyed another aggregate's records.** Deleting a document (or a document version) silently
   removed the extraction rows — the exact coupling ADR-P0.6-B-007 exists to forbid.
2. **It cascaded from a child into a foreign root.** `app.document_versions` is itself a *child* of A-9. A
   cascade from a child table into a foreign aggregate root means the second-level delete reaches further
   than the first, which no composition claim covers.
3. **It destroyed the review trail.** The record of who reviewed an extraction, when, and with what
   confidence disappeared with the document — a retention hazard under L-006, where the statutory period
   is still unresolved (C14) and therefore may not be assumed short.

### 4.2 The corrected specification

Constraint names are canonical here (§6.1); the executable text is C03 §7.12 (`[S7.22]`), which is the
`CREATE TABLE` C10 executes.

```sql
-- Corrected. Cross-aggregate (A-10 -> A-9): RESTRICT, never CASCADE.
-- Specification form; executable form is C03 §7.12 [S7.22].
ALTER TABLE app.extracted_data_records
    ADD CONSTRAINT fk_extracted_data_records_document_id
    FOREIGN KEY (document_id) REFERENCES app.documents(document_id)
    ON DELETE RESTRICT ON UPDATE NO ACTION;

ALTER TABLE app.extracted_data_records
    ADD CONSTRAINT fk_extracted_data_records_document_version_id
    FOREIGN KEY (document_version_id) REFERENCES app.document_versions(version_id)
    ON DELETE RESTRICT ON UPDATE NO ACTION;
```

### 4.3 The runtime consequence, stated so it is not later reported as a bug

Because `app.document_versions` cascades from `app.documents` (intra-A-9, edge 18) while
`app.extracted_data_records` restricts `app.document_versions` and `app.documents`:

```
DELETE FROM app.documents WHERE document_id = $1;
-- ERROR:  update or delete on table "document_versions" violates foreign key constraint
--         "fk_extracted_data_records_document_version_id" on table "extracted_data_records"
-- SQLSTATE: 23503
```

**This failure is the designed behaviour.** Document retirement is a lifecycle transition
(`lifecycle_state`, `retention_legal_hold` — C07 §2, C09 §7), not a `DELETE`. A document that has been
extracted cannot be hard-deleted at all; it can be marked `ARCHIVED` and its content can be subject to a
retention decision. Extracted data leaves first, deliberately, through the workflow in §4.4.

### 4.4 The ordered erasure sequence for this pair

When policy *does* require the extraction evidence to go (a rejected extraction, an erasure request that
the retention policy permits, or tenant termination), the order is fixed and auditable:

| Step | Action | Actor | Evidence |
|---|---|---|---|
| 1 | Decide and record the retention basis for the extraction | Application + `audit.audit_records` | audit row: decision, basis, actor |
| 2 | `UPDATE app.extracted_data_records SET deleted_at = now()` | Application (soft) | tombstone; row and review trail still readable |
| 3 | If and only if the policy requires physical removal: `DELETE FROM app.extracted_data_records WHERE extracted_data_id = $1` | maintenance role, not `app_runtime` (C11) | audit row; `extracted_field_items` cascade (edge 20, legal — same aggregate) |
| 4 | Document may now be hard-deleted, if its own retention decision allows it | maintenance role | `document_versions`, `document_access_grants` cascade (intra-A-9) |

Step 3 is possible only *after* step 1 has produced a recorded basis, and only for the referencing
aggregate. There is no statement anywhere in this design that deletes a document and takes its extraction
with it.

### 4.5 Divergences this correction creates elsewhere — registered, not hidden

| Artifact | State | Disposition |
|---|---|---|
| C03 §7.12 / §5.2 | `RESTRICT` on both edges | conformant; authoritative executable text |
| C07 §2 (Tier-1 table diagram) | **still shows `ON DELETE CASCADE`** for both columns | **C07 is non-conformant and must be corrected.** Registered in C03 §8.4. C05 and C03 agree; C07 is the outstanding copy. |
| C10 step 7 `[S7.22]` | per C03 §8.2 DV-06 | follows C03 |
| §9 of this document | relies on the refusal | consistent with C03; C07's diagram does not change the physical decision |

---

## 5. `app.posting_legs` — the withdrawn comment (PC-PI-07)

The pre-R1 block carried a comment asserting the opposite of its own DDL:

```sql
-- WITHDRAWN (pre-R1 C05 §3.5): "Posting legs cascade from LedgerEntry (immutable upon insert)"
-- above a constraint that said ON DELETE RESTRICT. PC-PI-07.
```

The DDL was right and the comment was wrong. Replaced by:

```sql
-- Intra-A-12, deliberately RESTRICT and NOT a cascade (RI-5, PC-PI-07).
-- A posting whose header could be deleted would destroy double-entry balance.
-- Both tables are immutable (INV-038); neither can be deleted by any role.
ALTER TABLE app.posting_legs
    ADD CONSTRAINT fk_posting_legs_ledger_entry_id
    FOREIGN KEY (ledger_entry_id) REFERENCES app.ledger_entries(ledger_entry_id)
    ON DELETE RESTRICT ON UPDATE NO ACTION;
```

---

## 6. The Referential Integrity Catalogue

### 6.1 How to read this table

- **Row numbers are C03 §5.4's row numbers.** They are kept identical so the two catalogues can be diffed
  line by line; a row present in one and absent in the other is a defect, not a formatting difference.
- **Constraint names are canonical in this document.** C03 and C10 declare FKs inline (unnamed), which
  PostgreSQL materialises as `<table>_<column>_fkey`. The names here — `fk_<child_table>_<column>` — are the
  names Package D must use if it declares them by `ALTER TABLE`, so that introspection, error messages and
  `pg_constraint` queries are stable. Both naming forms describe the same constraint.
- **`Crosses boundary?`** is `No` only where child and parent carry the same aggregate letter (C03 §2.3).
- **`ON UPDATE`** is `NO ACTION` on **every** row: all keys are immutable surrogate UUIDs (RI-6). The column
  is present because a reviewer should be able to confirm that, rather than assume it.
- Rows 1–3 are **groups**: they describe one constraint shape replicated across many tables, with the member
  tables named in the justification. They are 51 + 25 + 22 = 98 physical constraints.

### 6.2 Catalogue

| # | FK name | Child table (owner) | Column | Parent table (owner) | Crosses boundary? | `ON DELETE` | `ON UPDATE` | Justification |
|---|---|---|---|---|---|---|---|---|
| 1 | `fk_<t>_tenant_id` *(group, 51 tables)* | all 51 tenant-scoped `app` tables | `tenant_id` | `public.tenants` (A-3) | **Yes** | **RESTRICT** | NO ACTION | The only tenant key (C03 §5.6). `NOT NULL` on every `app` row, so an unscoped row cannot exist. RESTRICT: a tenant cannot be deleted while any aggregate row exists in it — tenant removal is archive + purge, never a 51-table cascade. Members: `ai_actions`, `ai_agents`, `ai_approval_gates`, `ai_policies`, `automation_execution_logs`, `automation_rules`, `business_ownership`, `cadastral_references`, `chart_of_accounts`, `client_preferences`, `client_qualification_history`, `clients`, `compliance_check_results`, `counterparties`, `deal_parties`, `deal_workflow_instances`, `deals`, `delegations`, `document_access_grants`, `document_versions`, `documents`, `extracted_data_records`, `extracted_field_items`, `feature_flags`, `financial_intents`, `integration_adapters`, `interactions`, `invitations`, `knowledge_articles`, `knowledge_revisions`, `ledger_entries`, `listings`, `memberships`, `metrics`, `notifications`, `organizations`, `posting_legs`, `process_definitions`, `properties`, `property_rights`, `relationships`, `risk_scores`, `sla_definitions`, `stage_definitions`, `task_activities`, `task_reminders`, `tasks`, `tax_regimes`, `teams`, `workflow_templates`, `workspaces` |
| 2 | `fk_<t>_created_by` *(group, 25 tables)* | 25 tables carrying `created_by` | `created_by` | `public.users` (A-1) | **Yes** | **RESTRICT** | NO ACTION | Authorship is evidentiary. RESTRICT so user erasure can never blank or rewrite who created a record; anonymisation is a retention-policy action (C09), not a nulling. Members: `ai_agents`, `ai_policies`, `automation_rules`, `business_ownership`, `chart_of_accounts`, `clients`, `counterparties`, `deals`, `documents`, `extracted_data_records`, `feature_flags`, `financial_intents`, `integration_adapters`, `knowledge_articles`, `knowledge_revisions`, `organizations`, `process_definitions`, `properties`, `relationships`, `task_activities`, `tasks`, `tax_regimes`, `workflow_templates`, `workspaces`, `public.users` (self-reference) |
| 3 | `fk_<t>_updated_by` *(group, 22 tables)* | 22 tables carrying `updated_by` | `updated_by` | `public.users` (A-1) | **Yes** | **RESTRICT** | NO ACTION | Last-writer attribution; same rationale as row 2. Members: `ai_agents`, `ai_policies`, `automation_rules`, `chart_of_accounts`, `clients`, `counterparties`, `deals`, `documents`, `extracted_data_records`, `feature_flags`, `financial_intents`, `integration_adapters`, `knowledge_articles`, `organizations`, `process_definitions`, `properties`, `relationships`, `tasks`, `tax_regimes`, `workflow_templates`, `workspaces`, `public.users` |
| 4 | `fk_user_credentials_user_id` | `user_credentials` (A-1) | `user_id` | `public.users` (A-1) | No | **CASCADE** | NO ACTION | Composition (edge 1): 1:1 credential, no identity apart from the user. |
| 5 | `fk_user_sessions_user_id` | `user_sessions` (A-1) | `user_id` | `public.users` (A-1) | No | **CASCADE** | NO ACTION | Composition (edge 2): a session must never outlive its identity. |
| 6 | `fk_user_mfa_devices_user_id` | `user_mfa_devices` (A-1) | `user_id` | `public.users` (A-1) | No | **CASCADE** | NO ACTION | Composition (edge 3): an orphaned TOTP secret is a security liability. |
| 7 | `fk_user_recovery_tokens_user_id` | `user_recovery_tokens` (A-1) | `user_id` | `public.users` (A-1) | No | **CASCADE** | NO ACTION | Composition (edge 4): short-lived possession of one user. |
| 8 | `fk_delegations_delegate_user_id` | `delegations` (A-2) | `delegate_user_id` | `public.users` (A-1) | **Yes** | **RESTRICT** | NO ACTION | A-2 → A-1. An authorization record must survive either party's erasure (RP-013 attribution). |
| 9 | `fk_delegations_delegator_user_id` | `delegations` (A-2) | `delegator_user_id` | `public.users` (A-1) | **Yes** | **RESTRICT** | NO ACTION | A-2 → A-1, delegator side of row 8. |
| 10 | `fk_delegations_organization_id` | `delegations` (A-2) | `organization_id` | `organizations` (A-2) | No | **CASCADE** | NO ACTION | Composition (edge 8): delegation scope is bounded by the organization. |
| 11 | `fk_invitations_organization_id` | `invitations` (A-2) | `organization_id` | `organizations` (A-2) | No | **CASCADE** | NO ACTION | Composition (edge 7). |
| 12 | `fk_memberships_organization_id` | `memberships` (A-2) | `organization_id` | `organizations` (A-2) | No | **CASCADE** | NO ACTION | Composition (edge 6): the membership is the organization's grant of a role. |
| 13 | `fk_memberships_team_id` | `memberships` (A-2) | `team_id` | `teams` (A-2) | No — **sibling** | **RESTRICT** | NO ACTION | RI-4 (edge 29). A membership exists independently of its team assignment; CASCADE would delete a person's role because a team was deleted. |
| 14 | `fk_memberships_user_id` | `memberships` (A-2) | `user_id` | `public.users` (A-1) | **Yes** | **RESTRICT** | NO ACTION | A-2 → A-1. CASCADE would erase the organization's membership and role *history* on user deletion; RESTRICT forces an explicit offboarding decision. |
| 15 | `fk_teams_leader_user_id` | `teams` (A-2) | `leader_user_id` | `public.users` (A-1) | **Yes** | **RESTRICT** | NO ACTION | A-2 → A-1. A user hard-delete must not blank or delete the team; leadership transfer is an explicit org action. |
| 16 | `fk_teams_organization_id` | `teams` (A-2) | `organization_id` | `organizations` (A-2) | No | **CASCADE** | NO ACTION | Composition (edge 5). |
| 17 | `fk_workspaces_team_id` | `workspaces` (A-2) | `team_id` | `teams` (A-2) | No — **sibling** | **RESTRICT** | NO ACTION | RI-4 (edge 30). The 1:1 team workspace is retained as archival state; removal is `status = 'archived'`. |
| 18 | `fk_tenant_configurations_tenant_id` | `tenant_configurations` (A-3) | `tenant_id` | `public.tenants` (A-3) | No | **CASCADE** | NO ACTION | Composition (edge 9): 1:1 configuration (`uq_tenant_configurations_tenant`). |
| 19 | `fk_tenants_owner_user_id` | `public.tenants` (A-3) | `owner_user_id` | `public.users` (A-1) | **Yes** | **RESTRICT** | NO ACTION | A-3 → A-1. RESTRICT rather than SET NULL: nulling would be rejected by `ck_tenants_owner_required_for_independent` anyway (`23514`), so the dependency is declared instead of surfacing as a CHECK failure. |
| 20 | `fk_client_preferences_client_id` | `client_preferences` (A-4) | `client_id` | `clients` (A-4) | No | **CASCADE** | NO ACTION | Composition (edge 10): 1:1. |
| 21 | `fk_client_qualification_history_changed_by` | `client_qualification_history` (A-4) | `changed_by` | `public.users` (A-1) | **Yes** | **RESTRICT** | NO ACTION | A-4 → A-1. Preserves authorship of a qualification change (a regulated judgement). |
| 22 | `fk_client_qualification_history_client_id` | `client_qualification_history` (A-4) | `client_id` | `clients` (A-4) | No | **CASCADE** | NO ACTION | Composition (edge 11): rows stay append-only, but they have meaning only relative to their client. |
| 23 | `fk_clients_assigned_agent_id` | `clients` (A-4) | `assigned_agent_id` | `public.users` (A-1) | **Yes** | **RESTRICT** | NO ACTION | A-4 → A-1. Assignment is revocable; a user deletion must not orphan or delete client records. |
| 24 | `fk_interactions_relationship_id` | `interactions` (A-6) | `relationship_id` | `relationships` (A-6) | No | **CASCADE** | NO ACTION | Composition (edge 12). |
| 25 | `fk_relationships_agent_user_id` | `relationships` (A-6) | `agent_user_id` | `public.users` (A-1) | **Yes** | **RESTRICT** | NO ACTION | A-6 → A-1. The agent is one endpoint of the relationship; identity may not vanish underneath a live one. |
| 26 | `fk_relationships_client_id` | `relationships` (A-6) | `client_id` | `clients` (A-4) | **Yes** | **RESTRICT** | NO ACTION | A-6 → A-4. CRM history blocks a client's hard deletion rather than disappearing with it. |
| 27 | `fk_cadastral_references_property_id` | `cadastral_references` (A-7) | `property_id` | `properties` (A-7) | No | **CASCADE** | NO ACTION | Composition (edge 14). |
| 28 | `fk_listings_property_id` | `listings` (A-7) | `property_id` | `properties` (A-7) | No | **CASCADE** | NO ACTION | Composition (edge 13). |
| 29 | `fk_property_rights_property_id` | `property_rights` (A-7) | `property_id` | `properties` (A-7) | No | **CASCADE** | NO ACTION | Composition (edge 15). |
| 30 | `fk_deal_parties_client_id` | `deal_parties` (A-8) | `client_id` | `clients` (A-4) | **Yes** | **RESTRICT** | NO ACTION | A-8 → A-4. The deal's party list is transaction evidence and must survive client archival. |
| 31 | `fk_deal_parties_counterparty_id` | `deal_parties` (A-8) | `counterparty_id` | `counterparties` (A-5) | **Yes** | **RESTRICT** | NO ACTION | A-8 → A-5, bank/notary/developer side of row 30. |
| 32 | `fk_deal_parties_deal_id` | `deal_parties` (A-8) | `deal_id` | `deals` (A-8) | No | **CASCADE** | NO ACTION | Composition (edge 16). |
| 33 | `fk_deal_parties_user_id` | `deal_parties` (A-8) | `user_id` | `public.users` (A-1) | **Yes** | **RESTRICT** | NO ACTION | A-8 → A-1: an internal agent recorded as a party. |
| 34 | `fk_deal_workflow_instances_deal_id` | `deal_workflow_instances` (A-8) | `deal_id` | `deals` (A-8) | No | **CASCADE** | NO ACTION | Composition (edge 17), 1:1. |
| 35 | `fk_deals_lead_agent_id` | `deals` (A-8) | `lead_agent_id` | `public.users` (A-1) | **Yes** | **RESTRICT** | NO ACTION | A-8 → A-1. The accountable agent cannot be deleted from under a deal. |
| 36 | `fk_deals_property_id` | `deals` (A-8) | `property_id` | `properties` (A-7) | **Yes** | **RESTRICT** | NO ACTION | A-8 → A-7. A completed transaction keeps its object of record; the deal outlives the listing. |
| 37 | `fk_document_access_grants_document_id` | `document_access_grants` (A-9) | `document_id` | `documents` (A-9) | No | **CASCADE** | NO ACTION | Composition (edge 19): a grant dies with the document it scopes. |
| 38 | `fk_document_access_grants_granted_to_user_id` | `document_access_grants` (A-9) | `granted_to_user_id` | `public.users` (A-1) | **Yes** | **RESTRICT** | NO ACTION | A-9 → A-1. An access grant must remain attributable after the user's erasure decision — refusal, not nulling. |
| 39 | `fk_document_versions_document_id` | `document_versions` (A-9) | `document_id` | `documents` (A-9) | No | **CASCADE** | NO ACTION | Composition (edge 18): rows are immutable, but the version set belongs to one document. |
| 40 | `fk_document_versions_uploaded_by` | `document_versions` (A-9) | `uploaded_by` | `public.users` (A-1) | **Yes** | **RESTRICT** | NO ACTION | A-9 → A-1. Preserves who supplied the bytes. |
| 41 | `fk_documents_client_id` | `documents` (A-9) | `client_id` | `clients` (A-4) | **Yes** | **RESTRICT** | NO ACTION | A-9 → A-4: documents are retained for the regulatory period and must not vanish with the client. |
| 42 | `fk_documents_deal_id` | `documents` (A-9) | `deal_id` | `deals` (A-8) | **Yes** | **RESTRICT** | NO ACTION | A-9 → A-8. Deletion is a retention decision, not a cascade. |
| 43 | `fk_documents_property_id` | `documents` (A-9) | `property_id` | `properties` (A-7) | **Yes** | **RESTRICT** | NO ACTION | A-9 → A-7, same retention rationale. |
| 44 | `fk_extracted_data_records_document_id` | `extracted_data_records` (A-10) | `document_id` | `documents` (A-9) | **Yes** | **RESTRICT** | NO ACTION | **THE corrected edge** (§4, PC-PI-05, RI-2). A-10 ≠ A-9 by ADR-P0.6-B-007. A document with extractions cannot be hard-deleted (`23503`); retirement is a lifecycle transition. |
| 45 | `fk_extracted_data_records_document_version_id` | `extracted_data_records` (A-10) | `document_version_id` | `document_versions` (A-9) | **Yes** | **RESTRICT** | NO ACTION | Second half of the correction: the parent is a *child* of A-9, so a cascade here would let a child table destroy a foreign aggregate root. |
| 46 | `fk_extracted_data_records_reviewer_user_id` | `extracted_data_records` (A-10) | `reviewer_user_id` | `public.users` (A-1) | **Yes** | **RESTRICT** | NO ACTION | A-10 → A-1. The human review decision must remain attributable (INV-032/033). |
| 47 | `fk_extracted_field_items_extracted_data_id` | `extracted_field_items` (A-10) | `extracted_data_id` | `extracted_data_records` (A-10) | No | **CASCADE** | NO ACTION | Composition (edge 20): a field item is part of one payload. |
| 48 | `fk_financial_intents_approved_by` | `financial_intents` (A-11) | `approved_by` | `public.users` (A-1) | **Yes** | **RESTRICT** | NO ACTION | A-11 → A-1. Approval remains attributable for the whole retention period. |
| 49 | `fk_financial_intents_deal_id` | `financial_intents` (A-11) | `deal_id` | `deals` (A-8) | **Yes** | **RESTRICT** | NO ACTION | A-11 → A-8. An obligation must not disappear with the deal it was raised for. |
| 50 | `fk_ledger_entries_deal_id` | `ledger_entries` (A-12) | `deal_id` | `deals` (A-8) | **Yes** | **RESTRICT** | NO ACTION | A-12 → A-8. Ledger rows are the permanent financial record of the deal. |
| 51 | `fk_ledger_entries_financial_intent_id` | `ledger_entries` (A-12) | `financial_intent_id` | `financial_intents` (A-11) | **Yes** | **RESTRICT** | NO ACTION | A-12 → A-11. The posting is the executed form of the intent and outlives it. |
| 52 | `fk_ledger_entries_posted_by` | `ledger_entries` (A-12) | `posted_by` | `public.users` (A-1) | **Yes** | **RESTRICT** | NO ACTION | A-12 → A-1. The posting actor is part of the audit chain (INV-038). |
| 53 | `fk_ledger_entries_reverses_entry_id` | `ledger_entries` (A-12) | `reverses_entry_id` | `ledger_entries` (A-12) | No — self | **RESTRICT** | NO ACTION | RI-5. A correction chain must stay traversable; both rows are immutable, so RESTRICT states an impossibility rather than enabling a cascade that no one may trigger. |
| 54 | `fk_posting_legs_ledger_entry_id` | `posting_legs` (A-12) | `ledger_entry_id` | `ledger_entries` (A-12) | No | **RESTRICT** | NO ACTION | RI-5 and PC-PI-07 (§5). Composition-shaped, but a posting whose header could be deleted destroys double-entry balance. |
| 55 | `fk_tax_regimes_organization_id` | `tax_regimes` (A-13) | `organization_id` | `organizations` (A-2) | **Yes** | **RESTRICT** | NO ACTION | A-13 → A-2. Deleting the legal entity must not silently change the tenant's tax posture. |
| 56 | `fk_compliance_check_results_deal_id` | `compliance_check_results` (A-14) | `deal_id` | `deals` (A-8) | **Yes** | **RESTRICT** | NO ACTION | A-14 → A-8. A check result is evidence about a deal and is retained with it. |
| 57 | `fk_compliance_check_results_performed_by` | `compliance_check_results` (A-14) | `performed_by` | `public.users` (A-1) | **Yes** | **RESTRICT** | NO ACTION | A-14 → A-1. The performer of a regulatory check must remain identifiable. |
| 58 | `fk_compliance_check_results_reviewed_by` | `compliance_check_results` (A-14) | `reviewed_by` | `public.users` (A-1) | **Yes** | **RESTRICT** | NO ACTION | A-14 → A-1, reviewing officer. |
| 59 | `fk_risk_scores_deal_id` | `risk_scores` (A-15) | `deal_id` | `deals` (A-8) | **Yes** | **RESTRICT** | NO ACTION | A-15 → A-8. Past scores are retained for model audit after the deal closes. |
| 60 | `fk_sla_definitions_stage_id` | `sla_definitions` (A-16) | `stage_id` | `stage_definitions` (A-16) | No | **CASCADE** | NO ACTION | Composition (edge 22), 1:1 per stage. |
| 61 | `fk_stage_definitions_process_definition_id` | `stage_definitions` (A-16) | `process_definition_id` | `process_definitions` (A-16) | No | **CASCADE** | NO ACTION | Composition (edge 21). |
| 62 | `fk_workflow_templates_process_definition_id` | `workflow_templates` (A-17) | `process_definition_id` | `process_definitions` (A-16) | **Yes** | **RESTRICT** | NO ACTION | A-17 → A-16. A template must not survive as an orphan; deletion of the definition is refused while templates exist. |
| 63 | `fk_automation_execution_logs_automation_rule_id` | `automation_execution_logs` (A-18) | `automation_rule_id` | `automation_rules` (A-18) | No | **CASCADE** | NO ACTION | Composition (edge 23). The durable audit trail of the deletion itself is in A-27, not here. |
| 64 | `fk_ai_actions_ai_agent_id` | `ai_actions` (A-19) | `ai_agent_id` | `ai_agents` (A-19) | No | **CASCADE** | NO ACTION | Composition (edge 24). |
| 65 | `fk_ai_agents_policy_id` | `ai_agents` (A-19) | `policy_id` | `ai_policies` (A-20) | **Yes** | **RESTRICT** | NO ACTION | A-19 → A-20. An agent without a resolvable policy would be unbounded: the reference must be repointed deliberately, never nulled. |
| 66 | `fk_ai_approval_gates_action_id` | `ai_approval_gates` (A-19) | `action_id` | `ai_actions` (A-19) | No | **CASCADE** | NO ACTION | Composition (edge 25), one gate per action. |
| 67 | `fk_ai_approval_gates_decided_by` | `ai_approval_gates` (A-19) | `decided_by` | `public.users` (A-1) | **Yes** | **RESTRICT** | NO ACTION | A-19 → A-1. Human approval is the control point of the AI boundary (B10). |
| 68 | `fk_knowledge_revisions_knowledge_article_id` | `knowledge_revisions` (A-21) | `knowledge_article_id` | `knowledge_articles` (A-21) | No | **CASCADE** | NO ACTION | Composition (edge 26); individual revision rows stay immutable. |
| 69 | `fk_notifications_recipient_user_id` | `notifications` (A-23) | `recipient_user_id` | `public.users` (A-1) | **Yes** | **RESTRICT** | NO ACTION | A-23 → A-1. A delivery record must not be orphaned by erasure; it is anonymised by retention policy, not by nulling. |
| 70 | `fk_task_activities_task_id` | `task_activities` (A-24) | `task_id` | `tasks` (A-24) | No | **CASCADE** | NO ACTION | Composition (edge 27). |
| 71 | `fk_task_reminders_task_id` | `task_reminders` (A-24) | `task_id` | `tasks` (A-24) | No | **CASCADE** | NO ACTION | Composition (edge 28). |
| 72 | `fk_tasks_assignee_user_id` | `tasks` (A-24) | `assignee_user_id` | `public.users` (A-1) | **Yes** | **RESTRICT** | NO ACTION | A-24 → A-1. An assigned task cannot lose its assignee silently; reassignment is explicit. |
| 73 | `fk_tasks_client_id` | `tasks` (A-24) | `client_id` | `clients` (A-4) | **Yes** | **RESTRICT** | NO ACTION | A-24 → A-4. The task references the client it serves. |
| 74 | `fk_tasks_deal_id` | `tasks` (A-24) | `deal_id` | `deals` (A-8) | **Yes** | **RESTRICT** | NO ACTION | A-24 → A-8. The task references the deal it serves. |
| 75 | `fk_tasks_property_id` | `tasks` (A-24) | `property_id` | `properties` (A-7) | **Yes** | **RESTRICT** | NO ACTION | A-24 → A-7. The task references the property it serves. |
| 76 | `fk_audit_records_actor_user_id` | `audit.audit_records` (A-27) | `actor_user_id` | `public.users` (A-1) | **Yes** | **RESTRICT** | NO ACTION | A-27 → A-1. The actor of an audit event is the event's evidentiary value (INV-070); erasure is anonymisation under retention policy. |

### 6.3 Reconciliation

| Measure | Count | Derivation |
|---|---|---|
| Catalogue rows | 76 | rows 1–76 |
| Physical constraints | **171** | 73 single-column rows + (51 + 25 + 22) grouped |
| `ON DELETE CASCADE` constraints | 28 | all inside a single aggregate (§3.2) |
| `ON DELETE RESTRICT` constraints | 143 | 171 − 28 |
| Cross-boundary constraints | **137** | 51 (`tenant_id`) + 24 of 25 (`created_by`; `public.users`'s is A-1 → A-1) + 21 of 22 (`updated_by`; same) + 41 single-column rows |
| Intra-aggregate constraints | **34** | 28 cascade + 4 refusals + the 2 `public.users` self-references in the `created_by`/`updated_by` groups |
| `ON DELETE SET NULL` / `SET DEFAULT` | **0** | RI-6 |
| `ON UPDATE` other than `NO ACTION` | **0** | RI-6 |

137 + 34 = 171. The `public.users` self-reference is the only reason the `created_by`/`updated_by` groups
are not wholly cross-boundary, and it is why the arithmetic above names them explicitly rather than
subtracting group totals from group sizes.

---

## 7. Identity-only references that deliberately carry **no** foreign key

A cross-aggregate reference is identity-only (RI-2). An FK is added only where a dangling identity would
corrupt an invariant this schema states. The following columns store an identity and are intentionally
unconstrained — published so that no implementer adds an FK "for consistency":

| Column | Refers to | Why no FK |
|---|---|---|
| `deal_workflow_instances.process_definition_id` | `process_definitions` (A-16) | A running instance must survive archiving/replacement of the definition it was instantiated from; its `state_data` snapshot is the authority for the run. |
| `deal_workflow_instances.current_stage_id` | `stage_definitions` (A-16) | Same, and the stage may be reordered by a later definition version. |
| `ai_actions.context_entity_id` | any aggregate | Polymorphic by design (`action_type` chooses the target); enforced by the AI gateway. An FK could point at exactly one table. |
| `business_ownership.owned_record_id` + `owned_record_type` | client / counterparty / property / deal / document / knowledge_article | Polymorphic; B03 §3.6 gives no single target table. `UNIQUE (tenant_id, owned_record_type, owned_record_id)` guarantees exactly one owner per record (C03 §7.6). |
| `business_ownership.owner_id` + `owner_type` | `organizations` (A-2) or `public.users` (A-1) | Polymorphic by mandate. RESTRICT semantics are an application invariant: the ownership row must be removed or transferred **before** the owner or the owned record is hard-deleted. |
| `audit.audit_records.entity_id` | any aggregate | Audit is an append-only cross-domain log; an FK would let audit rows block deletion of the entities they describe, and would let a partitioned child table be locked by aggregate deletes. |
| `audit.audit_records.tenant_id` | `public.tenants` | Deliberate (C10 §14): audit rows must survive tenant archival/deletion for the retention period. Still RLS-scoped (C04 §6.2). |
| `posting_legs.account_code` | `chart_of_accounts.account_code` | Value reference, not identity: historical postings must stay readable if a chart entry is retired. Uniqueness of `(tenant_id, account_code)` is enforced on the chart itself. |
| `outbox.outbox_events.aggregate_id` | any aggregate | Infrastructure: the outbox must be writable inside the producing transaction without an FK to every aggregate table (C08). |
| `business_ownership` (entire row) | n/a | Not a composition of any aggregate: it is the assignment relation. Never cascaded, never removed implicitly. |

---

## 8. Cross-Aggregate Transactions and Lock Discipline (PC-PI-08)

### 8.1 The withdrawn instruction

C05 §4 previously read:

> "When transactions update multiple records across aggregates, they must acquire row locks in strict
> lexicographical order of entity type and UUID to prevent PostgreSQL transaction deadlocks."

This is unactionable for three reasons and has been **withdrawn**:

1. **UUID ordering is not a global order across independent transactions.** Two writers ordering by
   `uuid` value will still take the same two rows in opposite order if they touch different subsets, and
   the comparison itself is not stable across the application's different representations (text vs binary
   vs collation).
2. **"Entity type" ordering is undefined.** Alphabetical by table name? By aggregate number? Two teams
   implementing it differently is exactly the failure mode the sentence was meant to prevent.
3. **It is stated at the wrong altitude.** Deadlock is caused by *lock acquisition order across
   transactions*, and the schema already has one narrow row per aggregate whose lock serialises precisely
   the writers that can conflict (`outbox.aggregate_sequences`, C08 §2.3). A rule that ignores the
   mechanism that exists is not a rule.

### 8.2 The rules that replace it

> **LD-1 — One aggregate per transaction, by default.** A transaction writes inside exactly one aggregate
> boundary. This is not a performance guideline: B04/B15 define the aggregate as the consistency boundary,
> and a transaction that spans two of them has taken a business invariant outside the scope of any single
> lock.

> **LD-2 — Multi-aggregate transactions acquire `aggregate_sequences` in ascending `aggregate_id`.** When a
> transaction must touch more than one aggregate (they exist: D6 deal + task + notification fan-out, and
> ledger posting), it allocates its outbox sequences in **ascending `aggregate_id` order** before writing
> the aggregates themselves. Because the `ON CONFLICT DO UPDATE` on `outbox.aggregate_sequences` takes an
> exclusive row lock on the conflicting tuple (C08 §2.3), that row lock **is** the aggregate-level
> serialization point. Acquiring them in a total order removes every cycle between two such transactions.
> This is C08 §2.3's normative rule; this document does not restate a second version of it.

> **LD-3 — A multi-aggregate transaction that emits no event takes explicit row locks in the same order.**
> `SELECT … FOR UPDATE` on each aggregate root, ascending by `aggregate_id`, before the first write. There
> is exactly one ordering key in this schema — the aggregate's UUID — and both LD-2 and LD-3 use it. There
> is no second key, and no lexicographic comparison of anything else.

> **LD-4 — Never hold a lock across an HTTP boundary.** No transaction is open while a request to an
> external provider (Rosreestr, portal, bank, OCR vendor, SMTP) is in flight. The pattern is: commit the
> local state and the outbox row, then dispatch; the provider's answer arrives as a *new* transaction. This
> is what makes a 40-second Rosreestr timeout a queue delay rather than a lock held for 40 seconds across
> every writer of that aggregate.

> **LD-5 — `40P01` and `40001` mean retry the whole transaction.** `deadlock_detected` and
> `serialization_failure` abort the transaction; the correct handling is to re-run it from the beginning
> with bounded exponential backoff and jitter — never to retry a single statement, never to log-and-continue,
> and never to "fix" it by reordering statements inside the retry. Retry is safe *because* the transaction is
> idempotent: `outbox.event_dedup` is keyed on `event_id` and `outbox.aggregate_sequences` is the ordering
> authority, so a replayed attempt cannot produce a duplicate event or a gap (C08 §2.2, §2.3).
> A deadlock is also a defect signal: it is logged with both statement texts and alerted on when the rate
> exceeds the deployment threshold, because a persistent deadlock is a missing LD-2/LD-3, not bad luck.

> **LD-6 — A `RESTRICT` refusal is not a lock conflict.** `23503` (foreign key violation) and `23514`
> (check violation) are **not** retryable. They mean the workflow tried to delete a parent whose children
> still exist (§9). Retrying them produces the same error forever; the fix is the erasure sequence, not a
> backoff loop. Treating `23503` as transient is the single most likely way a Package D team converts a
> designed refusal into an infinite retry loop.

### 8.3 Transaction-scoped settings a deployment must set (not set by this document)

C10 sets `lock_timeout = '10s'` for the **bootstrap session only**. The runtime role's settings are a
Package D concern and are stated here only as requirements, not as executed configuration:

| Setting | Requirement | Why |
|---|---|---|
| `lock_timeout` | finite (e.g. `5s`) | a lock wait that never ends is an outage with no error message |
| `statement_timeout` | finite | bounds the aggregate-level serialization of LD-2 |
| `idle_in_transaction_session_timeout` | finite and short | enforces LD-4 mechanically: a session parked mid-transaction during an HTTP call is terminated |
| `deadlock_timeout` | server default is acceptable | lowering it trades CPU for latency; raising it hides LD-2 violations |

---

## 9. Lifecycle and Retention Consequences of `RESTRICT`

`RESTRICT` is not a conservative default chosen for safety margin. It changes what "delete" means in this
product, and the consequences must be stated where an implementer will meet them.

### 9.1 Deletion becomes an ordered, explicit, audited sequence

With 143 refusing constraints and 28 cascades confined to 27 aggregates, a hard delete is only possible in
one direction: **leaves first**. Formally, the erasure order is a reverse topological order of the FK DAG.
For a whole tenant's end-of-retention purge, that order is:

```
A-10 extracted data
  → A-9 documents (versions, grants cascade)
  → A-24 tasks (activities, reminders cascade)
  → A-14 compliance results, A-15 risk scores
  → A-12 ledger entries + posting legs  ← see §9.3, this is the binding constraint
  → A-11 financial intents
  → A-8 deals (parties, workflow instances cascade)
  → A-9 documents anchored to now-deleted deals (already removed above)
  → A-7 properties (listings, cadastral refs, rights cascade), A-4 clients, A-5 counterparties, A-6 relationships
  → A-13 tax regimes, A-16…A-26 configuration and operational aggregates
  → A-2 organizations (teams, memberships, invitations, delegations, workspaces, business_ownership cascade)
  → A-3 tenants (tenant_configurations cascades)
```

Every step is a separate audited operation. There is no single statement that removes a tenant and its
data, and that is deliberate: a statement that can do that is a statement that can be run by mistake.

### 9.2 Five consequences, and what each one rules out

| Consequence | What it rules out |
|---|---|
| **Orphans are impossible.** Every non-null identity column either references an existing row or the delete is refused. There is no window in which a child outlives its parent, so no reconciliation job and no "dangling reference" report is needed. | Repair jobs, soft-delete reapers, and the class of bug where an FK error surfaces months later in an unrelated query. |
| **Retention is expressed through soft delete and archival, never through cascade.** `deleted_at` (26 tables, C03 §4.3), `status = 'ARCHIVED'/'archived'` (tenants, workspaces, documents, listings), and partition detach-and-archive (audit, C09 §7.3) are the retention mechanisms. Cascade would express retention as "the row is gone", which no legal position in this package supports while L-006 is unresolved. | Using a delete as a retention tool; a "cleanup job" that removes evidence on a schedule nobody reviewed. |
| **Erasure is a workflow with a recorded basis.** A `23503` is the trigger to go and find the ordering, the legal basis, and the approver — and to write an `audit.audit_records` row before the physical delete (§4.4). | Silent destruction; irreversibility without a decision. |
| **The longest retention in a reference chain governs the whole chain.** `ledger_entries` references `deals` with RESTRICT, and the ledger is retained longest. Therefore a deal **cannot** be physically deleted while any ledger row references it, no matter what the deal's own retention period says. | A retention policy computed per-table. Physical deletion is per *chain*, and the chain's horizon is its maximum. This is the single most important operational consequence of RI-2 and is invisible in a per-table retention matrix. |
| **Deletion is a privilege question, not an integrity question.** `RESTRICT` decides what is *possible*; C11's grant layer decides what is *permitted*. A role that cannot `DELETE` at all (as `app_runtime` should not, C11 §3) never meets these refusals in production, which is why the refusals are a backstop for the maintenance path rather than a normal control-flow branch. | Relying on FK errors as an authorization mechanism. |

### 9.3 What `RESTRICT` does **not** do

Stated because each one was, at some point in this package's history, assumed:

1. **It does not prevent soft deletion.** `UPDATE … SET deleted_at = now()` is unaffected by an FK. A parent
   can be tombstoned while children remain live and visible; §9.4 covers the interaction.
2. **It does not enforce tenant boundaries.** Foreign-key checks run as the constraint owner and bypass RLS
   (C04 §4.4, C11 §3.3). A child row in tenant A can reference a parent row in tenant B and no `RESTRICT`
   will object — see §10.1, which registers this as an open risk rather than a solved problem.
3. **It does not enforce cardinality.** "One active listing per property per channel" is a partial unique
   index (C06), not an FK.
4. **It does not survive a `TRUNCATE`.** `TRUNCATE` ignores FK actions unless all referencing tables are
   truncated in the same statement; `CASCADE` on `TRUNCATE` is a separate keyword with separate semantics.
   The defence is the grant layer (C11), not this catalogue.
5. **It does not order anything.** RI-2 does not choose *which* child is removed first; §9.1 does, and that
   order lives in the erasure job, not in the schema.

### 9.4 Soft delete and the intra-aggregate cascades

If a root row is soft-deleted, its children remain physically present and live. This is correct — the
children are the history of a tombstoned parent — but it has one consequence that belongs in the
uniqueness strategy rather than here: children carrying their own business keys keep those keys occupied
while the parent is only tombstoned. C06 §4 states the rule; this document only records that the FK layer
neither causes nor fixes it.

---

## 10. Residual Risks and Registered Divergences

Published so that a reviewer can distinguish "decided" from "not decided". None of these is closed by this
revision.

### 10.1 D-RI-01 — C04 and C11 claim composite `(tenant_id, <pk>)` foreign keys that do not exist

C04 §R6 and §5, and C11 §T10 and §R6, all state that cross-tenant FK references are prevented by
"composite `(tenant_id, <pk>)` FKs in C05". **No such constraint exists in this document, in C03, or in
C10.** Every FK in §6 is a single-column reference to a surrogate UUID primary key.

| Aspect | Statement |
|---|---|
| The risk is real | FK validation runs as the constraint owner and bypasses RLS. A row written with `tenant_id = A` and `deal_id` belonging to tenant B is accepted by the database. |
| Why it was not fixed here | A composite FK requires a `UNIQUE (tenant_id, <pk>)` on every parent table and a matching two-column key on every child — 171 constraints become 171 two-column constraints plus ~44 new unique indexes. That is a table-shape change (C03's authority) with a measurable write and storage cost, and it would invalidate the byte-identical DDL commitment for `app.workspaces` / `app.business_ownership` (C10 §13). It is not a correction this document may make unilaterally. |
| Interim mitigation | The tenant context is set per transaction (`app.current_tenant_id`, C10 §10.1) and every write path derives `tenant_id` from it, not from the payload. RLS `WITH CHECK` rejects a row whose `tenant_id` differs from the session's, so the *row's own* tenant column cannot be forged; what remains possible is a cross-tenant *reference* inside an otherwise valid row. |
| Decision required | Package D / owner: either (a) implement composite keys as a schema change with the index cost measured, or (b) accept single-column FKs and correct C04/C11 to state the residual risk instead of a mechanism. **As written, C04 and C11 are wrong about what C05 contains.** |

### 10.2 D-RI-02 — C07 §2 still declares the withdrawn `CASCADE`

C07's Tier-1 diagram shows `ON DELETE CASCADE` for both `document_id` and `document_version_id`. C05 §4 and
C03 §7.12 declare `RESTRICT`. **C07 is non-conformant.** Registered in C03 §8.4; not edited here (out of
this artifact's scope).

### 10.3 D-RI-03 — `audit.audit_records.tenant_id` has no foreign key

Deliberate (§7) and in tension with RI-2's spirit: audit rows outlive tenants, so an FK would either block
tenant deletion forever or force audit deletion. The trade is stated rather than hidden: **audit integrity
is chosen over referential completeness for exactly one column.** Consequence: an audit row can carry a
`tenant_id` whose tenant no longer exists, and that is the intended end state of an archived tenant.

### 10.4 D-RI-04 — no `DEFERRABLE` constraints means some multi-table writes need ordering discipline

Because RI-6 forbids deferral, a transaction that inserts a child before its parent fails immediately.
Normal aggregate writes are unaffected (root then children). Ledger posting — which must insert entries and
legs and bump `aggregate_sequences` — must insert in dependency order inside its own transaction. This is a
developer obligation, not a schema guarantee; it is recorded so that it is not discovered as an "unexpected"
`23503` during Package D.

### 10.5 Not a divergence: `public.tenants` has no FK to itself

`public.tenants` carries no `tenant_id`. Stated only to close the obvious question a reviewer will ask when
diffing §6 row 1 against a table that has no tenant column.

---

## 11. Verification Probes (read-only, unexecuted)

These are the checks C12 should run first, because a failure in any of them invalidates every downstream
integrity claim. All are read-only. None has been executed.

### 11.1 The ownership map, as data

```sql
-- Ownership map of C03 §2.3, expressed so that it can be joined against pg_constraint.
WITH ownership (table_name, aggregate) AS (VALUES
    ('public.users','A-1'), ('public.user_credentials','A-1'), ('public.user_sessions','A-1'),
    ('public.user_mfa_devices','A-1'), ('public.user_recovery_tokens','A-1'),
    ('app.organizations','A-2'), ('app.teams','A-2'), ('app.memberships','A-2'),
    ('app.invitations','A-2'), ('app.delegations','A-2'), ('app.workspaces','A-2'),
    ('app.business_ownership','A-2'),
    ('public.tenants','A-3'), ('public.tenant_configurations','A-3'),
    ('app.clients','A-4'), ('app.client_preferences','A-4'), ('app.client_qualification_history','A-4'),
    ('app.counterparties','A-5'),
    ('app.relationships','A-6'), ('app.interactions','A-6'),
    ('app.properties','A-7'), ('app.listings','A-7'), ('app.cadastral_references','A-7'),
    ('app.property_rights','A-7'),
    ('app.deals','A-8'), ('app.deal_parties','A-8'), ('app.deal_workflow_instances','A-8'),
    ('app.documents','A-9'), ('app.document_versions','A-9'), ('app.document_access_grants','A-9'),
    ('app.extracted_data_records','A-10'), ('app.extracted_field_items','A-10'),
    ('app.financial_intents','A-11'),
    ('app.ledger_entries','A-12'), ('app.posting_legs','A-12'), ('app.chart_of_accounts','A-12'),
    ('app.tax_regimes','A-13'),
    ('app.compliance_check_results','A-14'), ('app.risk_scores','A-15'),
    ('app.process_definitions','A-16'), ('app.stage_definitions','A-16'), ('app.sla_definitions','A-16'),
    ('app.workflow_templates','A-17'),
    ('app.automation_rules','A-18'), ('app.automation_execution_logs','A-18'),
    ('app.ai_agents','A-19'), ('app.ai_actions','A-19'), ('app.ai_approval_gates','A-19'),
    ('app.ai_policies','A-20'),
    ('app.knowledge_articles','A-21'), ('app.knowledge_revisions','A-21'),
    ('app.metrics','A-22'), ('app.notifications','A-23'),
    ('app.tasks','A-24'), ('app.task_activities','A-24'), ('app.task_reminders','A-24'),
    ('app.integration_adapters','A-25'), ('app.feature_flags','A-26'),
    ('audit.audit_records','A-27')
)
SELECT count(*) AS mapped_tables FROM ownership;   -- expected: 59
```

### 11.2 RI-A — no cascade may cross an aggregate boundary

```sql
-- Prepend the `ownership` CTE from §11.1, then run this.
-- Expect zero rows with child_owner <> parent_owner. Any such row is a PC-PI-05-class defect in whichever
-- artifact produced it. Rows with a NULL owner are also defects: they are FKs on tables the ownership index
-- does not cover, which is itself a finding (every table has exactly one owner, C03 §2.3).
SELECT c.conname,
       ch.oid::regclass AS child_table,  ch_own.aggregate AS child_owner,
       pa.oid::regclass AS parent_table, pa_own.aggregate AS parent_owner,
       (ch_own.aggregate IS NULL OR pa_own.aggregate IS NULL) AS unmapped_table
FROM pg_constraint c
JOIN pg_class ch ON ch.oid = c.conrelid
JOIN pg_class pa ON pa.oid = c.confrelid
LEFT JOIN ownership ch_own ON ch_own.table_name = ch.oid::regclass::text
LEFT JOIN ownership pa_own ON pa_own.table_name = pa.oid::regclass::text
WHERE c.contype = 'f'
  AND c.confdeltype = 'c'                                  -- ON DELETE CASCADE
  AND coalesce(ch_own.aggregate, '?') <> coalesce(pa_own.aggregate, '?');
```

### 11.3 The complete census of every FK's delete action

```sql
-- One row per physical FK; confdeltype: a=NO ACTION, r=RESTRICT, c=CASCADE, n=SET NULL, d=SET DEFAULT.
SELECT ch.oid::regclass AS child_table,
       c.conname,
       pa.oid::regclass AS parent_table,
       c.confdeltype  AS on_delete_code,
       c.confupdtype  AS on_update_code,
       c.confdeltype IN ('n','d') AS forbidden_set_action
FROM pg_constraint c
JOIN pg_class ch ON ch.oid = c.conrelid
JOIN pg_class pa ON pa.oid = c.confrelid
WHERE c.contype = 'f'
  AND c.connamespace IN ('app'::regnamespace, 'public'::regnamespace, 'audit'::regnamespace)
ORDER BY 1, 2;
-- Expected: 171 rows; forbidden_set_action false on every row;
--           28 rows with on_delete_code = 'c'; all others 'r' (or 'a' where a column was declared without
--           an explicit action — an 'a' on a cross-boundary edge is to be resolved to 'r', since NO ACTION
--           and RESTRICT differ only in deferred-check timing and this schema defers nothing).
```

### 11.4 The refusing edges that matter most

```sql
-- The five deliberate refusals that a Package D test suite should assert as designed behaviour.
SELECT c.conname, pg_get_constraintdef(c.oid) AS definition
FROM pg_constraint c
WHERE c.conname IN (
        'fk_extracted_data_records_document_id',
        'fk_extracted_data_records_document_version_id',
        'fk_posting_legs_ledger_entry_id',
        'fk_memberships_team_id',
        'fk_workspaces_team_id')
  AND c.contype = 'f';
-- Expected: five rows, every definition ending in ON DELETE RESTRICT.
```

### 11.5 What these probes cannot prove

They prove the constraint *metadata* matches this document. They do not prove that no application path
attempts a forbidden delete, that the erasure job of §9.1 is correct, or that retention is lawful. Those are
C12 tests and an owner decision (L-006), respectively.

---

## R1 Changes

**Revision:** R1.4 — referential-integrity rewrite, 2026-11-22. Documentation only; no database was created,
migrated or queried in producing it. Status remains PROPOSED and is not APPROVED by this revision.

| Finding | Severity | Resolution in this revision |
|---|---|---|
| **PC-PI-05** | High | §4: both `app.extracted_data_records → app.documents` / `→ app.document_versions` constraints are `ON DELETE RESTRICT`, stated in the catalogue (rows 44–45) and in DDL. The three harms of the pre-R1 cascade are enumerated (§4.1), the runtime `23503` is documented as intended (§4.3), the ordered erasure sequence is published (§4.4), and C07's remaining `CASCADE` copy is registered as non-conformant (§4.5, §10.2). |
| **PC-PI-06** | Medium | §2: the ownership rule is stated as six normative obligations (RI-1…RI-6) with a six-step decision procedure; §3 publishes a 27-row aggregate-boundary register with per-aggregate cascade/restrict/inbound counts, the exhaustive list of 28 cascade edges, and the 2 sibling-link refusals. Every cascade decision is now checkable against a published table instead of an argument. |
| **PC-PI-07** | Low | §5: the "legs cascade" comment is withdrawn explicitly (struck, not silently edited) and replaced with a correct one stating RI-5. Catalogue row 54 carries the same justification. |
| **PC-PI-08** | Low | §8: the lexicographical-UUID instruction is withdrawn with three stated reasons (§8.1) and replaced by LD-1…LD-6: single-aggregate transactions by default; ascending `aggregate_id` acquisition of `aggregate_sequences` for multi-aggregate work, matching C08 §2.3; the same key for explicit row locks; no lock across an HTTP boundary; `40P01`/`40001` = retry the whole transaction, with `23503`/`23514` explicitly non-retryable; transaction-scoped settings. |
| **R1.4 — FK catalogue** | — | §6: 76 rows (C03 §5.4's numbering preserved), now carrying FK name, child owner, parent owner, cross-boundary flag, `ON DELETE`, `ON UPDATE` and a per-row justification; §6.3 reconciles 76 rows → 171 physical constraints → 28 cascades → 0 `SET NULL`. |
| **R1.4 — lifecycle** | — | §9: the consequences of 143 refusing constraints are stated as design properties, including the non-obvious one that the longest retention in a reference chain governs physical deletion of the whole chain (§9.2), and five things `RESTRICT` does **not** do (§9.3). |
| **R1.4 — residual risk** | — | §10: four divergences published rather than hidden. The most important is D-RI-01: C04 and C11 both claim composite `(tenant_id, <pk>)` foreign keys "in C05" that do not exist in C05, C03 or C10. The cross-tenant reference risk is real, is **not** closed by this revision, and requires an owner/Package D decision. |
| **R1.4 — verification** | — | §11: five read-only probes, including the ownership map as SQL and a query that returns any cascade crossing an aggregate boundary. None executed. |

**Not resolved here, deliberately:** the composite tenant-key question (D-RI-01 — an owner decision with a
table-shape cost, C03's authority, not C05's); C07 §2's `CASCADE` copy (D-RI-02 — C07's own correction);
invariant traceability (PC-PI-02, C18); and domain coverage (PC-PI-01, C03 §3).
