# REALTOROS — P0.6-D2 Audit and Outbox Review

**Task:** `p0-6-d2-ar1`  
**Package:** `pkg-backend-002`  
**Date:** 2026-11-23  
**Role:** Antigravity — Independent Acceptance Authority

---

## 1. EXECUTIVE SUMMARY

Audit and outbox contracts are **correctly implemented at the application/model layer** and consistent with Package C specifications (C08, C09). However, **none are enforced at the PostgreSQL level**. No triggers, no RLS FORCE, no revoked privileges, no partitioned tables exist in code. All behavior is simulated in-memory.

---

## 2. AUDIT (C09 CONSISTENCY)

### Audit Record Model (`backend/platform/audit/models.py`)

| C09 Requirement | Status | Evidence |
|-----------------|--------|----------|
| `audit.audit_records` table | DECLARED (model only) | models.py:13 docstring |
| Composite partition-aware primary key | DECLARED | models.py:11-12 (`audit_record_id`, `recorded_at`) |
| Quarterly partitioning | IMPLEMENTED (naming only) | models.py:49-53 (`partition_name`) |
| INSERT/UPDATE/DELETE action vocabulary | IMPLEMENTED | models.py:7 (`VALID_ACTIONS`) |
| USER/SERVICE/WORKER actor attribution | IMPLEMENTED | models.py:8 (`VALID_ACTOR_TYPES`) |
| ck_audit_action_type constraint | IMPLEMENTED (app-side) | models.py:34-35 |
| ck_audit_actor_attribution constraint | IMPLEMENTED (app-side) | models.py:40-46 |
| Four-layer immutability architecture | DOCUMENTED (not enforced) | recorder.py:13-16 |

### Quarterly Partition Naming Verification

| recorded_at | Expected Partition | models.py:49-53 Output |
|-------------|-------------------|------------------------|
| 2026-01-15 | audit.audit_records_y2026_q1 | ✓ |
| 2026-03-31 | audit.audit_records_y2026_q1 | ✓ |
| 2026-04-01 | audit.audit_records_y2026_q2 | ✓ |
| 2026-07-20 | audit.audit_records_y2026_q3 | ✓ |
| 2026-11-22 | audit.audit_records_y2026_q4 | ✓ |
| 2026-12-31 | audit.audit_records_y2026_q4 | ✓ |

### Audit Recorder (`backend/platform/audit/recorder.py`)

| Feature | Status | Evidence |
|---------|--------|----------|
| `record(entry)` validates constraints | IMPLEMENTED | recorder.py:22-25 |
| `record_from_context(ctx, ...)` convenience | IMPLEMENTED | recorder.py:37-63 |
| Actor attribution from TenantContext | IMPLEMENTED | recorder.py:55-57 |
| Four-layer immutability (documented) | DOCUMENTED ONLY | recorder.py:13-16 |
| `update_record()` raises PermissionError | SIMULATED | recorder.py:70-72 |
| `delete_record()` raises PermissionError | SIMULATED | recorder.py:74-76 |

### Critical Finding: Application-Side vs Database-Level Immutability

**The Python implementation is an application-side contract.** It does NOT enforce database-level immutability:
- Layer 1 (Privilege revocation): Not implemented — no SQL REVOKE statements exist
- Layer 2 (RLS FORCE): Not implemented — no RLS policies exist
- Layer 3 (BEFORE Trigger aborting with 42501): Not implemented — no triggers exist
- Layer 4 (Schema ownership by audit_owner): Not implemented — no schema objects exist

The `update_record`/`delete_record` methods raise `PermissionError` only within the Python `AuditRecorder` class. A direct database connection could bypass this entirely.

**Tables:** `audit.audit_records` and its quarterly partitions do not exist in code.

---

## 3. OUTBOX (C08 CONSISTENCY)

### Outbox Event Model (`backend/platform/outbox/models.py`)

| C08 Requirement | Status | Evidence |
|-----------------|--------|----------|
| Composite primary key | DECLARED | models.py:8-10 (`event_id`, `occurred_at`) |
| Partitioning strategy | DECLARED (monthly) | models.py:25-27 (`partition_name`) |
| `event_dedup` | IMPLEMENTED (in-memory) | producer.py:18-39 |
| `aggregate_sequences` | IMPLEMENTED (in-memory) | producer.py:42-44 |
| Atomic Unit of Work integration | IMPLEMENTED (in-memory) | uow.py:49-68 |
| Event ordering | IMPLEMENTED (per-aggregate seq) | producer.py:43-44 |
| Retry/backoff | IMPLEMENTED | publisher.py:25-29 |
| Dead-letter behavior | IMPLEMENTED | publisher.py:59-68 |
| Publisher concurrency assumptions | DOCUMENTED | publisher.py:9 |

### Monthly Partition Naming Verification

The test `test_outbox_and_dedup.py::test_outbox_event_composite_pk_and_partitioning` expects:
```
outbox.outbox_events_y2026m11
```
for `occurred_at = datetime(2026, 11, 22, ...)`.

**This is CORRECT for C08**, which specifies **monthly** outbox partitioning. It is correctly distinguished from C09 **quarterly** audit partitioning (`audit.audit_records_y2026_q4`).

| occurred_at | Partition Name | C08 Monthly | C09 Quarterly |
|-------------|---------------|-------------|---------------|
| 2026-11-22 | outbox.outbox_events_y2026m11 | ✓ Correct | N/A |
| 2026-11-22 | audit.audit_records_y2026_q4 | N/A | ✓ Correct |

### Outbox Producer (`backend/platform/outbox/producer.py`)

| Guarantee | Status | Evidence |
|-----------|--------|----------|
| Global identity check via event_dedup | IMPLEMENTED (set) | producer.py:18,37-39 |
| Monotonic gapless sequence per aggregate | IMPLEMENTED (dict) | producer.py:42-44 |
| Composite PK staging | IMPLEMENTED | models.py:11-12 |
| PENDING status initial | IMPLEMENTED | models.py:20 |

### Outbox Publisher (`backend/platform/outbox/publisher.py`)

| Feature | Status | Evidence |
|---------|--------|----------|
| Truncated exponential backoff + jitter | IMPLEMENTED | publisher.py:25-29 (B=1.0, M=300.0) |
| MAX_FAILED_ATTEMPTS = 5 | IMPLEMENTED | publisher.py:18 |
| Dead-letter archival | IMPLEMENTED | publisher.py:59-68 |
| Retry scheduling with next_attempt_at | IMPLEMENTED | publisher.py:70-72 |

### Outbox Consumer Dedup (`backend/platform/outbox/consumer.py`)

| Requirement | Status | Evidence |
|-------------|--------|----------|
| `AbstractConsumerDedupStore` protocol | IMPLEMENTED | consumer.py:12-21 |
| Does NOT reference `app.consumer_dedup_log` | IMPLEMENTED | consumer.py:4-6 (explicitly prohibited) |
| No unapproved table or DDL | IMPLEMENTED | consumer.py:24-38 (in-memory set only) |
| `InMemoryConsumerDedupStore` | IMPLEMENTED | consumer.py:24-38 |

**Finding:** Consumer deduplication correctly assumes no `app.consumer_dedup_log` table exists. The abstract protocol and in-memory adapter do not reference it. No unapproved table or DDL is introduced.

---

## 4. ATOMIC UNIT OF WORK INTEGRATION

**File:** `backend/platform/database/uow.py:49-68`

`InMemoryUnitOfWork.commit()`:
1. Sets `_committed = True`
2. Iterates staged events
3. Calls `self._producer.stage_event(...)` for each
4. Clears staged events

**Gap:** No real database transaction wraps both the aggregate save and outbox insert. Atomicity is simulated in-memory only.

---

## 5. FINDINGS

| ID | Severity | File:Line | Observed | Expected | Impact | Correction |
|----|----------|-----------|----------|----------|--------|------------|
| P0.6-D2-A01 | HIGH | backend/platform/audit/recorder.py:13-16 | Four-layer immutability documented but not enforced at DB | DB triggers, revoked privileges, RLS FORCE | Audit records mutable at DB level | Implement C09 Layers 1-4 in PostgreSQL (Phase E) |
| P0.6-D2-A02 | HIGH | backend/platform/outbox/producer.py | event_dedup + aggregate_sequences are in-memory | PostgreSQL outbox tables with dedup PK | Outbox dedup not persistent across restarts | Implement outbox tables (Phase E) |
| P0.6-D2-A03 | HIGH | backend/platform/database/uow.py | No real DB transaction wraps aggregate save + outbox | Atomic UoW with PostgreSQL transaction | Outbox atomicity not guaranteed | Implement async SQLAlchemy UoW (Phase E) |
| P0.6-D2-A04 | MEDIUM | backend/platform/audit/models.py | No partitioned tables exist | Quarterly partitions `audit.audit_records_yYYYY_qN` | Audit partitioning unimplemented | Create partition DDL (Phase E) |
| P0.6-D2-A05 | MEDIUM | backend/platform/outbox/models.py | No partitioned tables exist | Monthly partitions `outbox.outbox_events_yYYYmMM` | Outbox partitioning unimplemented | Create partition DDL (Phase E) |

**Note:** Lack of database execution is explicitly outside P0.6-D2 scope. Reported as readiness limitation, not defect.

---

## 6. CONCLUSION

Audit and outbox contracts are consistent with Package C at the application/model layer:
- Audit: quarterly partitioning, INSERT/UPDATE/DELETE vocabulary, USER/SERVICE attribution all correct
- Outbox: composite PK, monthly partitioning, event_dedup, aggregate_sequences, backoff, DLQ all correct
- Consumer dedup: correctly does not reference `app.consumer_dedup_log`

None are enforced at the PostgreSQL level. All behavior is in-memory simulation.
