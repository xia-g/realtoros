# P0.6-M5 — Independent Acceptance Review

**Reviewer:** Antigravity — Independent Principal Architect / Technical Acceptance Authority
**Date:** 2026-11-25
**Repository:** `/home/xiag/real-estate-os`
**Branch:** `master` — HEAD `faabf30fe6fead08088f83ba971ba4d154b3e109`
**Target task:** `p0-6-m5-document-upload-promote`
**Implementation report reviewed:** `docs/implementation/P0.6/M5/M5_FINAL_ACCEPTANCE_REPORT.md`
**Predecessor:** P0.6-M4 — CONDITIONAL PASS (not reopened)

**Review mode:** strictly read-only. No implementation code modified, no Git
history operations, working tree preserved. The only files created are these
review artifacts and a throw-away browser repro script.

---

## 1. Verdict

**CONDITIONAL PASS**

The canonical Document Upload / Promote to Deal slice is materially correct and
independently verified at the service, database (incl. genuine FORCE RLS), HTTP
contract, and frontend layers. Two conditions remain, both **pre-existing and
outside M5 code scope**:

1. **Browser E2E blocked** by the known `AuthProvider.session()` token-clearing
   defect (identical to M4 §5.3; independently reproduced here).
2. **Membership identity mismatch** (`public.organization_members` vs canonical
   `app.memberships`) — a deployment blocker for a clean canonical database,
   concealed in tests by dependency overrides. Not an M5 code defect, but M5
   cannot be deployed against a clean canonical DB until resolved.

---

## 2. Canonical Architecture (Area A) — PASS

| Check | Result |
|---|---|
| `app.documents` / `app.document_versions` are the only M5 persistence model | PASS — service issues SQL only against `app.documents`, `app.document_versions`, `app.deals`, `app.properties`, `app.clients` |
| No legacy intake tables used by mounted path | PASS — no `public.document_intake` / `accounting.document_intake` / `public.documents` in `document_service.py` or the mounted `documents.py` |
| Mounted routes point to canonical impl | PASS — `router.py:50` mounts `documents_router` at `/documents`; `documents.py` uses `DocumentService` |
| No duplicate promote route mounted | PASS — `router.py:26` imports only `requirements_router, timeline_router` from `promote_to_deal`; the legacy promote `router` object is defined but **not mounted**. Only `documents.py:299` mounts `/{id}/promote-to-deal` |
| Service/repository/storage boundaries respected | PASS — service delegates to storage composition root (`build_local_write_adapter` / `build_storage_adapter`), no inline S3/file logic |
| ADR / canonical architecture unmodified | PASS — no ADR or canonical DDL modified by M5 |

**Observation (non-blocking):** `backend/api/routes/promote_to_deal.py` still
contains an unmounted `@router.post("/{document_id}/promote-to-deal")` that
references `accounting.document_intake`. It is dead code (not mounted); it does
not create a duplicate active route. Flagged for future cleanup, not an M5
defect.

---

## 3. Upload & Storage Integrity (Area B) — PASS

`backend/application/document_service.py` (sha256 `a48bbe10…` verified):

- **Extension + MIME + magic-byte validation**: `ALLOWED_EXTENSION_MIME`,
  `MIME_EQUIVALENTS`, `_MAGIC_PREFIXES`, `validate_upload()` — rejects
  `EMPTY_FILE`, `FILE_TOO_LARGE`, `UNSUPPORTED_FILE_EXTENSION`,
  `UNSUPPORTED_MIME_TYPE`, `MIME_EXTENSION_MISMATCH`, `FILE_CONTENT_MISMATCH`.
- **25 MiB ceiling**: `MAX_UPLOAD_BYTES = 25 * 1024 * 1024`; route reads at most
  `MAX+1` bytes before rejecting.
- **SHA-256**: `hashlib.sha256(content).hexdigest()` persisted in
  `app.document_versions.sha256_hash` (CHAR(64)).
- **Storage key**: local absolute path
  `…/organizations/{tenant_id}/documents/{document_id}/original{ext}`; S3 object
  key `organizations/{tenant_id}/documents/{document_id}/original`.
- **Tenant-scoped path**: tenant id is embedded in the path/prefix.
- **Metadata + version transaction**: `_insert_document` + `_insert_version` +
  outbox staged in one session, `flush()` inside try.
- **Compensating delete on DB failure**: `except` → `_delete_binary()` →
  re-raise (`document_service.py:308-323`). Verified by
  `test_upload_compensates_file_when_metadata_write_fails` (asserts no orphan
  binary) — PASS.
- **Storage-write failure**: `_store_binary` raises before any DB write; no
  metadata row is created.
- **Local adapter safety**: `LocalStorageAdapter` resolves and enforces
  `is_relative_to` an allowlisted root, symlink-escape + traversal rejection,
  `allow_writes=True` only via the composition root.

**Note:** S3 key omits the extension (`…/original`) while local appends
`original{ext}`. Functional, documented in §4.1, not a defect.

---

## 4. Tenant Isolation & Authorization (Area C) — PASS (with membership caveat)

- `app.bind_session` prologue via `bind_sqlalchemy_session` in the
  `get_bound_document_session` dependency.
- **FORCE RLS**: canonical DDL Step 11 loop (`canonical_schema_bootstrap.sql:2180-2214`)
  enables + forces RLS on **every `app.*` table with a `tenant_id` column** —
  includes `app.documents` and `app.document_versions` — with restrictive +
  permissive policies `USING/WITH CHECK (tenant_id = app.require_tenant_id())`.
- **Explicit tenant predicates**: every SELECT/UPDATE in the service adds
  `tenant_id = CAST(:tenant_id AS uuid)`.
- **Authenticated actor**: `ActorContext(tenant_id, user_id, "USER")` bound.
- **Cross-tenant get / promote**: resolves as `NotFoundError` → 404 (no
  existence hint).
- **RLS genuinely exercised in tests**: integration suite connects as
  `m5_rls_user` (`LOGIN NOSUPERUSER NOBYPASSRLS`) via `_dsn_as(APP_ROLE)`; the
  service-level tests and `test_rls_blocks_cross_tenant_insert` run under this
  role. This is a **real** RLS test, not a dependency override — PASS.

**Caveat (critical, see §7):** The HTTP contract tests
(`test_http_*`, lines 586-712) use `app.dependency_overrides` for
`get_active_tenant_context`, `get_current_user_or_403`, and
`get_bound_document_session`. These overrides **bypass the production membership
resolution path** (`public.organization_members`). They prove the route/service
wiring and response contract, but they are **not** proof that membership
resolution works against a canonical database.

---

## 5. Promote to Deal (Area D) — PASS

`promote_to_deal()` (`document_service.py:453-559`):
- Eligible document promoted → `status=promoted`, `deal_id` set, outbox
  `DOCUMENT_PROMOTED_TO_DEAL`, updated_by/updated_at set.
- **Target deal ownership**: `_assert_deal(deal_id, tenant_id)` — 404 if not in
  tenant.
- **Idempotency**: same `deal_id` → `already_promoted` (no second outbox event).
- **Conflict**: different `deal_id` → `ConflictError` (409).
- **Archived refusal**: `ARCHIVED` → `ConflictError`.
- **Transaction consistency**: `flush()` after staging; commit owned by
  `get_session` dependency.

Verified by `test_promote_success_idempotent_and_outbox`,
`test_promote_rejects_foreign_deal_and_relink`,
`test_promote_archived_refused` — all PASS.

---

## 6. Frontend (Area E) — PASS

- `/documents` (`page.tsx`): `useQuery` via canonical `@lib/api-client`
  (`api.get(endpoints.documents)`), loading/error/empty states, lifecycle badge.
- `/documents/upload` (`page.tsx`): new; uses `uploadDocument()` (FormData via
  `api.postForm`); `request()` suppresses `Content-Type` for FormData so the
  browser sets the multipart boundary (`api-client.ts:19-26`); server error
  mapping; redirect to detail.
- `/documents/[id]` (`page.tsx`): `getDocument`, `getDocumentStatus`,
  `listDeals`, `promoteDocumentToDeal`; renders SHA-256, version, file metadata,
  promote panel.
- **No bypass of canonical API client or auth model**: all calls go through
  `lib/api.ts` → `lib/api-client.ts` `request()` which attaches the Bearer token
  from `localStorage['realtor-auth']`.

Minor: the list page imports `api`/`endpoints` directly rather than the
`listDocuments()` domain helper — still the same canonical client/auth, not a
bypass.

---

## 7. Tests & Regression (Area F) — PASS with pre-existing-failure classification

### Reproduced in this review

| Suite | Command | Result |
|---|---|---|
| 17 canonical integration tests | `REALTOROS_DISPOSABLE_DSN=… pytest test_m5_document_upload_promote.py` | **17 passed** (real PG 17.10, FORCE RLS) |
| Targeted suite (with DSN) | `pytest test_m5… + unit/storage + unit/routes + deal_app_service` | 273 passed / 30 skipped **without** DSN; with DSN the 17 flip to pass → **≈290 passed / 13 skipped** (report figure reconciled) |
| Frontend vitest | `npx vitest run` | **24 passed (6 files)** |
| TypeScript | `npx tsc --noEmit` | **exit 0** |
| ESLint (changed files) | `npx eslint app/documents lib/api.ts lib/api-client.ts tests/documents.test.ts tests/setup.ts` | **exit 0** (2 pre-existing `any` warnings) |
| `test_stage1_stage3_schema_and_d1.py` | `pytest …` | 11 failed / 236 passed — **pre-existing**, see below |

### Pre-existing failures justified

The 11 `test_stage1_stage3_schema_and_d1.py` failures assert legacy migration
files (`062_create_public_companies.py`, `063_…`, `065_…`, `067_…`) via
`(REPO/"backend/migrations/versions"/name).read_text()`. Those files were moved
to `backend/migrations/legacy_archive/` during the canonical target-state
transition (pre-M5). `versions/` no longer contains them (verified). M5's diff
to this file only retargeted the **two D1 auth tests** to the canonical
`documents` router (both now pass); the remaining 11 assert archived legacy
migrations and are unrelated to M5.

### Skipped tests — justification assessed

| File | Skip reason | Justified? |
|---|---|---|
| `test_p1_intake_identity.py::TestUploadDualWrite` etc. | Legacy `document_intake` dual-write removed (not in canonical DB) | YES — canonical coverage exists in M5 suite |
| `test_document_dual_write_e2e.py` | Legacy dual-write e2e superseded | YES — tables absent from canonical DB |
| `test_document_lifecycle_api.py` | Legacy intake/lifecycle contract superseded | YES — `app.documents` replaces it |

Active contract lost? The legacy document-intake API contract is **intentionally
retired** under the approved clean target-state (Package C). The canonical
contract is covered by the M5 integration suite. `Polling contract tests` in
`test_p1_intake_identity.py` were retained and pass.

---

## 8. Browser E2E (Area G) — BLOCKED (confirmed, not M5)

Independently reproduced (`m5_review_auth_repro.py`, Firefox headless):
```
TOKEN at /clients: eyJhbG...   (present)
TOKEN at /documents: None      (cleared)
BODY_HEAD: ... "Не удалось загрузить список документов: Authentication required"
VERDICT_TOKEN_CLEARED: True
```
Root cause is identical to M4 §5.3: `AuthProvider` calls `session()` on
navigation; the token is not carried, the 403 clears
`localStorage['realtor-auth']`. **Not an M5 regression** — it affects any
authenticated route (`/deals` in M4, `/documents` in M5). The M5 UI renders
correctly and its error handling works.

---

## 9. Membership Identity Mismatch (Mandatory Architecture Finding)

**Finding: CONFIRMED — real, pre-existing, and a deployment blocker for clean canonical DB.**

1. **Live API depends on a legacy table absent from canonical bootstrap?**
   YES. `get_active_tenant_context` → `SQLAlchemyOrganizationMembershipRepository.list_active_by_user`
   → model `OrganizationMember` with `__tablename__ = "organization_members"`
   and no schema → resolves to **`public.organization_members`**. The canonical
   bootstrap creates **`app.memberships`** and does **not** create
   `public.organization_members` (verified: 0 matches in
   `canonical_schema_bootstrap.sql`).

2. **Can M5 deploy against a clean canonical DB without the legacy table?**
   NO. Without `public.organization_members`, every authenticated request to
   `/api/v1/documents/*` fails at membership resolution (relation does not
   exist) before reaching `DocumentService`. The live dev DB contains the legacy
   table (created by legacy migration 054), which is why the live API works.

3. **Do dependency overrides conceal it?** YES. The M5 HTTP contract tests
   override `get_active_tenant_context` (and user/session deps), so they pass
   without exercising real membership resolution. Service-level RLS tests also
   bypass membership (they bind `ActorContext` directly).

4. **Which task must resolve it, and does it block future slices?**
   This is an identity-model gap spanning the authentication/membership layer,
   not document persistence. It requires a dedicated governance decision/task
   (align `get_active_tenant_context` to `app.memberships`, or migrate the
   canonical model to include the legacy table — a decision, not a code fix in
   M5). It **blocks any vertical slice deployed against a clean canonical DB**,
   including M5 in a real deployment, until resolved.

**Classification:** separate architectural finding (not an M5 code defect; M5
correctly consumes `get_active_tenant_context` as the established auth
dependency).

---

## 10. File & Git Integrity (Area 4)

- Reported artifact hashes: **all 7 verified byte-identical** (see table in the
  implementation report §8 — reproduced exactly).
- Working tree at review start: 407 entries (132 tracked-modified + 207
  untracked + others). M5 files form a subset:
  - Tracked-modified: `backend/api/router.py`, `backend/api/routes/documents.py`,
    `backend/config.py`, `backend/infrastructure/storage/service.py`,
    `frontend/app/documents/page.tsx`, `frontend/app/documents/[id]/page.tsx`,
    `frontend/lib/api-client.ts`.
  - Untracked (new): `backend/application/document_service.py`,
    `backend/tests/integration/test_m5_document_upload_promote.py`,
    `frontend/app/documents/upload/page.tsx`, `frontend/lib/api.ts`,
    `frontend/tests/documents.test.ts`, `frontend/tests/setup.ts`,
    `browser_e2e_m5.py`.
- The working tree is a **shared, pre-existing dirty tree** (concurrent agent
  work). Not all changes are attributable to M5; the M5 artifacts are the subset
  above and hash-verified. No reset/checkout/clean/stash/commit performed.

---

## 11. Conditions for Full Acceptance

1. **Browser E2E**: remains BLOCKED by the pre-existing `AuthProvider.session()`
   token-clearing defect (identical to M4). Requires a dedicated fix task
   (outside M5). Until then, browser-level acceptance cannot pass.
2. **Membership identity alignment**: `get_active_tenant_context`
   (`public.organization_members`) vs canonical `app.memberships` must be
   resolved by a governance/identity task before M5 (or any authenticated slice)
   can be deployed against a clean canonical database.
3. Non-blocking: retire the dead unmounted legacy promote handler; reconcile the
   S3 key extension difference.

**M5 code itself introduces no architectural, security, persistence, or
functional defect found in this review.**
