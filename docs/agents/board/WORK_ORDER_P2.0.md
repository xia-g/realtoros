# Work order P-2.0 — Accounting: инвентаризация, изоляция, ADR

**Цикл:** P1.0/P1.1 · **Автор:** hermes · **Дата:** 2026-12-01 · **Base:** 69c45b4
**Статус:** AUTHORIZED (подготовка), реализация DDL и монтажа — запрещена.

## 1. Решения Owner, на которых стоит заказ

| # | Решение |
|---|---------|
| A | Та же PostgreSQL database, отдельная схема `accounting`, отдельный bounded context; без смешивания с `app`, без второго источника identity, без прямого доступа к CRM-таблицам |
| B | `ACCOUNTING_HTTP_API_ENABLED=false` → шесть accounting-роутеров не монтируются, путей нет в OpenAPI, запросов к `accounting` нет, read-only обходов нет; default OFF |
| C | Canonical identity: `public.organization_members.organization_id` → `app.organizations.tenant_id`; `public.companies` не выдаёт tenant; JWT и body не доверяются; юрлицо — отдельная модель `company` с явным FK |
| D | Только Decimal, NUMERIC в БД, валюта обязательна (ISO 4217), без молчаливой конвертации, округление задаётся операцией; precision/scale и курсы — P1.2-A + ADR-056 |
| E | Дашборд показывает «Нет данных» / «Accounting не подключён»; нулевая выручка, выдуманные проводки и остатки из CRM-стадий запрещены |

## 2. Инвентарь (P-2.1, выполнено)

- `backend/accounting` — 13 216 строк Python: `api`, `audit`, `control`, `db`, `ddl`, `ledger`, `metrics`, домены `backend/domains/accounting`, сервисы `backend/services/accounting`, `backend/services/deal_accounting`.
- 60 HTTP-маршрутов, 6 роутеров смонтированы безусловно (`backend/api/router.py:72-77`).
- `backend/accounting/ddl/accounting_full_schema.sql` — 9 таблиц схемы `accounting`; в canonical bootstrap схемы нет.
- Canonical D9 уже в `app`: `financial_intents:1257`, `ledger_entries:1283`, `posting_legs:1301`, `chart_of_accounts:1799`.
- Гейт доступа: только mapping tenant → company (`backend/api/tenant_accounting.py`), 403 при отсутствии; флаг `app.feature_flags.accounting.enabled` никем в коде не читается.
- 25 файлов тестов упоминают accounting; HTTP-путь к отсутствующей схеме даёт 500, а не управляемый отказ.

## 3. Этапы

| Этап | Работа | Выход | Критерий приёмки |
|------|--------|-------|------------------|
| P-2.1 | Инвентаризация модулей и зависимостей | этот раздел + карта импортов | список файлов, маршрутов, таблиц, флагов сведён |
| P-2.2 | ADR по изоляции схемы и company mapping | `docs/adr/ADR-058-...md` | ADR согласован Owner, конфликт B1/B2/B3 решён |
| P-2.3 | Денежные контракты и валюта | раздел ADR + вход в P1.2-A | инварианты D зафиксированы, precision/scale — решение Owner |
| P-2.4 | Domain/DDL alignment | отчёт о расхождениях, без правок кода | расхождения перечислены с path:line, DDL не меняется |
| P-2.5 | Интеграция с canonical repositories через application interfaces | дизайн, не реализация | нет прямых SELECT к CRM-таблицам из accounting |
| P-2.6 | HTTP API под флагом OFF | флаг + условный `include_router` | при OFF маршрутов нет в OpenAPI, к `accounting` нет запросов |
| P-2.7 | Независимая приёмка | verdict ревьюера | воспроизводимые проверки, evidence в Project Memory |

## 4. Ограничения

- DDL/RLS freeze и запрет production-изменений действуют; bootstrap, C02/C03 не правятся.
- Таблицы `accounting` не создаются, финансовые контракты не меняются, роутеры не монтируются до approval п. 3 ADR-058.
- Push и merge не выполняются без отдельной команды Owner.

## 5. Что уже расходится с решением B

`backend/api/router.py:72-77` монтирует шесть accounting-роутеров безусловно. До P-2.6
это означает: пути есть в OpenAPI, запросы доходят до SQL и падают на отсутствующей
схеме. Исправление — отдельный change item после согласования ADR.

## 6. Открытые вопросы к Owner

1. B1 / B2 / B3 по D9 (ADR-058 §3).
2. Cardinality `company` ↔ organization и правило выбора.
3. Precision/scale и правила округления (P1.2-A).
4. Нужен ли accounting consumer при выключенном HTTP API.
