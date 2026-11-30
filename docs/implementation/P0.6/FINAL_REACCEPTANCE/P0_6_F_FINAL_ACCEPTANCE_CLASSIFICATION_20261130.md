# P0.6-F — Final Acceptance and Failure Classification

**Commit:** `b81a749` (parent `d5e4050`) · **Date:** 2026-11-30 · **Verdict:** `BLOCKED / NOT VERIFIED`

The acceptance run is green and every failure outside it is classified. The work item stays
`blocked / not_verified` because the second closure condition — an independent Antigravity
review in a separate session with another model — has not been performed. P1 Accounting is
not activated. No DDL, RLS policy or docstring was changed.

## 1. Failing tests in the last run

Within the acceptance scope (`tests/target` + `tests/integration`) nothing fails:

| Mode | `DATABASE_URL` | `REALTOROS_RLS_DSN` | Result |
|---|---|---|---|
| 1 | `realtoros` (privileged, setup/cleanup only) | `realtoros_rls` (NOBYPASSRLS, all assertions) | **154 passed** |
| 2 | `realtoros_rls` (fully unprivileged) | `realtoros_rls` | **152 passed, 2 skipped** |

The two skips are mechanism tests that need a session able to see the row
(`privileged_session_factory`): `test_audit_record_immutability_trigger_raises_42501` and
`test_soft_delete_and_retrieval`. Under NOBYPASSRLS the UPDATE is filtered by RLS before the
trigger runs, so the 42501 path is unreachable there by construction; the RLS scenarios cover
the same invariant in that mode.

## 2. Checks repeated from before `b81a749`

Baseline measured by running the same commands on a worktree at `d5e4050`:

| Set | `d5e4050` | `b81a749` |
|---|---|---|
| `tests/target` + `tests/integration`, mode 1 | 148 passed | 154 passed |
| `tests/target` + `tests/integration`, mode 2 | 145 passed, **3 failed** | 152 passed, 2 skipped |
| `tests/accounting` + `tests/validation` + `tests/mcp` | 419 passed, 31 failed, 5 errors | 419 passed, 31 failed, 5 errors |

The three baseline failures were
`test_audit_record_immutability_enforced` (`DID NOT RAISE DBAPIError`),
`test_outbox_retry_and_dead_letter_quarantine` (`'PROCESSING' == 'DEAD_LETTER'`) and
`test_soft_delete_and_retrieval` (42501 `tenant_read_not_deleted`). The out-of-scope failure
set is byte-identical between the two commits (36 failing/erroring test ids, `diff` empty),
so it is not caused by this change.

## 3. Cause of each failure

| Failure | Classification | Evidence and resolution |
|---|---|---|
| Audit immutability, RLS mode | Contract split, not a defect | `audit.audit_records` has INSERT and SELECT policies only, so an UPDATE is filtered before `fn_prevent_audit_tampering` runs: rowcount 0, no error. Split into `test_audit_record_immutability_rls_affects_zero_rows` (rowcount 0, record re-read unchanged, cross-tenant inert, absence of an UPDATE/DELETE policy asserted) and `test_audit_record_immutability_trigger_raises_42501` (privileged session, SQLSTATE 42501, INV-070). No permissive policy added. |
| Outbox DLQ stays PROCESSING | Implementation defect | `mark_failed` ran without a tenant, `app.require_tenant_id()` returned NULL, the restrictive policy hid the row and the UPDATE wrote nothing while the caller believed the event FAILED. Now binds the event tenant from `claim_batch`, raises `OutboxEventNotVisibleError` on a missing tenant or invisible row, and checks `rowcount == 1` on both state UPDATEs. The dead `app.worker_mode` GUC was removed. |
| Soft delete 42501 | Frozen policy behaviour, not a defect | `tenant_read_not_deleted` is RESTRICTIVE; PostgreSQL applies its USING to the new row of an UPDATE, so setting `deleted_at` violates it. The refused write leaves `deleted_at` NULL and `version` 1 (`test_soft_delete_refused_by_rls_policy`). Permitting it requires an UPDATE policy and a separate architectural decision. |
| Soft delete 42601 (found while splitting) | Implementation defect, pre-existing | `PostgresRepository.delete` read `_columns_meta` without loading it, so a fresh repository instance emitted `SET  WHERE ...`. Present in `d5e4050`; masked because the old test called `save()` first on the same instance. Fixed by loading the metadata and raising `UnsupportedOperationError` for tables without `deleted_at`. |
| `tests/accounting` (8 failed, 5 errors) | Infrastructure / out of P0.6-F | All 13 report `relation "accounting.accounting_batch" does not exist`: the accounting schema is not applied and P1 is not activated. Identical on `d5e4050`. |
| `tests/validation/smoke` (2 failed) | Infrastructure | Smoke counters `0/12` and `0/20`: the suites expect a live API/environment that is not running here. Identical on `d5e4050`. |
| `tests/mcp` (21 failed) | Infrastructure / separate subsystem | Hardcoded `/vercel/sandbox/repo/realtoros/venv/bin/python` (only `.venv` exists), MCP tool inventory drift 47 vs 29, `document_requirements` missing, `mcp.server.memory` API drift. None of these modules is touched by this work item. Identical on `d5e4050`. |

Tenant isolation, RLS and audit immutability were not weakened: no policy was added or edited,
no privileged DSN was used for an assertion, and the isolation proof still runs on
`realtoros_rls` with a fail-fast guard.

## 4. `mark_failed` coverage

`tests/integration/database/test_outbox_publisher.py` — 6 passed in both modes:

| Scenario | Test |
|---|---|
| Missing tenant context: raises, no write, event re-claimable after the lease lapses | `test_mark_failed_rejects_missing_tenant_context` |
| Foreign tenant: raises, event untouched, no dead-letter row | `test_mark_failed_rejects_foreign_tenant` |
| Expired lease then re-claim: no attempt consumed, failure recorded as PENDING with `attempts+1` and a future `next_attempt_at`, backoff gates the next claim, claimable after backoff | `test_mark_failed_after_expired_lease_retries_event` |
| UPDATE error: propagates to the caller, transaction not committed, row keeps PROCESSING and attempts 0 | `test_mark_failed_update_error_propagates_and_writes_nothing` |
| Attempt 5 routes to `outbox_dead_letter` with `MAX_ATTEMPTS` | `test_outbox_retry_and_dead_letter_quarantine` |
| SKIP LOCKED claiming | `test_outbox_claim_batch_skip_locked` |

Lease expiry is simulated deterministically by setting `locked_until` into the past rather
than sleeping. The UPDATE-error test injects a failure on `UPDATE outbox.outbox_events` only;
it is a fault-injection double, stated as such in its docstring.

## 5. Closure conditions

1. Full acceptance with classified results — **satisfied** by sections 1–4 at `b81a749`.
2. Independent Antigravity review in a separate session with another model — **not performed**.
   This run cannot switch models, so the review of `cb15aef`, `2cbd933`, `b4c16ad`,
   `d5e4050` and `b81a749` is owed by a separate session.

Therefore `p0-6-f-api-postgres-integration` remains `blocked / not_verified`, P1 Accounting
stays inactive, and the DDL/RLS freeze holds. The four previously noted docstrings were not
touched again.
