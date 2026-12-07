# WO — posting API: полнота проводки и перенос в production app

**Статус:** часть WO реализована 2026-12-06 (см. §4); перенос endpoint в production app
(п. 2.1) остаётся решением Owner. F-9 (полнота проводки, минимум две ноги, debit+credit, равные
суммы, `amount > 0`, проверка при COMMIT) остаётся в силе и **не ослабляется**.

## 1. Фактическое состояние (прочитано 2026-12-06)

| Что | Факт | Где |
|---|---|---|
| Production app | `backend.main:app` → `backend/api/router.py`, prefix `/api/v1` | `backend/main.py`, `backend/api/router.py:44,72` |
| Accounting в production | `backend/accounting/api/routes.py`, prefix `/accounting` — `events`, `batches`, `replay`, `dlq`, `metrics`, `documents` | `backend/accounting/api/routes.py:22-32` |
| `POST /api/v1/accounting/postings` | в production app **отсутствует**; объявлен только в legacy-фабрике `backend.app.main.create_app()` | `backend/app/router.py:165` |
| Кто вызывает падающий тест | `tests/integration/app/test_api_*_persistence.py` собирает legacy app | `tests/integration/app/test_api_*_persistence.py:184` |
| Сервис | `AccountingApplicationService.record_transaction` | `backend/domains/accounting/application/accounting_service.py:15` |
| Сохранение | `PostgresRepository.save()` — один `INSERT` в таблицу агрегата | `backend/platform/database/*_repository.py:192-245` |
| Ноги | `LedgerEntry.add_leg()` создаёт `PostingLeg` в памяти; в БД не пишутся ни одним слоем | `backend/domains/accounting/models.py`, `_map_aggregate_to_columns` (list-поля отбрасываются) |
| Транзакция | одна: `_uow` → `save(entry)` → `stage_event` → `commit()`; промежуточных commit нет | `accounting_service.py` (`async with self._uow`) |
| Триггеры | `trg_verify_ledger_complete_on_entry` / `..._on_leg`, `DEFERRABLE INITIALLY DEFERRED` → срабатывают на COMMIT | `098B_p0b_ledger_structural_integrity.sql:403-417` |
| Ошибка 23514 | `fn_verify_ledger_balance` на COMMIT видит `ledger_entry` без ног | там же |

**Корень дефекта.** `23514` в `/api/v1/accounting/postings` — не дефект ограничения. Endpoint
вставляет строку `app.ledger_entries` и не вставляет ни одной строки `app.posting_legs`, поэтому
отложенная проверка при COMMIT корректно отклоняет неполную проводку.

Сопутствующие расхождения, найденные при чтении (все в legacy-пути; 1–5 исправлены 2026-12-06, см. §4):

1. `entry_number` остаётся `""` — NOT NULL пройден пустой строкой, пригодного номера проводки нет.
2. `posted_by` подставляет compatibility-shim репозитория из actor id, а не домен.
3. `validate_double_entry_balance` проверяет только равенство сумм: нет требований «минимум две
   ноги», «есть debit и есть credit», «сумма > 0» — то есть Python-контракт слабее F-9.
4. Доменная модель `PostingLeg` использует `debit_amount`/`credit_amount`, а таблица —
   `direction ('DEBIT'|'CREDIT')` + `amount NUMERIC(15,2) CHECK (amount > 0)`; маппинг отсутствует.
5. Нет idempotency key, нет преобразования `23514`/`23503` в структурированный 4xx.
6. Legacy app (`backend/app/`) параллелен production app — endpoint существует в двух мирах и
   живёт только в том, который не обслуживает трафик.

## 2. Решение (предложение)

1. **Один production endpoint.** Перенести `POST /api/v1/accounting/postings` в production app:
   новый роутер `backend/api/routes/accounting_postings.py`, монтируется в `backend/api/router.py`
   рядом с `accounting_router`. Legacy-маршрут в `backend/app/router.py` либо удаляется, либо
   отвечает `410 RETIRED` — решение Owner.
2. **Агрегат пишет и корень, и ноги.** Отдельный репозиторий проводки (не generic
   `PostgresRepository`): `INSERT app.ledger_entries` + `INSERT app.posting_legs` в одной сессии UoW,
   один `commit()`. Никаких промежуточных commit.
3. **Контракт F-9 в домене.** `LedgerEntry.validate_double_entry_balance()` дополняется:
   `len(legs) >= 2`; хотя бы одна нога `DEBIT` и одна `CREDIT`; `sum(debit) = sum(credit)`; каждая
   `amount > 0`. Дублирующая проверка в БД (триггеры 098B) остаётся единственным авторитетом на
   COMMIT; домен обязан отклонять раньше и понятнее.
4. **Ошибки.** `23514` от триггера → `422 POSTING_INCOMPLETE` с `{error:{code,message,details}}`;
   `23503` на `posted_by`/`tenant_id` → `422 POSTING_REFERENCE_INVALID`; повтор с тем же
   `Idempotency-Key` → `200` и тот же `ledger_entry_id`.
5. **Номер проводки.** `entry_number` выдаётся сервером (последовательность/префикс tenant), не
   пустая строка; `posted_by` берётся из `TenantContext.user_id`.
6. **Тесты.** API-тесты против реальной БД: happy path (2 ноги, 201, обе таблицы), одна нога → 422,
   нулевая проводка → 422, несбалансированная → 422, две ноги одной стороны → 422, повтор
   idempotency → 200, чужая `deal_id` → 404, RLS: tenant B не видит строк tenant A.

## 3. Границы

- Триггеры и функции 098B **не меняются**; проверка остаётся при COMMIT.
- `accounting.*` схема и 38 legacy-отношений не затрагиваются (D-7).
- Основная БД не затрагивается до отдельного разрешения.
- Оценка: 1 роутер, 1 репозиторий, правка домена, ~8 тестов; DDL не нужен.

## 4. Что реализовано (2026-12-06, legacy-путь)

| Пункт WO | Состояние | Где |
|---|---|---|
| 2.2 корень + ноги одной сессией | сделано | `backend/infrastructure/accounting/ledger_repository.py` |
| 2.3 контракт F-9 в домене | сделано | `backend/domains/accounting/models.py` (`validate_double_entry_balance`) |
| 2.4 маппинг `23514`/`23503` → 422 | сделано (`POSTING_INCOMPLETE` / `POSTING_REFERENCE_INVALID`) | `backend/app/router.py:178-195` |
| 2.5 `entry_number`, `posted_by` | сделано (`LE-<hex>`, `TenantContext.user_id`) | `ledger_repository.py` |
| 2.6 тесты | 7 из 8 сценариев | `tests/integration/app/test_accounting_posting_contract.py` |
| 2.1 перенос в production app | **не сделано**, решение Owner | — |
| 2.4 idempotency key | **не сделано** | — |
| 2.6 чужая `deal_id` → 404, RLS tenant B | **не сделано** | — |

Проверки: `tests/integration/app` — 74 passed; `test_p0b_chain.py` — 19 passed;
`tests/target/{test_domain_aggregates,test_application_services}.py` — 17 passed.
Сопутствующие расхождения 1–5 из §1 закрыты, расхождение 6 (два app-мира) остаётся.
