# Цикл P1.0 — «Помощник организации после OCR»

Состояние доски. Обновляется R0 после каждого гейта. Хронология — ниже,
актуальные значения — в таблице.

## Текущий цикл

| Поле | Значение |
|---|---|
| Цикл | P1.0 — консолидация после OCR, подготовка к ручному тестированию |
| Шаг | P-2.3 (settings) и P-2.5 (скрипт автоматизации) — `ITEM-DONE`; P-4/P-5 `VERIFIED` |
| Гейт | P-1 `ITEM-DONE`; P-3/P-4/P-5 `VERIFIED`; P-2.3/P-2.5 `ITEM-DONE` |
| Следующий | P-2.4 — досведение retention (audit/documents/session) в код; затем P-2.6 флаг accounting |
| Блокеры | `blk-p1-financial-ddl-freeze` (ADR-056 + Q1–Q5); `blk-settings-grants` (вариант 1/2/3); B-1…B-5 в `BLOCKERS_DETAILED_20261201.md` |

## Очередь

| ID | Пункт | Роль | Гейт | Доказательство |
|---|---|---|---|---|
| A-1 | Инвентаризация: что уже сделано | R0 | `A-DONE` | `INVENTORY_A_20261130.md` |
| B-1 | План доделки до ручного тестирования | R1 | `B-PLAN` | `PLAN_P1.0.md` |
| P-1 | Агрегат `GET /api/v1/dashboard/overview` | R3+R6 | `ITEM-DONE` | `backend/api/routes/dashboard.py` |
| P-3 | Экран дашборда на реальных данных | R6 | `VERIFIED` | `frontend/app/page.tsx`, браузер 390/1440 |
| P-4 | Изоляция дашборда, негатив второго тенанта | R4 | `VERIFIED` | `VERIFY_P-4.md` |
| P-5 | Минимальный граф стадий сделки | R1+R6 | `VERIFIED` | `VERIFY_P-5.md` |
| C-3 | DEF-P06F-OUTBOX-MAINT-001 (retire outbox) | R8 | `BLOCKED` | `092_partition_maintenance_log_v2.sql`, 5 passed |
| P-2.1 | Инвентарь accounting-модулей | R3 | `ITEM-DONE` | `WORK_ORDER_P2.0.md` §2 |
| P-2.2 | ADR-058: изоляция accounting и company mapping | R1 | `APPROVED-PENDING-OWNER` | `docs/adr/ADR-058-*.md` |
| P-6 | Видимость дашборда по ролям; организация = юрлицо | R3+R6 | `ITEM-DONE` | `ADR-059`, `test_dashboard_role_scope.py` |
| P-2.3 | Настройки и сроки хранения в `public.system_settings` | R3 | `ITEM-DONE` | `093_settings_registry.sql`, `backend/core/settings/`, 17 passed |
| P-2.5 | Скрипт проверки автоматизации (решение 11) | R3 | `ITEM-DONE` | `backend/scripts/run_automation_check.py`, dry-run/apply на `co6_settings` |

## Хронология

- **2026-12-01** — P-6: решение Owner «одна организация = одно юрлицо»
  (`ADR-059`). Ограничение `uq_organizations_tenant` сохраняется, DDL не менялся.
  Дашборд ограничен ролью: `admin`/`manager`/`viewer` — организация,
  `agent` — только свои строки, неизвестный код — узкий доступ. Ответ отдаёт
  `scope`, экран показывает подпись для агента. Тест
  `tests/integration/app/test_dashboard_role_scope.py` (два агента в одном
  тенанте): Mode 1 и Mode 2 — 3 passed каждая на `co6_role1`.
- **2026-12-01** — P-1 реализован: `GET /api/v1/dashboard/overview`
  (`backend/api/routes/dashboard.py`, смонтирован `backend/api/router.py:85`).
  Агрегат по `app.deals/clients/tasks/deal_slas/documents`, tenant-предикат в SQL,
  RLS-binding внутри транзакции. Денежный блок — временно `available: false`
  (решение Owner: заглушка допустима, в рабочем дашборде нужны все цифры).
  Тест `tests/integration/app/test_dashboard_overview.py`: 6 passed вместе с outbox,
  проверена изоляция двух тенантов, БД после прогона чистая.
- **2026-11-30** — B-1: план `PLAN_P1.0.md` (R1). Порядок: P-1 агрегат
  `/api/v1/dashboard/overview` → P-3 экран → P-4 верификация → P-5 граф стадий → P-2 деньги.
  Зафиксировано: `GET /dashboard` в `sprint7b.py:20` — заглушка, роутер не смонтирован,
  `backend/services/executive_services.py:45-93` без обращений к БД.
- **2026-11-30** — решения Owner по Q2/Q4/Q5: миграция 092 с `action VARCHAR(32)` разрешена
  dev-only; граф стадий сделки 4–5 (вперёд) утверждён; первым к ручному тестированию —
  сводный дашборд. Q1 проверен замером: DSN один, схема разная.
- **2026-11-30** — C-3: `092_partition_maintenance_log_v2.sql` дополнен расширением
  `action` до VARCHAR(32); применён на чистой БД `co6_maint_v2` (bootstrap + 091 + 092
  дважды, идемпотентно), тесты retire — 5 passed. Гейт `ITEM-DONE`, ждёт R1.
- **2026-11-30** — замер бухгалтерии: код обращается к 41 таблице `accounting.*`,
  `backend/accounting/ddl/accounting_full_schema.sql` создаёт 20; 33 из 41 в DDL нет —
  схему нельзя воспроизвести из репозитория. Эмпирическая проверка применения DDL
  не выполнена (команда осталась без подтверждения).

- **2026-11-30** — создан пакет ролей `docs/agents/` (R0–R8) по заданию Owner.
  Модель: оператор → инвентаризация (A) → план архитектора (B) → исполнение по
  пунктам с проверкой до `APPROVED` (C).
- **2026-11-30** — шаг A выполнен в объёме «срез репозитория»: см.
  `INVENTORY_A_20261130.md`. Глубина по каждому домену ограничена: заявлено, что
  проверено, и что нет.
- **2026-11-30** — доменные разделы инвентаризации (бухгалтерия, сделки/клиенты,
  документы после OCR) доведены до проверки кодом и запросами к чистой canonical БД.
  Исправлены два предварительных вывода: живой promote документа использует
  `app.documents` и корректен; разрыв не в нём, а в существовании параллельной схемы
  `accounting.*` и мёртвого дубля promote. Прогоны: outbox maintenance — 5 passed;
  `backend/tests/unit -k "document or promote or accounting"` — 241 passed.
- **2026-12-01** — P-3: стартовая страница `frontend/app/page.tsx` переведена на
  `GET /api/v1/dashboard/overview` вместо статичной сетки ссылок; добавлен
  `endpoints.dashboardOverview`. Состояния: загрузка, ошибка (401/403 → вход),
  пусто по стадиям, «Данные бухгалтерии пока недоступны» + техническая причина
  в `<details>`, стоимость сделок из `app.deals` показывается всегда.
  Проверки: `npx tsc --noEmit` — успех; браузер 390 и 1440 при живом backend на
  `co6_maint_v2` (`backend/scripts/seed_dev.py`) — 0 обрезанного текста,
  нет горизонтального переполнения, нет ошибок страницы/консоли; клик «Обновить»
  отрабатывает. Гейт `ITEM-DONE`, ждёт R1.
- **2026-12-01** — открытая находка вёрстки (не P-3): `Sidebar` фиксированно `w-56`
  на всех ширинах, поэтому на 390 px контенту остаётся ~166 px. На дашборде колонка
  скрыта до `md`, остальные страницы (`/clients`, `/deals`) на телефоне по-прежнему
  сжаты; нужен общий мобильный шелл — отдельным пунктом.
- **2026-12-01** — P-4: негативный сценарий второго тенанта в
  `tests/integration/app/test_dashboard_overview.py` (тенант A 2 сделки/1.5M,
  тенант B 5 сделок/9M и другой набор стадий; запрос от каждого видит только своё).
  CO-6: Mode 1 (привилегированный DSN + RLS DSN) — 167 passed; Mode 2
  (`DATABASE_URL` = `realtoros_rls`) — 160 passed, 7 skipped (все 7 —
  механизм-тесты 42501, проходят в Mode 1). Каждая БД собиралась заново
  из canonical bootstrap + 090 + 091 + 092 и прогонялась один раз: повторный
  прогон на той же БД ломает `test_outbox_partitions_exist` и
  `test_ensure_partitions_*`, потому что retire-тест удаляет текущие партиции.
- **2026-12-01** — P-5: в `backend/domains/deal/models.py` заполнен
  `APPROVED_STAGE_TRANSITIONS` — одна цепочка `INITIATION -> VERIFICATION ->
  MORTGAGE -> REGISTRATION -> CLOSING -> COMPLETED -> ARCHIVED`, плюс
  `CANCELLED` из любой рабочей стадии; пропуски, назад и выход из `ARCHIVED`
  отклоняются. Тесты переведены на новый контракт (домен, application service,
  `POST /advance-stage`, `PATCH /status`, tenant scope). Найдено и исправлено:
  под NOBYPASSRLS `advance_status()` коммитил свою транзакцию, а
  `app.bind_session` ставит transaction-local GUC — INSERT в outbox падал на
  `tenant_isolation_hard`. Фикс: повторный `bind_sqlalchemy_session` перед
  постановкой события (`backend/api/deals.py`).
- **2026-12-01** — открыто после P-5: жизненный путь стадии идёт двумя
  входами — `PATCH /deals/{id}/status` (ORM-путь, `advance_status`) и
  `POST /deals/{id}/advance-stage` (доменный агрегат). Оба теперь подчиняются
  графу, но версии/сайд-эффекты у них разные; свести к одному входу — отдельный
  пункт. Нужен Antigravity review по P-4/P-5 перед ручным тестированием.
- **2026-12-01** — P-4 и P-5 закрыты (`CLOSED`, gate `ITEM-DONE`), отчёты
  `docs/agents/board/VERIFY_P-4.md` и `VERIFY_P-5.md`. Строгое ревью P-5 нашло
  три дефекта, все исправлены: (1) под NOBYPASSRLS одобренный переход падал 500
  на INSERT в outbox — повторный `bind_sqlalchemy_session` после коммита
  `advance_status`; (2) `allowed_next` всегда пустой — теперь следующие стадии
  графа; (3) `PATCH /status` не бампил `version` и не писал `updated_at/updated_by`
  — приведено к контракту, `updated_by` из доверенного `user_id`, не из `body.actor`.
  Проверки после правок: Mode 1 — 167 passed; Mode 2 — 160 passed, 7 skipped;
  `backend/tests/unit` — 3077 passed, 11 skipped.
- **2026-12-01** — открыто: два входа смены стадии (`PATCH /status`
  и `POST /advance-stage`) — свести к одному пунктом `p1-0-single-stage-entry`;
  Antigravity review по P-4/P-5 не проводился, решение за Owner.
- **2026-12-01** — P45-IR-01…10 применены (`69c45b4`): один вход смены стадии с
  атомарной записью Deal+Outbox, tenant-предикат во всех workflow-маршрутах,
  единое правило `tid` ↔ membership, dashboard won/lost по `actual_closing_date`,
  bounded `asyncpg`-пул с закрытием в shutdown, login под NOBYPASSRLS, покрытие
  `xml_nested_block`. IR-06 остался отдельным дефектом bootstrap.
- **2026-12-01** — исправлена тестовая изоляция (`a956fce`): `_deal_seed.py`
  строит email из полного `user_id.hex`; maintenance-тесты больше не коммитят
  изменения свипера и возвращают bootstrap-партиции. Приёмка на чистых БД
  `p45ver_a`/`p45ver_b` — Mode 1: 24 passed, Mode 2: 19 passed / 5 skipped.
- **2026-12-01** — независимый verdict по `a956fce`: **VERIFIED** (9 пунктов
  приёмки, 4 docstring-файла вне коммита). P-4/P-5 закрыты как `VERIFIED`
  (`14a7bc2`), свидетельства `ev-p1-0-p45-independent-verdict-a956fce-20261201`
  и `ev-p1-0-p45-acceptance-a956fce-20261201`; `blk-p45-independent-verdict` закрыт.
- **2026-12-01** — повторная проверка после закрытия: БД `p45rev_a`/`p45rev_b`
  собраны заново из canonical bootstrap + 090/091/092; Mode 1 — 177 passed,
  Mode 2 — 170 passed / 7 skipped (те же механизм-тесты 42501), unit —
  3102 passed / 11 skipped. Четыре файла с docstring проверены: описания
  соответствуют поведению, их unit-тесты зелёные.

- **2026-12-01** — P-2.3: настройки и сроки хранения вынесены в канонические
  таблицы. Реестр `backend/core/settings/registry.py` (25 ключей), миграция
  `093_settings_registry.sql` (только INSERT), API `GET/PUT
  /api/v1/platform/settings` + `/registry` + `/domains` (чтение admin/manager,
  запись admin), dedup-свипер и CLI реконсилера читают сроки из БД.
  Приёмка на `co6_settings` (bootstrap + 093): 17 passed; targeted unit —
  125 passed. Открыт `blk-settings-grants`: у `realtoros_rls` нет SELECT на
  settings-таблицы, нужен выбор варианта 1/2/3.
- **2026-12-01** — P-2.5: `backend/scripts/run_automation_check.py` — ручной
  прогон того, что запускала бы автоматизация (settings, schema, partitions,
  dedup, retire, reconciler). Флаги автоматизации OFF; `--apply` на
  production-подобном DSN отклоняется. Проверено: dry-run и `--apply` на
  `co6_settings` (RESULT: OK), БД без canonical схемы — exit 1, unit — 7 passed.
- **2026-12-01** — план P-2 и подробные блокеры: `PLAN_P2_IMPLEMENTATION_20261201.md`,
  `BLOCKERS_DETAILED_20261201.md` (B-1…B-5 с комментариями и критериями закрытия);
  в Project Memory заведены задачи `p2-3`…`p2-10`, блокер `blk-settings-grants`,
  свидетельство `ev-p2-3-settings-20261201`.
