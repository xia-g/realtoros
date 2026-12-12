# RUNBOOK — тестовая БД с нуля (последняя схема, без миграций)

Статус: **отработано 2026-12-11** на PostgreSQL 18, сборка с нуля одной командой за ~6 с.
Исторических клиентов нет, alembic-миграции не проигрываются — только штамп.

## 0. Что чем является

- `backend/migrations/ddl/canonical_schema_bootstrap.sql` + DDL `090`–`116` —
  единственный источник схемы. Порядок файлов зашит в
  `backend/scripts/bootstrap_test_db.py`.
- `098B_p0b_ledger_structural_integrity.sql` обязателен (без него `099`
  останавливается на preflight). Запускается через
  `backend/scripts/p0b_apply_098b.py`: обёртка пломбирует артефакт FK-базлайна
  и только потом применяет файл. Цепочка: `098` → `098B` → `099`.
- Скрипт идемпотентен: повторный запуск на собранной БД проходит и печатает
  `skip 098B (already applied)`, `skip runtime role ...`.
- `app.tenants` — legacy-вью из bootstrap без GRANT для runtime-роли
  (`has_table_privilege=False`); приложение её не читает, тенанты идут через
  `public.tenants`.

## 1. Что нужно на хосте

- PostgreSQL 18 на `127.0.0.1:5432`, суперпользовательский DSN;
- клиент `psql` в PATH;
- Python-окружение проекта: `.venv` (asyncpg, psycopg, alembic);
- `.env` с `DATABASE_URL` / `DATABASE_ADMIN_URL` (для API после сборки).

Проверка доступности:

```bash
pg_isready -h 127.0.0.1 -p 5432
```

## 2. Сборка одной командой

```bash
cd <project>
PYTHONPATH=$PWD/backend:$PWD .venv/bin/python -m backend.scripts.bootstrap_test_db \
  --admin-dsn "postgresql://postgres@127.0.0.1:5432/<db>" \
  --runtime-role "<db>_rls" \
  --create-db --seed --stamp-alembic
```

Ожидаемый хвост:

```
ok  execute_partitioning.py
ok  alembic stamp 001_canonical_schema_baseline
login: admin@<домен> / Realtoros2026!
ok  init_runtime_privileges --verify-only
RESULT: OK — database is at the test state
```

Флаги:

| флаг | что делает |
|---|---|
| `--create-db` | создаёт БД (подключается к maintenance-базе `postgres`) |
| `--seed` | `seed_dev.py` (демо-агентство, админ, объекты) + `seed_production_demo.py`; оба идемпотентны |
| `--stamp-alembic` | `alembic stamp 001_canonical_schema_baseline` |
| `--verify-only` | только `init_runtime_privileges --verify-only` |

Без флагов выполняется только схема + права + партиции.

Что скрипт делает по шагам:

1. создаёт runtime-роль, если её нет: `LOGIN NOBYPASSRLS` (без пароля);
2. `canonical_schema_bootstrap.sql`;
3. DDL `090,091,092,093,094,095,096,096_runtime_grants,097,098`;
4. `098B` через обёртку (или skip, если объекты уже есть);
5. DDL `099,100,101`;
6. `init_runtime_privileges` (применение);
7. DDL `107,108,109,110,111,112,113,114,115,116`;
8. `init_runtime_privileges` (применение) — новые таблицы после матрицы прав;
9. `execute_partitioning.py` (партиции на 12 месяцев);
10. `--stamp-alembic`, `--seed` — если запрошены;
11. `init_runtime_privileges --verify-only` → `RESULT: OK`.

Все `psql` идут с `--single-transaction` и `ON_ERROR_STOP=1`, получают
`-v runtime_role=<role>`.

## 3. Два известных ограничения

- **Alembic-guard.** `backend/migrations/env.py` разрешает TCP-штамп только для
  имени БД из `.env` (литерал в коде). При сборке БД с другим именем скрипт
  печатает `warn alembic stamp skipped: ...` и продолжает: для тестовой БД
  `alembic_version` не нужен. Если нужен — назовите БД как в `.env`.
- **Пароль runtime-роли** скрипт не задаёт. Перед запуском API:

```sql
ALTER ROLE "<db>_rls" WITH PASSWORD '<из DATABASE_URL>';
```

## 4. Приёмка

```bash
# права (read-only, 15 проверок) — уже выполнено скриптом
python -m backend.scripts.init_runtime_privileges --admin-dsn "<admin dsn>" --runtime-role "<db>_rls" --verify-only

# схема и данные
psql -h 127.0.0.1 -U postgres -d <db> -tAc \
  "select (select count(*) from public.tenants), (select count(*) from app.clients), (select count(*) from app.deals)"

# API на собранной БД
DATABASE_URL="postgresql+asyncpg://<db>_rls:<pw>@127.0.0.1:5432/<db>" \
SECRET_KEY=devsecret PYTHONPATH=$PWD/backend:$PWD \
  .venv/bin/python -m uvicorn backend.main:app --host 127.0.0.1 --port 8090
curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8090/health        # 200
curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8090/health/ready  # 200
```

Логин — `admin@<домен из seed_dev.py>` / `Realtoros2026!` (email берите из
`public.users`, он есть и в выводе `--seed`).

Проверенный результат 2026-12-11 на двух новых БД (`reos_zero_v2`,
`reos_zero_v3`) и новой роли: RC 0, `RESULT: OK`, 2 тенанта, 3 клиента,
3 сделки, 15 партиций, `/health` и `/health/ready` → 200, `POST /auth/login`
→ 200, `GET /api/v1/clients` и `/api/v1/deals` → 200.

## 5. Фронт для ручного теста

```bash
cd frontend
BACKEND_ORIGIN=http://127.0.0.1:8090 NEXT_PUBLIC_API_URL= npx next build && npx next start -p 3000
```

## 6. Тесты, которым нужна БД

```bash
python -m backend.scripts.run_automation_check --dsn "<runtime dsn>"   # ожидаемо: retire-блок и sla_scan_schedule
pytest backend/tests/integration/p0b/test_p0b_chain.py -q              # нужен суперпользовательский DATABASE_URL
```

## 7. Очистка

Тестовые БД и роли удаляются только по отдельному решению:

```sql
DROP DATABASE <db>;
DROP ROLE "<db>_rls";
```

## 8. Продакшн

Тот же порядок на целевом сервере, плюс:

1. `pg_dump -Fc` и проверенный restore в scratch-БД **до** изменений.
2. Окно и явное разрешение Owner; шаг 10a (SLA-расписание) — отдельным тикетом.
3. Деплой приложения только после `--verify-only` → `RESULT: OK` и зелёного
   `/health`.
