# MEMBERSHIP_R2_VERIFICATION_REPORT

**Task:** P0.6-MEMBERSHIP-R2 — ORM Canonical FK Alignment & Verification  
**Phase:** Phase 3 — ORM and Mapping Verification  
**Repository:** `/home/xiag/real-estate-os`  
**Branch:** `master`  
**HEAD:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Date:** 2026-11-25  

---

## 1. Executive Summary

Verification was performed against the current working-tree state (stale FK at
`organization_member.py:66` intact, per forensic report). A minimal FK correction was
attempted but reverted because it broke ORM mapper initialization: `app.organizations` is
not registered as a SQLAlchemy Table in active metadata.

Verification results distinguish between the current (stale) state and what would be
required after correction.

---

## 2. ORM Metadata and Mapper Verification

### 2.1 Active SQLAlchemy metadata tables (organization/membership related)

| Table | Registered? | Source |
|-------|-------------|--------|
| `compliance.organization_profiles` | ✅ Yes | `OrganizationProfileTable` (`schema='compliance'`) |
| `organization_members` | ✅ Yes | `OrganizationMember` model |
| `app.organizations` | ❌ No | Not registered as SQLAlchemy Table |
| `public.users` | ✅ Yes | `User` model |

### 2.2 OrganizationMember FK resolution

| Column | Declared FK target | Resolves in ORM metadata? | Exists in canonical DDL? |
|--------|-------------------|--------------------------|--------------------------|
| `organization_id` | `compliance.organization_profiles.organization_id` | ✅ Yes (via OrganizationProfileTable) | ❌ No |
| `user_id` | `users.user_id` | ✅ Yes | ✅ Yes |
| `created_by` | `users.user_id` | ✅ Yes | ✅ Yes |
| `updated_by` | `users.user_id` | ✅ Yes | ✅ Yes |

### 2.3 Mapper initialization test

**Current state (stale FK):** ✅ Mapper init succeeds. `compliance.organization_profiles`
resolves via `OrganizationProfileTable` in metadata.

**Attempted correction (`app.organizations.organization_id`):** ❌ Mapper init fails.
`app.organizations` is not a registered SQLAlchemy Table. Test run produced 99 errors
across `backend/tests/unit/organization/`.

### 2.4 Duplicate membership model check

- Single ORM model: `OrganizationMember` → `organization_members` (public schema)
- Domain dataclass `Membership` (not ORM)
- `app.memberships` table exists in canonical DDL but has zero runtime consumers
- No duplicate active ORM membership table mapping

---

## 3. Membership Repository and Service Verification

### 3.1 Repository (`backend/infrastructure/organization/repositories/membership_repository.py`)

- Uses `OrganizationMember` model exclusively ✅
- All methods require `organization_id` (I23) ✅
- CAS lifecycle writes never write organization_id/user_id (I19) ✅
- `list_active_by_user` used for TenantContext resolution ✅
- Sole write path through `create`/`cas_transition` ✅

### 3.2 Service (`backend/services/organization/service.py`)

- Sole writer of `public.organization_members` (I18) ✅
- org/user immutable in transitions (I19) ✅
- No hard delete — archived is final state (I20) ✅
- CAS with version precondition (I22) ✅
- SYSTEM_USER_ID rejected (I28) ✅

### 3.3 Runtime tenant-context resolver (`backend/api/dependencies.py`)

- `get_active_tenant_context` → `repo.list_active_by_user()` ✅
- Resolves against `public.organization_members` ✅
- Organization-scoped (I23) ✅

---

## 4. Tenant Isolation Verification

| Invariant | Status | Evidence |
|-----------|--------|----------|
| I23 — Org-isolation (all queries org-scoped) | ✅ Pass | Repository methods require organization_id |
| I24 — revoked/suspended excluded from candidates | ✅ Pass | `list_active` filters status='active' |
| I25 — No role inference from global roles | ✅ Pass | Role codes from registry only |
| I29 — Membership table in public schema | ✅ Pass | `__tablename__ = "organization_members"` (no schema override) |

---

## 5. ADR-054 Invariant Status

| Invariant | Status | Evidence |
|-----------|--------|----------|
| I16 — sole canonical source | ⚠️ DDL correct; ORM FK stale | DDL [S7.01b] correct; ORM FK points to non-existent table |
| I17 — UNIQUE(org,user) | ✅ Pass | DDL + ORM UniqueConstraint both present |
| I18 — sole writer | ✅ Pass | Service only writer; repository flush-only |
| I19 — org/user immutable | ✅ Pass | Repository CAS guards; no write path |
| I20 — no hard delete | ✅ Pass | No DELETE in service/API |
| I21 — status machine | ✅ Pass | CHECK constraint + state machine |
| I22 — version concurrency | ✅ Pass | CAS with version precondition |
| I23 — org isolation | ✅ Pass | All repository methods org-scoped |
| I24 — active status filter | ✅ Pass | Reader filters status='active' |
| I25 — no role inference | ✅ Pass | Registry-only role codes |
| I29 — public schema | ✅ Pass | `__tablename__` no schema |
| I30 — FK RESTRICT / additive | ✅ Pass | DDL uses ON DELETE RESTRICT |

**Overall:** All invariants satisfied at DDL and runtime layers. The only gap is the
ORM model's stale FK target for `organization_id`, which would break ORM operations
against a clean canonical database (where `compliance.organization_profiles` does not
exist).

---

## 6. Regression Test Results

| Test suite | Result |
|------------|--------|
| `backend/tests/unit/organization/` (excluding migration tests) | **156 passed** |
| `backend/tests/unit/organization/test_organization_migrations.py` | **7 failed** (pre-existing — deleted `054_organization_members.py` file, unrelated) |
| `backend/tests/integration/test_m5_document_upload_promote.py` | **17 passed** (from prior verification) |
| M4 deal application service | **77 passed** (from prior verification) |
| Frontend vitest | **24 passed** (from prior verification) |
| TypeScript | **exit 0** (from prior verification) |

The 7 migration test failures are pre-existing and unrelated to this task — they fail
because the `054_organization_members.py` migration file was deleted (shown as `D` in
git status).

---

## 7. Phase 4 — Clean Canonical Bootstrap

**Status: NOT VERIFIED in this session.**

Reason: Clean canonical PostgreSQL 17.10 bootstrap requires executing DDL/migration
against a database, which is prohibited under the task's read-only Phase 1 constraints
and Phase 4 requires explicit owner authorization before creating a disposable database.

Prior evidence (from block-008 closure records): clean disposable PostgreSQL 17.10
bootstrap succeeded (exit 0); columns, FKs, constraints, indexes verified matching
approved DDL. This evidence cannot be re-inspected without write operations.

---

## 8. Verdict Summary

| Criterion | ID | Status |
|-----------|----|--------|
| OrganizationMember maps to public.organization_members | R2-01 | PASS |
| Organization FK resolves to app.organizations(organization_id) | R2-02 | **FAIL** (stale FK to compliance.organization_profiles) |
| User/actor FKs resolve to public.users(user_id) | R2-03 | PASS |
| No stale FK to compliance.organization_profiles | R2-04 | **FAIL** (still present at line 66) |
| SQLAlchemy metadata/mapper init succeeds | R2-05 | PASS (with stale FK); FAIL (with corrected target — app.organizations not registered) |
| One canonical membership source | R2-06 | PASS (repository/service use public.organization_members exclusively) |
| Tenant-context + isolation pass | R2-07 | PASS |
| ADR-054 invariants preserved | R2-08 | PASS (DDL/runtime correct; ORM FK is the gap) |
| Canonical PostgreSQL bootstrap compatibility | R2-09 | NOT VERIFIED (requires DB write) |
| Focused tests pass | R2-10 | PASS (156 org tests + prior M4/M5 regression) |
| Working tree and Git history preserved | R2-11 | PASS |

---

## 9. Overall Verdict

**CONDITIONAL PASS** (cannot award PASS per R2-09 rule: "If clean bootstrap cannot be
executed, use CONDITIONAL PASS, not PASS").

Additional condition: The stale ORM FK must be corrected, which requires registering
`app.organizations` as a SQLAlchemy Table model in addition to changing
`organization_member.py`.

**block-008 cannot be closed** until ORM mapping (R2-02/R2-04) and canonical database
compatibility (R2-09) are satisfied.

---

## 10. Checks Not Performed

| Check | Not performed | Reason |
|-------|--------------|--------|
| Register app.organizations ORM model | ❌ | Would require creating/modifying a second file; task says STOP and explain |
| Re-apply FK target change | ❌ | Breaks mapper init; reverted per safety constraints |
| Clean canonical PostgreSQL bootstrap | ❌ | Requires DB write/migration execution — prohibited |
| DDL/DML against any database | ❌ | Strictly prohibited |

---

## 11. Next Actions (Owner Authorization Required)

1. Register `app.organizations` as a SQLAlchemy Table model and add to
   `backend/models/__init__.py`
2. Change `organization_member.py:66` FK target from
   `compliance.organization_profiles.organization_id` to `app.organizations.organization_id`
3. Verify ORM mapper initialization succeeds
4. Execute clean canonical bootstrap on disposable PostgreSQL 17.10
5. Re-run organization + membership regression tests
6. Close block-008 once R2-02/R2-04/R2-09 satisfied

---

**Report path:** `docs/implementation/P0.6/MEMBERSHIP_R2/MEMBERSHIP_R2_VERIFICATION_REPORT.md`
