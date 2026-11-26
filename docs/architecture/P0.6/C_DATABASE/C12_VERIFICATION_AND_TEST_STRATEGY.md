# C12 — Verification and Test Strategy

**Package:** P0.6-C — Database Architecture
**Artifact:** C12
**Package ID:** `pkg-database-002`
**Phase:** P0.6-C
**Status:** PROPOSED — SPECIFIED, NOT EXECUTED
**Baseline:** `faabf30fe6fead08088f83ba971ba4d154b3e109`
**Engine:** PostgreSQL 17.x
**R1 Remediation:** 2026-11-22 — see R1_REMEDIATION_REPORT.md

---

## 1. Position statement

No database has been created. No DDL in this package has ever been parsed by a server, let alone executed. No constraint, policy, trigger, partition or function has been exercised. Any statement anywhere in Package C about runtime behaviour is therefore a **prediction**, and this artifact exists to make that unambiguous and to define exactly what would convert prediction into evidence.

The pre-R1 version of this document said the right thing in §1 ("database correctness cannot be verified by documentation alone") while C16 §3 claimed "COMPLETE & VERIFIED" (finding PC-TH-03). R1 removes the contradiction by introducing a four-level status vocabulary that every artifact must use (§2), and by specifying the executable test catalogue that a second review must run (§3–§8).

---

## 2. Status vocabulary (normative)

| Status | Meaning | Who may award it | Evidence required |
|---|---|---|---|
| `DOCUMENTED` | The subject is described in prose. Nothing is precisely specified. | Any author | The document itself |
| `SPECIFIED` | Precise, checkable specification exists (DDL, policy, test, constraint) but has never been run. | Any author | The specification, plus a statement that it is unexecuted |
| `REVIEWED` | An **independent** reviewer has examined the specification against its source baselines and recorded findings. | Only the independent reviewer | A review artifact with finding IDs and verdict |
| `EXECUTION_VERIFIED` | The behaviour has been observed on a real PostgreSQL instance, with captured output. | Only an execution evidence record | Command, full output, exit code, SQLSTATE where relevant, server version, timestamp, and the database identity |

Rules:

1. `REVIEWED` does **not** imply `EXECUTION_VERIFIED`. The pre-R1 package was REVIEWED and returned FAIL.
2. Documentation cannot award `EXECUTION_VERIFIED` — only a captured execution can.
3. `EXECUTION_VERIFIED` is per-behaviour, not per-document. A document containing twelve behaviours can be `EXECUTION_VERIFIED` for three of them.
4. A behaviour that fails its test is `EXECUTION_FAILED` and must be reported, never re-labelled.

### 2.1 Current status of every Package C artifact after R1

| Artifact | Specification status | Execution status |
|---|---|---|
| C00 mandates | DOCUMENTED | n/a (owner input) |
| C01 overview | SPECIFIED | not executed |
| C02 schema/namespace | SPECIFIED | not executed |
| C03 aggregate persistence | SPECIFIED | not executed |
| C04 tenancy & RLS | SPECIFIED | not executed |
| C05 relationships & integrity | SPECIFIED | not executed |
| C06 indexes & constraints | SPECIFIED | not executed |
| C07 hybrid extracted data | SPECIFIED | not executed |
| C08 transactional outbox | SPECIFIED | not executed |
| C09 audit & compliance | SPECIFIED | not executed |
| C10 bootstrap | SPECIFIED | not executed |
| C11 security model | SPECIFIED | not executed |
| C13 ADRs | SPECIFIED (each ADR carries NOT-EXECUTED verification criteria) | not executed |
| C15 Package D handoff | SPECIFIED | not executed |
| C16 RP traceability | SPECIFIED | not executed |
| C17 diagrams | DOCUMENTED | n/a |
| C18 invariant matrix | SPECIFIED (71/71 classified) | not executed |

Nothing in Package C is `REVIEWED` after R1: the R1 pass is an author remediation, and the only independent review to date (`ev-018`) reviewed the pre-R1 package and returned FAIL.

---

## 3. Execution environment requirements

Every test below must run against a **disposable** PostgreSQL 17 instance that is created for the test run and destroyed after it. Non-negotiable constraints:

1. Never against staging or production (`block-002`/`block-003` prohibit it; owner authorisation for R1 prohibits any DB contact at all).
2. Server version recorded exactly (`SHOW server_version`), because `pg_policies` semantics and partition behaviour vary by minor version.
3. Session `TimeZone` recorded; partition bounds in this package are written with explicit `+00`, so a non-UTC session must not change results.
4. Extensions recorded (`\dx`), because `pg_trgm`, `pgcrypto`, `btree_gist` and `uuid-ossp` are all required.
5. Roles created as specified — an RLS test run as a superuser proves nothing, and must be labelled `INVALID` if it happens.
6. Every test captures: command text, full output, exit code, `SELECT current_user`, `SHOW server_version`, timestamp.
7. The instance must be destroyed; leftover state must be reported.

Evidence file naming for the second review: `evidence/T<nn>_<name>.log` plus `evidence/T<nn>_<name>.meta` (version, exit code, timestamps, database oid).

---

## 4. T1 — Bootstrap reproducibility

| Step | Action | Pass condition |
|---|---|---|
| T1.1 | Run the full bootstrap of C10 on an empty database inside a single transaction (`psql -v ON_ERROR_STOP=1 --single-transaction`) | exit 0, no `ERROR:` lines |
| T1.2 | Re-run the identical script on the already-bootstrapped database | exit 0; no object created twice; no `42501`; policies converged to exactly one permissive + one restrictive per table |
| T1.3 | Run C10's verification queries (V-series) | every assertion returns the expected count |
| T1.4 | Count `pg_policies` per tenant-scoped table | exactly 2 (`tenant_isolation_allow`, `tenant_isolation_hard`) for each table carrying `tenant_id`; and the matching pair on `audit.audit_records` and `outbox.outbox_events` |
| T1.5 | Count tables with `relrowsecurity AND relforcerowsecurity` | equals the number of tables carrying `tenant_id` |
| T1.6 | Raw `CREATE POLICY` failure on second run | must be handled by `DROP POLICY IF EXISTS` — prove by grepping the log for absence of `already exists` errors |
| T1.7 | Failure-injection: deliberately break step 7 mid-way | the whole transaction rolls back; `\dt` shows zero `app` tables afterwards |

**Pre-R1 state:** T1 could not even be attempted — the bootstrap contained a corrupted literal (PC-OS-10) and referenced a `public.tenants` table that was never defined (PC-TH-04).
**Post-R1:** specified; **not executed**.

---

## 5. T2 — Tenancy scenarios (the six mandatory cases)

Each scenario must be executed as `app_runtime`, never as superuser or a table owner. Expected outcomes below are the **post-R1** semantics (fail-closed is loud, per C04 §3).

| # | Scenario | SQL shape | Expected outcome |
|---|---|---|---|
| T2.1 | Intra-tenant read/write | `app.bind_session(tenant_A, user_A, 'USER'); INSERT …; SELECT …` | insert succeeds; select returns the inserted row |
| T2.2 | Cross-tenant read isolation | bind tenant A; `SELECT count(*) FROM app.deals` while tenant B rows exist | returns only A's rows; B invisible, no error |
| T2.3 | Cross-tenant write injection | bind tenant A; `INSERT … (tenant_id) VALUES (tenant_B)` | **SQLSTATE 42501** `new row violates row-level security policy` (not 23514 — PC-TS-08) |
| T2.4 | Missing context fail-safe | connect as `app_runtime`, no `bind_session`, `SELECT` | **SQLSTATE 42501** raised by `app.require_tenant_id()` — a hard error, not 0 rows. This is the post-R1 change to B09 scenario 4 and is deliberate: silence is not safe. |
| T2.5 | Independent realtor isolation | personal tenant S writes; agency tenant AG reads | AG sees 0 rows of S; both use the same policy pair |
| T2.6 | Pooled connection reuse | N concurrent sessions alternating tenants on a transaction-pooled connection | zero cross-tenant rows; prove by tagging each row with its tenant and asserting every result set contains exactly one distinct `tenant_id` |

Additional mandatory negative tests born from the R1 findings:

| # | Test | Expected |
|---|---|---|
| T2.7 | `UPDATE app.deals SET tenant_id = tenant_B` under tenant A | 42501 |
| T2.8 | `DELETE FROM app.deals` as `app_runtime` | 42501 `permission denied` (DELETE revoked — PC-TS-07) |
| T2.9 | `SELECT * FROM audit.audit_records` as `app_runtime` under tenant A | only tenant A rows (audit RLS — PC-TS-02) |
| T2.10 | `SELECT * FROM outbox.outbox_events` as `app_runtime` under tenant A | only tenant A rows (PC-TS-03) |
| T2.11 | `UPDATE outbox.outbox_events SET status='PUBLISHED'` as `app_runtime` | 42501 (column/role not granted) |
| T2.12 | `SELECT outbox.claim_batch(10,30)` as `app_runtime` | 42501 (EXECUTE not granted; PC-TS-04) |
| T2.13 | `SELECT outbox.claim_batch(10,30)` as `outbox_publisher` | returns rows across ≥ 2 tenants, sets `claimed_at`/`claimed_by`/`locked_until` |

**Pre-R1 state:** T2.1, T2.2, T2.5 could not pass as specified — the policy set had zero permissive policies and default-denied everything (PC-TS-01). T2.4 expected 0 rows. T2.3 expected the wrong SQLSTATE.
**Post-R1:** specified; **not executed**.

---

## 6. T3 — Outbox crash matrix

Fault injection is done by killing the worker process between explicit steps, or by simulating with `pg_terminate_backend` on the worker's connection.

| # | Crash point | Expected resulting state | Expected recovery |
|---|---|---|---|
| T3.1 | Before claim | row `PENDING`, `attempts = 0` | next poll claims it |
| T3.2 | After claim, before publish | row `PROCESSING`, lease set, `attempts` **unchanged** | after `locked_until` passes, `T3.4` reclaims it; no event lost (PC-OS-04) |
| T3.3 | After publish, before status update | row `PROCESSING`, message already delivered | reclaim re-delivers → **at-least-once**; consumer must dedupe (documented, not a defect) |
| T3.4 | Expired-lease sweep | reclaim query returns the row, `claimed_by` changes | event published exactly once more |
| T3.5 | Failure path | `attempts` increments, `next_attempt_at` set with backoff | row not re-claimed before `next_attempt_at` |
| T3.6 | Max attempts | `attempts = 5` → row moves to `outbox_dead_letter`, `status = 'DEAD_LETTER'` in one transaction | replay function can re-enqueue |
| T3.7 | Duplicate producer insert | second insert with the same `event_id` inserts 0 rows in `event_dedup` and skips the outbox insert | exactly one event row (PC-OS-05) |
| T3.8 | Concurrent producers, same aggregate | N parallel transactions emit for one aggregate | `aggregate_seq` is 1..N with no gaps and no duplicates (PC-OS-06) |
| T3.9 | Both CHECK constraints | `status='PROCESSING'` with NULL `locked_until` rejected; `status='PUBLISHED'` with NULL `published_at` rejected | 23514 |
| T3.10 | Partition legality | `INSERT` into `outbox_events` succeeds; `\d outbox.outbox_events` shows PK `(occurred_at, event_id)`; an attempted `UNIQUE(event_id)` fails with the documented server error | proves PC-OS-05's premise rather than asserting it |

**Pre-R1 state:** T3.2 would have lost the event permanently and the document claimed automatic failover (PC-OS-04).
**Post-R1:** specified; **not executed**.

---

## 7. T4 — Constraint and invariant conformance

| # | Test | Pass condition |
|---|---|---|
| T4.1 | Table coverage: every table named in C03 exists in the bootstrapped database | set difference is empty |
| T4.2 | FK coverage: every FK target exists and is created earlier | no `42P01` / `42830` during bootstrap |
| T4.3 | Partial unique indexes: `WHERE deleted_at IS NULL` index exists on each of the 21 soft-deletable aggregates' business keys | count matches the enumerated set |
| T4.4 | Soft-delete reuse: insert key K, soft-delete, insert K again | second insert succeeds; hard-delete then insert K also succeeds |
| T4.5 | Immutable ledger: `UPDATE app.ledger_entries` / `DELETE` as owner and as `app_runtime` | rejected by trigger and/or 42501 |
| T4.6 | Audit immutability: `UPDATE audit.audit_records` | rejected |
| T4.7 | Balance constraint: insert an unbalanced pair of posting legs | fails at COMMIT with the balance exception, not at statement time |
| T4.8 | Audit attribution: UPDATE a deal with `app.current_user_id` unset | rejected (guard), not silently NULL (PC-TS-05) |
| T4.9 | Audit PK indirection: UPDATE `app.deals` and `app.documents` (different PK names) | both audit rows are written with the correct `entity_id` (PC-TS-06) |
| T4.10 | 20 representative invariant spot checks drawn from C18 (one per classification tier, at least 12 `DATABASE_ENFORCED`, 4 `APPLICATION_ENFORCED` state-machine preconditions, all 4 `CROSS_DOMAIN_OR_PROCESS_ENFORCED`) | each raises the invariant-specific error |

**Pre-R1 state:** T4.8 and T4.9 were impossible — the trigger dereferenced a non-existent `id` column (PC-TS-06).
**Post-R1:** specified; **not executed**.

---

## 8. T5 — Performance smoke (advisory, non-blocking)

| # | Test | Pass condition |
|---|---|---|
| T5.1 | `EXPLAIN (ANALYZE, BUFFERS)` on a tenant-scoped list query | index scan using a `tenant_id`-leading index; no sequential scan on a table > 10k rows |
| T5.2 | Outbox poll query plan | uses the partial claimable / expired-lease index |
| T5.3 | JSONB containment query | uses the GIN index |

Performance is advisory: it cannot fail the architecture review, but a plan that ignores the tenant-leading indexes would indicate the index catalogue and the RLS predicate disagree.

---

## 9. What the second review must be given

For R1 to convert to `REVIEWED` and any part of it to `EXECUTION_VERIFIED`, the second review needs:

1. The eleven R1-modified artifacts plus C18.
2. `R1_REMEDIATION_REPORT.md` with the 40-finding disposition matrix.
3. An evidence directory containing T1–T4 outputs, each with the metadata listed in §3.
4. An explicit list of tests that were attempted and failed.

Without §9.3, the second review can only award `SPECIFIED` — which is exactly the state R1 is in today.

---

## 10. Honest summary

| Question | Answer |
|---|---|
| Has any PostgreSQL instance been created for Package C? | **No** |
| Has any DDL been executed? | **No** |
| Has any RLS policy been exercised? | **No** |
| Has the bootstrap been run? | **No** |
| Has the outbox crash matrix been run? | **No** |
| Is anything in Package C `EXECUTION_VERIFIED`? | **No** |
| What is the strongest true claim available? | Every behaviour is **SPECIFIED** and the specification is internally reconciled as of R1 |

## R1 Changes

- **PC-TH-03**: removed every "COMPLETE & VERIFIED" claim; introduced the four-level status vocabulary (§2) and applied it per artifact (§2.1).
- **PC-TS-08**: corrected scenario 3's expected SQLSTATE to 42501.
- **PC-TS-01/02/03/04/05/06, PC-OS-04/05/06/10**: added the negative tests (T2.7–T2.13) and the outbox crash matrix (T3.1–T3.10) that would prove or disprove each correction.
- **PC-PI-02/PC-TH-02**: T4.10 ties verification to C18's 71-invariant matrix.
- Added §3 environment constraints and §9 evidence contract so execution cannot be claimed without artifacts.
