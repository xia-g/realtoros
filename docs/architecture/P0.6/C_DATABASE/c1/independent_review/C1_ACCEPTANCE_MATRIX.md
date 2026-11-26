# C1 Acceptance Matrix — Independent Architecture Review

**Task under review:** `p0-6-c-c1` — C1 Hybrid Extracted-Data Persistence (F-MED-B01)  
**Design artifact:** `docs/architecture/P0.6/C_DATABASE/c1/C1_HYBRID_EXTRACTED_DATA_PERSISTENCE.md`  
**Reviewer:** Antigravity — Independent Database Architect  
**Review date:** 2026-11-26  
**Overall verdict:** NOT ACCEPTED — 5 critical and 6 major findings must be corrected before owner approval

---

## Acceptance Criteria vs Design Artifact

The task's registered acceptance criteria (from `docs/project_memory/WORK_ITEMS.json`, task `p0-6-c-c1`) are evaluated below against the design document and the actual canonical DDL.

| # | Acceptance Criterion (registered) | C1 Design Text Status | Independent Review Status | Evidence / Findings |
|---|-----------------------------------|----------------------|--------------------------|---------------------|
| 1 | Typed columns enumerated for canonical identifiers and critical business values | PASS (T1–T26 enumerated) | **CONDITIONAL** — T6 `schema_version` column does not exist in DDL; T26 `deleted_at` contradicts C07/C03; `ocr_metadata` omitted from catalogue | C1-CRIT-01, C1-CRIT-02, C1-MAJ-01 |
| 2 | JSONB payload schema defined with validation strategy | PASS (§4 four-layer validation) | **FAIL** — `schema_version` column missing so trigger `trg_validate_extraction_payload` cannot run; triggers not attached in bootstrap DDL; no FK to `document_class_schemas` | C1-CRIT-01, C1-CRIT-05, C1-MAJ-04 |
| 3 | Index strategy for extracted-field queries defined | PASS (I1–I10 specified) | **FAIL** — missing `(tenant_id, document_id)` index for Q1; I1 uniqueness scope contradicts C06/INV-017; I7 of questionable utility | C1-CRIT-04, C1-MAJ-02, C1-MIN-04 |
| 4 | D7 Document / D8 ExtractedData separation preserved | PASS (separate aggregates, FK RESTRICT) | **CONDITIONAL** — cross-tenant FK bypass allows tenant A extraction to reference tenant B document; not tenant-composite | C1-CRIT-03 |
| 5 | Tenant isolation and referential integrity explicitly addressed | PASS (§7 tenant scoping, FK matrix) | **FAIL** — plain FK (not composite) bypasses RLS per C04 §4.4; `deleted_at` semantics unresolved | C1-CRIT-03, C1-MAJ-01 |
| 6 | Re-extraction and versioning semantics defined | PASS (§2.2–2.3 new row per re-extraction, INV-031/033) | **CONDITIONAL** — INV-033 trigger not attached in DDL (C1-CRIT-05); `deleted_at` contradiction (C1-MAJ-01) | C1-CRIT-05, C1-MAJ-01 |
| 7 | Query patterns supported by schema and indexes | PASS (§8 Q1–Q7 mapped) | **FAIL** — Q1 lacks supporting index `(tenant_id, document_id)` | C1-CRIT-04 |
| 8 | Approved ADRs remain consistent | PASS (§9 compliance matrix all 8 ADRs) | **FAIL** — ADR-P0.6-C-004 Decision 2 (validated JSONB per-document_type) cannot function without `schema_version`; ADR-P0.6-C-002 (tenant isolation) undermined by non-composite FK | C1-CRIT-01, C1-CRIT-03 |
| 9 | Independent architecture review completed | N/A (this review) | **COMPLETED** — this document | — |
| 10 | Deliverables traceable to registered task | PASS (task ID `p0-6-c-c1` referenced) | **PASS** | C1 header line 10 |

---

## ADR Compliance — Independent Assessment

| ADR | Requirement | C1 Claim | Independent Review Result | Blocker Finding |
|-----|-------------|----------|---------------------------|-----------------|
| ADR-P0.6-B-007 | Document ≠ ExtractedData (separate aggregates, RESTRICT cross-aggregate FK) | COMPLIANT | **PARTIAL** — separate aggregates preserved; RESTRICT on FKs correct; but cross-tenant FK bypass allows cross-tenant extraction→document reference | C1-CRIT-03 |
| ADR-P0.6-C-001 | Clean target-state baseline, reproducible | COMPLIANT | **PARTIAL** — design references objects (schema_version, triggers) not in baseline DDL | C1-CRIT-01, C1-CRIT-05 |
| ADR-P0.6-C-002 | Single-schema multi-tenancy, tenant_id NOT NULL everywhere, RLS | COMPLIANT | **PARTIAL** — tenant_id NOT NULL on both tables; but FK checks bypass RLS without composite FK | C1-CRIT-03 |
| ADR-P0.6-C-003 | Table-per-aggregate, identity-only FKs | COMPLIANT | **PASS** — one table per aggregate A-10; cross-aggregate FKs RESTRICT | — |
| ADR-P0.6-C-004 | Hybrid: typed columns + validated JSONB + field items | COMPLIANT | **FAIL** — validation layer non-functional (missing column, unattached triggers); sync trigger incomplete; no FK to schema registry | C1-CRIT-01, C1-CRIT-05, C1-MAJ-04, C1-MAJ-05 |
| ADR-P0.6-C-006 | Partial unique indexes for soft-deleted records | COMPLIANT | **CONDITIONAL** — `cadastral_number` scope contradicts global uniqueness; `deleted_at` applicability unresolved | C1-MAJ-01, C1-MAJ-02 |
| ADR-P0.6-C-007 | Immutable ledger / append-only audit | N/A for C1 | **NOT APPLICABLE** — extraction records are mutable (not ledger) | — |
| ADR-P0.6-C-008 | Legal validation isolation gates | N/A for C1 | **NOT APPLICABLE** — L-gates apply to D10/D16 implementation, not C1 design | — |

---

## Principle Compliance (RP-001…RP-018)

| Principle | Requirement | C1 Claim | Independent Review Result | Blocker Finding |
|-----------|-------------|----------|---------------------------|-----------------|
| RP-003 | Unified Data Model | COMPLIANT | **CONDITIONAL** — single canonical table; but tier-1/tier-2 divergence for 6 columns | C1-MAJ-05 |
| RP-007 | Document Management & Intelligence | COMPLIANT | **CONDITIONAL** — three-tier storage; but extraction changes not audited despite PII | C1-MAJ-06 |
| RP-009 | Russian Legal & Regulatory Alignment | COMPLIANT | **CONDITIONAL** — tier-1 Russian fields present; but cadastral_number scope contradicts INV-017 | C1-MAJ-02 |
| RP-017 | Security & Tenant Isolation | COMPLIANT | **FAIL** — non-composite FK allows cross-tenant reference; RLS bypass hole | C1-CRIT-03 |
| RP-018 | End-to-End Traceability | COMPLIANT | **CONDITIONAL** — versioning + audit trigger claimed; but audit trigger not attached; extraction not in audit attachment list | C1-CRIT-05, C1-MAJ-06 |

---

## Invariant Compliance (INV-031…INV-033)

| INV | Statement | Enforcement per C18 | Independent Review Result | Blocker Finding |
|-----|-----------|---------------------|---------------------------|-----------------|
| INV-031 | Extracted data references exactly one source document and version | DATABASE_ENFORCED — NOT NULL FK RESTRICT on both | **PARTIAL** — FKs exist and are RESTRICT; but not tenant-composite so cross-tenant reference possible | C1-CRIT-03 |
| INV-032 | Low-confidence extraction requires human review before approval | DATABASE_ENFORCED — trigger `fn_enforce_extraction_verification_invariants` | **CONDITIONAL** — trigger defined in C07 but **not attached** in bootstrap DDL | C1-CRIT-05 |
| INV-033 | Verification transitions PENDING→APPROVED\|REJECTED only; APPROVED terminal | DATABASE_ENFORCED — same trigger | **CONDITIONAL** — same as INV-032; trigger not attached | C1-CRIT-05 |

---

## Per-Tier Detailed Assessment

### Tier 1 — Canonical Relational Columns (T1–T26)

| T# | Field | Type | Nullable | In DDL? | In T-catalogue? | Consistent? | Finding |
|----|-------|------|----------|---------|-----------------|-------------|---------|
| T1 | extracted_data_id | UUID PK | NOT NULL | Yes | Yes | Yes | — |
| T2 | tenant_id | UUID | NOT NULL | Yes | Yes | Yes | — |
| T3 | document_id | UUID FK RESTRICT | NOT NULL | Yes | Yes | Yes (plain FK, not composite) | C1-CRIT-03 |
| T4 | document_version_id | UUID FK RESTRICT | NOT NULL | Yes | Yes | Yes (plain FK, not composite) | C1-CRIT-03 |
| T5 | document_classification | VARCHAR(64) | NOT NULL | Yes | Yes | Yes | C1-MAJ-03 (CHECK duplicates registry) |
| T6 | schema_version | VARCHAR(16) DEFAULT '1.0.0' | NOT NULL | **No** | Yes | **No** | C1-CRIT-01 |
| T7 | verification_status | VARCHAR(32) DEFAULT 'PENDING' | NOT NULL | Yes | Yes | Yes | — |
| T8 | confidence_score | NUMERIC(5,4) CHECK 0–1 | NOT NULL | Yes | Yes | Yes | C1-MIN-03 (no DEFAULT) |
| T9 | reviewer_user_id | UUID FK SET NULL | NULL | Yes | Yes | Yes | C1-MIN-02 (trigger-only INV-032) |
| T10 | reviewed_at | TIMESTAMPTZ | NULL | Yes | Yes | Yes | — |
| T11 | rejection_reason | TEXT | NULL | Yes | Yes | Yes | — |
| T12 | cadastral_number | VARCHAR(64) | NULL | Yes | Yes | Yes | C1-MAJ-02 (scope contradiction) |
| T13 | transaction_price | NUMERIC(15,2) | NULL | Yes | Yes | Yes | C1-MAJ-05 (not synced by trigger) |
| T14 | currency | VARCHAR(3) DEFAULT 'RUB' | NULL | Yes | Yes | Yes | C1-MAJ-05 (not synced) |
| T15 | contract_date | DATE | NULL | Yes | Yes | Yes | C1-MAJ-05 (not synced) |
| T16 | seller_inn | VARCHAR(12) | NULL | Yes | Yes | Yes | C1-MAJ-05 (synced) |
| T17 | buyer_inn | VARCHAR(12) | NULL | Yes | Yes | Yes | C1-MAJ-05 (not synced) |
| T18 | seller_name | VARCHAR(255) | NULL | Yes | Yes | Yes | C1-MAJ-05 (not synced) |
| T19 | buyer_name | VARCHAR(255) | NULL | Yes | Yes | Yes | C1-MAJ-05 (not synced) |
| T20 | notary_registration_number | VARCHAR(64) | NULL | Yes | Yes | Yes | C1-MAJ-05 (not synced) |
| T21 | version | INT DEFAULT 1 | NOT NULL | Yes | Yes | Yes | C1-MIN-04 (I7 index questionable) |
| T22 | created_at | TIMESTAMPTZ DEFAULT clock_timestamp() | NOT NULL | Yes | Yes | Yes | — |
| T23 | created_by | UUID FK SET NULL | NULL | Yes | Yes | Yes | — |
| T24 | updated_at | TIMESTAMPTZ DEFAULT clock_timestamp() | NOT NULL | Yes | Yes | Yes | — |
| T25 | updated_by | UUID FK SET NULL | NULL | Yes | Yes | Yes | — |
| T26 | deleted_at | TIMESTAMPTZ | NULL | Contradicts C07 | Yes | **No** | C1-MAJ-01 (semantics contradiction) |

### Tier 2 — JSONB Payload

| Element | In DDL? | In C1 §4? | Consistent? | Finding |
|---------|---------|-----------|-------------|---------|
| `extracted_fields_payload JSONB NOT NULL DEFAULT '{}'` | Yes | Yes | Yes | — |
| `ocr_metadata JSONB NOT NULL DEFAULT '{}'` | Yes | **No** | **No** | C1-CRIT-02 |
| `jsonb_typeof = 'object'` CHECK | Yes (C07 §3.1(b)) | Yes (C1 §4.6 layer 2) | Yes | — |
| `confidence_score 0–1` CHECK | Yes | Yes | Yes | — |
| Required-key enforcement by trigger | Trigger defined (C07) | Yes (C1 §4.6 layer 3) | **No** — trigger not attached; references missing `schema_version` | C1-CRIT-01, C1-CRIT-05 |
| Canonical column sync trigger | Trigger defined (C07) | Yes (C1 §4.6 layer 4) | **No** — trigger not attached; syncs only 3 of 9 columns | C1-CRIT-05, C1-MAJ-05 |

### Tier 3 — Granular OCR Field Items

| Element | In DDL? | In C1 §5? | Consistent? | Finding |
|---------|---------|-----------|-------------|---------|
| `extracted_field_items` table | Yes | Yes | Yes | — |
| `field_item_id UUID PK` | Yes | Yes | Yes | — |
| `extracted_data_id UUID FK CASCADE` | Yes | Yes | Yes | — |
| `tenant_id UUID NOT NULL FK` | Yes | Yes | Yes | — |
| `field_key VARCHAR(128) NOT NULL` | Yes | Yes | Yes | — |
| `field_value_text TEXT NULL` | Yes | Yes | Yes | — |
| `confidence NUMERIC(5,4) CHECK 0–1` | Yes | Yes | Yes | — |
| `page_number INT CHECK > 0` | Yes | Yes | Yes | — |
| `bounding_box JSONB NULL` | Yes | Yes | Yes | C1-MIN-01 (shape deferred) |
| Unique index `(extracted_data_id, field_key, page_number)` | Yes (C07 §6) | Yes (I8) | Yes | — |
| Index `(field_key)` | Yes (C07 §6) | Yes (I9) | Yes | — |
| Partial index `(extracted_data_id) WHERE confidence < 0.85` | Yes (C07 §6) | Yes (I10) | Yes | — |

---

## Query Contract Assessment (Q1–Q7)

| Q# | Query | Supporting Index | Index Present? | Finding |
|----|-------|------------------|----------------|---------|
| Q1 | Find extracted data by document (`document_id = :doc AND tenant_id = :tid`) | `(tenant_id, document_id)` | **No** | C1-CRIT-04 |
| Q2 | Find documents by cadastral number (`cadastral_number = :cn AND tenant_id = :tid`) | `(tenant_id, cadastral_number)` partial unique | Yes (I1) | — |
| Q3 | Find records by property identifier (join cadastral_number) | `(tenant_id, cadastral_number)` | Yes (I1) | C1-MAJ-02 (scope) |
| Q4 | Find contracts within date range (`contract_date BETWEEN`) | `(tenant_id, contract_date)` partial | Yes (I3) | — |
| Q5 | Find by monetary range + currency | `(tenant_id, transaction_price, currency)` partial | Yes (I4) | — |
| Q6 | Query flexible OCR attribute from JSONB (`@>`) | GIN `jsonb_path_ops` on payload | Yes (I6) | — |
| Q7 | Tenant-scoped extracted records (all queries include `tenant_id`) | `tenant_id` leading on all indexes | Yes | C1-CRIT-03 (FK bypass) |

---

## Blocker Determination

**C1 is NOT ready for owner approval.**

Blocking findings (must be corrected before approval):
- C1-CRIT-01: Missing `schema_version` column — validation layer non-functional
- C1-CRIT-02: `ocr_metadata` omitted from field catalogue
- C1-CRIT-03: Non-composite FK allows cross-tenant reference (RP-017 violation)
- C1-CRIT-04: Missing `(tenant_id, document_id)` index for Q1
- C1-CRIT-05: Validation/verification triggers defined but not attached in DDL

Non-blocking but must be resolved or formally accepted:
- C1-MAJ-01 … C1-MAJ-06
- C1-MIN-01 … C1-MIN-04

---

## Conditions for Re-Review

C1 may be resubmitted for independent review when:

1. All 5 critical findings (C1-CRIT-01 … C1-CRIT-05) are corrected in the design artifacts **and** the canonical bootstrap DDL (C10 S7.22), with the corrections reflected in C1 text.
2. All 6 major findings (C1-MAJ-01 … C1-MAJ-06) are either corrected or formally accepted as known deviations with owner sign-off.
3. The corrected artifacts are re-verified against C03, C04, C05, C06, C07, C09, C18 and all 8 ADRs.
4. A new independent review is performed by Antigravity (this reviewer) or a designated replacement.
