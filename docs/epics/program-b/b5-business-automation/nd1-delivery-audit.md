---
title: "B5 ND1 — Notification Delivery Audit: Model/Runtime Contracts, Architecture Decisions"
status: Final (runtime CLOSED, provider production adapter CLOSED — GAP-3A; controlled validation PENDING — GAP-3B; tracker §ND5, rollout-plan ЧАСТЬ 6)
date: 2026-08-07
author: RealtorOS Architecture (B5 ND1a)
context: Program B — B5 Business Automation, feature/b5-business-automation
based_on:
  - docs/architecture/b5-automation-freeze.md (N1–N5, I16–I31, §11/§12)
  - docs/epics/program-b/b5-business-automation/s7-notification.md (D1–D7, §12 delivery contract)
  - docs/epics/program-b/b5-business-automation/implementation-plan.md (§14/§15/§17)
  - backend/services/automation/ports.py, observability.py, errors.py
  - backend/infrastructure/automation/notification_gateway.py, composition.py
  - backend/models/notification.py, migrations 003/016/052/056, live PG schema (head 056)
---

# B5 ND1 — Notification Delivery Audit + Model/Runtime Contracts

> **Historical record.** Any `alembic upgrade head` step below is historical context, not a supported install step — see `backend/migrations/README`.

> **Подзадача ND1 (1/5).** Pre-flight delivery-runtime audit + архитектурные решения +
> документация. Код/миграции/модели НЕ пишутся здесь (ND2+). Результат — этот
> документ: классификация существующей notification-инфраструктуры, ownership
> boundary, architecture decision (A/B/C), migration decision (056→057), provider
> contract (Protocol, НЕ реализация), provider scope, recipient/template контракты,
> delivery lifecycle + retry classification, events/audit/observability, feature
> flags, legacy path, cancellation/receipts.

> **Состояние на входе (verified):** HEAD `f3fd3b4`, working tree clean, DB head
> **056_notification_request_fields** (один head, веток нет), automation unit suite
> **838 passed** (`pytest backend/tests/unit/automation -q -o asyncio_mode=auto`),
> full baseline 917 (по tracker S7d). S7 закрыт: durable NotificationRequest
> (миграция 056, `SQLAlchemyNotificationGateway`, 0 test doubles), delivery runtime
> OPEN/deferred (D3).

---

## 0. Executive summary — решения ND1

| # | Решение | Вердикт |
|---|---------|---------|
| A1 | Architecture model (A/B/C) | **B — child table `notification_delivery_attempts`** (Notification-owned, public schema, НЕ automation) |
| A2 | Migration 056→057 | **057 НУЖНА** (ND2+): additive, Notification-owned, минимальные parent-колонки + child-таблица + partial index; 052/056 не трогаются; round-trip 056→057→056 |
| A3 | Provider abstraction | **Контракт фиксируется**: `NotificationProvider` Protocol (`send(message, context) -> ProviderResult`); provider-специфичные response-объекты НЕ покидают адаптер |
| A4 | Provider scope | **Провайдеров в репо НЕТ** (0 email/SMTP/push кода, 0 SMTP-кредов в config) → runtime + interface + non-production stub/test adapter; **production delivery gate OPEN** (G6/G7) |
| A5 | Receipt semantics | Async receipts/webhooks **НЕ доступны** → стоп на `sent`/accepted; `delivered` только при sync-подтверждении; **НЕ фейкать** |
| A6 | Retry ownership | Delivery retry — **Notification domain** (max attempts, backoff, next_attempt_at, terminal после exhaustion); **ОТДЕЛЬНО от S6** (S6 — execution retry триггера) |
| A7 | Recipient/templates | Канон: `user_id` → contact reader → email/phone; membership через `OrganizationMembershipReader`; template ownership — Notification; allowlist; missing template = permanent config failure |
| A8 | Events v1 | `notification.requested/claimed/sent/delivered/retry_scheduled/permanently_failed/cancelled` — только supported; через outbox (I10) |
| A9 | Feature flags | `notification_delivery_enabled`, `claiming_enabled`, `recovery_enabled` — default **false**; rollback = disable; no dual provider send |
| A10 | Legacy path | Legacy sync delivery **НЕ существует** (E11 read-back — единственный legacy-контур); routing по provenance (`dedup_key`/`source_aggregate_type`); no dual send |

---

## 1. Pre-flight notification delivery runtime audit

### 1.1 `notifications` table / model (live schema, head 056)

| Колонка | Тип | Nullable | Комментарий |
|---------|-----|:--------:|-------------|
| `id` | uuid | no | PK, `gen_random_uuid()` (003) |
| `user_id` | uuid | **yes** (056 drop NOT NULL) | FK `users.id` ON DELETE CASCADE; NULL = «получатель не разрешён» (N3) |
| `notification_type` | varchar(50) | no | (003) |
| `title` | varchar(255) | no | (003); gateway пишет `title or ""` |
| `body` | text | yes | (003) |
| `payload` | jsonb | yes | (003); org у legacy-писателей живёт в payload |
| `status` | varchar(20) | no | default `'pending'`, **CHECK НЕТ** (003); канонический набор: `pending → delivered / read` (legacy) |
| `sent_at` | timestamptz | yes | (003); **перегружен**: legacy `mark_delivered` пишет сюда время «доставлено» |
| `read_at` | timestamptz | yes | (003) |
| `created_at` | timestamptz | no | `now()` (003) |
| `deleted_at` | timestamptz | yes | soft-delete (016), **не в модели** |
| `organization_id` | uuid | yes | **аддитивно, 052**; FK → `compliance.organization_profiles` SET NULL; index |
| `dedup_key` | varchar(255) | yes | **056**; partial UNIQUE backstop (N4); gateway хранит org-namespaced ключ |
| `source_aggregate_type/id` | varchar(50)/uuid | yes | **056**; provenance (S7) |
| `deal_id`/`task_id`/`workflow_id` | uuid | yes | **056**; source refs, БЕЗ FK (workflow_id reserved, W1) |
| `template_key` | varchar(100) | yes | **056**; delivery-template hint (registry НЕТ) |
| `causation_id`/`correlation_id` | varchar(255) | yes | **056**; I4 traceability |
| `requested_at` | timestamptz | yes | **056**; I18 (UTC); legacy rows NULL |

Индексы: `pkey`, `ix_notifications_organization_id`, `ix_notifications_status`,
`ix_notifications_user_id`, `ix_notifications_user_status`,
`uq_notifications_dedup_key` (partial), `ix_notifications_organization_status` (056).

**Delivery-статусы/колонки:** только `status` + `sent_at` + `read_at` (legacy
read-back). **`delivery_attempts` таблицы НЕТ** (grep по migrations/models → 0 hits).
`delivered_at`, `next_attempt_at`, `failure_classification`, `claim_*` — отсутствуют
(сознательно, S7 §3.3 → deferred до delivery-контракта; ND1 — этот контракт).

### 1.2 Provider abstraction

| Проверка | Результат |
|----------|-----------|
| Provider interface | **НЕТ**. `NotificationGateway` (ports.py:238) — command-only `create_request`; delivery-порта не существует |
| Email/SMS/push реализации | **НЕТ**. `grep smtp/send_email/smtplib` в project-коде → **0 совпадений** (все hits — `.venv` third-party) |
| SMTP creds в config | **НЕТ**. `config.py` не содержит SMTP/mail-настроек; `.env` SMTP-ключей нет |
| Legacy NotificationService «send» | **НЕТ**. `notification_service.py` — только `get_pending`/`mark_delivered`/`mark_read` (read-back, не доставка) |

### 1.3 Delivery worker / poller

| Проверка | Результат |
|----------|-----------|
| Delivery worker | **НЕТ**. `get_pending` вызывается ТОЛЬКО из notifications API (E11); отдельного delivery-воркера/скана нет |
| APScheduler delivery job | **НЕТ**. Scheduler ядро есть, но notification-delivery job не запланирован; SystemJob API — единственный планировщик; system schedule `sla_overdue_scan` (P6b) — SLA, не delivery |
| E11 read-back контур | **production, legacy**: `GET /pending`, `POST /{id}/delivered`, `POST /{id}/read` (api/routes/notifications.py) — внешний агент поллит и ack'ает; это read-back, не доставка |

### 1.4 Retry code

| Код | Классификация | Что делает |
|-----|---------------|------------|
| `domain/retry_policy.py` + `domain/failure.py` | **production (S6)** | `RetryPolicy` value object: max_attempts=3, backoff 60→300→900 (×5), cap 900, jitter, `RETRYABLE_FAILURE_CLASSIFICATIONS` allowlist; детерминированный next_retry_at. **Execution-retry триггеров/переходов, НЕ delivery** |
| `FailureClassification` (failure.py:35) | **production (S6)** | 11 классов: transient_database/dependency, timeout, rate_limited, concurrency_conflict (retryable); invalid_payload, invariant_violation, missing_source, organization_mismatch, unauthorized_or_ineligible, permanent_dependency_rejection, unknown (permanent) |
| `automation_job_executions` (055) | **production (S6)** | claim-протокол: claim_token (UNIQUE), claimed_by, claimed_at, claim_expires_at, next_attempt_at, failure_classification, error_summary — **образец паттерна для delivery-attempt child table (решение B)** |

### 1.5 Provider idempotency

- **НЕТ** provider-level idempotency (провайдеров нет).
- Request-level dedup — **production (N4)**: `dedup_key` org-namespaced + partial
  UNIQUE (056) + lookup-first + SAVEPOINT race-guard (`SQLAlchemyNotificationGateway`).
- Для будущего runtime: `provider idempotency key` — часть `ProviderMessage`
  (см. §5) — провайдер-уровневый идемпотентный ключ, детерминированный от
  request/attempt (НЕ UUID случайный).

### 1.6 Notification templates

| Проверка | Результат |
|----------|-----------|
| Template система | **НЕТ** registry/рендеринга/локалей; `template_key` — только hint-колонка (056) |
| Рендеринг | НЕТ кода рендеринга; legacy писатели пишут title/body напрямую |
| Вывод | Template ownership — **Notification domain (контракт, §7.3)**; НЕ в Automation |

### 1.7 Recipient-address resolution

| Проверка | Результат |
|----------|-----------|
| Contact reader (user_id → email/phone) | **НЕТ** порта/реализации. `users.email`/`users.phone` (models/user.py:19-20) существуют, но читателя адресов нет |
| Membership reader | **production, partial (G0-B)**: `OrganizationMembershipReader` (organization/ports.py:56) — `is_active_member`/`get_membership`/`list_active_members`/`list_members_by_role`/`validate_member`; gateway wire'ит его defense-in-depth backstop'ом (G0-B pass-through: capability not live → skip) |
| Org membership источник | **БЛОКЕР B1** (freeze O5): таблицы user↔org нет; v1 — deal-scoped resolution; ADR-054 Draft |
| Resolution момент | **при создании request'а** (S2/N3), НЕ при доставке; S3/S4 передают разрешённый `user_id`; gateway не резолвит (S7 §5) |

### 1.8 Notification event contracts

| Контракт | Статус | Детали |
|----------|--------|--------|
| `reminder.sent` / `escalation.triggered` / `task.*` | **production** (contracts.py, outbox, I10) | automation-агрегаты эмитят в `event_outbox` в tx действия; `ReminderSentEvent` несёт `channel: str \| None`, `recipient_user_id`, `sent_at` |
| `notification.requested.v1` | **production (S7c)** | эмитится gateway при persist; физически `status='pending'` (S7 §12.1) |
| `notification.sent/delivered/retryable_failed/permanently_failed.v1` | **contract-only (S7 §12.1)** | vocabulary зафиксирован; эмиттер — будущий delivery worker |
| `notification.delivered` / `notification.failed` (event-contracts.md §2.9/2.10) | **proposal-only, dead reference** | ссылаются на `backend/services/automation/notification/notification_service.py` — **файла НЕ существует**; payload содержит raw `recipient_email` (нарушение privacy-правила ND1 §9) |

### 1.9 Legacy synchronous delivery path

| Проверка | Результат |
|----------|-----------|
| Прямой send (sync) | **НЕТ**. Ни одного вызова доставки в project-коде |
| `ManagementNotificationService` (executive_services.py) | **stub/dead** — fake-данные, в БД не пишет |
| Legacy «доставка» = E11 read-back | **production, legacy**: внешний агент поллит `GET /pending` + ack `delivered`/`read`; это НЕ send, но это единственный delivery-контур сегодня |

### 1.10 Production config / secrets

| Проверка | Результат |
|----------|-----------|
| SMTP creds | **НЕТ** в `config.py` / `.env` |
| Notification flags (config.py:92-93) | `AUTOMATION_NOTIFICATION_DISPATCH_ENABLED` (automation.notify, default False) — N1 writer activity; `AUTOMATION_NOTIFICATION_REQUESTS_ENABLED` (automation.notification-requests, default False) — production gateway; OFF = `NotificationRequestsDisabled` (explicit, no silent drop) |

### 1.11 Классификация артефактов

| Категория | Состав |
|-----------|--------|
| **production** | `SQLAlchemyNotificationGateway` + `SQLAlchemyNotificationRequestReader` (S7, 0 test doubles, wired в composition); `domain/retry_policy.py` + `failure.py` (S6); `OrganizationMembershipReader` (G0-B); outbox-эмиттеры `reminder.sent`/`escalation.triggered`; 3 legacy consumer'а (hardcoded recipient → S8); `NotificationService/Repository/API` (E11 read-back, legacy platform) |
| **partial** | `NotificationRequest` DTO + `NotificationGateway` Protocol (frozen); `template_key` hint без registry; `channel` в `ReminderSentEvent` без runtime |
| **legacy** | E11 read-back контур; `status` `pending/delivered/read`; `sent_at` перегружен (mark_delivered) |
| **stub/dead** | `ManagementNotificationService` (fake, не пишет) |
| **proposal-only** | ownership-matrix EmailAdapter/PushAdapter/WebhookAdapter; event-contracts.md `notification.delivered/failed` (файл-источник не существует) |
| **test-only** | `test_delivery_contract.py` (5 тестов, S7c); test-only `notification_requests` DDL (S3 integration) |

**Ключевой вывод:** доставки как runtime **не существует** — есть durable request
writer (production), read-back контур (legacy) и зафиксированный vocabulary (S7
§12.1). ND1 проектирует runtime-контракт, не дублируя ни одну из существующих
частей.

---

## 2. Delivery ownership (зафиксировано)

### 2.1 Notification runtime (delivery contract, B5.6+/ND2+) владеет

| Владение | Деталь |
|----------|--------|
| Channel selection | выбор канала (email/sms/push) из доступных провайдеров; каноничен в runtime, НЕ в Automation |
| Destination resolution | `user_id` → approved contact boundary (contact reader, §7.1) — ТОЛЬКО через approved контракт, никакого прямого доступа Automation к адресам |
| Provider invocation | вызов провайдера, provider-специфичные адаптеры |
| Delivery attempt lifecycle | claim → sending → sent/delivered → retry/permanent (child table, §3) |
| Retry classification | retryable/permanent/policy — классификация failure (§8.3) |
| Provider retry/backoff | max attempts, экспоненциальный backoff, jitter, `next_attempt_at` — **ОТДЕЛЬНО от S6** |
| Delivery status | `status/sent_at/delivered_at/read_at` (read-back сохраняется) |
| Provider response metadata | `provider_message_id`, sanitized provider metadata (в attempt-строке) |
| Terminal failure | `permanently_failed` + событие + audit (permanent rejection → terminal, без S6 DLQ) |

### 2.2 Automation владеет ТОЛЬКО durable request intent

- решение о необходимости уведомления, org scope (I5/I17), recipient intent
  (`user_id` на момент создания, N3), provenance, template hint, dedup key,
  causation/correlation (S7 §2.2 — без изменений).
- **После durable accept (`create_request` в tx действия) Automation НЕ ретраится
  из-за provider failure**: reminder уже SENT (CAS), повторный send — стабильный
  no-op; delivery retry живёт в Notification domain; provider retry НЕ создаёт
  второй request (N4 + UNIQUE backstop).
- Automation НЕ: шлёт email/SMS, выбирает credentials, пишет provider payloads,
  hardcode'ит адреса, мутирует delivery status (S7 §2.3 — без изменений).

---

## 3. Delivery architecture decision (A/B/C) — РЕШЕНИЕ: **B**

### 3.1 Варианты

| Вариант | Описание |
|---------|----------|
| **A** | расширить строку `notifications` claim/attempt-полями (claim_token, attempt_count, next_attempt_at, provider_message_id, ... инлайн) |
| **B** | **child table `notification_delivery_attempts`** (одна строка на attempt) + минимальные delivery-колонки на parent |
| **C** | существующая каноническая delivery-таблица уже есть |

### 3.2 Evidence

| Факт | Источник |
|------|----------|
| Канонической delivery-таблицы **НЕТ** → C отклонён | grep migrations/models: 0 hits `delivery_attempts`/`notification_delivery` |
| Freeze N1: «Automation создаёт notification request (строка `notifications`), НЕ владеет delivery-каналами» — request-строка = `notifications`, delivery-состояние = вне Automation | freeze §11, §2.2 |
| S7 §3.3: delivery-attempt state (`next_attempt_at`, `failure_classification`, `delivered_at/failed_at`) **сознательно deferred** до delivery-контракта — «не дублировать delivery-attempt state», владельца не было. ND1 — появление владельца (Notification runtime) | s7-notification.md §3.3 |
| S7 §12.2: delivery-scan определён на `notifications` (org-scoped, `status='pending'`, ORDER BY requested_at) — parent остаётся сканируемой строкой | s7-notification.md §12.2 |
| E11 read-back живёт на `notifications` — parent — единая точка статуса | api/routes/notifications.py |
| **Прецедент паттерна**: `automation_job_executions` (055) — claim_token UNIQUE, claimed_by/at, claim_expires_at, next_attempt_at, failure_classification, error_summary, status lifecycle | миграция 055, domain/execution.py |

### 3.3 Почему B (а не A)

1. **Write contention / row bloat**: delivery attempts — high-churn (claim + N
   попыток + provider metadata). Инлайн в `notifications` раздул бы строку,
   которую legacy-писатели (3 consumer'а) и E11 читают/пишут; claim-UPDATE
   конкурировал бы с read-back.
2. **История попыток**: audit/retry-анализ (паттерн R5 «полная история попыток»)
   требует одной строки на attempt; A хранит только последнюю попытку.
3. **Идемпотентность attempt**: `UNIQUE(notification_id, attempt_number)` —
   CAS-безопасное создание попытки, зеркало `UNIQUE(job_key, attempt)` (ID2).
4. **Parent остаётся durable request**: единая точка правды намерения +
   минимальный delivery-статус; сканируемый предикат S7 §12.2 не меняется.
5. **Не Automation-owned**: таблица в public schema рядом с `notifications`
   (владелец — Notification runtime), НЕ в schema `automation`, НЕ пишется
   Automation-кодом (N1). `automation_job_executions` остаётся execution-retry
   (S6) — разные концерны, не дублируются.

**Parent-колонки (минимальные, additive, nullable):** `next_attempt_at`
(due-scan), `delivered_at` (sync-confirmation; `sent_at` остаётся «provider
accepted» для worker-строк, legacy `mark_delivered` не меняется), `failure_classification` +
`last_error` (sanitized, mirror последнего attempt — операционная видимость,
паттерн 055). **НЕ добавлять на parent:** claim_* (claim — per-attempt),
attempt_count (производное от child), provider_message_id (per-attempt, последний
— через join).

---

## 4. Migration decision (056 → 057) — РЕШЕНИЕ: **057 НУЖНА**

### 4.1 Состав 057 (additive, Notification-owned; пишется в ND2+)

**Parent `notifications` (additive, nullable, legacy-совместимо):**

| # | Изменение | Тип | Обоснование |
|---|-----------|-----|-------------|
| 1 | `next_attempt_at TIMESTAMPTZ NULL` | additive | due-delivery scan (pending = due now; retryable_failed = due при `next_attempt_at <= now`); S7 §12.2 предикат расширяется |
| 2 | `delivered_at TIMESTAMPTZ NULL` | additive | подтверждённая доставка (sync); legacy-строки NULL; `sent_at` НЕ переиспользуется (перегружен legacy) |
| 3 | `failure_classification VARCHAR(40) NULL`, `last_error VARCHAR(500) NULL` | additive | mirror последнего attempt (sanitized, паттерн 055 `error_summary`); ops-видимость без join |
| 4 | partial index `ix_notifications_due_delivery ON notifications(organization_id, next_attempt_at) WHERE status IN ('pending','retryable_failed')` | backstop | due-delivery scan; legacy rows (status вне набора) невидимы |
| 5 | status vocabulary расширяется (БЕЗ CHECK, как сейчас): `pending` (requested), `sent`, `delivered`, `retryable_failed`, `permanently_failed`, `cancelled`, `read` | documentation | varchar(20) вмещает; legacy значения сохранены; E11 `GET /pending` не затронут |

**Child table `notification_delivery_attempts` (public schema, НЕ automation):**

| Колонка | Тип | Комментарий |
|---------|-----|-------------|
| `id` | uuid PK | `gen_random_uuid()` |
| `notification_id` | uuid NOT NULL | FK → `notifications.id` ON DELETE CASCADE |
| `organization_id` | uuid NULL | mirror parent (снимок; org-scoped scans, I28); legacy non-org rows не доставляются worker'ом |
| `attempt_number` | int NOT NULL | 1-based; **UNIQUE(notification_id, attempt_number)** — идемпотентный claim |
| `status` | varchar(20) NOT NULL | CLAIMED / SENDING / SENT / DELIVERED / RETRYABLE_FAILED / PERMANENTLY_FAILED / CANCELLED |
| `claim_token` | varchar(36) NULL | + partial UNIQUE WHERE NOT NULL (паттерн 055) |
| `claimed_by` | varchar(64) NULL | worker id |
| `claimed_at` / `claim_expires_at` | timestamptz NULL | lease; recovery — истёкший claim пере-claim (S5c паттерн) |
| `provider_type` | varchar(30) NULL | email/sms/push — тип провайдера |
| `provider_message_id` | varchar(255) NULL | идемпотентный ключ/сообщение провайдера (safe) |
| `failure_classification` | varchar(40) NULL | класс §8.3 |
| `error_code` / `error_summary` | varchar(64)/varchar(500) NULL | sanitized (паттерн `sanitize_error_summary`, failure.py) |
| `started_at` / `sent_at` / `delivered_at` / `completed_at` | timestamptz NULL | I18 UTC |
| `created_at` | timestamptz NOT NULL | `now()` |
| Индексы | `(notification_id)`, partial `(status) WHERE status IN ('CLAIMED','SENDING')` (recovery scan), partial `(claim_expires_at) WHERE claim_token IS NOT NULL` | |

**НЕ добавлять в 057:** `recipient_type` (N3 — v1 единственная форма `user_id`),
`delivery_channel` на parent (канал — per-attempt, `provider_type`), `attempt_count`
на parent (производное), status CHECK (канонический набор документируется,
CHECK — при введении enum'а отдельно, legacy-писатели не ломаются), `created_by`
(provenance уже: source_aggregate_* + causation/correlation + audit).

### 4.2 Требования к ND2 (проверка миграции)

- additive/minimal; **052/056 не трогаются**; idempotent-guards (паттерн 044/048/052);
- `alembic upgrade head` → 057 на реальном PG, `downgrade -1` → 056, снова upgrade
  (round-trip); downgrade: drop child table + parent колонки + partial index
  (guarded: только если child пуст/нет worker-строк — иначе documented data-loss caveat);
- совместимость: 3 legacy consumer'а + NotificationService + E11 пишут/читают
  только pre-057 колонки — additive nullable не ломает;
- legacy rows: `next_attempt_at`/`delivered_at`/`failure_classification` = NULL;
  due-index partial не видит legacy (`status` вне набора);
- после 057: `SELECT count(*) FROM notification_delivery_attempts` = 0;
- **real PG enforcement**: FK, UNIQUE(notification_id, attempt_number), partial
  UNIQUE claim_token, partial due-index — не SQLite-only.

---

## 5. Provider abstraction (контракт, НЕ реализация)

```python
# backend/services/automation/... — НЕТ: это Notification domain, новый модуль
# (например backend/services/notifications/delivery/ports.py, ND2+). Ниже — контракт.

@dataclass(frozen=True, slots=True)
class ProviderMessage:
    """Что runtime отправляет провайдеру. НЕ содержит raw-секретов."""
    notification_id: UUID
    channel: str                      # 'email' | 'sms' | 'push' (v1 allowlist)
    destination: str                  # разрешённый адрес (email/phone), резолвнут через contact boundary
    subject: str | None               # template output (заголовок)
    body: str                         # rendered payload
    provider_idempotency_key: str     # детерминированный: {notification_id}:{attempt_number}
    metadata: dict                    # template_key, notification_type, org (для провайдер-логов), attempt

@dataclass(frozen=True, slots=True)
class DeliveryContext:
    """Контекст попытки доставки."""
    notification_id: UUID
    organization_id: UUID | None
    attempt_number: int
    correlation_id: str | None
    causation_id: str | None
    template_key: str | None

@dataclass(frozen=True, slots=True)
class ProviderResult:
    """Единый результат — provider-специфичные объекты НЕ покидают адаптер."""
    accepted: bool                     # провайдер принял (durable ack)
    sent: bool                         # sync-semantics: отправлено (SMTP 250 и т.п.)
    delivered: bool = False            # sync-подтверждение получателю (если провайдер умеет; иначе False)
    retryable_failure: bool = False
    permanent_failure: bool = False
    failure_classification: str | None = None   # §8.3 vocabulary
    error_code: str | None = None      # sanitized
    error_summary: str | None = None   # sanitized (НЕ raw-ответы, НЕ адреса-контент)
    provider_message_id: str | None = None     # safe (идемпотентный ключ/ID)

class NotificationProvider(Protocol):
    async def send(self, message: ProviderMessage,
                   context: DeliveryContext) -> ProviderResult: ...
```

Инварианты контракта:

- **ProviderResult — единственная граница**; исключения провайдера адаптер
  транслирует в `retryable_failure`/`permanent_failure` (НИКОГДА не пробрасывает
  provider-specific типы наружу);
- `provider_idempotency_key` детерминирован (повторный вызов той же попытки →
  тот же ключ → провайдер-дедуп, где поддерживается);
- `accepted=False` (отказ) всегда несёт классификацию; `accepted=True` + `sent=False`
  = async-семантика (стоп на accepted, §12);
- НИКАКОГО raw destination/тела в error/result-полях (privacy, план §11.2).

---

## 6. Provider scope — РЕШЕНИЕ

| Проверка | Результат |
|----------|-----------|
| Email/SMTP production-провайдер | **НЕТ** (grep 0; creds 0) |
| SMS/push production-провайдер | **НЕТ** |
| Поддерживаемые/сконфигурированные каналы | **пусто** |

**Вердикт:** провайдеров, supported/configured в репо, **нет** → ND2+ реализует
ТОЛЬКО:

1. runtime (claim/attempt lifecycle, retry classification, scan, events) —
   production-код, работает с любым провайдером через `NotificationProvider`;
2. интерфейс `NotificationProvider` (контракт §5) — frozen;
3. **явно non-production stub/test adapter** (например `LoggingNotificationProvider`
   в test-слое / явный dev-adapter, помеченный non-production) — для e2e-тестов
   runtime'а;
4. **production delivery gate ОСТАЁТСЯ OPEN** (G6/G7): production-провайдер
   подключается конфигурацией, НЕ кодом runtime'а; флаги §10 default off.

**Отчёт runtime completeness vs provider availability:** runtime-контракт
(scan/claim/attempt/retry/events) проектируется полным; provider availability = 0
→ «готово к провайдеру, провайдера нет». Никакого fake production-readiness
(правило D3/S7 §7: не фейкать доставку).

**Обновление (GAP-3A, 2026-08-09):** production-провайдер реализован —
`SMTPNotificationProvider` (GAP3a `09d9541` + GAP3b `a5c4652` + GAP3c `ff57201`,
см. §16); gate-статус — §13.

---

## 7. Recipient resolution + templates

### 7.1 Recipient destination resolution

- **Канонический источник destination:** `recipient user_id` (approved на момент
  создания, N3) → **User/Identity contact reader** → email/phone.
- **Contact reader — новый порт Notification domain** (ND2+): read-only,
  `get_contact(organization_id, user_id) -> Contact | None`; реализация — адаптер
  над `users.email/phone` (Identity владеет данными, Notification владеет
  read-контрактом). **НЕТ прямого доступа Automation** к адресам; **НЕТ hardcoded**
  адресов; `SYSTEM_USER_ID` — никогда tenant-получатель (уже enforced в gateway,
  I28/ADR-054 §2.9).
- **Org membership validation:** через `OrganizationMembershipReader`
  (существует, G0-B) — defense-in-depth backstop на claim'е; G0-B pass-through:
  capability not live → validation skip (caller уже резолвил в орг сделки).
- **Disabled/inactive:** контакт неактивен/отключён → **policy-классификация**
  (§8.3: policy-specific), НЕ retryable.
- **Missing address:** `user_id` есть, контакта нет → **permanent/policy**
  (`missing_contact`) — terminal, без retry-цикла.
- **user вне org:** невозможен в S3/S4-пути (I26); на claim'е расхождение →
  permanent `invalid_destination` + audit.

### 7.2 Semantics (зафиксировано, без изменений от S7 §5)

`user_id` resolved-at-creation; role-pool никогда не персистится; `user_id=None`
(escalation без получателя) — строка персистится, **worker НЕ доставляет**
(нет destination; request остаётся `pending` до cancellation/политики — v1:
не доставляется, документируется, audit `invalid_recipient`).

### 7.3 Templates (ownership + контракт)

- **Template ownership: Notification runtime** — lookup/locale/rendering; **НЕ в
  Automation** (Automation передаёт только `template_key` hint + payload).
- **Allowlist**: `template_key` обязан быть в registry runtime'а; неизвестный ключ
  → **permanent config failure** (`template_missing`) на claim'е — до provider-вызова.
- **Payload validated** (схема/типы) до рендеринга; **НЕТ eval**; рендеринг
  **детерминированный** (одинаковый input → одинаковый output).
- **Sensitive не логируется**: рендер-результат/адреса/секреты — только в
  `ProviderMessage`, никогда в logs/metrics/events (privacy, план §11.2; %s-only
  logging правило).
- В v1 registry пуст (провайдеров/рендеринга нет) → `template_key` остаётся hint;
  контракт фиксируется, реализация — ND2+.

---

## 8. Delivery lifecycle + retry classification

### 8.1 Status vocabulary (align с canonical)

**Parent `notifications.status`** (физические значения; legacy-совместимо):

```
requested (='pending', legacy) ──> sent ──> delivered ──> read (orthogonal, read_at)
   │                                │
   ├──> retryable_failed ──(next_attempt_at due)──> claimed (attempt row) ──> sending ──> ...
   ├──> permanently_failed (terminal)
   └──> cancelled (terminal; CAS из requested/retryable_failed)
```

- `claimed`/`sending` — **attempt-level** (child table), parent остаётся
  `pending`/`retryable_failed` во время попытки; parent-статус обновляется по
  результату попытки (`sent`/`retryable_failed`/`permanently_failed`).
- Terminal на parent: `delivered`, `permanently_failed`, `cancelled`.
- Alignment: vocabulary S7 §12.1 (`requested/sent/delivered/retryable_failed/
  permanently_failed`) + execution-lifecycle паттерн 055 (claim/lease). `read` —
  legacy-ортоугольно (read_at).

### 8.2 Transitions (CAS, та же tx, что и side effect — I23)

| From | To | Условие (CAS) | Пишет |
|------|----|----------------|-------|
| requested | (claim) | `UPDATE notifications SET ... WHERE status='pending'` + INSERT attempt (claim_token, claimed_by/at, expires) | claim_token UNIQUE; истёкший lease → recovery re-claim |
| claimed → sending | provider вызов начат | attempt.status CAS | started_at |
| sending → sent | provider accepted | attempt CAS; parent → `sent`, `sent_at` | provider_message_id |
| sent → delivered | sync-подтверждение | parent CAS `sent→delivered`, `delivered_at` | (иначе остаётся sent, §12) |
| sending/claimed → retryable_failed | retryable failure | attempt CAS; parent → `retryable_failed`, `next_attempt_at=policy(attempt)`, failure_classification/last_error | audit retry_scheduled |
| retryable_failed → (claim N+1) | due | `WHERE status='retryable_failed' AND next_attempt_at <= now` | INSERT attempt attempt_number+1 (UNIQUE backstop) |
| any → permanently_failed | permanent failure ИЛИ exhaustion | attempt CAS; parent terminal | audit + событие |
| requested/retryable_failed → cancelled | cancel | parent CAS | `cancelled` + audit; sent нельзя unsent |

### 8.3 Retry classification

| Класс | Retryable | Примеры |
|-------|:---------:|---------|
| `timeout` | ✅ | provider timeout, connect timeout |
| `transient_dependency` | ✅ | connection failure, provider 5xx, temporary unavailable, transient DNS |
| `rate_limited` | ✅ | 429 / provider rate limit (уважать Retry-After если есть) |
| `transient_database` | ✅ | DB transient (attempt persistence) |
| `concurrency_conflict` | ✅ | claim conflict на другой worker (обычно не failure — skip) |
| `invalid_destination` | ❌ | некорректный адрес (синтаксис) |
| `missing_contact` | ❌ | контакт не разрешён (permanent/policy) |
| `unsupported_channel` | ❌ | канал без провайдера в конфигурации |
| `template_missing` | ❌ | template_key вне allowlist (permanent config failure) |
| `permanent_dependency_rejection` | ❌ | 4xx семантический отказ провайдера (reject), invalid payload |
| `policy_specific` | ❌ (policy) | mailbox full, bounced, disabled destination — policy-класс: terminal по политике, НЕ retry |

Переиспользует vocabulary `FailureClassification` (failure.py) + добавляет
delivery-specific: `invalid_destination`, `missing_contact`, `unsupported_channel`,
`template_missing`, `policy_specific` (ND2+: enum-расширение в Notification
domain, НЕ в S6-модуле).

### 8.4 Retry policy (Notification-owned, ОТДЕЛЬНО от S6)

| Параметр | Значение (v1 default) | Комментарий |
|----------|------------------------|-------------|
| max_attempts | 3 | как R1, но это delivery-политика runtime'а, НЕ S6 |
| base_delay | 60 s | |
| backoff multiplier | ×5 | 60 → 300 → 900 |
| max_delay | 900 s | |
| jitter | deterministic (seed = notification_id) | повторяемые вычисления, тестируемость |
| next_attempt_at | policy(failure_at, attempt) | пишется на parent (due-scan) |
| terminal после exhaustion | `permanently_failed` | НЕ S6 DLQ — delivery-терминал в Notification domain |

Политика — value object (паттерн `domain/retry_policy.py`), registry
per-channel при необходимости; НЕ трогает `automation_job_executions` (S6
остаётся execution-retry триггера).

---

## 9. Events + audit + observability

### 9.1 Events v1 (только supported; через outbox, I10)

| Событие | Эмиттер | Когда |
|---------|---------|-------|
| `notification.requested.v1` | gateway (уже, S7c) | durable accept |
| `notification.claimed.v1` | runtime | claim попытки (worker взял) |
| `notification.sent.v1` | runtime | provider accepted |
| `notification.delivered.v1` | runtime | sync-подтверждение (иначе НЕ эмитится — §12) |
| `notification.retry_scheduled.v1` | runtime | retryable failure + next_attempt_at |
| `notification.permanently_failed.v1` | runtime | terminal rejection/exhaustion |
| `notification.cancelled.v1` | runtime/API | cancel (CAS) |

**Каждое событие:** `event_id`, `notification_id`, `org` (organization_id, где
tenant), recipient identity (**user_id**, safe), `channel`, `provider_type`,
`provider_message_id` (safe), `attempt`, `occurred_at` (I18 UTC), failure class
(для failure-статусов), `causation_id`, `correlation_id`. **НЕ raw destination,
НЕ тело письма** (privacy).

**Supersede:** proposal-only `notification.delivered`/`notification.failed`
(event-contracts.md §2.9/2.10, источник не существует) **заменяются** v1-набором
выше; raw `recipient_email` из старого payload — запрещён.

### 9.2 Audit (AuditWriter + structured logs)

`notification_claimed`, `notification_send_attempted`,
`notification_provider_accepted`, `notification_retry_scheduled`,
`notification_permanent_failure`, `notification_recovered` (re-claim после lease
expiry), `notification_cancelled`, `notification_invalid_recipient`,
`notification_missing_contact`, `notification_template_missing`.

### 9.3 Metrics (org-less, план §11.2; labels: channel/provider/outcome ТОЛЬКО)

| Метрика | Тип | Смысл |
|---------|-----|-------|
| `notification_delivery_due_count` | gauge | due-строки (pending + retryable_failed с due next_attempt_at) |
| `notification_claimed_total` | counter | попытки claim'нуты (attempt rows) |
| `notification_attempted_total` | counter | provider send вызван |
| `notification_sent_total` | counter | provider accepted |
| `notification_retry_total` | counter | retry scheduled |
| `notification_permanent_failure_total` | counter | terminal failures |
| `notification_recovered_total` | counter | истёкшие claim'ы пере-claim'нуты |
| `notification_claim_conflict_total` | counter | CAS/UNIQUE конфликты claim (два воркера) |
| `notification_backlog_age` | gauge | возраст старейшей due-строки (сек) |
| `notification_provider_request_duration` | histogram | длительность provider send |

**НЕТ org/user/email/notification IDs в именах/лейблах** (тест-гард, паттерн S7c
`test_no_org_or_work_labels`). Существующие S7-метрики
(`notification_requests_*`) остаются; delivery-метрики — новый блок.

---

## 10. Feature flags (документировано)

| Flag | Default | Env | Что включает | Rollback | Removal |
|------|:-------:|-----|--------------|----------|---------|
| `automation.notification-delivery` | **off** | `AUTOMATION_NOTIFICATION_DELIVERY_ENABLED` | delivery worker/scan активен (claim+send) | disable → строки копятся pending (как сегодня) | G6/G7 delivery verified |
| `automation.notification-claiming` | **off** | `AUTOMATION_NOTIFICATION_CLAIMING_ENABLED` | claim/attempt lifecycle (без этого worker не берёт строки) | disable → claiming не стартует | вместе с delivery |
| `automation.notification-recovery` | **off** | `AUTOMATION_NOTIFICATION_RECOVERY_ENABLED` | expired-claim recovery + re-claim | disable → истёкшие claim'ы ждут ручного вмешательства | вместе с delivery |

- **Durable requests аккумулируются безопасно при delivery disabled**: gateway
  (requests flag) и delivery (delivery flag) — независимы; requests пишутся,
  pending-очередь копится, due-index partial не трогает legacy (S7 §13.2 health
  показывает backlog).
- **Rollback by disable** — ни одной схемной миграции не требуется (057 — только
  добавление; откат = флаг off + при необходимости `alembic downgrade`).
- **No dual provider send**: один канал = один провайдер в конфигурации; claim
  CAS + provenance-routing (§11) исключают одновременную доставку legacy-путём и
  worker'ом.
- Уже существующие флаги (config.py:92-93: `automation.notify`,
  `automation.notification-requests`) остаются; delivery-флаги — надстройка.

---

## 11. Legacy delivery path

| Аспект | Решение |
|--------|---------|
| Legacy sync delivery | **НЕ существует** (0 send-кода); legacy-контур = E11 read-back (внешний агент поллит `GET /pending`, ack `delivered`/`read`) |
| B5-запросы через legacy path | **ЗАПРЕЩЕНО**: worker НЕ пишет/не читает legacy-путь; **explicit routing по provenance**: worker'ский scan включает `dedup_key IS NOT NULL` / `source_aggregate_type IS NOT NULL` (automation-originated) → legacy-строки (dedup_key NULL, org NULL) worker'ом НЕ берутся; их продолжает обрабатывать внешний агент (E11) |
| No dual send | claim CAS (`status IN ('pending','retryable_failed')` + provenance) — одна строка в один момент только одним путём; ack legacy-пути меняет статус → строка невидима worker'у; worker-статус `sent` → строка невидима внешнему агенту (`GET /pending` фильтрует по `pending`) |
| Legacy остаётся legacy | до отдельной миграции (S8/P8 consumers; E11 — платформенный контур, сохраняется); НЕ форкать delivery-логику (S7 §7) |
| Coexistence test | ND2+: flag-матрица: worker ON + external agent active → 0 dual sends; legacy rows untouched; automation rows consumed once (паттерн S8d fleet) |

---

## 12. Cancellation + receipts

### 12.1 Cancellation

- `requested`/`retryable_failed` → `cancelled` (CAS на parent; та же tx, что и
  аудит/событие). **`sent` нельзя unsent** (доставка уже инициирована провайдеру).
- `cancelled` — терминальный: **никогда не deliverable без нового request**
  (новая строка = новый request; `dedup_key` той же семантики → idempotent
  conflict/повторный create запрещён N4, но отмена не переиспользует строку).
- Отмена не отменяет уже отправленное письмо (v1: провайдер-level cancel — вне
  scope; документируется).

### 12.2 Provider async receipts / webhooks

- **НЕ доступны** (провайдеров нет; SMTP-семантика = accepted/sent, не delivered).
- Runtime останавливается на **`sent`/accepted**; `delivered` — только при
  sync-подтверждении провайдера (если появится). `delivered_at`/`delivered.v1`
  остаются незаполненными/неэмитированными.
- **НЕ фейкать**: никакого «delivered по таймауту», никакого авто-delivered после
  sent. Receipt-интеграция — будущая аддитивная работа (webhook listener,
  `provider_message_id` уже хранится).

---

## 13. Gate evaluation

| Gate | Статус | Обоснование |
|------|:------:|-------------|
| ND1 (audit + decisions) | ✅ **CLOSED** (этот документ) | аудит полный, классификация §1.11, решения A1–A10 зафиксированы, evidence приложен |
| **Delivery runtime core (G6/G7, «доставка проверена»)** | ✅ **CLOSED (runtime)** | миграция 057 применена (ND2), runtime/claiming/recovery/retry реализованы (ND2–ND4), observability + health (ND5), automation + consumers **1040 passed**, `import main` OK, alembic head 057 |
| **Provider production adapter (G6/G7)** | ✅ **CLOSED (adapter impl — GAP-3A)** / ⛔ **controlled validation PENDING (GAP-3B)** | production `SMTPNotificationProvider` (GAP3a `09d9541`) + composition/health/metrics wiring (GAP3b `a5c4652`) + integration tests/sandbox tool (GAP3c `ff57201`); `StubNotificationProvider` остаётся non-production; `not_wired` seam (health `provider_configured=false`, runtime fail `unsupported_channel`) гарантирует отсутствие fake-readiness; все delivery-флаги default off — enablement PENDING (GAP-3C); реальные SMTP credentials/endpoint не проверены (GAP-3B) — sandbox-процедура готова (rollout-plan ЧАСТЬ 6 G6.6) |
| N1 writer (S7) | ✅ CLOSED (без изменений) | gateway production, 0 doubles |

**НЕ overstate:** ND1 фиксирует контракты (model B, 057, provider Protocol,
lifecycle, retry, events, flags, legacy routing). Реализация — ND2 (миграция
057 + runtime), ND3 (provider adapters/test), ND4 (runtime wiring/E2E), ND5
(observability + health + gate). Production-провайдер: adapter реализован
(GAP-3A CLOSED — GAP3a `09d9541` + GAP3b `a5c4652` + GAP3c `ff57201`, §16), НО
controlled validation (GAP-3B — реальный SMTP endpoint + credentials) и
enablement (GAP-3C) PENDING: seam `not_wired` активен до валидации, флаги
default off (см. tracker §ND5, rollout-plan ЧАСТЬ 6).

---

## 14. Handoff (ND1 → ND2+)

| # | Что | Владелец |
|---|-----|----------|
| H1 | Миграция 057 по §4 (additive, round-trip, real PG enforcement) | ND2 |
| H2 | Child-таблица модель + репозиторий (claim/attempt CAS, lease, UNIQUE) | ND2 |
| H3 | Runtime: due-scan (provenance-routing), claim, send, retry classification, policy §8.4 | ND2 |
| H4 | `NotificationProvider` Protocol + non-production LoggingProvider (test/dev) | ND3 |
| H5 | Contact reader порт (user_id → email/phone) + membership backstop на claim | ND3 |
| H6 | Template registry контракт (allowlist, deterministic render, NO eval) | ND3 |
| H7 | Events v1 (outbox) + audit + metrics §9 + флаги §10 | ND4 |
| H8 | Cancellation API + coexistence fleet (legacy E11 + worker, no dual send) | ND4/ND5 |
| H9 | E2E: request → claim → send (stub provider) → retry → permanent; gates G6/G7 | ND5 |

---

## 15. Resource addresses

| Что | Где |
|-----|-----|
| `NotificationRequest` / `NotificationGateway` / `NotificationRequestReader` | `backend/services/automation/ports.py:180-274` |
| Production gateway (N1 writer) | `backend/infrastructure/automation/notification_gateway.py` |
| Composition (wiring, 0 doubles) | `backend/infrastructure/automation/composition.py` |
| Model | `backend/models/notification.py` |
| Миграции | `003_add_notifications.py`, `016_add_soft_delete_and_source_ref.py`, `052_notifications_organization_id.py`, `056_notification_request_fields.py` |
| S6 retry/claim паттерн (образец B) | `backend/migrations/versions/055_execution_lifecycle_states.py`, `backend/services/automation/domain/{retry_policy,failure,execution}.py` |
| E11 read-back | `backend/api/routes/notifications.py`, `backend/services/notification_service.py`, `backend/repositories/notification_repository.py` |
| Membership (G0-B) | `backend/services/organization/ports.py:56-107` |
| Contact data (Identity) | `backend/models/user.py:19-20` (email/phone) |
| Ошибки | `backend/services/automation/errors.py` (AutomationError codes) |
| Observability S7 | `backend/services/automation/observability.py` (§13.1-13.3) |
| Delivery contract (S7 §12) | `docs/epics/program-b/b5-business-automation/s7-notification.md:416-469` |
| События (proposal-only, supersede) | `docs/epics/program-b/b5-business-automation/event-contracts.md:465-524` |
| Freeze N1–N5 / R1–R6 | `docs/architecture/b5-automation-freeze.md:318-340` |
| Delivery contract test (S7c) | `backend/tests/unit/automation/test_delivery_contract.py` |

---

*Документ создан 2026-08-07 (B5 ND1a). Base commit: `f3fd3b4` (P6d).*
*Predecessors: B5 freeze (N1–N5), s7-notification.md (D1–D7, §12), implementation-plan.md (§14/§15/§17).*
*Следующий checkpoint: ND2 (миграция 057 + runtime).*

---

## 16. SMTP production provider (GAP-3) — adapter reference

> Закрытие «provider production OPEN» (ND1 §6/A4) **по реализации** — GAP-3A
> (GAP3a `09d9541` adapter + GAP3b `a5c4652` composition/health/metrics +
> GAP3c `ff57201` integration tests/sandbox tool, 2026-08-09). Полная gate-
> оценка, STG-09 Go/No-Go и sandbox-процедура — rollout-plan ЧАСТЬ 6
> (G6.1–G6.8). **Controlled validation (GAP-3B) и enablement (GAP-3C) —
> PENDING.**

### 16.1 Адаптер

- `SMTPNotificationProvider` (`backend/infrastructure/automation/smtp_notification_provider.py`,
  `PROVIDER_TYPE="smtp"`) — production-реализация frozen `NotificationProvider`
  Protocol (§5): единственная граница `ProviderResult`; channel allowlist
  (`email` only, иначе explicit permanent `unsupported_channel` — никогда silent
  drop); recipient/envelope hygiene (`validate_smtp_recipient` — non-empty,
  header-injection guard, approved email form; subject CR/LF normalized);
  connection lifecycle — ОДНО соединение на attempt (открыто в `send`, закрыто
  в `finally` даже при failure; никакого пула, никакого соединения внутри
  DB-транзакции), все SMTP-операции bounded socket-таймаутами + общий
  wall-clock guard (`connection_timeout + 4×send_timeout`).
- `is_production_ready` — **capability-маркер** (config valid ∧ TLS secure ∧
  sender/credentials достаточны) — отличает production-адаптер от NON-PRODUCTION
  stub БЕЗ class-name checks; `health_metadata()` (duck-typed, ND5 health
  builder) экспонирует ТОЛЬКО `provider_type`/`production_ready`/`tls_mode`.
- Wiring (GAP3b): `NOTIFICATION_PROVIDER` — BOUNDED enum `stub`|`smtp` (unknown →
  `stub` fail-safe, никогда production); `build_smtp_provider_from_settings` в
  `runtime_composition.py` — SMTP wire-ится только при `smtp` + валидный
  `SMTP_*`; `StubNotificationProvider` НИКОГДА не wire-ится; любой
  `NOTIFICATION_DELIVERY_*` флаг без production-провайдера →
  `delivery_gate_blocked=True` (health `provider_configured=false`, лог
  `notification_delivery_configuration_error`).

### 16.2 Конфигурация (SMTP_*, config.py:111–132)

`SMTP_HOST` (пустой = not configured → gate blocked) · `SMTP_PORT` (587) ·
`SMTP_USERNAME`/`SMTP_PASSWORD` (both or neither; password **SECRET**) ·
`SMTP_FROM_ADDRESS` (required при конфигурации) · `SMTP_FROM_DISPLAY_NAME` ·
`SMTP_TLS_MODE` (`starttls`|`implicit_tls`|`insecure_explicit_dev_only`) ·
`SMTP_CONNECTION_TIMEOUT_SECONDS` (10.0) · `SMTP_SEND_TIMEOUT_SECONDS` (30.0) ·
`SMTP_EHLO_HOSTNAME` · `SMTP_MESSAGE_ID_DOMAIN` (default: host если валидный
RFC-домен, иначе `localhost`) · `SMTP_ALLOW_INSECURE_DEV_ONLY` (False; plaintext
никогда production-ready).

**TLS policy (GAP3a §4):** STARTTLS или implicit TLS, ОБА с верификацией
сертификата (`ssl.create_default_context()` → CERT_REQUIRED + hostname check);
глобальная верификация никогда не отключается; plaintext требует явный
`allow_insecure_dev_only=True` (dev/test only) и никогда `is_production_ready`.

**Secret requirements (GAP3a §3):** `password` — `repr=False` (dataclass),
исключён из `log_safe()` и `health_metadata()`; SMTP URL с credentials никогда
не строится/логируется; `log_safe()` — host/port/tls_mode/from_address/
`auth_configured` (bool — только наличие auth)/таймауты/message_id_domain/
`production_ready` (bool); логи — только `%s`-positional (S6 regression guard);
health/metrics/events — без host/username/password/from_address/raw error text
(I28, §9).

### 16.3 Retry classification (GAP3a §9 → §8.3)

2xx → accepted + **sent** (sync accept+send; `delivered` НЕ ставится — §12.2);
421/429/450/451/452/прочие 4xx → **retryable** (transient_dependency /
rate_limited); 550/551/553 → **permanent** `invalid_destination`
(recipient_rejected); прочие 5xx → **permanent** `permanent_dependency_rejection`
(smtp_5xx); unexpected → permanent. Исключения: timeout/connection_refused/DNS/
SSL/ServerDisconnected/ConnectError/OSError → retryable; **SMTPAuthenticationError
→ PERMANENT `auth_failed`** (config — «never retry invalid credentials forever»);
SMTPHeloError/SMTPNotSupportedError → permanent (config); RecipientsRefused/
SenderRefused/DataError/ResponseException → по коду. Unknown → retryable fallback
(никогда poison на неожиданном). Полная таблица — rollout-plan ЧАСТЬ 6 G6.4.

### 16.4 Message-ID / idempotency / uncertainty window

- **Message-ID** (`build_message_id`, GAP3a §10): `notification-{notification_id}@{domain}`
  — детерминированный RFC Message-ID; в envelope `<…>` (RFC 5322 §3.6.5); bare id
  = стабильный `provider_message_id` (attempt-строка, safe). **Тот же retry →
  тот же Message-ID** (mailbox-level dedup-friendly); другая notification →
  другой; доп. `X-Notification-Id`. **Миграция 058 НЕ нужна** (Message-ID
  детерминирован от существующего notification id — DB head остаётся 057).
- **Idempotency key** (§1.5/§5): `provider_idempotency_key` детерминирован от
  notification id — повторный вызов той же попытки → тот же ключ.
- **Uncertainty window** (ND3 §5): provider accepted (250) → worker crash → ack
  не закоммичен → recovery re-claim → retry той же попытки (тот же Message-ID)
  **может доставить дубликат**. SMTP не имеет provider-side idempotency →
  честная гарантия **at-least-once**, exactly-once НЕ заявляется (§1.5, C4.2).
  Stop на `sent`/accepted; `delivered` НЕ фейкается (§12.2/A5). До enablement
  (GAP-3C) команда обязана понимать unknown-outcome семантику (C12 gate 4, C4.2).

### 16.5 Sandbox validation (GAP-3B процедура)

`backend/scripts/validate_smtp_delivery.py` (admin CLI, GAP3c): sanitized config
report (`log_safe()`) → connect/EHLO/STARTTLS/AUTH probe (без почты,
`probe_connection()`) → опционально ONE test email (`--to`). Exit: **0** ok /
**2** config invalid or not configured / **3** probe failed / **4** send rejected.
Delivery runtime НЕ конструируется (никаких claim/ack/ledger-строк); публичного
HTTP-эндпоинта нет. Детали — rollout-plan ЧАСТЬ 6 G6.6.
