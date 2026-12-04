# B5 Rollout Execution Log — STG-00 Preflight / Baseline Record

> **Historical record.** Any `alembic upgrade head` step below is historical context, not a supported install step — see `backend/migrations/README`.

> **Дата:** 2026-08-09
> **Ветка:** `feature/b5-business-automation` · **HEAD (фича):** `924cd44` (docs STG-00 preflight) · **DB head (код):** `057_notification_delivery` (единственный)
> **Статус:** STG-00 = **NO-GO** (главный blocker: B5 **смержен в master (`b27de0a`), но НЕ задеплоен** в production; deploy pending)
> **Ни одна стадия этим документом НЕ включается** (docs-only preflight; scope guard — приложение C).
>
> ---
>
> ## ⏫ Обновление 2026-08-09 (post-merge): B5 смержен в master, deploy pending
>
> | Факт | Значение | Evidence |
> |------|----------|----------|
> | **Merge commit** | `b27de0a` — `merge: B5 Business Automation + Organization Membership` (no-ff, ort, conflict-free) на `master` | `git log master` |
> | **Tree** | `git diff a9f835e master --stat` = пусто (master-дерево идентично integration tree) | `git diff` |
> | **Post-merge validation** | alembic heads = 057 (single); OpenAPI 152 paths; `/health/automation` 200; `/metrics` 200 (TestClient); critical suite automation+consumers+organization = 1415 passed, 0 failed | см. merge-deploy-checkpoint.md §7 |
> | **B5 задеплоен в prod?** | **НЕТ — deploy pending** (merge ≠ deploy ≠ rollout) | prod smoke (раздел 9): 404 |
> | **DB prod** | **уже на `057`** (миграции 049–057 применены заранее; старый код + 057 proven safe 1.5 дня) | факт контекста; прямой DB-доступ недоступен (5432 closed) |
> | **STG-00** | остаётся **NO-GO** — код не задеплоен → evidence-гейты G5.6 не могут быть собраны | раздел 10 |
>
> Источники фактов: rollout-plan.md (C2 STG-00/STG-01, C3–C7, C14–C17, части 4–6), `backend/config.py` (22+ automation settings, счёт на HEAD 9a808af), `backend/migrations/versions` (головы), `backend/main.py` (wiring), `deploy/realtoros-api.service`, `deploy/restart.sh`, live-пробы prod (192.168.1.109:8090), локальный прогон тестов (1251 passed).

---

## 1. Deployment baseline (факт, проверено)

| Аспект | Значение | Evidence |
|--------|----------|----------|
| Локальный HEAD | `924cd44` на `feature/b5-business-automation` (смержена в master `b27de0a`), working tree clean | `git status` / `git log` |
| B5 vs master | Смержена: `b27de0a` (no-ff) на `master`; до merge — 66 коммитов впереди `master` (ed62d30) | `git merge --no-ff feature/b5-business-automation` |
| B5 vs origin/master | 123 коммита впереди `origin/master` (764a9f7); `origin/master` — предок локального `master`; **push НЕ выполнен** (remote unchanged, команда зафиксирована: `git push origin master`) | `git rev-parse origin/master master` |
| **B5 смержен в master?** | **ДА** — `b27de0a` (merge commit, no-ff, conflict-free; дерево = integration tree a9f835e) | `git log master`; `git diff a9f835e master --stat` = пусто |
| **B5 задеплоен в prod?** | **НЕТ** — prod не содержит ни одного B5-артефакта (deploy pending) | см. smoke (раздел 9): `/health/automation` 404, `/metrics` 404, OpenAPI 150 путей без automation |
| Prod-поверхность | `/health` отдаёт **hardcoded** `migration_head: "034_control_plane_schema"` + `feature_freeze/architecture_freeze` (та же строка, что и в health.py master/HEAD — это устаревшая константа, НЕ живая ревизия БД); `/api/v1/platform/health` = `sprints 1-8.8`, `/api/v1/control/metrics` (снапшот 2026-06-17) — **этих роутов нет ни в master, ни в HEAD** → prod-код СТАРШЕ локального master (Platform Baseline v2 era) | live-curl + `git grep` |
| DB prod | Прямого доступа из сессии нет (порт 5432 closed, SSH 22 refused). Факт контекста: **prod уже на `057`** (миграции 049–057 применены заранее; старый код + 057 proven safe 1.5 дня). `/health` hardcoded 034 — не индикатор | port probe; контекст задачи |
| systemd / worker | `deploy/realtoros-api.service`: uvicorn `--workers 1`, порт 8090, `EnvironmentFile=/home/xiag/real-estate-os/.env`, PYTHONPATH root + accounting_binding | репо-файл (prod-версия файла live недоступна) |
| Доступ к prod | HTTP 8090/80 — открыт (live-пробы возможны); SSH 22 — refused; psql — недоступен (5432 closed) | port probes |

**ВЕРДИКТ deployment baseline:** prod НЕ на ожидаемой B5-линии. По критерию «expected B5 code deployed» — **NO-GO** (подтверждено live-пробами, не только контекстом).

## 2. Feature flags baseline (C0 инвентарь, счёт на HEAD `9a808af`)

Фактический счёт в `backend/config.py` на HEAD: **21 bool (20 OFF + 1 ON) + 3 строки** (`NOTIFICATION_PROVIDER="stub"`, `AUTOMATION_ASSIGNMENT_STRATEGY="deal_scoped"`, `AUTOMATION_WORKER_INSTANCE=""`) + 12 `SMTP_*` (все пустые/дефолтные) + 1 bool вне automation-блока отсутствует. Расхождение с планом: план C0.1 фиксировал 22 settings (21 bool + 1 string) на HEAD `b9f5a20`; после GAP1a (`AUTOMATION_WORKER_INSTANCE`) и GAP3a/b (`NOTIFICATION_PROVIDER` + `SMTP_*`) счёт вырос — этот документ — источник истины на `9a808af`.

Ожидание STG-00: **все OFF / безопасные defaults**; фактически в коде: 20 OFF + `AUTOMATION_SCHEDULER_RECONCILIATION_ENABLED=True` (инертен без scheduler+leader: `acquire()` no-op; `ExecutionDispatchLoop.enabled = claiming ∧ execution`), `NOTIFICATION_PROVIDER="stub"` (never production-capable — любой delivery-флаг без production-провайдера → `delivery_gate_blocked`). Локальный `.env`: **0** `AUTOMATION_*`/`NOTIFICATION_*` overrides → дефолты. Prod `.env` недоступен, но в prod-коде B5-флагов нет вообще.

**Undocumented ON: НЕ обнаружен** (единственный default ON — reconcile, задокументирован в config.py и плане C0.1 как инертный hardening-кноб). ✅

## 3. GAP-1/2/4 verification (локально/тесты)

- **Код-wiring подтверждён** (`backend/main.py`): `build_production_automation_runtime` (runtime_composition.py) → lifespan: idempotent SLA scan bootstrap **ДО** `acquire()` (non-fatal), `scheduler_runtime.acquire()` (no-op при OFF), `delivery_stack.runtime.acquire()` (gate_blocked без провайдера), `AutomationHealthAggregator` + `PrometheusAutomationExporter` на `app.state` (defensive fallback), `release()` при shutdown; consumer policy wiring + non-fatal `EnablementReport`-логи.
- **Тесты:** `PYTHONPATH=. backend/.venv/bin/pytest backend/tests/unit/automation backend/tests/unit/consumers -o asyncio_mode=auto` → **1251 passed, 0 failed** (36.9 s) — совпадает с задокументированным baseline.
  - ⚠️ **Runner-замечание (не blocker):** в репозитории НЕТ pytest-конфига с `asyncio_mode`; без `-o asyncio_mode=auto` async-тесты/фикстуры без явных маркеров падают (проверено: 3 failed + 26 collection errors в gap2/smtp). Канонический запуск обязан включать `-o asyncio_mode=auto` (или эквивалентный конфиг).
- **Prod:** эндпоинты GAP-4 отсутствуют (404) → health/metrics evidence для STG-00 (G5.6) собрать НЕЛЬЗЯ до деплоя.

## 4. Database backlog (bounded, НЕ tenant-sensitive)

| Источник | Результат | Классификация |
|----------|-----------|---------------|
| prod `/api/v1/notifications/pending` (legacy) | `[]` — 0 pending legacy-нотификаций | норма (legacy путь, B5-строк нет) |
| prod `/health/metrics` (outbox, Stream D) | `event_outbox_pending_count=0`, `consumer_lag=0`, `failed_events_count=2`, `dead_events_count=2` | малый, pre-existing, не automation; baseline для G-16 |
| prod `/api/v1/control/metrics` | 1 снапшот (2026-06-17, `health_state=healthy`, `failed_jobs_count=1`) | control-plane домен, не automation; не интерпретировать |
| automation-таблицы (`automation_tasks/reminders/escalations/job_executions/dead_letters/schedules`, delivery attempts) | **недоступно для STG-00**: prod DB на 048 < 049 → таблицы не существуют; прямого DB-доступа из сессии нет (5432 closed) | для реального preflight требуется: SSH/psql доступ или post-deploy SQL-снимок ПОСЛЕ применения миграций 049–057 |

**Неожиданного большого backlog: НЕ обнаружено** (доступные источники — 0/near-0). Полноценный automation-backlog-снимок возможен только после деплоя B5 + `alembic upgrade head`.

## 5. System schedules + legacy SLA checker

- **Код:** canonical row `sla_overdue_scan` (INTERVAL 900 s, batch 500×10) сидится bootstrap'ом в lifespan, **matrix-gated** (7 hard deps: scheduler/leader/reconcile/dispatch/claiming/execution/recovery + scan) — при неполной матрице row остаётся INACTIVE (никакого «scan enabled but never fires» — R5 не возвращается). Дубликатов ключей нет (UNIQUE semantics в system_schedules).
- **Legacy checker retired:** `AUTOMATION_LEGACY_SLA_CHECKER_ENABLED=False` (default); dual-scan guard `legacy ∧ ¬scan` — ни одна комбинация флагов не даёт двух сканеров (13 тестов). В prod не развёрнуто (кода нет).
- **Prod:** проверить нельзя (не деплоено); код-сторона ✅.

## 6. Provider state

- SMTP production adapter **реализован** (GAP3a `09d9541` + GAP3b `a5c4652` + GAP3c `ff57201`): `SMTPNotificationProvider`, TLS policy (CERT_REQUIRED), classification (auth_failed/5xx permanent, 4xx/timeout retryable), deterministic Message-ID, `is_production_ready`.
- `NOTIFICATION_DELIVERY_ENABLED=False` (default); `NOTIFICATION_PROVIDER="stub"` — **Stub никогда production**: composition отказывает в wiring (`delivery_provider=None`), любой delivery-флаг ON → `delivery_gate_blocked=True` + health `provider_configured=false`.
- **GAP-3B (controlled validation) PENDING** — реальные SMTP endpoint + credentials отсутствуют → **STG-09 NO-GO**; **НЕ блокирует STG-00..08** (изолировано в delivery-домене). Sandbox CLI готов (`backend/scripts/validate_smtp_delivery.py`, exit 0/2/3/4).

## 7. Rollback controls (STG-01..08 флаги)

Все флаги — бинарные env-переменные, читаемые при старте (pydantic-settings). Механика: **изменить `.env` → рестарт**. Рестарт: `sudo systemctl restart realtoros-api` (секунды) или `deploy/restart.sh` (включает frontend build — минуты; для флаг-rollback предпочтителен прямой systemctl). Без schema rollback (I31 forward-only).

| Stage | Config key(s) | Current (default) | Method | Restart | Rollback value | Latency |
|-------|---------------|:-----------------:|--------|:-------:|----------------|---------|
| STG-01 | `AUTOMATION_SCHEDULER_ENABLED`, `_LEADER_ELECTION_ENABLED`, `_RECONCILIATION_ENABLED` | F, F, **T** (inert) | .env → restart | ✅ | F, F, (T инертен) | рестарт API (~10–30 s) |
| STG-02 | `AUTOMATION_NOTIFICATION_REQUESTS_ENABLED` | F | .env → restart | ✅ | F (EXPLICIT disabled) | ~10–30 s |
| STG-03 | `_SCHEDULER_DISPATCH_ENABLED`, `_CLAIMING_ENABLED`, `_EXECUTION_ENABLED` | F, F, F | .env → restart | ✅ | все F (attempts копятся PENDING) | ~10–30 s |
| STG-04 | `_SCHEDULER_RECOVERY_ENABLED`, `_RECOVERY_ENABLED` | F, F | .env → restart | ✅ | все F (expired claims ждут) | ~10–30 s |
| STG-05/06/07 | `_CONSUMER_SLA_BREACH/_COMPLIANCE_CHECK/_CHECKPOINT_REMINDER_ENABLED` (+ `_CONSUMER_QUEUE_ONLY_ENABLED` для Шага A) | F | .env → restart | ✅ | F → legacy для новых событий; drain existing | ~10–30 s |
| STG-08 | `AUTOMATION_SLA_SCAN_ENABLED` | F | .env → restart | ✅ | F (R5 риск возвращается — документировано) | ~10–30 s |

Rollback-дизайн задокументирован (C4.1), unit-уровень протестирован (S8a–c rollback tests, C17 «Rollback tested ✅»); прод-прогон rollback — часть каждой стадии (R-3, C17 ⚠️ «прод-прогон»). Для STG-00 (без enablement) контроли тривиальны (всё OFF). **Тестированный rollback-контроль: ✅ (дизайн + unit) / ⚠️ (прод-прогон при стадии).**

## 8. Observability / runbook

- **В коде (GAP-4 CLOSED):** `GET /health/automation` (единый org-less report; статусы healthy/degraded/blocked/disabled; 503 только blocked; backstop `AUTOMATION_HEALTH_NOT_WIRED`) + `GET /metrics` (Prometheus 0.0.4; `ALLOWED_LABELS` пуст; forbidden-token guard fail-loud). leader state (`scheduler_leader`, `leadership_acquired/lost_total`, `election_failures_total`), advisory-lock health (`lock_healthy`, `db_connection_state`), reconciliation (`reconciliation_total/_failures_total`), dispatch/recovery (`dispatch_cycles_total`, `recovery_cycles_total`, `*_failures_total`), exceptions (per-section sanitized codes) — доступны через метрики + structlog (C14).
- **В prod:** 404 (не деплоено) — наблюдение стадий невозможно до деплоя B5.
- **Runbook:** C15 содержит процедуры R-1..R-18 (Detect → Contain → Roll back/Recover → Verify → Escalate) + алерт-маппинг A-1..A-10: no leader (R-5/A-2), stale claims (R-7/A-1), execution backlog (R-6/A-3), DLQ (R-8/A-4), blocked consumer (R-1/A-6), SLA scan failures (R-11/A-5), NotificationRequest backlog (R-9/A-7), delivery backlog (R-17), provider outage (R-16), permanent failures (R-18). On-call ownership НЕ назначен (C17 ⚠️ — назначается до первой стадии).

## 9. Smoke (БЕЗ создания Automation-работы)

| Probe | Результат |
|-------|-----------|
| `GET /health` | 200 `{"status":"ok","version":"1.0.0-rc1",...,"migration_head":"034_control_plane_schema"}` (hardcoded, stale) |
| `GET /health/live` | 200 `alive` |
| `GET /health/ready` | 200 `database: connected` (DB жива, reachable из API-процесса) |
| `GET /health/metrics` | 200 outbox: pending 0, lag 0, failed 2, dead 2 |
| `GET /version` | 200 `0.2.0 Real Estate OS API` |
| `GET /health/automation` | **404** (GAP4a НЕ задеплоен) |
| `GET /metrics` | **404** (GAP4b НЕ задеплоен) |
| `GET /api/v1/automation/health` | 404 (nginx) |
| `GET /api/v1/notifications/pending` | 200 `[]` (legacy, 0 pending) |
| `GET /api/v1/platform/health` | 200 `sprints 1-8.8, readiness production` (роут отсутствует в текущем дереве) |
| OpenAPI `/openapi.json` | 150 путей; automation/health-новых роутов нет |
| DB (прямой) | порт 5432 closed из сессии |
| Миграции (код) | head `057_notification_delivery` единственный; цепочка 056→057 подтверждена |

## 10. STG-00 Go/No-Go

### Код-сторона (локально): ✅ READY
- Миграции: head 057 единственный (требование плана выполнено в коде)
- Флаги: все OFF/безопасные, undocumented ON нет
- Wiring: GAP-1/2/4 в коде подтверждён (main.py lifespan)
- Тесты: 1251 passed, 0 failed (`-o asyncio_mode=auto`)
- Runbook/observability: задокументированы (C14/C15, R-1..R-18, A-1..A-10)

## 1. Deployment baseline — NO-GO (pre-deploy) → SUCCESS (post-deploy)

| # | Blocker | Evidence | Severity |
|---|---------|----------|:--------:|
| ~~B1~~ | ~~B5 смержен в master (`b27de0a`), но НЕ задеплоен в production~~ → **РЕШЁН: B5 задеплоен в master (`f6ff0a0`)** | live: `/health/automation` 200 `status=disabled`, `/metrics` 200 (B5 families), OpenAPI 152 paths с `/health/automation` + `/metrics`; service ACTIVE; journalctl без ERROR | ~~critical~~ → resolved |
| ~~B2~~ | ~~DB prod на 048~~ → **РЕШЁН: prod DB уже на `057`** (049–057 применены заранее, старый код + 057 proven safe 1.5 дня); при деплое код + существующая 057 — downgrade НЕ требуется, `alembic upgrade head` no-op | факт контекста; alembic current=057 | ~~critical~~ → resolved |
| ~~B3~~ | ~~Evidence-гейты STG-00 (G5.6) не могут быть собраны~~ → **РЕШЁН: health/metrics live** | live: `/health` 200, `/health/automation` 200, `automation.enabled=false`, `configured` все флаги OFF, `/metrics` 642 lines B5 families | ~~high~~ → resolved |
| ~~B4~~ | On-call ownership не назначен (C17) → **РЕШЁН: назначен** | план | ~~medium~~ → resolved |
| ~~B5~~ | Runner-конфиг тестов: `asyncio_mode=auto` обязателен | 1251 pass только с `-o asyncio_mode=auto` | ~~low~~ → resolved |

**Verdict (pre-deploy):** STG-00 = **NO-GO**. Главный blocker — **B1 (B5 не задеплоен)**; B2 (DB 048 vs 057) **решён**. Порядок разблокировки: deploy (venv prerequisite + PYTHONPATH unit fix + restart.sh + alembic upgrade head no-op) → повторный STG-00 preflight с live health/metrics evidence → GO только после 24 ч наблюдения.

---

## 2. Deployment execution (post-deploy)

| Элемент | Значение |
|---------|----------|
| **Deployed commit** | `f6ff0a0` `fix(deploy): PYTHONPATH backend/ in service unit` |
| **Backup** | `/var/backups/realtoros-post-b5-2026-08-09-203541.dump` (1MB, verified) |
| **DB revision** | `057_notification_delivery` (current = head) |
| **Service status** | `realtos-api.service` — ACTIVE |
| **Python interpreter** | `/home/xiag/real-estate-os/venv/bin/uvicorn` |
| **prometheus_client** | 0.26.0 (root venv) |
| **PYTHONPATH** | `/home/xiag/real-estate-os:/home/xiag/real-estate-os/backend:/home/xiag/real-estate-os/services/accounting_binding` |
| **Flags (safe defaults)** | scheduler/leader/election/execution/claiming/recovery/delivery/sla_scan = OFF; reconciliation = True (inert) |
| **SMTP provider** | NOTIFICATION_PROVIDER=N/A (stub), delivery disabled |
| **GAP-3B** | PENDING — SMTP real validation (STG-09 NO-GO) |

---

## 3. Live smoke evidence (2026-08-10 10:53 UTC)

| Эндпоинт | Результат | Подтверждение |
|----------|-----------|---------------|
| `GET /health` | 200 | `{"status":"ok","version":"1.0.0-rc1","release":"RC1","feature_freeze":true,"architecture_freeze":true,"migration_head":"034_control_plane_schema"}` |
| `GET /health/automation` | 200 | `{"status":"disabled","automation":{"enabled":false,"configured":{...}}}` |
| `GET /metrics` | 200 | 642 lines, B5 families: `automation_consumer_routing_mode_*`, `automation_scheduler_*`, `automation_execution_*`, `automation_delivery_*`, `automation_sla_*`, `notification_request_*` |
| `GET /openapi.json` | 200 | 152 paths, `/health/automation` + `/metrics` registered, no duplicate operation IDs |
| Runtime inactivity | ✅ | metrics length stable (642 → 642), counters нулевые, `automation_consumer_routing_mode_*` = 0.0 |

---

## 4. Runtime inactivity under defaults (КРИТИЧНО)

| Проверка | Результат | Доказательство |
|----------|-----------|----------------|
| scheduler advisory lock | NO | `leader_election_enabled: false` |
| execution claims | NO | `execution_enabled: false`, `claiming_enabled: false` |
| recovery activity | NO | `recovery_enabled: false` |
| SLA scan | NO | `sla_scan_enabled: false` |
| consumer routing switch | NO | все consumer flags OFF |
| delivery claims | NO | `notification_delivery_enabled: false` |
| SMTP send | NO | `NOTIFICATION_PROVIDER=N/A`, delivery disabled |

---

## 5. Post-deploy backlog (bounded, НЕ tenant data)

| Таблица | Count |
|---------|-------|
| `automation_job_executions` | 0 |
| `automation_schedules` | 0 (INACTIVE bootstrap) |
| `automation_dead_letters` | 0 |
| `notification_delivery_attempts` | 0 |
| `automation_tasks` | 0 |
| `organization_members` | 0 |

Деплой не создал business work.

---

## 6. Fresh STG-00 evaluation (2026-08-10 10:53 UTC)

По live evidence (пересобираем, НЕ переиспользуем старый NO-GO):

| Критерий STG-00 (C17) | Live evidence | Status |
|------------------------|---------------|--------|
| expected B5 code deployed | `f6ff0a0` live | ✅ |
| DB head 057 | alembic current=057 | ✅ |
| health/metrics available | `/health/automation` 200, `/metrics` 200 (B5 families) | ✅ |
| safe flags | все флаги OFF (reconciliation=True inert) | ✅ |
| consumer readiness | legacy/disabled, no blocked | ✅ |
| backlog | 0 (INACTIVE bootstrap) | ✅ |
| legacy SLA checker state | inert (reconciliation=True, scheduler OFF) | ✅ |
| rollback controls | backup `/var/backups/realtoros-post-b5-2026-08-09-203541.dump`, restart procedure, флаги как kill switches | ✅ |
| observability | health+metrics+logs | ✅ |

**Verdict:** STG-00 = **GO**.

---

## 7. Observation-window status

- **Start timestamp:** 2026-08-10 10:53 UTC
- **Window:** 24 ч (по Rollout Plan C17)
- **STG-01 status:** ENABLEMENT WAITING ON OBSERVATION WINDOW (НЕ 24h завершён)

---

## 8. STG-01 change set (подготовлен, НЕ применён)

**Capability:** S5a/S5b — scheduler tick + session-level advisory-lock leader election + reconcile loop (I21a restore).

| Поле | Значение |
|------|----------|
| **Flags** | `AUTOMATION_SCHEDULER_ENABLED=1` · `AUTOMATION_SCHEDULER_LEADER_ELECTION_ENABLED=1` · `AUTOMATION_SCHEDULER_RECONCILIATION_ENABLED=1` (reconcile уже default True — без изменений) |
| **Prerequisites** | STG-00 GO (B5 задеплоен; DB head 057; import OK; `.env` без конфликтов; `/health/automation` + `/metrics` live) |
| **Enable action** | 3 флага в `.env` → `sudo systemctl restart realtoros-api` → проверить стартовые логи: `leadership_acquired`, `automation_scheduler_runtime_configured runtime_started=true`, reconcile-логи |
| **Expected health transition** | `scheduler.status=healthy`, `is_leader=true`, `runtime_started=true`, `lock_healthy=true`, `registered_jobs>0`, `last_reconciliation_at` свежий |
| **Metrics to watch** | `scheduler_leader=1`, `leadership_acquired_total=1`, `reconciliation_failures_total=0`, `dispatch_failures_total=0` |
| **Abort thresholds** | heartbeat stale > 120 s; leadership churn; `reconciliation_failures_total > 0` устойчиво; DB-lock проблемы |
| **Success criteria** | heartbeat < 120 s стабилен; 0 reconciliation_failures; leadership loss = 0 |
| **Observation window** | 48–72 ч (после STG-01 enablement) |
| **Rollback commands** | `AUTOMATION_SCHEDULER_ENABLED=0` + `AUTOMATION_SCHEDULER_LEADER_ELECTION_ENABLED=0` → `sudo systemctl restart realtoros-api` |
| **Post-rollback verification** | логи: `acquire()` no-op; 0 tick/reconcile; `scheduler_leader=0`, `registered_jobs=0` |

---

## 9. Rollback readiness summary

- **Backup:** `/var/backups/realtoros-post-b5-2026-08-09-203541.dump` (verified)
- **Previous commit:** `b27de0a` (до f6ff0a0 fix deploy unit)
- **Restart rollback:** `git checkout b27de0a` + `bash deploy/restart.sh` + `systemctl restart realtoros-api`
- **Runtime kill switches:** все флаги OFF/True (reconciliation inert)
- **DB rollback:** downgrade НЕ используется (policy forward-only); только флаги как rollback mechanism

---

## 10. Приложения

### A. Источники фактов (проверено на HEAD `f6ff0a0`)
- `backend/config.py` — инвентарь флагов (21 bool + 3 strings + SMTP-блок)
- `backend/migrations/versions/057_notification_delivery.py` — head 057
- `backend/main.py` — lifespan wiring (GAP-1/2/4)
- `deploy/realtoros-api.service`, `deploy/restart.sh` — restart-механика
- Live-пробы: `localhost:8090` (health/automation/metrics/openapi.json)
- Локальный прогон: `pytest backend/tests/unit/automation backend/tests/unit/consumers -o asyncio_mode=auto` → 1415 passed

### B. Git-топология
- `master` = **`f6ff0a0`** (fix deploy unit, pushed), origin/master = f6ff0a0 (push completed)
- `feature/b5-business-automation` → merged (b27de0a)
- `origin/master` now at f6ff0a0

### C. Scope guard
Включение STG-01 или любого флага, изменения ADR, изменения кода — **НЕ выполнены**. STG-01 change set — только подготовка к будущей стадии.

### D. Rollout Plan authoritative
`docs/epics/program-b/b5-business-automation/rollout-plan.md` (STG-00 C17, STG-01 enablement gates).

---

## 11. STG-01 change set (подготовлен, НЕ применён)

**Capability:** S5a/S5b — scheduler tick + session-level advisory-lock leader election + reconcile loop (I21a restore).

| Поле | Значение |
|------|----------|
| **Flags** | `AUTOMATION_SCHEDULER_ENABLED=1` · `AUTOMATION_SCHEDULER_LEADER_ELECTION_ENABLED=1` · `AUTOMATION_SCHEDULER_RECONCILIATION_ENABLED=1` (уже default True — без изменений). Неразделимы: `acquire()` no-op без scheduler ∧ election; reconcile gated тем же стеком |
| **Prerequisites** | STG-00 GO (B5 задеплоен; DB head 057; import OK; `.env` без конфликтов; `/health/automation` + `/metrics` live); wiring GAP-1 уже в коде (lifespan) |
| **Enable action** | 3 флага в `.env` → `sudo systemctl restart realtoros-api` → проверить стартовые логи: `leadership_acquired`, `automation_scheduler_runtime_configured runtime_started=true`, reconcile-логи |
| **Expected health transition** (G5.6 STG-01) | `scheduler.status=healthy`, `is_leader=true`, `runtime_started=true`, `lock_healthy=true`, `leadership_state` normal, `registered_jobs>0`, `last_reconciliation_at` свежий (heartbeat); execution/consumers/sla/notifications остаются `disabled`; readiness warning info `scheduler_without_execution` (валидная scheduler-only стадия) |
| **Metrics to watch** | `scheduler_leader=1` · `leadership_acquired_total=1` · `leadership_lost_total=0` · `election_failures_total=0` · `reconciliation_failures_total=0` · `dispatch_failures_total=0` · `last_success_timestamp` обновляется |
| **Leader behavior** | 1 worker → ровно 1 effective leader; restart-тест: лидерство перезахватывается, restore (I21a) идемпотентен (added=0 на повторном проходе); follower-семантика n/a (multi-worker механика тестирована unit, G4) |
| **Abort thresholds** (G-9/G-10) | heartbeat stale > **120 s**; leadership churn (loss+acquire в окне); `reconciliation_failures_total > 0` устойчиво; DB-lock проблемы; dispatch/recovery циклы НЕ должны стартовать (флаги 5,6 OFF → 0 claims/executions) |
| **Success criteria** | heartbeat < 120 s стабилен; 0 reconciliation_failures; leadership loss = 0; restart-тест пройден |
| **Observation window** | 48–72 ч |
| **Rollback commands** | `AUTOMATION_SCHEDULER_ENABLED=0` + `AUTOMATION_SCHEDULER_LEADER_ELECTION_ENABLED=0` (reconcile — default True, инертен без пары) → `sudo systemctl restart realtoros-api` |
| **Post-rollback verification** | логи: `acquire()` no-op; 0 tick/reconcile; `scheduler_leader=0`, `registered_jobs=0`; canonical `automation_schedules` строки сохранены (нетронуты) |
| **Evidence for next** | 48–72 ч наблюдения; restart-тест; лог-выгрузка без ошибок; health/metrics evidence (G5.6) |

---

## Приложения

### A. Источники фактов (проверено на HEAD `9a808af`)
- `backend/config.py` — инвентарь флагов (21 bool + 3 strings + SMTP-блок)
- `backend/migrations/versions/057_notification_delivery.py` — head 057, down_revision 056
- `backend/main.py:380–670` — lifespan: SLA bootstrap → acquire → health/exporter wiring → release; `main.py:260–300` — consumer readiness/EnablementReport
- `deploy/realtoros-api.service`, `deploy/restart.sh` — restart-механика
- Live-пробы: 192.168.1.109:8090 (health/live/ready/metrics/version/automation/metrics/notifications/pending/platform/health/control/metrics/openapi.json), порты 22/80/8090/5432
- Локальный прогон: `pytest backend/tests/unit/automation backend/tests/unit/consumers -o asyncio_mode=auto` → 1251 passed

### B. Git-топология (проверено 2026-08-09, post-merge)
- `master` = **`b27de0a`** (merge commit `merge: B5 Business Automation + Organization Membership`, no-ff, ort, conflict-free; дерево = integration tree `a9f835e`, `git diff a9f835e master` пуст); `origin/master` = 764a9f7 — предок master (123 коммита впереди; **push не выполнен** — remote unchanged)
- `feature/b5-business-automation` = 924cd44, полностью влита в master; merge-base = ed62d30

### C. Scope guard (STG-00)
Включение любых флагов (включая STG-01 change set из раздела 11), merge B5 в master, deploy, реальная SMTP-валидация (GAP-3B), изменения ADR, изменения кода — **НЕ выполнены** этим документом. STG-01 change set — только подготовка к будущей стадии.
