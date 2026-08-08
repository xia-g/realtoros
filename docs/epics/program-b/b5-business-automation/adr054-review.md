# ADR-054 Review — Part 1: Evidence + Ownership + Persistence + Lifecycle + Roles

```yaml
Epic:              Program B — B5 Business Automation
ADR:               ADR-054 (Organization Membership, Draft)
Review part:       1/3 — ownership, persistence, lifecycle, roles, multi-org
Branch:            feature/b5-business-automation
HEAD:              f70a087
Review date:       2026-08-08
Reviewer:          Architecture (subagent, part 1)
Scope:             Evidence + verdicts ONLY; parts 2-3 (read ports, dependency
                   direction, assignment, SYSTEM_USER_ID, events, isolation,
                   auth, migration lineage, invariants, deviations, risks,
                   acceptance criteria, ADR status update) — NOT in this part
```

## 0. Method

Evidence collected by reading: ADR-054 (full), org-membership-freeze.md (I16–I30),
b5-automation-freeze.md (membership-relevant sections), s7-notification.md /
nd1-delivery-audit.md (OM mentions), `backend/services/organization/*` (domain,
events, repositories, service, role_pool, ports), `backend/infrastructure/organization/*`
(adapter + composition root), `backend/models/organization_member.py`, migration
`054_organization_members.py`, automation ports / assignment_provider /
recipient_resolution / notification_gateway, and the test suite under
`backend/tests/unit/organization/` + `backend/tests/unit/automation/`.

Drift greps (all excluding `.venv`/`__pycache__`):
`organization_members|OrganizationMember` across `backend/services/automation/` and
`backend/infrastructure/automation/`; `DELETE FROM organization_members` /
`delete(OrganizationMember` repo-wide; `text(` SQL in automation; `roles` table
reads in the organization domain; cache/shadow-state markers.

---

## 1. Ownership verdict — ✅ PASS (no drift)

**Утверждение ADR-054 §2.1 / freeze §2: OrganizationMembershipService — sole writer
`public.organization_members`; capability внутри существующего Organization BC;
Automation — только через порты (I27).**

| Evidence | Результат |
|----------|-----------|
| Таблица `public.organization_members` создаётся миграцией 054 в schema **public** (не automation) — `test_public_schema_not_automation` PASS | ✅ I29 |
| Единственный INSERT/UPDATE-путь к таблице — `SQLAlchemyOrganizationMembershipRepository` (infrastructure/organization/), вызываемый только `OrganizationMembershipService` (services/organization/service.py) | ✅ I18 |
| `OrganizationMembershipService` — sole writer: все мутации (create/suspend/revoke/archive/assign_role) проходят state machine → repository CAS | ✅ I18 |
| Automation НЕ импортирует ORM: grep `organization_member` в `backend/services/automation/` → только re-export порта в `ports.py:61-67` (`from backend.services.organization.ports import ...`) и docstring-упоминания | ✅ I27 |
| Automation НЕ импортирует таблицу: `backend/infrastructure/automation/notification_gateway.py:77` импортирует **порт** `OrganizationMembershipReader` (не модель, не таблицу) | ✅ I27 |
| Нет raw SQL из Automation по membership-таблицам: все `text(` в `infrastructure/automation/adapters.py` — по своим automation-таблицам | ✅ I27 |
| Нет membership persistence в automation schema: миграции 049–052/055–057 не создают таблиц членства | ✅ I29 |
| Нет shadow state / кэшей: grep cache → только «No cache in v1» в docstring'ах | ✅ freeze §9 |
| Role eligibility НЕ дублирована в AssignmentService: `AssignmentCandidateProviderService` (services/automation/assignment_provider.py) **не имеет session/repository**, весь eligibility — через порты `reader.validate_member` / `role_pool.resolve_candidates` | ✅ I25/I27 |
| Notification/Workflow не владеют membership: `SQLAlchemyNotificationGateway` принимает `membership_reader` как опциональный G0-B backstop, wired **без** него до G6 (composition.py:193-197) | ✅ |
| Organization domain не импортирует automation-модули (freeze §15 note; `test_organization_domain_imports_do_not_pull_automation`) | ✅ |
| B5 потребляет frozen read ports, не таблицы: assignment_provider/recipient_resolution/notification_gateway используют только `OrganizationMembershipReader`/`RolePoolResolver` из `organization/ports.py` | ✅ |
| Новый bounded context НЕ создан: код живёт в `services/organization/` + `infrastructure/organization/` (существующий Organization BC, контекст #3 freeze v4) | ✅ |

**Вердикт: ✅ PASS.** Ownership-модель ADR-054 реализована точно: membership принадлежит
Organization Domain, Automation — потребитель через порты. Drift по владению не обнаружен.

---

## 2. Canonical persistence verdict — ✅ PASS (1 stale test, не архитектурный drift)

**Миграция `054_organization_members.py` (applied; chain: …052 → 054 → 055 → 056 → 057)
против ADR-054 §2.2/§5.1 и freeze I16–I30:**

| ADR-054 §2.2 требование | Миграция 054 | Совпадение |
|--------------------------|--------------|-----------|
| id UUID PK (surrogate) | `sa.Uuid() PK, server_default gen_random_uuid()` | ✅ (усиление: default) |
| organization_id UUID NOT NULL, FK compliance.organization_profiles ON DELETE **RESTRICT** | `nullable=False`, FK `fk_org_members_organization_id` → `compliance.organization_profiles(organization_id)` `ondelete="RESTRICT"` | ✅ |
| user_id UUID NOT NULL, FK public.users ON DELETE **RESTRICT** | `nullable=False`, FK `fk_org_members_user_id` → `users(id)` `ondelete="RESTRICT"` | ✅ |
| role_code VARCHAR(50) NOT NULL, registry-validated (НЕ DB CHECK) | `String(50), nullable=False`, **без** CHECK | ✅ I25 |
| status VARCHAR(20) NOT NULL, CHECK IN (active,suspended,revoked,archived) | `String(20), nullable=False, server_default 'active'`, `ck_org_members_status` | ✅ I21 |
| lifecycle timestamps TIMESTAMPTZ | joined_at NOT NULL default now(); suspended_at/revoked_at/archived_at nullable | ✅ |
| version INT NOT NULL DEFAULT 1 (optimistic concurrency) | `Integer, nullable=False, server_default '1'` | ✅ I22 |
| created_by/updated_by UUID NULL FK users SET NULL | оба FK `ondelete="SET NULL"`, nullable | ✅ |
| source VARCHAR(50) NOT NULL DEFAULT 'api' | `String(50), server_default 'api'` | ✅ |
| created_at/updated_at TIMESTAMPTZ | оба NOT NULL default now() | ✅ |
| **UNIQUE(organization_id, user_id)** | `uq_org_members_org_user` | ✅ I17 |
| Роли в этой таблице? | **Да**, одна колонка `role_code` на строку (v1 single-role); отдельной таблицы `organization_member_roles` **нет** — отклонена для v1 (ADR §2.2), v2 аддитивно | ✅ |
| Historical role preservation | v1: роль перезаписывается через `assign_role`; история роли — только в событии `org.member.role_assigned` (prev_role_code). Отдельных исторических role-строк нет → исторические строки не создают duplicate-кандидатов | ✅ (v1-контракт) |
| Индексы | `ix_org_members_org_status (org,status)`, `ix_org_members_org_role (org,role_code,status)`, `ix_org_members_user (user_id)` | ✅ (усиление, freeze §5 role-pool index) |
| FK behavior / destructive cascade | RESTRICT org/user (история никогда не каскадно удаляется); SET NULL для actor; **CASCADE отсутствует** (`test_no_destructive_cascade` PASS) | ✅ I30 |
| Hard delete | Нет: `DELETE FROM organization_members` / `delete(OrganizationMember` — 0 совпадений repo-wide (I20); интерфейс репозитория не экспонирует delete | ✅ I20 |
| org/user immutability | Application-level (frozen aggregate + state machine без update-пути для org/user; `cas_transition` guard `ValueError` если values содержат org/user) — SQL-триггер не требуется по freeze I19 | ✅ I19 |
| Immutability CHECK | **Нет** DB CHECK на неизменяемость org/user — соответствует freeze I19 («SQL-триггер не требуется — service не имеет пути») | ✅ (документировано) |
| Lifecycle-консистентность timestamp'ов | **Усиление**: `ck_org_members_lifecycle_timestamps` — статус ↔ набор timestamp'ов (suspended требует suspended_at; archived требует revoked_at + archived_at) | ✅ (freeze §4, сильнее ADR-таблицы) |
| Seed | Нет seed (I28; `test_no_system_membership_seed` PASS) | ✅ |
| downgrade | `drop_table` — допустим до активации в проде (freeze §12) | ✅ |
| Schema | public, НЕ automation (I29) | ✅ |

**Расхождения ADR ↔ миграция:** ни одного содержательного. Три усиления, согласованных с
freeze (gen_random_uuid default; lifecycle-timestamp CHECK; индексы). Косметика:
freeze §3 строка I30 и §12 упоминают «миграция 053» — фактический файл 054 (перенумерация
053→054 документирована в ADR §2.8 и freeze §12; не drift).

**⚠️ Drift-находка T1 (stale test, не архитектура):**
`backend/tests/unit/organization/test_organization_migrations.py::test_no_other_migration_references_054`
**FAILED** на HEAD f70a087 (1 failed / 163 passed в org-сьюте). Тест написан в OM.P1, когда 054
была head, и запрещает ЛЮБОЙ миграции ссылаться на 054 как down_revision. После merge B5
миграция `055_execution_lifecycle_states` законно продолжает линейную цепочку
(`down_revision = "054_organization_members"`) — это документированный сценарий
(freeze §12: «membership раньше G6, линейная цепочка без ветвления»; DB head 057).
Тест кодирует устаревший инвариант «054 = head». Ветвления нет — 055 единственный
линейный наследник. Предлагаемый фикс (часть 3/отдельный коммит): разрешить ровно один
линейный наследник (055) или переформулировать в «нет ВЕТВЛЕНИЯ от 054».
Это тестовый drift, НЕ архитектурный; на вердикты не влияет, но ломает «все зелёные».

**Вердикт: ✅ PASS** (persistence-модель 1:1 с ADR; единственный finding — stale migration test T1).

---

## 3. Lifecycle verdict — ✅ PASS

**Реальная state machine (`domain/state_machine.py` + `domain/enums.py`) против freeze §4/§7:**

| Аспект | Реализация | Evidence |
|--------|-----------|----------|
| Состояния | `active / suspended / revoked / archived` (StrEnum); `TERMINAL_STATUSES = {revoked, archived}`; `CANDIDATE_STATUSES = {active}` | enums.py |
| Переходы | create→active; `active→suspended`; `{active,suspended}→revoked`; `revoked→archived`; change_role: active→active. НЕТ suspended→active (reactivate deferred v2) | `ALLOWED_TRANSITIONS` state_machine.py |
| Sole writer | Все мутации — только `OrganizationMembershipService` (create/suspend/revoke/archive/assign_role) → state machine → repo CAS; прямых UPDATE статуса вне service нет | grep I18 |
| Org scope | `_require_org()` на каждой команде; cross-org suspend/assign_role → `MembershipNotFoundError` (404, не existence hint); `test_cross_org_suspend_not_found`, `test_cross_org_assign_role_not_found` PASS | I23 |
| CAS | `expected_version` + `cas_transition` (`UPDATE … WHERE id AND org AND status=:expected_status AND version=:expected_version`); adapter различает not-found / stale status / stale version; `assert_version` → `ConcurrencyConflictError`; `test_stale_caller_version_conflict` PASS | I22 |
| Actor | `created_by/updated_by` provenance; actor=None → система (событие `actor=system`); SYSTEM_USER_ID create → `UnsupportedSystemActorMembershipError`; `test_create_system_actor_rejected` PASS | I28 |
| Timestamps | Каждый переход ставит ТОЛЬКО свой timestamp (suspended_at/revoked_at/archived_at), joined_at на create; DB CHECK `ck_org_members_lifecycle_timestamps` дублирует консистентность | freeze §4 |
| Event emission | Тот же tx: `OrganizationMembershipEventEmitter` → `event_outbox` (Transactional Outbox I10); v1-набор {created, suspended, revoked, archived, role_assigned}; v2-константы (activated, role_revoked) НЕ имеют emitter-пути (`assert event_type in V1_EMITTED_EVENTS`); `test_events_carry_correlation_and_causation`, `test_failed_transition_leaves_no_partial_state` PASS | I26 |
| Outbox atomicity | Service НЕ коммитит (`test_service_never_commits_internally` PASS, file_engine rollback); коммит — владелец tx (get_session); событие и write в одной транзакции | I10 |
| Idempotency | create idempotent по (org,user) — повторный вызов возвращает existing без события (`test_create_idempotent_by_org_user`); assign_role idempotent при том же коде; outbox INSERT `ON CONFLICT (id) DO UPDATE` — replay-safe (`test_event_replay_regression.py`, 9 тестов) | I17 |
| Invalid transition | `InvalidLifecycleTransitionError` (409); недопустимые переходы (напр. suspend→active, archive из active) отклоняются; `test_invalid_transitions_rejected`, `test_reactivate_deferred_v2` PASS | I21 |
| suspended/revoked не кандидаты | `CANDIDATE_STATUSES={active}`; `list_active` фильтр `status='active'`; `list_members_by_role` default `statuses=('active',)`; `test_suspended_with_active_role_not_candidate`, `test_revoked_membership_not_candidate`, `test_archived_membership_not_candidate` PASS | I24 |
| Reactivation | Нет в v1: `reactivate()` → детерминированное `InvalidLifecycleTransitionError` (существующее членство) / `MembershipNotFoundError` (нет); v2-контракт зафиксирован | freeze §4 |

**Вердикт: ✅ PASS.** Lifecycle-модель v1 реализована 1:1 с freeze §4/§7: 4 статуса,
терминальность revoked/archived, reactivate deterministically rejected, CAS на каждой
мутации, outbox-атомарность, идемпотентность, org-scope по построению.

---

## 4. Role semantics verdict — ✅ PASS

**Разделение 5 ролевых концепций (ADR §2.4, freeze §5):**

| Концепция | Где живёт | Отделена? |
|-----------|-----------|-----------|
| Глобальные application roles (8, таблица `roles`) | legacy, вне OM | ✅ OM НЕ читает `roles` (grep: в organization-домене только docstring-упоминания); registry — code-level |
| Organization membership roles | `role_code` + `OrganizationRoleRegistry` (`manager/agent/admin/viewer`, V1_ROLE_CODES) | ✅ registry-валидация, НЕ DB CHECK, НЕ глобальные roles (I25) |
| B5 role pools | `RolePoolResolver` → `list_members_by_role(org, role_code, statuses=[active])` — ссылается на org role codes | ✅ потребитель, не владелец |
| Deal responsibility | `deals.created_by` — НЕ членство; `AssignmentCandidateProvider.resolve_deal_scoped_candidate` валидирует creator через reader (creator без членства → `creator_not_a_member`) | ✅ inference запрещена (G0-B «never infer») |
| Authorization permissions | отсутствуют до auth (deferred) | ✅ |

| Проверка | Результат |
|----------|-----------|
| 8 global roles НЕ переиспользованы как membership truth | ✅ коды registry (manager/agent/admin/viewer) ≠ глобальные roles; `test_create_unknown_role_rejected`, `test_assign_role_unknown_code` PASS |
| Role assignment org-scoped | ✅ `assign_role(org, user, code)`; cross-org → `MembershipNotFoundError` (404) |
| Revoked roles excluded | ✅ статус-фильтр active (I24); revoked/archived не кандидаты (тесты §3) |
| Duplicate active roles prevented | ✅ UNIQUE(org,user) = одна строка = одна роль в v1; assign_role того же кода → idempotent no-op (no write/no event); `DuplicateRoleError` зарезервирован (v2 multi-role) |
| Historical role rows не создают duplicate-кандидатов | ✅ v1 без role-истории в БД (одна колонка role_code); история — в событии (prev_role_code) |
| `RolePoolResolver` возвращает eligibility, НЕ assignment policy | ✅ resolve_candidates → list[MemberRef] (порядок joined_at ASC, id ASC); validate_role_eligibility → bool; НЕТ workload/least-loaded/round-robin/assignment-логики (документировано как B5 territory); выбор кандидата `candidates[0]` — B5-сторона (assignment_provider), не OM |
| Implicit fallback global role → membership role | ✅ отсутствует: unknown role_code → `RoleNotFoundError` (registry) / `[]` (resolver, no inference, I25); пустой пул → B5 system-fallback + audit + метрика |
| SYSTEM_USER_ID | ✅ `validate_role_eligibility(org, system, role)` → False; defensive filter в role_pool; никогда кандидат (I28) |

**Вердикт: ✅ PASS.** Ролевая семантика чистая: org membership role — единственная
canonical org-роль; глобальные roles, role-pool, deal responsibility и permissions
разделены; inference нигде не происходит; RolePoolResolver — eligibility-only.

---

## 5. Multi-org membership verdict — ✅ PASS

| Требование | Evidence |
|------------|----------|
| Один user в нескольких org — distinct rows | UNIQUE(org,user) разрешает (user, orgA) и (user, orgB); `test_role_revoked_in_one_org_does_not_affect_another` — same user, revoke в org A, org B остаётся eligible |
| Независимый lifecycle/роли per org | per-row status/role/version/timestamps; `test_role_revoked_in_one_org_does_not_affect_another` PASS |
| Нет cross-org role leakage | `test_no_foreign_org_identifier_leak` (чужой user не появляется в результатах org A), `test_resolve_candidates_cross_org_empty`, `test_validate_role_in_foreign_org_false` PASS |
| B5 candidate resolution использует requested org | все методы reader/pool принимают organization_id (signature-тест `test_no_unscoped_membership_id_lookup`); `AssignmentCandidateProvider` валидирует deal-org snapshot против контекстного org (`SourceOrganizationMismatch` / `SourceOrganizationMissing`) |
| Same user active в одной org, suspended в другой — безопасно | per-row статусы; verify через `test_role_revoked_in_one_org_does_not_affect_another` (тот же паттерн для revoked); cross-org lifecycle-команды → 404 (`test_cross_org_suspend_not_found`) |
| Нет unscoped global listing | интерфейс порта не имеет get-by-membership-id без org; `test_no_unscoped_membership_id_lookup` PASS |

**Вердикт: ✅ PASS.** Мульти-org модель реализована и покрыта тестами: distinct rows,
независимый lifecycle, отсутствие утечек и cross-org операций по построению.

---

## Drift findings (критично)

| # | Finding | Тип | Severity | Статус |
|---|---------|-----|----------|--------|
| **T1** | `test_no_other_migration_references_054` FAILED (org-сьют: 1 failed / 163 passed). Кодирует устаревший инвариант «054 = head»: B5-миграция `055_execution_lifecycle_states` законно продолжает линейную цепочку (down_revision=054; freeze §12, DB head 057). Ветвления нет. | Stale test (не архитектурный drift) | ⚠️ Medium — ломает «all green»; фикс — тест, не код | Открыт → предлагается в part 3 / отдельный docs+test коммит: разрешить единственного линейного наследника (055) |
| T2 | freeze §3 (I30) и §12 упоминают «миграция 053» при фактическом файле 054 | Косметика документации | ℹ️ Low | Уже документировано (ADR §2.8, freeze §12); не drift |
| T3 | ADR-054 §7 заявляет «371 passed org+automation» (OM.P3-эпоха, до 055–057) | Устаревшая цифра в ADR | ℹ️ Info | Актуально: org 163/1, automation 961 — см. totals ниже |

Архитектурных drift'ов (владение, persistence, lifecycle, роли, multi-org) — **0**.

---

## Test totals (evidence, HEAD f70a087)

| Suite | Команда | Результат |
|-------|---------|-----------|
| Organization unit | `PYTHONPATH=. backend/.venv/bin/python -m pytest backend/tests/unit/organization/ --asyncio-mode=auto -q` | **163 passed, 1 failed** (T1), 2.95s |
| Protocol compat + assignment | `… test_b5_protocol_compat.py test_assignment_provider.py test_recipient_resolution.py` | **61 passed**, 0.31s |
| Automation unit (полный) | `… backend/tests/unit/automation/ --asyncio-mode=auto -q` | **961 passed**, 29.10s |

Единственный failure — T1 (stale migration-test invariant); все остальные зелёные.

---

## Вердикты (part 1)

| Секция | Вердикт |
|--------|---------|
| 1. Ownership | ✅ PASS — Organization Domain владеет; Automation — порты-only (I27); drift 0 |
| 2. Canonical persistence | ✅ PASS — миграция 054 1:1 с ADR §2.2/§5.1 (RESTRICT/SET NULL, UNIQUE, CHECK, version, индексы, no-delete); finding T1 (stale test) |
| 3. Lifecycle | ✅ PASS — state machine 1:1 с freeze §4/§7; CAS, outbox-атомарность, idempotency, reactivate rejected |
| 4. Role semantics | ✅ PASS — 5 концепций разделены; inference отсутствует; resolver — eligibility-only |
| 5. Multi-org | ✅ PASS — distinct rows, независимый lifecycle, zero leakage, org-scope by construction |

Part 1 scope завершён. Parts 2–3 (read ports, dependency direction, assignment,
SYSTEM_USER_ID, events, isolation, auth, migration lineage, invariants, deviations,
risks, acceptance criteria, ADR-054 status update) — вне этого документа.
