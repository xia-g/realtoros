# P0.6-G block-008 — Corrected Membership DDL Compatibility Review

**Role:** Hermes — Permanent Chief Architect  
**Date:** 2026-11-25  
**Repository:** `/home/xiag/real-estate-os`  
**Branch:** `master` — HEAD `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Blocker:** `block-008` (critical, owner) — membership identity mismatch  
**Scope:** Focused compatibility review of proposed corrected `public.organization_members` DDL  
**Final status:** READY FOR OWNER APPROVAL  

---

## 1. Original ADR-054 §5.1 definition

**Source:** `docs/architecture/org-membership-proposal.md` §5.1 + `org-membership-freeze.md`

```sql
CREATE TABLE public.organization_members (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id UUID NOT NULL REFERENCES compliance.organization_profiles(organization_id) ON DELETE RESTRICT,
    user_id         UUID NOT NULL REFERENCES public.users(id) ON DELETE RESTRICT,
    role_code       VARCHAR(50) NOT NULL,
    status          VARCHAR(20) NOT NULL DEFAULT 'active'
                    CHECK (status IN ('active','suspended','revoked','archived')),
    joined_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    suspended_at    TIMESTAMPTZ,
    revoked_at      TIMESTAMPTZ,
    archived_at     TIMESTAMPTZ,
    version         INTEGER NOT NULL DEFAULT 1,
    created_by      UUID REFERENCES public.users(id) ON DELETE SET NULL,
    updated_by      UUID REFERENCES public.users(id) ON DELETE SET NULL,
    source          VARCHAR(50) NOT NULL DEFAULT 'api',
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_org_members_org_user UNIQUE (organization_id, user_id)
);

CREATE INDEX ix_org_members_org_status   ON public.organization_members (organization_id, status);
CREATE INDEX ix_org_members_org_role     ON public.organization_members (organization_id, role_code, status);
CREATE INDEX ix_org_members_user         ON public.organization_members (user_id);
```

**Key invariants from `org-membership-freeze.md`:**
- **I16:** `public.organization_members` — единственный canonical источник user↔org membership (no other table with (organization_id, user_id); no second writer).
- **I17:** UNIQUE(organization_id, user_id).
- **I18:** OrganizationMembershipService sole writer.
- **I19/I20:** org/user immutable; no hard delete (final state = archived).
- **I21:** Status machine active/suspended/revoked/archived via service only.
- **I22:** Optimistic concurrency via `version`.
- **I23:** Org isolation at application/service layer (repository always takes organization_id).
- **I29:** Table in `public` schema (not automation schema).
- **I30:** FK ON DELETE RESTRICT (no history erasure); migrations additive.

**Acceptance:** ADR-054 Accepted 2026-08-08; invariants I16–I30 15/15 PROVEN; acceptance A1–A12 12/12 PASS; deviations D1–D8 safe (ADR update не требуется).

---

## 2. Actual canonical schema definitions (Package C bootstrap)

### `app.organizations` — `backend/migrations/ddl/canonical_schema_bootstrap.sql:563-582`

```sql
CREATE TABLE IF NOT EXISTS app.organizations (
    organization_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id       UUID NOT NULL REFERENCES public.tenants(tenant_id) ON DELETE RESTRICT,
    name            VARCHAR(255) NOT NULL,
    ...
    is_active       BOOLEAN NOT NULL DEFAULT true,
    version         INT NOT NULL DEFAULT 1,
    ...
    created_by      UUID NULL REFERENCES public.users(user_id),
    updated_by      UUID NULL REFERENCES public.users(user_id),
    ...
);
```
- Schema: `app`; PK: `organization_id`; FK to `public.tenants(tenant_id)` RESTRICT; references `public.users(user_id)` for provenance.

### `public.users` — `canonical_schema_bootstrap.sql:457-472`

```sql
CREATE TABLE IF NOT EXISTS public.users (
    user_id     UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email       VARCHAR(255) NOT NULL,
    ...
    deleted_at  TIMESTAMPTZ NULL
);
```
- Schema: `public`; PK: **`user_id`** (NOT `id`); references `public.users(user_id)` self-FK for created_by/updated_by.

### `compliance.organization_profiles`

- **Does not exist** in canonical bootstrap. `grep` of `backend/migrations/ddl/` and `backend/migrations/versions/` (excluding legacy_archive): 0 matches. `CREATE TABLE` in `compliance` schema: 0 matches. In dev DB: 0 rows/tables in `compliance` schema.

### RLS loop scope — `canonical_schema_bootstrap.sql:2176-2214` (Step 11)

The RLS enable/force loop iterates only tables **in the `app` schema** that have a `tenant_id` column:
```sql
WHERE c.table_schema = 'app' AND c.column_name = 'tenant_id'
```
- `public.organization_members` is in schema `public`, has **no `tenant_id` column** → **NOT covered** by the canonical RLS loop.
- ADR-054 I23 enforces org isolation at the **application/service layer** (repository always takes `organization_id`), not at DB level via RLS. No RLS policy is required on `public.organization_members` to match ADR-054.

---

## 3. Exact incompatibilities

| # | ADR-054 §5.1 reference | Canonical bootstrap reality | Incompatibility |
|---|---|---|---|
| 1 | `compliance.organization_profiles(organization_id)` | Table does **not exist**; `compliance` schema has no table creation in canonical bootstrap | **Material** — FK target missing |
| 2 | `public.users(id)` | PK column is **`user_id`**, not `id` | **Material** — column missing |
| 3 | RLS on membership table | Canonical RLS loop only covers `app` schema tables with `tenant_id`; `public.organization_members` not covered | Design-level — ADR-054 I23 uses application-layer org isolation, not DB RLS |

**Conclusion:** Adding ADR-054 §5.1 DDL **exactly as written** to canonical bootstrap would **fail** on a clean database (missing `compliance.organization_profiles` table and missing `public.users.id` column). This is the concrete inconsistency I discovered per the authorization boundary ("stop and report it").

---

## 4. Semantic compatibility assessment of FK adaptations

### Adaptation 1: `compliance.organization_profiles` → `app.organizations`

| Criterion | Assessment |
|---|---|
| Technical compatibility | `app.organizations.organization_id` is UUID PK — valid FK target |
| Semantic validity | `app.organizations` is the canonical organization entity in Package C (represents an org with tenant, legal details, is_active). Semantically the correct parent for user↔org membership. |
| FK behavior | `ON DELETE RESTRICT` preserved — matches ADR-054 I30 (FK без стирания истории) |
| Tenant semantics | `app.organizations.tenant_id` references `public.tenants` — org is tenant-scoped, consistent with membership model |

**Verdict:** Semantically valid replacement, not merely technically compatible.

### Adaptation 2: `public.users(id)` → `public.users(user_id)`

| Criterion | Assessment |
|---|---|
| Technical compatibility | `public.users.user_id` is UUID PK — valid FK target |
| Semantic validity | Correct reference to the canonical user identity PK |
| FK behavior | `ON DELETE RESTRICT` preserved — matches ADR-054 I30 |
| Provenance columns | `created_by`/`updated_by` reference `public.users(user_id)` — consistent with how `app.organizations` itself references `public.users(user_id)` |

**Verdict:** Semantically valid replacement, technically required (the `id` column does not exist).

---

## 5. RLS and tenant-isolation assessment

- **Canonical RLS loop** (Step 11) covers `app` schema tables with `tenant_id` only → `public.organization_members` (schema `public`, no `tenant_id`) is **not** RLS-covered by canonical bootstrap.
- **ADR-054 I23** enforces org isolation at the **application/service layer** (`OrganizationMembershipRepository` methods always require `organization_id`; cross-org reads back as absent).
- **No RLS policy is required** on `public.organization_members` to match ADR-054. The membership model's isolation contract is satisfied by the service/repository layer.

**Assessment:** Proposed DDL needs **no RLS additions**. ADR-054 invariant I29 (table in `public` schema) is satisfied. RLS behavior preserved.

---

## 6. Runtime compatibility assessment

**Runtime consumers of `public.organization_members` (6 modules):**
- `backend/api/dependencies.py` — `get_active_tenant_context` → `list_active_by_user(user_uuid)`
- `backend/api/routes/auth.py` — login JOIN for role_code
- `backend/services/organization/__init__.py` — domain export
- `backend/services/organization/domain/enums.py` — status/source enums
- `backend/services/organization/repositories.py` — repository port + record
- `backend/services/organization/service.py` — `OrganizationMembershipService` (sole writer, I18)
- `backend/infrastructure/organization/repositories/membership_repository.py` — SQLAlchemy adapter
- `backend/models/organization_member.py` — SQLAlchemy model `__tablename__ = "organization_members"`

**Runtime consumers of `app.memberships`:** Zero (no SQL, no writer, 0 rows).

**Consistency:** Proposed DDL creates `public.organization_members` in `public` schema — matches all existing runtime consumers exactly. No runtime code changes required. ADR-054 I16 preserved (sole canonical source).

---

## 7. Missing constraints / required changes

The proposed corrected DDL preserves **all** ADR-054 §5.1 definitions except the 2 adapted FK targets:

| Element | ADR-054 §5.1 | Proposed corrected DDL |
|---|---|---|
| id PK UUID gen_random_uuid() | ✅ | ✅ preserved |
| organization_id FK RESTRICT | → `compliance.organization_profiles` | → `app.organizations(organization_id)` |
| user_id FK RESTRICT | → `public.users(id)` | → `public.users(user_id)` |
| role_code VARCHAR(50) NOT NULL | ✅ | ✅ preserved |
| status CHECK active/suspended/revoked/archived | ✅ | ✅ preserved |
| joined_at/suspended_at/revoked_at/archived_at | ✅ | ✅ preserved |
| version INTEGER DEFAULT 1 | ✅ | ✅ preserved |
| created_by/updated_by UUID SET NULL | → `public.users(id)` | → `public.users(user_id)` |
| source VARCHAR(50) DEFAULT 'api' | ✅ | ✅ preserved |
| created_at/updated_at TIMESTAMPTZ now() | ✅ | ✅ preserved |
| UNIQUE(organization_id, user_id) | ✅ | ✅ preserved |
| Indexes ix_org_members_* | ✅ | ✅ preserved |
| Table in `public` schema (I29) | ✅ | ✅ preserved |
| ON DELETE RESTRICT (I30) | ✅ | ✅ preserved |

**No missing constraints.** No additional changes required beyond the 2 FK target adaptations.

---

## 8. Recommended final DDL

```sql
CREATE TABLE IF NOT EXISTS public.organization_members (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id UUID NOT NULL REFERENCES app.organizations(organization_id) ON DELETE RESTRICT,
    user_id         UUID NOT NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    role_code       VARCHAR(50) NOT NULL,
    status          VARCHAR(20) NOT NULL DEFAULT 'active'
                    CHECK (status IN ('active','suspended','revoked','archived')),
    joined_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    suspended_at    TIMESTAMPTZ,
    revoked_at      TIMESTAMPTZ,
    archived_at     TIMESTAMPTZ,
    version         INTEGER NOT NULL DEFAULT 1,
    created_by      UUID REFERENCES public.users(user_id) ON DELETE SET NULL,
    updated_by      UUID REFERENCES public.users(user_id) ON DELETE SET NULL,
    source          VARCHAR(50) NOT NULL DEFAULT 'api',
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_org_members_org_user UNIQUE (organization_id, user_id)
);

CREATE INDEX ix_org_members_org_status   ON public.organization_members (organization_id, status);
CREATE INDEX ix_org_members_org_role     ON public.organization_members (organization_id, role_code, status);
CREATE INDEX ix_org_members_user         ON public.organization_members (user_id);
```

**Only 2 adaptations from ADR-054 §5.1:**
1. `compliance.organization_profiles(organization_id)` → `app.organizations(organization_id)` (canonical org entity; table exists in bootstrap)
2. `public.users(id)` → `public.users(user_id)` (actual PK column name)

All other definitions preserved exactly.

---

## 9. Does ADR-054 require formal amendment?

**No formal ADR amendment required**, with the following reasoning:

- ADR-054 invariant **I16** ("public.organization_members — sole canonical source") is **preserved** by the proposed DDL (creates `public.organization_members` as the only membership table).
- The freeze explicitly states: "отклонения D1–D8 все safe (ADR update не требуется)" — deviations are classified as safe without ADR update.
- The FK target changes are **technical corrections** to make the accepted ADR-054 DDL executable against the actual canonical schema (Package C bootstrap), not semantic changes to the membership model.
- The accepted ADR-054 itself is the authority designating `public.organization_members` as canonical; the proposed DDL aligns canonical bootstrap with that accepted decision.

**However**, since the literal ADR-054 §5.1 DDL text references tables that don't exist in canonical bootstrap, I flag this as a documentation discrepancy worth tracking (not blocking). The DDL adaptation is a technical correction within the spirit of the accepted architecture.

---

## 10. Decisions requiring owner approval

| Decision | Required? | Rationale |
|---|---|---|
| Approve corrected DDL (2 FK target adaptations) | **YES** | DDL execution was not authorized by the original Option A approval; this is a schema correction to make ADR-054 DDL executable against canonical bootstrap |
| Approve adding `public.organization_members` to canonical bootstrap + baseline migration | **YES** | Already authorized in principle by Option A; now with corrected DDL ready for execution |
| Formal ADR-054 amendment for FK target changes | **NO** (recommended) | Technical correction, no semantic change; ADR update not required per freeze |

---

## Final status: **READY FOR OWNER APPROVAL**

The proposed corrected DDL is verified against canonical Package C bootstrap:
- `app.organizations(organization_id)` — exists, UUID PK, valid FK target
- `public.users(user_id)` — exists, UUID PK, valid FK target
- `compliance.organization_profiles` — does not exist (original ADR-054 target missing)
- `public.users(id)` — does not exist (original ADR-054 target invalid)

No DDL has been executed. No bootstrap or migration files modified. Working tree preserved.

**Owner confirmation requested:** Approve the corrected DDL (2 FK target adaptations) and authorization to add `public.organization_members` to `backend/migrations/ddl/canonical_schema_bootstrap.sql` (+ baseline migration if required by the repository's migration architecture).
