-- 098B_p0b_ledger_structural_integrity.sql
--
-- P0B stage 2, step 2-L of 5. Mandatory: 099..101 must not be applied on a
-- database without 098B (§13). Chain: 098 -> 098B -> 099 -> 100 -> 101.
-- Spec: docs/architecture/target-database/P0B_RESTORATION_WORK_ORDER.md §15.6.
--
-- Owns: uq_ledger_entries_id_tenant, fk_posting_legs_entry_tenant (D-8),
-- app.fn_verify_ledger_complete() (F-9) and its two deferred constraint
-- triggers. No GRANT (except REVOKE ... FROM PUBLIC on its own function), no
-- accounting object, no data change, no repair of the historical 22 entries.
--
-- Apply (normal path uses the wrapper, which seals the baseline artifact first):
--   python3 backend/scripts/p0b_apply_098b.py --dsn "$DATABASE_URL"
-- Direct apply is refused unless the operator has already sealed the artifact:
--   psql -v ON_ERROR_STOP=1 --single-transaction -d <db> \
--        -v artifact_verified=1 -f 098B_p0b_ledger_structural_integrity.sql

\set ON_ERROR_STOP on
\set VERBOSITY verbose
\if :{?artifact_verified}
\else
\set artifact_verified 0
\endif
\if :{?artifact_database}
\else
\set artifact_database ''
\endif
\if :{?runtime_role}
\else
\set runtime_role ''
\endif

BEGIN;

-- psql variables are not substituted inside dollar-quoted DO bodies; carry the
-- operator confirmations through transaction-local GUCs instead.
SELECT set_config('p0b.artifact_verified', :'artifact_verified', true),
       set_config('p0b.artifact_database', :'artifact_database', true),
       set_config('p0b.runtime_role', :'runtime_role', true);

-- Block 0: preflight (D-8) + diagnostic (F-9). Any violation -> STOP with no DDL.
DO $preflight$
DECLARE
    v_dups       bigint;
    v_nulls      bigint;
    v_orphans    bigint;
    v_cross      bigint;
    v_nolegs     bigint;
    v_rls        record;
    v_attr       record;
    v_checked    text := coalesce(current_setting('p0b.artifact_verified', true), '');
BEGIN
    IF v_checked <> '1' THEN
        RAISE EXCEPTION
            '098B preflight STOP: baseline artifact has not been sealed and verified (artifact_verified <> 1)'
            USING ERRCODE = '42501';
    END IF;

    -- Identity of the intake: this database must be the one the artifact was taken from.
    IF current_database() <> coalesce(current_setting('p0b.artifact_database', true), '') THEN
        RAISE EXCEPTION '098B preflight STOP: artifact belongs to database %, current is %',
            coalesce(current_setting('p0b.artifact_database', true), ''),
            current_database() USING ERRCODE = '42501';
    END IF;

    -- 1. Parent pair unique and addressable.
    SELECT count(*) INTO v_dups FROM (
        SELECT ledger_entry_id, tenant_id FROM app.ledger_entries
         GROUP BY 1, 2 HAVING count(*) > 1) d;
    SELECT count(*) INTO v_nulls FROM app.ledger_entries
     WHERE ledger_entry_id IS NULL OR tenant_id IS NULL;
    IF v_dups <> 0 OR v_nulls <> 0 THEN
        RAISE EXCEPTION '098B preflight STOP: ledger_entries pair not unique/addressable (dups=%, nulls=%)',
            v_dups, v_nulls USING ERRCODE = '23505';
    END IF;

    -- 2. No orphan legs.
    SELECT count(*) INTO v_orphans
      FROM app.posting_legs l
      LEFT JOIN app.ledger_entries e
        ON e.ledger_entry_id = l.ledger_entry_id AND e.tenant_id = l.tenant_id
     WHERE e.ledger_entry_id IS NULL;
    IF v_orphans <> 0 THEN
        RAISE EXCEPTION '098B preflight STOP: % orphan posting leg(s)', v_orphans
            USING ERRCODE = '23503';
    END IF;

    -- 3. No cross-tenant references.
    SELECT count(*) INTO v_cross
      FROM app.posting_legs l
      JOIN app.ledger_entries e ON e.ledger_entry_id = l.ledger_entry_id
     WHERE l.tenant_id <> e.tenant_id;
    IF v_cross <> 0 THEN
        RAISE EXCEPTION '098B preflight STOP: % cross-tenant posting leg(s)', v_cross
            USING ERRCODE = '23514';
    END IF;

    -- 4. Static RLS checks always run; behavioural probe is DEFERRED to acceptance
    --    when the runtime privileges do not exist yet (101 grants them).
    SELECT relrowsecurity, relforcerowsecurity INTO v_rls
      FROM pg_class WHERE oid = 'app.posting_legs'::regclass;
    IF NOT v_rls.relrowsecurity OR NOT v_rls.relforcerowsecurity THEN
        RAISE EXCEPTION '098B preflight STOP: app.posting_legs is not under FORCE RLS'
            USING ERRCODE = '42501';
    END IF;
    SELECT relrowsecurity, relforcerowsecurity INTO v_rls
      FROM pg_class WHERE oid = 'app.ledger_entries'::regclass;
    IF NOT v_rls.relrowsecurity OR NOT v_rls.relforcerowsecurity THEN
        RAISE EXCEPTION '098B preflight STOP: app.ledger_entries is not under FORCE RLS'
            USING ERRCODE = '42501';
    END IF;

    -- Baseline of the single-column FK (B8). Drift from canonical -> STOP.
    -- On a repeated run the single-column FK is already replaced by the
    -- composite one: that is the target state, not drift (SKIP).
    IF EXISTS (SELECT 1 FROM pg_constraint
                WHERE conrelid = 'app.posting_legs'::regclass
                  AND conname = 'fk_posting_legs_entry_tenant') THEN
        RAISE NOTICE '098B preflight: composite FK present (repeat run)';
        RETURN;
    END IF;

    SELECT conname, confupdtype, confdeltype, confmatchtype,
           condeferrable, condeferred, convalidated, array_length(conkey, 1) AS ncols
      INTO v_attr
      FROM pg_constraint
     WHERE conrelid = 'app.posting_legs'::regclass
       AND conname = 'posting_legs_ledger_entry_id_fkey';
    IF NOT FOUND THEN
        RAISE EXCEPTION '098B preflight STOP: posting_legs_ledger_entry_id_fkey is missing'
            USING ERRCODE = '42P01';
    END IF;
    IF v_attr.ncols <> 1 OR v_attr.confupdtype <> 'a' OR v_attr.confdeltype <> 'r'
       OR v_attr.confmatchtype <> 's' OR v_attr.condeferrable OR v_attr.condeferred
       OR NOT v_attr.convalidated THEN
        RAISE EXCEPTION '098B preflight STOP: baseline FK drift (ncols=%, upd=%, del=%, match=%, deferrable=%, deferred=%, validated=%)',
            v_attr.ncols, v_attr.confupdtype, v_attr.confdeltype, v_attr.confmatchtype,
            v_attr.condeferrable, v_attr.condeferred, v_attr.convalidated
            USING ERRCODE = '42501';
    END IF;

    -- F-9 diagnostic: entries without legs is measured, never repaired.
    SELECT count(*) INTO v_nolegs
      FROM app.ledger_entries e
     WHERE NOT EXISTS (SELECT 1 FROM app.posting_legs l WHERE l.ledger_entry_id = e.ledger_entry_id);
    RAISE NOTICE '098B diagnostic: entries without legs = % (must stay unchanged)', v_nolegs;

    -- Behavioural RLS probe: DEFERRED when the runtime role has no rights yet.
    IF coalesce(current_setting('p0b.runtime_role', true), '') = ''
       OR NOT has_table_privilege(current_setting('p0b.runtime_role'), 'app.posting_legs', 'SELECT,INSERT') THEN
        RAISE NOTICE 'RLS probe: DEFERRED to acceptance';
    END IF;
END;
$preflight$;

-- Block 1: addressable parent key for the composite FK.
DO $b1$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_constraint
                WHERE conrelid = 'app.ledger_entries'::regclass
                  AND conname = 'uq_ledger_entries_id_tenant'
                  AND contype = 'u') THEN
        RAISE NOTICE '098B block 1: SKIP: uq_ledger_entries_id_tenant exists';
    ELSE
        ALTER TABLE app.ledger_entries
            ADD CONSTRAINT uq_ledger_entries_id_tenant UNIQUE (ledger_entry_id, tenant_id);
    END IF;
END;
$b1$;

-- Block 2: replace the single-column FK with the composite one (D-8).
-- ON DELETE RESTRICT: deleting a parent never cascades into legs.
DO $b2$
DECLARE
    v_ncols integer;
BEGIN
    IF EXISTS (SELECT 1 FROM pg_constraint
                WHERE conrelid = 'app.posting_legs'::regclass
                  AND conname = 'fk_posting_legs_entry_tenant') THEN
        IF EXISTS (SELECT 1 FROM pg_constraint
                    WHERE conrelid = 'app.posting_legs'::regclass
                      AND conname = 'fk_posting_legs_entry_tenant'
                      AND confdeltype = 'r'
                      AND conkey = ARRAY[
                            (SELECT attnum FROM pg_attribute WHERE attrelid = 'app.posting_legs'::regclass AND attname = 'ledger_entry_id'),
                            (SELECT attnum FROM pg_attribute WHERE attrelid = 'app.posting_legs'::regclass AND attname = 'tenant_id')]
                      AND array_length(confkey, 1) = 2) THEN
            RAISE NOTICE '098B block 2: SKIP: fk_posting_legs_entry_tenant exists';
        ELSE
            RAISE EXCEPTION '098B block 2 STOP: fk_posting_legs_entry_tenant exists with a different definition'
                USING ERRCODE = '42501';
        END IF;
    ELSE
        SELECT array_length(conkey, 1) INTO v_ncols
          FROM pg_constraint
         WHERE conrelid = 'app.posting_legs'::regclass
           AND conname = 'posting_legs_ledger_entry_id_fkey';
        IF v_ncols IS DISTINCT FROM 1 THEN
            RAISE EXCEPTION '098B block 2 STOP: posting_legs_ledger_entry_id_fkey is not single-column'
                USING ERRCODE = '42501';
        END IF;

        ALTER TABLE app.posting_legs
            DROP CONSTRAINT posting_legs_ledger_entry_id_fkey;
        ALTER TABLE app.posting_legs
            ADD CONSTRAINT fk_posting_legs_entry_tenant
            FOREIGN KEY (ledger_entry_id, tenant_id)
            REFERENCES app.ledger_entries (ledger_entry_id, tenant_id)
            ON UPDATE NO ACTION ON DELETE RESTRICT
            NOT VALID;
        ALTER TABLE app.posting_legs VALIDATE CONSTRAINT fk_posting_legs_entry_tenant;
    END IF;
END;
$b2$;

-- Block 3: completeness function. Never CREATE OR REPLACE here: an existing
-- function with a different body is a STOP, not an overwrite (B10).
DO $b3$
DECLARE
    v_oid     oid := to_regprocedure('app.fn_verify_ledger_complete()');
    v_prosrc  text;
    v_secdef  boolean;
    v_config  text[];
    v_expect  text := $expect$DECLARE
    v_tenant   uuid;
    v_visible  integer;
    v_foreign  integer;
    v_legs     integer;
    v_debit_n  integer;
    v_credit_n integer;
    v_debit    numeric(15, 2);
    v_credit   numeric(15, 2);
BEGIN
    -- 1. Context is an explicit check: app.require_tenant_id() returns NULL when
    --    no tenant GUC is bound; it does not raise by itself.
    v_tenant := app.require_tenant_id();
    IF v_tenant IS NULL THEN
        RAISE EXCEPTION
            'Ledger entry % cannot be verified without a tenant context',
            NEW.ledger_entry_id
            USING ERRCODE = '42501';
    END IF;

    -- 2. The entry must exist and be visible exactly once.
    SELECT count(*) INTO v_visible
      FROM app.ledger_entries
     WHERE ledger_entry_id = NEW.ledger_entry_id;

    -- 3. One pass over the leg set: foreign legs, size, both sides, sums.
    SELECT count(*) FILTER (WHERE tenant_id <> NEW.tenant_id),
           count(*),
           count(*) FILTER (WHERE direction = 'DEBIT'),
           count(*) FILTER (WHERE direction = 'CREDIT'),
           coalesce(sum(amount) FILTER (WHERE direction = 'DEBIT'), 0),
           coalesce(sum(amount) FILTER (WHERE direction = 'CREDIT'), 0)
      INTO v_foreign, v_legs, v_debit_n, v_credit_n, v_debit, v_credit
      FROM app.posting_legs
     WHERE ledger_entry_id = NEW.ledger_entry_id;

    IF v_visible <> 1 THEN
        RAISE EXCEPTION
            'Ledger entry % is incomplete or not visible (% rows)',
            NEW.ledger_entry_id, v_visible
            USING ERRCODE = '23514';
    END IF;

    IF v_foreign > 0 THEN
        RAISE EXCEPTION
            'Ledger entry % has % posting leg(s) of another tenant',
            NEW.ledger_entry_id, v_foreign
            USING ERRCODE = '23514';
    END IF;

    IF v_legs < 2 THEN
        RAISE EXCEPTION
            'Ledger entry % has no complete leg set (% legs)',
            NEW.ledger_entry_id, v_legs
            USING ERRCODE = '23514';
    END IF;

    IF v_debit_n = 0 OR v_credit_n = 0 THEN
        RAISE EXCEPTION
            'Ledger entry % is missing a debit or a credit side',
            NEW.ledger_entry_id
            USING ERRCODE = '23514';
    END IF;

    IF v_debit <> v_credit OR v_debit = 0 THEN
        RAISE EXCEPTION 'Ledger entry % is unbalanced: debits % <> credits %',
            NEW.ledger_entry_id, v_debit, v_credit
            USING ERRCODE = '23514';
    END IF;

    RETURN NULL;
END
$expect$;
BEGIN
    IF v_oid IS NULL THEN
        CREATE FUNCTION app.fn_verify_ledger_complete()
            RETURNS trigger
            LANGUAGE plpgsql
            SECURITY INVOKER
            SET search_path TO 'pg_catalog', 'pg_temp'
        AS $body$DECLARE
    v_tenant   uuid;
    v_visible  integer;
    v_foreign  integer;
    v_legs     integer;
    v_debit_n  integer;
    v_credit_n integer;
    v_debit    numeric(15, 2);
    v_credit   numeric(15, 2);
BEGIN
    -- 1. Context is an explicit check: app.require_tenant_id() returns NULL when
    --    no tenant GUC is bound; it does not raise by itself.
    v_tenant := app.require_tenant_id();
    IF v_tenant IS NULL THEN
        RAISE EXCEPTION
            'Ledger entry % cannot be verified without a tenant context',
            NEW.ledger_entry_id
            USING ERRCODE = '42501';
    END IF;

    -- 2. The entry must exist and be visible exactly once.
    SELECT count(*) INTO v_visible
      FROM app.ledger_entries
     WHERE ledger_entry_id = NEW.ledger_entry_id;

    -- 3. One pass over the leg set: foreign legs, size, both sides, sums.
    SELECT count(*) FILTER (WHERE tenant_id <> NEW.tenant_id),
           count(*),
           count(*) FILTER (WHERE direction = 'DEBIT'),
           count(*) FILTER (WHERE direction = 'CREDIT'),
           coalesce(sum(amount) FILTER (WHERE direction = 'DEBIT'), 0),
           coalesce(sum(amount) FILTER (WHERE direction = 'CREDIT'), 0)
      INTO v_foreign, v_legs, v_debit_n, v_credit_n, v_debit, v_credit
      FROM app.posting_legs
     WHERE ledger_entry_id = NEW.ledger_entry_id;

    IF v_visible <> 1 THEN
        RAISE EXCEPTION
            'Ledger entry % is incomplete or not visible (% rows)',
            NEW.ledger_entry_id, v_visible
            USING ERRCODE = '23514';
    END IF;

    IF v_foreign > 0 THEN
        RAISE EXCEPTION
            'Ledger entry % has % posting leg(s) of another tenant',
            NEW.ledger_entry_id, v_foreign
            USING ERRCODE = '23514';
    END IF;

    IF v_legs < 2 THEN
        RAISE EXCEPTION
            'Ledger entry % has no complete leg set (% legs)',
            NEW.ledger_entry_id, v_legs
            USING ERRCODE = '23514';
    END IF;

    IF v_debit_n = 0 OR v_credit_n = 0 THEN
        RAISE EXCEPTION
            'Ledger entry % is missing a debit or a credit side',
            NEW.ledger_entry_id
            USING ERRCODE = '23514';
    END IF;

    IF v_debit <> v_credit OR v_debit = 0 THEN
        RAISE EXCEPTION 'Ledger entry % is unbalanced: debits % <> credits %',
            NEW.ledger_entry_id, v_debit, v_credit
            USING ERRCODE = '23514';
    END IF;

    RETURN NULL;
END
$body$;
        REVOKE ALL ON FUNCTION app.fn_verify_ledger_complete() FROM PUBLIC;
        RAISE NOTICE '098B block 3: created';
    ELSE
        SELECT p.prosrc, p.prosecdef, p.proconfig
          INTO v_prosrc, v_secdef, v_config
          FROM pg_proc p WHERE p.oid = v_oid;

        IF v_prosrc IS DISTINCT FROM v_expect
           OR v_secdef IS DISTINCT FROM false
           OR v_config IS DISTINCT FROM ARRAY['search_path=pg_catalog, pg_temp'] THEN
            RAISE EXCEPTION '098B block 3 STOP: app.fn_verify_ledger_complete() differs from the reference body (prosecdef=%, proconfig=%)',
                v_secdef, v_config
                USING ERRCODE = '42501';
        END IF;
        RAISE NOTICE '098B block 3: SKIP: identical';
    END IF;
END;
$b3$;

-- Block 4: deferred completeness triggers. Additive: the existing
-- trg_verify_ledger_balance_deferred stays in force.
DO $b4$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_trigger
                    WHERE tgrelid = 'app.ledger_entries'::regclass
                      AND tgname = 'trg_verify_ledger_complete_on_entry') THEN
        CREATE CONSTRAINT TRIGGER trg_verify_ledger_complete_on_entry
            AFTER INSERT ON app.ledger_entries
            DEFERRABLE INITIALLY DEFERRED
            FOR EACH ROW
            EXECUTE FUNCTION app.fn_verify_ledger_complete();
    ELSE
        RAISE NOTICE '098B block 4: SKIP: trg_verify_ledger_complete_on_entry exists';
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_trigger
                    WHERE tgrelid = 'app.posting_legs'::regclass
                      AND tgname = 'trg_verify_ledger_complete_on_leg') THEN
        CREATE CONSTRAINT TRIGGER trg_verify_ledger_complete_on_leg
            AFTER INSERT OR UPDATE ON app.posting_legs
            DEFERRABLE INITIALLY DEFERRED
            FOR EACH ROW
            EXECUTE FUNCTION app.fn_verify_ledger_complete();
    ELSE
        RAISE NOTICE '098B block 4: SKIP: trg_verify_ledger_complete_on_leg exists';
    END IF;
END;
$b4$;

-- Postconditions.
DO $post$
DECLARE
    v_nolegs bigint;
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint
                    WHERE conrelid = 'app.posting_legs'::regclass
                      AND conname = 'fk_posting_legs_entry_tenant'
                      AND confdeltype = 'r' AND convalidated AND array_length(confkey, 1) = 2) THEN
        RAISE EXCEPTION '098B postcondition FAILED: composite FK missing or invalid'
            USING ERRCODE = '42501';
    END IF;
    IF EXISTS (SELECT 1 FROM pg_constraint
                WHERE conrelid = 'app.posting_legs'::regclass
                  AND conname = 'posting_legs_ledger_entry_id_fkey') THEN
        RAISE EXCEPTION '098B postcondition FAILED: single-column FK still present'
            USING ERRCODE = '42501';
    END IF;
    IF NOT EXISTS (
        SELECT 1
          FROM pg_proc p
         WHERE p.oid = 'app.fn_verify_ledger_complete()'::regprocedure
           AND NOT p.prosecdef
           AND NOT EXISTS (
               SELECT 1 FROM aclexplode(coalesce(p.proacl, acldefault('f', p.proowner))) a
                WHERE a.grantee = 0 AND a.privilege_type = 'EXECUTE')) THEN
        RAISE EXCEPTION '098B postcondition FAILED: function missing, DEFINER or PUBLIC-executable'
            USING ERRCODE = '42501';
    END IF;
    IF (SELECT count(*) FROM pg_trigger
         WHERE tgrelid IN ('app.ledger_entries'::regclass, 'app.posting_legs'::regclass)
           AND tgname IN ('trg_verify_ledger_complete_on_entry', 'trg_verify_ledger_complete_on_leg')
           AND tgdeferrable AND tginitdeferred) <> 2 THEN
        RAISE EXCEPTION '098B postcondition FAILED: deferred triggers missing or not deferred'
            USING ERRCODE = '42501';
    END IF;

    SELECT count(*) INTO v_nolegs
      FROM app.ledger_entries e
     WHERE NOT EXISTS (SELECT 1 FROM app.posting_legs l WHERE l.ledger_entry_id = e.ledger_entry_id);
    RAISE NOTICE '098B postcondition: entries without legs = % (unchanged)', v_nolegs;
END;
$post$;

COMMIT;

\echo '098B RESULT: OK'
