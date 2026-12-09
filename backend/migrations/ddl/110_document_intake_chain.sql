-- =============================================================================
-- 110 — document intake chain (OCR → intake → resolve)
--
-- Provenance: the DDL below is copied verbatim from the two legacy alembic
-- migrations that own these tables, so the shape no longer depends on running
-- alembic against a fresh database:
--   * accounting.document_intake — legacy_archive/063_create_accounting_document_intake.py
--     (`_DDL`, `_INDEXES`; 18 columns, `pk_document_intake`, 3 indexes)
--   * public.document_intake     — legacy_archive/048_create_document_intake_table.py
--     (`_DOCUMENT_INTAKE_DDL`; 17 columns, text PK)
--
-- Gate A model C: both intake tables stay, each with its own status vocabulary;
-- nothing is unified, no data is moved. The two rows are linked by convention
-- (`public.document_intake.document_id` == `accounting.document_intake.id`);
-- there is deliberately no foreign key between them, because the upload path
-- writes the accounting row first (backend/api/routes/uploads.py) and a plain FK
-- would break that order.
--
-- Deliberately NOT included:
--   * no GRANT — runtime ACL is owned by backend/scripts/init_runtime_privileges.py
--     (Owner decision DEC-BLK-SETTINGS-GRANTS, Option 2);
--   * no RLS — neither table carries `tenant_id`; isolation is by `company_id`
--     and tenant policies belong to the target accounting DDL;
--   * no FK to public.companies — that table is superseded in the target
--     (SCHEMA_GAPS G-05/G-31); the boundary is enforced in the API
--     (get_accounting_company_id / reject_foreign_company).
--
-- Idempotent: safe to re-run; every object is created only if absent.
-- =============================================================================

CREATE SCHEMA IF NOT EXISTS accounting;

CREATE TABLE IF NOT EXISTS accounting.document_intake (
    id                      UUID            NOT NULL DEFAULT gen_random_uuid(),
    company_id              UUID            NOT NULL,
    file_name               VARCHAR(255)    NOT NULL,
    file_hash               VARCHAR(64)     NOT NULL,
    file_size               BIGINT          NOT NULL DEFAULT 0,
    mime_type               VARCHAR(100)    NOT NULL DEFAULT '',
    classification          VARCHAR(50)     NOT NULL DEFAULT 'other',
    confidence              REAL            NOT NULL DEFAULT 0,
    extracted_text          TEXT            NOT NULL DEFAULT '',
    extracted_fields        JSONB           NOT NULL DEFAULT '{}'::jsonb,
    events_created          INTEGER         NOT NULL DEFAULT 0,
    obligations_created     INTEGER         NOT NULL DEFAULT 0,
    warnings                TEXT[]          NOT NULL DEFAULT '{}'::text[],
    status                  VARCHAR(20)     NOT NULL DEFAULT 'processed',
    created_at              TIMESTAMPTZ     NOT NULL DEFAULT now(),
    final_type              VARCHAR(50)     NULL DEFAULT '',
    promoted_deal_id        UUID            NULL,
    confidence_auto_promoted BOOLEAN        NULL DEFAULT false,
    CONSTRAINT pk_document_intake PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS idx_di_company ON accounting.document_intake (company_id);
CREATE INDEX IF NOT EXISTS idx_di_created ON accounting.document_intake (created_at DESC);
CREATE INDEX IF NOT EXISTS idx_di_hash ON accounting.document_intake (file_hash);

CREATE TABLE IF NOT EXISTS public.document_intake (
    document_id       TEXT NOT NULL PRIMARY KEY,
    organization_id   TEXT NOT NULL DEFAULT '',
    uploaded_by       TEXT NOT NULL DEFAULT '',
    uploaded_at       TIMESTAMP NOT NULL DEFAULT now(),
    status            TEXT NOT NULL DEFAULT 'UPLOADED',
    pipeline_stage    TEXT NOT NULL DEFAULT '',
    storage_uri       TEXT NOT NULL DEFAULT '',
    mime_type         TEXT NOT NULL DEFAULT '',
    page_count        INTEGER NOT NULL DEFAULT 0,
    size_bytes        BIGINT NOT NULL DEFAULT 0,
    checksum          TEXT NOT NULL DEFAULT '',
    original_filename TEXT NOT NULL DEFAULT '',
    metadata          JSONB NOT NULL DEFAULT '{}'::jsonb,
    profile           JSONB NOT NULL DEFAULT '{}'::jsonb,
    promoted_deal_id  UUID,
    created_at        TIMESTAMP NOT NULL DEFAULT now(),
    updated_at        TIMESTAMP NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_document_intake_promoted_deal
    ON public.document_intake (promoted_deal_id);
CREATE INDEX IF NOT EXISTS idx_document_intake_org
    ON public.document_intake (organization_id);
