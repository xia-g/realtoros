# REALTOROS — P0.6-E: Testing & Acceptance Plan

**Repository:** `/home/xiag/real-estate-os`  
**Branch:** `master`  
**Git Baseline HEAD:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Status:** DRAFT / PREPARATION (Phase P0.6-E-PREP)  
**Author:** Hermes — Chief Architect & Database Implementation Architect  
**Upstream Architecture:** Package C (`C11_TESTING_AND_VERIFICATION_STRATEGY.md`, `C18_COMPREHENSIVE_PACKAGE_TRACEABILITY_MATRIX.md`), ADR-P0.6-C-007

---

## 1. Executive Summary

This testing and acceptance plan defines the verification strategy for the PostgreSQL database implementation in REALTOROS. It explicitly distinguishes existing non-database unit tests from true PostgreSQL integration tests, establishes test harnesses, defines 6 dedicated test suites, and sets strict acceptance criteria and production-readiness quality gates.

---

## 2. Test Scope Separation: In-Memory vs Real Database

### 2.1 Baseline In-Memory Tests (Phase P0.6-D2)
Phase P0.6-D2 delivered 32 domain unit tests (`tests/unit/test_domain_invariants.py`, `tests/unit/test_domain_events.py`, etc.) operating entirely with in-memory test doubles (`InMemoryRepository`, `InMemoryUnitOfWork`, `InMemoryDeduplicationStore`).
- **Purpose:** Validate pure domain logic, entity lifecycle transitions, value object invariants, and event emission without I/O dependencies.
- **Limitation:** In-memory tests cannot verify SQL dialect compatibility, foreign key constraint cascades, JSONB operators, row locks (`FOR UPDATE SKIP LOCKED`), declarative partition routing, or Row-Level Security isolation.

### 2.2 PostgreSQL Integration Test Suites (Phase P0.6-E)
Phase P0.6-E introduces real PostgreSQL integration testing against a dedicated PostgreSQL 16 container (`tests/integration/database/`).

---

## 3. Dedicated PostgreSQL Test Suites

### 3.1 Suite 1: Schema & Object Integrity Verification
- **Target:** Verify all 84 relations (59 aggregate tables, 8 infra tables, 8 audit partitions, 5 outbox partitions, 4 schemas).
- **Checks:**
  - Verify primary keys and foreign key constraints on all 59 tables.
  - Verify optimistic concurrency control columns (`version` INT) exist on all 26 VC-1 tables.
  - Verify soft deletion unique indexes (`WHERE deleted_at IS NULL`) on all 27 aggregate root tables.
  - Verify extensions (`uuid-ossp`, `pgcrypto`, `vector`) are active.

### 3.2 Suite 2: Multi-Tenant Isolation & RLS Security Suite
- **Target:** Verify complete data isolation across distinct tenants.
- **Negative & Positive Tests:**
  1. **Cross-Tenant Leak Test:** Insert record as Tenant A; attempt `SELECT` as Tenant B via `app_runtime` with `app.current_tenant_id = 'tenant-b'`. Must return 0 rows.
  2. **Missing Session Context Test:** Query table as `app_runtime` without calling `app.bind_session()`. Must return 0 rows or fail with exception.
  3. **Bypass Resistance Test:** Verify `app_runtime` cannot bypass RLS (`FORCE ROW LEVEL SECURITY` enforcement).
  4. **Direct Tenant Mutation Attack:** Attempt `UPDATE` specifying Tenant A's record ID while bound to Tenant B. Must affect 0 rows.

### 3.3 Suite 3: Connection Pool & Context Leakage Suite
- **Target:** Async SQLAlchemy connection pool checkout/checkin lifecycle (`F01`).
- **Tests:**
  1. Connection checked out, `app.bind_session(tenant_a)` executed, query run.
  2. Connection checked in. Pool listener executes `RESET ALL`.
  3. Connection checked out by another worker without calling `bind_session`. Verify `SHOW app.current_tenant_id` returns empty/null.
  4. Concurrently run 50 interleaved coroutines across 5 tenants on a 10-connection pool. Verify 0 cross-tenant context bleeding.

### 3.4 Suite 4: Async Repository & Unit of Work Suite
- **Target:** All 27 SQLAlchemy aggregate repository adapters and `PostgresUnitOfWork` (`F02`, `F03`).
- **Tests:**
  1. Full CRUD lifecycle for each aggregate (Create, Read, Update, Soft-delete).
  2. Cascade persistence: Mutating aggregate root and child entities commits atomically.
  3. Optimistic locking: Concurrent updates with mismatched version raise `ConcurrencyError`.
  4. Atomic rollback: Domain exception raised mid-transaction rolls back aggregate mutation AND outbox event insertion.

### 3.5 Suite 5: Transactional Outbox & Worker Concurrency Suite
- **Target:** Outbox event insertion, partitioning, and publisher claiming (`C08`).
- **Tests:**
  1. Event insertion routes to correct monthly partition (`outbox.outbox_events_yYYYYmMM`).
  2. Concurrent workers claim non-overlapping batches via `FOR UPDATE SKIP LOCKED`.
  3. Expired worker lock recovery by reaper process.
  4. Dead letter queue routing after 5 failed delivery attempts.

### 3.6 Suite 6: Audit Logging & Immutability Trigger Suite
- **Target:** Audit logging trigger and 4-layer immutability model (`C09`).
- **Tests:**
  1. Insert, update, and delete on domain tables automatically generate audit records with old/new JSONB diffs.
  2. Attempt `UPDATE` on `audit.audit_records` raises exception.
  3. Attempt `DELETE` on `audit.audit_records` raises exception.
  4. Partition routing directs records to correct quarterly partition.

---

## 4. Test Harness Architecture & CI Execution
- **Harness:** `pytest` + `pytest-asyncio` + `testcontainers-postgres` or local Docker PostgreSQL instance.
- **Database Lifecycle:**
  - `session`-scoped fixture creates a fresh isolated test database.
  - Runs bootstrap migration (`001_canonical_schema_baseline.py`).
  - `function`-scoped fixtures run individual tests within rolled-back sub-transactions or cleanly truncated tables.

---

## 5. Acceptance Criteria & Quality Gates
| Gate ID | Quality Gate | Requirement | Mandatory Verdict |
| :--- | :--- | :--- | :--- |
| **QG-DB-01** | Schema Completeness | 84 relations provisioned without error | PASS |
| **QG-DB-02** | RLS Isolation | 0 cross-tenant leaks across all 59 tables | PASS |
| **QG-DB-03** | Context Cleanup | 0 session leaks across pooled connections (`RESET ALL`) | PASS |
| **QG-DB-04** | Repository Coverage | 27/27 aggregate repositories tested against PostgreSQL | PASS |
| **QG-DB-05** | Outbox Idempotency | Concurrent publishers process without duplication | PASS |
| **QG-DB-06** | Audit Immutability | 100% rejection of update/delete on audit records | PASS |
