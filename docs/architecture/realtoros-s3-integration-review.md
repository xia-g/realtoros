# RealtorOS S3 Integration — Architecture Review (S3-G0)

**Reviewer:** Operator orchestration (4 parallel review subagents)
**Date:** 2026-08-14
**Proposal under review:** `docs/architecture/realtoros-s3-integration-proposal.md` (707 lines)
**Scope:** Design-phase review only. No production code, no migrations, no runtime config change.

> **FROZEN DECISIONS OVERRIDE PRIOR ANALYSIS.** FD-01..FD-11 (see Frozen Decisions section) are authoritative. Specifically, per FD-01, `storage_uri` is LEGACY-ONLY and is NOT the canonical storage identity — the canonical identity is the set of split columns (storage_provider/storage_bucket/storage_key/storage_version_id/checksum_sha256/size_bytes/mime_type). Any text below stating that `storage_uri` is the canonical `s3://` reference is PRE-FREEZE analysis and is SUPERSEDED by FD-01.

---

## 1. Storage bounded responsibility — PARTIAL

The §3 ownership table assigns storage metadata (checksum, key, size, content-type) to the **storage abstraction layer**, but §11 Option A (chosen) pushes those same fields (`storage_provider`, `storage_bucket`, `storage_key`, `checksum`, `size_bytes`, `mime_type`) into `public.document_intake` — the Document row. This is a contradiction: storage routing metadata leaks into the domain entity.

**Required correction:** Either (a) keep a single opaque `storage_ref` column in `document_intake` and hold queryable decomposition only in a separate `storage_objects` relation, or (b) formally redefine the ownership boundary so the Document row is allowed to carry *queryable storage routing columns* but never constructs S3 paths itself. Decision: prefer a single opaque `storage_ref` (see §5).

---

## 2. Port contract — PARTIAL

§3 defines `put(key, content, metadata)`; §7 shows `put(self, key, content, org_id)`. Signatures disagree on how org/metadata is passed. The protocol is also silent on which exceptions it must raise, despite §14 defining them.

**Required correction:** Unify the port signature. All Port methods take `org_id` explicitly and validate the key prefix as the single chokepoint. Declare raised exceptions (`InvalidStorageReference`, `AccessDenied`, `StorageUnavailable`, `ObjectNotFound`, `ChecksumMismatch`, `UploadFailed`) in the Protocol docstring.

---

## 3. Canonical storage identity — PASS

§4 cleanly defines `s3://realtoros-private/{key}` for new objects and `file:///absolute/path` legacy fallback. The object key is the sole identity; app code does not parse filesystem paths.  [SUPERSEDED BY FD-01 — pre-freeze finding; storage_uri is legacy-only, not canonical]

---

## 4. DB persistence model — PARTIAL

§11 Option A is concrete but conflicts with §3 ownership and §12 invariant ("`document_intake` is canonical metadata source"). The step "Remove legacy columns after full migration" would strip canonical storage metadata from that table.

**Required correction:** Reconcile with §3/§12. Recommendation: `storage_ref` (opaque) is the canonical column; structural provider/bucket/key columns are additive and query-only, not the source of truth.

---

## 5. storage_uri transition strategy — FAIL (BLOCKER)

Genuine unresolved contradiction: §4 defines canonical identity as a single `s3://realtoros-private/{key}` URI, yet §11 persists three split columns (`storage_provider`/`storage_bucket`/`storage_key`) and §19 writes only `s3_key`. The fate of the existing `storage_uri` (local-absolute-path) column — overwrite with `s3://`, or deprecate in favor of split fields — is never specified. Two competing canonical representations block implementation.  [SUPERSEDED BY FD-01 — pre-freeze finding; storage_uri is legacy-only, not canonical]

**Required decision (frozen below):** Option B — explicit provider/key columns — but with a **single source of truth rule**: `storage_uri` becomes the opaque canonical reference (`s3://...` or `file://...`); the `storage_provider`/`storage_bucket`/`storage_key` columns are its *queryable decomposition* (derived, not independently authoritative). Legacy rows: `storage_uri = file:///abs/path`, `provider='local'`. New rows: `storage_uri = s3://realtoros-private/{key}`, `provider='s3'`.  [SUPERSEDED BY FD-01 — pre-freeze finding; storage_uri is legacy-only, not canonical]

---

## 6. LocalStorageAdapter responsibility — PASS

§5 scopes it clearly as read-only legacy fallback with path validation, traversal protection, no new uploads. Coherent and bounded.

---

## 7. S3StorageAdapter responsibility — PASS

§5 covers private bucket, no public ACL, retries/timeouts, multipart, checksum validation, idempotent writes. Complete for a primary backend.

---

## 8. Object key namespace — PASS

§6 `organizations/{org_id}/documents/{document_id}/original/{uuidv7}` is immutable, PII-free, org-scoped, audit-friendly.

---

## 9. Organization isolation — PASS

§7 enforces via key prefix + app auth + repository filtering + (secondary) bucket policy, with adapter-level prefix validation. Defense-in-depth is appropriate. (See §7 review-area note: adapter check must be documented as secondary, not sole gate.)

---

## 10. Upload transaction boundary — PARTIAL

§8 labels the pattern "two-phase commit," which is inaccurate — S3 and Postgres cannot do real 2PC. It is local DB txn + S3 write + compensating orphan cleanup (eventual consistency). The naming is misleading and implies atomicity that does not exist.

**Required correction:** Rename §8 to "Local DB transaction + S3 write + compensating orphan cleanup (eventual consistency)." Keep the orphan-detection design (correct) but drop the 2PC label.

---

## 11. S3 success + DB failure — PARTIAL

§8 defines `UploadFailed(s3_key, …)` and compensating cleanup, but provides no immediate-rollback guarantee — an orphaned S3 object persists until the async job runs.

**Required correction:** Define a deterministic state machine (see §DB↔Object consistency) with explicit orphan-detection query and incomplete-multipart-upload abort. State the cleanup SLA.

---

## 12. DB success + S3 failure — PARTIAL

The S3-first write order implicitly prevents this, but §8 never states the invariant explicitly. If write order is ever reversed the gap is unhandled.

**Required correction:** State explicitly: "Object is written to S3 **before** the DB row is committed. DB-success-without-S3-object is impossible by construction." Add a test asserting S3 write precedes DB commit.

---

## 13. OCR temporary-file strategy — PARTIAL

§9 defines `tempfile.NamedTemporaryFile` at `/tmp/realtor_ocr` with auto-cleanup, plus a streaming fallback, but size limits/security validation are vague ("validated by security layer") and the temp path is hardcoded `/tmp`.

**Required correction:** Explicitly scope `/tmp/realtor_ocr` as a justified OCR-node contract: size limit, mandatory `finally`-block cleanup, path validation. Mark it as an accepted abstraction-boundary exception (not a silent leak).

---

## 14. Future download strategy — PASS

§10 outlines backend streaming (preferred) vs presigned URL vs CDN, with time-limited tokens, org validation, rate limiting, audit logging.

---

## 15. Delete/archive semantics — PARTIAL

§13 covers soft-delete, 30-day retention, orphan cleanup ownership, but never specifies MinIO-side lifecycle/versioning policy for binary objects. S3-side retention is unaddressed.

**Required correction:** Specify MinIO bucket lifecycle rule (e.g. object lock / versioning + lifecycle expiration aligned with the 30-day document retention). State that hard object deletion is a separate Storage-layer action gated by retention.

---

## 16. Retry/idempotency semantics — PARTIAL

§5/§14/§16 give retry counts and UUIDv7-key uniqueness, but idempotency is "by unique key" — a retry after a partial S3 write creates a *new* UUIDv7 key → orphan accumulation, not safe resume. Cross-call idempotency of the S3+DB pair is unspecified.

**Required correction:** Use a **deterministic object key** derived from `document_id + version` (not random UUIDv7) so retries target the same key (overwrite-protected by `If-None-Match` / unconditional-versioned put). Define retry idempotency at the S3+DB pair level.

---

## 17. Checksums — PASS

§5/§8/§14 mandate SHA-256 at upload, `ChecksumMismatch` handling, metadata storage, migration verification. Complete.

---

## 18. Observability — PASS

§15 provides counters/histogram/gauge metrics, structured JSON logging, concrete alert thresholds (failure rate, latency, orphans, backend health).

---

## 19. Feature flags — PARTIAL (count + fail-closed)

§17 lists **4** flags (`STORAGE_S3_ENABLED`, `STORAGE_S3_WRITES_ENABLED`, `STORAGE_LEGACY_READ_FALLBACK`, `STORAGE_MIGRATION_MODE`), but the §24 summary and §16 config use 3 inconsistent names (`STORAGE_BACKEND`, etc.). Fail-closed behavior is not proven: if `STORAGE_BACKEND=s3` (or writes enabled) and S3 config is invalid/unreachable, the proposal does not guarantee a hard startup failure — only "validation" is mentioned.

**Required correction:** Collapse to **3** flags: `STORAGE_BACKEND` (enum `local`|`s3`), `STORAGE_S3_WRITES_ENABLED`, `STORAGE_LEGACY_READ_FALLBACK_ENABLED`. Drop `STORAGE_MIGRATION_MODE` (migration is a batch job, not a runtime flag). Add explicit fail-closed invariant: *invalid S3 config with backend=s3 → hard startup failure, never local fallback.* `STORAGE_S3_WRITES_ENABLED=True` while `STORAGE_BACKEND=local` is a contradictory config → fail-closed.

---

## 20. Legacy migration strategy — PASS

§19 specifies discovery→verify→upload→update→audit, idempotent/resumable/dry-run/rollback, timeline. Solid as a separate phase.

---

## 21. Security model — PASS

§20 enumerates 10 controls, threat model, defense-in-depth covering traversal, MIME spoofing, oversized uploads, tenant escape, credential leakage, SSRF, presigned-URL lifetime.

---

# Invariant Verification (I-S3-01 … I-S3-12)

| ID | Verdict | Note |
|----|---------|------|
| I-S3-01 | PASS | `public.document_intake` canonical (§2, §12, §24) |
| I-S3-02 | PASS | S3 only for new objects (§4, §5, §17, §24) |
| I-S3-03 | PARTIAL | OCR temp-file `/tmp/realtor_ocr` residual local-path dep (§9) |
| I-S3-04 | PASS | Port at infra level, S3-compatible API only (§3, §5, §22) |
| I-S3-05 | PASS | Legacy reads guaranteed (§2, §5, §17, §18) |
| I-S3-06 | PARTIAL | Silent local fallback not explicitly prevented/tested (§5) |
| I-S3-07 | PARTIAL | Adapter org validation narratively described, not on all read paths (§7) |
| I-S3-08 | PASS | UUIDv7 immutable key, no PII (§6) |
| I-S3-09 | PASS | Two-phase + orphan cleanup + `UploadFailed` (§8, §15) |
| I-S3-10 | PASS | Soft-delete + 30-day retention, separate object deletion (§13) |
| I-S3-11 | PARTIAL | Credentials exclusion from DB/API/object-metadata not explicitly proven (§16, §20) |
| I-S3-12 | PASS | Backend-agnostic port, swap without domain change (§3, §5, §22) |

**Summary:** 8 PASS, 4 PARTIAL (I-S3-03, 06, 07, 11), 0 FAIL, 0 NOT PROVEN at invariant level.

---

# Critical Questions

## Q1 — storage_uri fate
**Decision: B (explicit provider+key columns), CONFIRMED with single-source-of-truth correction.**
`storage_uri` = opaque canonical reference (`s3://...` or `file://...`). `storage_provider`/`storage_bucket`/`storage_key` = derived queryable decomposition. Legacy rows `provider='local'` + `file://` path; new rows `provider='s3'` + `s3://` URI.  [SUPERSEDED BY FD-01 — pre-freeze finding; storage_uri is legacy-only, not canonical]

## Q2 — DB↔Object-Storage consistency
**Verdict: NOT PROVEN (BLOCKER).**
No strict deterministic state machine. Missing: enumerated states (PENDING_UPLOAD→UPLOADED→PERSISTED→FAILED→ORPHANED) with transitions + crash recovery; client-supplied or deterministic idempotency key; conditional-write guard; checksum verify-on-put/read; defined orphan-reconciliation query (list bucket × DB key set); incomplete-multipart-upload abort. **Required before S3-03/S3-06.**

## Q3 — Tenant isolation
**Verdict: PARTIALLY PROVEN.**
Adapter-boundary prefix check is code-level (good, not bucket-policy-only). Gaps: `org_id` must be sourced from authenticated actor's membership, not URL/doc; **read paths** (`get`/`stat`/`exists`/`delete`) lack shown org validation; every Port method must require `org_id` + validate prefix before any S3 call. Add cross-org rejection tests.

## Q4 — LocalStorageAdapter reader-only
**Verdict: INTENT CONFIRMED, ENFORCEMENT NOT PROVEN (BLOCKER).**
§5/§8 show no S3-fail→local-write path (correct intent). But `LocalStorageAdapter.put`/`delete` must **hard-fail** in S3 mode (`StorageUnavailable`/`AccessDenied`), never transparent local write. `STORAGE_LEGACY_READ_FALLBACK_ENABLED` governs reads only. Add test: S3 outage → controlled failure, not local file.

## Q5 — OCR migration path
**Verdict: CONFIRMED.**
`StoragePort.get` → `tempfile.NamedTemporaryFile` (`/tmp/realtor_ocr`) → POST existing OCR multipart API (`127.0.0.1:8001`) → cleanup. No OCR protocol change in phase 1. Minor: `finally`-block cleanup; OCR node accepts both `file://` and `s3://→temp` input.

## Q6 — Feature flags
**Verdict: 4 FLAGS → MUST COLLAPSE TO 3; FAIL-CLOSED NOT PROVEN (BLOCKER).**
Required 3: `STORAGE_BACKEND`, `STORAGE_S3_WRITES_ENABLED`, `STORAGE_LEGACY_READ_FALLBACK_ENABLED`. Fail-closed: invalid S3 config with backend=s3 → hard startup failure, never local fallback. Contradictory config (`WRITES_ENABLED=True` + `BACKEND=local`) → fail-closed.

---

# Architecture Drift Check

| # | Criterion | Result | Ref | Severity |
|---|-----------|--------|-----|----------|
| 1 | New Document canonical source | NONE | §2, §12 | — |
| 2 | Second document lifecycle | NONE (pre-existing dual-table caveat) | §13 | — |
| 3 | Storage logic inside domain entities | **DRIFT** | §3 vs §11 | Medium |
| 4 | MinIO SDK in API routes | NONE | §8 | — |
| 5 | Direct FS after abstraction boundary | **DRIFT** | §9 | Low |
| 6 | Authorization inside storage adapter | **DRIFT** | §7 | Medium |
| 7 | Distributed transaction illusion | **DRIFT** | §8 | Medium |
| 8 | Implicit fallback writes | NONE | §5, §17 | — |
| 9 | Public bucket dependency | NONE | §5, §10 | — |

**Drift tally:** 4 found (criteria 3, 5, 6, 7), 5 clean.
**Pre-existing caveat (not new drift):** `public.document_intake` vs `accounting.document_intake` dual-table split is unaddressed — proposal must state which table holds the canonical `storage_ref`, else S3-04/S3-08 target the wrong table.

---

# Review Matrix

**PASS (8):** I-S3-01, 02, 04, 05, 08, 09, 10, 12 · Areas 3, 6, 7, 8, 14, 17, 18, 20, 21
**PARTIAL (13):** I-S3-03, 06, 07, 11 · Areas 1, 2, 4, 10, 11, 12, 13, 15, 16, 19
**FAIL (1):** Area 5 (storage_uri transition)
**NOT PROVEN (1 blocking):** Q2 (DB↔Object consistency state machine)

---

# Blocking Issues (must resolve before implementation)

1. **FAIL — storage_uri dual representation** (Area 5): pick one canonical form, define existing-column migration.
2. **NOT PROVEN — no deterministic consistency state machine** (Q2): orphan/reconciliation/crash-recovery undefined.
3. **NOT PROVEN — LocalStorageAdapter write-disable not enforced** (Q4): S3-mode put must hard-fail.
4. **NOT PROVEN — fail-closed startup not guaranteed** (Q6): invalid S3 config must hard-fail, not fall back to local.
5. **PARTIAL — tenant isolation read-path + actor-sourced org_id** (Q3/I-S3-07): adapter check is secondary only.

---

# Required Proposal Corrections

1. **§5/§11 storage_uri:** adopt single-source-of-truth rule (opaque `storage_uri` + derived columns). Remove "remove legacy columns" language.
2. **§8:** rename "two-phase commit" → "local DB txn + S3 write + compensating orphan cleanup (eventual consistency)"; add explicit S3-first invariant; define orphan-detection query + incomplete-multipart abort + cleanup SLA.
3. **§2 port + §7:** unify `put` signature to `(key, content, org_id, metadata)`; declare raised exceptions; require `org_id` on ALL Port methods with prefix validation as single chokepoint.
4. **§6:** replace random UUIDv7 with deterministic key `organizations/{org_id}/documents/{document_id}/original/v{version}` for retry idempotency.
5. **§7:** move org authorization to application/repository layer as PRIMARY; adapter prefix check = documented defense-in-depth only.
6. **§5/§17:** `LocalStorageAdapter.put`/`delete` raise `StorageUnavailable` in S3 mode; add test.
7. **§16/§17:** collapse to 3 flags; add fail-closed startup validation (hard fail on invalid S3 config or contradictory flags).
8. **§9:** scope `/tmp/realtor_ocr` as OCR-node contract (size limit, `finally` cleanup, validation); mark accepted boundary exception.
9. **§13:** add MinIO bucket lifecycle/versioning policy aligned with 30-day document retention.
10. **§11/§12:** state which of `public.document_intake` / `accounting.document_intake` holds canonical `storage_ref`.
11. **§16/§20:** explicitly enumerate credential sinks excluded (DB, logs, API responses, object metadata, git) and add a test/static check.

---

# Frozen Decisions (pending proposal correction)

- **Canonical document metadata:** `public.document_intake` (unchanged). For the dual-table caveat, canonical `storage_ref` lives in `public.document_intake`; `accounting.document_intake` is a projection (to be confirmed in correction #10).
- **Canonical binary storage:** MinIO/S3 (`realtoros-private`) for new objects after enablement; local FS legacy-read-only.
- **Storage reference:** opaque `storage_uri` (`s3://realtoros-private/{key}` or `file:///abs/path`); `storage_provider`/`storage_bucket`/`storage_key` are derived queryable decomposition.  [SUPERSEDED BY FD-01 — pre-freeze finding; storage_uri is legacy-only, not canonical]
- **Storage port:** `ObjectStoragePort` (infra-level), all methods take `org_id`, raise defined `StorageError` hierarchy.
- **Write semantics:** S3-first, then DB commit; `LocalStorageAdapter.put` hard-fails in S3 mode; no implicit local fallback.
- **Legacy read semantics:** `STORAGE_LEGACY_READ_FALLBACK_ENABLED` governs reads only; `file://` served by `LocalStorageAdapter`.
- **Tenant isolation:** application/repository-layer authorization is PRIMARY; adapter prefix check is defense-in-depth; `org_id` sourced from authenticated actor.
- **DB/S3 consistency:** local DB txn + S3 write + compensating orphan cleanup (eventual consistency); deterministic object key for retry idempotency; orphan-reconciliation query + incomplete-multipart abort defined.
- **Delete semantics:** soft-delete document (30-day retention); hard object deletion is separate Storage-layer action gated by retention + MinIO lifecycle.
- **OCR strategy:** `StoragePort.get` → temp file at scoped `/tmp/realtor_ocr` → existing OCR multipart API → `finally` cleanup; no OCR protocol change in phase 1.
- **Download strategy:** backend streaming via storage abstraction (preferred); presigned/CDN deferred.

---

# Implementation Sequence (bounded stages)

**S3-01 — Storage reference/value model + StoragePort + errors (NO runtime change)**
- Scope: `StorageReference` VO (parse/format `s3://`,`file://`; `InvalidStorageReference`); `ObjectStoragePort` Protocol (all methods take `org_id`); `ObjectMetadata`; full `StorageError` hierarchy. No wiring.
- Files: NEW `storage/reference.py`, `storage/port.py`, `storage/errors.py`, `storage/__init__.py`.
- Non-goals: no adapters, no config, no DB change.
- Tests: unit — reference parse/format, exception hierarchy.
- Acceptance gate: new modules importable; 100% unit coverage on reference; zero prod paths modified.
- Rollback: delete new files.
- Depends on: none.

**S3-02 — LocalStorageAdapter (existing behavior via abstraction)**
- Scope: `LocalStorageAdapter` conforming to port; wrap current direct I/O with traversal protection; `StorageBackend` factory (`"local"` default); refactor `documents.py`/`ocr_step.py`/`document_lifecycle.py` to call adapter behind compat shim. Runtime unchanged.
- Files: NEW `storage/local_adapter.py`, `storage/factory.py`, `storage/config.py`; MODIFY `settings.py`, `documents.py`, `ocr_step.py`, `document_lifecycle.py`.
- Non-goals: no S3, no schema change.
- Tests: adapter put/get/exists/stat/delete; traversal rejected; round-trip == current behavior.
- Acceptance gate: existing storage tests pass; no observable change in upload/OCR.
- Rollback: revert `documents.py` et al.; direct-I/O retained behind flag.
- Depends on: S3-01.

**S3-03 — S3StorageAdapter (tests vs local MinIO, NO prod writes)**
- Scope: `S3StorageAdapter` (aioboto3/MinIO) — private bucket, no public ACL, retries, multipart, checksum, deterministic-key idempotent writes. Tested against local MinIO only; prod never selects it (`STORAGE_S3_WRITES_ENABLED=False`, instantiation guarded).
- Files: NEW `storage/s3_adapter.py`; MODIFY `factory.py`, `config.py`.
- Non-goals: no upload-path integration, no OCR, no prod enablement.
- Tests: hermetic MinIO suite — put/get/exists/stat/delete, multipart, checksum-mismatch, retry on 5xx, `AccessDenied` on bad prefix; skip if MinIO down.
- Acceptance gate: adapter passes MinIO tests; no prod path selects s3; CI green with MinIO container.
- Rollback: dormant/guarded — no prod impact.
- Depends on: S3-01, S3-02.

**S3-04 — Upload write-path integration (flag OFF)**
- Scope: wire adapter into `documents.py` upload: checksum → `storage.put` (deterministic key) → persist `storage_ref`/metadata (additive columns). S3 writes only when `STORAGE_S3_WRITES_ENABLED=True` (default False → local). Compensating orphan cleanup on DB failure (NOT 2PC).
- Files: MODIFY `documents.py`, `storage/factory.py`, `settings.py`; NEW DB migration (additive columns to `public.document_intake`).
- Non-goals: no OCR change, no prod flag flip, no legacy migration.
- Tests: flag OFF == local; flag ON (test env) → object in MinIO + DB row + orphan cleanup on DB failure; unit orphan-detection query.
- Acceptance gate: flag OFF == local; flag ON new uploads land in MinIO, legacy reads work, no data loss (test data).
- Rollback: flip `STORAGE_S3_WRITES_ENABLED=False` → local; columns additive (non-destructive).
- Depends on: S3-02, S3-03 (migration parallel).

**S3-05 — OCR/read-path integration (legacy fallback)**
- Scope: `ocr_step.py` reads via `storage.get(storage_uri)` for `s3://` and `file://`; temp file at scoped `/tmp/realtor_ocr` with `finally` cleanup; prefer stream, temp fallback for large.
- Files: MODIFY `ocr_step.py`; adapter streaming API; temp-dir config.
- Non-goals: no write-path change, no prod flag, no migration.
- Tests: OCR read for `s3://` (MinIO) and `file://` legacy; temp cleaned; path validation.
- Acceptance gate: OCR completes both backends in test; legacy docs still OCR-able.
- Rollback: revert `ocr_step.py` to direct read; `LocalStorageAdapter` serves legacy.
- Depends on: S3-04, S3-02.

**S3-06 — E2E + observability + failure injection**
- Scope: E2E upload→OCR→download both backends; metrics (`storage_*_total`, `storage_latency`, `storage_orphans_total`); structured logging; failure injection (MinIO down → `StorageUnavailable`; orphan injection; checksum tamper); alert thresholds.
- Files: NEW `storage/metrics.py`, E2E suite; MODIFY observability setup.
- Non-goals: no prod enablement, no migration.
- Tests: E2E happy + failure; chaos (kill MinIO → graceful error + orphan cleanup); metrics emitted.
- Acceptance gate: E2E green staging with MinIO; metrics visible; failure injection recovers, no data loss.
- Rollback: observability additive; E2E test-only.
- Depends on: S3-04, S3-05.

**S3-07 — Production staged enablement**
- Scope: execute §17 sequence: `STORAGE_BACKEND=s3` (read-only) → test non-prod → `STORAGE_S3_WRITES_ENABLED=True` → monitor 24–72h → `STORAGE_LEGACY_READ_FALLBACK_ENABLED=False`. GO/NO-GO per §18.
- Files: env/settings, runbooks, startup creds/bucket validation.
- Non-goals: no logic change beyond flag values; no migration.
- Tests: staging soak (§18 S3-06 criteria), rollback drill.
- Acceptance gate: 7-day staging stability, benchmarks met, security audit passed, rollback tested.
- Rollback: flip flags back (writes→local, fallback→on); additive columns safe.
- Depends on: S3-06.

**S3-08 — Legacy migration (separate future phase)**
- Scope: one-time `file://` → S3 migration (§19): idempotent, resumable, dry-run, audit, rollback-to-local. Separate track.
- Files: NEW migration tool/job; scheduled orphan-cleanup job.
- Non-goals: excluded from initial rollout.
- Tests: dry-run on copy; idempotency; resumability; rollback-to-local.
- Acceptance gate: 100% legacy objects migrated with checksum match; audit complete.
- Rollback: script reverts `storage_ref` to `file://`.
- Depends on: S3-07.

---

# S3-G0 ARCHITECTURE REVIEW
=========================

**Proposal:** `docs/architecture/realtoros-s3-integration-proposal.md`
**Architecture status:** NOT READY — 1 FAIL, 1 blocking NOT PROVEN, 5 blocking PARTIALs.

**Invariant results:**
- I-S3-01 PASS
- I-S3-02 PASS
- I-S3-03 PARTIAL
- I-S3-04 PASS
- I-S3-05 PASS
- I-S3-06 PARTIAL
- I-S3-07 PARTIAL
- I-S3-08 PASS
- I-S3-09 PASS
- I-S3-10 PASS
- I-S3-11 PARTIAL
- I-S3-12 PASS

**Review matrix:**
- PASS: Areas 3, 6, 7, 8, 14, 17, 18, 20, 21
- PARTIAL: Areas 1, 2, 4, 10, 11, 12, 13, 15, 16, 19; I-S3-03, 06, 07, 11
- FAIL: Area 5 (storage_uri transition)  [SUPERSEDED BY FD-01 — pre-freeze finding; storage_uri is legacy-only, not canonical]
- NOT PROVEN: Q2 (DB↔Object consistency state machine)

**Architecture drift:** criteria 3, 5, 6, 7 (4 drifts). Clean: 1, 2, 4, 8, 9. Pre-existing dual-table caveat (public vs accounting document_intake).

**Blocking issues:**
1. FAIL — storage_uri dual representation (Area 5)
2. NOT PROVEN — no deterministic consistency state machine (Q2)
3. NOT PROVEN — LocalStorageAdapter write-disable not enforced (Q4)
4. NOT PROVEN — fail-closed startup not guaranteed (Q6)
5. PARTIAL — tenant isolation read-path + actor-sourced org_id (Q3/I-S3-07)

**Required proposal corrections:** 11 items listed above (storage_uri rule, §8 rename + S3-first + orphan query, port signature + exceptions, deterministic key, app-layer authz, LocalStorageAdapter hard-fail, 3 flags + fail-closed, OCR temp scope, MinIO lifecycle, dual-table clarification, credential-sink enumeration).  [SUPERSEDED BY FD-01 — pre-freeze finding; storage_uri is legacy-only, not canonical]

**Frozen decisions:** see above (canonical metadata, binary storage, storage reference, port, write/legacy-read semantics, tenant isolation, DB/S3 consistency, delete, OCR, download).

**Implementation sequence:** S3-01 … S3-08 as specified.

---

# Frozen Architectural Decisions (Manual Resolution)

The NO-GO was caused not by wording but by **undecided architectural forks**. These are now resolved manually (operator + user) and MUST be applied verbatim when revising the proposal. The proposal rewrite is a mechanical alignment to this model — no alternative selection required.

## FD-01 — storage_uri is NOT the canonical storage identity

**NEW CANONICAL STORAGE MODEL: split explicit columns.**

```text
storage_provider      -- 'local' | 's3'
storage_bucket        -- NULL for local, bucket name for s3
storage_key           -- NULL for local, object key for s3
storage_version_id    -- nullable (S3 versioning handle)
checksum_sha256
size_bytes
mime_type
storage_uri           -- LEGACY ONLY: retained for old local files
```

**Legacy object:**
```text
storage_provider = 'local'
storage_uri      = '/absolute/path/file.pdf'
storage_bucket   = NULL
storage_key      = NULL
```

**New object:**
```text
storage_provider = 's3'
storage_bucket   = 'realtoros-private'
storage_key      = 'organizations/{org_id}/documents/{document_id}/original'
storage_uri      = NULL
```

**Rationale:** application code never parses `s3://...`; provider is explicit; future S3/R2/B2 swap needs no contract change; migration is transparent (legacy keeps `storage_uri`, new rows null it).

**DO NOT:** store `s3://` URI as canonical identity. `storage_uri` is legacy-read compatibility only.

## FD-02 — Deterministic object key

```text
organizations/{organization_id}/documents/{document_id}/original
```

Derived artifacts:
```text
organizations/{organization_id}/documents/{document_id}/artifacts/{artifact_type}/{artifact_id}
```

Original filename does NOT participate in identity — stored only in metadata.

## FD-03 — DB ↔ S3 consistency (no distributed-transaction illusion)

State machine:
```text
PENDING → S3 PUT → STORED → DB COMMIT → READY
```

Practical safe order:
1. `document_id` generated up-front.
2. deterministic `object_key` computed up-front.
3. upload to S3.
4. checksum verify.
5. DB transaction persists storage metadata.
6. if DB commit fails → object is an **orphan candidate**.
7. reconciliation job deletes orphan after grace period.

**No in-request-handler compensating delete as the sole mechanism** — process may crash between steps.

## FD-04 — Orphan reconciliation is mandatory

MinIO object metadata:
```text
x-amz-meta-document-id
x-amz-meta-organization-id
x-amz-meta-checksum-sha256
```

Reconciler:
```text
scan S3 prefix
→ object older than grace period
→ no matching DB storage record
→ mark/report
→ delete only after policy threshold
```

Without this, Q2 remains NOT PROVEN.

## FD-05 — LocalStorageAdapter hard rules

```text
LocalStorageAdapter:
  READ:  YES
  WRITE: NO (after S3 enablement)
```

**No** `S3 failed → write local`. S3 failure = `UploadFailed` / `StorageUnavailable`. This is an invariant.

## FD-06 — Fail-closed startup

If `STORAGE_S3_WRITES_ENABLED=1`, startup MUST probe: endpoint, bucket, credentials, permissions, read/write. If probe fails → **application startup FAILS**, never falls back to local.

## FD-07 — Tenant isolation path

`organization_id` is NEVER taken from user payload.

```text
authenticated actor
→ membership/authorization
→ resolved organization_id
→ document scoped by org
→ storage key derived from trusted org_id
→ adapter receives already-validated StorageObjectRef
```

Adapter does NOT perform business authorization — it receives a validated ref.

## FD-08 — OCR unchanged protocol

Flow:
```text
StoragePort.get_to_temp()
→ secure temp file
→ existing multipart OCR API (127.0.0.1:8001)
→ cleanup
```

Direct `open(storage_uri)` must disappear after S3-05. No OCR protocol change in phase 1.

## FD-09 — Domain entity boundary

Storage fields are NOT infrastructure logic inside the domain entity.

- Domain: Document + lifecycle.
- Application/infrastructure: `StorageObjectRef` (provider, bucket, key, checksum).

This removes drift criterion 3.

## FD-10 — Feature flags (exactly three)

```text
STORAGE_BACKEND=s3|local
STORAGE_S3_WRITES_ENABLED=0|1
STORAGE_LEGACY_READ_FALLBACK_ENABLED=0|1
```

Production transition:
```text
backend=s3, writes=0, legacy_fallback=1   → read S3, write none yet (validate)
backend=s3, writes=1, legacy_fallback=1   → S3 writes on, local read fallback
backend=s3, writes=1, legacy_fallback=0   → S3-only
```

## FD-11 — Delete semantics

Document archive/delete does NOT synchronously physically delete the object.
```text
document archived
→ storage object retained
→ deletion_eligibility_timestamp set
→ cleanup worker/job
→ hard delete after retention policy
```

Audit + rollback window preserved.

---

# S3-G0 ARCHITECTURE REVIEW
=========================

**Proposal:** `docs/architecture/realtoros-s3-integration-proposal.md`
**Architecture status:** NOT READY — 1 FAIL, 1 blocking NOT PROVEN, 5 blocking PARTIALs.

**Invariant results:**
- I-S3-01 PASS
- I-S3-02 PASS
- I-S3-03 PARTIAL
- I-S3-04 PASS
- I-S3-05 PASS
- I-S3-06 PARTIAL
- I-S3-07 PARTIAL
- I-S3-08 PASS
- I-S3-09 PASS
- I-S3-10 PASS
- I-S3-11 PARTIAL
- I-S3-12 PASS

**Review matrix:**
- PASS: Areas 3, 6, 7, 8, 14, 17, 18, 20, 21
- PARTIAL: Areas 1, 2, 4, 10, 11, 12, 13, 15, 16, 19; I-S3-03, 06, 07, 11
- FAIL: Area 5 (storage_uri transition)  [SUPERSEDED BY FD-01 — pre-freeze finding; storage_uri is legacy-only, not canonical]
- NOT PROVEN: Q2 (DB↔Object consistency state machine)

**Architecture drift:** criteria 3, 5, 6, 7 (4 drifts). Clean: 1, 2, 4, 8, 9. Pre-existing dual-table caveat (public vs accounting document_intake).

**Blocking issues:**
1. FAIL — storage_uri dual representation (Area 5) → RESOLVED by FD-01  [SUPERSEDED BY FD-01 — pre-freeze finding; storage_uri is legacy-only, not canonical]
2. NOT PROVEN — no deterministic consistency state machine (Q2) → RESOLVED by FD-03 + FD-04
3. NOT PROVEN — LocalStorageAdapter write-disable not enforced (Q4) → RESOLVED by FD-05
4. NOT PROVEN — fail-closed startup not guaranteed (Q6) → RESOLVED by FD-06
5. PARTIAL — tenant isolation read-path + actor-sourced org_id (Q3/I-S3-07) → RESOLVED by FD-07

**Required proposal corrections (now frozen as FD-01..11):** rewrite proposal to align verbatim with Frozen Decisions section. No alternative selection required.

**Frozen decisions:** FD-01..FD-11 (above).

**Implementation sequence:** S3-01 … S3-08 as specified.

**FINAL VERDICT (re-review): GO WITH CONDITIONS**

Re-review (2026-08-14, after proposal rewrite per FD-01..FD-11):
- Invariants I-S3-01..I-S3-12: **12 PASS, 0 PARTIAL, 0 FAIL, 0 NOT PROVEN.**
- 21 review areas: **19 PASS, 2 PARTIAL** (Area 16 retry depth, Area 20 migration flag-sequence — non-blocking depth gaps), 0 FAIL, 0 NOT PROVEN.
- 6 critical questions Q1..Q6: **ALL RESOLVED.**
- Drift (9 criteria): **0 FAIL** — previously-found criteria 3, 5, 6, 7 RESOLVED.
- Gate predicates: 0 FAIL, 0 blocking NOT PROVEN, canonical identity frozen (FD-01), DB/S3 failure semantics frozen (FD-03/04/05), tenant isolation frozen (FD-07), legacy compat frozen (FD-05/FD-10), stages bounded (S3-01..08). **ALL PASS.**

**Conditions (non-blocking — close before S3-07/08):**
1. Reconcile `accounting.document_intake` vs `public.document_intake` scope and storage-column applicability (dual-table caveat).
2. Specify retry depth (counts, backoff, idempotency guarantee) for Area 16.
3. Pin migration flag-sequence (exact tuple transitions + `storage_uri` clearing) for Area 20.
4. Fix document section numbering defect (§22 duplicated, §23 skipped) before final sign-off.

**NEXT ALLOWED ACTION:**
Implementation may begin at **S3-01** (StorageReference VO + ObjectStoragePort + errors; NO runtime change). Subsequent stages per Frozen Decisions. Conditions above are tracked and closed during S3-07/08, not blocking S3-01..S3-06.

---

# S3 ARCHITECTURE FREEZE v1

**Status:** ISSUED (2026-08-14, GO WITH CONDITIONS)
**Basis:** S3-G0 review re-pass after proposal rewrite aligned to FD-01..FD-11.

**Frozen invariants (enforced through S3-01..S3-08):**
- I-S3-01..I-S3-12 as verified PASS.
- FD-01: storage_uri is legacy-only; canonical = split columns (provider/bucket/key/version_id/checksum_sha256/size_bytes/mime_type).
- FD-02: deterministic key `organizations/{org_id}/documents/{doc_id}/original` (+ artifacts). Filename metadata-only.
- FD-03: no 2PC; PENDING→S3 PUT→STORED→DB COMMIT→READY; storage state in read model, not domain.
- FD-04: orphan reconciliation mandatory (prefix/age window, dry-run, metrics).
- FD-05: LocalStorageAdapter READ YES / WRITE NO after S3 enablement; no S3-fail→local.
- FD-06: fail-closed startup (probe → hard fail, never local fallback).
- FD-07: org_id from actor, never payload; adapter does no business authz.
- FD-08: OCR unchanged (`get_to_temp` → `/tmp/realtor_ocr` → 127.0.0.1:8001 → cleanup).
- FD-09: storage fields not in domain entity; `StorageObjectRef` is app/infra VO.
- FD-10: exactly 3 flags (BACKEND / S3_WRITES_ENABLED / LEGACY_READ_FALLBACK_ENABLED); transition (s3,0,1)→(s3,1,1)→(s3,1,0).
- FD-11: async delete via `deletion_eligibility_timestamp` + cleanup worker.

**Unblocked:** S3-01 (design-only stage, no runtime behavior change).

**Tracked conditions (non-blocking):** dual-table reconciliation, retry depth, migration flag-sequence, doc numbering — closed during S3-07/08.
