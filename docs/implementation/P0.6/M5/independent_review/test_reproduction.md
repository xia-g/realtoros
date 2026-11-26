# M5 Independent Review — Test Reproduction Evidence

All commands run read-only against the existing working tree; no state-changing
tests executed.

## 17 canonical integration tests (real PostgreSQL 17.10 + FORCE RLS)

```
REALTOROS_DISPOSABLE_DSN="postgresql+asyncpg://postgres@/postgres?host=/tmp/hermes-pg-m5/sock&port=55432" \
REALTOROS_DISPOSABLE_DATA_DIR="/tmp/hermes-pg-m5/data" \
PYTHONPATH=".:backend" venv/bin/python -m pytest \
  backend/tests/integration/test_m5_document_upload_promote.py -q
=> 17 passed, 1 warning in 1.79s
```
Cluster: `/tmp/hermes-pg-m5/data`, socket `/tmp/hermes-pg-m5/sock`, port 55432,
`app.documents` + `app.document_versions` present. Non-superuser `m5_rls_user`
exercises RLS.

## Targeted suite (report claim reconciled)

```
pytest test_m5_document_upload_promote.py backend/tests/unit/storage \
       backend/tests/unit/routes backend/tests/unit/application/test_deal_application_service.py
```
- Without DSN: **273 passed, 30 skipped** (17 M5 tests skipped without DSN + 13 other skips).
- With DSN the 17 M5 tests pass → **≈290 passed, 13 skipped** — matches report §5.2.

## Frontend

```
npx vitest run        => 6 files / 24 tests passed (incl. tests/documents.test.ts 6)
npx tsc --noEmit      => exit 0
npx eslint app/documents lib/api.ts lib/api-client.ts tests/documents.test.ts tests/setup.ts
                      => exit 0 (2 pre-existing no-explicit-any warnings)
```

## Pre-existing failures (NOT M5)

`backend/tests/unit/api/test_stage1_stage3_schema_and_d1.py`:
**11 failed / 236 passed**. The 11 assert archived legacy migrations 062/063/065/067
under `backend/migrations/versions/` — those files are in `legacy_archive/` (pre-M5
target-state move). M5's only change to this file retargeted the 2 D1 auth tests to
the canonical `documents` router (both pass).

## Browser E2E (independent repro)

Firefox headless, `m5_review_auth_repro.py`:
```
TOKEN at /clients: eyJhbG...   BODY: ... Authentication required
TOKEN at /documents: None      VERDICT_TOKEN_CLEARED: True
```
Identical to M4 §5.3 — pre-existing AuthProvider defect, not M5.
