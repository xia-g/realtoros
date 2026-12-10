-- 111_ai_task_settings.sql — seed the per-task LLM settings (ai.post_ocr.*, ai.business.*).
--
-- For installations already seeded by 093: the seed there is INSERT-only and
-- idempotent, so new keys are added here with the same rule. Mirrors
-- backend/core/settings/registry.py (category "ai"); the unit test
-- backend/tests/unit/core/test_settings_registry.py keeps both in sync.
--
-- Scope: INSERT rows into the canonical public.system_settings table only.
-- No DDL, no RLS change.

INSERT INTO public.system_settings (setting_key, setting_value, description)
SELECT v.key, v.value, v.description
FROM (
    VALUES
        ('ai.post_ocr.enabled', 'true'::jsonb, 'Run the LLM stage of post-OCR document analysis'),
        ('ai.post_ocr.provider', '"qwen"'::jsonb, 'LLM provider for post-OCR analysis: qwen (local/OpenAI-compatible), deepseek or openai'),
        ('ai.post_ocr.model', '"qwen4"'::jsonb, 'Model name sent to the endpoint (qwen provider only)'),
        ('ai.post_ocr.endpoint', '""'::jsonb, 'OpenAI-compatible base URL; empty means the env-configured endpoint'),
        ('ai.post_ocr.api_key', '""'::jsonb, 'API key for the endpoint; empty means no key or env-configured key'),
        ('ai.post_ocr.max_tokens', '4096'::jsonb, 'Completion token cap per post-OCR analysis call'),
        ('ai.post_ocr.temperature', '0.0'::jsonb, 'Sampling temperature for post-OCR analysis (JSON number 0..2)'),
        ('ai.post_ocr.timeout_s', '120'::jsonb, 'Per-call timeout in seconds for post-OCR analysis'),
        ('ai.business.enabled', 'true'::jsonb, 'Enable LLM calls for business tasks (chat, extraction, RAG)'),
        ('ai.business.provider', '"qwen"'::jsonb, 'LLM provider for business tasks: qwen (local/OpenAI-compatible), deepseek or openai'),
        ('ai.business.model', '"qwen4"'::jsonb, 'Model name sent to the endpoint (qwen provider only)'),
        ('ai.business.endpoint', '""'::jsonb, 'OpenAI-compatible base URL; empty means the env-configured endpoint'),
        ('ai.business.api_key', '""'::jsonb, 'API key for the endpoint; empty means no key or env-configured key'),
        ('ai.business.max_tokens', '4096'::jsonb, 'Completion token cap per business call'),
        ('ai.business.temperature', '0.3'::jsonb, 'Sampling temperature for business calls (JSON number 0..2)'),
        ('ai.business.timeout_s', '65'::jsonb, 'Per-call timeout in seconds for business calls')
) AS v(key, value, description)
ON CONFLICT (setting_key) DO NOTHING;
