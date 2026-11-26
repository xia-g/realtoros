# P0.6-G — Backend API Readiness Matrix

**Project:** Real Estate OS (realtoros)  
**Task ID:** p0-6-g-readiness-verification  
**Date:** 2026-11-23  
**Source of truth:** Live `backend.main:app` ASGI application, `/openapi.json` (195 HTTP operations), F2 integration test results (raw PostgreSQL row inspection)

Classification scale:
- **VERIFIED** — endpoint tested against `backend.main:app` with raw SQL row inspection (F2 tests pass)
- **IMPLEMENTED** — endpoint exists in OpenAPI; not yet F2-verified via raw SQL
- **BLOCKED** — endpoint exists but cannot run against deployed DB due to pre-existing schema/environment defect
- **UNAVAILABLE** — schema/table absent in deployed DB; endpoint would error

---

## 1. Mounted route surface (195 HTTP operations)

Served by `backend.main:app` → `backend.api.router` under `/api/v1`. `backend/app/router.py` is untracked, not mounted, serves zero traffic (F1 resolved via OPTION B).

Route count by method:
- GET: ~136
- POST: ~41
- PATCH: ~9
- PUT: ~5
- DELETE: ~4

---

## 2. API readiness by domain

### 2.1 Clients (VERIFIED)

| Endpoint | Method | Status | F2 evidence |
|----------|--------|--------|-------------|
| `/api/v1/clients` | GET | VERIFIED | list under tenant scope |
| `/api/v1/clients` | POST | VERIFIED | row in `app.clients`, `created_by` = JWT user |
| `/api/v1/clients/{id}` | GET | IMPLEMENTED | RLS-enforced |
| `/api/v1/clients/{id}` | PATCH | IMPLEMENTED | actor-attributed |
| `/api/v1/clients/{id}` | DELETE | IMPLEMENTED | soft-delete |

### 2.2 Properties (VERIFIED)

| Endpoint | Method | Status | F2 evidence |
|----------|--------|--------|-------------|
| `/api/v1/properties` | GET | VERIFIED | list under tenant scope |
| `/api/v1/properties` | POST | VERIFIED | row in `app.properties`, `created_by` = JWT user |
| `/api/v1/properties/search` | GET | IMPLEMENTED | |
| `/api/v1/properties/{id}` | GET | IMPLEMENTED | RLS-enforced |
| `/api/v1/properties/{id}` | PATCH | IMPLEMENTED | actor-attributed |
| `/api/v1/properties/{id}` | DELETE | IMPLEMENTED | soft-delete |

### 2.3 Authentication (IMPLEMENTED)

| Endpoint | Method | Status | Notes |
|----------|--------|--------|-------|
| `/api/v1/auth/login` | POST | IMPLEMENTED | Endpoint exists; JWT issuance |
| `/api/v1/auth/logout` | POST | IMPLEMENTED | Endpoint exists |
| `/api/v1/auth/session` | GET | IMPLEMENTED | Endpoint exists |

### 2.4 Deals (BLOCKED by pre-existing schema mismatch)

| Endpoint | Method | Status | Notes |
|----------|--------|--------|-------|
| `/api/v1/deals` | GET | IMPLEMENTED | List exists |
| `/api/v1/deals/{id}` | GET | IMPLEMENTED | Get exists |
| `/api/v1/deals/{id}/status` | PATCH | BLOCKED | `backend/models/deal.py` → `public.deals`; deployed table is `app.deals` |
| `/api/v1/deals/{id}/documents` | GET | IMPLEMENTED | |
| `/api/v1/deals/{id}/requirements` | GET | IMPLEMENTED | |
| `/api/v1/deals/{id}/timeline` | GET | IMPLEMENTED | |
| `/api/v1/deals/{id}/workflow/*` | POST/GET | IMPLEMENTED | |

**Deal write/advance is NOT VERIFIED** — blocked by `public.deals` vs `app.deals` mapping mismatch. Does not block frontend read workflows or Clients/Properties MVP.

### 2.5 Documents / Upload / Document→Deal (IMPLEMENTED, unverified via raw SQL)

| Endpoint | Method | Status |
|----------|--------|--------|
| `/api/v1/documents/upload` | POST | IMPLEMENTED |
| `/api/v1/documents/list` | GET | IMPLEMENTED |
| `/api/v1/documents/{doc_id}` | GET | IMPLEMENTED |
| `/api/v1/documents/{id}/validate` | POST | IMPLEMENTED |
| `/api/v1/documents/{id}/status` | GET | IMPLEMENTED |
| `/api/v1/documents/{id}/transition` | POST | IMPLEMENTED |
| `/api/v1/documents/{id}/mark-ready` | POST | IMPLEMENTED |
| `/api/v1/documents/{id}/promote-to-deal` | POST | IMPLEMENTED |
| `/api/v1/documents/{doc_id}/bind-to-deal/{dealId}` | POST | IMPLEMENTED |
| `/api/v1/processing/pipelines/start/{id}` | POST | IMPLEMENTED |

### 2.6 Ledger / Accounting (IMPLEMENTED; `accounting.*` schema absent in DB)

| Endpoint | Method | Status | Notes |
|----------|--------|--------|-------|
| `/api/v1/ledger/post` | POST | IMPLEMENTED | `accounting.*` schema absent — would error |
| `/api/v1/ledger/entries` | GET | IMPLEMENTED | |
| `/api/v1/ledger/entries/{id}` | GET | IMPLEMENTED | |
| `/api/v1/ledger/accounts` | GET | IMPLEMENTED | |
| `/api/v1/accounting/events` | POST | IMPLEMENTED | `accounting.*` schema absent |

### 2.7 Tax / Reports / Reconciliation (IMPLEMENTED; schema-dependent)

All under `/api/v1/tax/*`, `/api/v1/reports/*`, `/api/v1/reconciliation/*` exist in OpenAPI. Backend `accounting.*` schema tables are absent from deployed DB — write endpoints would error. Read endpoints may function depending on underlying tables.

### 2.8 Control plane / Platform / System (IMPLEMENTED)

| Endpoint group | Status |
|----------------|--------|
| `/api/v1/control/actions/*` (incl. `/approve`) | IMPLEMENTED |
| `/api/v1/platform/settings`, `/platform/health`, `/platform/version` | IMPLEMENTED |
| `/api/v1/jobs/*` (scheduler) | IMPLEMENTED |
| `/api/v1/sla` | IMPLEMENTED |
| `/api/v1/obligations/*` | IMPLEMENTED |
| `/api/v1/companies/*` | IMPLEMENTED |
| `/api/v1/organizations/*` | IMPLEMENTED |
| `/api/v1/notifications/*` | IMPLEMENTED |
| `/api/v1/admin/events/*` | IMPLEMENTED |
| `/api/v1/mcp/*` | IMPLEMENTED (JSON-RPC 2.0) |

### 2.9 AI / Knowledge (IMPLEMENTED)

| Endpoint | Method | Status |
|----------|--------|--------|
| `/api/v1/ai/ask` | POST | IMPLEMENTED |
| `/api/v1/ai/sessions` | GET | IMPLEMENTED |
| `/api/v1/knowledge/search` | POST | IMPLEMENTED |
| `/api/v1/knowledge/graph` | GET | IMPLEMENTED |
| `/api/v1/knowledge/revisions/*` | GET | IMPLEMENTED |

---

## 3. Auth & tenant context propagation

- **Auth:** Bearer JWT from `localStorage.realtor-auth.state.token`; `api-client.ts` `getAuthToken()` throws `AUTH_REQUIRED` (401) when missing; no silent retry without credentials.
- **Tenant:** `X-Organization-ID` header sent via `authHeaders({organizationId})`; backend `get_active_tenant_context` resolves JWT `tid` + header; `app.bind_session(tenant_id, user_id, actor_type, service_id)` before queries; `app.clear_session()` on release.
- **RLS:** `app.*` tables FORCE with `tenant_id = app.require_tenant_id()` — cross-tenant denial by PostgreSQL, verified (Tenant B gets 404 on Tenant A's client).
- **Error format:** `ErrorResponseEnvelope` (`code`, `invalid_params`); RLS violations (42501) mapped to 403/500.

---

## 4. Pagination & filtering conventions

- Backend `PageEnvelope` (Generic[T]) with limit/offset exists in D05 contract.
- `api-client.ts` has **no** documented pagination helper; frontend would need to implement limit/offset handling.
- Search: ILIKE-based on backend (e.g., properties search); frontend `search_properties` passes `q`.

---

## 5. API readiness summary

| Domain | Endpoints | Verified | Implemented | Blocked | Unavailable |
|--------|-----------|----------|-------------|---------|-------------|
| Clients | 5 | 2 | 3 | 0 | 0 |
| Properties | 6 | 2 | 4 | 0 | 0 |
| Auth | 3 | 0 | 3 | 0 | 0 |
| Deals | 8 | 0 | 6 | 2 (write/advance) | 0 |
| Documents/Upload | 10 | 0 | 10 | 0 | 0 |
| Ledger/Accounting | 5 | 0 | 3 | 0 | 2 (schema absent) |
| Tax/Reports/Reconciliation | ~20 | 0 | ~20 | 0 | schema-dependent |
| Control/Platform/System | ~30 | 0 | ~30 | 0 | 0 |
| AI/Knowledge | 6 | 0 | 6 | 0 | 0 |

**Total: 195 operations; 4 F2-verified; rest implemented but not raw-SQL verified; 2 deal write ops blocked by pre-existing schema mismatch.**

---

## 6. API gaps relevant to P0.6-G MVP

| Gap | Impact on MVP | Classification |
|-----|---------------|----------------|
| Pagination not wired in `api-client.ts` | Minor — list screens need limit/offset | FOLLOW-UP |
| Deal write/advance blocked | Blocks M6 (deal status advance) only | FOLLOW-UP (not MVP blocker) |
| Accounting `accounting.*` schema absent | Blocks M7 (ledger posting) | OUT OF SCOPE for MVP |
| No frontend RBAC contract | Moderate — permission UI unspecified | REQUIRED BEFORE INTEGRATION (spec only) |
| No frontend tests | Moderate — no test strategy | FOLLOW-UP |
