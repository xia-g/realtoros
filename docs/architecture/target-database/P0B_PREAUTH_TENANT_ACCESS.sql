-- P0-b — pre-auth tenant access: narrow definer function + RLS on the two
-- identity tables touched before/around authentication.
--
-- STATUS: APPROVED (DEV ONLY, 2026-12-02). The Owner approved the design pack
-- with one mandatory amendment: tenants_self_select uses app.try_tenant_id() so
-- an unbound session reads zero rows instead of raising. Dev database only.
--
-- Apply with a privileged (admin) connection and three psql variables:
--   psql "$DATABASE_ADMIN_URL" \
--        -v runtime_role=<runtime>_rls \
--        -v definer_role=<runtime>_tenant_status_definer \
--        -v admin_role=<admin> \
--        -f P0B_PREAUTH_TENANT_ACCESS.sql
--
-- Preconditions (checked by the operator, not by this script):
--   1. :admin_role is a superuser or a member of :definer_role.
--   2. :runtime_role is NOSUPERUSER NOBYPASSRLS (startup guard already refuses otherwise).
--   3. The application has been deployed with auth.py calling
--      app.login_tenant_status() after the password check (step P0B-3).

\set ON_ERROR_STOP on

BEGIN;

-- ---------------------------------------------------------------------------
-- 1. Technical definer role. Narrow on purpose: no login, no inheritance,
--    no DDL rights, BYPASSRLS only so the SECURITY DEFINER function can read
--    public.tenants under FORCE ROW LEVEL SECURITY.
-- ---------------------------------------------------------------------------
-- psql does not substitute :'var' inside a dollar-quoted body, so the
-- create-if-missing step is generated as SQL text and run with \gexec.
SELECT format(
           'CREATE ROLE %I NOLOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE '
           'NOREPLICATION CONNECTION LIMIT 0', :'definer_role')
 WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'definer_role')
\gexec

ALTER ROLE :"definer_role" NOLOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE
    NOREPLICATION BYPASSRLS CONNECTION LIMIT 0;

-- Exactly one table, read-only. Nothing else in the database is reachable.
REVOKE ALL ON SCHEMA public FROM :"definer_role";
GRANT  USAGE ON SCHEMA public TO :"definer_role";
REVOKE ALL ON public.tenants FROM :"definer_role";
GRANT  SELECT ON public.tenants TO :"definer_role";
REVOKE ALL ON public.tenant_configurations FROM :"definer_role";

-- ---------------------------------------------------------------------------
-- 2. Login-path function: status of one tenant, nothing else.
--    Fully qualified table, pinned search_path, STABLE, returns NULL when the
--    tenant does not exist. Callers must treat NULL and any status other than
--    'ACTIVE' identically.
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION app.login_tenant_status(p_tenant_id uuid)
RETURNS text
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path TO 'pg_catalog', 'pg_temp'
AS $fn$
    SELECT t.status::text
      FROM public.tenants AS t
     WHERE t.tenant_id = p_tenant_id
$fn$;

-- Ownership first, then the ACL: a function created by the admin role carries
-- the default PUBLIC EXECUTE. REVOKE after ALTER OWNER so the final ACL is set
-- by an owner that will not be re-created by a later redeploy.
ALTER FUNCTION app.login_tenant_status(uuid) OWNER TO :"definer_role";
REVOKE ALL     ON FUNCTION app.login_tenant_status(uuid) FROM PUBLIC;
GRANT  EXECUTE ON FUNCTION app.login_tenant_status(uuid) TO :"runtime_role";

-- ---------------------------------------------------------------------------
-- 3. public.tenants: own row readable, lifecycle changes admin-only.
-- ---------------------------------------------------------------------------
ALTER TABLE public.tenants ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.tenants FORCE  ROW LEVEL SECURITY;

DROP POLICY IF EXISTS tenants_self_select ON public.tenants;
CREATE POLICY tenants_self_select ON public.tenants
    FOR SELECT
    TO :"runtime_role"
    USING (tenant_id = app.try_tenant_id());

REVOKE INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER
    ON public.tenants FROM :"runtime_role";
-- SELECT stays: the policy above limits it to the caller's own row.

-- ---------------------------------------------------------------------------
-- 4. public.tenant_configurations: tenant isolation for read and write.
--    INSERT/UPDATE are kept because core/settings/store.py:231-236 performs
--    an INSERT ... ON CONFLICT (tenant_id) DO UPDATE merge of settings.
--    DELETE is admin-only (rows are 1:1 with a tenant).
-- ---------------------------------------------------------------------------
ALTER TABLE public.tenant_configurations ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.tenant_configurations FORCE  ROW LEVEL SECURITY;

DROP POLICY IF EXISTS tenant_configurations_isolation ON public.tenant_configurations;
CREATE POLICY tenant_configurations_isolation ON public.tenant_configurations
    FOR ALL
    TO :"runtime_role"
    USING      (tenant_id = app.require_tenant_id())
    WITH CHECK (tenant_id = app.require_tenant_id());

REVOKE DELETE, TRUNCATE, REFERENCES, TRIGGER
    ON public.tenant_configurations FROM :"runtime_role";

COMMIT;

-- ---------------------------------------------------------------------------
-- 5. Post-apply verification. Every row must read "t".
-- ---------------------------------------------------------------------------
SELECT 'function has no PUBLIC execute' AS check,
       NOT has_function_privilege('public', 'app.login_tenant_status(uuid)', 'EXECUTE') AS ok
UNION ALL
SELECT 'function execute granted to runtime',
       has_function_privilege(:'runtime_role', 'app.login_tenant_status(uuid)', 'EXECUTE')
UNION ALL
SELECT 'function owned by definer role',
       (SELECT pg_get_userbyid(proowner) = :'definer_role'
          FROM pg_proc WHERE oid = 'app.login_tenant_status(uuid)'::regprocedure)
UNION ALL
SELECT 'function search_path pinned to pg_catalog, pg_temp',
       (SELECT proconfig = ARRAY['search_path=pg_catalog, pg_temp']
          FROM pg_proc WHERE oid = 'app.login_tenant_status(uuid)'::regprocedure)
UNION ALL
SELECT 'runtime cannot write tenants',
       NOT has_table_privilege(:'runtime_role', 'public.tenants', 'INSERT')
   AND NOT has_table_privilege(:'runtime_role', 'public.tenants', 'UPDATE')
   AND NOT has_table_privilege(:'runtime_role', 'public.tenants', 'DELETE')
UNION ALL
SELECT 'runtime cannot delete tenant_configurations',
       NOT has_table_privilege(:'runtime_role', 'public.tenant_configurations', 'DELETE')
UNION ALL
SELECT 'definer role is narrow',
       (SELECT NOT rolsuper AND NOT rolcreatedb AND NOT rolcreaterole AND NOT rolcanlogin
          FROM pg_roles WHERE rolname = :'definer_role')
UNION ALL
SELECT 'runtime is not a member of definer role',
       NOT pg_has_role(:'runtime_role', :'definer_role', 'MEMBER')
UNION ALL
SELECT 'definer role holds no other table privilege',
       (SELECT count(*) = 0
          FROM information_schema.role_table_grants
         WHERE grantee = :'definer_role'
           AND NOT (table_schema = 'public' AND table_name = 'tenants'
                    AND privilege_type = 'SELECT'));

-- Rollback (dev only, never production):
--   ALTER TABLE public.tenants NO FORCE ROW LEVEL SECURITY;
--   ALTER TABLE public.tenants DISABLE ROW LEVEL SECURITY;
--   DROP POLICY tenants_self_select ON public.tenants;
--   ALTER TABLE public.tenant_configurations NO FORCE ROW LEVEL SECURITY;
--   ALTER TABLE public.tenant_configurations DISABLE ROW LEVEL SECURITY;
--   DROP POLICY tenant_configurations_isolation ON public.tenant_configurations;
--   DROP FUNCTION app.login_tenant_status(uuid);
--   DROP ROLE <runtime>_tenant_status_definer;   -- after re-owning any leftover objects
