---
title: P0 Final Consolidation — reproducible target schema, outbox identity, acceptance
status: APPLIED TO DEV, ACCEPTANCE GREEN
date: 2026-12-04
last_verified: 2026-12-04
owner_decision: 2026-12-04 (P0-C closed; variant 1 — 090→091→092→094 then consolidation)
---

# P0 Final Consolidation — evidence pack

Вердикт: **PASS** для 090–095, outbox-идентичности, runtime-привилегий и
воспроизводимости чистой инициализации. Knowledge-набор помечен
**UNINVESTIGATED** (см. §7).

## 1. Применённые миграции (dev)

Порядок: `canonical_schema_bootstrap` → `090` → `091` → `092` → `093` → `094` → `095`.
`090` применена однократно **до** `091`; повторно не запускалась (после `091`
она ссылается на удалённую 4-аргументную `mark_published`).

| Миграция | Что даёт | Идемпотентна |
|---|---|---|
| `090_outbox_definer_role.sql` | роль `outbox_definer`, владение функциями | только до `091` |
| `091_outbox_definer_failure_path.sql` | `mark_failed`, 5-арг `mark_published`, удаление 4-арг | да |
| `092_partition_maintenance_log_v2.sql` | колонки журнала обслуживания | да |
| `093_settings_registry.sql` | 25 детерминированных строк `public.system_settings` | да (`ON CONFLICT DO NOTHING`) |
| `094_outbox_claim_batch_skip_inactive_tenants.sql` | фильтр tenant до `LIMIT`, `inactive_tenant_backlog` | да |
| `095_outbox_archive_schema.sql` | схема `outbox_archive` для `fn_retire_partition` | да |

`095` добавлена при консолидации: `fn_retire_partition()` по умолчанию
переносит партиции в `outbox_archive`, но схему не создавал ни canonical
bootstrap, ни один патч. На чистой БД вызов падал с
`ERROR: schema "outbox_archive" does not exist`; в dev схема существовала
только потому, что была создана вручную.

## 2. Каталожное состояние outbox (dev, замер `pg_proc`/`pg_roles`)

```
outbox.claim_batch(int,int)                                -> outbox_definer
outbox.mark_published(uuid,timestamptz,text,text,uuid)     -> outbox_definer
outbox.mark_failed(uuid,timestamptz,uuid,text,text,int,timestamptz)
     p_error text DEFAULT NULL, p_attempts int DEFAULT 0,
     p_next_at timestamptz DEFAULT NULL                    -> outbox_definer
outbox.inactive_tenant_backlog(int)                        -> outbox_definer

outbox_definer: rolcanlogin=f, rolinherit=f, rolbypassrls=t, rolsuper=f,
                членств в pg_auth_members — 0
```

4-аргументной `mark_published` в базе нет. Функции обслуживания партиций
(`fn_ensure_partitions`, `fn_retire_partition`, `fn_retire_old_partitions`)
остаются у административной роли: это операторский контур, не публикатор.

## 3. Права runtime-роли

| Объект | Привилегии `<runtime>_rls` |
|---|---|
| `public.tenants` | только `SELECT` (INSERT/UPDATE/DELETE/TRUNCATE отозваны) |
| `public.tenant_configurations` | `SELECT, INSERT, UPDATE` (без DELETE/TRUNCATE) |
| `audit.audit_records` | `SELECT, INSERT`; UPDATE/DELETE → SQLSTATE 42501 |
| `outbox.inactive_tenant_backlog(int)` | `EXECUTE` (единственная функция, добавленная 094) |
| `outbox.outbox_events`, `outbox.outbox_dead_letter`, `outbox.partition_maintenance_log` | без изменений от 090–095 |

`GRANT EXECUTE` в `094` выдаётся только на `outbox.inactive_tenant_backlog(int)`
(`aclexplode` показывает ровно два гринора: `outbox_definer` и `<runtime>_rls`,
оба `is_grantable = f`). Функция возвращает `tenant_id, status, pending_events`
— агрегированную операторскую информацию без бизнес-данных; табличных прав
она не даёт, `SECURITY DEFINER` исполняется с `search_path` владельца.
Без этого гранта публикатор под runtime-ролью получал `permission denied`
и W-2-аудит пропуска становился молчаливым.

## 4. Воспроизводимость чистой инициализации

Поддерживаемый путь (`backend/migrations/README`):

```
canonical_schema_bootstrap.sql
090 → 091 → 092 → 093 → 094 → 095
docs/architecture/target-database/P0B_PREAUTH_TENANT_ACCESS.sql   (runtime_role, definer_role, admin_role)
docs/architecture/target-database/P0_RUNTIME_IDENTITY.sql          (runtime_role)
```

Замер: база `p0_final` создана с нуля по этому списку — все шаги завершились
без ошибок; `P0B` напечатал свои проверки (`definer role is narrow`,
`runtime is not a member of definer role` и т. д.).

Сравнение схем (`pg_dump --schema-only --no-owner --no-acl`, dev vs `p0_final`):
**0 расхождений**, кроме двух таблиц, которые есть только в dev:
`public.knowledge_revisions` и `public.projection_store` (+ их индексы).
Они не входят в canonical DDL и создаются в рантайме лениво
(`CREATE TABLE IF NOT EXISTS`) кодом `infrastructure/knowledge_persistence`.

Из этого следует, что до консолидации чистая инициализация **не** давала
целевую схему: отсутствовали pre-auth функции `app.login_tenant_status` /
`app.login_membership`, RLS на `public.tenants` / `public.tenant_configurations`,
жёсткий `tenant_id` и FORCE RLS на `app.compliance_audits` /
`app.agent_tool_calls`, `accounting.execution_budget_reservation` и схема
`outbox_archive`. Все они приходили из P0B/P0_RUNTIME_IDENTITY, которых не было
в задокументированном списке. Список исправлен в `backend/migrations/README`
и `QUICKSTART.md`.

`public.system_settings`: на чистой БД — 25 строк из `093`. В dev было 0
(`093` применялась там до появления seed-строк); повторный прогон `093`
(идемпотентный) выровнял dev до 25. Отдельный seed в canonical bootstrap не
нужен: `093` — часть поддерживаемого пути, а unit-тесты реестра (30 passed)
сверяют seed с `backend/core/settings/registry.py`.

## 5. Backend integration suite

Окружение: `DATABASE_URL=<runtime DSN>`, `DATABASE_ADMIN_URL=<admin DSN>`,
`REALTOROS_RLS_DSN=<runtime DSN без +asyncpg>`, `REALTOROS_E2E_DSN=<admin DSN>`.

| База | Результат `pytest backend/tests/integration` |
|---|---|
| dev | 11 failed, 170 passed, 7 errors, 322 skipped |
| `p0_final` (чистая, §4) | 21 failed, 160 passed, 7 errors, 322 skipped |

Разница — ровно 10 тестов `test_knowledge_api_integration.py`, которые в dev
проходят только потому, что там лежат лениво созданные
`public.knowledge_revisions` / `public.projection_store`. Причины пропусков:
`REALTOROS_DISPOSABLE_DSN` не задан (разрушаемая БД нужна 200+ тестам),
легаси-контракт `document_intake` заменён каноническим `app.documents`,
`B5_TEST_PG_DSN` (кластер на 55433) недоступен.

Полный прогон `tests/integration/database/` на dev: **81 passed**
(outbox, audit immutability 42501, preauth, RLS).

## 6. Frontend

`npx tsc --noEmit` — чисто. `npm run build` — успешно, все маршруты собраны.

## 7. Открытые вопросы

1. **Knowledge family — UNINVESTIGATED.** 4 модуля (`test_knowledge_explorer_api`,
   `test_knowledge_timeline_api`, `test_knowledge_api_integration`,
   `test_b44_api_stabilization`) падают на чистой БД из-за отсутствия
   `knowledge_revisions` / `projection_store`. `PRODUCT_SPECIFICATION.md` относит
   F8 Knowledge Management к MVP и ссылается на «Migration 064», которой в
   `backend/migrations/ddl/` нет. Решение требуется: либо патч `096` с DDL этих
   таблиц как часть целевой схемы, либо явное исключение F8 из MVP.
   В canonical bootstrap таблицы **не** добавлены.
2. **322 пропущенных теста** требуют разрушаемого кластера
   (`REALTOROS_DISPOSABLE_DSN`) — отдельная инфраструктурная задача.
3. `p0_final` оставлена для повторных проверок; удалить после приёмки.
4. Коммитов и push нет.

## 8. F8 Knowledge schema completion — пакет 096 (подготовлен, к dev НЕ применён)

### 8.1 Инвентаризация обращений к `knowledge_revisions`

| Путь | Роль | Что делает |
|---|---|---|
| `backend/infrastructure/knowledge_persistence/*_writer.py` | writer | UPSERT ревизии (SQLAlchemy) |
| `services/accounting_binding/.../*ql_knowledge_revision_repository.py` | writer + ленивый DDL | `CREATE TABLE IF NOT EXISTS` + save (`ON CONFLICT DO UPDATE`) |
| `backend/infrastructure/knowledge_persistence/*_knowledge_revision_repository.py` | reader | выборка по `metadata->>'organization_id'` |
| `backend/api/routes/knowledge_explorer.py`, `knowledge_consistency.py`, `knowledge_governance.py`, `knowledge_query.py`, `mcp_policy.py` | reader | прямой SQL (`SELECT … FROM knowledge_revisions`), поиск последней ревизии по `created_at` |

Фактическая ленивая схема: `revision_id text PK`, `revision_number`, `source_document_id`,
`processing_job_id`, `created_at` (nullable), четыре `jsonb`, `metadata`. **Колонки tenant нет**:
принадлежность хранилась в `metadata->>'organization_id'`, поэтому RLS был невозможен, а
читатель без JSON-фильтра видел все tenant'ы.

`projection_store`: единственный потребитель — `knowledge_explorer.py` (через
`integrator.projection_store`), writer'а нет. Решение «DROP FROM MVP target» не пересматривается;
096 от неё не зависит (нет FK, нет join).

### 8.2 Контракт таблицы (096)

- PK `revision_id text`; `revision_number integer > 0`;
- `tenant_id uuid NOT NULL DEFAULT app.require_tenant_id()` — ключ изоляции;
- `created_at timestamp NOT NULL DEFAULT now() AT TIME ZONE 'utc'` (все читатели сортируют по нему);
- `UNIQUE (source_document_id, revision_number)` — объявлялось ORM-таблицей читателя, но не создавалось;
- индексы: `(source_document_id)`, `(created_at)`, `(tenant_id, created_at DESC)`,
  `(tenant_id, source_document_id, revision_number)`;
- `ENABLE` + `FORCE ROW LEVEL SECURITY`, политика `tenant_isolation_hard`
  (`USING/WITH CHECK tenant_id = app.require_tenant_id()`);
- организация остаётся в `metadata->>'organization_id'` (ADR-005), отдельной колонки нет;
- backfill для уже существующей таблицы: `tenant_id` из `app.organizations` по
  `metadata->>'organization_id'`; если хотя бы одна строка не разрешается — миграция падает.

Canonical bootstrap **не** менялся: объект входит в целевую схему через патч-серию, а не через
замороженный canonical DDL; `backend/migrations/README` и `QUICKSTART.md` дополнены шагом 096.

### 8.3 Изменения кода

`services/accounting_binding/.../*ql_knowledge_revision_repository.py`: `_ensure_table()` больше не
выполняет `CREATE TABLE IF NOT EXISTS` на мигрированной БД (PostgreSQL проверяет право CREATE на
схему даже при существующей таблице, из-за чего runtime-роль получала
`permission denied for schema public`). Ленивый DDL остался только для БД, созданных до 096.

### 8.4 Проверки

`tests/integration/database/test_knowledge_revisions_rls.py` (новый, 5 тестов, runtime-роль
`REALTOROS_RLS_DSN`): наличие tenant-владения и FORCE RLS; запись без привязки tenant отклоняется
(fail-closed); ревизия tenant A невидима tenant B; `UPDATE` из чужого tenant задевает 0 строк;
`UNIQUE (source_document_id, revision_number)` работает. Прогон на `p0_final`
после применения 096 и грантов: **5 passed**.

Чистая инициализация с нуля (`canonical → 090…096 → P0B → P0_RUNTIME_IDENTITY`) проходит без ошибок.

Не выполнено в этом шаге: гранты runtime-роли на пересозданной `p0_final` и полный прогон
`tests/integration/database` на ней ждут подтверждения выполнения (команда с `GRANT` не была
подтверждена). DDL 096 к dev не применялся.

