---
title: "P0.6-F contract — outbox cross-tenant access, soft-delete и одноразовая БД приёмки"
status: Accepted
date: 2026-11-30
author: RealtorOS Architecture
context: §7.1 независимого review подтверждён Owner; пункты 3 и 4 work order требовали уточнения (CO-5/CO-6, CO-4).
based_on:
  - docs/implementation/P0.6/FINAL_REACCEPTANCE/P0_6_F_CORRECTION_WORK_ORDER_20261130.md
  - backend/migrations/ddl/canonical_schema_bootstrap.sql
  - backend/migrations/ddl/090_outbox_definer_role.sql
  - backend/platform/database/postgres_publisher.py
supersedes: —
extends: P0.6-F correction work order
base_commit: 1dd9fe8
---

# ADR-057: Договор приёмки P0.6-F — outbox, soft-delete, одноразовая БД

> **Статус: Accepted (2026-11-30).** Реализация — CO-1…CO-6; evidence — fingerprint и counts
> одноразовой БД (см. §4).

## 1. Контекст

§7.1 отчёта независимого review содержит пять требований; work order их покрывал неравномерно.
Три вопроса требуют явного решения, потому что допускают два разных исхода, и один из них
запрещён (DDL/RLS freeze):

1. **Outbox.** Canonical DDL уже содержит межтенантный путь: RESTRICTIVE `tenant_isolation_hard`
   плюс `SECURITY DEFINER` функции `outbox.claim_batch` / `outbox.mark_published`, принадлежащие
   роли `outbox_definer` (`NOLOGIN NOINHERIT BYPASSRLS`), и permissive-политика
   `outbox_definer_cross_tenant_access`, создаваемая только на схему `outbox`
   (`canonical_schema_bootstrap.sql`, Step 11 ~:2693; `090_outbox_definer_role.sql`).
   Воркер (`backend/platform/database/postgres_publisher.py:63-67`) вызывает `outbox.claim_batch()`,
   а `mark_failed` связывает tenant через `app.bind_session(..., 'WORKER')` и падает явно при
   невидимой строке.
2. **Soft-delete.** DDL моделирует удаление через `deleted_at`, поверх — RESTRICTIVE
   `tenant_read_not_deleted` (bootstrap ~:2640-2648); запись `deleted_at` под runtime-ролью
   отвергается (42501), чтение скрывает строки.
3. **Одноразовая БД.** `accounting_full_schema.sql` не накладывается на canonical bootstrap
   (`ERROR at :206`, exit 3), а часть `tests/integration` (например `test_real_import.py:29`)
   требует `accounting.accounting_event`.

Контейнерный уровень:

```mermaid
flowchart LR
  api[API: app role, RLS FORCE] --> deals[(app.deals)]
  api --> outbox[(outbox.outbox_events)]
  worker[Publisher] -->|SECURITY DEFINER| cb[outbox.claim_batch]
  cb -->|owner: outbox_definer BYPASSRLS| outbox
  worker -->|bind_session WORKER + tenant predicate| outbox
  accept[Acceptance] -->|bootstrap only| ddb[(disposable DB)]
```

## 2. Решение

- **D1. Outbox — только definer-путь.** Межтенантное потребление разрешено исключительно через
  `outbox.claim_batch`/`mark_published`; воркер не выполняет межтенантный DML под request-path
  ролью. Ослабление `tenant_isolation_hard`, изменение FORCE RLS, роли `outbox_definer` или её
  грантов — DDL-изменение: работа останавливается и эскалируется Owner (ветвь B).
- **D2. Окружение приёмки провижинит definer-путь.** `090_outbox_definer_role.sql` применяется до
  прогонов; без роли `outbox_definer` результат приёмки недействителен (измерено: на локальном
  кластере роль отсутствует, `realtoros_rls` — `rolbypassrls = f`).
- **D3. Soft-delete — контракт теста к DDL, не наоборот.** Тест утверждает canonical `deleted_at`
  (производный `is_deleted` — `backend/domains/shared/models.py:68`); DDL под тест не меняется,
  permissive-политика ради зелёного не добавляется.
- **D4. Одноразовая БД приёмки = canonical bootstrap (+090).** `accounting` не подключается:
  она вне namespace-каталога и её DDL несовместим с canonical. Тесты, требующие `accounting.*`,
  не входят в scope P0.6-F и исключаются явным `--ignore`.
- **D5. Приёмка фиксируется числами.** Interpreter, команды, fingerprint и counts для каждой из
  двух БД-процедур — часть результата; «проходит локально» без них не считается доказательством.
- **D6. Scope.** Обязательны пять пунктов §7.1 и CO-2 (авторизован отдельно); IR-08…IR-12 — только
  по отдельному решению Owner.

## 3. Альтернативы

| Вариант | Почему отклонён |
|---|---|
| Дать publisher роль с BYPASSRLS напрямую | Расширяет blast radius: обход RLS на всех таблицах вместо двух функций; противоречит C04 §8/§10 |
| Ослабить `tenant_isolation_hard` до permissive для воркера | Открывает межтенантное чтение для всех ролей; прямое нарушение freeze |
| Завести `is_deleted` колонку под тест | Меняет canonical DDL ради теста; `deleted_at` уже достаточен |
| Собрать БД из bootstrap + accounting | Измерено: `accounting_full_schema.sql` падает на canonical (`:206`); совместная схема не существует |
| Оставить fingerprint «на словах» | Не воспроизводимо; IR-02 закрывается только точными числами |

## 4. Последствия

Измерено 2026-11-30 (PostgreSQL 18.6, `.venv/bin/python3` = Python 3.14.4, pytest 9.2.0):
bootstrap `EXIT=0`, 0 `ERROR`, 108 таблиц, 190 политик; fingerprint
`pg_dump --schema-only --no-owner --no-privileges | sha256sum` =
`60b6943bd2ebd17afbc90674d063bcd3301747b618c5019dd92d9af2c5193382`.

- Отказ definer-функции или отсутствие роли → воркер fail-closed, события остаются `PENDING`,
  `mark_failed` даёт явную ошибку вместо тихого no-op.
- Смена bootstrap меняет fingerprint → CO-6 обязан сравнивать с baseline, а не «примерно».
- `accounting`-тесты остаются красными до P1; это известное состояние, не регрессия P0.6-F.
- Статусы не меняются: `P0.6-F = FAIL / BLOCKED`, `blk-p06f-ir-01-login-tid = OPEN / CRITICAL`,
  `P1 Accounting = INACTIVE`.

## 5. Риски и фазы

Риск №1 — login не выдаёт tid (D1-предусловие всей приёмки): проверяется первым, CO-1 до CO-3/CO-6.
Далее: CO-2 → CO-3 → CO-4 (ветвь A) → CO-5/CO-6 (одноразовая БД, оба режима) → независимый review.
Откат любого шага — revert коммита; DDL и политики не меняются, поэтому откат данных не требуется.
