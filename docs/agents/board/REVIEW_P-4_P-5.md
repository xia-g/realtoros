# Независимое ревью P-4 / P-5 — P1.0

| Поле | Значение |
|---|---|
| Пункты | `P-4` (tenant-скоуп сделок), `P-5` (утверждённый граф стадий) |
| Ветка | `opus/p0-6-green-suites` |
| Диапазон | `06da2f8..e973ca1` (коммиты `d54956d`, `b0e69ff`, `4a48260`, `badc012`, `e973ca1`) |
| HEAD на момент ревью | `e973ca1ca3b368ab69de6d83cafe1416f4b457a9` |
| Дата | 2026-12-01 |
| Ревьюер | Antigravity (Independent Principal Architect / Acceptance Authority) |
| Режим | read-only: исходники, DDL и тесты не менялись; коммитов нет |
| Вердикт | **FAIL** — 2 Critical, 4 Major, 4 Minor |

---

## 1. Project Position

- Фаза: P1.0, пункты P-4 и P-5 (закрытие blocker `p0-6-g-deal-lifecycle-transitions`).
- Утверждённый baseline: `06da2f8` (CO-4 branch B). Ревьюируемое состояние: `e973ca1`.
- `git status` до ревью содержал только мои прошлые артефакты P0.6-F и записи Project Memory; исходники чисты. Ничего не откатывалось и не коммитилось.
- Project Memory: MCP-неймспейс `realtoros` в этой сессии недоступен (инструменты `pm_*` не зарегистрированы). Синхронизация выполнена прямой правкой JSON; пробел зафиксирован в §8.

## 2. Task Objective

Проверить по `docs/agents/board/REVIEW_BRIEF_P1.0_P4_P5.md`:

1. `APPROVED_STAGE_TRANSITIONS` и его применение в `PATCH /deals/{id}/status`.
2. Tenant-скоуп чтения и смены стадии (CO-3) на deployed-пути.
3. Дашборд `GET /api/v1/dashboard/overview` (tenant-предикат, семантика won/lost, денежная заглушка).
4. Не ослаблены ли тесты; воспроизводимы ли заявленные прогоны.
5. Четыре docstring-правки: если тест и документация расходились — сказать, кто прав.
6. Ответить на четыре открытых вопроса брифа.

## 3. Architecture Alignment

- **RP-003 / RP-006**: единая модель сделки и жизненный цикл — граф стадий должен быть один на колонку `app.deals.deal_stage`/`deals.status`.
- **RP-012 / RP-013**: смена стадии — чувствительная операция; аудит-атрибуция (`updated_by`) обязана быть доверенной.
- **RP-017**: tenant-изоляция; предикат должен быть в SQL, а не только в RLS-политике (CO-3).
- **RP-018**: трассируемость — событие `DEAL_STAGE_ADVANCED` обязано существовать для каждого перехода.
- ADR-042 (`DealLifecycleService`) и P-5 (`APPROVED_STAGE_TRANSITIONS`) описывают **одну и ту же** колонку `deals.status` двумя разными графами — это архитектурное противоречие, см. P45-IR-02.

## 4. Execution / Review

Проверено по фактическим артефактам, не по выводам Hermes:

- Диф `06da2f8..e973ca1` по `backend/domains/deal/models.py`, `backend/application/deal_application_service.py`, `backend/api/deals.py`, `backend/models/deal.py`, `backend/api/routes/dashboard.py`, `backend/api/dependencies.py`, `backend/api/routes/auth.py`, `backend/api/clients.py`, `backend/api/properties.py`, `backend/migrations/ddl/092_*.sql`, `frontend/app/page.tsx`, `frontend/lib/api-client.ts`.
- Сверка колонок с `backend/migrations/ddl/canonical_schema_bootstrap.sql`: `app.deal_slas.tenant_id/status/breached_at`, `app.documents.lifecycle_state`, `app.tasks.status/due_date`, `app.organizations` (нет `is_deleted`, есть `deleted_at`), `outbox.partition_maintenance_log` (`action VARCHAR(16)`, `row_count NOT NULL`, `performed_at/by`).
- Четыре живых probe на БД `p1_review_20261201`, собранной из canonical bootstrap + `092`, роль `realtoros` (NOSUPERUSER, NOBYPASSRLS):
  1. login → claims → 4 tenant-эндпоинта;
  2. multi-org login + `X-Organization-ID`;
  3. `tid=A` + `X-Organization-ID=B` (форма Mode 1) по 4 эндпоинтам;
  4. принудительный отказ вставки outbox-события после смены стадии.
- Целевой прогон: `tests/integration/app/test_dashboard_overview.py`, `tests/integration/f2/test_deal_tenant_scope.py`, `tests/integration/f2/test_login_tenant_mint.py`, `tests/integration/f2/test_deployed_api_persistence.py`, `tests/target/test_domain_aggregates.py` — exit 0.
- Полный `tests/target tests/integration` на свежей БД — 147 passed, 9 failed, 4 errors, 7 skipped. Все 13 — среда, не код: `CREATE EXTENSION vector` требует superuser (роль `realtoros` его не имеет), а мой `REALTOROS_RLS_DSN` был синхронным (`psycopg2` не async). Заявленные 160+7 не воспроизведены буквально, но арифметика сходится: 147 + 13 = 160 не-skipped.

## 5. Verification Evidence

| # | Проверка | Результат |
|---|---|---|
| E1 | `git rev-parse HEAD` | `e973ca1ca3b368ab69de6d83cafe1416f4b457a9` |
| E2 | `python -m pytest` целевого набора (свежая БД) | exit 0 |
| E3 | Полный набор, Mode 2 (свежая БД) | 147 passed, 9 failed, 4 errors, 7 skipped; причины — `vector`/`psycopg2` |
| E4 | Probe 1: login на NOBYPASSRLS | `200`, claims `['email','exp','role','sub']`, `tid present: False` |
| E5 | Probe 1: дашборд, сделки `COMPLETED 1000, ARCHIVED 2000, CANCELLED 3000, ARCHIVED 4000` | `won={count:1,amount:1000}`, `lost={count:3,amount:9000}`, `total_value=10000` |
| E6 | Probe 3: `tid=A` + `X-Organization-ID=B` | `clients 403 TENANT_MEMBERSHIP_MISMATCH`, `properties 403`, `dashboard 403`, **`deals 200`** (данные тенанта A) |
| E7 | Probe 4: отказ вставки outbox после `PATCH /status` | запрос вернул ошибку, но `deal_stage=VERIFICATION`, `outbox_events=0` |
| E8 | `092` на свежем bootstrap | exit 0; повторный прогон exit 0 (идемпотентна) |
| E9 | `canonical_schema_bootstrap.sql:2025-2034` vs `:2230-2232` | таблица `action VARCHAR(16)`, CHECK без `DETACH_AND_RELOCATE`; функция пишет `DETACH_AND_RELOCATE` (19 символов), `target_schema`, `executed_at/by` |

## 6. Findings

| ID | Sev | Finding |
|---|---|---|
| P45-IR-01 | **Critical** | `PATCH /deals/{id}/status` не атомарен: `advance_status()` коммитит сделку до вставки outbox-события. При отказе вставки стадия уже изменена, событие потеряно (E7). Docstring хендлера утверждает обратное. |
| P45-IR-02 | **Critical** | Два расходящихся графа на одной колонке `deals.status`: P-5 (`APPROVED_STAGE_TRANSITIONS`, есть `ARCHIVED`, запрещён skip) и ADR-042 (`VALID_STATUS_TRANSITIONS`, нет `ARCHIVED`, разрешён `VERIFICATION → REGISTRATION`). Deployed-вход `POST /deals/{id}/workflow/advance` (`backend/api/router.py:80`) идёт по ADR-042. |
| P45-IR-03 | **Major** | `POST /deals/{id}/workflow/advance` читает сделку через `session.get(Deal, id)` (`workflow_application_service.py:233`) — без tenant-предиката, то есть CO-3 на этом пути не закрыт. |
| P45-IR-04 | **Major** | `deals.py` использует `get_active_tenant_context`, а не `get_verified_tenant_context`; CO-2-кросс-проверка `tid`↔membership не применяется к сделкам (E6: 403 у clients/properties/dashboard, 200 у deals). |
| P45-IR-05 | **Major** | Дашборд считает `ARCHIVED` «проигранной» сделкой (`CANCELLED_STAGES = ("CANCELLED","ARCHIVED")`): сделка, дошедшая до `COMPLETED` и затем архивированная, попадает в `lost` (E5: `won=1/1000`, `lost=3/9000`). |
| P45-IR-06 | **Major** | Canonical bootstrap по-прежнему содержит дефект `fn_retire_partition`; `092` — внешняя dev-заплатка. Свежая БД без `092` снова падает на `target_schema`/`row_count`/`action`. Clean target-state требует внести `092` в bootstrap. |
| P45-IR-07 | Minor | `actor` принимается в `advance_status()` и `StatusTransitionRequestModel`, но не используется (атрибуция идёт из `actor_user_id`). Ложный аудит-сигнал. |
| P45-IR-08 | Minor | `asyncpg.connect(DSN)` в request-path — третье повторение (`auth.py`, `dashboard.py`, …): нет пула, соединение на запрос. Плюс login-соединение не связано GUC, поэтому под RLS оно не видит `app.organizations` и не может выдать `tid` (E4). |
| P45-IR-09 | Minor | `test_login_tenant_mint` под NOBYPASSRLS утверждает `tid not in claims` и `403`: CO-1 «login выдаёт tid» проверен только в Mode 1; прохождение Mode 2 mint не подтверждает. |
| P45-IR-10 | Minor | Паттерн `xml_nested_block` задокументирован, но ни один тест его не упоминает (`grep` по `backend/tests`, `tests` — 0 совпадений). |

### P45-IR-01 — детали

`backend/application/deal_application_service.py:279` — `await self._session.commit()` внутри `advance_status()`.
`backend/api/deals.py:326-344` — после возврата сервиса заново биндится GUC и ставится outbox-событие **в новой транзакции**. Комментарий в хендлере это признаёт («advance_status() commits its own transaction»), но docstring выше утверждает «Stages a DEAL_STAGE_ADVANCED outbox event atomically with the status change». Одно из двух неверно; факт (E7) — второе.

### P45-IR-02 — детали

- `backend/domains/deal/models.py:35-44`: `COMPLETED → ARCHIVED`, `CANCELLED → ARCHIVED`, `ARCHIVED → ()`.
- `backend/services/deal_lifecycle_service.py:57-67`: `VERIFICATION → [MORTGAGE, REGISTRATION, CANCELLED]`, `STATUS_TERMINAL = {COMPLETED, CANCELLED}` — `ARCHIVED` отсутствует, `CANCELLED → ARCHIVED` отсутствует.
- Бриф называет вторым входом `POST /deals/{id}/advance-stage`; этот маршрут есть только в **несмонтированном** `backend/app/router.py:143`. Реально смонтированный второй вход — `/workflow/advance`.

### Docstring-правки: кто прав

| Файл | Коммит | Проверка | Вердикт |
|---|---|---|---|
| `backend/infrastructure/automation/adapters.py` | `175a3c3` (вне диапазона) | `app.deals` имеет `tenant_id`, `organization_id` нет; org — через `app.organizations` | Документация права |
| `backend/services/knowledge/security/xml_detector.py` | `428813e` (вне диапазона) | `patterns.py:120-134` содержит все три паттерна, включая `xml_nested_block` | Документация права; тест на `xml_nested_block` отсутствует (P45-IR-10) |
| `backend/services/deal_context_resolution/property_resolver.py` | `1686c12` (вне диапазона) | нет адреса/кадастра → `NOT_FOUND`; тест `test_property_resolver_postgres.py:238` это и утверждает | Документация права, тест согласован |
| `backend/infrastructure/automation/sla_scan.py` | `d54956d` (в диапазоне) | алиасы `ds`/`d`, два независимых фильтра (`status NOT IN (...)`, `breached_at IS NULL`) совпадают с SQL | Документация права |

Ни в одном из четырёх случаев документацию не подгоняли под неверный тест: правильна документация. Единственный содержательный пробел — недокументированная непокрытость `xml_nested_block` тестом.

## 7. Ответы на открытые вопросы брифа

1. **Граф.** `CANCELLED → ARCHIVED` — да, оставить: это терминальная уборка, не противоречит «CANCELLED — выход из рабочей стадии». `COMPLETED → CANCELLED` — нет: завершённая сделка не отменяется, она архивируется. Но тогда дашборд обязан различать «архив после COMPLETED» и «архив после CANCELLED» (P45-IR-05), иначе `won` утекает в `lost`.
2. **Сводить ли два входа до ручного тестирования.** Да, обязательно, но не так, как в брифе: реальных входов не два, а три (третий — `/workflow/advance`), и он идёт по другому графу. Оставить один deployed-вход `PATCH /deals/{id}/status`, а `DealLifecycleService.VALID_STATUS_TRANSITIONS` свести к P-5 или удалить; `backend/app/router.py` (несмонтированный) удалить. Иначе ручное тестирование будет проверять не тот граф, который утверждён.
3. **`actor`.** Убрать из сигнатуры и модели запроса. Принимаемое-но-игнорируемое поле аудита хуже его отсутствия: клиент считает, что актор записан.
4. **`available=false`.** Для ручного тестирования остальных блоков достаточно **при трёх условиях**: (а) число подписано как «стоимость сделок в CRM», а не выручка/оборот; (б) подключение `accounting.*` — отдельный work item с критериями приёмки; (в) ни один эндпоинт не отдаёт выдуманные проводки. Сейчас (а) и (в) выполнены, (б) нужно зарегистрировать.

## 8. Project Memory Synchronization

MCP `realtoros` недоступен — `pm_*` не зарегистрированы. Выполнено прямой правкой (с аудитом в `docs/project_memory/.audit/`):

- `VERIFICATION_EVIDENCE.json` → `ev-p1-0-p4-p5-ir-20261201` (verdict `fail`, 2/4/4).
- `AGENT_ACTIVITY.json` → `act-p1-0-p4-p5-ir-20261201`.
- `WORK_ITEMS.json` → `p1-0-p4-p5-independent-review` (`completed`, `verification_status=fail`).
- `BLOCKERS.json` → `blk-p1-0-p45-ir-01-nonatomic-stage-outbox` (Critical, open).
- `PROJECT_STATE.json` → `current_head`, `git_head`, `last_updated`, `current_next_action`.
- Read-after-write: повторное чтение JSON и проверка наличия ID.

## 9. Next Authorized Action

Ревью завершено; вердикт **FAIL**. До ручного тестирования Owner должен решить:

1. Исправлять ли P45-IR-01 (атомарность stage+outbox) и P45-IR-02 (единый граф) в рамках P-5 — рекомендую да, это блокеры.
2. Подключать ли `accounting.*` (P-2) сейчас или после исправлений — рекомендую после: денежный блок уже честно помечен `available=false`.

Никаких исправлений, коммитов или переходов фазы в этом ревью не выполнено.
