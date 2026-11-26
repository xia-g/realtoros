-- Migration: add document_id column to accounting.document_intake, backfill from public.document_intake, and add foreign key constraint
-- File: db/migrations/000001_add_document_id_to_accounting_document_intake.sql
-- Purpose: Ensure idempotent addition of document_id, populate via checksum match, and enforce referential integrity.

DO $$
BEGIN
    -- Add column if it does not already exist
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

-- Backfill document_id from public.document_intake using checksum match
UPDATE accounting.document_intake a
SET document_id = public.document_intake.document_id
FROM public.document_intake
WHERE a.checksum = public.document_intake.checksum
  AND a.document_id IS NULL;

-- Add foreign key constraint if it does not already exist
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 
        FROM pg_constraint 
        WHERE conname = 'fk_accounting_document_intake_document_id' 
          AND connamespace = 'accounting'::regnamespace
    ) THEN
        ALTER TABLE accounting.document_intake 
        ADD CONSTRAINT fk_accounting_document_intake_document_id 
        FOREIGN KEY (document_id) REFERENCES public.document_intake(document_id);
    END IF;
END $$;