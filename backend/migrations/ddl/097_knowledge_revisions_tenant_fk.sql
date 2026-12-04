-- 097 — knowledge_revisions.tenant_id → public.tenants(tenant_id)
--
-- Применено к dev 2026-12-04 (после 096 и runtime grants), FK валидирован;
-- повторное применение — no-op. Политика удаления: ON DELETE RESTRICT —
-- ревизии не должны исчезать вместе с tenant; удаление tenant с ревизиями
-- завершается ошибкой 23503 и требует явной очистки данных.
--
-- FK добавляется NOT VALID и валидируется сразу: на чистой БД это одна
-- операция, на существующей она безопасно падает, если остались строки
-- с неизвестным tenant.
--
-- Runtime-привилегии не меняются: проверка FK выполняется внутренними
-- триггерами RI от имени владельца таблицы, поэтому SELECT/INSERT у
-- runtime-роли достаточно.

\set ON_ERROR_STOP on

BEGIN;

DO $do$
DECLARE
    orphans bigint;
BEGIN
    SELECT count(*) INTO orphans
    FROM public.knowledge_revisions kr
    WHERE NOT EXISTS (
        SELECT 1 FROM public.tenants t WHERE t.tenant_id = kr.tenant_id
    );

    IF orphans > 0 THEN
        RAISE EXCEPTION
            'knowledge_revisions: % строк(и) с tenant_id, отсутствующим в public.tenants; '
            'устраните их до применения 097', orphans;
    END IF;
END
$do$;

DO $do$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'fk_knowledge_revisions_tenant'
          AND conrelid = 'public.knowledge_revisions'::regclass
    ) THEN
        ALTER TABLE public.knowledge_revisions
            ADD CONSTRAINT fk_knowledge_revisions_tenant
            FOREIGN KEY (tenant_id)
            REFERENCES public.tenants (tenant_id)
            ON DELETE RESTRICT
            NOT VALID;
    END IF;
END
$do$;

ALTER TABLE public.knowledge_revisions
    VALIDATE CONSTRAINT fk_knowledge_revisions_tenant;

COMMIT;
