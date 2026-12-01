# Шаг A — инвентаризация «что уже сделано» (2026-11-30)

Метод: срез репозитория `realtoros/` на ветке `opus/p0-6-green-suites`, HEAD `06da2f8`,
рабочее дерево с незакоммиченными правками предыдущих циклов (не тронуты).
Каждое утверждение ниже — с доказательством в коде. Что не проверялось — в §5.

Статусы: `WORKING` / `PARTIAL` / `STUB` / `ABSENT` / `NOT VERIFIED`.

## 1. Что работает

| Область | Статус | Доказательство |
|---|---|---|
| Auth, tenant, организации | WORKING | `public.tenants/users/organization_members` в canonical bootstrap; `backend/api/routes/auth.py`; тест `tests/integration/f2/test_login_tenant_mint.py` |
| Создание сделки | WORKING | `backend/api/routes/deals_v2.py`, `backend/application/deal_application_service.py`; writes в `app.deals` |
| Клиенты, объекты | WORKING | `backend/api/clients.py`, `backend/api/properties.py` (tenant-предикат в SQL) |
| Outbox: claim/mark | WORKING | `backend/platform/database/postgres_publisher.py`; миграция `091_outbox_definer_failure_path.sql` |
| Бухгалтерия: 6 модулей | WORKING, но на своей схеме `accounting.*` | `backend/api/router.py:29-34`; код `backend/accounting/**` (84 файла); DDL `backend/accounting/ddl/accounting_full_schema.sql`. Canonical bootstrap этой схемы не содержит |
| Ledger/отчёты — реальные данные | WORKING | `backend/accounting/ledger/api/routes.py` через `get_pool()` и `PostingEngine`, не моки; `report/routes.py` — generate/validate/audit/approve/submit/hash |
| Документы: приём и разбор | WORKING | роуты `uploads`, `processing`, `documents`, `deal_documents`, `promote_to_deal`, `deal_resolution` (`backend/api/router.py:13,25,26,38`) |
| Задачи, SLA, лиды, поиск | WORKING | `backend/api/routes/{tasks,sla,leads,search,notifications}.py` |
| UI-страницы | PARTIAL | реальные `frontend/app/{deals,clients,properties,documents,imports,accounting,ledger,reports}` на API; `frontend/app/page.tsx` — статичная сетка ссылок |

## 2. Что сломано или не сходится (подтверждено)

1. **DEF-P06F-OUTBOX-MAINT-001** — `fn_retire_partition` не совместима с таблицей
   `partition_maintenance_log`. Вариант B реализован, но найден четвёртый блокер:
   `action VARCHAR(16)` не вмещает `'DETACH_AND_RELOCATE'` (19 символов), SQLSTATE 22001.
   Ждёт решения Owner Q2.
2. **Две бухгалтерии в одном репозитории.** Модуль `backend/accounting/**` пишет и читает
   схему `accounting.*` (`accounting_event`, `ledger_entry`, `report_draft`, `tax_period`,
   `tax_assignment` — 66 имён), которой **нет** в canonical bootstrap. При этом в canonical
   есть собственные денежные таблицы `app.ledger_entries`, `app.posting_legs`,
   `app.chart_of_accounts`, `app.tax_regimes`, но они живут только как ORM-модели
   (`backend/domains/accounting/models.py:13`) и сервисным кодом не используются.
   Следствие: «бухгалтерские сводки и отчёты» работают на параллельной схеме, а не на
   канонической модели организации.
3. **Дубль пути «документ → сделка».** Живой роут
   `POST /api/v1/documents/{id}/promote-to-deal` (`backend/api/routes/documents.py:298`)
   идёт в `DocumentService.promote_to_deal`, который работает с `app.documents`
   (`backend/application/document_service.py:469-470`) — корректно.
   Но рядом живёт вторая реализация `DealApplicationService.promote_to_deal`
   (`backend/application/deal_application_service.py:604`) через ORM-модель
   `Document` с `__tablename__ = "documents"` без схемы (`backend/models/document.py:12-13`),
   плюс немонтированный роут `backend/api/routes/promote_to_deal.py:275`
   (`INSERT INTO public.documents`). На чистой canonical БД `search_path` = `"$user", public`,
   и `to_regclass('documents')` → NULL: эта ветка даёт `relation does not exist`.
   Сейчас она достижима только из тестов, то есть это архитектурный дубль, а не рабочий путь.
4. **Два контура доступа к данным.** Бухгалтерия ходит через собственный `asyncpg`-пул
   (`backend/accounting/db/pool.py`), приложение — через SQLAlchemy/`app.*`.
   DSN один (`backend.config.settings.DATABASE_URL`), схема — разная (§2.2).

## 3. Чего нет для «помощника организации»

| Нужно | Сейчас |
|---|---|
| Консолидированный экран организации (сделки + клиенты + деньги + просрочки) | ABSENT: дашборд — сетка ссылок (`frontend/app/page.tsx`) |
| Движение сделки по стадиям | ABSENT: граф переходов не утверждён, `advance_stage()` запрещает всё (ADR по жизненному циклу) |
| Отчёт «по сделке/агенту/периоду» в UI | PARTIAL: отчёты бухгалтерии есть, связки «сделка → отчёт» в UI не видно |
| Сквозной e2e «документ → проводка → отчёт» на canonical bootstrap | NOT VERIFIED: тесты `backend/tests/integration/test_m5_document_upload_promote.py` (17 шт.) в этой сессии пропущены — нужен `REALTOROS_DISPOSABLE_DSN` на временный кластер |
| Воспроизводимость RLS-грантов | PARTIAL: гранты для `realtoros_rls` выдавались вручную, в bootstrap их нет |

## 4. Известный технический долг

- 5 предсуществующих падений в `backend/tests/unit/test_deal_application_service.py`
  (`docs/project_status.md`).
- Незакоммиченные правки предыдущих циклов (15+ файлов) — сохраняются, не откатываются.

## 5. Не проверено (честно)

- Реальный рабочий сервер: OCR/распознавание заявлены как работающие — принимаю как
  данность, доступа к серверу не использовал.
- Совпадение DSN бухгалтерии и приложения измерено: DSN один и тот же
  (`backend/accounting/db/__init__.py` — «DSN sourced exclusively from
  backend.config.settings.DATABASE_URL»), различаются схемы, см. §2.2.
- Canonical-тесты документов запускались на `co6_maint_v1`: 17 skipped, причина
  `REALTOROS_DISPOSABLE_DSN is not set (disposable PostgreSQL required)`.
  Временный кластер под них в этой сессии не поднимался.
- `to_regclass('documents')` на canonical БД = NULL, `app.documents` существует
  (проверено запросом к `co6_maint_v1`).
- UI в браузере на текущем дереве — не рендерил.
- Полный прогон тестов в этой сессии не повторялся; цифры прошлых прогонов не переношу.

## 6. Вопросы Owner (с рекомендуемым ответом)

| # | Вопрос | Рекомендую | Что меняется |
|---|---|---|---|
| Q1 | Считать `app.*` из canonical bootstrap единственной схемой, а бухгалтерский пул — подключать к ней же? | Да, сначала замерить, потом свести | определяет объём B-PLAN |
| Q2 | Разрешить в dev миграцию из §2.1, включая `action VARCHAR(32)`? | Да, dev-only, отдельным CR | closure DEF-001 |
| Q3 | Работать только по репозиторию или сверить с рабочим сервером (SSH/БД)? | По репозиторию; сервер — эталон OCR | нужен доступ, иначе не нужен |
| Q4 | Утвердить минимальный граф стадий сделки в этом цикле? | Да, 4–5 стадий | без него сделки не двигаются |
| Q5 | Что первым для ручного тестирования: сквозной путь документа или сводный дашборд? | Сквозной путь | порядок C-1/C-2 |
| Q6 | Коммиты: по-прежнему только по отдельному разрешению? | Да | ритм работы |
