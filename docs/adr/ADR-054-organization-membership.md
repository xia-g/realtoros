---
title: "Organization Membership — canonical user↔org membership в Organization Domain"
status: Accepted
date: 2026-08-05
review_date: 2026-08-08
review_evidence: docs/epics/program-b/b5-business-automation/adr054-review.md (parts 1–3, commits e19a89e/b4e01dc; invariants I16–I30 15/15 PROVEN, acceptance A1–A12 12/12 PASS, 0 architectural drift)
author: RealtorOS Architecture
context: Gate G0 для B5 (ADR-043 Draft, blocker B1). B5.4 решение «вариант B» — Organization Membership принадлежит Organization Domain. Реализация B5 не начинается до закрытия Gate G0.
based_on:
  - docs/architecture/org-membership-audit.md (Phase OM.0, evidence)
  - docs/architecture/org-membership-proposal.md (Phase OM.1, capability)
  - docs/architecture/architecture-freeze-v4.md (I1–I15, контекст #3 Organization Domain)
  - docs/adr/ADR-043-automation-bounded-context.md (Draft)
  - feature/b5-business-automation@c13880d (B5.4 plan §B1, миграции 053+)
supersedes: —
extends: Organization Domain (freeze v4, контекст #3)
base_commit: ed62d30
---

# ADR-054: Organization Membership — canonical user↔org membership

> **Статус: Accepted (2026-08-08).** G0-A пройден; реализация OM.P0–P3 закоммичена и verified
> (evidence — §7); формальный review (parts 1–3, adr054-review.md) завершён: 15/15 инвариантов
> I16–I30 PROVEN, 12/12 acceptance criteria PASS, 0 архитектурного drift. Контракты — frozen.
> Follow-ups (auth integration, публичные APIs, B5 swap) — §5/§6, не блокируют принятие.

---

## 1. Контекст

### 1.1 Проблема

B5 (Automation) не может безопасно выбирать кандидатов (assignment), резолвить получателей
уведомлений и строить org-изолированные роли: **user↔org membership не существует** ни под каким
именем. Аудит Phase OM.0 (org-membership-audit.md, HEAD `ed62d30`):

- `users`/`roles`/`clients`/`deal_participants`/`communications`/`tasks`/`notifications` —
  **ни одна таблица не имеет `organization_id`** (grep по backend/models/ → только `deals.organization_id`, nullable);
- `roles` — глобальные (8 system-ролей), org-scope отсутствует;
- JWT payload = `{sub, email, role(role_id)}` — **org-claim нет**; `get_current_user` — **stub**
  (api/dependencies.py:35–50);
- 3 B5 consumer'а пишут уведомления с **hardcoded recipient** `5055acf6-…` (SYSTEM_USER_ID);
- в проде: 0 организаций, 3/3 сделки org-less, 6 users, 8 глобальных ролей, notifications = 0;
- `deals.created_by` NOT NULL, orphans = 0 — валиден, но не гарантирует членство.

### 1.2 Решение-источник

B5.4 (implementation-plan.md §B1) зафиксировал: **вариант B (canonical)** — Organization Membership
принадлежит **Organization Domain**; ADR-054 отдельный (не amendment ADR-043); миграции **053+** в
`public`; события `org.member.*`; API `/organizations/{id}/members`; Automation — только через порт
`OrganizationMembershipReader`. Вариант A (Identity/Access контекст) отклонён: **такого контекста не существует**.

---

## 2. Решение

### 2.1 Ownership и placement

**OrganizationMembershipService — sole writer** таблицы `public.organization_members` (capability
внутри существующего **Organization BC**, контекст #3 freeze v4). Новый bounded context НЕ создаётся
(одна таблица не оправдывает контекст). Таблицы — в `public`, НЕ в automation schema.

### 2.2 Data model (final)

Одна таблица v1 (полный DDL — proposal §5.1):

| Колонка | Тип | Правила |
|---------|-----|---------|
| id | UUID PK | surrogate |
| organization_id | UUID NOT NULL | FK compliance.organization_profiles ON DELETE **RESTRICT** (org immutable в членстве) |
| user_id | UUID NOT NULL | FK public.users ON DELETE **RESTRICT** (user immutable; FK без стирания истории) |
| role_code | VARCHAR(50) NOT NULL | org-роль, registry-validated (НЕ DB CHECK) |
| status | VARCHAR(20) NOT NULL | CHECK IN ('active','suspended','revoked','archived') |
| joined_at / suspended_at / revoked_at / archived_at | TIMESTAMPTZ | lifecycle-метки |
| version | INT NOT NULL DEFAULT 1 | optimistic concurrency |
| created_by / updated_by | UUID NULL FK users SET NULL | provenance (NULL = system actor) |
| source | VARCHAR(50) NOT NULL DEFAULT 'api' | provenance: api/import/system |
| created_at / updated_at | TIMESTAMPTZ | |
| **UNIQUE(organization_id, user_id)** | | один membership на пару |

`organization_member_roles` (мульти-роль, active_from/active_until) — **оценена и отклонена для v1**
(0 потребителей; один role_code покрывает role-pool); v2 — аддитивно. `metadata` JSONB — не justified, deferred.

### 2.3 Lifecycle

`active → suspended ⇄ active(reactivate v2) → revoked → archived`; `invited` — **deferred** (нет
onboarding; create = сразу active). Revoke необратим; hard delete запрещён (I20). Переходы только
через OrganizationMembershipService (I18), с version-check (I22) и событием в outbox (I10).

### 2.4 Role semantics

Орг-роль членства (role_code + OrganizationRoleRegistry — code-level policy) **отделена** от
глобальных `roles` (scope/ownership не совпадают; inference запрещена, I25), от automation role-pool
(потребитель, ссылается на org role codes), от deal responsibility (deals.created_by) и от
authorization permissions (нет permission-системы до auth).

### 2.5 Integration contracts

Порты (Protocols, stdlib-only): `OrganizationMembershipReader` (`is_active_member`, `get_membership`,
`list_active_members`, `list_members_by_role`, `validate_member`) и `RolePoolResolver`
(`resolve_candidates`, `validate_role_eligibility`). Все org-scoped by construction (org_id обязателен);
no cache v1; ошибка порта → deal-scoped fallback + audit + метрика (НЕ fail-жёстко). Automation
потребляет порты, **не таблицы** (I27).

### 2.6 Events

`org.member.created / suspended / revoked / archived / role_assigned` (.v1, emitted);
`org.member.activated / role_revoked` (.v1-контракт, emitted в v2). Envelope: event_id, event_type,
event_version=1, occurred_at, organization_id, membership_id, user_id, causation_id, correlation_id,
actor, source, state. Через EventAdapter.to_integration() → event_outbox (I10), payload содержит
organization_id (I5), metadata содержит correlation_id (I4).

### 2.7 Authorization implications

- **Domain-correctness изоляция** (org-scope по построению) — гарантируется с v1.
- **Application authorization** (кто мутирует членство) — **deferred до стабилизации auth** (E8:
  `get_current_user` stub, JWT verify не подключён, org-claim нет). До тех пор: внутренние вызовы —
  trusted services; мутирующий API за auth-gate; read API — с явной фиксацией временной лимитации.
- **Полная API security НЕ заявляется** до реального auth (требование задачи).

### 2.8 Migration approach

Head после merge B5 — `052`. Миграция **054_organization_members** (public, аддитивная, I30;
downgrade = drop; verification SQL; rollout: после review ADR-054, до B5 G6) — создана в OM.P1 и
**applied**. Перенумерована 053 → 054 (B5 049–052 влились первыми; symbolic order: membership
раньше G6, линейная цепочка сохранена, без ветвления).

### 2.9 System actor policy

SYSTEM_USER_ID (`5055acf6-…`, config.py:77) — строка существует в проде (bulk-seed 2026-06-11,
вне репозитория), но **не получает фейковое членство** (нет evidence принадлежности к org).
System-actions bypass membership validation с `actor=system`/`source=system`; system user НЕ кандидат
(`validate_member` → False — корректный контракт); выделенный system-user seed — deferred (auth-программа).

---

## 3. Альтернативы (рассмотрены, отклонены)

| Вариант | Оценка | Вердикт |
|---------|--------|---------|
| A: Identity/Access контекст (B5.4) | Контекста не существует: users/roles без org, JWT без org-claim, get_current_user stub | ❌ |
| B: Отдельный bounded context «Membership» | Одна таблица ≠ контекст; граница фиктивна | ❌ |
| C: Переиспользовать `roles` для org-ролей | Глобальный seed-ownership + scope без org → искажение семантики; permissions JSONB не по назначению | ❌ |
| D: `organization_member_roles` в v1 | Мульти-роль без потребителей; второй lifecycle; join на чтении | ❌ (v2) |
| E: Членство в automation schema | Нарушает владение (Automation — потребитель, не владелец identity-данных); B5.4 явно запрещает | ❌ |
| F: Membership выводить из deals.created_by | created_by = deal responsibility, не членство; org-less deals (3/3 в проде); system user | ❌ |
| G: Фейковое членство для SYSTEM_USER_ID | Нет evidence; искажает candidate-семантику | ❌ |

---

## 4. Последствия

**Положительные:**
- B1 (ADR-043) получает источник: org-scoped candidate selection, recipient resolution, role-pool
  eligibility — без join'ов и без hardcoded recipients.
- Орг-изоляция по построению (domain-correctness) — фундамент для будущего auth.
- Аддитивность: ни один существующий контракт не меняется (I30); 0 строк в проде → миграция данных не нужна.
- Мульти-роль/invited/metadata — аддитивные v2 с заранее зафиксированными контрактами событий.

**Отрицательные / ограничения:**
- v1 — одна org-роль на членство (мульти-роль — v2).
- Мутирующий API недоступен до auth (E8) — операционное членство только через trusted/internal путь.
- Глобальный user lifecycle (users.status/deleted_at) не связан с членством в v1 (риск зафиксирован).
- В проде capability работает вхолостую (0 org) до появления org-данных; деградация B5 deal-scoped сохраняется.
- Нумерационные коллизии (I16+ обеих веток, 053 vs 049–052) — разрешаются при merge (freeze §10).

## 5. Rollout

1. **G0-A** (этот пакет): ADR-054 Draft + audit + proposal + freeze закоммичены → B5 S1 стартует.
2. Review ADR-054 → GO → **OM.P0–P3** (contracts → migration 054 → repos → read ports) →
   **G0-B** — ✅ **выполнено** (реализация закоммичена на feature/org-membership; evidence §7).
3. **OM.P4–P5**: read API (B4), auth integration, мутирующий API.
4. **OM.P6**: B5 swap `assignment-strategy=membership` (флаг), recipient resolution.
5. **OM.P7**: observability, деградационные метрики, финальная верификация.
6. ADR-054 → **Accepted (2026-08-08)** после verified реализации (G0-B) + формального review
   (adr054-review.md parts 1–3: 15/15 инвариантов PROVEN, A1–A12 PASS, 0 drift); B5 G6-architecture
   CLOSED этим принятием; G6-runtime wiring (production composition + strategy swap) — OM.P6/B5-side.
   ADR-043 остаётся Draft до закрытия B1–B6 + verified B5.5 (этот ADR закрывает B1, не весь список).

## 6. Deferred (явно)

invited/onboarding · reactivate · мульти-роль (`organization_member_roles`) · org-owned role config
таблица · metadata JSONB · глобальный user lifecycle sync · auth (JWT verify, org-claim, авторизация
операторов) · выделенный system-user seed · cross-org admin · least-loaded assignment (B5 v2).

## 7. Implementation evidence (G0-B, OM.P0–P3)

Реализация на ветке `feature/org-membership` (коммиты OM.P0–P3). G0-B **CLOSED**.

| Артефакт | Статус | Детали |
|----------|--------|--------|
| Миграция | **054 applied** | `backend/migrations/versions/054_organization_members.py` (перенумерована 053→054 при merge B5 049–052; verification SQL PASS на throwaway PG; аддитивная I30, downgrade=drop) |
| ORM + repositories | OM.P2 | `backend/infrastructure/organization/` — SQLAlchemy-адаптер, version-check (I22), RESTRICT-семантика (I19/I20) |
| Service (sole writer) | OM.P2 | `OrganizationMembershipService` — tx, события через outbox (I26), статусная машина (I21), system-actor provenance (I28) |
| Read adapter | OM.P3 | `MembershipQueryService` — stateless, org-scope by construction (I23), pagination limit=100/offset=0, статус-фильтр active по умолчанию (I24), no cache |
| Role pool | OM.P3 | `RolePoolResolverService` — stateless, делегирует MembershipQueryService; кандидаты — `MemberRef{user_id, role_key, status}`; `exclude_user_ids` kwonly |
| Composition root | OM.P3 | `build_membership_read_ports(session)` в `backend/infrastructure/organization/__init__.py` — удовлетворяет B5-портам (структурно + re-export identity, I27) |
| Порт-тесты | 164 passed (org) + 1040 (automation+consumers) | `pytest backend/tests/unit/organization/` — **164/164** (T1 stale migration-test fixed 2026-08-08); `pytest backend/tests/unit/automation/ backend/tests/unit/consumers/` — **1040 passed**; app import smoke (`import main`) OK |
| SYSTEM_USER_ID (I28) | Реализована | `validate_role_eligibility(org, SYSTEM_USER_ID, …)` → False; system user никогда не кандидат; фейковое членство не создаётся |
| Auth stub (E8) | НЕ заявляется | `get_current_user` — stub (api/dependencies.py); полная API security НЕ заявляется (§2.7); мутирующие routes НЕ зарегистрированы (OM.P5) |
| Mutation APIs | **Disabled** | POST/PUT-мутации членства не регистрируются до OM.P5 (freeze §8) |
| event_id replay fix | **Production correctness fix** (OM.P2) | Outbox row id PINNED к caller `event_id` (ранее EventAdapter чеканил свой → re-emit дублировал outbox row); re-emit → `ON CONFLICT (id) DO UPDATE`, без дубликатов; зафиксировано test_event_replay_regression.py (9 тестов) |

**Deferred (B5-owned, НЕ входят в G0-B):** least-loaded assignment (B5 v2), активация
scheduler/consumers, публичные read APIs (B4), swap `automation.assignment-strategy=membership`
(B5 G6). G0-B их НЕ открывает.

**B5 dependency note:** Automation потребляет членство только через порты (I27); organization
domain не импортирует automation-модули (проверено тестами изоляции импортов в
test_b5_protocol_compat.py).

## 8. Статус

**Accepted (2026-08-08).** Предложен 2026-08-05 (Draft). G0-A пройден (review-вердикт на
proposal-пакет); реализация OM.P0–P3 закоммичена на feature/org-membership и verified (G0-B
CLOSED, evidence §7). Формальный review завершён 2026-08-08 (adr054-review.md parts 1–3,
commits e19a89e/b4e01dc): **15/15 инвариантов I16–I30 PROVEN, 12/12 acceptance criteria
A1–A12 PASS, 0 архитектурного drift, 0 unsafe deviations, 0 blocking risks** (auth/API —
explicit deferral, классификация B). Контракты этого ADR — **frozen**. B5 G6-architecture
CLOSED этим принятием; G6-runtime wiring остаётся за B5 (OM.P6). Follow-ups: OM.P4–P5
(auth integration, read API B4, мутирующий API), OM.P6 (B5 swap), N5 (hardcoded recipient
removal, B5-owned), v2 (invited/reactivate/multi-role) — §5/§6.

## 9. Связь с другими ADR

| ADR | Связь |
|-----|-------|
| **ADR-043** (Automation, Draft) | Этот ADR закрывает blocker **B1**; ADR-043 остаётся Draft до B1–B6 + B5.5 verification (см. его §11/B5.4 §19) |
| **ADR-005** (Multi-organization isolation, Draft) | Наследует org-scope-доктрину: organization_id — обязательная граница; членство делает её применимой к users |
| **ADR-042** (Deal lifecycle) | Без изменений; deal ownership вне capability (deals.created_by — fallback-якорь, не членство) |
| **ADR-051/052** (Entity resolution, KnowledgeEdgeWriter) | Без изменений; членство не участвует в resolution |
| **Freeze v4** (I1–I15) | Расширяется freeze-документом org-membership-freeze.md (I16+, контекст #3 Organization Domain) |
| **ADR-050** (deferred, Knowledge Graph) | Без изменений |
