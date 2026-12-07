# WI — audit runtime privileges: приведение WI-2 к утверждённой матрице

**Статус:** спецификация (2026-12-06). Ни код, ни БД не изменены; миграция не написана и не
применена; к основной БД подключений не было; коммитов и push нет.

**Основание:** решение Owner от 2026-12-06 — runtime на `audit.audit_records` получает только
`SELECT`, `INSERT`; `UPDATE`, `DELETE`, `TRUNCATE` запрещены; исправить не только матрицу
`NARROW_TABLE_PRIVS`, но и контроль запрещённых прав, и default privileges схемы `audit`;
отдельная миграция для уже развёрнутых БД обязательна, Python-матрицы недостаточно.

---

## 1. Измеренное состояние

### 1.1 Что записано

| Источник | Формулировка |
|---|---|
| `P0B_RESTORATION_WORK_ORDER.md:136-151` (§3.1) | посхемный default ACL: `audit` — `SELECT, INSERT`; `analytics` — `SELECT`; `public`/`app`/`outbox` — CRUD; там же прямо сказано, что WI-2 как последний писатель не должен отменять ограничения audit |
| `P0B_RESTORATION_WORK_ORDER.md:173-180` (§3.4) | `audit.audit_records` + все партиции — append-only; runtime `SELECT, INSERT`; запрещены `UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER` |
| `P0B_RESTORATION_WORK_ORDER.md:104` (§2.3 п.3) | уже зафиксировано: `ALTER DEFAULT PRIVILEGES IN SCHEMA audit REVOKE UPDATE, DELETE, TRUNCATE` — «единственное место, где audit-исключение зафиксировано; в матрице WI-2 его нет, то есть два источника истины» |
| `WO_ACCOUNTING_TARGET_DDL.md:111-117` (§3) | номера `102`–`106` зарезервированы Accounting Target WO — заняты, не наши |

Матрица утверждена. Расхождение — **в реализации**, а не в решении.

### 1.2 Что фактически в коде

`backend/scripts/init_runtime_privileges.py`:

| Строка | Что делает | Проблема |
|---|---|---|
| `:73` | `TABLE_PRIVS = ("SELECT","INSERT","UPDATE","DELETE")` | применяется ко всем таблицам пяти схем без исключений |
| `:76-85` | `NARROW_TABLE_PRIVS` | содержит `public.tenants`, `public.system_settings`, `public.tenant_configurations`, `app.knowledge_revisions`; **`audit.audit_records` отсутствует** |
| `:92-…` | `FORBIDDEN_TABLE_PRIVS` / `forbidden_checks()` | покрывает только `knowledge_revisions`; про `audit` проверки нет |
| `:263-286` | default privileges по схемам | одно правило CRUD для всех пяти схем → для `audit` и `analytics` выдаётся лишнее |

### 1.3 Что фактически в БД (замер `p0b_settings`, 2026-12-06)

```
information_schema.role_table_grants, audit.audit_records:
  <runtime>_rls : DELETE, INSERT, SELECT, UPDATE
pg_class: relrowsecurity = t, relforcerowsecurity = t
pg_policies: audit_append_allow(INSERT), audit_read_allow(SELECT),
             tenant_isolation_hard(ALL, RESTRICTIVE) — политики UPDATE нет
pg_trigger: trg_audit_tamper_proof (tgenabled = O)
```

### 1.4 Почему это дефект, а не косметика

При включённом и принудительном RLS **без** permissive-политики на `UPDATE` команда не падает:
она находит ноль строк, завершается успешно, и row-триггер `trg_audit_tamper_proof` не вызывается
(триггеры срабатывают на строках, а не на команде). Значит:

- «RLS не даёт обновить» ≠ «SQL-ошибка»;
- ошибка `42501` сегодня не возникает, потому что право `UPDATE` выдано;
- проверка «immutable» через `pytest.raises(DBAPIError)` ложна при наличии гранта и отсутствии
  UPDATE-политики.

Факт падения: `tests/integration/database/test_audit_immutability.py:178`
(`with pytest.raises(DBAPIError)`) → `Failed: DID NOT RAISE DBAPIError`.
После исправления привилегий тест обязан падать **на гранте** (`permission denied`, `42501`),
не на RLS.

---

## 2. Требуемое целевое состояние

| Объект | `SELECT` | `INSERT` | `UPDATE` | `DELETE` | `TRUNCATE` | `REFERENCES`/`TRIGGER` |
|---|---|---|---|---|---|---|
| `audit.audit_records` + партиции | да | да | **нет** | **нет** | **нет** | нет |
| будущие таблицы `audit` | да | да | нет | нет | нет | нет |
| `app.compliance_audits`, `app.agent_tool_calls` | да | да | да | да | нет | нет |
| `analytics` (в т.ч. будущие) | да | нет | нет | нет | нет | нет |

`audit` остаётся append-only и на уровне прав, и на уровне триггера — это две независимые линии
защиты, и обе должны быть в рабочем состоянии.

---

## 3. Изменения в `backend/scripts/init_runtime_privileges.py`

### 3.1 Узкая таблица

```python
NARROW_TABLE_PRIVS["audit.audit_records"] = ("SELECT", "INSERT")
```

Так же добавить партиции, если они перечисляются по каталогу (см. §4.2).

### 3.2 Посхемные default privileges (вместо одного CRUD-правила)

```python
DEFAULT_SCHEMA_PRIVS = {
    "public":    ("SELECT","INSERT","UPDATE","DELETE"),
    "app":       ("SELECT","INSERT","UPDATE","DELETE"),
    "outbox":    ("SELECT","INSERT","UPDATE","DELETE"),
    "audit":     ("SELECT","INSERT"),
    "analytics": ("SELECT",),
}
```

`ALTER DEFAULT PRIVILEGES` для `audit` дополнительно отзывает `UPDATE, DELETE, TRUNCATE`
(как и записано в `P0B_RESTORATION_WORK_ORDER.md:104`), а для `analytics` — `INSERT, UPDATE, DELETE`.

### 3.3 Контроль запрещённых прав

```python
FORBIDDEN_TABLE_PRIVS["audit.audit_records"] = ("UPDATE","DELETE","TRUNCATE","REFERENCES","TRIGGER")
```

`forbidden_checks()` уже возвращает named failures — расширить на `audit.*` и `analytics.*`,
чтобы `run_automation_check` показывал конкретное имя и команду починки, как это сделано для
`knowledge_revisions`.

Проверка обязана быть **двусторонней**: отсутствие ожидаемого права — ошибка, и **наличие лишнего
права — тоже ошибка** (сегодняшний дефект именно такой: `UPDATE`/`DELETE` есть, проверка молчит).
Расширение `forbidden_checks()` должно возвращать `EXTRA <schema>.<table>:<PRIV>` с ненулевым
кодом выхода `run_automation_check`; предупреждением это не считается.

Сфера проверки по каталогу: родитель, все партиции (`pg_inherits`) и `pg_default_acl` схемы
`audit`; для `analytics` — `INSERT/UPDATE/DELETE` как запрещённые (матрица §3.1 говорит «SELECT»).

### 3.4 Идемпотентность

Скрипт и сейчас «derive-from-catalog» и отзывает лишнее; после правки повторный запуск на уже
развёрнутой БД приводит ACL к целевому состоянию. Это не отменяет §4 (владелец требует миграцию).

---

## 4. Миграция `107_p0b_audit_runtime_privileges.sql`

Пишется в репозитории; применяется **только** к приёмочной БД по отдельному разрешению Owner.

### 4.1 Номер и место в цепочке

| Факт | Как проверено (2026-12-06) |
|---|---|
| последний файл в `backend/migrations/ddl/` — `101` (+ подшаг `098B`) | `ls` каталога |
| файлов `102`…`199` нет ни в дереве, ни в истории всех веток | `find`, `git log --all --diff-filter=A` |
| `102`–`106` зарезервированы `WO_ACCOUNTING_TARGET_DDL.md` (таблица §3, строки 113–117) | чтение документа |
| `107` свободен и других заявок на него нет | `grep` по `docs/` и `backend/` |

```
… → 098 → 098B → 099 → 100 → 101 → 107_p0b_audit_runtime_privileges.sql → (108 — posting WO)
```

Отдельный номер, а не `102`: две независимые работы не делят номера. `107` не зависит от объектов
posting WO и применяется первым в линейной цепочке приёмки.

### 4.2 Порядок применения

1. `DO`-блок: найти runtime-роль (параметр `runtime_role` либо каталог); если роли нет — **STOP**
   с именем, а не молчаливый пропуск.
2. `REVOKE UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER ON audit.audit_records FROM <runtime>;`
3. То же для всех существующих партиций (см. §4.4).
4. `ALTER DEFAULT PRIVILEGES IN SCHEMA audit REVOKE UPDATE, DELETE, TRUNCATE ON TABLES FROM <runtime>;`
5. `ALTER DEFAULT PRIVILEGES IN SCHEMA audit GRANT SELECT, INSERT ON TABLES TO <runtime>;`
6. **Проверка после `REVOKE`, в обе стороны** (`aclexplode`/`has_table_privilege`), для родителя и
   каждой партиции:
   - нет ожидаемого права (`SELECT`/`INSERT`) → `RAISE` с именем объекта и права;
   - есть запрещённое право (`UPDATE`/`DELETE`/`TRUNCATE`/`REFERENCES`/`TRIGGER`) → `RAISE`
     с перечнем лишних прав. Молчаливое «лишнее осталось» недопустимо: именно так сегодня и живёт
     дефект.
7. Проверка `pg_default_acl` для схемы `audit`: ровно `{SELECT, INSERT}`; любое лишнее право
   в default ACL → `RAISE`.
8. `COMMENT ON TABLE audit.audit_records` — ссылка на это WI (перезаписывается одинаково).
9. `RAISE NOTICE` с итогом: сколько партиций проверено, сколько прав отозвано.

Миграция — одна транзакция (`--single-transaction -v ON_ERROR_STOP=1`), как 090–101. Любой `RAISE`
откатывает миграцию целиком: частично суженных прав не остаётся.

### 4.3 Идемпотентность

| Свойство | Механизм |
|---|---|
| повторный запуск не падает | отсутствие объекта/права — no-op для `REVOKE`/`GRANT`; все шаги защищены `to_regclass` |
| повторный запуск не меняет состояние | проверки §4.2 п.6–7 читают каталог и при соответствии целевого набора ничего не пишут |
| результат проверяется после применения | отдельный `DO`-блок идёт **после** `REVOKE`, а не до |
| провал не оставляет полумер | одна транзакция; `RAISE` → rollback |
| двойной запуск = один результат | приёмка P10: второй прогон → «изменений 0», ACL идентичен |

### 4.4 Партиции — отдельное внимание

`audit.audit_records` партиционирована по `recorded_at`. Права на родителя **не** распространяются
на партиции: у каждой свой ACL. Поэтому:

- миграция обходит `pg_inherits` от родителя и отзывает права на каждой существующей партиции;
- default privileges схемы `audit` закрывают только те партиции, которые создаст роль-владелец
  default ACL; партиции, созданные другой ролью (deploy/admin), под это правило не попадут —
  поэтому в приёмке есть пункт «создать новую партицию и проверить её ACL».

### 4.5 Отклонение от CONVENTIONS и его основание

`CONVENTIONS.md` («Runtime privileges (WI-2)») требует, чтобы права инициализировались скриптом,
а не `GRANT` внутри миграции (DEC-BLK-SETTINGS-GRANTS, Option 2). Здесь Owner отдельным решением
потребовал миграцию для уже развёрнутых БД. Компромисс, который предлагается:

- миграция `107` содержит **только `REVOKE`** (сужение прав — fail-closed, безопасно) и проверки;
- `GRANT SELECT, INSERT` для будущих таблиц остаётся в скрипте и в `ALTER DEFAULT PRIVILEGES`;
- объявление целевого состояния — по-прежнему `init_runtime_privileges.py`; миграция — страховка
  для сред, где скрипт не перезапускали.

Это отклонение фиксируется здесь явно; при утверждении оно становится дополнением к DEC-BLK-SETTINGS-GRANTS,
а не молчаливым обходом.

---

## 5. Acceptance

Окружение — та же цепочка, что в `WO_POSTING_API_PRODUCTION.md` §9, с `107` после `101`.

| # | Проверка | Ожидание |
|---|---|---|
| P1 | `\dp audit.audit_records` под admin | у runtime ровно `SELECT, INSERT` (+ `USAGE` схемы) |
| P2 | `INSERT` строки audit под runtime | успех |
| P3 | `UPDATE audit.audit_records` под runtime | `permission denied for table audit_records`, SQLSTATE `42501` |
| P4 | `DELETE` под runtime | то же |
| P5 | `TRUNCATE` под runtime | то же |
| P6 | новая партиция, созданная deploy-ролью, затем `UPDATE` под runtime | `42501` (default ACL сработал) |
| P7 | `tests/integration/database/test_audit_immutability.py` | зелёный, отказ приходит с гранта |
| P8 | `python -m backend.scripts.run_automation_check --dsn "$RUNTIME_RLS_DSN"` | 0 нарушений; при искусственном `GRANT UPDATE` — named failure |
| P9 | `python -m backend.scripts.init_runtime_privileges --verify-only` | EXTRA = 0 по `audit` |
| P10 | повторный прогон `107` | без ошибок, ACL идентичен, `RAISE NOTICE` «изменений 0» |
| P11 | `audit_read_allow` / `audit_append_allow` / `tenant_isolation_hard` | политики на месте, RLS `ENABLE`+`FORCE` не сняты |
| P12 | искусственно вернуть `GRANT UPDATE` на **партицию** и прогнать `107` | миграция падает с перечнем лишних прав, транзакция откатывается |
| P13 | искусственно `ALTER DEFAULT PRIVILEGES … GRANT UPDATE` и прогнать `107` | падает на проверке `pg_default_acl`, default ACL не остаётся изменённым |
| P14 | до/после по `aclexplode` для всех пяти схем | изменились только объекты `audit`; `app`, `public`, `outbox`, `analytics` идентичны |

Отдельно фиксируется: `app.compliance_audits`, `app.agent_tool_calls` и `analytics` не должны
потерять свои права — проверка «до/после» по `aclexplode` для всех пяти схем (P14).

---

## 6. Rollback

1. Повторный `init_runtime_privileges` бесполезен (он приведёт к целевому состоянию), поэтому
   откат — осознанный `GRANT UPDATE, DELETE ON audit.audit_records TO <runtime>` + `ALTER DEFAULT
   PRIVILEGES ... GRANT`.
2. Откат означает потерю append-only на уровне прав и возвращает §1.4 (молчаливый no-op UPDATE).
3. Скрипт отката — `107_p0b_audit_runtime_privileges_rollback.sql`, отдельный файл, вручную, не в деплое.
4. Откат не удаляет объекты и не трогает RLS/триггеры: возвращаются только права.
5. После отката P3–P6 намеренно красные — это ожидаемое состояние, а не регресс; факт отката
   фиксируется в логе деплоя.

---

## 7. Границы

- Код и миграции не пишутся до отдельного согласования этого WI.
- Номер `107` закреплён за этим WI; `102`–`106` (Accounting Target WO) не пишутся и не применяются.
- Основная БД не изменяется; `p0b_settings` остаётся в кластере.
- Матрица ledger (`app.ledger_entries`, `app.posting_legs`) этим WI не затрагивается.
- Коммиты и push — только по отдельному разрешению Owner.

---

## 8. Открытые вопросы к Owner

| Вопрос | Предложение по умолчанию |
|---|---|
| Кто владелец default ACL схемы `audit` (deploy-роль или admin)? | deploy-роль, та же, что применяет 090–101 |
| Нужны ли `REFERENCES` на `audit` для FK из `app`? | нет; если появится — отдельное решение, а не «на всякий случай» |
| Ретеншн/партиции: кто создаёт новые партиции `audit`? | deploy-роль через `fn_ensure_partitions`; ACL закрывается default privileges |
