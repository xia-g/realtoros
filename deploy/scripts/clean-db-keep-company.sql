-- Очистка рабочей базы RealtorOS. Два режима — через psql-переменную keep_documents.
--
--   keep_documents=0 (по умолчанию) — оставить только нашу организацию (ИП),
--     её пользователей, реквизиты и справочники. Документы тоже удаляются.
--
--   keep_documents=1 — дополнительно сохранить загруженные документы и результаты
--     пост-OCR: public.document_intake, accounting.document_intake, app.documents,
--     app.document_versions, app.extracted_data_records, app.extracted_field_items,
--     app.document_access_grants. Документы при этом отвязываются от сделок,
--     клиентов и объектов — состояние «разбор сделан, сделка ещё не создана»,
--     то есть ровно то, что видно в панели до нажатия «Создать сделку».
--
-- Запуск (от пользователя, у которого есть права на запись):
--   PW=$(grep '^DB_PASS=' .env | cut -d= -f2-)
--   PGPASSWORD="$PW" psql -v ON_ERROR_STOP=1 -v keep_documents=1 \
--     "postgresql://realtoros@127.0.0.1:5432/realtoros" -f deploy/scripts/clean-db-keep-company.sql
--
--   (то же без -v keep_documents — полная очистка; удобнее через deploy/scripts/clean-db.sh)
--
-- Перед запуском обязательно сделайте дамп:
--   PGPASSWORD="$PW" pg_dump -Fc -h 127.0.0.1 -U realtoros -d realtoros -f /home/xiag/backups/realtoros-before-cleanup.dump
--
-- Нужны права суперпользователя: ALTER TABLE, TRUNCATE и session_replication_role.
-- Учётка realtoros из .env — суперпользователь.
--
-- Сохраняется всегда (не трогаем):
--   public.tenants, public.companies, public.users, public.user_credentials,
--   public.user_mfa_devices, public.user_recovery_tokens, public.organization_members,
--   public.tenant_configurations, public.system_settings,
--   app.organizations, app.memberships, compliance.company_organization_mapping,
--   compliance.organization_profiles,
--   справочники: app.chart_of_accounts, app.stage_definitions, app.document_class_schemas,
--   app.feature_flags, app.process_definitions, app.tax_regimes, app.sla_definitions,
--   app.document_requirements, app.workflow_templates.
-- Сохраняется дополнительно при keep_documents=1:
--   public.document_intake, accounting.document_intake, app.documents,
--   app.document_versions, app.extracted_data_records, app.extracted_field_items,
--   app.document_access_grants.

\set ON_ERROR_STOP on
\if :{?keep_documents}
\else
\set keep_documents 0
\endif

BEGIN;

-- app.documents ссылается на сделки, клиентов и объекты. Пока эти FK существуют,
-- TRUNCATE этих таблиц невозможен: PostgreSQL проверяет ссылки структурно, ему
-- всё равно, есть ли строки. Поэтому FK снимаются на время очистки и возвращаются
-- в конце — иначе сохранить документы, удалив сделки, не получится.
ALTER TABLE app.documents DROP CONSTRAINT IF EXISTS documents_deal_id_fkey;
ALTER TABLE app.documents DROP CONSTRAINT IF EXISTS documents_client_id_fkey;
ALTER TABLE app.documents DROP CONSTRAINT IF EXISTS documents_property_id_fkey;

\if :keep_documents
-- Отвязываем документы от сделок/клиентов/объектов. Триггеры аудита на
-- app.documents требуют app.bind_session в транзакции, поэтому на время UPDATE
-- их глушим (session_replication_role=replica); COMMIT вернёт обычный режим.
SET LOCAL session_replication_role = replica;
UPDATE app.documents
   SET deal_id = NULL, client_id = NULL, property_id = NULL, updated_at = now()
 WHERE deal_id IS NOT NULL OR client_id IS NOT NULL OR property_id IS NOT NULL;
UPDATE public.document_intake
   SET promoted_deal_id = NULL,
       metadata = metadata - 'application',
       updated_at = now();
UPDATE accounting.document_intake
   SET promoted_deal_id = NULL, obligations_created = 0, events_created = 0;
\endif

-- Сделки, стороны, контрагенты, объекты, учёт, задачи, журналы и очередь событий —
-- удаляются в обоих режимах. TRUNCATE не запускает row-триггеры, actor не нужен.
TRUNCATE
    -- обязанности и база знаний
    public.obligations,
    public.knowledge_revisions,
    knowledge.graph_edges,
    knowledge.graph_nodes,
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

\if :keep_documents
\else
-- Полный режим: документы и всё, что из них извлечено, тоже удаляется.
TRUNCATE
    accounting.document_intake,
    public.document_intake,
    app.extracted_field_items,
    app.extracted_data_records,
    app.document_access_grants,
    app.document_versions,
    app.documents
CASCADE;
\endif

ALTER TABLE app.documents
    ADD CONSTRAINT documents_deal_id_fkey     FOREIGN KEY (deal_id)     REFERENCES app.deals(deal_id),
    ADD CONSTRAINT documents_client_id_fkey   FOREIGN KEY (client_id)   REFERENCES app.clients(client_id),
    ADD CONSTRAINT documents_property_id_fkey FOREIGN KEY (property_id) REFERENCES app.properties(property_id);

COMMIT;

-- Проверка: в базе остались только организация, пользователь, реквизиты, справочники
-- и (при keep_documents=1) загруженные документы без привязок.
SELECT 'companies' AS entity, count(*) FROM public.companies
UNION ALL SELECT 'organizations', count(*) FROM app.organizations
UNION ALL SELECT 'users', count(*) FROM public.users
UNION ALL SELECT 'deals', count(*) FROM app.deals
UNION ALL SELECT 'documents', count(*) FROM app.documents
UNION ALL SELECT 'documents_attached', count(*) FROM app.documents WHERE deal_id IS NOT NULL
UNION ALL SELECT 'document_intake', count(*) FROM public.document_intake
UNION ALL SELECT 'intake_attached', count(*) FROM public.document_intake WHERE promoted_deal_id IS NOT NULL
UNION ALL SELECT 'obligations', count(*) FROM public.obligations
UNION ALL SELECT 'clients', count(*) FROM app.clients
UNION ALL SELECT 'properties', count(*) FROM app.properties
UNION ALL SELECT 'system_settings', count(*) FROM public.system_settings;
