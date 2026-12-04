# ADR-042 Phase 3: Data Migration — Audit, Mapping, Rollback

> **Historical record.** Any `alembic upgrade head` step below is historical context, not a supported install step — see `backend/migrations/README`.

**Date:** 2026-07-29  
**Status:** Completed  
**Branch:** `epic3-stream-a-lifecycle-hardening`  
**Based on:** ADR-042 (`docs/adr/ADR-042-deal-lifecycle-state-machine.md`) — Accepted  
**Implementation Plan:** `docs/architecture/adr-042-implementation-plan.md`  

---

## Executive Summary

**Result: NO data migration needed.** All 2 active deals use canonical `status` and `lifecycle_stage` values. Only missing piece is the `ck_deal_lifecycle_stage` CHECK constraint on `lifecycle_stage` — migration 042b (planned but not yet applied).

---

## 1. Pre-Migration Audit

### 1.1 Database: `realtoros` @ `127.0.0.1:5432`
### 1.2 Alembic head: `042a_drop_001_check_constraint`

### Query 1: All `status/lifecycle_stage` combinations (active deals)

```sql
SELECT status, lifecycle_stage, count(*) 
FROM deals 
WHERE deleted_at IS NULL 
GROUP BY status, lifecycle_stage 
ORDER BY count(*) DESC;
```

**Result:**

| status | lifecycle_stage | count |
|--------|----------------|-------|
| `initiated` | `deal_candidate` | 1 |
| `verification` | `document_review` | 1 |

### Query 2: Invalid statuses (would not survive `ck_deal_status`)

```sql
SELECT id, status, lifecycle_stage, deal_type, created_at
FROM deals
WHERE deleted_at IS NULL
  AND status NOT IN ('initiated', 'verification', 'mortgage', 
                     'registration', 'closing', 'completed', 'cancelled');
```

**Result: 0 rows.** No invalid statuses found.

### Query 3: `lifecycle_stage` distribution

| lifecycle_stage | count |
|----------------|-------|
| `deal_candidate` | 1 |
| `document_review` | 1 |

### Query 4: NULL `lifecycle_stage`

```sql
SELECT id, status, lifecycle_stage, created_at
FROM deals
WHERE deleted_at IS NULL AND lifecycle_stage IS NULL;
```

**Result: 0 rows.** No NULL lifecycle_stage values.

### Query 5: All deals (detail)

| id | status | lifecycle_stage | deal_type | created_at |
|----|--------|----------------|-----------|------------|
| `4e7082a1-*` | `initiated` | `deal_candidate` | `purchase` | 2026-07-28 10:03 MSK |
| `34780643-*` | `verification` | `document_review` | `purchase` | 2026-07-28 15:54 MSK |

### Query 6: Soft-deleted deals

```sql
SELECT status, lifecycle_stage, deleted_at IS NOT NULL as is_deleted, count(*) 
FROM deals 
GROUP BY status, lifecycle_stage, deleted_at IS NOT NULL;
```

**Result: 0 soft-deleted rows.** Only 2 active deals.

### Query 7: Total deal count

```sql
SELECT COUNT(*) FROM deals WHERE deleted_at IS NULL;
```

**Result: 2**

### Query 8: CHECK constraints on `deals` table

```sql
SELECT conname, pg_get_constraintdef(oid) as condef
FROM pg_constraint
WHERE conrelid = 'deals'::regclass AND contype = 'c'
ORDER BY conname;
```

| conname | status |
|---------|-------|
| `ck_deal_status` | ✅ Active (canonical: `initiated, verification, mortgage, registration, closing, completed, cancelled`) |
| `valid_deal_status` | ❌ Dropped by migration 042a |
| `ck_deal_lifecycle_stage` | ❌ Not yet created |

### Query 9: Column defaults and nullability

| column | data_type | is_nullable | column_default |
|--------|-----------|-------------|----------------|
| `status` | character varying | **NO** | `'negotiation'::character varying` |
| `lifecycle_stage` | character varying | **YES** | `'deal_candidate'::character varying` |

⚠️ **Note:** DB-level default for `status` is still `'negotiation'` (from migration 001). This is **safe** because:
- SQLAlchemy model (`backend/models/deal.py:16`) now uses `default="initiated"`, which overrides the DB default at the ORM level
- No raw SQL INSERTs write `deals.status` directly (confirmed by code audit in ADR-042)
- The `ck_deal_status` CHECK constraint rejects `'negotiation'` anyway, so even a bypassed ORM would fail-fast

---

## 2. Status Classification & Migration Mapping

### 2.1 Canonic Statuses (ADR-042)

```
initiated → verification → mortgage → registration → closing → completed
                                                                   cancelled (from any)
```

### 2.2 Canonic Lifecycle Stages (ADR-042)

```
deal_candidate → document_review → ready_for_accounting → completed
```

### 2.3 Migration Mapping Table

| Old Status | Canonical Status | Found in DB? | Migration Action |
|-----------|-----------------|:---:|------------------|
| `initiated` | `initiated` | ✅ (1 row) | None — already canonical |
| `verification` | `verification` | ✅ (1 row) | None — already canonical |
| `negotiation` | `initiated` | ❌ | Not needed — no rows |
| `contract_signing` | `initiated` | ❌ | Not needed — no rows |
| `deposit` | `initiated` | ❌ | Not needed — no rows |
| `legal_check` | `initiated` | ❌ | Not needed — no rows |
| `payment` | `initiated` | ❌ | Not needed — no rows |
| `closed` | `completed` | ❌ | Not needed — no rows |
| `cancelled` | `cancelled` | ❌ | Not needed — no rows |

**Verdict: All existing data is already canonical. No data migration required.**

The planned migration SQL from the implementation plan (3.2) is preserved below for reference in case old statuses appear in future environments:

```sql
-- Reference: migration mapping (NOT executed — no old rows found)
UPDATE deals SET
    status = CASE status
        WHEN 'negotiation' THEN 'initiated'
        WHEN 'contract_signing' THEN 'initiated'
        WHEN 'deposit' THEN 'initiated'
        WHEN 'legal_check' THEN 'initiated'
        WHEN 'payment' THEN 'initiated'
        WHEN 'closed' THEN 'completed'
        ELSE status
    END,
    lifecycle_stage = COALESCE(lifecycle_stage, 'deal_candidate')
WHERE status NOT IN ('initiated', 'verification', 'mortgage', 
                     'registration', 'closing', 'completed', 'cancelled');
```

---

## 3. Outstanding: `lifecycle_stage` CHECK Constraint

### 3.1 Current State

The `lifecycle_stage` column on `deals`:
- ✅ Exists as a column (added outside Alembic)
- ✅ Backfilled — all rows have non-NULL values
- ✅ Uses canonical values only (`deal_candidate`, `document_review`)
- ❌ **No CHECK constraint** — any string value is accepted
- ❌ **NULLABLE** — NULL values are allowed
- ❌ **No migration 042b applied** — only `042a_drop_001_check_constraint` in alembic head

### 3.2 Migration 042b (to be created and applied)

```sql
-- 042b_add_lifecycle_stage_check.py

-- Upgrade:
-- 1. Backfill any NULL lifecycle_stage values (safe — none found)
UPDATE deals SET lifecycle_stage = 'deal_candidate' WHERE lifecycle_stage IS NULL;

-- 2. Add CHECK constraint
ALTER TABLE deals ADD CONSTRAINT ck_deal_lifecycle_stage
    CHECK (lifecycle_stage IN ('deal_candidate', 'document_review', 'ready_for_accounting', 'completed'));

-- 3. Set NOT NULL
ALTER TABLE deals ALTER COLUMN lifecycle_stage SET NOT NULL;

-- Downgrade:
-- ALTER TABLE deals ALTER COLUMN lifecycle_stage DROP NOT NULL;
-- ALTER TABLE deals DROP CONSTRAINT IF EXISTS ck_deal_lifecycle_stage;
```

---

## 4. Rollback Strategy

### 4.1 Backup Before Any Migration

```bash
# Full deals table backup
pg_dump -h 127.0.0.1 -U realtoros -d realtoros \
  --table=deals --data-only --column-inserts \
  > /tmp/deals_backup_$(date +%Y%m%d_%H%M%S).sql

# Or entire database dump
pg_dump -h 127.0.0.1 -U realtoros -d realtoros \
  -Fc --verbose \
  > /tmp/realtoros_full_$(date +%Y%m%d_%H%M%S).dump
```

### 4.2 Phase 1 Rollback (CHECK constraints)

**042a (`valid_deal_status` drop) — already applied, irreversible without backup:**

```sql
-- Recreate old constraint (emergency only)
ALTER TABLE deals DROP CONSTRAINT IF EXISTS ck_deal_status;
ALTER TABLE deals ADD CONSTRAINT valid_deal_status
    CHECK (status IN ('negotiation', 'contract_signing', 'deposit', 
                      'legal_check', 'payment', 'closed', 'cancelled'));
```

This restores the 001 constraint but **breaks all current data** (both deals use `initiated`/`verification` which are invalid under `valid_deal_status`). Only useful if migrating backward to the old lifecycle model entirely.

**042b (lifecycle_stage CHECK) — reversible:**

```sql
-- Remove lifecycle_stage CHECK (rollback 042b)
ALTER TABLE deals ALTER COLUMN lifecycle_stage DROP NOT NULL;
ALTER TABLE deals DROP CONSTRAINT IF EXISTS ck_deal_lifecycle_stage;
```

### 4.3 Data Migration Rollback

**No data migration was needed** — all rows use canonical values. Nothing to roll back.

For future reference, if data migration had been executed:
1. Pre-migration snapshots would be recorded in `deal_timeline_events`:
   ```sql
   INSERT INTO deal_timeline_events (id, deal_id, event_type, source_component, 
                                      title, description, metadata, created_at)
   SELECT gen_random_uuid(), id, 'STATUS_MIGRATED', 'migration_042',
          'Status migrated: ' || status || ' → initiated',
          'Pre-migration audit snapshot',
          jsonb_build_object('old_status', status, 'old_lifecycle_stage', lifecycle_stage),
          now()
   FROM deals
   WHERE status NOT IN ('initiated', 'verification', 'mortgage', 
                        'registration', 'closing', 'completed', 'cancelled');
   ```
2. To reverse: restore `deals` table from pg_dump backup.
3. `git revert` the migration commit.

### 4.4 Full Emergency Rollback

1. Restore database from pre-migration `.dump` file:  
   `pg_restore -h 127.0.0.1 -U realtoros -d realtoros --clean --if-exists /tmp/realtoros_full_YYYYMMDD.dump`
2. Revert code: `git revert <phase-2-commit>` (removes consumer status writes)
3. Verify: `SELECT status, lifecycle_stage, count(*) FROM deals WHERE deleted_at IS NULL GROUP BY status, lifecycle_stage`

---

## 5. Post-Migration Verification

### 5.1 Verification Queries

```sql
-- V1: Confirm no invalid statuses
SELECT COUNT(*) AS invalid_rows
FROM deals
WHERE status NOT IN ('initiated', 'verification', 'mortgage', 
                     'registration', 'closing', 'completed', 'cancelled');
-- Expected: 0 ✅ (confirmed)

-- V2: Confirm all lifecycle_stages valid
SELECT COUNT(*) AS invalid_rows
FROM deals
WHERE lifecycle_stage NOT IN ('deal_candidate', 'document_review', 
                              'ready_for_accounting', 'completed');
-- Expected: 0 ✅ (confirmed)

-- V3: Confirm no NULL lifecycle_stage (after 042b NOT NULL)
SELECT COUNT(*) AS null_lifecycle
FROM deals
WHERE lifecycle_stage IS NULL;
-- Expected: 0 ✅ (confirmed)

-- V4: Confirm only ck_deal_status CHECK exists (not valid_deal_status)
SELECT conname FROM pg_constraint
WHERE conrelid = 'deals'::regclass AND contype = 'c' AND conname LIKE '%deal_status%';
-- Expected: only 'ck_deal_status' ✅ (confirmed)

-- V5: Confirm ck_deal_lifecycle_stage exists (after 042b)
SELECT conname FROM pg_constraint
WHERE conrelid = 'deals'::regclass AND contype = 'c' AND conname = 'ck_deal_lifecycle_stage';
-- Expected: 1 row ⚠️ (pending migration 042b)

-- V6: Confirm lifecycle_stage is NOT NULL (after 042b)
SELECT is_nullable FROM information_schema.columns
WHERE table_schema = 'public' AND table_name = 'deals' AND column_name = 'lifecycle_stage';
-- Expected: 'NO' ⚠️ (pending migration 042b)
```

### 5.2 Verification Status

| # | Check | Status | Note |
|---|-------|:------:|------|
| V1 | No invalid statuses | ✅ PASS | Only `initiated`, `verification` |
| V2 | All lifecycle_stages valid | ✅ PASS | Only `deal_candidate`, `document_review` |
| V3 | No NULL lifecycle_stage | ✅ PASS | All backfilled |
| V4 | Only `ck_deal_status` exists | ✅ PASS | `valid_deal_status` dropped (042a) |
| V5 | `ck_deal_lifecycle_stage` exists | ⚠️ PENDING | Migration 042b not applied |
| V6 | `lifecycle_stage` NOT NULL | ⚠️ PENDING | Migration 042b not applied |

---

## 6. Summary

### What Was Done

1. **Connected to production DB** (`realtoros` @ `127.0.0.1:5432`, user `realtoros`)
2. **Ran full audit** of all 9 queries from the implementation plan (Section 3.1)
3. **Classified all status/lifecycle_stage combinations** — both canonical
4. **Determined: zero data migration needed** — no old/invalid statuses in the database
5. **Identified remaining gap**: migration 042b (lifecycle_stage CHECK + NOT NULL) not yet applied

### Key Findings

| Metric | Value |
|--------|-------|
| Total deals (active) | 2 |
| Deals with canonical status | 2 (100%) |
| Deals with invalid status | 0 |
| Deals with NULL lifecycle_stage | 0 |
| Alembic head | `042a_drop_001_check_constraint` |
| Migration 042b status | **Not applied** |

### Recommended Next Step

Create and apply migration `042b_add_lifecycle_stage_check.py` to add `ck_deal_lifecycle_stage` CHECK constraint and `NOT NULL` on `lifecycle_stage`. This is a zero-downtime operation since:
- All rows already have valid canonical values
- No NULL lifecycle_stage values exist
- The migration's backfill `UPDATE` is a no-op
- `ALTER TABLE ... ADD CONSTRAINT` on a small table (2 rows) is instant

```bash
# To create the migration:
alembic revision -m "042b_add_lifecycle_stage_check"

# To apply:
alembic upgrade head

# Post-apply verification:
# Run V5 and V6 queries from Section 5.1
```

---

## Appendix A: Full Audit Output (Raw)

```
=== Query: status/lifecycle_stage combinations ===
status       | lifecycle_stage | count
initiated    | deal_candidate  |     1
verification | document_review |     1

=== Query: invalid statuses ===
(0 rows)

=== Query: lifecycle_stage distribution ===
lifecycle_stage | cnt
deal_candidate  |   1
document_review |   1

=== Query: NULL lifecycle_stage ===
(0 rows)

=== Query: all deals detail ===
id: 4e7082a1-4f73-4d5b-94eb-2f6ec597c994 | initiated    | deal_candidate  | purchase | 2026-07-28 10:03 MSK
id: 34780643-ce43-4b59-9c94-b2f8ff81be1c | verification | document_review | purchase | 2026-07-28 15:54 MSK

=== Query: CHECK constraints on deals ===
ck_deal_status | CHECK: status IN (initiated, verification, mortgage, registration, closing, completed, cancelled)
(Only 1 CHECK constraint — valid_deal_status dropped)

=== Query: column defaults ===
status:          VARCHAR(20), NOT NULL, DEFAULT 'negotiation'::varchar
lifecycle_stage: VARCHAR(20), NULLABLE,  DEFAULT 'deal_candidate'::varchar

=== Query: total active deals ===
count: 2

=== Query: soft-deleted ===
(0 deleted rows)
```

---

## Appendix B: Database Connection

```bash
# Connect string
PGPASSWORD=realtoros15pass psql -h 127.0.0.1 -U realtoros -d realtoros

# pg_dump backup command
pg_dump -h 127.0.0.1 -U realtoros -d realtoros \
  --table=deals --data-only --column-inserts \
  > /tmp/deals_backup_$(date +%Y%m%d_%H%M%S).sql
```

---

## Appendix C: Migration Mapping (Complete)

Canonical status values (ADR-042):

| Step | Status | Terminal? |
|------|--------|:--------:|
| 1 | `initiated` | No |
| 2 | `verification` | No |
| 3 | `mortgage` | No |
| 4 | `registration` | No |
| 5 | `closing` | No |
| 6 | `completed` | **Yes** |
| * | `cancelled` | **Yes** |

Canonical lifecycle_stage values (ADR-042):

| Step | Lifecycle Stage | Terminal? |
|------|----------------|:--------:|
| 1 | `deal_candidate` | No |
| 2 | `document_review` | No |
| 3 | `ready_for_accounting` | No |
| 4 | `completed` | **Yes** |
