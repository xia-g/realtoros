# P0B RESTORATION WORK ORDER

Статус: **PHASE 1 (Architecture reconciliation) — ACCEPTED (Owner, 2026-12-05).**
D-1, D-2, D-4, D-5, D-6 — APPROVE; D-3 — REVISE, модель переработана в §9;
D-5.1 (a), AS-1, AS-2, Automation, D-3.1 — APPROVE (§8.1). Фаза 1 закрыта.
Фаза 2 **специфицирована** (§15, редакция 3), но **не применяется**: SQL `098`, `098B`, `099`–`101`
не написан,
основная БД не изменялась, runtime-права accounting не расширялись, WI-2 не применялся.
**Решения 2026-12-06 (§8.2): D-7 — APPROVED (accounting вне фазы 2),
D-8 — APPROVED (составной FK; `098B` — **обязательный** шаг цепочки `098 → 098B → 099`, §15.6),
F-9 — REJECT (проводка без ног запрещена, deferred constraint trigger — §10.4.3).**
Фаза 2 **не утверждена**: требуется проверка Owner обновлённого документа целиком.
**F-4 (`/control/*` без аутентификации) — release blocker**; отдельный WO —
`WO_CONTROL_PLANE_AUTHZ.md`. Accounting Target DDL — `WO_ACCOUNTING_TARGET_DDL.md`.

Замечание об измеримости: в текущем кластере этой машины БД oid 68042 отсутствует
(кластер пересоздан), поэтому инвентаризация «38 отношений accounting» из §3.7(1) —
это ранее зафиксированное read-only измерение, **а не повторное**; она не используется
как источник прав. Источник прав фазы 2 — §11.2/§11.3 (accounting там `NONE`) и вывод
из каталога при apply; §9.7 — целевая модель, вход в отдельный WO, не гранты P0B (D-7).

Дата: 2026-12-05. Источник фактов: файлы репозитория и read-only запросы к каталогу
основной БД (`default_transaction_read_only=on`) и к изолированной БД
`p0_matrix_probe` (bootstrap → 090…097).

---

## 1. Frame

| Поле | Значение |
|---|---|
| Цель | Восстановить pre-auth tenant isolation (P0B) и привести runtime-привилегии к единому контракту перед релизом |
| Область | Runtime-роль (NOBYPASSRLS), definer-роли, RLS на identity-таблицах, default ACL, accounting |
| Вне области | Продуктовые домены (deals, CRM), accounting-бизнес-логика, данные основной БД |
| Основная БД | oid 68042 — **read-only, без apply, без DDL/DML** до отдельного Owner approval (фаза 4) |
| Источник истины | Один каталог привилегий в `backend/scripts/init_runtime_privileges.py`; grant-файлы и P0 SQL обязаны ему соответствовать, проверяется drift-тестом |

Фазы (утверждённая последовательность):

| Фаза | Результат | Статус |
|---|---|---|
| 1. Reconciliation | Единая матрица шести схем, default ACL, контракт definer-ролей — этот документ | AUTHORIZED (в работе) |
| 2. P0B implementation | Идемпотентный SQL: `098`…`101`, узкие definer-роли | AUTHORIZED (не начата) |
| 3. Isolated acceptance | Чистая БД, полный tenant isolation и матрица | AUTHORIZED (не начата) |
| 4. Основная БД | Только после отдельного Owner approval | BLOCKED |

---

## 2. Измеренное состояние (факты, не мнения)

### 2.1 Канонический DDL

`backend/migrations/ddl/canonical_schema_bootstrap.sql` создаёт схемы
`public, app, audit, outbox, analytics, compliance, automation, knowledge` —
**`accounting` отсутствует**; ни одна миграция `090`…`097` её не создаёт.

Счётчик отношений (r/p) после bootstrap + `090`…`097` на `p0_matrix_probe`:

| Схема | r (таблицы) | p (partitioned) | с `tenant_id` | без RLS при `tenant_id` |
|---|---|---|---|---|
| public | 11 | 0 | 3 | 2 |
| app | 72 | 3 | 61 | 0 |
| audit | 3 | 1 | 4 | 0 |
| outbox | 9 | 1 | 7 | 0 |
| knowledge | 2 | 0 | 2 | 0 |
| compliance | 2 | 0 | 0 | 0 |
| automation | 1 | 0 | 0 | 0 |
| analytics | 0 | 0 | 0 | 0 |
| accounting | 0 | 0 | 0 | 0 |

Итого tenant-scoped в целевой цепочке: **77** отношений; без RLS ровно два —
`public.tenants`, `public.tenant_configurations`.

### 2.2 Основная БД (oid 68042, read-only)

| Проверка | Факт |
|---|---|
| Отношения с `tenant_id` | **89** = 77 целевых + 12, которые добавляет `P0_RUNTIME_IDENTITY.sql` (`app.compliance_audits`, `app.agent_tool_calls` + 10 партиций) |
| `app.compliance_audits.tenant_id` | present, `NOT NULL` |
| `app.agent_tool_calls.tenant_id` | present, `NOT NULL` |
| `accounting` | **38** отношений (37 таблиц + 1 partitioned); `tenant_id` — 0, `company_id` — 9, RLS — 0 |
| runtime на `accounting` | только `accounting.execution_budget_reservation`: `SELECT, INSERT` |
| runtime на `audit` | 4 таблицы × `SELECT, INSERT, UPDATE, DELETE` — **append-only нарушен** |
| default ACL runtime | 15 записей `pg_default_acl` (5 схем × r/S/f), на новые таблицы даёт `DELETE,INSERT,SELECT,UPDATE`; `accounting` в default ACL отсутствует |
| `app.login_tenant_status` / `app.login_membership` | **отсутствуют** |
| definer-роль `*_tenant_status*` | **отсутствует** (есть только `outbox_definer`, BYPASSRLS) |
| политики на `tenants` / `tenant_configurations` | **0**, RLS выключен |

Расхождение цифр «82 vs 77/89»: 82 из `P0B_RLS_GAP_REPORT.md` — счёт по основной БД
с иным правилом включения партиций. Для acceptance список tenant-scoped таблиц
**вычисляется из каталога**, фиксированный список не используется.

### 2.3 Неразрешённые дефекты текущих P0-артефактов

`docs/architecture/target-database/P0_RUNTIME_IDENTITY.sql` (118 строк, unversioned):

1. Строка 70: `CREATE SCHEMA IF NOT EXISTS accounting` + строка 72: создаёт
   `accounting.execution_budget_reservation` — вне версионированной цепочки
   миграций; `TARGET_SCHEMA.md:287` требует, чтобы таблица была определенa
   версионированным DDL, а не P0-скриптом.
2. Строка 50: `app.login_membership` — `SECURITY DEFINER`, но **без `ALTER OWNER`**:
   выполняется от роли, применившей скрипт (администратор/superuser) — эскалация
   прав в pre-auth пути.
3. Строка 25: `ALTER DEFAULT PRIVILEGES IN SCHEMA audit REVOKE UPDATE, DELETE, TRUNCATE`
   — единственное место, где audit-исключение зафиксировано; в матрице WI-2 его нет,
   то есть два источника истины.

`P0B_PREAUTH_TENANT_ACCESS.sql` (157 строк, unversioned) задаёт definer-роль
(`NOLOGIN NOINHERIT CONNECTION LIMIT 0`, BYPASSRLS) и политики, но в основную БД
не применён; в цепочку миграций не входит.

### 2.4 Скрытый риск: 8 SECURITY DEFINER функций уже в bootstrap

| Функция | Владелец | search_path |
|---|---|---|
| `app.require_tenant_id`, `app.try_tenant_id`, `app.require_user_id`, `app.try_user_id`, `app.fn_touch_updated_at`, `app.fn_prevent_ledger_mutation`, `app.fn_verify_ledger_balance` | роль bootstrap | `pg_catalog, pg_temp` |
| `audit.fn_prevent_audit_tampering` | роль bootstrap | `pg_catalog, pg_temp` |
| `outbox.claim_batch`, `mark_published`, `mark_failed`, `inactive_tenant_backlog` | `outbox_definer` | `pg_catalog, pg_temp` |
| `outbox.fn_ensure_partitions`, `fn_retire_partition`, `fn_retire_old_partitions` | роль bootstrap | `pg_catalog, pg_temp` |

WI-2 выдаёт runtime `EXECUTE` на все функции схем. Значит три maintenance-функции
outbox и три ledger-функции исполняются под ролью администратора по вызову runtime.
Матрица обязана перечислить каждую definer-функцию с владельцем и грантополучателем
явно, а не правилом «EXECUTE на всё».

---

## 3. Единая матрица привилегий (APPROVED; accounting — target §9.7, в фазе 2 **не применяется**, D-7)

Роль: `<runtime>_rls` (`NOSUPERUSER NOBYPASSRLS`, без членства в других ролях).
`CREATE` на схемах — никогда. `TRUNCATE`, `REFERENCES`, `TRIGGER` — никогда,
на всех схемах и таблицах. Владение последовательностями — никогда.

### 3.1 Схемный уровень

| Схема | `USAGE` runtime | `CREATE` runtime | default ACL для новых таблиц | default ACL для новых последовательностей |
|---|---|---|---|---|
| `public` | да | нет | `SELECT, INSERT, UPDATE, DELETE` | `USAGE, SELECT` |
| `app` | да | нет | `SELECT, INSERT, UPDATE, DELETE` | `USAGE, SELECT` |
| `accounting` | **вне фазы 2: нет** | нет | **вне фазы 2: не задаётся**; целевой — §9.7 и WO (D-7) | **вне фазы 2: не задаётся** |
| `outbox` | да | нет | `SELECT, INSERT, UPDATE, DELETE` | `USAGE, SELECT` |
| `audit` | да | нет | `SELECT, INSERT` | `USAGE, SELECT` |
| `analytics` | да | нет | `SELECT` | `USAGE, SELECT` |

Отличие от текущего WI-2: default ACL становится **посхемным**, а не одним правилом
CRUD на пять схем. Это и есть механизм, при котором WI-2 как последний писатель не
отменяет audit/knowledge_revisions ограничения. Accounting в фазе 2 в матрицу не
входит: её default ACL задаётся только в WO (D-7).

### 3.2 `public`

| Объект | Права runtime | Изоляция | Комментарий |
|---|---|---|---|
| `tenants` | `SELECT` | RLS + FORCE, `tenants_self_select` через `app.try_tenant_id()` | lifecycle — admin-only; `INSERT/UPDATE/DELETE/TRUNCATE` отозваны всегда |
| `tenant_configurations` | `SELECT, INSERT, UPDATE` | RLS + FORCE, `tenant_configurations_isolation` через `app.require_tenant_id()` | `DELETE` отозван |
| `system_settings` | `SELECT, INSERT, UPDATE` | без RLS (глобальная таблица) | `DELETE` отозван |
| `organization_members`, `users`, `user_sessions`, остальные 7 | `SELECT, INSERT, UPDATE, DELETE` | tenant-скоуп через RLS, где есть `tenant_id` | membership читается pre-auth только через definer-функцию |
| последовательности | `USAGE, SELECT` | — | — |

Runtime **не должен видеть**: `pg_authid`, `pg_catalog.*` на запись, ACL-служебные
представления; прямой `SELECT` на `tenants` вне своей строки (RLS).

### 3.3 `app`

| Объект | Права runtime | Изоляция |
|---|---|---|
| `app.knowledge_revisions` | `SELECT, INSERT` | RLS + FORCE; `UPDATE/DELETE/TRUNCATE/REFERENCES/TRIGGER` отозваны (контракт 096) |
| `app.compliance_audits`, `app.agent_tool_calls` (+ партиции) | `SELECT, INSERT, UPDATE, DELETE` | RLS + FORCE на родителе и партициях; `tenant_id NOT NULL` |
| остальные 59 tenant-scoped таблиц | `SELECT, INSERT, UPDATE, DELETE` | RLS + FORCE |
| `app.organizations` | `SELECT, INSERT, UPDATE, DELETE` | RLS; читается definer-функцией для pre-auth |
| функции `require_*`, `try_*`, `fn_*` | `EXECUTE` | владелец — отдельная NOLOGIN-роль (новое требование) |

### 3.4 `audit` — append-only

| Объект | Права runtime | Запрещено |
|---|---|---|
| `audit.audit_records` + все партиции | `SELECT, INSERT` | `UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER` |
| `audit.fn_prevent_audit_tampering` | `EXECUTE` (триггерная) | вызывать напрямую не нужно, но EXECUTE безвреден; владелец — NOLOGIN-роль |

Второй слой — триггер `fn_prevent_audit_tampering`; первый — привилегии.
Acceptance проверяет оба слоя отдельно.

### 3.5 `outbox`

| Объект | Права runtime | Комментарий |
|---|---|---|
| `outbox.*` таблицы (7 tenant-scoped + служебные) | `SELECT, INSERT, UPDATE, DELETE` | `TRUNCATE` отозван |
| `claim_batch`, `mark_published`, `mark_failed`, `inactive_tenant_backlog` | `EXECUTE` | владелец `outbox_definer` (BYPASSRLS, NOLOGIN) |
| `fn_ensure_partitions`, `fn_retire_partition`, `fn_retire_old_partitions` | **EXECUTE отозвать у runtime** | maintenance-функции администратора; вызов — только deploy-ролью |

### 3.6 `analytics`

В каноническом bootstrap таблиц нет. Правило: `USAGE` + `SELECT` на таблицы,
`SELECT` в default ACL, `TRUNCATE/REFERENCES/TRIGGER` отозваны. Любая будущая
таблица автоматически read-only для runtime.

### 3.7 `accounting` — четыре обязательных блока (вне фазы 2, D-7)

Раздел остаётся описанием **целевого** объёма и входом в отдельный WO
(`WO_ACCOUNTING_TARGET_DDL.md`). В фазе 2 (`098`–`101`) по нему не создаётся ни одного
объекта и не выдаётся ни одного права (D-7, §8.2).

**(1) Существующие объекты.**
В канонической цепочке — **ноль**: схема не создаётся ни bootstrap, ни `090`…`097`.
В основной БД — 38 отношений (`accounting_event` — partitioned), из них 9 с
`company_id`, 0 с `tenant_id`, 0 с RLS. Ни одна не описана версионированным DDL
этого репозитория (`backend/accounting/ddl/accounting_full_schema.sql` — legacy
overlay, не входит в цепочку). Наличие схемы в legacy-файле **не является**
разрешением создавать её в целевой архитектуре.

**(2) Целевые runtime-права — SUPERSEDED §9.7 (D-3 REVISE).**
Раздел сохранён как evidence о фактическом SQL-доступе кода (`backend/accounting/**/*.py`,
учтены `INSERT INTO` / `UPDATE` / `DELETE FROM` / `FROM|JOIN`), но **не является
источником прав**: P-A отклонён, единственный источник истины — §9.7. Классификация
ниже расходится с §9.7 в четырёх местах намеренно (append-only vs mutable) и при
реализации `098` берётся из §9.7.

| Класс (evidence) | Таблицы | Права (не источник истины) |
|---|---|---|
| Append-only posting | `ledger_entry`, `ledger_line`, `accounting_event`, `event_transaction`, `event_document`, `decision_explanation`, `recognition_snapshot`, `posting_batch`, `posting_decision_link`, `reconciliation_*`, `tax_register_entry`, `tax_explanation` | см. §9.7 (часть классов разбита: `reconciliation_run` — `UPDATE`, `accounting_decision` — `INSERT`-only) |
| Mutable workflow | `accounting_decision`, `approval_workflow`, `control_action`, `report_draft`, `report_template_version`, `submission_package`, `tax_assignment`, `tax_period`, `tax_register`, `reconciliation_run` | см. §9.7 |
| Справочники | `tax_regime`, `tax_policy`, `tax_policy_version`, `tax_rule`, `report_template`, `chart_of_accounts` (в целевом DDL **retired**, `TARGET_SCHEMA.md:10`) | `SELECT` |
| Служебные | `execution_budget_reservation` | `SELECT, INSERT` |
| `DELETE` | только `execution_budget_reservation` | единственный `DELETE` в коде accounting |
| Представления | `v_ledger_entry`, `v_posting_leg`, `v_entity_balance` (целевые) | `SELECT`, `security_invoker = true` |

Целевые таблицы `TARGET_SCHEMA.md`: `accounting_entity`, `entity_access`,
`ledger_entry`, `ledger_line`, `obligation`, `tax_regime`, функции
`accounting.require_entity_scope`. Их создание и права — предмет отдельного WO
«Accounting Target DDL» (D-7), а не `098` и не P0-скрипта.

**(3) Ранее «runtime не должен видеть» — уточнено §9.4 и §9.7.**
`system_state`, `system_metrics_snapshot`, `report_audit_*` — без прямых прав (только
`SELECT` для `report_audit_*`). `report_cell` и `submission_package` **входят** в §9.7
(`report_cell` — `SELECT, INSERT, UPDATE` как часть черновика; `submission_package` —
`SELECT`). `accounting.chart_of_accounts` не должен существовать в целевом DDL.

**(4) default ACL для новых объектов accounting — вне фазы 2 (исправлено по D-7).**
В целевой цепочке схемы `accounting` нет, поэтому `ALTER DEFAULT PRIVILEGES IN SCHEMA
accounting` в `098`–`101` невыполним; на существующей схеме основной БД он был бы
изменением accounting вне D-7. Поэтому фаза 2 **не** трогает default ACL accounting.
Целевой default ACL задаёт WO «Accounting Target DDL» **до** первого `CREATE`:
`REVOKE ALL` для runtime на таблицы/последовательности, затем адресные `GRANT`.
Fail-closed в фазе 2 обеспечивается тем, что у runtime нет `USAGE` на схему
`accounting`: новый объект там недоступен независимо от его собственного ACL.
Остаточный риск (широкий default ACL на существующей схеме) фиксируется read-only
снимком в preflight `098` и переносится в WO как обязательный первый шаг.

**Изоляция accounting — RLS там, где есть `entity_id`, function-only где нет (§9.3–9.4).**
В legacy-схеме `tenant_id` нет; целевые таблицы несут `entity_id`, и на них стоят две
RESTRICTIVE политики (`tenant` + `entity_scope`). `require_entity_scope()` может только
сужать membership-набор (§9.3). Acceptance-критерий — §12 A13–A16: сессия tenant A не
читает строки entity tenant B ни прямым запросом, ни JOIN, ни представлением, ни
функцией; таблицы без `entity_id` runtime напрямую не читает.

---

## 4. Контракт definer-ролей

Общие атрибуты обеих ролей: `NOLOGIN`, `NOINHERIT`, `CONNECTION LIMIT 0`,
`NOSUPERUSER`, `NOCREATEROLE`, `NOCREATEDB`, без членства в других ролях и без
членов. Владелец функции назначается явно (`ALTER FUNCTION ... OWNER TO`),
`REVOKE ALL ... FROM PUBLIC`, `GRANT EXECUTE ... TO <runtime>_rls`.

Восемь definer-функций `app.*`/`audit.*` из canonical DDL — отдельный перечень и три
роли: §10. Требования к атрибутам и к `099` там же; этот раздел их не дублирует.

### 4.1 `app.login_tenant_status(uuid)`

| Пункт | Требование |
|---|---|
| Владелец | `<runtime>_tenant_status_definer` |
| Табличные права владельца | `SELECT` только на `public.tenants`; ничего больше |
| search_path | `pg_catalog, pg_temp` (pg_temp последним), все имена квалифицированы |
| `PUBLIC EXECUTE` | отозван |
| runtime | только `EXECUTE` |
| BYPASSRLS | **только при доказанной необходимости** (см. 4.3) |

### 4.2 `app.login_membership(uuid)`

| Пункт | Требование |
|---|---|
| Владелец | `<runtime>_login_membership_definer` (новая роль) |
| Табличные права владельца | `SELECT` только на `public.organization_members` и `app.organizations` |
| search_path | `pg_catalog, pg_temp`, имена квалифицированы |
| Возврат | `role_code text, tenant_id uuid` |
| `PUBLIC EXECUTE` | отозван |
| runtime | только `EXECUTE` |

Тело (текущий P0-скрипт, строки 56–62): `public.organization_members om JOIN
app.organizations o ON o.organization_id = om.organization_id WHERE om.user_id = $1`.
Обе таблицы канонические; подтверждено.

### 4.3 Доказательство необходимости BYPASSRLS

Для `login_tenant_status`: `public.tenants` после P0B имеет FORCE RLS, а pre-auth
сессия не имеет `app.tenant_id`, поэтому функция под NOBYPASSRLS владельцем вернёт
0 строк. Требуется **экспериментальное подтверждение** (не рассуждение):

1. clean DB → `100_p0b` → подключение под владельцем без BYPASSRLS → `SELECT` из
   функции → 0 строк;
2. тот же вызов с `BYPASSRLS` → ровно 1 строка нужного tenant;
3. под runtime: `SELECT * FROM public.tenants` → 0 строк (RLS), `SELECT * FROM
   app.login_tenant_status($other_tenant)` → не раскрывает чужой tenant;
4. прямой вызов с чужим tenant UUID → отказ/0 строк;
5. `pg_roles.rolbypassrls` для runtime = `false`, членство runtime в definer-роли = 0.

Для `login_membership`: та же процедура; если чтение `organization_members`/
`app.organizations` проходит без BYPASSRLS (они не под FORCE RLS для владельца-роли
вне tenant-контекста), BYPASSRLS **не выдаётся**.

Пока пункты 1–5 не выполнены, BYPASSRLS считается не обоснованным и в `099` не
включается.

---

## 5. Зависимости и точный порядок миграций

| # | Артефакт | Зависит от | Идемпотентность | Откат |
|---|---|---|---|---|
| 0 | `canonical_schema_bootstrap.sql` | — | да (`IF NOT EXISTS`) | пересоздание БД |
| 1 | `090`…`095` | 0 | да | по партициям/функциям |
| 2 | `096_knowledge_revisions.sql` | 1 | да | drop таблицы |
| 3 | `096_knowledge_revisions_runtime_grants.sql` | 2 | да (`-v runtime_role`) | revoke |
| 4 | `097_knowledge_revisions_tenant_fk.sql` | 2,3 | да (`NOT VALID` → `VALIDATE`) | drop constraint |
| 5 | **`098_p0b_ledger_integrity_and_preauth_ddl.sql`** (новый) | 0 | да (preflight + `IF NOT EXISTS`) | вернуть тело функции 7 из canonical, `DROP FUNCTION` двух pre-auth функций. DDL ledger (`UNIQUE`/`FK`) — **не здесь**, а в `098B`. Схема `accounting` не затрагивается |
| 5-L | **`098B_p0b_ledger_structural_integrity.sql`** — этап 2-L (D-8 + F-9). **Обязательный шаг цепочки, не опция**: отдельно утверждается Owner, но без него `099`–`101` не применяются | 5 | да (preflight + `IF NOT EXISTS`) | `DROP CONSTRAINT fk_posting_legs_entry_tenant`, вернуть одностолбцовый FK только при 0 чужих ног, `DROP CONSTRAINT uq_ledger_entries_id_tenant`, `DROP TRIGGER` двух constraint-триггеров, `DROP FUNCTION fn_verify_ledger_complete`, тело `fn_verify_ledger_balance` остаётся из `098` |
| 6 | **`099_p0b_definer_roles.sql`** (новый) | 0, 5, 5-L | да (`IF NOT EXISTS` по `pg_roles`) | вернуть `OWNER TO` bootstrap-владельца; `DROP ROLE` только после `REASSIGN`/`DROP OWNED` |
| 7 | **`100_p0b_identity_rls.sql`** (новый) | 5, 5-L, 6 | да (`DROP POLICY IF EXISTS`) | drop политик по exact-именам, снять `FORCE`/`DISABLE`; `accounting` не затрагивается |
| 8 | **`101_p0b_acl_and_default_acl.sql`** (новый) | 0, 5-L, 7 | да (derive-from-catalog) | восстановить ACL из снимка блока 0 `101`, а не «повторным `--apply`» |
| 9 | `init_runtime_privileges.py --apply` | 1–8, 5-L, **последним** | да (derive-from-catalog) | повторный прогон каталога |
| 10 | `init_runtime_privileges.py --verify-only` | 9 | read-only | — |

**Единственная допустимая цепочка фазы 2:**
`bootstrap → 090…097 → 098 → 098B → 099 → 100 → 101 → init_runtime_privileges --apply → --verify-only`.
Применение `099`–`101` без `098B` запрещено и проверяется preflight-блоком `099`
(§15.2, блок 0): отсутствие составного FK или обоих constraint-триггеров — STOP.

Правила порядка:
- **D-7**: `098`–`101` не создают `accounting` и не выдают на неё прав;
  `execution_budget_reservation`, `accounting_entity`, `entity_access` и прочие
  accounting-объекты **не** переезжают в `098`. Они — предмет
  `WO_ACCOUNTING_TARGET_DDL.md` после P0B. 38 legacy-отношений не удаляются и не
  перестраиваются.
- **D-8/F-9**: `098B` — обязательный этап 2-L, встроенный в цепочку **между `098` и
  `099`**: `098 → 098B → 099 → 100 → 101`. Отдельного согласования Owner требует сам
  факт применения `098B`, но не порядок: `099`–`101` не применяются на состоянии без
  составного FK и двух constraint-триггеров (preflight `099`, §15.2 блок 0). `098`
  в одиночку не является релизным состоянием: tenant-integrity инвариант D-8 и проверка
  полноты проводки F-9 появляются только в `098B`. Если `098B` не утверждён, фаза 2
  остаётся неприменённой целиком, а не «применённой без 2-L».
- `P0_RUNTIME_IDENTITY.sql` и `P0B_PREAUTH_TENANT_ACCESS.sql` после `098`…`101`
  помечаются **superseded** и не применяются: их содержимое целиком покрыто
  версионированными миграциями. В основную БД они не применяются.
- WI-2 (`--apply`) остаётся последним писателем и содержит audit/knowledge_revisions
  правила **в самом каталоге**, а не отдельными REVOKE после него. Accounting в
  каталоге WI-2 — явное **исключение**: ноль ожидаемых прав и fail-closed проверка
  «любое право на `accounting.*` = ошибка» (D-7).
- `099` создаёт три definer-роли §10.3, отзывает `PUBLIC EXECUTE` на 8 функций
  (`canonical_schema_bootstrap.sql:405-417`), переназначает владельцев 1-6 и 8,
  а функцию 7 переводит в `SECURITY INVOKER` (D-5.1-a, §10.4.1) и выдаёт
  `EXECUTE` только адресно. Решение принято, шаг разблокирован.
- `098` меняет тело `fn_verify_ledger_balance` **до** включения `FORCE RLS` в `100`
  (§10.4.1), чтобы не было окна «тихого успеха».
- `100` включает `FORCE RLS` и политики §9.3 **только** для `public`/`app` и
  transitional `knowledge`; `accounting.require_entity_scope()` и политики accounting
  в фазу 2 не входят (D-7) и создаются отдельным WO. `app.bind_session(p_entity_ids
  uuid[])` с валидацией массива остаётся в `098`.
- `101`/WI-2 включают transitional-строки §11.2 в каталог: право, которого нет в
  каталоге, не выдаётся; `analytics` — только `SELECT`; `automation_schedules` —
  только `SELECT` (F-2).
- Drift-тест (`backend/tests/unit/core/test_runtime_privileges_knowledge_revisions.py`)
  расширяется на `096` grants, `098`…`101`, §11.2 и `init_runtime_privileges.py`:
  расхождение = падение, а не предупреждение.

---

## 6. Критерии остановки (fail-closed)

Миграция обязана остановиться с диагностикой и ненулевым кодом, не «чинить» данные:

| Условие | Артефакт | Диагностика |
|---|---|---|
| `NULL tenant_id` в `app.compliance_audits` или `app.agent_tool_calls` до `SET NOT NULL` | `100` | число строк + список id, `RAISE EXCEPTION`, rollback |
| Отсутствует целевая схема/таблица из матрицы (в т.ч. `accounting`) | `098`, `099`, `101`, WI-2 | имя отсутствующего объекта |
| Расхождение grant-файла и каталога WI-2 | drift-тест, `--apply` | `MISSING`/`EXTRA` по объекту и привилегии |
| Лишняя привилегия (`UPDATE/DELETE` на audit, `UPDATE` на `knowledge_revisions`) | `--verify-only`, automation check | именованная ошибка + команда починки |
| BYPASSRLS у роли без записанного обоснования | `099` | имя роли, требуемая ссылка на тест |
| Владелец `fn_verify_ledger_balance` без `BYPASSRLS` и без D-5.1-a при `FORCE RLS` на `app.posting_legs` | `099`, `100` | `RAISE EXCEPTION`: «balance trigger would silently pass (INV-038)» |
| Переходное право не из каталога §11.2 или `UPDATE` на `automation.automation_schedules` | `098`…`101`, WI-2 | имя объекта/права + ссылка на строку каталога |
| Прямое право runtime на `accounting`-таблицу без `entity_id` | `098`, WI-2 | имя таблицы; предписание «function-only» |
| Право на `knowledge.graph_*` без включённой RLS и политики | `100`, WI-2 | имя таблицы; ссылка на F-3 |
| Обращение к БД вне allowlist (oid/DSN) | все скрипты | отказ до выполнения SQL |
| Сироты FK `knowledge_revisions.tenant_id` | `097` | уже реализовано: падение с числом сирот |

---

## 7. Acceptance (фаза 3) — изолированная БД, команды

```bash
# 0. отдельная БД; основная БД не участвует
createdb p0b_accept
export ACC="postgresql:///p0b_accept"

# 1. канонический DDL
psql -X -v ON_ERROR_STOP=1 -d p0b_accept -f backend/migrations/ddl/canonical_schema_bootstrap.sql

# 2. 090..097 по порядку; 096 grants и 097 — с runtime-ролью
for f in 090 091 092 093 094 095 096; do psql -X -q -v ON_ERROR_STOP=1 -d p0b_accept -f backend/migrations/ddl/${f}*.sql; done
psql -X -q -v ON_ERROR_STOP=1 -v runtime_role="$RT" -d p0b_accept -f backend/migrations/ddl/096_knowledge_revisions_runtime_grants.sql
psql -X -q -v ON_ERROR_STOP=1 -d p0b_accept -f backend/migrations/ddl/097_knowledge_revisions_tenant_fk.sql

# 3. новые миграции
for f in 098 099 100 101; do psql -X -q -v ON_ERROR_STOP=1 -v runtime_role="$RT" -d p0b_accept -f backend/migrations/ddl/${f}*.sql; done

# 4. WI-2 последним
PYTHONPATH=$PWD/backend:$PWD .venv/bin/python -m backend.scripts.init_runtime_privileges --admin-dsn "$ADMIN" --dsn "$RT_DSN" --apply
PYTHONPATH=$PWD/backend:$PWD .venv/bin/python -m backend.scripts.init_runtime_privileges --admin-dsn "$ADMIN" --dsn "$RT_DSN" --verify-only

# 5. automation check + тесты
PYTHONPATH=$PWD/backend:$PWD .venv/bin/python -m backend.scripts.run_automation_check --dsn "$RT_DSN"
.venv/bin/python -m pytest backend/tests/unit/core tests/integration/app/test_runtime_privileges_knowledge_revisions.py -q -p no:randomly
```

Acceptance-проверки (все — автоматические, списки из каталога, не из документа):

| # | Проверка | Ожидание |
|---|---|---|
| A1 | Матрица: для каждого объекта из каталога фактические ACL = целевые | `MISSING=0`, `EXTRA=0` |
| A2 | default ACL на **специально созданных** тестовых таблицах в схемах фазы 2 | `public/app/outbox` — CRUD; `audit` — `SELECT,INSERT`; `analytics` — `SELECT`; `compliance/knowledge/automation/outbox_archive` — `REVOKE ALL`. **`accounting` не проверяется в фазе 2**: схемы нет в целевой цепочке, default ACL задаётся в `WO_ACCOUNTING_TARGET_DDL.md` (D-7) |
| A3 | `audit.*` append-only | `UPDATE` и `DELETE` под runtime → `permission denied`; прямой триггерный тест |
| A4 | `public.knowledge_revisions` | `SELECT, INSERT` есть; `UPDATE/DELETE/TRUNCATE/REFERENCES/TRIGGER` → отказ |
| A5 | `public.tenants` | runtime видит ровно 1 строку (свою); без контекста — 0 строк, без ошибки |
| A6 | `public.tenant_configurations` | видна только своя конфигурация; без контекста — исключение `require_tenant_id` |
| A7 | definer-функции | чужой tenant UUID → 0 строк/отказ; прямой `SELECT` из таблиц под runtime — 0 строк |
| A8 | `app.compliance_audits`, `app.agent_tool_calls` | `tenant_id NOT NULL`; preflight при NULL останавливает миграцию |
| A9 | tenant-scoped таблицы | **все** (из каталога: 77 в целевой цепочке) имеют ENABLE+FORCE+политику; исключения — только `tenants`/`tenant_configurations` с своими политиками |
| A10 | accounting | **N/A в фазе 2** (D-7): объектов нет, прав нет. Проверка entity scope переносится в `WO_ACCOUNTING_TARGET_DDL.md` (§7); в фазе 2 вместо неё A18 — ноль прав и ноль объектов |
| A11 | привилегии роли | `superuser=f, bypassrls=f, createrole=f, createdb=f`, членств 0, `CREATE` на схемах 0 |
| A12 | повторный прогон `098`…`101` и WI-2 | `changed: False`, `revoked: 0` |

---

## 8. Решения Owner (2026-12-05) — вердикты

| ID | Вердикт Owner | Обязательное условие / что меняется в плане |
|---|---|---|
| D-1 `analytics` | **APPROVE (a)** | Transitional строка `USAGE + SELECT` со статусом `retired (Target Schema)`; default ACL — только `SELECT`; drift-тест §12 A20 запрещает появление любого другого права на новых объектах `analytics` |
| D-2 `knowledge_revisions` | **APPROVE (a)** | `public.knowledge_revisions` остаётся в контракте `096`/`097` (runtime `SELECT, INSERT`, append-only). Перенос в `app` — отдельный WO с пересмотром FK, grants, RLS и drift-теста |
| D-3 `accounting` | **REVISE** | P-A (прямые права по §3.7) **отклонён**: сегодня authz в accounting — только tenant→company (`backend/api/tenant_accounting.py:123-150`), ни один из смонтированных роутеров не проверяет роль, а `/control/*` **вообще без аутентификации** (`backend/accounting/control/routes.py:17-150`, `actor_role` берётся из тела). P-B (немедленный перенос всех 6 роутеров) **отклонён**. Принята модель P-C — §9: entity-scoped server authorization + RLS где применимо + function-only для таблиц без `entity_id`; инвентаризация роутеров — §9.8 |
| D-4 transitional-схемы | **APPROVE (a)** | Каталог §11: `compliance`, `knowledge`, `automation`, `outbox_archive` с явным transitional-статусом и минимальными правами. CRUD «по факту» **не выдаётся**: каждое право с обоснованием и ссылкой на код; неиспользуемое — `NONE` (deny). Уточнение факта: `automation` — не 1 отношение, а 6 в коде (§11.2) |
| D-5 SECURITY DEFINER | **APPROVE (a)** | 8 функций (перечень §10.1) переназначаются на 3 NOLOGIN-роли по классу полномочий; `PUBLIC EXECUTE` отзывается; `SUPERUSER` — никому; `BYPASSRLS` — только по доказательству §10.4. Перед `099` — проверка тел и зависимостей (сделана, §10.2) |
| D-6 partition maintenance | **APPROVE (a)** | `EXECUTE` у runtime на `fn_ensure_partitions`, `fn_retire_partition`, `fn_retire_old_partitions` отзывается; обслуживание — административный исполнитель. Тела функций в P0B **не** исправляются; несовместимость с canonical DDL — отдельный технический долг (§10.6) |

Обязательное уточнение D-3 выполнено: §9 отвечает на пять вопросов Owner
(источник списка entity, проверка на каждом запросе и JOIN, прямой SQL, отсутствие/
неоднозначность entity, тест подмены `entity_id`).

Дополнительно зафиксированы две находки, меняющие объём фазы 2:

- **F-1.** `app.fn_verify_ledger_balance()` (`canonical_schema_bootstrap.sql:196-224`,
  `SECURITY DEFINER`, единственная из восьми функций с табличной зависимостью) при
  переносе владельца на роль без `BYPASSRLS` и при `FORCE RLS` на `app.posting_legs`
  читает **0 строк** и молча пропускает несбалансированную проводку. Это не косметика,
  а отказ инварианта INV-038. Решение — §10.4 (D-5.1).
- **F-3.** `knowledge.graph_nodes`/`graph_edges`: код прямо утверждает tenant RLS
  (`backend/api/routes/knowledge_query.py:77`, `backend/services/graph_lifecycle_service.py:37`),
  но в canonical DDL `ENABLE ROW LEVEL SECURITY` на этих таблицах отсутствует — то есть
  изоляция существует только в docstring. Переходное право §11.2 выдаётся лишь вместе
  с политикой в `100`; иначе `knowledge` остаётся с правами и без изоляции.
- **F-4 (блокер релиза).** `POST /control/actions/execute` и `/approve` не имеют
  зависимостей аутентификации, а `actor_id`/`actor_role`/`approved_by`/`role` берутся
  из тела запроса (`backend/accounting/control/routes.py:98-143`). Любой, кто дотянется
  до API, исполняет контрольное действие с ролью `admin`. Права accounting не
  расширяются, пока `/control/*` не закрыт аутентификацией и серверной ролью; это
  отдельная работа вне `098`…`101`, но она входит в критерии фазы 3 (A23).
- **F-2.** `automation.automation_schedules` существует в canonical DDL и **не имеет**
  `tenant_id`/`organization_id` (system-wide, `backend/infrastructure/automation/
  repositories/schedule_repository.py:3-5`), при этом runtime пишет в неё. Запись в
  глобальную таблицу из tenant-скоупа — вектор cross-tenant DoS/отказа планировщика;
  transitional-право — `SELECT` (§11.2).

### 8.1 Решения Owner по новым находкам (2026-12-05)

| ID | Вердикт | Влияние на фазу 2 |
|---|---|---|
| D-5.1 (a) | **APPROVE** — `SECURITY INVOKER` для `app.fn_verify_ledger_balance()` | Тело функции меняется: обязательный `app.require_tenant_id()` в начале, затем проверка, что баланс посчитан по **полному ожидаемому набору строк**; недоступные строки или отсутствующий контекст → `RAISE`, а не `0 = 0`. Спецификация — §10.4.1, тест — §14.1 (A24–A26) |
| AS-1 | **APPROVE с уточнением** | GUC — только транспорт контекста от auth-слоя и только сужение; GUC **не является** границей доверия. Доверенная граница — серверная аутентификация и membership. Внесено в threat model §9.1 (T-GUC) и §9.10 (AS-1 переформулирован) |
| AS-2 | **APPROVE** | Роль `*_accounting` — следующий WO. До него права минимальные; расширять их «чтобы роутеры не получали `permission denied`» **запрещено** |
| Automation schedules | **APPROVE** | Runtime не получает записи в `automation.automation_schedules`; запись — админ-исполнитель в отдельном WO. До переноса write-операции завершаются контролируемым отказом (`503 SCHEDULER_WRITE_MOVED`, код фиксируется), без обхода ACL и без работы от tenant-runtime |
| D-3.1 | **APPROVE** | Отдельный WO `WO_CONTROL_PLANE_AUTHZ.md`: аутентификация, серверный actor и роль, проверка полномочия на действие, доверенный `approved_by`. До выполнения `/control/*` — release blocker (F-4) |

**Docstring-решения (4 пункта) — APPROVED AS-IS.** `backend/infrastructure/automation/adapters.py`,
`backend/services/knowledge/security/xml_detector.py`,
`backend/services/deal_context_resolution/property_resolver.py`,
`backend/infrastructure/automation/sla_scan.py` остаются как есть. Красный тест рядом с
изменением не пересматривает контракт: реальные pytest-результаты были отделены от
диагностических shell-проверок, противоречия контракту не установлено. Новых оснований
для правок в отчёте нет — пункт закрыт, в фазе 2 не рассматривается.

### 8.2 Решения Owner (2026-12-06) — D-7, D-8, F-9

| ID | Вердикт Owner | Контракт |
|---|---|---|
| **D-7** Accounting target DDL вне фазы 2 | **APPROVED** — отдельный WO | В `098`–`101` **не создаются** accounting-таблицы и **не выдаются** права на них; существующие 38 отношений основной БД не удаляются и не перестраиваются; runtime не получает дополнительных accounting-привилегий. Полный Accounting Target DDL — отдельный WO (`WO_ACCOUNTING_TARGET_DDL.md`), после завершения P0B |
| **D-8** Составной FK | **APPROVED** | `UNIQUE (ledger_entry_id, tenant_id)` на `app.ledger_entries`; оба столбца `NOT NULL`; `FK (ledger_entry_id, tenant_id) → app.ledger_entries (ledger_entry_id, tenant_id)`, `ON DELETE RESTRICT`; удаление родителя не каскадирует ноги. Узкое дополнение к D9 Core ради tenant integrity: **не** разрешает `entity_id`, смену семантики ledger или общую перестройку таблиц. Устанавливается **отдельным согласованным этапом 2-L** (§15.6) после четырёх preflight-проверок |
| **F-9** Проводка без ног | **REJECT — запрещено** | В завершённом состоянии у проводки **минимум две** ноги, присутствуют дебетовая и кредитовая стороны, сумма дебета равна сумме кредита; `0 = 0` доказательством не является; проверка не может опираться только на видимые через RLS строки и объявлять успех при неполном наборе. Проверка — на границе фиксации транзакции (deferred constraint trigger, §10.4.3). Создание родителя и ног в одной транзакции разрешено. 22 записи без ног в основной БД **не исправляются** миграцией и остаются диагностикой исходного состояния |

Следствия для плана: `098` больше **не** содержит `UNIQUE`/`FK` и не трогает
`accounting`; D-8 и F-9 реализуются `098B`, который встроен в цепочку **между `098` и
`099`** и обязателен для применения `099`–`101` (§15.6). `098` в одиночку релизным
состоянием не является; до `098B` INV-038 держится телом функции (§10.4.1), после —
телом функции, составным FK и двумя отложенными constraint-триггерами. Право Owner
утвердить `098B` остаётся: без него вся фаза 2 не применяется.

### 8.3 Директива Owner (2026-12-06, редакция 2) — порядок и приёмка `098B`

| Пункт | Решение |
|---|---|
| Порядок | `098 → 098B → 099 → 100 → 101` — единственная допустимая цепочка. `098B` — **обязательная зависимость**, а не необязательное дополнение; `099`–`101` без неё не применяются (preflight-гейт §15.2, блок 0) |
| Утверждение | `098B` требует отдельного решения Owner до применения; `098`–`101` в целом пока не утверждены |
| Тесты `098B` | Восемь поведенческих проверок: (1) проводка и ноги в одной транзакции проходят; (2) проводка без ног на `COMMIT` отклоняется; (3) одна нога отклоняется; (4) две ноги одной стороны отклоняются; (5) `debit = credit = 0` отклоняется; (6) несбалансированные ноги отклоняются; (7) исправление до `COMMIT` позволяет успешный commit; (8) проверка корректна под RLS и `NOBYPASSRLS`. Покрытие: A26b-2-L, A26e, A26f, A26h, A26g/A26e, A25, A26i, preflight п.4 + acceptance после `101`. Неизменяемость после фиксации (ревизия 3): A26j–A26n |
| Откат | Тест отката на каждое из четырёх неуспешных preflight (P1–P4, §15.5 п.6) |
| Данные | 22 существующие записи без ног **не исправляются** автоматически; миграция их не трогает |
### 8.4 Статус утверждения (зафиксировано 2026-12-06)

| Пункт | Вердикт | Следствие для плана |
|---|---|---|
| D-7 — Accounting вне P0B | APPROVED | `098`–`101` и `098B` не создают `accounting.*`, не меняют её и не выдают прав; полный DDL — отдельный WO `102+` |
| D-8 — составной FK | APPROVED | `(ledger_entry_id, tenant_id)` — обязательный структурный инвариант; реализуется только в `098B` |
| F-9 — проводка без ног | REJECT | отложенная проверка полноты в `098B`; 22 существующие записи — диагностика, не «починка» |
| Accounting Target DDL, WO `102+` | отдельный этап после P0B | вход — только после всей цепочки и зелёного acceptance |
| Миграции `098`–`101` | **не утверждены** | не пишутся и не применяются до решения Owner |
| Миграция `098B` | **требует отдельного согласования** | порядок при этом обязателен: `098 → 098B → 099 → 100 → 101`; `099`–`101` без `098B` не применяются |
| Четыре решения по docstring (§12) | APPROVED AS-IS | не переоткрываются |

Пока действуют эти статусы, `098B` существует только как спецификация §15.6; ни один
её объект в кластере не создан.

### 8.5 Ревизия 3 (2026-12-06): закрытие B6/B7 и статус фазы 2

| Замечание Owner | Исправление в этом документе |
|---|---|
| **B6** — `SECURITY DEFINER` pre-auth функции исполняемы для `PUBLIC` в окне между `098` и `099` | функции создаются только в `099` (блок 2) вместе с `REVOKE ALL … FROM PUBLIC` в **одной транзакции**; `098` не создаёт функций, кроме замены тела функции 7 (`grep -c 'CREATE FUNCTION'` = 1) |
| **B7** — общий запрет ACL противоречит `REVOKE` в `099` | §15 правило 3 заменено таблицей по файлам: `098`/`100` — ни одного ACL-оператора; `098B` — один `REVOKE`; `099` — только `REVOKE … FROM PUBLIC` на собственные pre-auth функции, ни одного табличного `GRANT`; `101` — все runtime-права и default ACL |
| **F-9** — нет неизменяемости `ledger` после фиксации | A26j–A26n: `UPDATE`/`DELETE` отвергаются `42501` существующими `trg_*_immutable` (`canonical_schema_bootstrap.sql:2327–2335`), легальный append-only путь — A26m, перенос ноги — A26n (вторая часть — при снятом immutable-триггере обе проводки проверяются) |
| **§15.6** — нужен точный контракт FK и триггеров | §15.6.3: таблица требований по каталогу (`confdeltype='r'`, `confmatchtype='s'`, `confkey`, `tgdeferrable`, `tgfoid`), поведение при частично существующих объектах; §15.6.5 — откат на частичном состоянии, §15.6.6 п.5a |

Статус фазы 2: **NOT APPROVED — PHASE 2**. До отдельных решений Owner по фазе 2 и по
`098B` разрешено только исправление документа и тестовых контрактов; SQL `098`–`101`
не пишется, `098B` не применяется, основная БД не меняется, commit/push запрещён.

## 9. D-3 (REVISE): модель авторизации Accounting Entity

Принята модель **P-C**: серверный entity-authorization layer + RLS там, где есть
колонка-скоуп, + function-only там, где её нет. Ни один слой не полагается на фильтры
frontend или ORM.

### 9.1 Модель доверия

| Элемент | Значение |
|---|---|
| Активы | `app.ledger_entries`, `app.posting_legs` (деньги, неизменяемы), `accounting.*` (налог, признание, отчётность), `accounting.entity_access` (скоуп), `audit.audit_records` |
| Точки входа | 6 смонтированных роутеров (`backend/api/router.py:72-77`), сервисный слой `backend/accounting/**`, прямой SQL под runtime-ролью, definer-функции |
| Границы доверия | HTTP → сервер (JWT проверен, `user_id` только из токена) → сессия БД (`GUC` — **недоверенный** со стороны БД) → definer-граница |
| Доверенное утверждение | `app.current_user_id` выставляется сервером из проверенного токена в начале транзакции; всё остальное выводится из БД |

STRIDE по поверхности: Spoofing — подмена `current_user_id`/`current_entity_ids` в
сессии; Tampering — `entity_id` в path/body/JSON; Repudiation — override entity без
аудита; Disclosure — JOIN/VIEW/агрегат/функция через границу entity; DoS — агрегат по
всем entity или запись в глобальную таблицу; Elevation — прямой DML под runtime.

**T-GUC (threat, AS-1).** Runtime-пользователь PostgreSQL имеет право `SET
app.current_tenant_id`, `app.current_user_id`, `app.current_entity_ids` — это не запретить
без `REVOKE SET` на параметры (недоступно для custom GUC). Отсюда прямое следствие для
модели: **GUC — транспорт, а не граница доверия**. Доверенная граница — серверная
аутентификация (проверенный JWT) + проверка membership в БД + серверный резолв entity;
GUC может только передать этот результат и только **сузить** его. Проверка изоляции
(entity/tenant) обязана опираться на данные БД (`entity_access`, `organization_members`),
которые runtime не может переписать: запись в `accounting.entity_access` —
admin-plane, у runtime только `SELECT` (§9.7).

### 9.2 Q1. Как сервер получает список разрешённых Entity

1. `user_id` — только из проверенного токена, никогда из body/query.
2. `membership_id` и `role_code` — запросом к `public.organization_members` в тенанте
   сессии (claims не авторизуют).
3. Скоуп: `accounting.entity_access` по `membership_id`; строк **нет** — организация-wide
   (все entity тенанта); строки есть — ровно они; membership не найден — пустой набор.
4. Результат кэшируется на транзакцию и **никогда** не принимается от клиента.

### 9.3 Q2. Проверка на каждом запросе и в JOIN

- В начале транзакции, после authz и до первого запроса: `SET LOCAL
  app.current_user_id = <из токена>` и `SET LOCAL app.current_entity_ids = <вычислено
  сервером>`. `SET LOCAL` — без утечки в пул.
- `accounting.require_entity_scope() returns uuid[]` — `SECURITY DEFINER`, `STABLE`,
  фиксированный `search_path`. **Изменение контракта (ревизия D-3):** переданный набор
  может только **сужать** вычисленный по membership, никогда не расширять:
  `effective = membership_set ∩ bound_set`; при пустом пересечении — `{}` (fail-closed).
  Прежняя формулировка `TARGET_SCHEMA` §3 («GUC задан → берём его») допускала
  расширение скоупа одним `SET`, поэтому заменяется.
- Политики на таблицах с `entity_id`: две **RESTRICTIVE** политики — `tenant_isolation_hard`
  и `entity_scope` (`entity_id = ANY(require_entity_scope())`). RESTRICTIVE → AND:
  ошибка в одной не расширяет другую.
- JOIN: каждая присоединяемая таблица защищена тем же предикатом, поэтому JOIN не может
  вернуть чужую строку. Таблицы без `entity_id` runtime напрямую не читает (§9.4), значит
  JOIN через них невозможен по правам, а не по дисциплине кода.

### 9.4 Q3. Прямой SQL под runtime-ролью

| Класс объекта | Механизм | Что доказывает тест |
|---|---|---|
| Есть `tenant_id` + `entity_id` (целевые accounting-таблицы) | `FORCE RLS` + две RESTRICTIVE политики; runtime не владелец таблицы | A13, A14, A15 |
| Нет колонки-скоупа (legacy 38 отношений, `report_audit_*`, `system_*`) | у runtime **нет прямых прав**; доступ только `EXECUTE` definer-функции, которая принимает entity и проверяет скоуп | A18 |
| Представления `v_ledger_entry`, `v_posting_leg`, `v_entity_balance` | `security_invoker = true` (PG15+), владелец — не definer-роль; RLS базовых таблиц применяется | A15 |
| Новые таблицы | default ACL `SELECT, INSERT`; `098` обязан создать `entity_id NOT NULL` + политики; drift-тест перечисляет каталог | A18, A20 |

Явно: DB-граница защищает от **ошибки приложения** (забытый `WHERE`, новый JOIN,
случайный `SELECT *`). Она не защищает от полностью скомпрометированного процесса,
который вызывает `app.bind_session(uuid, uuid, text, uuid[])` с чужими значениями —
это та же граница доверия, что и выпуск токена (§9.10, AS-1).

### 9.5 Q4. Нет Entity, неоднозначно, override

| Ситуация | Поведение |
|---|---|
| У организации 0 entity | accounting-эндпоинты: `403 ACCOUNTING_ENTITY_REQUIRED`; entity не создаётся неявно; не-accounting эндпоинты работают |
| >1 entity и `entity_id` не передан | `409 ENTITY_AMBIGUOUS`, в теле только список допустимых `entity_id` |
| `entity_id` передан, но не в скоупе | `404 ENTITY_NOT_FOUND` (не 403 — чтобы не раскрывать существование чужой entity; тот же приём, что `foreign property 404` в DECISIONS) |
| `entity_id` в path ≠ в body | `422 ENTITY_CONTEXT_MISMATCH` |
| Override (не совпадает с единственной entity организации) | требует строки `entity_access`; иначе `404`; при успехе — обязательная запись `audit.audit_records` в той же транзакции |
| Сессия без `current_user_id` | `require_entity_scope()` → `{}`; прямые запросы → 0 строк (не исключение) |

### 9.6 Q5. Тесты подмены `entity_id` (спецификация; реализация — фаза 3)

| ID | Сценарий | Ожидание |
|---|---|---|
| T-1 | `GET` с `entity_id` чужой entity в path | `404 ENTITY_NOT_FOUND`, тело без имени/ИНН |
| T-2 | `POST` с `entity_id` чужой entity в body | `404`, строк не создано (`count` до = после) |
| T-3 | `entity_id` в path одной, в body другой | `422 ENTITY_CONTEXT_MISMATCH` |
| T-4 | Прямой `SELECT ... WHERE entity_id = <чужая>` под runtime | 0 строк |
| T-5 | Тот же запрос **без** `WHERE entity_id` | только строки скоупа (RLS) |
| T-6 | JOIN/агрегат (`SUM` по posting legs двух entity) | сумма только по своим entity |
| T-7 | `SET LOCAL app.current_entity_ids = '{чужая}'` и запрос | 0 строк (`membership ∩ bound = {}`) |
| T-8 | Вызов definer-функции с чужим `entity_id` | исключение / 0 строк, не «тихий успех» |
| T-9 | Override без `entity_access` | `404` + ни одной строки аудита |
| T-10 | Override с `entity_access` | успех + ровно одна строка `audit.audit_records` |

### 9.7 Целевая accounting access matrix (**не применяется в фазе 2**)

> Эта матрица — проект целевого состояния. Решением D-7 (§16) она **не входит в фазу 2**:
> `098` не создаёт accounting-объектов, `101` не выдаёт на них прав. Матрица становится
> входом для WO_ACCOUNTING_TARGET_DDL.md и не является разрешением на `GRANT`.
| Объект | Права runtime | Обоснование | Запрещено |
|---|---|---|---|
| `accounting.accounting_entity` | `SELECT` | резолв скоупа и отображение реквизитов | `INSERT/UPDATE/DELETE` — admin-plane |
| `accounting.entity_access` | `SELECT` | вычисление скоупа | запись — admin-plane |
| `accounting.obligation` | `SELECT, INSERT, UPDATE` | обязательство меняет статус (issued/paid/overdue) | `DELETE` — закрытие статусом |
| `accounting.recognition_snapshot`, `accounting_decision`, `decision_explanation` | `SELECT, INSERT` | факты признания append-only; исправление — новая запись | `UPDATE/DELETE` |
| `accounting.posting_batch`, `posting_decision_link` | `SELECT, INSERT` | батч проводок неизменяем после создания | `UPDATE/DELETE` |
| `accounting.reconciliation_run`, `reconciliation_item` | `SELECT, INSERT, UPDATE` | прогон сверки меняет статус/результат | `DELETE` |
| `accounting.tax_period`, `tax_assignment` | `SELECT, INSERT, UPDATE` | жизненный цикл периода/назначения | `DELETE` |
| `accounting.tax_register`, `tax_register_entry`, `tax_explanation` | `SELECT, INSERT` | налоговый регистр append-only | `UPDATE/DELETE` |
| `accounting.tax_regime`, `tax_policy`, `tax_policy_version`, `tax_rule`, `report_template` | `SELECT` | справочники; редактирование — admin-plane | `INSERT/UPDATE/DELETE` |
| `accounting.report_template_version`, `report_draft`, `report_cell` | `SELECT, INSERT, UPDATE` | черновик отчёта редактируется до submit | `DELETE` |
| `accounting.submission_package`, `report_audit_*` | `SELECT` | после submit неизменяемо; аудит пишется definer-слоем | любой DML |
| `app.ledger_entries`, `app.posting_legs` | `SELECT, INSERT` | единственная точка проводки; неизменяемость — триггеры + REVOKE | `UPDATE/DELETE/TRUNCATE` |
| `accounting.v_ledger_entry`, `v_posting_leg`, `v_entity_balance` | `SELECT` | read-only проекции, `security_invoker` | владение definer-ролью |

Матрица на уровне **отношений** не печатается вручную: `098` выводит её из каталога
(как WI-2 в `init_runtime_privileges.py`) + карту DML из кода, а тест A18 сравнивает
фактический ACL с ожидаемым (`MISSING = 0`, `EXTRA = 0`). Legacy 38 отношений в
целевой архитектуре **не существуют** (пересборка overlay, `TARGET_SCHEMA` §5, D-1).

**Переходный период (до `098`).** 6 роутеров остаются смонтированными, но за
серверным middleware: без резолва entity и без записи строки в каталог прав роутер
отвечает `403 ENTITY_CONTEXT_UNAVAILABLE` и не выполняет SQL к `accounting.*`. Это и
есть причина отклонения P-A: прямые права без per-user authz сегодня означают «любой
член организации видит и меняет всю бухгалтерию» — ни в одном из пяти смонтированных
роутеров нет проверки роли, а `/control/*` не требует даже аутентификации (§9.8, F-4).

### 9.8 Инвентаризация шести смонтированных роутеров (факты)

| # | Роутер (модуль) | Строка в `router.py` | AuthZ сегодня | Что нужно до выдачи прав |
|---|---|---|---|---|
| 1 | `backend/accounting/api/routes.py` | 72 | `get_accounting_tenant` (company из организации), без роли | entity resolve + `entity_access` + роль на запись |
| 2 | `backend/accounting/ledger/api/routes.py` | 73 | то же | то же; ledger — `INSERT`-only, `UPDATE/DELETE` не выдавать |
| 3 | `backend/accounting/tax/api/routes.py` | 74 | то же | то же + справочники read-only |
| 4 | `backend/accounting/report/routes.py` | 75 | то же | то же; submit — отдельное право/аудит |
| 5 | `backend/accounting/reconciliation/routes.py` | 76 | то же | то же; прогон сверки — `UPDATE` статуса |
| 6 | `backend/accounting/control/routes.py` | 77 | **нет зависимостей аутентификации**; `actor_id`/`actor_role`/`approved_by`/`role` читаются из тела запроса | аутентификация + серверная роль (не из тела) + entity/админ-плоскость; `execute`/`approve` — только admin |

`/control/*` пишет `accounting.control_action` и читает `accounting.system_state` через
пул бухгалтерии, то есть под привилегированной ролью. Пункт 6 — **блокер релиза**:
неаутентифицированный вызов `POST /control/actions/execute` с `actor_role: "admin"`
в теле исполняет действие от имени администратора (F-4).

`backend/api/routes/accounting.py` в `backend/api/router.py` не импортируется и на
маршруты не влияет — как источник фактов о поверхности он исключён.

### 9.9 Изменения контракта `TARGET_SCHEMA`

1. §3: `require_entity_scope()` — «bound-набор только сужает membership-набор» (§9.3).
2. §3: `app.bind_session(p_entity_ids uuid[])` валидирует массив (уникальные uuid,
   размер ≤ 64, отсутствие `NULL`) и пишет в GUC только после проверки membership.
3. §2: override без `entity_access` → `404`, не `403` (анти-энумерация).
4. §5: представления обязаны быть `security_invoker = true`.

### 9.10 Остаточные риски (принять или отклонить отдельно)

- **AS-1 (принят с уточнением).** `SET` GUC + `bind_session` доступны runtime-роли:
  скомпрометированный процесс может выдать себя за другого пользователя. **GUC не
  считается границей доверия** (T-GUC, §9.1); доверенная граница — серверная
  аутентификация и проверка membership. GUC передаёт установленный auth-слоем контекст
  и может только сужать доступ. Митигация: аудит `bind_session` (кто какой `user_id`
  биндил), запрет бинда на чужой tenant в одной транзакции, `INSERT/UPDATE` в
  `entity_access` — только admin-plane.
- **AS-2 (принят).** Одна runtime-роль на все эндпоинты: ошибка в любом обработчике даёт
  его права бухгалтерии. Отдельная роль `*_accounting` — **следующий WO**; до него права
  остаются минимальными (§9.7), расширять их «чтобы роутеры не получали `permission
  denied`» запрещено.
- **AS-3.** Legacy-таблицы без `entity_id` остаются читаемыми кодом до пересборки
  overlay; поэтому §9.7 запрещает runtime прямые права на них, а не полагается на код.

---

## 10. D-5: владельцы и полномочия definer-функций (редакция 2)

### 10.0 Что изменено после `NOT APPROVED — PHASE 2`

| Замечание | Что сделано |
|---|---|
| B1 | `accounting` вынесен из фазы 2: `098` не создаёт ни одного accounting-объекта, `101` не выдаёт ни одного accounting-права; полный реестр объектов — §16 (решение D-7) |
| B6 | pre-auth `SECURITY DEFINER`-функции создаются **только в `099`**, вместе с `REVOKE ALL … FROM PUBLIC` в той же транзакции; `098` не создаёт ни одной функции, кроме замены тела функции 7 (`grep -c 'CREATE FUNCTION'` = 1). Окна «публично исполнимая definer-функция между миграциями» не существует: до `COMMIT` объект невидим другим сессиям (§15.1 блок 2, §15.2 блок 2, §15.5 п.2a) |
| B7 | ACL разделён по файлам (§15 правило 3): `098` и `100` — ни одного ACL-оператора; `098B` — ровно один `REVOKE ALL ON FUNCTION … FROM PUBLIC` на собственную trigger-функцию; `099` — только `REVOKE … FROM PUBLIC` на собственные pre-auth функции и `ALTER OWNER`, ни одного табличного `GRANT`; все runtime-права и default ACL — только `101` (§15.4) |
| B3 | полнота ledger доказана структурно: составной FK `(ledger_entry_id, tenant_id)` + уникальность пары в родителе + append-only; тело функции — второй барьер (§10.4) |
| B4 | runtime не получает `EXECUTE` на `app.fn_verify_ledger_balance()`; триггер срабатывает без этого права (§10.5, измерено) |
| B5 | preflight и rollback `098` не касаются общей схемы `accounting`; `DROP SCHEMA … CASCADE` исключён (§15.1) |
| Роли | 4 роли вместо 3: две definer-роли §10.3 + две pre-auth роли §10.7 с полной спецификацией |
| B8 | rollback восстанавливает **исходное** ограничение, а не «похожий FK»: §15.6.5.1 фиксирует baseline (имя, `conkey`, `confrelid`, `confkey`, `confupdtype`, `confdeltype`, `confmatchtype`, `condeferrable`, `condeferred`, `convalidated`), применение снимает `pg_get_constraintdef` в артефакт `098B_fk_baseline.<db>.txt`; нет артефакта, baseline не равен эталону или восстановленный FK отличается от артефакта — STOP с diff, подбор определения запрещён (§15.6.6 п.5b) |
| B9 | критерий блока 0 §15.6.3: счётчики 1–3 = 0 **и** статические RLS-проверки PASS; поведенческая проба — PASS или явно `DEFERRED to acceptance`, DEFERRED не блокирует `098B` и не считается завершённым acceptance (§15.6.6 п.1) |
| B10 | блок 3 §15.6.3 не использует `CREATE OR REPLACE FUNCTION`: нет функции — `CREATE`; совпадает с эталоном из семи каталожных признаков — `SKIP: identical`; отличается — STOP с diff `pg_get_functiondef`; эталон и правило сравнения — §15.6.3.1, негативный прогон — §15.6.6 п.5c |
| ФТ-1 (артефакт baseline) | baseline-артефакт содержит идентичность объекта, а не только текст: `system_identifier`, `database_oid`, `schema_oid`, `table_oid`, `parent_table_oid`, `constraint_oid_at_capture`, `body_sha256`; имя файла включает БД; артефакт другой БД/объекта — STOP, повреждённый/неполный — FAIL, оба до первых `DROP` (§15.6.5.1 п.2–4, §15.6.6 п.6a) |
| ФТ-2 (сравнение `prosrc`) | нормализация `\s+` отменена: тело сравнивается по токенной сигнатуре `fn_body_fingerprint/v1` — литералы verbatim (включая внутренние пробелы, `''`, `E''`), dollar-quoting с точным тегом, комментарии вне литералов отброшены, quoted-идентификаторы чувствительны к регистру, `pg_get_functiondef` не участвует в вердикте (§15.6.3.1а, §15.6.6 п.6c) |
| ФТ-3 (неизменяемость) | эталон тела и его манифест — версионированные файлы репозитория только для чтения; `sha256` файла и токенной сигнатуры — в манифесте, в SQL не дублируются; отсутствие/подмена файла, манифеста, CRLF или неизвестная версия формата — FAIL до первого DDL (§15.6.3.1б, §15.6.6 п.6b) |

Три утверждения предыдущей редакции оказались фактически неверными и исправлены в §10.4:
«definer без `BYPASSRLS` увидит 0 строк», «`PERFORM app.require_tenant_id()` гарантирует
отказ при пустом контексте», «INV-038 держится телом функции».

### 10.1 Перечень (измерено по canonical DDL)

| # | Функция | Строка DDL | Тип | Использование |
|---|---|---|---|---|
| 1 | `app.require_tenant_id()` | 76 | context reader | RLS-политики (десятки таблиц) |
| 2 | `app.require_user_id()` | 101 | context reader | RLS/аудит |
| 3 | `app.try_tenant_id()` | 126 | context reader | `tenants_self_select` |
| 4 | `app.try_user_id()` | 147 | context reader | политики, допускающие пустую сессию |
| 5 | `app.fn_touch_updated_at()` | 170 | trigger | `updated_at` на многих таблицах |
| 6 | `app.fn_prevent_ledger_mutation()` | 183 | trigger | `ledger_entries`, `posting_legs` |
| 7 | `app.fn_verify_ledger_balance()` | 196 | constraint trigger | баланс проводки (INV-038) |
| 8 | `audit.fn_prevent_audit_tampering()` | 222 | trigger | `audit.audit_records` |

`PUBLIC EXECUTE` на все восемь: `REVOKE ALL ... FROM PUBLIC` (строки 405-410) немедленно
перекрыт `GRANT EXECUTE ... TO public` (строки 412-417) — то есть фактически право есть
у PUBLIC. При apply `099` оба шага заменяются явным адресным `GRANT`. Заодно
`app.fn_audit_entity_changes()` (строка 239) лишена `EXECUTE` для PUBLIC и в перечень
восьми не входит.

### 10.2 Зависимости (проверено построчно)

| Функция | Чтение таблиц | Запись | Расширения/внешние объекты |
|---|---|---|---|
| 1-4 | нет (только `current_setting`) | нет | нет |
| 5 | нет | `NEW.updated_at := clock_timestamp()` | нет |
| 6 | нет | нет (только `RAISE`) | нет |
| 7 | **`app.posting_legs`** и (новое тело) **`app.ledger_entries`** | нет | нет |
| 8 | нет | нет (только `RAISE`) | нет |

Отсюда: табличные права нужны только функции 7, но она по D-5.1(a) — `SECURITY INVOKER`,
поэтому табличные права ей не выдаются вовсе: их даёт вызывающий (`SELECT` на ledger у
runtime уже есть по матрице WI-2). Двум pre-auth ролям §10.7 нужен `SELECT` на три
таблицы — это единственные табличные права definer-ролей во всей фазе 2.
`search_path` у всех восьми уже `pg_catalog, pg_temp` — сохраняется при
`ALTER FUNCTION ... OWNER TO`.

### 10.3 Роли фазы 2 (4 роли; accounting-роль вынесена в §16)

Общие атрибуты: `NOLOGIN`, `NOINHERIT`, `CONNECTION LIMIT 0`, `NOSUPERUSER`,
`NOCREATEROLE`, `NOCREATEDB`, `NOREPLICATION`, без членства и без членов.

| Роль | Функции | Табличные права | `EXECUTE` у runtime | Примечание |
|---|---|---|---|---|
| `<runtime>_session_context_definer` | 1-4 | **никаких** | да (вызываются из RLS-политик) | владелец не может читать данные |
| `<runtime>_trigger_guard_definer` | 5, 6, 8 | **никаких** | нет | триггер вызывает функцию независимо от прав вызывающего — измерено (A26d) |
| `<runtime>_tenant_status_definer` | `app.login_tenant_status(uuid)` (`098`) | `SELECT` только `public.tenants` | да | `BYPASSRLS`; доказательство необходимости — §10.7, A21a |
| `<runtime>_login_membership_definer` | `app.login_membership(uuid)` (`098`) | `SELECT` только `public.organization_members`, `app.organizations` | да | `BYPASSRLS`; доказательство — §10.7, A21b |

Функция 7 (`fn_verify_ledger_balance`) по D-5.1(a) — `SECURITY INVOKER`, отдельной
definer-роли **не получает** и **не получает `EXECUTE` у runtime** (§10.5); защита
строится телом (§10.4.1) и структурой таблиц (D-8).

`ALTER FUNCTION ... OWNER TO` — в `099`; `REVOKE ALL ... FROM PUBLIC` и адресные
`GRANT EXECUTE` — в `101`. Ни одна из четырёх ролей не получает `SUPERUSER`,
`CREATEROLE`, `CREATEDB`, `REPLICATION`, членств. `BYPASSRLS` есть только у двух
pre-auth ролей и только с доказательством (§10.7); у `session_context` и `trigger_guard`
его нет и быть не может.

### 10.4 D-5.1(a) `SECURITY INVOKER` + D-8: почему INVOKER недостаточно

**Исправление предыдущей редакции.** Утверждение «definer-роль без `BYPASSRLS` увидит
0 строк, и проверка пройдёт молча» **неверно** для политик этого проекта: политики
`tenant_isolation_allow`/`tenant_isolation_hard` на `app.ledger_entries` и
`app.posting_legs` опираются на GUC `app.current_tenant_id`, а GUC виден любой роли
сессии. Измерено на черновой БД (`canonical` + одна definer-роль без `BYPASSRLS`):
definer видит те же строки и ловит дисбаланс. Молчаливого успеха по этой причине нет.

`SECURITY INVOKER` всё равно необходим, но по другим причинам:

1. definer-роль с `BYPASSRLS` вернула бы кросс-тенантный агрегат — сумма двух тенантов
   могла бы «сбалансироваться» взаимно;
2. definer-роль — привилегированная точка, которую нельзя проверить правами вызывающего;
3. контракт проверки должен совпадать с видимостью вызывающего, иначе аудит ACL и аудит
   инварианта расходятся.

**Настоящая дыра — структурная (D-8).** Измерено на черновой БД:

- связь `app.posting_legs → app.ledger_entries` сегодня только по `ledger_entry_id`
  (`posting_legs_ledger_entry_id_fkey`); `tenant_id` каждой таблицы — независимый FK на
  `public.tenants`. Взаимной согласованности нет;
- под контекстом тенанта A `INSERT` двух «сбалансированных» ног (DEBIT 100 / CREDIT 100)
  с `tenant_id = A` и `ledger_entry_id` **чужой** записи тенанта B **прошёл** (INVOKER-тело
  увидело только свои две строки: `100 = 100`);
- в результате запись тенанта B получила ноги тенанта A, её собственный баланс нарушен, а
  проверка не сработала. Измерение сделано **до** правки тела (§10.4.1): с новым телом
  тот же `INSERT` даёт `23514` по пункту 2 — запись невидима. Ни RLS (`WITH CHECK`
  проверяет `tenant_id` самой ноги), ни старое тело функции этого не ловили.

**D-8 — принятое решение (APPROVED, §8.2):** структурный инвариант «каждая нога
принадлежит ровно одной записи и одному тенанту, и это один и тот же тенант».
Шаги 1–2 — **этап 2-L (`098B`), отдельное согласование**; до него инвариант держится
шагами 3–4 (fail-closed тело), а не структурой.

| Шаг | DDL | Владелец | Что доказывает |
|---|---|---|---|
| 1 | `UNIQUE (ledger_entry_id, tenant_id)` на `app.ledger_entries` | `098B` (2-L) | пара — адресуемый ключ родителя |
| 2 | `FOREIGN KEY (ledger_entry_id, tenant_id) REFERENCES app.ledger_entries (ledger_entry_id, tenant_id) ON DELETE RESTRICT` на `app.posting_legs`, прежний одностолбцовый FK удалён | `098B` (2-L) | нога чужого тенанта к чужой записи невозможна: `23503` (измерено) |
| 2a | четыре preflight-проверки §15.6.2 **до** DDL шагов 1–2 | `098B` (2-L) | данные допускают ключ: уникальность пары, 0 orphan-ног, 0 cross-tenant ссылок, поведение под runtime `NOBYPASSRLS` |
| 3 | append-only триггер 6 (уже есть) | canonical | `tenant_id` ноги и записи неизменяемы после вставки — соответствие не может «уехать» |
| 4 | тело функции (§10.4.1) | `098` | второй барьер: запись обязана быть видима, чужих ног быть не может |

После 2-L из шагов 1–3 следует: все ноги записи имеют `tenant_id`, равный `tenant_id`
записи; сессия может вставить ногу только со своим `tenant_id` (`WITH CHECK`); значит
набор ног, видимый вызывающему, **полон**, а не частичен. Это и есть «почему RLS не
скроет часть строк»: скрывать нечего — строки с другим `tenant_id` у этой записи
отсутствуют структурно, а не по фильтру. **До 2-L** тот же вывод обеспечивает тело
§10.4.1 (пункты 2–3), но структурной гарантии ещё нет.

#### 10.4.1 Обязательные требования к телу (владелец: `098`)

`SECURITY INVOKER` сам по себе **недостаточен** (измерено: §10.4). Тело обязано
различать четыре состояния; порядок операторов фиксирован:

1. **Контекст — явная проверка.** `v_tenant := app.require_tenant_id();` и
   `IF v_tenant IS NULL THEN RAISE ... ERRCODE '42501'`. Важно: canonical-функция
   `app.require_tenant_id()` (`canonical_schema_bootstrap.sql:76-100`) при пустом GUC
   **возвращает `NULL`, а не ошибку**; `PERFORM app.require_tenant_id();` ничего не
   гарантирует и в предыдущей редакции было ошибкой спецификации.
2. **Видимость записи.** `SELECT count(*) FROM app.ledger_entries WHERE ledger_entry_id =
   NEW.ledger_entry_id` → должно быть ровно `1`; иначе `RAISE` `23514`
   (`ledger entry … incomplete or not visible`). Это ловит и «запись не существует», и
   «запись чужого тенанта».
3. **Отсутствие чужих ног (tripwire).**
   `count(*) FILTER (WHERE tenant_id <> NEW.tenant_id)` по ногам записи → `0`; иначе
   `23514`. При наличии составного FK это значение всегда `0`; проверка существует как
   fail-closed страховка на случай, если FK когда-либо снимут (A26d).
4. **Баланс.** Только после 1-3: `v_debit <> v_credit` → `RAISE` `23514`, сообщение
   INV-038 сохраняется.

Пустой или частично видимый набор перестаёт быть доказательством баланса: он даёт
`23514`/`42501`, а не `0 = 0`. Те же требования применяются к `fn_prevent_ledger_mutation`,
если он когда-либо получит доступ к таблицам (сейчас — нет, §10.2).

#### 10.4.2 Измеренные результаты (черновая БД, `canonical` + одна runtime-роль без `BYPASSRLS`)

| Состояние | Сбалансированная проводка | Несбалансированная | Ноги к чужой записи |
|---|---|---|---|
| сегодня: `SECURITY DEFINER` (владелец — bootstrap) | принято | `23514` | ноги приняты, проверка молчит |
| `SECURITY INVOKER`, **без** составного FK | принято | `23514` | **принято молча** — порча данных |
| `SECURITY INVOKER` + составной FK + тело §10.4.1 | принято | `23514` | `23503` (FK) / `23514` (tripwire) |

Отдельно измерено: `app.require_tenant_id()` при пустом GUC возвращает `NULL`; тело без
явной проверки п. 1 даёт `23514` только благодаря п. 2 — то есть спецификация обязана
требовать оба пункта, а не полагаться на один.

#### 10.4.3 F-9 (REJECT): отложенная проверка полноты проводки (владелец: `098B`, этап 2-L)

**Контракт.** Проводка не может считаться валидной и зафиксированной без ног.
В состоянии фиксации транзакции (COMMIT) для каждой новой/затронутой
`app.ledger_entries` строки обязаны выполняться одновременно:

1. `count(*) >= 2` по ногам этой записи;
2. есть хотя бы одна дебетовая и хотя бы одна кредитовая нога;
3. `sum(debit) = sum(credit)`;
4. `sum(debit) > 0` — `0 = 0` доказательством не является и отвергается;
5. набор строк, по которому считается баланс, **полон**: запись видима вызывающему
   ровно один раз, ног с чужим `tenant_id` нет. Частичный набор (видимый через RLS)
   не может дать успех.

Создание родительской записи и добавление ног **в одной транзакции разрешено**:
проверка отложена до COMMIT, поэтому порядок вставки внутри транзакции не важен.

**Механика.** `CONSTRAINT TRIGGER … DEFERRABLE INITIALLY DEFERRED FOR EACH ROW`:

| Триггер | Таблица | Событие | Функция |
|---|---|---|---|
| `trg_verify_ledger_complete_on_entry` | `app.ledger_entries` | `AFTER INSERT` | `app.fn_verify_ledger_complete()` |
| `trg_verify_ledger_complete_on_leg` | `app.posting_legs` | `AFTER INSERT OR UPDATE` | `app.fn_verify_ledger_complete()` |

Оба — `SECURITY INVOKER`, без `EXECUTE` для runtime (срабатывают от вызывающего).
Это **аддитивная** схема: существующий `trg_verify_ledger_balance_deferred`
(`canonical_schema_bootstrap.sql:2338-2345`) не заменяется и остаётся в force как
барьер D-5.1. Новый триггер на ногах нужен потому, что entry-триггер не срабатывает,
когда ноги добавляют к уже существующей проводке; триггер на родителе нужен потому,
что при нуле ног триггер на ногах не срабатывает вообще. Дублирование проверок
допустимо: оба пути вызывают одну функцию и один набор условий, поэтому расходиться
им негде. Тело — расширение §10.4.1 (порядок операторов сохраняется):

```
1  v_tenant := app.require_tenant_id();
   IF v_tenant IS NULL THEN RAISE EXCEPTION ... ERRCODE '42501'; END IF;
2  SELECT count(*) INTO v_visible FROM app.ledger_entries
     WHERE ledger_entry_id = NEW.ledger_entry_id;      -- ровно 1, иначе 23514
3  SELECT count(*) FILTER (WHERE tenant_id <> NEW.tenant_id),
          count(*), count(*) FILTER (WHERE direction = 'DEBIT'),
          count(*) FILTER (WHERE direction = 'CREDIT'),
          coalesce(sum(amount) FILTER (WHERE direction = 'DEBIT'), 0),
          coalesce(sum(amount) FILTER (WHERE direction = 'CREDIT'), 0)
     INTO v_foreign, v_legs, v_debit_n, v_credit_n, v_debit, v_credit
     FROM app.posting_legs WHERE ledger_entry_id = NEW.ledger_entry_id;
4  IF v_visible <> 1        THEN RAISE 23514 'ledger entry incomplete or not visible'
5  IF v_foreign > 0         THEN RAISE 23514 'foreign legs'
6  IF v_legs < 2            THEN RAISE 23514 'ledger entry has no complete leg set'
7  IF v_debit_n = 0 OR v_credit_n = 0 THEN RAISE 23514 'missing debit/credit side'
8  IF v_debit <> v_credit OR v_debit = 0 THEN RAISE 23514 'INV-038 unbalanced'
```

Для entry-триггера `NEW.tenant_id` — тенант записи; для leg-триггера — тенант ноги.
Оба пути проверяют один и тот же набор ног по `ledger_entry_id`, поэтому результат
не зависит от того, какое событие сработало. `v_visible = 1` и `v_foreign = 0`
гарантируют полноту набора; при составном FK (D-8) `v_foreign` всегда `0`, проверка
остаётся вторым барьером.

**Неизменяемость после фиксации (дополнение F-9).** Новые триггеры полноты не
перехватывают `UPDATE ledger_entries` и `DELETE` на обеих таблицах. Это допустимо
только потому, что обе таблицы уже защищены `BEFORE UPDATE OR DELETE`-триггерами
`trg_ledger_entries_immutable` и `trg_posting_legs_immutable`
(`canonical_schema_bootstrap.sql:2327–2335`), которые падают `42501` до любых
деферред-проверок, а ACL runtime не содержит `UPDATE`/`DELETE` на ledger. `098B`
поэтому **не добавляет** `DELETE`-триггер, но приёмка обязана доказать отказ:
A26j (UPDATE проводки), A26k (DELETE ноги), A26l (DELETE проводки), A26m (легальный
append-only путь), A26n (перенос ноги в другую проводку). Если immutable-триггер
когда-либо снят, перенос ноги обязан отвергаться деферред-проверкой **обеих**
затронутых проводок — вторая часть A26n.

**Отношение к существующим данным.** Constraint-триггеры не проверяют уже лежащие
строки, поэтому **22 записи без ног** в основной БД не блокируют установку и не
исправляются: миграция не удаляет их, не создаёт им ноги и не превращает в корректные
проводки (F-9, §8.2). Их количество фиксируется в preflight и в acceptance
(`098B`) как диагностика исходного состояния: до = после, любое изменение — FAIL.
Append-only триггеры не дают изменить эти записи, поэтому их «починка» невозможна и
непреднамеренно.

**Тесты (этап 2-L, §14.1 A26e–A26n).** Проверка выполняется на COMMIT, не на INSERT:
транзакция, вставившая одну ногу, должна упасть при `COMMIT` с `23514`; пара
«entry + 2 ноги» в одной транзакции — успех; entry без ног в отдельной транзакции —
`23514`; entry с одной ногой — `23514`; две дебетовые без кредитовой — `23514`;
`DEBIT 0 / CREDIT 0` — `23514`; чужая нога — `23514` (без 2-L) / `23503` (с 2-L);
entry без ног, к которому ноги добавлены до `COMMIT`, — commit успешен (A26i), то есть
отложенность проверки доказана в обе стороны.

### 10.5 Полномочия `EXECUTE` (B4)

| Функция | `EXECUTE` у runtime | `PUBLIC` | Обоснование |
|---|---|---|---|
| 1-4 context readers | **да** | отозван | вызываются внутри RLS-политик (исполняются с правами вызывающего) |
| 5, 6, 8 trigger guards | **нет** | отозван | триггерное срабатывание не проверяет `EXECUTE` (проверка — при `CREATE TRIGGER`) |
| 7 `fn_verify_ledger_balance` | **нет** | отозван | то же; измерено: `has_function_privilege = false`, и при этом `23514` всё равно поднят (A26d) |
| `app.bind_session(uuid,uuid,text,text)` и `(uuid,uuid,text)` | да | отозван | обе перегрузки вызывает серверный код |

Предыдущая редакция выдавала runtime `EXECUTE` на функцию 7 «на всякий случай» — это
лишнее право и убрано. Проверка, что триггер продолжает работать без права, входит в A26d.

### 10.6 Требования к `099` и `101`

1. `099` создаёт 4 роли, выставляет владельцев функций и **не содержит ни одного
   `GRANT`/`REVOKE`**; повторный запуск — `changed: false`.
2. Все права (runtime, definer-роли, default ACL) — только `101`. Тест: `grep -n
   'GRANT\|REVOKE'` по `098`, `099`, `100` = пусто.
3. После `101`: `pg_proc.proowner` = целевые роли; `prosecdef = false` только у функции 7,
   `true` у остальных семи и у двух pre-auth функций; `proacl` нигде не содержит `PUBLIC`
   (`aclexplode`); `has_function_privilege` совпадает с §10.5.
4. `pg_roles`: ни у одной из четырёх ролей нет `rolsuper`, `rolcreaterole`, `rolcreatedb`,
   `rolreplication`, `rolcanlogin`; `rolbypassrls` — только у двух pre-auth ролей;
   `pg_auth_members` — ноль и в роли, и из роли.
5. Негативные тесты: `SET ROLE` в definer-роль запрещён runtime; прямой `SELECT
   app.fn_verify_ledger_balance()` — ошибка (функция возвращает `trigger`); `SELECT
   app.login_tenant_status(...)` без `EXECUTE` — `permission denied`.
6. Список ролей, владельцев и прав печатается до и после; diff — в evidence.

### 10.7 Две pre-auth definer-роли (полная спецификация)

Обе функции читают данные **до** привязки тенанта, поэтому обычная tenant-политика их
не пропускает. Это единственные `BYPASSRLS`-роли в проекте; каждая получает только
`SELECT` на явно перечисленные таблицы и ничего больше.

| Свойство | `<runtime>_tenant_status_definer` | `<runtime>_login_membership_definer` |
|---|---|---|
| Функция-владелец | `app.login_tenant_status(uuid)` (`098`) | `app.login_membership(uuid)` (`098`) |
| Атрибуты | `NOLOGIN NOINHERIT CONNECTION LIMIT 0 NOSUPERUSER NOCREATEROLE NOCREATEDB NOREPLICATION BYPASSRLS` | те же, но **`NOBYPASSRLS`** |
| Табличные права | `SELECT` только `public.tenants` | `SELECT` только `public.organization_members`, `app.organizations` |
| Доступ к строкам | `BYPASSRLS` (единственная роль с этим атрибутом) | **адресные permissive-политики** `TO <role> USING (true)` на двух таблицах (`100`, §15.3 блок 1a) — без `BYPASSRLS` и без расширения на другие таблицы |
| `EXECUTE` у runtime | да | да |
| `PUBLIC EXECUTE` | отозван | отозван |
| Членства | нет; в роль никто не входит | нет |
| Схемные права | `USAGE` на `public` (или `app`, если функция в `app`) | `USAGE` на `public`, `app` |
| Возвращает | `status` тенанта (существование, активность) — не более | членство вызывающего: `tenant_id`, `organization_id`, `role_code` |
| Не возвращает | реквизиты, настройки, счётчики | всех членов, чужие организации, права |

**Доказательство необходимости доступа к строкам (A21a — `BYPASSRLS`, A21b — политики).**
Две роли решают одну задачу (читать до привязки тенанта) разными средствами, и каждое
средство доказывается отдельно на изолированной БД.

`tenant_status_definer` (BYPASSRLS), A21a:

1. копия роли без `BYPASSRLS` → `login_tenant_status` возвращает **0 строк**
   (`app.try_tenant_id()` → `NULL` в `tenants_self_select` у `public.tenants`);
2. роль с `BYPASSRLS` → ровно 1 строка ожидаемого тенанта;
3. `SET ROLE` в роль под runtime → `permission denied`;
4. `has_function_privilege` → `EXECUTE` только у runtime;
5. прямой `SELECT` из `public.tenants` под runtime без контекста → 0 строк.

`membership_definer` (**NOBYPASSRLS**), A21b:

1. **обязательно** `pg_roles.rolbypassrls = false`;
2. без адресных политик (`100` не применён) функция возвращает **0 строк** — это
   доказательство, что политика нужна, а не декоративна;
3. после `100` политики `login_membership_read` (`public.organization_members`) и
   `login_membership_orgs` (`app.organizations`) дают ровно 1 строку членства
   вызывающего; под другой ролью те же политики не действуют:
   `pg_policies.polroles` содержит только `membership_definer`;
4. политики **permissive, `FOR SELECT`, `USING (true)`, `WITH CHECK` нет** (запись
   невозможна: табличных `INSERT/UPDATE/DELETE` у роли нет);
5. прямой `SELECT` под runtime без контекста → 0 строк для обеих таблиц (definer не
   расширяет доступ вызывающего);
6. `SET ROLE` в роль под runtime → `permission denied`; `EXECUTE` — только runtime;
7. снятие `SELECT` или политики → функция возвращает 0 строк, что ловится тестом
   (белый список объектов: две таблицы, ни одной больше).

Если шаг 2 даёт не 0 строк (контекст каким-то образом доступен), политика не нужна —
роль остаётся `NOBYPASSRLS` без политик, и это фиксируется в evidence.

### 10.8 D-6: технический долг (не исправляется в P0B)

`outbox.fn_retire_partition`, `fn_retire_old_partitions`, `fn_ensure_partitions`
противоречат canonical DDL (известный strict-xfail тест). В P0B: `EXECUTE` у runtime
отозван, обслуживание — административный исполнитель (deploy-роль/воркер). Исправление
тел — отдельный WO; до него функции остаются нерабочими, и это фиксируется, а не
маскируется.

---

## 11. D-4: каталог transitional-прав (редакция 2)

### 11.1 Правила каталога

1. Право выдаётся только при наличии ссылки на код, который его использует, и
   обоснования. «CRUD по факту» запрещён.
2. Право выдаётся только на **существующий** объект. Нет объекта в целевой цепочке —
   `NONE`; отсутствие объекта не является ошибкой миграции и не заменяется `CREATE`
   в `101`.
3. Неиспользуемый объект — `NONE` (нет `USAGE` или нет табличных прав; `USAGE` схемы
   без прав на таблицы не даёт доступа к данным, но снимается, если схема не нужна).
4. `TRUNCATE`, `REFERENCES`, `TRIGGER` — отозваны всегда.
5. Любое право, которого нет в таблице §11.2, считается запрещённым (fail-closed).
6. **ACL — только там, где он обоснован (B2/B7):** `098` и `100` не содержат
   ACL-операторов; `098B` — один `REVOKE ALL ON FUNCTION … FROM PUBLIC`; `099` — только
   `REVOKE ALL ON FUNCTION … FROM PUBLIC` для двух собственных pre-auth функций, ни одного
   табличного `GRANT`; все runtime-права, адресные `EXECUTE` и default ACL — только `101`.
7. Каталог проверяется тестом A19 до apply и после.

### 11.2 Каталог объектов

| Схема | Объект | Статус в Target Schema | Фактические операции кода (evidence) | Transitional-права runtime | Обоснование / запрет |
|---|---|---|---|---|---|
| `compliance` | `organization_profiles` | retire (реквизиты → `accounting_entity`) | `SELECT` (5), `JOIN` (5), `INSERT` (2): `backend/accounting/services/onboarding.py`, `backend/platform/**` | `SELECT, INSERT` | реквизиты организации читаются и создаются при онбординге; `UPDATE/DELETE` в коде отсутствуют → запрещены |
| `compliance` | `company_organization_mapping` | retire (маппинг → `accounting_entity`) | `SELECT` (3), `JOIN` (5), `INSERT` (3), `UPDATE` (11): `backend/api/tenant_accounting.py`, accounting-сервисы | `SELECT, INSERT, UPDATE` | маппинг company↔organization переключается (`is_primary`/статус); `DELETE` в коде отсутствует → запрещён |
| `knowledge` | `graph_nodes`, `graph_edges` | retire (→ `app.graph_nodes/edges`) | `SELECT` (много), `INSERT`/`UPDATE` upsert: `backend/ai/graph/__init__.py:74`, `backend/services/graph_lifecycle_service.py:45`, `backend/api/routes/knowledge*.py` | `SELECT, INSERT, UPDATE` **только если** `relrowsecurity` и `relforcerowsecurity` = true (проверяется в `101`, включается в `100`) | **F-3**: код утверждает tenant RLS (`backend/api/routes/knowledge_query.py:77`, `backend/services/graph_lifecycle_service.py:37`), в canonical DDL RLS на этих таблицах **нет**; право без RLS `101` не выдаёт и падает с `ACL without RLS` |
| `automation` | `automation_schedules` | retire (→ `app.automation_schedules`) | `SELECT`, `INSERT`, `UPDATE` (11 файлов, `backend/infrastructure/automation/repositories/schedule_repository.py`) | **`SELECT`** | F-2: таблица system-wide без `tenant_id`; запись из tenant-скоупа = cross-tenant DoS. Запись — админ-исполнитель (deploy/worker). `UPDATE` runtime запрещён |
| `automation` | `automation_tasks`, `automation_reminders`, `automation_escalations`, `automation_job_executions`, `automation_dead_letters` | отсутствуют в canonical-цепочке (legacy alembic 049/050) | активно используются (48/30/28/70/46 обращений) | `NONE` | на чистой целевой БД объектов нет → фича недоступна; создание — отдельный WO, не `098` |
| `outbox_archive` | объектов нет (`095` создаёт только схему) | retirement-архив, пишет администратор | — | `NONE` (и `REVOKE USAGE`) | runtime не обслуживает партиции (D-6) → доступа к схеме не нужно |
| `analytics` | объектов нет | retired (Target Schema) | код не использует | `USAGE, SELECT` (transitional строка D-1) | default ACL только `SELECT`; drift-тест A20 ловит любое иное право на будущих объектах |
| `accounting` | **все объекты** (38 отношений в основной БД, 9 с DDL в репозитории, 36/37 в Target Schema — §16) | target, но **вне фазы 2** (D-7) | код обращается, но модель Entity не реализована | **`NONE`** | B1: объект, который не создаётся в `098`, не получает прав в `101`. Права accounting выдаются только WO_ACCOUNTING_TARGET_DDL.md после реестра §16, `CREATE → constraints → indexes → RLS → grants → tests` |

### 11.3 Итоговая матрица целевых и transitional-схем (ACL — только `101`)

| Схема | Статус | USAGE у runtime | Табличные права runtime | Default ACL (новые объекты) | Особое |
|---|---|---|---|---|---|
| `public` | target | да | по матрице WI-2; `tenants` — только `SELECT`; `knowledge_revisions` — `SELECT, INSERT` | по матрице WI-2 | tenant root — admin-only (P0B) |
| `app` | target | да | по матрице WI-2; ledger — `SELECT, INSERT` | по матрице WI-2 | неизменяемость ledger — триггер 6 + `REVOKE` |
| `accounting` | target, **не создаётся в фазе 2** | **нет** | **`NONE`** | **не задаётся в фазе 2** (D-7); целевой `REVOKE ALL` до первого `CREATE` — в WO | §8.2 D-7, §16; ни одного права и ни одного `CREATE` до отдельного WO |
| `outbox` | target | да | 7 tenant-scoped + служебные (`SELECT, INSERT, UPDATE, DELETE`), `TRUNCATE` отозван | по матрице WI-2 | maintenance-функции — только админ-исполнитель (D-6) |
| `audit` | target | да | `SELECT, INSERT` (append-only) | `SELECT, INSERT`, `UPDATE/DELETE` отозваны (уже в `P0_RUNTIME_IDENTITY.sql:25`) | trigger 8 — definer-роль без табличных прав |
| `analytics` | retired / transitional | да | `SELECT` | **только `SELECT`** | drift-тест A20 |
| `compliance` | transitional | да | §11.2: 2 таблицы | **нет прав** (default ACL = `REVOKE ALL`) | retire в Target Schema |
| `knowledge` | transitional | да | `graph_nodes`, `graph_edges`: `SELECT, INSERT, UPDATE` — только при включённой `FORCE RLS` из `100` | **нет прав** | F-3; `DELETE` запрещён |
| `automation` | transitional | да | `automation_schedules`: `SELECT` | **нет прав** | F-2; legacy-таблиц нет в целевой цепочке |
| `outbox_archive` | transitional | **нет** | `NONE` | **нет прав** | пишет только админ-исполнитель |

Противоречие «пять схем в `TARGET_SCHEMA` §1» и «шесть в матрице WI-2» снимается так:
целевая архитектура — пять (`public, app, accounting, outbox, audit`); `analytics`,
`compliance`, `knowledge`, `automation`, `outbox_archive` существуют только как
transitional-строки релиза и удаляются по мере переноса кода. Строка в матрице **не**
делает retired-схему целевой. `accounting` — целевая схема, но в фазе 2 она не создаётся
и не получает прав; строка присутствует, чтобы право «на всякий случай» не появилось.

### 11.4 Что запрещено каталогом

- Любой `CREATE` объекта `accounting.*` и любое право runtime на `accounting.*`
  в `098`–`101` (D-7, §8.2; до WO «Accounting Target DDL», §16).
- Любой `ALTER DEFAULT PRIVILEGES IN SCHEMA accounting` в фазе 2 — схема в целевой
  цепочке отсутствует, а на legacy-схеме это изменение accounting вне D-7.
- `INSERT/UPDATE/DELETE` в `analytics` (и любые будущие объекты — только `SELECT`).
- `UPDATE` в `automation.automation_schedules` под runtime.
- `DELETE` в `knowledge.graph_*` и `compliance.*`; любое право на legacy `automation.*`
  (объектов нет в целевой цепочке) и на `outbox_archive.*`.
- `USAGE` в `outbox_archive` у runtime.
- `GRANT`/`REVOKE` вне `101` (включая `ALTER DEFAULT PRIVILEGES`).

---

## 12. Acceptance: дополнительные тесты (фаза 3)

| ID | Проверка | Критерий PASS |
|---|---|---|
| A13 | Cross-entity чтение: пользователь entity A, запрос entity B (HTTP и SQL) | `404` / 0 строк |
| A14 | Подмена `entity_id` в path/body и расхождение path≠body | T-1…T-3 из §9.6 |
| A15 | JOIN/агрегат/представление через границу entity | только строки скоупа; `v_entity_balance` совпадает с ручным `SUM` по своим entity |
| A16 | 0 entity → `403`; >1 без выбора → `409`; ничего не создано | коды и `count` до/после |
| A17 | Несбалансированная проводка при `FORCE RLS` (после D-5.1-a) | `RAISE`; тест различает четыре состояния — контракт §14.1 (A24–A26) |
| A18 | ACL `accounting` выведен из каталога; в фазе 2 прав на `accounting.*` нет | `MISSING = 0`, `EXTRA = 0`; **ноль** строк `accounting` в каталоге; проверка переносится в WO_ACCOUNTING_TARGET_DDL.md (§16) |
| A19 | Каталог §11.2 против фактического ACL | каждое право имеет обоснование; неучтённое право = FAIL |
| A20 | Default ACL: создать таблицу в каждой схеме от bootstrap-владельца | `analytics` — `SELECT`; **`accounting` — ни одного права**; transitional — ничего; `TRUNCATE/REFERENCES/TRIGGER` — нигде |
| A21 | 4 definer-роли §10.3 и две pre-auth роли §10.7 | атрибуты, отсутствие членств, отсутствие `PUBLIC` в `proacl`, `EXECUTE` только адресно; `BYPASSRLS` только у двух pre-auth ролей и доказан (A21a/A21b) |
| A22 | `EXECUTE` на partition-функциях у runtime | `permission denied`; административный исполнитель — успех |
| A23 | Неаутентифицированный запрос к каждому из 6 accounting-роутеров (`GET /control/state`, `POST /control/actions/execute`, …) | `401`/`403`; `actor_role`/`approved_by` из тела игнорируются; сегодня `/control/*` возвращает данные → **RED**, релиз блокируется (F-4) |

A13–A16 и A19 выполняются под runtime-ролью (`*_rls`), не под суперпользователем:
иначе RLS не проверяется вовсе (известный дефект окружения — `[hidden: stored credential]-runtime-identity-superuser`).

---

## 13. Запреты (обновлено вердиктами Owner)

Фаза 1 закрыта по D-1…D-6; запреты ниже действуют до утверждения фазы 2.

- Применять что-либо к основной БД — запрещено. В текущем кластере БД oid 68042
  отсутствует, поэтому «pre-image» недоказуем; при её появлении — сначала backup.
- Менять данные, удалять или пересоздавать объекты основной БД — запрещено.
- Писать `098`, `098B`, `099`–`101` до утверждения фазы 2 — запрещено.
- Применять `099`–`101` на состоянии без `098B` (составной FK + оба constraint-триггера) —
  запрещено: порядок только `098 → 098B → 099 → 100 → 101` (§8.3, §15.2 блок 0).
- Переносить владельцев 8 функций (`099`) — разрешено по D-5.1(a), но **только вместе**
  с новым телом функции 7 из `098`; отдельно `099` не применяется.
- Выдавать `SUPERUSER` любой роли — запрещено; `BYPASSRLS` не выдаётся никому (D-5.1-a).
- Выдавать переходное право, которого нет в каталоге §11.2, — запрещено.
- Выдавать право на `knowledge.graph_*` до включённой и проверенной RLS в `100` — запрещено (F-3).
- Давать runtime прямое право на таблицу без `entity_id` / на `automation_schedules`
  запись / что-либо кроме `SELECT` в `analytics` — запрещено.
- Коммитить и отправлять изменения — запрещено (до отдельного указания).
- Объявлять P0B VERIFIED до полного acceptance фазы 3 (A1…A23) — запрещено.
- Создавать `accounting` в целевой архитектуре только потому, что она есть в legacy SQL — запрещено.
- Создавать любые объекты `accounting.*` и выдавать на них права в `098`–`101` — запрещено
  (D-7, §8.2); full Accounting Target DDL — только отдельный WO.
- Удалять или перестраивать 38 legacy-отношений `accounting` в рамках P0B — запрещено (D-7).
- Расширять runtime-права на `accounting.*` в рамках P0B — запрещено (D-7, AS-2).
- Вводить составной FK `(ledger_entry_id, tenant_id)` и constraint-триггеры F-9 вне
  этапа 2-L (`098B`) или без отдельного согласования Owner — запрещено (D-8, F-9).
- Добавлять `entity_id` в ledger, менять семантику ledger или перестраивать
  `ledger_entries`/`posting_legs` под видом D-8 — запрещено (D-8 — узкое дополнение).
- Считать проводку валидной без ног, принимать `0 = 0` за баланс или объявлять проверку
  успешной по частичному (RLS-видимому) набору строк — запрещено (F-9).
- Исправлять, удалять или «доводить до корректных» 22 записи без ног в основной БД
  миграцией — запрещено (F-9, §8.2).
- Полагаться на frontend/ORM-фильтры как единственный слой изоляции entity — запрещено (§9).
- Расширять права runtime на `accounting.*`, пока `/control/*` не закрыт аутентификацией
  и серверной ролью (F-4, A23), — запрещено.
- Считать `actor_id`/`actor_role`/`approved_by`/`role` из тела запроса доказательством
  личности или полномочий — запрещено (F-4).
- Маскировать system-wide природу `automation_schedules` искусственным tenant-скоупом — запрещено (F-2).

---

## 14. Тестовые контракты обязательных находок

Все тесты выполняются под runtime-ролью `<runtime>_rls` (не суперпользователем), на
изолированной БД, поднятой по цепочке §5. Ожидаемые результаты — по SQLSTATE, а не по
тексту сообщения; текст проверяется отдельной ассерцией на ключевое слово.

### 14.1 F-1 / INV-038 — различимые состояния (A24–A26n; 2-L — A26b/A26c/A26e–A26n)

Файл: `tests/integration/app/test_ledger_balance_inv038.py`. Общая подготовка: два
тенанта A и B, по одному пользователю; `FORCE RLS` на `app.ledger_entries`/`app.posting_legs`
уже включён canonical DDL (измерено: `relrowsecurity = true`, `relforcerowsecurity = true`,
по 2 политики на таблицу); соединение — runtime DSN `<runtime>_rls`, не суперпользователь.
Ожидаемые результаты — по SQLSTATE.

| ID | Given | When | Then (обязательно) |
|---|---|---|---|
| A24 | tenant A bound | вставка entry + две ноги `DEBIT 100 / CREDIT 100` одной транзакцией | commit успешен; 1 entry, 2 legs |
| A25 | то же | `DEBIT 100 / CREDIT 90` | commit отклонён: `23514`, сообщение содержит `unbalanced`; после отката 0 строк |
| A26a | контекст A, затем `SET LOCAL app.current_tenant_id = ''` перед `COMMIT` | сбалансированная проводка | `42501` от тела функции (`tenant context`); 0 строк. Отдельно: вставка строки с `tenant_id = A` **без** контекста отклоняется `42501` ещё политикой `WITH CHECK` — обе проверки обязательны |
| A26b | контекст A, `ledger_entry_id` записи тенанта B | две «сбалансированные» ноги тенанта A к чужой записи | **фаза 2 (`098`)**: `23514` от тела (§10.4.1 п. 2 — запись не видима); 0 строк; запись B не изменилась. **этап 2-L (`098B`)**: `23503` от составного FK; тело остаётся вторым барьером. Тест параметризован по наличию `fk_posting_legs_entry_tenant` и требует соответствующий SQLSTATE, а не «какой-нибудь отказ» |
| A26c | копия БД **с `098B`**, где составной FK снят | тот же сценарий | должен пройти → тест PASS только если затем `count` чужих ног у записи B > 0; это доказывает, что FK — несущая конструкция, а не декорация. Только для 2-L: без `098B` тест не запускается (SKIP с причиной, не PASS) |
| A26d | runtime без `EXECUTE` на функции 7 | несбалансированная проводка | `has_function_privilege = false` **и** `23514` всё равно поднят: триггеру `EXECUTE` не нужен (B4) |
| A26e | контекст A | entry **без ног** отдельной транзакцией → `COMMIT` | `23514`, сообщение `no complete leg set`; 0 строк; проверка именно на COMMIT, не на `INSERT` |
| A26f | контекст A | entry + **одна** нога `DEBIT 100` одной транзакцией | `23514` на `COMMIT`; 0 строк |
| A26g | контекст A | entry + `DEBIT 100` + `CREDIT 100` + `DEBIT 0.00` | `23514`: `amount > 0` CHECK отвергает нулевую ногу; отдельно `DEBIT 0 / CREDIT 0` невозможно вставить, поэтому сценарий `0 = 0` проверяется на entry без ног (A26e), а не подменой сумм |
| A26h | контекст A | entry + две **дебетовые** ноги `DEBIT 100 / DEBIT 100` | `23514` на `COMMIT`; 0 строк. Сообщение может прийти от INV-038-триггера (200 ≠ 0) или от нового (`missing debit/credit side`) — SQLSTATE один, тест принимает оба, но требует, чтобы причина была про дисбаланс/сторону, а не про синтаксис |
| A26i | контекст A | entry **без ног**, затем в той же транзакции добавляются `DEBIT 100` и `CREDIT 100`, затем `COMMIT` | commit **успешен**: 1 entry, 2 legs. Доказывает, что проверка отложена до COMMIT и порядок вставки внутри транзакции не важен; контрольная пара — тот же сценарий без второй ноги даёт `23514` (это A26f) |
| A26j | контекст A | `UPDATE app.ledger_entries SET description = …` у существующей проводки | `42501` от `trg_ledger_entries_immutable` (`BEFORE UPDATE OR DELETE`); 0 изменённых строк. Проводка не «исправляется» после фиксации |
| A26k | контекст A | `DELETE FROM app.posting_legs WHERE …` одной ноги | `42501` от `trg_posting_legs_immutable`; нога осталась, полнота проводки не нарушена |
| A26l | контекст A | `DELETE FROM app.ledger_entries WHERE …` проводки с ногами | `42501` от `trg_ledger_entries_immutable`; строка и ноги на месте. Опора: ACL runtime без `DELETE` **и** триггер (не только ACL) |
| A26m | контекст A | `INSERT` новой проводки + `DEBIT 100` + `CREDIT 100`, одна транзакция, `COMMIT` | успех: 1 entry, 2 legs. Это единственный легальный путь записи; до `098B` он тоже работает, тест — контроль на «append-only не сломан» |
| A26n | контекст A | `UPDATE app.posting_legs SET ledger_entry_id = <другая проводка>` — перенос ноги из одной проводки в другую | `42501` от `trg_posting_legs_immutable`: обе проводки остаются неизменными. Тест дополнительно прогоняется с **временно снятым** immutable-триггером на копии БД: если перенос всё же прошёл, деферред-проверки полноты обязаны отвергнуть `COMMIT` **обеих** затронутых проводок (`23514`), а не только исходной |

Дополнительные ассерты контракта (защита от регрессии «тихого успеха»):
- ни в A25, ни в A26a/A26b ни одна строка не появилась в БД;
- тест читает `pg_proc.prosecdef` для `app.fn_verify_ledger_balance` и требует `false`
  (D-5.1-a), иначе FAIL с указанием `SECURITY DEFINER must not be used`;
- тест читает `pg_constraint`: **фаза 2** требует **отсутствие** составного
  `fk_posting_legs_entry_tenant` и наличие одностолбцового
  `posting_legs_ledger_entry_id_fkey`; **2-L** требует обратное — составной FK
  `conkey = (ledger_entry_id, tenant_id)`, `confdeltype = 'r'`, `convalidated = true`
  и отсутствие одностолбцового. Несовпадение состояния с этапом — FAIL, а не SKIP;
- для 2-L: `pg_trigger` содержит `trg_verify_ledger_complete_on_entry` и
  `trg_verify_ledger_complete_on_leg`, оба `tgdeferrable = true`,
  `tginitdeferred = true`; функция `app.fn_verify_ledger_complete` —
  `prosecdef = false`;
- тест читает `app.require_tenant_id()` при пустом GUC и фиксирует `NULL` — если функция
  когда-либо начнёт сама поднимать ошибку, A26a всё равно проходит, но тест сообщает об
  изменении контракта.

**Гейты.** Цепочка едина: `098 → 098B → 099 → 100 → 101`. `098B` без утверждения Owner
не применяется, но и `099`–`101` без `098B` не применяются, поэтому тесты делятся на два
набора, оба обязательные для перехода к фазе 3:
- **набор `098`** (после шага `098`, до `098B`): A24, A25, A26a, A26d, A26b-фаза-2 —
  зелёные на состоянии «FK ещё одностолбцовый»;
- **набор `098B`** (после шага `098B`, до `099` разрешён только read-only прогон на
  копии): A26b-2-L, A26c, A26e–A26n — зелёные на состоянии с составным FK и триггерами;
  A27/§14.2 относится к `100` и запускается после него.
Тест, чьё состояние не соответствует текущему шагу цепочки, — FAIL, а не SKIP.
Тесты выполняются также на копии основной БД (`ledger` там сейчас 22 записи и 0 ног),
чтобы `098` проверялась на реальных данных, а не только на пустой БД. Для 2-L
обязателен отдельный ассерт: **22 → 22 записи без ног, до и после**, ни одна не удалена
и ни одной не добавлены ноги (F-9, §8.2).

### 14.2 F-3 — права только вместе с RLS (A27)

Файл: `tests/integration/app/test_knowledge_graph_rls.py`.

| Шаг | Ожидание |
|---|---|
| До `100`: у runtime есть `SELECT, INSERT, UPDATE` на `knowledge.graph_*`, RLS не включён | тест **обязан упасть** с сообщением «ACL without RLS»; это фиксирует запрет §13 |
| После `100`: `relrowsecurity` и `relforcerowsecurity` = true для обеих таблиц | PASS |
| Сессия tenant A делает `SELECT` из `knowledge.graph_nodes` | только строки A; при отсутствии контекста — 0 строк, но **не** утечка B |
| `INSERT` строки с `tenant_id = B` под контекстом A | SQLSTATE `42501` (WITH CHECK), строк нет |
| `UPDATE` строки B под контекстом A | `UPDATE 0`; данные B не изменились |
| Политики: `pg_policies` для схемы `knowledge` | ≥ 2 записей на таблицу (USING и WITH CHECK), `roles` не содержит `public` |

### 14.3 F-4 — авторизация всего `/control/*` (A28–A32)

Файл: `tests/integration/app/test_control_plane_authz.py`; реализуется вместе с
`WO_CONTROL_PLANE_AUTHZ.md`, контракт фиксируется сейчас. Сегодня набор **ожидаемо
красный** — это и есть доказательство блокера.

| ID | Сценарий | Ожидание |
|---|---|---|
| A28 | Каждый маршрут `/control/*` без токена (GET и POST) | `401`; тело без данных `system_state`/`control_action` |
| A29 | Токен роли `viewer`, тело `{"actor_role": "admin"}` | `403`; роль из тела проигнорирована; попытка зафиксирована в аудите |
| A30 | Токен `admin`, `POST /control/actions/execute` | actor = `sub` из токена; `actor_id` из тела проигнорирован (сравнение с аудитом) |
| A31 | `POST /control/actions/approve`, тело с `approved_by` другого пользователя | `approved_by` = `sub` из токена; значение из тела не применяется |
| A32 | Любое успешное действие | ровно одна строка `audit.audit_records` в той же транзакции: actor, действие, old/new |

---

## 15. Спецификация фазы 2: миграции `098`–`101` (редакция 2)

**Порядок обязателен и единственен:** `098 → 098B → 099 → 100 → 101`. `098B` — не
дополнительный этап «после», а шаг цепочки: `099` не применяется, если в каталоге нет
составного FK `fk_posting_legs_entry_tenant` и обоих constraint-триггеров (preflight
`099`, блок 0). Отдельного решения Owner требует сам факт применения `098B`, но не его
позиция в цепочке.

Общие правила для всех пяти файлов:

1. Один файл = один артефакт в `backend/migrations/ddl/`; `psql -v ON_ERROR_STOP=1`.
2. `098`, `099`, `100`, `101` и `098B` — `psql --single-transaction -f`. В `098` больше
   нет `CREATE INDEX CONCURRENTLY` (перенесён в `098B` вместе с ledger-DDL); в транзакции
   `098B` `CREATE INDEX CONCURRENTLY` недопустим, поэтому уникальный ключ создаётся
   `ALTER TABLE … ADD CONSTRAINT … UNIQUE (…)` под коротким `ACCESS EXCLUSIVE`
   (таблица мала: 22 записи; для выросшего ledger — отдельное решение с `CONCURRENTLY`
   вне транзакции, §15.6.3).
3. **ACL — по файлам, без исключений «по смыслу» (B7):**

   | Файл | Что разрешено в ACL |
   |---|---|
   | `098` | **ничего**: ни `GRANT`, ни `REVOKE`, ни `ALTER DEFAULT PRIVILEGES` |
   | `098B` | ровно один `REVOKE ALL ON FUNCTION app.fn_verify_ledger_complete() FROM PUBLIC` в той же транзакции, что и `CREATE FUNCTION` |
   | `099` | только `REVOKE … FROM PUBLIC` на функции, которые он сам создаёт (`app.login_tenant_status`, `app.login_membership`), в той же транзакции; плюс `ALTER FUNCTION … OWNER TO`. **Ни одного табличного `GRANT`** |
   | `100` | ничего |
   | `101` | все runtime-права, address `EXECUTE`, табличные и default ACL |

   Любой `GRANT` вне `101`, любой табличный `GRANT` в `099`, любой `REVOKE` в `098`/`100`
   — STOP. Проверка: `grep -n 'GRANT\|REVOKE'` по `098` и `100` = пусто; по `099` —
   только строки `REVOKE … FROM PUBLIC`; по `098B` — ровно одна.
4. Фаза 2 **не создаёт и не изменяет ни одного объекта в схеме `accounting`** (B1, D-7).
5. Параметры — через `-v runtime_role=… -v bootstrap_role=… -v tenant_status_role=…
   -v membership_role=…`; захардкоженных имён ролей нет.
6. Каждый файл начинается preflight-блоком (read-only проверки) и заканчивается
   `DO`-блоком, который печатает `RESULT: OK` либо падает с именем нарушения.
7. Откат каждого файла — явный список объектов, созданных именно им; **никаких `DROP
   SCHEMA`, `DROP TABLE` и `CASCADE`** по существующим схемам (B5).

### 15.1 `098_p0b_ledger_integrity_and_preauth_ddl.sql`

| Блок | Содержание | Проверка |
|---|---|---|
| 0 | **Preflight (read-only).** (a) `app.ledger_entries`/`app.posting_legs` существуют, колонки `tenant_id NOT NULL`; (b) **диагностика**: `count` ног с `l.tenant_id <> e.tenant_id` и `count` записей без ног — фиксируются, не исправляются; (c) `pg_proc` функции 7 существует и её владелец — bootstrap-роль; (d) `accounting` **не** является предметом миграции: ни один объект `accounting.*` не создаётся, не изменяется, прав не получает, default ACL не трогается; read-only снимок текущего ACL/наличия схемы — вход в WO; (e) `relrowsecurity`/`relforcerowsecurity` на обеих ledger-таблицах уже `true` (иначе STOP — тело меняется до включения RLS) | (a),(c),(e) — STOP при расхождении; (b) — значения печатаются; (d) — любой `CREATE`/`GRANT`/`ALTER DEFAULT PRIVILEGES` для accounting = STOP |
| 1 | `CREATE OR REPLACE FUNCTION app.fn_verify_ledger_balance()` — `SECURITY INVOKER`, `search_path = pg_catalog, pg_temp`, тело по §10.4.1: явная проверка `NULL`-контекста → видимость записи → tripwire чужих ног → баланс; сообщение INV-038 сохраняется | A24, A25, A26a, A26b-фаза-2, A26d (§14.1) |
| 2 | **Pre-auth функции в `098` не создаются (B6).** `app.login_tenant_status(uuid)` и `app.login_membership(uuid)` появляются только в `099` — вместе с `ALTER OWNER` и `REVOKE … FROM PUBLIC` в одной транзакции. В `098` ни одного `CREATE FUNCTION`, кроме замены тела функции 7; ACL не меняется | `grep -c 'CREATE FUNCTION'` по `098` = 1 (только функция 7); `pg_proc` до `099` не содержит pre-auth функций |

**`098` не содержит ledger-DDL** (`UNIQUE`/`FK`/`CONSTRAINT TRIGGER`): они в `098B`,
этап 2-L (§15.6). Поэтому `098` не берёт `ACCESS EXCLUSIVE` на `posting_legs` и
не имеет шагов `VALIDATE`; его блокировки — только `CREATE OR REPLACE FUNCTION`
(секунды). Перед запуском: `SET lock_timeout = '5s'`.

Stop-условия `098`: функция 7 уже `SECURITY INVOKER` с другим телом (STOP, а не
перезапись — расхождение с ожидаемым); любая попытка создать/изменить объект
`accounting.*` или выдать на него право; отсутствие `FORCE RLS` на ledger.
Диагностика (b) **не** останавливает `098` (данные append-only, лечение — отдельно),
но при `cross-tenant legs > 0` блокирует `098B` (§15.6).

**Откат `098` (явный и проверяемый):**

1. тело функции 7 — обратно на canonical-версию из `canonical_schema_bootstrap.sql:196`;
2. pre-auth функций в `098` нет: они создаются и удаляются в `099`, откат `098` их не
   трогает (B6).

Ни один шаг не удаляет объекты, созданные до `098`. `DROP SCHEMA … CASCADE` запрещён.
Схема `accounting` (38 legacy-отношений в основной БД) не является предметом откатa
`098`; её судьба — отдельный WO (`WO_ACCOUNTING_TARGET_DDL.md`, D-7).

### 15.2 `099_p0b_definer_roles.sql` — функции, роли, владельцы (ACL: только `REVOKE … FROM PUBLIC`)

| Блок | Содержание | Проверка |
|---|---|---|
| 0 | **Preflight-гейт цепочки (read-only).** `098` применён; `098B` применён — в `pg_constraint` есть `uq_ledger_entries_id_tenant` (`contype='u'`) и `fk_posting_legs_entry_tenant` (`convalidated = true`, `confdeltype = 'r'`), в `pg_trigger` — оба `trg_verify_ledger_complete_*` с `tgdeferrable`/`tginitdeferred`; функция `app.fn_verify_ledger_complete` существует, `prosecdef = false`, `proacl` без `PUBLIC`. Отсутствие любого объекта — STOP с перечнем: `099`–`101` без 2-L запрещены | STOP при любом отсутствии: применение `099`–`101` в обход tenant-integrity инварианта |
| 1 | `CREATE ROLE` четырёх ролей §10.3/§10.7 (`NOLOGIN NOINHERIT CONNECTION LIMIT 0 NOSUPERUSER NOCREATEROLE NOCREATEDB NOREPLICATION`); `BYPASSRLS` — **только у `tenant_status_definer`**; `membership_definer` — `NOBYPASSRLS` (её доступ к строкам дают адресные политики в `100`, §15.3 блок 1a) | `pg_roles` по каждому атрибуту, отдельная проверка `rolbypassrls = false` у `membership_definer`; идемпотентно (`IF NOT EXISTS` через `pg_roles`); роль с неверным `BYPASSRLS` не «догоняется» `ALTER` — STOP |
| 2 | **`CREATE OR REPLACE FUNCTION` обеих pre-auth функций (B6)** — `app.login_tenant_status(uuid)` → `TABLE(tenant_id uuid, is_active boolean)`, `app.login_membership(uuid)` → `TABLE(tenant_id uuid, organization_id uuid, role_code text)`: `SECURITY DEFINER`, `STABLE`, `search_path = pg_catalog, pg_temp`, читают только свои таблицы (§10.7). **В этой же транзакции** — `REVOKE ALL ON FUNCTION … FROM PUBLIC` для каждой. До `COMMIT` функция невидима другим сессиям, после — уже без `PUBLIC` | `grep` по файлу: 2 `CREATE … FUNCTION` и 2 `REVOKE … FROM PUBLIC`; после `099` `proacl` обеих не содержит `PUBLIC` |
| 3 | `ALTER FUNCTION … OWNER TO`: 1-4 → `session_context_definer`; 5, 6, 8 → `trigger_guard_definer`; `app.login_tenant_status` → `tenant_status_definer`; `app.login_membership` → `membership_definer`. `app.fn_verify_ledger_complete` — владелец остаётся bootstrap-роль (INVOKER, прав не даёт) | `pg_proc.proowner` |
| 4 | Явная проверка: у функций 1-6, 8 и двух pre-auth `prosecdef = true`; у функции 7 и `fn_verify_ledger_complete` — `false`, владелец — не definer-роль | `pg_proc` |
| 5 | Роли не получают табличных прав и членств (права — `101`) | `pg_auth_members` = 0 в обе стороны |

Stop: отсутствие любого объекта `098B` (блок 0) — до создания ролей и до любых
изменений; `SUPERUSER`/`CREATEROLE`/`CREATEDB`/`REPLICATION`/`LOGIN` у любой роли;
`BYPASSRLS` у `session_context`/`trigger_guard`/`membership_definer`; владелец функции
7 — definer-роль; членство в любую сторону; любой `GRANT` в файле; любой `REVOKE`, кроме
двух строк `REVOKE ALL ON FUNCTION … FROM PUBLIC` для собственных pre-auth функций (B7).
Откат: `ALTER FUNCTION … OWNER TO <bootstrap_role>` для всех перечисленных; `DROP
FUNCTION app.login_tenant_status(uuid)`, `app.login_membership(uuid)` — только после
отката `101` (там их адресные `EXECUTE`); затем `DROP OWNED BY <role>` и `DROP ROLE`
(после отката `100`/`101`).

### 15.3 `100_p0b_identity_rls.sql` — RLS (без грантов)

| Блок | Содержание | Проверка |
|---|---|---|
| 1 | `public.tenants`, `public.tenant_configurations`: `ENABLE` + `FORCE ROW LEVEL SECURITY`; политики `tenants_self_select` (`app.try_tenant_id()`), `tenant_configurations_isolation` (`app.require_tenant_id()`) — `USING` **и** `WITH CHECK` | `relforcerowsecurity`, `pg_policies`, наличие `polwithcheck` |
| 1a | **Адресные политики `membership_definer` (NOBYPASSRLS, §10.7 A21b).** На `public.organization_members` — `login_membership_read`, на `app.organizations` — `login_membership_orgs`; обе `FOR SELECT TO <runtime>_login_membership_definer USING (true)`, без `WITH CHECK`. `ENABLE RLS` на обеих таблицах включается этим же блоком; `FORCE RLS` — только там, где таблица уже была под RLS, новых `FORCE` для identity-таблиц не вводится (иначе смысл политики теряется для остальных). Политики **permissive** и не расширяют доступ ни одной другой роли | `pg_roles.rolbypassrls = false` у роли; `pg_policies.polroles = {<role>}`, `polcmd = 'r'`, `polpermissive = true`, `polqual = 'true'`; под runtime прямой `SELECT` → 0 строк; без этих двух политик `login_membership` → 0 строк (доказательство необходимости) |
| 1b | Политики на `public.tenants`/`tenant_configurations` (блок 1) и на identity-таблицах (1a, 1c) — **никаких `GRANT`**: права выдаёт `101` (B7) | `grep -c 'GRANT'` по `100` = 0 |
| 1c | **Узкое ролевое исключение в RESTRICTIVE-политике (Owner: APPROVED WITH CONDITIONS).** `app.organizations.tenant_isolation_hard` переопределяется как `tenant_id = app.require_tenant_id() OR CURRENT_USER = '<runtime>_login_membership_definer'`. Равенство с `CURRENT_USER`, а не `pg_has_role(…, 'MEMBER')`: MEMBER-предикат прошёл бы и для любой роли-члена definer. Исключение действует ровно на двух таблицах (`public.organization_members`, `app.organizations`), только для роли-определителя и только для её permissive-политик из 1a. Блок **1d** — пост-условие области: политика, называющая роль вне `login_membership_read`/`login_membership_orgs`, и RESTRICTIVE-политика с именем роли вне `app.organizations.tenant_isolation_hard` → STOP | `pg_get_expr(polqual)` содержит `CURRENT_USER = '<role>'::name` и не содержит `pg_has_role`; `pg_policies` = ровно две политики с ролью в `roles`; `pg_has_role(runtime, definer, 'MEMBER') = false`; реальная сессия runtime: `SET ROLE <definer>` → `permission denied`; прямой `SELECT` runtime по обеим таблицам → 0 строк (в т.ч. под чужим tenant context); подмена `p_user_id` после аутентификации → 0 строк |
| 1d | Пост-условие области исключения (см. 1c): проверяется в том же файле, до `COMMIT` | `pg_policies` по `roles`, `permissive`, `qual`/`with_check` |
| 2 | `knowledge.graph_nodes`, `knowledge.graph_edges` (**если объекты существуют**; иначе блок пропускается с записью в вывод): `ENABLE` + `FORCE RLS`, политика `tenant_id = app.require_tenant_id()` | F-3; A27 (права `101` выдаст только при `relforcerowsecurity = true`) |
| 3 | Проверка, что ledger-таблицы уже под `FORCE RLS` (canonical: `relrowsecurity = true`, `relforcerowsecurity = true`, по 2 политики) — не пересоздаются | факт: измерено `t/t/2` |
| 4 | `accounting.*` — **не затрагивается**: ни `ENABLE`, ни политик, даже если схема существует в основной БД | `pg_policies` для `accounting` = 0 после `100` |

Stop: таблица с `tenant_id` в scope без `FORCE RLS`; политика без `WITH CHECK`;
любая политика, вызывающая функцию, которая читает ту же таблицу (рекурсия — проверка
через `pg_get_expr`); любая ссылка на `accounting`.
Откат: `DROP POLICY` по exact-именам, `NO FORCE`, `DISABLE` — только для объектов,
созданных этим файлом.

### 15.4 `101_p0b_acl_and_default_acl.sql` — единственное место грантов

| Блок | Содержание | Источник |
|---|---|---|
| 0 | Снимок текущего ACL (`aclexplode` → временная таблица + вывод в лог) для последующего откатa | B2/B5 |
| 1 | `REVOKE ALL ON FUNCTION … FROM PUBLIC` для 8 функций §10.1, `fn_verify_ledger_complete`, обеих перегрузок `app.bind_session`, `app.fn_audit_entity_changes`, двух pre-auth функций. Для pre-auth и `fn_verify_ledger_complete` это повторный идемпотентный `REVOKE` — первичный уже сделан в `099` и `098B` (B6/B7) | §10.5 |
| 2 | `EXECUTE` адресно: 1-4 → runtime; 5, 6, 8, 7, `fn_verify_ledger_complete` → **никому**; `bind_session` → runtime; pre-auth функции → runtime | §10.5 (B4) |
| 3 | Табличные права definer-ролей: `tenant_status_definer` — `SELECT` только `public.tenants`; `membership_definer` — `SELECT` только `public.organization_members`, `app.organizations`. **Схемный `USAGE`:** `tenant_status_definer` — `public` **и `app`** (pre-auth функции живут в `app`, и вызывающая сторона обязана разрешить имя в этой схеме; без `USAGE` на `app` вызов падает `permission denied for schema app`); `membership_definer` — `public` и `app` | §10.7; проверка `has_schema_privilege` |
| 3a | **Функциональные права definer-ролей (Owner, условие 5).** `REVOKE ALL ON ALL FUNCTIONS` по схемам `app`/`public` для обеих ролей (снимает и неявный `EXECUTE` владельца), затем ровно один `GRANT EXECUTE` на утверждённую pre-auth функцию: `app.login_tenant_status(uuid)` → `tenant_status_definer`, `app.login_membership(uuid)` → `membership_definer`. Ассерт: ровно один `aclexplode`-грант на роль и `has_function_privilege` ложен на чужую pre-auth функцию. `pg_has_role(runtime, <definer>, 'MEMBER') = false`; ни одна definer-роль не состоит в членстве | §10.3, §10.7, решение Owner |
| 4 | Runtime по WI-2: `public`/`app`/`outbox`/`audit` по матрице; `ledger_entries`/`posting_legs` — `SELECT, INSERT`; `public.tenants` — только `SELECT`; `knowledge_revisions` — `SELECT, INSERT` | матрица WI-2 |
| 5 | Transitional по §11.2 (право только на существующий объект); `knowledge.graph_*` — только при `relforcerowsecurity = true`, иначе STOP `ACL without RLS` | §11.2 (F-3) |
| 6 | `analytics`: `USAGE, SELECT`; default ACL — только `SELECT` | D-1 |
| 7 | Default ACL: `compliance`/`knowledge`/`automation`/`outbox_archive` — `REVOKE ALL`; `public`/`app`/`audit`/`outbox` — по WI-2; `analytics` — `SELECT`. **`accounting` — не трогается**: в целевой цепочке схемы нет, `ALTER DEFAULT PRIVILEGES IN SCHEMA accounting` невозможен, а на legacy-схеме это изменение accounting вне D-7 | §11.3, §8.2 D-7 |
| 8 | `TRUNCATE`/`REFERENCES`/`TRIGGER` — `REVOKE` на объектах четырёх схем фазы 2 и transitional; `accounting` в scope не входит — там нет объектов фазы 2, fail-closed держится отсутствием `USAGE` | §11.1 |
| 9 | Синхронизация каталога `backend/scripts/init_runtime_privileges.py` и `run_automation_check.py`: `accounting` **исключён** из ожидаемого набора; forbidden-checks включают `knowledge` без RLS и любое право на `accounting.*` | WI-2 |

Stop: право не из §11.2; любое право на `accounting.*`; `UPDATE` на
`automation_schedules`; `DELETE` в `compliance`/`knowledge`; любой `UPDATE/DELETE` на
ledger; `GRANT` на `knowledge.graph_*` без `FORCE RLS`.
Откат: восстановить ACL из снимка блока 0 (а не «повторный `--apply`» — он не вернёт
предыдущее состояние чужих грантов).

### 15.5 Acceptance фазы 2 (до apply)

1. `bootstrap → 090…097 → WI-2 → 098 → 098B → 099 → 100 → 101` на чистой БД; повторный
   прогон всей цепочки — `changed: false`. Порядок обязателен: `098B` — жёсткая
   зависимость `099`, а `WI-2` (`init_runtime_privileges.py`) стоит между `097` и `098`
   (§5). Отдельный негативный прогон: `099` на БД без `098B` завершается STOP с именем
   отсутствующего объекта, а не молчаливым успехом.
2. ACL по файлам (B7): `grep -n 'GRANT\|REVOKE'` по `098` — пусто, по `100` — пусто;
   по `098B` — ровно один `REVOKE ALL ON FUNCTION app.fn_verify_ledger_complete() FROM
   PUBLIC`; по `099` — ровно две строки `REVOKE ALL ON FUNCTION … FROM PUBLIC` (pre-auth)
   и ни одного `GRANT`; по `101` — только ожидаемые строки. `grep -n 'accounting'` по
   `098`–`101` — только комментарии/preflight-снимок, ни одного `CREATE`, `GRANT`,
   `ALTER DEFAULT PRIVILEGES`.
2a. B6: в `098` нет pre-auth функций (`grep -c 'CREATE FUNCTION'` = 1), после `099` обе
   существуют и `proacl` обеих не содержит `PUBLIC`; между `098` и `099` нет состояния,
   в котором `SECURITY DEFINER`-функция исполнима для `PUBLIC`.
3. Ноль объектов `accounting.*`, созданных или изменённых фазой 2 (`pg_class`/`pg_proc`
   diff по схеме до и после); 38 legacy-отношений не удалены и не перестроены
   (`pg_class.relfilenode`/`pg_attribute` снимок до/после совпадает).
4. `init_runtime_privileges.py --verify-only` — PASS; `run_automation_check.py` — PASS;
   `MISSING = 0`, `EXTRA = 0` для `knowledge`, `compliance`, `automation`, `analytics`,
   `outbox_archive`.
5. A21, A21a, A21b, A24, A25, A26a, A26b-фаза-2, A26d, A27 зелёные; A28–A32 остаются
   красными до `WO_CONTROL_PLANE_AUTHZ.md` (F-4) — до его выполнения релиз заблокирован
   независимо от результата P0B. Набор `098B` — A26b-2-L, A26c, A26e–A26n — зелёный на
   состоянии после `098B`: составной FK, оба constraint-триггера, `fn_verify_ledger_complete`
   `SECURITY INVOKER`. Тест, чьё ожидание относится к другому шагу цепочки, — FAIL, не SKIP.
6. **Тесты отката preflight `098B` — по одному на каждое из четырёх условий.** Каждый
   прогон на отдельной копии БД: (i) внести нарушение, (ii) запустить `098B
   --single-transaction`, (iii) получить именованный отказ preflight, (iv) проверить, что
   транзакция откатилась и состояние бит-в-бит равно «до» (`pg_constraint`, `pg_trigger`,
   `pg_proc`, счётчики 1–3, 22 → 22). Нарушения: **P1** — дубликат пары
   `(ledger_entry_id, tenant_id)` в `ledger_entries`; **P2** — нога без родительской пары;
   **P3** — нога тенанта A у записи тенанта B; **P4** — снят `FORCE RLS` на
   `posting_legs` (или проверка выполнена по RLS-виду). Отдельно: нарушение **не**
   исправляется миграцией — после отказа данные остаются как были. Откат **применённого**
   `098B` (полное и частичное состояние, STOP на несовпадении baseline-FK и STOP на
   несовпадающей функции) — §15.6.6 п.5–5c; эти прогоны обязательны наравне с P1–P4.
7. Те же миграции прогнаны на копии основной БД (`ledger` = 22 записи, 0 ног;
   `accounting` = 38 отношений) с проверкой, что `accounting` не изменилась, 38
   отношений не тронуты, 22 записи без ног остались 22, и preflight не падает.
8. Отчёт: список объектов с правами и обоснованием из §11.2; ни одного права без строки
   каталога; ни одного права на `accounting.*`.
9. **Фактический прогон 2026-12-06 (disposable DB, основная БД не затрагивалась).**
   `backend/tests/integration/p0b/test_p0b_chain.py` — 18 passed: построение
   `bootstrap → 090…097 → WI-2 → 098 → 098B → 099 → 100 → 101`, повторная идемпотентность,
   четыре definer-роли, `accounting` без изменений, откат `098B` (полный и частичный),
   pre-auth подмена идентификаторов, и negative-набор 1c: область исключения (ровно две
   политики, `CURRENT_USER` без `pg_has_role`), реальная сессия runtime с `SET ROLE`
   (отказ), прямой `SELECT` runtime (0 строк, в т.ч. под чужим tenant context),
   `SELECT`/`INSERT` definer-роли вне двух таблиц (отказ), ровно один функциональный грант.
   Settings/RLS-набор на той же последовательности — 10 passed (`test_platform_settings_api`,
   `test_settings_http_fail_closed_runtime`, `test_settings_privilege_fail_closed`).
   Тестовое окружение: `DATABASE_URL` — async- DSN целевой БД, `DATABASE_ADMIN_URL` — та же
   БД (иначе seed попадает в другую БД и даёт `23503` на фиктивных tenant/user),
   `REALTOROS_RLS_DSN` — NOBYPASSRLS runtime-роль. `test_config::test_database_settings`
   проверяет *default* async-DSN и требует, чтобы `DATABASE_URL` в окружении не был
   переопределён sync-DSN; production-контракт не менялся.
10. **Posting API (`23514`).** Дефект не в ограничении F-9: `POST /api/v1/accounting/postings`
    объявлен только в legacy-фабрике (`backend/app/router.py:165`), production app его не
    содержит, а legacy-путь вставляет `app.ledger_entries` и не пишет `app.posting_legs`
    (generic `PostgresRepository` не сохраняет list-поля агрегата), поэтому отложенный
    триггер на `COMMIT` отклоняет неполную проводку. Исправление — отдельный
    `WO_POSTING_API_COMPLETENESS.md`; триггеры `098B` и F-9 не ослабляются.

### 15.6 Этап 2-L — `098B_p0b_ledger_structural_integrity.sql` (D-8 + F-9)

**Статус: обязательный шаг цепочки между `098` и `099`.** Отдельного решения Owner
требует само применение файла (до него файл не создаётся и не применяется), но не его
место в порядке: `099`–`101` на состоянии без `098B` не применяются (гейт §15.2, блок 0),
а acceptance §15.5 в полном объёме возможен только после `098B`. D-8 задаёт структуру
(составной FK), F-9 — поведение (отложенная проверка полноты).

#### 15.6.1 Зависимости и порядок

1. `098` применён и зелёный его набор acceptance (`A24`, `A25`, `A26a`, `A26b-фаза-2`,
   `A26d`): тело функции 7 — барьер, работающий уже сейчас.
2. Preflight §15.6.2 — все четыре условия выполнены; иначе STOP, DDL не выполняется.
3. DDL §15.6.3 в одной транзакции, `psql -v ON_ERROR_STOP=1 --single-transaction`.
4. Acceptance §15.6.6 — набор `098B` (A26b-2-L, A26c, A26e–A26n). Только после него
   применяется `099`; `100` — после `099`; `101` — после `100`.
5. Поведенческая RLS-проба под runtime `NOBYPASSRLS` требует прав, которые выдаёт `101`
   (WI-2). Поэтому в preflight `098B` она выполняется, если права уже есть (повторный
   прогон, БД с инициализированными правами), а на чистой цепочке — в acceptance после
   `101`; откладывание фиксируется строкой `RLS probe: DEFERRED to acceptance` и не
   считается PASS. Статические проверки (`relrowsecurity`, `relforcerowsecurity`,
   политики, счётчики по хранению) выполняются всегда.
6. Переход к фазе 3 — после всей цепочки и отдельного подтверждения Owner.

#### 15.6.2 Preflight: четыре обязательных условия (D-8) + диагностика (F-9)

Все счётчики выполняются от роли-владельца таблиц с `SET row_security = off`
(superuser/BYPASSRLS); если это невозможно — STOP: проверка «только по видимым через
RLS строкам» запрещена (F-9 п. 5). Параллельно те же запросы выполняются под runtime
`NOBYPASSRLS` как контроль, что runtime видит **не больше** своего тенанта.

```sql
-- 1. Родительская пара уникальна и адресуема
SELECT count(*) FROM (
  SELECT ledger_entry_id, tenant_id FROM app.ledger_entries
  GROUP BY 1, 2 HAVING count(*) > 1) d;                       -- ожидается 0
SELECT count(*) FROM app.ledger_entries
 WHERE ledger_entry_id IS NULL OR tenant_id IS NULL;          -- 0 (PK + NOT NULL)
-- требуется: PK/UNIQUE по ledger_entry_id и NOT NULL на ledger_entry_id, tenant_id
-- обеих таблиц (attnotnull = true)

-- 2. Нет ног без родительской пары (orphan legs)
SELECT count(*) FROM app.posting_legs l
LEFT JOIN app.ledger_entries e
  ON e.ledger_entry_id = l.ledger_entry_id AND e.tenant_id = l.tenant_id
WHERE e.ledger_entry_id IS NULL;                              -- ожидается 0

-- 3. Нет cross-tenant ссылок (нога тенанта A у записи тенанта B)
SELECT count(*) FROM app.posting_legs l
JOIN app.ledger_entries e ON e.ledger_entry_id = l.ledger_entry_id
WHERE l.tenant_id <> e.tenant_id;                             -- ожидается 0
```

**4. RLS и поведение под runtime `NOBYPASSRLS`.**
- `pg_class.relrowsecurity = true` и `relforcerowsecurity = true` на обеих таблицах;
- поведенческая часть (ниже) выполняется только при наличии прав у runtime
  (`has_table_privilege(runtime, 'app.posting_legs', 'SELECT,INSERT')`); на чистой
  цепочке права выдаёт `101`, поэтому проба помечается `DEFERRED to acceptance` и
  выполняется после `101` — не PASS и не SKIP-как-успех;
- под `SET ROLE <runtime>_rls` с валидным tenant context: видны только ноги своего
  тенанта; `INSERT` ноги с чужим `tenant_id` отвергается `WITH CHECK`; попытка
  сослаться своей ногой на чужую запись — отказ (до 2-L `23514` от тела `098`,
  после — `23503` от FK);
- проверка FK `VALIDATE` идёт по хранению, а не по RLS-виду: результат
  `VALIDATE` совпадает со счётчиками 1–3 при `row_security = off`; расхождение — STOP
  (значит, проверка видела частичный набор).

**Диагностика F-9 (не исправляется и не блокирует 2-L, но фиксируется):**
`count` записей без ног — на основной БД измерено **22**. Значение пишется в лог
preflight и в acceptance; после `098B` обязано остаться тем же. Миграция не удаляет
эти записи, не создаёт им ноги и не превращает их в корректные проводки.

#### 15.6.3 DDL (все блоки идемпотентны, `IF NOT EXISTS` по `pg_constraint`/`pg_proc`/`pg_trigger`)

| Блок | Содержание | Проверка |
|---|---|---|
| 0 | Preflight §15.6.2 + снятие baseline исходного FK (§15.6.5.1); при нарушении счётчиков 1–3 или при расхождении baseline с каноническим — `RAISE` и выход без DDL | счётчики 1–3 = 0; **статические** RLS-проверки PASS (`relrowsecurity`, `relforcerowsecurity`, политики на обеих таблицах); **поведенческая** RLS-проба — либо PASS, либо явно `RLS probe: DEFERRED to acceptance`; DEFERRED не блокирует `098B`, но **не** считается завершённым acceptance и переносится в итоговую приёмку после `101` |
| 1 | `ALTER TABLE app.ledger_entries ADD CONSTRAINT uq_ledger_entries_id_tenant UNIQUE (ledger_entry_id, tenant_id)` — адресуемый ключ для составного FK. Таблица мала (22 записи), `ACCESS EXCLUSIVE` — доли секунды. Если `reltuples` > 100000 — отдельный шаг: `CREATE UNIQUE INDEX CONCURRENTLY` **вне** транзакции, затем `ADD CONSTRAINT … UNIQUE USING INDEX` | `pg_constraint.contype = 'u'`, `conkey = (ledger_entry_id, tenant_id)` |
| 2 | `ALTER TABLE app.posting_legs DROP CONSTRAINT IF EXISTS posting_legs_ledger_entry_id_fkey` — только если это одностолбцовый FK (`conkey` = 1 элемент); затем `ADD CONSTRAINT fk_posting_legs_entry_tenant FOREIGN KEY (ledger_entry_id, tenant_id) REFERENCES app.ledger_entries (ledger_entry_id, tenant_id) ON DELETE RESTRICT NOT VALID`; затем `VALIDATE CONSTRAINT` | `convalidated = true`, `confdeltype = 'r'`, `conkey = (ledger_entry_id, tenant_id)` |
| 3 | `app.fn_verify_ledger_complete()` — **без `CREATE OR REPLACE`**. Три случая по каталогу (`pg_proc`): (а) функции нет — `CREATE FUNCTION … SECURITY INVOKER, search_path = pg_catalog, pg_temp`, тело §10.4.3, затем `REVOKE ALL ON FUNCTION … FROM PUBLIC` (единственный `REVOKE` 2-L, §15 правило 3); (б) функция есть и её контракт совпадает с эталоном — блок пропускается (`SKIP: identical`), существующая функция не переписывается; (в) функция есть и контракт отличается — **STOP** с построчным diff (`pg_get_functiondef` против эталонного тела), без `REPLACE`/`DROP`. `EXECUTE` runtime не выдаётся: триггеру он не нужен (B4), а прямой вызов вне триггера невозможен (`NEW` не назначен) | `prosecdef = false`, `proacl` без PUBLIC, `proconfig = {search_path=pg_catalog, pg_temp}`, `provolatile='v'`, `prorettype='trigger'`, `pronargs=0`, нормализованное тело = эталон (§15.6.3.1) |
| 4 | `DROP TRIGGER IF EXISTS trg_verify_ledger_complete_on_entry` + `CREATE CONSTRAINT TRIGGER … AFTER INSERT ON app.ledger_entries DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION app.fn_verify_ledger_complete()`; то же для `trg_verify_ledger_complete_on_leg` на `app.posting_legs AFTER INSERT OR UPDATE`. Существующий `trg_verify_ledger_balance_deferred` **не трогается** | `pg_trigger.tgdeferrable`, `tginitdeferred`, `tgconstraint != 0` |
| 5 | Финальная проверка: 22 записи без ног → 22; 0 cross-tenant; у runtime нет прав на новые объекты сверх §11.2; ни одного изменения `accounting` | `RESULT: OK` либо падение с именем нарушения |

Блокировки: `ACCESS EXCLUSIVE` на `ledger_entries` (блок 1) и `posting_legs` (блок 2)
на время DDL, `SHARE UPDATE EXCLUSIVE` на `VALIDATE` (0 ног — мгновенно). Перед
запуском `SET lock_timeout = '5s'`; при таймауте — повтор, а не увеличение таймаута.

**Точный контракт объектов (проверяется по каталогу, а не по тексту DDL):**

| Объект | Требование |
|---|---|
| `uq_ledger_entries_id_tenant` | `contype='u'`, `conkey` = ровно `(ledger_entry_id, tenant_id)` в этом порядке, `convalidated=true` |
| `app.posting_legs` колонки | `ledger_entry_id` и `tenant_id` — `attnotnull = true` **до** создания FK; иначе STOP |
| `fk_posting_legs_entry_tenant` | `contype='f'`; `conkey` = `(ledger_entry_id, tenant_id)`; `confkey` = те же две колонки; `confrelid = 'app.ledger_entries'::regclass`; `confdeltype='r'` (`RESTRICT`; `'a'` NO ACTION и `'c'` CASCADE — STOP); `confupdtype='a'`; `confmatchtype='s'`; `condeferrable = false`; после `VALIDATE` — `convalidated = true` |
| `trg_verify_ledger_complete_on_entry` | `tgtype` = INSERT, `tgdeferrable = true`, `tginitdeferred = true`, `tgconstraint <> 0`, `tgfoid = 'app.fn_verify_ledger_complete()'::regproc`, `tgenabled = 'O'` |
| `trg_verify_ledger_complete_on_leg` | то же, но `tgtype` = INSERT **и** UPDATE |
| `app.fn_verify_ledger_complete()` | `prosecdef = false`, `proacl` без `PUBLIC`, `provolatile = 'v'` (не `STABLE`: тело читает таблицы в trigger-контексте) |

**Частичное состояние.** Каждый блок различает три случая: объекта нет — создать;
объект есть в целевом определении — пропустить (`SKIP: identical`); объект есть с другим
определением — STOP с diff, без `DROP`/`REPLACE`. Для функции блок 3 не использует
`CREATE OR REPLACE FUNCTION` ни в одной ветке: повторный запуск не может незаметно
переписать функцию, от которой зависят уже созданные триггеры. Прогон, упавший между
блоками 1 и 2, оставляет `uq` без FK; повторный прогон добавит FK и не тронет `uq`.
Откат §15.6.5 проверяет наличие каждого объекта независимо (`to_regclass`,
`pg_constraint`, `pg_trigger`, `pg_proc`) и удаляет только существующие, поэтому
корректен и после полного, и после частично применённого `098B`.

##### 15.6.3.1 Эталон функции `app.fn_verify_ledger_complete()` и правило сравнения (B10)

Эталон — версионированный файл `backend/migrations/ddl/098B_fn_verify_ledger_complete.body.sql`,
текст берётся **дословно** из §10.4.3 (без правок «по месту»). Он авторится вместе с
`098B` и коммитится в том же изменении; до его появления `098B` не считается готовой к
применению, а сверка тела блока 3 — неполной (FAIL, не SKIP).

Эталон и его манифест неизменяемы (§15.6.3.1б): файл читается только на чтение,
никогда не создаётся и не перезаписывается миграцией; `runtime` и обычные миграционные
роли к нему доступа не имеют — он лежит вне БД, в репозитории. Любое изменение байтов
файла видно как изменение sha256 в манифесте, то есть требует нового ревью и нового
согласования (иначе — FAIL до первого DDL).

Сравнение с существующей функцией идёт **по каталогу**, а не по «похожести» текста:

| Признак | Источник | Требование |
|---|---|---|
| `prosecdef` | `pg_proc` | `false` (SECURITY INVOKER, D-5.1a) |
| `proconfig` | `pg_proc` | ровно `{search_path=pg_catalog, pg_temp}` |
| `provolatile` | `pg_proc` | `'v'` |
| `prorettype` | `pg_proc` | `'trigger'::regtype` |
| `pronargs` | `pg_proc` | `0` |
| `proacl` | `pg_proc` | без `PUBLIC` |
| тело | `prosrc` | совпадает с эталоном по **токенной сигнатуре** §15.6.3.1а (не по нормализованному тексту); `pg_get_functiondef` используется только для diff, не для pass/fail |

##### 15.6.3.1а Сравнение тела: токенная сигнатура, а не нормализация пробелов

Сравнение «схлопнуть `\s+`» запрещено: оно делает `'0 = 0'` и `'0=0'` одинаковыми и
склеивает тела внутри строковых литералов. Вместо этого `prosrc` (у существующей
функции) и содержимое эталонного файла приводятся к **сигнатуре** одним и тем же
лексическим сканером, и сигнатуры сравниваются побайтово.

Правила сканера (реализация — helper `backend/scripts/fn_body_fingerprint.py`,
авторится вместе с `098B`, в этом этапе не создаётся):

1. Строковые литералы берутся целиком, как есть, включая внутренние пробелы, переводы
   строк и регистр: `'...'` с удвоением `''`, `E'...'` с обратными слэшами,
   `U&'...'`, `B'...'`/`X'...'`. Внутри литерала ничего не нормализуется и не режется.
2. Dollar-quoting: `$tag$ ... $tag$` — сканер читает тег между `$` и `$` (включая
   пустой `$$`) и ищет **точно такой же** закрывающий тег. Вложенный `$body$` внутри
   `$$ … $$` — часть литерала, а не новый литерал.
3. Комментарии `-- …` и `/* … */` (с вложенностью, как в PostgreSQL) **вне** литералов
   отбрасываются; комментарий внутри литерала — часть литерала (п.1).
4. Идентификаторы: `"..."` — verbatim, регистр сохраняется; без кавычек — приведение к
   нижнему регистру (эквивалентность PostgreSQL).
5. Числовые литералы — verbatim (не переформатируются).
6. Пробелы, табы, переводы строк и переводы формата вне литералов — отбрасываются.
7. Сравнение чувствительно к порядку и к содержанию каждого токена; сигнатура —
   sha256 от последовательности `тип:длина:значение` через `\x1f`, плюс счётчик токенов.

Следствия, закреплённые в acceptance (§15.6.6 п.6c):
`'0 = 0'` → `'0=0'` внутри литерала — **STOP**; смена тега `$body$`→`$q$` при
эквивалентном теле — **SKIP: identical (quoting differs)** с записью в лог; добавление
или удаление комментария вне литерала — **SKIP: identical (comments differ)**; любое
изменение литерала, идентификатора, числа или порядка токенов — **STOP**.

`pg_get_functiondef` не участвует в решении: он зависит от версии сервера, форматирует
тело и добавляет `SET`/владельца. Он печатается только как человекочитаемый diff при
STOP; сравнение идёт с **версионированным эталонным файлом** (п.3 ниже).

##### 15.6.3.1б Неизменяемость эталона и baseline, манифест SHA-256

Оба эталонных артефакта — версионированные файлы репозитория, а не строки в SQL:

| Артефакт | Путь | Кто пишет | Кто читает |
|---|---|---|---|
| Тело эталонной функции | `backend/migrations/ddl/098B_fn_verify_ledger_complete.body.sql` | только человек/ревью, вместе с `098B` | блок 3 `098B` (только чтение) |
| Манифест эталона | `backend/migrations/ddl/098B_reference_manifest.json` | только человек/ревью | блок 0 `098B`, `098B` acceptance |
| Baseline-FK конкретной БД | `ops/p0b/098B_fk_baseline.<system_identifier>.<database_oid>.txt` | блок 0 `098B` (однократно, не перезаписывается) | шаг 4 отката |

Манифест `098B_reference_manifest.json` — единственный источник ожидаемых хешей; он
содержит: `schema_version`, `fn_body_file`, `fn_body_sha256` (байты файла),
`fn_body_fingerprint_sha256` (токенная сигнатура §15.6.3.1а), `fingerprint_impl`
(`fn_body_fingerprint/v1`), `fn_body_source` (`§10.4.3`), `fingerprint_tests`
(набор входов/выходов из п.6c). Ожидаемые значения внутри SQL-файлов `098B` **не
дублируются**: миграция читает манифест и сравнивает с ним.

Проверки (все — до первого DDL блока 1):

1. Файл эталона отсутствует, манифест отсутствует, любой из двух хешей не сходится —
   **FAIL** (`reference artifact integrity`), `098B` не выполняется.
2. `schema_version` и `fingerprint_impl` не равны поддержанным (`1`, `fn_body_fingerprint/v1`)
   — **FAIL**: неизвестный формат не интерпретируется «на глаз».
3. `sha256(fn_body_file)` проверяется **до** вычисления сигнатуры: подменённый файл не
   должен успеть стать «эталоном» для сравнения.
4. Байты файлов сравниваются как есть, без перекодировок; CRLF в эталоне — FAIL
   (репозиторий держит LF).
5. В репозитории есть тест, который пересчитывает оба хеша из файла и падает при
   расхождении с манифестом — это единственный легальный способ изменения эталона
   (правка файла + правка манифеста в одном ревью).
6. Доступ: файлы не читаются runtime-ролью PostgreSQL (они вне БД), миграция не содержит
   ни `COPY … FROM`, ни `pg_read_file`; `098B` не пишет в `backend/` и `ops/`, кроме
   создания baseline-артефакта в `ops/p0b/`.
7. Отсутствие baseline-артефакта при откате — **FAIL** (§15.6.5.1 п.4), а не «пустой
   baseline».

Правила блока 3:

1. `to_regprocedure('app.fn_verify_ledger_complete()') IS NULL` → `CREATE FUNCTION` +
   `REVOKE ALL … FROM PUBLIC` в той же транзакции.
2. Функция есть и все семь признаков совпадают с эталоном → `SKIP: identical`, текст
   функции не переписывается.
3. Любой признак отличается → **STOP**: печатается diff
   `pg_get_functiondef('app.fn_verify_ledger_complete()'::regprocedure)` против эталона
   и имя первого расхождения; `CREATE OR REPLACE`, `DROP FUNCTION` и «подбор»
   определения запрещены. Решение о приведении функции к эталону принимает Owner
   отдельным WO — миграция этого не делает.

Причина: на этой функции уже висят оба constraint-триггера (`trg_verify_ledger_complete_*`)
и, возможно, `trg_verify_ledger_balance_deferred`-цепочка `098`; молчаливая замена тела
на повторном прогоне изменила бы поведение уже работающего барьера.

#### 15.6.4 Stop-условия `098B`

- preflight 1–3 ≠ 0 (включая cross-tenant > 0): сначала отдельный WO по данным, не
  «починка» в миграции;
- runtime под `NOBYPASSRLS` видит строки чужого тенанта или проверка идёт по RLS-виду;
- любая попытка изменить `accounting.*` или выдать право (D-7);
- любое изменение числа записей без ног (22 → не 22);
- уже существует `fk_posting_legs_entry_tenant` с другим определением или
  `convalidated = false` после `VALIDATE`;
- исходный одностолбцовый FK не совпадает с baseline §15.6.5.1 (имя, `conkey`,
  `confkey`, `confrelid`, `confupdtype`, `confdeltype`, `confmatchtype`,
  `condeferrable`, `condeferred`, `convalidated`): это дрейф БД от canonical, а не
  предмет миграции;
- существующая `app.fn_verify_ledger_complete()` отличается от эталона §15.6.3.1
  (блок 3, случай 3);
- **FAIL до первого DDL:** отсутствует или повреждён эталон, его манифест
  (§15.6.3.1б) или baseline-артефакт (§15.6.5.1 п.4); baseline-артефакт принадлежит
  другой БД или другим oid объектов.

#### 15.6.5 Откат `098B` (явный и проверяемый)

##### 15.6.5.1 Baseline исходного одностолбцового FK (B8)

Откат восстанавливает **конкретное** ограничение, а не «похожий FK». Baseline снят с
canonical DDL `backend/migrations/ddl/canonical_schema_bootstrap.sql:1303`
(`ledger_entry_id UUID NOT NULL REFERENCES app.ledger_entries(ledger_entry_id) ON DELETE
RESTRICT`, inline-ограничение без `CONSTRAINT <name>`):

| Признак | Baseline | Откуда |
|---|---|---|
| `conname` | `posting_legs_ledger_entry_id_fkey` | имя по умолчанию PostgreSQL для inline `REFERENCES` на колонке `ledger_entry_id` |
| `contype` | `'f'` | — |
| `conkey` | ровно `(ledger_entry_id)` — **один** элемент | inline FK по одной колонке |
| `confrelid` | `'app.ledger_entries'::regclass` | — |
| `confkey` | ровно `(ledger_entry_id)` | PK родителя |
| `confupdtype` | `'a'` (NO ACTION, не задан в DDL) | default |
| `confdeltype` | `'r'` (RESTRICT) | `ON DELETE RESTRICT` |
| `confmatchtype` | `'s'` (SIMPLE) | default |
| `condeferrable` | `false` | не задан |
| `condeferred` | `false` | не задан |
| `convalidated` | `true` | таблица создана с проверенным ограничением |
| `conislocal` / `connoinherit` | `true` / `true` | — |

Порядок baseline-фиксации:

1. **При применении `098B`** блок 0 снимает фактические значения этих столбцов из
   `pg_constraint` и сравнивает с таблицей выше. Любое расхождение — STOP (дрейф БД от
   canonical), DDL не выполняется.
2. Тем же блоком 0 снимается `pg_get_constraintdef(oid, true)` и пишется в артефакт
   `ops/p0b/098B_fk_baseline.<system_identifier>.<database_oid>.txt`; текст, который
   возвращает `pg_get_constraintdef`, **не** хардкодится в миграции. Артефакт — не просто
   строка определения, а самодостаточная запись с идентификацией объекта (формат v1,
   UTF-8, LF, ключ `: значение`, порядок фиксирован):

   ```
   # 098B-fk-baseline v1
   artifact_version: 1
   captured_at_utc: <ISO-8601 Z>
   captured_by_role: <current_user>
   server_version: <version()>
   system_identifier: <pg_control_system().system_identifier>
   database: <current_database()>
   database_oid: <pg_database.oid>
   schema: app
   schema_oid: <pg_namespace.oid>
   table: app.posting_legs
   table_oid: <pg_class.oid>
   parent_table: app.ledger_entries
   parent_table_oid: <pg_class.oid>
   constraint: posting_legs_ledger_entry_id_fkey
   constraint_oid_at_capture: <pg_constraint.oid>
   conkey_columns: ledger_entry_id
   confkey_columns: ledger_entry_id
   confrelid: app.ledger_entries
   confupdtype: a
   confdeltype: r
   confmatchtype: s
   condeferrable: false
   condeferred: false
   convalidated: true
   conislocal: true
   connoinherit: true
   constraintdef_normalized: <pg_get_constraintdef(oid, true), схлопнутые \s+ → ' ', обрезанный>
   body_sha256: <sha256 всех строк выше, ровно в этом порядке, байты UTF-8 с LF>
   ```

   Идентичность БД — тройка `system_identifier` + `database_oid` + `table_oid` (плюс
   `schema_oid` и `parent_table_oid`); `constraint_oid_at_capture` — только для
   трассировки, при откате не сравнивается (у пересозданного ограничения другой oid).
   Имя файла содержит обе первые компоненты, поэтому артефакт другой БД не подставляется
   молча.

3. Артефакт запечатан: `body_sha256` пересчитывается при каждом чтении; необязательных
   полей нет. Повторный прогон блока 0 артефакт не перезаписывает: совпало содержимое —
   `SKIP: baseline artifact present`, отличается — STOP (дрейф или подмена между
   прогонами), ничего не перезаписывается.

3a. Артефакт создаётся **вне транзакции и до DDL**: блок 0 пишет файл атомарно
   (`*.tmp` в том же каталоге, `fsync`, `rename`), ставит режим `0444`, затем и только
   затем начинает блок 1. Путь фиксирован — `ops/p0b/`, каталог не читается и не
   пишется ни `runtime`-ролью PostgreSQL, ни миграцией (никаких `COPY … FROM`/
   `pg_read_file`); каталог монтируется на запись только на хосте применения. Путь,
   хеш `body_sha256` и `system_identifier`/`database_oid` попадают в лог применения.
   Прерванный прогон оставляет либо целый артефакт, либо ничего (`*.tmp` без
   `artifact_version` никогда не считается baseline и не читается шагом 4).

4. **При откате** шаг 4 требует этот артефакт и проверяет по порядку:
   `artifact_version = 1`; все ключи присутствуют; `body_sha256` сходится; `database_oid`
   и `system_identifier` равны текущим; `table_oid`, `schema_oid`, `parent_table_oid`
   равны текущим oid `app.posting_legs`, `app`, `app.ledger_entries`; атрибуты равны
   таблице выше. Отсутствие файла, отсутствие любого ключа, несовпадение `body_sha256` —
   **FAIL** (`artifact integrity`); несовпадение идентичности БД/объектов — **STOP**
   (`artifact from another database/object`). Оба случая прерывают откат до `DROP`-ов:
   восстанавливать нечего, определение неизвестно.

##### 15.6.5.2 Шаги отката

1. `DROP TRIGGER IF EXISTS trg_verify_ledger_complete_on_entry` и `…_on_leg`;
2. `DROP FUNCTION IF EXISTS app.fn_verify_ledger_complete()`;
3. `DROP CONSTRAINT fk_posting_legs_entry_tenant` — если существует и
   `pg_get_constraintdef` совпадает с ожидаемым; при другом определении — STOP. Если FK
   ещё нет (частичное применение) — шаг пропускается, а не падает;
4. восстановить одностолбцовый FK **строго по baseline §15.6.5.1**:
   - предусловие A: артефакт `098B_fk_baseline.<system_identifier>.<database_oid>.txt`
     найден для **текущей** БД; формат v1 цел (`artifact_version`, полный набор ключей,
     `body_sha256`), идентичность (`system_identifier`, `database_oid`, `schema_oid`,
     `table_oid`, `parent_table_oid`) совпадает, атрибуты равны таблице §15.6.5.1.
     Иначе FAIL/STOP по §15.6.5.1 п.4 — до любого `DROP`;
   - предусловие B: `count` cross-tenant ног = 0; иначе STOP (откат сделал бы порчу
     невидимой);
   - DDL: `ALTER TABLE app.posting_legs ADD CONSTRAINT <conname из baseline>
     FOREIGN KEY (ledger_entry_id) REFERENCES app.ledger_entries (ledger_entry_id)
     ON UPDATE NO ACTION ON DELETE RESTRICT NOT VALID`, затем `VALIDATE CONSTRAINT`;
     имя берётся из артефакта — если оно не `posting_legs_ledger_entry_id_fkey`, это
     уже расхождение с §15.6.5.1 и STOP на предусловии A;
   - проверка после: `conname`, `conkey`, `confrelid`, `confkey`, `confupdtype`,
     `confdeltype`, `confmatchtype`, `condeferrable`, `condeferred`, `convalidated`
     равны baseline, и `regexp_replace(pg_get_constraintdef(oid, true), '\s+', ' ', 'g')`
     побайтово равно нормализованной строке из артефакта. Расхождение — STOP с diff;
     автоматический подбор другого определения, повтор с другими флагами и «ручное
     исправление» запрещены;
5. `DROP CONSTRAINT IF EXISTS uq_ledger_entries_id_tenant`;
6. проверить: 22 записи без ног = 22, 0 cross-tenant, `trg_verify_ledger_balance_deferred`
   на месте, тело функции 7 из `098` не изменилось.

Откат обязан работать на **частично применённом** `098B` (объект 1 есть, 2 нет и т. п.):
каждый шаг — `IF EXISTS` по каталогу. Шаг 4 исполняется только если baseline-артефакт
есть, а исходного FK нет; если исходный FK на месте и равен baseline — шаг 4
пропускается (`SKIP: baseline present`). После отката — контрольная проверка, что ни
`uq_ledger_entries_id_tenant`, ни `fk_posting_legs_entry_tenant`, ни оба триггера, ни
`fn_verify_ledger_complete` не остались, а одностолбцовый FK совпадает с baseline;
отдельные прогоны acceptance (§15.6.6 п.5, 5a) фиксируют полное и частичное состояние.

`DROP TABLE`, `DROP SCHEMA`, `CASCADE` и правка данных запрещены. Откат `098B` не
затрагивает объекты `098`/`099`/`100`/`101` и `accounting`.

#### 15.6.6 Acceptance `098B`

1. Preflight §15.6.2 на чистой БД и на копии основной — PASS; счётчики 1–3 = 0;
   **статические** RLS-проверки PASS; поведенческая RLS-проба — PASS после `101`
   (до него строка `RLS probe: DEFERRED to acceptance`; DEFERRED не PASS и переносится
   в итоговую приёмку, но `098B` не блокирует — B9).
2. A26b-2-L (`23503`), A26c (FK — несущая конструкция), A26e–A26h — зелёные (§14.1);
   A26i (проводка собрана в транзакции до `COMMIT`) — commit успешен; A26j–A26n
   (неизменяемость после фиксации и перенос ноги) — `42501`/`23514` по таблице §14.1.
3. `convalidated = true`, `confdeltype = 'r'`, `conkey = (ledger_entry_id, tenant_id)`,
   `confkey` = те же колонки родителя, `confmatchtype = 's'`, `condeferrable = false`;
   оба constraint-триггера `DEFERRABLE INITIALLY DEFERRED`; `fn_verify_ledger_complete`
   — `SECURITY INVOKER`, `proacl` без `PUBLIC`.
4. Повторный прогон `098B` — `changed: false`; блок 3 печатает `SKIP: identical`;
   `099` после него проходит гейт блока 0, `099` на БД без `098B` — STOP.
5. **Rollback на полном состоянии:** `098B` применён, затем §15.6.5 на копии —
   состояние «до 2-L»: `uq`, составной FK, оба триггера и функция отсутствуют,
   одностолбцовый FK восстановлен и **совпадает с baseline §15.6.5.1 по всем 10
   признакам** и по нормализованному `pg_get_constraintdef` из артефакта; 22 → 22;
   `098`-объекты не тронуты.
5a. **Rollback на частичном состоянии:** (i) `098B`, прерванный между блоками 1 и 2
   (есть `uq`, нет FK) — повторное применение проходит без ошибок, затем откат удаляет
   только существующие объекты; (ii) `098B`, прерванный между блоками 2 и 3 (есть `uq`
   и составной FK, нет триггеров и функции) — откат снимает составной FK, восстанавливает
   baseline-FK, `uq` удаляется; (iii) `098B`, прерванный после блока 3 (есть всё, кроме
   снятия `NOT VALID`) — откат снимает триггеры, функцию и FK. Во всех трёх: каталог
   чистый, baseline-FK на месте и равен эталону, 22 → 22.
5b. **Rollback обязан отказать, а не «подобрать» определение (B8).** Три негативных
   прогона на копиях: (i) baseline-артефакт отсутствует → шаг 4 `STOP: baseline artifact
   missing`, одностолбцовый FK не создаётся; (ii) атрибуты артефакта подменены
   (`confdeltype='a'` или `condeferrable=true`) → `STOP: baseline mismatch`, diff
   атрибутов в лог; (iii) после восстановления `pg_get_constraintdef` не равен
   артефакту (например, добавлен `ON UPDATE CASCADE`) → `STOP: restored FK differs`,
   повтор с другим определением запрещён. Ни в одном прогоне откат не завершается
   «успехом с похожим FK».
5c. **Несовпадающая функция → STOP, не `CREATE OR REPLACE` (B10).** На копии с `098B`
   подменить тело `app.fn_verify_ledger_complete()` (или `prosecdef`, или `proconfig`),
   затем повторно прогнать `098B`: блок 3 завершается `STOP` с diff
   `pg_get_functiondef` против эталона §15.6.3.1, `xmin`/`prosrc` функции до и после
   совпадают, триггеры не пересоздаются, остальные блоки не выполняются. Контроль:
   `pg_proc.xmin` и sha256 `prosrc` до прогона = после прогона.
6. Четыре негативных preflight-прогона (P1–P4, §15.5 п.6): каждый — именованный отказ и
   полный откат транзакции; состояние после отказа совпадает с состоянием до прогона.
6a. **Артефакт baseline от другой БД (п.1).** Четыре прогона на копиях: (i) файл
   `098B_fk_baseline.<…>.txt` от другой БД (другой `system_identifier`/`database_oid`) →
   STOP `artifact from another database/object`, ни одного `DROP` не выполнено;
   (ii) `table_oid`/`schema_oid`/`parent_table_oid` не совпадают (пересозданная
   таблица) → STOP; (iii) удалён обязательный ключ (например, `convalidated`) или
   подменён `body_sha256` → FAIL `artifact integrity`; (iv) файла нет → FAIL, откат
   прерывается **до** удаления триггеров и функции (§15.6.5.1 п.4 — порядок проверок
   раньше `DROP`). Во всех случаях каталог и данные после прогона = до прогона.
6b. **Эталон и манифест неизменяемы (п.3).** (i) подменён байт в
   `098B_fn_verify_ledger_complete.body.sql` без правки манифеста → `sha256` не сходится
   → FAIL `reference artifact integrity`, DDL не выполняется; (ii) удалён манифест →
   FAIL; (iii) `schema_version`/`fingerprint_impl` изменены на неизвестные → FAIL;
   (iv) CRLF в эталоне → FAIL; (v) правка файла **вместе** с манифестом — тест
   пересчёта хешей зелёный, но изменение видно в diff ревью; (vi) `098B` не создаёт и не
   перезаписывает файлы в `backend/`/`ops/`, кроме baseline-артефакта.
6c. **Границы токенизации (п.2).** Набор входов/выходов `fn_body_fingerprint/v1`
   прогоняется как unit-тест и как прогон `098B` на копиях:
   | Вход | Ожидание |
   |---|---|
   | `'0 = 0'` → `'0=0'` внутри литерала | STOP (сигнатуры разные) |
   | добавлен/удалён комментарий `-- …` вне литерала | `SKIP: identical (comments differ)` |
   | `/* a /* nested */ b */` вне литерала | комментарий распознан целиком, тело эквивалентно эталону |
   | `$$ … $body$ … $$` | внутренний `$body$` — часть литерала, тело эквивалентно |
   | `$body$` → `$q$` при том же содержимом | `SKIP: identical (quoting differs)` |
   | `'it''s'` vs `'it'' s'` | STOP |
   | `E'\\n'` vs `E'\n'` | STOP (литерал verbatim) |
   | переформатирование пробелов/отступов вне литералов | `SKIP: identical` |
   | `"MyCol"` vs `mycol` | STOP (quoted-идентификатор чувствителен к регистру) |
   | `MyCol` vs `mycol` без кавычек | `SKIP: identical` (фолдинг PostgreSQL) |
   Сравнение не вызывает `pg_get_functiondef`; подмена его вывода (другая версия сервера)
   на вердикт не влияет — проверяется отдельным прогоном с `SET`-строкой в определении.
7. Переход к фазе 3 — только после 1–6c и 6, всей цепочки `098 → 098B → 099 → 100 → 101`
   и отдельного подтверждения Owner. Граница проверяемости: до применения `098B`
   требования §15.6.3 — спецификация, а не измерение; фактические `pg_constraint`,
   `pg_trigger` и `pg_proc` снимаются на копии БД в ходе этого же acceptance.
8. `amount NUMERIC(15,2) CHECK (amount > 0)` (`canonical_schema_bootstrap.sql:1307`)
   отсекает нулевую ногу на `INSERT`; поэтому «`debit = credit = 0`» проверяется на
   проводке без ног (A26e), а не подстановкой нулевых сумм (A26g фиксирует `23514`
   от CHECK).

---

## 16. Реестр объектов accounting (B1) и решение D-7

### 16.1 Решение D-7 (APPROVED 2026-12-06, §8.2)

`accounting` — целевая схема, но **вне фазы 2**; полный DDL выносится в отдельный
`WO_ACCOUNTING_TARGET_DDL.md`. Причины (измерено):

1. В целевой цепочке (`canonical_schema_bootstrap.sql` + `090`…`097`) схемы `accounting`
   нет вовсе: ни одного `CREATE` accounting-объекта в canonical DDL.
2. В репозитории существует один файл DDL — `backend/accounting/ddl/accounting_full_schema.sql`
   (9 таблиц), который, по ADR-055/058, **не применяется** к canonical: он ссылается на
   `public.companies`, которых в целевой модели нет как владельца учёта.
3. В основной БД (oid 68042) — 38 отношений `accounting.*`, из которых 25 не имеют DDL
   в репозитории вообще, а 3 отмечены в Target Schema как retire.
4. Ни у одной таблицы `accounting.*` в основной БД **нет `tenant_id`**, RLS включён
   **нигде**, `entity_id` есть только у `reconciliation_explanation`.
5. Target Schema описывает 36 логических таблиц + 3 view; пересечение трёх источников
   (canonical / legacy DDL / основная БД) не совпадает ни в одну сторону.

Выдавать runtime права на такую схему — значит выдавать права на объекты без
tenant-дискриминатора и без RLS. Поэтому: `098`–`101` не создают accounting-объектов
и не выдают на них прав, default ACL не трогают, а модель Entity (`accounting_entity`,
`entity_access`, `require_entity_scope`, политики) переезжает в отдельный
`WO_ACCOUNTING_TARGET_DDL.md` целиком, вместе с доказательством изоляции Entity
(A13–A18). 38 legacy-отношений остаются как есть; 22 проводки без ног — диагностика
(F-9), не предмет миграции.

Сохранённые решения не отменяются: D-3 (модель P-C), D-5.1(a) (INVOKER для баланса),
AS-1 (GUC не граница доверия), AS-2 (`*_accounting` — следующий WO), D-4 (transitional
без `CRUD по факту`).

### 16.2 Реестр: где создаётся каждый объект

Обозначения: **repo** — DDL есть в репозитории; **DB** — существует в основной БД;
**target** — есть в `TARGET_SCHEMA.md` §5; «098/101» — права в фазе 2 (всегда `NONE`).

| Объект | Target | DDL в репозитории | В основной БД | `tenant_id`/`entity_id` в БД | 098 | 101 | Где создаётся |
|---|---|---|---|---|---|---|---|
| `accounting_entity` | new | **нет** | нет | — | нет | `NONE` | WO_ACCOUNTING_TARGET_DDL.md (новый объект) |
| `entity_access` | new | **нет** | нет | — | нет | `NONE` | WO_ACCOUNTING_TARGET_DDL.md (новый объект) |
| `obligation` | move-in | **нет** (источник — `public.obligations`, canonical:1204+) | нет | — | нет | `NONE` | WO_ACCOUNTING_TARGET_DDL.md (перенос из `public.obligations`) |
| `accounting_batch` | keep | `accounting_full_schema.sql` | да | нет | нет | `NONE` | legacy-файл (не применяется к canonical) |
| `accounting_event` | keep | `accounting_full_schema.sql` | да (partitioned) | нет | нет | `NONE` | legacy-файл |
| `accounting_decision` | keep | `accounting_full_schema.sql` | да | нет | нет | `NONE` | legacy-файл |
| `decision_explanation` | keep | `accounting_full_schema.sql` | да | нет | нет | `NONE` | legacy-файл |
| `event_document` | keep | `accounting_full_schema.sql` | да | нет | нет | `NONE` | legacy-файл |
| `event_transaction` | keep | `accounting_full_schema.sql` | да | нет | нет | `NONE` | legacy-файл |
| `recognition_snapshot` | keep | `accounting_full_schema.sql` | да | нет | нет | `NONE` | legacy-файл |
| `tax_period` | keep | `accounting_full_schema.sql` | да | нет | нет | `NONE` | legacy-файл |
| `tax_regime` | keep | `accounting_full_schema.sql` | да | нет | нет | `NONE` | legacy-файл |
| `approval_workflow`, `control_action`, `system_state`, `system_metrics_snapshot` | keep | **нет** | да | нет | нет | `NONE` | DDL отсутствует в репозитории → восстанавливается в WO_ACCOUNTING_TARGET_DDL.md из основной БД |
| `posting_batch`, `posting_decision_link` | keep | **нет** | да | нет | нет | `NONE` | то же |
| `reconciliation_run`, `reconciliation_item`, `reconciliation_match`, `reconciliation_gap` | keep | **нет** | да | нет | нет | `NONE` | то же |
| `reconciliation_explanation` | keep | **нет** | да | `entity_id` | нет | `NONE` | то же (единственная таблица с `entity_id`) |
| `report_template`, `report_template_version`, `report_draft`, `report_cell`, `submission_package`, `report_audit_finding`, `report_audit_result` | keep | **нет** | да | нет | нет | `NONE` | то же |
| `tax_assignment`, `tax_register`, `tax_register_entry`, `tax_explanation`, `tax_policy`, `tax_policy_version`, `tax_rule` | keep | **нет** | да | нет | нет | `NONE` | то же |
| `ledger_entry`, `ledger_line`, `chart_of_accounts` | **retire** | **нет** | да | нет | нет | `NONE` | выводятся из эксплуатации в WO_ACCOUNTING_TARGET_DDL.md |
| `execution_budget_reservation` | **нет в Target** | `P0_RUNTIME_IDENTITY.sql:72` | да | нет | нет | `NONE` | см. §16.4, F-11 |
| `v_ledger_entry`, `v_posting_leg`, `v_entity_balance` | view | **нет** | нет | — | нет | `NONE` | WO_ACCOUNTING_TARGET_DDL.md; сегодня представлений в `accounting` нет (измерено 0) |

Итого: 38 отношений в основной БД = 34 целевых + 3 retire + 1 orphan; в репозитории есть
DDL только для 9 из 34; три целевых объекта (`accounting_entity`, `entity_access`,
`obligation`) не существуют нигде. Ни один из перечисленных объектов не создаётся в
фазе 2 и не получает прав в `101`.

### 16.3 Обязательный порядок для WO_ACCOUNTING_TARGET_DDL.md (accounting rebuild)

Для каждого объекта реестра — одна и та же цепочка, без пропусков:

1. `CREATE` (или перенос) с `tenant_id NOT NULL` **или** `entity_id NOT NULL`;
2. `constraints`: PK, FK (`ON DELETE RESTRICT` по умолчанию), `NOT NULL`, `CHECK`,
   уникальные бизнес-ключи, `created_at`/`updated_at`;
3. `indexes`: составные под реальные запросы + индексы под FK; на больших — `CONCURRENTLY`;
4. `RLS`: `ENABLE` + `FORCE`, `USING` **и** `WITH CHECK`, по `entity_id`/`tenant_id`;
5. `grants`: только после 1-4, с обоснованием из кода (как §11.2), все `GRANT` — в одном
   ACL-файле;
6. `tests`: cross-entity чтение (A13), `entity_id` без скоупа (A14), изоляция через
   `JOIN`/view/функцию, `BYPASSRLS`‑исключения (§10.7).

Право не выдаётся, если объект не создан в том же WO: это правило B1, и оно же —
условие повторного утверждения.

### 16.4 Найденные расхождения (F-9 — этап 2-L; F-10…F-12 — WO_ACCOUNTING_TARGET_DDL.md)

- **F-9 — REJECT, запрещено (APPROVED-вердикт 2026-12-06, §8.2)**: инвариант «у
  проводки есть ноги» не проверяется — триггер срабатывает только на `INSERT` ног,
  поэтому запись без ног проходит. В основной БД **22 записи и 0 ног**. Решение:
  отложенный `CONSTRAINT TRIGGER` на `ledger_entries` (`AFTER INSERT`) и на
  `posting_legs` (`AFTER INSERT OR UPDATE`), проверяющий на `COMMIT`: ≥2 ноги, дебет и
  кредит присутствуют, `sum(debit) = sum(credit) > 0`, набор полон и запись видима
  ровно один раз (§10.4.3). Создание родителя и ног одной транзакцией разрешено.
  22 существующие записи **не исправляются** миграцией и остаются диагностикой
  (22 → 22). Реализация — этап 2-L (`098B`, §15.6), отдельное согласование; в фазу 2
  не входит. Пока 2-L не выполнен, A26c и A26e–A26h — BLOCKED, поэтому 2-L остаётся
  обязательным условием перехода к фазе 3, а не необязательным улучшением.
- **F-10**: арифметика Target Schema: 2 новых + 34 keep + 1 move-in = **37** таблиц,
  а заголовок §5 говорит «36». Реестр §16.2 фиксирует 37; расхождение — в документе,
  не в БД.
- **F-11**: `accounting.execution_budget_reservation` создаётся `P0_RUNTIME_IDENTITY.sql:72`,
  но отсутствует в списке Target Schema. Либо добавляется в Target, либо выводится —
  решение в WO_ACCOUNTING_TARGET_DDL.md.
- **F-12**: 25 из 34 целевых таблиц существуют только в основной БД, DDL в репозитории
  отсутствует. До восстановления DDL схема невоспроизводима из репозитория, и любой
  `DROP`/пересоздание `accounting` в основной БД необратим.

### 16.5 Судьба 38 legacy-отношений (B5)

Переход к целевой модели — **отдельный контролируемый этап**, не побочный эффект
`098`:

1. реестр §16.2 как исходная точка; для каждого из 25 объектов без DDL — `pg_dump -s`
   в артефакт до любых изменений;
2. перенос данных в целевые таблицы (или признание данных историческими и архивирование)
   — побатчево, с проверкой `count` до/после;
3. retire 3 таблиц (`ledger_entry`, `ledger_line`, `chart_of_accounts`) — только после
   переноса и только по решению Owner;
4. удаление legacy-объектов — отдельный файл, который падает, если объект изменился
   с момента снимка (`pg_dump` diff), и никогда не выполняется внутри `098`/`101`;
5. `DROP SCHEMA accounting CASCADE` не применяется ни на одном шаге.
