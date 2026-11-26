# R2-RR Independent Review Deliverable A: Publisher Security, Roles & RLS Isolation Architecture

**Review Task:** `p0-6-c-r2-rr`  
**Review Target:** `docs/architecture/P0.6/C_DATABASE/C10_BOOTSTRAP_AND_INITIALIZATION_ARCHITECTURE.md` (remediated under `p0-6-c-r2-r`)  
**Reviewer:** Antigravity — Independent Principal Architect / Database & Security Architect  
**Evaluation Scope:** Database roles, privilege separation, Row Level Security (RLS) policies, outbox queue consumption security, and zero-trust perimeter.

---

## 1. Executive Summary

This deliverable evaluates the security model implemented in `C10_BOOTSTRAP_AND_INITIALIZATION_ARCHITECTURE.md` following Hermes' remediation in task `p0-6-c-r2-r`. Specifically, it examines the resolution of finding `R2-NEW-01` (Publisher role and RLS privilege divergence), role privilege boundaries, `NOBYPASSRLS` enforcement, and cross-tenant event processing.

### Key Evaluation Findings:
1. **Zero-Trust Role Hierarchy (Verified):** The dangerous shortcut in previous iterations where `outbox_publisher` was granted `BYPASSRLS` has been completely eliminated. All operational roles (`app_runtime`, `outbox_publisher`, `outbox_definer`, `audit_logger`, `app_readonly_rep`) are created with `NOBYPASSRLS` in C10 §4 (`[S1.2]`, lines 301–325).
2. **Privilege Demarcation (Verified):** `outbox_publisher` possesses zero direct table `SELECT`, `INSERT`, `UPDATE`, or `DELETE` grants on `outbox.outbox_events` (C10 §18, line 2865: `REVOKE ALL ON ALL TABLES IN SCHEMA outbox FROM outbox_publisher;`). Its access is strictly mediated through stored procedures.
3. **Critical Policy Interaction Defect Identified (`R2-RR-01`):** A subtle but critical policy collision exists in C10 §17.4 (`[S11.2]`, lines 2707–2718). While a permissive policy `outbox_definer_cross_tenant_access` is granted to `outbox_definer`, the co-existing restrictive policy `tenant_isolation_hard` is scoped `FOR ALL TO PUBLIC`. In PostgreSQL, `PUBLIC` includes `outbox_definer`, and restrictive policies are combined using logical `AND`. During background outbox claiming, `app.current_tenant_id` is unset (`require_tenant_id()` returns `NULL`), causing `tenant_isolation_hard` to fail-closed and filter out 100% of rows for `outbox_definer`. This prevents outbox event dispatching unless explicitly remediated.

---

## 2. Role Definition & Privilege Audit

### 2.1 Role Matrix Analysis (C10 §4 `[S1.2]`)

| Role Name | Login Allowed | Superuser | Bypass RLS | Target Connection Limit | Purpose |
|---|---|---|---|---|---|
| `app_migrator` | `YES` | `NO` | `YES` | 5 | DDL migrations, schema evolution, CI bootstrap runner |
| `app_runtime` | `YES` | `NO` | `NO` | 100 | Primary OLTP backend application pool |
| `app_readonly_rep` | `YES` | `NO` | `NO` | 50 | Read-only reporting, read replicas |
| `audit_logger` | `YES` | `NO` | `NO` | 20 | Dedicated async audit ingestion pipeline |
| `outbox_publisher` | `YES` | `NO` | `NO` | 20 | Outbox event polling and publishing worker daemon |
| `outbox_definer` | `NO` | `NO` | `NO` | 0 | Dedicated function owner for outbox claiming procedures |
| `rls_context_owner`| `NO` | `NO` | `NO` | 0 | Dedicated function owner for session binding procedures |

### 2.2 Privilege Grants Verification (C10 §18 `[S12.1]`, `[S12.2]`)
- **`app_runtime` Grants:**
  - `GRANT SELECT, INSERT, UPDATE ON ALL TABLES IN SCHEMA app TO app_runtime;` (line 2829).
  - `GRANT SELECT, INSERT ON ALL TABLES IN SCHEMA audit TO app_runtime;` (line 2831).
  - `GRANT SELECT, INSERT ON outbox.outbox_events TO app_runtime;` (line 2839).
  - `REVOKE DELETE, TRUNCATE ON ALL TABLES IN SCHEMA app, outbox, audit FROM app_runtime;` (line 2866).
  - **Verdict:** Strict soft-delete discipline is enforced at the DCL level. Hard deletion is structurally impossible for runtime application sessions.
- **`outbox_publisher` Grants:**
  - `GRANT USAGE ON SCHEMA outbox TO outbox_definer, outbox_publisher;` (line 2838).
  - `GRANT EXECUTE ON FUNCTION outbox.claim_batch(int, int) TO outbox_publisher;` (line 2847).
  - `GRANT EXECUTE ON FUNCTION outbox.mark_published(uuid, timestamptz, text, text) TO outbox_publisher;` (line 2848).
  - `GRANT EXECUTE ON FUNCTION outbox.fn_ensure_partitions(int) TO outbox_publisher;` (line 2849).
  - `GRANT EXECUTE ON FUNCTION outbox.fn_retire_old_partitions(int) TO outbox_publisher;` (line 2850).
  - `REVOKE ALL ON ALL TABLES IN SCHEMA outbox FROM outbox_publisher;` (line 2865).
  - **Verdict:** Least privilege principle is rigorously adhered to. The publisher cannot execute arbitrary queries against the outbox table.

---

## 3. Deep-Dive: PostgreSQL Policy Evaluation & Defect `R2-RR-01`

### 3.1 Policy Configuration in C10 §17.4 (`[S11.2]`)
Lines 2699–2719 define the RLS policies for `outbox.outbox_events`:
```sql
-- Permissive policy for OLTP runtime
EXECUTE format(
    'CREATE POLICY tenant_isolation_allow ON %I.%I '
    'AS PERMISSIVE FOR ALL TO app_runtime '
    'USING (tenant_id = app.require_tenant_id()) '
    'WITH CHECK (tenant_id = app.require_tenant_id())',
    r.table_schema, r.table_name);

-- Restrictive policy for PUBLIC
EXECUTE format(
    'CREATE POLICY tenant_isolation_hard ON %I.%I '
    'AS RESTRICTIVE FOR ALL TO PUBLIC '
    'USING (tenant_id = app.require_tenant_id()) '
    'WITH CHECK (tenant_id = app.require_tenant_id())',
    r.table_schema, r.table_name);

-- Permissive policy for outbox_definer
EXECUTE format(
    'CREATE POLICY outbox_definer_cross_tenant_access ON %I.%I '
    'AS PERMISSIVE FOR ALL TO outbox_definer '
    'USING (true) '
    'WITH CHECK (true)',
    r.table_schema, r.table_name);
```

### 3.2 Formal Analysis of Policy Interaction
According to PostgreSQL official documentation on Row Security:
> When multiple policies apply to a given query, they are combined using either `OR` (for permissive policies) or `AND` (for restrictive policies). A table can have both kinds of policies. A row is accessible if and only if **at least one permissive policy** passes AND **all restrictive policies** pass:
> `(Permissive_1 OR Permissive_2 OR ...) AND (Restrictive_1 AND Restrictive_2 AND ...)`

Let us trace execution when `outbox.claim_batch()` is invoked:
1. `outbox_publisher` connects and invokes `outbox.claim_batch()`.
2. Because `claim_batch` is declared `SECURITY DEFINER` and owned by `outbox_definer` (lines 2232, 2360), PostgreSQL switches execution context to `current_user = 'outbox_definer'`.
3. `outbox_events` has `FORCE ROW LEVEL SECURITY` enabled (line 2692).
4. `outbox_definer` has `NOBYPASSRLS` and does NOT own `outbox.outbox_events` (which is owned by `app_migrator`). Therefore, RLS is enforced against `outbox_definer`.
5. **Permissive Policy Check for `outbox_definer`:**
   - `tenant_isolation_allow` does not apply (targeted `TO app_runtime`).
   - `outbox_definer_cross_tenant_access` applies (`TO outbox_definer`) and evaluates to `true`.
   - Result of permissive policies: `true`.
6. **Restrictive Policy Check for `outbox_definer`:**
   - In PostgreSQL, `PUBLIC` represents the implicit group containing all database roles.
   - `tenant_isolation_hard` is defined `AS RESTRICTIVE FOR ALL TO PUBLIC`.
   - Therefore, `tenant_isolation_hard` applies directly to `outbox_definer`!
   - Its expression is `tenant_id = app.require_tenant_id()`.
   - In a background outbox polling daemon, no HTTP request or tenant session exists. Hence `current_setting('app.current_tenant_id', true)` is `NULL`.
   - `app.require_tenant_id()` returns `NULL` (line 483).
   - In SQL boolean logic, `tenant_id = NULL` evaluates to `UNKNOWN` (treated as `FALSE` by RLS).
7. **Combined Evaluation:**
   `Permissive (true) AND Restrictive (FALSE) ==> FALSE`.
8. **Runtime Consequence:**
   The `WITH next_batch AS (SELECT ... FROM outbox.outbox_events ...)` query in `outbox.claim_batch()` will return **0 rows**, even if millions of unprocessed events are pending. Outbox dispatching is completely paralyzed.

---

## 4. Remediation Architecture for `R2-RR-01`

To resolve `R2-RR-01` cleanly while maintaining the dual-policy defense-in-depth model and zero-trust `NOBYPASSRLS` isolation, one of two remediation patterns must be applied in C10 §17.4:

### Remediation Option A (Role-Targeted Restrictive Policy - Recommended):
Scope `tenant_isolation_hard` explicitly to the tenant-bound application roles rather than `PUBLIC`:
```sql
EXECUTE format(
    'CREATE POLICY tenant_isolation_hard ON %I.%I '
    'AS RESTRICTIVE FOR ALL TO app_runtime, app_readonly_rep '
    'USING (tenant_id = app.require_tenant_id()) '
    'WITH CHECK (tenant_id = app.require_tenant_id())',
    r.table_schema, r.table_name);
```

### Remediation Option B (Definer Exemption in Restrictive Policy):
Maintain `TO PUBLIC` but explicitly exempt `outbox_definer`:
```sql
EXECUTE format(
    'CREATE POLICY tenant_isolation_hard ON %I.%I '
    'AS RESTRICTIVE FOR ALL TO PUBLIC '
    'USING (current_user = ''outbox_definer'' OR tenant_id = app.require_tenant_id()) '
    'WITH CHECK (current_user = ''outbox_definer'' OR tenant_id = app.require_tenant_id())',
    r.table_schema, r.table_name);
```

Either option completely restores the functionality of `outbox.claim_batch` while ensuring that `app_runtime` cannot bypass tenant boundaries under any circumstances.

---

## 5. Security Slice Verdict

- **Role Definitions & NOBYPASSRLS:** `PASS`
- **Privilege Separation & Revokes:** `PASS`
- **Application RLS Isolation (`app.*`):** `PASS`
- **Audit RLS Isolation (`audit.*`):** `PASS`
- **Outbox Background Claiming RLS Interaction:** `CONDITIONAL PASS` (Subject to remediation of `R2-RR-01`).
- **Overall Security Slice Verdict:** **CONDITIONAL PASS**
