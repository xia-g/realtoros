# B02_P1_PHASE4_P4_05_2C_R2_OWNER_DECISION_AND_EXECUTION_PLAN.md

## Section 1 — Executive Summary

This document consolidates the nine owner decisions (D-01 through D-09) required to unblock P4-05.2C staging execution and prepares an implementation-ready execution plan.

This is a planning and evidence-verification task only. No infrastructure is provisioned, no database is connected, no migration is executed, no canary is started, no Git mutation occurs.

P4-05.2C-1 remains BLOCKED. P4-05.2C-2 remains BLOCKED. Production remains NOT AUTHORIZED.

---

## Section 2 — Accepted Evidence Baseline

| Document | SHA-256 | Verdict |
|----------|---------|---------|
| P4-05.2B-AR1 | `9626e43b4ac9cd3296657ed93fa57f97e9610b338858bf2e72ec68d4518e9fdb` | PASS |
| P4-05.2C-1 BLOCKED report | `23918fc64565431bdb454524bff5aa899655dd0e90e9917e3cd70dc11bfe8ce0` | BLOCKED |
| P4-05.2C-R1 Readiness Design | `a2444361d98edd0b56305dd6c63d3a4797c92256aee82516eeca964c214e7122` | READY FOR OWNER DECISION |

Repository baseline: HEAD `faabf30fe6fead08088f83ba971ba4d154b3e109`, branch `master`, 73 tracked modifications preserved.

---

## Section 3 — Owner Decision Register (D-01 through D-09)

### D-01 — Separate Staging PostgreSQL Instance

| Attribute | Value |
|-----------|-------|
| Decision ID | D-01 |
| Title | Provision separate staging PostgreSQL instance |
| Proposed decision | APPROVE |
| Status | PENDING OWNER APPROVAL |
| Technical dependencies | None (prerequisite for all downstream decisions) |
| Unresolved evidence | Staging hardware/VM allocation, PostgreSQL version (17.x), data directory path, socket directory path, port assignment |
| Acceptance criteria | Separate PostgreSQL process running; data directory distinct from production (`/var/lib/postgresql/17/main`) and disposable (`/tmp/hermes-p03-pg-GedB/data`); socket directory distinct; port distinct from 5432 and 55450; database named `realtoros_staging`; user distinct from `realtoros` and `postgres` |
| Abort conditions | Any shared resource with production (same port, same socket dir, same data directory, same database name); TCP exposure to external networks |
| Required independent verification | Infrastructure team confirms staging instance is isolated from production |

### D-02 — Dedicated Staging DSN

| Attribute | Value |
|-----------|-------|
| Decision ID | D-02 |
| Title | Dedicated staging DSN configuration |
| Proposed decision | APPROVE WITH CONDITIONS |
| Conditions | DSN must be demonstrably distinct from production (`127.0.0.1:5432/realtoros`) and disposable (`/tmp/hermes-p03-pg-GedB/sock:55450/realtoros_mig`) |
| Status | PENDING OWNER APPROVAL |
| Technical dependencies | D-01 (staging instance must exist first) |
| Unresolved evidence | Exact staging socket path or host:port; staging database name; staging user credentials; staging-specific environment variable names |
| Acceptance criteria | Staging DSN resolves to staging instance only; production DSN rejected by DSN guard; disposable DSN rejected by DSN guard; no credential disclosure in logs or reports |
| Abort conditions | Staging DSN matches production or disposable target; credentials exposed in any output |
| Required independent verification | DSN guard rejection test for production and disposable targets |

### D-03 — Migration Manifest 069 → 070

| Attribute | Value |
|-----------|-------|
| Decision ID | D-03 |
| Title | Approve migration manifest for staging execution |
| Proposed decision | APPROVE WITH CONDITIONS |
| Conditions | Verify migration contents, dependencies, tracking status, and compatibility before execution |
| Status | PENDING OWNER APPROVAL |
| Technical dependencies | D-01, D-02 (staging instance and DSN must exist) |
| Unresolved evidence | Migration file contents (069, 070) reviewed for DDL correctness; dependency chain verified (069 → 070 → head); Git tracking status (both untracked); compatibility with staging schema at head 068 |
| Acceptance criteria | Migration 069 adds `canary_batch_id UUID NULL` and `is_synthetic BOOLEAN NOT NULL DEFAULT false` to `accounting.accounting_event` with partial indexes; Migration 070 creates `accounting.event_identity_reservation` with `UNIQUE(event_fingerprint, scope)`; both run transactionally; downgrade paths verified; post-migration schema matches expected state |
| Abort conditions | Migration DDL incompatible with staging schema; non-transactional DDL that could partially apply; missing downgrade path; schema verification failure after execution |
| Required independent verification | Independent SQL review of both migration files; dependency chain validation against alembic version history |

### D-04 — Rollback/Recovery Plan

| Attribute | Value |
|-----------|-------|
| Decision ID | D-04 |
| Title | Approve rollback and recovery procedure |
| Proposed decision | APPROVE WITH CONDITIONS |
| Conditions | Validate backup restoration and recovery assumptions on disposable infrastructure |
| Status | PENDING OWNER APPROVAL |
| Technical dependencies | D-01 (staging instance); D-05 (backup procedure) |
| Unresolved evidence | Backup integrity verification method; restore procedure tested on disposable DB; recovery decision tree validated; maximum acceptable recovery time confirmed |
| Acceptance criteria | `pg_dump` backup of staging schema+data taken pre-migration; backup verified via `pg_restore --list`; restore procedure documented and tested; partial migration handling defined; abort criteria defined; maximum acceptable recovery time ≤ 30 minutes (proposed) |
| Abort conditions | Backup cannot be restored; restore exceeds maximum acceptable time; data integrity verification fails after restore |
| Required independent verification | Backup/restore drill executed on disposable infrastructure (read-only verification of procedure, no staging mutation) |

### D-05 — Pre-Migration Backup

| Attribute | Value |
|-----------|-------|
| Decision ID | D-05 |
| Title | Approve pre-migration backup requirement |
| Proposed decision | APPROVE |
| Conditions | Require verified backup and restore test before staging migration |
| Status | PENDING OWNER APPROVAL |
| Technical dependencies | D-01 (staging instance) |
| Unresolved evidence | Backup storage location (separate from PostgreSQL data directory); backup retention policy; verification commands |
| Acceptance criteria | `pg_dump` of staging database executed before any migration; backup file integrity confirmed (`pg_restore --list` returns entries); backup stored on separate filesystem; restore test confirms data matches |
| Abort conditions | Backup fails; backup integrity check fails; restore test fails |
| Required independent verification | Backup file checksums recorded; restore test output captured |

### D-06 — DSN Guard Allowlist Change

| Attribute | Value |
|-----------|-------|
| Decision ID | D-06 |
| Title | Update DSN guard allowlist to include staging target |
| Proposed decision | APPROVE WITH CONDITIONS |
| Conditions | Permit only an exact staging target identity; preserve fail-closed production rejection |
| Status | PENDING OWNER APPROVAL |
| Technical dependencies | D-02 (staging DSN must be defined first) |
| Unresolved evidence | Exact staging socket path/host:port for allowlist entry; confirmation that production target remains rejected; confirmation that disposable target remains rejected |
| Acceptance criteria | `dsn_guard.py` allowlist contains staging target only (plus existing disposable for tests); production DSN (`127.0.0.1:5432/realtoros`) raises `DSNGuardError`; disposable DSN raises `DSNGuardError` for staging operations; fail-closed behavior preserved for malformed/unparseable DSNs |
| Abort conditions | Production DSN accepted by guard; disposable DSN accepted for staging; guard bypassed or weakened |
| Required independent verification | Connection attempt to production DSN raises `DSNGuardError`; connection attempt to staging DSN succeeds; connection attempt to disposable DSN raises `DSNGuardError` |

### D-07 — Canary Budget

| Attribute | Value |
|-----------|-------|
| Decision ID | D-07 |
| Title | Approve finite canary execution budget |
| Proposed decision | APPROVE WITH CONDITIONS |
| Conditions | Define exact error-rate denominator, observation window, duplicate-event threshold, DLQ threshold, retry budget, and tenant/company scope |
| Status | PENDING OWNER APPROVAL |
| Technical dependencies | D-03 (migration manifest approved); D-06 (DSN guard updated for staging) |
| Unresolved evidence | Error-rate denominator (total events processed vs. attempted); observation window (rolling vs. cumulative); duplicate-event threshold (any duplicate = abort, or N duplicates); DLQ threshold (N events in DLQ); retry budget (max retries per event); tenant/company scope (canary batch only vs. specific companies) |
| Acceptance criteria | Maximum 1,000 total events; maximum batch size 50; maximum duration 60 minutes; one worker process; 5% error-rate abort threshold; duplicate-event abort on any duplicate; DLQ abort at 10 events; retry budget of 3 per event; canary scope limited to `canary_batch_id` filter; normal workers excluded from canary events; canary workers excluded from normal events |
| Abort conditions | Any duplicate event created; normal worker consumes canary event; canary worker consumes normal event; error rate exceeds threshold; DLQ threshold exceeded; execution budget exceeded |
| Required independent verification | Canary configuration validated against `ExecutionBudget` class; budget enforcement tested on disposable DB |

### D-08 — Canary Execution Authorization

| Attribute | Value |
|-----------|-------|
| Decision ID | D-08 |
| Title | Authorize controlled staging canary execution |
| Proposed decision | DEFER |
| Conditions | Requires successful staging migration and independent acceptance |
| Status | DEFERRED |
| Technical dependencies | D-01 through D-07 all approved; P4-05.2C-1 migration verification PASS; independent post-migration audit PASS |
| Unresolved evidence | Canary batch ID; exact canary configuration values; monitoring dashboards; stop conditions |
| Acceptance criteria | Migration verification PASS; DSN guard enforcement verified; canary batch isolation verified; event budget limits verified; lease fencing verified; DLQ cutoff verified; idempotency protections verified; monitoring and stop conditions confirmed |
| Abort conditions | Any safety invariant violation during execution; budget exceeded; batch isolation failure; fencing invariant failure; DLQ cutoff bypass |
| Required independent verification | Independent canary acceptance review before execution authorization |

### D-09 — Git Tracking Status for Migrations 069/070

| Attribute | Value |
|-----------|-------|
| Decision ID | D-09 |
| Title | Determine Git tracking status for migration files |
| Proposed decision | DEFER |
| Conditions | Produce separate source-control integrity proposal; do not stage or commit |
| Status | DEFERRED |
| Technical dependencies | None |
| Unresolved evidence | Whether migrations should be committed to version control or remain untracked; impact on deployment reproducibility; alembic version table consistency |
| Acceptance criteria | Source-control integrity proposal documents tracking decision; if committed, migration files added to `backend/migrations/versions/`; if untracked, deployment process references them explicitly |
| Abort conditions | Migration files committed without owner approval; untracked migrations lost during deployment |
| Required independent verification | Source-control review of migration tracking implications |

---

## Section 4 — Dependency Graph

```
D-01 (Staging PostgreSQL)
    │
    ├─► D-02 (Staging DSN)
    │       │
    │       ├─► D-03 (Migration Manifest)
    │       │       │
    │       │       ├─► D-06 (DSN Guard Allowlist)
    │       │       │
    │       │       └─► P4-05.2C-1 Staging Migration
    │       │               │
    │       │               ├─► D-05 (Pre-Migration Backup)
    │       │               │
    │       │               └─► D-04 (Rollback/Recovery)
    │       │                       │
    │       │                       └─► Independent Post-Migration Audit
    │       │                               │
    │       │                               └─► P4-05.2C-1 VERIFICATION PASS
    │       │                                       │
    │       │                                       └─► D-07 (Canary Budget)
    │       │                                               │
    │       │                                               └─► D-08 (Canary Execution)
    │       │                                                       │
    │       │                                                       └─► P4-05.2C-2 CANARY EXECUTION
    │       │                                                               │
    │       │                                                               └─► Canary Acceptance Review
    │       │
    │       └─► D-09 (Git Tracking Status) — independent, no dependency
    │
    └─► D-09 (Git Tracking Status) — independent, no dependency
```

### Critical Path

1. D-01 → D-02 → D-03 → D-06 → P4-05.2C-1 Migration → Independent Audit → D-07 → D-08 → P4-05.2C-2 Canary

### Parallel/Independent Tracks

- D-04 (Rollback/Recovery) — depends on D-01, D-05; can proceed in parallel with D-03
- D-05 (Pre-Migration Backup) — depends on D-01; can proceed in parallel with D-03
- D-09 (Git Tracking) — no dependencies; can proceed at any time

---

## Section 5 — Execution Sequence

| Order | Task | Requires Owner Authorization | Dependencies | Abort Conditions |
|-------|------|------------------------------|--------------|------------------|
| 1 | Staging infrastructure provisioning | Yes (D-01) | None | Staging not isolated from production |
| 2 | Staging identity and DSN verification | Yes (D-02) | D-01 | Staging DSN matches production or disposable |
| 3 | Migration manifest approval | Yes (D-03) | D-01, D-02 | Migration DDL incompatible; downgrade missing |
| 4 | DSN guard change review | Yes (D-06) | D-02 | Production DSN accepted by guard |
| 5 | Backup and restore verification | Yes (D-05) | D-01 | Backup cannot be restored; integrity check fails |
| 6 | Staging migration execution | Yes (D-03, D-04, D-05, D-06) | Tasks 1-5 | Migration fails; verification fails |
| 7 | Independent post-migration audit | Yes (independent review) | Task 6 | Schema verification fails; data integrity fails |
| 8 | Canary configuration approval | Yes (D-07) | Task 7 PASS | Budget limits not defined; thresholds not set |
| 9 | Separate canary authorization | Yes (D-08) | Task 8 | Any safety invariant not verified |
| 10 | Controlled canary execution | Yes (D-08) | Task 9 | Any abort condition triggered |
| 11 | Canary acceptance review | Yes (independent review) | Task 10 | Canary metrics exceed thresholds |

**Tasks requiring separate owner authorization:** 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11 — all tasks require explicit owner authorization. No task proceeds without approval.

---

## Section 6 — Technical Acceptance Criteria

### Migration Acceptance (P4-05.2C-1)

| Criterion | Verification Method | Pass/Fail |
|-----------|--------------------|-----------|
| Migration 069 applied | `alembic_version` shows `069_canary_event_columns` after step 1 | |
| Migration 070 applied | `alembic_version` shows `070_event_identity_reservation` after step 2 | |
| `canary_batch_id` column present | `information_schema.columns` query | |
| `is_synthetic` column present | `information_schema.columns` query | |
| Partial index `idx_event_canary_batch` present | `pg_indexes` query | |
| Partial index `idx_event_normal_claim` present | `pg_indexes` query | |
| `event_identity_reservation` table exists | `information_schema.tables` query | |
| `UNIQUE(event_fingerprint, scope)` constraint present | `pg_constraint` query | |
| Indexes on reservation table present | `pg_indexes` query | |
| Existing accounting data intact | Row-count spot checks match pre-migration backup | |
| Normal/canary isolation verified | Query with `is_synthetic` filter returns correct rows | |
| Worker compatibility | `get_worker_pool()` connects to staging DSN only | |

### Canary Acceptance (P4-05.2C-2)

| Criterion | Verification Method | Pass/Fail |
|-----------|--------------------|-----------|
| Total events ≤ 1,000 | Counter from `ExecutionBudget` | |
| Batch size ≤ 50 | `ACCOUNTING_WORKERS_BATCH_SIZE` | |
| Duration ≤ 60 minutes | Wall-clock from start to stop | |
| Worker count = 1 | Process list check | |
| Error rate ≤ 5% | Failed events / total processed | |
| Duplicate events = 0 | `COUNT(*)` grouped by `event_fingerprint` > 1 | |
| DLQ events ≤ 10 | `get_dlq_events()` count | |
| Normal workers excluded from canary | `is_synthetic = true` events not claimed by normal workers | |
| Canary workers excluded from normal | `is_synthetic = false` events not claimed by canary workers | |
| Budget never exceeded | `ExecutionBudget.reserve()` returns `reserved=False` at limit | |

---

## Section 7 — Rollback Gates

| Gate | Condition | Action on Failure |
|------|-----------|-------------------|
| G-01 | Pre-migration backup verified | Do not proceed to migration |
| G-02 | Migration 069 applied successfully | Do not proceed to migration 070 |
| G-03 | Migration 070 applied successfully | Do not declare migration complete |
| G-04 | Post-migration schema verification PASS | Do not proceed to canary |
| G-05 | Independent post-migration audit PASS | Do not approve canary budget |
| G-06 | Canary budget limits verified | Do not start canary |
| G-07 | Canary execution safety invariants verified | Do not start canary |
| G-08 | Canary event duplication = 0 | Abort canary immediately |
| G-09 | Canary error rate ≤ 5% | Abort canary immediately |
| G-10 | Canary DLQ events ≤ 10 | Abort canary immediately |

### Rollback Procedure (if any gate fails)

1. Stop staging accounting workers immediately
2. Restore staging database from pre-migration backup (`pg_restore`)
3. Verify `alembic_version` matches pre-migration head
4. Verify data integrity (row-count spot checks)
5. Document failure and root cause
6. Owner decision: retry migration, forward-fix, or abandon

---

## Section 8 — Canary Budget Specification

| Parameter | Value | Rationale |
|-----------|-------|-----------|
| Maximum total events | 1,000 | Sufficient for validation; bounded to prevent runaway |
| Maximum batch size | 50 | Matches `ACCOUNTING_WORKERS_BATCH_SIZE` default; bounded 1-500 |
| Maximum execution duration | 60 minutes | Sufficient for 1,000 events at batch 50; hard stop |
| Maximum retries per event | 3 | Matches `DEFAULT_RETRY` configuration |
| Maximum concurrent workers | 1 | Single-process topology per `validate_accounting_worker_topology()` |
| Error-rate abort threshold | 5% of total processed events | Above this, abort and investigate |
| Error-rate denominator | Total events attempted (claimed) | All events that entered processing |
| Observation window | Cumulative for entire canary run | No window reset during execution |
| Duplicate-event abort threshold | Any duplicate (> 0) | Immediate abort — indicates idempotency failure |
| DLQ abort threshold | 10 events | Above this, abort and investigate |
| Retry budget | 3 retries per event | After 3 failed attempts, event goes to DLQ |
| Tenant/company scope | Canary batch only (`canary_batch_id` filter) | Prevents normal worker consumption |
| Allowed event types | `bank_inflow`, `bank_outflow`, `sale`, `purchase`, `client_payment`, `agent_commission`, `refund`, `transfer`, `manual` | Matches `create_canary.py` choices |
| Monitoring interval | 30 seconds | Frequent enough to detect issues early |
| Reporting frequency | Every 100 events or 5 minutes | Regular progress visibility |

### Budget Enforcement Mechanism

The `ExecutionBudget` class (`execution_budget.py`) enforces atomic reservation:
- `INSERT ... ON CONFLICT DO NOTHING` on `accounting.execution_budget_reservation(scope, event_id)`
- Scope = `canary_batch_id` (isolated from normal scope)
- When `max_total_events` reached, `reserve()` returns `reserved=False` and worker loop stops

---

## Section 9 — Independent Review Requirements

| Review | Reviewer | Timing | Output |
|--------|----------|--------|--------|
| Migration SQL review | Database Infrastructure Architect | Before migration | Written approval of DDL correctness |
| DSN guard change review | Security Engineer | Before staging connection | Confirmation of fail-closed behavior |
| Backup/restore drill | Release Engineer | Before migration | Successful restore test on disposable DB |
| Post-migration audit | Independent auditor (not migration executor) | After migration | Schema + data integrity verification |
| Canary configuration review | Release Engineer + Security Engineer | Before canary | Budget limits and thresholds approved |
| Canary acceptance review | Independent auditor | After canary | Metrics within thresholds; no safety violations |

---

## Section 10 — Explicit Owner Authorization Checkpoints

| Checkpoint | Decision | Required Before |
|------------|----------|-----------------|
| CP-01 | D-01: Provision staging PostgreSQL | Task 1 |
| CP-02 | D-02: Approve staging DSN | Task 2 |
| CP-03 | D-03: Approve migration manifest | Task 3 |
| CP-04 | D-06: Update DSN guard allowlist | Task 4 |
| CP-05 | D-05: Approve pre-migration backup | Task 5 |
| CP-06 | D-04: Approve rollback plan | Task 6 |
| CP-07 | Independent post-migration audit PASS | Task 7 |
| CP-08 | D-07: Approve canary budget | Task 8 |
| CP-09 | D-08: Authorize canary execution | Task 9 |
| CP-10 | Canary acceptance review PASS | Task 11 |

**No task proceeds without the corresponding checkpoint approval.**

---

## Section 11 — Explicit Non-Authorizations

The following are **NOT AUTHORIZED** by this document:

- Infrastructure provisioning (no servers, databases, or services may be created)
- Database mutation (no `CREATE`, `ALTER`, `DROP`, `INSERT`, `UPDATE`, `DELETE` on any database)
- Migration execution (no `alembic upgrade`, no SQL DDL)
- Deployment (no application deployment)
- Canary execution (no worker processes, no event processing)
- Production access (no connection to `127.0.0.1:5432/realtoros`)
- Git mutations (no commit, push, reset, checkout, stash, clean, restore)
- Modification of `.env` or `.env.backup.stg01`
- Modification of DSN guard configuration
- External production service access

---

## Section 12 — Final Verdict

**READY FOR OWNER APPROVAL**

All nine decisions (D-01 through D-09) are documented with proposed decisions, conditions, dependencies, acceptance criteria, abort conditions, and required independent verification. The execution plan is ordered with explicit owner authorization checkpoints at every step.

**Current Status (unchanged):**
- P4-05.2C-1 Staging Migration: **BLOCKED** (pending owner decisions D-01 through D-07)
- P4-05.2C-2 Staging Canary: **BLOCKED** (pending C-1 pass + D-08)
- Production: **NOT AUTHORIZED**

**Proposed decisions are NOT granted authorization.** Each requires explicit owner approval before the corresponding execution step proceeds.

---

## Section 13 — SHA-256

**Report SHA-256:** to be calculated after final write

**Referenced evidence:**
- P4-05.2B-AR1: `9626e43b4ac9cd3296657ed93fa57f97e9610b338858bf2e72ec68d4518e9fdb`
- P4-05.2C-1 BLOCKED: `23918fc64565431bdb454524bff5aa899655dd0e90e9917e3cd70dc11bfe8ce0`
- P4-05.2C-R1 Readiness Design: `a2444361d98edd0b56305dd6c63d3a4797c92256aee82516eeca964c214e7122`

**Automation test collection errors:** 51 collection errors in `backend/tests/unit/automation/` due to pre-existing psycopg2/asyncpg driver mismatch — recorded as a separate environment issue, unrelated to P4-05.2B/P4-05.2C scope.

**MCP governance exception:** Retained. `MCP SYNCHRONIZATION = BLOCKED — NO DOCUMENTED WRITE INTERFACE`. No bypass of documented MCP write restrictions.