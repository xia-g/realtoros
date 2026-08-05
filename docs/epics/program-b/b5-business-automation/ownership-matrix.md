---
title: "B5 Automation — Ownership Matrix"
status: Draft
date: 2026-07-31
revised: 2026-08-05
author: RealtorOS Architecture
context: Program B — B5 Business Automation
based_on:
  - Architecture Freeze v4 §3 (Ownership Matrix)
  - ADR-043 (Automation Bounded Context, Draft, revised 2026-08-05)
  - current-state-audit.md (B5.0)
---

# B5 Automation — Ownership Matrix

> **Полная матрица владения для Automation Bounded Context.** Кто владеет состоянием, таблицами, переходами, событиями.

> **⚠️ Ревизия 2026-08-05 (B5.2):** эта матрица описывает **ЦЕЛЕВОЕ** состояние (после B5.4/B5.5). **Фактическое** состояние (B5.0): ни один из перечисленных сервисов не существует; `automation_*` таблиц нет (0/6); реализованы только 3 consumer'а, пишущие в `notifications` (hardcoded recipient), + per-event dedup + APScheduler ядро. Расхождение «факт vs матрица» — в `current-state-audit.md` §5–§6. До B5.3 freeze эта матрица НЕ является обязательной к исполнению.

---

## 1. Automation Service Ownership

| Service | Файл | Владеет (WRITE) | Читает (READ) | Мутирует Deal? | Делегирует |
|---------|------|-----------------|---------------|:---:|------------|
| **TaskOrchestrator** | `backend/services/automation/task_orchestrator.py` | `automation_tasks` (create, assign, expire, mark_completed, mark_failed) | `deals` (R/O), `deal_slas` (R/O), `users` (R/O), `event_outbox` (R/O) | ❌ | `ReminderService` (для schedule_reminder), `EscalationService` (для trigger_escalation), `JobIdempotencyService` (для execute_job) |
| **TaskService** | `backend/services/automation/task_service.py` | `automation_tasks` (claim, complete, cancel) | `automation_tasks`, `users` (R/O) | ❌ | `TaskOrchestrator` (для mark_completed) |
| **ReminderService** | `backend/services/automation/reminder_service.py` | `automation_reminders` (schedule, send, acknowledge, cancel) | `automation_tasks` (R/O), `deal_slas` (R/O), `users` (R/O) | ❌ | `NotificationService` (для send), `JobIdempotencyService` (для execute_job) |
| **EscalationService** | `backend/services/automation/escalation_service.py` | `automation_escalations` (trigger, resolve) | `automation_tasks` (R/O), `deal_slas` (R/O), `users` (R/O) | ❌ | `NotificationService` (для send), `TaskOrchestrator` (для create_task (ESCALATION)), `JobIdempotencyService` (для execute_job) |
| **NotificationService** | `backend/services/automation/notification/notification_service.py` | Каналы доставки: email, push, webhook | `users` (R/O), `automation_tasks` (R/O) | ❌ | Адаптеры каналов (`EmailAdapter`, `PushAdapter`, `WebhookAdapter`) |
| **AutomationScheduler** | `backend/services/automation/automation_scheduler.py` | `automation_schedules` (update next_run_at, heartbeat), `automation_dead_letters` (retry) | `automation_tasks` (R/O), `automation_reminders` (R/O), `deal_slas` (R/O), `automation_job_executions` (R/O) | ❌ | `ReminderService` (для send overdue), `TaskOrchestrator` (для expire), `EscalationService` (для backup breach detection) |
| **JobIdempotencyService** | `backend/services/automation/job_idempotency.py` | `automation_job_executions` (create, update status), `automation_dead_letters` (create on max retries) | `automation_job_executions` (check existing SUCCESS) | ❌ | Только execution tracking — не вызывает другие сервисы |
| **AutomationConsumer** | `backend/infrastructure/consumers/automation_consumer.py` | `event_outbox` (processed marker) | `event_outbox` (read events) | ❌ | `TaskOrchestrator`, `ReminderService`, `EscalationService` (dispatch) |

---

## 2. Database Table Ownership

| Table | Owner Service | Primary Key | Write Granularity | Read Access |
|-------|:-------------:|-------------|-------------------|-------------|
| `automation_tasks` | `TaskOrchestrator` + `TaskService` | `id` (UUID) | Per-task atomic. INSERT by TaskOrchestrator. UPDATE status/assignee by TaskService. | All automation services, API routes |
| `automation_reminders` | `ReminderService` | `id` (UUID) | INSERT on schedule. UPDATE sent_at/status on send. | AutomationScheduler (R/O — find due), API routes |
| `automation_escalations` | `EscalationService` | `id` (UUID) | INSERT on trigger. UPDATE resolved_at on resolve. | API routes (R/O) |
| `automation_job_executions` | `JobIdempotencyService` | `id` (UUID) | INSERT on execution start. UPDATE status on complete/fail. UNIQUE(job_key, attempt). | All automation services (R/O — check idempotency) |
| `automation_dead_letters` | `JobIdempotencyService` | `id` (UUID) | INSERT on max retries exhausted. UPDATE on resolve. | API routes, AutomationScheduler (R/O) |
| `automation_schedules` | `AutomationScheduler` | `id` (UUID) | UPDATE next_run_at, last_run_at. Heartbeat updates. | Monitoring systems (R/O — liveness check) |

---

## 3. State Transition Ownership

### 3.1 `automation_tasks.status` Transitions

```
PENDING ──→ IN_PROGRESS ──→ COMPLETED
  │              │
  │              └──→ FAILED
  │
  ├──→ EXPIRED
  └──→ CANCELLED
```

| Transition | Owner | Trigger | Idempotency Key |
|-----------|:-----:|---------|-----------------|
| `None → PENDING` | `TaskOrchestrator.create_task()` | Domain event (deal.status_changed, sla.breached, compliance.check_failed, document.ready, checkpoint.completed) | `task:{task_type}:{deal_id}:{stage}:{trigger_event_id}` |
| `PENDING → IN_PROGRESS` | `TaskService.claim_task()` | API: `POST /tasks/{id}/claim` | `task:claim:{task_id}:{user_id}` |
| `PENDING → EXPIRED` | `AutomationScheduler._expire_tasks()` | Scheduler tick: due_date < now() + status = PENDING | `task:expire:{task_id}` |
| `PENDING → CANCELLED` | `TaskService.cancel_task()` | Системное: deal advanced past stage | `task:cancel:{task_id}:{reason}` |
| `IN_PROGRESS → COMPLETED` | `TaskService.complete_task()` | API: `POST /tasks/{id}/complete` | `task:complete:{task_id}:{user_id}` |
| `IN_PROGRESS → FAILED` | `JobIdempotencyService` (via execute_job) | Автоматическое действие не удалось (max retries exceeded) | `task:fail:{task_id}:{job_key}` |
| `COMPLETED → *` | **TERMINAL** — no further transitions | — | — |
| `FAILED → *` | **TERMINAL** — no further transitions | — | — |
| `EXPIRED → *` | **TERMINAL** — no further transitions | — | — |
| `CANCELLED → *` | **TERMINAL** — no further transitions | — | — |

### 3.2 `automation_reminders.status` Transitions

```
PENDING ──→ SENT
  │
  └──→ CANCELLED
```

| Transition | Owner | Trigger | Idempotency Key |
|-----------|:-----:|---------|-----------------|
| `None → PENDING` | `ReminderService.schedule_reminder()` | `TaskOrchestrator` (при создании задачи) | `reminder:{reminder_type}:{deal_id}:{stage_key}:{trigger_event_id}` |
| `PENDING → SENT` | `ReminderService.send_reminder()` | `AutomationScheduler._process_due_reminders()` или `sla.warning` event | `reminder:send:{reminder_id}` |
| `PENDING → CANCELLED` | `ReminderService.cancel_reminder()` | Системное: deal advanced before reminder sent | `reminder:cancel:{reminder_id}` |
| `SENT → *` | **TERMINAL** | — | — |
| `CANCELLED → *` | **TERMINAL** | — | — |

### 3.3 `automation_escalations` Transitions

| Transition | Owner | Trigger | Idempotency Key |
|-----------|:-----:|---------|-----------------|
| `None → TRIGGERED` | `EscalationService.trigger_escalation()` | `sla.breached` event | `escalation:{deal_id}:{stage_key}:{level}:{trigger_event_id}` |
| `TRIGGERED → RESOLVED` | `EscalationService.resolve_escalation()` | API или автоматически при advance сделки | `escalation:resolve:{escalation_id}` |
| `TRIGGERED → *` | Ready for next level escalation (new record created) | — | — |
| `RESOLVED → *` | **TERMINAL** | — | — |

---

## 4. Cross-Context Interaction Matrix

Показывает, какие bounded contexts взаимодействуют с Automation и как.

| From Context | To Automation | Mechanism | Direction |
|:-------------|:--------------|-----------|:---------:|
| **Deal Management** | Automation Consumer | `deal.status_changed` event → TaskOrchestrator.create_task() | Inbound event |
| **Business Workflows** | Automation Consumer | `checkpoint.completed`, `sla.warning`, `sla.breached`, `compliance.check_failed` events | Inbound event |
| **Document Intake** | Automation Consumer | `document.ready` event (if DCR AMBIGUOUS) | Inbound event |
| **Accounting** | Automation Consumer | `deal.accounting_ready` event — может триггерить REVIEW task | Inbound event (future) |
| **Organization Domain** | Automation | Read-only: проверка organization_id при создании задач | Read-only reference |
| **Automation** | **Deal Management** | Через события: task.completed может триггерить frontend-действие → `POST /deals/{id}/advance` | Indirect (через пользователя) |
| **Automation** | **Business Workflows** | ❌ Нет прямого взаимодействия. Automation — pure consumer. | None |

**Ключевое правило:** Automation **никогда не пишет** в другие bounded contexts (I1–I12 из Architecture Freeze v2 не нарушены). Automation:
- Читает: `deals`, `deal_slas`, `deal_checkpoints`, `users`, `event_outbox` (R/O)
- Пишет: только свои таблицы (`automation_*`)
- Влияет на систему: косвенно — через domain events и через пользователя (который выполняет task → вызывает API других контекстов)

---

## 5. Invariant Enforcement Matrix

Проверка, что B5 не нарушает инварианты Architecture Freeze v2.

| Invariant | What It Says | B5 Compliance | Verification |
|:---------:|--------------|:-------------:|-------------|
| **I1** | `DealLifecycleService` — sole writer `deal.status` | ✅ Automation никогда не пишет `deal.status` | `grep "deal\.status =" backend/services/automation/` → 0 hits |
| **I2** | `DealLifecycleService` — sole writer `deal.lifecycle_stage` | ✅ Automation никогда не пишет `deal.lifecycle_stage` | `grep "deal\.lifecycle_stage =" backend/services/automation/` → 0 hits |
| **I3** | `public.document_intake` — canonical source | ✅ Automation читает document_id из `document.ready` event, не из таблиц напрямую | — |
| **I4** | Все `event_outbox` события имеют `correlation_id` | ✅ Все automation events имеют `correlation_id` в metadata | Event Contracts §3 — causation chain |
| **I5** | Все `event_outbox` payloads имеют `organization_id` | ✅ Все automation events включают `organization_id` в payload | Event Contracts §2: все outbound payloads имеют `organization_id` |
| **I6** | `PlaybookService` — read-only | ✅ Automation не взаимодействует с PlaybookService | — |
| **I7** | `CheckpointService` — delegates transitions | ✅ Automation только читает `checkpoint.completed`; не пишет checkpoints | — |
| **I8** | `ComplianceService` — gate, never mutates Deal | ✅ Automation только читает `compliance.check_failed`; не вызывает compliance | — |
| **I9** | `SLAService` — tracking, never mutates Deal | ✅ Automation только читает `sla.*` события; не пишет SLA | — |
| **I10** | Transactional Outbox — единственный путь публикации | ✅ Все automation events через `EventAdapter.to_integration()` → INSERT в `event_outbox` | Emit только через стандартный EventAdapter |
| **I11** | Workflow-сервисы delegate to CheckpointService | ✅ Automation не имеет workflow-сервисов; не конкурирует | — |
| **I12** | Correlation chain: document.ready → deal.accounting_ready | ✅ Automation поддерживает causation chain через correlation_id | Event Contracts §3 |

---

## 6. Automation Consumer → Service Dispatch Matrix

Какой сервис вызывается при получении каждого event type.

| Event Type | TaskOrchestrator | ReminderService | EscalationService | NotificationService | JobIdempotencyService |
|:-----------|:----------------:|:--------------:|:-----------------:|:-------------------:|:---------------------:|
| `deal.status_changed` | ✅ `create_task(REVIEW)` | ✅ `schedule_reminder()` | ❌ | ❌ | ✅ `execute_job()` — для каждого action |
| `checkpoint.completed` | ✅ `check_all_completed()` → `create_task(ADVANCE_READY)` if all done | ❌ | ❌ | ❌ | ✅ `execute_job()` |
| `sla.warning` | ❌ | ✅ `send_reminder()` | ❌ | ✅ (через ReminderService) | ✅ `execute_job()` |
| `sla.breached` | ✅ `mark_expired()` + `create_task(ESCALATION)` | ❌ | ✅ `trigger_escalation()` | ✅ (через EscalationService) | ✅ `execute_job()` |
| `compliance.check_failed` | ✅ `create_task(COMPLIANCE_REVIEW)` | ❌ | ❌ | ❌ | ✅ `execute_job()` |
| `document.ready` | ✅ `create_task(CONTEXT_REVIEW)` if DCR=AMBIGUOUS | ❌ | ❌ | ❌ | ✅ `execute_job()` |

---

## 7. AutomationScheduler Tick → Service Dispatch Matrix

Какие проверки выполняет AutomationScheduler при каждом tick (каждые 60s).

| Tick Action | Target Table | Condition | Calls | Idempotency |
|:------------|:------------|-----------|-------|:-----------:|
| `_process_due_reminders()` | `automation_reminders` | `send_at <= now() AND status = PENDING` | `ReminderService.send_reminder()` → `NotificationService.send()` | `job_key = "reminder:send:{reminder_id}"` |
| `_expire_tasks()` | `automation_tasks` | `due_date < now() AND status = PENDING` | `TaskOrchestrator.mark_expired()` → possibly `EscalationService.trigger_escalation()` | `job_key = "task:expire:{task_id}"` |
| `_detect_sla_breaches()` | `deal_slas` (R/O) | `due_date < now() AND status != BREACHED` | `EscalationService.trigger_escalation()` (backup — если SLAService пропустил) | `job_key = "sla:breach:{sla_id}"` |
| `_retry_dead_letters()` | `automation_job_executions` | `status = FAILED AND attempt < MAX_RETRIES` | Re-execute action через `JobIdempotencyService.execute_job()` | `job_key + next_attempt` |
| Heartbeat | `automation_schedules` | `schedule_key = 'automation-scheduler'` | `UPDATE last_run_at = now()` (каждые 30s) | — |

---

## 8. Full 7-Context Ownership Overview

Сводная матрица всех bounded contexts после B5.

| # | Bounded Context | Владеет таблицами | Владеет событиями (EMIT) | Пишет в другие контексты? |
|:--|:----------------|:------------------|:------------------------|:------------------------:|
| 1 | **Document Intake** | `public.document_intake`, `documents` | `document.ready` | ❌ |
| 2 | **Deal Management** | `deals`, `deal_participants`, `deal_timeline_events` | `deal.status_changed`, `deal.accounting_ready` | ❌ |
| 3 | **Organization Domain** | `compliance.organization_profiles` | — | ❌ |
| 4 | **Business Workflows** | `playbook_definitions`, `deal_workflows`, `deal_checkpoints`, `deal_slas` | `checkpoint.completed`, `sla.warning`, `sla.breached`, `compliance.check_passed`, `compliance.check_failed` | ❌ |
| 5 | **Knowledge Runtime** | `graph_nodes`, `knowledge_revisions`, `knowledge.projection_store` | — | ❌ |
| 6 | **Accounting** | `accounting_documents`, `accounting.document_intake` | — | ❌ |
| 7 | **Automation** (NEW) | `automation_tasks`, `automation_reminders`, `automation_escalations`, `automation_job_executions`, `automation_dead_letters`, `automation_schedules` | `task.*`, `reminder.*`, `escalation.*`, `notification.*` | ❌ (strictly read-only on all other contexts) |

---

## 9. Deployment Ownership

| Component | Deployment Unit | Restart Policy | Monitoring |
|-----------|:--------------:|:-------------:|-----------|
| **AutomationConsumer** | FastAPI server (uvicorn) — in-process consumer | Graceful restart (uvicorn --reload в dev, gunicorn в prod) | Consumer metrics: events_processed, errors, latency |
| **AutomationScheduler** | Separate process — systemd timer/service | `Restart=always`, `RestartSec=5` | systemd unit status, heartbeat via `automation_schedules.updated_at` |
| **NotificationService** (email adapter) | FastAPI server (используется consumer'ом и scheduler'ом) | Shared with consumer process | Delivery rate, failure rate, SMTP latency |
| **Database tables** | PostgreSQL schema `automation` | N/A | Table size, index usage, dead tuple count |

---

## Appendix A: API Route Ownership

| Route | Owner Service | Auth Required | Cross-Context Dependencies |
|-------|:--------------|:------------:|---------------------------|
| `GET /api/v1/tasks` | `TaskService` | ✅ User | `users` (R/O — filter by assignee), `deals` (R/O — display deal info) |
| `POST /api/v1/tasks/{id}/claim` | `TaskService` | ✅ User | `users` (R/O — verify claimant) |
| `POST /api/v1/tasks/{id}/complete` | `TaskService` | ✅ User | — |
| `GET /api/v1/dead-letters` | `JobIdempotencyService` | ✅ Admin | — |
| `POST /api/v1/dead-letters/{id}/resolve` | `JobIdempotencyService` | ✅ Admin | — |
| `GET /api/v1/reminders` | `ReminderService` | ✅ User | — |
| `POST /api/v1/reminders/{id}/acknowledge` | `ReminderService` | ✅ User | — |
