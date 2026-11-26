# P0.6-G — Frontend Architecture Gap Matrix

**Project:** Real Estate OS (realtoros)  
**Task ID:** p0-6-g-readiness-verification  
**Date:** 2026-11-23  
**Classification basis:** Approved architecture docs (`docs/architecture/P0.6/`, `docs/principles/`), actual `backend.main:app` (195 OpenAPI ops), actual `frontend/` (Next.js 15, React 19, Zustand, TanStack Query, Zod)

Classification scale:
- **APPROVED** — explicitly specified and approved in architecture docs
- **DEFINED** — specified but not formally approved
- **MISSING** — no sufficient specification
- **CONFLICT** — conflicts with approved architecture or implementation

---

## A. Product & domain alignment (principles RP-001..RP-018)

| Principle | Registry status | Frontend relevance | Gap classification | Notes |
|-----------|----------------|-------------------|-------------------|-------|
| RP-001 Unified Platform | PARTIAL / VERIFIED | Single frontend ↔ one backend API | DEFINED | `frontend/lib/api-client.ts` targets `NEXT_PUBLIC_API_URL` |
| RP-002 Multi-level Market Audience | PARTIAL / VERIFIED | Multi-org / multi-tenant UI context | DEFINED | `authHeaders({organizationId})` sends `X-Organization-ID` |
| RP-003 Unified Data Model | PARTIAL / PARTIALLY VERIFIED | Shared types/Zod schemas | MISSING | No documented frontend Zod/type contract aligned to backend Pydantic schemas |
| RP-004 Relationship Management | PARTIAL / PARTIALLY VERIFIED | Client ↔ Property ↔ Deal edges | MISSING | No frontend relationship UI contract |
| RP-005 Property Management | PARTIAL / VERIFIED | Property CRUD screens | DEFINED | `frontend/app/properties/` exists; `/api/v1/properties` verified |
| RP-006 Transaction Lifecycle | PARTIAL / VERIFIED | Deal status workflow | MISSING (blocked by Deal schema mismatch) | Deal write blocked by `public.deals` vs `app.deals` |
| RP-007 Document Management | PARTIAL / VERIFIED | Upload / document lifecycle | DEFINED | `/api/v1/documents/upload`, `/documents/{id}/promote-to-deal` exist |
| RP-008 Financial Accounting | PARTIAL / PARTIALLY VERIFIED | Ledger / posting screens | MISSING | `accounting.*` schema absent in DB |
| RP-009 Russian Legal/Regulatory | PARTIAL / PARTIALLY VERIFIED | Compliance gates | MISSING | L-001..L-007 unresolved (blocks D10/D16 only) |
| RP-010 Unified Knowledge Base | COMPLETE / VERIFIED | Knowledge search UI | DEFINED | `/api/v1/knowledge/search` exists |
| RP-011 Intelligent Analysis/Risk | PARTIAL / PARTIALLY VERIFIED | Risk/compliance UI | MISSING | `/deals/{id}/risks` exists but unverified |
| RP-012 Hybrid AI Autonomy | PARTIAL / PARTIALLY VERIFIED | AI ask/sessions UI | DEFINED | `/api/v1/ai/ask`, `/ai/sessions` exist |
| RP-013 Human Control/Accountability | PARTIAL / PARTIALLY VERIFIED | Approval workflows | MISSING | `/control/actions/{id}/approve` exists; no frontend contract |
| RP-014 Business Process Automation | PARTIAL / PARTIALLY VERIFIED | Automation screens | MISSING | Feature flags OFF |
| RP-015 Management Transparency | PARTIAL / VERIFIED | Metrics/reporting UI | MISSING | 19 backend metrics; no frontend contract |
| RP-016 Business-Domain Extensibility | PLANNED / PARTIALLY VERIFIED | — | MISSING | — |
| RP-017 Security/Tenant Isolation | COMPLETE / VERIFIED | RLS + RBAC UI reflection | DEFINED (backend) / MISSING (frontend contract) | Backend RLS enforced; frontend RBAC not specified |
| RP-018 E2E Traceability | PLANNED / VERIFIED | Governance layer | MISSING | No frontend traceability contract |

**Gap count:** 12 MISSING, 6 DEFINED, 0 CONFLICT (frontend-specific)

---

## B. Frontend architecture concerns

| Concern | Classification | Evidence / location | Gap detail |
|---------|---------------|-------------------|------------|
| Application structure | DEFINED | `frontend/app/` Next.js App Router (18 route folders) | Route folders exist; no documented routing contract |
| Technology stack | APPROVED | `frontend/package.json` (Next 15.2, React 19, TS 5.8, Zustand, React Query 5, Zod, Tailwind) | — |
| Module boundaries & ownership | MISSING | No P0.6-G doc | No documented frontend module ownership |
| Routing & navigation | DEFINED | App Router folders | No documented route→permission mapping |
| Authentication & session lifecycle | DEFINED | `frontend/store/auth.ts`, `frontend/lib/api-client.ts` | Bearer from localStorage; `X-Organization-ID` header |
| Tenant & organization context | DEFINED | `api-client.ts` `authHeaders` | Backend `get_active_tenant_context` resolves header |
| RBAC & permission-based UI | MISSING | Backend D06 has roles/permissions | No frontend RBAC contract |
| API client & backend integration | DEFINED | `frontend/lib/api-client.ts` endpoints object | Covers clients, properties, deals, documents, ledger, tax, reports, reconciliation, control, companies, uploads, obligations, knowledge, AI, platform |
| Error handling & validation | DEFINED | `ApiError`, Zod | — |
| State management | DEFINED | Zustand (`store/auth.ts`, `ui.ts`), React Query (`query-client.ts`) | — |
| Forms & data models | DEFINED | React Hook Form + Zod in dependencies | No Zod schemas written yet |
| Audit visibility & approval workflows | PARTIAL | Backend control plane exists | No frontend contract |
| Notifications & background updates | PARTIAL | `/api/v1/notifications/*` exist | No frontend contract |
| Accessibility & responsive behavior | MISSING | Tailwind present | No documented a11y contract |
| Testing strategy | MISSING | No frontend tests found | Only node_modules test files |
| Build/deploy/env config | DEFINED | `next dev/build/start`; `NEXT_PUBLIC_API_URL` | Default `https://ai.spcnn.ru` |

**Gap count:** 9 MISSING, 9 DEFINED, 1 APPROVED, 0 CONFLICT

---

## C. Cross-cutting: frontend ↔ backend contract mismatches

| Contract element | Backend (deployed `backend.main:app`) | Frontend (`api-client.ts`) | Classification |
|------------------|--------------------------------------|--------------------------|----------------|
| Base URL | `api.spcnn.ru → localhost:8090` | `NEXT_PUBLIC_API_URL` default `https://ai.spcnn.ru` | DEFINED (matches) |
| Auth | Bearer JWT, `tid` + `org_id` claims | `localStorage.realtor-auth.state.token` | DEFINED |
| Tenant header | `X-Organization-ID` | `authHeaders({organizationId})` | DEFINED |
| Error format | `ErrorResponseEnvelope` (code, invalid_params) | `ApiError(status, body)` | DEFINED |
| Pagination | `PageEnvelope` (limit/offset) | Not documented in api-client | MISSING |
| Clients write | POST/PATCH/DELETE `/api/v1/clients` (F2-verified) | `endpoints.clients`, `client(id)` | DEFINED + VERIFIED |
| Properties write | POST/PATCH/DELETE `/api/v1/properties` (F2-verified) | `endpoints.properties`, `property(id)` | DEFINED + VERIFIED |
| Deals write | PATCH `/deals/{id}/status` (blocked by schema mismatch) | `endpoints.deals`, `deal(id)` | DEFINED but NOT VERIFIED (deal schema mismatch) |
| Documents | POST `/documents/upload`, promote/bind/transition | `endpoints` cover all | DEFINED (unverified via raw SQL) |
| Ledger | POST `/ledger/post` | `endpoints.ledgerPost` | DEFINED (accounting schema absent in DB) |

---

## D. Follow-up actions derived from gaps

| ID | Gap | Classification | Minimum action | Blocks P0.6-G start? |
|----|-----|---------------|---------------|---------------------|
| G1 | No P0.6-G frontend architecture doc | REQUIRED BEFORE INTEGRATION | Write module boundaries, RBAC UI, routing contract | No (can start, but should spec first) |
| G2 | No frontend Zod/type contract aligned to backend schemas | FOLLOW-UP | Add Zod schemas matching Pydantic BaseSchema/PageEnvelope/ErrorResponseEnvelope | No |
| G3 | No frontend tests | FOLLOW-UP | Add frontend test strategy | No |
| G4 | Deal schema mismatch blocks deal write screens | FOLLOW-UP (not a blocker) | Schema alignment: `backend/models/deal.py` → `schema="app"`; re-run F2 | No |
| G5 | `accounting.*` schema absent — accounting write screens blocked | OUT OF SCOPE (MVP excludes accounting writes) | Schema provisioning (owner decision, no DDL authorized) | No (MVP excludes) |
