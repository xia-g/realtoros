-- 098B_p0b_ledger_structural_integrity_rollback.sql
--
-- Explicit rollback of 098B (spec §15.6.5). Safe on a fully applied and on a
-- partially applied 098B: every step is IF EXISTS by catalog.
--
-- Restores the ORIGINAL single-column FK, not a lookalike: the exact definition
-- text must be supplied from the sealed baseline artifact as
-- baseline_constraintdef. Missing variable, missing artifact text, a non-zero
-- cross-tenant count or any post-restore mismatch is a STOP.
--
-- Apply:
--   psql -v ON_ERROR_STOP=1 --single-transaction -d <db> \
--        -v baseline_constraintdef="FOREIGN KEY (ledger_entry_id) REFERENCES app.ledger_entries(ledger_entry_id) ON DELETE RESTRICT" \
--        -f 098B_p0b_ledger_structural_integrity_rollback.sql

\set ON_ERROR_STOP on
\set VERBOSITY verbose

\if :{?baseline_constraintdef}
\else
\set baseline_constraintdef ''
\endif

BEGIN;

SELECT set_config('p0b.baseline_constraintdef', :'baseline_constraintdef', true);

-- Block 0: baseline must be known, and no cross-tenant legs may exist.
DO $pre$
DECLARE
    v_cross bigint;
BEGIN
    IF coalesce(current_setting('p0b.baseline_constraintdef', true), '') = '' THEN
        RAISE EXCEPTION '098B rollback FAIL: baseline artifact text is missing (artifact integrity)'
            USING ERRCODE = '42501';
    END IF;

    SELECT count(*) INTO v_cross
      FROM app.posting_legs l
      JOIN app.ledger_entries e ON e.ledger_entry_id = l.ledger_entry_id
     WHERE l.tenant_id <> e.tenant_id;
    IF v_cross <> 0 THEN
        RAISE EXCEPTION '098B rollback STOP: % cross-tenant leg(s); rollback would hide the damage', v_cross
            USING ERRCODE = '23514';
    END IF;
END;
$pre$;

-- Block 1: triggers and function.
DROP TRIGGER IF EXISTS trg_verify_ledger_complete_on_entry ON app.ledger_entries;
DROP TRIGGER IF EXISTS trg_verify_ledger_complete_on_leg ON app.posting_legs;
DROP FUNCTION IF EXISTS app.fn_verify_ledger_complete();

-- Block 2: composite FK -> original single-column FK.
DO $b2$
DECLARE
    v_def text := regexp_replace(current_setting('p0b.baseline_constraintdef'), '\s+', ' ', 'g');
BEGIN
    IF EXISTS (SELECT 1 FROM pg_constraint
                WHERE conrelid = 'app.posting_legs'::regclass
                  AND conname = 'fk_posting_legs_entry_tenant') THEN
        ALTER TABLE app.posting_legs DROP CONSTRAINT fk_posting_legs_entry_tenant;
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_constraint
                    WHERE conrelid = 'app.posting_legs'::regclass
                      AND conname = 'posting_legs_ledger_entry_id_fkey') THEN
        ALTER TABLE app.posting_legs
            ADD CONSTRAINT posting_legs_ledger_entry_id_fkey
            FOREIGN KEY (ledger_entry_id) REFERENCES app.ledger_entries (ledger_entry_id)
            ON UPDATE NO ACTION ON DELETE RESTRICT
            NOT VALID;
        ALTER TABLE app.posting_legs VALIDATE CONSTRAINT posting_legs_ledger_entry_id_fkey;
    END IF;

    IF regexp_replace(pg_get_constraintdef((SELECT oid FROM pg_constraint
                                             WHERE conrelid = 'app.posting_legs'::regclass
                                               AND conname = 'posting_legs_ledger_entry_id_fkey'), true),
                      '\s+', ' ', 'g') <> v_def THEN
        RAISE EXCEPTION '098B rollback STOP: restored FK does not match the baseline definition'
            USING ERRCODE = '42501';
    END IF;
END;
$b2$;

ALTER TABLE app.ledger_entries
    DROP CONSTRAINT IF EXISTS uq_ledger_entries_id_tenant;

COMMIT;

\echo '098B rollback RESULT: OK'
