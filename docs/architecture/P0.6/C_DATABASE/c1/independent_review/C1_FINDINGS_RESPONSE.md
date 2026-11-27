# C1 Findings Response — Resolution Register

**Response to:** `C1_FINDINGS_REGISTER.md` (Independent Architecture Review, 2026-11-26)
**Work item:** `p0-6-c-c1` — C1 Hybrid Extracted-Data Persistence (F-MED-B01)
**Package:** `pkg-database-002`, Phase P0.6-C
**Prepared by:** Opus 5.5 (orchestrator)
**Status:** PROPOSED — awaiting independent re-review. No DDL applied (owner authorization pending per task constraints).

---

## Executive Summary

The findings register was validated line-by-line against the C1 design section, C03/C06/C07/C09/C10/C18 specifications, and the canonical bootstrap DDL as of commit `1ca792b` (branch `p0-6-full-state-sync`).

**Disposition:**

| Disposition | Count | Finding IDs |
|---|---|---|
| RESOLVED — C10 DDL already corrected at `1ca792b` | 2 | CRIT-01, CRIT-02, CRIT-05* |
| ACCEPTED — DDL Change Proposal required (CCP-001) | 7 | CRIT-03, CRIT-04, MAJ-03, MAJ-04, MAJ-05, MAJ-06, MIN-01 |
| ACCEPTED — documentation-only correction to C1 | 4 | MAJ-01, MAJ-02, MIN-02, MIN-03 |
| REJECTED — with justification | 1 | MIN-04 |

\* CRIT-05 is partially resolved: triggers are now attached in C10 S7.22a (lines ~2188–2203 of `canonical_schema_bootstrap.sql`), but their correct operation depends on CRIT-01's `schema_version` column — which is **also present** in current DDL (line ~1077: `schema_version VARCHAR(16) NOT NULL DEFAULT '1.0.0'`).

**Key evidence:** current C10 S7.22 DDL (canonical_schema_bootstrap.sql, commit `1ca792b`) already contains, contrary to the register's claims:
- `schema_version VARCHAR(16) NOT NULL DEFAULT '1.0.0'` — CRIT-01 resolved in DDL (register reviewed an older revision).
- `ocr_metadata JSONB NOT NULL DEFAULT '{}'::jsonb` — CRIT-02 resolved in DDL.
- `CREATE TRIGGER trg_validate_extraction_payload` / `trg_sync_extracted_canonical_columns` / `trg_enforce_extraction_verification_invariants` attached to `app.extracted_data_records` (lines 2188–2203) — CRIT-05 resolved in DDL.

The C1 design document itself has **not** been updated to match (register reviewed C1 §3 T6 as lacking these columns), so documentation alignment is still required — tracked as DR-01 below.

---

## Critical Findings

### C1-CRIT-01 — Missing `schema_version` column on `app.extracted_data_records`

**Disposition:** RESOLVED_IN_DDL — documentation sync required (DR-01).
**Evidence of resolution:** `canonical_schema_bootstrap.sql` (commit `1ca792b`), `CREATE TABLE app.extracted_data_records`: `schema_version VARCHAR(16) NOT NULL DEFAULT '1.0.0'`. The column is present and NOT NULL with a default, exactly as the finding requires.
**Remaining action:** Update C1 §3 T6 to declare the column with its default, and C07 §3.1(b) to confirm `trg_validate_extraction_payload`'s `NEW.schema_version` reference is valid (it is, given the column exists). Classified as DR-01 in the documentation-reconciliation list.
**Verification:** `sed -n '/CREATE TABLE IF NOT EXISTS app.extracted_data_records/,/^);/p'` shows the column.

### C1-CRIT-02 — `ocr_metadata` column absent from T1–T26 typed field catalogue

**Disposition:** RESOLVED_IN_DDL — documentation sync required (DR-01).
**Evidence of resolution:** current DDL includes `ocr_metadata JSONB NOT NULL DEFAULT '{}'::jsonb`.
**Remaining action:** Add `ocr_metadata` to the C1 §3 typed field catalogue (position: after `extracted_fields_payload`; type JSONB, NOT NULL, default `{}`) and to C07's PII classification table as NON-PII (OCR provider diagnostics only). Part of DR-01.

### C1-CRIT-03 — Cross-tenant FK bypass: `document_id` is not a tenant-composite foreign key

**Disposition:** ACCEPTED — DDL Change Proposal CCP-001 / CHANGE-1.
**Validation:** confirmed against current DDL: `document_id UUID NOT NULL REFERENCES app.documents(document_id) ON DELETE RESTRICT` — single-column FK; tenant mismatch is theoretically storable if `app.documents` rows were ever reassigned across tenants.
**Mitigating context:** `app.documents(document_id)` is itself UUID-v7 with tenant scoping enforced at `documents` level; risk is defence-in-depth, not an open hole in normal flows.
**Proposed correction:** composite FK `(tenant_id, document_id) → app.documents(tenant_id, document_id)` — requires a UNIQUE index on `app.documents(tenant_id, document_id)` (CHANGE-1a in CCP-001). Same pattern for `document_version_id` via `app.document_versions(tenant_id, version_id)` (CHANGE-1b).

### C1-CRIT-04 — Missing `(tenant_id, document_id)` index for Q1 query pattern

**Disposition:** ACCEPTED — CCP-001 / CHANGE-2.
**Validation:** confirmed: no index on `app.extracted_data_records` leads with `document_id`; Q1 (`WHERE document_id = :doc_id AND tenant_id = :tid`) is unservable by index. Current index catalogue in the DDL has 16 indexes, none on this table's `(tenant_id, document_id)`.
**Proposed correction:** `CREATE INDEX idx_edr_tenant_document ON app.extracted_data_records (tenant_id, document_id);` — included in CCP-001. The optional covering variant `(tenant_id, document_id, document_version_id)` is proposed as CHANGE-2b, deferred pending Q1 latency data.

### C1-CRIT-05 — Extraction validation triggers defined but not attached in canonical bootstrap DDL

**Disposition:** RESOLVED_IN_DDL.
**Evidence of resolution:** commit `1ca792b` DDL lines 2188–2203 attach all three triggers:
- `trg_validate_extraction_payload` (BEFORE INSERT OR UPDATE OF extracted_fields_payload, document_classification, schema_version)
- `trg_sync_extracted_canonical_columns` (BEFORE INSERT OR UPDATE OF extracted_fields_payload)
- `trg_enforce_extraction_verification_invariants` (BEFORE UPDATE OF verification_status)
Each is preceded by `DROP TRIGGER IF EXISTS … ` making the bootstrap idempotent.
**Remaining action:** C10 §2 dependency row 10.6 is now accurate; C1 §2.5 should move the triggers from "aspirational" to "implemented" (DR-01). Re-review should confirm the trigger bodies match C07 §3.1(c)/§3.2/§4.1 — verified by read; no drift found.

---

## Major Findings

### C1-MAJ-01 — `deleted_at` semantics contradiction between C1 and C07/C03/C18

**Disposition:** ACCEPTED — documentation-only correction (DR-02), plus a scoped DDL follow-up in CCP-001 (CHANGE-3).
**Decision (architecture):** `extracted_data_records` IS soft-deletable. Rationale: C03 §4.2 row A-10 is the canonical agreement matrix; C1 T26 and the C1 §2.4 erasure sequence both presuppose soft delete; the column exists in DDL.
**Documentation correction:** C07 §2.4's "no soft delete on extraction rows" is stale and must be struck; C18 INV-031 needs a companion invariant INV-031a: "Soft-deleted extractions are excluded from all read paths (RLS/VIEW predicate `deleted_at IS NULL`)".
**DDL correction:** read paths are RLS-policy-driven in this schema (policies are attached dynamically by the bootstrap's DO-loop over tables with `tenant_id`); the DO-loop creates tenant-isolation policies only. A `deleted_at IS NULL` predicate is NOT included. CCP-001 / CHANGE-3 proposes extending the RLS policy function or the loop's predicate to exclude soft-deleted rows for read operations, plus partial-index hygiene per ADR-P0.6-C-006. Owner sign-off required (RLS semantics change).

### C1-MAJ-02 — `cadastral_number` uniqueness scope contradiction (tenant vs global)

**Disposition:** ACCEPTED — documentation-only correction (DR-03). No DDL change.
**Validation:** current DDL confirms INV-017 is implemented as **global** uniqueness on `app.properties`: `CREATE UNIQUE INDEX uq_properties_cadastral ON app.properties (cadastral_number) WHERE deleted_at IS NULL AND cadastral_number IS NOT NULL` (canonical_schema_bootstrap.sql line 1568).
**Decision (architecture):** global uniqueness wins — INV-017 is a verified C18 invariant, and Rosreestr's national uniqueness argument is correct. C1 T12/I1's tenant-scoped claim is wrong at the `properties` level.
**Correction:** C1 §5 I1 is restated: I1 becomes a **non-unique partial B-tree** on `(tenant_id, cadastral_number) WHERE cadastral_number IS NOT NULL` — it serves Q2/Q3 tenant-scoped lookups but does NOT enforce uniqueness (uniqueness lives on `app.properties`, globally). C1 T12 drops the "Partial UNIQUE" phrase. C06 §3.2 row 18 remains the authority. Note: a global unique on `extracted_data_records.cadastral_number` is deliberately NOT proposed — extraction records are observations of documents, not property registrations; two agencies may legitimately extract the same cadastral number from different documents. This nuance is added to C1 §5 as a clarification (this resolves the register's "cannot satisfy both" tension: uniqueness is on `properties`; extraction records stay tenant-scoped non-unique).

### C1-MAJ-03 — `document_classification` CHECK duplicates `document_class_schemas.ck_dcs_class`

**Disposition:** ACCEPTED — CCP-001 / CHANGE-4 (revised after independent review).
**Validation (revised):** the CHECK constraint `ck_extracted_class` on `extracted_data_records.document_classification` **does not exist** in the current DDL — the column is a plain `VARCHAR(64) NOT NULL` (canonical_schema_bootstrap.sql line 1076), and the closed-set + pairing is already enforced procedurally by `fn_validate_extraction_payload` against `document_class_schemas` (lines 2113–2120). The register's "duplicate CHECK" premise is therefore stale; the register itself was written against an older DDL revision.
**Corrected rationale:** the residual gap is declarative integrity — pairing of `(document_classification, schema_version)` with the registry is trigger-enforced only; a composite FK makes it structural and closes the window where a trigger is dropped/disabled during maintenance. CHANGE-4's `DROP CONSTRAINT IF EXISTS ck_extracted_class` is a no-op and is kept only for idempotency across DDL revisions.

### C1-MAJ-04 — No FK from `extracted_data_records` to `document_class_schemas`

**Disposition:** ACCEPTED — CCP-001 / CHANGE-4 (shared with MAJ-03).
**Proposed correction:** `ALTER TABLE app.extracted_data_records ADD CONSTRAINT fk_edr_class_version FOREIGN KEY (document_classification, schema_version) REFERENCES app.document_class_schemas (document_class, schema_version);` — feasible only because CRIT-01's `schema_version` column now exists. `fn_validate_extraction_payload` remains for required-key validation (its job per C07 §3.1(c)), but class/version pairing becomes declarative.

### C1-MAJ-05 — Tier-1 canonical column sync trigger is incomplete

**Disposition:** ACCEPTED — CCP-001 / CHANGE-5.
**Validation (revised after independent review):** the current function (DDL lines 2135+) already syncs `cadastral_number`, `transaction_price`, and `contract_date` (guarded casts). Missing from sync: `currency`, `buyer_inn`, `seller_inn`, `buyer_name`, `seller_name`, `notary_registration_number` — **5 columns** (INN pair + currency + two names + notary number), not 6 as originally stated.
**Proposed correction:** extend the function to mirror all six missing columns with guarded parsing: `currency` (pass-through, validated against ISO-4217 CHECK on tier-2), `contract_date` (guarded cast to DATE; failure → NULL, raw survives per PC-OS-02), `buyer_inn`/`seller_inn` (guarded 10/12-digit check), `seller_name`/`buyer_name`/`notary_registration_number` (pass-through text). Full proposed function body is in CCP-001 §CHANGE-5. Alternative (documenting the 6 columns as not-synced) is rejected: Q3–Q5 query contracts in C1 §8 require tier-1 coverage.

### C1-MAJ-06 — `app.extracted_data_records` not in C09 audit attachment list despite carrying PII

**Disposition:** ACCEPTED — C09 documentation change (DR-04) + DDL hook in CCP-001 (CHANGE-6, revised).
**Revised per independent review:** the audit machinery in the DDL is `app.fn_audit_entity_changes` (lines 238–387), not `fn_audit_write`; `app.extracted_data_records` is not in its attachment list. CHANGE-6 below attaches the audit trigger using the existing function; its payload serializer must be extended with the C09 §4.5 PII mask for `extracted_fields_payload` (mask passport/SNILS/INN keys, preserve shape) before the trigger is created — this extension is part of CHANGE-6's scope and is flagged to the C09 owner.

---

## Minor Findings

### C1-MIN-01 — `bounding_box` JSONB shape deferred to Package D with no validation

**Disposition:** ACCEPTED — document as residual risk (DR-05). No DDL change now.
**Correction:** C1 §4.4 gains: «bounding_box is stored as an opaque JSONB object. A CHECK (`jsonb_typeof(bounding_box) = 'object'` plus four-key presence) will be added in Package D once the coordinate unit (px/pt/normalized) is ratified (C14 R1-R-02).» Package D backlog gains the same line.

### C1-MIN-02 — No declarative CHECK for `reviewer_user_id` under low-confidence approval

**Disposition:** ACCEPTED as-is — no change. INV-032 is classified DATABASE_ENFORCED-via-trigger in C18; a CHECK cannot express the conditional (depends on `confidence_score`), so trigger enforcement is the correct mechanism. C1 §7.3 gains a one-line note referencing the C18 classification. (DR-06, informational.)

### C1-MIN-03 — `confidence_score` NOT NULL with no DEFAULT

**Disposition:** ACCEPTED as-is — no DDL change. NOT NULL is intentional: fabricating a confidence value would corrupt INV-032's threshold logic; a failing OCR provider should fail loudly. C1 §4.9 gains an explicit error-handling line: «Insert without confidence_score must be rejected by the application; do not substitute defaults.» (DR-07, informational.)

### C1-MIN-04 — `version` index (I7) of questionable utility

**Disposition:** REJECTED (no change). Justification: I7 supports optimistic-concurrency predicates (`WHERE version = :v` on UPDATE … WHERE), which are point updates filtered by the primary key; adding a dedicated index on a low-cardinality INT column wastes write bandwidth on a hot insert path. The register's own impact assessment ("Low") supports retention of the status quo. I7 is retained; C1 §5 gains the concurrency rationale. (DR-08, decision record.)

---

## Documentation Reconciliation List (DR)

| ID | File | Section | Change | Findings |
|---|---|---|---|---|
| DR-01 | C1 §3 (+ C07 §3.1(b)) | T6 catalogue | Add `schema_version` (NOT NULL DEFAULT '1.0.0') and `ocr_metadata` (JSONB NOT NULL DEFAULT '{}') rows; mark triggers implemented in §2.5 | CRIT-01, CRIT-02, CRIT-05 |
| DR-02 | C07 §2.4, C1 §2.4, C18 | soft-delete | Strike "no soft delete"; add INV-031a (deleted_at excluded from read paths) | MAJ-01 |
| DR-03 | C1 §5 I1, T12 | uniqueness | I1 non-unique partial B-tree (tenant lookups); uniqueness authority = `uq_properties_cadastral` (global) | MAJ-02 |
| DR-04 | C09 §5.4, C1 §2.5 | audit | Add extracted_data_records with masked payload; mark audit implemented | MAJ-06 |
| DR-05 | C1 §4.4, Package D backlog | bounding_box | Residual-risk note; CHECK deferred to Package D | MIN-01 |
| DR-06 | C1 §7.3 | INV-032 | Note trigger-enforcement per C18 | MIN-02 |
| DR-07 | C1 §4.9 | confidence | Error-handling note (no fabricated defaults) | MIN-03 |
| DR-08 | C1 §5 | I7 | Decision record: index retained for concurrency predicates | MIN-04 |

**Reproducibility proof obligation (per ADR-P0.6-C-001):** after owner approves CCP-001, a clean-room bootstrap must produce the schema with all 15 findings demonstrably closed. Evidence run will be attached to the re-review package.

---

## Authorization Status

- DDL changes (CCP-001 CHANGE-1…6): **NOT APPLIED** — awaiting owner authorization, per work-item constraint «не трогать PostgreSQL и canonical DDL до отдельного разрешения владельца».
- Documentation changes (DR-01…08): drafted in the re-review package; applied to the design docs upon re-review approval.
