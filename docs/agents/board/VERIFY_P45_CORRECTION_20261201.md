# Отчёт о correction-работе P45 — P-4 / P-5

Дата: 2026-12-01. Ветка `opus/p0-6-green-suites`, только development.
Основание: `docs/agents/board/CORRECTION_WORK_ORDER_P45_20261201.md`
(вердикт Owner `P-4/P-5 = FAIL`, correction AUTHORIZED). DDL/RLS и production
не менялись; `p1-0-single-stage-entry` реализован как единственный вход.

## Матрица findings → изменения → доказательства

| Finding | Изменение | Тест |
|---|---|---|
| P45-IR-01 atomic Deal+Outbox | `deal_application_service.advance_status` только flush, событие ставится в той же транзакции; `api/deals.py` больше не дублирует событие и не коммитит | `tests/integration/app/test_deal_status_atomic.py` (2: коммит вместе; отказ outbox → stage откатывается, событий 0) |
| P45-IR-02 конфликт графов, много входов | переходы выводятся из `APPROVED_STAGE_TRANSITIONS`; `workflow/advance` делегирует в `DealApplicationService`; `/advance-stage` → 405 `STAGE_CHANGE_ENTRY_RETIRED` | `tests/integration/app/test_stage_single_entry.py` (3); `tests/target/test_api_routes.py` (405) |
| P45-IR-03 tenant-предикат в workflow read path | `get_workflow`, `_get_deal`, `/checkpoint`, `/check_overdue` фильтруют по tenant_id в SQL; сессия маршрута биндится через `get_bound_workflow_session` | `tests/integration/app/test_workflow_tenant_scope.py` (чужая сделка → 404 на всех трёх маршрутах, стадия не изменилась) |
| P45-IR-04 единый механизм tid ↔ membership | `membership_tenant_matches` — одна функция, оба места ссылаются на неё | `tests/integration/f2/test_tenant_membership_single_mechanism.py` (2) |
| P45-IR-05 won/lost = исход, не стадия | `dashboard.py`: `CASE` по `deal_stage` + `actual_closing_date`; ARCHIVED с датой — won, без — lost; подпись KPI «Выигранные сделки» | `tests/integration/app/test_dashboard_outcome_semantics.py` (won 2 / lost 2 из 5) |
| P45-IR-06 bootstrap-дефект | не заменяется миграцией 092; остаётся `DEFECT_OUTBOX_MAINTENANCE_001_20261130.md` | — |
| P45-IR-07 неиспользуемый actor | `actor` убран из `check_overdue` (query-параметр) и из request-моделей перехода | покрыто `test_stage_single_entry.py`, `test_api_routes.py` |
| P45-IR-08 asyncpg.connect в request path | `backend/platform/database/asyncpg_pool.py`; clients/auth/dashboard берут соединение из пула; пул закрывается в shutdown (`backend/main.py`) | `backend/tests/unit/platform/test_asyncpg_pool.py` (4) |
| P45-IR-09 CO-1 без NOBYPASSRLS | реальный login на RLS-соединении: 200 без `tid`, `/clients` → 403 | `tests/integration/f2/test_login_tenant_mint.py::test_login_on_nobypassrls_connection_fails_closed` |
| P45-IR-10 xml_nested_block без покрытия | — | `backend/tests/unit/services/knowledge/test_xml_nested_block.py` (18) |

Дополнительно: `WorkflowApplicationService.get_workflow` больше не падает на
canonical-only БД — наличие legacy-таблицы `deal_workflows` проверяется
`to_regclass` до чтения (иначе упавший SELECT абортил транзакцию и откатывал
переход), а снапшот строится из `app.deals`.

## Прогоны (2026-12-01, dev-кластер, canonical bootstrap + 090/091/092)

| Режим | Команда | Результат |
|---|---|---|
| Mode 1 (setup DSN + realtoros_rls) | `pytest tests/target tests/integration` | 177 passed |
| Mode 2 (DATABASE_URL = realtoros_rls) | то же | 170 passed, 7 skipped (42501-механизмы, проходят в Mode 1) |
| Unit | `pytest backend/tests/unit` | 3102 passed, 11 skipped |
| Frontend | `npx tsc --noEmit` | 0 ошибок |

## Обновлённые тесты (по утверждённому графу)

- `backend/tests/unit/services/test_deal_lifecycle_service.py` — таблица переходов
  теперь проверяется как проекция `APPROVED_STAGE_TRANSITIONS`; добавлены
  `COMPLETED → CANCELLED` (запрещён) и `CANCELLED → ARCHIVED` (разрешён).
- `tests/target/test_api_routes.py` — legacy `/advance-stage` проверяется как 405.
- `tests/integration/database/test_outbox_maintenance_functions.py` — прогон
  начинается с пустого outbox (иначе default-раздел блокирует создание
  партиции) и никогда не удаляет bootstrap-партиции.

## Открыто

- Повторное ревью Antigravity по P-4/P-5 после этого набора.
- `DEF-P06F-OUTBOX-MAINT-001` — отдельный дефект bootstrap, не закрыт.
- `accounting.*` (P-2) не подключался — `money.available=false` остаётся
  временной заглушкой.
- Ручное тестирование дашборда и workflow — после APPROVED ревьюера.
