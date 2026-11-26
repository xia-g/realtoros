# C04 — Tenancy and Row-Level Security (RLS) Architecture

**Package:** P0.6-C — Database Architecture  
**Artifact:** C04  
**Package ID:** `pkg-database-002`  
**Phase:** P0.6-C  
**Status:** PROPOSED — R1 REMEDIATED, AWAITING INDEPENDENT RE-REVIEW (not approved)  
**Baseline:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Engine:** PostgreSQL 17.x  
**R1 Remediation:** 2026-11-22 — see R1_REMEDIATION_REPORT.md

---

## 1. Status, Scope and Evidence Statement

This revision replaces the tenancy enforcement design after independent review
(`independent_review/P0_6_C_TENANCY_AND_SECURITY_REVIEW.md`, findings PC-TS-01 … PC-TS-10).

**Verification statement (binding):** no statement in this document has been
execution-verified in R1. No PostgreSQL instance was contacted, no DDL was applied,
no scenario was run. Every SQL block below is a *specification* that a reviewer may
paste into a PostgreSQL 17 session to observe the stated behaviour; the required
execution evidence is enumerated in §13, §14 and §15 and must be produced at the
implementation gate before Package C can be approved or Package D started.

**What this document owns:** tenant isolation at the database kernel (roles, grants,
RLS policies, session context, fail-closed behaviour, publisher path, audit
attribution). Domain ownership rules are owned by B09; table shapes by C03/C05/C09;
privilege *effects* on immutability by C09.

### 1.1 Root cause of the R1 rejection, in one paragraph

The previous design created exactly one policy per table, declared `AS RESTRICTIVE`,
for `app_runtime` only. PostgreSQL combines policies as follows: **permissive**
policies are OR-ed to form the grant, **restrictive** policies are AND-ed to narrow
that grant. With zero permissive policies the grant is *false for every row and every
command*, so `app_runtime` read 0 rows from every table and could not insert at all —
while the same document asserted that inserts succeeded. The mechanism at the centre
of the architecture was non-functional, and the audit and outbox schemas had no RLS
at all. §4 states the corrected semantics explicitly; §6–§8 give the corrected DDL.

---

## 2. Tenancy Model

REALTOROS uses **single database, shared schema, kernel-enforced row-level security**.
No business table carries a nullable `tenant_id`.

| Tenant type | Name | Points at | Membership semantics |
|---|---|---|---|
| `AGENCY` | Agency tenant | exactly one `app.organizations` row | many users via `app.memberships` |
| `INDEPENDENT_REALTOR` | Personal tenant | exactly one `public.users` row (the solo realtor) | that user only, plus explicit sharing |
| `PLATFORM` | Platform tenant | platform administration | platform roles only, every action audited |

Independent realtors are first-class (F-MED-01, RP-002): a solo realtor gets a
personal tenant with the same RLS guarantees as an agency tenant. Personal and
organisational data are never commingled because they never share a `tenant_id`.

### 2.1 Tenant identity integrity (resolves PC-TS-09)

The 1:1 claims above were previously enforced by convention only. They become schema
constraints. `public.tenants` must therefore expose `organization_id` and
`owner_user_id` (both nullable, populated according to type); if the current C03 shape
does not, the columns are added in the same migration as this constraint.

```sql
ALTER TABLE public.tenants
    ADD CONSTRAINT ck_tenants_tenant_type
        CHECK (tenant_type IN ('AGENCY', 'INDEPENDENT_REALTOR', 'PLATFORM'));

ALTER TABLE public.tenants
    ADD CONSTRAINT ck_tenants_owner_shape
        CHECK (
            (tenant_type = 'AGENCY'
                AND organization_id IS NOT NULL
                AND owner_user_id IS NULL)
         OR (tenant_type = 'INDEPENDENT_REALTOR'
                AND owner_user_id IS NOT NULL
                AND organization_id IS NULL)
         OR (tenant_type = 'PLATFORM'
                AND organization_id IS NULL
                AND owner_user_id IS NULL)
        );

-- One tenant per organisation.
CREATE UNIQUE INDEX ux_tenants_one_per_organization
    ON public.tenants (organization_id)
    WHERE tenant_type = 'AGENCY';

-- One personal tenant per human user.
CREATE UNIQUE INDEX ux_tenants_one_personal_per_user
    ON public.tenants (owner_user_id)
    WHERE tenant_type = 'INDEPENDENT_REALTOR';

-- Single platform tenant.
CREATE UNIQUE INDEX ux_tenants_single_platform
    ON public.tenants ((tenant_type))
    WHERE tenant_type = 'PLATFORM';
```

Enforcement outcome: a lowercase or unknown `tenant_type` fails with SQLSTATE
`23514 check_violation`; a second personal tenant for the same user, or a second
tenant for the same organisation, fails with `23505 unique_violation`; a conflated
tenant (agency type carrying an owner user) fails `23514`. Scenario 5 exercises all
three (§13.5).

**Deliberate non-goal:** RLS cannot prove that the caller is *entitled* to the tenant
it claims. That authorisation check remains an application-layer control (B09 §11.1,
A09 middleware) and is restated as a residual risk in §15 — it is not claimed as a
database guarantee.

---

## 3. Session Context Contract

### 3.1 Settings

All context is transaction-local. The third argument of `set_config` **must** be
`true`; a session-scoped value would survive `COMMIT` on a reused pooled socket.

| Setting | Value | Written by | Read by | If missing |
|---|---|---|---|---|
| `app.current_tenant_id` | tenant UUID as text | every transaction touching `app`, `audit`, `outbox` | every tenant policy, audit trigger | hard error `42501` (fail-closed, loud) |
| `app.current_user_id` | user UUID as text, or `''` for non-human actors | transactions with `actor_type = 'USER'`; optional otherwise | audit trigger | hard error `42501` when `actor_type = 'USER'` |
| `app.current_actor_type` | `USER` \| `SERVICE` \| `WORKER` | every transaction that can mutate an audited table | audit trigger, audit insert policy | treated as `USER`, which then requires a user id |

Names are unchanged from C01/C02/C11 so no naming drift is introduced.

### 3.2 Helper functions (fail-closed is loud)

Three helpers replace the previous inline `NULLIF(current_setting(...), '')::uuid`
expression. Policies call `app.require_tenant_id()`, so a query issued without context
**raises** instead of silently returning zero rows: a missing tenant context is an
application defect or an attack, and both must surface.

```sql
-- Definer role for context helpers: NOLOGIN, no object privileges, reachable only
-- through SECURITY DEFINER functions below.
-- Ordering note: run the role block in §5 first — it creates app_migrator and grants
-- membership of rls_context_owner. Alternatively execute this block as a superuser,
-- since ALTER ... OWNER TO requires one of those two things.
CREATE ROLE rls_context_owner NOLOGIN NOINHERIT;
REVOKE ALL ON SCHEMA app FROM rls_context_owner;

CREATE OR REPLACE FUNCTION app.try_tenant_id()
RETURNS uuid
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
    SELECT NULLIF(current_setting('app.current_tenant_id', true), '')::uuid;
$$;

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
    IF v_raw IS NULL OR btrim(v_raw) = '' THEN
        RAISE EXCEPTION USING
            ERRCODE = '42501',
            MESSAGE = 'app.current_tenant_id is not set for this transaction; tenant-scoped access is refused (fail-closed)',
            HINT    = 'BEGIN; SELECT app.bind_session(<tenant_id>, <user_id>, <actor_type>); ... COMMIT;';
    END IF;
    RETURN v_raw::uuid;
END;
$$;

CREATE OR REPLACE FUNCTION app.try_user_id()
RETURNS uuid
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
    SELECT NULLIF(current_setting('app.current_user_id', true), '')::uuid;
$$;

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
    IF v_raw IS NULL OR btrim(v_raw) = '' THEN
        RAISE EXCEPTION USING
            ERRCODE = '42501',
            MESSAGE = 'app.current_user_id is not set for this transaction; human attribution is required (fail-closed)',
            HINT    = 'Bind the actor with app.bind_session() or set app.current_actor_type to SERVICE/WORKER.';
    END IF;
    RETURN v_raw::uuid;
END;
$$;

ALTER FUNCTION app.try_tenant_id()     OWNER TO rls_context_owner;
ALTER FUNCTION app.require_tenant_id() OWNER TO rls_context_owner;
ALTER FUNCTION app.try_user_id()       OWNER TO rls_context_owner;
ALTER FUNCTION app.require_user_id()   OWNER TO rls_context_owner;

REVOKE ALL ON FUNCTION app.try_tenant_id()     FROM PUBLIC;
REVOKE ALL ON FUNCTION app.require_tenant_id() FROM PUBLIC;
REVOKE ALL ON FUNCTION app.try_user_id()       FROM PUBLIC;
REVOKE ALL ON FUNCTION app.require_user_id()   FROM PUBLIC;

GRANT EXECUTE ON FUNCTION app.try_tenant_id()     TO app_runtime, app_readonly_rep;
GRANT EXECUTE ON FUNCTION app.require_tenant_id() TO app_runtime, app_readonly_rep;
GRANT EXECUTE ON FUNCTION app.try_user_id()       TO app_runtime;
GRANT EXECUTE ON FUNCTION app.require_user_id()   TO app_runtime;
```

**Why `SECURITY DEFINER` here is safe:** the bodies read a transaction-local GUC and
nothing else. `rls_context_owner` holds no schema or table privileges, so even a
successful search-path or SQL-injection attack inside these functions can reach no
data. `SET search_path = pg_catalog, pg_temp` pins name resolution.

**Why `STABLE`:** each helper is evaluated once per statement, not once per row, so the
`tenant_id` index remains usable. `app.require_tenant_id()` is *not* volatile, so the
planner treats `tenant_id = app.require_tenant_id()` as a stable expression.

**SQLSTATE choice:** both the guard (`42501`) and an RLS `WITH CHECK` failure
(`42501`) surface as `insufficient_privilege`, so middleware has one branch for
"tenant context missing or not permitted". The `MESSAGE` distinguishes the causes
(§13 asserts on both SQLSTATE and message substring). A custom SQLSTATE was rejected:
drivers, ORMs and PgBouncer log pipelines treat unknown codes inconsistently.

### 3.3 Mandatory prologue: `app.bind_session`

Callers must not set the three GUCs independently — a partially-bound session is the
defect class behind PC-TS-05.

```sql
CREATE OR REPLACE FUNCTION app.bind_session(
    p_tenant_id  uuid,
    p_user_id    uuid,
    p_actor_type text DEFAULT 'USER'
)
RETURNS void
LANGUAGE plpgsql
SECURITY INVOKER          -- deliberately NOT definer: validates and sets GUCs only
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

    PERFORM set_config('app.current_tenant_id', p_tenant_id::text, true);
    PERFORM set_config('app.current_user_id', COALESCE(p_user_id::text, ''), true);
    PERFORM set_config('app.current_actor_type', p_actor_type, true);
END;
$$;

GRANT EXECUTE ON FUNCTION app.bind_session(uuid, uuid, text) TO app_runtime;
```

`set_config(..., true)` inside a function is transaction-local, not function-local —
the value survives the function call and clears at `COMMIT`/`ROLLBACK`. This is the
property the whole multi-tenant guarantee rests on, and it is asserted in §13.6.

---

## 4. Execution Semantics (normative)

This section is the correction for PC-TS-01. It is normative: any future policy in
this package must be describable in these terms.

### 4.1 How PostgreSQL combines policies

For one table, one command (`SELECT`, `INSERT`, `UPDATE` or `DELETE`) and one role,
PostgreSQL computes:

```
row_is_visible  =  ( OR over all PERMISSIVE policies with USING )          -- grant
                   AND                                                      -- narrow
                   ( AND over all RESTRICTIVE policies with USING )

new_row_allowed =  ( OR over all PERMISSIVE policies with WITH CHECK )
                   AND ( AND over all RESTRICTIVE policies with WITH CHECK )
```

Consequences, all of which the old design violated:

1. **Restrictive policies can only remove access.** They never grant anything.
2. **If no permissive policy matches (table, command, role), the default is deny-all
   rows.** This is the exact failure mode of the old `AS RESTRICTIVE`-only policy:
   the OR over an empty set is `false`, so the AND is `false` for every row.
3. `FOR ALL` creates one policy covering all four commands, so a broken `FOR ALL`
   policy disables reads, writes and deletes simultaneously.
4. `SELECT` and `DELETE` use only `USING`; `INSERT` uses only `WITH CHECK`;
   `UPDATE` uses `USING` to choose rows and `WITH CHECK` to accept the new version.
5. `FORCE ROW LEVEL SECURITY` makes policies apply to the table owner too. It does
   **not** apply to superusers and does not apply to roles with `BYPASSRLS`.

### 4.2 Why the previous design denied everything

| Operation as `app_runtime`, old design | Result | Mechanism |
|---|---|---|
| `SELECT * FROM app.deals` | 0 rows, no error | permissive set empty ⇒ grant `false` |
| `INSERT INTO app.deals ...` | ERROR `42501` "new row violates row-level security policy" | no permissive `WITH CHECK` |
| `UPDATE app.deals ...` | `UPDATE 0` | `USING` false for every row |
| `DELETE FROM app.deals ...` | `DELETE 0` | `USING` false for every row |

The old §5 scenarios 1, 2 and 5 asserted the opposite outcome. They could not have
been executed, which is why the review required execution evidence before approval.

### 4.3 How the corrected design grants access

Per tenant-scoped table, two policies, both `TO app_runtime, app_readonly_rep`:

* `tenant_isolation_allow` — `AS PERMISSIVE FOR ALL`, `USING`/`WITH CHECK`
  `tenant_id = app.require_tenant_id()` → **the grant**.
* `tenant_isolation_hard` — `AS RESTRICTIVE FOR ALL`, `USING`/`WITH CHECK`
  `tenant_id IS NOT NULL` → **the narrowing**, and a second line of defence against a
  NULL `tenant_id` ever appearing through a bug or a future migration.

Net effect for a bound session: `row_is_visible = (tenant_id = context) AND
(tenant_id IS NOT NULL)` — i.e. exactly the tenant's own rows. For an unbound session
the policy expression itself raises `42501` before returning any row, so the
"missing context" case is an error, not an empty result (§13.4).

The restrictive policy is intentionally *not* where tenancy is decided. Tenancy is
decided by the permissive policy; the restrictive one only hardens the invariant that
was already chosen. This inverts the old design's mistake without losing its intent.

### 4.4 Limits that are stated, not hidden

| Limit | Consequence | Where handled |
|---|---|---|
| `TRUNCATE` is **not** subject to RLS | row policies provide zero protection; only privilege revocation does | §10 (`TRUNCATE` never granted to `app_runtime`) |
| Foreign-key checks run as the constraint owner and bypass RLS | a child row could reference a parent row in another tenant | C05 composite `(tenant_id, <pk>)` FKs |
| `public.users` / `public.tenants` are global by design (B09 §3, §4.1) | no RLS; platform-level visibility is an application control | §15 residual risk |
| Superusers and `BYPASSRLS` roles ignore every policy | `app_migrator` is the only such role | §5, §10 |
| RLS cannot validate entitlement to the claimed tenant | a compromised app process can bind any tenant id | §15 residual risk (A09 middleware) |

---

## 5. Roles

```sql
-- Connection roles (passwords injected by the secret manager, never in migrations)
CREATE ROLE app_runtime
    LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS NOREPLICATION;
CREATE ROLE app_readonly_rep
    LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS NOREPLICATION;
CREATE ROLE outbox_publisher
    LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS NOREPLICATION;
CREATE ROLE platform_auditor
    LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS NOREPLICATION;

-- CI/CD only. BYPASSRLS is required for schema-wide migrations; this role must never
-- be reachable from a runtime network path.
CREATE ROLE app_migrator
    LOGIN NOSUPERUSER CREATEDB CREATEROLE NOINHERIT BYPASSRLS NOREPLICATION;

-- Non-login definer role for the outbox publisher functions (§8.2).
-- `rls_context_owner` is declared in §3.2.
CREATE ROLE outbox_definer NOLOGIN NOINHERIT;

-- Ownership transfer requires membership; NOINHERIT on app_migrator means this
-- membership allows ALTER ... OWNER TO without inheriting the definer's privileges.
GRANT outbox_definer    TO app_migrator;
GRANT rls_context_owner TO app_migrator;

REVOKE CONNECT ON DATABASE realtoros FROM PUBLIC;
GRANT  CONNECT ON DATABASE realtoros
    TO app_runtime, app_readonly_rep, outbox_publisher, platform_auditor, app_migrator;
```

> Apply order: create these roles first, then the context helpers (§3.2), then the
> outbox definer objects (§8.2). Ownership transfer (`ALTER FUNCTION ... OWNER TO`) in
> those sections requires superuser or membership of the target role — the two `GRANT`
> statements above provide the membership for `app_migrator`, and `NOINHERIT` means the
> membership does not leak the definer's privileges into migrations.

Role attributes and their security purpose:

| Role | Attributes | Purpose | Explicitly cannot |
|---|---|---|---|
| `app_runtime` | NOSUPERUSER, NOBYPASSRLS, NOCREATEDB, NOCREATEROLE, NOINHERIT, LOGIN | FastAPI/asyncpg pool | DDL, `BYPASSRLS`, `DELETE` on business/ledger/audit/outbox rows, `TRUNCATE`, audit `UPDATE`, outbox `UPDATE`, `EXECUTE` of publisher functions |
| `app_readonly_rep` | same minus DML | BI / read replica reads, tenant-scoped | any write, any `BYPASSRLS` |
| `outbox_publisher` | same attributes | background dispatcher | any direct table privilege; can only call `outbox.claim_batch` / `outbox.mark_published` |
| `platform_auditor` | same attributes | compliance read of the audit trail across tenants (B09 §10) | write anything; read anything except `audit.audit_records` |
| `app_migrator` | CREATEDB, CREATEROLE, **BYPASSRLS**, LOGIN | Alembic/schema migration, CI only | must never hold runtime credentials; must never be granted to another role |
| `outbox_definer` | NOLOGIN, NOINHERIT | owner of the publisher functions; carries the only cross-tenant outbox policy | cannot be authenticated; no session can `SET ROLE` to it except `app_migrator` |
| `rls_context_owner` | NOLOGIN, NOINHERIT | owner of the four context helpers | no object privileges at all |

`NOINHERIT` on every login role is deliberate: object access comes from direct
grants, never from role membership, so a future `GRANT some_role TO app_runtime`
cannot silently widen the runtime blast radius.

**`audit_logger` is retired.** The previous package defined an `audit_logger` role with
`INSERT` on `audit`. It is unnecessary and unsafe: the audit rows are written by a
trigger executing as the *invoker* under the invoker's tenant context, so a separate
role would either need cross-tenant `INSERT` or would have no tenant context at all.
If the role exists in a deployed cluster, `REVOKE ALL` its grants and set `NOLOGIN`.

---

## 6. RLS — `app` Business Tables

### 6.1 Canonical pair for one table

```sql
ALTER TABLE app.deals ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.deals FORCE  ROW LEVEL SECURITY;

DROP POLICY IF EXISTS tenant_isolation_allow ON app.deals;
CREATE POLICY tenant_isolation_allow ON app.deals
    AS PERMISSIVE
    FOR ALL
    TO app_runtime, app_readonly_rep
    USING       (tenant_id = app.require_tenant_id())
    WITH CHECK  (tenant_id = app.require_tenant_id());

DROP POLICY IF EXISTS tenant_isolation_hard ON app.deals;
CREATE POLICY tenant_isolation_hard ON app.deals
    AS RESTRICTIVE
    FOR ALL
    TO app_runtime, app_readonly_rep
    USING       (tenant_id IS NOT NULL)
    WITH CHECK  (tenant_id IS NOT NULL);
```

Two policies, as mandated: one permissive (grant) and one restrictive (narrowing).
The roles clause carries `app_readonly_rep` because a read-only role with no matching
permissive policy reads nothing — the exact defect the review found in the previous
`app_readonly_rep` definition. The policy *shape* is unchanged; only the roles clause
is widened, and the service layer still refuses writes by privilege (§10).

### 6.2 Applying the pair to every table in `app`

Idempotent, safe to re-run, driven by catalogue introspection rather than a hard-coded
list. `NOT c.relispartition` is intentionally omitted: policies on a partitioned parent
are **not** applied when a partition is queried directly, so partitions carry the pair
too.

```sql
DO $$
DECLARE
    r record;
    v_policy_sql text;
BEGIN
    FOR r IN
        SELECT n.nspname AS schema_name, c.relname AS table_name
        FROM pg_class c
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'app'
          AND c.relkind IN ('r', 'p')
          AND EXISTS (
                SELECT 1 FROM pg_attribute a
                WHERE a.attrelid = c.oid
                  AND a.attname  = 'tenant_id'
                  AND a.attnum   > 0
                  AND NOT a.attisdropped
              )
        ORDER BY c.relname
    LOOP
        EXECUTE format('ALTER TABLE %I.%I ENABLE ROW LEVEL SECURITY',
                       r.schema_name, r.table_name);
        EXECUTE format('ALTER TABLE %I.%I FORCE ROW LEVEL SECURITY',
                       r.schema_name, r.table_name);

        EXECUTE format('DROP POLICY IF EXISTS tenant_isolation_allow ON %I.%I',
                       r.schema_name, r.table_name);
        EXECUTE format(
            'CREATE POLICY tenant_isolation_allow ON %I.%I '
            'AS PERMISSIVE FOR ALL TO app_runtime, app_readonly_rep '
            'USING (tenant_id = app.require_tenant_id()) '
            'WITH CHECK (tenant_id = app.require_tenant_id())',
            r.schema_name, r.table_name);

        EXECUTE format('DROP POLICY IF EXISTS tenant_isolation_hard ON %I.%I',
                       r.schema_name, r.table_name);
        EXECUTE format(
            'CREATE POLICY tenant_isolation_hard ON %I.%I '
            'AS RESTRICTIVE FOR ALL TO app_runtime, app_readonly_rep '
            'USING (tenant_id IS NOT NULL) '
            'WITH CHECK (tenant_id IS NOT NULL)',
            r.schema_name, r.table_name);
    END LOOP;
END
$$;
```

The quote-escaping defect that corrupted the previous C10 bootstrap loop (a mangled
`''` literal inside `format()`) cannot recur here: the generated expressions contain no
string literals requiring escapes.

### 6.3 Conformance gate (CI, resolves the "no evidence" objection)

Run after every migration; all three predicates must be `true` for every row.

```sql
SELECT c.oid::regclass                                    AS table_name,
       c.relrowsecurity                                   AS rls_enabled,
       c.relforcerowsecurity                              AS rls_forced,
       (SELECT count(*) FROM pg_policies p
         WHERE p.schemaname = 'app'
           AND p.tablename  = c.relname
           AND p.permissive = 'PERMISSIVE')               AS permissive_policies,
       (SELECT count(*) FROM pg_policies p
         WHERE p.schemaname = 'app'
           AND p.tablename  = c.relname
           AND p.permissive = 'RESTRICTIVE')              AS restrictive_policies
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname  = 'app'
  AND c.relkind IN ('r', 'p')
ORDER BY 1;
```

Assertion: `rls_enabled AND rls_forced AND permissive_policies >= 1
AND restrictive_policies >= 1`. A table added without the pair fails the build — this
is the control that makes PC-TS-01 non-recurring rather than a one-off fix.

---

## 7. RLS — `audit.audit_records`

### 7.1 Shape corrections (PC-TS-05)

`actor_user_id` was nullable with no service identity column, so a system job could not
be distinguished from an unattributed human action. `actor_type` and
`actor_service_id` are added, and a `CHECK` makes attribution mandatory.

```sql
ALTER TABLE audit.audit_records
    ADD COLUMN IF NOT EXISTS actor_type VARCHAR(16) NOT NULL DEFAULT 'USER',
    ADD COLUMN IF NOT EXISTS actor_service_id VARCHAR(64) NULL;

ALTER TABLE audit.audit_records
    ADD CONSTRAINT ck_audit_actor_type
        CHECK (actor_type IN ('USER', 'SERVICE', 'WORKER'));

ALTER TABLE audit.audit_records
    ADD CONSTRAINT ck_audit_actor_attribution
        -- Authoritative definition: C09 (which owns the audit table DDL).
        -- actor_type is a truthful discriminator: a human row has a user and no service
        -- identity; a system row the reverse; a row with neither is not representable.
        CHECK ( (actor_type = 'USER'
                    AND actor_user_id IS NOT NULL
                    AND actor_service_id IS NULL)
             OR (actor_type IN ('SERVICE', 'WORKER')
                    AND actor_user_id IS NULL
                    AND actor_service_id IS NOT NULL) );
```

`actor_user_id` stays nullable at the column level precisely so non-human actors can
be represented; the `CHECK` delivers the requirement "`actor_user_id` is NOT NULL for
mutation audit rows written on behalf of a human". Existing rows (there are none at
baseline; Package C has not been implemented) must be backfilled before the constraint
is validated.

### 7.2 Enable + FORCE + policies

`app_runtime` gets **no `UPDATE` and no `DELETE` policy at all**; the privilege layer
denies those operations before RLS is consulted. `SELECT` is tenant-scoped. `INSERT`
exists only because the audit trigger writes as the invoker.

```sql
ALTER TABLE audit.audit_records ENABLE ROW LEVEL SECURITY;
ALTER TABLE audit.audit_records FORCE  ROW LEVEL SECURITY;

-- Tenant-scoped read for the application.
DROP POLICY IF EXISTS audit_tenant_read ON audit.audit_records;
CREATE POLICY audit_tenant_read ON audit.audit_records
    AS PERMISSIVE
    FOR SELECT
    TO app_runtime
    USING (tenant_id = app.require_tenant_id());

-- Insert path for the audit trigger. Runs as app_runtime under the same tenant context.
DROP POLICY IF EXISTS audit_tenant_insert ON audit.audit_records;
CREATE POLICY audit_tenant_insert ON audit.audit_records
    AS PERMISSIVE
    FOR INSERT
    TO app_runtime
    WITH CHECK (
        tenant_id = app.require_tenant_id()
        AND (actor_user_id IS NOT NULL OR actor_type IN ('SERVICE', 'WORKER'))
    );

-- Compliance read across tenants (B09 §10: the only sanctioned cross-tenant read).
DROP POLICY IF EXISTS audit_platform_read ON audit.audit_records;
CREATE POLICY audit_platform_read ON audit.audit_records
    AS PERMISSIVE
    FOR SELECT
    TO platform_auditor
    USING (true);

-- Narrowing applies to every audit consumer, including the platform auditor.
DROP POLICY IF EXISTS audit_hard_tenant ON audit.audit_records;
CREATE POLICY audit_hard_tenant ON audit.audit_records
    AS RESTRICTIVE
    FOR ALL
    TO app_runtime, platform_auditor
    USING       (tenant_id IS NOT NULL)
    WITH CHECK  (tenant_id IS NOT NULL);
```

**Justification for `USING (true)` for `platform_auditor`.** B09 §10 designates
platform/auditor cross-tenant audit access as the single sanctioned exception,
"recorded in the audit trail". The widening is bounded three ways: (a) the role has
`SELECT` and nothing else, so no row can be created, altered or destroyed; (b) the
strict `NOT NULL` restrictive policy still applies; (c) `platform_auditor` is a distinct
credential that the API gateway never holds, so a compromised request path cannot
obtain cross-tenant audit reads. This is a deliberate, reviewed exception — not a
blanket policy on a role the application can reach.

### 7.3 Partitioned-table caveat (important, and previously unstated)

`audit.audit_records` is `PARTITION BY RANGE (recorded_at)`. In PostgreSQL, policies
defined on a partitioned parent are applied to queries against the **parent**; a query
naming a partition directly uses that partition's own policies, of which there are
none. Two controls close this:

1. Direct privileges on partitions are never granted (§10) — a direct partition access
   fails with `42501` at the privilege layer.
2. New partitions inherit no grants, because no default privileges are configured for
   `audit`.

```sql
ALTER DEFAULT PRIVILEGES FOR ROLE app_migrator IN SCHEMA audit
    REVOKE ALL ON TABLES FROM PUBLIC;
ALTER DEFAULT PRIVILEGES FOR ROLE app_migrator IN SCHEMA outbox
    REVOKE ALL ON TABLES FROM PUBLIC;
```

### 7.4 Tamper-proofing, layered

The existing `audit.fn_prevent_audit_tampering` trigger stays as the second layer.
The first layer is now privilege-based: `app_runtime` holds no `UPDATE`/`DELETE`
privilege, so `UPDATE audit.audit_records ...` returns `42501 permission denied`
before the trigger would ever fire (verified spec: §14 T2). A trigger alone was the
PC-TS-07 defect; a trigger *plus* revoked privilege is defence in depth.

---

## 8. RLS — `outbox.outbox_events` and the Publisher Path

### 8.1 Tenant-scoped application access (PC-TS-03)

```sql
ALTER TABLE outbox.outbox_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE outbox.outbox_events FORCE  ROW LEVEL SECURITY;

DROP POLICY IF EXISTS outbox_tenant_allow ON outbox.outbox_events;
CREATE POLICY outbox_tenant_allow ON outbox.outbox_events
    AS PERMISSIVE
    FOR ALL
    TO app_runtime
    USING       (tenant_id = app.require_tenant_id())
    WITH CHECK  (tenant_id = app.require_tenant_id());

DROP POLICY IF EXISTS outbox_hard_tenant ON outbox.outbox_events;
CREATE POLICY outbox_hard_tenant ON outbox.outbox_events
    AS RESTRICTIVE
    FOR ALL
    TO app_runtime, outbox_definer
    USING       (tenant_id IS NOT NULL)
    WITH CHECK  (tenant_id IS NOT NULL);
```

`app_runtime` may `SELECT` and `INSERT` its own tenant's events — it must, because the
outbox row is written in the same transaction as the aggregate change. It holds no
`UPDATE`, `DELETE` or `TRUNCATE` (§10), so it cannot fake a publication, destroy event
history, or rewrite another tenant's payload.

The lease columns used by the claim function are defined once, in **C08 §2.1**
(`claimed_at`, `claimed_by`, `locked_until`, `attempts`, `next_attempt_at`). C08 is the
authoritative outbox schema; this document does not add columns to it. Without a lease a
worker crash leaves rows stuck in `PROCESSING` forever (PC-OS-04), which is why the
lease + `locked_until` predicate is mandatory.

```sql
-- Guard: the application may only create brand-new PENDING events.
CREATE OR REPLACE FUNCTION outbox.fn_enforce_new_event_shape()
RETURNS trigger
LANGUAGE plpgsql
SET search_path = pg_catalog, pg_temp
AS $$
BEGIN
    IF current_user <> 'outbox_definer' THEN
        NEW.status          := 'PENDING';
        NEW.attempts        := 0;
        NEW.claimed_at      := NULL;
        NEW.claimed_by      := NULL;
        NEW.locked_until    := NULL;
        NEW.published_at    := NULL;
        NEW.next_attempt_at := clock_timestamp();
        NEW.last_error      := NULL;
    END IF;
    RETURN NEW;
END;
$$;

CREATE OR REPLACE TRIGGER trg_outbox_enforce_new_event_shape
    BEFORE INSERT ON outbox.outbox_events
    FOR EACH ROW EXECUTE FUNCTION outbox.fn_enforce_new_event_shape();
```

### 8.2 The publisher problem (PC-TS-04)

The outbox must be read and updated **across tenants** by a background dispatcher,
while C15 §4.1 forbids application code from running under a superuser or `BYPASSRLS`
role, and `app_migrator` additionally holds DDL that a worker must never have. Both
naive options fail: a `USING (true)` policy on the table for the publisher role turns a
network-reachable credential into a blanket cross-tenant read/write capability, and
re-using `app_migrator` violates C15 §4.1.

**Chosen design — `SECURITY DEFINER` functions, table privileges withheld:**

```sql
-- The only role that can see across outbox tenants. NOLOGIN: no credential exists.
DROP POLICY IF EXISTS outbox_claim_definer ON outbox.outbox_events;
CREATE POLICY outbox_claim_definer ON outbox.outbox_events
    AS PERMISSIVE
    FOR ALL
    TO outbox_definer
    USING (true)
    WITH CHECK (true);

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
           SET status      = 'PROCESSING',
               claimed_at  = clock_timestamp(),
               claimed_by  = current_user,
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

CREATE OR REPLACE FUNCTION outbox.mark_published(
    p_event_id   uuid,
    p_occurred_at timestamptz,
    p_outcome    text,
    p_error      text DEFAULT NULL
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

ALTER FUNCTION outbox.claim_batch(int, int)                      OWNER TO outbox_definer;
ALTER FUNCTION outbox.mark_published(uuid, timestamptz, text, text) OWNER TO outbox_definer;

REVOKE ALL ON FUNCTION outbox.claim_batch(int, int) FROM PUBLIC;
REVOKE ALL ON FUNCTION outbox.mark_published(uuid, timestamptz, text, text) FROM PUBLIC;

GRANT EXECUTE ON FUNCTION outbox.claim_batch(int, int)
    TO outbox_publisher;
GRANT EXECUTE ON FUNCTION outbox.mark_published(uuid, timestamptz, text, text)
    TO outbox_publisher;
```

Privileges for the definer role itself — read-only across tenants plus a **column
list** on `UPDATE`, so even the definer cannot rewrite a payload:

```sql
GRANT USAGE ON SCHEMA outbox TO outbox_definer;
GRANT SELECT ON outbox.outbox_events TO outbox_definer;
GRANT UPDATE (status, attempts, claimed_at, claimed_by, locked_until,
              published_at, next_attempt_at, last_error)
    ON outbox.outbox_events TO outbox_definer;
```

`outbox_publisher` gets **no table privileges at all**:

```sql
GRANT USAGE ON SCHEMA outbox TO outbox_publisher;   -- name resolution only
```

### 8.3 Why this is better than a publisher table policy

| | Chosen: `SECURITY DEFINER` function | Alternative: `CREATE POLICY ... TO outbox_publisher USING (true)` |
|---|---|---|
| Credential blast radius | publisher can invoke two functions with fixed semantics | publisher can run arbitrary SQL over every tenant's payload |
| Column control | `UPDATE` limited to five lifecycle columns | row-level only; payloads rewritable |
| Row control | only `PENDING`/expired-lease rows are claimable | every row, including `PUBLISHED` history |
| Lease / crash recovery | explicit `locked_until` lease, no `DELETE` needed | pre-R1: none; needs an expired-lease sweep (C08 §7) |
| Reviewability | widening lives in one auditable function body | widening invisible to application code review |
| Cost | one extra indirection; `RETURNING` shape must be maintained | simplest possible DDL |
| Residual risk | a bug in the function body widens access | the policy *is* a permanent widening |

The alternative is documented here so the trade-off is on the record; it is rejected
because PC-TS-04's complaint was precisely that the only cross-tenant path was a
blanket, over-privileged one. Note that `USING (true)` still exists — but scoped to
`outbox_definer`, a role with no password and no `SET ROLE` grantee other than
`app_migrator`, and reachable only through two reviewed functions. That is a
qualitatively different exposure from a policy on a login role.

**Publisher transactions carry no tenant context.** `claim_batch` and `mark_published`
never call `app.require_tenant_id()`; they are the one sanctioned code path that runs
without a tenant. `outbox_publisher` must not be used for anything else, and must not
be granted `app.*` rights.

### 8.4 Dead-letter

`outbox.outbox_dead_letter` gets RLS enabled and forced with **no policy for any
runtime role**, i.e. default-deny for everyone except `app_migrator`:

```sql
ALTER TABLE outbox.outbox_dead_letter ENABLE ROW LEVEL SECURITY;
ALTER TABLE outbox.outbox_dead_letter FORCE  ROW LEVEL SECURITY;
```

Dead-letter state is also recorded in place via `mark_published(..., 'DEAD_LETTER')`,
which is the path the dispatcher uses. The separate table is for archival/triage by a
maintenance job under `app_migrator`; C08 must state which of the two is authoritative
(R1 note, tracked as a C08 correction in §16).

---

## 9. Audit Actor Attribution and Trigger Correctness (PC-TS-05, PC-TS-06)

### 9.1 The two defects

1. **No actor contract.** `app.current_user_id` was read by the trigger and set by
   nobody, and `actor_user_id` was nullable → every audit row would have had a NULL
   actor.
2. **Unfireable trigger.** The trigger used `OLD.id` / `NEW.id`, but the primary key
   convention (C02 §4) is `<singular_table>_id`. `app.deals` has `deal_id`, not `id`.
   The first `UPDATE`/`INSERT` on any audited table raised
   `record "new" has no field "id"`.

### 9.2 Corrected trigger

The key column name is passed as the trigger argument and extracted with `to_jsonb`,
so it works for any table shape — including the `id`-style mixin that C02 §4.1 shows
for illustration. C02 §4 (the convention) and C02 §4.1 (the mixin) contradict each
other; this trigger is deliberately agnostic to which one wins.

```sql
CREATE OR REPLACE FUNCTION app.fn_audit_entity_changes()
RETURNS trigger
LANGUAGE plpgsql
SECURITY INVOKER            -- must run as the writer, so RLS uses the writer's tenant
SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_tenant_id  uuid;
    v_actor_id   uuid;
    v_actor_type text;
    v_service_id text;
    v_entity_id  uuid;
BEGIN
    IF TG_NARGS < 1 OR TG_ARGV[0] IS NULL OR btrim(TG_ARGV[0]) = '' THEN
        RAISE EXCEPTION USING ERRCODE = '22023',
            MESSAGE = format(
                'audit trigger on app.%s requires the primary-key column name as TG_ARGV[0]',
                TG_TABLE_NAME);
    END IF;

    v_tenant_id  := app.require_tenant_id();
    v_actor_type := COALESCE(
                        NULLIF(current_setting('app.current_actor_type', true), ''),
                        'USER');

    IF v_actor_type NOT IN ('USER', 'SERVICE', 'WORKER') THEN
        RAISE EXCEPTION USING ERRCODE = '22023',
            MESSAGE = format('audit trigger on app.%s: invalid actor type %s',
                             TG_TABLE_NAME, v_actor_type);
    END IF;

    IF v_actor_type = 'USER' THEN
        v_actor_id := app.require_user_id();     -- hard error when unset
        v_service_id := NULL;
    ELSE
        v_actor_id := app.try_user_id();         -- may be NULL for system actors
        -- Service identity is the authenticated login role: a worker cannot claim to
        -- be a different service, because session_user is set by authentication.
        v_service_id := session_user;
    END IF;

    v_entity_id := CASE TG_OP
                       WHEN 'DELETE' THEN (to_jsonb(OLD) ->> TG_ARGV[0])::uuid
                       ELSE               (to_jsonb(NEW) ->> TG_ARGV[0])::uuid
                   END;

    IF v_entity_id IS NULL THEN
        RAISE EXCEPTION USING ERRCODE = '22023',
            MESSAGE = format('audit trigger on app.%s: TG_ARGV[0] (%s) is not a UUID column',
                             TG_TABLE_NAME, TG_ARGV[0]);
    END IF;

    IF TG_OP = 'DELETE' THEN
        IF OLD.tenant_id IS DISTINCT FROM v_tenant_id THEN
            RAISE EXCEPTION USING ERRCODE = '42501',
                MESSAGE = 'audit trigger: row tenant does not match transaction tenant';
        END IF;

        INSERT INTO audit.audit_records (
            tenant_id, actor_user_id, actor_type, actor_service_id, action_type,
            entity_type, entity_id, old_values)
        VALUES (
            v_tenant_id, v_actor_id, v_actor_type, v_service_id, 'DELETE',
            TG_TABLE_NAME, v_entity_id, to_jsonb(OLD));

        RETURN OLD;
    END IF;

    IF NEW.tenant_id IS DISTINCT FROM v_tenant_id THEN
        RAISE EXCEPTION USING ERRCODE = '42501',
            MESSAGE = 'tenant_id is immutable: a row cannot be created or moved outside the transaction tenant';
    END IF;

    IF TG_OP = 'UPDATE' THEN
        IF OLD.tenant_id IS DISTINCT FROM NEW.tenant_id THEN
            RAISE EXCEPTION USING ERRCODE = '42501',
                MESSAGE = 'tenant_id is immutable: cross-tenant row transfer is not permitted';
        END IF;

        INSERT INTO audit.audit_records (
            tenant_id, actor_user_id, actor_type, actor_service_id, action_type,
            entity_type, entity_id, old_values, new_values)
        VALUES (
            v_tenant_id, v_actor_id, v_actor_type, v_service_id, 'UPDATE',
            TG_TABLE_NAME, v_entity_id, to_jsonb(OLD), to_jsonb(NEW));

        RETURN NEW;
    END IF;

    INSERT INTO audit.audit_records (
        tenant_id, actor_user_id, actor_type, actor_service_id, action_type,
        entity_type, entity_id, new_values)
    VALUES (
        v_tenant_id, v_actor_id, v_actor_type, v_service_id, 'INSERT',
        TG_TABLE_NAME, v_entity_id, to_jsonb(NEW));

    RETURN NEW;
END;
$$;
```

Design points, each traceable to a finding:

* `TG_ARGV[0]` replaces `OLD.id` / `NEW.id` → PC-TS-06.
* `app.require_tenant_id()` / `app.require_user_id()` instead of silent `NULLIF` →
  PC-TS-05, PC-TS-04-style fail-closed consistency.
* `SECURITY INVOKER` is required for correctness, not just least privilege: the INSERT
  into `audit.audit_records` must be evaluated against **the writer's** tenant context.
  A `SECURITY DEFINER` trigger would insert as its owner (no policy ⇒ deny) or, worse,
  require a cross-tenant policy on the audit table.
* `AFTER` triggers, not `BEFORE`: the audit row must describe a change that actually
  passed constraints. A `BEFORE` trigger also cannot see the final row after later
  `BEFORE` triggers.
* `tenant_id` immutability is enforced here as well as by `WITH CHECK`, because a
  `NULL`-vs-`NULL` comparison in a policy would not catch every shape.

### 9.3 Attachment

Each audited table names its own primary-key column. Column names follow C02 §4;
confirm each against C03 before applying.

| Table | PK column (TG_ARGV[0]) |
|---|---|
| `app.deals` | `deal_id` |
| `app.organizations` | `organization_id` |
| `app.memberships` | `membership_id` |
| `app.financial_intents` | `financial_intent_id` |
| `app.documents` | `document_id` |

```sql
CREATE OR REPLACE TRIGGER trg_deals_audit
    AFTER INSERT OR UPDATE OR DELETE ON app.deals
    FOR EACH ROW EXECUTE FUNCTION app.fn_audit_entity_changes('deal_id');

CREATE OR REPLACE TRIGGER trg_organizations_audit
    AFTER INSERT OR UPDATE OR DELETE ON app.organizations
    FOR EACH ROW EXECUTE FUNCTION app.fn_audit_entity_changes('organization_id');

CREATE OR REPLACE TRIGGER trg_memberships_audit
    AFTER INSERT OR UPDATE OR DELETE ON app.memberships
    FOR EACH ROW EXECUTE FUNCTION app.fn_audit_entity_changes('membership_id');

CREATE OR REPLACE TRIGGER trg_financial_intents_audit
    AFTER INSERT OR UPDATE OR DELETE ON app.financial_intents
    FOR EACH ROW EXECUTE FUNCTION app.fn_audit_entity_changes('financial_intent_id');

CREATE OR REPLACE TRIGGER trg_documents_audit
    AFTER INSERT OR UPDATE OR DELETE ON app.documents
    FOR EACH ROW EXECUTE FUNCTION app.fn_audit_entity_changes('document_id');
```

Any new audited table must pass its PK column name; the trigger raises `22023` rather
than failing obscurely if it is omitted.

---

## 10. Role / Privilege Matrix

Grants are stated positively (what the role may do) and negatively (what it must never
be able to do). Each grant is justified in the third column; nothing is granted "for
convenience".

### 10.1 Matrix

| Object | `app_runtime` | `app_readonly_rep` | `outbox_publisher` | `platform_auditor` | `app_migrator` |
|---|---|---|---|---|---|
| `USAGE` on `public` | yes — `tenants`/`users` lookup | yes | no | no | ALL |
| `USAGE` on `app` | yes — all business DML | yes — reads | no | no | ALL |
| `USAGE` on `audit` | yes — own-tenant audit read | no | no | yes — audit reads | ALL |
| `USAGE` on `outbox` | yes — event insert | no | yes — function resolution only | no | ALL |
| `SELECT app.*` | yes (RLS-scoped) | yes (RLS-scoped) | no | no | yes (BYPASSRLS) |
| `INSERT app.*` | yes (RLS-scoped) | no | no | no | yes |
| `UPDATE app.*` | yes (RLS-scoped) | no | no | no | yes |
| `UPDATE app.ledger_entries`, `app.posting_legs` | **NO** — revoked | no | no | no | yes (DDL only) |
| `DELETE app.*` | **NO** — revoked | no | no | no | yes |
| `TRUNCATE app.*` | **NO** — revoked | no | no | no | yes |
| `SELECT audit.audit_records` | yes (RLS-scoped) | no | no | yes (cross-tenant) | yes |
| `INSERT audit.audit_records` | yes (RLS-scoped, trigger path) | no | no | no | yes |
| `UPDATE`/`DELETE` audit | **NO** — revoked | no | no | **NO** | yes (DDL only) |
| `SELECT outbox.outbox_events` | yes (RLS-scoped) | no | **NO** — via function only | no | yes |
| `INSERT outbox.outbox_events` | yes (RLS-scoped, `PENDING` only) | no | no | no | yes |
| `UPDATE`/`DELETE` outbox | **NO** — revoked | no | **NO** — via function only | no | yes |
| `EXECUTE app.bind_session` | yes | no | no | no | yes |
| `EXECUTE app.require_tenant_id` | yes | yes | no | no | yes |
| `EXECUTE outbox.claim_batch`, `mark_published` | **NO** | no | yes | no | no |
| DDL (`CREATE`/`ALTER`/`DROP`) | **NO** | **NO** | **NO** | **NO** | yes |
| `BYPASSRLS` | **NO** | **NO** | **NO** | **NO** | yes (CI only) |
| `CONNECT` on database | yes | yes | yes | yes | yes |

### 10.2 Grants with justification

```sql
-- Schema usage
REVOKE ALL ON SCHEMA public, app, outbox, audit FROM PUBLIC;

GRANT USAGE ON SCHEMA public TO app_runtime, app_readonly_rep;
GRANT USAGE ON SCHEMA app    TO app_runtime, app_readonly_rep;
GRANT USAGE ON SCHEMA audit  TO app_runtime, platform_auditor;
GRANT USAGE ON SCHEMA outbox TO app_runtime, outbox_publisher, outbox_definer;
GRANT ALL   ON SCHEMA public, app, outbox, audit TO app_migrator;

-- app business tables: DML, never DELETE / TRUNCATE
GRANT SELECT, INSERT, UPDATE ON ALL TABLES IN SCHEMA app TO app_runtime;
GRANT SELECT                 ON ALL TABLES IN SCHEMA app TO app_readonly_rep;
REVOKE DELETE, TRUNCATE      ON ALL TABLES IN SCHEMA app FROM app_runtime;

-- Global identity/tenant resolution only. Read-only: these tables are platform-level
-- by design (B09 §4.1) and carry no RLS, so write access would be unrestricted.
GRANT SELECT ON public.users, public.tenants TO app_runtime, app_readonly_rep;

-- Ledger is append-only at the privilege layer, not only at the trigger layer
REVOKE UPDATE, DELETE, TRUNCATE
    ON app.ledger_entries, app.posting_legs
    FROM app_runtime;

-- Audit: read own tenant, insert via trigger, no mutation
GRANT SELECT, INSERT ON audit.audit_records TO app_runtime;
GRANT SELECT         ON audit.audit_records TO platform_auditor;
REVOKE UPDATE, DELETE, TRUNCATE ON audit.audit_records
    FROM app_runtime, platform_auditor;

-- Outbox: transactional write only; no lifecycle control from the request path
GRANT SELECT, INSERT ON outbox.outbox_events TO app_runtime;
REVOKE UPDATE, DELETE, TRUNCATE ON outbox.outbox_events FROM app_runtime;

-- Future tables created by migrations get the same baseline; policies are NOT
-- defaultable and are enforced by the §6.3 conformance gate instead.
ALTER DEFAULT PRIVILEGES FOR ROLE app_migrator IN SCHEMA app
    GRANT SELECT, INSERT, UPDATE ON TABLES TO app_runtime;
ALTER DEFAULT PRIVILEGES FOR ROLE app_migrator IN SCHEMA app
    GRANT SELECT ON TABLES TO app_readonly_rep;
```

| Grant / revocation | Justification | Finding |
|---|---|---|
| `SELECT, INSERT, UPDATE` on `app.*` for `app_runtime` | the request path must read and mutate business rows | PC-TS-01 |
| `REVOKE DELETE ON ALL TABLES IN SCHEMA app` | the architecture is soft-delete (`deleted_at`); hard delete destroys the audit trail's subject and the ledger's referents | PC-TS-07 |
| `REVOKE UPDATE, DELETE ON app.ledger_entries, app.posting_legs` | ledger rows are append-only (INV-038); corrections are reversing entries. Removing the privilege means immutability no longer depends on a single trigger | PC-TS-07 |
| `REVOKE TRUNCATE` everywhere | **`TRUNCATE` is not subject to RLS**; a `TRUNCATE` grant would defeat every policy in this document in one statement | PC-TS-01, PC-TS-03 |
| `SELECT, INSERT` only on `audit.audit_records` | the trigger (running as the invoker) needs `INSERT`; readers need own-tenant `SELECT`; nothing needs `UPDATE`/`DELETE` | PC-TS-02 |
| `SELECT` on audit for `platform_auditor` | the sanctioned cross-tenant compliance read (B09 §10); no write privilege, so the trail cannot be edited through that credential | PC-TS-02 |
| `SELECT, INSERT` only on `outbox.outbox_events` | the outbox row must be written in the aggregate's transaction; lifecycle transitions belong to the publisher function | PC-TS-03 |
| no table grants at all for `outbox_publisher` | forces every access through `claim_batch`/`mark_published`, which constrain *which* rows and *which* columns | PC-TS-04 |
| `EXECUTE` on publisher functions only for `outbox_publisher` | the request path must never be able to claim or complete an event | PC-TS-04 |
| `app_migrator` `BYPASSRLS` + DDL | Alembic must alter tables and backfill across tenants; a per-tenant migration would be unworkable | residual risk §15 |
| no `BYPASSRLS` on any other role | every runtime read must pass a policy | PC-TS-01 |
| `SELECT` only on `public.users`, `public.tenants` | authentication and tenant resolution need to read them; write access would be unrestricted because those tables carry no RLS | hardening |
| `REVOKE CONNECT ... FROM PUBLIC` | removes accidental access for any future role before it is thought about | hardening |

**Note on `public`:** `public.users` and `public.tenants` are global by design (B09
§3). They carry no RLS. `app_runtime` receives `SELECT` there because authentication
and tenant resolution need it. This is a stated residual risk (§15), not a claim of
isolation.

---

## 11. Transaction Lifecycle

### 11.1 Canonical transaction

```sql
BEGIN;

SELECT app.bind_session(
           p_tenant_id  => '11111111-1111-4111-8111-111111111111'::uuid,
           p_user_id    => 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'::uuid,
           p_actor_type => 'USER');

-- All business statements execute here under RLS.

COMMIT;
```

Equivalent primitive form (documented because canonical decision R1 requires the
`set_config` contract to be explicit); `bind_session` is the supported entry point:

```sql
BEGIN;
SELECT set_config('app.current_tenant_id', '11111111-1111-4111-8111-111111111111', true);
SELECT set_config('app.current_user_id',   'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', true);
SELECT set_config('app.current_actor_type','USER', true);
COMMIT;
```

### 11.2 Reset

With `is_local = true` the three settings exist only for the duration of the
transaction. At `COMMIT` or `ROLLBACK` PostgreSQL discards the local value and reverts
to any session-level value; because this design never sets a session-level value, the
setting becomes *unset*:

```sql
SELECT current_setting('app.current_tenant_id', true) IS NULL AS context_is_clear;
-- expected: t   (run immediately after COMMIT/ROLLBACK on the same connection)

SELECT current_setting('app.current_tenant_id');
-- expected: ERROR 42704 undefined_object: unrecognized configuration parameter
```

A pooled socket therefore returns to the pool with no tenant identity, which is the
property scenario 6 (§13.6) verifies.

### 11.3 Rules for callers

1. **Every** transaction that touches `app`, `audit` or `outbox` binds a tenant first.
   No implicit default tenant exists anywhere in the design.
2. `set_config`'s third argument must be `true`. `SET app.current_tenant_id = ...`
   (session scope) and `set_config(..., false)` are forbidden: they survive `COMMIT`
   and can leak to the next borrower of the pooled connection. Reviewers should treat
   either as a security defect, not a style issue.
3. `app.current_actor_type` must be bound explicitly for `SERVICE`/`WORKER`; leaving it
   unset means `USER`, which then demands `app.current_user_id`.
4. On any error the transaction is aborted. Middleware must `ROLLBACK`, map
   `insufficient_privilege (42501)` to a client-visible denial (403 for authorisation
   failures, 500 for a *missing* context, which is a defect), and emit the correlation
   id. It must never retry the statement inside the same aborted transaction.
5. Publisher workers do **not** call `bind_session`. They call `claim_batch` /
   `mark_published`, which are tenant-free by design (§8.3).

### 11.4 Pool topology

PgBouncer in transaction pooling mode is assumed (C02 §6). For every checkout the
application issues the prologue inside the same transaction as the work; no statement
may precede it. Two operational assertions belong in the deployment gate:

```sql
-- 1. No session-level (non-local) context may exist on a pooled server connection.
SHOW app.current_tenant_id;          -- expected: unrecognized parameter / empty

-- 2. Re-used connections must start clean.
SELECT current_setting('app.current_tenant_id', true) IS NULL;
```

`pgaudit` is not part of this design (not specified anywhere in Package C, and not
claimed here). Statement-level audit of `app_migrator` activity is a residual risk
(§15).

---

## 12. Negative-Access Guarantees

Behaviour of each operation under the corrected design. Every "denied" row is
assertable; the SQLSTATE column is what the test suite must assert.

| # | Actor, operation | Expected outcome | SQLSTATE |
|---|---|---|---|
| N1 | `app_runtime`, `SELECT` a table with no bound tenant | error from `app.require_tenant_id()` | `42501` + message "not set for this transaction" |
| N2 | `app_runtime`, `SELECT` another tenant's rows (bound to own tenant) | 0 rows, no error | — |
| N3 | `app_runtime`, `INSERT` with another tenant's `tenant_id` | policy `WITH CHECK` rejection | `42501` "new row violates row-level security policy for table …" |
| N4 | `app_runtime`, `UPDATE` another tenant's row | `UPDATE 0` (row not visible) | — |
| N5 | `app_runtime`, `UPDATE` own row, setting `tenant_id` to another tenant | trigger guard (or `WITH CHECK` if triggers were absent) | `42501` "tenant_id is immutable …" |
| N6 | `app_runtime`, `DELETE` any business row | permission denied | `42501` "permission denied for table …" |
| N7 | `app_runtime`, `TRUNCATE app.deals` | permission denied (RLS does not protect `TRUNCATE`) | `42501` |
| N8 | `app_runtime`, `UPDATE app.ledger_entries` | permission denied before any trigger runs | `42501` |
| N9 | `app_runtime`, `SELECT audit.audit_records` (bound) | own tenant only | — |
| N10 | `app_runtime`, `INSERT` audit row with `actor_type='USER'` and NULL actor | policy `WITH CHECK` rejection | `42501` |
| N11 | `app_runtime`, `UPDATE`/`DELETE` audit rows | permission denied | `42501` |
| N12 | `app_runtime`, `SELECT outbox.outbox_events` (bound) | own tenant only | — |
| N13 | `app_runtime`, `UPDATE`/`DELETE` outbox rows | permission denied | `42501` |
| N14 | `app_runtime`, `SELECT outbox.claim_batch(100, 60)` | function EXECUTE denied | `42501` "permission denied for function claim_batch" |
| N15 | `outbox_publisher`, `SELECT outbox.outbox_events` | permission denied (no table grant) | `42501` |
| N16 | `platform_auditor`, `SELECT app.deals` | permission denied | `42501` |
| N17 | `platform_auditor`, `INSERT`/`UPDATE`/`DELETE` audit | permission denied | `42501` |
| N18 | any runtime role, `SET ROLE app_migrator` | permission denied | `42501` |
| N19 | any runtime role, `CREATE TABLE app.x` | permission denied | `42501` |
| N20 | `app_readonly_rep`, `INSERT`/`UPDATE`/`DELETE` anything | permission denied | `42501` |
| N21 | any role, `SELECT` a partition of `audit`/`outbox` directly (except `app_migrator`) | permission denied | `42501` |
| N22 | any role, `SELECT * FROM outbox.outbox_dead_letter` | 0 rows (RLS, no policy) | — |

**Missing context is not a silent empty result.** The design deliberately converts
"no context" into a hard error (N1). A query that returns 0 rows is ambiguous — it
could mean "no data" or "no context" — and the previous design's silent 0-row
behaviour masked exactly that ambiguity. An error is observable in logs, metrics and
tests; an empty result is not.

---

## 13. Six Tenancy Scenarios (executable specifications)

These six are the reconciled mandatory suite. They are executable as written: the
fixture table carries the *same* policy pair as every business table, so the scenarios
test the canonical policy composition rather than an unknown C03 column set. §13.7
requires the same assertions to be repeated against `app.deals`, `app.clients` and
`app.documents` at the implementation gate.

### 13.0 Fixture (run once as `app_migrator`)

Preconditions: organisations `0a000001-…01` and `0a000002-…02` exist (C03 fixture) and
users `aaaaaaaa-…` / `bbbbbbbb-…` / `cccccccc-…` exist (C02 identity fixture). The rows
below satisfy `ck_tenants_owner_shape`, so the fixture itself proves the constraint is
wired correctly.

```sql
INSERT INTO public.tenants (tenant_id, tenant_type, organization_id, owner_user_id)
VALUES
    ('11111111-1111-4111-8111-111111111111', 'AGENCY', '0a000001-0000-4000-8000-000000000001', NULL),
    ('22222222-2222-4222-8222-222222222222', 'AGENCY', '0a000002-0000-4000-8000-000000000002', NULL),
    ('33333333-3333-4333-8333-333333333333', 'INDEPENDENT_REALTOR', NULL,
     'cccccccc-cccc-4ccc-8ccc-cccccccccccc')
ON CONFLICT (tenant_id) DO NOTHING;
```

```sql
CREATE TABLE app.rls_scenario_fixture (
    fixture_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id  uuid NOT NULL REFERENCES public.tenants(tenant_id),
    label      text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

ALTER TABLE app.rls_scenario_fixture ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.rls_scenario_fixture FORCE  ROW LEVEL SECURITY;

CREATE POLICY tenant_isolation_allow ON app.rls_scenario_fixture
    AS PERMISSIVE FOR ALL TO app_runtime, app_readonly_rep
    USING      (tenant_id = app.require_tenant_id())
    WITH CHECK (tenant_id = app.require_tenant_id());

CREATE POLICY tenant_isolation_hard ON app.rls_scenario_fixture
    AS RESTRICTIVE FOR ALL TO app_runtime, app_readonly_rep
    USING      (tenant_id IS NOT NULL)
    WITH CHECK (tenant_id IS NOT NULL);
```

Seed rows (as `app_migrator`, which bypasses RLS):

```sql
INSERT INTO app.rls_scenario_fixture (fixture_id, tenant_id, label) VALUES
    ('f0000001-0000-4000-8000-000000000001', '11111111-1111-4111-8111-111111111111', 'tenant-A-row'),
    ('f0000002-0000-4000-8000-000000000002', '22222222-2222-4222-8222-222222222222', 'tenant-B-row'),
    ('f0000003-0000-4000-8000-000000000003', '33333333-3333-4333-8333-333333333333', 'tenant-S-row');
```

### 13.1 Scenario 1 — Intra-tenant read/write (previously impossible)

| Field | Value |
|---|---|
| Session | `app_runtime` |
| Steps | `BEGIN; SELECT app.bind_session(A, user_A, 'USER'); INSERT … tenant A; SELECT …; COMMIT;` |
| Expected | `INSERT 0 1`; `SELECT` returns exactly 1 row; no error |
| SQLSTATE | none |
| Pass criteria | the inserted row is visible in the same transaction and in a subsequent bound transaction |

```sql
BEGIN;
SELECT app.bind_session(
    '11111111-1111-4111-8111-111111111111'::uuid,
    'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'::uuid,
    'USER');

INSERT INTO app.rls_scenario_fixture (tenant_id, label)
VALUES ('11111111-1111-4111-8111-111111111111', 's1-intra-tenant');

SELECT count(*) AS visible_rows
FROM app.rls_scenario_fixture
WHERE label = 's1-intra-tenant';
-- expected: 1

COMMIT;
```

Why the old design failed: with a restrictive-only policy, `INSERT` raised `42501`
(no permissive `WITH CHECK`) and the `SELECT` returned 0. This scenario is the
regression test for PC-TS-01 in its simplest form.

### 13.2 Scenario 2 — Cross-tenant read isolation

| Field | Value |
|---|---|
| Session | `app_runtime` |
| Steps | bind to tenant A; `SELECT` the whole fixture table |
| Expected | exactly 1 row (`tenant-A-row`); `tenant-B-row` and `tenant-S-row` invisible; no error |
| SQLSTATE | none |
| Pass criteria | `count = 1` and the label is `tenant-A-row` |

```sql
BEGIN;
SELECT app.bind_session(
    '11111111-1111-4111-8111-111111111111'::uuid,
    'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'::uuid,
    'USER');

SELECT label FROM app.rls_scenario_fixture ORDER BY label;
-- expected: exactly one row, label = 'tenant-A-row'

SELECT count(*) AS foreign_rows
FROM app.rls_scenario_fixture
WHERE tenant_id <> '11111111-1111-4111-8111-111111111111';
-- expected: 0

COMMIT;
```

Note the second statement is the stronger assertion: it asks for the *foreign* rows
explicitly, so a policy that merely narrowed to "some rows" cannot pass.

### 13.3 Scenario 3 — Cross-tenant write injection (SQLSTATE corrected, PC-TS-08)

| Field | Value |
|---|---|
| Session | `app_runtime`, bound to tenant A |
| Steps | `INSERT … VALUES (tenant B, …)` |
| Expected | statement fails; transaction is aborted and requires `ROLLBACK` |
| SQLSTATE | **`42501` `insufficient_privilege`**, message `new row violates row-level security policy for table "rls_scenario_fixture"` |
| Explicitly **not** | `23514 check_violation` (that is a `CHECK` constraint), `42501` is an RLS `WITH CHECK` rejection |
| Pass criteria | SQLSTATE is `42501`; `SELECT count(*) … WHERE label='s3-injected'` after rollback is 0 |

```sql
BEGIN;
SELECT app.bind_session(
    '11111111-1111-4111-8111-111111111111'::uuid,
    'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'::uuid,
    'USER');

INSERT INTO app.rls_scenario_fixture (tenant_id, label)
VALUES ('22222222-2222-4222-8222-222222222222', 's3-injected');
-- expected: ERROR 42501: new row violates row-level security policy for table "rls_scenario_fixture"

ROLLBACK;

SELECT count(*) AS leaked
FROM app.rls_scenario_fixture
WHERE label = 's3-injected';
-- expected: 0  (run under app_migrator if app_runtime cannot see tenant B)
```

The previous text asserted `check_violation`, which PostgreSQL never raises for an RLS
failure; the test as written would have failed against a correct implementation.

### 13.4 Scenario 4 — Missing context (reconciled to fail-closed **loudly**)

This is the scenario whose expectation changes by decision, not by drift. The old
document expected 0 rows. The corrected expectation is a hard error: silence hid the
defect.

| Field | Value |
|---|---|
| Session | `app_runtime`, no `bind_session` in the transaction |
| Steps | `SELECT * FROM app.rls_scenario_fixture;` |
| Expected | statement fails with the guard message; no rows returned |
| SQLSTATE | **`42501` `insufficient_privilege`**, message `app.current_tenant_id is not set for this transaction; tenant-scoped access is refused (fail-closed)` |
| Also expected | `SELECT current_setting('app.current_tenant_id')` (without `missing_ok`) → `42704 undefined_object` |
| Pass criteria | SQLSTATE is `42501`; message contains `app.current_tenant_id`; the statement did not return rows |

```sql
BEGIN;
-- deliberately no bind_session
SELECT count(*) FROM app.rls_scenario_fixture;
-- expected: ERROR 42501: app.current_tenant_id is not set for this transaction;
--           tenant-scoped access is refused (fail-closed)
ROLLBACK;
```

Rationale (normative): "fail-closed" is satisfied by refusing the work, not by
returning an empty set. An empty set is indistinguishable from a legitimately empty
tenant, and it lets a misconfigured worker run for days while silently reading nothing
or — worse, in a future refactor — writing without a tenant predicate. The loud variant
converts a silent data-correctness bug into a 500 with a correlation id on the first
request.

### 13.5 Scenario 5 — Independent realtor isolation (plus PC-TS-09 integrity)

| Field | Value |
|---|---|
| Session | `app_runtime` |
| Steps | (a) bind to tenant S, insert a client, read back; (b) bind to tenant A, read the fixture table; (c) as `app_migrator`, attempt a second personal tenant for user S; (d) attempt `tenant_type = 'independent_realtor'` (lowercase) |
| Expected | (a) insert succeeds, 1 row visible; (b) 0 rows of tenant S visible, `tenant-S-row` absent; (c) `23505 unique_violation` on `ux_tenants_one_personal_per_user`; (d) `23514 check_violation` on `ck_tenants_tenant_type` |
| Pass criteria | identical policy behaviour for a personal tenant and an agency tenant; both integrity attempts rejected |

```sql
-- (a) solo realtor writes and reads their own data
BEGIN;
SELECT app.bind_session(
    '33333333-3333-4333-8333-333333333333'::uuid,
    'cccccccc-cccc-4ccc-8ccc-cccccccccccc'::uuid,
    'USER');
INSERT INTO app.rls_scenario_fixture (tenant_id, label)
VALUES ('33333333-3333-4333-8333-333333333333', 's5-solo-client');
SELECT count(*) FROM app.rls_scenario_fixture WHERE label = 's5-solo-client';
-- expected: 1
COMMIT;

-- (b) agency agent cannot see the solo realtor's rows
BEGIN;
SELECT app.bind_session(
    '11111111-1111-4111-8111-111111111111'::uuid,
    'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'::uuid,
    'USER');
SELECT count(*) AS solo_rows_visible
FROM app.rls_scenario_fixture
WHERE tenant_id = '33333333-3333-4333-8333-333333333333';
-- expected: 0
COMMIT;
```

```sql
-- (c),(d) run as app_migrator: tenancy identity integrity (PC-TS-09)
INSERT INTO public.tenants (tenant_id, tenant_type, organization_id, owner_user_id)
VALUES (gen_random_uuid(), 'INDEPENDENT_REALTOR', NULL,
        'cccccccc-cccc-4ccc-8ccc-cccccccccccc');
-- expected: ERROR 23505 duplicate key value violates unique constraint
--           "ux_tenants_one_personal_per_user"

INSERT INTO public.tenants (tenant_id, tenant_type, organization_id, owner_user_id)
VALUES (gen_random_uuid(), 'independent_realtor', NULL,
        'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb');
-- expected: ERROR 23514 new row for relation "tenants" violates check constraint
--           "ck_tenants_tenant_type"
```

### 13.6 Scenario 6 — Concurrent pooled transaction isolation

Three parts: a deterministic reset test (psql-executable), an interleaving demonstration
(two sessions), and the load test (harness-driven).

**6a — reset after commit and rollback (deterministic)**

```sql
BEGIN;
SELECT app.bind_session(
    '11111111-1111-4111-8111-111111111111'::uuid,
    'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'::uuid,
    'USER');
SELECT current_setting('app.current_tenant_id', true) AS during_tx;
-- expected: 11111111-1111-4111-8111-111111111111
COMMIT;

SELECT current_setting('app.current_tenant_id', true) IS NULL AS clear_after_commit;
-- expected: t

BEGIN;
SELECT app.bind_session(
    '22222222-2222-4222-8222-222222222222'::uuid,
    'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb'::uuid,
    'USER');
SELECT current_setting('app.current_tenant_id', true) AS during_tx_2;
-- expected: 22222222-2222-4222-8222-222222222222
ROLLBACK;

SELECT current_setting('app.current_tenant_id', true) IS NULL AS clear_after_rollback;
-- expected: t
```

**6b — interleaving on one physical connection (two sessions, same pool)**

| Step | Session 1 | Session 2 | Expected |
|---|---|---|---|
| 1 | `BEGIN; bind(A)` | — | `current_setting` = A |
| 2 | — | `BEGIN; bind(B)` | S2 sees B; S1 still sees A (separate transactions) |
| 3 | `SELECT count(*) … WHERE tenant_id = B` | — | `0` — S1 cannot see B even though S2 is bound to it |
| 4 | `COMMIT` | `COMMIT` | both contexts cleared |

**6c — load test (harness, not psql)**

* 100 concurrent async tasks, pool size 10, each task runs 50 transactions.
* Even-numbered tasks bind tenant A and assert `tenant_id = A` on every row; odd
  tasks bind tenant B likewise.
* Assertions: (i) zero rows of the foreign tenant observed; (ii) zero
  `42501`/`42704` errors (a missing context under load is a pool bug); (iii) after the
  run, every pooled connection reports
  `current_setting('app.current_tenant_id', true) IS NULL`; (iv) a leak-canary row
  written under A is never observed by a B-bound task.
* Pass criteria: 5 000/5 000 transactions, 0 violations, 0 unexpected errors.

Passing 6a/6b does not discharge 6c: the failure mode being tested (context surviving
on a reused socket) only appears under reuse.

### 13.7 Required repetition against real tables

At the implementation gate, S1–S4 and S6 must be re-run against `app.deals`,
`app.clients` and `app.documents` with their real column sets, plus §14 T5 (audit
trigger) against each audited table. The fixture proves the policy algebra; the real
tables prove the DDL was applied.

---

## 14. R1 Regression Tests (findings without a scenario)

Each test is a specification; none has been executed in R1.

### T1 — Audit cross-tenant read isolation (PC-TS-02)

```sql
BEGIN;
SELECT app.bind_session(
    '11111111-1111-4111-8111-111111111111'::uuid,
    'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'::uuid,
    'USER');
SELECT count(*) AS foreign_audit_rows
FROM audit.audit_records
WHERE tenant_id <> '11111111-1111-4111-8111-111111111111';
-- expected: 0
COMMIT;
```

Expected: `0`, no error. Previously every tenant's `old_values`/`new_values` snapshots
were readable by any request.

### T2 — Audit immutability at the privilege layer (PC-TS-07)

```sql
UPDATE audit.audit_records SET action_type = 'TAMPERED' WHERE true;
-- expected: ERROR 42501 permission denied for table audit_records
DELETE FROM audit.audit_records WHERE true;
-- expected: ERROR 42501 permission denied for table audit_records
```

Expected: `42501` **before** the tamper trigger runs — proving two independent layers.

### T3 — Outbox isolation for the request path (PC-TS-03)

```sql
BEGIN;
SELECT app.bind_session(
    '11111111-1111-4111-8111-111111111111'::uuid,
    'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'::uuid,
    'USER');
SELECT count(*) FROM outbox.outbox_events
WHERE tenant_id <> '11111111-1111-4111-8111-111111111111';
-- expected: 0
UPDATE outbox.outbox_events SET status = 'PUBLISHED' WHERE true;
-- expected: ERROR 42501 permission denied for table outbox_events
DELETE FROM outbox.outbox_events WHERE true;
-- expected: ERROR 42501 permission denied for table outbox_events
SELECT * FROM outbox.claim_batch(10, 30);
-- expected: ERROR 42501 permission denied for function claim_batch
COMMIT;
```

### T4 — Publisher path is privileged but bounded (PC-TS-04)

```sql
-- as outbox_publisher
SELECT count(*) FROM outbox.outbox_events;
-- expected: ERROR 42501 permission denied for table outbox_events

BEGIN;
SELECT event_id, tenant_id, attempts
FROM outbox.claim_batch(10, 30);
-- expected: up to 10 rows spanning BOTH tenants; attempts UNCHANGED at claim time
--           (attempts increments only on failure — C08 §7); status PROCESSING with
--           claimed_at/claimed_by set and locked_until in the future

SELECT outbox.mark_published(
    '<event_id from the batch>'::uuid,
    '<occurred_at from the batch>'::timestamptz,
    'PUBLISHED');
-- expected: no rows returned (void); status becomes PUBLISHED, published_at set
COMMIT;

-- a second claim must not return the completed event
SELECT count(*) FROM outbox.claim_batch(10, 30)
WHERE event_id = '<same event_id>'::uuid;
-- expected: 0
```

Pass criteria: cross-tenant `SELECT` is impossible, cross-tenant *claiming* works and
is limited to `PENDING`/expired-lease rows and to five lifecycle columns.

### T5 — Audit trigger fires on `<table>_id` keys (PC-TS-06)

```sql
BEGIN;
SELECT app.bind_session(
    '11111111-1111-4111-8111-111111111111'::uuid,
    'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'::uuid,
    'USER');
UPDATE app.deals SET updated_at = clock_timestamp()
WHERE deal_id = '<existing deal in tenant A>'::uuid;
-- expected: UPDATE 1  (NOT "record new has no field id")

SELECT entity_type, entity_id, action_type, actor_user_id, actor_type
FROM audit.audit_records
WHERE entity_type = 'deals'
ORDER BY recorded_at DESC
LIMIT 1;
-- expected: entity_id = the deal_id just updated; actor_user_id = user A;
--           actor_type = 'USER'; action_type = 'UPDATE'
COMMIT;
```

### T6 — Missing actor is rejected for human actions (PC-TS-05)

```sql
BEGIN;
SELECT set_config('app.current_tenant_id', '11111111-1111-4111-8111-111111111111', true);
SELECT set_config('app.current_actor_type', 'USER', true);
-- deliberately no app.current_user_id
UPDATE app.deals SET updated_at = clock_timestamp()
WHERE deal_id = '<existing deal in tenant A>'::uuid;
-- expected: ERROR 42501: app.current_user_id is not set for this transaction;
--           human attribution is required (fail-closed)
ROLLBACK;
```

And the sanctioned exception:

```sql
BEGIN;
SELECT app.bind_session(
    '11111111-1111-4111-8111-111111111111'::uuid,
    NULL,
    'SERVICE');
UPDATE app.deals SET updated_at = clock_timestamp()
WHERE deal_id = '<existing deal in tenant A>'::uuid;
-- expected: UPDATE 1; the audit row has actor_type='SERVICE',
--           actor_user_id = NULL, actor_service_id = session_user ('app_runtime')
COMMIT;
```

The second case satisfies `ck_audit_actor_attribution` because the trigger populates
`actor_service_id` from `session_user` — a value the client cannot forge, since it is
established by authentication. A hand-written `INSERT` into `audit.audit_records` with
`actor_user_id IS NULL` and `actor_service_id IS NULL` fails `23514 check_violation`:
an anonymous action is not attributable and must not be recordable.

### T7 — `tenant_id` cannot be mutated

```sql
BEGIN;
SELECT app.bind_session(
    '11111111-1111-4111-8111-111111111111'::uuid,
    'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'::uuid,
    'USER');
UPDATE app.rls_scenario_fixture
SET tenant_id = '22222222-2222-4222-8222-222222222222'
WHERE fixture_id = 'f0000001-0000-4000-8000-000000000001'::uuid;
-- expected: ERROR 42501 (either the trigger guard "tenant_id is immutable" or the
--           RLS WITH CHECK "new row violates row-level security policy")
ROLLBACK;
```

Assert on SQLSTATE `42501` and accept either message: PostgreSQL evaluates `WITH CHECK`
after `BEFORE` row triggers, so the exact message depends on trigger/constraint
ordering — both are correct rejections. Asserting a specific message here would make
the test fragile.

---

## 15. Residual Risks and Unverified Claims

| # | Risk | Why it remains | Compensating control (implemented?) |
|---|---|---|---|
| R1 | A compromised API process can bind any tenant id it likes | RLS validates the *claim*, not entitlement | A09 middleware membership check (application layer, not this document) |
| R2 | `app_migrator` holds `BYPASSRLS` and full DDL | Alembic cannot work otherwise | CI-only credential, no runtime network path, no role membership grants — and `pgaudit` is **not** installed, so DDL is **not** independently logged |
| R3 | `public.users` / `public.tenants` are globally readable by `app_runtime` | global identity is platform-level by design (B09 §4.1) | application authorization; a compromise exposes identity rows but not tenant business data |
| R4 | `platform_auditor` can read every tenant's audit trail | B09 §10 sanctioned exception | separate credential, `SELECT`-only, restrictive `NOT NULL`, and the access is *supposed* to be logged — but no mechanism in this design logs it (gap) |
| R5 | `TRUNCATE` bypasses RLS | PostgreSQL semantics | privilege never granted; see N7 |
| R6 | Foreign keys bypass RLS | `RI` triggers run as the constraint owner | C05 composite `(tenant_id, <pk>)` keys — must be verified in C05 |
| R7 | No RLS behaviour has been executed in R1 | R1 was a documentation-only remediation | §13, §14 are the execution plan; approval must be withheld until they run |
| R8 | Publisher claims payloads across tenants | inherent to dispatching | `claim_batch` is the only path; `outbox_publisher` has no table privileges; no `DELETE` |

Claims that are **not** made anywhere in this document: "multi-tenancy is proven",
"RLS has been tested", "no cross-tenant access is possible", "audit access is logged",
"retention complies with 152-FZ".

---

## 16. Cross-Artifact Corrections Required Before Re-Review

This rewrite is limited to C04 and C11. The following statements elsewhere in the
package now contradict the corrected design and must be amended in their own artifacts;
they are listed here so the re-review can check them mechanically.

| Artifact | Location | Contradiction | Required change |
|---|---|---|---|
| C01 | §RLS snippet | policy has no `AS PERMISSIVE` and no `TO` | replace with the C04 §6.1 pair |
| C02 | §6 | prologue sets only `app.current_tenant_id` | add `app.current_user_id` / `app.current_actor_type` via `app.bind_session` |
| C02 | §5.2 | 5-year retention hard-coded | use `audit.retention_policy` (C11 §6) |
| C02 | §4.1 | mixin uses `id`, contradicting §4 PK convention | pick one; C04 §9.2 works with either, but the audit trigger argument must match |
| C03 | `tenant_type` column | no `CHECK`, no uniqueness | adopt C04 §2.1 constraints |
| C09 | §3.1 | `actor_user_id` nullable, no `actor_type`, no RLS | adopt C04 §7.1–7.2 |
| C09 | §4 | `OLD.id`/`NEW.id`, `NULLIF(current_setting(...))`, `BEFORE` timing | adopt C04 §9.2 |
| C10 | Stage 4 | creates `audit_logger`, grants `DELETE` on `app` and full DML on `outbox`, grants `SELECT, INSERT` on `audit` | replace with C04 §5 and §10.2 |
| C10 | Stage 6 | `AS RESTRICTIVE`-only policy loop | replace with C04 §6.2 |
| C15 | §4.1 | forbids `BYPASSRLS` for application code — now consistent; confirm `outbox_publisher` is not described as needing table grants | align with C04 §8.3 |

---

## R1 Changes

**Resolved findings:** PC-TS-01, PC-TS-02, PC-TS-03, PC-TS-04, PC-TS-05, PC-TS-06,
PC-TS-07, PC-TS-08, PC-TS-09, PC-TS-10.

| Finding | Resolution in this document |
|---|---|
| PC-TS-01 (Critical) | One permissive + one restrictive policy per table (§6.1–6.2); execution semantics stated normatively (§4); CI conformance gate (§6.3); scenarios 1/2/5 rewritten to be passable |
| PC-TS-02 (Critical) | `audit.audit_records` gets `ENABLE` + `FORCE` RLS, tenant-scoped read and insert policies, platform-auditor exception justified (§7.2); `app_runtime` reduced to `SELECT, INSERT` (§10.2) |
| PC-TS-03 (High) | `outbox.outbox_events` gets `ENABLE` + `FORCE` RLS and a tenant policy (§8.1); `UPDATE`/`DELETE`/`TRUNCATE` revoked (§10.2) |
| PC-TS-04 (High) | `outbox_publisher` role with zero table privileges, `SECURITY DEFINER` `claim_batch`/`mark_published` owned by a NOLOGIN definer role, alternative design and trade-off documented (§8.2–8.3) |
| PC-TS-05 (High) | `app.current_user_id` + `app.current_actor_type` in the mandatory `app.bind_session` contract (§3.3); `actor_type` column and `ck_audit_actor_attribution` (§7.1); trigger guard (§9.2); test T6 |
| PC-TS-06 (High) | Trigger extracts the key via `to_jsonb(NEW) ->> TG_ARGV[0]`, PK column passed per table, `AFTER` timing (§9.2–9.3); test T5 |
| PC-TS-07 (Medium) | `REVOKE UPDATE, DELETE ON app.ledger_entries, app.posting_legs`; `REVOKE DELETE, TRUNCATE ON ALL TABLES IN SCHEMA app` (§10.2); test T2/T6 |
| PC-TS-08 (Medium) | Scenario 3 asserts `42501 insufficient_privilege`, with `23514` explicitly excluded (§13.3) |
| PC-TS-09 (Medium) | `ck_tenants_tenant_type`, `ck_tenants_owner_shape`, three partial unique indexes (§2.1); scenario 5(c)(d) |
| PC-TS-10 (Medium) | Retention made a configurable, explicitly provisional policy parameter; no statutory period asserted — see C11 §6 (this finding is documented in C11 because retention is a security-model concern) |

**Additions beyond the literal findings** (each justified in place): `NOINHERIT` on
login roles, `REVOKE CONNECT ... FROM PUBLIC`, the insert-shape guard on outbox,
the lease columns defined in C08, default-deny on `outbox.outbox_dead_letter`, the §6.3 conformance
gate, and §16 as a mechanical consistency checklist.

**Not claimed:** any executed verification. See the status block on page 1 and §15 R7.
