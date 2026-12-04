# ADR-043 Review — Parts 1–4/4: Intent + Bounded Context + Core Services + SLA/Scheduler/Execution/Notification/Isolation/UTC + Idempotency/Events/Consumers/Ops/Observability/Failure + Migration/Invariants/Blockers/Readiness/Acceptance (evidence)

> **Historical review record.** Any `alembic upgrade head` step below is historical context, not a supported install step — see `backend/migrations/README`.

```yaml
Epic:              Program B — B5 Business Automation
ADR:               ADR-043 (Automation Bounded Context — Accepted 2026-08-08, G8 CLOSED)
Review part:       1–4/4 — part 1: intent, bounded-context boundary,
                   TaskOrchestrator (S1), AssignmentService (S2),
                   ReminderService (S3), EscalationService (S4);
                   part 2: SLA/R5 (P6a–P6c), scheduler (S5), durable
                   execution (S6), NotificationRequest (S7), provider
                   runtime (ND2–ND4), org-isolation, UTC-семантика;
                   part 3: idempotency matrix, event contracts, consumer
                   migration/coexistence (S8), manual operations,
                   observability, failure & recovery model;
                   part 4: migration lineage (048→057), инварианты I16–I31,
                   blockers B1–B6, production readiness A/B/C, acceptance
                   A1–A15, ADR-043 status, Gate G8
Branch:            feature/b5-business-automation
HEAD:              617eaa1 (docs(b5): ADR-043 review part 3 — базовый HEAD
                   для parts 1–3; итоговый commit part 4 — см. git log)
Review date:       2026-08-08
Reviewer:          Architecture (subagent, parts 1–4/4)
Result:            ✅ ВСЕ секции PASS (parts 1–4); 0 архитектурных drift'ов;
                   инварианты I16–I31 — 13/15 PROVEN + 2/15 PARTIALLY PROVEN
                   (I20/I28, документированные deferral'ы), 0 NOT PROVEN;
                   blockers B1–B6 — все RESOLVED; acceptance A1–A15 — 14 PASS
                   + 1 PARTIAL (A15, API P9); production readiness: A COMPLETE /
                   B COMPLETE WITH PROVIDER ADAPTER DEFERRED / C PENDING;
                   ADR-043 Draft → ACCEPTED (2026-08-08); G8 CLOSED
Scope:             Секции 14–19 (idempotency matrix, events, consumers,
                   ops, observability, failure model) + drift findings +
                   test totals + вердикты (part 3); секции 29–38 (migration
                   lineage, инварианты I16–I31, blockers B1–B6, production
                   readiness A/B/C, acceptance A1–A15, ADR-043 decision,
                   G8 decision, drift closure, test totals, final verdict) (part 4)
```

## 0. Method

Документы (прочитаны полностью): ADR-043 (§1–§12, включая blocker-evidence §12),
`b5-3-conditions.md` (B5.3 review, R1–R10, B1–B6), `b5-automation-freeze.md`
(I16–I31, 8 сервисов, DDL §4, события §5, инварианты), `adr054-review.md`
(parts 1–3, ACCEPTED), `proposal.md` (B5.1), `current-state-audit.md` (B5.0),
`implementation-tracker.md` (§S1–S3).

Код (прочитан целиком): `task_orchestrator.py`, `assignment_service.py`,
`assignment_provider.py`, `reminder_service.py`, `escalation_service.py`,
`contracts.py`, `ports.py`, `policy.py`, `errors.py`, `domain/enums.py`,
`domain/primitives.py`, `repositories.py`, `infrastructure/automation/composition.py`,
`infrastructure/automation/adapters.py`, `infrastructure/automation/notification_gateway.py`,
миграции 049–052, `config.py:97`, B5-адаптеры (`sla_breach_adapter.py`,
`compliance_check_adapter.py`, `checkpoint_reminder_adapter.py` — только для
проверки границ; глубокая оценка consumer wiring — часть 2–4).

Grep-аудиты (без `.venv`): W1/I24 (write-пути в deal/workflow/sla/checkpoint/
compliance из automation-кода), I30 (`compliance.organization_profiles`),
I29 (легаси `tasks`), notification write-пути, `TaskOrchestratorService`/
`AssignmentService` инстанцирования в production.

Тесты: `PYTHONPATH=. backend/.venv/bin/python -m pytest backend/tests/unit/automation/ --asyncio-mode=auto -q` — **961 passed, 0 failed** (29.54s); фокусная сьюта part-1 (9 файлов) — **192 passed** (1.51s).

**Часть 2 (этот документ, секции 7–13):** дополнительно прочитаны полностью —
`sla/deadline.py`, `sla/scan.py` (P6a), `infrastructure/automation/sla_scan.py`,
`system_schedules.py` (P6b), `scheduler.py` (S5a–S5c), `dispatch.py` (S5c),
`leadership.py` + `infrastructure/automation/postgres_lock.py` (S5a),
`reconciliation.py` (S5b), `execution_service.py` (S6),
`recovery_service.py` (S8), `domain/execution.py`, `domain/retry_policy.py`,
`domain/failure.py`, `notification_delivery_runtime.py` (S5-модуль + ND4),
`notification_delivery_service.py` (ND2), `notification_provider.py` (ND3),
`recipient_resolution.py` (ND3), `notification_gateway.py` (S7),
`infrastructure/automation/notification_delivery_runtime.py` + `notification_providers.py`,
`models/notification.py` (052/056/057), `models/notification_delivery_attempt.py` (057),
`services/sla_service.py` (emit_breach, I19), `main.py` (P6c legacy guard),
`config.py:84–104` (feature flags), `infrastructure/automation/composition.py`
(wiring), `infrastructure/automation/repositories/job_execution_repository.py` +
`notification_delivery_repository.py` (SKIP LOCKED / org-scope), плюс
`nd1-delivery-audit.md` (граница Notification domain), `implementation-plan.md`
§P5, `implementation-tracker.md` §S5/§P6, `p6b-sla-scan-schedule.md`.

Grep-аудиты part 2: `pg_try_advisory_xact_lock` в automation-коде (0 — только
`rate_limiter.py`), naive `datetime.now()` в `services/automation/` (0),
cross-org bare-ID lookup в репозиториях (0 — все `get(org, id)` + `get_system`),
unbounded tenant-сканы (0 — LIMIT + MAX_PAGE_SIZE), `smtp|send_email|smtplib`
в automation-коде (0 — нет production-провайдеров).

**Часть 3 (этот документ, секции 14–22):** дополнительно прочитаны полностью —
`contracts.py` (outbound event payload-контракты + 17 EVENT_* констант),
`policy.py` (POLICY_REGISTRY — 6 v1-триггеров + document.ready v1=False),
consumer'ы (`sla_breach_consumer.py`, `compliance_check_consumer.py`,
`checkpoint_reminder_consumer.py` — legacy + B5 paths, per-consumer флаги),
B5-адаптеры (`sla_breach_adapter.py`, `compliance_check_adapter.py`,
`checkpoint_reminder_adapter.py` — Stage A/C, org-resolution, cross-org guard,
frozen job_key), `observability.py` (AutomationMetrics + 3 health builders,
org-less агрегаты), `execution_service.py` (§classify_failure),
`recovery_service.py` (S8 DLQ writer + recover_expired_claims),
`domain/failure.py` (FailureClassification closed set + retryable allowlist),
`primitives.py` (IdempotencyKey форматы ID1), `main.py` (consumer wiring +
EVENT_TYPES), `config.py:79–104` (feature flags), `consumer_base.py` (E12
неатомарный dedup), freeze §5/§9/§12/§13/§14, `event-contracts.md`,
`s8-consumer-audit.md` (M3 refinement, S8a–S8d), `test_consumers_coexistence.py`
(18 fleet-тестов).

Grep-аудиты part 3: `5055acf6|SYSTEM_USER_ID` (legacy consumer'ы + config +
organization/models; B5 paths — 0), automation routes в `backend/api/routes/`
(0 файлов — API P9), `scheduler_last_tick|last_tick` метрика (0 — heartbeat
только `last_run_at`), `publish|emit|register_consumer` в consumer-модулях
(AST-pinned = 0), `EVENT_*` contracts vs `main.py EVENT_TYPES` (пересечение 0 —
no recursion).

---

## 1. Reconstructed ADR-043 intent (Draft 2026-07-31 → B5.2 → B5.3 → B5.5/S1)

### 1.1 Original architectural claims (Draft, 2026-07-31)

| # | Claim (Draft) | Источник |
|---|---------------|----------|
| C1 | Automation — **7-й bounded context**; владеет 6 `automation_*` таблицами; consumer domain events + оркестратор | ADR §2.1 |
| C2 | **Task state machine**: PENDING → IN_PROGRESS → COMPLETED/FAILED; PENDING → EXPIRED/CANCELLED; терминальные состояния | ADR §2.2 |
| C3 | **Assignment живёт в Automation, не в Workflow**; TaskOrchestrator.assign_task: least-loaded → escalation chain → round-robin | ADR §2.3 |
| C4 | **SLA clock lifecycle**: SLAService владеет create/progress/breach; Automation только потребляет `sla.warning`/`sla.breached` | ADR §2.4 |
| C5 | **Domain-event triggers**: 6 inbound событий → task/reminder/escalation | ADR §2.5, Appendix A |
| C6 | **Scheduled processes**: отдельный процесс/systemd timer (позже → in-process APScheduler) | ADR §2.6 |
| C7 | **Двухуровневая идемпотентность**: job_key + `automation_job_executions` UNIQUE(job_key, attempt) | ADR §2.7 |
| C8 | **Observability**: structured logs + dead letters + metrics/alerting | ADR §2.8 |
| C9 | **Automation никогда не пишет** `deal.status`/`deal.lifecycle_stage` (I1/I2) | ADR §3 |
| C10 | Dead letter = ручное вмешательство (PENDING_REVIEW/RESOLVED/IGNORED) | ADR §2.8 |

### 1.2 Решения, которые выжили (подтверждены B5.0–B5.3, в силе сегодня)

| Решение | Freeze/ревизия | Evidence в коде |
|---------|----------------|-----------------|
| 7-й bounded context (C1) | I16, R1 | schema `automation` (миграции 049–051); пакеты `services/automation/` + `infrastructure/automation/` |
| Task state machine (C2) | freeze §4.1, I23 | `TaskStatus` (6 состояний), `TASK_TERMINAL_STATES`, CAS-переходы в `task_orchestrator.py` + репозитории |
| Assignment в Automation, не Workflow (C3) | R6, freeze §3 S2 | `AssignmentService` (S2) + `AssignmentCandidateProvider` (B5-owned), отдельные модули |
| SLA clock — SLAService владелец (C4) | R5, I19/T3 | `SLADeadlineReader` (read-only порт); `sla/deadline.py` value object; grep: 0 write-путей в deal_slas |
| Inbound trigger-таблица (C5) | freeze §5.1 | `policy.py` POLICY_REGISTRY — ровно 6 v1-триггеров + `document.ready` deferred (v1=False) |
| Идемпотентность job_key (C7) | ID1–ID7, freeze §4 | UNIQUE job_key на агрегатах (049–051), UNIQUE(job_key, attempt) (050), SUCCESS-check |
| Dead letter manual (C10) | R9, I27 | `AutomationRecoveryService` (S8), UNIQUE(job_key) (051) |
| Events через Transactional Outbox | I10 | Emitter-симы (I10) пишут в `event_outbox` в tx caller'а |
| UTC-only | I18, D2 | `require_utc_aware` (naive → UtcValidationError); `DateTime(timezone=True)` в DDL |
| org ← `deals.organization_id`, НЕ `compliance.organization_profiles` | D4, I30 | `organization_id NOT NULL` на tasks/reminders/escalations; grep `organization_profiles` → 0 |
| `document.ready` убран из v1; `entity.review_needed` добавлен | D12, freeze §5.1 | `policy.py`: document.ready v1=False; entity.review_needed → REVIEW (MEDIUM) |

### 1.3 Решения, которые изменились (ревизии B5.2/B5.3, diff D1–D15)

| # | Было (Draft) | Стало | Ревизия |
|---|--------------|-------|---------|
| D1 | «Чего нет» — всё отсутствует | §1.1a: consumer-срез реализован (3 consumer'а → notifications, APScheduler, outbox-эмиссия) | B5.2 |
| D2 | tz не определена | **UTC-семантика** всех clocks; org-local tz → v2 | B5.2 |
| D3 | Отдельный scheduler-процесс (systemd timer) | **In-process APScheduler** + persistent restore из `automation_schedules` | B5.2 |
| D4 | org из `compliance.organization_profiles` (комментарий); namespace не определён | org ← `deals.organization_id` NOT NULL; schema **`automation`** | B5.2 |
| D5 | PG enum-типы в DDL | **VARCHAR + CHECK** (закрыт B5.3) | B5.2→B5.3 |
| D8 | нет job_key-колонок на агрегатах; escalation без status | **job_key VARCHAR UNIQUE NOT NULL**; escalation status CHECK (TRIGGERED/RESOLVED/DISMISSED) | B5.3 |
| D9 | org NOT NULL | подтверждён; + политика org-less deals: **skip + audit-лог** (O2/I17) | B5.3 |
| D10 | «TIMESTAMPTZ-семантика» | канонический SLA deadline = `deal_slas.due_date` **(DATE)**; anchor = конец UTC-суток (T3/I19) | B5.3 |
| D11 | advisory lock на schedule_key + heartbeat | **per-tick transaction-scoped `pg_try_advisory_xact_lock`**; leader ≠ claiming ≠ idempotency (S1/S2) | B5.3 |
| D12 | `document.ready` → CONTEXT_REVIEW | **убран из v1**; добавлен `entity.review_needed` → REVIEW | B5.3 |
| D13 | TaskOrchestrator (assign внутри) + JobIdempotencyService + AutomationScheduler + NotificationService | **8 сервисов** (S1–S8); AssignmentService отделён; NotificationService = контракт, не сервис | B5.3 |
| D14 | API `{tasks, total, page}` | **B4-контракт** `{items, total, limit, offset}` + org-scope | B5.3 |
| D15 | Draft | Draft + **blocking conditions B1–B6**; Accepted только после закрытия + B5.5 | B5.3 |

### 1.4 Решения, чьи evidence superseded (код/DDL ушли дальше ревизий)

| Решение (Документ) | Superseded чем | Статус |
|---------------------|----------------|--------|
| ADR §2.3 Assignment Engine **внутри** TaskOrchestrator (least-loaded) | D13 (B5.3): S2 AssignmentService; детерминированный первый кандидат, НЕ least-loaded | Freeze §3/§5 (S2); код: 3 отдельных модуля |
| ADR §2.6 systemd timer | D3: in-process APScheduler + xact lock | Freeze §6 S1–S12 |
| ADR §5 DDL: PG enums, без job_key, escalation без status | D8/D5: VARCHAR+CHECK, job_key UNIQUE, status CHECK | Миграции 049–051 (фактическая DDL = freeze §4) |
| ADR §6 API `{tasks,total,page}` | D14: B4 `{items,total,limit,offset}` | Freeze §14; P9 (API) ещё backlog |
| ADR §5 DDL reminder `title/body/channel`; escalation `escalated_to_role` | Freeze §4.2/§4.3 агрегатные модели их опускают (v1 trigger path без role; шаблоны через `template_key`) | `ReminderRecord`/`EscalationRecord` без title/body/role; консистентно с freeze |
| ADR §2.2 org комментарий `compliance.organization_profiles` | D4: `deals.organization_id` NOT NULL снимок | Миграция 049; I30 |
| ADR Appendix A `SUPPORTED_EVENTS` включает `document.ready` | D12: `document.ready` → v1.5+; `entity.review_needed` вместо него | `policy.py` (document.ready v1=False) |
| ADR §2.4 «TIMESTAMPTZ-семантика» | D10: DATE-гранулярность deal_slas + end-of-UTC-day anchor | `sla/deadline.py` (SlaDeadline exclusive next-day boundary) |

### 1.5 Решения intentionally deferred (зафиксированы, не забыты)

| Решение | Куда | Документировано |
|---------|------|-----------------|
| Org-local timezone | v2 | freeze T4; ADR §2.4 |
| Least-loaded assignment / user availability | v2 | ADR §6; freeze §5; `ports.py` резервирует `UserAvailabilityReader` |
| Public API слой (tasks/reminders/escalations/dead-letters/health) | B5.4 P9 (auth-gated, E8) | freeze §14; tracker P9 |
| Consumer wiring на B5 runtime (`assign_*` production callers) | S8 (частично CLOSED; API остаётся) | tracker §S8a–d |
| `task.failed` сервисная команда | S6 (событие от S1/S6) | freeze §5.2 |
| ESCALATION task внутри `trigger_escalation` | B5.4 consumer wiring | `escalation_service.py` docstring (см. F-ES1) |
| Notification delivery-каналы | B5.6+/ND1–ND5 | freeze §2.2 N1 |
| Event-имена в `domain_events.py` | P8/B5.5 | freeze §5; contracts.py:667 |

### 1.6 Intent summary

Ядро намерения ADR-043 — «Automation как 7-й bounded context, который владеет
собственным состоянием (задачи/напоминания/эскалации/executions/DLQ/расписания)
и оркестрирует реактивные + scheduled действия, **не крадя domain ownership** у
Workflow/Deal/SLA/Compliance/Notification». Это ядро **не изменилось** за 5
ревизий: изменились механизмы (scheduler, DDL, идемпотентность, сервисная
декомпозиция, org-политика), но не границы и не принцип «Automation никогда не
пишет чужие таблицы». B5.3 добавил blocking conditions B1–B6 (ADR-043 остаётся
Draft); B1 закрыт принятием ADR-054 (частично — runtime deal-scoped, G6-swap
флагом); E1–E5 (§12) зафиксировали evidence по B1–B5 на S1.

---

## 2. Bounded-context boundary verdict — ✅ PASS (drift 0)

**Граница (freeze §2/§3, I16/I24/I27/I29/I30) против реализации:**

| Владение (freeze §2.1) | Реализация | Вердикт |
|------------------------|------------|---------|
| `automation_tasks` | миграция 049 (schema `automation`); write — ТОЛЬКО S1 (status) + S2 (assignment-поля); `SQLAlchemyAutomationTaskRepository` | ✅ |
| `automation_reminders` | миграция 049; sole writer S3 (`ReminderService`) | ✅ |
| `automation_escalations` | миграция 049; sole writer S4 (`EscalationService`) | ✅ |
| `automation_job_executions` | миграция 050; sole writer S6 | ✅ |
| `automation_dead_letters` | миграция 051; sole writer S8 | ✅ |
| `automation_schedules` | миграция 050; sole writer S5 | ✅ |

**НЕ владеет (freeze §2.2 / I24) — проверено grep'ом:**

| ❌ Не владеет | Проверка | Результат |
|---------------|----------|-----------|
| `deal.status` / `deal.lifecycle_stage` (I1/I2) | grep write-паттернов в `services/automation/` + `infrastructure/automation/` + B5-адаптерах | 0 write-совпадений (только read-only упоминания) ✅ |
| `deal_slas` (SLA owner = SLAService) | `SLADeadlineReader` — read-only порт; `sla/scan.py` read-model «Never writes deal_slas» | ✅ |
| `deal_checkpoints` / `playbook_definitions` | `WorkflowGateway` — только W2 read-only hint + W4 required_roles | ✅ |
| `compliance.*` | политика `compliance.check_failed` → задача; grep write → 0 | ✅ |
| `notifications` (delivery) | S3/S4 пишут request-строку ТОЛЬКО через `NotificationGateway.create_request` (flush-only, N1); каналы — контракт вне Automation | ✅ |
| `compliance.organization_profiles` (I30) | grep по automation-коду | **0 совпадений** ✅ |
| Легаси `tasks` (I29) | automation-импорты — только `models/automation_task`; `models/task` не импортируется | ✅ |

**Workflow Engine остаётся workflow owner:** продвижение сделки — только
`POST /deals/{id}/advance` (W3); `task.completed` НЕ вызывает transition
(проверено: `task_orchestrator.py` не импортирует DealLifecycleService, нет
advance-вызовов; docstring complete(): «Workflow effects stay in the Workflow
Engine (W3)»).

**Organization Domain владеет membership (ADR-054 ACCEPTED):** automation
потребляет только порты (`ports.py` re-export identity; `test_automation_ports_import_does_not_pull_infrastructure`
PASS — см. adr054-review §7); `build_automation_composition` НЕ инжектит
membership reader в gateway до G6 (composition.py:193–197, задокументированный
deferred, adr054-review T4).

**Automation orchestrates без кражи ownership:** каждый сервис S1–S4 пишет
только свою таблицу через свой репозиторий; foreign-table write-путей нет.

**Вердикт: ✅ PASS.** Граница 7-го контекста реализована 1:1 с freeze §2/§3:
6 таблиц в schema `automation`, sole writers, нулевые write-пути в чужие
контексты, порты-only к membership, `compliance.organization_profiles`
untouched. Архитектурных drift'ов по границе — 0.

---

## 3. TaskOrchestrator (S1) verdict — ✅ PASS

**`task_orchestrator.py` (562 стр.) против freeze §3 S1 / §4.1 / plan §5.1:**

| Аспект | Требование (freeze) | Реализация | Вердикт |
|--------|---------------------|------------|---------|
| Task creation | INSERT PENDING; org snapshot NOT NULL (I17) | `create_task`: `_org_uuid` → `SourceOrganizationMissing` при org-less; naive due_date → `UtcValidationError` (I18) | ✅ |
| Idempotency (ID5) | детерминированный job_key; дубль → существующий id | `find_by_job_key` first → возврат существующего id без 2-го события/assignment/audit; UNIQUE(job_key) backstop (049) | ✅ |
| Org scope (I28) | get/update всегда org-scoped | `get(org, task_id)`; cross-org → `AutomationNotFound` (404-семантика) | ✅ |
| Assignment integration | S2 владеет assigned_*; оркестратор НЕ пишет | `assignment_decision` optional → делегируется `AssignmentService.assign`; `CandidateUnavailable` если decision запрошен, а S2 не wired; поля assigned_to/role в событии = None от S1 | ✅ |
| Reassignment | S2 `reassign` CAS `WHERE assigned_to = :prev` | `reassign_task` (S2): CAS на `expected_assignee`; `reassigned_from` фиксируется; stale → `ConcurrencyConflict` | ✅ |
| Cancellation | PENDING/IN_PROGRESS → CANCELLED (freeze §13) | `cancel`: PENDING/IN_PROGRESS → CANCELLED; idempotent на CANCELLED; COMPLETED/FAILED/EXPIRED → `InvalidLifecycleTransition` | ✅ |
| Completion | IN_PROGRESS → COMPLETED; НЕ трогает Workflow | `complete`: CAS IN_PROGRESS→COMPLETED; workflow-эффекты остаются в Workflow Engine (W3) | ✅ |
| **CRITICAL: no auto-advance** | W3/I25: task.completed НЕ вызывает transition | нет импорта DealLifecycleService; нет advance-пути; docstring фиксирует | ✅ |
| CAS semantics (I23) | `UPDATE … WHERE id AND org AND status = :prev` в той же tx | репозиторий: CAS-переходы различают not-found / stale-status; сервис: get-then-CAS + `InvalidLifecycleTransition`/`ConcurrencyConflict` | ✅ |
| Audit/events | task.created/completed/cancelled/expired через outbox (I10) + audit | `TaskEventEmitter` (outbox, causation_id) + `AuditEntry` в одной tx; коммит/rollback — владелец сервис | ✅ |
| Manual override semantics | claim (PENDING→IN_PROGRESS), reassign, cancel, complete (freeze §13) | claim — repository-level (`repo.claim`); service Protocol S1 без claim-команды (см. F-TO2); reassign/cancel/complete — сервисные команды с CAS | ✅ |
| IN_PROGRESS → FAILED | freeze §4.1 lifecycle; `task.failed` от S1/S6 | `repo.fail()` существует; сервисная fail-команда не в frozen S1 Protocol (событие от S1/S6) | ✅ |

**Findings (TaskOrchestrator):**
- **F-TO1 ℹ️ (freeze-internal under-spec):** freeze §4.1 lifecycle-строка пишет
  «PENDING → EXPIRED/CANCELLED» без IN_PROGRESS→CANCELLED, но §13 (manual ops)
  разрешает cancel из IN_PROGRESS. Код реализует §13 (PENDING/IN_PROGRESS →
  CANCELLED). Не drift — внутренняя недо-спецификация freeze, разрешается §13.
- **F-TO2 ℹ️ (documented):** claim (PENDING→IN_PROGRESS) — repository-level
  переход; в frozen `TaskOrchestrator` Protocol claim-команды нет (API-слой P9
  backlog будет звать repo.claim). Соответствует freeze §4.1 «(claim, via repo)».

**Вердикт: ✅ PASS.** S1 реализован 1:1 с freeze §3/§4.1: create/expire/complete/
cancel с CAS, job_key-идемпотентность (ID5), org snapshot (I17), делегирование
assignment в S2, **task completion не auto-advance'ит Workflow (W3)** — ключевое
ограничение соблюдено, Workflow остаётся owner workflow progression.

---

## 4. AssignmentService (S2) verdict — ✅ PASS (против ACCEPTED ADR-054)

**`assignment_service.py` (904 стр.) + `assignment_provider.py` (407 стр.)
против freeze §3 S2 / ADR-054 §2.4/§2.9 / G0-B:**

| Требование | Реализация | Evidence | Вердикт |
|------------|-----------|----------|---------|
| OrganizationMembershipReader / AssignmentCandidateProvider / RolePoolResolver | provider композирует ТОЛЬКО порты (reader, role_pool, deal_gateway); НЕТ session/repository (I27) | `assignment_provider.py`; adr054-review §6 (17 protocol-compat PASS) | ✅ |
| Explicit membership validation | `validate_explicit_candidate` → `reader.validate_member`; строгие raise'ы | `test_active_member_returns_membership`, `test_inactive_member_raises`, `test_role_mismatch_raises_no_eligible_candidate` | ✅ |
| Cross-org protection (I17/O1) | org-scoped task lookup; deal-org snapshot валидируется; mismatch → `SourceOrganizationMismatch`, org-less → `SourceOrganizationMissing`; explicit из чужого org → `NoEligibleCandidate` | `test_org_less_deal_raises_source_org_missing`, `test_deal_org_mismatch_raises_source_org_mismatch`, `test_foreign_org_raises_no_eligible_candidate` | ✅ |
| Deterministic selection | фиксированная цепочка explicit → deal creator → role-pool → stable unassigned; pool order joined_at ASC, id ASC; pick = candidates[0]; стабильные reason-строки | `test_pool_deterministic_first`, `test_explicit_wins` / `test_explicit_rejected_falls_to_deal` / `test_deal_rejected_falls_to_role_pool` | ✅ |
| Inactive exclusion (I24) | статус-фильтр active; `InactiveMember`; pool `statuses=('active',)` | `test_inactive_creator_rejected`, `test_suspended_with_active_role_not_candidate` | ✅ |
| SYSTEM_USER_ID exclusion (I28) | `SystemUserNotAssignable`; system-source решение → stable unassigned (`system_fallback_not_assignable`); никогда assignee | `test_system_user_raises`, `test_system_user_id_explicit_raises`, `test_membership_mode_system_fallback_not_assignable` | ✅ |
| Deal-scoped fallback (G0-B, валидирует не инферит) | `resolve_deal_scoped_candidate`: `deals.created_by` проверяется через reader; capability-unavailable → `capability_unavailable` selection, НЕ raise | `test_creator_not_a_member_rejected`, `test_capability_unavailable_falls_through_not_raises` | ✅ |
| Idempotency / CAS | same-assignee → no-op (commit без события); CAS `expected_assigned_to` (None для first-assign, prev для reassign); stale → `ConcurrencyConflict` | `test_stale_caller_version_conflict`-семейство; `update_assignment` WHERE-условия | ✅ |
| Strategy flag (plan §15) | `AUTOMATION_ASSIGNMENT_STRATEGY` default `deal_scoped` (config.py:97); `membership` — G6-gated; неизвестное значение → `UnsupportedAssignmentStrategy` | `test_rollback_flag_value_no_schema_change`, `test_strategy_default_is_deal_scoped` | ✅ |

**Implemented v1 vs deferred (классификация — НЕ blocker):**

| Возможность | Статус | Документировано |
|-------------|--------|-----------------|
| Least-loaded assignment | **deferred (v2)** | ADR-054 §6 «least-loaded assignment (B5 v2)»; `ports.py:145-147` резервирует `UserAvailabilityReader`; adr054-review §15 |
| Round-robin распределение | **deferred (v2)** | ADR-043 §2.3 (Draft) → D13/freeze: детерминированный первый кандидат пула (joined_at ASC, id ASC) |
| User availability | **deferred (v2)** | ADR-054 §6; не в v1-скоупе (candidate-статусы = membership status) |
| Production composition wiring (`assign_*` callers) | **deferred (G6-runtime PARTIAL)** | tracker §S2-P2 «0 production-вызовов»; adr054-review T4; флаг `deal_scoped` до G6 |

Принятая архитектура **явно** допускает v1-деградацию (B5.3 условие B1:
«v1: deal-scoped resolution + role-pool fallback»; ADR-054 §6 deferred-список;
freeze §5 «resolver — eligibility-only, НЕ assignment policy») → это НЕ blocker.

**Вердикт: ✅ PASS.** S2 реализован 1:1 с accepted ADR-054 контрактами:
explicit-валидация членства, cross-org невозможен, детерминизм, inactive и
SYSTEM_USER_ID исключены, deal-scoped валидирует (не инферит), G0-B
capability-tolerant. Единственные отличия от Draft — суженная v1-стратегия
(детерминированный pick вместо least-loaded) и не-wired production composition —
оба явно задокументированы как deferred в ADR-054/freeze/tracker.

---

## 5. ReminderService (S3) verdict — ✅ PASS

**`reminder_service.py` (542 стр.) против freeze §3 S3 / §4.2 / plan §5.3:**

| Lifecycle-аспект | Реализация | Вердикт |
|------------------|------------|---------|
| create (schedule) | `schedule_reminder`: org required (I17), `send_at` UTC (I18), job_key UNIQUE (ID5) → дубль возвращает существующий id; **аудит-only, без outbox-события** (plan §5.3) | ✅ |
| trigger (send) | `send_reminder`: PENDING→SENT CAS; **claim = атомарный CAS** `status='PENDING' AND sent_at IS NULL` (rowcount=1 = claim acquired); + notification request + `reminder.sent` + audit в одной tx | ✅ |
| acknowledge (suppress) | `acknowledge`: PENDING→CANCELLED + `reminder.acknowledged` (freeze §13 suppress) | ✅ |
| snooze | отдельного v1-состояния нет; freeze §13 «snooze → reminder.sent (rescheduled)/лог» — маппится на acknowledge/cancel семантику (см. F-RS1) | ✅ (freeze-определение) |
| cancel | `cancel_reminder`: PENDING→CANCELLED, log-only (plan §5.3); stale > grace 24h (M8) → CANCELLED (skip, не send) | ✅ |
| obsolete | НЕ отдельное состояние; stale-reminder → CANCELLED по M8 (см. F-RS2) | ✅ (freeze-определение) |
| fail | НЕ состояние reminder; send-сбой → rollback (reminder остаётся PENDING) → retry (1м→5м→15м, R1) → DLQ (R2) через S6/S8 | ✅ |
| Retry boundary | S3 не владеет retry-циклом: send через `NotificationGateway` в tx; сбой → откат + повтор на tick; max attempts → DLQ (S6/S8) | ✅ |
| Claim token | claim-колонок в freeze §4.2 нет; CAS-переход = claim; deferred-claim (prepare/triggered split) документирован, не реализован | ✅ |
| CAS | `WHERE status='PENDING'` (+ `sent_at IS NULL` на send); SENT/CANCELLED повтор → idempotent no-op; иной статус → `InvalidLifecycleTransition` | ✅ |
| Idempotency | job_key UNIQUE на create (ID5); `reminder:send:{reminder_id}` dedup (N4); повтор send/ack/cancel vs terminal = no-op | ✅ |
| Notification request generation (N1–N4) | `NotificationRequest` с **resolved** `recipient_user_id` (никогда hardcoded, N3), `dedup_key = reminder:send:{id}`, causation/correlation (I4), `template_key`; gateway — в той же tx | ✅ |
| НЕ владеет delivery | gateway command-only (`create_request`); каналы/доставка — контракт вне Automation (B5.6+/ND); read-back статусов — существующий notifications API (E11) | ✅ |

**Findings (ReminderService):**
- **F-RS1 ℹ️ (freeze-определение):** snooze (freeze §13) не имеет выделенного
  v1-состояния — v1 lifecycle ровно PENDING → SENT/CANCELLED (§4.2). Отдельное
  «snoozed» состояние не заявлено ни ADR, ни freeze → не drift.
- **F-RS2 ℹ️ (freeze-определение):** OBSOLETE/FAILED статусов нет в frozen enum;
  stale → CANCELLED (M8), сбой → retry/DLQ (S6/S8). Соответствует freeze §4.2.

**Вердикт: ✅ PASS.** S3 реализован 1:1 с freeze §4.2: полный жизненный цикл
(schedule/send/acknowledge/cancel), CAS-как-claim без claim-колонок, job_key
идемпотентность (ID5/N4), notification-request граница (resolved recipient,
dedup, org) в одной транзакции; **ReminderService НЕ владеет notification
delivery** — только создаёт request-строку через команду.

---

## 6. EscalationService (S4) verdict — ✅ PASS

**`escalation_service.py` (504 стр.) против freeze §3 S4 / §4.3 / plan §5.4:**

| Lifecycle-аспект | Реализация | Вердикт |
|------------------|------------|---------|
| create / trigger | `trigger_escalation`: org required (I17), job_key UNIQUE (ID5) → дубль возвращает существующий id; **escalation INSERT + notification request + `escalation.triggered` + audit в одной tx** | ✅ |
| resolve | `resolve`: TRIGGERED→RESOLVED CAS; `escalation.resolved`; idempotent на RESOLVED | ✅ |
| dismiss (override) | `dismiss`: TRIGGERED→DISMISSED + `escalation.resolved(DISMISSED)` (plan §5.4 override path) | ✅ |
| cancel / obsolete / fail | **НЕ в frozen enum** (ровно TRIGGERED/RESOLVED/DISMISSED, freeze §4.3); документировано в docstring; D8 (B5.3) добавил status CHECK | ✅ (freeze-определение) |
| Retry boundary | trigger-сбой → rollback + DLQ (S6/S8, R1/R2); resolve/dismiss — пользовательские команды | ✅ |
| Claim semantics | claim-колонок нет; CAS `WHERE status='TRIGGERED'` (rowcount=1) = claim; никогда release/reacquire | ✅ |
| CAS / idempotency | как у S3: CAS + idempotent no-op vs terminal; `InvalidLifecycleTransition` | ✅ |
| Notification request (N1–N4) | `NotificationRequest` с resolved `escalated_to_user_id` (никогда hardcoded, никогда system-inference), `dedup_key` = trigger job_key, causation/correlation (I4) | ✅ |
| НЕ дублирует Workflow Engine | trigger на `sla.breached`/task expiry; НЕ пишет deal/workflow/sla/checkpoint (W1); ESCALATION task — через S1 (см. F-ES1) | ✅ |
| SLA deadline owner | escalation delay от `breached_at` (TIMESTAMPTZ из события); `deal_slas` не пишется | ✅ |

**Findings (EscalationService):**
- **F-ES1 ⚠️ (handoff в часть 2–4):** freeze §3 S4-строка заявляет tx-границу
  «escalation + ESCALATION task + notification request — одна tx». Реализация
  сервиса сознательно НЕ создаёт задачу внутри `trigger_escalation`
  (документировано в docstring: композиция S1 ломала бы one-command-one-
  transaction, т.к. `create_task` коммитит сам). На adapter-уровне (S8a
  `sla_breach_adapter`) цепочка sla.breached = S6 enqueue (ESCALATION_TRIGGER)
  + S1 `create_task` — **отдельными транзакциями**. Это задокументированный
  deferred (docstring: «task creation lands with the B5.4 consumer wiring»),
  но краш-окно между create_task-commit и escalation-execution и точную
  атомарность цепочки нужно верифицировать в части 2–4 (execution/consumers).
  НЕ дефект сервисного слоя part 1.
- **F-ES2 ℹ️ (freeze-определение):** cancel/obsolete/fail состояний эскалации
  нет (frozen enum TRIGGERED/RESOLVED/DISMISSED, D8) — отклонение от Draft-идей
  об «эскалационных цепочках» (agent→manager→admin, ADR §2.3) в пользу v1
  level-based escalation с уровнем в job_key (`escalation:{deal_id}:{stage}:{level}:{event_id}`).

**Вердикт: ✅ PASS.** S4 реализован 1:1 с freeze §4.3: trigger/resolve/dismiss
с CAS, job_key-идемпотентность, notification-request граница (resolved
recipient, dedup, org), отказ от дублирования Workflow Engine (никаких
workflow-write; эскалация — собственный агрегат + событие + notification
request). F-ES1 — задокументированный handoff для части 2–4.

---

## 7. SLA architecture / R5 verdict — ✅ PASS (implementation), R5 = CLOSED(impl) / PENDING(prod)

**`sla/deadline.py`, `sla/scan.py` (P6a), `infrastructure/automation/sla_scan.py`,
`system_schedules.py` (P6b), `main.py` (P6c) против freeze §7 T1–T6 / I19 / R5
/ B5.3 блокера B3:**

| Аспект | Требование (freeze/ADR) | Реализация | Вердикт |
|--------|-------------------------|------------|---------|
| SLAService — канонический источник дедлайнов (I19) | `deal_slas.due_date` (DATE, владелец SLAService) | `sla_service.py:84` `due_date = today + timedelta(days=sla_days)` (DATE); `:147` breach `due_date < date.today()`; scan читает `deal_slas` read-only | ✅ |
| DATE-гранулярность preserved (B3) | без TIMESTAMPTZ-дрейфа в дедлайне | `deal_slas.due_date` — DATE-колонка; `SlaDeadline` оборачивает `date` | ✅ |
| I19 end-of-UTC-day централизован (T3) | ОДНА реализация границы | `SlaDeadline`: `next_day_start_utc` (exclusive next-day 00:00Z), `end_of_day_utc` = −1 µs, `is_breached(now) = now >= next_day_start_utc`, `reminder_send_at = anchor − offset`; `RuntimeSlaDeadlineAdapter` — единственный runtime-импл; scan: reader фильтрует `due_date < before` (before = UTC-дата now) + defense-in-depth `SlaDeadline.is_breached` | ✅ |
| `sla_overdue_scan` — каноническая периодика (P6b/R5) | canonical `automation_schedules` row; без partial enablement | `system_schedules.py`: ключ `sla_overdue_scan`, INTERVAL 900 s (легаси cron-интент, не выдуман), handler-allowlist; dependency matrix (7 hard deps) — bootstrap активирует row ТОЛЬКО при полной матрице; `next_run_at` пишется только при создании | ✅ |
| Scan bounded + keyset | ограниченные батчи, детерминированный курсор | batch 500, max 10 батчей/execution (backlog остаётся на следующий scan); keyset `(due_date, sla_id)` ASC; reader `LIMIT` | ✅ |
| Per-item failure isolation | одна плохая строка не роняет scan | malformed rows → skipped + counted (reader); per-SLA `emit_breach` try/except → propagate (S6 `classify_failure` → retryable TRANSIENT_DATABASE); handler-итог — через S6 outcome | ✅ |
| Idempotency key детерминированный | deadline-inclusive occurrence | `IdempotencyKey.sla_breach_occurrence(deal_id, sla_type, due_date)` — смена дедлайна = НОВЫЙ occurrence (тест `test_sla_breach_occurrence_deadline_change_new_key`); статус-CAS в `SLAService.emit_breach` — anchor «at most once per SLA lifetime» | ✅ |
| Org-less deals skip + audit (O2/I17) | frozen имя `automation_skip_no_org` | scan: `deal.organization_id is None` → skip + audit `AUDIT_SKIP_NO_ORG` (`automation_skip_no_org`), no work | ✅ |
| S5 leader → durable occurrence → S6 → SLA handler = runtime chain | freeze M5 «real triggers» | `automation_schedules` row → S5b reconciler (local job, allowlisted handler) → APScheduler fire → `SlaOverdueScanDispatcher` (persist occurrence via `create_attempt`, ID2; anchor advance M8 `max(persisted, now)+interval`) → `ExecutionDispatchLoop` claim (SKIP LOCKED, lease) → `execute_claimed_work` → `handler_instances[WorkType.SLA_OVERDUE_SCAN]` (composition.py:262) → `SLAOverdueScanHandler` → `SLAServiceBreachEmitter` → `SLAService.emit_breach` (CAS pending/active/warning→breached + `sla.breached` outbox) | ✅ |
| Legacy `sla-overdue-checker` retired/guarded (P6c) | dual-scan guard; дефолт inert | `main.py` `legacy_sla_checker_registration_enabled`: регистрация ТОЛЬКО при legacy ON + scan OFF; AST-тест пиннит `if`-guard; `test_legacy_sla_checker_retirement.py` (регистрации нет в `_TASK_REGISTRY`) | ✅ |
| R5 классификация | implementation vs enablement | **implementation CLOSED** (P6a/P6b/P6c код + тесты, tracker §P6) / **production enablement PENDING** (все флаги OFF дефолт: `AUTOMATION_SLA_SCAN_ENABLED`, `AUTOMATION_SCHEDULER_*`, `AUTOMATION_CLAIMING/EXECUTION/RECOVERY_ENABLED`; активация — полная dependency matrix, gate G5) | ✅ (классификация) |

**Findings (SLA/R5):**
- **F-SLA1 ℹ️ (owner-side, документированный Known Issue):**
  `SLAService.create_sla` использует `date.today()` (server-local date) для
  DATE-дедлайна — это владелец (B3), НЕ automation-код; scan интерпретирует
  DATE через UTC-границу (`next_day_start_utc`). Граничное окно суток —
  документированный Known Issue (freeze T4 «ложные breach-окна на границе
  суток»), не автоматизационный drift.

**Вердикт: ✅ PASS (implementation).** I19-граница реализована ровно один раз
(`SlaDeadline`), scan — bounded + keyset + per-item isolation, org-less skip +
audit (O2), occurrence key детерминированный и deadline-inclusive, реальная
runtime-цепочка S5→S6→handler→`SLAService.emit_breach` собрана в composition.
**R5 классифицирован отдельно: implementation CLOSED / production enablement
PENDING (gate G5)** — НЕ blocker; временная митигация SystemJob API (freeze
§16 R5) остаётся до G5.

---

## 8. Scheduler architecture (S5) verdict — ✅ PASS (1 drift-находка по формулировке freeze S1)

**`scheduler.py`, `dispatch.py`, `leadership.py`, `postgres_lock.py`,
`reconciliation.py` против freeze §6 S1–S12 / I20–I21 / §17:**

| Аспект | Требование | Реализация | Вердикт |
|--------|-----------|------------|---------|
| AsyncIOScheduler, UTC | freeze R3/R4; APScheduler in-process | `reconciliation.py` `SchedulerPolicy`: `AsyncIOScheduler`, `timezone=utc`, `misfire_grace_time=300`, `coalesce=True`, `max_instances=1`; внутренние jobs `automation:internal:dispatch/recovery` с `IntervalTrigger(timezone=policy.timezone)` | ✅ |
| Advisory-lock leader election | freeze S1/I20a (см. F-SCH1) | `leadership.py` + `postgres_lock.py`: **session-level** `pg_try_advisory_lock` на **dedicated long-lived connection** (NullPool — никогда request pool); **FNV-1a 64-bit** ключ `advisory_lock_key(database_name)` (детерминирован, db-scoped, 63-bit positive); state machine starting→acquiring→leader/follower→degraded→stopping→stopped; connection-loss → leadership False **в том же tick**; bounded reconnect backoff (storm guard); contention ≠ failure | ⚠️ см. F-SCH1 |
| Canonical `automation_schedules`, reconciliation (S3/I21a) | таблица — источник истины; restore при старте | `ScheduleReconciler`: полный active set (paged), детерминированные local job id `automation:schedule:system:{key}`, add/update/remove, reject не-allowlisted handler/битого trigger; `next_run_at` reconciler НЕ пишет (tick владеет M8); **system-only** (O6, org-колонки нет); restore = первый reconcile на leadership | ✅ |
| Bounded dispatch (S5c) | один tick = один bounded batch | `ExecutionDispatchLoop.run_once`: leader re-verify → S6 matrix (claiming AND execution) → `claim_due` (SKIP LOCKED, lease, batch 50 clamped) → execute bounded; per-item errors isolated (never abort cycle); no loop/sleep в callback | ✅ |
| Recovery loop (S5c) | bounded; никогда inline | `ExpiredClaimRecoveryLoop.run_once`: leader + `automation.recovery` → `recover_expired_claims(batch)` → attempt+1 (R1) / ABANDONED+DLQ; recovered rows → следующий dispatch cycle | ✅ |
| max_instances=1, coalesce/misfire (S11/S12) | no self-overlap; coalesce 1 catch-up | policy: max_instances=1, coalesce=True, misfire 300 s (SystemJob-совместимость; correctness НЕ зависит — scan-based, S12); docstring фиксирует | ✅ |
| Restart safety (S6–S9) | deploy = migrate → restart; graceful shutdown; crash-safe | `release()`: stop reconcile loop → `scheduler.shutdown(wait=False)` (in-flight abandoned; next boot restore idempotent) → election stop (explicit unlock); crash mid-tick → tx rollback (lock + CAS) → следующий tick; crash после commit → terminal (ID3); DB disconnect → лог + leadership False → alert | ✅ |
| Rolling deploy / split-brain (S10) | два процесса одновременно | только leader тикает; overlap (оба «лидера») → **durable claiming CAS = final protection** (tracker §S5 тест `test_split_brain_both_leaders_durable_claim_is_final_protection`) | ✅ (через claiming; см. F-SCH1) |
| **Leader ≠ claiming ≠ idempotency** (S2/I20b) | 3 независимых гарантии | явно разделены: leadership (session lock, S5a) → claiming (CAS/SKIP LOCKED, I23) → idempotency (job_key ID2/ID3); каждый цикл re-verify `is_leader` (никогда stale in-memory flag) | ✅ |

**Findings (Scheduler):**
- **F-SCH1 ⚠️ (freeze-text drift, документированное отклонение):** freeze §6 S1
  (`pg_try_advisory_xact_lock` per-tick, transaction-scoped, «не-победитель
  пропускает tick») и §17 («Persistent leader с heartbeat (pg_try_advisory_lock
  session-level) — **отклонена**») предписывают per-tick xact lock; реализация
  (S5a, tracker §S5) использует **session-level** `pg_try_advisory_lock` на
  dedicated connection. При этом docstring'и `postgres_lock.py:17` /
  `leadership.py:22` заявляют, что «per-tick `pg_try_advisory_xact_lock` из
  freeze S1 остаётся отдельным слоем» — **этот слой в automation-коде НЕ
  существует** (grep: `pg_try_advisory_xact_lock` только в `rate_limiter.py`).
  Гарантии переосмыслены: единственный leader + S6 durable claiming CAS
  (split-brain тест) + PG auto-release session lock при обрыве соединения
  (crash-safe); failover-окно ограничено `retry_interval` (5 s) + backoff.
  Это документированное отклонение от текста freeze (требует freeze-update на
  G8) и устаревший комментарий в коде. **НЕ blocker** — слои claiming и
  idempotency (2/3) без изменений, безопасность дублей на них и держится.

**Вердикт: ✅ PASS** (с F-SCH1 ⚠️ как документированным отклонением формулировки
freeze). APScheduler+UTC, canonical restore (I21a), bounded dispatch/recovery,
max_instances/coalesce/misfire, restart-safety, split-brain через claiming —
всё реализовано; три независимые гарантии (leader ≠ claiming ≠ idempotency)
соблюдены явно.

---

## 9. Durable execution (S6) verdict — ✅ PASS

**`execution_service.py` (1103 стр.), `recovery_service.py`, `domain/execution.py`,
`domain/retry_policy.py`, `domain/failure.py`, `job_execution_repository.py`
против freeze §4.4 / I22–I23 / §12 R1–R5 / plan §7.2:**

| Аспект | Требование | Реализация | Вердикт |
|--------|-----------|------------|---------|
| `claim_due_work` SKIP LOCKED | durable batch claim | `claim_due_work`: eligible scan (PENDING/RETRYABLE_FAILED, due, lease absent/expired) `SELECT…FOR UPDATE SKIP LOCKED`, детерминированный order (`next_attempt_at ASC, id ASC`), bounded (clamped `MAX_PAGE_SIZE`); per-row CAS → CLAIMED + token + lease; flush + **COMMIT** (lease, не tx) | ✅ |
| Lease/claim token, CAS | token — proof; CAS на ack | uuid4 `claim_token` (UNIQUE); `mark_running` CAS (status+token+claimed_by); lost CAS → read-back: same token + terminal → idempotent ack (no write); foreign token → CONFLICT; missing → NOT_FOUND | ✅ |
| Tx A claim, handler вне tx, Tx B ack | никаких долгих tx во время handler | Tx A: `mark_running` (CAS + `execution.started` + audit, commit) → **ID3 SUCCESS-check** (prior SUCCESS → no-op, handler не запускается) → handler ВНЕ любой execution tx → Tx B: `finalize` + событие + audit (commit; retry: history row `next_attempt_at=NULL` + attempt+1 PENDING в той же tx) | ✅ |
| Expired claim recovery | lease expiry → retry queue | `recover_expired_claims`: bounded batch, `FOR UPDATE SKIP LOCKED`, per-row CAS (`status IN (CLAIMED,RUNNING) AND lease expired`) → attempt+1 (R1 backoff) или ABANDONED + DLQ в той же tx; lost CAS → skip; никогда inline handler | ✅ |
| Retry policy (R1) | max 3; 1м→5м→15м | `RetryPolicy`: max_attempts=3, base 60 s ×5 capped 900 s (1/5/15), deterministic jitter (FNV-1a seed); `should_retry` = attempts_left AND classification allowlisted; exhausted/не-allowlisted → permanent path | ✅ |
| Failure classification | стабильные классы; не всё retryable | `classify_failure`: `HandlerFailure.classification`, AutomationError-коды, DB module-name → TRANSIENT_DATABASE, TimeoutError/ConnectionError; UNKNOWN = poison; allowlist 5 retryable-классов | ✅ |
| DLQ (R2/ID7) | poison → `automation_dead_letters` PENDING_REVIEW | `DeadLetterWriter` seam → `AutomationRecoveryService.move_to_dead_letter` в той же tx, lookup-first + UNIQUE(job_key), `DuplicateCommand` → re-lookup; recovery-exhausted → ABANDONED + DLQ | ✅ |
| Idempotency (ID2/ID3/ID5) | UNIQUE(job_key, attempt); SUCCESS-check; create-first | UNIQUE(job_key, attempt) (055); `find_success` → no-op success без handler; `create_attempt` lookup-first (стабильный дубликат) | ✅ |
| Bounded work | нет бесконечных циклов | claim batch ≤ MAX_PAGE_SIZE; dispatch per-item isolation (одна ошибка ≠ abort цикла); один run_once = один batch | ✅ |
| Execution states + terminal | полный lifecycle | `ExecutionAttemptStatus`: PENDING→CLAIMED→RUNNING→SUCCEEDED / RETRYABLE_FAILED (history, never re-claimable) / PERMANENTLY_FAILED / DEAD_LETTERED / ABANDONED (055); терминальные — SUCCEEDED, PERMANENTLY_FAILED, ABANDONED, DEAD_LETTERED | ✅ |
| Dead-letter durable + recovery defined | DLQ строка durable; recovery = manual | DLQ row durable в tx poison-ack; `execution.permanently_failed`/`dead_letter.created`/audit в той же tx; recovery: resolve RETRY/IGNORE (R4, API backlog P9), CAS-идемпотентен | ✅ |

**Вердикт: ✅ PASS.** Durable claiming (SKIP LOCKED + lease), claim-token CAS,
Tx A/handler/Tx B границы, expired-claim recovery, R1-политика (1/5/15, max 3),
стабильная классификация с poison-путем (R2), DLQ в той же tx (UNIQUE job_key),
ID2/ID3-идемпотентность — реализованы 1:1 с freeze. Документированное failure
window (aggregate committed, ack lost) покрывается at-least-once + идемпотентностью
владельца-сервиса.

---

## 10. NotificationRequest boundary (S7) verdict — ✅ PASS

**`notification_gateway.py` (S7 N1 writer), `notification_delivery_service.py` (ND2),
`models/notification.py` (052/056/057), миграция 056 против freeze §11 N1–N5 /
nd1-delivery-audit.md:**

| Аспект | Требование | Реализация | Вердикт |
|--------|-----------|------------|---------|
| Automation владеет созданием request как следствие automation actions | N1: Automation создаёт request-строку | S3 `send_reminder` / S4 `trigger_escalation` создают `NotificationRequest` через `NotificationGateway.create_request` в той же tx, что и агрегатный переход (part 1 evidence); gateway — command-only writer | ✅ |
| Notification domain владеет: persistence, provider abstraction, attempts, retry policy, delivery state | контракт, B5.6+/ND | ND2 `NotificationDeliveryService` + `notification_delivery_attempts` (057, дочерняя таблица — решение B); ND3 provider contract; ND4 runtime; delivery retry policy — Notification-owned (ND1 §8.4: max 3, 60/300/900, deterministic jitter) | ✅ |
| НЕТ retry ownership duplication | Automation retry ≠ Notification delivery retry | nd1-delivery-audit A6: delivery retry в Notification domain, **отдельно от S6** (S6 — retry триггерного выполнения); S6 execution attempts vs ND delivery attempts — разные таблицы/политики | ✅ |
| Org mandatory, org-namespaced dedup (I5/I17/N4) | request без org невозможен | gateway: `organization_id is None` → `SourceOrganizationMissing`; хранимый dedup_key **org-namespaced** (`{org}:{dedup_key}`) — cross-org collision невозможен по построению; partial UNIQUE backstop (056) | ✅ |
| Recipient resolved, не hardcoded (N3/D4) | resolved user_id; SYSTEM_USER_ID никогда | `user_id` = resolved recipient при создании; `SYSTEM_USER_ID` → `InvalidActorIdentity` (I28/ADR-054 §2.9); membership backstop при wired reader (G0-B pass-through); destinations — только через contact reader (`recipient_resolution.py`), никогда hardcoded | ✅ |
| Atomic task/reminder/escalation → notification request | одна tx | S3/S4: агрегат + request + outbox событие + audit в одной tx; gateway flush-only (никогда сам не коммитит) — атомарность видима в БД (S3 integration battery) | ✅ |
| Cancellation propagation | cancelled никогда deliverable | `NotificationDeliveryService.cancel_notification`: CAS from requested/retryable_failed → cancelled; `notification.cancelled` outbox; без нового request доставка невозможна (ND1 §12.1) | ✅ |
| Durable delivery claiming, delivery idempotency | claim + dedup на уровне доставки | `claim_due_notifications` (SKIP LOCKED, **provenance-routed** — только automation-originated rows, legacy E11 не трогаем), UNIQUE(notification_id, attempt_number) backstop, `ON CONFLICT DO NOTHING`; ack CAS (claim_token + org); `provider_idempotency_key = notification:{id}` — стабильный на все попытки | ✅ |
| Uncertainty window documented | accepted-then-crash окно | `execute_due_notifications` docstring (948–956): провайдер без поддержки ключей + crash после accept → возможна повторная доставка (runtime не видит первый accept) — документировано | ✅ |

**Вердикт: ✅ PASS.** S7-граница 1:1 с freeze N1–N5: Automation — только
request-интент (flush-only команда), Notification — persistence/delivery/retry/
state; org обязателен + org-namespaced dedup; recipient resolved; атомарность
создания; cancellation propagation; durable claiming + idempotency; uncertainty
window зафиксирован. Retry-ownership дублирования нет (A6).

---

## 11. Provider delivery runtime boundary (ND3) verdict — ✅ PASS (production delivery НЕ complete)

**`notification_provider.py` (ND3 contract), `notification_providers.py` (stub),
`notification_delivery_service.py` (ND2 executor), ND4 runtime против nd1-delivery-audit.md
§5/§6/§10, freeze N1:**

| Аспект | Требование | Реализация | Вердикт |
|--------|-----------|------------|---------|
| `NotificationProvider` Protocol существует | порт-абстракция | `notification_provider.py`: `NotificationProvider` (provider_type, `send → ProviderResult`), `ProviderResult` — единственная граница (accepted/sent/delivered/retryable/permanent флаги; provider-specific объекты/исключения не покидают адаптер), `ProviderMessage`/`DeliveryContext`, `NotificationProviderRegistry` (1 channel ≤ 1 provider) | ✅ |
| StubNotificationProvider явно NON-PRODUCTION | тест/дев-адаптер | `notification_providers.py`: «⚠️ NOT PRODUCTION CODE — test/dev adapter only»; детерминированный fake (без сети/wall clock), idempotency-леджер (повторный ключ → оригинальный message_id без новой отправки), поведения SUCCESS/DELAYED/TIMEOUT/RETRYABLE/PERMANENT/ACCEPTED_THEN_CRASH | ✅ |
| Delivery runtime provider-independent | runtime не знает провайдеров | loops (`NotificationDeliveryDispatchLoop`/`RecoveryLoop`) **никогда не зовут provider напрямую** и не эмитят события — делегируют в service (ND3 boundary); service: registry/contact/template — optional deps; `not_wired` → explicit результат (ничего не клеймится, не silent drop) | ✅ |
| Provider adapter replaceable без изменения Automation domain logic | подмена через конфигурацию | provider = порт; адаптеры — infra; подключение реального провайдера — конфигурация registry (ND5+), не код Automation; S3/S4 видят только `create_request` | ✅ |
| Production enablement требует отдельный rollout gate | G6/G7 | `NOTIFICATION_DELIVERY_*` флаги OFF дефолт; ND4 hard-dep matrix (scheduler stack + delivery/claiming/recovery); gate G6/G7 OPEN; `build_notification_delivery_runtime` принимает registry/contact reader optional — без них `not_wired` | ✅ |
| НЕ маркировать provider production delivery как complete | 0 production-провайдеров | grep `smtp|send_email|smtplib` в automation-коде → **0**; docs: «production delivery gate (G6/G7) stays OPEN»; stub никогда не wire-ится в prod | ✅ |

**Закрытие F-BC2 (part 1 handoff):** `nd1-delivery-audit.md:316` фиксирует
«`backend/services/automation/...` — НЕТ: это Notification domain, новый модуль» —
физическое размещение ND-runtime под automation-пакетами **документировано** как
Notification domain (не Automation), разделяющее scheduler/leadership
инфраструктуру (shared `LeaderElection`, один leader на automation domain).
Документированное решение — не drift владения; на freeze-update (G8) стоит
уточнить §2.2 формулировку «вне Automation» с оговоркой про физический layout.

**Вердикт: ✅ PASS.** Контракт существует, stub явно NON-PRODUCTION, runtime
provider-independent, замена адаптера — конфигурация, production enablement —
отдельный gate (G6/G7). **Production delivery НЕ маркируется complete**: 0
провайдеров, флаги OFF, gate OPEN.

---

## 12. Organization isolation (весь B5 path) verdict — ✅ PASS

**Вся цепочка event → aggregate → assignment → schedule/job → execution →
notification request → delivery против freeze §8 O1–O6 / I17 / I28:**

| Аспект | Требование | Реализация | Вердикт |
|--------|-----------|------------|---------|
| org_id propagation на каждом tenant-owned boundary | O1/I17 | события несут org (I5); агрегаты `organization_id NOT NULL` (049); assignment org-scoped (S2, part 1); execution rows несут `work.organization_id` (055, org-scoped когда job org-scoped); notification request org mandatory; delivery attempts — org snapshot + org-scoped scans/acks | ✅ |
| `deals.organization_id` nullable → automation агрегаты требуют explicit org | снимок, не join (O1/I17) | DDL 049 NOT NULL; репозитории `get(org, id)` org-scoped, cross-org → not-found (I28); org-less create → `MissingOrganization` | ✅ |
| Org-less deal → skip + audit (O2) | `automation_skip_no_org` | scan: org-less deal → skip + audit (см. §7); S1 create: `SourceOrganizationMissing` (part 1) | ✅ |
| System schedules org=NULL (O6) | системные расписания без org | `automation_schedules` БЕЗ org-колонки; reconciler system-only; будущий tenant-scope — отдельный repo path (`list_tenant`) + отдельный job-id namespace (`automation:schedule:tenant:{org}:{key}`) | ✅ |
| System jobs не случайно tenant jobs (O6) | system-wide work без org | `WorkType.SCHEDULE_FIRE`/`SLA_OVERDUE_SCAN`: `organization_id=None`; handler отклоняет org-scoped scan work (`SLA_SCAN_WORK_WITH_ORG` → ORGANIZATION_MISMATCH) | ✅ |
| Notifications несут org_id (N2/M7) | additive nullable org | `notifications.organization_id` (052, additive, nullable для легаси); automation-запросы ТРЕБУЮТ org (gateway); org-namespaced dedup | ✅ |
| Cross-org lookup по bare primary ID = **blocker** | запрещён (I28) | **НЕ НАЙДЕН**: все repo `get()` org-scoped (`get(organization_id, id)`); system rows — только через `get_system`; `find_by_job_key` (DLQ) — global по UNIQUE job_key (глобально уникален, не cross-org exposure) | ✅ (отсутствует) |
| Unbounded tenant lookup в production mutation/read path = **blocker** | bounded scans | **НЕ НАЙДЕН**: claim-сканы bounded (LIMIT + MAX_PAGE_SIZE clamp, deterministic order), system-worker scope; reconciliation paged; health snapshot org-less (counts only, I28) | ✅ (отсутствует) |

**Вердикт: ✅ PASS.** Оба потенциальных blocker-паттерна (cross-org bare-ID
lookup, unbounded tenant lookup) **отсутствуют** в коде; org-propagated на каждом
tenant-owned boundary; system schedules/system jobs — явно O6; notification
requests несут org с обязательной проверкой.

---

## 13. UTC/timezone semantics verdict — ✅ PASS

**Против freeze §7 T1–T6 / I18 / D2 (B5.2):**

| Аспект | Требование | Реализация | Вердикт |
|--------|-----------|------------|---------|
| Internal timestamps UTC-aware (I18/T1) | TIMESTAMPTZ; aware UTC | `DateTime(timezone=True)` в 049–057; `require_utc_aware` на всех value boundaries (primitives, `ExecutionWork.scheduled_for`, ScheduleRecord, claims); `UTCClock` default | ✅ |
| Naive rejected (I18) | naive → ошибка | `require_utc_aware` → `UtcValidationError`; тесты: `test_primitives.test_naive_rejected`, `test_deadline`, `test_sla_overdue_scan.test_naive_clock_rejected`, `test_execution_work` | ✅ |
| Org-local timezone = presentation/input concern (T4/D2) | v2, вне B5 | «org-local end of business day» — будущий path в `RuntimeSlaDeadlineAdapter` (deadline.py:80–81), никогда в сервисах | ✅ |
| v1 scheduling UTC | все clocks UTC | `SchedulerPolicy.timezone=utc`; `IntervalTrigger(timezone=…)`; occurrence key — compact UTC (`strftime %Y%m%dT%H%M%SZ` после `astimezone(utc)`) | ✅ |
| SLA DATE через I19 (T3) | anchor end-of-UTC-day | `SlaDeadline.next_day_start_utc` (exclusive next-day boundary); `reminder_send_at = anchor − offset`; escalation delay от `breached_at` (TIMESTAMPTZ события) | ✅ |
| Нет implicit server-local tz dependence | automation не зависит от tz сервера | grep naive `datetime.now()` в `services/automation/` → **0** (все — `datetime.now(timezone.utc)`); clock injection (T5) | ✅ |
| APScheduler UTC | policy UTC | timezone=utc на всех trigger'ах reconciler'а и internal jobs (S5c/ND4) | ✅ |
| Misfire/coalesce documented (M8/S11/S12) | политика зафиксирована | `SchedulerPolicy` + docstring: misfire 300 s (SystemJob-совместимость; correctness НЕ зависит — scan-based), coalesce=True (1 catch-up run), max_instances=1 | ✅ |

**Findings (UTC):**
- **F-UTC1 ℹ️ (owner-side, документированный Known Issue):** см. F-SLA1 —
  `SLAService.create_sla` (B3, владелец) вычисляет DATE `date.today()`
  (server-local), scan интерпретирует через UTC-границу; Known Issue freeze T4.

**Вердикт: ✅ PASS.** UTC-only соблюдён: naive rejected на границах, 0 naive
`datetime.now()` в automation-коде, org-local tz = v2, SLA DATE через
единственную I19-границу, APScheduler UTC, misfire/coalesce задокументированы.

---

## 14. Idempotency matrix (полная) verdict — ✅ PASS (layered; duplicate ownership 0)

**Против freeze §9 ID1–ID7 / I22, contracts.py, адаптеров, S6/S8, S7/ND:**

| # | Операция | Ключ (job_key / dedup) | Owner | Persistence (UNIQUE) | Tx boundary | Retry | Uncertainty window | Recovery |
|---|----------|------------------------|-------|----------------------|-------------|-------|--------------------|----------|
| 1 | Task creation (S1 `create_task`) | `task:{task_type}:{deal_id}:{stage}:{trigger_event_id}` (ID1) | S1 | `automation_tasks.job_key` UNIQUE (049, ID5) | create_task — своя tx (adapter-док: «TaskOrchestrator commits its own tx») | дубль job_key → возврат существующего id, без 2-го события/assignment/audit | нет (create идемпотентен по построению) | повторный create = тот же id (ID5) |
| 2 | Assignment (S2 `assign`/`reassign`) | отдельного job_key нет; CAS `expected_assigned_to` (None first-assign / prev reassign) | S2 | assigned_* поля на tasks; CAS WHERE | assignment + `task.assigned` одна tx | stale → `ConcurrencyConflict` → caller retry | assign закоммичен + событие потеряно → повторный assign CAS fail → read-back | ручной reassign |
| 3 | Reminder creation (S3 `schedule_reminder`) | `reminder:{type}:{deal_id}:{stage}:{event_id}`; checkpoint path `checkpoint:{checkpoint_id}:1:v1` | S3 | UNIQUE job_key (049, ID5) | S3 своя tx; аудит-only, без outbox-события на create (plan §5.3) | дубль → существующий id | нет | повторный schedule = тот же id |
| 4 | Reminder trigger (S3 `send_reminder`) | CAS `status='PENDING' AND sent_at IS NULL` (rowcount=1 = claim); N4 dedup `reminder:send:{reminder_id}` | S3 (+ S6 execution claim) | PENDING→SENT CAS; request dedup | reminder + NotificationRequest + `reminder.sent` + audit одна tx | send-сбой → rollback (PENDING) → S6 retry 1/5/15 → DLQ | reminder SENT коммичен, ack потерян → повторный send CAS fail → idempotent no-op | S8 expired-claim recovery |
| 5 | Escalation creation (S4 `trigger_escalation`) | `escalation:{deal_id}:{stage}:{level}:{event_id}` (ID1) = также N4 dedup_key | S4 | UNIQUE job_key (049, ID5) | escalation + NotificationRequest + `escalation.triggered` + audit одна tx (ESCALATION task — вне, см. F-ES1/§16) | дубль → существующий id; повторный trigger никогда не дублирует request (N4) | нет (request атомарен с escalation) | повторный trigger = тот же id |
| 6 | Escalation trigger (S6 execution `ESCALATION_TRIGGER`) | escalation job_key (S6 attempt) | S6 (через `EscalationExecutionHandler` → S4) | UNIQUE(job_key, attempt) (050/055, ID2); UNIQUE claim_token | Tx A claim → handler вне tx → Tx B finalize | R1 backoff; max 3 | claim коммичен, handler не завершён → lease → recovery | S8 attempt+1 / ABANDONED+DLQ |
| 7 | Execution claim (S6 `claim_due`) | per-row CAS PENDING→CLAIMED + claim_token uuid4 UNIQUE | S6 | lease + token; SKIP LOCKED | claim tx commit (lease, не tx) | worker crash → lease expiry → recovery | claim коммичен, crash до handler | S8 recover (attempt+1 R1) |
| 8 | Execution ack (S6 finalize) | CAS status+token+claimed_by; ID3 SUCCESS-check | S6 | terminal/history rows | Tx B: finalize + событие + audit (commit) | lost ack → at-least-once повтор → ID3 no-op / owner-service idempotency | документирован (aggregate committed, ack lost) | ID3 + владелец-сервис |
| 9 | Execution retry (S6) | attempt+1 PENDING row; история RETRYABLE_FAILED (`next_attempt_at=NULL` — never re-claimable) | S6 | UNIQUE(job_key, attempt) | retry row + история + `execution.retry_scheduled` + audit одна tx | R1: 1м→5м→15м, max 3, deterministic jitter (FNV-1a) | — | recovery exhausted → ABANDONED + DLQ |
| 10 | SLA breach (scan/event) | событие: consumer job_key (event_id); scan: `sla_breach_occurrence(deal_id, sla_type, due_date)` (deadline-inclusive); `sla:breach:{sla_id}` (consumer-level) | SLAService (`emit_breach` CAS — anchor at-most-once) | `SLAService.emit_breach` CAS pending/active/warning→breached | outbox `sla.breached` в tx emit_breach | повторный scan/событие → CAS fail (уже breached) | — | skip (уже эмитировано) |
| 11 | Notification request (S7 `create_request`) | хранимый dedup_key, **org-namespaced** `{org}:{dedup_key}` (N4) | S7 gateway | partial UNIQUE (056) | flush-only в tx caller'а (никогда сам не коммитит) | повторный request → существующий id (N4) | — | повтор = тот же id |
| 12 | Notification delivery (ND2) | `provider_idempotency_key = notification:{id}` (стабилен на все попытки); UNIQUE(notification_id, attempt_number) | ND2 service | ON CONFLICT DO NOTHING; attempt rows (057) | claim (SKIP LOCKED, CAS token+org) → send → ack | ND policy: max 3, 60/300/900 | провайдер без idempotency keys + crash после accept → возможна повторная доставка (документировано, docstring 948–956) | ND recovery loop (re-claim) |
| 13 | Dead-letter creation (S8 `move_to_dead_letter`) | UNIQUE(job_key) (051, ID7) | S8 | lookup-first + insert-ignore; `DuplicateCommand` → re-lookup | flush-only в tx poison-ack (PERMANENTLY_FAILED + DLQ атомарно) | повторный permanent ack → существующий id | — | resolve RETRY → `execute_job` attempt+1 (R4, manual) |
| 14 | Recovery (S8 `recover_expired_claims`) | per-row CAS (status IN (CLAIMED,RUNNING) AND lease expired) | S8 | bounded batch FOR UPDATE SKIP LOCKED | recovery tx: finalize stale + attempt+1 / ABANDONED+DLQ одна tx | lost CAS → skip (counted) | — | след. цикл recovery |

**Duplicate ownership — 0.** Слои владеют разными уровнями, не дублируя друг друга:
- **Layered (не дублированный):** BaseConsumer dedup (E12, неатомарный) → deterministic job_key (ID5) → UNIQUE backstop (ID2/ID5/ID7) → S6 execution idempotency (ID3, SUCCESS-check) → owner-service CAS. Каждая операция имеет ровно одного владельца ключа.
- **S3/S4 пишут NotificationRequest через единый gateway (single writer);** dedup-ключи различны (`reminder:send:{id}` vs trigger job_key) — пересечений нет.
- **SLA breach — две точки входа (событие vs scan) с разными occurrence-ключами,** но единый anchor — CAS в `SLAService.emit_breach` (at most once per SLA lifetime); dual-path дублей невозможен.
- **Retry ownership:** S6 (execution) ≠ ND (delivery) — разные таблицы/политики (A6, part 2 §10).
- **Missing guarantees:** E12 неатомарный dedup-чек (check→process→mark) компенсирован job_key/UNIQUE слоями (документировано, freeze ID6); checkpoint reminder occurrence фиксирован «1» (ровно один reminder на checkpoint — v1-ограничение, версионный bump при изменении политики).

---

## 15. Event contracts verdict — ✅ PASS (payload org verified; контракты не модифицированы)

**B5 event inventory (против freeze §5, contracts.py, event-contracts.md, policy.py):**

| Event | Producer | Consumer (wired) | Version | org_id | Entity id | correlation/causation | Idempotency | Outbox |
|-------|----------|------------------|:------:|--------|-----------|----------------------|-------------|:------:|
| `sla.breached` | SLAService (sla_service.py:243) | SLABreachConsumer (legacy + B5) | v1 | payload nullable → адаптер explicit resolve; org-less → skip+audit | deal_id (aggregate_id) | metadata correlation_id (I4); causation → trigger_event_id | BaseConsumer + job_key `escalation:{...}:{event_id}` / task key | I10 |
| `sla.warning` | SLAService | **нет automation consumer** (только graph_sync; опубликован в EVENT_TYPES) | v1 | payload nullable | deal_id | correlation | policy SCHEDULE_REMINDER — **не wired** (см. F-EV2) | I10 |
| `compliance.check_failed` / `check_passed` | ComplianceService (360) | ComplianceCheckConsumer (check_passed → NO_ACTION) | v1 | payload nullable | deal_id | correlation | BaseConsumer + task job_key | I10 |
| `checkpoint.completed` | CheckpointService (278, outbox + timeline) | CheckpointReminderConsumer (legacy + B5) | v1 | payload nullable | checkpoint_id (aggregate) | correlation | BaseConsumer + `checkpoint:{checkpoint_id}:1:v1` | I10 |
| `deal.status_changed` | DealLifecycleService (214) | DealTimelineConsumer (B1; automation **не wired**) | v1 | payload nullable | deal_id | correlation | policy REVIEW task — **не wired** (F-EV2) | I10 |
| `entity.review_needed` | EntityResolutionService (ADR-051) | **нет consumer** | v1 | payload | entity_id | correlation | policy REVIEW task — **не wired** (F-EV2) | I10 |
| `document.ready` | DocumentLifecycle | DCR/KnowledgeRuntime consumers (не automation) | v1 (automation v1.5+) | payload | document_id | correlation | policy v1=False (deferred, freeze §5.1) | I10 |
| `task.created/assigned/completed/failed/cancelled/expired` | S1/S2 | outbound (contracts.py dataclasses) | v1 | **NOT NULL (I5)** | task_id | correlation mandatory (I4); causation chain | создание идемпотентно по job_key | I10 |
| `reminder.sent/acknowledged` | S3 | outbound | v1 | NOT NULL | reminder_id | correlation | send CAS + N4 | I10 |
| `escalation.triggered/resolved` | S4 | outbound | v1 | NOT NULL | escalation_id | correlation | trigger job_key = dedup | I10 |
| `execution.claimed/started/succeeded/retry_scheduled/permanently_failed/recovered` | S6 | outbound | v1 | **nullable (O6 — org-preserving)** | execution_id | correlation | execution lifecycle (ID3) | I10 |
| `dead_letter.created` | S8 | outbound | v1 | nullable (O6) | dead_letter_id + job_key | correlation | UNIQUE(job_key) (ID7) | I10 |

**Payload org context — verified:** все inbound producer'ы несут `organization_id` (nullable, additive — s8-consumer-audit §5: **producer change / version bump не требуется**); адаптеры резолвят org explicit из payload (I17, никогда через `deals.organization_id`); outbound task/reminder/escalation события — org NOT NULL (I5), execution/dead_letter — nullable org-preserving (O6). `event_id` — event_outbox.id (insert в той же tx, I10). `TaskAssignedEvent` несёт аддитивные provenance-поля (source/actor) при event_version=1 (ADR-006 heritage). **Контракты НЕ модифицированы.**

**Findings (events):**
- **F-EV1 ℹ️ (freeze-тайминг):** 17 EVENT_* констант определены в `contracts.py:668–684`, но НЕ добавлены в `backend/core/domain_events.py` — freeze §5: «названия добавляются при B5.5» (P8) — документированный тайминг, не drift.
- **F-EV2 ⚠️ (handoff → часть 4):** POLICY_REGISTRY содержит **6 v1-триггеров** (freeze §5.1), но consumer-адаптеры wired только для **3** (`sla.breached`, `compliance.check_failed`, `checkpoint.completed`). `deal.status_changed` → REVIEW, `sla.warning` → SLA_WARNING reminder, `entity.review_needed` → REVIEW — policy-определены, consumer НЕ wired (события публикуются: sla.warning в EVENT_TYPES; deal.status_changed → DealTimelineConsumer). Документированный deferred (consumer wiring — S8 частично/P9; tracker), полная оценка migration lineage — часть 4.

---

## 16. Consumer migration / coexistence (S8) verdict — ✅ PASS (S8a–S8d, fleet-proven)

**Три consumer'а с B5 paths (против s8-consumer-audit.md §1/§12, M3 single-active-path):**

| Аспект | Требование (M3/S8) | Реализация | Вердикт |
|--------|-------------------|------------|---------|
| Per-consumer feature flags | flag OFF = legacy (prod default), ON = B5 | `AUTOMATION_CONSUMER_SLA_BREACH/COMPLIANCE_CHECK/CHECKPOINT_REMINDER_ENABLED` (config.py:102–104, default False); main.py:167/181/196 wiring | ✅ |
| Single-active-path (M3) | ровно один path на событие, никогда dual-write | `_process`: `if self._b5_enabled: _process_b5; return; _process_legacy`; coexistence fleet-тесты 1–4 (flag matrix) | ✅ |
| Bounded coexistence | B5-объекты аддитивны, не double-written | 049–052/056 аддитивны; legacy `notifications` row vs B5 automation rows — взаимоисключающие (s8-audit §1) | ✅ |
| No duplicate task/reminder generation | повторная доставка не дублирует | BaseConsumer dedup + deterministic replay-stable job_key + UNIQUE backstop; fleet: duplicate event → **ни один path не бежит** (`test_duplicate_event_dedup_no_path_runs`); S6 ID2/ID5 (duplicate → same attempt), ID3 (repeat → NO_OP) | ✅ |
| No recursion | B5 работа не re-enter consumer pipeline | AST-тесты: B5 outbox EVENT_* **не пересекаются** с publisher EVENT_TYPES (`test_b5_outbox_events_not_in_publisher_event_types`); consumer-модули никогда publish/emit (`test_consumer_modules_never_publish_or_emit`) | ✅ |
| Registration uniqueness | каждый consumer ровно один раз на event type | `test_each_b5_consumer_registered_exactly_once` (AST main.py): sla.breached→sla_breach, compliance.check_failed/passed→compliance_check, checkpoint.completed→checkpoint_reminder; no unexpected registrations | ✅ |
| Hardcoded recipient removal (N3/I28) | B5 paths никогда SYSTEM_USER_ID | **0 hardcoded на B5 paths** (адаптеры: no notification write на compliance path; checkpoint — N3 RecipientResolver per deal; gateway отклоняет SYSTEM_USER_ID); legacy paths сохраняют `5055acf6-…` — см. F-CON1 | ✅ |
| Independent rollback | disable flag → legacy возобновляется | Stage D: no schema rollback, B5 rows просто перестают создаваться; per-consumer флаги независимы | ✅ |
| Legacy path behavior (flag OFF) | неизменный production default | `notifications` row (system-user recipient, org только в payload JSONB), direct table write, consumer-owned commit, structlog only | ✅ |
| S6/S7 protection for B5 work | durable claiming + dedup | fleet: bounded dispatch (2/2/1/0), S6 durable claiming (ID2/ID5, NO_OP), S7 dedup на реальном gateway (SQLite: same dedup_key → same row id) | ✅ |
| Org membership (I27) | ports re-export identity | `test_automation_ports_reexport_canonical_org_ports` (same object identity); RolePoolResolverService структурно удовлетворяет frozen Protocol | ✅ |
| App import safe | `import main` OK | `test_import_main_ok` | ✅ |

**Закрытие F-ES1 (part 1 handoff ⚠️ → закрыт с уточнением):** freeze §3 S4 «escalation + ESCALATION task + notification request — одна tx». Реализация на adapter-уровне (`sla_breach_adapter.process`): (1) S6 durable attempt `create_attempt` (flush-only, commit caller'а); (2) S1 `create_task` (своя tx); (3) **позже** S6 execution → `EscalationExecutionHandler` → `EscalationService.trigger_escalation` (escalation + NotificationRequest + `escalation.triggered` + audit **одной tx**). Единой tx на всю цепочку НЕТ — гарантия переосмыслена как **durable-enqueue + at-least-once execution** (task/attempt созданы durable; execution — retryable work с job_key-идемпотентностью; никакой silent loss). Краш-окно между create_task-commit и escalation-execution покрыто S6 retry/recovery. Требует freeze-wording update на G8 (S4-строка), НЕ blocker (безопасность на ID5/ID2 + S6).

---

## 17. Manual operations (ADR-043 operational control / freeze §13) verdict — ✅ PASS (service-level; public API — класс B deferral)

| Операция | Owner (service) | Authorization boundary | Idempotency | Audit (event) | Concurrency/CAS | Notification consequences |
|----------|-----------------|------------------------|-------------|---------------|-----------------|---------------------------|
| create (ручная) | S1 `create_task` | deal org; actor identity (полная auth — P9/E8) | job_key → существующий id | `task.created` | job_key UNIQUE | — |
| claim (task) | repository-level `repo.claim` (API P9, F-TO2) | org-scope | PENDING→IN_PROGRESS; уже claimed → 409-семантика | (событие при complete) | CAS | — |
| assign | S2 `assign` | deal org; manager (freeze §13) | same-assignee → no-op | `task.assigned` | CAS `WHERE assigned_to IS NULL` | assignee видит через события/UI |
| reassign | S2 `reassign` | deal org; manager/admin | same-assignee → no-op; stale → `ConcurrencyConflict` | `task.assigned` (reassigned_from) | CAS `WHERE assigned_to = :prev` | — |
| cancel (task) | S1 `cancel` | deal org; assignee/manager | PENDING/IN_PROGRESS→CANCELLED; CANCELLED повтор → no-op; terminal → `InvalidLifecycleTransition` | `task.cancelled` | CAS status | — |
| snooze (reminder) | S3 (freeze §13: `reminder.sent` rescheduled / лог) | deal org; assignee | v1 нет отдельного состояния — маппинг на acknowledge/cancel (F-RS1) | `reminder.acknowledged`/`cancelled` | CAS status | suppress доставки |
| acknowledge / suppress (reminder) | S3 `acknowledge` | deal org; assignee/manager | PENDING→CANCELLED; повтор → no-op | `reminder.acknowledged` | CAS status | cancelled никогда deliverable (ND1 §12.1) |
| complete (task) | S1 `complete` | deal org; assignee/admin | IN_PROGRESS→COMPLETED; повтор → no-op | `task.completed` | CAS status | workflow effects — вне (W3) |
| resolve (escalation) | S4 `resolve` | deal org; admin/manager | TRIGGERED→RESOLVED; повтор → no-op | `escalation.resolved` | CAS status | — |
| override escalation (dismiss) | S4 `dismiss` | deal org; admin | TRIGGERED→DISMISSED; повтор → no-op | `escalation.resolved` (DISMISSED) | CAS status | — |
| retry (DLQ) | S8 `resolve(RETRY)` | job org; admin; **флаг `AUTOMATION_DLQ_REPLAY_ENABLED` (default OFF)** | CAS DLQ status; RETRY → `execute_job` attempt+1 (R4, manual, не auto-loop) | DLQ resolution-поля + `dead_letter.created`/`execution.*` | CAS DLQ status | повторное действие целиком |
| recover (restart) | S5/S8 (system) | system | restore из `automation_schedules` + scan; идемпотентен | `execution.recovered` | xact lock / CAS | — |
| DLQ handling (IGNORE) | S8 `resolve(IGNORE)` | job org; admin | lookup-first; повтор resolve → no-op | DLQ resolution-поля | CAS | терминально |

**Public API — НЕ production-ready (класс B deferral, НЕ заявляем):** `backend/api/routes/` содержит **0 automation-файлов** (grep: tasks/reminders/escalations/dead-letters/health endpoints не зарегистрированы); mutation API — P9 backlog, auth-gated (E8), `get_current_user` stub (без JWT verify / org-claim). Классификация **B (explicit deferred application/API concern)**: ADR §6/freeze §14 фиксируют B4-контракт и P9 deferral; domain-корректность (CAS, org-scope, audit) реализована на service-уровне и работает независимо от auth; небезопасные endpoints не reachable (маршруты просто отсутствуют). **API/auth follow-up — отдельный пункт, операционные команды НЕ маркируются production-ready через публичные endpoint'ы.**

---

## 18. Observability verdict — ✅ PASS (org-less; 1 архитектурный gap — документированный deferral)

**`observability.py` против freeze R6 / plan §17.2 / §11.2 high-cardinality rule:**

| Аспект | Требование | Реализация | Вердикт |
|--------|-----------|------------|---------|
| NO high-cardinality org labels | план §11.2: никаких org/user/email/id в metric names/labels | `AutomationMetrics` — plain counter names (thread-safe RLock, mirror accounting collector); labels только bounded dimensions (channel/provider/outcome) at export time; health snapshots — org-less агрегаты (counts, никогда rows, I28) | ✅ |
| Execution health | freeze R6/§14 health | `AutomationHealthSnapshot` (claiming/execution/recovery flags, execution_due_count, stale_claim_count, dead_letter_backlog, oldest_due_work_age_seconds) + gauge mirror (execution_due_count/stale_claim_count/dead_letter_backlog/backlog_age) | ✅ |
| Claim/recovery visibility | видимость claiming | counters `claimed_total`, `claim_conflict_total` (lost mark-running CAS), `recovered_total`; duration `claim_latency`; события `execution.claimed`/`execution.recovered` | ✅ |
| Retry visibility | видимость retry-цикла | `retryable_failed_total`, `retry_delay` duration; `execution.retry_scheduled` (retry_at, failure_classification) | ✅ |
| DLQ visibility | dead-letter backlog | `dead_lettered_total`; gauge `dead_letter_backlog`; `dead_letter.created` | ✅ |
| Notification-request visibility (S7c) | request backlog | `notification_requests_created/deduplicated/failures_total`; gauges `notification_requests_pending`/`notification_request_age`; `NotificationHealthSnapshot` (requests_enabled, pending_count, oldest_request_age) | ✅ |
| Notification-delivery visibility (ND5) | delivery pipeline | ND5 counters (claimed/attempted/sent/retry/permanent_failure/recovered/claim_conflict), `notification_provider_request_duration`; `NotificationDeliveryHealthSnapshot` (delivery_enabled, provider_configured, due_count, stale_claim_count, oldest_pending_age, last_success_at, last_failure_at) | ✅ |
| Failure classification visibility | error_type + sanitized | `error_type` = failure_classification (055); `sanitize_error_summary` (≤500 симв.); classification на `execution.retry_scheduled`/`permanently_failed`; R5 audit trail | ✅ |
| Scheduler/leader visibility | freeze R6 `automation_scheduler_last_tick`; heartbeat > 120 s → alert (S9/I21b) | heartbeat = `automation_schedules.last_run_at` (persisted, staleness → alert path, leadership False в том же tick) — **НО: НЕ зеркалится в AutomationMetrics; метрика `automation_scheduler_last_tick` отсутствует; leader gauge отсутствует; `GET /api/v1/automation/health` (freeze §14) — P9 backlog (endpoint не зарегистрирован)** | ⚠️ см. F-OBS1 |
| AST/static guards | метрики/логи не дрейфуют | `test_dispatch.py` `_AUTOMATION_MODULES` (11 модулей) — AST pin: `logger.*` только %s positional args; coexistence AST-тесты (registration uniqueness, no publish/emit); `test_metrics_increment_org_less`/`test_nd5_observability` (plain names, org-less) | ✅ |

**Findings (observability):**
- **F-OBS1 ⚠️ (архитектурный gap, документированный deferral):** freeze R6 метрики `automation_jobs_total{job_type,status}`, `automation_job_duration_seconds`, `automation_dead_letter_count`, `automation_tasks_active{priority}`, `automation_scheduler_last_tick` — реализован **plan §17.2 subset** (имена counters/durations/gauges как в observability.py); **scheduler heartbeat/leader visibility в метрики НЕ экспортируется** (heartbeat только `last_run_at` в БД + alert-источник staleness > 120 s), имя `automation_scheduler_last_tick` отсутствует, health endpoint — P9. Alert-источник существует (S9: DB disconnect/стагнация → leadership False + лог), но метрическая экспозиция — часть P9. НЕ blocker (все runtime-флаги OFF дефолт; метрики — внутренний агрегатор, public endpoint'а нет); на G8/freeze-update зафиксировать: R6 metric names = target, plan §17.2 subset = v1.
- **F-OBS2 ℹ️:** consumer-уровневая наблюдаемость: legacy consumers — structlog only (без counters); B5 adapter audit — `audit.<event_name>` counters через `StructlogAuditWriter(metrics=composition.metrics)` — wired в production builders (`build_sla_breach_b5_adapter` и др.).

---

## 19. Failure and recovery model verdict — ✅ PASS (нет silent loss для durable work)

**Матрица detect → persist → retry/recover → terminal → observability (против freeze §6 M8/S6–S10, §12 R1–R5):**

| Case | Detect | Persist | Retry/recover | Terminal handling | Observability |
|------|--------|---------|---------------|-------------------|---------------|
| Scheduler unavailable (process down при due) | следующий tick (scan-based, M8) | PENDING rows без изменений — работа не теряется | позднее выполнение на след. tick (late execute / expire / backup scan) | — | heartbeat staleness (last_run_at > 120 s → alert S9); leadership False |
| Leader lost (connection drop) | leadership state machine → False в том же tick; bounded reconnect backoff (storm guard) | in-flight tx не зависят от leader (claiming durable) | след. tick re-elect; contention ≠ failure | — | degraded state + лог |
| Process restart | deploy = migrate → restart; restore (I21a) | schedules в `automation_schedules`; crash mid-tick → tx rollback (lock+CAS) | след. tick переобрабатывает; crash после commit → terminal (ID3) | graceful shutdown: in-flight abandoned → recovery на boot (идемпотентен) | restore/reconcile логи |
| Worker crash after claim | lease expiry (`claim_expires_at`) | claim row (CLAIMED/RUNNING) durable | S8 recover: CAS re-check → attempt+1 (R1) или ABANDONED+DLQ (одна tx); никогда inline handler | ABANDONED + DLQ (exhausted) | `execution.recovered`; recovered_total; stale_claim_count |
| Handler failure | `HandlerFailure` с classification | error_type + sanitized summary; outcome | retryable allowlist (5 классов, R1) → retry_scheduled attempt+1 | poison → PERMANENTLY_FAILED + DLQ (одна tx) | retryable_failed_total / permanently_failed_total; события |
| DB failure during claim | claim tx rollback | ничего не записано | след. tick re-scan (SKIP LOCKED) | — | лог; handler-phase DB errors → TRANSIENT_DATABASE → retry |
| DB failure during ack (Tx B) | ack tx rollback | execution остаётся CLAIMED/RUNNING | lease expiry → recovery attempt+1 / DLQ | DLQ | claim_conflict_total; recovered_total |
| Provider timeout (ND) | TimeoutError → TIMEOUT (retryable) | attempt row durable | ND retry 60/300/900 max 3 | permanent_failure terminal ack (видимый) | notification_retry_total / permanent_failure_total; provider_request_duration |
| Provider uncertainty (accept-then-crash, без idempotency keys) | документированное окно (service docstring 948–956) | attempt durable | повторная доставка возможна (at-least-once); dedup на уровне канала — вне B5 (M8) | bounded retries → permanent_failure | notification_sent_total (durable acks) |
| Notification cancellation | cancel CAS (requested/retryable_failed→cancelled) | cancelled state | никогда не deliverable (ND1 §12.1); CANCELLED reminder → `obsolete()` (terminal, never retried) | terminal | `notification.cancelled` |
| DLQ insertion failure | poison ack + DLQ одна tx → совместный rollback | execution остаётся CLAIMED/RUNNING | lease → recovery attempt+1 → повторный poison-ack | eventual DLQ или повтор; **НЕ silent loss** | recovered_total; dead_lettered_total |
| Stale claim (worker ещё жив) | recovery CAS re-check (status IN (CLAIMED,RUNNING) AND lease expired) | — | lost CAS → skip; поздний ack worker'а → lost CAS → CONFLICT → read-back | — | claim_conflict_total; `execution.recovered` (recovered_from) |
| Duplicate event (redelivery) | BaseConsumer dedup (E12 неатомарный) | — | job_key idempotent create (ID5) → UNIQUE backstop → S6 ID3 no-op | — | dedup логи; consumer_duplicate_skipped |
| Duplicate consumer invocation | S6 claim CAS + SKIP LOCKED | UNIQUE(job_key, attempt) | stable NO_OP (ID3) | — | claim_conflict_total |

**НЕТ silent loss:** каждый durable work item — либо terminal (SUCCEEDED / PERMANENTLY_FAILED / ABANDONED / DEAD_LETTERED), либо retryable (PENDING / RETRYABLE_FAILED с `next_attempt_at`); ни один путь не дропает строку. Skip-паттерны (org-less / invalid payload / no-recipient) — явные + audit (`automation_skip_no_org`, адаптерные `*_skip_*` аудиты). Consumer failure → `ConsumerResult(retryable=True)`, НЕ marked processed → retry подхватит (BaseConsumer). Классификация закрыта (failure.py closed set), не-retryable классы → poison → DLQ (R2).

---

## 20. Drift findings (part 3, классифицированы)

| # | Finding | Тип | Severity | Статус |
|---|---------|-----|----------|--------|
| **F-EV2** | POLICY_REGISTRY: 6 v1-триггеров (freeze §5.1), consumer-адаптеры wired только для 3 (`sla.breached`, `compliance.check_failed`, `checkpoint.completed`); `deal.status_changed` / `sla.warning` / `entity.review_needed` — policy-определены, consumer не wired (события публикуются) | Документированный deferred (consumer wiring — S8 частично, P9) | ⚠️ Medium (handoff → часть 4) | Handoff: migration lineage (часть 4); не блокирует part 3 |
| **F-OBS1** | freeze R6 метрики (`automation_jobs_total{...}`, `automation_scheduler_last_tick`, `automation_tasks_active{priority}`) НЕ реализованы как экспортируемые; scheduler heartbeat (`last_run_at`) НЕ зеркалится в AutomationMetrics; `/health` endpoint P9 | Документированный deferral (plan §17.2 subset; alert-источник существует — S9 staleness) | ⚠️ Medium (архитектурный gap, документирован) | freeze-update на G8 (R6 metric names = target; P9 health endpoint); НЕ blocker |
| **F-ES1 (закрытие)** | freeze §3 S4 «escalation + ESCALATION task + notification request — одна tx»: на adapter-уровне task (S1) + S6 attempt создаются раздельными tx; ESCALATION execution (S4 + request + event) — позже одной tx через S6 | Гарантия переосмыслена: durable-enqueue + at-least-once execution (не единая tx); безопасность на job_key (ID5/ID2) + S6 | ⚠️ Medium (handoff закрыт) | Freeze-wording update на G8 (S4-строка); НЕ blocker |
| **F-CON1** | Legacy consumers сохраняют hardcoded SYSTEM_USER_ID `5055acf6-…` (sla_breach_consumer.py:161, compliance_check_consumer.py:164, checkpoint_reminder_consumer.py:169) + config.py:77 + organization/domain/models.py:24 | Pre-existing E5/G2/G3 debt; legacy disabled-by-default paths; **B5 paths — 0 hardcoded** | ℹ️ Info | Global removal НЕ заявлен (N5, G6/G7 scope guard) |
| **F-ID1** | `consumer_processed_events` dedup — неатомарный check-then-mark (E12) | Документированный (freeze ID6; компенсирован job_key + UNIQUE) | ℹ️ Info | Не требует действия |
| **F-EV1** | Имена outbound событий в contracts.py EVENT_* (17), НЕ в `backend/core/domain_events.py` | Freeze-тайминг (§5: добавление при B5.5, P8) | ℹ️ Info | Не требует действия |
| **F-OBS2** | Legacy consumers — structlog only (без counters); B5 adapter audit counters — через StructlogAuditWriter (wired в production builders) | Документированное различие | ℹ️ Info | Не требует действия |
| **F-OPS1** | Public API (tasks/reminders/escalations/dead-letters/health) — 0 routes в `backend/api/routes/`; mutation API P9 auth-gated (E8, `get_current_user` stub) | Класс B: explicit deferred application/API concern (ADR §6/freeze §14); небезопасные endpoints не reachable | ℹ️ Info | API/auth follow-up; НЕ заявляем operational API production-ready |

**Архитектурных drift'ов в части 3 — 0.** Три ⚠️ (F-EV2 — handoff в часть 4; F-OBS1 — документированный metric gap; F-ES1 — закрыт с freeze-wording update на G8) + 5 ℹ️-наблюдений.

---

## 21. Test totals (part 3, evidence, HEAD bdffde8)

| Suite | Команда | Результат |
|-------|---------|-----------|
| Consumers (полный каталог, включая coexistence fleet S8d) | `PYTHONPATH=. backend/.venv/bin/python -m pytest backend/tests/unit/consumers/ --asyncio-mode=auto -q` | **79 passed, 0 failed**, 2.24s |
| Coexistence fleet (S8d, отдельно) | `PYTHONPATH=. backend/.venv/bin/python -m pytest backend/tests/unit/consumers/test_consumers_coexistence.py --asyncio-mode=auto -q` | **18 passed, 0 failed**, 2.01s |
| Execution + Recovery (S6/S8) | `PYTHONPATH=. backend/.venv/bin/python -m pytest backend/tests/unit/automation/test_execution_service.py backend/tests/unit/automation/test_recovery_service.py --asyncio-mode=auto -q` | **53 passed, 0 failed**, 2.39s |
| Observability + dispatch (AST guards) | `PYTHONPATH=. backend/.venv/bin/python -m pytest backend/tests/unit/automation/test_observability.py backend/tests/unit/automation/test_nd5_observability.py backend/tests/unit/automation/test_dispatch.py --asyncio-mode=auto -q` | **46 passed, 0 failed**, 1.96s |

## 22. Вердикты (part 3)

| Секция | Вердикт |
|--------|---------|
| 14. Idempotency matrix | ✅ PASS — 14 операций; layered idempotency (BaseConsumer → job_key ID5 → UNIQUE ID2/ID5/ID7 → S6 ID3 → owner CAS); **duplicate ownership 0**; SLA breach единый anchor (`emit_breach` CAS); S6 retry ≠ ND retry (A6); E12 неатомарность компенсирована |
| 15. Event contracts | ✅ PASS — payload org verified (inbound nullable → explicit resolve I17; outbound org NOT NULL / execution nullable O6); correlation/causation I4; outbox I10; **контракты не модифицированы**; F-EV2 (3/6 triggers не wired) — handoff в часть 4 |
| 16. Consumers / coexistence (S8) | ✅ PASS — M3 single-active-path fleet (18 тестов), no recursion (AST), no duplicate generation, 0 hardcoded на B5 paths, independent rollback; legacy `5055acf6` классифицирован отдельно (F-CON1); F-ES1 закрыт (durable-enqueue семантика) |
| 17. Manual ops | ✅ PASS (service-level) — cancel/reassign/snooze/acknowledge/resolve/dismiss/claim/complete/retry/recover с CAS + org-scope + audit; **public API НЕ production-ready** (класс B deferral, P9/E8, get_current_user stub) — не заявляем |
| 18. Observability | ✅ PASS — org-less metrics (I28), execution/claim/recovery/retry/DLQ/notification visibility, 3 health builders, AST guards; F-OBS1: scheduler/leader metric visibility — документированный gap (P9) |
| 19. Failure model | ✅ PASS — 14 сценариев detect→persist→retry/recover→terminal→observability; **нет silent loss для durable work**; skip-паттерны audited; closed classification set + poison→DLQ (R2) |
| Drift findings | 0 архитектурных; 3 ⚠️ (F-EV2 handoff → часть 4; F-OBS1 документированный metric gap; F-ES1 закрыт — freeze-wording на G8) + 5 ℹ️ |

---

## 23. Drift findings (part 2, классифицированы)

| # | Finding | Тип | Severity | Статус |
|---|---------|-----|----------|--------|
| **F-SCH1** | freeze §6 S1/S10 + §17 предписывают per-tick transaction-scoped `pg_try_advisory_xact_lock` и явно отклоняют session-level persistent leader; реализация (S5a, tracker §S5) — session-level `pg_try_advisory_lock` на dedicated connection. Docstring'и заявляют «per-tick xact lock остаётся отдельным слоем» — **этого слоя в коде нет** (grep: только `rate_limiter.py`) | Документированное отклонение формулировки freeze (безопасность переосмыслена: single-leader + S6 durable claiming CAS + PG auto-release при обрыве; split-brain тест) + устаревший комментарий в коде | ⚠️ Medium | Freeze-update на G8 (S1 wording); поправить комментарии postgres_lock.py/leadership.py; НЕ blocker |
| **F-SLA1** | `SLAService.create_sla` (B3, владелец) использует `date.today()` (server-local date) для DATE-дедлайна; scan интерпретирует DATE через UTC-границу | Owner-side Known Issue (freeze T4 — граничное окно суток), не automation-код | ℹ️ Info | Документировано (T4); не требует действия |
| **F-UTC1** | = F-SLA1 (UTC-аспект того же наблюдения) | Owner-side Known Issue | ℹ️ Info | Документировано (T4) |
| **F-ND1** | ND delivery runtime физически живёт в `services/automation/` + `infrastructure/automation/`, при этом `nd1-delivery-audit.md:316` документирует его как Notification domain (новый модуль); разделяет scheduler/leader-инфраструктуру Automation | Boundary wording vs физический layout (закрывает handoff F-BC2 из part 1) | ℹ️ Info | Документировано; freeze-update §2.2 — уточнить формулировку на G8 |

**Архитектурных drift'ов по владению/границам/жизненным циклам в части 2 — 0.**
Единственная ⚠️-находка — F-SCH1: документированное отклонение текста freeze
(механизм лидерства), с переосмысленными гарантиями и split-brain-тестом; не
blocker. F-BC2 (part 1) закрыт в §11.

---

## 24. Test totals (part 2, evidence, HEAD 27ae4c7)

| Suite | Команда | Результат |
|-------|---------|-----------|
| Фокусная сьюта part 2 (4 файла: test_sla_scan_schedule, test_scheduler_restart, test_execution_claiming, test_notification_delivery_runtime) | `PYTHONPATH=. backend/.venv/bin/python -m pytest backend/tests/unit/automation/test_sla_scan_schedule.py backend/tests/unit/automation/test_scheduler_restart.py backend/tests/unit/automation/test_execution_claiming.py backend/tests/unit/automation/test_notification_delivery_runtime.py --asyncio-mode=auto -q` | **79 passed, 0 failed**, 18.25s |
| Automation unit (полный) | `PYTHONPATH=. backend/.venv/bin/python -m pytest backend/tests/unit/automation/ --asyncio-mode=auto -q` | **961 passed, 0 failed**, 28.82s — стабильно относительно part 1 (961) |

## 25. Вердикты (part 2)

| Секция | Вердикт |
|--------|---------|
| 7. SLA architecture / R5 (P6) | ✅ PASS (implementation) — I19-граница единственная (`SlaDeadline`), scan bounded+keyset+per-item isolation, org-less skip+audit (O2), детерминированный occurrence key, реальная цепочка S5→S6→handler→`SLAService.emit_breach`; legacy checker retired/guarded (P6c). **R5: implementation CLOSED / production enablement PENDING (gate G5)** |
| 8. Scheduler (S5) | ✅ PASS (с F-SCH1 ⚠️) — AsyncIOScheduler+UTC, session-level advisory-lock leadership (FNV-1a, dedicated connection), canonical restore (I21a), bounded dispatch/recovery, max_instances=1/coalesce/misfire, restart safety, split-brain через durable claiming; leader ≠ claiming ≠ idempotency соблюдены |
| 9. Durable execution (S6) | ✅ PASS — SKIP LOCKED claim + lease/token CAS, Tx A/handler/Tx B, expired-claim recovery, R1 (1/5/15, max 3), классификация с poison-путем, DLQ в той же tx (UNIQUE job_key), ID2/ID3 |
| 10. NotificationRequest (S7) | ✅ PASS — Automation владеет request-интентом, Notification владеет delivery; org mandatory + org-namespaced dedup; recipient resolved; атомарность; cancellation propagation; durable claiming + idempotency; uncertainty window документирован; retry-ownership не дублируется (A6) |
| 11. Provider runtime (ND3) | ✅ PASS — Protocol существует, stub явно NON-PRODUCTION, runtime provider-independent, замена адаптера = конфигурация, production enablement = отдельный gate (G6/G7); **production delivery НЕ complete** (0 провайдеров); F-BC2 закрыт |
| 12. Org-isolation (B5 path) | ✅ PASS — org-propagated на каждом tenant-owned boundary; org-less skip+audit; system schedules/jobs O6; notifications с org; **cross-org bare-ID lookup и unbounded tenant lookup отсутствуют** (оба потенциальных blocker-паттерна не найдены) |
| 13. UTC/timezone | ✅ PASS — UTC-only, naive rejected, org-local tz = v2, SLA DATE через I19, 0 naive `datetime.now()` в automation-коде, APScheduler UTC, misfire/coalesce документированы |
| Drift findings | 1 ⚠️ (F-SCH1 — документированное отклонение текста freeze S1, не blocker) + 3 ℹ️ (F-SLA1/F-UTC1 — owner-side Known Issue T4; F-ND1 — layout); архитектурных drift'ов владения — 0 |

---

## 26. Drift findings (part 1 — классифицированы)

| # | Finding | Тип | Severity | Статус |
|---|---------|-----|----------|--------|
| **F-TO1** | freeze §4.1 lifecycle-строка опускает IN_PROGRESS→CANCELLED, который §13 (manual ops) разрешает; код реализует §13 | Freeze-internal under-spec (не код-drift) | ℹ️ Low | Документировано; при freeze-update уточнить §4.1 |
| **F-TO2** | claim (PENDING→IN_PROGRESS) — repository-level; сервисный S1 Protocol без claim-команды (API P9 backlog) | Документированный deferral (freeze §4.1 «claim, via repo») | ℹ️ Info | Не требует действия |
| **F-AS1** | AssignmentService/assign_* имеют 0 production callers; production composition не wire-ит membership reader; флаг `deal_scoped` до G6 | Документированный deferred (tracker §S2-P2, adr054-review T4) | ℹ️ Info | Не требует действия (G6-runtime PARTIAL, B5-owned) |
| **F-RS1** | snooze (freeze §13) без отдельного v1-состояния; маппится на acknowledge/cancel | Freeze-определение (v1 lifecycle PENDING→SENT/CANCELLED) | ℹ️ Info | Не требует действия |
| **F-RS2** | OBSOLETE/FAILED статусов reminder нет; stale→CANCELLED (M8), сбой→retry/DLQ (S6/S8) | Freeze-определение (§4.2) | ℹ️ Info | Не требует действия |
| **F-ES1** | freeze §3 S4 «escalation + ESCALATION task + notification request — одна tx» vs реализация: задача создаётся вне `trigger_escalation` (S8a adapter, отдельные tx) | Документированный deferred; **требует верификации атомарности цепочки в части 2–4** (execution/consumers) | ⚠️ Medium (handoff) | Handoff: часть 2–4 (S6/S8) |
| **F-ES2** | cancel/obsolete/fail эскалаций нет; v1 = level-based (уровень в job_key), не цепочка agent→manager→admin | Freeze-определение (§4.3, D8) | ℹ️ Info | Не требует действия |
| **F-BC1** | sprint8 routes импортируют `TaskOrchestrator`/`AssignmentService`/`EscalationService` из `backend/services/autonomous_services.py` (легаси AI-поверхность) — те же имена классов, что у automation-сервисов (другой модуль) | Naming-collision риск (import confusion); семантика разделена (I29: легаси вне Automation) | ℹ️ Low | Наблюдение; не архитектурный drift |
| **F-BC2** | notification-delivery runtime физически живёт в `services/automation/` + `infrastructure/automation/`, при этом freeze §2.2/ND1 маркируют delivery-контракт «вне Automation» (Notification-owned) | Boundary wording vs физическое размещение | ℹ️ Info (handoff) | Оценить в части 2–4 (notification) |

**Архитектурных drift'ов (владение, границы, жизненные циклы S1–S4, assignment
против accepted ADR-054) — 0.** Все findings — freeze-определения,
документированные deferral'ы или handoff-наблюдения.

---

## 27. Test totals (part 1 — evidence, HEAD b3d65aa)

| Suite | Команда | Результат |
|-------|---------|-----------|
| Automation unit (полный) | `PYTHONPATH=. backend/.venv/bin/python -m pytest backend/tests/unit/automation/ --asyncio-mode=auto -q` | **961 passed, 0 failed**, 29.54s |
| Core part-1 services (9 файлов: task_orchestrator, task_events, assignment_service, assignment_strategy, assignment_provider, reminder_service, escalation_service, policy, ports) | то же, только файлы | **192 passed**, 1.51s |

## 28. Вердикты (part 1)

| Секция | Вердикт |
|--------|---------|
| 1. Intent reconstruction | ✅ Ядро (7-й BC, task state machine, assignment в Automation, двухуровневая идемпотентность, outbox, UTC, никогда-не-писать-чужие-таблицы) не изменилось за 5 ревизий; D1–D15 задокументированы; superseded evidence (DDL, API, scheduler, least-loaded) и deferred (v2, P9, G6) идентифицированы |
| 2. Bounded-context boundary | ✅ PASS — 6 таблиц schema `automation`, sole writers, 0 write-путей в чужие контексты (grep W1/I24/I30/I29 чистые), membership порты-only, `compliance.organization_profiles` untouched, Workflow остаётся owner progression (W3) |
| 3. TaskOrchestrator (S1) | ✅ PASS — create/expire/complete/cancel CAS, ID5 job_key, org snapshot, delegation assignment в S2, **completion не auto-advance'ит Workflow** |
| 4. AssignmentService (S2) | ✅ PASS против ACCEPTED ADR-054 — explicit-валидация, cross-org protection, детерминизм, inactive/SYSTEM_USER_ID exclusion, deal-scoped fallback (валидирует не инферит), CAS/идемпотентность; least-loaded/availability = документированный v2-deferral (не blocker) |
| 5. ReminderService (S3) | ✅ PASS — lifecycle PENDING→SENT/CANCELLED, CAS-as-claim, job_key/ID5/N4, notification request (resolved recipient, dedup, org) в одной tx; НЕ владеет delivery |
| 6. EscalationService (S4) | ✅ PASS — TRIGGERED→RESOLVED/DISMISSED CAS, job_key, notification request, не дублирует Workflow Engine; F-ES1 (task-создание вне trigger) — handoff в часть 2–4 |
| Drift findings | 0 архитектурных; 2 handoff (F-ES1 ⚠️, F-BC2 ℹ️) + 7 ℹ️/Low |

**ADR-043 остаётся Draft** (решение R10: Accepted только после закрытия B1–B6 +
верификации B5.5 на gate G8) — части 1–3 не меняют статус; оценка blockers
B1–B6, инвариантов I16–I31 и production readiness — часть 4.

*Part 3 (секции 14–22) добавлен: commit `docs(b5): ADR-043 review part 3 — idempotency, events, consumers, observability, failure model evidence` (документ-в-документе: evidence собран на HEAD bdffde8). Содержание parts 1–2 не изменено, кроме перенумерации старых §14–§19 → §23–§28 (meta parts 2/1) и добавления method part 3 в §0; в §13 вердикт уточнён формулировкой «org-local tz = v2» (консистентно с таблицей секции). ADR-043 остаётся Draft.*
---

## 29. Migration / persistence lineage (048 → 057) — ✅ PASS

### 29.1 Линейная цепочка, один head

| # | Миграция | down_revision | Содержание | Freeze/инварианты |
|---|----------|---------------|------------|-------------------|
| 048 | `create_document_intake_table` | `047_merge_038_046` | baseline (не B5; head на момент B5.3 — F15) | — |
| 049 | `automation_schema_core_tables` | 048 | schema `automation` + tasks/reminders/escalations | §4.1–4.3; I17/O1 (org NOT NULL ×3), ID5 (job_key UNIQUE ×3), I23 (CAS, без version-колонки), I18 (TIMESTAMPTZ), D5 (VARCHAR+CHECK), FK SET NULL, trigger_event_id без FK (§7.2) |
| 050 | `automation_execution_schedules` | 049 | job_executions + schedules | §4.4/§4.6; ID2 UNIQUE(job_key, attempt), claim-lease поля (plan §7.2), O6 (org NULL), schedule_key UNIQUE, heartbeat last_run_at (I21b) |
| 051 | `automation_dead_letters` | 050 | dead_letters | §4.5; ID7 UNIQUE(job_key), O6, max_attempts≥1 CHECK |
| 052 | `notifications_organization_id` | 051 | `notifications.organization_id` (nullable + FK + index) | §4.7/N2, M7; idempotent (inspector guards) |
| **054** | `organization_members` | **052** | `public.organization_members` (ADR-054, перенумерован 053→054) | OM-freeze I16–I30; UNIQUE(org,user), status/lifecycle CHECK, FK RESTRICT org/user (I30), **0 seed** (I28), public schema (I29) |
| 055 | `execution_lifecycle_states` | 054 | CHECK-расширение (8 состояний), claim_token UNIQUE + work_id, репоинт partial-индексов | S6; доказуемая schema-insufficiency (3-state CHECK не выражает lifecycle) |
| 056 | `notification_request_fields` | 055 | 10 аддитивных колонок + partial UNIQUE `uq_notifications_dedup_key` + composite index + user_id nullable | N1–N4; guarded downgrade (data-loss caveat) |
| 057 | `notification_delivery` | 056 | parent delivery-колонки + child `notification_delivery_attempts` | ND1 decision B; UNIQUE(notification_id, attempt_number), claim_token partial UNIQUE, guarded downgrade |

**Единственный head подтверждён**: `alembic heads` → `057_notification_delivery (head)` (единственная строка). Конфликтующих heads — 0. Цепочка линейна: 048 → 049–052 → 054 → 055 → 056 → 057; **053 не существует** (перенумерация OM 053→054 после merge B5 049–052 — freeze §12/proposal §13, symbolic order «membership раньше G6»). Структурные тесты цепочки: `test_automation_migrations.py` (049–052, 055, 056: chain/single-head/имена/guards/запрет ветвления) + `test_organization_migrations.py` (054: down_revision=052, единственный линейный successor 055, no-branch, public schema, no seed, no CASCADE) — PASS (в составе прогонов §37).

### 29.2 Downgrade / re-upgrade evidence (реальный PostgreSQL, dev DB, 2026-08-08)

Полный цикл на dev-DB (throwaway-данных нет — все 6 automation-таблиц + organization_members + notification_delivery_attempts пусты, проверено count(*)=0):

- `alembic current` до: `056_notification_request_fields` (057 ещё не был применён к dev DB).
- `alembic upgrade head`: 056 → 057 — успешно.
- `alembic downgrade 056`: 057 → 056 — успешно (GUARD: child table пуста → downgrade разрешён).
- `alembic upgrade head`: повторно — успешно.
- `alembic downgrade 048_create_document_intake_table`: **полный откат всей цепочки 057→056→055→054→052→051→050→049→048** — успешно (включая guarded downgrade 056: `user_id` NULL-rows отсутствуют → revert NOT NULL разрешён).
- `alembic upgrade head`: **полный re-upgrade 048→049→050→051→052→054→055→056→057** — успешно; `alembic current` = `057_notification_delivery (head)`.

Вердикт: цепочка полностью обратима (additive, I31), guarded downgrade'ы 056/057 не дают молчаливой потери данных, deploy-порядок migrate→start (S6) подтверждён. DB-уровневые battery для 049–052/054 документированы в G1/OM.P1 verification (throwaway PG); part 4 добавляет живой цикл на dev-PG.

### 29.3 Constraints / indexes / unique keys / CAS / FK behavior (сводка)

- **UNIQUE**: `uq_automation_tasks_job_key`, `uq_automation_reminders_job_key`, `uq_automation_escalations_job_key` (ID5); `uq_automation_job_executions_job_key_attempt` (ID2); `uq_automation_dead_letters_job_key` (ID7); `uq_automation_schedules_schedule_key`; `uq_automation_job_executions_claim_token` (055); `uq_org_members_org_user` (054); **partial UNIQUE** `uq_notifications_dedup_key WHERE dedup_key IS NOT NULL` (056, N4); `uq_notification_delivery_attempts_notification_attempt` + partial claim_token UNIQUE (057).
- **CHECK (VARCHAR+CHECK, D5 закрыт)**: task status/task_type/priority; reminder status/reminder_type; escalation status/level; execution status (3-state в 050 → 8-state в 055); DLQ status/max_attempts; schedule_type; org-members status + lifecycle-timestamps; все имена детерминированы (`ck_*`, `uq_*`, `ix_*` — `test_deterministic_constraint_naming`).
- **Partial indexes**: `(due_date) WHERE status='PENDING'`, `(status) WHERE status='PENDING'`, `(send_at) WHERE status='PENDING' AND sent_at IS NULL`, `(next_run_at) WHERE is_active`, `(status) WHERE status='PENDING_REVIEW'`, claimable-due/claim-expires (055), due-delivery (057).
- **CAS-поля**: version-колонки НЕТ в v1 (CAS через `UPDATE ... WHERE status = :prev` — I23); единственная version-колонка — `organization_members.version` (OM I22, optimistic concurrency membership).
- **FK behavior**: automation-агрегаты — только `ON DELETE SET NULL` (audit-история никогда не каскад-удаляется); `notification_delivery_attempts.notification_id` — `ON DELETE CASCADE` (child-ledger следует за parent); org-members — `RESTRICT` org/user, `SET NULL` actor-провенанс (I30); `notifications.organization_id` — FK → compliance.organization_profiles SET NULL (052); `trigger_event_id`/`work_id`/source-refs — без FK (кросс-контекстные UUID, §7.2).
- **Cross-context FK**: `automation_reminders.task_id → automation.automation_tasks.id` (внутри schema) — единственный automation→automation FK.

### 29.4 ADR-043 устаревшие предположения — сняты

- D5 (PG enums) → закрыт VARCHAR+CHECK в 049 (нет ни одного PG enum-типа).
- D8 (job_key-колонки) → UNIQUE job_key на всех трёх агрегатах (049).
- D11 (per-tick xact advisory lock) → **отклонение реализации F-SCH1** (session-level advisory lock, часть 2 §8/§23) — фиксируется в freeze-update (§36).
- Миграционная цепочка в ADR §12 (E1–E5) ссылалась на «053» как будущий OM-номер → фактически **054** (перенумерация), цепочка продолжается 055–057; ADR-043 не содержит ссылок на несуществующую 053 в текущем тексте (проверено).
- Freeze M-фазы M0–M7 → реализованы M1 (049–051), M7 (052/056/057); M4/M5 (execution/scheduler) — через 055 + runtime; M6 (API) — P9 deferral (не schema-фаза).

**0 конфликтующих heads; 0 структурных нарушений; полная обратимость подтверждена на живом PG.**

---

## 30. Инварианты I16–I31 — матрица доказательств

| # | Инвариант | Статус | Evidence |
|:-:|-----------|:------:|----------|
| **I16** | Automation — 7-й bounded context (граница §2) | ✅ **PROVEN** | schema `automation` (049); пакеты services/automation + infrastructure/automation; part 1 §2: 0 write-путей в чужие контексты (grep W1/I24/I30); часть 4 grep I24 — 0 production-хитов |
| **I17** | `organization_id NOT NULL` (tasks/reminders/escalations), снимок `deals.organization_id`; org-less → skip+log | ✅ **PROVEN** | 049: 3 колонки `nullable=False` (структурный тест); репозитории: `MissingOrganization` на org-less create, cross-org → not-found (72 теста `test_automation_repositories.py`); skip+audit `automation_skip_no_org` (consumer/scan, part 2 §12); org-less scan skip (P6 §org-less) |
| **I18** | UTC-only, TIMESTAMPTZ, 0 naive datetime | ✅ **PROVEN** | part 2 §13: grep 0 naive `datetime.now()` в automation-коде; все колонки `DateTime(timezone=True)` (049–057); naive → `UtcValidationError` (SlaDeadline); AST-гард `test_dispatch.py` |
| **I19** | SLA deadline = `deal_slas.due_date` (DATE, SLAService); anchor end-of-UTC-day | ✅ **PROVEN** | `SlaDeadline` (`next_day_start_utc(d+1)`, exclusive boundary) + spec-тесты (plan §10.2); единственная реализация границы (P6 §I19); runtime-адаптер через SLA scan (P6a); `emit_breach` status-CAS ≤ 1 emit; `sla:breach:{deal_id}:{sla_type}:{deadline}` deadline-inclusive (P6) |
| **I20** | APScheduler in-process + per-tick transaction-scoped advisory xact lock; leader ≠ claiming ≠ idempotency | ⚠️ **PARTIALLY PROVEN (F-SCH1)** | Механизм лидерства **отклоняется от буквы freeze S1**: реализация — session-level `pg_try_advisory_lock` на dedicated connection (S5a), НЕ per-tick xact lock (в коде нет слоя xact-lock, grep: только `rate_limiter.py`). Безопасность переосмыслена и доказана: single-leader + S6 durable claiming CAS + PG auto-release при обрыве + split-brain-тест (part 2 §8). Разделение «leader ≠ claiming ≠ idempotency» (S2) — PROVEN. Freeze-update §36 фиксирует wording. **НЕ blocker** (part 2 вердикт) |
| **I21** | Расписания из `automation_schedules` (restore при старте); heartbeat staleness > 120 s → alert | ✅ **PROVEN** | S5b reconcile + I21a restore (`reconciliation.py`, system_schedules); `last_run_at` heartbeat (S4/I21b); staleness > 120 s → alert-источник (S9, part 2 §8); canonical row `sla_overdue_scan` (P6b, INTERVAL 900 s) |
| **I22** | Каждое side-effecting действие через `execute_job`; UNIQUE(job_key, attempt); SUCCESS-check | ✅ **PROVEN** | part 3 §14 idempotency matrix (14 операций, layered: BaseConsumer → job_key ID5 → UNIQUE ID2/ID5/ID7 → S6 ID3 → owner CAS); grep I22 (часть 4): все automation-записи — через repository/execution layer, прямых SQL-записей из сервисов 0; `test_dispatch.py` AST-гард |
| **I23** | CAS-переходы (WHERE status = prev) в той же tx, что и side effect | ✅ **PROVEN** | part 1–3: S1 create/expire/complete/cancel CAS; S3 PENDING→SENT/CANCELLED; S4 TRIGGERED→RESOLVED/DISMISSED; S6 claim/ack CAS + Tx A/handler/Tx B; тесты claim-conflict/duplicate ownership 0 |
| **I24** | Automation не пишет deal/workflow/sla/checkpoint/compliance таблицы | ✅ **PROVEN** | grep часть 4 (services+infrastructure automation, без тестов): 0 production-хитов записи (только комментарии/docstrings и read-контракты `SlaDeadline`/scan); part 1 grep W1/I24/I30 чистые; 049–052 не трогают workflow-таблицы (структурный тест `test_b5_migrations_do_not_touch_workflow_tables`) |
| **I25** | Нет авто-advance; продвижение только `POST /deals/{id}/advance` | ✅ **PROVEN** | part 1 §3: completion НЕ auto-advance'ит Workflow (W3); task.completed → событие, advance — пользовательская команда; grep 0 вызовов DealLifecycleService.transition из automation |
| **I26** | Recipient resolution — AssignmentService, только в орг сделки; кросс-орг запрещён | ✅ **PROVEN** (enforcement; production-wiring — G6 enablement) | ADR-054 review §8: explicit-валидация через reader (`validate_explicit_candidate`), deal-scoped fallback валидирует НЕ инферит (`deals.created_by` не доказательство членства), кросс-орг → `SourceOrganizationMismatch`; system-user никогда assignee (I28). **Production callers assign_* = 0** (G6-runtime PARTIAL caveat — task-создание идёт без assignment_decision) — это activation-deferral, не нарушение инварианта |
| **I27** | DLQ: max 3 attempts, manual resolve, UNIQUE(job_key), audit | ✅ **PROVEN** | R1 (1/5/15, max 3) + R2 poison→DLQ (part 2 §9/part 3 §19); 051 UNIQUE(job_key) (ID7); resolve RETRY/IGNORE CAS (S8, `AUTOMATION_DLQ_REPLAY_ENABLED` default OFF — R4 manual-only); audit-поля + `automation_job_executions` история (R5) |
| **I28** | API org-scope (ADR-005) + B4 pagination на всех automation endpoints | ⚠️ **PARTIALLY PROVEN (P9 deferral)** | Repository/service-уровень: org-scope by construction (part 2 §12, 0 cross-org bare-ID lookup). API-слой: **endpoints НЕ зарегистрированы** (0 файлов в `backend/api/routes/` для automation — часть 3 grep), B4-контракт frozen в freeze §14, `get_current_user` stub (E8). Нет ни одного endpoint без org-scope — инвариант нарушен быть не может; реализация API — explicit deferral (P9, класс B). **НЕ blocker** |
| **I29** | Легаси `tasks` ≠ `automation_tasks`; никогда не переиспользовать | ✅ **PROVEN** | grep B5.0 (G6) + part 1 F-BC1: семантика разделена; таблицы разные; automation-миграции не создают `tasks`; sprint8 legacy AI-поверхность — вне Automation |
| **I30** | `compliance.organization_profiles` не используется automation-контекстом | ✅ **PROVEN** | grep I30 (part 1) чистый: automation-код не читает/пишет profiles; единственные ссылки — FK-target в 052 (разрешено, структурный тест) и org-источник `deals.organization_id` (D4); part 4 grep — 0 |
| **I31** | Миграции M0–M7 аддитивные; backfill не требуется; деплой migrate→start | ✅ **PROVEN** | Все миграции 049–057 аддитивные (049–051 создают новые таблицы; 052/056/057 — additive nullable колонки + partial indexes, legacy rows untouched); полный downgrade/re-upgrade цикл на живом PG (§29.2); backfill опционален (M3/M7); S6 deploy-порядок |

**Итог: 13/15 PROVEN, 2/15 PARTIALLY PROVEN (I20 — механизм лидерства F-SCH1; I28 — API P9), 0 NOT PROVEN, 0 SUPERSEDED.** Ни один core invariant не NOT PROVEN → G8 инвариантами не блокируется. Оба PARTIALLY PROVEN — документированные deferral'ы/отклонения с переосмысленной или отложенной (не нарушенной) гарантией, оба зафиксированы в freeze-update (§36) как accepted.

---

## 31. Blockers B1–B6 — disposition (КРИТИЧНО)

| # | Original concern (B5.3) | Evidence required (ADR §11.2 / plan §19) | Evidence now available | Final disposition |
|---|-------------------------|------------------------------------------|------------------------|:------------------:|
| **B1** | Нет источника user↔org membership (F4): `users/roles/clients/deal_participants` без org → recipient resolution недоказуема (I26/O5) | Модель org-мембершипа (Organization Domain extension / новый ADR) ИЛИ deal-scoped v1 + role-pool fallback | **ADR-054 ACCEPTED** (2026-08-08, adr054-review parts 1–3; G6-architecture CLOSED); миграция **054** applied (`public.organization_members`, UNIQUE(org,user), RESTRICT FKs); **G0-B CLOSED** (OM.P0–P3): `OrganizationMembershipReader` + `RolePoolResolver` live (stateless, org-scope by construction, I27-порт); `AssignmentService` — deal_scoped v1 (S2 P2: creator → role-pool → stable unassigned, валидирует через reader, НЕ инферит) + membership-цепочка (`AUTOMATION_ASSIGNMENT_STRATEGY`, config.py:97); system-user policy (I28); ADR-054 review §8: assignment integration PROVEN (explicit/role-pool/deal-scoped, кросс-орг rejection) | ✅ **RESOLVED** — архитектурно (ADR-054 Accepted) + runtime-capability (G0-B). Production-wiring (strategy swap `membership`, composition backstop) — enablement G6, НЕ architectural gap |
| **B2** | `deals.organization_id` nullable (F3) → join-org-scope ломается, authorization обходима, orphan-пути не scoped | I17/O1: `organization_id NOT NULL` снимок; O2: org-less → skip + audit | 049: `organization_id NOT NULL` на 3 org-агрегатах (структурный тест `test_049_creates_schema_and_three_core_tables`); репозитории: org-less create → `MissingOrganization`, cross-org read/update → not-found (72 теста); consumer/scan: `automation_skip_no_org` audit (part 2 §12, P6 §org-less); org-снимок при create (O3) | ✅ **RESOLVED** |
| **B3** | SLA-дедлайн DATE-гранулярность (F5): `deal_slas.due_date` DATE; proposal заявлял TIMESTAMPTZ | T3/I19: anchor end-of-UTC-day; reminder offsets от anchor; breach timestamps из событий | `SlaDeadline` value object (`next_day_start_utc`, exclusive, naive→`UtcValidationError`) + spec-тесты; runtime: SLA scan (P6a) + `SlaDeadlineAdapter` читает `deal_slas` через read-контракт (I24); `emit_breach` CAS anchor; `sla:breach:` job_key deadline-inclusive (P6); M8 anchor advance; **R5: implementation CLOSED** (30/30 scan-тестов) | ✅ **RESOLVED** (через I19 — как и ожидалось) |
| **B4** | DDL ADR-043 неполон для идемпотентности (F12): нет job_key UNIQUE на агрегатах; PG enums; escalation без status | freeze §4: job_key UNIQUE NOT NULL; VARCHAR+CHECK; статус-поля | 049: `uq_automation_tasks/reminders/escalations_job_key` (ID5), VARCHAR+CHECK (D5 закрыт — 0 PG enums), escalation status CHECK (TRIGGERED/RESOLVED/DISMISSED); 050: `uq_automation_job_executions_job_key_attempt` (ID2); 051: `uq_automation_dead_letters_job_key` (ID7); 055: lifecycle CHECK 8-state + claim_token UNIQUE; 056: partial UNIQUE dedup (N4); 057: UNIQUE(notification_id, attempt_number) | ✅ **RESOLVED** |
| **B5** | God-service (F12): TaskOrchestrator владеет assignment+create+expire; JobIdempotencyService владеет executions+DLQ | freeze §3: 8 сервисов S1–S8, разделение | `contracts.py` — 8 service-Protocols (S1 TaskOrchestrator, S2 AssignmentService, S3 ReminderService, S4 EscalationService, S5 ScheduleService/reconciliation, S6 AutomationExecutionService, S7 PolicyService, S8 RecoveryService); реализованы отдельные модули; repository-порты на агрегат; assignment-поля пишет ТОЛЬКО `update_assignment` (S2-boundary); policy — code-level registry (S7); part 1 §4 + part 2 §9 (S6/S8 разделены) | ✅ **RESOLVED** |
| **B6** | API-контракт ADR-043 устарел (F11): `{tasks, total, page}` ≠ B4 `{items, total, limit, offset}` | freeze §14: B4-контракт на все endpoints | freeze §14 фиксирует B4 `{items,total,limit,offset}` + org-scope + AppError/404/409/422; ADR-043 §6 D14 зафиксировал замену; **0 зарегистрированных automation-endpoints** (часть 3 grep) — старый контракт физически не существует; реализация API — P9 deferral (E8 auth stub), НЕ архитектурное решение | ✅ **RESOLVED** (контракт выровнен; реализация — enablement) |

**Все B1–B6: RESOLVED.** Ни один blocker не «исчез» без evidence: B1 — через ADR-054 Accepted + G0-B runtime; B2 — DDL+repository+consumer evidence; B3 — I19 runtime; B4 — DDL 049–057; B5 — 8-сервисная структура; B6 — freeze §14 + отсутствие старого контракта. Ожидаемые исходы подтвердились (B1 → ADR-054; B3 → I19); остальные — по факту кода/DDL/тестов.

---

## 32. Production-readiness separation (A/B/C — НЕ collapse)

| Статус | Вердикт | Обоснование |
|--------|:-------:|-------------|
| **A. Architecture completeness** | ✅ **COMPLETE** | ADR-043 решения (7-й BC, state machine, assignment в Automation, двухуровневая идемпотентность, outbox, UTC, никогда-не-писать-чужие-таблицы) реализованы и доказаны (части 1–3: 0 архитектурного drift; §30: инварианты 13/15 PROVEN, 0 NOT PROVEN; §31: B1–B6 RESOLVED; §33: acceptance 14/15 PASS) |
| **B. Runtime implementation completeness** | ✅ **COMPLETE WITH PROVIDER ADAPTER DEFERRED** | Полный runtime-стек реализован и протестирован: S1–S8 (services+repos), S5 scheduler (S5a–S5c), S6 execution/claiming, S8 recovery/DLQ, S7 notification-request writer (real gateway), ND1–ND5 delivery runtime (claim/attempt CAS, retry classification, recovery, observability), P6 SLA scan. **Единственный runtime-gap: production provider adapter** — только `StubNotificationProvider` (non-production, `not_wired` seam гарантирует 0 fake-readiness); public API не зарегистрирован (P9). e2e полный контур работает на stub (ND4 E2E; `test_r5_closure_full_chain_walk`) |
| **C. Production enablement** | ⏸ **PENDING** | Все runtime-флаги default **OFF** (config.py:79–104): persistence/scheduler/leader/dispatch/recovery/sla-scan/legacy-checker/notify/requests/delivery(+claiming/recovery)/dlq-replay/execution/claiming/3 consumer-флага = 17 OFF; единственный ON — `AUTOMATION_SCHEDULER_RECONCILIATION_ENABLED=True`; `AUTOMATION_ASSIGNMENT_STRATEGY=deal_scoped` (membership swap — G6); canonical schedule row `sla_overdue_scan` bootstrapped **INACTIVE**; legacy checker retired (dual-scan guard); delivery-флаги off → rows accumulate pending (как сегодня). Rollout = операторская матрица (p6b §3, 7 hard deps + `full_b5_loop`) — вне этого review |

Разделение жёсткое: **A COMPLETE ≠ B COMPLETE ≠ C PENDING** — collapse запрещён. ADR-043 принимается на уровне A (+B с документированным provider deferral); C — отдельный rollout-процесс с собственными gates (G5/G6/G7 removal conditions, операторская матрица).

---

## 33. Acceptance criteria A1–A15

| # | Критерий | Вердикт | Concrete evidence |
|---|----------|:-------:|-------------------|
| A1 | Bounded context: Automation — 7-й BC, граница §2, не владеет Workflow/Deal/Compliance/Documents/delivery/legacy tasks | ✅ PASS | §30 I16/I24/I29/I30; schema `automation`; part 1 §2 (grep W1/I24/I30, 0 write-путей) |
| A2 | Ownership: 8 сервисов, sole writers, god-service отклонён | ✅ PASS | §30 I22; B5 RESOLVED; contracts.py 8 Protocols; table-ownership (§3.1 freeze) реализован через repository-порты |
| A3 | Persistence: schema automation, 6 таблиц, констрейнты, org-снимок, аддитивные миграции | ✅ PASS | §29: миграции 049–051 (+052/054–057), полный downgrade/re-upgrade на живом PG; I17/I31 |
| A4 | Scheduler: APScheduler in-process, restore из БД, heartbeat, misfire M8 | ✅ PASS (F-SCH1 ⚠️ документирован) | part 2 §8; I21; P6d (coalesce, anchor advance, restart); лидерство — session-level (отклонение wording, безопасность переосмыслена) |
| A5 | Execution: S6 durable execution, Tx A/handler/Tx B, retry R1 | ✅ PASS | part 2 §9; 055 (8-state lifecycle); G4 CLOSED (crash-tests); 53 теста execution+recovery |
| A6 | Claiming: durable claiming, SKIP LOCKED/CAS lease, claim_token, recovery | ✅ PASS | part 2 §9; 050 claim-lease + 055 claim_token UNIQUE; `execution.recovered`/claim_conflict; G4 |
| A7 | Idempotency: двухуровневая (job_key + execution table), layered, 0 дублей | ✅ PASS | part 3 §14 (14 операций, duplicate ownership 0); ID1–ID7; 049/050/051/056/057 UNIQUE-констрейнты |
| A8 | Assignment: S2, deal-scoped v1, membership-цепочка, кросс-орг запрет | ✅ PASS (production caller — G6 enablement) | §30 I26; ADR-054 review §8 (assignment integration PROVEN); S2 P2 (18 тестов strategy); system-user policy |
| A9 | SLA: I19 граница, DATE-anchor, backup scan, R5 | ✅ PASS | §30 I19; part 2 §7; P6 (30/30 scan-тестов, `test_full_chain_scan_emits_breach`); R5 implementation CLOSED / enablement PENDING |
| A10 | Notifications: S7 request writer, N1–N4, dedup, cancellation, org | ✅ PASS | part 2 §10; 056 (request-поля, partial UNIQUE dedup); real `SQLAlchemyNotificationGateway`; reminder+request одна tx; cancellation CAS |
| A11 | Delivery boundary: Notification domain владеет delivery, provider Protocol, runtime | ✅ PASS (production adapter deferred) | part 2 §11; ND1–ND5 (057, delivery runtime, retry classification, uncertainty window); `StubNotificationProvider` explicitly NON-PRODUCTION; `not_wired` seam |
| A12 | Org isolation: org-снимок, org-scoped queries, cross-org forbid, org-less skip | ✅ PASS | §30 I17; part 2 §12 (0 cross-org bare-ID lookup, unbounded tenant-сканы отсутствуют); P6 org-less skip+audit |
| A13 | Observability: org-less метрики, health, AST-гарды | ✅ PASS (F-OBS1 — документированный metric gap P9) | part 3 §18; AutomationMetrics + 3 health builders + ND5 (10 org-less метрик); scheduler-heartbeat metric visibility — P9 deferral (alert-источник существует) |
| A14 | Recovery: DLQ, retry backoff, stale-claim recovery, restart | ✅ PASS | part 3 §19 (14 сценариев, нет silent loss); I27; G7 (R1/R2/R4/R5); 055/051 persistence |
| A15 | Operational controls: DLQ resolve, manual ops, runbooks | ⚠️ **PARTIAL** | Service-level: §17 manual ops (cancel/reassign/snooze/ack/complete/resolve/retry/recover — CAS+org-scope+audit) PROVEN; **operator-facing API не зарегистрирован** (P9/E8), `AUTOMATION_DLQ_REPLAY_ENABLED` OFF, runbook-контур — enablement. НЕ blocker (класс B deferral, §17 заключение) |

**Итог: A1–A14 PASS (14/15), A15 PARTIAL (service-level proven, API-surface deferred), 0 FAIL.** Единственный PARTIAL — операционные API (класс B, P9) — не меняет архитектурных предположений.

---

## 34. ADR-043 decision — ✅ ACCEPTED

**Основание:**
1. **0 архитектурных blocker'ов**: B1–B6 все RESOLVED (§31) — формальное требование R10 выполнено.
2. **Инварианты**: I16–I31 — 13/15 PROVEN, 2/15 PARTIALLY PROVEN с документированными deferral'ами, 0 NOT PROVEN (§30).
3. **Acceptance**: A1–A15 — 14 PASS + 1 PARTIAL, 0 FAIL (§33).
4. **Drift**: части 1–3 — 0 архитектурных drift'ов; все findings — freeze-определения, документированные deferral'ы или закрытые handoff'ы (F-ES1, F-BC2 закрыты; F-EV2/F-OBS1/F-SCH1 — accepted, §36).
5. **ADR-054** уже ACCEPTED (G6-architecture CLOSED) — единственная внешняя зависимость (B1) закрыта.
6. **e2e + grep**: полный контур (scan → `sla.breached` → S8 consumer → ESCALATION task → NotificationRequest; ND4 request → claim → send(stub) → retry → permanent) + grep-аудиты I17/I22/I24 чистые (свежий прогон §29–§30) + full-suite baseline без новых failures (§37).

**Non-blocking follow-ups (post-freeze enablement work, класс B, явно определены):**
- **Provider production adapter** (ND3/ND5: `StubNotificationProvider` → production adapter; G6/G7 removal condition) — НЕ меняет архитектуру: Protocol frozen, runtime provider-independent, замена = конфигурация.
- **Production flags** (17 OFF → операторская матрица rollout; p6b §3, `full_b5_loop`) — enablement, не решение.
- **Auth/API** (P9/E8: `get_current_user` stub → JWT; регистрация endpoints с B4-контрактом + org-scope; `automation.api` флаг) — deferred application concern (класс B).
- **Membership strategy swap** (`AUTOMATION_ASSIGNMENT_STRATEGY=membership`, composition backstop wiring) — G6 enablement, флаг-переключение без schema-изменений.
- **Least-loaded / availability** (v2, assignment) — документированный v2-deferral (ADR-054 review T4).
- **Metric exposure** (F-OBS1: scheduler heartbeat → метрики, health endpoint) — P9.

Ни один deferred item не меняет архитектурное предположение (проверено: provider = adapter-seam; flags default off; endpoints отсутствуют; strategy — валидирующий не инферирующий путь; v2 — вне v1-контракта) → **Draft не сохраняется; решение принимается**.

**ADR-043: Draft → Accepted** (2026-08-08). Отдельная ревизия ADR (§13) фиксирует статус, evidence, deviations, deferred enablement, lineage, invariant evidence, readiness separation, связь с ADR-054.

---

## 35. G8 decision — ✅ CLOSED

**G8 (plan §18) required evidence:**
| Требование G8 | Evidence | Статус |
|---------------|----------|:------:|
| B1–B6 карта (§19 плана) закрыта | §31: все 6 RESOLVED | ✅ |
| e2e полный контур (trigger → task → reminder → escalation → DLQ) | `test_r5_closure_full_chain_walk`, `test_full_chain_scan_emits_breach` (scan → breach → S8 consumer → ESCALATION → NotificationRequest); ND4 E2E (request → claim → send(stub) → retry → permanent); DLQ e2e (G7); 30/30 scan-тестов | ✅ |
| grep-аудиты I17/I22/I24 чистые | §29/§30: 049 org NOT NULL ×3; I22 — записи только через repository/execution; I24 — 0 foreign writes (свежий grep 2026-08-08) | ✅ |
| full-suite baseline без новых failures | §37: automation+consumers **1040 passed** (961+79 baseline, 0 новых); organization **164 passed**; `import main` OK | ✅ |
| Blocking defects: любой открытый B1–B6 | **0 открытых** | ✅ |

**Вердикт: G8 CLOSED (2026-08-08).** ADR-043 → Accepted (§34). Оговорка, НЕ коллапсирующая gate: production enablement (flags ON, provider production adapter, API) — отдельный rollout-процесс (C-статус §32), его gates (G5/G6/G7 removal conditions) остаются открытыми до операционного включения; это enablement, а не архитектурная верификация B5.5. Трекер §ND5 record «ADR-043 Accepted заблокирован до production-провайдера» — **пересмотрена**: G8 blocking defects = только B1–B6; provider adapter классифицирован как post-freeze enablement (класс B) — зафиксировано в §34 и tracker-update.

---

## 36. Drift findings (part 4) — closure & freeze-update items

| # | Finding | Тип | Severity | Статус (part 4) |
|---|---------|-----|----------|-----------------|
| **F-EV2** (handoff из part 3) | POLICY_REGISTRY: 6 v1-триггеров; consumer-адаптеры wired для 3; `deal.status_changed`/`sla.warning`/`entity.review_needed` — policy-определены, consumer не wired (события публикуются) | Документированный deferred (consumer wiring — S8 частично, P9) | ⚠️ Medium | **Закрыт как deferred**: S7 policy registry — единственное место trigger→action; wiring дополнительных consumer'ов — инкрементальный enablement (P9/будущие slices), архитектура (policy определяет, consumer'ы диспатчат) не нарушена; события публикуются (outbox, I10); **НЕ blocker** |
| **F-SCH1** (part 2) | freeze S1 wording: per-tick xact lock vs session-level advisory lock | Документированное отклонение формулировки freeze | ⚠️ Medium | **Accepted deviation** → freeze-update §23 (S1 wording: session-level `pg_try_advisory_lock` + dedicated connection; безопасность переосмыслена: single-leader + S6 CAS claiming + PG auto-release; split-brain-тест); поправить комментарии postgres_lock.py/leadership.py (код-комментарий, вне review) |
| **F-OBS1** (part 3) | R6 metric names ≠ план §17.2 subset; scheduler heartbeat не экспортируется в метрики; health endpoint P9 | Документированный deferral (P9) | ⚠️ Medium | **Accepted**: R6 names = target, plan §17.2 subset = v1; P9 health/metrics exposure — enablement; alert-источник существует (S9) |
| **F-ES1** (parts 1–3, закрыт) | freeze §3 S4 «одна tx» vs durable-enqueue + at-least-once execution | Гарантия переосмыслена | ⚠️ Medium | **Closed** (part 3): freeze-wording fix на G8 (S4-строка) — включён в freeze-update §23 |
| **F-ND1 / F-BC2** | delivery runtime физически в services/infrastructure automation; контракт — Notification-owned | Boundary wording vs layout | ℹ️ Info | freeze §2.2 wording уточняется (§23) |
| **F-TO1** | freeze §4.1 lifecycle-строка опускает IN_PROGRESS→CANCELLED | Freeze-internal under-spec | ℹ️ Low | freeze §4.1 wording — §23 |
| **F-CON1 / F-ID1 / F-EV1 / F-OBS2 / F-OPS1 / F-AS1 / F-RS1 / F-RS2 / F-TO2 / F-BC1** | части 1–3 ℹ️-наблюдения | Pre-existing debt / freeze-определения / deferral'ы | ℹ️ | Без изменений; F-OPS1 (API) — часть §34 deferred enablement |

**Итог: 0 архитектурных drift'ов в части 4; все ⚠️ — accepted deviations/deferral'ы с evidence; freeze-update (минимальный, evidence-only) — §36.1 ниже.**

### 36.1 Freeze-update (b5-automation-freeze.md) — зафиксировано (см. коммит 2)

- §18 gates: **B5.5 gate → CLOSED (2026-08-08)** — e2e + grep I17/I22/I24 + full-suite baseline; ADR-043 → Accepted (R10 выполнен).
- §22 summary: ADR-043 — Draft → **Accepted**.
- S1 wording (I20): per-tick xact lock → session-level advisory lock (F-SCH1, accepted deviation).
- S4 wording (F-ES1): durable-enqueue + at-least-once (не единая tx).
- §2.2 (F-ND1): layout note — delivery runtime физически в automation-пакетах, контракт Notification-owned.
- §4.1 (F-TO1): lifecycle IN_PROGRESS→CANCELLED явно.
- Новый §23 «Gate G8 — final status update»: gate status, accepted deviations, implementation mapping, production readiness A/B/C, ADR-043 Accepted, relationship to ADR-054.

**НЕ изменено (frozen architecture untouched):** границы, ownership, 8 сервисов, агрегаты/DDL, события, инварианты I16–I31 (тексты), M0–M7, retry/DLQ правила, API-контракты. Изменения — только статус/evidence/wording.

---

## 37. Test totals (part 4, evidence, HEAD 617eaa1, 2026-08-08)

| Suite | Команда | Результат |
|-------|---------|-----------|
| Automation + consumers (полный каталог) | `PYTHONPATH=. backend/.venv/bin/python -m pytest backend/tests/unit/automation/ backend/tests/unit/consumers/ --asyncio-mode=auto -q` | **1040 passed, 0 failed**, 29.00s |
| Organization (включая test_organization_migrations.py — цепочка 054) | `PYTHONPATH=. backend/.venv/bin/python -m pytest backend/tests/unit/organization/ --asyncio-mode=auto -q` | **164 passed, 0 failed**, 2.91s |
| Combined | automation 961 (baseline, стабилен с part 1) + consumers 79 + organization 164 | **1204 passed, 0 failed** |
| Legacy baseline | 961 (automation, part 1/2/3 стабильно) + 79 (consumers, part 3) + 164 (org) | 0 новых failures относительно всех задокументированных baselines (961/79/164/917/1040) |
| App import | `python -c "import main"` (backend) | **OK** |
| Alembic | `alembic heads` / `alembic current` | **057_notification_delivery — единственный head**; dev DB после part-4 цикла на head |

Новых failures — 0. Структурные тесты миграций (test_automation_migrations.py + test_organization_migrations.py) входят в automation/org suites — PASS.

---

## 38. Final verdict (parts 1–4)

| Раздел | Вердикт |
|--------|---------|
| 1–6 (part 1: intent/boundary/S1–S4) | ✅ PASS — 0 drift |
| 7–13 (part 2: SLA/scheduler/execution/notification/org/UTC) | ✅ PASS — 1 ⚠️ (F-SCH1) |
| 14–22 (part 3: idempotency/events/consumers/ops/observability/failure) | ✅ PASS — F-EV2 handoff закрыт; F-OBS1 accepted |
| 29. Migration lineage | ✅ PASS — линейная цепочка 048→057, один head, полный downgrade/re-upgrade на живом PG, guarded downgrade'ы |
| 30. Invariants I16–I31 | ✅ 13/15 PROVEN, 2/15 PARTIALLY PROVEN (I20/I28 — документированные deferral'ы), **0 NOT PROVEN** |
| 31. Blockers B1–B6 | ✅ **все RESOLVED** (B1 → ADR-054 Accepted; B3 → I19; B2/B4/B5/B6 — DDL/repo/service/freeze evidence) |
| 32. Production readiness | A **COMPLETE** / B **COMPLETE WITH PROVIDER ADAPTER DEFERRED** / C **PENDING** (не collapse) |
| 33. Acceptance A1–A15 | ✅ 14 PASS + 1 PARTIAL (A15 — API surface P9), 0 FAIL |
| 34. ADR-043 | ✅ **ACCEPTED** (Draft → Accepted, 2026-08-08) |
| 35. G8 | ✅ **CLOSED** |

**Финальное резюме:** ADR-043 (Automation Bounded Context) — архитектурно завершён, все 6 blocking conditions закрыты с evidence, инварианты I16–I31 доказаны (2 документированных partial), acceptance 14/15, 0 архитектурного drift'а за 4 части review. Runtime-ядро полное (1040+164 тестов, e2e на stub); production enablement (флаги, provider-адаптер, API) — явный post-freeze процесс с собственными gates. **ADR-043: Accepted. G8: Closed.**
