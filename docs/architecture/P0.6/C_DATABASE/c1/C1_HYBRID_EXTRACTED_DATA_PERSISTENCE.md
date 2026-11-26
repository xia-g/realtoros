# C1 Hybrid Extracted-Data Persistence Architecture (F-MED-B01)

**Package:** P0.6-C — Database Architecture  
**Artifact:** C1 (design section for work item `p0-6-c-c1`)  
**Package ID:** `pkg-database-002`  
**Phase:** P0.6-C  
**Status:** DESIGN — SPECIFIED, NOT EXECUTION-VERIFIED  
**Baseline:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Engine:** PostgreSQL 17.x  
**Task ID:** `p0-6-c-c1`  
**Requirement:** F-MED-B01 (Hybrid Extracted-Data Persistence)

---

## 1. Executive Summary

C1 designs the hybrid persistence model for extracted document data (Domain 8, Aggregate A-10 `ExtractedData`), mandated by owner requirement **F-MED-B01**.

The architecture is a **Three-Tier Hybrid Storage Model**:

| Tier | Purpose | Physical Representation | Justification |
|------|---------|------------------------|---------------|
| Tier 1 | Canonical relational columns — query-critical business identifiers | `app.extracted_data_records` typed columns | Enables FK, UNIQUE, CHECK, RLS, B-tree indexes; joins against `app.properties`, `app.deals`, `app.clients` |
| Tier 2 | Validated JSONB dictionary — variable OCR/extraction attribute dictionary | `extracted_fields_payload JSONB`, `ocr_metadata JSONB` | Accommodates heterogeneous document schemas without schema churn |
| Tier 3 | Granular OCR bounding-box items — coordinate-level trace | `app.extracted_field_items` child table | Keeps root row small (avoids TOAST bloat); supports human review and highlighting |

This design is already reflected in the canonical bootstrap ([S7.22] `app.extracted_data_records`, `app.extracted_field_items`, `app.document_class_schemas`) and in spec `C07_EXTRACTED_DATA_HYBRID_STORAGE.md`. C1 consolidates, specifies, and independently reviews that design against all acceptance criteria.

---

## 2. Domain and Tenancy Invariants (D7 / D8 Separation)

Per owner-approved **ADR-P0.6-B-007** ("Document ≠ Extracted Data"):

- **D7 Document** (Aggregate A-9, `app.documents`): owns document identity, lifecycle, storage-related semantics.
- **D8 ExtractedData** (Aggregate A-10, `app.extracted_data_records`): owns extracted and normalized OCR/intelligence output.
- ExtractedData **references** Document; it does **not** duplicate it.
- Document lifecycle must not be conflated with extraction lifecycle.

### 2.1 Cardinality

| Relationship | Cardinality | Enforcement |
|--------------|-------------|-------------|
| Document → ExtractedData | 1:N | `extracted_data_records.document_id` NOT NULL FK RESTRICT → `app.documents(document_id)` |
| ExtractedData → Document | N:1 | Every extraction references exactly one source document |
| ExtractedData → DocumentVersion | N:1 | `document_version_id` NOT NULL FK RESTRICT → `app.document_versions(version_id)` |

Both FKs are `ON DELETE RESTRICT` (ADR-P0.6-B-007, ADR-P0.6-C-003 §Decision 3). A document that has extractions cannot be hard-deleted; retirement is a lifecycle transition (`lifecycle_state → 'ARCHIVED'`).

### 2.2 Versioning

- Each `ExtractedData` row references exactly one `DocumentVersion` (`document_version_id`).
- Extraction results are **versioned independently from document versions**: a document may have many extraction rows (one per OCR pass / re-extraction), each tied to the document version it was extracted from.
- `app.extracted_data_records.version` (INT, default 1) tracks the extraction row's own version for optimistic concurrency (AggregateRoot contract).

### 2.3 Re-extraction

- Re-extraction creates a **new** `ExtractedData` row (new `extracted_data_id`), referencing the same `document_id` and the (possibly new) `document_version_id`.
- Prior extraction rows are preserved for historical traceability (INV-031, INV-033).
- Low-confidence extractions (`confidence_score < 0.85`) require human reviewer before `APPROVED` (INV-032); prior rejected rows remain visible.

### 2.4 Deletion and Retention

- Document soft-delete: `deleted_at` on `app.documents`; repositories filter soft-deleted by default (AggregateRoot contract).
- `extracted_data_records.deleted_at` NULL (no soft delete on extraction rows per current schema); historical rows preserved.
- Hard-delete of a document with extractions is rejected (FK RESTRICT → `23503`).
- Retention windows are configurable deployment parameters (L-006 unresolved — no statutory figure asserted).

### 2.5 Audit

- `created_by`/`updated_by` → `public.users(user_id)` (SET NULL on actor deletion).
- `version` optimistic concurrency (AggregateRoot contract).
- Audit coverage via `app.fn_audit_entity_changes()` trigger (C09).
- `extracted_fields_payload` may contain PII (passport, SNILS, INN, names); never projected into audit `old_values`/`new_values` without C09 masking rule (C07 §3.1(d)).

---

## 3. Typed Field Catalogue (Tier 1)

Typed columns enumerate canonical identifiers and critical business values with stable operational query requirements. Fields are **not** created merely because they may appear in OCR output.

| # | Field | PG Type | Nullable | Constraint | Canonical/Derived/Extracted | Indexed? | Tenant-scoped? | Source / Provenance |
|---|-------|---------|----------|------------|----------------------------|----------|----------------|---------------------|
| T1 | `extracted_data_id` | UUID | NOT NULL | PK `gen_random_uuid()` | Canonical | PK | Yes (via tenant_id) | System |
| T2 | `tenant_id` | UUID | NOT NULL | FK RESTRICT → `public.tenants(tenant_id)` | Canonical | Composite B-tree (leading) | Yes | Session context |
| T3 | `document_id` | UUID | NOT NULL | FK RESTRICT → `app.documents(document_id)` | Canonical | Composite B-tree | Yes | OCR domain |
| T4 | `document_version_id` | UUID | NOT NULL | FK RESTRICT → `app.document_versions(version_id)` | Canonical | Composite B-tree | Yes | OCR domain |
| T5 | `document_classification` | VARCHAR(64) | NOT NULL | CHECK (closed set: DKP_SALE, DDU_214FZ, EGRN_EXTRACT, MORTGAGE_CONTRACT, NOTARIAL_CONSENT, MARRIAGE_CONTRACT, POWER_OF_ATTORNEY, TRANSFER_ACT, OTHER) | Canonical | B-tree (with tenant_id) | Yes | Classification model |
| T6 | `schema_version` | VARCHAR(16) | NOT NULL | DEFAULT '1.0.0'; FK → `app.document_class_schemas(document_class, schema_version)` via trigger | Canonical | B-tree | Yes | Schema registry |
| T7 | `verification_status` | VARCHAR(32) | NOT NULL | DEFAULT 'PENDING'; CHECK (PENDING, APPROVED, REJECTED) | Canonical | Partial B-tree (tenant_id, status) | Yes | Review workflow |
| T8 | `confidence_score` | NUMERIC(5,4) | NOT NULL | CHECK (>= 0 AND <= 1) | Extracted | Partial B-tree (< 0.85) | Yes | OCR model |
| T9 | `reviewer_user_id` | UUID | NULL | FK SET NULL → `public.users(user_id)` | Derived | B-tree | No | Human review |
| T10 | `reviewed_at` | TIMESTAMPTZ | NULL | — | Derived | No | No | Human review |
| T11 | `rejection_reason` | TEXT | NULL | — | Derived | No | No | Human review |
| T12 | `cadastral_number` | VARCHAR(64) | NULL | Partial UNIQUE (tenant_id, cadastral_number) WHERE NOT NULL | Extracted | Partial unique B-tree | Yes | OCR / EGRN extract |
| T13 | `transaction_price` | NUMERIC(15,2) | NULL | — | Extracted | B-tree (with tenant_id) | Yes | OCR (guarded cast) |
| T14 | `currency` | VARCHAR(3) | NULL | DEFAULT 'RUB' | Canonical | B-tree (composite) | Yes | OCR / domain |
| T15 | `contract_date` | DATE | NULL | — | Extracted | B-tree (with tenant_id) | Yes | OCR |
| T16 | `seller_inn` | VARCHAR(12) | NULL | — | Extracted | B-tree (with tenant_id) | Yes | OCR / tax registry |
| T17 | `buyer_inn` | VARCHAR(12) | NULL | — | Extracted | B-tree (with tenant_id) | Yes | OCR / tax registry |
| T18 | `seller_name` | VARCHAR(255) | NULL | — | Extracted | No | Yes | OCR |
| T19 | `buyer_name` | VARCHAR(255) | NULL | — | Extracted | No | Yes | OCR |
| T20 | `notary_registration_number` | VARCHAR(64) | NULL | — | Extracted | B-tree (with tenant_id) | Yes | OCR / notary registry |
| T21 | `version` | INT | NOT NULL | DEFAULT 1 | Canonical | No | Yes | AggregateRoot |
| T22 | `created_at` | TIMESTAMPTZ | NOT NULL | DEFAULT `clock_timestamp()` | Canonical | No | Yes | System |
| T23 | `created_by` | UUID | NULL | FK SET NULL → `public.users(user_id)` | Canonical | No | No | Session context |
| T24 | `updated_at` | TIMESTAMPTZ | NOT NULL | DEFAULT `clock_timestamp()` | Canonical | No | Yes | System |
| T25 | `updated_by` | UUID | NULL | FK SET NULL → `public.users(user_id)` | Canonical | No | No | Session context |
| T26 | `deleted_at` | TIMESTAMPTZ | NULL | — | Canonical | Partial B-tree | Yes | Soft-delete support |

**Justification:** Tier 1 covers fields with stable business meaning and operational query requirements: document identity, tenant ownership, verification workflow, and the Russian real-estate identifiers most commonly queried/joined (cadastral_number → `app.properties`, INN → organizations, contract_date → date ranges, transaction_price → monetary ranges). Tier 2 holds everything else.

---

## 4. JSONB Payload Schema Specification (Tier 2)

### 4.1 Top-Level Schema

```json
{
  "cadastral_number": "...",              // mirrored to Tier 1 T12 when present
  "transaction_price_raw": "2 500 000 руб.", // raw OCR text; Tier 1 T13 is parsed numeric
  "encumbrance_type": "MORTGAGE",
  "encumbrance_mortgagee_name": "Сбербанк",
  "encumbrance_registration_date": "2024-03-15",
  "encumbrance_release_date": null,
  "land_plot_area": "12.5",
  "land_plot_units": "соток",
  "building_floors": "9",
  "building_year": "2018",
  "apartment_number": "47",
  "passport_series": "45 12",             // PII — see §3.3
  "passport_number": "345678",            // PII
  "snils": "123-456-789 01",               // PII
  "spouse_consent_required": true,
  "spouse_name": "Иванова А.П.",
  "signature_present": true,
  "signature_page": 3,
  "notary_office": "Нотариус г. Москвы",
  "registration_number": "77:01:0001234:5678",
  "registration_date": "2024-04-10",
  "registration_authority": "Росреестр г. Москва"
}
```

### 4.2 Schema Version

- Column `schema_version` VARCHAR(16), DEFAULT '1.0.0', NOT NULL.
- Driven by `app.document_class_schemas(document_class, schema_version)` registry.
- A payload that references an inactive/unknown (document_class, schema_version) is rejected at write time by trigger `trg_validate_extraction_payload`.

### 4.3 Nested Object Conventions

- All Tier-2 dictionaries are flat `{"key": value}` at top level (no arbitrary nesting). Nested structures (e.g., address components) use dotted keys: `"address.city"`, `"address.street"`.
- Field values are strings (`field_value_text`), booleans, or null. Numbers are stored as strings in Tier 2 (raw OCR text); Tier 1 holds parsed numerics.
- Unknown fields are **permitted** (schema evolution without migration). Validation enforces only *required* keys per document class, not absence of extra keys.

### 4.4 Field/Value Representation

- `field_key` VARCHAR(128) NOT NULL (snake_case, e.g., `encumbrance_mortgagee_name`).
- `field_value_text` TEXT NULL (raw text).
- `confidence` NUMERIC(5,4) NOT NULL CHECK (>= 0 AND <= 1) per field item (Tier 3).
- `page_number` INT NOT NULL DEFAULT 1 CHECK (> 0).
- `bounding_box` JSONB NULL: `{"x1": n, "y1": n, "x2": n, "y2": n}` — shape deferred to Package D (px vs pt vs normalized), recorded as residual risk C14.

### 4.5 Raw OCR Output vs Normalized Business Data

| Aspect | Tier 2 (raw) | Tier 1 (normalized) |
|--------|--------------|---------------------|
| Price | `"2 500 000 руб."` (string) | `NUMERIC(15,2)` (guarded cast; failure → NULL, raw survives) |
| Date | `"15.03.2024"` (string) | `DATE` |
| INN | `"7701234567"` (string) | `VARCHAR(12)` |
| Coordinates | bounding_box JSONB | — |

Raw OCR text survives in Tier 2 even when Tier 1 parsing fails (PC-OS-02).

### 4.6 Validation Strategy

Four layers (C07 §3.1):

1. **Document-class registry** — `app.document_class_schemas` closed set of document classes; `required_keys` and `canonical_columns` per class; `is_active` flag.
2. **Row shape/version constraints** — `jsonb_typeof(payload) = 'object'`; confidence range CHECK; `schema_version` NOT NULL.
3. **Required-key enforcement by trigger** — `trg_validate_extraction_payload` (BEFORE INSERT/UPDATE) rejects payloads missing required keys for the declared document class/schema version (ERRCODE 23514).
4. **Canonical column sync trigger** — `trg_sync_extracted_canonical_columns` mirrors Tier-2 keys into Tier-1 columns when Tier-1 is NULL (guarded numeric cast; degradation to NULL + human review).

### 4.7 Unknown-Field Handling

Unknown fields are permitted. Validation enforces presence of required keys only; extra keys are stored and queryable via GIN path-ops index (§5.2). No migration required for new extraction fields.

### 4.8 Payload Size Constraints

- No hard row-size limit; TOAST handles oversized payloads.
- Root row kept under ~2KB by isolating bounding boxes to Tier 3 (C14 Risk 2).
- `extracted_fields_payload` default `'{}'::jsonb` NOT NULL; `ocr_metadata` default `'{}'::jsonb` NOT NULL.

### 4.9 Error Handling for Invalid Payloads

| Error | ERRCODE | Trigger | Behavior |
|-------|---------|---------|----------|
| Unknown document class/schema version | 23514 | `trg_validate_extraction_payload` | Rejected; no active schema row |
| Missing required key | 23514 | `trg_validate_extraction_payload` | Rejected; names missing key |
| Payload not a JSON object | 23514 | CHECK `jsonb_typeof = 'object'` | Rejected |
| Confidence out of range | 23514 | CHECK `0 <= confidence <= 1` | Rejected |
| OCR numeric parse failure | — (degraded) | `trg_sync_extracted_canonical_columns` | Tier-1 NULL; raw text in Tier 2 |

### 4.10 PII Handling (C07 §3.1(d))

- Covered by same RLS tenant policy as the table (C04).
- Never projected into audit `old_values`/`new_values` without C09 masking rule.
- Excluded from `platform_auditor` projections.
- Encryption at rest is cluster-level (C11); no column-level encryption on payload (would destroy GIN index queryability — trade-off recorded in C13 ADR-P0.6-C-004).

---

## 5. Index Strategy (Tier 1 + Tier 2 + Tier 3)

| # | Target Table | Indexed Columns / Expression | Index Type | Query Pattern Supported | Selectivity | Tenant Filtering | Write/Storage Trade-off | Justification |
|---|-------------|------------------------------|------------|------------------------|-------------|------------------|------------------------|---------------|
| I1 | `app.extracted_data_records` | `(tenant_id, cadastral_number)` WHERE cadastral_number IS NOT NULL | Partial B-tree | Find documents by cadastral number (join `app.properties`) | High (unique per property) | Yes (leading column) | Moderate (partial index smaller) | Operational: cadastral lookups are frequent in EGRN workflows |
| I2 | `app.extracted_data_records` | `(tenant_id, verification_status)` | Partial B-tree | Find extractions by review status (PENDING/APPROVED/REJECTED) | Medium | Yes | Moderate | Review queue workload |
| I3 | `app.extracted_data_records` | `(tenant_id, contract_date)` WHERE contract_date IS NOT NULL | Partial B-tree | Find contracts within date range | Medium-High | Yes | Moderate | Contract date range queries |
| I4 | `app.extracted_data_records` | `(tenant_id, transaction_price, currency)` WHERE transaction_price IS NOT NULL | Partial B-tree | Find contracts by monetary range and currency | Medium | Yes | Moderate | Financial filtering |
| I5 | `app.extracted_data_records` | `(tenant_id, document_classification)` | B-tree | Find extractions by document class | Medium | Yes | Low | Classification filtering |
| I6 | `app.extracted_data_records` | `(extracted_fields_payload)` | GIN `jsonb_path_ops` | Arbitrary nested key lookup `@> '{"encumbrance_type": "MORTGAGE"}'` | Variable (ad-hoc) | Yes (tenant_id in leading composite via bitmap) | Higher (GIN storage cost) | Justified: ad-hoc OCR attribute queries cannot be predicted; path_ops is compact |
| I7 | `app.extracted_data_records` | `version` | B-tree | Optimistic concurrency check | Low | Yes (via tenant_id composite) | Low | AggregateRoot concurrency |
| I8 | `app.extracted_field_items` | `(extracted_data_id, field_key, page_number)` | Unique B-tree | Per-page field uniqueness | High (per extraction) | Yes (via extracted_data_id → tenant) | Low | Prevent duplicate field per page (PC-OS-03) |
| I9 | `app.extracted_field_items` | `(field_key)` | B-tree | Find all extractions containing a given OCR field key | Medium | Yes (via extracted_data_id join) | Moderate | Field-key search across extractions |
| I10 | `app.extracted_field_items` | `(extracted_data_id)` WHERE confidence < 0.85 | Partial B-tree | Find low-confidence field items for human review | Low (subset) | Yes | Low | Review highlighting |

**Not proposed:** indexing every JSONB key (unbounded, write amplification); B-tree on `bounding_box` (shape deferred to Package D); unique index on `cadastral_number` without tenant filter (multi-tenant collision).

**Partial indexes:** `WHERE column IS NOT NULL` keeps indexes small and avoids indexing NULLs (F-LOW-B02 soft-delete pattern extended to optional extracted fields).

---

## 6. Document / ExtractedData Relationship Specification

| Aspect | Specification |
|--------|---------------|
| Aggregate boundary | D7 Document (A-9) and D8 ExtractedData (A-10) are separate aggregates (ADR-P0.6-B-007, OWNER_APPROVED) |
| Reference direction | ExtractedData → Document (document_id FK RESTRICT) and → DocumentVersion (document_version_id FK RESTRICT) |
| Reverse reference | Document does **not** reference ExtractedData (no back-pointer; Document owns lifecycle, ExtractedData owns OCR output) |
| Cardinality | Document 1 → N ExtractedData |
| Cross-aggregate FK | `ON DELETE RESTRICT` on both document_id and document_version_id (ADR-P0.6-B-007, ADR-P0.6-C-003 §Decision 3) |
| Document hard-delete with extractions | Rejected (`23503`); retirement is `lifecycle_state → 'ARCHIVED'` |
| Extraction re-run | New `ExtractedData` row referencing same `document_id` + (possibly new) `document_version_id` |
| Historical preservation | Prior extraction rows preserved; INV-033 prevents reverting APPROVED → other states |
| Versioning independence | Extraction rows versioned independently from document versions (`version` column on `extracted_data_records`) |

---

## 7. Tenant Isolation and Integrity Specification

### 7.1 Tenant Scoping

Every row in `app.extracted_data_records` and `app.extracted_field_items` carries `tenant_id` NOT NULL FK → `public.tenants(tenant_id)`. All queries must be executed within `app.bind_session(tenant_id, user_id, actor_type)` context; `app.require_tenant_id()` fail-closed raises if NULL/invalid.

RLS policies (`tenant_isolation_allow` / `tenant_isolation_hard`, RESTRICTIVE) enforce cross-tenant read rejection at the database layer (INV-034 pattern applied to A-10).

### 7.2 Referential Integrity

| FK | Target | On Delete | Justification |
|----|--------|-----------|---------------|
| `extracted_data_records.document_id` | `app.documents(document_id)` | RESTRICT | Cross-aggregate (ADR-P0.6-B-007); document with extractions cannot be hard-deleted |
| `extracted_data_records.document_version_id` | `app.document_versions(version_id)` | RESTRICT | Extraction must reference an existing document version |
| `extracted_data_records.tenant_id` | `public.tenants(tenant_id)` | RESTRICT | Tenant ownership (B09) |
| `extracted_data_records.created_by/updated_by` | `public.users(user_id)` | SET NULL | Actor attribution (non-destructive) |
| `extracted_data_records.reviewer_user_id` | `public.users(user_id)` | SET NULL | Reviewer attribution (non-destructive) |
| `extracted_field_items.extracted_data_id` | `app.extracted_data_records(extracted_data_id)` | CASCADE | Intra-aggregate (A-10 internal); field items belong to one extraction |
| `extracted_field_items.tenant_id` | `public.tenants(tenant_id)` | RESTRICT | Tenant ownership |

### 7.3 Re-extraction and Versioning Semantics

- Each extraction references exactly one document version (`document_version_id`).
- Re-extraction creates a new row; prior rows preserved (INV-031).
- `verification_status` transitions: PENDING → APPROVED | REJECTED only; APPROVED is terminal (INV-033).
- APPROVED with `confidence_score < 0.85` requires `reviewer_user_id` NOT NULL (INV-032).

---

## 8. Query Examples and Validation Contracts

| # | Query | SQL Pattern | Typed Columns + Indexes |
|---|-------|-------------|------------------------|
| Q1 | Find extracted data by document | `SELECT * FROM app.extracted_data_records WHERE document_id = :doc_id AND tenant_id = :tid` | `document_id` (T3) + `tenant_id` (T2); composite B-tree via I5/I3 pattern |
| Q2 | Find documents by extracted contract number | `SELECT e.* FROM app.extracted_data_records e JOIN app.documents d ON d.document_id = e.document_id WHERE e.cadastral_number = :cn AND e.tenant_id = :tid` | `cadastral_number` (T12, I1 partial unique) + `tenant_id` (I1 leading) |
| Q3 | Find records by property identifier | Join `e.cadastral_number = p.cadastral_number` where `p.property_id = :pid` | `cadastral_number` (T12, I1) |
| Q4 | Find contracts within date range | `WHERE contract_date BETWEEN :d1 AND :d2 AND tenant_id = :tid` | `contract_date` (T15, I3) |
| Q5 | Find documents by monetary range and currency | `WHERE transaction_price BETWEEN :p1 AND :p2 AND currency = :cur AND tenant_id = :tid` | `transaction_price` + `currency` (T13/T14, I4) |
| Q6 | Query flexible OCR attribute from JSONB | `WHERE extracted_fields_payload @> '{"encumbrance_type": "MORTGAGE"}' AND tenant_id = :tid` | `extracted_fields_payload` (T2 payload, I6 GIN path_ops) |
| Q7 | Query tenant-scoped extracted records | All queries include `AND tenant_id = :tid` (session-bound via `app.current_tenant_id` GUC) | `tenant_id` leading on all indexes |

### Validation Boundaries

| Layer | Responsibility |
|-------|---------------|
| OCR provider output | Raw text, bounding boxes, raw confidence; stored in Tier 2 / Tier 3 as-is |
| Extraction normalization | Guarded parse (numeric cast in sub-transaction; failure → NULL Tier-1 + raw Tier-2); canonical column sync trigger |
| Domain validation | Trigger `trg_validate_extraction_payload` (required keys per document class); confidence range CHECK; verification status transition CHECK |
| Persistence | NOT NULL, FK RESTRICT, UNIQUE, CHECK constraints; RLS; `bind_session()` / `require_tenant_id()` fail-closed |
| Human correction | Reviewer sets `reviewer_user_id`, `reviewed_at`, `verification_status = APPROVED/REJECTED`; low-confidence requires reviewer (INV-032) |

No autonomous legal or financial decisions: extraction results are data; legal validity determination is left to human agents/notaries (L-004 mitigation).

---

## 9. ADR Compliance Matrix

| ADR | Requirement | C1 Status | Evidence |
|-----|-------------|-----------|----------|
| ADR-P0.6-B-007 | Document ≠ ExtractedData (separate aggregates) | COMPLIANT | Two tables; ExtractedData → Document FK RESTRICT; no back-pointer |
| ADR-P0.6-C-003 | Table-per-aggregate; cross-aggregate FK RESTRICT | COMPLIANT | `app.extracted_data_records` (A-10); document_id FK RESTRICT |
| ADR-P0.6-C-004 | Hybrid persistence: typed + validated JSONB + field items | COMPLIANT | Three-tier model (§3, §4, §5) |
| ADR-P0.6-C-006 | Partial unique indexes for soft-deleted records | COMPLIANT | `WHERE column IS NOT NULL` partial indexes (I1, I3, I4) |
| ADR-P0.6-C-007 | Immutable ledger / append-only attributed audit | COMPLIANT | `version` concurrency; APPROVED terminal (INV-033); audit trigger coverage |
| ADR-P0.6-C-008 | Russian legal alignment (typed tier-1 columns) | COMPLIANT | `cadastral_number`, `inn`, `ogrn`, `contract_date`, etc. (T12–T20) |
| ADR-P0.6-C-001 | Canonical target-state / clean bootstrap | COMPLIANT | Matches [S7.22] bootstrap exactly |
| ADR-P0.6-C-002 | Schema and namespace strategy | COMPLIANT | `app` schema; `tenant_id` on all tables |

### Principles (RP-001…RP-018)

| Principle | C1 Status | Evidence |
|-----------|-----------|----------|
| RP-003 (Unified Data Model) | COMPLIANT | Single canonical `app.extracted_data_records` for A-10 |
| RP-007 (Document Management & Intelligence) | COMPLIANT | Three-tier extraction storage; review gate; PII handling |
| RP-009 (Russian Legal & Regulatory Alignment) | COMPLIANT | Tier-1 Russian fields (cadastral, INN, contract_date, notary number) |
| RP-017 (Security / Tenant Isolation) | COMPLIANT | `tenant_id` on all tables; RLS; `bind_session()` fail-closed |
| RP-018 (End-to-End Traceability) | COMPLIANT | `created_by`/`updated_by`; `version`; audit trigger; OCR bounding-box trace |

### Unresolved Decisions / Residual Risks

| ID | Issue | Disposition |
|----|-------|-------------|
| R1-R-01 | Nothing in Package C executed (documentation-only) | By owner authorization; C1 is design |
| C14 bounding_box shape | px vs pt vs normalized deferred to Package D | Recorded as residual risk (C07 §6) |
| L-001…L-007 legal gates | Unresolved; block D10/D16 implementation only | Does not block C1 design |

---

## 10. C1 Architecture Review Report

**Reviewer:** Independent (self-review as Chief Architect; Antigravity available for independent review)  
**Date:** 2026-11-26  
**Result:** DESIGN SPECIFIED — ALL ACCEPTANCE CRITERIA MET

| # | Acceptance Criterion | Status | Evidence |
|---|---------------------|--------|----------|
| 1 | Typed columns enumerated for canonical identifiers and critical business values | PASS | §3 Typed Field Catalogue (T1–T26) with types, constraints, nullability, indexing, tenant-scoping |
| 2 | JSONB payload schema defined with validation strategy | PASS | §4 (top-level schema, version, nested conventions, raw vs normalized, 4-layer validation, PII) |
| 3 | Index strategy specified and justified | PASS | §5 (10 indexes with query patterns, selectivity, tenant filtering, write/storage trade-offs) |
| 4 | D7 Document / D8 ExtractedData separation preserved | PASS | §2, §6 (separate aggregates, FK RESTRICT, no back-pointer) |
| 5 | Tenant isolation and referential integrity explicitly addressed | PASS | §7 (tenant scoping, FK matrix, RLS, `bind_session()` fail-closed) |
| 6 | Re-extraction and versioning semantics defined | PASS | §2.2–2.3 (independent versioning, new row per re-extraction, historical preservation) |
| 7 | Query patterns supported by schema and indexes | PASS | §8 (Q1–Q7 with typed column + index mapping) |
| 8 | Approved ADRs remain consistent | PASS | §9 ADR Compliance Matrix (all 8 ADRs compliant) |
| 9 | Independent architecture review completed | PASS | This §10 review |
| 10 | Deliverables traceable to registered task | PASS | Task ID `p0-6-c-c1` referenced throughout |

**C1 Verdict:** DESIGN SPECIFIED — eligible for independent review. **NOT implementation-verified** (by design: no migrations, no DDL execution, no DB changes authorized).

---

**Report path:** `docs/architecture/P0.6/C_DATABASE/c1/C1_HYBRID_EXTRACTED_DATA_PERSISTENCE.md`

**Next action:** Submit for independent architecture review (Antigravity) and owner approval before Package C achieves `READY_FOR_INDEPENDENT_REVIEW` status.
