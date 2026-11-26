# MEMBERSHIP_R4_IMPLEMENTATION_REPORT

**Task:** P0.6-MEMBERSHIP-R4 — Canonical Organization ORM Implementation & Membership FK Alignment  
**Phase:** Phase B — Minimal ORM Implementation  
**Repository:** `/home/xiag/real-estate-os`  
**Branch:** `master`  
**HEAD:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Date:** 2026-11-25  
**Verdict:** IMPLEMENTED  

---

## 1. Executive Summary

Phase B implementation complete. Three minimal, targeted changes were made:

1. **Created** `backend/models/organization.py` — SQLAlchemy ORM model mapping to canonical `app.organizations` table [S7.01], following existing `Deal`/`Property` conventions.
2. **Registered** the model in `backend/models/__init__.py` (both `__all__` entry and import statement).
3. **Corrected** `backend/models/organization_member.py:66` — `organization_id` FK target from stale `compliance.organization_profiles.organization_id` to canonical `app.organizations.organization_id`.

No duplicate Organization model, no dummy `Table`, no canonical DDL changes, no unrelated refactoring.

---

## 2. Files Changed

| File | Change | Necessity |
|------|--------|-----------|
| `backend/models/organization.py` | **Created** — new ORM model for `app.organizations` | Required: no ORM model existed for canonical `app.organizations` table |
| `backend/models/__init__.py` | **Modified** — added `Organization` import + `__all__` entry | Required: model must be registered in active SQLAlchemy metadata so FK can resolve |
| `backend/models/organization_member.py` | **Modified** — FK target corrected on `organization_id` column | Required: stale FK pointed to non-existent `compliance.organization_profiles` |

New files (reports only):
- `docs/implementation/P0.6/MEMBERSHIP_R4/` (4 report files)

---

## 3. Implementation Details

### 3.1 New file: `backend/models/organization.py`

Maps canonical `app.organizations` [S7.01] exactly:

| Python attr | DB column | Type | Nullable | Default | FK |
|-------------|-----------|------|----------|---------|-----|
| `id` | `organization_id` | UUID | NOT NULL | `gen_random_uuid()` | PK |
| `tenant_id` | `tenant_id` | UUID | NOT NULL | — | → `public.tenants.tenant_id` RESTRICT |
| `name` | `name` | VARCHAR(255) | NOT NULL | — | — |
| `legal_name` | `legal_name` | VARCHAR(255) | NOT NULL | — | — |
| `inn` | `inn` | VARCHAR(12) | NOT NULL | — | — |
| `kpp` | `kpp` | VARCHAR(9) | NULL | — | — |
| `ogrn` | `ogrn` | VARCHAR(15) | NULL | — | — |
| `legal_form` | `legal_form` | VARCHAR(32) | NOT NULL | — | — |
| `tax_regime_type` | `tax_regime_type` | VARCHAR(32) | NOT NULL | `'USN_INCOME'` | — |
| `legal_address` | `legal_address` | JSONB | NOT NULL | — | — |
| `is_active` | `is_active` | BOOLEAN | NOT NULL | `true` | — |
| `version` | `version` | INTEGER | NOT NULL | `1` | — |
| `created_at` | `created_at` | TIMESTAMPTZ | NOT NULL | `clock_timestamp()` | — |
| `created_by` | `created_by` | UUID | NULL | — | → `public.users.user_id` |
| `updated_at` | `updated_at` | TIMESTAMPTZ | NOT NULL | `clock_timestamp()` | — |
| `updated_by` | `updated_by` | UUID | NULL | — | → `public.users.user_id` |
| `deleted_at` | `deleted_at` | TIMESTAMPTZ | NULL | — | — |

Conventions followed:
- `UUIDMixin` (id PK), `TimestampMixin` (created_at/updated_at)
- `__tablename__ = "organizations"`, `__table_args__ = {"schema": "app"}`
- PK Python attr `id` → column `organization_id` via `name=`
- FKs: schema-qualified strings (`"public.tenants.tenant_id"`, `"public.users.user_id"`)
- No speculative relationships (per B4 constraint)

### 3.2 Modified: `backend/models/__init__.py`

Added `Organization` to `__all__` (alphabetical, between `Notification` and `DocumentChunk`) and import statement (between `notification_delivery_attempt` and `system_job`).

### 3.3 Modified: `backend/models/organization_member.py`

**Line 66:** FK target changed from `compliance.organization_profiles.organization_id` → `app.organizations.organization_id`. Comment updated accordingly.

Preserved:
- Column name `organization_id`, Python attribute name
- `PG_UUID(as_uuid=True)` type
- `nullable=False`
- `ondelete="RESTRICT"`
- All other columns unchanged (`user_id`, `role_code`, `status`, timestamps, `version`, `created_by`, `updated_by`, `source`)
- Pre-existing Task 2 changes (`users.id` → `users.user_id` on `user_id`, `created_by`, `updated_by`) intact

### 3.4 No relationships added

Per B4: no speculative relationships, cascades, or lazy-loading behavior. The model is a clean table mapping only.

---

## 4. Confirmation of Scope Control

| Prohibited action | Status |
|-------------------|--------|
| No duplicate Organization ORM model | ✅ Confirmed — single `Organization` model |
| No dummy `Table` declaration | ✅ Confirmed — full declarative model |
| No `OrganizationProfileTable` deletion | ✅ Confirmed — untouched |
| No `compliance` model package removal | ✅ Confirmed — untouched |
| No `app.memberships` repurposing | ✅ Confirmed — untouched |
| No canonical DDL/migration change | ✅ Confirmed — untouched |
| No unrelated ORM normalization | ✅ Confirmed — only `organization.py`, `__init__.py`, `organization_member.py` |
| No API/frontend changes | ✅ Confirmed |
| No DDL/DML against database | ✅ Confirmed — model registration only |
| No Git operations | ✅ Confirmed — no commit/push/reset |

---

## 5. Why Each Change Was Necessary

1. **`backend/models/organization.py` (create):** The canonical `app.organizations` table existed in DDL but had no SQLAlchemy ORM mapping. Without it, `OrganizationMember.organization_id` FK could not resolve to `app.organizations.organization_id`.

2. **`backend/models/__init__.py` (register):** Models are imported explicitly (not auto-discovered). Without registration, `app.organizations` would not be in `Base.metadata.tables`, and mapper initialization would fail when `OrganizationMember`'s FK references it (as R2/R3 confirmed with 99 errors).

3. **`backend/models/organization_member.py` (correct FK):** The stale FK to `compliance.organization_profiles.organization_id` referenced a table that does not exist in canonical DDL. This is the block-008 root cause at the ORM layer.

---

## 6. Pre-existing Changes Preserved

`backend/models/organization_member.py` retains the Task 2 corrections on `user_id`, `created_by`, and `updated_by` columns (`ForeignKey("users.user_id")` instead of `ForeignKey("users.id")`). These were in the working tree before R4 and are unchanged.

---

## 7. Implementation Verdict

**IMPLEMENTED** — All three changes applied, minimal scope, no duplicate model, no dummy table, no canonical architecture change.

---

**Report path:** `docs/implementation/P0.6/MEMBERSHIP_R4/MEMBERSHIP_R4_IMPLEMENTATION_REPORT.md`

**Next action:** Phase C — metadata and mapper verification.
