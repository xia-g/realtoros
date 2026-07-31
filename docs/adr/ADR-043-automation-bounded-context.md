---
status: Draft
date: 2026-07-31
author: Architect (RealtorOS)
context: Program B — B5 Business Automation
based_on:
  - Architecture Freeze v2 (2026-07-31)
  - ADR-042 (Deal Lifecycle State Machine)
  - ADR-020 (Deal Lifecycle Validation Contract)
  - ADR-030 (Append-only Event Log vs Full Event Sourcing)
supersedes: None
extends: Architecture Freeze v2 §1.7 (new bounded context)
---

# ADR-043: Automation Bounded Context — Task State, Scheduling, Idempotency, Escalation

---

## 1. Контекст

### 1.1 Текущее состояние после B1–B4

Architecture Freeze v2 (2026-07-31) фиксирует состояние после завершения B1–B4:

- **6 bounded contexts**: Document Intake, Deal Management, Organization Domain, Business Workflows, Knowledge Runtime, Accounting
- **SLAService** (`backend/services/sla_service.py`) уже эмитит `sla.breached` и `sla.warning` события
- **CheckpointService** эмитит `checkpoint.completed` события
- **DealLifecycleService** эмитит `deal.status_changed` события
- **Event Backbone** (Stream 3) обеспечивает at-least-once доставку через Transactional Outbox

**Чего нет:**

- ❌ Нет Task state machine — кто владеет задачами, их жизненным циклом?
- ❌ Нет ReminderService — кто отправляет напоминания о приближающихся SLA?
- ❌ Нет EscalationService — кто эскалирует просроченные сделки?
- ❌ Нет NotificationService — единый канал доставки уведомлений (email, push, webhook)
- ❌ Нет AutomationScheduler — периодические процессы (SLA breach detection, due reminders)
- ❌ Нет idempotency mechanism для automated jobs
- ❌ Нет observability контура для automation failures

### 1.2 Ручной режим vs автоматизация

Текущий процесс: пользователь **вручную** вызывает `POST /deals/{id}/advance` после ручной проверки checkpoint'ов. SLA tracking — read-only (SLAService вычисляет прогресс, эмитит breach/warning). Но breach **не приводит к действию** — никто не назначает задачу, не отправляет reminder, не эскалирует менеджеру.

B5 вводит **Automation Bounded Context** — оркестрацию реактивных и scheduled действий на основе domain events.

### 1.3 Что решает ADR-043

ADR-043 определяет:

1. **Границы Automation Bounded Context** — что входит, что делегируется
2. **Task state ownership** — кто владеет задачами и их жизненным циклом
3. **Assignment** — где живёт логика назначения задач
4. **SLA clock lifecycle** — когда стартуют/останавливаются/приостанавливаются
5. **Domain event triggers** — какие события запускают automation
6. **Scheduled processes** — где живут и как управляются
7. **Idempotency** — как гарантировать exactly-once execution
8. **Observability** — как наблюдать automation failures

---

## 2. Решение

### 2.1 Automation Bounded Context — границы

Automation — седьмой bounded context в системе. Он является **consumer'ом** domain events и **оркестратором** реактивных действий. Он **не владеет** deal state, SLA definitions, compliance rules, checkpoint state.

```
                    ┌──────────────────────────────────────────────────────────┐
                    │              Automation Bounded Context                   │
                    │                                                          │
  domain events ───►│  ┌────────────┐  ┌──────────────┐  ┌──────────────────┐ │
  (from Event       │  │   Task     │  │  Reminder    │  │   Escalation     │ │
   Backbone)        │  │Orchestrator│  │  Service     │  │    Service       │ │
                    │  └─────┬──────┘  └──────┬───────┘  └────────┬─────────┘ │
                    │        │               │                    │           │
                    │        └───────────────┼────────────────────┘           │
                    │                        │                                │
                    │                 ┌──────▼───────┐                        │
                    │                 │ Notification │                        │
                    │                 │   Service    │                        │
                    │                 └──────┬───────┘                        │
                    └────────────────────────┼────────────────────────────────┘
                                             │
                                    ▼
                              email / push / webhook / SMS
```

**Владеет:**
- `automation_tasks` — состояние задач (PENDING, IN_PROGRESS, COMPLETED, FAILED, EXPIRED)
- `automation_reminders` — расписание напоминаний
- `automation_escalations` — эскалационные цепочки
- `automation_job_executions` — идемпотентные записи выполнения
- `automation_schedules` — cron-подобные scheduled процессы
- `automation_dead_letters` — ошибочные задачи для ручного вмешательства

**НЕ владеет (читает, но не пишет):**
- `deals` — состояние сделки (читает для контекста)
- `deal_slas` — SLA tracking (читает breach/warning события)
- `deal_checkpoints` — checkpoint state (читает checkpoint.completed события)
- `playbook_definitions` — workflow определения (читает SLA thresholds, escalation rules)

**Эмитит:**
- `task.created`, `task.assigned`, `task.completed`, `task.failed`
- `reminder.sent`, `reminder.acknowledged`
- `escalation.triggered`, `escalation.resolved`
- `notification.delivered`, `notification.failed`

### 2.2 Task State Ownership

**Automation владеет `automation_tasks`** — полным жизненным циклом задач.

```python
class AutomationTask(UUIDMixin, TimestampMixin, Base):
    __tablename__ = "automation_tasks"

    task_type: str          # REMINDER, ESCALATION, REVIEW, NOTIFICATION, CUSTOM
    status: str             # PENDING, IN_PROGRESS, COMPLETED, FAILED, EXPIRED
    priority: str           # LOW, NORMAL, HIGH, CRITICAL
    assigned_to: UUID | None  # FK → users.id (nullable — может быть системным)
    assigned_role: str | None # ROLE_MANAGER, ROLE_ADMIN, ROLE_AGENT
    deal_id: UUID | None    # FK → deals.id (опционально)
    organization_id: UUID   # FK → compliance.organization_profiles.organization_id
    trigger_event_id: UUID  # event_outbox.id — событие, создавшее задачу
    trigger_event_type: str # document.ready, sla.breached, etc.
    due_date: datetime | None
    completed_at: datetime | None
    completed_by: UUID | None
    title: str
    description: str | None
    metadata: JSONB         # гибкий контекст задачи
```

**State Machine:**

```
                               ┌──────────┐
                               │  PENDING  │
                               └─────┬─────┘
                                     │
                          ┌──────────┼──────────┐
                          │          │          │
                          ▼          ▼          ▼
                    ┌──────────┐ ┌───────┐ ┌────────┐
                    │IN_PROGRESS│ │EXPIRED│ │CANCELLED│
                    └─────┬────┘ └───────┘ └────────┘
                          │
                    ┌─────┴─────┐
                    │           │
                    ▼           ▼
              ┌──────────┐ ┌────────┐
              │COMPLETED │ │ FAILED │
              └──────────┘ └────────┘
```

Разрешённые переходы:

| From | To | Триггер |
|------|----|---------|
| `None` (new) | `PENDING` | AutomationConsumer получает domain event |
| `PENDING` | `IN_PROGRESS` | User claims task (`POST /tasks/{id}/claim`) |
| `PENDING` | `EXPIRED` | due_date прошёл, task не был claimed |
| `PENDING` | `CANCELLED` | Отмена системой (deal moved past stage) |
| `IN_PROGRESS` | `COMPLETED` | User completes task |
| `IN_PROGRESS` | `FAILED` | Автоматическое действие не удалось (3 retries) |
| `COMPLETED` | — | **TERMINAL** |
| `FAILED` | — | **TERMINAL** |
| `EXPIRED` | — | **TERMINAL** |
| `CANCELLED` | — | **TERMINAL** |

**Права записи:**
- `automation_tasks` ← ТОЛЬКО `TaskOrchestrator` + `TaskService`
- Никакой другой bounded context не пишет в `automation_tasks`

### 2.3 Assignment — часть Automation, не Workflow

**Решение:** Assignment (назначение задач на пользователей/роли) живёт в **Automation Bounded Context**, не в Workflow.

**Обоснование:**
- Workflow (PlaybookService, CheckpointService) определяет **ЧТО** должно произойти (stages, checkpoints)
- Automation определяет **КТО** и **КОГДА** — распределение работы, SLA compliance, уведомления
- Assignment logic зависит от: роли пользователя, текущей загрузки, escalation path, приоритета
- Эти факторы динамические и не относятся к статическому workflow definition

**Assignment Engine (`TaskOrchestrator`):**

```python
class TaskOrchestrator:
    async def assign_task(self, task: AutomationTask) -> UUID | None:
        """
        Determine assignee based on:
        1. Role-based: ROLE_MANAGER → user with least open tasks
        2. Escalation chain: if previous task expired → escalate to next level
        3. Round-robin: distribute evenly within role
        Returns user_id or None (falls back to role-based pool).
        """
```

Assignment происходит при создании задачи (на основе `trigger_event_type` и контекста сделки) и при эскалации (когда задача истекает или SLA breached).

### 2.4 SLA Clock Lifecycle

SLAService (B4) уже владеет tracking SLA (create, progress, breach detection). Automation **потребляет** SLA события и действует на них.

```
         Deal.stage entry
              │
              ▼
    SLAService.create_sla()  ← SLA clock STARTS
              │
              ├── sla.warning (at 75% of due time)
              │       │
              │       ▼
              │   AutomationConsumer → ReminderService.send_reminder()
              │
              ├── sla.breached (due_date passed)
              │       │
              │       ▼
              │   AutomationConsumer → EscalationService.trigger_escalation()
              │
              ▼
    SLAService.mark_completed()  ← SLA clock STOPS (deal advances past stage)
```

**START:** `deal.status_changed` → `SLAService.create_sla()` (уже реализовано в B4)

**STOP:** `deal.status_changed` (advancing past current stage) → `SLAService.mark_completed()` (уже реализовано)

**PAUSE:** `POST /slas/{sla_id}/pause` → `SLAService.pause_sla()`. Приостанавливает clock (не accumulating breach time). Resume — `POST /slas/{sla_id}/resume`.

Automation **не управляет SLA clock напрямую**. Он реагирует на SLA события (warning, breached).

### 2.5 Domain Events, триггерящие Automation

| Incoming Event | Automation Action | Создаёт Task | Отправляет Reminder | Триггерит Escalation |
|:---------------|:------------------|:------------:|:-------------------:|:--------------------:|
| `deal.status_changed` | Создать stage-entry tasks | ✅ (REVIEW, DOC_COLLECTION) | ❌ | ❌ |
| `checkpoint.completed` | Проверить: все ли checkpoints пройдены? | ✅ (ADVANCE_READY) | ❌ | ❌ |
| `sla.warning` | Напомнить о приближающемся due date | ❌ | ✅ (email/push) | ❌ |
| `sla.breached` | Эскалировать просроченную сделку | ✅ (ESCALATION) | ✅ (escalated party notified) | ✅ |
| `compliance.check_failed` | Создать review task | ✅ (COMPLIANCE_REVIEW) | ❌ | ❌ |
| `document.ready` | Контекстное разрешение → может создать task если AMBIGUOUS | ✅ (CONTEXT_REVIEW) | ❌ | ❌ |

### 2.6 Scheduled Processes

Scheduled процессы живут в `AutomationScheduler` — отдельном процессе, запускаемом через systemd timer или cron.

**Архитектура:**

```python
# backend/services/automation_scheduler.py
class AutomationScheduler:
    """
    Runs periodically (every 60s by default).
    Responsibilities:
    1. Due reminder check — find reminders where send_at <= now() AND status = PENDING
    2. Task expiration — find tasks where due_date < now() AND status = PENDING → mark EXPIRED
    3. SLA breach detection (backup) — find deals where SLA due_date < now() AND sla_status != BREACHED
    4. Dead letter retry — find failed jobs with retry_count < max_retries, retry with backoff
    """

    async def tick(self):
        await asyncio.gather(
            self._process_due_reminders(),
            self._expire_tasks(),
            self._detect_sla_breaches(),
            self._retry_dead_letters(),
        )
```

**Конфигурация (systemd):**

```
[Timer]
OnBootSec=60
OnUnitActiveSec=60
```

**Idempotency гарантия:** Каждый `tick` обрабатывает только записи со статусом PENDING. После перехода в другой статус повторная обработка невозможна.

### 2.7 Idempotency для Jobs

**Двухуровневая стратегия идемпотентности:**

#### Level 1: Business Key (job_key)

Каждая задача получает уникальный бизнес-ключ:

```python
job_key = f"{task_type}:{deal_id}:{stage}:{trigger_event_id}"
```

Примеры:
- `reminder:sla_warning:{deal_id}:{DOCUMENT_COLLECTION}:{sla_event_id}`
- `escalation:sla_breached:{deal_id}:{DOCUMENT_COLLECTION}:{sla_event_id}`
- `task:review:{deal_id}:{initiated}:{event_id}`

#### Level 2: Execution Table (automation_job_executions)

```python
class AutomationJobExecution(UUIDMixin, TimestampMixin, Base):
    __tablename__ = "automation_job_executions"

    job_key: str            # уникальный бизнес-ключ
    job_type: str           # REMINDER, ESCALATION, NOTIFICATION, TASK_ACTION
    attempt: int            # номер попытки (0-based)
    status: str             # SUCCESS, FAILED, RETRYING
    started_at: datetime
    completed_at: datetime | None
    error_message: str | None
    error_type: str | None
    metadata: JSONB

    __table_args__ = (
        UniqueConstraint('job_key', 'attempt', name='uq_job_key_attempt'),
    )
```

**Алгоритм:**

```python
async def execute_job(self, job_key: str, job_type: str, action: Callable) -> bool:
    """
    Execute job with idempotency guarantee.
    1. Check if job_key already succeeded (any attempt) → skip (idempotent)
    2. Insert new execution record (attempt = next_attempt)
    3. Execute action
    4. Mark execution as SUCCESS or FAILED
    """
    # Check if already succeeded
    existing = await self._get_last_success(job_key)
    if existing:
        logger.info("job_already_succeeded", job_key=job_key)
        return True

    # Get next attempt number
    next_attempt = await self._get_next_attempt(job_key)

    # Create execution record
    execution = AutomationJobExecution(
        job_key=job_key,
        job_type=job_type,
        attempt=next_attempt,
        status="RETRYING",
        started_at=utcnow(),
    )

    try:
        await action()
        execution.status = "SUCCESS"
        execution.completed_at = utcnow()
        return True
    except Exception as e:
        execution.status = "FAILED"
        execution.completed_at = utcnow()
        execution.error_message = str(e)
        execution.error_type = type(e).__name__

        if next_attempt < MAX_RETRIES:
            # Will be retried by AutomationScheduler or DeadLetterRetrier
            pass
        else:
            # Move to dead letter
            await self._move_to_dead_letter(job_key, execution)

        return False
```

**Гарантия:** Даже если Publisher доставит одно и то же событие дважды (at-least-once), `job_key` + `attempt` уникальность предотвращает дублирование. Второй вызов обнаружит существующую SUCCESS запись и пропустит действие.

### 2.8 Observability Automation Failures

**Три слоя наблюдаемости:**

#### Layer 1: Structured Logging

```python
logger = structlog.get_logger("automation")

# Все операции пишут структурированные логи
logger.info("task_created", task_id=..., task_type=..., deal_id=..., trigger=...)
logger.warning("task_expired", task_id=..., due_date=..., deal_id=...)
logger.error("job_failed", job_key=..., attempt=..., error=..., stacktrace=...)
```

#### Layer 2: Dead Letter Queue

```python
class AutomationDeadLetter(UUIDMixin, TimestampMixin, Base):
    __tablename__ = "automation_dead_letters"

    job_key: str
    job_type: str
    max_attempts: int
    last_error: str
    last_error_type: str
    last_attempt_at: datetime
    status: str             # PENDING_REVIEW, RESOLVED, IGNORED
    resolved_by: UUID | None
    resolution_notes: str | None
```

Dead letter записи НЕ дублируют `automation_job_executions` — они агрегируют повторные неудачи для ручного вмешательства.

#### Layer 3: Metrics (Prometheus / StatsD)

```
# Metric: automation_jobs_total{job_type, status}
# Metric: automation_job_duration_seconds{job_type}
# Metric: automation_dead_letter_count
# Metric: automation_tasks_active{priority}
```

**Alerting Rules:**

| Alert | Condition | Severity |
|-------|-----------|:--------:|
| Dead letter count > 10 in 5 min | `automation_dead_letter_count > 10` | Critical |
| Task expiration rate > 20% | `task_expired / task_created > 0.2` over 1h | Warning |
| Job failure rate > 5% | `job_failed / job_total > 0.05` over 15 min | Warning |
| Scheduler not ticking | No scheduler heartbeat > 120s | Critical |

---

## 3. Service Responsibility Matrix

| Service | Файл | Владеет | Читает | Мутирует Deal? |
|---------|------|---------|--------|:---:|
| **TaskOrchestrator** | `backend/services/automation/task_orchestrator.py` | `automation_tasks` (create, assign, complete, expire) | `deals` (read-only), `deal_slas` (read-only), `event_outbox` | ❌ |
| **ReminderService** | `backend/services/automation/reminder_service.py` | `automation_reminders` (schedule, send) | `automation_tasks`, `deal_slas` | ❌ |
| **EscalationService** | `backend/services/automation/escalation_service.py` | `automation_escalations` (chain, trigger, resolve) | `automation_tasks`, `deal_slas`, `users` | ❌ |
| **NotificationService** | `backend/services/automation/notification_service.py` | Каналы доставки (email, push, webhook) | `automation_tasks`, `users` | ❌ |
| **AutomationScheduler** | `backend/services/automation/automation_scheduler.py` | `automation_schedules`, `automation_job_executions` | `automation_tasks`, `automation_reminders`, `deal_slas` | ❌ |
| **JobIdempotencyService** | `backend/services/automation/job_idempotency.py` | `automation_job_executions`, `automation_dead_letters` | — | ❌ |

**Ключевое правило:** Automation Bounded Context **никогда не пишет** `deal.status` или `deal.lifecycle_stage`. Все изменения deal state — через `DealLifecycleService` (инвариант I1, I2 из Architecture Freeze v2).

---

## 4. Event Flow: End-to-End Example

```
1. User advances deal: POST /deals/{id}/advance → target=verification
2. DealLifecycleService.transition("initiated", "verification")
3. Emits: deal.status_changed(from="initiated", to="verification")
4. SLAService.create_sla(stage="DOCUMENT_COLLECTION") → SLA clock STARTS
5. ── Automation Consumer reacts ──
6. TaskOrchestrator.create_task(type=REVIEW, deal_id=X, due_date=now()+3d)
7. Emits: task.created
8. NotificationService.notify(assignee) → email/push
9. ── Time passes ──
10. AutomationScheduler tick: detects sla.warning (75% of due)
11. ReminderService.send_reminder(deal_id, stage) → email
12. Emits: reminder.sent
13. ── Due date passed ──
14. SLAService detects breach → emits sla.breached
15. Automation Consumer:
    - TaskOrchestrator.mark_expired(original_task)
    - EscalationService.trigger_escalation(deal_id, chain=MANAGER)
    - TaskOrchestrator.create_task(type=ESCALATION, assigned_role=ROLE_MANAGER, priority=HIGH)
    - Emits: escalation.triggered, task.created
16. NotificationService.notify(manager) → critical email/push
```

---

## 5. Database Schema (Automation Bounded Context)

```sql
-- automation_tasks: Task state
CREATE TABLE automation_tasks (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    task_type automation_task_type NOT NULL,         -- REMINDER, ESCALATION, REVIEW, NOTIFICATION, CUSTOM
    status automation_task_status NOT NULL DEFAULT 'PENDING',
    priority automation_task_priority NOT NULL DEFAULT 'NORMAL',
    assigned_to UUID REFERENCES users(id),
    assigned_role VARCHAR,                           -- ROLE_MANAGER, ROLE_ADMIN, ROLE_AGENT
    deal_id UUID REFERENCES deals(id),
    organization_id UUID NOT NULL,
    trigger_event_id UUID,
    trigger_event_type VARCHAR NOT NULL,
    due_date TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    completed_by UUID REFERENCES users(id),
    title VARCHAR NOT NULL,
    description TEXT,
    metadata JSONB NOT NULL DEFAULT '{}',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_automation_tasks_assignee ON automation_tasks(assigned_to, status);
CREATE INDEX idx_automation_tasks_deal ON automation_tasks(deal_id);
CREATE INDEX idx_automation_tasks_due ON automation_tasks(due_date) WHERE status = 'PENDING';

-- automation_reminders: Reminder schedule
CREATE TABLE automation_reminders (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    reminder_type automation_reminder_type NOT NULL,  -- SLA_WARNING, STAGE_ENTRY, CUSTOM
    deal_id UUID REFERENCES deals(id),
    task_id UUID REFERENCES automation_tasks(id),
    send_at TIMESTAMPTZ NOT NULL,
    sent_at TIMESTAMPTZ,
    status automation_reminder_status NOT NULL DEFAULT 'PENDING',
    channel notification_channel NOT NULL DEFAULT 'EMAIL',  -- EMAIL, PUSH, SMS, WEBHOOK
    recipient_user_id UUID REFERENCES users(id),
    recipient_role VARCHAR,
    title VARCHAR NOT NULL,
    body TEXT NOT NULL,
    metadata JSONB NOT NULL DEFAULT '{}',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_reminders_send_at ON automation_reminders(send_at) WHERE status = 'PENDING';

-- automation_escalations: Escalation chains
CREATE TABLE automation_escalations (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    deal_id UUID REFERENCES deals(id),
    sla_id UUID REFERENCES deal_slas(id),
    escalation_level INT NOT NULL DEFAULT 1,
    escalated_to_role VARCHAR NOT NULL,               -- ROLE_MANAGER, ROLE_ADMIN
    escalated_to_user_id UUID REFERENCES users(id),
    triggered_by_event_id UUID,
    triggered_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    resolved_at TIMESTAMPTZ,
    resolution_type automation_escalation_resolution, -- AUTO_ADVANCE, MANUAL_RESOLVE, DISMISSED
    notes TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- automation_job_executions: Idempotency guard
CREATE TABLE automation_job_executions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    job_key VARCHAR(512) NOT NULL,
    job_type automation_job_type NOT NULL,            -- REMINDER, ESCALATION, NOTIFICATION, TASK_ACTION
    attempt INT NOT NULL DEFAULT 0,
    status automation_execution_status NOT NULL DEFAULT 'RETRYING',
    started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    completed_at TIMESTAMPTZ,
    error_message TEXT,
    error_type VARCHAR,
    metadata JSONB NOT NULL DEFAULT '{}',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_job_key_attempt UNIQUE (job_key, attempt)
);
CREATE INDEX idx_job_executions_key ON automation_job_executions(job_key, attempt DESC);

-- automation_dead_letters: Failed jobs for manual review
CREATE TABLE automation_dead_letters (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    job_key VARCHAR(512) NOT NULL,
    job_type automation_job_type NOT NULL,
    max_attempts INT NOT NULL,
    last_error TEXT NOT NULL,
    last_error_type VARCHAR,
    last_attempt_at TIMESTAMPTZ NOT NULL,
    status automation_dlq_status NOT NULL DEFAULT 'PENDING_REVIEW',
    resolved_by UUID REFERENCES users(id),
    resolution_notes TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- automation_schedules: Cron-like scheduled jobs
CREATE TABLE automation_schedules (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    schedule_key VARCHAR(128) UNIQUE NOT NULL,
    schedule_type automation_schedule_type NOT NULL,  -- CRON, INTERVAL, ONCE
    cron_expression VARCHAR(64),
    interval_seconds INT,
    next_run_at TIMESTAMPTZ NOT NULL,
    last_run_at TIMESTAMPTZ,
    is_active BOOLEAN NOT NULL DEFAULT true,
    handler VARCHAR(256) NOT NULL,                    -- Fully qualified handler name
    metadata JSONB NOT NULL DEFAULT '{}',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
```

---

## 6. API Contract

### 6.1 `GET /api/v1/tasks`

```json
// Response 200
{
  "tasks": [
    {
      "id": "uuid",
      "task_type": "REVIEW",
      "status": "PENDING",
      "priority": "NORMAL",
      "title": "Review deal #123 documents",
      "deal_id": "uuid",
      "due_date": "2026-08-03T12:00:00+00:00",
      "assigned_to": null,
      "assigned_role": "ROLE_MANAGER"
    }
  ],
  "total": 42,
  "page": 1
}
```

### 6.2 `POST /api/v1/tasks/{task_id}/claim`

```json
// Response 200
{
  "task_id": "uuid",
  "status": "IN_PROGRESS",
  "assigned_to": "user-uuid",
  "claimed_at": "2026-07-31T14:00:00+00:00"
}

// Response 409 — already claimed
{
  "error": "already_claimed",
  "message": "Task is already IN_PROGRESS by another user"
}
```

### 6.3 `POST /api/v1/tasks/{task_id}/complete`

```json
// Request
{
  "notes": "All documents verified, ready for advance"
}

// Response 200
{
  "task_id": "uuid",
  "status": "COMPLETED",
  "completed_at": "2026-07-31T15:00:00+00:00"
}
```

### 6.4 `GET /api/v1/dead-letters`

```json
// Response 200
{
  "dead_letters": [
    {
      "id": "uuid",
      "job_key": "reminder:sla_warning:deal-123:DOCUMENT_COLLECTION:evt-456",
      "job_type": "REMINDER",
      "last_error": "SMTP connection timeout",
      "last_attempt_at": "2026-07-31T12:00:00+00:00",
      "status": "PENDING_REVIEW"
    }
  ],
  "total": 3
}
```

### 6.5 `POST /api/v1/dead-letters/{dl_id}/resolve`

```json
// Request
{
  "action": "RETRY",
  "notes": "SMTP server recovered"
}
```

---

## 7. Последствия

### 7.1 Positive

✅ **Реактивные workflow** — система реагирует на domain events автоматически (reminders, escalations, task creation), а не требует ручного вмешательства

✅ **Idempotent jobs** — двухуровневая стратегия (job_key + execution table) гарантирует exactly-once execution даже при at-least-once доставке

✅ **Observability** — три слоя (structured logs, dead letters, metrics) для полной видимости automation pipeline

✅ **Чёткие границы** — Automation владеет только своим состоянием (tasks, reminders, escalations). Не нарушает I1–I12 из Architecture Freeze v2

✅ **Separation of concerns** — Workflow определяет ЧТО (stages, checkpoints), Automation определяет КТО и КОГДА (assignment, scheduling, reminders)

✅ **Scheduled + реактивное** — AutomationScheduler для периодических проверок + AutomationConsumer для немедленной реакции на события

### 7.2 Negative

❌ **Новый bounded context** — добавляет 7-й контекст в систему, увеличивает когнитивную сложность

❌ **Scheduled process** — AutomationScheduler добавляет внешнюю зависимость (systemd timer/cron), требует мониторинга (heartbeat)

❌ **Дополнительные таблицы** — 6 новых таблиц, индексов. Увеличивает footprint БД

❌ **Latency на реакцию** — AutomationScheduler работает с 60-секундным интервалом. Мгновенные реакции — только через AutomationConsumer (event-driven). Не всё мгновенно.

❌ **Cross-context coordination** — automation_job_executions ссылается на event_outbox.id — кросс-контекстная ссылка. Но read-only.

### 7.3 Совместимость

| Слой | Статус | Примечание |
|:-----|:-------|:-----------|
| **Deal Management** | ✅ Совместимо | Automation — consumer, не writer. Инвариант I1 (sole writer deal.status) соблюдён |
| **Business Workflows** | ✅ Совместимо | Automation читает checkpoint.completed, sla.* события — не пишет в checkpoints/SLA |
| **Event Backbone** | ✅ Совместимо | Новые events (task.*, reminder.*, escalation.*) добавляются через Transactional Outbox. Consumer'ы регистрируются стандартно |
| **API** | ✅ Совместимо | Новые endpoints аддитивны, не ломают существующие |
| **Database** | ✅ Совместимо | Новые таблицы в отдельной namespace? Или в public? Рекомендация: schema `automation` |

### 7.4 Влияние на Bounded Contexts

| Bounded Context | Влияние |
|:----------------|:--------|
| **Deal Management** | Без изменений. Automation — только consumer deal.status_changed |
| **Business Workflows** | Без изменений. Automation потребляет checkpoint.completed, sla.* |
| **Document Intake** | Без изменений. Automation может потреблять document.ready для создания review tasks |
| **Accounting** | Без изменений |
| **Knowledge Runtime** | Без изменений |
| **Organization Domain** | Без изменений |

---

## 8. Связь с другими ADR

| ADR | Отношение |
|:----|:----------|
| ADR-042 | Deal Lifecycle State Machine — Automation потребляет deal.status_changed события |
| ADR-020 | Deal Lifecycle Validation Contract — Automation получает checklist progress через checkpoint.completed |
| ADR-030 | Append-only Event Log — Automation использует события для trigger'ов, не full event sourcing |
| ADR-001 | Business Events append-only — все automation events через Transactional Outbox |
| Architecture Freeze v2 | Добавляет 7-й bounded context. Инварианты I1–I12 не нарушены |

---

## 9. Статус

**Draft** — предложен 2026-07-31. Ожидает acceptance review.

---

## Appendix A: Automation Consumer Registration

```python
# backend/infrastructure/consumers/automation_consumer.py
class AutomationConsumer:
    """
    Reacts to domain events and creates tasks, reminders, escalations.
    Registered for 6 event types.
    """

    SUPPORTED_EVENTS = [
        "deal.status_changed",
        "checkpoint.completed",
        "sla.warning",
        "sla.breached",
        "compliance.check_failed",
        "document.ready",
    ]

    async def consume(self, event: IntegrationEvent) -> ConsumerResult:
        handlers = {
            "deal.status_changed": self._on_deal_status_changed,
            "checkpoint.completed": self._on_checkpoint_completed,
            "sla.warning": self._on_sla_warning,
            "sla.breached": self._on_sla_breached,
            "compliance.check_failed": self._on_compliance_check_failed,
            "document.ready": self._on_document_ready,
        }
        handler = handlers.get(event.event_type)
        return await handler(event) if handler else ConsumerResult.IGNORED
```

## Appendix B: Основание

| Документ | Роль |
|----------|------|
| `docs/architecture/architecture-freeze-v2.md` | Исходная карта bounded contexts (6), инварианты I1–I12 |
| `docs/adr/ADR-042-deal-lifecycle-state-machine.md` | Канонический lifecycle состояний сделки |
| `docs/adr/ADR-020-deal-lifecycle.md` | Checkpoint gating, transition ownership, event emission |
| `docs/adr/ADR-030-append-only-vs-event-sourcing.md` | Append-only модель событий — основа Event Backbone |
| `docs/epics/epic3/stream-03-business-events/proposal.md` | Transactional Outbox, Consumer Contract |
| `backend/services/sla_service.py` | Существующий SLA tracking (B4) |
| `backend/services/checkpoint_service.py` | Существующий checkpoint management (B4) |
| `backend/services/deal_lifecycle_service.py` | Sole writer deal.status (B1) |
