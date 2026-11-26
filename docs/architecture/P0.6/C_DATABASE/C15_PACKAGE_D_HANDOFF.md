# C15 — Package D Handoff (Backend Architecture Specification)

**Package:** P0.6-C — Database Architecture  
**Artifact:** C15  
**Package ID:** `pkg-database-002`  
**Phase:** P0.6-C  
**Status:** PROPOSED — SPECIFIED, NOT EXECUTION-VERIFIED  
**Baseline:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Engine:** PostgreSQL 17.x  
**R1 Remediation:** 2026-11-22 — see R1_REMEDIATION_REPORT.md

---

## 1. What this handoff is, and what it is not

This artifact is the contract from Package C (Database Architecture) to Package D (Backend Architecture). It states what Package D consumes, where the authoritative text for each object lives, and which runtime behaviour Package D is obliged to implement.

It is **not** an executed schema. As of R1:

- no PostgreSQL instance has been created for this package;
- no `CREATE TABLE`, policy, trigger, function or partition has been executed;
- nothing described here has been observed at runtime.

Every statement below is therefore a **specification**, not a measurement. Package D receives a checkable design plus executable DDL text; it does **not** receive a working database, a migration file, or test output. The pre-R1 version of this document claimed "COMPLETE" for seven criteria while no DDL existed at all (finding PC-TH-04). That claim is withdrawn in §10 and replaced with a per-criterion status drawn from the vocabulary in `C12 §2`.

### 1.1 Reading order for Package D

| # | Read | Why first |
|---|---|---|
| 1 | `C01` §topology, `C02` §schemas | Engine, schema split, pooling assumptions |
| 2 | `C03` §2 (ownership), §4 (soft delete / `version`), §7 (DDL) | Which table belongs to which aggregate, and its column set |
| 3 | `C10` §5 (step order 0–14), then the step bodies | The order in which the DDL must be executed; the bootstrap is the only sanctioned build order |
| 4 | `C04` §3 (session contract), §8.2 (publisher), §10 (grants) | The three runtime paths and who may execute them |
| 5 | `C08` §5 (producer), §6 (dispatcher), §7 (guarantees), §11 (consumer) | Event contract, delivery semantics, consumer obligations |
| 6 | `C09` (ledger/audit), `C07` (hybrid storage) | Immutability, reversal-only corrections, JSONB contract |
| 7 | `C12` §3–§8 | The acceptance tests Package D inherits; they are the definition of "done" |
| 8 | `C18` | Per-invariant enforcement classification (71/71) that Package D must not contradict |

---

## 2. Status vocabulary (normative, inherited from `C12 §2`)

| Status | Meaning |
|---|---|
| `DOCUMENTED` | Described in prose; nothing precisely specified. |
| `SPECIFIED` | Precise, checkable specification exists, **never executed**. |
| `REVIEWED` | An independent reviewer has examined the specification and recorded findings. Awardable only by the independent reviewer. |
| `EXECUTION_VERIFIED` | Behaviour observed on a real PostgreSQL instance with captured output. Awardable only by an execution evidence record. |

Rules that bind this artifact:

1. No criterion in this handoff is `EXECUTION_VERIFIED`. None can become so through editing this document.
2. No criterion is `REVIEWED`: the R1 pass is an author remediation; the independent review of the pre-R1 package returned FAIL.
3. `SPECIFIED` is the strongest honest claim available here, and it means "the text is checkable", not "the object exists".
4. Package D may not upgrade a status in its own artifacts by citing this one.

---

## 3. What Package D consumes from Package C

Counts are the ones `C03` actually publishes, not the older rounding: **27 aggregates**, **59 aggregate-owned tables** (5 identity plane + 2 tenancy + 51 in `app` + 1 audit), **20 domains** traced, **6 core concepts** distinct.

| Input artifact | Subject | What Package D must implement |
|---|---|---|
| `C01` | Engine & topology | PostgreSQL 17.x, single cluster, `asyncpg`; default isolation Read Committed |
| `C02` | Schemas & config | Multi-schema routing (`public`, `app`, `outbox`, `audit`); PgBouncer **transaction** pooling; no session-level GUC survives a checkout |
| `C03` §2 | Ownership | Exactly one owning aggregate per table; cross-aggregate references are identity-only |
| `C03` §4 | Lifecycle columns | `deleted_at` on the root table of exactly the 21 aggregates named in §8.2; `version` on 25 roots + `app.chart_of_accounts` |
| `C03` §7 | Physical DDL | The column sets Package D's ORM must map — see §4 |
| `C04` §3 | Session context | Mandatory prologue `app.bind_session(tenant, user, actor_type)` in every tenant-touching transaction — see §5 |
| `C04` §8.2 | Publisher path | `outbox.claim_batch()` / `outbox.mark_published()` executable by `outbox_publisher` only — see §6 |
| `C05` | Integrity & FKs | Identity-only cross-aggregate repositories; `RESTRICT` across aggregates, `CASCADE` only within a composition |
| `C06` | Indexes & constraints | `WHERE deleted_at IS NULL` partial uniques (the reuse-after-delete contract); tenant-leading indexes |
| `C07` | Hybrid extracted data | Canonical columns + `extracted_fields_payload` JSONB + `extracted_field_items` per-field rows |
| `C08` §5 | Producer | Aggregate write + dedup row + sequence bump + outbox row in **one** statement set, one transaction |
| `C08` §6–§7 | Dispatcher | Claim with lease, expired-lease reclaim, attempts/backoff, dead-letter at 5, replay |
| `C08` §11 | Consumer | At-least-once, dedup on `event_id`, order on `aggregate_seq` — see §7 |
| `C09` | Ledger & audit | Balanced postings, reversal-only correction, no `UPDATE`/`DELETE` on ledger or audit |
| `C11` | Crypto & roles | Field encryption for API secrets; Argon2id; least-privilege `app_runtime` |
| `C12` | Verification | T1–T5 are Package D's acceptance tests, not suggestions |
| `C13` | ADRs | `ADR-P0.6-C-001…008`, all `PROPOSED`. Compliance is required; approval is the owner's alone |
| `C14` | Legal gates | L-001…L-007 stay closed: no autonomous D10/D16 action until legal sign-off |
| `C18` | Invariants | 60 `DATABASE_ENFORCED`, 7 `APPLICATION_ENFORCED`, 4 `CROSS_DOMAIN_OR_PROCESS_ENFORCED`, 0 legal-only. The 7 application-enforced are Package D's own obligation |

---

## 4. Where the DDL lives (PC-TH-04)

Package C publishes DDL **text**. It is split across three artifacts by design, and the split is normative:

| Question | Authority | Location |
|---|---|---|
| What columns, types, defaults, constraints does table X have? | `C03` | §7.1–§7.23, one subsection per aggregate group; §7.24 reconciles the 59-table count |
| In what order must objects be created? | `C10` | §2 (dependency list), §5 (canonical steps 0–14), §6–§20 (step bodies) |
| Outbox table and dispatcher functions | `C08` | §2.1–§2.6, §6 |
| Audit table, partitions, immutability triggers | `C09` | §2–§4 |
| RLS policy text | `C04` | §6 (app), §7 (audit), §8 (outbox) |
| Role attributes and grants | `C04` | §5, §10 |

**A divergence between `C03` §7 and `C10` for the same object is a defect, never an acceptable alternative rendering.** `C03` §8.2 is the exhaustive divergence register (DV-01…DV-11) as of this baseline, and it resolves in one direction only: **amend `C10`; never relax `C03`.** Package D must therefore:

1. Treat `C03` §7 as authoritative for the column set and constraint of every aggregate table.
2. Treat `C10` as authoritative for execution order and for bootstrap-owned objects (`public.system_settings`, `outbox.*`, roles, schemas, extensions, policies, grants, seed, verification).
3. Apply the `C03` §8.2 register before generating the canonical baseline. A migration generated from unreconciled `C10` text will reproduce DV-01…DV-11 verbatim, including the `ON DELETE CASCADE` on A-9 → A-10 that `ADR-P0.6-B-007` forbids.
4. Not invent a table, column or constraint that appears in neither artifact. If a design need has no table, it is an escalation to Package C, not a Package D extension.

Package C delivers no migration file. `backend/migrations/versions/` does exist in the repository and holds a legacy chain (`001_initial_schema` … `070_event_identity_reservation.py`); it predates this architecture, it was not generated from `C03`/`C10`, and §9 prohibition 5 forbids extending or re-introducing it. The canonical baseline — derived from the `C03` §7 / `C10` text after the `C03` §8.2 register is applied, and deliberately unrelated to the legacy `001` — is Package D work under a distinct revision identifier.

---

## 5. Runtime contract A — the session prologue (request path)

### 5.1 The obligation

Every transaction that touches `app`, `audit` or `outbox` opens with the prologue. The supported entry point is `app.bind_session(tenant_id, user_id, actor_type)`; callers must not set the three GUCs individually, because a partially bound session is the defect class behind PC-TS-05.

```sql
BEGIN;

SELECT app.bind_session(
           p_tenant_id  => :tenant_id,     -- uuid, NOT NULL
           p_user_id    => :user_id,       -- uuid, NULL only for SERVICE/WORKER
           p_actor_type => :actor_type);   -- 'USER' | 'SERVICE' | 'WORKER'

-- all business statements execute here, under RLS

COMMIT;
```

`bind_session` writes three transaction-local settings (`C04 §3.1`): `app.current_tenant_id`, `app.current_user_id` (as `''` for non-human actors), `app.current_actor_type`. All three are `set_config(..., true)` — transactional, discarded at `COMMIT`/`ROLLBACK`. A session-scoped `SET` is a security defect, not a style issue.

### 5.2 What happens when it is not called (loud `42501`, not zero rows)

This is a deliberate change from the pre-R1 behaviour, where a missing context silently returned an empty result set:

| Situation | Result |
|---|---|
| No prologue, `SELECT` as `app_runtime` | **`42501 insufficient_privilege`** raised by the policy expression `app.require_tenant_id()`. Not 0 rows. |
| No prologue, `INSERT` | `42501`, same guard |
| Prologue with a different tenant than the row | 0 rows on read; `42501` on write (`WITH CHECK` violation) |
| Prologue with `actor_type = 'USER'` and `user_id = NULL` | `42501` from `bind_session` itself |
| Prologue with an invalid `actor_type` | `22023` from `bind_session` |
| Prologue at session scope (`set_config(..., false)`) | Forbidden. Value survives the checkout and leaks to the next borrower of the pooled socket |

Middleware mapping Package D must implement (`C04 §11.3` rule 4): `42501` on a **bound** session is a client-visible denial; `42501` caused by a **missing** context is a server-side defect (500) and must be logged with the correlation id. The statement must never be retried inside the aborted transaction.

### 5.3 Who does not call it

The publisher worker does **not** call `bind_session` (`C04 §11.3` rule 5). It runs tenant-free by design and its cross-tenant reach is bounded by the definer functions in §6. `app_readonly_rep` calls it like `app_runtime`; it simply holds no `INSERT`/`UPDATE`.

---

## 6. Runtime contract B — the outbox publisher path (PC-TS-04)

### 6.1 The constraint that shapes the design

The dispatcher must read and update `outbox.outbox_events` **across tenants**, while §9 forbids application code from running as a superuser or a `BYPASSRLS` role. `app_migrator` is the only `BYPASSRLS` role and it holds DDL, so a worker running as `app_migrator` is both forbidden by policy and unacceptable in blast radius.

### 6.2 The chosen mechanism

Two `SECURITY DEFINER` functions owned by a `NOLOGIN` role, with **no table privileges granted to the publisher**:

| Role | Attributes | Reach |
|---|---|---|
| `outbox_publisher` | `LOGIN NOSUPERUSER NOBYPASSRLS NOINHERIT`, `USAGE` on schema `outbox` only | May `EXECUTE outbox.claim_batch(int,int)` and `outbox.mark_published(uuid,timestamptz,text,text)`. **No** table privileges anywhere; `SELECT` on `outbox.outbox_events` is refused |
| `outbox_definer` | `NOLOGIN NOINHERIT` | Owns both functions. `SELECT` across all tenants plus a **column list** `UPDATE (status, attempts, claimed_at, claimed_by, locked_until, published_at, next_attempt_at, last_error)`. Cannot rewrite `event_payload` or `tenant_id` |
| `app_runtime` | `LOGIN NOBYPASSRLS` | `SELECT`/`INSERT` its own tenant's events (it must, for the producer path). `EXECUTE` on `claim_batch` is **not** granted |

### 6.3 Enforcement, stated as testable outcomes

| Attempt | Expected |
|---|---|
| `SELECT outbox.claim_batch(10, 30)` as `app_runtime` | `42501` — `EXECUTE` not granted (`C12` T2.12) |
| `SELECT outbox.claim_batch(10, 30)` as `outbox_publisher` | returns rows across ≥ 2 tenants with `claimed_at`/`claimed_by`/`locked_until` set (`C12` T2.13) |
| `SELECT * FROM outbox.outbox_events` as `outbox_publisher` | `42501 permission denied` — no table privilege |
| `UPDATE outbox.outbox_events SET status='PUBLISHED'` as `app_runtime` | `42501` (`C12` T2.11) |
| `UPDATE outbox.outbox_events SET event_payload = …` as `outbox_definer` | `42501` — column not in the granted list |
| `UPDATE app.deals …` as `outbox_publisher` | `42501` — no `USAGE` on schema `app` |
| `DELETE FROM outbox.outbox_events` by any runtime role | `42501` — never granted; history is retained, not deleted |

### 6.4 The publisher never reads business tables

This is a contract, not a preference. The dispatcher's input is the event payload that was committed with the aggregate change. It does not join to `app.*`, does not re-read aggregate state to "enrich" an event, and holds no privilege that would let it. Consequences Package D must design around:

1. **Event payloads must be self-sufficient.** If a consumer needs a field, it goes into `event_payload` at produce time (`C08 §12` item 8 leaves per-type payload schemas to Package D).
2. **Fan-out is tenant-pinned at the consumer, not by the publisher.** The publisher is tenant-blind by design; a consumer projecting into tenant-scoped tables must bind the payload's `tenant_id` before writing.
3. **Compensating control for the cross-tenant widening:** the function bodies are the entire widening surface, they are reviewable in one place (`C04 §8.2`), the lease predicate limits which rows are reachable, and `UPDATE` is column-limited.

### 6.5 What the publisher must do with a claim

Claim commits **before** any broker I/O; publishing inside the claim transaction holds row locks for the duration of a network round-trip. Sequence: `claim_batch(batch, lease)` → commit → publish → `mark_published(event_id, occurred_at, 'PUBLISHED')`. On failure the row must return to `PENDING` with `attempts + 1` and a backoff `next_attempt_at` (`C08 §6.5`), and it becomes a dead letter at the fifth attempt (§7.4 here, `C08 §6.5`).

**Divergence Package D must not paper over:** `C08 §6.1` states that `FAILED` is a reserved value **never written in R1** (a failed attempt goes straight back to `PENDING`), while `C04 §8.2`'s `mark_published(..., p_outcome text, ...)` accepts `'FAILED'` and assigns it to `status`. Both texts are in this baseline. Treat `FAILED` as **non-terminal and never a resting state**: the row must be retried until `PUBLISHED` or quarantined. This is one of the reconciliations owed to `C04 §8.2`/`C08 §6` before migration 001 is generated; it is not a licence for Package D to invent a fourth behaviour.

---

## 7. Runtime contract C — the consumer contract

Package C guarantees at-least-once and per-aggregate ordering **in the data**. It cannot guarantee either at the consumer's door (`C08 §7`). Four obligations follow, none of which the database can discharge on the consumer's behalf.

### 7.1 At-least-once delivery is the contract

Duplicate publication is possible and permitted: a crash after publish but before ack re-publishes (`C08 §8` case 4). This is not a defect to be worked around by the broker; it is the design. Package D must not build a consumer that assumes single delivery.

### 7.2 Order on `aggregate_seq`, never on `occurred_at`

`aggregate_seq` is allocated under an `aggregate_sequences` row lock: monotonic, gapless, duplicate-free, equal to commit order. `occurred_at` is wall clock, non-monotonic across transactions, and may tie or invert. **Publication order is not guaranteed** — a retry of `seq = n` may land after `seq = n+1`. The consumer either parks out-of-order events until the gap fills (bounded wait, alert on a persistent gap) or is written to converge under out-of-order application.

A gap is a **waiting condition, not an error**: since `aggregate_seq` is gapless on the producer side, a missing `n` is in flight or quarantined, never skipped. A permanently missing `n` after the retention window is an operator escalation.

### 7.3 Deduplication on `event_id` is mandatory

The consumer writes its own unique index or upsert keyed on `event_id`, **in the same transaction as the consumer's own state change**. This is the only thing that closes the crash-after-publish window. `C08 §12` item 6 is explicit: end-to-end duplicate suppression is not guaranteed by the outbox, and consumer idempotency is a hard obligation.

Note the identity rule: `outbox.outbox_events` has `PRIMARY KEY (occurred_at, event_id)` (partition key must be in the PK), so `event_id` is not globally unique in that table. `outbox.event_dedup` is the authority for event identity, and it is what makes the producer-side duplicate check work. Consumers key on `event_id` alone.

### 7.4 DLQ triage and replay

| Step | Contract |
|---|---|
| Quarantine | After 5 failed attempts (explicit failure or abandoned lease) the row moves to `DEAD_LETTER` and an archive row is written to `outbox.outbox_dead_letter` **in the same transaction** |
| Archive is one-way | `outbox_dead_letter` has no unique constraint on `event_id`; a replayed event that fails again produces a **second** archive row with `dead_letter_reason = 'MAX_ATTEMPTS'`. This is intentional |
| Triage is an operator action | Reading the archive, deciding replay vs discard, recording the decision in the audit log. Nothing in the dispatcher retries a dead letter automatically |
| Replay | A state reset: `status = 'PENDING'`, `attempts = 0`, lease cleared, `last_error` cleared, **no archive write** (the archive from the exhausting attempt already exists) |
| `MANUAL` quarantine | For an event an operator judges unsafe to deliver; uses the normal quarantine path with the reason overridden |

### 7.5 Retention boundary

`PUBLISHED` means durable **within the retention window**, not forever. When a partition is detached and dropped (`C08 §9`), the row ceases to exist. The canonical consumer read query in `C08 §11` reads the producer's outbox directly and is therefore only valid inside that window; the normal path is the broker. Package D must not build a projection that requires the outbox to be queryable indefinitely.

---

## 8. Persistence conventions Package D must implement

### 8.1 Optimistic concurrency

`version INT NOT NULL DEFAULT 1` is present on the 25 mutable roots and on `app.chart_of_accounts` (`C03 §4.4`), and deliberately absent on `app.ledger_entries`, `app.posting_legs` and `audit.audit_records`. Updates carry the version predicate and treat `rowcount = 0` as a conflict; the ledger needs no OCC because its posting rows cannot be updated at all.

### 8.2 Soft delete — exactly 21 aggregates, enumerated (PC-TH-05)

The pre-R1 handoff said "25 soft-deletable aggregates". That number was never derived from anything and is withdrawn. `C03 §4.1` rule **SD-1** fixes the set: `deleted_at TIMESTAMPTZ NULL` is present on the root table of **exactly 21** aggregates and absent from exactly 6.

**The 21 soft-deletable aggregates:**

| A | Aggregate | Root table |
|---|---|---|
| A-1 | User | `public.users` |
| A-2 | Organization | `app.organizations` |
| A-3 | Tenant | `public.tenants` |
| A-4 | Client | `app.clients` |
| A-5 | Counterparty | `app.counterparties` |
| A-6 | Relationship | `app.relationships` |
| A-7 | Property | `app.properties` |
| A-8 | Deal | `app.deals` |
| A-9 | Document | `app.documents` |
| A-10 | ExtractedData | `app.extracted_data_records` |
| A-11 | FinancialIntent | `app.financial_intents` |
| A-13 | TaxRegime | `app.tax_regimes` |
| A-16 | ProcessDefinition | `app.process_definitions` |
| A-17 | WorkflowTemplate | `app.workflow_templates` |
| A-18 | AutomationRule | `app.automation_rules` |
| A-19 | AIAgent | `app.ai_agents` |
| A-20 | AIPolicy | `app.ai_policies` |
| A-21 | KnowledgeArticle | `app.knowledge_articles` |
| A-24 | Task | `app.tasks` |
| A-25 | IntegrationAdapter | `app.integration_adapters` |
| A-26 | FeatureFlag | `app.feature_flags` |

**The 6 with no `deleted_at` — and the reason, so Package D does not "helpfully" add it:**

| A | Aggregate | Reason a soft delete is impossible |
|---|---|---|
| A-12 | LedgerEntry (`app.ledger_entries`, `app.posting_legs`) | Immutable; an immutability trigger rejects `UPDATE`, and soft delete *is* an `UPDATE` |
| A-14 | ComplianceCheck (`app.compliance_check_results`) | Append-only result; superseded by a new row |
| A-15 | RiskScore (`app.risk_scores`) | Recomputation inserts; the old row is model-audit evidence |
| A-22 | Metric (`app.metrics`) | A computed observation of a closed period; deleting it would falsify history |
| A-23 | Notification (`app.notifications`) | A delivery record; withdrawal is `delivery_status`, not deletion |
| A-27 | AuditRecord (`audit.audit_records`) | Append-only; `trg_audit_tamper_proof` rejects any `UPDATE`, including `deleted_at` |

Five lifecycle-bearing children also carry `deleted_at` (`app.teams`, `app.memberships`, `app.invitations`, `app.listings`, `app.chart_of_accounts`), which gives **26 of 59 tables** with the column. Rule **SD-2** governs children: a child carries `deleted_at` only if it has its own archival lifecycle (`status`/`is_active` governing visibility); every other child is removed physically through the composition cascade.

**What Package D implements:**

1. Read filters apply to exactly the 21 roots above — not to "all tenant tables".
2. Never a hard `DELETE` on a soft-deletable aggregate. `DELETE` is revoked from `app_runtime` on all of `app` (`C04 §10.1`), so the runtime cannot hard-delete even by accident.
3. Partial unique indexes are written `WHERE deleted_at IS NULL`, so a business key is reusable after a soft delete. Package D must not add a non-partial unique index "for safety" — that would break the reuse contract.
4. Ledger and audit carry no `deleted_at`; erasure for those aggregates is de-identification and retention (`C11 §4.3`), not deletion.

### 8.3 Ledger and audit

Balanced postings, reversal-only correction, no `UPDATE`/`DELETE` statements against `app.ledger_entries`, `app.posting_legs`, or `audit.audit_records`. Immutability is enforced twice: revoked privileges on the runtime role and an immutability trigger (`C09`). Package D must not add an ORM hook that "corrects" a posting.

### 8.4 Hybrid extracted data

Three storage tiers, one aggregate (A-10): canonical relational columns for high-frequency queries, `extracted_fields_payload` JSONB for variable form dictionaries, `extracted_field_items` rows for per-field provenance (bbox, confidence). The parser writes all three; confidence and provenance are not optional decoration — they are what makes an extraction reviewable.

---

## 9. What Package D must not do

1. **Do not bypass RLS.** No application code, worker or migration-at-runtime path under `SUPERUSER` or a `BYPASSRLS` role. Only `app_migrator`, CI-only, never on a runtime network path.
2. **Do not use distributed transactions.** No 2PC, no cross-aggregate distributed locks. Cross-aggregate consistency is the outbox plus consumer projections.
3. **Do not mutate ledger or audit rows.** No `session.delete()`, no `UPDATE` against `app.ledger_entries`, `app.posting_legs`, `audit.audit_records`.
4. **Do not execute autonomous L5 AI operations.** No autonomous payouts, notarizations or regulatory submissions (RP-013, INV-049; L-001…L-007 stay closed).
5. **Do not re-introduce migration versions 001–068.** Greenfield Alembic starts at canonical migration 001, generated from `C03` §7 and `C10` after the `C03` §8.2 divergence register (DV-01…DV-11) is applied.
6. **Do not set session-scoped GUCs.** `set_config(..., false)` or `SET app.current_tenant_id = …` survives `COMMIT` on a pooled socket. Treat as a security defect.
7. **Do not read business tables from the publisher.** §6.4.
8. **Do not add `deleted_at`, or a `DELETE` path, to the 6 exempt aggregates.** §8.2.
9. **Do not treat this document as evidence of execution.** §2 rule 1.

---

## 10. Handoff readiness checklist (status per criterion)

No row below is `EXECUTION_VERIFIED`. No row may be marked `REVIEWED` by an author. The Evidence column states what actually exists at this baseline.

| # | Criterion | Status | Reference | Evidence at this baseline |
|---|---|---|---|---|
| 1 | 27 aggregates mapped to 59 tables, one owner each | `SPECIFIED` | `C03` §2.2, §2.3, §7.24 | Mapping table published; 0 rows executed |
| 2 | Column sets, defaults, constraints and `ON DELETE` for every aggregate table | `SPECIFIED` | `C03` §7.1–§7.23 | DDL **text** published (~67 `CREATE TABLE` blocks incl. partitions); no `CREATE TABLE` ever run |
| 3 | Execution order for the whole schema, acyclicity argued | `SPECIFIED` | `C10` §2, §5, §6–§20 | Step sequence published; bootstrap never executed (PC-OS-10 corrupted literal is fixed in text only) |
| 4 | `C03`↔`C10` divergence register closed | `SPECIFIED` — **open** | `C03` §8.2 (DV-01…DV-11) | Register enumerates 11 divergences; C10 not yet amended. Open divergences are defects, not options |
| 5 | Multi-tenancy session contract (`app.bind_session`, `require_tenant_id`) | `SPECIFIED` | `C04` §3, §11 | Functions and policies published; no policy evaluated (PC-TS-01 remediation unproven until T2 runs) |
| 6 | Permissive + restrictive policy pair on every tenant table | `SPECIFIED` | `C04` §6.1, §8.1; `C10` §17 | Policy text published; `pg_policies` never queried |
| 7 | Publisher role, grants and RLS exemption bounded | `SPECIFIED` | `C04` §8.2, §10.1 | `outbox_publisher` / `outbox_definer` specified; function bodies never compiled by a server |
| 8 | Consumer contract (at-least-once, `aggregate_seq`, dedup, DLQ, replay) | `SPECIFIED` | `C08` §7, §11; §7 above | Guarantee table and obligations published; no consumer exists |
| 9 | Producer atomicity (state + dedup + seq + event in one transaction) | `SPECIFIED` | `C08` §5 | Single-statement pattern published with execution semantics; not run |
| 10 | Claim / reclaim / attempts / backoff / dead-letter state machine | `SPECIFIED` | `C08` §6, §8 | State machine and crash matrix published; T3.1–T3.10 unexecuted |
| 11 | Soft-delete set enumerated (21 roots, 6 exempt, 26/59 tables) | `SPECIFIED` | `C03` §4.1–§4.3; §8.2 above | Enumeration published; partial unique indexes not created |
| 12 | Optimistic concurrency contract (`version`) | `SPECIFIED` | `C03` §4.4; §8.1 above | Placement published; no update conflict ever observed |
| 13 | Hybrid OCR persistence contract | `SPECIFIED` | `C07` | Three-tier contract published; no extraction run |
| 14 | Ledger immutability and reversal-only correction | `SPECIFIED` | `C09`, `C11` §3.2 | Triggers and revokes published; trigger never fired |
| 15 | Audit attribution and trigger correctness | `SPECIFIED` | `C04` §9, `C09` §4 | Corrected trigger published (PC-TS-05/06); never fired |
| 16 | Role/privilege matrix (5 roles, positive and negative grants) | `SPECIFIED` | `C04` §10 | Matrix published; grants never applied |
| 17 | Test suite that would prove all of the above | `SPECIFIED` | `C12` §3–§8 | T1–T5 catalogue published; 0 tests run |
| 18 | Invariant enforcement classified 71/71 | `SPECIFIED` | `C18` | Matrix published; mechanisms unexecuted |
| 19 | RP traceability, 18/18 rows | `SPECIFIED` | `C16` | Matrix published after R1 |
| 20 | ADR register for owner decision | `SPECIFIED` (all `PROPOSED`) | `C13` | 8 ADRs with Status `PROPOSED`; none approved |
| 21 | Diagrams with standalone, editable sources | `DOCUMENTED` | `C17`, `diagram-01…08-*.mmd` | Mermaid text published as both embedded blocks and `.mmd` files |
| 22 | Canonical baseline migration exists and applies | `SPECIFIED` | §4 above; `C03` §7, `C10` §5 | DDL text published; **no canonical migration file exists**. `backend/migrations/versions/` holds only the legacy `001`–`070` chain, which must not be reused |
| 23 | Executed DDL, captured output, or any observed runtime behaviour | `SPECIFIED` | `C12` §3–§8 (the tests that would produce it) | **No instance created, no DDL parsed, no test run.** No evidence of any kind exists |

**Reading of the table.** Rows 1–21 are `SPECIFIED`: the specification is precise and checkable, and nothing has been executed. Rows 22–23 are the delivery gap: the specification exists, the artefact does not. No row can be `REVIEWED` by an author, and no row is `EXECUTION_VERIFIED` — that status is not available to anyone until `C12` T1–T4 produce captured output on a disposable instance. Package D can start from this handoff, but it starts by executing and reconciling, not by consuming a finished schema.

---

## 11. Residual assumptions Package D must not silently make

1. **`public.tenants` and `public.users` are global, without RLS** (`C04 §4.4`). Platform-level visibility is an application control, not a database one. A compromised application process can read every tenant row in those two tables.
2. **RLS cannot validate entitlement to the claimed tenant.** A process that can call `bind_session` can bind any tenant id. Authorization is `A09`/`B11` middleware work.
3. **`TRUNCATE` is not subject to RLS.** It is prevented only by privilege revocation.
4. **Foreign-key checks bypass RLS.** Cross-tenant child references are prevented by composite `(tenant_id, <pk>)` FKs (`C05`), not by policy.
5. **Duplicate publication is permitted by design** (`C08 §7`). Consumer dedup is the only closure.
6. **The outbox is not a permanent log.** Retention is the durability boundary.
7. **No per-event-type payload schema is published here** (`C08 §12` item 8). The envelope is fixed; ~100 payload shapes are Package D's contract work, and `event_version` must be a semver string matching `C08 §2.1`.
8. **`B15`'s indicative outbox column list** (`outbox_id`, `processed`, `retry_count`) is non-authoritative; `C08 §2.1` is.
9. **Audit retention length is unresolved** (L-006; `C14` §2). Do not hard-code 3/5/75 years in application logic; read it from configuration.
10. **Nothing here has been run.** Every behaviour above is a prediction until `C12` T1–T4 produce captured output.

---

## R1 Changes

- **PC-TH-04 (High):** removed every `COMPLETE` claim. §10 now carries 23 criteria with a status from the `C12 §2` vocabulary; `EXECUTION_VERIFIED` appears nowhere, and criteria 22–23 state plainly that the migration and all execution evidence do not exist. Added §4 naming the DDL locations — `C03` §7 per aggregate, `C10` §2/§5/§6–§20 for execution order — and stating that any `C03`↔`C10` divergence is a defect resolved by amending `C10` (with `C03` §8.2 DV-01…DV-11 cited as the live register).
- **PC-TH-06 / PC-TS-04 (High):** added §6, the publisher contract that the pre-R1 handoff omitted: `outbox_publisher` may `EXECUTE` `claim_batch`/`mark_published` and nothing else, `app_runtime` receives `42501`, the `NOLOGIN` definer owns the functions with a column-list `UPDATE`, and the publisher never reads business tables. Each claim is stated as a testable outcome.
- **PC-TS-04 / C04 §3:** added §5, the session prologue `app.bind_session(tenant, user, actor_type)` with the fail-closed outcome table — missing context raises `42501`, it does not return zero rows — plus the middleware mapping obligation and the rule that the publisher does not call it.
- **PC-TH-05 (Medium):** deleted the unsubstantiated "25 soft-deletable aggregates" number. §8.2 now enumerates the 21 soft-deletable aggregates and the 6 exempt ones by ID with reasons, applies rule SD-1/SD-2, and states the 26-of-59 table consequence.
- **PC-TS-05 / PC-TS-06:** §5 and §8.2 make actor binding (`actor_type`, `current_user_id`) and the audit attribution prerequisite explicit parts of the handoff rather than implicit middleware detail.
- Corrected the consumption matrix counts to `C03`'s published figures (27 aggregates, 59 tables, 51 in `app`, 20 domains) and replaced the aspirational `C16`/`C13`/`C14` rows with what those artifacts actually contain.
- Added §11 (residual assumptions) so Package D inherits the limits instead of discovering them, and §9.6–§9.9 prohibitions covering session-scoped GUCs, publisher table reads, `deleted_at` on exempt aggregates, and treating this document as execution evidence.
- Disclosed one divergence this revision did not resolve, because it is outside C15's authority: `C08 §6.1` says `FAILED` is never written in R1, while `C04 §8.2`'s `mark_published` accepts `'FAILED'` as a status value (§6.5). Package D is told to treat `FAILED` as non-terminal; the reconciliation is owed to `C04`/`C08` before the baseline migration is generated.
- Corrected §4's statement about migrations: `backend/migrations/versions/` contains a legacy `001`–`070` chain that must not be reused, and Package C delivers no canonical migration file. The earlier text implied no migration directory existed at all.
