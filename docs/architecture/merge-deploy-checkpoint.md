# Merge/Deploy Checkpoint — Platform Baseline v2 Live

> **Historical record (2026-09).** Any `alembic upgrade head` step below is historical context, not a supported install step — see `backend/migrations/README`.

**Date:** 2026-08-05
**Status:** Verified — production live, zero new blockers
**Merge:** `11715fd` (master)
**Migration:** `048_create_document_intake_table` (single head, applied)
**Services:** Backend :8090 (systemd `realtoros-api`, active), Frontend :3000, OCR :8001
**DB:** PostgreSQL 127.0.0.1:5432/realtoros

---

## 1. Merge Commit

| Факт | Значение |
|---|---|
| Commit | `11715fd` — Merge epic3-stream-a-lifecycle-hardening: Platform Baseline v2 + Program D (D1–D2.6) into master |
| Предыдущий шаг | `65f626a` docs: Platform Baseline v2 — final (approved for merge); `65de3c5` chore(migrations): resolve forked history 038/046, single head 048 |
| Состав | Platform Baseline v2 + Program D (D1.1–D1.4, D2.1–D2.6) поверх frozen architecture (Freeze v4) |

---

## 2. Production Deploy State

### 2.1 Миграции
- `alembic current` → **`048_create_document_intake_table (head)`** — база на head, форк 038/046 разрешён (merge 047 + canonical 048).
- Проверено read-only: `PYTHONPATH=.:backend backend/.venv/bin/python -m alembic current`.

### 2.2 Deploy (restart.sh)
- Скрипт: `deploy/restart.sh` — build frontend (очистка `.next`, `node_modules/.cache/next`, `frontend/.env.local.bak`, `out/`, `dist/`), restart `realtoros-ocr-api`/`realtoros-ocr-worker`/`realtoros-api`/`realtoros-frontend`, reload nginx, purge nginx cache, health-checks :8090 / :3000 / :8001 (с curl `--max-time`).
- Backend unit: `/etc/systemd/system/realtoros-api.service` — active, `ExecMainStartTimestamp=2026-08-05 17:31:51 MSK`.

### 2.3 PYTHONPATH fix (live-применён, в git НЕ закоммичен)
- Live unit: `PYTHONPATH=/home/xiag/real-estate-os:/home/xiag/real-estate-os/backend:/home/xiag/real-estate-os/services/accounting_binding` — добавлен `backend/` (иначе `application/__init__.py` cascade → `ModuleNotFoundError: No module named 'compliance'`).
- ⚠️ **Drift**: git `deploy/realtoros-api.service` (HEAD) НЕ содержит `backend/` в PYTHONPATH. Follow-up: закоммитить unit-фикс (вне scope этого чекпоинта — конфиг больше не трогаем).

### 2.4 Backup
- Pre-deploy DB snapshot: `realtoros.dump` (418 KB) + `ttbot.sql` (83 MB) — 2026-07-14.
- `restart.sh` дополнительно удаляет `frontend/.env.local.bak` при каждом build (stale-env cleanup).

---

## 3. Post-Deploy Smoke Matrix (production :8090, read-only, 2026-08-05)

Все запросы — curl GET, только чтение. **Статусы: только 200/404/422, ноль 500.**

### 3.1 Продуктовый baseline

| № | Endpoint | Параметры | Status | Контракт |
|---|---|---|---|---|
| A1 | `GET /api/v1/deals` | — | **200** ✅ | B4 `{items,total,limit,offset}` |
| A2 | `GET /health` | — | **200** ✅ | `{status: ok, ...}` |

### 3.2 Knowledge search (`/api/v1/knowledge/search`)

| № | Параметры | Status | Контракт |
|---|---|---|---|
| B1 | (без параметров) | **422** ✅ | `QUERY_VALIDATION_ERROR` — subject.entity_id cannot be empty |
| B2 | `organization_id=ORG1&subject_id=NODE1&subject_type=entity&q=смирнов` | **200** ✅ | 1 hit: entity `00327cd0…` (узел org1), `total=1` |
| B3 | `organization_id=ORG2&subject_id=NODE2&subject_type=entity&q=смирнов` | **200** ✅ | 1 hit: entity `5be26609…` (узел org2) |
| B4 | **ISOLATION** `organization_id=ORG1&subject_id=NODE2&q=смирнов` | **200** ✅ | Только entity org1 (`00327cd0…`); entity org2 (`5be26609…`) **отсутствует** — утечки нет (ADR-005) |
| B5 | `organization_id=ORG1&subject_id=NODE1&q=неттакогослова` | **404** ✅ | `NOT_FOUND` — нет совпадений |
| B6 | `sort=bogus:asc` | **422** ✅ | `QUERY_VALIDATION_ERROR` — unknown sort field |
| B7 | `subject_id=ENTITY1` (entity_id вместо node id) | **200** ✅ | Тот же hit — subject_id не фильтр (D2.6), валиден оба идентификатора |

### 3.3 Knowledge relations (`/api/v1/knowledge/relations`)

| № | Параметры | Status | Контракт |
|---|---|---|---|
| C1 | (без org) | **422** ✅ | `QUERY_VALIDATION_ERROR` |
| C2 | `organization_id=ORG1&source_id=NODE1&source_type=entity` | **404** ✅ | `NOT_FOUND` — рёбер в графе нет (graph_edges = 0) |
| C3 | `edge_types=BOGUS` | **422** ✅ | unsupported edge_type (allowed: SAME_AS, BELONGS_TO, REFERENCES, MENTIONED_IN) |

### 3.4 Knowledge timeline (`/api/v1/knowledge/timeline/{subject_type}/{subject_id}`)

| № | Параметры | Status | Контракт |
|---|---|---|---|
| D1 | `deal/<zero-uuid>?organization_id=ORG1` | **404** ✅ | `NOT_FOUND` — нет timeline-данных |
| D2 | `deal/<DEAL1>?organization_id=ORG1` | **404** ✅ | Существующий deal, но knowledge_revisions пуста → 404 (документированный gap D2.5) |
| D3 | `entity/NODE1?organization_id=ORG1` | **404** ✅ | knowledge_revisions = 0 строк |
| D4 | `entity/NODE1` (без org) | **422** ✅ | organization scope required |
| D5 | `bogus/NODE1?organization_id=ORG1` | **422** ✅ | unsupported subject_type |

### 3.5 Knowledge explain (`/api/v1/knowledge/explain`)

| № | Параметры | Status | Контракт |
|---|---|---|---|
| E1 | `source=NODE1&target=NODE2&organization_id=ORG1` (cross-org) | **404** ✅ | `NOT_FOUND` — пути нет (graph_edges = 0); cross-org target не «утекает» |
| E2 | `source=NODE1&target=NODE1&organization_id=ORG1` | **404** ✅ | Пути нет |
| E3 | `source=NODE1&target=NODE2` (без org) | **422** ✅ | organization scope required |

### 3.6 Knowledge provenance (`/api/v1/knowledge/provenance/{entity_id}`)

| № | Параметры | Status | Контракт |
|---|---|---|---|
| F1 | `NODE1?organization_id=ORG1` | **404** ✅ | `NOT_FOUND` — нет provenance-данных |
| F2 | `NODE1` (без org) | **422** ✅ | organization scope required |
| F3 | `<zero-uuid>?organization_id=ORG1` | **404** ✅ | `NOT_FOUND` |

### 3.7 OpenAPI

| Проверка | Результат |
|---|---|
| 5 путей D2.4 в `openapi.json` | ✅ `search`, `relations`, `timeline/{subject_type}/{subject_id}`, `explain`, `provenance/{entity_id}` — все присутствуют |
| Журнал сервиса (с 17:31:51) | 0 ответов `HTTP 500`; единственные `[error]`-строки — ожидаемые 422-контракты (`app_error code=QUERY_VALIDATION_ERROR/NOT_FOUND`) |

### 3.8 Идентификаторы (реальные, из БД, read-only)

| Переменная | Значение |
|---|---|
| ORG1 | `82e6d89e-2e4e-48d3-9a5d-1563ed5c6567` (узел NODE1) |
| ORG2 | `5715ca1e-3451-46d2-9044-147e431adad6` (узел NODE2) |
| NODE1 / ENTITY1 | `6b3eb71b-fbd7-4947-b7e4-9e3a3aa927f2` / `00327cd0-0e74-4325-8c6e-e74c70d47600` («смирнов 1cdfeb15», entity) |
| NODE2 / ENTITY2 | `419a1837-1616-4523-94f0-54c4ad9511f5` / `5be26609-8e4e-473c-b2d9-c0eddd5aeb7a` («смирнов 646e900f», entity) |
| DEAL1 | `4e7082a1-4f73-4d5b-94eb-2f6eb597c994` (organization_id NULL) |

---

## 4. Org Isolation (ADR-005) — доказательство

- Граф: `graph_nodes` = 17 (8 entity «смирнов …», по одному на организацию; Document/Deal узлы без org), `graph_edges` = 0, `knowledge_revisions` = 0.
- B4: scope `ORG1` + subject из ORG2 → возвращён ТОЛЬКО узел org1 (`entity_id 00327cd0…`); узел org2 (`5be26609…`) в результате отсутствует. Строгий boundary по `meta->>'organization_id'` работает на живой БД: чужие данные не видны.
- E1: explain с target из чужой организации → 404, без утечки.

---

## 5. Known Gaps (документированные, НЕ блокеры)

| Gap | Статус |
|---|---|
| timeline/provenance на реальных сущностях → 404 | `knowledge_revisions` пуста (write-сторона не штампует org/ревизии) — документированный gap D2.5; контрактный 404, не утечка |
| relations/explain → 404 | `graph_edges` = 0 — пустой граф, корректный контракт |
| `deals.organization_id` = NULL | Не влияет на knowledge-контракты (scope берётся из параметра) |
| Legacy-фейлы (Accounting, DKP, Event Bus, Compliance) | 239 failed / 1534 passed / 16 errors (Program D baseline) — известные, вне scope; 3 условия (были до diff, не вызваны изменениями, вне ownership) выполнены |

---

## 6. Blockers

- **Новых production blockers: НЕТ.** Все 5 D2.4 endpoint'ов + deals на живой БД отвечают строго по контракту (200/404/422, ноль 500).
- Follow-ups (вне scope, не блокеры):
  1. Закоммитить PYTHONPATH fix в `deploy/realtoros-api.service` (live unit уже исправлен).
  2. P1 из final verification: org endpoints (dual-import collision `compliance.organization_profiles is already defined`) — следующая программа.

---

## 7. B5 Merge/Deploy Checkpoint — B5 Business Automation + Organization Membership (2026-08-09)

**Date:** 2026-08-09
**Status:** MERGE GO ✅ · DEPLOY READY (package prepared) ⚠️ BLOCKED on prerequisites (venv + unit PYTHONPATH) · STG-00 / rollout **NO-GO** (deploy pending)
**Merge:** `b27de0a` (master) — `merge: B5 Business Automation + Organization Membership`
**Migration:** `057_notification_delivery` (single head; **prod DB уже на 057** — миграции 049–057 применены заранее, старый код + 057 proven safe 1.5 дня)
**Services:** Backend :8090 (systemd `realtoros-api`, active), Frontend :3000, OCR :8001 — код B5 НЕ развёрнут

### 7.1 Merge Commit

| Факт | Значение |
|---|---|
| Commit | `b27de0a` — Merge feature/b5-business-automation into master (no-ff, ort strategy, conflict-free) |
| Стратегия | Pure-ancestor merge (master `ed62d30` ⊆ feature `924cd44`); `--no-ff` для audit trail; дерево = integration tree `a9f835e` (`git diff a9f835e master --stat` = пусто) |
| Состав | B5 Business Automation (GAP1–GAP4, ND1–ND5, S5–S8, P6/SLA) + Organization Membership (ADR-054), миграции 049–057, 194 файла / +77330 строк |

### 7.2 Post-Merge Validation (2026-08-09, локально)

| Check | Result |
|---|---|
| `git status` | clean (master) ✅ |
| `PYTHONPATH=. backend/.venv/bin/alembic heads` | **057_notification_delivery (head)** — единственный ✅ |
| App import + OpenAPI | `import main` OK; **152 paths** ✅ |
| `GET /health/automation` (TestClient) | **200** ✅ |
| `GET /metrics` (TestClient) | **200** ✅ |
| Critical B5 suite (`pytest backend/tests/unit/automation backend/tests/unit/consumers backend/tests/unit/organization --asyncio-mode=auto`) | **1415 passed, 0 failed** ✅ |
| `git diff a9f835e master --stat` | пусто (master ≡ integration tree) ✅ |
| Push | **НЕ выполнен** — `origin/master` (764a9f7) unchanged, local master содержит его; команда зафиксирована: `git push origin master` |

### 7.3 Deployment Steps (next — единственный оставшийся шаг до STG-00 preflight)

1. **Backup (pre-deploy):** `pg_dump -Fc realtoros > realtoros-b5-predeploy.dump` + verify (`pg_restore -l`); backup `.env` (`cp .env .env.bak-b5`).
2. **Venv prerequisite (BLOCKER):** root venv **без `prometheus-client`** → `pip install -r backend/requirements.txt` (и root `.venv`/`venv`, и `backend/.venv` — тот интерпретатор, что использует unit).
3. **PYTHONPATH unit fix (BLOCKER):** git-версия `deploy/realtoros-api.service` НЕ содержит `backend/` в `PYTHONPATH` (drift §2.3); закоммитить фикс: `PYTHONPATH=/home/xiag/real-estate-os:/home/xiag/real-estate-os/backend:/home/xiag/real-estate-os/services/accounting_binding`, затем `sudo systemctl daemon-reload`.
4. **Code deploy:** `git checkout master && git pull` (после push) → `deploy/restart.sh` (frontend build + restart `realtoros-api`/`ocr`/`frontend`, nginx reload) **или** `sudo systemctl restart realtoros-api` (быстрый путь, без frontend build).
5. **Migrations:** `PYTHONPATH=.:backend backend/.venv/bin/python -m alembic upgrade head` → **no-op** (DB уже 057); verify `alembic current` = 057.
6. **Health checks:** `/health` 200 · `/health/automation` **200** (`status=disabled`, `automation.enabled=false`, `errors` пуст — G5.6 STG-00) · `/metrics` **200** (валидная Prometheus exposition) · OpenAPI ≥ 152 paths · `journalctl -u realtoros-api` без ERROR.
7. **Observation:** 24 ч без ERROR + снимок automation-таблиц (automation_tasks/reminders/job_executions/schedules/dead_letters, delivery attempts) → затем STG-00 GO → STG-01 (раздел 11 rollout-execution-log).

### 7.4 Backup / Rollback

- **Backup:** pg_dump snapshot (шаг 1) + `.env` copy; git state = merge commit `b27de0a` (recoverable via `git reset --hard b27de0a`).
- **Rollback (флаги):** все B5-флаги OFF по умолчанию → rollback = `git checkout <prev> && restart` (10–30 s), без schema rollback (I31 forward-only).
- **Rollback (DB):** если бы 049–057 не были применены — `alembic downgrade 048` + restore dump; НЕ требуется (DB уже 057, proven safe 1.5 дня со старым кодом).
- **Rollback (venv):** `pip install` — идемпотентно; при проблеме — пересоздать venv из `requirements.txt`.

### 7.5 Follow-up Tasks

| # | Task | Owner |
|---|------|-------|
| 1 | Push `master` (b27de0a) → origin (remote unchanged, команда готова: `git push origin master`) | operator |
| 2 | `pip install -r backend/requirements.txt` в root venv (prometheus-client) | operator (deploy) |
| 3 | Закоммитить PYTHONPATH `backend/` fix в `deploy/realtoros-api.service` (live unit уже исправлен) | operator (deploy) |
| 4 | Deploy B5 (restart.sh/systemctl) + post-deploy smoke (G5.6 STG-00) | operator (deploy) |
| 5 | On-call ownership (C17) — до первой стадии | program lead |
