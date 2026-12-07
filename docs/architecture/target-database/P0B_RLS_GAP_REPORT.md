# P0B_RLS_GAP_REPORT — tenant isolation на основной БД

Дата: 2026-12-05. База: 127.0.0.1:5432, PostgreSQL 18.6, database oid **68042**, роль администратора oid 16393.
Только чтение: `default_transaction_read_only=on`, DDL не выполнялся.

## 1. Ожидаемый контракт

Источники (оба вне последовательности `bootstrap → 090…097`, применяются вручную по `QUICKSTART.md:21`):

- `docs/architecture/target-database/P0B_PREAUTH_TENANT_ACCESS.sql`
- `docs/architecture/target-database/P0_RUNTIME_IDENTITY.sql`

Ожидается:

| Объект | Ожидание |
|---|---|
| `public.tenants` | `ENABLE` + `FORCE ROW LEVEL SECURITY`, политика `tenants_self_select` (SELECT, через `app.try_tenant_id()`), runtime — только `SELECT` |
| `public.tenant_configurations` | `ENABLE` + `FORCE ROW LEVEL SECURITY`, политика `tenant_configurations_isolation` (через `app.require_tenant_id()`), runtime — `SELECT, INSERT, UPDATE` |
| `app.login_tenant_status(uuid)` | есть, принадлежит роли `*_tenant_status_definer` (NOLOGIN, NOINHERIT, BYPASSRLS, CONNECTION LIMIT 0), EXECUTE только runtime |
| `app.login_membership(uuid)` | есть, EXECUTE только runtime |
| Роли `*_tenant_status_definer` | существуют |
| `audit.*` | `UPDATE/DELETE/TRUNCATE` отозваны у runtime (`P0_RUNTIME_IDENTITY.sql:22` — существующие партиции, `:25` — `ALTER DEFAULT PRIVILEGES` для будущих) |

## 2. Фактическое состояние

| Проверка | Факт | Ожидание | Итог |
|---|---|---|---|
| `public.tenants` RLS / FORCE | false / false | true / true | **GAP** |
| `public.tenants` политики | нет | `tenants_self_select` | **GAP** |
| `public.tenant_configurations` RLS / FORCE | false / false | true / true | **GAP** |
| `public.tenant_configurations` политики | нет | `tenant_configurations_isolation` | **GAP** |
| `app.login_tenant_status` | отсутствует | есть | **GAP** |
| `app.login_membership` | отсутствует | есть | **GAP** |
| Роли `*_tenant_status_definer` | 0 | ≥1 | **GAP** |
| Grants runtime на `tenants` | `SELECT` | `SELECT` | OK |
| Grants runtime на `tenant_configurations` | `SELECT, INSERT, UPDATE` | `SELECT, INSERT, UPDATE` | OK |

Права выданы, изоляции нет: RLS-политик, которые эти права ограничивают, в базе не существует.

## 3. Влияние

Подключение под runtime-ролью (NOBYPASSRLS) без привязки tenant-контекста:

```
runtime sees tenants=666
runtime sees tenant_configurations=1
```

То есть runtime-роль читает все арендаторы и строку конфигурации любого из них.
Это не утечка через обход RLS — RLS на этих таблицах просто не включён.

## 4. Остальные tenant-scoped таблицы

82 таблицы с колонкой `tenant_id` в схемах `public/app/audit/outbox/analytics/accounting`:

- RLS включён: 80, FORCE RLS: 80;
- без RLS и без политик: **только `public.tenants` и `public.tenant_configurations`**;
- RLS без FORCE: нет.

Политики в базе: `tenant_isolation_hard` — 87, `tenant_isolation_allow` — 82,
`tenant_read_not_deleted` — 36, `outbox_definer_cross_tenant_access` — 7,
`audit_append_allow` — 4, `audit_read_allow` — 4.

Значит изоляция данных работает везде, кроме корня tenant: остальные политики создаёт
`canonical_schema_bootstrap.sql`, а для двух корневых таблиц DDL есть только в P0B.

## 5. Почему состояние такое

`bootstrap` и миграции `090…097` не содержат имён `tenants_self_select`,
`tenant_configurations_isolation`, `app.login_tenant_status`, `login_membership`
и не включают RLS на этих двух таблицах. Полный прогон `bootstrap → 090…097 → WI-2`
проходится успешно и при этом не создаёт tenant isolation на корне tenant.
Поэтому отсутствие RLS — не следствие сегодняшних запусков, а состояние этой БД:
P0/P0B здесь никогда не применялись.

## 6. Вывод

Tenant isolation основной БД **не подтверждён**: два корневых объекта доступны runtime-роли
целиком. Восстановление требует применения P0B (и связанного P0_RUNTIME_IDENTITY)
отдельным work order; в этом аудите изменений не вносилось.
