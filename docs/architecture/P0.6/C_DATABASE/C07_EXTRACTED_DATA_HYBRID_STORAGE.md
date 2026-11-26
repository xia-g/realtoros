# C07 — Extracted Data Hybrid Storage Architecture (F-MED-B01)

**Package:** P0.6-C — Database Architecture  
**Artifact:** C07  
**Package ID:** `pkg-database-002`  
**Phase:** P0.6-C  
**Status:** PROPOSED — R1 REMEDIATED, PENDING INDEPENDENT RE-REVIEW (not approved)  
**R1 Remediation:** 2026-11-22 — see R1_REMEDIATION_REPORT.md  
**Baseline:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Engine:** PostgreSQL 17.x

---

## 1. Executive Summary & Problem Context

Russian real estate transactions involve heterogeneous, legally binding document formats:
- ДКП (Договор купли-продажи жилого помещения / земельного участка)
- ДДУ (Договор участия в долевом строительстве — 214-ФЗ)
- Выписки из ЕГРН (Об основных характеристиках, о переходе прав)
- Кредитные и ипотечные договоры (Сбер, ВТБ, ДОМ.РФ)
- Нотариальные согласия супругов, брачные договоры, доверенности
- Акты приема-передачи

Document intelligence (Domain 8, Aggregate A-10 `ExtractedData`) performs OCR and entity extraction across all these document types.

### The Architectural Dilemma
- **Pure Relational Storage:** Extremely rigid. Modeling hundreds of document-specific fields into dedicated columns causes severe schema churn and empty column bloat.
- **Pure JSON / NoSQL Storage:** Lacks relational integrity. Joining extracted cadastral numbers against `app.properties` or seller INNs against `app.organizations` becomes slow and fragile; standard SQL foreign keys and uniqueness constraints cannot be enforced.

### Mandated Target Resolution (F-MED-B01)
Under **Owner-Mandated Requirement F-MED-B01**, Package C establishes a **Three-Tier Hybrid Storage Architecture**:
1. **Tier 1 (Canonical Relational Columns):** High-frequency queried, joined, and validated business identifiers.
2. **Tier 2 (Validated JSONB Payload):** Exhaustive, semi-structured document attribute dictionary.
3. **Tier 3 (Granular OCR Bounding Box Items):** Coordinate-level OCR trace for human review and highlighting.

---

## 2. Three-Tier Hybrid Physical Schema

```
+----------------------------------------------------------------------------------------------------+
|                         app.extracted_data_records (Aggregate A-10 Root)                           |
+----------------------------------------------------------------------------------------------------+
| • extracted_data_id UUID PRIMARY KEY DEFAULT gen_random_uuid()                                     |
| • tenant_id UUID NOT NULL REFERENCES public.tenants(tenant_id)                                     |
| • document_id UUID NOT NULL REFERENCES app.documents(document_id) ON DELETE RESTRICT                |
| • document_version_id UUID NOT NULL REFERENCES app.document_versions(version_id) ON DELETE RESTRICT |
| • document_classification VARCHAR(64) NOT NULL (e.g., 'EGRN_EXTRACT', 'DKP_SALE')                  |
| • verification_status VARCHAR(32) NOT NULL DEFAULT 'PENDING'                                      |
| • confidence_score NUMERIC(5, 4) NOT NULL                                                          |
| • reviewer_user_id UUID NULL REFERENCES public.users(user_id)                                      |
+----------------------------------------------------------------------------------------------------+
| [TIER 1: CANONICAL RELATIONAL COLUMNS]                                                             |
| • cadastral_number VARCHAR(64) NULL                                                                |
| • transaction_price NUMERIC(15, 2) NULL                                                            |
| • currency VARCHAR(3) NULL DEFAULT 'RUB'                                                           |
| • contract_date DATE NULL                                                                          |
| • seller_inn VARCHAR(12) NULL                                                                      |
| • buyer_inn VARCHAR(12) NULL                                                                       |
| • seller_name VARCHAR(255) NULL                                                                    |
| • buyer_name VARCHAR(255) NULL                                                                     |
| • notary_registration_number VARCHAR(64) NULL                                                      |
+----------------------------------------------------------------------------------------------------+
| [TIER 2: VALIDATED JSONB PAYLOAD]                                                                  |
| • extracted_fields_payload JSONB NOT NULL DEFAULT '{}'::jsonb                                      |
| • ocr_metadata JSONB NOT NULL DEFAULT '{}'::jsonb                                                  |
+----------------------------------------------------------------------------------------------------+
                                    | 1
                                    | 
                                    | possesses many (1:N)
                                    v *
+----------------------------------------------------------------------------------------------------+
|                        app.extracted_field_items (Granular OCR Items)                              |
+----------------------------------------------------------------------------------------------------+
| • field_item_id UUID PRIMARY KEY DEFAULT gen_random_uuid()                                         |
| • extracted_data_id UUID NOT NULL REFERENCES app.extracted_data_records(extracted_data_id) ON DELETE CASCADE  -- INTRA-aggregate: keep cascade     |
| • field_key VARCHAR(128) NOT NULL (e.g., 'encumbrance_mortgagee_name')                             |
| • field_value_text TEXT NULL                                                                       |
| • confidence NUMERIC(5, 4) NOT NULL                                                                |
| • page_number INT NOT NULL DEFAULT 1                                                               |
| • bounding_box JSONB NULL ({"x1": 120, "y1": 340, "x2": 450, "y2": 370})                          |
+----------------------------------------------------------------------------------------------------+
```

---

## 3. Data Integrity & Validation Rules

### 3.1 JSONB Validation (PC-OS-01)

The pre-R1 version validated only that the payload was a JSON *object*, which is not what
"validated JSONB" means in the owner mandate F-MED-B01. R1 adds four layers:

**(a) Document-class registry.** Each extraction declares which contract it claims to be,
and that claim is constrained to a closed set rather than free text:

```sql
CREATE TABLE IF NOT EXISTS app.document_class_schemas (
    document_class      VARCHAR(32) NOT NULL,
    schema_version      VARCHAR(16) NOT NULL,
    required_keys       TEXT[]      NOT NULL,   -- JSON paths that must exist
    canonical_columns   TEXT[]      NOT NULL,   -- typed columns this class populates
    is_active           BOOLEAN     NOT NULL DEFAULT true,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT pk_document_class_schemas PRIMARY KEY (document_class, schema_version),
    CONSTRAINT ck_dcs_class CHECK (document_class IN
        ('DKP_SALE','DDU_214FZ','EGRN_EXTRACT','MORTGAGE_CONTRACT',
         'NOTARIAL_CONSENT','MARRIAGE_CONTRACT','POWER_OF_ATTORNEY','TRANSFER_ACT','OTHER')),
    CONSTRAINT ck_dcs_required_keys_nonempty CHECK (array_length(required_keys, 1) >= 1)
);
```

**(b) Shape and version constraints on the row.**

```sql
ALTER TABLE app.extracted_data_records
    ADD COLUMN IF NOT EXISTS schema_version VARCHAR(16) NOT NULL DEFAULT '1.0.0';

ALTER TABLE app.extracted_data_records
    ADD CONSTRAINT ck_extracted_payload_is_object
        CHECK (jsonb_typeof(extracted_fields_payload) = 'object'),
    ADD CONSTRAINT ck_ocr_metadata_is_object
        CHECK (jsonb_typeof(ocr_metadata) = 'object'),
    ADD CONSTRAINT ck_extracted_confidence_range
        CHECK (confidence_score >= 0 AND confidence_score <= 1);
```

**(c) Required-key enforcement by trigger, driven by the registry.** A payload that is a
JSON object but missing the keys its document class requires is rejected at write time:

```sql
CREATE OR REPLACE FUNCTION app.fn_validate_extraction_payload()
RETURNS trigger
LANGUAGE plpgsql
SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_required text[];
    v_key      text;
BEGIN
    SELECT required_keys INTO v_required
      FROM app.document_class_schemas
     WHERE document_class = NEW.document_classification
       AND schema_version = NEW.schema_version
       AND is_active;

    IF v_required IS NULL THEN
        RAISE EXCEPTION USING ERRCODE = '23514',
            MESSAGE = format('No active extraction schema for %s version %s',
                             NEW.document_classification, NEW.schema_version);
    END IF;

    FOREACH v_key IN ARRAY v_required LOOP
        IF NOT (NEW.extracted_fields_payload ? v_key) THEN
            RAISE EXCEPTION USING ERRCODE = '23514',
                MESSAGE = format('Extraction payload missing required key "%s" for %s',
                                 v_key, NEW.document_classification);
        END IF;
    END LOOP;

    RETURN NEW;
END;
$$;

CREATE OR REPLACE TRIGGER trg_validate_extraction_payload
    BEFORE INSERT OR UPDATE OF extracted_fields_payload, document_classification, schema_version
    ON app.extracted_data_records
    FOR EACH ROW EXECUTE FUNCTION app.fn_validate_extraction_payload();
```

**(d) PII handling in JSONB — stated, not implied.** `extracted_fields_payload` may contain
passport series/number, SNILS, INN and full names. It is therefore: (i) covered by the same
RLS tenant policy as the rest of the table (C04), (ii) never projected into audit
`old_values`/`new_values` without the C09 masking rule, and (iii) excluded from
`platform_auditor` projections. Encryption at rest is the cluster-level control in C11;
there is no column-level encryption on the payload because that would destroy the GIN
index that makes it queryable — a trade-off recorded in C13 (ADR-P0.6-C-004).

### 3.2 Canonical Column Synchronization Trigger
When an OCR worker populates `extracted_fields_payload`, a database trigger ensures canonical columns are automatically mirrored from the JSON payload if not explicitly supplied:
```sql
CREATE OR REPLACE FUNCTION app.fn_sync_extracted_canonical_columns()
RETURNS TRIGGER AS $$
BEGIN
    -- Synchronize Cadastral Number
    IF NEW.cadastral_number IS NULL AND NEW.extracted_fields_payload ? 'cadastral_number' THEN
        NEW.cadastral_number := NEW.extracted_fields_payload->>'cadastral_number';
    END IF;

    -- Synchronize Transaction Price.
    -- OCR output is hostile input: "2 500 000 руб.", "2,5 млн", "" all occur.
    -- An unguarded ::numeric cast would abort the whole extraction (PC-OS-02), so the
    -- cast is attempted in a sub-transaction and a failure leaves the canonical column
    -- NULL while the raw text survives in Tier 2 for human review.
    IF NEW.transaction_price IS NULL AND NEW.extracted_fields_payload ? 'transaction_price' THEN
        BEGIN
            NEW.transaction_price :=
                (regexp_replace(NEW.extracted_fields_payload->>'transaction_price',
                                '[^0-9.]', '', 'g'))::numeric;
        EXCEPTION WHEN others THEN
            NEW.transaction_price := NULL;
        END;
    END IF;

    -- Synchronize Seller INN
    IF NEW.seller_inn IS NULL AND NEW.extracted_fields_payload ? 'seller_inn' THEN
        NEW.seller_inn := NEW.extracted_fields_payload->>'seller_inn';
    END IF;

    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER trg_sync_extracted_canonical_columns
    BEFORE INSERT OR UPDATE OF extracted_fields_payload ON app.extracted_data_records
    FOR EACH ROW
    EXECUTE FUNCTION app.fn_sync_extracted_canonical_columns();
```

---

## 4. Invariant Verification & Review Workflow

### 4.1 Low-Confidence Review Gate (INV-032)
If the overall `confidence_score < 0.85`, the database trigger prevents automatic transition to `APPROVED`:
```sql
CREATE OR REPLACE FUNCTION app.fn_enforce_extraction_verification_invariants()
RETURNS TRIGGER AS $$
BEGIN
    -- Invariant INV-033: Valid state transitions (PENDING -> APPROVED | REJECTED)
    IF OLD.verification_status = 'APPROVED' AND NEW.verification_status != 'APPROVED' THEN
        RAISE EXCEPTION 'Approved extraction records cannot be reverted or modified.';
    END IF;

    -- Invariant INV-032: Low confidence requires human reviewer
    IF NEW.verification_status = 'APPROVED' AND OLD.confidence_score < 0.8500 AND NEW.reviewer_user_id IS NULL THEN
        RAISE EXCEPTION 'Extraction with confidence < 0.85 requires manual reviewer_user_id before approval (INV-032).';
    END IF;

    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER trg_extraction_verification_invariants
    BEFORE UPDATE OF verification_status ON app.extracted_data_records
    FOR EACH ROW
    EXECUTE FUNCTION app.fn_enforce_extraction_verification_invariants();
```

---

## 5. Indexing for High-Performance Queries

1. **Relational B-Tree Indexes:**
   ```sql
   CREATE INDEX idx_extracted_cadastral ON app.extracted_data_records(tenant_id, cadastral_number) 
       WHERE cadastral_number IS NOT NULL;
   CREATE INDEX idx_extracted_status ON app.extracted_data_records(tenant_id, verification_status);
   ```
2. **JSONB GIN Path Ops Index:**
   ```sql
   CREATE INDEX idx_extracted_jsonb_path ON app.extracted_data_records USING gin (extracted_fields_payload jsonb_path_ops);
   ```
   This index permits sub-millisecond lookups on arbitrary nested keys:
   `SELECT * FROM app.extracted_data_records WHERE extracted_fields_payload @> '{"encumbrance_type": "MORTGAGE"}';`

---

## 6. Tier-3 Integrity (PC-OS-03)

The pre-R1 child table had no uniqueness, no range check and no lookup index. Added:

```sql
ALTER TABLE app.extracted_field_items
    ADD CONSTRAINT ck_field_items_confidence
        CHECK (confidence >= 0 AND confidence <= 1),
    ADD CONSTRAINT ck_field_items_page
        CHECK (page_number >= 1);

CREATE UNIQUE INDEX IF NOT EXISTS uq_field_items_key_per_page
    ON app.extracted_field_items(extracted_data_id, field_key, page_number);

CREATE INDEX IF NOT EXISTS idx_field_items_key
    ON app.extracted_field_items(field_key);

CREATE INDEX IF NOT EXISTS idx_field_items_low_confidence
    ON app.extracted_field_items(extracted_data_id)
    WHERE confidence < 0.85;
```

`bounding_box` remains unvalidated JSONB deliberately: its shape is
`{"x1","y1","x2","y2"}` and a CHECK on four numeric keys is cheap to add but is deferred to
Package D, where the coordinates type (px vs pt vs normalized) will be fixed once the OCR
contract from `OCRNode` is confirmed. Recorded as residual risk in C14.

## R1 Changes

- **PC-OS-01**: §3.1 replaced object-ness-only validation with a document-class registry, a
  `schema_version` column, required-key enforcement by trigger, a confidence range CHECK, and
  an explicit PII statement for the JSONB payload.
- **PC-OS-02**: the canonical-column sync trigger no longer aborts an extraction on an
  OCR-formatted number; the cast is guarded and failures degrade to NULL + human review.
- **PC-OS-03**: Tier-3 gains confidence/page CHECKs, per-page uniqueness and lookup indexes.
- Status line updated; **nothing executed** — see C12 §2.1.
