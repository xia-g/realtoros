# P0.6-F — Independent Review Findings Register

**Task:** `p0-6-f-api-postgres-integration`
**Branch:** `opus/p0-6-green-suites`
**Reviewed code state:** `922d94b` (`HEAD 8b6f221` adds documentation only)
**Reviewer:** Antigravity (independent session, separate model)
**Review date:** 2026-11-30
**Verdict:** `FAIL`

Severity totals: **1 Critical, 6 Major, 5 Minor**.

---

## Index

| ID | Severity | One-line summary |
|---|---|---|
| P0.6F-IR-01 | Critical | Login-issued tokens carry no `tid`; every tenant-scoped route answers 403 for real users |
| P0.6F-IR-02 | Major | Acceptance run is not reproducible as documented (venv, DSN scheme, result counts) |
| P0.6F-IR-03 | Major | Running DB is not the canonical schema (total_area, outbox policy, missing policy) |
| P0.6F-IR-04 | Major | `test_soft_delete_refused_by_rls_policy` contradicts the canonical DDL and fails |
| P0.6F-IR-05 | Major | `list_deals` and `advance_status` have no explicit tenant predicate |
| P0.6F-IR-06 | Major | Foreign-tenant outbox test fails; WORKER policy bypass invalidates the claim |
| P0.6F-IR-07 | Major | Token `tid` is not cross-checked against the selected membership/tenant |
| P0.6F-IR-08 | Minor | "No privileged DSN in request path" test does not detect `asyncpg.connect` |
| P0.6F-IR-09 | Minor | `DATABASE_SYNC_URL` derivation does not enforce role equality when set explicitly |
| P0.6F-IR-10 | Minor | Catch-all `IntegrityError` in canonical deal create can surface 500 |
| P0.6F-IR-11 | Minor | `get_current_tenant_claim` swallows malformed `tid`; token decoded twice |
| P0.6F-IR-12 | Minor | `advance_status` carries unreachable write path / unconditional `allowed_next=[]` |

---

## P0.6F-IR-01 — Critical — login tokens lack `tid`

**Location**
- `backend/api/routes/auth.py:83-88` — `/api/v1/auth/login` payload is `{sub, email, role, exp}`; no `tid`.
- `backend/api/dependencies.py:239-258` — `require_tenant_id()` returns `403 TENANT_CONTEXT_REQUIRED` when `TenantContext.tenant_id` is `None`.
- Consumers: `backend/api/clients.py:87`, `backend/api/properties.py:86`, `backend/api/deals.py:157,276,300`, `backend/api/routes/deals_v2.py:264`.

**Evidence**
- In-process probe of the mounted `backend.main:app` with a real login token:
  - `POST /api/v1/auth/login` → `200`; decoded claims `{'sub': ..., 'email': ..., 'role': 'OWNER', 'exp': ...}` (no `tid`).
  - `GET /api/v1/clients` → `403 {"detail":{"error":{"code":"TENANT_CONTEXT_REQUIRED", ...}}}`
  - `GET /api/v1/properties` → `403` (same code)
  - `GET /api/v1/deals` → `403` (same code)
- The same probe with a hand-signed token containing `tid` returns `200`.
- The frontend uses this login token (`frontend/providers/auth-provider.tsx`, `frontend/store/auth.ts`, `frontend/generated/api.ts`).
- The acceptance suite never calls `/api/v1/auth/login`; it mints tokens with `tid` directly (`tests/integration/app/test_deal_create_canonical_api.py:119-127`, `tests/integration/f2/conftest.py:130-146`). This is why the suite is green and the product path is broken.

**Architectural impact**
RP-017 / ADR-P0.6-C-002 tenant context is fail-closed, but the only production token issuer does not populate the claim the guard requires. Every real user is denied access to clients, properties and deals. This is a functional regression introduced by the diff (before `d5e4050`, clients/properties used `tenant.organization_id` and did not require `tid`).

**Required correction**
1. Mint `tid` in every production token issuer from the authenticated user's active membership (`public.organization_members.organization_id` → `app.organizations.tenant_id`), with a deterministic rule for multi-organization users (explicit `X-Organization-ID` or per-organization token).
2. Add an end-to-end test that logs in through `/api/v1/auth/login` and calls a tenant-scoped route; do not hand-mint the token in that test.
3. Add a test that a token without `tid` is rejected (the current fail-closed behaviour is correct, but it must not be the normal path).

---

## P0.6F-IR-02 — Major — acceptance run is not reproducible as documented

**Location**
- `docs/implementation/P0.6/FINAL_REACCEPTANCE/P0_6_F_INDEPENDENT_REVIEW_BRIEF.md` §3.
- `tests/integration/database/test_deal_isolation_rls.py:28-35` (`create_async_engine(RLS_DSN)` without `_as_asyncpg`).

**Evidence (executed on this checkout, 2026-11-30)**
| Command variant | Result |
|---|---|
| `.venv/bin/python3 -m pytest tests/target tests/integration -q` (brief's interpreter) | Collection error: `ModuleNotFoundError: No module named 'boto3'` at `backend/infrastructure/storage/s3.py:131` |
| `venv/bin/python3` + `REALTOROS_RLS_DSN="postgresql://..."` (brief's scheme) | `3 failed, 145 passed, 2 skipped, 4 errors` |
| `venv/bin/python3` + `REALTOROS_RLS_DSN="postgresql+asyncpg://..."` | `6 failed, 146 passed, 2 skipped` |

The 4 errors in the second row are:
`The asyncio extension requires an async driver to be used. The loaded 'psycopg2' is not async.`
They come from `test_deal_isolation_rls.py`, which passes the raw `postgresql://` DSN to `create_async_engine` (the shared conftest normalises it; this file does not).

**Architectural impact**
The gate's central claim — "152 passed, 2 skipped in mode 2" — cannot be reproduced from the documented command. An acceptance verdict based on non-reproducible evidence is not verifiable (RP-018).

**Required correction**
- Normalise the DSN in `test_deal_isolation_rls.py` (reuse `_as_asyncpg`) or require `postgresql+asyncpg://` explicitly.
- Ensure `boto3` is installed in the documented venv, or make the S3 adapter import lazy so collection does not require optional infrastructure.
- Publish the exact interpreter, package lock and command in the acceptance report; record the observed counts.

---

## P0.6F-IR-03 — Major — running DB is not the canonical schema

**Location**
- `backend/migrations/ddl/canonical_schema_bootstrap.sql:885,910` (`total_area NUMERIC(8,2) NULL`, CHECK with DRAFT).
- `backend/migrations/ddl/canonical_schema_bootstrap.sql:2637-2652` (`tenant_read_not_deleted` FOR SELECT).
- `backend/migrations/ddl/canonical_schema_bootstrap.sql:2660-2700` (outbox policies, no WORKER branch).

**Evidence (live DB `127.0.0.1:5432/realtoros`)**
| Object | Running DB | Canonical bootstrap |
|---|---|---|
| `app.properties.total_area` | `is_nullable = NO`, no default | `NULL`, CHECK `(total_area IS NULL AND status='DRAFT') OR total_area > 0` |
| `outbox.outbox_events.tenant_isolation_hard` | `... OR current_setting('app.current_actor_type') = 'WORKER'` | `tenant_id = app.require_tenant_id()` only |
| `tenant_read_not_deleted` policies (any `app` table) | **0 rows** — policy absent everywhere | created per table as RESTRICTIVE FOR SELECT |
| `outbox.claim_batch` owner | `realtoros` | dedicated `outbox_definer` per S11.2 comment |

Consequences observed in the run: 4 `total_area` NOT NULL failures, `test_mark_failed_rejects_foreign_tenant` failing, `test_soft_delete_refused_by_rls_policy` failing.

**Architectural impact**
The RLS and soft-delete evidence was produced against a schema that differs from the approved target. Conclusions about tenant isolation and policy behaviour do not automatically transfer to the canonical state (RP-017/RP-018).

**Required correction**
- Rebuild a disposable DB from `canonical_schema_bootstrap.sql`, record a schema fingerprint (`pg_policies`, `information_schema.columns`) in the evidence, and re-run both modes.
- Do not claim acceptance on the dev DB while it diverges from the canonical bootstrap.

---

## P0.6F-IR-04 — Major — soft-delete test contradicts the canonical DDL

**Location**
- `tests/integration/database/test_repositories_and_uow.py:129-181` (`test_soft_delete_refused_by_rls_policy`).
- `backend/migrations/ddl/canonical_schema_bootstrap.sql:2637-2645`:
  `tenant_read_not_deleted` is `AS RESTRICTIVE FOR SELECT`; the comment states
  **"UPDATE/DELETE unaffected — erasure works."**
- `docs/implementation/P0.6/FINAL_REACCEPTANCE/P0_6_F_FINAL_ACCEPTANCE_CLASSIFICATION_20261130.md:48` claims the opposite semantics.

**Evidence**
- The test expects `repo.delete()` on `app.organizations` to raise `DBAPIError` with SQLSTATE `42501`.
- Executed: `Failed: DID NOT RAISE DBAPIError` — the UPDATE succeeded.
- Live catalog: `SELECT … FROM pg_policies WHERE schemaname='app' AND policyname='tenant_read_not_deleted'` returns **0 rows** — the policy the test relies on does not exist in the running database at all.
- Canonical DDL creates it `AS RESTRICTIVE FOR SELECT` (`canonical_schema_bootstrap.sql:2637-2645`). PostgreSQL applies policies per command: a `FOR SELECT` policy's `USING` is not applied to `UPDATE`. So even on the canonical schema the UPDATE would succeed and the test would still fail. The acceptance note's claim that the `USING` "is applied to the new row of an UPDATE" is incorrect.
- `test_soft_delete_and_retrieval` (privileged session) asserts the opposite outcome, so the two tests encode contradictory contracts.

**Architectural impact**
A false invariant is now encoded as a test. Either the policy or the test is wrong; the canonical DDL says the test is wrong. The acceptance classification misstates PostgreSQL RLS semantics, which undermines the credibility of the RLS classification section.

**Required correction**
- Rewrite the test to the canonical contract: soft delete succeeds; a subsequent tenant-scoped SELECT returns nothing; a cross-tenant SELECT returns nothing.
- If refusal is the intended contract, obtain an approved architectural decision to extend the policy to UPDATE — do not change the test alone.
- Correct the acceptance classification text.

---

## P0.6F-IR-05 — Major — list and status paths are not tenant-scoped in code

**Location**
- `backend/application/deal_repository.py:297-338` — `find_all()` applies only the supplied specs.
- `backend/application/deal_repository.py:84-90` — `OrganizationSpec` is added only when the caller supplies `organization_id`.
- `backend/application/deal_application_service.py:240` — `self._session.get(Deal, uuid.UUID(deal_id))` (no tenant predicate).
- `backend/api/deals.py:238-267` (`list_deals`) and `:293-330` (`advance_deal_status`).

**Evidence**
- `find_by_id()` was correctly changed to require `tenant_id` (`deal_repository.py:274-290`), but `find_all()` and `advance_status()` were not.
- With a superuser/BYPASSRLS `DATABASE_URL` (the default in `backend/config.py:24`, and the "privileged" mode 1 described by the brief), RLS is bypassed, so:
  - `GET /api/v1/deals` can list other tenants' deals (no tenant spec);
  - `PATCH /api/v1/deals/{id}/status` can load a foreign deal (currently only an existence oracle because all transitions are refused).

**Architectural impact**
RP-017 is satisfied only by RLS, not by the application layer. The brief's own question 1 ("does every object access carry `tenant_id`?") must be answered **no**.

**Required correction**
- Add an unconditional tenant spec to `find_all()` from the bound context (never from a query parameter).
- In `advance_status()`, use `find_by_id(deal_id, tenant_id)` or an explicit `tenant_id` predicate.
- Add regression tests that run with a BYPASSRLS/superuser `DATABASE_URL` and assert a foreign deal is 404 / absent.

---

## P0.6F-IR-06 — Major — foreign-tenant outbox test fails; WORKER bypass

**Location**
- `tests/integration/database/test_outbox_publisher.py:180-225` (`test_mark_failed_rejects_foreign_tenant`).
- `backend/platform/database/postgres_publisher.py:100-115` (`mark_failed` binds `'WORKER'`).
- Live `outbox.outbox_events.tenant_isolation_hard` policy includes `app.current_actor_type = 'WORKER'`.

**Evidence**
- Executed: `Failed: DID NOT RAISE OutboxEventNotVisibleError`.
- `pg_policies` shows the restrictive policy's `qual` includes
  `(tenant_id = app.try_tenant_id()) OR (current_setting('app.worker_mode', true) = 'true') OR (current_setting('app.current_actor_type', true) = 'WORKER')`.
- Because `mark_failed` binds `WORKER`, the row is visible regardless of the `tenant_id` argument; a caller-supplied wrong tenant is not rejected on this schema.
- On the canonical policy (no WORKER branch) the test would pass, but then the publisher's cross-tenant claim must be served by a dedicated definer, not by a WORKER bypass.

**Architectural impact**
The claim "the publisher never bypasses RLS; the policy decides visibility" is not true for the running schema. The test that is supposed to prove foreign-tenant refusal actually proves it can update a foreign event. The tenant guard is caller-supplied, not policy-enforced.

**Required correction**
- Reconcile the outbox policy with canonical S11.2 (dedicated `outbox_definer`, no WORKER bypass) and re-run.
- If a WORKER bypass is intentional, change the test to assert the real invariant (rowcount, row identity, tenant of the written row) and document that the tenant binding is the only guard.
- Do not claim 6/6 passed until the schema the test runs on matches the contract.

---

## P0.6F-IR-07 — Major — `tid` is not cross-checked against membership/tenant

**Location**
- `backend/api/dependencies.py:133-213` — `tenant_id` from the token is attached to `TenantContext`; the selected membership is never checked against it.
- `backend/api/clients.py:87`, `backend/api/properties.py:86` — use `require_tenant_id(tenant)` without an organization→tenant validation.
- `backend/api/routes/deals_v2.py:140-165` — deals_v2 does validate (`WHERE organization_id = :oid AND tenant_id = :tid`); the other routers do not.

**Evidence**
- A caller-controlled `X-Organization-ID` selects one of the user's memberships (role + organization). The signed `tid` selects the data tenant. No code path proves that the selected organization belongs to that tenant, except in `deals_v2`.
- A token with an arbitrary `tid` and an active membership was accepted by `GET /api/v1/clients` / `GET /api/v1/properties` (returned `200 []` under RLS), demonstrating that the claim is trusted as the tenant scope without a membership cross-check.

**Architectural impact**
Once login mints `tid` (P0.6F-IR-01), a user who belongs to two tenants can combine the role of one organization with the data of another, unless the pair is validated. This is a privilege-confusion path, not just an isolation gap.

**Required correction**
- After resolving the membership, validate that `membership.organization_id` belongs to `tenant_id` (query `app.organizations` under the claimed tenant, as deals_v2 does) and reject a mismatch (404/403).
- Apply the same rule to clients/properties, or derive `tenant_id` from the validated organization instead of trusting the token alone.

---

## P0.6F-IR-08 — Minor — "no privileged DSN" test misses the actual connection pattern

**Location**
- `tests/target/test_no_privileged_dsn_in_request_path.py:1-20` (docstring: "the request path must not open its own database connections").
- `tests/target/test_no_privileged_dsn_in_request_path.py:36-48` (forbids `postgresql://` literals, `create_async_engine(`, `create_engine(`).

**Evidence**
- `backend/api/clients.py` and `backend/api/properties.py` call `asyncpg.connect(DSN)` (e.g. `properties.py:122,147,171,208,...`); `DSN = settings.DATABASE_SYNC_URL`.
- The scan does not match `asyncpg.connect(`, so the test passes while the request path does open its own connections.
- The real guard is the `DATABASE_SYNC_URL` derivation, not the scan.

**Required correction**
Rename/scope the test to what it actually proves, or extend the scan to `asyncpg.connect(`, `psycopg2.connect(`, and `settings.DATABASE_SYNC_URL` usage in the request path.

---

## P0.6F-IR-09 — Minor — sync DSN derivation is not enforced when explicitly set

**Location**
- `backend/config.py:27-43` — `_derive_sync_dsn` only fills `DATABASE_SYNC_URL` when empty.

**Evidence**
- `.env` sets `DATABASE_SYNC_URL` explicitly (currently the same `realtoros` role, so no bypass).
- A deployment with a stale privileged value (the old default was `postgres:postgres`) would still bypass RLS; `test_sync_dsn_inherits_the_async_role` only covers the unset case.

**Required correction**
Add a startup assertion/warning when the roles of `DATABASE_URL` and `DATABASE_SYNC_URL` differ, and a test for the explicitly-set case.

---

## P0.6F-IR-10 — Minor — catch-all `IntegrityError` in canonical create

**Location**
- `backend/api/routes/deals_v2.py` `create_canonical_deal`, `except IntegrityError` block.

**Evidence**
- Any integrity error (e.g. a FK race on `property_id`) is treated as the `(tenant_id, deal_number)` race: rollback, re-read by deal number, and if no row, `raise` → 500.
- Only SQLSTATE `23505` on `uq_deals_tenant_number` should be treated as the idempotency race.

**Required correction**
Narrow the catch to the unique violation (or inspect `exc.orig.sqlstate`) and map other integrity failures to 409/422 with a domain error.

---

## P0.6F-IR-11 — Minor — silent `tid` parsing / double decode

**Location**
- `backend/api/routes/auth_mcp.py:124-155` (`get_current_tenant_claim`).
- `backend/api/dependencies.py:210-235` (dependency chain).

**Evidence**
- The function catches every decode/parse error and returns `None`; a malformed `tid` becomes a generic 403 and a misconfiguration is invisible.
- The token is decoded twice per request (`get_current_mcp_user` and `get_current_tenant_claim`), with different options.

**Required correction**
Reuse the already-decoded `MCPUser` (pass `tenant_id` through) or log a warning on a malformed/absent claim so the fail-closed path is observable.

---

## P0.6F-IR-12 — Minor — unreachable status write path

**Location**
- `backend/application/deal_application_service.py:220-268` (`advance_status`).

**Evidence**
- `APPROVED_STAGE_TRANSITIONS` is empty, so `assert_stage_transition_approved` always raises; `deal.status = DEAL_STAGE_TO_STATUS[target_stage]` and the commit are unreachable.
- If transitions are enabled later, the `session.get` is not tenant-scoped (P0.6F-IR-05) and the write path becomes a cross-tenant mutation.

**Required correction**
Remove the dead write path or add the tenant guard and a test before enabling any transition.

---

## Cross-check of the brief's §5 self-audit

| Claim | Independent result |
|---|---|
| 0 files under `backend/migrations` | Confirmed (`git diff --name-only` shows none) |
| 0 static `skip`/`xfail` added | Confirmed (only two dynamic `pytest.skip` in the privileged fixture, with reasons) |
| `BYPASSRLS`/`row_security` only in comments | Confirmed for runtime code in the diff |
| No privileged DSN literals added | Confirmed; but the request path still opens `asyncpg.connect` (P0.6F-IR-08) |
| 3 assertions removed, each replaced by a stronger one | Confirmed in `test_deployed_api_persistence.py` |
| Isolation assertions run on the NOBYPASSRLS factory | Confirmed in the app/database conftests |
| "154 / 152 passed" at 922d94b | **Not reproduced** (P0.6F-IR-02/03) |
| "6/6 mark_failed passed in both modes" | **Not reproduced** (P0.6F-IR-06) |
| Pre-existing `DATABASE_URL` superuser default flagged | Confirmed; not fixed (out of scope) |
