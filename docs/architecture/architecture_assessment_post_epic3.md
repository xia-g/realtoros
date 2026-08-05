# Architecture Assessment — Post Epic 3

**Date:** 2026-07-29
**Status:** Complete
**Author:** Hermes Agent (Architect Assistant)
**Baseline:** Epic 3 (Product Layer Alignment) + Stream 01 + Stream 02

---

## 1. Executive Summary

Epic 3 Product Layer Alignment завершён. Event Backbone, Identity Mapping, Canonical Data Contract — реализованы и проверены. Stream 01 (DCR Debug) и Stream 02 (Knowledge Runtime Debug) исправили бизнес-логику без архитектурных изменений.

Система продемонстрировала E2E работоспособность: Properties=1, Clients=1, DealParticipants=2. Однако выявлены ограничения, блокирующие production readiness: `deal.accounting_ready` не эмитится, Accounting Consumer не срабатывает, consumer observability отсутствует, технический долг не закрыт.

**Рекомендация:** Следующим шагом — **Stream D: Operational Readiness** (observability + audit + accounting integration), затем **Stream A: Lifecycle Hardening** (retry hardening, dead-letter management, idempotency audit), и только потом расширение Product Layer.

---

## 2. Текущее Состояние После Epic 3

### 2.1 Что Работает (Verified E2E)

| Компонент | Статус | Доказательство |
|-----------|:------:|----------------|
| **Document Lifecycle** | ✅ | UPLOADED → VALIDATED → ACCEPTED → READY; 3 документа в БД |
| **Pipeline (OCR→Classify→Extract→Knowledge)** | ✅ | 4 шага выполняются, статус COMPLETED → READY |
| **Event Backbone** | ✅ | Outbox → Publisher → Consumer framework; at-least-once + effectively-once |
| **GraphSyncConsumer** | ✅ | `graph_nodes` создаются для всех 14 event types |
| **DCR — Identity Resolution** | ✅ | `promoted_deal_id` → Deal lookup работает |
| **DCR — Profile Parsing** | ✅ | `profile.profile.sections` контракт восстановлен |
| **DCR — Entity Creation** | ✅ | 1 Property, 2 Clients, 2 DealParticipants созданы |
| **DCR — Deal Update** | ✅ | `property_id` прикреплён к сделке |
| **Knowledge Runtime — Canonical Lookup** | ✅ | JOIN `public.document_intake` via `checksum = file_hash` |
| **Knowledge Runtime — Data Flow** | ✅ | `knowledge_revisions` растут, `projection_store` активен |
| **Canonical Data Contract** | ✅ | `public.document_intake` — single source of truth, enforced |
| **promote_to_deal — Idempotency** | ✅ | `ON CONFLICT DO UPDATE`, re-emit `document.ready` |
| **promote_to_deal — Profile Propagation** | ✅ | JOIN canonical `public.document_intake`, `json.dumps()` + `::jsonb` |
| **Consumer Framework — Retry** | ✅ | Exponential backoff 1s→2s→4s, max 3, dead letter |
| **Consumer Framework — Dedup** | ✅ | `consumer_processed_events` — `INSERT ... ON CONFLICT DO NOTHING` |
| **Epic 3 Freeze Record** | ✅ | 17 ADR accepted, 4 freeze tags, change procedure defined |

### 2.2 17 ADRs — Frozen Under Epic 3

| # | Category | ADR Count |
|---|----------|:---------:|
| Stream 3 — Business Events | Foundation | 1 |
| DCR — Deal Context Resolution | Entity Resolution | 6 |
| KR — Knowledge Runtime | Graph + Embedding + Search | 5 |
| ACC — Accounting Event Integration | Accounting Binding | 5 |
| **Total** | | **17** |

### 2.3 Что НЕ Работает (Блокеры и Ограничения)

| # | Компонент | Проблема | Приоритет | Блокирует |
|---|-----------|----------|:---------:|-----------|
| B1 | `deal.accounting_ready` | Не эмитится — `_emit_accounting_ready()` существует в коде, но не верифицирован в E2E | **P1** | Accounting integration |
| B2 | `DealAccountingConsumer` | Никогда не срабатывает — зависит от B1 | **P1** | Commission/deposit intent |
| B3 | Consumer Observability | structlog consumer-логи не видны в systemd journal — logger names не перехватываются uvicorn | **P3** | Вся отладка consumer'ов |
| B4 | `embeddings` table | Не существует в БД — блокирует embedding pipeline | **High** | Semantic search |
| B5 | `accounting_documents` table | Не существует в БД — блокирует DealAccountingConsumer | **High** | Accounting intent |
| B6 | Pipeline→Accounting sync | Новые документы не синхронизируются в `accounting.document_intake` | **P2** | Data consistency |
| B7 | Double `process()` in KR | `KnowledgeRuntimeConsumer.process()` + `KnowledgeRuntimeService` — двойной вызов | **P2** | Performance |
| B8 | Frontend-Backend Conformance | Import Wizard не вызывает `mark-ready`, lifecycle статусы не отображаются, `analyzeDocument()` клиентский JS | **Medium** | User workflow |
| B9 | Partitions | `ai_call_log`, `agent_tool_calls`, `compliance_audits` — partition DDL не выполнен | **High** | Scalability |

### 2.4 Технический Долг (6 Items, Deferred)

| ID | Item | Risk | Fix Complexity |
|----|------|:----:|:--------------:|
| TD-001 | ConsumerStateRepository — sync psycopg2 | Medium | Low |
| TD-002 | Dual Search Architecture (legacy FTS + embedding) | High | High |
| TD-003 | Dual Accounting Systems (legacy + binding) | High | High |
| TD-004 | KnowledgeRuntimeIntegrator — dead code | Low | Low |
| TD-005 | consumer_processed_events unbounded growth | Medium | Medium |
| TD-006 | GraphSyncConsumer session bug | Low | Low |

### 2.5 Epic 3 Compliance Streams — Status

Epic 3 Accounting Compliance & Reporting предусматривает 11 Streams. Реализованы:

| Stream | Name | Status |
|:------:|------|:------:|
| 1 | Organization Profile | ✅ Done (65/65 tests) |
| 2 | Rules Catalog | ✅ Done (161/161 tests) |
| 3-11 | Business Events, Facts, Eligibility, Dependency, Simulation, Timeline, Reporting, Task, Explainability | ⬜ Not started |

Это **Compliance Streams** (accounting compliance kernel), отличные от Product Layer Alignment, который только что завершён. Они не блокируют, но определяют долгосрочную дорожную карту.

---

## 3. Найденные Ограничения

### 3.1 Архитектурные Ограничения

| # | Ограничение | Описание | Severity |
|---|-------------|----------|:--------:|
| L1 | **Нет Accounting integration** | `deal.accounting_ready` не эмитится → DealAccountingConsumer не работает → нет commission/deposit intent | Critical |
| L2 | **Нет observability контура** | Consumer-логи не доставляются в systemd journal → невозможно дебажить бизнес-логику consumer'ов в production | High |
| L3 | **Dual document tables** | `public.document_intake` (Epic 1) и `public.documents` (Epic 3) — разные UUID, не синхронизированы, Knowledge Runtime использует compatibility layer | High |
| L4 | **Нет operational hardening** | Retry policy реализована, но не протестирована под concurrent load; dead-letter management ручной; нет replay automation | Medium |
| L5 | **Frontend bypasses lifecycle** | Import Wizard не проходит через стандартный lifecycle (`mark-ready`), создаёт документы в обход Backbone | Medium |
| L6 | **Event test coverage** | 5/13 событий покрыты integration-тестами; `property.*`, `client.deleted`, `deal.*` — не тестируются | Medium |
| L7 | **Partition DDL не выполнен** | 3 таблицы должны быть партиционированы по месяцам — не выполнено | Medium |

### 3.2 Неизменяемые Границы (Freeze Constraints)

Следующие границы заморожены и требуют ADR для изменений:

1. **Canonical ownership** — `public.document_intake` is the single source of truth
2. **Event identity rules** — `event.aggregate_id` = `public.document_intake.document_id`; `document.ready` payload contract frozen
3. **Projection responsibilities** — `accounting.document_intake` is a projection, must not replace canonical
4. **Consumer ownership matrix** — 4 consumers, fixed event→consumer mapping
5. **Epic 3 Freeze Record** — change procedure: single-consumer → RFC, cross-consumer → ADR, platform → ADR
6. **Architecture Freeze V1** (ADR-0012) — 10 domain entities, ER Model, Knowledge Graph, Agent frozen
7. **Compliance Kernel** (Epic 3 Foundation) — Organization Profile + Rules Catalog contracts frozen

### 3.3 Неполнота Compliance Kernel

Epic 3 Compliance Kernel (11 Streams) имеет потенциал для радикального расширения системы, но реализованы только Streams 1-2. Streams 3-11 — архитектурно специфицированы, но не реализованы и не блокируют текущую работу.

---

## 4. Candidate Next Streams

### 4.1 Stream A: Lifecycle Hardening

**Scope:** Retry hardening, dead-letter management automation, idempotency audit, replay tooling.

| Component | Current State | Target |
|-----------|--------------|--------|
| Retry policy | Exponential backoff 1s→2s→4s, max 3 | Concurrent load stress test, DLQ auto-cleanup |
| Dead letter | Manual `status='dead'` | Automated DLQ processing, alert on dead events |
| Idempotency | 4-level dedup | Audit all consumers for idempotency edge cases |
| Replay | Manual (clear `consumer_processed_events`) | Replay API / CLI tool |
| Event delivery | At-least-once | Verified effectively-once under concurrent load |

**Плюсы:**
- Закрывает самый острый production risk (потеря/дублирование событий)
- Well-understood scope, низкий риск регрессии
- Не требует архитектурных изменений (ADR-exempt)

**Минусы:**
- Не добавляет user-facing features
- Не решает observability gap (не видно, что hardening работает)
- Может быть избыточным до того, как бизнес-логика полностью стабилизируется

**Оценка:** 3-5 дней, 0 ADR, ~500 LOC + tests

---

### 4.2 Stream B: Product Layer Expansion

**Scope:** Deal lifecycle, workflow engine hardening, SLA enforcement, Deal → Accounting end-to-end.

| Component | Current State | Target |
|-----------|--------------|--------|
| Deal Lifecycle | 10 stages, models exist | Workflow validation hardening |
| Accounting Integration | `_emit_accounting_ready()` stub | Full commission + deposit intent flow |
| SLA Engine | Models exist | SLA enforcement activated |
| Deal → Close | LEAD → CLOSED defined | End-to-end lifecycle proven |

**Плюсы:**
- Максимальная user-facing ценность — сделка от документа до закрытия
- Использует уже построенный Event Backbone
- Deal Lifecycle — центральная продуктовая фича

**Минусы:**
- **Зависит от Accounting Integration (B1+B2)** — не может стартовать пока `deal.accounting_ready` не эмитится
- Требует observability (B3) для отладки
- Высокая сложность — много моделей, сервисов, переходов
- Может потребовать новых ADR (workflow changes)

**Оценка:** 2-3 недели, 1-3 ADR, ~2000 LOC + tests

---

### 4.3 Stream C: Knowledge Graph Alignment

**Scope:** Graph sync audit, entity linking hardening, graph traversal API, dual search consolidation.

| Component | Current State | Target |
|-----------|--------------|--------|
| GraphSync | ✅ Works (GraphSyncConsumer) | Audit all entity types for completeness |
| Knowledge Runtime | Compatibility layer | Native document_intake integration |
| Entity Linking | Not verified | Cross-entity link validation |
| Dual Search | Legacy FTS + embedding hybrid (TD-002) | Unified search abstraction |
| Embedding pipeline | Blocked (no embeddings table) | Full pipeline activation |

**Плюсы:**
- Закрывает крупнейший технический долг (TD-002 — High priority)
- Улучшает AI capabilities (semantic search, graph traversal)
- Knowledge Graph — стратегический дифференциатор

**Минусы:**
- **Зависит от создания `embeddings` table (B4)** — блокирует embedding pipeline
- Dual search consolidation требует ADR + значительного рефакторинга
- Не даёт immediate product value — Knowledge Graph используется AI, а не пользователями напрямую
- Сложность высокая, риск регрессии на graph sync

**Оценка:** 2-3 недели, 1-2 ADR, ~1500 LOC + tests

---

### 4.4 Stream D: Operational Readiness

**Scope:** Consumer observability fix, audit trail completion, metrics dashboard, accounting integration unblocking.

| Component | Current State | Target |
|-----------|--------------|--------|
| **Consumer Observability (B3)** | structlog не попадает в journal | uvicorn logging config fix → visible in `journalctl` |
| **deal.accounting_ready (B1)** | `_emit_accounting_ready()` exists | E2E verified emission |
| **DealAccountingConsumer (B2)** | Never fires | Creates AccountingDocument in READY |
| **embeddings table (B4)** | Missing | DDL migration |
| **accounting_documents table (B5)** | Missing | DDL migration |
| **Audit Trail** | Correlation ID exists | End-to-end audit trace per document→deal→accounting |
| **Metrics** | None | Event throughput, consumer lag, error rate |
| **Health Check** | Not implemented | Consumer health endpoint |

**Плюсы:**
- Разблокирует отладку ВСЕХ consumer'ов (B3) — критический multiplier для всей дальнейшей работы
- Закрывает P1-блокеры: `deal.accounting_ready` (B1), `DealAccountingConsumer` (B2)
- Создаёт недостающие БД-таблицы (B4, B5) — разблокирует Stream A, C
- Низкий архитектурный риск — все изменения в Infrastructure Layer
- 0 ADR — observability, DDL, audit — попадают под exemption в Architecture Freeze V1
- Immediate production value — видимость работы системы

**Минусы:**
- Инфраструктурная работа, не user-facing features
- Не решает бизнес-логику (DCR/KR уже работают после Stream 01/02)

**Оценка:** 3-5 дней, 0 ADR, ~800 LOC + DDL migrations + config

---

### 4.5 Comparative Matrix

| Критерий | Stream A (Hardening) | Stream B (Product) | Stream C (Graph) | Stream D (Ops) |
|----------|:---:|:---:|:---:|:---:|
| **Блокирует ли другой stream** | Нет | Зависит от D | Зависит от D | Разблокирует A, B, C |
| **Product value** | Low | **High** | Medium | Critical (multiplier) |
| **ADR required** | 0 | 1-3 | 1-2 | 0 |
| **Сложность** | Low | High | High | Low |
| **Срок** | 3-5 дней | 2-3 недели | 2-3 недели | 3-5 дней |
| **Риск регрессии** | Low | Medium | Medium | Low |
| **Зависит от** | Ничего | D (B1+B2+B3) | D (B4) | Ничего |
| **Закрывает техдолг** | TD-005 | — | TD-002, TD-004 | TD-001 |

---

## 5. Рекомендация

### Рекомендованный путь: D → A → B (→ C опционально)

```
Stream D: Operational Readiness (Week 1)
    │
    ├── Fix consumer observability (B3)
    ├── Verify deal.accounting_ready emission (B1)
    ├── Activate DealAccountingConsumer (B2)
    ├── Create embeddings + accounting_documents tables (B4, B5)
    └── Add health check + basic metrics
    │
    ▼
Stream A: Lifecycle Hardening (Week 2)
    │
    ├── Retry + DLQ stress test under concurrent load
    ├── Idempotency audit (all 4 consumers)
    ├── Replay automation
    └── consumer_processed_events TTL/partitioning (TD-005)
    │
    ▼
Stream B: Product Layer Expansion (Weeks 3-4)
    │
    ├── Deal Lifecycle → end-to-end validation
    ├── Commission + Deposit intent flow
    ├── Deal → Accounting document chain
    └── SLA enforcement activation
    │
    ▼ (опционально)
Stream C: Knowledge Graph Alignment (Weeks 5-6)
    │
    ├── Dual search consolidation ADR
    ├── Embedding pipeline activation
    ├── Graph sync audit for all entity types
    └── Entity linking hardening
```

### Обоснование

1. **Stream D — критический multiplier.** Без observability невозможно дебажить бизнес-логику. Без `accounting_documents` и `embeddings` таблиц невозможны Stream A (нечего hardening'ить), Stream B (нет accounting integration), Stream C (нет embedding pipeline). Это **единственный stream с нулевыми зависимостями**, который разблокирует все остальные.

2. **Stream A — необходим перед Product Layer.** Production deployment без verified hardening — риск потери/дублирования бизнес-событий. Но hardening имеет смысл только после того, как consumer'ы стабильно работают (что требует Stream D).

3. **Stream B — продуктовая ценность.** Только после того как система наблюдаема (D) и надёжна (A), имеет смысл расширять Product Layer. Deal Lifecycle — это то, что видят пользователи.

4. **Stream C — опционально, после B.** Knowledge Graph Alignment — стратегический, но не блокирующий продукт. Может быть отложен или выполняться параллельно с B.

### Что НЕ делать

- ❌ **Не начинать Stream B (Product Layer) до Stream D.** Без accounting integration `DealAccountingConsumer` никогда не сработает, а без observability невозможно дебажить workflow errors.
- ❌ **Не начинать Epic 3 Compliance Streams 3-11.** Они спроектированы, но не являются немедленным приоритетом. Product Layer Alignment (текущая работа) — отдельный трек.
- ❌ **Не менять canonical ownership.** `public.document_intake` — источник истины. Любые изменения требуют ADR.

---

## 6. Риски и Необходимые ADR

### 6.1 Риски для Stream D

| Risk | Severity | Mitigation |
|------|:--------:|------------|
| `_emit_accounting_ready()` падает из-за нулевых `price`/`commission` | Medium | Log warning + skip accounting_ready if all zeros; не ронять consumer |
| `DealAccountingConsumer` требует accounting binding — может конфликтовать с legacy accounting | Medium | Изолировать в `services/accounting_binding/` (ADR ACC-003); legacy accounting read-only |
| Observability fix ломает uvicorn logging pipeline для других модулей | Low | Добавить consumer-specific logger handler, не менять глобальный конфиг |
| pgvector extension не установлен на проде | Medium | Проверить `CREATE EXTENSION IF NOT EXISTS vector` в миграции |

### 6.2 Риски для Stream A

| Risk | Severity | Mitigation |
|------|:--------:|------------|
| concurrent load ломает sync psycopg2 в ConsumerStateRepository (TD-001) | Medium | Мигрировать на async SQLAlchemy session перед load test |
| Replay automation вызывает дублирование при неправильном dedup | High | Strict idempotency audit ПЕРЕД replay automation |
| TTL на consumer_processed_events роняет replay | Medium | Архивная таблица + TTL only on archived rows |

### 6.3 Риски для Stream B

| Risk | Severity | Mitigation |
|------|:--------:|------------|
| Workflow validation hardening раскрывает баги в существующих Deal моделях | Medium | Snapshot tests для всех 10 stage transition правил |
| SLA enforcement генерирует ложные алерты при неполных данных | Medium | SLA grace period + проверка `deal.price > 0` перед enforcement |
| Deal → Accounting chain разрывается при отсутствии financial_terms | High | Требовать `financial_terms` в profile перед эмиссией `accounting_ready` |

### 6.4 ADR, Необходимые для Следующего Этапа

| ADR | Stream | Тема | Urgency |
|-----|:------:|------|:-------:|
| ADR-017 | D | **Consumer Observability Standard** — logging format, levels, journal integration | **Immediate** |
| ADR-018 | D | **AccountingDocument Schema** — DDL, foreign keys, status flow | **Immediate** |
| ADR-019 | A | **Dead-Letter Queue Policy** — auto-retry vs manual, TTL, alert thresholds | Week 2 |
| ADR-020 | B | **Deal Lifecycle Validation Contract** — stage transition rules, required checkpoints | Week 3 |

Streams D и A — преимущественно implementation-level changes, не требующие архитектурных ADR (exempt under Architecture Freeze V1). Но ADR-017 и ADR-018 рекомендуются для документирования observability стандарта и accounting document schema.

---

## 7. Технический Долг — Приоритет Закрытия

Рекомендованный порядок закрытия технического долга, основанный на выбранной последовательности streams:

| Priority | ID | Item | Stream | Rationale |
|:--------:|----|------|:------:|-----------|
| 1 | TD-001 | ConsumerStateRepository → async SQLAlchemy | D | Блокирует concurrent load testing |
| 2 | TD-005 | consumer_processed_events TTL/partitioning | A | Storage bloat → slow dedup |
| 3 | TD-003 | Dual Accounting Systems | B | Data inconsistency risk |
| 4 | TD-002 | Dual Search Architecture | C | Maintenance burden |
| 5 | TD-004 | KnowledgeRuntimeIntegrator dead code | C | Low — cleanup |
| 6 | TD-006 | GraphSyncConsumer session bug | C | Low — track |

---

## 8. Migration Boundaries (Unchanged)

Следующие компоненты остаются вне scope всех candidate streams:

| Component | Status | Rationale |
|-----------|:------:|-----------|
| Legacy accounting (`services/accounting/`) | ❌ Read-only | New writes go to `services/accounting_binding/` |
| Legacy graph handler (`event_handlers.py`) | ❌ Removed | Replaced by `GraphSyncConsumer` |
| Dual search | ❌ Not consolidated | Stream C scope |
| Accounting posting (JournalEntry → Ledger) | ❌ Phase 2 | Epic 3 scope — AccountingDocument in READY only |
| Approval workflow | ❌ Phase 2 | Compliance Stream scope |
| Epic 3 Compliance Streams 3-11 | ❌ Not prioritized | Separate track |

---

## 9. Metrics Baseline

| Metric | Current | Target (Post Stream D) | Target (Post Stream A) |
|--------|:-------:|:----------------------:|:----------------------:|
| Consumer observability | ❌ No logs in journal | ✅ structlog → journalctl | — |
| deal.accounting_ready emitted | ❌ Not verified | ✅ E2E verified | — |
| AccountingDocument created | ❌ 0 | ✅ 1 per deal | ✅ With retry/DLQ |
| Event loss rate | Unknown (no metrics) | Measured | 0 |
| Consumer processing latency | Unknown | Measured | <5s p99 |
| Dead letter events | Manual only | Automated processing | Automated + alert |
| E2E test: Deal→Accounting | ❌ | ✅ 1 doc | ✅ 10 docs concurrent |
| Production Readiness (arch) | 84/100 | 90/100 | 95/100 |

---

## 10. Conclusion

Epic 3 Product Layer Alignment — успешно завершён. Система достигла архитектурной целостности: Event Backbone, Identity Mapping, Canonical Data Contract — реализованы и проверены.

**Ключевой вывод:** Система готова к production readiness hardening. Дальнейшее развитие должно следовать принципу «observability first, reliability second, features third» — это минимизирует риск и максимизирует скорость разработки.

**Немедленное действие:** Stream D — Operational Readiness (3-5 дней).

---

*End of Architecture Assessment*
