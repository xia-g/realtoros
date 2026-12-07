# Work Order: Application Release Acceptance

**Status: PREPARED — NOT AUTHORIZED.** Nothing in this document is executed.
Approval for this acceptance is a separate owner decision. It is **not** granted by the
DDL-window approval of 2026-12-07 (14:30–15:00 UTC), and it does **not** include step 10a
(`apply_sla_scan_schedule --apply`). The two actions must never be requested or approved
under one permission.

## 0. Current gate (2026-12-07T22:20Z)

Blocked: `blk-target-db-state-lost-20261207`. The cloud computer was recreated (uptime
6 minutes at probe time) and the target database named in `chain.log` no longer holds the
APPLIED chain state — 666 tenants / 22 `ledger_entries` / 0 schedule rows, no `login_*`
definer functions, no baseline FK `posting_ledger_entry_id_fkey`, one `*_rls` role, versus
4149 tenants / 57 ledger entries at 14:32Z. The database holding `posting_idempotency_keys`
and `uq_ledger*` (443 tenants) is a different one. The pre-window dump
`/tmp/p0b_rollout_1207/pre_window_20261207T140922Z.dump` is intact (2 164 805 bytes, sha256
`7318745597acd8d86acbd7ab3678b57c6099a0f95d914e35735befd5a54486c0`, 103 `TABLE DATA`).
No window can be opened until the target state is re-established or the window is
re-pointed; both are separate owner decisions.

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
