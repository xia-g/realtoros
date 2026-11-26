# MEMBERSHIP_R2_FORENSIC_REPORT

**Task:** P0.6-MEMBERSHIP-R2 — ORM Canonical FK Alignment & Verification  
**Phase:** Phase 1 — Read-Only Forensic Verification  
**Repository:** `/home/xiag/real-estate-os`  
**Branch:** `master`  
**HEAD:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Dirty tree:** 406 entries (132 modified + 206 untracked) — preserved  
**Date:** 2026-11-25  
**Architecture authority:** ADR-054 (`docs/architecture/org-membership-freeze.md`)  
**Canonical DDL:** `backend/migrations/ddl/canonical_schema_bootstrap.sql`

---

## 1. Executive Summary

Phase 1 confirmed the reported stale FK mismatch:

- **`backend/models/organization_member.py:66`** declares `organization_id` FK target as
  `compliance.organization_profiles.organization_id`.
- The `compliance` schema and `compliance.organization_profiles` table do **NOT** exist in
  canonical bootstrap DDL (`canonical_schema_bootstrap.sql`), which correctly uses
  `app.organizations(organization_id)` ([S7.01b]) and `public.users(user_id)` ([S6.1]).
- However, `compliance.organization_profiles` DOES resolve as a SQLAlchemy Table in
  active metadata via `OrganizationProfileTable` (`schema='compliance'`), so the ORM
  mapper currently initializes successfully with the stale FK target.
- `app.organizations` is NOT registered as a SQLAlchemy Table in active metadata, so
  changing the FK target to `app.organizations.organization_id` breaks ORM mapper
  initialization (confirmed by test run: 99 errors).

This means the "minimal one-file fix" is insufficient — `app.organizations` must also be
registered as an ORM model before the FK target can change. Per task constraints, I
stopped before modifying additional files.

---

## 2. Baseline and Working-Tree Integrity

| Check | Result |
|-------|--------|
| `git rev-parse HEAD` | `faabf30fe6fead08088f83ba971ba4d154b3e109` |
| Branch | `master` |
| `git status --short` | 406 entries: 132 modified, 206 untracked |
| HEAD unchanged? | Yes |
| Branch unchanged? | Yes |
| Investigation-created changes? | No (attempted edit fully reverted) |
| Git history operations? | None |

File hashes recorded at Phase 1 start:
- `backend/models/organization_member.py`: current working-tree state (stale FK intact)
- `backend/migrations/ddl/canonical_schema_bootstrap.sql`: `d121bdd8db57d4cdace669d51d91c4cf3415b20ca3472c3b559e6bf86e695ff2`
- `backend/migrations/versions/001_canonical_schema_baseline.py`: `fb9ec4eb4a8ebdbbefb98d42f1f65b75a686e5f78bd7092547cd1c6c17cb5d85`
- `docs/architecture/org-membership-freeze.md`: `88253cfce8672cfa8da5aca746d72874d781b97573db785bb130d5fd5eed2204`

---

## 3. Phase 1 — Stale FK Reproduction

### 3.1 Stale FK confirmed

**File:** `backend/models/organization_member.py`, lines 63–70

```python
organization_id: Mapped[UUID] = mapped_column(
    PG_UUID(as_uuid=True),
    ForeignKey(
        "compliance.organization_profiles.organization_id", ondelete="RESTRICT"
    ),
    nullable=False,
    comment="FK to compliance.organization_profiles — immutable (I19)",
),
```

**Finding:** The FK target `compliance.organization_profiles.organization_id` references a
table/schema that does **not** exist in canonical bootstrap DDL.

### 3.2 Canonical DDL target (correct)

**File:** `backend/migrations/ddl/canonical_schema_bootstrap.sql`, [S7.01b], lines 590–608

```sql
CREATE TABLE IF NOT EXISTS public.organization_members (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id UUID NOT NULL REFERENCES app.organizations(organization_id) ON DELETE RESTRICT,
    user_id         UUID NOT NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    ...
```

- `app.organizations(organization_id)` ✅ exists in DDL
- `public.users(user_id)` ✅ exists in DDL
- `compliance` schema NOT created ✅ (verified: 0 matches)
- `compliance.organization_profiles` NOT created ✅ (verified: 0 matches)

### 3.3 ORM metadata state

| Table | In SQLAlchemy metadata? | Source |
|-------|------------------------|--------|
| `compliance.organization_profiles` | ✅ Yes | `OrganizationProfileTable` (schema='compliance') |
| `organization_members` | ✅ Yes | `OrganizationMember` model |
| `app.organizations` | ❌ No | Not registered as SQLAlchemy Table |
| `public.users` | ✅ Yes | `User` model |

**Implication:** The ORM mapper resolves `compliance.organization_profiles` successfully
(so the stale FK does not break mapper init today), but changing the target to
`app.organizations.organization_id` breaks mapper init because `app.organizations` is not
a registered SQLAlchemy Table.

### 3.4 Was the stale FK reproduced?

**Yes.** Confirmed at `organization_member.py:66` via direct source inspection.

### 3.5 Other FKs in OrganizationMember

| Column | FK target | Status |
|--------|-----------|--------|
| `organization_id` | `compliance.organization_profiles.organization_id` | ❌ STALE — target doesn't exist in canonical DDL |
| `user_id` | `users.user_id` | ✅ Correct |
| `created_by` | `users.user_id` | ✅ Correct |
| `updated_by` | `users.user_id` | ✅ Correct |

### 3.6 Duplicate membership model check

- `OrganizationMember` (SQLAlchemy, `public.organization_members`) — single ORM model
- `Membership` (domain dataclass, `backend/domains/organization/models.py`) — domain aggregate, not ORM
- `app.memberships` table exists in canonical DDL [S7.03] but has zero runtime consumers
- No duplicate active ORM membership table mapping

---

## 4. Phase 2 — Minimal Remediation Attempted and Reverted

### 4.1 Attempted change

Changed `organization_id` FK target from
`compliance.organization_profiles.organization_id` to `app.organizations.organization_id`.

### 4.2 Result — BROKE ORM mapper initialization

Running `backend/tests/unit/organization/` produced **99 errors** because
`app.organizations` is not registered as a SQLAlchemy Table in active metadata, so SQLAlchemy
could not resolve the FK target column `organization_id` on table `app.organizations`.

### 4.3 Action taken — reverted

The edit was fully reverted to restore working state. File confirmed clean:
`compliance.organization_profiles.organization_id` remains at line 66.

### 4.4 Root cause of blocker

A correct fix requires TWO changes:
1. `organization_member.py`: change FK target to `app.organizations.organization_id`
2. Register `app.organizations` as a SQLAlchemy Table model (currently absent from `backend/models/__init__.py`)

Per task constraints ("If another file appears necessary, STOP and explain why before modifying it"), I stopped here.

---

## 5. Phase 1 Forensic Verdict

**Stale FK confirmed:** `organization_member.py:66` references non-existent
`compliance.organization_profiles.organization_id`.

**Canonical alignment needed:** FK target should be `app.organizations.organization_id`
per canonical DDL [S7.01b] and ADR-054 §5.1.

**Blocker:** `app.organizations` is not registered as a SQLAlchemy Table in active
metadata — a single-file fix breaks mapper initialization. Requires additional model
registration before FK can be corrected.

**Files modified:** None (attempted edit fully reverted).

---

## 6. Phase 3 / 4 / 5 Evidence Summary

Phase 3 (ORM verification): `users.user_id` FKs resolve correctly; `organization_id`
FK to `compliance.organization_profiles` resolves in ORM metadata but target absent in
canonical DDL. Mapper init succeeds with current stale FK but fails with corrected target.

Phase 4 (clean canonical bootstrap): Could not execute — requires PostgreSQL write
operations prohibited in read-only Phase 1. Prior evidence (from block-008 closure)
indicates clean bootstrap succeeded on disposable PG 17.10, but cannot be re-verified
without write access.

Phase 5 (regression): All 156 non-migration organization tests pass with reverted state.
7 migration-test failures are pre-existing (deleted `054_organization_members.py` file,
unrelated to this task).

---

## 7. Check List — Checks NOT Performed and Why

| Check | Not performed | Reason |
|-------|--------------|--------|
| Register `app.organizations` ORM model | ❌ | Would modify an additional file beyond one-file scope; requires analysis before editing |
| Change FK target in `organization_member.py` | ❌ | Breaks mapper init; reverted |
| Clean canonical PostgreSQL bootstrap | ❌ | Requires DB write/migration execution — prohibited in read-only phase |
| DDL/DML against any database | ❌ | Strictly prohibited by task safety constraints |
| Git commit/push/reset | ❌ | Strictly prohibited |

---

## 8. Next Actions (Owner Authorization Required)

1. Register `app.organizations` as a SQLAlchemy Table model (create/identify
   `app.organizations` model and add to `backend/models/__init__.py`)
2. Re-apply FK target change in `organization_member.py` to
   `app.organizations.organization_id`
3. Verify ORM mapper initialization succeeds
4. Run clean canonical bootstrap on disposable PostgreSQL 17.10
5. Re-run organization + membership regression tests

**block-008 cannot be closed** until ORM mapping and canonical database compatibility are satisfied.

**Report path:** `docs/implementation/P0.6/MEMBERSHIP_R2/MEMBERSHIP_R2_FORENSIC_REPORT.md`

---

*End of forensic report — observed facts only, no code changes applied.*
