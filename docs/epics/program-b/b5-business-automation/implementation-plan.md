---
title: "B5.4 — Implementation Plan: Business Automation (Automation Bounded Context)"
status: Draft (implementation plan, docs-only)
date: 2026-08-05
author: RealtorOS Architecture
context: Program B — B5 Business Automation, Phase B5.4 (implementation plan, no code)
based_on:
  - docs/architecture/b5-automation-freeze.md (freeze v1, invariants I16–I31, base 2bf4d13)
  - docs/epics/program-b/b5-business-automation/b5-3-conditions.md (B5.3 verdict, blockers B1–B6, R1–R10)
  - docs/epics/program-b/b5-business-automation/proposal.md (B5.1), current-state-audit.md (B5.0), ownership-matrix.md, event-contracts.md
  - docs/adr/ADR-043-automation-bounded-context.md (Draft, revised B5.2/B5.3)
  - Architecture Freeze v4 (I1–I15), ADR-005 (org scope), ADR-030 (append-only), ADR-042, ADR-051/052
base_commit: e6917df (docs(b5): B5.3 architecture review + automation freeze)
---

# B5.4 — Implementation Plan: Business Automation

> **Historical record.** Any `alembic upgrade head` step below is historical context, not a supported install step — see `backend/migrations/README`.

> **Метод:** документация только. Код НЕ пишется, миграции НЕ создаются, schedule jobs НЕ фиксируются, `sla-overdue-checker` НЕ чинится, membership-таблицы НЕ проектируются под Automation, `compliance.organization_profiles` НЕ трогается, ADR-043 НЕ переводится в Accepted (запреты B5.4 соблюдены).
> **Результат:** этот документ — утверждаемый план B5.5 (delivery). Gate B5.4: план утверждён; ADR-043 остаётся **Draft** до закрытия B1–B6 + верификации B5.5 (решение R10).

---

## 0. Evidence (код-верифицированные факты на HEAD `e6917df`)

| # | Факт | Доказательство | Следствие |
|---|------|----------------|-----------|
| E1 | `users`/`roles`/`clients`/`deal_participants` НЕ имеют `organization_id`; `deal_participants` связывает deal→client | `models/{user,role,client,deal_participant}.py`, initial schema `2026_06_07_001_001` (users: role_id/status/…, UNIQUE phone/email/telegram_id) | **B1**: источника user↔org membership нет |
| E2 | `deals.organization_id` NULLABLE, FK → `compliance.organization_profiles.organization_id` ON DELETE SET NULL; backfill только из document_intake | `models/deal.py:35-40`; migration `044` | **B2**: join-org-scope недоказуем → I17 (снимок org) |
| E3 | `deal_slas.due_date` — **DATE**; breach `sla.due_date < date.today()`; `due_date = today + timedelta(days=sla_days)` | `models/deal_sla.py:17`; `sla_service.py:84,147` | **B3**: DATE-гранулярность → I19, SLA adapter (§10) |
| E4 | `schedule_job()` в production-коде ТОЛЬКО `api/routes/system_jobs.py:29`; `sla-overdue-checker` (main.py:270) и 6 AI-хендлеров зарегистрированы, НЕ запланированы | grep `schedule_job` | **R5** (production risk) → remediation в P6 |
| E5 | `notifications` НЕ имеет `organization_id`; 3 consumer'а пишут с hardcoded recipient `5055acf6-…` (SYSTEM_USER_ID в `config.py:77`); **seed-миграции для system user нет** → проверить существование UUID в `users` на проде (FK `notifications.user_id` → users.id CASCADE) | `models/notification.py`; 3 consumer-файла; `config.py:77`; grep migrations → 0 hits | **G2/G3**: recipient resolution (N5) + org-колонка (N2) |
| E6 | Миграционный head = `048_create_document_intake_table` (одиночный head) | `alembic heads` → 048 | следующая миграция — 049+ (§6) |
| E7 | Легаси `tasks` (CRM: client_id/tags/free-form status/deleted_at) + **живые routes `GET/POST /api/v1/tasks`** (`routes/tasks.py`, mounted `router.py:45`) | `models/task.py`, `api/router.py:45` | **I29 + B5.4-уточнение**: automation API НЕ может занять `/api/v1/tasks` → префикс `/api/v1/automation/*` (уточнение freeze §14) |
| E8 | `get_current_user` — **stub** (`api/dependencies.py:35`: возвращает ctx.user_id или "stub-user-id"); JWT login (`routes/auth.py`) кладёт в payload `sub/email/role_id` — **org-claim нет** | `api/dependencies.py`, `routes/auth.py` | API-фаза P9 требует стабилизации identity (actor_id из JWT sub) ДО открытия mutating endpoints |
| E9 | `deals.created_by` — **NOT NULL** (user FK); `communications` (deal_id, assigned_to→users) — deal-scoped user-сигналы | `models/deal.py:34`, `models/communication.py:18-24` | якорь deal-scoped resolution (вариант C, §1) |
| E10 | `compliance.organization_profiles` = профили орг (Organization Domain, B2), членов/сотрудников НЕТ; team/member-модели нет нигде | grep `class.*Member|membership|team` → 0; migration `043` | кандидат-владелец membership — Organization Domain (вариант B, §1) |
| E11 | `notifications` delivery-feedback контур уже есть: `GET /pending`, `POST /{id}/delivered`, `POST /{id}/read` | `api/routes/notifications.py:17-45` | N4 read-back готов; Automation пишет request-строки |
| E12 | `consumer_processed_events` dedup: check→process→mark НЕ атомарны (гонка); `ConsumerResult.retryable` есть, poison-маршрутизации нет | `infrastructure/consumer_base.py:62-132` | первый барьер ID6 остаётся; job_key — второй (I22) |

---

## 1. Решение B1 — куда принадлежит membership

### 1.1 Инспекция существующих контекстов (grep/models/миграции)

| Контекст/модель | Что есть | Что НЕТ | Вывод |
|-----------------|----------|---------|-------|
| `users` (public) | глобальные пользователи: role_id→roles, status active/deleted_at, telegram/email/phone | `organization_id` | глобальная identity, без орг |
| `roles` (public) | глобальные роли: name UNIQUE, permissions JSONB, is_system | `organization_id` | роли глобальные, не орг-локальные |
| `clients` (public) | клиенты сделок (buyer/seller), created_by→users | `organization_id` | контрагенты, не члены орг |
| `deal_participants` (public) | deal→client (роль на сделке) | deal→user | НЕ канал deal→user |
| `compliance.organization_profiles` | профили орг (ИНН/режим/статус) — Organization Domain (B2) | таблицы членов/сотрудников | орг-профили ≠ орг-каталог |
| `auth` (JWT) | login по email/password, payload `sub/email/role_id` | org-claim, membership-проверка | auth не знает об орг |
| `authorization` | `get_current_user` — stub | реальный principal | авторизация не стабилизирована (E8) |
| `communications` | deal_id + assigned_to→users | — | **deal-scoped user-сигнал** (якорь C) |
| `deals.created_by` | NOT NULL user FK | — | **deal-derived ответственный** (якорь C) |
| team/member/staff-модель | — | 0 файлов | не существует |

**Вывод:** Identity/Access контекста как формального bounded context **не существует**; membership-источника нет (F4/B1 подтверждён).

### 1.2 Варианты

| # | Вариант | Оценка | Вердикт |
|---|---------|--------|:-------:|
| **A** | Использовать существующий Identity/Access контекст | **НЕ существует** (см. 1.1). users/roles — бесхозный легаси public-schema; ни один контекст не владеет identity; org-связи нет нигде | ❌ отклонён |
| **B** | Новая минимальная **Organization Membership capability** (member lifecycle, орг-роль, active/inactive, lookup-контракты), владелец — Organization Domain | Каноническое решение: закрывает B1 навсегда, I26 выполним полностью; требует ADR-054, отдельной ветки, миграций и API/event-контрактов ДО полноценной org-изоляции назначений | ✅ **рекомендован (canonical)** |
| **C** | Ограниченный B5 v1: явный `assignee_user_id` (из policy-регистра), deal-derived ответственный (`deals.created_by`/communications), role-pool fallback → system user; БЕЗ least-loaded и org-directory | Разблокирует B5 v1 немедленно; НЕ закрывает B1 (org-изоляция назначений неполна); I26 исполняется частично | ⚠️ принят как **v1 execution mode** (fallback-провайдер) |

### 1.3 Рекомендация

**B — Organization Membership capability (Organization Domain extension), с C как v1-провайдером внутри B5.**

Обоснование:
1. **Automation НЕ владеет canonical membership** (требование задачи и I26): membership — identity/org-концерн, не automation-концерн. Владелец — Organization Domain (единственный контекст, уже владеющий `compliance.organization_profiles` и де-факто «орг-каталогом»).
2. **A невозможен** — контекста нет; создавать «новый Identity контекст» ради одной таблицы = 10-й контекст без необходимости (переоценка: расширение Organization Domain дешевле и семантически точнее).
3. **C обязателен как промежуточный режим**: B5 v1 не должен блокироваться на полный membership-ландшафт; deal-scoped resolution (якоря E9) даёт корректную v1-семантику «ответственный по сделке», а контрактный порт (`OrganizationMembershipReader`) позволяет заменить провайдера без изменения вызывающего кода (см. §2).
4. **Минимальная модель B** (проектируется в ADR-054, НЕ здесь, НЕ Automation):

```
public.organization_members
  id UUID PK default gen_random_uuid()
  organization_id UUID NOT NULL  -- ссылка на compliance.organization_profiles.organization_id (UUID, без hard FK — кросс-schema; или FK, решение в ADR-054)
  user_id UUID NOT NULL          -- FK → users.id ON DELETE CASCADE
  role_key VARCHAR(50) NOT NULL  -- 'manager'|'admin'|'agent' (v1: совпадает с roles.name конвенцией)
  status VARCHAR(20) NOT NULL DEFAULT 'active'   -- CHECK IN ('active','inactive')
  joined_at TIMESTAMPTZ NOT NULL DEFAULT now()
  left_at   TIMESTAMPTZ NULL
  created_by UUID NULL, created_at/updated_at TIMESTAMPTZ
  UNIQUE (organization_id, user_id)              -- один membership на пару
  CHECK (status IN ('active','inactive'))
```

### 1.4 Механика принятия B (ответы на вопросы задачи)

| Вопрос | Ответ |
|--------|-------|
| Отдельный ADR? | **ДА — ADR-054 «Organization Membership»** (новый, отдельный; НЕ amendment ADR-043 — Automation не владеет membership; ADR-043 остаётся про Automation) |
| Amendment freeze? | **НЕТ** — freeze I26 уже фиксирует membership как обязательную зависимость; план операционализирует её. ADR-054 при принятии добавляет запись в freeze-индекс (§7.1), статус контекста Organization Domain не меняется |
| Отдельная ветка? | **ДА — `feature/org-membership`** от master (после B5.4 merge), параллельно B5.5; merge ДО gate G5 (см. §18), чтобы G6 (consumers migrated) мог использовать membership-провайдера |
| Миграции до B5? | **ДА — 053+** (в ветке org-membership, НЕ в automation schema; таблицы в `public` рядом с users/roles). Нумерация: 053 `organization_members` (+indexes/constraints). Если ветка вливается после B5.5-миграций — номер сдвигается, но порядок «membership раньше G6» сохраняется |
| API/event контракты? | API: `GET /api/v1/organizations/{id}/members`, `POST /api/v1/organizations/{id}/members`, `PATCH /api/v1/organizations/{id}/members/{user_id}` (status/role), `DELETE` (left_at). Events (v1, через outbox): `org.member.added`, `org.member.removed`, `org.member.role_changed` — payload: organization_id, user_id, role_key, status |
| Кто пишет таблицу? | Organization Domain (OrganizationMembershipService — sole writer); Automation — только через `OrganizationMembershipReader` |

**Gate G0** (§18) фиксирует это решение: «B1 ownership resolved = B (canonical, Organization Domain, ADR-054) + C (v1 provider)».

---

## 2. Dependency interfaces (контракты, НЕ таблицы)

Пакет: `backend/services/automation/ports.py` (Protocols + frozen dataclasses, stdlib-only, 0 импортов инфраструктуры). Провайдеры: `backend/services/automation/assignment/providers/`.

| Интерфейс | Inputs | Outputs | Org-scope гарантия | Failure modes | Caching | Transaction assumptions | Запрещено |
|-----------|--------|---------|--------------------|---------------|---------|------------------------|-----------|
| **`OrganizationMembershipReader`** (Protocol) | `organization_id: UUID`; опц. `role_keys: set[str] \| None`, `status: str='active'`, `exclude_user_ids` | `list[MemberRef]` (user_id, role_key, status); `is_member(user_id, org_id) -> bool`; `count_active(org_id, role_key) -> int` | результаты ВСЕГДА отфильтрованы по переданному org_id; вызывающий передаёт org из снимка сделки (I17); кросс-орг запрос невозможен по построению | `MembershipUnavailableError` → вызывающий (AssignmentService) переходит на deal-scoped fallback + audit-лог + метрика `automation_assignment_fallback` | v1: **без кэша** (read-through; объёмы малы); кэш допустим только внутри провайдера, TTL ≤ 60 c, с инвалидацией по событию `org.member.*` | read-only, вызывается ВНУТРИ транзакции assignment (та же сессия) для консистентности; никаких собственных tx | прямой доступ к `users`/`roles`/`organization_members` из Automation-кода (кроме провайдера-реализации) |
| **`AssignmentCandidateProvider`** (Protocol) | `TaskAssignmentContext` (task_type, deal_id, organization_id, stage_key, priority, required_role, explicit_assignee_id, trigger_event) | `AssignmentDecision` (assignee_user_id \| None, source: MEMBERSHIP\|DEAL_SCOPED\|ROLE_POOL\|EXPLICIT\|SYSTEM, reassigned_from, reason) | кандидаты — только пользователи орг сделки (через reader, когда доступен); deal-scoped источник: `deals.created_by` (NOT NULL, E9) + participants' creator; explicit assignee — только если policy разрешает | отсутствие кандидатов → role-pool fallback → system user (config.SYSTEM_USER_ID) + audit; ошибка reader → deal-scoped → system user | нет | read-only; вызывается в tx создания/назначения задачи (S1/S2) | least-loaded, ML-приоритизация, round-robin по всем пользователям системы (v1 — вне scope) |
| **`RolePoolResolver`** (Protocol) | `organization_id`, `role_key`, `exclude_user_ids` | `list[user_id]` (порядок не гарантирован) | пул = члены орг с ролью (через reader); БЕЗ membership (v1) — глобальные users с `roles.name=role_key` + audit-warning `role_pool_unscoped` | пусто → system user fallback | нет | read-only | назначение «всей орг» без role_key; кросс-орг пулы |
| **`UserAvailabilityReader`** (Protocol) | `organization_id`, `role_key`, `from_ts`, `to_ts` | `dict[user_id, int]` (open tasks count) | — | — | — | — | **v1: НЕ создаётся** (least-loaded deferred, вариант C). Интерфейс зарезервирован в `ports.py` как комментарий-спецификация v2; в v1 НЕ реализуется |
| **`NotificationRecipientResolver`** | — | — | — | — | — | — | **отдельный интерфейс НЕ нужен**: resolution — обязанность AssignmentService (N3/R6), результат — `recipient_user_id` на reminder/notification-строке в момент создания (см. §14) |

**Правило контрактов:** AssignmentService (S2) и все сервисы Automation зависят ТОЛЬКО от Protocols (инверсия зависимостей). Тест-двойники — in-memory провайдеры. Провайдер `DealScopedAssignmentProvider` (C) — реализация по умолчанию v1; `OrganizationMembershipProvider` — подключается после ADR-054 (G6) без изменений вызывающего кода.

---

## 3. Implementation phases P0–P10

> Порядок skeleton'а сохранён; **одна безопасная перестановка**: execution-core (S6 `execute_job` + execution-таблица) перенесён из P7 в P3 — каждый consumer-action и tick-action с первой строки кода обязан проходить через идемпотентное исполнение (I22/ID4); в P7 остаются retry-backoff, DLQ-маршрутизация и recovery. Сопоставление с M0–M7 freeze §15 — в колонке «Freeze».

| Фаза | Цель | Ключевые коммиты | Gate | Freeze |
|------|------|------------------|:----:|:------:|
| **P0** | Prerequisites & contracts: фиксация B1 (§1, Gate G0), dependency interfaces (§2), event-контракты + compatibility-чек (§13), policy registry v1 (S7, code-level: trigger→action map, приоритеты, deadline anchors), feature flags (§15), план тестов | `docs(b5): B5.4 implementation plan` (этот документ); `docs(b5): B5.4 P0 — contracts + policy registry spec` (опционально) | **G0** | M0 |
| **P1** | Persistence foundation: schema `automation` + 6 таблиц + constraints/indexes (миграции 049–051), `notifications.organization_id` (052), регистрация моделей в `models/__init__.py` | `feat(b5): P1 — automation schema + 6 tables (049-051)`; `feat(b5): P1 — notifications.organization_id (052)` | **G1** | M1 |
| **P2** | Domain + repositories: frozen dataclasses/state machines (чистый domain, 0 импортов инфра), SQLAlchemy-репозитории (org-scoped queries), модели | `feat(b5): P2 — automation domain + repositories` | **G2** (частично) | M2 |
| **P3** | Execution core + Task/Assignment: S6 `execute_job` (job_key, UNIQUE(job_key,attempt), SUCCESS-check, claim-поля), S1 TaskOrchestrator (create/expire/complete/cancel), S2 AssignmentService + `DealScopedAssignmentProvider` (вариант C), policy-маппинг trigger→task | `feat(b5): P3 — AutomationExecutionService.execute_job`; `feat(b5): P3 — TaskOrchestrator + AssignmentService (deal-scoped)` | **G3** | M4 (ядро) |
| **P4** | Reminder/Escalation: S3 ReminderService (schedule/send/ack/cancel), S4 EscalationService (trigger/resolve/dismiss), notification-request writer (N1) | `feat(b5): P4 — ReminderService + EscalationService` | **G4** (частично) | M4 |
| **P5** | Scheduler runtime: S5 ScheduleService — tick (60 c), `pg_try_advisory_xact_lock`, restore расписаний из `automation_schedules` при старте, heartbeat `last_run_at`, durable claiming (§7), misfire-политика (§9) | `feat(b5): P5 — ScheduleService tick + advisory lock + restore + heartbeat` | **G4** | M5 (механика) |
| **P6** | SLA migration + R5 remediation: `SlaDeadline` adapter (§10), реальные триггеры `sla-overdue-checker` (backup breach scan, job_key `sla:breach:{sla_id}`), расписания в `automation_schedules`, AI-хендлеры остаются незапланированными (вне v1) | `feat(b5): P6 — sla-overdue-checker triggers + SlaDeadline adapter` | **G5** | M5 (R5) |
| **P7** | Retry/DLQ/recovery: backoff 1/5/15 мин (next_attempt_at), max 3 → `automation_dead_letters` (UNIQUE job_key), S8 AutomationRecoveryService (resolve RETRY/IGNORE, CAS), stale-claim recovery | `feat(b5): P7 — retry backoff + DLQ + AutomationRecoveryService` | **G7** | M4/M7 (retry/DLQ) |
| **P8** | Consumers integration: coexistence (M3: 3 consumer'а пишут notifications И создают automation-объекты) → полный rewire на `execute_job` + notification-request строки; замена hardcoded recipient (N5); проверка org в payload входящих событий (§13 compatibility) | `feat(b5): P8 — consumers rewire to execute_job + notification requests`; `feat(b5): P8 — recipient resolution replaces hardcoded user` | **G6** | M3/M4 |
| **P9** | APIs + observability: B4-контракт endpoints под `/api/v1/automation/*` (§12), org-scope (ADR-005), стабилизация identity (E8: actor_id из JWT sub), метрики/health (§17) | `feat(b5): P9 — automation API v1 + metrics + health` | **G6** | M6 |
| **P10** | Acceptance + ADR closure: e2e (trigger → task → reminder → escalation → DLQ), grep-аудиты I22/I24/I17, закрытие B1–B6 (§19), delivery verification → ADR-043 → Accepted | `test(b5): P10 — e2e automation delivery`; `docs(b5): B5.5 delivery verification — ADR-043 Accepted` | **G8** | M7 + B5.5 gate |

**Зависимости:** P3 ← P1+P2; P4 ← P3; P5 ← P2 (+P3 для tick-действий через execute_job); P6 ← P5 (реальные триггеры требуют живого scheduler); P7 ← P3 (execution) и усиливает P4/P6; P8 ← P3+P4+P7 (rewire на execute_job + retry/DLQ готовы); P9 ← P3–P8 (API не раньше стабилизации lifecycle) + E8; P10 ← всё. **P8 может начаться параллельно P7** (coexistence-срез M3), полный rewire — после P7.

---

## 4. Persistence model reconciliation (6 vs 7 таблиц)

**Решение: 6 физических таблиц (freeze §4, имена I-заморожены).** Расхождение со списком из задания (7 концептов) разрешено:

| Концепт задания | Физическое решение | Почему |
|-----------------|--------------------|--------|
| `automation_assignments` | **EMBEDDED** в `automation_tasks` (assigned_to, assigned_role, assigned_by, assigned_at, reassigned_from) | assignment — атрибут задачи, не независимый агрегат: S2 владеет ровно этими колонками; история назначений — события `task.assigned` (outbox, append-only, I4/I10); отдельная таблица добавила бы join на каждое чтение задачи + синхронизацию жизненных циклов без v1-потребителя. v2 (аналитика назначений) → новая таблица по ADR |
| `automation_execution_attempts` | = **`automation_job_executions`** (имя freeze §4.4/ID2, ADR-043 §5) | тот же концепт; переименование = churn freeze/ADR/grep-аудитов (I22/ID2) без выгоды. Алиас зафиксирован в этом документе |

### 4.1 Финальный inventory

| Таблица | Owner (WRITE) | Aggregate | Purpose | PK | organization_id | Parent | Lifecycle state | Idempotency / uniqueness | Concurrency | Timestamps | Retention | Критические индексы | Deletion / archival |
|---------|:------------:|-----------|---------|----|-----------------|--------|-----------------|--------------------------|-------------|------------|-----------|---------------------|---------------------|
| `automation_tasks` | S1 (status/create), S2 (assignment-поля) | AutomationTask | задачи из trigger-событий и ручных команд | `id UUID PK gen_random_uuid()` | **NOT NULL** (снимок deals.organization_id, I17) | deal_id → deals.id (nullable, SET NULL); assigned_to/by/completed_by → users.id (SET NULL); trigger_event_id UUID (без FK) | PENDING → IN_PROGRESS → COMPLETED/FAILED; PENDING → EXPIRED/CANCELLED (терминальные) | **job_key VARCHAR UNIQUE NOT NULL** (`task:{task_type}:{deal_id}:{stage}:{trigger_event_id}`) | CAS `UPDATE … WHERE status=:prev` (I23); assignment-CAS по assigned_to | created_at, updated_at, due_date, completed_at, cancelled_at, expired_at (TIMESTAMPTZ, I18) | без удаления (операционные); архив — политика S7 (v2) | `(organization_id, status)`; `(assigned_to, status)`; `(deal_id)`; partial `(due_date) WHERE status='PENDING'`; partial `(status) WHERE status='PENDING'` | нет DELETE (append-only); archival job (S7, v2) |
| `automation_reminders` | S3 | AutomationReminder | напоминания (SLA-warning, stage-entry) | `id UUID PK` | **NOT NULL** (I17) | deal_id (nullable); task_id → automation_tasks.id (nullable); recipient_user_id → users.id (nullable) | PENDING → SENT / CANCELLED (терминальные) | **job_key VARCHAR UNIQUE NOT NULL** (`reminder:{reminder_type}:{deal_id}:{stage_key}:{trigger_event_id}`) | CAS status (I23) | send_at, sent_at, cancelled_at, created_at/updated_at | 1 год (затем архив S7) | partial `(send_at) WHERE status='PENDING' AND sent_at IS NULL`; `(organization_id, status)` | нет DELETE; архив S7 |
| `automation_escalations` | S4 | AutomationEscalation | эскалационные цепочки (sla.breached/expiry) | `id UUID PK` | **NOT NULL** (I17) | deal_id (nullable); sla_id → deal_slas.id (nullable); escalated_to_user_id → users.id (nullable) | TRIGGERED → RESOLVED / DISMISSED (терминальные) | **job_key VARCHAR UNIQUE NOT NULL** (`escalation:{deal_id}:{stage_key}:{level}:{trigger_event_id}`) | CAS status | triggered_at, resolved_at, created_at/updated_at | 1 год | `(deal_id, status)`; `(organization_id, status)` | нет DELETE |
| `automation_job_executions` | S6 | AutomationExecutionAttempt | идемпотентные попытки исполнения (I22) | `id UUID PK` | NULL (org-scoped когда job org-scoped — из job_key; O6) | — (job_key — ссылка на агрегат, без FK) | RETRYING → SUCCESS / FAILED (терминальные); claim-состояние: unclaimed → claimed → finalized | **UNIQUE(job_key, attempt)** (ID2); SUCCESS-check перед действием (ID3) | claim: `UPDATE … SET claimed_by/claimed_at/claim_expires_at WHERE (claimed_by IS NULL OR claim_expires_at < now())` (§7) | started_at, completed_at, next_attempt_at (backoff), claimed_at, claim_expires_at, created_at | 90 дней (чистка S7) | `(job_key, attempt DESC)`; partial `(status) WHERE status='FAILED'`; partial `(next_attempt_at) WHERE status='RETRYING'` | DELETE-чистка по retention (S7), только для терминальных |
| `automation_dead_letters` | S8 | AutomationDeadLetter | DLQ: повторные сбои для ручного вмешательства (I27) | `id UUID PK` | NULL (org-scoped когда job org-scoped; O6) | job_key — ссылка на агрегат | PENDING_REVIEW → RESOLVED / IGNORED (терминальные) | **UNIQUE(job_key)** (ID7) — одна строка на job_key | CAS status (resolve) | last_attempt_at, resolved_at, created_at/updated_at | resolve/ignore + 30 дней | `(status)` partial `(status) WHERE status='PENDING_REVIEW'` | DELETE после retention; ручной resolve |
| `automation_schedules` | S5 | AutomationSchedule | расписания периодики (источник истины scheduler, I21) | `id UUID PK` | **без org** (системные, O6) | — | ACTIVE → PAUSED / INACTIVE (не терминальны — реактивация) | **schedule_key VARCHAR UNIQUE NOT NULL** | CAS is_active/next_run_at; tick-обновление last_run_at (heartbeat, S4) | next_run_at, last_run_at, created_at/updated_at | без удаления (конфигурация); PAUSED-строки сохраняются | partial `(next_run_at) WHERE is_active` | нет DELETE (конфиг); IGNORE-архив |
| `notifications` (аддитивно, вне schema automation) | существующие писатели + N1 request-writer | (не automation-агрегат) | среда доставки | id (существующий) | **аддитивная NULL** (N2, миграция 052) | user_id → users.id (существующий) | pending → delivered/read (существующий) | job_key в `automation_job_executions` (не в notifications) | — | существующие | существующая | `(organization_id)` (новый, 052) | существующая |

**Уточнение B5.4 к freeze §4.4 (аддитивно, ownership/lifecycle НЕ меняются):** колонки `next_attempt_at`, `claimed_by VARCHAR(64)`, `claimed_at`, `claim_expires_at` на `automation_job_executions` — реализация durable claiming (§7) и backoff (P7); документируется здесь и фиксируется в DDL 050.

---

## 5. State machines (implementation-level)

> Все переходы — CAS (`UPDATE … WHERE status = :prev`) в той же транзакции, что и side effect (I23/S5). Write owner — из freeze §3. События — через outbox в той же tx (I10).

### 5.1 `automation_tasks.status`

```
                    ┌────────────┐
   create (S1) ────►│  PENDING   │
                    └──┬───┬───┬─┘
        claim (S1/API)  │   │   │  expire (S5 tick) / cancel (S1/API)
                       ▼   │   ▼
                 ┌─────────┐│ ┌─────────┐
                 │IN_PROGRESS│ └►EXPIRED │ (терминальный)
                 └──┬────┬──┘  └─────────┘
       complete     │    │ fail (S6 execute_job max retries)
                    ▼    ▼
              ┌────────┐ ┌──────┐
              │COMPLETED│ │FAILED │ (терминальные)
              └────────┘ └──────┘
   PENDING ──► CANCELLED (системно: deal moved past stage; ручная отмена) (терминальный)
```

| Transition | Command | Preconditions | Write owner | Tx boundary | Event | Audit | Idempotency | Concurrency |
|------------|---------|---------------|:-----------:|-------------|-------|-------|-------------|-------------|
| None → PENDING | `create_task(task_type, deal_id, organization_id, …)` | trigger-событие/команда; deal org совпадает; org-less deal → **skip+audit** (O2) | S1 | create + `task.created` — одна tx | `task.created` | trigger_event_id/type, org, assignee | job_key UNIQUE (ID5); SUCCESS-check (ID3) | INSERT; UNIQUE job_key |
| PENDING → IN_PROGRESS | `claim(task_id, user_id)` | user — член орг сделки (O5); assignee = user или role-pool | S1 | claim + `task.assigned` (если assignee менялся) — одна tx | `task.assigned` | claimant, at | `task:claim:{task_id}:{user_id}` через S6 | CAS `WHERE status='PENDING'` → иначе 409 |
| PENDING → EXPIRED | tick `_expire_tasks()` | due_date < now (UTC) | S1 (через S5 tick) | expire + `task.expired` (+ возможная эскалация S4) — одна tx | `task.expired` | due_date | `task:expire:{task_id}` через S6 | CAS `WHERE status='PENDING'` |
| PENDING → CANCELLED | `cancel(task_id, reason)` | deal advanced / ручная отмена | S1 | cancel + `task.cancelled` — одна tx | `task.cancelled` | cancelled_by, reason | `task:cancel:{task_id}:{reason}` | CAS `WHERE status='PENDING'` |
| IN_PROGRESS → COMPLETED | `complete(task_id, user_id, notes)` | assignee (или admin); workflow-эффект — ВНЕ Automation (W3: advance только через `POST /deals/{id}/advance`) | S1 | complete + `task.completed` — одна tx | `task.completed` | completed_by/at, notes | `task:complete:{task_id}:{user_id}` | CAS `WHERE status='IN_PROGRESS'` (PENDING c override — freeze §13) |
| IN_PROGRESS → FAILED | `execute_job` исчерпал retries | max 3 attempts | S6 (прокидывает `task.failed` от S1) | execution-запись + task-статус + `task.failed` — одна tx | `task.failed` | error_type/message, attempts | job_key (ID2/ID3) | CAS status |

### 5.2 Assignment (embedded state, колонки `automation_tasks`)

| State | Command | Preconditions | Owner | Tx | Event | Idempotency | Concurrency |
|-------|---------|---------------|:-----:|----|-------|-------------|-------------|
| unassigned | `assign(task_id, decision)` при create | кандидат из `AssignmentCandidateProvider` (§2) | S2 | assign + `task.assigned` — одна tx | `task.assigned` | `task:assign:{task_id}:{assignee_id}` | CAS `WHERE assigned_to IS NULL` |
| assigned → reassigned | `reassign(task_id, new_assignee, actor)` | PENDING/IN_PROGRESS; новый assignee — член орг (O5) | S2 | reassign + `task.assigned(reassigned_from)` — одна tx | `task.assigned` | `task:assign:{task_id}:{assignee_id}` | CAS `WHERE assigned_to=:prev` |
| assigned → (terminal task) | complete/expire/cancel | см. 5.1 | S1 | — | — | — | — |

### 5.3 `automation_reminders.status`

```
PENDING ──send (S3, tick или sla.warning)──► SENT (терминальный)
  │
  └──cancel (S3: deal advanced / stale > grace 24 ч)──► CANCELLED (терминальный)
```

| Transition | Command | Preconditions | Owner | Tx | Event | Idempotency | Concurrency |
|------------|---------|---------------|:-----:|----|-------|-------------|-------------|
| None → PENDING | `schedule_reminder(...)` (send_at = SlaDeadline.next_day_start_utc − offset) | trigger (sla.warning / stage-entry) | S3 | reminder + (позже) notification request — одна tx | — (создание) | job_key UNIQUE (ID5) | INSERT |
| PENDING → SENT | `send_reminder(reminder_id)` | send_at ≤ now (UTC); grace ≤ 24 ч (M8); deal не продвинут | S3 | send + notification-request + `reminder.sent` — одна tx | `reminder.sent` | `reminder:send:{reminder_id}` через S6 | CAS `WHERE status='PENDING' AND sent_at IS NULL` |
| PENDING → CANCELLED | `cancel_reminder(reminder_id)` | deal advanced / stale > grace | S3 | cancel + лог — одна tx | — (лог; `reminder.acknowledged` при suppress) | `reminder:cancel:{reminder_id}` | CAS `WHERE status='PENDING'` |

### 5.4 `automation_escalations.status`

```
TRIGGERED ──resolve (S4/API)──► RESOLVED (терминальный)
  │
  └──dismiss (S4/API, override)──► DISMISSED (терминальный)
```

| Transition | Command | Preconditions | Owner | Tx | Event | Idempotency | Concurrency |
|------------|---------|---------------|:-----:|----|-------|-------------|-------------|
| None → TRIGGERED | `trigger_escalation(deal_id, level, …)` | sla.breached / task expiry; org из снимка | S4 | escalation + ESCALATION task + notification request + `escalation.triggered` — одна tx | `escalation.triggered` | job_key UNIQUE (ID5) | INSERT |
| TRIGGERED → RESOLVED | `resolve_escalation(id, resolution_type, by, notes)` | admin/manager; org match | S4 | resolve + `escalation.resolved` — одна tx | `escalation.resolved` | `escalation:resolve:{escalation_id}` | CAS `WHERE status='TRIGGERED'` |
| TRIGGERED → DISMISSED | `dismiss(id, by, notes)` | admin | S4 | dismiss + `escalation.resolved(resolution_type=DISMISSED)` — одна tx | `escalation.resolved` | `escalation:resolve:{escalation_id}` | CAS |

### 5.5 `automation_schedules`

| State | Command | Preconditions | Owner | Tx | Event | Idempotency | Concurrency |
|-------|---------|---------------|:-----:|----|-------|-------------|-------------|
| (config) ACTIVE | insert/update (restore при старте, S3/I21) | schedule_key UNIQUE | S5 | restore + `schedule_job` (после tx) | — | schedule_key | INSERT ... ON CONFLICT DO NOTHING / upsert |
| ACTIVE → PAUSED/INACTIVE | `pause/inactivate(schedule_key)` | ручная операция | S5 | update is_active + next_run_at — одна tx | — | — | CAS `WHERE is_active=:prev` |
| tick | `next_run_at` пересчёт (M8 coalesce) | tick победил advisory lock (S1) | S5 | пересчёт в tx tick | — | tick scan-based | xact advisory lock (S1) |
| heartbeat | `last_run_at = now()` каждый tick | — | S5 | в tx tick | — | — | — |

### 5.6 `automation_job_executions`

| Transition | Command | Preconditions | Owner | Tx | Event | Idempotency | Concurrency |
|------------|---------|---------------|:-----:|----|-------|-------------|-------------|
| None → RETRYING (attempt N) | `execute_job(job_key, job_type, action)` | SUCCESS-check: нет SUCCESS-записи по job_key (ID3) | S6 | execution + action + finalize — **одна tx** | — | UNIQUE(job_key, attempt) (ID2) | INSERT (конфликт → уже выполняется/выполнено → skip) |
| RETRYING → SUCCESS | finalize после action ok | action завершён | S6 | в той же tx | — (агрегатные события эмитят сервисы) | UNIQUE(job_key, attempt) | row lock (claim) |
| RETRYING → FAILED | finalize после action error; attempt < 3 → next_attempt_at = now + backoff(1/5/15 мин) | error | S6 | в той же tx | `task.failed` (если job — task action) | UNIQUE(job_key, attempt) | row lock |
| FAILED (attempt 3) → DLQ | `move_to_dead_letter` | max attempts | S6→S8 | execution FAILED + DLQ insert — одна tx | — | UNIQUE(job_key) (ID7) | INSERT ... ON CONFLICT DO NOTHING |
| claim (RETRYING) | claim-обновление (§7) | eligible: next_attempt_at ≤ now AND (unclaimed OR claim_expires_at < now) | любой worker (S6) | в tx исполнения | — | — | `SELECT … FOR UPDATE SKIP LOCKED` + atomic UPDATE |

---

## 6. Migration map (после 048)

> Нумерация 049+. Все миграции **аддитивные** (I31); rollback = downgrade; старый код совместим (новые таблицы не читаются). Паттерн: `op.execute(sa.text("CREATE SCHEMA IF NOT EXISTS automation"))` перед DDL (как 043). Existence-guards — по образцу 044/048 (remediation-опыт). **Membership-таблицы НЕ в automation schema** (см. 053).

| Rev | Schema/объекты | Зависимости | Constraints | Indexes | Backward compat | Rollback | Verification SQL | Rollout dependency |
|-----|----------------|-------------|-------------|---------|-----------------|----------|------------------|--------------------|
| **049** `automation_schema_core_tables` | schema `automation`; `automation_tasks`, `automation_reminders`, `automation_escalations` | users, deals (существуют); schema automation — новая | PK UUID; `organization_id NOT NULL` (I17); job_key VARCHAR(512) UNIQUE NOT NULL; CHECK status/task_type/priority/reminder_type/escalation_status (VARCHAR+CHECK, D5 закрыт); FK assigned_to/by/completed_by → users.id SET NULL; deal_id → deals.id SET NULL; task_id → automation_tasks.id SET NULL; sla_id → deal_slas.id SET NULL; trigger_event_id — UUID без FK | tasks: `(organization_id,status)`, `(assigned_to,status)`, `(deal_id)`, partial `(due_date) WHERE status='PENDING'`, partial `(status) WHERE status='PENDING'`; reminders: partial `(send_at) WHERE status='PENDING' AND sent_at IS NULL`, `(organization_id,status)`; escalations: `(deal_id,status)`, `(organization_id,status)` | ✅ старый код не читает schema automation | drop 3 таблиц + schema (schema оставить? — drop таблиц, schema `automation` оставить как 043-паттерн) | `SELECT count(*) FROM pg_tables WHERE schemaname='automation'` = 3; `\d automation.automation_tasks` — org NOT NULL, job_key UNIQUE | P1; G1 |
| **050** `automation_execution_schedules` | `automation_job_executions` (с claim-полями: claimed_by/claimed_at/claim_expires_at/next_attempt_at — уточнение §4), `automation_schedules` | 049 | **UNIQUE(job_key, attempt)** (ID2); schedule_key VARCHAR(128) UNIQUE NOT NULL; CHECK schedule_type IN ('CRON','INTERVAL','ONCE'); CHECK execution_status IN ('RETRYING','SUCCESS','FAILED') | executions: `(job_key, attempt DESC)`, partial `(status) WHERE status='FAILED'`, partial `(next_attempt_at) WHERE status='RETRYING'`; schedules: partial `(next_run_at) WHERE is_active` | ✅ | drop 2 таблицы | `SELECT count(*) FROM automation.automation_job_executions` = 0; `\d` UNIQUE(job_key,attempt) | P1; G1 |
| **051** `automation_dead_letters` | `automation_dead_letters` | 050 | **UNIQUE(job_key)** (ID7); CHECK dlq_status IN ('PENDING_REVIEW','RESOLVED','IGNORED'); FK resolved_by → users.id SET NULL | partial `(status) WHERE status='PENDING_REVIEW'` | ✅ | drop таблицы | `SELECT count(*) FROM automation.automation_dead_letters` = 0 | P1; G1 |
| **052** `notifications_organization_id` | `notifications.organization_id UUID NULL` (аддитивная, N2) + индекс | 051 | FK → compliance.organization_profiles.organization_id ON DELETE SET NULL (nullable; старые rows остаются NULL — backfill опционален, из payload JSONB) | `(organization_id)` | ✅ старые писатели не трогаем | drop column | `SELECT count(*) FROM notifications WHERE organization_id IS NULL` — старые rows допустимы | P1 (после 051); G1 |
| **053** (опциональный, **B1 prereq**, ветка `feature/org-membership`, НЕ automation) | `organization_members` (public) + индексы/constraints | users, compliance.organization_profiles | **UNIQUE(organization_id, user_id)**; CHECK status IN ('active','inactive'); FK user_id → users.id ON DELETE CASCADE | `(organization_id, status, role_key)`; `(user_id)` | ✅ | drop таблицы | `SELECT count(*) FROM organization_members` = 0; UNIQUE проверка дублей | ADR-054 accepted → merge ДО G6 (см. §18) |

**Деплой-порядок (жёсткий, S6/I31):** `alembic upgrade head` → рестарт процесса. Отсутствие schema `automation` при старте нового кода = fail-fast + лог.

---

## 7. Durable claiming algorithm

> Три раздельных слоя (I20/S2): **(1) leader** = per-tick `pg_try_advisory_xact_lock('automation.tick')`; **(2) claiming** = этот протокол (CAS/row-lock на work item); **(3) idempotency** = job_key (I22). Claiming без idempotency дубли не предотвращает; lock без claiming тоже.

### 7.1 Work items и где claiming применяется

| Work item | Claim механизм | Почему |
|-----------|----------------|--------|
| Агрегатные действия tick (reminder send, task expire, escalation) | **CAS-переход статуса в той же tx, что и side effect** (I23/S5): `UPDATE … SET status='SENT' WHERE id=:id AND status='PENDING'` → rowcount=1 = claim успешен | агрегат обрабатывается ровно один раз; повтор невозможен после commit |
| Retry-исполнение (`automation_job_executions` RETRYING) | **row-claim протокол** (§7.2) | попытка исполнения может пересекаться между воркерами/тиками; нужен lease + recovery |

### 7.2 Row-claim протокол (для execution attempts)

```
1. ELIGIBLE-запрос (batch):
   SELECT id, job_key, attempt, action_ref
     FROM automation.automation_job_executions
    WHERE status = 'RETRYING'
      AND next_attempt_at <= now()            -- backoff истёк
      AND (claimed_by IS NULL OR claim_expires_at < now())  -- не в lease
    ORDER BY next_attempt_at ASC, id ASC      -- FIFO + детерминированный tie-break
    LIMIT :batch_size                          -- 50 (P7), конфиг S7
      FOR UPDATE SKIP LOCKED                   -- пропускает строки, захваченные другими воркерами

2. ATOMIC CLAIM (защита от гонки между SELECT и UPDATE):
   UPDATE automation.automation_job_executions
      SET claimed_by = :worker_id,             -- 'worker:<host>:<pid>' (uuid4 для rolling-deploy уникальности)
          claimed_at = now(),
          claim_expires_at = now() + :lease    -- lease = 120 c (конфиг S7)
    WHERE id = :id
      AND (claimed_by IS NULL OR claim_expires_at < now())
   -- rowcount == 1 → claim успешен; rowcount == 0 → другой воркер забрал → пропустить

3. EXECUTE + FINALIZE (ОДНА транзакция с claim):
   BEGIN;
     -- (claim-обновление выше уже внутри этой tx)
     action()                                   -- side effect (внутри schema automation / notifications)
     UPDATE ... SET status='SUCCESS', completed_at=now(), claimed_by=NULL WHERE id=:id AND status='RETRYING';
     -- (события агрегатов — в той же tx, I10)
   COMMIT;
```

**Ключевое решение:** claim + execute + finalize — **одна транзакция**. Это устраняет класс «выполнил, но ack потерян» (окна lost-ack нет): commit означает и действие, и финализацию. Lease-поля — страховочная сетка для патологических случаев и observability, а НЕ основной механизм.

### 7.3 Свойства

| Аспект | Поведение |
|--------|-----------|
| Batch size | 50/тик (retry); 200 (reminders); 200 (expire); 500 (SLA scan); конфиг S7 |
| Ordering | `next_attempt_at ASC, id ASC` (FIFO, детерминированный) |
| Lease expiry | `claim_expires_at < now()` → строка снова eligible (шаг 1); stale claim → пере-claim |
| Abandoned claim recovery | воркер умер (crash/kill) → tx rollback → lock и claim откатываются (S8: crash mid-tick); если воркер «завис» (не commit, не rollback) → lease истекает → другой воркер пере-claim'ит (at-least-once; idempotency key защищает side effect) |
| Duplicate protection | UNIQUE(job_key, attempt) (ID2) + SUCCESS-check (ID3): второй воркер видит SUCCESS → skip; INSERT конфликт → skip |
| Final ack | = commit транзакции (финализация в той же tx); отдельного ack-канала нет |
| Success-after-timeout | side effect выполнен, но commit задержан (таймаут сети) → повторная доставка → SUCCESS-check отсекает повтор (ID3) |
| Crash (mid-tx) | rollback → строка RETRYING, claim откат → следующий tick/воркер повторяет |
| Crash (после commit) | статус терминален → повтор невозможен |
| DB disconnect | tick падает → heartbeat не обновляется → alert (S9); следующий tick восстанавливает |
| Reconnect | новый tick: advisory lock заново; claim-поля переживают reconnect (в БД) |
| Rolling deploy | старый+новый процесс: оба тикают, xact advisory lock сериализует лидера; retry-claim'ы сериализует SKIP LOCKED; воркер-id уникален (uuid4) |
| Retries | job_key тот же, attempt+1, next_attempt_at = now + backoff (1/5/15 мин) |
| Idempotency keys | job_key первичен; claim — вторичен (никогда не заменяет idempotency) |

**Взаимодействие с APScheduler leadership:** лидер tick'а (победитель advisory xact lock) — единственный, кто сканирует **агрегатные** work items (reminders/tasks/escale); retry-исполнение может выполняться любым воркером (в v1 — тем же процессом в рамках tick, мульти-воркер безопасен по построению протокола).

---

## 8. Idempotency-key matrix

| Entry path | Key format (пример) | Где persisted | Unique constraint | Примечания |
|------------|---------------------|---------------|-------------------|------------|
| Входящее событие (consumer, 1-й барьер) | `event:{event_id}:{handler_version}` → `{consumer_name}:{event_id}` | `consumer_processed_events` (существующий) | UNIQUE(consumer_name, event_id) | первый барьер (ID6); НЕ атомарен (E12) → 2-й барьер обязателен |
| Входящее событие → create task | `task:{task_type}:{deal_id}:{stage}:{trigger_event_id}` (ID1) | `automation_tasks.job_key` | UNIQUE | повторный create невозможен (ID5) |
| Входящее событие → reminder | `reminder:{reminder_type}:{deal_id}:{stage_key}:{trigger_event_id}` (ID1) | `automation_reminders.job_key` | UNIQUE | — |
| Входящее событие → escalation | `escalation:{deal_id}:{stage_key}:{level}:{trigger_event_id}` (ID1) | `automation_escalations.job_key` | UNIQUE | — |
| SLA backup scan (breach) | `sla:breach:{sla_id}` (freeze ID1; вариант `sla:{deal_id}:{sla_type}:{deadline}` рассмотрен — **отклонён**: sla_id стабильнее при смене deadline) | `automation_job_executions.job_key` | UNIQUE(job_key, attempt) | scan-all-due; coalesce (один breach на sla) |
| SLA warning replay | `sla:warning:{sla_id}:{window}` — **v1: НЕ воспроизводится** (документировано, M8) | — | — | warning-окно, пропущенное в downtime, не навёрстывается |
| Schedule occurrence (ONCE/notification jobs) | `schedule:{schedule_id}:{scheduled_for}` | `automation_job_executions.job_key` | UNIQUE(job_key, attempt) | tick-сканы агрегатов — CAS в tx, per-occurrence key не нужен |
| Manual command (API mutation) | `command:{org_id}:{request_id}` (request_id из `Idempotency-Key` header) | `automation_job_executions.job_key` (job_type='COMMAND') | UNIQUE(job_key, attempt) | 409/повторный ответ при повторе |
| Notification request | `reminder:send:{reminder_id}` (ID1); notify: `notify:{task_id}:{trigger_event_id}` | `automation_job_executions.job_key` | UNIQUE(job_key, attempt) | retry → повторная доставка допустима (dedup канала — вне B5, N4) |
| Retry | тот же job_key, `attempt+1` | `automation_job_executions` | UNIQUE(job_key, attempt) | backoff 1/5/15 мин; max 3 |
| DLQ replay (resolve RETRY) | тот же job_key, `attempt+1` (нумерация продолжается) | `automation_job_executions` + `automation_dead_letters.job_key` | UNIQUE(job_key, attempt) + UNIQUE(job_key) (ID7) | ручное вмешательство (R4), не авто-loop |

**Цепочка защиты (ID6):** at-least-once → dedup (1) → SUCCESS-check (ID3) → UNIQUE(job_key, attempt) (ID2) → UNIQUE job_key на агрегатах (ID5). Тройная защита.

---

## 9. Misfire policy (M8 → implementation rules)

> Scan-based tick (S12): корректность НЕ зависит от `misfire_grace_time` (остаётся 300 для SystemJob-совместимости).

| Тип | Поведение при misfire | Max catch-up window | Batch limit | Правила |
|-----|-----------------------|---------------------|-------------|---------|
| SLA overdue scan (backup breach) | **recompute** — scan all due; job_key `sla:breach:{sla_id}`; coalesce (одна эмиссия на sla) | без окна (scan-based, T6: пересчёт из `deal_slas.due_date`, не из next_run_at) | 500/tick | breach при рестарте эмитится; warning-окно, пропущенное в downtime, НЕ воспроизводится (документировано) |
| One-time reminders (sla.warning) | **execute once** (late execute): PENDING & send_at ≤ now → SENT; устарел > grace (24 ч) ИЛИ deal продвинут → **CANCELLED** (skip; позднее напоминание = шум) | 24 ч (конфиг S7) | 200/tick | CAS `WHERE status='PENDING' AND sent_at IS NULL` |
| Recurring reminders (stage-entry/интервальные) | **coalesce** — 1 catch-up run при restore; пропущенные интервалы НЕ backfill'ятся | 1 run | 200/tick | S11: next_run_at пересчёт из определения расписания |
| Checkpoint reminders | **execute once**; skip если стадия продвинута (read-only проверка через CheckpointService read-контракт, W2) | 24 ч | 200/tick | job_key UNIQUE |
| Compliance checks (`compliance.check_failed`) | **execute once** (создание COMPLIANCE_REVIEW задачи); повторная доставка события → dedup + job_key | — | — | HIGH приоритет |
| Escalations (`sla.breached`/expiry) | **coalesce** — одна эскалация на job_key; повторные redelivery НЕ ре-триггерят | — | 100/tick | уровень+1 создаётся новой записью (новый job_key) |
| AI cron handlers (knowledge_sync_daily и др., 6 шт.) | **вне первого релиза**: зарегистрированы (`register_task`), НЕ планируются (`schedule_job`); документировано как R5-остаток | — | — | решение B5.3: remediate только `sla-overdue-checker` (P6) |
| Task expiry | **coalesce** — один EXPIRED на задачу (CAS) | — | 200/tick | + эскалация при необходимости (S4) |

---

## 10. SLA adapter design

> Freeze T3/I19: канонический SLA deadline = `deal_slas.due_date` (DATE, владелец SLAService); anchor = конец UTC-суток. Этот раздел фиксирует **точную** семантику.

### 10.1 Единый сервис/value object

`backend/services/automation/sla/deadline.py` — `SlaDeadline` (frozen dataclass) + `SlaDeadlineAdapter` (Protocol: `deadline(deal_sla) -> SlaDeadline`, `now() -> datetime` — Clock-инъекция, T5):

| Аспект | Решение |
|--------|---------|
| Source field | `deal_slas.due_date` (DATE) — read-only через публичный read-контракт SLAService (I24: Automation не пишет deal_slas) |
| Timezone rule | UTC-only (I18/T4); naive datetime в adapter → ошибка (тест-гард) |
| **Exact end-of-day value** | **ПРЕДПОЧТЕНИЕ: exclusive next-day UTC boundary** — `next_day_start_utc(d) = datetime.combine(d + timedelta(days=1), time.min, tzinfo=timezone.utc)`; вспомогательно `end_of_day_utc(d) = next_day_start_utc(d) - timedelta(microseconds=1)` (= 23:59:59.999999 UTC) для совместимости с формулировкой I19 «23:59:59.999 UTC». **Согласование с I19:** оба значения эквивалентны для всех практических сравнений; exclusive-форма устраняет дробно-секундную неоднозначность (`.999999999…`) и точно совпадает с существующей семантикой `due_date < date.today()` → «breach наступает в первый инстанс после due date» |
| Comparison semantics | breach: `now_utc >= next_day_start_utc(due_date)` И `deal_slas.status NOT IN ('breached','completed')`; warning: `send_at = next_day_start_utc(due_date) − warning_offset` (24 ч по умолчанию, policy S7); escalation delay — от `breached_at` (TIMESTAMPTZ из события), не от DATE |
| DB representation | `deal_slas.due_date` — DATE (не меняется, I31); Python — `datetime.date`; конверсия в aware datetime ТОЛЬКО на границе adapter (T2) |
| Recompute | overdue/breach пересчитываются из `due_date`, НЕ из устаревшего `next_run_at` (T6) |

### 10.2 Test cases (обязательный набор)

| Тест | Ожидание |
|------|----------|
| `next_day_start_utc(date(2026,8,5))` | `2026-08-06T00:00:00+00:00` |
| `end_of_day_utc(date(2026,8,5))` | `2026-08-05T23:59:59.999999+00:00` |
| breach на `2026-08-05T23:59:59.999999Z` | **НЕ breached** (now < next_day_start) |
| breach на `2026-08-06T00:00:00.000000Z` | **breached** (now >= next_day_start) |
| now = ровно next_day_start | breached (inclusive граница) |
| високосный день (`2028-02-29`) | `2028-03-01T00:00:00+00:00` |
| DATE на UTC-полночь (`2026-01-01`) | `2026-01-02T00:00:00+00:00` |
| naive datetime на входе | TypeError (тест-гард I18) |
| DST | не существует (UTC) — тест фиксирует отсутствие tz-логики |
| reminder offset: due 2026-08-10, offset 24 ч | send_at = `2026-08-10T00:00:00+00:00` (напомнить за сутки до конца дня) |

### 10.3 Future org-local tz path

Adapter принимает параметр `tz: ZoneInfo = timezone.utc` (v1 — только UTC, T4); v2 — орг-local «конец рабочего дня» вычисляется внутри adapter, НЕ в сервисах. Ложные breach-окна на границе суток — Known Issue (T4), не лечится частичной tz-логикой.

---

## 11. Org-isolation enforcement

> Раздельно: **DB-constraints** (жёсткие, schema-level) и **application checks** (командные, service-level). Доказательство — grep-аудит + behavioral-тесты на каждом gate (G3).

### 11.1 DB constraints (в DDL 049–052)

| Constraint | Где | Что гарантирует |
|------------|-----|-----------------|
| `organization_id NOT NULL` | tasks/reminders/escalations (I17/O1) | орг-агрегат без org невозможен |
| `UNIQUE job_key` | tasks/reminders/escalations, dead_letters | идемпотентность (ID5/ID7) |
| `UNIQUE(job_key, attempt)` | job_executions | идемпотентность попыток (ID2) |
| CHECK status-значений | все 6 таблиц (VARCHAR+CHECK) | невалидные статусы невозможны |
| `organization_id NULL` | job_executions/dead_letters (O6), notifications (N2), schedules — без org | системные/не-org записи допустимы |

**НЕ ставим в БД:** кросс-табличные org-равенства (task.org == deal.org) — это application-инвариант (снимок, O3), CHECK с подзапросом = блокировка записи + сложный откат.

### 11.2 Application checks (каждый write path)

| Write path | Enforcement |
|------------|-------------|
| Consumer create (task/reminder/escalation) | org **резолвится ДО создания**: read deal → `deals.organization_id`; org-less deal → **skip + audit** (`automation_skip_no_org`: structlog + метрика; строки НЕ создаются, O2); снимок org сохраняется в агрегат (O1) |
| API create/claim/complete/reassign/cancel/resolve | command org (из запроса/principal) **совпадает с org агрегата** (иначе 404, ADR-005); assigned/claimed user — член орг сделки (O5, через reader/fallback) |
| Referenced deal org | при создании: `deal.organization_id == command org` (иначе 409); после создания org **иммутабельна** (O3): ни один UPDATE не меняет organization_id (grep-аудит: `UPDATE … organization_id` в automation-коде → 0 hits) |
| Tick actions (expire/send/escalate) | работают по строкам, уже несущим org; deal-org повторно НЕ читается (снимок) |
| DLQ resolve | job org сохраняется в DLQ-строке (organization_id из job_key-контекста) |
| Repository queries | каждый org-scoped запрос содержит фильтр `organization_id = :org` (Specification-паттерн, B4); `get_by_id` БЕЗ org-scope в API запрещён (I28) |
| API fetch by ID | никогда без org: `GET /automation/tasks/{id}` требует org → org mismatch = 404 (не 403, не раскрываем существование) |
| Event payload | каждое outbound-событие несёт `organization_id` (I5); inbound-события с org-less payload → skip+audit |
| Metrics | без кросс-орг утечки: агрегированные counters без org-размерности (org-специфичная диагностика — только в логах с грифом) |
| Dead letters | org-preserving (O6): org-scoped job → DLQ-строка с org; орг-less job → NULL (системные) |

**Аудит-лог org-less skip:** `automation_skip_no_org` — structlog-событие (deal_id, trigger_event_id, consumer, ts) + счётчик `automation_orgless_skips_total`. Отдельная таблица НЕ создаётся (сохраняем 6 таблиц; retention логов — стандартный).

---

## 12. API delivery plan

> **Префикс `/api/v1/automation/*`** — уточнение freeze §14: legacy CRM `tasks` уже занимает `/api/v1/tasks` (E7, I29). B4-контракт: `{items,total,limit,offset}`, AppError (никаких HTTPException), pagination limit/offset. **Не expose API раньше стабилизации lifecycle + authorization** (E8: `get_current_user` → реальный JWT sub до P9; все endpoints под флагом `automation.api` до gate G6).

| Phase | Method/Route | Purpose | Request/Response | Org-scope | Idempotency | Concurrency | Error codes | Pagination | Audit |
|:-----:|--------------|---------|------------------|-----------|-------------|-------------|-------------|------------|-------|
| P9 | `GET /api/v1/automation/tasks` | список задач | filters: status, assignee, deal_id, priority, due_date range, organization_id → `{items,total,limit,offset}` | `organization_id` обязателен (query, ADR-005) | — | read | 422 (validation), 404 | ✅ B4 | — |
| P9 | `POST /api/v1/automation/tasks/{id}/claim` | claim | body: {} → task DTO | org query + org агрегата match | `Idempotency-Key: command:{org}:{req}` | CAS PENDING→IN_PROGRESS | 404, 409 (already_claimed) | — | `task.assigned`/лог |
| P9 | `POST /api/v1/automation/tasks/{id}/complete` | complete | body: notes → task DTO | org match | Idempotency-Key | CAS | 404, 409 (wrong state) | — | `task.completed` |
| P9 | `POST /api/v1/automation/tasks/{id}/cancel` | cancel | body: reason → task DTO | org match | Idempotency-Key | CAS | 404, 409 | — | `task.cancelled` |
| P9 | `POST /api/v1/automation/tasks/{id}/reassign` | reassign | body: assignee_user_id, reason | org match + assignee ∈ org | Idempotency-Key | CAS assigned_to | 404, 409, 422 | — | `task.assigned(reassigned_from)` |
| P9 | `GET /api/v1/automation/reminders` | список | filters: status, deal_id, organization_id | org обязателен | — | read | 422, 404 | ✅ B4 | — |
| P9 | `POST /api/v1/automation/reminders/{id}/acknowledge` | ack | body: {} → reminder DTO | org match | Idempotency-Key | CAS | 404, 409 | — | `reminder.acknowledged` |
| P9 | `GET /api/v1/automation/escalations` | список | filters: status, deal_id, organization_id | org обязателен | — | read | 422, 404 | ✅ B4 | — |
| P9 | `POST /api/v1/automation/escalations/{id}/resolve` | resolve | body: resolution_type, notes → DTO | org match | Idempotency-Key | CAS | 404, 409 | — | `escalation.resolved` |
| P9 | `GET /api/v1/automation/dead-letters` | DLQ список | filters: status, organization_id (nullable) | org (если задан) | — | read | 422 | ✅ B4 | — |
| P9 | `POST /api/v1/automation/dead-letters/{id}/resolve` | DLQ resolve | body: action (RETRY/IGNORE), notes | job org match | Idempotency-Key | CAS DLQ status | 404, 409 | — | DLQ resolution-поля + execution |
| P9 | `GET /api/v1/automation/health` | health | scheduler heartbeat, last_tick_at, counts | — (системный) | — | read | — | — | — |

**Precondition P9:** (a) lifecycle стабилизирован (P3–P8 gates пройдены); (b) authorization стабилизировано — `get_current_user` декодирует JWT `sub` → actor user_id; роль/членство проверяются (roles + membership reader); (c) флаг `automation.api` → true. До этого endpoints 404 (не зарегистрированы).

---

## 13. Event-contract plan

> Все события — через Transactional Outbox (I10). Константы добавляются в `backend/core/domain_events.py` (правило регистрации!). Схемы payload — `backend/services/automation/contracts.py` (frozen dataclasses + to_dict). Metadata: producer, correlation_id (I4, causation от trigger_event_id), event_id.

### 13.1 Consumed (6, v1 — freeze §5.1)

| Событие | Version | Producer | Consumer | Org source | Aggregate ID | causation/correlation | Idempotency | Ordering | Retry | Replay |
|---------|:-------:|----------|----------|------------|--------------|-----------------------|-------------|----------|-------|--------|
| `deal.status_changed` | v1 | DealLifecycleService | AutomationConsumer → S1/S3 | payload (проверить наличие; см. 13.3) | deal_id | correlation = event metadata; causation = trigger_event_id | `event:{event_id}:{v}` + job_key | не гарантирован (агрегаты самодостаточны) | BaseConsumer redelivery (at-least-once) | dedup отсекает; полный replay = сброс consumer_processed_events + job_key |
| `checkpoint.completed` | v1 | CheckpointService (timeline + outbox, F9) | S1 (ADVANCE_READY подсказка, W2) | payload — **проверить** (13.3) | checkpoint/deal | idem | | | |
| `sla.warning` | v1 | SLAService | S3 | payload `organization_id` (есть, E-аудит consumer'ов) | sla_id/deal_id | | | | |
| `sla.breached` | v1 | SLAService | S1/S3/S4 | payload `organization_id` (есть) | sla_id/deal_id | | | | |
| `compliance.check_failed` | v1 | ComplianceService | S1 | payload — проверить | deal_id | | | | |
| `entity.review_needed` | v1 | EntityResolutionService (ADR-051) | S1 (REVIEW) | payload — проверить | entity_id | | | | |

**Schema ownership:** продюсеры владеют схемами своих событий (I-контракт freeze v4 §5). Automation — потребитель; НЕ меняет продюсерские схемы без ADR.

### 13.2 Emitted (10, v1 — freeze §5.2)

| Событие | Version | Producer | Payload (обязательное) | Org | correlation | Idempotency (source) | Ordering | Retry | Replay | Schema owner |
|---------|:-------:|----------|------------------------|-----|-------------|----------------------|----------|-------|--------|--------------|
| `task.created` | v1 | S1 | task_id, task_type, priority, status, deal_id, organization_id, title, description, assigned_to/role, due_date, trigger_event_type/id, created_at | ✅ | trigger_event_id | job_key (task) | — | outbox | outbox replay + job_key | Automation (contracts.py) |
| `task.assigned` | v1 | S2 | task_id, assignee_id, role, reassigned_from, organization_id | ✅ | task.created | assign key | | | |
| `task.completed` | v1 | S1 | task_id, completed_by/at, notes, organization_id | ✅ | | complete key | | | |
| `task.failed` | v1 | S1/S6 | task_id, error_type/message, attempts, organization_id | ✅ | | job_key | | | |
| `task.cancelled` | v1 | S1 | task_id, cancelled_by, reason, organization_id | ✅ | | cancel key | | | |
| `task.expired` | v1 | S1 | task_id, due_date, organization_id | ✅ | | expire key | | | |
| `reminder.sent` | v1 | S3 | reminder_id, deal_id, channel, recipient_user_id, sent_at, organization_id | ✅ | | send key | | | |
| `reminder.acknowledged` | v1 | S3 | reminder_id, acknowledged_by, at, organization_id | ✅ | | ack key | | | |
| `escalation.triggered` | v1 | S4 | escalation_id, deal_id, level, escalated_to_role/user, trigger_event_id, organization_id | ✅ | | escalation key | | | |
| `escalation.resolved` | v1 | S4 | escalation_id, resolution_type, resolved_by, notes, organization_id | ✅ | | resolve key | | | |

### 13.3 Compatibility checklist (адаптеры/доработки продюсеров)

| Проверка | Статус | Действие |
|----------|:------:|----------|
| `sla.warning`/`sla.breached` payload содержит `organization_id` | ✅ (проверено B5.0: payload включает organization_id) | нет |
| `checkpoint.completed` outbox-payload содержит `organization_id` (I5) | ⚠️ **проверить в P8** (`checkpoint_service.py` `_emit_checkpoint_event`); timeline-payload (deal_timeline_events) не считается | если нет — аддитивное расширение payload продюсером (CheckpointService, вне Automation; без смены версии — добавление поля) |
| `deal.status_changed` payload содержит `organization_id` | ⚠️ проверить в P8 (`deal_lifecycle_service.py`) | аддитивное расширение при необходимости |
| `compliance.check_failed` payload содержит `organization_id` | ⚠️ проверить в P8 | аддитивное расширение |
| `entity.review_needed` payload (ADR-051 §7.3) содержит org | ⚠️ проверить в P8 | аддитивное расширение |
| `document.ready` → CONTEXT_REVIEW | ❌ вне v1 (F14/R10) | не адаптировать |
| Event-версионирование | v1, без breaking changes; добавление полей допустимо, удаление — ADR | правило продюсеров |

---

## 14. Notification integration

| Аспект | Решение |
|--------|---------|
| Механизм | **команда** (Automation создаёт notification-request строку в `notifications` в tx своего действия, N1) + **событие** (`reminder.sent`/`escalation.triggered`/`task.*` для аудита). Delivery-каналы — контракт, вне Automation (B5.6+) |
| Recipient representation | **разрешённый `user_id` на момент создания** (recipient_user_id на reminder; user_id на notification-строке); role-pool — только как промежуточный шаг резолвинга, НЕ сохраняется как конечный получатель (N3) |
| Когда resolution | при создании задачи/reminder (S2 через `AssignmentCandidateProvider`), **не** при доставке; повторный резолвинг — только при reassign/escalation |
| Dedup key | `reminder:send:{reminder_id}` / `notify:{task_id}:{trigger_event_id}` через S6 (ID1) |
| Retry owner | S6 (execute_job): backoff 1/5/15, max 3 → DLQ (R1/R2); повторная доставка notification допустима (dedup канала — вне B5, N4) |
| Delivery feedback | read-back `notifications.status/read_at` (уже есть: `GET /pending`, `POST /{id}/delivered|read`, E11); Automation НЕ владеет доставкой |
| Fallback | кандидаты нет → role-pool (RolePoolResolver) → **system user** (`config.SYSTEM_USER_ID` `5055acf6-…`) + audit `assignment_fallback_system` |
| Поведение при отсутствии membership | deal-scoped provider (E9: `deals.created_by` NOT NULL + communications.assigned_to) + audit-warning `role_pool_unscoped`; после ADR-054 — membership provider (G6) |
| Удаление hardcoded recipient | **P8**: AssignmentService заменяет UUID во всех новых notification-строках (N5); существующие строки НЕ мигрируются; system-user fallback остаётся как последняя ступень |
| **Операционная проверка (E5)** | перед P8: `SELECT id FROM users WHERE id='5055acf6-…'` на проде — system user обязан существовать (FK notifications.user_id → users.id); если нет — seed-миграция system user (вне automation schema) |

---

## 15. Feature flags

> Механика: env-переменные (`AUTOMATION_*`), читаются при старте в `backend/config.py` (паттерн Settings). Без permanent dual-write: coexistence (M3) — только на окно P8, затем удаление старых путей.

| Flag | Default | Env | Что включает | Rollback | Removal condition |
|------|:-------:|-----|--------------|----------|-------------------|
| `automation.persistence` | off | `AUTOMATION_PERSISTENCE=1` | миграции 049–052 применяются; модели/репо активны (P1–P2) | откат миграций (I31) | G1 пройден; DDL в проде |
| `automation.scheduler` | off | `AUTOMATION_SCHEDULER=1` | ScheduleService tick + advisory lock + restore (P5) | выключить флаг → tick не стартует (как сегодня) | G4 пройден (crash-тесты claiming) |
| `automation.sla-scan` | off | `AUTOMATION_SLA_SCAN=1` | backup breach scan + реальные триггеры sla-overdue-checker (P6, R5 remediation) | флаг off → реактивная детекция как сегодня (риск R5 возвращается — документировано) | G5 пройден; операционный SLA-контур подтверждён |
| `automation.consumers.<name>` (per-consumer: sla_breach, compliance_check, checkpoint_reminder) | off | `AUTOMATION_CONSUMER_<NAME>=1` | включение нового write path consumer'а (P8, по одному) | флаг off → старый notification-only путь (M3 coexistence) | G6: все consumer'ы на execute_job; старый путь удалён |
| `automation.notify` | off | `AUTOMATION_NOTIFY=1` | notification-request writer (N1) активен | off → notification-строки не создаются (reminder без доставки) | G6/G7: доставка проверена |
| `automation.assignment-strategy` | `deal_scoped` | `AUTOMATION_ASSIGNMENT_STRATEGY=deal_scoped\|membership` | провайдер назначений (C vs B) | переключение провайдера без кода (контракты §2) | G6: membership (ADR-054) в проде → default membership; deal_scoped остаётся fallback |
| `automation.dlq-replay` | off | `AUTOMATION_DLQ_REPLAY=1` | API resolve RETRY (P7/P9) | off → DLQ только читается | G7 пройден |
| `automation.api` | off | `AUTOMATION_API=1` | регистрация endpoints `/api/v1/automation/*` (P9) | off → endpoints не зарегистрированы (404) | G6 + authorization стабильна (E8) |

---

## 16. Test strategy (по фазам)

| Фаза | Тесты | Hard gate |
|------|-------|-----------|
| P0 | контрактные юнит-тесты портов (Protocols) на in-memory провайдерах; тест policy-registry (trigger→action маппинг) | G0 |
| P1 | миграционные: upgrade empty→049→050→051→052, downgrade, existence-guards (throwaway PG, опыт 043–048 remediation); verification SQL (§6) | G1 |
| P2 | domain: state machines (5.1–5.6) — все переходы/запрещённые переходы (InvalidTransitionError); frozen dataclass тесты; repository integration на реальном PG: org-scoped queries, CAS-семантика | G2 (частично) |
| P3 | execution core: UNIQUE(job_key,attempt) конфликт, SUCCESS-check skip, claim-поля; TaskOrchestrator: create/expire/complete/cancel; AssignmentService: deal-scoped provider, role-pool fallback, system-user fallback; **org isolation behavioral** (org-less deal → skip+audit; кросс-орг назначение → reject) | **G3** |
| P4 | ReminderService: schedule/send/ack/cancel + grace; EscalationService: trigger/resolve/dismiss; notification-request writer (N1); tx-boundary тесты (reminder+notification+event — один commit) | G4 (частично) |
| P5 | **multi-worker claiming**: 2 сессии, SKIP LOCKED (одна строка — один воркер); advisory lock: 2 tick'а → 1 победитель; leader crash mid-tick → rollback → re-claim; claim expiry recovery; scheduler restart → restore из automation_schedules; misfire-таблица (§9) | **G4** |
| P6 | SlaDeadline adapter (§10.2 все 9+ тестов); backup breach scan e2e: deal_slas due вчера → breach job_key → эмиссия; R5: `GET /api/v1/automation/health` heartbeat < 120 c | **G5** |
| P7 | retry backoff (1/5/15): next_attempt_at; max 3 → DLQ; DLQ resolve RETRY (attempt+1) / IGNORE; duplicate-событие e2e (2× доставка → 1 задача); date-boundary/tz тесты (naive → TypeError) | G7 |
| P8 | consumer compat: replay старых событий (dedup), coexistence (notifications + automation_objects без дублей), recipient resolution вместо hardcoded (grep: 0 hits `5055acf6` в production-коде), payload-org проверки (§13.3) | **G6** |
| P9 | API: B4-контракт, org-scope (cross-org fetch → 404), idempotency header, error codes (404/409/422), auth (JWT sub → actor), pagination; OpenAPI-проверка путей (опыт D1.4/D2.4) | G6 |
| P10 | E2E: trigger → task → reminder → escalation → DLQ (полный контур); grep-аудиты I17/I22/I24 (0 нарушений); full-suite baseline (сравнение с HEAD, `git stash -u` методика) | **G8** |

**Кросс-фазные обязательные тесты:** org isolation (каждая фаза), idempotency/duplicate events (P3+), tz/date-boundary (P6+), API auth (P9).

---

## 17. Operational readiness

### 17.1 Structured logs (structlog, пакет `automation`)

`task_created`, `task_expired`, `task_completed`, `task_cancelled`, `task_failed`, `reminder_sent`, `reminder_cancelled_stale`, `escalation_triggered`, `escalation_resolved`, `job_started`, `job_succeeded`, `job_failed`, `job_retry_scheduled`, `dead_letter_created`, `dead_letter_resolved`, `tick_started`, `tick_completed`, `tick_skipped_not_leader`, `schedule_restored`, `claim_acquired`, `claim_expired`, `assignment_fallback_system`, `role_pool_unscoped`, **`automation_skip_no_org`** (org-less deal). Каждый лог: correlation_id, job_key (где применимо), organization_id, duration_ms.

### 17.2 Metrics (Prometheus)

| Метрика | Тип | Назначение |
|---------|-----|-----------|
| `automation_scheduler_leader_total{tick}` | counter | лидерство (tick-победители) |
| `automation_due_work{kind}` | gauge | due reminders/tasks/executions (PENDING-очереди) |
| `automation_claim_latency_seconds` | histogram | время claim→finalize |
| `automation_job_duration_seconds{job_type}` | histogram | длительность исполнения |
| `automation_jobs_total{job_type,status}` | counter | успех/фейл |
| `automation_retry_count{job_type}` | counter | повторы |
| `automation_dead_letter_count` | gauge | DLQ-очередь |
| `automation_stale_claim_count` | gauge | claim-поля с истёкшим lease, не пере-claim'ленные |
| `automation_overdue_backlog` | gauge | deal_slas due < now, не breached/completed (backup scan view) |
| `automation_orgless_skips_total` | counter | org-less deal skip'и (O2) |
| `automation_scheduler_last_tick` | gauge | heartbeat (unix ts) |

### 17.3 Health/readiness

`GET /api/v1/automation/health`: scheduler_running, last_tick_at, leader_status, counts (pending tasks/reminders, DLQ), migration_head. Readiness: schema `automation` присутствует (иначе fail-fast, S6).

### 17.4 Alert thresholds (freeze R6)

| Alert | Condition | Severity |
|-------|-----------|:--------:|
| DLQ > 10 за 5 мин | `automation_dead_letter_count > 10` | Critical |
| Heartbeat stale | `now - automation_scheduler_last_tick > 120 c` | Critical |
| Task expiration > 20% | `task_expired/task_created > 0.2` за 1 ч | Warning |
| Job failure > 5% | `job_failed/job_total > 0.05` за 15 мин | Warning |
| Stale claims > 5 | `automation_stale_claim_count > 5` (продолжительно) | Warning |
| Org-less skip rate рост | `automation_orgless_skips_total` дельта | Info/Warning |

### 17.5 Runbooks (кратко)

| Сценарий | Действия |
|----------|----------|
| Scheduler не тикает (heartbeat stale) | проверить процесс (systemd), логи `tick_*`; `AUTOMATION_SCHEDULER` флаг; restart → restore из automation_schedules; если миграции не применены — `alembic upgrade head` ДО рестарта (S6) |
| DLQ растёт | `GET /automation/dead-letters?status=PENDING_REVIEW` → разбор last_error_type; resolve RETRY (после фикса причины) / IGNORE (с notes); эскалация по R6 |
| Claim pileup (stale claims) | проверить зависшие воркеры (kill → tx rollback); lease expiry пере-claim'ит автоматически; метрика `automation_stale_claim_count` |
| Breach backlog | backup scan (P6) обрабатывает все due (scan-based); проверка `automation_overdue_backlog` → 0 после tick |
| Rolling deploy | migrate→start; старый+новый процесс: advisory lock + SKIP LOCKED сериализуют (S10); verify health |
| Орг-less deal волна | `automation_skip_no_org` логи → проверить document_intake backfill (044) → deals без org — операционная причина |

---

## 18. Implementation gates G0–G8

| Gate | Название | Required evidence | Blocking defects | Approving role | Artifacts |
|:----:|----------|-------------------|------------------|:--------------:|-----------|
| **G0** | B1 ownership resolved | §1 решение зафиксировано (B canonical + C v1); ADR-054 скоуп утверждён; контракты §2 ревью пройдены | нерешённый вопрос владельца membership; контракты без org-scope гарантий | Architect (Platform) | этот документ §1–§2; ADR-054 draft |
| **G1** | Persistence approved | миграции 049–052 на throwaway PG: upgrade/downgrade/guards PASS; verification SQL (§6) PASS; DDL соответствует freeze §4 (+уточнения §4.1) | job_key UNIQUE отсутствует; organization_id NOT NULL нарушен; CHECK-статусы неполны | Architect + DBA | миграции, verification log |
| **G2** | Migrations + tests | P2 тесты (state machines, repos, org-scoped queries) зелёные; alembic current == heads == 052 | переходы без CAS; repo-запросы без org-фильтра | Tech Lead | тесты, grep-аудит org-фильтров |
| **G3** | Org isolation proven | behavioral: org-less deal → skip+audit; кросс-орг create/assign → reject; grep: 0 UPDATE organization_id; 0 cross-org query | любое окно записи без org | Architect | тесты org-isolation, grep-аудит |
| **G4** | Claiming/idempotency crash tests | multi-worker SKIP LOCKED; leader crash mid-tick → re-claim; claim expiry recovery; duplicate event → 1 агрегат; UNIQUE(job_key,attempt) conflict handling | дубли при crash; lost-ack окно; lease без recovery | Architect + SRE | crash-тесты, тесты idempotency |
| **G5** | R5 SLA operational | `sla-overdue-checker` реально тикает (heartbeat < 120 c); backup breach scan эмитит breach (e2e); SlaDeadline тесты зелёные | периодика не работает; breach не детектится при пропуске реактивного пути | Architect (Platform) + Product | e2e SLA overdue, health-метрика |
| **G6** | Consumers migrated | 3 consumer'а на execute_job; hardcoded recipient 0 hits в production-коде; coexistence без дублей (M3); membership провайдер (если ADR-054 влит) или deal-scoped + audit | старый notification-only путь активен; recipient hardcoded | Architect | grep-аудит N5, consumer-тесты |
| **G7** | DLQ/recovery | retry backoff 1/5/15; max 3 → DLQ; resolve RETRY/IGNORE e2e; stale claim recovery e2e | DLQ без UNIQUE(job_key); авто-retry-loop | Architect | e2e DLQ, runbook DLQ |
| **G8** | ADR-043 eligible | B1–B6 карта (§19) закрыта; e2e полный контур; grep-аудиты I17/I22/I24 чистые; full-suite baseline без новых фейлов | любой открытый блокер B1–B6 | Architect (Platform) — финальный | B5.5 delivery verification, ADR-043 → Accepted |

---

## 19. ADR-043 blockers B1–B6 map

> ADR-043 **НЕ Accepted в B5.4** (решение R10). Каждый блокер → фаза/артефакт/evidence/gate. Снятие условия = запись в ревизии ADR-043 (следующая ревизия B5.5) с evidence.

| # | Блокер | Фаза | Resolution artifact | Validation evidence | Gate | Условие снятия |
|---|--------|:----:|---------------------|---------------------|:----:|----------------|
| **B1** | Нет user↔org membership | G0 (решение) + P3 (v1 provider) + ветка org-membership (canonical) | §1 этого плана; ADR-054 (Organization Membership); `OrganizationMembershipReader` контракт (§2); v1: `DealScopedAssignmentProvider` (C) | G3 org-isolation тесты (назначение только в орг сделки); G6: провайдер membership или deal-scoped + audit `role_pool_unscoped` | G0/G3/G6 | ADR-054 принят И AssignmentService резолвит получателя только в орг сделки (I26) — evidence: тесты + grep |
| **B2** | `deals.organization_id` nullable | P1 (DDL) + P3 (skip-политика) | freeze I17/O1/O2 (уже зафиксировано); DDL 049: organization_id NOT NULL; skip+audit `automation_skip_no_org` | G3: org-less deal → skip+audit behavioral-тест; grep: automation-агрегаты всегда с org | G1/G3 | I17/O2 исполнены (тесты) |
| **B3** | SLA DATE-гранулярность | P6 | §10 SlaDeadline adapter (exclusive next-day UTC); freeze I19/T3 | §10.2 тест-набор (9+ случаев) зелёный; e2e breach на границе суток | G5 | I19 исполнен; breach/warning окна корректны на DATE-дедлайнах |
| **B4** | DDL неполон для идемпотентности | P1 | freeze §4 (уже); DDL 049–051: job_key UNIQUE на агрегатах, UNIQUE(job_key,attempt), VARCHAR+CHECK, escalation status | G1 verification SQL; G4 duplicate-event тесты | G1/G4 | ID2/ID4/ID5 исполнены (тесты + grep I22) |
| **B5** | God-service | P3/P4 (структура) | freeze §3 (8 сервисов S1–S8, уже); реализация: TaskOrchestrator ≠ AssignmentService ≠ ExecutionService ≠ RecoveryService | G3/G4/G7: сервисные тесты по разделённым ownership; grep: assignment-поля пишет только S2 | G3/G7 | 8 сервисов реализованы с раздельным ownership (структурный grep) |
| **B6** | API-контракт устарел | P9 | freeze §14 (уже); §12 этого плана: B4 `{items,total,limit,offset}` + org-scope + `/api/v1/automation/*` | G6: API-тесты B4-контракта, org-scope (cross-org → 404), OpenAPI | G6 | I28 исполнен; контракт B4 на всех endpoints |

**Итог B5.4:** ADR-043 остаётся Draft; блокеры закрываются фазами B5.5; финальное снятие — на gate G8 (B5.5 delivery verification), затем `status: Accepted` ревизией ADR-043.

---

## 20. Ordered implementation backlog

> Слайсы выполняются последовательно; каждый слайс — самостоятельный PR (review boundary указан). **Первый слайс (S1) стартует ТОЛЬКО после Gate G0.**

| Slice | Objective | Files/modules | Migrations | Tests | Dependencies | Risks | Rollback | Acceptance criteria | Review boundary |
|:-----:|-----------|---------------|:----------:|-------|--------------|-------|----------|---------------------|:---------------:|
| **S1** | Contracts + persistence foundation (после G0) | `backend/services/automation/ports.py`, `contracts.py`, `sla/deadline.py` (spec-only), policy registry v1 (`policy.py`); `backend/models/automation_*.py`; миграции 049–052; `models/__init__.py` регистрация | **049, 050, 051, 052** | миграционные (upgrade/downgrade/guards), контрактные юнит-тесты портов, SlaDeadline spec-тесты (TDD RED), policy-маппинг тесты | P0 (G0) | revert миграций (I31) + revert commit; флаг `automation.persistence` off | G1: verification SQL PASS; модели зарегистрированы; 0 production-кода, использующего таблицы | small/medium |
| S2 | Domain + repositories | `automation/domain/` (frozen aggregates, state machines), `automation/infrastructure/repositories.py` | — | state machine (5.1–5.6), repo integration (PG, org-scoped) | S1 | — | revert commit | G2 (частично): тесты зелёные | medium |
| S3 | Execution core + Task/Assignment | `automation/execution_service.py`, `task_orchestrator.py`, `assignment/` (provider deal-scoped, role-pool, system fallback) | — | execution/idempotency, TaskOrchestrator, AssignmentService, org-isolation behavioral | S2 | assignment fallback к system user (R2) — митигация: audit+метрика | revert commit; флаги off | **G3**: org isolation proven; I22 grep | medium |
| S4 | Reminder/Escalation + notification request writer | `automation/reminder_service.py`, `escalation_service.py`, `notification_request_writer.py` | — | Reminder/Escalation tx-boundary, grace, N1 writer | S3 | поздние reminder = шум — митигация: grace 24 ч + CANCELLED (M8) | revert commit | G4 (частично) | medium |
| S5 | Scheduler runtime | `automation/schedule_service.py` (tick, advisory lock, restore, heartbeat), `core/scheduler.py` интеграция | — | multi-worker claiming, lock, crash, restore, misfire (§9) | S2+S3 | дубли при мульти-реплике — митигация: lock+claiming+idempotency (I20) | флаг `automation.scheduler` off | **G4**: crash-тесты | large |
| S6 | SLA migration + R5 | `automation/sla/deadline.py` (impl), `sla_overdue_checker` rewire, `automation_schedules` seed, health endpoint | — | SlaDeadline (§10.2), backup scan e2e, heartbeat | S5 | R5 exposure (реактивная детекция молчит) — митигация: SystemJob API до P6, флаг `automation.sla-scan` | флаг off (возврат G4-состояния — документировано) | **G5**: R5 operational | large |
| S7 | Retry/DLQ/recovery | `automation/recovery_service.py`, backoff в execution, DLQ writer/resolver | — | backoff, max-3→DLQ, resolve, stale-claim recovery | S3/S6 | авто-retry-loop — запрещён (R4): только ручной resolve | флаг `automation.dlq-replay` off | **G7** | medium |
| S8 | Consumers integration | 3 consumer'а rewire, notification recipient resolution, payload-org compat (§13.3), удаление hardcoded recipient | (опц. аддитивные продюсерские payload-расширения — вне automation schema) | coexistence, dedup, recipient, grep 5055acf6=0 | S3+S4+S7 | dual-write окно (M3) — митигация: per-consumer флаги, удаление старых путей в конце | флаг per-consumer off | **G6** | large |
| S9 | APIs + observability | `api/routes/automation.py`, schemas, metrics, health, auth (E8) | — | API B4/org/409/404/422, auth, OpenAPI | S3–S8 | API раньше стабилизации lifecycle — запрет: только после G6; флаг `automation.api` | флаг off (endpoints 404) | G6: API-тесты | large |
| S10 | Acceptance + ADR closure | delivery verification doc, ADR-043 revision (B5.5), freeze-индекс sync | — | e2e полный контур, grep-аудиты I17/I22/I24, full-suite baseline | все | регрессии — митигация: baseline-сравнение (методика `git stash -u`) | n/a (docs) | **G8**: ADR-043 → Accepted | small (docs) |

### 20.1 Первый slice (S1) — детально

**Цель:** контракты (порты, event-схемы, policy registry v1, SlaDeadline spec) + persistence foundation (schema automation, 6 таблиц, notifications.organization_id). Старт — ТОЛЬКО после Gate G0 (B1 ownership resolved).

| Аспект | Значение |
|--------|----------|
| Файлы | `backend/services/automation/__init__.py`, `ports.py`, `contracts.py`, `policy.py`, `sla/deadline.py` (спецификация); `backend/models/automation_task.py`, `automation_reminder.py`, `automation_escalation.py`, `automation_job_execution.py`, `automation_dead_letter.py`, `automation_schedule.py`; `backend/models/__init__.py` (+6); миграции `049…052`; `backend/config.py` (флаги §15) |
| Миграции | 049 (schema + core), 050 (executions + schedules), 051 (dead_letters), 052 (notifications.organization_id) |
| Тесты | миграционные upgrade/downgrade/guards на throwaway PG; verification SQL; контрактные юнит-тесты (TDD RED для state machines); policy-маппинг |
| Зависимости | P0/G0; существующие models/deals/users |
| Риски | collision имён с legacy (I29 — префикс automation_); enum-миграции (VARCHAR+CHECK — снят) |
| Rollback | downgrade миграций; флаг `automation.persistence` off; revert commit |
| Acceptance | G1: `pg_tables WHERE schemaname='automation'` = 6; UNIQUE/CHECK/partial-индексы на месте; `alembic current == heads`; 0 production-кода, пишущего в новые таблицы |
| Review boundary | medium (2 PR: contracts, persistence) |

**Запрещено (B5.4, повтор):** production-код (кроме S1-начала после G0 в B5.5), миграции в этой ветке, schedule jobs, фикс `sla-overdue-checker`, membership-таблицы под Automation ownership, Workflow persistence, `compliance.organization_profiles`, ADR-043 → Accepted.

---

## 21. Deliverables B5.4

| Файл | Роль |
|------|------|
| `docs/epics/program-b/b5-business-automation/implementation-plan.md` | **этот документ** — B5.4 implementation plan (20 секций + evidence) |
| (опционально, след. коммит) ADR-054 draft | B1 canonical решение (Organization Membership) — отдельная ветка `feature/org-membership` |

**Evidence (B5.4):** E1–E12 (§0) — код-верифицировано на HEAD `e6917df`: grep/models/миграции (users/roles/clients/deal_participants без org; deals.organization_id nullable; deal_slas.due_date DATE; schedule_job только system_jobs.py:29; legacy /api/v1/tasks routes; SYSTEM_USER_ID без seed; alembic heads = 048; get_current_user stub).

**Verdict B5.4:**

```
B5.4 scope
    Production code: 0 изменений
    Миграции: 0
    schedule jobs: 0 фиксов
    ADR-043 статус: Draft (НЕ Accepted — blocking conditions B1–B6, карта §19)
    B1: решён — B (Organization Membership, Organization Domain, ADR-054) + C (v1 deal-scoped provider); Gate G0
    План: P0–P10 (§3), gates G0–G8 (§18), backlog S1–S10 (§20)
Decision: PLAN READY — приступить к B5.5 delivery после утверждения Gate B5.4 (первый slice S1 после G0)
```

---

*Документ создан 2026-08-05 (B5.4 implementation plan). Base commit: `e6917df`.*
*Predecessors: b5-automation-freeze.md, b5-3-conditions.md, proposal.md (B5.1), current-state-audit.md (B5.0), ADR-043 (Draft).*
*Следующий checkpoint: Gate B5.4 (утверждение плана) → B5.5 delivery (S1–S10).*
