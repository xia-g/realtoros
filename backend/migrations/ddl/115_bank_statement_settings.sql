-- 115_bank_statement_settings.sql
--
-- Post-OCR bank statement cycle: parse the statement, post every operation to
-- the ledger and link (or create as a draft) the deal it pays for.
-- Mirrors the "ai" entries of backend/core/settings/registry.py; the unit test
-- backend/tests/unit/core/test_settings_registry.py keeps 093 and the registry
-- in sync.
--
-- Scope: INSERT rows into public.system_settings only.

INSERT INTO public.system_settings (setting_key, setting_value, description)
SELECT v.key, v.value, v.description
FROM (
    VALUES
        ('ai.bank_statement.enabled', 'true'::jsonb, 'Post ledger entries and deal links for an uploaded bank statement'),
        ('ai.bank_statement.draft_deals.enabled', 'true'::jsonb, 'Create a draft deal for a statement payment that matches no existing deal')
) AS v(key, value, description)
ON CONFLICT (setting_key) DO NOTHING;
