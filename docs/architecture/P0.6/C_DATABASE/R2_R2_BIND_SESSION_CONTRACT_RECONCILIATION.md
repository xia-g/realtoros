# R2-R2 Remediation Deliverable: `app.bind_session` Contract & Signature Reconciliation

**Task ID:** `p0-6-c-r2-r2`  
**Author:** Hermes — Chief Architect / Database Architecture Coordinator  
**Target:** Reconcile `app.bind_session` function signatures across C04, C15, and C10.  
**Authoritative References:** C04 §3.3, C15 §5, C10 §6, C10 §18

---

## 1. Discrepancy & Overload Analysis

In earlier reviews and remediation reports, differing statements appeared regarding the overload structure of `app.bind_session`:
- Some reports stated that `app.bind_session` had a **4-argument and 3-argument overload**.
- Other reports stated that `app.bind_session` had a **4-argument and 2-argument overload**.

### Root Cause in Previous C10 DDL:
In C10 (lines 417–468):
1. The primary function had 4 parameters, with default values on parameters 3 and 4:
   ```sql
   CREATE OR REPLACE FUNCTION app.bind_session(
       p_tenant_id  uuid,
       p_user_id    uuid,
       p_actor_type text DEFAULT 'USER',
       p_service_id text DEFAULT NULL
   )
   ```
2. A separate wrapper function had 3 parameters without defaults:
   ```sql
   CREATE OR REPLACE FUNCTION app.bind_session(
       p_tenant_id  uuid,
       p_user_id    uuid,
       p_actor_type text
   )
   ```

### The PostgreSQL Ambiguity Defect:
In PostgreSQL, having both signatures above creates a catastrophic calling ambiguity:
- If a caller executes `SELECT app.bind_session('...'::uuid, '...'::uuid, 'USER');`, PostgreSQL cannot determine whether to invoke:
  - The 3-parameter function `(uuid, uuid, text)`, OR
  - The 4-parameter function `(uuid, uuid, text, text)` with its 4th argument defaulted!
- This causes PostgreSQL to throw:
  `ERROR: function app.bind_session(uuid, uuid, text) is not unique / ambiguous function call`.

---

## 2. Authoritative Contract Comparison

| Architecture Artifact | Specified Signature | Parameter Count | Defaults | Execution Role | Purpose |
|---|---|---|---|---|---|
| **C04 §3.3** (Tenancy Architecture) | `app.bind_session(p_tenant_id uuid, p_user_id uuid, p_actor_type text DEFAULT 'USER')` | 3 | `p_actor_type = 'USER'` | `SECURITY INVOKER` | Mandatory transactional prologue for application sessions. |
| **C15 §5** (Package D Handoff) | `app.bind_session(tenant, user, actor_type)` | 3 | None (documented convention) | `SECURITY INVOKER` | Backend application pool prologue contract. |
| **C10 §6** (Remediated Target) | Primary: `app.bind_session(uuid, uuid, text, text)`<br/>Overload: `app.bind_session(uuid, uuid, text DEFAULT 'USER')` | 4<br/>3 | Primary: None<br/>Overload: `'USER'` | `SECURITY INVOKER` | Supports both standard 2/3-arg calls and service/worker 4-arg calls without ambiguity. |

---

## 3. Remediated Clean Overload Specification

In C10 §6, the function definitions are restructured to be strictly unambiguous in PostgreSQL:

```sql
-- [S4.0] Primary 4-argument implementation: No default values.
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

-- Normative C04 §3.3 overload: accepts 3 arguments or 2 arguments (via default 'USER').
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
```

---

## 4. Unambiguous Resolution Proof

With this structure:
1. **4-Argument Invocation (`SERVICE` or `WORKER`):**
   `SELECT app.bind_session(t_id, u_id, 'SERVICE', 'worker-queue-01');`
   -> Resolves exclusively to the 4-parameter function.
2. **3-Argument Invocation (Normative C04 / C15):**
   `SELECT app.bind_session(t_id, u_id, 'USER');`
   -> Resolves exclusively to the 3-parameter function (the 4-param function has no defaults and cannot match 3 args).
3. **2-Argument Invocation (Convenience User Session):**
   `SELECT app.bind_session(t_id, u_id);`
   -> Resolves exclusively to the 3-parameter function using `p_actor_type DEFAULT 'USER'`.

### Privilege Grants Alignment (C10 §18 lines 2869–2872):
```sql
REVOKE ALL ON FUNCTION app.bind_session(uuid, uuid, text, text) FROM PUBLIC;
REVOKE ALL ON FUNCTION app.bind_session(uuid, uuid, text)       FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.bind_session(uuid, uuid, text, text) TO app_runtime;
GRANT EXECUTE ON FUNCTION app.bind_session(uuid, uuid, text)       TO app_runtime;
```
Both function signatures are explicitly authorized to `app_runtime`.

---

## 5. Conclusion

The discrepancy is resolved. The system provides two complementary, non-colliding signatures that cleanly satisfy the normative 3-argument contract of C04 and C15, provide a convenient 2-argument default for standard user sessions, and support 4-argument service/worker attribution.
