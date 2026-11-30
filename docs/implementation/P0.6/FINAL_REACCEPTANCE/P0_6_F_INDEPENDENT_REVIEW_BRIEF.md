# P0.6-F — Independent Review Brief

**Scope:** the final P0.6-F diff, from `cb15aef` to `922d94b` on branch `opus/p0-6-green-suites`.
**Status on handover:** `p0-6-f-api-postgres-integration` = `blocked / not_verified`. Only the
independent review gate is open. DDL freeze and RLS freeze hold. P1 Accounting is inactive.

## 1. What to review

| Commit | Content |
|---|---|
| `cb15aef` | canonical `POST /api/v1/deals` (`backend/api/routes/deals_v2.py`), `DealApplicationService` + `PostgresUnitOfWork`, `app.deals` only |
| `2cbd933` | `rls_session_factory` in `tests/integration/app/conftest.py`; RLS assertions stop running on a privileged session |
| `b4c16ad` | admin-only `deals.assign_lead_agent` on canonical membership; `DATABASE_SYNC_URL` follows `DATABASE_URL`; F2 fixtures |
| `d5e4050` | tenant-scoped legacy `GET /deals/{id}`; no privileged DSN in the request path |
| `b81a749` | fix: `mark_failed` writes are verified and tenant-bound (no privilege change); audit and soft-delete tests split into RLS and privileged scenarios; `PostgresRepository.delete` loads column metadata |
| `922d94b` | tests only (lease/retry/UPDATE-error coverage) + acceptance report |

No backend file changes in `922d94b`; the last code change is `b81a749`.

Diff: `git diff d5e4050..922d94b` (11 files) and `git diff cb15aef..922d94b` for the whole item.

## 2. Questions the review must answer

1. **Tenant isolation** — does every object access carry `tenant_id` from the trusted context,
   including the legacy `GET /deals/{id}`? Does any path let a caller-supplied `tenant_id`,
   `organization_id` or role claim decide authorization?
2. **RLS** — is any policy added, relaxed, or made permissive to obtain a green run? Are the
   zero-row outcomes in `test_audit_record_immutability_rls_affects_zero_rows` and
   `test_soft_delete_refused_by_rls_policy` read as refusals rather than permissions?
3. **Audit immutability** — with two tests for two mechanisms (RLS filter vs trigger 42501),
   is INV-070 still enforced in both, and is the split honest about what each mode can observe?
4. **Outbox lease/retry** — after `b81a749`, can `mark_failed` report success when the UPDATE
   wrote nothing? Does binding the event's own tenant constitute a privilege bypass? Is a
   PROCESSING event still bounded by its lease and re-claimable?
5. **Privileges** — is the privileged DSN limited to seeding/cleanup, and does the request path
   avoid it (`test_no_privileged_dsn_in_request_path`)?
6. **Tests** — is any assertion weakened, skipped without a stated reason, or made
   environment-dependent to turn red into green?

## 3. Reproduction

Both modes were run at `922d94b` immediately before handover:

```bash
# Mode 1: privileged setup DSN, assertions on the NOBYPASSRLS role
DATABASE_URL="postgresql+asyncpg://realtoros:realtoros@127.0.0.1:5432/realtoros" \
REALTOROS_RLS_DSN="postgresql://realtoros_rls:<pw>@127.0.0.1:5432/realtoros" \
SECRET_KEY=devsecret AI_CHATGPT_API_KEY=x PYTHONPATH=$PWD/backend:$PWD \
.venv/bin/python3 -m pytest tests/target tests/integration -q
# 154 passed

# Mode 2: fully unprivileged
DATABASE_URL="postgresql+asyncpg://realtoros_rls:<pw>@127.0.0.1:5432/realtoros" \
REALTOROS_RLS_DSN="postgresql://realtoros_rls:<pw>@127.0.0.1:5432/realtoros" \
SECRET_KEY=devsecret AI_CHATGPT_API_KEY=x PYTHONPATH=$PWD/backend:$PWD \
.venv/bin/python3 -m pytest tests/target tests/integration -q
# 152 passed, 2 skipped
```

Targeted run of the files changed by `b81a749`/`922d94b`
(`test_outbox_publisher.py`, `test_audit_immutability.py`, `test_repositories_and_uow.py`,
`test_deal_isolation_rls.py`): 19 passed in mode 1; 17 passed, 2 skipped in mode 2.

The two skips are the mechanism tests that need a session able to see the row
(`test_audit_record_immutability_trigger_raises_42501`, `test_soft_delete_and_retrieval`);
both pass in mode 1.

Outside the acceptance scope, `tests/accounting` (8 failed + 5 errors), `tests/validation`
(2 failed) and `tests/mcp` (21 failed) stay red for infrastructure reasons — missing
`accounting.accounting_batch`, no live API for the smoke counters, a hardcoded
`venv/bin/python` path and MCP tool-inventory drift. The failing test ids are identical to
`d5e4050` (`diff` empty); they are classified in the acceptance report and are **not**
declared fixed.

## 4. Constraints for the reviewer

- Do not change DDL, RLS policies or the four previously noted docstrings.
- Do not weaken tenant isolation, RLS or audit immutability to reach a green run.
- Verdict in one of: `PASS` / `CONDITIONAL PASS` / `FAIL` / `BLOCKED` / `NOT VERIFIED`.

## 5. Pre-review self-audit (not a substitute for the gate)

Mechanical checks over `cb15aef..922d94b`:

| Check | Result |
|---|---|
| Files changed under `backend/migrations` or platform migrations | 0 |
| Static `@pytest.mark.skip` / `xfail` added | 0; the only skips are the fixture's dynamic ones with a stated reason |
| `BYPASSRLS` / `row_security` in runtime code | only in comments |
| Privileged DSN literals added to runtime code | none (`backend/config.py` default is pre-existing, see below) |
| Test assertions removed | 3, each replaced by a stronger one (stage stays `INITIATION`, outbox count `== 0` for a rejected transition, extra forged attribution fields) |
| Isolation assertions | run on `rls_session_factory`, which fails fast when the DSN is `rolsuper`/`rolbypassrls` |

One pre-existing risk found, outside this item's scope: `backend/config.py:23` defaults
`DATABASE_URL` to `postgresql+asyncpg://postgres:postgres@localhost:5432/realtoros`. A
deployment that forgets the environment variable would run on a superuser and bypass RLS
silently. The line is unchanged by `cb15aef..922d94b`; changing it needs its own work item
and an Owner decision, so it is flagged, not fixed.

Reference: `docs/implementation/P0.6/FINAL_REACCEPTANCE/P0_6_F_FINAL_ACCEPTANCE_CLASSIFICATION_20261130.md`.
