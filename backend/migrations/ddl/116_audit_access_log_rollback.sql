-- 116_audit_access_log_rollback.sql — undo 116_audit_access_log.sql.
--
-- Drops the purge helper, the table with all its partitions (rows included) and its
-- retention setting row. audit.audit_records is untouched.

BEGIN;

DROP FUNCTION IF EXISTS audit.fn_purge_access_log(integer);

DROP TABLE IF EXISTS audit.access_log;

DELETE FROM public.system_settings
 WHERE setting_key = 'retention.access_log_days';

COMMIT;
