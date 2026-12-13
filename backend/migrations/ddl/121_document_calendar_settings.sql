-- 121_document_calendar_settings.sql — calendar switches for the post-OCR path.
--
-- An analysed contract names its own obligations (payment, registration,
-- handover…) and its key dates. Nothing wrote them to the calendar, so every
-- deadline had to be entered by hand. The switches below let the operator
-- decide whether the pipeline creates those entries on its own:
--
--   obligations.auto_create — write the contract's obligations to
--                             public.obligations (the «Обязательства» screen);
--   calendar.auto_create    — write the contract's key dates (signing, payment,
--                             transfer, registration) as calendar events;
--   calendar.reminder_days  — how many days before the due date the entry is
--                             announced (0 = on the day).
--
-- Both switches default to false: a fresh installation never fills the calendar
-- on its own. Only keys that do not exist yet are inserted, so an operator's
-- choice survives a re-run.

BEGIN;

INSERT INTO public.system_settings (setting_key, setting_value, description)
SELECT v.key, v.value, v.description
  FROM (
        VALUES
        ('ai.post_ocr.obligations.auto_create', 'false'::jsonb,
         'Создавать обязанности из текста договора (оплата, регистрация, передача) в календаре автоматически'),
        ('ai.post_ocr.calendar.auto_create', 'false'::jsonb,
         'Создавать ключевые даты договора (подписание, оплата, передача, регистрация) событиями календаря автоматически'),
        ('ai.post_ocr.calendar.reminder_days', '3'::jsonb,
         'За сколько дней до срока напоминать о событии или обязанности')
       ) AS v(key, value, description)
ON CONFLICT (setting_key) DO NOTHING;

COMMIT;
