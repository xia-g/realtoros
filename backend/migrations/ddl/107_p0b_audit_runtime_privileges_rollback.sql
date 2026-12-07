-- 107_p0b_audit_runtime_privileges_rollback.sql
--
-- Manual rollback of 107. Not part of the deploy chain and never run
-- automatically.
--
-- Rolling back re-opens the hole 107 closed: with FORCE RLS and no UPDATE
-- policy an UPDATE will again "succeed" with zero rows instead of failing with
-- 42501, and the tamper trigger will not fire. Run it only with an explicit
-- Owner decision and record the reason in the deploy log.
--
--   psql "$DATABASE_ADMIN_URL" -v ON_ERROR_STOP=1 --single-transaction \
--        -v runtime_role="<runtime>_rls" \
--        -f backend/migrations/ddl/107_p0b_audit_runtime_privileges_rollback.sql

\if :{?runtime_role}
\else
\set runtime_role ''
\endif

SELECT set_config('p0b.runtime_role', :'runtime_role', true);

DO $rollback$
DECLARE
    v_role     text := current_setting('p0b.runtime_role', true);
    v_parent   regclass := to_regclass('audit.audit_records');
    v_rel      regclass;
BEGIN
    IF v_role IS NULL OR v_role = '' THEN
        RAISE EXCEPTION '107 rollback STOP: runtime_role is not set';
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = v_role) THEN
        RAISE EXCEPTION '107 rollback STOP: role % does not exist', v_role;
    END IF;

    IF v_parent IS NULL THEN
        RAISE EXCEPTION '107 rollback STOP: audit.audit_records is absent';
    END IF;

    FOR v_rel IN
        SELECT c.oid::regclass
        FROM pg_class c
        WHERE c.oid = v_parent
        UNION
        SELECT i.inhrelid::regclass
        FROM pg_inherits i
        WHERE i.inhparent = v_parent
        ORDER BY 1
    LOOP
        EXECUTE format('GRANT UPDATE, DELETE ON TABLE %s TO %I', v_rel, v_role);
    END LOOP;

    EXECUTE format(
        'ALTER DEFAULT PRIVILEGES IN SCHEMA audit '
        'GRANT UPDATE, DELETE ON TABLES TO %I',
        v_role
    );

    RAISE NOTICE '107 rollback: UPDATE/DELETE restored for %', v_role;
END
$rollback$;
