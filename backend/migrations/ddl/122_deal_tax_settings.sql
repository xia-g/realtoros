-- 122_deal_tax_settings.sql — tax accrual switches for the post-OCR path.
--
-- A deal creates taxes for the tenant: УСН on the income, НДС to the budget in
-- three instalments. The accrual uses the tenant's own tax profile (regime and
-- rate from accounting.tax_regime, written at onboarding) and posts a ledger
-- entry next to each obligation. The switches below decide whether the pipeline
-- does it on its own and how early the payment is announced:
--
--   taxes.auto_post      — accrue УСН/НДС and post them to the books;
--   taxes.reminder_days  — how many days before the payment due date it is
--                          announced (0 = on the day).
--
-- Only keys that do not exist yet are inserted, so an operator's choice
-- survives a re-run.

BEGIN;

INSERT INTO public.system_settings (setting_key, setting_value, description)
SELECT v.key, v.value, v.description
  FROM (
        VALUES
        ('ai.post_ocr.taxes.auto_post', 'true'::jsonb,
         'Начислять налоги сделки (УСН, НДС) в обязательства и бухгалтерию после разбора документа'),
        ('ai.post_ocr.taxes.reminder_days', '7'::jsonb,
         'За сколько дней до срока налогового платежа напоминать о нём')
       ) AS v(key, value, description)
ON CONFLICT (setting_key) DO NOTHING;

COMMIT;
