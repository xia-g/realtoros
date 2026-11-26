# M5 Independent Review — Storage Integrity

**Verdict for this area: PASS**

Evidence file: `backend/application/document_service.py` (sha256 `a48bbe10a3529adf4029092f86f7fe062e623a7645acce251d7c3c0ed7ab6a10`).

| Control | Location | Verified |
|---|---|---|
| 25 MiB ceiling | `MAX_UPLOAD_BYTES`; route reads `MAX+1` | yes |
| Extension allowlist | `ALLOWED_EXTENSION_MIME` | yes |
| MIME validation + aliases | `_canonical_mime`, `MIME_EQUIVALENTS` | yes |
| Magic-byte sniffing | `_MAGIC_PREFIXES` in `validate_upload` | yes |
| SHA-256 | `hashlib.sha256(content).hexdigest()` → `sha256_hash` | yes |
| Storage key | `organizations/{tenant}/documents/{doc}/original{ext}` (local) | yes |
| Tenant-scoped path | tenant id in path/prefix | yes |
| Transactional metadata+version | `_insert_document` + `_insert_version` + outbox, single session, flush in try | yes |
| Compensating delete on DB failure | `except → _delete_binary() → raise` (lines 308-323) | yes |
| Storage-write failure | `_store_binary` raises before DB writes | yes |
| Orphan test | `test_upload_compensates_file_when_metadata_write_fails` — asserts no orphan binary | PASS |
| Local adapter path safety | `LocalStorageAdapter` resolve + `is_relative_to` allowlist, symlink/traversal rejection, `allow_writes` gated | yes |
| S3 write gating | only when `STORAGE_BACKEND=s3` and `STORAGE_S3_WRITES_ENABLED` | yes (unchanged FD-05/10) |

Non-blocking: S3 key omits extension (`…/original`) while local appends
`original{ext}`. Functional; documented in report §4.1.
