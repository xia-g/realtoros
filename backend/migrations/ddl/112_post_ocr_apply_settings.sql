-- 112_post_ocr_apply_settings.sql — seed the post-OCR application settings.
--
-- The seed in 093 is INSERT-only and idempotent; installations seeded before
-- this change get the three keys here with the same rule. Mirrors the "ai"
-- entries of backend/core/settings/registry.py; the unit test
-- backend/tests/unit/core/test_settings_registry.py keeps both in sync.
--
-- Scope: INSERT rows into the canonical public.system_settings table only.
-- No DDL, no RLS change.

INSERT INTO public.system_settings (setting_key, setting_value, description)
SELECT v.key, v.value, v.description
FROM (
    VALUES
        ('ai.post_ocr.apply.mode', '"apply"'::jsonb, 'What to do with an analysed document: off, dry_run (plan only) or apply (create/attach a deal)'),
        ('ai.post_ocr.apply.min_confidence', '0.85'::jsonb, 'Minimum overall confidence for an automatic deal write (JSON number 0..1)'),
        ('ai.post_ocr.apply.attach_min_score', '95.0'::jsonb, 'Minimum resolution score for attaching to an existing deal (JSON number 0..100)')
) AS v(key, value, description)
ON CONFLICT (setting_key) DO NOTHING;
