# REALTOROS — P0.6-E: Audit & Outbox Implementation Plan

**Repository:** `/home/xiag/real-estate-os`  
**Branch:** `master`  
**Git Baseline HEAD:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Status:** DRAFT / PREPARATION (Phase P0.6-E-PREP)  
**Author:** Hermes — Chief Architect & Database Implementation Architect  
**Upstream Architecture:** Package C (`C08_OUTBOX_PATTERN.md`, `C09_AUDIT_LOGGING_ARCHITECTURE.md`, `C10_BOOTSTRAP_AND_INITIALIZATION_ARCHITECTURE.md`), ADR-P0.6-C-005, ADR-P0.6-C-006

---

## 1. Executive Summary

This plan specifies the concrete implementation of the physical audit logging system and transactional outbox engine in PostgreSQL for REALTOROS. It defines the schemas, partition models, database triggers, 4-layer immutability guarantees, outbox publisher concurrency procedures, and provides a formal architectural proposal to resolve the consumer deduplication gap identified in findings F01–F04.

---

## 2. Physical Audit Logging Architecture (C09 Implementation)

### 2.1 Audit Schema & Table Design
The audit system resides strictly within the dedicated `audit` schema:
- **Parent Table:** `audit.audit_records` (declarative range partitioning on `recorded_at`).
- **Composite Primary Key:** `(recorded_at, audit_record_id)` (mandatory for PostgreSQL partition routing).
- **Physical Partitions:** Quarterly range partitions following the naming pattern:
  `audit.audit_records_yYYYY_qQ` (e.g., `audit.audit_records_y2026_q1` for `['2026-01-01', '2026-04-01')`).
- **Target Schema Columns:**
  - `audit_record_id` UUID NOT NULL DEFAULT gen_random_uuid()
  - `recorded_at` TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
  - `tenant_id` UUID NOT NULL
  - `user_id` UUID NULL
  - `actor_type` VARCHAR(32) NOT NULL
  - `service_id` VARCHAR(64) NULL
  - `schema_name` VARCHAR(63) NOT NULL
  - `table_name` VARCHAR(63) NOT NULL
  - `record_id` UUID NOT NULL
  - `operation` VARCHAR(10) NOT NULL (INSERT, UPDATE, DELETE)
  - `old_values` JSONB NULL
  - `new_values` JSONB NULL
  - `diff` JSONB NULL
  - `client_ip` INET NULL
  - `correlation_id` VARCHAR(64) NULL

### 2.2 Four-Layer Immutability Guarantee
To satisfy strict regulatory compliance (RP-009, RP-013, RP-017) and ADR-P0.6-C-006, the audit log implements a non-circumventable 4-layer immutability model:

1. **Layer 1: Granular Role Privileges (DCL)**
   - `audit_recorder` is granted `INSERT, SELECT` ONLY on `audit.audit_records` and partitions.
   - `UPDATE` and `DELETE` are explicitly REVOKED from all roles, including `PUBLIC`, `app_runtime`, and `audit_recorder`.
2. **Layer 2: Database Defensive Triggers (PL/pgSQL Guard)**
   - An immutable trigger `audit.prevent_audit_modification()` attached `BEFORE UPDATE OR DELETE` on parent and all partitions that unconditionally executes:
     `RAISE EXCEPTION 'Audit records are append-only. UPDATE and DELETE operations are strictly prohibited (RP-009, RP-017).';`
3. **Layer 3: Row-Level Security (RLS)**
   - RLS enabled and forced (`FORCE ROW LEVEL SECURITY`).
   - Restrictive policy permits `SELECT` only to authorized compliance roles, and permits `INSERT` with tenant check. No policy exists granting `UPDATE` or `DELETE`, causing all modification queries to affect 0 rows or fail.
4. **Layer 4: Separation of Duties & Administrative Roles**
   - Application connection pools connect as `app_runtime` / `audit_recorder`. Neither role has table ownership (`db_owner` or superuser). Schema modifications are restricted exclusively to `db_owner` during authorized maintenance windows.

### 2.3 Automated Partition Maintenance
- Initial bootstrap provisions quarterly partitions for the current year + next calendar year.
- A scheduled database function `audit.provision_quarterly_partitions(target_year INT)` runs idempotently to pre-create partitions 90 days before quarter boundaries.

---

## 3. Physical Transactional Outbox Engine (C08 Implementation)

### 3.1 Outbox Schema & Relational Structure
The outbox system resides strictly within the dedicated `outbox` schema:
- **Parent Table:** `outbox.outbox_events` (range partitioning on `occurred_at`).
- **Composite Primary Key:** `(occurred_at, event_id)` (mandatory for partition indexing).
- **Physical Partitions:** Monthly range partitions following the naming pattern:
  `outbox.outbox_events_yYYYYmMM` (e.g., `outbox.outbox_events_y2026m11` for `['2026-11-01', '2026-12-01')`).
- **Supporting Tables:**
  1. `outbox.event_dedup`: deduplication store for outbound publication idempotency `(tenant_id, event_id)`.
  2. `outbox.aggregate_sequences`: monotonic sequence tracking `(tenant_id, aggregate_type, aggregate_id, current_version)` enforcing strict causal ordering.
  3. `outbox.outbox_dead_letter`: poison pill quarantine for events exceeding `max_retries` with error stack traces and manual retry dispatch.

### 3.2 Lock-Free Worker Claim Procedure (`FOR UPDATE SKIP LOCKED`)
The outbox publisher queries pending events using high-throughput non-blocking concurrency:
```sql
WITH claimable AS (
    SELECT occurred_at, event_id
    FROM outbox.outbox_events
    WHERE publication_status IN ('pending', 'failed')
      AND (scheduled_for IS NULL OR scheduled_for <= clock_timestamp())
      AND retry_count < 5
    ORDER BY occurred_at ASC
    LIMIT :batch_size
    FOR UPDATE SKIP LOCKED
)
UPDATE outbox.outbox_events o
SET publication_status = 'processing',
    locked_by = :worker_id,
    locked_at = clock_timestamp()
FROM claimable c
WHERE o.occurred_at = c.occurred_at AND o.event_id = c.event_id
RETURNING o.*;
```
- Leased workers have a 60-second execution window.
- If a worker crashes, a reaper process resets expired locks (`clock_timestamp() - locked_at > INTERVAL '60 seconds'`) back to `'pending'` and increments `retry_count`.

---

## 4. Consumer Deduplication Gap Resolution (F04 Resolution Plan)

### 4.1 Evaluation of Existing In-Memory Store
In Phase P0.6-D2, consumer deduplication was implemented using an in-memory deduplication set (`InMemoryDeduplicationStore`). While sufficient for single-process unit tests, this violates RP-006 and RP-014 in a multi-instance production environment:
- Container restart or worker scaling clears the deduplication history.
- Duplicate event delivery from brokers (Kafka, RabbitMQ, Redis) would cause duplicate domain side effects.

### 4.2 Target PostgreSQL Deduplication Schema (`app.consumer_dedup_log`)
To provide robust multi-instance idempotent event consumption, Phase P0.6-E will introduce a persistent PostgreSQL deduplication table:

```sql
CREATE TABLE app.consumer_dedup_log (
    tenant_id UUID NOT NULL,
    consumer_name VARCHAR(128) NOT NULL,
    event_id UUID NOT NULL,
    event_type VARCHAR(128) NOT NULL,
    processed_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    status VARCHAR(32) NOT NULL DEFAULT 'completed',
    result_summary JSONB NULL,
    CONSTRAINT pk_consumer_dedup_log PRIMARY KEY (tenant_id, consumer_name, event_id),
    CONSTRAINT fk_consumer_dedup_tenant FOREIGN KEY (tenant_id)
        REFERENCES app.tenants(tenant_id) ON DELETE RESTRICT
);

-- Row-Level Security
ALTER TABLE app.consumer_dedup_log ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.consumer_dedup_log FORCE ROW LEVEL SECURITY;

CREATE POLICY tenant_isolation_consumer_dedup ON app.consumer_dedup_log
    FOR ALL
    TO app_runtime, app_readonly_rep
    USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::UUID)
    WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::UUID);

CREATE INDEX idx_consumer_dedup_processed ON app.consumer_dedup_log(processed_at);
```

### 4.3 Retention & Automated Pruning Policy
- Deduplication records have an operational utility window of 90 days.
- A daily cleanup job executes:
  `DELETE FROM app.consumer_dedup_log WHERE processed_at < clock_timestamp() - INTERVAL '90 days';`
- Subject to Owner approval in Phase P0.6-E before DDL application.

---

## 5. Verification & Acceptance Criteria
1. Immutability trigger prevents updates/deletes even when executed by table owner or superuser in standard mode.
2. Partition routing correctly directs events to monthly outbox partitions and records to quarterly audit partitions.
3. Concurrent outbox publishers process distinct event batches without deadlock or lock contention via `SKIP LOCKED`.
4. Consumer deduplication rejects re-delivered events across separate processes and transactions.
