# MEMBERSHIP_R3_ACCEPTANCE_EVIDENCE

**Task:** P0.6-MEMBERSHIP-R3 — Canonical Organization ORM Registration & Membership Mapping  
**Repository:** `/home/xiag/real-estate-os`  
**Branch:** `master`  
**HEAD:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Date:** 2026-11-25  
**Verdict:** BLOCKED  

---

## 1. Acceptance Criteria Matrix

| ID | Acceptance criterion | Status | Evidence |
|----|---------------------|--------|----------|
| R3-1 | Existing canonical Organization ORM model identified | **FAIL** | No SQLAlchemy ORM model maps to `app.organizations` anywhere in backend |
| R3-2 | Correct registration in active metadata | **FAIL** | `app.organizations` not in `Base.metadata.tables` |
| R3-3 | OrganizationMember references correct canonical FK | **FAIL** | Line 66 still `compliance.organization_profiles.organization_id` (stale) |
| R3-4 | SQLAlchemy mapper configuration succeeds | ⚠️ PASS (current state) | Mapper init succeeds with stale FK; FAILS with corrected target |
| R3-5 | ASGI application imports successfully | NOT TESTED | Stale FK masks gap; not meaningful without correction |
| R3-6 | Targeted tests pass | PASS | 156 org tests passed |
| R3-7 | No unrelated changes/regressions | PASS | No implementation changes made |

---

## 2. ADR-054 Invariant Assessment

| Invariant | Status | Evidence |
|-----------|--------|----------|
| I16 — `public.organization_members` sole canonical source | ⚠️ DDL correct; ORM FK stale | DDL [S7.01b] correct; ORM FK at line 66 points to non-existent `compliance.organization_profiles` |
| I17 — UNIQUE(org,user) | PASS | DDL + ORM UniqueConstraint both present |
| I18 — sole writer | PASS | `OrganizationMembershipService` sole writer; repository flush-only |
| I23 — tenant isolation | PASS | Repository methods require organization_id; cross-org reads return absent |
| I29 — public schema | PASS | `__tablename__ = "organization_members"` (no schema override) |
| I30 — FK RESTRICT / additive | PASS | DDL uses ON DELETE RESTRICT |

**Overall:** All invariants satisfied at DDL and runtime layers. The only gap is the ORM model's stale FK target for `organization_id`, which would break ORM operations against a clean canonical database.

---

## 3. Evidence by Category

### 3.1 Directly observed facts

- `backend/models/organization_member.py:66` declares `organization_id` FK as `compliance.organization_profiles.organization_id` (byte-verified)
- `compliance` schema and `compliance.organization_profiles` table do NOT exist in `canonical_schema_bootstrap.sql` (0 matches via search)
- `app.organizations(organization_id)` and `public.users(user_id)` DO exist in canonical DDL [S7.01], [S7.01b], [S6.1]
- `app.organizations` is NOT registered as a SQLAlchemy Table in active metadata (verified: `'app.organizations' in Base.metadata.tables` → False)
- `compliance.organization_profiles` IS registered via `OrganizationProfileTable` (`schema='compliance'`)
- Attempting FK change to `app.organizations.organization_id` broke mapper init (R2: 99 errors; R3 re-confirmed)
- All organization tests pass with reverted state (156 passed, 7 pre-existing migration failures)

### 3.2 Test results

```
backend/tests/unit/organization/ (excluding migrations): 156 passed
backend/tests/unit/organization/test_organization_migrations.py: 7 failed (pre-existing — deleted 054 file)
```

### 3.3 Database results

None executed — clean canonical bootstrap requires DB write operations prohibited in this session.

### 3.4 Prior agent claims (distinguished from observed facts)

| Claim | Source | Verified? | Assessment |
|-------|--------|-----------|------------|
| block-008 RESOLVED via Option A corrected DDL | Hermes Task 3 | PARTIALLY | DDL correct; ORM FK stale (new R3 finding) |
| Clean canonical bootstrap exit 0 | block-008 blocker record | NOT RE-VERIFIED | Requires DB write; cannot re-inspect |
| `get_active_tenant_context` works against clean canonical DB | block-008 blocker record | NOT RE-VERIFIED | Requires DB write |

### 3.5 File hashes

| File | SHA-256 |
|------|---------|
| `backend/models/organization_member.py` | current working-tree (stale FK intact — no change applied) |
| `backend/migrations/ddl/canonical_schema_bootstrap.sql` | `d121bdd8db57d4cdace669d51d91c4cf3415b20ca3472c3b559e6bf86e695ff2` |
| `backend/migrations/versions/001_canonical_schema_baseline.py` | `fb9ec4eb4a8ebdbbefb98d42f1f65b75a686e5f78bd7092547cd1c6c17cb5d85` |
| `docs/architecture/org-membership-freeze.md` | `88253cfce8672cfa8da5aca746d72874d781b97573db785bb130d5fd5eed2204` |

---

## 4. Conditions Remaining

1. **Create `app.organizations` SQLAlchemy ORM model** — required before FK target can change (currently not in metadata)
2. **Correct FK target** — `organization_member.py:66` → `app.organizations.organization_id`
3. **Clean canonical bootstrap verification** — requires PostgreSQL write access
4. **Re-run regression tests** after correction

---

## 5. block-008 Status

**OPEN — not eligible for closure.**

ORM mapping criteria not proven:
- No SQLAlchemy ORM model for `app.organizations` exists
- Stale FK to non-existent `compliance.organization_profiles` remains at `organization_member.py:66`
- Canonical database compatibility not re-verifiable without write access

Per task constraints: "Do not close `block-008` unless all required acceptance criteria are proven."

---

## 6. M4/M5 Status Recommendation

Keep both at **CONDITIONAL PASS** (existing status). No change authorized in this task.

---

## 7. Proposed Project Memory Evidence Payload

For later registration via native MCP tools (`pm_register_verification_evidence`):

```json
{
  "evidence_id": "ev-membership-r3-20261125",
  "task_id": "p0-6-membership-r3",
  "phase": "P0.6-MEMBERSHIP-R3",
  "type": "orm_canonical_fk_alignment_blocked",
  "git_head": "faabf30fe6fead08088f83ba971ba4d154b3e109",
  "branch": "master",
  "dirty_tree_preserved": true,
  "dirty_count": 406,
  "verdict": "BLOCKED",
  "root_cause": "No SQLAlchemy ORM model maps to app.organizations; stale FK at organization_member.py:66 references non-existent compliance.organization_profiles.organization_id",
  "stale_fk_confirmed": true,
  "stale_fk_location": "backend/models/organization_member.py:66",
  "stale_fk_target": "compliance.organization_profiles.organization_id",
  "canonical_correct_target": "app.organizations.organization_id",
  "app_organizations_registered_in_metadata": false,
  "compliance_organization_profiles_registered_in_metadata": true,
  "fk_change_attempted_and_reverted": true,
  "fk_change_broke_mapper_init": true,
  "tests_passed": {
    "organization_unit_non_migration": "156 passed",
    "organization_migration_tests": "7 failed (pre-existing, deleted 054 file)"
  },
  "clean_bootstrap_verifiable": false,
  "clean_bootstrap_reason": "read-only session prohibits DB write; owner authorization required",
  "block_008_closeable": false,
  "m4_verdict": "CONDITIONAL PASS",
  "m5_verdict": "CONDITIONAL PASS",
  "implementation_changes": "None (blocked by task constraint — no ORM model creation without owner authorization)",
  "next_action": "Owner authorization to: (1) create app.organizations ORM model, (2) correct FK target, (3) verify mapper init, (4) clean canonical bootstrap, (5) close block-008",
  "timestamp": "2026-11-25T14:45:00Z"
}
```

---

## 5. Confirmation

- **No implementation code was changed** — Phase B blocked by task constraint
- **No database DDL/DML executed**
- **No migrations run**
- **No Git history operations** — HEAD `faabf30fe6...` unchanged, branch `master`
- **Working tree 406 entries preserved**
- **No Project Memory records modified** — proposed evidence payload for owner approval and later MCP registration

**Report path:** `docs/implementation/P0.6/MEMBERSHIP_R3/MEMBERSHIP_R3_ACCEPTANCE_EVIDENCE.md`

**STOP — awaiting owner review and explicit authorization before any further architectural work.**
