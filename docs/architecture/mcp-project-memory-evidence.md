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

### 13.1 Live HTTP parity — VERIFIED (PID 1890113)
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
- Phase 4P supersedes that status for the HTTP parity claim only: catalog 44 is now LIVE VERIFIED on PID 1890113.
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
