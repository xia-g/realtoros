---
title: "Organization Membership — Proposal (Phase OM.1)"
status: Draft (review pending)
date: 2026-08-05
author: RealtorOS Architecture
context: Gate G0 для B5 — минимальная capability членства в Organization Domain. Код НЕ пишется до review (G0-A) и до реализации (OM.P0+).
based_on:
  - docs/architecture/org-membership-audit.md (Phase OM.0)
  - docs/architecture/architecture-freeze-v4.md
  - docs/adr/ADR-043-automation-bounded-context.md (Draft)
  - feature/b5-business-automation@c13880d §B1 (решение B, миграции 053+)
base_commit: ed62d30
---

# Organization Membership — Proposal (Phase OM.1)

> Реализация решения B5.4 «вариант B (canonical)»: **Organization Membership принадлежит
> Organization Domain**. Этот документ — минимальная capability для B5 Gate G0: членство,
> lifecycle, org-scoped роли, активация/деактивация, provenance, lookup, role-pool eligibility.

---

## 1. Capability intent

Одна sentence: **«Кто из пользователей является активным членом организации и с какой org-ролью»** —
канонический, org-изолированный источник для candidate selection (Automation), recipient resolution
(notifications) и будущих org-scoped запросов, с полным lifecycle-трекингом и аудитом.

## 2. Ownership decision (placement)

| Вариант | Оценка | Решение |
|---------|--------|:-------:|
| A: Aggregate внутри существующего **Organization BC** (freeze v4, контекст #3) | Organization Domain уже существует (canonical `compliance.organization_profiles`); membership — его естественное расширение; единственный владелец-сервис добавляет контексту недостающего sole writer (в матрице v4 у него «—») | ✅ **Выбрано** |
| B: Отдельный bounded context «Membership» | Новый контекст без собственных сущностей кроме одной таблицы — плодит контекст без обоснования; граница с Organization Domain была бы фиктивной | ❌ |
| C: Supporting capability с Organization ownership | По сути то же, что A (capability внутри домена) — терминологически эквивалентно; принято как уточнение A | ✅ (формулировка A) |

**Итог:** supporting capability **внутри Organization Domain** (context #3 freeze v4).
Новый bounded context **НЕ создаётся**. Владелец записи — **OrganizationMembershipService (sole writer)**.
Таблицы — в **`public` schema** (рядом с users/roles), **НЕ** в automation schema (требование B5.4 §053 и freeze I30).

## 3. Capability boundary

**Владеет:** членство (create/suspend/revoke/archive/role), lifecycle-состояния, org-scoped роли
(v1: один role_code на членство + code-level registry), активация/деактивация, provenance
(created_by/updated_by/source + события), lookup (org-scoped), role-pool eligibility.

**НЕ владеет:** global identity (users), credentials/password, auth/JWT, org lifecycle
(compliance.organization_profiles — OrganizationProfileService), deal ownership (deals.created_by),
workflow state, automation assignment (AssignmentService B5), notification delivery
(NotificationService B5), client semantics (clients — доменные стороны).

## 4. Ответы на architecture questions

| Вопрос | Ответ |
|--------|-------|
| Canonical membership aggregate? | Да — **`organization_members`** (public), единственный источник user↔org членства. |
| One user → multiple orgs? | **Да**, по построению: UNIQUE(organization_id, user_id) разрешает пользователю быть членом N org. |
| Identity: UUID/composite/both? | Таблица: `id UUID PK` (суррогат) + **композитный бизнес-ключ UNIQUE(organization_id, user_id)**. API/порты адресуют членство парой (org_id, user_id), НЕ по id напрямую. |
| UNIQUE(org,user)? | **Да**, обязательный constraint (I17). |
| Org immutable? | **Да** в рамках членства: `organization_id` не меняется после создания (I19). Сам org управляется OrganizationProfileService. |
| User immutable? | **Да** в рамках членства: `user_id` не меняется (I19). Global user lifecycle — вне capability. |
| Roles: на membership / отдельная таблица / role-pool? | v1: **один `role_code` на membership** (VARCHAR(50), NOT NULL). Отдельная `organization_member_roles` — **deferred (v2)**: B5 нужен один код для role-pool eligibility; мульти-роль = join'ы без потребителей. |
| Enum/reference/policy? | v1: **policy** — code-level registry `OrganizationRoleRegistry` (как AutomationPolicyService v1); DB CHECK по кодам НЕ ставится (заморозил бы коды в DDL); валидация на сервисной границе. |
| Multiple roles? | v1: **одна org-роль**. Несколько ролей — v2 (`organization_member_roles`, §7.2). |
| Что значит active? | Членство `active` = может быть кандидатом (assignment, role-pool) и получателем. `suspended` = временно исключён (кандидат НЕТ, членство сохранено). `revoked` = отозвано (необратимо, история сохранена). `archived` = финальное архивное состояние (история, без кандидатства). |
| invited/active/suspended/revoked/archived? | **invited — НЕ в v1** (onboarding-потока нет, B5 его не требует): создание члена = сразу `active` (или `suspended`, если запрещено политикой). `invited` deferred явно (§12). |
| History? | Append-only события `org.member.*` в event_outbox (Transactional Outbox, I10) + timestamps статусов на строке (joined_at/suspended_at/revoked_at/archived_at). Hard delete запрещён после активации (I20). |
| User disabled global? | Не влияет на строку членства: глобальный `users.status`/`deleted_at` — вне capability; членство-запросы НЕ фильтруют по users.deleted_at в v1 (глобальный user lifecycle — v2, см. Risks). |
| Org archived? | Членства архивированной организации недоступны для candidate-запросов (org status проверяется читателем членства; прямого FK-каскада нет — I19/«FK без стирания истории»). |
| Hard delete? | Запрещён после создания/активации (I20). Только status → `archived`. |
| Кто создаёт/меняет? | OrganizationMembershipService (sole writer, I18) через internal commands; actor = authenticated user (после auth) или system actor (политика §10); provenance обязателен. |
| Authorization до стабилизации auth? | Внутренние вызовы (Automation порты) — trusted services, org_id из контекста вызывающего агрегата; мутирующий API **не открывается** до auth (E8). Авторизация операторов — OM.P5 (после JWT verify + org-claim). |
| Какой org context trusted? | Только тот, что передан вызывающим контекстом (Automation: org из automation-агрегата, I17 B5) — порты НЕ выводят org из глобальных данных; cross-org lookup невозможен по построению (I23). |
| Как B5 потребляет безопасно? | Только через порт `OrganizationMembershipReader` (§9) — никаких прямых чтений таблиц из Automation (I27). Падение порта → deal-scoped fallback + audit + метрика (B5.4). |
| Что deferred до реального auth? | Мутирующий API, авторизация операторов (admin/suspend/revoke), org-claim в JWT, «кто может менять членство» — OM.P5. Read-контракты внутренние — можно раньше. |

## 5. Final persistence model

### 5.1 `public.organization_members` (v1, единственная таблица)

```sql
CREATE TABLE public.organization_members (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id UUID NOT NULL REFERENCES compliance.organization_profiles(organization_id) ON DELETE RESTRICT,
    user_id         UUID NOT NULL REFERENCES public.users(id) ON DELETE RESTRICT,
    role_code       VARCHAR(50) NOT NULL,                -- org role code (registry-validated, NOT DB CHECK)
    status          VARCHAR(20) NOT NULL DEFAULT 'active'
                    CHECK (status IN ('active','suspended','revoked','archived')),
    joined_at       TIMESTAMPTZ NOT NULL DEFAULT now(), -- момент вступления (create = active)
    suspended_at    TIMESTAMPTZ,                         -- последний suspend
    revoked_at      TIMESTAMPTZ,                         -- финальный revoke
    archived_at     TIMESTAMPTZ,                         -- финальный archive
    version         INTEGER NOT NULL DEFAULT 1,          -- optimistic concurrency (I22)
    created_by      UUID REFERENCES public.users(id) ON DELETE SET NULL,  -- provenance (NULL = system actor)
    updated_by      UUID REFERENCES public.users(id) ON DELETE SET NULL,
    source          VARCHAR(50) NOT NULL DEFAULT 'api',  -- api | import | system (provenance)
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_org_members_org_user UNIQUE (organization_id, user_id)   -- I17
);

CREATE INDEX ix_org_members_org_status   ON public.organization_members (organization_id, status);
CREATE INDEX ix_org_members_org_role     ON public.organization_members (organization_id, role_code, status); -- role-pool
CREATE INDEX ix_org_members_user         ON public.organization_members (user_id);
```

**Обоснование решений:**
- `ON DELETE RESTRICT` для org и user — **FK без стирания истории** (I30): org-архив не удаляет
  строки физически, users soft-deleted. Hard-delete org/user в будущем — отдельный ADR.
- `metadata JSONB` — **НЕ добавляется** (не justified для B5; deferred §12).
- `version` — обязателен: мутации идут с оптимистичной блокировкой (I22), клиент шлёт version.

### 5.2 `public.organization_member_roles` — оценка и отклонение (v1)

| Плюсы | Минусы (почему НЕ в v1) |
|-------|--------------------------|
| Мульти-роль, active_from/active_until, per-role revoke | 0 потребителей мульти-роли в B5; join на каждом чтении; lifecycle второй сущности (role_assigned/role_revoked) без спроса; единственный role_code на membership полностью покрывает role-pool eligibility |

**Решение:** таблица **deferred (v2)**, контракт событий `org.member.role_assigned/role_revoked`
зафиксирован заранее (§11), чтобы v2 был аддитивным.

## 6. Role semantics

| Понятие | Механизм | Scope | Ownership | v1 статус |
|---------|----------|-------|-----------|:---------:|
| Global role (`roles`) | таблица `roles` (is_system, name UNIQUE) | глобальный | seed / будущий Identity | **НЕ переиспользовать** для org-ролей (scope/ownership не совпадают) |
| **Org membership role** | `organization_members.role_code` + `OrganizationRoleRegistry` (code-level policy) | org | OrganizationMembershipService | ✅ v1 |
| Automation role pool | B5 `RolePoolResolver` — ссылается на org role codes | org (через членство) | Automation (потребитель) | ✅ v1 (после G0-B) |
| Deal responsibility | `deals.created_by`, `communications.assigned_to`, legacy `tasks` | deal | Deal Management | вне capability (B5 deal-scoped provider) |
| Authorization permission | отсутствует (нет permission-системы) | — | — | deferred до auth (OM.P5) |

**Правило:** роль глобальная ≠ роль членства ≠ role-pool. Из глобальной роли членство **не выводится**
(I25). Registry v1: `{"manager", "agent", "admin", "viewer", …}` — фиксируется кодом, расширяется PR,
DB не трогается.

## 7. Lifecycle state machine (v1)

```
        create (role_code)                suspend                  revoke
   ┌──────────────────────┐        ┌──────────────┐        ┌────────────┐
   │                      ▼        │              ▼        │            ▼
(нет)                    active ────┼──▶ suspended ─┼──▶ revoked ───▶ archived
   │  create (policy: suspended)    │   ▲          │   │                ▲
   │                                │   └──────────┘   │                │
   └────────────────────────────────┴── reactivate*    └── archive ─────┘
                                            (*v2: reactivate — deferred, см. ниже)
```

| Transition | Command | Preconditions | Authorization | Write owner | Timestamps | Event | Idempotency | Concurrency |
|------------|---------|---------------|--------------|-------------|-----------|-------|-------------|-------------|
| create (→ active) | `CreateMember(org_id, user_id, role_code, actor, source)` | org существует и активна; user существует; членства нет; role_code валиден в registry | внутренний trusted / (после auth) оператор | OrganizationMembershipService | joined_at=now, created_at/updated_at | `org.member.created` | UNIQUE(org,user) + Idempotency-Key `command:{org_id}:{request_id}` | INSERT (PK/UNIQUE) |
| suspend | `SuspendMember(org_id, user_id, version)` | status = active | ditto | OrganizationMembershipService | suspended_at=now | `org.member.suspended` | повторный suspend → идемпотентно (версия/статус-чек) | version check (I22) |
| revoke | `RevokeMember(org_id, user_id, version)` | status ∈ {active, suspended} | ditto | OrganizationMembershipService | revoked_at=now | `org.member.revoked` | повторный revoke → идемпотентно | version check |
| archive | `ArchiveMember(org_id, user_id, version)` | status = revoked (или любой после revoked) | ditto | OrganizationMembershipService | archived_at=now | `org.member.archived` | идемпотентно | version check |
| change role | `ChangeRole(org_id, user_id, new_role_code, version)` | status = active; new code валиден | ditto | OrganizationMembershipService | updated_at=now | `org.member.role_assigned` | идемпотентно (код уже присвоен) | version check |
| reactivate | deferred (v2) | — | — | — | — | `org.member.activated` (v2) | — | — |

**v1 статусы:** `active`, `suspended`, `revoked`, `archived`. **`invited` и `reactivate` — deferred**
(onboarding-потока нет; B5 role-pool нужен только active). Переход revoked→active невозможен —
revoke необратим (новое членство = новый create).

## 8. Services (responsibility matrix)

| Сервис | Owned writes | Forbidden writes | Transaction boundary | Emitted events | Dependencies | Idempotency |
|--------|--------------|------------------|----------------------|----------------|--------------|-------------|
| **OrganizationMembershipService** | `organization_members` (все мутации), `event_outbox` (org.member.*) | всё вне таблицы; НЕ пишет users/roles/deals/automation | одна tx: мутация + outbox INSERT (I10) | created/suspended/revoked/archived/role_assigned | OrganizationProfileReader (org активна), UserReader (user существует), Clock, OrganizationRoleRegistry | UNIQUE(org,user); Idempotency-Key; version-check |
| **MembershipQueryService** | — (read-only) | никаких записей | read tx (no commit) | — | table read via repo | — |
| **OrganizationRoleService** | — в v1 (registry code-level; отдельный сервис не нужен) | — | — | — | OrganizationRoleRegistry | — |
| **MembershipPolicyService** | — deferred (v2, авторизация операторов после auth) | — | — | — | auth context | — |

## 9. Integration ports (Protocols, stdlib-only, org-isolation by construction)

### 9.1 `OrganizationMembershipReader`
| Метод | Inputs | Outputs | Pagination | Consistency | Errors | Auth assumptions | Caching | Org-isolation |
|-------|--------|---------|-----------|-------------|--------|------------------|---------|---------------|
| `is_active_member` | org_id, user_id | bool | — | read-your-writes внутри tx; eventual между tx | MemberLookupError (org не найдена) | вызывающий trusted; org_id из контекста | no cache v1 | org_id обязателен; статус=active |
| `get_membership` | org_id, user_id | Membership \| None | — | ditto | MemberLookupError | ditto | no cache | пара (org,user) |
| `list_active_members` | org_id | list[MemberRef] | limit/offset (B4), sorted by joined_at,id | ditto | MemberLookupError | ditto | no cache | только org_id |
| `list_members_by_role` | org_id, role_code, statuses=[active] | list[MemberRef] | ditto | ditto | MemberLookupError, UnknownRoleError | ditto | no cache | только org_id + role |
| `validate_member` | org_id, user_id, role_codes | ValidationResult (is_member, is_active, role_ok, reasons) | — | ditto | MemberLookupError | ditto | no cache | только org_id |

### 9.2 `RolePoolResolver` (Automation-сторона, реализация поверх Reader)
| Метод | Inputs | Outputs | Notes |
|-------|--------|---------|-------|
| `resolve_candidates` | org_id, role_code | list[MemberRef] (active only) | пустой список → caller fallback (system) + audit + metric `automation_role_pool_empty` |
| `validate_role_eligibility` | org_id, user_id, role_code | bool | используется для explicit assignee |

**Контракт отказа:** любая ошибка Reader внутри assignment tx → **deal-scoped fallback + audit + метрика**
(`automation_assignment_fallback`) — НЕ fail-жестко (B5.4). Порты реализуются в OM.P3/P4; Automation
потребляет интерфейсы, **не таблицы** (I27).

## 10. Events

Envelope (I10/I4/I5): `EventAdapter.to_integration()` → `event_outbox` в той же tx;
metadata: `correlation_id` (обязателен), `causation_id` (если вызвано другим событием), `actor`, `source`;
payload: обязательный `organization_id` (I5).

| EventType (.v1) | Payload | v1 emitted? |
|-----------------|---------|:-----------:|
| `org.member.created` | membership_id, organization_id, user_id, role_code, status, joined_at, source | ✅ |
| `org.member.suspended` | membership_id, organization_id, user_id, suspended_at | ✅ |
| `org.member.revoked` | membership_id, organization_id, user_id, revoked_at | ✅ |
| `org.member.archived` | membership_id, organization_id, user_id, archived_at | ✅ |
| `org.member.role_assigned` | membership_id, organization_id, user_id, role_code, prev_role_code | ✅ (change role) |
| `org.member.activated` | membership_id, organization_id, user_id, activated_at | ❌ (v2, контракт зафиксирован) |
| `org.member.role_revoked` | membership_id, organization_id, user_id, role_code, revoked_at | ❌ (v2) |

**Replay/idempotency:** потребители идемпотентны по (event_id / business key) — паттерн
BaseConsumer+ConsumerStateRepository (B5). `event_version` = 1 для всех v1; новые поля — additive,
version bump только при breaking change (ADR-006 heritage).

## 11. Security / org isolation

| Правило | Тип | Механизм |
|---------|-----|----------|
| Каждый query org-scoped | domain correctness | org_id обязательный аргумент портов; нет global list |
| Нет lookup по membership id без org scope | domain correctness | API/порты адресуют пару (org_id, user_id) |
| Нет cross-org listing | domain correctness | фильтр по org_id в SQL + отсутствие global endpoints |
| Org immutable в членстве | domain correctness | I19 (нет UPDATE organization_id/user_id) |
| Caller org validated | application authorization | v1: org_id из trusted контекста (Automation); API — OM.P5 |
| Actor authorized | application authorization | **deferred** (auth stub, E8) — явно НЕ заявляется до auth |
| Revoked/suspended исключены из candidates | domain correctness | статус-фильтр в Reader (9.1) |
| Audit retained | domain correctness | provenance-колонки + события + отсутствие hard delete |
| Нет role inference из глобальных ролей | domain correctness | I25 |

**Честная граница:** v1 гарантирует **domain-correctness изоляцию** (org-scope по построению).
**Application authorization** (кто может мутировать членство) — НЕ заявляется до стабилизации auth
(OM.P5); мутирующий API за auth-gate, внутренние порты — trusted services. Полная API security —
будущий auth (JWT verify + org-claim), НЕ часть этой capability.

## 12. SYSTEM_USER_ID findings и политика

**Findings (evidence в audit §2):**
1. Определён в `config.py:77` (`5055acf6-e7f2-4b9a-82f7-f19eba6caff6`).
2. Строка **существует в production users** (user0@realtor.ru «Иван Иванов», role admin, active) —
   создана bulk-сидом 2026-06-11 13:06:54+03 **напрямую в БД**; ни миграция, ни seed-скрипт репозитория её не создают. UUID = первый из 6 demo-users — **системность фиктивна**.
3. FK-потребители: `notifications.user_id` (CASCADE), `deals.created_by`, `communications.*`,
   `tasks.*`, `deal_participants.created_by`.
4. Production-использование: 3 B5 consumer'а (hardcoded recipient), deal_application_service
   (fallback created_by), promote_to_deal.
5. **Seed-миграция для системного пользователя отсутствует.**

**Политика (явная system-actor, БЕЗ фейковых членств):**
- SYSTEM_USER_ID **не получает строку членства** — нет evidence, что он принадлежит какой-либо org;
  фейковый membership запрещён (требование задачи).
- System-actions (создание сделок из intake, уведомления) **bypass membership validation**,
  но фиксируются `actor=system`, `source=system` в provenance и событиях.
- `OrganizationMembershipReader.validate_member(org, user=SYSTEM_USER_ID)` → `False` (не член) —
  и это корректный контракт: system user не кандидат.
- B5 system-fallback (role-pool → system user) НЕ проходит через membership-валидацию; фиксируется
  audit-строкой + метрикой.
- Выделенный system-user seed (is_system флаг, отдельный UUID) — **deferred до auth-программы (OM.P5/v2)**, legacy UUID остаётся как есть до миграции.

## 13. Migration plan

| Позиция | Значение |
|---------|----------|
| Текущий head | `048_create_document_intake_table` (единственный, verified на проде 2026-08-05) |
| Зарезервировано B5 | **049–052** (schema `automation` + `notifications.organization_id`) — на B5-ветке, НЕ создано |
| Эта ветка | **054 applied**, schema `public` |
| **054** `organization_members` (**applied**, OM.P1) | Таблица §5.1 + 3 индекса + UNIQUE + CHECK. Dependencies: users, compliance.organization_profiles (существуют). Backward compat: ✅ аддитивная (старый код таблицу не читает; I30). Downgrade: `DROP TABLE organization_members` (обратимо до активации в проде). Verification SQL: `SELECT count(*) FROM pg_tables WHERE tablename='organization_members'` = 1; `\d` — UNIQUE(organization_id,user_id), CHECK status; duplicate-insert → error. Rollout dependency: **после ADR-054 accepted; до B5 G6** (membership раньше org-aware assignment). |
| **054+** | зарезервированы для `organization_member_roles` (v2) — **НЕ создавать** |
| Нумерация при конфликте | ✅ **Разрешено при merge (OM.P0)**: B5 049–052 влились первой → файл перенумерован 053 → **054** (линейный порядок сохранён: membership до G6, symbolic order). Никакой параллельной ветки миграций не создано. |

**Исполнено:** миграция создана в OM.P1 как `054_organization_members` (перенумерация 053→054
при merge B5 049–052) и **applied** (verification SQL PASS). DDL — контракт §5.1, frozen.

## 14. API proposal

| Метод | Route | Org scope | Request → Response | Preconditions | Idempotency | Concurrency | Errors |
|-------|-------|-----------|--------------------|---------------|-------------|-------------|--------|
| GET | `/api/v1/organizations/{organization_id}/members` | ✅ обязателен | B4 `{items,total,limit,offset}`; filters: status, role_code | org существует | — | — | 404 org / 422 validation |
| GET | `/api/v1/organizations/{organization_id}/members/{user_id}` | ✅ | MembershipResponse | членство существует | — | — | 404 |
| POST | `/api/v1/organizations/{organization_id}/members` | ✅ | CreateMemberRequest → MembershipResponse (201) | org активна; user существует; role_code валиден | `Idempotency-Key: command:{org_id}:{request_id}` | UNIQUE(org,user) | 409 duplicate / 422 |
| POST | `/api/v1/organizations/{organization_id}/members/{user_id}/suspend` | ✅ | MembershipResponse | status=active | идемпотентно | version | 409 transition / 404 |
| POST | `…/revoke` | ✅ | MembershipResponse | status ∈ {active,suspended} | идемпотентно | version | 409 / 404 |
| POST | `…/archive` | ✅ | MembershipResponse | status=revoked | идемпотентно | version | 409 / 404 |
| PUT | `…/role` | ✅ | ChangeRoleRequest → MembershipResponse | status=active; code валиден | идемпотентно | version | 409 / 404 |
| DELETE | — | — | **нет DELETE** — archive вместо hard delete (I20) | — | — | — | — |

**Решение по открытию:** контракт замораживается сейчас; **регистрация мутирующих routes — OM.P5
(после auth)**. Read-контракты (list/get) могут открываться раньше (org-scoped, B4) — временная
API-лимитация (нет авторизации) фиксируется явно, security НЕ заявляется (§11).

## 15. Gate G0 split (КЛЮЧЕВОЕ)

| Gate | Определение | Exact evidence (что закрывает) | Что может B5 |
|------|-------------|--------------------------------|--------------|
| **G0-A — architecture dependency resolved** | Архитектура + контракты закрыты | ADR-054 (Draft, review-вердикт) закоммичен; proposal + audit + freeze закоммичены; порт `OrganizationMembershipReader` (сигнатуры) + RolePoolResolver зафиксированы; миграция 053+ зарезервирована; G0-A в этом пакете = **этот коммит** | **P0/P1 B5**: contracts (`ports.py`, `contracts.py`), persistence foundation (049–052), policy registry — с зафиксированным портом; AssignmentCandidateProvider deal-scoped (вариант C) как v1 |
| **G0-B — runtime membership capability available** | Реализация + миграции + read adapter доступны | **CLOSED (OM.P3-коммит).** OM.P0–P2 (contracts+domain, migration 054 applied, repositories) + OM.P3 read ports (`OrganizationMembershipReader`/`RolePoolResolver` реализованы, org-scoped, stateless, verified) — evidence: verification SQL 054 PASS, порт-тесты зелёные (371 passed org+automation), app import smoke OK. **Вне G0-B (B5-owned):** swap `automation.assignment-strategy=membership`, recipient resolution по членству, активация scheduler/consumers, публичные read APIs (B4) | Full org-aware candidate selection: `automation.assignment-strategy=membership`, recipient resolution по членству; swap провайдера без изменения вызывающего кода |

**Рекомендуемая интерпретация (зафиксирована):** G0-A = архитектура+контракты закрыты
(этот пакет); G0-B = реализация+миграции+read adapter доступны (OM.P0–P3, отдельный
implementation-коммит после review). B5 S1 стартует после G0-A; org-aware selection — после G0-B.

## 16. Relationship to B5 (integration contract)

| Вопрос | Ответ |
|--------|-------|
| Что B5 может после G0-A | S1: contracts + persistence (049–052), policy registry, порты с зафиксированными сигнатурами |
| Что defer до G0-B | Переключение `assignment-strategy=membership`; role-pool по членству; recipient resolution по членству (S8) |
| AssignmentCandidateProvider до runtime membership | DealScopedAssignmentProvider (вариант C): `deals.created_by` NOT NULL + explicit assignee + role-pool→system (B5.4) |
| Валидация explicit assignee | `validate_member(org, user, role)` до назначения; не член/не active → fallback + audit + метрика |
| Должен ли `deals.created_by` быть active org member? | **Нет** (может быть system user / org-less сделки — 3/3 в проде). Политика: org-less deal → skip + audit (B5 O2); при наличии org и членства — created_by проверяется как fallback-якорь, НЕ как требование |
| Деградация role-pool без кандидатов | Пустой список → system fallback + audit + метрика `automation_role_pool_empty` (паттерн R2) |
| Какие B5 flags остаются disabled | `automation.assignment-strategy` = `deal_scoped` до G0-B; `automation.*` остаются off до соответствующих gate (B5.4 §15) |
| Влияние ADR-054 на ADR-043 blockers | **B1 закрывается** (источник membership появился); ADR-043 **остаётся Draft** до закрытия B1–B6 + verified B5.5 (§19 B5.4) — ADR-054 сам по себе не принимает ADR-043 |

## 17. Implementation phases (НЕ реализовывать сейчас)

| Phase | Содержание | Gate |
|-------|-----------|------|
| OM.P0 | Contracts + domain: frozen dataclasses (Membership, MemberRef, ValidationResult), state machine, registry, порты (Protocols) | review ADR-054 |
| OM.P1 | Persistence: миграция 053 (public.organization_members), ORM-модель, verification SQL на throwaway PG | G0-B (миграции) |
| OM.P2 | Repositories + OrganizationMembershipService (sole writer, tx, события, version) | G0-B |
| OM.P3 | Role semantics + query ports: MembershipQueryService, OrganizationMembershipReader/RolePoolResolver реализации | G0-B (read adapter) |
| OM.P4 | Internal APIs/adapters: read routes (B4), wiring, idempotency | — |
| OM.P5 | Auth integration: JWT verify + org-claim, авторизация операторов, мутирующий API | auth стабилен (E8) |
| OM.P6 | B5 integration: `assignment-strategy=membership` swap, recipient resolution, флаги | G0-B + B5 G6 |
| OM.P7 | Observability + rollout: метрики, audit, degradation-контракты, финальная верификация | — |

## 18. Risks / deferred

| Риск/Deferred | Митигация |
|---------------|-----------|
| Глобальный user lifecycle (users.status/deleted_at) не влияет на членство в v1 | Явный контракт: членство-запросы НЕ фильтруют по users.deleted_at; кандидат с deleted user исключается на B5-стороне (deal-scoped fallback); v2 — связка lifecycle |
| 0 org / 0 членств в проде → capability работает вхолостую | Не блокер: деградация deal-scoped сохраняется (B5.4); миграция данных не требуется |
| Нумерационные коллизии (I16+ обеих веток; 053 vs 049–052) | Зафиксировано в §0 и freeze §10; разрешается при merge |
| Auth stub (E8) | Мутирующий API за gate; domain-correctness изоляция ≠ API security (явно заявлено §11) |
| SYSTEM_USER_ID legacy | §12 политика; выделенный system-user seed deferred |
| Мульти-роль, invited, reactivate, org-owned role config, metadata, reactivation-history | Deferred §7/§12; контракты событий зафиксированы заранее (аддитивность) |

## 19. ADR-054 status recommendation

**Draft** (не принимать до review). Рекомендуемый цикл: review этого пакета → GO (G0-A) →
реализация OM.P0–P3 → verification (G0-B) → ADR-054 Accepted (на implementation-ветке, после
подтверждения B5 G6-готовности). Статус в freeze-индексе: ⚠️ Draft.
