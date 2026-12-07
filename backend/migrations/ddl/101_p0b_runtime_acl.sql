-- 101_p0b_runtime_acl.sql
--
-- P0B stage 2, step 5 of 5 (WI-2 matrix). Gate: 098B and 099 applied.
-- Spec: docs/architecture/target-database/P0B_RESTORATION_WORK_ORDER.md §15.4,
-- .mlai/CONVENTIONS.md "Runtime privileges (WI-2)".
--
-- Owns: every table/sequence/function privilege of the runtime role and of the
-- four definer roles, plus ALTER DEFAULT PRIVILEGES. This is the only file of the
-- chain allowed to GRANT (B7). accounting is out of scope (D-7).
--
-- Apply:
--   psql -v ON_ERROR_STOP=1 --single-transaction -d <db> \
--        -v runtime_role=<runtime>_rls -f 101_p0b_runtime_acl.sql

\set ON_ERROR_STOP on
\set VERBOSITY verbose

\if :{?runtime_role}
\else
\set runtime_role ''
\endif

\set status_definer :runtime_role '_tenant_status_definer'
\set membership_definer :runtime_role '_login_membership_definer'

BEGIN;

SELECT set_config('p0b.runtime_role', :'runtime_role', true),
       set_config('p0b.status_definer', :'status_definer', true),
       set_config('p0b.membership_definer', :'membership_definer', true);

-- Block 0: gate.
DO $pre$
BEGIN
    IF current_setting('p0b.runtime_role', true) = '' THEN
        RAISE EXCEPTION '101 preflight STOP: runtime_role is not set' USING ERRCODE = '42501';
    END IF;
    IF to_regprocedure('app.fn_verify_ledger_complete()') IS NULL
       OR NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = current_setting('p0b.status_definer')) THEN
        RAISE EXCEPTION '101 preflight STOP: 098B/099 are not applied' USING ERRCODE = '42P01';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE policyname = 'login_membership_read') THEN
        RAISE EXCEPTION '101 preflight STOP: 100 is not applied' USING ERRCODE = '42P01';
    END IF;
END;
$pre$;

-- Block 1: schema USAGE (no CREATE).
DO $b1$
DECLARE
    v_rt text := current_setting('p0b.runtime_role');
    s text;
BEGIN
    FOREACH s IN ARRAY ARRAY['public', 'app', 'audit', 'outbox', 'analytics'] LOOP
        IF EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = s) THEN
            EXECUTE format('GRANT USAGE ON SCHEMA %I TO %I', s, v_rt);
        END IF;
    END LOOP;
END;
$b1$;

-- Block 2: table privileges, matrix from CONVENTIONS. Anything not listed as a
-- narrow exception gets SELECT, INSERT, UPDATE, DELETE.
DO $b2$
DECLARE
    v_rt text := current_setting('p0b.runtime_role');
    r record;
    v_privs text;
BEGIN
    FOR r IN
        SELECT n.nspname AS sch, c.relname AS rel
          FROM pg_class c
          JOIN pg_namespace n ON n.oid = c.relnamespace
         WHERE c.relkind IN ('r', 'p')
           AND n.nspname IN ('public', 'app', 'audit', 'outbox', 'analytics')
           AND c.relname NOT LIKE 'pg_%'
    LOOP
        IF r.sch = 'public' AND r.rel = 'tenants' THEN
            v_privs := 'SELECT';
        ELSIF r.sch = 'public' AND r.rel IN ('system_settings', 'tenant_configurations') THEN
            v_privs := 'SELECT, INSERT, UPDATE';
        ELSIF r.rel = 'knowledge_revisions' AND r.sch IN ('public', 'app') THEN
            -- Append-only revisions (096 + WI-2 matrix): read and insert only.
            v_privs := 'SELECT, INSERT';
        ELSE
            v_privs := 'SELECT, INSERT, UPDATE, DELETE';
        END IF;

        EXECUTE format('GRANT %s ON TABLE %I.%I TO %I', v_privs, r.sch, r.rel, v_rt);
        -- Extras are revoked unconditionally, even where they were never granted,
        -- and so is everything outside the row's matrix (an upgraded database may
        -- still carry a broader grant from an earlier run).
        IF position('UPDATE' IN v_privs) = 0 THEN
            EXECUTE format('REVOKE UPDATE ON TABLE %I.%I FROM %I', r.sch, r.rel, v_rt);
        END IF;
        IF position('DELETE' IN v_privs) = 0 THEN
            EXECUTE format('REVOKE DELETE ON TABLE %I.%I FROM %I', r.sch, r.rel, v_rt);
        END IF;
        IF position('INSERT' IN v_privs) = 0 THEN
            EXECUTE format('REVOKE INSERT ON TABLE %I.%I FROM %I', r.sch, r.rel, v_rt);
        END IF;
        EXECUTE format('REVOKE TRUNCATE, REFERENCES, TRIGGER ON TABLE %I.%I FROM %I', r.sch, r.rel, v_rt);
    END LOOP;

    -- Explicit negative assertions of the matrix.
    IF has_table_privilege(v_rt, 'public.tenants', 'INSERT')
       OR has_table_privilege(v_rt, 'public.tenants', 'UPDATE')
       OR has_table_privilege(v_rt, 'public.tenants', 'DELETE')
       OR has_table_privilege(v_rt, 'public.knowledge_revisions', 'UPDATE')
       OR has_table_privilege(v_rt, 'public.knowledge_revisions', 'DELETE')
       OR has_table_privilege(v_rt, 'public.knowledge_revisions', 'TRUNCATE')
       OR has_table_privilege(v_rt, 'app.knowledge_revisions', 'UPDATE')
       OR has_table_privilege(v_rt, 'app.knowledge_revisions', 'DELETE') THEN
        RAISE EXCEPTION '101 block 2 FAILED: narrow-table matrix violated' USING ERRCODE = '42501';
    END IF;
END;
$b2$;

-- Block 3: sequences.
DO $b3$
DECLARE
    v_rt text := current_setting('p0b.runtime_role');
    r record;
BEGIN
    FOR r IN
        SELECT n.nspname AS sch, c.relname AS rel
          FROM pg_class c
          JOIN pg_namespace n ON n.oid = c.relnamespace
         WHERE c.relkind = 'S'
           AND n.nspname IN ('public', 'app', 'audit', 'outbox', 'analytics')
    LOOP
        EXECUTE format('GRANT USAGE, SELECT ON SEQUENCE %I.%I TO %I', r.sch, r.rel, v_rt);
    END LOOP;
END;
$b3$;

-- Block 4: functions and the pre-auth EXECUTE grant.
DO $b4$
DECLARE
    v_rt text := current_setting('p0b.runtime_role');
    r record;
BEGIN
    FOR r IN
        SELECT p.oid::regprocedure::text AS fn
          FROM pg_proc p
          JOIN pg_namespace n ON n.oid = p.pronamespace
         WHERE n.nspname IN ('public', 'app', 'audit', 'outbox', 'analytics')
           AND p.prokind = 'f'
    LOOP
        EXECUTE format('GRANT EXECUTE ON FUNCTION %s TO %I', r.fn, v_rt);
    END LOOP;

    -- The two pre-auth functions are the only ones whose PUBLIC EXECUTE is
    -- revoked; runtime gets them explicitly.
    EXECUTE format('GRANT EXECUTE ON FUNCTION app.login_tenant_status(uuid) TO %I', v_rt);
    EXECUTE format('GRANT EXECUTE ON FUNCTION app.login_membership(uuid) TO %I', v_rt);
END;
$b4$;

-- Block 5: definer-role rights (nothing else, ever). Schema USAGE is scoped to
-- where each role's function actually lives: the pre-auth functions live in
-- `app`, so tenant_status_definer needs USAGE on both public and app (the
-- caller must resolve app.login_tenant_status by name).
DO $b5$
DECLARE
    v_rt     text := current_setting('p0b.runtime_role');
    v_status text := current_setting('p0b.status_definer');
    v_member text := current_setting('p0b.membership_definer');
BEGIN
    EXECUTE format('GRANT USAGE ON SCHEMA public TO %I', v_status);
    EXECUTE format('GRANT USAGE ON SCHEMA app TO %I', v_status);
    EXECUTE format('GRANT USAGE ON SCHEMA app TO %I', v_member);
    EXECUTE format('GRANT USAGE ON SCHEMA public TO %I', v_member);
    EXECUTE format('GRANT SELECT ON TABLE public.tenants TO %I', v_status);
    EXECUTE format('GRANT SELECT ON TABLE public.organization_members TO %I', v_member);
    EXECUTE format('GRANT SELECT ON TABLE app.organizations TO %I', v_member);

    -- No function grants for the definer roles beyond their own pre-auth
    -- function (owner decision, condition 5): REVOKE strips even the owner's
    -- implicit EXECUTE, so the only grant re-issued is the approved one.
    EXECUTE format('REVOKE ALL ON ALL FUNCTIONS IN SCHEMA app FROM %I', v_status);
    EXECUTE format('REVOKE ALL ON ALL FUNCTIONS IN SCHEMA public FROM %I', v_status);
    EXECUTE format('REVOKE ALL ON ALL FUNCTIONS IN SCHEMA app FROM %I', v_member);
    EXECUTE format('REVOKE ALL ON ALL FUNCTIONS IN SCHEMA public FROM %I', v_member);
    EXECUTE format('GRANT EXECUTE ON FUNCTION app.login_tenant_status(uuid) TO %I', v_status);
    EXECUTE format('GRANT EXECUTE ON FUNCTION app.login_membership(uuid) TO %I', v_member);

    -- Their whole table footprint: the list above, no more.
    IF (SELECT count(*) FROM pg_class c, aclexplode(c.relacl) a
         WHERE a.grantee = v_status::regrole) <> 1
       OR (SELECT count(*) FROM pg_class c, aclexplode(c.relacl) a
            WHERE a.grantee = v_member::regrole) <> 2 THEN
        RAISE EXCEPTION '101 block 5 FAILED: definer-role table rights are broader than the matrix'
            USING ERRCODE = '42501';
    END IF;

    -- Their whole function footprint: exactly one explicit EXECUTE grant, on the
    -- approved pre-auth function, and nothing else.
    IF (SELECT count(*) FROM pg_proc p, aclexplode(p.proacl) a
         WHERE a.grantee = v_status::regrole) <> 1
       OR (SELECT count(*) FROM pg_proc p, aclexplode(p.proacl) a
            WHERE a.grantee = v_member::regrole) <> 1
       OR NOT has_function_privilege(v_status, 'app.login_tenant_status(uuid)', 'EXECUTE')
       OR NOT has_function_privilege(v_member, 'app.login_membership(uuid)', 'EXECUTE')
       OR has_function_privilege(v_status, 'app.login_membership(uuid)', 'EXECUTE')
       OR has_function_privilege(v_member, 'app.login_tenant_status(uuid)', 'EXECUTE') THEN
        RAISE EXCEPTION '101 block 5 FAILED: a definer role holds a function grant beyond its pre-auth function'
            USING ERRCODE = '42501';
    END IF;

    -- Condition 4 of the owner decision: the runtime role can never act as the
    -- membership definer (no membership, hence no SET ROLE), and no definer role
    -- is a member of anything.
    IF pg_has_role(v_rt, v_member, 'MEMBER')
       OR pg_has_role(v_rt, v_status, 'MEMBER') THEN
        RAISE EXCEPTION '101 block 5 FAILED: runtime role is a member of a definer role'
            USING ERRCODE = '42501';
    END IF;
    IF EXISTS (SELECT 1 FROM pg_auth_members m
                WHERE pg_get_userbyid(m.member) IN (v_status, v_member)
                   OR pg_get_userbyid(m.roleid) IN (v_status, v_member)) THEN
        RAISE EXCEPTION '101 block 5 FAILED: a definer role is a member of another role'
            USING ERRCODE = '42501';
    END IF;
END;
$b5$;

COMMIT;

\echo '101 RESULT: OK'
