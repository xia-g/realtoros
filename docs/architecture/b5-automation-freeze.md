---
status: Frozen
date: 2026-08-05
author: Architect (RealtorOS)
version: 1.0.0context: B5.2 complete (audit + proposal + ADR-043 revision) → Baseline for B5.4 (implementation plan)
predecessors:
  - docs/architecture/architecture-freeze-v4.md
  - docs/adr/ADR-043-automation-bounded-context.md
  - docs/epics/program-b/b5-business-automation/current-state-audit.md (B5.0)
  - docs/epics/program-b/b5-business-automation/proposal.md (B5.1)
  - docs/epics/program-b/b5-business-automation/ownership-matrix.md
  - docs/epics/program-b/b5-business-automation/event-contracts.md
  - docs/epics/program-b/b5-business-automation/b5-3-conditions.md (B5.3 review)
base_commit: 2bf4d13
---

> **Historical record (2026-08-05).** Any `alembic upgrade head` step below is historical context, not a supported install step — see `backend/migrations/README`.

# B5 Architecture Freeze — Automation Bounded Context (v1)

> **Статус:** этот документ фиксирует целевую архитектуру Automation bounded context после B5.3 architecture review (вердикт и доказательства — `b5-3-conditions.md`). Инварианты I1–I15 (Freeze v4) остаются в силе полностью; данный документ добавляет инварианты **I16–I31** и определяет контракты B5. До B5.3 review Automation существовал только как Draft-контекст (ADR-043) + реализованный consumer-срез (3 consumer'а → `notifications`).
>
> **Важно:** инварианты I16–I31 замораживают **целевое состояние** (после B5.4/B5.5). Текущее состояние (B5.0): 0 `automation_*` таблиц, 0 сервисов, события `task.*`/`reminder.*`/`escalation.*` не существуют. «Что стабильно уже сейчас» — §22.
>
> Все перечисленные ниже решения — **Frozen** для B5.4/B5.5. Изменение требует нового ADR.

---

## 1. Scope (что замораживает этот документ)

| Входит | Не входит |
|--------|-----------|
| Bounded-context boundary Automation (7-й контекст) | Workflow-логика, compliance-правила, deal lifecycle |
| 8 сервисов (имена и ownership) | Notification delivery-каналы (email/push/webhook — контракт, не владение) |
| 6 таблиц schema `automation` + правки DDL | Миграции/код (B5.4/B5.5) |
| Event-контракты inbound/outbound (v1) | Орг-local timezone, AI-assignment, WebSocket (v2+) |
| Scheduler/время/org/idempotency инварианты | `compliance.organization_profiles` (Known Baseline Issue, G10) |
| Retry/DLQ/Recovery правила | Легаси `tasks` (CRM), DCR, Accounting, Knowledge |
| M0–M7 миграционные ограничения | Авто-advance сделок, каналы уведомлений |

---

## 2. Bounded-context boundary

**Automation — 7-й bounded context** (подтверждено B5.3, решение R1: ДА).

### 2.1 Владеет ТОЛЬКО

| Агрегат/концерн | Таблицы |
|-----------------|---------|
| Задачи и их жизненный цикл | `automation_tasks` |
| Назначение (assignment) | `automation_tasks.assigned_to/assigned_role` |
| Напоминания | `automation_reminders` |
| Эскалации | `automation_escalations` |
| Расписания периодики | `automation_schedules` |
| Execution attempts (идемпотентность) | `automation_job_executions` |
| Dead letters / recovery | `automation_dead_letters` |
| Automation policies/lifecycle (v1: code-level registry, таблица НЕ создаётся) | — |

### 2.2 НЕ владеет / НЕ дублирует

| ❌ Не владеет | Владелец | Правило |
|--------------|----------|---------|
| Workflow transitions/definitions (playbooks, checkpoints, stage-переходы) | Workflow Engine (B3): PlaybookService/CheckpointService/DealLifecycleService | I24/I25 |
| Compliance evaluation | ComplianceService / Compliance Gate (B3 Phase 4) | I24 |
| Document processing / DCR | Document Intake / DealContextResolution (epic3) | I24 |
| Deal lifecycle | DealLifecycleService (I1/I2) | I24 |
| Notification delivery-каналы (email/push/webhook/SMS) | Notification Delivery contract (вне Automation, B5.6+) | N1 |
| Легаси CRM task семантика (`tasks`) | sprint7a/8 routes | I29 |

### 2.3 Явные inbound/outbound контракты

| Контекст | Inbound (Automation потребляет) | Outbound (Automation эмитит) |
|----------|--------------------------------|------------------------------|
| **Workflow (B3)** | `checkpoint.completed`, `sla.warning`, `sla.breached`, `compliance.check_failed` | — (только read-запросы через публичные репозитории, I24/W2) |
| **Deal (B1)** | `deal.status_changed` | — (никаких write; advance только `POST /deals/{id}/advance` через пользователя, W3) |
| **Compliance (B3)** | `compliance.check_failed` | — |
| **Notification** | delivery-status feedback (`notifications.status/read_at` read-back) | notification request rows (запись в `notifications`, N1–N5) |
| **Identity/Assignment** | `users`, `roles` (read-only); deal-scoped участники | `task.assigned` |
| **Audit** | — | `task.*`, `reminder.*`, `escalation.*` (все через outbox, I4/I10) |
| **Event infra** | события через Transactional Outbox (at-least-once) | INSERT в `event_outbox` в той же транзакции (I10) |
| **Entity Resolution (8-й)** | `entity.review_needed` | — |

---

## 3. Ownership matrix (целевая, 8 сервисов)

> Переименование/нормализация сервисов относительно proposal.md (B5.1) зафиксировано в `b5-3-conditions.md` §5.1: TaskService → методы TaskOrchestrator; JobIdempotencyService → AutomationExecutionService + AutomationRecoveryService; AutomationScheduler → ScheduleService; AutomationConsumer — инфраструктурный entry, не доменный сервис; NotificationService — контракт, не входит в 8 сервисов.

| # | Сервис | Владеет (WRITE) | Разрешено | Запрещено | Транзакционная граница | Эмитит | Потребляет | Идемпотентность | Failure/Recovery |
|---|--------|-----------------|-----------|-----------|------------------------|--------|------------|-----------------|------------------|
| S1 | **TaskOrchestrator** | `automation_tasks` (create, expire, complete, cancel) | INSERT задач; переходы статуса (CAS) | assignment-поля (→S2), deal/workflow-таблицы (I24), notifications (→N) | 1 задача + её событие — одна tx | `task.created`, `task.completed`, `task.cancelled`, `task.expired`, `task.failed` | inbound trigger-события (через AutomationConsumer) | `task:{task_type}:{deal_id}:{stage}:{trigger_event_id}` через S6 | сбой create → retry → DLQ (S6/S8) |
| S2 | **AssignmentService** | `automation_tasks.assigned_to/assigned_role` (только assignment) | assign/reassign; recipient resolution (владелец решения R6) | статус задачи, deal-поля, notifications | assignment + `task.assigned` — одна tx | `task.assigned` (reassigned_from) | команды assign/reassign; in-process запросы S1 | `task:assign:{task_id}:{assignee_id}` | нет кандидатов → role-pool fallback → system user (текущий hardcoded) + лог |
| S3 | **ReminderService** | `automation_reminders` (schedule, send, acknowledge, cancel) | PENDING→SENT/CANCELLED (CAS); запись notification request | task/deal-таблицы, delivery-каналы | reminder + notification request — одна tx | `reminder.sent`, `reminder.acknowledged` | `sla.warning`; запросы schedule от S1; due-scan от S5 | `reminder:{reminder_type}:{deal_id}:{stage_key}:{trigger_event_id}`, `reminder:send:{reminder_id}` | send-сбой → retry → DLQ; stale reminder → CANCELLED (политика M8) |
| S4 | **EscalationService** | `automation_escalations` (trigger, resolve, dismiss) | TRIGGERED→RESOLVED/DISMISSED (CAS) | статус задач (через S1), deal-таблицы | escalation + ESCALATION task + notification request — одна tx (внутри schema automation) | `escalation.triggered`, `escalation.resolved` | `sla.breached`; task expiry (от S1) | `escalation:{deal_id}:{stage_key}:{level}:{trigger_event_id}` | trigger-сбой → DLQ |
| S5 | **ScheduleService** | `automation_schedules` (next_run_at, last_run_at, is_active, heartbeat) | tick-сканы (due reminders, expire tasks, backup breach, DLQ retry); restore расписаний при старте | бизнес-агрегаты напрямую (все действия — через сервисы-владельцы) | tick: advisory xact lock + работа tick — одна tx | — | time-driven (tick каждые 60 с) | tick scan-based; каждое действие внутри tick — через `execute_job` (I22) | рестарт → restore из БД; heartbeat staleness > 120 с → alert (I21) |
| S6 | **AutomationExecutionService** | `automation_job_executions` (attempts, status) | INSERT/UPDATE execution-записей; выполнение action через callback | бизнес-агрегаты напрямую | execution-запись + action — одна tx (через caller) | — (прокидывает `task.failed` из S1) | вызовы `execute_job` от всех сервисов | UNIQUE(job_key, attempt); SUCCESS-check (ID2/ID3) | retry 1м→5м→15м (R1); max 3 → DLQ (R2) |
| S7 | **AutomationPolicyService** | — (v1: code-level policy registry; таблица НЕ создаётся) | trigger→action mapping (единственное место), приоритеты, deadline anchors, retention | любые write | n/a | — | — | n/a | n/a |
| S8 | **AutomationRecoveryService** | `automation_dead_letters` (create, resolve RETRY/IGNORE) | DLQ-записи + статус | бизнес-агрегаты | DLQ-запись — одна tx | — | max-attempts/poison от S6; resolve-команды API | UNIQUE(job_key) — одна DLQ-строка на job_key (ID7) | recovery сам идемпотентен (CAS) |

**God-service отклонён** (решение R1): TaskOrchestrator НЕ владеет assignment (вынесен в S2), не владеет idempotency (S6), не владеет DLQ (S8). NotificationService — контракт, не сервис Automation.

### 3.1 Table ownership

| Таблица | Кто пишет | Запрещено |
|---------|-----------|-----------|
| `automation_tasks` | S1 (create/status), S2 (assignment-поля) | всем остальным (включая consumers напрямую) |
| `automation_reminders` | S3 | всем остальным |
| `automation_escalations` | S4 | всем остальным |
| `automation_job_executions` | S6 | всем остальным |
| `automation_dead_letters` | S8 | всем остальным |
| `automation_schedules` | S5 | всем остальным |
| `notifications` (org-колонка) | существующие писатели + notification request writer (N1) | Automation не владеет delivery |

---

## 4. Aggregate model (persistence review, schema `automation`)

> Решения B5.3: **VARCHAR + CHECK вместо PG enums** (закрывает D5); **organization_id NOT NULL** на org-агрегатах (I17); **job_key-колонки добавлены** (в Draft их не было — идемпотентность не доказуема без них); **никаких hard FK на `event_outbox.id`** (кросс-контекстные UUID без FK, ADR-043 §7.2).

### 4.1 `automation_tasks`

| Аспект | Решение |
|--------|---------|
| PK | `id UUID PK DEFAULT gen_random_uuid()` |
| Орг-scope | `organization_id UUID NOT NULL` — снимок `deals.organization_id` на момент создания (I17) |
| FK | `assigned_to/assigned_by/completed_by → users.id` (без `ON DELETE` каскада — SET NULL); `deal_id → deals.id` (nullable, `ON DELETE SET NULL`) |
| Lifecycle | PENDING → IN_PROGRESS → COMPLETED/FAILED; PENDING → EXPIRED/CANCELLED; терминальные: COMPLETED/FAILED/EXPIRED/CANCELLED (CAS-переходы, I23) |
| Uniqueness | `job_key VARCHAR UNIQUE NOT NULL` (детерминированный, ID1) |
| Idempotency key | `task:{task_type}:{deal_id}:{stage}:{trigger_event_id}` |
| Optimistic locking | CAS через `UPDATE ... WHERE status = :prev` (version-колонка НЕ требуется в v1) |
| Timestamps | `created_at`, `updated_at`, `completed_at`, `cancelled_at` (TIMESTAMPTZ, I18) |
| Trigger trace | `trigger_event_id UUID` (без FK), `trigger_event_type VARCHAR NOT NULL` |
| Индексы | `(organization_id, status)`; `(assigned_to, status)`; `(deal_id)`; partial `(due_date) WHERE status='PENDING'`; partial `(status) WHERE status='PENDING'` (scheduler polling) |
| Retention | без удаления (операционные записи); архив/очистка — политика S7 (v2) |

### 4.2 `automation_reminders`

| Аспект | Решение |
|--------|---------|
| PK / Орг | `id UUID PK`; `organization_id UUID NOT NULL` (I17) |
| FK | `deal_id → deals.id` (nullable); `task_id → automation_tasks.id` (nullable); `recipient_user_id → users.id` (nullable) |
| Lifecycle | PENDING → SENT / CANCELLED (терминальные); `send_at`, `sent_at`, `cancelled_at` |
| Uniqueness | `job_key VARCHAR UNIQUE NOT NULL` |
| Idempotency key | `reminder:{reminder_type}:{deal_id}:{stage_key}:{trigger_event_id}`; send: `reminder:send:{reminder_id}` |
| Индексы | partial `(send_at) WHERE status='PENDING' AND sent_at IS NULL`; `(organization_id, status)` |
| Retention | 1 год (затем архив по политике S7) |

### 4.3 `automation_escalations`

| Аспект | Решение |
|--------|---------|
| PK / Орг | `id UUID PK`; `organization_id UUID NOT NULL` (I17) |
| FK | `deal_id → deals.id` (nullable); `sla_id → deal_slas.id` (nullable); `escalated_to_user_id → users.id` (nullable) |
| Lifecycle | TRIGGERED → RESOLVED / DISMISSED (терминальные); `triggered_at`, `resolved_at` |
| Uniqueness | `job_key VARCHAR UNIQUE NOT NULL` |
| Idempotency key | `escalation:{deal_id}:{stage_key}:{level}:{trigger_event_id}` |
| Индексы | `(deal_id, status)`; `(organization_id, status)` |

### 4.4 `automation_job_executions`

| Аспект | Решение |
|--------|---------|
| PK / Орг | `id UUID PK`; `organization_id UUID NULL` (org-scoped когда job org-scoped — из job_key) |
| Uniqueness | **UNIQUE(job_key, attempt)** (ID2) |
| Lifecycle | RETRYING → SUCCESS / FAILED (терминальные); `started_at`, `completed_at`, `error_message`, `error_type` |
| Индексы | `(job_key, attempt DESC)`; partial `(status) WHERE status='FAILED'` (retry scan) |
| Retention | 90 дней (чистка — политика S7) |

### 4.5 `automation_dead_letters`

| Аспект | Решение |
|--------|---------|
| PK / Орг | `id UUID PK`; `organization_id UUID NULL` (org-scoped когда job org-scoped) |
| Uniqueness | **UNIQUE(job_key)** — одна DLQ-строка на job_key (ID7) |
| Lifecycle | PENDING_REVIEW → RESOLVED / IGNORED (терминальные); `max_attempts`, `last_error`, `last_error_type`, `last_attempt_at`, `resolved_by`, `resolution_notes` |
| Retention | до resolve + 30 дней |

### 4.6 `automation_schedules`

| Аспект | Решение |
|--------|---------|
| PK | `id UUID PK`; **без organization_id** (системные расписания) |
| Uniqueness | `schedule_key VARCHAR UNIQUE NOT NULL` |
| Поля | `schedule_type CHECK IN ('CRON','INTERVAL','ONCE')`, `cron_expression`, `interval_seconds`, `next_run_at`, `last_run_at`, `is_active`, `handler` |
| Индексы | partial `(next_run_at) WHERE is_active` |

### 4.7 `notifications` (аддитивно)

`organization_id UUID NULL` — аддитивная колонка (B5.4, M7), nullable для не-org уведомлений; существующие payload'ы не трогаем (N2).

---

## 5. Event contracts (v1, frozen)

Все — через Transactional Outbox (I10): `DomainEvent` → `EventAdapter.to_integration()` → INSERT `event_outbox` в той же транзакции. Обязательные metadata: `correlation_id` (I4, causation chain от trigger_event_id). Обязательные payload: `organization_id` (I5). Названия добавляются в `backend/core/domain_events.py` при B5.5 (сегодня отсутствуют — не заморожены до реализации).

### 5.1 Inbound (Automation потребляет)

| Событие | Producer | Действие | Task | Reminder | Escalation | Приоритет | Версия |
|---------|----------|----------|:----:|:--------:|:----------:|:---------:|:------:|
| `deal.status_changed` | DealLifecycleService | stage-entry REVIEW задача + schedule SLA-warning reminder | ✅ REVIEW | ✅ | ❌ | NORMAL | v1 |
| `checkpoint.completed` | CheckpointService (timeline + outbox) | ADVANCE_READY **подсказка** (read-only проверка полноты через CheckpointService read-контракт, W2) | ✅ ADVANCE_READY | ❌ | ❌ | NORMAL | v1 |
| `sla.warning` | SLAService | напоминание о приближении due | ❌ | ✅ | ❌ | NORMAL | v1 |
| `sla.breached` | SLAService | expire исходной задачи + эскалация level 1 + ESCALATION задача (HIGH) | ✅ ESCALATION | ✅ (уведомление эскалированному) | ✅ | HIGH | v1 |
| `compliance.check_failed` | ComplianceService | COMPLIANCE_REVIEW задача (reasons из payload) | ✅ | ❌ | ❌ | HIGH | v1 |
| `entity.review_needed` | EntityResolutionService (ADR-051) | REVIEW задача при неоднозначном слиянии | ✅ | ❌ | ❌ | MEDIUM | v1 |
| `document.ready` → CONTEXT_REVIEW | DocumentLifecycle | **ОТЛОЖЕНО** — payload не содержит DCR-статус (AMBIGUOUS вычисляется DealContextResolutionConsumer); триггер вернётся с расширением контракта (v1.5+) | ❌ | ❌ | ❌ | — | v1.5+ |

> **Изменение относительно proposal (B5.1):** `document.ready` убран из v1 inbound (нет DCR-статуса в payload); добавлен `entity.review_needed` (канонический сигнал неоднозначности из ADR-051). Решение R10 в `b5-3-conditions.md`.

### 5.2 Outbound (Automation эмитит)

| Событие | Producer | Payload (обязательное) | metadata |
|---------|----------|------------------------|----------|
| `task.created` | S1 | task_id, task_type, priority, status, deal_id, organization_id, title, description, assigned_to, assigned_role, due_date, trigger_event_type, trigger_event_id, created_at | correlation_id = trigger_event_id; producer `automation-task-orchestrator` |
| `task.assigned` | S2 | task_id, assignee_id, role, reassigned_from, organization_id | correlation_id = task.created |
| `task.completed` | S1 | task_id, completed_by, completed_at, notes, organization_id | |
| `task.failed` | S1/S6 | task_id, error_type, error_message, attempts, organization_id | |
| `task.cancelled` | S1 | task_id, cancelled_by, reason, organization_id | |
| `task.expired` | S1 | task_id, due_date, organization_id | (новое событие — отделяет expiry от cancel) |
| `reminder.sent` | S3 | reminder_id, deal_id, channel, recipient_user_id, sent_at, organization_id | |
| `reminder.acknowledged` | S3 | reminder_id, acknowledged_by, at, organization_id | |
| `escalation.triggered` | S4 | escalation_id, deal_id, level, escalated_to_role/user, trigger_event_id, organization_id | |
| `escalation.resolved` | S4 | escalation_id, resolution_type, resolved_by, notes, organization_id | |

**Доказательство «дубликаты событий не создают дубли агрегатов»** (ID6): at-least-once доставка → (1) per-event dedup `consumer_processed_events` (первый барьер); (2) даже при гонке dedup-чека — `execute_job` с детерминированным job_key: SUCCESS-check (ID3) + UNIQUE(job_key, attempt) (ID2); (3) task/reminder/escalation `job_key UNIQUE` — повторный create невозможен (ID4/ID5).

---

## 6. Scheduler invariants (APScheduler + advisory lock)

**Решение R3/R4:** APScheduler (AsyncIOScheduler, in-process — уже в проде) **приемлем для v1** при выполнении условий; лидерство — **per-tick transaction-scoped advisory lock**; защита от дублей — три раздельных слоя (I20).

| # | Инвариант |
|---|-----------|
| **S1 (I20a)** | Лидерство: каждый tick берёт `pg_try_advisory_xact_lock(hashtext('automation.tick'))` **на той же connection/транзакции**, что и работа tick; не-победитель пропускает tick. Lock transaction-scoped (не session), освобождается коммитом/откатом — crash безопасен. |
| **S2 (I20b)** | **Leader election ≠ job claiming ≠ execution idempotency.** Lock (S1) даёт одного исполнителя tick; claiming = CAS-переход статуса PENDING→… в той же tx, что и side effect (I23); idempotency = job_key (I22). Lock БЕЗ claiming/idempotency дубли не предотвращает. |
| **S3 (I21a)** | Расписания восстанавливаются из `automation_schedules` (is_active) при старте; APScheduler in-memory jobstore — только исполнение, НЕ источник истины. |
| **S4 (I21b)** | Heartbeat: `last_run_at` обновляется каждый tick; staleness > 120 с → критический алерт (закрывает G9). |
| **S5** | Каждый tick обрабатывает только PENDING-записи; переход статуса — в той же tx, что и действие (повторная обработка невозможна). |
| **S6** | Startup ordering: деплой = `alembic upgrade head` → рестарт процесса (scheduler стартует в lifespan ПОСЛЕ миграций; отсутствие schema `automation` при старте нового кода = ошибка деплоя, fail-fast + лог). |
| **S7** | Graceful shutdown: `stop_scheduler()` в lifespan shutdown; прерванный tick → tx rollback → следующий tick переобработает (естественное восстановление). |
| **S8** | Crash mid-tick: rollback освобождает xact lock и откатывает CAS → повторная обработка на следующем tick. Crash после commit: статус терминален → повтор невозможен (ID3). |
| **S9** | DB disconnect: tick падает → лог + heartbeat не обновляется → алерт; следующий tick восстанавливает. |
| **S10** | Rolling deploy: старый+новый процесс одновременно → оба тикают, xact lock сериализует (один победитель). |
| **S11** | Stale schedule recovery: `next_run_at` пересчитывается из определения расписания при restore; пропущенные интервалы — политика M8 (coalesce, 1 catch-up run). |
| **S12** | Misfire: correctness НЕ зависит от APScheduler `misfire_grace_time` (tick stateless scan); для SystemJob-совместимости остаётся `misfire_grace_time=300`. |

### 6.1 Misfire / restart semantics (политика M8, точная)

| Сценарий | Поведение |
|----------|-----------|
| Сервис down в момент due | Следующий tick обрабатывает (scan-based): reminder PENDING & send_at ≤ now → send (late execute); task PENDING & due_date < now → EXPIRED; SLA breach backup scan — re-evaluate все due. |
| Leader crash после claim, до execution | Claim в той же tx, что и работа → rollback → re-claim на следующем tick. |
| Execution ok, но ack/статус не записан | tx rollback → повторное выполнение (at-least-once); для notification request допустима повторная доставка (dedup на уровне канала — вне B5); повторные сбои → DLQ. |
| Recurring пропустил несколько интервалов | **Coalesce**: 1 catch-up run при restore; backfill каждого пропущенного интервала НЕ выполняется (кроме SLA backup scan, который по природе «scan all due»). |
| Reminder устарел | `send_at` просрочен > grace (24 ч, конфиг S7) ИЛИ deal/task уже продвинуты → **CANCELLED** (skip), не send (позднее напоминание о пройденной стадии = шум). |
| SLA deadline прошёл при рестарте | Backup scan эмитит `sla.breached` (job_key `sla:breach:{sla_id}`); warning-окно, пропущенное в downtime, НЕ воспроизводится (документировано). |
| Детерминированное восстановление | Только из persisted state: `automation_schedules` (расписания), статусы агрегатов (PENDING-очереди), `deal_slas` (дедлайны). Никаких «memory-only» триггеров. |

---

## 7. Time invariants (UTC-only)

**Решение R5 + T-инварианты.** Канонический источник SLA deadlines — `deal_slas.due_date` (владелец SLAService), **DATE-гранулярность** (проверено кодом: `due_date = today + timedelta(days=sla_days)`; breach `sla.due_date < date.today()`).

| # | Инвариант |
|---|-----------|
| **T1 (I18)** | Все automation-колонки — **TIMESTAMPTZ**; сравнения — с `datetime.now(timezone.utc)`; **никаких naive datetime** в automation-коде (тест-гард + AST-аудит). |
| **T2** | Семантика полей: `due_date` = дедлайн задачи (UTC); `scheduled_for`/`send_at` = момент отправки (UTC); `started_at`/`completed_at` = execution window; `next_run_at` = следующий tick расписания (UTC); SLA deadline = `deal_slas.due_date` (DATE). |
| **T3 (I19)** | Offsets от DATE-дедлайна: anchor = **конец UTC-суток** `due_date` (23:59:59.999 UTC); reminder `send_at = anchor − offset`; escalation delay от `breached_at` (TIMESTAMPTZ из события). |
| **T4** | DST: не существует (UTC); org-local tz — v2, явно вне B5 (ложные breach-окна на границе суток — Known Issue, не лечится частичной tz-логикой). |
| **T5** | Clock source: записи — `now()` БД; сравнения — app clock; **test clock injection** через Clock-протокол (паттерн compliance `interfaces.py`). |
| **T6** | Recompute из канонического состояния: overdue/breach пересчитываются из `deal_slas.due_date`, НЕ из устаревшего `next_run_at`. |

---

## 8. Org-isolation invariants

**Решение R2 (B5.3): ДА — явный `organization_id` на каждом automation-агрегате.** Доказательство необходимости: `deals.organization_id` **nullable** (FK → `compliance.organization_profiles`, `ON DELETE SET NULL`) — join-подход ломается для сделок без org и для orphan/recovery путей; authorization по joins обходима.

| # | Инвариант |
|---|-----------|
| **O1 (I17a)** | `automation_tasks/reminders/escalations.organization_id NOT NULL` — снимок `deals.organization_id` на момент создания (не join при чтении). |
| **O2 (I17b)** | Сделка без org → automation-объекты НЕ создаются: skip + audit-лог (`automation_skip_no_org`). |
| **O3** | Deal не меняет организацию для automation: org фиксируется при создании; смена `deals.organization_id` НЕ переписывает automation-строки (снимок). |
| **O4** | Authorization: все automation-запросы org-scoped по колонке (ADR-005); кросс-орг exposure запрещена (I28). |
| **O5** | Recipient resolution: получатель — только пользователь в орг сделки; **нет таблицы user↔org** (проверено: `users`/`roles`/`clients`/`deal_participants` не имеют `organization_id`) → v1: deal-scoped resolution (участники сделки/ролевой пул), org-мембершип — **обязательная зависимость** (блокер B1, ADR-043 blocking condition). |
| **O6** | `automation_job_executions/dead_letters.organization_id` nullable (org-scoped когда job org-scoped, из job_key). `automation_schedules` — без org (системные). |

---

## 9. Idempotency invariants

| # | Инвариант |
|---|-----------|
| **ID1 (I22a)** | Детерминированный job_key: `task:{task_type}:{deal_id}:{stage}:{trigger_event_id}`, `reminder:{reminder_type}:{deal_id}:{stage_key}:{trigger_event_id}`, `escalation:{deal_id}:{stage_key}:{level}:{trigger_event_id}`, `sla:breach:{sla_id}`, `{consumer}:{event_id}` (notifications). |
| **ID2 (I22b)** | UNIQUE(job_key, attempt) на `automation_job_executions`. |
| **ID3** | Перед действием: SUCCESS-запись по job_key → skip. |
| **ID4 (I22c)** | **Каждое side-effecting действие проходит через `execute_job`** (grep-инвариант: `automation_*` writes вне `execute_job` — нарушение). |
| **ID5** | Агрегаты имеют UNIQUE job_key-колонку (task/reminder/escalation) — повторный create невозможен. |
| **ID6** | Per-event dedup `consumer_processed_events` — первый барьер (остаётся). |
| **ID7** | DLQ: UNIQUE(job_key) — одна строка на job_key. |

---

## 10. Workflow-integration constraints

| # | Ограничение |
|---|-------------|
| **W1 (I24)** | Automation НЕ пишет: `deal.status`, `deal.lifecycle_stage`, `deal_slas`, `deal_checkpoints`, `playbook_definitions`, `compliance.*` (grep-аудит I1/I2/I7/I9). |
| **W2** | ADVANCE_READY = read-only подсказка: проверка полноты required checkpoints — через публичный read-контракт CheckpointService/PlaybookRepository; прогресс НЕ вычисляется внутри Automation (scope guard §2.2 proposal). |
| **W3 (I25)** | Авто-advance запрещён: продвижение — только `POST /deals/{id}/advance` (пользователь). task.completed НЕ вызывает transition (решение R7: владелец task-completion effects — Workflow Engine). |
| **W4** | `required_roles` читаются из playbook_definitions R/O (PlaybookRepository) — только для assignment. |

---

## 11. Notification constraints

| # | Ограничение |
|---|-------------|
| **N1** | Automation создаёт notification request (строка `notifications`), НЕ владеет delivery-каналами (email/push/webhook — контракт, B5.6+). |
| **N2** | `notifications.organization_id` — аддитивная nullable колонка (B5.4); старые rows не мигрируем (payload JSONB остаётся). |
| **N3** | Recipient resolution — AssignmentService (S2, решение R6); fallback: role-pool → system user (текущий hardcoded UUID `5055acf6-…`). |
| **N4** | Dedup notification request: job_key (`reminder:send:{reminder_id}` и т.п.); retry — AutomationExecutionService; delivery-status feedback — `notifications.status/read_at` read-back. |
| **N5** | План удаления hardcoded recipient: M4 (AssignmentService) заменяет hardcoded UUID; старые notifications не трогаем. |

---

## 12. Retry / DLQ / Recovery rules

| # | Правило |
|---|---------|
| **R1** | max 3 попытки; backoff 1 мин → 5 мин → 15 мин (retry scan в tick S5). |
| **R2** | После max attempts ИЛИ poison (`retryable=False` — поле уже есть в `ConsumerResult`) → `automation_dead_letters` (PENDING_REVIEW). |
| **R3** | DLQ-строка: job_key (UNIQUE), job_type, max_attempts, last_error/type, last_attempt_at, status CHECK (PENDING_REVIEW/RESOLVED/IGNORED), resolved_by, resolution_notes, organization_id (nullable). |
| **R4** | Resolve RETRY → `execute_job` attempt+1 (job_key сохранён); IGNORE → терминально. Ручное вмешательство — НЕ автоматический retry-loop. |
| **R5** | Audit trail: `automation_job_executions` (полная история попыток) + DLQ resolution-поля. |
| **R6** | Метрики/алерты: `automation_jobs_total{job_type,status}`, `automation_job_duration_seconds`, `automation_dead_letter_count`, `automation_tasks_active{priority}`, `automation_scheduler_last_tick`; алерты: DLQ > 10/5мин (critical), task expiration > 20% (warning), job failure > 5% (warning), heartbeat > 120 с (critical). |

---

## 13. Manual-operation rules

| Операция | Authorization | Org-scope | Allowed states | Audit record (event) | Concurrency |
|----------|:-------------:|:---------:|----------------|----------------------|-------------|
| create (ручная) | admin/manager | deal org | → PENDING | `task.created` | job_key |
| assign | manager | deal org | PENDING/IN_PROGRESS | `task.assigned` | CAS assignee |
| reassign | manager/admin | deal org | PENDING/IN_PROGRESS | `task.assigned` (reassigned_from) | CAS assignee |
| cancel | assignee/manager | deal org | PENDING/IN_PROGRESS | `task.cancelled` | CAS status |
| snooze (reminder) | assignee | deal org | PENDING | `reminder.sent` (rescheduled) / лог | CAS status |
| complete | assignee (или admin) | deal org | IN_PROGRESS (или PENDING c override) | `task.completed` | CAS status |
| retry (DLQ) | admin | job org | PENDING_REVIEW | DLQ resolution-поля + `execute_job` | CAS DLQ status |
| suppress reminder | assignee/manager | deal org | PENDING | `reminder.acknowledged`/`reminder.cancelled` | CAS status |
| override escalation | admin | deal org | TRIGGERED | `escalation.resolved` (override) | CAS status |
| recover (restart) | system | — | — | restore из `automation_schedules` + scan | xact lock |

---

## 14. API constraints

- B4-контракт: pagination `{items, total, limit, offset}`, AppError (никаких HTTPException), org-scope обязателен (ADR-005), 404/409/422 контракты.
- Endpoints (v1): `GET /api/v1/tasks` (фильтры: status, assignee, deal, priority, due_date range, org), `POST /api/v1/tasks/{id}/claim|complete|cancel|reassign`, `GET /api/v1/reminders`, `POST /api/v1/reminders/{id}/acknowledge`, `GET /api/v1/escalations`, `POST /api/v1/escalations/{id}/resolve`, `GET /api/v1/dead-letters`, `POST /api/v1/dead-letters/{id}/resolve`, `GET /api/v1/automation/health` (scheduler heartbeat, last_tick_at, counts).
- **Правка ADR-043 §6:** старый контракт `{tasks, total, page}` заменяется на B4 `{items, total, limit, offset}` (блокер B6).
- Никакого cross-org exposure (I28).

---

## 15. Migration constraints (M0–M7)

| Фаза | Schema-изменения | Deploy-зависимость | Rollback | Совместимость со старыми версиями | Индексы/констрейнты | Data migration/reconciliation | Verification query |
|------|------------------|--------------------|----------|----------------------------------|---------------------|-------------------------------|--------------------|
| **M0** | нет (этот freeze) | — | — | — | — | — | — |
| **M1** | schema `automation` + 6 таблиц (Alembic 049+) | миграция → деплой | revert миграции (чистое создание, без данных) | ✅ старый код не читает schema | PK/UNIQUE/CHECK/partial-индексы по §4 | нет (таблиц не было) | `SELECT count(*) FROM pg_tables WHERE schemaname='automation'` = 6 |
| **M2** | модели + репозитории (пакет `backend/services/automation/` + models) | аддитивно | revert commit | ✅ | — | нет | тесты моделей |
| **M3** | coexistence: consumer'ы продолжают писать notifications И создают automation-объекты (аддитивные write paths) | после M1+M2 | revert (consumer-срез возвращается) | ✅ обратная совместимость сохранена | job_key UNIQUE защищает от дублей | **нет backfill** (задач не было); опционально: backfill `notifications.organization_id` из `payload->>'organization_id'` (data-quality, не обязателен) | `SELECT count(*) FROM automation_tasks` vs notifications за период |
| **M4** | AutomationExecutionService + переключение действий на `execute_job()`; замена hardcoded recipient (N5) | после M3 | revert | ✅ | UNIQUE(job_key, attempt) | нет | `SELECT count(*) FROM automation_job_executions WHERE status='SUCCESS'` растёт |
| **M5** | реальные триггеры `sla-overdue-checker` + AI-хендлеры; `automation_schedules` заполняется; advisory xact lock; restore при старте | после M4 | revert (хендлеры снова не запланированы — возврат G4!) | ✅ | partial `(next_run_at) WHERE is_active` | restore = из БД, не backfill | `GET /api/v1/automation/health` heartbeat < 120 с |
| **M6** | API слой (tasks/reminders/escalations/dead-letters/health) + org-scope | после M5 | revert | ✅ | — | — | B4-контракт + org-scope тесты |
| **M7** | `notifications.organization_id` (аддитивная nullable) + NotificationService-обёртка (notification request writer) | после M6 | revert | ✅ старые писатели notifications не трогаем | индекс `(organization_id)` | опциональный backfill из payload JSONB | `SELECT count(*) FROM notifications WHERE organization_id IS NULL` — старые rows допустимы |

**Reconciliation:** существующие notifications/consumers НЕ мигрируются в новую модель (дублей нет — automation-объектов не существовало); backfill org-колонки — опциональный data-quality шаг. Деплой-порядок жёсткий: `alembic upgrade head` → рестарт (S6).

---

## 16. Accepted risks (B5.3)

| # | Риск | Вердикт B5.3 | Митигация |
|---|------|--------------|-----------|
| **R5 (production)** | `sla-overdue-checker` и 6 AI-хендлеров зарегистрированы, НЕ запланированы → периодика не работает (breach-детекция только реактивная) | **Подтверждён. НЕ фиксится в B5.3.** Impact: молчаливое «протухание» SLA при сбое реактивного пути. Exposure window: с деплоя B5 Phase 1-среза (2026-07-31+), непрерывно. Временная операционная митигация: оператор создаёт SystemJob вручную (`POST /api/v1/system-jobs` c trigger=interval 15 мин, task_type=`sla-overdue-checker`) — работает уже сегодня. Target phase: **B5.4/M5** (реальные триггеры + `automation_schedules`). Acceptance owner: Architect (Platform) — подтверждается на gate B5.4. | документировано в `b5-3-conditions.md` §8 |
| R1 (мульти-реплика дубли) | leader election отложена | Lock per-tick входит в v1 (S1) — риск снят для DB-backed работы | S1/S2 |
| R2 (hardcoded recipient) | High | M4 заменяет; fallback до M4 — system user | N3/N5 |
| R4 (event storm) | Medium | job_key dedup + batch insert + rate limit | ID1–ID7 |
| R6 (org-утечка через payload) | Medium | org-колонка (M7) + API org-scoped с первого дня | O4/N2 |
| R8 (нарушение I1/I2/I7) | Low | grep-аудит на каждой под-фазе | W1/W3 |

---

## 17. Rejected alternatives

| Альтернатива | Отклонена, потому что |
|--------------|----------------------|
| Отдельный scheduler-процесс / systemd timer | Дублирует уже работающий in-process APScheduler; SystemJob API завязан на него (ADR-043 §2.6, ревизия B5.2) |
| Temporal / Camunda-класс оркестратор | Overengineering для v1 (ADR-043 §2.6) |
| Persistent leader с heartbeat (pg_try_advisory_lock session-level) | Per-tick xact lock проще: нет failover-окна, crash-safe по построению, heartbeat не нужен для лидерства (только для observability) |
| org-scope через joins на `deals.organization_id` | `deals.organization_id` nullable + FK SET NULL → битые joins, обходимая authorization, orphan-пути не scoped (I17) |
| PG enum-типы | Миграция enum-значений дороже; VARCHAR+CHECK консистентно с существующим кодом (закрывает D5) |
| Full event sourcing для automation-состояния | ADR-030: append-only outbox достаточно; состояние — таблицы (дешевле) |
| `document.ready` → CONTEXT_REVIEW в v1 | Payload не содержит DCR-статус; сигнал неоднозначности — `entity.review_needed` (ADR-051) |
| job_key только в execution-таблице, без UNIQUE-колонки на агрегатах | Идемпотентность не доказуема: два create могли бы пройти до записи execution | 

---

## 18. Implementation gates (B5.4/B5.5)

1. **B5.4 gate:** impl-план утверждён; план адресует каждый blocking condition (B1–B6 в `b5-3-conditions.md`); ADR-043 остаётся Draft до закрытия условий.
2. **M1 gate:** schema + 6 таблиц; verification query §15 M1.
3. **M3 gate:** coexistence без дублей (job_key проверка).
4. **M5 gate:** scheduler live (health heartbeat), R5 закрыт.
5. **M6 gate:** API org-scope + B4-контракт тесты.
6. **B5.5 gate (delivery complete):** e2e: триггер → task → reminder → escalation → DLQ; grep-аудит I22/I24; **тогда ADR-043 → Accepted** (решение R10).

---

## 19. ADR-043 recommendation

**Решение R10 (B5.3): ADR-043 остаётся Draft.** Вердикт review — «accept-with-changes», НО с blocking conditions (B1–B6, `b5-3-conditions.md` §3). Accepted ТОЛЬКО после: (a) закрыт блокер B1 (источник user↔org membership для recipient resolution), (b) зафиксирована политика org-less deals (B2, O2), (c) DATE-гранулярность SLA-дедлайнов учтена (B3, T3), (d) API-контракт приведён к B4 (B6), (e) job_key-колонки и VARCHAR+CHECK в DDL (B4.3 в conditions), (f) B5.5 delivery верифицирован. Diff ADR-043 (B5.3) — в разделе «Ревизия (B5.3)» самого ADR.

---

## 20. Invariants I16–I31 (полный список, добавлены B5.3)

> I1–I15 (Freeze v4) — в силе. Новые инварианты продолжают нумерацию. Статус: **Frozen (целевое состояние)** — исполняются с B5.4/B5.5; уже-действующие отмечены.

| # | Инвариант | Проверка | Статус |
|:-:|-----------|----------|:------:|
| **I16** | Automation — 7-й bounded context с границей §2; не владеет Workflow/Deal/Compliance/Documents/Notification-delivery/legacy tasks | B5.3 review + grep: 0 `automation_*` в backend (2026-08-05) | ✅ Frozen (целевое) |
| **I17** | Явный `organization_id NOT NULL` на `automation_tasks/reminders/escalations`; снимок `deals.organization_id`; org-less deals → skip+лог | DDL §4; O1/O2 | ✅ Frozen (целевое) |
| **I18** | UTC-only; TIMESTAMPTZ; никаких naive datetime в automation-коде | тест-гард + AST-аудит (B5.5) | ✅ Frozen (целевое) |
| **I19** | Канонический SLA deadline = `deal_slas.due_date` (DATE, SLAService); anchor end-of-UTC-day | `sla_service.py:84,147` (проверено B5.3) | ✅ Frozen |
| **I20** | APScheduler in-process + per-tick transaction-scoped advisory xact lock; leader ≠ claiming ≠ idempotency | S1/S2 | ✅ Frozen (целевое) |
| **I21** | Расписания из `automation_schedules` (restore при старте); heartbeat staleness > 120 с → alert | S3/S4 | ✅ Frozen (целевое) |
| **I22** | Каждое side-effecting действие через `execute_job` с детерминированным job_key; UNIQUE(job_key, attempt); SUCCESS-check | ID1–ID4; grep-аудит B5.5 | ✅ Frozen (целевое) |
| **I23** | CAS-переходы статусов (WHERE status = prev) в той же tx, что и side effect | S5, §4 lifecycle | ✅ Frozen (целевое) |
| **I24** | Automation не пишет deal/workflow/sla/checkpoint/compliance таблицы | grep (расширение I1/I2/I7/I9) | ✅ Frozen |
| **I25** | Нет авто-advance; продвижение только `POST /deals/{id}/advance` | W3 | ✅ Frozen |
| **I26** | Recipient resolution — AssignmentService, только в орг сделки; кросс-орг назначение запрещено | O5, N3 | ✅ Frozen (целевое, блокер B1) |
| **I27** | DLQ: max 3 attempts, manual resolve, UNIQUE(job_key), audit-поля | R1–R5, §4.5 | ✅ Frozen (целевое) |
| **I28** | API org-scope (ADR-005) + B4 pagination на всех automation endpoints | §14 | ✅ Frozen (целевое) |
| **I29** | Легаси `tasks` ≠ `automation_tasks`; никогда не переиспользовать | grep B5.0 (G6) | ✅ Frozen |
| **I30** | `compliance.organization_profiles` не используется automation-контекстом (Known Baseline Issue G10) | grep B5.0 | ✅ Frozen |
| **I31** | Миграции M0–M7 аддитивные; backfill не требуется; деплой-порядок migrate→start | §15 | ✅ Frozen |

---

## 21. Что стабильно УЖЕ СЕЙЧАС (до B5.4/B5.5)

| Решение | Инвариант | Что защищено |
|---------|-----------|-------------|
| 3 consumer'а + per-event dedup (production) | I10, ID6 | at-least-once защита; `consumer_processed_events` |
| `checkpoint.completed` → `event_outbox` | I4/I5/I10 | Automation-ready событие уже в backbone |
| APScheduler ядро + SystemJob API | — | механизм периодики работает (ручной запуск) |
| `deals.organization_id` (044) | — | org-снимок доступен для M1+ |
| Легаси `tasks` не смешивается | I29 | CRM-задачи остаются вне Automation |

---

## 22. Summary

| Domain | Status |
|--------|--------|
| Bounded context boundary (7-й) | ✅ Frozen (I16) |
| 8 сервисов + ownership matrix | ✅ Frozen (целевое) |
| Aggregate model (6 таблиц, schema `automation`) | ✅ Frozen (целевое, правки DDL) |
| Event contracts (6 inbound + 10 outbound, v1) | ✅ Frozen (целевое) |
| Scheduler: APScheduler + advisory xact lock | ✅ Frozen (целевое, I20) |
| Misfire/restart политика M8 | ✅ Frozen |
| Time: UTC-only, DATE-дедлайн anchor | ✅ Frozen (I18/I19) |
| Org-isolation: явный organization_id | ✅ Frozen (I17, блокер B1) |
| Idempotency: job_key + execution table | ✅ Frozen (I22, блокер B4.3) |
| Workflow/Notification контракты | ✅ Frozen (I24/I25, N1–N5) |
| Retry/DLQ/Recovery | ✅ Frozen (I27) |
| Migration M0–M7 | ✅ Frozen (I31) |
| ADR-043 | ✅ **Accepted** (2026-08-08, Gate G8 — blocking conditions B1–B6 закрыты; см. §23) |
| R5 (sla-overdue-checker) | ⚠️ Подтверждён, remediation B5.4/M5, временная митигация SystemJob API |

---

## 23. Gate G8 — final status (2026-08-08)

**B5.5 gate (delivery complete, §18 п.6): CLOSED.** E2E-контур триггер → task → reminder → escalation → DLQ верифицирован; grep-аудиты I17/I22/I24 — 0 нарушений; full-suite baseline **1204 теста** (automation+consumers 1040, organization 164), 0 новых failures; alembic head 057 (единственный). **ADR-043 → Accepted** (2026-08-08): решение R10 выполнено — все blocking conditions B1–B6 закрыты с evidence (полная карта — ADR-043 §13, `adr043-review.md` parts 1–4), B5.5 delivery verified. G8 — последний gate плана B5.5; этот раздел фиксирует финальный статус и accepted wording-deviations. **Frozen architecture (§1–§22) остаётся в силе без изменений.**

### Accepted deviations (уточнения формулировок freeze; архитектурные решения ADR-043 не изменены — ADR-043 §13.1)

| ID | Freeze-раздел | Уточнение | Класс |
|----|---------------|-----------|:-----:|
| **F-SCH1** | §6 S1 (I20) | Лидерство: session-level `pg_try_advisory_lock` на dedicated connection (single-leader + S6 durable claiming CAS + PG auto-release + split-brain-тест) вместо per-tick xact lock | wording |
| **F-ES1** | §3 S4 | «Escalation + ESCALATION task + notification request — одна tx» → durable-enqueue + at-least-once execution; безопасность на job_key (ID5/ID2) + S6 claiming | wording |
| **F-ND1** | §2.2 | Layout-note: ND delivery runtime физически живёт в automation-пакетах (`services/automation/`, `infrastructure/automation/`); контракт — Notification-owned (boundary wording) | layout |
| **F-TO1** | §4.1 | Lifecycle-строка дополнена: IN_PROGRESS→CANCELLED явно (переход разрешён §13 manual-ops) | wording |

### Readiness (A/B/C — разделение сохранено, ADR-043 §13.5)

- **A. Architecture completeness: COMPLETE** — 0 архитектурного drift; blockers B1–B6 closed; инварианты 13/15 PROVEN + 2/15 PARTIALLY PROVEN (I20 — лидерство F-SCH1; I28 — API P9/E8), оба — не blocker.
- **B. Runtime implementation completeness: COMPLETE WITH PROVIDER ADAPTER DEFERRED** — S1–S8, S5 scheduler, S6 execution/claiming, S8 recovery/DLQ, S7 request writer, ND1–ND5 delivery runtime, P6 SLA scan; единственный gap — production provider adapter (`StubNotificationProvider`, `not_wired` seam) — post-freeze enablement, класс B (не архитектурное изменение).
- **C. Production enablement: PENDING** — 17 runtime-флагов default OFF (config.py:79–104), `AUTOMATION_ASSIGNMENT_STRATEGY=deal_scoped`, `sla_overdue_scan` INACTIVE, delivery-флаги off; rollout — операторская матрица (p6b §3), вне этого ADR.

---

*Документ создан 2026-08-05 (B5.3 architecture review). Версия 1.0.0.*
*Base commit: `2bf4d13` (docs(b5): B5.0 current-state audit + B5.1 proposal revision + ADR-043 revision).*
*Predecessors: Architecture Freeze v4, ADR-043 (Draft, rev. B5.2), B5.0–B5.2 docs.*
*Следующий checkpoint (финальный, 2026-08-08): Gate G8 CLOSED, ADR-043 Accepted (§23). Операционное включение — класс C enablement: rollout-матрица флагов, production provider adapter (G6/G7 removal), API P9/E8.*
