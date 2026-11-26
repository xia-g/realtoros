# B02_P1_PHASE4_P4_05_2C_R1_STAGING_READINESS_REMEDIATION_DESIGN.md

## Section 1 — Executive Summary

This document is a read-only investigation and readiness-design task resolving the blockers that prevented safe staging execution of P4-05.2C (staging migration + staging canary).

P4-05.2C-1 was previously BLOCKED because:
1. No separate staging database exists (only production `127.0.0.1:5432/realtoros` and disposable `/tmp/hermes-p03-pg-GedB/sock:55450/realtoros_mig`).
2. `.env.backup.stg01` points to the production DSN.
3. No authoritative P4-05.2C migration manifest exists.
4. No rollback plan exists.
5. No canary budget configuration exists.

This document proposes a staging readiness design. No infrastructure is provisioned, no database is mutated, no migration is executed, no worker or canary is started. The design awaits explicit owner decisions before any mutation.

**Final Verdict:** `READY FOR OWNER DECISION` — all unresolved decisions are explicitly listed.

---

## Section 2 — Existing Environment Facts

### 2.1 Repository State (Verified Read-Only)

| Attribute | Value |
|-----------|-------|
| HEAD | `faabf30fe6fead08088f83ba971ba4d154b3e109` |
| Branch | `master` |
| Tracked modifications | 73 files |
| Untracked files | ~125 files |
| Staged changes | 0 |
| Stash `4423c312...` | Confirmed exists (from `feature/knowledge-timeline-v1`) |

### 2.2 PostgreSQL Instances (Read-Only Observation)

| Instance | Host | Port | Database | User | Data Directory | Purpose |
|----------|------|------|----------|------|----------------|---------|
| Production | `127.0.0.1` | 5432 | `realtoros` | `realtoros` | `/var/lib/postgresql/17/main` | Production (system process) |
| Disposable | `/tmp/hermes-p03-pg-GedB/sock` | 55450 | `realtoros_mig` | `postgres` | `/tmp/hermes-p03-pg-GedB/data` | Isolated test cluster |

**No third PostgreSQL process exists.** There is no separate staging database.

### 2.3 Migration Files (Untracked, Read-Only)

| File | Revision | down_revision | Git Status | Applied to Disposable DB |
|------|----------|---------------|------------|-------------------------|
| `backend/migrations/versions/069_canary_event_columns.py` | `069_canary_event_columns` | `068_backfill_company_tax_regimes` | `??` (untracked) | Yes |
| `backend/migrations/versions/070_event_identity_reservation.py` | `070_event_identity_reservation` | `069_canary_event_columns` | `??` (untracked) | Yes (current head) |

**alembic_version on disposable DB:** `070_event_identity_reservation`

### 2.4 DSN Guard Configuration (Read-Only)

File: `backend/accounting/orchestrator/dsn_guard.py`

**ALLOWED_TARGETS:**
- `AllowedTarget(host="/tmp/hermes-p03-pg-GedB/sock", port=55450, database="realtoros_mig")`

This is a single-entry allowlist. Any DSN not matching exactly this host:port:database combination raises `DSNGuardError`.

**Connection factories using the guard:**
- `backend/accounting/db/pool.py` — `get_pool()` calls `validate_or_fail(dsn, "API pool")`
- `backend/accounting/orchestrator/create_canary.py` — `validate_dsn()` validates against disposable target
- `backend/accounting/orchestrator/run_worker.py` — `validate_dsn()` validates against disposable target
- `backend/accounting/orchestrator/verify_decision.py` — `validate_dsn()` validates against disposable target

### 2.5 Accepted Baseline References

| Document | SHA-256 | Verdict |
|----------|---------|---------|
| P4-05.2B-AR1 | `9626e43b4ac9cd3296657ed93fa57f97e9610b338858bf2e72ec68d4518e9fdb` | PASS |
| P4-05.2B-R4 | `65b0ecf03caa1acd1fcb40681cb1ff023896f6b82fa4268f66b49b829a419efe` | PASS |
| P4-05.2C-1 BLOCKED report | `23918fc64565431bdb454524bff5aa899655dd0e90e9917e3cd70dc11bfe8ce0` | BLOCKED |

**MCP governance exception:** `MCP SYNCHRONIZATION = BLOCKED — NO DOCUMENTED WRITE INTERFACE` (accepted by owner).

---

## Section 3 — Blocker Analysis

| Blocker | Description | Severity | Resolution Required |
|---------|-------------|----------|-------------------|
| B-01 | No separate staging database | Critical | Provision staging PostgreSQL instance |
| B-02 | `.env.backup.stg01` points to production DSN | Critical | Confirm staging DSN is separate; do not use this file for staging |
| B-03 | No P4-05.2C migration manifest | Critical | Owner must approve migration manifest |
| B-04 | No rollback plan | Critical | Owner must approve rollback procedure |
| B-05 | No canary budget configuration | High | Owner must approve finite canary limits |
| B-06 | Migrations 069/070 untracked | Medium | Owner must decide whether to track or exclude |

---

## Section 4 — Staging Infrastructure Specification (Workstream A)

### 4.1 PostgreSQL Deployment Requirements

| Parameter | Specification |
|-----------|---------------|
| Database engine | PostgreSQL 17.x |
| Deployment mode | Standalone (not Docker) per project convention |
| Data directory | Separate from production (`/var/lib/postgresql/17/main`) — e.g. `/var/lib/postgresql/staging/17/main` |
| Socket directory | Separate from production — e.g. `/tmp/staging-pg/sock` |
| TCP port | Separate from production (5432) — e.g. 55451 or other non-5432 port |
| Listen address | Unix socket only (no TCP) OR `127.0.0.1` only |
| Authentication | Trust or password (not production credentials) |
| Database name | `realtoros_staging` (not `realtoros`, not `realtoros_mig`) |
| User | Staging-specific user (not `realtoros`, not `postgres`) |

### 4.2 Isolation from Production

| Isolation Dimension | Requirement |
|---------------------|-------------|
| Process | Separate PostgreSQL process (different PID, different data directory) |
| Port | Non-5432 port; no conflict with production |
| Socket | Separate socket directory |
| Database | `realtoros_staging`, not `realtoros` |
| Credentials | Staging-specific user/password, not production |
| Network | Loopback only (127.0.0.1) or Unix socket; no external exposure |
| Backup | Separate backup target from production |

**Explicitly prohibited:** Using `127.0.0.1:5432/realtoros` as staging.

### 4.3 Separate Credentials and Database Identity

| Identity | Production | Staging (Proposed) |
|----------|------------|---------------------|
| Host | `127.0.0.1` | `127.0.0.1` (loopback only) or Unix socket |
| Port | 5432 | e.g. 55451 |
| Database | `realtoros` | `realtoros_staging` |
| User | `realtoros` | `realtoros_staging` (new user) |
| Password | Production secret (not exposed) | Staging secret (separate) |

### 4.4 Backup and Restore Requirements

| Requirement | Specification |
|-------------|---------------|
| Pre-migration backup | `pg_dump` of `realtoros_staging` schema + data before any migration |
| Backup verification | `pg_restore --list` to confirm backup integrity; row-count spot checks |
| Restore procedure | Stop staging workers → `dropdb` → `createdb` → `pg_restore` → verify alembic_version |
| Backup retention | Minimum 1 pre-migration backup + 1 post-migration backup |
| Backup storage | Separate filesystem from PostgreSQL data directory |

### 4.5 Access Control

| Access Type | Requirement |
|-------------|-------------|
| Application | DSN via staging-specific environment variables |
| Admin | Staging-specific superuser or owner of `realtoros_staging` |
| Production access | Strictly prohibited from staging configuration |
| Monitoring | Read-only metrics query access |

### 4.6 Connection-Pool Configuration

| Parameter | Staging Value | Rationale |
|-----------|---------------|-----------|
| Pool min size | 2 | Bounded, minimal connections |
| Pool max size | 10 | Prevent connection exhaustion |
| Command timeout | 30s | Fail-fast on slow queries |
| DSN validation | Fail-closed via `dsn_guard.py` allowlist | Only staging target accepted |

### 4.7 Operational Ownership

| Responsibility | Owner |
|----------------|-------|
| Infrastructure provisioning | Infrastructure team / project owner |
| Migration execution | Release engineer (after manifest approval) |
| Canary execution | Release engineer (after budget approval) |
| Monitoring | Observability team |
| Rollback decision | Project owner |

---

## Section 5 — Proposed Migration Manifest (Workstream B)

### 5.1 Migration Investigation Findings

| Question | Answer |
|----------|--------|
| Are both migrations required? | Yes — 069 adds canary columns; 070 adds reservation table with UNIQUE constraint |
| Dependency order | 069 → 070 (070's `down_revision` is `069_canary_event_columns`) |
| Exact identifiers | `069_canary_event_columns`, `070_event_identity_reservation` |
| Git tracking status | Both untracked (`??`) |
| DDL characteristics | 069: ALTER TABLE + partial indexes (online, no long locks); 070: CREATE TABLE + indexes (online) |
| Safe to rerun? | No — `op.create_table` would fail if table exists; `ALTER TABLE ADD COLUMN IF NOT EXISTS` is idempotent |
| Transactional? | Yes — Alembic wraps migrations in a transaction by default |
| Post-migration schema | `accounting.accounting_event` has `canary_batch_id UUID NULL` and `is_synthetic BOOLEAN NOT NULL DEFAULT false`; `accounting.event_identity_reservation` exists with `UNIQUE(event_fingerprint, scope)` |

### 5.2 Proposed Manifest (For Owner Review)

```
P4-05.2C-1 Staging Migration Manifest

Approved Migration Set:
  1. 069_canary_event_columns (down_revision: 068_backfill_company_tax_regimes)
     - Adds canary_batch_id UUID NULL, is_synthetic BOOLEAN NOT NULL DEFAULT false to accounting.accounting_event
     - Adds partial index idx_event_canary_batch (is_synthetic=true AND canary_batch_id IS NOT NULL)
     - Adds partial index idx_event_normal_claim (is_synthetic=false OR IS NULL)
  
  2. 070_event_identity_reservation (down_revision: 069_canary_event_columns)
     - Creates accounting.event_identity_reservation (non-partitioned)
     - UNIQUE(event_fingerprint, scope) constraint
     - Indexes on event_fingerprint and scope

Execution order: 069 → 070
Target: Staging database (separate from production and disposable)
Pre-requisite: Staging database at alembic head 068 (or earlier approved head)
```

**NOT EXECUTED** — awaiting owner review and approval.

### 5.3 Migration DDL Summary (Read-Only Inspection)

**069_canary_event_columns:**
```sql
ALTER TABLE accounting.accounting_event
  ADD COLUMN IF NOT EXISTS canary_batch_id UUID NULL,
  ADD COLUMN IF NOT EXISTS is_synthetic BOOLEAN NOT NULL DEFAULT false;

CREATE INDEX idx_event_canary_batch
  ON accounting.accounting_event (canary_batch_id)
  WHERE is_synthetic = true AND canary_batch_id IS NOT NULL;

CREATE INDEX idx_event_normal_claim
  ON accounting.accounting_event (processing_state, created_at)
  WHERE is_synthetic = false OR is_synthetic IS NULL;
```

**070_event_identity_reservation:**
```sql
CREATE TABLE accounting.event_identity_reservation (
  reservation_id UUID NOT NULL,
  event_fingerprint VARCHAR(64) NOT NULL,
  scope VARCHAR(128) NOT NULL,
  event_id UUID NOT NULL,
  reserved_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  is_current BOOLEAN NOT NULL DEFAULT true,
  PRIMARY KEY (reservation_id),
  UNIQUE (event_fingerprint, scope)
);

CREATE INDEX idx_event_identity_reservation_fingerprint
  ON accounting.event_identity_reservation (event_fingerprint);

CREATE INDEX idx_event_identity_reservation_scope
  ON accounting.event_identity_reservation (scope);
```

---

## Section 6 — DSN Guard Requirements (Workstream C)

### 6.1 Current Approved Disposable Target

| Field | Value |
|-------|-------|
| Host | `/tmp/hermes-p03-pg-GedB/sock` |
| Port | 55450 |
| Database | `realtoros_mig` |

### 6.2 Why Production DSN is Rejected

The `dsn_guard.py` allowlist contains only the disposable socket target. Any attempt to connect to `127.0.0.1:5432/realtoros` (production) raises `DSNGuardError`. This is fail-closed behavior.

### 6.3 Required Staging Target Identity

| Field | Required Value |
|-------|----------------|
| Host | Staging socket path (e.g. `/tmp/staging-pg/sock`) OR `127.0.0.1` |
| Port | Non-5432 port (e.g. 55451) |
| Database | `realtoros_staging` |

**Must NOT match:** `127.0.0.1:5432/realtoros` (production) or `/tmp/hermes-p03-pg-GedB/sock:55450/realtoros_mig` (disposable).

### 6.4 Required Fail-Closed Behavior

| Scenario | Required Behavior |
|----------|-------------------|
| DSN matches staging allowlist | Connection allowed |
| DSN matches production | `DSNGuardError` raised, connection refused |
| DSN matches disposable | `DSNGuardError` raised (disposable is not staging) |
| DSN malformed/unparseable | `DSNGuardError` raised |
| DSN missing required fields | `DSNGuardError` raised |

### 6.5 Tests to Prove Staging/Production Separation

1. Connect to staging DSN → success
2. Connect to production DSN (`127.0.0.1:5432/realtoros`) → `DSNGuardError`
3. Connect to disposable DSN → `DSNGuardError`
4. Alembic `resolve_url()` with staging `ALEMBIC_DATABASE_URL` → staging target accepted
5. Alembic `assert_url_allowed()` with production URL → `_fail()` called

**DO NOT CHANGE THE GUARD** — this is read-only documentation.

---

## Section 7 — Rollback and Recovery Plan (Workstream D)

### 7.1 Pre-Migration Backup Requirements

| Requirement | Specification |
|-------------|---------------|
| Backup tool | `pg_dump` (schema + data) |
| Backup target | Separate filesystem from PostgreSQL data |
| Backup timing | Immediately before migration execution |
| Backup verification | `pg_restore --list` confirms backup integrity; row-count spot checks on key tables |
| Backup retention | Minimum 1 pre-migration + 1 post-migration backup |

### 7.2 Restore Procedure

1. Stop staging accounting workers
2. `dropdb realtoros_staging` (or `DROP SCHEMA accounting CASCADE`)
3. `createdb realtoros_staging`
4. `pg_restore` from pre-migration backup
5. Verify `alembic_version` table shows pre-migration head
6. Verify key table row counts match pre-migration spot checks
7. Restart staging workers

### 7.3 Recovery Decision Tree

```
Migration starts
│
├─ Migration completes successfully
│  └─ Verify schema + constraints → PASS → Proceed to canary
│
├─ Migration fails mid-transaction
│  └─ Alembic rolls back automatically (transactional DDL)
│     └─ Verify alembic_version unchanged → PASS → Retry migration (owner decision)
│
├─ Migration partially applied (non-transactional DDL or crash)
│  └─ Restore from pre-migration backup → Verify → Owner decision on retry
│
└─ Post-migration verification fails
   └─ Restore from pre-migration backup → Owner decision on forward-fix vs rollback
```

### 7.4 Partial Migration Handling

Alembic migrations run inside `context.begin_transaction()`. If a migration statement fails:
- The transaction is rolled back
- `alembic_version` is NOT updated
- Disposable DB remains at previous head

**Exception:** Some PostgreSQL DDL (e.g., certain `ALTER TABLE` operations) cannot run inside a transaction and may partially apply. In that case, restore from backup.

### 7.5 Forward-Fix Criteria

Forward-fix (apply a compensating migration) is acceptable ONLY if:
- The partial change is data-safe (no data loss)
- The compensating migration restores a consistent schema state
- Owner explicitly approves forward-fix

### 7.6 Abort Criteria

Abort and restore from backup if:
- Migration fails with non-transactional DDL error
- Post-migration schema verification fails
- Data integrity checks fail
- Staging workers cannot connect after migration

### 7.7 Data Integrity Verification

| Check | Method |
|-------|--------|
| alembic_version head | `SELECT version_num FROM alembic_version` |
| Reservation table exists | `information_schema.tables` query |
| UNIQUE constraint present | `pg_constraint` query |
| Indexes present | `pg_indexes` query |
| Canary columns present | `information_schema.columns` query |
| Row counts match backup | Spot-check `COUNT(*)` on key tables |

### 7.8 Maximum Acceptable Recovery Time

**Proposed:** 30 minutes (for owner approval)

| Activity | Estimated Time |
|----------|----------------|
| Stop workers | 1 minute |
| Drop/restore database | 5-15 minutes (depending on size) |
| Verify integrity | 5 minutes |
| Restart workers | 1 minute |
| Total | ~12-22 minutes |

---

## Section 8 — Canary Budget Proposal (Workstream E)

### 8.1 Finite Canary Limits

| Limit | Proposed Value | Rationale |
|-------|---------------|-----------|
| Maximum batch size | 50 events | Matches `ACCOUNTING_WORKERS_BATCH_SIZE` default; bounded 1-500 |
| Maximum total events | 1,000 events | Sufficient for validation; bounded to prevent runaway |
| Maximum execution duration | 60 minutes | Sufficient for 1,000 events at batch 50; hard stop |
| Maximum retries per event | 3 | Matches `DEFAULT_RETRY` configuration |
| Maximum concurrent workers | 1 worker process | Single-process topology per `validate_accounting_worker_topology()` |
| Allowed tenant/company scope | Canary batch only (via `canary_batch_id` filter) | Prevents normal worker consumption |
| Allowed event types | `bank_inflow`, `bank_outflow`, `sale`, `purchase`, `client_payment`, `agent_commission`, `refund`, `transfer`, `manual` | Matches `create_canary.py` choices |
| Error-rate abort threshold | 5% of total events | Above this, abort and investigate |
| DLQ abort threshold | 10 events in DLQ | Above this, abort and investigate |
| Duplicate-event abort threshold | Any duplicate event creation | Immediate abort — indicates idempotency failure |

### 8.2 Monitoring and Reporting Requirements

| Metric | Threshold | Action |
|--------|-----------|--------|
| Events processed | Up to 1,000 | Normal operation |
| Events failed | > 5% of processed | Abort canary |
| Events in DLQ | > 10 | Abort canary |
| Duplicate events detected | > 0 | Immediate abort |
| Lease failures | Any stale-worker update | Investigate; abort if recurring |
| Budget exhaustion | 1,000 events reached | Stop canary (expected completion) |

### 8.3 Canary Budget Enforcement

The `ExecutionBudget` class (`execution_budget.py`) enforces atomic reservation via `INSERT ... ON CONFLICT DO NOTHING` on `accounting.execution_budget_reservation(scope, event_id)`. When `max_total_events` is reached, `reserve()` returns `reserved=False` and the worker loop stops.

**Scope:** `canary_batch_id` (isolated from normal scope).

### 8.4 Abort Conditions

| Condition | Response |
|-----------|----------|
| Duplicate event created | Immediate stop; investigate idempotency |
| Normal worker consumes canary event | Immediate stop; investigate scope filtering |
| Canary worker consumes normal event | Immediate stop; investigate scope filtering |
| Execution budget exceeded | Stop canary (expected completion at 1,000) |
| Migration verification failure | Do not start canary |

**DO NOT ACTIVATE CANARY** — this is a proposal awaiting owner approval.

---

## Section 9 — Verification Checklist

### Pre-Migration Verification

- [ ] Staging PostgreSQL instance provisioned (separate from production and disposable)
- [ ] Staging DSN configured in staging-specific environment (not `.env`, not `.env.backup.stg01`)
- [ ] Staging DSN verified separate from production (`127.0.0.1:5432/realtoros`)
- [ ] Staging DSN verified separate from disposable (`/tmp/hermes-p03-pg-GedB/sock:55450/realtoros_mig`)
- [ ] DSN guard allowlist updated to include staging target (owner decision)
- [ ] Pre-migration backup of staging database taken
- [ ] Backup integrity verified (`pg_restore --list`)
- [ ] Migration manifest approved by owner
- [ ] Rollback plan approved by owner
- [ ] Alembic version on staging confirmed (head 068 or earlier approved head)

### Migration Execution Verification

- [ ] Migration 069 applied successfully
- [ ] Migration 070 applied successfully
- [ ] `alembic_version` = `070_event_identity_reservation`
- [ ] `accounting.event_identity_reservation` table exists
- [ ] `UNIQUE(event_fingerprint, scope)` constraint present
- [ ] Indexes on `event_fingerprint` and `scope` present
- [ ] `canary_batch_id` and `is_synthetic` columns on `accounting.accounting_event`
- [ ] Partial indexes `idx_event_canary_batch` and `idx_event_normal_claim` present
- [ ] Existing accounting data integrity verified (row counts match backup)
- [ ] Post-migration backup taken

### Canary Execution Verification

- [ ] Canary budget configuration approved (max 1,000 events, batch 50, 60 min)
- [ ] Canary batch ID recorded
- [ ] Canary worker started with staging DSN and canary_batch_id
- [ ] Normal workers excluded from canary events (is_synthetic + canary_batch_id filter)
- [ ] Canary workers excluded from normal events
- [ ] Event budget never exceeded
- [ ] Duplicate events = 0
- [ ] DLQ events ≤ 10
- [ ] Error rate ≤ 5%
- [ ] Canary stopped at budget limit or 60 minutes

### Post-Execution Verification

- [ ] Staging workers healthy
- [ ] No production data modified
- [ ] Git state unchanged (HEAD `faabf30fe6...`, branch `master`)
- [ ] Reports generated with SHA-256

---

## Section 10 — Owner Decisions Required

| Decision | Description | Options |
|----------|-------------|---------|
| D-01 | Provision staging PostgreSQL instance | Yes/No; specifications in Section 4 |
| D-02 | Approve staging DSN | Separate from production and disposable |
| D-03 | Approve migration manifest | 069 → 070 as proposed, or modified set |
| D-04 | Approve rollback plan | Section 7 procedure, or owner-provided alternative |
| D-05 | Approve pre-migration backup procedure | pg_dump to separate filesystem |
| D-06 | Update DSN guard allowlist | Add staging target (owner decision — guard is not to be changed by agent) |
| D-07 | Approve canary budget | Section 8 limits, or owner-provided values |
| D-08 | Approve canary execution | After C-1 passes |
| D-09 | Migration 069/070 tracking status | Keep untracked, or add to version control |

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

P4-05.2C-1 = **BLOCKED** until a separate staging target and approved manifest/recovery plan exist.
P4-05.2C-2 = **BLOCKED** until C-1 passes and finite canary limits are approved.
PRODUCTION = **NOT AUTHORIZED**.

---

## Section 12 — SHA-256

**Report SHA-256:** to be calculated after final write

**Referenced reports:**
- P4-05.2B-AR1: `9626e43b4ac9cd3296657ed93fa57f97e9610b338858bf2e72ec68d4518e9fdb`
- P4-05.2C-1 BLOCKED: `23918fc64565431bdb454524bff5aa899655dd0e90e9917e3cd70dc11bfe8ce0`

**Automation test collection errors:** 51 collection errors in `backend/tests/unit/automation/` due to pre-existing psycopg2/asyncpg driver mismatch — recorded as a separate environment issue, unrelated to P4-05.2B/P4-05.2C scope.

**MCP governance exception:** Retained. `MCP SYNCHRONIZATION = BLOCKED — NO DOCUMENTED WRITE INTERFACE`. No bypass of documented MCP write restrictions.