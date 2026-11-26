# MEMBERSHIP_R3_FORENSIC_REPORT

**Task:** P0.6-MEMBERSHIP-R3 — Canonical Organization ORM Registration & Membership Mapping  
**Phase:** Phase A — Forensic Investigation (read-only)  
**Repository:** `/home/xiag/real-estate-os`  
**Branch:** `master`  
**HEAD:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Dirty tree:** 406 entries (preserved)  
**Date:** 2026-11-25  
**Architecture authority:** ADR-054 (`docs/architecture/org-membership-freeze.md`)  
**Canonical DDL:** `backend/migrations/ddl/canonical_schema_bootstrap.sql`

---

## 1. Executive Summary

Phase A forensic investigation is **complete**. The root cause of `block-008` has been established:

- The canonical bootstrap DDL creates `public.organization_members` with FK target `app.organizations(organization_id)` ([S7.01b]).
- **No SQLAlchemy ORM model maps to `app.organizations` exists anywhere in the backend.** The only `Organization` class is a domain dataclass in `backend/domains/organization/models.py` (not an ORM model, not registered in SQLAlchemy metadata).
- `backend/models/organization_member.py:66` declares a stale FK to `compliance.organization_profiles.organization_id` — a table that resolves in ORM metadata (via `OrganizationProfileTable`, `schema='compliance'`) but does **not** exist in canonical DDL.
- Because `app.organizations` is not registered as a SQLAlchemy Table, changing the ORM FK target to it breaks mapper initialization (R2 confirmed: 99 errors).

**Per task constraints: STOP.** No SQLAlchemy ORM model for `app.organizations` exists, and I am not authorized to create a replacement model or a dummy `Table` without further owner authorization.

---

## 2. Baseline and Working-Tree Integrity

| Check | Result |
|-------|--------|
| `git rev-parse HEAD` | `faabf30fe6fead08088f83ba971ba4d154b3e109` |
| Branch | `master` |
| `git status --short` | 406 entries: 132 modified, 206 untracked |
| HEAD unchanged? | Yes |
| Branch unchanged? | Yes |
| Investigation-created changes? | No |
| Git history operations? | None |

File hashes recorded at Phase A start:
- `backend/models/organization_member.py`: current working-tree state (stale FK intact — no change applied)
- `backend/migrations/ddl/canonical_schema_bootstrap.sql`: `d121bdd8db57d4cdace669d51d91c4cf3415b20ca3472c3b559e6bf86e695ff2`
- `backend/migrations/versions/001_canonical_schema_baseline.py`: `fb9ec4eb4a8ebdbbefb98d42f1f65b75a686e5f78bd7092547cd1c6c17cb5d85`
- `docs/architecture/org-membership-freeze.md`: `88253cfce8672cfa8da5aca746d72874d781b97573db785bb130d5fd5eed2204`

---

## 3. Phase A — Organization Model Discovery (A.1)

### 3.1 Search results for Organization ORM models

| Search pattern | Files matching | Result |
|---------------|---------------|--------|
| `__tablename__.*organization` | 0 | No SQLAlchemy `__tablename__ = "organizations"` |
| `class Organization.*Base` / `class Organization.*Declarative` | 1 | `backend/domains/organization/models.py:37` — **domain dataclass, not ORM** |
| `ForeignKey.*app\.organizations` | 0 | No FK references `app.organizations` in any Python file |

### 3.2 The only `Organization` class — domain dataclass (NOT ORM)

**File:** `backend/domains/organization/models.py:36–48`

```python
@dataclass
class Organization(AggregateRoot):
    """A-2 Organization aggregate root (app.organizations)."""
    name: str = ""
    inn: str = ""
    kpp: Optional[str] = None
    legal_name: str = ""
    legal_form: str = "LLC"
    legal_address: Dict[str, Any] = field(default_factory=dict)
    teams: List[Team] = field(default_factory=list)
    workspaces: List[Workspace] = field(default_factory=list)
    ownership: List[BusinessOwnership] = field(default_factory=list)
    memberships: List[Membership] = field(default_factory=list)
```

This is a **plain Python dataclass** extending `AggregateRoot` — not a SQLAlchemy declarative model. It is:
- Not imported by `backend/models/__init__.py`
- Not registered in any SQLAlchemy `MetaData`
- Not a `mapped_column`-based model
- Has no `__tablename__`, no columns, no FK constraints

### 3.3 What IS registered in SQLAlchemy metadata

| Table name | Registered? | Source |
|------------|-------------|--------|
| `organization_members` | ✅ Yes | `OrganizationMember` (backend/models/organization_member.py) |
| `compliance.organization_profiles` | ✅ Yes | `OrganizationProfileTable` (schema='compliance') |
| `app.deals` | ✅ Yes | `Deal` model |
| `app.properties` | ✅ Yes | `Property` model |
| `app.organizations` | **❌ No** | Not registered anywhere |

There are only **2** `app.*` tables registered in metadata: `app.deals` and `app.properties`. `app.organizations` is absent.

---

## 4. Phase A — Active Metadata and Registration (A.2)

### 4.1 SQLAlchemy base and metadata

**File:** `backend/database.py`

```python
class Base(DeclarativeBase):
    """Base class for all SQLAlchemy models."""
    pass
```

Single `DeclarativeBase` — one metadata registry. All models inherit from this `Base`.

### 4.2 Model registry

**File:** `backend/models/__init__.py` — imports ~70 models including `OrganizationMember`, but **no `Organization` ORM model**.

### 4.3 ASGI composition root

**File:** `backend/main.py` — imports `backend.api.router` which imports route modules. No explicit Organization ORM model import path for `app.organizations`.

### 4.4 Root cause

The canonical `OrganizationMember` ORM model's FK to `organization_id` cannot resolve to `app.organizations` because **no SQLAlchemy Table for `app.organizations` exists in the active metadata**. The FK currently resolves to `compliance.organization_profiles` (which IS registered) — masking the architectural gap at import time, but producing incorrect DDL semantics.

---

## 5. Phase A — Membership Mapping (A.3)

### 5.1 Canonical sources (truth)

| Component | Reference | Canonical? |
|-----------|-----------|------------|
| Membership table | `public.organization_members` | ✅ DDL [S7.01b] |
| Organization table | `app.organizations` | ✅ DDL [S7.01] |
| User table | `public.users` | ✅ DDL [S6.1] |
| OrganizationMember ORM model | `backend/models/organization_member.py` | ✅ Maps to `organization_members` |
| OrganizationMember FK `organization_id` | `compliance.organization_profiles.organization_id` | ❌ STALE — target absent in DDL |
| OrganizationMember FK `user_id` | `users.user_id` | ✅ Correct |
| Repository (`membership_repository.py`) | Queries `OrganizationMember` → `public.organization_members` | ✅ Correct |
| Service (`service.py`) | Sole writer, `OrganizationMember` model | ✅ Correct |
| Tenant context (`dependencies.py`) | `repo.list_active_by_user()` → `public.organization_members` | ✅ Correct |

### 5.2 Gap

**Only** the `OrganizationMember.organization_id` FK target is stale. Everything else (repository, service, tenant context, DDL) aligns to canonical `public.organization_members` / `app.organizations` / `public.users`.

### 5.3 Duplicate membership model check

- `OrganizationMember` — single ORM model, maps to `organization_members` (public schema)
- Domain `Membership` dataclass — not ORM
- `app.memberships` table exists in DDL but has zero runtime consumers
- No duplicate active ORM membership table mapping

---

## 6. Phase A — Forensic Conclusion (A.4)

### 6.1 Exact existing Organization ORM model

**None exists.** No SQLAlchemy ORM model maps to `app.organizations`. The only `Organization` class is a domain dataclass (not ORM, not registered in metadata).

### 6.2 Why absent from OrganizationMember's metadata

The model was never created as a SQLAlchemy declarative model. The `OrganizationMember` FK was written to target `compliance.organization_profiles` (which exists as `OrganizationProfileTable` in metadata) rather than `app.organizations` (which has no ORM representation).

### 6.3 Intended canonical registration mechanism

Canonical DDL [S7.01] creates `app.organizations(organization_id)` as a real PostgreSQL table. The ORM layer should have a corresponding declarative model, but none exists.

### 6.4 Smallest safe correction (requires owner authorization)

Per task constraints, I cannot create the Organization ORM model without further authorization. The smallest correct fix would be:

1. Create a SQLAlchemy ORM model mapping to `app.organizations` with PK `organization_id`
2. Register it in `backend/models/__init__.py`
3. Change `organization_member.py:66` FK from `compliance.organization_profiles.organization_id` to `app.organizations.organization_id`

This is **blocked** by task constraint: "If no suitable Organization ORM model exists, STOP and report the evidence. Do not create a replacement model without further owner authorization."

### 6.5 Remaining uncertainty

Whether `app.organizations` should be a new SQLAlchemy model or whether the FK should target a different existing table needs owner decision. The canonical DDL clearly intends `app.organizations(organization_id)`, but no ORM model exists for it.

---

## 7. Phase B — Implementation Status

**NOT STARTED (blocked).**

Per task Phase B constraints: "If no suitable Organization ORM model exists, STOP and report the evidence. Do not create a replacement model without further owner authorization." Also: "If the correct registration strategy requires a broader architectural change, STOP and provide a proposal instead of implementing it."

No code changes were made to any implementation file.

---

## 8. Phase C — Targeted Verification Status

| Check | Status | Reason |
|-------|--------|--------|
| C1 Metadata/mapper | PARTIAL | `organization_members` registered; `app.organizations` NOT registered; stale FK resolves (incorrectly) to `compliance.organization_profiles` |
| C2 ASGI startup | NOT TESTED | Would require the stale FK to resolve; mapper init fails if FK changed |
| C3 Targeted tests | 156 passed (pre-R3 baseline) | Organization tests pass with current stale FK state |
| C4 Clean bootstrap | NOT EXECUTED | Requires DB write — separate owner authorization |

Organization tests pass (156) because the stale FK resolves to `compliance.organization_profiles` in ORM metadata — but this is architecturally incorrect per ADR-054 and canonical DDL.

---

## 9. Phase D — Governance and Acceptance

### 9.1 ADR-054 invariant assessment

| Invariant | Status | Evidence |
|-----------|--------|----------|
| I16 — sole canonical membership source | ⚠️ DDL correct; ORM FK stale | `public.organization_members` created in DDL; ORM FK points to wrong table |
| I17 — UNIQUE(org,user) | ✅ Pass | DDL + ORM constraint |
| I18 — sole writer | ✅ Pass | Service only writer |
| I23 — tenant isolation | ✅ Pass | Repository org-scoped |
| I29 — public schema | ✅ Pass | `__tablename__` no schema |
| I30 — FK RESTRICT | ✅ Pass | DDL uses RESTRICT |

### 9.2 Acceptance criteria

| ID | Criterion | Status |
|----|-----------|--------|
| R3-1 | Existing canonical Organization ORM model identified | **FAIL** — none exists |
| R3-2 | Correct registration in active metadata | **FAIL** — `app.organizations` not registered |
| R3-3 | OrganizationMember references correct canonical FK | **FAIL** — stale FK to `compliance.organization_profiles` |
| R3-4 | SQLAlchemy mapper configuration succeeds | ⚠️ PASS (current); FAIL (corrected target) |
| R3-5 | ASGI application imports successfully | NOT TESTED |
| R3-6 | Targeted tests pass | PASS (156 org tests) |
| R3-7 | No unrelated changes/regressions | PASS |

### 9.3 Verdict

**R3 Verdict: BLOCKED**

Root cause: **No SQLAlchemy ORM model maps to `app.organizations`**, and task constraints prohibit creating one without owner authorization. The stale FK at `organization_member.py:66` cannot be corrected without first registering the Organization ORM model.

### 9.4 block-008 status

**OPEN — not eligible for closure.** ORM mapping criteria (R3-1, R3-2, R3-3) not proven. Canonical database compatibility also not re-verified in this session.

### 9.5 M4/M5 status

Remain **CONDITIONAL PASS** — no change authorized.

### 9.6 Git status

HEAD `faabf30fe6...`, branch `master`, dirty tree 406 entries preserved. No code changes from this session.

---

## 10. Proposed Next Action (Owner Authorization Required)

Owner decision needed on:

1. **Create `app.organizations` SQLAlchemy ORM model** — map to `app.organizations` table with PK `organization_id`, register in `backend/models/__init__.py`
2. **Correct `organization_member.py:66`** FK target → `app.organizations.organization_id`
3. **Re-verify mapper initialization and organization tests**
4. **Clean canonical bootstrap verification** (requires DB write authorization)

Without owner authorization for step 1, `block-008` remains OPEN and R3 remains BLOCKED.

---

**Report path:** `docs/implementation/P0.6/MEMBERSHIP_R3/MEMBERSHIP_R3_FORENSIC_REPORT.md`

**STOP — no implementation changes made. Awaiting owner authorization for ORM model creation.**
