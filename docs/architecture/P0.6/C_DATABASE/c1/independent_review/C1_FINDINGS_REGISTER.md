# C1 Findings Register — Independent Architecture Review

**Task under review:** `p0-6-c-c1` — C1 Hybrid Extracted-Data Persistence (F-MED-B01)  
**Design artifact:** `docs/architecture/P0.6/C_DATABASE/c1/C1_HYBRID_EXTRACTED_DATA_PERSISTENCE.md`  
**Reviewer:** Antigravity — Independent Database Architect  
**Review date:** 2026-11-26  
**Review type:** Read-only architecture review — no implementation, DDL, migration, or Git changes authorized

---

## Finding Classification

| Severity | Definition |
|----------|------------|
| **Critical** | Material architectural defect or unresolved contradiction that invalidates the design as specified. Must be corrected before owner approval. |
| **Major** | Significant deviation from an approved ADR, invariant, or source document; or a gap between design text and actual canonical DDL. Must be corrected or formally accepted as a known deviation before owner approval. |
| **Minor** | Non-blocking improvement, clarification, or documentation gap. Does not block owner approval but should be tracked. |

---

## Critical Findings

### C1-CRIT-01 — Missing `schema_version` column on `app.extracted_data_records`

**Severity:** Critical  
**Source location:** C1 §3, row T6; C07 §3.1(b); C10 §2 row 10.6; C10 S7.22 actual DDL (lines 1472–1504)  
**Evidence:**  
- C1 T6 declares `schema_version VARCHAR(16) NOT NULL DEFAULT '1.0.0'` with FK `→ app.document_class_schemas(document_class, schema_version)` via trigger.  
- C10 S7.22 `CREATE TABLE app.extracted_data_records` (lines 1472–1504) contains **no `schema_version` column**.  
- C07 §3.1(b) `ALTER TABLE ... ADD COLUMN schema_version` is not present in C10's DDL.  
- C07's `trg_validate_extraction_payload` trigger references `NEW.schema_version` (line 143 of C07) — this column does not exist, so the trigger would fail at runtime with `column "schema_version" does not exist`.  
- C10 object dependency row 10.6 lists `app.fn_validate_extraction_payload()` depending on 7.22 (`extracted_data_records`), but no such trigger is attached to the table in the actual DDL.

**Architectural impact:** The entire document-class registry validation layer (PC-OS-01 fix per C07 R1) is specified but cannot function. The four-layer JSONB validation strategy (C1 §4.6) collapses to shape-only validation, which is exactly the defect PC-OS-01 was created to remove. ADR-P0.6-C-004 Decision 2 ("validated JSONB … per-document_type required-key/shape validation") cannot be satisfied.

**Required correction:** Add `schema_version VARCHAR(16) NOT NULL DEFAULT '1.0.0'` to `app.extracted_data_records` in the canonical bootstrap DDL (C10 S7.22), and add a FK `(document_classification, schema_version) → app.document_class_schemas(document_class, schema_version)`. Attach `trg_validate_extraction_payload` to the table. Do not edit C1 text to claim the column exists — correct the DDL artifact.

---

### C1-CRIT-02 — `ocr_metadata` column absent from T1–T26 typed field catalogue

**Severity:** Critical  
**Source location:** C1 §3 table (T1–T26); C10 S7.22 actual DDL (line 1493); C07 §2 diagram (Tier 2 block)  
**Evidence:**  
- C10 S7.22 `app.extracted_data_records` includes `ocr_metadata JSONB NOT NULL DEFAULT '{}'::jsonb` (line 1493).  
- C07 §2 Tier-2 block includes `ocr_metadata JSONB NOT NULL DEFAULT '{}'::jsonb`.  
- C1 §3 typed field catalogue T1–T26 lists 26 fields but **omits `ocr_metadata` entirely**.  
- C1 §4.1 JSONB example does not include `ocr_metadata` keys.  
- C1 §4.5 table references `ocr_metadata` implicitly (raw vs normalized) but gives it no T-number, no type, no nullability, no index.

**Architectural impact:** A physical column exists in the canonical DDL that is not accounted for in the design's authoritative field catalogue. This is a duplicate source of truth / documentation-DDL mismatch. Reviewers and implementers cannot rely on T1–T26 as complete.

**Required correction:** Add `ocr_metadata` to C1 §3 as a T-series entry (e.g., T27 or inserted in sequence) with type JSONB, NOT NULL, DEFAULT `'{}'::jsonb`, source OCR provider, tenant-scoped yes, indexed via I6 GIN if queried. Update §4.1 example and §4.5 table accordingly.

---

### C1-CRIT-03 — Cross-tenant FK bypass: `document_id` is not a tenant-composite foreign key

**Severity:** Critical  
**Source location:** C1 §6 table ("Cross-aggregate FK: ON DELETE RESTRICT"); C03 §5.4 row 44; C04 §4.4; C10 S7.22 actual DDL  
**Evidence:**  
- C04 §4.4 states: "Foreign-key checks run as the constraint owner and bypass RLS — a child row could reference a parent row in another tenant | C05 composite `(tenant_id, <pk>)` FKs".  
- C03 §5.4 row 44: `fk_extracted_data_records_document_id` on `extracted_data_records.document_id → app.documents(document_id)`, ON DELETE RESTRICT, class "Cross", **not** tenant-composite.  
- C10 S7.22 DDL line 1475: `document_id UUID NOT NULL REFERENCES app.documents(document_id) ON DELETE RESTRICT` — plain single-column FK, no `tenant_id` component.  
- C1 §7.1 correctly states "Every row … carries `tenant_id` NOT NULL FK → `public.tenants(tenant_id)`" but does not address the FK-check bypass hole.

**Architectural impact:** A transaction bound to tenant A can insert an `extracted_data_records` row with `tenant_id = A` and `document_id = <document belonging to tenant B>`. The FK check passes (document exists), RLS permits the insert (tenant_id matches session context), but the extraction now references a foreign-tenant document — a cross-tenant data leak and integrity violation. ADR-P0.6-C-002 (tenant isolation) and RP-017 are undermined.

**Required correction:** Convert `extracted_data_records.document_id` and `document_version_id` to tenant-composite foreign keys: `FOREIGN KEY (tenant_id, document_id) REFERENCES app.documents(tenant_id, document_id)` and `FOREIGN KEY (tenant_id, document_version_id) REFERENCES app.document_versions(tenant_id, document_version_id)`, each requiring a supporting unique index on the referenced pair `(tenant_id, document_id)` / `(tenant_id, version_id)` on the parent tables. Register the parent-table unique indexes in C06.

---

### C1-CRIT-04 — Missing `(tenant_id, document_id)` index for Q1 query pattern

**Severity:** Critical  
**Source location:** C1 §5 index table I1–I10; C1 §8 Q1; C06 §5 B-tree catalogue  
**Evidence:**  
- C1 §8 Q1: `SELECT * FROM app.extracted_data_records WHERE document_id = :doc_id AND tenant_id = :tid`.  
- C1 §5 indexes I1–I10: none is `(tenant_id, document_id)`. I1 is `(tenant_id, cadastral_number)`, I3 is `(tenant_id, contract_date)`, I5 is `(tenant_id, document_classification)`.  
- C06 §5 lists `idx_extracted_data_records_document(document_id, document_version_id)` (line 271-272) but **not** `(tenant_id, document_id)`.  
- C1 §5 I7 indexes `version` alone, which does not serve Q1.

**Architectural impact:** Q1 ("find extracted data by document") — one of the seven core query contracts — cannot be served by an index. Under RLS every query carries `tenant_id = :tid`, so without a leading `tenant_id` index on `document_id` the planner must either seq-scan or use a less selective index. This is an SLA and correctness risk for the document→extraction lookup path.

**Required correction:** Add index `(tenant_id, document_id)` (and optionally `(tenant_id, document_id, document_version_id)`) to C1 §5 index table and to C06 §5 B-tree catalogue. Justify against Q1.

---

### C1-CRIT-05 — Extraction validation triggers defined but not attached in canonical bootstrap DDL

**Severity:** Critical  
**Source location:** C10 §2 row 10.6; C10 S7.22 actual DDL (lines 1472–1504); C07 §3.1(c), §3.2, §4.1  
**Evidence:**  
- C10 object dependency row 10.6: `app.fn_validate_extraction_payload()`, `app.fn_sync_extracted_canonical_columns()`, `app.fn_enforce_extraction_verification_invariants()` — "function & trigger | 7.22" — claims triggers attach at step 7.22 (`extracted_data_records` creation).  
- C10 S7.22 actual `CREATE TABLE app.extracted_data_records` (lines 1472–1504) contains **no trigger definitions** and no `CREATE TRIGGER` statements referencing this table.  
- C07 §3.1(c) defines `trg_validate_extraction_payload` (BEFORE INSERT/UPDATE OF extracted_fields_payload, document_classification, schema_version).  
- C07 §3.2 defines `trg_sync_extracted_canonical_columns` (BEFORE INSERT/UPDATE OF extracted_fields_payload).  
- C07 §4.1 defines `trg_extraction_verification_invariants` (BEFORE UPDATE OF verification_status).  
- None of these three triggers appear in C10's executable DDL. Step 10.6 in C10's object list is the only place they are mentioned, and no corresponding `CREATE TRIGGER` block exists anywhere in C10.

**Architectural impact:** The three runtime invariants that make C1's design trustworthy — (a) required-key validation per document class, (b) canonical-column sync from JSONB, (c) verification-status transition guard (INV-032/033) — exist as function text but are never attached to the table. The bootstrap produces a table that accepts any JSONB payload, never syncs tier-1 columns, and allows APPROVED→PENDING reversions.

**Required correction:** Add `CREATE TRIGGER` statements for all three triggers to C10 S7.22 (or to a clearly-marked step 10.6 block), attached to `app.extracted_data_records`. Ensure `schema_version` column exists first (C1-CRIT-01). Do not claim the triggers are live unless they are attached in the DDL artifact.

---

## Major Findings

### C1-MAJ-01 — `deleted_at` semantics contradiction between C1 and C07/C03/C18

**Severity:** Major  
**Source location:** C1 §2.4, T26; C07 §2.4; C03 §4.2 row A-10; C18 INV-031  
**Evidence:**  
- C1 §2.4: "`extracted_data_records.deleted_at` NULL (no soft delete on extraction rows per current schema); historical rows preserved."  
- C1 T26: `deleted_at TIMESTAMPTZ NULL` — "Canonical … Soft-delete support".  
- C07 §2.4: "`extracted_data_records.deleted_at` NULL (no soft delete on extraction rows per current schema); historical rows preserved."  
- C03 §4.2 row A-10: `deleted_at` = **yes**, `version` = **yes**.  
- C18 INV-031: "Extracted data always references exactly one source document and version. | DATABASE_ENFORCED | document_id and document_version_id both NOT NULL FK RESTRICT" — no mention of `deleted_at`.

**Architectural impact:** C1 claims soft-delete support (T26) while C07 says no soft delete on extraction rows and C03 says yes. The three sources disagree. If `deleted_at` exists but no RLS/policy excludes soft-deleted rows from queries, soft-deleted extractions remain visible — defeating the purpose. If it doesn't exist, C1 T26 is fiction.

**Required correction:** Resolve the contradiction across C1, C07, C03 and C18. Decide whether `extracted_data_records` is soft-deletable. If yes: add `deleted_at`-aware partial indexes, update RLS policies to exclude `deleted_at IS NOT NULL` rows, and document the soft-delete workflow (C1 §2.4 erasure sequence already hints at it). If no: remove `deleted_at` from T26 and from the DDL.

---

### C1-MAJ-02 — `cadastral_number` uniqueness scope contradiction (tenant vs global)

**Severity:** Major  
**Source location:** C1 §5 I1; C1 T12; C06 §3.2 row 18; C18 INV-017  
**Evidence:**  
- C1 T12: `cadastral_number VARCHAR(64) NULL` — "Partial UNIQUE (tenant_id, cadastral_number) WHERE NOT NULL" — tenant-scoped.  
- C1 §5 I1: `(tenant_id, cadastral_number) WHERE cadastral_number IS NOT NULL` — partial B-tree (not unique). The I1 description says "Partial UNIQUE" but the index type says "Partial B-tree" — inconsistent within C1 itself.  
- C06 §3.2 row 18: `cadastral_number` is **global** (`WHERE deleted_at IS NULL AND cadastral_number IS NOT NULL`), justified by INV-017 ("A cadastral number is nationally unique by Rosreestr's own registry; duplicating it across tenants would let two agencies claim the same object").  
- C18 INV-017: `DATABASE_ENFORCED | partial unique index uq_properties_cadastral ON app.properties(cadastral_number) WHERE cadastral_number IS NOT NULL AND deleted_at IS NULL`.

**Architectural impact:** C1 makes `cadastral_number` unique per tenant, but INV-017 (a C18-verified invariant) and C06 make it globally unique. A tenant-scoped partial unique allows two different tenants to each extract the same cadastral number — violating INV-017's national uniqueness. Conversely, a global unique blocks legitimate multi-agency extraction of the same property. The design cannot satisfy both.

**Required correction:** Align C1 I1/T12 with C06 row 18 and INV-017: `cadastral_number` is globally unique among live rows (`WHERE deleted_at IS NULL AND cadastral_number IS NOT NULL`), not tenant-scoped. Update C1 §5 I1 to "Partial unique B-tree (global)" and remove `tenant_id` from the key. If tenant-scoping is genuinely required for a business reason, obtain an owner decision superseding INV-017.

---

### C1-MAJ-03 — `document_classification` CHECK duplicates `document_class_schemas.ck_dcs_class`

**Severity:** Major  
**Source location:** C1 T5; C07 §3.1(a) `ck_dcs_class`; C10 S7.22 lines 1448–1451  
**Evidence:**  
- C1 T5: `CHECK (closed set: DKP_SALE, DDU_214FZ, EGRN_EXTRACT, MORTGAGE_CONTRACT, NOTARIAL_CONSENT, MARRIAGE_CONTRACT, POWER_OF_ATTORNEY, TRANSFER_ACT, OTHER)`.  
- C10 S7.22 `app.document_class_schemas` (lines 1448–1451): `CONSTRAINT ck_dcs_class CHECK (document_class IN ('DKP_SALE','DDU_214FZ','EGRN_EXTRACT','MORTGAGE_CONTRACT','NOTARIAL_CONSENT','MARRIAGE_CONTRACT','POWER_OF_ATTORNEY','TRANSFER_ACT','OTHER'))`.  
- C07 §3.1(a): same closed set in `ck_dcs_class`.

**Architectural impact:** Two independent sources of truth for the same closed set of document classes. If a new document class is added to `document_class_schemas` (a data change, per C10 S7.22 comment line 1454-1456), the CHECK on `extracted_data_records.document_classification` must also be altered — a two-place DDL change that can silently diverge. ADR-P0.6-C-001 (single baseline, reproducible) is weakened.

**Required correction:** Replace the CHECK on `extracted_data_records.document_classification` with a FK `(document_classification) → app.document_class_schemas(document_class)` (or keep both but document the single source of truth explicitly). Prefer the FK so the registry is the sole authority.

---

### C1-MAJ-04 — No FK from `extracted_data_records` to `document_class_schemas`

**Severity:** Major  
**Source location:** C1 T6 ("FK → app.document_class_schemas(document_class, schema_version) via trigger"); C10 S7.22 actual DDL; C07 §3.1(c)  
**Evidence:**  
- C1 T6 claims a FK to `app.document_class_schemas` "via trigger" — triggers are not FKs; they cannot enforce referential integrity at the catalogue level.  
- C10 S7.22 `app.extracted_data_records` has no FK to `app.document_class_schemas`.  
- C07 §3.1(c) `fn_validate_extraction_payload()` validates by SELECTing from `document_class_schemas` — application-level validation, not declarative RI.  
- The `schema_version` column doesn't exist (C1-CRIT-01), so even the trigger can't reference a valid `(document_class, schema_version)` pair.

**Architectural impact:** The document-class/version pairing is enforced only by a trigger that references a non-existent column. There is no declarative guarantee that an extraction's declared class/schema version is a registered, active pair. The "schema registry" is advisory, not constraining.

**Required correction:** Add `schema_version` column (C1-CRIT-01), then add FK `(document_classification, schema_version) → app.document_class_schemas(document_class, schema_version)` on `extracted_data_records`. Keep the trigger for required-key validation, but let the FK own the class/version pairing.

---

### C1-MAJ-05 — Tier-1 canonical column sync trigger is incomplete

**Severity:** Major  
**Source location:** C07 §3.2 `fn_sync_extracted_canonical_columns`; C1 §4.6 layer 4; C10 S7.22 DDL  
**Evidence:**  
- C07 §3.2 sync trigger only copies `cadastral_number`, `transaction_price`, `seller_inn` from `extracted_fields_payload` to tier-1 columns.  
- C1 T12–T20 defines ten tier-1 extracted columns: `cadastral_number`, `transaction_price`, `currency`, `contract_date`, `seller_inn`, `buyer_inn`, `seller_name`, `buyer_name`, `notary_registration_number`.  
- The sync trigger does not touch `currency`, `contract_date`, `buyer_inn`, `seller_name`, `buyer_name`, `notary_registration_number`.  
- C1 §4.6 layer 4 says "Canonical column sync trigger — `trg_sync_extracted_canonical_columns` mirrors Tier-2 keys into Tier-1 columns when Tier-1 is NULL" — claims full mirroring that the trigger does not implement.

**Architectural impact:** Tier-1 and Tier-2 diverge by design for 6 of 9 extracted tier-1 columns. Queries on `contract_date`, `buyer_inn`, etc. (Q3–Q5) will miss values that exist only in Tier-2 JSONB. The "single source of truth" claim for tier-1 columns is false.

**Required correction:** Extend `fn_sync_extracted_canonical_columns` to sync all tier-1 columns that have a JSONB counterpart (`currency`, `contract_date`, `buyer_inn`, `seller_name`, `buyer_name`, `notary_registration_number`), with guarded parsing for numerics/dates. Update C1 §4.6 to reflect the actual synced column set, or document which columns are intentionally not synced.

---

### C1-MAJ-06 — `app.extracted_data_records` not in C09 audit attachment list despite carrying PII

**Severity:** Major  
**Source location:** C1 §2.5; C09 §5.4 attachments; C07 §3.1(d) PII statement  
**Evidence:**  
- C1 §2.5: "`extracted_fields_payload` may contain PII (passport, SNILS, INN, names); never projected into audit `old_values`/`new_values` without C09 masking rule."  
- C07 §3.1(d): same PII statement.  
- C09 §5.4 attachments: `app.deals`, `app.organizations`, `app.memberships`, `app.financial_intents`, `app.documents` — **`app.extracted_data_records` is absent**.  
- C09 §5.5 "Deliberately not audited" does not list `app.extracted_data_records` as an exclusion — it is simply omitted.

**Architectural impact:** Changes to extraction records (including PII fields like passport series, SNILS, INN) are not audited. INV-032/033 review decisions (APPROVED/REJECTED, reviewer identity) produce no audit trail. RP-018 (end-to-end traceability) and RP-009 (Russian legal alignment — 152-FZ PII processing records) are weakened for extracted data.

**Required correction:** Add `app.extracted_data_records` to C09 §5.4 attachment list with `TG_ARGV[0] = 'extracted_data_id'`. Apply C09 §4.5 PII masking rule to `extracted_fields_payload` in `old_values`/`new_values`. Register this in C1 §2.5 as implemented rather than aspirational.

---

## Minor Findings

### C1-MIN-01 — `bounding_box` JSONB shape deferred to Package D with no validation

**Severity:** Minor  
**Source location:** C1 §4.4; C07 §6; C14 R1-R-02  
**Evidence:** C1 §4.4: "bounding_box JSONB NULL: `{"x1": n, "y1": n, "x2": n, "y2": n}` — shape deferred to Package D (px vs pt vs normalized), recorded as residual risk C14."  
**Impact:** No CHECK validates that `bounding_box` contains exactly four numeric keys. Malformed bounding boxes are storable.  
**Required correction:** Accept as documented residual risk; track in Package D backlog. Add a note in C1 §4.4 that a CHECK constraint `jsonb_typeof(bounding_box) = 'object'` and key presence should be added when the coordinate unit is confirmed.

---

### C1-MIN-02 — No declarative CHECK for `reviewer_user_id` requirement under low-confidence approval

**Severity:** Minor  
**Source location:** C1 §7.3 ("APPROVED with confidence_score < 0.85 requires reviewer_user_id NOT NULL (INV-032)"); C07 §4.1 trigger  
**Evidence:** INV-032 is enforced only by trigger `fn_enforce_extraction_verification_invariants`, not by a declarative CHECK.  
**Impact:** The invariant is trigger-enforced, which is acceptable (C18 classifies INV-032 as DATABASE_ENFORCED via trigger). A CHECK would be stronger but is not required.  
**Required correction:** None required. Document that INV-032 is trigger-enforced per C18 classification.

---

### C1-MIN-03 — `confidence_score` NOT NULL with no DEFAULT

**Severity:** Minor  
**Source location:** C1 T8; C10 S7.22 line 1479  
**Evidence:** `confidence_score NUMERIC(5,4) NOT NULL` with no DEFAULT. Every INSERT must supply a value.  
**Impact:** OCR providers that fail to produce a confidence score force the application to fabricate one or fail the insert. Not a design defect, but an operational consideration.  
**Required correction:** Document the NOT NULL requirement in C1 §4.9 error handling. No DDL change required.

---

### C1-MIN-04 — `version` index (I7) of questionable utility

**Severity:** Minor  
**Source location:** C1 §5 I7  
**Evidence:** I7 indexes `version` alone for "Optimistic concurrency check". Optimistic concurrency uses `UPDATE ... SET version = version + 1 WHERE extracted_data_id = ? AND version = ?` — the `extracted_data_id` (PK) already serves this. A standalone `version` index does not serve any query pattern in Q1–Q7.  
**Impact:** Wasted write amplification and storage.  
**Required correction:** Remove I7 from C1 §5 unless a query pattern requiring `version`-only lookups is identified.

---

## Summary Count

| Severity | Count | IDs |
|----------|-------|-----|
| Critical | 5 | C1-CRIT-01 … C1-CRIT-05 |
| Major | 6 | C1-MAJ-01 … C1-MAJ-06 |
| Minor | 4 | C1-MIN-01 … C1-MIN-04 |
| **Total** | **15** | |

**Blocker determination:** C1-CRIT-01 through C1-CRIT-05 are material defects that invalidate the design as specified. C1 is **not ready for owner approval** until these are corrected in the design artifacts and the canonical bootstrap DDL.
