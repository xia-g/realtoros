# WI-2 — Runtime privilege initialization (`<app>_rls`)

Owner decision **DEC-BLK-SETTINGS-GRANTS** (Option 2, approved 2026-12-02): runtime
privileges are initialised by a separate idempotent script, never by a GRANT inside
migration 093. This closes blocker `blk-settings-grants`.

## Contract

`backend/scripts/init_runtime_privileges.py` derives the desired state from the
catalog and applies it. It never prints a DSN or a password.

| Surface | Grant | Justification |
|---|---|---|
| schemas `public, app, audit, outbox, analytics` | `USAGE` | every runtime query resolves objects there |
| all tables/partitions in those schemas | `SELECT, INSERT, UPDATE, DELETE` | the API read/write surface |
| `public.tenants` | `SELECT` | tenant lifecycle is admin-only (P0B) |
| `public.system_settings` | `SELECT, INSERT, UPDATE` | read feeds `get_effective_settings`; `PUT /platform/settings` runs on the runtime role and is admin-gated in the API; DELETE stays admin-only (093 seed is INSERT-only) |
| `public.tenant_configurations` | `SELECT, INSERT, UPDATE` | per-tenant overrides; DELETE/TRUNCATE revoked (P0B) |
| `app.knowledge_revisions` | `SELECT, INSERT` | append-only revisions (096 contract) |
| every table | `TRUNCATE, REFERENCES, TRIGGER` revoked | not part of the runtime surface |
| sequences | `USAGE, SELECT` | defaults used by INSERT |
| functions in the five schemas | `EXECUTE` | includes the pre-auth `app.login_tenant_status` / `app.login_membership` path |
| future objects created by the initialising role | same matrix via `ALTER DEFAULT PRIVILEGES` | a new narrow table must revoke the extras in its own migration |

## Placement (decided here)

The initialisation is a **deploy step**, not a migration and not part of
`run_automation_check --apply`:

1. apply DDL `090`…`097`;
2. `python -m backend.scripts.init_runtime_privileges --admin-dsn "$DATABASE_ADMIN_URL" --runtime-role <app>_rls`;
3. start the API;
4. `python -m backend.scripts.run_automation_check --dsn "$DATABASE_URL"` must report
   `[ ok] privileges`.

`run_automation_check.py` only verifies (read-only, 15 checks, `has_*_privilege` for
`current_user`), so it runs on the runtime DSN without admin rights. A missing grant
is a named failure that lists the object, the privilege and the repair command; a
`PermissionError` while loading settings is reported as a `settings` step error
instead of falling back to registry defaults.

## Acceptance evidence (2026-12-04)

Database `p0_final` (built from `canonical_schema_bootstrap.sql` + `090`…`097`),
runtime role `<app>_rls`:

```
run 1 (apply):   missing before: 2   revoked: 3   changed: True    RESULT: OK
run 2 (apply):   missing_before: 0   revoked: 0   changed: false   RESULT: OK
verify (runtime DSN, current_user): RESULT: OK
ACL after apply: system_settings SELECT,INSERT,UPDATE
                 tenant_configurations SELECT,INSERT,UPDATE
                 tenants SELECT
                 app.knowledge_revisions SELECT,INSERT
```

Named failure, demonstrated by `REVOKE INSERT ON public.system_settings`:

```
automation check — mode=dry-run
  [  error] privileges: {"role": "<app>_rls", "missing": ["public.system_settings:INSERT"], "hint": "python -m backend.scripts.init_runtime_privileges ..."}
RESULT: FAILED ['privileges']
```

After re-running the initialiser (`missing before: 1`, `RESULT: OK`):

```
  [     ok] privileges: {"checked": 15}
  [     ok] settings: {"retention.outbox_partition_months": 12, ...}
  [     ok] schema / partitions / dedup
  [blocked] retire: DEF-P06F-OUTBOX-MAINT-001 (unchanged, out of scope)
RESULT: OK
```

Fail-closed HTTP path: `backend/tests/unit/core/test_settings_privilege_fail_closed.py`
(2 passed) asserts `get_effective_settings` raises `PermissionError` and caches nothing.

## Not verified in this package

* A brand-new `createdb` run of steps 1–4 was not executed in this session (the
  database was already built in the previous package); `p0_final` is that build.
* Mode 2 was exercised through `load_effective_settings_sync` — the same loader the
  route calls — over the runtime DSN, not through an HTTP round trip.
