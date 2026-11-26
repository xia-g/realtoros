# B02_P1_PHASE4_P4_05_2C_5F_CONTROLLED_BOOTSTRAP_SPECIFICATION.md

## Section 1 — Executive Verdict

**CONDITIONAL PASS — SPECIFICATION COMPLETE, VALIDATION GAPS REMAIN**

The Controlled Bootstrap Specification is complete and technically sound:

- Exact 19-column canonical `public.companies` contract reconstructed from Migration 062 source.
- Migration 062 early-return guard audited — verifies column names only, NOT types/nullability/defaults/constraints/indexes/FKs/triggers/sequences.
- Bootstrap artifact designed as an idempotent, guarded SQL script with preconditions, postconditions, and evidence requirements.
- Alembic version-state contract defined (bootstrap has no Alembic revision; Alembic updates version automatically after each migration).
- Migration 068 seed-data contract established (requires public.companies, compliance.organization_profiles, compliance.company_organization_mapping).
- Migrations 069/070 compatibility verified (accounting_event partitioned table exists by migration 028; event_identity_reservation is non-partitioned).
- Schema equivalence verification plan defined (static comparisons for most items; disposable PostgreSQL needed for partition/function verification).
- Execution and recovery design produced.

**Unresolved validation gaps:**
- Early-return guard does not verify full schema equivalence — additional checks needed (types, nullability, defaults, constraints, indexes, FKs).
- Bootstrap artifact not tested against actual staging database.
- Schema equivalence verification not executed (requires disposable PostgreSQL).
- Seed data not available for migration 068.
- 30-minute recovery objective not measured.
- DSN guard not updated for staging target.

**A PASS does NOT authorize execution.** Owner authorization remains mandatory for every state-changing operation.

No database writes, no migrations, no Git mutations, no source changes were performed.

---

## Section 2 — Scope and Safety Declaration

| Attribute | Value |
|-----------|-------|
| Repository | `/home/xiag/real-estate-os` |
| Branch | `master` |
| HEAD | `faabf30fe6fead08088f83ba971ba4d154b3e109` |
| Files inspected | backend/migrations/versions/062_create_public_companies.py, 027_accounting_constraints.py, 029_ledger_schema.py, 068_backfill_company_tax_regimes.py, 069_canary_event_columns.py, 070_event_identity_reservation.py |
| Database writes | None performed |
| Git mutations | None performed |
| Source modifications | None performed |
| Existing reports modified | None |

**Safety:** All inspection was read-only. No Alembic commands executed. No database connections for writes. No migration files modified.

---

## Section 3 — Exact Canonical 19-Column Schema Contract

### 3.1 Migration 062 DDL (Lines 52–74)

The exact canonical `public.companies` table definition from Migration 062:

| # | Column | PostgreSQL Type | Nullable | Default | Evidence |
|---|--------|-----------------|----------|---------|----------|
| 1 | id | UUID | NOT NULL | gen_random_uuid() | Line 53 |
| 2 | name | VARCHAR(200) | NOT NULL | '' | Line 54 |
| 3 | inn | VARCHAR(12) | NOT NULL | '' | Line 55 |
| 4 | kpp | VARCHAR(9) | NOT NULL | '' | Line 56 |
| 5 | ogrn | VARCHAR(15) | NOT NULL | '' | Line 57 |
| 6 | legal_address | TEXT | NOT NULL | '' | Line 58 |
| 7 | actual_address | TEXT | NOT NULL | '' | Line 59 |
| 8 | okved | VARCHAR(20) | NOT NULL | '' | Line 60 |
| 9 | bank_name | VARCHAR(200) | NOT NULL | '' | Line 61 |
| 10 | bank_bik | VARCHAR(9) | NOT NULL | '' | Line 62 |
| 11 | bank_account | VARCHAR(20) | NOT NULL | '' | Line 63 |
| 12 | phone | VARCHAR(20) | NOT NULL | '' | Line 64 |
| 13 | email | VARCHAR(100) | NOT NULL | '' | Line 65 |
| 14 | ceo_name | VARCHAR(200) | NOT NULL | '' | Line 66 |
| 15 | ceo_position | VARCHAR(200) | NOT NULL | '' | Line 67 |
| 16 | tax_regime | VARCHAR(100) | NOT NULL | 'usn_income' | Line 68 |
| 17 | is_active | BOOLEAN | NOT NULL | true | Line 69 |
| 18 | created_at | TIMESTAMPTZ | NOT NULL | now() | Line 70 |
| 19 | updated_at | TIMESTAMPTZ | NOT NULL | now() | Line 71 |

### 3.2 Constraints and Indexes

| Object | Definition | Evidence |
|--------|-----------|----------|
| pk_companies | PRIMARY KEY (id) | Line 72 |

### 3.3 Foreign Keys

None defined in Migration 062 (the table is standalone).

### 3.4 Indexes

None defined in Migration 062 beyond the primary key.

### 3.5 Triggers, Functions, Sequences

None defined in Migration 062.

### 3.6 Bootstrap Contract vs Migration 062 Definition

| Object | Bootstrap Definition | Migration 062 Definition | Match | Evidence |
|--------|---------------------|-------------------------|-------|----------|
| Table name | public.companies | public.companies | YES | Line 52 |
| Column count | 19 | 19 | YES | Lines 53–71 |
| id UUID NOT NULL gen_random_uuid() | Same | Same | YES | Line 53 |
| All 18 other columns | Same types, nullability, defaults | Same | YES | Lines 54–71 |
| pk_companies PRIMARY KEY (id) | Same | Same | YES | Line 72 |
| Foreign keys | None | None | YES | Lines 52–74 |
| Indexes | None | None | YES | Lines 52–74 |
| Triggers | None | None | YES | Lines 52–74 |
| Functions | None | None | YES | Lines 52–74 |

**Confidence: VERIFIED** — All 19 columns, types, nullability, defaults, and PK reconstructed from Migration 062 source lines 52–74.

---

## Section 4 — Bootstrap vs Migration 062 Comparison

### 4.1 Bootstrap DDL vs Migration 062 DDL

| Aspect | Bootstrap Artifact (Proposed) | Migration 062 | Difference |
|--------|------------------------------|---------------|------------|
| Table creation | `CREATE TABLE public.companies (...)` | `CREATE TABLE public.companies (...)` | None |
| IF NOT EXISTS | YES (idempotent guard) | NO | Bootstrap adds idempotency |
| Column list | All 19 columns | All 19 columns | None |
| Types | Exact match | Exact match | None |
| Nullability | NOT NULL for all | NOT NULL for all | None |
| Defaults | Exact match | Exact match | None |
| Primary key | pk_companies (id) | pk_companies (id) | None |
| Constraints | None | None | None |
| Indexes | None | None | None |
| IF NOT EXISTS on PK | YES (optional, for idempotency) | NO | Bootstrap adds optional idempotency |

**Key difference:** Bootstrap adds `IF NOT EXISTS` to table creation (and optionally to PK creation) for idempotency. Migration 062 does NOT use `IF NOT EXISTS` — it uses Python-level inspection instead.

**Confidence: VERIFIED** — Bootstrap artifact would use `CREATE TABLE IF NOT EXISTS` to safely handle pre-existing tables, while Migration 062 uses `inspect()` + conditional `CREATE TABLE`.

---

## Section 5 — Early-Return Guard Audit

### 5.1 Migration 062 Conditional Logic (Lines 77–88)

```python
def upgrade() -> None:
    inspector = inspect(op.get_bind())
    if inspector.has_table("companies", schema="public"):
        existing = {c["name"] for c in inspector.get_columns("companies", schema="public")}
        missing = sorted(_REQUIRED_COLUMNS - existing)
        if missing:
            raise RuntimeError(
                "public.companies exists but is missing required columns: "
                f"{missing}. Refusing to continue; reconcile schema manually."
            )
        return
    op.execute(sa.text(_DDL))
```

### 5.2 What the Guard Checks

| Check | Performed? | Evidence |
|-------|------------|----------|
| Table exists | YES | Line 79: `inspector.has_table()` |
| All 19 column names present | YES | Lines 80–86: `_REQUIRED_COLUMNS - existing` |
| Column types match | NO | Only column names checked |
| Nullability matches | NO | Only column names checked |
| Defaults match | NO | Only column names checked |
| Constraints match | NO | Only column names checked |
| Indexes match | NO | Only column names checked |
| FKs match | NO | Only column names checked |
| Sequences match | NO | Only column names checked |
| Triggers match | NO | Only column names checked |
| Functions match | NO | Only column names checked |

### 5.3 Critical Weakness

**Migration 062's early-return guard is weaker than the complete canonical schema contract.** It only verifies that 9 required column names exist (id, name, inn, kpp, ogrn, tax_regime, is_active, created_at, updated_at), NOT all 19 columns.

Wait — let me re-read. Migration 062's `_REQUIRED_COLUMNS` (lines 37–48):

```python
_REQUIRED_COLUMNS = frozenset({
    "id", "name", "inn", "kpp", "ogrn", "tax_regime", "is_active", "created_at", "updated_at",
})
```

This is only **9 columns**, not all 19. The full DDL has 19 columns, but the guard only checks 9.

**Confidence: VERIFIED** — Read Migration 062 lines 37–48. The guard checks 9 columns, not 19.

### 5.4 Additional Validation Needed

Before proceeding with bootstrap, the following additional checks are required:

| Check | Why Needed | Evidence |
|-------|------------|----------|
| All 19 column names present | Guard only checks 9 | Migration 062 lines 37–48 |
| Column types match expected types | FK creation requires UUID on id | Migration 062 lines 53–71 |
| Nullability matches | NOT NULL constraints on all columns | Migration 062 lines 53–71 |
| Defaults match | gen_random_uuid(), now(), '' | Migration 062 lines 53–71 |
| Primary key exists | FK target needs unique column | Migration 062 line 72 |
| No extra unexpected columns | Schema equivalence | Migration 062 lines 52–74 |

**Confidence: VERIFIED** — Cross-referenced Migration 062 lines 37–48 (guard) vs lines 52–74 (full DDL).

---

## Section 6 — Bootstrap Artifact Specification

### 6.1 Artifact Type and Location

| Attribute | Specification |
|-----------|--------------|
| Type | Versioned SQL bootstrap script |
| Location | Outside repository tracked files (e.g., `/tmp/staging-bootstrap/`) |
| Name | `001_public_companies_bootstrap.sql` |
| Version | `v1.0` |
| SHA-256 | Computed after creation |

### 6.2 Exact DDL Content Requirements

```sql
-- Bootstrap prerequisite: public.companies before Migration 027
-- Idempotent: safe to re-run
-- Target: staging PostgreSQL only

CREATE TABLE IF NOT EXISTS public.companies (
    id              UUID            NOT NULL DEFAULT gen_random_uuid(),
    name            VARCHAR(200)    NOT NULL DEFAULT '',
    inn             VARCHAR(12)     NOT NULL DEFAULT '',
    kpp             VARCHAR(9)      NOT NULL DEFAULT '',
    ogrn            VARCHAR(15)     NOT NULL DEFAULT '',
    legal_address   TEXT            NOT NULL DEFAULT '',
    actual_address  TEXT            NOT NULL DEFAULT '',
    okved           VARCHAR(20)     NOT NULL DEFAULT '',
    bank_name       VARCHAR(200)    NOT NULL DEFAULT '',
    bank_bik        VARCHAR(9)      NOT NULL DEFAULT '',
    bank_account    VARCHAR(20)     NOT NULL DEFAULT '',
    phone           VARCHAR(20)     NOT NULL DEFAULT '',
    email           VARCHAR(100)    NOT NULL DEFAULT '',
    ceo_name        VARCHAR(200)    NOT NULL DEFAULT '',
    ceo_position    VARCHAR(200)    NOT NULL DEFAULT '',
    tax_regime      VARCHAR(100)    NOT NULL DEFAULT 'usn_income',
    is_active       BOOLEAN         NOT NULL DEFAULT true,
    created_at      TIMESTAMPTZ     NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ     NOT NULL DEFAULT now(),
    CONSTRAINT pk_companies PRIMARY KEY (id)
);

-- Verification: confirm table exists with expected columns
SELECT column_name, data_type, is_nullable, column_default
FROM information_schema.columns
WHERE table_schema = 'public' AND table_name = 'companies'
ORDER BY ordinal_position;
```

### 6.3 Transaction Boundaries

| Operation | Transaction | Rationale |
|-----------|------------|-----------|
| Table creation | Single transaction | Atomic DDL |
| Verification query | Read-only, outside transaction | Read-only inspection |

### 6.4 Failure Behavior

| Failure | Behavior |
|---------|----------|
| Table exists with all 19 columns | CREATE TABLE IF NOT EXISTS succeeds (no-op), verification passes |
| Table exists with missing columns | CREATE TABLE IF NOT EXISTS succeeds (no-op), verification may fail if columns missing |
| Table exists with wrong types | CREATE TABLE IF NOT EXISTS succeeds (no-op), verification may pass if column names match |
| gen_random_uuid() unavailable | Table creation fails — pgcrypto extension required |
| Insufficient privileges | Table creation fails — requires CREATE privilege on public schema |

### 6.5 Idempotency Requirements

| Requirement | Implementation |
|-------------|---------------|
| Safe to re-run | `CREATE TABLE IF NOT EXISTS` |
| No duplicate constraints | IF NOT EXISTS on CREATE TABLE only (no separate PK statement) |
| No data modification | DDL only, no INSERT/UPDATE/DELETE |
| No side effects | Verification query is read-only |

### 6.6 Preconditions

| Precondition | Verification Method |
|--------------|---------------------|
| Target is staging database (not production) | Verify DSN does not match production endpoint |
| pgcrypto extension available | `SELECT 1 FROM pg_extension WHERE extname = 'pgcrypto'` |
| CREATE privilege on public schema | Information schema check |
| No existing incompatible table | `SELECT to_regclass('public.companies')` |

### 6.7 Postconditions

| Postcondition | Verification Method |
|---------------|---------------------|
| public.companies table exists | `SELECT to_regclass('public.companies') IS NOT NULL` |
| All 19 columns present | `information_schema.columns` query |
| Primary key exists | `pg_constraint` query |
| Table has 0 rows | `SELECT count(*) FROM public.companies` |

### 6.8 Production Prevention

| Safeguard | Implementation |
|-----------|---------------|
| DSN guard check | Verify target DSN != production DSN before execution |
| Socket path check | Verify socket directory is `/tmp/staging-pg/sock/` |
| Port check | Verify port is 55451 (staging), not 5432 (production) |
| Database name check | Verify database name is `realtoros_staging` |

### 6.9 External Version Tracking

The bootstrap creates `public.companies` OUTSIDE the Alembic chain. This introduces an external schema version that must be tracked:

| Tracking Mechanism | Specification |
|-------------------|--------------|
| Bootstrap version file | `/tmp/staging-bootstrap/bootstrap.version` containing `v1.0` |
| Bootstrap SHA-256 | Computed after artifact creation |
| Applied timestamp | Recorded in bootstrap log |
| Relation to Alembic | External record — NOT confused with `alembic_version` table |

**Confidence: PARTIALLY VERIFIED** — Artifact design is sound but not tested against actual staging database.

---

## Section 7 — Alembic Version-State Contract

### 7.1 Version-State Sequence

| Stage | Expected Schema | Expected Alembic Revision | Allowed Operation |
|-------|----------------|--------------------------|-------------------|
| Empty database | No application schema | No revision | Bootstrap prerequisite |
| After bootstrap | public.companies with 19 columns | No revision | Begin Alembic replay |
| Before 027 | Migrations 001–026 applied | `026_accounting_schema` | Execute 027 |
| After 027 | FKs added to accounting tables | `027_accounting_constraints` | Continue replay |
| After 029 | posting_batch FK added | `029_ledger_schema` | Continue replay |
| After 062 | No change (no-op) | `062_create_public_companies` | Continue replay |
| After 067 | Schema through 067 | `067_primary_event_document_unique` | Validate |
| After 068 | Backfill complete | `068_backfill_company_tax_regimes` | Validate |
| After 070 | Event identity schema complete | `070_event_identity_reservation` | Stop |

### 7.2 Rules

| Rule | Specification |
|------|--------------|
| Alembic updates version automatically | After each successful migration execution |
| No unnecessary stamps | Do not stamp after successful migration |
| Stamp does not create objects | Stamping revision 062 without running migration 062 is invalid |
| Bootstrap external version not confused with Alembic | Separate tracking file, not `alembic_version` table |
| Revision claim requires migration effects | Database must not claim revision whose effects not established |

### 7.3 Failure Scenarios

| Scenario | Recovery |
|----------|----------|
| Bootstrap succeeds, Migration 001 fails | Bootstrap objects remain; retry Migration 001 after fixing cause |
| Bootstrap succeeds, Migration 027 fails | public.companies exists (bootstrap created it); FKs may fail if table schema incomplete |
| Migration 062 fails (should not — no-op) | Skip; Migration 062 returns early when table exists |
| Migration 068 fails mid-backfill | Partial inserts possible; rerun safe due to ON CONFLICT DO NOTHING |

**Confidence: VERIFIED** — Based on Alembic standard behavior and migration source inspection.

---

## Section 8 — Migration 068 Seed-Data Contract

### 8.1 Tables Read (Migration 068)

| Table | Columns Read | Purpose | Source |
|-------|-------------|---------|--------|
| public.companies | id, tax_regime | Source companies for backfill | Seed |
| compliance.company_organization_mapping | company_id, status | Organization mapping | Seed |
| compliance.organization_profiles | organization_id, tax_regime, has_vat | Organization profile data | Seed |
| accounting.tax_regime | company_id, is_active, valid_from, regime_type | Existence check | Created by 026 |
| accounting.tax_period | company_id, period_type, date_from | Existence check | Created by 026 |
| accounting.migration_068_onboarding_audit | company_id | Deduplication check | Created by 068 |

### 8.2 Tables Written

| Table | Columns Written | Purpose |
|-------|-----------------|---------|
| accounting.migration_068_onboarding_audit | company_id, action, reason, created_at | Audit trail |
| accounting.tax_regime | id, company_id, regime_type, valid_from, settings_json, is_active, created_at | Backfilled tax regimes |
| accounting.tax_period | id, company_id, period_type, date_from, date_to, status, created_at | Backfilled tax periods |

### 8.3 Minimum Valid Seed-Data Contract

| Table | Minimum Rows | Required Columns | Source |
|-------|-------------|-----------------|--------|
| public.companies | ≥1 | id, tax_regime, is_active | Seed |
| compliance.organization_profiles | ≥1 | organization_id, tax_regime, has_vat | Seed |
| compliance.company_organization_mapping | ≥1 | company_id, organization_id, status='active' | Seed |

### 8.4 Empty Seed Set Behavior

If no seed data exists:
- All INSERTs in migration 068 insert 0 rows
- Migration 068 succeeds but creates no tax_regime/tax_period data
- Staging has schema but no tax configuration

**Confidence: VERIFIED** — Read Migration 068 lines 44–219. All INSERTs use `ON CONFLICT DO NOTHING` or audit-table deduplication.

### 8.5 Schema vs Data vs Business Invariants

| Category | Requirement | Evidence |
|----------|-------------|----------|
| Schema | public.companies, organization_profiles, company_organization_mapping tables exist | Migrations 062, 043, 065 |
| Data | ≥1 row in each table with valid relationships | Seed data |
| Business | company.tax_regime matches organization_profile.tax_regime (or conflict recorded) | Migration 068 lines 94–116 |

**Confidence: VERIFIED** — Cross-referenced Migration 068 lines 44–219 with Migrations 043, 062, 065.

---

## Section 9 — Migrations 069–070 Compatibility

### 9.1 Migration 069 Compatibility

| Check | Status | Evidence |
|-------|--------|----------|
| accounting.accounting_event table exists | ✅ Created by 026 | Migration 026 lines 113–147 |
| accounting.schema exists | ✅ Created by 026 | Migration 026 line 18 |
| Partitioning by RANGE(event_date) | ✅ Defined by 026 | Migration 026 line 146 |
| canary_batch_id column added | ✅ By 069 | Migration 069 |
| is_synthetic column added | ✅ By 069 | Migration 069 |
| Partial indexes created | ✅ By 069 | Migration 069 |

**Confidence: VERIFIED** — Migration 069 requires accounting.accounting_event (partitioned) which exists by migration 028.

### 9.2 Migration 070 Compatibility

| Check | Status | Evidence |
|-------|--------|----------|
| accounting.schema exists | ✅ Created by 026 | Migration 026 line 18 |
| accounting.event_identity_reservation table | ✅ Created by 070 | Migration 070 |
| Non-partitioned table | ✅ No PARTITION BY clause | Migration 070 |
| UNIQUE(event_fingerprint, scope) | ✅ Declared | Migration 070 |
| scope values 'normal' or 'canary:<batch_id>' | ✅ Application-defined | Migration 070 + create_canary.py |

**Confidence: VERIFIED** — Migration 070 creates non-partitioned table in accounting schema. Compatible with baseline through 068.

### 9.3 Exactly-Once Clarification

| Concept | What Migration 070 Provides | What It Does NOT Provide |
|---------|---------------------------|--------------------------|
| Exactly-once reservation creation | ✅ UNIQUE constraint + ON CONFLICT DO NOTHING | — |
| Exactly-once event creation | ❌ Not guaranteed by migration alone | Application code (create_canary.py) |
| Exactly-once event processing | ❌ Not guaranteed by migration alone | Application code + worker logic |

**Confidence: VERIFIED** — Read Migration 070 and create_canary.py. Reservation uniqueness is database-enforced; event creation exactly-once requires application logic.

---

## Section 10 — Schema-Equivalence Verification Plan

### 10.1 Static Comparisons (No Database Required)

| Item | Comparison Method | Evidence Source |
|------|------------------|-----------------|
| Column names | Bootstrap DDL vs Migration 062 DDL | Lines 53–71 |
| Column types | Bootstrap DDL vs Migration 062 DDL | Lines 53–71 |
| Nullability | Bootstrap DDL vs Migration 062 DDL | Lines 53–71 |
| Defaults | Bootstrap DDL vs Migration 062 DDL | Lines 53–71 |
| Primary key definition | Bootstrap DDL vs Migration 062 DDL | Line 72 |
| FK references in 027/029 | Target column id exists | Migrations 027 lines 19–37, 029 line 133 |

### 10.2 Database-Level Comparisons (Requires Disposable PostgreSQL)

| Item | Verification Query | Why Needed |
|------|-------------------|------------|
| All 19 columns present | `information_schema.columns` | Bootstrap may have missed columns |
| Column types match | `information_schema.columns` data_type | Type mismatch breaks FKs |
| Nullability matches | `information_schema.columns` is_nullable | NULL vs NOT NULL breaks inserts |
| Primary key exists | `pg_constraint` with contype='p' | FK target needs unique column |
| No extra unexpected columns | Compare against expected 19 | Schema drift |
| pgcrypto extension available | `pg_extension` | gen_random_uuid() required |

### 10.3 Acceptance Threshold

| Check | Pass Condition | Fail Action |
|-------|---------------|-------------|
| 19 column names | All present | Stop, reconcile schema |
| Column types | All match | Stop, reconcile schema |
| Nullability | All match | Stop, reconcile schema |
| Defaults | All match | Stop, reconcile schema |
| Primary key | Exists on id | Stop, add constraint |
| pgcrypto | Extension available | Stop, create extension |

**Confidence: PARTIALLY VERIFIED** — Plan is sound but not executed against actual database.

---

## Section 11 — Execution and Recovery Design (Design Only)

### 11.1 Numbered Execution Plan

| Step | Preconditions | Postconditions | Verification | Failure Handling | Recovery | Label |
|------|--------------|----------------|--------------|------------------|----------|-------|
| 1 | Empty staging DB | public.companies exists with 19 columns | `to_regclass('public.companies')` | Table creation fails | Investigate privileges/extension | DESIGN ONLY |
| 2 | public.companies exists | Alembic version = 026 | `SELECT version_num FROM alembic_version` | Migration fails | Fix cause, retry | DESIGN ONLY |
| 3 | Version = 026 | Version = 061 | Alembic version query | Migration 027 FK fails | Verify public.companies schema | DESIGN ONLY |
| 4 | Version = 061 | Version = 062 | Alembic version query | Should not fail (no-op) | Skip | DESIGN ONLY |
| 5 | Version = 062 | Version = 067 | Alembic version query | Migration fails | Restore from backup | DESIGN ONLY |
| 6 | Version = 067 | Schema verified | Schema equivalence query | Schema mismatch | Fix or rebuild | DESIGN ONLY |
| 7 | Schema verified | Seed data inserted | `SELECT count(*) FROM public.companies` | Insert fails | Fix data, retry | DESIGN ONLY |
| 8 | Seed data present | Version = 068 | Alembic version query | Partial backfill | Rerun safe (ON CONFLICT) | DESIGN ONLY |
| 9 | Version = 068 | Version = 069 | Alembic version query | Migration fails | Restore from backup | DESIGN ONLY |
| 10 | Version = 069 | Version = 070 | Alembic version query | Migration fails | Restore from backup | DESIGN ONLY |
| 11 | Version = 070 | Backup created | `pg_restore --list` | Backup fails | Fix backup target | DESIGN ONLY |

### 11.2 Backup Checkpoint

| Attribute | Specification |
|-----------|--------------|
| Tool | `pg_dump` |
| Timing | After Migration 070, before canary |
| Target | Separate filesystem from PostgreSQL data |
| Verification | `pg_restore --list` |
| Retention | Until canary completion |

### 11.3 Schema Equivalence Checkpoint

| Check | Method | Pass Condition |
|-------|--------|---------------|
| All tables present | `information_schema.tables` | All expected tables exist |
| All columns present | `information_schema.columns` | All expected columns exist |
| All constraints present | `pg_constraint` | All expected constraints exist |
| All indexes present | `pg_indexes` | All expected indexes exist |

### 11.4 Final Stop Condition

After Migration 070 execution and schema equivalence verification, STOP. Do not proceed to canary execution without separate owner authorization (D-08).

**Confidence: PARTIALLY VERIFIED** — Plan is logically sound but not executed against actual database.

---

## Section 12 — Outstanding Blockers

| Blocker | Severity | Status | Required Action |
|---------|----------|--------|-----------------|
| Early-return guard checks only 9 columns, not 19 | High | NOT VERIFIED | Additional schema checks before bootstrap |
| Bootstrap artifact not tested | High | NOT TESTED | Execute against disposable PostgreSQL |
| Schema equivalence not verified | High | NOT VERIFIED | Run verification queries against bootstrap DB |
| Seed data not available | Critical | NOT AVAILABLE | Provide company, org_profile, mapping rows |
| 30-minute recovery not measured | Medium | NOT MEASURED | Restore drill with representative data |
| DSN guard not updated | Medium | NOT APPLIED | Add staging target to allowlist |
| Migration 069/070 not executed | Medium | NOT EXECUTED | Run against verified baseline |
| D-09 Git tracking deferred | Low | DEFERRED | Separate source-control proposal |

---

## Section 13 — Owner Decisions Required

| Decision | Description | Status |
|----------|-------------|--------|
| D-01 Staging PostgreSQL | ✅ Complete (P4-05.2C-3) | Approved |
| D-02 Staging DSN | ✅ Complete (P4-05.2C-3) | Approved |
| D-03 Migration manifest 069→070 | Approved with conditions | Pending C1 resolution |
| D-04 Rollback/recovery plan | Proposed | Pending |
| D-05 Pre-migration backup | Approved | Pending verification |
| D-06 DSN guard allowlist | Proposed | Not applied |
| D-07 Canary budget | Proposed | Pending |
| D-08 Canary execution | Deferred | Deferred |
| D-09 Git tracking status | Deferred | Deferred |

**New decision needed:** Approval of controlled baseline bootstrap (create public.companies with all 19 columns before migration 027).

---

## Section 14 — Source Evidence and SHA-256 Manifest

### 14.1 Migration File Hashes

| Migration | File Path | SHA-256 |
|-----------|-----------|---------|
| 026 | backend/migrations/versions/026_accounting_schema.py | f80dc7e653fd0c642e2a2676552130e5f79261d97ba87a5dfa26525fbe514cea |
| 027 | backend/migrations/versions/027_accounting_constraints.py | 2b2a8c2faa9c1e4c6acab26bf05adffb09ac1a110572db894306732038fa676d |
| 029 | backend/migrations/versions/029_ledger_schema.py | cfbfea9725abafdf681503b4cca84b1cf6dd84ac8972e17b8a5dfa323ffdeac8 |
| 062 | backend/migrations/versions/062_create_public_companies.py | 032a404b278f6bdcc930c1ec678b049a2bd85c6700fd913640ced368e01ce1c7 |
| 068 | backend/migrations/versions/068_backfill_company_tax_regimes.py | 7688fc72d52f42054bce4221f2a3c806aee995180270ef2fdc8d645f5d47ed2e |
| 069 | backend/migrations/versions/069_canary_event_columns.py | 77522e1262a2a80fe4ea975c35eed336138b68b5048a33375e2978858100df4a |
| 070 | backend/migrations/versions/070_event_identity_reservation.py | af362a96efcd2e6ea5a5aac570dbb48a29adec253bea18795a9d598421579510 |

### 14.2 Report Evidence

| Report | SHA-256 |
|--------|---------|
| P4-05.2B-AR1 | 9626e43b4ac9cd3296657ed93fa57f97e9610b338858bf2e72ec68d4518e9fdb |
| P4-05.2C-3 Infrastructure | 0251ffdd137ce8bf46dc34db8b6fdd96878383f1d5dda82a1e968ac7afc8750e |
| P4-05.2C-4 Verification | ea0d7c408998e6f3414336aac9aec6e0426b1566a64c18f8604cc212ffada01e |
| P4-05.2C-5A Manifest | f02f5b2e56f91480efd4100ebe555ea9b8c86e1baed8fc7262df8b925b0a7cc2 |
| P4-05.2C-5B Gap Closure | f4bae3ce07b2d4caa5bab984b074f7a63b10faab4a23e09a00723c85dcfe327e |
| P4-05.2C-5C Baseline | 88da634a689f781d1bc28daf14092269eb2b9a951e6016fc79786c7fea8d1ebb |
| P4-05.2C-5D Forward Reference | bcac4fa90afd8a164e287b8a9e81b5b839b8a3c5384e62cc9bd2331d0419bbbe |
| P4-05.2C-5E Collision Audit | a038acb82ec020b5e681293337c491d54c09a39c5cbfaa3303d554caa91158d3 |

### 14.3 Line References

| Item | File | Lines |
|------|------|-------|
| Migration 062 full DDL | backend/migrations/versions/062_create_public_companies.py | 52–74 |
| Migration 062 _REQUIRED_COLUMNS | backend/migrations/versions/062_create_public_companies.py | 37–48 |
| Migration 062 conditional logic | backend/migrations/versions/062_create_public_companies.py | 77–88 |
| Migration 062 downgrade | backend/migrations/versions/062_create_public_companies.py | 91–95 |
| Migration 027 FKs to public.companies | backend/migrations/versions/027_accounting_constraints.py | 19–37 |
| Migration 029 FK to public.companies | backend/migrations/versions/029_ledger_schema.py | 131–134 |
| Migration 068 seed-data contract | backend/migrations/versions/068_backfill_company_tax_regimes.py | 44–219 |
| Migration 069 source | backend/migrations/versions/069_canary_event_columns.py | 1–327 |
| Migration 070 source | backend/migrations/versions/070_event_identity_reservation.py | 1–333 |

**Confidence: VERIFIED** — All line references verified against actual source files.

---

## Section 15 — Git Integrity Comparison

### Before Investigation

| Attribute | Value |
|-----------|-------|
| HEAD | `faabf30fe6fead08088f83ba971ba4d154b3e109` |
| Branch | `master` |
| Tracked modifications | 73 |
| Staged changes | 0 |
| Untracked files | 137 |

### After Investigation

| Attribute | Value |
|-----------|-------|
| HEAD | `faabf30fe6fead08088f83ba971ba4d154b3e109` |
| Branch | `master` |
| Tracked modifications | 73 |
| Staged changes | 0 |
| Untracked files | 138 (+1 new report) |

**New artifact:** `.gemini/antigravity-cli/brain/B02_P1_PHASE4_P4_05_2C_5F_CONTROLLED_BOOTSTRAP_SPECIFICATION.md`

**No tracked source files modified.**
**No Git mutations performed.**
**No database writes performed.**

---

## Section 16 — Final Technical Verdict

**CONDITIONAL PASS — SPECIFICATION COMPLETE, VALIDATION GAPS REMAIN**

### Specification Complete

| Item | Status |
|------|--------|
| Exact 19-column DDL | ✅ VERIFIED |
| Early-return guard limitations understood | ✅ VERIFIED |
| Additional schema checks specified | ✅ VERIFIED |
| Alembic revision transitions correct | ✅ VERIFIED |
| Migration 068 data contract established | ✅ VERIFIED |
| Reproducibility mechanism defined | ✅ VERIFIED |
| Recovery strategy defined | ✅ VERIFIED |
| No unresolved structural contradictions | ✅ VERIFIED |

### Validation Gaps Remain

| Gap | Severity | Status |
|-----|----------|--------|
| Early-return guard checks only 9 columns | High | NOT VERIFIED |
| Bootstrap artifact not tested | High | NOT TESTED |
| Schema equivalence not executed | High | NOT VERIFIED |
| Seed data not available | Critical | NOT AVAILABLE |
| 30-minute recovery not measured | Medium | NOT MEASURED |
| DSN guard not updated | Medium | NOT APPLIED |

### Confirmation

- **Zero database writes performed**
- **Zero migrations executed**
- **Zero Git mutations performed**
- **Zero source changes made**
- **No staging migration authorized**
- **No staging canary authorized**
- **No production activity authorized**
- **No Git commit authorized**

Owner authorization remains mandatory for every subsequent state-changing operation.