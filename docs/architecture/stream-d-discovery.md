# Stream D — Operational Readiness: Architecture Discovery

**Date:** 2026-07-29
**Branch:** `epic3-stream-d-operational-readiness`
**Status:** Discovery Complete
**Principle:** observability → reliability → features

---

## 1. Executive Summary

Epic 3 + Stream 01 + Stream 02 завершены. Event Backbone, Consumer Framework, Dedup, Retry, Canonical Data Contract — работают. Но система **не готова к production** из-за отсутствия operational-контура: correlation не сквозная, observability разорвана, dead-letter не наблюдаем.

**Обнаружено:**
- **7 correlation gaps** — `correlation_id` не проставляется в ключевых точках
- **5 observability gaps** — consumer-логи теряются, нет метрик backlog'а
- **1 critical bug** — двойной вызов `process()` в KnowledgeRuntimeConsumer
- **3 DLQ gaps** — нет API для retry dead-событий, нет мониторинга

---

## 2. Event Backbone Audit

### 2.1 event_outbox — Как хранит correlation

| Аспект | Текущее состояние | Оценка |
|--------|-------------------|:------:|
| `correlation_id` column | **Нет отдельной колонки** — только в `metadata` JSONB | ❌ |
| `causation_id` column | **Нет** | ❌ |
| `EventAdapter.to_integration()` | Пробрасывает `domain_event.correlation_id` → `metadata["correlation_id"]` | ✅ |
| Query по correlation | Требуется `metadata->>'correlation_id'` — **не индексирован** | ⚠️ |

**Вывод:** Correlation существует концептуально, но не indexed и требует JSONB extraction. Нет `causation_id` для отслеживания родительского события.

### 2.2 Publisher — Как читает и доставляет

```
EventPublisher._poll_once()
  ├─ fetch_pending()        → FOR UPDATE SKIP LOCKED
  ├─ _process_outbox_row()  → build IntegrationEvent from row
  │   ├─ dispatch to handlers
  │   ├─ all succeeded → mark_published()
  │   └─ any failed    → mark_failed() (attempts+1, after 3 → dead)
  └─ fetch_failed()         → retry with exponential backoff
```

| Аспект | Текущее состояние | Оценка |
|--------|-------------------|:------:|
| At-least-once delivery | ✅ `mark_published` только после consumer success | ✅ |
| Concurrent publishers | ✅ `FOR UPDATE SKIP LOCKED` | ✅ |
| Exponential backoff | ✅ `backoff_base * 2^(attempts-1)` | ✅ |
| Graceful shutdown | ✅ Drain in-flight, остаются в outbox | ✅ |
| **Логирует correlation_id** | ❌ Нет — логирует только `event_id`, `event_type` | ❌ |
| **Логирует causation** | ❌ Нет | ❌ |

### 2.3 Consumer — Как логирует обработку

| Consumer | Logs event_id | Logs correlation_id | Logs aggregate_id | Status |
|----------|:---:|:---:|:---:|:------:|
| **BaseConsumer** (framework) | ✅ `consumer_processed` | ❌ | ❌ only `event_type` | Базовый фреймворк не логирует correlation |
| **GraphSyncConsumer** | ✅ | ❌ | ✅ `aggregate_id` | Минимальное логирование |
| **DealAccountingConsumer** | ✅ `event_id` | ❌ | ❌ uses `deal_id` from payload | Логирует business ID, не correlation |
| **DealContextResolutionConsumer** | ✅ | ❌ | ❌ uses `document_id` | Логирует business ID, создаёт `deal.accounting_ready` через DomainEventBus (fire-and-forget) |
| **KnowledgeRuntimeConsumer** | ✅ | ❌ | ✅ `aggregate_id` | **BUG: двойной `process()` вызов (строки 73 и 79)** |

**Вывод:** Ни один consumer не логирует `correlation_id` из `event.metadata`. End-to-end tracing невозможен.

---

## 3. Observability Gaps

### 3.1 Где теряется трассировка

| # | Точка разрыва | Файл | Описание |
|---|---------------|------|----------|
| G1 | **Source: document.uploaded** | `api/routes/documents.py:233` | `mark_document_ready()` создаёт DomainEvent с `correlation_id=""`. IntegrationEvent собирается вручную (не через EventAdapter), correlation пуст. |
| G2 | **Source: processing pipeline** | `api/routes/processing.py:128-141` | IntegrationEvent строится вручную в route — не через `EventAdapter`. `correlation_id` берется из DomainEvent (который `""`). |
| G3 | **Source: promote_to_deal** | `api/routes/promote_to_deal.py:186,312` | Прямой INSERT в `event_outbox` — **обходит** IntegrationEvent и EventAdapter полностью. `correlation_id` не устанавливается. |
| G4 | **Publisher → Consumer** | `infrastructure/event_publisher.py:253-303` | Publisher строит IntegrationEvent из row, но не логирует `metadata.correlation_id`. |
| G5 | **Consumer logs** | `infrastructure/consumer_base.py:84-97` | `BaseConsumer.consume()` логирует только `event_id`, `event_type`, `consumer` — не `correlation_id`. |
| G6 | **DCR → Accounting bridge** | `consumers/deal_context_resolution_consumer.py:272-316` | `_emit_accounting_ready()` создаёт правильный forward-link (`correlation_id=parent_event_id`), но эмитит через `DomainEventBus.create_task` — **fire-and-forget, не durable**. Никогда не попадает в outbox. |
| G7 | **Consumer-specific logs** | Все 4 consumer'а | Логируют business ID (deal_id, document_id), но не `correlation_id` из `event.metadata`. |

### 3.2 Consumer Observability — Systemd Journal Gap

**Проблема (подтверждена Architecture Assessment B3):** structlog consumer-логи используют module-level logger names (`backend.infrastructure.consumers.deal_context_resolution_consumer`) которые не перехватываются uvicorn-конфигурацией. Consumer-логи не попадают в systemd journal.

### 3.3 Retry Tracking Gaps

| Аспект | Статус |
|--------|:------:|
| Attempt count в outbox | ✅ `attempts` column инкрементится |
| Backoff delay logging | ✅ `event_retry_backoff` debug log |
| Dead letter event | ✅ `event_dead_letter` ERROR log |
| **Retry success tracking** | ❌ Нет лога "retry succeeded after N attempts" |
| **Outbox backlog metrics** | ❌ Нет health endpoint для pending/failed/dead counts |
| **Alerting threshold** | ❌ Нет — dead события копятся молча |

---

## 4. Correlation Propagation — Full Chain Analysis

### 4.1 Chain: document.uploaded → document.ready → DCR → KR → Accounting

```
┌─────────────────────────────────────────────────────────────────────┐
│ 1. document.uploaded (upload_document)                              │
│    DomainEvent.correlation_id = ""  ← GAP G1                        │
│    IntegrationEvent built manually (NOT via EventAdapter)           │
│    → enqueue to event_outbox                                        │
└─────────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────────────┐
│ 2. Pipeline: OCR → Classify → Extract → Knowledge                  │
│    Pipeline orchestrator HAS correlation_id internally              │
│    BUT DomainEvent created by mark_document_ready() = ""            │
│    → enqueue to event_outbox with correlation_id=""  ← GAP G2       │
└─────────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────────────┐
│ 3. promote_to_deal (re-emits document.ready)                        │
│    Direct INSERT into event_outbox — NO correlation_id  ← GAP G3    │
└─────────────────────────────────────────────────────────────────────┘
                              │
                    ┌─────────┼─────────┬──────────────┐
                    ▼         ▼         ▼              ▼
┌──────────────────────┐ ┌──────────────────────┐ ┌──────────────────────┐ ┌──────────────────────┐
│ GraphSyncConsumer    │ │ DCR Consumer         │ │ KR Consumer          │ │ Accounting Consumer  │
│ Logs: aggregate_id   │ │ Logs: document_id     │ │ Logs: aggregate_id   │ │ Logs: deal_id        │
│ No correlation ← G5  │ │ No correlation ← G5   │ │ No correlation ← G5  │ │ No correlation ← G5  │
│                      │ │ Emits deal.acc.ready  │ │ **BUG: double call** │ │                      │
│                      │ │ via DomainEventBus    │ │                      │ │                      │
│                      │ │ (fire-and-forget) ←G6│ │                      │ │                      │
└──────────────────────┘ └──────────────────────┘ └──────────────────────┘ └──────────────────────┘
```

### 4.2 Correlation Breaks — Summary

| # | Break Point | Correlation State | Fix Priority |
|---|-------------|-------------------|:------------:|
| G1 | `upload_document` / `mark_document_ready` | `correlation_id = ""` (default) | P0 |
| G2 | `processing.py` pipeline completion | `correlation_id = ""` propagated | P0 |
| G3 | `promote_to_deal` outbox INSERT | No correlation_id at all | P0 |
| G4 | Publisher dispatch | Not logged | P1 |
| G5 | All consumer logs | Not logged from metadata | P1 |
| G6 | DCR → accounting bridge | Forward-link correct but fire-and-forget | P1 |
| G7 | Consumer business logs | Only business ID, no correlation | P1 |

---

## 5. Retry / Dead Letter Queue

### 5.1 Как работает retry

**Две независимые системы retry:**

| | Event Outbox (new) | Accounting Events (legacy) |
|---|---|---|
| **Модель** | `event_outbox.attempts` + `status` | `accounting_event.attempt_count` + `processing_state` |
| **Max retries** | 3 (hardcoded in `mark_failed` SQL) | 5 (`RetryPolicy.max_attempts`) |
| **Backoff** | 1s × 2^(attempts-1) | 10s × 2^attempt (max 30min) |
| **DLQ механизм** | status='dead' in same table | `processing_state='failed'` + `next_retry_at=NULL` |
| **Publisher polls** | ✅ Both pending + failed | ✅ Own dispatcher |
| **Конфигурация** | `EventPublisher(max_retries=3, backoff_base=1.0)` | `RetryPolicy(max_attempts=5, initial_backoff_sec=10.0)` |

### 5.2 Dead Letter Queue — Current State

**Event Outbox DLQ:**
- Dead события остаются в `event_outbox` со `status='dead'`
- Логируется `event_dead_letter` на уровне ERROR
- **Нет отдельной DLQ таблицы**
- **Нет API для просмотра или retry**
- `OutboxRepository.retry()` существует, но не подключен к маршруту

**Accounting DLQ (legacy):**
- `accounting.orchestrator.dead_letter` — отдельный модуль
- API: `GET /accounting/dlq` и `POST /accounting/dlq/{id}/reprocess`
- Более зрелая, но в другой подсистеме

### 5.3 Как восстановить dead-события

| Метод | Outbox | Accounting |
|-------|:------:|:----------:|
| SQL (ручной) | ✅ `UPDATE event_outbox SET status='pending', last_error=NULL WHERE id=...` | ✅ |
| Repo метод | ✅ `OutboxRepository.retry(event_id)` | ❌ Отсутствует |
| API endpoint | ❌ **Не существует** | ✅ `POST /accounting/dlq/{id}/reprocess` |
| CLI/admin tool | ❌ | ❌ |

**Gap:** Восстановление dead-событий в Event Backbone возможно только через SQL — нет operational tooling.

### 5.4 Retry Configuration Location

| Параметр | Значение | Где задаётся |
|----------|----------|--------------|
| `max_retries` | 3 | `EventPublisher.__init__()` default + `OutboxRepository.mark_failed()` SQL |
| `backoff_base` | 1.0 | `EventPublisher.__init__()` default |
| `poll_interval` | 1.0s | `main.py` lifespan |
| `batch_size` | 50 | `main.py` lifespan |

**Проблема:** `max_retries=3` захардкожен в SQL внутри `OutboxRepository.mark_failed()` и логике dead-letter в `EventPublisher._process_outbox_row()`. Изменение требует правки кода в двух местах.

---

## 6. Implementation Plan — Minimal Changes for Observability

**Constraints:**
- Без новых ADR
- Без изменения Canonical Data Contract
- Без изменения event_outbox schema
- Минимальные изменения в существующем коде

### Phase 1: Fix Correlation (P0 — 4 changes)

#### 1.1 Auto-generate correlation_id in DomainEvent

**File:** `backend/core/domain_events.py`

```python
@dataclass
class DomainEvent:
    event_type: str
    entity_type: str
    entity_id: UUID
    actor_id: str = "system"
    correlation_id: str = ""  # ← CHANGE DEFAULT
    ...
```

Change default from `""` to auto-generated UUID:

```python
correlation_id: str = field(default_factory=lambda: uuid.uuid4().hex[:16])
```

#### 1.2 Use EventAdapter in processing.py and documents.py

**Files:** `api/routes/processing.py:127-141`, `api/routes/documents.py`

Replace manual `IntegrationEvent(...)` construction with `EventAdapter.to_integration()` — this ensures `correlation_id` is consistently propagated from DomainEvent.

#### 1.3 Add correlation_id to promote_to_deal outbox INSERT

**File:** `api/routes/promote_to_deal.py:186,312`

Add `correlation_id` to JSON payload:

```python
json.dumps({
    "document_id": ...,
    "status": "READY",
    "correlation_id": str(uuid.uuid4()),  # ← ADD
    "profile": profile_parsed,
    "pipeline_stage": "ANALYZED"
})
```

#### 1.4 Log correlation_id in EventPublisher

**File:** `infrastructure/event_publisher.py:278-303`

In `_process_outbox_row()`:

```python
correlation_id = event.metadata.get("correlation_id", "") if event.metadata else ""
logger.debug("event_published", event_id=..., event_type=..., correlation_id=correlation_id)
logger.warning("event_publish_failed", event_id=..., event_type=..., correlation_id=correlation_id)
logger.error("event_dead_letter", event_id=..., event_type=..., correlation_id=correlation_id)
```

### Phase 2: Consumer Observability (P1 — 3 changes)

#### 2.1 Log correlation_id in BaseConsumer

**File:** `infrastructure/consumer_base.py:84-97`

```python
correlation_id = event.metadata.get("correlation_id", "") if event.metadata else ""
logger.info("consumer_processed", consumer=..., event_id=..., event_type=..., correlation_id=correlation_id)
logger.error("consumer_failed", consumer=..., event_id=..., event_type=..., correlation_id=correlation_id, error=...)
```

#### 2.2 Log correlation_id in all consumer implementations

**Files:** All 4 consumers in `infrastructure/consumers/`

Add `correlation_id=event.metadata.get("correlation_id", "")` to each consumer's logger.info calls.

#### 2.3 Fix KnowledgeRuntimeConsumer double-call bug

**File:** `infrastructure/consumers/knowledge_runtime_consumer.py:72-79`

Remove duplicate `await self._service.process(payload)` on line 79. The call on line 72 is sufficient.

### Phase 3: DLQ Operations (P2 — 2 changes)

#### 3.1 Add outbox admin API

**New file:** `api/routes/admin_outbox.py`

```python
@router.get("/outbox/dead")
async def list_dead_events(limit: int = 100):
    ...

@router.post("/outbox/{event_id}/retry")
async def retry_event(event_id: str):
    ...
```

Wires existing `OutboxRepository` methods to API.

#### 3.2 Add outbox backlog to health endpoint

**File:** `core/observability/health.py`

Add `OutboxHealthCheck`:

```python
class OutboxHealthCheck(HealthCheckInterface):
    async def check(self):
        # SELECT COUNT(*) FROM event_outbox WHERE status IN ('pending','failed','dead')
        return {"pending": N, "failed": M, "dead": K}
```

### NOT in Scope (deferred to Stream A)

- New `correlation_id` / `causation_id` columns in `event_outbox`
- OpenTelemetry / distributed tracing
- Schema changes to Canonical Data Contract
- New ADRs
- Accounting event system refactoring
- `embeddings` / `accounting_documents` table creation
- `deal.accounting_ready` durable delivery via outbox (requires architectural decision — how DomainEventBus events become IntegrationEvents)

---

## 7. Bugs Found During Discovery

| # | Bug | File | Severity | Fix Phase |
|---|-----|------|:--------:|:---------:|
| B1 | **Double `process()` call** | `knowledge_runtime_consumer.py:79` | 🔴 Critical | Phase 2 |
| B2 | `deal.accounting_ready` fire-and-forget | `deal_context_resolution_consumer.py:310` | 🟡 Medium | Deferred |
| B3 | `promote_to_deal` bypasses IntegrationEvent | `promote_to_deal.py:186,312` | 🟡 Medium | Phase 1 |
| B4 | `max_retries=3` hardcoded in SQL | `outbox_repository.py:163` | 🟢 Low | Deferred |

---

## 8. Files Referenced

| File | Role |
|------|------|
| `core/integration_event.py` | IntegrationEvent dataclass + EventAdapter |
| `core/domain_events.py` | DomainEvent + DomainEventBus |
| `core/event_registry.py` | Handler registration singleton |
| `core/event_handlers.py` | In-memory sync handlers |
| `models/event_outbox.py` | SQLAlchemy model |
| `repositories/outbox_repository.py` | Outbox CRUD + retry |
| `repositories/consumer_state_repository.py` | Dedup tracking |
| `infrastructure/event_publisher.py` | Polling publisher + backoff |
| `infrastructure/consumer_base.py` | BaseConsumer framework |
| `infrastructure/consumers/graph_sync_consumer.py` | GraphSync consumer |
| `infrastructure/consumers/deal_context_resolution_consumer.py` | DCR consumer |
| `infrastructure/consumers/deal_accounting_consumer.py` | Accounting consumer |
| `infrastructure/consumers/knowledge_runtime_consumer.py` | KR consumer |
| `api/routes/processing.py` | Pipeline → outbox enqueue |
| `api/routes/documents.py` | Upload → outbox enqueue |
| `api/routes/promote_to_deal.py` | Direct outbox INSERT |
| `services/document_lifecycle.py` | Document lifecycle + mark_ready |
| `main.py` | Publisher + consumer registration |
| `migrations/versions/035_event_backbone_tables.py` | DB schema |
| `accounting/orchestrator/dead_letter.py` | Legacy DLQ (comparison) |
| `accounting/orchestrator/retry_policy.py` | Legacy retry (comparison) |
| `docs/architecture/canonical-data-contract.md` | Canonical contract |
| `docs/architecture/architecture_assessment_post_epic3.md` | Previous assessment |
