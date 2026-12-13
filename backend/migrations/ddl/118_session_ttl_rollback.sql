-- Rollback for 118_session_ttl.sql: put the old 24h default back.
UPDATE public.system_settings
   SET setting_value = '24'::jsonb,
       updated_at = now()
 WHERE setting_key = 'security.session_ttl_hours'
   AND setting_value = '8'::jsonb;
