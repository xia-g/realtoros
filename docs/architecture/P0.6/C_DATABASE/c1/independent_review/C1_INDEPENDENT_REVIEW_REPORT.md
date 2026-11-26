# C1 Independent Architecture Review Report

**Task under review:** `p0-6-c-c1` — C1 Hybrid Extracted-Data Persistence (F-MED-B01)  
**Design artifact:** `docs/architecture/P0.6/C_DATABASE/c1/C1_HYBRID_EXTRACTED_DATA_PERSISTENCE.md`  
**Reviewer:** Antigravity — Independent Database Architect  
**Review date:** 2026-11-26  
**Review type:** Read-only architecture review — no implementation, DDL, migration, or Git changes authorized  
**Overall verdict:** **CONDITIONAL PASS — NOT READY FOR OWNER APPROVAL** (5 critical, 6 major, 4 minor findings)

---

## 1. Review Scope and Method

Per the task charter, this review inspected:

1. **C1 design document** — `C1_HYBRID_EXTRACTED_DATA_PERSISTENCE.md` (the artifact under review)
2. **C07** — `C07_EXTRACTED_DATA_HYBRID_STORAGE.md` (source design specification)
3. **C10 S7.22** — canonical bootstrap DDL for `app.extracted_data_records`, `app.extracted_field_items`, `app.document_class_schemas` (actual executable definitions)
4. **ADR-P0.6-B-007** — Document ≠ ExtractedData (owner-approved, ev-024)
5. **ADR-P0.6-C-001 through C-008** — all eight Package C architecture decisions (owner-approved, ev-024)
6. **C18** — Invariant Enforcement Matrix (INV-031, INV-032, INV-033 for A-10 ExtractedData)
7. **C03** — Aggregate Persistence Mapping (A-10 ownership, FK catalogue)
8. **C04** — Tenancy and RLS Architecture (fail-closed context, policy pair, FK-bypass warning)
9. **C05** — Relationships and Referential Integrity (RI-1…RI-6, corrected Document→ExtractedData edge)
10. **C06** — Index and Constraint Strategy (uniqueness rules, B-tree catalogue)
11. **C09** — Audit and Compliance Persistence (audit attachment list, PII masking)

**Review principle:** Independently validate the actual target architecture, not merely the completeness of its documentation. Where C1's prose describes objects that do not exist in the canonical bootstrap DDL, the review records a defect rather than accepting the description at face value.

---

## 2. Summary of Findings

| Severity | Count | IDs |
|----------|-------|-----|
| Critical | 5 | C1-CRIT-01 … C1-CRIT-05 |
| Major | 6 | C1-MAJ-01 … C1-MAJ-06 |
| Minor | 4 | C1-MIN-01 … C1-MIN-04 |
| **Total** | **15** | |

**Blocker determination:** C1-CRIT-01 through C1-CRIT-05 are material defects that invalidate the design as specified. C1 is **not ready for owner approval** until these are corrected.

---

## 3. Critical Findings

### C1-CRIT-01 — Missing `schema_version` column on `app.extracted_data_records`

**Source:** C1 §3 T6; C07 §3.1(b); C10 §2 row 10.6; C10 S7.22 actual DDL (lines 1472–1504)

C1 T6 declares `schema_version VARCHAR(16) NOT NULL DEFAULT '1.0.0'` with a FK to `app.document_class_schemas(document_class, schema_version)`. C07 §3.1(b) adds this column via ALTER TABLE. However, C10 S7.22's `CREATE TABLE app.extracted_data_records` contains **no `schema_version` column**. C07's `trg_validate_extraction_payload` trigger references `NEW.schema_version` (C07 line 143) — this column does not exist, so the trigger would fail at runtime with `column "schema_version" does not exist`.

**Impact:** The document-class registry validation layer (PC-OS-01 fix per C07 R1) cannot function. The four-layer JSONB validation strategy (C1 §4.6) collapses to shape-only validation — the exact defect PC-OS-01 was created to remove. ADR-P0.6-C-004 Decision 2 (validated JSONB with per-document_type required-key/shape validation) cannot be satisfied.

**Required correction:** Add `schema_version VARCHAR(16) NOT NULL DEFAULT '1.0.0'` to `app.extracted_data_records` in C10 S7.22, add FK `(document_classification, schema_version) → app.document_class_schemas(document_class, schema_version)`, and attach `trg_validate_extraction_payload` to the table.

---

### C1-CRIT-02 — `ocr_metadata` column absent from T1–T26 typed field catalogue

**Source:** C1 §3 T1–T26 table; C10 S7.22 line 1493; C07 §2 Tier-2 diagram

C10 S7.22 includes `ocr_metadata JSONB NOT NULL DEFAULT '{}'::jsonb` (line 1493) and C07's Tier-2 diagram includes it. C1's typed field catalogue T1–T26 lists 26 fields but **omits `ocr_metadata` entirely**, with no T-number, type, nullability, or index. C1 §4.5 references `ocr_metadata` implicitly but gives it no specification.

**Impact:** A physical column exists in the canonical DDL that is not accounted for in the design's authoritative field catalogue. T1–T26 cannot be relied upon as complete.

**Required correction:** Add `ocr_metadata` to C1 §3 as a T-series entry (type JSONB, NOT NULL, DEFAULT `'{}'::jsonb`, source OCR provider, tenant-scoped yes). Update §4.1 example and §4.5 table.

---

### C1-CRIT-03 — Cross-tenant FK bypass: `document_id` is not a tenant-composite foreign key

**Source:** C1 §6 FK table; C03 §5.4 row 44; C04 §4.4; C10 S7.22 line 1475

C04 §4.4 explicitly warns: "Foreign-key checks run as the constraint owner and bypass RLS — a child row could reference a parent row in another tenant | C05 composite `(tenant_id, <pk>)` FKs". C10 S7.22 defines `document_id UUID NOT NULL REFERENCES app.documents(document_id) ON DELETE RESTRICT` — a plain single-column FK, not tenant-composite. C03 §5.4 row 44 confirms the same plain FK.

**Impact:** A transaction bound to tenant A can insert an `extracted_data_records` row with `tenant_id = A` and `document_id` pointing at a tenant-B document. The FK check passes (the document exists), RLS permits the insert (session `tenant_id` matches the row's `tenant_id = A`), but the extraction now references a foreign-tenant document. This is a cross-tenant data leak and integrity violation, undermining ADR-P0.6-C-002 and RP-017.

**Required correction:** Convert `extracted_data_records.document_id` and `document_version_id` to tenant-composite foreign keys: `FOREIGN KEY (tenant_id, document_id) REFERENCES app.documents(tenant_id, document_id)` and `FOREIGN KEY (tenant_id, document_version_id) REFERENCES app.document_versions(tenant_id, document_version_id)`. Add supporting unique indexes on `(tenant_id, document_id)` on `app.documents` and `(tenant_id, version_id)` on `app.document_versions`. Register these indexes in C06.

---

### C1-CRIT-04 — Missing `(tenant_id, document_id)` index for Q1 query pattern

**Source:** C1 §5 index table I1–I10; C1 §8 Q1; C06 §5 B-tree catalogue

C1 §8 Q1: `SELECT * FROM app.extracted_data_records WHERE document_id = :doc_id AND tenant_id = :tid`. C1 §5 indexes I1–I10 include none on `(tenant_id, document_id)`. C06 §5 lists `idx_extracted_data_records_document(document_id, document_version_id)` but not `(tenant_id, document_id)`. Under RLS every query carries `tenant_id = :tid`; without a leading-tenant index on `document_id`, Q1 requires a seq-scan or a less selective index.

**Impact:** Q1 ("find extracted data by document") — one of seven core query contracts — cannot be served by an index. SLA and correctness risk for the document→extraction lookup path.

**Required correction:** Add index `(tenant_id, document_id)` to C1 §5 and to C06 §5 B-tree catalogue. Justify against Q1.

---

### C1-CRIT-05 — Extraction validation triggers defined but not attached in canonical bootstrap DDL

**Source:** C10 §2 row 10.6; C10 S7.22 actual DDL; C07 §3.1(c), §3.2, §4.1

C10 object dependency row 10.6 claims `app.fn_validate_extraction_payload()`, `app.fn_sync_extracted_canonical_columns()`, `app.fn_enforce_extraction_verification_invariants()` attach as triggers at step 7.22 (`extracted_data_records` creation). C10 S7.22's `CREATE TABLE app.extracted_data_records` contains **no trigger definitions**. C07 defines all three triggers but none appear in C10's executable DDL. C10 step 10.6 mentions them but no `CREATE TRIGGER` block exists anywhere in C10.

**Impact:** The three runtime invariants — (a) required-key validation per document class, (b) canonical-column sync from JSONB, (c) verification-status transition guard (INV-032/033) — exist as function text but are never attached. The bootstrap produces a table that accepts any JSONB payload, never syncs tier-1 columns, and allows APPROVED→PENDING reversions.

**Required correction:** Add `CREATE TRIGGER` statements for all three triggers to C10 S7.22 (or a clearly-marked step 10.6 block), attached to `app.extracted_data_records`. Ensure `schema_version` exists first (C1-CRIT-01). Do not claim the triggers are live unless attached in the DDL artifact.

---

## 4. Major Findings

### C1-MAJ-01 — `deleted_at` semantics contradiction

C1 §2.4 says "`extracted_data_records.deleted_at` NULL (no soft delete on extraction rows per current schema)". C1 T26 says `deleted_at TIMESTAMPTZ NULL` — "Soft-delete support". C07 §2.4 says no soft delete on extraction rows. C03 §4.2 row A-10 says `deleted_at` = yes. Three sources disagree. If `deleted_at` exists but RLS/policies don't exclude soft-deleted rows, they remain visible.

**Required correction:** Resolve across C1, C07, C03, C18. Decide soft-delete applicability and make all sources consistent.

---

### C1-MAJ-02 — `cadastral_number` uniqueness scope contradiction

C1 T12/I1 make `cadastral_number` unique per tenant. C06 §3.2 row 18 and INV-017 make it globally unique ("nationally unique by Rosreestr's own registry; duplicating it across tenants would let two agencies claim the same object"). C1 §5 I1 also contradicts itself: description says "Partial UNIQUE" but index type says "Partial B-tree".

**Required correction:** Align C1 with C06 row 18 and INV-017: `cadastral_number` globally unique among live rows (`WHERE deleted_at IS NULL AND cadastral_number IS NOT NULL`), not tenant-scoped.

---

### C1-MAJ-03 — `document_classification` CHECK duplicates `document_class_schemas.ck_dcs_class`

C1 T5 declares a CHECK closed-set constraint on `document_classification`. C10 S7.22 `app.document_class_schemas` has `ck_dcs_class` with the identical closed set. Two sources of truth for the same set; adding a document class requires two DDL changes that can diverge.

**Required correction:** Replace the CHECK with FK `document_classification → app.document_class_schemas(document_class)`, making the registry the sole authority.

---

### C1-MAJ-04 — No FK from `extracted_data_records` to `document_class_schemas`

C1 T6 claims a FK "via trigger" — triggers are not FKs and cannot enforce catalogue-level referential integrity. C10 S7.22 has no FK to `document_class_schemas`. C07's trigger validates by SELECT — application-level only. The `schema_version` column doesn't exist (C1-CRIT-01), so even the trigger can't reference a valid pair.

**Required correction:** Add `schema_version` column (C1-CRIT-01), then FK `(document_classification, schema_version) → app.document_class_schemas(document_class, schema_version)`. Keep trigger for required-key validation only.

---

### C1-MAJ-05 — Tier-1 canonical column sync trigger is incomplete

C07 §3.2 `fn_sync_extracted_canonical_columns` syncs only `cadastral_number`, `transaction_price`, `seller_inn`. C1 T12–T20 defines nine extracted tier-1 columns; six (`currency`, `contract_date`, `buyer_inn`, `seller_name`, `buyer_name`, `notary_registration_number`) are never synced. C1 §4.6 layer 4 claims full mirroring that the trigger does not implement.

**Required correction:** Extend the sync trigger to all tier-1 columns with JSONB counterparts, with guarded parsing. Update C1 §4.6 to reflect actual synced columns.

---

### C1-MAJ-06 — `app.extracted_data_records` not in C09 audit attachment list despite carrying PII

C1 §2.5 and C07 §3.1(d) state `extracted_fields_payload` may contain PII (passport, SNILS, INN, names). C09 §5.4 audit attachments list `deals`, `organizations`, `memberships`, `financial_intents`, `documents` — **not** `extracted_data_records`. Extraction review decisions (APPROVED/REJECTED, reviewer identity) produce no audit trail. INV-032/033 reviewer attribution is not audited.

**Required correction:** Add `app.extracted_data_records` to C09 §5.4 with `TG_ARGV[0] = 'extracted_data_id'`. Apply C09 PII masking to `extracted_fields_payload` in audit `old_values`/`new_values`.

---

## 5. Minor Findings

| ID | Summary | Required correction |
|----|---------|---------------------|
| C1-MIN-01 | `bounding_box` JSONB shape unvalidated; deferred to Package D | Accept as documented residual risk; add CHECK when coordinate unit confirmed |
| C1-MIN-02 | No declarative CHECK for `reviewer_user_id IS NOT NULL WHEN APPROVED AND confidence < 0.85` | None required — trigger-enforced per C18 classification |
| C1-MIN-03 | `confidence_score` NOT NULL with no DEFAULT | Document NOT NULL requirement in §4.9 |
| C1-MIN-04 | `version` index (I7) of questionable utility — PK already serves optimistic concurrency | Remove I7 unless a `version`-only query pattern is identified |

---

## 6. ADR Compliance — Independent Assessment

| ADR | Requirement | C1 Claim | Independent Result | Blocker |
|-----|-------------|----------|---------------------|---------|
| ADR-P0.6-B-007 | Document ≠ ExtractedData; RESTRICT cross-aggregate FK | COMPLIANT | PARTIAL — separate aggregates preserved; RESTRICT correct; but cross-tenant FK bypass | C1-CRIT-03 |
| ADR-P0.6-C-001 | Clean target-state baseline, reproducible | COMPLIANT | PARTIAL — references objects (`schema_version`, triggers) not in baseline DDL | C1-CRIT-01, C1-CRIT-05 |
| ADR-P0.6-C-002 | Single-schema multi-tenancy; `tenant_id` NOT NULL; RLS | COMPLIANT | PARTIAL — `tenant_id` NOT NULL present; but FK checks bypass RLS without composite FK | C1-CRIT-03 |
| ADR-P0.6-C-003 | Table-per-aggregate; identity-only FKs | COMPLIANT | PASS — one table per aggregate A-10; cross-aggregate FKs RESTRICT | — |
| ADR-P0.6-C-004 | Hybrid: typed columns + validated JSONB + field items | COMPLIANT | FAIL — validation layer non-functional; sync trigger incomplete; no FK to schema registry | C1-CRIT-01, C1-CRIT-05, C1-MAJ-04, C1-MAJ-05 |
| ADR-P0.6-C-006 | Partial unique indexes for soft-deleted records | COMPLIANT | CONDITIONAL — `cadastral_number` scope contradicts INV-017; `deleted_at` applicability unresolved | C1-MAJ-01, C1-MAJ-02 |
| ADR-P0.6-C-007 | Immutable ledger / append-only audit | N/A | NOT APPLICABLE — extraction records are mutable | — |
| ADR-P0.6-C-008 | Legal validation isolation gates | N/A | NOT APPLICABLE — L-gates apply to D10/D16 implementation | — |

---

## 7. Principle Compliance (RP-001…RP-018)

| Principle | C1 Claim | Independent Result | Blocker |
|-----------|----------|---------------------|---------|
| RP-003 Unified Data Model | COMPLIANT | CONDITIONAL — single canonical table; but tier-1/tier-2 divergence for 6 columns | C1-MAJ-05 |
| RP-007 Document Management & Intelligence | COMPLIANT | CONDITIONAL — three-tier storage; but extraction changes not audited despite PII | C1-MAJ-06 |
| RP-009 Russian Legal & Regulatory Alignment | COMPLIANT | CONDITIONAL — tier-1 Russian fields present; but `cadastral_number` scope contradicts INV-017 | C1-MAJ-02 |
| RP-017 Security & Tenant Isolation | COMPLIANT | FAIL — non-composite FK allows cross-tenant reference; RLS bypass hole | C1-CRIT-03 |
| RP-018 End-to-End Traceability | COMPLIANT | CONDITIONAL — versioning + audit trigger claimed; but audit trigger not attached; extraction not in audit list | C1-CRIT-05, C1-MAJ-06 |

---

## 8. Invariant Compliance (INV-031…INV-033)

| INV | Statement | C18 Enforcement | Independent Result | Blocker |
|-----|-----------|-----------------|---------------------|---------|
| INV-031 | Extracted data references exactly one source document and version | DATABASE_ENFORCED — NOT NULL FK RESTRICT on both | PARTIAL — FKs exist and are RESTRICT; but not tenant-composite so cross-tenant reference possible | C1-CRIT-03 |
| INV-032 | Low-confidence extraction requires human review before approval | DATABASE_ENFORCED — trigger | CONDITIONAL — trigger defined in C07 but **not attached** in bootstrap DDL | C1-CRIT-05 |
| INV-033 | Verification transitions PENDING→APPROVED\|REJECTED only; APPROVED terminal | DATABASE_ENFORCED — same trigger | CONDITIONAL — same as INV-032; trigger not attached | C1-CRIT-05 |

---

## 9. Per-Tier Detailed Assessment

**Tier 1 (T1–T26):** 24 of 26 fields exist in DDL and catalogue and are consistent. Two exceptions: T6 `schema_version` (missing from DDL — C1-CRIT-01) and T26 `deleted_at` (semantics contradiction — C1-MAJ-01). `ocr_metadata` exists in DDL but is absent from catalogue (C1-CRIT-02). Six tier-1 columns are not synced by the trigger (C1-MAJ-05).

**Tier 2 (JSONB):** `extracted_fields_payload` and `ocr_metadata` exist in DDL. `jsonb_typeof = 'object'` CHECK and `confidence_score` CHECK exist. Required-key enforcement trigger and sync trigger are defined but not attached (C1-CRIT-05). `schema_version` column referenced by the validation trigger does not exist (C1-CRIT-01).

**Tier 3 (field items):** All specified elements exist in DDL and catalogue and are consistent, including unique index `(extracted_data_id, field_key, page_number)`, `(field_key)` index, and low-confidence partial index.

---

## 10. Query Contract Assessment (Q1–Q7)

Q2–Q7 are supported by indexes I1–I6 (with the `cadastral_number` scope caveat from C1-MAJ-02). **Q1 is not supported** — no `(tenant_id, document_id)` index exists (C1-CRIT-04).

---

## 11. Verdict

**CONDITIONAL PASS — NOT READY FOR OWNER APPROVAL**

The C1 design is internally coherent at the prose level and correctly captures the three-tier hybrid storage model, the D7/D8 aggregate separation, the RESTRICT cross-aggregate FKs, and the INV-031/032/033 invariant structure. However, **five critical findings** invalidate the design as specified against the actual canonical DDL:

1. **`schema_version` column missing** — the document-class registry validation layer cannot function.
2. **`ocr_metadata` omitted from field catalogue** — documentation/DDL mismatch.
3. **Non-composite FK allows cross-tenant references** — RP-017 tenant isolation violation.
4. **Missing `(tenant_id, document_id)` index** — Q1 query contract unsupported.
5. **Validation/verification triggers not attached** — INV-032/033 and required-key validation are dead code.

Additionally, **six major findings** (deleted_at semantics, cadastral_number scope, duplicate CHECK, missing FK to schema registry, incomplete sync trigger, missing audit attachment) must be resolved or formally accepted.

**C1 may be resubmitted for independent review** when all critical findings are corrected in both the design artifacts and the canonical bootstrap DDL (C10 S7.22), and the corrections are reflected in C1 text. All major findings must be corrected or formally accepted with owner sign-off. A re-review by Antigravity (or a designated replacement) is required before owner approval.

---

## 12. Project Memory Registration Status

This review has been registered through the project memory files (repository-backed, per project governance):

- **Task `p0-6-c-c1`**: status remains `in_progress` in `docs/project_memory/WORK_ITEMS.json`; review findings registered under this task ID.
- **Evidence `ev-1795605593`** (pre-existing, from M5) — this review is a new evidence item awaiting registration as a separate evidence entry in `docs/project_memory/VERIFICATION_EVIDENCE.json`.
- **Review deliverables:**
  - `docs/architecture/P0.6/C_DATABASE/c1/independent_review/C1_INDEPENDENT_REVIEW_REPORT.md` (this report)
  - `docs/architecture/P0.6/C_DATABASE/c1/independent_review/C1_FINDINGS_REGISTER.md` (15 findings: 5 critical, 6 major, 4 minor)
  - `docs/architecture/P0.6/C_DATABASE/c1/independent_review/C1_ACCEPTANCE_MATRIX.md` (acceptance criteria, ADR compliance, principle compliance, invariant compliance, per-tier assessment, query contract assessment)

**C1 is NOT accepted and Package C is NOT marked ready for independent review** until the blocking findings are resolved.
