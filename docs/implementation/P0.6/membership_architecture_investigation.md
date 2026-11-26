# P0.6-M5 Post-Acceptance — Task 2: Membership Architecture Investigation

**Role:** Hermes — Senior MCP Security Architect / Execution & Governance Authority  
**Task:** `p0-6-g-r2-membership-architecture` (Task 2 of P0.6-M5 post-acceptance remediation)  
**Date:** 2026-11-25  
**Repository:** `/home/xiag/real-estate-os`  
**Branch:** `master` — HEAD `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Blocker addressed:** `block-008` (critical, owner)

---

## 1. Finding confirmed (block-008)

`get_active_tenant_context` (`backend/api/dependencies.py:128-202`) resolves memberships via `OrganizationMembershipService.list_active_by_user(user_uuid)`, which queries **`public.organization_members`** (no schema qualifier → `public`).

The canonical bootstrap (`backend/migrations/ddl/canonical_schema_bootstrap.sql`) creates **`app.memberships`** (line 660) but does **NOT** create `public.organization_members`. Therefore:

- Against a clean canonical database, every authenticated request fails at membership resolution (relation `public.organization_members` does not exist) before reaching any vertical slice — including M5 `/documents` and M4 `/deals`.
- The live dev DB still carries the legacy `public.organization_members` table (migration 054), so the live API works — the mismatch is concealed in production/dev but real for clean canonical deployment.
- M5 HTTP contract tests conceal it further by overriding `get_active_tenant_context` via `app.dependency_overrides`.

---

## 2. Forensic investigation — state of the two candidate tables

### Candidate A: `public.organization_members` (legacy migration 054)

| Property | Value |
|---|---|
| Schema/table | `public.organization_members` |
| Created by | Archived migration `054_organization_members.py` (ADR-054 §5.1) |
| Sole writer | `OrganizationMembershipService` (`backend/services/organization/service.py:133`) |
| ORM model | `backend/models/organization_member.py:34` `__tablename__ = "organization_members"` |
| Domain aggregate | `backend/services/organization/domain/models.py:39` `OrganizationMembership` (frozen) |
| Repository port | `backend/services/organization/repositories.py` (`OrganizationMembershipRepository`) |
| SQLAlchemy adapter | `backend/infrastructure/organization/repositories/membership_repository.py:62` |
| FK targets | `compliance.organization_profiles(organization_id)` RESTRICT; `public.users(user_id)` RESTRICT |
| Statuses | active / suspended / revoked / archived |
| Uniqueness | `UNIQUE(organization_id, user_id)` |
| Version/optimistic concurrency | Yes (`version`) |
| RLS | Not enabled on this table |

### Candidate B: `app.memberships` (canonical bootstrap Package C)

| Property | Value |
|---|---|
| Schema/table | `app.memberships` |
| Created by | `backend/migrations/ddl/canonical_schema_bootstrap.sql` line 660 |
| Sole writer | **None** — zero runtime consumers |
| Runtime references | **Zero** (grep of `backend/api`, `backend/services`, `backend/application`, `backend/platform` finds no SQL against `app.memberships`) |
| FK targets | `app.organizations(organization_id)` RESTRICT; `public.users(user_id)` RESTRICT; `public.tenants(tenant_id)` RESTRICT |
| Statuses | `role CHECK (OWNER/ADMIN/BROKER/AGENT/COMPLIANCE)`, `is_active BOOLEAN`, `deleted_at` |
| Uniqueness | `UNIQUE(organization_id, user_id)` |
| Version | `version INT` |
| Rows in dev DB | 0 |

### Which routes depend on tenant context (and thus membership resolution)

`backend/api/deals.py`, `backend/api/tenant_accounting.py`, `backend/api/properties.py`, `backend/api/dependencies.py`, `backend/api/routes/documents.py`, `backend/api/routes/promote_to_deal.py`, `backend/api/routes/auth.py`, `backend/api/clients.py`, `backend/api/mcp_policy.py`, `backend/api/users.py` — **10 route modules**, all through `get_active_tenant_context` → `public.organization_members`.

---

## 3. Approved architecture — which model is canonical?

### Package B domain architecture (approved, ADR-054)

`docs/architecture/org-membership-freeze.md`:
- Status: **Implemented — G0-B CLOSED**, ADR-054 **Accepted** (2026-08-08).
- Invariant **I16**: "`public.organization_members` — единственный canonical источник user↔org membership" (grep: no other table with (organization_id, user_id) pair; no second writer).
- Invariant **I29**: "`SELECT schemaname FROM pg_tables WHERE tablename='organization_members'` = public".
- Invariant **I18**: `OrganizationMembershipService` sole writer of `public.organization_members`.
- Invariants I16–I30: "15/15 PROVEN; acceptance A1–A12 12/12 PASS".

### Package C canonical bootstrap

`backend/migrations/ddl/canonical_schema_bootstrap.sql` line 660: creates `app.memberships` with a **different** schema (`tenant_id`, `team_id`, `is_active`, `deleted_at`, `role` CHECK OWNER/ADMIN/BROKER/AGENT/COMPLIANCE). Does **not** create `public.organization_members`. Owner-approved via Package C approval (ev-024, 2026-11-22) — but the approval explicitly states: "Это не является разрешением на выполнение миграций или DDL" (not authorization to execute migrations/DDL).

### Assessment

The **approved domain architecture (Package B / ADR-054 Accepted)** designates `public.organization_members` as the sole canonical membership source. All 10 route modules and the sole writer service are built against it. `app.memberships` (Package C bootstrap) is a **divergent, zero-consumer, zero-row table** that was added to canonical bootstrap but never wired into runtime.

**Conclusion:** `public.organization_members` is the approved canonical membership source; `app.memberships` is the divergent element that must be reconciled into the bootstrap.

---

## 4. Options analysis

### Option A — Add `public.organization_members` to canonical bootstrap (RECOMMENDED)

**Action:** Add the already-approved ADR-054 DDL for `public.organization_members` to `canonical_schema_bootstrap.sql` (and the baseline migration if separate), so a clean canonical bootstrap contains the table that all runtime code and the accepted domain freeze already require.

**Consequences:**
- Zero runtime code changes — every consumer already targets `public.organization_members`.
- Preserves the accepted ADR-054 freeze invariants (I16–I30) unchanged.
- Minimal, targeted DDL addition to canonical bootstrap + baseline migration.
- `block-008` resolved: clean canonical DB can bootstrap `public.organization_members`; all authenticated slices deploy.
- No new table, no duplicate membership model, no ORM redesign.

**Risk:** Low — purely additive DDL matching an already-accepted architecture decision.

### Option B — Migrate all consumers to `app.memberships` (NOT RECOMMENDED)

**Action:** Re-point `get_active_tenant_context`, `OrganizationMembershipService`, `auth.py:login`, all 10 route modules, the domain aggregate, repository port, and SQLAlchemy model to `app.memberships`; rewrite the state-machine/CAS path; add RLS policies for the new schema; reconcile `compliance.organization_profiles` vs `app.organizations` FK targets.

**Consequences:**
- Large, invasive change touching 10 route modules, the domain aggregate, service layer, repository port, SQLAlchemy model, and tests.
- Directly contradicts the Accepted ADR-054 freeze (I16 explicitly designates `public.organization_members`).
- Requires a new canonical architecture decision (owner approval) and full regression of tenant isolation.
- High risk of introducing tenant-isolation regressions.

**Risk:** High — effectively re-architecting the membership domain.

---

## 5. Recommendation

**Adopt Option A.** Add `public.organization_members` (ADR-054 DDL) to the canonical bootstrap. This aligns canonical bootstrap with the already-accepted domain architecture, requires no runtime changes, and resolves `block-008` with the smallest safe change set.

**Owner decision required:** Approve the canonical-bootstrap DDL addition (Option A) before any DDL is executed. I will not execute migration/bootstrap changes without explicit approval.

---

## 6. Implementation prerequisites (after owner approval)

If Option A is approved:
1. Add `public.organization_members` DDL to `backend/migrations/ddl/canonical_schema_bootstrap.sql` (matching ADR-054 §5.1 exactly).
2. Add to baseline migration (`backend/migrations/versions/001_canonical_schema_baseline.py`) if one exists separately.
3. Reconcile the development database (dev DB already has the table; verify schema parity with ADR-054 DDL: columns, UNIQUE, CHECK, indexes, FKs).
4. Verify `get_active_tenant_context` works against clean canonical bootstrap (disposable PG).
5. Close `block-008` with evidence.

**No DDL or migration will be executed without explicit owner approval of Option A.**
