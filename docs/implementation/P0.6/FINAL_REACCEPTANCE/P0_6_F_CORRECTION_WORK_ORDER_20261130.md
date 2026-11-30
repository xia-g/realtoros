# P0.6-F Correction Work Order (2026-11-30)

Статус-контекст: `P0.6-G = VERIFIED`, `P0.6-F = FAIL / BLOCKED`, `blk-p06f-ir-01-login-tid = OPEN / CRITICAL`,
DDL / RLS freeze = ACTIVE, `P1 Accounting = INACTIVE`.

Источник: §7.1 отчёта `P0_6_F_INDEPENDENT_REVIEW_REPORT.md` — **подтверждён Owner 2026-11-30**
(дословный текст ниже). Сам файл отчёта в репозиторий не закоммичен; текст §7.1 зафиксирован
здесь и является нормативным для scope.

## §7.1 — дословные требования (подтверждены)

| № | Дословное требование |
|---|---|
| 1 | Mint tid в login из resolved active membership; login-driven E2E |
| 2 | Tenant spec в `find_all()` и tenant-scoped lookup в `advance_status()`; BYPASSRLS tests |
| 3 | Disposable DB из canonical bootstrap, fingerprint, оба режима, точные interpreter/command/counts |
| 4 | Reconcile soft-delete test и outbox policy с canonical DDL либо одобренный ADR |
| 5 | Cross-check tid с tenant выбранного membership в clients/properties |

Соответствие work items (сверка 2026-11-30):

| № §7.1 | Work item | Состояние |
|---|---|---|
| 1 | CO-1 | Совпадает |
| 2 | CO-3 | Совпадает |
| 3 | CO-6 + CO-5 | **Неполно** — исправлено в настоящей редакции |
| 4 | CO-4 + CO-5 | **Неполно** — исправлено в настоящей редакции |
| 5 | CO-2 | Совпадает (требование авторизовано отдельно: IR-07 в §7.1 не значится, но включено Owner в work order) |

Вне обязательного scope: **IR-08…IR-12** самостоятельными пунктами §7.1 не являются и
включаются только по отдельному разрешению Owner. IR-03 и IR-04 входят в пункт 4.

## Ограничения (соблюдаются безусловно)

1. Scope = пять пунктов §7.1 (+ CO-2 по отдельной авторизации), ничего сверх.
2. Canonical DDL (`backend/migrations/ddl/canonical_schema_bootstrap.sql`) не меняется.
3. RLS-политики не меняются без отдельного решения Owner.
4. Никаких новых ролей и permissions-таблиц.
5. Tenant isolation и audit immutability не ослабляются.
6. Существующие незакоммиченные изменения сохраняются.
7. Без commit / push / reset / переписывания истории без отдельного разрешения.
8. Stop rule: если корректное исправление требует изменения DDL или RLS-политики — работа
   останавливается на этом пункте, остальное выполняется, факт эскалируется Owner с точным
   описанием требуемого изменения и причины, по которой кодом это не закрывается.

## Work items

### CO-1 — IR-01 / blk-p06f-ir-01-login-tid (P0, CRITICAL)
Реальный login path выдаёт tid. Приоритет: P0 blocker.
- `POST /api/v1/auth/login` (реальный путь фронтенда) после аутентификации и выбора активной
  организации возвращает tid из доверенного серверного контекста: активная организация
  (`app.organizations.tenant_id`) выбранного membership, не клиентский claim.
- Никакого ручного изготовления JWT в acceptance-сценарии.
- Acceptance: реальный login → выбор организации → tid → успешные `GET /clients`,
  `GET /properties`, `GET /deals` тем же cookie-сеансом (воспроизводимая команда в CO-6).

### CO-2 — IR-07 (P0, авторизовано отдельно)
Серверный cross-check tid ↔ tenant выбранного membership на каждом запросе.
- tid запроса обязан совпадать с `tenant_id` организации активного membership пользователя;
  несовпадение → 403 (fail-closed). JWT-claims не авторизуют сами по себе.
- Acceptance-критерий 2: запрос с tid, не соответствующим tenant выбранного membership, → 403,
  без утечки данных.

### CO-3 — IR-05 (P0)
Серверные tenant-предикаты для list/advance.
- `GET /deals` (list) и `PATCH /deals/{id}/status` (advance) несут tenant-предикат из
  доверенного контекста, как уже сделано для canonical `clients`/`properties` и legacy
  `GET /deals/{id}`.
- Acceptance-критерий 3: cross-tenant list/advance под `realtoros_rls` (NOBYPASSRLS)
  возвращает rowcount 0 / 403/404, чужие данные не читаются и не изменяются.

### CO-4 — IR-06: outbox policy vs canonical DDL (P0)

Требование §7.1 п.4 — **согласовать** поведение outbox с canonical DDL. Изменять DDL и
RLS-политики запрещено; поэтому работа идёт по двум ветвям, и вторая ветвь останавливается.

Что canonical DDL уже предписывает (не менять, а привести код в соответствие):
- `outbox.outbox_events` — FORCE RLS + RESTRICTIVE `tenant_isolation_hard`; доступ ограничен
  `app.require_tenant_id()` (`canonical_schema_bootstrap.sql`, Step 11, ~:2673-2686).
- Межтенантный захват разрешён **только** через `SECURITY DEFINER` функции `outbox.claim_batch`
  и `outbox.mark_published`, принадлежащие кластерной роли `outbox_definer`
  (`NOLOGIN NOINHERIT BYPASSRLS`), см. `backend/migrations/ddl/090_outbox_definer_role.sql`
  и маркер `[S9.8a]` (bootstrap ~:2156-2166). Отдельная permissive-политика
  `outbox_definer_cross_tenant_access` создаётся только на схему `outbox` (Step 11, ~:2693).
- Вывод для scope: авторизация межтенантного пути **уже** есть в каноническом DDL, поэтому
  ветвь A не требует изменения политик; любое предложение «ослабить политику, чтобы воркер
  проходил» противоречит DDL и попадает в ветвь B.

Ветвь A (авторизовано): worker-код и контекст.
- Publisher обязан ходить в `outbox.claim_batch()` и не выполнять межтенантный DML под
  request-path ролью (`backend/platform/database/postgres_publisher.py:63-67`).
- `mark_failed` / retry / dead-letter — только с явным tenant-контекстом события
  (`app.bind_session(tid, NULL, 'WORKER', …)`), с проверкой rowcount; невидимая строка →
  явная ошибка, а не молчаливый no-op (`OutboxEventNotVisibleError`, тот же файл).
- Тесты: `tests/integration/database/test_outbox_publisher.py` (lease, повторная обработка,
  ошибка UPDATE, невидимая строка).

Ветвь B (стоп-условие): если исправление требует создать/изменить политику, FORCE RLS,
роль `outbox_definer` или её гранты — **остановиться** и эскалировать Owner. Это DDL-изменение,
а не code fix, и без отдельного решения оно не выполняется.

Измерено 2026-11-30 на локальном кластере: роли `outbox_definer` нет
(`select rolname from pg_roles` возвращает только `realtoros_rls`, `rolbypassrls = f`).
То есть ветвь A включает проверку, что окружение приёмки провижинит definer-путь
файлом `090_outbox_definer_role.sql` до прогонов; приёмка без него недействительна.

### CO-5 — IR-03 + IR-04: drift и soft-delete (Major), границы

**IR-03 — schema drift (§7.1 п.3).** Недостаточно объяснить причину: требуется пересоздать
disposable DB из `canonical_schema_bootstrap.sql`, снять fingerprint и выполнить оба режима
приёмки — эта процедура целиком в CO-6. CO-5 отвечает только за формулировку причины
расхождения live-БД с canonical DDL (bootstrap vs накопленные миграции) и за перечень
расхождений, которые устраняются пересозданием, а не миграцией. DDL не меняется.

**IR-04 — soft-delete (§7.1 п.4).** Контракт теста приводится к canonical DDL, DDL под тест не
подгоняется:
- canonical DDL моделирует удаление через `deleted_at TIMESTAMPTZ NULL`; для таких таблиц
  bootstrap создаёт RESTRICTIVE `tenant_read_not_deleted` (раздел policy loop в
  `canonical_schema_bootstrap.sql`, ~:2585).
- `tests/integration/database/test_repositories_and_uow.py::test_soft_delete_refused_by_rls_policy`
  соответствует DDL (42501 под runtime-ролью) — не ослаблять и не заменять permissive-политикой.
- `test_soft_delete_and_retrieval` работает в привилегированной сессии и проверяет производный
  `is_deleted` (`backend/domains/shared/models.py:68`); контракт должен утверждать canonical
  поле `deleted_at`, а не колонку, которой в DDL нет. Правка только в тесте.

**IR-08…IR-12 — вне обязательного scope.** В §7.1 отдельными пунктами не перечислены.
Не реализуются в этом work item; переносятся в отдельное разрешение Owner.

### CO-6 — IR-02: воспроизводимость и disposable DB (§7.1 п.3)

Формат: фиксированная среда, одна команда на пункт, без ручных JWT, две БД-процедуры — setup и
приёмка — на одноразовой базе, пересозданной из canonical bootstrap.

Среда (измерено 2026-11-30):

| Параметр | Значение |
|---|---|
| Interpreter | `.venv/bin/python3` — Python 3.14.4 |
| pytest / asyncpg / SQLAlchemy | 9.2.0 / 0.32.0 / 2.1.9 |
| PostgreSQL | 18.6 (Ubuntu) |
| Bootstrap на пустой БД | `EXIT=0`, ни одной строки `ERROR` |
| Объекты после bootstrap | 108 таблиц (`pg_class relkind='r'`, вне системных схем), 190 политик |
| Fingerprint | `pg_dump --schema-only --no-owner --no-privileges \| sha256sum` = `60b6943bd2ebd17afbc90674d063bcd3301747b618c5019dd92d9af2c5193382` |

Процедура:

```
PG=postgresql://postgres:postgres@127.0.0.1:5432
DB=p06f_accept
# 1) одноразовая база строго из canonical bootstrap
psql "$PG/postgres" -q -c "DROP DATABASE IF EXISTS $DB" -c "CREATE DATABASE $DB"
psql "$PG/$DB" -v ON_ERROR_STOP=1 -q -f backend/migrations/ddl/canonical_schema_bootstrap.sql
# 2) definer-путь publisher (CO-4, ветвь A)
psql "$PG/$DB" -v ON_ERROR_STOP=1 -q -f backend/migrations/ddl/090_outbox_definer_role.sql
# 3) fingerprint + counts (зафиксировать в evidence, сравнить с baseline выше)
pg_dump "$PG/$DB" --schema-only --no-owner --no-privileges | sha256sum
psql "$PG/$DB" -tAc "select count(*) from pg_class c join pg_namespace n on n.oid=c.relnamespace where c.relkind='r' and n.nspname not in ('pg_catalog','information_schema')"
# 4) MODE 1 — привилегированный setup-DSN, проверки под realtoros_rls
DATABASE_URL="postgresql+asyncpg://realtoros:realtoros@127.0.0.1:5432/$DB" \
REALTOROS_RLS_DSN="postgresql://realtoros_rls:$PW@127.0.0.1:5432/$DB" \
SECRET_KEY=devsecret AI_CHATGPT_API_KEY=x PYTHONPATH=$PWD/backend:$PWD \
.venv/bin/python3 -m pytest tests/target tests/integration -q
# 5) MODE 2 — полностью непривилегированный: оба DSN = realtoros_rls
DATABASE_URL="postgresql+asyncpg://realtoros_rls:$PW@127.0.0.1:5432/$DB" \
REALTOROS_RLS_DSN="postgresql://realtoros_rls:$PW@127.0.0.1:5432/$DB" \
SECRET_KEY=devsecret AI_CHATGPT_API_KEY=x PYTHONPATH=$PWD/backend:$PWD \
.venv/bin/python3 -m pytest tests/target tests/integration -q
```

Ограничение, измеренное 2026-11-30: `backend/accounting/ddl/accounting_full_schema.sql` на
canonical bootstrap **не накладывается** — `ERROR at :206: there is no unique constraint matching
given keys for referenced table "accounting_event"`, exit 3. Поэтому одноразовая БД для P0.6-F —
только canonical bootstrap. Тест `tests/integration/test_real_import.py:29` требует
`accounting.accounting_event` и в scope P0.6-F не входит (P1 Accounting = INACTIVE); он
исключается из acceptance-прогона явным `--ignore`, а не молчаливым skip внутри набора.

Requirements к отчёту CO-6: точный interpreter, точные команды, counts и fingerprint
(три числа) для каждой из двух БД-процедур, разница между режимами (какие тесты требуют
привилегированной сессии и почему) — без этого воспроизводимость считается недоказанной.

## Что считается PASS по пункту §7.1

| № §7.1 | Условие PASS |
|---|---|
| 1 | login выдаёт tid из membership; E2E прошёл на реальном login path |
| 2 | find_all/advance несут tenant-предикат; BYPASSRLS-тесты подтверждают изоляцию |
| 3 | пустая БД из bootstrap + definer-роль + fingerprint + оба режима с точными counts |
| 4 | soft-delete тест утверждает canonical `deleted_at`; outbox-путь согласован с DDL без правки политик, либо эскалация ветви B |
| 5 | cross-check tid ↔ tenant membership даёт 403 на несовпадении |

## Повторная приёмка (после реализации)
1. Реальный login → организация → tid → Clients/Properties/Deals.
2. Несовпадение tid и tenant membership → отказ.
3. Tenant isolation list/advance/outbox.
4. Disposable DB из bootstrap: fingerprint и counts совпадают с baseline; оба режима дали
   классифицированный результат (passed / infra-blocked с причиной), без падений в scope.
5. Воспроизводимый acceptance без ручного JWT.
6. Независимый повторный review Antigravity по всем шести вопросам — только PASS открывает
   закрытие P0.6-F и рассмотрение P1 Accounting.

## Отдельное поручение: disclosure о прямой редактуре Project Memory (C1)

Проверено 2026-11-30, история сохранена:
- Снапшоты `docs/project_memory/*.bak-pre-r1` существуют и закоммичены (`1ca792b`,
  «feat(p0-6): finalize M4/M5 acceptance, restore browser E2E design C1 hybrid persistence»).
- Diff `VERIFICATION_EVIDENCE.json` vs `.bak-pre-r1`: **0 удалённых** evidence-записей, только
  добавления (AR1-EV-*, ev-0xx, ev-p0-6-* и др.) — задних переписываний свидетельств нет.
- Прежняя прямая редактура (создание `.bak-pre-r1` вручную) фиксируется как отклонение от
  процесса; старые свидетельства задним числом не переписываются.
- Дальнейшая регистрация (включая items CO-1…CO-6 и статус `blk-p06f-ir-01-login-tid`) —
  только через штатный MCP Project Memory (actor hermes), не прямой правкой JSON.

## Эскалации Owner (открытые)

1. **CO-4 ветвь B** — если согласование outbox с DDL потребует изменения политики, FORCE RLS,
   роли `outbox_definer` или грантов: требуется отдельное разрешение на DDL-изменение.
2. **IR-08…IR-12** — включение в scope только отдельным решением; в обязательный scope не входят.
3. **`tests/integration/test_real_import.py`** — требует accounting-схему, несовместимую с
   canonical bootstrap; решение о её месте (P1 Accounting) остаётся за Owner.
