---
title: "Organization Membership — Current-State Audit (Phase OM.0)"
status: Complete
date: 2026-08-05
author: RealtorOS Architecture
context: Gate G0 для B5 — решение B5.4 «вариант B» (canonical Organization Membership, Organization Domain). Документ фиксирует фактическое состояние identity/access/org-ландшафта перед ADR-054.
based_on:
  - docs/architecture/architecture-freeze-v4.md (I1–I15)
  - docs/architecture/project-baseline.md (Platform Baseline v2, HEAD 65de3c5)
  - docs/adr/ADR-043-automation-bounded-context.md (Draft, blockers B1–B6)
  - feature/b5-business-automation@c13880d (B5.4 implementation plan, §B1)
base_commit: ed62d30 (docs: merge/deploy checkpoint — Platform Baseline v2 live)
---

# Organization Membership — Current-State Audit (Phase OM.0)

> **Метод:** grep-аудит production-кода (backend/, HEAD `ed62d30`) + read-only запросы
> к production БД (PostgreSQL 17.10, 127.0.0.1:5432/realtoros, alembic head `048`).
> Классификация: **production / partial / stub / dead / proposal-only / migration-only / test-only**.
> Ничего не инферится по именам — каждый факт имеет evidence (file:line или SQL-вывод).

---

## 0. Base divergence (зафиксировано до ветки)

| Позиция | Значение |
|---------|----------|
| Ветка | `feature/org-membership` (создана 2026-08-05) |
| Exact base commit | **`ed62d30`** (docs: merge/deploy checkpoint — Platform Baseline v2 live) |
| Локальный master | `ed62d30` (тот же коммит) |
| origin/master | `764a9f7` — **55 коммитов ПОЗАДИ** локального master, полностью содержится в нём (`git merge-base --is-ancestor origin/master master` → true; `master ahead=55, behind=0`) |
| Линия B5 | `feature/b5-business-automation@c13880d` базируется на той же `ed62d30` (через 2bf4d13 → e6917df) |
| Вывод | Ветка от локального master `ed62d30` — та же линия Platform Baseline, что и B5. Ничего не теряется; rebase/merge постороннего не требуется. |

**Известные коллизии нумерации (документируются, не решаются молча):**
1. **Freeze-инварианты:** B5-ветка (e6917df) ввела свои I16–I31 (automation freeze) поверх master-серии I1–I15. Данная ветка тоже продолжает I16+ (организационный membership). При слиянии обеих веток номера могут пересечься — требуется согласование при merge (см. freeze §10 Risks).
2. **Миграции:** B5 зарезервировала 049–052 (schema automation + notifications.organization_id). Орг-membership берёт **053+** (public schema). Если B5-миграции вольются первыми — номер 053 сдвигается в 054+, линейный порядок (membership раньше G6) сохраняется (§8).

---

## 1. Таблицы и модели identity/org-ландшафта

| Таблица | Модель | Org-колонка | Классификация | Evidence |
|---------|--------|:-----------:|---------------|----------|
| `public.users` | `backend/models/user.py` | ❌ нет | production (CRUD + telegram auth), **без org scope** | user.py:16–28 |
| `public.roles` | `backend/models/role.py` | ❌ нет | production (только seed + FK), **глобальные** | role.py:15–20 |
| `public.clients` | `backend/models/client.py` | ❌ нет | production — **доменные стороны сделки** (buyer/seller), НЕ auth-identity | client.py:13–28 |
| `public.deals` | `backend/models/deal.py` | ⚠️ `organization_id` **nullable**, FK `compliance.organization_profiles` ON DELETE SET NULL | production, org опционален | deal.py:35–40; миграция 044 |
| `public.deal_participants` | `backend/models/deal_participant.py` | ❌ нет (deal→**client**, не deal→user) | production | deal_participant.py:15–17 |
| `public.communications` | `backend/models/communication.py` | ❌ нет; `assigned_to` → users.id nullable | production | communication.py:24 |
| `public.notifications` | `backend/models/notification.py` | ❌ **нет колонки** (org только в payload JSONB) | production (3 B5 consumer'а) | notification.py:14–25 |
| `public.tasks` (legacy CRM) | `backend/models/task.py` | ❌ нет | production (живые routes `/api/v1/tasks`) | task.py; router.py:45 |
| `public.companies` | (нет ORM-модели; миграция 029/027) | ❌ — это **реквизиты агентства** (ИНН/КПП/ОГРН/банк), не орг-структура | production, 1 строка | `\d companies`; 029_ledger_schema.py |
| `compliance.organization_profiles` | `backend/compliance/.../tables.py` | `organization_id` = PK | production (B4 API), **0 строк в проде** | `SELECT count(*)` = 0 |

**Вывод F1:** user↔org relation **не существует ни под каким именем** — ни одна таблица
(users/roles/clients/deal_participants/communications/tasks/notifications/companies) не имеет
`organization_id` кроме `deals.organization_id` (nullable) и `compliance.organization_profiles` (сам org).
B5.4 blocker B1 подтверждён на HEAD `ed62d30` (тот же факт, что и на e6917df).

---

## 2. Ответы на audit-вопросы (с evidence)

| Вопрос | Ответ | Evidence |
|--------|-------|----------|
| Есть ли user↔org relation под другим именем? | **Нет.** Ни таблицы, ни модели, ни сервиса. | grep `organization_id` по `backend/models/` → только deal.py:35 |
| Users в нескольких org? | Концепции org у users нет вообще. | user.py:13–28 |
| Clients — auth identities или domain parties? | **Доменные стороны** (buyer/seller/lead), `created_by` nullable, без password_hash. Auth identity = только users. | client.py:16–27 |
| Roles глобальные/org-scoped/unscoped? | **Глобальные** (8 шт., все `is_system=true`), `name` UNIQUE, permissions JSONB. Орг-scope отсутствует. | role.py; `SELECT name, is_system FROM roles` |
| `deals.created_by` всегда валидный user? | **Да** — FK `users.id` NOT NULL, orphans = 0 в проде. Но не гарантирует членство в org сделки (может быть system user). | deal.py:34; SQL orphan check = 0 |
| User deletion/deactivation? | Soft delete (`deleted_at`) + `status` String(20) default 'active'. **Нет lifecycle-сервиса**: `UserService` = get/list/create/authenticate_telegram, метода deactivate/delete нет. | user.py:28; services/user.py:16–33 |
| Org deletion/archival? | Есть: `OrganizationProfileService.archive()` (status `active`/`archived`, `archived_at`, `OrganizationArchivedError`). Hard delete нет. | compliance/application/services.py:120; enums.py:59–67 |
| Auth может определить org? | **Нет.** JWT payload = `{sub, email, role(role_id), exp}` — org-claim нет. `get_current_user` — **stub** (возвращает ctx.user_id или `"stub-user-id"`, JWT не декодирует). | routes/auth.py:36–43; api/dependencies.py:35–50 |
| API принимают org context? | Частично: deals — опциональный фильтр `organization_id`; org API (`/organizations`) — без org-scope и **без auth-зависимости**; users/roles — без org. | deals.py:70,187; organizations_v2.py:189–256 |
| Код инферит membership небезопасно? | Инференции **нет** (данных нет). Небезопасно другое: **recipient-резолвинг захардкожен** на SYSTEM_USER_ID (3 B5 consumer'а); role-pool без membership был бы unscoped (риск B5 R2). | sla_breach_consumer.py:89, compliance_check_consumer.py:90, checkpoint_reminder_consumer.py:95 |
| SYSTEM_USER_ID в БД и как создан? | **Есть** (`5055acf6-…` = первый из 6 demo-users, «Иван Иванов» user0@realtor.ru, role admin, status active). Создан **bulk-сидом 2026-06-11 13:06:54+03** напрямую в БД — **ни миграция, ни seed-скрипт репозитория его не создают** (grep по migrations/scripts → 0). Ничем не отличается от прочих demo-users. | SQL `SELECT … FROM users`; grep 0 hits |
| Какие таблицы/события/сервисы потребляют membership? | **Никаких** — потребление отсутствует. Будущие потребители: Automation (assignment, role-pool), Notification recipient resolution, org-scoped query-слой. | — |

---

## 3. Классификация identity/org-механизмов

| Механизм | Классификация | Обоснование |
|----------|---------------|-------------|
| `users` + `roles` (глобальные) | **production (partial)** | CRUD и telegram-auth работают; НО org-scope, lifecycle, деактивация отсутствуют → для org membership непригодны как есть |
| `get_current_user` | **stub** | dependencies.py:35–50 — не auth. НЕ считать production auth (явное требование задачи) |
| JWT issue (`POST /login`) | **production (partial)** | Реальный login (sha256-хэш пароля, direct asyncpg), НО: нет org-claim, нет refresh, JWT-verify в `get_current_user` не подключён |
| `clients` | **production** (доменные стороны) | Не auth-identity; membership к ним не относится |
| `deals.organization_id` | **production (partial)** | Колонка есть, nullable; в проде **3/3 сделки org-less** → org-scope по join недоказуем (B5 F3) |
| `compliance.organization_profiles` | **production (partial)** | API и модель живые (B4), **0 строк в проде**; Known Baseline Issue (B5.0 G10) |
| `companies` | **production** | Реквизиты агентства (1 строка); не орг-контекст |
| `notifications` | **production (partial)** | Без org-колонки; recipient = hardcoded system user (B5.0 G3) |
| `SYSTEM_USER_ID` seed | **migration-only? нет — manual-only** | UUID в config.py:77; строка в БД есть, но **без seed-миграции и без seed-скрипта** |
| Automation (`backend/services/automation/`) | **proposal-only** | На master `ed62d30` каталога НЕТ (существует только на B5-ветке как план) |
| `organization_members` / membership | **proposal-only** | Не существует нигде (B5.4 «вариант B» — план) |

---

## 4. Кто пишет / читает ключевые таблицы (для future membership)

| Таблица | Писатели (production) | Потребители (production) |
|---------|----------------------|--------------------------|
| `users` | seed (manual 2026-06-11), `POST /api/v1/users` (UserService), telegram auth (reads) | deals.created_by, communications, tasks, notifications.user_id (FK) |
| `roles` | seed | users.role_id (FK); **0 production-импортов** Role-модели кроме models/__init__.py |
| `notifications` | 3 B5 consumer'а (sla.breached, compliance.*, checkpoint.completed) — user_id = 5055acf6 hardcoded | `GET /pending`, `POST /{id}/delivered\|read` (routes/notifications.py) |
| `deals` | DealApplicationService (system_user fallback), promote_to_deal (SYSTEM_USER_ID) | lifecycle, knowledge, compliance, automation (будущий) |

---

## 5. Итог для ADR-054

1. **Membership — зелёное поле**: существующие Identity/Access-механизмы не дают ни org-scope,
   ни lifecycle, ни ролей уровня org. Ничего переиспользовать нельзя без искажения ownership/scope.
2. **`roles` (глобальные) НЕ переиспользовать** для org-ролей: ownership (глобальный seed) и scope
   (без org) не совпадают → org role codes — отдельный механизм (v1: code-level registry).
3. **Auth — stub**: до стабилизации identity (JWT verify + org-claim) mutating API членства
   не открывать; внутренние контракты (порты) — можно.
4. **SYSTEM_USER_ID — явная system-actor политика**, а не «член всех org»: строка существует,
   но членство в org не имеет; system-actions bypass membership validation с аудитом.
5. **Орг-less состояние прода** (0 org, 3/3 org-less deals) — v1 membership работает вхолостую
   до появления org и сделок с org; деградация B5 deal-scoped provider сохраняется.
