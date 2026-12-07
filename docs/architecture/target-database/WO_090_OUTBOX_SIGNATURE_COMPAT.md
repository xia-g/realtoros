# WO 090 — совместимость `outbox.mark_published` с реальной последовательностью миграций

**Статус:** подготовка WO. Файл `090_outbox_definer_role.sql` не изменён; DDL не применялся;
основная БД не затрагивалась. Решение о правке 090 — за Owner.

## 1. Наблюдаемое расхождение

| Источник | Сигнатура `outbox.mark_published` |
|---|---|
| `canonical_schema_bootstrap.sql:2118` | `(uuid, timestamptz, text, text)` — 4 аргумента |
| `091_outbox_definer_failure_path.sql:108,149,151` | создаёт 5-аргументную `(uuid, timestamptz, text, text, uuid)` и **удаляет** 4-аргументную (`DROP FUNCTION IF EXISTS`, строка 149) |
| `090_outbox_definer_role.sql:33` | `ALTER FUNCTION outbox.mark_published(uuid, timestamptz, text, text) OWNER TO outbox_definer` — жёстко 4 аргумента |
| Код Outbox, `backend/platform/database/<runtime>_publisher.py:143` | `SELECT outbox.mark_published(:event_id, :occurred_at, 'PUBLISHED', NULL, :tenant_id)` — 5 аргументов |
| Основная БД (read-only, 2026-12-06) | единственная перегрузка `(uuid, timestamptz, text, text, uuid)`, owner `outbox_definer` |

**Следствие.** 090 применима только к состоянию «сразу после bootstrap». После 091 4-аргументной
функции не существует, поэтому повторный прогон 090 (и любой прогон на основной БД) падает на
`ALTER FUNCTION ... (uuid, timestamptz, text, text)`: `function does not exist`. Проверенная ранее
disposable-БД собиралась как `bootstrap + 091..097`, то есть без 090, и этого дефекта не воспроизводила.

**Целевое состояние** — 5-аргументная функция (её вызывает код и она уже стоит в основной БД).
Новая перегрузка не нужна и запрещена: 090 не создаёт функций, она только назначает владельца.

## 2. Требуемая правка 090 (предложение, не применено)

Заменить в `090_outbox_definer_role.sql` жёсткие `ALTER FUNCTION` (строки 32–33) на
каталожный обход всех существующих перегрузок — без фиксированной сигнатуры:

```sql
DO $$
DECLARE
    v_fn record;
    v_n  int := 0;
BEGIN
    FOR v_fn IN
        SELECT p.oid::regprocedure AS sig
          FROM pg_proc p
          JOIN pg_namespace n ON n.oid = p.pronamespace
         WHERE n.nspname = 'outbox' AND p.proname = 'mark_published'
    LOOP
        EXECUTE format('ALTER FUNCTION %s OWNER TO outbox_definer', v_fn.sig);
        v_n := v_n + 1;
    END LOOP;
    IF v_n = 0 THEN
        RAISE EXCEPTION '090 STOP: outbox.mark_published is absent; apply canonical bootstrap or 091 first'
            USING ERRCODE = '42P01';
    END IF;
    RAISE NOTICE '090: mark_published overloads re-owned: %', v_n;
END;
$$;
```

Свойства:
- идемпотентна (повторное назначение того же владельца — no-op);
- работает и на 4-аргументном (bootstrap), и на 5-аргументном (после 091) состоянии;
- не меняет поведение Outbox, тело функций, права `EXECUTE` и ни одной строки данных;
- отсутствие функции — STOP, а не молчаливый пропуск;
- `claim_batch(int, int)` остаётся как есть: в bootstrap и в основной БД сигнатура совпадает.

Границы: файл 091 не меняется; перегрузка не добавляется; `GRANT EXECUTE` по-прежнему выдаёт 091
(строка 157), 090 остаётся владельческим шагом.

## 3. Проверки, которые должны сопровождать правку

| # | Проверка | Ожидание |
|---|---|---|
| 1 | Новая disposable БД: `bootstrap → 090 → 091 → 092 … 097` | обе миграции `RESULT: OK`, exit 0 |
| 2 | Повторный прогон 090 после 091 на той же БД | OK, `overloads re-owned: 1`, состояние каталога не изменилось |
| 3 | Сверка каталога до/после повторного прогона | `pg_proc.oid`, `proowner`, `proacl`, `prosrc` совпадают |
| 4 | Копия основной БД (не основная) | 090 OK и не вносит изменений, кроме отсутствующих владельцев |
| 5 | 090 на БД без `outbox.mark_published` | STOP `42P01`, никаких изменений |
| 6 | Outbox-путь: `SELECT outbox.mark_published($1,$2,'PUBLISHED',NULL,$5)` | выполняется, поведение не изменилось |

Проверки 1–3 и 5 выполнены на disposable-БД (см. отчёт Phase 2 от 2026-12-06); 4 и 6 —
после решения Owner о правке файла.

## 4. Что НЕ входит в этот WO

- Изменение тела `outbox.mark_published`, `claim_batch`, `mark_failed`.
- Выдача/отзыв прав `EXECUTE` и табличных прав `outbox_definer`.
- Любые действия с основной БД.
