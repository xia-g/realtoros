# MEMBERSHIP_R4_FORENSIC_REPORT

**Task:** P0.6-MEMBERSHIP-R4 — Canonical Organization ORM Implementation & Membership FK Alignment  
**Phase:** Phase A — Final Pre-Implementation Inspection  
**Repository:** `/home/xiag/real-estate-os`  
**Branch:** `master`  
**HEAD:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Dirty tree:** 406 entries (preserved)  
**Date:** 2026-11-25  
**Architecture authority:** ADR-054 (`docs/architecture/org-membership-freeze.md`)  
**Canonical DDL:** `backend/migrations/ddl/canonical_schema_bootstrap.sql`

---

## 1. Executive Summary

Phase A forensic inspection established the exact canonical `app.organizations` DDL, existing ORM conventions, registration path, and confirmed the root cause:

- **Canonical `app.organizations` table** exists in bootstrap DDL [S7.01] with PK `organization_id`, `tenant_id` → `public.tenants.tenant_id` (RESTRICT), `created_by`/`updated_by` → `public.users.user_id`, UNIQUE(`tenant_id`), and RLS tenant isolation policies.
- **No SQLAlchemy ORM model maps to `app.organizations`** — the only `Organization` class is a domain dataclass (not ORM).
- **`OrganizationMember.organization_id` FK** references non-existent `compliance.organization_profiles.organization_id` (stale).
- **Existing `app.*` ORM models** (`Deal`, `Property`) use the convention: `__tablename__ = "<name>"`, `__table_args__ = {"schema": "app"}`, PK `id` → column name via `name=`, schema-qualified FK strings like `ForeignKey("public.tenants.tenant_id")`.
- **Model registration** via `backend/models/__init__.py` — explicit imports added to `__all__` and import statements.
- **Dev database** (`realtoros` on port 5432) contains both `app.organizations` and `public.organization_members` matching canonical DDL.

---

## 2. A1 — Canonical Table Definition (`app.organizations`)

**Source:** `backend/migrations/ddl/canonical_schema_bootstrap.sql` [S7.01], lines 563–582

| Column | Type | Nullable | Default | FK |
|--------|------|----------|---------|-----|
| `organization_id` | UUID | NOT NULL | `gen_random_uuid()` | PK |
| `tenant_id` | UUID | NOT NULL | — | → `public.tenants.tenant_id` RESTRICT |
| `name` | VARCHAR(255) | NOT NULL | — | — |
| `legal_name` | VARCHAR(255) | NOT NULL | — | — |
| `inn` | VARCHAR(12) | NOT NULL | — | — |
| `kpp` | VARCHAR(9) | NULL | — | — |
| `ogrn` | VARCHAR(15) | NULL | — | — |
| `legal_form` | VARCHAR(32) | NOT NULL | — | — |
| `tax_regime_type` | VARCHAR(32) | NOT NULL | `'USN_INCOME'` | — |
| `legal_address` | JSONB | NOT NULL | — | — |
| `is_active` | BOOLEAN | NOT NULL | `true` | — |
| `version` | INTEGER | NOT NULL | `1` | — |
| `created_at` | TIMESTAMPTZ | NOT NULL | `clock_timestamp()` | — |
| `created_by` | UUID | NULL | — | → `public.users.user_id` |
| `updated_at` | TIMESTAMPTZ | NOT NULL | `clock_timestamp()` | — |
| `updated_by` | UUID | NULL | — | → `public.users.user_id` |
| `deleted_at` | TIMESTAMPTZ | NULL | — | — |

**Constraints:** PK `organization_id`; UNIQUE(`tenant_id`); FK RESTRICT on `tenant_id`, `created_by`, `updated_by`.

**Dev DB verification:** `app.organizations` exists on port 5432 `realtoros` with matching columns, PK, FKs, indexes, and RLS tenant isolation policies (`tenant_isolation_allow`, `tenant_isolation_hard` RESTRICTIVE).

---

## 3. A2 — Existing Domain Model

**File:** `backend/domains/organization/models.py:36–48`

`Organization` is a **plain Python dataclass** extending `AggregateRoot` — not a SQLAlchemy declarative model. It is:
- Not imported by `backend/models/__init__.py`
- Not registered in SQLAlchemy metadata
- Not a `mapped_column`-based model
- Represents the same aggregate conceptually but is not an ORM mapping

The new ORM model must not introduce a second domain entity or duplicate business logic.

---

## 4. A3 — Existing ORM Conventions

**Pattern (from `backend/models/deal.py`, `backend/models/property.py`):**

```python
class Deal(UUIDMixin, TimestampMixin, Base):
    __tablename__ = "deals"
    __table_args__ = {"schema": "app"}

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        name="deal_id",   # Python attr 'id' → column 'deal_id'
    )
    # ... FKs use schema-qualified strings:
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("public.tenants.tenant_id"), nullable=False
    )
```

**Conventions identified:**
- Declarative base: `backend.database.Base` (`DeclarativeBase`)
- Mixins: `UUIDMixin` (id PK), `TimestampMixin` (created_at/updated_at)
- `__tablename__` = physical table name without schema; schema via `__table_args__ = {"schema": "app"}`
- PK column: Python attr `id` → actual column name via `name="<pk_col>"`
- FKs: schema-qualified strings (`"schema.table.column"`)
- Registration: explicit imports in `backend/models/__init__.py` + `__all__` entry

---

## 5. A4 — Registration Path

**File:** `backend/models/__init__.py`

Models are imported explicitly (not auto-discovered) and listed in `__all__`. Adding a model requires:
1. Import statement in the import block
2. `__all__` entry

**Verification:** `from backend.models import *` succeeds; `OrganizationMember` already imported and registered.

---

## 6. Root Cause

`OrganizationMember.organization_id` FK targets `compliance.organization_profiles.organization_id` — a table that exists in ORM metadata (via `OrganizationProfileTable`) but does **not** exist in canonical DDL. The canonical target `app.organizations.organization_id` cannot be used because no SQLAlchemy ORM model maps to `app.organizations`. This is the complete block-008 root cause.

---

## 7. Check List — Checks NOT Performed and Why

| Check | Not performed | Reason |
|-------|--------------|--------|
| Clean canonical bootstrap | ❌ | Read-only Phase A; requires separate owner authorization |
| DDL/DML against database | ❌ | Strictly prohibited in Phase A |
| Creating ORM model | ❌ | Phase B (this inspection only) |

---

**Report path:** `docs/implementation/P0.6/MEMBERSHIP_R4/MEMBERSHIP_R4_FORENSIC_REPORT.md`

**Next action:** Phase B — create `backend/models/organization.py`, register in `__init__.py`, correct FK in `organization_member.py`.
