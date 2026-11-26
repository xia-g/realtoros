# REALTOROS — P0.6-D2 Security and Tenancy Review

**Task:** `p0-6-d2-ar1`  
**Package:** `pkg-backend-002`  
**Date:** 2026-11-23  
**Role:** Antigravity — Independent Acceptance Authority / Security Reviewer

---

## 1. EXECUTIVE SUMMARY

Security and tenant isolation are **correctly implemented at the application boundary** but **not enforced at the PostgreSQL level**. JWT verification, tenant context derivation from `tid`, RBAC, actor attribution, and the `bind_session` contract are all correctly specified. However, `bind_session` SQL execution is commented out, and no RLS policies exist in code. All security enforcement is application-side only.

---

## 2. JWT SIGNATURE AND CLAIM VERIFICATION

**File:** `backend/platform/auth/token.py`

| Aspect | Status | Evidence |
|--------|--------|----------|
| HMAC-SHA256 signing | IMPLEMENTED | token.py:34 (`hmac.new(..., hashlib.sha256)`) |
| Constant-time signature comparison | IMPLEMENTED | token.py:66 (`hmac.compare_digest`) |
| Token structure validation (3 parts) | IMPLEMENTED | token.py:49-50 |
| Base64 padding handling | IMPLEMENTED | token.py:59-64, 70-75 |
| Expiration check | IMPLEMENTED | token.py:78-80 |
| Claim extraction (tid, sub, actor_type, service_id, scopes) | IMPLEMENTED | dependencies.py:28-57 |
| Secret key | WEAK — hardcoded dev secret | token.py:11 (`JWT_SECRET_KEY = "realtoros-dev-insecure-secret-key-change-in-production"`) |

**Assessment:** Cryptographic verification is correctly implemented. The secret key is a hardcoded development value — a production concern, not an architectural defect within D2 scope.

---

## 3. TENANT IDENTITY DERIVATION

**File:** `backend/platform/session/dependencies.py`

| Requirement | Status | Evidence |
|-------------|--------|----------|
| Tenant from verified `tid` claim only | IMPLEMENTED | dependencies.py:28-38 |
| No `X-Tenant-ID` header override | IMPLEMENTED | Docstring D1-MED-01 (line 14-16); no header read |
| Missing `tid` → 401 | IMPLEMENTED | dependencies.py:30-33 |
| Invalid `tid` UUID → 401 | IMPLEMENTED | dependencies.py:37-38 |
| `sub` parsed only for USER actor | IMPLEMENTED | dependencies.py:45-49 |
| `service_id` only for SERVICE/WORKER | IMPLEMENTED | dependencies.py:42-43, 55 |

**Assessment:** Tenant identity is derived exclusively from the verified JWT `tid` claim. No client header override path exists.

---

## 4. ACTOR ATTRIBUTION (USER vs SERVICE vs WORKER)

**File:** `backend/platform/session/context.py:16-30`

| Rule | Status | Evidence |
|------|--------|----------|
| USER: requires user_id, service_id MUST be NULL | IMPLEMENTED | context.py:23-25 |
| SERVICE/WORKER: requires service_id, user_id MUST be NULL | IMPLEMENTED | context.py:26-28 |
| Invalid actor_type → ValueError | IMPLEMENTED | context.py:29-30 |
| Validation called in get_tenant_context | IMPLEMENTED | dependencies.py:59-62 |
| Validation called in TenantSessionManager.session | IMPLEMENTED | lifecycle.py:30 |

**Assessment:** Four-parameter actor attribution is correctly enforced. USER vs SERVICE/WORKER separation is strict.

---

## 5. FOUR-PARAMETER `bind_session` CONTRACT

**File:** `backend/platform/session/lifecycle.py:39-46`

```python
bind_params = {
    "tenant_id": str(ctx.tenant_id),
    "user_id": str(ctx.user_id) if ctx.actor_type == "USER" else None,
    "actor_type": ctx.actor_type,
    "service_id": ctx.service_id if ctx.actor_type in ("SERVICE", "WORKER") else None,
}
# await session.execute(text("SELECT app.bind_session(:tenant_id, :user_id, :actor_type, :service_id)"), bind_params)
```

| Requirement | Status | Evidence |
|-------------|--------|----------|
| Four parameters defined | IMPLEMENTED (parameter dict) | lifecycle.py:39-44 |
| SQL execution | NOT EXECUTED | lifecycle.py:46 — commented out |
| user_id NULL for non-USER | IMPLEMENTED | lifecycle.py:41 |
| service_id NULL for non-SERVICE/WORKER | IMPLEMENTED | lifecycle.py:43 |

**Critical Finding:** The `app.bind_session` SQL is **commented out**. Tenant context is never sent to PostgreSQL. RLS policies cannot function without this prologue executing on every session.

---

## 6. SERVICE ID PROPAGATION

| Path | Status | Evidence |
|------|--------|----------|
| JWT `service_id` claim → TenantContext | IMPLEMENTED | dependencies.py:42-43 |
| TenantContext.service_id → bind_params | IMPLEMENTED | lifecycle.py:43 |
| TenantContext.service_id → audit actor_service_id | IMPLEMENTED | audit/recorder.py:57 |
| TenantContext.service_id → AgentActionApproval.agent_session_id | IMPLEMENTED | ai_orchestration_service.py:45 |

**Assessment:** service_id is correctly propagated through the context chain.

---

## 7. CONTEXTVAR LIFECYCLE AND CLEANUP

**File:** `backend/platform/session/context.py:33-40`, `backend/platform/session/lifecycle.py:31,56-58`

| Requirement | Status | Evidence |
|-------------|--------|----------|
| ContextVar set on session entry | IMPLEMENTED | lifecycle.py:31 (`_current_tenant_ctx.set(ctx)`) |
| ContextVar reset on exit | IMPLEMENTED | lifecycle.py:57-58 (`_current_tenant_ctx.reset(token)`) |
| Reset in finally block (guaranteed) | IMPLEMENTED | lifecycle.py:56 (`finally:`) |
| Reset after commit/rollback | IMPLEMENTED | finally block runs after try/except |

**Assessment:** ContextVar lifecycle is correct with guaranteed cleanup in a finally block.

---

## 8. 42501 MISSING-CONTEXT vs CROSS-TENANT DISTINCTION

**File:** `backend/platform/session/lifecycle.py:61-72`

| Scenario | Status | Evidence |
|----------|--------|----------|
| SQLSTATE 42501 + "require_tenant_id" → MissingTenantContextError | IMPLEMENTED | lifecycle.py:67-69 |
| SQLSTATE 42501 + other → TenantAccessDeniedError | IMPLEMENTED | lifecycle.py:71-72 |
| "insufficient_privilege" → TenantAccessDeniedError | IMPLEMENTED | lifecycle.py:66 |

**Assessment:** Classification logic is correct. However, this is client-side classification of SQL errors that PostgreSQL would raise — no actual database generates these errors in the current implementation.

---

## 9. RBAC AUTHORIZATION

**File:** `backend/platform/auth/rbac.py`

| Feature | Status | Evidence |
|---------|--------|----------|
| require_scope(ctx, scope) | IMPLEMENTED | rbac.py:11-14 |
| require_any_scope(ctx, scopes) | IMPLEMENTED | rbac.py:17-23 |
| "*" wildcard scope | IMPLEMENTED | rbac.py:13, 20-21 |

**Gap:** RBACEvaluator is defined but **not called from any route dependency**. Routes use `get_tenant_context` for auth but do not call `RBACEvaluator.require_scope()`. Authorization is authentication-only; scope-based RBAC is not enforced at the route level.

---

## 10. AUTHENTICATION FAILURE HANDLING

**File:** `backend/platform/errors/base.py`, `backend/platform/errors/handlers.py`

| Scenario | Status | Evidence |
|----------|--------|----------|
| Missing Bearer header → 401 | IMPLEMENTED | dependencies.py:19-23 |
| Invalid token signature → AuthenticationError → 401 | IMPLEMENTED | token.py:66-67 |
| Expired token → 401 | IMPLEMENTED | token.py:79-80 |
| Invalid actor attribution → 401 | IMPLEMENTED | dependencies.py:60-62 |
| RFC 7807 problem details | IMPLEMENTED | errors/handlers.py |

**Assessment:** Authentication failures are correctly handled with proper HTTP status codes and error bodies.

---

## 11. SECRET ENCRYPTION AND KEY HANDLING

**File:** `backend/platform/auth/secrets.py`

| Aspect | Status | Evidence |
|--------|--------|----------|
| Envelope encryption pattern | IMPLEMENTED (simulated) | secrets.py:17-23 |
| Tenant-scoped payload | IMPLEMENTED | secrets.py:20 (`f"{tenant_id}:{plaintext}"`) |
| Cross-tenant decryption rejected | IMPLEMENTED | secrets.py:33-35 |
| Master KEK | HARDCODED dev value | secrets.py:14 (`"realtoros-master-kek-32-bytes-long!"`) |
| No plaintext secrets in logs | IMPLEMENTED | secrets.py:20 (payload is b64-encoded, not logged) |

**Assessment:** Envelope encryption pattern is correct but uses hardcoded dev KEK. No production KMS integration.

---

## 12. NO SECRETS IN LOGS

**Verified:** `backend/platform/auth/secrets.py` never logs plaintext. `backend/platform/audit/recorder.py:26-35` logs audit metadata but not secret values. JWT tokens are not logged.

---

## 13. APPLICATION-CODE vs POSTGRESQL ENFORCEMENT

| Guarantee | Enforced in App Code? | Enforced in PostgreSQL? |
|-----------|----------------------|------------------------|
| JWT verification | YES | N/A |
| Tenant from `tid` only | YES | N/A |
| No X-Tenant-ID override | YES | N/A |
| Actor attribution (USER/SERVICE) | YES | N/A (no DB constraint) |
| bind_session execution | NO (commented out) | NO |
| RLS tenant isolation | NO | NO |
| 42501 classification | YES (client-side) | NO (no DB raises it) |
| RBAC scope enforcement | NO (defined, not called) | NO |
| Secret encryption | YES (simulated) | NO |
| Audit immutability | YES (simulated) | NO |

---

## 14. FINDINGS

| ID | Severity | File:Line | Observed | Expected | Impact | Correction |
|----|----------|-----------|----------|----------|--------|------------|
| P0.6-D2-S01 | HIGH | backend/platform/session/lifecycle.py:46 | `app.bind_session` SQL commented out | Execute four-parameter bind_session on every session | Tenant context never reaches PostgreSQL; RLS non-functional | Uncomment and implement bind_session (Phase E) |
| P0.6-D2-S02 | HIGH | backend/platform/auth/rbac.py | RBACEvaluator defined but not called from routes | Call require_scope/require_any_scope in route dependencies | No scope-based authorization at route level | Wire RBAC into route dependencies |
| P0.6-D2-S03 | MEDIUM | backend/platform/auth/token.py:11 | Hardcoded dev JWT secret | Production key from env/KMS | Secret exposure risk | Replace with env-provided key |
| P0.6-D2-S04 | MEDIUM | backend/platform/auth/secrets.py:14 | Hardcoded mock KEK | Real KMS integration | Integration credentials weakly protected | Implement real KEK (Phase E) |
| P0.6-D2-S05 | MEDIUM | backend/platform/session/lifecycle.py:61-72 | SQLSTATE 42501 classification is client-side only | PostgreSQL RLS must actually raise 42501 | Classification unverified without DB | Implement RLS + bind_session (Phase E) |

**Note:** RLS enforcement cannot be verified — no database connection is permitted and no RLS policies exist in code. Reported as unverified capability, not defect.

---

## 15. CONCLUSION

Tenant isolation is correctly implemented at the application boundary:
- Tenant derived exclusively from verified `tid` (no header override)
- USER vs SERVICE/WORKER attribution strictly enforced
- Four-parameter bind_session contract correctly defined
- ContextVar lifecycle with guaranteed cleanup
- 42501 missing-context vs cross-tenant distinction correctly classified

However, **zero enforcement exists at the PostgreSQL level**. `bind_session` is commented out, RBAC is not wired to routes, and no RLS policies exist. All security is application-side only.
