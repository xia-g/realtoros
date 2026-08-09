# B5 Implementation Tracker

Статус реализации Program B5 (Business Automation) по слайсам. Ведётся с S1;
каждый слайс добавляет строку с evidence (commit + тесты + rulings).

Base: `feature/b5-business-automation` (от `ed62d30`). Freeze:
`docs/architecture/b5-automation-freeze.md` (I16–I31). Plan:
`docs/epics/program-b/b5-business-automation/implementation-plan.md` (P0–P10,
G0–G8, backlog S1–S10).

---

## Слайсы

| Слайс | Содержание | Commit | Тесты | Статус |
|-------|------------|--------|-------|:------:|
| S1 P1 | contracts + domain primitives (порты, контракты 8 сервисов, event-схемы, errors, enums, primitives, SlaDeadline spec, policy registry v1) | `39864c5 feat(b5): S1 contracts and domain primitives` | 98 (unit/automation) | ✅ CLOSED |
| S1 P2 | persistence foundation: models `automation_*` (6) + миграции 049–052 + config-флаги (все off) | `a0dabf4 feat(b5): S1 persistence foundation (migrations 049-052)` | 37 новых → 135 всего | ✅ CLOSED |
| S1 P3 | repositories (порты + SQLAlchemy адаптеры), org isolation, CAS, transaction boundaries, SYSTEM_USER_ID handling | `01ee1a7 feat(b5): S1 repositories and organization isolation` | 72 новых → 207 всего | ✅ CLOSED |
| S2 P1 | TaskOrchestrator + AssignmentService core: assign_explicit, assign_role_pool, reassign_task, `task.assigned` events, audit, outbox; merge org-membership (OM.P0–P3, G0-B closed) | `ea2367b` → `1f95baa` | 109 новых → 316 всего | ✅ CLOSED |
| S2 P2 | **deal-scoped fallback + strategy flag**: `assign_deal_scoped` (creator → role-pool → stable unassigned), `AUTOMATION_ASSIGNMENT_STRATEGY` (deal_scoped default / membership G6), flag docs §flag | **этот слайс** (см. §flag) | 18 новых → 334 всего | ✅ CLOSED (этот документ) |
| S3 | ReminderService + EscalationService: lifecycle (schedule/send/ack/cancel, trigger/resolve/dismiss), notification boundary (org/recipient/dedup/no-hardcoded, N1–N4), outbox-атомарность; claim semantics → execution-core (S6); scheduler off, consumers не тронуты, R5 unresolved, G6 остаётся PARTIAL | этот слайс (см. §S3, §G4) | 15 новых (интеграция) → 394 всего (automation) | ✅ CLOSED (этот документ) |
| S5/S6 | S6 execution core: durable claiming (`352a20f`), execution service + handlers (`3023679`), recovery + DLQ + observability (**этот слайс**); S5 ScheduleService — ⏳ backlog | `352a20f` + `3023679` + этот слайс | 23 новых → 535 всего | ✅ S6 CLOSED (S5 backlog) |
| S7/S8 | AutomationRecoveryService (DLQ): ✅ закрыт в рамках S6-P3 (**этот слайс**); AutomationPolicyService — ⏳ backlog (policy v1 примитивы — `domain/retry_policy.py`) | этот слайс (recovery-часть) | см. S6 | ⏳ S7 backlog / S8 ✅ (S6-P3) |
| S9/S10 | consumer wiring, notification-request writer (N1), API (P9) | N1 writer **REAL** в S7 (`d6886ba`→`81b3798`→`fc911ac`): production NotificationGateway → `notifications` (056) + delivery contract; consumer wiring (S8) и API (P9) — ⏳ backlog | см. §S7 | ⏳ N1-writer часть CLOSED (S7), consumer wiring/API backlog |
| S8a | **sla_breach consumer → B5 runtime** (flag-gated single-active-path, M3): аудит 3 consumer'ов + org presence (`s8-consumer-audit.md`), `SLABreachB5Adapter` (ports-only + lazy builder), consumer routing (`b5_enabled`), main.py wiring, 22 новых теста | этот слайс (см. §S8a) | 22 новых → 771 всего | ✅ CLOSED (этот документ) |
| S8b | **compliance_check consumer → B5 runtime** (flag-gated single-active-path, M3): `ComplianceCheckB5Adapter` (ports-only + lazy builder, COMPLIANCE_REVIEW task по frozen policy — CREATE_TASK only), consumer routing (`b5_enabled`), main.py wiring, 24 новых теста | этот слайс (см. §S8b) | 24 новых → 795 всего | ✅ CLOSED (этот документ) |
| S8c | **checkpoint_reminder consumer → B5 runtime** (flag-gated single-active-path, M3): `CheckpointReminderB5Adapter` (ports-only + lazy builder, STAGE_ENTRY reminder по frozen policy — ADVANCE_READY_HINT only, recipient resolver N3), consumer routing (`b5_enabled`), main.py wiring, 28 новых тестов | этот слайс (см. §S8c) | 28 новых → 823 всего | ✅ CLOSED (этот документ) |
| S8d | **M3 coexistence fleet + docs + Gate G6**: `test_consumers_coexistence.py` (18 — flag-матрица на 3 consumers, AST-pinned registration, no-recursive-loops, bounded dispatch, S6 durable claiming, S7 dedup на реальном gateway, org-port identity), docs (tracker §S8d + audit §12), **G6 evaluation SPLIT**: G6-runtime **PARTIAL** (caveat: assign_* 0 production callers), G6-architecture **OPEN** (ADR-054 Draft) | этот слайс (см. §S8d) | 18 новых → 841 всего | ✅ CLOSED (этот документ) |
| P6 | **SLA/R5 remediation (P6a–P6d)**: P6a audit + I19 boundary + backup scan adapter/handler (20 тестов, `9a31b3d`); P6b system schedule `sla_overdue_scan` + S5/S6 runtime wiring (15, `d9efcf6`); P6c legacy `sla-overdue-checker` retirement + rollout flags (13, `897648f`); P6d restart/misfire tests + M8 anchor advance + R5 gate (15, **этот слайс**) → **R5: implementation CLOSED / enablement PENDING** | `9a31b3d` + `d9efcf6` + `897648f` + этот слайс | 15 новых → 917 всего | ✅ CLOSED (этот документ) |
| ND1 | **Notification delivery audit + model/runtime contracts (этот слайс, docs-only)**: pre-flight runtime audit (0 провайдеров, 0 delivery worker, E11 read-back только), ownership boundary, **architecture decision B** (`notification_delivery_attempts` child table, Notification-owned, НЕ automation), **migration decision 057 НУЖНА** (additive: `next_attempt_at`/`delivered_at`/`failure_classification`/`last_error` на parent + partial due-index + child table; 052/056 не трогаются), `NotificationProvider` Protocol (contract only), provider scope = stub/test-only (production gate OPEN), recipient/template контракты, lifecycle + retry classification (delivery-owned, отдельно от S6), events/audit/metrics v1, flags (delivery/claiming/recovery, default off), legacy routing по provenance (no dual send), cancellation/receipts (stop at sent, НЕ фейкать) | `docs(b5): ND1 delivery audit, model/runtime decisions` (**этот слайс**) | 0 новых (docs-only); baseline 917 | ✅ CLOSED (этот документ, §ND1) |
| ND2 | **Notification delivery persistence + claiming + recovery**: миграция **057** (`notification_delivery_attempts` child table + parent `next_attempt_at`/`delivered_at`/`failure_classification`/`last_error` + partial due-index, additive, 056 untouched), модель `NotificationDeliveryAttempt`, репозиторий (claim/attempt CAS, lease `claim_expires_at`, `UNIQUE(notification_id, attempt_number)`, `if not inserted` conflict absorb), сервис (due-scan, claim, retry classification, recovery expired claims), 3 флага `NOTIFICATION_DELIVERY_ENABLED/CLAIMING_ENABLED/RECOVERY_ENABLED` (default off) | `636c6b4 feat(b5): ND2 notification delivery persistence, claiming, recovery` | 38 новых (15 migration + 10 claiming + 7 recovery + 6 service) → 955 всего | ✅ CLOSED (этот документ, §ND5) |
| ND3 | **Provider adapter + retry + idempotency**: `NotificationProvider` Protocol implementation (`notification_provider.py`), `StubNotificationProvider` (non-production, `backend/infrastructure/automation/notification_providers.py`), `RecipientResolutionService` (contact reader + membership backstop), `TemplateRegistry` (allowlist, deterministic render, NO eval), delivery execution (attempt CAS → provider send → retry/permanent classification, attempt_number idempotency), provider idempotency + uncertainty window (timeout → retryable, no double-count) | `c2332fb feat(b5): ND3 notification provider adapter, retry, idempotency` | 57 новых (24 execution + 19 provider contract + 14 recipient) → 1012 всего | ✅ CLOSED (этот документ, §ND5) |
| ND4 | **Runtime wiring + E2E**: `notification_delivery_runtime.py` (delivery/recovery/leadership cycles, bounded dispatch), `NotificationEvents` (events v1: sent/retryable_failed/permanently_failed/recovered, outbox), composition wiring (runtime stack, provider registry, flags), E2E request → claim → send (stub) → retry → permanent | `6f98a12 feat(b5): ND4 notification delivery runtime wiring, E2E` | 20 новых (runtime) → 1032 всего | ✅ CLOSED (этот документ, §ND5) |
| ND5 | **Delivery observability + health + docs + gate (этот слайс)**: `observability.py` delivery metrics (10 org-less counters/durations/gauge констант: `notification_claimed_total`, `notification_attempted_total`, `notification_sent_total`, `notification_retry_total`, `notification_permanent_failure_total`, `notification_recovered_total`, `notification_claim_conflict_total`, `notification_delivery_due_count`, `notification_backlog_age`, `notification_provider_request_duration`) + `NotificationDeliveryHealthSnapshot`/`NotificationDeliveryHealthBuilder` (org-less агрегат, I28-safe, clock injectable, provider-configured duck-typing); counters wired в сервис (durable outcomes only) и infra-репозиторий (claim-conflict counter на `if not inserted`); 5 health-read методов репозитория (count_due/count_expired/oldest_due_anchor/last_success/last_failure, общий `_due_delivery_filters` predicate — gauge не может дрейфовать от claim-scan); wiring в ОБА composition root (runtime + composition); AST-гард `_AUTOMATION_MODULES` +10 ND модулей; 8 тестов | этот слайс (см. §ND5) | 8 новых → 1040 всего | ✅ CLOSED (этот документ, §ND5) |
| G8 | **ADR-043 final acceptance (этот слайс, docs-only)**: freeze §23 (Gate G8 — final status, accepted deviations F-SCH1/F-ES1/F-ND1/F-TO1), tracker final rows (G8 CLOSED, ADR-043 Accepted), ND5 record переклассификация (provider adapter → post-freeze enablement, класс B — НЕ блокер ADR-043) | этот слайс (см. §G8) | 0 новых (docs-only); baseline 1040 | ✅ CLOSED (этот документ) |

---

## S1 P3 — Repositories + Organization Isolation + Docs (этот слайс)

**Commit:** `feat(b5): S1 repositories and organization isolation` (hash — см. §10).
**Gate:** G2 частично (repository integration на реальном движке — SQLite
in-memory с диалект-оверрайдом PG UUID; реальный PG — в P3 по плану §16).

### 1. Repository inventory (порты + адаптеры)

| Агрегат | Порт (stdlib-only) | Адаптер (SQLAlchemy) |
|---------|--------------------|----------------------|
| Task | `AutomationTaskRepository` | `SQLAlchemyAutomationTaskRepository` |
| Reminder | `AutomationReminderRepository` | `SQLAlchemyAutomationReminderRepository` |
| Escalation | `AutomationEscalationRepository` | `SQLAlchemyAutomationEscalationRepository` |
| Job execution | `AutomationJobExecutionRepository` | `SQLAlchemyAutomationJobExecutionRepository` |
| Dead letter | `AutomationDeadLetterRepository` | `SQLAlchemyAutomationDeadLetterRepository` |
| Schedule | `AutomationScheduleRepository` | `SQLAlchemyAutomationScheduleRepository` |

- Порты: `backend/services/automation/repositories.py` (records + Protocols +
  `Page[T]`, stdlib-only — свойство «0 infra imports» пакета сохранено).
- Адаптеры: `backend/infrastructure/automation/repositories/` (`_base.py` +
  6 файлов). Проектный паттерн D2.5 (`infrastructure/knowledge_persistence`).
- Транзакции: адаптеры **flush, никогда commit/rollback** (кроме отсутствующих —
  см. §6); коммит/откат — владение application service. Дубликаты — через
  `INSERT … ON CONFLICT DO NOTHING` (гонка не ломает session, rollback не нужен).

### 2. Method matrix (кратко)

| Репозиторий | create | org-scoped get | org-scoped list | idempotency lookup | CAS lifecycle | due-work | claim |
|-------------|:------:|:--------------:|:---------------:|:------------------:|:-------------:|:--------:|:-----:|
| Task | ✅ | `get(org,id)` | `list(org, filters)` | `find_by_job_key(org,key)` | claim/complete/cancel/expire/fail + `update_assignment` | `list_overdue(org,now)` | CAS status (PENDING→IN_PROGRESS) |
| Reminder | ✅ | `get(org,id)` | `list(org, filters)` | `find_by_job_key(org,key)` | send/cancel | `list_due(org,now)` | send = атомарный CAS (`PENDING AND sent_at IS NULL`) |
| Escalation | ✅ | `get(org,id)` | `list(org, filters)` | `find_by_job_key(org,key)` | resolve/dismiss | — (event-driven) | CAS status |
| JobExecution | ✅ | `get(org,id)` / `get_system(id)` | `list(org,…)` / `list_system(…)` | `get_by_key_attempt` (глобальный, безопасен) + `find_success` (ID3) | finalize (RETRYING→SUCCESS/FAILED) | `list_eligible_retries(now)` | row-claim протокол (§7.2) + `list_expired_claims` |
| DeadLetter | ✅ | `get(org,id)` / `get_system(id)` | `list(org,…)` / `list_system(…)` | `find_by_job_key` (глобальный, безопасен) | resolve (PENDING_REVIEW→RESOLVED/IGNORED, replay-флаг) | — | — |
| Schedule | ✅ (system-only) | `get(id)` / `get_by_key(key)` | `list_system(...)` — ЕДИНСТВЕННЫЙ list-path | `get_by_key` | `set_active` (CAS is_active) + `update_next_run_at` (CAS, M8 coalesce) | `list_active_due(now)` (reconciliation) | — (heartbeat `touch_heartbeat`) |

### 3. Org isolation — evidence (I17/O1/O3/I28, ADR-005)

- **Каждый tenant-метод требует org**: подписи портов не имеют org-less
  вариантов; get-by-id всегда org-scoped; updates кладут org в WHERE;
  create с `organization_id=None` → `MissingOrganization` (все 3 tenant-агрегата).
- **Cross-org read → None, cross-org mutation → `AutomationNotFound` (404-семантика,
  не 403)** — CAS read-back org-scoped (`read_where`), т.е. существование строки
  в чужой орг не раскрывается. Negative-матрица: `test_all_tenant_tables_org_gated`
  (tasks/reminders/escalations/executions/dead_letters: read None + mutation
  NotFound + list total 0).
- **organization_id immutable (O3)**: ни один метод не принимает новый org;
  поведенческий тест — мутация с чужой орг → NotFound, org в записи не меняется.
- **Parent-child org (application boundary)**: reminder→task — org задачи обязан
  совпадать с org reminder (иначе `OrganizationMismatch`); задача не найдена →
  `AutomationNotFound`. Escalation не имеет task_id — орг-равенство deal —
  инвариант create-path сервиса (O1), репозиторий не читает `deals` (I24).
- **Executions/dead letters org-preserving (O6)**: tenant-строки несут org-снимок,
  system-строки NULL; `list`/`get` (tenant) и `list_system`/`get_system` —
  РАЗДЕЛЬНЫЕ query paths, смешивание невозможно (тесты `test_tenant_vs_system_lists_separate`,
  `test_resolve_scope_confusion_rejected`).
- **notifications.organization_id**: добавлена (052, nullable + FK SET NULL) —
  готова для N1 notification-request writer (P8); в S1 не пишется.

### 4. CAS ruling (v1, freeze §4.1 — без version column)

`UPDATE … WHERE id AND org AND status=:prev` → affected rows; rowcount 0 →
read-back (org-scoped) различает **not-found** (`AutomationNotFound`) и **stale**
(`InvalidLifecycleTransition` с current/target) — молчаливая перезапись невозможна.
Покрыто: task lifecycle (claim/complete/cancel/expire/fail), embedded assignment
(§5), reminder send/cancel (включая `sent_at IS NULL` guard), escalation
resolve/dismiss, execution claim/finalize, dead-letter resolve, schedule
set_active/next_run_at. Stale для schedule `next_run_at` → `ConcurrencyConflict`
(двойной advance tick невозможен, M8 coalesce). Claim-lease конфликт execution →
`None` (skip, план §7.2 — не ошибка). Simulated concurrent-write тесты: прямой
Core UPDATE статуса (другой «воркер») → CAS обязан отказать
(`test_cas_simulated_stale_write`, `test_send_simulated_concurrent_send`,
`test_claim_second_worker_skipped`, `test_claim_after_lease_expiry`).

### 5. Embedded assignment ruling (план §5.2, REVIEW-POINT 2)

- Assignee живёт **в `automation_tasks`** (assigned_to/assigned_role/assigned_by/
  assigned_at/reassigned_from) — отдельной таблицы нет (freeze §4.1).
- Репозиторий пишет assignment-поля ТОЛЬКО через `update_assignment` с явным
  `expected_assigned_to` CAS-гардом: first-assign = `WHERE assigned_to IS NULL`;
  reassign = `WHERE assigned_to=:prev` и **`reassigned_from := prev`**
  (previous-metadata preservation). Same-assignee no-op → детерминированный
  idempotent success (запись не меняется, `reassigned_from` не фабрикуется).
- **One active assignment**: единственная колонка assigned_to; повторное
  назначение без ожидаемого значения → stale (`InvalidLifecycleTransition`).
- **Cross-org assignee/task mismatch на application boundary**: отдельной
  таблицы и FK-инварианта НЕТ (G0-B) → запрет обеспечивается (а) org в WHERE
  каждого assignment-CAS (чужая орг → NotFound), (б) assignee-валидацией
  AssignmentService (S2, deal-scoped provider / role-pool → system, ADR-054 §2.9),
  (в) `source` в `AssignmentDecision` + аудит через `task.assigned` (в S1 —
  контракт, имплементация S2). Repo НЕ резолвит membership.
- **role-pool НЕ treated as resolved membership**: role-pool кандидаты —
  только fallback; решённым членством считается только результат
  `OrganizationMembershipReader` (G0-B) или deal-scoped `deals.created_by`
  (v1). Никакой inference (G0-B contract).

### 6. Transaction boundaries — evidence

- Адаптеры вызывают только `session.execute`/`flush` — **commit в репозиториях
  отсутствует** (grep: `\.commit()` в `backend/infrastructure/automation/` → 0).
- `test_flush_not_commit`: create в tx → видно (flush) → rollback → строки нет.
- `test_multi_row_atomic_rollback`: task + linked reminder в одной tx →
  rollback удаляет ОБА; parent-child валидация — внутри той же tx.
- Duplicate-key: lookup-first + `ON CONFLICT DO NOTHING` → `DuplicateCommand`
  без поломки session (ни одного repo-initiated rollback; PG-транзакция не
  абортится на benign-дубликате).

### 7. Global job_key ruling (REVIEW-POINT: почему безопасно)

`get_by_key_attempt(job_key, attempt)` и `find_by_job_key(job_key)` (DLQ)
глобальны по дизайну: **`UNIQUE(job_key, attempt)` (ID2) / `UNIQUE(job_key)`
(ID7) гарантируют ≤ 1 строку на ключ во ВСЕХ орг** — lookup по ключу физически
не может вернуть чужую tenant-строку (у ключа нет org-размерности для утечки).
Tenant-bound запросы (get/list) требуют org. System-wide vs tenant execution
явно различимы: org NULL ↔ system, отдельные paths. Evidence:
`test_global_lookup_no_tenant_leak`, `test_duplicate_attempt_conflict_attempt_advance_ok`,
`test_global_unique_backstop_across_orgs` (task: та же job_key в другой орг →
DuplicateCommand — глобальный UNIQUE backstop).

### 8. Schedule STRICT scope ruling (REVIEW-POINT 1)

- `automation_schedules` **без organization_id допустима ТОЛЬКО для строго
  system-wide schedules** (O6) — таблица НЕ имеет org-колонки, tenant-specific
  schedule в S1 НЕ представима. Интерфейс НЕ содержит `organization_id` ни в
  одном методе (introspection-тест `test_interface_has_no_org_dimension`).
- Единственный list-path — `list_system` (нет ambiguous unscoped list, нет
  tenant-list). Tenant-поддержка в будущем (после миграции с org-колонкой) —
  ТОЛЬКО отдельными методами `list_tenant`/`get_tenant`.
- Scope не меняется после создания: ни один метод не трогает scope-атрибуты
  (`test_scope_never_changes_after_create`); duplicate schedule_key →
  `DuplicateCommand` (freeze).
- «system НЕ tenant-owned»: tenant-пути отсутствуют по построению
  (`test_system_schedule_not_tenant_owned`).

### 9. SYSTEM_USER_ID / actor fields (S1 финализация)

- Actor-поля на таблицах (assigned_by/completed_by/cancelled_by/resolved_by/
  recipient_user_id/escalated_to_user_id) — **nullable FK → users.id SET NULL**.
- System actions (`SourceIdentity.system()`, ADR-054 §2.9) пишут **NULL** в
  actor-поля — FK-нарушения невозможны без fake-пользователя; никакого
  seed-миграции в S1 (запрещено задачей).
- Почему не нужен fake membership: validate_member(org, system) → False —
  корректный контракт (ADR-054 §2.9); создание фейкового членства исказило бы
  org-семантику. SYSTEM_USER_ID остаётся только fallback-*получателем*
  уведомлений (N3/N5, P8).
- Что остаётся blocked до prod system-user seed/auth: (a) recipient fallback
  на SYSTEM_USER_ID (`5055acf6…` — строка в локальной БД есть, bulk-seed
  2026-06-11; prod re-check перед P8, план E5); (b) `get_current_user` —
  stub (api/dependencies.py:35) → public mutation API (P9) заблокированы до
  стабилизации JWT sub (E8).
- Evidence: `test_system_actions_need_no_fake_user` (complete/assign/resolve
  с actor=None проходят без user-строки).

### 10. Gates / status

| Пункт | Статус |
|-------|:------:|
| G0-A (ownership: B1 → Organization Domain, ADR-054) | ✅ CLOSED (коммит `740335c`, ветка `feature/org-membership`) |
| G0-B (membership runtime: OM.P0–P3) | ✅ CLOSED (OM.P3 `e4f770c`; merged в B5 `5280530`/`ea2367b`) — reader + role-pool живые; swap `strategy=membership` возможен, флаг остаётся `deal_scoped` (B5-сторона — G6, см. §G6) |
| Scheduler (APScheduler bootstrap / advisory lock / tick) | ⛔ НЕ включён (`AUTOMATION_SCHEDULER_ENABLED=False`; вне scope S2 — план P5) |
| Consumers | ⛔ БЕЗ изменений (3 consumer'а на notification-only пути с hardcoded recipient; S8) |
| R5 (sla-overdue-checker фикс / health) | ⛔ UNRESOLVED (вне scope S2; план P6) |
| Public mutation APIs | ⛔ БЛОКИРОВАНЫ (`get_current_user` stub, план §12 precondition P9; endpoints не зарегистрированы) |
| Миграции | 049–052 + 054 applied (dev DB `alembic current == heads == 054`; 053 пропущен — перенумерация 053→054 в org-membership) |
| ADR-043 | ✅ **Accepted** (2026-08-08, Gate G8; финальный статус — §G8) |
| ADR-054 | ✅ **Accepted** (2026-08-08; B5-сторона integration evidence — см. §S2-P2, org-membership freeze) |
| **G6 (plan §18)** | **PARTIAL** — B5-owned selection & assignment policy закрыта (§G6); открыты: consumer migration (S8), hardcoded recipient (N5), M3 coexistence, ADR-054 acceptance, API/auth (E8) |
| **G8 (plan §18)** | ✅ **CLOSED** (2026-08-08 — ADR-043 Accepted, B5.5 delivery verified; финальный статус — §G8) |

### 11. Files

- `backend/services/automation/repositories.py` (новый, порты+records)
- `backend/services/automation/errors.py` (+`AutomationNotFound`, код `NOT_FOUND`)
- `backend/infrastructure/automation/__init__.py`, `repositories/__init__.py`,
  `repositories/_base.py`, `{task,reminder,escalation,job_execution,dead_letter,schedule}_repository.py` (новые)
- `backend/tests/unit/automation/test_automation_repositories.py` (новый, 72 теста)
- `backend/tests/unit/automation/test_automation_errors.py` (+AutomationNotFound)

### 12. Limitations (S1 P3)

- Тесты репозиториев — SQLite in-memory (диалект-оверврайд PG UUID); реальный
  PG + SKIP LOCKED multi-worker claiming — план §16 P5 (G4).
- Assignment-валидация assignee (член орг / role-pool) — S2 (провайдер);
  репозиторий гарантирует структурный инвариант (CAS + org + previous-metadata).
- Deal-org равенство при create — O1 на create-path сервисов (S2+), репозиторий
  не читает `deals` (I24).
- Execution claim `FOR UPDATE SKIP LOCKED` в eligible-скане — P5 (в S1 —
  read-only eligible + атомарный claim-UPDATE, семантика та же).

### 13. Рекомендованный следующий слайс (НЕ начинать в этом слайсе)

**Вариант A (рекомендуется): OM.P0–P3** (ветка `feature/org-membership`,
миграция 053+ в public, `OrganizationMembershipReader` + `RolePoolResolver`
живые) — закрывает G0-B и разблокирует полноценный assignment (S2) без
fallback-условностей. **Вариант B: S2 (TaskOrchestrator + AssignmentService,
deal-scoped v1)** — исполним без membership (v1 provider = `deals.created_by`),
но reassign/role-pool останутся на fallback до G0-B. Вариант A предпочтителен:
он устраняет главный открытый блокер (I26) ДО написания сервисного слоя,
меняя лишь DI-провайдера, а не вызывающий код.

---

## §flag — `automation.assignment-strategy` (S2 P2, plan §15)

| Поле | Значение |
|------|----------|
| **Exact flag name** | `AUTOMATION_ASSIGNMENT_STRATEGY` |
| **Default** | `deal_scoped` (SAFE — restricted fallback; НЕ включён глобально этим слайсом) |
| **Env scope** | env-переменная, читается при старте в `backend/config.py` (Settings); application boundary — composition root инжектит значение в `AssignmentService(strategy=…)` (и в будущем в провайдер/оркестратор при DI). Сервисный слой stdlib-only, config не импортирует |
| **Values** | `deal_scoped` \| `membership`; любое другое значение → `UnsupportedAssignmentStrategy` при конструировании (никогда не infer, errors.py контракт) |
| **Что включает** | `deal_scoped` = approved restricted fallback (план §2 variant C v1): explicit (всегда membership-валидируется через `assign_explicit`) → deal creator (`deals.created_by` + active membership, G0-B; org-less → `SourceOrganizationMissing`, cross-org → `SourceOrganizationMismatch`) → role-pool first (детерминированный порядок пула) → stable unassigned (`assignment.no_candidate` audit, NO `task.assigned`, NO system-user fallback — I28). Capability-absent membership (G0-B) TOLERATED (capability_unavailable в audit). `membership` = полная membership-backed цепочка через OM reader (`select_candidate`); SYSTEM-source decision → stable unassigned (`system_fallback_not_assignable`) |
| **Enabling condition** | `membership` ТОЛЬКО после B5 G6 (ADR-054 membership в проде + consumer wiring) — OM freeze: G0-B runtime closed (OM.P3), переключение — B5-сторона G6. Этим слайсом флаг НЕ переключается — default остаётся `deal_scoped` |
| **Rollback** | Вернуть env-значение на `deal_scoped` + рестарт — БЕЗ schema changes, БЕЗ миграций (тест `test_rollback_flag_value_no_schema_change`). Нет dual writes: один command = одна транзакция (1 update + 1 event + 1 audit, тест `test_eligible_creator_assigned_deal_scoped_no_dual_writes`) |
| **Removal condition** | G6 пройден → default становится `membership`; `deal_scoped` остаётся fallback (план §15); удаление ветки `deal_scoped` — после того как membership-режим подтверждён операционно (вне этого слайса) |
| **НЕ делает** | Не включает глобально; не меняет explicit-валидацию (всегда через `validate_explicit_candidate`); не создаёт `automation_assignments`; не пишет в OM; не вводит least-loaded/system-assign fallback |

### S2 P2 — файлы и evidence

- `backend/services/automation/assignment_service.py` — `AssignmentService` (+`strategy` param/property, `assign_deal_scoped`, `_resolve_deal_scoped_chain`, `_resolve_membership_chain`, `_apply_assignment`)
- `backend/services/automation/domain/enums.py` — `AssignmentStrategy` (deal_scoped|membership)
- `backend/tests/unit/automation/test_assignment_strategy.py` (новый, 18 тестов)
- Provider (`assignment_provider.py`) и config-флаг существовали с S2 P1/OM-слияния; config-тесты флага — `test_automation_models.py` (default + env-scoped)

---

## §S2-P2 — Assignment closure (этот слайс)

**Commits:** `1f95baa` (AssignmentService core: explicit + role-pool),
`ce67bba` (deal-scoped fallback + strategy flag), `ea2367b` (merge OM +
TaskOrchestrator + candidate provider).

### Статус компонентов

| Компонент | Статус | Evidence |
|-----------|:------:|----------|
| TaskOrchestrator (S1) | ✅ реализован | `task_orchestrator.py` (562 стр.); create/expire/complete/cancel с CAS, outbox-эмиссия, idempotent завершения; `test_task_orchestrator.py` (665 стр.) + `test_task_events.py` (446 стр.) |
| AssignmentService — explicit (S2 P1) | ✅ реализован | `assign_explicit`: всегда membership-валидация (`validate_explicit_candidate`), org-scoped task lookup, embedded assignment CAS, same-assignee idempotent; `test_assignment_service.py` (1023 стр.) |
| AssignmentService — role-pool (S2 P1) | ✅ реализован | `assign_role_pool`: детерминированный первый кандидат пула; пусто → stable no-candidate + audit |
| AssignmentService — deal-scoped + флаг (S2 P2) | ✅ реализован | `assign_deal_scoped`: creator → role-pool → stable unassigned (NO system-user fallback, I28); `AUTOMATION_ASSIGNMENT_STRATEGY` (default `deal_scoped`, §flag); `test_assignment_strategy.py` (955 стр.) |
| AssignmentCandidateProvider (B5-owned) | ✅ операционален | `assignment_provider.py` (407 стр.): explicit → deal creator → role-pool → system fallback; capability-unavailable TOLERATED (`capability_unavailable` в audit); `test_assignment_provider.py` (494 стр.) |
| RolePoolResolver integration | ✅ | провайдер потребляет замороженный порт (re-export identity, I27); реализация `organization/role_pool.py` (`RolePoolResolverService`, stateless); контракт-тесты `test_b5_protocol_compat.py`, `test_organization_ports.py` |
| Feature flag | ✅ (не переключён) | default `deal_scoped`; env-scoped; rollback без schema change (`test_rollback_flag_value_no_schema_change`); `membership` — только после G6 (ADR-054 в проде + consumer wiring), §flag |
| OM dependency | ✅ | сервис/провайдер зависят ТОЛЬКО от портов (I27); automation НЕ импортирует organization persistence; миграционный head 054 |
| System actor rule | ✅ | SYSTEM_USER_ID не assignable (`SystemUserNotAssignable`); system-source решение → stable unassigned (`system_fallback_not_assignable`); actor-поля NULL (ADR-054 §2.9) |
| Auth limitation | ⛔ не менялось | `get_current_user` — stub (`api/dependencies.py:35`, E8) → public mutation API (P9) заблокированы |
| Scheduler / consumers | ⛔ вне scope | scheduler выключен; 3 consumer'а не тронуты (S8) |

### Запись: G0-B closure → B5-owned selection & assignment policy

Закрытие G0-B (OM.P3, merged `5280530`) сделало membership-лукап доступным
рантайму: `OrganizationMembershipReader` + `RolePoolResolver` живые, проверка
членства — без inference (G0-B contract). Этим слайсом реализована
**B5-owned selection and assignment policy** поверх этих портов:
детерминированная цепочка explicit → deal creator → role-pool → stable
unassigned, embedded assignment CAS, аудит через `task.assigned` + outbox в
одной транзакции. Вызывающий production-код (consumer wiring) — S8, НЕ часть
этого слайса: `assign_*` команды имеют **0 production-вызовов** (grep вне
tests: только определения в `assignment_service.py`).

### ADR-043 blockers — evidence этого слайса

| Блокер | Статус | Evidence |
|--------|:------:|----------|
| B1 (нет user↔org membership) | частично | runtime membership ЕСТЬ (G0-B); deal-scoped + audit работают; полное снятие — G6 (ADR-054 accepted, §19 плана) |
| B5 (god-service) | прогресс | TaskOrchestrator ≠ AssignmentService ≠ AssignmentCandidateProvider (3 отдельных модуля, раздельный ownership); assignment-поля пишет только S2 (`update_assignment`) |

### ADR-054 integration evidence

- Провайдер потребляет `OrganizationMembershipReader`/`RolePoolResolver` через
  re-exported порты (I27) — структурная Protocol-совместимость закреплена
  signature-pinning тестами (`test_b5_protocol_compat.py`).
- `validate_explicit_candidate` возвращает членство только в org задачи
  (cross-org → `AutomationNotFound`; не-член / inactive / system → raise).
- SYSTEM_USER_ID не assignable; system-source decision → stable unassigned
  (ADR-054 §2.9).
- ADR-054 остаётся **Draft**: принятие — после формального review + B5 G6
  (org-membership-freeze.md §15).

---

## §G6 — Gate G6 evaluation (этот слайс)

**Определение gate (plan §18):** «G6 — Consumers migrated: 3 consumer'а на
execute_job; hardcoded recipient 0 hits в production-коде; coexistence без
дублей (M3); membership провайдер (если ADR-054 влит) или deal-scoped + audit».

### Evidence matrix

| # | Требование | Статус | Evidence |
|---|------------|:------:|----------|
| 1 | membership-backed AssignmentCandidateProvider operational | ✅ | `assignment_provider.py` (ea2367b); `test_assignment_provider.py` (494 стр., 20+ тестов) |
| 2 | RolePoolResolver integrated | ✅ | provider → frozen port; `RolePoolResolverService`; контракт-тесты (signature pinning) |
| 3 | explicit assignment validates membership | ✅ | `validate_explicit_candidate` (service:212,534); `test_explicit_not_a_member_raises`, `test_explicit_inactive_member_raises`, `test_explicit_system_user_raises` |
| 4 | role-pool assignment works | ✅ | `assign_role_pool`; `test_role_pool_deterministic_first_of_two`, `test_role_pool_empty_stable_no_candidate` |
| 5 | deterministic selection proven | ✅ | порядок пула joined_at ASC, id ASC; `test_pool_deterministic_first`, `test_inactive_creator_falls_to_deterministic_pool_first` |
| 6 | cross-org assignment impossible | ✅ | `test_explicit_foreign_org_not_found`; repo `test_assignment_cross_org_not_found`; org-scoped CAS read-back (NotFound, не 403) |
| 7 | embedded assignment CAS proven | ✅ | `update_assignment` + `expected_assigned_to`; `test_assignment_same_assignee_idempotent`, `test_cas_simulated_stale_write`; `reassigned_from` preservation |
| 8 | idempotent task and assignment commands | ✅ | `test_complete_already_completed_idempotent`, `test_cancel_already_cancelled_idempotent`, `test_expire_already_expired_idempotent`, `test_explicit_already_assigned_same_user_idempotent`, `test_same_assignee_idempotent_no_event` |
| 9 | outbox atomicity proven | ✅ | `test_failure_rolls_back_atomically`, `test_duplicate_job_key_single_outbox_row`, `test_emitter_failure_rolls_back_atomic`; one command = one tx (1 update + 1 event + 1 audit) |
| 10 | feature flag tested | ✅ | `test_automation_assignment_strategy_default_deal_scoped`, `test_automation_flags_env_scoped` (env `membership`), `test_rollback_flag_value_no_schema_change` |
| 11 | no scheduler/consumer dependency | ✅ | `AUTOMATION_SCHEDULER_ENABLED=False`; assignment-команды — чистые unit-команды, оркестрация не требуется для корректности |
| 12 | regression green apart from baseline | ✅ | automation + organization прогон — итог ниже |

### Вердикт: **PARTIAL**

**Закрыта B5-owned selection & assignment policy** (evidence 1–12): membership-
backed кандидаты, детерминированная цепочка, CAS, идемпотентность, outbox-
атомарность, флаг. Требование плана §18 «membership провайдер **или**
deal-scoped + audit» удовлетворено на уровне deal-scoped + audit
(`role_pool_unscoped` / `capability_unavailable` в аудите).

**НЕ закрыто (runtime wiring — S8/S9, вне этого слайса):**
- 3 consumer'а НЕ на `execute_job` — notification-only путь с hardcoded
  recipient `5055acf6…` (N5); `assign_deal_scoped`/`assign_explicit`/
  `assign_role_pool` — **0 production-вызовов** (grep вне tests).
- M3 coexistence (дубли при параллельном старом/новом пути) не тестировался.
- ADR-054 остаётся Draft → флаг остаётся `deal_scoped`; `membership`-режим —
  только после ADR-054 в проде + consumer wiring (§flag, plan §15).
- API-часть G6 (план P9, gate G6) заблокирована `get_current_user` stub (E8).

**Нужно для полного G6:** S8 — rewire 3 consumer'ов на `execute_job` + N5
(замена hardcoded recipient через AssignmentService) + проверка org в payload
(§13) + M3 coexistence-тесты; затем ADR-054 Accepted; E8 (auth) для P9.

---

## §S3 — ReminderService + EscalationService + G4 evidence (этот слайс)

**Commits:** `5a9ff26` (S3 ReminderService core), `43d46bd` (S3 EscalationService
core), `feat(b5): S3 integration tests, docs, Gate G4` (этот слайс).

### Статус компонентов

| Компонент | Статус | Evidence |
|-----------|:------:|----------|
| ReminderService lifecycle | ✅ schedule/send/ack/cancel | `reminder_service.py` (core `5a9ff26`); интеграция — `test_s3_integration.py` (15 тестов) |
| EscalationService lifecycle | ✅ trigger/resolve/dismiss | `escalation_service.py` (core `43d46bd`); интеграция — `test_s3_integration.py` |
| Notification boundary (N1–N4) | ✅ org/recipient/dedup/provenance | `test_notification_request_boundary_org_recipient_dedup`, `test_no_hardcoded_recipient_any_request`, `test_escalation_trigger_without_recipient_no_system_inference` |
| Claim semantics (execution) | ⏳ deferred → execution-core S6 | runtime claiming loop (SKIP LOCKED multi-worker, crash re-claim, lease) — P5/S5, план §18/§16 |
| Scheduler | ⛔ не включён | `AUTOMATION_SCHEDULER_ENABLED=False` (с S1); S3-команды — чистые сервисные команды, оркестрация не требуется |
| Consumers | ⛔ без изменений | 3 consumer'а на notification-only пути с hardcoded recipient (S8) |
| R5 | ⛔ UNRESOLVED | sla-overdue-checker фикс / health (план P6) |
| G6 | ⛔ остаётся PARTIAL | §G6: открыты consumer migration (S8), hardcoded recipient (N5), M3, ADR-054, API/auth (E8) |

### Интеграционный тест-файл

`backend/tests/unit/automation/test_s3_integration.py` (новый, 15 тестов, ~1000
строк): реальные SQLAlchemy-адаптеры (task/reminder/escalation repositories) +
реальный outbox-эмиттер + `SQLAlchemyTransaction` на SQLite in-memory harness
(диалект-оверврайд PG UUID; та же конвенция, что `test_automation_repositories.py`
/ `test_task_events.py`). Notification-request boundary — test-only
`notification_requests` таблица (raw DDL в файле): production N1 writer (план §14,
S9) будет писать в `notifications`; boundary DTO и его транзакционная семантика —
собственность S3, доказана на реальных строках (rollback убирает request-строку).

### ADR-043 blockers — evidence этого слайса

| Блокер | Статус | Evidence |
|--------|:------:|----------|
| B1 (нет user↔org membership) | частично | без изменений с S2 P2: runtime membership ЕСТЬ (G0-B); полное снятие — G6 (ADR-054 accepted, §19 плана) |
| B5 (god-service) | прогресс | ReminderService ≠ EscalationService ≠ TaskOrchestrator — раздельные модули, раздельный ownership; интеграционный файл гоняет все три через общий стек без god-object |
| Hardcoded recipient (N5) | **новые данные** | сервисная граница чиста: `test_no_hardcoded_recipient_any_request` (user_id == резолвнутый получатель, никогда SYSTEM_UUID) и `test_escalation_trigger_without_recipient_no_system_inference` (NULL user_id, org присутствует, N3) — константа/system-fallback отсутствует в boundary. Production-потребители (consumer'ы) всё ещё hardcode `5055acf6…` — снятие N5 — S8 |

---

## §G4 — Gate G4 evaluation (этот слайс)

**Определение gate (plan §18):** «G4 — Claiming/idempotency crash tests:
multi-worker SKIP LOCKED; leader crash mid-tick → re-claim; claim expiry recovery;
duplicate event → 1 агрегат; UNIQUE(job_key,attempt) conflict handling».

### Evidence matrix

| # | Требование | Статус | Evidence |
|---|------------|:------:|----------|
| 1 | lifecycle CAS | ✅ | `test_escalation_resolve_dismiss_cas` (TRIGGERED→RESOLVED, repeat resolve no-op, RESOLVED→DISMISSED frozen-invalid), `test_reminder_send_after_ack_rejected_no_duplicate`, `test_reminder_acknowledge_cancel_lifecycle_outbox` (repeat ack no-op, cancel on CANCELLED no-op) |
| 2 | idempotency (duplicate event → 1 агрегат) | ✅ | `test_task_create_idempotent_no_duplicate_outbox` (t1==t2, 1 outbox row), `test_escalation_trigger_notification_and_outbox_atomic` (deterministic job_key replay → SAME escalation id, 1 request, 1 event), `test_reminder_send_notification_and_outbox_atomic` (repeat send no-op, dedup N4) |
| 3 | org isolation | ✅ | `test_cross_org_operations_not_found_full_stack` (cross-org complete/send/resolve → AutomationNotFound, org A state untouched), `test_second_org_isolated_workflow`, `test_reminder_schedule_cross_org_task_rejected_atomic` (rollback: no row/request/outbox residue) |
| 4 | notification boundary | ✅ | `test_notification_request_boundary_org_recipient_dedup` (org ALWAYS present I5/I17, resolved recipient N3, stable dedup_key N4, UTC requested_at I18, no workflow linkage W1) |
| 5 | no hardcoded recipient | ✅ | `test_no_hardcoded_recipient_any_request`, `test_escalation_trigger_without_recipient_no_system_inference` (NULL user_id, org STILL present) |
| 6 | outbox atomicity | ✅ | `test_reminder_send_outbox_failure_rolls_back_atomic` (emitter fail → reminder stays PENDING, request row GONE, no sent row — real DB rows), `test_escalation_trigger_notification_and_outbox_atomic` (one tx: row + request + event) |
| 7 | claim-token / send-CAS | ✅ | `test_reminder_send_notification_and_outbox_atomic` (send = атомарный CAS `PENDING AND sent_at IS NULL` → SENT; repeat — idempotent no-op), `test_reminder_send_after_ack_rejected_no_duplicate` (после ACK send rejected, request row не создаётся), repo CAS read-back (S1 §4) |
| 8 | scheduler independence | ✅ | `AUTOMATION_SCHEDULER_ENABLED=False` (config с S1); S3-команды — чистые сервисные команды, корректность не зависит от оркестрации |
| 9 | regressions | ✅ | automation 394 + organization 164 = 558 passed (прогон ниже); alembic current == heads == 054; `import main` OK |

### Вердикт: **PARTIAL**

**Закрыто (idempotency-измерение G4, plan §18):** детерминированный job_key
(duplicate → 1 агрегат, 1 событие, 1 request — task/reminder/escalation),
CAS-lifecycle (reminder send/ack/cancel; escalation trigger/resolve/dismiss),
org-изоляция на всём S3-стеке, outbox-атомарность (rollback реальных строк при
отказе эмиттера), notification boundary без hardcoded-получателя (N3),
scheduler-независимость.

**НЕ закрыто (runtime claiming loop — P5/S5, план §18/§16):** multi-worker
SKIP LOCKED claiming (2 сессии, одна строка — один воркер), leader crash mid-tick
→ re-claim, claim expiry recovery, lease-механика, `UNIQUE(job_key, attempt)`
conflict handling на живом PG. Интеграционный файл S3 гоняет один session/один
воркер на SQLite — мульти-воркерный claim-цикл требует живого PG + параллельных
сессий. Обоснование дефера: claim-протокол живёт в execution-core
(ScheduleService + AutomationExecutionService, S5/S6), а не в Reminder/
EscalationService — этот слайс закрывает всю command-семантику сервисов;
runtime-цикл закрепляется crash-тестами в S6.

**Нужно для полного G4:** S5/S6 — multi-worker claiming (SKIP LOCKED, advisory
lock, leader crash re-claim, claim expiry), затем crash-тесты на живом PG.

---

## §S6-P3 — Execution core final: recovery + DLQ + observability (этот слайс)

**Commits:** `352a20f` (S6 durable claiming), `3023679` (S6 execution service and
handlers), `feat(b5): S6 execution core — recovery, DLQ, observability, docs`
(этот слайс).

### Статус компонентов

| Компонент | Статус | Evidence |
|-----------|:------:|----------|
| Multi-worker claiming | ✅ | `claim_due_work`: `SELECT … FOR UPDATE SKIP LOCKED` + per-row CAS (портируемый guard на любом диалекте), детерминированный порядок, bounded batch; чужой воркер не забирает строку — `test_claim_from_another_worker_rejected` |
| Claim token | ✅ | `claim_token` (uuid4, UNIQUE) на строке; CAS `mark_running` (token + status CLAIMED→RUNNING); stale/foreign token → CONFLICT — `test_stale_claim_token_rejected_conflict`; повторный ack того же токена → `NO_OP_IDEMPOTENT_SUCCESS` — `test_repeated_success_same_token_is_idempotent_noop` |
| Crash recovery | ✅ | `AutomationRecoveryService.recover_expired_claims`: истёкший lease (CLAIMED/RUNNING) → RETRYABLE_FAILED + attempt+1 (R1 backoff) либо ABANDONED + DLQ; single CAS re-check lease; lost race → skip; handler никогда не запускается inline — `test_crash_after_claim_recovered`, `test_crash_after_running_recovered`, `test_failure_window_lost_ack_recovery_no_duplicate`, `test_two_recovery_workers_never_recover_same_row`, `test_success_ack_wins_over_recovery_cas` |
| Execution idempotency | ✅ | ID2/ID5: lookup-first на `UNIQUE(job_key, attempt)` — `test_create_attempt_idempotent_returns_existing`; ID3: success-check до handler → no-op — `test_repeated_execution_does_not_duplicate_request`, `test_event_id_preserved_reemission_idempotent` |
| Retry persistence | ✅ | history row (этот attempt) финализируется `next_attempt_at=NULL` — никогда не re-claimable (R5-след), attempt+1 PENDING создаётся в ТОЙ ЖЕ транзакции — `test_retryable_failure_schedules_attempt_plus_one`, `test_retry_count_increments_and_backoff_grows` |
| Permanent failure + DLQ | ✅ | poison (classification вне retryable allowlist / attempts исчерпаны / unknown handler / unbuildable descriptor) → `_ack_permanent`: строка + `DeadLetterCreatedEvent` + DLQ-строка атомарно — `test_poison_ack_creates_dead_letter_atomically`, `test_permanent_failure_poison_with_dlq_seam`, `test_retryable_allowlist_is_not_everything`, `test_org_and_not_found_are_permanent`, `test_unknown_handler_is_poison`, `test_unbuildable_claim_unknown_work_type_poisoned` |
| Org isolation | ✅ | org-scoped repo-методы (I17/O1): cross-org → не найдено/не тронуто; DLQ сохраняет org, system-tenant отдельно — `test_dlq_org_preserved_and_system_tenant_separate` |
| Handler delegation | ✅ | registry dispatch (closed set, без dynamic import по строке); `_handler_instances` инъекция; handler выполняется ВНЕ транзакций исполнения — `test_handler_failure_classification_passthrough`, `test_claimed_reminder_execution_notification_once`, `test_escalation_execution_triggers_once` |
| Observability | ✅ | `AutomationMetrics` (bounded inventory §17.2, без org/work-лейблов §11.2) + `AutomationHealthBuilder` (org-less агрегат I28 — counts, никогда rows) — §наблюдаемость ниже |
| Scheduler | ⛔ не включён | `AUTOMATION_SCHEDULER_ENABLED=False`; execution core — чистые сервисные команды (claim → execute → ack), корректность не зависит от оркестрации |
| Leader election | ⛔ не требуется | протоколу достаточно SKIP LOCKED + lease + CAS (multi-worker safety доказана тестами); лидер-выборы вне scope |
| Consumers | ⛔ без изменений | 3 consumer'а на notification-only путях с hardcoded recipient (S8/S9) |
| R5 | ⛔ UNRESOLVED | sla-overdue-checker фикс / health (план P6) |
| Notifications | ⛔ не закрыто | N1-писатель (notification-request writer) — S9 |

### Recovery semantics (S6 part 3, план §7.3)

- Сканирование: истёкшие lease (`claim_expires_at <= now`) со статусом CLAIMED/RUNNING,
  `FOR UPDATE SKIP LOCKED`, bounded batch, детерминированный порядок.
- Решение ДО CAS: attempts остались → retryable; `attempt >= max` → abandon.
- Один CAS на строку: статус всё ещё активен И lease всё ещё истёк; claim-поля
  (claimed_by/claim_token/claimed_at/claim_expires_at) очищаются атомарно —
  безопасный release stale-токена. Проигравший гонку → skip, никогда не ошибка.
- Retryable: history row → RETRYABLE_FAILED (`next_attempt_at=NULL`), attempt+1 →
  PENDING с `next_attempt_at = now + backoff` (R1, jitter от execution_key) — одна
  транзакция.
- Abandon: row → ABANDONED (терминальный) + DLQ-строка в той же транзакции
  (rollback убирает оба) — `test_dlq_abandon_atomicity_rollback_removes_both`,
  `test_recovery_exhaustion_abandons_and_dead_letters`.
- Флаг `automation.recovery` off → ноль мутаций — `test_recovery_disabled_mutates_nothing`,
  `test_recovery_flag_off_never_mutates_rows`. Per-row atomicity: падение одной
  строки откатывает только её — `test_recover_row_failure_rolls_back_only_that_row`.
- Повторный recovery идемпотентен — `test_repeated_recovery_idempotent`.

### DLQ criteria (кто попадает в dead letter)

1. **Poison в ack-пути**: classification вне retryable allowlist (UNKNOWN,
   INVALID_PAYLOAD, org/not-found — `test_org_and_not_found_are_permanent`) или
   попытки исчерпаны в момент ack (`test_retry_exhaustion_goes_permanent_with_dlq`);
   unbuildable descriptor (unknown work_type / нет work_id) — `test_invalid_payload_no_work_id_poisoned`.
2. **Recovery exhaustion**: истёкший claim при `attempt >= max` → ABANDONED + DLQ.
3. Атомарность: DLQ-строка + `DeadLetterCreatedEvent` + финализация строки — один
   tx (`test_execution_ack_atomicity_rollback_removes_dlq`); duplicate permanent
   ack → одна DLQ-строка (`test_duplicate_permanent_ack_idempotent_single_dlq_row`);
   без DLQ-writer'а — seam skip (`test_no_dlq_writer_wired_skips_seam`).

### Transaction boundaries (S6 part 3)

- **Claim** — `claim_due_work` единственный repo-метод, владеющий своим COMMIT
  (deviation от flush-only конвенции, требуется claiming-протоколом): во время
  handler'а работу защищает lease, а не транзакция.
- **Tx A** — `mark_running`: CAS CLAIMED→RUNNING + `execution.started` event +
  audit, commit.
- **Handler run** — ВНЕ любой транзакции исполнения.
- **Tx B** — ack: finalize + outcome event + audit (+ DLQ-строка для permanent)
  одним commit; отказ эмиттера/audit → rollback реальных строк —
  `test_outbox_atomicity_emitter_failure_rolls_back_ack`,
  `test_outbox_atomicity_rollback_removes_event`.
- **Recovery** — одна транзакция на строку (CAS → retry/abandon + DLQ + события).

### Observability (план §17)

- `AutomationMetrics` — stdlib-only in-memory агрегатор, bounded inventory §17.2:
  8 counters / 3 durations / 4 gauges; НЕТ org/work-лейблов (§11.2 high-cardinality
  rule) — `test_no_org_or_work_labels`.
- Counters фиксируются ТОЛЬКО на committed outcomes (после commit Tx B) —
  `test_full_stack_counters_increment_on_committed_outcomes` (real stack: execution
  + recovery + SQLAlchemy-адаптеры). No-op успехи (ID3 / повторный ack того же
  токена) тоже считаются в `succeeded_total` ровно один раз —
  `test_claim_conflict_counter_on_lost_mark_running_cas`.
- `claim_conflict_total` — lost mark-running CAS → CONFLICT (stale/foreign token).
- Durations: `execution_duration` (started_at → ack), `claim_latency` (claim →
  ack), `retry_delay` (backoff) — `test_durations_recorded`.
- `AutomationHealthBuilder` — org-less агрегат (I28): флаги + due count + stale
  claims + DLQ backlog + backlog age, counts никогда rows —
  `test_health_snapshot_counts_and_flags`, `test_health_snapshot_org_less_and_empty_queue`.

### ADR-043 blockers — evidence этого слайса

| Блокер | Статус | Evidence |
|--------|:------:|----------|
| B1 (нет user↔org membership) | частично | без изменений с S2/S3: runtime membership ЕСТЬ (G0-B); execution core org-scoped (I17/O1) — cross-org claim/execute/recover не находит и не мутирует; полное снятие — G6 (ADR-054 accepted, §19 плана) |
| B5 (god-service) | прогресс | AutomationExecutionService и AutomationRecoveryService — отдельные модули с раздельным ownership; handler-делегация через registry (closed set); ни один сервис не тянет чужой lifecycle |
| Execution-identity без системного пользователя | ✅ (ADR-054 §2.9) | `SourceIdentity.system()` в ExecutionContext — actor-поля NULL, никогда SYSTEM_USER_ID row; события несут execution/org identity (I4/I5), не пользователя |

### ADR-054

Остаётся **Draft** (формальный review pending, §19 плана). Integration evidence
этого слайса: execution/recovery события и audit используют system-actor конвенцию
§2.9 (NULL actor-поля), org всегда присутствует (I5); принятие — после
формального review + B5 G6.

### Follow-up (зафиксировано, НЕ блокер)

- `DeadLetterCreatedEvent.execution_id`: sentinel `UUID(int=0)` когда execution
  неизвестен — уже используется при эмиссии (`recovery_service.py`:
  `execution_id or UUID(int=0)`); TODO — задокументировать sentinel-значение
  в контракте события (`contracts.py`, dead_letter.created).

### Тесты

`PYTHONPATH=. backend/.venv/bin/python -m pytest backend/tests/unit/automation/
--asyncio-mode=auto -q` → **535 passed, 0 failed** (512 baseline + 23 новых:
16 recovery + 7 observability; execution service — 37 из `3023679`).
`PYTHONPATH=.:backend python -c "import main"` → OK.

### Gates

**G4 (plan §18) / G7 — execution/claiming core: CLOSED (service/runtime-core
portion).**

**Закрыто:** multi-worker claiming (SKIP LOCKED + per-row CAS, 2 воркера/2 сессии),
claim token (CAS + idempotent re-ack), crash recovery (истёкший lease → retry/DLQ,
ack-wins-over-recovery), execution idempotency (ID2/ID3/ID5, `UNIQUE(job_key, attempt)`),
retry persistence (history row + attempt+1 атомарно), permanent failure + DLQ
(poison/max-attempts/recovery-exhaustion, атомарно), org isolation, handler
delegation, no scheduler dependency.

**НЕ закрыто:** scheduler (офф; S5 ScheduleService — backlog), leader election
(протоколу не требуется — SKIP LOCKED + lease достаточно), consumers (S8/S9),
R5 (P6), notifications (S9).

---

## §S5 — Scheduler runtime: leader election + reconciliation + dispatch bootstrap + restart safety (этот слайс)

**Commits:** `d14ec5e` (S5a — advisory-lock leader election), `3124fcc` (S5b —
schedule reconciliation), `1005f6a` (S5c — dispatch/recovery callbacks +
bootstrap), `feat(b5): S5 scheduler — restart safety, docs, gate` (этот слайс).

### Статус компонентов

| Компонент | Статус | Evidence |
|-----------|:------:|----------|
| APScheduler runtime | ✅ инфраструктура, **DISABLED по умолчанию** | `AsyncIOScheduler` (in-process, asyncio); единственный `AsyncIOExecutor`, worker=1 (event loop); UTC (I18); `misfire_grace_time=300` (план §9), `coalesce=True`, `max_instances=1` — `SchedulerPolicy` (reconciliation.py) + `test_scheduler_runtime.py` (22) | 
| Leader election | ✅ | dedicated session-level advisory lock; ключ `advisory_lock_key(database_name)` = FNV-1a 64-bit от `realtoros:automation:scheduler:v1:{database_name}` (leadership.py); non-blocking `try_acquire`, connection-loss → leadership False немедленно (S5a), reconnect → re-acquire — `test_leadership.py` (34), `backend/tests/integration/test_scheduler_leadership.py` (12) | 
| Reconciliation | ✅ | canonical `automation_schedules` → local job set: paged full scan, per-row plan (allowlist-режект / unrunnable-skip), sync только своего namespace (`automation:schedule:{key}`), idempotent (added/updated/removed) — `test_reconciliation.py` (29) | 
| Dispatch/recovery callbacks | ✅ | internal APScheduler jobs `automation:internal:*` (`execution_dispatch`, `expired_claim_recovery`), bounded cadence; callback failure → logged+counted, никогда не роняет loop — `test_scheduler_runtime.py`, `test_dispatch.py` (28) | 
| Restart safety | ✅ | 14 crash/rolling/split-brain/connection-loss тестов на real S6 primitives + real APScheduler (fresh per worker), file-backed multi-connection SQLite — `test_scheduler_restart.py` (14/14) | 
| Migration head | ✅ 055 | `055_execution_lifecycle_states` (down_revision `054_organization_members`) — голова не менялась в S5 (persistence пришёл из S1) | 
| Consumers | ⛔ без изменений | 3 consumer'а на notification-only путях (S8/S9) | 
| R5 | ⛔ UNRESOLVED | sla-overdue-checker фикс / health (план P6) | 
| Notifications | ⛔ не закрыто | N1-писатель (notification-request writer) — S9 | 
| Public APIs | ⛔ заблокированы | `automation.api` off; health_snapshot — без публичного endpoint'а | 

### APScheduler architecture (документированная политика)

- **Класс** — `AsyncIOScheduler` (in-process, asyncio): рантайм async end-to-end
  (async repository / election / dispatch); threaded `BackgroundScheduler` не
  нужен. Тот же family, что legacy `core/scheduler.py`.
- **Executor** — один default `AsyncIOExecutor`; worker count 1 (сам event
  loop); concurrency governed loop'ом, `max_instances=1` запрещает
  self-overlap.
- **Timezone** — UTC (I18): каждое datetime на границе — aware UTC;
  naive → reject (`require_utc_aware`).
- **misfire_grace_time=300 s** (план §9; сохранено для SystemJob
  compatibility); scan-based tick correctness от него не зависит.
- **coalesce=True**: у recurring-расписания максимум ОДИН catch-up run после
  downtime; пропущенные интервалы не backfill'ятся (M8).
- **Startup** — jobs регистрируются (reconcile) с явным `next_run_time` из
  canonical-строки (I21a restore); `start()` начинает с этих якорей.
- **Shutdown** — `release()`: стоп reconcile loop → `shutdown(wait=False)`
  (in-flight fires abandoned; следующий boot восстанавливает из canonical —
  идемпотентно) → election освобождает advisory lock.

### Leader election

- Dedicated **session-level advisory lock** (PostgreSQL `pg_advisory_lock`
  семантика; production adapter — `backend/infrastructure/automation/postgres_lock.py`).
  Один lock key на весь кластер: `advisory_lock_key(database_name)`.
- `LeaderElection`: `tick()` → `try_acquire` (non-blocking) → `is_leader`;
  lease отсутствует — безопасность multi-worker даёт claiming layer (I20),
  lock только выбирает, кто гоняет reconcile/dispatch/recovery циклы (S2).
- **Connection loss** → `check_health` False → leadership False в ТОМ ЖЕ
  tick'е (никогда не диспатчить по stale in-memory флагу); reconnect →
  re-acquire (S5a state machine) — `test_connection_loss_stops_dispatch_and_reaquires`.
- Follower-idle: внутренние jobs fire и no-op (каждый цикл re-verify
  `is_leader`); `dispatch_now()`/`reconcile_now()`/`recover_now()` на
  фолловере → None.

### Reconciliation algorithm

1. Полный paged scan активных system-расписаний через repository PORT.
2. Per-row `_plan`: allowlist handler (иначе reject + problem), trigger
   buildable (иначе reject), unrunnable one-shot (ONCE без run_time / вне
   misfire grace) → skip.
3. Sync local job set (только namespace `automation:schedule:*`): add missing,
   remove-then-add при drift (APScheduler откладывает `replace_existing` для
   pending jobs — explicit remove корректен и в stopped, и в running
   состоянии), remove stale (paused/inactive/missing).
4. `next_run_at` НИКОГДА не пишется reconciler'ом — читается из persisted
   строки и mirror'ится на job; recomputation — за tick'ом (M8 coalesce).
5. Идемпотентность by construction: повторный reconcile — no-op.
6. System-only (O6): `automation_schedules` без `organization_id`; tenant —
   отдельный repo path + отдельный job-id namespace (strict-scope, freeze §4.6).

### Scheduler vs claiming vs idempotency (I20–I23)

- Canonical `automation_schedules` = SOURCE OF TRUTH (I21/I21a); APScheduler
  in-memory jobstore = EXECUTION ONLY, никогда truth.
- Duplicate-work prevention ACROSS workers — **claiming layer** (I20, S6
  SKIP LOCKED + per-row CAS), НЕ `max_instances` (тот — только self-overlap).
- ID2: `UNIQUE(job_key, attempt)` — duplicate callback (same occurrence) →
  одна durable строка.
- ID3: SUCCESS-check до handler → повторное исполнение no-op.
- N4: business dedup — повторный send для того же job_key → no-op (side
  effect защищён на уровне агрегата).
- Restart-семантика целиком выводится из persistence + idempotency, а НЕ из
  APScheduler in-memory состояния (доказано 14 тестами).

### Misfire semantics (M8)

- `misfire_grace_time=300`: опоздавший fire в пределах grace → выполняется
  (catch-up); за пределами → пропущен, НЕ backfill.
- `coalesce=True`: серия пропущенных интервалов → один catch-up run.
- One-shot (ONCE): за пределами misfire grace → exhausted → local job
  удаляется reconcile'ом, никогда не fire'ится поздно.
- Scan-based tick correctness от misfire не зависит — tick сам решает, что
  due (дополнительная страховка поверх APScheduler).

### Restart behavior (S5d — доказано 14 тестами)

- Leader умер до callback → новый leader reconcile'ит из canonical (I21a
  restore) — `test_new_leader_reconciles_from_canonical_after_leader_death`.
- Duplicate callback (умер mid-persist, re-fired после restart) → ОДНА
  durable occurrence (ID2) — `test_duplicate_callback_after_restart_single_durable_occurrence`,
  `test_duplicate_callback_before_restart_single_occurrence`.
- Occurrence persisted, но не заклеймлена → следующий dispatch cycle
  забирает и исполняет — `test_restart_does_not_lose_due_occurrence`.
- Leader умер после claim → S6 recovery re-queue (attempt+1), следующий
  dispatch исполняет ровно один раз — `test_leader_dies_after_claim_recovery_reattempts_once`.
- Leader умер после handler success до ack → recovery re-executes,
  business-idempotent handler НЕ даёт второго side effect —
  `test_leader_dies_after_handler_success_before_ack_no_duplicate`.
- Duplicate dispatch ticks → без дублирования исполнения —
  `test_duplicate_dispatch_ticks_no_duplicate_execution`.
- Reconcile-сходимость идемпотентна — `test_reconcile_after_restart_is_idempotent_deterministic_job_ids`.

### Rolling deployment

- **Graceful**: A (old) leader, B (new) follower → A `release()` (reconcile
  loop stop → APScheduler down → advisory lock released) → B acquire →
  reconcile → dispatch durable work ОДИН раз; нет ни duplicate, ни stuck
  claims — `test_graceful_takeover_work_intact_no_duplicate_no_stuck`.
- **Crash**: A умирает без release (connection death освобождает session
  lock) → B acquire → restore из persistence —
  `test_crash_takeover_new_version_reconciles_and_dispatches`.
- **Split-brain overlap** (оба воркера верят, что leader) → durable claiming
  layer (S6 CAS) — финальная защита: каждая строка исполняется ровно один
  раз — `test_split_brain_both_leaders_durable_claim_is_final_protection`.

### Feature flags matrix (scheduler ↔ S6)

| Флаг (config.py) | Default | Роль | Зависимости |
|------------------|:-------:|------|-------------|
| `automation.scheduler` (`AUTOMATION_SCHEDULER_ENABLED`) | **False** | главный рубильник S5; off = scheduler down (rollback) | — |
| `automation.scheduler-leader` | **False** | election; off → никогда leader | scheduler |
| `automation.scheduler-reconcile` | True | reconcile loop + I21a restore (S5b shipped) | scheduler + leader |
| `automation.scheduler-dispatch` | **False** | bounded dispatch cycle | scheduler + leader + S6 `automation.claiming` + `automation.execution` |
| `automation.scheduler-recovery` | **False** | expired-claim recovery cycle | scheduler + leader + S6 `automation.recovery` |
| `automation.claiming` / `automation.execution` / `automation.recovery` (S6) | **False** | claiming/execution/recovery core | — |

S6 dependency matrix проверяется ВНУТРИ циклов (`ExecutionDispatchLoop.enabled`,
`ExpiredClaimRecoveryLoop.enabled`) — флаги нельзя «собрать» в невалидную
комбинацию; disabled → explicit no-op cycle, ноль мутаций.

### Observability (план §17.2, org-less)

- Gauges: `scheduler_leader`, `registered_jobs`, `last_success_timestamp`,
  `db_connection_state`.
- Counters: `leadership_acquired_total`, `leadership_lost_total`,
  `election_failures_total`, `reconciliation_total`,
  `reconciliation_failures_total`, `dispatch_cycles_total`,
  `dispatch_failures_total`, `recovery_cycles_total`, `recovery_failures_total`.
- `health_snapshot()` — org-less `SchedulerHealthSnapshot` (I28), БЕЗ
  публичного endpoint'а (`automation.api` off).
- Gauge `scheduler_leader` синкается только `_sync_leader_metrics()` внутри
  runtime-циклов (acquire/dispatch/recover/lose/release) — не в ручном
  election tick'е (зафиксировано в `test_new_leader_health_snapshot_reflects_restart`).

### Запись: APScheduler — infrastructure, DISABLED по умолчанию

- S5 реализован как **инфраструктура**: runtime constructible без start'а,
  все флаги off по умолчанию; production-кода, использующего scheduler,
  НЕТ (grep: `AutomationSchedulerRuntime`/`LeaderElection`/`ScheduleReconciler`
  — только services/automation + тесты; `import main` — OK).
- Consumers **не менялись**; R5 **не закрыт**; notification delivery **отсутствует**;
  публичные API **заблокированы**. Rollback = флаг off (план §15).

### ADR-043 blockers — evidence этого слайса (только новые)

| Блокер | Статус | Evidence (новое в S5) |
|--------|:------:|----------|
| B1 (нет user↔org membership) | без изменений | S5 — system-wide (O6), org-измерения нет и не требуется; runtime membership по-прежнему из G0-B |
| B5 (god-service) | прогресс | `AutomationSchedulerRuntime` / `LeaderElection` / `ScheduleReconciler` / `ExecutionDispatchLoop` / `ExpiredClaimRecoveryLoop` — отдельные модули с раздельным ownership; runtime владеет lifecycle, циклы — bounded команды; ни один сервис не тянет чужой lifecycle |
| B6 (API-контракт устарел) | без изменений | публичные API по-прежнему off; `health_snapshot` без endpoint'а — новых контрактов не добавлено |

### ADR-054

Остаётся **Draft** (формальный review pending, §19 плана). Integration evidence
S5: `SourceIdentity.system()` (actor-поля NULL, никогда SYSTEM_USER_ID row),
system-actor конвенция §2.9; принятие — после формального review + B5 G6.

### Тесты

`PYTHONPATH=. backend/.venv/bin/python -m pytest backend/tests/unit/automation/
--asyncio-mode=auto -q` → **665 passed, 0 failed** (651 baseline + 14 новых
restart-safety). Restart suite: **14/14**.
`backend/tests/integration/test_scheduler_leadership.py` → **12 passed**.
`PYTHONPATH=.:backend python -c "import main"` → OK.

### Gate — scheduler / leader-election (plan §18)

**Evidence matrix (14 bullets — restart-safety suite):**

1. `test_new_leader_reconciles_from_canonical_after_leader_death` — лидер умер до callback; новый лидер восстанавливает local job set из canonical (I21a), якорь = persisted `next_run_at`.
2. `test_reconcile_after_restart_is_idempotent_deterministic_job_ids` — повторный reconcile после restart — no-op; детерминированный job id.
3. `test_duplicate_callback_after_restart_single_durable_occurrence` — duplicate callback (тот же occurrence) → одна durable строка (ID2).
4. `test_restart_does_not_lose_due_occurrence` — persisted occurrence переживает restart; новый лидер исполняет.
5. `test_leader_dies_after_claim_recovery_reattempts_once` — claim → смерть → recovery re-queue (attempt+1) → ровно одно исполнение, 0 stuck.
6. `test_leader_dies_after_handler_success_before_ack_no_duplicate` — документированное failure window (plan §7.2): lost ack → re-execute → N4: один side effect.
7. `test_duplicate_dispatch_ticks_no_duplicate_execution` — duplicate tick'и не дублируют исполнение.
8. `test_duplicate_callback_before_restart_single_occurrence` — duplicate tick в старом процессе → одна occurrence для нового лидера.
9. `test_graceful_takeover_work_intact_no_duplicate_no_stuck` — rolling: graceful shutdown → lock released → B acquire → reconcile → dispatch once.
10. `test_crash_takeover_new_version_reconciles_and_dispatches` — crash takeover: connection death освобождает session lock; B восстанавливает из persistence.
11. `test_split_brain_both_leaders_durable_claim_is_final_protection` — overlap worst-case: S6 CAS — каждая строка исполняется ровно один раз.
12. `test_connection_loss_stops_dispatch_and_reaquires` — DB loss → leadership False немедленно, dispatch stops; reconnect → re-acquire → работает.
13. `test_connection_loss_after_claim_no_stuck_claim_after_takeover` — claim + DB death → recovery возвращает expired claim в очередь; 0 stuck после takeover.
14. `test_new_leader_health_snapshot_reflects_restart` — org-less health snapshot (I28) после takeover; `scheduler_leader` gauge синкается runtime-циклами.

**Вердикт: scheduler / leader-election portion — CLOSED.** Доказано:
restart-safety (14), reconciliation idempotency (29), election state machine
(34), runtime cycles (22), integration leadership на реальном lock (12);
приложение импортируется; S5 — инфраструктура, off по умолчанию.

**PARTIAL (остальное):** consumers (S8), R5 (P6), notifications (S9), public
APIs (S9), ADR-054 acceptance (G6), ADR-043 acceptance (G8) — НЕ закрываются
этим слайсом.

---

## §S7 — Notification slice: durable NotificationGateway + delivery contract + gate evaluation (этот слайс)

**Commits:** `d6886ba` (S7a — аудит/ownership/model decision), `81b3798` (S7b —
migration 056 + durable `SQLAlchemyNotificationGateway`), `fc911ac` (S7c —
observability + delivery contract), `docs(b5): S7 notification — tracker, gate
evaluation` (этот слайс). Документ: `s7-notification.md` (S7a–S7d).

> Нумерация: «S7» здесь = notification slice родительской задачи (НЕ plan-овый
> S7 = Retry/DLQ — тот закрыт в S6-P3). В терминах плана закрыт N1
> notification-request writer (plan §14, tracker S9/S10), gate G4 (частично).

### Статус компонентов

| Компонент | Статус | Evidence |
|-----------|:------:|----------|
| Canonical ownership (D1) | ✅ reuse `notifications` | s7-notification.md §2/§3; freeze N1; plan §14; новая таблица НЕ создана, dual-write нет |
| Request persistence (N1 writer) | ✅ **REAL** | production `SQLAlchemyNotificationGateway` → `notifications` (056), flush-only, tx caller'а: `test_create_request_persists_full_row`, `test_reminder_send_durable_request_one_tx`, `test_escalation_trigger_durable_request` |
| Migration 056 | ✅ head | 10 additive NULLABLE колонок + partial UNIQUE `uq_notifications_dedup_key` + composite `(organization_id, status)` + `user_id` drop NOT NULL (guarded downgrade); `alembic current == heads == 056`; `test_automation_migrations.py` |
| Org scope mandatory (I5/I17) | ✅ | org-less request → `SourceOrganizationMissing` (`test_org_required`); cross-org recipient → `NoEligibleCandidate` (`test_foreign_org_recipient_rejected`); `test_cross_org_reminder_cannot_create_request`, `test_escalation_cross_org_no_request` |
| Dedup (N4) | ✅ | org-namespaced stored key `{org}:{dedup_key}` (org-local scope, `test_org_local_dedup_scope_no_collision`, `test_cross_org_request_lookup_impossible`) + partial UNIQUE backstop 056 + SAVEPOINT race-guard (`test_uniqueness_enforced_db_backstop`, `test_unique_violation_backstop_resolves_race`); conflicting duplicate → `DuplicateCommand` |
| Reminder/Escalation atomic | ✅ | request + CAS-переход + outbox-событие + audit — одна tx; rollback убирает строку и событие (`test_rollback_removes_mutation_request_outbox`) |
| Retry ownership split (D6) | ✅ | S6 владеет execution-retries (trigger), Notification domain — provider-retries (deferred); persist request = ack trigger-ответственности: повторный send/execute — стабильный no-op (`test_repeated_execution_no_duplicate`, `test_escalation_duplicate_job_key_no_second_request`, `test_dedup_keeps_scan_single_row_per_request`) |
| Recipient semantics (N3) | ✅ | resolved-at-creation `user_id`; `None` — стабильный исход (056, escalation без получателя); SYSTEM_USER_ID никогда tenant-recipient (`test_system_user_id_rejected_as_recipient`); membership backstop defense-in-depth с capability-unavailable pass-through |
| Delivery (D3) | ⛔ **DEFERRED** | B5.6+; S7c §12: контракт (status vocabulary `notification.requested.v1` = физический `pending`, delivery-scan predicate, org-изоляция) доказан БЕЗ delivery-кода (`test_delivery_never_invoked_by_automation`, `test_no_fake_delivery_worker_in_automation_path`) |
| Hardcoded recipient (D4) | ✅ **0 в gateway path** | gateway никогда не подставляет/не инферит получателя; hardcoded `5055acf6-…` остаётся ТОЛЬКО в 3 legacy consumer'ах → S8 |
| Feature flag | ✅ off | `AUTOMATION_NOTIFICATION_REQUESTS_ENABLED=False` (config.py:92; automation.notification-requests); disabled → explicit `NotificationRequestsDisabled`, без silent drop |
| Observability (S7c) | ✅ | 5 metrics (org-less, plan §11.2) + structured logs (%s only, AST-гард) + `NotificationHealthBuilder` + `SQLAlchemyNotificationRequestReader` (org-less агрегаты, I28); `test_metric_names_never_embed_org_ids` |
| Scheduler | ⛔ off | `AUTOMATION_SCHEDULER_ENABLED=False` — реализован, default-controlled (S5) |
| Consumers | ⛔ unmigrated | 3 legacy consumer'а на notification-only путях с hardcoded recipient (S8) |
| R5 | ⛔ UNRESOLVED | sla-overdue-checker фикс / health (plan P6) |
| Public APIs | ⛔ blocked | `get_current_user` stub (api/dependencies.py:35, E8) → P9 не зарегистрированы |

### Gate evaluation — G4 notification-request writer (N1) portion (plan §18/§16 P4)

Plan §18 не содержит отдельного gate «notification integration»: evidence N1
writer'а живёт под **G4 (частично)** (§16 P4: «notification-request writer (N1);
tx-boundary тесты (reminder+notification+event — один commit)»), а removal
condition флага `automation.notify` — «G6/G7: доставка проверена». Оценка
разделена ровно по этому контуру.

| # | Требование | Статус | Evidence |
|---|------------|:------:|----------|
| 1 | canonical durable request persistence operational | ✅ | production gateway → `notifications` (056), tx caller'а, flush-only; `test_create_request_persists_full_row`, `test_reminder_send_durable_request_one_tx` |
| 2 | real production NotificationGateway wired | ✅ | composition: `SQLAlchemyNotificationGateway` + production emitters в Reminder/EscalationService, NO test double; флаг off → явный disabled-mode |
| 3 | org scope mandatory | ✅ | `SourceOrganizationMissing` (org-less, I5/I17); cross-org recipient → `NoEligibleCandidate`; cross-org create невозможен (тесты выше) |
| 4 | dedup enforced in DB (partial UNIQUE) | ✅ | `uq_notifications_dedup_key` partial UNIQUE (056) + lookup-first + SAVEPOINT race backstop; org-namespaced ключи |
| 5 | Reminder/Escalation integration atomic | ✅ | `test_reminder_send_durable_request_one_tx`, `test_escalation_trigger_durable_request`, `test_rollback_removes_mutation_request_outbox` |
| 6 | execution retries НЕ дублируют requests | ✅ | ID3 + N4: `test_repeated_execution_no_duplicate`, `test_escalation_duplicate_job_key_no_second_request`; scan single-row per request |
| 7 | recipient semantics validated | ✅ | resolved-at-creation (N3), `None` стабилен, SYSTEM_USER_ID rejected, membership backstop (capability-unavailable pass-through) |
| 8 | hardcoded recipient absent из нового B5 path | ✅ | gateway не инферит/не подставляет получателя (D4); 0 hardcoded в gateway path; legacy 3 consumer'а — S8 |
| 9 | delivery ownership clear | ✅ | D3: delivery — Notification domain (B5.6+); Automation пишет только `requested`; контракт S7c §12 зафиксирован |
| 10 | observability implemented | ✅ | 5 counters/gauges org-less + structured logs + health snapshot; `test_metric_names_never_embed_org_ids` |
| 11 | regressions green | ✅ | automation unit **721 passed, 0 failed**; `import main` OK; `alembic current == heads == 056` |

### Вердикт: **G4 notification-request writer (N1) integration portion — CLOSED; delivery runtime gate — OPEN**

**CLOSED (integration, этот слайс):** durable request persistence REAL на
производственной таблице `notifications` (056), production gateway wired без
test doubles, org scope mandatory, dedup enforced в DB (partial UNIQUE +
org-namespaced ключи), Reminder/Escalation атомарность, execution-retries не
дублируют requests, recipient-семантика валидирована, hardcoded recipient = 0 в
новом B5 path, delivery ownership явно зафиксирован (D3), observability
реализована, регрессии зелёные. **НЕ overstate:** это закрытие
INTEGRATION-части (N1 writer + contract), НЕ delivery.

**OPEN (delivery runtime):** провайдерная доставка DEFERRED (D3, B5.6+) —
delivery worker'а нет, `sent.v1`/`delivered.v1`/failure-статусов нет,
`automation.notify` removal condition («G6/G7: доставка проверена») НЕ
выполнена. До delivery-контракта флаг `automation.notification-requests`
остаётся off (явный disabled-mode).

### ADR-043 blockers — evidence этого слайса (только новые)

| Блокер | Статус | Evidence (новое в S7) |
|--------|:------:|----------|
| B1 (нет user↔org membership) | частично | gateway org-scoped по построению (I5/I17): org ALWAYS required, foreign-org recipient rejected до записи; полное снятие — G6 (ADR-054 accepted, §19 плана) |
| B5 (god-service) | прогресс | `SQLAlchemyNotificationGateway` — отдельный инфраструктурный модуль (command-only, единственный публичный write-метод `create_request`); Reminder/Escalation handler'ы делегируют в owner-сервисы через composition; NO test double в production wiring |
| Hardcoded recipient (N5) | **новые данные** | 0 hardcoded в gateway path: SYSTEM_USER_ID rejected как tenant-recipient (`test_system_user_id_rejected_as_recipient`); gateway никогда не инферит получателя; 3 legacy consumer'а (sla_breach:89, compliance_check:90, checkpoint_reminder:95) — **S8** (plan §14 P8/M4) |

### ADR-054

Остаётся **Draft** (формальный review pending, §19 плана). Новое integration
evidence S7: gateway использует `OrganizationMembershipReader` (frozen port,
I27) как defense-in-depth backstop с `MembershipCapabilityUnavailable`
pass-through (G0-B; S3/S4 уже резолвят в орг сделки); SYSTEM_USER_ID никогда
tenant-recipient (ADR-054 §2.9); принятие — после формального review + B5 G6.

### Тесты

`PYTHONPATH=. backend/.venv/bin/python -m pytest backend/tests/unit/automation/
--asyncio-mode=auto -q` → **721 passed, 0 failed** (665 baseline + 56 новых:
40 gateway + 5 delivery-contract + 11 observability-расширений, включая AST-гард).
`PYTHONPATH=.:backend python -c "import main"` → OK.
`alembic current` == `alembic heads` == `056_notification_request_fields` (dev DB, один head).

### Files

- `backend/migrations/versions/056_notification_request_fields.py` (новый)
- `backend/infrastructure/automation/notification_gateway.py` (новый:
  `SQLAlchemyNotificationGateway` + `SQLAlchemyNotificationRequestReader`)
- `backend/infrastructure/automation/adapters.py` (+production Reminder/Escalation emitters)
- `backend/infrastructure/automation/composition.py` (+gateway/health wiring, no test doubles)
- `backend/models/notification.py` (+056 колонки)
- `backend/services/automation/errors.py` (+`NotificationRequestsDisabled` и др.)
- `backend/services/automation/observability.py` (+5 notification metrics, `NotificationHealthBuilder`)
- `backend/services/automation/ports.py` (+`NotificationRequestReader`)
- `backend/tests/unit/automation/test_notification_gateway.py` (40), `test_delivery_contract.py` (5), `test_automation_migrations.py`, `test_observability.py`, `test_dispatch.py` (AST-гард)
- docs: `s7-notification.md` (S7a–S7d)

### Remaining limitations

- **Provider delivery DEFERRED** (D3, B5.6+): нет delivery worker'а/provider-интеграции/статусного контура `sent/delivered/failed`.
- **Consumers unmigrated** (S8): 3 legacy consumer'а на notification-only путях с hardcoded recipient.
- **R5 UNRESOLVED** (plan P6): sla-overdue-checker фикс / health.
- **Public APIs blocked** (E8): `get_current_user` stub → P9 не зарегистрированы.
- **M3 coexistence** (параллельный старый/новый путь) не тестировался.
- **ADR-043/054** остаются Draft; G6/G8 не закрыты.
- Scheduler реализован, но default-controlled (off); флаг `automation.notification-requests` off до delivery-контракта.

### Рекомендованный следующий слайс (S8b — compliance_check migration)

1. **compliance_check_consumer** — rewire на B5 runtime (свой флаг `AUTOMATION_CONSUMER_COMPLIANCE_CHECK_ENABLED`, отдельный коммит).
2. **checkpoint_reminder_consumer** — то же (S8c, отдельный флаг/коммит).
3. **S8d** — M3 coexistence-тесты (дубли при переключении флагов), доки (ownership-matrix/current-state), G6 gate evaluation; затем удаление hardcoded recipient (`5055acf6-…` grep → 0 в production-коде, N5) → ADR-054 Accepted → G6.

---

## S8a — sla_breach consumer migration (этот слайс)

**Commit:** `feat(b5): S8a migrate sla_breach consumer to B5 runtime` (hash — см. §10).
**Slice docs:** `s8-consumer-audit.md` (аудит 3 consumer'ов, M3 refinement, org presence — все несут org).
**Scope guards:** S8b (compliance_check) / S8c (checkpoint_reminder) НЕ здесь; R5 (sla-overdue-checker, P6) НЕ закрыт; миграции нет (057 не создавалась), legacy-путь не удалён, глобального all-consumers флага нет.

### 1. M3 refinement (freeze §15 ↔ plan §14.3)

Coexistence = **flag-gated single-active-path**, НЕ dual-write: у каждого consumer'а свой флаг (`automation.consumer.sla-breach`, env `AUTOMATION_CONSUMER_SLA_BREACH_ENABLED`, default **False**); legacy-путь активен пока OFF (zero behavior change); ON переключает ТОЛЬКО этот consumer; **ровно один путь активен на событие** (никаких двойных side effects); rollback = disable флага → предыдущий путь возобновляется, **schema rollback не нужен**. Дубль-защита layered: BaseConsumer dedup + deterministic job_key (ID1/ID2 `UNIQUE(job_key, attempt)`) + S4/N4 notification dedup_key.

### 2. Что сделано

- **Аудит** (`s8-consumer-audit.md`): все 3 B5 consumer'а (sla_breach/compliance_check/checkpoint_reminder) — payload-схемы, org availability (✅ payload `organization_id` nullable присутствует у всех, producer change не нужен), hardcoded recipient `5055acf6-…`, tx-ownership, классификация production/legacy.
- **Config:** `AUTOMATION_CONSUMER_SLA_BREACH_ENABLED: bool = False`.
- **`SLABreachB5Adapter`** (ports-only: TaskOrchestrator S1, S6 attempt creator, AuditWriter, Clock; stdlib-only на module level, production builder `build_sla_breach_b5_adapter` — единственный infra-импорт, lazy, session-bound):
  - org резолвится EXPLICITLY из payload (I17) — никогда через nullable `deals.organization_id` (E2/B2);
  - org-less event → skip + audit (`sla_breach_b5_skip_no_org`); cross-org mismatch на существующем attempt → skip + audit (`sla_breach_b5_skip_org_mismatch`), проверка ДО создания task (никакой работы под чужим org);
  - frozen keys (ID1): task `task:ESCALATION:{deal}:{stage}:{event_id}`, escalation `escalation:{deal}:{stage}:1:{event_id}`;
  - durable S6 attempt через `create_attempt` (ID2); `create_task` idempotent (ID5, возвращает существующий task_id); replay-stable (event_id immutable);
  - correlation chain (I4): inbound `correlation_id` propagated, не-UUID → детерминированный uuid5 fallback;
  - **никакого hardcoded recipient на B5 пути** (I28/ADR-054 §2.9 — SYSTEM_USER_ID rejected gateway'ем, никогда не пишется).
- **`SLABreachConsumer` routing:** kwargs `b5_enabled` + `b5_runtime_builder`; `_process` → `_process_b5` | `_process_legacy` (ровно один путь, M3); flag ON без builder → `RuntimeError` (явная misconfiguration, не тихий legacy — retry до фикса).
- **main.py wiring:** `b5_enabled=settings.AUTOMATION_CONSUMER_SLA_BREACH_ENABLED` + lazy closure `lambda session: build_sla_breach_b5_adapter(session, system_user_id=UUID(settings.SYSTEM_USER_ID))`.

### 3. Тесты (22 новых)

- `backend/tests/unit/automation/test_sla_breach_adapter.py` (12): org resolved explicit (+org snapshot на task/attempt, priority HIGH, trigger identity); org-less → skip+audit; cross-org mismatch → skip+audit (до создания task); missing deal → skip+audit; canonical frozen keys (escalation/task форматы); custom escalation level; duplicate event → 1 attempt / 1 task (ID2/ID5); replay stable (same task_id, один attempt); durable S6 work descriptor (work_type/work_id/org/causation/correlation/UTC scheduled_for/payload_ref); uuid5 correlation fallback детерминирован; audit writer optional; audit UTC-aware.
- `backend/tests/unit/consumers/test_sla_breach_consumer_b5.py` (10): flag OFF → legacy (Notification, builder не зван); flag ON → B5 (builder per session, adapter.process, commit, без legacy add); flag ON без builder → retryable failure; flag default OFF; one event → один outcome (один commit); duplicate event → dedup (ни один путь не запущен); replay stable; rollback to legacy (disable флага → legacy resume, builder не зван); mixed-deployment contract (payload org переносится в B5 runtime без изменений); B5 outcome surfaces org.
- Прогон: `PYTHONPATH=. backend/.venv/bin/python -m pytest backend/tests/unit/automation/ backend/tests/unit/consumers/ --asyncio-mode=auto -q` → **771 passed** (749 baseline + 22; 0 новых failures).
- App import: `PYTHONPATH=.:backend python -c "import main"` → OK (и `import backend.main` OK).

### 4. Файлы

- `backend/config.py` (+флаг)
- `backend/infrastructure/consumers/sla_breach_adapter.py` (новый)
- `backend/infrastructure/consumers/sla_breach_consumer.py` (routing, legacy untouched)
- `backend/main.py` (wiring)
- `backend/tests/unit/automation/test_sla_breach_adapter.py`, `backend/tests/unit/consumers/test_sla_breach_consumer_b5.py` (новые)
- docs: `s8-consumer-audit.md` (новый), этот документ

### 5. Осталось (S8b–S8d)

- **S8b** — compliance_check_consumer → B5 ✅ CLOSED (см. §S8b).
- **S8c** — checkpoint_reminder_consumer → B5 (свой флаг, отдельный коммит).
- **S8d** — M3 coexistence-тесты (переключение флагов), доки (ownership-matrix/current-state), G6 gate evaluation (consumer migration закрыт → N5 hardcoded recipient → ADR-054 Accepted).
- **R5 (P6)** НЕ закрыт: sla-overdue-checker зарегистрирован, но не `schedule_job()`'d.

---

## S8b — compliance_check consumer migration (этот слайс)

**Commit:** `feat(b5): S8b migrate compliance_check consumer to B5 runtime` (hash — см. §10).
**Slice docs:** `s8-consumer-audit.md` §3/§5 (compliance_check audit, org presence) + этот раздел.
**Scope guards:** S8a (sla_breach) уже закрыт; S8c (checkpoint_reminder) НЕ здесь; R5 (P6) НЕ закрыт; миграции нет (057 не создавалась), legacy-путь не удалён, producer payload не менялся (org уже nullable в payload).

### 1. Что создаёт B5 path

`compliance.check_failed` → **COMPLIANCE_REVIEW task (HIGH)** — ровно CREATE_TASK по frozen policy (`POLICY_REGISTRY["compliance.check_failed"]`, plan §10: "execute once (создание COMPLIANCE_REVIEW задачи); повторная доставка события → dedup + job_key"). **Без** notification request, escalation и reminder: task = automation outcome, deferred work нет → S6 attempt не создаётся (в отличие от sla_breach). `compliance.check_passed` — NO_ACTION (policy entry нет; legacy-контракт "logged, no side effect" сохранён). Legacy path (flag OFF) НЕ тронут: продолжает писать `notifications` с hardcoded recipient.

### 2. Что сделано

- **Config:** `AUTOMATION_CONSUMER_COMPLIANCE_CHECK_ENABLED: bool = False` (`automation.consumer.compliance-check`).
- **`ComplianceCheckB5Adapter`** (ports-only: TaskOrchestrator S1, AuditWriter, Clock, TaskOrgResolver; stdlib-only на module level, production builder `build_compliance_check_b5_adapter` — единственный infra-импорт, lazy, session-bound):
  - org резолвится EXPLICITLY из payload (I17) — org-less event → skip + audit (`compliance_check_b5_skip_no_org`); никогда через `deals.organization_id` (E2/B2);
  - cross-org guard ДО создания task: pre-existing task с тем же job_key под ДРУГИМ org → skip + audit (`compliance_check_b5_skip_org_mismatch`) — глобальный UNIQUE(job_key) (ID5) не даёт второму INSERT'у пройти;
  - frozen key (ID1): `task:COMPLIANCE_REVIEW:{deal_id}:{target_status}:{trigger_event_id}` (target_status — заблокированный target перехода = "stage" ревью; детерминирован, immutable в payload);
  - `create_task` idempotent (ID5, возвращает существующий task_id); replay-stable (event_id immutable);
  - correlation chain (I4): inbound `correlation_id` propagated, не-UUID → детерминированный uuid5 fallback;
  - **никакого hardcoded recipient на B5 пути** (I28/ADR-054 §2.9): notification на этом пути не пишется вообще (CREATE_TASK only) — recipient не нужен и не резолвится.
- **`ComplianceCheckConsumer` routing:** kwargs `b5_enabled` + `b5_runtime_builder`; `_process` → `_process_b5` | `_process_legacy` (ровно один путь, M3); flag ON без builder → `RuntimeError` (явная misconfiguration, retry до фикса).
- **main.py wiring:** `b5_enabled=settings.AUTOMATION_CONSUMER_COMPLIANCE_CHECK_ENABLED` + lazy closure `lambda session: build_compliance_check_b5_adapter(session, system_user_id=UUID(settings.SYSTEM_USER_ID))`.

### 3. Тесты (24 новых)

- `backend/tests/unit/automation/test_compliance_check_adapter.py` (12): check_failed → ENQUEUED (COMPLIANCE_REVIEW, HIGH, org snapshot, trigger identity, title/desc с reasons); check_passed → NO_ACTION (ничего не создаётся, audited); org-less → skip+audit; cross-org mismatch (pre-existing task под другим org) → skip+audit ДО создания; missing deal → skip+audit; canonical frozen key (`task:COMPLIANCE_REVIEW:{deal}:{target}:{event_id}`); duplicate event → same task_id (ID5); replay stable; correlation propagated (I4); uuid5 fallback детерминирован; audit writer optional; audit UTC-aware.
- `backend/tests/unit/consumers/test_compliance_check_consumer_b5.py` (12): flag OFF → legacy (Notification, builder не зван); flag ON → B5 (builder per session, adapter.process, commit, session.add НЕ вызван — notification/NotificationRequest на B5 пути не пишутся, N4 N/A); flag ON без builder → retryable failure; flag default OFF; one event → один outcome (один commit); check_passed → NO_ACTION на B5 (success, ничего не записано); duplicate event → dedup (ни один путь не запущен); replay stable; rollback to legacy (disable флага → legacy resume, builder не зван); **dependency unavailable** (adapter raises) → retryable failure, session rollback, НЕ marked processed (стабильно, без poison); mixed-deployment contract (payload org/deal/target_status переносится в B5 runtime без изменений); B5 outcome surfaces org + frozen key.
- Прогон: `PYTHONPATH=. backend/.venv/bin/python -m pytest backend/tests/unit/automation/ backend/tests/unit/consumers/ --asyncio-mode=auto -q` → **795 passed** (771 baseline + 24; 0 новых failures).
- App import: `PYTHONPATH=.:backend python3 -c "import main"` → OK (и `import backend.main` OK).

### 4. Файлы

- `backend/config.py` (+флаг)
- `backend/infrastructure/consumers/compliance_check_adapter.py` (новый)
- `backend/infrastructure/consumers/compliance_check_consumer.py` (routing, legacy untouched)
- `backend/main.py` (wiring)
- `backend/tests/unit/automation/test_compliance_check_adapter.py`, `backend/tests/unit/consumers/test_compliance_check_consumer_b5.py` (новые)
- docs: `s8-consumer-audit.md` (§8b), этот документ

### 5. Осталось (S8c–S8d)

- **S8c** — checkpoint_reminder_consumer → B5 (свой флаг, отдельный коммит). ✅ CLOSED (см. §S8c).
- **S8d** — M3 coexistence-тесты (переключение флагов), доки (ownership-matrix/current-state), G6 gate evaluation (consumer migration закрыт → N5 hardcoded recipient → ADR-054 Accepted).
- **R5 (P6)** НЕ закрыт: sla-overdue-checker зарегистрирован, но не `schedule_job()`'d.

---

## S8c — checkpoint_reminder consumer migration (этот слайс)

**Commit:** `feat(b5): S8c migrate checkpoint_reminder consumer to B5 runtime` (hash — см. §10).
**Slice docs:** `s8-consumer-audit.md` §4/§5/§10 (checkpoint_reminder audit, org presence, migration) + этот раздел.
**Scope guards:** S8a/S8b закрыты; S8d (coexistence/доки/G6) НЕ здесь; R5 (P6) НЕ закрыт; миграции нет (057 не создавалась), legacy-путь не удалён, producer payload не менялся (org уже nullable в payload).

### 1. Что создаёт B5 path

`checkpoint.completed` → **STAGE_ENTRY reminder (S3, PENDING)** — frozen policy (`POLICY_REGISTRY[\"checkpoint.completed\"]`) = ADVANCE_READY_HINT only (read-only W2, **NO CREATE_TASK**) → B5 outcome = reminder/notification, НЕ task. Recipient резолвится по deal (N3 — никогда hardcoded; legacy `5055acf6-…` на B5 пути не используется). send_at anchor v1 = детерминированный `now + 24h` (deadline read в v1 gateway нет — документированный выбор; SlaDeadline не для checkpoint). Notification появляется ПОЗЖЕ через S3/S7 runtime: `send_reminder` (CAS PENDING→SENT) пишет durable NotificationRequest (S7 N1) + `reminder.sent` outbox + audit в одной tx (dedup key = `reminder:send:{reminder_id}`, N4). Suppression obsolete-reminder'а (checkpoint completed ⇒ stage progress) — через S6 `ReminderExecutionHandler` (`InvalidLifecycleTransition` → `obsolete()`; CANCELLED == suppressed, freeze §4.2); cancel CAS + idempotent (M8). Legacy path (flag OFF) НЕ тронут: продолжает писать `notifications` с hardcoded recipient.

### 2. Что сделано

- **Config:** `AUTOMATION_CONSUMER_CHECKPOINT_REMINDER_ENABLED: bool = False` (`automation.consumer.checkpoint-reminder`).
- **`CheckpointReminderB5Adapter`** (ports-only: ReminderService S3, RecipientResolver, AuditWriter, Clock, ReminderOrgResolver; stdlib-only на module level, production builder `build_checkpoint_reminder_b5_adapter` — единственный infra-импорт, lazy, session-bound):
  - org резолвится EXPLICITLY из payload (I17) — org-less event → skip + audit (`checkpoint_reminder_b5_skip_no_org`); никогда через `deals.organization_id` (E2/B2);
  - cross-org guard ДО schedule: pre-existing reminder с тем же job_key под ДРУГИМ org → skip + audit (`checkpoint_reminder_b5_skip_org_mismatch`) — глобальный UNIQUE(job_key) (ID5);
  - recipient resolver (N3): production = DealGateway-shaped session read (`deals.created_by` — deal creator, NOT NULL); unresolvable → skip + audit (`checkpoint_reminder_b5_skip_no_recipient`);
  - frozen key (ID1): `checkpoint:{checkpoint_id}:{occurrence}:{handler_version}` = `checkpoint:{checkpoint_uuid}:1:v1` (checkpoint_id = event aggregate — checkpoint UUID);
  - reminder_type = `STAGE_ENTRY` (единственный addition-compatible вариант: CHECK `('SLA_WARNING','STAGE_ENTRY')` из миграции 049; **057 запрещена**);
  - `schedule_reminder` idempotent (ID5, возвращает существующий reminder_id); replay-stable; out-of-order события → каждый со своим frozen key, без clobbering;
  - correlation chain (I4): inbound `correlation_id` propagated, не-UUID → детерминированный uuid5 fallback;
  - **никакого hardcoded recipient на B5 пути** (I28/ADR-054 §2.9); никаких workflow writes (I24 — schedule = INSERT + audit only, plan §5.3).
- **`CheckpointReminderConsumer` routing:** kwargs `b5_enabled` + `b5_runtime_builder`; `_process` → `_process_b5` | `_process_legacy` (ровно один путь, M3); flag ON без builder → `RuntimeError` (явная misconfiguration, retry до фикса).
- **main.py wiring:** `b5_enabled=settings.AUTOMATION_CONSUMER_CHECKPOINT_REMINDER_ENABLED` + lazy closure `lambda session: build_checkpoint_reminder_b5_adapter(session, system_user_id=UUID(settings.SYSTEM_USER_ID))` (builder внутри wire'ит composition S3 + recipient resolver + org resolver).

### 3. Тесты (28 новых)

- `backend/tests/unit/automation/test_checkpoint_reminder_adapter.py` (17): checkpoint.completed → ENQUEUED (STAGE_ENTRY, org snapshot, resolved recipient, v1 send_at anchor now+24h, frozen trigger identity, correlation chain); frozen key format (`checkpoint:{checkpoint_id}:1:v1`); duplicate event → same reminder_id (ID5); replay stable; out-of-order события → оба scheduled, без clobbering; **completed checkpoint → obsolete reminder suppressed** (S3 CAS cancel + `InvalidLifecycleTransition` на send → никогда не fire'ит, нет NotificationRequest); duplicate после cancel → та же строка (ID5); **NotificationRequest path** (S3 send → S7 N1, ровно один, dedup N4; re-send rejected); **NO workflow writes** (I24 — только INSERT + audit при schedule); org-less → skip+audit; cross-org mismatch → skip+audit ДО schedule; missing deal → skip+audit; unresolvable recipient → skip+audit (N3); correlation propagated; uuid5 fallback детерминирован; audit writer optional; audit UTC-aware.
- `backend/tests/unit/consumers/test_checkpoint_reminder_consumer_b5.py` (11): flag OFF → legacy (Notification, builder не зван); flag ON → B5 (builder per session, adapter.process, commit, session.add НЕ вызван — при schedule нет Notification/NotificationRequest, N4 N/A); flag ON без builder → retryable failure; flag default OFF; one event → один outcome (один commit); duplicate event → dedup (ни один путь не запущен); replay stable; rollback to legacy (disable флага → legacy resume, builder не зван); **dependency unavailable** (adapter raises) → retryable failure, session rollback, НЕ marked processed (стабильно, без poison); mixed-deployment contract (payload org/deal/checkpoint_key переносится в B5 runtime без изменений); B5 outcome surfaces org + frozen key.
- Прогон: `PYTHONPATH=. backend/.venv/bin/python -m pytest backend/tests/unit/automation/ backend/tests/unit/consumers/ --asyncio-mode=auto -q` → **823 passed** (795 baseline + 28; 0 новых failures).
- App import: `PYTHONPATH=.:backend python3 -c "import main"` → OK (и `import backend.main` OK).

### 4. Файлы

- `backend/config.py` (+флаг)
- `backend/infrastructure/consumers/checkpoint_reminder_adapter.py` (новый)
- `backend/infrastructure/consumers/checkpoint_reminder_consumer.py` (routing, legacy untouched)
- `backend/main.py` (wiring)
- `backend/tests/unit/automation/test_checkpoint_reminder_adapter.py`, `backend/tests/unit/consumers/test_checkpoint_reminder_consumer_b5.py` (новые)
- docs: `s8-consumer-audit.md` (§10/§11), этот документ

### 5. Осталось (S8d)

- **S8d** — M3 coexistence-тесты (переключение флагов), доки (ownership-matrix/current-state), G6 gate evaluation (consumer migration закрыт → N5 hardcoded recipient `5055acf6-…` grep → 0 в production-коде → ADR-054 Accepted).
- **R5 (P6)** НЕ закрыт: sla-overdue-checker зарегистрирован, но не `schedule_job()`'d.

---

## S8d — M3 coexistence fleet tests + docs + Gate G6 evaluation (этот слайс)

**Commit:** `feat(b5): S8d consumer coexistence tests, docs, Gate G6` (hash — см. §10).
**Slice docs:** `s8-consumer-audit.md` §12 (M3 coexistence evidence, idempotency matrix, G6 split) + этот раздел.
**Scope guards:** S8a–S8c закрыты; **G6-architecture НЕ закрыт** (ADR-054 остаётся Draft, формальный review pending); R5 (P6) НЕ закрыт; миграции нет (head 056), legacy-путь не удалён (hardcoded recipient `5055acf6-…` остаётся в disabled legacy-путях — global removal НЕ заявляется), глобального all-consumers флага нет.

### 1. M3 coexistence evidence (fleet, не per-consumer)

`backend/tests/unit/consumers/test_consumers_coexistence.py` (18 тестов) доказывает M3-контракт на уровне **флота** из трёх мигрированных consumers (S8a–S8c), в дополнение к per-consumer routing-тестам:

| # | Тест | Что доказывает |
|---|------|----------------|
| 1–4 | **Flag-матрица** (all OFF / one ON × 3 / two ON / all three ON) | ровно один путь активен на consumer на событие: флаг OFF → legacy (`Notification` row, builder не зван); флаг ON → B5 (adapter.process, БЕЗ legacy `session.add`); две/три ON → именно флагнутые consumers на B5, остальные legacy |
| 5 | duplicate event → dedup | BaseConsumer dedup: ни один путь не запущен (ни legacy row, ни B5 build) |
| 6 | registration uniqueness (AST) | каждый B5 consumer зарегистрирован ровно один раз на event type (main.py wiring pinned by AST; нет неожиданных event types) |
| 7 | no-recursive-loops | B5 outbox event types (contracts.py `EVENT_*`) НЕ входят в publisher `EVENT_TYPES` → B5 work не может re-enter consumer pipeline; consumer modules никогда не publish/emit |
| 8–9 | scheduler dispatch bounded | один `ExecutionDispatchLoop.run_once` = один bounded batch (2/2/1/0), без endless loop; claiming-disabled → `DispatchSkipReason.CLAIMING_DISABLED` |
| 10 | S6 durable claiming | duplicate event → SAME attempt (ID2/ID5); повторный execute → стабильный `NO_OP_IDEMPOTENT_SUCCESS` (ID3), side effect ровно один раз |
| 11–12 | S7 dedup (реальный gateway, SQLite harness) | same dedup_key → same row id + 1 row (N4); different dedup_key → 2 rows |
| 13–14 | org membership integration (I27) | automation ports re-export канонические org ports (same object identity); runtime `RolePoolResolverService` структурно удовлетворяет frozen `RolePoolResolver` Protocol |
| 15–18 | flag one-ON parametrized ×3 + app import | per-consumer B5/legacy split для каждого флага; `import main` OK |

Прогон: `PYTHONPATH=. backend/.venv/bin/python -m pytest backend/tests/unit/automation/ backend/tests/unit/consumers/ --asyncio-mode=auto -q` → **841 passed** (823 baseline + 18; 0 новых failures). App import: `PYTHONPATH=.:backend python -c "import main"` → OK.

### 2. Per-consumer migration table (3 flags, все False)

| Consumer | Флаг (env) | Default | B5 path создаёт | Legacy path (OFF) |
|----------|------------|:-------:|-----------------|-------------------|
| sla_breach | `AUTOMATION_CONSUMER_SLA_BREACH_ENABLED` | **False** | ESCALATION task (S1, HIGH) + durable S6 attempt + escalation chain (S4) → NotificationRequest (S7 N1) | `notifications` row, hardcoded `5055acf6-…` |
| compliance_check | `AUTOMATION_CONSUMER_COMPLIANCE_CHECK_ENABLED` | **False** | COMPLIANCE_REVIEW task (S1, HIGH) — CREATE_TASK only, NO notification | `notifications` row, hardcoded `5055acf6-…` |
| checkpoint_reminder | `AUTOMATION_CONSUMER_CHECKPOINT_REMINDER_ENABLED` | **False** | STAGE_ENTRY reminder (S3, PENDING) → позже NotificationRequest (S7 N1, dedup `reminder:send:{id}`) | `notifications` row, hardcoded `5055acf6-…` |

Rollback = disable флага → legacy возобновляется; schema rollback не нужен (все B5-таблицы от 049–052/056).

### 3. Idempotency matrix (layered, per consumer)

| Consumer | Consumer-level | job_key (ID1, deterministic) | DB backstop (ID5) | Execution (S6) | Notification (N4) |
|----------|----------------|------------------------------|-------------------|----------------|-------------------|
| sla_breach | BaseConsumer dedup (`consumer_processed_events`) | `escalation:{deal}:{stage}:1:{event_id}` + task `task:ESCALATION:{deal}:{stage}:{event_id}` | `UNIQUE(job_key)` на task/escalation; `create_attempt` idempotent (ID2); `find_success` (ID3) | `UNIQUE(job_key, attempt)`; повторный execute → NO_OP | trigger job_key = request dedup_key |
| compliance_check | BaseConsumer dedup | task `task:COMPLIANCE_REVIEW:{deal}:{target_status}:{event_id}` | `UNIQUE(job_key)`; `create_task` → existing id | N/A (CREATE_TASK only, deferred work нет) | N/A (notification на пути не пишется) |
| checkpoint_reminder | BaseConsumer dedup | `checkpoint:{checkpoint_id}:1:v1` | `UNIQUE(job_key)`; `schedule_reminder` → existing id | S6 dispatch → `ReminderExecutionHandler` (obsolete-reminder suppression) | `reminder:send:{reminder_id}` |

Replay-stable: event_id immutable across redeliveries; out-of-order события → каждый со своим frozen key, без clobbering.

### 4. Org payload status (все producers несут org)

Аудит (`s8-consumer-audit.md` §5): `sla.breached`, `compliance.check_failed/passed`, `checkpoint.completed` — у ВСЕХ producer'ов `organization_id` уже nullable в payload (additive, backward-compatible) → **producer change не нужен, event version bump нет**. B5-adapters резолвят org EXPLICITLY из payload (I17), никогда через `deals.organization_id` (E2/B2); org-less → skip + audit; cross-org mismatch → skip + audit ДО создания.

### 5. Legacy/B5 routing

- Каждый consumer: `_process` → `_process_b5` \| `_process_legacy` (ровно один путь, M3); flag ON без builder → `RuntimeError` (явная misconfiguration, retry до фикса).
- main.py wiring: `b5_enabled=settings.AUTOMATION_CONSUMER_*_ENABLED` + lazy closure `lambda session: build_*_b5_adapter(session, system_user_id=UUID(settings.SYSTEM_USER_ID))`.
- AST-тест: каждый B5 consumer зарегистрирован ровно один раз на event type; B5 events не в publisher `EVENT_TYPES`.

### 6. Hardcoded recipient status (N5)

- **0 hardcoded recipient в production B5 paths** (все три адаптера: sla_breach/compliance_check — recipient не пишется вовсе или через resolved NotificationRequest; checkpoint_reminder — recipient resolver N3, deal creator; SYSTEM_USER_ID rejected gateway'ем, I28/ADR-054 §2.9).
- **Legacy disabled paths содержат `5055acf6-…`** (sla_breach_consumer.py:161, compliance_check_consumer.py:164, checkpoint_reminder_consumer.py:169) + config.py:77 `SYSTEM_USER_ID` + organization/domain/models.py:24. **Global removal НЕ заявляется** — legacy-путь не удалён (S8 scope guard), removal — после rollout флагов (G6/G7).

### 7. Notification delivery limitation

Provider delivery **DEFERRED** (D3, B5.6+): нет delivery worker'а/provider-интеграции/статусного контура `sent/delivered/failed`. B5 path пишет durable NotificationRequest row (N1, `notifications`, 056) — доставка вне Automation (contract). `AUTOMATION_NOTIFICATION_REQUESTS_ENABLED` и `AUTOMATION_NOTIFICATION_DISPATCH_ENABLED` — False.

### 8. R5 status (P6)

**OPEN (P6)** — НЕ закрыт S8d: `sla-overdue-checker` зарегистрирован (main.py), но не `schedule_job()`'d; `AUTOMATION_SLA_SCANNING_ENABLED=False`. Рекомендуемый следующий слайс: P6 SLA/R5 remediation.

### 9. Migration head

`alembic heads` == **`056_notification_request_fields`** (единственный head; 054 membership, 055 execution lifecycle, 056 notification fields — линейная цепочка). Миграции в S8d не создавались (scope guard).

### 10. ADR-043 blocker map (evidence-only update)

Статус ADR-043 **не меняется — остаётся Draft** (решение R10: Accepted только после закрытия ВСЕХ B1–B6 + верификации B5.5 на gate G8). Ниже — evidence-only diff по состоянию S8d:

| # | Блокер | Было (S1 evidence) | Стало (S8d evidence) | Условие закрыто? |
|---|--------|--------------------|----------------------|:----------------:|
| B1 | user↔org membership | runtime (OM.P0–P3) отсутствовал; v1 = deal-scoped | **OM.P0–P3 реализованы и verified** (G0-B CLOSED): `build_membership_read_ports(session)` → (MembershipQueryService, RolePoolResolverService), automation ports re-export org ports (I27, identity pinned тестом); НО **0 production callers** — B5 adapters не wire'ят assignment/membership, `AUTOMATION_ASSIGNMENT_STRATEGY=deal_scoped` | ⚠️ ЧАСТИЧНО — capability реализована; production wiring + G6 swap (`membership`) — G6/P6 |
| B2 | org-less deals | DDL 049 + repository-уровень закрыты; consumer-level skip — S9/S10 | **consumer-level skip+audit закрыт** всеми тремя B5 adapters (`*_b5_skip_no_org`), org resolved explicitly (I17), cross-org guard до создания | ✅ ЗАКРЫТО (S8a–S8d) |
| B3 | SLA DATE granularity | `SlaDeadline` value object; runtime-адаптер — S6 | runtime-адаптер — N/A на consumer-путях (breach arrives as event, не пересчитывается; policy: deadline НЕ recomputed consumer'ом — SLAService owner, audit §6) | ⚠️ ЧАСТИЧНО — value object готов; deadline read wiring — P6/R5 |
| B4 | DDL job_key UNIQUE + VARCHAR+CHECK | DDL 049–051 + repositories | job_key UNIQUE подтверждён в проде-пути: `create_task`/`schedule_reminder`/`create_attempt` идемпотентны (ID5/ID2), UNIQUE(job_key, attempt) (ID2), UNIQUE(job_key) DLQ (ID7); grep-инвариант I22 (side-effects через `execute_job`) — S6 dispatch доказан (bounded, NO_OP на repeat) | ⚠️ ЧАСТИЧНО — DDL + repositories + dispatch proven; I22-инвариант полностью — P6 (все side-effects через execution service) |
| B5 | god-service | 8 service-контрактов (Protocols) | реализации S1–S8 написаны (TaskOrchestrator, AssignmentService, Reminder/Escalation, Execution, Recovery, Schedule heartbeat); consumers делегируют через composition (NO test doubles в production wiring) | ⚠️ ЧАСТИЧНО — сервисы написаны и wired; AssignmentService без production callers (см. G6) |
| B6 | API-контракт → B4 | mutation API заблокированы до стабилизации identity (P9) | новых evidence нет; P9 не в scope S8d | ⛔ НЕТ (P9) |

### 11. ADR-054 integration evidence (Draft)

ADR-054 остаётся **Draft** (формальный review pending, §19 плана; принятие — после закрытия условий proposal §15 + B5 G6). Новое integration evidence S8d:

- **G0-B CLOSED** (OM.P0–P3, evidence §7 ADR-054): миграция 054 applied, `OrganizationMembershipService` sole writer, `MembershipQueryService` read adapter, `RolePoolResolverService` role pool, composition root `build_membership_read_ports(session)`.
- **I27 identity**: `backend/services/automation/ports.py` re-export'ит `OrganizationMembershipReader`/`RolePoolResolver` из organization ports — **same object identity** (test `test_automation_ports_reexport_canonical_org_ports`); `RolePoolResolverService` структурно удовлетворяет frozen Protocol (`test_runtime_role_pool_satisfies_frozen_port`).
- **SYSTEM_USER_ID** (I28, §2.9): никогда tenant-recipient; gateway rejects (`test_system_user_id_rejected_as_recipient`); B5 adapters не пишут hardcoded recipient.
- **Membership backstop wiring — НЕ выполнено**: gateway wired WITHOUT membership reader (S7 D5, G0-B); `build_membership_read_ports` вызывается только из тестов. Wiring lands с G6 swap `automation.assignment-strategy=membership` (P6).

### 12. Gate G6 evaluation (SPLIT — НЕ collapse)

| Gate | Вердикт | Обоснование |
|------|:-------:|-------------|
| **G6-runtime** | **PARTIAL (caveat)** | Prerequisites: (1) membership provider **operational** ✅ — `build_membership_read_ports` реализован, verified, protocol-compatible (но вызывается только из тестов, в production runtime не wired); (2) RolePoolResolver **интегрирован** ✅ структурно — automation ports re-export org ports (I27), runtime service удовлетворяет Protocol (тест); (3) **assign_\* имеет РЕАЛЬНЫЙ production caller path ❌** — `AssignmentService.assign_explicit/assign_role_pool/assign_deal_scoped/reassign_task` имеют **0 production callers**: sla_breach и compliance_check адаптеры конструируют `TaskOrchestratorService` БЕЗ `assignment_service` (default None → `create_task` без `assignment_decision`); единственный production `AssignmentService()` (sprint8.py:34) — LEGACY `backend.services.autonomous_services` (другой класс); `AUTOMATION_ASSIGNMENT_STRATEGY=deal_scoped`. → G6-runtime **PARTIAL с caveat**: coexistence-механика и runtime-стек закрыты, но assignment-интеграция (membership wiring + assign_* callers) — P6 |
| **G6-architecture** | **OPEN** | ADR-054 остаётся **Draft** (формальный review pending, §19 плана); ADR-043 — Draft (B1–B6, R10); B5.5 verified delivery на gate G8 не проводился. Принятие ADR-054 — после формального review + B5 G6 |

**НЕ collapse**: G6-runtime и G6-architecture — РАЗНЫЕ вердикты (runtime-механика близка, architecture-review и assignment-callers — нет).

### 13. Файлы

- `backend/tests/unit/consumers/test_consumers_coexistence.py` (новый, 18 тестов)
- docs: `s8-consumer-audit.md` (§12), этот документ

### 14. Осталось (после S8d)

- **P6 SLA/R5 remediation** (рекомендованный следующий слайс): `sla-overdue-checker` schedule_job + `AUTOMATION_SLA_SCANNING_ENABLED` → R5 CLOSED; SlaDeadline runtime-адаптер (B3); I22-инвариант.
- **G6 closure**: формальный review ADR-054 (G6-architecture) + membership wiring в composition + swap `assignment-strategy=membership` + assign_* production caller (G6-runtime) → ADR-054 Accepted.
- **P9 API** (B6): mutation API после стабилизации identity; `get_current_user` stub (E8).
- **Rollout consumers**: флаги ON в проде → legacy-пути с hardcoded recipient `5055acf6-…` удаляются (N5 global removal) — после G6/G7.

---

## §P6 — SLA/R5 remediation (P6a–P6d) + R5 gate (этот слайс)

**Commits:** `9a31b3d` (P6a — SLA audit, I19 boundary, backup scan adapter/handler), `d9efcf6` (P6b — system schedule `sla_overdue_scan` + S5/S6 runtime wiring), `897648f` (P6c — legacy `sla-overdue-checker` retirement + rollout flags), `feat(b5): P6d SLA restart/misfire tests, M8 anchor advance, docs, R5 gate` (этот слайс).
**Slice docs:** `p6-sla-audit.md` (P6a–P6c + §12 R5 gate), `p6b-sla-scan-schedule.md` (schedule + M8 anchor advance).

### R5 before/after

- **Before (root cause, p6-sla-audit.md §2):** legacy `sla-overdue-checker` зарегистрирован (main.py `register_task`), но никогда `schedule_job()`'d → периодическое обнаружение breach не работало; только reactive path (`SLAService.check_overdue`). R5 ⛔ UNRESOLVED (S2→S8d).
- **After (P6c+P6d):** legacy-регистрация **retired** за `AUTOMATION_LEGACY_SLA_CHECKER_ENABLED` (default False, dual-scan guard — ни одна комбинация флагов не даёт два сканера). Новый путь: `automation_schedules` row `sla_overdue_scan` (INTERVAL 900 s) → S5b reconcile → fire callback → **durable occurrence** (`create_attempt`, ID2) → S6 dispatch → `SLAOverdueScanHandler` → `SLAService.emit_breach` (`sla.breached` outbox) → **S8 `sla_breach` B5 consumer** (S8a) → ESCALATION task → NotificationRequest (S7 N1). Scan сам не создаёт task/notification (decision A, event path).
- **R5 вердикт: implementation CLOSED / enablement PENDING** — полный путь реализован и протестирован (30/30 scan tests, 917 automation+consumers), но все runtime-флаги default **False** — оператор включает матрицу (7 hard deps + `full_b5_loop`) при rollout (p6b doc §3, p6-sla-audit.md §11.2).

### I19 — ONE implementation of the boundary

`SlaDeadline` (`backend/services/automation/sla/deadline.py`): `next_day_start_utc(d) = datetime.combine(d+1, time.min, utc)`; breach = `now_utc >= next_day_start_utc(due_date)` AND status NOT IN (`breached`,`completed`); naive → `UtcValidationError` (I18). Scan reader (`due_date < :before`) и handler оба derive из `SlaDeadline` — дублирующей date-математики в сервисах нет.

### Idempotency `sla:breach:`

`IdempotencyKey.sla_breach_occurrence(deal_id, sla_type, deadline)` → `sla:breach:{deal_id}:{sla_type}:{deadline}` — deadline-inclusive: изменённый deadline = НОВОЕ семантическое occurrence (никогда не дедуп против старого). Канонический якорь — status CAS в `SLAService.emit_breach` (≤ 1 emit за lifetime SLA); layered: status CAS + consumer event_id dedup + `UNIQUE(job_key, attempt)` (ID2) + S6 NO_OP (ID3).

### Misfire M8 — coalesce + anchor advance (P6d)

- **Coalesce:** restart после N пропущенных тиков → ОДИН catch-up occurrence (не N): `test_one_missed_tick_one_coalesced_scan_after_restart`, `test_many_missed_ticks_coalesce_into_one_scan`; корректность из canonical state, не из tick-истории — `test_correctness_from_canonical_state_not_tick_history`; restart после часов/дней находит overdue SLAs — `test_restart_after_hours/days_detects_canonical_state`.
- **Anchor advance:** после durable-персиста occurrence dispatcher сам двигает persisted `next_run_at` (`advance_schedule_anchor`: `max(persisted, now) + interval`, CAS на `expected_next_run_at`, `ConcurrencyConflict` → swallow) — следующий fire = НОВЫЙ occurrence key; missed ticks не replay'ятся (scan читает canonical state). Idempotent под duplicate callbacks (ID2 + один CAS-победитель).
- Остальные P6d: duplicate restart callback → 1 occurrence; large backlog → bounded batches; crash после occurrence-creation / mid-batch → idempotent; permanent инфраструктурный fail → DLQ; invalid SLA/deal rows не валят batch; legacy checker не активный периодический путь; `test_r5_closure_full_chain_walk`; repeated scan → no duplicate breach; rollback flag → безопасный off.

### Org-less

Scan work — system-wide (O6, `organization_id=None`; org-scoped → `ORGANIZATION_MISMATCH`). Per-candidate org резолвится EXPLICITLY (`DealGateway.get_deal`, I17); org-less deal → skip + audit (`automation_skip_no_org`, reason `org_less_deal`); missing deal → skip + audit (`sla_scan_skip_no_deal`).

### Flags и head

`AUTOMATION_SLA_SCAN_ENABLED` + 7 hard deps (scheduler, leader election, reconciliation [True], claiming, execution, recovery) + `AUTOMATION_LEGACY_SLA_CHECKER_ENABLED` (False) + `AUTOMATION_CONSUMER_SLA_BREACH_ENABLED` (`full_b5_loop`) — все default False (§11.2 p6-sla-audit). Миграций нет: **alembic head 056** (`056_notification_request_fields`, единственный).

### Records (P6d)

| Record | Статус |
|---|---|
| Provider delivery (notification) | **DEFERRED** (D3, B5.6+): B5 путь пишет durable NotificationRequest (`notifications`, 056); delivery worker/provider-статусный контур вне Automation |
| Public mutation APIs | **БЛОКИРОВАНЫ** (`get_current_user` stub E8, P9; endpoints не зарегистрированы) |
| ADR-054 | **Draft** (формальный review pending; принятие — G6: membership wiring + assign_* production callers) |
| ADR-043 | ✅ **Accepted** (2026-08-08, Gate G8 — B1–B6 closed + B5.5 verified; см. §G8) |

### Прогон

30/30 `test_sla_scan_schedule.py`; automation + consumers **917 passed** (902 baseline + 15, 0 новых failures); `import main` OK.

## §ND5 — Notification delivery runtime + observability + gate (ND1–ND5)

**Commits:** `docs(b5): ND1 delivery audit, model/runtime decisions` (`fb0eca0`), `636c6b4` (ND2 — persistence/claiming/recovery, миграция 057), `c2332fb` (ND3 — provider adapter/retry/idempotency), `6f98a12` (ND4 — runtime wiring/E2E), `feat(b5): ND5 notification delivery observability, docs, gate` (этот слайс).
**Slice docs:** `nd1-delivery-audit.md` (контракты A1–A10, модель B, 057), `s7-notification.md` §12/§14 (delivery contract, статусы).

### Gate verdict (этот слайс)

| Gate | Статус |
|------|:------:|
| **Delivery runtime core** (claim/attempt CAS, retry, recovery, events, observability, health) | ✅ **CLOSED** (ND2–ND5) |
| **Provider production adapter** (G6/G7 «доставка проверена») | ⛔ **OPEN** — только non-production `StubNotificationProvider`; seam `not_wired` (health `provider_configured=false`, runtime fail `unsupported_channel`) гарантирует 0 fake-readiness; delivery-флаги default off. **Переклассифицирован 2026-08-08 (§G8): post-freeze enablement, класс B — НЕ блокер ADR-043 acceptance** |
| **Enablement** | ⏸ **PENDING** — `NOTIFICATION_DELIVERY_ENABLED` / `NOTIFICATION_DELIVERY_CLAIMING_ENABLED` / `NOTIFICATION_DELIVERY_RECOVERY_ENABLED` default False; rows accumulate pending (как сегодня) до rollout |

### Delivery architecture (реализовано)

- **Model B** (ND1 A1): child table `notification_delivery_attempts` (миграция **057**, additive, единственный alembic head; 052/056 не тронуты) + parent-колонки `next_attempt_at`/`delivered_at`/`failure_classification`/`last_error` + partial due-index.
- **Provider ownership** (ND1 A4): контракт `NotificationProvider` Protocol — Notification domain; `StubNotificationProvider` (non-production, test/dev); **production-адаптера нет** → provider gate OPEN.
- **Request vs delivery retry split** (ND1 A6): S6 retry = execution-ретраи триггера (automation); delivery retry = попытки провайдера (Notification domain, `attempt_number`, max attempts, backoff `next_attempt_at`, terminal после exhaustion) — два независимых контура, delivery-failure НЕ перезапускает trigger.
- **Lifecycle**: `pending(requested) → claimed → sending → sent` | retryable failure → `retryable_failed` → re-claim по `next_attempt_at` | exhaustion → `permanently_failed` (terminal). `delivered` только при sync-подтверждении — receipts НЕ фейкаются (ND1 A5).
- **Claiming**: due-scan по shared `_due_delivery_filters(now)` predicate (claimable status + due + provenance routing + no active unexpired lease), claim INSERT с lease `claim_expires_at` + `UNIQUE(notification_id, attempt_number)`; потерянный UNIQUE-race → `if not inserted` absorb + `notification_claim_conflict_total` (test `test_claim_conflict_total_on_lost_unique_race`).
- **Provider idempotency + uncertainty window**: attempt_number-идемпотентность (повторный send после потери ack → CAS, не дубль-доставка); таймаут провайдера = uncertainty → retryable (не permanent, не double-count); lost-ack CAS → `cas_lost` → recovery re-queue.
- **Флаги (3, default off)**: `NOTIFICATION_DELIVERY_ENABLED` (worker active), `NOTIFICATION_DELIVERY_CLAIMING_ENABLED` (claim/attempt lifecycle), `NOTIFICATION_DELIVERY_RECOVERY_ENABLED` (expired-claim recovery + re-claim). Rollback = disable.
- **Observability (ND5)**: 10 org-less метрик (`notification_claimed_total`, `notification_attempted_total`, `notification_sent_total`, `notification_retry_total`, `notification_permanent_failure_total`, `notification_recovered_total`, `notification_claim_conflict_total`, `notification_delivery_due_count`, `notification_backlog_age`, `notification_provider_request_duration`) — константы single-source в `observability.py`; counters на durable outcomes только; `NotificationDeliveryHealthBuilder` (org-less агрегат, I28-safe, clock injectable, provider-configured duck-typing); wiring в оба composition root; AST-гард `_AUTOMATION_MODULES` +10 ND модулей.
- **Invariants**: org-less метрики (ND1 §9.3, I28), metrics — side channel (никогда не влияют на lifecycle, `test_metrics_never_influence_lifecycle`), health не врёт при `not_wired` (`test_health_provider_configured_false_when_not_wired`).

### Records (ND5 — carry forward, только новые изменения)

| Record | Статус |
|---|---|
| Provider delivery runtime implementation | **CLOSED** (ND2–ND5: runtime/claiming/retry/recovery/events/observability) |
| Provider production enablement | **PENDING** — только `StubNotificationProvider`, `not_wired` seam активен, флаги off (G6/G7 removal condition не выполнена) |
| Public mutation APIs | **БЛОКИРОВАНЫ** (E8 `get_current_user` stub, P9; endpoints не зарегистрированы) |
| ADR-054 | **Draft** (формальный review pending; принятие — G6: membership wiring + assign_* production callers) |
| ADR-043 | ✅ **Accepted** (2026-08-08, Gate G8 — B1–B6 closed + B5.5 verified; см. §G8) |

**ADR-043 blocker evidence (новое, ND5) — ПЕРЕКЛАССИФИКАЦИЯ (2026-08-08, §G8):** запись на момент ND5 утверждала, что отсутствие production provider adapter блокирует ADR-043 acceptance (G8 «B5.5 delivery verification» на production-провайдере). **Пересмотрено на G8:** B5.5 verified на runtime-контуре (e2e полный контур, grep-аудиты I17/I22/I24, full-suite 1204 теста, 0 новых failures) — production provider adapter является **post-freeze enablement, класс B** (ADR-043 §13.5/§13.6, freeze §23), НЕ блокером ADR-043. G6/G7 removal-условие относится к операционному включению доставки (класс C enablement), вне acceptance ADR-043.

### Прогон (ND5)

8/8 `test_nd5_observability.py` (counters durable outcomes, claim-conflict race, metrics side-channel, health snapshot, provider-configured false, org-less names, AST guard sync+async); `test_dispatch.py` AST-гард +10 ND модулей; automation + consumers **1040 passed** (1032 baseline + 8, 0 новых failures); `import main` OK; **alembic head 057** (единственный).

*Обновлено 2026-08-07 (S8d — M3 coexistence fleet tests, docs, Gate G6): `test_consumers_coexistence.py` (18: flag-матрица 3 consumers, AST registration uniqueness, no-recursive-loops, bounded dispatch, S6 durable claiming, S7 dedup на реальном gateway, org-port identity, import main); automation + consumers **841 passed** (823 baseline + 18, 0 новых failures); `import main` OK; alembic head 056; G6 SPLIT: G6-runtime PARTIAL (caveat — assign_* 0 production callers, membership wiring P6), G6-architecture OPEN (ADR-054 Draft). Predecessor: S8c `da33085` (automation + consumers 823).*

*Обновлено 2026-08-07 (P6d — restart/misfire tests, M8 anchor advance, docs, R5 gate): 15 новых тестов в `test_sla_scan_schedule.py` (30 всего: misfire coalesce, anchor advance `advance_schedule_anchor`, crash/recovery idempotency, DLQ, `test_r5_closure_full_chain_walk`, rollback flag); dispatcher advance persisted `next_run_at` (CAS, ConcurrencyConflict-swallow); automation + consumers **917 passed** (902 baseline + 15, 0 новых failures); `import main` OK; alembic head 056 (миграций нет); **R5: implementation CLOSED / enablement PENDING** (runtime-флаги default False). Predecessor: P6c `897648f` (902).*

*Обновлено 2026-08-08 (ND5 — delivery observability, health, docs, gate): `test_nd5_observability.py` (8: counters increment on durable outcomes, claim-conflict counter на lost UNIQUE race, metrics never influence lifecycle, health snapshot full, provider-configured false when not_wired, no org/notification ids in metric names, ND modules в AST-гарде sync+async); `observability.py` +10 org-less delivery метрик + `NotificationDeliveryHealthBuilder`; repository +5 health-read методов (общий `_due_delivery_filters` predicate), `if not inserted` conflict counter; wiring в оба composition root; AST-гард `_AUTOMATION_MODULES` +10 ND модулей; automation + consumers **1040 passed** (1032 baseline + 8, 0 новых failures); `import main` OK; **alembic head 057** (единственный); **ND5 gate: runtime core CLOSED / provider production adapter OPEN** (только StubNotificationProvider, not_wired seam, delivery-флаги default off — enablement PENDING). Predecessor: ND4 `6f98a12` (1032).*

---

## §G8 — Gate G8: ADR-043 final acceptance (этот слайс)

**Commits:** `docs(b5): ADR-043 accepted — final architecture review, Gate G8` (этот слайс) — ADR-043 §9/§13 (status Accepted, revised 2026-08-08), freeze §23 (Gate G8 — final status), tracker final rows.

### Gate verdict (этот слайс)

| Gate | Статус |
|------|:------:|
| **G8 (plan §18, B5.5 delivery complete)** | ✅ **CLOSED** — e2e-контур триггер → task → reminder → escalation → DLQ верифицирован; grep-аудиты I17/I22/I24 — 0 нарушений; инварианты 13/15 PROVEN + 2/15 PARTIALLY PROVEN (I20 — лидерство F-SCH1; I28 — API P9/E8), оба — не blocker; full-suite baseline **1204** (automation+consumers 1040 + organization 164), 0 новых failures; alembic head 057 (единственный) |
| **ADR-043** | ✅ **Accepted** (2026-08-08) — решение R10 выполнено: blocking conditions **B1–B6 закрыты** с evidence (ADR-043 §13.2, `adr043-review.md` parts 1–4: `27ae4c7`, `bdffde8`, `617eaa1`, `f81306e`), B5.5 delivery verified; принятие зафиксировано в ADR-043 §9/§13 |
| **ADR-054** | ✅ **Accepted** (2026-08-08, org-membership freeze) — обязательная зависимость B1 закрыта (ADR-043 §13.8); НЕ переоткрывается |
| G6 (plan §18) | **PARTIAL** (остаётся) — consumer migration ✅ (S8a–S8d), ADR-054 ✅ Accepted; открыты enablement-пункты: membership strategy swap, API/auth (E8/P9), production provider adapter — все класс C/B enablement, вне G8 |

### ADR-043 blockers (B1–B6) — финальный статус

| # | Блокер | Статус | Evidence |
|---|--------|:------:|----------|
| B1 | user↔org membership (I26/O5) | ✅ RESOLVED | ADR-054 Accepted + миграция 054 (`public.organization_members`) + G0-B (reader/role-pool live) + `AssignmentService` deal_scoped v1 / membership chain (`AUTOMATION_ASSIGNMENT_STRATEGY`); production-wiring (strategy swap) — enablement G6 |
| B2 | Org-less deals (F3) | ✅ RESOLVED | I17/O1: `organization_id NOT NULL` (049); `MissingOrganization`/not-found; skip+audit `automation_skip_no_org` |
| B3 | SLA DATE-гранулярность (F5) | ✅ RESOLVED | I19 `SlaDeadline` (exclusive next-day UTC boundary) + runtime-адаптер (P6a) + `emit_breach` CAS; R5 implementation CLOSED |
| B4 | DDL идемпотентность (F12) | ✅ RESOLVED | 049: job_key UNIQUE ×3 (ID5), VARCHAR+CHECK; 050: UNIQUE(job_key, attempt) (ID2); 051: UNIQUE(job_key) DLQ (ID7); 055/056/057: lifecycle CHECK, claim_token UNIQUE, partial UNIQUE dedup |
| B5 | God-service (F12) | ✅ RESOLVED | 8 сервисов (contracts.py Protocols): assignment→S2, executions→S6, DLQ→S8, policies→S7; assignment-поля только `update_assignment` (S2-boundary) |
| B6 | API-контракт (F11) | ✅ RESOLVED | freeze §14 B4 `{items,total,limit,offset}`; 0 зарегистрированных endpoints; реализация API — P9 deferral (E8) |

### ND5 record — переклассификация (обязательный ревью, см. §ND5)

ND5 запись утверждала: «provider production adapter отсутствует → ADR-043 Accepted заблокирован до production-провайдера (G6/G7 removal)». **Пересмотрено на G8:** production provider adapter — **post-freeze enablement, класс B** (ADR-043 §13.5/§13.6, freeze §23): runtime-контур доставки реализован и верифицирован (ND2–ND5, 1040 тестов, e2e через stub + `not_wired` seam гарантирует 0 fake-readiness); B5.5 верифицирован на runtime-уровне. **ADR-043 acceptance НЕ зависит от production-провайдера**; G6/G7 removal-условие относится к операционному включению доставки (класс C).

### Accepted deviations (freeze wording — ADR-043 §13.1, freeze §23)

**F-SCH1** (S1 wording — session-level advisory lock вместо per-tick xact lock), **F-ES1** (S4 wording — durable-enqueue + at-least-once, не единая tx), **F-ND1** (§2.2 layout — delivery runtime в automation-пакетах, контракт Notification-owned), **F-TO1** (§4.1 wording — IN_PROGRESS→CANCELLED явно). Все — уточнения формулировок; архитектурные решения ADR-043 не изменены (0 отклонений решений).

### Readiness (A/B/C — ADR-043 §13.5, freeze §23)

- **A. Architecture completeness: COMPLETE** — 0 архитектурного drift; blockers closed; 13/15 PROVEN + 2/15 PARTIALLY (не blocker).
- **B. Runtime implementation completeness: COMPLETE WITH PROVIDER ADAPTER DEFERRED** — S1–S8, S5/S6, P6, ND1–ND5; единственный gap — production provider adapter (класс B enablement).
- **C. Production enablement: PENDING** — 17 runtime-флагов default OFF (config.py:79–104), `AUTOMATION_ASSIGNMENT_STRATEGY=deal_scoped`, `sla_overdue_scan` INACTIVE; rollout — операторская матрица (p6b §3), вне ADR.

### Прогон (G8)

Docs-only слайс: 0 новых тестов (baseline automation+consumers **1040** / full suite **1204**, 0 новых failures — подтверждено `adr043-review.md` parts 1–4 и ADR-043 §13.7); `import main` OK; alembic head 057 (единственный).

*Обновлено 2026-08-08 (G8 — ADR-043 final acceptance): ADR-043 status Draft → Accepted (revised 2026-08-08, §9/§13), freeze §23 добавлен (B5.5 gate CLOSED, accepted deviations F-SCH1/F-ES1/F-ND1/F-TO1, readiness A/B/C), tracker final rows (G8 CLOSED, ADR-043 Accepted), ND5 record переклассифицирован (provider adapter → post-freeze enablement, класс B — НЕ блокер ADR-043). Predecessor: ND5 (1040).*
