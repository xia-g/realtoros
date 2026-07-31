---
status: Frozen
date: 2026-07-31
author: Architect (RealtorOS)
version: 2.0.0
context: B1-B3 Complete → Pre-B4/B5 Freeze
predecessors:
  - docs/adr/0012-architecture-freeze-v1.md
  - docs/epics/epic3/stream-03-business-events/architecture-freeze.md
base_commit: 0e1c9b2
---

# Architecture Freeze v2 — Bounded Contexts, Ownership, Event Contracts, Invariants

> Настоящий документ фиксирует архитектурное состояние проекта после завершения B1–B3 (commit `0e1c9b2`) и **перед стартом B4/B5**. Все перечисленные ниже решения являются **Frozen**. Изменение требует нового ADR.

---

## 1. Bounded Context Map

Шесть ограниченных контекстов (bounded contexts) с чёткими границами владения:

### 1.1 Document Intake

| Аспект | Значение |
|--------|----------|
| **Канонический источник** | `public.document_intake` (document_id, profile, checksum, promoted_deal_id) |
| **Владелец** | `backend/services/document_lifecycle.py` (Document, DocumentRepository, mark_document_ready) |
| **Жизненный цикл** | UPLOADED → VALIDATED → ACCEPTED → PROCESSING → ANALYZED → READY → ROUTED → ARCHIVED |
| **Исходящие события** | `document.ready` (emit в event_outbox через caller`а) |
| **Проекции (не канонические)** | `accounting.document_intake`, `knowledge.knowledge_revisions`, `knowledge.projection_store` |
| **Граница** | Документ — **это** контент + профиль. Document Intake **не знает** про Deals, Accounting, Compliance. |

### 1.2 Deal Management

| Аспект | Значение |
|--------|----------|
| **Канонический источник** | `deals` table (id, status, lifecycle_stage, organization_id, price, commission, deposit_amount) |
| **Владелец статуса** | `DealLifecycleService` — **единственный** writer `deal.status` и `deal.lifecycle_stage` |
| **Модель состояний** | ADR-042: initiated → verification → mortgage → registration → closing → completed / cancelled |
| **Исходящие события** | `deal.status_changed`, `deal.accounting_ready` |
| **Потребляемые события** | `document.ready` → DealContextResolutionConsumer → `deal.accounting_ready` |
| **Граница** | Deal — это сделка. Deal Management **не знает** про документы (кроме promoted_deal_id), бухгалтерию, SLA. |

### 1.3 Organization Domain

| Аспект | Значение |
|--------|----------|
| **Канонический источник** | `compliance.organization_profiles` |
| **Модуль** | `backend/compliance/` (domain → application → infrastructure) |
| **Связь с Deal** | `deals.organization_id` → `compliance.organization_profiles.organization_id` |
| **Граница** | Организация — юридическое лицо. Organization Domain **не знает** про конкретные сделки. |

### 1.4 Business Workflows (Playbook → Checkpoint → SLA → Compliance)

Четыре read-only сервиса, работающих поверх Deal:

| Сервис | Файл | Роль | Мутирует Deal? |
|--------|------|------|:---:|
| **PlaybookService** | `backend/services/playbook_service.py` | Read-only навигация по stages/checkpoints/SLA definitions | ❌ |
| **CheckpointService** | `backend/services/checkpoint_service.py` | Управление checkpoint`ами (create, complete). При завершении всех required вызывает `DealLifecycleService.transition()` | ❌ (делегирует) |
| **ComplianceService** | `backend/services/compliance_service.py` | Pre-transition gate: ALLOW/DENY/NEEDS_REVIEW. 4 проверки (docs, checkpoints, SLA, duplicates) | ❌ |
| **SLAService** | `backend/services/sla_service.py` | Tracking SLA (create, overdue detection, warning, progress). Эмитит `sla.breached` / `sla.warning` | ❌ |

Специализированные workflow-сервисы (B3 Phase 5):

| Сервис | Файл | Роль | Мутирует Deal? |
|--------|------|------|:---:|
| **MortgageWorkflowService** | `backend/services/mortgage_workflow_service.py` | Ипотечные операции (application, approval, rejection) | ❌ (через CheckpointService → DealLifecycleService) |
| **RegistrationWorkflowService** | `backend/services/registration_workflow_service.py` | Регистрация в Росреестре | ❌ (через CheckpointService → DealLifecycleService) |
| **ClosingWorkflowService** | `backend/services/closing_workflow_service.py` | Закрытие сделки (payment, keys) | ❌ (через CheckpointService → DealLifecycleService) |

**Граница:** Business Workflows — это исполняемые процессы. Они read-only на Deal, управляют только своим состоянием (checkpoints, SLA records, compliance events).

### 1.5 Knowledge Runtime

| Аспект | Значение |
|--------|----------|
| **Модуль** | `backend/services/knowledge_runtime/` |
| **Источник** | `public.document_intake` → Knowledge Graph (graph_nodes) |
| **Проекции** | `knowledge.projection_store` (materialized views) |
| **Граница** | Knowledge Runtime — это извлечение знаний из документов. Не мутирует Deal, не участвует в compliance gate. |

### 1.6 Accounting

| Аспект | Значение |
|--------|----------|
| **Модуль** | `backend/services/deal_accounting/` |
| **Точка входа** | `DealAccountingConsumer` — потребляет `deal.accounting_ready` |
| **Контракт** | `AccountingIntentPayload` (deal_id, price, currency, commission, deposit, source_event_id) |
| **Результат** | `AccountingDocument` в статусе READY |
| **Граница** | Accounting **не знает** про workflow, checkpoints, документы. Только финансы. |

---

## 2. Domain Service Ownership — Detailed

### 2.1 DealLifecycleService — Sole Writer

```python
# backend/services/deal_lifecycle_service.py
class DealLifecycleService:
    VALID_TRANSITIONS = {
        "initiated":     ["verification"],
        "verification":  ["mortgage", "registration"],
        "mortgage":      ["registration"],
        "registration":  ["closing"],
        "closing":       ["completed"],
    }
    STATUS_TERMINAL = {"completed", "cancelled"}
```

**Права записи:**
- `deal.status` ← ТОЛЬКО `DealLifecycleService.transition()`
- `deal.lifecycle_stage` ← ТОЛЬКО `DealLifecycleService.transition_lifecycle()`
- **Никакой** другой код не имеет права писать `deal.status = ...` или `deal.lifecycle_stage = ...`

**Grep audit (production code):**
- `deal.status =` встречается **ровно 1 раз** в production-коде: `backend/services/deal_lifecycle_service.py:189`
- `deal.lifecycle_stage =` встречается **ровно 1 раз** в production-коде: `backend/services/deal_lifecycle_service.py:346`
- Все остальные вхождения — **только test-файлы** (MagicMock setup).

**Подтверждено:** чисто. ✅

### 2.2 PlaybookService — Read-only Workflow Definitions

- Только читает из `playbook_definitions` и `deal_workflows` через `PlaybookRepository`
- Никогда не пишет в `deals`, `deal_checkpoints`, `deal_slas`
- Методы: `get_playbook`, `current_stage`, `next_stages`, `required_checkpoints`, `stage_sla`, `validate_transition`

### 2.3 CheckpointService — Own State, Delegates Transitions

- **Пишет:** `deal_checkpoints` (create, mark_completed)
- **Пишет:** `deal_timeline_events` (checkpoint.completed)
- **Никогда не пишет:** `deals.status`, `deals.lifecycle_stage`
- **Делегирует:** при завершении всех required checkpoints → `DealLifecycleService.transition()`

### 2.4 ComplianceService — Gate, Not Writer

- **Пишет:** `event_outbox` (compliance.check_passed / compliance.check_failed)
- **Читает:** `deals`, `deal_checkpoints`, `deal_slas`, `document_requirements`, `deal_document_packages`
- **Никогда не пишет:** ничего кроме `event_outbox`. Не мутирует Deal, checkpoints, SLA.
- **Результат:** `ComplianceResult(decision=ALLOW|DENY|NEEDS_REVIEW)`

### 2.5 SLAService — Tracking, Not Writer

- **Пишет:** `deal_slas` (create, mark_active, update_progress, mark_completed, mark_breached, mark_warned)
- **Пишет:** `event_outbox` (sla.breached, sla.warning)
- **Никогда не пишет:** `deals.status`, `deal_checkpoints`
- **Делегирует:** не взаимодействует с DealLifecycleService напрямую — breach detection информирует ComplianceService, который блокирует transition

---

## 3. Event Contracts (Final)

Все события проходят через **Transactional Outbox** (INSERT в `event_outbox` в той же транзакции). Формат: `DomainEvent` → `EventAdapter.to_integration()` → `IntegrationEvent` → `event_outbox`.

### 3.1 document.ready

```json
{
  "event_type": "document.ready",
  "aggregate_type": "Document",
  "aggregate_id": "<public.document_intake.document_id>",
  "payload": {
    "document_id": "<public.document_intake.document_id>",
    "organization_id": "<organization UUID>",
    "status": "READY",
    "previous_status": "ANALYZED | NEEDS_REVIEW",
    "profile": { "<public.document_intake.profile — JSONB>" },
    "contract_number": "...",
    "total_price": "...",
    "buyer_name": "...",
    "seller_name": "..."
  },
  "metadata": {
    "correlation_id": "<auto-generated or inherited>",
    "schema_version": 1,
    "producer": "domain"
  }
}
```

**Source:** `backend/services/document_lifecycle.py:112-189` (`mark_document_ready`)  
**Идемпотентность:** повторный emit для уже READY документа — no-op (строка 126-127).  
**Consumer:** `DealContextResolutionConsumer` (`backend/infrastructure/consumers/deal_context_resolution_consumer.py`)

### 3.2 deal.status_changed

```json
{
  "event_type": "deal.status_changed",
  "aggregate_type": "Deal",
  "aggregate_id": "<deal.id>",
  "payload": {
    "deal_id": "<deal.id>",
    "organization_id": "<deal.organization_id | null>",
    "old_status": "verification",
    "new_status": "mortgage",
    "old_stage": "document_review | null",
    "new_stage": "document_review | null",
    "reason": "checkpoints_completed:DOCUMENT_COLLECTION→BANK_APPROVAL",
    "actor": "system | user_id",
    "timestamp": "2026-07-31T12:00:00+00:00"
  },
  "metadata": {
    "correlation_id": "<auto-generated>",
    "producer": "deal-lifecycle-service",
    "actor": "...",
    "reason": "..."
  }
}
```

**Source:** `backend/services/deal_lifecycle_service.py:214-296` (`_emit_status_changed_event`)  
**Единственная точка эмиссии:** `DealLifecycleService.transition()`  
**Consumer:** `TimelineConsumer` (B1 Phase 1.5)

### 3.3 deal.accounting_ready

```json
{
  "event_type": "deal.accounting_ready",
  "aggregate_type": "Deal",
  "aggregate_id": "<deal.id>",
  "payload": {
    "deal_id": "<deal.id>",
    "price": 5000000.00,
    "price_currency": "RUB",
    "commission": 150000.00,
    "deposit_amount": 500000.00,
    "organization_id": "<deal.organization_id | null>",
    "original_event_id": "<document.ready event_id>",
    "original_event_type": "document.ready"
  },
  "metadata": {
    "correlation_id": "<document.ready event_id — causation chain>",
    "producer": "dcr-consumer"
  }
}
```

**Source:** `backend/infrastructure/consumers/deal_context_resolution_consumer.py:299-386` (`_emit_accounting_ready`)  
**Единственная точка эмиссии:** `DealContextResolutionConsumer`, после успешного разрешения контекста.  
**Consumer:** `DealAccountingConsumer` (`backend/infrastructure/consumers/deal_accounting_consumer.py`)  

**Критический контракт (P0 fix, commit `57d735c`):** `organization_id` присутствует в payload. Без него Accounting не может связать сделку с организацией.

### 3.4 checkpoint.completed

```json
{
  "event_type": "checkpoint.completed",
  "source_component": "checkpoint-engine",
  "deal_id": "<deal.id>",
  "checkpoint_id": "<DealCheckpoint.id>",
  "checkpoint_key": "document_verification",
  "stage": "DOCUMENT_COLLECTION",
  "title": "Чекпоинт: Проверка документов",
  "description": "..."
}
```

**Source:** `backend/services/checkpoint_service.py:226-267` (`_emit_checkpoint_completed`)  
**Хранилище:** `deal_timeline_events` (НЕ `event_outbox` — это timeline event, не integration event).

### 3.5 sla.breached / sla.warning

```json
{
  "event_type": "sla.breached",
  "aggregate_type": "Deal",
  "aggregate_id": "<deal.id>",
  "payload": {
    "deal_id": "<deal.id>",
    "organization_id": "<deal.organization_id | null>",
    "sla_id": "<deal_slas.id>",
    "stage_key": "DOCUMENT_COLLECTION",
    "due_date": "2026-08-15",
    "status": "breached",
    "progress": 45.0
  },
  "metadata": {
    "correlation_id": "<auto-generated>",
    "producer": "sla-engine",
    "deal_id": "<deal.id>"
  }
}
```

**Source:** `backend/services/sla_service.py:243-332` (`_emit_sla_event`, `_emit_sla_breached`, `_emit_sla_warning`)  

### 3.6 compliance.check_passed / compliance.check_failed

```json
{
  "event_type": "compliance.check_passed",
  "aggregate_type": "Deal",
  "aggregate_id": "<deal.id>",
  "payload": {
    "deal_id": "<deal.id>",
    "organization_id": "<deal.organization_id | null>",
    "current_status": "verification",
    "target_status": "mortgage",
    "lifecycle_stage": "document_review"
  },
  "metadata": {
    "correlation_id": "<auto-generated>",
    "producer": "compliance-gate",
    "deal_id": "<deal.id>"
  }
}
```

**Source:** `backend/services/compliance_service.py:360-431` (`_emit_compliance_event`)  
**Точка вызова:** `check_transition()` — перед `DealLifecycleService.transition()`.  

---

## 4. Invariants (B4/B5 MUST NOT Violate)

| # | Инвариант | Проверка | Статус |
|:-:|-----------|----------|:------:|
| **I1** | **DealLifecycleService — sole writer `deal.status`** | `grep "deal\.status ="` — только 1 production вхождение (`deal_lifecycle_service.py:189`) | ✅ Clean |
| **I2** | **DealLifecycleService — sole writer `deal.lifecycle_stage`** | `grep "deal\.lifecycle_stage ="` — только 1 production вхождение (`deal_lifecycle_service.py:346`) | ✅ Clean |
| **I3** | **`public.document_intake` — canonical source** | Document identity всегда `public.document_intake.document_id`. `accounting.document_intake` — projection. `canonical-data-contract.md` | ✅ Enforced |
| **I4** | **Все `event_outbox` события имеют `correlation_id`** | `EventAdapter.to_integration()` всегда устанавливает `metadata.correlation_id` (`integration_event.py:114-115`). Все 5 emitters вызывают `EventAdapter.to_integration()`. | ✅ Enforced |
| **I5** | **Все `event_outbox` события имеют `organization_id` в payload** | Проверены все 5 emitters: `_emit_status_changed_event` (L241), `_emit_compliance_event` (L371), `_emit_sla_event` (L258), `_emit_accounting_ready` (L331), `mark_document_ready` (L152) | ✅ Enforced |
| **I6** | **PlaybookService — read-only** | Все методы: только `_repo.get_*`. Нет `session.execute(INSERT/UPDATE/DELETE)`. | ✅ Clean |
| **I7** | **CheckpointService — own state, delegates transitions** | Пишет только `deal_checkpoints` + `deal_timeline_events`. Для status transition: `self._lifecycle.transition()`. | ✅ Clean |
| **I8** | **ComplianceService — gate, never mutates Deal** | `check_transition()` возвращает `ComplianceResult`, не меняет `deal.*`. Пишет только `event_outbox`. | ✅ Clean |
| **I9** | **SLAService — tracking, never mutates Deal** | Пишет только `deal_slas` + `event_outbox`. Никогда не вызывает `transition()`. | ✅ Clean |
| **I10** | **Transactional Outbox — единственный путь публикации** | Все 5 emitters INSERT в `event_outbox` в той же транзакции. Нет прямых вызовов брокера. | ✅ Enforced |
| **I11** | **Все workflow-сервисы (Mortgage, Registration, Closing) — delegate to CheckpointService** | Каждый вызывает `checkpoint_service.complete_checkpoint()` → `DealLifecycleService.transition()`. Ни один не пишет `deal.status =`. | ✅ Clean |
| **I12** | **Correlation chain: document.ready → deal.accounting_ready** | `deal.accounting_ready.metadata.correlation_id` = `document.ready.event_id` (`deal_context_resolution_consumer.py:349`) | ✅ Enforced |

---

## 5. Grep Audit — Full Report

### 5.1 `deal.status =` в production-коде

```
backend/services/deal_lifecycle_service.py:189:         deal.status = target
```

**Все остальные вхождения** — только test-файлы (MagicMock setup):
- `backend/tests/unit/services/test_deal_lifecycle_service.py` (10 строк)
- `backend/tests/unit/test_sla_engine.py` (1)
- `backend/tests/unit/services/test_compliance_service.py` (1)
- `backend/tests/unit/services/test_workflow_services.py` (1)

**Вывод:** единственная production-точка записи. Чисто. ✅

### 5.2 `deal.lifecycle_stage =` в production-коде

```
backend/services/deal_lifecycle_service.py:346:         deal.lifecycle_stage = target
```

Все test-файлы — аналогично §5.1.

**Вывод:** единственная production-точка записи. Чисто. ✅

### 5.3 `correlation_id` во всех emitters

| Emitter | Файл | Строка | Механизм |
|---------|------|--------|----------|
| DealLifecycleService | `deal_lifecycle_service.py` | L295 | `DomainEvent.correlation_id` (auto-gen) → `EventAdapter.to_integration()` устанавливает в metadata |
| ComplianceService | `compliance_service.py` | L430 | Аналогично |
| SLAService | `sla_service.py` | L313 | Аналогично |
| DealContextResolutionConsumer | `deal_context_resolution_consumer.py` | L349 | Явно: `metadata["correlation_id"] = str(event.event_id)` |
| DocumentLifecycle (mark_document_ready) | `document_lifecycle.py` | L173-177 | `EventAdapter.to_integration()` автоматически |

`EventAdapter.to_integration()` (строки 114-115):
```python
corr_id = domain_event.correlation_id or uuid.uuid4().hex[:16]
event_metadata["correlation_id"] = corr_id
```

**Вывод:** correlation_id гарантирован для всех событий. ✅

### 5.4 `organization_id` во всех event payloads

| Emitter | Поле в payload | Значение |
|---------|---------------|----------|
| DealLifecycleService | `payload["organization_id"]` | `str(deal.organization_id) if deal.organization_id else None` |
| ComplianceService | `payload["organization_id"]` | `str(deal.organization_id) if deal.organization_id else None` |
| SLAService | `payload["organization_id"]` | `str(deal.organization_id) if deal.organization_id else None` |
| DealContextResolutionConsumer | `payload["organization_id"]` | `str(deal.organization_id) if deal.organization_id else None` |
| DocumentLifecycle | `payload["organization_id"]` | `doc.organization_id` (всегда строка) |

**Вывод:** organization_id гарантирован во всех payloads. P0 fix (commit `57d735c`) применён. ✅

---

## 6. ADR Trigger Matrix (B4/B5)

| Изменение | Требует ADR? | Причина |
|-----------|:-----------:|---------|
| Новый `deal.status` или переход | ✅ | Меняет I1 — требует обновления `VALID_STATUS_TRANSITIONS` |
| Прямая запись `deal.status =` вне DealLifecycleService | ✅ | Нарушает I1 — фундаментальный инвариант |
| Новый EventType | ✅ | Меняет event contracts (§3) |
| Изменение payload существующего события | ✅ | Breaking change для Consumer`ов |
| Новый Consumer | ❌ | Event Backbone спроектирован для произвольного числа Consumer`ов |
| Новый workflow-сервис (по образцу MortgageWorkflowService) | ❌ | Если не нарушает I1–I12 |
| Новый compliance check | ❌ | Добавление проверки в `check_transition()` — эволюция |
| Изменение SLA threshold | ❌ | Конфигурационный параметр |
| Новый bounded context | ✅ | Требует обновления этого документа |
| Изменение canonical source (public.document_intake) | ✅ | Нарушает I3 |

---

## 7. Summary

| Domain | Status |
|--------|--------|
| Bounded Context Map (6 contexts) | ✅ Frozen |
| DealLifecycleService — sole writer | ✅ Verified (grep audit) |
| PlaybookService — read-only | ✅ Verified |
| CheckpointService — delegates transitions | ✅ Verified |
| ComplianceService — gate | ✅ Verified |
| SLAService — tracking | ✅ Verified |
| Workflow services — delegate | ✅ Verified |
| Event Contracts (6 events) | ✅ Frozen |
| correlation_id в каждом событии | ✅ Verified (5/5 emitters) |
| organization_id в каждом payload | ✅ Verified (5/5 emitters) |
| Transactional Outbox — единственный путь | ✅ Enforced |
| Invariants (12) | ✅ All clean |
| Grep audit | ✅ Passed |

---

*Документ создан 2026-07-31. Версия 2.0.0.*  
*Base commit: `0e1c9b2` (feat(b3): Phase 5 — Specialized Workflows).*  
*Следующий checkpoint: Architecture Freeze v3 (после B4/B5).*
