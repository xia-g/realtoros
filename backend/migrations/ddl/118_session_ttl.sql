-- 118_session_ttl.sql — move the session window from 24h to 8 hours.
--
-- 093 seeds `security.session_ttl_hours` with INSERT-only semantics, so an
-- existing database keeps its original 24. This migration touches the row only
-- while it still holds that old default; an operator-tuned value is left alone.
-- Code: `backend/api/routes/auth.py` reads the row and falls back to
-- `ACCESS_TOKEN_EXPIRE_MINUTES` (480).

UPDATE public.system_settings
   SET setting_value = '8'::jsonb,
       updated_at = now()
 WHERE setting_key = 'security.session_ttl_hours'
   AND setting_value = '24'::jsonb;
