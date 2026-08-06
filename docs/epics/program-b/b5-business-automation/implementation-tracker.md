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
| S3 | ReminderService + EscalationService | — | — | ⏳ backlog |
| S5/S6 | ScheduleService + AutomationExecutionService (execution core) | — | — | ⏳ backlog |
| S7/S8 | AutomationPolicyService + AutomationRecoveryService (DLQ) | — | — | ⏳ backlog |
| S9/S10 | consumer wiring, notification-request writer (N1), API (P9) | — | — | ⏳ backlog |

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
| G0-B (membership runtime: OM.P0–P3) | ⏳ OPEN — membership НЕ доступен; репозитории это учитывают (никакого inference) |
| Scheduler (APScheduler bootstrap / advisory lock / tick) | ⛔ НЕ включён (флаги `AUTOMATION_SCHEDULER_ENABLED=False`; вне scope S1) |
| Consumers | ⛔ БЕЗ изменений (3 существующих consumer'а не трогались) |
| R5 (sla-overdue-checker фикс / health) | ⛔ UNRESOLVED (вне scope S1; план P6) |
| Public mutation APIs | ⛔ БЛОКИРОВАНЫ (`get_current_user` stub, план §12 precondition P9; endpoints не зарегистрированы) |
| Миграции | 049–052 applied (dev DB `alembic current == heads == 052`); 053+ зарезервированы org-membership |
| ADR-043 | Draft (НЕ менять; evidence-ревизия §12 добавлена 2026-08-05) |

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

*Обновлено 2026-08-06 (S2 P2 — deal-scoped fallback + strategy flag). Predecessors: b5-3-conditions.md,
b5-automation-freeze.md, implementation-plan.md, proposal.md.*
