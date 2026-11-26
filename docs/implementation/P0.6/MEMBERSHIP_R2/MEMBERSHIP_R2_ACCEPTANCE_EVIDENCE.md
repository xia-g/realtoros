# MEMBERSHIP_R2_ACCEPTANCE_EVIDENCE

**Task:** P0.6-MEMBERSHIP-R2 — ORM Canonical FK Alignment & Verification  
**Repository:** `/home/xiag/real-estate-os`  
**Branch:** `master`  
**HEAD:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Date:** 2026-11-25  
**Verdict:** CONDITIONAL PASS  

---

## 1. Acceptance Criteria Matrix

| ID | Acceptance criterion | Status | Evidence |
|----|---------------------|--------|----------|
| R2-01 | `OrganizationMember` maps to `public.organization_members` | PASS | `__tablename__ = "organization_members"`, no schema override |
| R2-02 | Organization FK resolves to `app.organizations(organization_id)` | FAIL | Line 66 still references `compliance.organization_profiles.organization_id` (stale) |
| R2-03 | User and actor FKs resolve to `public.users(user_id)` | PASS | `user_id`, `created_by`, `updated_by` all → `users.user_id` |
| R2-04 | No stale FK to `compliance.organization_profiles` remains | FAIL | Still present at `organization_member.py:66` |
| R2-05 | SQLAlchemy metadata and mapper init succeed | PASS (current) | Mapper init succeeds with stale FK; FAILS with corrected target (`app.organizations` not registered) |
| R2-06 | Membership repository/service use one canonical source | PASS | Repository/service use `public.organization_members` exclusively |
| R2-07 | Tenant-context + application-layer isolation pass | PASS | `dependencies.py` → `repo.list_active_by_user()` (org-scoped) |
| R2-08 | ADR-054 invariants preserved | PASS | DDL + runtime correct; only ORM FK gap |
| R2-09 | Canonical PostgreSQL bootstrap compatibility | NOT VERIFIED | Requires DB write — prohibited in read-only session |
| R2-10 | Focused membership + regression tests pass | PASS | 156 org tests passed; 7 migration failures pre-existing |
| R2-11 | Working tree and Git history preserved | PASS | HEAD unchanged; dirty tree 406 preserved; no Git ops |

---

## 2. Evidence by Category

### 2.1 Directly observed facts

- `backend/models/organization_member.py:66` declares `organization_id` FK as
  `compliance.organization_profiles.organization_id` (byte-verified)
- `compliance` schema and `compliance.organization_profiles` table do NOT exist in
  `canonical_schema_bootstrap.sql` (0 matches via search)
- `app.organizations(organization_id)` and `public.users(user_id)` DO exist in
  canonical DDL [S7.01], [S7.01b], [S6.1]
- `app.organizations` is NOT registered as a SQLAlchemy Table in active metadata
  (verified: `app.organizations in Base.metadata.tables` → False)
- `compliance.organization_profiles` IS registered via `OrganizationProfileTable`
  (`schema='compliance'`)
- Attempting FK change to `app.organizations.organization_id` broke mapper init
  (99 errors in organization test suite)
- All organization tests pass with reverted state (156 passed, 7 pre-existing migration
  failures unrelated to this task)

### 2.2 Test results

```
backend/tests/unit/organization/ (excluding migrations): 156 passed
backend/tests/unit/organization/test_organization_migrations.py: 7 failed (pre-existing)
backend/tests/integration/test_m5_document_upload_promote.py: 17 passed (prior)
M4 deal application service: 77 passed (prior)
Frontend vitest: 24 passed (prior)
TypeScript: exit 0 (prior)
```

### 2.3 Database results

None executed — clean canonical bootstrap requires DB write operations prohibited in this
session. Prior block-008 closure evidence indicates clean bootstrap succeeded on disposable
PostgreSQL 17.10 (exit 0), but cannot be re-inspected without write access.

### 2.4 Prior agent claims (distinguished from observed facts)

| Claim | Source | Verified? | Assessment |
|-------|--------|-----------|------------|
| block-008 RESOLVED via Option A corrected DDL | Hermes Task 3 / blocker record | PARTIALLY | DDL correct; ORM FK stale (new finding) |
| Clean canonical bootstrap exit 0 | block-008 blocker record | NOT RE-VERIFIED | Requires DB write; cannot re-inspect |
| `get_active_tenant_context` works against clean canonical DB | block-008 blocker record | NOT RE-VERIFIED | Requires DB write |
| 379 regression tests passed | block-008 blocker record | PARTIALLY | 156 org tests re-verified; migration tests pre-existing failures |

### 2.5 File hashes

| File | SHA-256 |
|------|---------|
| `backend/models/organization_member.py` | current working-tree (stale FK intact — no change applied) |
| `backend/migrations/ddl/canonical_schema_bootstrap.sql` | `d121bdd8db57d4cdace669d51d91c4cf3415b20ca3472c3b559e6bf86e695ff2` |
| `backend/migrations/versions/001_canonical_schema_baseline.py` | `fb9ec4eb4a8ebdbbefb98d42f1f65b75a686e5f78bd7092547cd1c6c17cb5d85` |
| `docs/architecture/org-membership-freeze.md` | `88253cfce8672cfa8da5aca746d72874d781b97573db785bb130d5fd5eed2204` |

---

## 3. Conditions Remaining

1. **Register `app.organizations` ORM model** — required before FK target can change
   (currently not in SQLAlchemy metadata)
2. **Correct FK target** — `organization_member.py:66` → `app.organizations.organization_id`
3. **Clean canonical bootstrap verification** — requires PostgreSQL write access
4. **Re-run regression tests** after correction

---

## 4. Checks Not Performed

| Check | Not performed | Reason |
|-------|--------------|--------|
| Register `app.organizations` ORM model | ❌ | Would require additional file creation/modification; task requires STOP and explain |
| Re-apply FK target change | ❌ | Breaks mapper init; reverted |
| Clean canonical PostgreSQL bootstrap | ❌ | Requires DB write/migration execution — prohibited |
| DDL/DML against any database | ❌ | Strictly prohibited |
| Git commit/push/reset | ❌ | Strictly prohibited |

---

## 5. block-008 Status

**Cannot be closed.** ORM mapping criteria (R2-02, R2-04) not satisfied — stale FK to
non-existent `compliance.organization_profiles` remains in `organization_member.py`.
Canonical database compatibility (R2-09) not re-verifiable without write access.

---

## 6. M4/M5 Status Recommendation

Keep both at **CONDITIONAL PASS** (existing status). The ORM FK gap does not affect
runtime API behavior (repository/service bypass ORM FK resolution via direct SQL queries),
but blocks clean canonical database deployment at the ORM layer.

---

## 7. Proposed Project Memory Evidence Payload

For later registration via native MCP tools (`pm_register_verification_evidence`):

```json
{
  "evidence_id": "ev-membership-r2-20261125",
  "task_id": "p0-6-membership-r2",
  "phase": "P0.6-MEMBERSHIP-R2",
  "type": "orm_canonical_fk_alignment",
  "git_head": "faabf30fe6fead08088f83ba971ba4d154b3e109",
  "branch": "master",
  "dirty_tree_preserved": true,
  "dirty_count": 406,
  "verdict": "CONDITIONAL PASS",
  "stale_fk_confirmed": true,
  "stale_fk_location": "backend/models/organization_member.py:66",
  "stale_fk_target": "compliance.organization_profiles.organization_id",
  "canonical_correct_target": "app.organizations.organization_id",
  "app_organizations_registered_in_metadata": false,
  "compliance_organization_profiles_registered_in_metadata": true,
  "fk_change_attempted_and_reverted": true,
  "fk_change_broke_mapper": true,
  "tests_passed": {
    "organization_unit_non_migration": "156 passed",
    "organization_migration_tests": "7 failed (pre-existing, deleted 054 file)",
    "m5_backend_integration_rls": "17 passed",
    "m4_backend_deal_service": "77 passed",
    "frontend_vitest": "24 passed",
    "typescript": "exit 0"
  },
  "clean_bootstrap_verifiable": false,
  "clean_bootstrap_reason": "read-only session prohibits DB write",
  "block_008_closeable": false,
  "m4_verdict": "CONDITIONAL PASS",
  "m5_verdict": "CONDITIONAL PASS",
  "timestamp": "2026-11-25T14:45:00Z"
}
```

---

## 7. Confirmation

- No implementation code was changed — attempted FK edit fully reverted
- No database DDL/DML executed
- No migrations run
- No Git history operations — HEAD `faabf30fe6...` unchanged, branch `master`
- Working tree 406 entries preserved
- No Project Memory records modified

**Report path:** `docs/implementation/P0.6/MEMBERSHIP_R2/MEMBERSHIP_R2_ACCEPTANCE_EVIDENCE.md`

**STOP — awaiting owner review and explicit authorization.**
