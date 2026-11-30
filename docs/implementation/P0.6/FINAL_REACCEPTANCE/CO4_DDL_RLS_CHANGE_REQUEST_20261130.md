# CO-4 — DDL / RLS change request (ветка B), 2026-11-30

Статус: **ОЖИДАЕТ РЕШЕНИЯ OWNER. Не применять.**
Основание: решение Owner от 2026-11-30 — DDL/RLS freeze = ACTIVE, CO-4 разрешён только
в ветке A (без DDL/RLS). Этот документ описывает остаток, который в ветке A недостижим.

## 1. Что уже сделано в ветке A (без DDL/RLS, незакоммичено)

`backend/platform/database/postgres_publisher.py`:

- `mark_published(event_id, occurred_at, tenant_id)` — перед вызовом definer-функции
  доказывает принадлежность строки тенанту запросом с явным предикатом
  `tenant_id = :tenant_id`; при `tenant_id = None` или чужой строке —
  `OutboxEventNotVisibleError`, строка остаётся `PROCESSING`.
- `mark_failed(...)` — предикат `tenant_id = :tenant_id` добавлен в SELECT, в UPDATE
  retry-пути и в UPDATE dead-letter-пути; проверка `row["tenant_id"] != tenant_id`
  как второй барьер. Никакой чтения/записи чужой строки даже при соединении,
  обходящем RLS.

`backend/infrastructure/canonical_outbox_repository.py` — `mark_published` передаёт
тенант события из результата claim; без тенанта ack отклоняется (fail-closed).

Предикаты живут в SQL, а не в RLS-политике, поэтому работают и под суперюзером.
Привилегии publisher не менялись.

## 2. Измеренное состояние (одноразовая БД из canonical bootstrap, 2026-11-30)

| Проверка | Результат |
|---|---|
| `pg_roles` содержит `outbox_definer` | **нет** (есть только `realtoros` superuser, `realtoros_rls` NOBYPASSRLS) |
| Владелец `outbox.claim_batch`, `outbox.mark_published` | **`postgres`** (суперюзер), не `outbox_definer` |
| Политика `outbox_definer_cross_tenant_access` | PERMISSIVE, `TO public`, `USING (true)` на `outbox_events` и всех партициях и на `outbox_dead_letter` |
| Политика `tenant_isolation_hard` | RESTRICTIVE, `tenant_id = app.require_tenant_id()` |
| `090_outbox_definer_role.sql` применён к кластеру | **нет** |

Следствия:

1. **Definer-путь существует только формально.** Раз роль не создана, блок bootstrap
   «ownership becomes real once the role exists» не сработал: `SECURITY DEFINER`-функции
   исполняются с правами суперюзера `postgres`, то есть с полным обходом RLS. Любой, кто
   может вызвать `outbox.mark_published`, может подтвердить событие любого тенанта.
   Это и есть структурная часть IR-06, которую нельзя закрыть кодом.
2. **`outbox.mark_published` не принимает тенант.** Проверка владельца в коде (§1) —
   единственный барьер; она живёт в процессе worker'а, а не в БД. Второй барьер в БД
   требует изменения сигнатуры функции (DDL).
3. **Путь отказа не имеет definer-функции.** `attempts`, `next_attempt_at` и запись в
   `outbox.outbox_dead_letter` делает код прямым DML под ролью приложения. Перенос внутрь
   definer-функции требует новой функции, а ей нужен `INSERT` на `outbox.outbox_dead_letter`,
   которого в `090` нет (там только `SELECT, UPDATE ON outbox.outbox_events`).
4. **Политику `outbox_definer_cross_tenant_access` менять не требуется.** Она permissive,
   но `tenant_isolation_hard` — RESTRICTIVE, поэтому для роли без `BYPASSRLS` итоговое
   условие = `tenant_id = app.require_tenant_id()`; политика `USING(true)` ничего не
   расширяет. Она опасна только для суперюзера/`BYPASSRLS`, которые обходят RLS и без неё.
   В предлагаемый объём изменений RLS-политики **не входят**.

Вывод: ветка A исчерпана. Остаток требует изменений ролей/ownership (п.3.1), новой
definer-функции (п.3.2), сигнатуры существующей функции (п.3.3) и отзыва прямых грантов
(п.3.4). Все четыре пункта — ветка B.

## 3. Предлагаемые изменения (diff, НЕ применён)

Файл: `backend/migrations/ddl/091_outbox_definer_failure_path.sql` (новый).

### 3.1 Роль `outbox_definer` — существующим скриптом, без правок

```sql
\i backend/migrations/ddl/090_outbox_definer_role.sql
```

`090` уже создаёт `CREATE ROLE outbox_definer NOLOGIN NOINHERIT BYPASSRLS` и переводит на
неё владение `outbox.claim_batch` и `outbox.mark_published`. Новых ролей не вводится.
`BYPASSRLS` здесь обязателен: definer читает outbox вне тенант-контекста сессии, изоляцию
обеспечивает предикат внутри функции (§3.2, §3.3).

### 3.2 Новая definer-функция для пути отказа

```sql
CREATE OR REPLACE FUNCTION outbox.mark_failed(
    p_event_id        uuid,
    p_occurred_at     timestamptz,
    p_tenant_id       uuid,
    p_status          text,          -- 'FAILED' | 'DEAD_LETTER'
    p_error           text,
    p_attempts        int,
    p_next_attempt_at timestamptz DEFAULT NULL
) RETURNS integer
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = outbox, app, pg_temp
AS $$
DECLARE
    v_rows int;
BEGIN
    IF p_tenant_id IS NULL THEN
        RAISE EXCEPTION 'mark_failed: tenant id is required' USING ERRCODE = '22023';
    END IF;
    IF p_status NOT IN ('FAILED', 'DEAD_LETTER') THEN
        RAISE EXCEPTION 'mark_failed: unsupported status %', p_status USING ERRCODE = '22023';
    END IF;

    UPDATE outbox.outbox_events
       SET status          = p_status,
           attempts        = p_attempts,
           last_error      = p_error,
           next_attempt_at = CASE WHEN p_status = 'FAILED' THEN p_next_attempt_at END,
           claimed_at      = NULL,
           claimed_by      = NULL,
           locked_until    = NULL
     WHERE event_id = p_event_id
       AND occurred_at = p_occurred_at
       AND tenant_id = p_tenant_id
       AND status = 'PROCESSING';
    GET DIAGNOSTICS v_rows = ROW_COUNT;

    IF v_rows <> 1 THEN
        RAISE EXCEPTION 'mark_failed: event % is not a PROCESSING event of tenant %',
            p_event_id, p_tenant_id USING ERRCODE = 'P0002';
    END IF;

    IF p_status = 'DEAD_LETTER' THEN
        INSERT INTO outbox.outbox_dead_letter (
            event_id, occurred_at, tenant_id, aggregate_type, aggregate_id, aggregate_seq,
            event_type, event_version, event_payload, dead_letter_reason, last_error
        )
        SELECT event_id, occurred_at, tenant_id, aggregate_type, aggregate_id, aggregate_seq,
               event_type, event_version, event_payload, 'MAX_ATTEMPTS_EXCEEDED', p_error
          FROM outbox.outbox_events
         WHERE event_id = p_event_id AND occurred_at = p_occurred_at
           AND tenant_id = p_tenant_id
        ON CONFLICT DO NOTHING;
    END IF;

    RETURN v_rows;
END;
$$;
```

Требуемый грант (его нет в `090`):

```sql
GRANT INSERT ON outbox.outbox_dead_letter TO outbox_definer;
ALTER FUNCTION outbox.mark_failed(uuid, timestamptz, uuid, text, text, int, timestamptz)
    OWNER TO outbox_definer;
```

### 3.3 Тенант внутри `mark_published`

```sql
CREATE OR REPLACE FUNCTION outbox.mark_published(
    p_event_id uuid, p_occurred_at timestamptz, p_outcome text,
    p_error text DEFAULT NULL, p_tenant_id uuid DEFAULT NULL
) RETURNS void ... -- тело прежнее + проверка до UPDATE:
--   IF p_tenant_id IS NULL OR NOT EXISTS (
--        SELECT 1 FROM outbox.outbox_events
--         WHERE event_id = p_event_id AND occurred_at = p_occurred_at
--           AND tenant_id = p_tenant_id)
--   THEN RAISE EXCEPTION ... ERRCODE = 'P0002'; END IF;
```

Пятый аргумент с `DEFAULT` сохраняет совместимость с текущими 4-аргументными вызовами;
проверка в теле делает барьер обязательным и в БД, а не только в worker'е.

### 3.4 Отзыв прямого DML у publisher

```sql
REVOKE ALL ON outbox.outbox_events, outbox.outbox_dead_letter FROM <runtime_role>;
GRANT EXECUTE ON FUNCTION outbox.claim_batch(int, int) TO <runtime_role>;
GRANT EXECUTE ON FUNCTION outbox.mark_published(uuid, timestamptz, text, text, uuid) TO <runtime_role>;
GRANT EXECUTE ON FUNCTION outbox.mark_failed(uuid, timestamptz, uuid, text, text, int, timestamptz)
    TO <runtime_role>;
```

`<runtime_role>` — роль, под которой работает worker. Сейчас это не отдельная роль:
все прогоны идут под `realtoros` (superuser) или `realtoros_rls`. Отзыв имеет смысл только
после того, как worker переведён на отдельную `NOSUPERUSER NOBYPASSRLS NOLOGIN`-роль
с `LOGIN`-двойником — это deployment-изменение, а не DDL, и в этот запрос не входит.

## 4. Порядок применения (после одобрения)

1. `090` — роль и ownership (идемпотентен, `IF NOT EXISTS`/`ALTER`).
2. `091` — `mark_failed`, `GRANT INSERT`, ownership; затем `mark_published` с тенантом.
3. Код: `postgres_publisher` переключается на `outbox.mark_failed(...)` вместо прямого DML
   (одна правка, поведение снаружи не меняется: статусы, `attempts`, backoff, DLQ те же).
4. Отзыв прямых грантов (п.3.4) — последним, после зелёного прогона шага 3.
5. Пере-базирование canonical bootstrap на `090`+`091` — отдельным решением Owner,
   canonical DDL в этом запросе не правится.

Риск на каждом шаге обратим: шаги 1–2 аддитивны, шаг 3 — один файл, шаг 4 — `GRANT` обратно.

## 5. Модель угроз

| Угроза | Сейчас | После ветки B |
|---|---|---|
| Worker подтверждает/валит событие чужого тенанта | Только проверка в коде; в БД definer исполняется как суперюзер | Предикат тенанта внутри definer-функции, второй барьер в БД |
| Компрометация worker'а даёт чтение/запись всех outbox-строк | Да: прямые гранты на таблицы + суперюзер-definer | Нет: у роли только `EXECUTE` узких функций |
| Ошибка в definer-функции обходит RLS | Да, при владельце-суперюзере | Да, `BYPASSRLS` у definer сохраняется, но объём ограничен телами трёх функций |
| Расширение прав | — | Не расширяется: `GRANT`-ов больше, чем нужно для трёх функций, нет |

## 6. Rollback

```sql
-- функции
DROP FUNCTION IF EXISTS outbox.mark_failed(uuid, timestamptz, uuid, text, text, int, timestamptz);
-- mark_published: восстановить 4-аргументную версию из canonical bootstrap
\i backend/migrations/ddl/canonical_schema_bootstrap.sql   -- только блок S9.9 (функция)
-- гранты
GRANT SELECT, UPDATE ON outbox.outbox_events TO <runtime_role>;
GRANT SELECT, INSERT, UPDATE ON outbox.outbox_dead_letter TO <runtime_role>;
REVOKE INSERT ON outbox.outbox_dead_letter FROM outbox_definer;
-- роль (только если она не владеет функциями)
ALTER FUNCTION outbox.claim_batch(int, int) OWNER TO postgres;
ALTER FUNCTION outbox.mark_published(uuid, timestamptz, text, text) OWNER TO postgres;
DROP ROLE IF EXISTS outbox_definer;
```

Код откатывается одним `git revert` правки `postgres_publisher`: старая версия
(`mark_failed` прямым DML, `mark_published` без тенанта) продолжает работать с
4-аргументной функцией. Данные не мигрируют, поэтому откат не требует backfill.

## 7. Что нужно от Owner

1. Разрешить ветку B в объёме §3.1–3.3 (роль, две функции, `GRANT INSERT` definer'у).
2. Отдельно решить по §3.4 и deployment-роли worker'а: без этого прямой DML у приложения
   остаётся, и находка IR-06 закрыта только на уровне кода.
3. Разрешить или отклонить пере-базирование canonical bootstrap (§4 п.5).
