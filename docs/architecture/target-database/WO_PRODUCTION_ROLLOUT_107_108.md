# WO: Production rollout of 107 (audit runtime privileges) and 108 (posting idempotency)

Status: **PREPARED — NOT AUTHORIZED**. Nothing in this document may be executed on the
main database until the Owner approves the procedure and names a window.
Acceptance on `p0b_settings` is closed: 107/108 = VERIFIED.

## 1. Scope

In scope on the main database:

1. `backend/migrations/ddl/107_p0b_audit_runtime_privileges.sql` — runtime loses
   `UPDATE/DELETE/TRUNCATE` on `audit.audit_records` and its partitions; schema-specific and
   global default ACLs are verified.
2. `backend/migrations/ddl/108_posting_idempotency.sql` — `app.posting_idempotency_keys`
   with `UNIQUE (tenant_id, operation, idempotency_key)`, composite FK to
   `app.ledger_entries (ledger_entry_id, tenant_id)`, RLS + FORCE RLS.
3. `backend/scripts/init_runtime_privileges.py` matrix rows for `audit` (SELECT, INSERT) and
   the narrow `app.posting_idempotency_keys` row (SELECT, INSERT, UPDATE; DELETE revoked).
4. The application release that mounts `POST /api/v1/accounting/postings`
   (`backend/api/routes/posting.py` via `backend/api/router.py`).

Out of scope, explicitly not covered by this WO: `102`–`106` (Accounting Target WO), any DDL
in `accounting.*`, retention/cleanup jobs for the idempotency store, production data
backfill, and the legacy `backend/app/router.py` path.

## 2. Ordering constraint that decides the whole plan

108 and 107 are **not independent of the P0B chain**:

- 108's composite FK needs `uq_ledger_entries_id_tenant` — it is created by
  `098B_p0b_ledger_structural_integrity.sql`; on a database without it the FK creation
  fails, and the migration stops inside its transaction.
- `posting.py` writes `posted_by`/`ledger_entries` and relies on the runtime identity and RLS
  objects from `098`, `099`, `100`, `101`.
- `init_runtime_privileges.py` must run **after** all DDL of the chain and **before** the API
  starts (`.mlai/CONVENTIONS.md`, "Runtime privileges").

So the rollout order on the main database is fixed:

```
0. preflight (read-only)
1. backup + ACL snapshot
1a. 096 → 096g → 097  (knowledge revisions, if absent)
2. 098  (if absent)
3. 098B (if absent)
3a. p0b_resolve_preauth_drift.py  (pre-099 gate, must exit 0)
4. 099  (definer ownership)
5. 100  (identity RLS)
6. 101  (runtime ACL floor)
7. init_runtime_privileges.py  (declarations / positive set)
8. 107  (audit narrowing + verification)
9. 108  (idempotency store)
10. init_runtime_privileges.py --verify-only   (must be clean)
10a. apply_sla_scan_schedule.py --apply  (conditional: only when the ticket enables
     SLA scan; the runtime never writes this row, so it is not part of the DDL chain)
11. application release with the posting endpoint
12. post-deploy verification (§7)
```

If preflight shows that part of `096`–`101` is already applied, the corresponding step
collapses into "verify the object exists and matches the repository file"; each migration
of the chain is idempotent (`IF NOT EXISTS` / `SKIP` branches) and reports what it did.

Steps 1a and 3a are mandatory, not optional courtesy:

- `096`, `096g`, `097` carry the knowledge-revisions schema and its tenant FK; `099`
  defines functions that read it and `101` grants on it, so a fresh database must have
  them before the P0B chain.
- `p0b_resolve_preauth_drift.py` is the only permitted pre-099 body replacement
  (DECISIONS.md, 2026-12-07). `099` block 3 **STOPs** on any pre-auth function body it
  does not recognise. The rehearsal on a target clone stopped exactly here; running the
  resolver beforehand is what made the second rehearsal green.
  - exit `0` — nothing to do, or a known legacy body was replaced;
  - exit `2` — unknown drift: **abort the window**, no DDL has been executed.

## 3. Preflight — read-only, no changes

All queries run in a session with `SET default_transaction_read_only = on`, as the admin role.
They are kept in one file, because `psql -c` does **not** interpolate `:'runtime_role'` —
only `-f` does:

```bash
psql "$ADMIN" -X -q --set ON_ERROR_STOP=1 -v runtime_role="$RUNTIME_ROLE" -f preflight.sql
```

```sql
-- preflight.sql
SET default_transaction_read_only = on;

-- P1 identity: the command is aimed at the intended database, not a copy
SELECT current_database(), inet_server_addr(), inet_server_port(), version();
SELECT oid, datname FROM pg_database WHERE datname = current_database();

-- P2 chain state: which objects already exist
SELECT to_regclass('app.ledger_entries'), to_regclass('app.posting_legs'),
       to_regclass('app.posting_idempotency_keys');
SELECT conname, convalidated FROM pg_constraint
 WHERE conname IN ('uq_ledger_entries_id_tenant', 'fk_posting_legs_entry_tenant');

-- P2a knowledge revisions (step 1a): presence decides whether 096/096g/097 run
SELECT to_regclass('public.knowledge_revisions') AS knowledge_revisions;
SELECT conname, convalidated FROM pg_constraint
 WHERE conrelid = 'public.knowledge_revisions'::regclass
   AND contype IN ('f', 'u');

-- P2b SLA scan system row (step 7 grants USAGE + SELECT on it): exists? runtime already reads it?
SELECT to_regclass('automation.automation_schedules') AS automation_schedules;
SELECT has_schema_privilege(:'runtime_role', 'automation', 'USAGE') AS runtime_usage,
       has_table_privilege(:'runtime_role', c.oid, 'SELECT') AS runtime_select,
       has_table_privilege(:'runtime_role', c.oid, 'INSERT') AS runtime_insert
  FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
 WHERE n.nspname = 'automation' AND c.relname = 'automation_schedules';

-- P3 definer roles and pre-auth function owners (099/100)
SELECT rolname, rolcanlogin, rolbypassrls FROM pg_roles
 WHERE rolname LIKE '%\_definer' ORDER BY 1;
SELECT n.nspname, p.proname, pg_get_userbyid(p.proowner)
  FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
 WHERE p.proname IN ('login_tenant_status', 'login_membership');

-- P4 current audit grants: what 107 will narrow
SELECT c.relname, a.grantee::regrole, a.privilege_type
  FROM pg_class c
  JOIN pg_namespace n ON n.oid = c.relnamespace
  CROSS JOIN LATERAL aclexplode(c.relacl) a
 WHERE n.nspname = 'audit'
   AND c.relkind IN ('r','p')
   AND a.grantee = (SELECT oid FROM pg_roles WHERE rolname = :'runtime_role')
 ORDER BY 1, 3;

-- P5 default ACLs: both scopes, because a global default cannot be cancelled IN SCHEMA
SELECT COALESCE(n.nspname, '<GLOBAL>') AS scope, d.defaclobjtype,
       pg_get_userbyid(d.defaclrole) AS grantor,
       a.privilege_type
  FROM pg_default_acl d
  LEFT JOIN pg_namespace n ON n.oid = d.defaclnamespace
  CROSS JOIN LATERAL aclexplode(d.defaclacl) a
 WHERE a.grantee = (SELECT oid FROM pg_roles WHERE rolname = :'runtime_role')
 ORDER BY 1, 3, 4;

-- P6 data that would block 108's FK validation
SELECT count(*) AS orphan_legs
  FROM app.posting_legs l
 WHERE NOT EXISTS (SELECT 1 FROM app.ledger_entries e
                    WHERE e.ledger_entry_id = l.ledger_entry_id
                      AND e.tenant_id = l.tenant_id);

-- P7 who is connected: the window must have no long transactions on app/audit
SELECT pid, usename, state, xact_start, now() - xact_start AS age, left(query, 60)
  FROM pg_stat_activity
 WHERE datname = current_database() AND state <> 'idle'
 ORDER BY xact_start NULLS LAST;
```

Abort conditions (stop, report, do not start step 1):

- P1 does not match the database recorded in the change ticket.
- P6 > 0 — the composite FK in 108 would fail validation; the orphans need a separate
  decision (they cannot be fixed by this WO).
- P5 shows a **global** default ACL granting `UPDATE/DELETE/TRUNCATE` to the runtime role:
  107 would STOP by design. The repair (a global revoke) changes defaults of every schema,
  so it needs its own approval line in the ticket.
- P7 shows an open transaction older than the migrations' lock budget (§8).
- Step 3a prints `RESULT: STOP` (unknown pre-auth drift) — the window does not start.
  A known legacy body is not an abort: it is replaced by the resolver, not by `099`.
- P2a shows `knowledge_revisions` absent — not an abort, but step 1a must run first;
  skipping it makes `101` fail on a missing relation.
- P2b shows `automation.automation_schedules` absent — not an abort: step 7 derives the
  grant from the catalog and skips a missing table; the SLA scan row then stays unreachable
  until the table exists. `runtime_insert = true` before step 7 is recorded and must be
  false after it.

## 4. Backup and snapshots

Run before any DDL, on the host that holds the database, into an off-database location:

```bash
# 4.1 full logical backup (custom format, compressed)
pg_dump "$DATABASE_ADMIN_URL" --format=custom --compress=9 \
        --file="/var/backups/realtoros/pre_107_108_$(date -u +%Y%m%dT%H%MZ).dump"

# 4.2 globals: roles, memberships and default privileges are NOT in pg_dump
pg_dumpall --globals-only "$DATABASE_ADMIN_URL" \
        --file="/var/backups/realtoros/pre_107_108_globals_$(date -u +%Y%m%dT%H%MZ).sql"

# 4.3 restore proof: the dump must load into a scratch database
createdb -T template0 rollout_verify
pg_restore --dbname=rollout_verify --no-owner --exit-on-error <the .dump above>
psql rollout_verify -X -At -c "select count(*) from audit.audit_records"
dropdb rollout_verify
```

Additionally capture the ACL state 107 is about to change, so a partial rollback can be
compared against reality rather than against assumptions:

```bash
psql "$DATABASE_ADMIN_URL" -X -A -F$'\t' -c "
  SELECT c.relname, a.grantee::regrole, a.privilege_type, a.is_grantable
    FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
    CROSS JOIN LATERAL aclexplode(c.relacl) a
   WHERE n.nspname = 'audit' AND c.relkind IN ('r','p')
   ORDER BY 1,2,3" > audit_acl_before.tsv

psql "$DATABASE_ADMIN_URL" -X -A -F$'\t' -c "
  SELECT COALESCE(n.nspname,'<GLOBAL>'), d.defaclobjtype,
         pg_get_userbyid(d.defaclrole), a.privilege_type, a.grantee::regrole
    FROM pg_default_acl d LEFT JOIN pg_namespace n ON n.oid = d.defaclnamespace
    CROSS JOIN LATERAL aclexplode(d.defaclacl) a
   ORDER BY 1,3,4" > default_acl_before.tsv
```

Both `.tsv` files go into the ticket. Retention: keep the dump and both snapshots until the
change is closed and at least one full backup cycle has completed.

## 5. Execution

Every migration runs as the **admin** role, with `--single-transaction` and
`ON_ERROR_STOP`: a failing file leaves no partial state.

```bash
ADMIN="$DATABASE_ADMIN_URL"
RUNTIME_ROLE="<runtime>_rls"        # from P3/P4, never hardcoded in the repo
DDL=backend/migrations/ddl

# step 1a: knowledge revisions (skip the ones preflight proves present)
psql "$ADMIN" -q --single-transaction -v ON_ERROR_STOP=1 -v runtime_role="$RUNTIME_ROLE" -f $DDL/096_knowledge_revisions.sql
psql "$ADMIN" -q --single-transaction -v ON_ERROR_STOP=1 -v runtime_role="$RUNTIME_ROLE" -f $DDL/096_knowledge_revisions_runtime_grants.sql
psql "$ADMIN" -q --single-transaction -v ON_ERROR_STOP=1 -v runtime_role="$RUNTIME_ROLE" -f $DDL/097_knowledge_revisions_tenant_fk.sql

# steps 2–6: P0B chain (skip the ones preflight proves present)
psql "$ADMIN" -q --single-transaction -v ON_ERROR_STOP=1 -v runtime_role="$RUNTIME_ROLE" -f $DDL/098_p0b_ledger_integrity_and_preauth_ddl.sql
psql "$ADMIN" -q --single-transaction -v ON_ERROR_STOP=1 -v runtime_role="$RUNTIME_ROLE" -f $DDL/098B_p0b_ledger_structural_integrity.sql

# step 3a: pre-099 drift gate — dry run first, then apply known-only replacement
# `RESULT: STOP` (exit 2) means unknown drift: abort the window, no DDL was issued
PYTHONPATH=$PWD/backend:$PWD python -m backend.scripts.p0b_resolve_preauth_drift --dsn "$ADMIN"
PYTHONPATH=$PWD/backend:$PWD python -m backend.scripts.p0b_resolve_preauth_drift --dsn "$ADMIN" --apply

psql "$ADMIN" -q --single-transaction -v ON_ERROR_STOP=1 -v runtime_role="$RUNTIME_ROLE" -f $DDL/099_p0b_definer_ownership.sql
psql "$ADMIN" -q --single-transaction -v ON_ERROR_STOP=1 -v runtime_role="$RUNTIME_ROLE" -f $DDL/100_p0b_identity_rls.sql
psql "$ADMIN" -q --single-transaction -v ON_ERROR_STOP=1 -v runtime_role="$RUNTIME_ROLE" -f $DDL/101_p0b_runtime_acl.sql

# step 7: positive matrix (declarations), idempotent
PYTHONPATH=$PWD/backend:$PWD python -m backend.scripts.init_runtime_privileges \
        --admin-dsn "$ADMIN" --runtime-role "$RUNTIME_ROLE" --json

# step 8: audit narrowing (REVOKE only) — expect one NOTICE line
psql "$ADMIN" -q --single-transaction -v ON_ERROR_STOP=1 -v runtime_role="$RUNTIME_ROLE" \
        -f $DDL/107_p0b_audit_runtime_privileges.sql

# step 9: idempotency store
psql "$ADMIN" -q --single-transaction -v ON_ERROR_STOP=1 -f $DDL/108_posting_idempotency.sql

# step 10: verification only, no changes
PYTHONPATH=$PWD/backend:$PWD python -m backend.scripts.init_runtime_privileges \
        --admin-dsn "$ADMIN" --runtime-role "$RUNTIME_ROLE" --verify-only --json
```

Expected output per step:

- 099/100: `SKIP` or `CREATE`/`ALTER` notices describing exactly what changed.
- 107: `NOTICE: 107 OK: N audit relation(s) checked, role … holds no
  UPDATE/DELETE/TRUNCATE; schema-specific and global default ACLs clean`.
  A `107 STOP:` line aborts the file — record it verbatim and go to §6.
- 108: `CREATE TABLE` / `CREATE INDEX`; re-running prints notices only.
- step 10: `missing_after: []`, `unexpected_after: []`, `changed: false`, `ok: true`.
- step 7 also adds the SLA scan read path: `USAGE` on schema `automation` and `SELECT` on
  `automation.automation_schedules` only (Owner decision 2026-12-07). `INSERT/UPDATE/DELETE`
  there stay revoked — the canonical row is created and flipped by
  `python -m backend.scripts.apply_sla_scan_schedule --dsn "$ADMIN" --apply`, step 10a, run
  after the grants are final and before the release, and only when the ticket enables SLA
  scan (`--apply` is a write, it is not part of the DDL chain and not implied by 107/108).

Ordering of step 11 (application) and the DDL: the DDL commits before the new release
starts, never the other way round — the endpoint writes to a table that must already exist,
and the runtime role must already hold its grants.

## 6. Rollback

Decide the rollback point per step; the DDL chain and the release roll back together.

| Fails at | Action | Data consequence |
| --- | --- | --- |
| steps 2–6 | Fix the reported object, re-run the same file; nothing else was committed | none |
| step 1a (`096/096g/097`) | Each file is its own transaction: fix and re-run that file only; 097's FK is added `NOT VALID` then validated | none; the knowledge table stays |
| step 3a (`RESULT: STOP`, exit 2) | Abort the window — unknown pre-auth drift, no DDL was issued | none |
| step 3a after `--apply` | Replacement is inside one transaction; on failure it rolls back by itself. A committed replacement is not auto-reverted: restore the captured previous body if the contract proves wrong | none |
| step 7 | Re-run after fixing the grant error; script is idempotent | none |
| step 8 (`107 STOP`) | File already rolled back; repair the named default ACL, then re-run | none |
| step 9 | File already rolled back; the store is absent, endpoint must not be released | none |
| step 10a (`apply_sla_scan_schedule --apply`) | Delete the one row it created, by its canonical key `schedule_key = 'sla_overdue_scan'`, on the same admin path (admin DSN / admin role as the executor; the executor has no delete mode, so this is one named `DELETE`, never a range). Verify afterwards that no such row exists and that no other schedule was removed | none; the scanner simply has no schedule, the runtime path only reads |
| step 11/12 after release | Stop the release first, then `108_posting_idempotency_rollback.sql` | Ledger entries and legs stay; retries can duplicate postings |
| after real traffic used the endpoint | Do **not** run the 108 rollback; roll back code only, keep the store | store keeps rows, endpoint offline |

Manual rollback files (never part of the deploy chain):

```bash
psql "$ADMIN" -q --single-transaction -v ON_ERROR_STOP=1 \
     -f $DDL/108_posting_idempotency_rollback.sql          # prints the key count it drops
psql "$ADMIN" -q --single-transaction -v ON_ERROR_STOP=1 -v runtime_role="$RUNTIME_ROLE" \
     -f $DDL/107_p0b_audit_runtime_privileges_rollback.sql  # restores UPDATE/DELETE grants
```

Step 10a rollback — only when that conditional step ran, and only by the canonical key:

```bash
# count before, so the DELETE is bounded and the other rows are provably untouched
psql "$ADMIN" -X -A -t -c \
  "SELECT count(*) FROM automation.automation_schedules"
psql "$ADMIN" -q --single-transaction -v ON_ERROR_STOP=1 -c \
  "DELETE FROM automation.automation_schedules WHERE schedule_key = 'sla_overdue_scan'"  # expect DELETE 1
# verify: 0 rows for the key, and the total is exactly one lower than the count before
psql "$ADMIN" -X -A -t -c \
  "SELECT count(*) FROM automation.automation_schedules WHERE schedule_key = 'sla_overdue_scan'"  # expect 0
python -m backend.scripts.apply_sla_scan_schedule --dsn "$ADMIN"  # dry-run: exists=false
```

The dry-run reporting `exists=false` is the expected reading after a 10a rollback; its exit
code is `1` by design when the desired row is absent (`admin_action_required`), so it is not a
failure. Never delete by tenant, date range, `LIKE` or any other predicate: the table holds
other schedules that this window never created, and removing them is outside this WO.

Point of no return: the moment the posting endpoint serves production traffic. After that,
removing the idempotency store trades a duplicate-posting risk against schema cleanliness —
108's rollback header states this and it must be repeated in the ticket.

## 7. Post-deploy verification

```bash
# 7.1 ACL truth, not intent: parent and every partition
psql "$ADMIN" -X -A -F$'\t' -c "
  SELECT c.relname,
         (SELECT string_agg(a.privilege_type, ',' ORDER BY a.privilege_type)
            FROM aclexplode(c.relacl) a
           WHERE a.grantee = (SELECT oid FROM pg_roles WHERE rolname = '$RUNTIME_ROLE'))
    FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
   WHERE n.nspname = 'audit' AND c.relkind IN ('r','p') ORDER BY 1"
# expect: INSERT,SELECT for every row, no UPDATE/DELETE/TRUNCATE

# 7.2 default ACLs, both scopes
psql "$ADMIN" -X -A -F$'\t' -c "
  SELECT COALESCE(n.nspname,'<GLOBAL>'), d.defaclobjtype,
         pg_get_userbyid(d.defaclrole),
         (SELECT string_agg(a.privilege_type, ',' ORDER BY a.privilege_type)
            FROM aclexplode(d.defaclacl) a
           WHERE a.grantee = (SELECT oid FROM pg_roles WHERE rolname = '$RUNTIME_ROLE'))
    FROM pg_default_acl d LEFT JOIN pg_namespace n ON n.oid = d.defaclnamespace
   ORDER BY 1,3"
# expect audit/r -> INSERT,SELECT; no global row for the runtime role

# 7.3 the runtime privilege matrix, as the runtime role
PYTHONPATH=$PWD/backend:$PWD python -m backend.scripts.run_automation_check \
        --dsn "$RUNTIME_DSN"          # expect RESULT: OK

# 7.4 negative: runtime cannot rewrite audit, the idempotency store or the schedule row
psql "$RUNTIME_DSN" -X -c "UPDATE audit.audit_records SET action = action WHERE false"
psql "$RUNTIME_DSN" -X -c "DELETE FROM app.posting_idempotency_keys WHERE false"
psql "$RUNTIME_DSN" -X -c "UPDATE automation.automation_schedules SET is_active = is_active WHERE false"
# expect: ERROR 42501 insufficient_privilege for all three

# 7.5 endpoint smoke: one request, then the same request again
curl -sS -o /tmp/p1.json -D /tmp/p1.h -X POST "$BASE/api/v1/accounting/postings" \
     -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
     -H "Idempotency-Key: smoke-rollout-0001" \
     -d '{"deal_id":"…","description":"rollout smoke","legs":[
           {"account_number":"51","debit_amount":"100.00","credit_amount":0},
           {"account_number":"62","debit_amount":0,"credit_amount":"100.00"}]}'
curl -sS -o /tmp/p2.json -D /tmp/p2.h -X POST "$BASE/api/v1/accounting/postings" \
     -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
     -H "Idempotency-Key: smoke-rollout-0001" -d '<same body>'
# expect: first 201, second 200 with Idempotent-Replayed: true and the same body id

# 7.6 exactly one posting for that key
psql "$ADMIN" -X -c "
  SELECT k.idempotency_key, k.state, k.response_status, count(DISTINCT e.ledger_entry_id)
    FROM app.posting_idempotency_keys k
    LEFT JOIN app.ledger_entries e ON e.ledger_entry_id = k.ledger_entry_id
   WHERE k.idempotency_key = 'smoke-rollout-0001' GROUP BY 1,2,3"
```

Exit criteria: 7.1–7.4 match the expected lines, 7.5 gives `201` then `200`, 7.6 gives one
row with `state = COMPLETED` and one entry. Any mismatch: stop the release, keep the store,
report before deciding on rollback.

## 8. Risks and mitigation

| Risk | Mitigation |
| --- | --- |
| Lock on `audit.audit_records` while 107 runs | 107 only edits ACLs of existing relations — `ACCESS EXCLUSIVE` for milliseconds; run in a low-traffic window, confirm P7 is clear |
| 108 FK validation scans `posting_legs` | Table is append-only and small at rollout; `ACCESS EXCLUSIVE` held for the scan. If it grows, pre-check with P6 and plan a `NOT VALID` + `VALIDATE` split as a separate decision |
| Runtime role missing after step 7 | Step 10 fails closed (`missing_after` non-empty); release must not start |
| Old release keeps running during the window | `.env`/pooler do not pick up grants until reconnect; restart the app after step 10, not before |
| Duplicate postings after a partial rollback | The 108 rollback removes dedup; record the consequence in the ticket before running it |
| `p0b_settings` used for smoke by mistake | Preflight P1 checks database identity; smoke runs against the production database in the window only |

## 9. Approvals and authorization

Owner approval of this WO is a window grant with **four mandatory conditions**. All four must
be stated explicitly in the approval; a missing or vague item means **NOT AUTHORIZED** — the
window does not open, no step of §5 runs.

1. **Target database** — the exact database name and `host:port`. Preflight P1 must confirm
   the same pair before any DDL.
2. **Start** — date and time with an explicit time zone (for example
   `2026-12-12 02:00 MSK (UTC+3)`).
3. **Duration** — the window length and its resulting end time.
4. **Backup and rollback** — a verified backup (§4: dump type, timestamp, size, location, and
   the scratch-database restore proof) and confirmed readiness of the §6 rollback path for
   every step the window will execute.

Additional approvals, each separate from the window grant:

- A global default-ACL repair, only if preflight P5 shows one.
- Step 10a (`apply_sla_scan_schedule.py --apply`), only when a separate SLA scan ticket exists
  **and** the window approval explicitly enables it. Without that line the window runs
  `096`–`108` + verify-only and leaves the schedule row absent.
- The application release that mounts `POST /api/v1/accounting/postings`.

Not covered: `102`–`106`, retention jobs, any change to `.mlai/CONVENTIONS.md` rules.

Until the window grant with all four conditions exists: no migration, no GRANT/REVOKE, no
release, no commit and no push. The acceptance database `p0b_settings` and its `posting_*`
tenants stay untouched.

### 9.1 Window grant (filled 2026-12-07, delegated by Owner)

The Owner delegated the choice of all four parameters to the agent ("целевую БД знаешь ты
сам, время и длительность выбери сам, pg_dump — норм, rollback подтверждаю, инструмент
выбери сам"). The values below are the resulting grant; they are recorded here so a clone of
this branch sees an explicit window, not a reminder to ask.

| # | Condition | Value |
|---|-----------|-------|
| 1 | Target database | `[hidden: stored credential]` at `127.0.0.1:5432` (PostgreSQL 18.6, the traffic-bearing database: 4149 tenants, 57 ledger entries; its clone `rollout_rehearsal_1207` passed the rehearsal) |
| 2 | Start | `2026-12-07 13:30 UTC` |
| 3 | Duration / end | 30 min, end `2026-12-07 14:00 UTC`; steps that do not fit stop and are re-tiered, never extended silently |
| 4 | Backup | `pg_dump -Fc --compress=9` at `2026-12-07T13:10:10Z`, 2 143 512 bytes, `/vercel/sandbox/backups/<db>/<db>-20261207T131010Z.dump`, sha256 `4a9bb3d3b52bec4e21c3…`; globals `…globals.sql` (2 645 bytes, 10 roles). Dump verified readable (`pg_restore -l`: 1480 TOC entries, 103 data tables including `tenants`, `ledger_entries`, `posting_legs`, `knowledge_revisions`, `automation_schedules`). Scratch-restore proof **PROVEN 2026-12-07T14:04Z**: `rollout_verify_1207` was absent, created, restored with `pg_restore --no-owner --no-privileges --exit-on-error` (exit 0), matched the source on every counter (6 schemas, 103 tables, 4149 tenants, 57 ledger entries, 1329 constraints) and was dropped again; no other database was written. |
| 4b | Pre-window rollback point (the one the applied chain rolls back to) | File `/tmp/p0b_rollout_1207/pre_window_20261207T140922Z.dump`; 2 164 805 bytes; mtime `2026-12-07 14:09:22.75Z`; sha256 `7318745597acd8d86acbd7ab3678b57c6099a0f95d914e35735befd5a54486c0`. `pg_dump -Fc` ran chained with `&&` and the whole command returned exit 0, so the dump itself exited 0. Header identity: `pg_restore -l` parses it (1469 TOC entries) and the archive header records the target `dbname` and creation time `2026-12-07 14:09:22`. Content identity **VERIFIED 2026-12-07T14:58Z**: restored with `pg_restore --no-owner --no-privileges --exit-on-error` into `rollout_verify_1207` (absent before, exit 0) and compared to the target: 10 schemas, 103 tables (target 104: only `app.posting_idempotency_keys`, created by 108, is extra), 4149 tenants, 57 ledger entries, 0 posting legs — identical; pre-chain markers absent in the dump and present in the target: composite FK on `app.posting_legs` 62→63, `uq_ledger_entries…` 0→1, policies on `organization_members` 0→2. Globals: **no separate globals dump was taken for the 14:09:22Z dump**; `…-20261207T131010Z.globals.sql` (2 645 bytes, 10 roles) is a valid pre-chain globals snapshot because no role was created, dropped or altered between 13:10 and now — the cluster's 10 non-builtin roles are exactly the same set, so rollback restores that file's roles and needs no `DROP ROLE` for the chain. Open: the verification database `rollout_verify_1207` still exists — its `DROP DATABASE` waited for approval and was not confirmed, so it must be dropped as soon as that approval is given. |
| 4c | Rollback | `pg_restore` of the dump above into the same database (full restore, chosen tool) for DDL rollback; `098B_…_rollback.sql` for the 098B objects; step 10a rolled back by `DELETE … WHERE schedule_key = 'sla_overdue_scan'` on the admin path (key from `backend/services/automation/system_schedules.py:92`; expect `DELETE 1`, verify the row is gone, touch no other schedule) |
| 4d | Scratch cleanup — **DONE 2026-12-07T15:47Z** | The open item in row 4b is closed: `DROP DATABASE rollout_verify_1207` was approved by the Owner and executed as the single authorised operation after `pg_stat_activity` showed 0 connections (none terminated). Before the drop the database matched the pre-chain restore copy (103 relations, no `app.posting_idempotency_keys`, no `uq_ledger*` index, 4149 tenants, 57 `ledger_entries`). After it: that name is absent, non-template databases 26 → 25, `rollout_rehearsal_1207` and `rollout_rehearsal_1207b` untouched, target database unchanged (4149 tenants, 57 ledger entries, `posting_idempotency_keys` and `uq_ledger*` present). Evidence: `ev-p0b-scratch-drop-20261207` (PASS) in `docs/project_memory/VERIFICATION_EVIDENCE.json`. This row changes no release status. |

Step 10a is **not** enabled by this grant: it needs its own SLA scan ticket and an explicit
line in the window. The window therefore runs `098B → resolver → 099 → 100 → 101 →
init_runtime_privileges → 107 → 108` (with `096`–`098` collapsing into verify-only, see §3).

Status: **APPLIED AND VERIFIED — 2026-12-07T14:32:03Z** in the re-tiered window `14:30–15:00 UTC`.
The chain ran strictly in the authorised order `098B → p0b_resolve_preauth_drift.py --apply → 099 → 100 → 101 →
init_runtime_privileges.py → 107 → 108`, then `init_runtime_privileges.py` again after 108 and `--verify-only`
(`missing=[]`). Every step returned OK. Both pre-auth drifts were on the known allowlist and were replaced
under their definer owners; there was no unknown drift, no `--force` and no STOP. Data was not touched:
4149 tenants, 57 ledger entries without legs, 0 posting legs, 0 schedule rows. Evidence
`ev-p0b-rollout-applied-20261207`; runtime checks under `NOBYPASSRLS` `ev-p0b-runtime-checks-target-20261207`
(privilege matrix matches the design, every negative write refused with `42501`). The earlier 13:30–14:00 UTC
window expired unused while the scratch restore was pending; that proof now exists (row 4) and the Owner
authorised this replacement window explicitly.

Rollback for what was applied: `pg_restore` of the row-4 dump into the same database restores the pre-chain
state (proven restorable on `rollout_verify_1207`); `098B_…_rollback.sql` drops only the 098B FK/objects if a
narrow rollback is preferred. Nothing here needs step 10a undone, because 10a was not executed.

Step 10a remains **not executed**: it needs its own SLA scan ticket and an explicit line in a window.
Scope note: on this target `automation.automation_schedules` currently holds 0 rows, so step 10a would insert
the single `sla_overdue_scan` row rather than find it; until then `run_automation_check` reports
`sla_scan_schedule` as `error` by design, and that check is read-only.
