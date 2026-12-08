# Work Order: P0B Reconciliation — .env target database

**Status: CANCELLED 2026-12-08 — superseded by `RUNBOOK_FRESH_DB.md`.** Owner decision:
no historical clients, dev-only database, no reconciliation — the target was rebuilt from
the canonical schema. This document is kept for history and must not be executed.
This is authorization to *prepare* the work order only. DDL, GRANT/REVOKE, any password
change, application release, step 10a and Git operations each need their own explicit
approval, naming the exact scope. None of them is granted here.

Owner decisions this WO rests on (2026-12-08):

- The database named in `.env` (`DATABASE_URL`/`DATABASE_ADMIN_URL`, `127.0.0.1:5432`) is
  the **only TARGET** for this stage.
- `p0b_settings` is an **acceptance environment** and must never be used as a substitute
  target because tests happen to pass there.
- `rollout_verify2_1207` is a **restore copy** kept as evidence of a pre-window dump.
- `blk-target-db-state-lost-20261207` stays **OPEN** until every criterion in §9 passes.

## 0. Authorization gate — four mandatory values

The window cannot open until all four are supplied and recorded:

| # | Value | Why |
|---|---|---|
| 1 | Exact target DB name and `host:port` | A second instance on the same host answers on 5432 when it is up (§1.3) |
| 2 | Start date and time **with time zone** | The window is a bounded, announced change |
| 3 | Duration and computed end time | Rollback must fit inside the window |
| 4 | Fresh backup file + verified rollback readiness | §3 proves restorability before any change |

Missing any one of them → status stays NOT AUTHORIZED.

## 1. Target identity

### 1.1 The target

| Property | Value (read-only probe, 2026-12-08T12:05Z) |
|---|---|
| Cluster `system_identifier` | `7713679479422419709` |
| `data_directory` | `/vercel/sandbox/.mini/services/*/data` (managed PostgreSQL service) |
| Database OID | `16387` |
| Data | 4149 tenants, 57 `app.ledger_entries`, 110 user tables, 26 MB |
| Runtime role | `<runtime>_rls` from `DATABASE_URL` (LOGIN, NOINHERIT, NOBYPASSRLS) |

### 1.2 Environment hazard: two clusters on one host

Until 2026-12-08 the machine also carried a stale Debian cluster at
`/var/lib/*/18/main` with `system_identifier` `7706691567124338189` (666 tenants,
22 ledger entries, no 096–108 objects). It is reachable only through the unix socket,
so `psql` without `-h` silently reads **that** cluster, while the application — and any
DSN using `localhost`/`127.0.0.1` — reads the managed one. Every contradictory figure
recorded on 2026-12-08T11:56Z (`666 tenants`, `13 missing privileges`, `no login_*
functions`, `no tenant-root RLS`, `runtime password rejected`) came from this mistake.

Rules for the window:

- Every command uses the DSN, never a bare `psql` on the socket.
- Before step 1, record `data_directory` and `system_identifier` of the connection and
  compare with §1.1; a mismatch stops the window.
- The stale cluster must not be started during the window. Long term it should be
  removed or prevented from binding 5432 (separate decision, §11).

### 1.3 Verified baseline (all read-only, 2026-12-08)

| Check | Result |
|---|---|
| 096/096g/097: `public.knowledge_revisions`, tenant FK, append-only grants | present (`UPDATE`/`DELETE` not granted to runtime) |
| 098/098B: ledger integrity, `app.fn_verify_ledger_complete()` | present |
| 099/100: definer ownership, identity RLS | 11 definer-owned functions; `public.tenants` and `public.tenant_configurations` `rls=true force=true pol=1` |
| 101 + 107 + 108 | `init_runtime_privileges --verify-only` → `RESULT: OK`; audit `UPDATE`/`DELETE` not granted; `app.posting_idempotency_keys` and `uq_ledger*` present |
| Runtime identity | DSN authenticates, `is_superuser=off`, `rolbypassrls=false`, no memberships, 0 owned objects |
| Pre-auth contract | `app.login_tenant_status` → `text`; `app.login_membership` → `TABLE(tenant_id, organization_id, role_code)`; both `SECURITY DEFINER`, definer-owned, `search_path=pg_catalog, pg_temp` |
| `run_automation_check --dsn <runtime>` | privileges ok (46), settings ok, schema ok, partitions ok, dedup ok; **retire blocked** (`DEF-P06F-OUTBOX-MAINT-001`); **sla_scan_schedule error** (no row, six `AUTOMATION_*` flags off — step 10a not authorized); reconciler skipped (`S3_BUCKET` empty). Overall `RESULT: FAILED ['sla_scan_schedule']` — the expected pre-10a state |
| Scheduler rows | 0 |
| Extra roles | `p0c2_scratch_rls` (LOGIN), superseded `<runtime>_tenant_status_definer` |
| Scratch databases | 9 of 25 are `p0b*` copies |
| RLS coverage | 84 of 98 tables in `public/app/audit/outbox`; 83 forced. Without RLS: `app.document_class_schemas`, `app.document_requirements`, `outbox.aggregate_sequences`, `outbox.event_dedup`, `outbox.partition_maintenance_log`, `public.companies`, `public.obligations`, `public.projection_store`, `public.system_settings`, `public.user_credentials`, `public.user_mfa_devices`, `public.user_recovery_tokens`, `public.user_sessions`, `public.users` |

Consequence: **step 3 and step 4 are verification steps on this target.** They apply
nothing unless a pre-check in §5/§6 actually finds an object or grant missing. A WO that
blindly re-runs the chain would be wrong: 099 replaces a function body only on known
drift and stops on unknown drift, and 101 re-widens the ACL that `init_runtime_privileges`
and 107 then narrow again.

## 2. Common variables

```bash
ADMIN="$DATABASE_ADMIN_URL"          # superuser DSN of the TARGET
RUNTIME_DSN="$DATABASE_URL"          # NOBYPASSRLS runtime DSN
RUNTIME_ROLE="$(psql "$RUNTIME_DSN" -Atc 'select current_user')"
DDL=backend/migrations/ddl
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
WORK="/tmp/p0b_reconcile_$STAMP"; mkdir -p "$WORK"
```

## 3. Step 1 — fresh backup and rollback proof

```bash
# 3.1 identity of the connection (must match §1.1)
psql "$ADMIN" -Atc "select current_setting('data_directory'), current_database(),
                           (select oid from pg_database where datname=current_database()),
                           (select system_identifier from pg_control_system())"

# 3.2 schema+data dump and cluster globals
pg_dump -Fc -d "$ADMIN" -f "$WORK/pre_window_$STAMP.dump";  echo "rc=$?"
pg_dumpall --globals-only -d "$ADMIN" -f "$WORK/globals_$STAMP.sql"; echo "rc=$?"
sha256sum "$WORK/pre_window_$STAMP.dump" "$WORK/globals_$STAMP.sql" \
  | tee "$WORK/backup.sha256"

# 3.3 restorability proof in a scratch database (never over an existing one)
PSQL_SCRATCH="${ADMIN%/*}/rollout_verify_$STAMP"    # same host/user, scratch database
psql "$ADMIN" -Atc "select 1 from pg_database where datname='rollout_verify_$STAMP'"   # expect empty
createdb -h 127.0.0.1 -U <owner> "rollout_verify_$STAMP"
pg_restore --no-owner --no-privileges --exit-on-error -d "$PSQL_SCRATCH" \
           "$WORK/pre_window_$STAMP.dump"; echo "rc=$?"

# 3.4 compare with the source
psql "$ADMIN"          -Atc "select (select count(*) from public.tenants),
                                    (select count(*) from app.ledger_entries),
                                    (select count(*) from information_schema.tables
                                      where table_schema not in ('pg_catalog','information_schema'))"
psql "$PSQL_SCRATCH"   -Atc "<same query>"        # must be identical
pg_restore -l "$WORK/pre_window_$STAMP.dump" | grep -c '^[0-9].*TABLE DATA'   # record the count

# 3.5 drop the scratch DB only after the connection count is 0
psql "$ADMIN" -Atc "select count(*) from pg_stat_activity where datname='rollout_verify_$STAMP'"  # expect 0
dropdb -h 127.0.0.1 -U <owner> "rollout_verify_$STAMP"
```

Stop conditions: any non-zero `pg_dump`/`pg_restore`, a scratch name that already exists,
counts that differ, or active connections on the scratch DB. A backup that was never
restored is not a rollback point.

## 4. Step 2 — roles and runtime credentials

```bash
# 4.1 role matrix
psql "$ADMIN" -Atc "select rolname, rolsuper, rolinherit, rolcanlogin, rolbypassrls, rolconnlimit
                      from pg_roles where rolname !~ '^pg_' order by 1"
# expect: <runtime>_rls LOGIN/t/f/f; *_definer NOLOGIN/t/f; tenant_status + outbox BYPASSRLS

# 4.2 no memberships for the runtime role, and it owns nothing
psql "$ADMIN" -Atc "select m.rolname from pg_auth_members am
                      join pg_roles r on r.oid=am.member join pg_roles m on m.oid=am.roleid
                     where r.rolname='$RUNTIME_ROLE'"          # expect 0 rows
psql "$ADMIN" -Atc "select count(*) from pg_class where relowner=(select oid from pg_roles
                     where rolname='$RUNTIME_ROLE')"           # expect 0

# 4.3 the runtime DSN really authenticates and is not privileged
psql "$RUNTIME_DSN" -Atc "select current_user, current_setting('is_superuser'), current_database()"

# 4.4 definer ownership of the pre-auth functions
psql "$ADMIN" -Atc "select n.nspname||'.'||p.proname, pg_get_userbyid(p.proowner), p.prosecdef,
                           coalesce(array_to_string(p.proconfig,','),'-')
                      from pg_proc p join pg_namespace n on n.oid=p.pronamespace
                     where n.nspname='app' and p.proname in
                       ('login_tenant_status','login_membership','current_tenant_id','require_tenant_id')"
```

A password change is **not** part of this step unless the authorization names it as a
separate item with its own rotation and rollback procedure. If §4.3 fails while §1.3
recorded it passing, treat it as drift and stop.

## 5. Step 3 — migrations 096–108, with a state check before every step

Order (fixed, identical to `WO_PRODUCTION_ROLLOUT_107_108.md` §2):

`096 → 096g → 097 → 098 → 098B → [drift resolver] → 099 → 100 → 101 →
init_runtime_privileges --apply → 107 → 108 → init_runtime_privileges --verify-only`

Before each file, run its presence check; `present` means **skip** and record why:

```bash
psql "$ADMIN" -Atc "select to_regclass('public.knowledge_revisions')"     # 096/097
psql "$ADMIN" -Atc "select to_regprocedure('app.fn_verify_ledger_complete()')"  # 098B
psql "$ADMIN" -Atc "select 1 from pg_proc p join pg_roles r on r.oid=p.proowner
                     where p.proname='login_tenant_status' and r.rolname like '%\_definer'"  # 099
psql "$ADMIN" -Atc "select count(*) from pg_policy where polrelid='public.tenants'::regclass"   # 100
psql "$ADMIN" -Atc "select to_regclass('app.posting_idempotency_keys')"   # 108
```

Apply command shape (only for a step whose check says `absent`):

```bash
psql "$ADMIN" -q --single-transaction -v ON_ERROR_STOP=1 -v runtime_role="$RUNTIME_ROLE" -f $DDL/<file>.sql
```

Special rules:

- The pre-099 drift gate must be run twice — dry-run first: `RESULT: STOP` (exit 2) means
  unknown drift, abort the window with no DDL issued; only a known fingerprint may be
  replaced with `--apply`.
- 098B has a rollback header; 107 and 108 ship `*_rollback.sql`. A step without a tested
  rollback path is not executed in this window.
- 101 widens the runtime ACL and is immediately narrowed by `init_runtime_privileges`
  and 107; running 101 alone leaves the target in a wider state — never stop between them.

## 6. Step 4 — GRANT/REVOKE per the approved matrix

```bash
# 6.1 positive matrix (declarations; includes automation:USAGE and
#     automation.automation_schedules:SELECT via EXTRA_SCHEMA_USAGE / EXTRA_TABLE_PRIVS)
PYTHONPATH=$PWD/backend:$PWD python -m backend.scripts.init_runtime_privileges \
        --admin-dsn "$ADMIN" --runtime-role "$RUNTIME_ROLE" --json

# 6.2 audit narrowing (REVOKE only)
psql "$ADMIN" -q --single-transaction -v ON_ERROR_STOP=1 -v runtime_role="$RUNTIME_ROLE" \
        -f $DDL/107_p0b_audit_runtime_privileges.sql

# 6.3 idempotency store, only if §5 skipped 108
psql "$ADMIN" -q --single-transaction -v ON_ERROR_STOP=1 -f $DDL/108_posting_idempotency.sql

# 6.4 verification only
PYTHONPATH=$PWD/backend:$PWD python -m backend.scripts.init_runtime_privileges \
        --admin-dsn "$ADMIN" --runtime-role "$RUNTIME_ROLE" --verify-only --json
# expect: RESULT: OK

# 6.5 ACL truth, not intent
psql "$ADMIN" -X -A -F$'\t' -c "
  SELECT c.relname,
         (SELECT string_agg(a.privilege_type, ',' ORDER BY a.privilege_type)
            FROM aclexplode(c.relacl) a
           WHERE a.grantee=(SELECT oid FROM pg_roles WHERE rolname='$RUNTIME_ROLE'))
    FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
   WHERE n.nspname='audit' AND c.relkind IN ('r','p') ORDER BY 1"
# expect INSERT,SELECT only, no UPDATE/DELETE/TRUNCATE
```

`init_runtime_privileges.py` is **not** modified by this WO: `automation:USAGE` and
`automation.automation_schedules:SELECT` are already declared (lines 108 and 113) and
applied by the script; only the GRANT run is missing.

## 7. Step 5 — runtime NOBYPASSRLS verification

```bash
# 7.1 identity
psql "$RUNTIME_DSN" -Atc "select current_user, current_setting('is_superuser'),
                                 (select rolbypassrls from pg_roles where rolname=current_user)"

# 7.2 forbidden writes must fail with 42501
psql "$RUNTIME_DSN" -X -c "UPDATE audit.audit_records SET action=action WHERE false"
psql "$RUNTIME_DSN" -X -c "DELETE FROM audit.audit_records WHERE false"
psql "$RUNTIME_DSN" -X -c "UPDATE public.knowledge_revisions SET body=body WHERE false"
psql "$RUNTIME_DSN" -X -c "DELETE FROM app.posting_idempotency_keys WHERE false"
psql "$RUNTIME_DSN" -X -c "UPDATE automation.automation_schedules SET is_active=is_active WHERE false"

# 7.3 tenant isolation: a session bound to tenant A must not read tenant B
psql "$RUNTIME_DSN" -X -c "select set_config('app.tenant_id','<A>',false)" -c "<tenant query>"
```

All five §7.2 statements must return `42501`; a success is a hard stop.

## 8. Step 6 — HTTP acceptance

```bash
# 8.1 run the API under the runtime DSN (NOBYPASSRLS), not the admin DSN
cd frontend && NEXT_PUBLIC_API_URL= npx next start -p 3000   # or the API process of record
PYTHONPATH=$PWD/backend:$PWD DATABASE_URL="$RUNTIME_DSN" \
  .venv/bin/python -m uvicorn backend.main:app --host 127.0.0.1 --port 8090
```

Acceptance items (all must pass; any failure stops the window):

1. Startup under the runtime role: `is_superuser=off`, `rolbypassrls=false`; startup calls
   `sla_scan.verify()` (read-only) and tolerates **0** schedule rows — step 10a is not part
   of this WO and the missing row is the expected state.
2. Codified suite (the equivalent of the ad-hoc "19-check round" of 2026-12-07, which is not
   a repository artifact):
   ```bash
   .venv/bin/python -m pytest tests/integration/app \
     tests/integration/database/test_audit_runtime_privileges.py \
     tests/integration/f2/test_login_tenant_mint.py -q
   ```
   Baseline: 104 passed.
3. Posting round-trip: one `POST /api/v1/accounting/postings` writes `ledger_entries` +
   `posting_legs` in one UoW; the same `Idempotency-Key` retried returns `200` with
   `Idempotent-Replayed: true` and no second posting; exactly one row in
   `app.posting_idempotency_keys` for that key.
4. Errors: every failure path returns RFC 7807 only.
5. Scheduler negative: no `INSERT`/`UPDATE` on `automation.automation_schedules` from the
   runtime role during the run (`42501`).
6. Browser scenario (per `.mlai/DECISIONS.md`): goto `/login/` → submit → fill → submit →
   assert a seeded row → goto `/clients/`; a fresh profile on `/clients/` lands on `/login/`.
7. Read-back: evidence recorded through `pm_*` and read back; all
   `docs/project_memory/*.json` valid.

## 9. Step 7 — closing the blocker

`blk-target-db-state-lost-20261207` may be resolved **only** when all of the following are
recorded against the same cluster identity from §1.1:

1. §3 backup and rollback proof PASS, with file name, size, sha256 and restore RC.
2. §4 role matrix and runtime credentials PASS (no password change unless separately authorized).
3. §5 every migration either verified present or applied with its state check quoted.
4. §6 `--verify-only` → `RESULT: OK`, and the audit ACL truth table recorded.
5. §7 all forbidden-write probes return `42501`.
6. §8 acceptance items 1–7 PASS, with the suite counts and the posting/idempotency proof.
7. Owner confirmation of the window result.

The residual items in §11 stay open as their own work; none of them may be bundled into
this closure.

## 10. Failure and rollback

- Any step fails → stop; do not improvise a fix inside the window.
- Known-drift violation, unexpected `42501`, or an object that appears without being
  listed here → abort and record the diff; nothing further runs.
- Rollback uses §3's dump: drop and recreate the target database from
  `pre_window_$STAMP.dump` plus `globals_$STAMP.sql` (roles and their passwords live in
  globals), then re-run §1.3's read-only baseline to prove the old state is back.
- Point of no return: the moment the posting endpoint serves real traffic. After that,
  dropping `app.posting_idempotency_keys` trades a duplicate-posting risk against schema
  cleanliness (108's rollback header says the same).

## 11. Out of scope — separate authorizations

| Item | State |
|---|---|
| Step 10a `apply_sla_scan_schedule --apply` | Not authorized; creates exactly one row `schedule_key='sla_overdue_scan'` |
| `DEF-P06F-OUTBOX-MAINT-001` (`fn_retire_partition*` vs canonical DDL) | Owner decision A/B pending |
| Cleanup of `p0c2_scratch_rls` and the superseded `<runtime>_tenant_status_definer` | Needs DROP ROLE approval |
| Dropping the 9 `p0b*` scratch databases | Needs DROP DATABASE approval per name |
| Retiring or firewalling the stale Debian cluster (§1.2) | Needs a decision; it must simply stay down meanwhile |
| RLS assessment for `public.users`, `public.user_sessions`, `public.user_credentials` (runtime has `SELECT`, no RLS) | Assessment only; no change authorized |
| 57 `ledger_entries` without legs | Diagnostic; never repaired automatically |
| Application release, production acceptance | Not authorized |
| Commit and push | Not authorized |

## 12. Evidence to record

One evidence entry per executed step, each with the command, the exit code and the
observed numbers, plus the §1.1 identity tuple. The 2026-12-08 entries
`ev-p0b-target-runtime-config-20261208` (superseded, wrong instance) and
`ev-p0b-target-recheck-tcp-20261208` (corrective baseline) remain in the record: they are
what a later reader needs to avoid the same two-cluster mistake.
