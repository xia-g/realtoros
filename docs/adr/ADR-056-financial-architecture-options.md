---
title: "Financial accounting architecture — periods, balances, reconciliation (options)"
status: Proposed
date: 2026-11-29
author: RealtorOS Architecture
context: Work item p1-2-b-financial-architecture-adr. Canonical D9 tables exist; five subject questions are undecided. This ADR compares options and defers the decision to the Owner.
based_on:
  - backend/migrations/ddl/canonical_schema_bootstrap.sql (app.financial_intents:1257, app.ledger_entries:1283, app.posting_legs:1301, app.chart_of_accounts:1799)
  - backend/domains/settlement/models.py:13-16
  - backend/domains/accounting/models.py:29-31
  - backend/services/accounting/posting.py:37-47
  - docs/project_memory/ARCHITECTURE_DECISIONS.json (ADR-P1-001, ADR-P1-002)
supersedes: —
extends: C03 D9 Financial Accounting
base_commit: c1b3972
work_item: p1-2-b-financial-architecture-adr
blocks: p1-3-b-legacy-package-consolidation, p1-3-c-third-ledger-consolidation, p1-4-accounting-acceptance
---

# ADR-056: Financial accounting architecture — periods, balances, reconciliation

> **Статус: Proposed. Решение не принято.** Ни один вариант не выбран. До Owner approval
> действует `ADR-P1-002`: DDL, миграции и изменения C02/C03 запрещены. Документ фиксирует
> предметные вопросы и сравнение вариантов, чтобы решение принималось по ним, а не по первой
> написанной миграции.

## 1. Context

Канонический D9-контур уже существует и используется доменным слоем:

- `app.financial_intents` — `intent_type` с CHECK `COMMISSION_RECEIVABLE | COMMISSION_SPLIT | DEPOSIT | EXPENSE | TAX_WITHHOLDING`, `status` с CHECK `SUBMITTED | APPROVED | REJECTED | POSTED` (`canonical_schema_bootstrap.sql:1274-1278`);
- `app.ledger_entries` — `entry_number`, `entry_date`, `is_reversal`, `reverses_entry_id`; **нет** `period_id` и **нет** `balance_after` (`:1283-1298`);
- `app.posting_legs` — `account_code`, `direction IN ('DEBIT','CREDIT')`, `amount > 0` (`:1301-1310`);
- `app.chart_of_accounts` — `:1799`.

Доменные модели расходятся с этим DDL: `FinancialIntent.intent_type="escrow_deposit"`, `status="pending"` (`backend/domains/settlement/models.py:13,16`) не проходят canonical CHECK; `PostingLeg` использует `debit_amount`/`credit_amount` и `account_number` (`backend/domains/accounting/models.py:29-31`) вместо `amount`/`direction`/`account_code`. Это P1.2-A, не этот ADR.

Третий ledger-контур: `backend/services/accounting/posting.py:37-47` ведёт собственную таблицу `journal_sequences` с `period_id` — понятие периода уже существует вне canonical-схемы, но нигде не определено. В `canonical_schema_bootstrap.sql` таблицы accounting-периодов нет (слово `period` встречается только в `metrics` и отчётных периодах, `:1679-1685`, `:2990`).

Нагрузка (допущение): один tenant — десятки тысяч проводок в год, чтение баланса чаще записи, отчётность по периодам, сверка с банком раз в день.

## 2. Subject questions (must each get a decision or an explicit deferral)

| # | Вопрос | Почему не решается кодом сейчас |
|---|---|---|
| Q1 | Accounting period: календарный месяц или произвольный, кто закрывает, что происходит с проводкой в закрытый период | В canonical DDL периода нет; `journal_sequences.period_id` — свободная строка |
| Q2 | `balance_after` и семантика баланса: хранимый остаток или вычисляемый; на уровне счёта или счёта+периода | В `app.ledger_entries`/`app.posting_legs` поля баланса нет |
| Q3 | Банковская сверка: где живут банковские операции и расхождения | В C03 нет bank-объектов; `reconciliation` живёт только в `backend/accounting/**` |
| Q4 | Связь банковской операции с ledger: FK, мягкая ссылка или отдельная таблица соответствий | Требует Q3 |
| Q5 | Налоговые периоды и расчёты: `app.tax_regimes` (`:1314`) + где хранятся начисления | `tax_regimes` описывает режим, не период расчёта |

## 3. Options

### Option 1 — Расширить C03 и утвердить дополнительные canonical-объекты
Новые `app.*`: `accounting_periods`, `account_period_balances` (снимок на закрытие), `bank_accounts`, `bank_transactions`, `reconciliation_matches`. Проводка получает `period_id` (FK на `app.accounting_periods`), закрытый период блокируется триггером.

- Плюсы: единое пространство `app`, целостность на уровне БД, отчётность и закрытие периода без пересчёта всей истории.
- Минусы: +5 canonical-объектов требуют отдельного утверждения Owner; миграция с бэкфиллом периодов; больше поверхность для ошибок в RLS.
- Риск: объём governance выше, чем нужно для MVP; закрытие периода может оказаться преждевременным требованием.

### Option 2 — Часть данных как производные, минимум новых объектов
Период — атрибут проводки (`app.ledger_entries.period_id VARCHAR` + `app.accounting_periods` только как справочник статуса закрытия). Остатки вычисляются из `posting_legs` (`SUM` по `direction`), `balance_after` не хранится, а отдаётся как вычисляемое значение API. Расхождения сверки — `app.reconciliation_exceptions` + представление над импортированными банковскими операциями.

- Плюсы: нет дрейфа между хранимым и вычисленным балансом; минимум новых таблиц; быстрее выйти на production MVP, где accounting обязателен.
- Минусы: чтение баланса дороже (нужен индекс `posting_legs(tenant_id, account_code)`), нет иммутабельного снимка на закрытие; закрытие периода потребует снимка позже (возврат к Option 1 частично).
- Риск: при росте объёма потребуется материализация — это осознанная отсрочка, а не отказ.

### Option 3 — Отдельный bounded context (схема/сервис `accounting`)
`accounting` владеет периодами, балансами, сверкой и публикует проводки в `app.ledger_entries` через события.

- Плюсы: максимальная изоляция, независимые релизы, проще аудит.
- Минусы: прямо противоречит запрету объявлять отдельную схему `accounting` канонической без отдельного архитектурного решения; два источника истины; распределённые транзакции вместо одной БД-транзакции.
- Риск: для текущего масштаба и team size это стоимость без доказанной выгоды.

## 4. Decision

**Deferred — Owner approval required.** Ни один вариант не выбран. Инженерная рекомендация для рассмотрения: **Option 2 для MVP** (с Q1 как справочником периодов и вычисляемым балансом) и **переход к Option 1** в момент, когда появляется требование закрытия периода и отчётных снимков. Option 3 не рекомендуется без отдельного решения Owner по границам контекста.

Открытые вопросы для Owner (по одному решению на каждый): Q1 календарь/произвольный период и кто закрывает; Q2 баланс вычисляемый или хранимый; Q3/Q4 где живут банковские операции и как связаны с ledger; Q5 налоговые периоды.

## 5. Consequences (для любого варианта)

- Доменные модели должны перейти на canonical-словари (P1.2-A) до любых изменений схемы.
- `journal_sequences` из `backend/services/accounting/posting.py:37-47` не может остаться независимым источником периодов (P1.3-C).
- Никакая реализация не начинается до approval; `blk-p1-financial-ddl-freeze` держит P1.3-B/P1.3-C/P1.4/P1.5 в blocked.

## 6. Delivery plan (после approval)

1. **Spike (read-only, до миграций):** проверить рискованное допущение — что `app.posting_legs` + `app.ledger_entries` выдерживают семантику периода и вычисляемый баланс без новых таблиц: реальная проводка через PostgreSQL repository, затем `SUM` баланса и выборка за период. Провал спайка переводит выбор в Option 1.
2. **P1.2-A** — словари доменных моделей под canonical CHECK.
3. **P1.3-A** — HTTP на canonical repository.
4. **P1.3-B/P1.3-C** — консолидация legacy-пакета (84 файла, inventory сначала) и третьего ledger под выбранный вариант.
5. **P1.4** — acceptance с включённым accounting.
6. **P1.5** — production readiness.

Rollback: каждый шаг — аддитивная миграция + feature flag; снимок баланса (если появится) строится отдельной миграцией и может быть удалён без потери проводок; P1.1-флаг OFF возвращает систему в безопасный режим без accounting HTTP.

## 7. Riskiest assumption

Что канонический `posting_legs`/`ledger_entries` достаточно выразителен для периода и баланса, и что вычисляемый баланс укладывается в latency отчётных запросов. Проверяется спайком из п.6.1 до выбора варианта, а не после миграций.
