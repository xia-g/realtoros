-- 109_soft_delete_read_policy.sql
--
-- Soft delete on app.clients and app.properties is rejected as
--   42501: new row violates row-level security policy "tenant_read_not_deleted"
-- because that policy is RESTRICTIVE and PostgreSQL re-evaluates its USING
-- clause against the UPDATEd row: once deleted_at is set the new row no longer
-- satisfies the expression, so the write fails. A permissive companion policy
-- does not help — restrictive policies are ANDed and the USING check still runs.
--
-- Both tables already filter `deleted_at IS NULL` in every read path
-- (backend/api/clients.py, backend/api/properties.py), and tenant isolation is
-- carried by tenant_isolation_allow / tenant_isolation_hard, so the policy is
-- dropped here for these two tables only. The other 28 tables keep it: they do
-- not soft-delete and their reads rely on it.
--
--   psql "$DATABASE_ADMIN_URL" -v ON_ERROR_STOP=1 --single-transaction \
--        -f backend/migrations/ddl/109_soft_delete_read_policy.sql
--
-- Idempotent: DROP POLICY IF EXISTS; the verification block only reads.

DROP POLICY IF EXISTS tenant_read_not_deleted ON app.clients;
DROP POLICY IF EXISTS tenant_read_not_deleted ON app.properties;

DO $$
DECLARE
    left_policies int;
BEGIN
    SELECT count(*) INTO left_policies
      FROM pg_policies
     WHERE policyname = 'tenant_read_not_deleted'
       AND schemaname = 'app'
       AND tablename IN ('clients', 'properties');

    IF left_policies <> 0 THEN
        RAISE EXCEPTION '109: soft-delete read policy still present on % table(s)', left_policies;
    END IF;

    RAISE NOTICE '109: soft-delete read policy removed from app.clients and app.properties';
END
$$;
