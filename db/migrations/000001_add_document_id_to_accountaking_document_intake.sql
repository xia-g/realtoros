DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 
        FROM information_schema.columns 
        WHERE table_schema = 'accounting' 
          AND table_name = 'document_intake' 
          AND column_name = 'document_id'
    ) THEN
        ALTER TABLE accounting.document_intake ADD COLUMN document_id TEXT;
    END IF;
END $$;
\\n
\\n-- Backfill document_id from public.document_intake
UPDATE accounting.document_intake a
SET document_id = public.document_intake.document_id
FROM public.document_intake
WHERE a.checksum = public.document_intake.checksum
  AND a.document_id IS NULL;
\\n
\\n-- Add foreign key constraint
ALTER TABLE accounting.document_intake 
ADD CONSTRAINT IF NOT EXISTS fk_accounting_document_intake_document_id 
FOREIGN KEY (document_id) REFERENCES public.document_intake(document_id);