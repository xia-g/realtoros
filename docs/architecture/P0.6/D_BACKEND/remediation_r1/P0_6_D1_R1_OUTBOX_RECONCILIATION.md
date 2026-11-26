# P0.6-D1-R1 OUTBOX RECONCILIATION
## Global Event Identity, Aggregate Sequences & Publisher Reliability

**Role:** Hermes — Chief Architect / Backend Architecture Lead  
**Package:** `pkg-backend-002` (Backend Architecture P0.6-D)  
**Remediation Phase:** P0.6-D1-R1  
**Baseline Git Commit:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Target Specifications:** `C08_TRANSACTIONAL_OUTBOX_ARCHITECTURE.md` §1–7, `C10 §11`, `C15 §6–7`  
**Findings Resolved:** `D1-HIGH-03`, `D1-MED-02`, `D1-LOW-02`  
**Date:** 2026-11-22

---

## 1. Global Event Identity & Partitioned Primary Key (D1-HIGH-03)

In early D08 drafts, `outbox.outbox_events` was assumed to enforce global uniqueness on `event_id` via a primary key. However, because `outbox.outbox_events` is range-partitioned monthly by `occurred_at`, PostgreSQL requires the partition key to be part of the primary key:

```sql
CONSTRAINT pk_outbox_events PRIMARY KEY (occurred_at, event_id)
```

A unique constraint on a partitioned table alone **cannot guarantee uniqueness across different partitions**.

### 1.1 The Dedicated Global Deduplication Table
Package C C08 §2.2 specifies an unpartitioned side-table dedicated to enforcing global uniqueness across all time horizons:

```sql
CREATE TABLE outbox.event_dedup (
    event_id    uuid        PRIMARY KEY,
    occurred_at timestamptz NOT NULL,
    inserted_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
```

### 1.2 Strict Per-Aggregate Ordering Authority (`outbox.aggregate_sequences`)
To ensure that events emitted by an aggregate root are monotonically and consecutively sequenced without gaps or race conditions:

```sql
CREATE TABLE outbox.aggregate_sequences (
    aggregate_type text   NOT NULL,
    aggregate_id   uuid   NOT NULL,
    current_seq    bigint NOT NULL DEFAULT 0,
    PRIMARY KEY (aggregate_type, aggregate_id)
);
```

---

## 2. Reconciled UnitOfWork Producer Staging (D1-HIGH-03)

When an Application Service commits a transaction, the following operations occur atomically within the single primary SQL transaction:

1. **State Mutation:** Business aggregate row updated in `app.*`.
2. **Global Identity Enforced:** Insert into `outbox.event_dedup (event_id, occurred_at)`.
   - If `event_id` already exists across ANY partition, PostgreSQL raises `23505 unique_violation`.
3. **Aggregate Sequence Allocated:**
   ```sql
   INSERT INTO outbox.aggregate_sequences (aggregate_type, aggregate_id, current_seq)
   VALUES (:aggregate_type, :aggregate_id, 1)
   ON CONFLICT (aggregate_type, aggregate_id)
   DO UPDATE SET current_seq = outbox.aggregate_sequences.current_seq + 1
   RETURNING current_seq;
   ```
4. **Outbox Record Inserted:** Insert into `outbox.outbox_events` with the allocated `aggregate_seq`, `status = 'PENDING'`, and `attempts = 0`.
5. **Atomic Commit:** Single `COMMIT` flushes state change and event atomically.

---

## 3. Publisher Daemon Retry & Exponential Backoff (D1-LOW-02)

The Outbox Publisher daemon runs under database role `outbox_publisher` (tenant-free):
1. **Batch Claiming:** Invokes `outbox.claim_batch(batch_size => 50, lease_seconds => 30)` using `FOR UPDATE SKIP LOCKED`.
2. **Exponential Backoff Formula (C08 §6.5):**
   When an event delivery attempt fails, `attempts` (failed counter) is incremented and `next_attempt_at` is calculated:
   $$\text{delay} = \min\left(300.0, 1.0 \times 2^{\text{failed\_attempts}}\right) \pm \text{uniform}(0, 0.5 \times \text{delay})$$
   - Attempt 1: ~2 seconds
   - Attempt 2: ~4 seconds
   - Attempt 3: ~8 seconds
   - Attempt 4: ~16 seconds
   - Attempt 5: Transition to Dead-Letter
3. **Dead-Letter Archival:** When `attempts >= 5`, the event is transitioned to status `'DEAD_LETTER'` and moved to `outbox.dead_letter_events`. Reprocessing requires explicit human operator triage.

---

## 4. Consumer Deduplication & Saga Ordering (D1-MED-02)

To close the at-least-once loop at the subscriber end:
1. **Consumer Dedup Store:** Subscribers check `app.consumer_dedup_log (consumer_name, event_id)` within their local transaction (`ON CONFLICT DO NOTHING`).
2. **Sequential Ordering:** Subscribers verify that `aggregate_seq == expected_seq`. If an out-of-order event arrives, it is deferred to prevent state corruption.
