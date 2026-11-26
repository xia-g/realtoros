# MEMBERSHIP_R5_PREFLIGHT_REPORT

**Task:** P0.6-MEMBERSHIP-R5 — Clean PostgreSQL Bootstrap & Canonical Membership Acceptance  
**Phase:** Phase A — Environment and Safety Preflight  
**Repository:** `/home/xiag/real-estate-os`  
**Branch:** `master`  
**HEAD:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Dirty tree:** 408 entries (preserved)  
**Date:** 2026-11-25  
**Architecture authority:** ADR-054  
**Canonical DDL:** `backend/migrations/ddl/canonical_schema_bootstrap.sql`

---

## 1. Environment Verification

| Check | Result |
|-------|--------|
| PostgreSQL client version | `psql (PostgreSQL) 17.10 (Ubuntu 17.10-0ubuntu0.25.10.1)` |
| PostgreSQL server version | `PostgreSQL 17.10 (Ubuntu 17.10-0ubuntu0.25.10.1) on x86_64-pc-linux-gnu` |
| Server version matches expected 17.10 | **YES** |
| Git HEAD | `faabf30fe6fead08088f83ba971ba4d154b3e109` |
| Branch | `master` |
| Dirty tree count | 408 entries |
| Bootstrap file SHA-256 | `d121bdd8db57d4cdace669d51d91c4cf3415b20ca3472c3b559e6bf86e695ff2` |
| Disk space (/tmp) | 61G available |
| Disk space (/home/xiag) | 343G available |

---

## 2. Database Inventory

Existing databases (read-only `\l`):

| Database | Owner |
|----------|-------|
| `postgres` | postgres |
| `realtoros` | realtoros (development DB) |
| `realtoros_test_mig` | realtoros |
| `nextcloud` | postgres |
| `spcnn` | postgres |
| `verify_test` | postgres |
| `verify_test2` | postgres |
| `verify_db` | postgres |
| `verify_migration` | postgres |
| `verify_check` | postgres |
| `/tmp/hermes-verify-db.ROiZs0` | postgres (stale socket) |
| `/tmp/hermes-verify-L4fCuh` | postgres (stale socket) |

**Development database:** `realtoros` (owned by `realtoros`) — strictly read-only in this task.

**Connection mechanism:** TCP `127.0.0.1:5432`, user `realtoros`, password from `.env`.

**Database creation capability:** `realtoros` user can `CREATE DATABASE` (verified).

---

## 3. Disposable Database Created

| Property | Value |
|----------|-------|
| Name | `realtoros_membership_r5_verify` |
| Owner | `realtoros` |
| Creation method | `CREATE DATABASE` via `psql -h 127.0.0.1 -U realtoros -d postgres` |
| Status | Created, empty |
| Socket | `/var/run/postgresql/.s.PGSQL.5432` (TCP 127.0.0.1:5432) |

Stale socket entries `/tmp/hermes-verify-L4fCuh` and `/tmp/hermes-verify-db.ROiZs0` were NOT reused (servers not running).

---

## 4. Safety Confirmation

| Prohibited action | Confirmed not performed |
|-------------------|------------------------|
| DDL/DML against development database `realtoros` | Not performed |
| Production database access | Not attempted |
| Dropping/truncating/renaming existing tables | Not performed |
| Running bootstrap against development database | Not performed |
| Git commit/push/reset/checkout/rebase | Not performed |
| M6/M7 work | Not started |

---

## 5. Bootstrap File

| Property | Value |
|----------|-------|
| Path | `backend/migrations/ddl/canonical_schema_bootstrap.sql` |
| SHA-256 | `d121bdd8db57d4cdace669d51d91c4cf3415b20ca3472c3b559e6bf86e695ff2` |
| Baseline migration | `backend/migrations/versions/001_canonical_schema_baseline.py` (executes same DDL via `conn.execute(sa.text(ddl_sql))`) |

---

## 6. Phase A Verdict

**PREFLIGHT PASS** — PostgreSQL 17.10 confirmed, disposable database created, git baseline preserved, all safety checks passed.

---

**Next action:** Phase B — execute clean canonical bootstrap against `realtoros_membership_r5_verify`.
