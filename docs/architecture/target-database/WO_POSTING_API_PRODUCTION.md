# WO — production Posting API: RFC 7807, `Idempotency-Key`, межтенантность

**Статус:** подготовка Work Order (2026-12-06). Код не изменён, DDL не написан, к основной БД
подключений не было, миграции 098–101 к ней не применялись, коммитов и push нет.
`backend/api/router.py` **не менялся**.

**Основание:** решения Owner от 2026-12-06 — F-9 ACCEPT; перенос endpoint в `backend/api/router.py`
разрешён как WO (не реализация); RFC 7807 утверждён единым внешним контрактом ошибок;
`Idempotency-Key` обязателен до подключения endpoint; четыре межтенантных сценария — часть
acceptance. Legacy-endpoint `backend/app/router.py` не переделывается.

---

## 1. Frame

Новый production endpoint создаёт проводку через `LedgerEntry`-агрегат и `PostgresLedgerEntryRepository`
(уже реализован, F-9 VERIFIED), но публикуется в production ASGI-приложении, с RFC 7807-ошибками,
обязательной идемпотентностью в tenant-контексте и проверяемой межтенантной изоляцией.

В scope входит:

1. `POST /api/v1/accounting/postings` в `backend/api/router.py`.
2. `GET /api/v1/accounting/postings/{entry_id}` — необходим для сценария «tenant B не видит проводку tenant A».
3. RFC 7807 как единственный формат ошибок этого endpoint (включая 404/409/422/401/403).
4. Таблица идемпотентности, атомарная с записью проводки.
5. Acceptance под реальной NOBYPASSRLS runtime-ролью.

Вне scope: изменение legacy `backend/app/router.py`; переделка `backend/api/routes/accounting.py`
(Product Layer API); изменение матрицы привилегий (это `WI_AUDIT_RUNTIME_PRIVILEGES.md`); проведение
сторно/реверса; чтение списка проводок с пагинацией (отдельный WO, если понадобится).

---

## 2. Измеренное состояние (факты)

### 2.1 Два ASGI-приложения и два роутера

| Приложение | Что монтирует | Префикс | Назначение |
|---|---|---|---|
| `backend.main:create_app` | `backend.api.router.api_router` (`backend/main.py:23,805`) | `/api/v1` (`backend/api/router.py:44`) | **production** |
| `backend.app.main` | `backend.app.router.{auth,client,deal,accounting,ai}_router` (`backend/app/main.py:53-58`) | `/api/v1` | legacy, на нём работают текущие 7 contract-тестов |

Следствие: существующий набор `tests/integration/app/test_accounting_posting_contract.py` проверяет
**не тот** маршрутизатор, который будет обслуживать production. Acceptance нового WO обязан поднимать
`backend.main:create_app`; иначе «зелёный» набор не доказывает ничего о production.

Проверено: `backend/api/router.py` содержит `clients_router`, `deals`, `properties`, `users`,
`knowledge`, `tenant_accounting` — модуля `accounting` (posting) в нём нет.

### 2.2 Форма ошибки в production сейчас

`backend/main.py:26,802` регистрирует `backend.core.error_handlers.register_error_handlers`, который
отдаёт `{"error": {"code", "message", "details"}}` (`backend/core/error_handlers.py:20-40`).
RFC 7807-обработчик уже существует — `backend/platform/errors/handlers.py:27-40`
(`Content-Type: application/problem+json`, модель `backend/platform/errors/problem_details.py:6-12`) —
но **не зарегистрирован** ни в одном приложении.

`DomainInvariantError` (`backend/platform/errors/base.py:21-32`) несёт `status_code=422` и
`code="DOMAIN_INVARIANT_VIOLATION"`; конкретный код `POSTING_INCOMPLETE` в нём не передаётся.

### 2.3 Идемпотентность

`backend/platform/idempotency/` содержит `middleware.py` и `store.py`: хранилище **в памяти процесса**,
ключ `X-Idempotency-Key`, без tenant-скоупа и без переживания рестарта; middleware не подключён в
`backend/main.py`. Для утверждённого контракта непригодно: два воркера дадут две проводки.

### 2.4 База

| Факт | Источник |
|---|---|
| `app.ledger_entries`, `app.posting_legs` под `FORCE RLS`; нарушение — STOP миграции | `098B_p0b_ledger_structural_integrity.sql:103-109` |
| F-9 проверяется deferred constraint trigger при `COMMIT` | `098` + `098B` (две функции, два триггера) |
| составной FK `(ledger_entry_id, tenant_id) → ledger_entries`, `RESTRICT` | `098B` (D-8) |
| у `app.ledger_entries.entry_number` нет `UNIQUE` — дубль по номеру возможен на уровне БД | `canonical_schema_bootstrap.sql` (`app.ledger_entries`) |
| `TenantContext` строится только из проверенного JWT (`tid`), заголовки tenant не принимаются | `backend/platform/session/dependencies.py:9-64` |
| UoW биндит контекст через `app.bind_session` | `backend/platform/database/uow_dependency.py` |

---

## 3. Контракт API

### 3.1 `POST /api/v1/accounting/postings`

Заголовки: `Authorization: Bearer <jwt>` (обязателен, `tid` в токене), `Idempotency-Key: <string 8..128>`
(обязателен), `Content-Type: application/json`.

```json
{
  "description": "Оплата по договору 12/2026",
  "deal_id": "0f1c…-uuid",
  "legs": [
    {"account_number": "51",  "debit_amount": "500000.00", "credit_amount": "0.00"},
    {"account_number": "62",  "debit_amount": "0.00", "credit_amount": "500000.00"}
  ]
}
```

| Поле | Правило |
|---|---|
| `description` | 1..500 символов, обязателен |
| `deal_id` | опционален; если передан — сделка обязана принадлежать tenant вызывающего, иначе **404** (не 403) |
| `legs` | минимум 2; `account_number` 1..32; суммы — `NUMERIC(15,2)`, не `float` (в legacy — `float` в `backend/app/schemas.py:77-80`) |
| `legs[*]` | ровно одна сторона > 0; `debit == credit` по сумме; сумма > 0 |
| тело | `extra="forbid"`; `tenant_id` в теле запрещён |

Ответ `201 Created`:

```json
{"id": "…", "tenant_id": "…", "description": "…", "deal_id": null,
 "total_debit": "500000.00", "total_credit": "500000.00"}
```

Суммы — строка с двумя знаками (сериализация `Decimal`), чтобы не терять точность в JSON.

### 3.2 `GET /api/v1/accounting/postings/{entry_id}`

`200` — та же форма, что ответ создания, плюс `legs[]`. Чужая или отсутствующая проводка — одинаковый
`404` (`POSTING_NOT_FOUND`): существование чужого объекта не подтверждается.

### 3.3 Коды ответов

| Код | Когда | `type` / `code` |
|---|---|---|
| `201` | проводка создана | — |
| `200` | повтор с тем же ключом и тем же телом | тело первого ответа, заголовок `Idempotent-Replayed: true` |
| `400` | нет `Idempotency-Key`, ключ короче 8 или длиннее 128 | `invalid-request` / `IDEMPOTENCY_KEY_INVALID` |
| `401` | нет/невалиден Bearer, нет `tid` | `unauthenticated` / `TOKEN_INVALID` |
| `403` | роль не имеет права создавать проводку | `forbidden` / `POSTING_FORBIDDEN` |
| `404` | `deal_id`/`entry_id` вне tenant или не существует | `not-found` / `POSTING_REFERENCE_NOT_FOUND`, `POSTING_NOT_FOUND` |
| `409` | тот же ключ, другое тело | `idempotency-conflict` / `IDEMPOTENCY_KEY_REUSED` |
| `422` | F-9 нарушен (домен или триггер `23514`) | `domain-invariant-violation` / `POSTING_INCOMPLETE` |
| `422` | ссылка на несуществующий/чужой счёт (`23503`) | `domain-invariant-violation` / `POSTING_REFERENCE_INVALID` |
| `422` | схема тела (pydantic) | `invalid-request` / `VALIDATION_ERROR` + `errors[]` |

---

## 4. RFC 7807 — обязательный контракт ошибок

Тело ошибки (все коды из §3.3):

```json
{
  "type": "domain-invariant-violation",
  "title": "Posting is incomplete",
  "status": 422,
  "detail": "Posting must contain balanced debit and credit legs",
  "code": "POSTING_INCOMPLETE",
  "instance": "/api/v1/accounting/postings",
  "request_id": "…"
}
```

Правила:

1. `Content-Type: application/problem+json` для всех ошибок этого endpoint.
2. `type` — короткий slug (не URL), как в утверждённом примере Owner; `code` — машинно-читаемый
   внутренний код (`POSTING_INCOMPLETE`, `POSTING_REFERENCE_INVALID`, `IDEMPOTENCY_KEY_REUSED`, …).
3. `title` и `detail` — человекочитаемые, без текста исключений БД, без имён таблиц и SQL.
4. `request_id` — из контекста запроса (`backend/core/logging`), чтобы лог и ответ сходились.
5. Внутренние коды сохраняются как расширение `code`; это не отменяет `type`.
6. Legacy `backend/app/router.py` остаётся с `{detail:{error:{code,message}}}`: тест на новую форму
   обязан бить в production-приложение, а не в legacy.

Требуемая реализация (минимальная): в `backend/api/` — хелпер `problem(...) -> JSONResponse` и
обработчики для `RealtorOSError`/`DomainInvariantError`/`RequestValidationError`, зарегистрированные
**на production-приложении**. Глобальный `{"error": …}`-обработчик сохраняется для остальных
consumer'ов; изменение общего формата ошибок платформы в этот WO не входит (риск регрессии).

---

## 5. Идемпотентность

### 5.1 Модель данных (миграция `108`, только проект — не применять)

Номер `108` закреплён за этой работой после проверки реестра (см. §9); `102`–`106` заняты
`WO_ACCOUNTING_TARGET_DDL.md` и здесь не используются.

```sql
CREATE TABLE IF NOT EXISTS app.posting_idempotency_keys (
    tenant_id           uuid        NOT NULL REFERENCES public.tenants(id) ON DELETE CASCADE,
    operation           text        NOT NULL,          -- привязка ключа к типу операции
    idempotency_key     text        NOT NULL CHECK (length(idempotency_key) BETWEEN 8 AND 128),
    request_fingerprint text        NOT NULL,          -- sha256 канонического JSON тела
    state               text        NOT NULL CHECK (state IN ('IN_PROGRESS','COMPLETED')),
    ledger_entry_id     uuid        NULL,              -- заполняется в той же транзакции
    response_status     smallint    NULL,              -- сохранённый результат ответа
    response_body       jsonb       NULL,              -- тело, которое получил первый запрос
    created_at          timestamptz NOT NULL DEFAULT now(),
    completed_at        timestamptz NULL,
    CONSTRAINT uq_posting_idempotency_tenant_op_key
        UNIQUE (tenant_id, operation, idempotency_key),
    CONSTRAINT ck_posting_idempotency_operation
        CHECK (operation IN ('record_posting')),
    CONSTRAINT ck_posting_idempotency_completed
        CHECK (state = 'IN_PROGRESS'
               OR (state = 'COMPLETED' AND ledger_entry_id IS NOT NULL
                   AND response_status IS NOT NULL AND response_body IS NOT NULL)),
    CONSTRAINT fk_posting_idempotency_entry
        FOREIGN KEY (ledger_entry_id, tenant_id)
        REFERENCES app.ledger_entries (id, tenant_id) ON DELETE RESTRICT
);
ALTER TABLE app.posting_idempotency_keys ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.posting_idempotency_keys FORCE  ROW LEVEL SECURITY;
CREATE POLICY posting_idempotency_isolation ON app.posting_idempotency_keys
    USING (tenant_id = app.require_tenant_id())
    WITH CHECK (tenant_id = app.require_tenant_id());
CREATE INDEX IF NOT EXISTS ix_posting_idempotency_created_at
    ON app.posting_idempotency_keys (created_at);
```

Права runtime: `SELECT, INSERT, UPDATE` (нужен перевод `IN_PROGRESS → COMPLETED`), `DELETE` — только
ретеншн-задаче под admin-ролью. `TRUNCATE/REFERENCES/TRIGGER` — отозваны (правило WI-2).

Ключ уникален **в пределах tenant и типа операции**: `UNIQUE (tenant_id, operation, idempotency_key)`.
Одинаковый ключ для `record_posting` и для будущей другой операции — это разные ключи; повтор
в другом тенанте — тоже разные ключи. `operation` пишется кодом endpoint'а, а не приходит от клиента.

Ретеншн — не хардкод: ключ `accounting.idempotency_retention_hours` в `public.system_settings`
(реестр `backend/core/settings/registry.py` + seed), default 24, диапазон 1..168, tenant-overridable.

### 5.2 Алгоритм (одна транзакция)

```
BEGIN;  -- UoW: app.bind_session(tenant, actor); operation = 'record_posting' (константа кода)
1. INSERT INTO posting_idempotency_keys (tenant_id, operation, idempotency_key, fingerprint, state)
   VALUES (…, 'record_posting', …, 'IN_PROGRESS')
   ON CONFLICT (tenant_id, operation, idempotency_key) DO NOTHING RETURNING id;
2a. строка вставлена → создаём проводку (ledger_entries + все posting_legs), затем
    UPDATE keys SET state='COMPLETED', ledger_entry_id=…, response_status=201,
    response_body=<тело ответа>, completed_at=now(); COMMIT; 201.
2b. конфликт → SELECT … FOR UPDATE по (tenant_id, operation, key)
    (ждём завершения конкурентной транзакции):
    - fingerprint совпадает, state='COMPLETED' → 200 + сохранённый response_body,
      Idempotent-Replayed: true; новых строк в ledger_entries/posting_legs нет;
    - fingerprint совпадает, state='IN_PROGRESS' → блокировка ждёт COMMIT/ROLLBACK первой;
      после COMMIT — ветка выше, после ROLLBACK строка исчезла → повтор как первый запрос;
    - fingerprint не совпадает → 409 IDEMPOTENCY_KEY_REUSED, ROLLBACK, ничего не записано.
3. Любое исключение на шагах 1–2 → ROLLBACK всей транзакции: ни ключа, ни проводки,
   ни сохранённого ответа.
```

Свойства, которые обязаны выполняться:

| Свойство | Механизм |
|---|---|
| повтор после сетевого сбоя не создаёт вторую проводку | уникальный индекс + `ON CONFLICT` |
| гонка двух одновременных запросов с одним ключом | вторая транзакция блокируется на строке ключа и читает результат первой |
| откат первой транзакции не «съедает» ключ | строка ключа откатывается вместе с транзакцией, повтор проходит как первый |
| ключ нельзя переиспользовать с другим телом → **409** | `request_fingerprint` (sha256 канонизированного JSON: сортировка ключей, `Decimal` → строка) |
| ключ уникален в tenant и привязан к операции | `UNIQUE (tenant_id, operation, idempotency_key)`; `operation` — константа endpoint'а, не поле запроса |
| ключ, проводка и результат ответа атомарны | все три записи в одной транзакции; `ck_posting_idempotency_completed` запрещает `COMPLETED` без `ledger_entry_id`/`response_body` |
| ответ на повтор идентичен первому | тело берётся из `response_body`, а не пересчитывается |

Отдельно: `entry_number` генерируется на сервере; при коллизии `23505` — один retry, затем `409`.

---

## 6. Межтенантные сценарии (обязательная часть acceptance)

Подготовка: два tenant (`A`, `B`), в каждом сделка (`deal_A`, `deal_B`) и по пользователю. Запросы
идут под NOBYPASSRLS runtime-ролью, `tid` — из JWT.

| № | Сценарий | Ожидание |
|---|---|---|
| T1 | `deal_id = deal_A`, токен tenant B | `404 POSTING_REFERENCE_NOT_FOUND`; в `app.ledger_entries`/`posting_legs` не добавлено ни строки; ключ идемпотентности не зафиксирован как `COMPLETED` |
| T2 | `GET /postings/{entry_A}` токеном tenant B | `404 POSTING_NOT_FOUND` (не 403) |
| T3 | `POST` с `legs`, ссылающимися на счёт/сущность tenant A, токен tenant B | `422 POSTING_REFERENCE_INVALID` (или `404`, если объект адресуется по id); ни одной частичной строки |
| T4 | `PATCH`/изменение чужой проводки | endpoint изменения не существует → `405`; прямой `UPDATE` под runtime — `permission denied` (привилегии ledger) + RLS не даёт строк |

Проверки отсутствия частичных записей — по фактическому `count(*)` в `app.ledger_entries`,
`app.posting_legs` и `app.posting_idempotency_keys` до/после каждого отказа.

---

## 7. Атомарность

1. `ledger_entries`, все `posting_legs` и строка ключа пишутся **в одной транзакции** одной UoW
   (`PostgresLedgerEntryRepository` уже вставляет их в `uow.session`).
2. F-9 проверяется deferred-триггером на `COMMIT`: невалидная проводка откатывает и ключ.
3. `IntegrityError 23514/23503` → `422` по §3.3, без «половины» проводки.
4. Любое исключение после вставки ключа — `rollback` UoW; повтор с тем же ключом проходит как первый.

---

## 8. F-9 сохраняется (не пересматривается)

| Инвариант | Где |
|---|---|
| минимум две ноги | `backend/domains/accounting/models.py:46-79` + триггер `098` |
| присутствуют `debit` и `credit` | там же |
| суммы равны и > 0 | там же |
| одна транзакция на проводку | §7 |
| запись/удаление запрещены после фиксации | триггеры `098B` (`BEFORE UPDATE OR DELETE`) |

Ни одно из утверждённых ограничений не ослабляется ради нового endpoint.

---

## 9. Migration order и номера

### 9.1 Проверка реестра (2026-12-06)

| Факт | Как проверено |
|---|---|
| В `backend/migrations/ddl/` последний номер — `101` (+ подшаг `098B`) | `ls` каталога |
| Файлов с номерами `102`…`199` нет ни в рабочем дереве, ни в истории всех веток | `find`, `git log --all --diff-filter=A` |
| `102`–`106` зарезервированы `WO_ACCOUNTING_TARGET_DDL.md` (таблица §3, строки 111–117) | чтение документа |
| Других документов, резервирующих `107`/`108`, нет | `grep` по `docs/` и `backend/` |
| Alembic-цепочка независима (`backend/migrations/versions/001_canonical_schema_baseline`) | каталог `versions/` |

### 9.2 Закреплённые номера

| Номер | Работа | Файл | Зависит от |
|---|---|---|---|
| `102`–`106` | `WO_ACCOUNTING_TARGET_DDL.md` — **не наша работа, не трогаем** | `102_accounting_schema.sql` … `106_accounting_control_plane.sql` | P0B `101` |
| **`107`** | `WI_AUDIT_RUNTIME_PRIVILEGES.md` — сужение прав `audit` | `107_p0b_audit_runtime_privileges.sql` (+ `_rollback.sql`) | `101`, WI-2 |
| **`108`** | этот WO — таблица идемпотентности | `108_posting_idempotency.sql` (+ `_rollback.sql`) | `101`, `107` (порядок цепочки) |

`108` технически не зависит от объектов `107`, но применяется после него: цепочка приёмки
линейна, и `107` идемпотентна при повторе.

### 9.3 Порядок применения

```
canonical_schema_bootstrap.sql
  → 090 → 091 → 092 → 093 → 094 → 095 → 096 → 097
  → 098 → 098B → 099 → 100 → 101
  → 107_p0b_audit_runtime_privileges.sql
  → 108_posting_idempotency.sql
  → init_runtime_privileges (повторный запуск, идемпотентный)
```

Правила:

1. Каждый файл — одна транзакция (`psql --single-transaction -v ON_ERROR_STOP=1`), как 090–101.
2. `107` и `108` идемпотентны: повторный запуск не меняет ACL/объекты и не падает.
3. `108` **не** выдаёт права: ACL `app.posting_idempotency_keys` выдаёт `init_runtime_privileges`
   (единственный владелец матрицы прав), миграция только создаёт объект и его контракт.
4. Каждая миграция заканчивается проверкой каталога; провал проверки — `RAISE`, транзакция
   откатывается целиком, цепочка останавливается (fail-closed).
5. Применение — только к приёмочной БД (`p0b_settings` или disposable). Основная БД не участвует;
   `102`–`106` не пишутся и не применяются.

## 10. Acceptance

Окружение: отдельная БД (`p0b_settings` либо новая disposable), цепочка
bootstrap → 090–097 → WI-2 → 098 → 098B → 099 → 100 → 101 → 107 (audit privileges) → 108 (idempotency) → повторный
`init_runtime_privileges`. Основная БД не участвует; 098–101 к ней не применяются.

```bash
# 1. роли и привилегии
python -m backend.scripts.init_runtime_privileges --verify-only --dsn "$RUNTIME_RLS_DSN"
python -m backend.scripts.run_automation_check --dsn "$RUNTIME_RLS_DSN"

# 2. контракт и изоляция — на production-приложении (`test_posting_api_production.py` — новый файл WO)
.venv/bin/python -m pytest tests/integration/app/test_posting_api_production.py -q -p no:randomly

# 3. прежний legacy-контракт не сломан
.venv/bin/python -m pytest tests/integration/app/test_accounting_posting_contract.py -q -p no:randomly
```

Матрица тестов (все — под NOBYPASSRLS runtime-ролью и `backend.main:create_app`):

| # | Проверка |
|---|---|
| A1 | валидная проводка → `201`, строки в обеих таблицах, `total_debit == total_credit` |
| A2 | повтор с тем же ключом и телом → `200`, `Idempotent-Replayed: true`, `count(*)` не вырос |
| A3 | повтор с тем же ключом, другим телом → `409 IDEMPOTENCY_KEY_REUSED` |
| A4 | 10 конкурентных запросов с одним ключом (`asyncio.gather`) → ровно одна проводка, один `201`, остальные `200` |
| A5 | повтор после отката первой транзакции → проходит как первый (`201`) |
| A6 | ключ tenant A не конфликтует с тем же ключом tenant B → обе проводки созданы |
| A7–A10 | T1–T4 из §6 |
| A11 | нет `Idempotency-Key` → `400 IDEMPOTENCY_KEY_INVALID`, записей нет |
| A12 | несбалансированные ноги / одна нога / нулевые суммы → `422 POSTING_INCOMPLETE`, записей нет |
| A13 | форма ошибки: `Content-Type: application/problem+json`, поля `type/title/status/detail/code` на месте |
| A14 | `viewer` → `403`; отсутствие Bearer → `401` |
| A15 | после отказов `count(*)` по трём таблицам равно исходному |
| A16 | условие 1: тот же ключ + другое тело → `409`, `count(*)` не вырос, ключ остаётся в состоянии первого запроса |
| A17 | условие 2: ключ уникален в tenant **и** в операции — `record_posting` и вторая операция с тем же ключом не конфликтуют (`UNIQUE (tenant_id, operation, idempotency_key)`) |
| A18 | условие 3: сбой внутри транзакции (искусственный `RAISE` после вставки ключа) → нет строки ключа, нет проводки, нет `response_body`; повтор проходит как первый |
| A19 | откат `108_..._rollback.sql` на копии → таблица удалена, `ledger_entries`/`posting_legs` не изменились |

Дополнительно: `git diff --check`, ruff/mypy по затронутым файлам.

---

## 11. Rollback

| Шаг | Откат | Что остаётся |
|---|---|---|
| `108_posting_idempotency.sql` | `108_posting_idempotency_rollback.sql`: `DROP TABLE app.posting_idempotency_keys` | проводки в `ledger_entries`/`posting_legs` (append-only, не удаляются); endpoint не откатывается автоматически |
| код endpoint'а | удалить маршрут из `backend/api/router.py`, вернуть прежний набор роутеров | схема БД без таблицы ключей |
| `107` (audit) | см. `WI_AUDIT_RUNTIME_PRIVILEGES.md` §6 — это `GRANT`, а не удаление | RLS/триггеры не трогаются |

Правила откатa:

1. `DROP TABLE` допустим: таблица создана в `108`, других зависимостей у неё нет (FK `posting_legs`
   → `ledger_entries` не затрагивается). Перед `DROP` — `SELECT count(*)` и запись числа в лог:
   удаление ключей означает, что повтор запроса клиента создаст вторую проводку.
2. Откат `108` **не** удаляет проводки, созданные с его участием: append-only сильнее отката схемы.
3. Скрипт отката не запускается автоматически и не входит в деплой; выполняется вручную с указанием БД.
4. Сквозной откат цепочки (`101 → 090`) не предусмотрен: 090–101 — утверждённый P0B.

## 12. Границы работ (для исполнителя)

- `backend/api/router.py` — единственная точка подключения; legacy `backend/app/router.py` не трогать.
- Миграция `108` пишется в репозитории и применяется **только** к приёмочной БД. `107` — по
  `WI_AUDIT_RUNTIME_PRIVILEGES.md`; `102`–`106` не трогаются.
- Основная БД не изменяется; 098–101 к ней не применяются.
- `p0b_settings` остаётся в кластере.
- WI-2 audit correction специфицируется отдельно (`WI_AUDIT_RUNTIME_PRIVILEGES.md`), в этом WO не применяется.
- Коммиты и push — только по отдельному разрешению Owner.

---

## 13. Решения, принятые в этом WO по умолчанию (меняются одной строкой)

| Вопрос | Значение по умолчанию | Почему |
|---|---|---|
| путь endpoint | `/api/v1/accounting/postings` (тот же, что legacy) | клиенты уже знают путь; версия API не меняется |
| `GET` проводки | добавлен в scope | без него сценарий T2 нечем проверить |
| заголовок | `Idempotency-Key` (не `X-Idempotency-Key`) | утверждено Owner; legacy-middleware не используется |
| привязка ключа | `UNIQUE (tenant_id, operation, idempotency_key)`, `operation='record_posting'` — константа кода | условие Owner №2 |
| отсутствие ключа | `400`, а не «создать без идемпотентности» | ключ объявлен обязательным |
| `type` | короткий slug, не URL | пример Owner |
| суммы в JSON | строки `Decimal` | `float` теряет копейки на крупных суммах |
| ретеншн ключей | 24 ч, ключ `accounting.idempotency_retention_hours` | CONVENTIONS: без нового хардкода |
| статус повтора | `200` + `Idempotent-Replayed: true` | отличает повтор от создания, не ломает клиентов |
