# WO: авторизация контрольной плоскости `/control/*`

Статус: **APPROVED Owner (D-3.1, 2026-12-05). Не начат.** До выполнения `/control/*` —
release blocker P0B (F-4). SQL `098`…`101` этим WO не меняются; accounting-права не
расширяются.

## 1. Проблема (измерено)

| Факт | Файл |
|---|---|
| Все 7 маршрутов смонтированы без единой зависимости аутентификации | `backend/accounting/control/routes.py:16-167` |
| `execute_action` берёт `actor_id` и `actor_role` из тела (дефолт `system_operator`) — любой может назваться оператором | `backend/accounting/control/routes.py:98-122` |
| `approve_action` берёт `approved_by` и `role` из тела, дефолт роли — **`admin`** (самовыдача админа) | `backend/accounting/control/routes.py:124-149` |
| Запросы идут через привилегированный пул бухгалтерии | `from backend.accounting.db.pool import get_pool` |
| Читает `accounting.system_state`, пишет `accounting.control_action` | `backend/accounting/control/routes.py:25-31, 98-149` |

Маршруты: `GET /control/state`, `GET /control/actions`, `GET /control/actions/{id}`,
`POST /control/actions/execute`, `POST /control/actions/{id}/approve`,
`POST /control/metrics`, `GET /control/metrics`.

Порядок подключения доказан: `backend/api/router.py:77`.

## 2. Threat model (STRIDE, по этому WO)

| Угроза | Сценарий | Контроль |
|---|---|---|
| Spoofing | `actor_role: "admin"` в теле | actor и роль только из проверенного контекста |
| Elevation | `viewer` вызывает `execute` | серверная проверка полномочия на действие |
| Repudiation | `approved_by` подставлен клиентом | `approved_by` = `sub` токена; аудит в той же транзакции |
| Disclosure | `GET /state` без токена раскрывает подсистемы | `401` на всех маршрутах |
| Tampering | подмена `action_id` (IDOR) | проверка, что действие доступно actor (tenant/роль) |
| DoS | `POST /metrics` без ограничений | аутентификация + rate limit на write |

Активы: `accounting.control_action` (история действий), `accounting.system_state`,
`audit.audit_records`. Границы: HTTP → auth middleware → серверная роль → БД.

## 3. Целевой дизайн

1. **Аутентификация.** Все маршруты зависят от `get_current_user_or_403` (существующая
   зависимость проекта). `GET /control/*` — аутентифицированный пользователь;
   `POST /control/*` — аутентифицированный пользователь с полномочием.
2. **Actor.** `actor_id` = `user_id` из проверенного контекста (`TenantContext`), никогда
   из тела. Поля `actor_id`, `actor_role`, `approved_by`, `role` в теле:
   **отклоняются `400 CLIENT_SUPPLIED_IDENTITY`** (fail-closed, чтобы клиент не считал,
   что они работают), либо, если потребуется совместимость, игнорируются и логируются —
   решение по умолчанию: отклонять.
3. **Роль.** Читается серверно из `public.organization_members.role_code` в тенанте
   сессии (тот же источник, что в ADR-059); claims не авторизуют.
4. **Полномочие на действие.** Таблица `CONTROL_ACTION_PERMISSIONS` в модуле:
   `read` → `{admin, manager}`, `execute` → `{admin}`, `approve` → `{admin}`,
   `metrics:write` → `{admin}`, `metrics:read` → `{admin, manager, viewer}`. Неизвестное
   действие/роль → отказ (fail-closed).
5. **IDOR.** `GET /actions/{id}` и `approve` проверяют принадлежность действия тенанту
   сессии; чужое — `404`.
6. **Аудит.** Каждое `execute`/`approve` пишет `audit.audit_records` в той же транзакции:
   actor, роль, действие, target, old/new. Без строки аудита транзакция не коммитится.
7. **Approval.** `approve` не может одобрить действие, инициированное тем же
   пользователем (separation of duties), если политика требует двух лиц; значение
   фиксируется в settings, не хардкодом (CONVENTIONS: всё tunable — в `public.system_settings`).

## 4. Объём работ

| # | Работа | Файл |
|---|---|---|
| 1 | Зависимости аутентификации на уровне роутера | `backend/accounting/control/routes.py` |
| 2 | Серверный actor/роль + матрица полномочий | новый `backend/accounting/control/authz.py` |
| 3 | Отклонение клиентских identity-полей | `routes.py` (валидация тела) |
| 4 | Проверка тенанта для `{action_id}` | `routes.py` + репозиторий |
| 5 | Аудит в той же транзакции | `routes.py` / сервис |
| 6 | Тесты A28–A32 | `tests/integration/app/test_control_plane_authz.py` |

Вне объёма: перенос самой контрольной плоскости в admin-plane definer-функции (P-B),
изменение схемы `accounting`, права runtime.

## 5. Acceptance (A28–A32, контракт §14.3 основного WO)

| ID | Проверка |
|---|---|
| A28 | без токена любой из 7 маршрутов → `401`, данных нет |
| A29 | `viewer` + `actor_role: admin` в теле → `400 CLIENT_SUPPLIED_IDENTITY`, затем `403` при корректном теле |
| A30 | `admin` → actor = `sub` токена; в аудите `sub`, не тело |
| A31 | `approve` → `approved_by` = `sub`; чужое значение из тела отклонено |
| A32 | успешное действие → ровно одна строка аудита в той же транзакции |

Дополнительно: A33 — `GET /control/actions/{id}` чужого тенанта → `404`; A34 —
неизвестный `action_type` → `400`; A35 — `POST /control/metrics` `viewer` → `403`.

## 6. Порядок и откат

1. Тесты A28–A35 пишутся первыми и падают (сегодня `/control/*` отдаёт данные без токена).
2. Минимальный фикс: auth-зависимость + actor из контекста; затем матрица полномочий;
   затем аудит и SoD.
3. Откат — feature flag `control_plane_enabled=false`: роутер отвечает `503`, а не
   открывает доступ (fail-closed), плюс revert коммита.
4. Готовность: A28–A35 зелёные, `GET /state` без токена `401`, ни одного чтения
   identity-полей из тела (grep по файлу пуст).

## 7. Критерии остановки

- Любой маршрут `/control/*` без `Depends(get_current_user_or_403)` — FAIL.
- `actor_role`/`approved_by`/`role` читаются из `body` — FAIL.
- Успешное действие без строки `audit.audit_records` — FAIL.
- Роль берётся из JWT claims — FAIL.
