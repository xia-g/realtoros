-- =============================================================================
-- 110 rollback — removes both document intake tables created by
-- 110_document_intake_chain.sql.
--
-- Destructive: the tables carry upload history, so this is only for a database
-- where the chain was created by 110 and never used (`select count(*)` = 0).
-- The accounting schema is dropped only when it is left empty; if any other
-- accounting object exists the drop is skipped and the run fails loudly.
-- =============================================================================

DROP TABLE IF EXISTS accounting.document_intake;
DROP TABLE IF EXISTS public.document_intake;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_class c
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'accounting'
    ) THEN
        DROP SCHEMA IF EXISTS accounting;
    ELSE
        RAISE EXCEPTION 'accounting schema still holds objects; not dropping it';
    END IF;
END
$$;
