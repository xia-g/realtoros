---
title: "Accounting — изоляция схемы, HTTP-гейт по флагу и canonical identity организации"
status: APPROVED (Owner, 2026-12-01)
date: 2026-12-01
author: RealtorOS Architecture
context: Owner decisions A, B, C, E от 2026-12-01 (P-2 Accounting). Решение D (денежные контракты) ратифицировано как инварианты, конкретика — P1.2-A.
based_on:
  - backend/migrations/ddl/canonical_schema_bootstrap.sql (app.financial_intents:1257, app.ledger_entries:1283, app.posting_legs:1301, app.chart_of_accounts:1799, app.organizations:585, public.organization_members:614)
  - backend/accounting/ddl/accounting_full_schema.sql (9 таблиц схемы accounting)
  - backend/api/router.py:72-77 (шесть accounting-роутеров смонтированы безусловно)
  - backend/api/tenant_accounting.py (mapping tenant → company, 403 при отсутствии)
  - docs/adr/ADR-055-accounting-handoff-flag-and-ddl-isolation.md
  - docs/adr/ADR-056-financial-architecture-options.md
supersedes: —
extends: C03 D9 Financial Accounting
base_commit: 69c45b4
work_item: p2-2-accounting-isolation-adr
blocks: p2-4-domain-ddl-alignment, p2-6-accounting-http-flag
---

# ADR-058: Accounting — изоляция схемы, HTTP-гейт и canonical identity

> **Статус: APPROVED (Owner, 2026-12-01).** DDL не меняется; действует DDL/RLS freeze
> и `ADR-P1-002`. Решения A–E принадлежат Owner. Конфликт п. 3 (маппинг компаний)
> снят решением ADR-059 — одна организация = одно юрлицо; группировка бизнесов —
> post-MVP поверх тех же API. Учётная запись решений: `docs/agents/board/OWNER_DECISIONS_20261201_BLOCKERS.md`.
>
> **Обновление 2026-12-02:** вариант B закрыт Owner как **B3**; финансовые правила Q1–Q5
> зафиксированы в `ADR-056` §8 (Option 3 / B3). DDL по-прежнему не разрешён.

## 1. Решение A — размещение accounting

Одна PostgreSQL database, отдельная схема `accounting`, отдельный bounded context.

Условия (обязательные):

1. Таблицы accounting не смешиваются с `app`.
2. Accounting не заводит второй источник tenant/organization identity.
3. Accounting не читает внутренние CRM-таблицы напрямую.
4. Интеграция с CRM — только через объявленные application interfaces и события.

Следствие: `backend/accounting/ddl/accounting_full_schema.sql` (9 таблиц) остаётся
источником схемы `accounting`, но в canonical bootstrap не попадает до отдельного
согласования DDL.

## 2. Решение B — выключенный HTTP API

`ACCOUNTING_HTTP_API_ENABLED` (default `false`) управляет **монтированием**, а не поведением:

- при `false` все шесть accounting-роутеров не подключаются (`backend/api/router.py:72-77`);
- accounting-путей нет в OpenAPI;
- запросов к схеме `accounting` не выполняется;
- read-only обходных путей нет.

Текущее состояние нарушает решение: роутеры смонтированы безусловно, а гейт
существует только как строка `app.feature_flags.accounting.enabled = false`, которую
HTTP-путь не читает. Это P-2.6.

## 3. Конфликт, требующий отдельного решения Owner

Canonical D9 уже живёт в `app`: `app.financial_intents`, `app.ledger_entries`,
`app.posting_legs`, `app.chart_of_accounts`. Решение A требует отдельной схемы
`accounting`, то есть переноса этих таблиц из `app`.

Это изменение четырех canonical-схем (public/app/outbox/audit → + accounting) и
переписывание C02/C03, что прямо запрещено до Owner approval. Варианты:

- **B1.** D9 остаётся в `app`; схема `accounting` получает только новые таблицы
  (tax, batch, event, decision, snapshot). Минимум DDL, но нарушает «не смешивать».
- **B2.** D9 переносится в `accounting` одной миграцией с переносом данных.
  Чисто по решению A, дороже и требует окна и согласования C02/C03.
- **B3.** D9 остаётся в `app` как «canonical finance core», а `accounting` — надстройка,
  которая читает его через application interface, а не напрямую.

Рекомендация: **B3** как компромисс между изоляцией и freeze; выбор — за Owner.

> **Закрыто Owner 2026-12-02: B3.** Вместе с `ADR-056` (Option 3) зафиксировано: D9 остаётся
> в `app` как единственный источник проводок, `accounting` — надстройка в той же БД и в той же
> транзакции; асинхронная согласованность между ними запрещена. B1 и B2 не приняты.
> Project Memory: `ADR-056`, `DEC-...` не требуется — решение B закрыто здесь и в ADR-056 §8.3.

## 4. Решение C — identity организации

Каноническая цепочка: `public.organization_members.organization_id` → `app.organizations.tenant_id`.

- `organization_members.organization_id` — настоящий organization UUID;
- `app.organizations.tenant_id` — соответствующий tenant UUID;
- `public.companies` не выдаёт tenant identity;
- organization UUID и tenant UUID не подменяют друг друга;
- mapping из JWT или тела запроса не принимается.

Юридическое лицо и CRM-организация — разные сущности. Если accounting нуждается в
нескольких юридических лицах на организацию, вводится модель `company` со явным FK
на canonical organization; её cardinality и правило выбора утверждаются до реализации.

## 5. Решение D — денежные инварианты

Ратифицировано: только `Decimal`; запрет binary floating point; в БД `NUMERIC`;
валюта обязательна и в ISO 4217; молчаливая конвертация запрещена; округление задаётся
контрактом операции.

Не ратифицировано и уходит в P1.2-A и ADR-056: precision/scale, правила округления,
валютные курсы, валюта функциональных операций. Универсальная двухзначная точность
не вводится.

## 6. Решение E — дашборд

До подключения accounting дашборд показывает «Нет данных» / «Accounting не подключён».
Запрещено показывать нулевую выручку вместо отсутствующих данных, выдуманные проводки,
остатки, рассчитанные из стадий CRM, и фиктивную прибыль. Стоимость сделок CRM остаётся
отдельной метрикой с явной подписью; текущая реализация `backend/api/routes/dashboard.py`
этому соответствует.

## 7. Последствия и откат

- P-2.6 меняет только точку монтирования и добавляет флаг; откат — вернуть безусловный
  `include_router` и убрать флаг.
- Любое DDL по `accounting` начинается только после снятия отдельным решением Owner
  DDL/RLS freeze и оформляется отдельной миграцией; bootstrap не редактируется в этом цикле.
  Approval варианта B3 (2026-12-02) сам по себе DDL не разрешает.
- Включение флага требует приёмки P-2.7 и не входит в текущий scope.

## 8. Открытые вопросы

1. ~~B1 / B2 / B3 из п. 3~~ — **закрыто: B3** (Owner, 2026-12-02, см. ADR-056 §8).
2. ~~Cardinality `company` ↔ organization и правило выбора (п. 4).~~ — решено
   2026-12-01 владельцем: **одна организация = одно юридическое лицо**, правило
   `uq_organizations_tenant` сохраняется. Группировка бизнесов (ADR-P2.2-B4)
   откладывается до постMVP и делается надстройкой над этими же API
   (`docs/adr/ADR-059-org-is-legal-entity-and-role-scoped-visibility.md`).
3. Precision/scale по валютам и операции (п. 5, P1.2-A).
4. Нужен ли accounting-событийный consumer при выключенном HTTP API (ADR-055 §6).
