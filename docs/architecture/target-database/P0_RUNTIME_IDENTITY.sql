-- P0 runtime identity & tenant isolation — dev database only.
-- Apply with a privileged (admin) connection:
--   psql "$DATABASE_ADMIN_URL" -v runtime_role="$RUNTIME_ROLE" -f P0_RUNTIME_IDENTITY.sql
-- The runtime role is passed as a psql variable so the file carries no
-- credentials and can be applied to any environment.

\set ON_ERROR_STOP on

BEGIN;

-- 1. Audit is append-only for the runtime role (parent and every partition).
SELECT set_config('p0.runtime_role', :'runtime_role', false);
DO $$
DECLARE
    part record;
BEGIN
    FOR part IN
        SELECT format('%I.%I', n.nspname, c.relname) AS name
        FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'audit' AND c.relkind IN ('r', 'p')
    LOOP
        EXECUTE format('REVOKE UPDATE, DELETE, TRUNCATE ON %s FROM %I', part.name, current_setting('p0.runtime_role'));
    END LOOP;
END $$;
ALTER DEFAULT PRIVILEGES IN SCHEMA audit REVOKE UPDATE, DELETE, TRUNCATE ON TABLES FROM :"runtime_role";

-- 2. compliance_audits: mandatory tenant isolation (parent + partitions).
ALTER TABLE app.compliance_audits ADD COLUMN IF NOT EXISTS tenant_id uuid;
ALTER TABLE app.compliance_audits ALTER COLUMN tenant_id SET NOT NULL;
ALTER TABLE app.compliance_audits ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.compliance_audits FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation_hard ON app.compliance_audits;
CREATE POLICY tenant_isolation_hard ON app.compliance_audits
    USING (tenant_id = app.require_tenant_id())
    WITH CHECK (tenant_id = app.require_tenant_id());

-- 3. agent_tool_calls: same contract.
ALTER TABLE app.agent_tool_calls ADD COLUMN IF NOT EXISTS tenant_id uuid;
ALTER TABLE app.agent_tool_calls ALTER COLUMN tenant_id SET NOT NULL;
ALTER TABLE app.agent_tool_calls ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.agent_tool_calls FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation_hard ON app.agent_tool_calls;
CREATE POLICY tenant_isolation_hard ON app.agent_tool_calls
    USING (tenant_id = app.require_tenant_id())
    WITH CHECK (tenant_id = app.require_tenant_id());

-- 4. Pre-auth membership resolution. Login runs before a tenant exists, so the
-- organization lookup must not depend on the RLS GUC. The function is definer-
-- owned and exposes exactly one user's active membership.
CREATE OR REPLACE FUNCTION app.login_membership(p_user_id uuid)
RETURNS TABLE (role_code text, tenant_id uuid)
LANGUAGE sql
SECURITY DEFINER
STABLE
SET search_path = pg_catalog, public, app
AS $$
    SELECT om.role_code::text, o.tenant_id
    FROM public.organization_members om
    JOIN app.organizations o ON o.organization_id = om.organization_id
    WHERE om.user_id = p_user_id
      AND om.status = 'active'
      AND o.deleted_at IS NULL
    ORDER BY om.joined_at ASC, om.id ASC
    LIMIT 1
$$;
REVOKE ALL ON FUNCTION app.login_membership(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.login_membership(uuid) TO :"runtime_role";

-- 5. Canonical execution budget table (never created by the application).
CREATE SCHEMA IF NOT EXISTS accounting;
GRANT USAGE ON SCHEMA accounting TO :"runtime_role";
CREATE TABLE IF NOT EXISTS accounting.execution_budget_reservation (
    scope       text        NOT NULL,
    event_id    uuid        NOT NULL,
    reserved_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (scope, event_id)
);
CREATE INDEX IF NOT EXISTS idx_execution_budget_scope
    ON accounting.execution_budget_reservation (scope);
REVOKE ALL ON accounting.execution_budget_reservation FROM :"runtime_role";
GRANT SELECT, INSERT ON accounting.execution_budget_reservation TO :"runtime_role";

DO $$
DECLARE
    part record;
BEGIN
    FOR part IN
        SELECT format('%I.%I', n.nspname, c.relname) AS name
        FROM pg_inherits i
        JOIN pg_class pc ON pc.oid = i.inhparent AND pc.relname = 'compliance_audits'
        JOIN pg_class c ON c.oid = i.inhrelid
        JOIN pg_namespace n ON n.oid = c.relnamespace
    LOOP
        EXECUTE format('ALTER TABLE %s ENABLE ROW LEVEL SECURITY', part.name);
        EXECUTE format('ALTER TABLE %s FORCE ROW LEVEL SECURITY', part.name);
        EXECUTE format('DROP POLICY IF EXISTS tenant_isolation_hard ON %s', part.name);
        EXECUTE format(
            'CREATE POLICY tenant_isolation_hard ON %s USING (tenant_id = app.require_tenant_id()) WITH CHECK (tenant_id = app.require_tenant_id())',
            part.name);
    END LOOP;

    FOR part IN
        SELECT format('%I.%I', n.nspname, c.relname) AS name
        FROM pg_inherits i
        JOIN pg_class pc ON pc.oid = i.inhparent AND pc.relname = 'agent_tool_calls'
        JOIN pg_class c ON c.oid = i.inhrelid
        JOIN pg_namespace n ON n.oid = c.relnamespace
    LOOP
        EXECUTE format('ALTER TABLE %s ENABLE ROW LEVEL SECURITY', part.name);
        EXECUTE format('ALTER TABLE %s FORCE ROW LEVEL SECURITY', part.name);
        EXECUTE format('DROP POLICY IF EXISTS tenant_isolation_hard ON %s', part.name);
        EXECUTE format(
            'CREATE POLICY tenant_isolation_hard ON %s USING (tenant_id = app.require_tenant_id()) WITH CHECK (tenant_id = app.require_tenant_id())',
            part.name);
    END LOOP;
END $$;

COMMIT;
