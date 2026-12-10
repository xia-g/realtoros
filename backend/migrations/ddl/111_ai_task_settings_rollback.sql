-- Rollback of 111_ai_task_settings.sql: remove the per-task LLM settings.
DELETE FROM public.system_settings
WHERE setting_key LIKE 'ai.post_ocr.%' OR setting_key LIKE 'ai.business.%';
