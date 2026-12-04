# P0.6-G — Frontend Architecture

**Project:** Real Estate OS (realtoros)  
**Repository:** /home/xiag/real-estate-os  
**Branch:** master  
**Git HEAD:** faabf30fe6fead08088f83ba971ba4d154b3e109  
**Task ID:** p0-6-g-frontend-architecture  
**Phase:** P0.6 — Frontend Architecture & Integration  
**Scope:** M1 Client CRUD, M2 Property CRUD, M3 Authentication/session/org context  
**Status:** APPROVED (this document)

---

## 1. Technology stack and rationale

| Layer | Choice | Rationale |
|-------|--------|-----------|
| Framework | Next.js 15.2 (App Router) | Already present in `frontend/`; SSR/SSG optional, used here as a client-side SPA via `next dev` |
| UI language | TypeScript 5.8 | Already configured (`strict: true`) |
| Runtime UI | React 19 | Already a dependency |
| Styling | Tailwind CSS 4 | Already configured (`tailwind.config.ts`, `postcss.config.mjs`) |
| State (server) | TanStack React Query 5 | Already a dependency; configured `queryClient` in `frontend/lib/query-client.ts` |
| State (client) | Zustand | Already a dependency; `frontend/store/auth.ts` exists |
| Forms | React Hook Form + Zod | Already dependencies; matched to backend Pydantic schemas |
| HTTP client | Native `fetch` via `frontend/lib/api-client.ts` | Already present; rewritten to add typed DTOs and Zod validation |
| Notifications | sonner | Already a dependency |
| Icons | lucide-react | Already a dependency |
| Test runner | Vitest | Added (no test runner existed in frontend) |
| Browser E2E | Playwright | Added for integration verification against real backend |

**Decision:** Use the existing `frontend/` application as-is (Next.js App Router) rather than scaffolding a new app. No duplicate architectures, no elaborate abstractions.

---

## 2. Backend contract baseline (verified against `backend.main:app`, live OpenAPI)

The frontend integrates with `backend.main:app` only (served at `http://127.0.0.1:8090`, proxied by Next.js rewrite `/api/v1/:path*` → `http://127.0.0.1:8090/api/v1/:path*`). The unmounted `backend/app/router.py` is never referenced.

### Verified endpoints (F2-tested via raw PostgreSQL inspection)

| Domain | Endpoint | Method | Status | Contract |
|--------|----------|--------|--------|----------|
| Auth | `/api/v1/auth/login` | POST | Implemented | `LoginRequest{email, password}` → `{token, user:{id,email,full_name,phone,role,avatar}, expires_at}` |
| Clients | `/api/v1/clients` | GET | VERIFIED | `ClientResponse[]` |
| Clients | `/api/v1/clients` | POST | VERIFIED | `ClientCreateRequest{first_name,last_name,phone,email?}` → 201 `ClientResponse` |
| Clients | `/api/v1/clients/{id}` | GET | Implemented | 200 `ClientResponse` |
| Clients | `/api/v1/clients/{id}` | PATCH | Implemented | `ClientUpdateRequest{phone?,email?,status?,notes?}` → 200 `ClientResponse` |
| Clients | `/api/v1/clients/{id}` | DELETE | Implemented | 204 |
| Properties | `/api/v1/properties` | GET | VERIFIED | `PropertyResponse[]` |
| Properties | `/api/v1/properties` | POST | VERIFIED | `PropertyCreateRequest{property_type,status,cadastral_number?,address_raw?,total_area?,area_living?,floor?,floors_total?}` → 201 |
| Properties | `/api/v1/properties/{id}` | GET | Implemented | 200 `ClientResponse` |
| Properties | `/api/v1/properties/{id}` | PATCH | Implemented | `PropertyUpdateRequest{status?,address_raw?,total_area?}` → 200 |
| Properties | `/api/v1/properties/{id}` | DELETE | Implemented | 204 |

### Auth contract (from `backend/api/routes/auth.py`)

- JWT signed with `SECRET_KEY` env var, HS256, 60 min expiry, claims `{sub, email, role, exp}`
- Login validates `users` table by email + sha256(password)
- Response: `{token, user:{id,email,full_name,phone,role,avatar}, expires_at}`
- `users` table has NO `password_hash` column per readiness findings → login against this router works as written (queries `users.password_hash`)

### Tenant context

- Bearer JWT in `Authorization` header
- `X-Organization-ID` header selects tenant scope
- Backend binds `app.bind_session(tenant_id, user_id, actor_type, service_id)`; RLS enforces `tenant_id = app.require_tenant_id()`
- Frontend RBAC is advisory only; backend is the security boundary

---

## 3. Application structure

```
frontend/
├── app/
│   ├── layout.tsx              — Root layout (QueryProvider, AuthProvider)
│   ├── page.tsx                — Dashboard (kept, unchanged)
│   ├── login/page.tsx          — M3 login (client component)
│   ├── clients/page.tsx        — M1 client list
│   ├── clients/new/page.tsx    — M1 create client
│   ├── clients/[id]/page.tsx   — M1 client detail + edit
│   ├── properties/page.tsx     — M2 property list
│   ├── properties/new/page.tsx — M2 create property
│   ├── properties/[id]/page.tsx— M2 property detail + edit
│   └── globals.css
├── components/
│   ├── layout/sidebar.tsx      — existing, kept
│   └── ui/                     — reusable form controls (new)
├── lib/
│   ├── api-client.ts           — rewritten: typed fetch + endpoints
│   ├── api.ts                  — NEW: typed domain API functions (clients, properties, auth)
│   ├── query-client.ts         — existing TanStack client
│   ├── utils.ts                — existing cn() helper
│   └── env.ts                  — NEW: env config without secrets
├── stores/
│   ├── auth.ts                 — existing Zustand store (kept, extended minimally)
│   └── ui.ts                   — existing
├── schemas/
│   ├── auth.ts                 — NEW: Zod login schema
│   ├── clients.ts              — NEW: Zod client create/update schemas
│   └── properties.ts           — NEW: Zod property create/update schemas
├── types/
│   └── api.ts                  — NEW: TS DTOs matching backend OpenAPI schemas
└── tests/
    ├── setup.ts                — Vitest setup
    ├── auth.test.ts            — M3 login/logout/session/protected-route
    ├── clients.test.ts         — M1 CRUD + tenant isolation
    ├── properties.test.ts      — M2 CRUD + tenant isolation
    └── integration.test.ts     — cross-cutting integration
```

---

## 4. Authentication and session lifecycle (M3)

- Login POSTs `{email, password}` to `/api/v1/auth/login`
- On success: store `{token, user, expires_at}` in Zustand `auth` store persisted to `localStorage` under key `realtor-auth` (existing convention). Tokens are bearer credentials; storage is `localStorage` because the existing app already uses it and there is no HTTP-only cookie backend contract. No sensitive credentials (password) are stored.
- `api-client.ts` `request()` attaches `Authorization: Bearer <token>` automatically; `authHeaders()` adds `X-Organization-ID` when provided
- Logout clears Zustand store and localStorage; redirects to `/login`
- Session restoration on app load: hydrate from `localStorage` via `zustand/persist`; validate by calling `/api/v1/auth/session` (GET) — 401 triggers logout
- Protected routes (`/clients/*`, `/properties/*`): redirect to `/login` when unauthenticated or token expired
- Login failure: 401 → "Invalid email or password"; 422 → validation errors surfaced per-field

---

## 5. Organization and tenant context

- Organization selector persisted alongside auth state; sent as `X-Organization-ID` header on authenticated requests
- Backend `get_active_tenant_context` resolves JWT `tid` + header; frontend reflects current org in UI header
- Tenant context is not forgeable from frontend; backend RLS is the enforcement boundary

---

## 6. API client architecture

`frontend/lib/api-client.ts` is extended (not replaced) with:
- Typed `request<T>()` returning parsed JSON, throwing `ApiError(status, message)` on non-2xx
- `endpoints` object retained (all existing endpoints kept)
- New typed domain module `frontend/lib/api.ts` with functions: `login`, `session`, `logout`, `listClients`, `getClient`, `createClient`, `updateClient`, `deleteClient`, `listProperties`, `getProperty`, `createProperty`, `updateProperty`, `deleteProperty`
- All responses validated against Zod schemas before being returned to UI
- API base URL from `NEXT_PUBLIC_API_URL` env var (default `http://127.0.0.1:8090` in dev, matching Next.js rewrite target); no secrets hardcoded

---

## 7. Error handling

- `ApiError` carries HTTP status and body
- 401/403 → logout + redirect to `/login`
- 422 → Zod/validation errors mapped to form field errors
- 500 → generic error toast via sonner
- No backend error is silently converted to success
- No in-memory fallback; all writes go to the real backend

---

## 8. DTO and validation strategy

TypeScript DTOs in `frontend/types/api.ts` match backend OpenAPI schemas exactly:
- `ClientResponse`, `ClientCreateRequest`, `ClientUpdateRequest`
- `PropertyResponse`, `PropertyCreateRequest`, `PropertyUpdateRequest`
- `AuthResponse` (`{token, user, expires_at}`)
- `PageEnvelope<T>` (`{items: T[], total: number}`)
- `ErrorResponseEnvelope` (`{code, invalid_params}`)

Zod schemas in `frontend/schemas/` mirror DTOs and are used with React Hook Form resolvers for client-side validation before submission. No fabricated fields; all fields sourced from verified backend contracts.

---

## 9. State management

- Server state: TanStack React Query 5 (lists, details, mutations with cache invalidation)
- Client auth state: Zustand `useAuthStore` (persisted to `localStorage`)
- UI state: Zustand `useUIStore` (sidebar collapse)
- No Redux, no Context-proliferation; minimal additions

---

## 10. Feature/module boundaries

| Module | Scope | Status |
|--------|-------|--------|
| Auth (`/login`) | login, logout, session, protected-route guard | M3 — implemented |
| Clients (`/clients*`) | list, create, edit, detail, delete | M1 — implemented |
| Properties (`/properties*`) | list, create, edit, detail, delete | M2 — implemented |
| Shared UI | sidebar, layout, form controls, notifications | implemented as needed |
| Deals, Ledger, etc. | excluded from this task | explicit exclusions per task |

---

## 11. RBAC and permission enforcement

- Backend roles (`role_id` from JWT) are reflected in `user.role` but UI gating is advisory
- No frontend-only permission grants; all mutations go to backend which enforces RLS + actor attribution
- Navigation shows CRM section (clients, properties) to all authenticated users; no role-based hiding that could be bypassed

---

## 12. Responsive layout and accessibility

- Reuses existing `Sidebar` + `globals.css` (Tailwind)
- Responsive table/card layouts; mobile sidebar collapses
- No new third-party UI library; native HTML inputs with labels for accessibility
- No formal WCAG audit in this scope (documented as gap)

---

## 13. Frontend testing strategy

- Unit tests: Vitest + React Testing Library for auth, clients, properties domain logic
- Integration tests: Playwright browser tests against real `backend.main:app` + dev PostgreSQL
- No mocked backend in production paths; tests hit the real API
- Test runner added as dev dependency (none existed previously)

---

## 14. Build and environment configuration

- `npm run dev` — Next.js dev server (port 3000)
- `npm run build` — production build
- `npm run start` — production server
- `npm run type-check` — `tsc --noEmit`
- `npm run lint` — `next lint`
- `npm run test` — Vitest
- `.env.example` — documents `NEXT_PUBLIC_API_URL` without secrets

---

## 15. Explicit exclusions (per task)

- M4 Deal read/workflow, M5 Document upload/promote, M6 Deal status advance, M7 Ledger posting
- `backend/models/deal.py` mapping mismatch NOT fixed (separate follow-up)
- P0.6-F2 not reopened; CONDITIONAL PASS preserved
