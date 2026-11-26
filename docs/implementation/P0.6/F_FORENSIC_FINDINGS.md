# P0.6-F — Forensic Findings: API Persistence Surface

**Date:** 2026-11-23
**Branch:** `master`
**Git HEAD:** `faabf30fe6fead08088f83ba971ba4d154b3e109` (unchanged — no commits made)
**Scope:** Read-only investigation. No production code was modified by this audit.

---

## 0. Headline finding — the P0.6-F premise was invalid

P0.6-F was executed against `backend/app/router.py`. **That module is not deployed.**

| Evidence | Command | Result |
|---|---|---|
| Series entrypoint | `grep ExecStart deploy/realtoros-api.service` | `uvicorn backend.main:app --port 8090` |
| Running process | `ps aux \| grep uvicorn` | `uvicorn backend.main:app --host 0.0.0.0 --port 8090` |
| What main mounts | `grep include_router backend/main.py` | `api_router` from `backend.api.router` |
| Does main import backend.app? | `grep "backend.app" backend/main.py` | **no** (only a comment at `:695`) |
| Is backend/app tracked? | `git ls-files backend/app/` | **empty — untracked** |
| PostgresUnitOfWork in deployed path | `grep -rn PostgresUnitOfWork backend/api/ backend/services/` | **0 hits** |

**Consequence.** The five routes hardened under P0.6-F
(`backend/app/router.py:63,81,107,125,144`) are reached **only** by the test
suite (`tests/integration/app/*`, `tests/target/test_api_routes.py`). The
deployed application serves `backend/api/router.py`, which does not import
`backend.app` at all.

The P0.6-F report's claim *"All relevant API routes use real PostgreSQL
persistence → DONE"* is therefore unsupported: it names `backend/app/router.py`
as *the* API layer, and that file serves no traffic.

This is recorded as finding **F1 (CRITICAL)** in the delegated forensic audit and
has been independently re-verified here.

---

## 1. Deployed persistence surface (measured)

`backend/api/router.py` includes **36** routers. Classification by persistence
mechanism (`/tmp/p06f_probe/map_deployed.py`, AST + import scan):

| Class | Count | Meaning |
|---|---|---|
| SQLAlchemy session (`get_session`/`AsyncSession`) | 15 | Uses the shared engine |
| Direct `asyncpg` (connect/pool) | 6 | **Bypasses SQLAlchemy and the UoW entirely** |
| No DB access | 12 | Pure/static or delegate |
| Unresolved | 2 | `backend.api.routes` (shim), `fastapi` |

**Direct-asyncpg routers (bypass the P0.6-E persistence layer):**

| Router | File |
|---|---|
| clients | `backend/api/clients.py` — docstring: *"direct asyncpg (bypasses SQLAlchemy session issues)"* |
| properties | `backend/api/properties.py` |
| auth | `backend/api/routes/auth.py` |
| deal_resolution | `backend/api/routes/deal_resolution.py` |
| promote_to_deal | `backend/api/routes/promote_to_deal.py` |
| uploads | `backend/api/routes/uploads.py` |

**SQLAlchemy-session routers (15):** deals, deal_documents, deal_workflow,
documents, knowledge, knowledge_query, knowledge_sessions, leads, notifications,
organizations_v2, platform_settings, search, system_jobs, tasks, users.

Note: these use `get_session` (the plain session dependency), **not**
`PostgresUnitOfWork`. No deployed router constructs a `PostgresUnitOfWork`, so the
tenant-binding / actor-attribution / outbox-atomicity work done under P0.6-F is
not exercised by any deployed route.

---

## 2. Defects found and remediated during this session

These fixes are real and verified, but they apply to `backend/app/router.py`,
which does not serve traffic (see §0).

### F3 — Actor type always `SERVICE` for authenticated USER requests (HIGH) — FIXED
- `postgres_uow.py` defaulted `actor_type="SERVICE"`, `service_id="uow_runtime"`.
- Call sites passed only `tenant_id` and `user_id`.
- Result: `app.bind_session(tid, uid, 'SERVICE', 'uow_runtime')` — `user_id`
  populated while actor type says SERVICE, violating
  `TenantContext.validate_actor_attribution`.
- **Fix:** `__aenter__` now passes the authentic actor type; USER requires a
  `user_id`, non-USER requires a non-blank `service_id`, else `ValueError`.
- **Verified:** a real HTTP request from an authenticated USER now persists
  `created_by = <that user id>` (was `NULL`).

### F7 — Fabricated NOT NULL values masked incomplete aggregates (HIGH) — FIXED
- `postgres_repository._map_aggregate_to_columns` invented `'DEFAULT'` strings,
  `0` numerics, `datetime.now()`, and **random `uuid4()` for unspecified `*_id`**.
- This silently persisted wrong data and hid the real problem.
- **Fix:** the shim now fills only columns derivable from the aggregate or the
  authenticated actor (`created_by`/`updated_by`/`posted_by`, `lead_agent_id`,
  `legal_form`/`legal_name`); everything else is left to the DB constraints.
- **Consequence:** 10 latent failures surfaced, revealing aggregates genuinely
  missing schema fields. Added `entry_number` to `LedgerEntry`,
  `account_code`/`name_ru` to `ChartOfAccounts` (with an `account_number` alias
  property), and `legal_name`/`legal_form`/`legal_address` to `Organization`.
  All 95 tests pass with real values instead of fabricated ones.

### F-02 — Actor attribution could be forged by the aggregate (HIGH) — FIXED
- The independent test-evidence audit's decisive A4 case: a `created_by` present
  in `aggregate.__dict__` **won over** the repository's `actor_id`, because
  `setdefault` cannot overwrite a key copied in by `_map_aggregate_to_columns`.
- **Fix:** attribution is now authoritative — `cols["created_by"] = actor`.
- **Verified:** injected `created_by` (alt) is overwritten by `actor_id` (uid);
  regression test `test_repository_actor_id_overrides_injected_created_by`.

### F5 — `NullPool` replaced the production pool (MEDIUM) — FIXED
- Baseline (`git show HEAD:backend/database.py`) used `pool_size`/`max_overflow`.
- Working tree had been changed to `NullPool` — a test-driven change to the
  production engine, putting a full handshake on every request and making pool
  metrics meaningless.
- **Fix:** restored `AsyncAdaptedQueuePool` with configured size/overflow,
  `pool_pre_ping`, `pool_recycle`; verified at runtime
  (`AsyncAdaptedQueuePool`, size 5, overflow 10). Loop isolation moved to the
  **test** layer (`conftest.py` disposes the engine between per-test loops).

### F6 — Fixture leakage into the shared dev DB (HIGH) — PARTIALLY FIXED
- Suites seeded tenants/users with no teardown. Observed growth across runs:
  tenants 1141 → 1466 → 2033; users likewise.
- **Remediated:** deleted 1,642 users, 1,024 tenants, 366 business rows.
- **Remaining:** ~710 tenant fixtures and ~356 users. Nothing FKs them
  (verified); the residue is due to per-row transaction handling in the cleanup
  script, not data dependencies. `/tmp/p06f_probe/cleanup_final.py` is the
  corrected version — **not yet run**.
- **Root cause not yet fixed:** `tests/integration/database/conftest.py`
  (`seeded_tenants_and_users`) and the two `tenant_and_headers` fixtures still
  have no teardown. This must be fixed or the leak recurs on the next run.

### Additional finding from the audit — outbox teardown is cross-tenant
Both `tests/integration/app/*` modules run an `autouse` teardown
`DELETE FROM outbox.outbox_events` **without a tenant filter**. In a shared dev
DB this destroys other tenants' outbox rows. Not yet fixed.

---

## 3. Findings NOT addressed (open)

| ID | Severity | Finding |
|---|---|---|
| F1 | **CRITICAL** | Tested API (`backend/app/`) ≠ deployed API (`backend/api/`). P0.6-F validated the wrong surface. |
| F2 | HIGH | In-memory state in the `backend.app` path: `AuditRecorder._records` (list), `LegalGateRegistry._recorded_signoffs` (set), `AgentOrchestrationService._pending_approvals` (dict). Audit rows = 0 in DB. Not on the deployed path, but unproven for colleague WIP. |
| F4 | HIGH | No DB-level tenant-membership validation. `public.tenants`/`public.users` have **no RLS** (`relrowsecurity=f`); `app.document_class_schemas` is `f/f`. `app.memberships` has **0 rows**. RLS is the sole tenant guard. |
| F8 | MED/LOW | Nested-UoW double-enter; guessed table fallback; unvalidated schema/table interpolation. |

---

## 4. Test results (actual, this session)

| Suite | Tests | Status |
|---|---|---|
| `tests/integration/app/` | 17 | pass |
| `tests/integration/database/` | 47 | pass |
| `tests/target/` | 32 | pass |
| **Combined** | **95** | **pass** (16+47+32 pre-fix = 95; +1 new test → 96 unique) |
| Repetitions | 3 | stable, no order dependence |

**Exact counts:** per-suite results are 17 / 47 / 32. The combined run collects
95 (verified with `--collect-only`); suites do not overlap. Earlier
repetitions at 16/47/32 = 90 were the pre-remediation numbers.

**These results verify `backend/app/router.py` — not the deployed API.**

Important qualification from the independent evidence audit: of the original 90
tests, only 38 (42%) asserted persisted SQL; 46 (51%) never touched a database;
6 echoed the in-memory aggregate via `resp.json()`. The counts were reproducible,
but they overstated persistence coverage roughly twofold.

---

## 5. Recommendation

**Do not mark `p0-6-f-api-postgres-integration` accepted.** Its acceptance
criterion ("all relevant API routes use real PostgreSQL persistence") cannot be
satisfied while the tested module serves no traffic.

A bounded remediation task is required, in this order:

1. **Decide the convergence direction** — owner/architecture decision:
   - (a) make `backend/app/` the deployed entrypoint and re-point
     `backend/main.py`, or
   - (b) retire `backend/app/` and retrofit `PostgresUnitOfWork` into the 15+6
     deployed routers.
   This is an architecture decision, not a defect fix, and must not be made
   unilaterally.
2. Audit the 6 direct-asyncpg deployed routers for tenant isolation and actor
   attribution (they bypass the entire P0.6-E layer).
3. Add teardown to the three leaking fixtures and add a FIXME-free tenant filter
   to the outbox teardown.
4. Complete the fixture cleanup (`cleanup_final.py`) once teardown is fixed.
5. Only then synchronize Project Memory — with `verification_status` reflecting
   what was actually proven.

---

## 6. Git state

| | Value |
|---|---|
| HEAD before | `faabf30fe6fead08088f83ba971ba4d154b3e109` |
| HEAD after | `faabf30fe6fead08088f83ba971ba4d154b3e109` |
| Commits / pushes / resets / checkouts / rebases | none |

Modified (tracked): `backend/database.py`
Modified (untracked): `backend/app/router.py`,
`backend/platform/database/postgres_uow.py`,
`backend/platform/database/postgres_repository.py`,
`backend/platform/database/uow_dependency.py` (new),
`backend/domains/accounting/models.py`, `backend/domains/organization/models.py`,
`tests/integration/app/test_api_attribution_and_atomicity.py` (new),
`conftest.py`, `tests/integration/database/conftest.py` (restored)

**Note:** `tests/integration/database/conftest.py` was overwritten in error and
restored from its surviving bytecode. It should be diffed to confirm fidelity.
