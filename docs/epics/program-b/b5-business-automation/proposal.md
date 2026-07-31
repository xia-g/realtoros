---
title: "Phase 1 — Design Proposal: B5 Business Automation"
status: Draft
date: 2026-07-31
author: RealtorOS Architecture
context: Program B — B5 Business Automation
based_on:
  - Architecture Freeze v2 (2026-07-31)
  - ADR-043 (Automation Bounded Context, Draft)
  - B1–B4 Complete
---

# Phase 1 — Design Proposal: B5 Business Automation

> **Scope:** Automation Bounded Context — Task Orchestrator, ReminderService, EscalationService, NotificationService, AutomationScheduler, Idempotent Job Execution.
>
> **Discovery:** ADR-043 (`docs/adr/ADR-043-automation-bounded-context.md`) — полная архитектура bounded context.
>
> **Sources:** `backend/services/sla_service.py`, `backend/services/checkpoint_service.py`,
> `backend/services/deal_lifecycle_service.py`, `backend/infrastructure/event_publisher.py`,
> `backend/infrastructure/consumers/`, Architecture Freeze v2.

---

## 1. Motivation

### 1.1 The Problem

После B1–B4 система имеет:

- ✅ **Event Backbone** — at-least-once доставка, Transactional Outbox, Consumer Contract
- ✅ **SLA Tracking** — SLAService эмитит `sla.warning` и `sla.breached`
- ✅ **Checkpoint Management** — CheckpointService эмитит `checkpoint.completed`
- ✅ **Deal Lifecycle** — DealLifecycleService эмитит `deal.status_changed`
- ✅ **Compliance Gates** — ComplianceService эмитит `compliance.check_passed/failed`

**Но response loop замкнут НЕ полностью:**

1. **SLA breach detected → ничего не происходит.** Менеджер не получает уведомления. Сделка не эскалируется. Breach — просто запись в БД.
2. **Checkpoint completed → ничего не происходит.** Никто не проверяет «все ли checkpoints пройдены». Никто не создаёт задачу «Advance deal».
3. **Deal status changed → nothing happens downstream.** Нет stage-entry tasks. Нет автоматического создания SLA.
4. **Нет напоминаний.** Due date приближается — никто не предупреждает менеджера.
5. **Нет эскалаций.** Сделка зависла на стадии — никто не узнает.
6. **Нет scheduled процессов.** Всё реактивное, ничего не работает по расписанию.

B5 закрывает этот разрыв: **Automation Bounded Context** — реактивный + scheduled оркестратор, превращающий domain events в действия.

### 1.2 The Gap

```
[B1 → B4]  События генерируются (deal.status_changed, sla.breached, checkpoint.completed)
                │
                ▼
           ┌─────────────┐
           │  GAP: никто  │
           │  не слушает  │
           │  и не        │
           │  действует   │
           └──────┬───────┘
                  │
                  ▼
           ┌─────────────────────────┐
           │  B5: Automation Context │  ← ЗАКРЫВАЕТ GAP
           │  Слушает события        │
           │  Создаёт задачи         │
           │  Отправляет reminders   │
           │  Триггерит escalation   │
           └─────────────────────────┘
```

### 1.3 What B5 Delivers

B5 доставляет **6 компонентов Automation Bounded Context**:

| # | Компонент | Назначение |
|:--|-----------|-----------|
| 1 | **TaskOrchestrator** | Создание, назначение, отслеживание задач (REVIEW, ESCALATION, ADVANCE_READY) |
| 2 | **ReminderService** | Scheduled напоминания о приближающихся SLA due dates |
| 3 | **EscalationService** | Эскалация просроченных сделок (chain: agent → manager → admin) |
| 4 | **NotificationService** | Единый канал доставки уведомлений (email, push, webhook) |
| 5 | **AutomationScheduler** | Периодические проверки (due reminders, task expiration, SLA breach backup) |
| 6 | **JobIdempotencyService** | Exactly-once execution через job_key + execution table |

---

## 2. Scope

### 2.1 Добавляем

| Компонент | Описание | Файл |
|-----------|----------|------|
| **TaskOrchestrator** | Создаёт задачи при получении domain events. Назначает их на роли/пользователей. Управляет state machine PENDING → IN_PROGRESS → COMPLETED/FAILED/EXPIRED. | `backend/services/automation/task_orchestrator.py` |
| **TaskService** | CRUD операции над задачами. Claim, complete, cancel. | `backend/services/automation/task_service.py` |
| **ReminderService** | Создаёт напоминания (`automation_reminders`). Отправляет через NotificationService при `send_at`. | `backend/services/automation/reminder_service.py` |
| **EscalationService** | Управляет escalation chains. При `sla.breached`: назначает задачу следующему в цепочке. | `backend/services/automation/escalation_service.py` |
| **NotificationService** | Абстракция над каналами доставки (email, push, webhook). Единый интерфейс `send()`. | `backend/services/automation/notification/notification_service.py` |
| **AutomationScheduler** | Периодический процесс (systemd timer / cron). Проверяет: due reminders, task expiration, SLA breaches. | `backend/services/automation/automation_scheduler.py` |
| **JobIdempotencyService** | Exactly-once гарантия через `job_key` + `automation_job_executions`. Unique constraint на (job_key, attempt). | `backend/services/automation/job_idempotency.py` |
| **AutomationConsumer** | Consumer для 6 domain event types. Dispatch в TaskOrchestrator/ReminderService/EscalationService. | `backend/infrastructure/consumers/automation_consumer.py` |
| **AutomationRepository** | Репозитории для всех automation таблиц (tasks, reminders, escalations, executions, dead letters, schedules). | `backend/repositories/automation/` |
| **API Endpoints** | `GET/POST /tasks`, `POST /tasks/{id}/claim`, `POST /tasks/{id}/complete`, `GET /dead-letters`, `POST /dead-letters/{id}/resolve` | `backend/api/routes/tasks.py` |
| **Database Schema** | 6 таблиц: `automation_tasks`, `automation_reminders`, `automation_escalations`, `automation_job_executions`, `automation_dead_letters`, `automation_schedules` | Alembic migration |

### 2.2 Не входит в B5 (❌)

| Что | Почему |
|-----|--------|
| Изменение SLA tracking logic | SLAService (B4) остаётся владельцем SLA. Automation — consumer. |
| Изменение Checkpoint logic | CheckpointService (B4) остаётся владельцем. Automation читает checkpoint.completed. |
| Изменение DealLifecycleService | Инвариант I1 (sole writer) — Automation не пишет deal.status |
| Сложный workflow engine (Camunda/Temporal) | Overengineering для v1. AutomationScheduler + event-driven — достаточно |
| Real-time push (WebSocket/SSE) | NotificationService будет email-first. Push добавится позже |
| AI-driven assignment | Assignment engine — rule-based для v1 (круговая, наименьшая нагрузка). ML позже |
| Custom dashboards | API-first. Дашборды — frontend задача |
| External integrations (Slack/Telegram) | Webhook channel добавится в NotificationService как стратегия доставки |

---

## 3. Architecture Decisions

### 3.1 ADR-001: Automation — отдельный Bounded Context

| Attribute | Value |
|-----------|-------|
| **Status** | Proposed |
| **Context** | B1–B4 создали 6 bounded contexts. Нужен ли 7-й для automation? Или это часть Business Workflows? |
| **Decision** | Создать **7-й bounded context: Automation**. Workflow определяет ЧТО (stages, checkpoints). Automation определяет КТО и КОГДА (assignment, reminders, escalations). Разные concerns, разные таблицы, разные сервисы. |
| **Consequences** | (+) Чёткое разделение: workflow-определения vs. workflow-исполнение. (+) Независимое масштабирование. (+) Automation не зависит от Workflow напрямую — только через domain events. (-) Ещё один bounded context. |

### 3.2 ADR-002: Assignment — часть Automation, не Workflow

| Attribute | Value |
|-----------|-------|
| **Status** | Proposed |
| **Context** | Где живёт логика назначения задач на пользователей? В Playbook (статическое определение ролей) или в Automation (динамическое назначение)? |
| **Decision** | Assignment живёт в Automation. Playbook определяет `required_roles` (статика). Automation определяет `assigned_to` (динамика: загрузка, доступность, escalation level). TaskOrchestrator — единственный источник назначения. |
| **Consequences** | (+) Динамическое назначение: наименьшая загрузка, round-robin, escalation path. (+) Playbook остаётся read-only — не мутирует назначения. (-) Automation должен знать про роли пользователей — кешировать или join через REST. |

### 3.3 ADR-003: Двухуровневая идемпотентность

| Attribute | Value |
|-----------|-------|
| **Status** | Proposed |
| **Context** | Event Backbone гарантирует at-least-once доставку. Automation jobs (send reminder, trigger escalation) не должны выполняться дважды. Как гарантировать exactly-once? |
| **Decision** | Два уровня: **Level 1** — бизнес-ключ `job_key` (композит из task_type, deal_id, stage, trigger_event_id). **Level 2** — таблица `automation_job_executions` с UNIQUE(job_key, attempt). Перед выполнением: проверить, что нет SUCCESS для этого job_key. Если есть → skip. |
| **Consequences** | (+) Exactly-once гарантия даже при повторной доставке события. (+) Аудит всех выполнений (job_executions). (-) Дополнительная таблица. (-) job_key должен быть детерминированным и воспроизводимым. |

### 3.4 ADR-004: NotificationService — абстракция над каналами

| Attribute | Value |
|-----------|-------|
| **Status** | Proposed |
| **Context** | Уведомления нужно отправлять через email, push, webhook. Разные каналы — разные форматы, разные провайдеры. |
| **Decision** | `NotificationService` с pluggable адаптерами каналов. Интерфейс: `async def send(channel: NotificationChannel, recipient: Recipient, content: NotificationContent) -> bool`. Каналы: `EmailAdapter` (SMTP/Resend), `PushAdapter` (Firebase), `WebhookAdapter` (конфигурируемый URL). NotificationService НЕ занимается рендерингом шаблонов — только доставка. |
| **Consequences** | (+) Лёгкое добавление новых каналов. (+) Unit-тестируемость (mock адаптеры). (+) Один интерфейс для всех сервисов. (-) Адаптеры нужно конфигурировать отдельно. |

### 3.5 ADR-005: AutomationScheduler — systemd timer, не in-process loop

| Attribute | Value |
|-----------|-------|
| **Status** | Proposed |
| **Context** | Нужен периодический процесс для проверки due reminders, task expiration, SLA breaches. Где он живёт? |
| **Decision** | `AutomationScheduler` запускается как **systemd timer** (или cron job), отдельный процесс от FastAPI сервера. Каждые 60 секунд: `await scheduler.tick()`. Это НЕ background thread внутри uvicorn — отдельный процесс для изоляции, независимого перезапуска и мониторинга. |
| **Consequences** | (+) Независимый lifecycle (можно остановить/перезапустить без остановки API). (+) Не блокирует event loop FastAPI. (+) Можно мониторить отдельно (systemd unit status). (-) Дополнительный процесс. (-) Нужен отдельный конфиг systemd. |

### 3.6 ADR-006: Dead Letter — не retry queue, а ручное вмешательство

| Attribute | Value |
|-----------|-------|
| **Status** | Proposed |
| **Context** | Automation jobs с max_retries исчерпанными попытками — что с ними делать? |
| **Decision** | Dead letter queue (`automation_dead_letters`) — НЕ retry механизм (retry handled by JobIdempotencyService с attempt counter). Dead letter — для ручного вмешательства. Статусы: `PENDING_REVIEW` (ждёт человека), `RESOLVED` (исправлено и повторено), `IGNORED` (сознательно проигнорировано). API: `GET /dead-letters`, `POST /dead-letters/{id}/resolve`. |
| **Consequences** | (+) Чёткое различие: retry (автоматическое, 3 попытки) vs dead letter (ручное). (+) Audit trail решений. (-) Требует UI для dead letter management. |

---

## 4. Implementation Phases

### Phase 1: Foundation (Database + Models)

**Цель:** Создать schema, модели, репозитории. Automation Consumer без реальной логики.

| Task | Description | Time |
|------|-------------|:----:|
| M1 | Alembic migration: 6 таблиц (+ enums, индексы, constraints) | 2h |
| M2 | SQLAlchemy models: `AutomationTask`, `AutomationReminder`, `AutomationEscalation`, `AutomationJobExecution`, `AutomationDeadLetter`, `AutomationSchedule` | 1.5h |
| M3 | Repositories: `AutomationTaskRepository`, `ReminderRepository`, `EscalationRepository`, `JobExecutionRepository`, `DeadLetterRepository`, `ScheduleRepository` | 2h |
| M4 | Enum types: `automation_task_type`, `automation_task_status`, `automation_task_priority`, `automation_reminder_type`, `automation_reminder_status`, `notification_channel`, `automation_escalation_resolution`, `automation_job_type`, `automation_execution_status`, `automation_dlq_status`, `automation_schedule_type` | 1h |
| **Phase 1 Total** | | **6.5h** |

### Phase 2: Core Services

**Цель:** Реализовать сервисы без внешних зависимостей (stub-овые адаптеры для NotificationService).

| Task | Description | Time |
|------|-------------|:----:|
| S1 | `JobIdempotencyService` — execute_job() с job_key dedup, attempt counter, dead letter routing | 3h |
| S2 | `TaskOrchestrator` — create_task(), assign_task(), mark_completed(), mark_expired() | 3h |
| S3 | `TaskService` — CRUD + claim/complete/cancel/filter | 2h |
| S4 | `ReminderService` — schedule_reminder(), cancel_reminder() | 1.5h |
| S5 | `EscalationService` — trigger_escalation(), resolve_escalation(), get_chain() | 2h |
| S6 | `NotificationService` — интерфейс + StubEmailAdapter (логгирует вместо отправки) | 1.5h |
| **Phase 2 Total** | | **13h** |

### Phase 3: AutomationConsumer + Wiring

**Цель:** Подключить AutomationConsumer к Event Backbone. Реальные реакции на события.

| Task | Description | Time |
|------|-------------|:----:|
| C1 | `AutomationConsumer` — 6 handlers (deal.status_changed, checkpoint.completed, sla.warning, sla.breached, compliance.check_failed, document.ready) | 4h |
| C2 | Consumer registration: `EventPublisher.register_consumer()` для всех 6 event types | 1h |
| C3 | End-to-end dispatch: event → AutomationConsumer → TaskOrchestrator/ReminderService/EscalationService | 2h |
| C4 | `deal.status_changed` handler: create stage-entry REVIEW task + schedule SLA warning reminder | 3h |
| C5 | `checkpoint.completed` handler: check if all required done → create ADVANCE_READY task | 2h |
| C6 | `sla.warning` handler: send reminder via ReminderService | 1.5h |
| C7 | `sla.breached` handler: escalate via EscalationService + create ESCALATION task | 2h |
| C8 | `compliance.check_failed` handler: create COMPLIANCE_REVIEW task | 1.5h |
| C9 | `document.ready` handler: create CONTEXT_REVIEW task (if AMBIGUOUS resolution) | 1.5h |
| **Phase 3 Total** | | **18.5h** |

### Phase 4: NotificationService — Production Adapters

**Цель:** Реальные email/push/webhook адаптеры.

| Task | Description | Time |
|------|-------------|:----:|
| N1 | `EmailAdapter` — SMTP/Resend интеграция, шаблоны (Jinja2) | 3h |
| N2 | `PushAdapter` — Firebase Cloud Messaging stub (postpone? full impl позже) | 1.5h |
| N3 | `WebhookAdapter` — HTTP POST на конфигурируемый URL с retry | 2h |
| N4 | `NotificationService.send()` — выбор адаптера по channel, fallback логика | 1.5h |
| N5 | Шаблоны уведомлений: `templates/reminder.html`, `templates/escalation.html`, `templates/task_assigned.html` | 2h |
| **Phase 4 Total** | | **10h** |

### Phase 5: AutomationScheduler

**Цель:** Периодический процесс для due reminders, task expiration, SLA breach backup detection.

| Task | Description | Time |
|------|-------------|:----:|
| T1 | `AutomationScheduler.tick()` — основной цикл | 3h |
| T2 | `_process_due_reminders()` — find reminders where send_at <= now() AND status = PENDING → ReminderService | 2h |
| T3 | `_expire_tasks()` — find tasks where due_date < now() AND status = PENDING → mark EXPIRED → возможно escalate | 2h |
| T4 | `_detect_sla_breaches()` — backup breach detection (на случай если SLAService пропустил) | 2h |
| T5 | `_retry_dead_letters()` — переобработка failed jobs с attempt < max_retries | 2h |
| T6 | systemd timer unit: `automation-scheduler.timer` + `automation-scheduler.service` | 1h |
| T7 | Heartbeat monitoring: `automation_schedules.updated_at` обновляется каждые 30s для liveness check | 1h |
| **Phase 5 Total** | | **13h** |

### Phase 6: API + Tests

**Цель:** API endpoints, integration тесты, observability.

| Task | Description | Time |
|------|-------------|:----:|
| A1 | `GET /api/v1/tasks` — filter by status, assignee, deal, priority, due_date range | 2h |
| A2 | `POST /api/v1/tasks/{id}/claim` — claim task, проверка не claimed другим | 1.5h |
| A3 | `POST /api/v1/tasks/{id}/complete` — complete task, notes | 1h |
| A4 | `GET /api/v1/dead-letters` — list dead letters, filter by status | 1.5h |
| A5 | `POST /api/v1/dead-letters/{id}/resolve` — RETRY, IGNORE, с notes | 1h |
| A6 | Unit tests: все сервисы (mock репозитории) | 4h |
| A7 | Integration tests: E2E event → task → reminder → escalation flow | 3h |
| A8 | Observability: structlog для всех automation сервисов, метрики (Prometheus формат) | 2h |
| **Phase 6 Total** | | **16h** |

### Total Estimate: ~77 hours

---

## 5. Risks & Mitigations

| Risk | Probability | Impact | Mitigation |
|------|:----------:|:------:|------------|
| **R1: Event storm** — много одновременных deal.status_changed → flood automation_tasks | Medium | High | Batch insert, idempotency dedup по job_key, rate limiting на AutomationConsumer |
| **R2: AutomationScheduler не запущен** | Low | Critical | Heartbeat monitoring. Alert если нет обновлений > 120s. systemd auto-restart. |
| **R3: Email delivery failure** | High | Medium | Retry 3x через JobIdempotencyService. Dead letter для manual follow-up. Fallback: push/webhook если email недоступен. |
| **R4: Неправильное назначение задач** (все задачи уходят одному пользователю) | Medium | Low | Round-robin + least-loaded алгоритм. Логи assignment решений. |
| **R5: Outbox backlog** — если AutomationConsumer медленный | Medium | Medium | Consumer pooling (можно развернуть несколько экземпляров AutomationConsumer). Idempotency защищает от дублирования. |

---

## 6. Success Criteria

| # | Criterion | Measurement |
|:--|-----------|------------|
| SC1 | AutomationConsumer обрабатывает все 6 event types | Функциональный тест: отправить каждое событие → проверить что task/reminder/escalation создан |
| SC2 | Idempotency гарантирована | Отправить одно событие дважды → только одна task/reminder запись |
| SC3 | Reminder отправляется за 24h до SLA due date | Интеграционный тест: создать deal → проверить automation_reminders.send_at |
| SC4 | Escalation при sla.breached | Интеграционный тест: пометить SLA как breached → проверить escalation и task |
| SC5 | Dead letter при 3x failures | Unit-тест: mock failing action → 3 retries → dead letter created |
| SC6 | AutomationScheduler heartbeat | systemd unit active, automation_schedules.updated_at updated every 30s |
| SC7 | API claim/complete/complete flow | API тест: GET tasks → claim → complete → статус обновлён |
| SC8 | Не нарушен I1 (sole writer deal.status) | Grep audit: `deal.status =` только в `deal_lifecycle_service.py` |
| SC9 | Все automation события через Outbox | Emit только через `EventAdapter.to_integration()` → INSERT в event_outbox |

---

## 7. Out of Scope (Future B6+)

| Item | Rationale |
|------|-----------|
| AI-driven task prioritization | v1 — rule-based. ML model for priority позже |
| Complex workflow engine (Temporal/Camunda) | Overengineering для v1. AutomationScheduler + consumer — достаточно |
| Custom notification templates UI | v1 — Jinja2 templates в коде. WYSIWYG editor позже |
| Real-time push notifications (WebSocket) | v1 — email-first. Push добавится через Firebase adapter |
| Mobile push notifications | v1 — API-first. Firebase integration в Phase 4 (stub) |
| Multi-channel escalation (SMS, Telegram, Slack) | v1 — email + webhook. Остальные каналы через NotificationService plugins |
| SLA analytics dashboard | v1 — API returns data. Дашборд — frontend B6 |

---

## Appendix A: Automation Event Flow (Detail)

```
deal.status_changed
  │
  ├─→ TaskOrchestrator.create_task(REVIEW, "Review deal documents for stage X")
  ├─→ ReminderService.schedule_reminder(send_at = due_date - 24h)
  └─→ Emits: task.created

checkpoint.completed
  │
  ├─→ Check if all required checkpoints done
  ├─→ YES: TaskOrchestrator.create_task(ADVANCE_READY, "All checkpoints complete — advance deal")
  └─→ NO: no-op

sla.warning
  │
  └─→ ReminderService.send_reminder(deal_id, stage, channel=EMAIL)
       └─→ Emits: reminder.sent

sla.breached
  │
  ├─→ TaskOrchestrator.mark_expired(original REVIEW task)
  ├─→ EscalationService.trigger_escalation(deal_id, level=1, role=ROLE_MANAGER)
  ├─→ TaskOrchestrator.create_task(ESCALATION, priority=HIGH, assigned_role=ROLE_MANAGER)
  └─→ Emits: escalation.triggered, task.created

compliance.check_failed
  │
  └─→ TaskOrchestrator.create_task(COMPLIANCE_REVIEW, "Compliance check failed — review required")
       └─→ Emits: task.created

document.ready
  │
  └─→ If DCR resolution = AMBIGUOUS:
       └─→ TaskOrchestrator.create_task(CONTEXT_REVIEW, "Deal context resolution ambiguous — manual review needed")
            └─→ Emits: task.created
```

## Appendix B: File Tree

```
backend/
├── services/automation/
│   ├── __init__.py
│   ├── task_orchestrator.py        # Task creation, assignment, lifecycle
│   ├── task_service.py             # CRUD operations on tasks
│   ├── reminder_service.py         # Reminder scheduling & delivery
│   ├── escalation_service.py       # Escalation chain management
│   ├── notification/
│   │   ├── __init__.py
│   │   ├── notification_service.py # Unified notification interface
│   │   ├── adapters/
│   │   │   ├── __init__.py
│   │   │   ├── email_adapter.py    # SMTP/Resend
│   │   │   ├── push_adapter.py     # Firebase (stub)
│   │   │   └── webhook_adapter.py  # HTTP POST
│   │   └── templates/              # Jinja2 email templates
│   │       ├── reminder.html
│   │       ├── escalation.html
│   │       └── task_assigned.html
│   ├── automation_scheduler.py     # Periodic checks
│   └── job_idempotency.py          # Exactly-once execution
├── infrastructure/consumers/
│   └── automation_consumer.py      # Consumer for 6 event types
├── repositories/automation/
│   ├── __init__.py
│   ├── task_repository.py
│   ├── reminder_repository.py
│   ├── escalation_repository.py
│   ├── job_execution_repository.py
│   ├── dead_letter_repository.py
│   └── schedule_repository.py
├── api/routes/
│   └── tasks.py                    # Task API endpoints
└── models/automation/
    ├── __init__.py
    ├── task.py
    ├── reminder.py
    ├── escalation.py
    ├── job_execution.py
    ├── dead_letter.py
    └── schedule.py
```
