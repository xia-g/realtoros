---
title: "B5 Business Automation — Design Proposal (B5.1, audit-informed revision)"
status: Draft
date: 2026-08-05
author: RealtorOS Architecture
context: Program B — B5 Business Automation, Phase B5.1 (proposal, no code)
based_on:
  - Architecture Freeze v4 (Program D Complete → Baseline for Program B5)
  - ADR-043 (Automation Bounded Context, Draft, revised 2026-08-05)
  - current-state-audit.md (B5.0, этот же каталог)
  - ADR-005 (org scope), ADR-030 (append-only events), ADR-042 (deal lifecycle), ADR-051/052 (entity resolution)
  - b5-discovery.md (2026-07-31), B5 Phase 1-срез (commit 375e139 + follow-ups)
supersedes: proposal.md от 2026-07-31 (полная переработка по результатам аудита B5.0)
---

# B5 Business Automation — Design Proposal (rev. 2026-08-05)

> **Статус этого документа:** B5.1 Proposal — ревизия исходного proposal (2026-07-31) по результатам аудита текущего состояния (B5.0). Код НЕ пишется до B5.3 (freeze) и B5.4 (plan).
> **Ключевое изменение относительно 2026-07-31:** proposal больше НЕ описывает «чистый greenfield». Он описывает **эволюцию реализованного среза** (3 consumer'а → notifications, APScheduler, event emission) в полновесный Automation bounded context.

---

## 1. Текущее состояние (кратко, по B5.0)

| Что | Состояние |
|-----|-----------|
| Consumers: `SLABreachConsumer`, `ComplianceCheckConsumer`, `CheckpointReminderConsumer` | ✅ реализованы, registered в main.py, пишут `notifications` |
| Идемпотентность | ✅ per-event dedup (`consumer_processed_events`) — at-least-once защита |
| APScheduler | ✅ ядро реализовано, `start_scheduler()` в lifespan; ❌ cron-хендлеры зарегистрированы, но не запланированы (G4/G5) |
| SLA/checkpoint/compliance события → outbox | ✅ реализовано (sla.breached, sla.warning, checkpoint.completed, compliance.*) |
| `automation_*` таблицы (6 шт. по ADR-043) | ❌ 0 таблиц |
| TaskOrchestrator / Assignment / ReminderService / EscalationService / NotificationService / JobIdempotency | ❌ не существуют |
| Events `task.*`, `reminder.*`, `escalation.*` | ❌ не существуют |
| Орг-маршрутизация получателей | ❌ hardcoded system user, org только в payload JSONB (G2/G3) |

Полный аудит: `current-state-audit.md`.

---

## 2. Boundary: Automation Bounded Context

### 2.1 Границы

**Automation — 7-й bounded context** (подтверждает ADR-043 Draft). Он:

- **Владеет:** задачами (`automation_tasks`), расписаниями напоминаний (`automation_reminders`), эскалациями (`automation_escalations`), идемпотентными execution-записями (`automation_job_executions`), dead letters (`automation_dead_letters`), расписаниями периодики (`automation_schedules`), доставкой уведомлений (NotificationService поверх `notifications`).
- **Потребляет (read-only):** `deal.status_changed`, `checkpoint.completed`, `sla.warning`, `sla.breached`, `compliance.check_failed`, `document.ready`, `entity.resolved` — через Event Backbone (Transactional Outbox).
- **НИКОГДА не пишет:** `deal.status`, `deal.lifecycle_stage` (I1/I2), `deal_slas`, `deal_checkpoints`, `playbook_definitions`, `compliance.organization_profiles` (Known Baseline Issue).
- **Эмитит:** `task.created`, `task.assigned`, `task.completed`, `task.failed`, `task.cancelled`, `reminder.sent`, `reminder.acknowledged`, `escalation.triggered`, `escalation.resolved` — **все через outbox** (ADR-001/ADR-030).

### 2.2 Что Automation НЕ делает (scope guard)

| ❌ НЕ входит | Обоснование |
|--------------|-------------|
| Workflow-логика (playbooks, checkpoints, stage-переходы) | Владелец — Workflow Engine (B3): PlaybookService/CheckpointService/DealLifecycleService. **НЕ дублировать.** Automation реагирует на `checkpoint.completed`, не вычисляет прогресс сам |
| SLA tracking (create/progress/breach-детекция) | Владелец — SLAService (B3/B4). Automation — consumer `sla.*` + оператор backup-детекции |
| Compliance-правила | Владелец — ComplianceService/Compliance Gate (B3 Phase 4). Automation создаёт COMPLIANCE_REVIEW задачи по `compliance.check_failed` |
| CRM-задачи (`tasks`, sprint7a/8) | Легаси-модель, другая семантика (free-form status, нет trigger_event_id/org). **Не смешивать** (G6) |
| DCR/контекстное разрешение документов | Владелец — DealContextResolution (epic3). Automation может создать CONTEXT_REVIEW задачу по `document.ready` при AMBIGUOUS |
| AI-назначение задач, ML-приоритизация | v1 — rule-based assignment (роль → least-loaded → round-robin → escalation chain) |
| Реалтайм-каналы (WebSocket/SSE, push) | v1 — email/уведомления в БД; каналы — pluggable адаптеры NotificationService |
| Temporal/Camunda-класс оркестратор | Overengineering: APScheduler + event-driven достаточно для v1 (ADR-043 §2.6) |

### 2.3 Сервисы (целевая структура, `backend/services/automation/`)

| Сервис | Владеет (WRITE) | Ключевые обязанности |
|--------|-----------------|----------------------|
| **TaskOrchestrator** | `automation_tasks` | create (по trigger events), assign, expire, complete, cancel; state machine PENDING → IN_PROGRESS → COMPLETED/FAILED/EXPIRED/CANCELLED |
| **AssignmentService** | `automation_tasks.assigned_to/assigned_role` | правило: роль из playbook/trigger → least-loaded → round-robin → escalation level; возврат `user_id` или `None` (ролевой пул) |
| **ReminderService** | `automation_reminders` | schedule (send_at = SLA due − offset), send через NotificationService, acknowledge, cancel |
| **EscalationService** | `automation_escalations` | цепочка (agent → manager → admin), trigger по `sla.breached`/expiry, resolve, dismiss |
| **NotificationService** | каналы доставки; пишет/читает `notifications` | единый интерфейс `send(channel, recipient, content)`; adapters (email, in-app, webhook); НЕ рендерит шаблоны |
| **JobIdempotencyService** | `automation_job_executions`, `automation_dead_letters` | job_key dedup, attempt counter, max_retries, DLQ-маршрутизация |
| **AutomationScheduler** | `automation_schedules` (next_run_at, heartbeat) | периодические проверки: due reminders, task expiry, backup SLA breach, DLQ retry |
| **AutomationConsumer** | (dispatch) | 6+ inbound events → маршрутизация в сервисы |

---

## 3. SLA model и clocks (timezone semantics)

- **Владелец SLA-модели — SLAService** (без изменений). Automation потребляет `sla.warning`/`sla.breached` и выполняет **backup**-детекцию (не основную).
- **Clocks:** START = `deal.status_changed` (вход в стадию) → `SLAService.create_sla()`; STOP = продвижение мимо стадии → `mark_completed()`; PAUSE/RESUME = `POST /slas/{id}/pause|resume` (владелец — SLAService). Automation clocks **не управляет**.
- **Timezone semantics (решение B5.1):** все automation-вычисления (`due_date`, `send_at`, `next_run_at`, expiry) — **UTC** (TIMESTAMPTZ, сравнение с `datetime.now(timezone.utc)`), как уже делает `check_and_emit`. Орг-local tz (например, «конец рабочего дня в tz региона») — **v2-возможность**, явно вне B5. Причина: единый clock без конфигурации tz per org; риск ложных breach-окон на границе суток фиксируется в Known Issues, а не лечится частичной tz-логикой.
- **Breach-window granularity:** backup-детекция 15 мин (cron) + реактивная (`check_and_emit`) — окно до 15 мин задним числом компенсируется `due_date` сравнением, не «протухает».

---

## 4. Scheduled job architecture

### 4.1 Решение (эволюция, а не замена)

1. **Остаётся:** `backend/core/scheduler.py` (APScheduler AsyncIOScheduler, in-process) как движок. Он уже в проде (SystemJob API).
2. **Фиксится немедленно (B5.4):** `sla-overdue-checker` и AI-pipeline-хендлеры получают **реальные триггеры** через `schedule_job(..., trigger="interval"/"cron")` при старте lifespan — восстанавливаемые из `automation_schedules`/`system_jobs`.
3. **Persistent jobstore (B5.4/B5.5):** APScheduler `SQLAlchemyJobStore` на `automation_schedules` (или восстановление расписаний из БД при старте — дешевле и достаточно). Рестарт процесса ≠ потеря расписаний (G5).
4. **Leader election (B5.5+, deferred если прод остаётся одно-инстансным):** сейчас прод — один uvicorn-процесс → дублей нет. При горизонтальном масштабировании: **advisory lock на `automation_schedules.schedule_key`** (pg_try_advisory_lock) + heartbeat (`updated_at` каждые 30 с) — дешевле отдельного leader-election сервиса. Альтернатива (не выбрана): отдельный scheduler-процесс/systemd timer — отложена, т.к. в-process уже работает и SystemJob API завязан на него.

### 4.2 Tick-цикл AutomationScheduler

```
tick() (каждые 60 с, единственный владелец — лидер):
  1. _process_due_reminders()   — automation_reminders.send_at <= now(), status=PENDING → send
  2. _expire_tasks()            — automation_tasks.due_date < now(), status=PENDING → EXPIRED (+ escalate)
  3. _detect_sla_breaches()     — backup: deal_slas due < now(), не completed → check_and_emit (не дублирует SLAService)
  4. _retry_dead_letters()      — attempt < max_retries → retry с backoff
```

**Идемпотентность tick:** каждый tick обрабатывает только PENDING-записи; переход статуса в той же транзакции, что и действие → повторная обработка невозможна. Дополнительно — advisory lock на весь tick.

---

## 5. Notification triggers (inbound)

| Inbound Event | Действие Automation | Task | Reminder | Escalation | Приоритет |
|:--------------|:--------------------|:----:|:--------:|:----------:|:---------:|
| `deal.status_changed` (entry в стадию) | stage-entry REVIEW задача + schedule SLA-warning reminder | ✅ | ✅ | ❌ | NORMAL |
| `checkpoint.completed` | если все required закрыты → ADVANCE_READY задача | ✅ | ❌ | ❌ | NORMAL |
| `sla.warning` | напоминание о приближении due (за 24 ч / на 75%) | ❌ | ✅ | ❌ | NORMAL |
| `sla.breached` | эскалация: expire исходной задачи → escalation level 1 → ESCALATION задача (HIGH) | ✅ | ✅ | ✅ | HIGH |
| `compliance.check_failed` | COMPLIANCE_REVIEW задача (reasons из payload) | ✅ | ❌ | ❌ | HIGH |
| `document.ready` (DCR=AMBIGUOUS) | CONTEXT_REVIEW задача | ✅ | ❌ | ❌ | NORMAL |
| `entity.resolved` (review_needed) | REVIEW задача при неоднозначном слиянии (ADR-051) | ✅ | ❌ | ❌ | MEDIUM |

> **Принцип:** таблица триггеров — единственное место маппинга событий на действия. Никакой workflow-логики внутри handler'ов (см. §2.2).

---

## 6. Persistence model (`automation_*`, schema `automation`)

**Решение:** новые таблицы в **отдельной schema `automation`** (не public), как `compliance`/`accounting`. Миграция: Alembic, `op.execute(sa.text("CREATE SCHEMA IF NOT EXISTS automation"))`.

| Таблица | Ключевые колонки | Владелец WRITE |
|---------|------------------|----------------|
| `automation_tasks` | task_type, status (PENDING/IN_PROGRESS/COMPLETED/FAILED/EXPIRED/CANCELLED), priority, assigned_to, assigned_role, deal_id, **organization_id NOT NULL**, trigger_event_id, trigger_event_type, due_date, completed_at/by, title, description, metadata JSONB | TaskOrchestrator + AssignmentService + TaskService(claim/complete/cancel) |
| `automation_reminders` | reminder_type, deal_id, task_id, send_at, sent_at, status, channel, recipient_user_id, recipient_role, title, body, metadata | ReminderService |
| `automation_escalations` | deal_id, sla_id, escalation_level, escalated_to_role, escalated_to_user_id, triggered_by_event_id, triggered_at, resolved_at, resolution_type, notes | EscalationService |
| `automation_job_executions` | job_key, job_type, attempt, status, started_at, completed_at, error_message/type, metadata; **UNIQUE(job_key, attempt)** | JobIdempotencyService |
| `automation_dead_letters` | job_key, job_type, max_attempts, last_error/type, last_attempt_at, status (PENDING_REVIEW/RESOLVED/IGNORED), resolved_by, resolution_notes | JobIdempotencyService |
| `automation_schedules` | schedule_key UNIQUE, schedule_type (CRON/INTERVAL/ONCE), cron_expression, interval_seconds, next_run_at, last_run_at, is_active, handler, metadata | AutomationScheduler |

**Отступления от ADR-043 Draft (фиксируются в ADR-043 revision):**
1. `organization_id NOT NULL` в `automation_tasks` (в Draft — nullable).
2. enum-типы: вместо PG-enums — `VARCHAR + CHECK` (консистентно с существующим кодом, дешевле миграции enum-значений). (Оставить как Draft-вариант на B5.4 — решение по enum-стратегии принимается на impl-фазе, не в ADR.)
3. FK на `users`/`deals` — как в Draft; `trigger_event_id` — без hard FK на `event_outbox` (кросс-контекстная ссылка хранится как UUID, FK не ставим — ADR-043 §7.2 это уже допускал как read-only).

**Миграционный план (учитывает отсутствие automation_* persistence):**

| Шаг | Действие | Риск/Замечание |
|-----|----------|----------------|
| M0 | B5.3 freeze: зафиксировать контракты (этот proposal + ADR-043 revision) | — |
| M1 | Создать schema `automation` + 6 таблиц (Alembic 049+) | Чистое создание — существующий код не трогаем |
| M2 | Добавить `automation_tasks`/`automation_reminders`/`automation_escalations` модели + репозитории | Аналог compliance-пакета (domain/application/infrastructure) |
| M3 | **Coexistence-период:** существующие 3 consumer'а продолжают писать `notifications` (обратная совместимость) И начинают создавать `automation_tasks` (новые write paths — аддитивные) | Никакого backfill: старых задач нет, т.к. таблиц не было. Дублирования нет — consumer'ы до B5.4 не создавали задач |
| M4 | JobIdempotencyService + переключение consumer-действий на `execute_job()` | Действия оборачиваются в job_key: `{consumer}:{event_type}:{event_id}` — сохраняет per-event dedup, добавляет retry/DLQ |
| M5 | `sla-overdue-checker` + AI-хендлеры получают реальные триггеры; `automation_schedules` заполняется | Исправляет G4 |
| M6 | API слой (tasks/reminders/escalations/dead-letters) + org-scope | По B4-контракту (pagination, AppError, no raw SQL в routes) |
| M7 | NotificationService-обёртка над существующей `notifications` моделью + каналы | Аддитивно; существующие писатели notifications вне B5 не трогаем |

---

## 7. Domain events (automation.* contracts)

Все — через outbox (`EventAdapter.to_integration()` → raw SQL INSERT, паттерн `SLAService._emit_sla_event`), регистрируются в `EVENT_TYPES` + `register_consumer`.

| Событие | Payload (ключевое) | Producer |
|---------|--------------------|----------|
| `task.created` | task_id, task_type, deal_id, organization_id, assigned_to/role, due_date, trigger_event_id/type | TaskOrchestrator |
| `task.assigned` | task_id, assignee_id, role, reassigned_from | AssignmentService |
| `task.completed` | task_id, completed_by, completed_at, notes | TaskService |
| `task.failed` | task_id, error_type, error_message, attempts | TaskOrchestrator/JobIdempotencyService |
| `task.cancelled` | task_id, cancelled_by, reason | TaskService |
| `reminder.sent` | reminder_id, deal_id, channel, recipient_user_id, sent_at | ReminderService |
| `reminder.acknowledged` | reminder_id, acknowledged_by, at | ReminderService |
| `escalation.triggered` | escalation_id, deal_id, level, escalated_to_role/user, trigger_event_id | EscalationService |
| `escalation.resolved` | escalation_id, resolution_type, resolved_by, notes | EscalationService |

> **Статус:** события НЕ существуют в `backend/core/domain_events.py` → **не заморожены** до B5.3 freeze. Freeze v4 §5 уже помечает их «не заморожены до принятия ADR».

---

## 8. Retry / DLQ / Idempotency

| Механизм | Как |
|----------|-----|
| **Per-event dedup (есть)** | `BaseConsumer` + `consumer_processed_events` — остаётся первым барьером (at-least-once) |
| **Job-level idempotency (новое)** | `automation_job_executions`, UNIQUE(job_key, attempt); перед действием: есть SUCCESS → skip. job_key детерминированный: `{job_type}:{deal_id}:{stage}:{trigger_event_id}` (reminder/escalation), `{consumer}:{event_id}` (notifications) |
| **Retry** | до 3 попыток, экспоненциальный backoff (1 мин → 5 мин → 15 мин), перебор в tick `_retry_dead_letters()` |
| **DLQ** | после max_attempts → `automation_dead_letters` (PENDING_REVIEW), API `POST /dead-letters/{id}/resolve` (RETRY/IGNORE) — ручное вмешательство, НЕ автоматический retry-loop |
| **Гарантия** | двойная доставка события (at-least-once) НЕ создаёт дублей: dedup отсекает повтор на уровне consumer'а, job_key — на уровне действия |

---

## 9. Organization isolation

- **Источник org:** `deals.organization_id` (канонический). `compliance.organization_profiles` — Known Baseline Issue, **НЕ используется** automation-контекстом (G10).
- **`automation_tasks.organization_id NOT NULL`** — каждая задача привязана к орг сделки; events несут `organization_id` в payload.
- **Recipient resolution (закрывает G2):** AssignmentService резолвит получателя внутри орг сделки: роль (из playbook-определения или escalation chain) → пользователи орг → least-loaded. **Запрещено** назначать пользователей другой орг (проверка по `users.organization_id`/участию в сделке).
- **Notification org-колонка (закрывает G3):** аддитивная колонка `organization_id` в `notifications` (nullable для не-org уведомлений) — миграция на B5.4. Существующие payload'ы не трогаем.
- **API org-scope:** все automation endpoints фильтруются по org (ADR-005 контракт, B4-контракт ошибок).

---

## 10. Workflow integration (не дублировать)

- Workflow Engine (B3) остаётся владельцем **playbooks/checkpoints/stage-переходов**. Automation **не вычисляет** прогресс, не проверяет «все ли checkpoints пройдены» — он получает `checkpoint.completed` и создаёт ADVANCE_READY **подсказку** (задачу), а само продвижение остаётся за `DealLifecycleService.transition()` (I1/I2/I7).
- Automation **не читает** playbook_definitions для расчёта SLA — только для `required_roles` при assignment (read-only через PlaybookRepository).
- Все stage-переходы, инициированные человеком через задачу, идут через существующие endpoints (`POST /deals/{id}/advance`) — Automation не имеет собственного пути мутации deal.
- Инвариант I7 (CheckpointService delegation) и I1/I2 (sole writers) — проверяются grep-аудитом на B5.3.

---

## 11. Operational APIs и observability

**API (B4-контракт: pagination `{items,total,limit,offset}`, AppError, org-scope):**

| Endpoint | Назначение |
|----------|-----------|
| `GET /api/v1/tasks` | фильтры: status, assignee, deal, priority, due_date range, org |
| `POST /api/v1/tasks/{id}/claim` | claim (409 already_claimed) |
| `POST /api/v1/tasks/{id}/complete` | complete + notes |
| `POST /api/v1/tasks/{id}/cancel` | cancel + reason |
| `POST /api/v1/tasks/{id}/reassign` | manual reassign (override assignment) |
| `GET /api/v1/reminders`, `POST /api/v1/reminders/{id}/acknowledge` | reminders |
| `GET /api/v1/escalations`, `POST /api/v1/escalations/{id}/resolve` | escalations |
| `GET /api/v1/dead-letters`, `POST /api/v1/dead-letters/{id}/resolve` | DLQ (RETRY/IGNORE) |
| `GET /api/v1/automation/health` | scheduler heartbeat, last_tick_at, counts |

**Observability:**
- structlog: `task_created`, `task_expired`, `job_failed` (с correlation_id, source_event_id).
- Метрики: `automation_jobs_total{job_type,status}`, `automation_job_duration_seconds`, `automation_dead_letter_count`, `automation_tasks_active{priority}`, `automation_scheduler_last_tick`.
- Alerting: DLQ > 10 за 5 мин (critical); task expiration rate > 20% (warning); job failure > 5% (warning); **нет heartbeat > 120 с (critical)** — закрывает G9.

**Manual override / cancel / reassign / recovery:**
- `cancel` — системная отмена (deal moved past stage); `reassign` — ручная смена assignee (аудируется событием `task.assigned` с `reassigned_from`).
- DLQ `resolve` — RETRY (перезапуск с attempt+1) или IGNORE (с notes) — полный audit trail решений.
- Recovery после падения scheduler: восстановление расписаний из `automation_schedules` при старте; PENDING-записи обрабатываются на следующем tick (естественная идемпотентность).

---

## 12. Implementation phases

| Фаза | Содержание | Gate | Выход |
|------|-----------|------|-------|
| **B5.2 (эта ветка)** | Аудит + Proposal + ADR-043 revision | — | docs (audit, proposal, ADR diff) |
| **B5.3 Freeze** | Architecture review: bounded-context boundary, контракты событий, таблицы, ownership, scope guard | Review-вердикт (как stage-gate: `<stream>-conditions.md`) | **ADR-043 → Accepted** (ТОЛЬКО после review, не раньше) |
| **B5.4 Impl plan** | Разбивка на под-фазы (persistence → services → consumer rewire → scheduler → API → observability), оценки, тест-стратегия | Утверждение плана | план в `docs/epics/program-b/b5-business-automation/` |
| **B5.5 Delivery (v1)** | M1–M7 (см. §6): schema, модели, сервисы, consumer rewire на `execute_job()`, scheduler triggers, API, org-scope | Тесты + e2e | Automation v1: задачи/reminders/escalations/DLQ работают |
| **B5.6+** | NotificationService каналы (email/webhook), leader election при масштабировании, org-local tz, AI-приоритизация | — | v2+ |

**Порядок исполнения внутри B5.4/B5.5 (зависимости):**
1. `automation` schema + таблицы (M1) → 2. модели/репозитории (M2) → 3. JobIdempotencyService (M4-под) → 4. TaskOrchestrator+AssignmentService → 5. ReminderService+EscalationService → 6. rewire consumer'ов на `execute_job()` + создание задач (M3, coexistence) → 7. scheduler-триггеры + `automation_schedules` (M5) → 8. API + org-scope (M6) → 9. NotificationService обёртка (M7) → 10. observability.

---

## 13. Architecture risks

| # | Риск | Вероятность | Влияние | Митигация |
|---|------|:-----------:|:-------:|-----------|
| R1 | **Дубли периодики при мульти-реплике** (leader election отложена) | Low (прод одно-инстансный) | High | advisory lock + heartbeat при масштабировании; до этого — документированное ограничение |
| R2 | **Hardcoded recipient останется** (G2) если AssignmentService отложен | High | High | AssignmentService в B5.5 core-скоупе; hardcoded UUID заменяется резолвером; старые notifications не мигрируем |
| R3 | **Смешение `tasks` (легаси) с `automation_tasks`** | Medium | Medium | scope guard §2.2 + grep-аудит на B5.3: `automation_tasks` пишет только TaskOrchestrator |
| R4 | **Event storm** (массовые deal.status_changed) | Medium | High | job_key dedup, batch insert, rate limiting на consumer'е |
| R5 | **Scheduler не запущен / потеря расписаний** (G4/G5) | Medium (текущее состояние!) | Critical | B5.4 фикс триггеров + persistent jobstore + heartbeat alert |
| R6 | **Org-утечка через notifications payload** до добавления колонки org | Medium | Medium | B5.4 аддитивная колонка; API-слой org-scoped с первого дня |
| R7 | **Enum-миграции PG** (если использовать PG enums) | Low | Medium | VARCHAR+CHECK консистентно с существующим кодом |
| R8 | **Нарушение I1/I2/I7** при «удобном» прямом переходе из задачи | Low | Critical | grep-аудит на каждой под-фазе; задача → только `POST /deals/{id}/advance` |

---

## 14. ADR recommendation

- **ADR-043 остаётся Draft** до B5.3 (architecture review). Никакого Accepted на этой ветке.
- **B5.2 revision** (эта ветка) вносит в ADR-043 **точечные правки** по результатам аудита: §1.1 (актуализация состояния — реализован consumer-срез), §2.4 (утверждение UTC-семантики clocks), §2.6 (scheduler: in-process APScheduler + persistent jobstore + leader election через advisory lock вместо systemd timer), §5 (schema `automation` вместо public), §9 (статус: Draft, ожидает B5.3). Полный diff — в ADR-043 (раздел «Ревизия 2026-08-05»).
- **Рекомендация для B5.3:** принять ADR-043 **с изменениями** (по списку §6/§14) — решение-набор остаётся валидным; сущностные изменения: org-обязательность, schema namespace, scheduler-архитектура, VARCHAR+CHECK.
- **Если review отклонит:** proposal и ADR-043 revision откатываются, остаётся consumer-срез + документация аудита (без вреда для прода).

---

## 15. Out of scope (зафиксировано)

- Изменение SLA/Checkpoint/DealLifecycle/Compliance logic (владельцы — B3/B4).
- CRM-задачи (`tasks`), DCR, Knowledge Runtime, Accounting.
- `compliance.organization_profiles` — Known Baseline Issue (G10), НЕ трогать.
- Реалтайм-каналы, AI-assignment, Temporal-класс движок, org-local tz, дашборды (v2+).
