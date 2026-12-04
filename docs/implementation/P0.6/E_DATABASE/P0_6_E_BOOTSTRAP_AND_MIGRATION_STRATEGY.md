# REALTOROS — P0.6-E: Bootstrap & Migration Strategy

> **Historical record.** Any `alembic upgrade head` step below is historical or verification context, not a supported install step — see `backend/migrations/README`.

**Repository:** `/home/xiag/real-estate-os`  
**Branch:** `master`  
**Git Baseline HEAD:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Status:** DRAFT / PREPARATION (Phase P0.6-E-PREP)  
**Author:** Hermes — Chief Architect & Database Implementation Architect  
**Upstream Architecture:** Package C (`C10_BOOTSTRAP_AND_INITIALIZATION_ARCHITECTURE.md`), ADR-P0.6-C-001, ADR-P0.6-C-002, ADR-P0.6-C-003

---

## 1. Executive Summary

This document specifies the bootstrap and migration strategy for REALTOROS. Under the Clean Target-State strategy (ADR-P0.6-A-004, ADR-P0.6-C-001), the legacy 70 Alembic migrations (`backend/migrations/versions/001` through `070`) are formally discarded. The database will be provisioned directly from the canonical architecture defined in Package C (specifically `C10_BOOTSTRAP_AND_INITIALIZATION_ARCHITECTURE.md`).

This document analyzes deployment approaches, role provisioning, idempotency, failure recovery, and sets strict boundaries on destructive operations.

---

## 2. Clean Target-State Strategy & Legacy Migration Retirement

### 2.1 Why Legacy Migrations 001–070 are Discarded
A detailed audit of the 70 existing migration files revealed critical defects that make linear execution impossible:
1. **Circular Foreign Key Dependencies:** Migration `003_add_lead_distribution_and_assignment_tables.py` introduces circular constraints with `001_initial_schema.py` and `002_add_tenants_and_memberships.py`, causing execution failures in unseeded environments.
2. **Missing Seed & Role Infrastructure:** Historical migrations assume pre-existing database roles (`app_runtime`, `audit_recorder`) without provisioning scripts.
3. **Severe Schema Drift:** Legacy migrations do not reflect the approved 27 Domain Aggregates (e.g., missing aggregates A-17 through A-27, outdated property and deal models, lack of declarative range partitioning for audit and outbox).
4. **Clean Target-State Mandate:** ADR-P0.6-C-001 explicitly prohibits dragging obsolete migration technical debt into the target architecture.

### 2.2 Archival Plan
The 70 legacy migration scripts will be archived to `backend/migrations/legacy_archive/` upon Phase P0.6-E execution authorization, preserving historical reference while decoupling current execution.

---

## 3. Bootstrap Architecture Options & Recommendation

### 3.1 Option Evaluation

| Criterion | Option A: Pure SQL Execution (`psql`) + Alembic Stamp | Option B: Greenfield Alembic Baseline (`001_canonical_baseline.py`) | Option C: Hybrid Python Orchestrator (`scripts/bootstrap.py`) |
| :--- | :--- | :--- | :--- |
| **Description** | Execute C10 DDL scripts directly via `psql` or Python script, then run `alembic stamp head`. | Single comprehensive Alembic migration containing the entire canonical C10 DDL. | Standalone idempotent Python bootstrap tool executing role provisioning, DDL, partitions, RLS, and stamping Alembic. |
| **Strengths** | Simple, fast, direct match with C10 specification. | Integrates natively into standard CI/CD `alembic upgrade head` workflows. | Handles non-schema operations (roles, extensions, grants, environment preflight) cleanly. |
| **Weaknesses** | Bypasses migration tooling; requires custom shell harness. | Alembic migrations typically should not create database users/passwords or cluster extensions (`uuid-ossp`, `pgvector`). | Slightly more Python code to maintain in `scripts/`. |
| **Architectural Verdict** | Viable for initial manual setup. | Incomplete for role and extension provisioning. | **RECOMMENDED TARGET APPROACH** |

### 3.2 Recommended Implementation: Two-Stage Bootstrap
1. **Stage 1 — Cluster & Administrative Setup (`scripts/bootstrap_database.py`):**
   - Connects as administrative superuser (`postgres` or cluster admin).
   - Enables required extensions (`uuid-ossp`, `pgcrypto`, `vector`).
   - Provisions database roles with least privilege (`app_runtime`, `migrator`, `outbox_publisher`, `audit_recorder`, `app_readonly_rep`).
   - Provisions schemas (`app`, `audit`, `outbox`, `analytics`).
2. **Stage 2 — Schema & Migration Baseline (Alembic `001_canonical_schema_baseline.py`):**
   - Connects as `migrator`.
   - Executes the canonical table creation, indexes, partition bindings, and RLS policies derived from C10.
   - Creates the initial version stamp in `alembic_version`.

---

## 4. Idempotency & Failure Recovery

### 4.1 Idempotency Guarantees
- All DDL statements employ `IF NOT EXISTS` syntax.
- Roles are created via defensive blocks:
  ```sql
  DO $$
  BEGIN
      IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'app_runtime') THEN
          CREATE ROLE app_runtime WITH LOGIN NOBYPASSRLS NOSUPERUSER NOCREATEDB NOCREATEROLE;
      END IF;
  END
  $$;
  ```
- Partition creation checks `to_regclass()` before `CREATE TABLE ... PARTITION OF`.

### 4.2 Failure and Partial Bootstrap Recovery
If bootstrap is interrupted mid-execution:
1. Transactional DDL ensures individual migration steps succeed or roll back atomically.
2. In the event of an unrecoverable failure during initial staging setup, the bootstrap script supports a `--dry-run` validation flag and an explicit `--reset-clean` flag (requiring interactive confirmation).

---

## 5. Strict Governance on Destructive Database Operations

### 5.1 Strictly Unauthorized Operations
The following operations are **PROHIBITED** without prior, explicit Owner authorization:
- `DROP DATABASE` or `DROP SCHEMA` on any non-local database environment.
- Truncating or deleting tables in staging or production environments.
- Modifying or clearing `alembic_version` on existing active clusters.
- Modifying connection strings in `backend/migrations/env.py` to bypass the Target Safety Guard.

### 5.2 Development vs Staging Environments
- **Local Dev / Test Environment:** Authorized for full clean-slate provisioning from scratch upon P0.6-E implementation kickoff.
- **Staging / CI Environment:** Requires target database connection registration in `env.py` allowlist authorized by the Owner.
