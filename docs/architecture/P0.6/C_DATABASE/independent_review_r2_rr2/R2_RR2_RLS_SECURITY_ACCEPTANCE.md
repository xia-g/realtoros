# R2-RR2 Independent Review Deliverable A: RLS Policy Correction & Worker Isolation Acceptance

**Task ID:** `p0-6-c-r2-rr2`  
**Review Target:** `docs/architecture/P0.6/C_DATABASE/C10_BOOTSTRAP_AND_INITIALIZATION_ARCHITECTURE.md` (§17.4) and `R2_R2_RLS_POLICY_ANALYSIS.md`  
**Reviewer:** Antigravity — Independent Principal Architect / Database Security Reviewer / Technical Acceptance Authority  
**Evaluation Scope:** Verification of finding `R2-RR-01` remediation, PostgreSQL policy combination mechanics, zero-trust role boundaries, and cross-tenant event processing.

---

## 1. Executive Summary

This deliverable provides the independent technical security acceptance review of Hermes' remediation for finding `R2-RR-01`. Antigravity performed a comprehensive static inspection of the updated DDL in C10 §17.4, the stored procedure `outbox.claim_batch()`, role configurations in §4, and privilege grants in §18.

### Independent Review Determination:
1. **Finding `R2-RR-01` is FULLY RESOLVED in specification:** The restrictive policy `tenant_isolation_hard` on `outbox.outbox_events` is now scoped strictly to `app_runtime, app_readonly_rep` (C10 line 2708). It no longer targets `PUBLIC`.
2. **Zero-Trust Invariant Upheld:** No role (`app_runtime`, `app_readonly_rep`, `outbox_publisher`, `outbox_definer`, `audit_logger`) holds `BYPASSRLS`.
3. **Queue Polling Unblocked:** `outbox_definer` is subject only to its dedicated permissive policy `outbox_definer_cross_tenant_access`. Background workers operating without an active tenant session (`app.require_tenant_id()` returning `NULL`) can successfully claim pending events across all tenants in chronological sequence without policy collision.
4. **Tenant Isolation Uncompromised:** Application roles cannot access `outbox.outbox_events` across tenant boundaries under any circumstances.

---

## 2. Independent Verification of the 12 Architecture Criteria

| # | Architecture Criterion | Inspected Implementation in C10 | Independent Technical Verification | Verdict |
|---|---|---|---|---|
| 1 | `tenant_isolation_hard` role scoping | C10 §17.4 lines 2706–2711: `CREATE POLICY tenant_isolation_hard ON %I.%I AS RESTRICTIVE FOR ALL TO app_runtime, app_readonly_rep USING (tenant_id = app.require_tenant_id()) WITH CHECK (tenant_id = app.require_tenant_id())` | Scoped strictly to application roles. Does not apply to `PUBLIC` or `outbox_definer`. | **PASS** |
| 2 | `tenant_isolation_allow` role scoping | C10 §17.4 lines 2699–2704: `CREATE POLICY tenant_isolation_allow ON %I.%I AS PERMISSIVE FOR ALL TO app_runtime, app_readonly_rep USING (tenant_id = app.require_tenant_id()) WITH CHECK (tenant_id = app.require_tenant_id())` | Matches restrictive policy scope exactly. Prevents unauthenticated runtime queries. | **PASS** |
| 3 | `outbox_definer_cross_tenant_access` scoping | C10 §17.4 lines 2713–2718: `CREATE POLICY outbox_definer_cross_tenant_access ON %I.%I AS PERMISSIVE FOR ALL TO outbox_definer USING (true) WITH CHECK (true)` | Scoped strictly to `outbox_definer`. Application roles cannot match this permissive policy. | **PASS** |
| 4 | `outbox_definer` role configuration | C10 §4 line 311: `CREATE ROLE outbox_definer WITH NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;` | Verified `NOLOGIN` (cannot be authenticated via network) and `NOBYPASSRLS` (zero-trust enforced). | **PASS** |
| 5 | Procedure definer context & ownership | C10 §8 line 2232: `SECURITY DEFINER`; line 2360: `ALTER FUNCTION outbox.claim_batch(int, int) OWNER TO outbox_definer;` | Guaranteed context switch to `outbox_definer` during execution. | **PASS** |
| 6 | Function search path security | C10 §8 line 2233: `SET search_path = pg_catalog, pg_temp;` | Prevents search-path hijacking attacks during elevated execution. | **PASS** |
| 7 | Compatibility with `FORCE RLS` | C10 §17.4 line 2692: `ALTER TABLE %I.%I FORCE ROW LEVEL SECURITY` | `FORCE RLS` ensures all non-bypassing queries evaluate policies. `outbox_definer` evaluates its permissive policy `USING (true)` and succeeds. | **PASS** |
| 8 | Absence of other restrictive policies | System-wide search of schema `outbox` | No other restrictive policy targets `outbox_definer`. | **PASS** |
| 9 | Prevention of application role cross-tenant leaks | Evaluated PostgreSQL policy combination: `(Allow) AND (Hard)` | Both policies enforce `tenant_id = app.require_tenant_id()`. An application query cannot see rows belonging to another tenant. | **PASS** |
| 10 | `outbox_publisher` privilege boundary | C10 §18 line 2865: `REVOKE ALL ON ALL TABLES IN SCHEMA outbox FROM outbox_publisher;` | Verified least privilege. Publisher cannot execute raw `SELECT`/`UPDATE`/`DELETE` on outbox relations. | **PASS** |
| 11 | Tenant-free background worker operation | Traced query inside `outbox.claim_batch()` | Operates cleanly when `app.current_tenant_id` is null. `ORDER BY occurred_at LIMIT p_batch_size FOR UPDATE SKIP LOCKED` claims globally. | **PASS** |
| 12 | Concurrency, lease & retry coherence | C10 §8 lines 2247–2267 | CTE uses `FOR UPDATE SKIP LOCKED`, sets `status = 'PROCESSING'`, `locked_until = clock_timestamp() + make_interval(secs => p_lease_seconds)`. Prevents duplicate processing. | **PASS** |

---

## 3. Formal Analysis of PostgreSQL Policy Combination

Under PostgreSQL's row-security subsystem, policy evaluation for role $R$ on relation $T$ is defined as:
$$\text{RowPermitted}(R, T) = \left( \bigvee_{p \in \text{Permissive}(R, T)} \text{Qual}(p) \right) \land \left( \bigwedge_{r \in \text{Restrictive}(R, T)} \text{Qual}(r) \right)$$

### Case 1: `outbox_definer` executing `outbox.claim_batch()`
- $\text{Permissive}(\text{outbox\_definer}, \text{outbox\_events}) = \{ \text{outbox\_definer\_cross\_tenant\_access} \}$ where $\text{Qual} = \text{TRUE}$.
- $\text{Restrictive}(\text{outbox\_definer}, \text{outbox\_events}) = \emptyset$ (because `tenant_isolation_hard` targets only `app_runtime, app_readonly_rep`).
- Evaluation: $\text{TRUE} \land \text{TRUE} \equiv \mathbf{TRUE}$.
- **Result:** Background worker daemon claims events globally across all tenants without impediment.

### Case 2: `app_runtime` executing transactional queries
- $\text{Permissive}(\text{app\_runtime}, \text{outbox\_events}) = \{ \text{tenant\_isolation\_allow} \}$ where $\text{Qual} = (\text{tenant\_id} = \text{require\_tenant\_id}())$.
- $\text{Restrictive}(\text{app\_runtime}, \text{outbox\_events}) = \{ \text{tenant\_isolation\_hard} \}$ where $\text{Qual} = (\text{tenant\_id} = \text{require\_tenant\_id}())$.
- Evaluation: $(\text{tenant\_id} = \text{require\_tenant\_id}()) \land (\text{tenant\_id} = \text{require\_tenant\_id}()) \equiv \mathbf{\text{tenant\_id} = \text{require\_tenant\_id}()}$.
- **Result:** Dual-policy fail-closed tenant isolation is strictly enforced.

---

## 4. Slice Verdict

**Slice A Verdict: PASS**  
Finding `R2-RR-01` is completely and authoritatively resolved. The security and concurrency model of the transactional outbox satisfies all requirements of ADR-P0.6-C-002, ADR-P0.6-C-005, and RP-017.
