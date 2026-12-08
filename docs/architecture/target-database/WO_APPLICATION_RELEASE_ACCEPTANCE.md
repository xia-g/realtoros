# Work Order: Application Release Acceptance

**Status: EXECUTED on the `.env` dev target, 2026-12-08 — PASS.** The owner approved the
application release acceptance together with the soft-delete fix; §4 was run against the
fresh database (canonical bootstrap + DDL `090`–`109`) under the runtime role. Evidence
`ev-app-release-acceptance-20261208`. Production rollout of the same order is still a
separate decision — see §7. Step 10a (`apply_sla_scan_schedule --apply`) remains outside
this approval and needs its own ticket.

## 0. Result of the executed acceptance (2026-12-08)

Fresh target: rebuilt from `canonical_schema_bootstrap.sql` + DDL `090`–`109`,
`init_runtime_privileges` after `108`, alembic stamped `001_canonical_schema_baseline`,
partitions created, demo agency + random data (22 tenants, 63 clients). The previous
4149-tenant database was dumped and dropped earlier the same day.

| §4 check | Result |
|---|---|
| 4.1 startup under runtime identity | PASS — `rolsuper=False`, `rolbypassrls=False`; `/health`, `/health/ready` 200; `automation.automation_schedules` 0 rows tolerated |
| 4.2 HTTP round | PASS — login, clients, properties, deals, dashboard, openapi 200; no token → 403 |
| 4.3 posting + idempotency | PASS — `201`, replay with the same `Idempotency-Key` returned the same `ledger_entry_id`, `idempotent-original-status: 201` |
| 4.4 RFC 7807 on new endpoints | PASS — posting answers `application/problem+json` (400 no key, 404 unknown posting) |
| 4.5 scheduler negative | PASS — runtime INSERT into `automation.automation_schedules` refused with 42501 |
| 4.6 suites | PASS — app + P0B 109 passed, frontend `vitest` 44 passed, `tsc` clean |

Known gap outside the §4 scope: older endpoints (clients 404) still answer
`application/json` with `detail` instead of RFC 7807.

## 0a. Superseded gate note (2026-12-08T12:20Z)

`blk-target-db-state-lost-20261207` was about the lost 4149-tenant database; the owner
replaced that target with a fresh build instead of reconciling it, so the note below is
history only.

**Target identity** — verified read-only over TCP
(`ev-p0b-target-recheck-tcp-20261208`):

| Property | Value |
|---|---|
| Cluster `system_identifier` | `7713679479422419709` |
| Instance | managed PostgreSQL service, `data_directory` `/vercel/sandbox/.mini/services/*/data` |
| Connection used by `.env` | `DATABASE_URL` / `DATABASE_ADMIN_URL` over TCP `127.0.0.1:5432` |
| Database OID | `16387` |
| Counters | 4149 tenants, 57 `app.ledger_entries`, 110 user tables, 26 MB |
| Chain objects | 096–108 applied; `app.posting_idempotency_keys`, `uq_ledger*`, `login_*` definer functions present; 0 rows in `automation.automation_schedules` |
| Runtime role | NOBYPASSRLS, authenticates with the `.env` DSN |

**Superseded source — do not repeat it.** A stale Debian cluster on the same host
(`data_directory` `/var/lib/*/18/main`, `system_identifier` `7706691567124338189`,
666 tenants / 22 `ledger_entries`, no 096–108 objects) is reachable only through the unix
socket `/var/run/*ql`; it is currently down (`ev-cluster-inventory-20261208`). A `psql`
without `-h` reads that cluster, and every figure of the previous 2026-12-07T22:20Z gate —
`666 tenants`, `22 ledger_entries`, `no login_* definer functions`, `no posting_idempotency_keys`,
`443 tenants` in "a different database" — came from it. Those readings are superseded by
`ev-p0b-target-runtime-config-20261208` and must not be used to re-point or re-scope this WO.

Before the acceptance window, re-verify `data_directory`, `system_identifier`, the OID and
the counters above over the DSN; a mismatch means the window does not open.

The pre-window dump `/tmp/p0b_rollout_1207/pre_window_20261207T140922Z.dump` is intact
(2 164 805 bytes, sha256
`7318745597acd8d86acbd7ab3678b57c6099a0f95d914e35735befd5a54486c0`, 103 `TABLE DATA`) and
remains the rollback point of the DDL window.

## 1. Scope

Acceptance of the new application release — a controlled restart of the backend under the
NOBYPASSRLS runtime role with the new code mounted, followed by the acceptance suite.
This is step 11 of `WO_PRODUCTION_ROLLOUT_107_108.md`, executed after the DDL chain
098B→…→108 is already APPLIED AND VERIFIED on the target database.

Out of scope (stays unauthorized, separate decisions):

- step 10a — creating the `sla_overdue_scan` row in `automation.automation_schedules`;
- any DDL, GRANT, or migration (the chain is applied and frozen);
- git commit and push;
- production acceptance of business flows beyond the checks in §4.

## 2. Preconditions (each must hold immediately before the window)

1. Target database unchanged since the chain: identity check by counters
   (4149 tenants, 57 ledger entries, `app.posting_idempotency_keys` and `uq_ledger*`
   present, 0 rows in `automation.automation_schedules`).
2. `init_runtime_privileges --verify-only` → `missing=[]`.
3. Backup: fresh `pg_dump -Fc` of the target taken before the restart, with SHA-256
   recorded; restore proof pattern of `ev-p0b-restore-proof-20261207` reused if the owner
   requires a re-verification of this dump.
4. Release contents fixed: the exact git tree/HEAD to deploy named in the window ticket
   (working tree currently carries uncommitted release code — commit/push is a separate
   authorization; the release deploys a named tree, not "current state").
   **Pinned content tree as of 2026-12-07T22:15Z** (working state, no commit):
   `26c8092bd72adb6a5b9a1c3152d042dccb5a4b3c` = `HEAD e89e8a1` + 72 changed paths;
   subtrees `backend 974fe67214b7496c4157ea26fe5e38802c68118d`,
   `frontend a49aa2bb63087513e4701644cdeaf1b41e74de9f`,
   `config f0c324f0330151e67df0bfde2b9ef79f5e2f0de9`, `db be3078534bdfdb32e18cac92d7c082c8747690d2`.
   A tree object is not reachable from a ref and does not survive `git gc` forever; durable
   pinning requires a commit, which needs its own authorization. Until then the tree SHA
   above is the accepted reference and any drift makes it invalid.
5. MCP suite status re-checked: it is an OPEN blocker of the first release
   (`tests/mcp` run via venv python; missing `document_requirements`). If it is still open
   at window time, the release proceeds only with the owner's explicit exception recorded
   in the ticket.

## 3. Window parameters (to be confirmed by the owner in the approval)

| Parameter | Value |
| --- | --- |
| Target | `127.0.0.1:5432` (same cluster as the DDL window) |
| Proposed start | `2026-12-07 16:00 UTC` |
| Duration | 30 minutes (ends 16:30 UTC) |
| Rollback | pre-restart `pg_dump -Fc` + previous process stop procedure; code-only rollback, data untouched |

## 4. Acceptance checks (all must pass; any failure → stop, do not work around)

1. Startup: app boots under the runtime NOBYPASSRLS role; `rolsuper=False`,
   `rolbypassrls=False`; startup calls `sla_scan.verify()` (read-only) and **tolerates
   0 schedule rows** — step 10a is not part of this release, absence of the row is the
   expected state, not a failure.
2. HTTP suite: the 19-check round against the real uvicorn passes
   (baseline: 19/19 PASS of 2026-12-07 under runtime NOBYPASSRLS).
3. Posting endpoint: `POST /api/v1/accounting/postings` mounts; one posting round-trips
   through `ledger_entries` + `posting_legs` in one UoW; a retry with the same idempotency
   key does not create a second posting (uses `app.posting_idempotency_keys`).
4. Errors: every failure path on the new endpoints returns RFC 7807 only.
5. Scheduler: no INSERT/UPDATE against `automation.automation_schedules` from the runtime
   role during the run (negative check returns `42501`).
6. Read-back: MCP evidence recorded for the run and read back; all
   `docs/project_memory/*.json` valid.

## 5. Failure / rollback

| Fails at | Action |
| --- | --- |
| startup fails or identity check mismatch | do not switch traffic; keep the previous process; nothing to roll back in data |
| checks 2–5 fail after start | stop the release process, restart the previous code; data written by a failed check is cleaned by the named compensating action in the ticket, never by a range DELETE |
| step 10a was never approved | if the schedule row exists at preflight — STOP, identity violation, report |

## 6. Post-acceptance

Record evidence via `pm_register_verification_evidence` (`ev-app-release-acceptance-*`),
update `WORK_ITEMS.json` through `pm_*`, and update `docs/project_status.md`,
`docs/roadmap/mvp.md`, `test/next-product-task.md` in the same task if the phase changes.
Commit/push only with separate owner authorization.
