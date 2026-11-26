# REALTOROS — P0.6-E: Execution Backlog

**Repository:** `/home/xiag/real-estate-os`  
**Branch:** `master`  
**Git Baseline HEAD:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Status:** DRAFT / PREPARATION (Phase P0.6-E-PREP)  
**Author:** Hermes — Chief Architect & Database Implementation Architect  
**Upstream Architecture:** Package C, Package D, ADR-P0.6-C-001..008

---

## 1. Executive Summary

This backlog structures the PostgreSQL implementation of Phase P0.6-E into 11 dependency-ordered work packages (E0 through E10). Execution will commence only upon explicit Owner authorization.

---

## 2. Dependency Graph

```mermaid
flowchart TD
    E0[E0: Pre-execution Tooling & Bootstrap Script] --> E1[E1: Cluster & Role Provisioning DCL]
    E1 --> E2[E2: Canonical Schema & Partition Creation DDL]
    E2 --> E3[E3: Row-Level Security Policies & Session Binding]
    E2 --> E4[E4: Async SQLAlchemy Model Mapping & Repositories]
    E3 --> E5[E5: PostgreSQL Async Unit of Work F03]
    E4 --> E5
    E2 --> E6[E6: Audit Logging Triggers & Immutability]
    E2 --> E7[E7: Transactional Outbox Engine & Publisher]
    E3 --> E8[E8: Persistent Consumer Deduplication Store F04]
    E5 --> E9[E9: PostgreSQL Integration & Security Test Suites]
    E6 --> E9
    E7 --> E9
    E8 --> E9
    E9 --> E10[E10: Independent Acceptance Review]
```

---

## 3. Work Package Specifications

### E0: Pre-execution Tooling & Bootstrap Script Finalization
- **Scope:** Prepare `scripts/bootstrap_database.py` and archive legacy migrations `backend/migrations/legacy_archive/`.
- **Prerequisites:** Owner authorization of Phase P0.6-E.
- **Deliverables:** `scripts/bootstrap_database.py`, migration archive directory.
- **Criteria:** Script syntax validated; supports `--dry-run`, `--check`, and role credentials via environment variables.

### E1: Cluster & Role Provisioning (DCL)
- **Scope:** Provision PostgreSQL schemas (`app`, `audit`, `outbox`, `analytics`), extensions (`uuid-ossp`, `pgcrypto`, `vector`), and database roles (`migrator`, `app_runtime`, `app_readonly_rep`, `outbox_publisher`, `audit_recorder`, `compliance_auditor`).
- **Prerequisites:** E0.
- **Deliverables:** Role provisioning SQL scripts and execution logs.
- **Criteria:** All roles provisioned with explicit `NOBYPASSRLS`; least privilege grants verified.

### E2: Canonical Schema & Partition Creation (DDL)
- **Scope:** Execute canonical table DDL for all 59 aggregate tables, 8 infrastructure tables, 8 quarterly audit partitions, and 5 monthly outbox partitions.
- **Prerequisites:** E1.
- **Deliverables:** Executed baseline migration `001_canonical_schema_baseline.py`, 84 relations created.
- **Criteria:** All foreign keys, indexes, check constraints, and declarative partitions created without error.

### E3: Row-Level Security Policies & Session Binding (F01)
- **Scope:** Apply RLS policies across all tenant-scoped tables with `FORCE ROW LEVEL SECURITY`. Implement `app.bind_session()` PL/pgSQL function and pool checkin `RESET ALL` listener in backend infrastructure.
- **Prerequisites:** E2.
- **Deliverables:** DDL for RLS policies, SQLAlchemy connection listener registering pool checkout session binding and checkin `RESET ALL`.
- **Criteria:** Verification that cross-tenant queries return 0 rows; pool reuse does not bleed session variables.

### E4: Async SQLAlchemy Model Mapping & Repositories (F02)
- **Scope:** Map all 27 domain aggregates to SQLAlchemy ORM models and implement async repository adapters implementing `Repository[T]` for each aggregate root.
- **Prerequisites:** E2.
- **Deliverables:** `backend/infrastructure/database/models/` and `backend/infrastructure/database/repositories/`.
- **Criteria:** In-memory domain objects map bi-directionally to SQLAlchemy entities; composite value objects serialized correctly.

### E5: PostgreSQL Async Unit of Work (F03)
- **Scope:** Implement `PostgresUnitOfWork` wrapping async session transactions, aggregating repository instances, managing optimistic locking checks, and atomically inserting outbox events.
- **Prerequisites:** E3, E4.
- **Deliverables:** `backend/infrastructure/database/uow.py`.
- **Criteria:** Atomic commit/rollback verified across aggregate state mutation and outbox event publishing.

### E6: Audit Logging Triggers & Immutability Enforcement
- **Scope:** Deploy PL/pgSQL generic audit trigger `audit.process_audit_log()` across all domain tables. Deploy `audit.prevent_audit_modification()` immutable guard trigger.
- **Prerequisites:** E2.
- **Deliverables:** Trigger scripts, immutability tests.
- **Criteria:** Any UPDATE or DELETE on `audit.audit_records` raises exception. Audit records capture old/new JSONB diffs.

### E7: Transactional Outbox Engine & Worker Daemon
- **Scope:** Deploy outbox publishing worker claiming events via `FOR UPDATE SKIP LOCKED`. Implement partition routing, dead letter quarantine, and sequence tracking.
- **Prerequisites:** E2.
- **Deliverables:** `backend/infrastructure/outbox/publisher.py`.
- **Criteria:** Concurrent worker processes claim distinct batches without deadlock; poison pill events quarantined.

### E8: Persistent Consumer Deduplication Store (F04)
- **Scope:** Implement `PostgresDeduplicationStore` backed by `app.consumer_dedup_log` with 90-day pruning routine.
- **Prerequisites:** E3, Owner approval.
- **Deliverables:** Table DDL, repository implementation, cleanup task.
- **Criteria:** Idempotent event consumption verified across separate processes.

### E9: PostgreSQL Integration & Security Test Suites
- **Scope:** Implement and execute 6 integration test suites (Schema, RLS, Pool Context, Repositories, Outbox, Audit).
- **Prerequisites:** E3, E5, E6, E7, E8.
- **Deliverables:** `tests/integration/database/` test files and execution report.
- **Criteria:** 100% pass rate across all suites; zero security or tenant isolation regressions.

### E10: Independent Acceptance Review & Package Acceptance
- **Scope:** Independent architecture and security acceptance review by Antigravity.
- **Prerequisites:** E0–E9 completed with evidence manifest.
- **Deliverables:** Formal independent review report, verification evidence registration in Project Memory.
- **Criteria:** Independent PASS verdict without unresolved critical/high findings.
