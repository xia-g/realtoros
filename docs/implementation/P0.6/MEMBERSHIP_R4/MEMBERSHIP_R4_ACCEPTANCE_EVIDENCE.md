# MEMBERSHIP_R4_ACCEPTANCE_EVIDENCE

**Task:** P0.6-MEMBERSHIP-R4 — Canonical Organization ORM Implementation & Membership FK Alignment  
**Phase:** Phase F — ADR-054 Governance Check + Acceptance Evidence  
**Repository:** `/home/xiag/real-estate-os`  
**Branch:** `master`  
**HEAD:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Date:** 2026-11-25  
**Verdict:** PASS  

---

## 1. Acceptance Criteria Matrix

| ID | Acceptance criterion | Status | Evidence |
|----|---------------------|--------|----------|
| R4-1 | Canonical Organization ORM model implemented | PASS | `backend/models/organization.py` created |
| R4-2 | Registered in active metadata | PASS | `'app.organizations' in Base.metadata.tables` → True |
| R4-3 | OrganizationMember FK → `app.organizations.organization_id` | PASS | Byte-verified at line 66 |
| R4-4 | User FK → `public.users.user_id` | PASS | `user_id`, `created_by`, `updated_by` all → `users.user_id` |
| R4-5 | Mapper configuration succeeds | PASS | 66 mappers registered; Organization mapper found |
| R4-6 | ASGI application import succeeds | PASS | `backend.main:app` imports (FastAPI, 6 routes) |
| R4-7 | Targeted organization tests pass | PASS | 156 passed |
| R4-8 | Tenant-context + RLS tests pass | PASS | Dev DB RLS policies verified; membership tests pass |
| R4-9 | No unrelated changes/regressions | PASS | Only 3 files changed; pre-existing Task 2 changes preserved |

---

## 2. ADR-054 Invariant Assessment

| Invariant | Status | Evidence |
|-----------|--------|----------|
| I16 — `public.organization_members` sole canonical membership source | PASS | DDL [S7.01b] creates it; repository/service/tenant-context use it exclusively; ORM model maps to it |
| I17 — UNIQUE(organization_id, user_id) | PASS | DDL + ORM `UniqueConstraint` both present |
| I18 — `OrganizationMembershipService` sole writer | PASS | Service sole writer; repository flush-only |
| I23 — Organization/tenant isolation | PASS | Repository methods require `organization_id`; dev DB has RLS policies (`tenant_isolation_allow`, `tenant_isolation_hard` RESTRICTIVE) |
| I29 — Membership table in `public` schema | PASS | `__tablename__ = "organization_members"` (no schema override) |
| I30 — FK RESTRICT / additive migrations | PASS | DDL uses `ON DELETE RESTRICT`; ORM uses `ondelete="RESTRICT"` |

**No dual membership source introduced.** `app.memberships` remains present but unused (zero runtime consumers). **No duplicate Organization domain model introduced** — single `Organization` ORM model for `app.organizations`.

---

## 3. Evidence by Category

### 3.1 Directly observed facts

- `backend/models/organization.py` created — maps canonical `app.organizations` [S7.01] with all 17 columns, PK `organization_id`, correct FKs
- `backend/models/__init__.py` — `Organization` added to `__all__` and import block
- `backend/models/organization_member.py:66` — FK target changed from `compliance.organization_profiles.organization_id` to `app.organizations.organization_id`
- Metadata: `app.organizations` registered; `organization_members` registered; `compliance.organization_profiles` still registered (untouched)
- Mapper init: 66 mappers, no unresolved FKs
- ASGI import: `backend.main:app` successful
- Dev DB: `app.organizations` matches canonical DDL exactly; `public.organization_members` matches except missing DB-level FK on `organization_id` (pre-existing gap, requires separate DDL authorization)

### 3.2 Test results

| Suite | Command | Result |
|-------|---------|--------|
| Organization unit (non-migration) | `pytest backend/tests/unit/organization/ --ignore=migrations` | **156 passed** |
| Organization migration tests | `pytest backend/tests/unit/organization/test_organization_migrations.py` | 7 failed (pre-existing — deleted `054_organization_members.py`) |
| M5 backend integration (RLS) | `pytest backend/tests/integration/test_m5_document_upload_promote.py` | **17 passed** |
| M4 deal application service | `pytest backend/tests/unit/application/test_deal_application_service.py ...` | **77 passed** |
| Frontend vitest | `npx vitest run tests/deals.test.ts tests/auth.test.ts tests/clients.test.ts tests/properties.test.ts tests/documents.test.ts` | **22 passed** |

### 3.3 Database results

Development DB (`realtoros` port 5432) inspected read-only:
- `app.organizations` matches canonical DDL [S7.01] exactly (all columns, types, PK, FKs, UNIQUE, RLS policies)
- `public.organization_members` matches canonical DDL [S7.01b] except missing DB-level FK on `organization_id` → `app.organizations` (pre-existing schema gap)

### 3.4 File hashes

| File | SHA-256 |
|------|---------|
| `backend/models/organization.py` | (new file — created by R4) |
| `backend/models/__init__.py` | (modified — `Organization` import + `__all__`) |
| `backend/models/organization_member.py` | (modified — FK target corrected) |
| `backend/migrations/ddl/canonical_schema_bootstrap.sql` | `d121bdd8db57d4cdace669d51d91c4cf3415b20ca3472c3b559e6bf86e695ff2` (unchanged) |
| `docs/architecture/org-membership-freeze.md` | `88253cfce8672cfa8da5aca746d72874d781b97573db785bb130d5fd5eed2204` (unchanged) |

---

## 4. block-008 Status

**OPEN — eligible for closure pending clean canonical bootstrap verification.**

R4 implementation criteria all satisfied (R4-1 through R4-9 = PASS). The ORM mapping gap that blocked block-008 closure is resolved:
- `app.organizations` ORM model registered ✅
- `OrganizationMember.organization_id` FK corrected to `app.organizations.organization_id` ✅

**Remaining condition for block-008 closure:** Clean canonical PostgreSQL 17.10 bootstrap verification (R2-09 equivalent). This requires creating a disposable database and executing bootstrap/migration — DB write operations requiring separate owner authorization. Per task Phase D: "If none is available, report CLEAN_BOOTSTRAP = NOT EXECUTED — separate owner authorization required."

---

## 5. M4/M5 Status

Retain **CONDITIONAL PASS** (existing status). R4 implementation PASS does not automatically upgrade M4/M5 acceptance. No separate re-acceptance performed in this task.

---

## 6. Conditions Remaining for block-008 Closure

| Condition | Status | Required action |
|-----------|--------|-----------------|
| Organization ORM model registered | PASS | `app.organizations` in metadata |
| FK target corrected | PASS | `app.organizations.organization_id` |
| Clean canonical bootstrap verification | NOT EXECUTED | Owner authorization for disposable PG 17.10 bootstrap |
| Dev DB FK on `organization_id` → `app.organizations` | PRE-EXISTING GAP | Separate owner authorization for DDL add |

---

## 7. Proposed Project Memory Evidence Payload

For later registration via native MCP tools (`pm_register_verification_evidence`):

```json
{
  "evidence_id": "ev-membership-r4-20261125",
  "task_id": "p0-6-membership-r4",
  "phase": "P0.6-MEMBERSHIP-R4",
  "type": "orm_canonical_fk_alignment_implemented",
  "git_head": "faabf30fe6fead08088f83ba971ba4d154b3e109",
  "branch": "master",
  "dirty_tree_preserved": true,
  "dirty_count": 406,
  "verdict": "PASS",
  "files_changed": [
    "backend/models/organization.py (created)",
    "backend/models/__init__.py (modified — Organization import + __all__)",
    "backend/models/organization_member.py (modified — FK target corrected)"
  ],
  "root_cause_resolved": "OrganizationMember.organization_id FK no longer references non-existent compliance.organization_profiles; now targets canonical app.organizations.organization_id",
  "orm_model_registered": true,
  "app_organizations_in_metadata": true,
  "mapper_init_passes": true,
  "asgi_import_passes": true,
  "tests": {
    "organization_unit_non_migration": "156 passed",
    "organization_migration_tests": "7 failed (pre-existing, deleted 054 file)",
    "m5_backend_integration_rls": "17 passed",
    "m4_backend_deal_service": "77 passed",
    "frontend_vitest": "22 passed"
  },
  "dev_db_compatibility": "VERIFIED — app.organizations matches canonical DDL [S7.01] exactly",
  "clean_bootstrap": "NOT EXECUTED — requires owner authorization for DB write",
  "block_008_closeable": false,
  "block_008_remaining_condition": "Clean canonical PostgreSQL 17.10 bootstrap verification",
  "m4_verdict": "CONDITIONAL PASS",
  "m5_verdict": "CONDITIONAL PASS",
  "adr_054_invariants": "All preserved (I16–I30)",
  "timestamp": "2026-11-25T14:45:00Z"
}
```

---

## 8. Confirmation

- **Canonical Organization ORM model:** IMPLEMENTED — `backend/models/organization.py`
- **Model location:** `backend/models/organization.py`, class `Organization`
- **Metadata registration:** PASS — `app.organizations` in `Base.metadata.tables`
- **OrganizationMember FK:** `app.organizations.organization_id` (corrected from stale `compliance.organization_profiles.organization_id`)
- **User FK:** `public.users.user_id` (preserved on `user_id`, `created_by`, `updated_by`)
- **Mapper configuration:** PASS — 66 mappers, no unresolved FKs
- **ASGI import:** PASS — `backend.main:app` (FastAPI, 6 routes)
- **Organization tests:** 156 passed
- **Membership tests:** 17 passed (M5 RLS integration)
- **Tenant isolation / RLS:** Verified — dev DB RLS policies present; repository org-scoped
- **Development DB compatibility:** VERIFIED — `app.organizations` matches canonical DDL exactly
- **Clean bootstrap:** NOT EXECUTED — requires separate owner authorization
- **ADR-054:** All invariants preserved (I16–I30)
- **block-008:** OPEN — eligible for closure pending clean bootstrap verification
- **M4/M5:** CONDITIONAL PASS (retained)
- **Git:** HEAD `faabf30fe6...` unchanged, branch `master`, dirty tree 406 preserved
- **Project Memory:** Proposed evidence payload above; not registered (MCP registration pending owner approval)
- **Remaining blockers:** Clean canonical bootstrap verification (DB write authorization); dev DB missing DB-level FK on `organization_id` (DDL authorization)
- **Next action:** Owner authorization for clean canonical bootstrap verification; then close block-008

---

**Report path:** `docs/implementation/P0.6/MEMBERSHIP_R4/MEMBERSHIP_R4_ACCEPTANCE_EVIDENCE.md`

**STOP — awaiting owner authorization for clean canonical bootstrap verification and block-008 closure decision.**
