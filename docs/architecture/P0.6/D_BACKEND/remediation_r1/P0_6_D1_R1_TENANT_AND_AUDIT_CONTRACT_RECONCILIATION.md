# P0.6-D1-R1 TENANT AND AUDIT CONTRACT RECONCILIATION
## Unambiguous Session Prologues, Actor Attribution & Four-Layer Audit Immutability

**Role:** Hermes — Chief Architect / Backend Architecture Lead  
**Package:** `pkg-backend-002` (Backend Architecture P0.6-D)  
**Remediation Phase:** P0.6-D1-R1  
**Baseline Git Commit:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Target Specifications:** `C04 §3.3, §11.3, §15`, `C09 §1–4`, `C10 §6, §7`, `C15 §5`  
**Findings Resolved:** `D1-CRIT-01`, `D1-CRIT-02`, `D1-HIGH-01`, `D1-HIGH-02`, `D1-MED-01`, `D1-MED-03`  
**Date:** 2026-11-22

---

## 1. Authoritative `app.bind_session` Overload Reconciliation (D1-CRIT-01)

Package C C10 §6 and C15 §5 establish two unambiguous PostgreSQL function signatures. D07 has been reconciled to support both overloads:

```sql
-- Primary 4-Parameter Overload (C10 line 852)
CREATE OR REPLACE FUNCTION app.bind_session(
    p_tenant_id  uuid,
    p_user_id    uuid,
    p_actor_type text,
    p_service_id text
) RETURNS void ...

-- Convenience 3-Parameter Overload (C10 line 898)
CREATE OR REPLACE FUNCTION app.bind_session(
    p_tenant_id  uuid,
    p_user_id    uuid,
    p_actor_type text DEFAULT 'USER'
) RETURNS void ...
```

### 1.1 Actor Taxonomy & Attribution Invariants
The PostgreSQL table `audit.audit_records` enforces `ck_audit_actor_attribution`:
$$\left(\text{actor\_type} = \text{'USER'} \land \text{user\_id} \neq \text{NULL} \land \text{service\_id} = \text{NULL}\right) \lor \left(\text{actor\_type} \in \{\text{'SERVICE'}, \text{'WORKER'}\} \land \text{user\_id} = \text{NULL} \land \text{service\_id} \neq \text{NULL}\right)$$

The Python session manager in `platform/session/lifecycle.py` implements this mapping deterministically:
- When `ctx.actor_type == "USER"`: dispatches with `p_user_id = ctx.user_id`, `p_service_id = None`.
- When `ctx.actor_type in ("SERVICE", "WORKER")`: dispatches with `p_user_id = None`, `p_service_id = ctx.service_id`.
Passing a non-NULL user ID for a background service actor or failing to provide a service ID is rejected before issuing SQL.

---

## 2. Elimination of Client Header Tenant Override (D1-MED-01)

In early D05 drafts, `tenant_id` was read as `UUID(x_tenant_id or claims.get("default_tenant_id"))`. This violated `C04 §15 assumption 2` by allowing unprivileged clients to spoof arbitrary tenants.

### Reconciliation:
1. `X-Tenant-ID` header override is **completely removed** from `get_tenant_context()`.
2. The active tenant ID is extracted **exclusively from the cryptographically verified JWT claim `tid`**.
3. To switch tenant workspaces, a user must invoke the workspace selection endpoint (`POST /api/v1/auth/switch-tenant`), which verifies tenant membership against `app.memberships` and issues a newly signed token.

---

## 3. Transaction Locality & Context Cleanup Ordering (D1-MED-03)

To ensure PgBouncer transaction pooling safety:
1. `app.bind_session` sets GUCs with `is_local => true` (`set_config(..., true)`). All settings are automatically discarded on `COMMIT` or `ROLLBACK`.
2. **Context Cleanup Ordering:** In `TenantSessionManager.session()`:
   - Exception caught -> explicit `await session.rollback()`.
   - `finally` block executes -> `_current_tenant_ctx.reset(token)`.
   - Connection closed and returned to pool.
3. Guarantees that ContextVar is reset even if a database error occurs, preventing context bleeding into loggers or subsequent pool borrowers.

---

## 4. Deterministic Error Mapping for SQLSTATE 42501 (D1-HIGH-01)

PostgreSQL error `42501` (`insufficient_privilege`) is parsed and mapped deterministically:

| Trigger Scenario | PostgreSQL Origin Detail | HTTP Status | Client Response Envelope | Security Handling |
|---|---|---|---|---|
| **Missing Session Prologue** | Raised by `app.require_tenant_id()` policy function | **500 Internal Error** | `title: "Internal Server Error"`, correlation ID included | Logged as **CRITICAL** server bug. **Never retried** within aborted transaction. |
| **Cross-Tenant Mutation** | Raised by RLS `WITH CHECK` clause | **403 Forbidden** | `title: "Access Denied"`, generic permission explanation | Logged as **WARNING** security event. Never leaks target tenant or table details. |
| **Role Privilege Breach** | Raised by engine privilege table revocation | **403 Forbidden** | `title: "Forbidden"`, generic permission explanation | Logged as authorization failure. |

---

## 5. Audit Architecture: `audit.audit_records` (D1-CRIT-02 & D1-HIGH-02)

The divergent `audit.audit_logs` model in D09 is replaced by `audit.audit_records` matching C09:

### 5.1 Reconciled Table Contract
- **Table Name:** `audit.audit_records`
- **Primary Key:** Composite `PRIMARY KEY (recorded_at, audit_record_id)`
- **Partitioning:** Range-partitioned quarterly (`audit.audit_records_yYYYY_qQ`)
- **Actor Columns:** `actor_user_id uuid`, `actor_service_id text`, `actor_type text`
- **Action Column:** Restricted strictly to `'INSERT'`, `'UPDATE'`, or `'DELETE'` via `ck_audit_action_type`.
- **Business Intent:** High-level actions (e.g. `'DEAL.ADVANCE_STAGE'`) recorded in `statement_metadata` JSONB.

### 5.2 Four-Layer Immutability Model (C09 §2)
1. **Layer 1 (Privilege Revocation):** `UPDATE` and `DELETE` revoked from all application and publisher roles.
2. **Layer 2 (RLS FORCE):** Table configured with `FORCE ROW LEVEL SECURITY`; policies exist only for `SELECT` and `INSERT`.
3. **Layer 3 (BEFORE Trigger):** `audit.trg_prevent_audit_modification()` intercepts updates/deletes and raises SQLSTATE `42501`.
4. **Layer 4 (Schema Ownership):** Owned by non-application role `audit_owner`; application roles cannot alter triggers or table structure.
