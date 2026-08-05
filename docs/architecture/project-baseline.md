---
title: "Project Baseline — Platform Baseline v2 (Final)"
status: Approved (final)
date: 2026-08-05
author: RealtorOS Architecture
version: 2.0.0
context: Platform Baseline v2 — финальный статус после HEAD 65de3c5 (Program D D1–D2.6 complete, approved for merge)
based_on:
  - docs/architecture/architecture-freeze-v4.md (Frozen, base 688eb68)
  - docs/architecture/final-verification-v2.md (Approved, 7b68b2d)
  - docs/architecture/program-d-backlog.md (PD-01, PD-02)
  - docs/epics/program-d/d1-search-platform/proposal.md
  - docs/epics/program-d/d2-knowledge-intelligence/proposal.md
  - docs/epics/program-d/d2-knowledge-intelligence/query-model-conditions.md
  - docs/epics/program-b/* (B1–B5)
  - git log (проверено 2026-08-05, HEAD 65de3c5)
---

# Project Baseline — Checkpoint после D2.2

> **Назначение:** зафиксировать **актуальную** стартовую точку проекта (что реально
> сделано и заморожено) и согласованный план следующих веток. Документ —
> **checkpoint, а не архитектурное решение**: ничего не меняет в Freeze v4,
> не добавляет ADR, не трогает код. При расхождении с другими документами
> приоритет у Architecture Freeze v4 и git log.
>
> **Проверено по git log:** все статусы ниже сверены с коммитами, а не
> переписаны из старых планов. Тестовые числа — из фактического прогона
> pytest на HEAD (2026-08-04).

---

## 0. Final status — Platform Baseline v2 (approved for merge)

> **Назначение:** финальный статус Platform Baseline v2 — сверено с git log
> на HEAD `65de3c5` (2026-08-05) и `docs/architecture/final-verification-v2.md`
> (APPROVED, `7b68b2d`). Разделы 1–6 ниже — исторический checkpoint после D2.2
> (2026-08-04); актуальные статусы — в этой секции.

| Позиция | Статус |
|---------|--------|
| **Architecture** | ✅ **APPROVED** — финальная архитектурная верификация v2, `docs/architecture/final-verification-v2.md` (коммит `7b68b2d`) |
| **Program D** | ✅ **COMPLETE (D1–D2.6)** — D1.1–D1.4, D2.1–D2.6 закрыты на ветке `epic3-stream-a-lifecycle-hardening` (см. §3: вердикты D2.2–D2.6 — Done) |
| **Migrations** | ✅ **RESOLVED** — единый Alembic head `048` (forked history 038/046 объединён через `047_merge_038_046`, коммит `65de3c5`) |
| **Merge readiness** | ✅ **READY** — ветка +46 от master; merge commit без переписывания истории |
| **Knowledge API** | ⚠️ **post-merge redeploy required** — production-сервер предшествует D2.4 routes (`e333b38`); redeploy — отдельная задача, вне этого baseline |
| **ADR-043** | 📋 **Draft** — статус не менялся; entry point для Program B5 / Automation Runtime (таблицы и сервисы — открытая работа) |

---

## 1. Актуальное состояние (сверено с git log, HEAD `955bc07`)

| Ветка | HEAD | Отставание от master | Статус |
|-------|------|:--------------------:|--------|
| `epic3-stream-a-lifecycle-hardening` | `955bc07` (D2.2) | +36 | **рабочая ветка — весь Program B/C/D живёт здесь** |
| `master` / `origin/main` | `d423b4a` | — | базовый ствол (knowledge_runtime fix) |
| `epic3-stream-d-operational-readiness` | Stream D complete | — | закрыта (вмержена в рабочую линию) |

> ⚠️ **Факт для планирования:** Program B (B1–B5), Program C и Program D
> (D1, D2.1, D2.2) находятся **на одной рабочей ветке**
> `epic3-stream-a-lifecycle-hardening` (+36 от master), а не на master.
> Перед «официальным» baseline рекомендуется решение по интеграции
> (merge/ff в main) — это организационный шаг, **не** архитектурное изменение.

### 1.1 Что реально закрыто (по git log, хронология)

| Стрим / Программа | Коммиты | Статус |
|-------------------|---------|:------:|
| **Epic 1 — Document Intake** | epic1 streams 0–3, A, B (ранние коммиты) | ✅ Done |
| **Epic 2 — Accounting** | `698055c`, `9d7845f`, ADR-042 Phase 2 | ✅ Done |
| **Epic 3 — Architecture Alignment** | freeze v2/v3/v4, ADR-042/051/052, deal-lifecycle-remediation | ✅ Done |
| **Stream A — Lifecycle Hardening** | `5af6eb9` (discovery), `dbaadf9`, `46838e1` (A1/A2) | ✅ Done |
| **Stream D — Operational Readiness** | `fa9fd1d` (P1), `2b45e2c` (P2), `92ff6c7` (P3) | ✅ Done |
| **Program B — B1 Deal Lifecycle** | `752f73a`, `2959f57`, `756b62a`, `a5c4368` (Phases 1–1.5) | ✅ Done |
| **Program B — B2 Organization** | `aeda53a` (1A), `008a313` (1B) | ✅ Done |
| **Program B — B3 Workflows** | `3abc78d`–`0e1c9b2` (Phases 1–5) + `57d735c` (P0 fix) | ✅ Done |
| **Program B — B4 Product APIs** | `577ac63` (P1), `478da15` (P2), `1ee53c7` (P3) | ✅ Done (Phases 1–3) |
| **Program B — B5 Automation** | `375e139` — **частично** (см. §1.2) | 🟡 Partial |
| **Program C — Knowledge Graph (A–D)** | `02f961d` (b-wave), `5a406a8` (C), `fd076ff` (D) | ✅ Done |
| **Program D — D1 Search** | `ea01953`, `bad45e2`, `03d94bb`, `2ca0bb8` (D1.1–D1.4) | ✅ Done — **166 passed** |
| **Program D — D2.1 Proposal** | `acc1278` | ✅ Done — 🟡 READY WITH CONDITIONS |
| **Program D — D2.2 Query Model** | `955bc07` | ✅ Done — **110 passed** (276 с D1.2) |

### 1.2 Program B — B5 Automation: реальный статус (важно!)

Коммит `375e139` (`feat(b5): Business Automation — consumers + ADR-043`) закрыл
**только фазу consumers + ADR-043**:

- ✅ `SLABreachConsumer`, `ComplianceCheckConsumer`, `CheckpointReminderConsumer`
- ✅ APScheduler активирован в lifespan
- ✅ ADR-043 (Draft), event-contracts.md (16 событий), ownership-matrix.md, proposal.md
- ✅ 17 новых тестов

**НЕ сделано** (по proposal.md B5, Phases 1–2, 4–6):

- ❌ Таблицы `automation_tasks` / `automation_reminders` / `automation_escalations` — **миграций нет** (проверено grep по `backend/migrations/`)
- ❌ TaskOrchestrator / ReminderService / EscalationService по ADR-043 (существующие `TaskOrchestrator`/`EscalationService` в `autonomous_services.py` — legacy Sprint 8 прототип с хардкодом, НЕ ADR-043-сервисы)
- ❌ NotificationService production-адаптеры (email/push/webhook)
- ❌ AutomationScheduler (systemd timer) + idempotency для automated jobs
- ❌ Observability-контур automation failures

> **Вывод:** B5 = «consumers + ADR-043 Draft» (≈ Phase 3 proposal). Полноценный
> Automation Runtime (таблицы, сервисы, scheduler, мониторинг) — **открытая
> работа** (см. §4, ветка B5.x / Program E).

### 1.3 Program D — детали (проверено прогоном pytest на HEAD)

| Подзадача | Артефакт | Тесты |
|----------|----------|:-----:|
| **D1.1** Search Architecture Proposal | `docs/epics/program-d/d1-search-platform/proposal.md` | — |
| **D1.2** Universal Query Model | `backend/application/query/` (`bad45e2`) | в 166 |
| **D1.3** Projection Read Layer | `backend/application/query/projections` (`03d94bb`) | в 166 |
| **D1.4** Universal Search API | `backend/api/routes/search.py` (`2ca0bb8`) | в 166 |
| **D2.1** Knowledge Intelligence Proposal | `docs/epics/program-d/d2-knowledge-intelligence/proposal.md` (`acc1278`) | — |
| **D2.2** Knowledge Query Model | `backend/application/knowledge/query.py` (`955bc07`) | **110 passed** |

```bash
# Фактический прогон (2026-08-04, HEAD 955bc07):
pytest backend/tests/unit/query/       → 166 passed
pytest backend/tests/unit/knowledge/   → 110 passed
pytest .../unit/query/ .../unit/knowledge/ → 276 passed
```

D2.2 вердикт: **🟢 READY для D2.3** (условия в query-model-conditions.md §4).

---

## 2. Frozen architecture (без изменений — ссылка на Freeze v4)

Все решения ниже — **Frozen** (Architecture Freeze v4, 2026-08-02, base `688eb68`).
Baseline **не изменяет** ни одно из них; изменение требует нового ADR.

### 2.1 8 bounded contexts (Freeze v4 §1)

| # | Контекст | Канонический источник | Sole writer |
|:-:|----------|-----------------------|-------------|
| 1 | Document Intake | `public.document_intake` | DocumentLifecycle |
| 2 | Deal Management | `deals`, `deal_participants` | DealLifecycleService (I1/I2, ADR-042) |
| 3 | Organization Domain | `compliance.organization_profiles` | — |
| 4 | Business Workflows | `deal_checkpoints`, `deal_slas` | CheckpointService / SLAService / ComplianceService |
| 5 | Knowledge Runtime (расширен) | `graph_nodes`, `graph_edges` | GraphLifecycleService (nodes) + **KnowledgeEdgeWriter** (edges, I13) |
| 6 | Accounting | `accounting_documents` | DealAccountingConsumer / Service |
| 7 | Automation (ADR-043 Draft) | `automation_*` (таблиц ещё нет) | TaskOrchestrator / ReminderService / EscalationService |
| 8 | Entity Resolution (ADR-051) | `entity_resolutions`, `resolution_reviews`, `resolution_audit_log` | EntityResolutionService (I14) |

### 2.2 Инварианты I1–I15

- **I1/I2** — DealLifecycleService sole writer `deal.status` / `deal.lifecycle_stage` (ADR-042)
- **I3** — `public.document_intake` canonical source
- **I4/I5** — все outbox-события: `correlation_id` (metadata) + `organization_id` (payload)
- **I6–I9** — Playbook read-only; Checkpoint delegating; Compliance gate; SLA tracking
- **I10** — Transactional Outbox — единственный путь публикации
- **I11** — workflow-сервисы делегируют в CheckpointService
- **I12** — correlation chain `document.ready → deal.accounting_ready`
- **I13** — **KnowledgeEdgeWriter — sole writer `graph_edges`** (ADR-052; PD-02 автоматизирует проверку)
- **I14** — Entity Resolution по контракту ADR-051 (identity rules, confidence taxonomy, merge policy)
- **I15** — **query-слой read-only** (KnowledgeQueryService / GraphTraversalService / CrossDocumentIntelligenceService)

### 2.3 Ownership Matrix v4 (ключевое)

| Таблица | Пишет | Запрещено |
|---------|-------|-----------|
| `deals.status` / `deals.lifecycle_stage` | только DealLifecycleService | всем остальным (включая consumers и AI) |
| `public.document_intake` | только DocumentLifecycle | прямым записям из других контекстов |
| `graph_nodes` | только GraphLifecycleService | query-слою (I15), AI-коду |
| `graph_edges` | только KnowledgeEdgeWriter (+ KnowledgeGraphBuilder bootstrap `POST /knowledge/rebuild`) | Workflow/Deal/SLA/Compliance/Automation |
| `entity_resolutions` и др. | только EntityResolutionService | ad-hoc identity-правилам |
| `event_outbox` | emitters через Transactional Outbox (I10) | прямым вызовам брокера |

### 2.4 Event contracts (Freeze v4 §5, Frozen)

`document.ready`, `deal.status_changed`, `deal.accounting_ready`, `checkpoint.completed`
(timeline-хранилище), `sla.breached`/`sla.warning`, `compliance.check_passed`/`check_failed`,
`entity.resolved` (+ `entity.merged`, `entity.review_needed`). Automation-события
(`task.*`, `reminder.*`, `escalation.*`) — по ADR-043 **Draft, не заморожены**.

### 2.5 Query contracts (Freeze v4 §4, Frozen)

`GET /knowledge/entities/{id}`, `GET /knowledge/search`, `GET /knowledge/explain`,
`GET /knowledge/related`, `GET /knowledge/traverse/neighbors`, `GET /knowledge/traverse/paths`.
Pagination B4 `{items, total, limit, offset}`; org-visibility B2/ADR-005; вне контракта —
`POST /knowledge/search` (векторный) и `POST /knowledge/rebuild` (bootstrap).

---

## 3. Прогресс Program D (следующий в очереди)

| Подзадача | Статус | Вердикт |
|-----------|:------:|---------|
| D1 Search Platform (D1.1–D1.4) | ✅ Done | 166 passed; universal search API live |
| D2.1 Knowledge Intelligence Proposal | ✅ Done | 🟡 READY WITH CONDITIONS |
| D2.2 Knowledge Query Model | ✅ Done | 🟢 READY для D2.3 (110 passed) |
| **D2.3 Knowledge Read Layer** | 📋 **Next** | сервисы чтения поверх `query.py` (SQL/traversal/resolution, org-visibility, COUNT+SELECT) |
| D2.4 Timelines & Issues | 📋 Planned | entity/deal/org timelines |
| D2.5 Explainability / Provenance APIs | 📋 Planned | Pydantic-схемы, роуты |
| D2.6 Интеграционная верификация | 📋 Planned | end-to-end |
| PD-01 dead code (`backend/ai/pipeline/`) | 📋 Backlog | совместим с freeze |
| PD-02 I13 automated guard | 📋 Backlog | архитектурный тест sole writer `graph_edges` |

---

## 4. План следующих веток

> Скорректировано по факту: **unified search уже сделан** — не в B4.3, а в
> Program D D1 (`backend/application/query/` + `backend/api/routes/search.py`,
> 166 тестов). Пункт «B4.3 unified search» из старого плана — **closed**.

### B4.4 — API Stabilization (ближайшая, implementation-only)

**Правило: БЕЗ ADR.** B4.4 не меняет архитектурные решения — только стабилизация
существующего Product API. Новых bounded contexts, событий, sole writers — нет.

| Работа | Детали | Критерий |
|--------|--------|----------|
| Интеграционные тесты API | роуты deals/search/workflow/knowledge против реального стека (или testcontainers) | зелёный прогон интеграционного контура |
| Контрактные тесты | фиксация request/response контрактов (B4-пагинация, error-контракт 422, org-scope) | контракт-тесты ловят регрессию формы |
| Performance / smoke | базовые latency-замеры search/list-роутов, smoke-прогон | задокументированные цифры, без деградации |
| Финальная стабилизация | закрытие bypass-хвостов из b4-discovery.md §2 (если остались), единообразие роутов | чистота `Route → ApplicationService → Repository` |

**B4.3 unified search — CLOSED** (реализовано как Program D D1, `2ca0bb8`).

### D2.3 — Knowledge Read Layer (следующий по Program D)

- Сервисы чтения поверх `backend/application/knowledge/query.py` (контракты заморожены D2.2).
- Org-visibility (ADR-005), детерминированная сортировка + tie-breaker (P8), COUNT+SELECT.
- **Без** write-эффектов (I15), без новых писателей `graph_edges` (I13), resolution — read-state (ADR-051).
- Новых ADR не требуется (D2.2 §4a подтверждает аддитивность).

### B5.x / Program E — Automation Runtime

**Факт:** B5 закрыл consumers + ADR-043 Draft; **таблиц и сервисов Automation нет**.
Открытая работа (по B5 proposal Phases 1–2, 4–6):

| Компонент | Статус |
|-----------|:------:|
| Таблицы `automation_tasks` / `automation_reminders` / `automation_escalations` + миграции | ❌ нет |
| TaskOrchestrator / ReminderService / EscalationService (ADR-043, не legacy `autonomous_services.py`) | ❌ нет |
| NotificationService production-адаптеры (email/push/webhook) | ❌ нет |
| AutomationScheduler (systemd timer) + idempotency | ❌ нет |
| Мониторинг automation failures (observability) | ❌ нет |
| Consumers (SLA/Compliance/CheckpointReminder) + APScheduler + 17 тестов | ✅ есть (`375e139`) |

> ⚠️ Принятие **ADR-043** (Draft → Accepted) — предусловие для таблиц/сервисов
> Automation. Это **новый ADR-процесс**, отдельный от B4.4 (там ADR запрещён).

### D3 — Collaboration, D4 — Workspace (дальняя перспектива)

📋 Planned — вне текущего скоупа. Не планировать до закрытия D2.x и Automation Runtime.

---

## 5. Риски (low)

| Риск | Уровень | Митигация |
|------|:-------:|-----------|
| Рабочая ветка `epic3-stream-a-lifecycle-hardening` (+36 от master) не синхронизирована с main | 🟡 low | решить порядок интеграции до B4.4; baseline фиксирует факт |
| ADR-043 Draft — Automation события (`task.*`, `reminder.*`, `escalation.*`) не заморожены | 🟡 low | не эмитить automation-события до принятия ADR-043 |
| D2.3 может «протечь» в write-эффекты | 🟢 low | I15 + архитектурные тесты (PD-02 паттерн) |
| PD-01/PD-02 в бэклоге — I13 проверяется вручную | 🟢 low | PD-02 автоматизирует (без изменения инварианта) |
| Дрейф документации относительно git log | 🟢 low | данный checkpoint сверен с git log; обновлять при каждом D-релизе |

## 6. Правила (обязательные)

1. **B4.4 — без ADR**, только implementation. Любая архитектурная правка → стоп, новый ADR.
2. **Freeze v4 не трогаем:** I1–I15, Ownership Matrix v4, event/query contracts, sole writers.
3. **KnowledgeEdgeWriter — sole writer `graph_edges`** (I13); **EntityResolutionService — sole writer resolution** (I14); **query-слой read-only** (I15).
4. **Программный порядок:** D2.3 → D2.4 → D2.5 → D2.6, затем Automation Runtime (после ADR-043 Accepted).
5. **Каждый D-релиз** — обновлять этот baseline (статусы §1, вердикты §3) и сверять с git log.

---

*Создан 2026-08-04. HEAD `955bc07` (D2.2). Freeze v4 — без изменений. Коммит: `docs: project baseline — checkpoint после D2.2`.*

*Обновлён 2026-08-05 (Platform Baseline v2): Final status — §0, HEAD `65de3c5` (Program D D1–D2.6 complete), APPROVED for merge. Freeze v4 — без изменений. Коммит: `docs: Platform Baseline v2 — final (approved for merge)`.*
