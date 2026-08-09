---
status: Accepted
date: 2026-07-31
revised: 2026-08-08
author: Architect (RealtorOS)
context: Program B — B5 Business Automation
based_on:
  - Architecture Freeze v4 (Program D Complete → Baseline for Program B5)
  - ADR-042 (Deal Lifecycle State Machine)
  - ADR-020 (Deal Lifecycle Validation Contract)
  - ADR-030 (Append-only Event Log vs Full Event Sourcing)
  - B5.0 current-state audit + B5.1 proposal (docs/epics/program-b/b5-business-automation/, 2026-08-05)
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

**Чего нет (на момент 2026-07-31):**

- ❌ Нет Task state machine — кто владеет задачами, их жизненным циклом?
- ❌ Нет ReminderService — кто отправляет напоминания о приближающихся SLA?
- ❌ Нет EscalationService — кто эскалирует просроченные сделки?
- ❌ Нет NotificationService — единый канал доставки уведомлений (email, push, webhook)
- ❌ Нет AutomationScheduler — периодические процессы (SLA breach detection, due reminders)
- ❌ Нет idempotency mechanism для automated jobs
- ❌ Нет observability контура для automation failures

### 1.1a Реализованный срез B5 Phase 1 (2026-07-31…08-05, по аудиту B5.0)

После commit `375e139` (feat(b5): consumers + ADR-043) и follow-up'ов реализовано **частично** (см. `docs/epics/program-b/b5-business-automation/current-state-audit.md`):

- ✅ **3 consumer'а** (production, registered в `main.py`): `SLABreachConsumer` (`sla.breached`), `ComplianceCheckConsumer` (`compliance.check_failed`/`check_passed`), `CheckpointReminderConsumer` (`checkpoint.completed`) — пишут в `notifications` (hardcoded system-user recipient, org только в payload JSONB).
- ✅ **Idempotency per-event**: `BaseConsumer` + `ConsumerStateRepository` (таблица `consumer_processed_events`) — at-least-once dedup. (НЕ job_key/execution-table схема из §2.7 — это ещё не реализовано.)
- ✅ **События в outbox**: `sla.breached`/`sla.warning` (SLAService), `checkpoint.completed` (CheckpointService — исправлен gap «timeline-only»), `compliance.check_passed/failed` (ComplianceService). `EVENT_TYPES` + `register_consumer` в main.py.
- ✅ **APScheduler ядро**: `backend/core/scheduler.py` (AsyncIOScheduler in-process), `start_scheduler()` в lifespan; SystemJob API (`/api/v1/system-jobs`) — единственный реальный планировщик.
- ⚠️ **Cron-хендлеры зарегистрированы, но НЕ запланированы**: `sla-overdue-checker` (main.py:270) и 6 AI-pipeline хендлеров — `register_task()` без `schedule_job()`. Периодика в проде фактически не работает (gap G4/G5 аудита).
- ❌ **`automation_*` таблицы: 0** (6 таблиц ADR-043 не созданы). Сервисы TaskOrchestrator/ReminderService/EscalationService/NotificationService/JobIdempotencyService: 0 файлов. События `task.*`/`reminder.*`/`escalation.*`: отсутствуют в `domain_events.py`.

**Вывод аудита:** реализован «реактивный уведомительный срез» — это НЕ полновесный Automation bounded context. Данная ревизия ADR-043 приводит решение в соответствие с фактом и фиксирует целевое состояние (B5.3 freeze → B5.4 impl).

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
    organization_id: UUID   # NOT NULL — источник: deals.organization_id (НЕ compliance.organization_profiles — Known Baseline Issue)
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

**Timezone semantics (ревизия 2026-08-05, подтверждено B5.1 Proposal §3):** все automation-вычисления (`due_date`, `send_at`, `next_run_at`, expiry) — **UTC** (TIMESTAMPTZ; сравнение с `datetime.now(timezone.utc)`, как уже делает `SLAService.check_and_emit`). Орг-local tz — явно v2-возможность, НЕ входит в B5. Риск ложных breach-окон на границе суток фиксируется в Known Issues, а не лечится частичной tz-логикой (единый clock без per-org tz-конфигурации).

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

**Решение (ревизия 2026-08-05):** Scheduled процессы живут на **in-process APScheduler** (`backend/core/scheduler.py`, AsyncIOScheduler) — уже реализован и работает в проде (SystemJob API). Отдельный процесс/systemd timer — **отклонён** как основная архитектура (дублировал бы уже работающий механизм); остаётся альтернативой только при вынужденном выносе тяжёлых job'ов из uvicorn-процесса.

**Известные gaps (B5.4 обязаны закрыть, аудит B5.0 G4/G5):**
- cron-хендлеры (`sla-overdue-checker`, AI-pipeline) зарегистрированы через `register_task()`, но НЕ привязаны к триггерам `schedule_job()` — периодика фактически не запускается;
- jobstore in-memory: после рестарта процесса расписания теряются;
- leader election отсутствует (при мульти-реплике — дубли).

**Целевая архитектура:**

```python
# backend/core/scheduler.py + backend/services/automation/automation_scheduler.py
class AutomationScheduler:
    """
    Runs periodically (every 60s by default) — единственный лидер.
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

**Persistence (B5.4):** `automation_schedules` (schema `automation`) как источник расписаний; при старте lifespan'а расписания восстанавливаются из БД (`schedule_job` для каждого active `schedule_key`). Опционально — APScheduler SQLAlchemyJobStore на ту же таблицу.

**Leader election (B5.5+, deferred при одно-инстансном проде):** advisory lock на `automation_schedules.schedule_key` (`pg_try_advisory_lock`) + heartbeat `updated_at` каждые 30 с. Отдельный leader-election сервис не требуется для v1.

**Idempotency гарантия:** каждый `tick` обрабатывает только записи со статусом PENDING; переход статуса — в той же транзакции, что и действие. После перехода в другой статус повторная обработка невозможна. Дополнительно — advisory lock на весь tick.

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

**Namespace (ревизия 2026-08-05):** таблицы создаются в **отдельной schema `automation`** (не `public`) — консистентно с `compliance`/`accounting`. Alembic: `op.execute(sa.text("CREATE SCHEMA IF NOT EXISTS automation"))` перед DDL.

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

**Accepted — 2026-08-08 (Gate G8, B5.5 delivery verification).** Draft с 2026-07-31; ревизии B5.2 (2026-08-05, аудит B5.0 + Proposal B5.1), B5.3 (2026-08-05, architecture review «accept-with-changes» + blocking conditions B1–B6), B5.5/S1 (2026-08-05, blocker evidence §12). **Решение R10 выполнено на gate G8**: все blocking conditions B1–B6 закрыты с evidence (см. §13 и `adr043-review.md` parts 1–4), B5.5 delivery верифицирован (e2e полный контур, grep-аудиты I17/I22/I24, full-suite baseline 1204 теста). Полная история принятия — §13.

---

## 10. Ревизия 2026-08-05 (B5.2) — diff summary

Основание: `docs/epics/program-b/b5-business-automation/current-state-audit.md` (B5.0) + `proposal.md` (B5.1). Изменения — **точечные**, решение-набор ADR-043 остаётся валидным; сущностные правки:

| # | Раздел | Было (2026-07-31) | Стало (2026-08-05) | Причина |
|---|--------|-------------------|--------------------|---------|
| D1 | §1.1 | «Чего нет» — всё отсутствует | + §1.1a: реализованный срез (3 consumer'а, notifications, per-event dedup, outbox-эмиссия, APScheduler ядро) | Аудит B5.0: код ушёл вперёд (commit 375e139 + follow-ups) |
| D2 | §2.4 | — (tz не определена) | **UTC-семантика** всех automation clocks; org-local tz → v2 | Единый clock; консистентность с `check_and_emit` |
| D3 | §2.6 | Отдельный процесс (systemd timer/cron) | **In-process APScheduler** (уже в проде) + persistent jobstore (`automation_schedules`) + leader election через advisory lock (B5.5+) | Не дублировать работающий механизм; фикс G4/G5 |
| D4 | §2.2/§5 | org из `compliance.organization_profiles` (комментарий); namespace не определён | `organization_id` ← `deals.organization_id` (NOT NULL); schema **`automation`** | Known Baseline Issue compliance.organization_profiles — НЕ смешивать; консистентность с compliance/accounting |
| D5 | §5 | PG enum-типы в DDL | Вопрос enum-стратегии (PG enums vs VARCHAR+CHECK) **открыт до B5.4** | Консистентность с существующим кодом; решение на impl-фазе |
| D6 | §7.2 | «AutomationScheduler добавляет внешнюю зависимость (systemd timer)» | Риск переформулирован: scheduler in-process; внешняя зависимость снята; добавлены риски дублей при мульти-реплике | Следствие D3 |
| D7 | §9 | Draft, ожидает review | Draft, ревизия 2026-08-05, **ожидает B5.3** | Статус не меняется (см. §9) |

**Неизменные решения (подтверждены аудитом):** 7-й bounded context; Task state machine; Assignment в Automation (не Workflow); двухуровневая идемпотентность (job_key + execution table); dead letter = ручное вмешательство; Automation никогда не пишет `deal.status`/`deal.lifecycle_stage`/`deal_slas`/`deal_checkpoints`; все automation-события через Transactional Outbox.

**Что НЕ трогалось ревизией:** §2.1 границы, §2.2/§2.3 Task/Assignment, §2.5 trigger-таблица, §2.7 idempotency, §3 матрица сервисов, §4 event flow, §6 API контракты, Appendix A/B.

**Дальше:** B5.3 — architecture review (freeze контрактов: события, таблицы, ownership, scope guard) → только после review ADR-043 может стать Accepted.

---

## 11. Ревизия 2026-08-05 (B5.3) — architecture review verdict

Основание: `docs/epics/program-b/b5-business-automation/b5-3-conditions.md` (B5.3 review) + `docs/architecture/b5-automation-freeze.md` (freeze, инварианты I16–I31). Код не писался; миграции не создавались.

**Вердикт review: «accept-with-changes» — решение-набор ADR-043 остаётся валидным, НО статус остаётся Draft из-за blocking conditions B1–B6.**

### 11.1 Diff (B5.3, точечные правки по результатам review)

| # | Раздел | Было (B5.2) | Стало (B5.3) | Причина |
|---|--------|-------------|--------------|---------|
| D8 | §2.2/§5 DDL | нет job_key-колонок на агрегатах; PG enums (D5 открыт); escalation без status | **job_key VARCHAR UNIQUE NOT NULL** на tasks/reminders/escalations; **VARCHAR+CHECK** (D5 закрыт); escalation status CHECK (TRIGGERED/RESOLVED/DISMISSED) | идемпотентность доказуема только с UNIQUE job_key на агрегатах (freeze §4) |
| D9 | §2.2 | `organization_id NOT NULL` (B5.2) | подтверждён; + политика org-less deals: skip + audit-лог (freeze O2); снимок org при создании, не join (I17) | `deals.organization_id` nullable (F3) — join-org-scope недоказуем |
| D10 | §2.4 | «TIMESTAMPTZ-семантика» | канонический SLA deadline = **`deal_slas.due_date` (DATE)**; reminder offset anchor = конец UTC-суток; warning/breach timestamps из событий (freeze T3/I19) | код: `deal_sla.py:17` Date, `sla_service.py:84,147` (F5) |
| D11 | §2.6 | advisory lock на schedule_key + heartbeat | **per-tick transaction-scoped `pg_try_advisory_xact_lock`** на той же connection, что работа tick; явно: leader election ≠ job claiming ≠ execution idempotency (freeze S1/S2/I20) | crash-safe лидерство без failover-окна; lock без claiming+idempotency дубли не предотвращает |
| D12 | §2.5 | `document.ready` → CONTEXT_REVIEW | **убран из v1** (payload не содержит DCR-статус); добавлен **`entity.review_needed`** → REVIEW (ADR-051) | F14: AMBIGUOUS вычисляется DealContextResolutionConsumer'ом, не виден из события |
| D13 | §3 | TaskOrchestrator (assign внутри), JobIdempotencyService, AutomationScheduler, NotificationService | **8 сервисов**: TaskOrchestrator, **AssignmentService** (отделён), ReminderService, EscalationService, **ScheduleService**, **AutomationExecutionService**, **AutomationPolicyService**, **AutomationRecoveryService**; NotificationService — контракт, не сервис (freeze §3) | god-service отклонён (B5); разделение execution vs DLQ vs policies |
| D14 | §6 | `{tasks, total, page}` | **B4-контракт** `{items, total, limit, offset}` + org-scope (ADR-005) на всех endpoints (freeze §14) | freeze v4 §4.2 |
| D15 | §9 | Draft, ожидает B5.3 | Draft + **blocking conditions B1–B6**; Accepted — только после закрытия условий + верификации B5.5 | R10 |

### 11.2 Blocking conditions (ADR-043 → Accepted)

| # | Условие | Закрытие |
|---|---------|----------|
| **B1** | Источник user↔org membership для recipient resolution (AssignmentService) | v1: deal-scoped resolution + role-pool fallback; обязательная модель org-мембершипа (Organization Domain extension / новый ADR) |
| **B2** | Политика org-less deals при `deals.organization_id` nullable | I17/O2 (skip + audit-лог); явный org на агрегатах |
| **B3** | DATE-гранулярность SLA-дедлайнов учтена | T3/I19 (anchor end-of-UTC-day) |
| **B4** | DDL с job_key UNIQUE + VARCHAR+CHECK | freeze §4 (D8) |
| **B5** | Разделение сервисов (нет god-service) | freeze §3 (D13) |
| **B6** | API-контракт приведён к B4 | freeze §14 (D14) |

### 11.3 Неизменные решения (подтверждены B5.3)

7-й bounded context; Task state machine; Assignment в Automation (не Workflow); двухуровневая идемпотентность (job_key + execution table); dead letter = ручное вмешательство; Automation никогда не пишет `deal.status`/`deal.lifecycle_stage`/`deal_slas`/`deal_checkpoints`; все automation-события через Transactional Outbox; UTC-only; schema `automation`; org ← `deals.organization_id` (НЕ `compliance.organization_profiles`).

### 11.4 Что НЕ трогалось ревизией (B5.3)

§2.1 границы (кроме document.ready → entity.review_needed), §2.3 Assignment-принципы, §2.7 idempotency-алгоритм, §4 event flow, §7–§8 последствия/связи, Appendix A/B.

**Дальше:** B5.4 — impl plan (сначала фиксация B1); ADR-043 → Accepted на gate B5.5 (после delivery + верификации).

---

## 12. Ревизия 2026-08-05 (B5.5/S1) — blocker evidence update

Основание: слайс S1 (commits `39864c5`, `a0dabf4`, `feat(b5): S1 repositories and organization isolation`), Gate G0-A closed, трекер `docs/epics/program-b/b5-business-automation/implementation-tracker.md`. **Статус ADR-043 не меняется — остаётся Draft** (решение R10: Accepted только после закрытия ВСЕХ условий B1–B6 + верификации B5.5 delivery на gate G8). Ниже — только evidence-обновления там, где код/DDL/тесты появились; разделы без нового evidence не трогаются.

### 12.1 Diff (B5.5/S1, evidence-only)

| # | Блокер | Было (B5.3) | Стало (S1 evidence) | Условие закрыто? |
|---|--------|-------------|---------------------|:----------------:|
| E1 | **B1** (membership) | нет кода; только архитектурное решение B (ADR-054 draft) | G0-A **CLOSED** (`740335c`, ветка org-membership): ADR-054 + архитектурные доки; порт `OrganizationMembershipReader` (ADR-054 §9.1 сигнатура) и `AssignmentCandidateProvider`/`RolePoolResolver` в `backend/services/automation/ports.py`; репозитории НЕ резолвят membership (никакого inference, G0-B contract) | ⛔ НЕТ — runtime (OM.P0–P3, G0-B) по-прежнему отсутствует; v1 = deal-scoped |
| E2 | **B2** (org-less deals) | freeze I17/O2 | DDL 049 **применён**: `organization_id NOT NULL` на tasks/reminders/escalations; репозитории отклоняют org-less create (`MissingOrganization`) + org-scoped read/update (cross-org → not-found, I28) + тесты (72, `test_automation_repositories.py`) | ⚠️ ЧАСТИЧНО — DB-уровень и repository-уровень закрыты; consumer-level skip+audit (`automation_skip_no_org`) — S9/S10 |
| E3 | **B3** (SLA DATE) | freeze I19/T3 | `SlaDeadline` value object (exclusive next-day UTC boundary) + spec-тесты (plan §10.2 набор) — `backend/services/automation/sla/deadline.py` | ⛔ НЕТ — runtime-адаптер (`SlaDeadlineAdapter`, чтение deal_slas) — S6 |
| E4 | **B4** (DDL идемпотентность) | freeze §4 | DDL 049–051 **применены**: job_key UNIQUE на агрегатах (ID5), UNIQUE(job_key, attempt) (ID2), UNIQUE(job_key) на DLQ (ID7), VARCHAR+CHECK (D5); репозитории: lookup-first + `ON CONFLICT DO NOTHING` → `DuplicateCommand` без поломки session; SUCCESS-check (`find_success`, ID3) | ⚠️ ЧАСТИЧНО — DDL + repository-слой закрыты; grep-инвариант I22 (все side-effects через `execute_job`) — S6 |
| E5 | **B5** (god-service) | freeze §3 | 8 service-контрактов (Protocols) в `backend/services/automation/contracts.py` + отдельные repository-порты/адаптеры на агрегат (assignment-поля пишет ТОЛЬКО `update_assignment`, S2-boundary в репозитории) | ⛔ НЕТ — реализации сервисов S2–S8 не написаны |

### 12.2 Неизменное

Статус §9 (Draft), решения §2.1–§2.8, Appendix A/B, а также B6 (API-контракт —
нового evidence нет: mutation API заблокированы до стабилизации identity, план §12 P9) — не трогались.

**Дальше:** закрытие B1 через G0-B (OM.P0–P3, ветка org-membership) — рекомендованный следующий слайс; затем S2 (TaskOrchestrator/AssignmentService); финальное снятие всех условий — на gate G8, затем `status: Accepted` отдельной ревизией.

---

## 13. Ревизия 2026-08-08 (B5.5/G8) — acceptance (blockers closed, ADR Accepted)

Основание: `docs/epics/program-b/b5-business-automation/adr043-review.md` parts 1–4 (commits `27ae4c7`, `bdffde8`, `617eaa1`, part 4 — `f81306e`), `b5-automation-freeze.md`, `org-membership-freeze.md`, `implementation-tracker.md` (§S1–S10, P6, ND1–ND5), ADR-054 (Accepted). **Статус: Draft → Accepted. Gate G8: CLOSED.** Ниже — только evidence-обновления; разделы §1–§12 остаются историей решения.

### 13.1 Final architecture decisions (подтверждены, без изменений)

7-й bounded context; Task state machine (PENDING→IN_PROGRESS→COMPLETED/FAILED; PENDING→EXPIRED/CANCELLED; CAS, I23); Assignment в Automation (S2, НЕ Workflow); двухуровневая идемпотентность (job_key + `UNIQUE(job_key, attempt)`, ID1–ID7); dead letter = ручное вмешательство (R4); Automation никогда не пишет `deal.status`/`deal.lifecycle_stage`/`deal_slas`/`deal_checkpoints` (I24); все automation-события через Transactional Outbox (I10); UTC-only (I18); schema `automation`; org ← `deals.organization_id` (D4, I17/O1); VARCHAR+CHECK (D5); 8 сервисов (D13); B4-API-контракт (D14). **Реализация не отклонила ни одно решение ADR** — единственные отклонения от буквы freeze-текста (не от решения): F-SCH1 (лидерство session-level vs per-tick xact lock wording — безопасность переосмыслена: single-leader + S6 CAS claiming + PG auto-release, split-brain-тест) и F-ES1 (S4 «одна tx» → durable-enqueue + at-least-once, безопасность на job_key/ID5/ID2 + S6). Оба — accepted deviations, зафиксированы в freeze §23.

### 13.2 Blocker closure (B1–B6, полная карта — adr043-review §31)

| # | Блокер | Закрыт | Evidence |
|---|--------|:------:|----------|
| B1 | Источник user↔org membership (I26/O5) | ✅ **RESOLVED** | **ADR-054 Accepted** (2026-08-08, G6-architecture CLOSED) + миграция 054 (`public.organization_members`) + G0-B CLOSED (`OrganizationMembershipReader`/`RolePoolResolver` live) + `AssignmentService` deal_scoped v1 / membership chain (`AUTOMATION_ASSIGNMENT_STRATEGY`, config.py:97); production-wiring (strategy swap) — enablement G6 |
| B2 | Org-less deals (F3) | ✅ **RESOLVED** | I17/O1: `organization_id NOT NULL` на 3 агрегатах (049); репозитории `MissingOrganization`/not-found; skip+audit `automation_skip_no_org` (consumer/scan) |
| B3 | SLA DATE-гранулярность (F5) | ✅ **RESOLVED** | I19: `SlaDeadline` (exclusive next-day UTC boundary) + runtime-адаптер (P6a) + `emit_breach` CAS; R5 implementation CLOSED (30/30 scan-тестов) |
| B4 | DDL идемпотентность (F12) | ✅ **RESOLVED** | 049: job_key UNIQUE ×3 (ID5), VARCHAR+CHECK; 050: UNIQUE(job_key, attempt) (ID2); 051: UNIQUE(job_key) DLQ (ID7); 055/056/057: lifecycle CHECK, claim_token UNIQUE, partial UNIQUE dedup |
| B5 | God-service (F12) | ✅ **RESOLVED** | 8 сервисов (contracts.py Protocols): assignment→S2, executions→S6, DLQ→S8, policies→S7; assignment-поля только `update_assignment` (S2-boundary) |
| B6 | API-контракт (F11) | ✅ **RESOLVED** | freeze §14 B4 `{items,total,limit,offset}`; 0 зарегистрированных endpoints (старый контракт не существует); реализация API — P9 deferral (E8) |

### 13.3 Migration lineage (реализовано, один head)

**048 → 049–052 → 054 → 055 → 056 → 057** (линейно, без ветвления; 053 перенумерован в 054 после merge B5 049–052 — freeze §12). `alembic heads` = `057_notification_delivery` (единственный). Полный downgrade до 048 и re-upgrade до head верифицированы на живом PostgreSQL (2026-08-08): 057→056 guarded (child table), 056→055 guarded (`user_id` NULL-rows check), все 049–052/054/055 — чистый revert. Миграции аддитивные (I31), backfill не требуется (M3/M7). Dev DB приведена к head 057 этим циклом.

### 13.4 Invariant evidence (I16–I31, полная матрица — adr043-review §30)

**13/15 PROVEN, 2/15 PARTIALLY PROVEN, 0 NOT PROVEN.** PARTIALLY PROVEN: **I20** (лидерство — механизм session-level advisory lock, F-SCH1, документированное отклонение wording freeze S1; разделение leader≠claiming≠idempotency PROVEN) и **I28** (API org-scope + B4 pagination — реализация API отложена на P9/E8; repository/service org-scope PROVEN; нарушение невозможно — endpoints не зарегистрированы). Оба — не blocker.

### 13.5 Production readiness separation (A/B/C — НЕ collapse)

- **A. Architecture completeness: COMPLETE** — все решения реализованы, 0 архитектурного drift (parts 1–4), blockers closed, invariants proven.
- **B. Runtime implementation completeness: COMPLETE WITH PROVIDER ADAPTER DEFERRED** — S1–S8 + S5 scheduler + S6 execution/claiming + S8 recovery/DLQ + S7 request writer + ND1–ND5 delivery runtime + P6 SLA scan; единственный gap — production provider adapter (`StubNotificationProvider` non-production, `not_wired` seam).
- **C. Production enablement: PENDING** — 17 runtime-флагов default OFF (config.py:79–104), `AUTOMATION_ASSIGNMENT_STRATEGY=deal_scoped`, `sla_overdue_scan` bootstrapped INACTIVE, delivery-флаги off. Rollout — операторская матрица (p6b §3: 7 hard deps + `full_b5_loop`), вне этого ADR.

### 13.6 Deferred enablement work (post-freeze, класс B — НЕ меняет архитектуру)

Provider production adapter (G6/G7 removal); production flags ON; auth/API (P9/E8: JWT `sub`, endpoints с B4-контрактом + org-scope, `automation.api`); membership strategy swap (`AUTOMATION_ASSIGNMENT_STRATEGY=membership` + composition backstop wiring — G6); least-loaded/availability (v2); metric exposure (F-OBS1: heartbeat → метрики, health endpoint — P9). Все перечисленные — явные enablement-пункты, НЕ архитектурные изменения (проверено adr043-review §34).

### 13.7 Acceptance (A1–A15)

14/15 PASS + 1 PARTIAL (A15 — operational controls: service-level proven, operator-facing API P9), 0 FAIL (adr043-review §33). Тесты: automation+consumers **1040 passed**, organization **164 passed** (1204 суммарно), 0 новых failures; `import main` OK.

### 13.8 Relationship to ADR-054

ADR-054 (Organization Membership, Accepted 2026-08-08) — **обязательная зависимость B1**, закрыта: membership-модель является источником user↔org для recipient resolution (I26/O5 → OM freeze I16–I30); Automation потребляет только порты `OrganizationMembershipReader`/`RolePoolResolver` (I27, re-export identity, 0 прямых SQL); миграция 054 — часть той же линейной цепочки (052→054→055); system-user политика (I28) разделена. ADR-054 НЕ переоткрывается.

### 13.9 Final

Решение ADR-043 вступает в силу с 2026-08-08 (gate G8): контекст Automation — 7-й bounded context в системе; события `task.*`/`reminder.*`/`escalation.*`/`notification.*` — замороженные контракты (freeze §5); `automation_*` таблицы созданы (049–051) и расширены (055); до операционного включения (флаги C-статуса) runtime пассивен — поведение системы не изменяется (all flags OFF).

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
