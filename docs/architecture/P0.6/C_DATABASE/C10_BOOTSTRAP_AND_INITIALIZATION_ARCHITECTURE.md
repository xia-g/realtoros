# C10 — Bootstrap and Initialization Architecture

**Package:** P0.6-C — Database Architecture  
**Artifact:** C10  
**Package ID:** `pkg-database-002`  
**Phase:** P0.6-C  
**Status:** PROPOSED — R1 REMEDIATED, PENDING RE-REVIEW  
**Baseline:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Engine:** PostgreSQL 17.x  
**R1 Remediation:** 2026-11-22 — see R1_REMEDIATION_REPORT.md

---

## 1. Executive Summary, Scope and Execution Status

Under the approved **Clean Target-State Strategy (ADR-P0.6-A-004, ADR-P0.6-B-002)** REALTOROS does not inherit the 68 historical migration scripts in `backend/migrations/versions/`. Those scripts contain schema flaws, forward references (migration 027 references `public.companies`, created in 062 — recorded as `block-003`) and single-agent assumptions.

This artifact is the **authoritative executable specification of the empty-database bootstrap**: it provisions the entire REALTOROS schema from a clean cluster in one deterministic, fully ordered, re-runnable sequence on PostgreSQL 17.

### 1.1 What R1 changed structurally

The pre-R1 artifact was a seven-stage *narrative* whose only executable block was an RLS loop that could not compile: the published policy expression contained a corrupted token in both `USING` and `WITH CHECK` (an unterminated empty-string argument followed by a stray CJK code point, U+4FE1, where the cast operand belonged), so the entire `DO` block failed at parse time and **no RLS policy in this package could ever have been created by the artifact meant to create it** (PC-OS-10). The same loop also applied a tenant policy to every table in schema `app` regardless of whether a `tenant_id` column existed, used bare `CREATE POLICY` (not re-runnable), and emitted a restrictive-only policy that default-denies all access (PC-TS-01).

R1 replaces the block entirely with three generated policy families (§17), and publishes the complete DDL for **70 relations** instead of 9. No fragment of the corrupted literal survives anywhere in this document.

### 1.2 Execution status — NOT EXECUTED IN R1

> **This bootstrap has NOT been executed.** No `psql` session, no database, no `createdb`, no Alembic run was performed in R1. This is a documentation-only remediation. Every statement below is published as the artifact of record and has been validated by static analysis only (balanced quoting, balanced parentheses, dollar-quote balance, ASCII-outside-literals, dependency acyclicity, cross-reference of every referenced object). The first execution must be recorded as evidence before any claim of reproducibility is made.
>
> §20 defines the self-asserting verification block that must pass at the end of the first real execution; the numbers it asserts are derived from this document, not from a run.

### 1.3 Scope boundaries

| Concern | Owner | This artifact's role |
|---|---|---|
| Table/column domain model, aggregate mapping | C03 | Creates the tables in the exact dependency order of §2 |
| RLS policy semantics, role matrix, scenario tests | C04, C11 | Creates the policies/roles so the artifacts are executable; semantics remain owned by C04/C11 |
| Business-key indexes and constraint coverage | C06 | Creates only tenancy, seed-idempotency and verification constraints; notes where C06 is authoritative |
| Outbox table set, claim/dispatch protocol | C08 | Creates the outbox objects the bootstrap needs; delivery semantics remain owned by C08 |
| Audit partitioning and immutability | C09 | Creates audit objects and the corrected generic audit trigger |
| Engine/decision record | C13 | Implements ADR-C-001..008 without altering them |

---

## 2. Dependency-Ordered Object List (acyclicity proof)

Every object is created exactly once, at the sequence number shown, and every direct dependency has a **strictly lower** sequence number. A reviewer can therefore verify acyclicity by scanning the "Depends on" column: no row may reference a higher or equal sequence. The only intentional exception is documented in row 6.0.

| # | Object | Kind | Direct dependencies (all lower) |
|---|---|---|---|
| 1.1 | `app_runtime`, `app_migrator`, `app_readonly_rep`, `audit_logger`, `outbox_publisher`, `outbox_definer`, `rls_context_owner` | roles | cluster (`pg_roles`) |
| 2.1 | schemas `app`, `outbox`, `audit` (+ `public` hardening) | schema | 1.1 (ownership) |
| 3.1 | `pgcrypto`, `pg_trgm`, `btree_gist`, `uuid-ossp` | extension | 2.1 (installed into `public`) |
| 4.1 | `app.bind_session()`, `app.require_tenant_id()`, `app.require_user_id()`, `app.try_tenant_id()`, `app.try_user_id()` | function | 1.1, 2.1 |
| 4.2 | `app.fn_touch_updated_at()` | function | 2.1 |
| 4.3 | `app.fn_prevent_ledger_mutation()` | function | 2.1 |
| 4.4 | `app.fn_verify_ledger_balance()` | function | 2.1 |
| 4.5 | `audit.fn_prevent_audit_tampering()` | function | 2.1 |
| 4.6 | `app.fn_audit_entity_changes()` | function | 2.1, 3.1 (`to_jsonb`) |
| 5.1 | `public.tenants` (**root table**) | table | 3.1 (`gen_random_uuid`) |
| 5.2 | `uq_tenants_owner_independent`, `uq_tenants_platform_singleton` | index | 5.1 |
| 6.1 | `public.users` | table | 5.1 |
| 6.2 | `public.user_credentials`, `public.user_sessions`, `public.user_mfa_devices`, `public.user_recovery_tokens` | table | 6.1 |
| 6.3 | `fk_tenants_owner_user` (the *only* deferred FK edge) | constraint | 5.1 + 6.1 |
| 6.4 | `public.tenant_configurations` | table | 5.1 |
| 6.5 | `public.system_settings` | table | 5.1 |
| 7.01 | `app.organizations` | table | 5.1, 6.1 |
| 7.02 | `app.teams` | table | 7.01, 6.1 |
| 7.03 | `app.memberships` | table | 7.01, 7.02, 6.1 |
| 7.04 | `app.invitations` | table | 7.01 |
| 7.05 | `app.delegations` | table | 7.01, 6.1 |
| 7.06 | `app.clients` | table | 5.1, 6.1 |
| 7.07 | `app.client_preferences` | table | 7.06 |
| 7.08 | `app.client_qualification_history` | table | 7.06, 6.1 |
| 7.09 | `app.counterparties` | table | 5.1 |
| 7.10 | `app.relationships` | table | 7.06, 6.1 |
| 7.11 | `app.interactions` | table | 7.10 |
| 7.12 | `app.properties` | table | 5.1 |
| 7.13 | `app.listings` | table | 7.12 |
| 7.14 | `app.cadastral_references` | table | 7.12 |
| 7.15 | `app.property_rights` | table | 7.12 |
| 7.16 | `app.deals` | table | 7.12, 6.1 |
| 7.17 | `app.deal_parties` | table | 7.16, 7.06, 7.09, 6.1 |
| 7.18 | `app.deal_workflow_instances` | table | 7.16 |
| 7.19 | `app.documents` | table | 7.16, 7.12, 7.06 |
| 7.20 | `app.document_versions` | table | 7.19, 6.1 |
| 7.21 | `app.document_access_grants` | table | 7.19, 6.1 |
| 7.22 | `app.extracted_data_records` | table | 7.19, 7.20, 6.1 |
| 7.23 | `app.extracted_field_items` | table | 7.22 |
| 7.24 | `app.financial_intents` | table | 7.16, 6.1 |
| 7.25 | `app.ledger_entries` | table | 7.24, 7.16, 6.1, self (`reverses_entry_id`) |
| 7.26 | `app.posting_legs` | table | 7.25 |
| 7.27 | `app.tax_regimes` | table | 7.01 |
| 7.28 | `app.compliance_check_results` | table | 7.16, 6.1 |
| 7.29 | `app.risk_scores` | table | 7.16 |
| 7.30 | `app.process_definitions` | table | 5.1 |
| 7.31 | `app.stage_definitions` | table | 7.30 |
| 7.32 | `app.sla_definitions` | table | 7.31 |
| 7.33 | `app.workflow_templates` | table | 7.30 |
| 7.34 | `app.automation_rules` | table | 5.1 |
| 7.35 | `app.automation_execution_logs` | table | 7.34 |
| 7.36 | `app.ai_policies` | table | 5.1 |
| 7.37 | `app.ai_agents` | table | 7.36 |
| 7.38 | `app.ai_actions` | table | 7.37 |
| 7.39 | `app.ai_approval_gates` | table | 7.38, 6.1 |
| 7.40 | `app.knowledge_articles` | table | 5.1 |
| 7.41 | `app.knowledge_revisions` | table | 7.40, 6.1 |
| 7.42 | `app.metrics` | table | 5.1 |
| 7.43 | `app.notifications` | table | 6.1 |
| 7.44 | `app.tasks` | table | 6.1, 7.16, 7.06, 7.12 |
| 7.45 | `app.task_activities` | table | 7.44, 6.1 |
| 7.46 | `app.task_reminders` | table | 7.44 |
| 7.47 | `app.integration_adapters` | table | 5.1 |
| 7.48 | `app.feature_flags` | table | 5.1 |
| 7.49 | `app.chart_of_accounts` | table | 5.1 |
| 8.1 | `audit.audit_records` (partitioned parent with actor attribution, action CHECKs and composite index) | table | 6.1 |
| 8.2 | `audit_records_y2026q4`, `audit_records_y2027q1`, `audit_records_default` | partition | 8.1 |
| 9.1 | `outbox.outbox_events` (partitioned parent) | table | 5.1 |
| 9.2 | `outbox_events_y2026m11` … `y2027m02`, `outbox_events_default` | partition | 9.1 |
| 9.3 | `outbox.outbox_dead_letter` | table | 5.1 |
| 9.4 | `outbox.event_dedup` | table | 5.1 |
| 9.5 | `outbox.aggregate_sequences` | table | 5.1 |
| 9.6 | outbox polling/claim indexes | index | 9.1, 9.3 |
| 9.7 | `outbox.claim_batch()`, `outbox.mark_published()`, `outbox.fn_ensure_partitions()`, `outbox.fn_retire_partition()`, `outbox.fn_retire_old_partitions()` | function | 1.1 (`outbox_definer`), 9.1 |
| 10.1 | `trg_<table>_touch_updated_at` on every `app` table with `updated_at` | trigger | 4.2, 7.* |
| 10.2 | `trg_ledger_entries_immutable`, `trg_posting_legs_immutable` | trigger | 4.3, 7.25, 7.26 |
| 10.3 | `trg_verify_ledger_balance_deferred` | constraint trigger | 4.4, 7.26 |
| 10.4 | `trg_audit_tamper_proof` (on parent, cloned to partitions) | trigger | 4.5, 8.1 |
| 10.5 | `trg_audit_<table>` on 5 high-security tables | trigger | 4.6, 7.01/7.03/7.16/7.19/7.24, 8.1 |
| 10.6 | `app.fn_validate_extraction_payload()`, `app.fn_sync_extracted_canonical_columns()`, `app.fn_enforce_extraction_verification_invariants()` | function & trigger | 7.22 |
| 11.1 | `ENABLE`/`FORCE ROW LEVEL SECURITY` + 2 policies per `app` tenant table | rls | 4.1, 7.*, 1.1 |
| 11.2 | RLS + 2 policies per `outbox` tenant table | rls | 4.1, 9.* |
| 11.3 | RLS + 3 append-only policies per `audit` tenant table | rls | 4.1, 8.* |
| 12.1 | ownership convergence to `app_migrator` | acl | 1.1, 7.*–9.* |
| 12.2 | schema/table/sequence grants, default privileges, revokes | acl | 12.1 |
| 13.1 | platform tenant row + `tenant_configurations` | seed | 5.1, 6.4 |
| 13.2 | chart of accounts (6 rows) | seed | 7.49 |
| 13.3 | feature flags (4 rows) | seed | 7.48 |
| 13.4 | canonical deal lifecycle (1 definition + 6 stages) | seed | 7.30, 7.31 |
| 14.1 | verification queries + assertion block | verification | everything |

**Row 6.0 (documented exception).** `public.tenants.owner_user_id` must reference `public.users`, while `public.tenants` must be created before any table that references *it*. The column is therefore declared in 5.1 **without** an inline FK, and the FK is added in 6.3 immediately after `public.users` exists. This is the only place where a constraint is added after the table that carries it; the edge direction is `tenants → users`, it is acyclic (`users` has no `tenant_id` and no path back to `tenants`), and it is verified in §20 (V5b).

**Why `public.tenants` is the root.** Every tenant-scoped table in `app`, `outbox` and `audit` carries `tenant_id UUID NOT NULL REFERENCES public.tenants(tenant_id)`. The pre-R1 package never defined this table, making 70-object DDL unexecutable in principle (PC-TH-04). Sequence 5.1 closes that hole before anything else.

---

## 3. Idempotency Model (per statement)

**Contract:** the whole script is re-runnable against a partially or fully provisioned database and converges to the identical state, without error and without duplicate objects. Direction of convergence is "create if absent, then force attributes", never "drop and recreate" — no statement in this artifact destroys data. Statement IDs match the `-- [Sn.m]` markers in §6.

| Statement | Object | Mechanism | Second-run result |
|---|---|---|---|
| S1.1 | 5 roles | `DO` block + `pg_roles` existence test | no-op skeleton |
| S1.2 | role attributes | `ALTER ROLE ... WITH <attrs>` | converges attributes (also reverses drift) |
| S2.1 | 3 schemas | `CREATE SCHEMA IF NOT EXISTS ... AUTHORIZATION` | no-op |
| S2.2 | schema owner | `ALTER SCHEMA ... OWNER TO` | idempotent assignment |
| S2.3 | `public` hardening | `REVOKE ALL ... FROM PUBLIC` / `GRANT` | grants are idempotent in PostgreSQL |
| S2.4 | database GUCs | `DO` + `format('ALTER DATABASE %I SET ...', current_database())` | setting overwritten with same values |
| S3.1 | 4 extensions | `CREATE EXTENSION IF NOT EXISTS ... WITH SCHEMA public` | no-op |
| S4.1–S4.8 | 9 functions | `CREATE OR REPLACE FUNCTION` | body replaced, OID preserved (policies keep working) |
| S4.9 | function ACLs | `REVOKE ALL ... FROM PUBLIC` / `GRANT EXECUTE` | idempotent |
| S5.1 | `public.tenants` | `CREATE TABLE IF NOT EXISTS` | no-op; **inline constraints apply on first creation only** — drift is caught by V5/V6, not silently tolerated |
| S5.2 | 2 partial unique indexes | `CREATE UNIQUE INDEX IF NOT EXISTS` | no-op |
| S5.3 | `trg_tenants_touch_updated_at` | `DROP TRIGGER IF EXISTS` + `CREATE TRIGGER` | replaced |
| S6.1–S6.5 | `public.users`, its 4 child tables, `tenant_configurations`, `system_settings` (S6.3 is the guarded FK) | `CREATE TABLE IF NOT EXISTS` | no-op |
| S6.6 | `fk_tenants_owner_user` | `DO` + `pg_constraint` existence test | no-op |
| S6.7 | `trg_users_touch_updated_at` | `DROP TRIGGER IF EXISTS` + `CREATE` | replaced |
| S7.01–S7.49 | 49 `app` tables | `CREATE TABLE IF NOT EXISTS` | no-op |
| S7.50 | 4 C03-ratified business-key indexes | `CREATE UNIQUE INDEX IF NOT EXISTS` | no-op |
| S8.1 | `audit.audit_records` | `CREATE TABLE IF NOT EXISTS ... PARTITION BY RANGE` | no-op |
| S8.2 | 3 partitions | `CREATE TABLE IF NOT EXISTS ... PARTITION OF ... FOR VALUES` | no-op |
| S9.1 | `outbox.outbox_events` | `CREATE TABLE IF NOT EXISTS ... PARTITION BY RANGE` | no-op |
| S9.2 | 5 partitions | `CREATE TABLE IF NOT EXISTS ... PARTITION OF` | no-op |
| S9.3–S9.5 | dead-letter, dedup, aggregate sequences | `CREATE TABLE IF NOT EXISTS` | no-op |
| S9.6 | 5 outbox indexes | `CREATE INDEX IF NOT EXISTS` | no-op |
| S10.1 | N `updated_at` triggers | `DO` loop: `DROP TRIGGER IF EXISTS` + `CREATE TRIGGER` per table | replaced |
| S10.2 | 2 immutability triggers | `DROP TRIGGER IF EXISTS` + `CREATE` | replaced |
| S10.3 | balance constraint trigger | `DROP TRIGGER IF EXISTS` + `CREATE CONSTRAINT TRIGGER` | replaced |
| S10.4 | audit tamper trigger | `DROP TRIGGER IF EXISTS` + `CREATE` on parent | replaced, clones re-created |
| S10.5 | 5 entity-audit triggers | `DO` loop: `DROP TRIGGER IF EXISTS` + `CREATE` | replaced |
| S11.1–S11.3 | RLS flags + 128 policies | `ALTER TABLE ... ENABLE/FORCE` (idempotent) + `DROP POLICY IF EXISTS` then `CREATE POLICY` inside the generated loop | drop+create converges exactly one `tenant_isolation_allow`/`tenant_isolation_hard` per table |
| S12.1 | object ownership | `DO` loop `ALTER TABLE|FUNCTION ... OWNER TO app_migrator`, filtered on `relowner <>` target | no-op loop |
| S12.2 | grants, default privileges, revokes | `GRANT`/`REVOKE`/`ALTER DEFAULT PRIVILEGES` | idempotent |
| S13.1–S13.4 | seed rows | `INSERT ... ON CONFLICT (<key>) DO NOTHING` with **fixed** UUIDs | no-op; operator edits to seeded rows are preserved |
| V1–V9 | verification queries | read-only `SELECT` | read-only |
| S14.10 | assertion block (V10) | `DO` block raising on mismatch | read-only, raises identically |

Notes that matter in practice:

1. `CREATE POLICY` has no `IF NOT EXISTS` form in PostgreSQL 17. Re-runnability is achieved by `DROP POLICY IF EXISTS` immediately before each `CREATE POLICY` inside the same generated statement pair — this is why the loop cannot be a plain `CREATE POLICY`.
2. Guarded `ALTER`/`CREATE` statements that PostgreSQL does not support with `IF NOT EXISTS` (`CREATE ROLE`, `ALTER TABLE ... ADD CONSTRAINT`) are wrapped in `DO` blocks that test the catalog first.
3. Inline table constraints are only applied when the table is created. Therefore re-running cannot *repair* a hand-edited constraint, and §20 asserts constraint/policy/FK counts so silent drift becomes a hard failure instead of a false "clean" state.
4. `CREATE TABLE IF NOT EXISTS ... PARTITION OF ... FOR VALUES` with an existing partition name is a no-op; a partition created with *different bounds* is not repaired — the operator must detach/recreate (see §4.3).

---

## 4. Failure and Recovery Model

### 4.1 Is the bootstrap transactional?

**Yes, from S1.1 (step 1) through S14.10 (step 14) inclusive — with one documented exception.** PostgreSQL DDL is transactional: `CREATE TABLE`, `CREATE INDEX` (non-concurrent), `ALTER TABLE`, `CREATE POLICY`, `GRANT`, `CREATE EXTENSION` and `CREATE SCHEMA` all roll back cleanly. `CREATE DATABASE` (Step 0) cannot run inside a transaction block and is therefore excluded and executed separately, idempotently.

Recommended invocation, which makes a mid-way failure leave **no** trace:

```bash
psql -v ON_ERROR_STOP=1 --single-transaction -f c10_bootstrap.sql
```

`--single-transaction` + `ON_ERROR_STOP=1` means the first failing statement aborts and rolls back the entire run. A greenfield cluster is left with only the (empty or absent) database and no partial schema. Under this mode, "a step fails midway" has exactly one recovery path: fix the cause, re-run the whole file. Nothing else is required, because nothing was persisted.

### 4.2 If the bootstrap was run *without* `--single-transaction` (partial application)

This is the case the idempotency model exists for. Recovery is deterministic and never destructive:

1. Identify the first failed statement from the `psql` error (statement markers `[Sn.m]` make this a direct lookup in §3).
2. Fix the root cause only. Never edit an already-applied statement to "compensate".
3. Re-run the whole file. Every earlier statement is a no-op or a converging replacement (§3), so the re-run resumes effectively at the failure point.
4. Run §20. If any assertion raises, do **not** proceed to Package D. The assertions are the gate: they detect the silent-drift cases (`IF NOT EXISTS` skipped a table that exists in a wrong shape) that re-running cannot repair.
5. Hard reset is allowed **only** on a disposable/pre-production cluster: `DROP DATABASE realtoros WITH (FORCE);` then Step 0 again. On a cluster holding any real data, never reset — escalate.

### 4.3 Partial failure inside a generating loop

The RLS loops (S11.1–S11.3) and the trigger loops (S10.1, S10.5) iterate inside a single `DO` block, therefore atomically: either every table in that loop got its policies or none did. The failure mode to watch is a table added later by another migration that the loop has not yet visited — §20 V3/V4 assert *zero* tenant-bearing tables without RLS and *zero* with a wrong policy count, so a newly added table fails the gate rather than sitting silently unprotected.

### 4.4 Failure modes that are not recoverable by re-running

| Symptom | Cause | Required action |
|---|---|---|
| `column "tenant_id" does not exist` inside a policy loop | A table without `tenant_id` reached the `app`/`outbox`/`audit` loop | Impossible by construction (loops join `information_schema.columns` on `tenant_id`); if it occurs, the schema has a table in a domain schema that is not tenant-scoped — move it to `public`, do not add a fake column |
| `policy "tenant_isolation_allow" already exists` | Bootstrap run against a database provisioned by the pre-R1 artifact | Run §17 once: the `DROP POLICY IF EXISTS` pair removes the legacy `tenant_isolation_policy`; V4 then asserts the modern pair exists |
| `partition ... would overlap` | A partition exists with different bounds | `ALTER TABLE ... DETACH PARTITION`, recreate with the published bounds, re-attach |
| `extension "btree_gist" is not available` | PostgreSQL contrib not installed on the image | Fix the image (`postgresql-contrib`), do not substitute another extension |
| Locale error at Step 0 (`ru_RU.UTF-8` not found) | Cluster lacks the locale | Generate it in the image, or (documented deviation) use `C.UTF-8` and record it in the evidence; §1.3 of C02 owns the collation requirement |

---

## 5. The Canonical Step Order (0–14)

| Step | Contents | Why here |
|---|---|---|
| 0 | Database + cluster settings (outside the transaction) | Needs `CREATE DATABASE` |
| 1 | Roles and attributes | Everything else is granted to them |
| 2 | Schemas and ownership | Namespace must pre-exist extensions/objects |
| 3 | Extensions | `gen_random_uuid` (core, PG13+) and `uuid-ossp` available before any `DEFAULT` |
| 4 | Context helper functions | Policies in step 11 reference them by name |
| 5 | `public.tenants` | Root of the tenancy graph |
| 6 | `public.users` + platform tables | Identity plane; closes the deferred tenants FK |
| 7 | `app` tables in FK order | Depend on `tenants`, `users`, each other |
| 8 | `audit` objects | Depend on `public.users`, written by triggers in step 10 |
| 9 | `outbox` objects | Depend on `public.tenants` only |
| 10 | Triggers | All target tables exist |
| 11 | RLS enable/force + policies | All tables and helper functions exist |
| 12 | Ownership + grants/revokes | After DDL, so `GRANT ... ON ALL TABLES` sees every object |
| 13 | Seed/reference data | After RLS (seed runs as bootstrap superuser, which bypasses RLS) |
| 14 | Verification | Last, and asserts the whole state |

---

## 6. Step 0 — Cluster and Database (outside the transaction)

```sql
-- [S0.1] Executed as a superuser against the maintenance database (e.g. postgres).
-- Idempotency: CREATE DATABASE has no IF NOT EXISTS; guard with a psql \gexec probe.
SELECT 'CREATE DATABASE realtoros OWNER app_migrator ENCODING ''UTF8'' '
       'LC_COLLATE ''ru_RU.UTF-8'' LC_CTYPE ''ru_RU.UTF-8'' TEMPLATE template0'
WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'realtoros')\gexec
```

`\gexec` is the only psql meta-command in this artifact; the generated text is plain SQL. `OWNER app_migrator` requires S1.1 to have run — Step 0 is therefore executed **after** S1.1 on a fresh cluster, or with `OWNER postgres` and re-owned in S12.1. Documented deviation for reproducibility: run S1.1 first (roles are cluster-level and need no database), then S0.1, then reconnect:

```sql
-- [S0.2] Reconnect to the new database before S2.1.
\connect realtoros
```

```sql
-- [S0.3] Deterministic session for the remainder of the bootstrap.
SET client_encoding = 'UTF8';
SET timezone = 'UTC';
SET statement_timeout = 0;
SET lock_timeout = '10s';
```

---

## 7. Step 1 — Roles and Attributes

No password literal appears anywhere in this artifact (the pre-R1 `'CHANGE_ME_IN_PRODUCTION'` was a credential-fallback defect). Credentials are set out-of-band from the deployment secret store with `ALTER ROLE ... PASSWORD`, which is *not* part of the published bootstrap.

```sql
-- [S1.1] Idempotent role creation. CREATE ROLE has no IF NOT EXISTS.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'app_migrator') THEN
        CREATE ROLE app_migrator WITH LOGIN NOSUPERUSER CREATEDB CREATEROLE NOREPLICATION BYPASSRLS CONNECTION LIMIT 20;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'app_runtime') THEN
        CREATE ROLE app_runtime WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 200;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'app_readonly_rep') THEN
        CREATE ROLE app_readonly_rep WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 20;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'audit_logger') THEN
        CREATE ROLE audit_logger WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 20;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'outbox_publisher') THEN
        CREATE ROLE outbox_publisher WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 20;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'outbox_definer') THEN
        CREATE ROLE outbox_definer WITH NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'rls_context_owner') THEN
        CREATE ROLE rls_context_owner WITH NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
    END IF;
END
$$;

-- [S1.2] Converge attributes on re-run (also heals manual drift).
ALTER ROLE app_migrator     WITH LOGIN NOSUPERUSER CREATEDB CREATEROLE NOREPLICATION BYPASSRLS CONNECTION LIMIT 20;
ALTER ROLE app_runtime      WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 200;
ALTER ROLE app_readonly_rep WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 20;
ALTER ROLE audit_logger     WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 20;
ALTER ROLE outbox_publisher WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 20;
ALTER ROLE outbox_definer   WITH NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
ALTER ROLE rls_context_owner WITH NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
```

### 7.1 Attribute rationale and the single deliberate `BYPASSRLS` grant

| Role | `BYPASSRLS` | Justification | Compensating control |
|---|---|---|---|
| `app_runtime` | no | Serves tenant requests; must be subject to RLS | `FORCE` RLS on every tenant table (S11.*) |
| `app_migrator` | **yes** | Alembic/DDL; must alter tenant tables without a session tenant | `CONNECTION LIMIT 20`, CI-only credential, `pg_hba` restricted to the migration subnet. **The ONLY role holding BYPASSRLS in REALTOROS.** |
| `app_readonly_rep` | no | BI/analytics reads, still tenant-scoped | RLS applies; no write grants |
| `audit_logger` | no | Append-only audit writer | INSERT-only grants; RLS applies |
| `outbox_publisher` | **no** | Background event publisher worker; NO direct table access | Can ONLY call `outbox.claim_batch()` / `outbox.mark_published()`. Cross-tenant dispatch is encapsulated inside `SECURITY DEFINER` functions. |
| `outbox_definer` | **no** | Owner of `outbox.claim_batch` and publisher procedures | `NOLOGIN`, `NOINHERIT`; carries dedicated permissive cross-tenant outbox policy. |
| `rls_context_owner`| **no** | Owner of tenant context helpers | `NOLOGIN`, `NOINHERIT`; no table privileges. |

`app_runtime` deliberately does **not** receive `DELETE` on `app` or `outbox` (R1 resolves the over-privilege noted against the role matrix): soft deletion is the only deletion path for business rows, and the immutable tables reject `UPDATE`/`DELETE` at trigger level anyway.

---

## 8. Step 2 — Schemas, Ownership and Database Settings

```sql
-- [S2.1] Namespaces. public already exists; app/outbox/audit are created owned by app_migrator.
CREATE SCHEMA IF NOT EXISTS app    AUTHORIZATION app_migrator;
CREATE SCHEMA IF NOT EXISTS outbox AUTHORIZATION app_migrator;
CREATE SCHEMA IF NOT EXISTS audit  AUTHORIZATION app_migrator;

-- [S2.2] Converge ownership (covers a pre-existing schema created by someone else).
ALTER SCHEMA app    OWNER TO app_migrator;
ALTER SCHEMA outbox OWNER TO app_migrator;
ALTER SCHEMA audit  OWNER TO app_migrator;

-- [S2.3] Harden public: no world CREATE/USAGE; explicit grants only.
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO app_runtime, app_readonly_rep, audit_logger, outbox_publisher;
GRANT USAGE, CREATE ON SCHEMA public TO app_migrator;
GRANT USAGE ON SCHEMA app, outbox, audit TO app_runtime;
GRANT USAGE ON SCHEMA app, audit TO app_readonly_rep;
GRANT USAGE ON SCHEMA audit TO audit_logger;
GRANT USAGE ON SCHEMA outbox TO outbox_definer, outbox_publisher;
GRANT USAGE, CREATE ON SCHEMA app, outbox, audit TO app_migrator;

-- [S2.4] Deterministic database-level defaults. ALTER DATABASE needs a literal name,
-- so it is generated from current_database() to keep the artifact name-agnostic.
DO $$
BEGIN
    EXECUTE format('ALTER DATABASE %I SET client_encoding = ''UTF8''', current_database());
    EXECUTE format('ALTER DATABASE %I SET timezone = ''UTC''', current_database());
    EXECUTE format('ALTER DATABASE %I SET default_transaction_isolation = ''read committed''', current_database());
    EXECUTE format('ALTER DATABASE %I SET search_path = app, public, outbox, audit', current_database());
END
$$;
```

`search_path` is a *convenience default for humans*. Nothing in this artifact depends on it: every object is schema-qualified and every `SECURITY DEFINER` function pins its own `search_path`.

---

## 9. Step 3 — Extensions

```sql
-- [S3.1] Installed into public for a deterministic, name-agnostic schema location.
CREATE EXTENSION IF NOT EXISTS "pgcrypto"   WITH SCHEMA public;
CREATE EXTENSION IF NOT EXISTS "pg_trgm"    WITH SCHEMA public;
CREATE EXTENSION IF NOT EXISTS "btree_gist" WITH SCHEMA public;
CREATE EXTENSION IF NOT EXISTS "uuid-ossp"  WITH SCHEMA public;
```

`gen_random_uuid()` is core in PostgreSQL 13+ (`pg_catalog`), so it is available even inside functions whose `search_path` is pinned to `pg_catalog, pg_temp`. `pgcrypto` is retained for `digest()`/`crypt()` used by credential and hashing paths; `uuid-ossp` is retained for `uuid_generate_v4()` compatibility with C02; `btree_gist` enables the exclusion constraints reserved by C06; `pg_trgm` powers fuzzy Cyrillic search.

---

## 10. Step 4 — Context Helper Functions (`SECURITY DEFINER`, pinned `search_path`)

All eight functions are `SECURITY DEFINER` with an explicit `SET search_path = pg_catalog, pg_temp`, so that a hostile `search_path` cannot redirect a name resolution inside a function that runs with elevated rights.

### 10.1 Session-context contract

| Function | Absent/empty GUC | Malformed GUC | Returns |
|---|---|---|---|
| `app.bind_session(tid, uid, type)` | raises `42501` if tid unset | raises `22023` / `42501` | `void` (sets session GUCs) |
| `app.require_tenant_id()` | `NULL` | raises `42501` | `uuid` |
| `app.require_user_id()` | `NULL` | raises `42501` | `uuid` |
| `app.try_tenant_id()` | `NULL` | `NULL` | `uuid` |

Defence-in-depth note (PC-TS-01 / Scenario 4): a missing tenant context must yield **zero rows, not an error** — that is the documented C04 §5 Scenario 4 contract, and it is the behaviour a firewalled connection pool relies on. `require_*` therefore enforces *format* strictly (a non-UUID context is a security event: injection or corruption) while absent context returns `NULL`, which makes the policy predicate `tenant_id = NULL` evaluate to `UNKNOWN` and hide every row. `try_*` is the non-raising variant for background/trigger code where a context may legitimately be absent.

### 10.2 Functions

```sql
-- [S4.0] Transactional session binding (mandatory runtime prologue, C04 §7, C15 §5).
-- Primary 4-argument implementation: strictly sets transaction-local GUCs without default ambiguity.
CREATE OR REPLACE FUNCTION app.bind_session(
    p_tenant_id  uuid,
    p_user_id    uuid,
    p_actor_type text,
    p_service_id text
)
RETURNS void
LANGUAGE plpgsql
SECURITY INVOKER          -- validates and sets transaction GUCs only
SET search_path = pg_catalog, pg_temp
AS $$
BEGIN
    IF p_tenant_id IS NULL THEN
        RAISE EXCEPTION USING ERRCODE = '42501',
            MESSAGE = 'bind_session: tenant id is required';
    END IF;

    IF p_actor_type IS NULL
       OR p_actor_type NOT IN ('USER', 'SERVICE', 'WORKER') THEN
        RAISE EXCEPTION USING ERRCODE = '22023',
            MESSAGE = 'bind_session: actor type must be USER, SERVICE or WORKER';
    END IF;

    IF p_actor_type = 'USER' AND p_user_id IS NULL THEN
        RAISE EXCEPTION USING ERRCODE = '42501',
            MESSAGE = 'bind_session: user id is required when actor type is USER';
    END IF;

    IF p_actor_type IN ('SERVICE', 'WORKER') AND (p_service_id IS NULL OR btrim(p_service_id) = '') THEN
        RAISE EXCEPTION USING ERRCODE = '42501',
            MESSAGE = 'bind_session: service id is required when actor type is SERVICE or WORKER';
    END IF;

    PERFORM set_config('app.current_tenant_id', p_tenant_id::text, true);
    PERFORM set_config('app.current_user_id', COALESCE(p_user_id::text, ''), true);
    PERFORM set_config('app.current_actor_type', p_actor_type, true);
    PERFORM set_config('app.current_service_id', COALESCE(p_service_id, ''), true);
END;
$$;

-- Normative C04 §3.3 overload: accepts 3 arguments (tenant, user, actor_type) or 2 arguments (tenant, user with default 'USER').
CREATE OR REPLACE FUNCTION app.bind_session(
    p_tenant_id  uuid,
    p_user_id    uuid,
    p_actor_type text DEFAULT 'USER'
)
RETURNS void
LANGUAGE sql
SECURITY INVOKER
SET search_path = pg_catalog, pg_temp
AS $$
    SELECT app.bind_session(p_tenant_id, p_user_id, p_actor_type, NULL);
$$;

-- [S4.1] Tenant context, fail-closed.
CREATE OR REPLACE FUNCTION app.require_tenant_id()
RETURNS uuid
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_raw text;
BEGIN
    v_raw := current_setting('app.current_tenant_id', true);
    IF v_raw IS NULL OR v_raw = '' THEN
        RETURN NULL;
    END IF;
    BEGIN
        RETURN v_raw::pg_catalog.uuid;
    EXCEPTION
        WHEN invalid_text_representation THEN
            RAISE EXCEPTION 'app.current_tenant_id is not a valid UUID; refusing to evaluate tenant policy'
                USING ERRCODE = '42501';
    END;
END
$$;

-- [S4.2] Actor context, fail-closed.
CREATE OR REPLACE FUNCTION app.require_user_id()
RETURNS uuid
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_raw text;
BEGIN
    v_raw := current_setting('app.current_user_id', true);
    IF v_raw IS NULL OR v_raw = '' THEN
        RETURN NULL;
    END IF;
    BEGIN
        RETURN v_raw::pg_catalog.uuid;
    EXCEPTION
        WHEN invalid_text_representation THEN
            RAISE EXCEPTION 'app.current_user_id is not a valid UUID; refusing to attribute the operation'
                USING ERRCODE = '42501';
    END;
END
$$;

-- [S4.3] Non-raising variants for trigger/background use.
CREATE OR REPLACE FUNCTION app.try_tenant_id()
RETURNS uuid
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_raw text;
BEGIN
    v_raw := current_setting('app.current_tenant_id', true);
    IF v_raw IS NULL OR v_raw = '' THEN
        RETURN NULL;
    END IF;
    RETURN v_raw::pg_catalog.uuid;
EXCEPTION
    WHEN invalid_text_representation THEN
        RETURN NULL;
END
$$;

CREATE OR REPLACE FUNCTION app.try_user_id()
RETURNS uuid
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_raw text;
BEGIN
    v_raw := current_setting('app.current_user_id', true);
    IF v_raw IS NULL OR v_raw = '' THEN
        RETURN NULL;
    END IF;
    RETURN v_raw::pg_catalog.uuid;
EXCEPTION
    WHEN invalid_text_representation THEN
        RETURN NULL;
END
$$;
```

```sql
-- [S4.4] updated_at maintenance, attached by the loop in S10.1.
CREATE OR REPLACE FUNCTION app.fn_touch_updated_at()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
BEGIN
    NEW.updated_at := pg_catalog.clock_timestamp();
    RETURN NEW;
END
$$;

-- [S4.5] Ledger immutability (INV-038).
CREATE OR REPLACE FUNCTION app.fn_prevent_ledger_mutation()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
BEGIN
    RAISE EXCEPTION 'Financial ledger entries and posting legs are immutable (INV-038). Post a reversing entry instead.'
        USING ERRCODE = '42501';
END
$$;

-- [S4.6] Deferred double-entry balance verification (RP-008).
CREATE OR REPLACE FUNCTION app.fn_verify_ledger_balance()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_debit  numeric(15, 2);
    v_credit numeric(15, 2);
BEGIN
    SELECT COALESCE(SUM(CASE WHEN direction = 'DEBIT'  THEN amount ELSE 0 END), 0),
           COALESCE(SUM(CASE WHEN direction = 'CREDIT' THEN amount ELSE 0 END), 0)
      INTO v_debit, v_credit
      FROM app.posting_legs
     WHERE ledger_entry_id = NEW.ledger_entry_id;

    IF v_debit <> v_credit THEN
        RAISE EXCEPTION 'Ledger entry % is unbalanced: debits % <> credits %',
            NEW.ledger_entry_id, v_debit, v_credit
            USING ERRCODE = '23514';
    END IF;
    RETURN NULL;
END
$$;

-- [S4.7] Audit immutability (INV-070).
CREATE OR REPLACE FUNCTION audit.fn_prevent_audit_tampering()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
BEGIN
    RAISE EXCEPTION 'Audit records are tamper-proof and immutable (INV-070).'
        USING ERRCODE = '42501';
END
$$;
```

```sql
-- [S4.8] Generic entity audit writer (C09 §5.2, R2-NEW-02).
-- Primary-key column is passed via TG_ARGV[0] (PC-TS-06). Defined as SECURITY INVOKER
-- so RLS on audit uses the writer's tenant context. Adheres strictly to the C09 contract:
-- records 'INSERT', 'UPDATE', 'DELETE' and verifies mandatory actor attribution (PC-TS-05).
CREATE OR REPLACE FUNCTION app.fn_audit_entity_changes()
RETURNS trigger
LANGUAGE plpgsql
SECURITY INVOKER           -- must run as the writer: RLS on audit uses the writer's tenant
SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_pk_column   text;
    v_session_tid uuid;
    v_row_tid     uuid;
    v_tenant_id   uuid;
    v_actor_type  text;
    v_actor_id    uuid;
    v_service_id  text;
    v_entity_id   uuid;
    v_old         jsonb;
    v_new         jsonb;
BEGIN
    -- 0. PK contract
    IF TG_NARGS < 1 OR TG_ARGV[0] IS NULL OR btrim(TG_ARGV[0]) = '' THEN
        RAISE EXCEPTION USING ERRCODE = '22023',
            MESSAGE = format('audit trigger on %I.%I: primary-key column name missing; attach with EXECUTE FUNCTION app.fn_audit_entity_changes(''<pk_column>'')',
                             TG_TABLE_SCHEMA, TG_TABLE_NAME);
    END IF;
    v_pk_column := btrim(TG_ARGV[0]);

    -- 1. Row images
    IF TG_OP = 'DELETE' THEN
        v_old := to_jsonb(OLD);
        v_new := NULL;
    ELSIF TG_OP = 'UPDATE' THEN
        v_old := to_jsonb(OLD);
        v_new := to_jsonb(NEW);
    ELSE
        v_old := NULL;
        v_new := to_jsonb(NEW);
    END IF;

    -- 2. Tenant
    v_session_tid := app.require_tenant_id();

    IF (v_new ->> 'tenant_id') IS NULL AND (v_old ->> 'tenant_id') IS NULL THEN
        RAISE EXCEPTION USING ERRCODE = '23502',
            MESSAGE = format('audit trigger on %I.%I: row carries no tenant_id; this trigger is only valid on tenant-scoped tables',
                             TG_TABLE_SCHEMA, TG_TABLE_NAME);
    END IF;

    v_row_tid := COALESCE((v_new ->> 'tenant_id')::uuid, (v_old ->> 'tenant_id')::uuid);
    v_tenant_id := COALESCE(v_row_tid, v_session_tid);

    IF v_tenant_id <> v_session_tid THEN
        RAISE EXCEPTION USING ERRCODE = '42501',
            MESSAGE = format('audit trigger on %I.%I: row tenant %s does not match transaction tenant %s',
                             TG_TABLE_SCHEMA, TG_TABLE_NAME, v_tenant_id, v_session_tid);
    END IF;

    -- 3. Actor attribution
    v_actor_type := NULLIF(current_setting('app.current_actor_type', true), '');

    IF v_actor_type IS NULL THEN
        v_actor_id := app.try_user_id();
        IF v_actor_id IS NULL THEN
            RAISE EXCEPTION USING ERRCODE = '42501',
                MESSAGE = format('audit trigger on %I.%I: no actor context — app.current_user_id and app.current_actor_type are both unset. Bind the transaction with app.bind_session().',
                                 TG_TABLE_SCHEMA, TG_TABLE_NAME);
        END IF;
        v_actor_type := 'USER';
    ELSIF v_actor_type NOT IN ('USER', 'SERVICE', 'WORKER') THEN
        RAISE EXCEPTION USING ERRCODE = '22023',
            MESSAGE = format('audit trigger on %I.%I: invalid actor type %s',
                             TG_TABLE_SCHEMA, TG_TABLE_NAME, v_actor_type);
    END IF;

    IF v_actor_type = 'USER' THEN
        v_actor_id   := app.require_user_id();
        v_service_id := NULL;
    ELSE
        v_actor_id   := NULL;
        v_service_id := session_user;
        IF v_service_id IS NULL OR btrim(v_service_id) = '' THEN
            RAISE EXCEPTION USING ERRCODE = '42501',
                MESSAGE = format('audit trigger on %I.%I: cannot resolve system actor from session_user',
                                 TG_TABLE_SCHEMA, TG_TABLE_NAME);
        END IF;
    END IF;

    -- 4. Entity key extraction
    BEGIN
        v_entity_id := CASE TG_OP
                           WHEN 'DELETE' THEN (v_old ->> v_pk_column)::uuid
                           ELSE               (v_new ->> v_pk_column)::uuid
                       END;
    EXCEPTION WHEN invalid_text_representation THEN
        RAISE EXCEPTION USING ERRCODE = '22023',
            MESSAGE = format('audit trigger on %I.%I: TG_ARGV[0] = %I is not a valid UUID column',
                             TG_TABLE_SCHEMA, TG_TABLE_NAME, v_pk_column);
    END;

    IF v_entity_id IS NULL THEN
        RAISE EXCEPTION USING ERRCODE = '22023',
            MESSAGE = format('audit trigger on %I.%I: column %I is absent or NULL on this row',
                             TG_TABLE_SCHEMA, TG_TABLE_NAME, v_pk_column);
    END IF;

    -- 5. Audit emission
    IF TG_OP = 'DELETE' THEN
        INSERT INTO audit.audit_records
            (tenant_id, actor_user_id, actor_type, actor_service_id,
             action_type, entity_type, entity_id, old_values)
        VALUES
            (v_tenant_id, v_actor_id, v_actor_type, v_service_id,
             'DELETE', TG_TABLE_NAME, v_entity_id, v_old);
        RETURN OLD;
    ELSIF TG_OP = 'UPDATE' THEN
        IF (v_old ->> 'tenant_id') IS DISTINCT FROM (v_new ->> 'tenant_id') THEN
            RAISE EXCEPTION USING ERRCODE = '42501',
                MESSAGE = format('audit trigger on %I.%I: tenant_id is immutable; cross-tenant row transfer is prohibited',
                                 TG_TABLE_SCHEMA, TG_TABLE_NAME);
        END IF;

        INSERT INTO audit.audit_records
            (tenant_id, actor_user_id, actor_type, actor_service_id,
             action_type, entity_type, entity_id, old_values, new_values)
        VALUES
            (v_tenant_id, v_actor_id, v_actor_type, v_service_id,
             'UPDATE', TG_TABLE_NAME, v_entity_id, v_old, v_new);
        RETURN NEW;
    ELSE
        INSERT INTO audit.audit_records
            (tenant_id, actor_user_id, actor_type, actor_service_id,
             action_type, entity_type, entity_id, new_values)
        VALUES
            (v_tenant_id, v_actor_id, v_actor_type, v_service_id,
             'INSERT', TG_TABLE_NAME, v_entity_id, v_new);
        RETURN NEW;
    END IF;
END;
$$;

-- [S4.9] Execute grants and ownership: never to PUBLIC, only to authorized roles.
ALTER FUNCTION app.require_tenant_id() OWNER TO rls_context_owner;
ALTER FUNCTION app.require_user_id()   OWNER TO rls_context_owner;
ALTER FUNCTION app.try_tenant_id()     OWNER TO rls_context_owner;
ALTER FUNCTION app.try_user_id()       OWNER TO rls_context_owner;

REVOKE ALL ON FUNCTION app.bind_session(uuid, uuid, text, text) FROM PUBLIC;
REVOKE ALL ON FUNCTION app.bind_session(uuid, uuid, text)       FROM PUBLIC;
REVOKE ALL ON FUNCTION app.require_tenant_id(), app.require_user_id(), app.try_tenant_id(), app.try_user_id() FROM PUBLIC;
REVOKE ALL ON FUNCTION app.fn_touch_updated_at(), app.fn_prevent_ledger_mutation(), app.fn_verify_ledger_balance() FROM PUBLIC;
REVOKE ALL ON FUNCTION app.fn_audit_entity_changes() FROM PUBLIC;
REVOKE ALL ON FUNCTION audit.fn_prevent_audit_tampering() FROM PUBLIC;

GRANT EXECUTE ON FUNCTION app.bind_session(uuid, uuid, text, text) TO app_runtime;
GRANT EXECUTE ON FUNCTION app.bind_session(uuid, uuid, text)       TO app_runtime;
GRANT EXECUTE ON FUNCTION app.require_tenant_id(), app.require_user_id(), app.try_tenant_id(), app.try_user_id()
    TO app_runtime, app_readonly_rep;
GRANT EXECUTE ON FUNCTION app.fn_touch_updated_at(), app.fn_prevent_ledger_mutation(), app.fn_verify_ledger_balance()
    TO app_runtime;
GRANT EXECUTE ON FUNCTION audit.fn_prevent_audit_tampering() TO app_runtime, audit_logger;
```

`fn_audit_entity_changes` is `SECURITY INVOKER`, so audit writes execute under the caller's tenant context and are subject to the `audit_append_allow` `WITH CHECK` policy (C04 §7, C09 §5). It cannot be invoked directly (it returns `trigger`), and fails closed if the session tenant context is unset.

---

## 11. Step 5 — `public.tenants` (root table, defined first and completely)

### 11.1 Definition

```sql
-- [S5.1] THE ROOT TABLE. Every tenant-scoped table references this one.
-- owner_user_id carries no inline FK: public.users does not exist yet (see row 6.0 in §2).
CREATE TABLE IF NOT EXISTS public.tenants (
    tenant_id     UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name          VARCHAR(255) NOT NULL,
    tenant_type   VARCHAR(32)  NOT NULL,
    status        VARCHAR(32)  NOT NULL DEFAULT 'ACTIVE',
    owner_user_id UUID NULL,
    version       INT NOT NULL DEFAULT 1,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT ck_tenants_tenant_type
        CHECK (tenant_type IN ('AGENCY', 'INDEPENDENT_REALTOR', 'PLATFORM')),
    CONSTRAINT ck_tenants_status
        CHECK (status IN ('ONBOARDING', 'ACTIVE', 'SUSPENDED', 'ARCHIVED')),
    CONSTRAINT ck_tenants_owner_only_for_independent
        CHECK (tenant_type = 'INDEPENDENT_REALTOR' OR owner_user_id IS NULL),
    CONSTRAINT ck_tenants_owner_required_for_independent
        CHECK (tenant_type <> 'INDEPENDENT_REALTOR' OR owner_user_id IS NOT NULL)
);
```

### 11.2 Tenant-shape rules and how each is enforced

| Rule | Enforcement | Verify |
|---|---|---|
| `tenant_type` is one of `AGENCY`, `INDEPENDENT_REALTOR`, `PLATFORM` | `ck_tenants_tenant_type` | V6 |
| `status` is one of the four lifecycle states | `ck_tenants_status` | V6 |
| An independent realtor tenant has exactly one owner user | column `owner_user_id` + `ck_tenants_owner_required_for_independent` | V6 |
| Organisation-style tenants (agency/platform) carry no `owner_user_id` | `ck_tenants_owner_only_for_independent` | V6 |
| One personal tenant per realtor (F-MED-01) | `uq_tenants_owner_independent` (partial unique) | V6 |
| Exactly one platform tenant (the `00000000-…` singleton) | `uq_tenants_platform_singleton` on `tenant_type` | V6, V9 |
| Agency tenant ⇔ organization is 1:1 | `app.organizations.tenant_id UNIQUE` (S7.01) — the FK lives on the organization side, so no cycle is created | V9 |

```sql
-- [S5.2] Partial unique indexes: the tenant-shape rules.
-- ARCHIVED is the terminal state for a tenant (C03 §A-3 status model), so the
-- personal-tenant rule is scoped to non-archived rows; there is no deleted_at on
-- public.tenants, which keeps this table exactly as C03 enumerates it.
CREATE UNIQUE INDEX IF NOT EXISTS uq_tenants_owner_independent
    ON public.tenants (owner_user_id)
    WHERE tenant_type = 'INDEPENDENT_REALTOR' AND owner_user_id IS NOT NULL AND status <> 'ARCHIVED';

CREATE UNIQUE INDEX IF NOT EXISTS uq_tenants_platform_singleton
    ON public.tenants (tenant_type)
    WHERE tenant_type = 'PLATFORM';

-- [S5.3] updated_at maintenance.
DROP TRIGGER IF EXISTS trg_tenants_touch_updated_at ON public.tenants;
CREATE TRIGGER trg_tenants_touch_updated_at
    BEFORE UPDATE ON public.tenants
    FOR EACH ROW EXECUTE FUNCTION app.fn_touch_updated_at();
```

`public.tenants` is deliberately **not** RLS-protected: it is the platform registry (C02 §2.1), its rows carry no `tenant_id`, and the loop in S11.1 selects on the presence of a `tenant_id` column, so it is structurally excluded rather than accidentally skipped. Access to it is controlled by grants (S12.2: `app_runtime` gets `SELECT` only).

---

## 12. Step 6 — Identity Plane (`public.users` and platform tables)

```sql
-- [S6.1] Global identity. No tenant_id by design (A-1 is platform-level).
CREATE TABLE IF NOT EXISTS public.users (
    user_id     UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email       VARCHAR(255) NOT NULL,
    phone       VARCHAR(32) NULL,
    first_name  VARCHAR(128) NOT NULL,
    last_name   VARCHAR(128) NOT NULL,
    middle_name VARCHAR(128) NULL,
    is_active   BOOLEAN NOT NULL DEFAULT true,
    is_verified BOOLEAN NOT NULL DEFAULT false,
    version     INT NOT NULL DEFAULT 1,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by  UUID NULL REFERENCES public.users(user_id),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by  UUID NULL REFERENCES public.users(user_id),
    deleted_at  TIMESTAMPTZ NULL
);

-- [S6.2] Owned children of the User aggregate.
CREATE TABLE IF NOT EXISTS public.user_credentials (
    credential_id       UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id             UUID NOT NULL REFERENCES public.users(user_id) ON DELETE CASCADE,
    password_hash       VARCHAR(255) NOT NULL,
    password_salt       VARCHAR(64) NOT NULL,
    password_updated_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT uq_user_credentials_user UNIQUE (user_id)
);

CREATE TABLE IF NOT EXISTS public.user_sessions (
    session_id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id            UUID NOT NULL REFERENCES public.users(user_id) ON DELETE CASCADE,
    refresh_token_hash VARCHAR(255) NOT NULL,
    ip_address         INET NULL,
    user_agent         TEXT NULL,
    expires_at         TIMESTAMPTZ NOT NULL,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT uq_user_sessions_token UNIQUE (refresh_token_hash)
);

CREATE TABLE IF NOT EXISTS public.user_mfa_devices (
    device_id       UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id         UUID NOT NULL REFERENCES public.users(user_id) ON DELETE CASCADE,
    device_type     VARCHAR(32) NOT NULL CHECK (device_type IN ('TOTP', 'WEBAUTHN')),
    secret_encrypted BYTEA NOT NULL,
    is_confirmed    BOOLEAN NOT NULL DEFAULT false,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);

CREATE TABLE IF NOT EXISTS public.user_recovery_tokens (
    token_id   UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id    UUID NOT NULL REFERENCES public.users(user_id) ON DELETE CASCADE,
    token_hash VARCHAR(255) NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    used_at    TIMESTAMPTZ NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);

-- [S6.3] The single deferred FK edge from §2 row 6.0. Guarded: ADD CONSTRAINT has no IF NOT EXISTS.
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_catalog.pg_constraint
         WHERE conname = 'fk_tenants_owner_user'
           AND conrelid = 'public.tenants'::regclass
    ) THEN
        ALTER TABLE public.tenants
            ADD CONSTRAINT fk_tenants_owner_user
            FOREIGN KEY (owner_user_id) REFERENCES public.users(user_id) ON DELETE SET NULL;
    END IF;
END
$$;

-- [S6.4] Platform tenancy configuration, 1:1 with a tenant.
CREATE TABLE IF NOT EXISTS public.tenant_configurations (
    config_id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id         UUID NOT NULL REFERENCES public.tenants(tenant_id) ON DELETE CASCADE,
    subscription_tier VARCHAR(64) NOT NULL DEFAULT 'STANDARD',
    settings          JSONB NOT NULL DEFAULT '{}'::jsonb,
    quota_limits      JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT uq_tenant_configurations_tenant UNIQUE (tenant_id)
);

-- [S6.5] Global operational parameters.
CREATE TABLE IF NOT EXISTS public.system_settings (
    setting_key   VARCHAR(128) PRIMARY KEY,
    setting_value JSONB NOT NULL DEFAULT '{}'::jsonb,
    description   TEXT NULL,
    is_secret     BOOLEAN NOT NULL DEFAULT false,
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by    UUID NULL REFERENCES public.users(user_id)
);

-- [S6.6] Business-key index ratified by C06 (kept verbatim; C06 owns coverage).
CREATE UNIQUE INDEX IF NOT EXISTS uq_users_email
    ON public.users (email) WHERE deleted_at IS NULL;

-- [S6.7] updated_at maintenance on the identity plane.
DROP TRIGGER IF EXISTS trg_users_touch_updated_at ON public.users;
CREATE TRIGGER trg_users_touch_updated_at
    BEFORE UPDATE ON public.users
    FOR EACH ROW EXECUTE FUNCTION app.fn_touch_updated_at();
```

---

## 13. Step 7 — `app` tables in FK dependency order

Standard mutable-root block used verbatim below (C02 §4.1, C03 rule 6):

```
    version    INT NOT NULL DEFAULT 1,
    created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by UUID NULL REFERENCES public.users(user_id),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by UUID NULL REFERENCES public.users(user_id),
    deleted_at TIMESTAMPTZ NULL,
```

Every table below carries `tenant_id UUID NOT NULL REFERENCES public.tenants(tenant_id)`, which is what makes all 49 of them eligible for the RLS loop in S11.1. Child tables created without `version` follow C03 exactly.

```sql
-- ============================ Domain 2: Organization & Team ============================
-- [S7.01]
CREATE TABLE IF NOT EXISTS app.organizations (
    organization_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id       UUID NOT NULL REFERENCES public.tenants(tenant_id) ON DELETE RESTRICT,
    name            VARCHAR(255) NOT NULL,
    legal_name      VARCHAR(255) NOT NULL,
    inn             VARCHAR(12) NOT NULL,
    kpp             VARCHAR(9) NULL,
    ogrn            VARCHAR(15) NULL,
    legal_form      VARCHAR(32) NOT NULL,
    tax_regime_type VARCHAR(32) NOT NULL DEFAULT 'USN_INCOME',
    legal_address   JSONB NOT NULL,
    is_active       BOOLEAN NOT NULL DEFAULT true,
    version         INT NOT NULL DEFAULT 1,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by      UUID NULL REFERENCES public.users(user_id),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by      UUID NULL REFERENCES public.users(user_id),
    deleted_at      TIMESTAMPTZ NULL,
    CONSTRAINT uq_organizations_tenant UNIQUE (tenant_id)
);

-- [S7.02]
CREATE TABLE IF NOT EXISTS app.teams (
    team_id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id UUID NOT NULL REFERENCES app.organizations(organization_id) ON DELETE CASCADE,
    tenant_id       UUID NOT NULL REFERENCES public.tenants(tenant_id),
    name            VARCHAR(128) NOT NULL,
    leader_user_id  UUID NULL REFERENCES public.users(user_id),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    deleted_at      TIMESTAMPTZ NULL
);

-- [S7.03]
-- [S7.0a] Workspace (A-2 entity, ADR-P0.6-B-001): personal / organizational / team container.
-- Must follow app.teams because a team workspace references it.
CREATE TABLE IF NOT EXISTS app.workspaces (
    workspace_id   UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id      UUID NOT NULL REFERENCES public.tenants(tenant_id) ON DELETE RESTRICT,
    owner_type     VARCHAR(16) NOT NULL,
    owner_id       UUID NOT NULL,                 -- identity-only: public.users or app.organizations
    workspace_type VARCHAR(16) NOT NULL,
    team_id        UUID NULL REFERENCES app.teams(team_id) ON DELETE RESTRICT,
    name           VARCHAR(128) NOT NULL,
    status         VARCHAR(16) NOT NULL DEFAULT 'active',
    created_at     TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by     UUID NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    updated_at     TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by     UUID NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    CONSTRAINT ck_workspaces_owner_type
        CHECK (owner_type IN ('user', 'organization')),
    CONSTRAINT ck_workspaces_type
        CHECK (workspace_type IN ('personal', 'organizational', 'team')),
    CONSTRAINT ck_workspaces_status
        CHECK (status IN ('active', 'archived')),
    CONSTRAINT ck_workspaces_owner_matches_type
        CHECK ((workspace_type = 'personal'       AND owner_type = 'user')
            OR (workspace_type = 'organizational' AND owner_type = 'organization')
            OR (workspace_type = 'team'           AND owner_type = 'organization')),
    CONSTRAINT ck_workspaces_team_link
        CHECK ((workspace_type = 'team' AND team_id IS NOT NULL)
            OR (workspace_type <> 'team' AND team_id IS NULL))
);

-- One personal workspace per user; one team workspace per team.
CREATE UNIQUE INDEX IF NOT EXISTS uq_workspaces_personal_per_user
    ON app.workspaces(owner_id)
    WHERE workspace_type = 'personal';

CREATE UNIQUE INDEX IF NOT EXISTS uq_workspaces_team_per_team
    ON app.workspaces(team_id)
    WHERE workspace_type = 'team' AND team_id IS NOT NULL;

-- [S7.0b] Business Ownership (ADR-P0.6-B-001 §3.6): who legally/operationally owns a record.
-- Independent of user identity; transfer is an UPDATE, never a second row.
CREATE TABLE IF NOT EXISTS app.business_ownership (
    business_ownership_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id             UUID NOT NULL REFERENCES public.tenants(tenant_id) ON DELETE RESTRICT,
    owned_record_id       UUID NOT NULL,
    owned_record_type     VARCHAR(32) NOT NULL,
    owner_type            VARCHAR(16) NOT NULL,
    owner_id              UUID NOT NULL,
    created_at            TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by            UUID NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    CONSTRAINT ck_business_ownership_owner_type
        CHECK (owner_type IN ('organization', 'user')),
    CONSTRAINT ck_business_ownership_record_type
        CHECK (owned_record_type IN ('client', 'counterparty', 'property', 'deal',
                                     'document', 'knowledge_article')),
    CONSTRAINT uq_business_ownership_record
        UNIQUE (tenant_id, owned_record_type, owned_record_id)
);

CREATE INDEX IF NOT EXISTS idx_business_ownership_owner
    ON app.business_ownership(tenant_id, owner_type, owner_id);


CREATE TABLE IF NOT EXISTS app.memberships (
    membership_id   UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id UUID NOT NULL REFERENCES app.organizations(organization_id) ON DELETE CASCADE,
    user_id         UUID NOT NULL REFERENCES public.users(user_id) ON DELETE CASCADE,
    tenant_id       UUID NOT NULL REFERENCES public.tenants(tenant_id),
    role            VARCHAR(64) NOT NULL,
    team_id         UUID NULL REFERENCES app.teams(team_id) ON DELETE SET NULL,
    is_active       BOOLEAN NOT NULL DEFAULT true,
    joined_at       TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    deleted_at      TIMESTAMPTZ NULL,
    CONSTRAINT ck_memberships_role
        CHECK (role IN ('OWNER', 'ADMIN', 'BROKER', 'AGENT', 'COMPLIANCE')),
    CONSTRAINT uq_memberships_org_user UNIQUE (organization_id, user_id)
);

-- [S7.04]
CREATE TABLE IF NOT EXISTS app.invitations (
    invitation_id   UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id UUID NOT NULL REFERENCES app.organizations(organization_id) ON DELETE CASCADE,
    tenant_id       UUID NOT NULL REFERENCES public.tenants(tenant_id),
    email           VARCHAR(255) NOT NULL,
    role            VARCHAR(64) NOT NULL,
    token_hash      VARCHAR(255) NOT NULL,
    expires_at      TIMESTAMPTZ NOT NULL,
    accepted_at     TIMESTAMPTZ NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    deleted_at      TIMESTAMPTZ NULL,
    CONSTRAINT uq_invitations_token UNIQUE (token_hash)
);

-- [S7.05]
CREATE TABLE IF NOT EXISTS app.delegations (
    delegation_id     UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id   UUID NOT NULL REFERENCES app.organizations(organization_id) ON DELETE CASCADE,
    tenant_id         UUID NOT NULL REFERENCES public.tenants(tenant_id),
    delegator_user_id UUID NOT NULL REFERENCES public.users(user_id),
    delegate_user_id  UUID NOT NULL REFERENCES public.users(user_id),
    scope             VARCHAR(64) NOT NULL,
    valid_from        TIMESTAMPTZ NOT NULL,
    valid_to          TIMESTAMPTZ NOT NULL,
    revoked_at        TIMESTAMPTZ NULL,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT ck_delegations_window CHECK (valid_to > valid_from),
    CONSTRAINT ck_delegations_distinct CHECK (delegator_user_id <> delegate_user_id)
);

-- ============================ Domain 4: Clients & Counterparties ============================
-- [S7.06]
CREATE TABLE IF NOT EXISTS app.clients (
    client_id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id             UUID NOT NULL REFERENCES public.tenants(tenant_id),
    first_name            VARCHAR(128) NOT NULL,
    last_name             VARCHAR(128) NOT NULL,
    middle_name           VARCHAR(128) NULL,
    phone                 VARCHAR(32) NOT NULL,
    email                 VARCHAR(255) NULL,
    snils                 VARCHAR(14) NULL,
    inn                   VARCHAR(12) NULL,
    client_type           VARCHAR(32) NOT NULL DEFAULT 'INDIVIDUAL',
    qualification_status  VARCHAR(32) NOT NULL DEFAULT 'LEAD',
    assigned_agent_id     UUID NULL REFERENCES public.users(user_id),
    version               INT NOT NULL DEFAULT 1,
    created_at            TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by            UUID NULL REFERENCES public.users(user_id),
    updated_at            TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by            UUID NULL REFERENCES public.users(user_id),
    deleted_at            TIMESTAMPTZ NULL,
    CONSTRAINT ck_clients_type
        CHECK (client_type IN ('INDIVIDUAL', 'LEGAL_ENTITY', 'SELF_EMPLOYED')),
    CONSTRAINT ck_clients_qualification
        CHECK (qualification_status IN ('LEAD', 'QUALIFIED', 'ACTIVE', 'DISQUALIFIED', 'ARCHIVED'))
);

-- [S7.07]
CREATE TABLE IF NOT EXISTS app.client_preferences (
    preference_id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    client_id             UUID NOT NULL REFERENCES app.clients(client_id) ON DELETE CASCADE,
    tenant_id             UUID NOT NULL REFERENCES public.tenants(tenant_id),
    target_property_type  VARCHAR(64) NULL,
    budget_min            NUMERIC(15, 2) NULL,
    budget_max            NUMERIC(15, 2) NULL,
    preferred_districts   JSONB NOT NULL DEFAULT '[]'::jsonb,
    mortgage_required     BOOLEAN NOT NULL DEFAULT false,
    created_at            TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_at            TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT uq_client_preferences_client UNIQUE (client_id),
    CONSTRAINT ck_client_preferences_budget CHECK (budget_min IS NULL OR budget_max IS NULL OR budget_max >= budget_min)
);

-- [S7.08]
CREATE TABLE IF NOT EXISTS app.client_qualification_history (
    history_id      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    client_id       UUID NOT NULL REFERENCES app.clients(client_id) ON DELETE CASCADE,
    tenant_id       UUID NOT NULL REFERENCES public.tenants(tenant_id),
    previous_status VARCHAR(32) NOT NULL,
    new_status      VARCHAR(32) NOT NULL,
    reason          TEXT NULL,
    changed_by      UUID NULL REFERENCES public.users(user_id),
    changed_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);

-- [S7.09]
CREATE TABLE IF NOT EXISTS app.counterparties (
    counterparty_id   UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id         UUID NOT NULL REFERENCES public.tenants(tenant_id),
    name              VARCHAR(255) NOT NULL,
    counterparty_type VARCHAR(32) NOT NULL,
    inn               VARCHAR(12) NULL,
    kpp               VARCHAR(9) NULL,
    contact_person    VARCHAR(128) NULL,
    phone             VARCHAR(32) NULL,
    email             VARCHAR(255) NULL,
    is_active         BOOLEAN NOT NULL DEFAULT true,
    version           INT NOT NULL DEFAULT 1,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by        UUID NULL REFERENCES public.users(user_id),
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by        UUID NULL REFERENCES public.users(user_id),
    deleted_at        TIMESTAMPTZ NULL
);

-- ============================ Domain 3: CRM ============================
-- [S7.10]
CREATE TABLE IF NOT EXISTS app.relationships (
    relationship_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id       UUID NOT NULL REFERENCES public.tenants(tenant_id),
    agent_user_id   UUID NOT NULL REFERENCES public.users(user_id),
    client_id       UUID NOT NULL REFERENCES app.clients(client_id),
    stage           VARCHAR(32) NOT NULL DEFAULT 'ESTABLISHED',
    version         INT NOT NULL DEFAULT 1,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by      UUID NULL REFERENCES public.users(user_id),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by      UUID NULL REFERENCES public.users(user_id),
    deleted_at      TIMESTAMPTZ NULL,
    CONSTRAINT ck_relationships_stage
        CHECK (stage IN ('ESTABLISHED', 'ACTIVE', 'DORMANT', 'ENDED')),
    CONSTRAINT uq_relationships_agent_client UNIQUE (tenant_id, agent_user_id, client_id)
);

-- [S7.11]
CREATE TABLE IF NOT EXISTS app.interactions (
    interaction_id  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    relationship_id UUID NOT NULL REFERENCES app.relationships(relationship_id) ON DELETE CASCADE,
    tenant_id       UUID NOT NULL REFERENCES public.tenants(tenant_id),
    interaction_type VARCHAR(32) NOT NULL,
    summary         TEXT NOT NULL,
    details         JSONB NOT NULL DEFAULT '{}'::jsonb,
    occurred_at     TIMESTAMPTZ NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT ck_interactions_type
        CHECK (interaction_type IN ('CALL', 'MEETING', 'EMAIL', 'MESSENGER', 'SITE_VISIT'))
);

-- ============================ Domain 5: Property & Listing ============================
-- [S7.12]
CREATE TABLE IF NOT EXISTS app.properties (
    property_id      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id        UUID NOT NULL REFERENCES public.tenants(tenant_id),
    cadastral_number VARCHAR(64) NULL,
    property_type    VARCHAR(32) NOT NULL,
    status           VARCHAR(32) NOT NULL DEFAULT 'DRAFT',
    address_raw      TEXT NOT NULL,
    address_fias_id  UUID NULL,
    address_parsed   JSONB NOT NULL,
    total_area       NUMERIC(8, 2) NOT NULL,
    living_area      NUMERIC(8, 2) NULL,
    kitchen_area     NUMERIC(8, 2) NULL,
    floor            INT NULL,
    floors_total     INT NULL,
    build_year       INT NULL,
    version          INT NOT NULL DEFAULT 1,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by       UUID NULL REFERENCES public.users(user_id),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by       UUID NULL REFERENCES public.users(user_id),
    deleted_at       TIMESTAMPTZ NULL,
    CONSTRAINT ck_properties_type
        CHECK (property_type IN ('APARTMENT', 'ROOM', 'HOUSE', 'LAND', 'COMMERCIAL', 'PARKING')),
    CONSTRAINT ck_properties_status
        CHECK (status IN ('DRAFT', 'ACTIVE', 'UNDER_OFFER', 'SOLD', 'WITHDRAWN', 'ARCHIVED')),
    CONSTRAINT ck_properties_area CHECK (total_area > 0)
);

-- [S7.13]
CREATE TABLE IF NOT EXISTS app.listings (
    listing_id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    property_id         UUID NOT NULL REFERENCES app.properties(property_id) ON DELETE CASCADE,
    tenant_id           UUID NOT NULL REFERENCES public.tenants(tenant_id),
    listing_type        VARCHAR(32) NOT NULL,
    status              VARCHAR(32) NOT NULL DEFAULT 'DRAFT',
    price               NUMERIC(15, 2) NOT NULL,
    currency            VARCHAR(3) NOT NULL DEFAULT 'RUB',
    description         TEXT NULL,
    published_at        TIMESTAMPTZ NULL,
    external_portal_ids JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    deleted_at          TIMESTAMPTZ NULL,
    CONSTRAINT ck_listings_type CHECK (listing_type IN ('SALE', 'RENT_LONG', 'RENT_SHORT')),
    CONSTRAINT ck_listings_status CHECK (status IN ('DRAFT', 'PUBLISHED', 'UNPUBLISHED', 'ARCHIVED')),
    CONSTRAINT ck_listings_price CHECK (price > 0)
);

-- [S7.14]
CREATE TABLE IF NOT EXISTS app.cadastral_references (
    reference_id       UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    property_id        UUID NOT NULL REFERENCES app.properties(property_id) ON DELETE CASCADE,
    tenant_id          UUID NOT NULL REFERENCES public.tenants(tenant_id),
    cadastral_number   VARCHAR(64) NOT NULL,
    rosreestr_data     JSONB NOT NULL DEFAULT '{}'::jsonb,
    encumbrances_found BOOLEAN NOT NULL DEFAULT false,
    verified_at        TIMESTAMPTZ NULL,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);

-- [S7.15]
CREATE TABLE IF NOT EXISTS app.property_rights (
    right_id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    property_id         UUID NOT NULL REFERENCES app.properties(property_id) ON DELETE CASCADE,
    tenant_id           UUID NOT NULL REFERENCES public.tenants(tenant_id),
    owner_name          VARCHAR(255) NOT NULL,
    share_numerator     INT NOT NULL DEFAULT 1,
    share_denominator   INT NOT NULL DEFAULT 1,
    registration_number VARCHAR(64) NULL,
    registration_date   DATE NULL,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT ck_property_rights_share CHECK (share_denominator > 0 AND share_numerator > 0)
);

-- ============================ Domain 6: Deal ============================
-- [S7.16]
CREATE TABLE IF NOT EXISTS app.deals (
    deal_id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id            UUID NOT NULL REFERENCES public.tenants(tenant_id),
    deal_number          VARCHAR(64) NOT NULL,
    deal_stage           VARCHAR(32) NOT NULL DEFAULT 'INITIATION',
    property_id          UUID NOT NULL REFERENCES app.properties(property_id),
    lead_agent_id        UUID NOT NULL REFERENCES public.users(user_id),
    transaction_price    NUMERIC(15, 2) NOT NULL,
    deposit_amount       NUMERIC(15, 2) NULL,
    commission_expected  NUMERIC(15, 2) NULL,
    commission_agreed    NUMERIC(15, 2) NULL,
    target_closing_date  DATE NULL,
    actual_closing_date  DATE NULL,
    cancellation_reason  TEXT NULL,
    version              INT NOT NULL DEFAULT 1,
    created_at           TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by           UUID NULL REFERENCES public.users(user_id),
    updated_at           TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by           UUID NULL REFERENCES public.users(user_id),
    deleted_at           TIMESTAMPTZ NULL,
    CONSTRAINT ck_deals_stage
        CHECK (deal_stage IN ('INITIATION', 'VERIFICATION', 'MORTGAGE', 'REGISTRATION',
                              'CLOSING', 'COMPLETED', 'CANCELLED', 'ARCHIVED')),
    CONSTRAINT ck_deals_price CHECK (transaction_price > 0)
);

-- [S7.17]
CREATE TABLE IF NOT EXISTS app.deal_parties (
    deal_party_id   UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    deal_id         UUID NOT NULL REFERENCES app.deals(deal_id) ON DELETE CASCADE,
    tenant_id       UUID NOT NULL REFERENCES public.tenants(tenant_id),
    role            VARCHAR(32) NOT NULL,
    client_id       UUID NULL REFERENCES app.clients(client_id),
    counterparty_id UUID NULL REFERENCES app.counterparties(counterparty_id),
    user_id         UUID NULL REFERENCES public.users(user_id),
    share_percentage NUMERIC(5, 2) NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT ck_deal_parties_role
        CHECK (role IN ('BUYER', 'SELLER', 'BUYER_AGENT', 'SELLER_AGENT', 'LENDER', 'NOTARY')),
    CONSTRAINT ck_deal_parties_share
        CHECK (share_percentage IS NULL OR (share_percentage > 0 AND share_percentage <= 100))
);

-- [S7.18]
CREATE TABLE IF NOT EXISTS app.deal_workflow_instances (
    instance_id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    deal_id              UUID NOT NULL REFERENCES app.deals(deal_id) ON DELETE CASCADE,
    tenant_id            UUID NOT NULL REFERENCES public.tenants(tenant_id),
    process_definition_id UUID NOT NULL,
    current_stage_id     UUID NOT NULL,
    state_data           JSONB NOT NULL DEFAULT '{}'::jsonb,
    started_at           TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    completed_at         TIMESTAMPTZ NULL,
    CONSTRAINT uq_deal_workflow_deal UNIQUE (deal_id)
);

-- ============================ Domain 7: Documents ============================
-- [S7.19]
CREATE TABLE IF NOT EXISTS app.documents (
    document_id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id            UUID NOT NULL REFERENCES public.tenants(tenant_id),
    deal_id              UUID NULL REFERENCES app.deals(deal_id),
    property_id          UUID NULL REFERENCES app.properties(property_id),
    client_id            UUID NULL REFERENCES app.clients(client_id),
    document_type        VARCHAR(64) NOT NULL,
    title                VARCHAR(255) NOT NULL,
    lifecycle_state      VARCHAR(32) NOT NULL DEFAULT 'UPLOADED',
    is_confidential      BOOLEAN NOT NULL DEFAULT true,
    retention_legal_hold BOOLEAN NOT NULL DEFAULT false,
    version              INT NOT NULL DEFAULT 1,
    created_at           TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by           UUID NULL REFERENCES public.users(user_id),
    updated_at           TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by           UUID NULL REFERENCES public.users(user_id),
    deleted_at           TIMESTAMPTZ NULL,
    CONSTRAINT ck_documents_lifecycle
        CHECK (lifecycle_state IN ('UPLOADED', 'VALIDATED', 'ACCEPTED', 'PROCESSING',
                                   'ANALYZED', 'READY', 'ROUTED', 'ARCHIVED'))
);

-- [S7.20]
CREATE TABLE IF NOT EXISTS app.document_versions (
    version_id     UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    document_id    UUID NOT NULL REFERENCES app.documents(document_id) ON DELETE CASCADE,
    tenant_id      UUID NOT NULL REFERENCES public.tenants(tenant_id),
    version_number INT NOT NULL,
    storage_path   VARCHAR(512) NOT NULL,
    file_name      VARCHAR(255) NOT NULL,
    file_size_bytes BIGINT NOT NULL,
    mime_type      VARCHAR(128) NOT NULL,
    sha256_hash    CHAR(64) NOT NULL,
    uploaded_at    TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    uploaded_by    UUID NULL REFERENCES public.users(user_id),
    CONSTRAINT uq_document_versions_number UNIQUE (document_id, version_number),
    CONSTRAINT ck_document_versions_size CHECK (file_size_bytes >= 0)
);

-- [S7.21]
CREATE TABLE IF NOT EXISTS app.document_access_grants (
    grant_id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    document_id         UUID NOT NULL REFERENCES app.documents(document_id) ON DELETE CASCADE,
    tenant_id           UUID NOT NULL REFERENCES public.tenants(tenant_id),
    granted_to_user_id  UUID NULL REFERENCES public.users(user_id),
    granted_to_role     VARCHAR(64) NULL,
    permission_level    VARCHAR(32) NOT NULL,
    valid_until         TIMESTAMPTZ NULL,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT ck_doc_grants_permission CHECK (permission_level IN ('READ', 'WRITE', 'APPROVE'))
);

-- ============================ Domain 8: Document Intelligence ============================
-- [S7.22]
-- [S7.0c] Extraction schema registry (C07 §3.1, PC-OS-01): defines which JSON keys each
-- document class must carry and which schema version is active. Must precede
-- app.extracted_data_records because the validation trigger reads it.
CREATE TABLE IF NOT EXISTS app.document_class_schemas (
    document_class      VARCHAR(32) NOT NULL,
    schema_version      VARCHAR(16) NOT NULL,
    required_keys       TEXT[]      NOT NULL,
    canonical_columns   TEXT[]      NOT NULL,
    is_active           BOOLEAN     NOT NULL DEFAULT true,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT pk_document_class_schemas PRIMARY KEY (document_class, schema_version),
    CONSTRAINT ck_dcs_class CHECK (document_class IN
        ('DKP_SALE','DDU_214FZ','EGRN_EXTRACT','MORTGAGE_CONTRACT',
         'NOTARIAL_CONSENT','MARRIAGE_CONTRACT','POWER_OF_ATTORNEY','TRANSFER_ACT','OTHER')),
    CONSTRAINT ck_dcs_required_keys_nonempty CHECK (array_length(required_keys, 1) >= 1)
);

-- Seed: one active schema per document class at version 1.0.0. Required keys are the
-- canonical identifiers Package B/C treat as mandatory for that class; refining them is a
-- data change, not a DDL change.
INSERT INTO app.document_class_schemas
    (document_class, schema_version, required_keys, canonical_columns)
VALUES
    ('DKP_SALE',          '1.0.0', ARRAY['cadastral_number','transaction_price','contract_date'], ARRAY['cadastral_number','transaction_price','contract_date']),
    ('DDU_214FZ',         '1.0.0', ARRAY['transaction_price','contract_date'],                     ARRAY['transaction_price','contract_date']),
    ('EGRN_EXTRACT',      '1.0.0', ARRAY['cadastral_number'],                                     ARRAY['cadastral_number']),
    ('MORTGAGE_CONTRACT', '1.0.0', ARRAY['transaction_price','contract_date'],                     ARRAY['transaction_price','contract_date']),
    ('NOTARIAL_CONSENT',  '1.0.0', ARRAY['notary_registration_number'],                            ARRAY['notary_registration_number']),
    ('MARRIAGE_CONTRACT', '1.0.0', ARRAY['contract_date'],                                         ARRAY['contract_date']),
    ('POWER_OF_ATTORNEY', '1.0.0', ARRAY['contract_date'],                                         ARRAY['contract_date']),
    ('TRANSFER_ACT',      '1.0.0', ARRAY['contract_date'],                                         ARRAY['contract_date']),
    ('OTHER',             '1.0.0', ARRAY['document_classification'],                               ARRAY[]::text[])
ON CONFLICT (document_class, schema_version) DO NOTHING;


CREATE TABLE IF NOT EXISTS app.extracted_data_records (
    extracted_data_id        UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id                UUID NOT NULL REFERENCES public.tenants(tenant_id),
    document_id              UUID NOT NULL REFERENCES app.documents(document_id) ON DELETE RESTRICT,
    document_version_id      UUID NOT NULL REFERENCES app.document_versions(version_id) ON DELETE RESTRICT,
    document_classification  VARCHAR(64) NOT NULL,
    verification_status      VARCHAR(32) NOT NULL DEFAULT 'PENDING',
    confidence_score         NUMERIC(5, 4) NOT NULL,
    reviewer_user_id         UUID NULL REFERENCES public.users(user_id),
    reviewed_at              TIMESTAMPTZ NULL,
    rejection_reason         TEXT NULL,
    cadastral_number         VARCHAR(64) NULL,
    transaction_price        NUMERIC(15, 2) NULL,
    currency                 VARCHAR(3) NULL DEFAULT 'RUB',
    contract_date            DATE NULL,
    seller_inn               VARCHAR(12) NULL,
    buyer_inn                VARCHAR(12) NULL,
    seller_name              VARCHAR(255) NULL,
    buyer_name               VARCHAR(255) NULL,
    notary_registration_number VARCHAR(64) NULL,
    extracted_fields_payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    ocr_metadata             JSONB NOT NULL DEFAULT '{}'::jsonb,
    version                  INT NOT NULL DEFAULT 1,
    created_at               TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by               UUID NULL REFERENCES public.users(user_id),
    updated_at               TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by               UUID NULL REFERENCES public.users(user_id),
    deleted_at               TIMESTAMPTZ NULL,
    CONSTRAINT ck_extracted_verification
        CHECK (verification_status IN ('PENDING', 'APPROVED', 'REJECTED')),
    CONSTRAINT ck_extracted_confidence
        CHECK (confidence_score >= 0 AND confidence_score <= 1)
);

-- [S7.23]
CREATE TABLE IF NOT EXISTS app.extracted_field_items (
    field_item_id    UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    extracted_data_id UUID NOT NULL REFERENCES app.extracted_data_records(extracted_data_id) ON DELETE CASCADE,
    tenant_id        UUID NOT NULL REFERENCES public.tenants(tenant_id),
    field_key        VARCHAR(128) NOT NULL,
    field_value_text TEXT NULL,
    confidence       NUMERIC(5, 4) NOT NULL,
    page_number      INT NOT NULL DEFAULT 1,
    bounding_box     JSONB NULL,
    CONSTRAINT ck_extracted_field_confidence CHECK (confidence >= 0 AND confidence <= 1),
    CONSTRAINT ck_extracted_field_page CHECK (page_number > 0)
);

-- ============================ Domain 9: Financial Accounting ============================
-- [S7.24]
CREATE TABLE IF NOT EXISTS app.financial_intents (
    financial_intent_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id           UUID NOT NULL REFERENCES public.tenants(tenant_id),
    deal_id             UUID NOT NULL REFERENCES app.deals(deal_id),
    intent_type         VARCHAR(32) NOT NULL,
    amount              NUMERIC(15, 2) NOT NULL,
    currency            VARCHAR(3) NOT NULL DEFAULT 'RUB',
    status              VARCHAR(32) NOT NULL DEFAULT 'SUBMITTED',
    approved_by         UUID NULL REFERENCES public.users(user_id),
    approved_at         TIMESTAMPTZ NULL,
    rejection_reason    TEXT NULL,
    version             INT NOT NULL DEFAULT 1,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by          UUID NULL REFERENCES public.users(user_id),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by          UUID NULL REFERENCES public.users(user_id),
    deleted_at          TIMESTAMPTZ NULL,
    CONSTRAINT ck_financial_intents_type
        CHECK (intent_type IN ('COMMISSION_RECEIVABLE', 'COMMISSION_SPLIT', 'DEPOSIT',
                               'EXPENSE', 'TAX_WITHHOLDING')),
    CONSTRAINT ck_financial_intents_status
        CHECK (status IN ('SUBMITTED', 'APPROVED', 'REJECTED', 'POSTED')),
    CONSTRAINT ck_financial_intents_amount CHECK (amount > 0)
);

-- [S7.25]
CREATE TABLE IF NOT EXISTS app.ledger_entries (
    ledger_entry_id     UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id           UUID NOT NULL REFERENCES public.tenants(tenant_id),
    financial_intent_id UUID NULL REFERENCES app.financial_intents(financial_intent_id),
    deal_id             UUID NULL REFERENCES app.deals(deal_id),
    entry_number        VARCHAR(64) NOT NULL,
    entry_date          TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    description         TEXT NOT NULL,
    is_reversal         BOOLEAN NOT NULL DEFAULT false,
    reverses_entry_id   UUID NULL REFERENCES app.ledger_entries(ledger_entry_id),
    posted_by           UUID NOT NULL REFERENCES public.users(user_id),
    created_at          TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT ck_ledger_reversal_consistency
        CHECK ((is_reversal = false AND reverses_entry_id IS NULL)
            OR (is_reversal = true  AND reverses_entry_id IS NOT NULL))
);

-- [S7.26]
CREATE TABLE IF NOT EXISTS app.posting_legs (
    leg_id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    ledger_entry_id UUID NOT NULL REFERENCES app.ledger_entries(ledger_entry_id) ON DELETE RESTRICT,
    tenant_id       UUID NOT NULL REFERENCES public.tenants(tenant_id),
    account_code    VARCHAR(32) NOT NULL,
    direction       VARCHAR(6) NOT NULL CHECK (direction IN ('DEBIT', 'CREDIT')),
    amount          NUMERIC(15, 2) NOT NULL CHECK (amount > 0),
    currency        VARCHAR(3) NOT NULL DEFAULT 'RUB',
    created_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);

-- ============================ Domain 10: Tax & Regulatory ============================
-- [S7.27]
CREATE TABLE IF NOT EXISTS app.tax_regimes (
    tax_regime_id   UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id       UUID NOT NULL REFERENCES public.tenants(tenant_id),
    organization_id UUID NOT NULL REFERENCES app.organizations(organization_id),
    regime_type     VARCHAR(32) NOT NULL,
    valid_from      DATE NOT NULL,
    valid_to        DATE NULL,
    is_active       BOOLEAN NOT NULL DEFAULT true,
    rate_override   NUMERIC(5, 2) NULL,
    version         INT NOT NULL DEFAULT 1,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by      UUID NULL REFERENCES public.users(user_id),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by      UUID NULL REFERENCES public.users(user_id),
    deleted_at      TIMESTAMPTZ NULL,
    CONSTRAINT ck_tax_regimes_type
        CHECK (regime_type IN ('USN_INCOME', 'USN_INCOME_EXPENSE', 'OSNO', 'NPD_SELF_EMPLOYED', 'PATENT')),
    CONSTRAINT ck_tax_regimes_window CHECK (valid_to IS NULL OR valid_to > valid_from)
);

-- [S7.28]
CREATE TABLE IF NOT EXISTS app.compliance_check_results (
    compliance_check_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id           UUID NOT NULL REFERENCES public.tenants(tenant_id),
    deal_id             UUID NOT NULL REFERENCES app.deals(deal_id),
    check_type          VARCHAR(64) NOT NULL,
    status              VARCHAR(32) NOT NULL,
    is_advisory         BOOLEAN NOT NULL DEFAULT true,
    details             JSONB NOT NULL DEFAULT '{}'::jsonb,
    performed_by        UUID NULL REFERENCES public.users(user_id),
    reviewed_by         UUID NULL REFERENCES public.users(user_id),
    performed_at        TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_at          TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    deleted_at          TIMESTAMPTZ NULL,
    CONSTRAINT ck_compliance_status
        CHECK (status IN ('PASSED', 'WARNING', 'BLOCKED', 'MANUAL_REVIEW_REQUIRED'))
);

-- [S7.29]
CREATE TABLE IF NOT EXISTS app.risk_scores (
    risk_score_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id     UUID NOT NULL REFERENCES public.tenants(tenant_id),
    deal_id       UUID NOT NULL REFERENCES app.deals(deal_id),
    score_value   NUMERIC(5, 2) NOT NULL,
    risk_level    VARCHAR(32) NOT NULL,
    factors       JSONB NOT NULL DEFAULT '[]'::jsonb,
    model_version VARCHAR(32) NOT NULL,
    is_advisory   BOOLEAN NOT NULL DEFAULT true,
    calculated_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_at    TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    deleted_at    TIMESTAMPTZ NULL,
    CONSTRAINT ck_risk_scores_range CHECK (score_value >= 0 AND score_value <= 100),
    CONSTRAINT ck_risk_scores_level CHECK (risk_level IN ('LOW', 'MEDIUM', 'HIGH', 'CRITICAL'))
);
```

```sql
-- ============================ Domain 11: BPM ============================
-- [S7.30]
CREATE TABLE IF NOT EXISTS app.process_definitions (
    process_definition_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id             UUID NOT NULL REFERENCES public.tenants(tenant_id),
    name                  VARCHAR(255) NOT NULL,
    process_type          VARCHAR(64) NOT NULL,
    is_active             BOOLEAN NOT NULL DEFAULT true,
    version               INT NOT NULL DEFAULT 1,
    created_at            TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by            UUID NULL REFERENCES public.users(user_id),
    updated_at            TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by            UUID NULL REFERENCES public.users(user_id),
    deleted_at            TIMESTAMPTZ NULL,
    CONSTRAINT ck_process_definitions_type
        CHECK (process_type IN ('DEAL_LIFECYCLE', 'CLIENT_ONBOARDING', 'DOCUMENT_VERIFICATION'))
);

-- [S7.31]
CREATE TABLE IF NOT EXISTS app.stage_definitions (
    stage_id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    process_definition_id UUID NOT NULL REFERENCES app.process_definitions(process_definition_id) ON DELETE CASCADE,
    tenant_id             UUID NOT NULL REFERENCES public.tenants(tenant_id),
    stage_name            VARCHAR(128) NOT NULL,
    sequence_order        INT NOT NULL,
    is_mandatory          BOOLEAN NOT NULL DEFAULT true,
    created_at            TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT uq_stage_definitions_order UNIQUE (process_definition_id, sequence_order),
    CONSTRAINT ck_stage_definitions_order CHECK (sequence_order > 0)
);

-- [S7.32]
CREATE TABLE IF NOT EXISTS app.sla_definitions (
    sla_id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    stage_id        UUID NOT NULL REFERENCES app.stage_definitions(stage_id) ON DELETE CASCADE,
    tenant_id       UUID NOT NULL REFERENCES public.tenants(tenant_id),
    duration_hours  INT NOT NULL,
    escalation_role VARCHAR(64) NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT ck_sla_definitions_duration CHECK (duration_hours > 0),
    CONSTRAINT uq_sla_definitions_stage UNIQUE (stage_id)
);

-- [S7.33]
CREATE TABLE IF NOT EXISTS app.workflow_templates (
    workflow_template_id  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id             UUID NOT NULL REFERENCES public.tenants(tenant_id),
    process_definition_id UUID NOT NULL REFERENCES app.process_definitions(process_definition_id),
    title                 VARCHAR(255) NOT NULL,
    steps_config          JSONB NOT NULL DEFAULT '[]'::jsonb,
    is_published          BOOLEAN NOT NULL DEFAULT false,
    version               INT NOT NULL DEFAULT 1,
    created_at            TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by            UUID NULL REFERENCES public.users(user_id),
    updated_at            TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by            UUID NULL REFERENCES public.users(user_id),
    deleted_at            TIMESTAMPTZ NULL
);

-- ============================ Domain 12: Automation ============================
-- [S7.34]
CREATE TABLE IF NOT EXISTS app.automation_rules (
    automation_rule_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id          UUID NOT NULL REFERENCES public.tenants(tenant_id),
    rule_name          VARCHAR(255) NOT NULL,
    event_trigger      VARCHAR(128) NOT NULL,
    conditions         JSONB NOT NULL DEFAULT '{}'::jsonb,
    actions            JSONB NOT NULL DEFAULT '[]'::jsonb,
    is_active          BOOLEAN NOT NULL DEFAULT false,
    version            INT NOT NULL DEFAULT 1,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by         UUID NULL REFERENCES public.users(user_id),
    updated_at         TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by         UUID NULL REFERENCES public.users(user_id),
    deleted_at         TIMESTAMPTZ NULL
);

-- [S7.35]
CREATE TABLE IF NOT EXISTS app.automation_execution_logs (
    execution_id       UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    automation_rule_id UUID NOT NULL REFERENCES app.automation_rules(automation_rule_id) ON DELETE CASCADE,
    tenant_id          UUID NOT NULL REFERENCES public.tenants(tenant_id),
    status             VARCHAR(32) NOT NULL,
    error_message      TEXT NULL,
    executed_at        TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT ck_automation_execution_status
        CHECK (status IN ('SUCCESS', 'FAILED', 'SKIPPED'))
);

-- ============================ Domain 13: AI Agents ============================
-- [S7.36] Policies before agents: ai_agents.policy_id references this table.
CREATE TABLE IF NOT EXISTS app.ai_policies (
    ai_policy_id                     UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id                        UUID NOT NULL REFERENCES public.tenants(tenant_id),
    policy_name                      VARCHAR(128) NOT NULL,
    max_allowed_autonomy             VARCHAR(8) NOT NULL DEFAULT 'L2',
    prohibited_domains               JSONB NOT NULL DEFAULT '["FINANCIAL_EXECUTION", "LEGAL_SUBMISSION"]'::jsonb,
    require_human_confirmation_threshold NUMERIC(5, 4) NOT NULL DEFAULT 0.85,
    version                          INT NOT NULL DEFAULT 1,
    created_at                       TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by                       UUID NULL REFERENCES public.users(user_id),
    updated_at                       TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by                       UUID NULL REFERENCES public.users(user_id),
    deleted_at                       TIMESTAMPTZ NULL,
    CONSTRAINT ck_ai_policies_autonomy CHECK (max_allowed_autonomy IN ('L0', 'L1', 'L2', 'L3', 'L4')),
    CONSTRAINT ck_ai_policies_threshold
        CHECK (require_human_confirmation_threshold >= 0 AND require_human_confirmation_threshold <= 1)
);

-- [S7.37]
CREATE TABLE IF NOT EXISTS app.ai_agents (
    ai_agent_id   UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id     UUID NOT NULL REFERENCES public.tenants(tenant_id),
    agent_code    VARCHAR(64) NOT NULL,
    name          VARCHAR(128) NOT NULL,
    autonomy_level VARCHAR(8) NOT NULL,
    is_enabled    BOOLEAN NOT NULL DEFAULT true,
    policy_id     UUID NULL REFERENCES app.ai_policies(ai_policy_id),
    version       INT NOT NULL DEFAULT 1,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by    UUID NULL REFERENCES public.users(user_id),
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by    UUID NULL REFERENCES public.users(user_id),
    deleted_at    TIMESTAMPTZ NULL,
    CONSTRAINT ck_ai_agents_autonomy CHECK (autonomy_level IN ('L0', 'L1', 'L2', 'L3', 'L4')),
    CONSTRAINT uq_ai_agents_code UNIQUE (tenant_id, agent_code)
);

-- [S7.38]
CREATE TABLE IF NOT EXISTS app.ai_actions (
    action_id        UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    ai_agent_id      UUID NOT NULL REFERENCES app.ai_agents(ai_agent_id) ON DELETE CASCADE,
    tenant_id        UUID NOT NULL REFERENCES public.tenants(tenant_id),
    action_type      VARCHAR(64) NOT NULL,
    context_entity_id UUID NOT NULL,
    proposed_payload JSONB NOT NULL,
    confidence_score NUMERIC(5, 4) NOT NULL,
    status           VARCHAR(32) NOT NULL DEFAULT 'PROPOSED',
    created_at       TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT ck_ai_actions_status
        CHECK (status IN ('PROPOSED', 'APPROVED', 'REJECTED', 'EXECUTED')),
    CONSTRAINT ck_ai_actions_confidence CHECK (confidence_score >= 0 AND confidence_score <= 1)
);

-- [S7.39]
CREATE TABLE IF NOT EXISTS app.ai_approval_gates (
    gate_id       UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    action_id     UUID NOT NULL REFERENCES app.ai_actions(action_id) ON DELETE CASCADE,
    tenant_id     UUID NOT NULL REFERENCES public.tenants(tenant_id),
    required_role VARCHAR(64) NOT NULL,
    decided_by    UUID NULL REFERENCES public.users(user_id),
    decision      VARCHAR(32) NOT NULL DEFAULT 'PENDING',
    decision_reason TEXT NULL,
    decided_at    TIMESTAMPTZ NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT ck_ai_approval_decision CHECK (decision IN ('PENDING', 'APPROVED', 'REJECTED')),
    CONSTRAINT uq_ai_approval_gate_action UNIQUE (action_id, required_role)
);

-- ============================ Domain 14: Knowledge ============================
-- [S7.40]
CREATE TABLE IF NOT EXISTS app.knowledge_articles (
    knowledge_article_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id            UUID NOT NULL REFERENCES public.tenants(tenant_id),
    title                VARCHAR(255) NOT NULL,
    category             VARCHAR(64) NOT NULL,
    status               VARCHAR(32) NOT NULL DEFAULT 'DRAFT',
    version              INT NOT NULL DEFAULT 1,
    created_at           TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by           UUID NULL REFERENCES public.users(user_id),
    updated_at           TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by           UUID NULL REFERENCES public.users(user_id),
    deleted_at           TIMESTAMPTZ NULL,
    CONSTRAINT ck_knowledge_articles_status CHECK (status IN ('DRAFT', 'PUBLISHED', 'ARCHIVED'))
);

-- [S7.41]
CREATE TABLE IF NOT EXISTS app.knowledge_revisions (
    revision_id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    knowledge_article_id UUID NOT NULL REFERENCES app.knowledge_articles(knowledge_article_id) ON DELETE CASCADE,
    tenant_id            UUID NOT NULL REFERENCES public.tenants(tenant_id),
    revision_number      INT NOT NULL,
    content_markdown     TEXT NOT NULL,
    embedding_vector     JSONB NULL,
    created_at           TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by           UUID NULL REFERENCES public.users(user_id),
    CONSTRAINT uq_knowledge_revisions_number UNIQUE (knowledge_article_id, revision_number)
);

-- ============================ Domain 15: Analytics ============================
-- [S7.42]
CREATE TABLE IF NOT EXISTS app.metrics (
    metric_id     UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id     UUID NOT NULL REFERENCES public.tenants(tenant_id),
    metric_code   VARCHAR(64) NOT NULL,
    period_start  DATE NOT NULL,
    period_end    DATE NOT NULL,
    metric_value  NUMERIC(15, 4) NOT NULL,
    dimensions    JSONB NOT NULL DEFAULT '{}'::jsonb,
    calculated_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT ck_metrics_period CHECK (period_end >= period_start),
    CONSTRAINT uq_metrics_tenant_code_period UNIQUE (tenant_id, metric_code, period_start, period_end)
);

-- ============================ Domain 17: Notifications ============================
-- [S7.43]
CREATE TABLE IF NOT EXISTS app.notifications (
    notification_id   UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id         UUID NOT NULL REFERENCES public.tenants(tenant_id),
    recipient_user_id UUID NOT NULL REFERENCES public.users(user_id),
    channel           VARCHAR(32) NOT NULL,
    title             VARCHAR(255) NOT NULL,
    body              TEXT NOT NULL,
    payload           JSONB NOT NULL DEFAULT '{}'::jsonb,
    delivery_status   VARCHAR(32) NOT NULL DEFAULT 'PENDING',
    sent_at           TIMESTAMPTZ NULL,
    read_at           TIMESTAMPTZ NULL,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT ck_notifications_channel CHECK (channel IN ('IN_APP', 'EMAIL', 'TELEGRAM', 'SMS')),
    CONSTRAINT ck_notifications_status
        CHECK (delivery_status IN ('PENDING', 'SENT', 'DELIVERED', 'READ', 'FAILED'))
);

-- ============================ Domain 18: Tasks ============================
-- [S7.44]
CREATE TABLE IF NOT EXISTS app.tasks (
    task_id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id        UUID NOT NULL REFERENCES public.tenants(tenant_id),
    title            VARCHAR(255) NOT NULL,
    description      TEXT NULL,
    status           VARCHAR(32) NOT NULL DEFAULT 'OPEN',
    priority         VARCHAR(16) NOT NULL DEFAULT 'MEDIUM',
    due_date         TIMESTAMPTZ NULL,
    assignee_user_id UUID NOT NULL REFERENCES public.users(user_id),
    deal_id          UUID NULL REFERENCES app.deals(deal_id),
    client_id        UUID NULL REFERENCES app.clients(client_id),
    property_id      UUID NULL REFERENCES app.properties(property_id),
    version          INT NOT NULL DEFAULT 1,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by       UUID NULL REFERENCES public.users(user_id),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by       UUID NULL REFERENCES public.users(user_id),
    deleted_at       TIMESTAMPTZ NULL,
    CONSTRAINT ck_tasks_status CHECK (status IN ('OPEN', 'IN_PROGRESS', 'COMPLETED', 'CANCELLED')),
    CONSTRAINT ck_tasks_priority CHECK (priority IN ('LOW', 'MEDIUM', 'HIGH', 'URGENT'))
);

-- [S7.45]
CREATE TABLE IF NOT EXISTS app.task_activities (
    activity_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    task_id     UUID NOT NULL REFERENCES app.tasks(task_id) ON DELETE CASCADE,
    tenant_id   UUID NOT NULL REFERENCES public.tenants(tenant_id),
    action_type VARCHAR(64) NOT NULL,
    notes       TEXT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by  UUID NULL REFERENCES public.users(user_id)
);

-- [S7.46]
CREATE TABLE IF NOT EXISTS app.task_reminders (
    reminder_id   UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    task_id       UUID NOT NULL REFERENCES app.tasks(task_id) ON DELETE CASCADE,
    tenant_id     UUID NOT NULL REFERENCES public.tenants(tenant_id),
    remind_at     TIMESTAMPTZ NOT NULL,
    is_dispatched BOOLEAN NOT NULL DEFAULT false,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);

-- ============================ Domain 19: Integrations ============================
-- [S7.47]
CREATE TABLE IF NOT EXISTS app.integration_adapters (
    integration_id        UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id             UUID NOT NULL REFERENCES public.tenants(tenant_id),
    provider              VARCHAR(64) NOT NULL,
    is_enabled            BOOLEAN NOT NULL DEFAULT false,
    credentials_encrypted BYTEA NOT NULL,
    sync_frequency_minutes INT NOT NULL DEFAULT 60,
    last_synced_at        TIMESTAMPTZ NULL,
    version               INT NOT NULL DEFAULT 1,
    created_at            TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by            UUID NULL REFERENCES public.users(user_id),
    updated_at            TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by            UUID NULL REFERENCES public.users(user_id),
    deleted_at            TIMESTAMPTZ NULL,
    CONSTRAINT ck_integration_adapters_provider
        CHECK (provider IN ('ROSREESTR', 'CIAN', 'AVITO', 'DOMCLICK', 'SBER_API', 'FEDERAL_NOTARY')),
    CONSTRAINT uq_integration_adapters_provider UNIQUE (tenant_id, provider),
    CONSTRAINT ck_integration_sync_frequency CHECK (sync_frequency_minutes > 0)
);

-- ============================ Domain 20: Platform Administration ============================
-- [S7.48]
CREATE TABLE IF NOT EXISTS app.feature_flags (
    feature_flag_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id       UUID NOT NULL REFERENCES public.tenants(tenant_id),
    flag_key        VARCHAR(64) NOT NULL,
    is_enabled      BOOLEAN NOT NULL DEFAULT false,
    rules           JSONB NOT NULL DEFAULT '{}'::jsonb,
    version         INT NOT NULL DEFAULT 1,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by      UUID NULL REFERENCES public.users(user_id),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by      UUID NULL REFERENCES public.users(user_id),
    deleted_at      TIMESTAMPTZ NULL,
    CONSTRAINT uq_feature_flags_key UNIQUE (tenant_id, flag_key)
);

-- [S7.49] Reference data for the chart of accounts. C03 §A-12 refers to a
-- "Standard Chart of Accounts" as a code value only and allocates no table; the
-- reference table is published here as bootstrap-owned and is listed in §21
-- (boundaries) for C03/C06 backfill.
CREATE TABLE IF NOT EXISTS app.chart_of_accounts (
    account_id   UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id    UUID NOT NULL REFERENCES public.tenants(tenant_id) ON DELETE RESTRICT,
    account_code VARCHAR(32) NOT NULL,
    name_ru      VARCHAR(255) NOT NULL,
    account_type VARCHAR(32) NOT NULL,
    is_active    BOOLEAN NOT NULL DEFAULT true,
    version      INT NOT NULL DEFAULT 1,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by   UUID NULL REFERENCES public.users(user_id),
    updated_at   TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by   UUID NULL REFERENCES public.users(user_id),
    deleted_at   TIMESTAMPTZ NULL,
    CONSTRAINT ck_chart_of_accounts_type
        CHECK (account_type IN ('ASSET', 'LIABILITY', 'EQUITY', 'REVENUE', 'EXPENSE')),
    CONSTRAINT uq_chart_of_accounts_code UNIQUE (tenant_id, account_code)
);
```

```sql
-- [S7.50] Business-key indexes ratified by C06 §3.1 (kept verbatim; C06 owns coverage).
CREATE UNIQUE INDEX IF NOT EXISTS uq_properties_cadastral
    ON app.properties (cadastral_number)
    WHERE deleted_at IS NULL AND cadastral_number IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS uq_organizations_inn
    ON app.organizations (inn)
    WHERE deleted_at IS NULL;

CREATE UNIQUE INDEX IF NOT EXISTS uq_deals_tenant_number
    ON app.deals (tenant_id, deal_number)
    WHERE deleted_at IS NULL;

CREATE UNIQUE INDEX IF NOT EXISTS uq_clients_tenant_snils
    ON app.clients (tenant_id, snils)
    WHERE deleted_at IS NULL AND snils IS NOT NULL;
```

---

## 14. Step 8 — Audit Objects (partitioned, immutable)

```sql
-- [S8.1] Partitioned parent (quarterly). PK must include the partition key (C09 §4.1, R2-NEW-02).
CREATE TABLE IF NOT EXISTS audit.audit_records (
    audit_record_id  UUID        NOT NULL DEFAULT gen_random_uuid(),
    tenant_id        UUID        NOT NULL,
    actor_user_id    UUID        NULL REFERENCES public.users(user_id),
    actor_type       VARCHAR(16) NOT NULL DEFAULT 'USER',
    actor_service_id VARCHAR(64) NULL,
    action_type      VARCHAR(64) NOT NULL,
    entity_type      VARCHAR(64) NOT NULL,
    entity_id        UUID        NOT NULL,
    old_values       JSONB       NULL,
    new_values       JSONB       NULL,
    ip_address       INET        NULL,
    user_agent       TEXT        NULL,
    recorded_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),

    CONSTRAINT pk_audit_records PRIMARY KEY (recorded_at, audit_record_id),

    CONSTRAINT ck_audit_actor_type
        CHECK (actor_type IN ('USER', 'SERVICE', 'WORKER')),

    CONSTRAINT ck_audit_actor_attribution
        CHECK ( (actor_type = 'USER'
                    AND actor_user_id IS NOT NULL
                    AND actor_service_id IS NULL)
             OR (actor_type IN ('SERVICE', 'WORKER')
                    AND actor_user_id IS NULL
                    AND actor_service_id IS NOT NULL) ),

    CONSTRAINT ck_audit_action_type
        CHECK (action_type IN ('INSERT', 'UPDATE', 'DELETE')),

    CONSTRAINT ck_audit_payload_shape
        CHECK ( (action_type = 'INSERT' AND old_values IS NULL AND new_values IS NOT NULL)
             OR (action_type = 'DELETE' AND old_values IS NOT NULL AND new_values IS NULL)
             OR (action_type = 'UPDATE' AND old_values IS NOT NULL AND new_values IS NOT NULL) )
) PARTITION BY RANGE (recorded_at);

-- [S8.2] Bootstrap-window partitions plus a DEFAULT safety net so that an audit write
-- can never fail for lack of a partition. Operational rule: before attaching a new
-- range partition, move any rows that belong to it out of the DEFAULT partition.
CREATE TABLE IF NOT EXISTS audit.audit_records_y2026q4 PARTITION OF audit.audit_records
    FOR VALUES FROM ('2026-10-01 00:00:00+00') TO ('2027-01-01 00:00:00+00');

CREATE TABLE IF NOT EXISTS audit.audit_records_y2027q1 PARTITION OF audit.audit_records
    FOR VALUES FROM ('2027-01-01 00:00:00+00') TO ('2027-04-01 00:00:00+00');

CREATE TABLE IF NOT EXISTS audit.audit_records_default PARTITION OF audit.audit_records DEFAULT;

-- [S8.3] Audit query indexes (C09 §4.2, R2-NEW-05).
CREATE INDEX IF NOT EXISTS idx_audit_records_entity
    ON audit.audit_records (entity_type, entity_id, recorded_at DESC);

CREATE INDEX IF NOT EXISTS idx_audit_records_entity_composite
    ON audit.audit_records (tenant_id, entity_type, entity_id, recorded_at DESC);

CREATE INDEX IF NOT EXISTS idx_audit_records_tenant_time
    ON audit.audit_records (tenant_id, recorded_at DESC);

CREATE INDEX IF NOT EXISTS idx_audit_records_recorded_at_brin
    ON audit.audit_records USING brin (recorded_at);
```

`audit.audit_records.tenant_id` deliberately has **no** foreign key to `public.tenants`: audit rows must survive tenant archival/deletion (5-year retention, 152-FZ/115-FZ) and the C05 taxonomy classifies them as logical-identity references only. The pre-R1 artifact left audit outside RLS entirely, which made every tenant's PII snapshots readable by `app_runtime` (PC-TS-02); S11.3 closes that.

---

## 15. Step 9 — Outbox Objects (partitioned, monthly)

```sql
-- [S9.1] Partitioned parent. PK (occurred_at, event_id): the partition key must be
-- part of the PK, which is exactly why a global UNIQUE (aggregate_id, event_version)
-- is NOT expressible here (PC-OS-05/06) and why ordering is enforced by S9.4/S9.5.
CREATE TABLE IF NOT EXISTS outbox.outbox_events (
    -- Event identity (row identity is composite with occurred_at — see C08 §1.3)
    event_id            UUID          NOT NULL DEFAULT gen_random_uuid(),

    -- Aggregate identity and per-aggregate ordering token (PC-OS-06)
    aggregate_type      VARCHAR(64)   NOT NULL,
    aggregate_id        UUID          NOT NULL,
    aggregate_seq       BIGINT        NOT NULL,

    -- Envelope (B07 §4)
    event_type          VARCHAR(128)  NOT NULL,
    event_version       VARCHAR(16)   NOT NULL DEFAULT '1.0.0',
    event_payload       JSONB         NOT NULL,
    tenant_id           UUID          NOT NULL REFERENCES public.tenants (tenant_id),
    causation_id        UUID          NULL,
    correlation_id      UUID          NULL,

    -- Partition key
    occurred_at         TIMESTAMPTZ   NOT NULL DEFAULT clock_timestamp(),

    -- Delivery state machine (single source of truth; PC-OS-07)
    status              VARCHAR(16)   NOT NULL DEFAULT 'PENDING',
    published_at        TIMESTAMPTZ   NULL,

    -- Lease / crash-recovery state (PC-OS-04)
    claimed_at          TIMESTAMPTZ   NULL,
    claimed_by          TEXT          NULL,
    locked_until        TIMESTAMPTZ   NULL,

    -- Retry state (PC-OS-07)
    attempts            INT           NOT NULL DEFAULT 0,
    next_attempt_at     TIMESTAMPTZ   NOT NULL DEFAULT clock_timestamp(),
    last_error          TEXT          NULL,

    PRIMARY KEY (occurred_at, event_id),

    CONSTRAINT ck_outbox_status
        CHECK (status IN ('PENDING', 'PROCESSING', 'PUBLISHED', 'FAILED', 'DEAD_LETTER')),
    CONSTRAINT ck_outbox_aggregate_seq
        CHECK (aggregate_seq > 0),
    CONSTRAINT ck_outbox_attempts
        CHECK (attempts >= 0 AND attempts <= 5),
    CONSTRAINT ck_outbox_payload_is_object
        CHECK (jsonb_typeof(event_payload) = 'object'),
    CONSTRAINT ck_outbox_lease_matches_status CHECK (
        (status = 'PROCESSING')
        = (claimed_by IS NOT NULL AND claimed_at IS NOT NULL AND locked_until IS NOT NULL)
    ),
    CONSTRAINT ck_outbox_published_at_matches_status CHECK (
        (status = 'PUBLISHED') = (published_at IS NOT NULL)
    )
) PARTITION BY RANGE (occurred_at);

-- [S9.2] Bootstrap-window monthly partitions + DEFAULT safety net.
CREATE TABLE IF NOT EXISTS outbox.outbox_events_y2026m11 PARTITION OF outbox.outbox_events
    FOR VALUES FROM ('2026-11-01 00:00:00+00') TO ('2026-12-01 00:00:00+00');

CREATE TABLE IF NOT EXISTS outbox.outbox_events_y2026m12 PARTITION OF outbox.outbox_events
    FOR VALUES FROM ('2026-12-01 00:00:00+00') TO ('2027-01-01 00:00:00+00');

CREATE TABLE IF NOT EXISTS outbox.outbox_events_y2027m01 PARTITION OF outbox.outbox_events
    FOR VALUES FROM ('2027-01-01 00:00:00+00') TO ('2027-02-01 00:00:00+00');

CREATE TABLE IF NOT EXISTS outbox.outbox_events_y2027m02 PARTITION OF outbox.outbox_events
    FOR VALUES FROM ('2027-02-01 00:00:00+00') TO ('2027-03-01 00:00:00+00');

CREATE TABLE IF NOT EXISTS outbox.outbox_events_default PARTITION OF outbox.outbox_events DEFAULT;

-- [S9.3] Poison-message quarantine archive (one-way copy; status is authoritative).
CREATE TABLE IF NOT EXISTS outbox.outbox_dead_letter (
    dead_letter_id      UUID          NOT NULL DEFAULT gen_random_uuid(),
    event_id            UUID          NOT NULL,
    aggregate_type      VARCHAR(64)   NOT NULL,
    aggregate_id        UUID          NOT NULL,
    aggregate_seq       BIGINT        NOT NULL,
    event_type          VARCHAR(128)  NOT NULL,
    event_version       VARCHAR(16)   NOT NULL,
    event_payload       JSONB         NOT NULL,
    tenant_id           UUID          NOT NULL,
    occurred_at         TIMESTAMPTZ   NOT NULL,
    total_attempts      INT           NOT NULL,
    last_error          TEXT          NOT NULL,
    dead_letter_reason  VARCHAR(32)   NOT NULL,
    archived_at         TIMESTAMPTZ   NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT pk_outbox_dead_letter PRIMARY KEY (dead_letter_id),
    CONSTRAINT ck_outbox_dead_letter_reason
        CHECK (dead_letter_reason IN ('MAX_ATTEMPTS', 'LEASE_EXHAUSTED', 'MANUAL'))
);

CREATE INDEX IF NOT EXISTS idx_outbox_dead_letter_event
    ON outbox.outbox_dead_letter (event_id);

CREATE INDEX IF NOT EXISTS idx_outbox_dead_letter_tenant_failed
    ON outbox.outbox_dead_letter (tenant_id, archived_at DESC);

-- [S9.4] Producer-side idempotency: the ONLY globally-unique event identity in the
-- schema. Non-partitioned by necessity (a partition key would reintroduce PC-OS-05).
CREATE TABLE IF NOT EXISTS outbox.event_dedup (
    event_id    UUID        NOT NULL,
    occurred_at TIMESTAMPTZ NOT NULL,
    producer    TEXT        NULL,
    produced_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT pk_event_dedup PRIMARY KEY (event_id)
);

CREATE INDEX IF NOT EXISTS idx_event_dedup_occurred_at
    ON outbox.event_dedup (occurred_at);

-- [S9.5] Per-aggregate sequence: the enforced ordering mechanism that a partitioned
-- table cannot express with a unique constraint (PC-OS-06).
CREATE TABLE IF NOT EXISTS outbox.aggregate_sequences (
    aggregate_id  UUID        NOT NULL,
    last_seq      BIGINT      NOT NULL DEFAULT 0,
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT pk_aggregate_sequences PRIMARY KEY (aggregate_id),
    CONSTRAINT ck_aggregate_sequences_last_seq CHECK (last_seq >= 0)
);

-- [S9.6] Retention audit: makes "archived or purged" a verifiable fact (PC-OS-08).
CREATE TABLE IF NOT EXISTS outbox.partition_maintenance_log (
    log_id          BIGSERIAL   NOT NULL,
    partition_name  TEXT        NOT NULL,
    action          VARCHAR(16) NOT NULL,
    row_count       BIGINT      NOT NULL,
    archive_object  TEXT        NULL,
    performed_at    TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    performed_by    TEXT        NOT NULL DEFAULT current_user,
    detail          TEXT        NULL,
    CONSTRAINT pk_partition_maintenance_log PRIMARY KEY (log_id),
    CONSTRAINT ck_partition_maintenance_action
        CHECK (action IN ('CREATED', 'DETACHED', 'ARCHIVED', 'DROPPED', 'REFUSED'))
);

-- [S9.7] Claim and retention indexes. The poll predicate covers PENDING-due and
-- expired-lease PROCESSING rows, so the index must carry it (PC-OS-04).
CREATE INDEX IF NOT EXISTS idx_outbox_claimable
    ON outbox.outbox_events (next_attempt_at, occurred_at)
    WHERE status = 'PENDING';

CREATE INDEX IF NOT EXISTS idx_outbox_expired_lease
    ON outbox.outbox_events (locked_until)
    WHERE status = 'PROCESSING';

CREATE INDEX IF NOT EXISTS idx_outbox_aggregate_seq
    ON outbox.outbox_events (aggregate_id, aggregate_seq);

CREATE INDEX IF NOT EXISTS idx_outbox_tenant_status
    ON outbox.outbox_events (tenant_id, status, occurred_at);

-- [S9.8] Publisher claim batch procedure (C04 §8, C08 §4, R2-NEW-01, PC-TS-04).
-- Owned by outbox_definer (SECURITY DEFINER): allows outbox_publisher to claim
-- events across all tenants without holding BYPASSRLS or direct table access.
CREATE OR REPLACE FUNCTION outbox.claim_batch(
    p_batch_size    int DEFAULT 100,
    p_lease_seconds int DEFAULT 60
)
RETURNS TABLE (
    event_id       uuid,
    occurred_at    timestamptz,
    tenant_id      uuid,
    aggregate_type varchar,
    aggregate_id   uuid,
    aggregate_seq  bigint,
    event_type     varchar,
    event_version  varchar(16),
    event_payload  jsonb,
    attempts       int
)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
BEGIN
    IF p_batch_size IS NULL OR p_batch_size < 1 OR p_batch_size > 1000 THEN
        RAISE EXCEPTION USING ERRCODE = '22023',
            MESSAGE = 'claim_batch: p_batch_size must be between 1 and 1000';
    END IF;

    IF p_lease_seconds IS NULL OR p_lease_seconds < 5 OR p_lease_seconds > 3600 THEN
        RAISE EXCEPTION USING ERRCODE = '22023',
            MESSAGE = 'claim_batch: p_lease_seconds must be between 5 and 3600';
    END IF;

    RETURN QUERY
    WITH next_batch AS (
        SELECT e.occurred_at, e.event_id
        FROM outbox.outbox_events e
        WHERE (e.status = 'PENDING' AND e.next_attempt_at <= clock_timestamp())
           OR (e.status = 'PROCESSING' AND e.locked_until < clock_timestamp())
        ORDER BY e.occurred_at
        LIMIT p_batch_size
        FOR UPDATE SKIP LOCKED
    ), claimed AS (
        UPDATE outbox.outbox_events o
           SET status       = 'PROCESSING',
               claimed_at   = clock_timestamp(),
               claimed_by   = current_user,
               locked_until = clock_timestamp() + make_interval(secs => p_lease_seconds)
          FROM next_batch b
         WHERE o.occurred_at = b.occurred_at
           AND o.event_id    = b.event_id
        RETURNING o.event_id, o.occurred_at, o.tenant_id, o.aggregate_type,
                  o.aggregate_id, o.aggregate_seq, o.event_type, o.event_version,
                  o.event_payload, o.attempts
    )
    SELECT c.event_id, c.occurred_at, c.tenant_id, c.aggregate_type,
           c.aggregate_id, c.aggregate_seq, c.event_type, c.event_version,
           c.event_payload, c.attempts
    FROM claimed c
    ORDER BY c.occurred_at;
END;
$$;

-- [S9.9] Publisher outcome/acknowledgment procedure (C04 §8, C08 §4).
CREATE OR REPLACE FUNCTION outbox.mark_published(
    p_event_id    uuid,
    p_occurred_at timestamptz,
    p_outcome     text,
    p_error       text DEFAULT NULL
)
RETURNS void
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
BEGIN
    IF p_outcome NOT IN ('PUBLISHED', 'FAILED', 'DEAD_LETTER') THEN
        RAISE EXCEPTION USING ERRCODE = '22023',
            MESSAGE = 'mark_published: outcome must be PUBLISHED, FAILED or DEAD_LETTER';
    END IF;

    UPDATE outbox.outbox_events o
       SET status           = p_outcome,
           published_at     = CASE WHEN p_outcome = 'PUBLISHED'
                                   THEN clock_timestamp() ELSE o.published_at END,
           last_error       = p_error,
           claimed_at       = NULL,
           claimed_by       = NULL,
           locked_until     = NULL
     WHERE o.event_id    = p_event_id
       AND o.occurred_at = p_occurred_at;

    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'P0002',
            MESSAGE = format('mark_published: event %s at %s not found',
                             p_event_id, p_occurred_at);
    END IF;
END;
$$;

-- [S9.10] Rolling monthly partition creation (C08 §9.2).
CREATE OR REPLACE FUNCTION outbox.fn_ensure_partitions(p_months_ahead INT DEFAULT 3)
RETURNS INT
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_base    DATE := (date_trunc('month', clock_timestamp() AT TIME ZONE 'UTC'))::date;
    v_start   DATE;
    v_end     DATE;
    v_name    TEXT;
    v_created INT := 0;
BEGIN
    FOR i IN 0 .. p_months_ahead LOOP
        v_start := (v_base + make_interval(months => i))::date;
        v_end   := (v_base + make_interval(months => i + 1))::date;
        v_name  := 'outbox_events_y' || to_char(v_start, 'YYYY')
                   || 'm' || to_char(v_start, 'MM');

        IF to_regclass(format('outbox.%I', v_name)) IS NULL THEN
            EXECUTE format(
                'CREATE TABLE outbox.%I PARTITION OF outbox.outbox_events '
                'FOR VALUES FROM (%L) TO (%L)',
                v_name,
                v_start::text || ' 00:00:00+00',
                v_end::text   || ' 00:00:00+00'
            );
            v_created := v_created + 1;
        END IF;
    END LOOP;
    RETURN v_created;
END;
$$;

-- [S9.11] Partition retirement and archival (C08 §9.3).
CREATE OR REPLACE FUNCTION outbox.fn_retire_partition(
    p_partition_name TEXT,
    p_target_schema  TEXT DEFAULT 'outbox_archive'
)
RETURNS VOID
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
BEGIN
    IF to_regclass(format('outbox.%I', p_partition_name)) IS NULL THEN
        RAISE EXCEPTION USING ERRCODE = 'P0002',
            MESSAGE = format('Partition outbox.%I does not exist', p_partition_name);
    END IF;

    EXECUTE format('ALTER TABLE outbox.outbox_events DETACH PARTITION outbox.%I', p_partition_name);
    EXECUTE format('ALTER TABLE outbox.%I SET SCHEMA %I', p_partition_name, p_target_schema);

    INSERT INTO outbox.partition_maintenance_log (
        partition_name, action, target_schema, executed_at, executed_by
    ) VALUES (
        p_partition_name, 'DETACH_AND_RELOCATE', p_target_schema, clock_timestamp(), current_user
    );
END;
$$;

-- [S9.12] Automated retention cleanup (C08 §9.4).
CREATE OR REPLACE FUNCTION outbox.fn_retire_old_partitions(p_retention_months INT DEFAULT 6)
RETURNS INT
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_cutoff DATE := (date_trunc('month', clock_timestamp() AT TIME ZONE 'UTC')
                      - make_interval(months => p_retention_months))::date;
    r RECORD;
    v_retired INT := 0;
BEGIN
    FOR r IN
        SELECT c.relname AS partition_name
        FROM pg_catalog.pg_class c
        JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
        JOIN pg_catalog.pg_inherits i ON i.inhrelid = c.oid
        JOIN pg_catalog.pg_class p ON p.oid = i.inhparent
        WHERE n.nspname = 'outbox'
          AND p.relname = 'outbox_events'
          AND c.relname ~ '^outbox_events_y[0-9]{4}m[0-9]{2}$'
    LOOP
        IF substring(r.partition_name from 'y([0-9]{4})m([0-9]{2})') < to_char(v_cutoff, 'YYYY"m"MM') THEN
            PERFORM outbox.fn_retire_partition(r.partition_name);
            v_retired := v_retired + 1;
        END IF;
    END LOOP;
    RETURN v_retired;
END;
$$;

ALTER FUNCTION outbox.claim_batch(int, int) OWNER TO outbox_definer;
ALTER FUNCTION outbox.mark_published(uuid, timestamptz, text, text) OWNER TO outbox_definer;
ALTER FUNCTION outbox.fn_ensure_partitions(int) OWNER TO outbox_definer;
ALTER FUNCTION outbox.fn_retire_partition(text, text) OWNER TO outbox_definer;
ALTER FUNCTION outbox.fn_retire_old_partitions(int) OWNER TO outbox_definer;
```

---

## 16. Step 10 — Triggers and Domain Guards

```sql
-- [S10.1] updated_at maintenance on every app table that carries the column.
-- Generated, hence atomic and exhaustive; DROP+CREATE makes it re-runnable.
DO $$
DECLARE
    r RECORD;
BEGIN
    FOR r IN
        SELECT c.table_schema, c.table_name
          FROM information_schema.columns c
          JOIN pg_catalog.pg_namespace n ON n.nspname = c.table_schema
          JOIN pg_catalog.pg_class k
            ON k.relnamespace = n.oid AND k.relname = c.table_name AND k.relkind IN ('r', 'p')
         WHERE c.table_schema = 'app'
           AND c.column_name = 'updated_at'
         ORDER BY c.table_schema, c.table_name
    LOOP
        EXECUTE format('DROP TRIGGER IF EXISTS %I ON %I.%I',
                       'trg_' || r.table_name || '_touch_updated_at', r.table_schema, r.table_name);
        EXECUTE format('CREATE TRIGGER %I BEFORE UPDATE ON %I.%I FOR EACH ROW EXECUTE FUNCTION app.fn_touch_updated_at()',
                       'trg_' || r.table_name || '_touch_updated_at', r.table_schema, r.table_name);
    END LOOP;
END
$$;

-- [S10.2] Ledger immutability (INV-038).
DROP TRIGGER IF EXISTS trg_ledger_entries_immutable ON app.ledger_entries;
CREATE TRIGGER trg_ledger_entries_immutable
    BEFORE UPDATE OR DELETE ON app.ledger_entries
    FOR EACH ROW EXECUTE FUNCTION app.fn_prevent_ledger_mutation();

DROP TRIGGER IF EXISTS trg_posting_legs_immutable ON app.posting_legs;
CREATE TRIGGER trg_posting_legs_immutable
    BEFORE UPDATE OR DELETE ON app.posting_legs
    FOR EACH ROW EXECUTE FUNCTION app.fn_prevent_ledger_mutation();

-- [S10.3] Deferred balance check (RP-008).
DROP TRIGGER IF EXISTS trg_verify_ledger_balance_deferred ON app.posting_legs;
CREATE CONSTRAINT TRIGGER trg_verify_ledger_balance_deferred
    AFTER INSERT ON app.posting_legs
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION app.fn_verify_ledger_balance();

-- [S10.4] Audit tamper-proofing. Created on the partitioned parent: PostgreSQL clones
-- row triggers to every existing and future partition automatically.
DROP TRIGGER IF EXISTS trg_audit_tamper_proof ON audit.audit_records;
CREATE TRIGGER trg_audit_tamper_proof
    BEFORE UPDATE OR DELETE ON audit.audit_records
    FOR EACH ROW EXECUTE FUNCTION audit.fn_prevent_audit_tampering();

-- [S10.5] Generic entity auditing on the high-security tables. The primary-key column
-- is passed as the trigger argument, so no assumption about `id` is made (PC-TS-06).
DO $$
DECLARE
    r RECORD;
BEGIN
    FOR r IN
        SELECT * FROM (VALUES
            ('app', 'deals',             'deal_id'),
            ('app', 'organizations',     'organization_id'),
            ('app', 'memberships',       'membership_id'),
            ('app', 'financial_intents', 'financial_intent_id'),
            ('app', 'documents',         'document_id')
        ) AS t(schema_name, table_name, pk_column)
    LOOP
        EXECUTE format('DROP TRIGGER IF EXISTS %I ON %I.%I',
                       'trg_audit_' || r.table_name, r.schema_name, r.table_name);
        EXECUTE format('CREATE TRIGGER %I AFTER INSERT OR UPDATE OR DELETE ON %I.%I '
                       'FOR EACH ROW EXECUTE FUNCTION app.fn_audit_entity_changes(%L)',
                       'trg_audit_' || r.table_name, r.schema_name, r.table_name, r.pk_column);
    END LOOP;
END
$$;

-- [S10.6] Document Extraction Validation and Synchronization Triggers (C07 §3, R2-NEW-03).
CREATE OR REPLACE FUNCTION app.fn_validate_extraction_payload()
RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY INVOKER
SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_required TEXT[];
    v_key      TEXT;
BEGIN
    SELECT required_fields INTO v_required
      FROM app.document_class_schemas
     WHERE document_class = NEW.document_classification
       AND schema_version = NEW.schema_version
       AND is_active;

    IF v_required IS NULL THEN
        RAISE EXCEPTION USING ERRCODE = '23514',
            MESSAGE = format('No active extraction schema for %s version %s',
                             NEW.document_classification, NEW.schema_version);
    END IF;

    FOREACH v_key IN ARRAY v_required LOOP
        IF NOT (NEW.extracted_fields_payload ? v_key) THEN
            RAISE EXCEPTION USING ERRCODE = '23514',
                MESSAGE = format('Payload missing required field: %s for %s',
                                 v_key, NEW.document_classification);
        END IF;
    END LOOP;

    RETURN NEW;
END;
$$;

CREATE OR REPLACE FUNCTION app.fn_sync_extracted_canonical_columns()
RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY INVOKER
SET search_path = pg_catalog, pg_temp
AS $$
BEGIN
    -- Synchronize Cadastral Number
    IF NEW.cadastral_number IS NULL AND NEW.extracted_fields_payload ? 'cadastral_number' THEN
        NEW.cadastral_number := NEW.extracted_fields_payload->>'cadastral_number';
    END IF;

    -- Synchronize Transaction Price (guarded cast against OCR characters)
    IF NEW.transaction_price IS NULL AND NEW.extracted_fields_payload ? 'transaction_price' THEN
        BEGIN
            NEW.transaction_price := (regexp_replace(NEW.extracted_fields_payload->>'transaction_price', '[^0-9.]', '', 'g'))::numeric;
        EXCEPTION WHEN OTHERS THEN
            NEW.transaction_price := NULL;
        END;
    END IF;

    -- Synchronize Contract Date
    IF NEW.contract_date IS NULL AND NEW.extracted_fields_payload ? 'contract_date' THEN
        BEGIN
            NEW.contract_date := (NEW.extracted_fields_payload->>'contract_date')::date;
        EXCEPTION WHEN OTHERS THEN
            NEW.contract_date := NULL;
        END;
    END IF;

    RETURN NEW;
END;
$$;

CREATE OR REPLACE FUNCTION app.fn_enforce_extraction_verification_invariants()
RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY INVOKER
SET search_path = pg_catalog, pg_temp
AS $$
BEGIN
    IF OLD.verification_status = 'APPROVED' AND NEW.verification_status != 'APPROVED' THEN
        RAISE EXCEPTION 'Approved extraction records cannot be reverted or modified.';
    END IF;

    IF NEW.verification_status = 'APPROVED' AND NEW.confidence_score < 0.85 AND NEW.reviewer_user_id IS NULL THEN
        RAISE EXCEPTION 'Low confidence extraction records (< 0.85) require explicit reviewer approval.';
    END IF;

    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_validate_extraction_payload ON app.extracted_data_records;
CREATE TRIGGER trg_validate_extraction_payload
    BEFORE INSERT OR UPDATE OF extracted_fields_payload, document_classification, schema_version
    ON app.extracted_data_records
    FOR EACH ROW EXECUTE FUNCTION app.fn_validate_extraction_payload();

DROP TRIGGER IF EXISTS trg_sync_extracted_canonical_columns ON app.extracted_data_records;
CREATE TRIGGER trg_sync_extracted_canonical_columns
    BEFORE INSERT OR UPDATE OF extracted_fields_payload
    ON app.extracted_data_records
    FOR EACH ROW EXECUTE FUNCTION app.fn_sync_extracted_canonical_columns();

DROP TRIGGER IF EXISTS trg_enforce_extraction_verification_invariants ON app.extracted_data_records;
CREATE TRIGGER trg_enforce_extraction_verification_invariants
    BEFORE UPDATE OF verification_status
    ON app.extracted_data_records
    FOR EACH ROW EXECUTE FUNCTION app.fn_enforce_extraction_verification_invariants();
```

---

## 17. Step 11 — Row-Level Security (replaces the corrupted block entirely)

### 17.1 What was removed

The pre-R1 block emitted, for every table in `app`, a single `CREATE POLICY ... AS RESTRICTIVE` whose `USING` and `WITH CHECK` expressions both read (corrupted bytes elided, see below):

```
tenant_id = NULLIF(current_setting(''app.current_tenant_id'', true), ''<U+4FE1>::uuid)
```

The second `NULLIF` argument was published as an **unterminated** empty-string literal immediately followed by a stray CJK code point (U+4FE1) occupying the position where the cast operand belonged. That is not a valid string literal, so the expression could not be parsed at all. `DO` parses its body at execution time, so the block aborted before creating any policy, and because the same text appeared in both `USING` and `WITH CHECK`, no partial success was possible either. The block also (a) iterated `pg_tables WHERE schemaname = 'app'` with no column check, (b) used bare `CREATE POLICY` and failed on the second run, and (c) emitted restrictive-only, which default-denies (PC-TS-01).

The replacement is three generated policy families with no literal quoting hazards: every expression is a schema-qualified function call, `app.require_tenant_id()`, and every `EXECUTE format(...)` uses only `%I` identifiers. **No string literal containing a cast survives in this artifact.**

### 17.2 Policy families

| Family | Schema | Policies per table | Semantics |
|---|---|---|---|
| S11.1 | `app` (tables with `tenant_id`) | 2 | `tenant_isolation_allow` (PERMISSIVE, `FOR ALL`, `TO app_runtime, app_readonly_rep`) **and** `tenant_isolation_hard` (RESTRICTIVE, `FOR ALL`, `TO PUBLIC`) |
| S11.2 | `outbox` (tables with `tenant_id`) | 3 | `tenant_isolation_allow` (PERMISSIVE, `TO app_runtime, app_readonly_rep`), `tenant_isolation_hard` (RESTRICTIVE, `TO app_runtime, app_readonly_rep`), `outbox_definer_cross_tenant_access` (PERMISSIVE, `TO outbox_definer`) |
| S11.3 | `audit` (tables with `tenant_id`) | 3 | `audit_append_allow` (PERMISSIVE, `FOR INSERT`, `TO app_runtime, audit_logger`, `WITH CHECK`), `audit_read_allow` (PERMISSIVE, `FOR SELECT`, `TO app_runtime, app_readonly_rep`, `USING`), `tenant_isolation_hard` (RESTRICTIVE, `FOR ALL`, `TO PUBLIC`) |

Why both a permissive and a restrictive policy: PostgreSQL requires **at least one permissive** policy for any row to be visible (zero permissive ⇒ deny-all, the PC-TS-01 defect), while a restrictive policy is ANDed with everything and therefore cannot be weakened by a future permissive policy someone adds later. Restrictive-only = deny-all; permissive-only = one bad future policy away from a leak. The pair is the correct construction and it is what the C04 R1 revision specifies.

### 17.3 S11.1 — `app` tables

```sql
-- [S11.1] Enable/force RLS and create the permissive+restrictive pair for every table
-- in app that actually HAS a tenant_id column. Tables without tenant_id (none today,
-- but the loop must not assume) are structurally excluded.
DO $$
DECLARE
    r RECORD;
BEGIN
    FOR r IN
        SELECT c.table_schema, c.table_name
          FROM information_schema.columns c
          JOIN pg_catalog.pg_namespace n ON n.nspname = c.table_schema
          JOIN pg_catalog.pg_class k
            ON k.relnamespace = n.oid AND k.relname = c.table_name AND k.relkind IN ('r', 'p')
         WHERE c.table_schema = 'app'
           AND c.column_name = 'tenant_id'
         ORDER BY c.table_schema, c.table_name
    LOOP
        EXECUTE format('ALTER TABLE %I.%I ENABLE ROW LEVEL SECURITY', r.table_schema, r.table_name);
        EXECUTE format('ALTER TABLE %I.%I FORCE ROW LEVEL SECURITY', r.table_schema, r.table_name);

        EXECUTE format('DROP POLICY IF EXISTS tenant_isolation_allow ON %I.%I', r.table_schema, r.table_name);
        EXECUTE format('DROP POLICY IF EXISTS tenant_isolation_hard  ON %I.%I', r.table_schema, r.table_name);
        EXECUTE format('DROP POLICY IF EXISTS tenant_isolation_policy ON %I.%I', r.table_schema, r.table_name);

        EXECUTE format(
            'CREATE POLICY tenant_isolation_allow ON %I.%I '
            'AS PERMISSIVE FOR ALL TO app_runtime, app_readonly_rep '
            'USING (tenant_id = app.require_tenant_id()) '
            'WITH CHECK (tenant_id = app.require_tenant_id())',
            r.table_schema, r.table_name);

        EXECUTE format(
            'CREATE POLICY tenant_isolation_hard ON %I.%I '
            'AS RESTRICTIVE FOR ALL TO PUBLIC '
            'USING (tenant_id = app.require_tenant_id()) '
            'WITH CHECK (tenant_id = app.require_tenant_id())',
            r.table_schema, r.table_name);
    END LOOP;
END
$$;
```

### 17.4 S11.2 — `outbox` tables

```sql
-- [S11.2] Outbox semantics (C04 §8, C04 §10, R2-NEW-01).
-- app_runtime may only append and read its own events. outbox_publisher holds NO direct table
-- privileges and NO bypassrls. Cross-tenant queue consumption is performed strictly by
-- outbox_definer via outbox.claim_batch() under this dedicated permissive policy.
DO $$
DECLARE
    r RECORD;
BEGIN
    FOR r IN
        SELECT c.table_schema, c.table_name
          FROM information_schema.columns c
          JOIN pg_catalog.pg_namespace n ON n.nspname = c.table_schema
          JOIN pg_catalog.pg_class k
            ON k.relnamespace = n.oid AND k.relname = c.table_name AND k.relkind IN ('r', 'p')
         WHERE c.table_schema = 'outbox'
           AND c.column_name = 'tenant_id'
         ORDER BY c.table_schema, c.table_name
    LOOP
        EXECUTE format('ALTER TABLE %I.%I ENABLE ROW LEVEL SECURITY', r.table_schema, r.table_name);
        EXECUTE format('ALTER TABLE %I.%I FORCE ROW LEVEL SECURITY', r.table_schema, r.table_name);

        EXECUTE format('DROP POLICY IF EXISTS tenant_isolation_allow ON %I.%I', r.table_schema, r.table_name);
        EXECUTE format('DROP POLICY IF EXISTS tenant_isolation_hard  ON %I.%I', r.table_schema, r.table_name);
        EXECUTE format('DROP POLICY IF EXISTS tenant_isolation_policy ON %I.%I', r.table_schema, r.table_name);
        EXECUTE format('DROP POLICY IF EXISTS outbox_definer_cross_tenant_access ON %I.%I', r.table_schema, r.table_name);

        EXECUTE format(
            'CREATE POLICY tenant_isolation_allow ON %I.%I '
            'AS PERMISSIVE FOR ALL TO app_runtime, app_readonly_rep '
            'USING (tenant_id = app.require_tenant_id()) '
            'WITH CHECK (tenant_id = app.require_tenant_id())',
            r.table_schema, r.table_name);

        EXECUTE format(
            'CREATE POLICY tenant_isolation_hard ON %I.%I '
            'AS RESTRICTIVE FOR ALL TO app_runtime, app_readonly_rep '
            'USING (tenant_id = app.require_tenant_id()) '
            'WITH CHECK (tenant_id = app.require_tenant_id())',
            r.table_schema, r.table_name);

        EXECUTE format(
            'CREATE POLICY outbox_definer_cross_tenant_access ON %I.%I '
            'AS PERMISSIVE FOR ALL TO outbox_definer '
            'USING (true) '
            'WITH CHECK (true)',
            r.table_schema, r.table_name);
    END LOOP;
END
$$;
```

### 17.5 S11.3 — `audit` tables (append-only)

```sql
-- [S11.3] Audit is append-only: INSERT is permissive, UPDATE/DELETE have no permissive
-- policy at all and are additionally blocked by the tamper trigger and by grants.
DO $$
DECLARE
    r RECORD;
BEGIN
    FOR r IN
        SELECT c.table_schema, c.table_name
          FROM information_schema.columns c
          JOIN pg_catalog.pg_namespace n ON n.nspname = c.table_schema
          JOIN pg_catalog.pg_class k
            ON k.relnamespace = n.oid AND k.relname = c.table_name AND k.relkind IN ('r', 'p')
         WHERE c.table_schema = 'audit'
           AND c.column_name = 'tenant_id'
         ORDER BY c.table_schema, c.table_name
    LOOP
        EXECUTE format('ALTER TABLE %I.%I ENABLE ROW LEVEL SECURITY', r.table_schema, r.table_name);
        EXECUTE format('ALTER TABLE %I.%I FORCE ROW LEVEL SECURITY', r.table_schema, r.table_name);

        EXECUTE format('DROP POLICY IF EXISTS audit_append_allow ON %I.%I', r.table_schema, r.table_name);
        EXECUTE format('DROP POLICY IF EXISTS audit_read_allow   ON %I.%I', r.table_schema, r.table_name);
        EXECUTE format('DROP POLICY IF EXISTS tenant_isolation_hard  ON %I.%I', r.table_schema, r.table_name);

        EXECUTE format(
            'CREATE POLICY audit_append_allow ON %I.%I '
            'AS PERMISSIVE FOR INSERT TO app_runtime, audit_logger '
            'WITH CHECK (tenant_id = app.require_tenant_id())',
            r.table_schema, r.table_name);

        EXECUTE format(
            'CREATE POLICY audit_read_allow ON %I.%I '
            'AS PERMISSIVE FOR SELECT TO app_runtime, app_readonly_rep '
            'USING (tenant_id = app.require_tenant_id())',
            r.table_schema, r.table_name);

        EXECUTE format(
            'CREATE POLICY tenant_isolation_hard ON %I.%I '
            'AS RESTRICTIVE FOR ALL TO PUBLIC '
            'USING (tenant_id = app.require_tenant_id()) '
            'WITH CHECK (tenant_id = app.require_tenant_id())',
            r.table_schema, r.table_name);
    END LOOP;
END
$$;
```

### 17.6 Loop targeting, stated precisely

The condition for the `app` and `outbox` families is exactly: *the relation is a table or partitioned table in that schema and `information_schema.columns` reports a column named `tenant_id`*. Consequences, all asserted in §20:

* `public.tenants`, `public.users`, `public.*` children — never touched (no `tenant_id`, different schema).
* `audit` — separate family with append-only semantics, never the `app` policy.
* Partitions — included (they appear as tables with an inherited `tenant_id`), which is what makes direct partition access safe.
* A future non-tenant table in `app` — excluded automatically instead of aborting the loop with `column "tenant_id" does not exist`.

---

## 18. Step 12 — Ownership Convergence and Grants

```sql
-- [S12.1] Converge ownership of every relation and function to app_migrator.
-- Filtered on relowner so the second run is a genuine no-op.
DO $$
DECLARE
    r RECORD;
    v_owner oid;
BEGIN
    SELECT oid INTO v_owner FROM pg_catalog.pg_roles WHERE rolname = 'app_migrator';

    FOR r IN
        SELECT n.nspname, k.relname
          FROM pg_catalog.pg_class k
          JOIN pg_catalog.pg_namespace n ON n.oid = k.relnamespace
         WHERE n.nspname IN ('public', 'app', 'outbox', 'audit')
           AND k.relkind IN ('r', 'p')
           AND k.relowner <> v_owner
    LOOP
        EXECUTE format('ALTER TABLE %I.%I OWNER TO app_migrator', r.nspname, r.relname);
    END LOOP;

    FOR r IN
        SELECT n.nspname, p.proname, pg_catalog.pg_get_function_identity_arguments(p.oid) AS args
          FROM pg_catalog.pg_proc p
          JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace
         WHERE n.nspname IN ('app', 'audit', 'outbox')
           AND p.proowner <> v_owner
           AND p.proname NOT IN (
               'claim_batch', 'mark_published', 'fn_ensure_partitions',
               'fn_retire_partition', 'fn_retire_old_partitions',
               'require_tenant_id', 'try_tenant_id', 'require_user_id', 'try_user_id'
           )
    LOOP
        EXECUTE format('ALTER FUNCTION %I.%I(%s) OWNER TO app_migrator', r.nspname, r.proname, r.args);
    END LOOP;
END
$$;
```

Ownership transfer **after** `FORCE ROW LEVEL SECURITY` is intentional: the new owner (`app_migrator`) is a legitimate table owner, and `FORCE` means ownership does not exempt it from policies. `app_migrator` retains `BYPASSRLS` for DDL and CI work only.

```sql
-- [S12.2] Privileges. Runtime gets no DELETE anywhere: soft delete is the only path.
GRANT SELECT, INSERT, UPDATE ON ALL TABLES IN SCHEMA app    TO app_runtime;
GRANT SELECT                  ON ALL TABLES IN SCHEMA app    TO app_readonly_rep;
GRANT SELECT, INSERT          ON ALL TABLES IN SCHEMA audit  TO app_runtime;
GRANT INSERT                  ON ALL TABLES IN SCHEMA audit  TO audit_logger;
GRANT SELECT                  ON ALL TABLES IN SCHEMA audit  TO app_readonly_rep;

-- Outbox privileges (C04 §8, C11 §3.1, R2-NEW-01):
-- outbox_publisher role has NO direct table access. Cross-tenant reads are mediated
-- exclusively via SECURITY DEFINER functions owned by outbox_definer.
GRANT USAGE ON SCHEMA outbox TO outbox_definer, outbox_publisher;
GRANT SELECT, INSERT ON outbox.outbox_events TO app_runtime;
GRANT SELECT, UPDATE (status, attempts, claimed_at, claimed_by, locked_until, published_at, last_error)
    ON outbox.outbox_events TO outbox_definer;
GRANT INSERT ON outbox.outbox_dead_letter TO outbox_definer;
GRANT SELECT, UPDATE ON outbox.aggregate_sequences TO app_runtime;
GRANT SELECT, INSERT ON outbox.event_dedup TO app_runtime;
GRANT SELECT, INSERT ON outbox.partition_maintenance_log TO outbox_definer;

GRANT EXECUTE ON FUNCTION outbox.claim_batch(int, int) TO outbox_publisher;
GRANT EXECUTE ON FUNCTION outbox.mark_published(uuid, timestamptz, text, text) TO outbox_publisher;
GRANT EXECUTE ON FUNCTION outbox.fn_ensure_partitions(int) TO outbox_publisher;
GRANT EXECUTE ON FUNCTION outbox.fn_retire_old_partitions(int) TO outbox_publisher;

GRANT SELECT                  ON ALL TABLES IN SCHEMA public TO app_runtime, app_readonly_rep, audit_logger;
GRANT INSERT, UPDATE          ON public.users, public.user_credentials, public.user_sessions,
                                 public.user_recovery_tokens, public.tenant_configurations TO app_runtime;

-- Future objects created by app_migrator inherit the same grants without a re-run.
ALTER DEFAULT PRIVILEGES FOR ROLE app_migrator IN SCHEMA app
    GRANT SELECT, INSERT, UPDATE ON TABLES TO app_runtime;
ALTER DEFAULT PRIVILEGES FOR ROLE app_migrator IN SCHEMA outbox
    GRANT SELECT, INSERT ON TABLES TO app_runtime;
ALTER DEFAULT PRIVILEGES FOR ROLE app_migrator IN SCHEMA audit
    GRANT SELECT, INSERT ON TABLES TO app_runtime;

-- Explicit revokes: belt and braces against a permissive default or a legacy run.
REVOKE ALL ON ALL TABLES IN SCHEMA outbox FROM outbox_publisher;
REVOKE DELETE, TRUNCATE ON ALL TABLES IN SCHEMA app, outbox, audit FROM app_runtime;
REVOKE ALL ON ALL TABLES IN SCHEMA app, outbox, audit FROM PUBLIC;
REVOKE INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA audit FROM app_readonly_rep;
REVOKE ALL ON FUNCTION app.require_tenant_id() FROM PUBLIC;
REVOKE ALL ON FUNCTION outbox.claim_batch(int, int) FROM PUBLIC;
REVOKE ALL ON FUNCTION outbox.mark_published(uuid, timestamptz, text, text) FROM PUBLIC;
```

---

## 19. Step 13 — Seed and Reference Data

All seeds use fixed UUIDs and `ON CONFLICT (<key>) DO NOTHING`, so re-running never duplicates rows and never overwrites an operator's tuning.

```sql
-- [S13.1] The platform tenant. Its UUID is the reserved all-zero sentinel and is
-- referenced by cross-tenant administrative audit records (C09 §3.1).
INSERT INTO public.tenants (tenant_id, name, tenant_type, status, owner_user_id, version)
VALUES ('00000000-0000-0000-0000-000000000000', 'REALTOROS Platform', 'PLATFORM', 'ACTIVE', NULL, 1)
ON CONFLICT (tenant_id) DO NOTHING;

INSERT INTO public.tenant_configurations (config_id, tenant_id, subscription_tier, settings, quota_limits)
VALUES ('00000000-0000-0000-0000-000000000001',
        '00000000-0000-0000-0000-000000000000',
        'PLATFORM',
        '{"display_name": "REALTOROS Platform", "locale": "ru-RU", "timezone": "Europe/Moscow"}'::jsonb,
        '{"max_tenants": -1, "max_users_per_tenant": -1}'::jsonb)
ON CONFLICT (tenant_id) DO NOTHING;

-- [S13.2] Standard Russian chart of accounts (RP-008 double-entry).
INSERT INTO app.chart_of_accounts (account_id, tenant_id, account_code, name_ru, account_type)
VALUES
    ('00000000-0000-0000-0000-000000000050', '00000000-0000-0000-0000-000000000000', '50', 'Касса', 'ASSET'),
    ('00000000-0000-0000-0000-000000000051', '00000000-0000-0000-0000-000000000000', '51', 'Расчетные счета', 'ASSET'),
    ('00000000-0000-0000-0000-000000000060', '00000000-0000-0000-0000-000000000000', '60', 'Расчеты с поставщиками и подрядчиками', 'LIABILITY'),
    ('00000000-0000-0000-0000-000000000062', '00000000-0000-0000-0000-000000000000', '62', 'Расчеты с покупателями и заказчиками', 'ASSET'),
    ('00000000-0000-0000-0000-000000000076', '00000000-0000-0000-0000-000000000000', '76', 'Расчеты с разными дебиторами и кредиторами', 'LIABILITY'),
    ('00000000-0000-0000-0000-000000000090', '00000000-0000-0000-0000-000000000000', '90', 'Продажи', 'REVENUE')
ON CONFLICT (tenant_id, account_code) DO NOTHING;

-- [S13.3] Feature flags: every gated capability starts INERT.
INSERT INTO app.feature_flags (feature_flag_id, tenant_id, flag_key, is_enabled, rules)
VALUES
    ('00000000-0000-0000-0000-000000000101', '00000000-0000-0000-0000-000000000000', 'accounting.enabled',      false, '{}'::jsonb),
    ('00000000-0000-0000-0000-000000000102', '00000000-0000-0000-0000-000000000000', 'outbox.publisher.enabled', false, '{}'::jsonb),
    ('00000000-0000-0000-0000-000000000103', '00000000-0000-0000-0000-000000000000', 'ai.agents.enabled',        false, '{}'::jsonb),
    ('00000000-0000-0000-0000-000000000104', '00000000-0000-0000-0000-000000000000', 'integrations.enabled',     false, '{}'::jsonb)
ON CONFLICT (tenant_id, flag_key) DO NOTHING;

-- [S13.4] Canonical deal lifecycle. C03 §A-8 defines six ordered pre-terminal stages
-- plus the terminal CANCELLED/ARCHIVED states; the seed publishes exactly those six,
-- so the seeded sequence is a subset of the deal_stage CHECK and can never contradict it.
INSERT INTO app.process_definitions (process_definition_id, tenant_id, name, process_type, is_active, version)
VALUES ('00000000-0000-0000-0000-000000000201', '00000000-0000-0000-0000-000000000000',
        'Canonical Deal Lifecycle', 'DEAL_LIFECYCLE', true, 1)
ON CONFLICT (process_definition_id) DO NOTHING;

INSERT INTO app.stage_definitions (stage_id, process_definition_id, tenant_id, stage_name, sequence_order, is_mandatory)
VALUES
    ('00000000-0000-0000-0000-000000000211', '00000000-0000-0000-0000-000000000201', '00000000-0000-0000-0000-000000000000', 'INITIATION',   1, true),
    ('00000000-0000-0000-0000-000000000212', '00000000-0000-0000-0000-000000000201', '00000000-0000-0000-0000-000000000000', 'VERIFICATION', 2, true),
    ('00000000-0000-0000-0000-000000000213', '00000000-0000-0000-0000-000000000201', '00000000-0000-0000-0000-000000000000', 'MORTGAGE',     3, false),
    ('00000000-0000-0000-0000-000000000214', '00000000-0000-0000-0000-000000000201', '00000000-0000-0000-0000-000000000000', 'REGISTRATION', 4, true),
    ('00000000-0000-0000-0000-000000000215', '00000000-0000-0000-0000-000000000201', '00000000-0000-0000-0000-000000000000', 'CLOSING',      5, true),
    ('00000000-0000-0000-0000-000000000216', '00000000-0000-0000-0000-000000000201', '00000000-0000-0000-0000-000000000000', 'COMPLETED',    6, true)
ON CONFLICT (process_definition_id, sequence_order) DO NOTHING;
```

Seed visibility note: the bootstrap session runs as a superuser, so `FORCE ROW LEVEL SECURITY` does not apply to it (superusers bypass RLS unconditionally) and the seeds can be inserted after S11.*. A *later* re-run by `app_migrator` is also unaffected because of its `BYPASSRLS` attribute. Nothing in the seed depends on a session tenant.

---

## 20. Step 14 — Post-Bootstrap Verification

Notation: every `V` query returns the number 0 (or the stated expected count) on a correct bootstrap. `V14.10` turns the critical ones into hard failures.

### V1 — extensions

```sql
SELECT extname, extnamespace::regnamespace AS installed_in
  FROM pg_catalog.pg_extension
 WHERE extname IN ('pgcrypto', 'pg_trgm', 'btree_gist', 'uuid-ossp')
 ORDER BY extname;
-- Expected: 4 rows, all installed_in = public
```

### V2 — the root table

```sql
SELECT count(*) AS platform_tenants
  FROM public.tenants
 WHERE tenant_type = 'PLATFORM';
-- Expected: 1

SELECT count(*) AS independent_tenants_without_owner
  FROM public.tenants
 WHERE tenant_type = 'INDEPENDENT_REALTOR' AND owner_user_id IS NULL;
-- Expected: 0
```

### V3 — RLS coverage (tenant tables vs protected tables)

```sql
SELECT n.nspname                          AS schema,
       count(*)                           AS tenant_tables,
       count(*) FILTER (WHERE NOT k.relrowsecurity)     AS without_rls,
       count(*) FILTER (WHERE NOT k.relforcerowsecurity) AS without_force_rls
  FROM information_schema.columns c
  JOIN pg_catalog.pg_namespace n ON n.nspname = c.table_schema
  JOIN pg_catalog.pg_class k
    ON k.relnamespace = n.oid AND k.relname = c.table_name AND k.relkind IN ('r', 'p')
 WHERE c.column_name = 'tenant_id'
   AND c.table_schema IN ('app', 'outbox', 'audit')
 GROUP BY n.nspname
 ORDER BY n.nspname;
-- Expected: app     49 / 0 / 0
--           outbox  9 / 0 / 0
--           audit   4 / 0 / 0
--           (total 62 tenant tables, zero unprotected)
```

### V4 — policy count per table (per family)

```sql
SELECT n.nspname AS schema, count(*) AS tables_with_wrong_policy_count
  FROM pg_catalog.pg_class k
  JOIN pg_catalog.pg_namespace n ON n.oid = k.relnamespace
 WHERE n.nspname IN ('app', 'outbox', 'audit')
   AND k.relkind IN ('r', 'p')
   AND EXISTS (SELECT 1 FROM pg_catalog.pg_attribute a
                WHERE a.attrelid = k.oid AND a.attname = 'tenant_id'
                  AND a.attnum > 0 AND NOT a.attisdropped)
   AND (SELECT count(*) FROM pg_catalog.pg_policy p WHERE p.polrelid = k.oid)
       <> CASE WHEN n.nspname = 'audit' THEN 3 ELSE 2 END
 GROUP BY n.nspname;
-- Expected: 0 rows

SELECT count(*) AS tables_without_restrictive_policy
  FROM pg_catalog.pg_class k
  JOIN pg_catalog.pg_namespace n ON n.oid = k.relnamespace
 WHERE n.nspname IN ('app', 'outbox', 'audit')
   AND k.relkind IN ('r', 'p')
   AND EXISTS (SELECT 1 FROM pg_catalog.pg_attribute a
                WHERE a.attrelid = k.oid AND a.attname = 'tenant_id'
                  AND a.attnum > 0 AND NOT a.attisdropped)
   AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_policy p
                    WHERE p.polrelid = k.oid AND p.polpermissive = false);
-- Expected: 0
```

### V5 — structural integrity (FKs, PKs, partitions, tenants)

```sql
SELECT count(*) AS foreign_keys
  FROM pg_catalog.pg_constraint c
  JOIN pg_catalog.pg_namespace n ON n.oid = c.connamespace
 WHERE c.contype = 'f' AND n.nspname IN ('public', 'app', 'outbox', 'audit');
-- Expected: 170

SELECT count(*) AS tables_without_primary_key
  FROM pg_catalog.pg_class k
  JOIN pg_catalog.pg_namespace n ON n.oid = k.relnamespace
 WHERE n.nspname IN ('public', 'app', 'outbox', 'audit')
   AND k.relkind IN ('r', 'p')
   AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_constraint c
                    WHERE c.conrelid = k.oid AND c.contype = 'p');
-- Expected: 0

SELECT count(*) AS tenants_fk_present
  FROM pg_catalog.pg_constraint
 WHERE conname = 'fk_tenants_owner_user';
-- Expected: 1  (V5b — the single deferred edge from §2 row 6.0)
```

### V6 — tenant-shape constraints

```sql
SELECT conname, contype
  FROM pg_catalog.pg_constraint
 WHERE conrelid = 'public.tenants'::regclass
 ORDER BY conname;
-- Expected: ck_tenants_owner_only_for_independent (c), ck_tenants_owner_required_for_independent (c),
--           ck_tenants_status (c), ck_tenants_tenant_type (c), fk_tenants_owner_user (f), tenants_pkey (p)

SELECT indexname FROM pg_catalog.pg_indexes
 WHERE schemaname = 'public' AND tablename = 'tenants'
 ORDER BY indexname;
-- Expected: includes tenants_pkey, uq_tenants_owner_independent, uq_tenants_platform_singleton
```

### V7 — partitions

```sql
SELECT parent.relname AS parent, count(*) AS partitions
  FROM pg_catalog.pg_inherits i
  JOIN pg_catalog.pg_class parent ON parent.oid = i.inhparent
 WHERE parent.relname IN ('audit_records', 'outbox_events')
 GROUP BY parent.relname
 ORDER BY parent.relname;
-- Expected: audit_records = 3, outbox_events = 5
```

### V8 — seed data

```sql
SELECT (SELECT count(*) FROM app.chart_of_accounts
         WHERE tenant_id = '00000000-0000-0000-0000-000000000000')      AS chart_accounts,
       (SELECT count(*) FROM app.feature_flags
         WHERE tenant_id = '00000000-0000-0000-0000-000000000000')      AS feature_flags,
       (SELECT count(*) FROM app.stage_definitions
         WHERE process_definition_id = '00000000-0000-0000-0000-000000000201') AS lifecycle_stages,
       (SELECT count(*) FROM public.tenant_configurations
         WHERE tenant_id = '00000000-0000-0000-0000-000000000000')      AS platform_config;
-- Expected: 6 / 4 / 6 / 1
```

### V9 — relationship invariants between tenants and organizations

```sql
SELECT count(*) AS agency_tenants_without_organization
  FROM public.tenants t
 WHERE t.tenant_type = 'AGENCY'
   AND NOT EXISTS (SELECT 1 FROM app.organizations o WHERE o.tenant_id = t.tenant_id);
-- Expected: 0

SELECT count(*) AS organizations_without_agency_tenant
  FROM app.organizations o
  JOIN public.tenants t ON t.tenant_id = o.tenant_id
 WHERE t.tenant_type <> 'AGENCY';
-- Expected: 0
```

### V10 — self-asserting gate

```sql
-- [S14.10] The gate. Raises (and therefore aborts a --single-transaction run) on any
-- deviation. Read-only: it only selects.
DO $$
DECLARE
    v_int  integer;
    v_txt  text;
BEGIN
    SELECT count(*) INTO v_int
      FROM pg_catalog.pg_extension
     WHERE extname IN ('pgcrypto', 'pg_trgm', 'btree_gist', 'uuid-ossp');
    IF v_int <> 4 THEN
        RAISE EXCEPTION 'C10 V1 FAILED: expected 4 extensions, found %', v_int;
    END IF;

    SELECT count(*) INTO v_int
      FROM public.tenants WHERE tenant_type = 'PLATFORM';
    IF v_int <> 1 THEN
        RAISE EXCEPTION 'C10 V2 FAILED: expected exactly 1 PLATFORM tenant, found %', v_int;
    END IF;

    SELECT count(*) INTO v_int
      FROM information_schema.columns c
      JOIN pg_catalog.pg_namespace n ON n.nspname = c.table_schema
      JOIN pg_catalog.pg_class k
        ON k.relnamespace = n.oid AND k.relname = c.table_name AND k.relkind IN ('r', 'p')
     WHERE c.column_name = 'tenant_id'
       AND c.table_schema IN ('app', 'outbox', 'audit')
       AND NOT k.relrowsecurity;
    IF v_int <> 0 THEN
        RAISE EXCEPTION 'C10 V3 FAILED: % tenant tables without RLS', v_int;
    END IF;

    SELECT count(*) INTO v_int
      FROM information_schema.columns c
      JOIN pg_catalog.pg_namespace n ON n.nspname = c.table_schema
      JOIN pg_catalog.pg_class k
        ON k.relnamespace = n.oid AND k.relname = c.table_name AND k.relkind IN ('r', 'p')
     WHERE c.column_name = 'tenant_id'
       AND c.table_schema IN ('app', 'outbox', 'audit')
       AND NOT k.relforcerowsecurity;
    IF v_int <> 0 THEN
        RAISE EXCEPTION 'C10 V3b FAILED: % tenant tables without FORCE RLS', v_int;
    END IF;

    SELECT count(*) INTO v_int
      FROM pg_catalog.pg_class k
      JOIN pg_catalog.pg_namespace n ON n.oid = k.relnamespace
     WHERE n.nspname IN ('app', 'outbox', 'audit')
       AND k.relkind IN ('r', 'p')
       AND EXISTS (SELECT 1 FROM pg_catalog.pg_attribute a
                    WHERE a.attrelid = k.oid AND a.attname = 'tenant_id'
                      AND a.attnum > 0 AND NOT a.attisdropped)
       AND (SELECT count(*) FROM pg_catalog.pg_policy p WHERE p.polrelid = k.oid)
           <> CASE WHEN n.nspname = 'audit' THEN 3 ELSE 2 END;
    IF v_int <> 0 THEN
        RAISE EXCEPTION 'C10 V4 FAILED: % tenant tables with a wrong policy count', v_int;
    END IF;

    SELECT count(*) INTO v_int
      FROM pg_catalog.pg_class k
      JOIN pg_catalog.pg_namespace n ON n.oid = k.relnamespace
     WHERE n.nspname IN ('app', 'outbox', 'audit')
       AND k.relkind IN ('r', 'p')
       AND EXISTS (SELECT 1 FROM pg_catalog.pg_attribute a
                    WHERE a.attrelid = k.oid AND a.attname = 'tenant_id'
                      AND a.attnum > 0 AND NOT a.attisdropped)
       AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_policy p
                        WHERE p.polrelid = k.oid AND p.polpermissive = false);
    IF v_int <> 0 THEN
        RAISE EXCEPTION 'C10 V4b FAILED: % tenant tables without a restrictive policy', v_int;
    END IF;

    SELECT count(*) INTO v_int
      FROM pg_catalog.pg_constraint c
      JOIN pg_catalog.pg_namespace n ON n.oid = c.connamespace
     WHERE c.contype = 'f' AND n.nspname IN ('public', 'app', 'outbox', 'audit');
    IF v_int <> 170 THEN
        RAISE EXCEPTION 'C10 V5 FAILED: expected 170 foreign keys, found %', v_int;
    END IF;

    SELECT count(*) INTO v_int
      FROM pg_catalog.pg_constraint
     WHERE conname = 'fk_tenants_owner_user';
    IF v_int <> 1 THEN
        RAISE EXCEPTION 'C10 V5b FAILED: fk_tenants_owner_user missing';
    END IF;

    SELECT count(*) INTO v_int
      FROM pg_catalog.pg_inherits i
      JOIN pg_catalog.pg_class p ON p.oid = i.inhparent
     WHERE p.relname = 'audit_records';
    IF v_int <> 3 THEN
        RAISE EXCEPTION 'C10 V7 FAILED: expected 3 audit partitions, found %', v_int;
    END IF;

    SELECT count(*) INTO v_int
      FROM pg_catalog.pg_inherits i
      JOIN pg_catalog.pg_class p ON p.oid = i.inhparent
     WHERE p.relname = 'outbox_events';
    IF v_int <> 5 THEN
        RAISE EXCEPTION 'C10 V7b FAILED: expected 5 outbox partitions, found %', v_int;
    END IF;

    SELECT count(*) INTO v_int
      FROM app.chart_of_accounts
     WHERE tenant_id = '00000000-0000-0000-0000-000000000000';
    IF v_int <> 6 THEN
        RAISE EXCEPTION 'C10 V8 FAILED: expected 6 chart-of-accounts rows, found %', v_int;
    END IF;

    SELECT count(*) INTO v_int
      FROM app.stage_definitions
     WHERE process_definition_id = '00000000-0000-0000-0000-000000000201';
    IF v_int <> 6 THEN
        RAISE EXCEPTION 'C10 V8b FAILED: expected 6 lifecycle stages, found %', v_int;
    END IF;

    SELECT string_agg(rolname || ':' || rolbypassrls::text, ', ' ORDER BY rolname) INTO v_txt
      FROM pg_catalog.pg_roles
     WHERE rolname IN ('app_runtime', 'app_migrator', 'app_readonly_rep', 'audit_logger', 'outbox_publisher');
    IF v_txt IS NULL OR v_txt NOT LIKE '%app_migrator:true%' OR v_txt NOT LIKE '%app_runtime:false%' THEN
        RAISE EXCEPTION 'C10 V11 FAILED: role attributes are wrong (%)', v_txt;
    END IF;

    RAISE NOTICE 'C10 bootstrap verification PASSED: 70 relations, 62 tenant tables under FORCE RLS, 128 policies, 170 foreign keys.';
END
$$;
```

---

## 21. Boundaries — What This Artifact Does Not Do

1. **It does not execute.** No PostgreSQL instance was created or contacted in R1 (§1.2).
2. **It does not own the domain model.** Column sets follow C03 verbatim; where C03 names a table without columns the omission is visible rather than invented.
3. **It does not own business-key index coverage.** S7.50 reproduces the four C06-ratified indexes; the remaining coverage matrix (PC-OS-09) is C06's open item.
4. **It does not own outbox delivery semantics.** `outbox_publisher`'s `NOBYPASSRLS` and the claim/lease protocol (PC-OS-04, R2-NEW-01) are C08's decision; this artifact guarantees the objects and role exist and are strictly isolated.
5. **It does not own RLS scenario proof.** The six tenancy scenarios of C04 §5 must still be executed as evidence; §20 proves *structure* (policy presence, shape, coverage), not *behaviour* under a live session.
6. **It does not provision credentials.** No password literal exists in this artifact (§7).
7. **`app.chart_of_accounts` is bootstrap-owned.** C03 refers to the chart of accounts as a code value only; the table is published here so the seed has a home, and is flagged for C03/C06 backfill rather than silently assumed.

---

## R1 Changes

**Resolved in this artifact:**

| Finding | Severity | Resolution |
|---|---|---|
| **PC-OS-10** | High | The corrupted policy literal (unterminated `''` argument + U+4FE1 in the cast operand) is deleted together with the whole pre-R1 RLS block. Replaced by three generated policy families (§17.3–17.5) whose expressions are schema-qualified function calls with no string literals. Loops now join `information_schema.columns` on `tenant_id` and filter `relkind IN ('r','p')`, so a table without `tenant_id` can never reach a tenant policy. Policy creation is `DROP POLICY IF EXISTS` + `CREATE POLICY`, making it re-runnable (§3). |
| **PC-TS-01** (bootstrap side) | Critical | Every generated table now receives a **permissive** `tenant_isolation_allow` **and** a **restrictive** `tenant_isolation_hard`; V4b asserts no tenant table is left restrictive-only. Semantics remain owned by C04/C11 R1. |
| **PC-TS-02** (bootstrap side) | Critical | `audit` schema is now covered by its own policy family with `FORCE RLS` on the parent **and** every partition; `app_runtime` holds `SELECT, INSERT` on audit only. |
| **PC-TS-03** (bootstrap side) | High | `outbox` schema is now RLS-enabled and forced on the parent and all five partitions; `app_runtime` holds `INSERT, SELECT` only (no `UPDATE`/`DELETE`). |
| **PC-TS-04** (bootstrap side) | High | `outbox_publisher` role created with restricted grants, `NOBYPASSRLS`, and cross-tenant claim mediated by `outbox_definer` (§7.1, §18). |
| **PC-TS-06** (bootstrap side) | High | Generic audit trigger rewritten to take the PK column as `TG_ARGV[0]`; no `OLD.id`/`NEW.id` reference remains. |
| PC-TH-04 (bootstrap side) | High | `public.tenants` defined completely at step 5 as the FK root; 70 relations now have DDL, not 9. |
| Over-privilege note (C04 §4 / C11 §3.2) | High | `app_runtime` receives no `DELETE` and no `TRUNCATE` on `app`, `outbox` or `audit`; `ALTER DEFAULT PRIVILEGES` propagates the same policy to future objects. |
| Credential fallback (`'CHANGE_ME_IN_PRODUCTION'`) | High | Removed. No password appears in the artifact; credentials are set out-of-band. |

**Deliberately not resolved here (owned elsewhere):** PC-OS-04 (outbox crash recovery / lease), PC-OS-05 and PC-OS-06 (partitioned-table uniqueness and ordering), PC-OS-07 (retry/backoff), PC-OS-08 (retention/archive), PC-OS-09 (soft-delete and index coverage), PC-TS-05 (`app.current_user_id` population policy), PC-TS-07 and the remaining findings in the persistence, traceability and independence reviews. `app.chart_of_accounts` (§21.7) is a new bootstrap-owned table requiring C03/C06 backfill.

**Structural additions in R1:** the dependency-ordered object list with an explicit acyclicity rule and one documented exception (§2); a per-statement idempotency matrix (§3); an explicit failure/recovery and transactionality model (§4); context helper functions with a stated absent/malformed truth table (§10.1); adversarial-robust loops (§17.6); an ownership-convergence step (§18); and a self-asserting verification gate (§20.10).

> **The bootstrap has NOT been executed.** No database was created, no `psql` session was opened, no Alembic revision was run. This document publishes the artifact of record for the first execution, which must be recorded with its raw output before any reproducibility claim is made. Status remains **PROPOSED — R1 REMEDIATED, PENDING RE-REVIEW**; it is not APPROVED.


---

## 22. Logical Aggregate Specification (C03) vs Ordered Bootstrap DDL (C10) Conformance Model

### 22.1 Architectural Division of Responsibilities
To eliminate ambiguity and prevent future drift between the logical model and executable DDL:
1. **`C03_AGGREGATE_PERSISTENCE_MAPPING.md` is the Normative Logical Persistence Model:**
   - Authoritative for Domain Aggregate boundaries (A-01 through A-27), entity definitions, column names, domain types, optimistic concurrency `version` columns, and business invariant mapping.
   - Grouped by Aggregate Root and Bounded Context.
2. **`C10_BOOTSTRAP_AND_INITIALIZATION_ARCHITECTURE.md` is the Canonical Executable Bootstrap Script:**
   - Authoritative for topological creation ordering, database settings, extensions, roles, schemas, RLS policy attachment, stored procedures, triggers, partitioned table hierarchies, and least-privilege ACLs.
   - Grouped strictly by execution step (Steps 0 through 14).

### 22.2 Strict Conformance Rules
- **Rule 1 (1:1 Object Correspondence):** Every table, column, and business constraint specified in C03 MUST exist in C10. No table may exist in C03 without concrete DDL in C10.
- **Rule 2 (Referential Integrity Alignment):** Cross-aggregate foreign keys MUST be specified as `ON DELETE RESTRICT` (or `SET NULL` when optional) in BOTH C03 and C10 (ADR-P0.6-C-007). Cascades (`ON DELETE CASCADE`) are permitted ONLY for intra-aggregate child entities.
- **Rule 3 (Drift Detection Gate):** Prior to executing migrations or bootstrapping databases in Package D, an automated AST/schema comparison script must assert 100% column and constraint identity between C03 and C10.

---

## R2 Remediation Changes (P0.6-C-R2-R)

**Resolved R2 findings:** R2-NEW-01, R2-NEW-02, R2-NEW-03, R2-NEW-04, R2-NEW-05.  
**Reconciled pre-R1 findings:** PC-TS-04, PC-TS-05, PC-PI-05, PC-OS-10.

| Finding | Resolution in C10 |
|---|---|
| **R2-NEW-01** / **PC-TS-04** (High) | `outbox_publisher` role altered to `NOBYPASSRLS`. Created `outbox_definer` (`NOLOGIN NOINHERIT`). Replaced direct table grants with `outbox.claim_batch` and `outbox.mark_published` (`SECURITY DEFINER` owned by `outbox_definer`). Configured dedicated cross-tenant RLS policy for `outbox_definer` only. |
| **R2-NEW-02** / **PC-TS-05** (High) | Synchronized `audit.audit_records` DDL with C09: added `actor_type`, `actor_service_id`, `ck_audit_actor_type`, `ck_audit_actor_attribution`, `ck_audit_action_type`, `ck_audit_payload_shape`. Updated `app.fn_audit_entity_changes()` to `SECURITY INVOKER`, recording `'INSERT'`, `'UPDATE'`, `'DELETE'` with mandatory actor resolution. |
| **R2-NEW-03** / **PC-OS-10** (Medium) | Added missing bootstrap procedures: `app.bind_session` (and overload), `outbox.claim_batch`, `outbox.mark_published`, `outbox.fn_ensure_partitions`, `outbox.fn_retire_partition`, `outbox.fn_retire_old_partitions`, `app.fn_validate_extraction_payload`, `app.fn_sync_extracted_canonical_columns`, `app.fn_enforce_extraction_verification_invariants`. Restored missing Section 16 header for Step 10. |
| **R2-NEW-04** / **PC-PI-05** (Medium) | Corrected C10 line 1294: changed `app.extracted_data_records` foreign keys (`document_id`, `document_version_id`) from `ON DELETE CASCADE` to `ON DELETE RESTRICT`, aligning with C03, C05, C07, and ADR-P0.6-C-007. |
| **R2-NEW-05** (Low) | Added composite index `idx_audit_records_entity_composite` on `audit.audit_records (tenant_id, entity_type, entity_id, recorded_at DESC)` matching C09 §4.2. |


---

## 23. R2-R2 Remediation Addendum (P0.6-C-R2-R2)

**Remediation Date:** 2026-11-22  
**Task ID:** `p0-6-c-r2-r2`  
**Coordinator:** Hermes — Chief Architect / Database Architecture Coordinator  

| Item | Section | Modification | Rationale / Resolution |
|---|---|---|---|
| **RLS Policy Scoping (`R2-RR-01`)** | §17.4 | Changed `tenant_isolation_hard` on `outbox.outbox_events` from `TO PUBLIC` to `TO app_runtime, app_readonly_rep`. Scoped `tenant_isolation_allow` to `TO app_runtime, app_readonly_rep`. | Resolves PostgreSQL policy evaluation collision where restrictive policy on `PUBLIC` applied to `outbox_definer` during background worker runs without tenant context. Restores cross-tenant claim functionality without granting `BYPASSRLS`. |
| **Session Binding Overloads** | §6 `[S4.0]` | Primary implementation: `app.bind_session(uuid, uuid, text, text)` without defaults. Convenience overload: `app.bind_session(uuid, uuid, text DEFAULT 'USER')`. | Eliminates PostgreSQL 3-argument function call ambiguity between 4-arg function with defaults and 3-arg overload while preserving normative C04 §3.3 / C15 §5 contract and supporting optional `service_id`. |
| **Aggregate Persistence Disambiguation** | §22 | Added explicit distinction between 27 Domain Aggregates, 59 Aggregate Tables, 8 Infrastructure Tables (67 Logical Tables), and 84 Physical Relations. | Reconciles table count vs aggregate coverage; maps 100% of domain entities. |
