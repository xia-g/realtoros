# ADR-054 Review — Parts 1–3: Evidence + Ownership + Persistence + Lifecycle + Roles + Ports + Dependency + Assignment + System Actor + Events + Isolation + Auth + Invariants + Deviations + Risks + Acceptance + ADR Status

```yaml
Epic:              Program B — B5 Business Automation
ADR:               ADR-054 (Organization Membership)
Review part:       3/3 — FINAL (auth classification, mutation API, migration
                   lineage, deferred features, invariants I16–I30 matrix,
                   deviations, risks, acceptance A1–A12, ADR status, G6
                   decision; parts 1–2 = sections 1–11, commits e19a89e + b4e01dc)
Branch:            feature/b5-business-automation
HEAD:              b4e01dc (part 2 baseline = part 1 commit)
Review date:       2026-08-08
Reviewer:          Architecture (subagent, parts 1–3)
Result:            ✅ ACCEPTED (ADR-054 status Draft → Accepted; G6-architecture CLOSED)
Scope:             Evidence + verdicts for sections 1–20; T1 test fix committed separately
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

---

# Часть 2 (секции 6–11)

## 6. Read-port contracts verdict — ✅ PASS

**Frozen B5 S1 contracts (ADR-054 §9.1/§9.2, freeze §9) против runtime-реализаций
OM.P3 (`MembershipQueryService`, `RolePoolResolverService`), проверено структурно
и по результатам (17 protocol-compat тестов):**

| Аспект контракта | Требование (ADR/freeze) | Реализация | Evidence |
|------------------|-------------------------|------------|----------|
| Канонический источник | Порты — Protocols, stdlib-only, живут в Organization Domain (I27) | `backend/services/organization/ports.py` — `@runtime_checkable` Protocols + frozen DTOs (`MemberRef{user_id,role_key,status}`, `Membership`, `ValidationResult`) | `test_reexport_identity` — automation/ports.py re-exportирует ТЕ ЖЕ объекты (identity, не копию) |
| Method signatures | Имена и порядок позиционных аргументов frozen (B5 зовёт позиционно внутри assignment tx) | Reader: `is_active_member(org,user)`, `get_membership(org,user)`, `list_active_members(org,*,limit=100,offset=0)`, `list_members_by_role(org,role_key,*,statuses=('active',))`, `validate_member(org,user,role_keys=None)`; Pool: `resolve_candidates(org,role_key,*,exclude_user_ids=None)`, `validate_role_eligibility(org,user,role_key)` | `test_method_names_and_argument_order`, `test_role_key_naming_seam` (role_key — никогда role_code на порте), `test_exclude_user_ids_keyword_only`, `test_pagination_defaults` (limit=100/offset=0, B4) |
| Async-форма | Каждый метод порта — coroutine | Все методы `async def` в обеих реализациях | `test_all_methods_are_coroutines` (оба класса) |
| Return types | `bool` / `Membership|None` / `list[MemberRef]` / `ValidationResult` | Аннотации совпадают; runtime-результаты проверены live | `test_return_annotations_match_frozen_contract`, `test_reader_is_active_member_bool`, `test_resolver_results_are_frozen_dtos` (MemberRef — единственная форма кандидата: user_id/role_key/status, без org/membership-id/profile) |
| Org scope by construction | org_id обязателен; нет lookup по membership id без org (I23) | Все методы принимают organization_id первым; в интерфейсе НЕТ unscoped get-by-id | `test_no_unscoped_membership_id_lookup` (inspect: params[1]=='organization_id' у всех 7 методов) |
| Deterministic ordering | joined_at ASC, id ASC (B4) | Репозиторий `order_by(joined_at.asc(), id.asc())` на list/list_active/list_members_by_role; RolePoolResolverService НЕ переупорядочивает | `test_deterministic_ordering_multiple_eligible` (staggered joined_at → точный порядок) |
| Inactive filtering | revoked/suspended исключены из candidate-запросов (I24) | `statuses=('active',)` по умолчанию; `CANDIDATE_STATUSES={active}`; статус-фильтр в SQL | `test_suspended_with_active_role_not_candidate`, `test_revoked_membership_not_candidate`, `test_archived_membership_not_candidate` (role_pool_resolver) |
| SYSTEM_USER_ID exclusion | System user никогда не кандидат (I28) | Дефенсивный фильтр `_SYSTEM_USER_UUID` в RolePoolResolverService + `validate_role_eligibility(system)→False`; create-time rejection | `test_system_user_never_eligible`, `test_system_user_never_candidate_or_eligible`, `test_system_user_not_counted_among_regular_candidates` |
| No circular dependencies | Импорт automation.ports НЕ должен тянуть organization persistence и наоборот | Чистые модули; composition root — pure factory | `test_automation_ports_import_does_not_pull_infrastructure` (sys.modules-проверка), `test_organization_domain_imports_do_not_pull_automation` |
| G0-B semantics | Capability not live → `MembershipCapabilityUnavailable`, не inference | Порт-докстринги фиксируют; реализация адаптера не имеет такого пути (capability всегда live в OM.P3), потребители обрабатывают | recipient_resolution/notification_gateway catch `MembershipCapabilityUnavailable` → pass-through (см. §8) |
| No cache / read-your-writes | No cache v1; reads внутри tx assignment видят свои записи | Обе реализации stateless, делегируют repository на той же session | `test_app_import.test_composition_root_returns_frozen_ports` (stateless resolver, тот же reader) |

**Protocol-compat сьюта: 17 тестов PASS** (`test_b5_protocol_compat.py`, 17 collected,
все зелёные на HEAD e19a89e). Поздних регрессий контракта нет: 119 тестов
(protocol-compat + assignment_provider + assignment_strategy + recipient_resolution
+ notification_gateway) — все PASS на HEAD.

**Вердикт: ✅ PASS.** Read-порты — точная реализация frozen B5 S1 контрактов:
сигнатуры/async/returns/ordering/inactive-фильтр/system-exclusion закреплены
тестами; circular-dependency и persistence-leakage исключены тестами импортов.

---

## 7. Dependency direction verdict — ✅ PASS

**Трассировка composition wiring (freeze §2/§9, I27):**

| Слой | Что делает | Файлы | Evidence |
|------|-----------|-------|----------|
| Organization Domain (services) | Владеет membership: sole writer + query service + role pool | `services/organization/service.py` (`OrganizationMembershipService`, `MembershipQueryService`), `role_pool.py` (`RolePoolResolverService`), `events.py`, `repositories.py` | §1 (part 1) |
| Organization Infrastructure | SQLAlchemy-адаптеры + **composition root** | `infrastructure/organization/` (repositories/), `__init__.py` (`build_membership_read_ports(session)` → `(MembershipQueryService, RolePoolResolverService)`) | `build_membership_read_ports` — session→порты; оба делят ОДИН reader (single read path I27) |
| B5 (Automation) | Потребляет ТОЛЬКО порты | `services/automation/ports.py` re-export (identity), `assignment_provider.py`, `assignment_service.py`, `notification_gateway.py` (порт), `recipient_resolution.py` | `test_reexport_identity`; `test_automation_ports_import_does_not_pull_infrastructure` |
| Composition root B5 | Инжектит reader/pool в сервисы | `infrastructure/automation/composition.py` (seam `notification_delivery_membership_reader`), `infrastructure/automation/notification_gateway.py` (`membership_reader` param), consumers adapters | gateway wired **без** reader до G6 (composition.py:193-197) — см. §8 |

**REJECT-проверки (то, что ADR/freeze запрещают):**

| Запрет | Проверка | Результат |
|--------|----------|-----------|
| Organization Domain импортирует Automation application services | grep `from backend.services.automation` в `services/organization/` + `infrastructure/organization/` → **0 совпадений** | ✅ |
| Organization Domain читает `automation_tasks` | grep `automation_tasks` в organization-коде → только docstring-упоминание в role_pool.py («never touches automation persistence») | ✅ |
| Circular domain dependencies | `test_organization_domain_imports_do_not_pull_automation` (fresh-import organization.ports/role_pool/service → ни один automation-модуль не подтягивается в sys.modules) | ✅ PASS |
| Direct persistence coupling (Automation → membership tables) | `test_automation_ports_import_does_not_pull_infrastructure` (import automation.ports → organization adapter/model НЕ загружаются); grep по automation-коду: только порт-импорты | ✅ PASS |

Единственная асимметрия направления: Organization Domain импортирует `SYSTEM_USER_ID`
из своего domain (`organization/domain/models.py`) — это внутридоменная константа,
не automation-зависимость (automation, наоборот, импортирует её из organization —
правильное направление).

**Вердикт: ✅ PASS.** Зависимости направлены строго в одну сторону:
Organization Domain → (реализует) порты; B5 → (потребляет) порты через composition
root. REJECT-критерии (организация импортирует automation, чтение automation_tasks,
циклы, прямой доступ к persistence) — все проверены и не выполняются.

---

## 8. Assignment integration verdict — ✅ PASS (G6-runtime proven; API deferral documented)

**Membership-backed runtime интеграция (ADR-054 §2.9, freeze §5/§9, plan §2 variant C):**

| Требование (G6-runtime) | Реализация | Evidence |
|--------------------------|-----------|----------|
| Membership-backed `AssignmentCandidateProvider` существует | `AssignmentCandidateProviderService` (`services/automation/assignment_provider.py`) — composes ONLY ports (reader, role_pool, deal_gateway); НЕТ session/repository | `test_provider_satisfies_frozen_protocol` (структурно `AssignmentCandidateProvider`), `test_resolve_returns_frozen_decision` |
| Explicit assignment валидирует membership | `validate_explicit_candidate` → `reader.validate_member` (+ get_membership); `AssignmentService.assign_explicit`/`reassign_task` зовут его строго | `test_active_member_returns_membership`, `test_inactive_member_raises`, `test_role_mismatch_raises_no_eligible_candidate`, `test_foreign_org_raises_no_eligible_candidate` |
| Role-pool assignment использует RolePoolResolver | `resolve_role_pool_candidates` → `role_pool.resolve_candidates` (kwonly exclude_user_ids); `assign_role_pool` — deterministic first candidate | `test_returns_pool_members`, `test_exclude_user_ids_applied`, `test_missing_role_raises` (пустой role → MissingRole, I25) |
| Cross-org assignment невозможен | Deal org snapshot валидируется против контекстного org: org-less → `SourceOrganizationMissing`, mismatch → `SourceOrganizationMismatch` (I17); explicit из чужого org → `NoEligibleCandidate` | `test_org_less_deal_raises_source_org_missing`, `test_org_mismatch_raises`, `test_foreign_org_raises_no_eligible_candidate`, `test_deal_org_mismatch_raises_source_org_mismatch` |
| Deterministic selection | Фиксированная цепочка explicit→deal→pool→system; pool order joined_at ASC,id ASC; pick = candidates[0]; стабильные reason-строки | `test_pool_deterministic_first`, `test_deterministic_ordering_multiple_eligible`, `test_no_candidate_reason_stable` (byte-identical reason), `test_explicit_wins` / `test_explicit_rejected_falls_to_deal` / `test_deal_rejected_falls_to_role_pool` |
| SYSTEM_USER_ID не может стать normal assignee | explicit system → `SystemUserNotAssignable`; deal creator == system → `deal_creator_is_system_user` (rejection); system-fallback в membership-режиме маппится в stable unassigned (`system_fallback_not_assignable`, НЕ assignee) | `test_system_user_raises`, `test_system_user_id_explicit_raises`, `test_membership_mode_system_fallback_not_assignable` (I28) |
| Deal-scoped fallback валидирует membership, НЕ инферит | `resolve_deal_scoped_candidate`: `deals.created_by` проверяется через reader (not_a_member/inactive_member/role_mismatch rejection), G0-B capability-unavailable → pass-through selection | `test_creator_not_a_member_rejected` («deals.created_by is NOT automatic proof of membership»), `test_inactive_creator_rejected`, `test_creator_role_mismatch_rejected`, `test_capability_unavailable_falls_through_not_raises` |
| OM runtime участвует в production-capable B5 composition | Composition root `build_membership_read_ports` структурно удовлетворяет B5 re-exported портам; `AssignmentService` стратегия `membership` (флаг `AUTOMATION_ASSIGNMENT_STRATEGY`, config.py:97) гоняет полную membership-цепочку; gateway/recipient-resolution имеют membership_reader backstop seam | `test_composition_root_returns_frozen_ports`, `test_membership_mode_role_pool_via_om_resolver`, `test_membership_mode_eligible_creator_assigned`, `test_strategy_default_is_deal_scoped`, `test_rollback_flag_value_no_schema_change` (rollback = env-значение) |

**Deferral note (НЕ валидирует ADR против):** production composition
(`build_automation_composition`) пока wire-ит gateway **без** membership reader
(composition.py:193-197: «membership backstop wiring lands with G6»), флаг
`automation.assignment-strategy` остаётся `deal_scoped` до B5 G6, публичных
мутирующих API нет (freeze §8, OM.P5). Это **задокументированный deferred-план**
(ADR §5 rollout OM.P4–P6, freeze §14/§15), а не drift: внутренняя runtime-интеграция
доказана (protocol-compat 17 + assignment 65 + strategy 13 + app import), а auth/API
явно deferred (ADR §2.7, freeze §11). Отсутствие public API caller'а не валидирует
ADR — internal runtime integration proven, auth/API deferral зафиксированы в самом ADR.

**Вердикт: ✅ PASS.** Membership-backed assignment chain полностью реализована и
покрыта: валидация членства во всех трёх путях (explicit/deal/pool), cross-org
невозможен, детерминизм закреплён, SYSTEM_USER_ID не assignee, deal-scoped
валидирует (не инферит), G6-swap — флагом без schema-изменений.

---

## 9. SYSTEM_USER_ID architecture verdict — ✅ PASS

**Политика I28 / ADR-054 §2.9 / freeze §10 против кода:**

| Требование | Реализация | Evidence |
|------------|-----------|----------|
| Нет fake memberships для SYSTEM_USER_ID | `create_membership(org, SYSTEM_USER_ID, …)` → `UnsupportedSystemActorMembershipError` (state machine, `domain/errors.py`) | `test_create_system_actor_rejected` (services), `test_system_user_never_candidate_or_eligible` (role_pool) |
| `validate_member(system)` = false | `MembershipQueryService.validate_member` — нет строки → `ValidationResult(False,False,False,('not_a_member',))`; `is_active_member(system)` → False | `test_validate_member_system_false` (services:522-533), `test_system_user_never_eligible` |
| RolePoolResolver исключает system actor | Дефенсивный фильтр `_SYSTEM_USER_UUID` в `resolve_candidates` + early-False в `validate_role_eligibility` | `test_system_user_not_counted_among_regular_candidates` |
| Assignment rejects SYSTEM_USER_ID как normal candidate | `SystemUserNotAssignable` в `validate_explicit_candidate` и `_try_explicit`; system-fallback никогда не assignee (см. §8) | `test_system_user_raises`, `test_system_user_id_explicit_raises`, `test_membership_mode_system_fallback_not_assignable` |
| System commands — отдельные actor semantics | actor=None → provenance `actor=system`, `source=system` в envelope+metadata; `AssignmentService._validate_actor` запрещает SYSTEM_USER_ID как actor identity (`InvalidActorIdentity`) | `test_system_actor_provenance` (events), `_validate_actor` в assignment_service.py:893-904 |
| Нет per-org system membership seeds | Миграция 054 не содержит `5055acf6` и никаких INSERT | `test_no_system_membership_seed` PASS |
| Fake membership workaround = blocker | ADR §3 вариант G отклонён («нет evidence; искажает candidate-семантику»); freeze §10.1 «НЕ получает строку членства»; в коде нет пути создания | grep: единственные упоминания 5055acf6 — константа + тесты; ни одного INSERT |

**Вердикт: ✅ PASS.** System-actor архитектура реализована 1:1: SYSTEM_USER_ID
никогда не получает членство, не кандидат, не assignee, не actor identity; system
действия маркируются `actor=system`/`source=system`; сид запрещён тестом миграции.

---

## 10. Events and outbox verdict — ✅ PASS

**Финальный event inventory (freeze §7, ADR-054 §2.6, I26):**

| Аспект | Требование | Реализация | Evidence |
|--------|-----------|------------|----------|
| v1 emitted set | ровно {created, suspended, revoked, archived, role_assigned} | `V1_EMITTED_EVENTS` frozenset; emitter `assert event_type in V1_EMITTED_EVENTS` | `test_v1_emitted_events_are_the_frozen_five` |
| v2 frozen contracts | {activated, role_revoked} — контракт зафиксирован, НЕ emitted | Константы объявлены; emitter-assert → AssertionError; сервисные методы `reactivate`/`revoke_role` детерминированно отклоняют | `test_v2_events_have_no_emission_path`, `_DEFERRED_V2_MUTATIONS` |
| Versioned contracts | event_version=1; аддитивность (ADR-006 heritage) | `EVENT_VERSION=1`; payload per-type, additive-only | envelope+pytest §10 |
| Envelope | event_id, event_type, event_version, occurred_at, organization_id, membership_id, user_id, causation_id, correlation_id, actor, source, state | `_build_envelope` — полный набор ключей; organization_id в payload (I5), correlation/causation в metadata (I4) | `test_created_envelope_and_payload` (все поля + metadata), `test_events_carry_correlation_and_causation` |
| Payloads per transition | created: role_code/status/joined_at; suspended: suspended_at; revoked: revoked_at; archived: archived_at; role_assigned: role_code+prev_role_code | `_build_envelope` branches | `test_lifecycle_event_payloads`, `test_role_assigned_payload_with_prev_role` |
| **Production bug fix: caller event_id preserved** | Outbox row id PINNED к caller event_id (ранее EventAdapter чеканил свой → re-emit дублировал row) | `replace(integration_event, event_id=eid)` после `EventAdapter.to_integration`; idempotent INSERT | `test_outbox_row_id_pinned_to_caller_event_id` (row id == envelope id == integration id), `test_caller_event_id_distinct_from_autogenerated` |
| Replay не дублирует outbox rows | `ON CONFLICT (id) DO UPDATE` — replay-safe | `_insert_outbox` raw SQL | `test_replay_same_command_no_duplicate_outbox` (create replay → 1 row), `test_replay_same_event_id_refreshes_single_row`, `test_deterministic_serialization` |
| Transactional rollback удаляет event | mutation + event атомарны; rollback → ничего | service не коммитит; file_engine rollback-тест | `test_rollback_persists_no_outbox_row` (0 outbox + 0 members), `test_failed_transition_persists_no_outbox_rows`, `test_failed_transition_leaves_no_partial_state` |
| Event identity стабильна | Один event_id = одна строка; causation/correlation стабильны при replay | Каждый переход ровно одно событие; parent id как causation | `test_causation_stable_across_replay` (2 перехода → 2 события, causation=['cause-parent', parent.id]) |
| Different legitimate events distinct | Разные event_id → разные строки | Авто-генерация uuid4 при отсутствии caller id | `test_different_event_ids_stay_different_rows` (оба emitter и replay suite) |
| Record как implementation evidence | ADR §7 фиксирует event_id fix как «Production correctness fix (OM.P2)» | 9 replay-regression тестов (`test_event_replay_regression.py`) | suite: 9 PASS |

**Вердикт: ✅ PASS.** Events/outbox: финальный v1-набор без лишних путей эмиссии,
versioned envelope+payloads, caller event_id preserved (production fix задокументирован
в ADR §7), replay-safe без дубликатов, rollback-атомарность, стабильная identity,
различимость событий — всё закреплено 9+ тестами replay-регрессии и event-сьютой.

---

## 11. Organization isolation verdict — ✅ PASS

**I23/I24 против negative-test evidence:**

| Требование | Реализация | Negative-test evidence (цитаты) |
|------------|-----------|---------------------------------|
| Все membership queries org-scoped | Каждый метод порта/репозитория требует organization_id; нет unscoped get-by-id | `test_no_unscoped_membership_id_lookup`: «The port surface has NO membership-id lookup without org scope (I23)» |
| Нет lookup по membership ID alone across tenant | `get(org, membership_id)` — всегда с org; `get_by_user(org, user)` — бизнес-ключ; кандидаты не экспонируют membership_id | `test_candidate_shape_is_frozen_memberref_only` / `test_no_membership_id_or_org_id_in_candidates` |
| Cross-org reads → not found | Foreign org → None/False/[] (нет existence hint) | `test_query_membership_with_foreign_org_absent` (get_membership→None, is_active_member→False), `test_list_members_of_foreign_org_empty`, `test_resolve_candidates_cross_org_empty`, `test_validate_role_in_foreign_org_false`, `test_non_existent_org_stable_empty`, `test_malformed_ids_valid_uuid_but_unknown` |
| Cross-org writes rejected | CAS `WHERE id AND org`; foreign org → `MembershipNotFoundError` (404, не 403) | `test_cross_org_suspend_not_found` («cross-org lifecycle update → MEMBERSHIP_NOT_FOUND (404 semantics)»), `test_cross_org_assign_role_not_found` |
| Roles не leak между org | Org-scoped role queries; чужой user не появляется | `test_no_foreign_org_identifier_leak` («Foreign-org memberships never appear in any org-scoped result»), `test_role_revoked_in_one_org_does_not_affect_another` |
| Candidate resolution не смешивает org | Pool/reader фильтруют по org; provider валидирует deal-org snapshot | `test_resolve_candidates_cross_org_empty` («org_a's members never leak into org_b»), `test_deal_org_mismatch_raises_source_org_mismatch` |
| User может иметь разный status в разных org | Per-row status/role/version; distinct rows UNIQUE(org,user) | `test_role_revoked_in_one_org_does_not_affect_another` (revoke в org A, org B остаётся eligible) |
| Events/audit preserve org | Envelope несёт organization_id (I5); AuditEntry несёт organization_id | `test_created_envelope_and_payload` (p['organization_id']==str(org)), AuditEntry(organization_id=…) в assignment_service |
| Org-less writes rejected | `_require_org` → `MissingOrganizationError` | `test_org_less_lifecycle_write_rejected` |

**Вердикт: ✅ PASS.** Org-изоляция по построению: все read-пути org-scoped,
cross-org reads → not-found/empty, cross-org writes → 404, роли и кандидаты не
leak, per-org статусы независимы, события/audit сохраняют org. Negative evidence
покрывает каждый пункт.

---

## Drift findings (part 2)

| # | Finding | Тип | Severity | Статус |
|---|---------|-----|----------|--------|
| T1 | (из part 1, без изменений) `test_no_other_migration_references_054` FAILED — stale invariant «054 = head» | Stale test | ⚠️ Medium | Открыт → part 3 / отдельный коммит |
| T2/T3 | (из part 1) freeze «миграция 053»; ADR §7 «371 passed» | Косметика/инфо | ℹ️ | Документировано |
| T4 | **NEW (инфо, не drift):** production composition `build_automation_composition` пока не wire-ит `membership_reader` в gateway (composition.py:193-197), флаг `assignment-strategy` = `deal_scoped` до G6 | Задокументированный deferred (ADR §5 OM.P4-P6, freeze §14/§15) | ℹ️ Info | Не требует действия: внутренняя runtime-интеграция proven (§8), публичные API/auth deferred в ADR |

Архитектурных drift'ов в scope part 2 (ports, dependency, assignment, system actor,
events, isolation) — **0**.

---

## Test totals (evidence, HEAD e19a89e)

| Suite | Команда | Результат |
|-------|---------|-----------|
| Organization unit (полный) | `PYTHONPATH=. backend/.venv/bin/python -m pytest backend/tests/unit/organization/ --asyncio-mode=auto -q` | **163 passed, 1 failed** (T1), 2.96s |
| Protocol compat (17) + assignment provider + strategy + recipient + gateway | `… test_b5_protocol_compat.py test_assignment_provider.py test_assignment_strategy.py test_recipient_resolution.py test_notification_gateway.py` | **119 passed**, 1.21s |
| Protocol compat + assignment (task-команда) | `… test_b5_protocol_compat.py test_assignment_provider.py` | **65 passed** (в составе 119) |
| Events + replay + role pool + services + ports | `… test_organization_events.py test_event_replay_regression.py test_role_pool_resolver.py test_organization_services.py test_organization_ports.py` | **90 passed**, 1.54s |
| Automation unit (полный) | `… backend/tests/unit/automation/ --asyncio-mode=auto -q` | **961 passed**, 28.78s |

Единственный failure — T1 (stale migration-test invariant, из part 1); все
part-2-релевантные сьюты зелёные.

---

## Вердикты (part 2)

| Секция | Вердикт |
|--------|---------|
| 6. Read-port contracts | ✅ PASS — 17 protocol-compat тестов; сигнатуры/async/returns/ordering/inactive-фильтр/system-exclusion/no-cycles закреплены; регрессий нет |
| 7. Dependency direction | ✅ PASS — Organization реализует порты, B5 потребляет через composition root; REJECT-проверки (org→automation импорт, automation_tasks, циклы, persistence coupling) — 0 нарушений |
| 8. Assignment integration | ✅ PASS — membership-backed chain (explicit/deal/pool/system) proven; cross-org невозможен; детерминизм; SYSTEM_USER_ID не assignee; deal-scoped валидирует не инферит; G6-swap флагом; API/auth deferral задокументированы |
| 9. SYSTEM_USER_ID | ✅ PASS — нет fake memberships (create rejected + no seed), validate→False, pool исключает, assignment rejects, actor=system semantics, сид запрещён тестом |
| 10. Events/outbox | ✅ PASS — финальный v1-набор, versioned envelope/payloads, caller event_id preserved (production fix в ADR §7), replay-safe, rollback-атомарность, stable identity, distinct events |
| 11. Organization isolation | ✅ PASS — org-scope by construction; cross-org reads→not-found, writes→404; zero role/candidate leak; per-org статусы; org в events/audit; negative evidence на каждый пункт |

Part 2 scope завершён (секции 6–11 + вердикты).

---

# Часть 3 (секции 12–20) — FINAL

## 12. Auth limitation classification — **B (explicitly deferred application/API concern)**

**Вопрос:** ADR-054 язык про `get_current_user` stub — это architecture blocker (A)
или explicitly deferred application/API concern (B)?

**Вердикт: B.** Полная API security не была обещана ADR как часть acceptance —
наоборот, она **явно исключена** из скоупа принятия:

| Evidence | Значение |
|----------|----------|
| ADR-054 §2.7: «Application authorization (кто мутирует членство) — **deferred до стабилизации auth** (E8: `get_current_user` stub, JWT verify не подключён, org-claim нет)» | Deferral зафиксирован в самом ADR при принятии решения, не как oversight |
| ADR-054 §2.7: «**Полная API security НЕ заявляется** до реального auth (требование задачи)» | Acceptance criteria ADR НЕ включают complete authorization |
| Freeze §11: «`get_current_user` — stub (api/dependencies.py:35–50); JWT verify не подключён; org-claim нет. Поэтому: **полная API security НЕ заявляется**; гарантируется только domain-correctness изоляция» | Freeze явно разделяет domain-correctness (гарантируется с v1) и application authorization (deferred) |
| ADR-054 §6 Deferred: «auth (JWT verify, org-claim, авторизация операторов)» | Auth — в списке явно deferred |
| ADR-054 §5 rollout: «**OM.P4–P5**: read API (B4), auth integration, мутирующий API» | Auth integration — отдельный rollout-слайс после review |
| `backend/api/dependencies.py:35–50` — stub: возвращает `ctx.user_id` / `"stub-user-id"` при любом credentials, без JWT verify, без org-claim | Фактическое состояние соответствует §2.7/freeze §11 |
| Domain-correctness изоляция (org-scope by construction, I23) доказана секциями 1–11 — работает **независимо** от auth | Membership domain architecture валидна самостоятельно |
| Мутирующие API не зарегистрированы (freeze §8; проверено §13) — нет insecure endpoint на stub | Stub не экспонирует опасный путь |

**Заключение:** membership domain architecture валидна независимо от auth;
`get_current_user` stub — публичная authorization неполна, НО это явно deferred
application/API concern, задокументированный в ADR §2.7/§6 и freeze §11, а не
нарушение ADR. ADR **не обещал** complete authorization как часть acceptance →
не blocker. Auth замена stub → OM.P5, отдельный ADR если изменит контракты
(freeze §11).

---

## 13. Mutation API decision — ✅ safe deferral (НЕ missing domain functionality)

| Проверка | Результат |
|----------|-----------|
| Public membership mutation APIs отсутствуют/disabled | grep `member` в `backend/api/routes/` → **0 файлов, 0 совпадений**; freeze §8: POST/PUT-мутации «НЕ регистрируются до OM.P5 (auth)»; ADR §7: «Mutation APIs \| **Disabled** \| POST/PUT-мутации членства не регистрируются до OM.P5» |
| Нет insecure endpoint на stub | Нет ни одного membership route (read или write) в `backend/api/` — stub `get_current_user` не используется ни одним membership handler |
| Internal services получают trusted org/actor context через controlled composition | `OrganizationMembershipService` вызывается только из domain/infrastructure composition с явными org/user аргументами; actor provenance (created_by/updated_by, NULL=system) на уровне service; B5 assignment chain — через порты (§7/§8) |
| Требовал ли ADR mutation APIs для v1 | **Нет**: ADR §5 rollout ставит мутирующий API в OM.P5 (после auth); freeze §8 «НЕ регистрируются до OM.P5»; §6 deferred. Capability закрыта (G0-B), runtime доступен внутренне |

**Заключение:** отсутствие публичных mutation APIs — **safe deferral** в рамках
самого ADR (freeze §8, ADR §5/§6/§7), НЕ missing domain functionality.
OrganizationMembershipService (sole writer) полностью реализован и протестирован
(секции 1–3); публичное экспонирование — осознанно отложено за auth-гейтом.

---

## 14. Migration lineage verdict — ✅ PASS (chain valid, single head)

| Проверка | Результат |
|----------|-----------|
| Chain 054→055→056→057, один head | `down_revision`: 055=`054_organization_members`, 056=`055_execution_lifecycle_states`, 057=`056_notification_request_fields`; programmatic head-check → **единственный head `057_notification_delivery`**; 054 имеет ровно одного ребёнка (055) — ветвления нет |
| OM следует за B5 049–052 lineage корректно | 054.down_revision = `052_notifications_organization_id` (B5 head на момент merge); 054 — **не 053**: перенумерация 053→054 задокументирована (ADR §2.8, freeze §12, миграция docstring «Renumbered: 053 -> 054»), вызвана merge-порядком B5 049–052, symbolic order сохранён (membership раньше G6) |
| 055–057 не нарушают ownership | 055 (execution lifecycle states), 056 (notification request fields), 057 (notification delivery) — automation/notification-таблицы, НЕ membership: ни одна не создаёт/не пишет `organization_members` (проверено part 1 §1 grep) |
| Downgrade behavior tested | 054 downgrade = `drop_table` (допустим до активации в проде, freeze §12); `test_upgrade_and_downgrade_present` PASS; 055–057 — аддитивные (I31 B5) |
| No migration history rewrite | История не переписывалась: файл 054 существует с OM.P1 под именем 054; перенумерация зафиксирована в docstring и ADR §2.8, не silent rewrite |
| ADR-054 текст про obsolete exact number (053) | ADR §2.8 уже говорит «Миграция **054_organization_members** … Перенумерована 053 → 054» — корректно; §1.2 «миграции 053+» — symbolic dependency wording (plan-level), допустимо; freeze §3 (I30 check-column) и §12 упоминают «миграция 053» — косметика T2, уточняется в freeze-update (§20) |

**Заключение:** chain valid: 054 — законный линейный преемник 052, 055–057 —
законные линейные преемники 054, один head, никакого ветвления и никакого
rewrite истории. T1-тест кодировал устаревший инвариант «054 = head» — исправлен
(отдельный коммит, §19).

---

## 15. Deferred features — классификация (ни один не блокирует acceptance)

| Feature | Классификация | Обоснование |
|---------|---------------|-------------|
| Invitation workflow (invited) | Future enhancement (v2) | ADR §2.3: «invited — deferred (нет onboarding; create = сразу active)»; freeze §4; v2-контракт зафиксирован |
| Public mutation API | Future enhancement (OM.P5, после auth) | ADR §5/§6/§7, freeze §8 — явно deferred; НЕ required для v1 |
| JWT org claims | Future enhancement (auth program E8) | ADR §2.7/§6; org-claim нет в JWT — задокументировано |
| Production auth stabilization | Future enhancement (OM.P5) | ADR §2.7, freeze §11 — explicit deferral, не blocker (§12) |
| Least-loaded assignment | Future enhancement (B5 v2) | ADR §6 «least-loaded assignment (B5 v2)»; ADR-054 §2.4: resolver — eligibility-only, НЕ assignment policy |
| User availability | Future enhancement | Не в v1-скоупе (candidate-статусы = membership status); availability — B5-сторона |
| Advanced team hierarchy | Future enhancement | Не в ADR v1 (v1: single role per membership, registry codes) |
| Org-local permission model | Future enhancement | ADR §2.4: «authorization permissions — отсутствуют до auth (deferred)» |

Ни один из них не был mandatory для v1-acceptance: все перечислены в ADR §6 /
freeze §14 как явно deferred, контракты будущих версий зафиксированы (v2 события,
reactivate, invited), а v1-capability полностью реализована.

---

## 16. Invariants I16–I30 matrix (org-membership-freeze §3)

| # | Инвариант | Вердикт | Evidence |
|:-:|-----------|---------|----------|
| I16 | `public.organization_members` — единственный canonical источник user↔org membership | **PROVEN** | Audit OM.0: ни одна таблица с (org,user) парой до 054; миграция 054 создаёт таблицу; sole writer (§1 part 1); grep по другим писателям — 0 |
| I17 | UNIQUE(organization_id, user_id) — один membership на пару | **PROVEN** | `uq_org_members_org_user` в миграции 054; `test_create_idempotent_by_org_user` (повторный create → existing, без события) |
| I18 | OrganizationMembershipService — sole writer | **PROVEN** | §1 part 1: INSERT/UPDATE-путь только через service → repository; automation — порты-only |
| I19 | org и user immutable в членстве | **PROVEN** | `cas_transition` guard (ValueError при org/user в values); нет update-пути; freeze I19: SQL-триггер не требуется — service не имеет пути |
| I20 | Нет hard delete; финал = archived | **PROVEN** | `DELETE FROM organization_members` / `delete(OrganizationMember` — 0 совпадений repo-wide; интерфейс репозитория без delete |
| I21 | Статусная машина active/suspended/revoked/archived | **PROVEN** | §3 part 1: `ALLOWED_TRANSITIONS`, CHECK `ck_org_members_status`, terminal statuses, invalid-transition tests |
| I22 | Оптимистичная конкуренция: version на каждой мутации | **PROVEN** | CAS `WHERE … version=:expected_version`; `ConcurrencyConflictError`; `test_stale_caller_version_conflict` PASS |
| I23 | Org-изоляция: каждый query org-scoped; нет lookup по membership id без org | **PROVEN** | §11 part 2: `test_no_unscoped_membership_id_lookup`; все методы порта принимают organization_id первым |
| I24 | revoked/suspended исключены из candidate-запросов | **PROVEN** | `CANDIDATE_STATUSES={active}`; statuses=('active',) default; 3 negative-теста PASS |
| I25 | Нет role inference: org-роль ≠ глобальная роль ≠ role-pool | **PROVEN** | §4 part 1: registry codes (manager/agent/admin/viewer) ≠ глобальные roles; `roles` не читается; unknown role → RoleNotFoundError / [] |
| I26 | События org.member.* через Transactional Outbox, payload org, metadata correlation | **PROVEN** | §10 part 2: V1_EMITTED_EVENTS, envelope-тесты, outbox INSERT ON CONFLICT, 9 replay-тестов |
| I27 | Automation потребляет членство только через порты | **PROVEN** | §1/§7: re-export identity, port-only imports в automation, `test_automation_ports_import_does_not_pull_infrastructure` |
| I28 | System-actor политика: SYSTEM_USER_ID без фейкового членства | **PROVEN** | §9 part 2: create rejected, validate→False, pool-фильтр, no seed (test_no_system_membership_seed) |
| I29 | Таблицы членства — в public, НЕ automation schema | **PROVEN** | `test_public_schema_not_automation` PASS; миграция 054 без schema="automation" |
| I30 | Миграции аддитивные, FK RESTRICT org/user (история не стирается) | **PROVEN** | `test_no_destructive_cascade` PASS (RESTRICT + SET NULL, no CASCADE); 054–057 аддитивные |

**Критичных NOT PROVEN — 0.** Все 15 инвариантов I16–I30 — **PROVEN** с прямым
evidence (миграция/репозиторий/service/порты/тесты/composition/B5 integration).
Ни один инвариант не SUPERSEDED (реализация нигде не слабее freeze; три усиления
— gen_random_uuid default, lifecycle-timestamp CHECK, индексы — задокументированы
в part 1 §2 как согласованные с freeze, не supersede).

---

## 17. Deviation table (architecture decision → implementation)

| # | Architecture decision (ADR/freeze) | Implementation | Difference | Rationale | Safe? | ADR update required? |
|---|------------------------------------|----------------|------------|-----------|:-----:|:---------------------:|
| D1 | Миграция «053+» (ADR §1.2 plan-level) | Фактический файл **054** | Номер 053→054 | Merge-порядок B5 049–052; документировано ADR §2.8 + freeze §12 + docstring | ✅ Safe | Нет (уже документировано; §14) |
| D2 | Lifecycle: ADR §2.3 диаграмма «suspended ⇄ active (reactivate v2)» | v1: НЕТ reactivate; suspend → только revoke/archive; reactivate → детерминированный `InvalidLifecycleTransitionError` | v2-переход не реализован в v1 | Freeze §4: reactivate — v2; v1-контракт фиксирует rejection | ✅ Safe | Нет (совпадает с freeze §4; v2-контракт зафиксирован) |
| D3 | Роль: ADR §2.2 — одна колонка `role_code`, таблица `organization_member_roles` отклонена для v1 (альтернатива D) | v-table: одна строка = один role_code; отдельной role-таблицы нет | Нет отдельной таблицы ролей | ADR §2.2/альтернатива D: мульти-роль без потребителей; v2 аддитивно | ✅ Safe | Нет (ADR сам решил так) |
| D4 | Event inventory (ADR §2.6, freeze §7): v1 emitted {created,suspended,revoked,archived,role_assigned} | `V1_EMITTED_EVENTS` — ровно 5; v2-константы (activated, role_revoked) без emitter-пути | Нет | Freeze §7; assert в emitter | ✅ Safe | Нет |
| D5 | CAS/version (ADR §2.2, I22) | `version` INT DEFAULT 1 + CAS `WHERE version` + ConcurrencyConflictError | Нет | Совпадает 1:1 | ✅ Safe | Нет |
| D6 | Read adapter shape (ADR §7): stateless MembershipQueryService, MemberRef DTO, pagination | `MembershipQueryService` + `RolePoolResolverService`, оба stateless, MemberRef{user_id,role_key,status} | Нет | Совпадает 1:1 (part 2 §6) | ✅ Safe | Нет |
| D7 | System actor impl (ADR §2.9, I28) | reject create, validate→False, pool-фильтр, actor=system provenance, no seed | Нет | Совпадает 1:1 (part 2 §9) | ✅ Safe | Нет |
| D8 | Composition wiring (ADR §5 OM.P6, freeze §14/§15) | `build_membership_read_ports(session)` существует; production B5 composition пока не wire-ит membership reader в gateway (composition.py:193–197), флаг `deal_scoped` до G6 | Membership wiring в production composition — deferred | ADR §5 rollout OM.P4–P6; G6-swap флагом; задокументировано (T4) | ✅ Safe (deferred, не drift) | Нет (уже в ADR §5) |

**Ни одного unsafe deviation.** Все различия — задокументированные решения самого
ADR/freeze (D2–D7) или документированная перенумерация/деferral (D1, D8).
ADR-update не требуется ни по одному пункту.

---

## 18. Risks re-evaluation (ADR §4 / freeze §13 против текущего состояния)

| Риск | Статус | Evidence |
|------|--------|----------|
| Нет original membership source | **RESOLVED** | Миграция 054 + OrganizationMembershipService (sole writer) создали canonical источник (I16/I18); G0-B CLOSED |
| Global roles unscoped | **RESOLVED (design-level)** | I25: org-роли — отдельный registry (manager/agent/admin/viewer), inference запрещена; глобальные `roles` не читаются OM (part 1 §4) |
| Auth stub (get_current_user) | **DEFERRED (documented)** | ADR §2.7/§6, freeze §11; классификация B (§12); не blocker; OM.P5 |
| SYSTEM_USER_ID legacy (hardcoded recipient) | **MITIGATED / deferred** | I28: system никогда не кандидат/assignee/actor; N5 (hardcoded recipient removal) — B5-owned, вне ADR-054; system-fallback → stable unassigned (part 2 §8/§9) |
| Nullable deal org (`deals.organization_id`) | **MITIGATED (runtime)** | `SourceOrganizationMissing` / `SourceOrganizationMismatch`; deal-scoped chain обрабатывает org-less deals; audit + метрика (part 2 §8) |
| Candidate resolution dependency (membership lookup в assignment tx) | **RESOLVED** | Membership-backed chain реализована и протестирована (part 2 §8); capability-absent → deal-scoped fallback (G0-B tolerance) |
| Cross-org leakage | **RESOLVED** | Org-scope by construction (I23); negative-тесты (part 2 §11): cross-org reads→not-found, writes→404, zero leak |
| Event replay duplication | **RESOLVED** | Outbox `ON CONFLICT (id) DO UPDATE`; caller event_id pinned (production fix OM.P2); 9 replay-тестов (part 2 §10) |

**Блокирующих рисков — 0.** Все риски resolved / mitigated / explicitly deferred
(и deferred-риски задокументированы в ADR §4/§6, freeze §13/§14 как принятые).

---

## 19. Acceptance criteria A1–A12

| # | Критерий | Вердикт | Evidence |
|:-:|----------|:-------:|----------|
| A1 | Org ownership (membership принадлежит Organization Domain; Automation — порты-only) | ✅ **PASS** | §1: sole writer, порты-only, 0 drift |
| A2 | Canonical persistence (миграция 1:1 с ADR §2.2/§5.1) | ✅ **PASS** | §2: 054 applied; RESTRICT/SET NULL, UNIQUE, CHECK, version, индексы; усиления задокументированы |
| A3 | Org isolation (org-scope by construction, zero cross-org leak) | ✅ **PASS** | §11: negative-тесты на каждый пункт |
| A4 | Lifecycle (4 статуса, терминальность, CAS, outbox-атомарность) | ✅ **PASS** | §3: state machine 1:1 с freeze §4/§7 |
| A5 | Role semantics (5 концепций разделены, inference отсутствует) | ✅ **PASS** | §4: registry, eligibility-only resolver |
| A6 | Read ports (frozen B5 S1 контракты реализованы) | ✅ **PASS** | §6: 17 protocol-compat тестов |
| A7 | SYSTEM_USER_ID (нет fake membership, никогда кандидат/assignee) | ✅ **PASS** | §9: create rejected, validate→False, no seed |
| A8 | Outbox idempotency (replay-safe, без дубликатов) | ✅ **PASS** | §10: 9 replay-тестов, ON CONFLICT (id) |
| A9 | No direct table coupling (Automation не трогает membership persistence) | ✅ **PASS** | §7: REJECT-проверки, import-isolation тесты |
| A10 | Runtime integration (membership-backed assignment chain) | ✅ **PASS** | §8: assignment 65 + strategy 13 + app import; G6-runtime механика proven |
| A11 | Auth gated (мутации за auth; нет insecure endpoint на stub) | ✅ **PASS** | §12/§13: mutation APIs не зарегистрированы вообще (сильнее гейта); stub не экспонирует пути; внутренние вызовы — trusted composition |
| A12 | No blocking risk | ✅ **PASS** | §18: 0 блокирующих рисков |

**Все 12 критериев — PASS.** A11 выполнен усиленно: публичные мутирующие API
отсутствуют (не просто gated), поэтому stub-авторизация не экспонирует ни одного
insecure endpoint. Deferred-элементы (auth integration, public read/mutation APIs,
G6 production swap) — явно вне acceptance-скоупа ADR (ADR §5/§6, freeze §8/§11/§14).

---

## 20. ADR status + G6 decision + freeze update

### ADR-054 status: **ACCEPTED** (Draft → Accepted)

Принятие обосновано, НЕ «code exists»: все 15 инвариантов I16–I30 PROVEN (§16),
все 12 acceptance criteria A1–A12 PASS (§19), архитектурных drift'ов — 0 (parts
1–2), unsafe deviations — 0 (§17), блокирующих рисков — 0 (§18), auth/API —
explicit deferral (§12/§13/§15), migration lineage valid (§14). Остаётся только
T1 (stale test) — исправлен отдельным коммитом.

**Follow-ups (не блокируют принятие, уже задокументированы в ADR §5/§6):**
OM.P4–P5 auth integration + read APIs (B4) + мутирующий API; OM.P6 B5 swap
`assignment-strategy=membership`; N5 hardcoded recipient removal (B5-owned);
v2: invited/reactivate/multi-role. ADR-043 остаётся Draft (B1–B6 + B5.5).

### G6-architecture: **CLOSED** (отдельного blocker нет)

ADR-054 Accepted закрывает единственный открытый architecture-компонент G6
(tracker §12: «G6-architecture OPEN — ADR-054 Draft»). G6-runtime остаётся
PARTIAL с caveat (assign_* 0 production callers, membership wiring в composition
— P6; tracker §12/§ND5) — это B5-owned operational wiring, вне acceptance-скоупа
ADR-054, и НЕ влияет на G6-architecture verdict. ADR-054 update фиксирует это.

### Freeze update (org-membership-freeze.md) — минимально, только где evidence требует

- §3 I30 check-column: «миграция 053» → «миграция 054» (T2, фактический номер).
- §12 уже корректен (054 applied, перенумерация задокументирована).
- §15 gate «ADR-054 Accepted» → CLOSED (2026-08-08, evidence — этот review).
- Добавлена строка implementation evidence: invariants I16–I30 PROVEN, deviations
  D1–D8 accepted, acceptance A1–A12 PASS.
- Frozen решения НЕ менялись (никаких правок под accidental code).

---

## Drift findings (final, part 3)

| # | Finding | Тип | Severity | Статус |
|---|---------|-----|----------|--------|
| **T1** | `test_no_other_migration_references_054` — устаревший инвариант «054 = head»; 055 — законный линейный преемник | Stale test | ⚠️ Medium | ✅ **FIXED** (отдельный коммит: разрешён единственный линейный successor 055, ветвление по-прежнему запрещено) |
| T2 | freeze §3 (I30) «миграция 053» | Косметика документации | ℹ️ Low | ✅ Исправлено в freeze-update (§20) |
| T3 | ADR-054 §7 «371 passed» | Устаревшая цифра | ℹ️ Info | ✅ Обновлено в ADR-054 update (см. ниже) |
| T4 | Production composition не wire-ит membership reader; флаг deal_scoped до G6 | Задокументированный deferred | ℹ️ Info | Не требует действия (ADR §5; G6-runtime PARTIAL caveat) |

Архитектурных drift'ов по итогам всех трёх частей — **0**.

---

## Test totals (final, HEAD b4e01dc + T1 fix)

| Suite | Команда | Результат |
|-------|---------|-----------|
| Organization unit (полный) | `PYTHONPATH=. backend/.venv/bin/python -m pytest backend/tests/unit/organization/ --asyncio-mode=auto -q` | **164 passed, 0 failed** (T1 fixed), 2.96s |
| Automation + consumers | `… backend/tests/unit/automation/ backend/tests/unit/consumers/ --asyncio-mode=auto -q` | **1040 passed, 0 failed**, 29.39s |
| App import smoke | `… test_app_import.py` | **2 passed** |

## Вердикты (final, parts 1–3)

| Секция | Вердикт |
|--------|---------|
| 1. Ownership | ✅ PASS |
| 2. Canonical persistence | ✅ PASS (finding T1 — stale test, fixed) |
| 3. Lifecycle | ✅ PASS |
| 4. Role semantics | ✅ PASS |
| 5. Multi-org | ✅ PASS |
| 6. Read-port contracts | ✅ PASS |
| 7. Dependency direction | ✅ PASS |
| 8. Assignment integration | ✅ PASS (G6-runtime механика proven) |
| 9. SYSTEM_USER_ID | ✅ PASS |
| 10. Events/outbox | ✅ PASS |
| 11. Organization isolation | ✅ PASS |
| 12. Auth classification | ✅ B — explicitly deferred application/API concern |
| 13. Mutation API | ✅ Safe deferral (НЕ missing functionality) |
| 14. Migration lineage | ✅ PASS (chain 054→055→056→057, single head 057) |
| 15. Deferred features | ✅ Ни один не блокирует acceptance |
| 16. Invariants I16–I30 | ✅ 15/15 PROVEN |
| 17. Deviations | ✅ D1–D8 — все safe, ADR update не требуется |
| 18. Risks | ✅ 0 blocking; resolved/mitigated/deferred |
| 19. Acceptance A1–A12 | ✅ 12/12 PASS |
| 20. ADR status | ✅ **ACCEPTED**; G6-architecture **CLOSED** |

**ADR-054: Draft → ACCEPTED. G6-architecture: CLOSED. Review завершён (3/3).**
