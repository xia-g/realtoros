-- 092_partition_maintenance_log_v2.sql
--
-- DEF-P06F-OUTBOX-MAINT-001, variant B, authorized by the Owner decision of
-- 2026-11-30 (DEV ONLY / disposable bootstrap DB; the DDL/RLS freeze stays
-- ACTIVE for everything outside this file, the canonical bootstrap is not
-- edited, RLS policies, roles, grants and other tables are not touched, and
-- production is not involved).
--
-- The frozen bootstrap declares outbox.partition_maintenance_log with
-- performed_at / performed_by, a NOT NULL row_count and no target_schema,
-- while fn_retire_partition (canonical_schema_bootstrap.sql -- [S9.11])
-- inserts target_schema, executed_at, executed_by and
-- action = 'DETACH_AND_RELOCATE'. Every retire therefore raised
-- 42703 (target_schema) / 23502 (row_count) / 23514 (action CHECK).
--
-- Variant B fixes the table, not the function: the function body, its
-- signature, owner and privileges are unchanged, the historical literal
-- action = 'DETACH_AND_RELOCATE' is preserved, and no count(*) scan over a
-- large partition is introduced. Consequences accepted with the decision:
-- two semantically parallel audit pairs (performed_* / executed_*) and
-- row_count NULL for retire rows.
--
-- action is widened to VARCHAR(32): the bootstrap declares VARCHAR(16) and
-- 'DETACH_AND_RELOCATE' is 19 characters, so the insert failed with SQLSTATE
-- 22001 before ever reaching the CHECK. Authorized by the Owner decision of
-- 2026-11-30 ("миграция 092 с расширением action до VARCHAR(32) — да, dev-only").
--
-- Idempotent: every step is guarded by a catalog check, so a re-run is a no-op.

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'outbox'
          AND table_name = 'partition_maintenance_log'
          AND column_name = 'target_schema'
    ) THEN
        ALTER TABLE outbox.partition_maintenance_log
            ADD COLUMN target_schema TEXT;
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'outbox'
          AND table_name = 'partition_maintenance_log'
          AND column_name = 'executed_at'
    ) THEN
        -- Existing rows receive the ALTER moment, not the original operation
        -- time; performed_at stays the authoritative timestamp for them.
        ALTER TABLE outbox.partition_maintenance_log
            ADD COLUMN executed_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp();
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'outbox'
          AND table_name = 'partition_maintenance_log'
          AND column_name = 'executed_by'
    ) THEN
        ALTER TABLE outbox.partition_maintenance_log
            ADD COLUMN executed_by TEXT NOT NULL DEFAULT current_user;
    END IF;

    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'outbox'
          AND table_name = 'partition_maintenance_log'
          AND column_name = 'row_count'
          AND is_nullable = 'NO'
    ) THEN
        ALTER TABLE outbox.partition_maintenance_log
            ALTER COLUMN row_count DROP NOT NULL;
    END IF;

    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'outbox'
          AND table_name = 'partition_maintenance_log'
          AND column_name = 'action'
          AND (character_maximum_length IS NULL OR character_maximum_length < 32)
    ) THEN
        ALTER TABLE outbox.partition_maintenance_log
            ALTER COLUMN action TYPE VARCHAR(32);
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conrelid = 'outbox.partition_maintenance_log'::regclass
          AND conname = 'ck_partition_maintenance_action'
          AND pg_get_constraintdef(oid) LIKE '%DETACH_AND_RELOCATE%'
    ) THEN
        ALTER TABLE outbox.partition_maintenance_log
            DROP CONSTRAINT IF EXISTS ck_partition_maintenance_action;
        ALTER TABLE outbox.partition_maintenance_log
            ADD CONSTRAINT ck_partition_maintenance_action
            CHECK (action IN ('CREATED', 'DETACHED', 'ARCHIVED', 'DROPPED', 'REFUSED',
                              'DETACH_AND_RELOCATE'));
    END IF;
END;
$$;
