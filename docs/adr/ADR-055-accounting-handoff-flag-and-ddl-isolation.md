---
title: "Accounting handoff — единый флаг emitters+consumer и изоляция accounting DDL"
status: Accepted
date: 2026-11-29
author: RealtorOS Architecture
context: Work order 2A(b) — accounting изолируется от canonical schema; deal → accounting handoff должен включаться/выключаться одним переключателем.
based_on:
  - docs/architecture/P0.6/C_DATABASE/C02_SCHEMA_AND_NAMESPACE_STRATEGY.md (namespace catalog: public/app/outbox/audit)
  - backend/migrations/ddl/canonical_schema_bootstrap.sql
  - backend/accounting/ddl/accounting_full_schema.sql (перенесённый артефакт)
supersedes: —
extends: P0.6 database architecture
base_commit: 428813e
---

# ADR-055: Accounting handoff — единый флаг и изоляция DDL

> **Статус: Accepted (2026-11-29).** Реализация — `428813e`; evidence —
> `ev-workorder-accounting-item1-2ab-20261129`.

## 1. Контекст

`DealContextResolutionConsumer` эмитил `deal.accounting_ready` безусловно (шаг 5, до commit),
а `DealAccountingConsumer` регистрировался в `main.py` безусловно. Два независимых места включали
один и тот же поток: рассинхронизация (эмиссия без consumer'а) копила бы строки outbox без читателя.
`backend/migrations/ddl/accounting_full_schema.sql` описывает схему `accounting`, которой нет в
каталоге namespace'ов C02, и не подключён ни к миграциям, ни к CI, ни к старту — но физически лежал
в canonical migrations directory.

Контейнерный уровень (то, что затрагивает решение):

```mermaid
flowchart LR
  doc[document.ready] --> dcr[DealContextResolutionConsumer]
  dcr -->|step 5, flag ON| outbox[(outbox: deal.accounting_ready)]
  dcr -->|step 6, always| deals[(app.deals)]
  outbox -->|registration, flag ON| dac[DealAccountingConsumer]
  dac --> acc[(accounting schema — вне canonical)]
```

## 2. Решение

1. **Один флаг** `ACCOUNTING_EVENT_INTEGRATION_ENABLED` (default `False`) управляет обоими концами
   потока: эмиссией в DCR и регистрацией `DealAccountingConsumer`. Рассинхронизация структурно
   невозможна. При OFF шаг 6 (commit обновления сделки) выполняется — сделка меняется, accounting
   ничего не получает.
2. Конструктор `DealContextResolutionConsumer` сохраняет `accounting_integration_enabled=True` по
   умолчанию: существующие вызовы и тесты не меняют поведения, флаг задаётся только в wiring.
3. `accounting_full_schema.sql` перенесён в `backend/accounting/ddl/` с provenance-заголовком
   (не canonical, не подключён, решение по схеме — за отдельным ADR).

## 3. Рассмотренные альтернативы

- **Два флага (emitter и consumer отдельно)** — отклонено: ровно тот дрейф, от которого защищаемся.
- **Выключить пакет `accounting` целиком (2A(a), unmount 6 routers)** — отклонено: API-breaking
  изменение вне scope 2A(b), требует отдельного решения владельца.
- **Удалить DDL-файл** — отклонено: артефакт нужен, пока ADR по namespace'ам не закрыт.
- **Оставить флаг default ON** — отклонено: acceptance gate требует сценарий «без accounting».

## 4. Последствия и режимы отказа

- OFF: `deal.accounting_ready` не создаётся, accounting intent не создаётся; DCR-транзакция
  фиксирует только обновление сделки. Ранее созданные строки outbox остаются со своим статусом.
- ON: эмиссия и commit — в одной транзакции (атомарно), consumer зарегистрирован, значит строка
  всегда имеет читателя.
- Пакет `backend/accounting` остаётся импортируемым независимо от флага (маршруты монтируются
  на уровне импорта); флаг управляет только потоком событий, не загрузкой модулей.

## 5. Откат

Rollback — смена значения флага (`ACCOUNTING_EVENT_INTEGRATION_ENABLED=true`), без миграций и
изменения схемы. Возврат DDL-файла в `backend/migrations/ddl/` не нужен и не рекомендуется.

## 6. Открытые вопросы

- ADR по границам namespace'ов `compliance/automation/knowledge/accounting` — открыт
  (work item `adr-schema-namespace-boundary`); этот ADR его не закрывает.
- Полный `backend/tests/integration` acceptance остаётся красным по причинам, не связанным с
  данным решением (см. `5df0080`).
