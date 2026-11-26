# P0.6-G — MVP Workflow Candidates

**Project:** Real Estate OS (realtoros)  
**Task ID:** p0-6-g-readiness-verification  
**Date:** 2026-11-23  
**Basis:** Verified `backend.main:app` capabilities (F2 tests + OpenAPI inspection), approved architecture docs, no new product features invented.

Readiness scale:
- **READY** — backend endpoint F2-verified via raw SQL; frontend can implement immediately
- **READY AFTER MINOR SPEC** — endpoint exists; needs frontend spec (Zod types, pagination, RBAC mapping)
- **BLOCKED** — backend endpoint cannot run against deployed DB (pre-existing defect); excluded from MVP

---

## MVP workflow candidates (prioritized)

### M1 — Client CRUD (READY)

| Attribute | Value |
|-----------|-------|
| User role | Realtor, Agency director |
| Business purpose | Create, read, update, soft-delete client records (CRM core) |
| Required screens | Client list, client create form, client edit form, client detail |
| Required API endpoints | POST/GET/PATCH/DELETE `/api/v1/clients` |
| Required permissions | `clients:write`, `clients:read` (per org role) |
| Required domain entities | `app.clients` (tenant-scoped) |
| Dependencies | Auth session, org context (`X-Organization-ID`) |
| Acceptance criteria | Create persists raw row with `created_by` = JWT user; tenant A cannot see Tenant B's clients (RLS); unauthenticated → 403 |

### M2 — Property CRUD (READY)

| Attribute | Value |
|-----------|-------|
| User role | Realtor, Agency director |
| Business purpose | Create, read, update, soft-delete property records |
| Required screens | Property list, property create form, property edit form, property detail |
| Required API endpoints | POST/GET/PATCH/DELETE `/api/v1/properties`, GET `/api/v1/properties/search` |
| Required permissions | `properties:write`, `properties:read` |
| Required domain entities | `app.properties` (tenant-scoped) |
| Dependencies | Auth session, org context |
| Acceptance criteria | Create persists raw row with `created_by` = JWT user; RLS cross-tenant denial |

### M3 — Authentication & org context (READY)

| Attribute | Value |
|-----------|-------|
| User role | All users |
| Business purpose | Login, session, organization/tenant selection |
| Required screens | Login page, org selector (multi-org), session indicator |
| Required API endpoints | POST `/api/v1/auth/login`, GET session, header `X-Organization-ID` |
| Required permissions | None (public login) |
| Required domain entities | `public.users`, `public.tenants`, `app.memberships` |
| Dependencies | JWT issuer (`SECRET_KEY`), `app.bind_session` |
| Acceptance criteria | Valid credentials → JWT with `tid`/`org_id`; wrong creds → 401; org selector sends `X-Organization-ID` |

### M4 — Deal read + workflow view (READY)

| Attribute | Value |
|-----------|-------|
| User role | Realtor |
| Business purpose | View deal list, deal detail, current workflow stage |
| Required screens | Deal list, deal detail |
| Required API endpoints | GET `/api/v1/deals`, GET `/deals/{id}`, GET `/deals/{id}/workflow` |
| Required permissions | `deals:read` |
| Required domain entities | `app.deals` (read only) |
| Dependencies | Auth session, org context |
| Acceptance criteria | Deal list returns tenant-scoped rows; deal detail shows stage |

### M5 — Document upload → promote to deal (READY)

| Attribute | Value |
|-----------|-------|
| User role | Realtor |
| Business purpose | Upload a document, mark ready, promote to deal, bind document to deal |
| Required screens | Upload form, document list, promote-to-deal confirmation |
| Required API endpoints | POST `/documents/upload`, GET `/documents/list`, POST `/documents/{id}/mark-ready`, POST `/documents/{id}/promote-to-deal`, POST `/documents/{doc_id}/bind-to-deal/{dealId}` |
| Required permissions | `documents:write`, `deals:write` (for bind) |
| Required domain entities | `app.documents`, `app.deals` (read) |
| Dependencies | Auth session, org context, existing deal (read) |
| Acceptance criteria | Upload creates document record; promote transitions lifecycle state; bind links document to deal |

---

## Readiness-after-minor-spec (not in initial MVP, but close)

### M6 — Deal status advance (BLOCKED)

| Attribute | Value |
|-----------|-------|
| Blocker | `backend/models/deal.py` maps `public.deals`; deployed table is `app.deals` |
| Required action | Schema alignment (`schema="app"`), re-run F2 deal tests |
| Blocks P0.6-G start? | No — excluded from initial MVP |

### M7 — Ledger posting (READY AFTER MINOR SPEC)

| Attribute | Value |
|-----------|-------|
| Blocker | `accounting.*` schema absent in DB; write endpoints would error |
| Required action | Schema provisioning (owner decision, no DDL authorized) — out of P0.6-G scope |
| Blocks P0.6-G start? | No — excluded from initial MVP |

---

## Classification summary

| Classification | Count | Workflows |
|---------------|-------|-----------|
| READY | 5 | M1 Client CRUD, M2 Property CRUD, M3 Auth/org context, M4 Deal read, M5 Document upload→promote |
| READY AFTER MINOR SPEC | 1 | M7 Ledger posting (schema provisioning out of scope) |
| BLOCKED | 1 | M6 Deal status advance (pre-existing Deal schema mismatch) |

**Recommendation:** Begin P0.6-G with M1–M5 (all READY). Deal write workflows and accounting writes are explicitly excluded from the initial MVP pending the follow-up actions in the readiness report.
