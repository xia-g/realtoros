---
title: "B5 S7 — Notification Architecture: Audit, Ownership, Model Decision"
status: Final (S7 closed — durable writer REAL; delivery runtime реализован ND2–ND5, provider production stub/OPEN — tracker §ND5)
date: 2026-08-07
author: RealtorOS Architecture (B5 S7a)
context: Program B — B5 Business Automation, feature/b5-business-automation
based_on:
  - docs/architecture/b5-automation-freeze.md (N1–N5, I16–I31)
  - docs/epics/program-b/b5-business-automation/implementation-plan.md (§14, P4/P8/M7, S9/S10)
  - ADR-043 (Automation Bounded Context, Draft) / ADR-054 (Organization Membership, Draft)
  - backend/services/automation/ports.py (NotificationRequest / NotificationGateway)
  - backend/models/notification.py, migration 003/016/052, live PG schema (head 055)
---

# B5 S7 — Notification Architecture: Audit, Ownership, Model Decision

> **Historical record.** Any `alembic upgrade head` step below is historical context, not a supported install step — see `backend/migrations/README`.

> **Подзадача S7a (1/4).** Аудит + документация + решения. Код/миграции/модели — НЕ
> пишутся здесь (S7b). Результат — этот документ: pre-flight findings, аудит
> notification-кода, ownership boundary, canonical model decision, migration decision
> (055→056), recipient semantics, retry ownership, delivery status, hardcoded-recipient
> status, error model.

> **Нумерация слайсов.** Внутренний нумератор родительской задачи (S7a/b/c/d = notification
> slice) НЕ совпадает с нумерацией плана: plan §14/M7/P4/P8 и tracker S9/S10 —
> «notification-request writer (N1), API (P9)». Plan-овый «S7» = Retry/DLQ/recovery (уже
> закрыт в tracker). Ниже «S7» = notification slice родительской задачи.

---

## 1. Pre-flight findings

| Проверка | Результат |
|----------|-----------|
| Ветка / дерево | `feature/b5-business-automation`, working tree clean, HEAD `fdd117b` (S5 gate CLOSED) |
| Коммиты S3/S5/S6 | S3 `5a9ff26`/`43d46bd`, S6 `517a9aa`/`3023679`/`352a20f`, S5 `d14ec5e`/`3124fcc`/`1005f6a`/`fdd117b` — присутствуют |
| Alembic heads | **один head: `055_execution_lifecycle_states`** (веток нет) |
| Live PG (`realtoros@127.0.0.1:5432/realtoros`) | `notifications` = **0 rows**; `users` содержит `5055acf6-e7f2-4b9a-82f7-f19eba6caff6` (**E5 проверка проходит**); `compliance.organization_profiles` = 0 rows; `event_outbox` pending = 0 |

### 1.1 Таблица `notifications` (live schema, head 055)

| Колонка | Тип | Nullable | Комментарий |
|---------|-----|:--------:|-------------|
| `id` | uuid | no | PK, `gen_random_uuid()` (003) |
| `user_id` | uuid | **no** | FK `users.id` ON DELETE CASCADE (003) |
| `notification_type` | varchar(50) | no | (003) |
| `title` | varchar(255) | no | (003) |
| `body` | text | yes | (003) |
| `payload` | jsonb | yes | (003); org живёт в payload у legacy-писателей |
| `status` | varchar(20) | no | default `'pending'`, **CHECK-constraint НЕТ** (003) |
| `sent_at` | timestamptz | yes | (003) |
| `read_at` | timestamptz | yes | (003) |
| `created_at` | timestamptz | no | `now()` (003) |
| `deleted_at` | timestamptz | yes | soft-delete (016) — **НЕ объявлен в `models/notification.py`** |
| `organization_id` | uuid | yes | **аддитивно, 052**; FK `compliance.organization_profiles.organization_id` ON DELETE SET NULL; index `ix_notifications_organization_id` |

Индексы: `pkey`, `ix_notifications_organization_id`, `ix_notifications_status`,
`ix_notifications_user_id`, `ix_notifications_user_status`.

Модель `models/notification.py`: `UUIDMixin` + те же колонки, `organization_id` добавлен
(052). **Отсутствует**: `deleted_at` (есть в БД, не в модели), `updated_at` (нет нигде).
`GenericRepository` применяет soft-delete-фильтр только `if hasattr(model, "deleted_at")`
— модель его не знает, значит soft-delete на notifications фактически не работает через
ORM (legacy-нюанс, не блокер S7).

### 1.2 Миграция 052

`052_notifications_organization_id` (revises `051_automation_dead_letters`):
аддитивная колонка `organization_id UUID NULL` + index + FK → `compliance.organization_profiles`
ON DELETE SET NULL. Idempotent (inspector-guards, паттерн 044/048). Старые rows остаются
NULL; backfill из payload JSONB — опциональный data-quality шаг (M3/M7). **Переписывать 052
не нужно** — она корректна и применена.

### 1.3 Производители / потребители notifications (grep-аудит)

| Код | Классификация | Что делает |
|-----|---------------|------------|
| `infrastructure/consumers/sla_breach_consumer.py` | **production, legacy** | `sla.breached` → Notification row, **hardcoded** `5055acf6-…`, org только в payload |
| `infrastructure/consumers/compliance_check_consumer.py` | **production, legacy** | `compliance.check_failed`/`check_passed` → Notification row, **hardcoded** `5055acf6-…` |
| `infrastructure/consumers/checkpoint_reminder_consumer.py` | **production, legacy** | `checkpoint.completed` → Notification row, **hardcoded** `5055acf6-…` |
| `services/notification_service.py` + `repositories/notification_repository.py` | **production, legacy/platform** | create / get_pending / mark_delivered / mark_read; `status: pending → delivered/read` |
| `api/routes/notifications.py` | **production, legacy/platform (E11)** | `GET /pending`, `POST /{id}/delivered`, `POST /{id}/read` — delivery read-back контур; **create-эндпоинта нет** |
| `services/executive_services.py` `ManagementNotificationService` | **stub (legacy sprint7b executive slice)** | возвращает fake-данные (`generate_alerts`/`send_notification`), **в БД не пишет** |
| `infrastructure/automation/adapters.py` + `composition.py` | — | **production NotificationGateway адаптера НЕТ**: composition wires только S6/S8 (execution/recovery/DLQ), emitters, audit, deal gateway, transaction |
| `tests/unit/automation/test_s3_integration.py` / `test_execution_service.py` | **test-only** | `SqlAlchemyNotificationGateway` + TEST-ONLY таблица `notification_requests` (raw DDL) — доказывает boundary (org/recipient/dedup/provenance) на реальной tx-строке |
| `docs/.../ownership-matrix.md` (NotificationService с Email/Push/Webhook адаптерами) | **proposal-only** | целевое состояние; кода не существует |
| `services/automation/{reminder,escalation}_service.py` | **production (S3/S4)** | вызывают `NotificationGateway.create_request` (порт) в tx своего действия; runtime-реализации порта НЕТ |

Регистрация consumer'ов: `main.py:126–139` (инстансы) + `main.py:194–208`
(`register_consumer`: `sla.breached`, `compliance.check_failed`, `compliance.check_passed`,
`checkpoint.completed`). Плюс `get_pending` используется ТОЛЬКО в notifications API —
**отдельного delivery-воркера нет**.

### 1.4 Delivery-инфраструктура

- `grep smtp/send_email/mailer` → **реальной email-инфраструктуры нет** (совпадения —
  event-publisher «delivery», не notification delivery).
- APScheduler ядро (`core/scheduler.py`) существует, но notification-delivery job не
  запланирован; SystemJob API — единственный планировщик.
- E11 контур: `GET /pending` (внешний агент поллит) + ack-эндпоинты — **это read-back,
  не доставка**.

### 1.5 Event/outbox контракты

- `reminder.sent` (`ReminderSentEvent`: reminder_id, deal_id, `channel: str | None`,
  recipient_user_id, sent_at) и `escalation.triggered` — пишутся в `event_outbox`
  (Transactional Outbox, I10) в той же tx, что и notification request.
- Envelope: event_id, event_type, occurred_at, organization_id, correlation_id,
  causation_id (metadata), producer, event_version=1.
- Job key (ID1): `reminder:send:{reminder_id}` — используется как `dedup_key` request'а
  (N4) и как correlation/causation на request'е.
- Notification-строка сама по себе НЕ эмитит событие в outbox — событие эмитит
  automation-агрегат (reminder/escalation). Дополнительного notification-события в v1 нет.

### 1.6 Классификация существующего notification-кода

| Категория | Состав |
|-----------|--------|
| **production** | 3 consumer'а (legacy, hardcoded recipient), NotificationService/Repository/API (legacy platform), E11 read-back |
| **partial** | `NotificationRequest` DTO + `NotificationGateway` Protocol (frozen, S3) — порт есть, runtime-адаптера нет |
| **proposal-only** | ownership-matrix: EmailAdapter/PushAdapter/WebhookAdapter, «NotificationService» как сервис Automation |
| **test-only** | `notification_requests` DDL + `SqlAlchemyNotificationGateway` (S3 integration / execution tests) |
| **dead/stub** | `ManagementNotificationService` (executive slice, fake-данные, не пишет) |

---

## 2. Ownership boundary (зафиксировано)

### 2.1 Notification domain/infrastructure владеет (целевое, B5.6+ контракт)

- durable request row (`notifications`-строка, включая новые S7-колонки);
- выбор delivery-канала (если каноничен — **сейчас НЕ каноничен**, deferred B5.6+);
- delivery attempts / retries провайдера после durable accept;
- provider integration (email/push/webhook/SMS);
- delivery status (`status/sent_at/read_at` read-back, E11);
- provider-specific failure semantics (permanent rejection → terminal state/event
  Notification domain).

**Сегодня** delivery-контекста не существует — статусы пишутся только через
`NotificationService.mark_delivered/mark_read` (внешний агент через API).

### 2.2 Automation владеет

- решение, что reminder/escalation требует notification (S3 `send_reminder`, S4
  `trigger_escalation`);
- org scope request'а (I5/I17 — org ALWAYS присутствует);
- recipient intent (разрешённый `user_id` на момент создания, N3);
- source aggregate identity (`source_aggregate_type/id`, `deal_id`, `task_id`);
- template/message key (`template_key` — hint для delivery-шаблонов);
- dedup key (N4: `reminder:send:{reminder_id}`, job_key escalation);
- causation/correlation (I4).

### 2.3 Automation НЕ делает

- ❌ шлёт email/SMS (никаких provider-вызовов);
- ❌ выбирает provider credentials;
- ❌ владеет provider retry;
- ❌ пишет provider payloads;
- ❌ hardcode'ит адреса/получателей (S3-путь: `recipient_user_id`/`escalated_to_user_id`,
  никогда не резолвится и не подставляется в момент записи);
- ❌ мутирует delivery status напрямую (read-back остаётся на notifications API, E11;
  порт `NotificationGateway` — command-only, `create_request` возвращает id, статусы не читает).

---

## 3. Canonical NotificationRequest model — РЕШЕНИЕ

### 3.1 Gap: frozen DTO vs существующая таблица

| Поле DTO (`ports.py`) | В `notifications` сейчас | Требуется для N1–N4/I4? |
|----------------------|:-----------------------:|--------------------------|
| `notification_type` | ✅ | да |
| `organization_id` | ✅ (052, NULL) | да (I5/I17 — всегда проставлен automation-ом) |
| `user_id` | ✅ но **NOT NULL** | **да, но семантика «None = получателя нет» не представима** |
| `title` | ✅ | да |
| `body` | ✅ | опц. |
| `payload` | ✅ | да |
| `source_aggregate_type` | ❌ | **да** (provenance) |
| `source_aggregate_id` | ❌ | **да** (provenance) |
| `deal_id` | ❌ | **да** (source ref) |
| `task_id` | ❌ | **да** (source ref) |
| `workflow_id` | ❌ | reserved (W1 — всегда NULL в v1) |
| `template_key` | ❌ | **да** (delivery hint) |
| `dedup_key` | ❌ | **да** (N4) |
| `causation_id` | ❌ | **да** (I4) |
| `correlation_id` | ❌ | **да** (I4) |
| `requested_at` | ❌ (только `created_at`) | **да** (I18, UTC) |

### 3.2 Решение: **REUSE `notifications`** (расширить аддитивно), НЕ создавать `automation_notifications`

Обоснование (по убыванию силы):

1. **Freeze N1 — буквально**: «Automation создаёт notification request (строка
   `notifications`), НЕ владеет delivery-каналами». Frozen-контракт уже указывает таблицу.
2. **Plan §14**: «производственный N1 writer (plan §14, S9) будет писать в `notifications`» —
   так же сформулировано в docstring `test_s3_integration.py:26-28` («the production N1
   writer … will write into `notifications`»). Тестовая `notification_requests` — ТОЛЬКО
   стенд-ин для доказательства boundary.
3. **E11 read-back контур** (`GET /pending`, `POST /{id}/delivered|read`) уже живёт на
   `notifications` — параллельная таблица продублировала бы polling/ack и статусную модель.
4. Plan-таблица (§165) описывает `notifications` как целевую строку для «существующие
   писатели + N1 request-writer», аддитивная org-колонка (052) уже применена.
5. Создание новой таблицы = dual-write, рассинхрон статусов, лишняя миграция без выгоды.

### 3.3 Необходимые поля (канонический набор для S7b)

**Добавить в `notifications` (additive, nullable):** `dedup_key`, `source_aggregate_type`,
`source_aggregate_id`, `deal_id`, `task_id`, `workflow_id` (reserved), `template_key`,
`causation_id`, `correlation_id`, `requested_at`; **`user_id` → nullable** (drop NOT NULL).

**Сознательно НЕ добавлять (v1):**

| Поле | Решение | Почему |
|------|:-------:|--------|
| `recipient_type`/`recipient_id` | ❌ | N3: в v1 единственная approved форма получателя — `user_id` (role-pool НЕ сохраняется как конечный получатель). Если позже понадобится role-based late resolution — аддитивно. |
| `available_at`/`next_attempt_at` | ❌ | delivery-attempt state — собственность delivery-контракта (B5.6+), НЕ Automation. Сейчас владельца нет → не вводим (правило «не дублировать delivery-attempt state»). |
| `delivered_at`/`failed_at` | ❌ | `sent_at`/`read_at` уже есть; `failed_at` — только при появлении delivery-воркера. |
| `created_by`/actor | ❌ | provenance уже: `source_aggregate_*` + `causation_id`/`correlation_id` + audit (S3/S4 пишут `AuditEntry` в той же tx). Дублирование actor'а в строке не требуется. |
| `failure_classification` | ❌ | provider-specific failure — собственность delivery-контракта (B5.6+), deferred. |

Статусная модель остаётся `pending → delivered / read` (канонические значения;
`read` без `delivered` возможен — legacy-нюанс `mark_read`, не чиним в S7).

---

## 4. Migration decision (055 → 056) — РЕШЕНИЕ

### 4.1 Вердикт: **056 НУЖНА** — additive/minimal, НЕ переписывать 052, head остаётся 055 до S7b

| # | Изменение | Тип | Обоснование |
|---|-----------|-----|-------------|
| 1 | `dedup_key VARCHAR(255) NULL` | additive | N4; `reminder:send:{reminder_id}`, job_key escalation |
| 2 | partial UNIQUE index `uq_notifications_dedup_key ON notifications(dedup_key) WHERE dedup_key IS NOT NULL` | backstop | dedup-ключи детерминированы и глобально уникальны (UUID-scoped); legacy-строки NULL → не затронуты; повторная доставка (N4) — это тот же row, не новый |
| 3 | `source_aggregate_type VARCHAR(50) NULL`, `source_aggregate_id UUID NULL` | additive | provenance request'а |
| 4 | `deal_id UUID NULL`, `task_id UUID NULL` (без FK), `workflow_id UUID NULL` (reserved) | additive | source refs; FK на deals/automation_tasks сознательно не добавляем (soft-delete, W1) |
| 5 | `template_key VARCHAR(100) NULL` | additive | delivery-template hint |
| 6 | `causation_id VARCHAR(255) NULL`, `correlation_id VARCHAR(255) NULL` | additive | I4 traceability |
| 7 | `requested_at TIMESTAMPTZ NULL` | additive | I18 (UTC); legacy-строки NULL |
| 8 | `user_id` **drop NOT NULL** | additive | семантика «получатель не разрешён» (escalation с `escalated_to_user_id=None`, N3) должна быть персистентна; legacy-писатели всегда пишут user_id → не затронуты |
| 9 | composite index `(organization_id, status)` | additive | будущий org-scoped delivery-scan (порядок: org → status) |

**НЕ добавлять:** status CHECK (legacy-писатели + нет канонического enum'а; документируем
канонический набор, CHECK — если в S7b будет введён enum), `recipient_type`,
`next_attempt_at`, `failure_classification`, `created_by` (см. §3.3).

### 4.2 Требования к S7b (проверка миграции)

- additive/minimal; 052 не трогаем; idempotent-guards (паттерн 044/048/052);
- `alembic upgrade head` → 056 на реальном PG (dev DB), затем `downgrade -1` → 055 →
  снова upgrade (round-trip);
- downgrade: drop колонок/index'ов; **revert `user_id` NOT NULL — guarded** (только если
  NULL-rows нет, иначе документированный data-loss caveat);
- совместимость: 3 legacy consumer'а + `NotificationService` пишут только старые колонки —
  additive nullable не ломает;
- после 056: `SELECT count(*) FROM notifications WHERE dedup_key IS NOT NULL` = 0 (legacy
  не трогаем).

---

## 5. Recipient semantics (зафиксировано)

### 5.1 Approved формы

- **`user_id` (preferred)** — разрешённый получатель на момент создания (N3); Automation
  передаёт РЕЗОЛВЕДЁННЫЙ id (reminder: `recipient_user_id`; escalation:
  `escalated_to_user_id`), никогда не резолвит в момент записи.
- **role_pool reference** — ТОЛЬКО как промежуточный шаг резолвинга (S2 AssignmentService,
  `RolePoolResolver`), **НИКОГДА не сохраняется как конечный получатель** (N3). В v1
  `recipient_type` не вводится.
- **internal resolved reference** — это и есть `user_id`; никакой другой «внутренней
  ссылки» нет.

### 5.2 Запрещено

- ❌ raw email/телефон как canonical identity (архитектура этого не требует; delivery
  address — собственность delivery-контракта, резолвится при доставке);
- ❌ hardcoded UUID в automation-пути (S3/S4 уже не содержат; S7b — gateway никогда не
  подставляет получателя сам);
- ❌ повторный резолвинг при доставке (N3: resolution при создании; re-resolve только при
  reassign/escalation).

### 5.3 Поведение в edge-кейсах

| Кейс | Поведение (v1) |
|------|----------------|
| user без delivery address | request-строка ВСЁ РАВНО персистится (user_id есть); address резолвит delivery-контракт при доставке (deferred) |
| user inactive | строка персистится; skip/не-доставка — решение delivery-контракта (deferred) |
| user вне org | в S3-пути невозможен: resolution идёт внутри org сделки (I26 — cross-org запрещён); расхождение → resolution-time ошибка ДО создания request'а |
| role pool пуст | fallback-цепочка в S2 (deal-scoped → role-pool → system user + audit `assignment_fallback_system`, N3); S3/S4 принимают уже разрешённый id как данность; gateway не фолбэчит |
| dependency resolution unavailable | G0-B: `MembershipCapabilityUnavailable` (S2), до создания request'а; gateway резолвингом не занимается |
| получатель = None (escalation) | строка персистится с `user_id = NULL` (056); семантика: «получатель не разрешён на момент триггера»; system-user inference ЗАПРЕЩЕНА (S3/S4) |

---

## 6. Retry ownership (зафиксировано)

| Слой | Владеет |
|------|---------|
| Automation / S6 (`AutomationExecutionService`, `AutomationRecoveryService`) | retries **исполнения** reminder/escalation: job_key (ID1), backoff 1/5/15, max 3 → DLQ (R1/R2), stale-claim recovery. Это retry триггера/перехода, НЕ доставки. |
| Notification delivery (B5.6+, deferred) | retries **provider delivery** после durable accept: attempts, next_attempt_at, provider failure, permanent rejection → terminal state/event |
| `notifications.status/read_at` | read-back доставки (E11), пишется внешним агентом/API, НЕ Automation |

Ключевые инварианты:

- **После успешного persist request'а** (create_request в той же tx, что CAS-переход
  PENDING→SENT / INSERT escalation) Automation **ack'нет trigger-ответственность**:
  повторный send на SENT — стабильный no-op (commit, без второго request/события).
- **Provider failure НЕ перезапускает reminder trigger** — reminder уже SENT; retry
  доставки живёт в Notification domain.
- **Provider retry НЕ создаёт новый request** — dedup_key тот же, повторный
  create_request невозможен (idempotent no-op + UNIQUE backstop 056).
- **Permanent delivery failure = terminal state/event Notification domain** (deferred до
  delivery-контракта; в v1 статусная модель не расширяется).

---

## 7. Delivery infrastructure audit — РЕЗУЛЬТАТ: **DEFERRED**

- **Production delivery worker НЕ существует**: нет email/SMTP/push/webhook кода; `get_pending`
  вызывается только из notifications API; APScheduler delivery-job не запланирован.
- Существует только **E11 read-back контур**: `GET /pending` (polling для внешнего агента),
  `POST /{id}/delivered`, `POST /{id}/read`.
- **Решение для S7b**: реализуем ТОЛЬКО durable request writer (N1 gateway → `notifications`)
  + стабильный контракт (DTO уже frozen). Delivery **явно deferred** (B5.6+). НЕ фейкать
  production-readiness доставки: никакого «фейкового воркера», никаких заглушек доставки в
  automation-пути.
- Когда delivery-контракт появится: wire durable requests в существующий `notifications`
  polling path (E11), НЕ форкать delivery-логику, backwards compat с legacy-строками
  (organization_id NULL, user_id legacy), тест что Automation requests consumable через
  `GET /pending`.

---

## 8. Hardcoded-recipient status

| Место | Статус |
|-------|--------|
| `infrastructure/consumers/sla_breach_consumer.py:89` | hardcoded `5055acf6-e7f2-4b9a-82f7-f19eba6caff6` — **production, legacy** |
| `infrastructure/consumers/compliance_check_consumer.py:90` | hardcoded — **production, legacy** |
| `infrastructure/consumers/checkpoint_reminder_consumer.py:95` | hardcoded — **production, legacy** |
| `config.py:77` `SYSTEM_USER_ID` | источник константы; system user **СУЩЕСТВУЕТ** в dev DB (`users` 1 row) → E5 проверка проходит; **seed-миграции нет** (grep migrations → 0 hits) — операционный чек для prod перед P8 |
| `services/automation/*` (S3/S4/S1/S2) | **hardcoded получателя НЕТ**: `SYSTEM_USER_ID` используется только как rejection-константа (никогда actor, никогда assignee — ADR-054 §2.9, I28) |
| fallback-цепочка S2 (role-pool → system user + audit) | sanctioned (N3), НЕ «hardcoded recipient» в смысле S7 |

**Решение S7**: hardcoded удаляется ТОЛЬКО из нового B5 NotificationGateway path (S7b —
адаптер не имеет права писать получателя, которого не передал caller; никакого
fallback'а/инференса внутри gateway). 3 legacy consumer'а — **S8** (P8/M4, plan §14
«Удаление hardcoded recipient»: AssignmentService заменяет во всех НОВЫХ строках;
существующие строки не мигрируются; system-user fallback остаётся последней ступенью).

---

## 9. Error model (граница `create_request`, v1)

| Кейс | Поведение / ошибка |
|------|--------------------|
| accepted | возвращает `UUID` новой строки (та же tx, что действие caller'а) |
| existing idempotent | stable no-op на уровне сервиса (reminder SENT / escalation job_key найден) — НЕ создаётся второй request, ошибки нет |
| conflicting duplicate (тот же dedup_key, другое содержимое) | `DuplicateCommand` (errors.py:134) или DB UNIQUE violation, поверх как `duplicate` |
| missing org | `SourceOrganizationMissing` (errors.py:344) — automation-request без org невозможен (I5/I17) |
| invalid recipient | `InvalidActorIdentity` (errors.py:393) / валидация UUID; `user_id=None` — ДОПУСТИМ (эскалация без получателя), НЕ ошибка |
| recipient unavailable | upstream (до gateway): `NoEligibleCandidate` / `CandidateUnavailable` / `InactiveMember` / `MissingRole` — request не создаётся |
| source org mismatch | `OrganizationMismatch` (errors.py:68) / `SourceOrganizationMismatch` (errors.py:368) — org сделки vs org request'а |
| unsupported type | `notification_type` — свободная строка(50) в v1; validation/registry — delivery-контракт (deferred) |
| invalid template | `template_key` — hint без registry в v1; validation deferred |
| persistence unavailable | rollback всей tx (one-command-one-transaction); DB/connection ошибка пробрасывается; повторная попытка — S6 retry (если действие через execute_job) |
| dependency unavailable | `MembershipCapabilityUnavailable` (errors.py:45, G0-B) — resolution-time, до gateway |
| permanent rejection | terminal state/event Notification domain (delivery-контракт, deferred) |

Базовый класс `AutomationError` (errors.py:23) несёт `code` — стабильные машинные коды для
всех вышеперечисленных.

---

## 10. Итог решений (S7a → S7b handoff)

| # | Решение |
|---|---------|
| D1 | **REUSE `notifications`** (additive extension) — новая `automation_notifications` таблица НЕ создаётся (freeze N1, plan §14, E11) |
| D2 | **Миграция 056 НУЖНА** (S7b): 10 additive колонок (§4.1) + partial UNIQUE dedup + composite `(organization_id, status)` + `user_id` drop NOT NULL; head 055 → 056; 052 не трогается; round-trip на реальном PG |
| D3 | **Delivery DEFERRED** (B5.6+): S7b пишет только durable writer + stable contract; production-readiness доставки не фейкается |
| D4 | **Hardcoded recipient**: S7b — ноль hardcoded в gateway path; legacy 3 consumer'а → S8 (P8/M4); E5 (system user exists) — подтверждён на dev DB |
| D5 | Recipient semantics: `user_id` resolved-at-creation; role-pool никогда не персистится; `user_id=None` допустим (056) |
| D6 | Retry: S6 владеет execution-retry; delivery-retry/attempts/failure — Notification domain (deferred); persist = ack trigger-ответственности |
| D7 | Error model по §9 (коды `AutomationError`) |

**Вне scope S7a (и S7b, если не указано):** consumers migration (S8), SLA/R5 (plan P6 —
`sla-overdue-checker` remediation, freeze-решение уже принято), public API (P9), ADR
acceptance (ADR-043/054 остаются Draft; G0-B реализация verified, но формальное принятие —
вне S7).

---

## 11. Resource addresses

| Что | Где |
|-----|-----|
| `NotificationRequest` DTO | `backend/services/automation/ports.py:180-235` |
| `NotificationGateway` Protocol | `backend/services/automation/ports.py:237-248` |
| S3 reminder boundary | `backend/services/automation/reminder_service.py:250-338` (send), `491-527` (builder) |
| S4 escalation boundary | `backend/services/automation/escalation_service.py:169-269` (trigger), `448-489` (builder) |
| Модель | `backend/models/notification.py` |
| Репозиторий/сервис (legacy) | `backend/repositories/notification_repository.py`, `backend/services/notification_service.py` |
| API (E11) | `backend/api/routes/notifications.py` (mount: `backend/api/router.py:47`, prefix `/notifications`) |
| Consumer'ы (legacy, hardcoded) | `backend/infrastructure/consumers/{sla_breach,compliance_check,checkpoint_reminder}_consumer.py` (registration `backend/main.py:126-139,194-208`) |
| SYSTEM_USER_ID | `backend/config.py:77` |
| Адаптеры (нет gateway) | `backend/infrastructure/automation/adapters.py`, `composition.py` |
| Test-only boundary | `backend/tests/unit/automation/test_s3_integration.py:133-154`, `test_execution_service.py:881-920,961-1010` |
| Миграции | `003_add_notifications.py`, `016_add_soft_delete_and_source_ref.py`, `052_notifications_organization_id.py` |
| Freeze N1–N5 | `docs/architecture/b5-automation-freeze.md:318-326` |
| Plan §14 | `docs/epics/program-b/b5-business-automation/implementation-plan.md:522-535` |
| Ошибки | `backend/services/automation/errors.py` |
| Event-контракты | `backend/services/automation/contracts.py:462-474` (`ReminderSentEvent`) |

---

## 12. Delivery contract (S7c — зафиксировано)

### 12.1 Delivery-status feedback (status vocabulary v1)

Доставка остаётся DEFERRED (D3, B5.6+), но **контракт стабилен уже в S7c**: физический статус
`notifications.status = 'pending'` именуется в контракте `requested` (`notification.requested.v1`).
Имя физического значения — single source: константа `REQUEST_STATUS_PENDING`
(`backend/infrastructure/automation/notification_gateway.py`) — legacy E11 (`GET /pending`)
совместим, семантика та же строка. Полный словарь статусов delivery-контракта:

| Event | Значение | Эмиттер |
|-------|----------|---------|
| `notification.requested.v1` | request durable-accepted, ожидает доставки (физически `status='pending'`) | Automation gateway — persist (S7b/S7c) |
| `notification.sent.v1` | доставка инициирована провайдеру | delivery runtime (ND2–ND5, реализован) |
| `notification.delivered.v1` | подтверждена доставка получателю | delivery runtime (ND2–ND5; только при sync-подтверждении — receipts НЕ фейкаются) |
| `notification.retryable_failed.v1` | временный provider failure → retry (attempts / next_attempt_at) | delivery runtime (ND2–ND5, реализован) |
| `notification.permanently_failed.v1` | terminal rejection → terminal state/event Notification domain | delivery runtime (ND2–ND5, реализован) |

Обязательные поля события: `producer`, `consumer`, `org` (`organization_id`), `notification_id`
(строка request'а), `source` (`source_aggregate_type`/`source_aggregate_id`), `status`,
`occurred_at` (I18 aware-UTC), failure classification (`code`/`reason` — error model §9, только
для failure-статусов), `causation_id`, `correlation_id` (traceability 056 — сохраняются при
`create_request`, test `test_causation_correlation_preserved`).

Инварианты S7:

- **Automation НЕ реагирует в S7**: ни один automation-компонент не подписан на
  `sent.v1`/`delivered.v1`/`retryable_failed.v1`/`permanently_failed.v1` — delivery-контур
  целиком собственность Notification domain (B5.6+); Automation пишет только `requested` (persist).
- **НЕТ reminder-completion coupling**: `delivered.v1` НЕ завершает и НЕ отменяет reminder;
  lifecycle reminder'а (S3: SENT + ack trigger-ответственности) полностью развязан с доставкой;
  delivery-failure НЕ перезапускает reminder trigger (S6 retry — execution, не delivery, §6);
  provider retry НЕ создаёт второй request (N4 dedup + UNIQUE backstop 056).

### 12.2 Delivery-scan контракт (durable handoff)

Delivery worker реализован (ND2–ND5) и читает automation-request'ы через
орг-scoped, read-only скан — без изменений схемы/контракта:

```sql
SELECT ... FROM notifications
WHERE organization_id = :org AND status = 'pending'
ORDER BY requested_at
```

- **org-изоляция (I28)**: скан org A не видит строки org B (test `test_delivery_scan_org_scope_isolated`).
- **Automation не трогает delivery-состояние**: после `create_request` `sent_at`/`read_at` остаются
  NULL, статус `pending` — доставка не вызывалась и не фейкается (D3-гард,
  `test_delivery_never_invoked_by_automation`).
- **N4 dedup держит скан однорядным** на request: retry возвращает ту же строку → нет риска
  дубль-доставки от execution-retries (`test_dedup_keeps_scan_single_row_per_request`).
- **Gateway command-only**: `create_request` — единственный публичный write-метод, никакого
  delivery-кода в automation-пути (`test_no_fake_delivery_worker_in_automation_path`).
- Доказательство контракта: `backend/tests/unit/automation/test_delivery_contract.py` (5 тестов).

---

## 13. Observability (S7c)

### 13.1 Metrics (plan §17.2; org-less — §11.2)

5 констант в `backend/services/automation/observability.py` — single source для gateway и
health-билдера (имена не могут разойтись):

| Метрика | Тип | Смысл |
|---------|-----|-------|
| `notification_requests_created_total` | counter | durable request-строки созданы |
| `notification_requests_deduplicated_total` | counter | idempotent dedup-хиты (N4: существующая строка, второй row не создан) |
| `notification_request_failures_total` | counter | rejected: disabled flag, validation, org-scope violations, conflicting duplicates, persistence |
| `notification_requests_pending` | gauge | pending (awaiting delivery) — delivery backlog |
| `notification_request_age` | gauge | возраст старейшего pending request (сек) |

High-cardinality rule (plan §11.2): **в именах/лейблах метрик НЕТ org/work id** — агрегатор
хранит plain counter names; org встречается ТОЛЬКО в bounded per-event log-сообщении, никогда
в метрике (тест `test_metric_names_never_embed_org_ids` + `test_no_org_or_work_labels`). Запись
идёт через `AutomationMetrics.increment/set_gauge` — замена на Prometheus-экспортер не трогает
сервисы.

### 13.2 Health snapshot (plan §17.3 extension)

- `NotificationHealthSnapshot` — org-less агрегат (I28-safe): `requests_enabled`, `pending_count`,
  `oldest_request_age_seconds` (None при пустой очереди; legacy rows без `requested_at` невидимы
  для age-gauge — `min` пропускает NULL).
- `NotificationHealthBuilder` — read-only observer: читает ТОЛЬКО org-less агрегаты через порт
  `NotificationRequestReader` (`count_pending`, `oldest_pending_requested_at` — никогда rows,
  никогда org-scoped); зеркалит snapshot в gauge-метрики (как `AutomationHealthBuilder`) — стабильный
  in-memory источник для алертов (freeze R6).
- `SQLAlchemyNotificationRequestReader` (production, тот же модуль gateway) — реализация порта;
  `ensure_utc` нормализует `requested_at` (I18, SQLite round-trip).
- **Флаг**: `requests_enabled` = `automation.notification-requests` — пока OFF, production gateway
  бросает `NotificationRequestsDisabled` (явный disabled-mode, **без silent drop**); health view
  сообщает флаг как есть — disabled pipeline не спутать с idle-but-enabled.
- Composition: `build_automation_composition(..., notification_requests_enabled=...)` wire'ит
  gateway с общим `AutomationMetrics` и `NotificationHealthBuilder`
  (`backend/infrastructure/automation/composition.py`).

### 13.3 Structured logging (%s only)

Gateway логирует каждое решение (stdlib `logging`, logger `automation.notification_gateway`):
`notification_request_created` / `notification_request_deduplicated` /
`notification_request_rejected` / `notification_request_org_mismatch` — поля
notification_id/org/type/dedup/source/reason/code. Правило: **ТОЛЬКО %s позиционные аргументы**
(никаких kwargs/f-string) — пинится AST-гардом `test_logging_calls_never_use_keyword_args`
(test_dispatch.py), покрытие расширено на `notification_gateway.py` (S7c). Org-id допустим в
сообщении (bounded, per-event), запрещён в metric labels (§13.1).

---

## 14. Gate evaluation (S7d — closure)

**Commit:** `docs(b5): S7 notification — tracker, gate evaluation` (этот слайс).
Полная evidence-матрица — `implementation-tracker.md` §S7.

### 14.1 Gate name (plan §18)

Отдельного gate «notification integration» в plan §18 НЕТ. Evidence N1
notification-request writer'а живёт под **G4 (частично)** (§16 P4), removal
condition флага `automation.notify` — «G6/G7: доставка проверена». Вердикт
разделён ровно по этому контуру (integration vs delivery runtime).

### 14.2 Вердикт

| Gate | Статус | Обоснование |
|------|:------:|-------------|
| **G4 — notification-request writer (N1) integration portion** | ✅ **CLOSED** | durable request persistence REAL на `notifications` (056) в tx caller'а; production `SQLAlchemyNotificationGateway` wired (composition, NO test double); org scope mandatory (I5/I17); dedup в DB (partial UNIQUE + org-namespaced ключи, N4); Reminder/Escalation атомарность; execution-retries не дублируют requests (ID3+N4); recipient-семантика (N3) валидирована; hardcoded recipient = 0 в gateway path (D4); delivery ownership зафиксирован (D3); observability (S7c) реализована; automation unit **721 passed**, `import main` OK, `alembic current == heads == 056` |
| **Delivery runtime gate (G6/G7, «доставка проверена»)** | 🔶 **runtime CLOSED / provider production OPEN** | delivery runtime реализован (ND2–ND5): миграция 057, claiming/attempt CAS, retry policy, recovery, `sent/retryable_failed/permanently_failed` статусы, events v1, observability + health (ND5); automation + consumers **1040 passed**, `import main` OK, alembic head 057; **НО** production-провайдер отсутствует — только `StubNotificationProvider` (non-production), seam `not_wired` гарантирует 0 fake-readiness, все delivery-флаги default off (enablement PENDING, G6/G7 removal condition не выполнена) |

**НЕ overstate:** закрыта INTEGRATION-часть (N1 writer + durable contract) и
delivery runtime (ND2–ND5). Открыт ТОЛЬКО production-провайдер (stub
non-production, `not_wired` seam, флаги off). Доставка — собственность
Notification domain, контракт зафиксирован в §12 (status vocabulary,
delivery-scan predicate, org-изоляция).

### 14.3 Что остаётся (S7d → ND1+)

- **Provider production adapter** — OPEN (ND5 gate): только `StubNotificationProvider`
  (non-production); seam `not_wired` (health `provider_configured=false`, runtime fail
  `unsupported_channel`) гарантирует 0 fake-readiness; delivery-флаги default off →
  enablement PENDING (G6/G7 removal condition).
- 3 legacy consumer'а (sla_breach:89, compliance_check:90, checkpoint_reminder:95)
  с hardcoded recipient `5055acf6-…` → **S8** (rewire на `execute_job`, per-consumer
  flag + отдельный rollback; org presence в payload; M3 coexistence; grep 0 hits).
- R5 (plan P6), public APIs (E8), ADR-043/054 acceptance (G6/G8) — вне S7.
