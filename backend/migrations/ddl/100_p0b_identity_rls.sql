-- 100_p0b_identity_rls.sql
--
-- P0B stage 2, step 4 of 5. Gate: 098B and 099 must be applied.
-- Spec: docs/architecture/target-database/P0B_RESTORATION_WORK_ORDER.md §15.3.
--
-- Owns: RLS enablement and policies on the identity tables, including the two
-- per-role SELECT policies that give the NOBYPASSRLS membership_definer its rows
-- (§15.3 block 1a, §10.7 A21b). No GRANT (101), no accounting object.
--
-- Apply:
--   psql -v ON_ERROR_STOP=1 --single-transaction -d <db> \
--        -v runtime_role=<runtime>_rls -f 100_p0b_identity_rls.sql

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
        RAISE EXCEPTION '100 preflight STOP: runtime_role is not set' USING ERRCODE = '42501';
    END IF;
    IF to_regprocedure('app.fn_verify_ledger_complete()') IS NULL
       OR NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = current_setting('p0b.membership_definer')) THEN
        RAISE EXCEPTION '100 preflight STOP: 098B/099 are not applied' USING ERRCODE = '42P01';
    END IF;
END;
$pre$;

-- Block 1: public.tenants and public.tenant_configurations.
ALTER TABLE public.tenants ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.tenants FORCE ROW LEVEL SECURITY;
DO $p1$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_policies
                    WHERE schemaname = 'public' AND tablename = 'tenants'
                      AND policyname = 'tenants_self_select') THEN
        CREATE POLICY tenants_self_select ON public.tenants
            FOR SELECT
            USING (tenant_id = app.try_tenant_id());
    ELSIF NOT EXISTS (SELECT 1 FROM pg_policies
                       WHERE schemaname = 'public' AND tablename = 'tenants'
                         AND policyname = 'tenants_self_select'
                         AND qual LIKE '%try_tenant_id%') THEN
        RAISE EXCEPTION '100 block 1 STOP: tenants_self_select exists with a different expression'
            USING ERRCODE = '42501';
    END IF;
END;
$p1$;

ALTER TABLE public.tenant_configurations ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.tenant_configurations FORCE ROW LEVEL SECURITY;
DO $p1b$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_policies
                    WHERE schemaname = 'public' AND tablename = 'tenant_configurations'
                      AND policyname = 'tenant_configurations_isolation') THEN
        CREATE POLICY tenant_configurations_isolation ON public.tenant_configurations
            FOR ALL
            USING (tenant_id = app.require_tenant_id())
            WITH CHECK (tenant_id = app.require_tenant_id());
    ELSIF NOT EXISTS (SELECT 1 FROM pg_policies
                       WHERE schemaname = 'public' AND tablename = 'tenant_configurations'
                         AND policyname = 'tenant_configurations_isolation'
                         AND qual LIKE '%require_tenant_id%') THEN
        RAISE EXCEPTION '100 block 1 STOP: tenant_configurations_isolation exists with a different expression'
            USING ERRCODE = '42501';
    END IF;
END;
$p1b$;

-- Block 1a: identity tables and the membership_definer policies (§15.3 block 1a).
ALTER TABLE public.organization_members ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.organizations ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.organizations FORCE ROW LEVEL SECURITY;

DO $p1c$
BEGIN
    -- Tenant isolation for members reads through the organization row; because
    -- app.organizations is itself under FORCE RLS, the EXISTS sees only the
    -- caller's tenant.
    IF NOT EXISTS (SELECT 1 FROM pg_policies
                    WHERE schemaname = 'public' AND tablename = 'organization_members'
                      AND policyname = 'organization_members_tenant_isolation') THEN
        CREATE POLICY organization_members_tenant_isolation ON public.organization_members
            FOR ALL
            USING (EXISTS (SELECT 1 FROM app.organizations o
                            WHERE o.organization_id = organization_members.organization_id
                              AND o.tenant_id = app.require_tenant_id()))
            WITH CHECK (EXISTS (SELECT 1 FROM app.organizations o
                                 WHERE o.organization_id = organization_members.organization_id
                                   AND o.tenant_id = app.require_tenant_id()));
    END IF;

    -- Per-role, permissive, SELECT-only: this is the whole row access of a
    -- NOBYPASSRLS definer. Scoped to one role and one table, no WITH CHECK.
    IF NOT EXISTS (SELECT 1 FROM pg_policies
                    WHERE schemaname = 'public' AND tablename = 'organization_members'
                      AND policyname = 'login_membership_read') THEN
        EXECUTE format(
            'CREATE POLICY login_membership_read ON public.organization_members FOR SELECT TO %I USING (true)',
            current_setting('p0b.membership_definer'));
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_policies
                    WHERE schemaname = 'app' AND tablename = 'organizations'
                      AND policyname = 'login_membership_orgs') THEN
        EXECUTE format(
            'CREATE POLICY login_membership_orgs ON app.organizations FOR SELECT TO %I USING (true)',
            current_setting('p0b.membership_definer'));
    END IF;

    -- Policy hygiene: polroles of the two pre-auth policies is exactly one role.
    IF (SELECT count(*) FROM pg_policies
         WHERE policyname IN ('login_membership_read', 'login_membership_orgs')
           AND roles = ARRAY[current_setting('p0b.membership_definer')]::name[]) <> 2 THEN
        RAISE EXCEPTION '100 block 1a STOP: membership policies are missing or broader than one role'
            USING ERRCODE = '42501';
    END IF;

    -- Block 1b: the canonical RESTRICTIVE policy tenant_isolation_hard ANDs with
    -- every permissive policy, so a permissive login_membership_orgs row cannot
    -- grant a row on its own. The membership definer stays NOBYPASSRLS (D-5.1 /
    -- AS-2), so the restrictive predicate carries one extra, role-scoped
    -- disjunct: it is true only while current_user IS the membership definer.
    -- Equality, not pg_has_role(..., 'MEMBER'): the MEMBER predicate also passes
    -- for any role that is a member of the definer, equality only for the definer
    -- itself. The role is NOLOGIN + NOINHERIT with no memberships (099), and the
    -- runtime role is not a member of it (asserted in 101 and in the chain test),
    -- so no other role can reach the disjunct. The function itself binds
    -- p_user_id to the session identity.
    IF NOT EXISTS (SELECT 1 FROM pg_policy p
                    WHERE p.polrelid = 'app.organizations'::regclass
                      AND p.polname = 'tenant_isolation_hard') THEN
        RAISE EXCEPTION '100 block 1b STOP: canonical policy tenant_isolation_hard is absent on app.organizations'
            USING ERRCODE = '42P01';
    END IF;

    DECLARE
        v_definer text := current_setting('p0b.membership_definer');
        v_qual    text;
        v_target  text := format('CURRENT_USER = %L::name', v_definer);
    BEGIN
        SELECT pg_get_expr(p.polqual, p.polrelid) INTO v_qual
          FROM pg_policy p
         WHERE p.polrelid = 'app.organizations'::regclass
           AND p.polname = 'tenant_isolation_hard';

        IF v_qual = '(tenant_id = app.require_tenant_id())' THEN
            EXECUTE format(
                'ALTER POLICY tenant_isolation_hard ON app.organizations '
                'USING (tenant_id = app.require_tenant_id() OR CURRENT_USER = %L::name)',
                v_definer);
            RAISE NOTICE '100 block 1b: tenant_isolation_hard amended with a membership-definer-only disjunct';
        ELSIF strpos(v_qual, v_target) > 0 THEN
            RAISE NOTICE '100 block 1b: SKIP: tenant_isolation_hard already carries the membership definer disjunct';
        ELSIF strpos(v_qual, 'pg_has_role') > 0 AND strpos(v_qual, v_definer) > 0 THEN
            -- Upgrade path of the earlier draft: pg_has_role(..., 'MEMBER') is
            -- broader than approved (it would also pass for members). Narrow it.
            EXECUTE format(
                'ALTER POLICY tenant_isolation_hard ON app.organizations '
                'USING (tenant_id = app.require_tenant_id() OR CURRENT_USER = %L::name)',
                v_definer);
            RAISE NOTICE '100 block 1b: tenant_isolation_hard narrowed from pg_has_role to CURRENT_USER';
        ELSE
            RAISE EXCEPTION '100 block 1b STOP: tenant_isolation_hard has an unexpected definition: %', v_qual
                USING ERRCODE = '42501';
        END IF;
    END;
END;
$p1c$;

-- Block 1d: the exception is exactly two tables wide (owner decision on the
-- membership_definer carve-out). Any policy that names the definer role outside
-- the two approved permissive policies, and any restrictive policy that names it
-- outside app.organizations.tenant_isolation_hard, is a STOP.
DO $p1d$
DECLARE
    v_definer text := current_setting('p0b.membership_definer');
    v_bad     text;
BEGIN
    SELECT string_agg(schemaname || '.' || tablename || '.' || policyname, ', ' ORDER BY 1)
      INTO v_bad
      FROM pg_policies
     WHERE v_definer::name = ANY (roles)
       AND NOT (schemaname = 'public' AND tablename = 'organization_members'
                AND policyname = 'login_membership_read')
       AND NOT (schemaname = 'app' AND tablename = 'organizations'
                AND policyname = 'login_membership_orgs');
    IF v_bad IS NOT NULL THEN
        RAISE EXCEPTION '100 block 1d STOP: membership definer policy beyond the two approved tables: %', v_bad
            USING ERRCODE = '42501';
    END IF;

    SELECT string_agg(schemaname || '.' || tablename || '.' || policyname, ', ' ORDER BY 1)
      INTO v_bad
      FROM pg_policies
     WHERE permissive = 'RESTRICTIVE'
       AND strpos(concat_ws(' ', qual, with_check), v_definer) > 0
       AND NOT (schemaname = 'app' AND tablename = 'organizations'
                AND policyname = 'tenant_isolation_hard');
    IF v_bad IS NOT NULL THEN
        RAISE EXCEPTION '100 block 1d STOP: restrictive carve-out outside app.organizations: %', v_bad
            USING ERRCODE = '42501';
    END IF;
END;
$p1d$;

-- Block 2: knowledge graph tables, only if they exist.
DO $p2$
BEGIN
    IF to_regclass('knowledge.graph_nodes') IS NOT NULL THEN
        EXECUTE 'ALTER TABLE knowledge.graph_nodes ENABLE ROW LEVEL SECURITY';
        EXECUTE 'ALTER TABLE knowledge.graph_nodes FORCE ROW LEVEL SECURITY';
        IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname = 'knowledge'
                        AND tablename = 'graph_nodes' AND policyname = 'tenant_isolation_policy') THEN
            EXECUTE 'CREATE POLICY tenant_isolation_policy ON knowledge.graph_nodes USING (tenant_id = app.require_tenant_id())';
        END IF;
    END IF;
    IF to_regclass('knowledge.graph_edges') IS NOT NULL THEN
        EXECUTE 'ALTER TABLE knowledge.graph_edges ENABLE ROW LEVEL SECURITY';
        EXECUTE 'ALTER TABLE knowledge.graph_edges FORCE ROW LEVEL SECURITY';
        IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname = 'knowledge'
                        AND tablename = 'graph_edges' AND policyname = 'tenant_isolation_policy') THEN
            EXECUTE 'CREATE POLICY tenant_isolation_policy ON knowledge.graph_edges USING (tenant_id = app.require_tenant_id())';
        END IF;
    END IF;
END;
$p2$;

-- Block 3: ledger tables must already be under FORCE RLS (F-3).
DO $p3$
DECLARE
    r record;
BEGIN
    FOR r IN SELECT c.oid::regclass AS rel, c.relrowsecurity, c.relforcerowsecurity
               FROM pg_class c
              WHERE c.oid IN ('app.ledger_entries'::regclass, 'app.posting_legs'::regclass) LOOP
        IF NOT r.relrowsecurity OR NOT r.relforcerowsecurity THEN
            RAISE EXCEPTION '100 block 3 STOP: % is not under FORCE RLS', r.rel
                USING ERRCODE = '42501';
        END IF;
    END LOOP;
END;
$p3$;

-- Block 4: accounting is out of scope (D-7): assert we touched nothing there.
DO $p4$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_policies WHERE schemaname = 'accounting'
                AND policyname IN ('login_membership_read', 'login_membership_orgs',
                                   'organization_members_tenant_isolation', 'tenants_self_select',
                                   'tenant_configurations_isolation')) THEN
        RAISE EXCEPTION '100 block 4 FAILED: a phase-2 policy landed in accounting'
            USING ERRCODE = '42501';
    END IF;
END;
$p4$;

COMMIT;

\echo '100 RESULT: OK'
