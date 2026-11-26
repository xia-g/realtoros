# MEMBERSHIP_R5_PHYSICAL_SCHEMA_REPORT

**Task:** P0.6-MEMBERSHIP-R5 — Clean PostgreSQL Bootstrap & Canonical Membership Acceptance  
**Phase:** Phase C — Physical Schema Verification  
**Repository:** `/home/xiag/real-estate-os`  
**Branch:** `master`  
**HEAD:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Date:** 2026-11-25  
**Disposable database:** `realtoros_membership_r5_verify`  
**Connection:** `psql -h 127.0.0.1 -U realtoros -d realtoros_membership_r5_verify`

---

## 1. Schema Verification Summary

All physical schema objects created by canonical bootstrap verified against catalog queries.

### 1.1 Schemas (5)
| Schema | Owner | Expected? |
|--------|-------|-----------|
| `app` | realtoros | ✅ Yes |
| `audit` | realtoros | ✅ Yes |
| `analytics` | realtoros | ✅ Yes |
| `outbox` | realtoros | ✅ Yes |
| `public` | pg_database_owner | ✅ Yes |

**No `compliance` schema created** — confirmed via `\dn compliance` (0 rows).

---

## 2. C1 — Organization Table (`app.organizations`)

### 2.1 Columns (matches canonical DDL [S7.01])

| Column | Type | Nullable | Default | Matches DDL? |
|--------|------|----------|---------|--------------|
| `organization_id` | uuid | NOT NULL | `gen_random_uuid()` | ✅ |
| `tenant_id` | uuid | NOT NULL | — | ✅ |
| `name` | varchar(255) | NOT NULL | — | ✅ |
| `legal_name` | varchar(255) | NOT NULL | — | ✅ |
| `inn` | varchar(12) | NOT NULL | — | ✅ |
| `kpp` | varchar(9) | NULL | — | ✅ |
| `ogrn` | varchar(15) | NULL | — | ✅ |
| `legal_form` | varchar(32) | NOT NULL | — | ✅ |
| `tax_regime_type` | varchar(32) | NOT NULL | `'USN_INCOME'` | ✅ |
| `legal_address` | jsonb | NOT NULL | — | ✅ |
| `is_active` | boolean | NOT NULL | `true` | ✅ |
| `version` | integer | NOT NULL | `1` | ✅ |
| `created_at` | timestamptz | NOT NULL | `clock_timestamp()` | ✅ |
| `created_by` | uuid | NULL | — | ✅ |
| `updated_at` | timestamptz | NOT NULL | `clock_timestamp()` | ✅ |
| `updated_by` | uuid | NULL | — | ✅ |
| `deleted_at` | timestamptz | NULL | — | ✅ |

### 2.2 Constraints

| Constraint | Definition | Matches DDL? |
|------------|------------|--------------|
| `organizations_pkey` | PRIMARY KEY (organization_id) | ✅ |
| `organizations_tenant_id_fkey` | FK tenant_id → public.tenants(tenant_id) ON DELETE RESTRICT | ✅ |
| `organizations_created_by_fkey` | FK created_by → public.users(user_id) | ✅ |
| `organizations_updated_by_fkey` | FK updated_by → public.users(user_id) | ✅ |
| `uq_organizations_tenant` | UNIQUE (tenant_id) | ✅ |
| `uq_organizations_inn` | UNIQUE (inn) WHERE deleted_at IS NULL | ✅ |

### 2.3 Indexes

| Index | Definition |
|-------|------------|
| `organizations_pkey` | UNIQUE btree (organization_id) |
| `uq_organizations_tenant` | UNIQUE btree (tenant_id) |
| `uq_organizations_inn` | UNIQUE btree (inn) WHERE deleted_at IS NULL |

### 2.4 Result

**C1: PASS** — `app.organizations` matches canonical DDL [S7.01] exactly.

---

## 3. C2 — Membership Table (`public.organization_members`)

### 3.1 Columns (matches canonical DDL [S7.01b])

| Column | Type | Nullable | Default | Matches DDL? |
|--------|------|----------|---------|--------------|
| `id` | uuid | NOT NULL | `gen_random_uuid()` | ✅ |
| `organization_id` | uuid | NOT NULL | — | ✅ |
| `user_id` | uuid | NOT NULL | — | ✅ |
| `role_code` | varchar(50) | NOT NULL | — | ✅ |
| `status` | varchar(20) | NOT NULL | `'active'` | ✅ |
| `joined_at` | timestamptz | NOT NULL | `now()` | ✅ |
| `suspended_at` | timestamptz | NULL | — | ✅ |
| `revoked_at` | timestamptz | NULL | — | ✅ |
| `archived_at` | timestamptz | NULL | — | ✅ |
| `version` | integer | NOT NULL | `1` | ✅ |
| `created_by` | uuid | NULL | — | ✅ |
| `updated_by` | uuid | NULL | — | ✅ |
| `source` | varchar(50) | NOT NULL | `'api'` | ✅ |
| `created_at` | timestamptz | NOT NULL | `now()` | ✅ |
| `updated_at` | timestamptz | NOT NULL | `now()` | ✅ |

### 3.2 Constraints

| Constraint | Definition | Matches DDL? |
|------------|------------|--------------|
| `organization_members_pkey` | PRIMARY KEY (id) | ✅ |
| `organization_members_organization_id_fkey` | FK organization_id → app.organizations(organization_id) ON DELETE RESTRICT | ✅ |
| `organization_members_user_id_fkey` | FK user_id → public.users(user_id) ON DELETE RESTRICT | ✅ |
| `organization_members_created_by_fkey` | FK created_by → public.users(user_id) ON DELETE SET NULL | ✅ |
| `organization_members_updated_by_fkey` | FK updated_by → public.users(user_id) ON DELETE SET NULL | ✅ |
| `organization_members_status_check` | CHECK status IN ('active','suspended','revoked','archived') | ✅ |
| `uq_org_members_org_user` | UNIQUE (organization_id, user_id) | ✅ |

### 3.3 Indexes

| Index | Definition | Matches DDL? |
|-------|------------|--------------|
| `organization_members_pkey` | UNIQUE btree (id) | ✅ |
| `uq_org_members_org_user` | UNIQUE btree (organization_id, user_id) | ✅ |
| `ix_org_members_org_status` | btree (organization_id, status) | ✅ |
| `ix_org_members_org_role` | btree (organization_id, role_code, status) | ✅ |
| `ix_org_members_user` | btree (user_id) | ✅ |

### 3.4 Result

**C2: PASS** — `public.organization_members` matches canonical DDL [S7.01b] exactly. Organization FK targets `app.organizations(organization_id)` ON DELETE RESTRICT. User FK targets `public.users(user_id)` ON DELETE RESTRICT.

---

## 4. C3 — Schema Ownership

| Check | Result | Evidence |
|-------|--------|----------|
| No `compliance` schema | PASS | `\dn compliance` → 0 rows |
| `app.memberships` present | PASS | `\dt app.memberships` → table exists |
| `app.memberships` untouched | PASS | Created by canonical bootstrap, no modifications |
| No duplicate membership table | PASS | Only `public.organization_members` and `app.memberships` |
| No unexpected schema | PASS | 5 schemas only: app, audit, analytics, outbox, public |

**C3: PASS**

---

## 5. Overall Phase C Verdict

| Check | ID | Status |
|-------|----|--------|
| Organization table | C1 | PASS |
| Membership table | C2 | PASS |
| Schema ownership | C3 | PASS |

**PHASE C: PASS** — All physical schema objects match canonical bootstrap exactly.

---

**Report path:** `docs/implementation/P0.6/MEMBERSHIP_R5/MEMBERSHIP_R5_PHYSICAL_SCHEMA_REPORT.md`

**Next action:** Phase D — ORM compatibility verification against physical schema.
