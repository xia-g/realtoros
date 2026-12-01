# VERIFY P-4 — изоляция дашборда и негативный сценарий второго тенанта

| Поле | Значение |
|---|---|
| Пункт | `P-4` |
| Критерий | `GET /api/v1/dashboard/overview` отдаёт только данные своего тенанта; CO-6 Mode 1 и Mode 2 зелёные |
| Команда | `tests/target + tests/integration` на БД, собранной заново из `canonical_schema_bootstrap.sql` + 090 + 091 + 092, по одному прогону на БД |
| Результат | Mode 1 (привилегированный `DATABASE_URL` + `REALTOROS_RLS_DSN`): **167 passed**. Mode 2 (`DATABASE_URL` = `realtoros_rls`): **160 passed, 7 skipped** |
| Повтор | каждый режим на свежей БД; повторная попытка — только после полной пересборки БД |
| Регрессии | `backend/tests/unit`: 3077 passed, 11 skipped |
| Состояние | `git status` — только файлы пунктов P-3/P-4/P-5 и прежние рабочие правки; временных объектов в БД не осталось (`tenant_id`-строки удаляются в `finally`) |
| Вердикт для R1 | **PASS** (без Antigravity review) |

## Чем доказано

`tests/integration/app/test_dashboard_overview.py::test_dashboard_overview_never_leaks_the_other_tenant`:
тенант A — 2 сделки на 1 500 000, 1 клиент, 1 документ, стадии `INITIATION`/`CLOSING`;
тенант B — 5 сделок на 9 000 000, 2 клиента, 0 документов, стадии `MORTGAGE`/`CLOSING`.
Запрос от A даёт ровно числа A, запрос от B — ровно числа B; стадия `INITIATION`
в ответе B отсутствует, `MORTGAGE` — в ответе A.

## Семь skipped в Mode 2

Все семь — механизм-тесты, которым нужен привилегированный (не подпадающий под
`tenant_isolation_hard`) сеанс: `test_api_security_and_transactions` (2),
`test_audit_immutability` (1), `test_repositories_and_uow`/`target` (4).
В Mode 1 они проходят. Записывать их как «passed» в Mode 2 нельзя.

## Оговорка

Повторный прогон на той же БД ломает `test_outbox_partitions_exist` и
`test_ensure_partitions_*`: retire-тест удаляет текущие месячные партиции.
Это состояние среды, а не дефект пункта; поэтому каждый режим прогонялся на
БД, собранной заново.

## Независимый verdict (a956fce, 2026-12-01)

Вердикт ревьюера: **VERIFIED**. Проверены 9 пунктов приёмки P-4/P-5 и четыре
файла из раздела «Worth checking». Между `69c45b4` и `a956fce` изменены только
два тестовых файла (`_deal_seed.py`, `test_outbox_maintenance_functions.py`),
документация (ADR-058, WORK_ORDER_P2.0, QUEUE.yaml) и Project Memory; бизнес-логика
не трогается. Четыре файла с docstring (`automation/adapters.py`,
`knowledge/security/xml_detector.py`, `deal_context_resolution/property_resolver.py`,
`automation/sla_scan.py`) в коммит не входят и не менялись.

По P-4: пункт 3 (tenant isolation на workflow эндпоинтах) и пункт 5 (won/lost при
архивации) подтверждены тестами `test_workflow_tenant_scope.py` и
`test_dashboard_outcome_semantics.py`; изменений в них коммит не вносит.

Повторная приёмка на HEAD `a956fce` в чистых БД из canonical bootstrap + 090/091/092:
Mode 1 (`p45ver_a`) — 24 passed; Mode 2 (`p45ver_b`) — 19 passed, 5 skipped
(пять privileged-only веток 42501 в `test_outbox_maintenance_functions.py`, покрыты
в Mode 1). Замечание среды: в свежесозданной БД роли `realtoros_rls` нужны
`USAGE`/CRUD-гранты на схемы `app`, `audit`, `outbox`, `analytics`; без них первый
прогон падает на `permission denied for schema`, после грантов — зелено. Код
не менялся.

Свидетельства: `ev-p1-0-p45-independent-verdict-a956fce-20261201`,
`ev-p1-0-p45-acceptance-a956fce-20261201`.
