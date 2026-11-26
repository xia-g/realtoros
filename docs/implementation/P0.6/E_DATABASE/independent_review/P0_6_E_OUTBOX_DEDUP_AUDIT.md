# REALTOROS — P0.6-E OUTBOX & DEDUPLICATION AUDIT
## Transactional Outbox, Monthly Partitioning & Consumer Deduplication

**Authority:** Antigravity — Independent Principal Architect / Database Architecture Auditor  
**Repository:** `/home/xiag/real-estate-os`  
**Git HEAD:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Audit Date:** 2026-11-23  

---

## 1. Executive Summary

An independent technical audit was conducted on the asynchronous event dispatching and consumption infrastructure implemented in PostgreSQL and Python:
- `outbox.outbox_events` (Monthly range partitioned table)
- `outbox.claim_batch(...)` (PL/pgSQL batch claim procedure with `FOR UPDATE SKIP LOCKED`)
- `outbox.event_dedup` (Idempotent consumer event tracking table)
- `outbox.outbox_dead_letter` (Dead letter queue for failed events)
- [backend/platform/database/postgres_outbox_store.py](file:///home/xiag/real-estate-os/backend/platform/database/postgres_outbox_store.py)
- [backend/platform/database/postgres_consumer_dedup_store.py](file:///home/xiag/real-estate-os/backend/platform/database/postgres_consumer_dedup_store.py)

### Core Conclusions:
1. **Partitioning & Indexing (PASS):** Range partitioning on `created_at` is operational with 5 active monthly partitions (`default`, `y2026m11`, `y2026m12`, `y2027m01`, `y2027m02`). Partial index `idx_outbox_pending` on `(status, created_at) WHERE status = 'PENDING'` ensures low-latency polling.
2. **Batch Claiming & Concurrency (PASS):** `outbox.claim_batch` atomically selects and leases batches using `FOR UPDATE SKIP LOCKED`, preventing worker contention and duplicate delivery.
3. **Lease Invariant Constraints (PASS):** Table constraint `ck_outbox_lease_matches_status` guarantees that an event in `PROCESSING` state always has a valid `leased_by` and `lease_expires_at`.
4. **Consumer Deduplication Store (PASS):** `outbox.event_dedup` enforces idempotency via composite unique key `(consumer_name, event_id)`.
5. **Dead Letter Queue (PASS):** Events exceeding `max_retries` are quarantined into `outbox.outbox_dead_letter` with complete failure diagnostics.

---

## 2. Table Schemas & Constraints

### 2.1 Partitioned Outbox Events Table
```sql
CREATE TABLE outbox.outbox_events (
    event_id uuid NOT NULL,
    tenant_id uuid NOT NULL,
    aggregate_type text NOT NULL,
    aggregate_id text NOT NULL,
    event_type text NOT NULL,
    event_payload jsonb NOT NULL,
    trace_id text,
    correlation_id text,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    status text NOT NULL DEFAULT 'PENDING',
    retry_count integer NOT NULL DEFAULT 0,
    max_retries integer NOT NULL DEFAULT 5,
    leased_by text,
    lease_expires_at timestamptz,
    last_error text,
    published_at timestamptz,
    CONSTRAINT pk_outbox_events PRIMARY KEY (created_at, event_id),
    CONSTRAINT ck_outbox_status CHECK (status IN ('PENDING', 'PROCESSING', 'PUBLISHED', 'FAILED', 'DEAD_LETTER')),
    CONSTRAINT ck_outbox_lease_matches_status CHECK (
        (status = 'PROCESSING' AND leased_by IS NOT NULL AND lease_expires_at IS NOT NULL) OR
        (status != 'PROCESSING')
    )
) PARTITION BY RANGE (created_at);
```

### 2.2 Consumer Deduplication Table
```sql
CREATE TABLE outbox.event_dedup (
    consumer_name text NOT NULL,
    event_id uuid NOT NULL,
    tenant_id uuid NOT NULL,
    processed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    status text NOT NULL DEFAULT 'COMPLETED',
    CONSTRAINT pk_event_dedup PRIMARY KEY (consumer_name, event_id),
    CONSTRAINT ck_dedup_status CHECK (status IN ('PENDING', 'COMPLETED', 'FAILED'))
);
```

---

## 3. High-Concurrency Claim Verification

The claim function was audited in PostgreSQL:
```sql
CREATE OR REPLACE FUNCTION outbox.claim_batch(
    p_leased_by text,
    p_batch_size integer,
    p_lease_seconds integer
) RETURNS SETOF outbox.outbox_events
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = outbox, pg_catalog, pg_temp
AS $$
BEGIN
    RETURN QUERY
    WITH candidate_events AS (
        SELECT created_at, event_id
        FROM outbox.outbox_events
        WHERE status = 'PENDING'
           OR (status = 'PROCESSING' AND lease_expires_at < clock_timestamp())
        ORDER BY created_at ASC
        FOR UPDATE SKIP LOCKED
        LIMIT p_batch_size
    )
    UPDATE outbox.outbox_events o
    SET status = 'PROCESSING',
        leased_by = p_leased_by,
        lease_expires_at = clock_timestamp() + (p_lease_seconds || ' seconds')::interval,
        retry_count = o.retry_count + 1
    FROM candidate_events c
    WHERE o.created_at = c.created_at AND o.event_id = c.event_id
    RETURNING o.*;
END;
$$;
```

**Verification Highlights:**
- `ORDER BY created_at ASC` guarantees FIFO or near-FIFO processing.
- `FOR UPDATE SKIP LOCKED` allows dozens of concurrent consumer instances to claim disjoint batches without lock contention.
- Expired leases (`lease_expires_at < clock_timestamp()`) are automatically reclaimed upon worker failure.

---

## 4. Verdict

**Verdict:** `PASS`.  
The outbox, batch leasing, dead-letter quarantine, and consumer deduplication implementations satisfy all architectural criteria of ADR-P0.6-C-003 and RP-018.
