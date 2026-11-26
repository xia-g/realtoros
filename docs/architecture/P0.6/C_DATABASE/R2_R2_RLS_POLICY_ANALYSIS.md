# R2-R2 Remediation Deliverable: RLS Policy Analysis & Cross-Tenant Queue Isolation Architecture

**Task ID:** `p0-6-c-r2-r2`  
**Author:** Hermes — Chief Architect / Database Architecture Coordinator  
**Target:** `docs/architecture/P0.6/C_DATABASE/C10_BOOTSTRAP_AND_INITIALIZATION_ARCHITECTURE.md` (§17.4)  
**Cross-References:** C04 §8, C04 §10, C08 §4, C11 §3.1, `R2_RR_BOOTSTRAP_SECURITY_REVIEW.md`

---

## 1. Problem Statement & The `R2-RR-01` Defect

In review `p0-6-c-r2-rr`, Antigravity identified a functional policy collision in C10 §17.4 (`[S11.2]`):
```sql
-- Defective C10 §17.4 definition:
CREATE POLICY tenant_isolation_hard ON %I.%I
AS RESTRICTIVE FOR ALL TO PUBLIC
USING (tenant_id = app.require_tenant_id())
WITH CHECK (tenant_id = app.require_tenant_id());
```

### PostgreSQL Policy Combination Rule:
When a role queries a relation with Row Level Security enabled, PostgreSQL combines policies as:
$$\text{Row Visible} = \left( \bigvee \text{Permissive Policies} \right) \land \left( \bigwedge \text{Restrictive Policies} \right)$$

Because `PUBLIC` is an implicit pseudo-role encompassing every database role, `tenant_isolation_hard` applied unconditionally to `outbox_definer`. When a background dispatcher worker daemon calls `outbox.claim_batch()`, it runs without an HTTP tenant session (`app.current_tenant_id` is null). Consequently, `app.require_tenant_id()` evaluated to `NULL`, resulting in `UNKNOWN/FALSE` for the restrictive policy. This filtered out 100% of outbox rows, paralyzing event claiming.

---

## 2. Corrective Architecture in C10 §17.4

The remediation scopes both `tenant_isolation_allow` and `tenant_isolation_hard` on `outbox` tables carrying `tenant_id` explicitly to `app_runtime, app_readonly_rep`:

```sql
-- [S11.2] Remediated Outbox RLS Policy Specification:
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

        -- Permissive policy for OLTP application sessions
        EXECUTE format(
            'CREATE POLICY tenant_isolation_allow ON %I.%I '
            'AS PERMISSIVE FOR ALL TO app_runtime, app_readonly_rep '
            'USING (tenant_id = app.require_tenant_id()) '
            'WITH CHECK (tenant_id = app.require_tenant_id())',
            r.table_schema, r.table_name);

        -- Restrictive policy: Defense-in-depth, strictly scoped to application roles
        EXECUTE format(
            'CREATE POLICY tenant_isolation_hard ON %I.%I '
            'AS RESTRICTIVE FOR ALL TO app_runtime, app_readonly_rep '
            'USING (tenant_id = app.require_tenant_id()) '
            'WITH CHECK (tenant_id = app.require_tenant_id())',
            r.table_schema, r.table_name);

        -- Dedicated permissive policy for outbox_definer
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

---

## 3. Systematic Verification of the 8 Architecture Criteria

### 1. Effective Identity Inside `outbox.claim_batch()`
- `outbox.claim_batch()` is declared `SECURITY DEFINER` (C10 §8 line 2232).
- Ownership is transferred via `ALTER FUNCTION outbox.claim_batch(int, int) OWNER TO outbox_definer;` (C10 §8 line 2360).
- When `outbox_publisher` invokes `outbox.claim_batch()`, PostgreSQL switches runtime execution context to `current_user = 'outbox_definer'`.

### 2. Function Owner and SECURITY DEFINER Status
- The owner role `outbox_definer` is configured in C10 §4 line 311:
  `CREATE ROLE outbox_definer WITH NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;`
- It is `NOLOGIN`, preventing direct network or client connection.
- It is `NOBYPASSRLS`, strictly upholding the zero-trust mandate.

### 3. Function search_path
- Both `outbox.claim_batch()` and `outbox.mark_published()` explicitly declare:
  `SET search_path = pg_catalog, pg_temp;`
- This prevents search path manipulation or Trojan object injection during definer execution.

### 4. Applicable Permissive and Restrictive Policies
- **When executing as `outbox_definer`:**
  - `tenant_isolation_allow`: Does NOT apply (scoped `TO app_runtime, app_readonly_rep`).
  - `tenant_isolation_hard`: Does NOT apply (scoped `TO app_runtime, app_readonly_rep`).
  - `outbox_definer_cross_tenant_access`: Applies (`TO outbox_definer`). Evaluates to `TRUE`.
  - Net boolean evaluation: `TRUE AND () ==> TRUE`.
- **When executing as `app_runtime`:**
  - `tenant_isolation_allow`: Applies (`USING (tenant_id = app.require_tenant_id())`).
  - `tenant_isolation_hard`: Applies (`USING (tenant_id = app.require_tenant_id())`).
  - `outbox_definer_cross_tenant_access`: Does NOT apply.
  - Net boolean evaluation: `(tenant_id = require_tenant_id()) AND (tenant_id = require_tenant_id())`.

### 5. Policy Applicability to `outbox_definer`
Because `outbox_definer` has `NOBYPASSRLS` and does not own the relation (table owner is `app_migrator`), RLS is active for `outbox_definer`. However, because `tenant_isolation_hard` is no longer attached to `PUBLIC`, no restrictive policy targets `outbox_definer`. Only the permissive policy `outbox_definer_cross_tenant_access` applies, granting bounded access.

### 6. Compatibility with `FORCE ROW LEVEL SECURITY`
- `FORCE ROW LEVEL SECURITY` is enabled on `outbox.outbox_events` (line 2692).
- `FORCE RLS` ensures that even table owners or superusers (if not bypassing RLS) are bound by policies.
- Since `outbox_definer` has an explicit permissive policy `USING (true)`, `FORCE RLS` evaluates this policy and permits row access.

### 7. Worker Claim Behavior When No Tenant Session is Bound
- The publisher daemon connects as `outbox_publisher` and executes `SELECT * FROM outbox.claim_batch(100, 60);`.
- No session GUCs are set (`app.current_tenant_id` is null).
- Inside `outbox.claim_batch()`, the query `SELECT ... FROM outbox.outbox_events WHERE status = 'PENDING' ORDER BY occurred_at LIMIT p_batch_size FOR UPDATE SKIP LOCKED` runs as `outbox_definer`.
- All pending events across all tenants are accessible, ordered chronologically, locked, and marked `PROCESSING`.

### 8. No Unintended Cross-Tenant Access for Application Roles
- `app_runtime` and `app_readonly_rep` are strictly constrained by both `tenant_isolation_allow` and `tenant_isolation_hard`.
- If a runtime query runs without `bind_session`, `app.require_tenant_id()` returns `NULL`, causing immediate row-level denial.
- Direct table access is completely revoked from `outbox_publisher` (`REVOKE ALL ON ALL TABLES IN SCHEMA outbox FROM outbox_publisher;`).
- Neither application roles nor worker roles hold `BYPASSRLS`.

---

## 4. Conclusion

The scoping of `tenant_isolation_hard` to `TO app_runtime, app_readonly_rep` cleanly and completely resolves defect `R2-RR-01` without introducing complex conditional logic or compromising multi-tenant security boundaries.
