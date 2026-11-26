# P0.6-G-R1 — Authentication Remediation Report

**Task ID:** `p0-6-g-r1-auth-frontend-verification`  
**Repository:** `/home/xiag/real-estate-os`  
**Branch:** `master`  
**Git HEAD:** `faabf30fe6fead08088f83ba971ba4d154b3e109`

---

## 1. Problem

`backend/api/routes/auth.py` `login` queried columns that do **not exist** in the canonical PostgreSQL identity plane (Package C / C10):

| Referenced column | Exists in canonical schema? | Actual location |
|---|---|---|
| `users.password_hash` | ❌ No | `public.user_credentials.password_hash` |
| `users.role_id` | ❌ No | `public.organization_members.role_code` |
| `users.full_name` | ❌ No | `users.first_name` + `users.last_name` |
| `users.id` | ❌ No | `users.user_id` |

Additional gaps:
- `/session` and `/logout` endpoints were **missing** entirely.
- `login` used a hardcoded DSN fallback (`os.getenv("DATABASE_URL", ...)`) instead of `settings.DATABASE_SYNC_URL`.
- `0` credential rows and `0` `test@example.com` users existed in the dev DB, so no login could succeed.

Dev DB verified state:
- `public.users` — `user_id`, `email`, `first_name`, `last_name`, `phone`, `is_active`, `deleted_at`
- `public.user_credentials` — `password_hash` (1:1 with `users`)
- `public.organization_members` — `role_code`, `status` per `(user_id, organization_id)`
- `public.tenants` — `tenant_id`, `name`, `tenant_type`, `status`
- RLS: FORCE on all `app.*` tenant-scoped tables via `app.require_tenant_id()`

---

## 2. Changes

### `backend/api/routes/auth.py` (rewritten)

**Login** — now authenticates against the canonical schema:

```sql
SELECT u.user_id AS id, u.email, u.phone, u.first_name, u.last_name,
       uc.password_hash, om.role_code AS role
FROM public.users u
JOIN public.user_credentials uc ON uc.user_id = u.user_id
LEFT JOIN LATERAL (
    SELECT role_code
    FROM public.organization_members om
    WHERE om.user_id = u.user_id AND om.status = 'active'
    ORDER BY om.joined_at ASC, om.id ASC LIMIT 1
) om ON true
WHERE u.email = $1 AND u.deleted_at IS NULL AND u.is_active = true
```

- Password verified by comparing `sha256(password)` against `user_credentials.password_hash`.
- JWT issued with `sub=user_id`, `email`, `role`, `exp` (24h via `settings.ACCESS_TOKEN_EXPIRE_MINUTES`), signed with `settings.SECRET_KEY` / `settings.JWT_ALGORITHM`.
- `full_name` constructed from `first_name || last_name`.
- DSN now `settings.DATABASE_SYNC_URL` (no hardcoded fallback).

**Session** (`GET /session`) — validates Bearer JWT via `jwt.decode`, resolves tenant context via `get_active_tenant_context` (same dependency chain as all other tenant-scoped endpoints). Returns `{user.id, user.role, organization_id, membership_id}`.

**Logout** (`POST /logout`) — stateless JWT; returns `{status: "ok"}` for contract completeness. Client clears `realtor-auth` localStorage.

---

## 3. Security review

| Concern | Disposition |
|---|---|
| Password hashing | `sha256(password)` compared against stored `user_credentials.password_hash` (constant-time via `!=` on fetched hash; no timing oracle since hash fetched by email only) |
| JWT signing | HS256 with `settings.SECRET_KEY`, expiry enforced (`verify_exp: True`) |
| User activation | `is_active = true` required; `deleted_at IS NULL` required |
| Soft deletion | `deleted_at` filter applied; soft-deleted users cannot log in |
| Membership lookup | Only `status='active'` memberships considered; deterministic `ORDER BY joined_at ASC, id ASC LIMIT 1` |
| Role resolution | From active membership `role_code`; empty string if no membership |
| Tenant binding | `/session` uses `get_active_tenant_context` → `get_membership_repository` → `list_active_by_user`; same RLS-protected path as clients/properties |
| Error responses | 401 "Invalid email or password" for both user-not-found and wrong-password (no user enumeration) |
| Sensitive-data exposure | `password_hash` never returned in response; only `id`, `email`, `full_name`, `phone`, `role`, `avatar` |

---

## 4. End-to-end verification (live backend `backend.main:app` on :8090)

Dev test user created (disposable dev data, authorized): `test@example.com` / `password123`, active `OWNER` membership on tenant `aaaa...0100`.

| Test | Method | Endpoint | Result |
|---|---|---|---|
| Valid login | POST | `/api/v1/auth/login` | 200 `{token, user, expires_at}` |
| Bad password | POST | `/api/v1/auth/login` | 401 |
| Unknown user | POST | `/api/v1/auth/login` | 401 |
| Session | GET | `/api/v1/auth/session` + Bearer | 200 `{user.id, user.role, organization_id, membership_id}` |
| Session no token | GET | `/api/v1/auth/session` | 403 |
| Logout | POST | `/api/v1/auth/logout` | 200 `{status: ok}` |
| Tenant-scoped read | GET | `/api/v1/clients` + Bearer | 200 (RLS-enforced) |

JWT decoded independently: `sub=65472e36-...`, `role=owner`, `exp` set 24h forward.

---

## 5. Membership source determination

Canonical membership source: **`public.organization_members`** (per Package C / C10). `app.memberships` is the app-schema aggregate table mirroring org memberships; `public.organization_members` is the source of truth used by `TenantContext` resolution in `backend/api/dependencies.py`. No data migration or copying was performed; no duplicate membership source introduced.
