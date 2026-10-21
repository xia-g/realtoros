# MCP Project-Memory — Evidence Contract (`project_context`)

**Дата:** 2026-10-12
**Статус:** Актуально (P0-C.2 / P0-C.2 SLICE 3A / P0-C.3)
**Область:** локальная MCP project-memory (`mcp/server/`), не production-инфраструктура.

---

## 1. Назначение

Ответ `project_context` (MCP-инструмент, реализация —
`mcp/server/tools/project_tools.py::project_context`; обёртка —
`mcp/server/main.py`) сохраняет прежние ключи и **аддитивно** добавляет два
независимых сигнала:

| Ключ | Модуль | Что означает |
|---|---|---|
| `reachability` | `mcp/server/reachability.py` | Статическая регистрация FastAPI-роутеров |
| `test_evidence` | `mcp/server/test_evidence.py` | Доказательство выполнения тестов |

Прежние ключи (`vision`, `architecture`, `entities`, `roadmap`, `status`,
`rules`, `skills`) **не переименованы и не удалены**. Новый `@mcp.tool` не
добавлялся — инвентаризация остаётся **26 инструментов**.

---

## 2. `test_evidence` — состояния результата

`test_evidence_summary()` / `assess_test_evidence()` в
`mcp/server/test_evidence.py` возвращают одно из:

| Состояние | Условие |
|---|---|
| `PASSED` | Все отображённые кейсы `passed` в свежем, полном, привязанном к текущему source артефакте |
| `FAILED` | Есть подтверждённый `failure`/`error` среди отображённых кейсов |
| `NOT_RUN` | Полный авторитетный прогон явно показывает, что кейсы пути не выполнялись (только при объявленном полном scope) |
| `UNKNOWN` | Всё прочее: нет/устаревшие/неполные/несогласованные/неотобразимые доказательства |

**Ключевой принцип:** отсутствие или недостоверность доказательств **не
означает PASS**. В любом сомнительном случае результат — `UNKNOWN`, а не
оптимистичная оценка. `PASSED` **никогда** не выводится из наличия
тест-файла, имени файла, документации или успехов других тестов.

---

## 3. Локальный runner и артефакты

Runner: `scripts/run_mcp_tests.sh` (scope — **только** `tests/mcp/`).

Генерируемые артефакты:

- `.hermes/test-results/junit.xml` — JUnit XML от pytest (`--junitxml`).
- `.hermes/test-results/junit.meta.json` — sidecar метаданных выполнения.

Sidecar содержит: `schema`, `scope`, `started_at`, `finished_at`, `status`,
`exit_code`, `git_head`, `source_fingerprint`, `source_fingerprint_scope`,
`report_present`, `report_fingerprint`.

Метаданные пишутся **после** завершения pytest и генерации отчёта (временный
файл → `mv`). Runner **сохраняет реальный exit-код** pytest (`exit "$RC"`).
Прерванный/пустой прогон (`RC=5`) помечается `status=no_tests_collected`,
а не `completed`.

---

## 4. Условия принятия результата

Для результата, отличного от `UNKNOWN`, `assess_test_evidence()`
(при `require_provenance=True`, по умолчанию) требует **все** условия:

1. Канонический JUnit существует и парсится как JUnit XML.
2. Sidecar существует и парсится как JSON-объект; его `report_fingerprint`
   совпадает с `sha256(junit.xml)`.
3. `status == "completed"`.
4. `exit_code` согласован с отчётом: `0` ⟺ нет failures/errors;
   `≠0` ⟺ failures/errors присутствуют.
5. `source_fingerprint` совпадает с **текущим** fingerprint (см. §5).
6. Timestamp валиден и не старше `MAX_AGE` (24 часа).
7. В отчёте нет collection error.
8. Объявленный `scope` покрывает запрошенный путь.
9. Отображённые кейсы присутствуют и однозначны (не только `skipped`).

**Ручной JUnit XML по каноническому пути НЕ авторитетен**: без валидного
sidecar результат — `UNKNOWN`. Настоящий документ **не обещает** защиты
sidecar от намеренной подделки — проверяются согласованность и свежесть, а не
криптографическая аттестация источника.

---

## 5. Ограничение текущего source fingerprint (важно)

`compute_source_fingerprint()` (`mcp/server/test_evidence.py`) и
соответствующий блок в `scripts/run_mcp_tests.sh` вычисляют
sha256 по сортированному списку `(relpath, sha256(content))`.

**Fingerprint охватывает ТОЛЬКО `mcp/server/**/*.py`** (константа
`SOURCE_ROOT = ROOT / "mcp" / "server"`; в sidecar —
`source_fingerprint_scope: "mcp/server/**/*.py"`).

**Исключено из fingerprint:**

- `tests/mcp/**` — изменение тестов **само по себе** артефакт не инвалидирует.
- `backend/**` и любые прочие пути — также не охвачены.

Следствие: изменение только тестов (или только `backend/`) **не** сбрасывает
ранее сгенерированный артефакт на `UNKNOWN`. Это узкое, осознанное ограничение;
расширение fingerprint — предмет отдельного решения (см. §8).

Изменение любого файла под `mcp/server/` **инвалидирует** артефакт
(`source fingerprint mismatch` → `UNKNOWN`).

---

## 6. Что этот сигнал НЕ подтверждает

`test_evidence` — это **локальное доказательство выполнения тестов**, а не:

- CI-аттестация (CI в репозитории отсутствует);
- подтверждение runtime-доступности API;
- production-readiness;
- гарантия, что ручной артефакт был создан именно данным runner'ом
  (проверяется согласованность и свежесть, а не авторство).

---

## 7. `reachability` — статическая регистрация, не runtime

`mcp/server/reachability.py::assess_router_reachability` / 
`router_reachability_summary` определяют, включает ли **статическая** цепочка
регистрации (`backend/api/router.py` → `backend/main.py`) соответствующий
APIRouter:

- `REACHABLE` — статическое свидетельство связывает router модуля с
  поддерживаемой цепочкой регистрации.
- `UNREACHABLE` — модуль определяет APIRouter, scope полностью прочитан,
  путь регистрации не найден.
- `UNKNOWN` — dynamic/conditional регистрация, нечитаемый источник, модуль не
  распознан, либо негативное доказательство несостоятельно.

`REACHABLE` подтверждает **только статическую регистрацию** и **не**
подтверждает доступность endpoint во время выполнения: процесс может не
запуститься, маршрут может вернуть 404 и т.п.

---

## 8. Открытые вопросы для будущего решения

- **Расширять ли fingerprint на `tests/mcp/**` и/или `backend/**`**, чтобы
  изменения тестов/back-end тоже инвалидировали артефакт. Сейчас — нет (§5).
- `NOT_RUN` недостижим без отчёта с явным полным scope (`scope_nodeids`);
  runner его пока не пишет.
- Артефакты `.hermes/test-results/` — untracked (`.hermes/` нет в
  `.gitignore`); добавление в `.gitignore` требует отдельного одобрения.

---

## 9. Замечание о счётчиках `120` и `144`

При прогоне `scripts/run_mcp_tests.sh` pytest выводит
`120 passed ... 24 subtests passed`. В `junit.xml`:

- атрибут `<testsuite tests="144">` — суммарный счётчик pytest,
  **включающий 24 subtests** (120 + 24 = 144);
- число элементов `<testcase>` — **ровно 120** (совпадает с `120 passed`).

Это **не расхождение и не ошибка**: `tests="144"` и число `<testcase>=120`
описывают разные метрики (with/without subtests). Оба значения согласованы с
единственным исполнением, зафиксированным в sidecar.

---

## 10. Branch B closeout — C1 reader + writer/step integration (2026-10-19)

**Статус:** реализовано и проверено на уровне unit/SQLite-harness плюс ранее
выполненного PG-gate. Runtime-гейты (live API, Agent Memory Loop) — NOT VERIFIED.

### 10.1 Коммиты

| SHA | Содержание |
|---|---|
| `c61b5db` | C1 reader separation: `get_by_id`, `get_by_document_id`, JSON-нормализация `_to_record`; I15 (SELECT-only) сохранён. Согласованная коллегиальная работа Branch B C1, закоммичена оператором по approved reconciliation plan. |
| `c4c8363` | Branch B writer/step integration: `PostgreSQLKnowledgeRevisionWriter` (new, 180), `knowledge_step.py` hunks 1–3, `test_knowledge_step_writer_integration.py` (new, 295). Зависит от `c61b5db` (`get_by_document_id`). |

**Зафиксированное отклонение:** Commit `c61b5db` содержит один неиспользуемый
импорт `from sqlalchemy import text` (след от удалённого `save()`; в reader не
используется, I15 не нарушает). Решение — оставить без history rewrite
(вариант A: риск amend/reset для коллегиальной работы выше пользы одной строки).

### 10.2 Разделение ответственностей

- **Reader** (`postgresql_knowledge_revision_repository.py`): SELECT-only —
  `list_for_entity`, `get_by_id`, `get_by_document_id`; `save()` отсутствует (I15).
- **Writer** (`postgresql_knowledge_revision_writer.py`): upsert
  (`ON CONFLICT (revision_id)`), нормализация aware→naive UTC для TIMESTAMP
  контракта asyncpg; **не** коммитит и **не** откатывает.
- **Pipeline step** (`knowledge_step.py`): владеет сессией
  (`async_session_factory`) и транзакцией (`session.commit()` после
  `writer.save`); чтения — через reader (flat projection, `revision_number` int).

### 10.3 Тестовые доказательства (post-commit, 2026-10-19)

| Проверка | Окружение | Результат |
|---|---|---|
| Knowledge suite (полный) | `venv/` (service venv: jose, psycopg2) | **190 passed**, 46 warnings, exit 0 |
| Knowledge suite | `.venv` | 2 collection errors — `ModuleNotFoundError: jose` (test_knowledge_api.py, test_knowledge_revision_repository.py) |
| Knowledge suite без 2 env-блокированных модулей | `.venv` | **148 passed**, 37 warnings, exit 0 (148+42=190) |
| MCP suite | `.venv` | **4 failed, 140 passed, 14 skipped**, 24 subtests → PARTIAL |
| PG-gate (writer/reader) | авторизованный локальный dev target | 10/10 PASS + 7/7 tz (выполнен ранее; код writer/step не менялся) |

4 известных MCP-падения — untracked коллегиальный
`tests/mcp/test_truthfulness_slice_1.py`: стабит `mem.CONFIG_DIR/TEST_DIR`, а
`search_docs_detailed` итерирует `DOCS_DIR` (`mcp/server/memory.py:5,49`).
Полный MCP PASS не заявляется.

### 10.4 Tool surface

28 `@mcp.tool` деклараций в worktree `mcp/server/main.py`; inventory-аудит
(`tests/mcp/test_tool_inventory.py`) собирает только синхронные
`ast.FunctionDef` (EXPECTED = 26), поэтому async-добавления им не покрываются —
**runtime-контракт не считать полностью подтверждённым**. Изменения tool surface
в коммиты `c61b5db`/`c4c8363` не входили.

### 10.5 Незакрытые гейты

- Live API HTTP/runtime path — NOT VERIFIED
- Agent Memory Loop end-to-end — NOT VERIFIED
- STG-08 (SLA overdue scan) — NOT VERIFIED, feature flags не включались
- P1 Event Propagation — BLOCKED / DESIGN NOT APPROVED
- `EVENT_PUBLISHER_ENABLED=0` сохранён; события не тронуты: 22 pending
  `document.ready`, 4 dead `deal.created`, 3 artifact-строки `knowledge_revisions`
  (`verify-kbstep-…`, rule 11 — требуют отдельного approval на удаление)

### 10.6 Worktree после коммитов

92 записи (27 modified + 65 untracked). Вне коммитов сохранены: hunk 4
(`knowledge_step.py`), Branch A (4 deal-файла + тесты), MCP-28
(`mcp/server/main.py`), коллегиальные untracked-файлы; `stash@{0}` не тронут.

---

## 11. Runtime gates A/B closeout — API restart + stdio live binding (2026-10-19)

**Статус:** Gate A — PASS функционально (с документированным отклонением);
Gate B — PASS через живой Hermes session-binding. MCP production-ready НЕ объявляется.

### 11.1 Gate A — API restart

| Параметр | До | После |
|---|---|---|
| PID | 1610049 (start 15 окт 22:46:20) | **1846662** (start 19 окт 16:42:43) |
| `/health` / `/health/live` / `/health/ready` | 200 | **200 / 200 / 200**, `database=connected` |
| HTTP MCP registry | 34 | **34** (без изменений) |
| Traceback/ERROR нового PID | — | **0** |
| DB counters | 3 / 22 / 4 | **3 / 22 / 4** |
| `EVENT_PUBLISHER_ENABLED` | 0 | **0** |

**Отклонение:** критерий «startup journal содержит `Application startup complete`»
**не выполнен буквально** — строка отсутствует. Диагностика: в истории юнита
`grep -c` = 0, включая pre-restart запуск 15 окт, обслуживавший трафик 3.7 сут;
`backend/core/logging/config.py:79-80` в lifespan переводит `uvicorn.error` /
`uvicorn.access` в `WARNING`, а строка (uvicorn 0.51, `lifespan/on.py:62`)
логируется через `uvicorn.error` на INFO **после** возврата lifespan. Эквивалентные
свидетельства успешного старта: `Started server process [1846662]`, обслуживание
запросов (`request_completed`), readiness 200, `database=connected`.

**Предсуществующая особенность (не регрессия):** lifespan-проверка печатает
`DB: unavailable (invalid DSN: postgresql+asyncpg)` — идентично логу 15 окт;
рабочий `/health/ready` использует корректный драйвер.

### 11.2 Gate B — живой Hermes stdio binding

Пользователь выполнил `/reload-mcp` в текущей сессии.

| Факт | Значение |
|---|---|
| Старый stdio PID | 1843141 (start 15:48:57 — **до** фикса) |
| Новый stdio PID | **1847289** (start 16:53:15 — **после** mtime `run_mcp.py` 16:33:14) |
| Live toolset | **27** инструментов (26 sync + async `knowledge_revision`) |
| `knowledge_revision` в live binding | присутствует |
| Несуществующий ID (`gate-b-nonexistent-probe-20261019`) | корректный error envelope `{"error": "... not found", ...}` — без `ModuleNotFoundError` |
| Read-only вызов существующей записи | успешен: `revision_number=1`, `created_at="2026-10-17T12:00:00"` (naive UTC), `metadata` — **dict** (JSON-нормализация `_to_record` работает) |

### 11.3 Закрытый root cause

`run_mcp.py` строил `sys.path` как `[site-packages, repo_root, *rest]`, без
`repo_root/backend`; цепочка `repository → backend.application/__init__
→ organization_application_service:16 → compliance.application.commands`
требует `backend/` на path. Фикс (в worktree, **не закоммичен**): добавлен
`repo_root/backend` третьим элементом + дедупликация (10 insertions / 2 deletions).

### 11.4 Ограничения соблюдены

Рестарт API — единственная мутирующая операция (approved Gate A); pipeline/E2E,
миграции, INSERT/UPDATE/DELETE, cleanup — **не выполнялись**; только SELECT.
Код не редактировался в ходе runtime-гейтов; коммитов нет; HTTP MCP registry
не изменялся; Branch A / коллегиальные изменения / stash / индекс не тронуты.

### 11.5 Оставшиеся гейты

- Knowledge Step на живом API — **NOT VERIFIED** (pipeline не запускался)
- Agent Memory Loop E2E — **NOT VERIFIED**
- STG-08 — **NOT VERIFIED** (spec: `docs/epics/program-b/b5-business-automation/rollout-plan.md:301`)
- P1 Event Propagation — **BLOCKED / DESIGN NOT APPROVED**
- HTTP MCP `knowledge_revision` — **отсутствует**; dispatch в
  `backend/api/routes/mcp.py` синхронный (`result = tool_func(**params)` без
  `await`), поэтому async-тул потребует доработки dispatch, registry и bridge
- Git: HEAD `c4c8363`, коммита нет, индекс пуст

## 12. Phase 4B–4N closeout — HTTP/stdio parity, auth, policy (2026-10-19)

### 12.1 Final registry (STATIC/TEST VERIFIED)
- stdio: 27 tools (26 sync + async `knowledge_revision`).
- HTTP catalog: 44 unique names = 35 callable + 9 unavailable.
- HTTP callable names: 35 = 27 unique callables + 8 identity aliases.
- scopes: tenant 5 / mutating 3 / global-read 27; unclassified 0.
- Unavailable Phase 7 names stay unregistered and answer `-32601 Tool not implemented: <name>`.
- All 27 stdio names are exposed over HTTP; existing HTTP canonical names were not renamed.
- Memory tools extracted verbatim to `mcp/server/tools/memory_tools.py` (FastMCP-free); `main.py` keeps 27 `@mcp.tool` registrations as thin wrappers.

### 12.2 Security / dispatch (LIVE VERIFIED — Phase 4K, PID 1882473)
- Anonymous requests: 403 on `/`, `/tools/list`, `/health`, `/notifications`.
- Tenant-scoped tools: active membership + resource ownership; absent, `NULL`-owner and foreign resources answer identically `-32004 Resource not found`.
- Mutating tools over HTTP: active membership with role `admin` only (403 otherwise).
- Unknown/unclassified method -> `-32601`; malformed params -> `-32602`; unexpected exception -> generic `-32603` (no `str(e)`, params or `available_methods`).
- Tenant resolution: 0 memberships -> 403; 1 -> auto; >1 without `X-Organization-ID` -> 400; malformed header -> 400; foreign org -> 403.

### 12.3 Onboarding
- First admin membership exists (organization `c5b3428e-433a-4ec8-90b4-354829dbbd93`, role `admin`, active); test DB users reduced to 1; 6 documents reassigned to the admin; outbox 26 -> 27 (pending `org.member.created`); publisher remains 0.

### 12.4 Test evidence
- Service venv: 210 passed, 5 skipped (data-dependent deal-tool tests), 24 subtests.
- FastMCP venv (`.venv`): 27 memory-tools tests passed.
- Import proof: `44 35 44` in service venv, `fastmcp` not imported.

### 12.5 Live status
- LIVE VERIFIED (Phase 4K): auth, policy, ownership-denial, error hygiene on PID 1882473.
- LIVE NOT VERIFIED (Phase 4N): the running process predates the parity changes and still serves catalog 35; restart not authorized. Positive ownership (0 deals, 0 revisions) and admin mutation remain unverified.

### 12.6 Note on §11
- §11 statements "HTTP registry 34", "dispatch synchronous", "`knowledge_revision` absent over HTTP" are superseded by §12.

## 13. Phase 4P live parity + MCP exit gate (2026-10-19/20)

### 13.1 Live HTTP parity — VERIFIED (PID 1890113) — **SUPERSEDED / HISTORICAL**

> Records the runtime it observed (PID 1890113, catalog 44). It is **not** a statement about the current
> runtime; see §14.1 for the 2026-10-20 point-in-time observation.

- Restart: PID 1882473 -> 1890113, start 2026-10-19 23:58:10 MSK; single listener 0.0.0.0:8090; `/health/ready` 200 twice (6 s apart, database=connected).
- `GET /api/v1/mcp/tools/list` (admin JWT): total=44, implemented=35, unavailable=9, unique=44; live set matches the static registry.
- Memory tools (5): HTTP 200 with full envelope (`fact`, `source`, `source_type`, `classification`, `status`, `evidence`, `last_verified`, `verified_at`, `freshness`, `data`); `get_blocked_work`=UNKNOWN (no blocked tasks), others DOCUMENTED.
- Unavailable (9): 9/9 -> `-32601 Tool not implemented: <name>`, no `data`.
- Aliases: HTTP results identical to canonical names; static object identity (`is`) True for all 8 aliases.
- Auth: anonymous -> 403 on `/`, `/tools/list`, `/health`, `/notifications`; valid admin token -> 200.
- Errors: unknown -> `-32601` without `available_methods`/data; malformed -> `-32602`; random deal -> `-32004` without ID echo; foreign `X-Organization-ID` -> 403 `ORGANIZATION_MEMBERSHIP_FORBIDDEN`.
- DB baseline/after identical (users 1, members 1, deals 0, revisions 0, outbox 27, schedules 1, job_executions 1, obligations 0); alembic `060`.
- Scheduler: `apscheduler_started`; `automation_scheduler_runtime_configured scheduler_enabled=True leader_election_enabled=True execution_dispatch_enabled=False recovery_dispatch_enabled=False`; `reconciliation_completed` every 30 s with `added=0 updated=0 removed=0 rejected=0 skipped=0 active_total=0`; `event_publisher_disabled`.
- Git: HEAD `77e4f9db…`, index empty, stash intact; no files modified by verification.

### 13.2 Supersession of §12.5 (historical record preserved)
- §12.5 correctly recorded the state before the Phase 4P restart: Phase 4N was LIVE NOT VERIFIED while PID 1882473 served catalog 35.
- Phase 4P supersedes that status for the HTTP parity claim only: catalog 44 is now LIVE VERIFIED on PID 1890113. **SUPERSEDED / HISTORICAL** — that PID no longer serves the API; see §14.1.
- Phase 4K live evidence remains valid for the runtime it described (PID 1882473) and for the auth/policy/error-hygiene contracts.

### 13.3 Evidence scope
- stdio inventory 27 (26 sync + async `knowledge_revision`) is STATIC/TEST evidence only; the stdio process was not restarted in Phase 4P.
- Positive ownership (no deals/revisions), admin mutation (mutating tools not called), publisher-on and global read without membership remain UNVERIFIED live.

### 13.4 MCP Exit Gate

| Item | Evidence | Status | Blocking / deferrable | Safe next environment |
|---|---|---|---|---|
| HTTP authentication | 4/4 anonymous 403; admin token 200 (4P) | VERIFIED | — | — |
| Error hygiene | -32601/-32602/-32004; no str(e)/params/available_methods | VERIFIED | — | — |
| HTTP catalog/dispatch | 44/35/9 live; memory + aliases callable | VERIFIED | — | — |
| Memory-tools envelope | 5/5 full envelope, UNKNOWN semantics | VERIFIED | — | — |
| Unavailable tools | 9/9 -> -32601 | VERIFIED | — | — |
| Tenant denial (random/foreign) | -32004; foreign header 403 | VERIFIED | — | — |
| DB integrity during 4P | counts identical; reconciliation no-op | VERIFIED | — | — |
| Positive ownership | none (0 deals/revisions) | UNVERIFIED | blocking before relying on tenant-scoped tools on real data; deferrable to isolated staging | disposable PG + seeded deal/revision |
| Admin mutation | mutating tools not called | UNVERIFIED | blocking before enabling HTTP mutations | isolated staging fixture |
| Publisher-on | EVENT_PUBLISHER_ENABLED=0 | UNVERIFIED | blocking before enabling publisher | isolated staging + outbox drain test |
| Global read without membership | only static/contract tests | UNVERIFIED | deferrable (low risk); verify when a membership-less test user exists | isolated staging |
| stdio runtime after restart | static/test only (27) | UNVERIFIED | deferrable; verify on next stdio restart | local stdio process |

### 13.5 Production readiness
- Not declared production-ready. Verified scope is HTTP auth/dispatch/parity and tenant-denial; positive ownership, admin mutations, publisher-on and stdio runtime remain open.


## 14. P0/P1/P2 code reconciliation (2026-10-20)

This section records the current code state; sections 1–13 remain historical evidence for the runtime/commit they describe.

- Canonical transport: **stdio** (`run_mcp.py stdio` → FastMCP 29 `@mcp.tool` registrations). Legacy HTTP `/api/v1/mcp/*` is retained as a compatibility API; standard MCP-over-HTTP is not implemented live. *(That last clause is **SUPERSEDED / HISTORICAL** — see §14.1.)*
- Static tool surface: **29 stdio registrations** (21 non-alias + 8 aliases) + **8 canonical HTTP counterparts** = **37 registry**; + **9 unavailable** = **46 HTTP catalog**; `PROJECT_TOOL_NAMES` = **16**.
- P2 retrieval: `search_project_memory` supports `kinds=doc|code|migration|test|config`; default remains `doc`. `get_project_document` remains document-only. Source search is memory-only by default; `source-index.json` is explicit opt-in.
- **SUPERSEDED / HISTORICAL** — Live HTTP (P3-A1, PID 1890113): **44 / 35 implemented / 9 unavailable**; `search_project_memory` and `get_project_document` absent; standard `initialize` → `-32601` on both tested paths. See §14.1.
- Live stdio (P3-A3/B): one child PID `1995707` plus watchdog `1995703`, started 2026-10-20 17:51:39; pipes shared with the active Hermes session, so `initialize`/`tools/list` were not attempted. Live stdio tool list: **UNKNOWN**.
- DB (P3-A2): Alembic `060_normalize_deal_workflow_playbook_fk`; `061_unique_knowledge_revision_number` and `uq_knowledge_revisions_source_document_revision_number` absent; counts `knowledge_revisions=0`, `deals=0`, `users=1`, active members `=1`, `event_outbox=27`.
- `/health` reports `migration_head=034_control_plane_schema`; this is stale and must not be treated as DB state. `health.py` was intentionally left unchanged: no truthful deployment/DB source exists in the current read-only path. Follow-up: report the actual DB `alembic_version` from `/health/ready` (read-only) or a deployment metadata field; never hardcode 061 before it is applied.
- Snapshot: persistent docs snapshot v2, size `6,160,770`, SHA-256 `ef7634d55d021d2df0e8610a9ca91a026f8c6f7f93cdae0fdd381e93033fee06`; original v1 bytes unavailable after the P2 test incident. Source snapshot is absent. Tests use isolated temporary paths and guard against the persistent snapshot.


### 14.1 Live runtime observation — 2026-10-20 (point-in-time; supersedes the live rows in §13.1 and §14)

Recorded during a **read-only** check at 20:39 MSK on 2026-10-20. It is the most recent observation and
replaces the live-runtime figures above; it is **not** a confirmation of the current runtime, and no
service was restarted to produce it.

- API process: `MainPID 2023357`, started 2026-10-20 19:19:36 MSK. The previous PID `1890113` stopped
  cleanly at 19:19:35 (`Deactivated successfully`, `NRestarts=0`), i.e. a deliberate restart rather than
  a crash. The cause was not attributed to any change approved in this track, and the restart loaded the
  dirty worktree as it stood at that moment.
- `GET /api/v1/mcp/tools/list` (read-only token): catalog **46**, implemented **37**, unavailable **9**;
  both `search_project_memory` and `get_project_document` are present — unlike the 44/35/9 row above.
- `POST /api/v1/mcp/` → `initialize` **200**, `protocolVersion` **2025-06-18**; the same POST without the
  trailing slash returns 307. Standard MCP-over-HTTP therefore answers on this path, superseding the
  "not implemented live" clause in §14.
- Not covered by this observation: positive tenant ownership (deals and revisions were still 0), admin
  mutation, publisher-on, and the stdio live tool list.


## 15. Stage A/B closeout — snapshot safety (2026-10-20)

There is no separate "MCP Master Plan" document in this checkout; this ledger is the authoritative
closeout record for the project-memory server. Sections 1–14 remain historical for the runtime/commit
they describe.

**Stage A — read-only by default (accepted):**
- `get_index(..., persist=False)` is the default (it was `True`); `get_source_index` was already safe.
- Production index call sites: **5** — **3 readers**, all explicit `persist=False`
  (`mcp/server/tools/project_tools.py:391`, `:405`, `:503`), and **2 writer builds** with `persist=False`
  (`mcp/server/snapshot_writer.py:228`, `:230`). No production call site persists.
- AST guard `tests/mcp/test_index_persist_guard.py` scans **627** production files and rejects
  `persist=True`, non-literal `persist`, `**kwargs` unpacking, aliased imports and index constructors;
  it carries negative fixtures plus a keyword-only self-check so it cannot silently become incomplete.
- Target tests at Stage A: **62 passed**. No production path can persist.

**Stage B — one sanctioned writer (accepted):**
- NEW `mcp/server/snapshot_writer.py` — local CLI only:
  `python -m mcp.server.snapshot_writer --rebuild [--kind docs|source|all] [--root P] [--state-dir P] [--dry-run] [--json] [--actor N]`.
  Not an MCP tool, not reachable over HTTP, no import side effects.
- Publish path: build with `persist=False` → stability gate (git available AND freshness `FRESH`)
  → `flock(LOCK_EX|LOCK_NB)` on `<snapshot>.lock` → unique `.snapshot-*.tmp` in the destination
  → `fsync` file → `os.replace` → `fsync` directory.
- Exit codes: `0` ok, `1` build, `2` publish, `3` lock busy, `4` unstable sources, `64` usage.
- Refusals and permissions: no `--rebuild` writes nothing; `--state-dir` inside the worktree is refused
  even when asked; new state dirs `0700`, new files `0600`, existing paths untouched.
- Guard allowlist contains exactly `mcp/server/snapshot_writer.py` (set-equality test). The writer never
  passes `persist=True`; it publishes bytes explicitly.
- Target tests: **79 passed** (guard 19, writer 16, index 25, project tools 24).
- Not verified: `flock` semantics on non-local filesystems; power-loss durability; simultaneous
  API + stdio + CLI runs; docs/source generation coupling — without a manifest a mixed pair is possible
  and is **not** detected (decision D2).
- Deliberately deferred: `.prev` rotation (D4), audit subsystem (D5), `.gitignore` entry (D6),
  `docs/development_rules.md` edit (D8).


## 16. Stage C — reader contract: origin and snapshot state (2026-10-20)

Scope: **reader output only**. No write on any read path, no HTTP/API layer change, no runtime
change; the MCP tool surface is unchanged (stdio 29 / HTTP catalog 46 / registry 37).

- `ProjectMemoryIndex` and `SourceIndex` now carry `origin` (`SNAPSHOT` | `MEMORY`) and
  `load_state` (`LOADED` | `MISSING` | `INVALID`), assigned only where the process cache is
  populated (`get_index` / `get_source_index` / `load` / `load_valid`).
- `status()` adds `origin` and `snapshot_state` ∈ `FRESH | STALE | MISSING | INVALID | UNVERIFIED`.
  `UNVERIFIED` is used only when a snapshot exists but git freshness cannot be proven; memory
  builds report the file fact (`MISSING` / `INVALID`) regardless of git.
- `search_project_memory` exposes `index_origin`, `snapshot_state`, `index_built_at` as
  per-index maps (like the existing `freshness` map); `get_project_document` exposes the same
  three as scalars for the single documentation index.
- Honesty rule, enforced in `status()`: `verified_against_sources` requires
  `origin == "SNAPSHOT"` **and** matching freshness **and** a clean worktree. A `MEMORY` build therefore
  never reports `snapshot_state=FRESH` and never claims verification — even when `docs_freshness` is
  `FRESH` (that dimension only says the build matches the files it just read). `SNAPSHOT` reports
  `FRESH` only while the live fingerprint/worktree signature still matches.
- Defect found by ad-hoc verification and fixed before closeout: `verified_against_sources` was computed
  from freshness alone, so a memory build in a clean repository claimed verification. Regression test:
  `test_memory_build_is_never_verified_even_in_clean_repo`.
- Verification: **103 passed** across the guard, writer, index, source-index and project-tool
  suites; new cases cover `MISSING`, `INVALID`, `UNVERIFIED`, `FRESH` (in a real git repo) and the
  source-index entry in mixed search. All runs used temporary snapshot paths.
- Out of scope by decision: no `origin` in the HTTP catalog/tool metadata, no response-contract
  change at the HTTP layer, no database or runtime involvement.

## 17. Residual-decision record — generation pairing, test entrypoint, protocol versions (2026-10-21)

Scope: decisions taken after the C1/C2/C3 closeout and the cache-invalidation fix (`5dac577`).
No snapshot format, no wire contract and no runtime behaviour changed by this section.

### 17.1 Docs+source pairing (no manifest) — rationale, not a defect

- `memory_index.load_valid` (`mcp/server/memory_index.py:555-577`) and the source-index equivalent validate
  one file against *current* sources: schema version, root, fingerprint, worktree signature, document set
  and content hashes. There is no cross-file check, and none is required by a reader operation.
- No reader joins both indexes into one result: mixed-kind search returns per-index status maps
  (`index_origin`/`snapshot_state`/`index_built_at`/`freshness` are dicts keyed `docs`/`source`,
  `mcp/server/tools/project_tools.py:470-489`), and `get_project_document` reads only the docs index
  (`:503-526`).
- A stale side therefore cannot be reported as current: it fails its own fingerprint/signature check and
  degrades to `INVALID`/`MEMORY`, which the reader surfaces per side. A crash between the two publishes
  leaves one side `INVALID` — visible, never a false `FRESH` or `verified`.
- Consequence: a shared generation id / manifest is **not** adopted. Residual limitation, explicitly
  accepted: a mixed generation is visible through per-side status but is not labelled `MIXED` as such.
  Revisit only if a future reader operation needs a single consistent view across both indexes.

### 17.2 Canonical targeted test command

- `scripts/mcp-targeted-tests.sh` — runs the project-memory core plus the transport suite from the repo
  root; redirects every snapshot path into a throwaway directory, so a run cannot touch real state.
- Verified at `5dac577`: full set **292 passed** (memory 106 + transport 186), `--memory` 106,
  `--transport` 186; `pytest_exit=0`, no temp leftovers.
- Deliberately not a root `pytest.ini`: a global config would change discovery/import for Branch A and
  backend tests, which are outside this track.

### 17.3 Protocol versions — documented difference, no code change

- HTTP declares and validates `SUPPORTED_PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")`,
  `LATEST_PROTOCOL_VERSION = 2025-06-18` (`backend/api/routes/mcp.py:74-79`, enforcement at `:366`, `:379`).
- stdio negotiates the version through the FastMCP SDK and reports the SDK's own revision (`2025-11-25`
  observed); it has no per-version allowlist.
- Real clients: the only configured MCP client is stdio (`run_mcp.py stdio`); no HTTP MCP client is
  configured, so no client requires `2025-11-25` over HTTP. Treated as two conformant transports, not an
  incompatibility. An HTTP client must use one of the three declared versions.

### 17.4 `tests/mcp/test_truthfulness_slice_1.py` — untouched

- Status: untracked, dated 2026-10-12, **10 failed / 1 passed** on `5dac577`.
- Causes: (a) asserts `mem.CONFIG_DIR`/`mem.TEST_DIR`, absent from `mcp/server/memory.py` now and in
  `HEAD` (file unmodified); (b) imports `mcp.server.lowlevel`, shadowed by the in-repo `mcp` package.
- Ownership unproven, so the file was not edited, moved or staged; it stays a separate residual item.

## 18. Project-knowledge reconciliation — conflicts with indexed docs (2026-10-21)

Observation basis: HEAD `555a65b`; code read from the worktree; counts computed by importing the
registries; snapshot validity via the reader/validator path (`get_index` / `get_source_index`,
`persist=False`) at **2026-10-21 14:37:53 MSK**. No live MCP call and no service restart was made.
Indexed project docs were consulted through MCP (`project_context`, `development_rules`) before this
record was written. Facts and decisions are separated per item.

### 18.1 C-1 — "legacy HTTP MCP does not implement standard MCP-over-HTTP": CONTRADICTED

- Source of the conflicting claim: indexed `docs/development_rules.md` §MCP Access.
- Current evidence (code, not a report): `backend/api/routes/mcp.py` parses JSON-RPC `initialize` (`:377`),
  `tools/list` (`:396`), `tools/call`; validates `SUPPORTED_PROTOCOL_VERSIONS` (`:74-79`, enforcement `:366`);
  issues/requires `Mcp-Session-Id` (`:81`). Introduced by commit `81a5317`.
- Conclusion: the statement is outdated. Confidence: high (static code, no runtime needed).
- Unverified here: nothing about behaviour under live load; that lives in §14.1 and is a point-in-time record.

### 18.2 C-2 — old catalog/PID runtime numbers: SUPERSEDED, not current facts

- Conflicting claims: "44 / 35 / 9", "PID 1890113", "P2 tools absent live", "initialize -32601"
  (indexed `docs/project_status.md`, `docs/roadmap/mvp.md`, `development_rules.md`).
- Current static evidence: `MCP_TOOL_CATALOG` 46 · `MCP_TOOL_REGISTRY` 37 (populated via
  `mcp_tools_bridge` as at app startup) · `UNAVAILABLE_TOOL_NAMES` 9; `search_project_memory` and
  `get_project_document` are present in the catalog.
- Those runtime values are historical point-in-time records (see §13.1, §14.1) and are **not** restated as
  present-day measurements here. Confidence in the static counts: high.
- Unverified: current live surface, because no live call was authorised for this record.

### 18.3 C-3 / C-4 — stale runtime lines in foreign-track docs: identified, deliberately not edited

- `docs/project_status.md:10` — "live PID 1890113 still serves 44/35/9; P2 tools absent live" (stale).
- `docs/roadmap/mvp.md:46` — "HTTP MCP 44 catalog = 35 implemented + 9 unavailable, live PID 1890113" (stale).
- Both files carry uncommitted changes from another workstream (Branch A / docs debt). Editing them here
  would capture foreign hunks, so they were **not modified**. Ownership: their track. Decision recorded, not applied.

### 18.4 C-5 — "Production Ready" in vision: not usable as project status

- `docs/vision/project_vision.md:24` states "Status: Production Ready ✅ (Sprint 8.8 completed)".
- This conflicts with open, verifiable project facts: alembic `061_unique_knowledge_revision_number`
  unapplied, `EVENT_PUBLISHER_ENABLED=0`, Branch A uncommitted.
- Decision: that line is not accepted as evidence of project-wide readiness; nothing in this ledger or the
  MCP closeout may cite it as such. Not edited (vision belongs to the product track).

### 18.5 C-6 — snapshot validity at observation: both snapshots INVALID

- Method: reader/validator (`load_valid`) with the repository root, `persist=False`; no writer, no publish.
- Result at 2026-10-21 14:37:53 MSK: `docs → origin=MEMORY, snapshot_state=INVALID`,
  `source → origin=MEMORY, snapshot_state=INVALID`; both `docs_freshness`/`freshness` = `FRESH` (in-memory build
  matched the tree).
- Per-side cause: docs — `fingerprint_match=False`, `signature_match=False` (this document changed in
  `555a65b` after the last publish); source — `fingerprint_match=True`, `signature_match=False`
  (content unchanged, provenance predates `555a65b`). Schema version and root matched on both.
- Consequence: readers fall back to an in-memory build. `MEMORY` is a fallback, **not** evidence that a
  publication is valid; no freshness or verification claim may be attached to it.
- Resolution: republish both snapshots with the sanctioned writer after this record is committed, then
  re-validate. Not applied by this section.

### 18.6 Residual discrepancies and owners

| Item | Location | Owner action |
|---|---|---|
| Stale live/catalog lines | `docs/development_rules.md`, `docs/project_status.md`, `docs/roadmap/mvp.md` | their workstream, hunk-level |
| `Production Ready` claim | `docs/vision/project_vision.md:24` | product track |
| Stale untracked test | `tests/mcp/test_truthfulness_slice_1.py` | unowned; separate decision |

## 19. MCP Checkpoint Lock (2026-10-21)

Locked at HEAD `dedd02f66c246b18cd6e0384118f9931c642e606`; observations below were taken read-only
(reader/validator with `persist=False`, no writer run, no live MCP call, no restart).

### 19.1 Control commits (all ancestors of HEAD)

| Commit | Subject |
|---|---|
| `d4667aa` | feat(mcp): add read-only project memory indexes, snapshot writer, reader origin contract |
| `81a5317` | feat(mcp): expose standard MCP-over-HTTP protocol with session and policy gates |
| `99a9471` | docs(mcp): reconcile project memory evidence ledger |
| `5dac577` | fix(mcp): invalidate memory index cache when snapshots change |
| `555a65b` | chore(mcp): add targeted test runner and record residual decisions |
| `dedd02f` | docs(mcp): record project knowledge reconciliation |

### 19.2 Test evidence — EARLIER RUN, NOT RE-EXECUTED FOR THIS CHECKPOINT

- `scripts/mcp-targeted-tests.sh` at `555a65b`: **292 passed** (memory 106 + transport 186), exit 0,
  no temp leftovers. Executed 2026-10-21 before the `dedd02f` documentation commit; the checkpoint itself
  did not re-run tests, because no code changed since that run (only `docs/`).

### 19.3 Snapshot publication and validation

- Publication (2026-10-21 11:38 UTC, sanctioned writer, `--kind all`): exit 0; docs 354 discovered /
  319 included / 0 errors; source 900 discovered / 867 included / 3 pre-existing legacy parse errors;
  files 0600 in a 0700 state dir owned by `xiag:xiag`; no `.tmp` leftovers.
- Validation (2026-10-21 17:57 MSK, HEAD `dedd02f`): docs `SNAPSHOT / FRESH / built_at present`;
  source `SNAPSHOT / FRESH`; `verified_against_sources = false` on both because the worktree is dirty
  (24 modified + 56 untracked files of other workstreams) — expected, not a publication defect.

### 19.4 Git state at the lock

- `staged = 0`, `stash = 1` (untouched), worktree 24 modified + 56 untracked — all pre-existing,
  none of it created by this track; no cleanup, reset or restore was performed.
- Foreign-track documents carry stale MCP claims; they are recorded in §18.3 and are deliberately not
  edited while their hunks are uncommitted (see §19.6).

### 19.5 Limits of this checkpoint

- Runtime was not re-verified: no live MCP call and no restart in this step. The newest live observation
  remains the one recorded in §14.1 / the C2 closeout, and is point-in-time only.
- `verified_against_sources = false` will persist until the worktree is clean; it is not a claim of
  invalidity.
- This section adds a document, which makes the docs snapshot stale relative to the new HEAD; republishing
  is a separate authorised action.

### 19.6 Actions that require separate authorisation

1. Republish both snapshots after the documentation commits land (`--kind all`).
2. Reconcile stale MCP statements in `docs/development_rules.md` (§MCP Access), `docs/project_status.md`
   and `docs/roadmap/mvp.md` once their hunks are committed by their owner (currently inseparable).
3. `docs/vision/project_vision.md`: unqualified "Production Ready" status — fixed in a separate commit.

## 20. Documentation reconciliation closeout (2026-10-21)

### 20.1 Documents reconciled

Commit `a9e22e6` (`docs(mcp): reconcile stale project documentation`) touches exactly three files:

| File | Change |
|---|---|
| `docs/development_rules.md` (§MCP Access) | standard MCP-over-HTTP (`initialize`/`tools/list`/`tools/call`, session header, declared versions) recorded as implemented (`81a5317`); P3-A1 runtime line marked HISTORICAL / SUPERSEDED; catalog 46 = 37 registry + 9 unavailable recorded as *static* registration |
| `docs/project_status.md` | the MCP line no longer presents PID 1890113 / 44-35-9 as current; static registration and memory-tool availability stated; runtime not re-verified; not production-ready |
| `docs/roadmap/mvp.md` | "Current" MCP entry points at the checkpoint (`dedd02f`, §19); historical P3-A1 numbers marked superseded; Branch A/S3 and unverified items preserved |

That commit also carries the docs track's previously uncommitted hunks for these three files — an
explicit, owner-agreed inclusion, not authorship of this closeout. No other path was part of it.
`docs/vision/project_vision.md` was reconciled separately in `5126a88` (unqualified "Production Ready"
replaced by the verified open-item status).

### 20.2 Publication after the documentation commit

- Writer run (sanctioned, `--kind all`, HEAD `a9e22e6`): exit 0, 6 628 ms.
  docs published 354/319 included, 0 errors, built_at `2026-10-21T15:17:57Z`;
  source published 900/867 indexed, 3 pre-existing parse errors, built_at `2026-10-21T15:18:02Z`.
- Validation 2026-10-21 18:18:04 MSK: docs `SNAPSHOT / FRESH`; source `SNAPSHOT / FRESH`;
  schema versions 2 / 1, roots correct; `verified_against_sources = false` on both because the worktree
  still holds other workstreams' uncommitted changes (21 modified + 56 untracked) — expected.

### 20.3 Limits

- Runtime MCP is **not** re-verified here: no live call has been made since the 2026-10-21 restart, and
  `catalog 46 = 37 registry + 9 unavailable` is a static registration count, not a runtime measurement.
- This section adds a document; the docs snapshot therefore needs one more docs-only publish to stay
  `FRESH`. Performed immediately after this commit (`--kind docs`); the source index is unaffected because
  its inputs did not change.

### 20.4 Residuals still open

1. `verified_against_sources = false` while the worktree is dirty — contract behaviour, not a defect.
2. docs+source are published independently; mixed generation is visible per index but not labelled `MIXED` (§17.1).
3. AST persistence guard does not see dynamic calls; `tests/mcp/test_truthfulness_slice_1.py` is stale and untracked.
4. 3 legacy source parse errors (`backend/scripts/*`, not imported); `.env*.bak` files are still outside `.gitignore`.
5. Branch A / migration `061` / publisher-on remain out of MCP scope and unchanged.

### 20.5 Provenance is HEAD-bound (finding)

- `_worktree_signature` hashes `{"head": HEAD, "files": <per-file git states>}` (`mcp/server/memory_index.py:180-191`,
  reused by `source_index`), and `load_valid` rejects a snapshot whose signature differs
  (`source_index.py:420`, docs equivalent). Consequence: **any commit invalidates both snapshots**, even when the
  committed files are outside that index's candidate set.
- Observed directly in this closeout: the docs-only publish after `5782865` left docs `SNAPSHOT/FRESH`
  while source went `MEMORY/INVALID` — its fingerprint still matched, only the stored `head_commit`/signature
  was older. Remedy is a fresh publication at the new HEAD, not a reader change.
- Therefore the planned "docs-only republish keeps source FRESH" step is not achievable under the current
  contract. Final action of this closeout is one `--kind all` publication at the final HEAD; the
  docs-only path remains correct only when HEAD does not move between publications.
- This is recorded as contract behaviour, not a defect: provenance answers "which tree produced this
  snapshot", and a moved HEAD legitimately changes that answer.

## 21. Accounting & document-intake audit — divergences vs indexed knowledge (2026-10-21)

Read-only audit at HEAD `98afe33`: documentation inspected, code/migrations/schema inspected statically.
No tests, DB statements, service restarts or API calls were made. Every row states what the *indexed
documentation* claims versus what the *code* shows. Labels: `CODE_CONFIRMED`, `DOC_CONFIRMED`,
`CONFLICTING`, `UNVERIFIED`. The Antigravity architecture specification itself is not in the repository,
so its own wording is `UNVERIFIED` throughout.

### 21.1 Divergences recorded

| # | Indexed claim (document) | What the code shows | Label | Severity |
|---|---|---|---|---|
| D1 | `docs/accounting/integration/document_intake.md`: pipeline runs "OCR (**mock**)" | `backend/services/processing/steps/ocr_step.py:20-28` calls the real OCRNode at `http://127.0.0.1:8001` (`POST /api/v1/jobs`, polling); systemd units `realtoros-ocr-api` / `realtoros-ocr-worker` active; `/api/v1/health` → 200 | CONFLICTING | medium (doc) |
| D2 | `docs/accounting/integration/document_pipeline.md`: Tesseract 5.5 lives in `/home/hermes/.local` | Tesseract is at `/usr/share/tesseract-ocr`; the OCR service is a separate project (`/home/xiag/realtoros-ocr`); primary engine is PaddleOCR (`requirements.txt`: paddleocr 2.9.1), Tesseract only a fallback (`ocr/quality/ocr_fallback.py:11-20`) | CONFLICTING | medium (doc) |
| D3 | Canonical intake: docs treat the intake store as single | Two tables: `public.document_intake` (created by migration `048`) and `accounting.document_intake`, which is **out-of-band** — "never created by any migration" (`backend/migrations/versions/044_add_organization_id_to_deals.py:49-59`). `uploads.py` writes only `accounting.*` (2 INSERTs); `documents.py` writes both (public 3 / accounting 4) | CONFLICTING | **high** (fresh DB breaks upload) |
| D4 | `docs/accounting/security.md` + ADR-005: every request checks company membership | Accounting routers carry **no** auth dependency: `Depends(` count = 0 in `accounting/api/routes.py`, `ledger/api/routes.py`, `report/routes.py`, `reconciliation/routes.py`, `tax/api/routes.py`; `company_id` is a client-supplied parameter (`accounting/api/routes.py:23,37-39`). The canonical tenant mechanism exists elsewhere: `backend/api/dependencies.py:105-174` (`TenantContext`, `X-Organization-Id`, membership check) | CONFLICTING | **P0 security** |
| D5 | Upload carries authenticated identity | `backend/api/routes/uploads.py:166-189`: `company_id: str | None = None`; when absent it falls back to the **first active company** (`SELECT id FROM public.companies WHERE is_active = true ORDER BY name LIMIT 1`) | CONFLICTING | **P0 security** |
| D6 | `docs/accounting/roadmap.md` Phase 1–4 "completed, frozen"; `phase4_consolidated_report.md` E2E 7/7 | `backend/accounting/orchestrator/job_scheduler.py` defines `poll_recognition` / `poll_decision` but nothing imports or starts them; `backend/main.py:419,488` starts a different scheduler (`backend.core.scheduler`) | CODE_CONFIRMED (gap) | high |
| D7 | Posting model assumes a persisted Decision (`posting_model.md`: `Posting = f(Decision, …)`) | No `INSERT INTO accounting.accounting_decision` exists in application code; `recognition_worker.py:29-36` builds the snapshot and stops at `READY_FOR_DECISION`; rules engine only aggregates in memory | CODE_CONFIRMED (gap) | high |
| D8 | `event_document` links documents to accounting events (`accounting/events.md`, snapshot input) | Table exists (`026_accounting_schema.py:205-212`), readers exist (`imports/documents/__init__.py:292`, `recognition/snapshot_builder.py:45`), but **no writer and no trigger** anywhere | CODE_CONFIRMED (gap) | high |
| D9 | Deal-origin accounting events (Epic 2 proposals) | The only writer of `accounting.accounting_event` is bank import (`imports/bank/__init__.py:398`); nothing creates events from deals | CODE_CONFIRMED (gap) | high |
| D10 | `integration/ocr.md`: "Manual override (optional) → Reclassification" | Only flags exist (`review_required` at `uploads.py:69,243,645`; `requires_review` in the event schema); no approve/reject endpoint in `backend/api/routes/*.py` | CONFLICTING | medium |
| D11 | `docs/accounting/tax_boundary.md` section 5 defines period ownership but not opening policy | `tax/period/__init__.py:76-115` auto-creates a missing period with `status='open'`, period type derived from the active regime (fallback `quarter`) | CONFLICTING (undocumented behaviour) | medium |
| D12 | Documented processing is a pipeline stage | `backend/api/routes/processing.py:81-84` runs the pipeline **synchronously inside the HTTP request** ("Execute synchronously for v1"); `ocr_step.py:89-92` uses blocking `time.sleep(3)` in an async function, up to 40 polls (~120 s) | CODE_CONFIRMED | medium (latency/blocking) |
| D13 | Release readiness | `docs/accounting/release.md` (Phase 2.5) still has unchecked go-live items (`028 head`, E2E, reliability) while `roadmap.md`/`phase4_consolidated_report.md` claim frozen completion | CONFLICTING | low (doc) |
| D14 | Validation environment | `validation/final_report.md` (2026-06-17) states PostgreSQL 16.x and alembic `034`; current environment is PostgreSQL 17.10, alembic head `060` | CONFLICTING (historical) | low |

### 21.2 Claims that the code CONFIRMS (no divergence — recorded to stop re-auditing)

- `accounting.event_type` already contains `agent_commission` and `client_payment`
  (`backend/accounting/models/enums.py:31-40`), so the proposed event types need no schema addition.
- Event idempotency exists at DB level: unique partial index `(company_id, event_fingerprint, is_current)
  WHERE is_current` (`028_accounting_indexes.py:121`), with `source_system/source_type/source_id`,
  `version` / `superseded_by` / `is_current` and retry fields in `026_accounting_schema.py`.
- Posting rules do not overlap: `sale`→SaleToRevenue, `client_payment`/`bank_inflow`→ClientPayment,
  `purchase`/`agent_commission`→ExpensePayment (DR 44 / CR 60), `bank_outflow`/`transfer`→BankTransfer,
  `manual`/`refund`+fallback→ManualAdjustment (`rules/*.py`, `posting/engine.py:40-50`). A mechanical
  double-posting collision was **not** reproduced; if the specification treats agent commission as revenue,
  that is a semantic decision, not a code defect.
- Tenant mechanism is canonical in `backend/api/dependencies.py:105-174`; the gap is that accounting routes
  do not use it (D4), not that the mechanism is missing.
- Accounting routers are registered (`backend/api/router.py:29-34,67-71`); 33 tables exist across
  migrations 026/029/031/032/033 (9+5+7+7+5).

### 21.3 Open owner decisions (not implemented, deliberately)

1. Deal intents persisted directly as `accounting.accounting_event`, or through a separate intents layer.
2. Which intake table/endpoint is canonical (`public.document_intake` vs the out-of-band
   `accounting.document_intake`), and how the legacy one is retired.
3. Whether the tenant context becomes mandatory on accounting routes and the first-active-company upload
   fallback is removed (P0).
4. Whether tax periods may be auto-opened (current behaviour) or must be opened explicitly.
5. Scope of the OCR human-in-the-loop review (API + UI) and its approval lifecycle.
6. Semantics of `agent_commission` in posting (expense DR 44 / CR 60 vs revenue).

### 21.4 Not verified here

- Runtime behaviour of any of the above (no tests, DB or live calls were executed for this record).
- Whether the OCR review path exists in the separate OCR service or the frontend (only `backend/api/routes`
  was searched).
- The Antigravity specification text; only the repository's own documentation was compared with the code.
