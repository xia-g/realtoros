# P0.6-F — Test Evidence Audit (Independent Reproduction)

**Auditor:** Hermes (independent, read-only)
**Repository:** `/home/xiag/real-estate-os`
**Branch:** `master`
**HEAD:** `faabf30fe6fead08088f83ba971ba4d154b3e109`
**Working tree:** 315 dirty files (colleague's work). **No file, test, schema, or git state was modified by this audit.** No `git write` command was issued.
**Python:** `venv/bin/python` (3.13) · `PYTHONPATH=/home/xiag/real-estate-os:/home/xiag/real-estate-os/backend`
**Database:** live dev PostgreSQL `realtoros@127.0.0.1:5432/realtoros`
**Date of execution:** 2026-11-23

> **Scope note.** Every count below is from an execution performed by this auditor. Nothing is copied from a prior report. Where a conclusion depends on runtime behaviour (not just reading code), the exact probe is recorded so it can be re-run.

---

## 1. Per-suite results — 3 consecutive repetitions

Each command was executed three times back-to-back with the exact invocation specified. `exit` is the process exit code.

### 1.1 `pytest tests/integration/app/ -q`

| Rep | Passed | Failed | Skipped | Errors | Exit | Duration |
|----:|-------:|-------:|--------:|-------:|-----:|---------:|
| 1 | 11 | 0 | 0 | 0 | 0 | 3.70 s |
| 2 | 11 | 0 | 0 | 0 | 0 | 3.59 s |
| 3 | 11 | 0 | 0 | 0 | 0 | 3.64 s |

### 1.2 `pytest tests/integration/database/ -q`

| Rep | Passed | Failed | Skipped | Errors | Exit | Duration |
|----:|-------:|-------:|--------:|-------:|-----:|---------:|
| 1 | 47 | 0 | 0 | 0 | 0 | 5.02 s |
| 2 | 47 | 0 | 0 | 0 | 0 | 5.00 s |
| 3 | 47 | 0 | 0 | 0 | 0 | 5.26 s |

### 1.3 `pytest tests/target/ -q`

| Rep | Passed | Failed | Skipped | Errors | Exit | Duration |
|----:|-------:|-------:|--------:|-------:|-----:|---------:|
| 1 | 32 | 0 | 0 | 0 | 0 | 2.24 s |
| 2 | 32 | 0 | 0 | 0 | 0 | 2.04 s |
| 3 | 32 | 0 | 0 | 0 | 0 | 2.08 s |

### 1.4 Combined `pytest tests/integration/app/ tests/integration/database/ tests/target/ -q`

| Rep | Collected | Passed | Failed | Skipped | Errors | Exit | Duration |
|----:|----------:|-------:|-------:|--------:|-------:|-----:|---------:|
| 1 | 90 | 90 | 0 | 0 | 0 | 0 | 10.19 s |
| 2 | 90 | 90 | 0 | 0 | 0 | 0 | 9.75 s |
| 3 | 90 | 90 | 0 | 0 | 0 | 0 | 10.24 s |

**Arithmetic check:** 11 + 47 + 32 = **90** = collection count = combined count. No test is silently uncollected, no test is skipped, and no zero-assertion "pass" hides behind a skip.

### 1.5 Flakiness / order dependence

| Observation | Result |
|---|---|
| Any failure across 12 runs (3 suites × 3 reps + 3 combined reps) | **None** |
| Any skip | **None** |
| Any error | **None** |
| Test passing alone but failing in combined run | **None detected** |
| Test failing alone but passing in combined run | **None detected** (all suites green independently) |
| Run-to-run duration variance | ≤ 0.49 s per command; no timeouts |

**Verdict (flakiness): STABLE.** The suite is deterministically green over 12 executions.

**Caveat that matters more than the green:** the passing suites are *mutually insulated by a shared global DELETE at teardown*. `tests/integration/app/test_api_security_and_transactions.py:36-44` and `tests/integration/app/test_api_postgres_persistence.py:27-35` both install an `autouse` fixture that runs **after every app test**:

```python
await session.execute(text("SELECT set_config('app.worker_mode', 'true', true);"))
await session.execute(text("DELETE FROM outbox.outbox_events"))   # whole table, no tenant filter
await session.commit()
```

This is why `tests/target/test_outbox_and_dedup.py::test_outbox_publisher_exponential_backoff_and_dlq` (which claims *any* PENDING row) does not go red in the combined run. It also means the combined suite **deletes outbox rows for every tenant in the development database**, not just its own — an assertion-neutral but environment-destructive side effect. Stability of the combined run is therefore partly *engineered*, not merely observed. It does not invalidate the green, but it must be stated: the combined run is not hermetic.

---

## 2. Evidence-quality audit

This section is the substance of the audit. A green suite proves what its assertions inspect — nothing more.

### 2(a) `test_actor_attribution_is_persisted` — does not test through the HTTP API

**Claim under review:** the test constructs a `PostgresUnitOfWork` directly, does `client_agg.__dict__['created_by'] = uid`, and never traverses a route.

**Verification of the claim — CONFIRMED.** Read `tests/integration/app/test_api_security_and_transactions.py:253-289`:

- Signature is `async def test_actor_attribution_is_persisted(session_factory)` — **no `client_transport`, no `AsyncClient`, no `Authorization` header, no `/api/v1/...` path.**
- `PostgresUnitOfWork(tenant_id=tid, user_id=uid)` instantiated directly (line 256).
- `create_repository(uow.session, Client, actor_id=uid)` called directly (line 258).
- Line 269 `client_agg.__dict__["created_by"] = uid` injects the value into the dataclass `__dict__` before `save()`.
- The only read-back is line 281 `SELECT created_by, created_at FROM app.clients ...`.

So the name is accurate about *what is persisted* but misleading about *what is proven*: nothing here exercises the API actor path (`build_unit_of_work`, `backend/platform/database/uow_dependency.py:29-45`), the JWT claim, or `get_tenant_context`. A regression in `create_client` (`backend/app/router.py:91-101`) would not fail this test.

**Empirical determination — is `created_by` sourced from `actor_id` or the injected field?**
Probe: `/tmp/p06f/probe.py` — four variants, each actor deliberately distinct so provenance is unambiguous (seeded `uid` = `fd3b4035-…`, injected marker `alt` = `602e5a3b-…`).

| Variant | Repository `actor_id` | `__dict__['created_by']` | Persisted `created_by` | Conclusion |
|---|---|---|---|---|
| A1 | `None` | `alt` | `602e5a3b…` (**alt**) | **Injection alone populates the column.** Test still passes with `actor_id` removed entirely. |
| A2 | `uid` | absent | `fd3b4035…` (`uid`) | The production path *does* work. |
| A3 (as written) | `uid` | `uid` | `fd3b4035…` (`uid`) | Ambiguous by construction — both sources agree. |
| A4 (**decisive**) | `uid` | `alt` | `602e5a3b…` (**alt**) | **The manually injected field WINS over the repository's `actor_id`.** |

**Mechanism.** `_map_aggregate_to_columns` (`backend/platform/database/postgres_repository.py:321-337`) copies every non-underscore key of `aggregate.__dict__`, so `created_by` passes straight through. `_apply_actor_attribution` (lines 158-174) then does `cols.setdefault("created_by", actor)` — a `setdefault`, which **cannot overwrite** the injected key. Repository attribution is silently shadowed.

**Verdict 2(a): FAIL — the test does not prove what its name claims.** Three independent defects in one test:

1. **Not an API test.** The actor never crosses the HTTP boundary, so the JWT → `TenantContext` → `build_unit_of_work` chain is untested by the test that exists to test it.
2. **The assertion is satisfiable without the production mechanism.** Variant A1 proves that deleting `actor_id=uid` from line 258 leaves the test green; the asserted value comes from the line-269 injection.
3. **Additional masking discovered:** the DB-side defense is dead. `app.require_user_id()` is declared `SECURITY DEFINER` (`backend/migrations/ddl/canonical_schema_bootstrap.sql:97-115`), so `current_setting('app.current_user_id')` resolves inside the function's own `SET search_path = pg_catalog, pg_temp` and reads `NULL` rather than the bound value. A column-level attribution trigger therefore cannot independently populate `created_by`. Application-side `actor_id` is the **only** live source — and this test does not verify it.

> A2 shows the production path *is* correct today. The finding is about **evidence**, not a live defect: the suite would not detect the regression it purports to guard.

---

### 2(b) `test_tenant_context_cleared_after_uow` — cannot detect a real leak

**Claim under review:** the test checks a *new* session, not the same connection; with `NullPool` + `set_config(..., false)` a leaked context can never be observed.

**Verification — CONFIRMED, for a stronger reason than stated.** Read `tests/integration/app/test_api_security_and_transactions.py:296-310`:

```python
async with uow:                                    # binds, then commits
    ...
async with session_factory() as session:           # <-- a DIFFERENT, brand-new connection
    cleared = (await session.execute(text("SELECT app.current_tenant_id()"))).scalar()
assert cleared is None
```

Under `backend/database.py:14-18` the engine is `NullPool` — a closed session is a **real TCP disconnect**, so the new session cannot by construction see anything the old one left. The assertion is **true regardless of whether `PostgresUnitOfWork` ever clears anything**: deleting every `app.clear_session()` call from `postgres_uow.py` (lines ~156, ~209, ~216) would leave this test green.

**Empirical determination.** Probe `/tmp/p06f/probe_b2.py` (+ B4 in `probe.py`):

| Probe | Setup | Observation |
|---|---|---|
| B2-forced | `app.bind_session` inside txn, `COMMIT`, same physical connection | `current_tenant_id()` = **None** after commit |
| B2-leak | force `set_config('app.current_tenant_id', …, false)` (session-level), release to pool, **re-checkout same physical connection** | leaked value **still visible** (`7da4e440…`) |
| B3 | session-scoped set, then `app.clear_session()` | **None** — clearing works |
| B4 | exactly what the test does (`NullPool`, fresh session) | **None** |

**Analysis.** Two independent reasons the test cannot fail:
1. `bind_session` uses `set_config(..., true)` — **transaction-scoped** (`canonical_schema_bootstrap.sql:53-56`). The binding evaporates at `COMMIT`, before the UoW ever reaches `clear_session()`.
2. `NullPool` means the post-UoW session is a different backend process, observing the server default (`''`) regardless.

Probe B2-leak proves a leak *is* observable on a pooled connection when context is left session-scoped — i.e. **the test's method is incapable of the detection it implies**, not that leaks are impossible. Connection hygiene (`.clear_session()` using `false`) is only meaningfully exercised under a **pooled** engine with reuse asserted on the **same backend PID**; neither condition is present.

**Verdict 2(b): FAIL — the test cannot detect a real leak.** It asserts a tautology. A correct test must (i) reuse the same physical connection (pooled engine, `pool_size=1`) and (ii) assert on `pg_backend_pid()` or a session-scoped binding, not a fresh `NullPool` checkout.

---

### 2(c) Outbox rollback — is ANY test exercising "fails AFTER an event is staged"?

**Verification — NO such test exists.** Exhaustive search of `stage_event` call sites in the test tree:

| File:line | Context |
|---|---|
| `tests/integration/database/test_repositories_and_uow.py:49` | Success path only — immediately followed by `await uow.commit()` (line 50) |
| `tests/target/test_outbox_and_dedup.py:37-54` | `OutboxProducer.stage_event` — in-memory producer API, not `PostgresUnitOfWork`; no transaction, no rollback |

The only rollback test (`tests/integration/database/test_repositories_and_uow.py:61-92`, `test_uow_rollback_on_exception`) raises `ValueError` at line 83 **before any `stage_event`** — so it proves aggregate rollback, **not** outbox rollback. And `test_outbox_event_committed_atomically_with_aggregate` (`test_api_security_and_transactions.py:317-351`) asserts only `event_count >= 1` — the success path.

**Consequence.** `PostgresUnitOfWork.rollback()` (`backend/platform/database/postgres_uow.py`) clears `self._staged_events` **in Python memory only**. If a failure occurs *during* `commit()` — after the `INSERT INTO outbox.outbox_events` executes but before `session.commit()` — the database rollback is what protects atomicity, and **no test asserts it**.

**Empirical determination.** Probe `probe_c` in `/tmp/p06f/probe.py`: save aggregate + `stage_event` + `raise RuntimeError`:

```
outbox rows after rollback    = 0
aggregate rows after rollback = 0
VERDICT: outbox rollback CORRECT; aggregate rollback CORRECT
```

The **behaviour is correct today, but untested**. A future change that moved the outbox `INSERT` outside the transaction, or committed the session early, would not be caught by the 90-test suite.

**Verdict 2(c): FINDING — coverage gap (behaviour correct, assertion absent).** HIGH priority for a P0.6-F gate: "outbox remains atomic with the business transaction" is an explicit stated requirement (`test_api_security_and_transactions.py:11`) and only its easy half (both-present) is asserted, never its hard half (both-absent).

---

### 2(d) Persisted DB columns vs echoed API responses

**Methodology.** A test is **DB-asserting** only if it issues SQL (or an equivalent catalog/repository read-back through a session) and asserts on values *read from the database*. **Response-echoing** if its only business assertions are on `resp.json()`. Neither (pure unit tests on in-memory objects, structural/config assertions) is classified separately.

**Critical structural fact.** Every API response is built from the **in-memory aggregate**, not a read-back. `_client_response(client)` / `_deal_response(deal)` (`backend/app/router.py:44-73`) serialise the object the service just mutated. So `resp.json()["full_name"] == "Сергей Кузнецов"` proves only that the request was deserialised and re-serialised — **it does not prove a row exists**.

#### Enumeration of the 90 tests by evidence class

**Class D — DB-asserting (SQL read-back / catalog / repository read-back): 38**

| Suite | Tests |
|---|---|
| app (10) | `test_api_write_then_read_roundtrip` · `test_tenant_a_cannot_read_tenant_b_records` · `test_unbound_session_cannot_read_tenant_scoped_rows` · `test_failed_operation_rolls_back` · `test_actor_attribution_is_persisted`¹ · `test_tenant_context_cleared_after_uow`¹ · `test_outbox_event_committed_atomically_with_aggregate` · `test_client_api_persists_to_postgres` · `test_deal_api_persists_to_postgres` · `test_accounting_posting_api_persists_to_postgres` |
| app (1, weak) | `test_auth_token_no_db_write` — negative-only ("no row written") |
| database (27) | `test_canonical_extensions_installed` · `test_canonical_schemas_exist` · `test_canonical_relations_count` · `test_audit_partitions_exist` · `test_outbox_partitions_exist` · `test_consumer_deduplication_idempotency` · `test_consumer_deduplication_isolation_across_consumers` · `test_outbox_claim_batch_skip_locked` · `test_outbox_retry_and_dead_letter_quarantine` · `test_uow_transactional_commit` · `test_uow_rollback_on_exception` · `test_optimistic_concurrency_conflict` · `test_soft_delete_and_retrieval` · `test_all_aggregate_registry_mappings_resolve_valid_tables` (×6 params) · `test_rls_enabled_and_forced_on_domain_tables` · `test_cross_tenant_read_isolation` · `test_cross_tenant_write_isolation` · `test_unbound_session_denies_access` · `test_audit_records_automatically_generated` · `test_audit_record_immutability_enforced` |
| target (0) | — |

¹ DB-asserting but **evidence-defective** — see 2(a) / 2(b).

**Class R — response-echoing only: 6 (all `tests/target/test_api_routes.py`)**

| Test | Evidence |
|---|---|
| `test_healthz_endpoint` | static JSON |
| `test_auth_token_issuance` | JWT claims echoed |
| `test_tenant_auth_enforcement_and_unauthorized_rejection` | 401 shape only |
| `test_crm_and_deal_api_lifecycle` | `client_data["full_name"]`, `deal_data["agreed_price"]`, `advance_res.json()["current_stage"]` — all echo the in-memory aggregate; **no SQL** |
| `test_accounting_postings_api_balanced_and_unbalanced` | `balanced_res.json()["total_debit"]` echoed; only the 422 half is a real invariant |
| `test_ai_tool_execution_api_and_legal_gate` | `status`, `approval_id` echoed; no DB read |

**Class U — unit / in-memory / structural: 46**

| Suite | Tests |
|---|---|
| target (26) | `test_autonomy_evaluator_levels_and_l5_ban` · `test_legal_gates_fail_closed_on_d10_and_d16` · `test_ai_orchestration_human_approval_gates_g1_g5` · `test_client_service_lifecycle`² · `test_accounting_service_balanced_transaction`² · `test_audit_record_quarterly_partitioning` · `test_ck_audit_action_type_constraint` · `test_ck_audit_actor_attribution_constraint` · `test_audit_recorder_and_context_recording` · `test_aggregate_optimistic_concurrency_vc1` · `test_soft_delete_semantics` · `test_deal_stage_transition_invariants` · `test_double_entry_balance_invariant` · `test_idempotency_store_reservation_and_completion` · `test_idempotency_payload_hash_conflict` · `test_outbox_event_composite_pk_and_partitioning` · `test_outbox_producer_gapless_sequencing_and_dedup` · `test_outbox_publisher_exponential_backoff_and_dlq` · `test_consumer_dedup_store_idempotency` · `test_complete_rp_principle_coverage` · `test_import_and_verify_all_rp_mapped_aggregates` · `test_actor_attribution_validation` · `test_jwt_tenant_token_verification` · `test_dependency_rejects_header_override` · `test_sqlstate_42501_classification` · `test_secrets_envelope_encryption` |
| database (20) | *(all 47 database tests are DB-asserting; see Class D)* |
| app (0) | — |

² `InMemoryRepository` + `InMemoryUnitOfWork` — no Postgres.

**Summary of the evidence mix (90 tests):**

| Class | Count | Share |
|---|---:|---:|
| DB-asserting (real SQL read-back) | **38** | 42% |
| Response-echoing only | **6** | 7% |
| Unit / in-memory / structural | **46** | 51% |

**Verdict 2(d): PARTIAL.** The PostgreSQL-facing suites (`integration/app` + `integration/database` = 58 tests) are genuinely DB-asserting; that is the strong part of the suite and should be credited. But **51% of the 90 tests never touch a database**, and two of the six `test_api_routes.py` tests (`test_crm_and_deal_api_lifecycle`, `test_accounting_postings_api_balanced_and_unbalanced`) present as API persistence evidence while asserting only an echo of the in-memory aggregate. Counting all 90 as "P0.6-F API/DB verification" overstates coverage roughly twofold.

---

## 3. Table — tests that do not prove what their name claims

| # | Test | Name claims | What it actually proves | Verdict |
|---|---|---|---|---|
| 1 | `app::test_actor_attribution_is_persisted` | Actor attribution populated **via the API** | A hand-injected `__dict__` value reaches a column; repository `actor_id` is shadowed (`setdefault`) and would be green if removed (probe A1/A4) | **MISLEADING — FAIL** |
| 2 | `app::test_tenant_context_cleared_after_uow` | Tenant context cleared after UoW | That a brand-new `NullPool` connection has no tenant set — a tautology; cannot detect a leak (probe B2) | **TAUTOLOGY — FAIL** |
| 3 | `app::test_outbox_event_committed_atomically_with_aggregate` | Outbox **atomic** with the business txn | Only "both present"; the "both absent" half is never tested (`>= 1`) | **HALF-VERIFIED** |
| 4 | `db::test_uow_rollback_on_exception` | UoW rolls back all changes | Aggregate rollback only; raises *before* `stage_event`, so outbox staging rollback is untested | **PARTIAL** |
| 5 | `target::test_crm_and_deal_api_lifecycle` | API lifecycle persisted | Response echo of the in-memory aggregate; **no SQL read-back** | **RESPONSE-ECHOING** |
| 6 | `target::test_accounting_postings_api_balanced_and_unbalanced` | Balanced/unbalanced postings enforced **and persisted** | Balanced half is an echo; only the 422 half exercises a real invariant | **RESPONSE-ECHOING (partly real)** |
| 7 | `target::test_soft_delete_semantics` | Soft-delete semantics under Postgres | In-memory aggregate semantics | **UNIT-ONLY** |
| 8 | `target::test_aggregate_optimistic_concurrency_vc1` | VC-1 optimistic concurrency | In-memory version guard (`db::test_optimistic_concurrency_conflict` is the real one) | **UNIT-ONLY** |
| 9 | `target::test_outbox_publisher_exponential_backoff_and_dlq` | Publisher backoff + DLQ | In-memory producer (`db::test_outbox_retry_and_dead_letter_quarantine` is real) | **UNIT-ONLY** |
| 10 | `target::test_client_service_lifecycle`, `test_accounting_service_balanced_transaction` | Application service lifecycle | `InMemoryRepository` + `InMemoryUnitOfWork` — no Postgres | **IN-MEMORY** |
| 11 | `app::test_tenant_a_cannot_read_tenant_b_records` | Cross-tenant qualify blocked | Accepts `in (404, 422)` — 422 is a *validation* status; would pass even if the tenant check were absent | **LOOSE ORACLE** |
| 12 | `db::test_all_aggregate_registry_mappings_resolve_valid_tables` | Every aggregate maps to a valid table | Table existence only; no column-level or round-trip correctness | **STRUCTURAL (×6 params)** |
| 13 | `target::test_audit_records.py` (`quarterly_partitioning`, `ck_*`) | Audit partitions/constraints enforced | Name-parsing of DDL / in-memory registry; `db::test_audit_*` are real | **UNIT-ONLY** |
| 14 | `target::test_idempotency.py` (×2) | Idempotency store semantics | In-memory store; no `consumer_dedup` table involved | **UNIT-ONLY** |

**Pattern.** Mislabelling is systematic in `tests/target/` and isolated in `tests/integration/`. The integration suites are honest; the target suite carries unit-level names that read as integration-level guarantees. Any report aggregating "90 tests passed" as API/persistence evidence commits a **category error**.

---

## 4. Findings register

| ID | Severity | Finding | Evidence |
|---|---|---|---|
| **F-01** | **HIGH** | Actor-attribution test does not traverse the API; its assertion is satisfied by a hand-injected field that shadows the production mechanism. Stays green if `actor_id` is deleted. | §2(a); probe A1/A4; `postgres_repository.py:158-174` (`setdefault`), `:321-337` |
| **F-02** | **HIGH** | Tenant-context-cleared test is a tautology (fresh `NullPool` connection); cannot detect a leak. | §2(b); probe B2; `database.py:14-18`; `canonical_schema_bootstrap.sql:53-56` |
| **F-03** | **HIGH** | No test covers outbox rollback (fail after staging). Behaviour correct today, unprotected against regression. | §2(c); probe C; `postgres_uow.py` `rollback()` |
| **F-04** | **MEDIUM** | 46/90 tests (51%) never touch a database; 6 more only echo API responses. "90 passed" ≠ 90 DB/API guarantees. | §2(d) |
| **F-05** | **MEDIUM** | `app.require_user_id()` / `app.current_user_id()` are `SECURITY DEFINER` → read `NULL`; DB-side actor defense is dead, leaving application `actor_id` as the sole source — which 2(a) fails to verify. | `canonical_schema_bootstrap.sql:97-115`, `:390-403` |
| **F-06** | **MEDIUM** | App-suite `autouse` teardown issues `DELETE FROM outbox.outbox_events` with **no tenant filter** — destroys other tenants' outbox rows in the shared dev DB; combined-run stability depends on it. | `test_api_security_and_transactions.py:36-44`, `test_api_postgres_persistence.py:27-35` |
| **F-07** | **LOW** | `test_tenant_a_cannot_read_tenant_b_records` accepts `422` as "cross-tenant blocked" — 422 is validation, not authorization. | `test_api_security_and_transactions.py:160-162` |
| **F-08** | **LOW** | Two modules use plain `@pytest.fixture` for **async** fixtures (`test_api_security_and_transactions.py:31,47`) instead of `pytest_asyncio.fixture`; works only because `asyncio_mode=auto`. Fragile. | `pytest.ini` |

---

## 5. Answers to the four evidence questions

| # | Question | Answer |
|---|---|---|
| **a** | Does the actor test go through HTTP? Is `created_by` from `actor_id` or the injected field? | **No HTTP — claim confirmed.** Empirically the **injected field wins** (A4: injected `alt` beat repo `actor_id=None`). `created_by` would also populate with the line removed *if `actor_id` is present* (A2), but the test would pass **even with `actor_id` deleted** (A1). **Verdict: FAIL.** |
| **b** | Can a leaked context ever be observed by this test? | **No — structurally impossible.** `NullPool` = real disconnect; `bind_session` is transaction-scoped and expires at `COMMIT`. A **pooled** reused connection *does* expose a session-level leak (B2-leak). **Verdict: cannot detect a real leak. FAIL.** |
| **c** | Any outbox-rollback test? | **None.** Only the success path. Rollback verified to *work* empirically (0 rows) but no test asserts it. **Verdict: coverage gap.** |
| **d** | DB-asserting vs response-echoing? | **38 DB-asserting (42%), 6 response-echoing (7%), 46 unit/in-memory/structural (51%)** — enumerated in §2(d). **Verdict: half DB evidence, not 90.** |

---

## 6. Final verdict

**Reproducibility: PASS.** 90/90 passed in all three combined repetitions and in every isolated repetition — 0 failures, 0 skips, 0 errors, 0 order dependence. Reported counts are **independently confirmed**.

**Evidence quality: FAIL as "P0.6-F acceptance evidence".** Three of the seven headline guarantees in `test_api_security_and_transactions.py` are not actually proven:

- actor attribution — wrong layer, assertion satisfiable without the mechanism (F-01);
- connection hygiene — tautological assertion (F-02);
- outbox atomicity — only the trivial half (F-03).

The genuine strength is the **`tests/integration/database/` layer (47 tests)**: real SQL, RLS behaviour, catalog verification, dedup, DLQ, concurrency — credible evidence of PostgreSQL persistence. The API layer is credible for *existence* of rows (`SELECT 1 …`) but does not verify *column values* except in `test_api_write_then_read_roundtrip`.

**Overall: CONDITIONAL FAIL on evidence quality; GREEN on reproducibility.** Passing the suite is necessary but not sufficient for P0.6-F acceptance. Recommended minimum remediation (out of scope for this read-only audit): (1) rewrite 2(a) to go through `AsyncClient` and assert with `actor_id` removed; (2) rewrite 2(b) with `pool_size=1` asserting on the same `pg_backend_pid()`; (3) add a stage-then-fail outbox test asserting `count(*) = 0`; (4) reclassify `tests/target/` names or add DB read-backs to the two API lifecycle tests; (5) tenant-scope the `DELETE FROM outbox.outbox_events` teardown.

---

## Appendix — reproduction commands

```bash
cd /home/xiag/real-estate-os
export PYTHONPATH=/home/xiag/real-estate-os:/home/xiag/real-estate-os/backend

# Step 1 (each ×3, plus combined ×3)
venv/bin/python -m pytest tests/integration/app/ -q
venv/bin/python -m pytest tests/integration/database/ -q
venv/bin/python -m pytest tests/target/ -q
venv/bin/python -m pytest tests/integration/app/ tests/integration/database/ tests/target/ -q

# Step 2 probes (outside the repo; no repo files touched)
venv/bin/python /tmp/p06f/probe.py      # (a) provenance A1-A4, (b) B2-B5, (c) outbox rollback
venv/bin/python /tmp/p06f/probe_b2.py   # (b) forced pooled-connection reuse
```

Probe scripts create throwaway tenants named `Probe <hex>` and delete them (plus their clients / outbox / audit rows) in a `finally` block; run output confirmed `Cleaned up 3 probe tenant(s)`. Working-tree dirty-file count was 315 before and after the audit.
