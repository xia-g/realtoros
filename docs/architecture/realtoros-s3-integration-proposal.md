# RealtorOS S3 Integration Proposal

> Status of this revision: frozen decisions FD-01..FD-11 applied verbatim. This is a design
> document only — it contains no executable code, no migration SQL, and no runtime configuration.
> All previously-PARTIAL review areas (review v1: areas 1, 2, 4, 10, 11, 12, 13, 15, 16, 19)
> are now RESOLVED by the corresponding frozen decision.

## 1. Current State

### Infrastructure Ready
- Nextcloud 34.0.2 (cloud.spcnn.ru) — available
- TLS certificates — available
- PostgreSQL 17 — available
- Redis — available
- MinIO native deployment — available
- MinIO isolation (localhost:9000) — available
- S3 service account `realtoros-storage` — available

### Current Storage Implementation
- **Canonical metadata**: `public.document_intake` stores document metadata. Historically a single
  opaque `storage_uri` column held a local absolute filesystem path. Per FD-01 this column is now
  treated as **LEGACY ONLY** — it is retained for backward reads of old local files and is never
  written for new objects.
- **Direct file I/O**: `documents.py`, `ocr_step.py`, `document_lifecycle.py` currently read/write
  local disk directly. These paths are being replaced by the storage abstraction.
- **No abstraction layer**: A Storage Port/Adapter interface set is introduced by this design.
- **Storage locations** (legacy): `UPLOAD_DIR = os.path.join(settings.DATA_DIR, "uploads")` or
  `/tmp/realtoros-uploads`. New objects are no longer written to local disk (FD-05).
- **OCR integration**: `http://127.0.0.1:8001` multipart upload (unchanged per FD-08).
- **Document tables**: `public.document_intake` + `accounting.document_intake`.

### Problem
Hardcoded local filesystem storage prevents:
- Scalability beyond a single server
- Multi-region deployment
- Storage tiering / archival
- Infrastructure flexibility
- Disaster recovery

## 2. Problem

The existing design couples document binary storage to the local filesystem through a single opaque
`storage_uri`. This coupling:
- Blocks adoption of S3/MinIO as a primary, scalable, multi-tenant object store.
- Conflates the canonical document identity with a physical file path, making provider swaps unsafe.
- Lacks a defined consistency contract between a successful object write and the database commit,
  leaving failed-upload orphans undefined.
- Allows the storage adapter to be a silent fallback target, breaking the fail-closed guarantee.

These are resolved by FD-01..FD-11 (see individual sections). This section records the problem space
only; no alternative selection is reconsidered.

## 3. Goals / Non-Goals

### Goals
- Implement an S3-compatible storage abstraction (MinIO backend) via a Port/Adapter pattern.
- Preserve backward compatibility for legacy local-file reads (read-only).
- Maintain `public.document_intake` as the canonical document metadata source.
- Enforce organization (tenant) isolation on every storage path.
- Support large files with streaming.
- Add observability and monitoring for storage operations.
- Define a mandatory orphan reconciliation process.
- Guarantee fail-closed startup when S3 writes are enabled.

### Non-Goals
- Production code implementation (design only).
- Database schema migration authoring (separate phase; this doc specifies the column model).
- Legacy file migration tooling (separate phase).
- Public `files.spcnn.ru` endpoint.
- Direct MinIO console exposure.
- OCR architecture changes (FD-08: unchanged).
- Core Nextcloud modifications.

## 4. Storage Boundary

### Storage Domain Boundary
Storage abstraction lives at the **infrastructure / application level**, not within the Document
bounded context (FD-09).

**Ownership**:
| Component | Owner |
|-----------|-------|
| Binary object | Storage abstraction layer |
| Storage metadata (provider, bucket, key, checksum, size, mime) | Storage abstraction layer |
| Document metadata | Document bounded context |
| Storage state machine (PENDING/STORED/READY) | Application persistence / read model (NOT domain) |
| Storage key | Storage abstraction layer |
| Content type | Storage abstraction layer |
| File size | Storage abstraction layer |

The Document domain entity owns document lifecycle only. Storage fields (provider, bucket, key,
checksum) are represented by an application/infrastructure `StorageObjectRef` value object and are
**not** infrastructure logic living inside the domain entity (FD-09).

## 5. Canonical Identity

### Canonical Binary Storage Identity (FD-01)
`storage_uri` is **NOT** the canonical identity for new objects. The canonical representation is a
set of split columns on the document record:

- `storage_provider` — `'local'` | `'s3'`
- `storage_bucket` — NULL for local
- `storage_key` — NULL for local
- `storage_version_id` — nullable (S3 version id)
- `checksum_sha256` — SHA-256 of the object bytes
- `size_bytes` — object size
- `mime_type` — content type

Rules:
- **Legacy rows**: `storage_provider = 'local'`, `storage_uri = '/abs/path'`, `storage_bucket` and
  `storage_key` are NULL. `storage_uri` is legacy-only and is never written for new objects.
- **New objects**: `storage_provider = 's3'`, `storage_bucket` and `storage_key` populated,
  `storage_uri = NULL`. A `s3://` URI is **never** stored as canonical identity.

### Canonical Document Metadata Source (invariant)
`public.document_intake` remains the canonical document metadata source. Binary content identity is
the split-column `StorageObjectRef`; the binary bytes live in the storage backend. The reference
(`storage_key`) links the document to its binary object.

### Event Contracts
Storage events are separate from document lifecycle events:
- `document_uploaded` — Document event
- `object_stored` — Storage event
- `object_accessed` — Storage audit event

## 6. Port Contract

### Storage Port
The storage layer is exposed through an `ObjectStoragePort` protocol with the following operations
(described, not implemented here):
- `put` — store an object at a key with metadata, returning object metadata.
- `get` — retrieve object bytes by key.
- `get_to_temp` — materialize an object to a secure scoped temp location for processing (used by OCR, FD-08).
- `exists` — check object presence by key.
- `stat` — return object metadata (size, checksum, version) by key.
- `delete` — remove an object by key.

Adapters implement this port. The port is provider-agnostic; application code never parses
filesystem paths or constructs provider URIs.

## 7. Adapter Design

### LocalStorageAdapter (FD-05)
- **Purpose**: Legacy compatibility — READ ONLY after S3 enablement.
- **Read**: permitted for legacy local files referenced by `storage_uri`.
- **Write**: prohibited once S3 writes are enabled. A write attempt in S3-enabled mode is an error.
- **No fallback**: there is no S3-failure → local-write path. A storage failure surfaces as
  `UploadFailed` / `StorageUnavailable` (invariant). The adapter performs safe path validation and
  path-traversal protection for reads only.

### S3StorageAdapter (FD-05)
- **Purpose**: Primary storage backend for new objects (MinIO/S3-compatible).
- **Features**:
  - MinIO/S3-compatible API with the `realtoros-storage` service credentials.
  - Private bucket (`realtoros-private`), no public ACL.
  - Multipart upload for large files.
  - Checksum validation (SHA-256) on write.
  - Retries and timeout handling for transient network errors.
  - Writes the required object metadata (see FD-04).

## 8. Object Naming

### Deterministic Object Key Scheme (FD-02)
Original document object:
```
organizations/{organization_id}/documents/{document_id}/original
```
Derived artifacts (OCR output, thumbnails, etc.):
```
organizations/{organization_id}/documents/{document_id}/artifacts/{artifact_type}/{artifact_id}
```
Characteristics:
- **Deterministic**: the key is computable from trusted `organization_id` and `document_id`, with no
  random/UUID segment. Re-uploads target the same key (versioned by `storage_version_id`).
- **Organization isolation**: enforced by the `organizations/{org_id}/` prefix.
- **Filename never in key**: the original filename lives only in object metadata, never in the key.
- **No PII in keys**: organization and document identifiers only.

## 9. Tenant Isolation

### Enforcement Strategy (FD-07)
Isolation is enforced by trusted resolution, not by the adapter:
1. **Actor resolution**: `organization_id` is NEVER taken from the user payload.
2. **Membership resolution**: `actor → membership → resolved org_id`.
3. **Org-scoped document**: the document is created/scoped within the resolved organization.
4. **Trusted key**: the object key is derived from the trusted `org_id`.
5. **Validated ref**: the adapter receives an already-validated `StorageObjectRef`.

**Adapter does NO business authorization** (FD-07). The adapter may perform a defensive key-prefix
check, but authorization is the application's responsibility, resolved upstream from a trusted
membership chain. Single service account serves multiple organizations; isolation relies on the
application-scoped key, not on per-tenant bucket policy alone.

## 10. Upload Flow

### Write Path and Consistency Contract (FD-03)
S3 and Postgres cannot be made atomic via a distributed transaction; the design uses local DB
transaction + S3 write + compensating orphan reconciliation (eventual consistency).

**Order of operations**:
1. Generate `document_id`.
2. Compute the deterministic key (`organizations/{org_id}/documents/{doc_id}/original`, FD-02).
3. S3 `PUT` the object.
4. Verify checksum (SHA-256).
5. Commit the database transaction (split columns populated, FD-01).
6. On DB failure → the object is an **orphan candidate**; reconciliation deletes it after a grace
   period (FD-04). The in-handler compensating delete is **not** the sole mechanism.

**Storage state machine (FD-03 clarification)**: the states
`PENDING → S3 PUT → STORED → DB COMMIT → READY` live in **application persistence / the read model**,
as a separate infrastructure state machine. They are **not** part of the Document domain entity
lifecycle.

### Failure Modes
- **S3 PUT fails** (before DB commit): the upload fails with `UploadFailed` / `StorageUnavailable`.
  No DB row is committed; no local write fallback occurs (FD-05).
- **DB commit fails** (after S3 PUT): object remains as an orphan candidate for reconciliation
  (FD-04), never silently adopted.

### Status: RESOLVED
Review areas 10 (upload transaction boundary), 11 (S3 success + DB failure), and 12 (DB success +
S3 failure) are RESOLVED by FD-03 + FD-04 + FD-05.

## 11. OCR Flow

### OCR Read Path (FD-08)
OCR architecture is unchanged. The flow:
1. `StoragePort.get_to_temp()` materializes the object to a secure, scoped temp location
   (`/tmp/realtor_ocr`, validated by the security layer).
2. The temp file is uploaded to the existing multipart OCR API at `127.0.0.1:8001`.
3. The result is processed.
4. The temp file is cleaned up after OCR completion.

The direct `open(storage_uri)` pattern is removed after S3-05; all OCR input flows through
`get_to_temp()`. The scoped temp file at `/tmp/realtor_ocr` is the accepted boundary exception to
the "no direct filesystem dependency" rule and is documented as such.

### Status: RESOLVED
Review area 13 (OCR temporary-file strategy) is RESOLVED by FD-08.

## 12. Download Flow

### Download Strategy
Downloads are served by the backend through the storage abstraction (streaming from the adapter),
not by exposing MinIO directly. MinIO presigned URLs would require public access and are not used;
a `files.spcnn.ru` CDN gateway is a separate infrastructure effort.

- **Backend streaming**: `FileResponse`-style streaming from the storage adapter.
- **Security**: time-limited access, organization validation, rate limiting, and audit logging are
  applied at the application layer.

## 13. Persistence Model

### Canonical Column Model (FD-01)
New and migrated objects use the split columns described in §5 (Canonical Identity):
`storage_provider`, `storage_bucket`, `storage_key`, `storage_version_id`, `checksum_sha256`,
`size_bytes`, `mime_type`. Legacy rows keep `storage_uri` for local-file reads only.

### Storage State in the Read Model (FD-03)
The `PENDING / STORED / READY` storage state is persisted in the application/read model as a
dedicated infrastructure state, separate from the Document domain lifecycle. This is what enables
reconciliation and crash recovery without polluting the domain entity.

### Orphan Reconciliation Model (FD-04)
Reconciliation is mandatory and operates by **known prefix / age window**, never by scanning the
entire bucket without bounds. Each S3 object carries metadata:
- `x-amz-meta-document-id`
- `x-amz-meta-organization-id`
- `x-amz-meta-checksum-sha256`

The reconciler: scans a known prefix within an age window → finds objects older than the grace
period with no matching DB record → marks them → hard-deletes only after a policy threshold. A
**dry-run mode** is required, and the reconciler **emits metrics** (orphan counts, scanned counts).

### Status: RESOLVED
Review areas 4 (DB persistence model) and 16 (retry/idempotency) are RESOLVED by FD-01, FD-03,
and FD-04.

## 14. Error Model

### Application Errors
- `StorageError` — base storage exception.
- `StorageUnavailable` — storage backend unreachable.
- `ObjectNotFound` — object does not exist.
- `ChecksumMismatch` — checksum verification failed.
- `UploadFailed` — upload operation failed (includes the S3-succeeded/DB-failed case, FD-03).
- `AccessDenied` — access violation (defensive; primary authz is application-level, FD-07).
- `InvalidStorageReference` — invalid storage reference format.

### Invariants
- S3 failure is surfaced as `UploadFailed` / `StorageUnavailable`; it never downgrades to a local
  write (FD-05).
- Retryable errors: transient network timeouts. Non-retryable: authentication/permission errors.
- User-facing messages are sanitized; internal details are logged.

## 15. Delete Semantics

### Archive/Delete Contract (FD-11)
Document archive/delete does **NOT** synchronously physically delete the object. Instead:
1. The document is marked deleted and a `deletion_eligibility_timestamp` is set.
2. A cleanup worker hard-deletes the physical object only after the retention window elapses.
3. An audit record and a rollback window are maintained.

This decouples logical document deletion (Document bounded context) from physical object deletion
(storage abstraction layer) and preserves a recovery window.

### Orphan Cleanup
Orphan objects (FD-04) are removed by the reconciler per its mark-then-delete policy, independent
of document deletion.

### Status: RESOLVED
Review area 15 (delete/archive semantics) is RESOLVED by FD-11.

## 16. Observability

### Metrics
- `storage_upload_total` / `storage_upload_failures_total`
- `storage_download_total` / `storage_download_failures_total`
- `storage_bytes_written_total` / `storage_bytes_read_total`
- `storage_latency` (histogram)
- `storage_orphans_total` (gauge, emitted by the reconciler, FD-04)

### Structured Logging
Each operation logs: timestamp, document_id, organization_id, storage_provider, object_key,
operation, duration_ms, status, bytes, and checksum.

### Monitoring Alerts
- Upload failure rate exceeds threshold.
- Download latency exceeds threshold.
- Orphan objects detected (reconciler metric).
- Storage backend unresponsive.

## 17. Configuration

### Fail-Closed Startup (FD-06)
When S3 writes are enabled (`STORAGE_S3_WRITES_ENABLED = 1`), the application probes the S3
endpoint reachability, bucket existence, credential validity, and read-write permission. **On any
probe failure the application startup FAILS.** There is no local fallback at startup. This is a
hard invariant: S3-enabled mode never silently degrades to local storage.

### Credential Handling
Storage credentials are supplied via environment/secret stores and are never logged, stored in the
database, or written into object metadata.

## 18. Feature Flags

### Exactly Three Flags (FD-10)
The design uses exactly three feature flags:
- `STORAGE_BACKEND` — `s3` | `local`
- `STORAGE_S3_WRITES_ENABLED` — `0` | `1`
- `STORAGE_LEGACY_READ_FALLBACK_ENABLED` — `0` | `1`

### Transition Sequence
The supported rollout tuple sequence is:
```
(s3, 0, 1) → (s3, 1, 1) → (s3, 1, 0)
```
That is: S3 backend with writes off and legacy read fallback on → S3 writes on (legacy reads still
allowed) → legacy read fallback off (S3-only). No other flag combinations are part of the design.

### Status: RESOLVED
Review area 19 (feature flags — count + fail-closed) is RESOLVED by FD-10 and FD-06.

## 19. Rollout Stages

### Staged Rollout
- S3-00: Design Freeze
- S3-01: Storage Port + Local Adapter
- S3-02: S3 Adapter Implementation
- S3-03: New Upload Write Path (Development)
- S3-04: OCR Read Path (Development)
- S3-05: E2E Testing (Staging) — removal of direct `open(storage_uri)`
- S3-06: Production Flag Enablement (fail-closed startup enforced, FD-06)
- S3-07: Legacy Migration Planning
- S3-08: Production Migration Execution

### GO/NO-GO Criteria
- **S3-03 (Upload Path)**: all new uploads to S3; legacy reads still work; no data loss; within SLA.
- **S3-06 (Production)**: staging stability, performance benchmarks met, security audit passed,
  rollback procedures tested, fail-closed startup verified.

## 20. Migration Strategy

### Legacy Object Migration (separate phase)
Legacy local files are migrated to S3 in a later phase, outside this design doc. The migration:
- Discovers legacy rows by `storage_provider = 'local'`.
- Verifies the local file exists, computes its SHA-256 checksum, and uploads it to the
  deterministic S3 key (FD-02).
- Updates the split columns (`storage_provider = 's3'`, `storage_bucket`, `storage_key`) and clears
  `storage_uri`.
- Retains `storage_uri` only until the migration is verified, then it becomes legacy-dead; this
  design does not prescribe its active removal.

The migration is idempotent, resumable, supports dry-run, and maintains a complete audit log.

## 21. Security

### Security Controls
1. Path-traversal protection on legacy local reads.
2. Malicious filename handling — filenames live only in metadata (FD-02).
3. MIME spoofing prevention — magic-byte validation.
4. Oversized upload protection — file size limits.
5. Object overwrite protection — deterministic key + versioning (`storage_version_id`).
6. Predictable-key protection — deterministic key derived from trusted org/doc id only (FD-07).
7. Tenant-escape prevention — trusted `organization_id` resolution (FD-07).
8. Credential leakage protection — no secrets in logs/DB/object metadata.
9. SSRF protection — fixed endpoint configuration.
10. Presigned URL lifetime — avoided; backend streaming used instead.

### Threat Model
- External attackers: file upload attacks, DoS.
- Internal attackers: cross-organization data access (mitigated by FD-07).
- System vulnerabilities: path traversal, injection.
- Infrastructure attacks: MinIO compromise, network attacks.

### Defense in Depth
- Application layer: input validation, access control (trusted org resolution).
- Storage layer: private bucket, encryption, object metadata tags.
- Network layer: firewall rules, isolated MinIO (localhost:9000).
- Monitoring layer: anomaly detection, audit logs.

## 22. Risks

### Technical Risks
| Risk | Likelihood | Impact | Mitigation |
|------|------------|--------|------------|
| S3 performance degradation | Medium | High | Performance testing, caching |
| Data corruption during migration | Low | Critical | Checksums, validation, rollback |
| Backward compatibility issues | Low | Medium | Feature flags, legacy read fallback |
| OCR integration failures | Medium | Medium | `get_to_temp` temp-file path (FD-08) |

### Operational Risks
| Risk | Likelihood | Impact | Mitigation |
|------|------------|--------|------------|
| Service account compromise | Low | Critical | Regular rotation, access controls |
| Storage backend unavailability | Low | High | Fail-closed startup, alerting |
| Migration errors | Medium | High | Dry runs, rollback procedures |
| Performance regression | Medium | Medium | Load testing, monitoring |

### Business Risks
| Risk | Likelihood | Impact | Mitigation |
|------|------------|--------|------------|
| Downtime during migration | Low | High | Staged deployment, rollback |
| Data loss | Low | Critical | Backups, verification |
| User experience impact | Medium | Medium | Communication, monitoring |

## 22. Alternatives Considered

These alternatives were evaluated during design and are recorded for traceability. They are
**frozen as rejected**; this revision does not reconsider them.

- **Alternative 1: Direct MinIO API** — rejected; abstraction provides flexibility and testability.
- **Alternative 2: Separate Document Binary Table** — rejected; extend the existing
  `document_intake` schema with split storage columns (FD-01).
- **Alternative 3: Cloud Storage Only** — rejected; gradual migration preserves legacy reads.
- **Alternative 4: Hybrid Storage** — rejected; single backend per object.

## 24. Decision

### Final Architecture
The design adopts the `ObjectStoragePort` + adapter pattern with a split-column canonical identity
and a deterministic, tenant-scoped object key. All consistency, isolation, fallback, flag, and delete
semantics follow FD-01..FD-11 verbatim. Alternatives are frozen as rejected (see §22) and are not
reconsidered here.

### Key Decisions (frozen)
1. **Canonical identity**: split columns; `storage_uri` is legacy-only (FD-01).
2. **Object key**: deterministic `organizations/{org}/documents/{doc}/original` + artifacts (FD-02).
3. **Consistency**: local DB transaction + S3 write + compensating orphan reconciliation; the
   PENDING/STORED/READY state machine lives in the read model, not the domain (FD-03).
4. **Orphan reconciliation**: mandatory, prefix/age-window scoped, dry-run capable, metric-emitting (FD-04).
5. **LocalStorageAdapter**: read-only after S3 enablement; no S3-fail→local-write (FD-05).
6. **Fail-closed startup**: S3-write mode fails startup on any probe failure (FD-06).
7. **Tenant isolation**: trusted `actor → membership → org_id` resolution; adapter does no authz (FD-07).
8. **OCR**: unchanged; `get_to_temp()` temp-file flow (FD-08).
9. **Storage fields**: represented as `StorageObjectRef`, not domain logic (FD-09).
10. **Feature flags**: exactly three (FD-10).
11. **Delete**: sets `deletion_eligibility_timestamp`; physical delete deferred (FD-11).

### Implementation Priority
Storage Port + Local Adapter → S3 Adapter → Upload Path → OCR Path → E2E → Production Enablement →
Legacy Migration (separate phase).

## 25. Acceptance Criteria

### Functional Criteria
- [ ] New uploads store objects in MinIO under the deterministic key (FD-02).
- [ ] New object identity uses split columns; `storage_uri` is legacy-only (FD-01).
- [ ] Legacy local files remain readable via LocalStorageAdapter (read-only).
- [ ] Organization isolation enforced via trusted `org_id` resolution (FD-07).
- [ ] Large-file support via multipart streaming.
- [ ] Checksum (SHA-256) validation on upload (FD-01, FD-03).
- [ ] Orphan reconciliation runs by prefix/age window with dry-run and metrics (FD-04).
- [ ] Fail-closed startup when S3 writes enabled (FD-06).
- [ ] No S3-failure → local-write fallback (FD-05).
- [ ] Document delete sets eligibility timestamp; physical delete deferred (FD-11).
- [ ] Monitoring and alerting in place.

### Non-Functional Criteria
- [ ] Performance: upload SLA met for representative file sizes.
- [ ] Reliability: storage failure surfaces as `UploadFailed`/`StorageUnavailable`.
- [ ] Security: no cross-tenant access; no secret leakage.
- [ ] Scalability: concurrent uploads handled.
- [ ] Observability: complete audit trail and orphan metrics.

### Operational Criteria
- [ ] Rollback procedures tested (flag transition `(s3,0,1)→(s3,1,1)→(s3,1,0)`).
- [ ] Monitoring alerts configured.
- [ ] Documentation updated.
- [ ] Migration plan documented (separate phase).

---

## REALTOROS S3 INTEGRATION PROPOSAL — FINAL DECISION FORMAT

**STATUS: READY WITH CONDITIONS (pending re-review)**

**Canonical binary storage:** S3/MinIO with organization isolation. Identity is the split-column
`StorageObjectRef` (provider, bucket, key, version, checksum, size, mime). A `s3://` URI is never
stored as canonical (FD-01).

**Canonical document metadata:** `public.document_intake` (unchanged). `storage_uri` retained
legacy-only for old local files; never written for new objects (FD-01).

**Storage port:** `ObjectStoragePort` with adapter pattern (`put`, `get`, `get_to_temp`, `exists`,
`stat`, `delete`). Provider-agnostic; no path/URI parsing in app code (FD-09).

**Write backend:** `S3StorageAdapter` (MinIO localhost:9000), private bucket, no public ACL.
LocalStorageAdapter is read-only after S3 enablement; no S3-fail→local-write (FD-05).

**Legacy read backend:** `LocalStorageAdapter` in read-only fallback mode for `storage_provider='local'`
rows (FD-05, FD-10).

**Object key scheme:** `organizations/{organization_id}/documents/{document_id}/original`;
artifacts at `.../artifacts/{artifact_type}/{artifact_id}`. Filename in metadata only (FD-02).

**Tenant isolation:** Trusted `actor → membership → org_id` resolution; key from trusted org_id;
adapter does NO business authz (FD-07).

**DB change:** Extend `document_intake` with split storage columns
(`storage_provider`, `storage_bucket`, `storage_key`, `storage_version_id`, `checksum_sha256`,
`size_bytes`, `mime_type`). `storage_uri` legacy-only (FD-01).

**Download strategy:** Backend streaming through the storage abstraction; no public presigned URLs.

**OCR strategy:** `StoragePort.get_to_temp()` → scoped `/tmp/realtor_ocr` → existing multipart OCR
API (127.0.0.1:8001) → cleanup. Direct `open(storage_uri)` removed after S3-05 (FD-08).

**Feature flags:** Exactly three — `STORAGE_BACKEND` (s3|local), `STORAGE_S3_WRITES_ENABLED` (0|1),
`STORAGE_LEGACY_READ_FALLBACK_ENABLED` (0|1). Transition `(s3,0,1)→(s3,1,1)→(s3,1,0)` (FD-10).

**Migration strategy:** Separate phase; idempotent, resumable, dry-run, audit-logged; legacy
`storage_uri` cleared after verified upload to deterministic S3 key (FD-02, FD-11).

**Architecture changes required:**
- Storage abstraction layer (`ObjectStoragePort` + adapters).
- Upload path: gen id → compute key → S3 PUT → checksum verify → DB txn → orphan candidate on DB
  fail (FD-03). Storage state machine (PENDING/STORED/READY) in the read model, not the domain.
- Mandatory orphan reconciliation by prefix/age window with dry-run and metrics (FD-04).
- OCR read path via `get_to_temp` (FD-08).
- Fail-closed startup probe when S3 writes enabled (FD-06).
- Document delete → `deletion_eligibility_timestamp`; deferred physical delete (FD-11).

**Implementation stages:** S3-00 Design Freeze → S3-01 Port+Local Adapter → S3-02 S3 Adapter →
S3-03 Upload Path → S3-04 OCR Path → S3-05 E2E → S3-06 Production Enablement → S3-07/08 Legacy
Migration (separate phase).

**Resolved Design Questions (previously open / PARTIAL):**
- **Q1 — storage_uri fate:** Legacy-only; never canonical for new objects (FD-01). RESOLVED.
- **Q2 — DB↔Object-Storage consistency:** Local DB txn + S3 write + compensating orphan
  reconciliation; explicit PENDING/STORED/READY state machine in read model (FD-03, FD-04).
  RESOLVED.
- **Q3 — Tenant isolation:** Trusted org_id resolution; adapter does no authz (FD-07). RESOLVED.
- **Q4 — LocalStorageAdapter reader-only:** Read yes, write no after S3 enablement; S3 failure is an
  error, never local fallback (FD-05). RESOLVED.
- **Q5 — OCR migration path:** `get_to_temp` temp-file flow; direct `open(storage_uri)` removed
  after S3-05 (FD-08). RESOLVED.
- **Q6 — Feature flags:** Exactly three flags with defined transition tuple; fail-closed startup
  (FD-10, FD-06). RESOLVED.

**Risks:**
- Migration complexity (mitigation: thorough testing, dry-run).
- Performance regression (mitigation: load testing).
- Backward compatibility (mitigation: feature flags, legacy read fallback).
