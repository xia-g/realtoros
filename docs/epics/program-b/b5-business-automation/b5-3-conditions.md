---
title: "B5.3 — Architecture Review / Freeze: условия и вердикт (stage-gate)"
status: Draft (review verdict)
date: 2026-08-05
author: RealtorOS Architecture
context: Program B — B5 Business Automation, Phase B5.3 (review, no code)
based_on:
  - Architecture Freeze v4 (Program D Complete → Baseline for Program B5)
  - ADR-043 (Automation Bounded Context, Draft, revised 2026-08-05 / B5.2)
  - current-state-audit.md (B5.0), proposal.md (B5.1), ownership-matrix.md, event-contracts.md
  - docs/architecture/b5-automation-freeze.md (результат этого review)
verdict: REVIEW COMPLETE — ADR-043 остаётся Draft + blocking conditions B1–B6; freeze зафиксирован (I16–I31)
---

# B5.3 — Architecture Review / Freeze (stage-gate conditions)

> **Historical record.** Any `alembic upgrade head` step below is historical context, not a supported install step — see `backend/migrations/README`.

> **Метод:** read-only. Код НЕ писался, миграции НЕ создавались, schedule jobs НЕ фиксились, `compliance.organization_profiles` НЕ трогался, ADR-043 НЕ переводился в Accepted (запреты B5.3 соблюдены). Все факты — grep/psql/код-проверки на HEAD `2bf4d13`.

## 0. Re-anchoring (какой ADR управляет review)

Проверено: **ADR-043 «Automation Bounded Context» — правильный документ для B5.3** (Draft, B5-скоуп, не имплементирован). Knowledge Intelligence (D2.2–D2.4) управляется D2.1 Proposal + ADR-051/052 + Freeze v4 — НЕ трогается. Статус ADR-043 не меняется в этом review (остаётся Draft).

---

## 1. Findings (код-верифицированные)

| # | Finding | Доказательство (HEAD 2bf4d13) | Severity |
|---|---------|-------------------------------|:--------:|
| F1 | 3 production consumers пишут ТОЛЬКО `notifications` с hardcoded recipient `5055acf6-e7f2-4b9a-82f7-f19eba6caff6`; org только в payload JSONB | `sla_breach_consumer.py`, `compliance_check_consumer.py`, `checkpoint_reminder_consumer.py`; `models/notification.py` — **нет `organization_id` колонки** | High (G2/G3) |
| F2 | `automation_*` таблиц 0/6; сервисов 0; событий `task.*`/`reminder.*`/`escalation.*` 0 | grep `automation_tasks|...` по backend → 0 hits; `domain_events.py` → 0 hits; psql `pg_tables LIKE 'automation%'` → 0 | Info (ожидаемо) |
| F3 | **`deals.organization_id` NULLABLE** (FK → `compliance.organization_profiles.organization_id`, `ON DELETE SET NULL`, backfill только из document_intake) | `models/deal.py:35-40`; migration `044` | **Critical (B2)** |
| F4 | **Нет источника user↔org membership**: `users`, `roles`, `clients`, `deal_participants` НЕ имеют `organization_id`; `deal_participants` связывает deal→client, не deal→user | `models/user.py`, `models/role.py`, `models/client.py`, `models/deal_participant.py` — grep 0 hits | **Critical (B1)** |
| F5 | **`deal_slas.due_date` — DATE, не TIMESTAMPTZ**; breach-check `sla.due_date < date.today()`; `due_date = today + timedelta(days=sla_days)` | `models/deal_sla.py:17`; `sla_service.py:84,147` | **High (B3)** — proposal/ADR заявляли TIMESTAMPTZ-семантику |
| F6 | `sla-overdue-checker` (main.py:270) и 6 AI-хендлеров (`ai/pipeline/__init__.py:53-58`) зарегистрированы, `schedule_job()` — ТОЛЬКО в `system_jobs.py:29` → периодика не работает | grep `schedule_job` → единственный production-вызов system_jobs.py | **Critical (R5)** |
| F7 | Scheduler: in-memory jobstore; `misfire_grace_time=300`; нет leader election; `stop_scheduler()` — `shutdown(wait=False)` | `core/scheduler.py` (полный файл) | Medium (G4/G5) |
| F8 | Dedup `consumer_processed_events`: check→process→mark НЕ атомарны (гонка возможна); `ConsumerResult.retryable` существует, но poison-маршрутизации нет | `consumer_base.py:62-132` | Medium (G8) |
| F9 | `checkpoint.completed` эмитится И в `deal_timeline_events`, И в `event_outbox` (B5-фикс) — inbound готов | `checkpoint_service.py:154,285-349` | Info (✅) |
| F10 | I1/I2 чисты: `deal.status =` только `deal_lifecycle_service.py:189`; `deal.lifecycle_stage =` только `:346` | grep (production, без test/migrations) | ✅ Clean |
| F11 | ADR-043 §6 API-контракт `{tasks, total, page}` ≠ B4 `{items, total, limit, offset}` | ADR-043 §6.1; freeze v4 §4.2 | **High (B6)** |
| F12 | ADR-043 DDL: PG enum-типы (D5 не закрыт), **нет job_key-колонок** на агрегатах, escalation без status-поля в DDL | ADR-043 §5 | **High (B4/B5)** |
| F13 | proposal противоречие: §2.2 «Automation не вычисляет прогресс» vs trigger-таблица «check_all_completed()» | proposal.md §2.2 vs §10/ownership-matrix §6 | Medium (разрешено W2: read-only подсказка) |
| F14 | `document.ready` payload НЕ содержит DCR-статус (AMBIGUOUS вычисляется внутри DealContextResolutionConsumer) → CONTEXT_REVIEW по этому событию недоказуем | `document.ready` контракт (freeze v4 §5) | Medium (решено R10: defer, замена на `entity.review_needed`) |
| F15 | Миграционный head = `048_create_document_intake_table` (одиночный head, fork 038/046 разрешён) | `alembic heads` → 048 | ✅ Clean |

---

## 2. Validation evidence (grep-аудит B5.3)

| Проверка | Команда | Результат |
|----------|---------|-----------|
| I1 sole writer `deal.status` | `grep -rn "deal\.status\s*=" backend --include="*.py" \| grep -v test_ \| grep -v migrations` | 1 hit: `deal_lifecycle_service.py:189` ✅ |
| I2 sole writer `deal.lifecycle_stage` | аналогично | 1 hit: `deal_lifecycle_service.py:346` ✅ |
| automation_* в коде | `grep -rln "automation_tasks\|..." backend --include="*.py"` | 0 hits ✅ (целевое состояние не реализовано) |
| automation-события | `grep -rn "task\.created\|reminder\.sent\|escalation\.triggered" backend/core/domain_events.py` | 0 hits ✅ (не заморожены до реализации) |
| org в identity-моделях | `grep -rn "organization_id" models/{user,role,client,deal_participant}.py` | 0 hits → **B1** |
| schedule_job вызовы | `grep -rn "schedule_job" backend --include="*.py"` | только `api/routes/system_jobs.py:29` → **R5** |
| notifications writers | `grep -rln "Notification(" backend --include="*.py" \| grep -v test_` | 3 consumer'а + notification_repository ✅ |
| SLA deadline тип | `models/deal_sla.py:17` (`due_date = Date`) + `sla_service.py:84,147` | **B3** |
| org nullable | `models/deal.py:35-40` (nullable=True, default=None) | **B2** |

---

## 3. Blocking issues (для ADR-043 Accepted)

| # | Блокер | Суть | Закрытие |
|---|--------|------|----------|
| **B1** | Нет источника user↔org membership | AssignmentService не может резолвить «least-loaded в орг сделки»: `users`/`roles`/`clients`/`deal_participants` не имеют org. `deal_participants` — deal→client. | v1: deal-scoped resolution (участники/роль на сделке) + role-pool fallback; **обязательная зависимость**: модель org-мембершипа (Organization Domain extension — новый ADR или amendment) до полноценной org-изоляции назначений. Зафиксировано как условие Accepted (I26). |
| **B2** | `deals.organization_id` nullable | «Каждый automation-объект всегда deal-bound; deal всегда в орг» — ЛОЖНО. Join-org-scope ломается; authorization обходится; orphan-пути не scoped. | Решение принято: явный `organization_id NOT NULL` на automation-агрегатах (I17); политика org-less deals: skip + audit-лог (O2). Зафиксировано в freeze. |
| **B3** | SLA дедлайн — DATE-гранулярность | Proposal/ADR заявляли TIMESTAMPTZ-семантику; фактически `deal_slas.due_date` DATE; reminder offsets от DATE требуют anchor. | T3: anchor = конец UTC-суток due_date; warning/breach timestamps из событий. Зафиксировано в freeze (I19). |
| **B4** | DDL ADR-043 неполон для идемпотентности | Нет UNIQUE job_key на агрегатах (task/reminder/escalation) — «два create до записи execution» не исключён; PG enums (D5) не решён; escalation без status CHECK. | Freeze §4: job_key UNIQUE NOT NULL на агрегатах; VARCHAR+CHECK; статус-поля. |
| **B5** | Один сервис-«швейцар» (god-service) | proposal: TaskOrchestrator владеет assignment + create + expire; JobIdempotencyService владеет executions + DLQ | Freeze §3: 8 сервисов с разделением (S1–S8); assignment → S2; executions → S6; DLQ → S8; policies → S7. |
| **B6** | API-контракт ADR-043 устарел | `{tasks, total, page}` вместо B4 `{items, total, limit, offset}` | Freeze §14: B4-контракт на все endpoints. |

---

## 4. Required review decisions (все зафиксированы)

| # | Решение | Вердикт B5.3 |
|---|---------|--------------|
| **R1** | Automation — отдельный bounded context? | **ДА** — 7-й контекст. Обоснование: собственное состояние (6 агрегатов) и жизненный цикл (state machine, assignment, escalation), не пересекающиеся с Workflow (ЧТО) — Automation отвечает КТО/КОГДА; consumer-срез уже в проде; без контекста — god-service в Workflow/Deal. God-service отклонён (B5). |
| **R2** | organization_id напрямую в каждом automation aggregate? | **ДА** — `NOT NULL` на tasks/reminders/escalations (снимок `deals.organization_id`, I17); nullable на job_executions/dead_letters (org-scoped когда job org-scoped); schedules без org. Инвариант O1/O2/O3. |
| **R3** | APScheduler приемлем для v1? | **ДА с условиями**: in-process AsyncIOScheduler (уже в проде) + restore расписаний из `automation_schedules` + misfire-политика M8 + деплой-порядок migrate→start. In-memory jobstore — только исполнение, не источник истины. |
| **R4** | advisory-lock leader election достаточен с durable claiming + idempotency? | **ДА для v1 (single-DB)** — per-tick `pg_try_advisory_xact_lock` на той же connection/транзакции, что и работа tick. **Явно разделены**: leader election ≠ job claiming ≠ execution idempotency (S2). Lock БЕЗ claiming+idempotency дубли не предотвращает. Мульти-DB/шардирование — вне v1. |
| **R5** | Канонический источник SLA deadlines? | **`deal_slas.due_date` (DATE), владелец — SLAService.** Automation читает R/O + payload `sla.*`; reminder anchor = end-of-UTC-day (T3/I19). Backup-детекция — через `sla:breach:{sla_id}` job_key. |
| **R6** | Кто владеет recipient resolution? | **AssignmentService (S2)** — внутри орг сделки; fallback role-pool → system user. **Блокер B1**: источник org-мембершипа отсутствует → deal-scoped resolution в v1 + обязательная зависимость (модель membership). |
| **R7** | Кто владеет task-completion effects на Workflow? | **Workflow Engine (DealLifecycleService)**. Automation эмитит `task.completed`; advance — только `POST /deals/{id}/advance` (пользователь); авто-advance из Automation запрещён (I25/W3). Если когда-либо понадобится авто-advance — новый ADR (Workflow-owned). |
| **R8** | Точная misfire семантика? | **Политика M8 (coalesce/scan-based)**: late-execute для reminders в пределах grace (24 ч, иначе CANCELLED); task expiry — coalesce (один EXPIRED); recurring — 1 catch-up run; SLA backup — scan all due (job_key per sla_id); crash → rollback → re-claim; ack-fail → at-least-once redelivery; восстановление только из persisted state. Детали — freeze §6.1. |
| **R9** | DLQ persistence модель? | **Таблица `automation_dead_letters`** (schema automation): UNIQUE(job_key), max 3 attempts, backoff 1/5/15 мин, PENDING_REVIEW/RESOLVED/IGNORED, resolved_by/notes, organization_id nullable, audit через `automation_job_executions`, метрики/алерты (DLQ > 10/5мин critical). |
| **R10** | ADR-043 → Accepted? | **НЕТ — остаётся Draft** с blocking conditions B1–B6. Вердикт review — «accept-with-changes»; Accepted ТОЛЬКО после закрытия B1–B6 + верификации B5.5 (gates §18 freeze). Без evidence Accepted запрещён (task B5.3). |

---

## 5. Финальный bounded context, ownership, сервисы

### 5.1 Нормализация сервисов (proposal → review)

| Proposal (B5.1) | B5.3 (freeze) | Причина |
|------------------|---------------|---------|
| TaskOrchestrator (create/assign/expire/complete) + TaskService | **TaskOrchestrator (S1)** + **AssignmentService (S2)** | god-service: assignment вынесен (B5) |
| JobIdempotencyService (executions + DLQ) | **AutomationExecutionService (S6)** + **AutomationRecoveryService (S8)** | разделение execution vs recovery |
| AutomationScheduler | **ScheduleService (S5)** | — |
| — | **AutomationPolicyService (S7)** | policies/lifecycle — отдельный концерн (v1: code-level registry) |
| NotificationService | **контракт, НЕ сервис** (N1–N5) | Automation не владеет delivery |
| AutomationConsumer | инфраструктурный entry (dispatch) | не доменный сервис |

### 5.2 Финальный bounded-context (кратко)

Automation (7-й контекст) владеет `automation_*` (6 таблиц) + policies; потребляет 6 inbound-событий (v1); эмитит 10 outbound; НЕ пишет в Deal/Workflow/Compliance/Documents; НЕ владеет delivery-каналами; легаси `tasks` — вне контекста (I29); `compliance.organization_profiles` — вне (I30).

### 5.3 Service matrix и table ownership

Полностью — в `b5-automation-freeze.md` §3/§3.1 (8 сервисов S1–S8, таблицы, запрещённые writes, транзакционные границы, идемпотентность, failure/recovery).

---

## 6. Scheduler validation (итог)

| Вопрос | Вердикт |
|--------|---------|
| Безопасность с несколькими API-процессами | ✅ per-tick transaction-scoped advisory xact lock (S1); не-победитель пропускает tick |
| Один активный leader | per-tick лидерство (победитель каждого tick), НЕ постоянный лидер — failover-окна нет |
| Acquisition/release semantics | `pg_try_advisory_xact_lock` — захват в начале tick-tx, release при commit/rollback (crash-safe) |
| Crash behavior | rollback → lock released + CAS откат → повтор на след. tick (S8) |
| DB disconnect | tick fail → heartbeat stale → alert; след. tick восстанавливает (S9) |
| Rolling deploy | старый+новый tick'ают, lock сериализует (S10) |
| Защита от дублирования | lock (S1) + claiming CAS (I23) + job_key idempotency (I22) — три слоя |
| Startup ordering vs migrations | деплой migrate→start; отсутствие schema при старте = fail-fast (S6) |
| Graceful shutdown | `stop_scheduler()` lifespan; прерванный tick безопасен (S7) |
| Job registration/reconciliation | restore из `automation_schedules` при старте (S3/I21) |
| Stale schedule recovery | next_run_at пересчёт из определения; 1 catch-up run (S11/M8) |
| Observable через health/metrics | `GET /api/v1/automation/health` + heartbeat alert (I21) |

**Advisory lock: transaction-level (не session), на той же connection, что работа; renewal не нужен (per-tick); observability — heartbeat `last_run_at`.**

---

## 7. Event / idempotency contracts (итог)

- **Consumed (6, v1):** deal.status_changed, checkpoint.completed, sla.warning, sla.breached, compliance.check_failed, entity.review_needed. Для каждого: producer, версия v1, org из payload (I5), canonical identity (deal_id/checkpoint_id/sla_id/entity), idempotency key (ID1), ordering assumptions (at-least-once, порядок НЕ гарантирован — агрегаты самодостаточны), retry (BaseConsumer redelivery), poison (retryable=False → DLQ, R2), replay (dedup отсекает повторы; полный replay — через сброс `consumer_processed_events` + job_key idempotency).
- **Emitted (10):** task.created/assigned/completed/failed/cancelled/expired, reminder.sent/acknowledged, escalation.triggered/resolved. Payload: aggregate identity + organization_id; metadata: producer + correlation_id (causation chain, I4).
- **Доказательство «нет дублей»:** at-least-once → dedup (ID6) → job_key SUCCESS-check (ID3) → UNIQUE(job_key, attempt) (ID2) → UNIQUE job_key на агрегатах (ID5). Тройная защита; см. freeze §5.2.

---

## 8. R5 risk disposition (подтверждённый production risk)

| Аспект | Значение |
|--------|----------|
| Риск | `sla-overdue-checker` + 6 AI-хендлеров зарегистрированы, никогда не schedule_job'д → периодика не работает |
| Impact | SLA breach-детекция только реактивная; при сбое реактивного пути/эмиссии SLA «протухает» молча; заявленные «15-минутные» проверки не выполняются |
| Exposure window | с деплоя B5 Phase 1-среза (2026-07-31+), непрерывно; прод одно-инстансный |
| Временная операционная митигация | оператор: `POST /api/v1/system-jobs` (task_type=`sla-overdue-checker`, trigger=interval, 15 мин) — работает на текущем коде |
| Target phase | **B5.4/M5** — реальные триггеры + `automation_schedules` + advisory lock + restore |
| Acceptance owner | Architect (Platform) — подтвердить на gate B5.4 |
| Решение B5.3 | **НЕ фиксить сейчас** (запрет B5.3); remediate в рамках B5 (M5) |

---

## 9. Migration plan review (итог)

Все фазы M0–M7 **аддитивные**, rollback = revert коммита (деструктивных операций нет), старый код совместим с новой схемой (новые таблицы не читаются), backfill не требуется (automation-объектов не было; `notifications.organization_id` backfill из payload JSONB — опциональный data-quality шаг, не обязателен). Жёсткий деплой-порядок: `alembic upgrade head` → рестарт. Reconciliation существующих consumers/notifications в новую модель: **не требуется** (M3 — coexistence, дублей нет). Полная таблица фаз с verification-запросами — freeze §15. **Замечание:** M5 revert возвращает состояние G4 (хендлеры снова не запланированы) — это ожидаемый rollback-сценарий, не регрессия.

---

## 10. B5.4 sequence (следующий шаг)

```
B5.4 Impl plan (документ, без кода)
  ├─ 1. Закрыть/зафиксировать B1: модель org-мембершипа ИЛИ deal-scoped resolution (решение R6)
  ├─ 2. DDL-финализация: schema automation, 6 таблиц, job_key UNIQUE, VARCHAR+CHECK (freeze §4)
  ├─ 3. Под-фазы: M1 schema → M2 models/repos → M3 coexistence → M4 execution+assignment
  │      → M5 scheduler (R5 remediate) → M6 API org-scope → M7 notifications org+writer
  ├─ 4. Оценки, тест-стратегия (domain/service/integration/e2e), grep-аудит-план (I22/I24)
  └─ 5. Gate B5.4: план утверждён; ADR-043 остаётся Draft до закрытия B1–B6
После B5.5 delivery + верификация → ADR-043 Accepted (решение R10)
```

---

## 11. Файлы (deliverables B5.3)

| Файл | Роль |
|------|------|
| `docs/architecture/b5-automation-freeze.md` | **B5 Architecture Freeze** — контракты, ownership, инварианты I16–I31, scheduler/time/org/idempotency, M0–M7, риски, gates, ADR-043 recommendation |
| `docs/adr/ADR-043-automation-bounded-context.md` | ревизия B5.3 (diff + blocking conditions; статус Draft) |
| этот файл | review-вердикт, findings, blocking issues, решения R1–R10, evidence |

## 12. Verdict

```
B5.3 scope
    Production code: 0 изменений
    Миграции: 0
    schedule jobs: 0 фиксов
    ADR-043 статус: Draft (НЕ Accepted — blocking conditions B1–B6)
    Freeze: B5 Architecture Freeze зафиксирован (I16–I31, base 2bf4d13)
Decision: REVIEW COMPLETE — приступить к B5.4 impl plan ПОСЛЕ фиксации B1
```
