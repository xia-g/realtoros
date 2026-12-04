# P0 — Runtime identity & tenant isolation (evidence)

Date: 2026-12-02. Scope: development database only. No production access, no
deployment, no migration created, no commit or push.

## 1. Runtime identity

The application connects with the dedicated role (verified at startup by
`backend/database.py:assert_runtime_identity`, which now refuses to boot when the
runtime user is privileged):

```
current_user = realtoros_rls
session_user = realtoros_rls
rolsuper     = false
rolbypassrls = false
current_setting('role') = none (no SET ROLE)
```

`DATABASE_URL` (runtime) and `DATABASE_ADMIN_URL` (maintenance) are separate.
The runtime password lives only in the untracked `.env`; production must supply
it from the Vault. `backend/config.py` no longer has a superuser fallback: with
no env file the runtime DSN is built with an empty password and fails closed.

## 2. Correction applied

`P0_RUNTIME_IDENTITY.sql` (this directory) is the canonical, idempotent script.
Applied with the admin DSN and the runtime role passed as a psql variable.

- Audit: `UPDATE/DELETE/TRUNCATE` revoked on `audit.audit_records` **and every
  partition**; default privileges revoked. Runtime write grants on schema
  `audit`: 0.
- `app.compliance_audits` and `app.agent_tool_calls`: `tenant_id uuid NOT NULL`,
  `ENABLE` + `FORCE ROW LEVEL SECURITY`, policy
  `tenant_id = app.require_tenant_id()` on the parent and on each partition
  (12 policies total).
- `accounting.execution_budget_reservation`: created by DDL with PK
  `(scope, event_id)`; runtime role gets `SELECT/INSERT` only. The orchestrator
  no longer runs `CREATE TABLE` — it raises a deployment error if the table is
  missing.
- `app.login_membership(uuid)`: narrow `SECURITY DEFINER` function so login can
  resolve the user's active membership and tenant before any RLS context
  exists. `REVOKE ALL FROM PUBLIC`, `GRANT EXECUTE` to the runtime role.

## 3. RLS coverage (measured on the live catalog)

- Tables/partitions carrying `tenant_id`: 88.
- With `ENABLE` + `FORCE ROW LEVEL SECURITY`: 86.
- Exceptions, reported and deliberately unchanged: `public.tenants` and
  `public.tenant_configurations`. They are read during authentication/resolution
  before a tenant context exists; adding RLS there needs a pre-auth design and
  was not part of this correction.

## 4. Isolation tests (application engine)

Run against `backend.database.engine`, i.e. the same code path the API uses,
with the runtime role — 17/17:

```
PASS runtime role is NOSUPERUSER
PASS runtime role is NOBYPASSRLS
PASS session_user equals current_user
PASS no SET ROLE in effect
PASS tenant A sees only tenant A clients
PASS tenant A cannot update tenant B rows (0)
PASS tenant A cannot delete tenant B rows (0)
PASS tenant A cannot insert rows for tenant B (RLS WITH CHECK)
PASS missing tenant context returns no rows (clients=0, organizations=0)
PASS pool reuse does not leak tenant context ([3, 1, 3])
PASS compliance_audits: tenant B cannot see tenant A rows
PASS agent_tool_calls: tenant B cannot see tenant A rows
PASS audit UPDATE is denied
PASS audit DELETE is denied
PASS budget table exists and is least-privilege
```

## 5. HTTP end-to-end (running app on the runtime role)

Startup log: `runtime_identity current_user=realtoros_rls session_user=realtoros_rls rolsuper=False rolbypassrls=False`.

```
PASS app starts on the runtime role (200)
PASS login returns a token (200)
PASS GET /clients returns 200
PASS authenticated tenant sees its own clients (api=3 db=3)
PASS second tenant gets 200
PASS second tenant sees only its clients (api=1 db=1)
PASS client sets do not intersect (0)
PASS no token is rejected (403)
```

## 6. Remaining work

- `public.tenants` / `public.tenant_configurations` RLS design (pre-auth read).
- Accounting HTTP routes have no table grants for the runtime role; they must
  stay inactive until the approved target schema is implemented.
- `wi-p2-target-db` traceability entry and the P0 work item.
