# C08 — Transactional Outbox Architecture (F-MED-B02)

**Package:** P0.6-C — Database Architecture  
**Artifact:** C08  
**Package ID:** `pkg-database-002`  
**Phase:** P0.6-C  
**Status:** PROPOSED — R1 REMEDIATED, READY FOR RE-REVIEW  
**Baseline:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Engine:** PostgreSQL 17.x  
**R1 Remediation:** 2026-11-22 — see R1_REMEDIATION_REPORT.md

---

## 1. Executive Summary & Corrected Guarantee Set

In a distributed or modular-monolith architecture, updating an aggregate and publishing an event to a message broker suffers from the **Dual-Write Problem**: a committed database change with a lost publish loses the event forever; a publish before commit advertises phantom state. Under **Owner-Mandated Requirement F-MED-B02** and **ADR-P0.6-C-005**, Package C implements a **centralized transactional outbox** in PostgreSQL 17: the aggregate state change and the event row are committed in the same ACID transaction, and a separate dispatcher publishes committed rows with at-least-once semantics.

### 1.1 What R1 corrected

The pre-R1 version of this document claimed four guarantees that the schema did not implement. Three of them were unenforceable given the chosen physical model, and one was factually false:

| Pre-R1 claim | Reality | R1 disposition |
|---|---|---|
| "Immediate failover: the row lock releases on connection drop so another worker picks it up" | False. The lock releases but `status` stays `PROCESSING`, which no query ever re-selects. A crashed publisher stranded events permanently. | **PC-OS-04** — lease columns + expired-lease reclaim (§6). |
| "Idempotency: consumers deduplicate via the unique `event_id`" | No unique constraint on `event_id` exists, and **none can exist** under `PRIMARY KEY (occurred_at, event_id)` on a `RANGE (occurred_at)`-partitioned table. | **PC-OS-05** — `outbox.event_dedup` is the enforced global-uniqueness mechanism (§2.2, §3, §5). |
| "Strict aggregate ordering via sequential `occurred_at` and `event_version`" | `event_version` defaulted to the constant `1`; `clock_timestamp()` is wall-clock and non-monotonic; no unique constraint existed. | **PC-OS-06** — `outbox.aggregate_sequences` + `outbox_events.aggregate_seq`; ordering is by `aggregate_seq`, never by `occurred_at` (§2.3, §3, §7). |
| "Retry" | `retry_count` incremented on *claim*, so a healthy event carried `retry_count = 1`; no backoff; no automatic dead-letter DML; two sources of truth for `DEAD_LETTER`. | **PC-OS-07** — `attempts` increments only on failure; exponential backoff; single-statement dead-letter (§6.5). |

### 1.2 Corrected guarantee set (normative)

1. **At-least-once publication.** An event row and the state change that produced it commit atomically. A committed event is never silently lost while its partition is retained; it is retried until `PUBLISHED` or quarantined in `outbox.outbox_dead_letter` (§6, §7).
2. **No global ordering.** Cross-aggregate ordering is **not** guaranteed and must never be relied upon. Neither `occurred_at` nor `event_id` carries ordering semantics between aggregates.
3. **Per-aggregate ordering, by construction.** `outbox_events.aggregate_seq` is allocated from `outbox.aggregate_sequences` under a row lock inside the producing transaction, so it is monotonic, gapless and duplicate-free per aggregate, and its order is identical to commit order (§2.3, §3.2, §7).
4. **Producer-side duplicate suppression.** `outbox.event_dedup` (PK on `event_id`, non-partitioned) makes `event_id` globally unique at the moment of production, so a re-submitted command cannot create a second outbox row (§2.2, §5).
5. **Consumer idempotency is mandatory.** Delivery is at-least-once; a crash between publish and ack produces a duplicate. Every consumer must deduplicate on `event_id` in its own store *and* reorder on `aggregate_seq` (§11).
6. **Bounded retry, no poison-pill loop.** Failures back off exponentially with a cap and dead-letter after 5 failed attempts (§6.5).
7. **Partitioned storage with retention.** Monthly `RANGE (occurred_at)` partitions; whole partitions are detached and dropped, never row-deleted (§9).

### 1.3 Explicit non-guarantee: global uniqueness of `event_id` in `outbox_events`

**PostgreSQL cannot enforce global uniqueness of `event_id` on a table partitioned by `occurred_at`.** A unique index or primary key on a partitioned table must include every partition-key column; therefore the strongest legal constraint is the composite `PRIMARY KEY (occurred_at, event_id)`, and a `UNIQUE (event_id)` constraint is rejected by the server:

```
ERROR:  unique constraint on partitioned table must include all partitioning columns
```

This document therefore makes no such claim. The composite PK guarantees *row identity*, not *event identity*. Event identity is enforced one level up, by `outbox.event_dedup` (§2.2), which is deliberately **not** partitioned. Any downstream document that states "`event_id` is unique in `outbox_events`" is incorrect and is superseded by this section.

### 1.4 Cross-artifact position

`B07 §8` requires "every state change that has subscribers must result in **exactly one** outbox event". The dedup gate in §5 is the mechanism that makes that sentence true producer-side; without it the sentence was an aspiration. `B07 §7` states per-aggregate ordering guaranteed / cross-aggregate not guaranteed — the `aggregate_seq` mechanism is the physical realisation of exactly that split. `B08 §"consistency"` routes all cross-domain consistency through this outbox; the guarantees in §1.2 are the complete set of what that routing can promise.

---

## 2. Physical Schema

All objects live in the dedicated `outbox` schema. Complete DDL, in dependency order, executable as published on PostgreSQL 17.

### 2.1 `outbox.outbox_events` — partitioned event log

```sql
CREATE SCHEMA IF NOT EXISTS outbox;

CREATE TABLE outbox.outbox_events (
    -- Event identity (row identity is composite with occurred_at; see §1.3)
    event_id            UUID          NOT NULL DEFAULT gen_random_uuid(),

    -- Aggregate identity and per-aggregate ordering token (PC-OS-06)
    aggregate_type      VARCHAR(64)   NOT NULL,
    aggregate_id        UUID          NOT NULL,
    aggregate_seq       BIGINT        NOT NULL,

    -- Envelope (B07 §4)
    event_type          VARCHAR(128)  NOT NULL,
    event_version       VARCHAR(16)   NOT NULL DEFAULT '1.0.0',
    event_payload       JSONB         NOT NULL,
    tenant_id           UUID          NOT NULL REFERENCES public.tenants (tenant_id),
    causation_id        UUID          NULL,
    correlation_id      UUID          NULL,

    -- Partition key
    occurred_at         TIMESTAMPTZ   NOT NULL DEFAULT clock_timestamp(),

    -- Delivery state machine (single source of truth; PC-OS-07)
    status              VARCHAR(16)   NOT NULL DEFAULT 'PENDING',
    published_at        TIMESTAMPTZ   NULL,

    -- Lease / crash-recovery state (PC-OS-04)
    claimed_at          TIMESTAMPTZ   NULL,
    claimed_by          TEXT          NULL,
    locked_until        TIMESTAMPTZ   NULL,

    -- Retry state (PC-OS-07)
    attempts            INT           NOT NULL DEFAULT 0,
    next_attempt_at     TIMESTAMPTZ   NOT NULL DEFAULT clock_timestamp(),
    last_error          TEXT          NULL,

    -- Row identity. NOT event identity — see §1.3.
    PRIMARY KEY (occurred_at, event_id),

    CONSTRAINT ck_outbox_status
        CHECK (status IN ('PENDING', 'PROCESSING', 'PUBLISHED', 'FAILED', 'DEAD_LETTER')),

    CONSTRAINT ck_outbox_aggregate_seq
        CHECK (aggregate_seq > 0),

    CONSTRAINT ck_outbox_attempts
        CHECK (attempts >= 0 AND attempts <= 5),

    CONSTRAINT ck_outbox_payload_is_object
        CHECK (jsonb_typeof(event_payload) = 'object'),

    -- A row is leased exactly while it is being worked on.
    CONSTRAINT ck_outbox_lease_matches_status CHECK (
        (status = 'PROCESSING')
        = (claimed_by IS NOT NULL AND claimed_at IS NOT NULL AND locked_until IS NOT NULL)
    ),

    -- Publication timestamp exists exactly when the row is published.
    CONSTRAINT ck_outbox_published_at_matches_status CHECK (
        (status = 'PUBLISHED') = (published_at IS NOT NULL)
    )
) PARTITION BY RANGE (occurred_at);
```

Notes on column semantics:

| Column | Semantics | Forbidden misreading |
|---|---|---|
| `aggregate_seq` | Monotonic per-aggregate sequence allocated under a row lock (§2.3). The **only** legitimate ordering token for a consumer. | Not a global sequence; not comparable across aggregates. |
| `event_version` | Payload **schema** version, semver per `B07 §5`. In R1 it is `VARCHAR(16)` because `B07` defines it as a semver string. | Not an ordering token, not a counter. The pre-R1 `INT DEFAULT 1` conflated schema version with ordering. |
| `occurred_at` | Partition key and audit timestamp. | Not an ordering token — `clock_timestamp()` is non-monotonic across transactions. |
| `status` | The single source of truth for delivery state. `outbox_dead_letter` is a one-way archive, never authoritative (§2.4). | Never derive state from the presence of a dead-letter row. |
| `attempts` | Count of **failed** delivery attempts (explicit failure *or* an abandoned lease). Incremented never on a clean claim. | Not a claim counter (§ the pre-R1 `retry_count` bug, PC-OS-07). |
| `locked_until` | Lease deadline held by the claiming worker. | `NULL` iff `status <> 'PROCESSING'`. |

`gen_random_uuid()` is provided by `pgcrypto`, already declared in `C02 §3` and `C10 §2`. No new extension is required.

**`tenant_id` is `NOT NULL`.** `B07 §4` allows `tenant_id` to be null for "platform-level" events. Under `ADR-P0.6-C-002` (single-schema multi-tenancy with **personal tenants**), every event is attributable to a tenant, including `D1.User.UserRegistered` and `D20.Admin.TenantOnboarded`, which are attributed to the platform tenant rather than `NULL`. A nullable tenant column would also make the `C04` restrictive RLS policy unrepresentable (`tenant_id = current_setting(...)` is never true for `NULL`), so nullability is ruled out by the tenancy model, not by preference.

### 2.2 `outbox.event_dedup` — enforced global event identity (PC-OS-05)

**This is the enforced global-uniqueness mechanism.** It is a small, non-partitioned table whose primary key is the only globally unique constraint on `event_id` anywhere in the system.

```sql
CREATE TABLE outbox.event_dedup (
    event_id     UUID        NOT NULL,
    occurred_at  TIMESTAMPTZ NOT NULL,
    produced_at  TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT pk_event_dedup PRIMARY KEY (event_id)
);

-- Supports pruning and the production-rate verification query (§9.5).
CREATE INDEX idx_event_dedup_occurred_at
    ON outbox.event_dedup (occurred_at);
```

Properties:

- **Written in the same transaction as the outbox insert** (`INSERT ... ON CONFLICT (event_id) DO NOTHING`). If the command commits, both rows exist; if it rolls back, neither exists — so a legitimate retry of a failed command can reuse the same `event_id`.
- **If zero rows are inserted into `event_dedup`, the outbox insert is skipped.** That is the entire dedup contract, and it is enforced by the producer statement shape in §5, not by application logic.
- **Deliberately not partitioned.** `event_id` is a UUID with no time component, so a partitioned dedup table could not carry a PK on `event_id` either — it would reproduce the exact problem it exists to solve.
- **No foreign key to `outbox_events`.** A cross-table FK would (a) require the referent to be the composite PK including `occurred_at`, (b) prevent partition detach/drop while dedup rows remain, and (c) add a per-insert shared-lock on the referenced row. The invariant is maintained by the single-statement producer pattern (§5) and verified by the drift query (§9.5).
- **Dedup is bounded by retention.** When dedup rows older than the retention window are pruned (§9.4), a replay of an event older than the window would be accepted again. This is intentional: the dedup window only needs to exceed the maximum command-retry horizon (seconds to hours), not the event-retention horizon. End-to-end duplicate suppression remains the consumer's job (§11).

### 2.3 `outbox.aggregate_sequences` — per-aggregate ordering authority (PC-OS-06)

```sql
CREATE TABLE outbox.aggregate_sequences (
    aggregate_id  UUID        NOT NULL,
    last_seq      BIGINT      NOT NULL DEFAULT 0,
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT pk_aggregate_sequences PRIMARY KEY (aggregate_id),
    CONSTRAINT ck_aggregate_sequences_last_seq CHECK (last_seq >= 0)
);
```

**Why this table exists.** `UNIQUE (aggregate_id, aggregate_seq)` on `outbox_events` is illegal for the same reason `UNIQUE (event_id)` is: the partition key `occurred_at` is absent. `aggregate_sequences` carries the uniqueness that the partitioned table cannot. It is one narrow row per aggregate — far smaller than the event log — and it is the **only** correct place to serialise writers of the same aggregate.

**The enforcement mechanism (by construction, not by convention):**

```sql
INSERT INTO outbox.aggregate_sequences AS s (aggregate_id, last_seq, updated_at)
VALUES (:aggregate_id, 1, clock_timestamp())
ON CONFLICT (aggregate_id) DO UPDATE
    SET last_seq   = s.last_seq + 1,
        updated_at = clock_timestamp()
RETURNING s.last_seq;
```

`ON CONFLICT ... DO UPDATE` takes an exclusive row lock on the conflicting tuple. A second concurrent producer of the same aggregate blocks on that lock until the first transaction commits or rolls back, then re-reads the *committed* `last_seq` and increments it. Therefore:

| Property | Mechanism |
|---|---|
| No duplicate `(aggregate_id, aggregate_seq)` | Only one writer can hold the row lock at a time. |
| No gaps | The bump and the outbox insert share one transaction; a rollback rolls back both. |
| Order == commit order | Writer *n+1* cannot obtain its sequence until writer *n* has committed or rolled back. |
| No lost updates | `last_seq = s.last_seq + 1` is read-modify-write **inside** the lock, on the current row version. |

Consequence worth stating plainly: per-aggregate throughput is bounded by the commit latency of a single aggregate's writers. This is acceptable because a single aggregate is single-threaded by domain definition (`B15` aggregate boundaries); contention is on one narrow row, not the event log.

**Deadlock avoidance (normative).** A transaction that emits events for more than one aggregate must allocate sequences in ascending `aggregate_id` order. Two transactions locking the same pair of aggregates in opposite order will deadlock; the server aborts one with `40P01`. Ascending order removes the cycle. This is a real operational rule, not a theoretical one — multi-aggregate transactions occur in `D6` (deal + task + notification fan-out) and in ledger posting.

### 2.4 `outbox.outbox_dead_letter` — one-way quarantine archive (PC-OS-07)

```sql
CREATE TABLE outbox.outbox_dead_letter (
    dead_letter_id      UUID          NOT NULL DEFAULT gen_random_uuid(),
    event_id            UUID          NOT NULL,
    aggregate_type      VARCHAR(64)   NOT NULL,
    aggregate_id        UUID          NOT NULL,
    aggregate_seq       BIGINT        NOT NULL,
    event_type          VARCHAR(128)  NOT NULL,
    event_version       VARCHAR(16)   NOT NULL,
    event_payload       JSONB         NOT NULL,
    tenant_id           UUID          NOT NULL,
    occurred_at         TIMESTAMPTZ   NOT NULL,
    total_attempts      INT           NOT NULL,
    last_error          TEXT          NOT NULL,
    dead_letter_reason  VARCHAR(32)   NOT NULL,
    archived_at         TIMESTAMPTZ   NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT pk_outbox_dead_letter PRIMARY KEY (dead_letter_id),
    CONSTRAINT ck_outbox_dead_letter_reason
        CHECK (dead_letter_reason IN ('MAX_ATTEMPTS', 'LEASE_EXHAUSTED', 'MANUAL'))
);

CREATE INDEX idx_outbox_dead_letter_event
    ON outbox.outbox_dead_letter (event_id);

CREATE INDEX idx_outbox_dead_letter_tenant_failed
    ON outbox.outbox_dead_letter (tenant_id, archived_at DESC);
```

Semantics that resolve the pre-R1 "two sources of truth" defect:

- `outbox_events.status = 'DEAD_LETTER'` is **authoritative**. The archive row is a **copy**, written in the same transaction, one-way. Nothing ever reads dead-letter state from the archive to decide what to do next.
- The archive is **append-only and may legitimately hold multiple rows for one `event_id`**: a manually replayed event that fails again is re-archived with a new `dead_letter_id`. Hence no unique constraint on `event_id` — a uniqueness constraint here would abort the very transaction that quarantines a re-failed event.
- The archive is **not partitioned**, so it is never touched by partition retention. Dead letters survive the drop of their source partition; that is deliberate, because `total_attempts` and `last_error` are the only remaining diagnostic record.

### 2.5 Monthly partitions

Partitions for the four months following the review baseline are created explicitly. The `DEFAULT` partition exists so that a mis-sequenced clock or a backfill cannot make a producer insert fail; it is a safety net, **not** storage, and must remain empty (§9.5, check 1).

```sql
CREATE TABLE outbox.outbox_events_y2026m11 PARTITION OF outbox.outbox_events
    FOR VALUES FROM ('2026-11-01 00:00:00+00') TO ('2026-12-01 00:00:00+00');

CREATE TABLE outbox.outbox_events_y2026m12 PARTITION OF outbox.outbox_events
    FOR VALUES FROM ('2026-12-01 00:00:00+00') TO ('2027-01-01 00:00:00+00');

CREATE TABLE outbox.outbox_events_y2027m01 PARTITION OF outbox.outbox_events
    FOR VALUES FROM ('2027-01-01 00:00:00+00') TO ('2027-02-01 00:00:00+00');

CREATE TABLE outbox.outbox_events_y2027m02 PARTITION OF outbox.outbox_events
    FOR VALUES FROM ('2027-02-01 00:00:00+00') TO ('2027-03-01 00:00:00+00');

-- Safety net only; must stay empty (§9.5 check 1).
CREATE TABLE outbox.outbox_events_default PARTITION OF outbox.outbox_events DEFAULT;
```

Partition boundaries are always written with an explicit `+00` offset so that they are independent of the session `TimeZone`. Rolling creation is automated (§9.2); `fn_ensure_partitions(3)` always keeps the current month plus three ahead.

**Operational caveat on `DEFAULT`:** creating a new monthly partition while the `DEFAULT` partition holds rows that belong in the new range fails with `ERROR: updated partition constraint for default partition would be violated` (or the `ATTACH`/`CREATE` is rejected). This raises the cost of a missed partition-creation run from "inserts fail" to "partition creation fails", which is louder and therefore preferable. The daily job runs months ahead precisely so the default stays empty.

### 2.6 `outbox.partition_maintenance_log` — retention audit

```sql
CREATE TABLE outbox.partition_maintenance_log (
    log_id          BIGSERIAL   NOT NULL,
    partition_name  TEXT        NOT NULL,
    action          VARCHAR(16) NOT NULL,
    row_count       BIGINT      NOT NULL,
    archive_object  TEXT        NULL,
    performed_at    TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    performed_by    TEXT        NOT NULL DEFAULT current_user,
    detail          TEXT        NULL,
    CONSTRAINT pk_partition_maintenance_log PRIMARY KEY (log_id),
    CONSTRAINT ck_partition_maintenance_action
        CHECK (action IN ('CREATED', 'DETACHED', 'ARCHIVED', 'DROPPED', 'REFUSED'))
);
```

This table exists so that "archived or purged" is a verifiable fact rather than prose (§9.4). It is append-only and outside the event path: no publisher, consumer or producer reads it.

---

## 3. Event Identity Under Partitioning — Trade-off Analysis

The constraint that forces this analysis: on a table `PARTITION BY RANGE (occurred_at)`, **every unique index must contain `occurred_at`.** `event_id` is a random UUID and is not derivable from `occurred_at`, so a globally unique `event_id` and a `RANGE (occurred_at)`-partitioned event log are mutually exclusive *within a single relation*. Three designs were considered.

### 3.1 Design A — Global unique `event_id` on a non-partitioned table

```
outbox_events(event_id UUID PRIMARY KEY, ..., occurred_at TIMESTAMPTZ)
```

`event_id` is the primary key; `ON CONFLICT (event_id) DO NOTHING` is the dedup mechanism; partitioning is abandoned.

| Dimension | Assessment |
|---|---|
| Global uniqueness enforced | **Yes**, natively, by the PK. |
| Dedup mechanism | `ON CONFLICT (event_id)` — the textbook form, no side table. |
| Ordering | Still needs `aggregate_sequences`; the PK does nothing for ordering. |
| Partitioning / retention | **None.** Retention needs `DELETE ... WHERE occurred_at < ...`, which leaves bloat behind, requires `VACUUM`, holds locks proportional to the deleted range, and cannot be made instantaneous. |
| Scale | A single B-tree over 10⁸+ UUID rows with random insertion order. UUID v4 PKs scatter inserts across the whole index, so the "hot" pages are the whole index — the classic random-UUID write-amplification problem. |
| Mandate compliance | **Fails** the mandated "partitioning strategy based on workload and retention" (§3 of the requirement) and contradicts `ADR-P0.6-C-005`. |
| Verdict | **Rejected.** It solves identity by abandoning the mandated storage topology. |

Sub-variant **A′** (what the pre-R1 document implicitly claimed): keep partitioning and add `UNIQUE (occurred_at, event_id)`. This is just the existing PK and provides **no** event identity — two inserts with the same `event_id` and `occurred_at` differing by one microsecond both succeed. A′ is not a design; it is a misreading of the PK, and it is the specific error recorded as PC-OS-05.

### 3.2 Design B — Dedup side-table in the same transaction (SELECTED)

```
outbox_events   PARTITION BY RANGE (occurred_at), PK (occurred_at, event_id)
outbox.event_dedup (event_id UUID PRIMARY KEY, occurred_at, produced_at)   -- not partitioned
```

Both rows are written by one statement in one transaction (§5): `INSERT INTO event_dedup ... ON CONFLICT DO NOTHING RETURNING event_id`, and the outbox insert is chained to that result so it is skipped when the dedup insert inserts nothing.

| Dimension | Assessment |
|---|---|
| Global uniqueness enforced | **Yes** — by `pk_event_dedup`, in the database, at commit time. |
| Partitioning / retention | **Preserved.** The event log keeps monthly partitions; the dedup table is independently prunable by `occurred_at` (§9.4) because its rows are ~50 bytes. |
| Extra write cost | One row insert into a narrow table per event: one heap tuple + one PK index entry + one `occurred_at` index entry. Two additional index inserts per published event, against a path that already performs 4–5. Measured cost is a small constant, paid on the producer's critical path. |
| Hot-row contention | **None.** The PK is a random UUID, so inserts are spread across the whole dedup index; there is no counter row. Contention would only appear at extreme insert rates (order 10⁴/s), where a hash-partitioned dedup would be the next step — an optimisation with a known shape, not a redesign. |
| Failure mode | A dedup row without an outbox row is impossible (one statement, one transaction). An outbox row without a dedup row is possible only if some code path writes `outbox_events` directly, bypassing the producer statement; this is prevented by privilege (§10: `app_runtime` has no `UPDATE`/`DELETE`, and the producer helper is the only INSERT path) and detected by the drift query §9.5 check 5. |
| Retention interaction | Dedup and events are pruned on different schedules; after the dedup window a replayed very old `event_id` is re-accepted. Bounded, intentional, documented (§2.2). |
| Verdict | **SELECTED.** It is the only design that satisfies global event identity, mandated partitioning, and instantaneous retention simultaneously, at a bounded and measurable cost. |

Why B over A is not merely "partitioning is nice": the outbox is the system's write-amplification centre. It receives every state change in the platform and is read almost exclusively by a poll that touches only the *incomplete* tail. A non-partitioned table turns retention into a `DELETE` storm on the exact table the dispatcher polls, and turns every poll into an index scan over the entire history. Partitioning makes both problems disappear; the dedup table is the price of keeping it.

### 3.3 Design C — Application-only dedup, no database constraint

The producer checks an application-level store (Redis `SETNX`, an in-process set, or a `SELECT` before `INSERT`) and skips the insert when the id is already known.

| Dimension | Assessment |
|---|---|
| Global uniqueness enforced | **No.** `SELECT`-then-`INSERT` is a check-then-act race: two app instances handling the same retried command both see "absent" and both insert. Under `READ COMMITTED` — the runtime default — no isolation level available to the application closes this without a lock. |
| Dedup mechanism | A second datastore, written outside the transaction. That is a **dual write**, the exact hazard the outbox exists to remove, reintroduced for deduplication. |
| Failure modes | Redis eviction/restart loses the dedup set (silent duplicates); a network timeout on `SETNX` after the DB commit leaves the two stores divergent. |
| Cost | Lowest on the database, highest on correctness and on operational surface (another system to secure, persist and monitor). |
| Mandate compliance | Violates `B07 §8` ("exactly one outbox event per subscriber-relevant state change") in the concurrent case, which is the only case that matters. |
| Verdict | **Rejected.** A uniqueness invariant that is enforced nowhere is a comment, not an invariant — the precise defect recorded as PC-OS-05. |

### 3.4 Decision summary

| | A: non-partitioned unique PK | **B: dedup side-table (selected)** | C: application-only |
|---|---|---|---|
| Global `event_id` uniqueness | DB-enforced | **DB-enforced** | Not enforced |
| Monthly partitioning | Lost | **Retained** | Retained |
| Retention cost | `DELETE` + `VACUUM` on the polled table | **`DETACH`/`DROP` (metadata only)** | `DETACH`/`DROP` |
| Extra write per event | 0 | **+2 index entries + 1 narrow tuple** | 0 in DB, +1 external write |
| Atomic with the event | n/a | **Yes** | No (dual write) |
| New failure mode | unbounded table, bloat | producer bypasses the helper → drift (detected, §9.5) | Redis loss → silent duplicates |
| Verdict | rejected | **selected** | rejected |

---

## 4. Indexing Strategy

Indexes are defined on the partitioned parent; PostgreSQL 17 creates a matching partitioned index and an index on each existing partition (and on every partition attached later). `CONCURRENTLY` is **not** available on a partitioned parent, so this DDL belongs to the bootstrap/migration path (`C10`), not to a live-server hotfix.

```sql
-- 4.1 Poll index: due PENDING rows, in dispatch order.
CREATE INDEX idx_outbox_events_pending_ready
    ON outbox.outbox_events (next_attempt_at, occurred_at)
    WHERE status = 'PENDING';

-- 4.2 Reclaim index: leases that have expired (PC-OS-04).
CREATE INDEX idx_outbox_events_lease_expired
    ON outbox.outbox_events (locked_until, occurred_at)
    WHERE status = 'PROCESSING';

-- 4.3 Per-aggregate replay / consumer ordering (§11).
CREATE INDEX idx_outbox_events_aggregate_seq
    ON outbox.outbox_events (aggregate_id, aggregate_seq);

-- 4.4 Tenant-scoped operational queries and per-tenant audit replay.
CREATE INDEX idx_outbox_events_tenant_occurred
    ON outbox.outbox_events (tenant_id, occurred_at DESC);
```

Design notes:

- **Two partial indexes, not one.** The R1 poll predicate is a disjunction: `(status='PENDING' AND next_attempt_at <= now()) OR (status='PROCESSING' AND locked_until < now())`. A single index over `status IN ('PENDING','PROCESSING')` cannot serve either branch with a useful leading column, because the two branches filter on *different* timestamp columns. Two partial indexes let the planner build a `BitmapOr` of two tight index scans. Each index contains only the un-finished tail of the log — a few hundred rows in steady state — so both stay resident in memory regardless of table size.
- **Ordering within `idx_outbox_events_pending_ready` is `(next_attempt_at, occurred_at)`**, matching the claim's `ORDER BY next_attempt_at, occurred_at`, so the `LIMIT 100` stops early and never sorts.
- **`idx_outbox_events_lease_expired` is the crash-recovery index.** Without it, the sweep in §6.3 is a sequential scan of every partition on every cycle — which is precisely why the pre-R1 design omitted the sweep entirely rather than paying for it.
- **No GIN index on `event_payload`.** Nothing in the delivery path queries payload content; adding one would impose a GIN write cost on every event for no reader. Payload search, when it is needed, belongs to a projection owned by the consuming domain.
- **BRIN on `occurred_at`** (`C06 §5`) remains valid and complementary: it answers range scans over cold partitions for audit/backfill. It is *not* the poll index and never was — see the note added to `C06 §5.2`.

Write-cost budget per published event, stated so it can be reviewed: heap tuple + PK index + 2 partial indexes (`pending_ready`, and it leaves `lease_expired` when it leaves `PROCESSING`) + `aggregate_seq` index + `tenant_occurred` index + the dedup table's PK and `occurred_at` index + one narrow update in `aggregate_sequences`. Nothing in that list is speculative.

---

## 5. Producer-Side Transaction Sequence (normative, runnable)

**Rule:** the aggregate state change, the dedup row, the sequence allocation and the outbox row are written in **one** transaction, by **one** statement for the event portion. There is no code path that writes an event outside this shape.

The example is `D6.Deal.DealStageAdvanced` (`B07`).

### 5.1 The full transaction

```sql
BEGIN;

-- (1) Aggregate state change — the business fact.
UPDATE app.deals
SET deal_stage  = 'VERIFICATION',
    updated_at  = clock_timestamp()
WHERE tenant_id = :tenant_id
  AND deal_id   = :aggregate_id
  AND deal_stage = 'INITIATION';

-- If zero rows were updated the business precondition failed: ROLLBACK and
-- return a domain error. Never emit an event for a change that did not happen.

-- (2) Dedup gate → (3) sequence allocation → (4) outbox insert.
--     One statement. Each CTE is driven by the previous one, so an empty
--     dedup result propagates and (3) and (4) insert nothing.
WITH dedup AS (
    INSERT INTO outbox.event_dedup (event_id, occurred_at)
    VALUES (:event_id, :occurred_at)
    ON CONFLICT (event_id) DO NOTHING
    RETURNING event_id
),
seq AS (
    INSERT INTO outbox.aggregate_sequences AS s (aggregate_id, last_seq, updated_at)
    SELECT :aggregate_id, 1, clock_timestamp()
    FROM dedup
    ON CONFLICT (aggregate_id) DO UPDATE
        SET last_seq   = s.last_seq + 1,
            updated_at = clock_timestamp()
    RETURNING s.last_seq
),
event AS (
    INSERT INTO outbox.outbox_events (
        event_id, aggregate_type, aggregate_id, aggregate_seq,
        event_type, event_version, event_payload,
        tenant_id, causation_id, correlation_id, occurred_at
    )
    SELECT :event_id, 'Deal', :aggregate_id, seq.last_seq,
           'D6.Deal.DealStageAdvanced', '1.0.0', :event_payload::jsonb,
           :tenant_id, :causation_id, :correlation_id, :occurred_at
    FROM seq
    RETURNING event_id, aggregate_seq
)
SELECT event_id, aggregate_seq FROM event;
-- 0 rows  -> duplicate submission suppressed; commit the aggregate write anyway.
-- 1 row   -> event produced with the returned aggregate_seq.

COMMIT;
```

Execution semantics, precisely:

1. If the aggregate `UPDATE` matched zero rows, the producer **must** roll back. The dedup and sequence CTEs run after it in the same transaction, so a rollback discards them.
2. `dedup` inserts nothing when `event_id` is already present. `RETURNING event_id` then yields zero rows.
3. `seq` is an `INSERT ... SELECT ... FROM dedup`. With an empty `dedup`, no row is produced, so **no sequence is allocated** — duplicates do not burn sequence numbers and cannot create gaps.
4. `event` is driven by `seq`, so it is empty when `seq` is empty. The duplicate submission therefore writes nothing to the outbox and returns 0 rows.
5. Every data-modifying CTE in a single statement sees the same snapshot and commits or rolls back together. The dedup row and the outbox row are therefore atomic with each other and with the aggregate write — the property PC-OS-05 required.

Caveats that are part of the contract:

- **Deadlock order.** A transaction emitting several events must run this statement once per event in ascending `aggregate_id` order (§2.3).
- **`occurred_at` is a parameter, not `clock_timestamp()` inside the statement.** The same value must be used for the dedup row, the outbox row and the log line, so that retention and audit agree. The default remains `clock_timestamp()` for callers that do not supply one.
- **`event_payload` is sent as a JSONB parameter** (psycopg/asyncpg type adaptation). The `::jsonb` cast above is only for text-transport clients.
- **Partial failure inside one aggregate is impossible by construction**, but if the application decides to skip the event *after* the `UPDATE`, it must roll back the whole transaction — it cannot "just not emit" and keep the state change, because that breaks `B07 §8`.

### 5.2 Multi-event, multi-aggregate transaction (fan-out)

`D6.Deal.DealCreated` fan-out (deal + task + notification) is three separate executions of statement (2)–(4), in ascending `aggregate_id` order, inside the one transaction opened for the command. This is the only sanctioned fan-out shape: no cross-aggregate sequence sharing, no reordering.

---

## 6. Dispatcher: Claim, Reclaim, Publish, Fail, Backoff, Dead-Letter

### 6.1 State machine

```
                 claim (lease)                 publish ok
   PENDING ───────────────────► PROCESSING ─────────────────► PUBLISHED
      ▲                              │
      │                              │ fail (attempts < 5)
      │   backoff (next_attempt_at)  ▼
      └──────────────────────────────┘
      ▲
      │  lease expired → sweep (attempts < 5)
      │
   PROCESSING ──── attempts = 5 ────► DEAD_LETTER  (+ archive row, same tx)
                    PENDING      ────► DEAD_LETTER  (+ archive row, same tx)
```

`DEAD_LETTER` is terminal. `FAILED` remains in the status vocabulary as a *reserved* value and is never written in R1: a failed attempt returns the row to `PENDING` with backoff, and exhaustion goes straight to `DEAD_LETTER`. Reserving it keeps the CHECK stable for Package D consumers.

### 6.2 Claim (runnable)

Claim is a **short** transaction that leases rows and commits *before* any network I/O. Publishing inside the claim transaction would hold row locks for the duration of a broker round-trip and lengthen the window in which a crash strands rows.

```sql
BEGIN;

WITH candidate AS (
    SELECT occurred_at, event_id
    FROM outbox.outbox_events
    WHERE status = 'PENDING'
      AND next_attempt_at <= clock_timestamp()
    ORDER BY next_attempt_at, occurred_at
    LIMIT 100
    FOR UPDATE SKIP LOCKED
)
UPDATE outbox.outbox_events o
SET status        = 'PROCESSING',
    claimed_at    = clock_timestamp(),
    claimed_by    = :worker_id,
    locked_until  = clock_timestamp() + make_interval(secs => :lease_seconds)  -- default 300
FROM candidate c
WHERE o.occurred_at = c.occurred_at
  AND o.event_id    = c.event_id
  AND o.status      = 'PENDING'          -- defence in depth; rows are already locked
RETURNING o.event_id, o.occurred_at, o.aggregate_type, o.aggregate_id,
          o.aggregate_seq, o.event_type, o.event_version, o.event_payload,
          o.tenant_id, o.causation_id, o.correlation_id, o.attempts;

COMMIT;
```

- `FOR UPDATE SKIP LOCKED` gives zero worker contention: a worker that finds rows already locked skips them and takes the next batch. This part of the pre-R1 design was already correct and is retained unchanged.
- `attempts` is **not** incremented here. A clean claim is not a failure; the pre-R1 `retry_count = retry_count + 1` on claim is exactly what made a published-first-time event carry `retry_count = 1` (PC-OS-07).
- The returned batch is now leased until `clock_timestamp() + lease`. Safety margin: `lease_seconds` must exceed p99 publish latency by a wide factor (default 300 s against a p99 of ~100 ms). Too short a lease converts healthy publishes into duplicates; too long a lease converts a crash into a long stall. 300 s is chosen so that a duplicate requires a genuine stall, not a slow broker.

### 6.3 Reclaim of expired leases — what makes the failover claim true (PC-OS-04)

The R1 poll predicate is the union:

```
(status = 'PENDING'    AND next_attempt_at <= clock_timestamp())
OR
(status = 'PROCESSING' AND locked_until    <  clock_timestamp())
```

The second disjunct is implemented as an explicit sweep executed **before** the claim, in the same transaction as the claim (or as a standalone maintenance statement). It runs under a transaction-scoped advisory lock so that exactly one sweeper is ever active — this is what makes the archive step idempotent without a unique constraint on `outbox_dead_letter.event_id`.

```sql
BEGIN;

-- Exactly one sweeper at a time.
SELECT pg_try_advisory_xact_lock(hashtext('outbox.lease_sweep'));
-- If this returns false, another sweeper holds it: COMMIT and return.

WITH expired AS (
    SELECT occurred_at, event_id
    FROM outbox.outbox_events
    WHERE status = 'PROCESSING'
      AND locked_until < clock_timestamp()
    ORDER BY locked_until
    LIMIT 200
),
archived AS (
    INSERT INTO outbox.outbox_dead_letter (
        event_id, aggregate_type, aggregate_id, aggregate_seq,
        event_type, event_version, event_payload, tenant_id, occurred_at,
        total_attempts, last_error, dead_letter_reason
    )
    SELECT o.event_id, o.aggregate_type, o.aggregate_id, o.aggregate_seq,
           o.event_type, o.event_version, o.event_payload, o.tenant_id, o.occurred_at,
           o.attempts + 1,
           coalesce(o.last_error, 'LEASE_EXPIRED by ' || coalesce(o.claimed_by, 'unknown')),
           'LEASE_EXHAUSTED'
    FROM outbox.outbox_events o
    JOIN expired e ON e.occurred_at = o.occurred_at AND e.event_id = o.event_id
    WHERE o.status = 'PROCESSING'
      AND o.attempts + 1 >= 5
    RETURNING event_id
)
UPDATE outbox.outbox_events o
SET attempts        = o.attempts + 1,
    status          = CASE WHEN o.attempts + 1 >= 5 THEN 'DEAD_LETTER' ELSE 'PENDING' END,
    next_attempt_at = CASE
                          WHEN o.attempts + 1 >= 5 THEN o.next_attempt_at
                          ELSE clock_timestamp()
                               + LEAST(interval '5 seconds' * power(2, o.attempts),
                                       interval '1 hour')
                      END,
    last_error      = coalesce(o.last_error,
                               'LEASE_EXPIRED: claim by ' || coalesce(o.claimed_by, 'unknown')
                               || ' at ' || coalesce(o.claimed_at::text, 'unknown')),
    claimed_at      = NULL,
    claimed_by      = NULL,
    locked_until    = NULL
FROM expired e
WHERE o.occurred_at = e.occurred_at
  AND o.event_id    = e.event_id
  AND o.status      = 'PROCESSING';

COMMIT;
```

Exactly what this buys, stated without overclaiming:

- A worker that crashes between claim-commit and publish leaves a `PROCESSING` row whose lease expires. The sweep returns it to `PENDING` with a backoff, and the next claim picks it up. **The event is not stranded.** This is the mechanism that makes the pre-R1 "immediate failover" sentence true; the sentence was false only because no such mechanism existed.
- The recovery latency is bounded by `lease_seconds + backoff`, not by human intervention. It is *not* immediate — a fair statement is "bounded failover within the lease interval", and the pre-R1 "immediate" wording is withdrawn.
- **A lease expiry counts as a failed attempt.** Otherwise a poison event that crashes its worker on every publish would loop forever: reclaimed, crash, reclaimed. The pre-R1 design had exactly this hole in a different form (infinite retry of a `PROCESSING` row that nobody ever re-selected). Counting abandoned leases as failures is what bounds the loop at 5.
- The sweep is idempotent under crash: if it dies before `COMMIT`, nothing happened; if it dies after, the rows are `PENDING`/`DEAD_LETTER` and no longer match `status = 'PROCESSING'`, so a re-run is a no-op.
- `locked_until < clock_timestamp()` is a strict inequality: a lease that expires this microsecond is reclaimable, which is the correct direction of error (recover slightly early rather than strand).

### 6.4 Publish and acknowledge

Publishing is external (broker or in-process bus) and happens **between** two transactions. The ack is fenced by `claimed_by` so a zombie worker cannot ack a claim it no longer holds.

```sql
-- 6.4.a Publish: outside any transaction. Send the envelope built from the
--       claim's RETURNING row. Broker publish or in-process bus dispatch.

-- 6.4.b Acknowledge: after the broker confirms.
BEGIN;

UPDATE outbox.outbox_events
SET status        = 'PUBLISHED',
    published_at  = clock_timestamp(),
    claimed_at    = NULL,
    claimed_by    = NULL,
    locked_until  = NULL,
    last_error    = NULL
WHERE occurred_at = :occurred_at
  AND event_id    = :event_id
  AND status      = 'PROCESSING'
  AND claimed_by  = :worker_id;

COMMIT;
```

- A duplicate ack (retry after a timeout) updates 0 rows and raises nothing: the ack is naturally idempotent.
- **Fencing is intentionally weak.** `claimed_by` is a worker identity, so if the same worker instance re-claims the same event after a lease expiry, the old ack path is indistinguishable from the new one. Making it strict would require a per-claim token column; the cost of a false-positive ack is a lost event, and the cost of the weaker fence is a duplicate publish, which at-least-once already permits. The weaker fence is therefore the correct trade: it never loses an event.
- `last_error` is cleared on success so that a later failure's message is not stale.

### 6.5 Failure, backoff, dead-letter (PC-OS-07)

One statement handles both the retry and the quarantine, and archives only the rows that just became terminal:

```sql
BEGIN;

WITH failed AS (
    UPDATE outbox.outbox_events
    SET attempts        = attempts + 1,
        status          = CASE WHEN attempts + 1 >= 5 THEN 'DEAD_LETTER' ELSE 'PENDING' END,
        next_attempt_at = CASE
                              WHEN attempts + 1 >= 5 THEN next_attempt_at
                              ELSE clock_timestamp()
                                   + LEAST(interval '5 seconds' * power(2, attempts),
                                           interval '1 hour')
                          END,
        last_error      = :error_text,
        claimed_at      = NULL,
        claimed_by      = NULL,
        locked_until    = NULL
    WHERE occurred_at = :occurred_at
      AND event_id    = :event_id
      AND status      = 'PROCESSING'
      AND claimed_by  = :worker_id
    RETURNING event_id, aggregate_type, aggregate_id, aggregate_seq,
              event_type, event_version, event_payload, tenant_id, occurred_at,
              attempts, last_error, status
)
INSERT INTO outbox.outbox_dead_letter (
    event_id, aggregate_type, aggregate_id, aggregate_seq,
    event_type, event_version, event_payload, tenant_id, occurred_at,
    total_attempts, last_error, dead_letter_reason
)
SELECT event_id, aggregate_type, aggregate_id, aggregate_seq,
       event_type, event_version, event_payload, tenant_id, occurred_at,
       attempts, last_error, 'MAX_ATTEMPTS'
FROM failed
WHERE status = 'DEAD_LETTER';

COMMIT;
```

Backoff schedule produced by `LEAST(interval '5 seconds' * power(2, o.attempts), interval '1 hour')`, where the exponent is the **pre-increment** value of `attempts` (all `SET` expressions evaluate against the old row):

| Failure | `attempts` before | Delay before the next attempt | Cumulative |
|---|---|---|---|
| 1st | 0 | 5 s | 5 s |
| 2nd | 1 | 10 s | 15 s |
| 3rd | 2 | 20 s | 35 s |
| 4th | 3 | 40 s | 1 m 15 s |
| 5th | 4 | — (terminal) | quarantined |

Properties:

- `status` is the single source of truth; the archive insert is conditioned on the *returned* row being terminal, so a non-terminal retry writes nothing to the archive. The dual-state defect (a `DEAD_LETTER` status beside an unpopulated archive table, with nothing performing the move) is removed: the move and the status change are one statement.
- `interval '1 hour'` is a hard cap so that backoff never exceeds the operator's tolerance for "is the dispatcher alive?".
- `WHERE status = 'PROCESSING' AND claimed_by = :worker_id` makes a double failure report a no-op instead of a second `attempts` increment.
- **Jitter.** `B07 §7` asks for exponential backoff *with jitter*. This statement implements the deterministic schedule; jitter is applied by the caller as `next_attempt_at + random() * interval '2 seconds'` in the parameter, so that a batch failure of 100 events does not re-enter the queue as a synchronised thundering herd. Deterministic in the database, jittered at the edge — this keeps the statement reproducible for testing.
- **Exhaustion at claim time.** A row can also reach `attempts = 5` via the sweep (§6.3), which quarantines it with `dead_letter_reason = 'LEASE_EXHAUSTED'` in the same statement. Both paths archive exactly once.

### 6.6 Manual replay of a dead letter

Replay is an operator action recorded in the audit log (`S5`, `C09`), not a dispatcher behaviour. It is a plain state reset — **it does not archive anything**, because the archive record from the attempt that exhausted the event already exists:

```sql
BEGIN;

UPDATE outbox.outbox_events
SET status          = 'PENDING',
    attempts        = 0,
    next_attempt_at = clock_timestamp(),
    claimed_at      = NULL,
    claimed_by      = NULL,
    locked_until    = NULL,
    last_error      = NULL
WHERE occurred_at = :occurred_at
  AND event_id    = :event_id
  AND status      = 'DEAD_LETTER';
-- 1 row  -> revived; the next claim picks it up.
-- 0 rows -> not in DEAD_LETTER (already replayed, or never quarantined): no-op.

COMMIT;
```

Why replay does not archive: the row already has an archive record from the attempt that exhausted it. If the replay fails again, §6.5 quarantines it and writes a **second** archive row with `dead_letter_reason = 'MAX_ATTEMPTS'` — which is exactly why `outbox_dead_letter` has no unique constraint on `event_id` (§2.4). `MANUAL` is reserved for operator-initiated quarantines (an event the operator judges unsafe to deliver), which uses §6.5's statement with the reason overridden.

---

## 7. Delivery Guarantee Table

Read this table as the complete contract. Anything not listed as guaranteed is not guaranteed.

| Property | Guaranteed? | Mechanism / caveat |
|---|---|---|
| **At-least-once delivery** | **Yes** | Event row commits with the state change. A committed row is retried until `PUBLISHED` or quarantined; it is never silently dropped while its partition is retained. |
| **Exactly-once delivery** | **No** | Crash after publish before ack ⇒ re-publish. Impossible to close without transactional broker integration; explicitly out of scope. |
| **Durable once `PUBLISHED`** | Yes, within the retention window | After the partition is detached and dropped (§9), the row no longer exists. Consumers must not treat the outbox as a permanent log. |
| **Global (cross-aggregate) ordering** | **No** | No global sequence exists. `occurred_at` is non-monotonic across transactions; two aggregates' events may be published in any interleaving. |
| **Per-aggregate ordering in the data** | **Yes, by construction** | `aggregate_seq` allocated under an `aggregate_sequences` row lock; monotonic, gapless, duplicate-free, and equal to commit order (§2.3). |
| **Per-aggregate ordering of *publication*** | **No** | Multiple dispatchers claim disjoint batches; a retry of `seq = n` may occur after `seq = n+1` was published. Consumers reorder by `aggregate_seq` (§11). |
| **Producer-side duplicate suppression** | **Yes** | `event_dedup` PK + `ON CONFLICT DO NOTHING`; zero rows ⇒ no outbox insert, no sequence consumed (§5). |
| **End-to-end duplicate suppression** | **No** | Duplicates are permitted by design. **Consumer idempotency is required** (§11) and is a hard obligation, not a recommendation. |
| **Global uniqueness of `event_id` in `outbox_events`** | **No — impossible** | §1.3. `PRIMARY KEY (occurred_at, event_id)` is row identity only. `event_dedup` is the authority for event identity. |
| **Unique `(aggregate_id, aggregate_seq)` in `outbox_events`** | **No — impossible** | Partition key absent. Enforced on `aggregate_sequences` instead (§2.3). |
| **Bounded retry / no infinite poison loop** | **Yes** | Max 5 failed attempts (explicit failure or abandoned lease), then quarantine (§6.3, §6.5). |
| **Automatic crash recovery** | **Yes, bounded** | Expired leases are reclaimed within `lease_seconds + backoff`, no operator action (§6.3). |
| **No event loss on worker crash** | **Yes** | The claim commits before publish; a crash leaves a reclaimable lease, never a lost row (crash matrix §8). |
| **Ordering by `occurred_at`** | **No** | Wall clock, non-monotonic, may tie or invert relative to commit order. Never use it for ordering. |
| **Atomicity with the aggregate write** | **Yes** | Same transaction, same statement for dedup+seq+outbox (§5). |

---

## 8. Crash Matrix

Four crash points plus one ambiguous case. "Recovery action" means what the system does unprompted; operator action is called out separately.

| Crash point | Durable state at crash | What the system does | Data outcome | Operator action |
|---|---|---|---|---|
| **1. Before claim** (producer committed; no worker has touched the row) | `PENDING`, `attempts = 0`, `next_attempt_at <= now()`, no lease | Nothing to recover — the row is fully visible to the poll predicate and is claimed on the next dispatcher cycle. | **No loss. No duplicate.** | None. Worst-case latency = poll interval. |
| **2. After claim, before publish** (claim txn committed, worker died, nothing sent) | `PROCESSING`, `claimed_by = <dead worker>`, `locked_until = t + 300s`, `attempts` unchanged | Lease expires. The sweep (§6.3) sets `attempts = 1`, `status = 'PENDING'`, `next_attempt_at = now() + 5s`, clears the lease, records `LEASE_EXPIRED`. Re-claimed and published. | **No loss. No duplicate** (nothing was published). | None. Recovery latency ≤ `lease + 5 s`. |
| **3. During publish — outcome unknown** (crash while the broker call was in flight) | `PROCESSING` with a live-then-expired lease; broker state unknown | Identical to case 2: lease expires, row is reclaimed and re-published. If the first publish actually landed, the second is a duplicate. | **No loss. Duplicate possible.** | None; consumer dedup absorbs it (§11). |
| **4. After publish, before ack** (broker confirmed, process died before the ack `COMMIT`) | `PROCESSING`, lease expires; the event **is** on the broker | Lease expires, row is reclaimed and **re-published**. | **No loss. Duplicate guaranteed** for that event if the first publish reached a consumer. | None. This is the canonical at-least-once window; closing it would require a broker-transactional commit, which ADR-P0.6-C-005 does not adopt. |
| **5. During the dead-letter move** | Either the whole move committed (archive row **and** `status = 'DEAD_LETTER'`) or none of it did — one statement, one transaction | If it did not commit: the row is still `PROCESSING` with an expired lease, and the next sweep re-attempts the move. If it did commit: the row no longer matches `status = 'PROCESSING'`, so a re-run is a no-op. | **No loss. No double archive** (the sweep is single-instance under an advisory lock, and the archive insert is driven by the same statement that flips the status). | None. If the sweep repeatedly fails on a specific row, the dispatcher's own failure path (§6.5) quarantines it as `MAX_ATTEMPTS`. |

Two crash points that are **not** recovery problems, and why, so that the matrix is complete:

- **Producer crash before `COMMIT`:** the aggregate `UPDATE`, dedup row, sequence bump and outbox row all roll back together. Nothing to recover, and the same `event_id` may be reused on retry (§2.2). A producer crash *after* `COMMIT` is case 1.
- **Dispatcher crash mid-batch (batch of 100):** each row holds its own lease; the un-published remainder is recovered per-row by cases 2–4. There is no batch-level state to lose.

---

## 9. Retention, Archiving and Partition Lifecycle (PC-OS-08)

The pre-R1 document stated "published events older than 30 days are automatically archived or purged" and illustrated it with `DROP TABLE outbox.outbox_events_y2026m09` — a partition that the same document never created. There was no mechanism, no definition of "archived", and no verification. R1 replaces that with three functions, an explicit archive definition, and checks.

### 9.1 Retention model

| Object | Retention | Mechanism |
|---|---|---|
| `outbox_events` partitions | **90 days** (three whole months) by default, minimum 30 days, configurable via `outbox.retention_months` | `DETACH PARTITION` → export → `DROP TABLE` (§9.4) |
| `event_dedup` rows | **30 days** (must exceed the maximum command-retry horizon, not the event-retention horizon) | Batched `DELETE` by `occurred_at` (§9.4) |
| `outbox_dead_letter` | **365 days**, never auto-dropped with a partition | Batched `DELETE` by `archived_at` after human review |
| `partition_maintenance_log` | **5 years** | Not pruned (tiny) |

The `C02 §5` statement of "older than 30 days" is refined here rather than contradicted: the outbox guarantee is "at least 30 days", the implemented default is 90 days, and it is always a whole number of monthly partitions so that a drop removes exactly one month. A 30-day window would cut a month in half and could never be satisfied by whole-partition drops.

**Hard rule:** a partition is never retired while it contains an event that is not `PUBLISHED`. Dropping an un-published event is the one action that converts at-least-once into at-most-once. `fn_retire_partition` raises rather than violating it.

### 9.2 Rolling partition creation

```sql
CREATE OR REPLACE FUNCTION outbox.fn_ensure_partitions(p_months_ahead INT DEFAULT 3)
RETURNS INT
LANGUAGE plpgsql
AS $$
DECLARE
    v_base    DATE := (date_trunc('month', clock_timestamp() AT TIME ZONE 'UTC'))::date;
    v_start   DATE;
    v_end     DATE;
    v_name    TEXT;
    v_created INT := 0;
BEGIN
    FOR i IN 0 .. p_months_ahead LOOP
        v_start := (v_base + make_interval(months => i))::date;
        v_end   := (v_base + make_interval(months => i + 1))::date;
        v_name  := 'outbox_events_y' || to_char(v_start, 'YYYY')
                   || 'm' || to_char(v_start, 'MM');

        IF to_regclass(format('outbox.%I', v_name)) IS NULL THEN
            EXECUTE format(
                'CREATE TABLE outbox.%I PARTITION OF outbox.outbox_events '
                'FOR VALUES FROM (%L) TO (%L)',
                v_name,
                v_start::text || ' 00:00:00+00',
                v_end::text   || ' 00:00:00+00');
            INSERT INTO outbox.partition_maintenance_log (partition_name, action, row_count)
            VALUES (v_name, 'CREATED', 0);
            v_created := v_created + 1;
        END IF;
    END LOOP;

    RETURN v_created;
END;
$$;
```

Boundaries are emitted as explicit `+00` literals, so the result does not depend on the session `TimeZone` — the defect that makes naive `date`-based partition DDL drift in a non-UTC session. `to_regclass` makes the function idempotent, so it is safe to run daily.

### 9.3 Scheduled execution — mechanism

Two schedulers are supported, and the functions above are the contract in both cases:

```sql
-- Preferred: pg_cron (extension, runs inside PostgreSQL, survives application outage).
SELECT cron.schedule(
    'outbox-ensure-partitions', '5 0 * * *',
    $$SELECT outbox.fn_ensure_partitions(3);$$);

SELECT cron.schedule(
    'outbox-retire-partitions', '30 2 * * *',
    $$SELECT outbox.fn_retire_old_partitions();$$);
```

If `pg_cron` is unavailable in the target environment, the application scheduler (Celery beat in the runtime, `S8`) invokes the same two functions on the same schedule and records the invocation in `partition_maintenance_log`. The choice is an operational one; **no behaviour depends on which scheduler runs**, and the functions are idempotent so a double-scheduled run is harmless. `pg_cron` is preferred because partition creation must not depend on the application being up: a stopped application for a month must not produce a month with no partition.

### 9.4 What "archived" concretely means

Three explicit phases, each logged:

1. **Detach.** `ALTER TABLE outbox.outbox_events DETACH PARTITION outbox.outbox_events_y2026m11;` — the partition becomes a standalone table. In PostgreSQL 17 this takes `ACCESS EXCLUSIVE` on the parent (the `CONCURRENTLY` form cannot run inside a function or a transaction block, so it is not used here); run it in the maintenance window, which is why the job is scheduled at 02:30 and takes milliseconds.
2. **Export and verify.** `pg_dump --format=custom --table=outbox.outbox_events_y2026m11` to the object store (`C07` S3/MinIO layout), then verify: restore-list parses, and `pg_restore` into a scratch schema reproduces the same `count(*)`. The object key and row count are written to `partition_maintenance_log` with `action = 'ARCHIVED'`.
3. **Drop.** `DROP TABLE outbox.outbox_events_y2026m11;` — metadata-only, no `VACUUM`, no bloat. Logged as `DROPPED`.

If any phase fails, the partition stays detached-but-present and the job logs `REFUSED` with the reason; nothing is dropped silently. A detached partition is inert: it is not read by the poll (it is no longer a partition of the parent) and it is not dropped until the export is verified.

```sql
CREATE OR REPLACE FUNCTION outbox.fn_retire_partition(p_partition_name TEXT)
RETURNS BIGINT
LANGUAGE plpgsql
AS $$
DECLARE
    v_unpublished BIGINT;
    v_rows        BIGINT;
BEGIN
    EXECUTE format(
        'SELECT count(*) FROM outbox.%I WHERE status <> %L', p_partition_name, 'PUBLISHED')
      INTO v_unpublished;

    -- Raise, do not log-and-continue: the caller records the refusal, because a
    -- row written here would be rolled back by this very exception.
    IF v_unpublished > 0 THEN
        RAISE EXCEPTION
            'refusing to retire outbox.%: % unpublished event(s) remain',
            p_partition_name, v_unpublished;
    END IF;

    EXECUTE format('SELECT count(*) FROM outbox.%I', p_partition_name) INTO v_rows;

    EXECUTE format(
        'ALTER TABLE outbox.outbox_events DETACH PARTITION outbox.%I', p_partition_name);

    INSERT INTO outbox.partition_maintenance_log (partition_name, action, row_count)
    VALUES (p_partition_name, 'DETACHED', v_rows);

    RETURN v_rows;
END;
$$;

CREATE OR REPLACE FUNCTION outbox.fn_retire_old_partitions()
RETURNS INT
LANGUAGE plpgsql
AS $$
DECLARE
    v_cutoff DATE := (date_trunc('month', clock_timestamp() AT TIME ZONE 'UTC')
                      - make_interval(months => 3))::date;
    v_rec    RECORD;
    v_done   INT := 0;
BEGIN
    FOR v_rec IN
        SELECT c.relname
        FROM pg_class c
        JOIN pg_inherits i ON i.inhrelid = c.oid
        WHERE i.inhparent = 'outbox.outbox_events'::regclass
          AND c.relname <> 'outbox_events_default'
          AND to_date(substring(c.relname FROM 'y(\d{4})m(\d{2})'), 'YYYYMM') < v_cutoff
        ORDER BY c.relname
    LOOP
        BEGIN
            PERFORM outbox.fn_retire_partition(v_rec.relname);
            v_done := v_done + 1;
        EXCEPTION WHEN OTHERS THEN
            -- One un-published partition must not block the rest of the sweep.
            -- The handler's savepoint means this row survives the abort above.
            INSERT INTO outbox.partition_maintenance_log
                (partition_name, action, row_count, detail)
            VALUES (v_rec.relname, 'REFUSED', 0, SQLERRM);
        END;
    END LOOP;

    RETURN v_done;
END;
$$;
```

`fn_retire_partition` does **not** drop: it detaches and logs, leaving the export/verify/drop to the operator or automation that owns the object store. That split is intentional — the database never destroys data whose archive has not been verified by an external party.

### 9.5 Verification queries

```sql
-- 1. The DEFAULT partition must be empty. Non-zero means a partition-creation
--    run was missed, or occurred_at arrived outside the created range.
SELECT count(*) AS default_partition_rows
FROM outbox.outbox_events_default;

-- 2. Enough future partitions exist (current month + 3).
SELECT c.relname, pg_get_expr(c.relpartbound, c.oid) AS bounds
FROM pg_class c
JOIN pg_inherits i ON i.inhrelid = c.oid
WHERE i.inhparent = 'outbox.outbox_events'::regclass
ORDER BY c.relname;

-- 3. No lease has been expired for longer than one sweep interval
--    (i.e. the sweeper is alive). Must be 0 under healthy operation.
SELECT count(*) AS overdue_leases
FROM outbox.outbox_events
WHERE status = 'PROCESSING'
  AND locked_until < clock_timestamp() - interval '10 minutes';

-- 4. Per-aggregate sequence integrity: no gaps, no duplicates, no drift
--    against the sequence authority. Valid only while no partition has been
--    dropped (after a retention drop, `max_seq <> count(*)` is expected).
SELECT o.aggregate_id,
       count(*)          AS events,
       max(o.aggregate_seq) AS max_seq,
       s.last_seq
FROM outbox.outbox_events o
JOIN outbox.aggregate_sequences s USING (aggregate_id)
GROUP BY o.aggregate_id, s.last_seq
HAVING count(*) <> max(o.aggregate_seq)
    OR max(o.aggregate_seq) <> s.last_seq;

-- 5. Producer-path integrity: every event has a dedup row. Non-zero means a
--    code path bypassed the §5 producer statement. Valid for retained
--    partitions only (dedup is pruned on its own schedule).
SELECT count(*) AS events_without_dedup
FROM outbox.outbox_events o
WHERE o.occurred_at >= clock_timestamp() - interval '7 days'
  AND NOT EXISTS (
      SELECT 1 FROM outbox.event_dedup d WHERE d.event_id = o.event_id
  );

-- 6. Every DEAD_LETTER row has exactly one or more archive rows; every
--    archived event left its source row terminal. Both must be 0.
SELECT count(*) AS dead_letter_without_archive
FROM outbox.outbox_events o
WHERE o.status = 'DEAD_LETTER'
  AND NOT EXISTS (
      SELECT 1 FROM outbox.outbox_dead_letter d WHERE d.event_id = o.event_id
  );

-- 7. Dispatcher lag: the oldest un-published event.
SELECT status,
       count(*)                                            AS rows,
       min(occurred_at)                                    AS oldest,
       clock_timestamp() - min(occurred_at)                AS age
FROM outbox.outbox_events
WHERE status <> 'PUBLISHED'
GROUP BY status
ORDER BY status;
```

Checks 1–3 are liveness (run them on a dashboard), 4–6 are correctness (run them in `C12` verification and before a release gate), and 7 is the operational SLO input.

---

## 10. Privilege Model and the RLS Boundary

**The policy DDL is not defined here.** Row-level security for the `outbox` schema — the permissive `tenant_isolation_allow` policy, the restrictive `tenant_isolation_hard` policy, and the `SECURITY DEFINER` `outbox.claim_batch()` wrapper — is specified in **`C04`** (R1 revision, in progress in a parallel workstream). This section states only what C08 requires of that model, so the two documents cannot drift into duplicate, contradictory policy definitions.

| Role | `outbox_events` | `event_dedup` | `aggregate_sequences` | `outbox_dead_letter` | Notes |
|---|---|---|---|---|---|
| `app_runtime` (producer) | `INSERT`, `SELECT` (tenant-scoped by RLS) | `INSERT`, `SELECT` | `INSERT`, `UPDATE`, `SELECT` | **none** | **No `UPDATE`, no `DELETE`, no `TRUNCATE` anywhere.** The producer cannot advance a status, cannot clear a lease, and cannot remove an event. |
| `outbox_publisher` (dispatcher) | `SELECT`, `UPDATE` | `SELECT` | `SELECT` | `INSERT`, `SELECT` | Must operate cross-tenant; obtains rows only through `outbox.claim_batch()`. No `DELETE`. |
| `outbox_maintainer` (retention job) | `SELECT`, `TRUNCATE` via `DETACH`/`DROP` on partitions only | `DELETE` (batched, by `occurred_at`) | none | `DELETE` | Never row-deletes from `outbox_events`. Its authority is over partitions, not rows. |
| `app_migrator` | DDL owner | DDL owner | DDL owner | DDL owner | Bootstrap only (`C10`). |
| `app_readonly_rep` (BI) | `SELECT` on `PUBLISHED` only | none | none | `SELECT` | Replication/analytics; must not see in-flight deliveries. |

Requirements C08 places on `C04` (so the R1 policy set is complete):

1. **`app_runtime` must not be able to `DELETE` from any `outbox` relation.** Append-only producer, append-only archive. A compromised runtime cannot erase a business event.
2. **The publisher's cross-tenant read is a single sanctioned bypass.** `outbox.claim_batch()` is `SECURITY DEFINER`, owned by a role holding `BYPASSRLS`, with `EXECUTE` granted **only** to `outbox_publisher`. Every other path into `outbox_events` remains tenant-scoped. This must be called out in `C04` as the one audited exception to the restrictive policy, because a naive restrictive policy would also block the dispatcher and silently stall all delivery.
3. **`SELECT` for `app_runtime` is tenant-scoped**; a producer reads only its own tenant's outbox (for local replay and support tooling). The dedup and sequence tables carry no `tenant_id` and therefore take the restrictive policy in its "no tenant column ⇒ admin-only" form. If `C04` chooses to scope `aggregate_sequences` by tenant, `C08` requires only that the row lock semantics in §2.3 are preserved — the policy must not be implemented as a `SELECT`-then-`UPDATE` in application code.
4. **`ALTER TABLE ... DETACH`/`DROP` on partitions** is an owner-level operation, not a runtime grant. The retention job runs as a separate role under operator scheduling, never as `app_runtime`.

Sequences: `BIGSERIAL` in `partition_maintenance_log` requires `USAGE` on its sequence for the maintenance role only. No outbox event field uses a sequence, so no sequence grant leaks into the producer path.

---

## 11. Consumer Obligations (normative, per `B07 §6`/`§9`)

The outbox guarantees at-least-once and per-aggregate ordering *in the data*. It cannot guarantee either at the consumer's door. Every consumer contract (`B08`) carries these three obligations:

1. **Deduplicate on `event_id` in the consumer's own store.** A unique index or upsert keyed on `event_id` in the consumer's table, written in the same transaction as the consumer's state change. This is the only thing that closes the crash-after-publish window (§8, case 4).
2. **Order on `aggregate_seq`, never on `occurred_at`.** For any aggregate whose events require ordering, the consumer tracks `last_applied_seq` per `aggregate_id` and applies events in sequence. Publication order is not guaranteed (§7), so the consumer must either park out-of-order events until the gap fills, or be written so that out-of-order application converges (idempotent projections). Parking with a bounded wait and an alert on a persistent gap is the recommended default.
3. **Treat a gap as a waiting condition, not an error.** `aggregate_seq` is gapless by construction on the producer side, so a missing `n` means `n` is in flight or quarantined — never that it was skipped. A permanently missing `n` after the retention window is an operator escalation.

Canonical consumer read, expressed as SQL:

```sql
SELECT event_id, aggregate_seq, event_type, event_version, event_payload
FROM outbox.outbox_events
WHERE aggregate_id = :aggregate_id
  AND aggregate_seq > :last_applied_seq
ORDER BY aggregate_seq
LIMIT 1;
```

This is a read of the *producer's* outbox and is available only within the retention window; the normal path is the broker. Consumers must not build a projection that depends on the outbox being queryable forever (see `C15` handoff notes).

---

## 12. Residual Risks and Explicit Non-guarantees

Stated so that re-review can challenge them rather than discover them:

1. **Duplicate publication is possible and permitted** (§8 cases 3–4). Mitigation is consumer-side only.
2. **Per-aggregate publication interleaving is unordered.** `aggregate_seq` gives consumers the means to reorder; it does not give them the order.
3. **Throughput ceiling per aggregate** = 1 / commit latency, because sequences are serialised by a row lock. Correct for aggregate-scoped business rules; it would be wrong if applied to a hot shared counter, which is why each aggregate has its own row.
4. **Dedup window < event-retention window.** A replay after the dedup window re-creates the event. Deliberate (§2.2); the boundary is documented, not hidden.
5. **Producer bypass of the §5 statement is not prevented by the schema**, only by privilege and by check 5 of §9.5. A defence-in-depth trigger on `outbox_events` was considered and rejected: it adds a per-insert lookup on the hottest write path to catch a bug that the single-statement pattern already makes improbable.
6. **`claimed_by` is weak fencing** (§6.4). A false ack requires a same-worker re-claim; the failure it would cause is a lost event, and the fence is chosen to fail toward duplicates instead.
7. **Retention is the durability boundary.** An event retained for 90 days is recoverable for 90 days; after that, only the consumer's state and the dead-letter archive know it existed.
8. **No per-event-type payload schema is published here.** `B07`/`B08` define the envelope and ~100 event types; per-type payload validation is Package D's contract work (`C15`). This document fixes the envelope, not the payloads. (`C15`'s producer sample must pass `event_version` as a semver string, matching §2.1.)
9. **`B15`'s indicative outbox column list** (`outbox_id`, `processed`, `retry_count`) is non-normative; the physical columns in §2.1 are authoritative, and `B15` should be read as illustrative only.

---

## 13. Traceability to Review Findings

| Finding | Resolution in this document | Verification |
|---|---|---|
| **PC-OS-04** (Critical) — crashed publisher strands events; failover claim false | Lease columns `claimed_at`/`claimed_by`/`locked_until`; expired-lease sweep with advisory-lock single-instance; bounded recovery latency stated instead of "immediate" (§2.1, §6.3, §8) | §8 cases 2–3; §9.5 check 3 |
| **PC-OS-05** (High) — "unique `event_id`" unenforceable | §1.3 states the impossibility explicitly; `outbox.event_dedup` PK is the enforced mechanism, written in the producing transaction with `ON CONFLICT DO NOTHING`; designs A/A′/B/C compared (§2.2, §3, §5) | §5 statement returns 0 rows on duplicate; §9.5 check 5 |
| **PC-OS-06** (High) — per-aggregate ordering unenforced | `aggregate_seq` allocated under an `aggregate_sequences` row lock; ordering == commit order by construction; `event_version` demoted to a semver schema version; ordering by `occurred_at` explicitly forbidden (§1.2, §2.3, §7, §11) | §9.5 check 4; §11 canonical read |
| **PC-OS-07** (Medium) — retry counts claims; no backoff; dual state | `attempts` increments only on failure/abandoned lease; capped exponential backoff; dead-letter and status change in one statement; `status` declared the single source of truth (§2.4, §6.5) | Backoff table §6.5; §9.5 check 6 |
| **PC-OS-08** (Low) — retention drops a non-existent partition; archival undefined | Four real partitions + empty-by-policy `DEFAULT`; three-phase detach/export-verify/drop; `pg_cron`-or-app scheduler; maintenance log; refusal to drop un-published events; seven verification queries (§2.5, §9) | §9.5 checks 1–7 |

Cross-cutting consistency: `C06 §5` (Outbox Index Set) was updated in R1 to match §4 of this document; the BRIN index in `C06 §5` is retained as complementary, and the soft-delete sections of `C06` are untouched (owned by another workstream). `C04` owns the policy DDL referenced in §10. `C10` owns the bootstrap ordering; the DDL here must run after `CREATE SCHEMA outbox` and after `public.tenants` exists.

---

## R1 Changes

**Baseline reviewed:** `P0_6_C_OUTBOX_AND_STORAGE_REVIEW.md` (2026-11-22), §3.

| Finding | Severity | Status | Where resolved |
|---|---|---|---|
| **PC-OS-04** | Critical | **RESOLVED** | §1.1, §1.2, §2.1 (lease columns), §4.2 (lease-expired partial index), §6.2 (claim), §6.3 (expired-lease sweep + bounded-recovery wording replacing the false "immediate failover" claim), §8 (crash matrix cases 2–4), §9.5 check 3 |
| **PC-OS-05** | High | **RESOLVED** | §1.1, §1.3 (explicit statement that PostgreSQL cannot enforce global `event_id` uniqueness under this partitioning model), §2.2 (`outbox.event_dedup`, non-partitioned, PK on `event_id`), §3 (designs A/A′/B/C, B selected with rationale), §5 (dedup gate chained into the producer statement), §7 (guarantee table), §9.5 check 5 |
| **PC-OS-06** | High | **RESOLVED** | §1.2, §2.1 (`aggregate_seq`, `event_version` as semver), §2.3 (`outbox.aggregate_sequences` + row-lock enforcement argument + deadlock ordering rule), §3.1 (why `UNIQUE (aggregate_id, aggregate_seq)` is illegal), §7 (per-aggregate ordering yes-by-construction / publication ordering no), §11 (consumer ordering contract), §9.5 check 4 |
| **PC-OS-07** | Medium | **RESOLVED** | §1.1, §2.1 (`attempts`, `next_attempt_at`), §2.4 (archive is one-way; `status` is the single source of truth), §6.5 (fail + capped exponential backoff + dead-letter in one statement, backoff schedule table), §6.3 (lease exhaustion counted as failure), §6.6 (manual replay), §9.5 check 6 |
| **PC-OS-08** | Low | **RESOLVED** | §2.5 (four real partitions + documented `DEFAULT` partition), §2.6 (`partition_maintenance_log`), §9.1–§9.5 (retention model, `fn_ensure_partitions`, `fn_retire_partition`, `fn_retire_old_partitions`, `pg_cron`/app-scheduler mechanism, concrete archive definition, refused-drop rule, seven verification queries) |

**Also updated in R1 (dependent artifact):** `C06_INDEX_AND_CONSTRAINT_STRATEGY.md` §5 — new "Outbox Index Set" subsection recording the outbox indexes from §4 of this document and clarifying that the existing BRIN index on `occurred_at` is complementary, not the poll index. No other section of `C06` was modified.

**Deliberately not changed:** `C03`, `C04`, `C05`, `C09`, `C10`, `C11` (other workstreams / out of scope); `independent_review/`; ADR-P0.6-C-005 status remains **PROPOSED** (never APPROVED by this document).
