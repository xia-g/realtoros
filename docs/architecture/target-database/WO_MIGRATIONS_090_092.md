# Work order — applying DDL patches 090 → 091 → 092 to the dev database

Status: **PREPARED, NOT APPLIED.** No statement from these three files has been
executed against the dev database by this work order. Applying them needs a
separate Owner confirmation naming the migration.

Date: 2026-12-02. Scope: `backend/migrations/ddl/090_outbox_definer_role.sql`,
`091_outbox_definer_failure_path.sql`, `092_partition_maintenance_log_v2.sql`.
Out of scope: `093` (already applied on dev — the settings registry exists),
`canonical_schema_bootstrap.sql` (frozen), every other schema object.

## 1. Registry — what "applied" means here

There is no migration ledger table. The supported install path
(`backend/migrations/README`) is the frozen bootstrap followed by the numbered
patches, applied with `psql -v ON_ERROR_STOP=1 -f`, in numeric order. Applied
state is therefore read from the catalog, not from a version row.

| Patch | Effect | Idempotent | Re-runnable by |
|---|---|---|---|
| 090 | role `outbox_definer` (NOLOGIN NOINHERIT BYPASSRLS) + ownership of the outbox definer functions | yes (guarded `DO` block) | role with CREATEROLE |
| 091 | `outbox.mark_failed(...)`; 5-argument `outbox.mark_published`; drops the 4-argument overload | yes (catalog guards) | role with CREATEROLE |
| 092 | `outbox.partition_maintenance_log`: adds `target_schema`/`executed_at`/`executed_by`, `action` widened to VARCHAR(32), `row_count` nullable | yes (catalog guards) | schema owner |

Preconditions checked before any apply:

1. Cluster is the dev cluster the run targets (`127.0.0.1:5432`, PG 18.6), not a
   shared environment.
2. `outbox_definer` exists as NOLOGIN NOINHERIT BYPASSRLS (090 and 091 both
   re-state it; the role already exists on dev, so both are no-ops for it).
3. `outbox.outbox_events` carries FORCE RLS and the RESTRICTIVE
   `tenant_isolation_hard` policy — the reason the definer must bypass RLS.
4. No caller of the 4-argument `mark_published` is left in the repository
   (grep of `backend/`), otherwise 091 would break it.
5. `outbox.partition_maintenance_log` matches the bootstrap shape (see the probe
   below), otherwise 092 is not the right patch.

## 2. Measured state on dev before the apply (2026-12-02)

Read from `pg_proc`, `pg_class` and `information_schema.columns`:

- `outbox.claim_batch`, `outbox.mark_published`, `outbox.fn_ensure_partitions`,
  `outbox.fn_retire_partition`, `outbox.fn_retire_old_partitions` are all owned
  by the bootstrap superuser, not by `outbox_definer`.
- `outbox.mark_failed` does not exist.
- `outbox.mark_published` has 4 arguments
  (`uuid, timestamptz, text, text`) — the pre-091 signature.
- `outbox.partition_maintenance_log` has `action VARCHAR(16) NOT NULL`,
  `row_count bigint NOT NULL`, `performed_at`, `performed_by`, and **no**
  `target_schema`, `executed_at`, `executed_by`.

So dev is at "bootstrap only" for the outbox slice: none of 090/091/092 has been
applied. This is the single cause of the eight `tests/integration/database`
failures classified as schema drift (missing `outbox.mark_failed`, retire
functions writing `target_schema`).

## 3. Order and transaction shape

Apply in numeric order, each file in its own transaction, `ON_ERROR_STOP=1`:

```bash
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -1 -f backend/migrations/ddl/090_outbox_definer_role.sql
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -1 -f backend/migrations/ddl/091_outbox_definer_failure_path.sql
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -1 -f backend/migrations/ddl/092_partition_maintenance_log_v2.sql
```

090 must precede 091: 091 grants `EXECUTE` on `mark_failed` to a role 090 (and
its own `DO` block) provisions. 092 is independent of both and can be applied
last without interaction.

`-1` wraps each file so a mid-file failure leaves no half-applied object.

## 4. Post-apply verification (read-only)

1. `pg_proc` shows `outbox.mark_failed` and a 5-argument `outbox.mark_published`,
   and no 4-argument `mark_published` remains.
2. Every `outbox.*` function that the publisher calls is owned by
   `outbox_definer`; ownership is `proowner = 'outbox_definer'::regrole`.
3. Only `EXECUTE` on the three definer functions is granted to the runtime role
   (091 lines 156–158); no table privilege and no schema privilege on
   `public.tenants` is added to it. `outbox_definer` itself gets `USAGE` on
   schema `outbox`, `SELECT/UPDATE` on `outbox_events` and `INSERT` on
   `outbox_dead_letter` (091 lines 30–32).
4. `outbox.partition_maintenance_log`: `action` is `VARCHAR(32)`, `row_count` is
   nullable, `target_schema`/`executed_at`/`executed_by` exist.
5. The eight database tests that were classified as drift turn green; if any
   stays red, stop and report — do not add grants to force it.

## 5. Rollback

Reverse order, and only these objects:

- 092: re-tighten `action` to `VARCHAR(16)`, restore `row_count NOT NULL`, drop
  the three added columns — safe only if no retire row was written since apply.
- 091: drop `outbox.mark_failed`, restore the 4-argument `mark_published`.
- 090: leave the role in place (it is harmless while it owns nothing).

The rollback is written out here, not run: nothing has been applied.

## 6. What this work order explicitly does NOT do

- No DDL is applied by preparing it.
- It does not change `canonical_schema_bootstrap.sql`; the canonical file stays
  frozen even though it references `target_schema` in the retire function.
- It does not touch `audit.audit_records` grants or the immutability test — that
  is a separate change (see the P0-C1 evidence).
