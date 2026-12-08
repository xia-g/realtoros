# RUNBOOK — свежая БД по последней схеме (без миграций и сверки)

Статус: **ОТРАБОТАНО на dev 2026-12-08**. Заменяет `WO_P0B_RECONCILIATION_ENV_TARGET.md`
и снимает необходимость сверки с legacy-базами.

Основание (Owner decision 2026-12-08): исторических клиентов нет, БД только для
разработки, миграции не нужны — нужна база по последней схеме, наполняемая
случайными данными и удаляемая по необходимости.

## 0. Что чем не является

- `canonical_schema_bootstrap.sql` + DDL `090`–`108` — единственный источник схемы.
  Alembic-миграции не проигрываются, только штамп head.
- Старая база не мигрируется: она переименовывается в `<db>_legacy_<date>` и
  остаётся на диске до отдельного решения об удалении.
- Имя БД обязано совпадать с `DATABASE_ADMIN_URL` из `.env`: alembic-guard
  (`backend/migrations/env.py:142`) сверяет db/usr с литералами и отвергает
  любое другое имя.

## 1. Подготовка

```bash
cd <project>
test -n "$(ls -A /tmp)"   # рабочая папка для дампов/логов
pg_isready -h 127.0.0.1 -p 5432
```

Нужны: суперпользователь из `DATABASE_ADMIN_URL`, роль `<runtime>_rls`
(NOBYPASSRLS) и definer-роли, которые создаёт `090`.

## 2. Создание базы

```bash
NAME=$(python3 -c "import urllib.parse as u,re;print(u.urlparse(re.sub(r'\+asyncpg','',[l for l in open('.env') if l.startswith('DATABASE_ADMIN_URL=')][0].split('=',1)[1].strip().strip('\"'),count=1)).path.lstrip('/'))")
createdb "${NAME}_dev"
```

## 3. Схема

```bash
psql -X -q -v ON_ERROR_STOP=1 -d "${NAME}_dev" -f backend/migrations/ddl/canonical_schema_bootstrap.sql

for f in 090_outbox_definer_role.sql \
         091_outbox_definer_failure_path.sql 092_partition_maintenance_log_v2.sql \
         093_settings_registry.sql 094_outbox_claim_batch_skip_inactive_tenants.sql \
         095_outbox_archive_schema.sql 096_knowledge_revisions.sql \
         097_knowledge_revisions_tenant_fk.sql 096_knowledge_revisions_runtime_grants.sql; do
  psql -X -q -v ON_ERROR_STOP=1 -v runtime_role="${NAME}_rls" --single-transaction \
       -d "${NAME}_dev" -f "backend/migrations/ddl/$f" || break
done

python -m backend.scripts.init_runtime_privileges --admin-dsn "<dsn:_dev>" --runtime-role "${NAME}_rls"

psql ... -f 098_p0b_ledger_integrity_and_preauth_ddl.sql
psql ... -f 098B_p0b_ledger_structural_integrity.sql   # -v artifact_verified=1 -v artifact_database="${NAME}_dev"
psql ... -f 099_p0b_definer_ownership.sql
psql ... -f 100_p0b_identity_rls.sql
psql ... -f 101_p0b_runtime_acl.sql
psql ... -f 107_p0b_audit_runtime_privileges.sql
psql ... -f 108_posting_idempotency.sql
```

Каждый файл — с `-v ON_ERROR_STOP=1 -v runtime_role="${NAME}_rls" --single-transaction`;
`098B`–`107` печатают `RESULT: OK`.

## 4. Три шага, без которых приложение не стартует зелёным

1. **Права после 108.** `108` создаёт `app.posting_idempotency_keys` уже после
   выдачи матрицы, поэтому `init_runtime_privileges` нужно запустить **после**
   `107`/`108` в режиме применения (не `--verify-only`); на dev он довыдал
   `missing before: 3`.
2. **Штамп alembic.**
   `ALEMBIC_DATABASE_URL=<admin dsn с host 127.0.0.1> ALEMBIC_ALLOW_TCP=1
   ALEMBIC_ALLOW_HOST=127.0.0.1 ALEMBIC_ALLOW_DB="$NAME" ALEMBIC_ALLOW_PORT=5432
   alembic stamp 001_canonical_schema_baseline`
3. **Партиции.** `python backend/scripts/execute_partitioning.py` (bootstrap создаёт
   только `y2026m11/m12`; имена — `_yYYYYmMM`, это же принимает
   `validate_architecture.check_partition_existence` после правки 2026-12-08).

## 5. Пароль runtime и данные

```bash
# ALTER ROLE <runtime>_rls WITH LOGIN PASSWORD <DB_RUNTIME_PASSWORD>
python backend/scripts/seed_dev.py                 # демо-агентство + админ
# +N случайных тенантов/клиентов: insert как admin с
#   set_config('app.current_tenant_id',...) + app.bind_session(tid, actor,'USER')
```

## 6. Проверки приёмки

```bash
python -m backend.scripts.init_runtime_privileges --admin-dsn "<dsn>" --runtime-role "${NAME}_rls" --verify-only   # RESULT: OK
python -m backend.scripts.run_automation_check --dsn "<runtime dsn>"
pytest backend/tests/integration/p0b/test_p0b_chain.py -q          # 19 passed (нужен PGPASSWORD для psql под runtime)
uvicorn backend.main:app (PYTHONPATH=$PWD/backend:$PWD) ; GET /health
```

Ожидаемо в `run_automation_check`: `retire` блокирован дефектом
`DEF-P06F-OUTBOX-MAINT-001`, `sla_scan_schedule` — до авторизованного step 10a.
Всё остальное `ok`.

## 7. Переключение без потери данных

```sql
ALTER DATABASE "<name>" RENAME TO "<name>_legacy_<date>";
ALTER DATABASE "<name>_dev" RENAME TO "<name>";
```
Затем перезапуск API: `.env` не меняется. Старую базу удалять только отдельным
решением, после подтверждения, что она не нужна.

## 8. Продакшн

Тот же порядок на целевом сервере, плюс:
1. `pg_dump -Fc` и проверенный restore в scratch-БД **до** любых изменений.
2. Окно и явное разрешение Owner; шаг 10a — отдельным тикетом.
3. Деплой приложения только после `--verify-only` → `RESULT: OK` и зелёного
   `/health`.
