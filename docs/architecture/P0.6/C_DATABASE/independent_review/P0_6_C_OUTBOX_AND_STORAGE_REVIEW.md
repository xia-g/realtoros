# P0.6-C — Outbox & Storage Review

**Role:** Antigravity — Independent Principal Architect / Database Architecture Reviewer
**Package:** `pkg-database-002` (P0.6-C Database Architecture)
**Repository:** `/home/xiag/real-estate-os`
**Branch / Baseline:** `master` @ `faabf30fe6fead08088f83ba971ba4d154b3e109`
**Status:** INDEPENDENT REVIEW — FINDINGS (not approved)
**Date:** 2026-11-22
**Review mode:** Strict independent read-only, judged against the three owner mandates F-MED-B01, F-MED-B02, F-LOW-B02 as recorded in `C00_PACKAGE_C_MANDATED_REQUIREMENTS.md`.

---

## 1. Scope and Method

Read in full: `C07_EXTRACTED_DATA_HYBRID_STORAGE.md`, `C08_TRANSACTIONAL_OUTBOX_ARCHITECTURE.md`, `C06_INDEX_AND_CONSTRAINT_STRATEGY.md`, `C10_BOOTSTRAP_AND_INITIALIZATION_ARCHITECTURE.md`, `C14 §3`.
Cross-checked against `B07_DOMAIN_EVENT_CATALOG.md`, `B08_INTER_DOMAIN_CONTRACTS.md`, ADR-P0.6-B-007.

```
grep -c "WHERE deleted_at IS NULL" C06   -> 20 occurrences (13 index definitions + prose)
grep -rn "CREATE EXTENSION" *.md          -> pgcrypto, pg_trgm, btree_gist, uuid-ossp (C02 §3, C10 §2)
grep -n "PRIMARY KEY" C08                 -> PRIMARY KEY (occurred_at, event_id)
grep -rn "UNIQUE" C08                     -> none on event_id
grep -rn "status = 'PENDING'" C08         -> poll filter, C08 §5
grep -rn "event_version" C08              -> column + non-unique index only
grep -rn "jsonb_typeof" C07               -> 2 CHECKs (object-ness only)
```

---

## 2. F-MED-B01 — Hybrid Extracted Data Storage

### 2.1 What is genuinely delivered

The three-tier model is real and concrete:

- **Tier 1 (typed relational):** 9 canonical columns with types — `cadastral_number VARCHAR(64)`, `transaction_price NUMERIC(15,2)`, `currency VARCHAR(3)`, `contract_date DATE`, `seller_inn VARCHAR(12)`, `buyer_inn VARCHAR(12)`, `seller_name VARCHAR(255)`, `buyer_name VARCHAR(255)`, `notary_registration_number VARCHAR(64)` (C07 §2).
- **Tier 2 (JSONB):** `extracted_fields_payload JSONB NOT NULL DEFAULT '{}'`, `ocr_metadata JSONB NOT NULL DEFAULT '{}'`.
- **Tier 3 (child table):** `app.extracted_field_items` with `field_key`, `field_value_text`, `confidence NUMERIC(5,4)`, `page_number`, `bounding_box JSONB`.
- Document ↔ ExtractedData separation is preserved structurally (A-9 vs A-10, `document_id` + `document_version_id` FKs).
- A real review gate exists: `fn_enforce_extraction_verification_invariants` blocks approval below confidence 0.85 without a reviewer (C07 §4.1).

This is a substantive, defensible answer to F-MED-B01.

### 2.2 PC-OS-01 (Medium-High) — "Validated JSONB" is validated only for object-ness

The owner mandate says "**validated** JSONB for variable, unstructured OCR extraction data". C07 §3.1 implements exactly two CHECK constraints:

```sql
CHECK (jsonb_typeof(extracted_fields_payload) = 'object');
CHECK (jsonb_typeof(ocr_metadata) = 'object');
```

Nothing else is validated at the database level: no `schema_version` column, no per-document-type field-set validation, no type checks on known keys, no allowed-key enforcement, no `jsonb_path_exists` guards for required fields. C14 §2 even asserts a JSONB "schema version" concern is absent from the design.

Impact: the mandate's word "validated" is met at the weakest possible reading; a malformed or partially extracted payload is accepted as long as it is a JSON object. Downstream consumers cannot know which extraction contract a row conforms to.
Remediation: add `extraction_schema_version VARCHAR` (+ `CHECK` against a registry table or enum), one CHECK per document class for mandatory canonical keys, and a validation function invoked by trigger.
Owner decision required: no (design depth), yes if the owner considers object-ness sufficient.

### 2.3 PC-OS-02 (Medium) — the canonical-column sync trigger can reject whole documents

`C07 §3.2`:
```sql
IF NEW.transaction_price IS NULL AND NEW.extracted_fields_payload ? 'transaction_price' THEN
    NEW.transaction_price := (NEW.extracted_fields_payload->>'transaction_price')::numeric;
```
A `BEFORE INSERT/UPDATE` trigger with an unguarded cast. OCR output is exactly the place where `"2 500 000 руб."`, `"2,5 млн"` or `""` will appear. Any such value raises `22P02 invalid input syntax for type numeric` and aborts the entire insert — i.e. an OCR formatting variance becomes a lost extraction, not a flagged field.
Remediation: cast defensively (regex guard or `to_number` with exception block), and never raise from a sync trigger — push the value into Tier 2/Tier 3 with a validation flag instead.

### 2.4 PC-OS-03 (Low) — Tier 3 has no integrity or query support

`app.extracted_field_items` has no unique constraint on `(extracted_data_id, field_key, page_number)`, `bounding_box` is unvalidated JSONB, and no index is specified for `field_key` lookups even though the review workflow queries by field. `confidence` has no `CHECK (confidence BETWEEN 0 AND 1)` while the root `confidence_score` is compared to 0.85.

---

## 3. F-MED-B02 — Centralized Transactional Outbox

### 3.1 What is genuinely delivered

- Centralized single table `outbox.outbox_events` in a dedicated schema (C08 §2) — matches the owner's "centralized outbox_events storage".
- **Partition-key legality is correct:** `PRIMARY KEY (occurred_at, event_id)` on `PARTITION BY RANGE (occurred_at)`. This is the one thing most partitioned-outbox designs get wrong, and Package C gets it right.
- Monthly partitions, retention by partition drop (no locking) — matches "partitioning strategy based on workload and retention".
- Atomicity is stated: events are written "in the exact same ACID database transaction" (C08 §1) and mandated again in C15 §3.2.
- Claim locking uses `FOR UPDATE SKIP LOCKED` correctly: lock-then-update inside one transaction (C08 §5) — the correct pattern, and the `WHERE o.occurred_at = b.occurred_at AND o.event_id = b.event_id` join works precisely because of the composite PK.
- Dead-letter table exists; retry ceiling of 5; `last_error` captured.

This is a competent outbox design and clearly the strongest artifact in the package.

### 3.2 PC-OS-04 (Critical) — a crashed publisher permanently strands events, and the document claims the opposite

C08 §5 poll filter:
```sql
SELECT occurred_at, event_id FROM outbox.outbox_events
WHERE status = 'PENDING' ORDER BY occurred_at LIMIT 100 FOR UPDATE SKIP LOCKED;
```
then `SET status = 'PROCESSING'`, and on success `SET status = 'PUBLISHED'`.

C08 §5 also asserts:
> "**Immediate Failover:** If a worker crashes mid-publication, the row lock releases automatically on connection drop, allowing another worker to pick it up on the next cycle."

That claim is false for this design. The row lock is released, but the row's **`status` remains `PROCESSING`**, and the poll predicate is `status = 'PENDING'`. No query in the package ever reselects `PROCESSING` rows. There is no visibility timeout, no `claimed_at`/`locked_until` column, and no reaper process.

Impact: every worker crash (deploy, OOM, pod eviction, network partition) between claim and publish permanently strands up to 100 events in `PROCESSING`, invisible to every subsequent poll. Those events are silently never published — direct violation of the mandate's "reliable transactional event publication". In a system where the outbox is the only inter-domain event path (C15 §4.2), this is silent loss of business state transitions.
Remediation: add `claimed_at TIMESTAMPTZ` (or `locked_until`), poll `WHERE status = 'PENDING' OR (status = 'PROCESSING' AND claimed_at < clock_timestamp() - interval '5 minutes')`, and record the reclaim.
Owner decision required: no — but the owner should require an executed failover test before approval.

### 3.3 PC-OS-05 (High) — idempotency is claimed but cannot be enforced

C08 §1 guarantee #4: "**Idempotency:** Downstream consumers deduplicate events via the unique `event_id`."
`grep -rn "UNIQUE" C08` → no unique constraint on `event_id` exists, and none can exist without including the partition key. The schema has `PRIMARY KEY (occurred_at, event_id)` only.

Consequences:
1. A producer cannot use `INSERT ... ON CONFLICT DO NOTHING` on `event_id`, so the standard remedy for double-submission does not exist.
2. "Unique event_id" as a deduplication key is a documentation claim, not a schema fact; consumer dedup must therefore be implemented in the consumer's own store — which the package never states or specs.

Remediation: either (a) add a separate non-partitioned `outbox.event_dedup (event_id PRIMARY KEY, inserted_at)` table written in the same transaction, or (b) state explicitly that deduplication is consumer-side and specify the consumer's idempotency store contract.

### 3.4 PC-OS-06 (High) — "Strict Aggregate Ordering" is unenforced

C08 §1 guarantee #2: events "for the same aggregate root retain sequential `occurred_at` and `event_version` values". C08 §3 columns: `event_version INT NOT NULL DEFAULT 1`, `occurred_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()`.

- No unique constraint on `(aggregate_id, event_version)`; the only index is non-unique `idx_outbox_aggregate (aggregate_id, event_version)`.
- No sequence/generator defines `event_version`; the default is the constant 1, so two concurrent writers of the same aggregate both produce version 1.
- `clock_timestamp()` is wall-clock, not monotonic: it can tie or move backwards relative to a committed earlier event, so ordering by `occurred_at` is not guaranteed within an aggregate, and the poller orders only by `occurred_at` across all aggregates.

Impact: the per-aggregate ordering guarantee that downstream projections depend on does not hold under concurrency — exactly the case the guarantee exists for.
Remediation: `UNIQUE (aggregate_id, event_version)` (which forces the partition key problem — use a separate per-aggregate sequence table, or `UNIQUE (occurred_at, aggregate_id, event_version)` plus an application monotonic counter), and document that global ordering is not guaranteed.

### 3.5 PC-OS-07 (Medium) — retry semantics count claims, not failures

`SET status = 'PROCESSING', retry_count = retry_count + 1` increments on **claim**. A healthy event that is claimed once and published carries `retry_count = 1`; the dead-letter rule `retry_count >= 5` therefore counts crash-reclaims as failures and can dead-letter an event that never once failed to publish. Conversely, no backoff schedule is defined (immediate re-poll), and nothing automates the move into `outbox_dead_letter` — the document says the dispatcher "moves it", but no DML/trigger is specified, and `DEAD_LETTER` status coexists with a separate table (two sources of truth for the same state).

### 3.6 PC-OS-08 (Low) — retention example references a partition that does not exist

C08 §3 creates `outbox_events_y2026m11` and `y2026m12`, then demonstrates `DROP TABLE outbox.outbox_events_y2026m09`. "Published events older than 30 days are automatically archived or purged" does not say which of the two happens, by what mechanism (cron/Alembic/pg_cron), or how archival is verified.

---

## 4. F-LOW-B02 — Soft-Delete Partial Uniqueness

### 4.1 Coverage as specified

C06 §2 defines 8 partial unique indexes; C06 §3–§4 add ~13 more partial B-tree/GIN indexes with the same predicate (20 `WHERE deleted_at IS NULL` occurrences in total). Tenant scoping is correctly applied where it appears:

```
uq_deals_tenant_number            (tenant_id, deal_number)
uq_clients_tenant_snils           (tenant_id, snils)
uq_clients_tenant_inn             (tenant_id, inn)
uq_properties_cadastral           (cadastral_number)          -- no tenant_id
uq_organizations_inn              (inn)                       -- no tenant_id
uq_active_org_tax_regime          (organization_id)
uq_property_channel_active_listing(property_id, listing_type)
uq_users_email                    (email)                    -- public.users
```

### 4.2 PC-OS-09 (Medium) — the soft-deletable set is never enumerated, and tenant scoping is inconsistent

The mandate is met in technique (partial unique indexes are genuinely specified) but not in coverage:

- The set "25 soft-deletable aggregates" appears in C06 §2, C15 §3.4 and the report, but is specified nowhere. C03 applies `deleted_at` to 4 of 27 aggregates; C02 §4.1 claims a universal mixin. Three artifacts, three different answers — see PC-TH-05.
- `uq_properties_cadastral` and `uq_organizations_inn` are **global**, while every other business key is tenant-scoped. For an agency platform this may be deliberate (a cadastral number is nationally unique; an INN is legally unique) but it is not stated, and it means a soft-deleted organization's INN blocks re-registration of the same legal entity under another tenant.
- Tenant-scoped unique business keys that are *not* covered at all: counterparty INN/KPP, document content hash, task numbers, integration adapter external ids, knowledge article slugs. `C03` gives several of these columns; no partial unique index is specified for them.
- No statement on the interaction between soft delete and the `ON DELETE CASCADE` intra-aggregate FKs: if a root row is soft-deleted, children remain active and their own tenant-scoped unique keys stay occupied.

Remediation: enumerate the soft-deletable aggregates, and add a per-table matrix "business key → partial unique index → tenant-scoped Y/N → justification if global".

---

## 5. Clean Bootstrap Reproducibility

| Requirement | Design | Verdict |
|---|---|---|
| Deterministic engine/version | PostgreSQL 17.x stated everywhere (C13 ADR-C-001) | OK |
| Extensions declared | `pgcrypto`, `pg_trgm`, `btree_gist`, `uuid-ossp` (C02 §3, C10 §2) | OK |
| Idempotent DDL | `CREATE SCHEMA IF NOT EXISTS`, `CREATE EXTENSION IF NOT EXISTS`; policy creation uses bare `CREATE POLICY` inside a re-runnable loop (would fail on second run) | PARTIAL |
| Deterministic ordering | bootstrap steps numbered in C10, no stated transaction wrapper per step | PARTIAL |
| No legacy dependency | ADR-C-001 discards 001–068; C15 §4.5 forbids re-introduction | OK |
| Manually reproducible | C10's RLS block is **syntactically invalid as published** (PC-OS-10) | **FAIL** |
| Evidence of a successful bootstrap | none — no DB was ever created | **ABSENT** |

**PC-OS-10 (High): the published bootstrap DDL cannot execute.**
`C10` line 127 contains a corrupted literal in both policy expressions:
```
USING (tenant_id = NULLIF(current_setting(''app.current_tenant_id'', true), '''信::uuid)
WITH CHECK (tenant_id = NULLIF(current_setting(''app.current_tenant_id'', true), '''信::uuid);
```
`'''信::uuid` is not a valid string literal — the `''` empty-string argument is missing its closing quote and a stray CJK character is embedded. The `DO` block fails to compile, so *none* of the RLS policies described in the package can be created by the published bootstrap. This also means the artifact was never syntax-checked, let alone executed.
Additionally the same loop applies `tenant_isolation_policy` to **every** table in `app` (`FOR r IN (SELECT tablename FROM pg_tables WHERE schemaname = 'app')`), including any table without a `tenant_id` column, which would raise `column "tenant_id" does not exist`; and it uses the restrictive-only policy form (PC-TS-01).
Remediation: fix the literal, filter the loop on `information_schema.columns` for tables that actually have `tenant_id`, add the permissive policy, make policy creation idempotent (`DROP POLICY IF EXISTS`), and execute the bootstrap once in a disposable instance to prove reproducibility.

---

## 6. Cross-check: event catalog coverage

`B07`/`B08` define ~20 inter-domain contracts and ~100 event types. C08 specifies the transport envelope (`aggregate_type`, `aggregate_id`, `event_type`, `event_payload`, `event_version`, `tenant_id`) and a generic `event_payload JSONB`, but publishes **no schema per event type** and no envelope-version/compatibility policy beyond the integer `event_version`.
Verdict: F-MED-B02 is satisfied at the transport level, not at the contract level. Contract payload schemas must be handed to Package D explicitly, or the 20 B08 contracts remain unimplementable.

---

## 7. Findings Summary

| ID | Severity | Subject | Owner decision required |
|---|---|---|---|
| PC-OS-01 | Medium | "Validated JSONB" = object-ness only; no schema version or per-doc-type validation | no (yes if accepted as sufficient) |
| PC-OS-02 | Medium | Sync trigger's unguarded `::numeric` cast aborts whole extraction on OCR format variance | no |
| PC-OS-03 | Low | Tier-3 child table lacks uniqueness, confidence CHECK, field_key index | no |
| PC-OS-04 | **Critical** | Crashed publisher strands events in `PROCESSING` forever; failover claim is false | no (executed failover test required) |
| PC-OS-05 | High | "Unique event_id" idempotency unenforceable under `PK (occurred_at, event_id)` | no |
| PC-OS-06 | High | Per-aggregate ordering guaranteed in prose, unenforced (`event_version` default 1, no unique) | no |
| PC-OS-07 | Medium | `retry_count` increments on claim; no backoff; no automated dead-letter; dual state sources | no |
| PC-OS-08 | Low | Retention example drops a partition that is never created; archival undefined | no |
| PC-OS-09 | Medium | Soft-deletable set never enumerated; tenant scoping inconsistent; several business keys uncovered | no |
| PC-OS-10 | High | Bootstrap DDL syntactically invalid (corrupted literal); loop ignores missing `tenant_id` | no |

Critical: 1. High: 3. Medium: 4. Low: 2.

## 8. Verdict for this scope

**FAIL** — the outbox schema is the strongest work in the package (correct composite PK, correct SKIP LOCKED claim pattern, real partitioning and retention story), but PC-OS-04 silently loses events on publisher crash while asserting the opposite, and PC-OS-10 means the bootstrap that would create any of this cannot execute. F-MED-B01 is substantively met; F-MED-B02 is met in structure but not in reliability; F-LOW-B02 is met in technique, not in coverage.
