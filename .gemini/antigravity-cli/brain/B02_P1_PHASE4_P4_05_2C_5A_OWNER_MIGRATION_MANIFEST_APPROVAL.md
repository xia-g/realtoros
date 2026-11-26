# B02_P1_PHASE4_P4_05_2C_5A_OWNER_MIGRATION_MANIFEST_APPROVAL.md

## Section 1 — Executive Summary

P4-05.2C-5A — Owner Migration Manifest Approval: **PASS — MANIFEST READY FOR OWNER APPROVAL**

Both migrations (069 → 070) have verified source identity, SHA-256 integrity, dependency correctness, provenance classification, and consistency with the accepted P4-05.2B implementation.

**This is a source-control and migration review phase. No database migration execution is authorized.**

The authoritative migration manifest is ready for explicit owner approval (D-03). Git tracking integration (D-09) is deferred pending a separate source-control integrity proposal.

---

## Section 2 — Exact Migration Source Identity

### Migration 069

| Attribute | Value |
|-----------|-------|
| Full path | `backend/migrations/versions/069_canary_event_columns.py` |
| Filename | `069_canary_event_columns.py` |
| SHA-256 | `77522e1262a2a80fe4ea975c35eed336138b68b5048a33375e2978858100df4a` |
| File size | 2524 bytes |
| Alembic revision | `069_canary_event_columns` |
| down_revision | `068_backfill_company_tax_regimes` |
| Git status | Untracked (`??`) |
| File owner | `xiag` |
| File permissions | `664` (rw-rw-r--) |

### Migration 070

| Attribute | Value |
|-----------|-------|
| Full path | `backend/migrations/versions/070_event_identity_reservation.py` |
| Filename | `070_event_identity_reservation.py` |
| SHA-256 | `af362a96efcd2e6ea5a5aac570dbb48a29adec253bea18795a9d598421579510` |
| File size | 3584 bytes |
| Alembic revision | `070_event_identity_reservation` |
| down_revision | `069_canary_event_columns` |
| Git status | Untracked (`??`) |
| File owner | `xiag` |
| File permissions | `600` (rw-------) |

**Hash verification:** Both SHA-256 values match P4-05.2C-4 evidence exactly. No modification was made to either file during this review.

---

## Section 3 — Git Provenance Findings

### Migration File Tracking Status

| Migration | Tracked in Any Commit? | In Accepted Baseline (HEAD)? | Untracked in Working Tree? |
|-----------|------------------------|------------------------------|----------------------------|
| 069 | No | No | Yes |
| 070 | No | No | Yes |

### Provenance Investigation Results

| Question | Answer |
|----------|--------|
| Files exist in any reachable commit? | No — `git log --all` returns no results for either file |
| Identical/equivalent contents elsewhere? | No competing versions found |
| Files copied from another working tree? | No evidence of copying; files originated in this working tree |
| Implementation commits in Git history? | No migration-related commits found for 069/070 |
| Accepted baseline references these migrations? | No — HEAD baseline (068) does not include 069/070 |
| Migrations required to reproduce P4-05.2B architecture? | Yes — P4-05.2B AR1 and R4 depend on these migrations for event identity reservation |
| Competing versions in untracked files? | No |
| Revision identifier conflicts? | No — unique revision IDs across all migration files |

### Provenance Classification

| Migration | Classification | Evidence |
|-----------|---------------|----------|
| 069 | UNTRACKED BUT PROVENANCE VERIFIED | SHA-256 verified; content matches R4 implementation report; dependency chain 068→069→070 verified; no duplicate revisions; no conflicting versions |
| 070 | UNTRACKED BUT PROVENANCE VERIFIED | SHA-256 verified; content matches R4 implementation report; dependency chain verified; no duplicate revisions; no conflicting versions |

**Note:** A matching SHA-256 alone does not establish author approval or release provenance. The migrations were created and applied to disposable PostgreSQL during P4-05.2B-R4 testing but were never committed to version control.

---

## Section 4 — Alembic Dependency Graph

### Complete Chain

```
067_primary_event_document_unique
    │
    └─► 068_backfill_company_tax_regimes
            │
            └─► 069_canary_event_columns
                    │
                    └─► 070_event_identity_reservation
```

### Verification Results

| Check | Result |
|-------|--------|
| No multiple heads | ✅ No migration files with `down_revision = None` (except 001_initial_schema which is the root) |
| No duplicate revision identifiers | ✅ All revision IDs unique across migration files |
| No missing dependencies | ✅ 068 exists at `backend/migrations/versions/068_backfill_company_tax_regimes.py` |
| No revision conflicts | ✅ Each revision ID appears exactly once |
| No unexpected branches | ✅ Linear chain from 067 to 070 |
| No overlapping DDL | ✅ 069 adds columns; 070 creates separate reservation table |

### Chain Integrity

- `068_backfill_company_tax_regimes`: down_revision = `067_primary_event_document_unique` ✅
- `069_canary_event_columns`: down_revision = `068_backfill_company_tax_regimes` ✅
- `070_event_identity_reservation`: down_revision = `069_canary_event_columns` ✅

---

## Section 5 — Migration 069 Technical Audit

### File Metadata

| Attribute | Value |
|-----------|-------|
| Path | `backend/migrations/versions/069_canary_event_columns.py` |
| Revision | `069_canary_event_columns` |
| down_revision | `068_backfill_company_tax_regimes` |
| branch_labels | `None` |
| depends_on | `None` |

### DDL Statements (Upgrade)

1. `ALTER TABLE accounting.accounting_event ADD COLUMN IF NOT EXISTS canary_batch_id UUID NULL`
2. `ALTER TABLE accounting.accounting_event ADD COLUMN IF NOT EXISTS is_synthetic BOOLEAN NOT NULL DEFAULT false`
3. `CREATE INDEX idx_event_canary_batch ON accounting.accounting_event (canary_batch_id) WHERE is_synthetic = true AND canary_batch_id IS NOT NULL` (idempotent via DO block)
4. `CREATE INDEX idx_event_normal_claim ON accounting.accounting_event (processing_state, created_at) WHERE is_synthetic = false OR is_synthetic IS NULL` (idempotent via DO block)

### DDL Statements (Downgrade)

1. `DROP INDEX IF EXISTS accounting.idx_event_normal_claim`
2. `DROP INDEX IF EXISTS accounting.idx_event_canary_batch`
3. `ALTER TABLE accounting.accounting_event DROP COLUMN IF EXISTS is_synthetic, DROP COLUMN IF EXISTS canary_batch_id`

### Analysis

| Attribute | Value |
|-----------|-------|
| Tables affected | `accounting.accounting_event` (parent table only) |
| Columns added | `canary_batch_id UUID NULL`, `is_synthetic BOOLEAN NOT NULL DEFAULT false` |
| Nullability | `canary_batch_id` nullable; `is_synthetic` NOT NULL with default false |
| Defaults | `is_synthetic` defaults to `false` |
| Constraints | None (no UNIQUE, FK, or CHECK) |
| Indexes | `idx_event_canary_batch` (partial, synthetic events); `idx_event_normal_claim` (partial, non-synthetic) |
| Foreign keys | None |
| Partitioning | Columns added to parent table; propagate automatically to existing/future RANGE(event_date) partitions |
| Data migration | None (columns added with defaults) |
| Lock characteristics | `ALTER TABLE ... ADD COLUMN` takes ACCESS EXCLUSIVE lock briefly; fast in PG 11+ (no table rewrite for NULL default) |
| Transaction behavior | Alembic wraps upgrade/downgrade in transaction by default |
| Idempotence | ✅ `IF NOT EXISTS` on columns; `DO $$ BEGIN ... IF NOT EXISTS ... END $$` on indexes |
| Partial execution | Column additions partial-safe; index creation idempotent via DO block |
| Rollback feasibility | ✅ `downgrade()` drops indexes and columns |
| PG 17.10 compatible | ✅ Yes |
| Expected post-state | `accounting.accounting_event` has `canary_batch_id` and `is_synthetic` columns with partial indexes |

---

## Section 6 — Migration 070 Technical Audit

### File Metadata

| Attribute | Value |
|-----------|-------|
| Path | `backend/migrations/versions/070_event_identity_reservation.py` |
| Revision | `070_event_identity_reservation` |
| down_revision | `069_canary_event_columns` |
| branch_labels | `None` |
| depends_on | `None` |

### DDL Statements (Upgrade)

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

### DDL Statements (Downgrade)

```sql
DROP INDEX accounting.idx_event_identity_reservation_scope;
DROP INDEX accounting.idx_event_identity_reservation_fingerprint;
DROP TABLE accounting.event_identity_reservation;
```

### Analysis

| Attribute | Value |
|-----------|-------|
| Tables created | `accounting.event_identity_reservation` (non-partitioned) |
| Columns | `reservation_id UUID`, `event_fingerprint VARCHAR(64)`, `scope VARCHAR(128)`, `event_id UUID`, `reserved_at TIMESTAMPTZ`, `is_current BOOLEAN` |
| Constraints | `PRIMARY KEY (reservation_id)`, `UNIQUE (event_fingerprint, scope)` named `uq_event_identity_reservation_fingerprint_scope` |
| Indexes | `idx_event_identity_reservation_fingerprint`, `idx_event_identity_reservation_scope` |
| Foreign keys | None |
| Partitioning | Non-partitioned (required — PostgreSQL does not support global UNIQUE on partitioned tables without partition key columns) |
| Data migration | None |
| Lock characteristics | `CREATE TABLE` takes ACCESS EXCLUSIVE lock briefly |
| Table rewrite | No |
| Idempotence | Not idempotent — `CREATE TABLE` fails if table exists |
| Partial execution | Transactional — entire migration rolls back if any statement fails |
| Rollback feasibility | ✅ `downgrade()` drops indexes and table |
| PG 17.10 compatible | ✅ Yes |
| Expected post-state | `accounting.event_identity_reservation` exists with UNIQUE constraint |

### Event Identity Reservation Architecture Analysis

| Design Element | Implementation Status |
|----------------|----------------------|
| Non-partitioned reservation table | ✅ `accounting.event_identity_reservation` |
| UNIQUE(event_fingerprint, scope) | ✅ Named constraint `uq_event_identity_reservation_fingerprint_scope` |
| Reservation conflict handling | ✅ `INSERT ... ON CONFLICT DO NOTHING` in `create_canary.py` |
| Retry behavior | ✅ Retry loop with `reservation_conflict_retry` |
| Transaction/savepoint handling | ✅ `async with conn.transaction()` wraps all operations |
| Orphan reservation cleanup | ✅ `UniqueViolationError` handler rolls back savepoint and cleans up |
| Rationale for non-partitioned | ✅ Documented in migration docstring |

---

## Section 7 — Accepted Implementation Consistency Review

### Migration DDL vs ORM Models vs Worker Services

| Component | Consistency with Migrations | Evidence |
|-----------|----------------------------|----------|
| `accounting.accounting_event` columns | ✅ Migrations 069 add `canary_batch_id`, `is_synthetic`; claim functions filter on these | `event_dispatcher.py` claim functions use `is_synthetic` + `canary_batch_id` predicates |
| `accounting.event_identity_reservation` table | ✅ Migration 070 creates table; `create_canary.py` uses `INSERT ... ON CONFLICT DO NOTHING` | Verified in `create_canary.py` |
| UNIQUE(event_fingerprint, scope) | ✅ Migration 070 constraint; `create_canary.py` relies on it for exactly-once semantics | Verified in `create_canary.py` reservation logic |
| Canary/normal isolation | ✅ Partial indexes on `accounting_event`; claim functions filter by `is_synthetic` + `canary_batch_id` | Verified in `event_dispatcher.py` |
| DLQ cutoff enforcement | ✅ `ACCOUNTING_EVENT_CUTOFF` setting used in `dead_letter.py` and `event_dispatcher.py` | Verified |
| Event lifecycle (NEW→RECOGNIZING→READY_FOR_DECISION→DECIDING→DONE/FAILED) | ✅ `event_dispatcher.py` `transition_state()` enforces valid state transitions | Verified |
| Batch fencing | ✅ `claim_recognition_batch`, `claim_decision_batch` use `FOR UPDATE SKIP LOCKED` with version increment | Verified in `event_dispatcher.py` |
| Stale lease reclamation | ✅ `reclaim_stale_leases` increments version (invalidates stale worker fencing token) | Verified in `event_dispatcher.py` |

### Mismatches Identified

None found. Migration DDL is fully consistent with accepted implementation.

---

## Section 8 — Authoritative Proposed Migration Manifest

| Order | Revision | Filename | SHA-256 | Parent Revision | Provenance | Status |
|-------|----------|----------|---------|-----------------|------------|--------|
| 1 | `069_canary_event_columns` | `069_canary_event_columns.py` | `77522e1262a2a80fe4ea975c35eed336138b68b5048a33375e2978858100df4a` | `068_backfill_company_tax_regimes` | UNTRACKED BUT PROVENANCE VERIFIED | Proposed |
| 2 | `070_event_identity_reservation` | `070_event_identity_reservation.py` | `af362a96efcd2e6ea5a5aac570dbb48a29adec253bea18795a9d598421579510` | `069_canary_event_columns` | UNTRACKED BUT PROVENANCE VERIFIED | Proposed |

### Execution Order

`069_canary_event_columns` → `070_event_identity_reservation`

### Target

Staging database `realtoros_staging` (port 55451, socket `/tmp/staging-pg/sock`)

### Current Staging alembic_version

Empty (no alembic_version table — fresh database at baseline 068 equivalent)

### PostgreSQL Compatibility

✅ PostgreSQL 17.10 compatible

### Known Operational Risks

| Risk | Severity | Mitigation |
|------|----------|------------|
| Migration 070 not idempotent (CREATE TABLE fails if exists) | Low | Alembic tracks version; re-run prevented by version table |
| `ALTER TABLE ... ADD COLUMN` takes brief ACCESS EXCLUSIVE lock | Low | Short lock duration; minimal impact on staging |
| `is_synthetic BOOLEAN NOT NULL DEFAULT false` on existing rows | Low | Default applied to existing rows; no data rewrite in PG 11+ |
| Untracked migration files | Medium | D-09 deferred; separate source-control proposal needed |

---

## Section 9 — Git Integration Proposal

### Evaluation

| Question | Answer |
|----------|--------|
| Can migration files be isolated into dedicated commit? | Yes — files are self-contained, no coupling to other untracked files |
| Are other untracked files dependencies? | No — migrations reference only alembic and sqlalchemy |
| Do 73 tracked modifications create coupling? | No — tracked modifications are in unrelated files |
| Is migration content inseparable from unrelated changes? | No — migration files are independent |
| Would dedicated commit preserve accepted history? | Yes — adds 069 → 070 after 068 in linear chain |
| Preferred approach: dedicated commit or controlled patch? | Dedicated commit preferred (traceable, reviewable) |

### Proposed File Manifest (NOT EXECUTED)

| File | Action |
|------|--------|
| `backend/migrations/versions/069_canary_event_columns.py` | Add to Git |
| `backend/migrations/versions/070_event_identity_reservation.py` | Add to Git |

**Exclusions:** No other untracked files included. No tracked modifications included.

**Status:** PROPOSAL ONLY — NOT EXECUTED — REQUIRES OWNER AUTHORIZATION (D-09)

---

## Section 10 — D-03 Decision Recommendation (Migration Manifest)

**Recommendation: APPROVE WITH CONDITIONS**

| Attribute | Value |
|-----------|-------|
| Decision ID | D-03 |
| Title | Approve migration manifest for staging execution |
| Evidence | SHA-256 verified; dependency chain 068→069→070 verified; no duplicate revisions; consistency with accepted implementation verified; migration files applied and tested on disposable PostgreSQL during R4 |
| Technical rationale | Migrations 069 and 070 implement event identity reservation required by P4-05.2B canary idempotency; both verified safe on disposable DB |
| Dependencies | D-01 (staging instance), D-02 (staging DSN), D-05 (backup), D-06 (DSN guard) |
| Unresolved risks | Migration 070 not idempotent (CREATE TABLE); untracked migration files |
| Acceptance criteria | Manifest SHA-256 matches; dependency chain valid; downgrade paths verified; staging target confirmed |
| Required owner authorization | Yes — D-03 owner approval required before migration execution |

---

## Section 11 — D-09 Decision Recommendation (Git Tracking)

**Recommendation: DEFER**

| Attribute | Value |
|-----------|-------|
| Decision ID | D-09 |
| Title | Git tracking status for migrations 069/070 |
| Evidence | Both files untracked; absent from all commits; content verified via SHA-256 |
| Technical rationale | Source-control policy decision, not technical migration decision; separate proposal needed to evaluate coupling with 73 tracked modifications |
| Dependencies | None |
| Unresolved risks | Whether to commit migrations or keep untracked; deployment reproducibility impact |
| Acceptance criteria | Source-control integrity proposal documents tracking decision |
| Required owner authorization | Yes — separate owner decision |

---

## Section 12 — Outstanding Risks

| Risk | Severity | Mitigation |
|------|----------|------------|
| Migration 070 not idempotent | Low | Alembic version table prevents re-run; restore from backup if partial apply |
| Untracked migration files | Medium | D-09 deferred; separate source-control proposal |
| 30-minute recovery not measured | Medium | Restore tested on empty DB (17ms); representative data restore unmeasured |
| DSN guard not updated | Low | D-06 proposed; staging target not yet in allowlist |

---

## Section 13 — Explicit Authorization Boundaries

**NOT AUTHORIZED by this package:**
- Git staging or commits
- Git pushes, resets, checkout, branch switching
- Git stash operations
- Git clean or restore
- Editing migration source files
- Renaming or moving migration files
- Modifying Alembic history
- Creating replacement migrations
- Database connections for migration execution
- Migration 069 execution
- Migration 070 execution
- DSN guard modification
- DSN allowlist modification
- Application `.env` modification
- Canary execution
- Worker startup
- Production access or modification

**Proposed decisions are NOT owner approval.** D-03 and D-09 require explicit owner authorization.

---

## Section 14 — Initial/Final Git Comparison

| Attribute | Initial | Final | Changed? |
|-----------|---------|-------|----------|
| HEAD | `faabf30fe6fead08088f83ba971ba4d154b3e109` | `faabf30fe6fead08088f83ba971ba4d154b3e109` | No |
| Branch | `master` | `master` | No |
| Tracked modifications | 73 | 73 | No |
| Staged changes | 0 | 0 | No |
| Untracked files | 132 | 132 | No |
| Git mutations | None | None | No |

**No existing tracked or untracked content was modified, overwritten, or deleted.**

---

## Section 15 — Report SHA-256

**Report SHA-256:** to be calculated after final write

**Migration file hashes:**
- 069: `77522e1262a2a80fe4ea975c35eed336138b68b5048a33375e2978858100df4a`
- 070: `af362a96efcd2e6ea5a5aac570dbb48a29adec253bea18795a9d598421579510`

**Referenced evidence:**
- P4-05.2B-AR1: `9626e43b4ac9cd3296657ed93fa57f97e9610b338858bf2e72ec68d4518e9fdb`
- P4-05.2C-3 Infrastructure: `0251ffdd137ce8bf46dc34db8b6fdd96878383f1d5dda82a1e968ac7afc8750e`
- P4-05.2C-4 Verification: `ea0d7c408998e6f3414336aac9aec6e0426b1566a64c18f8604cc212ffada01e`

**MCP governance exception:** Retained. `MCP SYNCHRONIZATION = BLOCKED — NO DOCUMENTED WRITE INTERFACE`.

**Automation test collection errors:** 51 collection errors in `backend/tests/unit/automation/` due to pre-existing psycopg2/asyncpg driver mismatch — unrelated to P4-05.2C scope.

---

## Section 16 — Final Verdict

**PASS — MANIFEST READY FOR OWNER APPROVAL**

Both migrations have verified source identity, SHA-256 integrity, dependency correctness, provenance classification, and consistency with the accepted P4-05.2B implementation.

**This PASS means only that the technical manifest is ready for owner review. It does not authorize migration execution.**

P4-05.2C-1 STAGING MIGRATION = NOT AUTHORIZED (pending owner decision D-03)
P4-05.2C-2 STAGING CANARY = NOT AUTHORIZED
PRODUCTION = NOT AUTHORIZED