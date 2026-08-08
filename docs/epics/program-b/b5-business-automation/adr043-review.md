# ADR-043 Review — Part 1/4: Intent + Bounded Context + Core Services (evidence)

```yaml
Epic:              Program B — B5 Business Automation
ADR:               ADR-043 (Automation Bounded Context — Draft, revised B5.2/B5.3/B5.5/S1)
Review part:       1/4 — intent reconstruction, bounded-context boundary,
                   TaskOrchestrator (S1), AssignmentService (S2),
                   ReminderService (S3), EscalationService (S4)
Branch:            feature/b5-business-automation
HEAD:              b3d65aa (docs(b5): ADR-054 accepted — architecture review evidence)
Review date:       2026-08-08
Reviewer:          Architecture (subagent, part 1/4)
Result:            ✅ PASS по всем 5 секциям; архитектурных drift'ов 0;
                   2 handoff-наблюдения для частей 2–4
Scope:             Секции 1–6 + drift findings + test totals. Части 2–4 (SLA/R5,
                   scheduler/execution, notification/provider/isolation/UTC/
                   idempotency, events/consumers, ops, инварианты I16–I31,
                   blockers B1–B6, production readiness, ADR status) — вне этого
                   документа (см. план review 1/4)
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

## 7. Drift findings (классифицированы)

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

## 8. Test totals (evidence, HEAD b3d65aa)

| Suite | Команда | Результат |
|-------|---------|-----------|
| Automation unit (полный) | `PYTHONPATH=. backend/.venv/bin/python -m pytest backend/tests/unit/automation/ --asyncio-mode=auto -q` | **961 passed, 0 failed**, 29.54s |
| Core part-1 services (9 файлов: task_orchestrator, task_events, assignment_service, assignment_strategy, assignment_provider, reminder_service, escalation_service, policy, ports) | то же, только файлы | **192 passed**, 1.51s |

## 9. Вердикты (part 1)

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
верификации B5.5 на gate G8) — part 1 не меняет статус; оценка blockers B1–B6,
инвариантов I16–I31 и production readiness — части 2–4.
