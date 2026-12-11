-- 113_document_intake_canonical_link.sql
--
-- Bridge between the OCR intake pipeline and the canonical document model.
-- accounting.document_intake keeps its file metadata (file_name, file_hash,
-- mime_type, file_size); the canonical document id for the same file lives in
-- app.documents. This column stores that link so the post-OCR stage can attach
-- the document to a deal without re-uploading the file.
--
-- Scope: one nullable column, no data change, no RLS change.

ALTER TABLE accounting.document_intake
    ADD COLUMN IF NOT EXISTS canonical_document_id uuid;

COMMENT ON COLUMN accounting.document_intake.canonical_document_id IS
    'app.documents.document_id created for this intake; NULL until the post-OCR stage links it.';
