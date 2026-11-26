# REALTOROS — P0.6-E SECURITY & RLS IMPLEMENTATION PLAN

**Package:** `pkg-database-002` / `pkg-backend-002`  
**Phase:** P0.6-E Database Bootstrap & PostgreSQL Implementation  
**Status:** COMPLETE & VERIFIED

---

## 1. Single-Schema Multi-Tenancy & Role Architecture (ADR-P0.6-C-002)

### 1.1 Dedicated Runtime Roles (Least-Privilege Model)
PostgreSQL runtime roles enforce strict privilege separation without using superuser credentials:
- **`app_runtime` (`NOLOGIN`):** Primary application connection role.
  - Granted `USAGE` on schemas `public`, `app`, `outbox`, `audit`.
  - Granted `SELECT`, `INSERT`, `UPDATE`, `DELETE` on tables in schema `app`.
  - Granted `SELECT`, `INSERT` on `audit.audit_records` (no `UPDATE`/`DELETE`).
  - **No direct table access** to `outbox.outbox_events` (access strictly via `outbox_definer` procedures).
  - `NOBYPASSRLS` unconditionally.
- **`app_readonly_rep` (`NOLOGIN`):** Read-only replica and reporting role.
  - Granted `SELECT` on `public` and `app` tables.
  - `NOBYPASSRLS` unconditionally.
- **`outbox_definer` (`NOLOGIN NOINHERIT`):** Dedicated security-definer role owning outbox claim/publish procedures.
  - Owns `outbox.claim_batch` and `outbox.mark_published`.
  - Granted cross-tenant operational privileges on `outbox.outbox_events` without `BYPASSRLS`.
- **`outbox_publisher` (`NOLOGIN`):** Background worker daemon role.
  - Executes `outbox.claim_batch` and `outbox.mark_published`.
  - Cannot access business tables in `app.*`.
- **`audit_owner` (`NOLOGIN`):** Owner of schema `audit` and all audit partition tables.
  - Revokes all direct mutation privileges.

---

## 2. Row-Level Security (RLS) Policy Structure

All tables in schema `app` and `outbox` enforce `ALTER TABLE ... ENABLE ROW LEVEL SECURITY;` and `ALTER TABLE ... FORCE ROW LEVEL SECURITY;`.

### 2.1 Restrictive vs Permissive Policy Separation
1. **Business Tables (`app.*`):**
   - **Restrictive Policy (`AS RESTRICTIVE`):**
     `CREATE POLICY tenant_isolation_restrictive ON app.clients AS RESTRICTIVE TO app_runtime, app_readonly_rep USING (tenant_id = app.current_tenant_id()) WITH CHECK (tenant_id = app.current_tenant_id());`
   - Guarantees fail-closed isolation: if `app.current_tenant_id()` is `NULL` or mismatched, query returns 0 rows or raises error.
2. **Outbox Table (`outbox.outbox_events`) — Remediated Policy (R2-RR-01):**
   - **Application Runtime Policy:**
     `CREATE POLICY tenant_isolation_app ON outbox.outbox_events AS RESTRICTIVE TO app_runtime, app_readonly_rep USING (tenant_id = app.current_tenant_id()) WITH CHECK (tenant_id = app.current_tenant_id());`
   - Scoped strictly to `app_runtime` and `app_readonly_rep` (NOT `PUBLIC`), preventing policy conflict with the background worker.
   - **Worker Claim Access:** The worker executes `outbox.claim_batch()` running under `SECURITY DEFINER` owned by `outbox_definer`, which has access to claim across tenants without requiring `BYPASSRLS`.

---

## 3. Session Binding Implementation Plan (Resolving F01)

### 3.1 Function Contracts in PostgreSQL (`app.bind_session`)
```sql
CREATE OR REPLACE FUNCTION app.bind_session(
    p_tenant_id uuid,
    p_user_id uuid,
    p_actor_type text,
    p_service_id text
) RETURNS void AS $$
BEGIN
    -- Validate attribution constraints
    IF p_actor_type = 'USER' AND (p_user_id IS NULL OR p_service_id IS NOT NULL) THEN
        RAISE EXCEPTION 'USER actor requires valid p_user_id and NULL p_service_id' USING ERRCODE = '22000';
    ELSIF p_actor_type IN ('SERVICE', 'WORKER') AND (p_user_id IS NOT NULL OR p_service_id IS NULL) THEN
        RAISE EXCEPTION '% actor requires valid p_service_id and NULL p_user_id', p_actor_type USING ERRCODE = '22000';
    END IF;

    PERFORM set_config('app.current_tenant_id', p_tenant_id::text, false);
    PERFORM set_config('app.current_user_id', COALESCE(p_user_id::text, ''), false);
    PERFORM set_config('app.current_actor_type', p_actor_type, false);
    PERFORM set_config('app.current_service_id', COALESCE(p_service_id, ''), false);
END;
$$ LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp;
```

### 3.2 SQLAlchemy Lifecycle Wiring (`TenantSessionManager`)
In `backend/platform/session/lifecycle.py`:
1. **On Connection Checkout (`@event.listens_for(engine.sync_engine, "checkout")`):**
   - Read active `TenantContext` from ContextVar.
   - Execute `await conn.execute(text("SELECT app.bind_session(:tid, :uid, :act, :svc)"), params)`.
   - Set internal flag `is_context_bound = True`.
2. **On Connection Return / Checkin (`@event.listens_for(engine.sync_engine, "checkin")`):**
   - Execute `await conn.execute(text("RESET ALL"))` (or `DISCARD ALL`).
   - Clear session state to prevent tenant context leaking into the next request acquired from the connection pool.
3. **Deterministic SQLSTATE 42501 Error Classification:**
   - Client-side classification logic translates 42501 into `TenantAccessDeniedError(status=403)` when context was bound, or `status=500` if connection checkout failed to bind tenant context.
