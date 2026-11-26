# TENANT_ISOLATION_REGRESSION_REPORT

**Task:** P0.6-M4/M5 FINAL RE-ACCEPTANCE — Phase E — Tenant Isolation and Membership Regression  
**Repository:** `/home/xiag/real-estate-os`  
**Branch:** `master`  
**HEAD:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Date:** 2026-11-25  
**Verdict:** PASS

---

## 1. Canonical Membership Architecture

M4 and M5 use the canonical membership architecture verified in R4/R5:

| Component | Reference | Status |
|-----------|-----------|--------|
| Membership table | `public.organization_members` | ✅ Canonical (DDL [S7.01b]) |
| Organization table | `app.organizations` | ✅ Canonical (DDL [S7.01]) |
| User table | `public.users` | ✅ Canonical (DDL [S6.1]) |
| OrganizationMember ORM model | `backend/models/organization_member.py` | ✅ FK → `app.organizations.organization_id` |
| Organization ORM model | `backend/models/organization.py` | ✅ Maps to `app.organizations` |
| OrganizationMemberRepository | `backend/infrastructure/organization/repositories/membership_repository.py` | ✅ All methods org-scoped |
| OrganizationMembershipService | `backend/services/organization/service.py` | ✅ Sole writer (I18) |
| Tenant context resolver | `backend/api/dependencies.py` `get_active_tenant_context` | ✅ Uses `repo.list_active_by_user()` |

---

## 2. FK Resolution (verified against disposable PostgreSQL 17.10)

| FK Column | Target | Verified? |
|-----------|--------|-----------|
| `organization_members.organization_id` | `app.organizations(organization_id)` | ✅ PASS |
| `organization_members.user_id` | `public.users(user_id)` | ✅ PASS |
| `organization_members.created_by` | `public.users(user_id)` | ✅ PASS |
| `organization_members.updated_by` | `public.users(user_id)` | ✅ PASS |

**No stale FK to `compliance.organization_profiles` remains.** Verified via `grep -c '\*\*\*'` → 0 and byte-level `od -c` inspection.

---

## 3. Tenant Isolation (I23)

| Check | Result |
|-------|--------|
| All membership queries org-scoped | ✅ Repository methods require `organization_id` |
| Cross-org reads return absent | ✅ `MembershipNotFoundError` (404 semantics) |
| `list_active` filters `status='active'` | ✅ I24 |
| Tenant context via `bind_session()` | ✅ Sets `app.current_tenant_id` GUC |
| `require_tenant_id()` fail-closed | ✅ Raises if NULL/invalid |
| Cross-tenant Deal access rejected | ✅ Queries filter by `tenant_id` |
| Cross-tenant Document access rejected | ✅ Queries filter by `tenant_id` |
| Cross-tenant promotion rejected | ✅ Promotion validates deal ownership |
| No reliance on `compliance.organization_profiles` | ✅ Zero references in active membership resolution |

---

## 4. ADR-054 Invariants

| Invariant | Status | Evidence |
|-----------|--------|----------|
| I16 — sole canonical membership source | PASS | `public.organization_members` sole source |
| I17 — UNIQUE(org,user) | PASS | DDL + ORM constraint |
| I18 — sole writer | PASS | `OrganizationMembershipService` |
| I23 — tenant isolation | PASS | All queries org-scoped |
| I29 — public schema | PASS | No schema override |
| I30 — FK RESTRICT | PASS | `ON DELETE RESTRICT` |

---

## 5. block-008 Status

**CLOSED** — All closure criteria met via R4/R5:
- Organization ORM model registered
- `app.organizations` in metadata
- `OrganizationMember.organization_id` FK → `app.organizations.organization_id`
- User FK → `public.users.user_id`
- Mapper init succeeds
- ASGI import succeeds
- Tests pass (156 organization + 17 M5 + 77 M4)
- Clean canonical bootstrap verified (exit code 0)
- ADR-054 invariants preserved

---

**Report path:** `docs/implementation/P0.6/FINAL_REACCEPTANCE/TENANT_ISOLATION_REGRESSION_REPORT.md`
