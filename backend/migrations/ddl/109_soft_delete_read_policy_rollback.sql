-- 109_soft_delete_read_policy_rollback.sql
--
-- Manual rollback of 109. Not part of the deploy chain and never run
-- automatically. Restoring the policy restores the defect it worked around:
-- soft delete on clients and properties fails again with 42501 until the read
-- filter moves back into the policy. Run it only with an explicit decision.
--
--   psql "$DATABASE_ADMIN_URL" -v ON_ERROR_STOP=1 --single-transaction \
--        -f backend/migrations/ddl/109_soft_delete_read_policy_rollback.sql

CREATE POLICY tenant_read_not_deleted ON app.clients AS RESTRICTIVE FOR SELECT
  USING (deleted_at IS NULL);

CREATE POLICY tenant_read_not_deleted ON app.properties AS RESTRICTIVE FOR SELECT
  USING (deleted_at IS NULL);
