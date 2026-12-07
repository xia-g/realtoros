# WO: ACCOUNTING TARGET DDL

**Статус:** DRAFT — требует отдельного согласования Owner. **Не выполняется** в рамках
P0B. Миграции `098 → 098B → 099 → 100 → 101` accounting не создают и прав на неё не
выдают (D-7, `P0B_RESTORATION_WORK_ORDER.md` §8.2).

**Вход:** завершённый P0B — фазы 1–3 и вся цепочка `098 → 098B → 099 → 100 → 101`
(`098B` — обязательный шаг, а не опция) — и реестр `P0B_RESTORATION_WORK_ORDER.md` §16.2.

**Выход:** воспроизводимая из репозитория схема `accounting` с моделью Entity,
доказанной изоляцией, адресными runtime-правами и тестами — без удаления и перестройки
legacy-отношений до отдельного cutover.

---

## 1. Задачи и границы

| Входит | Не входит |
|---|---|
| Полный DDL целевых объектов accounting (37 логических таблиц + 3 view по Target Schema) | Любые изменения в P0B-миграциях `098`–`101`/`098B` |
| Модель Entity: `accounting_entity`, `entity_access`, `require_entity_scope`, политики RLS | `entity_id` в ledger и смена семантики `ledger_entries`/`posting_legs` (запрещено D-8) |
| Default ACL и адресные гранты runtime | Выдача прав «чтобы роутеры не получали `permission denied`» (AS-2) |
| Восстановление DDL 25 объектов, существующих только в основной БД | Удаление/перестройка 38 legacy-отношений до cutover (D-7) |
| Тесты изоляции Entity и прав | Исправление 22 проводок без ног (F-9 — диагностика, не миграция) |
| План переноса данных (backfill/dual-write/cutover) для move-in `obligation` | Закрытие `/control/*` — отдельный `WO_CONTROL_PLANE_AUTHZ.md` (F-4) |

**Зависимости, без которых WO не стартует:**

1. P0B закрыт: `090`…`097`, вся цепочка `098 → 098B → 099 → 100 → 101`, acceptance
   §15.5 зелёный (наборы `098` и `098B`), `init_runtime_privileges --verify-only` PASS.
2. `098B` выполнен и его acceptance §15.6.6 зелёный; без `098B` P0B не закрывается —
   `099` не проходит гейт блока 0, поэтому accounting-WO не стартует.
3. `WO_CONTROL_PLANE_AUTHZ.md` определяет actor/role для accounting-роутов (F-4) —
   до него accounting write-пути не открываются.
4. Решение Owner по F-10 (36 vs 37) и F-11 (`execution_budget_reservation`).
5. Роль `*_accounting` (AS-2) создаётся в этом WO, не раньше.

---

## 2. Инвентаризация (фаза A, read-only)

1. `pg_dump -s` каждого из 38 отношений в `docs/architecture/target-database/snapshots/`
   (артефакт, не SQL-миграция); фиксация `relfilenode`, `relacl`, `relrowsecurity`,
   числа строк, наличия `tenant_id`/`entity_id`.
2. Сверка трёх источников: canonical (0 объектов), legacy
   `backend/accounting/ddl/accounting_full_schema.sql` (9 таблиц), основная БД (38).
   Расхождения F-10/F-11/F-12 фиксируются как решения, а не «дорисовываются» в DDL.
3. Матрица «объект → решение»: **new / keep / move-in / retire / orphan**. Для каждого
   `keep` без DDL в репозитории — восстановленный DDL как отдельный файл, проверенный
   `pg_dump` diff.
4. Стоп: любой объект без решения или с расхождением колонок — WO не переходит к DDL.

---

## 3. Целевая модель Entity (фаза B)

Контракт (из §9 P0B, переносится целиком):

- каждая финансовая операция принадлежит **ровно одной** Accounting Entity;
- доступ пользователя к Entity проверяется **на сервере** по membership, а не по
  клиентскому `entity_id`/`role`;
- `app.bind_session(p_entity_ids uuid[])` только **сужает** доступ; GUC не является
  границей доверия (AS-1/T-GUC);
- политика `entity_access` не вызывает `require_entity_scope()` (устранённая
  рекурсия): скоуп вычисляется definer-функцией `app.require_entity_scope()`;
- неизвестная/пустая Entity — fail-closed (`42501`), а не «все Entity».

Создаётся в порядке: `CREATE` → constraints → indexes → RLS (`ENABLE`+`FORCE`) →
policies → grants → tests. Ни один `GRANT` не предшествует проверенной RLS (F-3).

---

## 4. Runtime-права (фаза C)

1. Каталог прав — по матрице §9.7 P0B, каждое право со строкой обоснования; объект без
   обоснования = `NONE`.
2. Default ACL ставится **до** первого `CREATE`: `REVOKE ALL` для runtime, затем
   адресные `GRANT`; `UPDATE/DELETE/TRUNCATE/REFERENCES/TRIGGER` — только там, где
   разрешены матрицей.
3. Роль `*_accounting` (NOLOGIN, NOINHERIT, CONNECTION LIMIT 0, без членства) — только
   для definer-функций; иначе функции остаются `SECURITY INVOKER` с RLS вызывающего.
4. Runtime не получает `BYPASSRLS`, `SUPERUSER`, членства в definer-ролях.
5. Проверка — расширение `init_runtime_privileges.py` и `run_automation_check`: любое
   лишнее право = именованный FAIL с командой ремонта.

---

## 5. Данные: backfill и cutover (фаза D)

1. Move-in (`public.obligations` → `accounting.obligation`): dual-write на время
   перехода, backfill пакетами по `id`, сверка `count` и контрольных сумм до/после;
   cutover — переключатель чтения, затем запись; откат — обратный переключатель.
2. `keep`-объекты не перестраиваются: только добавление `tenant_id`/RLS, если это
   отдельно одобрено; иначе изоляция через Entity.
3. `retire` (`ledger_entry`, `ledger_line`, `chart_of_accounts`) — только после
   переноса/архивирования и отдельного решения Owner.
4. Legacy-удаление — отдельный файл, падающий при `pg_dump` diff с момента снимка;
   `DROP SCHEMA … CASCADE` не применяется нигде.
5. 22 проводки без ног остаются как есть: отчёт «до = после», без «починки».

---

## 6. Миграции и порядок

Нумерация начинается после P0B (`102+`), один файл = один артефакт, идемпотентность
через `IF NOT EXISTS`/каталог, `psql -v ON_ERROR_STOP=1`. Порядок P0B не переоткрывается
и не «оптимизируется»: `098 → 098B → 099 → 100 → 101`; `102` применяется только на
состоянии после всей цепочки. Accounting-миграции не отменяют гейт блока 0 `099`
(составной FK и оба constraint-триггера остаются на месте).

| # | Файл | Содержание | Откат |
|---|---|---|---|
| 102 | `102_accounting_schema.sql` | `CREATE SCHEMA`, `accounting_entity`, `entity_access`; constraints; indexes | `DROP` только объектов, созданных 102 |
| 103 | `103_accounting_core_tables.sql` | keep/new таблицы, constraints, indexes (без прав) | то же, обратный порядок |
| 104 | `104_accounting_rls.sql` | `ENABLE`+`FORCE` RLS, политики Entity | `DROP POLICY`, `NO FORCE` |
| 105 | `105_accounting_acl.sql` | default ACL + адресные гранты; роль `*_accounting` | `REVOKE`, `DROP ROLE` при 0 зависимостях |
| 106 | `106_accounting_control_plane.sql` | actor/role из токена, аудит (после F-4) | выключение маршрутов флагом |

Правила: `102`–`104` без `GRANT`; единственное место ACL — `105`; тесты — после
каждого файла, не «в конце».

---

## 7. Приёмка (A-accounting)

1. Чистая БД из canonical + P0B + `102`…`106`: схема воспроизводится байт-в-байт
   по `pg_dump -s` (кроме `relfilenode`/ACL времени).
2. Изоляция Entity доказана тестами, а не описанием: пользователь Entity A не видит
   строки Entity B ни прямым `SELECT`, ни `JOIN`, ни view, ни функцией; подмена GUC не
   расширяет набор; отсутствие контекста — `42501`.
3. Каждое право runtime имеет строку каталога; `MISSING = 0`, `EXTRA = 0`.
4. Default ACL проверен на специально созданной таблице: без явного `GRANT` runtime не
   получает `UPDATE/DELETE/TRUNCATE`.
5. 38 legacy-отношений: снимок до/после совпадает; ничего не удалено без cutover.
6. Backfill/cutover: `count` и контрольные суммы совпадают; откат переключателя
   возвращает исходное чтение.
7. Rollback каждого файла прогнан на копии; после отката acceptance P0B остаётся
   зелёным.

---

## 8. Открытые решения Owner

| ID | Вопрос | Варианты |
|---|---|---|
| AC-1 | F-10: 36 или 37 таблиц в Target Schema | (a) 37 по реестру; (b) 36 с retire одного keep-объекта |
| AC-2 | F-11: `execution_budget_reservation` | (a) добавить в Target; (b) вывести и удалить после переноса |
| AC-3 | `retire` ledger-таблиц | (a) retire после переноса; (b) оставить как исторические read-only |
| AC-4 | Форма изоляции для keep-объектов без `tenant_id` | (a) Entity scope + RLS по `entity_id`; (b) отдельная колонка `tenant_id` (требует DDL-решения) |

Пока AC-1…AC-4 не решены, DDL `102`–`106` не пишется: документ фиксирует только
контракт и порядок.
