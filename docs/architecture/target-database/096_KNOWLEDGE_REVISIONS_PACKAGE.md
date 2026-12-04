# Пакет 096 — knowledge_revisions (F8)

Статус: **применён к dev 2026-12-04** (096 → runtime grants → 097, пост-проверки зелёные).
Собрано и проверено 2026-12-04 на одноразовой БД `p0_final`, затем применено к dev.

## Состав пакета

| Файл | Что делает |
|---|---|
| `backend/migrations/ddl/096_knowledge_revisions.sql` | `public.knowledge_revisions`: `tenant_id UUID NOT NULL DEFAULT app.require_tenant_id()`, `UNIQUE (tenant_id, source_document_id, revision_number)`, 4 индекса, FORCE RLS + `tenant_isolation_hard`, строгий backfill (дубли/строки без tenant → `RAISE EXCEPTION`). Таблицу создаёт только миграция. |
| `backend/migrations/ddl/096_knowledge_revisions_runtime_grants.sql` | `GRANT USAGE ON SCHEMA public`, `GRANT SELECT, INSERT` и `REVOKE UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER`. Роль передаётся `-v runtime_role=…`; повторный запуск безопасен (проверено). |
| `backend/migrations/README`, `QUICKSTART.md` | шаг грантов в поддерживаемом пути установки. |

Порядок: `096_knowledge_revisions.sql` → `096_knowledge_revisions_runtime_grants.sql`, оба под `DATABASE_ADMIN_URL`.

## Контракт runtime-роли (проверено на `p0_final`)

- `rolsuper=f`, `rolbypassrls=f`, членств в группах — 0.
- ACL таблицы (`aclexplode`): только `INSERT`, `SELECT`. `UPDATE` отозван — ревизия неизменяема; повторная запись идёт через `INSERT ... ON CONFLICT DO NOTHING` и сравнение содержимого.
- `DELETE FROM knowledge_revisions` → `permission denied for table knowledge_revisions`.
- `CREATE TABLE public.…` → `permission denied for schema public` (`has_schema_privilege(public, CREATE)=f`).
- RLS: `relrowsecurity=t`, `relforcerowsecurity=t`, 3 политики.

## Тесты (последний прогон, после всех правок)

| Набор | Результат |
|---|---|
| `backend/tests/unit/knowledge/` | 222 passed (2026-12-04, после правки контракта) |
| `services/accounting_binding/tests/infrastructure/` (bootstrap + ql_repository) | 17 passed |
| `backend/tests/integration/test_knowledge_{explorer_api,api_integration,timeline_api}.py` | 32 passed |
| `tests/integration/database/test_knowledge_revisions_rls.py` | 7 passed (2026-12-04, `p0_final`, admin+runtime DSN); повторное применение grants не изменило ACL — `SELECT`, `INSERT` |

Отдельно подтверждено: повторный `INSERT` той же ревизии не меняет содержимое; `UPDATE` своей и чужой строки → `SQLSTATE 42501`; под чужим tenant чтения пусты, явный чужой tenant → `PermissionError`; запись без bound-контекста → `PermissionError` до SQL.

Покрытие tenant-контекста (все четыре сценария зелёные, `services/accounting_binding/tests/infrastructure/…ql_repository.py::TestWriteRequiresVerifiedTenantContext`):
`test_explicit_tenant_without_bound_context_is_denied`, `test_bound_context_without_explicit_tenant_is_allowed`, `test_explicit_tenant_matching_bound_is_allowed`, `test_explicit_tenant_differing_from_bound_is_denied`.
В самих семи RLS-тестах прямой отказ «explicit ≠ bound» не проверяется — там только запись без bound-контекста (`test_unbound_writer_fails_instead_of_writing_an_unowned_row`); несовпадение закрыто уровнем репозитория выше.

## FK на `public.tenants` — подготовлено, не применено

`backend/migrations/ddl/097_knowledge_revisions_tenant_fk.sql`: `fk_knowledge_revisions_tenant`, `FOREIGN KEY (tenant_id) REFERENCES public.tenants (tenant_id) ON DELETE RESTRICT`, `NOT VALID` + немедленный `VALIDATE`. Идемпотентен (повторный запуск — no-op). Перед добавлением проверяет сирот и падает с точным числом, если они есть:

```
knowledge_revisions: 1 строк(и) с tenant_id, отсутствующим в public.tenants; устраните их до применения 097
```

Почему `RESTRICT`: ревизии — исторический факт, их потеря при удалении tenant недопустима; каскад вместо этого маскировал бы ошибку. Существующий DDL удаления tenant в репозитории не найден, поэтому FK ничего не ломает, а запрещает молчаливое удаление.

Проверено на одноразовой `fk_check` (создана `canonical → 090…096 → P0B → P0_RUNTIME_IDENTITY → 097`, затем удалена):

| Сценарий | Результат |
|---|---|
| вставка с неизвестным `tenant_id` | `23503` `fk_knowledge_revisions_tenant` |
| вставка с существующим tenant | `INSERT 0 1` |
| удаление tenant с ревизиями | `23503` `violates RESTRICT setting` |
| удаление tenant без ревизий | `DELETE 1` |
| runtime-вставка под `app.current_tenant_id` | `INSERT 0 1` (FK не требует дополнительных грантов) |
| runtime `DELETE` | `permission denied for table knowledge_revisions` |
| повторный запуск 097 | no-op (`IDEMPOTENT_1/2`) |
| `test_knowledge_revisions_rls.py` на БД с FK | 7 passed |

### Происхождение трёх «сиротских» строк в `p0_final`

| revision_id | tenant_id | source_document_id | rev | created_at |
|---|---|---|---|---|
| `lifecycle-1d5e6697-…` | `00000000-0000-0000-0000-0000000000c1` | `doc-lc` | 1 | 2026-01-01 00:00:00 |
| `d26-40d50533-…` | `683c1d55-da6a-425c-971a-106b3c12751d` | `bf1b1fbe-…` | 1 | 2026-08-01 10:00:00 |
| `d26-883ac027-…` | `c68422d4-481c-42f0-8ebe-b85a1632039e` | `2f42539e-…` | 1 | 2026-08-01 10:00:00 |

- `lifecycle-*` — одноразовый скрипт `/tmp/kr_lifecycle.py` (мой же, вне репозитория): вставлял `revision_id=f"lifecycle-{uuid4()}"`, `doc-lc`, `2026-01-01`, tenant `…c1`, а `cleanup()` до конца не доходил. В репозитории такой генератор отсутствует.
- `d26-*` — `backend/tests/integration/test_knowledge_timeline_api.py`, `test_timeline_event_types_and_date_filter` (`rev_old = f"d26-{uuid4()}"`, tenant — случайный organization uuid, `metadata.organization_id` = тот же uuid). Обе строки имеют дефолтную метку `2026-08-01 10:00`, то есть созданы версией теста до правки дат; уборка не сработала на прогоне, где `engine` смотрел в runtime-DSN, а строка была невидима под RLS. Текущая версия очищает через admin-DSN и больше не течёт.

Удаление выполнено 2026-12-04 по решению Owner: удалены ровно эти три строки (`DELETE 3` с `RETURNING`), сирот не осталось, остальные строки не затронуты. После удаления применён 097.

## Почему не в bootstrap

`canonical_schema_bootstrap.sql` не менялся: 096 — отдельная миграция, применяется после канонической установки. `projection_store` в MVP-таргет не возвращается.

## Чистая инициализация (проверено 2026-12-04, БД `kr_accept`)

`canonical_schema_bootstrap.sql` → 090 → 091 → 092 → 093 → 094 → 095 → 096 →
`P0B_PREAUTH_TENANT_ACCESS.sql` → `P0_RUNTIME_IDENTITY.sql` → `096_…_runtime_grants.sql`
прошли без ошибок. На этой БД:

- `uq_knowledge_revisions_tenant_source_revision` присутствует;
- RLS: `relrowsecurity=t`, `relforcerowsecurity=t`, 3 политики;
- `tests/integration/database/test_knowledge_revisions_rls.py` — 5 passed (прогон до правки контракта; после неё набор = 7 тестов);
- `test_knowledge_explorer_api.py` + `test_knowledge_timeline_api.py` — 15 passed.

Гранты runtime-роли на схемы (`USAGE`/DML) — настройка окружения, не часть миграции.

## Acceptance 096 + 097 на `p0_final` (2026-12-04)

1. Точечная очистка: сверены три `revision_id`, у всех трёх tenant отсутствовал в `public.tenants`, других сирот не было → `DELETE 3`, `RETURNING` вернул ровно три id. Итог: 0 сирот.
2. 097 применён: `fk_knowledge_revisions_tenant`, `convalidated=t`, `FOREIGN KEY (tenant_id) REFERENCES tenants(tenant_id) ON DELETE RESTRICT`.
3. Повторный запуск 097 — no-op, констрейнт один.
4. Runtime-проверки под `…_rls` (`rolsuper=f`, `rolbypassrls=f`, ACL только `INSERT,SELECT`):
   - INSERT под bound tenant → `INSERT 0 1`;
   - INSERT с чужим `tenant_id` → RLS-отказ;
   - INSERT под несуществующим tenant → `23503` по FK (RLS пропускает, ловит именно FK);
   - чтение под другим tenant → 0 строк;
   - повторный INSERT того же id → `ON CONFLICT DO NOTHING`;
   - UPDATE / DELETE / TRUNCATE → `permission denied`.
5. Наборы: `test_knowledge_revisions_rls.py` — 7 passed; `TestWriteRequiresVerifiedTenantContext` + весь repo-файл — 17 passed; `backend/tests/unit/knowledge` — 222 passed.

Побочный эффект FK: фикстура `test_v2_3_…ql_repository.py` писала под tenant `…ae` и `…bd`, которых не было в `public.tenants`. Добавлена module-scope autouse-фикстура `seeded_tenants`, которая через `DATABASE_ADMIN_URL` создаёт обоих tenant'ов `ON CONFLICT DO NOTHING` (без admin-DSN — падение, не skip).

## Ограничения

- Четыре ранее утверждённых docstring-решения не тронуты.
- Коммитов и push нет.
- 097 (FK) применён к `p0_final` и к dev (2026-12-04, `convalidated=t`).
- Тестовые tenant'ы `…ae`/`…bd` и строки от прогонов остались в `p0_final` (одноразовая БД).
- `canonical_schema_bootstrap.sql` не менялся.

## Upgrade-путь: `created_at` (решение Owner, 2026-12-04)

Legacy-таблица на dev создавалась ленивым `CREATE TABLE IF NOT EXISTS` без `tenant_id` и с nullable `created_at`, поэтому `CREATE TABLE IF NOT EXISTS` в 096 на ней ничего не проверял. Теперь 096 в первом `DO`-блоке сверяет фактические колонки с целевым определением и приводит совместимую таблицу к тому же контракту, что даёт чистая установка:

- отсутствие любой колонки, кроме `tenant_id` (её добавляет второй блок), или несовпадение типа → `RAISE EXCEPTION`, миграция не идёт;
- у колонки, которая в цели `NOT NULL`, но в таблице nullable: сначала считается число NULL, и при > 0 миграция падает с именем колонки, при 0 — `SET NOT NULL` + `NOTICE`;
- `created_at` получает `DEFAULT (now() AT TIME ZONE 'utc')`;
- `ck_knowledge_revisions_revision_number CHECK (revision_number > 0)` — на чистой установке его создаёт `CREATE TABLE`, на upgrade 096 добавляет его идемпотентно через `NOT VALID` → `VALIDATE`; при наличии строк с `revision_number <= 0` миграция падает с числом таких строк и ничего не исправляет. Повторный запуск констрейнт не дублирует.

Применение к dev 2026-12-04: preflight 0 строк / 0 NULL, `ALTER ... created_at SET NOT NULL` выполнен до 096 (как в указании Owner), затем 096 → grants → 097; повторное применение трёх файлов — no-op. Прогоны на dev: RLS 7 passed, repo-файл 17 passed, unit knowledge 222 passed, всего RLS+unit 229 passed.

Остаток от прогонов на dev: 4 строки `knowledge_revisions` и тестовые tenant'ы, удаление не выполнялось.
