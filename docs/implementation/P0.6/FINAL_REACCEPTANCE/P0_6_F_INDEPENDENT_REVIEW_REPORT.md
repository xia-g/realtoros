# P0.6-F — Independent Architecture & Acceptance Review

**Task:** `p0-6-f-api-postgres-integration`
**Branch:** `opus/p0-6-green-suites`
**Reviewed range:** `cb15aef..922d94b` (runtime + tests); `HEAD` = `8b6f221` (two docs-only commits after `922d94b`)
**Reviewer:** Antigravity — independent principal architect / acceptance authority
**Review date:** 2026-11-30
**Review mode:** read-only (no source, DDL, RLS, migration or test modification)
**Verdict:** **`FAIL`**

Companion register: [`P0_6_F_INDEPENDENT_REVIEW_FINDINGS.md`](./P0_6_F_INDEPENDENT_REVIEW_FINDINGS.md) — 12 findings (1 Critical, 6 Major, 5 Minor).

---

## 1. Project Position

| Item | Value |
|---|---|
| Phase | P0.6-F — API ↔ PostgreSQL integration gate |
| Task | `p0-6-f-api-postgres-integration` |
| Task status in Project Memory | `blocked` / `not_verified` |
| Approved baseline | P0.6-C (C1) `CONDITIONAL PASS — NOT READY FOR OWNER APPROVAL` (15 findings) |
| Branch / HEAD | `opus/p0-6-green-suites` / `8b6f221cc6e7757d8ea56199248e794537217160` |
| Reviewed commit | `922d94b` |
| Diff size | 34 files, +2017 / −210 |

Commits under review:

```
302c3e4 fix(security): tenant-scoped object access in canonical clients/properties; RLS-only isolation proof
b4c16ad feat(deal): Phase A lead-agent RBAC on canonical membership; fix sync DSN, F2 fixtures and lifecycle rejection
e678544 project memory: owner RBAC decision for lead agent assignment; full acceptance evidence
2cbd933 test(app): run the two RLS isolation assertions on a NOBYPASSRLS role
d5e4050 fix(deals): tenant-scoped legacy GET /deals/{id}; P0.6-F gate tests
b81a749 fix(outbox,repository): explicit mark_failed failure state; split RLS/trigger audit and soft-delete scenarios
922d94b test(outbox,acceptance): mark_failed lease/retry/update-error coverage; P0.6-F acceptance classification
```

## 2. Task Objective

Independently review the P0.6-F final diff against the six questions of
`P0_6_F_INDEPENDENT_REVIEW_BRIEF.md` and return a verdict:

1. Tenant isolation — does every object access carry `tenant_id`, including the legacy `GET /deals/{id}`?
2. RLS policy changes — were any policies weakened or altered outside the approved architecture?
3. Audit immutability — is the RLS-rowcount-0 vs trigger-`42501` split (INV-070) correct?
4. Outbox lease/retry/`mark_failed` — is the failure state explicit and tenant-bound?
5. Privileged-DSN boundary — can the request path reach a privileged connection?
6. Test integrity — were assertions weakened, skipped or made environment-dependent?

## 3. Architecture Alignment

| Reference | Relevance |
|---|---|
| RP-017 Security & Tenant Isolation | Primary subject of questions 1, 2, 5 |
| RP-018 End-to-End Traceability | Verdict must rest on reproducible evidence |
| RP-013 Human Control / auditability | Audit immutability split (question 3) |
| ADR-P0.6-C-002 (tenant context = signed `tid`) | Basis of the `require_tenant_id()` fail-closed contract |
| ADR-P0.6-C-00x (RLS permissive+restrictive pair, `tenant_read_not_deleted` FOR SELECT) | Canonical DDL §S10 |
| S11.2 outbox definer design | Outbox cross-tenant claim must be a dedicated definer, not a WORKER bypass |

## 4. Execution / Review

### 4.1 Artefacts inspected (source, not summaries)

Runtime: `backend/api/routes/deals_v2.py`, `backend/api/dependencies.py`, `backend/api/routes/auth_mcp.py`,
`backend/api/routes/auth.py`, `backend/api/clients.py`, `backend/api/properties.py`, `backend/api/deals.py`,
`backend/api/router.py`, `backend/application/deal_application_service.py`, `backend/application/deal_repository.py`,
`backend/domain*/deal*`, `backend/platform/database/postgres_publisher.py`,
`backend/platform/database/postgres_repository.py`, `backend/infrastructure/canonical_outbox_repository.py`,
`backend/platform/auth/token.py`, `backend/config.py`, `backend/main.py`, `backend/app/router.py`.

Schema: `backend/migrations/ddl/canonical_schema_bootstrap.sql` (§S10 RLS generator, §S10b knowledge, §S11.2 outbox),
live catalog of `127.0.0.1:5432/realtoros` (`pg_policies`, `information_schema.columns`, `pg_proc`, `pg_roles`).

Tests: `tests/target/test_no_privileged_dsn_in_request_path.py`,
`tests/integration/app/test_deal_create_canonical_api.py`,
`tests/integration/app/test_api_security_and_transactions.py`,
`tests/integration/f2/{conftest.py,test_legacy_deal_get_tenant_isolation.py,test_deployed_api_persistence.py}`,
`tests/integration/database/{test_outbox_publisher.py,test_audit_immutability.py,test_repositories_and_uow.py,test_deal_isolation_rls.py}`,
`tests/integration/{app,database}/conftest.py`.

### 4.2 Dynamic evidence produced

Two independent executions of the gate plus three targeted probes, all on this checkout:

- Full gate, `REALTOROS_RLS_DSN` as `postgresql://…` (the scheme the brief documents): **3 failed, 145 passed, 2 skipped, 4 errors**.
- Full gate, `REALTOROS_RLS_DSN` as `postgresql+asyncpg://…`: **6 failed, 146 passed, 2 skipped**.
- Login probe against the mounted `backend.main:app` (real `POST /api/v1/auth/login`, no hand-minted token).
- Membership probe: no active membership resolves to an `app.organizations` row in this DB.
- Catalog probe: policies, role attributes, function owners, `properties.total_area` nullability.

### 4.3 Answers to the brief's six questions

#### Q1 — Tenant isolation: does every object access carry `tenant_id`?

**No.** Partial.

- `GET /api/v1/deals/{id}` (legacy) — **fixed and proven**: `service.get_deal(deal_id, tenant_id)` → `find_by_id(..., tenant_id)`; regression test `test_legacy_deal_get_tenant_isolation.py` asserts a cross-tenant read is 404.
- `clients` / `properties` — **fixed**: every read/write now carries `tenant_id = $n` and the actor tenant comes from `require_tenant_id()`.
- `POST /api/v1/deals` (canonical) — **correct**: organization and tenant are validated as a pair (`WHERE organization_id = :oid AND tenant_id = :tid`).
- `GET /api/v1/deals` (`list_deals`) — **not tenant-scoped in code**. `find_all()` applies only caller-supplied specs; no unconditional tenant spec is added.
- `PATCH /api/v1/deals/{id}/status` (`advance_deal_status`) — **not tenant-scoped in code**. `advance_status()` uses `session.get(Deal, id)`.

Both of the latter are safe only while RLS is enforced. Under a BYPASSRLS/superuser `DATABASE_URL` (the documented "privileged" mode 1, and the historical default in `config.py`) they are cross-tenant reads. → **P0.6F-IR-05**.

#### Q2 — RLS policy changes: any weakening?

**No policy or DDL file was changed in the diff** (`git diff --name-only cb15aef..922d94b -- backend/migrations alembic` → empty). Confirmed.

However, the tests now assert behaviour that the **canonical** DDL contradicts, and the **running** database has drifted from the canonical bootstrap in ways that change the security answer:

| Object | Running DB | Canonical bootstrap |
|---|---|---|
| `outbox.outbox_events.tenant_isolation_hard` | includes `app.worker_mode='true' OR app.current_actor_type='WORKER'` | `tenant_id = app.require_tenant_id()` only |
| `app.properties.total_area` | `NOT NULL`, no default | `NULL` + CHECK on DRAFT |
| `tenant_read_not_deleted` (any `app` table) | **absent** (0 rows in `pg_policies`) | RESTRICTIVE FOR SELECT, per table |
| `outbox.claim_batch` owner | `realtoros` (table owner) | dedicated `outbox_definer` (S11.2) |

→ **P0.6F-IR-03**, **P0.6F-IR-06**. No finding alleges that the *diff* weakened a policy; the finding is that the evidence was produced against a non-canonical policy set, that the soft-delete policy the tests rely on does not exist in the running database, and that one test encodes the opposite of the approved soft-delete semantics (**P0.6F-IR-04**).

#### Q3 — Audit immutability split (INV-070)

**Correct as a design.** `test_audit_immutability.py` distinguishes:
- RLS invisibility → `rowcount == 0`, no exception;
- trigger refusal → `DBAPIError` with SQLSTATE `42501`.

This is the right way to prove "the UPDATE was filtered" versus "the UPDATE was rejected", and it avoids the false-positive of a bare `except Exception`. The split is sound; its reproducibility depends on the same schema-drift caveat as Q2.

#### Q4 — Outbox lease / retry / `mark_failed`

**Partially correct; the decisive test fails.**

- Lease/retry/expiry/DLQ and "UPDATE error propagates and writes nothing" are genuinely new and meaningful coverage.
- `mark_failed` now writes an explicit failure state and checks the affected row count (`_require_written`), which is the right hardening.
- **`test_mark_failed_rejects_foreign_tenant` fails**: `Failed: DID NOT RAISE OutboxEventNotVisibleError`. `mark_failed` binds `app.current_actor_type='WORKER'`, and the running restrictive policy grants visibility to WORKER, so a foreign-tenant event is updated successfully. The tenant guard is the caller-supplied argument, not the policy. → **P0.6F-IR-06**.

#### Q5 — Privileged DSN boundary

**Improved, not closed.**

- `DATABASE_SYNC_URL` is now derived from `DATABASE_URL` (same role) when unset — correct and covered by a test.
- But the derivation is skipped when `DATABASE_SYNC_URL` is set explicitly (as in this `.env`), with no role-equality assertion. → **P0.6F-IR-09**.
- The static guard `test_no_privileged_dsn_in_request_path` does not match `asyncpg.connect(`, which is exactly how `clients.py` / `properties.py` connect. The request path does open its own connections; the test's docstring overstates what it proves. → **P0.6F-IR-08**.

#### Q6 — Test integrity (weakened / skipped / environment-dependent)

- **No static `skip`/`xfail` was added.** Only two dynamic `pytest.skip` calls exist, both in the privileged-fixture helper, both with explicit reasons. Confirmed.
- **Three assertions were removed and replaced by stronger ones** in `test_deployed_api_persistence.py`. Confirmed.
- Isolation assertions were moved onto the NOBYPASSRLS factory in the app/database conftests. Confirmed and correct.
- **But the suite is environment-dependent in a way that changes the verdict**: `test_deal_isolation_rls.py` builds its engine from the raw DSN, so a `postgresql://` value produces 4 collection-time errors, and the privileged mechanism tests silently skip because `realtoros` is NOSUPERUSER/NOBYPASSRLS and `realtoros_rls` does not exist here. The documented counts (`154 passed`, `152 passed`) are **not reproducible** from the documented command. → **P0.6F-IR-02**.
- **The suite never exercises the real login path.** Every tenant-scoped test hand-mints a token containing `tid`; `/api/v1/auth/login` does not mint `tid`. The gate is green while the product path is broken. → **P0.6F-IR-01** (Critical).

## 5. Verification Evidence

### 5.1 Executed commands and observed results

| # | Command (abridged) | Result |
|---|---|---|
| 1 | `.venv/bin/python3 -m pytest tests/target tests/integration -q` | Collection error: `ModuleNotFoundError: No module named 'boto3'` (`backend/infrastructure/storage/s3.py:131`) |
| 2 | `venv/bin/python3 -m pytest tests/target tests/integration -q`, `REALTOROS_RLS_DSN=postgresql://…` | `3 failed, 145 passed, 2 skipped, 4 errors in 16.60s` |
| 3 | same, `REALTOROS_RLS_DSN=postgresql+asyncpg://…` | `6 failed, 146 passed, 2 skipped in 20.09s` |
| 4 | `POST /api/v1/auth/login` → `200`; then `GET /api/v1/clients`, `/properties`, `/deals` | all `403 TENANT_CONTEXT_REQUIRED`; decoded claims `{sub, email, role, exp}` — **no `tid`** |
| 5 | same probe with a hand-signed token containing `tid` | `200` |
| 6 | `pg_roles` for `realtoros` | `rolsuper=f`, `rolbypassrls=f`; `realtoros_rls` absent |
| 7 | `pg_policies` for `outbox.outbox_events` | `tenant_isolation_hard` contains the WORKER/worker_mode bypass |
| 7a | `pg_policies` where `policyname='tenant_read_not_deleted'` (schema `app`) | 0 rows — policy absent in the running DB |
| 8 | `information_schema.columns` for `app.properties.total_area` | `is_nullable=NO`, no default |
| 9 | `git diff --name-only cb15aef..922d94b -- backend/migrations alembic` | empty |
| 10 | `git diff … \| grep -E '^\+.*pytest\.mark\.(skip\|xfail)'` | only 2 dynamic `pytest.skip` in the privileged fixture |

Failures observed in run 3 (canonical evidence):
`test_deal_isolation_rls.py::{test_tenant_b_cannot_read_or_modify_tenant_a_deal, test_tenant_a_reads_its_own_deal_under_rls, test_unbound_session_sees_no_deals}`
(root cause: `NotNullViolationError: null value in column "total_area"`),
`test_outbox_publisher.py::test_mark_failed_rejects_foreign_tenant`,
`test_repositories_and_uow.py::{test_soft_delete_refused_by_rls_policy, test_deal_repository_round_trip_canonical_columns}`.

### 5.2 SHA-256 of reviewed files at `8b6f221`

```
c9fc9e1cf6723f8f4d521efaf3c8d65223add08ab5e536e076b76e1b8dbbc9ec  backend/api/routes/auth.py
57e5adc11f4a2a5b1f98fb24925c11989a1c4b698fe9509bd66f5b0171dea56e  backend/api/dependencies.py
b41e28e2f7731c5dacaaabccf6ad5a0f71363c0292cfc306170668e459f9a11a  backend/api/routes/auth_mcp.py
fefbc4a44a8f4144bca537682cbd313299d8ec505dde959b7e53816b3c373fe9  backend/api/clients.py
6816bd35f1399552d3319f7af86d62920e07e316de3144d077d9d1f715cfa79a  backend/api/properties.py
6a2258ad6216e41df048f6f4f7305f3b9cb8d51319c3b285537fc7380f2c9024  backend/api/deals.py
0a2c9a02d1aca5c3237d70b7f9408ac3c245d4e05a35cbb536f6cb7633f472a0  backend/api/routes/deals_v2.py
8b30ed85ab9d7c2cba78c01078eeb943d611c31938e4a97d7ad6ea6d1bc2b51d  backend/application/deal_application_service.py
ff96cd4a3a9fe3f487d7c8d871f1baed7c3b27b3dc23182cf2256915ce73ac19  backend/application/deal_repository.py
a6c81e9a665690b1af340e4620b6e2000260b0183d4eddaf252f315896f7efbd  backend/platform/database/postgres_publisher.py
f8f7e7eade32a56bcf73585d58987caeccb51112d7039b22c63cbd8bb41c8d56  backend/config.py
fc0837035707217d308538b2d17ecb71a6aafeec55ad253a989dccdc22d28d1f  backend/migrations/ddl/canonical_schema_bootstrap.sql
23b3831f288051febfe02bfdc5c31ceaf169b5a575d83f83c10af66dfd657f6b  tests/integration/app/test_deal_create_canonical_api.py
b82150094b45d6ab82d1d51131e05ae0b5ff53a4a1bd8dd7505f8b706f51bc9d  tests/integration/f2/conftest.py
aaed3c9049d31df20da698bfcef382c735a5bc6e9e3e0843067063f8df4ed4de  tests/integration/database/test_repositories_and_uow.py
4c77fbc9ea3603b9841023fd605e3f88fa0252d5bb2975552f30bd57d5fb8029  tests/integration/database/test_deal_isolation_rls.py
283cf8a4bb5efc58259703b8b8a8daf2d0e98cc55e60f2368621bf5088de8743  tests/target/test_no_privileged_dsn_in_request_path.py
```

### 5.3 Limits of this review (declared, not hidden)

- The brief's exact interpreter (`.venv/bin/python3`) cannot run the suite (missing `boto3`); `venv/bin/python3` was used and is disclosed in every count above.
- The documented privileged mode (`REALTOROS_ADMIN_DSN` → `realtoros_rls`) could not be exercised: the role does not exist in this environment. The two privileged mechanism tests therefore skip in both runs; their green status is **not** independently confirmed.
- The running database diverges from the canonical bootstrap (P0.6F-IR-03), so RLS conclusions hold for the canonical policy text (read statically) and only partly for the live database.

## 6. Findings

Full register with file:line, evidence and required corrections: `P0_6_F_INDEPENDENT_REVIEW_FINDINGS.md`.

| ID | Sev | Summary |
|---|---|---|
| P0.6F-IR-01 | Critical | `/api/v1/auth/login` mints no `tid`; every tenant-scoped route returns 403 for real users |
| P0.6F-IR-02 | Major | Acceptance run not reproducible as documented (interpreter, DSN scheme, counts) |
| P0.6F-IR-03 | Major | Running DB is not the canonical schema (`total_area`, outbox policy, missing policy) |
| P0.6F-IR-04 | Major | `test_soft_delete_refused_by_rls_policy` contradicts canonical DDL and fails |
| P0.6F-IR-05 | Major | `list_deals` / `advance_status` have no explicit tenant predicate |
| P0.6F-IR-06 | Major | Foreign-tenant outbox test fails; WORKER policy bypass defeats the claim |
| P0.6F-IR-07 | Major | Token `tid` not cross-checked against the selected membership's tenant |
| P0.6F-IR-08 | Minor | Static "no privileged DSN" scan misses `asyncpg.connect` |
| P0.6F-IR-09 | Minor | Sync-DSN role equality not enforced when set explicitly |
| P0.6F-IR-10 | Minor | Catch-all `IntegrityError` in canonical create can surface 500 |
| P0.6F-IR-11 | Minor | `get_current_tenant_claim` swallows malformed `tid`; token decoded twice |
| P0.6F-IR-12 | Minor | `advance_status` contains an unreachable write path |

### 6.1 What the diff genuinely fixed (credit where due)

- Legacy `GET /api/v1/deals/{id}` is now tenant-scoped in the application layer, with a dedicated cross-tenant regression test.
- `clients` / `properties` moved from RLS-only isolation to explicit `tenant_id` predicates **and** a fail-closed tenant claim.
- Canonical `POST /api/v1/deals` validates organization↔tenant as a pair and enforces lead-agent RBAC on canonical membership.
- Outbox `mark_failed` now writes an explicit failure state and verifies the affected row.
- Audit immutability split (rowcount 0 vs `42501`) is the correct technique.
- No DDL, no policy, no static skip, no weakened assertion.

The diff is materially better than its base. It is not acceptable as a gate because of one product-breaking defect and because the green result cannot be reproduced.

## 7. Verdict

**`FAIL`**

Reasons:

1. **P0.6F-IR-01 (Critical).** The only production token issuer does not mint `tid`, while the new `require_tenant_id()` guard requires it. Clients, properties and deals are unreachable for every real user. The acceptance suite cannot see this because it hand-mints tokens. A gate that certifies a state in which the product's main screens return 403 cannot pass.
2. **P0.6F-IR-02 / IR-03 / IR-06 (Major).** The documented acceptance evidence is not reproducible; the database used for the RLS/outbox evidence is not the canonical schema; one of the six outbox claims (`6/6 mark_failed`) fails in an independent run.
3. **P0.6F-IR-04 (Major).** A test encodes the opposite of the approved soft-delete contract and the acceptance classification misstates PostgreSQL RLS semantics.
4. **P0.6F-IR-05 / IR-07 (Major).** The application layer is not tenant-safe on two paths and does not validate the tenant/role pair; RP-017 rests on RLS alone.

Not `BLOCKED`: the environment limitations are documented and were worked around; the findings are about the artefact, not about missing access.
Not `CONDITIONAL PASS`: the Critical defect is a functional regression on the primary user path, not a documentation gap.

### 7.1 Minimal set to reach `CONDITIONAL PASS`

1. Mint `tid` in `/api/v1/auth/login` from the resolved active membership; add a login-driven end-to-end test.
2. Add the unconditional tenant spec to `find_all()` and a tenant-scoped lookup to `advance_status()`; add BYPASSRLS-mode regression tests.
3. Rebuild a disposable DB from `canonical_schema_bootstrap.sql`, fingerprint it, and re-run both modes; publish exact interpreter + command + counts.
4. Reconcile the soft-delete test and the outbox policy with the canonical DDL (or obtain an approved ADR changing the DDL — not the test).
5. Cross-check `tid` against the selected membership's tenant in `clients`/`properties`.

## 8. Project Memory Synchronization

Performed through the native MCP interface (`tools.realtoros.pm_*`), not by editing JSON files:

- `pm_record_agent_activity` — review session, scope, verdict.
- `pm_register_verification_evidence` — this report + findings register, SHA-256, executed commands, counts.
- `pm_update_task_progress` — progress note with the 12 findings and the verdict.
- Task status intentionally **left at `blocked` / `not_verified`**: the review does not close the task.
- Read-after-write verification performed for each call.

Disclosure: the earlier C1 review registration (evidence `ev-1795687931`, activity `act-1795687958`) was written by direct JSON edits rather than native MCP. That deviation is recorded here and must be reconciled by Hermes/owner; it is not repeated in this review.

## 9. Next Authorized Action

Owner decision required. Recommended sequence:

1. Owner acknowledges the `FAIL` and the Critical finding.
2. Hermes prepares a correction task covering §7.1 items 1–5; no new scope beyond that.
3. Antigravity re-reviews the correction diff (`P0.6-F` re-review) with the same six questions and the reproducible-command requirement.
4. Only after a `PASS` on the re-review may `p0-6-f-api-postgres-integration` move off `blocked`.

No phase transition, no DDL change and no Git history operation is authorized by this report.
