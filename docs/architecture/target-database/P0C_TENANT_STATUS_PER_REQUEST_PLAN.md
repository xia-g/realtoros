# P0-c — Tenant status enforced on every authenticated request (plan for Q-11)

Date: 2026-12-02. Status: **plan only** — no code, no DDL, no approval requested here.
Depends on P0-b (`app.login_tenant_status`, technical definer role). Owner decision Q-11:
a suspended tenant must lose access immediately, not after the 24 h token TTL
(`backend/config.py:78`).

## 1. Problem

The JWT is stateless and carries a signed `tid`. Nothing re-reads
`public.tenants.status` after login, so `SUSPENDED`/`ARCHIVED` (or deleted) tenants keep
full access until the token expires — up to 24 h. Shortening the TTL reduces the window and
is worth doing, but it is not the control; the control is a per-request status check.

## 2. Design

**D-c1. One chokepoint.** The check runs inside the tenant-context dependency, before any
handler body:

- `backend/api/dependencies.py:278` — `get_verified_tenant_context` (22 `Depends(...)` uses
  across `clients.py`, `properties.py`, `routes/deal_workflow.py`,
  `routes/platform_settings.py`, `routes/dashboard.py`).
- `resolve_mcp_tenant_context` (6 references) for the MCP dispatch path.
- The 24 uses of the unverified `get_active_tenant_context` (`routes/deals_v2.py`,
  `routes/documents.py`, `routes/deal_documents.py`, `routes/promote_to_deal.py`,
  `api/users.py`, `api/deals.py`, `api/tenant_accounting.py`) must be migrated to the
  verified dependency first; otherwise the check is bypassable by picking a route. This
  migration is part of P0-c, not an optional cleanup.

**D-c2. One query, no new function.** `SELECT app.login_tenant_status(:tid)` from the
request session (the same SECURITY DEFINER function the login path uses — single source of
truth for "is this tenant allowed"). Indexed primary-key lookup, one row.

**D-c3. Decision rule.** `NULL` or any value other than `ACTIVE` → `403 TENANT_INACTIVE`
before the handler runs. `NULL` (deleted tenant) and `SUSPENDED`/`ARCHIVED` return the same
code so the response does not enumerate tenant existence. An invalid/expired token stays
`401`; the 401/403 semantics of existing tests must not change.

**D-c4. Fail closed.** A database error while reading the status returns `503`, never a pass.

**D-c5. No cache in the first version.** A cache reintroduces exactly the lag the decision
removes. If measurement shows the lookup is material, a per-process TTL cache of at most 5 s
keyed by `tenant_id` may be added later with the lag stated in the acceptance criteria.

**D-c6. Not applied to:** `POST /auth/login` (it does its own check, P0-b), `/health`,
static/preview routes, and admin/CLI connections with no tenant context (they use the admin
DSN, not the runtime role).

## 3. Cost

One round trip per authenticated request on top of the existing `bind_session` and
membership check. Measure p50/p95 on a local loop of 200 requests to a read endpoint
(`GET /api/v1/dashboard/overview`) before and after; acceptance is "no more than +5 ms p95"
on the dev box. If it exceeds that, the 5 s cache (D-c5) is the fallback, not skipping the
check.

## 4. Tests (all red before the change)

| # | Scenario | Expected |
|---|---|---|
| 1 | token minted while `ACTIVE`, tenant flipped to `SUSPENDED`, next request | `403 TENANT_INACTIVE`, no business query executed |
| 2 | tenant `ARCHIVED` | `403 TENANT_INACTIVE` |
| 3 | tenant row deleted after token issuance | `403 TENANT_INACTIVE` |
| 4 | tenant flipped back to `ACTIVE` | `200` again (no sticky denial) |
| 5 | ACTIVE tenant, normal request | unchanged `200`, no extra error paths |
| 6 | invalid/expired token | still `401`, not `403` |
| 7 | MCP dispatch with a suspended tenant | `403 TENANT_INACTIVE` |
| 8 | route that previously used the unverified dependency | now enforced (guard test: every tenant-scoped route depends on `get_verified_tenant_context`) |

Test 8 is written as an introspection guard over `api_router` dependencies, so a new route
cannot silently skip the check.

## 5. Deliverables

1. `backend/api/dependencies.py` — status check in `get_verified_tenant_context` and
   `resolve_mcp_tenant_context`; a new `TenantInactiveError`/`403 TENANT_INACTIVE`.
2. Route migration from `get_active_tenant_context` to `get_verified_tenant_context`
   (34 uses), one commit per router group.
3. `tests/integration/app/test_tenant_status_per_request.py` — tests 1–8.
4. Optional, separate: shorten `ACCESS_TOKEN_EXPIRE_MINUTES` (`backend/config.py:78`) to a
   value agreed with the Owner; it does not replace P0-c.

## 6. Acceptance

- Tests 1–8 green; the guard test fails if a route is added without the dependency.
- Login flow tests (`tests/integration/f2/test_login_tenant_mint.py`) unchanged.
- p95 latency delta measured and reported, not estimated.
- Notification path (outbox workers, scheduled SLA scan) re-checked: they run without a
  request tenant context and must not start failing; if a worker needs the status, it reads
  it explicitly and logs a skip instead of raising.

## 7. Open questions for this package

- W-1: is `403 TENANT_INACTIVE` acceptable as a visible reason to a signed-in user, or must
  it be `401` with a generic message? Recommendation: `403` with the code — the caller is
  already authenticated, and support needs to distinguish "suspended" from "bad token".
- W-2: workers and scheduled jobs (outbox publisher, SLA scan) — skip tenants that are not
  ACTIVE, or keep processing their backlog? Recommendation: stop new business writes,
  finish in-flight outbox items, log the skip.
- W-3: TTL value if it is shortened (recommend 60 min) — this is a config change, not a DDL.
