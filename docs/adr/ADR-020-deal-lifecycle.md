---
status: Draft
date: 2026-07-30
author: B1 Phase 0 Discovery
reviewer: (pending)
context: Program B — B1 Deal Domain Expansion
based_on:
  - ADR-042 (Deal Lifecycle State Machine, Accepted)
  - B1 Phase 0 Discovery (docs/architecture/b1-phase0-discovery.md)
supersedes: None (ADR-042 remains canonical for the two-tier lifecycle model)
extends: ADR-042
---

> **Historical record (2026-07-30).** Any `alembic upgrade head` step below is historical context, not a supported install step — see `backend/migrations/README`.

# ADR-020: Deal Lifecycle Validation Contract — State Machine, Checkpoint Gating, Event Emission

---

## 1. Контекст

### 1.1 Текущее состояние

ADR-042 (Accepted 2026-07-29) установил канонический two-tier lifecycle для Deal агрегата:

```
status:           initiated → verification → mortgage → registration → closing → completed
lifecycle_stage:  deal_candidate → document_review → ready_for_accounting → completed
```

Реализовано:
- ✅ Schema alignment (миграции 042a, 042b)
- ✅ Consumer wiring (DCR Consumer = `initiated → verification`, Accounting Consumer = `document_review → ready_for_accounting`)

**Не реализовано:**
- ❌ `DealLifecycleService` — единый источник истины для переходов
- ❌ Manual advance/cancel API endpoints
- ❌ `deal.status_changed` events
- ❌ Checkpoint gating (DealCheckpoint есть, сервиса нет)
- ❌ Dead code в `DealService` (`_ALLOWED_DEAL_STATUS_TRANSITIONS`, `change_status()`, `close_deal()`, `cancel_deal()`)
- ❌ Миграция 042b не применена к БД (`ck_deal_lifecycle_stage` CHECK + NOT NULL)

Потребители (`DealContextResolutionConsumer`, `DealAccountingConsumer`) пишут `deal.status` и `deal.lifecycle_stage` через raw attribute writes — нарушая принцип aggregate boundary.

### 1.2 Что решает ADR-020

ADR-020 формализует validation contract для deal lifecycle:
1. **VALID_TRANSITIONS** — единая таблица разрешённых переходов для `status` и `lifecycle_stage`
2. **DealLifecycleService** — single source of truth, обязательный для всех мутаторов
3. **Checkpoint gating** — условия для manual advance: все checkpoint'ы должны быть завершены
4. **Event emission** — какие события на какие transitions
5. **API contract** — `advance`, `cancel`, `allowed-transitions`

ADR-020 **расширяет** ADR-042, не заменяет его. ADR-042 определяет *какие* статусы и *кто владеет* переходами. ADR-020 определяет *как* переходы валидируются и *какие события* эмитятся.

---

## 2. Решение

### 2.1 Canonical VALID_TRANSITIONS

#### 2.1.1 `deals.status` — Legal/Transactional Dimension

```
                    ┌──────────┐
                    │   None   │  (new deal creation)
                    └────┬─────┘
                         │
                         ▼
                    ┌──────────┐
              ┌────│initiated │──────────────────────┐
              │    └────┬─────┘                      │
              │         │                            │
              │         ▼                            │
              │    ┌──────────┐                      │
              │    │verification│                     │
              │    └────┬─────┘                      │
              │         │                            │
              │    ┌────┴────┐                       │
              │    │         │                       │
              │    ▼         ▼                       │
              │ ┌───────┐ ┌──────────┐              │
              │ │mortgage│ │registration│ (skip)     │
              │ └───┬───┘ └────┬─────┘              │
              │     │          │                     │
              │     └────┬─────┘                     │
              │          ▼                           │
              │    ┌──────────┐                      │
              │    │registration│                     │
              │    └────┬─────┘                      │
              │         │                            │
              │         ▼                            │
              │    ┌──────────┐                      │
              │    │ closing  │                      │
              │    └────┬─────┘                      │
              │         │                            │
              │         ▼                            │
              │    ┌──────────┐                      │
              │    │completed │  ← terminal           │
              │    └──────────┘                      │
              │                                      │
              └────►  cancelled  ◄─── (from any) ────┘
                      (terminal)
```

**Таблица VALID_TRANSITIONS (`deals.status`):**

| From | To | Condition | Owner | Trigger Type |
|------|----|-----------|-------|-------------|
| `None` (new deal) | `initiated` | — | Deal Management | API (`promote_to_deal`) |
| `initiated` | `verification` | — | Deal Context | Event: `document.ready` (DCR Consumer) |
| `initiated` | `cancelled` | — | Deal Management | API (`cancel`) |
| `verification` | `mortgage` | Checkpoints: `document_verification` done | Deal Management | API (`advance`) |
| `verification` | `registration` | **Skip mortgage** — `mortgage_required = false` in playbook + checkpoints: `document_verification` done | Deal Management | API (`advance` + `skip_mortgage: true`) |
| `verification` | `cancelled` | — | Deal Management | API (`cancel`) |
| `mortgage` | `registration` | Checkpoints: `bank_confirmation` done | Deal Management | API (`advance`) |
| `mortgage` | `cancelled` | — | Deal Management | API (`cancel`) |
| `registration` | `closing` | Checkpoints: `registration_submitted` done | Deal Management | API (`advance`) |
| `registration` | `cancelled` | — | Deal Management | API (`cancel`) |
| `closing` | `completed` | Checkpoints: `funds_transferred` done | Deal Management | API (`advance`) |
| `closing` | `cancelled` | — | Deal Management | API (`cancel`) |
| `completed` | — | **TERMINAL** | — | — |
| `cancelled` | — | **TERMINAL** | — | — |

#### 2.1.2 `deals.lifecycle_stage` — Product/Business Dimension

```
deal_candidate ──→ document_review ──→ ready_for_accounting ──→ completed
```

**Таблица VALID_TRANSITIONS (`lifecycle_stage`):**

| From | To | Condition | Owner | Trigger Type |
|------|----|-----------|-------|-------------|
| `None` (new deal) | `deal_candidate` | — | Deal Management | API (`promote_to_deal`) |
| `deal_candidate` | `document_review` | — | Deal Context | Event: `document.ready` (DCR Consumer) |
| `document_review` | `ready_for_accounting` | — | Deal Accounting | Event: `deal.accounting_ready` (Accounting Consumer) |
| `ready_for_accounting` | `completed` | Auto when `deals.status = 'completed'` | Deal Management | Auto (on `status` transition) |
| `completed` | — | **TERMINAL** | — | — |

### 2.2 Checkpoint Gating

#### 2.2.1 Checkpoint Types

ADR-020 вводит формальные checkpoint types, привязанные к стадиям `deals.status`:

| Checkpoint Key | Required For Transition | Description |
|---------------|------------------------|-------------|
| `document_verification` | `verification → mortgage` | Все документы проверены (все requirements = verified/waived) |
| `client_approval` | `verification → mortgage` | Клиент подтвердил условия (для некоторых deal_type — опционально) |
| `bank_confirmation` | `mortgage → registration` | Банк одобрил ипотеку (опционально для cash deals) |
| `registration_submitted` | `registration → closing` | Документы поданы на регистрацию (Росреестр) |
| `funds_transferred` | `closing → completed` | Все средства переведены, стороны урегулированы |

#### 2.2.2 Gating Logic

```python
async def can_advance(deal: Deal, target_status: str) -> tuple[bool, list[str]]:
    """
    Check if deal can advance to target_status.
    Returns (can_advance, list of missing checkpoints).
    """
    required_checkpoints = REQUIRED_CHECKPOINTS.get((deal.status, target_status), [])
    if not required_checkpoints:
        return True, []

    completed = await get_completed_checkpoints(deal.id)
    missing = [ck for ck in required_checkpoints if ck not in completed]
    return len(missing) == 0, missing
```

#### 2.2.3 Checkpoint Implementation

Модель `DealCheckpoint` уже существует (`backend/models/deal_checkpoint.py`):

```python
class DealCheckpoint(UUIDMixin, TimestampMixin, Base):
    __tablename__ = "deal_checkpoints"

    deal_id: FK → deals.id
    checkpoint_key: str        # document_verification, bank_confirmation, ...
    label: str                  # Human-readable name
    is_completed: bool
    completed_at: datetime | None
    completed_by: UUID | None   # FK → users.id
    conditions_met: str | None  # JSON: какие условия выполнены
    notes: str | None
```

`CheckpointService` будет создавать checkpoint'ы из `DealPlaybook` при создании сделки и предоставлять API для их отметки выполненными:

- `POST /deals/{id}/checkpoints/{key}/complete` — отметить checkpoint
- `GET /deals/{id}/checkpoints` — список с прогрессом

### 2.3 Event Emission Rules

#### 2.3.1 Events Per Transition

| Transition | Event Type | Payload |
|-----------|-----------|---------|
| `None → initiated` | `deal.created` | `{deal_id, deal_type, created_by, timestamp}` |
| `initiated → verification` | `deal.status_changed` | `{deal_id, from: "initiated", to: "verification", actor: "system/dcr", timestamp}` |
| `deal_candidate → document_review` | `deal.lifecycle_advanced` | `{deal_id, from: "deal_candidate", to: "document_review", actor: "system/dcr", timestamp}` |
| `document_review → ready_for_accounting` | `deal.lifecycle_advanced` | `{deal_id, from: "document_review", to: "ready_for_accounting", actor: "system/accounting", timestamp}` |
| `verification → mortgage` | `deal.status_changed` | `{deal_id, from: "verification", to: "mortgage", actor: user_id, timestamp}` |
| `verification → registration` (skip) | `deal.status_changed` | `{deal_id, from: "verification", to: "registration", skip_mortgage: true, actor: user_id, timestamp}` |
| `mortgage → registration` | `deal.status_changed` | `{deal_id, from: "mortgage", to: "registration", actor: user_id, timestamp}` |
| `registration → closing` | `deal.status_changed` | `{deal_id, from: "registration", to: "closing", actor: user_id, timestamp}` |
| `closing → completed` | `deal.status_changed` | `{deal_id, from: "closing", to: "completed", actor: user_id, timestamp}` |
| `ready_for_accounting → completed` | `deal.lifecycle_advanced` | `{deal_id, from: "ready_for_accounting", to: "completed", actor: "system", timestamp}` |
| `* → cancelled` | `deal.cancelled` | `{deal_id, from: old_status, to: "cancelled", reason, actor: user_id, timestamp}` |

#### 2.3.2 Timeline Recording

Каждый transition также пишет запись в `deal_timeline_events`:

```sql
INSERT INTO deal_timeline_events (id, deal_id, event_type, source_component, title, description, metadata, created_at)
VALUES (
    gen_random_uuid(),
    $deal_id,
    'STATUS_CHANGED',          -- or 'LIFECYCLE_ADVANCED' / 'DEAL_CANCELLED'
    'deal_lifecycle_service',
    'Status: initiated → verification',
    'Deal status advanced by DealContextResolutionConsumer',
    '{"from": "initiated", "to": "verification", "field": "status", "source": "dcr_consumer"}',
    now()
);
```

#### 2.3.3 Domain Event Types (добавить в `domain_events.py`)

```python
EVENT_DEAL_STATUS_CHANGED = "deal.status_changed"
EVENT_DEAL_LIFECYCLE_ADVANCED = "deal.lifecycle_advanced"
EVENT_DEAL_CANCELLED = "deal.cancelled"
```

### 2.4 DealLifecycleService — Единый источник истины

#### 2.4.1 Расположение

`backend/services/deal_lifecycle_service.py`

#### 2.4.2 Контракт

```python
class DealLifecycleService:
    """
    Canonical deal lifecycle state machine (ADR-042 + ADR-020).

    Single source of truth for allowed transitions on deals.status
    and deals.lifecycle_stage. All consumers and API endpoints MUST
    use this service — never raw attribute writes.
    """

    def __init__(self, session: AsyncSession, checkpoint_service: CheckpointService | None = None):
        ...

    # ── Status Transitions ──

    async def advance_status(
        self, deal: Deal, target_status: str, *,
        actor_id: UUID = SYSTEM_USER_ID,
        skip_mortgage: bool = False,
    ) -> Deal:
        """
        Advance deals.status from current to target.
        Validates transition, checks checkpoints, records audit.
        Raises ValidationError if transition is invalid or checkpoints missing.
        Idempotent: if deal.status == target_status → no-op.
        """

    async def cancel(self, deal: Deal, *, reason: str, actor_id: UUID) -> Deal:
        """
        Cancel deal (any status → cancelled).
        Validates deal is not already terminal.
        """

    def can_advance_status(self, deal: Deal, target_status: str, *, skip_mortgage: bool = False) -> tuple[bool, list[str]]:
        """
        Check if transition is valid without applying it.
        Returns (can_advance, list_of_missing_checkpoints).
        """

    def allowed_status_transitions(self, deal: Deal) -> list[dict]:
        """
        Returns list of valid next statuses with conditions.
        Example: [{"target": "mortgage", "requires_checkpoints": ["document_verification"]}, ...]
        """

    # ── Lifecycle Stage Transitions ──

    async def advance_lifecycle_stage(
        self, deal: Deal, target_stage: str, *, actor_id: UUID = SYSTEM_USER_ID
    ) -> Deal:
        """
        Advance deals.lifecycle_stage from current to target.
        Idempotent: if deal.lifecycle_stage == target_stage → no-op.
        """

    def can_advance_lifecycle(self, deal: Deal, target_stage: str) -> bool:
        """Check if lifecycle_stage transition is valid."""

    # ── Internal ──

    async def _record_timeline(self, deal: Deal, field: str, from_val: str, to_val: str, actor_id: UUID) -> None:
        """Write deal_timeline_events record."""

    async def _emit_event(self, deal: Deal, event_type: str, from_val: str, to_val: str, **extra) -> None:
        """Emit DomainEvent via DomainEventBus."""
```

#### 2.4.3 VALID_TRANSITIONS — Hardware Constant

```python
ALLOWED_STATUS_TRANSITIONS: dict[str | None, set[str]] = {
    None: {"initiated"},
    "initiated": {"verification", "cancelled"},
    "verification": {"mortgage", "registration", "cancelled"},
    "mortgage": {"registration", "cancelled"},
    "registration": {"closing", "cancelled"},
    "closing": {"completed", "cancelled"},
    "completed": set(),     # terminal
    "cancelled": set(),     # terminal
}

ALLOWED_LIFECYCLE_TRANSITIONS: dict[str | None, set[str]] = {
    None: {"deal_candidate"},
    "deal_candidate": {"document_review"},
    "document_review": {"ready_for_accounting"},
    "ready_for_accounting": {"completed"},
    "completed": set(),     # terminal
}

# Checkpoints required for each status transition
REQUIRED_CHECKPOINTS: dict[tuple[str, str], list[str]] = {
    ("verification", "mortgage"): ["document_verification", "client_approval"],
    ("verification", "registration"): ["document_verification"],  # skip mortgage
    ("mortgage", "registration"): ["bank_confirmation"],
    ("registration", "closing"): ["registration_submitted"],
    ("closing", "completed"): ["funds_transferred"],
}

# Client approval is optional for some deal types
OPTIONAL_CHECKPOINTS: dict[tuple[str, str], list[str]] = {
    ("verification", "mortgage"): ["client_approval"],  # можно пропустить
}
```

### 2.5 API Contract

#### 2.5.1 `POST /api/v1/deals/{deal_id}/advance`

```json
// Request
{
  "target_status": "mortgage",
  "skip_mortgage": false,
  "conditions_met": ["document_verification", "client_approval"]
}

// Response 200
{
  "deal_id": "uuid",
  "previous_status": "verification",
  "new_status": "mortgage",
  "previous_lifecycle_stage": "document_review",
  "timeline_event_id": "uuid"
}

// Response 409 — checkpoints not met
{
  "error": "checkpoints_not_met",
  "message": "Cannot advance: missing checkpoints",
  "missing_checkpoints": ["bank_confirmation"],
  "allowed_transitions": [...]
}

// Response 422 — invalid transition
{
  "error": "invalid_transition",
  "message": "Cannot transition from 'completed' to 'mortgage'",
  "allowed_transitions": []
}
```

#### 2.5.2 `POST /api/v1/deals/{deal_id}/cancel`

```json
// Request
{
  "reason": "Client withdrew"
}

// Response 200
{
  "deal_id": "uuid",
  "previous_status": "verification",
  "new_status": "cancelled",
  "reason": "Client withdrew",
  "timeline_event_id": "uuid"
}

// Response 409 — already terminal
{
  "error": "already_terminal",
  "message": "Deal is already completed"
}
```

#### 2.5.3 `GET /api/v1/deals/{deal_id}/allowed-transitions`

```json
// Response 200
{
  "deal_id": "uuid",
  "current_status": "verification",
  "current_lifecycle_stage": "document_review",
  "allowed_transitions": [
    {
      "target": "mortgage",
      "type": "status",
      "requires_checkpoints": ["document_verification", "client_approval"],
      "completed_checkpoints": ["document_verification"],
      "missing_checkpoints": ["client_approval"],
      "ready": false
    },
    {
      "target": "registration",
      "type": "status",
      "condition": "skip_mortgage",
      "requires_checkpoints": ["document_verification"],
      "completed_checkpoints": ["document_verification"],
      "missing_checkpoints": [],
      "ready": true
    },
    {
      "target": "cancelled",
      "type": "status",
      "requires_checkpoints": [],
      "ready": true
    }
  ]
}
```

### 2.6 Consumer Refactoring

#### 2.6.1 DCR Consumer — использование DealLifecycleService

**Текущее состояние (raw write):**
```python
# deal_context_resolution_consumer.py:141-142
deal.status = "verification"
deal.lifecycle_stage = "document_review"
```

**Целевое состояние (через DealLifecycleService):**
```python
# After resolver.apply(deal, result)
from backend.services.deal_lifecycle_service import DealLifecycleService
lifecycle = DealLifecycleService(session)
await lifecycle.advance_status(deal, "verification", actor_id=SYSTEM_USER_ID)
await lifecycle.advance_lifecycle_stage(deal, "document_review", actor_id=SYSTEM_USER_ID)
```

#### 2.6.2 Accounting Consumer — использование DealLifecycleService

**Текущее состояние (raw write):**
```python
# deal_accounting_consumer.py:128
deal.lifecycle_stage = "ready_for_accounting"
```

**Целевое состояние (через DealLifecycleService):**
```python
# In the session context after doc creation
lifecycle = DealLifecycleService(session)
await lifecycle.advance_lifecycle_stage(deal, "ready_for_accounting")
```

### 2.7 Удаление Dead Code

Из `backend/services/deal_service.py` удалить:

| Lines | Code | Причина |
|-------|------|---------|
| 16-23 | `_ALLOWED_DEAL_STATUS_TRANSITIONS` | Несовместим с каноническим lifecycle, не используется |
| 70-92 | `change_status()` | Нет вызовов в production-коде |
| 125-126 | `close_deal()` | Dead обёртка над `change_status()` |
| 128-129 | `cancel_deal()` | Dead обёртка над `change_status()` |

Также обновить `create_deal()` — убрать `status: str = "negotiation"` параметр, заменить на `"initiated"` (или передавать явно).

---

## 3. Transition Ownership Matrix (Полная)

| Transition | Owner Context | Service | Trigger Type | Event Emitted |
|-----------|--------------|---------|-------------|---------------|
| `None → initiated` | Deal Management | `promote_to_deal.py` | API call | `deal.created` |
| `initiated → verification` | Deal Context | `DealContextResolutionConsumer` → `DealLifecycleService` | Event: `document.ready` | `deal.status_changed` |
| `deal_candidate → document_review` | Deal Context | `DealContextResolutionConsumer` → `DealLifecycleService` | Event: `document.ready` | `deal.lifecycle_advanced` |
| `document_review → ready_for_accounting` | Deal Accounting | `DealAccountingConsumer` → `DealLifecycleService` | Event: `deal.accounting_ready` | `deal.lifecycle_advanced` |
| `verification → mortgage` | Deal Management | `POST /deals/{id}/advance` → `DealLifecycleService` | Manual API | `deal.status_changed` |
| `verification → registration` (skip) | Deal Management | `POST /deals/{id}/advance` + `skip_mortgage: true` | Manual API | `deal.status_changed` |
| `mortgage → registration` | Deal Management | `POST /deals/{id}/advance` → `DealLifecycleService` | Manual API | `deal.status_changed` |
| `registration → closing` | Deal Management | `POST /deals/{id}/advance` → `DealLifecycleService` | Manual API | `deal.status_changed` |
| `closing → completed` | Deal Management | `POST /deals/{id}/advance` → `DealLifecycleService` | Manual API | `deal.status_changed` |
| `ready_for_accounting → completed` | Deal Management | `DealLifecycleService` | Auto on `status=completed` | `deal.lifecycle_advanced` |
| `* → cancelled` | Deal Management | `POST /deals/{id}/cancel` → `DealLifecycleService` | Manual API | `deal.cancelled` |

---

## 4. Миграционный план

### 4.1 Уже выполнено (ADR-042 Phase 1)

| Миграция | Описание | Статус |
|----------|----------|:------:|
| 042a | Drop `valid_deal_status`, re-assert `ck_deal_status` | ✅ Applied |
| 042b | Add `ck_deal_lifecycle_stage`, set NOT NULL | ⚠️ Код существует, **не применена** |

### 4.2 P0 — Применить миграцию 042b

```bash
cd backend
alembic upgrade head
```

### 4.3 P2 — Исправить DB default для `deals.status`

```sql
ALTER TABLE deals ALTER COLUMN status SET DEFAULT 'initiated';
```

Текущий default `'negotiation'` безопасен (ORM переопределяет + CHECK rejects), но вводит в заблуждение.

### 4.4 Backfill Strategy

**Не требуется** — все 2 существующие сделки используют канонические значения:
- `status`: `initiated` (1), `verification` (1)
- `lifecycle_stage`: `deal_candidate` (1), `document_review` (1)

На случай появления неканонических значений в будущих средах — референсный маппинг:

```sql
UPDATE deals SET
    status = CASE status
        WHEN 'negotiation' THEN 'initiated'
        WHEN 'contract_signing' THEN 'initiated'
        WHEN 'deposit' THEN 'initiated'
        WHEN 'legal_check' THEN 'initiated'
        WHEN 'payment' THEN 'initiated'
        WHEN 'closed' THEN 'completed'
        ELSE status
    END,
    lifecycle_stage = COALESCE(lifecycle_stage, 'deal_candidate')
WHERE status NOT IN ('initiated', 'verification', 'mortgage',
                     'registration', 'closing', 'completed', 'cancelled');
```

### 4.5 Rollback

| Компонент | Откат |
|-----------|-------|
| 042b (CHECK + NOT NULL) | `alembic downgrade 042a` — обратим |
| DealLifecycleService | `git revert` — consumer'ы вернутся к raw writes |
| Dead code removal | `git revert` — восстановит `DealService.change_status()` |
| API endpoints | `git revert` — удалит `advance`/`cancel` endpoints |
| DB default fix | `ALTER TABLE ... SET DEFAULT 'negotiation'` |

**Pre-migration backup:**
```bash
pg_dump -h 127.0.0.1 -U realtoros -d realtoros \
  --table=deals --data-only --column-inserts \
  > /tmp/deals_backup_$(date +%Y%m%d_%H%M%S).sql
```

---

## 5. Последствия

### 5.1 Positive

✅ **Единый validation contract** — `DealLifecycleService` как single source of truth; все переходы валидируются в одном месте

✅ **Checkpoint gating** — manual advance защищён от преждевременного продвижения; все checkpoint'ы должны быть выполнены

✅ **Event emission** — `deal.status_changed`, `deal.lifecycle_advanced`, `deal.cancelled` эмитятся при каждом переходе; потребители могут реагировать (уведомления, SLA, health)

✅ **Audit trail** — каждый transition пишет запись в `deal_timeline_events`

✅ **API discoverability** — `GET /deals/{id}/allowed-transitions` показывает доступные действия с условиями

✅ **Удаление dead code** — `DealService._ALLOWED_DEAL_STATUS_TRANSITIONS` и `change_status()` удалены

✅ **Consumer boundary** — потребители используют `DealLifecycleService` вместо raw writes

### 5.2 Negative

❌ **Дополнительный код** — `DealLifecycleService` (~150 строк), `CheckpointService` (~100 строк), API endpoints (~80 строк). Порядка 330 строк нового production-кода.

❌ **Checkpoint'ы не создаются автоматически** — нужно создать их при `promote_to_deal` из `DealPlaybook`. Дополнительная логика.

❌ **Зависимость от `DealPlaybook`** — checkpoint types привязаны к playbook stages. Если playbook не инициализирован, gating не сработает.

❌ **4 из 6 manual переходов** — `verification → mortgage → registration → closing → completed` требуют ручного вызова API. Автоматизация — в B3/B5.

### 5.3 Влияние на Bounded Contexts

| Bounded Context | Влияние |
|:----------------|:--------|
| **Deal Management** | Основные изменения: новый `DealLifecycleService`, удаление `DealService` dead code, новые API endpoints. Владеет большинством переходов. |
| **Deal Context** | `DealContextResolutionConsumer` рефакторинг — использовать `DealLifecycleService` вместо raw write. Функционально идентично. |
| **Deal Accounting** | `DealAccountingConsumer` рефакторинг — использовать `DealLifecycleService` вместо raw write. Функционально идентично. |
| **Document Intake** | Без изменений. |
| **Deal Workflow** | Без изменений. `current_stage` маппинг — future work. |

---

## 6. Совместимость

| Слой | Статус | Примечание |
|:-----|:-------|:-----------|
| **API** | ✅ Совместимо | Новые endpoints аддитивны; существующие не меняются |
| **Event Backbone** | ✅ Совместимо | `document.ready → deal.accounting_ready` цепочка untouched. Новые события (`deal.status_changed`, etc.) без существующих consumer'ов |
| **Consumer'ы** | ✅ Совместимо | Рефакторинг на `DealLifecycleService` не меняет поведение |
| **Database** | ✅ Совместимо | Миграция 042b аддитивна (только CHECK + NOT NULL); все данные уже канонические |

---

## 7. Implementation Sequence

### Phase 1 — Foundation (ADR-020 accept → 1-2 дня)

| # | Task | Files | Dependencies |
|---|------|-------|-------------|
| 1.1 | Apply migration 042b | `alembic upgrade head` | None |
| 1.2 | Create `DealLifecycleService` | `backend/services/deal_lifecycle_service.py` | 1.1 |
| 1.3 | Add `EVENT_DEAL_STATUS_CHANGED` etc. | `backend/core/domain_events.py` | None |
| 1.4 | Unit tests for `DealLifecycleService` | `backend/tests/unit/test_deal_lifecycle_service.py` | 1.2 |

### Phase 2 — Consumer Refactoring (1 день)

| # | Task | Files | Dependencies |
|---|------|-------|-------------|
| 2.1 | Refactor DCR Consumer | `deal_context_resolution_consumer.py` | 1.2 |
| 2.2 | Refactor Accounting Consumer | `deal_accounting_consumer.py` | 1.2 |
| 2.3 | Update consumer tests | `test_deal_context_resolution.py`, `test_deal_accounting.py` | 2.1, 2.2 |

### Phase 3 — API + Dead Code (1 день)

| # | Task | Files | Dependencies |
|---|------|-------|-------------|
| 3.1 | `POST /deals/{id}/advance` endpoint | `backend/api/routes/deals.py` | 1.2 |
| 3.2 | `POST /deals/{id}/cancel` endpoint | `backend/api/routes/deals.py` | 1.2 |
| 3.3 | `GET /deals/{id}/allowed-transitions` | `backend/api/routes/deals.py` | 1.2 |
| 3.4 | Remove dead code from `DealService` | `backend/services/deal_service.py` | None (no callers) |
| 3.5 | Register new routes in `router.py` | `backend/api/router.py` | 3.1-3.3 |
| 3.6 | API integration tests | `backend/tests/integration/test_deal_advance.py` | 3.1-3.3 |

### Phase 4 — Checkpoint Gating (P2, future)

| # | Task | Files | Dependencies |
|---|------|-------|-------------|
| 4.1 | Create `CheckpointService` | `backend/services/checkpoint_service.py` | None |
| 4.2 | Auto-create checkpoints from Playbook | `promote_to_deal.py` / `CheckpointService` | 4.1 |
| 4.3 | `POST /deals/{id}/checkpoints/{key}/complete` | `backend/api/routes/checkpoints.py` | 4.1 |
| 4.4 | Gate `DealLifecycleService.advance_status()` on checkpoints | `deal_lifecycle_service.py` | 4.1 |

---

## 8. Связь с другими ADR

| ADR | Отношение |
|:----|:----------|
| ADR-042 | **Extends** — ADR-042 определяет канонический lifecycle; ADR-020 формализует validation contract |
| ADR-001 | Event Backbone — `deal.status_changed` добавляется как новый event type |
| ADR-030 | Append-only Event Log — `deal_timeline_events` для аудита переходов |
| ADR-005 | Multi-org изоляция — все операции в рамках `organization_id` |

---

## Appendix A: Полный VALID_TRANSITIONS (status + lifecycle_stage)

```python
# backend/services/deal_lifecycle_service.py

ALLOWED_STATUS_TRANSITIONS: dict[str | None, set[str]] = {
    None:           {"initiated"},
    "initiated":    {"verification", "cancelled"},
    "verification": {"mortgage", "registration", "cancelled"},
    "mortgage":     {"registration", "cancelled"},
    "registration": {"closing", "cancelled"},
    "closing":      {"completed", "cancelled"},
    "completed":    set(),
    "cancelled":    set(),
}

ALLOWED_LIFECYCLE_TRANSITIONS: dict[str | None, set[str]] = {
    None:                   {"deal_candidate"},
    "deal_candidate":       {"document_review"},
    "document_review":      {"ready_for_accounting"},
    "ready_for_accounting": {"completed"},
    "completed":            set(),
}

REQUIRED_CHECKPOINTS: dict[tuple[str, str], list[str]] = {
    ("verification", "mortgage"):       ["document_verification", "client_approval"],
    ("verification", "registration"):   ["document_verification"],
    ("mortgage", "registration"):       ["bank_confirmation"],
    ("registration", "closing"):        ["registration_submitted"],
    ("closing", "completed"):           ["funds_transferred"],
}

OPTIONAL_CHECKPOINTS: dict[tuple[str, str], list[str]] = {
    ("verification", "mortgage"): ["client_approval"],
}
```

## Appendix B: Checkpoint Types (Reference)

| Key | Label | Stage | Required For |
|-----|-------|-------|-------------|
| `document_verification` | Проверка документов | verification | `verification → mortgage` |
| `client_approval` | Подтверждение клиента | verification | `verification → mortgage` (optional) |
| `bank_confirmation` | Одобрение банка | mortgage | `mortgage → registration` |
| `registration_submitted` | Подача на регистрацию | registration | `registration → closing` |
| `funds_transferred` | Перевод средств | closing | `closing → completed` |

## Appendix C: Event Payload Schemas

### `deal.status_changed`
```json
{
  "event_type": "deal.status_changed",
  "entity_type": "Deal",
  "entity_id": "uuid",
  "payload": {
    "deal_id": "uuid",
    "previous_status": "verification",
    "new_status": "mortgage",
    "actor_id": "uuid",
    "skip_mortgage": false,
    "conditions_met": ["document_verification", "client_approval"]
  }
}
```

### `deal.lifecycle_advanced`
```json
{
  "event_type": "deal.lifecycle_advanced",
  "entity_type": "Deal",
  "entity_id": "uuid",
  "payload": {
    "deal_id": "uuid",
    "previous_stage": "document_review",
    "new_stage": "ready_for_accounting",
    "actor_id": "uuid"
  }
}
```

### `deal.cancelled`
```json
{
  "event_type": "deal.cancelled",
  "entity_type": "Deal",
  "entity_id": "uuid",
  "payload": {
    "deal_id": "uuid",
    "previous_status": "verification",
    "reason": "Client withdrew",
    "actor_id": "uuid"
  }
}
```
