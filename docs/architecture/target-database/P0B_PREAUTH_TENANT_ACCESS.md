# P0-b — Pre-auth tenant access (design pack, final for review)

Date: 2026-12-02. Status: **approved in direction, SQL not applied.** Owner decisions
Q-9…Q-13 recorded below. This pack replaces the draft of the previous review; the only
changes against it are D-6 (separate technical role instead of `ALTER ROLE admin BYPASSRLS`),
the grants justification for `tenant_configurations`, and the explicit separation of the
per-request status check as its own work item (P0-c).

Scope: `public.tenants`, `public.tenant_configurations`, one new function, one new role.
"Identity plane" tables (`users`, `user_credentials`, `user_sessions`, `user_mfa_devices`,
`user_recovery_tokens`, `organization_members`, `companies`, `obligations`,
`system_settings`) are **not** covered here — they are P0-b2 and remain open.

## 1. Evidence (live dev database, 2026-12-02)

```
runtime role:  <runtime>_rls  rolsuper=f rolbypassrls=f rolcreatedb=f rolcreaterole=f
RLS в public:  0 из 11 таблиц
grants runtime: tenants               DELETE,INSERT,SELECT,UPDATE
               tenant_configurations  DELETE,INSERT,SELECT,UPDATE
as <runtime>_rls, tenant A bound:  SELECT count(*) FROM public.tenants            → 2947
as <runtime>_rls, no context:      SELECT count(*) FROM public.tenant_configurations → 1
app.login_membership(uuid):  SECURITY DEFINER, proacl = {} (no PUBLIC execute)
app.bind_session / *_tenant_id():  proacl contains =X (PUBLIC execute)
app.require_tenant_id():  returns NULL when app.current_tenant_id is unset;
                            app.try_tenant_id(): always NULL-safe (unset or malformed)
rows: public.tenants = 2947 (all ACTIVE), public.tenant_configurations = 1
existing definer precedent: role outbox_definer (NOLOGIN, NOINHERIT, BYPASSRLS, no grants yet)
```

Code paths:
- `backend/api/routes/auth.py:45-78` — password check, then `app.login_membership`; tenant
  status is never read.
- `backend/config.py:78` — `ACCESS_TOKEN_EXPIRE_MINUTES = 1440` (24 h), which is why a
  login-time check alone cannot revoke access on suspension (see P0-c).
- `backend/core/settings/store.py:70` reads and `:231-236` writes `tenant_configurations`
  with `tenant_id` from the caller's context.
- No runtime code reads `public.tenants` at all today.

## 2. Threat model and trust boundaries

Assets: tenant `name`, `tenant_type`, `owner_user_id`, and **`status`** — an authorization
attribute (suspended/archived tenants must not operate); `subscription_tier`, `settings`,
`quota_limits` of `tenant_configurations`.

| Boundary | Crossing | Control today |
|---|---|---|
| anonymous → `POST /auth/login` | email + password | password + membership; **no tenant status check** |
| application code (bug, injection) → DB | SQL as `<runtime>_rls` | RLS; **absent on both tables** |
| tenant A session ↔ tenant B data | `tenant_id` | `app.require_tenant_id()` in 163 policies on `app.*` |

STRIDE: S — `tid` forgery blocked by membership cross-check; T — open (runtime can
`UPDATE public.tenants`, i.e. change any tenant's status/name/owner); I — open (2947 tenant
names, all tenant settings); R — no audit trail on tenant lifecycle changes (see §7);
E — none (NOBYPASSRLS); D — `DELETE public.tenants` reachable.

## 3. Findings

| ID | Severity | Finding | Evidence |
|---|---|---|---|
| F-1 | High (integrity), Medium (confidentiality) | `public.tenants` without RLS, full DML for runtime | 2947 rows visible with a tenant bound |
| F-2 | High | `public.tenant_configurations` without RLS, readable with no context | 1 row visible at `try_tenant_id() = NULL` |
| F-3 | Critical (separate item P0-b2) | 0/11 `public` tables have RLS, including `users`, `user_credentials` (`password_hash`), `user_sessions`; runtime holds DML on all | `relrowsecurity` |
| F-4 | High | login does not check `tenants.status`; with TTL 24 h a suspension does not revoke access | `backend/api/routes/auth.py:45-78`, `backend/config.py:78` |
| F-5 | Medium | `bind_session` and three `*_tenant_id()` functions are EXECUTE to PUBLIC; `bind_session` accepts any `p_tenant_id` | `proacl` |
| F-6 | Low | `login_membership` keeps `public, app` in `search_path` (mitigated: runtime has USAGE only, no CREATE) | `nspacl` |

Release blocking: F-1, F-2 (integrity of the tenant root), F-4 (authorization bypass of
tenant lifecycle). F-3 blocks production data with a separate package. F-5 is not blocking
but ships in the same grant set.

## 4. Decisions

**D-1.** Pre-auth reads exactly one fact from `public.tenants`: `status`. No name, no
branding; domains are an installation-level setting (`backend/core/settings/registry.py:283`)
and there is no host→tenant mapping in the product.

**D-2.** One narrow SECURITY DEFINER function, `app.login_tenant_status(p_tenant_id uuid)
→ text`: NULL when the tenant does not exist, otherwise the status. STABLE, pinned
`search_path`, fully qualified table, owned by the technical role, EXECUTE only to runtime.
Called strictly after password verification and membership resolution; the caller treats
NULL and every status other than `ACTIVE` identically (Q-9: only `ACTIVE`).

**D-3.** No definer function for `public.tenant_configurations`. It has no pre-auth reader;
the control is RLS keyed on `tenant_id = app.require_tenant_id()`, the same predicate as the
163 existing `app.*` policies. This is the one deviation from the earlier "functions for both
tables" step and it is deliberate: a reader nobody calls is surface without a use.

**D-4.** `public.tenants`: RLS enabled and forced, a single `SELECT` policy for the runtime
role limiting it to the row whose `tenant_id` equals the bound tenant (Q-10); INSERT, UPDATE,
DELETE, TRUNCATE revoked.

**D-5.** Session/token model unchanged in this package; per-request status enforcement is
P0-c (Q-11), a separate work item with its own approval.

**D-6 (revised per Owner).** No `BYPASSRLS` on the admin role. A dedicated technical role
`<runtime>_tenant_status_definer` is created with NOLOGIN, NOINHERIT, NOSUPERUSER,
NOCREATEDB, NOCREATEROLE, NOREPLICATION, CONNECTION LIMIT 0, BYPASSRLS, `USAGE` on schema
`public` and `SELECT` on `public.tenants` only. It owns only the functions explicitly
allowed (today: one) and is not a member of any role; the runtime is not a member of it.
BYPASSRLS exists solely so that a definer function owned by it can read `public.tenants`
under FORCE RLS without granting that attribute to any role that handles user input.

**D-7 (provisioning boundary, Q-12).** Creating a tenant, changing `status`, `name`,
`tenant_type`, `owner_user_id`, or deleting a tenant is an administrative operation only.
The runtime role holds no such privilege after this package; seeds run under the admin DSN
(`backend/scripts/seed_dev.py:24`). Any future provisioning API must live in an
admin-scoped router, write through the admin connection, and emit an audit record
(§7). The runtime never creates, deletes or mutates tenant lifecycle.

## 5. Grants matrix after the package

| Object | Runtime role | Definer role | Admin role |
|---|---|---|---|
| `public.tenants` | SELECT (own row via RLS) | SELECT (BYPASSRLS, for the function) | full |
| `public.tenant_configurations` | SELECT, INSERT, UPDATE (own tenant via RLS) | — | full |
| `app.login_tenant_status(uuid)` | EXECUTE | owner | owner privileges |
| `public.tenants` lifecycle | none | none | full |
| role attributes | NOBYPASSRLS, NOSUPERUSER | BYPASSRLS, NOLOGIN, NOINHERIT | unchanged |

Why INSERT/UPDATE on `tenant_configurations` are kept: `backend/core/settings/store.py:231-236`
writes tenant overrides with `INSERT ... ON CONFLICT (tenant_id) DO UPDATE SET
settings = tc.settings || EXCLUDED.settings, updated_at = clock_timestamp()`. Under RLS the
conflicting row must be visible to `UPDATE` (the `USING` clause) and the new row must satisfy
`WITH CHECK`; both hold for the caller's own tenant. `DELETE` is not needed by any path and
is revoked. Optional tightening, not applied by default: column-level grants
(`GRANT INSERT (tenant_id, settings)`, `GRANT UPDATE (settings, updated_at)`) so the runtime
cannot touch `subscription_tier` or `quota_limits`; it is kept out of the default SQL only
because it changes the failure mode of a future write path from "works" to "permission
denied", and that must be reviewed together with the settings API.

## 6. Deliverables and order

1. `P0B_PREAUTH_TENANT_ACCESS.sql` — DDL above, idempotent, with post-apply verification.
   **Not applied under this approval.**
2. `backend/api/routes/auth.py` — call `app.login_tenant_status` after membership resolution;
   on NULL or status not in `{ACTIVE}` return 401 `Invalid email or password` (no tenant
   oracle). One extra query on the login path only.
3. `tests/integration/database/test_preauth_tenant_access.py` — the negative set (§8),
   `rls`-marked, red before the DDL and green after.
4. `tests/integration/database/conftest.py:132` — **prerequisite**: the shared
   `seeded_tenants_and_users` fixture inserts `public.tenants` under the runtime DSN
   (`REALTOROS_RLS_DSN`). Once RLS and the revoke land, that insert fails and every
   `rls`-marked test using the fixture breaks. Seeding must move to
   `privileged_session_factory` (which skips, never fails, without an admin DSN). This is a
   test-harness change, no production code.
5. HTTP-level red test for a suspended tenant, in the style of
   `tests/integration/f2/test_login_tenant_mint.py` (real app, `DATABASE_URL`):
   seed a tenant with `status = 'SUSPENDED'`, `POST /api/v1/auth/login` → 401; ACTIVE → 200
   with `tid` in the token.

Order: 4 → 2 → 1 (apply, dev only) → 3, 5 green.

## 7. Residual risks and open points

- Tenant lifecycle changes have no audit record today. F-1's integrity fix removes the
  runtime path but does not add accountability; an audit entry for admin provisioning is a
  separate item.
- A suspension is enforced at login immediately, and between logins only by token expiry
  (24 h) until P0-c lands.
- `app.bind_session` still takes any `p_tenant_id`; the GUC is set by application code, so
  an injection inside the app can bind another tenant. RLS is the backstop, not the fix.
- `backend/tests/legacy_archive/*` and `tests/target/*` seed tenants through their own
  connections; they run under the admin DSN and are unaffected, but must be re-checked when
  the DDL is applied (step 4 verification run covers only `tests/integration`).

## 8. Negative tests (must be red before the DDL)

| # | Scenario | Expected after |
|---|---|---|
| 1 | tenant A bound → `SELECT * FROM public.tenants` | exactly 1 row (A); before: 2947 |
| 2 | no context → `SELECT * FROM public.tenants` | 0 rows |
| 3 | no context → `SELECT * FROM public.tenant_configurations` | 0 rows; before: 1 |
| 4 | A bound → `SELECT ... WHERE tenant_id = B` on both tables | 0 rows |
| 5 | A bound → `UPDATE tenant_configurations ... WHERE tenant_id = B` | 0 rows |
| 6 | A bound → `INSERT tenant_configurations` with `tenant_id = B` | `42501` |
| 7 | `INSERT`/`UPDATE`/`DELETE` on `public.tenants` as runtime | `42501` |
| 8 | `app.login_tenant_status(unknown uuid)` | NULL |
| 9 | `app.login_tenant_status` for a SUSPENDED tenant | `'SUSPENDED'` |
| 10 | `proacl` of the function | no `=X`; runtime has EXECUTE; owner = definer role |
| 11 | definer role attributes and grants | BYPASSRLS, NOLOGIN, NOINHERIT, not superuser, only SELECT on `tenants`; runtime not a member |
| 12 | guard: set of SECURITY DEFINER functions in `app`/`public` | equals the allow-list (catches drift) |

## 9. Acceptance gates before this is called done

- Post-apply verification block in the SQL returns `ok = t` for all nine checks.
- Tests 1–12 green under `REALTOROS_RLS_DSN`; they were executed and failed before the DDL.
- `tests/integration` (`rls` subset) green after the fixture change; no test weakened.
- Login of an ACTIVE user still returns 200 with `tid` (existing
  `tests/integration/f2/test_login_tenant_mint.py` stays green).
- No change to the 55 dirty files, commit `3e3046e` remains the checkpoint, nothing pushed.
