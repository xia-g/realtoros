# DEF-P06F-OUTBOX-MAINT-001 — fn_retire_partition несовместима с canonical bootstrap

| Поле | Значение |
|---|---|
| ID | DEF-P06F-OUTBOX-MAINT-001 |
| Дата | 2026-11-30 |
| Severity | Major (maintenance/retention path outbox неработоспособен; data-path CO-4 не затронут) |
| Статус | OPEN — вариант B реализован по решению Owner, но **недостаточен**: найден четвёртый блокер (§9) |
| Классификация | Отдельный blocker / change request. **Не входит** в CO-5 и не является частью пяти пунктов §7.1 (решение Owner 2026-11-30) |
| Где обнаружено | Targeted regression `tests/integration/database/test_outbox_maintenance_functions.py`, введён по замечанию 3 review Antigravity по CO-4 |
| DDL/RLS freeze | ACTIVE; hotfix не применён |
| Production | не затронут, readiness не подтверждена |

## 1. Симптом

На БД, созданной только из `backend/migrations/ddl/canonical_schema_bootstrap.sql`:

- `SELECT outbox.fn_retire_partition('outbox_events_y2000m01', 'public')` →
  `column "target_schema" of relation "partition_maintenance_log" does not exist` (SQLSTATE 42703).
- `SELECT outbox.fn_retire_old_partitions(6)` падает по той же причине: функция делегирует
  в `fn_retire_partition`.
- `SELECT outbox.fn_ensure_partitions(...)` — PASS, дефект его не затрагивает.

Проверено под привилегированной сессией (definer-функции; вопрос видимости строк не участвует).
Строк в `outbox.partition_maintenance_log` не появляется: функция не доходит до INSERT.

## 2. Причина — тройное расхождение внутри одного файла bootstrap

Таблица — `canonical_schema_bootstrap.sql:2023-2035`:

- `:2027` — `row_count BIGINT NOT NULL`;
- `:2029` — `performed_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()`;
- `:2030` — `performed_by TEXT NOT NULL DEFAULT current_user`;
- `:2033-2034` — `CHECK (action IN ('CREATED', 'DETACHED', 'ARCHIVED', 'DROPPED', 'REFUSED'))`;
- колонок `target_schema`, `executed_at`, `executed_by` нет.

Функция — `canonical_schema_bootstrap.sql:2211-2235` (`outbox.fn_retire_partition`,
`SECURITY DEFINER`, маркер `[S9.11]`), INSERT на `:2229-2231`:

```
INSERT INTO outbox.partition_maintenance_log (
    partition_name, action, target_schema, executed_at, executed_by
) VALUES (
    p_partition_name, 'DETACH_AND_RELOCATE', p_target_schema, clock_timestamp(), current_user
);
```

Расхождения:

1. INSERT называет несуществующие колонки `target_schema`, `executed_at`, `executed_by`
   (первое падение, SQLSTATE 42703).
2. INSERT не задаёт `row_count`, который объявлен NOT NULL (второе падение, SQLSTATE 23502).
3. Литерал `'DETACH_AND_RELOCATE'` не проходит CHECK таблицы (третье падение, SQLSTATE 23514).

Дефект не внесён CO-4 и не внесён миграцией 091: миграция 091 меняет только роль
`outbox_definer` и функции `claim_batch` / `mark_published` / `mark_failed`.
Противоречие присутствует в bootstrap независимо от 091 и воспроизводится на любой БД,
поднятой из canonical bootstrap без накопленных миграций.

`outbox.fn_retire_old_partitions` (`canonical_schema_bootstrap.sql:2237+`, маркер `[S9.12]`)
наследует дефект: единственный путь удаления — вызов `fn_retire_partition`.

## 3. Влияние

| Объект | Результат |
|---|---|
| `outbox.fn_ensure_partitions` | PASS |
| ownership / права SECURITY DEFINER функций | PASS |
| `outbox.fn_retire_partition` | FAIL — bootstrap contract mismatch |
| `outbox.fn_retire_old_partitions` | FAIL — зависимый дефект |
| CO-4 `claim_batch` / `mark_published` / `mark_failed` | не затронуты, приёмка CO-4 (06da2f8) остаётся в силе |
| Retention/архивация партиций outbox | не работает на любой БД из bootstrap |
| Production readiness | не подтверждена; maintenance-путь outbox нельзя объявлять исправным |

## 4. Что уже сделано (в рамках разрешённого)

- Добавлен диагностический тест `tests/integration/database/test_outbox_maintenance_functions.py`:
  - `test_ensure_partitions_creates_ahead` — PASS;
  - `test_ensure_partitions_requires_existing_parent` — PASS;
  - ownership-проверка SECURITY DEFINER функций — PASS;
  - `test_retire_partition_moves_and_logs` и `test_retire_old_partitions_sweeps_expired_only` —
    `strict=True` xfail с причинами в `reason` и в модульном docstring (`:1-19`, `:65`, `:140`);
  - очистка в `finally` сохраняется: временные партиции и строки лога удаляются, dev-БД
    остаётся чистой.
- DDL, bootstrap, RLS-политики, CHECK и структура таблицы не изменялись.
- Обходных изменений в тесте нет: xfail фиксирует факт, а не маскирует его; strict-режим
  упадёт, если функции начнут проходить без снятия маркера.

## 5. Требуемое решение Owner (не выполнено)

Исправление требует изменения DDL — запрещено freeze. Ниже точное содержание вариантов;
применение любого из них не начинать без отдельного решения Owner.

Общая часть: имена колонок и ограничений фактической схемы —
`outbox.partition_maintenance_log(log_id, partition_name, action, row_count, archive_object,
performed_at, performed_by, detail)`, ограничение `ck_partition_maintenance_action`.

### Вариант A — править функцию, таблицу не трогать

Файл `backend/migrations/ddl/canonical_schema_bootstrap.sql:2211-2235`, тело
`fn_retire_partition` целиком (замена существующего):

```sql
CREATE OR REPLACE FUNCTION outbox.fn_retire_partition(
    p_partition_name TEXT,
    p_target_schema  TEXT DEFAULT 'outbox_archive'
)
RETURNS VOID
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_row_count BIGINT;
BEGIN
    IF to_regclass(format('outbox.%I', p_partition_name)) IS NULL THEN
        RAISE EXCEPTION USING ERRCODE = 'P0002',
            MESSAGE = format('Partition outbox.%I does not exist', p_partition_name);
    END IF;

    EXECUTE format('SELECT count(*) FROM outbox.%I', p_partition_name) INTO v_row_count;
    EXECUTE format('ALTER TABLE outbox.outbox_events DETACH PARTITION outbox.%I', p_partition_name);
    EXECUTE format('ALTER TABLE outbox.%I SET SCHEMA %I', p_partition_name, p_target_schema);

    INSERT INTO outbox.partition_maintenance_log (
        partition_name, action, row_count, archive_object, detail
    ) VALUES (
        p_partition_name, 'DETACHED', v_row_count, p_target_schema, 'DETACH_AND_RELOCATE'
    );
END;
$$;
```

Плюсы: меняется одна функция, схема аудита не расширяется. Минусы: историческое значение
`DETACH_AND_RELOCATE` сохраняется только в `detail`; сигнатура и права не меняются.
`fn_retire_old_partitions` править не нужно — она делегирует.

### Вариант B — править таблицу, функцию не трогать

Отдельная DDL-миграция поверх bootstrap (не менять сам bootstrap):

```sql
ALTER TABLE outbox.partition_maintenance_log
    ADD COLUMN target_schema TEXT,
    ADD COLUMN executed_at  TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    ADD COLUMN executed_by  TEXT        NOT NULL DEFAULT current_user,
    ALTER COLUMN row_count DROP NOT NULL,
    DROP CONSTRAINT ck_partition_maintenance_action,
    ADD CONSTRAINT ck_partition_maintenance_action
        CHECK (action IN ('CREATED', 'DETACHED', 'ARCHIVED', 'DROPPED', 'REFUSED',
                          'DETACH_AND_RELOCATE'));
```

Плюсы: функция и её текущее поведение/литерал сохраняются. Минусы: расширяется аудит-схема,
появляются две пары семантически дублирующих колонок (`performed_at/by` и `executed_at/by`),
`row_count` теряет NOT NULL (слабее аудит), старые строки получают `executed_*` = момент ALTER.

Для обоих: diff, угрозы, rollback-план и решение Owner — обязательны до применения.

### Вариант C — не исправлять в bootstrap, оставить xfail до P1

Зафиксировать дефект как известный, maintenance-путь outbox объявить недоступным
(retention не запускать), устранить в рамках отдельного change request вместе с решением
о retention/archive-политике. Плюс: freeze не нарушается. Минус: архивация партиций остаётся
нерабочей; накопление партиций outbox придётся ограничивать эксплуатационно.

## 5a. Сверка docstring с фактическим кодом (2026-11-30)

| Модуль | Ожидаемый контракт | Фактическое поведение | Вывод |
|---|---|---|---|
| `backend/infrastructure/automation/adapters.py` | emitter идемпотентен по `event_id` через `ON CONFLICT (id) DO UPDATE` | SQL содержит `ON CONFLICT (id) DO UPDATE` (`:206`, `:372`), тесты automation зелёные | docstring верен, не менялся |
| `backend/services/knowledge/security/xml_detector.py` | три паттерна: закрывающий тег CRITICAL, `]]>` HIGH, открывающий блок HIGH | `patterns.py:120-128` совпадает ровно, включая набор контейнеров; имя finding получает суффикс тега (`xml_detector.py:41`) | docstring верен, не менялся |
| `backend/services/deal_context_resolution/property_resolver.py` | приоритет cadastral → address → DRAFT; без адреса и кадастра — отказ; `UNKNOWN`/NULL-площадь только DRAFT | код возвращает `NOT_FOUND` без сущности; DDL CHECK `:901-910` допускает `UNKNOWN`/NULL только при `DRAFT` | docstring верен, не менялся |
| `backend/infrastructure/automation/sla_scan.py` | `ds.status IN (pending, active, warning)`, `d.deal_stage NOT IN (COMPLETED, CANCELLED, ARCHIVED)`, `d.deleted_at IS NULL` | SQL `:97-102` совпадает ровно | docstring приведён к псевдонимам `ds/d` |

Расхождение теста с кодом, обнаруженное при сверке: `backend/tests/unit/knowledge/
test_knowledge_runtime_tenant_chain.py:215` создаёт `CanonicalOutboxRepository` через
`__new__` и задавал только `_publisher`/`_occurred_at`, тогда как `__init__` (CO-4) также
инициализирует `_tenant_id` (`backend/infrastructure/canonical_outbox_repository.py:39`).
Продакшн-код верен; устарела тестовая обвязка — в фикстуру добавлено `repo._tenant_id = {}`,
утверждения не менялись. `backend/tests/unit`: 3077 passed, 11 skipped.


## 6. Воспроизведение

```
cd realtoros
DB=<disposable DB из canonical_schema_bootstrap.sql>
SECRET_KEY=devsecret \
DATABASE_URL="postgresql+asyncpg://realtoros:realtoros@127.0.0.1:5432/$DB" \
.venv/bin/python -m pytest tests/integration/database/test_outbox_maintenance_functions.py -q
# ожидаемо: 3 passed, 2 xfailed
```

Убрать `strict=True` у двух retire-тестов — воспроизводится FAIL с SQLSTATE 42703.

## 7. Ссылки

- `backend/migrations/ddl/canonical_schema_bootstrap.sql:2023-2035` — таблица
  `outbox.partition_maintenance_log`.
- `backend/migrations/ddl/canonical_schema_bootstrap.sql:2211-2235` — `fn_retire_partition`.
- `backend/migrations/ddl/canonical_schema_bootstrap.sql:2237+` — `fn_retire_old_partitions`.
- `backend/migrations/ddl/091_outbox_definer_failure_path.sql` — CO-4 ветка B, дефект не вносит.
- `tests/integration/database/test_outbox_maintenance_functions.py` — свидетельство.

## 8. Попытка применения варианта B (разрешение Owner, DEV ONLY)

Разрешено: новая идемпотентная миграция по варианту B; обновление `fn_retire_partition`
только в части соответствия новой структуре таблицы; проверка отсутствия дубликатов;
обновление двух strict-xfail тестов. Bootstrap, RLS-политики, роли, grants и production
не затрагивались.

Выполнено:

1. `backend/migrations/ddl/092_partition_maintenance_log_v2.sql` — идемпотентная
   миграция: `target_schema TEXT`, `executed_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()`,
   `executed_by TEXT NOT NULL DEFAULT current_user`, `row_count DROP NOT NULL`,
   замена `ck_partition_maintenance_action` с добавлением `DETACH_AND_RELOCATE`.
   Каждый шаг под catalog-guard; повторный прогон — no-op (проверено: два применения подряд).
   Bootstrap не редактировался.
2. `fn_retire_partition` — **изменение не требуется**: тело уже вставляет ровно
   `target_schema, executed_at, executed_by` и `action = 'DETACH_AND_RELOCATE'`
   (`canonical_schema_bootstrap.sql:2229-2231`), то есть соответствует новой структуре
   таблицы. Ни тело, ни сигнатура, ни владелец не менялись.
3. Проверка на отсутствие дубликатов — добавлена в `test_retire_partition_moves_and_logs`:
   повторный retire того же имени падает с SQLSTATE `P0002` и **не** добавляет строку
   в `partition_maintenance_log` (ровно одна строка на операцию).
4. Оба strict-xfail сняты, проверяются точные значения: `action = 'DETACH_AND_RELOCATE'`,
   `target_schema = 'public'` / `'outbox_archive'`, `row_count IS NULL`,
   `archive_object IS NULL`, `detail IS NULL`, `executed_at/performed_at IS NOT NULL`,
   `executed_by = performed_by = владелец функции`.

Проверки (одноразовая БД из canonical bootstrap + 091 + 092 + временное расширение
`action`, см. §9):

```
5 passed in 0.34s     # повторный прогон: 5 passed in 0.36s
```

БД после прогона чистая: партиций 18 → 18, строк в `partition_maintenance_log` — 0,
объектов в `outbox_archive` — 0.

## 9. Новый блокер: `action` не вмещает `'DETACH_AND_RELOCATE'` (SQLSTATE 22001)

Вариант B в §5 не покрывает четвёртый дефект: в canonical bootstrap колонка
объявлена как `action VARCHAR(16) NOT NULL` (`canonical_schema_bootstrap.sql:2023-2035`),
а литерал `'DETACH_AND_RELOCATE'` — 19 символов. После применения 092 вставка падает не на
CHECK, а раньше — на длине:

```
asyncpg.exceptions.StringDataRightTruncationError: value too long for type character varying(16)
```

То есть миграция 092 без расширения колонки оставляет `fn_retire_partition`
неработоспособной; вариант B в утверждённой редакции **сам по себе не закрывает дефект**.

Минимально необходимое дополнение (в границу «новая идемпотентная миграция по варианту B»
не входит, применено только в диагностической БД, не в 092):

```sql
ALTER TABLE outbox.partition_maintenance_log
    ALTER COLUMN action TYPE VARCHAR(32);
```

Почему 32, а не TEXT: сохраняет исходную VARCHAR-семантику и покрывает все значения CHECK
(`CREATED`, `DETACHED`, `ARCHIVED`, `DROPPED`, `REFUSED`, `DETACH_AND_RELOCATE`);
расширение ширины VARCHAR без CHECK-изменения — не переписывание данных.
Альтернативы, если ширина важнее: (а) `DETACH_AND_RELOCATE` уложить нельзя никак — только
расширение; (б) вариант A по §5 (но тогда теряется историческое значение `action`,
решение Owner против этого и было принято).

Статус: **решено 2026-11-30.** Owner разрешил dev-only миграцию 092 с расширением
`action` до `VARCHAR(32)`; шаг внесён в `092_partition_maintenance_log_v2.sql`
(идемпотентный catalog-guard) и проверен на чистой БД `co6_maint_v2`
(bootstrap + 091 + 092 дважды): retire-тесты — 5 passed.

## 10. Наблюдение по аудиту (не дефект, для §3.4)

`fn_retire_partition` — SECURITY DEFINER, поэтому `executed_by` / `performed_by`
записываются от имени владельца функции (`postgres`), а не вызывающего сеанса.
Раньше это маскировалось падением вставки. Это тот же класс ограничения, что
компенсация worker (§3.4, отдельное deployment-решение); тест фиксирует поведение
явно, сравнивая с `pg_get_userbyid(proowner)`.
