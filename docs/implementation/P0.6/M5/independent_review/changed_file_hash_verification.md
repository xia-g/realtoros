# M5 Independent Review — Changed-File & Hash Verification

## Artifact hash verification (byte-exact, reproduced)

| File | Reported sha256 | Verified |
|---|---|---|
| `backend/application/document_service.py` | `a48bbe10a3529adf4029092f86f7fe062e623a7645acce251d7c3c0ed7ab6a10` | MATCH |
| `backend/api/routes/documents.py` | `24f8b552d7a4fd21c6ebb8c2dee12530ae1b9359f76c1ce8c1c2cdeb58b27a48` | MATCH |
| `backend/tests/integration/test_m5_document_upload_promote.py` | `02ac4b631f2fe1fce1785db525ca7fe80c11710648a842e665c498d3c44108f3` | MATCH |
| `frontend/tests/documents.test.ts` | `e6da467c291e803152b08e899dbbcbd951d27809b9a613dae2012186417a5a5e` | MATCH |
| `frontend/app/documents/page.tsx` | `9ea21c5067c53cbd104c7aea30f8706bc4d73c11851bd74736d179960f2a4fea` | MATCH |
| `frontend/app/documents/upload/page.tsx` | `16b9cf79ed95e3cae16ed50e4ac739e3b6de2243a2ab13d0fdc180a52aa9b1bc` | MATCH |
| `frontend/app/documents/[id]/page.tsx` | `e3c1a7cd403f8a90f6470a8e27d95f6cfb1e9880c57cdb8b28d94dd8d11f4a03` | MATCH |

## Working-tree classification

- Total status entries at review: 407 (132 tracked-modified + 207 untracked +
  remainder). This is a **shared pre-existing dirty tree**; not all changes are
  M5's.
- M5 subset:
  - **Tracked modified:** `backend/api/router.py`,
    `backend/api/routes/documents.py`, `backend/config.py`,
    `backend/infrastructure/storage/service.py`,
    `frontend/app/documents/page.tsx`, `frontend/app/documents/[id]/page.tsx`,
    `frontend/lib/api-client.ts`.
  - **Untracked (new):** `backend/application/document_service.py`,
    `backend/tests/integration/test_m5_document_upload_promote.py`,
    `frontend/app/documents/upload/page.tsx`, `frontend/lib/api.ts`,
    `frontend/tests/documents.test.ts`, `frontend/tests/setup.ts`,
    `browser_e2e_m5.py`.
- No reset/checkout/clean/stash/commit/rewrite performed. File counts differ
  from the report's stated baseline because agents share the worktree; this does
  not affect the hash-verified M5 artifacts.
