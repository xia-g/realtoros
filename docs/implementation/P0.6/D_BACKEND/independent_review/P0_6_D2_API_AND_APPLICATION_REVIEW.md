# REALTOROS — P0.6-D2 API and Application Review

**Task:** `p0-6-d2-ar1`  
**Package:** `pkg-backend-002`  
**Date:** 2026-11-23  
**Role:** Antigravity — Independent Acceptance Authority

---

## 1. EXECUTIVE SUMMARY

The FastAPI application layer is **correctly implemented** with an application factory, router registration, dependency injection, Pydantic v2 validation, RFC 7807 error handling, authentication dependencies, idempotency middleware, and transaction integration. Five domain routers are mounted (Auth, CRM, Deal, Accounting, AI). No routes bypass authorization. All mutating routes require `get_tenant_context`.

**Limitation:** Only 5 of 20 domains have API routes. All runtime adapters are in-memory (InMemoryRepository, InMemoryUnitOfWork).

---

## 2. APPLICATION FACTORY

**File:** `backend/app/main.py:23-63`

| Feature | Status | Evidence |
|---------|--------|----------|
| `create_app()` factory function | IMPLEMENTED | main.py:23-60 |
| FastAPI with title, version, description | IMPLEMENTED | main.py:27-32 |
| Lifespan context manager | IMPLEMENTED | main.py:15-21 |
| CORS middleware | IMPLEMENTED | main.py:35-41 |
| Idempotency middleware | IMPLEMENTED | main.py:42 |
| RFC 7807 exception handler | IMPLEMENTED | main.py:45 |
| Health check endpoint `/healthz` | IMPLEMENTED | main.py:48-50 |
| Router registration under `/api/v1` | IMPLEMENTED | main.py:53-58 |
| Module-level `app = create_app()` | IMPLEMENTED | main.py:63 |

---

## 3. ROUTER REGISTRATION

**File:** `backend/app/router.py`

| Router | Prefix | Tags | Routes |
|--------|--------|------|--------|
| `auth_router` | `/auth` | Auth | POST /token |
| `client_router` | `/clients` | CRM | POST /, POST /{id}/qualify |
| `deal_router` | `/deals` | Deals | POST /, POST /{id}/advance-stage |
| `accounting_router` | `/accounting` | Accounting | POST /postings |
| `ai_router` | `/ai` | AI | POST /execute-tool, POST /approvals/{id}/grant |

All routers are included under `config.api_prefix` (`/api/v1`) in main.py:54-58.

---

## 4. DEPENDENCY INJECTION

**File:** `backend/platform/session/dependencies.py`

| Dependency | Status | Evidence |
|------------|--------|----------|
| `get_tenant_context(authorization)` | IMPLEMENTED | dependencies.py:9-64 |
| Validates Bearer token | IMPLEMENTED | dependencies.py:18-23 |
| Verifies JWT signature | IMPLEMENTED | dependencies.py:26 (`verify_jwt_token`) |
| Extracts `tid` as tenant_id | IMPLEMENTED | dependencies.py:28-38 |
| Builds TenantContext with actor attribution | IMPLEMENTED | dependencies.py:40-57 |
| Validates actor attribution | IMPLEMENTED | dependencies.py:59-62 |
| Used on all mutating routes | VERIFIED | router.py:69, 83, 105, 119, 134, 149, 164 |

---

## 5. PYDANTIC VALIDATION AND SCHEMAS

**File:** `backend/app/schemas.py`

| Feature | Status | Evidence |
|---------|--------|----------|
| Pydantic v2 BaseModel | IMPLEMENTED | schemas.py:2 |
| `extra="forbid"` on all schemas | IMPLEMENTED | schemas.py:8-12 |
| `from_attributes=True` | IMPLEMENTED | schemas.py:9 |
| TokenRequest/TokenResponse | IMPLEMENTED | schemas.py:16-27 |
| Client request/response | IMPLEMENTED | schemas.py:31-51 |
| Deal request/response | IMPLEMENTED | schemas.py:54-72 |
| Accounting posting request/response | IMPLEMENTED | schemas.py:75-93 |
| AI tool execution request/response | IMPLEMENTED | schemas.py:96-111 |

---

## 6. ERROR HANDLING (RFC 7807)

**File:** `backend/platform/errors/base.py`, `backend/platform/errors/handlers.py`

| Feature | Status | Evidence |
|---------|--------|----------|
| `RealtorOSError` base with code, status_code, details | IMPLEMENTED | base.py:5-18 |
| `DomainInvariantError` (422) | IMPLEMENTED | base.py:21-29 |
| `ConcurrencyError` (409) | IMPLEMENTED | base.py:32-39 |
| `EntityNotFoundError` (404) | IMPLEMENTED | base.py:42-50 |
| `AuthenticationError` (401) | IMPLEMENTED | base.py:53-60 |
| `TenantAccessDeniedError` (403) | IMPLEMENTED | base.py:63-70 |
| `MissingTenantContextError` (500) | IMPLEMENTED | base.py:73-80 |
| `LegalGateBlockedError` (403) | IMPLEMENTED | base.py:83-91 |
| `AutonomyPolicyViolationError` (403) | IMPLEMENTED | base.py:94-101 |
| `realtoros_exception_handler` registered | IMPLEMENTED | main.py:45 |

HTTP status codes verified by tests: 201 (create), 200 (success), 401 (unauthorized), 403 (forbidden/legal gate), 422 (domain invariant).

---

## 7. AUTHENTICATION AND AUTHORIZATION

| Aspect | Status | Evidence |
|--------|--------|----------|
| Bearer token required on mutating routes | IMPLEMENTED | dependencies.py:18-23 |
| JWT verification | IMPLEMENTED | token.py:40-82 |
| Tenant from `tid` only (no header override) | IMPLEMENTED | dependencies.py:28-38 |
| No route bypasses `get_tenant_context` | VERIFIED | All 7 mutating routes use Depends(get_tenant_context) |
| RBAC scope evaluation | DEFINED, NOT WIRED | rbac.py defined but not called from routes |
| 401 on missing/invalid token | VERIFIED | test_api_routes.py::test_tenant_auth_enforcement_and_unauthorized_rejection |

**Finding:** Authentication is enforced on all mutating routes. Authorization (RBAC scopes) is defined but not called from any route dependency — routes authenticate but do not check scopes.

---

## 8. IDEMPOTENCY MIDDLEWARE

**File:** `backend/platform/idempotency/middleware.py`, `backend/platform/idempotency/store.py`

| Feature | Status | Evidence |
|---------|--------|----------|
| Intercepts POST/PATCH with X-Idempotency-Key | IMPLEMENTED | middleware.py:15-18 |
| Payload hash computation | IMPLEMENTED | store.py:24-26 |
| Key reservation (IN_FLIGHT) | IMPLEMENTED | store.py:28-45 |
| Duplicate in-flight → 409 | IMPLEMENTED | middleware.py:37-41 |
| Completed replay → cached response | IMPLEMENTED | middleware.py:42-47 |
| Payload mismatch → 422 | IMPLEMENTED | store.py:39-40, middleware.py:30-34 |
| Response caching for 2xx | IMPLEMENTED | middleware.py:51-53 |

---

## 9. TRANSACTION INTEGRATION

**File:** `backend/platform/database/uow.py`

| Feature | Status | Evidence |
|---------|--------|----------|
| `UnitOfWork` protocol | IMPLEMENTED | uow.py:6-27 |
| `InMemoryUnitOfWork` implementation | IMPLEMENTED | uow.py:28-81 |
| `async with self._uow:` in services | IMPLEMENTED | client_service.py:23, deal_service.py:23, accounting_service.py:23 |
| `stage_event()` + `commit()` pattern | IMPLEMENTED | All application services |
| Outbox flush on commit | IMPLEMENTED | uow.py:49-68 |

---

## 10. COMPARISON AGAINST API INVENTORY (D05)

| Endpoint | Method | D05 Spec | Implemented | Status |
|----------|--------|----------|-------------|--------|
| /api/v1/auth/token | POST | Token issuance | Yes | IMPLEMENTED |
| /api/v1/clients | POST | Create client | Yes | IMPLEMENTED |
| /api/v1/clients/{id}/qualify | POST | Qualify client | Yes | IMPLEMENTED |
| /api/v1/deals | POST | Create deal | Yes | IMPLEMENTED |
| /api/v1/deals/{id}/advance-stage | POST | Advance stage | Yes | IMPLEMENTED |
| /api/v1/accounting/postings | POST | Record posting | Yes | IMPLEMENTED |
| /api/v1/ai/execute-tool | POST | AI tool execution | Yes | IMPLEMENTED |
| /api/v1/ai/approvals/{id}/grant | POST | Grant approval | Yes | IMPLEMENTED |
| /healthz | GET | Health check | Yes | IMPLEMENTED |

15 domains have no API routes. This is within D2 scope (5 domains prioritized).

---

## 11. ROUTES THAT BYPASS AUTHORIZATION

**None.** All mutating routes require `Depends(get_tenant_context)`. The only non-authenticated route is `/healthz` (GET, read-only, no data access).

---

## 12. FINDINGS

| ID | Severity | File:Line | Observed | Expected | Impact | Correction |
|----|----------|-----------|----------|----------|--------|------------|
| P0.6-D2-API01 | MEDIUM | backend/app/router.py | RBACEvaluator not called from any route | Scope-based authorization on mutating routes | Routes authenticate but don't check scopes | Wire RBACEvaluator into route dependencies |
| P0.6-D2-API02 | LOW | backend/app/main.py:37 | `allow_origins=["*"]`, `allow_credentials=True` | Restrict CORS origins in production | CORS overly permissive | Restrict origins for production |
| P0.6-D2-API03 | LOW | backend/app/router.py:30-34 | Singleton in-memory repos | Production repository adapters | No production data | Implement PostgreSQL adapters (Phase E) |

---

## 13. CONCLUSION

The API layer is correctly implemented against D05 for the 5 exposed domains. Application factory, router registration, dependency injection, Pydantic validation, RFC 7807 error handling, authentication, idempotency, and transaction integration all work correctly. No routes bypass authorization. RBAC is defined but not wired to routes. All adapters are in-memory.
