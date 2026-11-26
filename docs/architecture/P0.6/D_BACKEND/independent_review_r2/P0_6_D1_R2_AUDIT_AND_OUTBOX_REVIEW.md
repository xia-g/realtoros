# P0.6-D1-R2 AUDIT AND OUTBOX REVIEW
## Second Independent Acceptance Review of Audit Immutability, Transactional Outbox & Event Reliability

**Role:** Antigravity — Independent Principal Architect / Technical Acceptance Authority  
**Repository:** `/home/xiag/real-estate-os` | **Branch:** `master`  
**Baseline Git HEAD:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Package:** `pkg-backend-002` (Backend Architecture P0.6-D)  
**Task ID:** `p0-6-d1-r2`  
**Date:** 2026-11-22

---

## 1. Scope of Review

This review independently evaluates the compliance logging architecture, transactional outbox dispatching, domain event ordering, deduplication guarantees, and failure-mode handling across:
- [D08_TRANSACTIONAL_OUTBOX_INTEGRATION.md](file:///home/xiag/real-estate-os/docs/architecture/P0.6/D_BACKEND/D08_TRANSACTIONAL_OUTBOX_INTEGRATION.md)
- [D09_AUDIT_LOGGING_INTEGRATION.md](file:///home/xiag/real-estate-os/docs/architecture/P0.6/D_BACKEND/D09_AUDIT_LOGGING_INTEGRATION.md)
- [D04_APPLICATION_SERVICES_AND_USE_CASES.md](file:///home/xiag/real-estate-os/docs/architecture/P0.6/D_BACKEND/D04_APPLICATION_SERVICES_AND_USE_CASES.md)
- [P0_6_D1_R1_OUTBOX_RECONCILIATION.md](file:///home/xiag/real-estate-os/docs/architecture/P0.6/D_BACKEND/remediation_r1/P0_6_D1_R1_OUTBOX_RECONCILIATION.md)
- [P0_6_D1_R1_TENANT_AND_AUDIT_CONTRACT_RECONCILIATION.md](file:///home/xiag/real-estate-os/docs/architecture/P0.6/D_BACKEND/remediation_r1/P0_6_D1_R1_TENANT_AND_AUDIT_CONTRACT_RECONCILIATION.md)

Relevant findings evaluated: `D1-CRIT-02`, `D1-HIGH-02`, `D1-HIGH-03`, `D1-MED-02`, `D1-LOW-02`.

---

## 2. Audit Trail & Immutability Architecture (`D1-CRIT-02`, `D1-HIGH-02`)

### 2.1 The Canonical `audit.audit_records` Contract
In [D09 §1.1](file:///home/xiag/real-estate-os/docs/architecture/P0.6/D_BACKEND/D09_AUDIT_LOGGING_INTEGRATION.md#L20-L47), Package D matches [C09 §2](file:///home/xiag/real-estate-os/docs/architecture/P0.6/C_DATABASE/C09_AUDIT_AND_COMPLIANCE_PERSISTENCE.md) and [C10 §17.7](file:///home/xiag/real-estate-os/docs/architecture/P0.6/C_DATABASE/C10_BOOTSTRAP_AND_INITIALIZATION_ARCHITECTURE.md) exactly:
- **Table Name:** `audit.audit_records` (conflicting `audit.audit_logs` removed).
- **Primary Key:** Composite `(recorded_at, audit_record_id)` required for PostgreSQL range-partitioned tables.
- **Partition Cadence:** Quarterly partitions (`audit.audit_records_yYYYY_qQ`) partitioned by `recorded_at`.
- **Physical Action Vocabulary:** Column `action` is constrained by `ck_audit_action_type` strictly to `'INSERT'`, `'UPDATE'`, `'DELETE'`. Business semantics (e.g. `'DEAL.ADVANCE_STAGE'`) are recorded in `statement_metadata` JSONB.
- **Actor Attribution:** Columns `actor_user_id` and `actor_service_id` constrained by `ck_audit_actor_attribution`.

### 2.2 Four-Layer Immutability Model (C09 §2 vs D09 §2)
Trigger-only immutability was identified as defeatable in the initial review. D09 §2 incorporates the full four-layer defense-in-depth model:
1. **Layer 1 (Privilege Revocation):** `UPDATE` and `DELETE` are revoked from `PUBLIC`, `app_runtime`, `app_readonly_rep`, and `outbox_publisher`.
2. **Layer 2 (RLS FORCE):** Table runs with `FORCE ROW LEVEL SECURITY`. RLS policies exist only for `SELECT` and `INSERT`. An `UPDATE` or `DELETE` attempt has no permissive policy and is rejected.
3. **Layer 3 (BEFORE Trigger):** Trigger `audit.trg_prevent_audit_modification()` intercepts any update attempt and immediately raises SQLSTATE `42501`.
4. **Layer 4 (Schema Ownership Separation):** The `audit` schema is owned by `audit_owner`. Application roles do not own the table and cannot alter schema, drop triggers, or disable RLS.

**Status:** `D1-CRIT-02` and `D1-HIGH-02` are **VERIFIED RESOLVED**.

---

## 3. Transactional Outbox & Event Reliability (`D1-HIGH-03`, `D1-MED-02`, `D1-LOW-02`)

### 3.1 Partitioning & Global Uniqueness
In PostgreSQL range-partitioned tables, `event_id` cannot be a unique constraint or primary key unless it includes the partition key `occurred_at`.
In [D08 §2–§3](file:///home/xiag/real-estate-os/docs/architecture/P0.6/D_BACKEND/D08_TRANSACTIONAL_OUTBOX_INTEGRATION.md#L45-L78), Package D resolves this via the dual-table pattern:
1. **`outbox.outbox_events` (Partitioned):** Composite PK `(occurred_at, event_id)` partitioned by month.
2. **`outbox.event_dedup` (Unpartitioned Side-Table):** Unpartitioned table with primary key `event_id UUID PRIMARY KEY`, providing global identity enforcement.
3. **`outbox.aggregate_sequences` (Ordering Authority):** Table `(aggregate_type text, aggregate_id uuid, current_seq bigint, PRIMARY KEY (aggregate_type, aggregate_id))` enforcing per-aggregate consecutive sequence allocation.

### 3.2 Unit of Work Producer Atomicity
In [D08 §3 lines 80–128](file:///home/xiag/real-estate-os/docs/architecture/P0.6/D_BACKEND/D08_TRANSACTIONAL_OUTBOX_INTEGRATION.md#L80-L128), the Unit of Work executes an atomic 4-statement commit sequence:
```sql
-- 1. Insert into event_dedup (global uniqueness check)
INSERT INTO outbox.event_dedup (event_id, occurred_at) VALUES (:eid, :occ);

-- 2. Allocate consecutive sequence number
INSERT INTO outbox.aggregate_sequences (aggregate_type, aggregate_id, current_seq)
VALUES (:atype, :aid, 1)
ON CONFLICT (aggregate_type, aggregate_id)
DO UPDATE SET current_seq = outbox.aggregate_sequences.current_seq + 1
RETURNING current_seq;

-- 3. Insert into partitioned outbox
INSERT INTO outbox.outbox_events (
    event_id, tenant_id, aggregate_type, aggregate_id, aggregate_seq,
    occurred_at, event_type, payload, status
) VALUES (...);

-- 4. COMMIT transaction
```
This guarantees that business state changes, deduplication reservation, sequence allocation, and outbox event persistence commit or abort together as a single atomic unit.

### 3.3 Publisher Daemon, Backoff Formula & DLQ Triage
In [D08 §4](file:///home/xiag/real-estate-os/docs/architecture/P0.6/D_BACKEND/D08_TRANSACTIONAL_OUTBOX_INTEGRATION.md#L132-L140):
- Daemon runs under database role `outbox_publisher` (unbound / tenant-free).
- Claims batches via `outbox.claim_batch(50, 30)` using `FOR UPDATE SKIP LOCKED`.
- **Backoff Formula:** Matches C08 §6.5:
  $$\text{delay} = \min\left(300.0, 1.0 \times 2^{\text{failed\_attempts}}\right) \pm \text{jitter}$$
- **Dead-Letter Triage:** After 5 failed attempts, event transitions to `DEAD_LETTER` and moves to `outbox.dead_letter_events`. Replay is operator-driven.

---

## 4. Consumer Deduplication & Observation R2-NEW-01

### 4.1 Specification in Package D
In [D04 §4.1](file:///home/xiag/real-estate-os/docs/architecture/P0.6/D_BACKEND/D04_APPLICATION_SERVICES_AND_USE_CASES.md#L118-L125), consumer idempotency is specified as:
```sql
INSERT INTO app.consumer_dedup_log (consumer_name, event_id, processed_at)
VALUES (:consumer_name, :event_id, :processed_at)
ON CONFLICT (consumer_name, event_id) DO NOTHING;
```

### 4.2 Compatibility Analysis with Package C (Observation R2-NEW-01)
Package C ([C08 §11](file:///home/xiag/real-estate-os/docs/architecture/P0.6/C_DATABASE/C08_TRANSACTIONAL_OUTBOX_ARCHITECTURE.md#L11)) specifies consumer obligations:
> "1. Deduplicate on `event_id` in the consumer's own store. A unique index or upsert keyed on `event_id` in the consumer's table, written in the same transaction as the consumer's state change."

**Observation:**
Table `app.consumer_dedup_log` was **not defined in C10 bootstrap DDL** or C03 §2.6 infrastructure table list.
If a backend consumer executes SQL against `app.consumer_dedup_log` without this table being created, PostgreSQL will return `relation "app.consumer_dedup_log" does not exist`.

**Architectural Assessment & Remediation Guidance for D2:**
1. This is **not a design blocker** for Phase D1 backend architecture acceptance.
2. In Phase D2 implementation, when consumers and sagas are implemented, one of two architectural patterns must be adopted:
   - **Option A (Infrastructure Extension):** Formalize `app.consumer_dedup_log` as an authorized infrastructure table in an initial D2 bootstrap script.
   - **Option B (Domain-Local Dedup):** Deduplicate within the consumer's domain aggregate tables (e.g., storing `last_processed_event_id` or unique constraint on domain transaction records).
   Option A is recommended as a clean, standardized cross-domain consumer pattern.

---

## 5. Verdict

| Component | Status | Notes |
|---|---|---|
| `audit.audit_records` DDL & Constraints | **PASS** | Composite PK, quarterly partitions, `ck_audit_action_type`, `ck_audit_actor_attribution` |
| Four-Layer Immutability Model | **PASS** | L1 Revocation + L2 RLS FORCE + L3 Trigger + L4 Schema Ownership |
| Outbox Composite PK & `event_dedup` | **PASS** | Partitioned PK `(occurred_at, event_id)`, global uniqueness via `event_dedup` |
| Consecutive Ordering Authority | **PASS** | Monotonic sequence allocation via `outbox.aggregate_sequences` |
| UnitOfWork Producer Atomicity | **PASS** | 4-step sequence within single business transaction |
| Publisher Backoff & DLQ Triage | **PASS** | Exponential backoff formula with jitter; operator-driven DLQ triage |
| Consumer Deduplication Specification | **PASS** | Compliant with C08 §11; table creation noted in Observation R2-NEW-01 |

**Overall Audit & Outbox Verdict:** **PASS**.
