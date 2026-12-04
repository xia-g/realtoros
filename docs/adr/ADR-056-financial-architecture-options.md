---
title: "Financial accounting architecture — periods, balances, reconciliation (Option 3 approved)"
status: APPROVED (Owner, 2026-12-02) — Option 3, Q1–Q5 baseline; implementation NOT authorized (DDL freeze ACTIVE)
date: 2026-11-29
author: RealtorOS Architecture
context: Work item p1-2-b-financial-architecture-adr and wi-p2-adr056-option3. Canonical D9 tables exist; five subject questions Q1–Q5 were answered by the Owner on 2026-12-02. This ADR records the approved architecture (Option 3 in its B3 form) and the open technical details.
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
related: ADR-058 (accounting schema isolation, decision A + B3), ADR-059 (organization = legal entity), ADR-P2.2-B4 (business group, post-MVP)
project_memory: ADR-056 (ARCHITECTURE_DECISIONS.json, approved 2026-12-02)
---

# ADR-056: Financial accounting architecture — periods, balances, reconciliation

> **Статус: APPROVED (Owner, 2026-12-02). Вариант 3 (в форме B3).** Архитектура и
> бизнес-правила Q1–Q5 утверждены. Это **не** разрешение на DDL, миграции или runtime:
> `ADR-P1-002`, DDL/RLS freeze и выключенный accounting feature flag остаются в силе.
> Разделы 3 (сравнение вариантов) и 4 (Deferred) сохранены как исторический контекст
> принятия решения; действующее решение — раздел 8.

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

## 4. Decision (superseded by §8 on 2026-12-02)

> Historical: this section recorded the deferred state before Owner approval. The engineering
> recommendation below was **not** adopted; the Owner approved Option 3 in B3 form (§8).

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


---

## 8. Approved decision (Owner, 2026-12-02) — Option 3 / B3

### 8.1 Decision

**OPTION 3 APPROVED.** `accounting` is a separate bounded context and an **overlay** on the
canonical core; it is not a second ledger.

| Aspect | Approved rule |
|---|---|
| Ledger core | Remains in the canonical `app` schema: `app.ledger_entries`, `app.posting_legs`, `app.chart_of_accounts`, `app.financial_intents` |
| Source of truth | Canonical postings only; no second source of truth for postings |
| Same database | Yes — one PostgreSQL database |
| Transactions | One database transaction for operations spanning `app` and `accounting` |
| Async consistency | **Not allowed** between these components (no event-based eventual consistency) |
| Functional ownership | Periods, balance snapshots, bank reconciliation and tax accruals belong to `accounting` |

This is the B3 form already recorded in ADR-058 (decision A: `accounting` is a separate
bounded context; decision B: B3 — D9 core stays in `app`). Option 1 and Option 2 as written in
§3 are **not** approved: both create new tables inside `app` and require `ALTER` on the frozen
canonical `app.ledger_entries`.

Reference: Project Memory `ADR-056` (ARCHITECTURE_DECISIONS.json), registered through native
MCP on 2026-12-02.

### 8.2 Q1–Q5 baseline rules

**Q1 — Accounting periods.** Calendar-month periods. An administrator can close a period; only
the **Owner** can reopen a closed period. Every close and reopen is audited. Posting into a
closed period is **rejected**, never silently accepted or moved.

**Q2 — Balance snapshots.** Current balances are calculated from `posting_legs`. A balance
snapshot is written when a period closes. No `balance_after` column is added to the canonical
ledger: the stored balance would drift from the postings and become a second source of truth.

**Q3 — Bank reconciliation.** Bank accounts, imported statements, bank transactions and
reconciliation discrepancies belong to the `accounting` bounded context.

**Q4 — Bank transaction to ledger linkage.** A separate reconciliation matching structure is
used. The canonical ledger remains the source of truth, and no duplicate ledger postings are
created for a matched bank transaction.

**Q5 — Tax periods.** Tax accruals are maintained by Accounting Entity and tax period.
Entity-specific tax treatment is preserved; accruals do not create a shared tax context across
entities.

### 8.3 Reconciliations that must hold

**With ADR-058 (ratified here).** Decision A (`accounting` is a separate bounded context) and
decision B3 (D9 core stays in `app`, overlay in `accounting`) are exactly this Option 3. ADR-058
§3's open B-choice is now closed: B3.

**With ADR-059 (organization = legal entity).** Today one organization is one legal entity
(`uq_organizations_tenant`), and dashboard visibility is role-scoped. In the MVP an **Accounting
Entity resolves 1:1 to the caller's organization** (`app.organizations.organization_id`,
tenant from `app.organizations.tenant_id`). No new tenant, organization or ledger identity is
created for this ADR.

**With P-2.2 B4 (business group).** B4 is approved as **post-MVP architecture** and is not built
here. When it lands, these invariants must still hold:

- a Business Group is **not** a taxpayer and **not** an Accounting Entity;
- every accounting operation belongs to **exactly one** Accounting Entity;
- each IP (individual entrepreneur) has its own accounting and tax context;
- both spouses may hold access to both entities and to a shared management dashboard, as the
  approved access model describes;
- accountant access remains **entity-scoped**;
- group access never implies legal ownership, signing authority or tax representation;
- `tenant_id`, `organization_id` and Accounting Entity remain **distinct** concepts; a group is
  not a fourth identity replacing them.

Until B4 exists there is exactly one entity per organization, so the distinction is carried by
naming and by never writing group-level rows into a ledger.

### 8.4 Canonical facts verified for this ADR

- `app.ledger_entries` has no `period_id` and no `balance_after`
  (`backend/migrations/ddl/canonical_schema_bootstrap.sql:1283`), so Q1/Q2 require `accounting`
  objects, not ALTERs of this table.
- `app.posting_legs(account_code, direction IN ('DEBIT','CREDIT'), amount > 0)` (`:1301`) is the
  posting core and the only postings source.
- `app.tax_regimes` exists canonically (`:1314` region; `tax_regime_type` default
  `USN_INCOME`), while `backend/accounting/ddl/accounting_full_schema.sql` declares
  `accounting.tax_regime` keyed by `company_id`. These are two declarations — see §8.5.
- Role codes come only from `backend/services/organization/domain/role_registry.py`
  (`admin`, `manager`, `agent`, `viewer`). `public.organization_members.role_code` is
  `VARCHAR(50)` with no DB CHECK (`:618`), and there is **no `owner` role code**.
- Dashboard visibility (`backend/api/routes/dashboard.py:58`): `admin`/`manager`/`viewer` see the
  organization, `agent` sees owned rows only, unknown roles fail closed.

### 8.5 Open technical details — must be decided before implementation

These are recorded, not invented. None of them is resolved by this ADR.

1. **Owner authorization semantics for Q1.** There is no `owner` role code in the canonical role
   registry. "Only the Owner can reopen a period" therefore needs a canonical authorization
   rule: a new role code, an explicit `is_owner` designation on membership, or a documented
   mapping to an existing code. Until decided, reopen authority has no safe implementation.
2. **Accounting Entity identity under the current schema.**
   `backend/accounting/ddl/accounting_full_schema.sql` keys its tables by `company_id`
   (e.g. `accounting.tax_regime.company_id`), while ADR-059 makes the organization the legal
   entity and canonical companies are legal requisites inside one organization. The accounting
   entity key must be chosen (organization_id now, entity_id later) and the existing
   `company_id` columns reconciled with it. This is the same open point as ADR-058 §8.2.
3. **Tax-regime table ownership.** Canonical `app.tax_regimes` versus declared
   `accounting.tax_regime`. Exactly one must hold the regime of record; the other becomes a
   projection or is removed. No table is created or dropped by this ADR.
4. **Cross-schema reference strategy.** `accounting.*` must reference canonical postings
   (`app.ledger_entries.id`, `app.posting_legs`) without creating a second posting. A
   same-database FK is possible; a soft reference with a reconciler is the alternative already
   used for reconciliation matches. Needs one documented choice, including who validates
   integrity and how orphans are detected.
5. **Period-closing invariants and audit.** Which table records close/reopen, what the audit row
   contains (actor, period, timestamp, reason), whether closed-period rejection is enforced by
   trigger or by the service layer, and how a rejected posting is reported to the caller.
6. **Balance snapshot shape.** Snapshot granularity (account, account+entity, account+period),
   whether snapshots are immutable, and how a recomputation from `posting_legs` is verified
   equal to the snapshot at close time.

### 8.6 Scope and exclusions (explicit)

- **No DDL, no migration, no schema creation** is authorized by this ADR. The DDL/RLS freeze
  (`blk-p1-financial-ddl-freeze`) stays ACTIVE.
- **No accounting HTTP surface** is activated: the P1.1 feature flag stays OFF.
- **No runtime wiring** of `accounting.*` into the application is authorized.
- P1 Accounting is not activated by this approval; production readiness remains NOT VERIFIED.
- The accounting tables already present in `backend/accounting/ddl/accounting_full_schema.sql`
  are not applied by canonical bootstrap and are not part of the acceptance baseline.

### 8.7 Consequences

- The `accounting` bounded context is additive: it can be built and dropped without touching
  canonical postings.
- Cross-schema reads are same-database joins in one transaction; the cost is schema coupling,
  mitigated by views owned by `accounting`.
- Period close becomes the point where snapshot cost is paid; day-to-day balance reads stay
  `SUM` over `posting_legs`.
- `journal_sequences` in `backend/services/accounting/posting.py:37-47` still defines a period
  outside the canonical model and must be consolidated (P1.3-C) before any period logic is
  trusted.
- The five open details in §8.5 are prerequisites for WI-2/impl work on accounting; they are
  tracked as `unresolved_issues` on `wi-p2-adr056-option3`.

### 8.8 What would change this decision

- A requirement for statutory consolidated accounting across entities (B4 group reporting)
  would force a multi-entity ledger dimension; it would extend, not replace, this decision.
- If the same-transaction constraint cannot be met (for example a future split of the accounting
  context onto another database), the "no async consistency" rule would have to be revisited by
  the Owner explicitly.
