# REALTOROS — Phase P0.6-E Outbox and Audit Verification Report
## Verification of Transactional Outbox, Publisher Daemon, DLQ, Audit Immutability & Consumer Dedup

**Task ID:** `p0-6-e-full-implementation`  
**Package:** `pkg-database-002`  
**Target Database:** PostgreSQL 17.10 (`127.0.0.1:5432/realtoros`)  
**Date:** 2026-11-23  

---

## 1. Transactional Outbox & Non-Blocking Claiming

### 1.1 Outbox Partitioning & Storage
- `outbox.outbox_events` is range partitioned monthly on `occurred_at`.
- Initial partitions:
  - `outbox_events_default`
  - `outbox_events_y2026m11`
  - `outbox_events_y2026m12`
  - `outbox_events_y2027m01`
  - `outbox_events_y2027m02`
- Monotonic sequence numbers are generated per aggregate via `outbox.aggregate_sequences`.

### 1.2 Non-Blocking Batch Claiming (`outbox.claim_batch`)
- Implemented as PostgreSQL stored procedure `outbox.claim_batch(p_batch_size, p_lease_seconds)`.
- Uses `FOR UPDATE SKIP LOCKED` on `outbox.outbox_events` to allow concurrent dispatcher workers without locking contention.
- Transitions claimed rows to `status = 'PROCESSING'`, setting `claimed_by`, `claimed_at`, and `locked_until`.
- Constraint `ck_outbox_lease_matches_status` strictly guarantees that lease metadata exists if and only if status is `PROCESSING`.

### 1.3 Retry Backoff & Poison Pill Quarantine (DLQ)
- `PostgresOutboxPublisher` (`backend/platform/database/postgres_publisher.py`):
  - On temporary failure: calculates truncated exponential backoff with full jitter and schedules `next_attempt_at`.
  - On reaching `MAX_ATTEMPTS = 5`: transitions status to `'DEAD_LETTER'`, clears lease fields, and atomically records poison pill event into `outbox.outbox_dead_letter` with reason `'MAX_ATTEMPTS'`.

---

## 2. 4-Layer Audit Immutability

### 2.1 4 Defense Layers
1. **Layer 1 (Row-Level Security):**
   - `audit_append_allow` permits `INSERT` only.
   - `audit_read_allow` permits `SELECT` only.
   - Zero permissive policies exist for `UPDATE` or `DELETE`.
2. **Layer 2 (Tamper Trigger):**
   - Trigger `trg_audit_tamper_proof` with function `audit.fn_prevent_audit_tampering()` unconditionally raises error 42501 on any UPDATE or DELETE.
3. **Layer 3 (Automatic Mutation Capture):**
   - Trigger `app.fn_audit_entity_changes()` attached to domain tables automatically captures OLD and NEW jsonb images, actor type, actor user ID, or service attribution.
4. **Layer 4 (Partitioning):**
   - Range partitioned quarterly on `recorded_at` (`audit_records_default`, `audit_records_y2026q4`, `audit_records_y2027q1`).

---

## 3. Persistent Consumer Deduplication Store

- Backed by `app.consumer_dedup_log`.
- Composite primary key: `(tenant_id, consumer_name, event_id)`.
- `PostgresConsumerDedupStore` (`backend/platform/database/postgres_dedup.py`):
  - `is_processed(consumer_name, event_id)` -> bool
  - `record_processed(consumer_name, event_id, event_type)` -> atomic reservation (`ON CONFLICT DO NOTHING`) returning True on first arrival, False on duplicate.
  - Multi-consumer independence: separate consumers independently record same event.
  - Retention pruning: `prune_older_than(days=90)` cleans logs past 90 days.

---

## 4. Verification Test Evidence

Verified by automated pytest test suites:
- `tests/integration/database/test_outbox_publisher.py`:
  - `test_outbox_claim_batch_skip_locked`: PASSED
  - `test_outbox_retry_and_dead_letter_quarantine`: PASSED
- `tests/integration/database/test_audit_immutability.py`:
  - `test_audit_records_automatically_generated`: PASSED
  - `test_audit_record_immutability_enforced`: PASSED
- `tests/integration/database/test_consumer_deduplication.py`:
  - `test_consumer_deduplication_idempotency`: PASSED
  - `test_consumer_deduplication_isolation_across_consumers`: PASSED
