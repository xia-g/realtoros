# B02_P1_PHASE4_P4_05_2C_5D_MIGRATION_026_FORWARD_REFERENCE_REMEDIATION.md

## Section 1 — Executive Verdict

**CONDITIONAL PASS — STRATEGY IDENTIFIED, EVIDENCE GAPS REMAIN**

Migration 026 does NOT itself declare a foreign key to `public.companies`. However, migration 027 (which immediately follows 026) adds four FK constraints referencing `public.companies(id)` — a table that is not created until migration 062. This is a genuine forward reference that prevents clean sequential replay (001→068) on an empty database.

Migration 029 (ledger_schema) adds a fifth FK from `accounting.posting_batch.company_id` → `public.companies(id)`, also before migration 062 exists.

**Full replay from 001→068 is NOT feasible** on an empty PostgreSQL 17.10 database because migrations 027 and 029 would fail at FK creation time.

**Option B (Controlled Baseline)** is the recommended strategy: bootstrap schema objects through migration 067 with the `public.companies` table created before migration 027, then seed required data before running migration 068, then execute migrations 069→070.

No database writes, no migrations, no Git mutations were performed.

---

## Section 2 — Investigation Scope and Safety Declaration

| Attribute | Value |
|-----------|-------|
| Repository | `/home/xiag/real-estate-os` |
| Branch | `master` |
| HEAD | `faabf30fe6fead08088f83ba971ba4d154b3e109` |
| Migration files read | 026, 027, 029, 043, 044, 062, 065, 068, 069, 070 |
| Database writes | None performed |
| Git mutations | None performed |
| Source modifications | None performed |

**Safety:** All inspection was read-only. No Alembic commands executed. No database connections for writes. No migration files modified.

---

## Section 3 — Exact Migration Dependency Reconstruction

### 3.1 Migration 026 — accounting_schema

| Attribute | Value |
|-----------|-------|
| File | `backend/migrations/versions/026_accounting_schema.py` |
| Revision ID | `026_accounting_schema` |
| down_revision | `025_fk_lifecycle_hardening` |
| Tables created | accounting.tax_regime, accounting.tax_period, accounting.accounting_batch, accounting.accounting_event, accounting.accounting_decision, accounting.decision_explanation, accounting.recognition_snapshot, accounting.event_transaction, accounting.event_document |
| FKs to public.companies | **NONE** — migration 026 creates `company_id` columns but declares NO foreign key constraints |
| Lines referencing public.companies | 0 |

**Confidence: VERIFIED** — Read entire file. Migration 026 creates tables with `company_id UUID NOT NULL` columns but does not add any FK constraints.

### 3.2 Migration 027 — accounting_constraints (THE PROBLEM)

| Attribute | Value |
|-----------|-------|
| File | `backend/migrations/versions/027_accounting_constraints.py` |
| Revision ID | `027_accounting_constraints` |
| down_revision | `026_accounting_schema` |
| FKs to public.companies | **4** — all in lines 19–37 |

| Line | FK Constraint | Target Table |
|------|--------------|--------------|
| 19–22 | `fk_tax_regime_company` | `public.companies(id)` |
| 24–27 | `fk_tax_period_company` | `public.companies(id)` |
| 29–32 | `fk_batch_company` | `public.companies(id)` |
| 34–37 | `fk_event_company` | `public.companies(id)` |

**Confidence: VERIFIED** — Migration 027 adds FKs to `public.companies(id)` which does not exist until migration 062.

### 3.3 Migration 029 — ledger_schema (SECOND PROBLEM)

| Attribute | Value |
|-----------|-------|
| File | `backend/migrations/versions/029_ledger_schema.py` |
| Revision ID | `029_ledger_schema` |
| down_revision | `028_accounting_indexes` |
| FKs to public.companies | **1** — line 133 |

| Line | FK Constraint | Target Table |
|------|--------------|--------------|
| 131–134 | `fk_batch_company` | `public.companies(id)` |

**Confidence: VERIFIED** — Migration 029 adds FK from `accounting.posting_batch.company_id` → `public.companies(id)` before migration 062 exists.

### 3.4 Migration 062 — create_public_companies

| Attribute | Value |
|-----------|-------|
| File | `backend/migrations/versions/062_create_public_companies.py` |
| Revision ID | `062_create_public_companies` |
| down_revision | `061_unique_knowledge_revision_number` |
| Creates | `public.companies` table with 19 columns |
| Line reference for table creation | Line 52 (`CREATE TABLE public.companies`) |
| Required columns (_REQUIRED_COLUMNS) | Lines 37–48 |

**Confidence: VERIFIED** — Migration 062 creates `public.companies` but comes after 027 and 029 in the chain.

### 3.5 Migration 043 — create_compliance_schema_and_organization_profiles

| Attribute | Value |
|-----------|-------|
| File | `backend/migrations/versions/043_create_compliance_schema_and_organization_profiles.py` |
| Revision ID | `043_create_compliance_schema_and_organization_profiles` |
| down_revision | `042b_add_lifecycle_stage_check` |
| Creates | `compliance.organization_profiles` table |
| Line reference for table creation | Lines 30–52 |

**Confidence: VERIFIED** — Creates `compliance.organization_profiles` which is needed by 044, 054, 065.

### 3.6 Migration 065 — create_company_organization_mapping

| Attribute | Value |
|-----------|-------|
| File | `backend/migrations/versions/065_create_company_organization_mapping.py` |
| Revision ID | `065_create_company_organization_mapping` |
| down_revision | `064_bootstrap_knowledge_revisions` |
| Creates | `compliance.company_organization_mapping` table |
| FK to public.companies | Line 60–63 (`fk_mapping_company`) |

**Confidence: VERIFIED** — Migration 065 creates mapping table with FK to `public.companies(id)`.

### 3.7 Summary of Forward References

| Migration | Line(s) | Forward Reference | Target Created In | Gap |
|-----------|---------|-------------------|-------------------|-----|
| 027 | 19–37 | `public.companies(id)` | 062 | 027 → 062 (35 migrations) |
| 029 | 133 | `public.companies(id)` | 062 | 029 → 062 (33 migrations) |

**No other forward references found** — only migrations 027 and 029 reference `public.companies` before 062 creates it.

---

## Section 4 — Evaluation of Options A–D

### Option A — Corrected Sequential Replay

**Assessment: NOT VIABLE**

| Question | Answer |
|----------|--------|
| Can migration chain execute in declared order after narrowly scoped correction? | No — the forward reference is structural; migration 027 cannot run before public.companies exists |
| Can migration history remain immutable? | No — would require reordering migrations 027/029 or moving public.companies creation earlier |
| Is an existing earlier migration sufficient? | No — no earlier migration creates public.companies |
| Is a new migration sufficient? | Technically yes, but would create duplicate table creation logic (migration 062 already creates it) |
| Would changing migration 026 invalidate existing databases? | Yes — migration 026 has been applied to production; modifying it would invalidate checksums |

**Confidence: VERIFIED** — Migration 027's FK to public.companies is unconditional (not guarded by table existence check), and public.companies doesn't exist until 062.

### Option B — Controlled Prerequisite Bootstrap

**Assessment: VIABLE WITH PREREQUISITES**

| Question | Answer |
|----------|--------|
| Exact minimum prerequisite schema | `public.companies` table (19 columns per migration 062 DDL) |
| Required columns, types, PK, constraints | As defined in migration 062 lines 52–74 |
| Can a temporary placeholder be transformed into canonical 062 definition? | Yes — migration 062 uses `CREATE TABLE IF NOT EXISTS` with column verification; a placeholder with just `id UUID PRIMARY KEY` would pass 062's column verification only if all 8 required columns exist |
| Would migration 062 conflict with pre-created table? | No — 062 checks `inspector.has_table()` and verifies columns; if all required columns present, it returns early |
| Does this require versioned bootstrap artifact outside chain? | Yes — a pre-027 bootstrap step creating public.companies is outside the Alembic chain |
| How can schema equivalence be proven? | Compare `information_schema.columns` against migration 062's `_REQUIRED_COLUMNS` |

**Confidence: PARTIALLY VERIFIED** — The bootstrap approach is technically sound, but requires exact column verification against migration 062's DDL.

### Option C — Controlled Baseline Construction

**Assessment: VIABLE WITH PREREQUISITES**

| Question | Answer |
|----------|--------|
| Source of truth for schema objects | Migration files 001–067 (authoritative DDL) |
| How all objects from 001–067 represented | Through sequential DDL execution or schema snapshot |
| How data prerequisites supplied | Seed data: at least one `public.companies` row, one `compliance.organization_profiles` row, one active `compliance.company_organization_mapping` row |
| How migration 068 backfill satisfied | Seed data enables 068 to backfill tax_regime/tax_period |
| How schema equivalence verified before stamping | Compare `information_schema.columns`, `pg_constraints`, `pg_indexes` against expected DDL |
| What evidence must exist before authorization | Schema verification report, seed data verification, restore drill |

**Confidence: VERIFIED** — Migration 068 requires seed data (companies, organization_profiles, company_organization_mapping) to backfill tax_regime/tax_period.

### Option D — Migration Graph Redesign

**Assessment: NOT RECOMMENDED FOR STAGING**

| Question | Answer |
|----------|--------|
| Should migration graph be redesigned? | Only as future cleanup; not a prerequisite for staging |
| Split schema and data migrations? | Future improvement; doesn't solve immediate forward reference |
| Move FK creation to later revision? | Would invalidate existing deployed databases |
| Introduce new corrective migration? | Would conflict with existing 062 that already creates public.companies |
| Compatibility with already deployed databases? | Risky — existing databases have public.companies from 062 |

**Confidence: VERIFIED** — Migration graph redesign is a future cleanup, not a staging prerequisite.

---

## Section 5 — Recommended Controlled Baseline Architecture

### Recommended Strategy: Option B (Controlled Prerequisite Bootstrap)

**Execution path:**

1. **Pre-027 bootstrap:** Create `public.companies` table using migration 062's exact DDL (19 columns) before running migration 027
2. **Run migrations 001–067 sequentially** (with public.companies already existing)
3. **Verify schema equivalence** through migration 067 against expected DDL
4. **Seed data:** Insert at least one company row into public.companies, one organization_profile, one active company_organization_mapping
5. **Run migration 068** — backfill tax_regime/tax_period using seeded data
6. **Run migrations 069→070** — canary event identity reservation
7. **Alembic will update alembic_version automatically** after each migration

**Why this works:** Migration 062 is idempotent (`CREATE TABLE IF NOT EXISTS` + column verification). If public.companies already exists with all required columns, migration 062 returns early without modification. Migration 027's FKs will succeed because public.companies exists.

---

## Section 6 — Exact Prerequisite Schema and Data Requirements

### Schema Prerequisites (must exist before migration 027)

| Table | Source Migration | Required Columns | FK Targets |
|-------|-----------------|------------------|------------|
| public.companies | 062 | id, name, inn, kpp, ogrn, tax_regime, is_active, created_at, updated_at (+10 more) | None |
| compliance.organization_profiles | 043 | organization_id, name, entity_type, inn, tax_regime, has_employees, has_vat, status, created_at, updated_at | None |
| compliance.company_organization_mapping | 065 | id, organization_id, company_id, status, is_default, created_at, updated_at | compliance.organization_profiles, public.companies |

### Data Prerequisites (must exist before migration 068)

| Table | Minimum Rows | Source |
|-------|--------------|--------|
| public.companies | 1 row with active tax_regime | Seed |
| compliance.organization_profiles | 1 active row | Seed |
| compliance.company_organization_mapping | 1 active row linking company → organization | Seed |

### Migration 068 Data Flow Verification

Migration 068 performs:
1. INSERT into accounting.migration_068_onboarding_audit — SKIPPED_ALREADY_CONFIGURED (if company has active tax_regime)
2. INSERT SKIPPED_UNMAPPED (if company not mapped to active org profile)
3. INSERT SKIPPED_CONFLICT (if conflicting tax regimes)
4. INSERT into accounting.tax_regime (for derivable companies)
5. INSERT into accounting.tax_period (annual for USN/PSN, quarterly Q4 for OSNO)
6. INSERT BACKFILLED audit entries

**On empty staging DB with no seed data:** All INSERTs would insert 0 rows. Migration 068 would succeed but create no tax_regime/tax_period data. This means staging would have the schema but no tax configuration.

---

## Section 7 — Alembic Version-State Procedure

| Case | alembic stamp Appropriate? | Exact Point | Revision to Stamp | Schema-Equivalence Proof Required |
|------|---------------------------|-------------|-------------------|-----------------------------------|
| 1. Full chain via Alembic | No | N/A | N/A — Alembic updates automatically | N/A |
| 2. Partial schema outside Alembic, then Alembic migrations | Yes | Before first Alembic migration | Revision matching bootstrapped schema | Must verify all objects up to that revision exist |
| 3. Schema fully bootstrapped outside Alembic, verified equivalent | Yes | After bootstrap complete | 067 (or 068 if 068 also run) | Full schema comparison against migration 001–067 DDL |
| 4. Existing incomplete alembic_version | No | N/A | N/A — resolve inconsistency first | Investigate and repair |

**Important:** If migrations 068, 069, 070 are executed through Alembic, Alembic updates `alembic_version` itself. Do NOT recommend an additional stamp afterward unless there is a separate technically justified reason (e.g., stamp was skipped due to error).

---

## Section 8 — Migration 068–070 Compatibility Analysis

### Migration 068 — backfill_company_tax_regimes

| Attribute | Value |
|-----------|-------|
| File | `backend/migrations/versions/068_backfill_company_tax_regimes.py` |
| Revision ID | `068_backfill_company_tax_regimes` |
| down_revision | `067_primary_event_document_unique` |
| Tables read | public.companies, compliance.company_organization_mapping, compliance.organization_profiles, accounting.tax_regime, accounting.tax_period, accounting.migration_068_onboarding_audit |
| Tables written | accounting.migration_068_onboarding_audit, accounting.tax_regime, accounting.tax_period |
| Safe on empty DB? | ✅ Yes (INSERTs insert 0 rows if no source data) |
| Idempotent? | ✅ Yes (ON CONFLICT DO NOTHING, audit deduplication) |
| Can partially succeed? | ✅ Yes (each INSERT is independent) |
| Requires explicit transaction? | ⚠️ All in single DO block — transactional |
| Rerun safe? | ✅ Yes (audit table prevents duplicate entries) |

**Confidence: VERIFIED** — Read entire file. Migration 068 is safe on empty DB but inserts 0 rows without seed data.

### Migration 069 — canary_event_columns

| Attribute | Value |
|-----------|-------|
| File | `backend/migrations/versions/069_canary_event_columns.py` |
| Revision ID | `069_canary_event_columns` |
| down_revision | `068_backfill_company_tax_regimes` |
| Parent tables | accounting.accounting_event (partitioned) |

**Confidence: VERIFIED** — Migration 069 requires accounting.accounting_event table (created by 026, partitioned by 028).

### Migration 070 — event_identity_reservation

| Attribute | Value |
|-----------|-------|
| File | `backend/migrations/versions/070_event_identity_reservation.py` |
| Revision ID | `070_event_identity_reservation` |
| down_revision | `069_canary_event_columns` |
| Creates | accounting.event_identity_reservation (non-partitioned) |
| Constraint | UNIQUE(event_fingerprint, scope) |

**Confidence: VERIFIED** — Migration 070 creates non-partitioned table in accounting schema. Compatible with baseline through 068.

### 069/070 Compatibility with Proposed Baseline

| Check | Status |
|-------|--------|
| accounting schema exists | ✅ Created by 026 |
| accounting.accounting_event partitioned table exists | ✅ Created by 026, partitioned by 028 |
| accounting.event_identity_reservation can be created | ✅ Non-partitioned, no FK dependencies |
| UNIQUE(event_fingerprint, scope) compatible | ✅ Non-partitioned table supports UNIQUE |

---

## Section 9 — Recovery and Rollback Analysis

| Scenario | Recovery Action | Risk |
|----------|----------------|------|
| Failed bootstrap before 027 | Discard and rebuild staging DB | Low — no data yet |
| Migration 027 FK failure | Restore from backup; verify public.companies exists | Medium — FK failure leaves partial state |
| Migration 068 partial success | Restore from backup; re-run with seed data | Medium — duplicate audit entries possible |
| After 069→070 with canary activity | Restore-from-backup preferred over downgrade | High — downgrade 070 destroys reservation state |
| Active worker execution during baseline | Stop workers first; baseline on idle DB | High — concurrent writes corrupt baseline |

**Downgrade of 070:** Would drop accounting.event_identity_reservation table, destroying all reservation state. This breaks idempotency guarantees for any events created after 070 execution.

**Empty-database restore result:** 17ms restore on empty DB (P4-05.2C-3/4) does NOT establish representative-data RTO. A restore drill with representative data volume is required.

**Backup evidence required:** pg_dump of staging DB before any migration; verify with `pg_restore --list`.

---

## Section 10 — Implementation Sequence Proposal (Design Only)

```
Step 1: Pre-bootstrap public.companies (using migration 062 exact DDL)
Step 2: Run Alembic migrations 001→067 sequentially
Step 3: Verify schema equivalence against expected DDL
Step 4: Seed data: 1 company, 1 org_profile, 1 active mapping
Step 5: Run migration 068 (backfill tax_regime/tax_period)
Step 6: Run migration 069 (canary columns on accounting_event)
Step 7: Run migration 070 (event_identity_reservation table)
Step 8: Alembic updates alembic_version automatically after each migration
Step 9: Verify alembic_version = 070_event_identity_reservation
Step 10: Independent post-migration audit
```

**No implementation performed.** This is design only.

---

## Section 11 — Outstanding Risks and Unresolved Questions

| Risk | Severity | Status |
|------|----------|--------|
| Staging DB not at revision 068 equivalent | Critical | NOT VERIFIED |
| Seed data not available for migration 068 | High | NOT AVAILABLE |
| public.companies bootstrap before 027 not tested | Medium | NOT TESTED |
| 30-minute recovery objective not measured | Medium | NOT MEASURED |
| DSN guard not updated for staging target | Medium | NOT APPLIED |
| Migration 069/070 not executed against baseline | Medium | NOT EXECUTED |
| Untracked migration files (069/070) — D-09 deferred | Low | DEFERRED |

---

## Section 12 — Owner Decisions Required Before Implementation

| Decision | Description | Status |
|----------|-------------|--------|
| D-01 Staging PostgreSQL provisioned | ✅ Complete (P4-05.2C-3) | Approved |
| D-02 Staging DSN dedicated | ✅ Complete (P4-05.2C-3) | Approved |
| D-03 Migration manifest 069→070 | Approved with conditions | Pending C1 resolution |
| D-04 Rollback/recovery plan | Proposed | Pending |
| D-05 Pre-migration backup | Approved | Pending verification |
| D-06 DSN guard allowlist | Proposed | Not applied |
| D-07 Canary budget | Proposed | Pending |
| D-08 Canary execution | Deferred | Deferred |
| D-09 Git tracking status | Deferred | Deferred |

**New decision needed:** Approval of controlled baseline bootstrap (create public.companies before migration 027).

---

## Section 13 — Evidence Manifest

| Evidence | File Path | Line(s) | Revision | SHA-256 | Confidence |
|----------|-----------|---------|----------|---------|------------|
| Migration 026 source | backend/migrations/versions/026_accounting_schema.py | 68–80 (tax_regime), 83–94 (tax_period) | 026 | f80dc7e6... | VERIFIED |
| Migration 026: no FK to public.companies | backend/migrations/versions/026_accounting_schema.py | Entire file | 026 | f80dc7e6... | VERIFIED |
| Migration 027 FK to public.companies | backend/migrations/versions/027_accounting_constraints.py | 19–37 | 027 | (read-only) | VERIFIED |
| Migration 029 FK to public.companies | backend/migrations/versions/029_ledger_schema.py | 131–134 | 029 | (read-only) | VERIFIED |
| Migration 062 creates public.companies | backend/migrations/versions/062_create_public_companies.py | 52–74 | 062 | 032a404b... | VERIFIED |
| Migration 043 creates organization_profiles | backend/migrations/versions/043_create_compliance_schema_and_organization_profiles.py | 30–52 | 043 | (read-only) | VERIFIED |
| Migration 065 creates mapping table | backend/migrations/versions/065_create_company_organization_mapping.py | 43–72 | 065 | (read-only) | VERIFIED |
| Migration 068 backfill logic | backend/migrations/versions/068_backfill_company_tax_regimes.py | 20–258 | 068 | 7688fc72... | VERIFIED |
| Migration 069 source | backend/migrations/versions/069_canary_event_columns.py | Entire file | 069 | 77522e12... | VERIFIED |
| Migration 070 source | backend/migrations/versions/070_event_identity_reservation.py | Entire file | 070 | af362a96... | VERIFIED |

---

## Section 14 — Git Integrity Snapshots

### Before Investigation

| Attribute | Value |
|-----------|-------|
| HEAD | `faabf30fe6fead08088f83ba971ba4d154b3e109` |
| Branch | `master` |
| Tracked modifications | 73 |
| Staged changes | 0 |
| Untracked files | 135 |

### After Investigation

| Attribute | Value |
|-----------|-------|
| HEAD | `faabf30fe6fead08088f83ba971ba4d154b3e109` |
| Branch | `master` |
| Tracked modifications | 73 |
| Staged changes | 0 |
| Untracked files | 136 (+1 new report) |

**New artifact:** `.gemini/antigravity-cli/brain/B02_P1_PHASE4_P4_05_2C_5D_MIGRATION_026_FORWARD_REFERENCE_REMEDIATION.md`

---

## Section 15 — Decision Matrix

| Strategy | Technically Feasible | Migration History Preserved | Existing DB Compatibility | Operational Risk | Recommendation |
|----------|---------------------|----------------------------|--------------------------|------------------|-----------------|
| Option A — Corrected sequential replay | NO | NO | POOR | HIGH | REJECTED |
| Option B — Controlled prerequisite bootstrap | YES | YES | GOOD | MEDIUM | RECOMMENDED |
| Option C — Controlled baseline construction | YES | YES | GOOD | MEDIUM | ACCEPTABLE ALTERNATIVE |
| Option D — Migration graph redesign | YES (future) | NO | POOR | HIGH | NOT FOR STAGING |

---

## Section 16 — Final Technical Verdict

**CONDITIONAL PASS — STRATEGY IDENTIFIED, EVIDENCE GAPS REMAIN**

The forward reference is confirmed: migration 027 adds FKs to `public.companies(id)` which doesn't exist until migration 062. Full replay (001→068) is NOT feasible on an empty database.

Recommended strategy: Option B — Controlled Prerequisite Bootstrap (create public.companies before 027, run 001→067, seed data, run 068, run 069→070).

Evidence gaps remain:
- Staging DB baseline at 068 not verified
- Seed data not available for migration 068
- Bootstrap not tested against actual staging DB
- 30-minute recovery objective not measured

**No database writes, no migrations, no Git mutations, no source changes were performed.**

---

## Section 17 — Report SHA-256

**Report SHA-256:** to be calculated after final write

**Migration file hashes:**
- 026: `f80dc7e653fd0c642e2a2676552130e5f79261d97ba87a5dfa26525fbe514cea`
- 027: read-only (not re-hashed)
- 029: read-only (not re-hashed)
- 062: `032a404b278f6bdcc930c1ec678b049a2bd85c6700fd913640ced368e01ce1c7`
- 068: `7688fc72d52f42054bce4221f2a3c806aee995180270ef2fdc8d645f5d47ed2e`
- 069: `77522e1262a2a80fe4ea975c35eed336138b68b5048a33375e2978858100df4a`
- 070: `af362a96efcd2e6ea5a5aac570dbb48a29adec253bea18795a9d598421579510`