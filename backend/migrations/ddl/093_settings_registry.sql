-- 093_settings_registry.sql — seed the platform settings registry.
--
-- Idempotent: existing rows are never overwritten, so operator-tuned values
-- (and the audit trail in updated_at/updated_by) survive a re-run.
-- Mirrors backend/core/settings/registry.py; the unit test
-- backend/tests/unit/core/test_settings_registry.py keeps both in sync.
--
-- Scope: INSERT rows into the canonical public.system_settings table only.
-- No DDL, no RLS change.

INSERT INTO public.system_settings (setting_key, setting_value, description)
SELECT v.key, v.value, v.description
FROM (
    VALUES
        ('retention.outbox_partition_months', '12'::jsonb, 'Months of outbox_events partitions kept before the old ones are dropped'),
        ('retention.outbox_dedup_days', '90'::jsonb, 'Days a consumer dedup row in app.consumer_dedup_log is kept'),
        ('retention.audit_log_days', '1095'::jsonb, 'Days audit records are kept (3 years by default)'),
        ('retention.access_log_days', '365'::jsonb, 'Days an access-log record (API call, panel navigation, channel event) is kept'),
        ('retention.document_years', '5'::jsonb, 'Years deal documents are kept (tax and 152-ФЗ storage term)'),
        ('retention.orphan_storage_days', '7'::jsonb, 'Age after which an unreferenced storage object is eligible for deletion'),
        ('retention.orphan_grace_hours', '24'::jsonb, 'Age an unreferenced storage object must reach before it is even a candidate'),
        ('retention.lead_expiry_days', '30'::jsonb, 'Days an unworked lead stays active before it is marked expired'),
        ('sla.default_stage_days', '14'::jsonb, 'Default number of days a deal may stay on one stage before SLA breach'),
        ('limits.max_upload_size_mb', '50'::jsonb, 'Maximum size of an uploaded document in megabytes'),
        ('limits.page_size_default', '50'::jsonb, 'Default page size of list endpoints'),
        ('limits.page_size_max', '200'::jsonb, 'Maximum page size a client may request'),
        ('security.session_ttl_hours', '8'::jsonb, 'Hours a user session stays valid'),
        ('security.rate_limit_per_minute', '100'::jsonb, 'Default number of API requests allowed per minute'),
        ('accounting.reconciliation_date_window_days', '3'::jsonb, 'Days of tolerance when matching a bank operation to a posting by date'),
        ('regional.timezone', '"Europe/Moscow"'::jsonb, 'Default timezone of the organization'),
        ('regional.locale', '"ru"'::jsonb, 'Default interface locale'),
        ('branding.site_title', '"RealtorOS"'::jsonb, 'Product title shown in the interface'),
        ('branding.logo_url', '""'::jsonb, 'Logo URL; empty means the built-in logo'),
        ('domain.primary', '"realtoros.local"'::jsonb, 'Primary domain the installation is served from'),
        ('domain.ssl_enabled', 'true'::jsonb, 'Whether the installation is served over HTTPS'),
        ('domain.api_subdomain', '"api"'::jsonb, 'API subdomain prefix'),
        ('domain.crm_subdomain', '"crm"'::jsonb, 'CRM subdomain prefix'),
        ('domain.admin_subdomain', '"admin"'::jsonb, 'Admin subdomain prefix'),
        ('domain.executive_subdomain', '"executive"'::jsonb, 'Executive dashboard subdomain prefix'),
        ('domain.analytics_subdomain', '"analytics"'::jsonb, 'Analytics subdomain prefix'),
        ('ai.post_ocr.enabled', 'true'::jsonb, 'Run the LLM stage of post-OCR document analysis'),
        ('ai.post_ocr.provider', '"qwen"'::jsonb, 'LLM provider for post-OCR analysis: qwen (local/OpenAI-compatible), deepseek or openai'),
        ('ai.post_ocr.model', '"qwen4"'::jsonb, 'Model name sent to the endpoint (qwen provider only)'),
        ('ai.post_ocr.endpoint', '""'::jsonb, 'OpenAI-compatible base URL; empty means the env-configured endpoint'),
        ('ai.post_ocr.api_key', '""'::jsonb, 'API key for the endpoint; empty means no key or env-configured key'),
        ('ai.post_ocr.max_tokens', '4096'::jsonb, 'Completion token cap per post-OCR analysis call'),
        ('ai.post_ocr.temperature', '0.0'::jsonb, 'Sampling temperature for post-OCR analysis (JSON number 0..2)'),
        ('ai.post_ocr.timeout_s', '120'::jsonb, 'Per-call timeout in seconds for post-OCR analysis'),
        ('ai.post_ocr.apply.mode', '"apply"'::jsonb, 'What to do with an analysed document: off, dry_run (plan only) or apply (create/attach a deal)'),
        ('ai.post_ocr.apply.min_confidence', '0.85'::jsonb, 'Minimum overall confidence for an automatic deal write (JSON number 0..1)'),
        ('ai.post_ocr.apply.attach_min_score', '95.0'::jsonb, 'Minimum resolution score for attaching to an existing deal (JSON number 0..100)'),
        ('ai.post_ocr.apply.auto_create_deal', 'false'::jsonb, 'Create a deal automatically after recognition; false = only propose it to the user'),
        ('ai.post_ocr.apply.auto_attach_deal', 'false'::jsonb, 'Attach a recognised document to a matched deal automatically; false = only propose it'),
        ('ai.post_ocr.obligations.auto_create', 'false'::jsonb, 'Create the obligations of a recognised contract (payment, registration, handover…) in the calendar automatically'),
        ('ai.post_ocr.calendar.auto_create', 'false'::jsonb, 'Create the contract''s key dates (signing, payment, transfer, registration) as calendar events automatically'),
        ('ai.post_ocr.calendar.reminder_days', '3'::jsonb, 'How many days before the due date a calendar entry is announced (0..30)'),
        ('ai.post_ocr.taxes.auto_post', 'true'::jsonb, 'Accrue the deal''s УСН and НДС as obligations and ledger entries after post-OCR apply'),
        ('ai.post_ocr.taxes.reminder_days', '7'::jsonb, 'How many days before a tax payment due date it is announced (0..30)'),
        ('ai.bank_statement.enabled', 'true'::jsonb, 'Post ledger entries and deal links for an uploaded bank statement'),
        ('ai.bank_statement.draft_deals.enabled', 'true'::jsonb, 'Create a draft deal for a statement payment that matches no existing deal'),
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
