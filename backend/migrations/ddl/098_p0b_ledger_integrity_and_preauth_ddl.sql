-- 098_p0b_ledger_integrity_and_preauth_ddl.sql
--
-- P0B stage 2, step 1 of 5. Chain: 098 -> 098B -> 099 -> 100 -> 101.
-- Spec: docs/architecture/target-database/P0B_RESTORATION_WORK_ORDER.md §15.1.
--
-- Owns: the fail-closed body of app.fn_verify_ledger_balance() (D-5.1a,
-- SECURITY INVOKER) and nothing else. No GRANT, no REVOKE, no role creation,
-- no accounting object, no data change.
--
-- Apply:
--   psql -v ON_ERROR_STOP=1 --single-transaction -d <db> \
--        -v runtime_role=<runtime>_rls -f 098_p0b_ledger_integrity_and_preauth_ddl.sql

\set ON_ERROR_STOP on
\set VERBOSITY verbose

BEGIN;

-- Block 0: preflight. Everything the body depends on must already exist and be
-- the canonical shape; otherwise STOP before any DDL.
DO $preflight$
DECLARE
    v_missing text := '';
    v_secdef  boolean;
BEGIN
    IF to_regprocedure('app.require_tenant_id()') IS NULL THEN
        v_missing := v_missing || ' app.require_tenant_id()';
    END IF;
    IF to_regprocedure('app.try_tenant_id()') IS NULL THEN
        v_missing := v_missing || ' app.try_tenant_id()';
    END IF;
    IF to_regprocedure('app.fn_verify_ledger_balance()') IS NULL THEN
        v_missing := v_missing || ' app.fn_verify_ledger_balance()';
    END IF;
    IF to_regclass('app.ledger_entries') IS NULL THEN
        v_missing := v_missing || ' app.ledger_entries';
    END IF;
    IF to_regclass('app.posting_legs') IS NULL THEN
        v_missing := v_missing || ' app.posting_legs';
    END IF;

    IF v_missing <> '' THEN
        RAISE EXCEPTION '098 preflight STOP: missing%', v_missing
            USING ERRCODE = '42P01';
    END IF;

    -- The balance trigger must exist and point at the body we are replacing.
    IF NOT EXISTS (
        SELECT 1
          FROM pg_trigger t
         WHERE t.tgrelid = 'app.posting_legs'::regclass
           AND t.tgname = 'trg_verify_ledger_balance_deferred'
           AND t.tgfoid = 'app.fn_verify_ledger_balance()'::regprocedure
    ) THEN
        RAISE EXCEPTION
            '098 preflight STOP: trg_verify_ledger_balance_deferred is missing or does not use app.fn_verify_ledger_balance()'
            USING ERRCODE = '42P01';
    END IF;

    -- Idempotency contract: already INVOKER with the target body -> SKIP.
    -- We never guess: anything else is replaced by this migration by design
    -- (the body is the object of this step), but the previous owner is kept.
    SELECT p.prosecdef INTO v_secdef
      FROM pg_proc p
     WHERE p.oid = 'app.fn_verify_ledger_balance()'::regprocedure;

    IF v_secdef IS FALSE THEN
        RAISE NOTICE '098 block 1: body already SECURITY INVOKER; re-stating the canonical body';
    END IF;
END;
$preflight$;

-- Block 1: fail-closed body (D-5.1a). Four states, fixed order: context,
-- visibility, foreign-leg tripwire, balance. SECURITY INVOKER so that RLS of the
-- calling transaction applies and an empty or partial row set can never prove
-- balance. Owner stays as it was (ALTER OWNER is 099's job and is forbidden here).
CREATE OR REPLACE FUNCTION app.fn_verify_ledger_balance()
    RETURNS trigger
    LANGUAGE plpgsql
    SECURITY INVOKER
    SET search_path TO 'pg_catalog', 'pg_temp'
AS $fn$
DECLARE
    v_tenant  uuid;
    v_visible integer;
    v_foreign integer;
    v_debit   numeric(15, 2);
    v_credit  numeric(15, 2);
BEGIN
    -- 1. Context is an explicit check: app.require_tenant_id() returns NULL when
    --    no tenant GUC is bound, it does not raise by itself.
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

    IF v_visible <> 1 THEN
        RAISE EXCEPTION
            'Ledger entry % is incomplete or not visible (% rows)',
            NEW.ledger_entry_id, v_visible
            USING ERRCODE = '23514';
    END IF;

    -- 3. Tripwire: no leg of another tenant may sit on this entry (A26d).
    SELECT count(*) FILTER (WHERE tenant_id <> NEW.tenant_id) INTO v_foreign
      FROM app.posting_legs
     WHERE ledger_entry_id = NEW.ledger_entry_id;

    IF v_foreign <> 0 THEN
        RAISE EXCEPTION
            'Ledger entry % has % posting leg(s) of another tenant',
            NEW.ledger_entry_id, v_foreign
            USING ERRCODE = '23514';
    END IF;

    -- 4. Balance, only after 1-3. Message INV-038 is preserved.
    SELECT COALESCE(SUM(CASE WHEN direction = 'DEBIT'  THEN amount ELSE 0 END), 0),
           COALESCE(SUM(CASE WHEN direction = 'CREDIT' THEN amount ELSE 0 END), 0)
      INTO v_debit, v_credit
      FROM app.posting_legs
     WHERE ledger_entry_id = NEW.ledger_entry_id;

    IF v_debit <> v_credit THEN
        RAISE EXCEPTION 'Ledger entry % is unbalanced: debits % <> credits %',
            NEW.ledger_entry_id, v_debit, v_credit
            USING ERRCODE = '23514';
    END IF;

    RETURN NULL;
END
$fn$;

-- Block 2: postconditions.
DO $post$
DECLARE
    v_secdef  boolean;
    v_proconfig text[];
BEGIN
    SELECT p.prosecdef, p.proconfig INTO v_secdef, v_proconfig
      FROM pg_proc p
     WHERE p.oid = 'app.fn_verify_ledger_balance()'::regprocedure;

    IF v_secdef IS TRUE THEN
        RAISE EXCEPTION '098 postcondition FAILED: fn_verify_ledger_balance is still SECURITY DEFINER'
            USING ERRCODE = '42501';
    END IF;
    IF v_proconfig IS DISTINCT FROM ARRAY['search_path=pg_catalog, pg_temp'] THEN
        RAISE EXCEPTION '098 postcondition FAILED: unexpected proconfig %', v_proconfig
            USING ERRCODE = '42501';
    END IF;
END;
$post$;

COMMIT;

\echo '098 RESULT: OK'
