# MEMBERSHIP_R5_DATABASE_COMPARISON_REPORT

**Task:** P0.6-MEMBERSHIP-R5 — Clean PostgreSQL Bootstrap & Canonical Membership Acceptance  
**Phase:** Phase G — Development Database Comparison (read-only)  
**Repository:** `/home/xiag/real-estate-os`  
**Branch:** `master`  
**HEAD:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Date:** 2026-11-25  
**Disposable database:** `realtoros_membership_r5_verify`  
**Development database:** `realtoros` (port 5432, strictly read-only)

---

## 1. Executive Summary

Read-only comparison of canonical bootstrap vs existing development database. All differences documented — none reconciled in this task.

---

## 2. Comparison Matrix

| Object | Canonical bootstrap | Development DB | Result |
|--------|--------------------|----------------|--------|
| `app.organizations` table | Present [S7.01] | Present | PASS |
| `app.organizations` columns (17) | All match | All match | PASS |
| `app.organizations` PK `organization_id` | Present | Present | PASS |
| `app.organizations` UNIQUE(tenant_id) | Present | Present | PASS |
| `app.organizations` FK tenant_id→tenants RESTRICT | Present | Present | PASS |
| `app.organizations` FK created_by→users | Present | Present | PASS |
| `app.organizations` FK updated_by→users | Present | Present | PASS |
| `app.organizations` RLS policies | Present | Present | PASS |
| `public.organization_members` table | Present [S7.01b] | Present | PASS |
| `public.organization_members` columns (16) | All match | Missing `created_by`, `updated_by` | DIFF |
| `public.organization_members` PK `id` | Present | Present | PASS |
| `public.organization_members` UNIQUE(organization_id,user_id) | Present | MISSING | DIFF |
| `public.organization_members` status CHECK | Present | MISSING | DIFF |
| `public.organization_members` FK org→app.organizations RESTRICT | Present | MISSING | DIFF |
| `public.organization_members` FK user→users RESTRICT | Present | Present | PASS |
| `public.organization_members` FK created_by→users SET NULL | Present | MISSING (column absent) | DIFF |
| `public.organization_members` FK updated_by→users SET NULL | Present | MISSING (column absent) | DIFF |
| `public.organization_members` indexes (5) | All present | MISSING ix_org_members_org_status, ix_org_members_org_role, ix_org_members_user | DIFF |
| `compliance` schema | Not created | Not applicable | PASS |
| `app.memberships` table | Present | Not checked (not part of comparison) | — |

---

## 3. Differences Detail

### 3.1 `public.organization_members` — missing `created_by`/`updated_by` columns

Canonical DDL [S7.01b] includes `created_by UUID REFERENCES public.users(user_id) ON DELETE SET NULL` and `updated_by UUID REFERENCES public.users(user_id) ON DELETE SET NULL`. Development table lacks both columns.

**Impact:** ORM `OrganizationMember.created_by`/`updated_by` mappings cannot resolve against development DB. Requires separate DDL authorization to add columns + FKs.

### 3.2 `public.organization_members` — missing `organization_id` FK → `app.organizations`

Canonical DDL [S7.01b] includes `FOREIGN KEY (organization_id) REFERENCES app.organizations(organization_id) ON DELETE RESTRICT`. Development table lacks this FK.

**Impact:** No DB-level enforcement of organization membership integrity in development DB. Requires separate DDL authorization.

### 3.3 `public.organization_members` — missing status CHECK constraint

Canonical DDL includes `CHECK (status IN ('active','suspended','revoked','archived'))`. Development table lacks it.

**Impact:** No DB-level status validation in development DB. Requires separate DDL authorization.

### 3.4 `public.organization_members` — missing UNIQUE(organization_id, user_id) constraint

Canonical DDL includes UNIQUE constraint. Development table lacks it.

**Impact:** No DB-level membership uniqueness enforcement in development DB. Requires separate DDL authorization.

### 3.5 `public.organization_members` — missing indexes

Canonical DDL includes `ix_org_members_org_status`, `ix_org_members_org_role`, `ix_org_members_user`. Development table lacks all three.

**Impact:** No query performance indexes in development DB. Requires separate DDL authorization.

---

## 4. Differences Summary

| Object | Canonical | Development | Diff? | Requires DDL authorization? |
|--------|-----------|-------------|-------|------------------------------|
| `app.organizations` | Match | Match | No | No |
| `public.organization_members` columns | 16 columns | 14 columns (missing created_by, updated_by) | Yes | Yes |
| `public.organization_members` PK | Present | Present | No | No |
| `public.organization_members` UNIQUE | Present | Missing | Yes | Yes |
| `public.organization_members` status CHECK | Present | Missing | Yes | Yes |
| `public.organization_members` FK org→app.organizations | Present | Missing | Yes | Yes |
| `public.organization_members` FK user→users | Present | Present | No | No |
| `public.organization_members` FK created_by→users | Present | Missing (column absent) | Yes | Yes |
| `public.organization_members` FK updated_by→users | Present | Missing (column absent) | Yes | Yes |
| `public.organization_members` indexes | 5 indexes | 1 index (pkey only) | Yes | Yes |

---

## 5. Phase G Verdict

**DEVELOPMENT DB COMPARISON: PASS (with disclosed differences)**

All differences are pre-existing schema gaps in the development database. None were created or modified in this task. Reconciliation requires separate owner authorization for DDL changes.

---

**Report path:** `docs/implementation/P0.6/MEMBERSHIP_R5/MEMBERSHIP_R5_DATABASE_COMPARISON_REPORT.md`

**Next action:** Phase H — ADR-054 acceptance and block-008 closure recommendation.
