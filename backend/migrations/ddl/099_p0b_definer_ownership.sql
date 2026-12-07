-- 099_p0b_definer_ownership.sql
--
-- P0B stage 2, step 3 of 5. Gate: 098B must be applied (§15.2 block 0).
-- Spec: docs/architecture/target-database/P0B_RESTORATION_WORK_ORDER.md §15.2, §10.3, §10.7.
--
-- Owns: four NOLOGIN definer roles, ownership of the context and trigger-guard
-- functions, the two pre-auth functions and their PUBLIC EXECUTE revocation.
-- No table GRANT (101), no policy (100), no accounting object.
--
-- Role model (Owner decision): BYPASSRLS only on <runtime>_tenant_status_definer.
-- <runtime>_login_membership_definer is NOBYPASSRLS; its row access comes from
-- the two per-role SELECT policies created in 100 (§15.3 block 1a).
--
-- Apply:
--   psql -v ON_ERROR_STOP=1 --single-transaction -d <db> \
--        -v runtime_role=<runtime>_rls -f 099_p0b_definer_ownership.sql

\set ON_ERROR_STOP on
\set VERBOSITY verbose

\if :{?runtime_role}
\else
\set runtime_role ''
\endif

\set status_definer :runtime_role '_tenant_status_definer'
\set membership_definer :runtime_role '_login_membership_definer'
\set session_ctx_definer :runtime_role '_session_context_definer'
\set trigger_guard_definer :runtime_role '_trigger_guard_definer'

BEGIN;

SELECT set_config('p0b.runtime_role', :'runtime_role', true),
       set_config('p0b.status_definer', :'status_definer', true),
       set_config('p0b.membership_definer', :'membership_definer', true),
       set_config('p0b.session_ctx_definer', :'session_ctx_definer', true),
       set_config('p0b.trigger_guard_definer', :'trigger_guard_definer', true);

-- Block 0: gate on 098B and on the runtime role.
DO $pre$
DECLARE
    v_missing text := '';
    v_runtime text := coalesce(current_setting('p0b.runtime_role', true), '');
BEGIN
    IF v_runtime = '' THEN
        RAISE EXCEPTION '099 preflight STOP: runtime_role is not set' USING ERRCODE = '42501';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = v_runtime) THEN
        RAISE EXCEPTION '099 preflight STOP: runtime role % does not exist', v_runtime
            USING ERRCODE = '42704';
    END IF;

    IF to_regprocedure('app.fn_verify_ledger_complete()') IS NULL THEN
        v_missing := v_missing || ' app.fn_verify_ledger_complete()';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint
                    WHERE conrelid = 'app.posting_legs'::regclass
                      AND conname = 'fk_posting_legs_entry_tenant') THEN
        v_missing := v_missing || ' fk_posting_legs_entry_tenant';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint
                    WHERE conrelid = 'app.ledger_entries'::regclass
                      AND conname = 'uq_ledger_entries_id_tenant') THEN
        v_missing := v_missing || ' uq_ledger_entries_id_tenant';
    END IF;
    IF (SELECT count(*) FROM pg_trigger
         WHERE tgrelid IN ('app.ledger_entries'::regclass, 'app.posting_legs'::regclass)
           AND tgname IN ('trg_verify_ledger_complete_on_entry', 'trg_verify_ledger_complete_on_leg')) <> 2 THEN
        v_missing := v_missing || ' trg_verify_ledger_complete_*';
    END IF;

    IF v_missing <> '' THEN
        RAISE EXCEPTION '099 preflight STOP: 098B is not applied (missing%)', v_missing
            USING ERRCODE = '42P01';
    END IF;
END;
$pre$;

-- Block 1: four definer roles. Idempotent; an existing role with a different
-- attribute set is a STOP, never a silent ALTER.
DO $roles$
DECLARE
    v_roles text[][] := ARRAY[
        [current_setting('p0b.status_definer'),         'bypass'],
        [current_setting('p0b.membership_definer'),     'nobypass'],
        [current_setting('p0b.session_ctx_definer'),    'nobypass'],
        [current_setting('p0b.trigger_guard_definer'),  'nobypass']
    ];
    r record;
    i integer;
    v_want_bypass boolean;
BEGIN
    FOR i IN 1 .. array_length(v_roles, 1) LOOP
        v_want_bypass := v_roles[i][2] = 'bypass';

        SELECT rolname, rolcanlogin, rolinherit, rolsuper, rolcreaterole,
               rolcreatedb, rolreplication, rolbypassrls
          INTO r
          FROM pg_roles WHERE rolname = v_roles[i][1];

        IF NOT FOUND THEN
            EXECUTE format(
                'CREATE ROLE %I NOLOGIN NOINHERIT NOSUPERUSER NOCREATEROLE NOCREATEDB NOREPLICATION %s CONNECTION LIMIT 0',
                v_roles[i][1], CASE WHEN v_want_bypass THEN 'BYPASSRLS' ELSE 'NOBYPASSRLS' END);
            RAISE NOTICE '099 block 1: created role %', v_roles[i][1];
        ELSE
            IF r.rolcanlogin OR r.rolinherit OR r.rolsuper OR r.rolcreaterole
               OR r.rolcreatedb OR r.rolreplication OR r.rolbypassrls IS DISTINCT FROM v_want_bypass THEN
                RAISE EXCEPTION '099 block 1 STOP: role % has unexpected attributes (login=%, inherit=%, super=%, createrole=%, createdb=%, repl=%, bypassrls=%)',
                    r.rolname, r.rolcanlogin, r.rolinherit, r.rolsuper, r.rolcreaterole,
                    r.rolcreatedb, r.rolreplication, r.rolbypassrls
                    USING ERRCODE = '42501';
            END IF;
            RAISE NOTICE '099 block 1: SKIP: role % exists', v_roles[i][1];
        END IF;
    END LOOP;

    -- No membership in either direction, ever.
    IF EXISTS (
        SELECT 1 FROM pg_auth_members m
         WHERE pg_get_userbyid(m.member) IN (
                   current_setting('p0b.status_definer'),
                   current_setting('p0b.membership_definer'),
                   current_setting('p0b.session_ctx_definer'),
                   current_setting('p0b.trigger_guard_definer'))
            OR pg_get_userbyid(m.roleid) IN (
                   current_setting('p0b.status_definer'),
                   current_setting('p0b.membership_definer'),
                   current_setting('p0b.session_ctx_definer'),
                   current_setting('p0b.trigger_guard_definer'))) THEN
        RAISE EXCEPTION '099 block 1 STOP: a definer role is a member of another role'
            USING ERRCODE = '42501';
    END IF;
END;
$roles$;

-- Block 2: ownership of canonical functions 1-6, 8 (function 7 stays with 098B's
-- creator, which is not runtime). Missing optional functions are skipped.
DO $owners$
DECLARE
    v_fn   text;
    v_ctx  text := current_setting('p0b.session_ctx_definer');
    v_grd  text := current_setting('p0b.trigger_guard_definer');
BEGIN
    FOREACH v_fn IN ARRAY ARRAY[
        'app.require_tenant_id()',
        'app.try_tenant_id()',
        'app.current_tenant_id()',
        'app.set_tenant_context(uuid)'
    ] LOOP
        IF to_regprocedure(v_fn) IS NOT NULL THEN
            EXECUTE format('ALTER FUNCTION %s OWNER TO %I', v_fn, v_ctx);
        END IF;
    END LOOP;

    FOREACH v_fn IN ARRAY ARRAY[
        'app.fn_prevent_ledger_mutation()',
        'app.fn_verify_ledger_balance()'
    ] LOOP
        IF to_regprocedure(v_fn) IS NOT NULL THEN
            EXECUTE format('ALTER FUNCTION %s OWNER TO %I', v_fn, v_grd);
        END IF;
    END LOOP;
END;
$owners$;

-- Block 3: pre-auth functions. Created here (B6: creation and PUBLIC revocation
-- live in one transaction), owned by their definer roles.
DO $preauth$
DECLARE
    v_status text := current_setting('p0b.status_definer');
    v_member text := current_setting('p0b.membership_definer');
    -- Contract bodies (D-2 / §15.2), comments and formatting excluded: the
    -- comparison drops line comments and collapses whitespace on both sides.
    v_body_status CONSTANT text :=
        'SELECT t.status::text FROM public.tenants t WHERE t.tenant_id = p_tenant_id';
    v_body_member CONSTANT text :=
        'SELECT o.tenant_id, m.organization_id, m.role_code::text '
        'FROM public.organization_members m JOIN app.organizations o '
        'ON o.organization_id = m.organization_id WHERE m.user_id = p_user_id '
        'AND (app.current_user_id() IS NULL OR app.current_user_id() = p_user_id) '
        'AND m.status = ''active'' AND m.revoked_at IS NULL AND m.archived_at IS NULL '
        'AND o.deleted_at IS NULL';
BEGIN
    -- B10: three branches — absent => create; present and matching the contract
    -- => SKIP; present with any other definition => STOP with the diff. An
    -- existing function is never replaced automatically.
    IF to_regprocedure('app.login_tenant_status(uuid)') IS NULL THEN
        EXECUTE format($ddl$
            CREATE FUNCTION app.login_tenant_status(p_tenant_id uuid)
                RETURNS text
                LANGUAGE sql
                STABLE
                SECURITY DEFINER
                SET search_path TO 'pg_catalog', 'pg_temp'
            AS $q$
                SELECT t.status::text
                  FROM public.tenants t
                 WHERE t.tenant_id = p_tenant_id
            $q$$ddl$);
        EXECUTE format('ALTER FUNCTION app.login_tenant_status(uuid) OWNER TO %I', v_status);
        RAISE NOTICE '099 block 3: created app.login_tenant_status(uuid)';
    ELSIF (SELECT pg_get_function_result(p.oid) = 'text'
                  AND p.prosecdef
                  AND btrim(regexp_replace(
                          regexp_replace(p.prosrc, '--[^\n]*', '', 'g'),
                          '\s+', ' ', 'g')) = v_body_status
             FROM pg_proc p WHERE p.oid = 'app.login_tenant_status(uuid)'::regprocedure) THEN
        RAISE NOTICE '099 block 3: SKIP: app.login_tenant_status(uuid) matches the contract';
    ELSE
        RAISE EXCEPTION '099 block 3 STOP: app.login_tenant_status(uuid) exists with a different definition:%',
            E'\n' || (SELECT pg_get_functiondef('app.login_tenant_status(uuid)'::regprocedure))
            USING ERRCODE = '42723';
    END IF;

    IF to_regprocedure('app.login_membership(uuid)') IS NULL THEN
        EXECUTE format($ddl$
            CREATE FUNCTION app.login_membership(p_user_id uuid)
                RETURNS TABLE (tenant_id uuid, organization_id uuid, role_code text)
                LANGUAGE sql
                STABLE
                SECURITY DEFINER
                SET search_path TO 'pg_catalog', 'pg_temp'
            AS $q$
                SELECT o.tenant_id,
                       m.organization_id,
                       m.role_code::text
                  FROM public.organization_members m
                  JOIN app.organizations o ON o.organization_id = m.organization_id
                 WHERE m.user_id = p_user_id
                   -- Post-auth callers are bound to the session identity: a
                   -- caller that substitutes another user's id gets no rows. The
                   -- pre-auth login path has no session user yet (the id comes
                   -- from the email+password lookup inside the same statement).
                   AND (app.current_user_id() IS NULL
                        OR app.current_user_id() = p_user_id)
                   AND m.status = 'active'
                   AND m.revoked_at IS NULL
                   AND m.archived_at IS NULL
                   AND o.deleted_at IS NULL
            $q$$ddl$);
        EXECUTE format('ALTER FUNCTION app.login_membership(uuid) OWNER TO %I', v_member);
        RAISE NOTICE '099 block 3: created app.login_membership(uuid)';
    ELSIF (SELECT btrim(regexp_replace(
                          regexp_replace(p.prosrc, '--[^\n]*', '', 'g'),
                          '\s+', ' ', 'g')) = v_body_member
                  AND p.prosecdef
             FROM pg_proc p WHERE p.oid = 'app.login_membership(uuid)'::regprocedure) THEN
        RAISE NOTICE '099 block 3: SKIP: app.login_membership(uuid) matches the contract';
    ELSE
        RAISE EXCEPTION '099 block 3 STOP: app.login_membership(uuid) exists with a different definition:%',
            E'\n' || (SELECT pg_get_functiondef('app.login_membership(uuid)'::regprocedure))
            USING ERRCODE = '42723';
    END IF;

    IF (SELECT pg_get_userbyid(proowner) FROM pg_proc
         WHERE oid = 'app.login_tenant_status(uuid)'::regprocedure) <> v_status THEN
        RAISE EXCEPTION '099 block 3 STOP: app.login_tenant_status owner is not %', v_status
            USING ERRCODE = '42501';
    END IF;
    IF (SELECT pg_get_userbyid(proowner) FROM pg_proc
         WHERE oid = 'app.login_membership(uuid)'::regprocedure) <> v_member THEN
        RAISE EXCEPTION '099 block 3 STOP: app.login_membership owner is not %', v_member
            USING ERRCODE = '42501';
    END IF;
END;
$preauth$;

-- Block 4: the only REVOKEs of this step (B7): own pre-auth functions only.
DO $revoke$
BEGIN
    EXECUTE 'REVOKE ALL ON FUNCTION app.login_tenant_status(uuid) FROM PUBLIC';
    EXECUTE 'REVOKE ALL ON FUNCTION app.login_membership(uuid) FROM PUBLIC';
END;
$revoke$;

-- Postconditions.
DO $post$
DECLARE
    v_roles text[] := ARRAY[
        current_setting('p0b.status_definer'),
        current_setting('p0b.membership_definer'),
        current_setting('p0b.session_ctx_definer'),
        current_setting('p0b.trigger_guard_definer')];
    v_role text;
    v_bypass boolean;
BEGIN
    FOREACH v_role IN ARRAY v_roles LOOP
        SELECT rolbypassrls INTO v_bypass FROM pg_roles WHERE rolname = v_role;
        IF v_role = current_setting('p0b.status_definer') THEN
            IF NOT v_bypass THEN
                RAISE EXCEPTION '099 postcondition FAILED: % must be BYPASSRLS', v_role
                    USING ERRCODE = '42501';
            END IF;
        ELSIF v_bypass THEN
            RAISE EXCEPTION '099 postcondition FAILED: % must be NOBYPASSRLS', v_role
                USING ERRCODE = '42501';
        END IF;
    END LOOP;

    -- No PUBLIC EXECUTE on either pre-auth function.
    IF EXISTS (
        SELECT 1 FROM pg_proc p, aclexplode(coalesce(p.proacl, acldefault('f', p.proowner))) a
         WHERE p.oid IN ('app.login_tenant_status(uuid)'::regprocedure,
                         'app.login_membership(uuid)'::regprocedure)
           AND a.grantee = 0 AND a.privilege_type = 'EXECUTE') THEN
        RAISE EXCEPTION '099 postcondition FAILED: pre-auth function is PUBLIC-executable'
            USING ERRCODE = '42501';
    END IF;

    -- Neither function is owned by the runtime role.
    IF EXISTS (
        SELECT 1 FROM pg_proc p
         WHERE p.oid IN ('app.login_tenant_status(uuid)'::regprocedure,
                         'app.login_membership(uuid)'::regprocedure,
                         'app.fn_verify_ledger_complete()'::regprocedure)
           AND pg_get_userbyid(p.proowner) = current_setting('p0b.runtime_role')) THEN
        RAISE EXCEPTION '099 postcondition FAILED: runtime owns a definer function'
            USING ERRCODE = '42501';
    END IF;
END;
$post$;

COMMIT;

\echo '099 RESULT: OK'
