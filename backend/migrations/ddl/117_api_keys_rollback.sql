-- 117_api_keys_rollback.sql — drop the agent API-key resolver and table.
BEGIN;

DROP FUNCTION IF EXISTS app.authenticate_api_key(text);
DROP TABLE IF EXISTS public.api_keys;

COMMIT;
