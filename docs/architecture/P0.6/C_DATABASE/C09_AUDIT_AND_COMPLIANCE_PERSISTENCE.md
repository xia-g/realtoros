# C09 — Audit and Compliance Persistence Architecture

**Package:** P0.6-C — Database Architecture
**Artifact:** C09
**Package ID:** `pkg-database-002`
**Phase:** P0.6-C
**Revision:** R1.5 (2026-11-22)
**Status:** PROPOSED — READY FOR INDEPENDENT REVIEW
**Baseline:** `faabf30fe6fead08088f83ba971ba4d154b3e109`
**Engine:** PostgreSQL 17.x
**R1 Remediation:** 2026-11-22 — see R1_REMEDIATION_REPORT.md

---

## 1. Scope, Status and Method

This artifact specifies the physical persistence of the two record classes that must
never be rewritten:

1. **Double-entry general ledger** — `app.ledger_entries`, `app.posting_legs`
   (aggregate A-12, RP-008, INV-038).
2. **Compliance audit trail** — `audit.audit_records` (aggregate A-27, RP-018, INV-070),
   partitioned, plus its partition lifecycle.

It is **documentation only**. Nothing in this document has been executed. There is no
database, no migration and no test transcript behind any statement here; every claim of
behaviour is a specification and is listed as unverified in §8.3 until C04 §14 / C11 §7
obligations are run.

### 1.1 What R1.5 changed (and why)

| R1.5 change | Finding |
|---|---|
| Ledger and audit DDL completed (columns, constraints, indexes, partitions) with the partition key inside the primary key | PC-TS-10 (partition/retention coupling), PC-PI-07 |
| Audit trigger rewritten: PK column passed as `TG_ARGV[0]`, explicit `INSERT`/`UPDATE`/`DELETE` branches, actor and tenant guards that **raise** | PC-TS-05, PC-TS-06 |
| Audit table gains `actor_type` / `actor_service_id` and a `CHECK` that makes attribution mandatory | PC-TS-05 |
| Immutability made two-layer: revoked `UPDATE`/`DELETE` privileges **and** triggers, plus `TRUNCATE` triggers | PC-TS-07 |
| Audit RLS referenced to C04 §7; per-partition policies and grant removal added | PC-TS-02 |
| Retention de-hardcoded: parameter table (C11 §6), no statutory figure asserted | PC-TS-10 |
| Aggregate-by-aggregate mixin matrix with the 21/6 `deleted_at` split and the immutable-aggregate rule | PC-PI-03, PC-PI-04 |
| "What the audit trail can and cannot prove" made explicit | §8 |

### 1.2 Authorities this document obeys rather than restates

| Subject | Authority | This document |
|---|---|---|
| Session context, `app.bind_session`, `require_*` helpers, `actor_type` | **C04 §3, §9.2** | calls them; does not redefine them |
| RLS policy shape for `audit.audit_records` | **C04 §7** | references; adds only the partition consequence (§4.3) |
| Grants and revocations | **C04 §10.2**, C11 §2 | references; reproduces the two ledger/audit blocks as the layer being relied on |
| Retention parameter table `audit.retention_policy` | **C11 §6** | references; adds partition mechanics (§7) |
| Object creation order, object names and trigger attachments | **C10** | follows C10's step labels S8.1/S8.2 (audit table and partitions), S10.3 (balance), S10.4 (audit tamper-proof) and S10.5 (entity audit attachments) |
| Aggregate → table mapping | **C03** | consumes; §6 corrects the mixin application |

Where this document and C10 differ, the difference is one of *content required by a
finding* (constraints, guards, one function attribute). Every such delta is listed in
§10 rather than left to be discovered.

---

## 2. Immutability: Four Layers, and Why One Is Not Enough

The pre-R1 design enforced immutability with a trigger only (C09 §2.2, §3.2) while
granting `app_runtime` `UPDATE` and `DELETE` on all of `app` (PC-TS-07). A trigger-only
control is defeated by any of: a disabled trigger, a trigger bug, a `SECURITY DEFINER`
path that skips it, or a `TRUNCATE` (row triggers do not fire on `TRUNCATE` at all).

The corrected design states four independent layers. Each is specified in this document
and each fails independently.

| # | Layer | Mechanism | Fails if |
|---|---|---|---|
| L1 | Privilege | `REVOKE UPDATE, DELETE, TRUNCATE` on ledger tables and audit from `app_runtime`; no `UPDATE`/`DELETE` grant ever issued (§3.5, §4.5) | a role is granted the privilege by a future migration |
| L2 | Row-level security | `ENABLE` + `FORCE` RLS on `audit.audit_records` (C04 §7); no `UPDATE`/`DELETE` policy exists at all | a role holds `BYPASSRLS` |
| L3 | Trigger | `BEFORE UPDATE OR DELETE` row triggers (`42501`) and `BEFORE TRUNCATE` statement triggers (§3.3, §4.4) | a role holding DDL disables the trigger |
| L4 | Ownership | tables owned by `app_migrator`; DDL is CI-only, no runtime network path (C11 §2) | `app_migrator` credentials are reachable from a runtime host |

The residual is therefore narrow and named: an actor holding **both** `UPDATE` **and**
DDL, i.e. `app_migrator` (C11 §3 R2, T4). No claim is made that this actor is
prevented; the claim is that no *runtime* path reaches it.

Both layers are asserted separately in verification (§9): L1 denies with
`42501 permission denied for table …` before L3 is consulted, so a test that only sees
"an error" has not proved either layer.

---

## 3. Double-Entry Ledger Persistence (A-12, RP-008)

### 3.1 `app.ledger_entries` — aggregate root, append-only

```sql
CREATE TABLE IF NOT EXISTS app.ledger_entries (
    ledger_entry_id     UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id           UUID        NOT NULL REFERENCES public.tenants (tenant_id),
    financial_intent_id UUID        NULL REFERENCES app.financial_intents (financial_intent_id),
    deal_id             UUID        NULL REFERENCES app.deals (deal_id),
    entry_number        VARCHAR(64) NOT NULL,
    entry_date          TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    description         TEXT        NOT NULL,
    is_reversal         BOOLEAN     NOT NULL DEFAULT false,
    reverses_entry_id   UUID        NULL REFERENCES app.ledger_entries (ledger_entry_id),
    posted_by           UUID        NOT NULL REFERENCES public.users (user_id),
    created_at          TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),

    CONSTRAINT ck_ledger_reversal_consistency
        CHECK ( (is_reversal = false AND reverses_entry_id IS NULL)
             OR (is_reversal = true  AND reverses_entry_id IS NOT NULL) ),

    -- Entry numbers are unique per tenant, not globally: two agencies may both
    -- number their first entry "2026-0001". C03 A-12 states a global UNIQUE;
    -- see §10 D1.
    CONSTRAINT uq_ledger_entries_tenant_number UNIQUE (tenant_id, entry_number)
);
```

There is deliberately **no** `version`, `updated_at`, `updated_by` or `deleted_at`
column. Their absence is the schema-level statement of INV-038: there is no representable
state in which an entry is "edited". Corrections are new entries with
`is_reversal = true` and `reverses_entry_id` pointing at the original.

### 3.2 `app.posting_legs` — owned, append-only

```sql
CREATE TABLE IF NOT EXISTS app.posting_legs (
    leg_id          UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    ledger_entry_id UUID        NOT NULL
                                REFERENCES app.ledger_entries (ledger_entry_id)
                                ON DELETE RESTRICT,
    tenant_id       UUID        NOT NULL REFERENCES public.tenants (tenant_id),
    account_code    VARCHAR(32) NOT NULL,
    direction       VARCHAR(6)  NOT NULL,
    amount          NUMERIC(15, 2) NOT NULL,
    currency        VARCHAR(3)  NOT NULL DEFAULT 'RUB',
    created_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),

    CONSTRAINT ck_posting_legs_direction CHECK (direction IN ('DEBIT', 'CREDIT')),
    CONSTRAINT ck_posting_legs_amount    CHECK (amount > 0),
    CONSTRAINT ck_posting_legs_currency  CHECK (currency ~ '^[A-Z]{3}$')
);
```

`ON DELETE RESTRICT` and not `CASCADE`: C05 §3.5 carries a comment claiming legs
"cascade from LedgerEntry (immutable upon insert)" against DDL that says `RESTRICT`
(PC-PI-07). `RESTRICT` is correct — a cascade would be a delete path into an immutable
child, and the parent cannot be deleted anyway.

Indexes required by the balance check (§3.4) and by ledger queries:

```sql
CREATE INDEX IF NOT EXISTS idx_posting_legs_entry
    ON app.posting_legs (ledger_entry_id);

CREATE INDEX IF NOT EXISTS idx_ledger_entries_tenant_date
    ON app.ledger_entries (tenant_id, entry_date DESC);

CREATE INDEX IF NOT EXISTS idx_posting_legs_tenant_account
    ON app.posting_legs (tenant_id, account_code);
```

C06 owns the index strategy; these three are named here because the deferred balance
trigger performs one aggregate per entry per leg and is unindexed without the first.

### 3.3 Ledger immutability (INV-038)

Function body is identical to C10 S4.5 (same name, signature, `ERRCODE`), so the
bootstrap and this document cannot drift:

```sql
CREATE OR REPLACE FUNCTION app.fn_prevent_ledger_mutation()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
BEGIN
    RAISE EXCEPTION
        'Financial ledger entries and posting legs are immutable (INV-038). Post a reversing entry instead.'
        USING ERRCODE = '42501';
END;
$$;

-- Row-level: UPDATE and DELETE.
CREATE OR REPLACE TRIGGER trg_ledger_entries_immutable
    BEFORE UPDATE OR DELETE ON app.ledger_entries
    FOR EACH ROW EXECUTE FUNCTION app.fn_prevent_ledger_mutation();

CREATE OR REPLACE TRIGGER trg_posting_legs_immutable
    BEFORE UPDATE OR DELETE ON app.posting_legs
    FOR EACH ROW EXECUTE FUNCTION app.fn_prevent_ledger_mutation();

-- Statement-level: TRUNCATE. Row triggers do not fire on TRUNCATE; without these two
-- the trigger layer has a one-statement hole and only the grant layer stands in it.
CREATE OR REPLACE TRIGGER trg_ledger_entries_no_truncate
    BEFORE TRUNCATE ON app.ledger_entries
    FOR EACH STATEMENT EXECUTE FUNCTION app.fn_prevent_ledger_mutation();

CREATE OR REPLACE TRIGGER trg_posting_legs_no_truncate
    BEFORE TRUNCATE ON app.posting_legs
    FOR EACH STATEMENT EXECUTE FUNCTION app.fn_prevent_ledger_mutation();
```

`RETURN` is unreachable: the function always raises. That is intentional — a
`BEFORE` trigger that returns normally would let the mutation proceed.

### 3.4 Deferred balance constraint (RP-008)

Two invariants must hold at `COMMIT` for every entry: debits equal credits, and all legs
of one entry share one currency. Both are checked by one constraint trigger, attached to
**both** tables.

```sql
CREATE OR REPLACE FUNCTION app.fn_verify_ledger_balance()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER                 -- reads the whole entry regardless of caller row visibility
SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_entry_id      uuid;
    v_legs          bigint;
    v_foreign_legs  bigint;
    v_currencies    bigint;
    v_debit         numeric(15, 2);
    v_credit        numeric(15, 2);
BEGIN
    -- Both tables carry the entry key under the same column name, so one body serves
    -- both attachments without a TG_TABLE_NAME branch.
    v_entry_id := NEW.ledger_entry_id;

    PERFORM 1 FROM app.ledger_entries e WHERE e.ledger_entry_id = v_entry_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Ledger entry % does not exist', v_entry_id
            USING ERRCODE = '23503';
    END IF;

    SELECT count(pl.leg_id),
           count(*) FILTER (WHERE pl.tenant_id <> e.tenant_id),
           count(DISTINCT pl.currency),
           COALESCE(sum(pl.amount) FILTER (WHERE pl.direction = 'DEBIT'),  0),
           COALESCE(sum(pl.amount) FILTER (WHERE pl.direction = 'CREDIT'), 0)
      INTO v_legs, v_foreign_legs, v_currencies, v_debit, v_credit
      FROM app.ledger_entries e
      LEFT JOIN app.posting_legs pl ON pl.ledger_entry_id = e.ledger_entry_id
     WHERE e.ledger_entry_id = v_entry_id;

    IF v_legs = 0 THEN
        RAISE EXCEPTION 'Ledger entry % has no posting legs; an entry is not a posting', v_entry_id
            USING ERRCODE = '23514';
    END IF;

    IF v_foreign_legs > 0 THEN
        RAISE EXCEPTION 'Ledger entry % has legs in a different tenant (% of % legs)',
            v_entry_id, v_foreign_legs, v_legs
            USING ERRCODE = '42501';
    END IF;

    IF v_currencies > 1 THEN
        RAISE EXCEPTION 'Ledger entry % mixes % currencies; balance is only defined per currency',
            v_entry_id, v_currencies
            USING ERRCODE = '23514';
    END IF;

    IF v_debit <> v_credit THEN
        RAISE EXCEPTION 'Ledger entry % is unbalanced: debits % <> credits %',
            v_entry_id, v_debit, v_credit
            USING ERRCODE = '23514';
    END IF;

    RETURN NULL;                 -- AFTER trigger
END;
$$;

-- Leg attachment (C10 S10.3): catches legs appended after the entry was written.
CREATE CONSTRAINT TRIGGER trg_verify_ledger_balance_deferred
    AFTER INSERT ON app.posting_legs
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION app.fn_verify_ledger_balance();

-- Entry attachment: the only way to catch an entry committed with zero legs.
CREATE CONSTRAINT TRIGGER trg_verify_ledger_balance_on_entry
    AFTER INSERT ON app.ledger_entries
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION app.fn_verify_ledger_balance();
```

Design notes, each load-bearing:

* **`DEFERRABLE INITIALLY DEFERRED` is mandatory, not cosmetic.** Legs are inserted one
  at a time; after the first leg the entry is *by definition* unbalanced. An immediate
  check would make every multi-leg posting fail. The constraint is evaluated at
  `COMMIT`, which is why a partial posting can never be committed and a mid-transaction
  state is never observable.
* **Constraint triggers must be `FOR EACH ROW`.** PostgreSQL does not accept a
  statement-level constraint trigger, so the cost is one indexed aggregate per entry per
  leg at commit time (2–10 legs per entry in practice). This is the price of expressing a
  multi-row invariant as a constraint; the alternative — a `CHECK` on one row — cannot
  see the other legs.
* **Both attachments are needed.** The leg attachment (C10 S10.3) fires for states that
  gain legs; it cannot fire for an entry that never gets any. The entry attachment closes
  that hole: an entry committed with zero legs raises `23514` at `COMMIT` instead of
  becoming a permanent, silent, legless posting.
* **`SECURITY DEFINER`** keeps the aggregate stable regardless of the caller's RLS row
  visibility: the sum must cover *all* legs of the entry, and a caller who could see only
  some of them would compute a false balance.
* **Currency coherence** is checked in the same pass. Balancing 100 000 RUB of debits
  against 100 000 USD of credits is numerically equal and financially meaningless.

### 3.5 Ledger grant layer (PC-TS-07, L1)

Reproduced from C04 §10.2, which is authoritative; shown here because this document
relies on it:

```sql
GRANT  SELECT, INSERT, UPDATE ON ALL TABLES IN SCHEMA app TO app_runtime;  -- C04 §10.2
REVOKE DELETE, TRUNCATE      ON ALL TABLES IN SCHEMA app FROM app_runtime;

-- Append-only at the privilege layer, not only at the trigger layer.
REVOKE UPDATE, DELETE, TRUNCATE
    ON app.ledger_entries, app.posting_legs
    FROM app_runtime;
```

Effect: `UPDATE app.ledger_entries …` as `app_runtime` fails with
`42501 permission denied for table ledger_entries` **before** the trigger is consulted.
The trigger remains the second layer for any role that does hold `UPDATE` (today, only
`app_migrator`).

### 3.6 Known limits of the ledger design

| Limit | Consequence | Compensating control |
|---|---|---|
| `posting_legs` carries no actor column and is not audited by §5 | who posted a specific leg cannot be proved from the leg | `ledger_entries.posted_by` names the human for the entry; the entry and its legs are written in one transaction |
| Balance is checked on `INSERT` only | a hypothetical `UPDATE` of legs would not be re-checked | `UPDATE` is denied at L1 and raises at L3; there is no legal write path |
| Zero-leg state detected at `COMMIT`, not at `INSERT` | a violation surfaces as a `COMMIT`-time `23514`, not as an `INSERT` error | acceptable: application code must treat `COMMIT` failure as the posting failure |
| No `entry_number` sequence object | two concurrent postings may choose the same number and the second fails on `uq_ledger_entries_tenant_number` | retry loop in the posting service; a sequence would break per-tenant numbering |

---

## 4. Compliance Audit Trail Persistence (A-27, RP-018)

### 4.1 `audit.audit_records` — partitioned parent

```sql
CREATE SCHEMA IF NOT EXISTS audit;

CREATE TABLE IF NOT EXISTS audit.audit_records (
    audit_record_id  UUID        NOT NULL DEFAULT gen_random_uuid(),
    tenant_id        UUID        NOT NULL,
    actor_user_id    UUID        NULL REFERENCES public.users (user_id),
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

    -- The partition key must be part of every unique constraint on a partitioned
    -- table, so the primary key is composite and declared in that order.
    CONSTRAINT pk_audit_records PRIMARY KEY (recorded_at, audit_record_id),

    CONSTRAINT ck_audit_actor_type
        CHECK (actor_type IN ('USER', 'SERVICE', 'WORKER')),

    -- Attribution is mandatory and actor_type is a truthful discriminator:
    -- a human row has a user and no service identity; a system row the reverse.
    -- No row with neither can exist, so an anonymous mutation cannot be recorded.
    CONSTRAINT ck_audit_actor_attribution
        CHECK ( (actor_type = 'USER'
                    AND actor_user_id IS NOT NULL
                    AND actor_service_id IS NULL)
             OR (actor_type IN ('SERVICE', 'WORKER')
                    AND actor_user_id IS NULL
                    AND actor_service_id IS NOT NULL) ),

    -- The vocabulary is exactly the three mutations this trail can witness. A new
    -- action type is a migration, not a configuration change: silent vocabulary
    -- growth is how an audit trail stops being queryable.
    CONSTRAINT ck_audit_action_type
        CHECK (action_type IN ('INSERT', 'UPDATE', 'DELETE')),

    -- Each branch must carry the row images that make the claim meaningful.
    CONSTRAINT ck_audit_payload_shape
        CHECK ( (action_type = 'INSERT' AND old_values IS NULL     AND new_values IS NOT NULL)
             OR (action_type = 'UPDATE' AND old_values IS NOT NULL AND new_values IS NOT NULL)
             OR (action_type = 'DELETE' AND old_values IS NOT NULL AND new_values IS NULL) )
) PARTITION BY RANGE (recorded_at);
```

`tenant_id` deliberately has **no** foreign key to `public.tenants`: audit rows must
outlive tenant archival, and C05 classifies them as logical-identity references only
(C10 §14 states the same). The platform tenant's reserved all-zero UUID
(`00000000-0000-0000-0000-000000000000`, C10 S13.1) is the tenant of record for
platform-level administrative actions.

`ip_address` and `user_agent` are nullable and, for trigger-written rows, always `NULL`:
the database cannot observe the client address. They exist for rows written by an
application path that knows them, and a value there is application testimony, not
database evidence — see §8.2.

### 4.2 Partitions

Quarterly `RANGE` partitions on `recorded_at`, plus a `DEFAULT` safety net so that an
audit write can never fail for lack of a partition. Cadence is a maintenance policy
(C02 §5.2), not a legal figure; see §7.

```sql
CREATE TABLE IF NOT EXISTS audit.audit_records_y2026q4
    PARTITION OF audit.audit_records
    FOR VALUES FROM ('2026-10-01 00:00:00+00') TO ('2027-01-01 00:00:00+00');

CREATE TABLE IF NOT EXISTS audit.audit_records_y2027q1
    PARTITION OF audit.audit_records
    FOR VALUES FROM ('2027-01-01 00:00:00+00') TO ('2027-04-01 00:00:00+00');

CREATE TABLE IF NOT EXISTS audit.audit_records_y2027q2
    PARTITION OF audit.audit_records
    FOR VALUES FROM ('2027-04-01 00:00:00+00') TO ('2027-07-01 00:00:00+00');

CREATE TABLE IF NOT EXISTS audit.audit_records_default
    PARTITION OF audit.audit_records DEFAULT;
```

Indexes are created on the parent and cascade to every existing and future partition:

```sql
-- Entity history: "what happened to this deal?"
CREATE INDEX IF NOT EXISTS idx_audit_records_entity
    ON audit.audit_records (entity_type, entity_id, recorded_at DESC);

-- Tenant timeline: the only shape an application read uses.
CREATE INDEX IF NOT EXISTS idx_audit_records_tenant_time
    ON audit.audit_records (tenant_id, recorded_at DESC);

-- Cold range scans (retention verification, archive export). BRIN, not B-tree:
-- the table is append-ordered on recorded_at. C06 (index strategy) owns this index;
-- repeated here because it is created on the partitioned parent.
CREATE INDEX IF NOT EXISTS idx_audit_records_recorded_at_brin
    ON audit.audit_records USING brin (recorded_at);
```

### 4.3 Partitions do not inherit policies — the step that makes §4.1 safe

C04 §7.3 states that partitions are protected because "direct privileges on partitions
are never granted" and "no default privileges are configured for `audit`". **The second
premise does not hold in the current package**: C10 §18 configures

```sql
ALTER DEFAULT PRIVILEGES FOR ROLE app_migrator IN SCHEMA audit
    GRANT SELECT, INSERT ON TABLES TO app_runtime;
```

so a partition created by `app_migrator` — including every partition the quarterly job
creates — **does** receive a direct `SELECT`/`INSERT` grant. A policy on the parent is
applied when the parent is queried; a query naming a partition is evaluated against that
partition's own policies, of which a fresh partition has none. The combination is a
direct, cross-tenant read path into audit data: exactly PC-TS-02 in a new place.

Therefore every partition, at creation, must be given the same treatment as the parent.
This is the normative procedure; the DDL below is per-partition and must be generated,
not hand-edited:

```sql
-- 1. Enable and force RLS on the partition itself.
ALTER TABLE audit.audit_records_y2027q2 ENABLE ROW LEVEL SECURITY;
ALTER TABLE audit.audit_records_y2027q2 FORCE  ROW LEVEL SECURITY;

-- 2. Remove the inherited direct grants.
REVOKE ALL ON audit.audit_records_y2027q2
    FROM PUBLIC, app_runtime, app_readonly_rep, platform_auditor;

-- 3. Mirror the parent's policies so that behaviour does not depend on which
--    relation the query names. Names follow C10 §17.5 (see §10 D6).
CREATE POLICY audit_append_allow ON audit.audit_records_y2027q2
    AS PERMISSIVE FOR INSERT TO app_runtime
    WITH CHECK (tenant_id = app.require_tenant_id());

CREATE POLICY audit_read_allow ON audit.audit_records_y2027q2
    AS PERMISSIVE FOR SELECT TO app_runtime, app_readonly_rep
    USING (tenant_id = app.require_tenant_id());

CREATE POLICY tenant_isolation_hard ON audit.audit_records_y2027q2
    AS RESTRICTIVE FOR ALL TO PUBLIC
    USING       (tenant_id = app.require_tenant_id())
    WITH CHECK  (tenant_id = app.require_tenant_id());
```

Creating the partition and applying steps 1–3 must be **one transaction**. A partition
that exists without its policies is a live cross-tenant read surface for as long as it
exists; that window must be zero, not "until the next maintenance run".

Operational rules for the `DEFAULT` partition:

1. The next quarter's partition is created **before** the quarter starts (job runs in the
   last week of the preceding quarter). While a range exists as a real partition, no row
   can land in `DEFAULT`.
2. `ATTACH PARTITION` for a range that overlaps rows already in `DEFAULT` fails
   (`updated partition constraint for default partition would be violated by some row`).
   Because rule 1 keeps `DEFAULT` empty in normal operation, this is an incident
   condition, not a routine one; recovery is to move the affected rows into a staging
   table, attach, and re-insert — a DBA procedure, not an application path.
3. `DEFAULT` is a safety net for audit *availability* (an audit write must never fail on
   a missing partition), never a retention mechanism.

### 4.4 Audit immutability (INV-070) — triggers

Function body identical to C10 S4.7:

```sql
CREATE OR REPLACE FUNCTION audit.fn_prevent_audit_tampering()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
BEGIN
    RAISE EXCEPTION
        'Audit records are tamper-proof and immutable (INV-070).'
        USING ERRCODE = '42501';
END;
$$;

-- Created on the parent: PostgreSQL clones row triggers to every existing partition
-- and to every partition created later.
CREATE OR REPLACE TRIGGER trg_audit_tamper_proof
    BEFORE UPDATE OR DELETE ON audit.audit_records
    FOR EACH ROW EXECUTE FUNCTION audit.fn_prevent_audit_tampering();

-- TRUNCATE has no row image, so it needs a statement-level trigger. Note the residual:
-- a TRUNCATE trigger on the parent does not fire when a partition is truncated directly;
-- that case is covered only by the privilege layer (no role but app_migrator holds
-- TRUNCATE on any audit relation).
CREATE OR REPLACE TRIGGER trg_audit_no_truncate
    BEFORE TRUNCATE ON audit.audit_records
    FOR EACH STATEMENT EXECUTE FUNCTION audit.fn_prevent_audit_tampering();
```

### 4.5 Audit grant layer and RLS

RLS for `audit.audit_records` is specified **once**, in **C04 §7** (parent policies,
`platform_auditor` exception, and the reasoning for `USING (true)`). This document does
not restate it; §4.3 adds only the per-partition application that C04 §7.3 assumes.

The grant layer, reproduced from C04 §10.2:

```sql
GRANT  SELECT, INSERT ON audit.audit_records TO app_runtime;
GRANT  SELECT         ON audit.audit_records TO platform_auditor;
REVOKE UPDATE, DELETE, TRUNCATE ON audit.audit_records
    FROM app_runtime, platform_auditor;

-- Retention policy is configuration read by a maintenance job, not application state
-- (C11 §6). C10 §18's schema-wide GRANT includes it; this revoke restores C11's rule.
REVOKE ALL ON audit.retention_policy FROM app_runtime, app_readonly_rep, platform_auditor;
```

`app_runtime` holds `INSERT` because the audit trigger runs as the **invoker** (§5.2) and
must satisfy the `audit_append_allow` `WITH CHECK`. That is also the limit of the
attribution guarantee: a role that holds `INSERT` can hand-write a row that the trigger
never produced. §8.2 records this rather than papering over it.

---

## 5. The Generic Entity Audit Trigger

### 5.1 The PK indirection contract (PC-TS-06)

C02 §4 fixes the primary-key convention as `<singular_table>_id` — `deal_id`,
`document_id`, `organization_id`. The pre-R1 trigger read `OLD.id` / `NEW.id`, so on the
first `INSERT` or `UPDATE` of any audited table it raised
`record "new" has no field "id"` — the audit trail failed closed on the five most
sensitive tables (PC-TS-06).

The correction: the primary-key column name is a **trigger argument**, and the key is
extracted from the row image with `to_jsonb(...) ->> TG_ARGV[0]`. The trigger therefore
makes no assumption about column naming and works unchanged if the convention changes.

The contract is enforced, not documented-and-hoped:

* `TG_NARGS < 1`, an empty argument, or an argument naming a column absent from the row
  raises `22023` with the table, schema and argument in the message;
* an argument naming a non-UUID column raises `22023` (the cast is caught, so the
  failure names the argument rather than surfacing `22P02` from inside the trigger).

### 5.2 Function

```sql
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
    ------------------------------------------------------------------ 0. PK contract
    IF TG_NARGS < 1 OR TG_ARGV[0] IS NULL OR btrim(TG_ARGV[0]) = '' THEN
        RAISE EXCEPTION
            USING ERRCODE = '22023',
                  MESSAGE = format(
                      'audit trigger on %I.%I: primary-key column name missing; attach with '
                      'EXECUTE FUNCTION app.fn_audit_entity_changes(''<pk_column>'')',
                      TG_TABLE_SCHEMA, TG_TABLE_NAME);
    END IF;
    v_pk_column := btrim(TG_ARGV[0]);

    ------------------------------------------------------------------ 1. row images
    -- NEW is unassigned in a DELETE trigger and OLD in an INSERT trigger; touching the
    -- unassigned record raises "record new is not assigned yet". Materialising both
    -- images as jsonb first is what makes a single COALESCE below legal.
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

    ------------------------------------------------------------------ 2. tenant
    v_session_tid := app.require_tenant_id();   -- 42501 when unset: fail closed and loud

    -- A row with no tenant_id means the trigger was attached to a table that is not
    -- tenant-scoped. That is a schema error, not something to attribute to the session.
    IF (v_new ->> 'tenant_id') IS NULL AND (v_old ->> 'tenant_id') IS NULL THEN
        RAISE EXCEPTION
            USING ERRCODE = '23502',
                  MESSAGE = format(
                      'audit trigger on %I.%I: row carries no tenant_id; this trigger is only '
                      'valid on tenant-scoped tables', TG_TABLE_SCHEMA, TG_TABLE_NAME);
    END IF;

    v_row_tid := COALESCE((v_new ->> 'tenant_id')::uuid,
                          (v_old ->> 'tenant_id')::uuid);

    -- The third arm is defensive: unreachable while every audited table declares
    -- tenant_id NOT NULL, and kept so that a future nullable-tenant table degrades to
    -- "attributed to the session tenant" instead of an UNSET tenant.
    v_tenant_id := COALESCE(v_row_tid, v_session_tid);

    IF v_tenant_id <> v_session_tid THEN
        RAISE EXCEPTION
            USING ERRCODE = '42501',
                  MESSAGE = format(
                      'audit trigger on %I.%I: row tenant %s does not match transaction tenant %s',
                      TG_TABLE_SCHEMA, TG_TABLE_NAME, v_tenant_id, v_session_tid);
    END IF;

    ------------------------------------------------------------------ 3. actor
    v_actor_type := NULLIF(current_setting('app.current_actor_type', true), '');

    IF v_actor_type IS NULL THEN
        -- Neither GUC is bound. If a human is bound, treat the actor as USER; if nothing
        -- is bound at all, refuse. Silence here is what produced unattributable audit
        -- rows before (PC-TS-05).
        v_actor_id := app.try_user_id();
        IF v_actor_id IS NULL THEN
            RAISE EXCEPTION
                USING ERRCODE = '42501',
                      MESSAGE = format(
                          'audit trigger on %I.%I: no actor context — app.current_user_id and '
                          'app.current_actor_type are both unset. Bind the transaction with '
                          'app.bind_session().', TG_TABLE_SCHEMA, TG_TABLE_NAME);
        END IF;
        v_actor_type := 'USER';
    ELSIF v_actor_type NOT IN ('USER', 'SERVICE', 'WORKER') THEN
        RAISE EXCEPTION
            USING ERRCODE = '22023',
                  MESSAGE = format('audit trigger on %I.%I: invalid actor type %s',
                                   TG_TABLE_SCHEMA, TG_TABLE_NAME, v_actor_type);
    END IF;

    IF v_actor_type = 'USER' THEN
        v_actor_id   := app.require_user_id();   -- hard error when unset
        v_service_id := NULL;
    ELSE
        -- System actors are never attributed to a human: a worker cannot launder a
        -- human action behind its own identity, and a human cannot hide behind a
        -- worker. If a human is responsible, the transaction is bound as USER.
        v_actor_id   := NULL;
        v_service_id := session_user;            -- established by authentication, not by the client
        IF v_service_id IS NULL OR btrim(v_service_id) = '' THEN
            RAISE EXCEPTION
                USING ERRCODE = '42501',
                      MESSAGE = format('audit trigger on %I.%I: cannot resolve the system actor '
                                       'from session_user', TG_TABLE_SCHEMA, TG_TABLE_NAME);
        END IF;
    END IF;

    ------------------------------------------------------------------ 4. entity key
    BEGIN
        v_entity_id := CASE TG_OP
                           WHEN 'DELETE' THEN (v_old ->> v_pk_column)::uuid
                           ELSE               (v_new ->> v_pk_column)::uuid
                       END;
    EXCEPTION
        WHEN invalid_text_representation THEN
            RAISE EXCEPTION
                USING ERRCODE = '22023',
                      MESSAGE = format(
                          'audit trigger on %I.%I: TG_ARGV[0] = %I is not a UUID column',
                          TG_TABLE_SCHEMA, TG_TABLE_NAME, v_pk_column);
    END;

    IF v_entity_id IS NULL THEN
        RAISE EXCEPTION
            USING ERRCODE = '22023',
                  MESSAGE = format(
                      'audit trigger on %I.%I: column %I is absent or NULL on this row',
                      TG_TABLE_SCHEMA, TG_TABLE_NAME, v_pk_column);
    END IF;

    ------------------------------------------------------------------ 5. write
    IF TG_OP = 'DELETE' THEN
        INSERT INTO audit.audit_records
            (tenant_id, actor_user_id, actor_type, actor_service_id,
             action_type, entity_type, entity_id, old_values)
        VALUES
            (v_tenant_id, v_actor_id, v_actor_type, v_service_id,
             'DELETE', TG_TABLE_NAME, v_entity_id, v_old);
        RETURN OLD;
    END IF;

    IF TG_OP = 'UPDATE' THEN
        -- Belt and braces with the WITH CHECK: a NULL-vs-NULL comparison in a policy
        -- does not catch every shape of a cross-tenant move.
        IF (v_old ->> 'tenant_id') IS DISTINCT FROM (v_new ->> 'tenant_id') THEN
            RAISE EXCEPTION
                USING ERRCODE = '42501',
                      MESSAGE = format(
                          'audit trigger on %I.%I: tenant_id is immutable; cross-tenant row '
                          'transfer is not permitted', TG_TABLE_SCHEMA, TG_TABLE_NAME);
        END IF;

        INSERT INTO audit.audit_records
            (tenant_id, actor_user_id, actor_type, actor_service_id,
             action_type, entity_type, entity_id, old_values, new_values)
        VALUES
            (v_tenant_id, v_actor_id, v_actor_type, v_service_id,
             'UPDATE', TG_TABLE_NAME, v_entity_id, v_old, v_new);
        RETURN NEW;
    END IF;

    INSERT INTO audit.audit_records
        (tenant_id, actor_user_id, actor_type, actor_service_id,
         action_type, entity_type, entity_id, new_values)
    VALUES
        (v_tenant_id, v_actor_id, v_actor_type, v_service_id,
         'INSERT', TG_TABLE_NAME, v_entity_id, v_new);
    RETURN NEW;
END;
$$;
```

### 5.3 Branch semantics

| | `INSERT` | `UPDATE` | `DELETE` |
|---|---|---|---|
| Row images read | `NEW` only | `OLD` and `NEW` | `OLD` only |
| `old_values` | `NULL` (CHECK enforces) | `to_jsonb(OLD)` | `to_jsonb(OLD)` |
| `new_values` | `to_jsonb(NEW)` | `to_jsonb(NEW)` | `NULL` (CHECK enforces) |
| Entity key source | `NEW ->> TG_ARGV[0]` | `NEW ->> TG_ARGV[0]` | `OLD ->> TG_ARGV[0]` |
| Tenant source | row, must equal session | row, must equal session **and** unchanged | row, must equal session |
| Actor | `require_user_id()` or `session_user` | same | same |
| Returns | `NEW` | `NEW` | `OLD` |

`AFTER`, not `BEFORE`: the audit row must describe a change that actually committed
past every constraint; a `BEFORE` trigger also cannot see the row after later `BEFORE`
triggers have run.

### 5.4 Attachments — one per audited table, each naming its own PK

```sql
CREATE OR REPLACE TRIGGER trg_audit_deals
    AFTER INSERT OR UPDATE OR DELETE ON app.deals
    FOR EACH ROW EXECUTE FUNCTION app.fn_audit_entity_changes('deal_id');

CREATE OR REPLACE TRIGGER trg_audit_organizations
    AFTER INSERT OR UPDATE OR DELETE ON app.organizations
    FOR EACH ROW EXECUTE FUNCTION app.fn_audit_entity_changes('organization_id');

CREATE OR REPLACE TRIGGER trg_audit_memberships
    AFTER INSERT OR UPDATE OR DELETE ON app.memberships
    FOR EACH ROW EXECUTE FUNCTION app.fn_audit_entity_changes('membership_id');

CREATE OR REPLACE TRIGGER trg_audit_financial_intents
    AFTER INSERT OR UPDATE OR DELETE ON app.financial_intents
    FOR EACH ROW EXECUTE FUNCTION app.fn_audit_entity_changes('financial_intent_id');

CREATE OR REPLACE TRIGGER trg_audit_documents
    AFTER INSERT OR UPDATE OR DELETE ON app.documents
    FOR EACH ROW EXECUTE FUNCTION app.fn_audit_entity_changes('document_id');
```

| Table | `TG_ARGV[0]` | Note |
|---|---|---|
| `app.deals` | `deal_id` | A-8 root; the highest-value audit target |
| `app.organizations` | `organization_id` | A-2 root |
| `app.memberships` | `membership_id` | A-2 child; authorisation-relevant |
| `app.financial_intents` | `financial_intent_id` | A-11 root; approval evidence |
| `app.documents` | `document_id` | A-9 root; personal-data carrier |

Any new audited table passes its PK column name. Omitting it raises `22023` naming the
table — it does not silently write `entity_id = NULL` or fail with a record-field error.

### 5.5 Deliberately not audited

| Table | Why not |
|---|---|
| `app.ledger_entries`, `app.posting_legs` | Immutable (INV-038) and self-attributing (`posted_by`, `created_at`). Auditing an append-only table produces a second copy of the same fact with no new information, and would double the write amplification of every posting. |
| `audit.audit_records` | Writing an audit row for an audit row is an infinite regress or a recursion bug. |
| `outbox.outbox_events` | Messaging infrastructure; the aggregate change that caused the event is already audited. |
| `public.users`, `public.tenants` | Platform-level identity. Auditing them is desirable in principle (membership and tenant lifecycle changes are security events) and is a **declared gap**: neither table is in the attachment set, because the pre-R1 set was not and C04 §9.3 does not extend it. See §10 D7. |

---

## 6. Mixin Applicability Matrix (PC-PI-03, PC-PI-04)

### 6.1 The rule that governs the matrix

C02 §4.1 specifies a universal "Standard Audit & Lifecycle Mixin" — `tenant_id`,
`version`, `created_at/by`, `updated_at/by`, `deleted_at` — for "every tenant-scoped
entity in `app`", and C03 applies it in 4 of 27 aggregate blocks. PC-PI-04 records the
inconsistency. The resolution is not "apply it everywhere". It is:

> **Soft delete is an `UPDATE`.** `deleted_at` can only be set by `UPDATE`-ing the row.
> On an immutable aggregate that `UPDATE` is rejected by the immutability trigger
> (`42501`, INV-038 / INV-070). Applying the mixin to A-12 or A-27 would not make those
> aggregates deletable — it would give every erasure request a code path that fails at
> runtime with a privilege error, and would invite "just delete the audit row" as a
> design intent.

Two consequences follow, and they are the whole of the matrix:

1. `deleted_at` applies to **21 of 27** aggregates: every mutable business aggregate.
2. `version` applies to **25 of 27**: every mutable aggregate. The two immutable
   aggregates (A-12, A-27) have no version because they have no update to conflict.

The six aggregates without `deleted_at` are not "missing the mixin"; they are aggregates
whose lifecycle is *supersede*, *retract* or *never*, and whose erasure obligation is met
by de-identification (C11 §4.3: personal identifiers overwritten with deterministic
tombstones while surrogate keys survive), never by row deletion.

### 6.2 Matrix — aggregate by aggregate

`d` = `deleted_at`, `v` = `version INT NOT NULL DEFAULT 1`.

| ID | Aggregate | Root table | Lifecycle class | `d` | `v` | Consequence if the mixin were applied |
|---|---|---|---|---|---|---|
| A-1 | User | `public.users` | mutable, soft delete | ✔ | ✔ | — |
| A-2 | Organization | `app.organizations` | mutable, soft delete | ✔ | ✔ | — |
| A-3 | Tenant | `public.tenants` | mutable; `deleted_at` = retirement, row never removed | ✔ | ✔ | — (identity is referenced by every tenant-scoped table) |
| A-4 | Client | `app.clients` | mutable, soft delete | ✔ | ✔ | — |
| A-5 | Counterparty | `app.counterparties` | mutable, soft delete | ✔ | ✔ | — |
| A-6 | Relationship | `app.relationships` | mutable, soft delete | ✔ | ✔ | — |
| A-7 | Property | `app.properties` | mutable, soft delete | ✔ | ✔ | — |
| A-8 | Deal | `app.deals` | mutable, soft delete | ✔ | ✔ | — |
| A-9 | Document | `app.documents` | mutable, soft delete | ✔ | ✔ | — |
| A-10 | ExtractedData | `app.extracted_data_records` | mutable, soft delete | ✔ | ✔ | — (parent CASCADE is a separate defect, PC-PI-05) |
| A-11 | FinancialIntent | `app.financial_intents` | mutable, soft delete | ✔ | ✔ | — |
| **A-12** | **LedgerEntry** | `app.ledger_entries` | **immutable (INV-038)** | **✘** | **✘** | `deleted_at` unreachable: the `UPDATE` that sets it raises `42501`; erasure must be tombstoning, not deletion |
| A-13 | TaxRegime | `app.tax_regimes` | mutable, soft delete | ✔ | ✔ | — |
| **A-14** | **ComplianceCheck** | `app.compliance_check_results` | **evidentiary; supersede, never delete** | **✘** | **✔** | a deleted compliance check falsifies the deal's evidentiary record; a corrected check is a new row |
| **A-15** | **RiskScore** | `app.risk_scores` | **evidentiary; supersede, never delete** | **✘** | **✔** | same as A-14; deleting a score destroys the basis of a past decision |
| A-16 | ProcessDefinition | `app.process_definitions` | mutable, soft delete | ✔ | ✔ | — |
| A-17 | WorkflowTemplate | `app.workflow_templates` | mutable, soft delete | ✔ | ✔ | — |
| A-18 | AutomationRule | `app.automation_rules` | mutable, soft delete | ✔ | ✔ | — |
| A-19 | AIAgent | `app.ai_agents` | mutable, soft delete | ✔ | ✔ | — |
| A-20 | AIPolicy | `app.ai_policies` | mutable, soft delete | ✔ | ✔ | — |
| A-21 | KnowledgeArticle | `app.knowledge_articles` | mutable, soft delete | ✔ | ✔ | — |
| **A-22** | **Metric** | `app.metrics` | **time series; retract, never delete** | **✘** | **✔** | a deleted point falsifies a historical series; retraction is a new/zeroed point |
| **A-23** | **Notification** | `app.notifications` | **delivery evidence; retained** | **✘** | **✔** | deleting a notification destroys proof of what was sent, when |
| A-24 | Task | `app.tasks` | mutable, soft delete | ✔ | ✔ | — |
| A-25 | IntegrationAdapter | `app.integration_adapters` | mutable, soft delete | ✔ | ✔ | — |
| A-26 | FeatureFlag | `app.feature_flags` | mutable, soft delete | ✔ | ✔ | — |
| **A-27** | **AuditRecord** | `audit.audit_records` | **immutable (INV-070)** | **✘** | **✘** | `deleted_at` would make "erase the evidence" a column rather than an impossibility |

Counts: `deleted_at` **21/27** (all except A-12, A-14, A-15, A-22, A-23, A-27);
`version` **25/27** (all except A-12, A-27). Both counts are asserted, not asserted-about:
a schema check (§9 P4) compares the applied column set against this table.

### 6.3 What this corrects

* **PC-PI-04** — the `deleted_at` set is now explicit and justified per aggregate instead
  of 4-of-27 by accident.
* **PC-PI-03** — A-14, A-15, A-22 and A-23 are mutable and therefore carry `version`.
  C03 §23's claim "all mutable aggregate roots include `version`" becomes true rather
  than remaining an unenforced statement; C03 and C10 S7.28/S7.29 must carry the column
  (§10 D2).
* **C02 §4.1** must be amended from "every tenant-scoped entity" to "every mutable,
  deletable tenant-scoped entity", with this table as the list.

---

## 7. Retention (PC-TS-10)

### 7.1 The parameter, and what is not claimed

The pre-R1 package asserted "5 years per 152-FZ / 115-FZ" inside the partitioning design
(C02 §5.2) while C14 L-006 records the statutory period as **unresolved** (candidates
cited: 3, 5 and 75 years). A legal conclusion must not be baked into a partition cadence.

Retention is therefore a **deployment parameter**, defined once in **C11 §6** as
`audit.retention_policy` (`policy_key`, `retention_months`, `legal_basis`,
`is_provisional`, `effective_from`, `reviewed_by`, `reviewed_at`), seeded with
`('AUDIT_RECORDS', 60, 'Interim default pending legal validation L-006', true)`.

This document does not restate that table. It states only what the partition design
depends on:

| Statement | Status |
|---|---|
| The audit retention horizon is `audit.retention_policy.retention_months` for `policy_key = 'AUDIT_RECORDS'` | design |
| The seeded value (60 months) is a **neutral technical default**, not a statutory determination | design |
| The statutory period for transaction and audit records is unresolved pending L-006 | **deferred** |
| No statutory period is asserted in this document for the ledger, the audit trail, or any other table | **withheld** |
| When L-006 returns, the answer is applied as a **data change** (`UPDATE audit.retention_policy …`, `is_provisional = false`, `reviewed_by`/`reviewed_at` set), not as a migration | design |
| Partitions are **detached and archived**, never dropped (§7.3) | design |

### 7.2 Partition cadence is independent of retention

Quarterly partitions exist because a quarter is a convenient unit to detach and archive,
**not** because a statute says five years. Consequences:

* A retention answer of 3 years, 5 years or 75 years changes `retention_months` only; the
  partition scheme does not change.
* A retention answer shorter than the current physical archive is a legal question about
  deletion of already-archived evidence, and is **not** answered by this document.
* A horizon that is not a multiple of 3 is rounded **up** to the next quarter before use,
  so it always lands on a partition boundary (retaining longer is the safe direction).
  C11 §6's `CHECK (retention_months BETWEEN 1 AND 1200)` allows any value in that range;
  the rounding is a C09 operational rule for the archive job, and the job records it.

### 7.3 Archive procedure (detach, never drop)

```sql
-- Executed by the maintenance job as app_migrator, one partition per run.
-- Illustrative for the quarter that has fallen outside the horizon.
-- Precondition: the audit_archive tablespace exists (created by the DBA outside this
-- transaction; SET TABLESPACE rewrites the relation, so it is scheduled, not incidental).
ALTER TABLE audit.audit_records
    DETACH PARTITION audit.audit_records_y2026q4;

-- The detached relation keeps its name, its rows, its RLS state and its triggers,
-- is moved to the archive tablespace, and is renamed with an _archived suffix.
ALTER TABLE audit.audit_records_y2026q4 SET TABLESPACE audit_archive;
ALTER TABLE audit.audit_records_y2026q4 RENAME TO audit_records_y2026q4_archived;
REVOKE ALL ON audit.audit_records_y2026q4_archived FROM PUBLIC;
```

Rules:

1. **No `DROP`.** Nothing in this design deletes audit rows. Physical destruction of
   archived evidence requires an owner decision recorded outside the schema.
2. **Detach, do not delete in place.** `DELETE` on a partition is denied by L1 and L3 and
   would be slow, WAL-heavy and unverifiable.
3. **While `is_provisional = true` the job archives nothing** (C11 §6 rule 2). A
   provisional horizon is not a legal determination, and moving evidence offline on the
   strength of a guess is worse than retaining it. Once a reviewed horizon is set, a
   value below the 36-month guard floor is **rejected** by the job rather than executed.
4. **Ledger partitions do not exist.** `app.ledger_entries` and `app.posting_legs` are not
   partitioned and have no archive path in this design. Their retention is governed by
   C14's determination and is **not** asserted here (C11 §6 rule 5).
5. **The archive must be verified read-only, not assumed so.** `DETACH PARTITION` keeps
   the relation, its rows and its RLS policies, but the parent's row triggers exist on a
   partition only as *clones* of the parent's trigger, and the clone lifecycle across
   detach/attach is a PostgreSQL detail this artifact does not rely on. The job therefore
   asserts, before the run is considered complete: `pg_class.relrowsecurity` and
   `relforcerowsecurity` true on the detached relation, `pg_policies` still listing the
   three policies, `pg_trigger` listing a `BEFORE UPDATE OR DELETE` tamper trigger (create
   it explicitly on the detached relation if the clone is not retained), and no grants to
   any runtime role. An archived partition that fails any of these is a finding, not a
   stale archive.

---

## 8. What the Audit Trail Can and Cannot Prove

The audit trail is the evidence layer for every other control in the package. It is
therefore worth stating precisely what a row in `audit.audit_records` is evidence *of*,
and what it is not. Nothing in this section is a hedge on the design; it is the boundary
of the claim.

### 8.1 What it records

| # | Claim | Mechanism | Confidence |
|---|---|---|---|
| 1 | That a row in an audited table was inserted, updated or deleted | `AFTER` row trigger on `INSERT`/`UPDATE`/`DELETE` (§5.4); one audit row per row-change | high — the trigger fires after constraints pass, in the same transaction |
| 2 | Before and after state, as full-row JSONB | `to_jsonb(OLD)` / `to_jsonb(NEW)` | high — snapshot of the actual row, not an application-supplied diff |
| 3 | Which **human** performed it | `app.require_user_id()` raises when unset; the value is bound by `app.bind_session()` in middleware, not by the caller's SQL | high for attribution to the bound user; the binding itself is an application control |
| 4 | Which **system identity** performed it, for non-human actors | `actor_service_id := session_user`, established by authentication | high — the client cannot set `session_user` |
| 5 | That the row's tenant and the transaction's tenant agreed at write time | mismatch guard `42501` (§5.2 step 2) plus the insert policy's `WITH CHECK` | high — two independent checks |
| 6 | Wall-clock time of the write | `clock_timestamp()` in the DB, not the application clock | high for ordering within a partition; see §8.2 #10 for cross-transaction ordering |
| 7 | Identity of the affected row | `entity_id` from `TG_ARGV[0]`, so it works for `deal_id`-style keys | high — and `22023` if the argument is wrong, never a silent `NULL` |
| 8 | That the audit row has not been updated or deleted since insertion | L1 (`REVOKE UPDATE, DELETE`), L2 (no policy exists), L3 (`42501` trigger) | high against every role except `app_migrator` |
| 9 | That an audit row cannot exist without an actor | `ck_audit_actor_attribution` + trigger guards | high — an anonymous mutation is not representable |

### 8.2 What it does not record, and cannot prove

| # | Not recorded / not provable | Why | Consequence |
|---|---|---|---|
| 1 | **Reads.** No `SELECT` is audited | no read trigger exists; auditing reads was explicitly withdrawn in C11 §8 | "who looked at this client's passport" is unanswerable. Any design claim of per-query attribution is false. |
| 2 | **Field-level change intent** | the trail stores whole-row images; the diff exists but nobody computed it | "changed the amount from 100 to 200" requires diffing `old_values`/`new_values`; the trail does not say *why* or *by which endpoint* |
| 3 | **Client IP address / user agent** | a trigger cannot observe the network peer; the columns are `NULL` for trigger-written rows | a value in `ip_address` is application testimony (forgeable by whoever writes the row), not database evidence. Do not rely on it in an investigation. |
| 4 | **Entitlement** — that the actor was *allowed* to act | RLS validates the tenant *claim*, not membership (B09 §11.1, C04 §15 R1) | the trail proves who acted, never that they had the right to |
| 5 | **Correctness or approval** of the change | the trigger records that a mutation happened, not whether it was right | an approved and an unapproved change look identical; approval evidence lives in `app.financial_intents.approved_by` and the workflow tables |
| 6 | **That a `SERVICE`/`WORKER` row acted on behalf of a specific user** | by design (§5.2 step 3) system rows carry `actor_user_id = NULL` | a worker acting for user X is recorded as the worker. If user-traceability is required, the transaction must be bound as `USER` — a design decision, with the trade-off stated |
| 7 | **That an audit row was produced by the trigger at all** | `app_runtime` holds `INSERT` on the table (§4.5), so a hand-written row is indistinguishable from a trigger-written one | a compromised runtime role can *add* rows (including false ones). It cannot remove or alter existing rows (L1/L2/L3). Tamper-**evidence** is complete; tamper-**proof against insertion** is not, and is not claimed. |
| 8 | **Changes made through `app_migrator`** | it holds `BYPASSRLS` + DDL; a migration backfill fires triggers (so row changes are audited) but `ALTER TABLE`, `TRUNCATE` and trigger disabling are not | DDL and bulk load are invisible to this trail; no DDL event trigger and no `pgaudit` exists (C11 §3 R2) |
| 9 | **`TRUNCATE` of a partition directly** | row triggers do not fire on `TRUNCATE`; the parent's `BEFORE TRUNCATE` trigger does not fire for a direct partition truncate | covered only by L1 (no `TRUNCATE` grant outside `app_migrator`) — a privilege guarantee, not a logical one |
| 10 | **Global event ordering** | `recorded_at` is the statement clock, not a commit sequence; two transactions committing in order A→B can carry `recorded_at` B<A | "which happened first" is provable only within one row's history, and only up to clock skew. There is no monotonic global sequence on the audit trail. |
| 11 | **Ledger posting attribution at leg level** | `posting_legs` has no actor column and is not audited (§5.5) | the human is provable at entry level (`posted_by`) only |
| 12 | **State that predates the trigger** | no backfill; the trigger records only changes after attachment | the audit trail's coverage starts at bootstrap. There is no historical evidence for rows written before it. |
| 13 | **That the audit table itself is unmodified** | no schema-change audit, no signature chain, no external WORM anchor | an actor with DDL can alter the table or its triggers. Detecting that requires an external control (log shipping, `pgaudit`, an append-only sink) which this package does not specify. |
| 14 | **Attempted mutations that rolled back** | the audit row is written in the same transaction as the change, so a `ROLLBACK` removes both | a rejected authorisation attempt, a constraint violation, a failed posting: none of these leave a trace. The trail records *committed* changes, not attempts — security monitoring of failures needs a different source. |

### 8.3 What remains unverified until executed

R1.5 is documentation. Every behavioural claim above is a specification. The following
must be executed and their transcripts attached before approval (C04 §14, C11 §7):

| # | Obligation | Reference | Status |
|---|---|---|---|
| V1 | Audit trigger fires on real `deal_id` / `document_id` keys (`UPDATE 1`, not `record new has no field id`) | C04 §14 T5 | **not executed** |
| V2 | Human mutation with no actor is rejected `42501`; `SERVICE` with no user writes `actor_user_id IS NULL` and `actor_service_id = session_user` | C04 §14 T6 | **not executed** |
| V3 | Audit `UPDATE`/`DELETE` denied at the **privilege** layer (`permission denied`), then at the trigger layer as `app_migrator` | C04 §14 T2; probe §9 P2 | **not executed** |
| V4 | Cross-tenant audit read returns 0 rows; direct partition read denied | C04 §14 T1; probe §9 P3 | **not executed** |
| V5 | Unbalanced entry rejected at `COMMIT` with `23514`; balanced entry accepted | probe §9 P1 | **not executed** |
| V6 | Mixed-currency entry rejected; cross-tenant leg rejected | probe §9 P1 | **not executed** |
| V7 | Entry with zero legs rejected at `COMMIT` | probe §9 P1 | **not executed** |
| V8 | Ledger `UPDATE`/`DELETE` denied at L1 and, as `app_migrator`, raised at L3 with `42501` | probe §9 P2 | **not executed** |
| V9 | A newly created partition, made by the §4.3 procedure, is policy-complete and grant-free | probe §9 P3 | **not executed** |
| V10 | Retention job is a no-op while `is_provisional = true` beyond the 36-month floor | C11 §6; §7.3 | **not executed** |

No claim in this document is supported by an execution transcript. The status of every
row above is `not executed`, and approval must be withheld until it is not.

---

## 9. Verification Probes

These are specifications of probes, not results. They exist so that §8.3 can be
discharged mechanically rather than by inspection.

**P1 — posting integrity (balance, currency, tenant, empty entry)**

```sql
-- Fixture: tenant A, user U, both bound.
BEGIN;
SELECT app.bind_session('11111111-1111-4111-8111-111111111111'::uuid,
                        'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'::uuid, 'USER');

INSERT INTO app.ledger_entries (tenant_id, entry_number, description, posted_by)
VALUES ('11111111-1111-4111-8111-111111111111'::uuid, 'PROBE-UNBAL', 'probe',
        'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'::uuid);

INSERT INTO app.posting_legs (ledger_entry_id, tenant_id, account_code, direction, amount)
SELECT ledger_entry_id, tenant_id, '51', 'DEBIT', 100.00
  FROM app.ledger_entries WHERE entry_number = 'PROBE-UNBAL';
COMMIT;
-- expected: ERROR 23514 at COMMIT — debits 100.00 <> credits 0.00

-- Same fixture with DEBIT 100 + CREDIT 100: COMMIT succeeds.
-- Same fixture with DEBIT 100 RUB + CREDIT 100 USD: ERROR 23514 (mixed currency).
-- Same fixture with the CREDIT leg carrying tenant B: ERROR 42501 (foreign legs).
-- Entry with no legs at all: ERROR 23514 (no posting legs).
```

**P2 — immutability at both layers**

```sql
-- as app_runtime
UPDATE app.ledger_entries SET description = 'x' WHERE entry_number = 'PROBE-UNBAL';
-- expected: ERROR 42501 permission denied for table ledger_entries   (L1, before L3)

DELETE FROM app.posting_legs WHERE ledger_entry_id = '…';
-- expected: ERROR 42501 permission denied for table posting_legs     (L1)

TRUNCATE app.ledger_entries;
-- expected: ERROR 42501 must be owner of table ledger_entries        (L1)

-- as app_migrator (owns the tables; L1 does not apply)
UPDATE app.ledger_entries SET description = 'x' WHERE entry_number = 'PROBE-UNBAL';
-- expected: ERROR 42501 … immutable (INV-038) …                       (L3)

TRUNCATE app.ledger_entries;
-- expected: ERROR 42501 … immutable (INV-038) …                       (L3, statement trigger)

UPDATE audit.audit_records SET actor_user_id = NULL WHERE true;
-- expected: ERROR 42501 … tamper-proof and immutable (INV-070)        (L3)
```

**P3 — audit isolation and partition completeness**

```sql
-- as app_runtime, bound to tenant A
SELECT count(*) FROM audit.audit_records WHERE tenant_id <> app.require_tenant_id();
-- expected: 0 rows visible (the WHERE clause cannot widen what RLS permits)

-- direct partition access must fail at L1
SELECT count(*) FROM audit.audit_records_y2026q4;
-- expected: ERROR 42501 permission denied for table audit_records_y2026q4

-- structural assertion over the parent and every partition
SELECT c.relname,
       c.relrowsecurity      AS rls,
       c.relforcerowsecurity AS forced,
       count(*) FILTER (WHERE p.permissive = 'PERMISSIVE')  AS permissive_policies,
       count(*) FILTER (WHERE p.permissive = 'RESTRICTIVE') AS restrictive_policies
  FROM pg_class c
  JOIN pg_namespace n ON n.oid = c.relnamespace
  LEFT JOIN pg_policies p
         ON p.schemaname = 'audit' AND p.tablename = c.relname
 WHERE n.nspname = 'audit'
   AND c.relkind = 'r'
 GROUP BY 1, 2, 3
 ORDER BY 1;
-- expected: every audit relation — parent and each partition — shows
--           rls = true, forced = true, permissive_policies >= 1, restrictive_policies >= 1
```

**P4 — mixin conformance**

```sql
-- Every aggregate root that §6.2 marks with `d` must have deleted_at; every one marked
-- with `v` must have version. A violation is a §6.2/C03 drift, not a runtime error.
WITH expected (tbl_schema, tbl_name, expect_deleted_at, expect_version) AS (
    VALUES
        ('public', 'users',                   true,  true),
        ('app',    'organizations',           true,  true),
        ('public', 'tenants',                 true,  true),
        ('app',    'clients',                 true,  true),
        ('app',    'counterparties',          true,  true),
        ('app',    'relationships',           true,  true),
        ('app',    'properties',              true,  true),
        ('app',    'deals',                   true,  true),
        ('app',    'documents',               true,  true),
        ('app',    'extracted_data_records',  true,  true),
        ('app',    'financial_intents',       true,  true),
        ('app',    'ledger_entries',          false, false),
        ('app',    'tax_regimes',             true,  true),
        ('app',    'compliance_check_results', false, true),
        ('app',    'risk_scores',             false, true),
        ('app',    'process_definitions',     true,  true),
        ('app',    'workflow_templates',      true,  true),
        ('app',    'automation_rules',        true,  true),
        ('app',    'ai_agents',               true,  true),
        ('app',    'ai_policies',             true,  true),
        ('app',    'knowledge_articles',      true,  true),
        ('app',    'metrics',                 false, true),
        ('app',    'notifications',           false, true),
        ('app',    'tasks',                   true,  true),
        ('app',    'integration_adapters',    true,  true),
        ('app',    'feature_flags',           true,  true),
        ('audit',  'audit_records',           false, false)
)
SELECT e.tbl_schema, e.tbl_name,
       e.expect_deleted_at, e.expect_version,
       EXISTS (SELECT 1 FROM information_schema.columns c
                WHERE c.table_schema = e.tbl_schema
                  AND c.table_name   = e.tbl_name
                  AND c.column_name  = 'deleted_at') AS has_deleted_at,
       EXISTS (SELECT 1 FROM information_schema.columns c
                WHERE c.table_schema = e.tbl_schema
                  AND c.table_name   = e.tbl_name
                  AND c.column_name  = 'version')    AS has_version
  FROM expected e
 WHERE (e.expect_deleted_at
        AND NOT EXISTS (SELECT 1 FROM information_schema.columns c
                         WHERE c.table_schema = e.tbl_schema
                           AND c.table_name = e.tbl_name
                           AND c.column_name = 'deleted_at'))
    OR (e.expect_version
        AND NOT EXISTS (SELECT 1 FROM information_schema.columns c
                         WHERE c.table_schema = e.tbl_schema
                           AND c.table_name = e.tbl_name
                           AND c.column_name = 'version'));
-- expected: 0 rows
```

---

## 10. Deltas Recorded, Not Resolved Here

Each row is a place where this document's required shape differs from another artifact.
They are listed so a reviewer checks them mechanically instead of discovering them at
implementation time. None of them is a silent override: C04, C10 and C11 remain the
authority for the objects they own.

| # | Delta | Authority for the change | Resolution |
|---|---|---|---|
| D1 | `uq_ledger_entries_tenant_number UNIQUE (tenant_id, entry_number)` — C03 A-12 says global `UNIQUE`, C10 S7.25 has no constraint at all | this document (§3.1); a global number is wrong for a multi-tenant ledger | amend C03 A-12 and C10 S7.25 |
| D2 | A-14, A-15, A-22, A-23 must carry `version INT NOT NULL DEFAULT 1` | PC-PI-03; §6.2 | C03 and C10 S7.28–S7.31 |
| D3 | `audit.audit_records` gains `actor_type`, `actor_service_id`, `ck_audit_actor_attribution` (stricter than C04 §7.1: `SERVICE`/`WORKER` ⇒ `actor_user_id IS NULL`), `ck_audit_action_type`, `ck_audit_payload_shape` | PC-TS-05; §4.1; C04 §14 T6 passes under the stricter form | C04 §7.1's `CHECK` should adopt the stricter predicate; C10 S8.1 needs the columns and constraints |
| D4 | `app.fn_audit_entity_changes` is `SECURITY INVOKER`; C10 S4.8 declares `SECURITY DEFINER` | C04 §9.2 and C11 §3.5 ("the audit trigger writes as the invoker under the invoker's tenant context"); a definer function would bypass the `audit_append_allow` `WITH CHECK` and make C04 §7's insert policy unenforceable | amend C10 S4.8's attribute and its trailing paragraph |
| D5 | `app.fn_verify_ledger_balance` additionally checks currency coherence and leg/entry tenant equality; C10 S4.6 checks amount only | this document (§3.4) | amend C10 S4.6 |
| D6 | Audit policy **names** differ: C04 §7 uses `audit_tenant_read`/`audit_tenant_insert`/`audit_platform_read`/`audit_hard_tenant`; C10 §17.5 generates `audit_read_allow`/`audit_append_allow`/`tenant_isolation_hard` | naming only; the permissive+restrictive pair is identical in both | pick C10's generated names (they are what exists after bootstrap) and align C04 §7 |
| D7 | `public.users` / `public.tenants` are not in the audit attachment set | pre-R1 set inherited; §5.5 | **open design question**, not a defect fix: membership and tenant-lifecycle changes are security events that should probably be audited |
| D8 | `REVOKE ALL ON audit.retention_policy FROM app_runtime, app_readonly_rep, platform_auditor` | C11 §6 ("granted to nobody at runtime") vs C10 §18's schema-wide `GRANT … ON ALL TABLES IN SCHEMA audit` | C10 §18 |
| D9 | C04 §7.3 assumes no default privileges exist for `audit`; C10 §18 defines them | §4.3 above — this one is factual, not stylistic | amend C04 §7.3 to require the per-partition procedure |

---

## 11. Boundaries

This artifact does **not**:

* define the session-context contract or any RLS policy (C04 §3, §7);
* define the retention parameter table or the archival legal reasoning (C11 §6, C14 L-006);
* define the chart of accounts, posting rules, or which intents produce which entries
  (a B-series domain concern);
* define indexes for `app` beyond the three required by the balance check (C06);
* specify de-identification/tombstoning for erasure requests (C11 §4.3 — described there,
  implemented nowhere);
* claim that any of it runs. No database was created, no DDL applied, no test executed.

---

## R1 Changes

**Resolved findings:** PC-TS-02, PC-TS-05, PC-TS-06, PC-TS-07, PC-TS-10, PC-PI-03,
PC-PI-04. (PC-PI-07 resolved as a side effect: `posting_legs` DDL and comment now agree on
`ON DELETE RESTRICT`.)

| Finding | Resolution in this document |
|---|---|
| **PC-TS-02** (Critical) | `audit.audit_records` RLS referenced to C04 §7 (do not re-specify); `app_runtime` reduced to `SELECT, INSERT` and `UPDATE`/`DELETE`/`TRUNCATE` revoked (§4.5); the partition grant hole created by C10's default privileges closed by a mandatory per-partition procedure (§4.3, probe P3) |
| **PC-TS-05** (High) | `actor_type` / `actor_service_id` added with `ck_audit_actor_attribution`; the trigger resolves the actor through `app.require_user_id()` / `session_user` and **raises `42501`** when neither an actor type nor a user is bound (§4.1, §5.2 step 3) |
| **PC-TS-06** (High) | PK column passed as `TG_ARGV[0]` and extracted with `to_jsonb(OLD/NEW) ->> TG_ARGV[0]`; no `OLD.id`/`NEW.id` anywhere; missing or non-UUID argument raises `22023` naming the table (§5.1, §5.2, §5.4) |
| **PC-TS-07** (Medium) | Two independent layers: `REVOKE UPDATE, DELETE, TRUNCATE` on ledger tables and audit from `app_runtime` (§3.5, §4.5) **and** row triggers; `BEFORE TRUNCATE` statement triggers added because row triggers never fire on `TRUNCATE` (§3.3, §4.4); four-layer model and its residual stated (§2) |
| **PC-TS-10** (Medium) | 5-year statement removed. Retention is `audit.retention_policy.retention_months` (C11 §6), seeded 60 months as a **neutral technical default**, `is_provisional = true`, explicitly pending L-006; no statutory period is asserted for audit or ledger (§7) |
| **PC-PI-03** (Medium) | A-14, A-15, A-22, A-23 declared mutable and required to carry `version`; §6.2 makes C03 §23's claim checkable (D2, probe P4) |
| **PC-PI-04** (Medium) | Aggregate-by-aggregate matrix: `deleted_at` on 21/27, absent on exactly A-12, A-14, A-15, A-22, A-23, A-27; the rule that a universal mixin must not be applied to immutable aggregates, because soft delete is an `UPDATE` the immutability trigger rejects (§6) |
