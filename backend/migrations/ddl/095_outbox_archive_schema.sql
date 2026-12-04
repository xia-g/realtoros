-- 095_outbox_archive_schema.sql
--
-- DEF-P06F-OUTBOX-MAINT-002. outbox.fn_retire_partition() (canonical bootstrap)
-- detaches an aged partition and relocates it into outbox_archive, but no init
-- step ever created that schema: on a database built only from the canonical
-- bootstrap the maintenance call failed with
--   ERROR: schema "outbox_archive" does not exist.
-- The dev database only worked because the schema had been created by hand.
--
-- Idempotent: safe to re-run.
--
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f backend/migrations/ddl/095_outbox_archive_schema.sql

BEGIN;

CREATE SCHEMA IF NOT EXISTS outbox_archive;

COMMENT ON SCHEMA outbox_archive IS
    'Aged outbox partitions detached by outbox.fn_retire_partition(). Admin-only: no runtime grants.';

COMMIT;
