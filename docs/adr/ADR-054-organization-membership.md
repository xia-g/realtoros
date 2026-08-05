---
title: "Organization Membership — canonical user↔org membership в Organization Domain"
status: Draft
date: 2026-08-05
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

> **Статус: Draft.** Остаётся Draft до review (Gate G0-A) и до verified реализации (G0-B).
> Принятие — отдельным review-вердиктом после закрытия условий §10.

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

Head `048`. Миграция **053_organization_members** (public, аддитивная, I30; downgrade = drop;
verification SQL; rollout: после review ADR-054, до B5 G6). B5 зарезервировала 049–052 (automation);
при конфликте нумерации — symbolic order (membership раньше G6), файл перенумеровывается, порядок
линейной цепочки сохраняется. НЕ создавать миграции в этой ветке — контракт для OM.P1.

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
2. Review ADR-054 → GO → **OM.P0–P3** (contracts → migration 053 → repos → read ports) → **G0-B**.
3. **OM.P4–P5**: read API (B4), auth integration, мутирующий API.
4. **OM.P6**: B5 swap `assignment-strategy=membership` (флаг), recipient resolution.
5. **OM.P7**: observability, деградационные метрики, финальная верификация.
6. ADR-054 → **Accepted** после verified реализации + готовности B5 G6; ADR-043 остаётся Draft
   до закрытия B1–B6 + verified B5.5 (этот ADR закрывает B1, не весь список).

## 6. Deferred (явно)

invited/onboarding · reactivate · мульти-роль (`organization_member_roles`) · org-owned role config
таблица · metadata JSONB · глобальный user lifecycle sync · auth (JWT verify, org-claim, авторизация
операторов) · выделенный system-user seed · cross-org admin · least-loaded assignment (B5 v2).

## 7. Статус

**Draft** — предложен 2026-08-05. Ожидает review Gate G0-A. Принятие — после review-вердикта и
verified реализации OM.P0–P3 (G0-B). До принятия: контракты этого ADR — proposal-level, не frozen.

## 8. Связь с другими ADR

| ADR | Связь |
|-----|-------|
| **ADR-043** (Automation, Draft) | Этот ADR закрывает blocker **B1**; ADR-043 остаётся Draft до B1–B6 + B5.5 verification (см. его §11/B5.4 §19) |
| **ADR-005** (Multi-organization isolation, Draft) | Наследует org-scope-доктрину: organization_id — обязательная граница; членство делает её применимой к users |
| **ADR-042** (Deal lifecycle) | Без изменений; deal ownership вне capability (deals.created_by — fallback-якорь, не членство) |
| **ADR-051/052** (Entity resolution, KnowledgeEdgeWriter) | Без изменений; членство не участвует в resolution |
| **Freeze v4** (I1–I15) | Расширяется freeze-документом org-membership-freeze.md (I16+, контекст #3 Organization Domain) |
| **ADR-050** (deferred, Knowledge Graph) | Без изменений |
