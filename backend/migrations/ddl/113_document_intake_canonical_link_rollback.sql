-- 113_document_intake_canonical_link_rollback.sql

ALTER TABLE accounting.document_intake
    DROP COLUMN IF EXISTS canonical_document_id;
