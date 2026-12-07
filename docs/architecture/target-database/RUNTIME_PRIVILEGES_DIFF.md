# RUNTIME_PRIVILEGES_DIFF — фактическое состояние против матрицы WI-2

Дата: 2026-12-05. База: host 127.0.0.1:5432, PostgreSQL 18.6, database oid **68042**
(имя скрыто фильтром секретов), роль администратора oid 16393.
Аудит только на чтение: все сессии `default_transaction_read_only=on`, `--apply` не запускался.

Матрица: `backend/scripts/init_runtime_privileges.py` (`SCHEMAS`, `NARROW_TABLE_PRIVS`,
`ALWAYS_REVOKED`, `FORBIDDEN_TABLE_PRIVS`, `required_checks`).
Снимок каталога снят теми же функциями `desired_privileges()` / `current_state()`.

## 1. Сводка

| Объект | В матрице | Фактически | MISSING | EXTRA |
|---|---|---|---|---|
| Схемы (USAGE) | 5 | 5 | 0 | 0 |
| Таблицы | 403 | 405 | 0 | **2** |
| Последовательности | 2 | 2 | 0 | 0 |
| Функции (EXECUTE) | 149 | 149 | 0 | 0 |

## 2. MISSING

Нет. Все требуемые матрицей права выданы.

## 3. EXTRA (нарушение контракта)

```
public.knowledge_revisions:DELETE
public.knowledge_revisions:UPDATE
```

Причина: до исправления ключ матрицы называл только `app.knowledge_revisions`,
поэтому `public.knowledge_revisions` попадала под общий CRUD. Код уже исправлен и
проверен на `p0_final`; на этой БД исправление **не применялось**.

Подтверждение детектором (read-only):

```
$ python -m backend.scripts.init_runtime_privileges --verify-only --dsn <runtime>
  MISSING public.knowledge_revisions:UPDATE (must be revoked)
  MISSING public.knowledge_revisions:DELETE (must be revoked)
RESULT: MISSING 2
```

## 4. UNEXPECTED — расхождения на уровне контрактов

**U-1. Default ACL выдаёт CRUD будущим таблицам.**
`pg_default_acl` содержит 35 записей для runtime-роли: по 5 схемам
(`public`, `app`, `audit`, `analytics`, `outbox`) — `SELECT/INSERT/UPDATE/DELETE`
на таблицы (`r`), `USAGE/SELECT` на последовательности (`S`), `EXECUTE` на функции (`f`).
Следствие: таблица, созданная заново в `public`, снова получит `UPDATE/DELETE`;
узкое правило `NARROW_TABLE_PRIVS` действует только на уже существующие объекты.

**U-2. Матрица WI-2 противоречит `P0_RUNTIME_IDENTITY.sql` по аудиту.**
`docs/architecture/target-database/P0_RUNTIME_IDENTITY.sql` отзывает
`UPDATE, DELETE, TRUNCATE` на таблицах схемы `audit` — существующих партициях (строка 22)
и через `ALTER DEFAULT PRIVILEGES` для будущих (строка 25), — а матрица WI-2 даёт им общий CRUD.
На этой БД P0-файл не применён, поэтому фактические `UPDATE/DELETE` на `audit.*`
не являются нарушением применённого контракта, но повторный `--apply` после P0
вернёт их обратно.

**U-3. P0-объекты отсутствуют.**
`app.login_membership` — 0, роли `*_tenant_status*` — 0, отзывы прав на `audit` — не применены.
`P0_RUNTIME_IDENTITY.sql` и `P0B_PREAUTH_TENANT_ACCESS.sql` лежат вне последовательности
`bootstrap → 090…097` и применяются вручную.

## 5. Атрибуты роли и прочие проверки

| Проверка | Значение |
|---|---|
| SUPERUSER / BYPASSRLS / CREATEROLE / CREATEDB | false / false / false / false |
| LOGIN | true |
| Членство в других ролях | нет |
| CREATE на схемах `public/app/audit/outbox/analytics` | нет |
| TRUNCATE / REFERENCES / TRIGGER на таблицах | 0 объектов |

## 6. Вывод

Единственное объектное расхождение — `public.knowledge_revisions:UPDATE/DELETE`.
Остальные расхождения контрактные (U-1…U-3) и требуют отдельного решения.
Применение к этой БД не выполнялось.
