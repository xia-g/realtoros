-- 108_posting_idempotency_rollback.sql
--
-- Manual rollback of 108. Not part of the deploy chain.
--
-- Drops the idempotency store only. Ledger entries and posting legs written
-- through the endpoint stay: they are append-only and outlive the schema that
-- made them idempotent. After this rollback a client retry creates a second
-- posting — record that consequence before running it.
--
--   psql "$DATABASE_ADMIN_URL" -v ON_ERROR_STOP=1 --single-transaction \
--        -f backend/migrations/ddl/108_posting_idempotency_rollback.sql

DO $rollback$
BEGIN
    IF to_regclass('app.posting_idempotency_keys') IS NULL THEN
        RAISE NOTICE '108 rollback: app.posting_idempotency_keys is absent, nothing to do';
        RETURN;
    END IF;

    RAISE NOTICE '108 rollback: % idempotency key(s) will be dropped',
        (SELECT count(*) FROM app.posting_idempotency_keys);

    DROP TABLE app.posting_idempotency_keys;
END
$rollback$;
