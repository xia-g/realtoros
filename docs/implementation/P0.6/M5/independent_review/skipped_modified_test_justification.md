# M5 Independent Review — Skipped / Modified Test Justification

## Skipped (with explicit reasons)

| File / class | Reason given | Independent assessment |
|---|---|---|
| `backend/tests/unit/routes/test_p1_intake_identity.py` `TestUploadDualWrite`, `TestApiContractShape` | Legacy `public.document_intake`/`accounting.document_intake` dual-write removed from canonical target state | **Justified.** Those tables are not in the canonical bootstrap; canonical upload is covered by `test_m5_document_upload_promote.py`. Polling contract tests retained and pass. |
| `backend/tests/integration/test_document_dual_write_e2e.py` | Superseded by canonical M5 suite; legacy tables absent | **Justified.** Already failing pre-M5 for the same reason (missing legacy tables). |
| `backend/tests/integration/test_document_lifecycle_api.py` | Legacy intake/lifecycle API contract superseded by `app.documents` | **Justified.** Unauthenticated upload + pipeline_stage are legacy-only; canonical lifecycle covered in M5 suite. |

## Modified (retargeted, not weakened)

| File | Change | Assessment |
|---|---|---|
| `backend/tests/unit/api/test_stage1_stage3_schema_and_d1.py` | 2 D1 auth tests retargeted from `promote_to_deal.router` to `documents.router` (same 403 expectation) | **Justified** — route moved to canonical impl; contract (auth required) preserved. |
| `backend/tests/unit/storage/test_storage_logging.py` | 2 S3 write-path logging tests retargeted from retired legacy route to `DocumentService` | **Justified** — same invariants (org-scoped key_prefix, no document id, no pipeline_complete on failure). |

## Active contract loss?

The **legacy document-intake API contract is intentionally retired** under the
approved clean target-state (Package C). No canonical contract is lost: the
canonical document API is covered by the 17-test integration suite + 6 frontend
document tests. Skipped tests are not treated as passed.
