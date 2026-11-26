# P0.6-M5 — Document Upload / Promote to Deal — Implementation & Acceptance Report

**Date:** 2026-11-25
**Repository:** `/home/xiag/real-estate-os`
**Branch:** `master`
**Git HEAD:** `faabf30fe6fead08088f83ba971ba4d154b3e109`
**Task:** `p0-6-m5-document-upload-promote`
**Agent:** opencode (implementation) / Antigravity (independent review pending)

---

## 1. Project Position

| Item | Value |
|---|---|
| Current phase | P0.6 — vertical slices on the canonical target state |
| Predecessor | `p0-6-m4-deal-read-workflow` — **CONDITIONAL PASS** (`docs/implementation/P0.6/M4_FINAL_ACCEPTANCE_REPORT.md`, sha256 `f01738083e76449edf99f20653973e98e985f4a949f305039c05da99874ba427`) |
| Dependency satisfied | Yes — M5 depends on M4 only; M4 acceptance is recorded in Project Memory (`completed` / `conditional_pass`) |
| Approved baseline | Canonical schema `001_canonical_schema_baseline` (`backend/migrations/ddl/canonical_schema_bootstrap.sql`) |
| Working tree | Pre-existing dirty tree (~192 tracked-modified / 201 untracked files at session start) — preserved, not reverted |

---

## 2. Task Objective & Scope

**Objective:** deliver the Document Upload → Promote to Deal vertical slice on the
canonical PostgreSQL model (`app.documents` / `app.document_versions`), with
frontend list/upload/detail/promote UI, tests, and verification.

**In scope**

- Canonical upload (multipart, validation, SHA-256, storage write, metadata + version persistence)
- Tenant-scoped list / detail / status / lifecycle transition
- Promote to deal (tenant-owned target, idempotent, cross-tenant refusal, outbox event)
- Frontend `/documents`, `/documents/upload`, `/documents/{id}` with promote action
- Backend integration tests (disposable PostgreSQL + RLS), frontend vitest, `tsc`, ESLint
- API integration against the running backend on `:8090`
- Browser E2E attempt (reported honestly)

**Out of scope (not touched):** M1–M4 re-opening, deal workflow redesign, accounting,
M6/M7, unrelated cleanup, ADR changes.

---

## 3. Architecture Alignment

| Principle | How M5 satisfies it |
|---|---|
| RP-003 Unified Data Model | Single canonical document model: `app.documents` + `app.document_versions`. No `public.documents` / `document_intake` / `accounting.document_intake` usage. |
| RP-007 Document Management | Metadata, version row, immutable binary + SHA-256, canonical lifecycle states |
| RP-011 / RP-012 | Lifecycle state machine restricted to the DB CHECK constraint; no AI decisions introduced |
| RP-013 Human Control | Promote is an explicit, user-initiated action with explicit target deal |
| RP-017 Security & Tenant Isolation | `app.bind_session` prologue + FORCE RLS (`tenant_id = app.require_tenant_id()`) **and** explicit `tenant_id` predicates; cross-tenant ids resolve as 404 (no existence hints) |
| RP-018 Traceability | Audit trigger rows on `app.documents` + outbox events (`DOCUMENT_UPLOADED`, `DOCUMENT_PROMOTED_TO_DEAL`) |

Package alignment: **C** (C10 canonical tables/RLS), **D** (application service +
repository boundary), **E** (storage composition root reused), **F2** (deployed API
integration), **G** (frontend domain layer).

**Clean target-state decision (explicit):** the legacy document intake stack
(`public.document_intake`, `accounting.document_intake`, `public.documents`,
`deal_document_packages`) does not exist in the canonical database. The M5 routes
and service were written against the canonical tables only; the legacy route module
was replaced rather than layered.

---

## 4. Implementation

### 4.1 Backend

| File | Change |
|---|---|
| `backend/application/document_service.py` | **New.** `DocumentService`: `upload_document`, `list_documents`, `get_document`, `promote_to_deal`, `transition`; validation policy (`MAX_UPLOAD_BYTES = 25 MiB`, extension↔MIME table, MIME aliases, magic-byte sniffing); SHA-256; storage write via composition root; metadata + version insert in one transaction; compensating binary delete on failed metadata write; outbox staging; S3 write-path `storage_op` events (`db_write` / `pipeline_complete`, org-scoped prefix, no document id). |
| `backend/api/routes/documents.py` | **Rewritten** to the canonical contract: `POST /upload` (201), `GET ""` / `GET /list`, `GET /{id}`, `GET /{id}/status`, `POST /{id}/transition`, `POST /{id}/mark-ready`, `POST /{id}/promote-to-deal`, `POST /{id}/bind-to-deal/{deal_id}`. Tenant+actor bound session dependency (`app.bind_session`). |
| `backend/api/router.py` | Legacy `promote_router` is no longer mounted (duplicate path with the canonical promote route); `requirements_router` / `timeline_router` unchanged. |
| `backend/api/routes/promote_to_deal.py` | Documentation note only — module retained solely as the source of requirements/timeline routers; not mounted. |
| `backend/infrastructure/storage/service.py` | Added `build_local_write_adapter()` (write-enabled local adapter, same fail-closed path rules) and `local_upload_root()`; `DOCUMENT_STORAGE_ROOT` override respected. S3 path unchanged (FD-05/FD-09/FD-10 preserved). |
| `backend/config.py` | Added `DOCUMENT_STORAGE_ROOT` (default empty → legacy `/tmp/realtoros-uploads` root). |

**Storage key:** `organizations/{tenant_id}/documents/{document_id}/original{ext}`
(local: absolute path stored in `app.document_versions.storage_path`; S3: object key).

**Validation rejections (HTTP 422 `VALIDATION_ERROR`):** `EMPTY_FILE`,
`FILE_TOO_LARGE`, `UNSUPPORTED_FILE_EXTENSION`, `UNSUPPORTED_MIME_TYPE`,
`MIME_EXTENSION_MISMATCH`, `FILE_CONTENT_MISMATCH`.

**Promote semantics:** `promoted` on first attach; `already_promoted` (idempotent,
200) for the same deal; `CONFLICT` (409) when already attached to a different deal;
`ARCHIVED` documents refused; unknown/foreign deal → 404.

### 4.2 Frontend

| File | Change |
|---|---|
| `frontend/lib/api-client.ts` | `postForm()`; `request()` no longer forces `Content-Type: application/json` for `FormData`; `ApiError.status` as an explicit property (lint). |
| `frontend/lib/api.ts` | Documents domain layer: `DocumentResponse`, `DocumentListResponse`, `PromoteToDealResponse`, `DocumentStatusResponse`, `listDocuments`, `getDocument`, `getDocumentStatus`, `uploadDocument`, `promoteDocumentToDeal`. Unused imports removed. |
| `frontend/app/documents/page.tsx` | Canonical list: title / type / file name / size / lifecycle badge / linked deal; loading, error, empty states. |
| `frontend/app/documents/upload/page.tsx` | **New.** File + title + type + optional deal; client-side hints; server error mapping; redirect to detail. |
| `frontend/app/documents/[id]/page.tsx` | **Rewritten.** Canonical metadata (file, size, MIME, SHA-256, version), linked objects, allowed transitions, and the promote panel (deal selector + idempotent result message). |
| `frontend/tests/documents.test.ts` | **New.** 6 tests against the real backend. |
| `frontend/tests/setup.ts` | jsdom↔undici realm alignment for `FormData`/`File`/`Blob` (so the real upload code path is exercised), `Map.groupBy` polyfill for the vitest reporter on Node 20. |

### 4.3 Test artifacts

| File | Change |
|---|---|
| `backend/tests/integration/test_m5_document_upload_promote.py` | **New.** 17 tests on a disposable PostgreSQL cluster bootstrapped from `canonical_schema_bootstrap.sql`, queries executed as a **non-superuser** role so FORCE RLS is genuinely exercised. |
| `backend/tests/unit/storage/test_storage_logging.py` | The two S3 write-path logging tests were retargeted from the retired legacy route to `DocumentService` (same invariants: org-scoped `key_prefix`, no document id, no `pipeline_complete` on failure). |
| `backend/tests/unit/routes/test_p1_intake_identity.py` | `TestUploadDualWrite` / `TestApiContractShape` skipped with an explicit reason (legacy `document_intake` dual-write no longer exists); polling contract tests retained and passing. |
| `backend/tests/integration/test_document_dual_write_e2e.py`, `backend/tests/integration/test_document_lifecycle_api.py` | Module-level `pytest.mark.skip` with an explicit reason (superseded by the canonical M5 suite; these were already failing pre-M5 because the legacy tables do not exist). |
| `backend/tests/unit/api/test_stage1_stage3_schema_and_d1.py` | The two D1 authentication tests now target the canonical promote/bind routes (same 403 expectation). |
| `browser_e2e_m5.py` | **New.** Selenium script for the documents flow (token injected directly; does not mask logout as success). |

---

## 5. Verification Evidence

### 5.1 Backend — canonical slice (disposable PostgreSQL, RLS enforced)

Environment: PostgreSQL 17.10, socket `/tmp/hermes-pg-m5/sock`, data dir
`/tmp/hermes-pg-m5/data`, schema from `backend/migrations/ddl/canonical_schema_bootstrap.sql`.

```
$ PYTHONPATH=".:backend" venv/bin/python -m pytest \
    backend/tests/integration/test_m5_document_upload_promote.py -q
17 passed, 1 warning in 1.90s
```

Covered: upload success + metadata/version persistence + binary bytes/SHA-256/storage
path consistency; outbox `DOCUMENT_UPLOADED` + audit record; invalid file matrix
(extension, empty, content mismatch, MIME mismatch, oversize); compensation (no orphan
binary on failed metadata write); tenant-scoped list/get; cross-tenant get denied;
**RLS blocks cross-tenant INSERT**; promote success + idempotency + outbox; foreign
deal 404; re-link 409; archived refusal; HTTP contract (201/200/403/404/409/422).

Without `REALTOROS_DISPOSABLE_DSN` the suite skips (17 skipped), so CI without a
disposable cluster is unaffected.

### 5.2 Backend — targeted + regression

```
$ pytest backend/tests/integration/test_m5_document_upload_promote.py \
         backend/tests/unit/storage backend/tests/unit/routes \
         backend/tests/unit/application/test_deal_application_service.py -q
290 passed, 13 skipped, 68 warnings
```

```
$ pytest backend/tests/unit -q --ignore=backend/tests/unit/test_s3_05_ocr_integration.py
177 failed, 3261 passed, 13 skipped, 15 errors
```

The 177 failures / 15 errors are **pre-existing** in the dirty tree and unrelated to
M5: they are concentrated in legacy migration/shape suites
(`test_automation_migrations`, `test_stage1_stage3_schema_and_d1`,
`test_nd2_delivery_migration`, `test_organization_migrations`, `test_sprint*`,
`query/test_projections*`, `ai/*`, `services/knowledge/*`). They assert deleted
legacy migration files (062/063/065/067) or schemas absent from the canonical
baseline. No documents/storage/routes unit test fails.

`backend/tests/unit/test_s3_05_ocr_integration.py` (6 failures) is a pre-existing
modified test file in the dirty tree; `backend/application/storage/reference.py` is
unmodified.

`backend/tests/integration/test_deal_context_resolution.py` (4 failures) is
pre-existing and unrelated (`AsyncMock` transition assertion).

### 5.3 API integration against the running backend (`:8090`)

Backend restarted (`realtoros-api.service`, runs as `xiag`; process recycled, systemd
`Restart=always`). Authenticated as `test@example.com`.

| Check | Result |
|---|---|
| `GET /api/v1/documents` (auth) | `200` `{"items":[],"total":0,...}` |
| `POST /api/v1/documents/upload` (PDF) | `201`, `lifecycle_state=UPLOADED`, sha256 present |
| Upload `.txt` | `422` `UNSUPPORTED_FILE_EXTENSION` |
| `GET /api/v1/documents/{id}` | `200` |
| `POST /{id}/promote-to-deal` (own deal) | `200` `status=promoted` |
| Same promote again | `200` `status=already_promoted` |
| Promote to unknown deal | `404` `NOT_FOUND` |
| Unauthenticated / invalid bearer | `403` |
| Tenant B list | `200`, empty (no leakage) |
| Tenant B `GET` tenant-A document | `404` |
| Tenant B promote tenant-A document | `404` |

Database/storage consistency for the live upload (bound session):

```
document row : (a1abd750…, tenant aaaaaaaa-…-0100, deal fc0d30e2…, UPLOADED, "Live API upload", v1)
version row  : (1, m5-live.pdf, 42 bytes, application/pdf,
                sha256 0ce4bc15baa2f955d58c4ab197a82cc05b794ceaa3089fadce6149e794198b35,
                /tmp/realtoros-uploads/organizations/aaaa…/documents/a1abd750…/original.pdf)
file exists  : True  size 42  sha256 matches DB: True
outbox       : DOCUMENT_UPLOADED, DOCUMENT_PROMOTED_TO_DEAL
audit        : INSERT documents ×1, UPDATE documents ×1
```

### 5.4 Frontend

```
$ npx vitest run
Test Files  6 passed (6)
     Tests  24 passed (24)
```

Includes `tests/documents.test.ts` (6): endpoint building, paginated list contract,
upload → metadata (name/MIME/size/SHA-256) → detail → list containment → status,
unsupported file type `422`, unknown id `404`, promote to unknown deal `404`.

```
$ npx tsc --noEmit      → exit 0
$ npx eslint app/documents lib/api.ts lib/api-client.ts tests/documents.test.ts tests/setup.ts
                        → exit 0 (2 pre-existing `any` warnings in lib/api.ts)
```

`npm run build` (Next.js production build) succeeds and emits the new
`/documents`, `/documents/upload`, `/documents/[id]` routes; the frontend service was
restarted to serve the new bundle.

### 5.5 Browser E2E — **BLOCKED (pre-existing defect)**

`browser_e2e_m5.py` (Firefox/geckodriver, token injected directly):

```
2/7 checks passed
PASS /documents renders the list page CTA
PASS /documents/upload renders the upload form
FAIL auth session persists on /documents
FAIL /documents shows the uploaded document or empty state
FAIL /documents/{id} renders canonical metadata
FAIL detail shows the linked deal (promotion visible)
FAIL auth session persists on detail navigation
```

Root cause (identical to M4 §5.3, **not** an M5 regression): the frontend
`AuthProvider` calls `session()` without the Bearer token, receives 403, and clears
`localStorage['realtor-auth']`. Observed DOM after load:

```
MAIN_TEXT: Документы | Загрузить документ |
           Не удалось загрузить список документов:
           {"detail":"Authentication required. Please provide a valid Bearer token."}
```

So the new UI renders and its error handling works, but no authenticated data can be
displayed in a browser until that pre-existing auth-provider bug is fixed. This is
reported as **BLOCKED**, never as passed.

---

## 6. Findings, Risks, Assumptions

1. **Legacy document stack retired (explicit).** `public.document_intake`,
   `accounting.document_intake`, `public.documents`, `deal_document_packages` are not
   part of the canonical database. Three legacy test artifacts that assert them are
   skipped with explicit reasons rather than deleted (evidence preserved). This is a
   clean-target-state consequence, not a silent removal.
2. **Membership resolution mismatch (pre-existing, out of M5 scope).**
   `get_active_tenant_context` reads `public.organization_members`, which the canonical
   bootstrap does not create (`app.memberships` exists instead). The dev database
   contains the legacy table, so the live API works; the disposable-DB tests override
   the dependency. Flagged for a future governance decision — M5 must not invent an
   identity model.
3. **Duplicate route removal.** The legacy `POST /documents/{id}/promote-to-deal` was
   un-mounted to avoid two handlers for one path; the canonical route (and a
   `bind-to-deal/{deal_id}` alias used by the existing import UI) replaces it.
4. **Dev-database test data created by verification:** tenant `bbbbbbbb-…-0100`
   (`m5-tenant-b@example.com`), property/deal `D-M5-LIVE` (`fc0d30e2-…`), document
   `a1abd750-…` and its binary under `/tmp/realtoros-uploads/…`. No destructive
   operation was performed; no production data touched.
5. **Local storage mode.** With `STORAGE_BACKEND=local` the binary is written to the
   allow-listed local root; S3 writes remain gated by `STORAGE_BACKEND=s3` +
   `STORAGE_S3_WRITES_ENABLED=true` (unchanged FD-05/FD-10 behaviour).
6. **`is_confidential`** is returned from the row default (true) but is not yet
   settable through the upload API — no product decision exists for per-document
   confidentiality at upload time.
7. **Upload ceiling 25 MiB** is a service-level constant; if the platform needs a
   different limit it must be an approved configuration change.

---

## 7. Verdict

**CONDITIONAL PASS**

The canonical Document Upload / Promote to Deal slice is implemented and verified at
the service, database (incl. RLS), HTTP API, and frontend domain/test layers:

- 17/17 canonical integration tests pass on a disposable PostgreSQL with FORCE RLS
  exercised through a non-superuser role;
- live API integration passes for upload, retrieval, promotion, idempotency,
  cross-tenant denial, and authentication failure;
- metadata/version/binary/SHA-256/outbox/audit consistency confirmed on the live dev DB;
- frontend 24/24 vitest, `tsc` clean, ESLint clean on changed files, production build OK.

The condition is the browser E2E, which remains **BLOCKED** by the pre-existing
`AuthProvider.session()` token-clearing defect documented in M4 §5.3 (outside the
authorized M5 scope). No M5 functionality is known to be broken by this report.

---

## 8. Files Changed (M5)

**Backend:** `backend/application/document_service.py` (new),
`backend/api/routes/documents.py`, `backend/api/router.py`,
`backend/api/routes/promote_to_deal.py` (note), `backend/infrastructure/storage/service.py`,
`backend/config.py`, `backend/tests/integration/test_m5_document_upload_promote.py` (new),
`backend/tests/unit/storage/test_storage_logging.py`,
`backend/tests/unit/routes/test_p1_intake_identity.py`,
`backend/tests/integration/test_document_dual_write_e2e.py`,
`backend/tests/integration/test_document_lifecycle_api.py`,
`backend/tests/unit/api/test_stage1_stage3_schema_and_d1.py`.

**Frontend:** `frontend/lib/api-client.ts`, `frontend/lib/api.ts`,
`frontend/app/documents/page.tsx`, `frontend/app/documents/upload/page.tsx` (new),
`frontend/app/documents/[id]/page.tsx`, `frontend/tests/documents.test.ts` (new),
`frontend/tests/setup.ts`, `browser_e2e_m5.py` (new).

**Artifact hashes (sha256):**

| File | SHA-256 |
|---|---|
| `backend/application/document_service.py` | `a48bbe10a3529adf4029092f86f7fe062e623a7645acce251d7c3c0ed7ab6a10` |
| `backend/api/routes/documents.py` | `24f8b552d7a4fd21c6ebb8c2dee12530ae1b9359f76c1ce8c1c2cdeb58b27a48` |
| `backend/tests/integration/test_m5_document_upload_promote.py` | `02ac4b631f2fe1fce1785db525ca7fe80c11710648a842e665c498d3c44108f3` |
| `frontend/tests/documents.test.ts` | `e6da467c291e803152b08e899dbbcbd951d27809b9a613dae2012186417a5a5e` |
| `frontend/app/documents/page.tsx` | `9ea21c5067c53cbd104c7aea30f8706bc4d73c11851bd74736d179960f2a4fea` |
| `frontend/app/documents/upload/page.tsx` | `16b9cf79ed95e3cae16ed50e4ac739e3b6de2243a2ab13d0fdc180a52aa9b1bc` |
| `frontend/app/documents/[id]/page.tsx` | `e3c1a7cd403f8a90f6470a8e27d95f6cfb1e9880c57cdb8b28d94dd8d11f4a03` |

---

## 9. Next Authorized Action

1. Independent review by Antigravity of this report and the artifacts above.
2. Owner decision on the pre-existing frontend `AuthProvider.session()` defect — it
   blocks browser E2E for M4 **and** M5 and is not covered by either task's scope.
3. Owner decision on the `public.organization_members` vs `app.memberships` identity
   gap (finding 2) before any task that depends on membership resolution.
4. No subsequent phase (M6/M7) is authorized by this report.
