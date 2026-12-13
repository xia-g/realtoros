-- 119_post_ocr_auto_apply_flags.sql — operator switches for the post-OCR write path.
--
-- Until now `ai.post_ocr.apply.mode = apply` meant "create or attach by yourself",
-- so simply uploading a contract produced a deal before a human ever looked at it.
-- The two flags below separate the *permission* to write from the *decision*:
--
--   auto_create_deal = false → the plan is returned as review, the panel offers
--                              "Создать сделку" and nothing is written until clicked;
--   auto_attach_deal = false → the same for a document that matched an existing deal.
--
-- Both default to false (a fresh installation never writes business data on its
-- own); production turns them on once the resolution quality is trusted.

BEGIN;

INSERT INTO public.system_settings (setting_key, setting_value, description)
SELECT v.key, v.value, v.description
  FROM (
        VALUES
        ('ai.post_ocr.apply.auto_create_deal', 'false'::jsonb,
         'Create a deal automatically after recognition; false = only propose it to the user'),
        ('ai.post_ocr.apply.auto_attach_deal', 'false'::jsonb,
         'Attach a recognised document to a matched deal automatically; false = only propose it')
       ) AS v(key, value, description)
ON CONFLICT (setting_key) DO NOTHING;

COMMIT;
