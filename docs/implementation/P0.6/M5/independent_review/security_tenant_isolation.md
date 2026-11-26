# M5 Independent Review — Security & Tenant Isolation

**Verdict for this area: PASS (with membership caveat documented separately)**

## Layer 1 — session binding
- `get_bound_document_session` binds `ActorContext(tenant_id, user_id, "USER")`
  via `bind_sqlalchemy_session` before any query; `clear_sqlalchemy_session` in
   finally.

## Layer 2 — PostgreSQL FORCE RLS
- Canonical DDL Step 11 (`canonical_schema_bootstrap.sql:2180-2214`) loops over
  every `app.*` table with a `tenant_id` column and issues `ENABLE ROW LEVEL
  SECURITY` + `FORCE ROW LEVEL SECURITY` plus restrictive+permissive policies
  `USING/WITH CHECK (tenant_id = app.require_tenant_id())`.
- `app.documents` (tenant_id, line 954) and `app.document_versions` (tenant_id,
  line 978) are therefore FORCE-RLS protected.

## Layer 3 — explicit predicates
- Every SELECT/UPDATE in `DocumentService` additionally filters
  `tenant_id = CAST(:tenant_id AS uuid)`. Cross-tenant document/deal ids →
  `NotFoundError` (404, no existence hint).

## Genuine RLS exercise (not overridden)
- Integration tests connect as `m5_rls_user` (`LOGIN NOSUPERUSER NOBYPASSRLS`)
  derived from the DSN via `_dsn_as(APP_ROLE)`. Service-level tests and
  `test_rls_blocks_cross_tenant_insert` run under this role; the latter asserts
  a cross-tenant INSERT is rejected by RLS (policy error). Reproduced PASS.

## Caveat — membership resolution bypassed in HTTP contract tests
- `test_http_*` override `get_active_tenant_context`, `get_current_user_or_403`,
  and `get_bound_document_session`. These prove route wiring and status codes
  (403/404/409/422) but do **not** exercise production membership resolution
  (`public.organization_members`) — see membership_architecture_finding.md.

## Conclusion
Tenant isolation of the document slice is genuine at DB + application level.
The one concealment is membership resolution, which is a separate identity
concern, not a document-isolation defect.
