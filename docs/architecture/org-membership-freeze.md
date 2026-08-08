---
title: "Organization Membership — Architecture Freeze"
status: Implemented — G0-B CLOSED (OM.P3); ADR-054 Accepted (2026-08-08, adr054-review.md parts 1–3)
date: 2026-08-05
author: RealtorOS Architecture
context: Organization Membership capability — Gate G0 (B5). Расширяет Architecture Freeze v4 (I1–I15); новые инварианты I16+ (продолжение конвенции).
based_on:
  - docs/architecture/architecture-freeze-v4.md (I1–I15, контекст #3 Organization Domain)
  - docs/adr/ADR-054-organization-membership.md (Draft)
  - docs/architecture/org-membership-proposal.md
  - docs/architecture/org-membership-audit.md
predecessors:
  - architecture-freeze-v2.md (I1–I12)
  - architecture-freeze-v3.md (I13–I15)
  - architecture-freeze-v4.md (baseline, консолидация I1–I15)
base_commit: ed62d30
---

# Organization Membership — Architecture Freeze

> Freeze v4 (I1–I15) остаётся в силе полностью. Этот документ **расширяет** его новыми
> инвариантами **I16+** для capability «Organization Membership» (Organization Domain, контекст #3).
> ⚠️ **Нумерационная коллизия:** B5-ветка (e6917df) параллельно ввела свои I16–I31 (automation).
> При слиянии обеих веток номера пересекаются — перед merge обязательна перенумерация одной из серий
> (предложение: org-membership → I32+, либо B5 → I32+; решение на merge-ревизии, НЕ молча).
> До merge каждый документ ссылается на свою серию.

---

## 1. Scope

Замораживается: агрегат членства (`organization_members`), lifecycle, org-роли (registry),
порты чтения, события `org.member.*`, org-изоляция, system-actor политика, миграционная политика 053+.
НЕ замораживается: auth/JWT, мутирующий API (до OM.P5), invited/мульти-роль/metadata (deferred).

## 2. Ownership

| Объект | Владелец записи | Запрещено |
|--------|-----------------|-----------|
| `public.organization_members` | **OrganizationMembershipService** (sole writer, I18) | Automation, Deal, Compliance, Knowledge, любой другой сервис (чтение — только через порты, I27) |
| `organization_members.role_code` | OrganizationMembershipService + OrganizationRoleRegistry (валидация) | прямое UPDATE извне; использование глобальных `roles` для org-ролей (I25) |
| `event_outbox` (org.member.*) | OrganizationMembershipService через EventAdapter (I10) | прямые вызовы брокера |
| `compliance.organization_profiles` | OrganizationProfileService (без изменений, freeze v4) | membership-сервис НЕ пишет в org-профиль |

## 3. Инварианты I16+

| # | Инвариант | Проверка (grep/SQL) |
|:-:|-----------|---------------------|
| **I16** | **`public.organization_members` — единственный canonical источник user↔org membership** | grep: нет иной таблицы с (organization_id, user_id) парой; нет второго писателя |
| **I17** | **UNIQUE(organization_id, user_id) — один membership на пару** | `\d organization_members` — constraint; duplicate-insert → error |
| **I18** | **OrganizationMembershipService — sole writer `organization_members`** | grep: INSERT/UPDATE/DELETE по таблице только в service-модуле |
| **I19** | **org и user immutable в членстве** | UPDATE organization_id/user_id запрещён (нет такого кода; SQL-триггер не требуется — service не имеет пути) |
| **I20** | **Нет hard delete после создания; финал = status 'archived'** | grep: `DELETE FROM organization_members` отсутствует; API без DELETE |
| **I21** | **Статусная машина: active/suspended/revoked/archived; переходы только через service** | grep: UPDATE status только в service; CHECK IN (...); нет прямых переходов (invited/reactivate — deferred) |
| **I22** | **Оптимистичная конкуренция: version на каждой мутации** | service: все мутации с `WHERE version=:v` + increment; API требует version |
| **I23** | **Org-изоляция: каждый query членства org-scoped; нет lookup по membership id без org** | порты/API принимают org_id обязательно; нет global list endpoints |
| **I24** | **revoked/suspended исключены из candidate-запросов** | Reader: статус-фильтр 'active' по умолчанию; тест: suspended не в candidates |
| **I25** | **Нет role inference: org-роль ≠ глобальная роль ≠ role-pool** | grep: `roles` не читается membership-сервисом; registry — единственный источник org role codes |
| **I26** | **События org.member.* — через Transactional Outbox (I10), payload с organization_id (I5), metadata с correlation_id (I4)** | emitter только EventAdapter.to_integration(); проверка payload/metadata |
| **I27** | **Automation потребляет членство только через порт `OrganizationMembershipReader`/`RolePoolResolver`** | grep в backend/services/automation/: нет прямых SQL по organization_members |
| **I28** | **System-actor политика: SYSTEM_USER_ID без фейкового членства; system-actions — `actor=system`, bypass с аудитом** | validate_member(system) → False; нет INSERT membership для 5055acf6 |
| **I29** | **Таблицы членства — в `public`, НЕ в automation schema** | `SELECT schemaname FROM pg_tables WHERE tablename='organization_members'` = public |
| **I30** | **Миграции членства аддитивные (054+), FK без стирания истории (ON DELETE RESTRICT org/user)** | миграция 054: RESTRICT, NOT NULL, UNIQUE, CHECK; downgrade = drop (до активации в проде) |

## 4. Lifecycle invariants (детализация I21)

- create → `active` (invited deferred); create с политикой → `suspended`.
- `suspended` ⇄ `active`: reactivate — **v2** (в v1 suspend → только revoke/archive).
- `revoked` — терминальный (необратим); `archived` — финальный архив.
- Timestamps: joined_at (create), suspended_at, revoked_at, archived_at — устанавливаются только
  соответствующим переходом; version инкрементируется на каждой мутации.
- Каждый переход: команда → preconditions (статус, версия, org активна, role_code валиден) →
  авторизация (v1: trusted internal; OM.P5: оператор) → write (service) → событие → audit (provenance).

## 5. Role invariants (детализация I25)

- v1: один `role_code` на членство; источник валидности — **OrganizationRoleRegistry** (code-level,
  PR-reviewed), НЕ DB CHECK, НЕ глобальные `roles`.
- Role-pool eligibility: `list_members_by_role(org_id, role_code, statuses=[active])` — единственный
  путь для Automation role-pool; пустой результат → system fallback + audit + метрика (B5 R2).
- `deals.created_by` / `communications.assigned_to` — deal responsibility, НЕ членство; inference запрещена.

## 6. Org-isolation invariants (детализация I23/I24)

| Правило | Тип | Проверка |
|---------|-----|----------|
| org_id обязателен во всех портах/API | domain correctness | сигнатуры Protocol; тесты без org_id → ошибка |
| Нет cross-org listing | domain correctness | нет endpoints/методов без org |
| Орг-статус: членства archived-org недоступны кандидатам | domain correctness | Reader проверяет org active |
| Caller org validated | application authorization | **deferred** до auth (OM.P5) — НЕ заявляется |
| Actor authorized | application authorization | **deferred** до auth — НЕ заявляется |
| Audit retained | domain correctness | provenance + события; нет hard delete |

## 7. Event invariants (детализация I26)

- v1 emitted: `org.member.created`, `org.member.suspended`, `org.member.revoked`,
  `org.member.archived`, `org.member.role_assigned`.
- v2 (контракт зафиксирован, НЕ emitted): `org.member.activated`, `org.member.role_revoked`.
- Envelope: event_id, event_type, event_version=1, occurred_at, organization_id, membership_id,
  user_id, causation_id, correlation_id, actor, source, state.
- Consumers идемпотентны (event_id/business key) — паттерн BaseConsumer (B5).

## 8. API constraints

- Read: `GET /api/v1/organizations/{organization_id}/members[/{user_id}]` — org-scoped, B4
  `{items,total,limit,offset}`; могут открываться до auth (временная лимитация фиксируется).
- Mutation: `POST members`, `POST members/{user_id}/suspend|revoke|archive`, `PUT members/{user_id}/role` —
  **НЕ регистрируются до OM.P5** (auth). Контракт frozen в proposal §14.
- Нет DELETE; ошибки: 404 (нет org/членства), 409 (переход/дубликат), 422 (validation);
  cross-org fetch → 404 (никогда 403, B4-конвенция).
- Idempotency-Key: `command:{org_id}:{request_id}` (B5-конвенция); concurrency: version.

## 9. Integration constraints

- `OrganizationMembershipReader` + `RolePoolResolver` — единственные пути чтения для Automation (I27).
- Ошибка порта → deal-scoped fallback + audit + метрика `automation_assignment_fallback` (НЕ fail-жёстко).
- No cache v1; read-your-writes внутри tx.
- Порты — Protocols, stdlib-only, org-scope by construction.

## 10. System-actor rules (детализация I28)

1. SYSTEM_USER_ID `5055acf6-…` — НЕ получает строку членства (нет evidence; запрет фейковых членств).
2. System-actions bypass membership validation; provenance `actor=system`, `source=system`.
3. `validate_member(org, 5055acf6-…)` → False (system user не кандидат) — корректный контракт.
4. B5 system-fallback — НЕ через membership-валидацию; audit + метрика.
5. Выделенный system-user seed (is_system, отдельный UUID) — deferred до auth-программы.

## 11. Auth limitation (явная)

`get_current_user` — stub (api/dependencies.py:35–50); JWT verify не подключён; org-claim нет.
Поэтому: **полная API security НЕ заявляется**; гарантируется только domain-correctness изоляция.
Мутирующий API — за auth-gate. Замена stub на реальный auth — OM.P5, отдельный ADR (если изменит
контракты).

## 12. Migration constraints

- **054 applied (OM.P1)**: `054_organization_members` → `public.organization_members` (DDL
  proposal §5.1) — аддитивная (I30/I31), downgrade = drop (допустим до активации в проде),
  verification SQL PASS на throwaway PG. Файл перенумерован **053 → 054**: B5 049–052 влились
  первыми, symbolic order сохранён (membership раньше G6, линейная цепочка без ветвления).
- FK: RESTRICT (org/user), без каскадов, без стирания истории (I30).

## 13. Accepted risks

| Риск | Принятие |
|------|----------|
| Глобальный user lifecycle не влияет на членство в v1 | Контракт §4; кандидат с deleted user исключается B5-стороной (deal-scoped fallback) |
| 0 org / 0 членств в проде — capability вхолостую | Деградация deal-scoped сохраняется (B5.4); миграция данных не нужна |
| Нумерационные коллизии (I16+/053) | §frontmatter + §12; решается при merge, НЕ молча |
| Auth stub | §11; домен-изоляция ≠ API security |
| SYSTEM_USER_ID legacy | §10 |

## 14. Deferred features (явно, без ADR не реализовывать)

invited/onboarding · reactivate · мульти-роль (`organization_member_roles`) · org-owned role config
таблица · metadata JSONB · глобальный user lifecycle sync · auth/JWT/org-claim · авторизация
операторов · мутирующий API (до OM.P5) · выделенный system-user seed · cross-org admin ·
least-loaded assignment (B5 v2).

## 15. Implementation gates

| Gate | Evidence |
|------|----------|
| **G0-A** (архитектура закрыта) | ADR-054 Draft + audit + proposal + этот freeze закоммичены → **этот коммит**; B5 S1 стартует |
| **G0-B** (runtime capability) | **CLOSED** (OM.P3-коммит) — OM.P0–P3: миграция 054 applied (verification SQL PASS), OrganizationMembershipService + Reader/RolePoolResolver реализованы (stateless), порт-тесты зелёные (org 164/164 + automation/consumers 1040 после T1 fix 2026-08-08); swap `assignment-strategy=membership` возможен (флаг остаётся `deal_scoped` — переключение B5-сторона, G6) |
| ADR-054 Accepted | ✅ **CLOSED 2026-08-08** — формальный review adr054-review.md (parts 1–3, commits e19a89e/b4e01dc): инварианты I16–I30 **15/15 PROVEN**; acceptance A1–A12 **12/12 PASS**; deviations D1–D8 все safe (ADR update не требуется); риски 0 blocking (auth/API — explicit deferral, классификация B); 0 архитектурного drift. G6-architecture CLOSED этим принятием; G6-runtime wiring — B5-side (OM.P6). ADR-043 остаётся Draft до B1–B6 + B5.5 |

### Implementation evidence (OM.P0–P3, G0-B)

| Что | Статус | Evidence |
|-----|--------|----------|
| Read adapter (`OrganizationMembershipReader`) | Реализован, stateless | `MembershipQueryService` (services/organization/service.py) — структурно удовлетворяет Protocol; org-scope by construction (I23); pagination limit=100/offset=0; статус-фильтр active по умолчанию (I24); no cache, read-your-writes |
| Role pool (`RolePoolResolver`) | Реализован, stateless | `RolePoolResolverService` (services/organization/role_pool.py) — делегирует MembershipQueryService, собственного состояния нет; `exclude_user_ids` kwonly; кандидаты — только `MemberRef{user_id, role_key, status}` (membership_id/org_id/profile/auth НЕ экспонируются) |
| Composition root | `build_membership_read_ports(session)` | infrastructure/organization/__init__.py — возвращает reader+role_pool, структурно и по identity удовлетворяющие B5-портам (re-export identity, I27) |
| SYSTEM_USER_ID policy (I28) | Реализована | `validate_role_eligibility(org, SYSTEM_USER_ID, …)` → False; system user никогда не кандидат (test_system_user_never_eligible); фейковое членство не создаётся |
| Auth stub (E8) | НЕ заявляется | `get_current_user` — stub; полная API security НЕ заявляется (§11); domain-correctness изоляция ≠ application authorization |
| Mutation APIs | **Disabled** | POST/PUT-мутации членства НЕ зарегистрированы (freeze §8; регистрация — OM.P5 после auth) |
| event_id replay fix | **Production correctness fix** (OM.P2) | Outbox row id PINNED к caller `event_id` (ранее `EventAdapter.to_integration` чеканил свой id → re-emit дублировал outbox row); re-emit того же события → `ON CONFLICT (id) DO UPDATE`, без дубликатов; зафиксировано test_event_replay_regression.py (9 тестов) |
| Тесты | 164 org + 1040 automation/consumers | org **164/164** (после T1 fix 2026-08-08), automation + consumers **1040 passed**, app import smoke OK; полный unit suite — см. adr054-review.md test totals |

**Deferred (B5-owned, НЕ входят в G0-B):** least-loaded assignment (B5 v2), активация
scheduler/consumers, публичные read APIs (B4), swap `automation.assignment-strategy=membership` —
всё остаётся за B5-воротами (B5.4 §15), G0-B их НЕ открывает.

**B5 dependency note:** реализация G0-B НЕ добавляет зависимости B5-кода на organization
persistence — Automation потребляет только порты (I27); organization domain НЕ импортирует automation
(проверено test_automation_ports_import_does_not_pull_infrastructure /
test_organization_domain_imports_do_not_pull_automation).

## 16. Что НЕ заморожено (изменения — через ADR)

- Расширение статусной машины (invited/reactivate) — ADR.
- Мульти-роль / member_roles — ADR (контракты событий уже зафиксированы).
- Изменение портов Reader (сигнатуры) — ADR (Automation-контракт).
- Перенос таблиц из public — ADR.
- Любое использование глобальных roles для org-ролей — ADR + запрещено I25.
