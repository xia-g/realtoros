# Stream D — P0 Design Proposal: EventAdapter, Correlation Lifecycle, promote_to_deal

**Date:** 2026-07-29  
**Branch:** `epic3-stream-d-operational-readiness`  
**Status:** Design Proposal (no code)  
**Scope:** P0 correlation fixes — EventAdapter, correlation lifecycle, promote_to_deal  
**Constraints:** No canonical source changes, no event contract changes, no consumer framework changes

---

## 1. Problem Statement

Stream D Discovery выявил **7 correlation gaps** (G1–G7), из которых **3 критических (P0)** блокируют end-to-end tracing:

1. **G1/G2**: `DomainEvent.correlation_id` defaults to `""` — auto-generation отсутствует, и `EventAdapter.to_integration()` пропускает пустую строку (falsy check на строке 104 `integration_event.py`)
2. **G3**: `promote_to_deal` делает прямой INSERT в `event_outbox`, полностью обходя `EventAdapter` — correlation_id отсутствует
3. **G1/G2 доп.**: `documents.py:234` и `processing.py:128` строят `IntegrationEvent` вручную, а не через `EventAdapter`

**Root cause:** Correlation разорван на уровне источника (source) — `DomainEvent` создаётся с пустым `correlation_id`, и даже там где используется `EventAdapter`, correlation не проставляется из-за falsy check.

---

## 2. EventAdapter Design

### 2.1 Current State (anti-pattern)

```
┌─────────────────────────────────────────────────────────────────┐
│ CURRENT (broken):                                               │
│                                                                 │
│ DomainEvent(correlation_id="")  ← default is ""                 │
│     │                                                           │
│     ├── EventAdapter.to_integration()                           │
│     │   if domain_event.correlation_id:    ← "" is FALSY!       │
│     │       metadata["correlation_id"] = ""                     │
│     │   ❌ correlation_id NOT set in metadata                   │
│     │                                                           │
│     └── Manual IntegrationEvent(...)  ← G1, G2                  │
│         metadata={"correlation_id": domain_event.correlation_id │
│                                      or ""}                     │
│         ❌ correlation_id="" no matter what                     │
│                                                                 │
│ promote_to_deal:  ← G3                                          │
│     INSERT INTO event_outbox (payload) VALUES ('{...}')         │
│     ❌ No correlation_id at all                                 │
└─────────────────────────────────────────────────────────────────┘
```

### 2.2 Target State: EventAdapter as Single Creation Point

**Design principle:** `EventAdapter` становится **единственной точкой создания `IntegrationEvent`** для всей системы. Любой код, которому нужно положить событие в outbox, обязан пройти через `EventAdapter.to_integration()`.

```
┌─────────────────────────────────────────────────────────────────┐
│ TARGET:                                                         │
│                                                                 │
│ DomainEvent(correlation_id=auto_uuid)  ← auto-generated         │
│     │                                                           │
│     └── EventAdapter.to_integration(domain_event)  ← ONE PATH   │
│         ├── correlation_id = domain_event.correlation_id        │
│         │                     or generate_new_uuid()             │
│         ├── causation_id = parent_correlation (if provided)     │
│         ├── metadata.enrichment (producer, schema_version, ts)  │
│         └── → IntegrationEvent (frozen)                         │
│                                                                 │
│ promote_to_deal:                                                │
│     DomainEvent → EventAdapter.to_integration() → outbox.enqueue│
│     ✅ correlation_id present                                   │
└─────────────────────────────────────────────────────────────────┘
```

### 2.3 EventAdapter API Changes

#### 2.3.1 Auto-generate correlation_id

**`DomainEvent.correlation_id` default change:**

```
BEFORE:  correlation_id: str = ""
AFTER:   correlation_id: str = field(default_factory=lambda: uuid.uuid4().hex[:16])
```

**Rationale:**
- Короткий 16-char hex (8 bytes) — достаточная уникальность для tracing, не перегружает логи
- `uuid.uuid4().hex[:16]` — первые 16 символов UUID4 (≈ 2^64 пространство)
- Все DomainEvent'ы получают correlation_id автоматически
- Не ломает существующих потребителей — они просто начнут получать непустые значения

**`EventAdapter.to_integration()` logic change:**

```
BEFORE:
    if domain_event.correlation_id:                    # falsy check — "" пропускается
        event_metadata["correlation_id"] = domain_event.correlation_id

AFTER:
    # Always set correlation_id — generate if missing
    corr_id = domain_event.correlation_id or uuid.uuid4().hex[:16]
    event_metadata["correlation_id"] = corr_id
```

#### 2.3.2 causation_id Propagation

Добавить опциональный параметр `parent_event_id` в `EventAdapter.to_integration()`:

```python
@staticmethod
def to_integration(
    domain_event: DomainEvent,
    aggregate_type: str | None = None,
    metadata: dict | None = None,
    parent_event_id: str | None = None,   # NEW: causation link
) -> IntegrationEvent:
```

**Behaviour:**
- Если `parent_event_id` передан → записать в `metadata["causation_id"]`
- Это позволяет проследить цепочку: `document.uploaded → document.ready → deal.accounting_ready`
- `causation_id` всегда указывает на `event_id` родительского `IntegrationEvent`
- **Отличие от correlation_id:** correlation_id — сквозной для всей цепочки (один UUID на весь flow), causation_id — ссылка на непосредственного родителя

```
Пример цепочки:
  Upload (corr=A, event_id=e1, causation=None)
    → Pipeline (corr=A, event_id=e2, causation=e1)
      → DCR (corr=A, event_id=e3, causation=e2)
        → Accounting (corr=A, event_id=e4, causation=e3)
```

#### 2.3.3 Metadata Enrichment

`EventAdapter.to_integration()` всегда добавляет:

| Metadata field     | Source                                      | When                          |
|---------------------|---------------------------------------------|-------------------------------|
| `correlation_id`    | `domain_event.correlation_id` or auto-gen   | Always                        |
| `causation_id`      | `parent_event_id` param                     | If provided                   |
| `schema_version`    | `1` (default)                               | Always                        |
| `producer`          | `"domain"` (default) or override via param  | Always                        |
| `adapter_version`   | `"1.0"`                                     | Always (new)                  |
| `generated_at`      | `datetime.now(timezone.utc).isoformat()`    | Always (new)                  |

**`generated_at`** — временная метка момента создания `IntegrationEvent`, независимая от `occurred_at` (которая относится к доменному событию). Полезна для диагностики задержек в pipeline.

### 2.4 Migration of Manual IntegrationEvent Constructions → EventAdapter

**Affected files:**

| File | Lines | Current | Target |
|------|-------|---------|--------|
| `documents.py` | 233–247 | `IntegrationEvent(...)` manual | `EventAdapter.to_integration(domain_event)` |
| `processing.py` | 127–141 | `IntegrationEvent(...)` manual | `EventAdapter.to_integration(domain_event)` |
| `document_lifecycle.py` | 191–209 | `build_integration_event_from_domain()` | **Delete function** — replaced by `EventAdapter.to_integration()` |

**Pattern for callers:**

```python
# BEFORE (documents.py:233-247, processing.py:127-141):
integration_event = IntegrationEvent(
    event_id=uuid.uuid4(),
    event_type=domain_event.event_type,
    aggregate_type="Document",
    aggregate_id=doc.document_id,
    occurred_at=domain_event.occurred_at or datetime.now(timezone.utc),
    version=1,
    payload=domain_event.payload,
    metadata={
        "schema_version": 1,
        "producer": "document-lifecycle",
        "correlation_id": domain_event.correlation_id or "",
    },
)

# AFTER:
integration_event = EventAdapter.to_integration(
    domain_event,
    aggregate_type="Document",
    metadata={"producer": "document-lifecycle"},
)
```

**Semantic equivalence:**
- `aggregate_type` = `"Document"` (explicit override)
- `aggregate_id` = `str(domain_event.entity_id)` — событие использует `entity_id`, который должен быть `doc.document_id`
- `correlation_id` — auto-generated + propagated
- `producer` — переопределён на `"document-lifecycle"`

**⚠️ Critical check:** `mark_document_ready()` currently sets `entity_id=uuid.uuid4()` (line 162 of `document_lifecycle.py`), but for `EventAdapter` to work correctly with `aggregate_id`, the `entity_id` must be `doc.document_id`. This needs to be fixed:

```
BEFORE:  entity_id=uuid.uuid4(),    # ❌ random UUID, not the document ID
AFTER:   entity_id=UUID(doc.document_id),  # ✅ canonical document ID

NOTE: doc.document_id is a string — must be parsed as UUID or DomainEvent.entity_id
      type should be changed to str for consistency.
```

**This is the only semantic change to `mark_document_ready()`** — `entity_id` changes from random UUID to the actual document UUID.

---

## 3. Correlation ID Lifecycle

### 3.1 Full Chain: Creation → Propagation → Logging

```
┌──────────────────────────────────────────────────────────────────────────────┐
│ CORRELATION LIFECYCLE                                                        │
│                                                                              │
│ 1. CREATION                                                                  │
│    ┌──────────────────────────────────────────┐                              │
│    │ DomainEvent.__init__()                    │                              │
│    │   correlation_id = uuid.uuid4().hex[:16]  │  ← auto (default_factory)   │
│    │   OR explicit override by caller          │                              │
│    └──────────────┬───────────────────────────┘                              │
│                   │                                                          │
│ 2. PROPAGATION (via EventAdapter.to_integration)                             │
│    ┌──────────────────────────────────────────┐                              │
│    │ metadata["correlation_id"] =              │                              │
│    │   domain_event.correlation_id             │                              │
│    │   or uuid.uuid4().hex[:16]               │  ← fallback if missing       │
│    │                                          │                              │
│    │ IF parent_event_id:                      │                              │
│    │   metadata["causation_id"] = parent_id   │  ← chain link                │
│    └──────────────┬───────────────────────────┘                              │
│                   │                                                          │
│ 3. STORAGE (OutboxRepository.enqueue)                                        │
│    ┌──────────────────────────────────────────┐                              │
│    │ INSERT INTO event_outbox (..., metadata)  │                              │
│    │ metadata = {"correlation_id": "...", ...} │  ← JSONB column              │
│    └──────────────┬───────────────────────────┘                              │
│                   │                                                          │
│ 4. DELIVERY (EventPublisher._process_outbox_row)                             │
│    ┌──────────────────────────────────────────┐                              │
│    │ event = IntegrationEvent.from_row(row)    │                              │
│    │ logger.debug("event_published",           │                              │
│    │   correlation_id=event.metadata.get(      │  ← LOG                       │
│    │     "correlation_id"))                    │                              │
│    │ → dispatch to handler(event)              │  ← consumer gets event       │
│    └──────────────┬───────────────────────────┘                              │
│                   │                                                          │
│ 5. CONSUMPTION (BaseConsumer.consume)                                        │
│    ┌──────────────────────────────────────────┐                              │
│    │ logger.info("consumer_processed",         │                              │
│    │   correlation_id=event.metadata.get(      │  ← LOG                       │
│    │     "correlation_id"))                    │                              │
│    │ → self._process(event)                    │  ← business logic            │
│    └──────────────┬───────────────────────────┘                              │
│                   │                                                          │
│ 6. FORWARD CHAIN (DCR → Accounting)                                          │
│    ┌──────────────────────────────────────────┐                              │
│    │ DCR consumer creates DomainEvent with:    │                              │
│    │   correlation_id = parent.metadata.       │  ← propagate same corr_id    │
│    │     get("correlation_id")                 │                              │
│    │   → EventAdapter.to_integration(          │                              │
│    │       domain_event,                       │                              │
│    │       parent_event_id=parent.event_id)    │  ← causation link            │
│    └──────────────────────────────────────────┘                              │
│                                                                              │
│ 7. END-TO-END QUERY                                                         │
│    ┌──────────────────────────────────────────┐                              │
│    │ SELECT * FROM event_outbox               │                              │
│    │ WHERE metadata->>'correlation_id' = :cid │  ← find full chain            │
│    │ ORDER BY created_at                      │                              │
│    └──────────────────────────────────────────┘                              │
└──────────────────────────────────────────────────────────────────────────────┘
```

### 3.2 Correlation ID Through Each Pipeline Stage

```
Stage 1: upload_document
  DomainEvent.correlation_id = "a1b2c3d4e5f6a7b8"  (auto-generated)
  → EventAdapter.to_integration(domain_event)
  → event_outbox: metadata.correlation_id = "a1b2c3d4e5f6a7b8"

Stage 2: processing pipeline (mark_document_ready)
  DomainEvent(entity_id=doc.document_id, correlation_id="")  ← caller must pass
  → EventAdapter.to_integration(domain_event)
  → event_outbox: metadata.correlation_id = auto-gen OR propagated
  
  NOTE: Pipeline currently creates a NEW DomainEvent in mark_document_ready().
  To propagate correlation, caller (processing.py) must pass the original
  correlation_id through to mark_document_ready() or EventAdapter.

Stage 3: promote_to_deal (re-emits document.ready)
  DomainEvent(event_type="document.ready", ...)
  → EventAdapter.to_integration(domain_event)
  → event_outbox: metadata.correlation_id = auto-gen

Stage 4: DCR consumer
  Receives IntegrationEvent with metadata.correlation_id
  → Logs correlation_id
  → Emits deal.accounting_ready via DomainEvent:
      correlation_id = incoming.metadata.get("correlation_id")  ← propagate
  → EventAdapter.to_integration(domain_event, parent_event_id=incoming.event_id)
  → event_outbox: metadata.correlation_id = SAME, metadata.causation_id = parent

Stage 5: Accounting consumer
  Receives IntegrationEvent with metadata.correlation_id
  → Logs correlation_id
```

### 3.3 Logging Standard

Every component that touches an event MUST log `correlation_id`:

| Component | Log event | Fields |
|-----------|-----------|--------|
| Source (upload/pipeline/promote) | `domain_event_created` | `correlation_id`, `event_type`, `entity_id` |
| EventAdapter | `integration_event_created` | `correlation_id`, `causation_id`, `event_type` |
| OutboxRepository | `outbox_enqueued` | `correlation_id`, `event_id`, `event_type` |
| EventPublisher | `event_published` | `correlation_id`, `event_id`, `event_type`, `handler` |
| EventPublisher | `event_publish_failed` | `correlation_id`, `event_id`, `error` |
| EventPublisher | `event_dead_letter` | `correlation_id`, `event_id`, `attempts` |
| BaseConsumer | `consumer_processed` | `correlation_id`, `event_id`, `event_type`, `consumer` |
| BaseConsumer | `consumer_failed` | `correlation_id`, `event_id`, `event_type`, `consumer`, `error` |
| DCR Consumer (business) | `deal_context_resolved` | `correlation_id`, `deal_id`, `document_id` |
| DCR Consumer (bridge) | `deal_accounting_ready_emitted` | `correlation_id`, `deal_id`, `causation_id` |
| Accounting Consumer | `accounting_ready_processed` | `correlation_id`, `deal_id` |

---

## 4. promote_to_deal Fix

### 4.1 Current State (Gap G3)

```python
# promote_to_deal.py:186 (idempotent re-emit)
await conn.execute(
    """INSERT INTO event_outbox (event_type, aggregate_id, payload, status, created_at)
    VALUES ('document.ready', $1, $2::jsonb, 'pending', NOW())
    ON CONFLICT (aggregate_id, event_type) DO UPDATE
    SET status = 'pending', created_at = NOW()""",
    row["document_id"],
    json.dumps({"document_id": str(row["document_id"]), "status": "READY"}),
)

# promote_to_deal.py:312 (new deal creation)
await conn.execute(
    """INSERT INTO event_outbox (event_type, aggregate_id, payload, status, created_at)
    VALUES ('document.ready', $1, $2::jsonb, 'pending', NOW())
    ON CONFLICT (aggregate_id, event_type) DO UPDATE
    SET status = 'pending', created_at = NOW()""",
    public_document_id,
    json.dumps({
        "document_id": str(public_document_id),
        "status": "READY",
        "extracted_fields": extracted,
        "profile": profile_parsed,
        "pipeline_stage": "ANALYZED"
    }),
)
```

**Problems:**
1. Прямой INSERT в `event_outbox` — обходит `IntegrationEvent`, `EventAdapter`, `OutboxRepository.enqueue()`
2. Нет `correlation_id` в `metadata` — tracing разрывается
3. Нет `aggregate_type` — вставка работает только потому что в БД нет NOT NULL на других колонках
4. Нет `event_id` — полагается на `gen_random_uuid()` DEFAULT
5. Нет `metadata` колонки в INSERT — дефолтное `'{}'`

### 4.2 Target State: EventAdapter Integration

**Design approach:** `promote_to_deal` создаёт `DomainEvent` → передаёт в `EventAdapter.to_integration()` → использует `OutboxRepository.enqueue()`.

```python
# TARGET PATTERN for promote_to_deal

# 1. Create DomainEvent with proper correlation
from backend.core.domain_events import DomainEvent, EVENT_DOCUMENT_READY
from backend.core.integration_event import EventAdapter
from backend.repositories.outbox_repository import OutboxRepository

domain_event = DomainEvent(
    event_type=EVENT_DOCUMENT_READY,
    entity_type="document",
    entity_id=UUID(public_document_id),  # canonical document ID
    actor_id="system",
    payload={
        "document_id": str(public_document_id),
        "status": "READY",
        "extracted_fields": extracted,
        "profile": profile_parsed,
        "pipeline_stage": "ANALYZED",
    },
    # correlation_id auto-generated by default_factory
)

# 2. Convert to IntegrationEvent via EventAdapter
integration_event = EventAdapter.to_integration(
    domain_event,
    aggregate_type="Document",
    metadata={"producer": "promote-to-deal"},
)

# 3. Enqueue via OutboxRepository (uses standard INSERT with all columns)
outbox_repo = OutboxRepository(dsn)
outbox_repo.enqueue(integration_event, conn=conn)
```

### 4.3 Idempotency Preservation

**Current idempotency mechanism:**
```sql
ON CONFLICT (aggregate_id, event_type) DO UPDATE
SET status = 'pending', created_at = NOW()
```

**Target idempotency mechanism:** Use `OutboxRepository.enqueue()` which does a plain INSERT — this would fail on duplicate `event_id` (PK). We need to ADD the `ON CONFLICT` guard to `OutboxRepository.enqueue()`:

```sql
-- Updated enqueue() SQL:
INSERT INTO event_outbox (
    id, event_type, aggregate_type, aggregate_id,
    payload, metadata, status
) VALUES (
    %s, %s, %s, %s,
    %s::jsonb, %s::jsonb, 'pending'
)
ON CONFLICT (id) DO UPDATE
SET status = 'pending',
    metadata = EXCLUDED.metadata,
    created_at = NOW()
```

**Why `ON CONFLICT (id)` instead of `(aggregate_id, event_type)`:**
- `event_id` (stored as `id`) — уникальный идентификатор IntegrationEvent
- `(aggregate_id, event_type)` — не уникален: несколько вызовов `promote_to_deal` с одним `document_id` должны создавать разные события с разными `event_id`, что и происходит
- Idempotency через `ON CONFLICT (id)` гарантирует, что повторный вызов с тем же `IntegrationEvent.event_id` — no-op (или refresh status)
- `promote_to_deal` при каждом вызове создаёт **новый** `DomainEvent` → **новый** `IntegrationEvent` с новым `event_id` — поэтому `ON CONFLICT (id)` не будет мешать

**Alternative:** Хранить `event_id` в промоуте (например, в поле `promoted_deal_id`) и при ре-энтри проверять — если уже промоутили, re-emit с тем же `event_id`. Но это усложняет логику промоута. Проще: каждый вызов создаёт новый event_id.

### 4.4 Two Insertion Points — Unified

promote_to_deal имеет два места вставки в event_outbox:

1. **Line 186** — idempotent re-emit (deal уже существует)
2. **Line 312** — новый deal создан

Оба должны использовать одинаковый паттерн:

```
DomainEvent → EventAdapter.to_integration() → OutboxRepository.enqueue()
```

Разница только в payload:
- **Re-emit (line 186):** payload = `{"document_id": ..., "status": "READY"}`
- **New deal (line 312):** payload = `{"document_id": ..., "status": "READY", "extracted_fields": ..., "profile": ..., "pipeline_stage": "ANALYZED"}`

Оба получают `correlation_id` через auto-generation в `DomainEvent`.

---

## 5. Backward Compatibility

### 5.1 Existing Events Without correlation_id

**Ситуация:** В продакшене (или тестовой среде) могут существовать события в `event_outbox`, `business_events`, и `consumer_processed_events` у которых `metadata` не содержит `correlation_id` (пустой JSONB `'{}'` или отсутствует ключ).

**Стратегия:** Никаких действий не требуется — backward compatibility достигается через:

1. **`correlation_id` — nullable (в JSONB metadata)**
   - Отсутствие ключа в JSONB не ломает reads: `metadata->>'correlation_id'` возвращает `NULL`
   - Код всегда проверяет: `event.metadata.get("correlation_id", "")` — безопасно

2. **Новые события получают correlation_id автоматически**
   - `DomainEvent` default_factory гарантирует auto-generation
   - `EventAdapter.to_integration()` гарантирует propagation
   - Миграция существующих событий не требуется — они останутся с пустым correlation_id

3. **Поиск по correlation_id**
   - `WHERE metadata->>'correlation_id' = :cid` — находит только новые события (со старыми correlation_id=NULL запрос просто не найдёт их)
   - Для полной картины: `WHERE metadata->>'correlation_id' = :cid OR metadata->>'correlation_id' IS NULL` + фильтрация по aggregate_id

### 5.2 Миграция не требуется

| Аспект | Действие |
|--------|----------|
| Схема БД | Без изменений — `correlation_id` в JSONB `metadata`, а не в отдельной колонке |
| Event contract | Без изменений — `metadata` поле уже существует в `IntegrationEvent` |
| Consumer framework | Без изменений — `BaseConsumer` получает тот же `IntegrationEvent` объект |
| publisher | Без изменений в логике доставки — только добавляется logging |
| Существующие записи | Остаются как есть — с пустым correlation_id |

### 5.3 Что произойдёт с потребителями

| Consumer | Impact |
|----------|--------|
| GraphSyncConsumer | Без изменений — correlation_id не используется |
| DealContextResolutionConsumer | Без изменений — получает correlation_id в event.metadata, может игнорировать |
| KnowledgeRuntimeConsumer | Без изменений |
| DealAccountingConsumer | Без изменений |

---

## 6. Test Plan

### 6.1 Unit Tests

#### T1: EventAdapter generates correlation_id when missing

```
Given: DomainEvent(correlation_id="")
When:  EventAdapter.to_integration(domain_event)
Then:  integration_event.metadata["correlation_id"] is non-empty 16-char hex
       integration_event.metadata["schema_version"] == 1
       integration_event.metadata["producer"] == "domain"
       integration_event.metadata["adapter_version"] == "1.0"
```

#### T2: EventAdapter propagates existing correlation_id

```
Given: DomainEvent(correlation_id="abc123def4567890")
When:  EventAdapter.to_integration(domain_event)
Then:  integration_event.metadata["correlation_id"] == "abc123def4567890"
```

#### T3: EventAdapter sets causation_id when parent_event_id provided

```
Given: DomainEvent(correlation_id="abc123")
When:  EventAdapter.to_integration(domain_event, parent_event_id="parent-uuid")
Then:  integration_event.metadata["correlation_id"] == "abc123"
       integration_event.metadata["causation_id"] == "parent-uuid"
```

#### T4: EventAdapter without parent_event_id — no causation_id

```
Given: DomainEvent(correlation_id="abc123")
When:  EventAdapter.to_integration(domain_event)  # no parent_event_id
Then:  "causation_id" NOT in integration_event.metadata
```

#### T5: DomainEvent auto-generates correlation_id

```
Given: DomainEvent(event_type="test", entity_type="doc", entity_id=uuid4())
When:  No correlation_id explicitly set
Then:  domain_event.correlation_id is non-empty 16-char hex
       domain_event.correlation_id != ""
```

#### T6: DomainEvent respects explicit correlation_id

```
Given: DomainEvent(..., correlation_id="explicit-id")
Then:  domain_event.correlation_id == "explicit-id"
```

### 6.2 Integration Tests

#### T7: correlation_id survives upload → outbox round-trip

```
Given: Upload document via POST /documents/upload + mark-ready
When:  Check event_outbox for the document.ready event
Then:  metadata->>'correlation_id' is non-empty
       metadata->>'correlation_id' matches the correlation_id in logs
```

#### T8: correlation_id survives processing pipeline → outbox

```
Given: Start pipeline POST /processing/pipelines/start/{doc_id}
When:  Pipeline completes, check event_outbox
Then:  metadata->>'correlation_id' is non-empty
```

#### T9: correlation_id survives promote_to_deal → outbox (new deal)

```
Given: POST /documents/{doc_id}/promote-to-deal (new deal)
When:  Check event_outbox
Then:  metadata->>'correlation_id' is non-empty
       metadata->>'producer' == "promote-to-deal"
```

#### T10: correlation_id survives promote_to_deal → outbox (re-emit)

```
Given: POST /documents/{doc_id}/promote-to-deal (existing deal)
When:  Check event_outbox — event re-emitted
Then:  metadata->>'correlation_id' is non-empty
```

#### T11: OutboxRepository.enqueue() idempotency

```
Given: IntegrationEvent with event_id=X
When:  outbox_repo.enqueue(event) twice with same event_id
Then:  Second call does not raise IntegrityError
       Row still exists with status='pending' (refreshed)
```

#### T12: Publisher logs correlation_id

```
Given: Event in outbox with metadata.correlation_id="test-corr-123"
When:  Publisher polls and processes the event
Then:  Log contains "event_published" with correlation_id="test-corr-123"
```

#### T13: Consumer logs correlation_id

```
Given: IntegrationEvent with metadata.correlation_id="test-corr-123"
When:  BaseConsumer.consume() processes event
Then:  Log contains "consumer_processed" with correlation_id="test-corr-123"
```

### 6.3 E2E Tests

#### T14: Full chain — search by correlation_id returns complete trace

```
Given: Upload document → process pipeline → promote_to_deal
When:  Extract correlation_id from any event in the chain
       Query: SELECT * FROM event_outbox
              WHERE metadata->>'correlation_id' = :correlation_id
              ORDER BY created_at
Then:  Returns all events in the chain:
       - document.ready (from upload)
       - document.ready (from pipeline completion)
       - document.ready (from promote_to_deal)
       At least 3 events with same correlation_id
```

#### T15: Correlation chain survives consumer→new event

```
Given: DCR consumer processes document.ready with correlation_id=C
When:  DCR emits deal.accounting_ready via EventAdapter
Then:  New event in outbox has:
       metadata->>'correlation_id' == C  (same correlation)
       metadata->>'causation_id' == parent.event_id  (chain link)
```

#### T16: End-to-end query by correlation_id

```
Given: Full chain completed: upload → pipeline → promote → DCR → Accounting
When:  SELECT * FROM event_outbox
       WHERE metadata->>'correlation_id' = :cid
       ORDER BY created_at
Then:  5+ events returned (upload doc.ready, pipeline doc.ready, promote doc.ready,
       deal.accounting_ready, ...)
       All events ordered by time
```

---

## 7. Out of Scope (Deferred to P1/P2)

| Item | Reason |
|------|--------|
| `correlation_id` / `causation_id` as separate columns in `event_outbox` | Schema change — requires migration, deferred to Stream A |
| Index on `metadata->>'correlation_id'` | Performance optimisation — deferred to Stream A |
| OpenTelemetry / distributed tracing | Requires infrastructure changes — deferred to Stream A |
| DCR → Accounting bridge to use outbox (instead of fire-and-forget DomainEventBus) | Architectural decision — G6 is P1, not P0 |
| Consumer-specific business logging with correlation_id (G7) | P1 — depends on BaseConsumer logging being in place first |
| Dead Letter Queue API (Phase 3) | P2 — separate concern |

---

## 8. Files Modified

| File | Change Type | Description |
|------|------------|-------------|
| `backend/core/domain_events.py:30` | **CHANGE** | `correlation_id` default → `field(default_factory=lambda: uuid.uuid4().hex[:16])` |
| `backend/core/integration_event.py:74-116` | **CHANGE** | `EventAdapter.to_integration()` — always set correlation_id, add `parent_event_id`, enrichment |
| `backend/services/document_lifecycle.py:162` | **CHANGE** | `entity_id=uuid.uuid4()` → `entity_id=UUID(doc.document_id)` |
| `backend/services/document_lifecycle.py:191-209` | **DELETE** | Remove `build_integration_event_from_domain()` — replaced by EventAdapter |
| `backend/api/routes/documents.py:233-247` | **REPLACE** | Manual `IntegrationEvent(...)` → `EventAdapter.to_integration()` |
| `backend/api/routes/processing.py:127-141` | **REPLACE** | Manual `IntegrationEvent(...)` → `EventAdapter.to_integration()` |
| `backend/api/routes/promote_to_deal.py:186` | **REPLACE** | Direct INSERT → `DomainEvent` + `EventAdapter` + `OutboxRepository.enqueue()` |
| `backend/api/routes/promote_to_deal.py:312` | **REPLACE** | Direct INSERT → `DomainEvent` + `EventAdapter` + `OutboxRepository.enqueue()` |
| `backend/repositories/outbox_repository.py:36-83` | **CHANGE** | `enqueue()` — add `ON CONFLICT (id) DO UPDATE` for idempotency |
| `backend/infrastructure/event_publisher.py:253-303` | **CHANGE** | Add `correlation_id` to all log statements |
| `backend/infrastructure/consumer_base.py:84-97` | **CHANGE** | Add `correlation_id` to `consumer_processed` and `consumer_failed` logs |

---

## 9. Design Decisions

| Decision | Rationale |
|----------|-----------|
| `correlation_id` = 16-char hex, not full UUID | Short enough for readable logs, 2^64 space sufficient for tracing |
| `correlation_id` in JSONB metadata, not separate column | No schema migration needed, backward compatible |
| `EventAdapter` as single creation point | Prevents drift, enforces metadata enrichment |
| `causation_id` separate from `correlation_id` | Different semantics: correlation = end-to-end flow ID, causation = parent event |
| Auto-gen correlation in `DomainEvent`, not `EventAdapter` | Domain event is the source of truth; if someone creates DomainEvent directly, it still gets correlation |
| `ON CONFLICT (id)` not `(aggregate_id, event_type)` | Each IntegrationEvent has unique event_id; promote_to_deal creates new event each call |
| No migration script needed | `correlation_id` nullable in JSONB — old events stay as-is, new events get correlation |

---

## 10. Validation Checklist

- [ ] `DomainEvent()` creates non-empty `correlation_id` by default
- [ ] `DomainEvent(correlation_id="explicit")` preserves explicit value
- [ ] `EventAdapter.to_integration()` always sets `metadata["correlation_id"]`
- [ ] `EventAdapter.to_integration(parent_event_id=...)` sets `metadata["causation_id"]`
- [ ] `mark_document_ready()` uses `doc.document_id` as `entity_id`
- [ ] `documents.py:234` replaced with `EventAdapter.to_integration()`
- [ ] `processing.py:128` replaced with `EventAdapter.to_integration()`
- [ ] `promote_to_deal.py:186` uses `DomainEvent` → `EventAdapter` → `OutboxRepository.enqueue()`
- [ ] `promote_to_deal.py:312` uses `DomainEvent` → `EventAdapter` → `OutboxRepository.enqueue()`
- [ ] `OutboxRepository.enqueue()` has `ON CONFLICT (id) DO UPDATE`
- [ ] `build_integration_event_from_domain()` deleted from `document_lifecycle.py`
- [ ] Publisher logs `correlation_id` on publish/fail/dead-letter
- [ ] BaseConsumer logs `correlation_id` on process/fail
- [ ] E2E query by correlation_id returns full chain
- [ ] Existing events without correlation_id not broken
