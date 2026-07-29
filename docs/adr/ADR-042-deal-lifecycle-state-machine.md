---
status: Accepted
date: 2026-07-29
accepted: 2026-07-29
reviewer: Hermes Agent (automated review)
context: Epic 3 — Stream A — Deal Lifecycle Hardening
author: Architect (RealtorOS)
branch: epic3-stream-a-lifecycle-hardening
supersedes:
  - Implicit lifecycle from migration 001 (CHECK valid_deal_status)
  - Dead code in DealService._ALLOWED_DEAL_STATUS_TRANSITIONS
---

# ADR-042: Deal Lifecycle State Machine — two-tier canonical states, transition ownership

---

## 1. Контекст

### 1.1 Три конфликтующих жизненных цикла Deal

На момент написания ADR агрегат `Deal` обслуживается **тремя несовместимыми** определениями жизненного цикла:

| # | Источник | Значения статусов | Статус |
|---|----------|-------------------|--------|
| **A** | `DealService._ALLOWED_DEAL_STATUS_TRANSITIONS` (`deal_service.py:16-23`) | `negotiation → offer_made → under_review → approved → closed` (+ `cancelled`) | **Мёртвый код** — ни один route или consumer не вызывает `change_status()` |
| **B** | Migration 024 (`024_add_check_constraints.py:22`) | `initiated → verification → mortgage → registration → closing → completed` (+ `cancelled`) | В базе как CHECK `ck_deal_status`; реально пишется только `initiated` |
| **C** | Migration 001 (`001_initial_schema.py:303`) | `negotiation, contract_signing, deposit, legal_check, payment, closed, cancelled` | В базе как CHECK `valid_deal_status`; **конфликтует с B** |

### 1.2 Критический конфликт CHECK constraints

Два CHECK constraint'а **одновременно активны** на таблице `deals.status`:

- `valid_deal_status` (migration 001): `negotiation, contract_signing, deposit, legal_check, payment, closed, cancelled`
- `ck_deal_status` (migration 024): `initiated, verification, mortgage, registration, closing, completed, cancelled`

Только `'cancelled'` присутствует в обоих наборах. Migration 024 использует `EXCEPTION WHEN OTHERS THEN NULL`, что означает: если constraint с тем же именем уже существует, блок **молча пропускается**. Но если constraint существует под **другим** именем (как здесь — `valid_deal_status`), добавляется **второй** constraint. Результат:

- `'initiated'` проходит `ck_deal_status`, но **не проходит** `valid_deal_status`
- `'negotiation'` проходит `valid_deal_status`, но **не проходит** `ck_deal_status`
- Только `'cancelled'` валиден под обоими constraint'ами

При этом `promote_to_deal.py:282` пишет `status = 'initiated'` — значит, либо один constraint был удалён вручную, либо приложение падает на CHECK (исключение подавляется где-то выше по стеку).

### 1.3 `lifecycle_stage` — неформальное поле без модели и валидации

Поле `deals.lifecycle_stage` используется в production-коде (`promote_to_deal.py:280`, `deal_resolution.py:158`, `uploads.py:362`) со значениями из `LifecycleStage` enum:

```
deal_candidate → document_review → ready_for_accounting → completed
```

При этом:
- **Нет CREATE/ALTER migration** — колонка добавлена вне Alembic
- **Нет модели** — отсутствует в SQLAlchemy `Deal` mapper
- **Нет CHECK constraint** — любое значение допустимо
- **Нет определённых переходов** — после `deal_candidate` нет кодового пути для продвижения

### 1.4 DealService state machine — мёртвый код

`backend/services/deal_service.py` определяет приватный state machine:

```python
_ALLOWED_DEAL_STATUS_TRANSITIONS = {
    "negotiation": {"offer_made", "cancelled"},
    "offer_made": {"under_review", "cancelled"},
    "under_review": {"approved", "cancelled"},
    "approved": {"closed", "cancelled"},
    "closed": set(),
    "cancelled": set(),
}
```

Метод `change_status()` **никогда не вызывается** ни одним route, consumer'ом или сервисом. Полнотекстовый поиск по кодовой базе не обнаружил вызовов. `DealService.create_deal()` также не используется — создание сделок происходит через `promote_to_deal.py` (который пишет `status='initiated'`, отсутствующий в этой машине).

---

## 2. Решение

### 2.1 Канонический жизненный цикл: Lifecycle B (migration 024)

**Lifecycle B признаётся каноническим** по следующим основаниям:

1. **Новейший constraint** — migration 024 представляет целевое состояние (024 > 001)
2. **Соответствует реальному коду** — `promote_to_deal.py:282` пишет `status = 'initiated'`
3. **Lifecycle A — мёртвый код** — подлежит удалению
4. **10-стадийный архитектурный пайплайн** (`deal_lifecycle_platform.md`) естественно мапится на значения B

Канонические значения `deals.status`:

```
initiated → verification → mortgage → registration → closing → completed
                                                                  cancelled  (из любого)
```

### 2.2 Two-tier модель: `status` (legal) + `lifecycle_stage` (product)

Deal агрегат использует два **ортогональных измерения**:

| Измерение | Поле | Назначение | Семантика |
|-----------|------|-----------|-----------|
| **Legal / Транзакционное** | `deals.status` | Где сделка находится в юридическом процессе | `initiated → verification → mortgage → registration → closing → completed` |
| **Product / Бизнес** | `deals.lifecycle_stage` | Бизнес-готовность сделки (продуктовый слой) | `deal_candidate → document_review → ready_for_accounting → completed` |

Измерения независимы, но коррелированы:

```
status:           initiated ──→ verification ──→ mortgage ──→ registration ──→ closing ──→ completed
                       │              │                │              │              │
lifecycle_stage:  deal_candidate → document_review ────→ ready_for_accounting ────→ completed
```

Маппинг `DealWorkflow.current_stage` (10-стадийный пайплайн) на `deals.status`:

| Workflow Stage | `deals.status` |
|---------------|----------------|
| LEAD, PROPERTY_SELECTION, NEGOTIATION | `initiated` |
| ADVANCE_PAYMENT, DOCUMENT_COLLECTION | `verification` |
| BANK_APPROVAL | `mortgage` |
| SIGNING | `registration` |
| REGISTRATION, TRANSFER | `closing` |
| CLOSED | `completed` |

### 2.3 Разрешённые переходы `deals.status`

| From | To | Триггер | Владелец |
|------|----|---------|----------|
| `None` (new) | `initiated` | `POST /documents/{id}/promote-to-deal` или `POST /deals` | Deal Management |
| `initiated` | `verification` | `DealContextResolutionConsumer` успех (после `document.ready`) | Deal Context |
| `initiated` | `cancelled` | Ручная отмена | Deal Management |
| `verification` | `mortgage` | Все doc requirements verified/waived | Deal Management |
| `verification` | `registration` | **Skip** — нет ипотеки (cash deal) | Deal Management |
| `verification` | `cancelled` | Ручная отмена | Deal Management |
| `mortgage` | `registration` | Подтверждение банка / skip | Deal Management |
| `mortgage` | `cancelled` | Ручная отмена | Deal Management |
| `registration` | `closing` | Регистрация завершена | Deal Management |
| `registration` | `cancelled` | Ручная отмена | Deal Management |
| `closing` | `completed` | Все средства переведены, стороны урегулированы | Deal Management |
| `closing` | `cancelled` | Ручная отмена | Deal Management |
| `completed` | — | **TERMINAL** | — |
| `cancelled` | — | **TERMINAL** | — |

### 2.4 Разрешённые переходы `lifecycle_stage`

| From | To | Триггер | Владелец |
|------|----|---------|----------|
| `None` (new) | `deal_candidate` | `promote_to_deal` | Deal Management |
| `deal_candidate` | `document_review` | `DealContextResolutionConsumer` успех | Deal Context |
| `document_review` | `ready_for_accounting` | `DealAccountingConsumer` создаёт AccountingDocument(READY) | Deal Accounting |
| `ready_for_accounting` | `completed` | Автоматически при `deals.status = completed` | Deal Management |

### 2.5 Transition ownership по Bounded Context

| Bounded Context | Владеет переходами | Механизм |
|----------------|-------------------|----------|
| **Deal Management** | `None → initiated`, `* → cancelled`, `verification → mortgage`, `mortgage → registration`, `registration → closing`, `closing → completed` | API endpoints + `DealLifecycleService` |
| **Deal Context** | `initiated → verification` (status) + `deal_candidate → document_review` (lifecycle_stage) | `DealContextResolutionConsumer` при `document.ready` |
| **Deal Accounting** | `document_review → ready_for_accounting` (lifecycle_stage) | `DealAccountingConsumer` при `deal.accounting_ready` |
| **Deal Workflow** | `current_stage` mapping | Read-only проекция из `deals.status` |

Кросс-контекстная коммуникация — через Event Backbone (ADR-001), без прямых записей в чужие агрегаты. Consumer'ы используют `DealLifecycleService.advance_status()` — не raw attribute writes.

### 2.6 Удаление legacy

| Компонент | Действие | Обоснование |
|-----------|----------|-------------|
| `DealService._ALLOWED_DEAL_STATUS_TRANSITIONS` | **Удалить** (строки 16-23) | Мёртвый код, несовместим с каноническим lifecycle |
| `DealService.change_status()` | **Удалить** | Нет вызовов в кодовой базе |
| CHECK `valid_deal_status` (migration 001) | **Удалить** новой миграцией | Конфликтует с `ck_deal_status`; оставить только migration 024 |

Создать:
- `DealLifecycleService` — единственный источник истины для allowed transitions
- `POST /deals/{id}/advance` — endpoint для ручного продвижения
- `POST /deals/{id}/cancel` — endpoint для отмены

---

## 3. Последствия

### 3.1 Positive

✅ **Единый канонический lifecycle** — устранены три конфликтующих определения, один источник истины (`DealLifecycleService`)

✅ **Устранён data-integrity emergency** — конфликтующие CHECK constraints заменены одним; таблица `deals` становится полностью insertable

✅ **Формализовано `lifecycle_stage`** — колонка получает модель, CHECK constraint и определённые переходы; устранена «невидимая» колонка

✅ **Мёртвый код удалён** — `DealService` state machine и `change_status()` исключены из кодовой базы

✅ **Чёткое владение переходами** — каждый bounded context владеет конкретными переходами; кросс-контекстное взаимодействие через Event Backbone

✅ **Аудит** — `DealStageTransition` записи и `deal.status_changed` события при каждом изменении статуса

### 3.2 Negative

❌ **One-way data migration** — удаление `valid_deal_status` необратимо. Если существующие записи содержат старые значения (`negotiation`, `contract_signing`, etc.), потребуется их маппинг на `initiated` **до** миграции.

❌ **Consumer'ы становятся со-владельцами переходов** — `DealContextResolutionConsumer` и `DealAccountingConsumer` теперь пишут в Deal aggregate. Граница контекста частично размывается, но контролируется через `DealLifecycleService`.

❌ **Ручное продвижение для 4 из 6 переходов** — `verification → mortgage → registration → closing → completed` требуют manual API calls. Автоматизация возможна в будущем через workflow engine.

❌ **Маппинг `DealWorkflow.current_stage` на `deals.status`** — при каждом изменении `deals.status` нужно обновлять `current_stage`, если он попадает в новый кластер. Дополнительная логика синхронизации.

### 3.3 Влияние на Bounded Contexts

| Bounded Context | Влияние |
|:----------------|:--------|
| **Deal Management** | Основные изменения: новый `DealLifecycleService`, удаление `DealService` state machine, новые API endpoints. Владеет большинством переходов. |
| **Deal Context** | `DealContextResolutionConsumer` теперь обновляет `deals.status='verification'` и `lifecycle_stage='document_review'`. Аддитивное изменение — consumer уже имеет ссылку на Deal. |
| **Deal Accounting** | `DealAccountingConsumer` теперь обновляет `lifecycle_stage='ready_for_accounting'`. Аддитивное изменение. |
| **Document Intake** | Без изменений. Document lifecycle (`UPLOADED → ... → ARCHIVED`) независим и полностью корректен. |
| **Deal Workflow** | `current_stage` мапится на кластеры `deals.status`; read-only проекция при продвижении сделки. |

### 3.4 Совместимость

| Слой | Статус | Примечание |
|:-----|:-------|:-----------|
| **API** | ✅ Совместимо | Все изменения аддитивны (новые endpoints) или удаляют неиспользуемый код |
| **Event Backbone** | ✅ Совместимо | `document.ready → deal.accounting_ready` цепочка untouched; `deal.status_changed` — новое событие, без существующих consumer'ов |
| **Consumer'ы** | ✅ Совместимо | Consumer'ы добавляют запись состояния, не меняя существующее поведение |
| **Database** | ⚠️ Требуется пре-миграционный аудит | Проверить: `SELECT COUNT(*) FROM deals WHERE status NOT IN ('initiated', 'verification', 'mortgage', 'registration', 'closing', 'completed', 'cancelled')`. Если есть строки → маппить на `initiated` |
| **lifecycle_stage** | ⚠️ Требуется backfill | Все существующие сделки имеют `deal_candidate` (пишется кодом). Проверить NULL'ы перед добавлением NOT NULL + CHECK |

---

## 4. Статус

**Accepted** — прошёл acceptance review (2026-07-29).

### Review Notes (Hermes Agent, automated review)

#### ✅ CHECK 001 (`valid_deal_status`) — БЕЗОПАСНО К УДАЛЕНИЮ
- `valid_deal_status` существует **только** как DB constraint в migration 001 (`2026_06_07_001_001_initial_schema.py:302`)
- **Ноль ссылок** в application-коде — ни один сервис/consumer/API не ссылается на этот constraint
- Удаление через `DROP CONSTRAINT IF EXISTS valid_deal_status` полностью безопасно
- Подтверждено: constraint НЕ используется нигде кроме как database-level CHECK

#### ✅ Аудит INSERT/UPDATE на `deals.status` — ПРОЙДЕН
- **Единственная production-запись статуса**: `promote_to_deal.py:282` — `status='initiated'`
- `DealService.change_status()` (строка 85: `deal.status = new_status`) — **ни одного вызова** в production-коде. Только в unit-тестах (`test_deal_service.py`)
- `DealService.close_deal()` и `cancel_deal()` — dead-code обёртки вокруг `change_status()`
- `seed_production_demo.py:74` — демо-скрипт, уже использует `'initiated'`
- Никакой другой код не пишет `deals.status`

#### ✅ Consumer Alignment — ВСЕ ПРОВЕРЕНЫ
| Consumer | Текущее состояние | Изменения ADR-042 | Вердикт |
|----------|-------------------|-------------------|---------|
| `DealContextResolutionConsumer` | Read-only по Deal. Резолвит Property/Clients, эмитит `deal.accounting_ready` | Добавляет `status='verification'` + `lifecycle_stage='document_review'` после resolve | ✅ Аддитивно, атомарно (в той же транзакции) |
| `DealAccountingConsumer` | Создаёт AccountingDocument. Не трогает Deal | Добавляет `lifecycle_stage='ready_for_accounting'` после accounting | ✅ Аддитивно, идемпотентно |
| `GraphSyncConsumer` | Entity-agnostic, синхронизирует все типы сущностей в Knowledge Graph через `GraphLifecycleService.sync_entity()` | Обработает `deal.status_changed` без изменений — просто просинхронизирует метаданные | ✅ Безопасно, идемпотентно |
| `KnowledgeRuntimeConsumer` | Только документы. Не взаимодействует с таблицей `deals` | Без изменений | ✅ Не затронут |

#### ✅ Стратегия миграции — ПОДТВЕРЖДЕНА
- Pre-migration audit queries покрывают все сценарии (старые статусы, NULL lifecycle_stage)
- Migration query корректно мапит старые значения на канонические (`negotiation`→`initiated`, `closed`→`completed`)
- Rollback strategy включает pg_dump + запись снапшотов в `deal_timeline_events`
- Единственное замечание: модель `Deal` имеет `status` default=`"negotiation"` — **обязательно** исправить на `"initiated"` (учтено в impl plan 1.3)

#### ⚠️ Risk R7 (property_id NOT NULL) — CONFIRMED OUT-OF-SCOPE
- Модель требует `property_id NOT NULL`, но `promote_to_deal.py` пишет `property_id=None`
- Это существующая проблема, не вызванная ADR-042. Не блокирует acceptance.

#### Решение: **ACCEPT**

Принятие данного ADR авторизует:
1. Database remediation (P0): удаление `valid_deal_status`, активация `ck_deal_status`, добавление CHECK на `lifecycle_stage`
2. Model & Service alignment (P1): `lifecycle_stage` в Deal model, создание `DealLifecycleService`, удаление `DealService` state machine
3. Consumer wiring (P1): `DealContextResolutionConsumer` и `DealAccountingConsumer` обновляют deal state
4. Manual advance endpoints (P2): `POST /deals/{id}/advance`, `POST /deals/{id}/cancel`

---

## 5. Связь с другими ADR

| ADR | Отношение |
|:----|:----------|
| ADR-001 | Event Backbone как append-only журнал. `deal.status_changed` добавляется без изменения существующих событий. |
| ADR-030 | Append-only Event Log + Current State. Deal status — текущее состояние, `deal_timeline_events` — аудит. |
| ADR-005 | Multi-org изоляция. Все операции над Deal в рамках `organization_id`. |

---

## Appendix A: Transition Ownership Matrix (полная)

| Transition | Owner Context | Service | Trigger Type |
|-----------|--------------|---------|-------------|
| `None → initiated` | Deal Management | `promote_to_deal.py` / `DealLifecycleService` | API call |
| `initiated → verification` | Deal Context | `DealContextResolutionConsumer` | Event: `document.ready` |
| `deal_candidate → document_review` | Deal Context | `DealContextResolutionConsumer` | Event: `document.ready` |
| `document_review → ready_for_accounting` | Deal Accounting | `DealAccountingConsumer` | Event: `deal.accounting_ready` |
| `verification → mortgage` | Deal Management | `DealLifecycleService` | Manual API |
| `verification → registration` (skip) | Deal Management | `DealLifecycleService` | Manual API (cash deal) |
| `mortgage → registration` | Deal Management | `DealLifecycleService` | Manual API |
| `registration → closing` | Deal Management | `DealLifecycleService` | Manual API |
| `closing → completed` | Deal Management | `DealLifecycleService` | Manual API |
| `ready_for_accounting → completed` | Deal Management | `DealLifecycleService` | Auto on `status=completed` |
| `* → cancelled` | Deal Management | `DealLifecycleService` | Manual API |

## Appendix B: Основание

| Документ | Роль |
|----------|------|
| `docs/architecture/deal-lifecycle-state-machine.md` | Phase A3 Discovery — полный инвентарь статусных полей, gap analysis, инварианты |
| `docs/architecture/deal-lifecycle-remediation.md` | Phase A4 Proposal — дизайн решения, фазы имплементации, backward compatibility |
| `backend/migrations/versions/024_add_check_constraints.py` | Источник канонических значений `deals.status` |
| `backend/migrations/versions/001_initial_schema.py` | Источник устаревшего CHECK constraint |
| `backend/services/deal_service.py` | Источник удаляемого мёртвого кода |
