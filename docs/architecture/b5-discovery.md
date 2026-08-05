---
status: Draft
date: 2026-07-31
author: Hermes Agent (B5 Phase 0)
version: 1.0.0
context: Architecture Freeze v2 → B5 Phase 0 Automation Architecture Discovery
base_commit: current (post-B4 Phase 0)
parent: docs/architecture/architecture-freeze-v2.md
---

# B5 Phase 0 — Automation Architecture Discovery

> Код не пишем. Inventory automation mechanisms, trigger event gaps, target services design.

---

## 1. Existing Automation Mechanisms

### 1.1 SystemJob — Task Scheduling Framework

**Модель:** `backend/models/system_job.py` → table `system_jobs`

| Поле | Тип | Назначение |
|------|-----|-----------|
| `name` | STRING(255) | Человекочитаемое имя задачи |
| `task_type` | STRING(100) | Тип задачи (lookup в `_TASK_REGISTRY`) |
| `status` | STRING(20) | pending / running / completed / failed / cancelled |
| `priority` | INT | Приоритет (0 = default) |
| `trigger` | STRING(50) | once / interval / cron / date |
| `trigger_args` | JSONB | Аргументы триггера (run_date, cron expression, ...) |
| `payload` | JSONB | Данные задачи (напр. `{"deal_id": "...", "user_id": "..."}`) |
| `result` | JSONB | Результат выполнения |
| `error_message` | TEXT | Текст ошибки при failure |
| `retry_count` / `max_retries` | INT | Retry tracking |
| `scheduled_at` | TIMESTAMPTZ | Когда запланировано |
| `started_at` / `completed_at` | TIMESTAMPTZ | Фактическое время выполнения |
| `created_by` | UUID | Кто создал задачу |

**Сервис:** `backend/services/system_job_service.py` — `SystemJobService`
- `create_job()` — создание задачи с любым trigger
- `get_job()` / `list_jobs()` — чтение
- `retry_job()` — повтор
- `cancel_job()` — отмена

**API:** `/api/v1/jobs` → `backend/api/routes/system_jobs.py` (✅ Domain, SQLAlchemy)

### 1.2 APScheduler Integration

**Файл:** `backend/core/scheduler.py`

```
APScheduler (AsyncIOScheduler)
├── register_task(task_type, handler)     # регистрирует handler в _TASK_REGISTRY
├── schedule_job(job_id, task_type, ...)  # добавляет задачу в планировщик
├── start_scheduler() / stop_scheduler()  # управление жизненным циклом
└── execute_job(job_id, task_type, ...)   # вызывает handler из _TASK_REGISTRY
```

**Поддерживаемые триггеры:** `once`, `interval`, `cron`, `date`

**ВАЖНО:** APScheduler **не запущен** в `main.py` lifepsan — код существует, но не активирован. Только `EventPublisher` стартует как фоновая задача.

### 1.3 Accounting Job Scheduler

**Файл:** `backend/accounting/orchestrator/job_scheduler.py`

Три polling-функции для accounting processing pipeline:
- `poll_recognition(limit)` — NEW → RECOGNIZING
- `poll_decision(limit)` — READY_FOR_DECISION → DECIDING
- `poll_retry(limit)` — FAILED → NEW (retry)

**ВАЖНО:** Это accounting-specific, не общий automation framework.

### 1.4 EventPublisher — Outbox → Consumer Delivery

**Файл:** `backend/infrastructure/event_publisher.py`

```
EventPublisher
├── poll_interval=1.0s, batch_size=50
├── fetch pending events from event_outbox
├── deliver to registered consumers by event_type
├── exponential backoff retry (1s → 2s → 4s)
├── max_retries=3 → status='dead' (dead letter)
└── graceful shutdown: drain in-flight events
```

**Статус в main.py:** ✅ Активен (lifespan background task)

### 1.5 Consumer Framework — Idempotent Dedup

**Файл:** `backend/infrastructure/consumer_base.py`

```
BaseConsumer
├── consume(event) → ConsumerResult
├── dedup via ConsumerStateRepository (consumer_name, event_id)
├── _process(event) — abstract, реализуется subclass
└── on error → не помечает processed → retry picks up
```

**Существующие consumer'ы:**

| Consumer | Event Type | В main.py? |
|----------|-----------|:----------:|
| `GraphSyncConsumer` | document.*, client.*, property.*, deal.*, lead.* | ✅ |
| `DealContextResolutionConsumer` | `document.ready` | ✅ |
| `KnowledgeRuntimeConsumer` | `document.ready` | ✅ |
| `DealAccountingConsumer` | `deal.accounting_ready` | ✅ |
| `DealTimelineConsumer` | `deal.status_changed` | ✅ |

---

## 2. Domain Events — Full Inventory

### 2.1 Events Emitted to `event_outbox` (Transactional Outbox)

| # | Event Type | Emitter | Файл | В main.py EVENT_TYPES? | Есть Consumer? |
|---|-----------|--------|------|:---:|:---:|
| 1 | `document.ready` | DocumentLifecycle.mark_document_ready | `document_lifecycle.py:112-189` | ✅ | ✅ DCR + KnowledgeRuntime |
| 2 | `deal.status_changed` | DealLifecycleService.transition | `deal_lifecycle_service.py:214-296` | ✅ | ✅ DealTimelineConsumer |
| 3 | `deal.accounting_ready` | DealContextResolutionConsumer | `deal_context_resolution_consumer.py:299-386` | ✅ | ✅ DealAccountingConsumer |
| 4 | `sla.breached` | SLAService._emit_sla_breached | `sla_service.py:316-318` | ❌ | ❌ |
| 5 | `sla.warning` | SLAService._emit_sla_warning | `sla_service.py:320-332` | ❌ | ❌ |
| 6 | `compliance.check_passed` | ComplianceService._emit_compliance_event | `compliance_service.py:360-431` | ❌ | ❌ |
| 7 | `compliance.check_failed` | ComplianceService._emit_compliance_event | `compliance_service.py:360-431` | ❌ | ❌ |
| 8 | `document.created/deleted` | (document lifecycle) | `document_lifecycle.py` | ✅ | ✅ GraphSync |
| 9 | `client.*` / `property.*` / `deal.*` / `lead.*` | (CRUD services) | various | ✅ | ✅ GraphSync |

### 2.2 Events Emitted to `deal_timeline_events` (NOT outbox)

| Event Type | Emitter | Хранилище |
|-----------|---------|----------|
| `checkpoint.completed` | CheckpointService._emit_checkpoint_completed | `deal_timeline_events` |

**Критический gap:** `checkpoint.completed` — это timeline event, а не integration event. Он не попадает в `event_outbox` и не может быть использован как automation trigger.

### 2.3 Key Gap: Unregistered Events

Три события существуют в коде (генерируются через Outbox), но **не зарегистрированы в EventPublisher**:

```
sla.breached          ← пишется в event_outbox, но НИКТО не читает
sla.warning           ← пишется в event_outbox, но НИКТО не читает
compliance.check_passed  ← пишется в event_outbox, но НИКТО не читает
compliance.check_failed  ← пишется в event_outbox, но НИКТО не читает
```

Это «тёмные» события — они генерируются, но падают в пустоту.

---

## 3. Event-Based Automation Triggers

### 3.1 Trigger: `deal.status_changed`

**Emitter:** `DealLifecycleService.transition()`  
**Payload:** `{deal_id, organization_id, old_status, new_status, old_stage, new_stage, reason, actor, timestamp}`  
**Существующий consumer:** `DealTimelineConsumer` — запись в timeline

**Automation возможности:**

| Automation | Триггер | Логика |
|-----------|---------|--------|
| NotificationService | `status_changed` → `verification` | Уведомить ответственного: «Сделка перешла на проверку» |
| NotificationService | `status_changed` → `mortgage` | Уведомить: «Требуется одобрение банка» |
| NotificationService | `status_changed` → `closing` | Уведомить: «Сделка на закрытии» |
| NotificationService | `status_changed` → `completed` | Уведомить всех участников: «Сделка завершена» |
| NotificationService | `status_changed` → `cancelled` | Уведомить: «Сделка отменена» |
| TaskOrchestrator | `status_changed` → `verification` | Создать задачу «Проверить документы» |
| TaskOrchestrator | `status_changed` → `mortgage` | Создать задачу «Подать заявку в банк» |
| TaskOrchestrator | `status_changed` → `registration` | Создать задачу «Подать документы в Росреестр» |

### 3.2 Trigger: `sla.breached`

**Emitter:** `SLAService.check_overdue()`  
**Payload:** `{deal_id, organization_id, sla_id, stage_key, due_date, status: "breached", progress}`  
**Consumer:** ❌ НЕТ

**Automation возможности:**

| Automation | Логика |
|-----------|--------|
| EscalationService | Эскалация: уведомить менеджера/руководителя |
| NotificationService | Уведомить ответственного: «SLA нарушен по этапу {stage_key}» |
| TaskOrchestrator | Создать задачу «Срочно: просрочен SLA» |
| SystemJob | Запланировать автоматическую проверку через 24h |

### 3.3 Trigger: `sla.warning`

**Emitter:** `SLAService.check_warning()`  
**Payload:** `{deal_id, organization_id, sla_id, stage_key, due_date, status: "warning", progress, remaining_hours}`  
**Consumer:** ❌ НЕТ

**Automation возможности:**

| Automation | Логика |
|-----------|--------|
| ReminderService | Напомнить: «До дедлайна этапа {stage_key} осталось {remaining_hours}ч» |
| NotificationService | Предупреждение: «Приближается дедлайн по сделке» |

### 3.4 Trigger: `checkpoint.completed`

**Проблема:** не integration event (не в event_outbox), а timeline event.  
**Решение:** либо:
- (A) Дублировать как `checkpoint.completed` в `event_outbox`
- (B) Использовать `deal.status_changed` как прокси (checkpoint completion часто вызывает transition)
- (C) Создать отдельный emitter в `CheckpointService`

**Automation возможности (при наличии integration event):**

| Automation | Логика |
|-----------|--------|
| TaskOrchestrator | При завершении последнего required checkpoint → создать задачи для следующего этапа |
| NotificationService | «Чекпоинт {label} выполнен» → уведомить участников |

### 3.5 Trigger: `compliance.check_passed` / `compliance.check_failed`

**Emitter:** `ComplianceService.check_transition()`  
**Consumer:** ❌ НЕТ

**Automation возможности:**

| Automation | Логика |
|-----------|--------|
| NotificationService | `check_failed` → уведомить: «Переход заблокирован: {reasons}» |
| TaskOrchestrator | `check_failed` → создать задачи для устранения проблем |
| EscalationService | `check_failed` × 3 подряд → эскалация |

### 3.6 New Event Proposal: `checkpoint.overdue`

Нет существующего механизма обнаружения просроченных чекпоинтов. `DealCheckpoint` имеет `created_at` + `completed_at`, но нет `due_date`. SLA есть только на уровне stage (через `deal_slas`), не на уровне checkpoint.

**Предложение:** добавить `due_date` в `DealCheckpoint` или вычислять overdue относительно `stage_duration` из playbook. Периодический job (cron) → сканирует незавершённые checkpoints → emit `checkpoint.overdue`.

| Automation | Логика |
|-----------|--------|
| ReminderService | «Чекпоинт {label} просрочен» |
| EscalationService | При 3+ overdue → эскалация руководителю |

---

## 4. Target Automation Services

### 4.1 ReminderService

**Задача:** напоминания о приближающихся дедлайнах (checkpoint, SLA).

**Триггеры:**
- `sla.warning` → напоминание за 24h до дедлайна
- `checkpoint.overdue` (новый) → напоминание о просроченном чекпоинте
- Периодический cron-job: сканировать все активные SLA и checkpoints, отправлять напоминания

**Механизм доставки:**
- Через NotificationService (нотификация в UI)
- Email (через внешний сервис)
- Telegram (через Hermes Gateway)

**Интеграция:** consumer событий, не прямой доступ к БД.

### 4.2 NotificationService (расширение)

**Существующее состояние:**
- `backend/services/notification_service.py` — базовая CRUD-обёртка
- `Notification` — user_id, notification_type, title, body, payload, status (pending/sent/read)
- Нет каналов доставки (email, push, Telegram)
- Нет batch-операций
- Нет grouping/summarization

**Необходимые расширения:**
- `send_notification()` с выбором канала
- Каналы: in-app (текущий), email, Telegram
- Batch delivery (один пользователь → несколько нотификаций → один дайджест)
- Event-driven: consumer `deal.status_changed`, `sla.breached`, `sla.warning`

### 4.3 EscalationService

**Задача:** эскалация при критических событиях.

**Триггеры:**
- `sla.breached` → уведомить руководителя
- `compliance.check_failed` × N подряд → эскалация
- `checkpoint.overdue` × 3+ → эскалация

**Правила эскалации:**
```
Level 1 (immediate): уведомить assigned_to пользователя
Level 2 (after 24h breach): уведомить менеджера (role-based lookup)
Level 3 (after 72h breach): уведомить руководителя организации
```

**Интеграция:** consumer событий → NotificationService.send(channel=email, priority=high)

### 4.4 TaskOrchestrator

**Задача:** автоматическая генерация задач при событиях.

**Триггеры:**
- `deal.status_changed` → создать задачи для нового этапа
- `checkpoint.completed` (последний в stage) → создать задачи следующего этапа
- `compliance.check_failed` → создать задачи для устранения
- `sla.breached` → создать задачу «Разобраться с просрочкой»

**Генерация задач из Playbook:**
```python
# deal.status_changed → verification
playbook.current_stage("verification").tasks → [
    TaskTemplate("Проверить паспортные данные", assigned_to=deal.responsible_user),
    TaskTemplate("Проверить ДКП", assigned_to=deal.responsible_user),
    ...
]
```

**Интеграция:** consumer событий → TaskService.create_task()

### 4.5 Automation Cron Jobs (периодические)

Периодические проверки через APScheduler (cron trigger):

| Job | Интервал | Логика |
|-----|---------|--------|
| `sla-overdue-checker` | Каждые 15 мин | Сканировать активные SLA → `check_overdue()` / `check_warning()` |
| `checkpoint-overdue-checker` | Каждый час | Сканировать незавершённые checkpoints → emit `checkpoint.overdue` |
| `reminder-dispatch` | Каждые 30 мин | Сканировать pending reminders → доставить через NotificationService |
| `escalation-check` | Каждые 30 мин | Проверить открытые breached SLA → эскалация при превышении threshold |

**ВАЖНО:** APScheduler не активирован в main.py. Нужно добавить `start_scheduler()` в lifespan.

---

## 5. Event Registration Gaps — Fix Required

### 5.1 `main.py` — Missing Event Types

Текущий список `EVENT_TYPES` в `main.py:114-130`:

```python
EVENT_TYPES = [
    "document.ready", "document.created", "document.deleted",
    "client.created", "client.updated", "client.deleted",
    "property.created", "property.updated", "property.deleted",
    "deal.created", "deal.updated", "deal.deleted",
    "deal.accounting_ready",
    "lead.converted", "lead.merged",
]
```

**Не хватает:** `deal.status_changed`, `sla.breached`, `sla.warning`, `compliance.check_passed`, `compliance.check_failed`

**Note:** `deal.status_changed` зарегистрирован **отдельно** (L146-147), не в общем списке. Но для `sla.*` и `compliance.*` нет вообще никакой регистрации.

### 5.2 Required Event Registrations (B5 Phase 1)

```python
# Добавить в EVENT_TYPES:
"sla.breached",
"sla.warning",
"compliance.check_passed",
"compliance.check_failed",
"checkpoint.overdue",        # новый event (нужно создать emitter)

# Зарегистрировать consumer'ы:
publisher.register_consumer("sla.breached", escalation_consumer.consume)
publisher.register_consumer("sla.breached", notification_consumer.consume)
publisher.register_consumer("sla.warning", reminder_consumer.consume)
publisher.register_consumer("sla.warning", notification_consumer.consume)
publisher.register_consumer("compliance.check_failed", notification_consumer.consume)
publisher.register_consumer("compliance.check_failed", task_orchestrator.consume)
publisher.register_consumer("deal.status_changed", task_orchestrator.consume)
```

---

## 6. Integration Architecture — All Through Domain Events

### 6.1 Design Principle

```
┌─────────────────────────────────────────────────────────────────┐
│                     ARCHITECTURE FREEZE V2                       │
│  Никакой прямой доступ к БД из automation сервисов.              │
│  Всё — через Domain Events → Event Outbox → EventPublisher →    │
│  Consumer (с dedup).                                             │
└─────────────────────────────────────────────────────────────────┘
```

### 6.2 Event Flow

```
┌──────────────────┐     INSERT INTO event_outbox     ┌──────────────┐
│  Domain Service  │ ─────────────────────────────────→│ event_outbox │
│  (синхронно, в   │                                   │ (status:     │
│   той же транз.) │                                   │  pending)    │
└──────────────────┘                                   └──────┬───────┘
                                                             │
                                                    poll 1/sec│
                                                             ↓
                                                   ┌──────────────────┐
                                                   │  EventPublisher  │
                                                   │  (at-least-once) │
                                                   └──────┬───────────┘
                                                          │
                              ┌───────────────────────────┼──────────────────────────┐
                              │                           │                          │
                              ↓                           ↓                          ↓
                    ┌──────────────────┐    ┌──────────────────┐    ┌──────────────────┐
                    │ EscalationConsumer│   │NotificationConsumer│  │TaskOrchestrator  │
                    │ (consume:        │    │ (consume:        │    │ Consumer         │
                    │  sla.breached)   │    │  sla.breached,   │    │ (consume:        │
                    └────────┬─────────┘    │  sla.warning,    │    │  deal.status_    │
                             │              │  status_changed) │    │  changed,        │
                             │              └────────┬─────────┘    │  checkpoint.*)   │
                             │                       │              └────────┬─────────┘
                             ↓                       ↓                       ↓
                    ┌──────────────┐    ┌──────────────┐    ┌──────────────┐
                    │ Notification │    │ Notification │    │  TaskService │
                    │ (priority=   │    │ (normal)     │    │ .create_task │
                    │  high,       │    │              │    │  ()          │
                    │  email)      │    │              │    └──────────────┘
                    └──────────────┘    └──────────────┘
```

### 6.3 Invariant Compliance

All automation services MUST respect Architecture Freeze v2 invariants:

| Invariant | Automation Compliance |
|-----------|----------------------|
| **I1**: DealLifecycleService — sole writer `deal.status` | ✅ Automation НИКОГДА не пишет `deal.status` |
| **I2**: DealLifecycleService — sole writer `deal.lifecycle_stage` | ✅ Automation НИКОГДА не пишет `deal.lifecycle_stage` |
| **I10**: Transactional Outbox — единственный путь публикации | ✅ Все automation events через `event_outbox` |
| **I4**: Все события имеют `correlation_id` | ✅ `EventAdapter.to_integration()` гарантирует |

---

## 7. Recommended B5 Phase 1 Action Items

### 7.1 Priority 1 — Critical (Activate Dead Events)

1. **Зарегистрировать `sla.breached`, `sla.warning` в EventPublisher**
   - Добавить в `EVENT_TYPES` в `main.py`
   - Event уже генерируется — нужно только подписать consumer

2. **Зарегистрировать `compliance.check_passed`, `compliance.check_failed` в EventPublisher**
   - Event уже генерируется — нужно только подписать consumer

3. **Активировать APScheduler в lifespan**
   - Добавить `start_scheduler()` в `main.py:lifespan`
   - Зарегистрировать cron-задачи

### 7.2 Priority 2 — Core Automation Services

4. **NotificationService Enhancement**
   - Добавить каналы: email, Telegram
   - Создать `NotificationConsumer` для всех automation events
   - Batch delivery + digest

5. **ReminderService**
   - Consumer для `sla.warning`
   - Cron-job для периодической проверки checkpoints
   - Доставка через NotificationService

6. **EscalationService**
   - Consumer для `sla.breached`, `compliance.check_failed`
   - Level 1/2/3 escalation rules
   - Доставка через NotificationService

### 7.3 Priority 3 — Task Orchestration

7. **TaskOrchestrator Consumer**
   - Consumer для `deal.status_changed` → генерация задач из Playbook
   - Consumer для `checkpoint.completed` → генерация задач следующего этапа
   - Consumer для `compliance.check_failed` → задачи на исправление

8. **`checkpoint.overdue` Event**
   - Добавить `due_date` в `DealCheckpoint` (или вычислить из playbook)
   - Cron-job: `checkpoint-overdue-checker`
   - Emit `checkpoint.overdue` в `event_outbox`

---

## 8. Summary

| Аспект | Статус |
|--------|--------|
| SystemJob framework | ✅ Готов (CRUD + API) |
| APScheduler | ✅ Код готов, ❌ не активирован в main.py |
| EventPublisher (outbox delivery) | ✅ Активен, 5 consumer'ов |
| Consumer Framework (dedup) | ✅ BaseConsumer + ConsumerStateRepository |
| SLA breach/warning events | ✅ Генерируются, ❌ никто не читает |
| Compliance events | ✅ Генерируются, ❌ никто не читает |
| NotificationService | 🟡 Базовый CRUD, нет каналов доставки |
| ReminderService | ❌ Не существует |
| EscalationService | ❌ Не существует |
| TaskOrchestrator | ❌ Не существует |
| checkpoint.overdue event | ❌ Не существует |
| Integration через domain events | ✅ Архитектура готова (Outbox → Publisher → Consumer) |

**Bottom line:** Automation infrastructure (SystemJob, APScheduler, EventPublisher, Consumer framework) уже существует и протестирована. Основная работа B5 — создать automation consumer'ы, которые реагируют на уже генерируемые события (`sla.breached`, `sla.warning`, `compliance.*`, `deal.status_changed`) и build Reminder/Notification/Escalation/TaskOrchestrator сервисы на их основе. Никакого прямого доступа к БД — всё через domain events.

---

*Документ создан 2026-07-31. Версия 1.0.0.*
*Parent: Architecture Freeze v2.*
*Следующий шаг: B5 Phase 1 — Automation Services Implementation.*
