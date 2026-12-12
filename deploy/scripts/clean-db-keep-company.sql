-- Очистка рабочей базы RealtorOS: оставить только нашу организацию (ИП),
-- её пользователей, реквизиты и справочники. Все бизнес-данные удаляются.
--
-- Запуск (от пользователя, у которого есть права на запись):
--   PW=$(grep '^DB_PASS=' .env | cut -d= -f2-)
--   PGPASSWORD="$PW" psql -v ON_ERROR_STOP=1 \
--     "postgresql://realtoros@127.0.0.1:5432/realtoros" -f deploy/scripts/clean-db-keep-company.sql
--
-- Перед запуском обязательно сделайте дамп:
--   PGPASSWORD="$PW" pg_dump -Fc -h 127.0.0.1 -U realtoros -d realtoros -f /home/xiag/backups/realtoros-before-cleanup.dump
--
-- Сохраняется (не трогаем):
--   public.tenants, public.companies, public.users, public.user_credentials,
--   public.user_mfa_devices, public.user_recovery_tokens, public.organization_members,
--   public.tenant_configurations, public.system_settings,
--   app.organizations, app.memberships, compliance.company_organization_mapping,
--   compliance.organization_profiles,
--   справочники: app.chart_of_accounts, app.stage_definitions, app.document_class_schemas,
--   app.feature_flags, app.process_definitions, app.tax_regimes, app.sla_definitions,
--   app.document_requirements, app.workflow_templates.

BEGIN;

TRUNCATE
    -- документы и их содержимое
    accounting.document_intake,
    public.document_intake,
    public.obligations,
    public.knowledge_revisions,
    knowledge.graph_edges,
    knowledge.graph_nodes,
    app.documents,
    app.document_versions,
    app.document_access_grants,
    app.extracted_data_records,
    app.extracted_field_items,
    app.knowledge_articles,
    app.knowledge_revisions,
    -- сделки и связанное
    app.deals,
    app.deal_parties,
    app.deal_timeline_events,
    app.deal_document_packages,
    app.deal_slas,
    app.deal_workflow_instances,
    app.compliance_check_results,
    app.risk_scores,
    app.financial_intents,
    -- контрагенты, объекты, лиды
    app.clients,
    app.client_preferences,
    app.client_qualification_history,
    app.counterparties,
    app.properties,
    app.property_rights,
    app.business_ownership,
    app.cadastral_references,
    app.listings,
    app.interactions,
    app.relationships,
    -- учёт и задачи
    app.ledger_entries,
    app.posting_legs,
    app.posting_idempotency_keys,
    app.tasks,
    app.task_activities,
    app.task_reminders,
    app.notifications,
    app.metrics,
    -- журналы и очередь событий
    app.ai_call_log,
    app.ai_actions,
    app.agent_tool_calls,
    app.automation_execution_logs,
    outbox.outbox_events,
    outbox.event_dedup,
    outbox.outbox_dead_letter,
    outbox.aggregate_sequences,
    audit.access_log,
    audit.audit_records
CASCADE;

COMMIT;

-- Проверка: в базе остались только организация, пользователь, реквизиты и справочники.
SELECT 'companies' AS entity, count(*) FROM public.companies
UNION ALL SELECT 'organizations', count(*) FROM app.organizations
UNION ALL SELECT 'users', count(*) FROM public.users
UNION ALL SELECT 'deals', count(*) FROM app.deals
UNION ALL SELECT 'documents', count(*) FROM app.documents
UNION ALL SELECT 'document_intake', count(*) FROM public.document_intake
UNION ALL SELECT 'clients', count(*) FROM app.clients
UNION ALL SELECT 'properties', count(*) FROM app.properties
UNION ALL SELECT 'system_settings', count(*) FROM public.system_settings;
