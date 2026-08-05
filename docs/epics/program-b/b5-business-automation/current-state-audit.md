---
title: "B5 Business Automation — Current-State Audit (B5.0)"
status: Draft
date: 2026-08-05
author: RealtorOS Architecture
context: Program B — B5 Business Automation, Phase B5.0 (audit, no code)
based_on:
  - Architecture Freeze v4 (Program D Complete → Baseline for Program B5)
  - ADR-043 (Automation Bounded Context, Draft)
  - docs/architecture/b5-discovery.md (pre-implementation discovery, 2026-07-31)
  - Commit 375e139 (feat(b5): consumers + ADR-043 — первый реализованный срез B5)
---

# B5.0 — Current-State Audit: Automation-Related Code

> **Метод:** только инспекция кода и БД (read-only). Никаких изменений.
> **База аудита:** ветка `feature/b5-business-automation`, base commit `ed62d30` (Platform Baseline v2; origin/master `764a9f7` полностью содержится в базе).

---

## 1. Инвентарь automation-related кода

### 1.1 Классификация найденного

| # | Артефакт | Файл | Классификация |
|---|----------|------|:-------------|
| 1 | `SLABreachConsumer` | `backend/infrastructure/consumers/sla_breach_consumer.py` | ✅ **production** |
| 2 | `ComplianceCheckConsumer` | `backend/infrastructure/consumers/compliance_check_consumer.py` | ✅ **production** |
| 3 | `CheckpointReminderConsumer` | `backend/infrastructure/consumers/checkpoint_reminder_consumer.py` | ✅ **production** |
| 4 | `BaseConsumer` + dedup | `backend/infrastructure/consumer_base.py` + `backend/repositories/consumer_state_repository.py` (таблица `consumer_processed_events`) | ✅ **production** (per-event idempotency) |
| 5 | `backend/core/scheduler.py` (APScheduler: `register_task`/`start_scheduler`/`stop_scheduler`/`schedule_job`) | APScheduler AsyncIOScheduler, in-process | ✅ **production** (ядро), ⚠️ wiring **partial** |
| 6 | Регистрация consumers + `EVENT_TYPES` + `start_scheduler()` | `backend/main.py` (lifespan, строки ~126–272) | ✅ **production** |
| 7 | SLA event emission (`sla.breached`, `sla.warning` → `event_outbox`) | `backend/services/sla_service.py` (`_emit_sla_event`, `check_and_emit`) | ✅ **production** |
| 8 | `checkpoint.completed` → `event_outbox` (integration event) | `backend/services/checkpoint_service.py` (`_emit_checkpoint_event`) | ✅ **production** (B5-фикс: было timeline-only) |
| 9 | `compliance.check_passed/failed` → `event_outbox` | `backend/services/compliance_service.py` (`_emit_compliance_event`) | ✅ **production** |
| 10 | Notifications API | `backend/api/routes/notifications.py` + `backend/models/notification.py` | ✅ **production** (среда доставки) |
| 11 | Cron handler `sla-overdue-checker` | `backend/main.py:270` (`register_task`) | ⚠️ **partial** — зарегистрирован, **никогда не запланирован** |
| 12 | Cron handlers AI pipeline (`knowledge_sync_daily`, `graph_rebuild_daily`, …) | `backend/ai/pipeline/__init__.py:53–58` | ⚠️ **partial** — только через SystemJob API |
| 13 | SystemJob API (`POST/GET /api/v1/system-jobs`, `schedule_job`) | `backend/api/routes/system_jobs.py` + `backend/services/system_job_service.py` | ✅ **production** (ручной запуск периодики) |
| 14 | `automation_*` таблицы (tasks/reminders/escalations/job_executions/dead_letters/schedules) | — (0 таблиц в БД) | ❌ **proposal-only** (ADR-043, proposal.md) |
| 15 | `TaskOrchestrator`, `ReminderService`, `EscalationService`, `NotificationService`, `JobIdempotencyService`, `AutomationScheduler` (как сервисы) | — (0 файлов в `backend/`) | ❌ **proposal-only** |
| 16 | Events `task.*`, `reminder.*`, `escalation.*`, `notification.*` | — (отсутствуют в `backend/core/domain_events.py`) | ❌ **proposal-only** (ADR-043 Draft, не заморожены) |
| 17 | Легаси-таблица `tasks` (CRM-задачи) | `backend/models/task.py` | ⚠️ **существует, НО не automation** — не смешивать |

### 1.2 Доказательства (grep-аудит)

- **Consumers в main.py:** `sla_breach = SLABreachConsumer(...)`, `compliance_check = ComplianceCheckConsumer(...)`, `checkpoint_reminder = CheckpointReminderConsumer(...)`; регистрация: `publisher.register_consumer("sla.breached", sla_breach.consume)`, `("compliance.check_failed"|"compliance.check_passed", compliance_check.consume)`, `("checkpoint.completed", checkpoint_reminder.consume)`.
- **EVENT_TYPES** расширены (main.py:151–173): добавлены `sla.breached`, `sla.warning`, `compliance.check_passed`, `compliance.check_failed`, `checkpoint.completed`.
- **APScheduler:** `await start_scheduler()` в lifespan (main.py:272); `register_task("sla-overdue-checker", sla_overdue_checker)` (main.py:270).
- **`sla-overdue-checker` НЕ запускается:** `schedule_job(` встречается в production-коде ТОЛЬКО в `api/routes/system_jobs.py:29` (вызов по API). Ни одного `schedule_job(..., trigger="interval"|"cron", ...)` для `sla-overdue-checker` или `ai/pipeline` хендлеров. Периодика в проде работает только если оператор вручную создал SystemJob через API. **Заявленное в b5-discovery.md «каждые 15 мин» — аспирационное, не фактическое.**
- **БД (psql, read-only):** `SELECT tablename FROM pg_tables WHERE tablename LIKE 'automation%'` → **0 строк**. Существуют: `notifications`, `tasks` (легаси-CRM), `deal_slas`, `deal_checkpoints`, `deal_playbook_checkpoints`, `consumer_processed_events`, `event_outbox`, `system_jobs` (через модель SystemJob).

---

## 2. Карта consumers (B5, реализованные)

| Consumer | `consumer_name` (dedup) | События | Действие | Получатель | Org-scope |
|----------|:----------------------:|---------|----------|------------|:---------:|
| `SLABreachConsumer` | `sla_breach` | `sla.breached` | INSERT `notifications` (type `sla_breach`, `escalation_level: 1`, payload с `deal_id/sla_id/stage_key/due_date/progress/organization_id/source_event_id`) | **hardcoded** `user_id = 5055acf6-e7f2-4b9a-82f7-f19eba6caff6` (system-user placeholder) | только в payload JSONB |
| `ComplianceCheckConsumer` | `compliance_check` | `compliance.check_failed` (действие), `compliance.check_passed` (лог) | INSERT `notifications` (type `compliance_check_failed`, payload с `reasons`, `current_status`, `target_status`) | **hardcoded** system user | только в payload JSONB |
| `CheckpointReminderConsumer` | `checkpoint_reminder` | `checkpoint.completed` | INSERT `notifications` (type `checkpoint_completed`, payload с `checkpoint_key/stage/label/is_required/completed_by`) | **hardcoded** system user | только в payload JSONB |

**Идемпотентность:** `BaseConsumer.consume()` → `ConsumerStateRepository.is_processed(consumer_name, event_id)` → пропуск при повторе; `mark_processed` после успеха. Это **per-event dedup** (at-least-once защита), НЕ job_key/execution-table схема из ADR-043.

**Write paths:** все три consumer'а пишут ТОЛЬКО в `notifications`. Никто не пишет в `tasks`, `deal_slas`, `deal_checkpoints`.

---

## 3. Scheduling model (фактический)

```
APScheduler (AsyncIOScheduler, in-process, в том же uvicorn-процессе)
├── register_task(type, handler)        — регистрация хендлера в _TASK_REGISTRY
├── schedule_job(job_id, task_type, trigger, ...) — реальное планирование (единственный вызов: SystemJob API)
├── start_scheduler() / stop_scheduler()— lifespan main.py
└── execute_job()                        — диспетчер по _TASK_REGISTRY

Факт: register_task БЕЗ schedule_job = хендлер «висит», никогда не выполняется.
```

- **Модель:** `system_jobs` таблица (SystemJob) + on-demand `schedule_job()` через API. Cron-хендлеры (sla-overdue-checker, AI pipeline) существуют как зарегистрированные функции, но не привязаны к триггерам.
- **Leader election:** ❌ нет. Scheduler живёт в каждом uvicorn-процессе; при нескольких репликах возможны дубли (на проде сейчас один процесс — риск латентный).
- **Persistent job store:** ❌ нет — APScheduler in-memory jobstore; после рестарта процесса расписания из памяти теряются (SystemJob-записи в БД остаются, но триггеры не восстанавливаются автоматически).

---

## 4. SLA model и clocks (фактическое)

- **Владелец:** SLAService (B3/B4, `backend/services/sla_service.py`) — create/progress/breach detection, sole writer `deal_slas`.
- **START/STOP:** при смене стадии через DealLifecycleService (инвариант I1/I2 соблюдён).
- **Warning/breach detection:** `check_and_emit(deal)` — вызывается реактивно в ходе операций; `_emit_sla_event` пишет `sla.warning`/`sla.breached` в `event_outbox` (raw SQL INSERT, ON CONFLICT DO UPDATE).
- **PAUSE/RESUME:** endpoints `POST /slas/{id}/pause|resume` (по ADR-043 §2.4) — вне области аудита (не automation-код).
- **Timezone:** `deal_slas.due_date` TIMESTAMPTZ; в `check_and_emit` сравнение с `datetime.now(timezone.utc)` — UTC-семантика, org-local tz не учитывается (потенциальный риск для 15-минутных окон).
- **Backup-detection:** задуман `sla-overdue-checker` (15 мин) — **не запланирован** (см. §1.2). Breach-детекция фактически только реактивная.

---

## 5. Gaps и архитектурные риски (по результатам аудита)

| # | Gap | Риск | Ссылка |
|---|-----|------|--------|
| G1 | **Нет `automation_*` persistence** (0/6 таблиц ADR-043) | Действия consumer'ов не имеют собственного состояния: задача/reminder/escalation не моделируются, нет audit trail решений, нет DLQ | ADR-043 §2.1/§5 |
| G2 | **Recipient hardcoded** (`5055acf6-…` system user) | Уведомления не доходят до реальных ответственных; нет assignment, нет ролей, нет escalation chains | все 3 consumer'а |
| G3 | **Нет org-изоляции в `notifications`** (нет колонки `organization_id`; org только в payload JSONB) | Админ-контекст/кросс-орг утечка при любом будущем org-scoped API; ADR-005 не распространяется на notifications | `models/notification.py` |
| G4 | **`sla-overdue-checker` не запланирован** | Breach-детекция только реактивная; при простое outbox/сбое эмиссии SLA «протухает» молча | `main.py:270`, `system_jobs.py` |
| G5 | **Нет leader election / persistent jobstore** | Мульти-реплика → дубли периодики; рестарт → потеря расписаний | `core/scheduler.py` |
| G6 | **`tasks` (легаси-CRM) ≠ `automation_tasks`** | Соблазн «переиспользовать» готовую таблицу → смешение двух разных моделей (free-form status vs state machine, нет trigger_event_id/org) | `models/task.py` |
| G7 | **Events `task.*`/`reminder.*`/`escalation.*` не существуют** | Автоматизация «слепая»: downstream (UI, аналитика) не видит, что automation сделал | `core/domain_events.py` |
| G8 | **Нет retry/DLQ для действий consumer'ов** | Сбой INSERT notifications → BaseConsumer помечает? (проверить: исключение в `_process` → mark_processed не вызывается → событие повторно доставится) — retry есть через redelivery, но без backoff/DLQ | `consumer_base.py` |
| G9 | **Нет observability-контура** (метрики automation, heartbeat) | Нельзя ответить «работает ли автоматизация» без чтения логов | — |
| G10 | **`compliance.organization_profiles` — Known Baseline Issue** | НЕ трогать, НЕ смешивать с automation org-scope (org-scope automation решается на уровне `deals.organization_id` + users) | freeze v4, Known Issues |

**Ключевой вывод:** реализован **B5 Phase 1-срез** — «реактивные уведомления» (3 consumer'а → notifications), идемпотентность per-event, ядро APScheduler и эмиссия SLA/checkpoint-событий в outbox. **Bounded context Automation как таковой (state, assignment, escalation, schedules, DLQ) НЕ реализован** — существует только в ADR-043 (Draft) и proposal.md (2026-07-31). Существующие consumer'ы — это **pre-context автоматизационные хуки**, их нельзя объявлять полновесным Automation bounded context без аудита (что и делает этот документ).

---

## 6. Ownership (фактический, до B5.3)

| Ресурс | Фактический владелец (WRITE) | Требуемый владелец (по ADR-043/Proposal) |
|--------|------------------------------|------------------------------------------|
| `notifications` | 3 automation-consumer'а + notifications API + (другие писатели вне B5) | **NotificationService** (Automation) — после B5.3 |
| `deal_slas` | SLAService (B3/B4) | SLAService (без изменений — Automation только consumer) |
| `deal_checkpoints` | CheckpointService | CheckpointService (без изменений) |
| `deal.status` / `deal.lifecycle_stage` | DealLifecycleService (I1/I2) | DealLifecycleService (без изменений) |
| `tasks` (легаси-CRM) | sprint7a/8 routes + User | Вне Automation (не смешивать) |
| `automation_*` (target) | — (не существует) | TaskOrchestrator/ReminderService/EscalationService/JobIdempotencyService |
