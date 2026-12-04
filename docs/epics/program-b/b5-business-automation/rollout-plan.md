# B5 Production Rollout Plan — Part 1 (C0–C2) + Part 2 (C3–C7)

> **Historical record.** Any `alembic upgrade head` step below is historical context, not a supported install step — see `backend/migrations/README`.

> **Status:** Class C — операционное enablement-планирование (НЕ архитектура, НЕ код)
> **Branch:** `feature/b5-business-automation` · **HEAD:** `27122c4` (part 1 commit) · **DB head:** `057`
> **Scope (part 1):** C0 readiness audit · C1 dependency DAG · C2 rollout stages (STG-00..10).
> **Scope (part 2, этот документ):** C3 safety gates · C4 rollback design · C5 legacy coexistence · C6 scheduler rollout · C7 execution rollout.
> **Часть 3 (C8–C18: DLQ-операции, runbooks, alerting, provider enablement, API rollout, membership swap) — вне scope.**
> **Часть 4 (GAP-2 closure, этот коммит):** consumer runtime readiness policy — dependency matrix, fail-closed routing (BLOCKED → legacy), explicit queue-only (`AUTOMATION_CONSUMER_QUEUE_ONLY_ENABLED`), startup validation (`EnablementReport`), stage mapping STG-00..08, rollback behavior. GAP-2 CLOSED (GAP2a `b9f5a20` + GAP2b).
> **Часть 5 (GAP-4 closure, этот коммит):** публичный automation health `GET /health/automation` (GAP4a `c5e1eb5`), Prometheus-экспорт `GET /metrics` (GAP4b `f7693b0`), операционные процедуры + алерт-маппинг (GAP4c). GAP-4 CLOSED (после acceptance); GAP-3 остаётся OPEN.
> **Часть 6 (GAP-3 closure, этот коммит):** production SMTP provider adapter + gate evaluation — provider configuration reference (`NOTIFICATION_PROVIDER`, `SMTP_*`), TLS policy + secret requirements, retry classification (2xx/4xx/5xx, auth permanent), Message-ID/idempotency + uncertainty window, sandbox validation procedure (`backend/scripts/validate_smtp_delivery.py`), STG-09 Go/No-Go criteria, GAP record. **GAP-3A (adapter impl) CLOSED** (GAP3a `09d9541` + GAP3b `a5c4652` + GAP3c `ff57201`); **GAP-3B (controlled validation) PENDING**; **GAP-3C (production enablement) PENDING** — STG-09 NO-GO до реальной credential validation.
> **Дата:** 2026-08-09 (part 1/2) / 2026-08-09 (part 3) / 2026-08-09 (part 4) / 2026-08-09 (part 5) / 2026-08-09 (part 6)
>
> Опорные документы: `implementation-plan.md` §15 (flag matrix), §16 (test strategy), §17 (operational readiness);
> `implementation-tracker.md` §G8 (readiness A/B/C); `p6-sla-audit.md` §11 (P6c legacy retirement);
> `p6b-sla-scan-schedule.md` (dependency matrix); `nd1-delivery-audit.md` (delivery decisions);
> ADR-043 (accepted, Gate G8), ADR-054 (accepted).

---

## C0 — Production readiness audit

### C0.1 Инвентарь feature flags — **фактическое число: 22** (21 bool + 1 string)

**Проверено по `backend/config.py` на HEAD `b9f5a20` (после GAP2a).** Из 21 булевого флага **20 default OFF, 1 default ON** (`AUTOMATION_SCHEDULER_RECONCILIATION_ENABLED=True`), плюс 1 enum-строка (`AUTOMATION_ASSIGNMENT_STRATEGY="deal_scoped"`). Флаг №22 (`AUTOMATION_CONSUMER_QUEUE_ONLY_ENABLED`, default OFF) добавлен GAP2a (`b9f5a20`) — явный контроль write-only стадии наблюдения (C8.2 Шаг A, ЧАСТЬ 4).
**Расхождение с tracker §G8:** там указано «17 runtime-флагов default OFF» — число устарело; до GAP2a фактически 21 setting (20 bool + 1 string), после GAP2a — 22 (21 bool + 1 string) (этот документ — источник истины).

Обозначения: **reader(s)** = production-код, читающий флаг (проверено grep-аудитом, без тестов); **capability** = что включает; **removal** = условие удаления (из config.py комментариев / plan §15); **indep** = можно ли включать изолированно от других флагов.

| # | Flag (env) | Default | Capability (план §15) | Production readers | Зависимости (hard) | Observability | Rollback | Removal condition | Indep |
|---|-----------|:-------:|-----------------------|--------------------|--------------------|---------------|----------|-------------------|:-----:|
| 1 | `AUTOMATION_PERSISTENCE_ENABLED` | `False` | `automation.persistence` — декларация: миграции 049–052 применены, модели/репо активны | **нет** (0 production readers; модели активны всегда) | — | — | откат миграций (I31) | G1 пройден; DDL в проде | ✅ (декларативен, runtime-инертен) |
| 2 | `AUTOMATION_SCHEDULER_ENABLED` | `False` | `automation.scheduler` — S5 master switch: ScheduleService tick + restore | `system_schedules.py` (hard-dep matrix), `notification_delivery_runtime.py` (matrix); **runtime НЕ стартуется в проде** (см. C0.2) | — (включается один) | `tick_*` логи, `automation_scheduler_last_tick`, leader gauge | выключить флаг → runtime не стартует | G4 пройден | ✅ (флаг сам по себе инертен без wiring) |
| 3 | `AUTOMATION_SCHEDULER_LEADER_ELECTION_ENABLED` | `False` | `automation.scheduler-leader` — S5a session-level advisory-lock leader election | те же matrix-файлы | scheduler (2) — `acquire()` no-op без обоих | leadership counters/gauges | выключить → никогда leader | G4 пройден | ❌ неразделим с (2): `acquire()` требует оба |
| 4 | `AUTOMATION_SCHEDULER_RECONCILIATION_ENABLED` | **`True`** | `automation.scheduler-reconcile` — S5b reconcile loop + I21a restore | matrix-файлы; default ON (S5b зашит под scheduler+leader) | scheduler (2) + leader (3) | `reconciliation_total`/`_failures_total` | выключить → reconcile не бежит | hardening/rollback knob | ❌ неразделим с (2)+(3) |
| 5 | `AUTOMATION_SCHEDULER_DISPATCH_ENABLED` | `False` | `automation.scheduler-dispatch` — S5c bounded execution dispatch cycle | **только docstring** `scheduler.py` (runtime unwired) | claiming (17) + execution (16) — `ExecutionDispatchLoop.enabled = claiming ∧ execution` | `dispatch_cycles_total`/`_failures_total` | выключить → dispatch цикл не бежит | G4 пройден | ❌ неразделим с (16)+(17) |
| 6 | `AUTOMATION_SCHEDULER_RECOVERY_ENABLED` | `False` | `automation.scheduler-recovery` — S5c expired-claim recovery cycle | **только docstring** `scheduler.py` (runtime unwired) | recovery (18) — `ExpiredClaimRecoveryLoop` | `recovery_cycles_total`/`_failures_total` | выключить → recovery цикл не бежит | G4 пройден | ❌ неразделим с (18) |
| 7 | `AUTOMATION_SLA_SCAN_ENABLED` | `False` | `automation.sla-scan` — P6b backup breach scan + system schedule `sla_overdue_scan` | `main.py` (dual-scan guard), `system_schedules.py` (hard-dep matrix), `sla_scan.py` bootstrap | **matrix из 7 hard deps** (2,3,4,16,17,18,7) — bootstrap активирует canonical row только при `ok=True`; `full_b5_loop` доп. требует sla_breach consumer (19) | `automation_overdue_backlog`, scan логи | флаг off → реактивная детекция как сегодня (R5 риск возвращается — документировано) | G5 пройден; SLA-контур operational | ❌ (matrix) |
| 8 | `AUTOMATION_LEGACY_SLA_CHECKER_ENABLED` | `False` | `automation.legacy-sla-checker` — P6c rollback path: регистрация `sla-overdue-checker` | `main.py` (`legacy_sla_checker_registration_enabled` — dual-scan guard) | guard: регистрация ТОЛЬКО при `legacy=ON ∧ scan=OFF` (никогда оба сканера) | `legacy_sla_checker_*` логи | OFF default (retired); ON+scan OFF = до-retirement поведение | G5 + full rollout | ✅ (rollback-only флаг; штатно не включается) |
| 9 | `AUTOMATION_NOTIFICATION_DISPATCH_ENABLED` | `False` | `automation.notify` (plan) — notification-request writer | **нет** (0 production readers; vestigial/reserved) | — | — | — | G6/G7 | ✅ (включать нечего — код не читает) |
| 10 | `AUTOMATION_NOTIFICATION_REQUESTS_ENABLED` | `False` | `automation.notification-requests` — S7 N1 production `NotificationGateway` writer | `notification_gateway.py` (`enabled=`), `errors.py` (`NotificationRequestsDisabled`) | — (включается один; OFF = EXPLICIT disabled mode, не silent drop) | `notification_requests_created_total`/`_deduplicated_total`/`_failures_total`, pending gauge | OFF → gateway raises `NotificationRequestsDisabled` | G6/G7 | ✅ (безопасен: запросы копятся PENDING, доставки нет) |
| 11 | `NOTIFICATION_DELIVERY_ENABLED` | `False` | `automation.notification-delivery` — ND1 umbrella: delivery worker (claim+send) | `notification_delivery_runtime.py` matrix, `notification_delivery_service.py` flags | scheduler stack (2,3,4) + claiming (12) — matrix ND4 | `notification_claimed_total`, `notification_sent_total`, due/backlog gauges | OFF → rows accumulate pending (как сегодня) | G6/G7 | ❌ неразделим с (12) — worker без claiming не берёт строки |
| 12 | `NOTIFICATION_DELIVERY_CLAIMING_ENABLED` | `False` | `automation.notification-claiming` — claim/attempt lifecycle | те же | delivery (11) | `notification_claim_conflict_total` | OFF → worker не берёт строки | вместе с delivery | ❌ неразделим с (11) |
| 13 | `NOTIFICATION_DELIVERY_RECOVERY_ENABLED` | `False` | `automation.notification-recovery` — expired-claim recovery + re-claim | те же | delivery (11) | `notification_recovered_total`, stale-claim gauge | OFF → expired claims ждут ручного вмешательства | вместе с delivery | ❌ неразделим с (11) |
| 14 | `AUTOMATION_ASSIGNMENT_STRATEGY` | `"deal_scoped"` | `automation.assignment-strategy` — провайдер назначений C vs B (ADR-054 membership) | `assignment_service.py` (**0 production callers** — адаптеры строят `TaskOrchestratorService` без `assignment_service`; единственный prod `AssignmentService()` — legacy `autonomous_services`) | — | `assignment_fallback_system`, `role_pool_unscoped` | переключение провайдера без кода | G6: membership в проде → default `membership` | ✅ (но переключение бессмысленно до wiring assign_* callers) |
| 15 | `AUTOMATION_DLQ_REPLAY_ENABLED` | `False` | `automation.dlq-replay` — DLQ resolve RETRY API (P9) | **нет** (0 production readers; API не реализован — P9 backlog) | API P9 (не реализован) | — | OFF → DLQ только читается | G7 | ✅ (включать нечего) |
| 16 | `AUTOMATION_EXECUTION_ENABLED` | `False` | `automation.execution` — S6 `execute_claimed_work` (handler run + row mutation) | `system_schedules.py` matrix, `composition.py` → `ExecutionFeatureFlags` (через consumer adapters; **GAP2a**: реальное значение передаётся через `ConsumerRuntimePolicy`) | — | `job_*` counters, `execution_due_count` | OFF → `DISABLED` result, no handler call | G4; execution loop operational | ✅ (без dispatch цикла инертен) |
| 17 | `AUTOMATION_CLAIMING_ENABLED` | `False` | `automation.claiming` — S6 `claim_due` (SKIP LOCKED) | те же | — | `claimed_total`, `claim_latency` | OFF → explicit empty batch | G4 | ✅ (без dispatch цикла инертен) |
| 18 | `AUTOMATION_RECOVERY_ENABLED` | `False` | `automation.recovery` — S8 expired-claim recovery + DLQ writer | `system_schedules.py` matrix, `recovery_service.py`, `composition.py` | — | `recovered_total`, `dead_lettered_total`, `stale_claim_count`, `dead_letter_backlog` | OFF → recovery никогда не мутирует строки; DLQ writer при этом живёт под execution (poison ack не глотается) | G7 | ✅ (без recovery цикла инертен) |
| 19 | `AUTOMATION_CONSUMER_SLA_BREACH_ENABLED` | `False` | `automation.consumer.sla-breach` — S8a: `sla.breached` → B5 runtime (idempotent ESCALATION task + durable attempt) | `main.py:167` (consumer `b5_enabled=`), consumer class docstring | execution stack (16,17,18) — для исполнения attempt; notification-requests (10) — для escalation-нотификации; **GAP-2 CLOSED**: флаги передаются через `ConsumerRuntimePolicy` — ON без chain → BLOCKED (legacy) или QUEUE_ONLY (явный, GAP2a) | task/attempt/audit логи, `automation_jobs_total` | OFF → legacy notification path (M3 coexistence), без schema rollback | G6 (consumers migrated) | ✅ (сам по себе безопасен: durable writes, ничего не исполняется) |
| 20 | `AUTOMATION_CONSUMER_COMPLIANCE_CHECK_ENABLED` | `False` | `automation.consumer.compliance-check` — S8b: `compliance.check_failed` → B5 runtime (COMPLIANCE_REVIEW task, CREATE_TASK only, **без notification**) | `main.py:181`, consumer docstring | execution stack (16,17,18) | те же | OFF → legacy path | G6 | ✅ |
| 21 | `AUTOMATION_CONSUMER_CHECKPOINT_REMINDER_ENABLED` | `False` | `automation.consumer.checkpoint-reminder` — S8c: `checkpoint.completed` → B5 runtime (STAGE_ENTRY reminder → S3 → S7 notification request; recipient per-deal N3) | `main.py:196`, consumer docstring | execution stack (16,17,18) + **notification-requests (10)** — send_reminder пишет NotificationRequest через gateway | те же + reminder метрики | OFF → legacy path | G6 | ✅ (queue-only безопасен — явный; но send потребует (10)) |
| 22 | `AUTOMATION_CONSUMER_QUEUE_ONLY_ENABLED` | `False` | `automation.consumer.queue-only` — GAP2a: явный write-only стадии наблюдения (C8.2 Шаг A): consumer-флаг ON без полной chain → B5 path персистит durable work, execution OFF; default OFF = fail-closed (BLOCKED → legacy) | `readiness.py` (`from_settings`), `main.py` (policy wiring) | глобальный переключатель для всех 3 consumer'ов (НЕ per-consumer) | `automation_consumer_queue_only_total_<consumer>`, startup summary (`automation_consumer_readiness`) | OFF → BLOCKED (consumer остаётся на legacy) | после GAP-2 rollout (Шаг B) | ✅ (явный, не per-consumer) |

**План §15 vs конфиг — расхождения (зафиксированы):**
- Plan §15 `automation.api` — **флага `AUTOMATION_API_ENABLED` в config.py НЕТ**; API `/api/v1/automation/*` (P9) не реализован — backlog. Эта часть rollout'а API не включает.
- Plan §15 `automation.notify` в конфиге раздвоен: (9) `AUTOMATION_NOTIFICATION_DISPATCH_ENABLED` — vestigial, 0 readers; (10) `AUTOMATION_NOTIFICATION_REQUESTS_ENABLED` — реальный gate S7 N1 writer'а.
- Plan §15 `automation.consumers.<name>` — развёрнут в 3 per-consumer флага (19–21), каждый с независимым legacy-путем (M3 single-active-path).
- План §15 НЕ содержит scheduler-leader/dispatch/recovery, reconcile, legacy-sla-checker, delivery/claiming/recovery — добавлены в ходе реализации (S5a–S5c, P6c, ND1).

### C0.2 Инвентарь окружения

| Компонент | Состояние на HEAD `cccb246` (факт, проверено) | Примечания |
|-----------|-----------------------------------------------|-----------|
| **Migrations** | head **057** (единственный): 049–052 automation schema, 054 org members, 055 execution lifecycle, 056 notification request fields, 057 notification delivery | цепочка 056→057 подтверждена; 047 merge, 048 document intake |
| **Scheduler bootstrap** | В проде стартует legacy APScheduler (`core/scheduler.py` → `main.py:357`); **B5 `AutomationSchedulerRuntime` wire-ится (GAP1a)**: `build_production_automation_runtime` → `acquire()` в lifespan (no-op при флагах OFF), `release()` при shutdown — lifecycle callers в `runtime_composition.py` + `main.py` | S5 runtime конструктивен, протестирован (unit + GAP1b lifecycle, 20 тестов) и подключён к lifespan; флаги 2–6 инертны, пока OFF (defaults) |
| **Leader election** | `LeaderElection` + `PostgresAdvisoryLock` (`postgres_lock.py`) реализованы; **0 production wiring** | в составе конструктивного runtime |
| **Execution worker** | `AutomationExecutionService` + `ExecutionDispatchLoop`/`ExpiredClaimRecoveryLoop` реализованы; запуск — флагами STG-03 (dispatch loop в составе `ProductionAutomationRuntime`, GAP1a); consumer adapter composition получает реальные флаги через `ConsumerRuntimePolicy` (GAP2a) | попытка создаётся durable (`create_attempt` не flag-gated), но claim/execute gated флагами |
| **Recovery / DLQ writer** | `AutomationRecoveryService` — sole writer `automation_dead_letters`; встроен в composition; активируется флагом (18) | recovery цикл (S5c/S8) в проде не запущен |
| **SLA scan** | `build_sla_overdue_scan_handler` + `build_sla_scan_schedule_stack` + `bootstrap_sla_scan_schedule` реализованы (P6b); **lifecycle caller (GAP1a)**: bootstrap вызывается в `main.py` lifespan (idempotent, dependency-matrix gated — при неполной 7-hard-dep матрице row остаётся INACTIVE, `blocked=True`); canonical row `sla_overdue_scan` миграциями НЕ сидится | до полной матрицы row неактивна (никакого «scan enabled but never fires») |
| **Consumer paths** | 3 B5 consumer'а wired в `main.py` (флаг-gated single-active-path M3): `sla_breach`, `compliance_check`, `checkpoint_reminder`; legacy пути нетронуты при OFF | **GAP-2 CLOSED (GAP2a `b9f5a20` + GAP2b, этот коммит)**: каждый consumer и его builder получают immutable `ConsumerRuntimePolicy` (readiness.py) — builder'ы строятся с РЕАЛЬНЫМИ execution/claiming/recovery/notification-requests флагами; ON + полная chain → B5 READY; ON + missing chain + `AUTOMATION_CONSUMER_QUEUE_ONLY_ENABLED=1` → B5 QUEUE_ONLY (явная write-only стадия); ON + missing chain + queue-only OFF → **BLOCKED → consumer остаётся на legacy** (fail-closed, никогда silent write-only) |
| **Notification request writer** | Production `SQLAlchemyNotificationGateway` (S7 N1, flush-only, same-tx) в composition; `enabled=notification_requests_enabled` передаётся через `ConsumerRuntimePolicy` (GAP2a) — при (10)=OFF gateway raises `NotificationRequestsDisabled` (EXPLICIT disabled mode, не silent drop) | включение (10) необходимо до исполнения reminder/escalation work |
| **Delivery runtime** | `build_notification_delivery_runtime` (ND4) реализован; **lifecycle caller (GAP1a)**: ND4 delivery stack wire-ится в composition, `acquire()` в lifespan при delivery-флагах; provider registry/contact reader НЕ wire-атся (stub никогда не подключается) → любой `NOTIFICATION_DELIVERY_*` флаг без production-провайдера = `delivery_gate_blocked=True` + delivery OFF; `not_wired` seam (health `provider_configured=false`, runtime `unsupported_channel`) | доставка в проде не запущена (флаги OFF, defaults); строки копятся PENDING |
| **Provider adapter** | **ТОЛЬКО `StubNotificationProvider`** (non-production, deterministic fake, `provider_type="stub"`); production adapter **OPEN** (класс B enablement, G8-переклассификация) | «доставка проверена» (G6/G7 removal) недостижимо без production-провайдера |
| **systemd / deploy** | `deploy/realtoros-api.service`: uvicorn `--workers 1`, port 8090, `EnvironmentFile=.env`, `PYTHONPATH` (root + accounting_binding), `Restart=always`; `deploy/restart.sh`: build frontend → restart OCR/API/frontend → nginx reload → health checks (`:8090/health`, `:3000`, OCR `:8001`); nginx присутствует | **1 worker** — leader election между процессами не актуальна, но механика multi-worker уже тестирована (G4) |
| **Health checks** | `/health`, `/health/live`, `/health/ready`, `/health/metrics` (outbox backlog), `/version`, **`GET /health/automation` (GAP4a `c5e1eb5`)** — единый org-less automation health report (plan §17.3 контракт; реализован на health-роутере без `/api/v1` префикса — отклонение задокументировано в ЧАСТЬ 5 G5.2) | операционный heartbeat-мониторинг B5 публичен с GAP-4 (ЧАСТЬ 5) |
| **Metrics** | `AutomationMetrics` — **in-memory aggregator** (stdlib, mirror accounting collector); **Prometheus-экспорт `GET /metrics` (GAP4b `f7693b0`)** — канонический text exposition 0.0.4, cardinality guard (`ALLOWED_LABELS` пуст, `FORBIDDEN_METRIC_TOKENS`), counters/gauges/durations из plan §17.2 (включая ND5 delivery metrics: `notification_claimed_total`, `notification_sent_total`, `notification_delivery_due_count`, `notification_backlog_age`, …) | внешний сбор (Prometheus) активен с GAP-4 (ЧАСТЬ 5 G5.3) |
| **Logs** | structlog; event-инвентарь plan §17.1 (`task_created`, `job_*`, `claim_*`, `tick_*`, `dead_letter_*`, …); `StructlogAuditWriter` в composition | |
| **DLQ / recovery tooling** | `automation_dead_letters` + `AutomationRecoveryService` (resolve RETRY/IGNORE механика реализована на уровне сервиса); **API resolve RETRY НЕ зарегистрирован** (флаг 15 reserved); `admin_events.py` — Stream D event DLQ (другой домен, не automation) | операторский DLQ-разбор — SQL/логи до P9 |
| **Env (deploy)** | `.env` НЕ содержит ни одного `AUTOMATION_*` override → прод бежит на defaults: 19 OFF, reconcile ON (инертен), `deal_scoped` | |

### C0.3 Ключевые находки (gaps)

1. **GAP-1 — S5/S6/ND4 runtime не wire-ился в production — ЗАКРЫТ (GAP1a `a0bf183` + GAP1b, этот коммит).** `build_production_automation_runtime` (`backend/infrastructure/automation/runtime_composition.py`) wire-ится в `main.py` lifespan: idempotent SLA scan bootstrap (dependency-matrix gated) → `scheduler_runtime.acquire()` (no-op при OFF) → ND4 delivery runtime `acquire()` (без production-провайдера → `delivery_gate_blocked`); `release()` при shutdown. Lifecycle-покрытие: `test_gap1_runtime_composition.py` (20 тестов, 7 классов). Флаги 2–6, 11–13, 7 по-прежнему **инертны, пока OFF** (defaults), но wiring-код-задача перед STG-01/03/04/08/09 больше не требуется.
2. **GAP-2 — consumer adapter'ы не пробрасывали execution-флаги — ЗАКРЫТ (GAP2a `b9f5a20` + GAP2b, этот коммит).** `readiness.py` (GAP2a): `AutomationRuntimeReadiness` строит per-consumer immutable `ConsumerRuntimePolicy`; `main.py` передаёт политику consumer'у И builder'у — builder получает реальные execution/claiming/recovery/notification-requests флаги (никаких silent defaults). Fail-closed routing: ON + chain → READY; ON + missing chain + `AUTOMATION_CONSUMER_QUEUE_ONLY_ENABLED` → QUEUE_ONLY (явная write-only стадия, C8.2 Шаг A); ON + missing chain + queue-only OFF → BLOCKED (consumer остаётся на legacy — никогда silent write-only). Стартовый `EnablementReport` + bounded metrics. Покрытие: `test_gap2_consumer_readiness.py` (43 теста, GAP2b). Подробности — ЧАСТЬ 4.
3. **GAP-3 — production provider adapter отсутствовал** (только stub) → **ЗАКРЫТ ПО РЕАЛИЗАЦИИ (GAP-3A: GAP3a `09d9541` + GAP3b `a5c4652` + GAP3c `ff57201`, ЧАСТЬ 6)**; controlled validation (GAP-3B) и production enablement (GAP-3C) — PENDING → STG-09 остаётся NO-GO до реальной credential validation (G6.7).
4. **GAP-4 — нет публичного automation health + нет Prometheus-экспорта — ЗАКРЫТ (GAP4a `c5e1eb5` + GAP4b `f7693b0` + GAP4c, этот коммит).** `GET /health/automation` (единый org-less report) и `GET /metrics` (Prometheus) зарегистрированы на health-роутере; наблюдение стадий — health-контракт + метрики (ЧАСТЬ 5, G5.2/G5.3/G5.6).
5. **GAP-5 — 0 production callers у AssignmentService** (assign_*); `AUTOMATION_ASSIGNMENT_STRATEGY=membership` не имеет эффекта до wiring (G6-runtime caveat).
6. **GAP-6 — vestigial флаги** (9, 15): кодом не читаются; включать нечего — задокументированы как reserved.
7. **Расхождение счётчика:** tracker §G8 «17 runtime-флагов» устарел → фактически 21 setting (19 OFF / 1 ON / 1 string).

---

## C1 — Dependency DAG

### Слои

```
OPTIONAL OPERATIONS / API (P9: DLQ replay, automation API+auth, membership swap)
        ▲
DELIVERY (ND1–ND5: claim → provider send → ack → recovery)
        ▲                        (hard: provider adapter НЕ реализован — блок)
NOTIFICATION (S7 N1 writer — hard edge ВНИЗ к EXECUTION)
        ▲
SLA (P6b scan → sla.breached) ──► CONSUMERS (S8a–c) ──► (attempts) ──► EXECUTION
        ▲                              ▲
EXECUTION (S6 claim → execute → ack; S8 recovery → DLQ)
        ▲
SCHEDULER & LEADERSHIP (S5a–c: tick, election, reconcile, dispatch/recovery cycles)
        ▲
FOUNDATION (migrations 049–057, config, event publisher, APScheduler, systemd)
```

### Рёбра (edge → type → why)

| # | Edge | Type | Почему |
|---|------|:----:|--------|
| E1 | FOUNDATION → SCHEDULER | **hard** | S5 tick/restore читает `automation_schedules` (миграции 050+); без head 057 схема неполна; event publisher + APScheduler — precondition старта |
| E2 | SCHEDULER → EXECUTION | **hard** | dispatch cycle (S5c) — единственный драйвер claim→execute; `ExecutionDispatchLoop.enabled = claiming ∧ execution` (флаги 5,16,17) |
| E3 | SCHEDULER → RECOVERY | **hard** | recovery cycle (S5c) драйвит expired-claim recovery; требует recovery-флаг (6,18) |
| E4 | EXECUTION → NOTIFICATION (S7 writer) | **hard** | Reminder/Escalation execution handler'ы вызывают `notification_gateway.create_request` в той же tx; при (10)=OFF → `NotificationRequestsDisabled` → retryable/permanent failure → DLQ-шум. **Поэтому S7 writer включается ДО исполнения reminder/escalation work** (см. C2, отклонение от «suggested» порядка — evidence-driven) |
| E5 | NOTIFICATION (S7 writer) → DELIVERY | **hard** | delivery worker (ND) забирает строки, созданные S7 writer'ом (таблица `notifications`, 056/057) |
| E6 | DELIVERY → provider adapter | **hard** | send без production-провайдера невозможен; `not_wired` seam гарантирует 0 fake-readiness (GAP-3 блокирует) |
| E7 | SLA → CONSUMERS | **hard (для полного loop)** | scan эмитит `sla.breached`; B5 loop завершается только при (19)=ON (`SlaScanDependencyMatrix.full_b5_loop`); при OFF события всё равно доставляются legacy-путём (не silent drop) |
| E8 | CONSUMERS → EXECUTION | **hard** | consumer'ы создают durable attempts (S6 `create_attempt`); исполнение — только через S6 claim/execute (флаги 16,17) |
| E9 | CONSUMERS → NOTIFICATION (S7 writer) | **soft→hard (по consumer'у)** | sla_breach→ESCALATION, checkpoint→STAGE_ENTRY reminder пишут NotificationRequest (требуют (10) при исполнении); compliance_check — CREATE_TASK only, без notification (не требует) |
| E10 | SCHEDULER → SLA | **hard** | bootstrap активирует canonical row `sla_overdue_scan` только при matrix `ok=True` (7 hard deps: 2,3,4,16,17,18,7) |
| E11 | OPTIONAL → всё выше | **hard (для операционных целей)** | DLQ replay API, automation health endpoint, auth — операционные prerequisites для безопасного наблюдения и ручного вмешательства (P9 backlog) |
| E12 | FOUNDATION → NOTIFICATION (S7 writer) | **hard** | gateway пишет в `notifications` (миграция 056: organization_id) |
| E13 | NOTIFICATION (S7 writer) → CONSUMERS (checkpoint) | **hard (при исполнении)** | `send_reminder` (CAS PENDING→SENT) пишет durable NotificationRequest + outbox в одной tx; без (10) send невозможен |

**Не форсировано:** consumer'ы (19–21) независимы друг от друга (3 отдельных single-active-path переключателя, M3 coexistence) — включаются по одному, в любом относительном порядке. SLA scan (7) и consumer'ы независимы по включению (scan работает и без B5 consumer'а, consumer'ы работают и без scan — события приходят из reactive legacy-пути). Recovery-слой (18) не обязан ждать consumers.

**Отклонение от suggested-порядка** (FOUNDATION → EXECUTION → CONSUMERS → SLA → NOTIFICATION → DELIVERY): реальное hard-ребро E4 (EXECUTION → S7 writer) требует включения notification-requests **до** исполнения reminder/escalation work; поэтому в C2 S7 writer идёт сразу после scheduler-слоя и до execution-слоя. Это не artificial sequencing — это следствие ребра E4. Остальная последовательность совпадает с suggested.

---

## C2 — Rollout stages

### Прогрессивная экспозиция

Флаги — **бинарные env-переменные, читаемые при старте** (`pydantic-settings`). **Процентный rollout (% трафика) НЕ поддерживается** — не изобретаем. Прогрессивность обеспечивается: (а) per-consumer флагами (по одному consumer'у, M3 coexistence), (б) послойным enablement (foundation → runtime → consumers), (в) стадийными окнами наблюдения и evidence-гейтами. `AUTOMATION_LEGACY_SLA_CHECKER_ENABLED` — rollback-only, в штатном rollout не включается.

**Сквозные prerequisites (все стадии):** head миграций = 057 (`alembic upgrade head` ДО рестарта, S6); `.env` без конфликтов; рестарт через `sudo systemctl restart realtoros-api` (или `deploy/restart.sh`); сбор наблюдения — логи (`journalctl -u realtoros-api`), SQL-запросы к automation-таблицам, **`GET /health/automation` + `GET /metrics` (GAP-4 ЗАКРЫТ — ЧАСТЬ 5; health-контракт G5.2, каталог метрик G5.3)**.

**Легенда полей:** Stage ID · Capability · Flag(s) · Prerequisites · Enable action · Observation window · Metrics to watch · Expected behavior · Success criteria · Abort criteria · Rollback action · Post-rollback verification · Evidence required before next stage.

---

### STG-00 — Baseline & foundation (persistence)

| Поле | Содержание |
|------|-----------|
| **Capability** | Подтверждение FOUNDATION: DDL в проде, baseline-наблюдаемость, декларация persistence |
| **Flag(s)** | `AUTOMATION_PERSISTENCE_ENABLED=1` (декларативный; 0 production readers — runtime не меняется) |
| **Prerequisites** | DB head 057; `import main` OK; systemd-сервис зелёный; `.env` без `AUTOMATION_*` override (или согласованно) |
| **Enable action** | `alembic upgrade head` (подтвердить 057) → выставить флаг → рестарт → проверить логи `application_starting` / `database_connected` / `event_publisher_started` / `apscheduler_started` |
| **Observation window** | 24–48 ч |
| **Metrics to watch** | `/health`, `/health/ready`, `/health/metrics` (outbox backlog baseline); логи startup; отсутствие новых ERROR |
| **Expected behavior** | Поведение идентично до-rollout (все B5 runtime-флаги OFF; legacy-пути нетронуты); только декларативная метка persistence |
| **Success criteria** | 24 ч без новых ERROR в логах; outbox backlog в норме; таблицы automation (`automation_tasks`, `automation_schedules`, `notifications`) существуют и пусты/без аномалий |
| **Abort criteria** | Ошибки миграций; рост ERROR; деградация `/health/ready` |
| **Rollback action** | `AUTOMATION_PERSISTENCE_ENABLED=0` (флаг инертен — rollback тривиален) |
| **Post-rollback verification** | рестарт, health OK |
| **Evidence for next** | журнал наблюдения 24 ч; SQL-снимок automation-таблиц; коммит-референс применённых миграций |

---

### STG-01 — Scheduler stack (tick + leader election + reconciliation)

| Поле | Содержание |
|------|-----------|
| **Capability** | S5a/S5b: scheduler tick + session-level advisory-lock leader election + reconcile loop (I21a restore) |
| **Flag(s)** | `AUTOMATION_SCHEDULER_ENABLED=1`, `AUTOMATION_SCHEDULER_LEADER_ELECTION_ENABLED=1`, `AUTOMATION_SCHEDULER_RECONCILIATION_ENABLED=1` (уже True) — **неразделимы**: `acquire()` no-op без scheduler ∧ election; reconcile gated тем же стеком |
| **Prerequisites** | STG-00; **GAP-1 wiring**: `AutomationSchedulerRuntime` должен быть сконструирован и `acquire()` вызван в `lifespan` (startup wiring — код-задача, вне этой docs-only части); reconciler + leader election wired; система миграций 050 |
| **Enable action** | выставить 3 флага → рестарт → проверить `leadership_acquired`, reconcile-логи; leader gauge = 1 (1 worker) |
| **Observation window** | 48–72 ч (несколько reconcile-циклов; интервал 30 с) |
| **Metrics to watch** | `tick_*`/`reconcile_*` логи, `automation_scheduler_last_tick` (heartbeat), leader gauge, `reconciliation_failures_total`; stale-claim/занятость `automation_schedules` |
| **Expected behavior** | 1 leader; reconcile каждые ~30 с; restore из `automation_schedules` при рестарте; dispatch/recovery циклы НЕ запущены (флаги 5,6 OFF) → 0 claim/execute |
| **Success criteria** | стабильный heartbeat < 120 с; 0 `reconciliation_failures`; leadership loss = 0; рестарт-тест: лидерство перезахватывается, restore idempotent |
| **Abort criteria** | heartbeat stale; churn лидерства; исключения в reconcile-loop; DB-lock проблемы |
| **Rollback action** | `AUTOMATION_SCHEDULER_ENABLED=0` (+ leader, reconcile → default) → рестарт → runtime инертен (как до rollout) |
| **Post-rollback verification** | логи: `acquire()` no-op, никаких tick/reconcile; leader gauge 0 |
| **Evidence for next** | 48–72 ч наблюдения; рестарт-тест пройден; лог-выгрузка без ошибок |

---

### STG-02 — Notification requests writer (S7 N1)

| Поле | Содержание |
|------|-----------|
| **Capability** | S7 N1: production `NotificationGateway` пишет durable NotificationRequest в `notifications` (same-tx, flush-only); OFF → EXPLICIT disabled mode |
| **Flag(s)** | `AUTOMATION_NOTIFICATION_REQUESTS_ENABLED=1` |
| **Prerequisites** | STG-00 (миграция 056); **hard edge E4/E13**: включается ДО исполнения reminder/escalation work (до STG-03/05/07) |
| **Enable action** | выставить флаг → рестарт → проверить, что gateway `enabled=True` (логи/health `NotificationHealthBuilder`) |
| **Observation window** | 24–48 ч |
| **Metrics to watch** | `notification_requests_created_total` / `_deduplicated_total` / `_failures_total`; `notification_requests_pending` gauge; логи `notification_request_*` |
| **Expected behavior** | Запросы создаются только при реальных reminder/escalation send (в этом окне их нет — execution/consumers OFF) → счётчики ≈ 0; режим disabled снят, но писать некому |
| **Success criteria** | 0 `NotificationRequestsDisabled` в логах; счётчики стабильны (0–низкие); pending ≈ 0 |
| **Abort criteria** | всплеск `notification_request_failures_total` (validation/org-scope ошибки) |
| **Rollback action** | флаг → 0 → рестарт (возврат в EXPLICIT disabled mode) |
| **Post-rollback verification** | логи: gateway raises disabled; счётчики не растут |
| **Evidence for next** | 24–48 ч; снимок счётчиков; отсутствие failures |

---

### STG-03 — Execution & dispatch (S5c/S6)

| Поле | Содержание |
|------|-----------|
| **Capability** | S6: durable claiming (SKIP LOCKED) + execution (claim → run handler → ack), драйв через bounded dispatch cycle; SUCCESS-check (ID3), CAS-семантика |
| **Flag(s)** | `AUTOMATION_SCHEDULER_DISPATCH_ENABLED=1`, `AUTOMATION_CLAIMING_ENABLED=1`, `AUTOMATION_EXECUTION_ENABLED=1` — **неразделимы**: `ExecutionDispatchLoop.enabled = claiming ∧ execution`; dispatch-флаг без (16,17) не запускает цикл |
| **Prerequisites** | STG-01 (scheduler stack), STG-02 (E4: escalation/reminder work может исполняться и писать notification-запросы), **GAP-1 wiring** dispatch loop в runtime, **GAP-2**: consumer adapter'ы уже wired — attempts создаются durable (см. STG-05+); до consumers исполнять нечего |
| **Enable action** | выставить 3 флага → рестарт → проверить `dispatch_cycles_total`, `claim_*` логи |
| **Observation window** | 48–72 ч |
| **Metrics to watch** | `claimed_total`, `started_total`, `succeeded_total`, `retryable_failed_total`, `permanently_failed_total`, `claim_conflict_total`, `claim_latency`, `execution_duration`; `execution_due_count` |
| **Expected behavior** | Циклы идут (каждые ~10 с), **но due-work нет** (consumers/SLA OFF) → 0 claims, 0 executions; система пуста и здорова |
| **Success criteria** | циклы без `dispatch_failures`; 0 claims при 0 due-work; `claim_conflict_total=0`; heartbeat стабилен |
| **Abort criteria** | dispatch-failures; спонтанные claims при пустой очереди (признак утечки due-work); рост `permanently_failed` |
| **Rollback action** | `AUTOMATION_EXECUTION_ENABLED=0` (+ dispatch, claiming) → рестарт → цикл не исполняет (attempts копятся PENDING) |
| **Post-rollback verification** | логи: dispatch цикл no-op; таблица `automation_job_executions` без новых мутаций |
| **Evidence for next** | 48–72 ч; снимок счётчиков; 0 конфликтов/фейлов |

---

### STG-04 — Recovery & DLQ writer (S8)

| Поле | Содержание |
|------|-----------|
| **Capability** | S8: expired-claim recovery + re-claim; `AutomationRecoveryService` — sole writer `automation_dead_letters` (poison ack / recovery exhaustion) |
| **Flag(s)** | `AUTOMATION_SCHEDULER_RECOVERY_ENABLED=1`, `AUTOMATION_RECOVERY_ENABLED=1` — **неразделимы**: recovery cycle требует recovery-флаг |
| **Prerequisites** | STG-03 (execution stack); wiring recovery loop (GAP-1) |
| **Enable action** | выставить 2 флага → рестарт → проверить `recovery_cycles_total` |
| **Observation window** | 24–48 ч |
| **Metrics to watch** | `recovered_total`, `dead_lettered_total`, `stale_claim_count` gauge, `dead_letter_backlog` gauge, `automation_dead_letters` таблица |
| **Expected behavior** | Recovery циклы идут (каждые ~30 с); при пустой системе 0 recoveries, 0 DLQ; stale claims = 0 |
| **Success criteria** | 0 `recovery_failures`; stale-claim gauge = 0; DLQ пуст |
| **Abort criteria** | рост `dead_lettered_total` без due-work; recovery-failures |
| **Rollback action** | `AUTOMATION_RECOVERY_ENABLED=0` (+ dispatch-recovery) → рестарт → recovery не мутирует строки (expired claims ждут) |
| **Post-rollback verification** | логи: recovery no-op; DLQ-счётчики заморожены |
| **Evidence for next** | 24–48 ч; DLQ-снимок (пусто) |

---

### STG-05 — Consumer: `sla_breach` (S8a)

| Поле | Содержание |
|------|-----------|
| **Capability** | S8a: `sla.breached` → B5 runtime: idempotent ESCALATION task (frozen policy) + durable S6 attempt (ID2/ID5); single-active-path M3 (legacy path OFF для этого consumer'а) |
| **Flag(s)** | `AUTOMATION_CONSUMER_SLA_BREACH_ENABLED=1` |
| **Prerequisites** | STG-03 (исполнение attempts), STG-02 (E9: escalation → NotificationRequest), STG-04 (recovery/DLQ как страховка); **GAP-2 CLOSED (GAP2a+GAP2b)**: флаги пробрасываются автоматически — ON + полная chain → READY; ON + missing chain + `AUTOMATION_CONSUMER_QUEUE_ONLY_ENABLED=1` → QUEUE_ONLY (явная write-only стадия, Шаг A); ON + missing chain + queue-only OFF → BLOCKED (consumer остаётся на legacy — fail-closed) |
| **Enable action** | выставить флаг → рестарт → спровоцировать (или дождаться) `sla.breached` событие |
| **Observation window** | 72 ч (реальные события + искусственный тест-событие при согласовании) |
| **Metrics to watch** | `automation_jobs_total{job_type=escalation}`, task/attempt логи, `task_created`/`job_succeeded`; `notification_requests_created_total` (после проброса флагов); дубль-проверка: 1 событие → 1 attempt (UNIQUE(job_key, attempt)) |
| **Expected behavior** | `sla.breached` → ESCALATION task + attempt; при QUEUE_ONLY (явная write-only стадия): attempt PENDING; при полном стеке (READY): claim → execute → EscalationService.trigger → NotificationRequest (PENDING, без доставки) + outbox `escalation.triggered` |
| **Success criteria** | 0 дублей (idempotency, N4); org isolation (org-less deal → skip+audit); escalation достигает NotificationRequest; 0 `permanently_failed` |
| **Abort criteria** | дубли-задачи; cross-org violations; рост `permanently_failed`/DLQ; ошибки recipient resolution |
| **Rollback action** | флаг → 0 → рестарт → этот consumer возвращается на legacy notification path (без schema rollback) |
| **Post-rollback verification** | новые `sla.breached` снова пишут legacy-нотификации; B5-таблицы не растут |
| **Evidence for next** | 72 ч; idempotency-лог; снимок task/attempt/notification rows; 0 DLQ |

---

### STG-06 — Consumer: `compliance_check` (S8b)

| Поле | Содержание |
|------|-----------|
| **Capability** | S8b: `compliance.check_failed` → B5 runtime: COMPLIANCE_REVIEW task (CREATE_TASK only, **без notification**); single-active-path M3 |
| **Flag(s)** | `AUTOMATION_CONSUMER_COMPLIANCE_CHECK_ENABLED=1` |
| **Prerequisites** | STG-03 (+ STG-02 не критичен — notification не пишется, но включён ранее); **GAP-2 CLOSED**: compliance — immediate path (CREATE_TASK), runtime deps НЕТ → флаг ON достаточен для READY (матрица пустая) |
| **Enable action** | выставить флаг → рестарт → дождаться/спровоцировать `compliance.check_failed` |
| **Observation window** | 72 ч |
| **Metrics to watch** | `automation_jobs_total{job_type=compliance_review}`, task-логи; дубль-проверка; org isolation |
| **Expected behavior** | событие → COMPLIANCE_REVIEW task + attempt; исполнение (при полном стеке) → TaskOrchestrator, без notification-записи (проверить: 0 новых notification-строк от этого consumer'а) |
| **Success criteria** | 0 дублей; task создан с корректным org; 0 cross-org; 0 DLQ |
| **Abort criteria** | дубли; payload-org нарушения (plan §13.3); рост failures |
| **Rollback action** | флаг → 0 → рестарт (legacy path) |
| **Post-rollback verification** | legacy-нотификации снова пишутся; B5-таблицы не растут |
| **Evidence for next** | 72 ч; idempotency + org-логи |

---

### STG-07 — Consumer: `checkpoint_reminder` (S8c)

| Поле | Содержание |
|------|-----------|
| **Capability** | S8c: `checkpoint.completed` → B5 runtime: STAGE_ENTRY reminder (ADVANCE_READY_HINT only, NO CREATE_TASK) → S3 `send_reminder` → S7 NotificationRequest (recipient per-deal N3, никогда hardcoded); single-active-path M3 |
| **Flag(s)** | `AUTOMATION_CONSUMER_CHECKPOINT_REMINDER_ENABLED=1` |
| **Prerequisites** | STG-02 (E13: send_reminder пишет NotificationRequest — **hard**), STG-03, STG-04; **GAP-2 CLOSED**: как STG-05 — READY при полной chain, QUEUE_ONLY при явном queue-only, иначе BLOCKED → legacy |
| **Enable action** | выставить флаг → рестарт → дождаться/спровоцировать `checkpoint.completed` |
| **Observation window** | 72 ч |
| **Metrics to watch** | reminder-логи (`reminder_sent`, `reminder_cancelled_stale`), `notification_requests_created_total`, `notification_requests_pending`; recipient-resolution логи (N3); suppression (obsolete reminder → CANCELLED) |
| **Expected behavior** | событие → STAGE_ENTRY reminder → NotificationRequest (PENDING, доставки нет); dedup key `reminder:send:{reminder_id}` (N4); 0 hardcoded recipients (`5055acf6` grep на B5-пути = 0) |
| **Success criteria** | reminder + NotificationRequest созданы; 0 дублей; 0 hardcoded recipient; suppression работает (stage progress → obsolete) |
| **Abort criteria** | дубли-reminders; hardcoded recipient на B5-пути (I28 regression); рост failures |
| **Rollback action** | флаг → 0 → рестарт (legacy path) |
| **Post-rollback verification** | legacy reminder-путь восстановлен; B5-строки не растут |
| **Evidence for next** | 72 ч; grep-аудит I28 (0 hits); снимок notification-строк |

---

### STG-08 — SLA scan (P6b)

| Поле | Содержание |
|------|-----------|
| **Capability** | P6b: backup breach scan — canonical system schedule `sla_overdue_scan` (15-мин INTERVAL, batch 500×10) → `sla.breached`/`sla.warning` эмиссии → B5 consumer loop (при STG-05) |
| **Flag(s)** | `AUTOMATION_SLA_SCAN_ENABLED=1` (+ matrix: 2,3,4,16,17,18 уже ON из STG-01/03/04; `full_b5_loop` = 19) |
| **Prerequisites** | STG-01/03/04 (hard-dep matrix, `evaluate_sla_scan_dependencies.ok=True`), STG-05 (full B5 loop); **GAP-1 wiring**: `bootstrap_sla_scan_schedule` + `build_sla_scan_schedule_stack` должны быть вызваны в `lifespan` (startup, ДО acquire) — код-задача; `AUTOMATION_LEGACY_SLA_CHECKER_ENABLED` остаётся OFF (dual-scan guard: никогда оба сканера) |
| **Enable action** | wiring → выставить флаг → рестарт → проверить bootstrap-лог (`sla_scan_schedule_bootstrapped activated=True`) и row ACTIVE в `automation_schedules` |
| **Observation window** | 72 ч (≥ 4 scan-цикла) |
| **Metrics to watch** | `automation_overdue_backlog` gauge, scan-логи, `automation_jobs_total{job_type=sla_overdue_scan}`, эмиссии `sla.breached`; подтвердить отсутствие legacy checker registration (`legacy_sla_checker_not_registered_deprecated_retired`) |
| **Expected behavior** | Каждые 15 мин: scan → breach-кандидаты → эмиссия событий → (STG-05) B5 ESCALATION; R5 root cause не возвращается (никаких «registered but never fired» — scan driven через automation_schedules → S5 → S6) |
| **Success criteria** | row ACTIVE; циклы без failures; `automation_overdue_backlog` отражает реальный SLA-долг; 0 dual-scan (legacy checker не зарегистрирован); breach → task → attempt → NotificationRequest полный контур (с STG-05) |
| **Abort criteria** | bootstrap отказ (`ok=False` → row INACTIVE — не пытаться форсить); dual-scan; scan-failures; backlog-аномалии |
| **Rollback action** | `AUTOMATION_SLA_SCAN_ENABLED=0` → рестарт → реактивная детекция (риск R5 возвращается — документировано); legacy checker НЕ включать штатно |
| **Post-rollback verification** | row CAS-deactivated; scan-циклы остановлены; legacy registration по-прежнему OFF |
| **Evidence for next** | 72 ч; лог bootstrap + циклы; SQL-снимок `automation_schedules` + `deal_slas` долга; полный B5 loop e2e-доказательство |

---

### STG-09 — Notification delivery (ND1–ND5) — ⛔ BLOCKED

| Поле | Содержание |
|------|-----------|
| **Capability** | ND1–ND5: delivery worker — claim → resolve recipient → provider send → ack; retry classification (next_attempt_at/delivered_at/failure_classification); recovery/re-claim; ND4 outbox events; ND5 delivery health |
| **Flag(s)** | `NOTIFICATION_DELIVERY_ENABLED=1`, `NOTIFICATION_DELIVERY_CLAIMING_ENABLED=1`, `NOTIFICATION_DELIVERY_RECOVERY_ENABLED=1` — **неразделимы** (ND1 umbrella: worker без claiming не берёт строки; recovery — часть lifecycle) |
| **Prerequisites** | STG-02 (writer), STG-01 (scheduler stack — ND4 hard-dep matrix), **GAP-1 wiring** `build_notification_delivery_runtime` в production; **GAP-3A CLOSED (ЧАСТЬ 6)** — production `SMTPNotificationProvider` реализован (GAP3a `09d9541`) и wire-ится конфигурацией (GAP3b `a5c4652`); **GAP-3B (controlled validation) PENDING** — реальные SMTP credentials/endpoint недоступны → **STAGE NO-GO до прохождения GAP-3B** (sandbox-процедура готова — G6.6); provider registry + contact reader + membership reader + template registry должны быть wired |
| **Enable action** | (после снятия блокеров) wiring + флаги → рестарт → наблюдение `notification_claimed_total` |
| **Observation window** | 72 ч+ (после снятия блокеров) |
| **Metrics to watch** | `notification_claimed_total`, `notification_attempted_total`, `notification_sent_total`, `notification_retry_total`, `notification_permanent_failure_total`, `notification_recovered_total`, `notification_claim_conflict_total`, `notification_delivery_due_count`, `notification_backlog_age` |
| **Expected behavior** | PENDING-строки → claim → provider send → ack sent/delivered; retry backoff (1/5/15 → max 3 → permanently_failed → DLQ-эквивалент); recovery пере-claim'ит expired; **НЕ** `not_wired` (health `provider_configured=true`) |
| **Success criteria** | backlog_age снижается; sent ≥ attempted − failed; 0 `not_wired`; конфликты = 0; receipt-семантика (stop at sent, НЕ фейкать) |
| **Abort criteria** | `not_wired` (провайдер не сконфигурирован); рост `permanent_failure`; дубли-отправки (provenance, no dual send) |
| **Rollback action** | 3 флага → 0 → рестарт → строки копятся PENDING (как сегодня) |
| **Post-rollback verification** | worker остановлен; pending-строки не мутируют |
| **Evidence for next** | недоступно в этой части — stage остаётся BLOCKED (GAP-3) |

---

### STG-10 — Optional operations & API (P9) — DEFERRED (части 2–3)

| Поле | Содержание |
|------|-----------|
| **Capability** | P9: DLQ resolve RETRY API, `/api/v1/automation/*` + auth (E8), `AUTOMATION_ASSIGNMENT_STRATEGY=membership` swap (ADR-054, G6), automation health endpoint (`/api/v1/automation/health`, plan §17.3) |
| **Flag(s)** | `AUTOMATION_DLQ_REPLAY_ENABLED`, `AUTOMATION_ASSIGNMENT_STRATEGY=membership`, (API-флаг plan §15 `automation.api` — **в config.py отсутствует**; регистрация эндпоинтов = код-задача P9) |
| **Prerequisites** | STG-05..08 (G6/G7 removal-условия); auth-стабильность (E8); assign_* production callers wiring (GAP-5) |
| **Enable action** | — (вне scope части 1; документируется в C3+) |
| **Status** | ⏸ DEFERRED. `AUTOMATION_DLQ_REPLAY_ENABLED` и `AUTOMATION_NOTIFICATION_DISPATCH_ENABLED` — reserved (0 readers). Membership swap бессмыслен до wiring assign_* (GAP-5). |

---

## Приложения

### A. Flag → production reader map (grep-аудит, HEAD `cccb246`, без тестов)

| Flag | Readers |
|------|---------|
| 1 persistence | — (0) |
| 2,3,4 scheduler/leader/reconcile | `system_schedules.py` (matrix), `notification_delivery_runtime.py` (matrix) |
| 5,6 dispatch/recovery | docstring `scheduler.py` (0 runtime readers) |
| 7 sla-scan | `main.py` (dual-scan guard), `system_schedules.py`, `sla_scan.py` (bootstrap) |
| 8 legacy-sla-checker | `main.py` |
| 9 notification-dispatch | — (0; vestigial) |
| 10 notification-requests | `notification_gateway.py`, `errors.py` |
| 11,12,13 delivery/claiming/recovery | `notification_delivery_runtime.py` (matrix), `notification_delivery_service.py` (flags) |
| 14 assignment-strategy | `assignment_service.py` (0 prod callers из B5-адаптеров) |
| 15 dlq-replay | — (0; API не реализован) |
| 16,17,18 execution/claiming/recovery | `system_schedules.py`, `composition.py` → `ExecutionFeatureFlags`/`RecoveryFeatureFlags` |
| 19,20,21 consumers | `main.py:167/181/196`, consumer-классы (`b5_enabled`) |

### B. Gate status snapshot (tracker §G8 / ADR-043/054)

G0 ✅ · G0-B ✅ (membership runtime; 0 prod callers) · G1 ✅ (миграции 049–052) · G4 ✅ (claiming crash-tests) · G5 ✅ (implementation CLOSED / enablement PENDING) · G6 ⚠️ PARTIAL (consumer migration ✅; enablement-пункты open: membership swap, API/auth, provider adapter) · G7 ⛔ (delivery removal) · G8 ✅ CLOSED (ADR-043 Accepted; readiness A: COMPLETE, B: COMPLETE with provider deferred, C: PENDING).

### C. Не входит в этот документ (scope guard)

Включение флагов, provider adapter, API/auth, изменения кода, изменения ADR, части 2–3 (C3–C18: DLQ-операции, runbooks, alerting, provider enablement, API rollout, membership swap и т.д.).

---

# ЧАСТЬ 2 — C3–C7 (дополнение на HEAD `27122c4`)

> Источники фактов: `config.py:84–104` (21 флаг), `scheduler.py` (S5a–S5c: acquire/reconcile/dispatch/recover, internal jobs `automation:internal:*`, health_snapshot), `reconciliation.py` (S5b: I21a restore, SchedulerPolicy: UTC, coalesce=True, max_instances=1, misfire grace 300 s, AsyncIOScheduler, AsyncIOExecutor worker 1), `dispatch.py` (S5c: occurrence key `schedule:{key}:{ts}`, M8 anchor advance, `ExecutionDispatchLoop` batch 50 / lease 120 s / интервал 10 s, `ExpiredClaimRecoveryLoop` batch 50 / интервал 30 s), `execution_service.py` (S6: claim→RUNNING→handler→ack, ID3 SUCCESS-check, `ExecutionFeatureFlags`), `recovery_service.py` (S8: `move_to_dead_letter` idempotent ID7 + `recover_expired_claims` batch, `RecoveryFeatureFlags`), `retry_policy.py` (R1: max 3, 1/5/15 мин), `sla_scan.py` + `p6b-sla-scan-schedule.md` (P6b: canonical row `sla_overdue_scan`, 900 s, batch 500×10, 7-hard-dep matrix, `full_b5_loop`), `notification_gateway.py` (N4: org-namespaced dedup_key + partial UNIQUE), `notification_delivery_service.py` / `notification_delivery_runtime.py` (ND1–ND4: claim/ack/recover, `not_wired` seam, delivery retry 1/5/15 max 3 — Notification domain), `main.py:164–201` (consumer wiring, GAP-2), `s8-consumer-audit.md` (M3, idempotency matrix, S8d fleet tests), `p6-sla-audit.md` (R5, dual-scan guard), `nd1-delivery-audit.md` (A1–A10, §8 retry, E11 read-back).
>
> **Дисциплина цифр:** пороги берутся ТОЛЬКО оттуда, где их определяет код/фроузен-контракт (max_attempts=3, heartbeat < 120 с (G5), misfire grace 300 с, coalesce, batch 50 / lease 120 с, cadence 900 с, batch 500×10, интервалы 30/10/30 с). Всё, для чего нет исторического baseline или кодового контракта, помечено **«calibrate during first controlled stage»** — НЕ выдумываем synthetic load numbers.

---

## C3 — Safety gates (hard stop conditions)

Общий механизм: каждый gate — это **условие hard stop** стадии (при срабатывании: зафиксировать evidence, НЕ продолжать rollout, выполнить rollback по C4, разобрать DLQ/логи, вернуться в rollout только после root-cause). Наблюдение — логи (`journalctl -u realtoros-api`), SQL к automation-таблицам, in-memory `AutomationMetrics` counters/gauges, **`GET /health/automation` + `GET /metrics` (GAP-4 ЗАКРЫТ — ЧАСТЬ 5: операционные сигналы в C15.1 A-1..A-8; counters сбрасываются при рестарте worker'а)**.

| # | Gate | Measurement source | Stop rule (threshold / qualitative) | Action | Baseline |
|---|------|--------------------|------------------------------------|--------|:--------:|
| G-1 | **Execution failure rate** | `succeeded_total` / `retryable_failed_total` / `permanently_failed_total` (S6 ack metrics), статусы `automation_job_executions`, audit `job_*` / `execution.*` | Любой `permanently_failed` на стадии, где due-work ожидается здоровым (STG-05b+); `permanently_failed > 0` при 0 `succeeded` в окне (всё ядовито) | Hard stop стадии → разбор DLQ (G-4) и failure_classification; не продолжать следующую стадию | **calibrate** (первый controlled stage с реальным due-work — STG-05b) |
| G-2 | **Claim/recovery anomalies** | `claimed_total`, `claim_conflict_total`, `claim_latency`, `recovered_total`, `stale_claim_count` gauge, `recovery_cycles_total` / `recovery_failures_total` | `stale_claim_count > 0` устойчиво (≥ 2 recovery-цикла, 30 с) — recovery не сходится; `claim_conflict_total` растёт без нагрузки; `claim_latency` вне ожидаемого диапазона lease (120 с) | Hard stop → проверить lease/CAS, claim_token, worker_id; вручную разобрать stale CLAIMED/RUNNING | `claim_latency`/`conflicts`: **calibrate**; stale_claim=0 — контрактное ожидание (пустая система) |
| G-3 | **Retry explosion** | `retryable_failed_total`, `retry_delay`, строки `automation_job_executions` по `job_key` (attempt 1..3) | `attempt > 3` у любого `job_key` (R1: max 3 — 3-я неудача exhausted; 4-я строка = инвариантное нарушение); устойчивый рост `retryable_failed_total` без соответствующих `recovered`/терминалов | Hard stop → проверить retry policy allowlist (R2: classification вне allowlist должен идти в permanent, а не retry) | attempt≤3 — контракт; темп роста: **calibrate** |
| G-4 | **DLQ growth** | `automation_dead_letters` (PENDING_REVIEW), `dead_lettered_total`, `dead_letter_backlog` gauge, `dead_letter.created` events | Любая DLQ-строка в окнах STG-03/04 (пустая система) — утечка; **дубликат job_key в DLQ** (ID7: UNIQUE(job_key), at most one) — hard stop; на consumer-стадиях: рост без понятной причины | Hard stop → разобрать last_error/last_error_type, resolve вручную (API P9 не реализован — SQL/логи); не перезапускать циклы до разбора | рост: **calibrate** (STG-05b+); пусто в STG-03/04 — контракт |
| G-5 | **Duplicate task/reminder/escalation creation** | `automation_tasks` / `automation_reminders` / `automation_escalations` по job_key (ID1), audit `task_created`/`reminder_scheduled`/`escalation_*`, идемпотентные no-op (create_attempt → existing, ID2/ID5) | 1 событие → ≠ 1 строка (тот же job_key, другой id) — дубль; cross-org mismatch на существующем job_key (skip+audit `*_skip_org_mismatch`) — индикатор коллизии ключей | Hard stop → проверить формирование job_key (event_id immutable), BaseConsumer dedup, UNIQUE backstop; grep-аудит | 1:1 — контракт (N4/ID5); доля skip: **calibrate** |
| G-6 | **Notification duplicate rate** | `notification_requests_created_total` / `_deduplicated_total` / `_failures_total` (gateway), `notifications.dedup_key` (org-namespaced, partial UNIQUE 056) | Дубликат-строка по одному org-namespaced dedup_key (обход UNIQUE) — hard stop; `_deduplicated_total` растёт при 0 новых `_created_total` — противоречие | Hard stop → проверить dedup_key construction (N4: `reminder:send:{id}` / trigger job_key), SAVEPOINT race-guard | соотношение created/dedup: **calibrate** |
| G-7 | **Notification permanent failures** | `notification_permanent_failure_total` (ND5), parent `status='permanently_failed'`, `notification.permanently_failed` events | Любой permanent failure без очевидной конфигурационной причины (template_missing, invalid_destination, unsupported_channel) — stop; `not_wired` (provider_configured=false) — hard stop STG-09 | Stop STG-09 → проверить конфигурацию провайдера/шаблонов/контактов; permanent = terminal (БЕЗ S6 DLQ — delivery retry живёт в Notification domain, ND1 A6) | **calibrate** (STG-09 заблокирован GAP-3; gate arm'ится при запуске delivery) |
| G-8 | **Provider timeout/uncertainty** | `provider request duration` (ND5), `ProviderResult` timeout/error, `not_wired` seam | Production-провайдера НЕТ (только `StubNotificationProvider`, `not_wired`); любой timeout/error у реального провайдера в STG-09 — stop; receipt-семантика: стоп на `sent`/accepted, `delivered` только при sync-подтверждении (A5 — не фейкать) | Stop → разбор ProviderResult; подтвердить provider idempotency key (ND1 §1.5) ДО включения (иначе at-least-once → риск дубль-send) | **calibrate** (stub детерминирован — до production-провайдера измерять нечего) |
| G-9 | **Scheduler missed occurrences** | `automation_scheduler_last_tick` (heartbeat), `schedule_occurrences_persisted_total`, reconcile-логи, M8 coalesce | Heartbeat stale > **120 с** (Gate G5, кодовый контракт) — stop; `reconciliation_failures_total > 0` устойчиво — stop; coalesce (N пропущенных тиков → 1 catch-up) — НЕ аномалия (контракт M8, plan §9) | Stop → проверить reconcile loop, APScheduler состояние, DB-доступ; рестарт и наблюдение restore (I21a) | heartbeat < 120 с — контракт; missed-rate: **calibrate** |
| G-10 | **Leader-election instability** | `scheduler_leader` gauge, `leadership_acquired_total` / `leadership_lost_total`, `election_failures_total`, `db_connection_state` | 1 worker: gauge обязан быть 1; `leadership_lost > 0` — investigate, churn (loss+acquire в окне) — stop. Multi-worker: **> 1 effective leader — hard stop** (advisory lock сломан); `db_connection_state=0` — stop | Hard stop → проверить `PostgresAdvisoryLock` connection/session, lock timeout; `release()`/`lose()` path | 1 leader — контракт (advisory lock); loss-частота: **calibrate** |
| G-11 | **SLA scan lag** | `automation_overdue_backlog` gauge, `sla_scan_completed` audit (batches/scanned/emitted/skips), `malformed_skipped`, scan-логи | Backlog НЕ убывает через ≥ 2 scan-цикла (cadence 900 с) — scan не сходится; max detection delay ≈ 900 с + 10 с (cadence + dispatch, кодовый контракт) — превышение = missed окна; `malformed_skipped > 0` — investigate | Stop → проверить кандидатов (`due_date < :before`, keyset), emitter CAS (`SLAService.emit_breach` status guard), batch 500×10 | backlog-темп: **calibrate** (первый controlled scan); сходимость за 2 цикла — контракт |
| G-12 | **Consumer recursion** | AST-тест S8d (fleet test 7): B5 outbox `EVENT_*` (contracts.py) НЕ в publisher `EVENT_TYPES`; consumer-модули никогда не публикуют; runtime: повторная обработка automation-событий | Новая регистрация B5 outbox event type в publisher (AST) — **hard stop** (код-уровень); runtime: событие automation-домена, обработанное consumer'ом, порождает другое automation-событие (цикл) — hard stop | Hard stop → откат коммита-регистрации; проверить event-contract топологию (scan → `sla.breached` — единственное разрешённое ребро, P6a §5) | контракт (S8d test 7) |
| G-13 | **Cross-org isolation** | audit `*_skip_org_mismatch`, `*_skip_no_org`, `automation_skip_no_org` (frozen, plan §11.2), gateway `NoEligibleCandidate` | Любая строка работы с org, не совпадающим с org события (обход skip+audit) — **hard stop**; skip-счётчики > 0 — investigate (ожидаемы только для genuinely org-less/mismatch событий) | Hard stop → проверить org resolve (payload explicit, I17; НИКОГДА через `deals.organization_id`), орг-коллизии job_key | доля skip: **calibrate**; 0 cross-org строк — контракт |
| G-14 | **Unexpected hardcoded recipient** | grep `5055acf6` на B5-путях = 0 (I28, N5), gateway `InvalidActorIdentity` (SYSTEM_USER_ID rejected), `notifications.user_id` | B5-строка с `user_id = SYSTEM_USER_ID` (5055acf6…) — **hard stop**; grep-аудит > 0 hits на B5-пути — hard stop | Hard stop → проверить recipient resolution (N3 per-deal `RecipientResolver` / NULL allowed), НЕ писать SYSTEM_USER_ID | 0 hits — контракт (I28); grep-аудит в каждой consumer-стадии |
| G-15 | **Database errors** | `dispatch_failures_total` / `recovery_failures_total` (цикл-уровень), `TRANSIENT_DATABASE` classification (failure.py), `db_connection_state` gauge, `/health/ready` | Цикл-уровневые DB-ошибки устойчиво (≥ 2 цикла) — stop (инфраструктурный инцидент); `db_connection_state=0` — stop; рост `TRANSIENT_DATABASE` в retryable_failed | Stop → проверить PG connection pool, lock-контеншн, миграции (head 057); НЕ лечить ретраями (R1 allowlist отработает, но это симптом) | **calibrate** (фоновый уровень) |
| G-16 | **Event/outbox failures** | `/health/metrics` outbox backlog, emitter failures в ack-tx (S6 Tx B / gateway tx), `execution.*` / `notification.*` / `dead_letter.created` events | Outbox backlog растёт во время стадии — stop; ack-tx failure (эмиттер упал в той же tx) — investigate (rollback tx = потеря ack, at-least-once переиграет) | Stop → проверить event publisher, outbox relay, tx boundary (emitter INSERT в tx CALLER'а, никогда не коммитит сам) | **calibrate** (базовый backlog из STG-00) |

**Общее правило hard stop:** зафиксировать evidence (лог-выгрузка, SQL-снимок), остановить rollout (дальнейшие стадии НЕ включать), выполнить rollback по C4 для активной стадии, разобрать DLQ/строки, root-cause, затем повторный вход через STG-00-эквивалентное окно наблюдения.

---

## C4 — Rollback design

**Принципы (общие для всех стадий):**
- Флаги — бинарные env-переменные, читаемые при старте (pydantic-settings). **Rollback = выставить флаг(и) → рестарт** (`sudo systemctl restart realtoros-api` / `deploy/restart.sh`). **Без schema rollback** (I31 freeze: миграции forward-only; все B5-таблицы существуют с 049–057).
- Durable-данные НЕ удаляются при rollback: строки остаются и служат evidence; чистка — отдельная операционная задача (вне этой части).
- **Rollback НЕ отзывает уже отправленные внешние эффекты** (см. «Rollback НЕ безопасен» ниже).
- Порядок полного rollback (сверху вниз по стеку): **consumer-флаги → SLA scan → drain-окно → recovery → execution/dispatch → notification-requests → scheduler stack** (persistence-флаг оставить ON — декларативен и инертен). Каждый шаг — рестарт + верификация.

### C4.1 Per-stage rollback

| Stage | Rollback action (flag → OFF) | Legacy path restored | Durable in-flight work | Verify no duplicate processing | Inspect DLQ | Verify scheduler state | Verify notifications |
|-------|------------------------------|----------------------|------------------------|-------------------------------|-------------|------------------------|----------------------|
| STG-00 (persistence) | `AUTOMATION_PERSISTENCE_ENABLED=0` | n/a (флаг декларативен, 0 readers) | нет (runtime не меняется) | n/a | не требуется | не затронут | не затронуты |
| STG-01 (scheduler stack) | `AUTOMATION_SCHEDULER_ENABLED=0` (+ leader/reconcile → default) | до-rollout состояние: runtime инертен, `acquire()` no-op | reconcile-loop останавливается; local jobs сняты; canonical `automation_schedules` строки сохраняются (нетронуты) | нет (0 claims/0 executions на этой стадии) | пуст (ничего не исполнялось) | `scheduler_leader=0`, 0 tick/reconcile-логов, `registered_jobs=0` | не затронуты (STG-02 не включён или откатывается отдельно) |
| STG-02 (notification requests) | `AUTOMATION_NOTIFICATION_REQUESTS_ENABLED=0` | EXPLICIT disabled mode: gateway raises `NotificationRequestsDisabled` (не silent drop) | созданные NotificationRequest строки остаются PENDING (доставки нет) | нет (писатель один; повторный запрос → dedup N4 или `DuplicateCommand` при конфликте) | пуст | не затронут | новые запросы не создаются; существующие PENDING неизменны |
| STG-03 (execution & dispatch) | `AUTOMATION_EXECUTION_ENABLED=0` (+ `AUTOMATION_SCHEDULER_DISPATCH_ENABLED`, `AUTOMATION_CLAIMING_ENABLED`) | цикл no-op (`CLAIMING_DISABLED`/`EXECUTION_DISABLED` skip); attempts копятся PENDING | **stop new work**: новые claims не берутся; in-flight claims: lease (120 с) истекает → строки остаются CLAIMED/RUNNING до recovery; повторного исполнения НЕТ (CAS + claim_token + ID3 SUCCESS-check) | дублей нет по конструкции: маркер RUNNING CAS, повторный ack с тем же token — idempotent no-op; после re-enable recovery вернёт строки (attempt+1) или они re-claim'ятся после expiry | пуст/заморожен (poison-ack при OFF execution невозможен) | dispatch-цикл не бежит (`dispatch_cycles_total` заморожен) | не затронуты |
| STG-04 (recovery & DLQ) | `AUTOMATION_RECOVERY_ENABLED=0` (+ `AUTOMATION_SCHEDULER_RECOVERY_ENABLED`) | recovery цикл no-op; **важно**: `move_to_dead_letter` НЕ гейтится recovery-флагом (живёт под execution, R2) — poison-ack при execution ON продолжает писать DLQ | expired claims остаются до ручного вмешательства (документировано); re-enable → CAS-безопасный recovery (skipped на потерянных гонках) | дублей нет (per-row CAS: `status IN (CLAIMED,RUNNING) AND lease expired`) | заморожен при OFF recovery; новые строки возможны только от execution poison-ack | recovery-цикл no-op (`recovery_cycles_total` заморожен) | не затронуты |
| STG-05/06/07 (consumers) | per-consumer флаг → 0 | legacy path для НОВЫХ событий (direct `notifications` row, hardcoded `5055acf6`) | **«stop new work, drain existing»** (явно): уже созданные durable B5 jobs (tasks/attempts/reminders) продолжают исполняться execution-стеком (если STG-03/04 ON) до исчерпания (drain-горизонт = retry 1/5/15 × max 3 + recovery) | дублей нет: (а) legacy путь НЕ читает/пишет automation-таблицы; (б) событие, обработанное B5, уже marked processed в `consumer_processed_events` → legacy его не увидит; (в) layered dedup (job_key UNIQUE + notification dedup_key) | рост DLQ в drain-окне — ожидаем только для ядовитой работы; иначе investigate | не затронут (scheduler/execution продолжают) | уже созданные B5 NotificationRequest продолжают жить; новые события снова пишут legacy-нотификации |
| STG-08 (SLA scan) | `AUTOMATION_SLA_SCAN_ENABLED=0` | реактивная детекция (как до rollout); **R5 риск возвращается — документировано**; legacy checker НЕ включать штатно (dual-scan guard); rollback-путь до full rollout: legacy ON + scan OFF = pre-retirement поведение (guard блокирует оба) | уже персистнутые scan-occurrences (claimed) доигрываются execution-стеком (drain); handler идемпотентен (per-SLA status CAS) → re-execution безопасен | дублей нет (status CAS + occurrence key `sla:breach:{deal}:{sla_type}:{deadline}`) | как обычно | row CAS-deactivated (INACTIVE); scan-циклы остановлены; S5/S6 продолжают | не затронуты |
| STG-09 (delivery, BLOCKED) | 3 флага → 0 | строки копятся PENDING (как сегодня); E11 read-back контур не затронут | **сначала claiming OFF** (новые claims не берутся), затем delivery/recovery OFF; in-flight provider sends завершаются (ack НЕ гейтится — ND2: acknowledges всегда завершают in-flight) | дубль-send риск: provider idempotency key обязателен ДО включения (ND1 §1.5); без него at-least-once при аck-loss → **небезопасный rollback** (см. C4.2) | n/a (delivery permanent failure — terminal в `notifications`, НЕ в automation DLQ, ND1 A6) | не затронут | sent-строки остаются sent; pending/retryable_failed остаются для будущего re-enable |

### C4.2 Rollback НЕ безопасен (когда нельзя просто выключить флаг)

| Case | Stage | Почему | Mitigation / условие безопасного rollback |
|------|-------|--------|-------------------------------------------|
| **Irreversible external notification** | STG-09+ (реальный провайдер) | Provider send принят (`sent`/provider_message_id) — **отправить назад нельзя**; rollback не отзывает уже доставленное | claim-first-rollback: `NOTIFICATION_DELIVERY_CLAIMING_ENABLED=0` останавливает НОВЫЕ отправки, in-flight завершаются; никогда не «откатывать» sent-строки |
| **Provider side-effect uncertainty** | STG-09+ | Provider принял, но ack потерян → at-least-once → recovery re-claim → **повторный send**, если у провайдера нет idempotency | Provider idempotency key — часть `ProviderMessage` (ND1 §1.5), детерминированный от request/attempt; **включение delivery без подтверждённой поддержки = небезопасно**; до production-провайдера (GAP-3) вопрос не возникает |
| **Schema incompatibility** | STG-09+ (миграция 057: `notification_delivery_attempts` + parent-колонки) | 057 additive (nullable parent-колонки, child-таблица) — E11 read-back и legacy писатели продолжают работать; НО schema rollback (downgrade 057→056) **НЕ является rollback-механизмом** (I31 forward-only; round-trip 056↔057 проверен, но в проде не практикуется) | Rollback = флаги OFF; миграция остаётся применённой (nullable/additive → безопасно для legacy); downgrade — только аварийный, согласованный с DBA, вне этой части |
| **Event contract consumed externally** | STG-02+ (outbox) | `notification.requested.v1`, `execution.*`, `dead_letter.created` — durable в `event_outbox`; **эмитированное событие неотзываемо** (внешний relay/consumer может уже прочитать) | Rollback останавливает НОВЫЕ эмиссии, не ретрактирует существующие; контрактный vocabulary фиксирован (S7 §12.1, ND1 §1.8) — downstream должен быть идемпотентен; внешних потребителей этих событий в проде НЕТ (аудит: 0 callers вне B5) — риск документирован на будущее |

**«Stop new work but drain existing» объявлено явно для:** STG-05/06/07 (consumer rollback — durable B5 jobs доигрываются execution-стеком), STG-08 (персистнутые scan-occurrences доигрываются), STG-09 (in-flight provider sends завершаются). Нигде в этой части rollback не подразумевает мгновенной остановки уже начатой работы — только остановки новой.

---

## C5 — Legacy coexistence (M3 single-active-path)

**Модель (S8 refinement, s8-consumer-audit.md §1):** оба пути (legacy и B5) сосуществуют в кодовой базе; **production исполняет ровно один путь на одно событие** (не dual-write). Флаг ON = B5 для ЭТОГО consumer'а; OFF = legacy (нулевое изменение поведения). B5-объекты аддитивны, никогда не double-write'ятся per event.

| Consumer | Old path (legacy, OFF) | B5 path (ON) | Flag | Coexistence mode | Recursion protection | Duplicate protection | Rollback behavior |
|----------|------------------------|--------------|------|------------------|----------------------|----------------------|-------------------|
| **sla_breach** (S8a) | `SLABreachConsumer` → direct `notifications` row (`sla_breach`, pending), hardcoded `5055acf6`, structlog `sla_breach_notification_created` | `SLABreachB5Adapter`: org resolve (payload explicit, I17) → idempotent ESCALATION task (S1, HIGH) + durable S6 attempt (ID2) → `EscalationExecutionHandler` → `EscalationService.trigger_escalation` → NotificationRequest (S7 N1) + `escalation.triggered` outbox, one tx | `AUTOMATION_CONSUMER_SLA_BREACH_ENABLED` (default False) | M3: один путь на событие; адаптер не пересчитывает SLA-дедлайны (I24 — читает только payload) | consumer никогда не публикует (S8d test 7); B5 outbox `EVENT_*` вне publisher `EVENT_TYPES`; scan→`sla.breached` — единственное разрешённое ребро (P6a §5) | BaseConsumer dedup (`consumer_processed_events`) + job_key `escalation:{deal}:{stage}:1:{event_id}` / `task:ESCALATION:{deal}:{stage}:{event_id}` (ID1) + `UNIQUE(job_key, attempt)` (ID2) + ID3 SUCCESS-check + notification dedup_key = trigger job_key (N4) | флаг OFF → legacy для новых событий; durable B5 escalation-попытки доигрываются (drain, C4.1); событие уже marked processed → legacy не дублирует; org-less → skip+audit |
| **compliance_check** (S8b) | `ComplianceCheckConsumer` → direct `notifications` row (`compliance_check_failed`, pending), hardcoded `5055acf6` | `ComplianceCheckB5Adapter`: org resolve → idempotent COMPLIANCE_REVIEW task (S1, HIGH) — **CREATE_TASK only, БЕЗ notification**; `compliance.check_passed` → NO_ACTION (оба пути) | `AUTOMATION_CONSUMER_COMPLIANCE_CHECK_ENABLED` (default False) | M3; адаптер не владеет compliance-оценкой (payload read-only) | не публикует (S8d test 7); N4 N/A (на пути нет notification) | BaseConsumer dedup + task job_key `task:COMPLIANCE_REVIEW:{deal}:{target}:{event_id}` (ID1) + `create_task` → existing id (ID5) + org-namespaced skip | флаг OFF → legacy для новых событий; созданные COMPLIANCE_REVIEW задачи остаются (никакого deferred S6 work — drain тривиален) |
| **checkpoint_reminder** (S8c) | `CheckpointReminderConsumer` → direct `notifications` row (`checkpoint_completed`, pending), hardcoded `5055acf6` | `CheckpointReminderB5Adapter`: org resolve + recipient resolve (N3, per-deal `RecipientResolver` — `deals.created_by`, никогда hardcoded) → idempotent STAGE_ENTRY reminder (S3, PENDING, send_at = now + 24 h, v1 anchor) → позже `ReminderExecutionHandler.send_reminder` (CAS PENDING→SENT) → NotificationRequest + `reminder.sent` outbox (dedup `reminder:send:{reminder_id}`); obsolete-reminder suppression (CANCELLED) | `AUTOMATION_CONSUMER_CHECKPOINT_REMINDER_ENABLED` (default False) | M3; адаптер не пишет в workflow/checkpoint-таблицы (I24 — INSERT + audit only) | не публикует (S8d test 7); `reminder.sent` вне publisher `EVENT_TYPES` | BaseConsumer dedup + reminder job_key `checkpoint:{checkpoint_id}:1:v1` (ID1) + `schedule_reminder` → existing id (ID5) + send dedup key N4 + suppression CAS | флаг OFF → legacy для новых событий; PENDING reminders доигрываются (drain: send через 24 h или suppression); sent reminder не дублирует с legacy-нотификацией (разные механизмы) |

**Гарантия «disabling B5 consumer не вызывает duplicate processing уже созданных durable jobs» (обязательное требование):**
1. Durable B5 jobs (attempts в `automation_job_executions`) исполняются **execution-стеком (флаги 16/17)**, НЕ consumer'ом. Consumer-флаг OFF останавливает только СОЗДАНИЕ новых attempts; существующие исполняются под `UNIQUE(job_key, attempt)` + CAS lease + ID3 SUCCESS-check → **at most one execution**.
2. Legacy путь пишет только `notifications`-строки и никогда не читает/мутирует automation-таблицы → не пересекается с durable jobs.
3. Event-level dedup (`consumer_processed_events`) общий для обоих путей: событие, обработанное B5, marked processed → legacy его не переобработает → нет дубль-нотификации для того же события.
4. Пограничный случай (rollback mid-flight): событие получено B5, но attempt не создан (ошибка) → consumer возвращает retryable, событие НЕ marked → после rollback retry идёт в legacy путь → ровно одна legacy-нотификация, B5-строки нет. Безопасно по конструкции.

**Четвёртый legacy-путь того же семейства (P6c, dual-scan guard):** `sla-overdue-checker` (legacy APScheduler registration) vs B5 SLA scan (`automation_schedules` → S5 → S6). Coexistence: guard `legacy_sla_checker_registration_enabled(legacy=…, scan=…)` — legacy регистрируется ТОЛЬКО при legacy=ON ∧ scan=OFF; **никакая комбинация флагов не даёт dual scanning** (truth table, p6-sla-audit.md §11.2, 13 тестов). Rollback SLA-домена: scan OFF → (опционально) legacy ON = pre-retirement поведение; штатно legacy остаётся OFF (retired).

---

## C6 — Scheduler rollout (безопасная последовательность)

> **Контекст:** `AutomationSchedulerRuntime` конструктивен, протестирован (unit) и **wire-ится в production lifespan (GAP1a+GAP1b)**: `build_production_automation_runtime` (`runtime_composition.py`) → `acquire()` на старте (no-op при флагах OFF, после idempotent SLA scan bootstrap), `release()` при shutdown. Стадии ниже включаются флагами — wiring-код-задача перед STG-01/03/04/08/09 выполнена. Прод: **1 worker** (systemd, uvicorn `--workers 1`) — leader election между процессами не актуальна, механика multi-worker проверена тестами (G4).

Безопасная последовательность (каждый шаг — отдельное окно наблюдения; переход — только по evidence):

| # | Шаг | Что происходит (код) | Verify (evidence) |
|---|-----|----------------------|-------------------|
| S-1 | **APScheduler bootstrap** | На leadership acquisition лидер регистрирует internal jobs (`automation:internal:dispatch`/`recovery` — ТОЛЬКО при соответствующих флагах OFF на этом шаге: 0 jobs) и стартует `AsyncIOScheduler`; follower'ы scheduler-idle (internal jobs fire → no-op, re-verify `is_leader`, S2) | `registered_jobs=0` на STG-01; лог `scheduler_started worker_id=…`; отсутствие `internal_job_registration_failed`/`scheduler_start_failed`; shutdown `release()` → `scheduler_stopped` |
| S-2 | **Leader election** | `acquire()` — только при scheduler ∧ election флагах (иначе документированный no-op); session-level advisory lock (`PostgresAdvisoryLock`); потеря lock-connection → `is_leader=False` в том же election tick | **ровно один effective leader**: `scheduler_leader=1` (1 worker), `leadership_acquired_total=1`, `leadership_lost_total=0`, `db_connection_state=1`, `election_failures_total=0`; health_snapshot `is_leader=true` |
| S-3 | **Schedule reconciliation** | Leadership-gated asyncio loop (интервал **30 с**), первый leader-проход = I21a restore; canonical `automation_schedules` → local jobs `automation:schedule:system:{key}`; `next_run_at` НЕ пишется reconciler'ом (читается и зеркалится); REJECT неизвестных handler'ов | `reconciliation_completed added/updated/removed/skipped active_total`; `reconciliation_failures_total=0`; heartbeat `automation_scheduler_last_tick` обновляется; restore после рестарта идемпотентен (added=0 на повторном проходе) |
| S-4 | **Dispatch** | Bounded `ExecutionDispatchLoop` (интервал **10 с**, batch **50**, lease **120 с**): leader-check → dependency matrix (claiming ∧ execution) → `claim_due` (SKIP LOCKED, COMMIT) → execute batch (handler вне tx) → ack; one `run_once` = one batch, no endless loop; per-item errors isolated | `dispatch_cycle_completed claimed=0 executed=0 …` при пустой системе (STG-03); `dispatch_failures_total=0`; skip-причины (`CLAIMING_DISABLED`/`EXECUTION_DISABLED`) до включения execution; при due-work: claimed=executed=succeeded, конфликты=0 |
| S-5 | **Recovery** | Bounded `ExpiredClaimRecoveryLoop` (интервал **30 с**, batch **50**): expired CLAIMED/RUNNING (lease expired) → attempt+1 (R1 backoff 1/5/15) или ABANDONED + DLQ (exhausted); per-row CAS; НИКОГДА не запускает handler inline | `recovery_cycle_completed scanned/recovered/abandoned/dead_lettered/skipped`; `stale_claim_count=0` в покое; `recovery_failures_total=0`; recovered rows становятся eligible для следующего dispatch-цикла |
| S-6 | **SLA scan** | ТОЛЬКО после полной матрицы (7 hard deps: 2,3,4,16,17,18,7 — `evaluate_sla_scan_dependencies.ok=True`): bootstrap активирует canonical row `sla_overdue_scan` (INTERVAL **900 с**, batch **500×10**); fire → `ScheduleFireDispatcher` персистит occurrence (`schedule:{key}:{ts}`, ID2) → M8 anchor advance (CAS, `max(persisted, now) + interval`) → S6 claim → `SLAOverdueScanHandler` → `sla.breached` → (full_b5_loop) S8a consumer | row ACTIVE в `automation_schedules`; `sla_scan_schedule_bootstrapped activated=True`; scan-циклы каждые 15 мин; `automation_overdue_backlog` сходится; breach ≤ 1 per SLA (status CAS); `full_b5_loop` = 19 ON → полный контур до NotificationRequest |

**Verification-инварианты (сквозные):**
- **Exactly one effective leader** — advisory lock + `scheduler_leader` gauge + `leadership_lost_total=0`; multi-worker (future): 1 из N, handoff re-verify на каждом цикле (S2), churn=0.
- **Durable occurrence creation** — `schedule_occurrences_persisted_total`; тот же anchor → тот же job_key → dedup (ID2); duplicate callback → одна строка.
- **No missed/duplicated occurrences** — heartbeat < 120 с (G5); M8: N пропущенных тиков → ОДИН catch-up (coalesce=True, misfire grace 300 с); anchor advance CAS (ConcurrencyConflict → swallow); scan-основанный recompute читает canonical state (ничего не пропускается).
- **Restart** — `release()`: reconcile loop STOP первым → APScheduler `shutdown(wait=False)` (in-flight abandoned) → election unlock; следующий boot: restore из canonical (I21a), idempotent; crash → lease expiry → S8 recovery переисполняет ровно один раз.
- **Rolling deployment** — 1 worker: рестарт in place (`restart.sh`); durable occurrence/claim-таблицы делают рестарт безопасным (misfire coalesce, ID2); multi-worker rolling: follower'ы подхватывают leadership после release старого лидера; не-leader никогда не dispatch/recover (S2).
- **Recovery of expired claims** — lease (120 с) > dispatch interval (10 с) ⇒ обычный цикл не порождает stale claims; только crash/долгий handler → recovery; exhausted → ABANDONED + DLQ (ID7).

**R5 distinction (обязательное):** реализация **CLOSED**, production enablement **PENDING** (p6-sla-audit.md §12). S-6 (SLA scan) **НЕ включается «просто потому что impl CLOSED»**: требуются (а) startup-wiring bootstrap`а ДО acquire (GAP-1 — **выполнен GAP1a/GAP1b**), (б) полная 7-hard-dep матрица ON, (в) `AUTOMATION_SLA_SCAN_ENABLED=1`. Без матрицы bootstrap вернёт `blocked=True + missing_dependencies` и row останется INACTIVE — никакого «scan enabled but never fires» (это и есть R5 root cause — он не возвращается).

---

## C7 — Execution rollout

> **Принцип:** сначала **non-destructive/low-risk** (пустая система, write-only наблюдение), затем полный стек на реальном due-work с нарастающим риском сайд-эффектов. Никаких synthetic load numbers: ожидаемая пропускная способность на стадиях с реальной работой = **production event rate** (измеряется из legacy-логов/событий; везде, где нет исторического baseline — «calibrate»). Батчи и интервалы — кодовые константы (batch 50, lease 120 с, интервалы 10/30 с) — это НЕ прогноз нагрузки, а границы цикла.

| Stage | Expected throughput | Claim latency | Recovery behavior | Retry behavior | DLQ behavior |
|-------|--------------------|---------------|-------------------|----------------|--------------|
| **STG-03 (пустая система, execution ON, consumers OFF)** | **0** claims / 0 executions — ожидание по состоянию системы (due-work нет; это валидация здоровья цикла, не нагрузки) | n/a (нет claims); измерить длительность цикла (10 с cadence) и DB-нагрузку на цикл — **calibrate** | 0 recoveries (stale=0); цикл идёт каждые 30 с | 0 retries | пуст (контракт) |
| **STG-05a (sla_breach, write-only стадия — ЯВНАЯ: `AUTOMATION_CONSUMER_QUEUE_ONLY_ENABLED=1`)** | consumer ON + queue-only → B5 QUEUE_ONLY: attempts создаются durable, НЕ исполняются (execution OFF); темп = event rate `sla.breached` из legacy-логов — **calibrate** (первый реальный baseline event-rate) | n/a (claims 0 — execution OFF) | n/a | n/a | пуст (ничего не исполняется) |
| **STG-05b (sla_breach, полный стек)** | per-cycle bound: ≤ batch 50 claims/цикл (10 с); фактический темп = event rate (из STG-05a baseline) — **calibrate** | lease-горизонт 120 с; claim→execute в одном цикле при здоровом handler'е; `claim_latency` baseline — **calibrate** | expired claim (crash/долгий handler) → attempt+1 с R1 backoff (1/5/15) или ABANDONED+DLQ после max 3; recovery никогда не запускает handler inline | retryable classification (allowlist R1) → attempt+1 `next_attempt_at=+60/300/900 с`; classification вне allowlist (R2) → permanent → DLQ | poison-ack/permanent → `automation_dead_letters` PENDING_REVIEW (в той же tx, ID7 UNIQUE(job_key)); healthy escalation: ожидание ≈ 0 — **calibrate** реальный уровень |
| **STG-06 (compliance_check)** | CREATE_TASK only — deferred S6 work НЕТ → нагрузка на execution ≈ 0 (только task creation в consumer-пути); темп = event rate `compliance.check_failed` — **calibrate** | n/a (нет S6 attempts) | n/a | n/a | пуст (нет исполняемой работы) |
| **STG-07 (checkpoint_reminder)** | STAGE_ENTRY reminder + send-работа появляется через **24 ч** (v1 send_at anchor); темп = event rate `checkpoint.completed`, send-волна = reminder send_at maturity — **calibrate** | claims появляются по мере maturity send_at; lease 120 с | как STG-05b; suppression (obsolete reminder → CANCELLED) сокращает send-работу | как STG-05b (default policy 1/5/15, max 3); `InvalidLifecycleTransition` (send на CANCELLED) → `obsolete()` terminal — НЕ retry | как STG-05b; ожидание ≈ 0 при здоровом recipient/org |

**Порядок включения исполняемой работы (low-risk → higher-risk):** (1) STG-03 — пустой цикл (non-destructive validation); (2) write-only наблюдение каждого consumer'а (STG-05a — side-effect-free: attempts копятся PENDING; теперь ЯВНАЯ стадия — `AUTOMATION_CONSUMER_QUEUE_ONLY_ENABLED=1`, GAP2a); (3) полный execution на compliance (STG-06 — наименьший side-effect: CREATE_TASK, без notification) → sla_breach (STG-05b — escalation → NotificationRequest) → checkpoint (STG-07 — reminder → NotificationRequest через 24 ч). Такой порядок даёт: сначала 0 сайд-эффектов, затем task-only, затем notification-writing work — каждая ступень добавляет ровно один класс внешних эффектов. (Порядок стадий в C2 сохранён: 05 → 06 → 07; это уточнение риск-профиля внутри execution-слоя, не перестановка.)

**Инварианты execution-слоя (проверяются на каждой стадии):**
- claiming и execution **неразделимы** для цикла (`ExecutionDispatchLoop.enabled = claiming ∧ execution`); dispatch-флаг без них не запускает цикл (skip-причина).
- attempt-строки = полная история (per-attempt, R5); `UNIQUE(job_key, attempt)`; повторный execute → `NO_OP_IDEMPOTENT_SUCCESS` (ID3) — стабильный no-op, не side effect.
- handler исполняется ВНЕ execution-транзакции; аggregate-переход коммитится в tx владельца (CAS-as-claim, I23); окно «aggregate committed, ack lost» покрыто at-least-once + идемпотентностью (lease expiry → recovery → повторный handler run → owner CAS/no-op делает повтор безвредным).
- DLQ: `move_to_dead_letter` в той же tx, что и `PERMANENTLY_FAILED`/`ABANDONED` finalize; UNIQUE(job_key) → at most one DLQ row per job (ID7); resolve RETRY API (P9) не реализован — операторский разбор SQL/логами (GAP-4).

---

## Приложения (часть 2)

### D. Baseline status per safety gate (что «calibrate», что контракт)

| Контракт (кодовый, не калибруется) | Calibrate during first controlled stage |
|------------------------------------|------------------------------------------|
| attempt ≤ 3 (R1); heartbeat < 120 с (G5); stale_claim = 0 в покое; DLQ пуст на пустой системе; 1:1 событие→строка (ID5/N4); 0 cross-org строк; 0 hardcoded recipient (I28); 1 leader; `not_wired` = stop; M8 coalesce (1 catch-up) | execution failure rate; claim latency; retry-темп; DLQ-темп роста; notification created/dedup ratio; skip-доли (org/recipient); provider timeout/error rate; фоновый DB-error уровень; outbox backlog baseline; scan backlog-темп; leadership loss частота (много-воркер) |

### E. Scope guard (часть 2)

Включение флагов, provider adapter, API/auth, изменения кода, изменения ADR, часть 3 (C8–C18: DLQ-операции и runbooks, alerting, provider enablement, API rollout, membership swap) — НЕ входят в эту часть.

---

# ЧАСТЬ 3 — C8–C18 (дополнение на HEAD `2028fa1`)

> **HEAD:** `2028fa1` (part 2 commit) · **DB head:** `057` · **Ветка:** `feature/b5-business-automation`
> **Scope (часть 3):** C8 consumer rollout · C9 SLA rollout · C10 notification-request rollout · C11 provider production adapter (gate, НЕ реализация) · C12 production notification delivery (rollout gate only) · C13 API/Auth · C14 observability baseline · C15 operational runbook · C16 final rollout matrix · C17 Go/No-Go checklist · C18 deliverables summary.
> **Часть 3 — docs-only:** включение флагов, provider adapter, API/auth, изменения кода и ADR НЕ выполняются (scope guard, приложение F).
>
> Источники фактов: `config.py:84–104` (21 флаг), `main.py:164–201` (consumer wiring, GAP-2: адаптеры строятся без execution/claiming/recovery/notification-requests флагов), `sla_breach_adapter.py` / `compliance_check_adapter.py` / `checkpoint_reminder_adapter.py` (S8a–S8c: org resolve I17, frozen keys ID1, recipient N3), `sla/scan.py` + `infrastructure/automation/sla_scan.py` (P6a: batch 500 / max 10, keyset `(due_date, sla_id)`, per-SLA COMMIT, `automation_skip_no_org`), `system_schedules.py` (P6b: canonical row `sla_overdue_scan`, 900 s, 7-hard-dep matrix, `full_b5_loop`), `notification_gateway.py` (S7 N1: org-namespaced dedup N4, SAVEPOINT race-guard, `NotificationRequestsDisabled`), `notification_delivery_service.py` (ND2/ND3: claim/ack/recovery, `not_wired`, retry 1/5/15 max 3, `DeliveryFailureClassification` §8.3, provenance-routing §11), `notification_delivery_runtime.py` (ND4: 6-hard-dep matrix, dispatch lease 300 s, bounded loops), `notification_providers.py` (ND3: `StubNotificationProvider` — NON-PRODUCTION, детерминированный; `StubProviderSimulatedCrash` = accepted-then-crash uncertainty window), `observability.py` (ND5: `NotificationDeliveryHealthSnapshot` — `provider_configured`, `not_wired`; org-less агрегаты, I28), `api/dependencies.py:35–47` (`get_current_user` — **stub**: «Currently returns a stub. Will integrate with JWT in a future sprint»), `api/routes/` (**0 automation-модулей** — `/api/v1/automation/*` не зарегистрирован), `s8-consumer-audit.md` (M3, idempotency matrix §12.3, org payload §12.4, hardcoded recipient §12.5, G6 split §12.8), `p6-sla-audit.md` (R5, I19, dual-scan guard §11.2, P6d gate verdict), `nd1-delivery-audit.md` (A1–A10, §5 provider contract, §8 retry classification, §12 cancellation/receipts).
>
> **Дисциплина цифр (продолжение части 2):** все пороги — кодовые константы или frozen-контракты (scan batch 500 / max 10 batches; cadence 900 s; dispatch 10 s / recovery 30 s / reconcile 30 s; execution lease 120 s; delivery lease 300 s (ND4 default); delivery retry 60/300/900 × max 3; heartbeat < 120 s; max detection delay ≈ 900 + 10 s; delivery retryable allowlist = S6 5-классный набор, delivery-specific классы permanent by construction). Всё без baseline — **«calibrate during first controlled stage»**.

---

## C8 — Consumer rollout (STG-05/06/07 → production)

### C8.1 Per-consumer rollout (3 независимых single-active-path переключателя, M3)

Каждый consumer включается **отдельно** (свой флаг, своё окно наблюдения, независимый rollback). Относительный порядок произволен (C1 «Не форсировано»); риск-профиль уточнён в C7: compliance (task-only) → sla_breach (escalation → NotificationRequest) → checkpoint (reminder → NotificationRequest через 24 h).

| Consumer | Flag (env) | Event source (verified) | B5 path (ON) | Verify event source | Recursion guard | Duplicate protection | Rollback |
|----------|------------|--------------------------|--------------|---------------------|-----------------|----------------------|----------|
| **sla_breach** (S8a) | `AUTOMATION_CONSUMER_SLA_BREACH_ENABLED` | `sla.breached` — `SLAService._emit_sla_breached` (sla_service.py:243); payload `organization_id` nullable ✅ (s8 §5 — producer change НЕ нужен) | org resolve (I17) → idempotent ESCALATION task (S1, HIGH) + durable S6 attempt → `EscalationExecutionHandler` → `EscalationService.trigger_escalation` → NotificationRequest (S7 N1) + `escalation.triggered` outbox, одна tx | payload org explicit; org-less → skip+audit (`sla_breach_b5_skip_no_org`); cross-org mismatch → skip+audit; **adapter НЕ пересчитывает SLA-дедлайны (I24 — payload read-only)** | B5 outbox `EVENT_*` НЕ в publisher `EVENT_TYPES` (S8d test 7); consumer никогда не публикует; scan→`sla.breached` — единственное разрешённое ребро | BaseConsumer dedup + job_key `escalation:{deal}:{stage}:1:{event_id}` / `task:ESCALATION:{deal}:{stage}:{event_id}` (ID1) + `UNIQUE(job_key, attempt)` (ID2) + ID3 SUCCESS-check + N4 (trigger job_key = dedup_key) | флаг OFF → legacy для новых событий; durable B5 escalation-попытки доигрываются (drain, C4.1); событие уже marked processed → legacy не дублирует |
| **compliance_check** (S8b) | `AUTOMATION_CONSUMER_COMPLIANCE_CHECK_ENABLED` | `compliance.check_failed` / `check_passed` — `ComplianceService._emit_compliance_event` (compliance_service.py:360); org nullable ✅ | org resolve → idempotent COMPLIANCE_REVIEW task (S1, HIGH) — **CREATE_TASK only, БЕЗ notification**; `check_passed` → NO_ACTION (legacy-контракт сохранён) | payload org explicit; org-less → `compliance_check_b5_skip_no_org`; cross-org → `compliance_check_b5_skip_org_mismatch` | не публикует (S8d test 7); N4 N/A (на пути нет notification) | BaseConsumer dedup + task job_key `task:COMPLIANCE_REVIEW:{deal}:{target}:{event_id}` (ID1) + `create_task` → existing id (ID5) | флаг OFF → legacy для новых событий; созданные COMPLIANCE_REVIEW задачи остаются (deferred S6 work НЕТ — drain тривиален) |
| **checkpoint_reminder** (S8c) | `AUTOMATION_CONSUMER_CHECKPOINT_REMINDER_ENABLED` | `checkpoint.completed` — `CheckpointService._emit_checkpoint_event` (checkpoint_service.py:278); org nullable ✅ | org resolve + recipient resolve (N3, per-deal `RecipientResolver` — `deals.created_by`, никогда hardcoded) → idempotent STAGE_ENTRY reminder (S3, PENDING, send_at = now + 24 h, v1 anchor) → позже `ReminderExecutionHandler.send_reminder` (CAS PENDING→SENT) → NotificationRequest + `reminder.sent` outbox (dedup `reminder:send:{reminder_id}`); obsolete-reminder suppression (CANCELLED) | payload org explicit; org-less → `checkpoint_reminder_b5_skip_no_org`; cross-org → `_skip_org_mismatch`; unresolvable recipient → `_skip_no_recipient` (N3) | не публикует (S8d test 7); `reminder.sent` вне publisher `EVENT_TYPES` | BaseConsumer dedup + reminder job_key `checkpoint:{checkpoint_id}:1:v1` (ID1) + `schedule_reminder` → existing id (ID5) + send dedup N4 + suppression CAS | флаг OFF → legacy для новых событий; PENDING reminders доигрываются (drain: send через 24 h или suppression) |

### C8.2 Runtime readiness policy — GAP-2 CLOSED (GAP2a `b9f5a20` + GAP2b, этот коммит)

**Прежнее состояние (находка C0):** адаптеры в `main.py` строились БЕЗ execution/claiming/recovery/notification-requests флагов → consumer ON = **silent write-only** (durable rows, ничего не исполняется; send-пути упали бы в `NotificationRequestsDisabled`).

**Текущее состояние (readiness.py + `main.py:161–292`):** каждый consumer и его builder получают ОДИН immutable `ConsumerRuntimePolicy` (никаких env-чтений внутри consumer'ов). Fail-closed правило:

| Consumer flag | Execution chain (8 deps) | `AUTOMATION_CONSUMER_QUEUE_ONLY_ENABLED` | Routing | Builder flags | Смысл |
|---------------|--------------------------|:----------------------------------------:|---------|---------------|-------|
| OFF (default) | — | — | **legacy** | False | M3 legacy-путь, без изменений |
| ON | полная | — | **b5 / READY** | реальные (True) | полный loop: event → task → claim → execute → NotificationRequest |
| ON | missing | **True** | **b5 / QUEUE_ONLY** | реальные (цепь выключена флагами) | явная write-only стадия наблюдения (Шаг A): durable work пишется, исполнения нет |
| ON | missing | **False (default)** | **BLOCKED** | effective_b5=False | fail-closed: consumer ОСТАЁТСЯ на legacy; никогда silent write-only, никогда silent drop |

**Enable action каждого consumer-этапа (два шага, оба теперь чисто флаговые — код-задача НЕ нужна):**
1. **Шаг A — write-only наблюдение** = consumer-флаг + `AUTOMATION_CONSUMER_QUEUE_ONLY_ENABLED=1` → QUEUE_ONLY (bounded metric `automation_consumer_queue_only_total_<consumer>`, startup summary с missing envs/codes).
2. **Шаг B — полный стек** = execution-цепь (STG-01/03/04 + `AUTOMATION_NOTIFICATION_REQUESTS_ENABLED`) → READY автоматически (policy отдаёт builder'у реальные флаги).

**Фиксация в enable action:** consumer-стадия обязана указывать целевое readiness (`QUEUE_ONLY` vs `READY`) — стартовый лог `automation_consumer_readiness consumer=… routing=… readiness=… missing=… codes=…` показывает фактическое состояние; `BLOCKED` в логе = конфигурационная ошибка (consumer молча остался на legacy — наблюдение стадии невалидно).

### C8.3 Legacy path status после успешного rollout

| Аспект | Статус после rollout (флаг ON, стадия зелёная) |
|--------|------------------------------------------------|
| **Legacy-код в дереве** | Остаётся (M3 coexistence — оба пути в кодовой базе, production исполняет ровно один). Legacy-классы (`SLABreachConsumer`/`ComplianceCheckConsumer`/`CheckpointReminderConsumer`) остаются зарегистрированными в publisher (main.py:256–270) и **активны для событий только при флаге OFF** |
| **Legacy-писатели** | При флаге ON для этого consumer'а legacy-путь **не вызывается** (single-active-path); hardcoded `5055acf6` в legacy-классах остаётся в дереве, но не исполняется для новых событий этого consumer'а |
| **Durable B5-объекты** | Продолжают исполняться execution-стеком (STG-03/04) — consumer-флаг управляет только СОЗДАНИЕМ новых attempts |
| **Event-level dedup** | `consumer_processed_events` общий для обоих путей: событие, обработанное B5, marked processed → legacy не переобработает (нет дубль-нотификации) |
| **Rollback** | Флаг OFF → legacy путь возобновляется для новых событий; без schema rollback; B5-строки остаются (evidence) |
| **Удаление legacy-кода** | НЕ входит в этот план (G6 removal-условие: все 3 consumer'а мигрированы + полный rollout). Отдельная пост-rollout задача — чистка legacy-путей и `5055acf6`-констант после стабилизации (s8 §12.5: global removal NOT claimed) |

---

## C9 — SLA rollout (STG-08 → production)

### C9.1 Pre-activation verification (перед `AUTOMATION_SLA_SCAN_ENABLED=1`)

| # | Проверка | Контракт (код/фrozen) | Как проверить |
|---|----------|------------------------|---------------|
| 1 | **deal_slas canonical** | `deal_slas` — единственный источник правды дедлайнов; владелец — `SLAService` (единственный writer: `get_active_sla`/`check_overdue`/`emit_breach`); scan читает через read-only порт `SLAOverdueCandidateReader` (I24 — automation НИКОГДА не пишет `deal_slas`) | SQL: `deal_slas` статусы/`due_date` согласованы с reactive-путём; grep: 0 automation-записей в deal_slas |
| 2 | **I19 semantics** | Breach anchor = **exclusive next-day UTC boundary**: `now_utc >= next_day_start_utc(due_date)` (inclusive) — `SlaDeadline` (deadline.py), единая реализация; reader: `due_date < :before`, `before = now_utc.date()`; никакого дублированного date-math в сервисах | unit `test_deadline.py` (boundary inclusive/exclusive, leap day, naive rejection); scan-лог первого цикла |
| 3 | **Bounded scan** | Один execution = **batch 500 × max 10 batches** (`SCAN_BATCH_SIZE_DEFAULT`/`SCAN_MAX_BATCHES_DEFAULT`) — bounded; backlog остаётся следующему скану | `sla_scan_completed` counters (batches/scanned); длительность execution < 900 s окна |
| 4 | **Keyset** | Детерминированный keyset `(due_date ASC, sla_id ASC)`, portable cursor `(due_date, sla_id)` — без OFFSET drift, стабилен между execution | SQL-план; отсутствие пропусков/дублей между страницами (unit) |
| 5 | **Org-less skip + audit** | Org per-candidate резолвится ЯВНО через `DealGateway.get_deal` (I17, никогда через `deals.organization_id`); org-less deal → **skip + audit** `automation_skip_no_org` (frozen, plan §11.2), reason `org_less_deal`; missing deal → `sla_scan_skip_no_deal`; scan work сам system-wide (O6, `work.organization_id=None`; org-scoped work → `ORGANIZATION_MISMATCH`) | Логи `automation_skip_no_org`; 0 automation-строк с org для scan-работы |
| 6 | **Deterministic idempotency** | Статус-CAS: `emit_breach WHERE status IN (pending,active,warning) → breached` — **at most once per SLA lifetime**; occurrence key `sla:breach:{deal_id}:{sla_type}:{deadline}` — **deadline в ключе** (изменённый дедлайн = новый semantic occurrence); per-SLA COMMIT (mid-scan failure не теряет emitted breaches) | Повторный scan → 0 повторных эмиссий; deadline change → новый occurrence key (unit); 1 SLA → ≤ 1 `sla.breached` |
| 7 | **Legacy checker disabled/guarded** | `AUTOMATION_LEGACY_SLA_CHECKER_ENABLED` остаётся **OFF** (retired, P6c); dual-scan guard `legacy_sla_checker_registration_enabled = legacy ∧ ¬scan` — **никакая комбинация флагов не даёт dual scanning** (truth table, 13 тестов); при scan ON legacy регистрация НЕ выполняется | Лог `legacy_sla_checker_not_registered_deprecated_retired legacy=False scan=True`; scheduler registry пуст от `sla-overdue-checker` |
| 8 | **Dependency matrix** | Bootstrap активирует canonical row `sla_overdue_scan` только при 7 hard deps ON (2,3,4,16,17,18,7): `evaluate_sla_scan_dependencies.ok=True`; иначе row INACTIVE (никакого «scan enabled but never fires» — R5 не возвращается); `full_b5_loop` доп. требует (19) | Лог `sla_scan_schedule_bootstrapped activated=True`; row ACTIVE в `automation_schedules`; при неполной матрице — `blocked=True + missing_dependencies` |
| 9 | **Wiring (GAP-1)** | `bootstrap_sla_scan_schedule` + `build_sla_scan_schedule_stack` вызваны в `lifespan` ДО `acquire()` (код-задача, вне docs-only); handler injected через `handler_instances` | `import main` OK; bootstrap-лог на старте; 0 `internal_job_registration_failed` |

### C9.2 Post-activation measurement (после `=1`, окно ≥ 72 ч / ≥ 4 scan-цикла)

| Метрика | Источник | Ожидание / baseline |
|---------|----------|---------------------|
| **Scan duration** | `sla_scan_completed` (batches/scanned/skips), execution `succeeded` latency | длительность execution < 900 s окна; при пустом долге — секунды; **calibrate** первый controlled scan |
| **Overdue detection lag** | время между `due_date` breach-границей и эмиссией; контракт max ≈ **900 s (cadence) + 10 s (dispatch)** | превышение контракта = missed окна → G-11; lag фактический — **calibrate** |
| **Breach event volume** | `sla.breached` эмиссии за цикл (status-CAS: ≤ 1 per SLA), `automation_overdue_backlog` gauge | backlog сходится за ≥ 2 цикла (контракт G-11); темп breach — **calibrate** (первый реальный scan baseline) |
| **Execution latency** | claim→execute→ack (`claim_latency`, `execution_duration`) | lease-горизонт 120 s; handler-время — **calibrate** |
| **Consumer task creation** | `automation_jobs_total{job_type=escalation}` (при full_b5_loop), task/attempt строки | 1 breach → 1 ESCALATION task + 1 attempt (1:1, ID5/N4); 0 дублей |
| **DLQ** | `dead_lettered_total`, `dead_letter_backlog`, `automation_dead_letters` | 0 при здоровом контуре; любая строка на scan-стадии → investigate (G-4) |
| **Org-less skips** | `automation_skip_no_org`, `sla_scan_skip_no_deal` счётчики | ожидаемы только для genuinely org-less/missing deals; доля — **calibrate** |

**Rollback:** `AUTOMATION_SLA_SCAN_ENABLED=0` → рестарт → row CAS-deactivated (INACTIVE), scan-циклы остановлены, реактивная детекция (риск R5 возвращается — документировано); legacy checker штатно НЕ включать.

---

## C10 — Notification request rollout (STG-02 → production)

### C10.1 Verification checklist (перед/в окне `AUTOMATION_NOTIFICATION_REQUESTS_ENABLED=1`)

| # | Аспект | Контракт (код/фrozen) | Verify |
|---|--------|------------------------|--------|
| 1 | **org_id mandatory** | Каждый NotificationRequest несёт org scope (I5/I17); gateway пишет org-namespaced `dedup_key`; `organization_id` — колонка 052; org-less/mismatch → skip+audit или `NoEligibleCandidate` — никогда org-less notification-работа | SQL: `notifications.organization_id` у B5-строк; 0 строк с org-less automation-запросами |
| 2 | **Dedup** | N4: org-namespaced `dedup_key` + partial UNIQUE (056) + lookup-first + **SAVEPOINT race-guard** (`SQLAlchemyNotificationGateway`) | 1 dedup_key → 1 строка (unit, real gateway SQLite: same key → same row id); `_deduplicated_total` растёт только при повторных запросах |
| 3 | **Resolved recipient** | `user_id` резолвится **при создании запроса** (N3, S7 §5), НЕ при доставке; S3/S4 передают разрешённый `user_id`; `NULL` допустим (escalation без получателя — строка персистится, worker не доставляет, audit `invalid_recipient`); `SYSTEM_USER_ID` **отвергается** gateway (`InvalidActorIdentity`, I28/ADR-054 §2.9) | 0 строк с `user_id = 5055acf6…` на B5-пути (grep-аудит); recipient-resolution логи (N3) |
| 4 | **Atomicity** | Gateway — **flush-only, same-tx** (S7 N1): запрос + outbox `notification.requested.v1` в tx CALLER'а; gateway никогда не коммитит сам; при откате tx запрос не персистится | Откат теста → 0 строк; `notification.requested.v1` в той же tx |
| 5 | **Cancellation** | CAS `requested/retryable_failed → cancelled` (та же tx, что аудит/событие); **`sent` нельзя unsent**; cancelled — терминальный (никогда не deliverable без нового request); отмена не отменяет уже отправленное (v1: provider-level cancel вне scope) | unit (cancellation CAS, sent guard); операционная проверка на реальной строке |
| 6 | **No hardcoded recipient** | I28: на B5-пути recipient всегда resolved (per-deal `RecipientResolver` для checkpoint; escalation — trigger-семантика); `5055acf6` grep на B5-пути = **0** | grep-аудит в каждой стадии (G-14) |
| 7 | **EXPLICIT disabled mode** | OFF → gateway raises `NotificationRequestsDisabled` (не silent drop); счётчики `notification_requests_*` не растут | 0 `NotificationRequestsDisabled` в логах при ON; при OFF — disabled-логи |

### C10.2 Request generation отдельно от provider delivery

- **STG-02 (request writer) и STG-09 (delivery worker) независимы по флагам** (ND1 §10): `AUTOMATION_NOTIFICATION_REQUESTS_ENABLED` ≠ `NOTIFICATION_DELIVERY_*`. Запросы генерируются и **безопасно аккумулируются PENDING** при delivery OFF (due-index partial не трогает legacy; S7 §13.2 health показывает backlog).
- Rollout request-генерации (STG-02, затем escalation/reminder send-пути в STG-05b/07) **НЕ блокируется** delivery-стадией: запросы копятся до включения delivery (STG-09, REQUIRES PROVIDER).
- Проверка на STG-02: счётчики `notification_requests_created_total` ≈ 0 в окне (execution/consumers OFF — писать некому); 0 failures; pending ≈ 0.

---

## C11 — Provider production adapter — ⛔ follow-up gate (НЕ реализовать в этой части)

> Статус: **production delivery gate OPEN (G6/G7) — GAP-3A (adapter impl) CLOSED, GAP-3B (controlled validation) PENDING (ЧАСТЬ 6)**. `StubNotificationProvider` (ND3) — явно NON-PRODUCTION (модуль `notification_providers.py`, `provider_type="stub"`, docstring «NOT PRODUCTION CODE — test/dev adapter only»); production-адаптер `SMTPNotificationProvider` (GAP3a `09d9541`) реализован и подключается **конфигурацией (`NOTIFICATION_PROVIDER=smtp` + валидный `SMTP_*`), НЕ кодом runtime** (ND1 §6/A4, GAP3b `a5c4652`). До реальной credential validation (GAP-3B) delivery не включается.

**`StubNotificationProvider` MUST remain explicitly NON-PRODUCTION:** никогда не wire'ить в production; `not_wired` seam (`provider_configured=false` в health, runtime `not_wired`/`unsupported_channel` результаты) — гарантия отсутствия fake-readiness (ND1 §13, «не фейкать доставку»).

Отдельный follow-up gate (класс-B enablement, G8-переклассификация) — **каждый пункт — обязательное условие до STG-09**:

| # | Пункт gate | Требование |
|---|-----------|------------|
| 1 | **Real provider** | Выбран production-провайдер (email/SMS/push), удовлетворяющий `NotificationProvider` Protocol (`send(message, context) -> ProviderResult`); provider-специфичные response-объекты НЕ покидают адаптер (A3) |
| 2 | **Credentials/config** | Креды — через секрет-менеджмент (.env/secret store), НЕ в коде; config.py НЕ содержит SMTP/mail-настроек сегодня — добавить по конвенции settings |
| 3 | **Sandbox validation** | Тестовый sandbox провайдера: send → accept → (retry) → permanent, до production-трафика |
| 4 | **Timeout behavior** | `timeout` класс (retryable) — connect/send timeout; `notification_provider_request_duration` histogram; таймауты не роняют цикл |
| 5 | **Retry policy** | Delivery retry — Notification domain (НЕ S6): max 3, backoff 60→300→900 (×5, cap 900), deterministic jitter (seed = notification_id); retryable allowlist = S6 5-классный набор; delivery-specific классы permanent by construction (ND1 §8.3/§8.4) |
| 6 | **Uncertainty handling** | accepted-then-crash окно (ND3 §5): провайдер принял, ack потерян → unknown-outcome retryable; повтор использует **тот же** `provider_idempotency_key` → провайдерский dedup (нет дубль-send); без подтверждённой provider-идемпотентности delivery включать НЕБЕЗОПАСНО (C4.2) |
| 7 | **Idempotency** | `provider_idempotency_key = {notification_id}:{attempt_number}` (детерминированный, часть `ProviderMessage`, ND1 §5); request-level dedup N4 остаётся |
| 8 | **Failure classification** | `DeliveryFailureClassification` §8.3: timeout/transient_dependency/rate_limited/transient_database/concurrency_conflict → retry; invalid_destination/missing_contact/unsupported_channel/template_missing/permanent_dependency_rejection/policy_specific → permanent; unknown → permanent (R1 poison rule) |
| 9 | **Observability** | ND5 метрики: `notification_provider_request_duration`, `provider_configured` в health; audit `notification_provider_accepted`; НЕ логировать raw destination/тело (privacy, план §11.2) |
| 10 | **Secret management** | Провайдерские секреты не попадают в логи/метрики/events; `ProviderMessage` НЕ содержит raw-секретов (ND1 §5) |
| 11 | **Rollback strategy** | 3 delivery-флага → 0 → рестарт → строки копятся PENDING; claim-first-rollback (`NOTIFICATION_DELIVERY_CLAIMING_ENABLED=0` останавливает НОВЫЕ отправки, in-flight завершаются — ack не гейтится, ND2); sent-строки не откатываются |

---

## C12 — Production notification delivery — rollout gate only (НЕ enable)

> Эта секция определяет **gate включения** STG-09; сам enablement (флаги) НЕ выполняется (GAP-3B блокирует: real credential validation не пройдена). Gate arm'ится после прохождения C11 + GAP-3B (ЧАСТЬ 6 G6.7).

| # | Gate item | Критерий прохождения |
|---|-----------|----------------------|
| 1 | **Provider adapter accepted** | C11 gate пройден полностью; production-адаптер подключён конфигурацией; `provider_configured=true` в `NotificationDeliveryHealthSnapshot` (ND5) |
| 2 | **Delivery E2E** | request → claim → provider send → ack `sent` (стоп на sent/accepted — async receipts недоступны, A5); retry → permanent; recovery re-claim после lease expiry (delivery lease 300 s, ND4 default); e2e на sandbox провайдере |
| 3 | **No unexpected duplicate sends** | provider idempotency key подтверждён у провайдера; 0 dual-send (claim CAS + provenance-routing §11: legacy-строки worker не берёт, worker-строки внешний агент не видит); `notification_claim_conflict_total=0` при 1 worker |
| 4 | **Uncertainty understood** | accepted-then-crash сценарий отработан: retry с тем же ключом → provider dedup (stub-симуляция как образец); команда понимает unknown-outcome семантику |
| 5 | **Cancellation behavior** | CAS `requested/retryable_failed → cancelled`; sent не unsent; cancelled терминальный; отмена не отзывает отправленное (v1) |
| 6 | **Permanent failure handling** | `permanently_failed` — терминальный в `notifications` (НЕ S6 DLQ, ND1 A6); audit + `notification.permanently_failed.v1`; операторский разбор по failure_classification |
| 7 | **DLQ/recovery** | Delivery-«DLQ» = `permanently_failed` + stale-claim recovery (`recovered_total`); `stale_claim_count=0` в покое; recovery никогда не запускает provider inline |
| 8 | **Provider health monitoring** | `notification_delivery_due_count`, `notification_backlog_age`, `stale_claim_count`, `last_success_at`/`last_failure_at` наблюдаются; любой `not_wired` = hard stop (G-7/G-8) |

**Enable action (после gate):** wiring `build_notification_delivery_runtime` в production (GAP-1, код-задача) + 3 флага (`NOTIFICATION_DELIVERY_ENABLED`, `_CLAIMING_ENABLED`, `_RECOVERY_ENABLED`) — неразделимы (ND4 6-hard-dep matrix: scheduler + leader + reconciliation + delivery + claiming + recovery) → рестарт → наблюдение `notification_claimed_total`. **Rollback:** 3 флага → 0 (claiming первым).

---

## C13 — API/Auth (P9 — отдельный трек, НЕ prerequisite для internal execution)

| # | Факт (verified) | Следствие для rollout |
|---|-----------------|------------------------|
| 1 | **`get_current_user` — STUB** (`api/dependencies.py:35–47`): «Currently returns a stub. Will integrate with JWT in a future sprint»; `HTTPBearer(auto_error=False)`; user_id из request-context middleware | Никакой API-эндпоинт не может считаться auth-protected сегодня; trusted actor/org context отсутствует |
| 2 | **Mutation APIs gated** | API-мутации, которые появятся в P9 (DLQ resolve RETRY, cancellation API, system-jobs), обязаны требовать trusted actor/org контекст ДО enablement — отдельный пункт P9-трека |
| 3 | **Public operational APIs not production-ready** | automation health реализован как `GET /health/automation` на health-роутере (GAP4a `c5e1eb5` — конвенция существующих health-роутов, НЕ `/api/v1/automation/health`); `AUTOMATION_DLQ_REPLAY_ENABLED` — vestigial (0 readers, resolve API не реализован); операторский DLQ-доступ — SQL/логи до P9 |
| 4 | **НЕ делать API/auth prerequisite для internal automated execution** | Репозиторий НЕ доказывает зависимость: runtime (scheduler/execution/consumers/scan) — внутренний, DB-driven, без внешней API-поверхности; включение STG-00..08 не требует API/auth. Единственные API-зависимости — операционные (health, DLQ resolve) и они покрываются SQL/логами до P9 |
| 5 | **Membership swap** | `AUTOMATION_ASSIGNMENT_STRATEGY=membership` (ADR-054) — бессмыслен до wiring `assign_*` production callers (GAP-5: 0 callers) — DEFERRED (STG-10) |

---

## C14 — Observability baseline (dashboard/checklist, GAP-4-aware)

> GAP-4 **ЗАКРЫТ** (ЧАСТЬ 5): `GET /health/automation` (GAP4a `c5e1eb5`) + `GET /metrics` (GAP4b `f7693b0`, Prometheus) зарегистрированы; таблица ниже — операторский чек-лист поверх in-memory `AutomationMetrics` + логи + SQL (историческая запись: до GAP-4 внешнего сбора не было; метрики сбрасываются при рестарте worker'а). **НЕТ org ID как high-cardinality label** (I28 test-guard, ND1 §9.3: labels — channel/provider/outcome ТОЛЬКО; org-less агрегаты; GAP4b `ALLOWED_LABELS` пуст).

| Подсистема | Что смотреть (metric/лог/SQL) | Порог/контракт |
|------------|-------------------------------|----------------|
| **Scheduler** | leader: `scheduler_leader` gauge, `leadership_acquired_total`/`leadership_lost_total`, `election_failures_total`; lag: `automation_scheduler_last_tick` (heartbeat); occurrences: `schedule_occurrences_persisted_total`; dispatch errors: `dispatch_failures_total`, `recovery_cycles_total`/`recovery_failures_total` | heartbeat < 120 s (G5); 1 leader (1 worker); `leadership_lost_total=0`; dispatch/recovery failures = 0 (G-9/G-10) |
| **Execution** | claims: `claimed_total`, `claim_conflict_total`, `claim_latency`; successes: `succeeded_total`; failures: `retryable_failed_total`, `permanently_failed_total`; retries: attempt ≤ 3 per job_key (R1), `next_attempt_at`; recovery: `recovered_total`, `stale_claim_count`; DLQ: `dead_lettered_total`, `dead_letter_backlog`, `automation_dead_letters` | attempt ≤ 3 — контракт; stale_claim=0 в покое; любой permanent на здоровой стадии → G-1; DLQ-рост → G-4 |
| **SLA** | scan duration: `sla_scan_completed` (batches/scanned/emitted/skips); lag: время breach-граница → эмиссия (max ≈ 900+10 s); breach count: `sla.breached` эмиссии/цикл (status-CAS ≤ 1 per SLA); org-less skips: `automation_skip_no_org`, `sla_scan_skip_no_deal` | backlog сходится за ≥ 2 цикла (G-11); skip-доля — calibrate; dual-scan = 0 (лог `legacy_sla_checker_not_registered_deprecated_retired`) |
| **Automation (consumers)** | tasks: `automation_jobs_total{job_type=escalation/compliance_review}`, task-логи; reminders: `reminder_sent`/`reminder_cancelled_stale`, `notification_requests_created_total`; escalations: `escalation.triggered` outbox | 1:1 событие→строка (ID5/N4); 0 дублей (G-5); 0 hardcoded recipient (G-14); 0 cross-org строк (G-13) |
| **Notifications (requests + delivery)** | requests: `notification_requests_created_total`/`_deduplicated_total`/`_failures_total`, `notification_requests_pending`; attempts: `notification_claimed_total`, `notification_attempted_total`; sent: `notification_sent_total`; retry: `notification_retry_total`; permanent: `notification_permanent_failure_total`; uncertainty: accepted-then-crash → unknown-outcome retryable (audit `notification_provider_accepted` + provider result); due/backlog: `notification_delivery_due_count`, `notification_backlog_age`; health: `provider_configured`, `not_wired` | `not_wired` = hard stop (G-7/G-8); permanent failure без config-причины → stop; created/dedup ratio — calibrate |
| **Infra** | `/health`, `/health/ready`, `/health/metrics` (outbox backlog), `/version`; `db_connection_state` | outbox backlog baseline (STG-00); DB errors ≥ 2 цикла → G-15 |

---

## C15 — Operational runbook

> Формат каждой процедуры: **Detect → Contain → Roll back/Recover → Verify → Escalate**. Общие инструменты: `journalctl -u realtoros-api`, SQL к automation-таблицам, in-memory metrics, **`GET /health/automation` (GAP4a) + `GET /metrics` (GAP4b, Prometheus)** — операционные сигналы и алерт-маппинг в R-14/R-15 + C15.1 (ЧАСТЬ 5), `sudo systemctl restart realtoros-api` / `deploy/restart.sh` (флаги — env, читаются при старте; rollback = флаг → 0 → рестарт).

| # | Процедура | Detect | Contain | Roll back / Recover | Verify | Escalate |
|---|-----------|--------|---------|---------------------|--------|----------|
| R-1 | **Enable stage** | Стандартная процедура включения стадии (C2): wiring → флаг → рестарт → проверка стартовых логов | НЕ включать следующую стадию до evidence | при аномалии старта: флаг → 0 → рестарт (C4.1) | стартовые логи (`scheduler_started`, `sla_scan_schedule_bootstrapped`, gateway enabled), health OK | on-call: если рестарт не вернул baseline за 15 мин |
| R-2 | **Verify stage** | Observation window: метрики/логи/SQL-снимки по C14 | фиксировать evidence; не двигаться дальше | n/a (стадия работает) | success criteria стадии (C2) | при нарушении любого hard stop (C3) → R-3 |
| R-3 | **Rollback stage** | По abort criteria (C2) / safety gate (C3) | зафиксировать evidence (лог-выгрузка, SQL); остановить rollout (дальнейшие стадии НЕ включать) | флаг(и) → 0 → рестарт; порядок полного rollback сверху вниз (C4); drain existing (C4.1) | post-rollback verification (C4.1: legacy path, frozen counters, scheduler state) | root-cause разбор до повторного входа (STG-00-эквивалентное окно) |
| R-4 | **Scheduler unhealthy** | heartbeat `automation_scheduler_last_tick` stale > 120 s; `tick_*` отсутствуют; `reconciliation_failures_total > 0` устойчиво (G-9) | пометить стадию degraded; наблюдение продолжается | рестарт worker'а → I21a restore (idempotent); если повторяется: проверить reconcile loop/DB-доступ | `scheduler_leader=1`, heartbeat < 120 s, reconcile-логи идут | infra-инцидент (DB, lock contention) → DBA |
| R-5 | **Leader stuck** | `scheduler_leader` gauge ≠ 1; `leadership_lost_total > 0`; churn (G-10) | не запускать ручной dispatch/recovery | рестарт → release()+re-acquire; проверить `PostgresAdvisoryLock` session/connection, lock timeout | ровно 1 effective leader; `leadership_lost_total=0` после стабилизации | multi-worker (>1 leader) — hard stop, investigate lock |
| R-6 | **Execution backlog** | `execution_due_count` / due-work растёт; claims не убывают; `claim_latency` вне lease-горизонта (120 s) | ограничить вход: временно consumer-флаг(и) → 0 (остановить НОВЫЕ attempts) | дать циклу догнать (batch 50/10 s); проверить handler-долготу (долгий handler → lease expiry → recovery); при ядовитой работе — разбор DLQ | backlog убывает; `stale_claim_count=0`; 0 `permanently_failed` | если backlog не убывает 2+ цикла → root-cause handler |
| R-7 | **Recovery storm** | `recovered_total` всплеск; `stale_claim_count > 0` устойчиво (≥ 2 recovery-цикла) | не перезапускать циклы до разбора | проверить lease/CAS: recovery re-claim'ит только expired (CAS `status IN (CLAIMED,RUNNING) AND lease expired`); вручную разобрать stale CLAIMED/RUNNING (claim_token, worker_id) | `stale_claim_count=0`; recovery-лог без failures | если storm повторяется — lease/clock проблема |
| R-8 | **DLQ spike** | `dead_lettered_total` рост; `automation_dead_letters` строки (G-4); **дубликат job_key в DLQ — hard stop** (ID7) | заморозить следующую стадию; НЕ перезапускать циклы | разобрать `last_error`/`last_error_type`; resolve вручную (SQL/логи — API P9 не реализован); починить root cause (payload/classification) | DLQ пуст/заморожен; ретраи не плодят новые строки | если poison-ack повторяется — execution handler bug |
| R-9 | **Notification failure** | `notification_requests_failures_total` рост; `NotificationRequestsDisabled` в логах (при ON); permanent failures (G-6/G-7) | проверить конфигурацию gateway/org; остановить send-пути (consumer → 0 при необходимости) | при disabled-ошибке: проверить флаг (10); при permanent: разобрать failure_classification (invalid_destination/missing_contact/template_missing — config, не retry) | счётчики стабильны; 0 новых failures; pending норма | template/recipient data-ошибки → владелец данных |
| R-10 | **Provider outage** | delivery: `notification_retry_total` рост, `notification_provider_request_duration` аномалии; provider 5xx/timeout (G-8) | `NOTIFICATION_DELIVERY_CLAIMING_ENABLED=0` (остановить НОВЫЕ claim'ы; in-flight завершаются) | дать retry-политике отработать (1/5/15 × max 3) → `retryable_failed` → next_attempt_at; после восстановления провайдера — claiming ON | retry-цикл сходится; `permanently_failed` не растёт (иначе — 4xx reject, разбор) | provider incident → vendor support |
| R-11 | **SLA scan anomaly** | `automation_overdue_backlog` НЕ убывает ≥ 2 цикла; scan-failures; `malformed_skipped > 0` (G-11) | не форсить bootstrap (row INACTIVE при `ok=False` — так и оставить) | проверить кандидатов (keyset, `due_date < before`), emitter CAS (status guard), batch 500×10; при bootstrap-отказе: проверить 7-hard-dep матрицу | backlog сходится; scan-циклы каждые 15 мин; 0 dual-scan | если row INACTIVE при полной матрице — wiring (GAP-1) |
| R-12 | **Consumer duplicate detection** | 1 событие → ≠ 1 строка (тот же job_key, другой id); `*_skip_org_mismatch` рост (G-5, G-13) | stop: не включать другие consumer-стадии | проверить job_key construction (event_id immutable), BaseConsumer dedup, UNIQUE backstop; grep-аудит | 1:1 восстановлен; 0 дублей при replay | если дубль при UNIQUE — ключ-коллизия, root-cause |
| R-13 | **Cross-org isolation incident** | любая строка работы с org ≠ org события (обход skip+audit) — **hard stop** (G-13) | немедленный stop rollout; изолировать строки | проверить org resolve (payload explicit, I17; НИКОГДА через `deals.organization_id`), org-коллизии job_key; пометить строки для ручного разбора | 0 cross-org строк; skip-счётчики объяснимы | security-инцидент → владелец org-данных |
| R-14 | **Automation health endpoint anomaly** (GAP4a) | `GET /health/automation` → `status=blocked` (HTTP **503**) или неожиданный `degraded`; новые sanitized codes в `errors` (`SCHEDULER_HEALTH_UNAVAILABLE`, `EXECUTION_HEALTH_UNAVAILABLE`, `REQUESTS_HEALTH_UNAVAILABLE`, `DELIVERY_HEALTH_UNAVAILABLE`, `AUTOMATION_RUNTIME_NOT_WIRED`, `DELIVERY_GATE_BLOCKED`, `DELIVERY_STACK_NOT_WIRED`); `readiness.warnings` с severity=warning | зафиксировать payload; сопоставить с C3 gate; 503 = enabled runtime unusable — НЕ включать следующую стадию | 503: проверить `readiness.reason` (`blocked_components=…`) → hard dep по C4.1 (rollback стадии) или починить dep; sanitized code → проверить соответствующий builder (лог `automation_health_*_unavailable`), рестарт; `DELIVERY_GATE_BLOCKED` → delivery-флаги без провайдера (GAP-3) | повторный GET → ожидаемый статус (healthy/degraded/disabled, 200); `errors` пуст; статусы секций соответствуют включённым флагам (G5.2) | 503 не снимается рестартом → runtime wiring (GAP-1) / infra (DB) |
| R-15 | **Prometheus scrape anomaly** (GAP4b) | `GET /metrics` → пустая exposition (unwired exporter), 500/404, `CardinalityViolation` (fail-loud), дубли семейств (collision), label-измерения в data lines | не игнорировать пустую exposition — это сигнал unwired exporter; зафиксировать тело ответа | unwired → проверить lifespan-wiring (`app.state.automation_metrics_exporter`), рестарт; cardinality violation / collision — код-уровень (metric name с forbidden token или `_total`-коллизия) → откат коммита-источника | scrape содержит ожидаемые семейства (G5.3); 0 `{` в data lines (ALLOWED_LABELS пуст); content-type `text/plain; version=0.0.4; charset=utf-8` | код-уровень (новая метрика с id-токеном) → автор коммита |
| R-16 | **SMTP provider outage (SMTP down)** | `notification_retry_total` растёт (retryable transient: `smtp_4xx`, `server_unreachable`, `dns_resolution_failed`, `tls_error`, `timeout`); `notification_provider_request_duration` аномалии (высокие/таймауты); health `notifications.delivery.last_failure_at` свежий / `status` не healthy (A-10); audit `notification_retry_scheduled` | `NOTIFICATION_DELIVERY_CLAIMING_ENABLED=0` → рестарт (остановить НОВЫЕ claim'ы; in-flight завершаются — ack не гейтится, ND2); строки копятся pending/retryable_failed | дать retry-политике отработать (1/5/15 × max 3 → `retryable_failed` → `next_attempt_at`, delivery-домен НЕ S6); после восстановления провайдера — `NOTIFICATION_DELIVERY_CLAIMING_ENABLED=1` → рестарт; проверить SMTP endpoint (порт 587/465, STARTTLS/implicit TLS), DNS, TLS-сертификат (G6.3) | `notification_delivery_due_count`/`notification_backlog_age` снижаются; `notification_sent_total` растёт; `permanently_failed` НЕ растёт (иначе 4xx reject — R-18); health `notifications.delivery.status=healthy` | outage > retry-горизонта (3 × backoff ≈ 21 мин + окно) → R-17; provider/инфра-инцидент → владелец SMTP-сервиса |
| R-17 | **Delivery backlog growth** | `notification_delivery_due_count`/`notification_backlog_age` растут/не сходятся при delivery ON (A-7); health `notifications.delivery.oldest_pending_age_seconds` растёт; `notification_delivery_leader=0` (worker не стартовал) | проверить claiming/delivery флаги (worker жив?); при необходимости `NOTIFICATION_DELIVERY_CLAIMING_ENABLED=0` → рестарт | устранить root cause: R-16 (provider down) / R-18 (permanent spike) / worker не стартовал (флаги/лидерство) / конфигурация; дать циклу догнать (dispatch lease 300 s, bounded batch); provenance-routing исключает legacy-строки (worker берёт только automation-originated: `dedup_key`/`source_aggregate_type` NOT NULL, ND1 §11) | backlog_age снижается; due_count сходится к ожидаемому; 0 `not_wired`; health healthy | backlog не сходится ≥ 2 цикла → root-cause (provider/worker); операторский разбор retryable_failed/permanently_failed строк (SQL) |
| R-18 | **Provider permanent failure spike** | `notification_permanent_failure_total` растёт (A-8); health `last_failure_at` свежий; audit `notification_permanent_failure`; error_code: `auth_failed` (SMTPAuthenticationError — конфигурация), `recipient_rejected` (550/551/553 — invalid_destination), `smtp_5xx`, `helo_rejected`, `not_supported` | stop: НЕ перезапускать циклы до разбора; при лавине — `NOTIFICATION_DELIVERY_CLAIMING_ENABLED=0` → рестарт | разобрать `failure_classification`/`error_code` (parent mirror `failure_classification`/`last_error`); `auth_failed` → проверить `SMTP_*` credentials (password ТОЛЬКО через env, никогда в логи/health — G6.3), повторная GAP-3B валидация (G6.6); `recipient_rejected` → data-проблема (адрес), владелец данных; `smtp_5xx`/`helo_rejected`/`not_supported` → server policy/config | `notification_permanent_failure_total` плоский (только config-причины); retry-цикл сходится; `notification_sent_total` растёт | auth/config → владелец SMTP-сервиса; массовый recipient reject → владелец данных; повторяющийся permanent без причины → G-7 hard stop + C11/C12 gate review |

### C15.1 Alert mapping (docs-only — Alertmanager/Grafana НЕ provision'ятся)

> Только документация маппинга «сигнал → условие → действие»: инфраструктура алертинга (Alertmanager/Grafana/PagerDuty) НЕ настраивается в этой части и НЕ является prerequisite стадий. Пороги — кодовые контракты (колонка «Condition»); всё без контракта — **«calibrate during first controlled stage»** (C3/D). Источники сигнала: `GET /health/automation` (поля payload — G5.2) и `GET /metrics` (семейства — G5.3).

| # | Alert | Signal (health payload / metrics family) | Condition (alert) | Sev | Action |
|---|-------|------------------------------------------|-------------------|:---:|--------|
| A-1 | **Stale claims > threshold** | `execution.stale_claim_count` / `stale_claim_count` gauge | > 0 устойчиво ≥ 2 recovery-цикла (30 с) — recovery не сходится (G-2) | high | R-7 (recovery storm) |
| A-2 | **No scheduler leader** | `scheduler.is_leader=false` + `leadership_state` / `scheduler_leader=0` gauge | `scheduler_enabled` ∧ leader gauge = 0 (1 worker: обязан быть 1; G-10) | critical | R-5 (leader stuck) |
| A-3 | **Oldest due too old** | `execution.oldest_due_age_seconds` / `backlog_age` gauge | > lease-горизонт **120 s** (контракт) — execution не сходится | high | R-6 (execution backlog) |
| A-4 | **DLQ growth** | `execution.dead_letter_backlog` / `dead_lettered_total`, `dead_letter_backlog` | любая DLQ-строка в STG-03/04 (пустая система — контракт); рост без причины на consumer-стадиях; **дубликат job_key (ID7) — hard stop** | critical | R-8 (DLQ spike) |
| A-5 | **SLA scan not successful** | `sla.status/schedule_active/matrix_ok/last_success_at` / `sla_scan_occurrences_persisted_total`, audit `sla_scan_completed` | `last_success_at` stale > cadence 900 s + dispatch 10 s (контракт); counter не растёт; `matrix_ok=false` при полной матрице | high | R-11 (SLA scan anomaly) |
| A-6 | **Consumer blocked while flag ON** | `consumers.blocked_count>0` + items `routing/readiness` / `automation_consumer_routing_mode_<c>=2` gauge | consumer-флаг ON ∧ routing=blocked (конфигурационная ошибка — consumer молча на legacy, GAP2a fail-closed) | high | R-1 (enable stage: проверить EnablementReport/цепь; Шаг A = queue-only) |
| A-7 | **Delivery backlog growth** | `notifications.delivery.due_count/oldest_pending_age_seconds` / `notification_delivery_due_count`, `notification_backlog_age` | delivery enabled ∧ backlog_age растёт / не сходится (STG-09, после C11 gate) | high | R-17 (delivery backlog growth) / R-9 |
| A-8 | **Provider permanent failure spike** | `notifications.delivery.last_failure_at` / `notification_permanent_failure_total`, `notification_provider_request_duration` | permanent failure без config-причины (G-7); `provider_configured=false` при delivery-флагах ON = gate-blocked (GAP-3B) | critical | R-18 (provider permanent failure spike) → C11/C12 gate |
| A-9 | **SMTP auth/credential failure** | `notification_permanent_failure_total{error_code=auth_failed}`, health `notifications.delivery.provider_configured` | `auth_failed` permanent (SMTPAuthenticationError — конфигурация, не retry; G6.4) | critical | R-18 → проверить `SMTP_*` credentials (никогда не логировать password) → повторная GAP-3B валидация (G6.6) |
| A-10 | **SMTP TLS/transport failure** | `notification_retry_total`, `notification_provider_request_duration`, error_code `tls_error`/`server_unreachable`/`dns_resolution_failed`/`timeout` | устойчивый retry-рост без сходимости (transient 4xx/timeout/TLS) — SMTP endpoint недоступен или TLS-политика нарушена (G6.3) | high | R-16 (SMTP provider outage) |

---

## C16 — Final rollout matrix

> Статусы: **READY** (стадия спланирована, включаема после указанных prerequisites/wiring) · **BLOCKED** · **DEFERRED** · **REQUIRES PROVIDER** · **REQUIRES AUTH**. Prerequisites в скобках — код-задачи вне этой docs-only части (GAP-1/GAP-2 wiring).

| Stage | Capability | Flag(s) | Prerequisites | Risk | Observation | Success criteria | Abort criteria | Rollback | **Status** |
|-------|-----------|---------|---------------|:----:|-------------|------------------|----------------|----------|:----------:|
| **STG-00** | Baseline & foundation (persistence) | `AUTOMATION_PERSISTENCE_ENABLED` | DB head 057; import OK; systemd green | низкий (декларативен, 0 readers) | 24–48 ч; `/health*`, логи startup | 24 ч без ERROR; tables exist/empty | ошибки миграций; ERROR рост | флаг → 0 (инертен) | **READY** |
| **STG-01** | Scheduler stack (tick + leader + reconcile) | `AUTOMATION_SCHEDULER_ENABLED`, `_LEADER_ELECTION_ENABLED`, `_RECONCILIATION_ENABLED` (неразделимы) | STG-00; **wiring done (GAP1a/GAP1b)** — `acquire()`/`release()` в lifespan через `runtime_composition.py` | средний (runtime впервые в проде) | 48–72 ч; heartbeat, leader gauge, reconcile-логи | heartbeat < 120 s; 1 leader; 0 reconciliation_failures; restart-test | heartbeat stale; leadership churn; DB-lock | 3 флага → 0 → рестарт | **READY** |
| **STG-02** | Notification requests writer (S7 N1) | `AUTOMATION_NOTIFICATION_REQUESTS_ENABLED` | STG-00 (056); hard edge E4/E13 (до исполнения reminder/escalation work) | низкий (писать некому в окне) | 24–48 ч; `notification_requests_*` | 0 `NotificationRequestsDisabled`; counters ≈ 0 | всплеск failures (validation/org) | флаг → 0 (EXPLICIT disabled) | **READY** |
| **STG-03** | Execution & dispatch (S5c/S6) | `AUTOMATION_SCHEDULER_DISPATCH_ENABLED`, `AUTOMATION_CLAIMING_ENABLED`, `AUTOMATION_EXECUTION_ENABLED` (неразделимы) | STG-01, STG-02; **wiring done (GAP1a/GAP1b)** — dispatch loop в составе `ProductionAutomationRuntime` | средний | 48–72 ч; `dispatch_cycles_total`, claim-метрики | 0 claims при 0 due-work; 0 dispatch_failures; conflicts=0 | dispatch-failures; спонтанные claims | `AUTOMATION_EXECUTION_ENABLED=0` (+dispatch, claiming) | **READY** |
| **STG-04** | Recovery & DLQ writer (S8) | `AUTOMATION_SCHEDULER_RECOVERY_ENABLED`, `AUTOMATION_RECOVERY_ENABLED` (неразделимы) | STG-03; **wiring done (GAP1a/GAP1b)** — recovery loop в составе `ProductionAutomationRuntime` | низкий (пустая система) | 24–48 ч; `recovery_cycles_total`, DLQ | 0 recovery_failures; stale=0; DLQ пуст | dead_lettered рост без due-work | `AUTOMATION_RECOVERY_ENABLED=0` (+recovery-cycle) | **READY** |
| **STG-05** | Consumer sla_breach (S8a) | `AUTOMATION_CONSUMER_SLA_BREACH_ENABLED` (+ `AUTOMATION_CONSUMER_QUEUE_ONLY_ENABLED` для Шага A) | STG-03, STG-02, STG-04; **GAP-2 CLOSED** — Шаг A = queue-only флаг, Шаг B = execution-цепь (policy отдаёт реальные флаги) | средний (первый реальный due-work; escalation → NotificationRequest) | 72 ч; jobs/job_type=escalation, idempotency 1:1, org skips | 0 дублей; escalation → NotificationRequest; 0 permanent; org isolation | дубли; cross-org; permanent/DLQ рост | флаг → 0 (legacy для новых событий; drain existing) | **READY** |
| **STG-06** | Consumer compliance_check (S8b) | `AUTOMATION_CONSUMER_COMPLIANCE_CHECK_ENABLED` | STG-03; **GAP-2 CLOSED** — immediate path, runtime deps НЕТ (флаг ON → READY) | низкий (CREATE_TASK only, без notification) | 72 ч; task-логи, idempotency | 0 дублей; task с корректным org; 0 notification-строк от этого consumer | дубли; payload-org нарушения | флаг → 0 | **READY** |
| **STG-07** | Consumer checkpoint_reminder (S8c) | `AUTOMATION_CONSUMER_CHECKPOINT_REMINDER_ENABLED` (+ queue-only для Шага A) | STG-02 (hard E13), STG-03, STG-04; **GAP-2 CLOSED** (как STG-05) | средний (reminder → NotificationRequest через 24 h; recipient N3) | 72 ч; reminder-логи, recipient resolution, suppression | reminder + NotificationRequest; 0 дублей; 0 hardcoded recipient; suppression работает | дубли-reminders; hardcoded recipient (I28); failures | флаг → 0 | **READY** |
| **STG-08** | SLA scan (P6b) | `AUTOMATION_SLA_SCAN_ENABLED` (+ matrix 2,3,4,16,17,18; full_b5_loop=19) | STG-01/03/04, STG-05; **wiring done (GAP1a/GAP1b)** — bootstrap в lifespan ДО acquire (idempotent, matrix-gated); legacy checker OFF | средний (первый scan baseline; R5 closure) | 72 ч (≥ 4 цикла); backlog, breach volume, scan duration | row ACTIVE; backlog сходится; 0 dual-scan; полный контур breach→NotificationRequest | bootstrap-отказ (row INACTIVE); dual-scan; scan-failures | `AUTOMATION_SLA_SCAN_ENABLED=0` (R5 риск возвращается — документировано) | **READY** |
| **STG-09** | Notification delivery (ND1–ND5) | `NOTIFICATION_DELIVERY_ENABLED`, `_CLAIMING_ENABLED`, `_RECOVERY_ENABLED` (неразделимы) | STG-02, STG-01; **wiring done (GAP1a/GAP1b)** — ND4 stack в composition, `gate_blocked` без провайдера; **GAP-3A CLOSED** (SMTP adapter, ЧАСТЬ 6); **GAP-3B (controlled validation) — обязателен** (real SMTP endpoint + credentials); ND4 6-hard-dep matrix | **высокий** (внешний side effect; uncertainty; неотзываемость sent) | 72 h+ после снятия блокеров; `notification_claimed_total` и др. ND5 | provider_configured=true; 0 not_wired; sent ≥ attempted − failed; 0 дубль-send; backlog_age снижается | not_wired; permanent growth; дубли-отправки | 3 флага → 0 (claiming первым) | **REQUIRES VALIDATION** (GAP-3B PENDING; C11 gate; NO-GO до real credential validation — ЧАСТЬ 6 G6.7) |
| **STG-10** | Optional ops & API (P9) | `AUTOMATION_DLQ_REPLAY_ENABLED` (reserved), `AUTOMATION_ASSIGNMENT_STRATEGY=membership`, API-флаг (нет в config) | STG-05..08; auth-стабильность (E8); assign_* callers wiring (GAP-5) | операционный | — | — | — | — | **DEFERRED** (API-подмножество: **REQUIRES AUTH** — `get_current_user` stub, P9) |

**Итог:** **9 READY** (STG-00..08 — GAP-1 wiring выполнен (GAP1a/GAP1b); GAP-2 ЗАКРЫТ (GAP2a `b9f5a20` + GAP2b — policy отдаёт реальные флаги, fail-closed BLOCKED→legacy, явный queue-only)) · **1 REQUIRES VALIDATION** (STG-09 — GAP-3A CLOSED, GAP-3B PENDING, ЧАСТЬ 6) · **1 DEFERRED** (STG-10, API-часть REQUIRES AUTH) · **0 BLOCKED** (блокеры не «вечные» — это задокументированные prerequisites/гейты).

---

## C17 — Go/No-Go checklist

> Легенда: ✅ готово (evidence) · ⚠️ условно (prerequisite/код-задача или наблюдение вне prod) · ⛔ не готово. Вердикт — в C18.

### Architecture
| Check | Статус | Evidence |
|-------|:------:|----------|
| ADR-043 Accepted | ✅ | `docs/adr/ADR-043-automation-bounded-context.md` — status: Accepted (2026-07-31) |
| ADR-054 Accepted | ✅ | `docs/adr/ADR-054-organization-membership.md` — status: Accepted (2026-08-05, reviewed 2026-08-08) |
| Gate G8 Closed | ✅ | C0 appendix B: G8 ✅ CLOSED (ADR-043 Accepted; readiness A: COMPLETE, B: COMPLETE with provider deferred, C: PENDING) |

### Runtime
| Check | Статус | Evidence |
|-------|:------:|----------|
| DB head 057 | ✅ | alembic head 057 (single head); миграции 049–057 цепочкой |
| Scheduler healthy | ✅ (impl) / ✅ (prod wiring) | runtime конструктивен, unit/integration green (G4); **GAP-1 закрыт (GAP1a+GAP1b)**: `acquire()`/`release()` в lifespan через `runtime_composition.py`; lifecycle 20 тестов green; acquire() no-op при OFF |
| Execution healthy | ✅ (impl) / ✅ (prod wiring) | S6 claim→execute→ack, ID3, CAS; dispatch/recovery loops в составе `ProductionAutomationRuntime` (GAP1a); запуск — флагами STG-03 |
| Recovery tested | ✅ | S8 expired-claim recovery + DLQ writer; crash-tests G4; `test_*_recovery*` green |
| DLQ operational | ✅ (механика) / ⚠️ (ops) | `automation_dead_letters` + `AutomationRecoveryService`; resolve API P9 НЕ реализован — операторский разбор SQL/логами (resolve API — P9 backlog) |
| Observability active | ✅ | `GET /health/automation` (GAP4a `c5e1eb5`) + `GET /metrics` Prometheus (GAP4b `f7693b0`); GAP-4 **CLOSED** (ЧАСТЬ 5); in-memory `AutomationMetrics` + логи + SQL как доп. источники (C14 checklist) |

### Consumers
| Check | Статус | Evidence |
|-------|:------:|----------|
| Coexistence green | ✅ | M3 fleet `test_consumers_coexistence.py` (18 тестов) + S8a–S8c (841→917→1040 passed); single-active-path доказан |
| Rollback tested | ✅ | per-consumer флаг OFF → legacy (S8a–S8c rollback tests); C4.1 таблица; drain semantics |
| No recursion | ✅ | S8d test 7: B5 outbox `EVENT_*` вне publisher `EVENT_TYPES`; consumers не публикуют |
| Idempotency proven | ✅ | idempotency matrix s8 §12.3 (ID1/ID2/ID3/ID5/N4) + unit |
| Readiness policy (GAP-2) | ✅ | GAP2a `b9f5a20` (readiness.py + main.py policy wiring) + GAP2b (этот коммит): `test_gap2_consumer_readiness.py` 43 теста green — dependency matrix, fail-closed BLOCKED→legacy, explicit QUEUE_ONLY, EnablementReport, builder flag passthrough |

### Notifications
| Check | Статус | Evidence |
|-------|:------:|----------|
| Request runtime healthy | ✅ | `SQLAlchemyNotificationGateway` production, 0 test doubles (S7c); org-namespaced dedup N4; disabled mode EXPLICIT |
| Provider status explicit | ✅ (GAP-3A CLOSED) / ⛔ (GAP-3B PENDING) | `SMTPNotificationProvider` — production adapter реализован (GAP3a `09d9541`), wire-ится конфигурацией (GAP3b `a5c4652`), sandbox-тулинг готов (GAP3c `ff57201`); `StubNotificationProvider` — явно NON-PRODUCTION; `not_wired` seam; **controlled validation (GAP-3B) НЕ пройдена — реальные SMTP credentials недоступны** → STG-09 NO-GO (ЧАСТЬ 6 G6.7) |
| Cancellation/uncertainty semantics documented | ✅ | ND1 §12 (cancellation), ND3 §5 (accepted-then-crash), C12 gate items |

### Operations
| Check | Статус | Evidence |
|-------|:------:|----------|
| Runbook ready | ✅ | C15 (15 процедур R-1..R-15 + алерт-маппинг A-1..A-8, Detect→Contain→Roll back/Recover→Verify→Escalate) |
| On-call ownership | ⚠️ | не назначен в этом документе — операционная ответственность (кто эскалирует R-1..R-15) назначается владельцем сервиса ДО первой стадии |
| Rollback verified | ✅ (дизайн) / ⚠️ (прод-прогон) | C4 (rollback design + «Rollback НЕ безопасен»); прод-прогон rollback — часть каждой стадии (R-3) |

---

## C18 — Deliverables summary (индекс разделов + финальный вердикт)

### Индекс rollout-плана (части 1–3)

| Раздел | Содержание | Где |
|--------|-----------|-----|
| **C0** | Readiness audit: 21 флаг (19 OFF / 1 ON / 1 string), reader map, окружение, 7 GAP | часть 1 |
| **C1** | Dependency DAG: 7 слоёв, 13 рёбер (E1–E13), отклонение E4 (S7 writer до execution) | часть 1 |
| **C2** | Rollout stages STG-00..10 (полные шаблоны стадий) | часть 1 |
| **C3** | 16 safety gates (G-1..G-16), hard stop правила | часть 2 |
| **C4** | Rollback design: per-stage таблица, «Rollback НЕ безопасен» (irreversible send, uncertainty, schema, events) | часть 2 |
| **C5** | Legacy coexistence M3: single-active-path, 4-й legacy путь (dual-scan guard) | часть 2 |
| **C6** | Scheduler rollout S-1..S-6 + verification-инварианты | часть 2 |
| **C7** | Execution rollout: риск-профиль STG-05a/05b/06/07, инварианты | часть 2 |
| **C8** | Consumer rollout: per-consumer чек-лист, wiring prerequisite GAP-2, legacy status | часть 3 |
| **C9** | SLA rollout: pre-activation verification (9 пунктов), post-activation measurement | часть 3 |
| **C10** | Notification request rollout: 7-пунктный checklist, request-генерация отдельно от delivery | часть 3 |
| **C11** | Provider production adapter: follow-up gate (11 пунктов), stub NON-PRODUCTION | часть 3 |
| **C12** | Production notification delivery: rollout gate only (8 gate items), НЕ enable | часть 3 |
| **C13** | API/Auth: `get_current_user` stub, НЕ prerequisite для internal execution | часть 3 |
| **C14** | Observability baseline: dashboard/checklist по 6 подсистемам, org-less labels | часть 3 |
| **C15** | Operational runbook: 13 процедур (R-1..R-13), Detect→Contain→Recover→Verify→Escalate | часть 3 |
| **C16** | Final rollout matrix: 11 стадий, статусы READY/BLOCKED/DEFERRED/REQUIRES PROVIDER/REQUIRES AUTH | часть 3 |
| **C17** | Go/No-Go checklist: Architecture / Runtime / Consumers / Notifications / Operations | часть 3 |
| **ЧАСТЬ 4** | GAP-2 closure: consumer dependency matrix, readiness policy (fail-closed / queue-only), EnablementReport startup validation, stage mapping STG-00..08, rollback behavior; GAP-3/GAP-4 остаются open | часть 4 |

### Финальный вердикт

**План: ✅ READY (docs-only принят).** 22-флаговый инвентарь, DAG, 11 стадий, 16 safety gates, rollback-дизайн, coexistence-модель, runbook, матрица и go/no-go — задокументированы с evidence-ссылками; commits `27122c4` (часть 1), `2028fa1` (часть 2), `8204689` (часть 3), `a0bf183` (GAP1a wiring), GAP1b (lifecycle-тесты), `b9f5a20` (GAP2a readiness model), GAP2b (readiness-тесты + adapter fix + ЧАСТЬ 4), `c5e1eb5` (GAP4a health), `f7693b0` (GAP4b Prometheus), GAP4c — этот коммит (ЧАСТЬ 5).

**Enablement: ⚠️ УСЛОВНЫЙ GO для STG-00..08** — при выполнении оставшихся код-пререквизитов перед соответствующими стадиями:
1. **GAP-1 wiring — ВЫПОЛНЕН (GAP1a `a0bf183` + GAP1b, этот коммит):** `build_production_automation_runtime` (`runtime_composition.py`) wire-ится в `main.py` lifespan — SLA scan bootstrap ДО `acquire()`, scheduler `acquire()`/`release()`, ND4 delivery stack (`delivery_gate_blocked` без production-провайдера); lifecycle-покрытие `test_gap1_runtime_composition.py` (20 тестов, 7 классов). Код-задача перед STG-01/03/04/08/09 больше не требуется;
2. **GAP-2 — ВЫПОЛНЕН (GAP2a `b9f5a20` + GAP2b, этот коммит):** consumer readiness policy (readiness.py) + real-flag passthrough в builder'ы + fail-closed routing (BLOCKED→legacy) + явный queue-only (Шаг A) + стартовый `EnablementReport`; код-пререквизит для STG-05/06/07 больше не требуется — Шаг A = флаг `AUTOMATION_CONSUMER_QUEUE_ONLY_ENABLED`, Шаг B = execution-цепь;
3. **GAP-4 — ЗАКРЫТ (GAP4a `c5e1eb5` + GAP4b `f7693b0` + GAP4c, этот коммит):** `GET /health/automation` + `GET /metrics` (Prometheus) активны; контракт, каталог метрик, scope-семантика, stage evidence — ЧАСТЬ 5.

**NO-GO для полной доставки (STG-09):** GAP-3A (production `SMTPNotificationProvider` — GAP3a `09d9541` + GAP3b `a5c4652` + GAP3c `ff57201`) **CLOSED**, НО **GAP-3B (controlled validation) PENDING** — реальные SMTP endpoint + credentials недоступны → delivery НЕ включается до прохождения sandbox-процедуры (ЧАСТЬ 6 G6.6/G6.7); `StubNotificationProvider` остаётся NON-PRODUCTION и в composition НЕ wire-ится (любой delivery-флаг без production-провайдера → `delivery_gate_blocked`).

**Запись по этому коммиту (GAP2b):** все defaults остаются **disabled** (прод на флагах OFF; `.env` без `AUTOMATION_*` — **ни одна стадия этим коммитом не включена**); enablement по-прежнему **PENDING**; **GAP-2 ЗАКРЫТ** (GAP2a `b9f5a20` + GAP2b — readiness policy, fail-closed, queue-only, EnablementReport, 43 теста); **GAP-3 — ОСТАЁТСЯ OPEN на момент части 4** (закрыт по реализации позже: GAP-3A — GAP3a `09d9541` + GAP3b `a5c4652` + GAP3c `ff57201`, ЧАСТЬ 6; GAP-3B/GAP-3C PENDING); **GAP-4 — ОСТАЁТСЯ OPEN на момент части 4** (закрыт позже: GAP4a `c5e1eb5` + GAP4b `f7693b0` + GAP4c — ЧАСТЬ 5).

**DEFERRED:** API/auth (STG-10, `get_current_user` stub → **REQUIRES AUTH**), DLQ resolve API, membership swap (GAP-5: 0 `assign_*` production callers). API/auth НЕ является prerequisite для internal automated execution (репозиторий не доказывает зависимость — C13).

**Следующие шаги (вне этой docs-only части):** назначение on-call ownership, затем прохождение стадий STG-00 → STG-08 с evidence-гейтами C2/C3 + G5.6 (health/metrics evidence per stage; consumer-стадии: Шаг A = `AUTOMATION_CONSUMER_QUEUE_ONLY_ENABLED=1`, Шаг B = execution-цепь); STG-09 — после C11 gate (GAP-3, OPEN); STG-10 — отдельный P9-трек (DLQ resolve API, API/auth).

---

## Приложения (часть 3)

### F. Scope guard (часть 3)

Включение флагов, provider adapter, API/auth, изменения кода, изменения ADR, часть 4 (post-rollout: удаление legacy-путей, `5055acf6`-констант, removal-условия G6/G7, membership swap wiring) — НЕ входят в эту часть.

---

# ЧАСТЬ 4 — GAP-2 closure: consumer runtime readiness policy (GAP2a `b9f5a20` + GAP2b — этот коммит)

> **HEAD:** GAP2b (этот коммит, после `b9f5a20` GAP2a) · **Ветка:** `feature/b5-business-automation` · **DB head:** `057` (без изменений)
> **Scope (часть 4):** закрытие GAP-2 (C0.3 #2, C8.2) — consumer dependency matrix, runtime readiness policy (fail-closed + explicit queue-only), startup validation (`EnablementReport`), stage mapping STG-00..08, rollback behavior. **GAP-3 / GAP-4 остаются OPEN** (запись — G4.7).
> **Часть 4 — docs-only:** включение флагов, provider adapter, API/auth, изменения ADR НЕ выполняются (scope guard, приложение G). Исключение — GAP2b adapter bug fix в составе этого коммита (см. G4.1).
>
> Источники фактов: `backend/services/automation/readiness.py` (GAP2a: `AutomationRuntimeFlags`, `ConsumerDependency` matrix, `ConsumerRuntimeStatus`/`ConsumerRuntimePolicy`, `EnablementReport`, `validate_automation_enablement`, `record_startup_metrics`), `backend/main.py:161–292` (GAP2a wiring: policy → consumer AND builder, startup readiness summary, warning-логи), `backend/config.py:105` (`AUTOMATION_CONSUMER_QUEUE_ONLY_ENABLED`, default False), `compliance_check_adapter.py` / `checkpoint_reminder_adapter.py` (GAP2b: session-bound resolvers), `test_gap2_consumer_readiness.py` (GAP2b: 43 теста).

## G4.1 Статус GAP-2: CLOSED (GAP2a + GAP2b)

| Коммит | Содержание |
|--------|-----------|
| **GAP2a** `b9f5a20` | `readiness.py` — модель readiness (dependency matrix, fail-closed policy, queue-only control, `EnablementReport`); `main.py` — wiring: policy → consumer AND builder (реальные флаги); `config.py` — `AUTOMATION_CONSUMER_QUEUE_ONLY_ENABLED` (default False) |
| **GAP2b** (этот коммит) | 43 теста `test_gap2_consumer_readiness.py` (builder passthrough · routing sla_breach/compliance/checkpoint · startup validation · 3 integration e2e: полный loop ИСПОЛНЯЕТСЯ (не write-only), rollback → legacy, compliance immediate); bug fix в адаптерах — `_SessionBoundTaskOrgResolver` / `_SessionBoundRecipientResolver` / `_SessionBoundReminderOrgResolver` вместо bare closures (frozen Protocol вызывает резолверы как методы — bare closure не экспонирует атрибут) |

**Verdict:** GAP-2 **CLOSED**. Код-пререквизит «проброс execution-флагов в builder'ы» больше не существует — policy делает это автоматически; write-only стадия — явный флаг, а не молчаливое поведение.

## G4.2 Consumer dependency matrix (источник: readiness.py `_CONSUMER_DEPENDENCIES`)

| Consumer | Required chain (missing → не READY) | Обоснование (hard edges) |
|----------|-------------------------------------|--------------------------|
| **sla_breach** (S8a) | 8 deps: `AUTOMATION_SCHEDULER_ENABLED` · `AUTOMATION_SCHEDULER_LEADER_ELECTION_ENABLED` · `AUTOMATION_SCHEDULER_DISPATCH_ENABLED` · `AUTOMATION_CLAIMING_ENABLED` · `AUTOMATION_EXECUTION_ENABLED` · `AUTOMATION_SCHEDULER_RECOVERY_ENABLED` · `AUTOMATION_RECOVERY_ENABLED` · `AUTOMATION_NOTIFICATION_REQUESTS_ENABLED` | durable ESCALATION attempt → S6 execution (S5c dispatch loop — единственный claim→execute драйвер, E2/E8); escalation send пишет NotificationRequest в той же tx (E4/E9 hard); recovery — страховка (E3) |
| **compliance_check** (S8b) | **нет** (пустая матрица) | CREATE_TASK only — задача И ЕСТЬ результат; синхронный immediate path, без deferred S6 work, без notification (C1 «Не форсировано») |
| **checkpoint_reminder** (S8c) | 8 deps (тот же `_FULL_LOOP_CHAIN`) | STAGE_ENTRY reminder пишется синхронно (write capability = consumer flag), НО send через 24 h (S3 → S7) требует полной execution-цепи + S7 writer (E13 hard) |

Bounded коды (логи/метрики): `SCHEDULER` · `LEADER_ELECTION` · `EXECUTION_DISPATCH` · `CLAIMING` · `EXECUTION` · `RECOVERY_DISPATCH` · `RECOVERY` · `NOTIFICATION_REQUESTS`.

## G4.3 Runtime readiness policy (fail-closed — никогда silent write-only)

| Consumer flag | Execution chain | `AUTOMATION_CONSUMER_QUEUE_ONLY_ENABLED` | Routing | Builder flags | Наблюдение |
|---------------|-----------------|:----------------------------------------:|---------|---------------|------------|
| OFF (default) | — | — | **legacy** | False | — |
| ON | полная | — | **b5 / READY** | реальные (True) | `automation_consumer_routing_mode_<c>=1` |
| ON | missing | **True** | **b5 / QUEUE_ONLY** | реальные (цепь выключена) | `automation_consumer_queue_only_total_<c>`, missing envs/codes в логе |
| ON | missing | **False (default)** | **BLOCKED** | effective_b5=False | `automation_consumer_routing_mode_<c>=2`, `automation_consumer_runtime_blocked_total_<c>`; consumer ОСТАЁТСЯ на legacy |

- **Fail-closed:** ON + missing chain + queue-only OFF → BLOCKED: B5 НЕ включается, consumer остаётся на legacy-пути (M3 coexistence/rollback), события НЕ теряются (legacy обрабатывает). Никогда silent write-only, никогда silent drop.
- **Explicit queue-only:** ON + missing chain + queue-only ON → B5 QUEUE_ONLY: write-only стадия наблюдения (C8.2 Шаг A) — durable work пишется, исполнения нет; missing deps отчётливо в стартовом логе.
- **Builder passthrough:** policy несёт реальные `execution_enabled`/`claiming_enabled`/`recovery_enabled`/`notification_requests_enabled` — адаптер composition строится с фактическими флагами (GAP-2 fix), никаких silent defaults.
- **Один глобальный переключатель queue-only** (НЕ per-consumer, config.py:105): write-only наблюдение всех трёх consumer'ов управляется одним флагом.

## G4.4 Startup validation — EnablementReport (GAP2a §7, non-fatal)

`validate_automation_enablement(settings)` вызывается в composition root (`main.py:276`): per-consumer status + cross-cutting warning-классификации. **Non-fatal by design** — safe disabled defaults никогда не становятся startup-ошибками; BLOCKED-комбинации наблюдаемы, а не фатальны.

| code | severity | classification | Смысл |
|------|:--------:|----------------|-------|
| `scheduler_without_execution` | info | valid | STG-01: scheduler ON, execution OFF — валидная scheduler-only стадия |
| `requests_without_delivery` | info | valid_queue_only | STG-02: S7 writer ON, delivery OFF — запросы копятся PENDING (C10.2) |
| `sla_scan_without_b5_consumer` | info | valid | scan ON, B5 consumer OFF → события идут legacy (full_b5_loop=False), не silent drop |
| `execution_without_claiming` | warning | blocked | STG-03 флаги неразделимы (`ExecutionDispatchLoop.enabled = claiming ∧ execution`) — цикл disabled |
| `execution_without_recovery` | warning | warning_degraded | expired claims копятся до ручного вмешательства; DLQ writer живёт под execution |
| `delivery_without_provider` | warning | blocked | delivery-флаг ON без production-провайдера → `delivery_gate_blocked` (GAP-3) |

Startup-лог: `automation_consumer_readiness consumer=%s routing=%s readiness=%s b5_effective=%s missing=%s codes=%s` + `automation_enablement_<code> severity=%s classification=%s detail=%s` (%s-positional only — S6 regression guard, никаких произвольных kwargs/секретов). Метрики: bounded per-consumer gauge (0 legacy / 1 b5 / 2 blocked) + counters blocked/queue_only; org ids отсутствуют (I28).

## G4.5 Stage mapping (STG-00..08)

| Stage | Readiness видит | Механика |
|-------|-----------------|----------|
| STG-00 (baseline) | все legacy, пустой report | defaults OFF; validator не ругается |
| STG-01 (scheduler stack) | info `scheduler_without_execution` | валидная scheduler-only стадия; 0 blocked consumers |
| STG-02 (S7 writer) | info `requests_without_delivery` | запросы копятся PENDING |
| STG-03 (execution & dispatch) | (consumers OFF) | execution без claiming → warning blocked; без recovery → warning degraded |
| STG-04 (recovery) | — | recovery-флаги входят в consumer-матрицу (deps `RECOVERY`/`RECOVERY_DISPATCH`) |
| STG-05 (sla_breach) | Шаг A: QUEUE_ONLY (queue-only ON) → Шаг B: READY (полная chain) | 8 deps матрицы |
| STG-06 (compliance_check) | READY сразу (пустая матрица) | immediate path, флаг ON достаточен |
| STG-07 (checkpoint_reminder) | Шаг A: QUEUE_ONLY → Шаг B: READY | 8 deps матрицы |
| STG-08 (SLA scan) | info `sla_scan_without_b5_consumer` (если 19 OFF) | full_b5_loop = 19 ON → контур до NotificationRequest |

## G4.6 Rollback behavior

- **Consumer rollback (STG-05/06/07):** consumer-флаг → 0 → рестарт → policy отдаёт `effective_b5_enabled=False` → routing **legacy** для новых событий (M3); durable B5-работы доигрываются execution-стеком (drain, C4.1). Тот же механизм, что и раньше — теперь с явным логом `routing=legacy`.
- **Отмена Шага A (queue-only → blocked):** `AUTOMATION_CONSUMER_QUEUE_ONLY_ENABLED=0` при неполной chain → BLOCKED: consumer возвращается на legacy; durable-строки Шага A остаются evidence (чистка — отдельная операционная задача).
- **Rollback НЕ требует schema rollback** (I31 forward-only; флаги бинарные, читаются при старте; рестарт = `sudo systemctl restart realtoros-api` / `deploy/restart.sh`).
- Инвариант: **никакая комбинация флагов не даёт silent write-only или silent drop** — либо legacy (OFF/BLOCKED), либо явный QUEUE_ONLY (метрика + лог), либо READY (полный loop).

## G4.7 Открытые GAP (запись — остаются OPEN)

- **GAP-3 — OPEN:** production provider adapter отсутствует (только `StubNotificationProvider`, явно NON-PRODUCTION, `not_wired` seam) → STG-09 **REQUIRES PROVIDER** (C11 gate); delivery-флаг без провайдера → `delivery_without_provider` warning + `delivery_gate_blocked` (GAP1a composition).
- **GAP-4 — ЗАКРЫТ ПОЗЖЕ (GAP4a `c5e1eb5` + GAP4b `f7693b0` + GAP4c — ЧАСТЬ 5):** `GET /health/automation` + `GET /metrics` (Prometheus) зарегистрированы. Запись на момент части 4: нет Prometheus-экспорта и `/api/v1/automation/health` → наблюдение стадий через логи/DB/in-memory metrics (C14 checklist как временный dashboard); counters сбрасываются при рестарте worker'а.
- **GAP-5 / GAP-6** (assignment wiring — 0 `assign_*` production callers; vestigial флаги 9/15) — без изменений (C0.3 #5/#6).

---

## Приложения (часть 4)

### G. Scope guard (часть 4)

Включение флагов, provider adapter, API/auth, изменения ADR, часть 6 (post-rollout: удаление legacy-путей, `5055acf6`-констант, removal-условия G6/G7, membership swap wiring) — НЕ входят в эту часть. GAP2b adapter bug fix (`_SessionBound*` resolvers) — исключение: входит в этот коммит как необходимая часть закрытия GAP-2.

---

# ЧАСТЬ 5 — GAP-4 closure: automation health endpoint + Prometheus export (GAP4a `c5e1eb5` + GAP4b `f7693b0` + GAP4c — этот коммит)

> **HEAD:** GAP4c (этот коммит; после `c5e1eb5` GAP4a и `f7693b0` GAP4b) · **Ветка:** `feature/b5-business-automation` · **DB head:** `057` (без изменений)
> **Scope (часть 5):** закрытие GAP-4 (C0.3 #4, C14) — контракт публичного automation health `GET /health/automation` (GAP4a), каталог Prometheus-метрик `GET /metrics` (GAP4b), scope-семантика local vs cluster, security constraints, stage GO evidence (STG-00..08 + STG-09/GAP-3), операционные процедуры R-14/R-15 и алерт-маппинг A-1..A-8 (GAP4c, этот коммит). **GAP-3 остаётся OPEN** (запись — G5.8).
> **Часть 5 — docs-only:** включение флагов, provider adapter, API/auth, изменения ADR, Alertmanager/Grafana provisioning НЕ выполняются (scope guard, приложение H). Исключения — код-части GAP4a (health.py + route + wiring) и GAP4b (metrics_export.py + route + wiring) в составе соответствующих коммитов.
>
> Источники фактов: `backend/services/automation/health.py` (GAP4a: `AutomationHealthStatus` taxonomy, section views, `AutomationHealthAggregator`, `_SCOPE`, sanitized error codes, статусные правила секций), `backend/api/routes/health.py` (routes `GET /health/automation` + `GET /metrics`, HTTP-семантика, backstop `AUTOMATION_HEALTH_NOT_WIRED` / empty exposition), `backend/infrastructure/automation/metrics_export.py` (GAP4b: `ALLOWED_LABELS` пуст, `FORBIDDEN_METRIC_TOKENS`, sanitize `audit.<event>` → `audit_<event>`, collector/merging, `PROMETHEUS_CONTENT_TYPE`), `backend/services/automation/observability.py` (S7c/ND5 metric-name constants + health builders, gauge-mirror), `backend/main.py:545–620` (wiring aggregator + exporter на `app.state` в lifespan, defensive), `test_gap4a_health_aggregation.py` (30 тестов), `test_prometheus_export.py` (22 теста).

## G5.1 Статус GAP-4: CLOSED (GAP4a + GAP4b + GAP4c)

| Коммит | Содержание |
|--------|-----------|
| **GAP4a** `c5e1eb5` | `backend/services/automation/health.py` — единый `AutomationHealthAggregator` (duck-typed поверх GAP-1 runtime + GAP2a `AutomationRuntimeReadiness`, НЕ второй runtime/стек); статусная таксономия `healthy/degraded/blocked/disabled` (internal `unknown` → `degraded`); section views (scheduler/execution/consumers/sla/notifications); `_SCOPE` local_process vs cluster_db; sanitized error codes; per-section try/except; `asyncio.Lock` для DB-секций. Route `GET /health/automation` (health-роутер) + wiring в lifespan (`app.state.automation_health`, defensive fallback). 30 тестов `test_gap4a_health_aggregation.py` (включая no-leak: builders poisoned org-ids/secrets/DB URLs → 0 утечек; AST %s-logging guard) |
| **GAP4b** `f7693b0` | `backend/infrastructure/automation/metrics_export.py` — канонический Prometheus-экспорт `GET /metrics` (text exposition 0.0.4, `PROMETHEUS_CONTENT_TYPE`); cardinality guard: `ALLOWED_LABELS` **пуст** (0 label-измерений), `FORBIDDEN_METRIC_TOKENS` (org/user/task/deal/execution/notification ids, correlation_id, email, address) → `CardinalityViolation` fail-loud; merging: counters SUM, gauges last-wins, durations concatenated; `_total`-коллизия fail-loud; sanitize `audit.<event>` → `audit_<event>`. Wiring в lifespan (`app.state.automation_metrics_exporter`; unwired → валидная пустая exposition). 22 теста `test_prometheus_export.py` (включая AST guard на 11 metric-recording модулях + inventory-константы) |
| **GAP4c** (этот коммит) | ЧАСТЬ 5: контракт health endpoint (G5.2), каталог метрик (G5.3), scope-семантика (G5.4), security constraints (G5.5), stage GO evidence STG-00..08 + STG-09/GAP-3 (G5.6), runbook R-14/R-15 + алерт-маппинг A-1..A-8 в C15/C15.1 (G5.7); in-place sweep устаревших «GAP-4 OPEN» claims по всему документу |

**Verdict:** GAP-4 **CLOSED** (после acceptance). Наблюдение стадий — публичный health-контракт + Prometheus; логи/SQL остаются доп. источниками (C14).

## G5.2 Health endpoint contract — `GET /health/automation`

- **Route:** `GET /health/automation` — зарегистрирован на health-роутере (`backend/api/routes/health.py`), тот же **публичный access policy**, что и остальные health-роуты (internal network model, GAP4a §9). **Отклонение от plan §17.3:** контракт называл `/api/v1/automation/health` (P9-префикс); реализация следует конвенции существующих health-роутов (без `/api/v1`) — зафиксировано здесь и в C13.
- **Payload (стабильная схема, `AutomationHealthReport.to_dict`):**

| Поле | Тип | Смысл |
|------|-----|-------|
| `status` | enum | top-level: `healthy` / `degraded` / `blocked` / `disabled` (internal `unknown` → `degraded`) |
| `generated_at` | ISO-8601 | время сборки отчёта |
| `worker_id` | string\|null | worker процесса (local) |
| `automation.enabled` | bool | любой из 12 enabling-флагов ON (`_ENABLING_FLAGS`) |
| `automation.configured` | dict[str,bool] | 16 bounded флагов (`_CONFIGURED_FLAGS`) |
| `scheduler` | object | `status, enabled, leader_election_enabled, runtime_started, leadership_state, is_leader, lock_healthy, registered_jobs, last_reconciliation_at, last_dispatch_at, last_recovery_at, errors` |
| `execution` | object | `status, enabled, claiming_enabled, recovery_enabled, due_count, oldest_due_age_seconds, stale_claim_count, dead_letter_backlog, errors` |
| `consumers` | object | `status, items[{consumer, routing, readiness, effective_b5_enabled, missing_dependencies}], blocked_count, queue_only_count, errors` |
| `sla` | object | `status, enabled, schedule_active, matrix_ok, missing_dependencies, full_b5_loop, occurrences_persisted_total, last_success_at, errors` |
| `notifications.requests` | object | `status, enabled, pending_count, oldest_request_age_seconds, errors` |
| `notifications.delivery` | object | `status, enabled, gate_blocked, provider_configured, matrix_ok, missing_dependencies, runtime_started, is_leader, due_count, stale_claim_count, oldest_pending_age_seconds, last_success_at, last_failure_at, last_dispatch_at, last_recovery_at, errors` |
| `readiness` | object | `overall, core_api: "independent", reason, warnings[{code,severity,classification,detail}]` |
| `scope` | object | `local_process: [...]`, `cluster_db: [...]` (G5.4) |
| `errors` | list[str] | bounded sanitized codes (уникальные) |

- **Status semantics (top-level И per-component, один enum):**
  - `healthy` — enabled + функционирует;
  - `degraded` — enabled, но backlog-давление / stale claims / DLQ / снапшот секции недоступен (`unknown` → `degraded`);
  - `blocked` — enabled, но HARD dependency отсутствует (runtime unusable);
  - `disabled` — intentionally off (safe default). **Никогда unhealthy:** disabled-компонент не деградирует top-level и не валит liveness.
- **Aggregation rule:** top-level = `disabled`, когда все 12 enabling-флагов OFF; иначе worst-статус среди non-disabled секций (`blocked > degraded > healthy`); disabled никогда не побеждает (`_max_status`).
- **HTTP semantics (GAP4a §5):** **200** для `healthy` / `degraded` / `disabled` (intentionally-disabled флаги никогда не дают 503); **503 ТОЛЬКО для `blocked`** (enabled runtime unusable). Backstop: агрегатор не wired → информационный 200 `{status: degraded, errors: [AUTOMATION_HEALTH_NOT_WIRED]}`.
- **Per-section status rules (конкретика из health.py):**
  - **scheduler:** flag OFF → disabled; ON без leader election → **blocked**; ON + not started / lock unhealthy → degraded; **follower → healthy** (multi-process, НЕ unhealthy); иначе healthy.
  - **execution:** claiming↔execution неразделимая пара с одной стороны → **blocked** (включая claiming без execution = silent write-only, GAP-2); stale claims / DLQ backlog → degraded; **due queue сама по себе → healthy** (нормальная работа).
  - **consumers:** все legacy → disabled; любой blocked → blocked; queue-only → degraded; иначе healthy (GAP2a fail-closed: ON + missing chain + queue-only OFF = blocked → consumer на legacy).
  - **sla:** flag OFF → disabled; ON + матрица НЕ ok → **blocked** (row INACTIVE — «scan enabled but never fires» невозможно, R5 не возвращается); иначе healthy.
  - **notifications.requests:** flag OFF → disabled; иначе healthy (backlog — degraded только при сбое снапшота).
  - **notifications.delivery:** gate blocked (флаги ON без провайдера) → **blocked** с `gate_blocked=true, provider_configured=false`; флаги OFF → disabled; provider не configured → blocked; stale claims → degraded; иначе healthy.
- **Failure isolation (GAP4a §6):** каждая секция — свой try/except; упавшая секция деградирует ТОЛЬКО себя (status `degraded` + bounded code). Коды: `SCHEDULER_HEALTH_UNAVAILABLE` · `EXECUTION_HEALTH_UNAVAILABLE` · `REQUESTS_HEALTH_UNAVAILABLE` · `DELIVERY_HEALTH_UNAVAILABLE` · `AUTOMATION_RUNTIME_NOT_WIRED` · `DELIVERY_GATE_BLOCKED` · `DELIVERY_STACK_NOT_WIRED`. **Текст исключений НЕ сериализуется** (может нести sensitive values; реальная ошибка — server-side лог `automation_health_*_unavailable`).
- **Cost:** endpoint никогда не запускает дорогие сканы per request; DB-секции — те же bounded COUNT/таймстамп-запросы внутренних health builder'ов, только при включённых флагах; полностью disabled деплоймент = **0 DB-работы**; DB-запросы сериализованы под одним `asyncio.Lock` (shared automation session).

## G5.3 Metrics catalog — `GET /metrics` (Prometheus, GAP4b)

- **Exposition:** классический Prometheus text format (`text/plain; version=0.0.4; charset=utf-8`); одна family на внутреннее имя; counters **SUM** по источникам, gauges — last-source-wins, duration-сэмплы конкатенируются; counter-семейства канонизируются в `_total`-суффикс (prometheus_client) — коллизия после экспозиции = fail-loud `CardinalityViolation`.
- **Cardinality guard (HARD, plan §11.2 / GAP4b §3):** `ALLOWED_LABELS` **пуст** — экспортёр НЕ эмитит ни одного label (0 `{` в data lines). Единственный оставшийся вектор — имя метрики: каждое имя валидируется против `FORBIDDEN_METRIC_TOKENS` (`organization_id`, `user_id`, `task_id`, `deal_id`, `execution_id`, `notification_id`, `correlation_id`, `email`, `address`) — нарушение = `CardinalityViolation` (fail loud, никогда silent export tenant id). AST-тесты доказывают: 11 metric-recording модулей не могут ввести такой name; inventory-константы `observability.py` guarded.
- **Sanitization:** единственное невалидное имя — dotted `audit.<event>` (StructlogAuditWriter) → `audit_<event>` (например `audit.sla_scan_completed` → `audit_sla_scan_completed`).
- **Каталог экспортируемых семейств (по доменам; c = counter, g = gauge, d = duration):**

| Домен | Семейства |
|-------|-----------|
| **Scheduler** (scheduler.py / dispatch.py) | `scheduler_leader` (g) · `db_connection_state` (g) · `registered_jobs` (g) · `last_success_timestamp` (g, unix-ts последнего успешного dispatch/recovery-цикла) · `leadership_acquired_total` (c) · `leadership_lost_total` (c) · `election_failures_total` (c) · `reconciliation_total` (c) · `reconciliation_failures_total` (c) · `dispatch_cycles_total` (c) · `dispatch_failures_total` (c) · `recovery_cycles_total` (c) · `recovery_failures_total` (c) · `schedule_occurrences_persisted_total` (c) |
| **Execution** (execution_service.py) | `claimed_total` (c) · `started_total` (c) · `succeeded_total` (c) · `retryable_failed_total` (c) · `permanently_failed_total` (c) · `claim_conflict_total` (c) · `execution_duration` (d) · `claim_latency` (d) |
| **Execution health mirrors** (AutomationHealthBuilder → gauges) | `execution_due_count` (g) · `stale_claim_count` (g) · `dead_letter_backlog` (g) · `backlog_age` (g) |
| **Recovery** (recovery_service.py) | `recovered_total` (c) · `dead_lettered_total` (c) |
| **SLA scan** (system_schedules.py / audit writer) | `sla_scan_occurrences_persisted_total` (c) · `audit_*` (c; `audit.sla_scan_completed`, `audit.sla_breach_escalated`, … — dotted → underscore) |
| **Consumers** (readiness.py, GAP2a) | `automation_consumer_routing_mode_<consumer>` (g; 0 legacy / 1 b5 / 2 blocked) · `automation_consumer_runtime_blocked_total_<consumer>` (c) · `automation_consumer_queue_only_total_<consumer>` (c) |
| **Notification requests** (gateway, S7c) | `notification_requests_created_total` (c) · `notification_requests_deduplicated_total` (c) · `notification_request_failures_total` (c) · `notification_requests_pending` (g) · `notification_request_age` (g) |
| **Notification delivery** (ND5 + delivery runtime) | `notification_claimed_total` (c) · `notification_attempted_total` (c) · `notification_sent_total` (c) · `notification_retry_total` (c) · `notification_permanent_failure_total` (c) · `notification_recovered_total` (c) · `notification_claim_conflict_total` (c) · `notification_delivery_due_count` (g) · `notification_backlog_age` (g) · `notification_provider_request_duration` (d) · `notification_delivery_leader` (g) · `notification_delivery_leadership_acquired_total` (c) · `notification_delivery_leadership_lost_total` (c) · `notification_delivery_dispatch_cycles_total` (c) · `notification_delivery_recovery_cycles_total` (c) · `notification_delivery_dispatch_failures_total` (c) · `notification_delivery_recovery_failures_total` (c) |

> Примечание: `automation_jobs_total{job_type=…}` (plan §17.2) НЕ экспортируется — записи в коде нет (только комментарий в модели); при появлении recording-сайта семейство появится автоматически (exporter — read-only view над in-memory registry). Планируемые labels (channel/provider/outcome) — только через расширение `ALLOWED_LABELS` + обновление AST-guard тестов (GAP4b §3).

## G5.4 Status semantics — local process vs cluster (scope)

| scope | Поля payload | Смысл |
|-------|--------------|-------|
| `local_process` | `worker_id` · `scheduler.runtime_started` · `scheduler.leadership_state` · `scheduler.is_leader` · `scheduler.lock_healthy` · `scheduler.last_*` · `delivery.runtime_started` · `delivery.is_leader` · `delivery.last_*` | состояние ЛОКАЛЬНОГО процесса (каждый API-процесс репортит своё); follower → healthy follower state |
| `cluster_db` | `execution.due_count` · `execution.stale_claim_count` · `execution.dead_letter_backlog` · `execution.oldest_due_age_seconds` · `requests.pending_count` · `requests.oldest_request_age_seconds` · `delivery.due_count` · `delivery.stale_claim_count` · `delivery.oldest_pending_age_seconds` | DB-глобальные gauge'и — одинаковы во всех репликах; **НЕ суммировать** при агрегации по репликам |

- **Multi-process:** каждый API-процесс репортит свой локальный scheduler/delivery runtime; follower'ы — healthy (не-leader состояние нормально, никогда не degraded — GAP4a §8). DB-derived значения могут повторяться per replica — документировано через `scope` (summed gauges не интерпретировать как кластерную сумму).
- **Metrics-эквивалент:** `scheduler_leader` / `notification_delivery_leader` — локальные gauge'и процесса; `execution_due_count` / `stale_claim_count` / `dead_letter_backlog` / `backlog_age` / `notification_delivery_due_count` / `notification_backlog_age` — кластерные (зеркалятся health builder'ами из тех же bounded COUNT-запросов).

## G5.5 Security constraints

- **Org-less by construction (I28):** payload — counts, booleans, ISO-таймстампы и bounded коды; **NO org/user ids, NO recipient addresses, NO task/notification ids, NO payloads, NO provider credentials, NO DB URLs** (health.py docstring + no-leak тест: builders poisoned org-ids/secrets/DB URLs → 0 утечек в response).
- **Metrics:** `ALLOWED_LABELS` пуст (0 label-измерений); forbidden tokens в именах → fail-loud; exception text никогда не попадает в exposition/health payload.
- **Access policy:** сохранена существующая публичная политика health-роутов (internal network model) — auth-редизайн НЕ входил в GAP-4 (C13: `get_current_user` stub не трогается).

## G5.6 Stage GO evidence — health/metrics per stage (STG-00..08 + STG-09/GAP-3)

> Evidence-гейт перед GO каждой стадии: health-поля (`GET /health/automation`) + метрики (`GET /metrics`). Пороги — кодовые контракты; без baseline — «calibrate during first controlled stage».

| Stage | Health evidence (`GET /health/automation`) | Metrics evidence (`GET /metrics`) |
|-------|--------------------------------------------|-----------------------------------|
| **STG-00** (baseline) | 200 `status=disabled`, `automation.enabled=false`; `errors` пуст; все секции `disabled` | scrape OK: валидная exposition, 0 label-измерений; семейства присутствуют (нули/пусто) |
| **STG-01** (scheduler stack) | `scheduler.status=healthy`, `is_leader=true`, `runtime_started=true`, `lock_healthy=true`, `leadership_state` нормальный, `registered_jobs>0`, `last_reconciliation_at` свежий (heartbeat) | `scheduler_leader=1`, `leadership_acquired_total=1`, `leadership_lost_total=0`, `reconciliation_failures_total=0`, `dispatch_failures_total=0`; `last_success_timestamp` обновляется |
| **STG-02** (S7 writer) | `notifications.requests.status=healthy`, `enabled=true`; `pending_count≈0` | `notification_requests_created_total/deduplicated/failures` ≈ 0; `notification_requests_pending≈0` |
| **STG-03** (execution & dispatch) | `execution.status=healthy`: `due_count=0`, `stale_claim_count=0`, `dead_letter_backlog=0`, `oldest_due_age_seconds=null` | `claimed_total=0` при 0 due-work, `claim_conflict_total=0`, `dispatch_failures_total=0`, `execution_duration`/`claim_latency` без аномалий |
| **STG-04** (recovery & DLQ) | `execution.stale_claim_count=0`, `dead_letter_backlog=0` в покое | `recovered_total=0`, `dead_lettered_total=0`, `recovery_failures_total=0`; DLQ-семейства нулевые |
| **STG-05/06/07** (consumers) | `consumers.status` соответствует цели: `blocked_count=0`; Шаг A → `queue_only_count>0` (routing `queue_only`), Шаг B → items `readiness=ready`/`routing=b5`, `effective_b5_enabled=true` | `automation_consumer_routing_mode_<c>=1` (b5) или =2 (blocked — ошибка, A-6); blocked/queue_only counters соответствуют шагу; task/job-счётчики растут на события |
| **STG-08** (SLA scan) | `sla.status=healthy`, `schedule_active=true`, `matrix_ok=true`, `full_b5_loop` (при 19 ON), `last_success_at` свежий | `sla_scan_occurrences_persisted_total` растёт per-цикл; audit `sla_scan_completed` растёт; `last_success_timestamp` обновляется (≤ cadence 900 s + dispatch 10 s, A-5) |
| **STG-09** (delivery, GAP-3 — дополнительно после C11 gate) | `notifications.delivery.provider_configured=true`, `gate_blocked=false`, `matrix_ok=true`, `status=healthy` | `notification_delivery_due_count`/`notification_backlog_age` **снижаются**; `notification_permanent_failure_total` плоский (только config-причины); `notification_provider_request_duration` в норме; `notification_claimed/sent` растут; `notification_delivery_leader=1` |

## G5.7 Runbook additions (C15/C15.1 — процедуры и алерт-маппинг)

- **R-14 (Automation health endpoint anomaly)** и **R-15 (Prometheus scrape anomaly)** добавлены в C15 — полные процедуры Detect → Contain → Roll back/Recover → Verify → Escalate (G5.2/G5.3 как справочник полей/семейств).
- **C15.1 Alert mapping A-1..A-8** (docs-only; **Alertmanager/Grafana НЕ provision'ятся** — только документация маппинга «сигнал → условие → действие»): A-1 stale claims > threshold → R-7 · A-2 no scheduler leader → R-5 · A-3 oldest due too old (> lease 120 s) → R-6 · A-4 DLQ growth (ID7 дубликат = hard stop) → R-8 · A-5 SLA scan not successful (last_success_at stale > 900+10 s) → R-11 · A-6 consumer blocked while flag ON → R-1 · A-7 delivery backlog growth → R-10/R-9 · A-8 provider permanent failure spike → R-9/C11-C12 gate. Пороги — кодовые контракты; остальное calibrate (C3/D).

## G5.8 GAP record (после acceptance этой части)

- **GAP-1 — CLOSED** (GAP1a `a0bf183` + GAP1b): runtime wiring в lifespan (C0.3 #1).
- **GAP-2 — CLOSED** (GAP2a `b9f5a20` + GAP2b): consumer readiness policy, fail-closed, queue-only (ЧАСТЬ 4).
- **GAP-4 — CLOSED (после acceptance):** GAP4a `c5e1eb5` (health endpoint) + GAP4b `f7693b0` (Prometheus) + GAP4c (этот коммит, docs/runbook).
- **GAP-3 — ОСТАЁТСЯ OPEN на момент части 5; закрыт по реализации в ЧАСТИ 6 (GAP-3A CLOSED):** production `SMTPNotificationProvider` (GAP3a `09d9541`) + composition/health/metrics (GAP3b `a5c4652`) + integration tests/sandbox tool (GAP3c `ff57201`); **GAP-3B (controlled validation) и GAP-3C (production enablement) — PENDING** → STG-09 **REQUIRES VALIDATION** (C11 gate + G6.7); delivery-флаг без production-провайдера → `delivery_without_provider` warning + health `notifications.delivery` `blocked`/`DELIVERY_GATE_BLOCKED` (A-8).
- **GAP-5 / GAP-6** (assignment wiring — 0 `assign_*` production callers; vestigial флаги 9/15) — без изменений (C0.3 #5/#6).

**Ни одна стадия этим коммитом не включена:** прод остаётся на defaults (все automation-флаги OFF); health/metrics активны как наблюдаемость (STG-00-эквивалентный baseline), но runtime-стадии по-прежнему требуют явного enablement по C2 + evidence-гейтам G5.6.

---

## Приложения (часть 5)

### H. Scope guard (часть 5)

Включение флагов, provider adapter, API/auth, изменения ADR, Alertmanager/Grafana/PagerDuty provisioning, часть 6 (post-rollout: удаление legacy-путей, `5055acf6`-констант, removal-условия G6/G7, membership swap wiring) — НЕ входят в эту часть. GAP4a/GAP4b код-части (health.py, metrics_export.py, routes, wiring) — исключение: входят в состав соответствующих коммитов как необходимое закрытие GAP-4.

---

# ЧАСТЬ 6 — GAP-3 closure: SMTP production provider + gate evaluation (GAP3a `09d9541` + GAP3b `a5c4652` + GAP3c `ff57201` — этот коммит: docs)

> **HEAD:** GAP3d (этот коммит; после `09d9541` GAP3a, `a5c4652` GAP3b, `ff57201` GAP3c) · **Ветка:** `feature/b5-business-automation` · **DB head:** `057` (без изменений — Message-ID детерминирован от notification id, миграция 058 НЕ требуется)
> **Scope (часть 6):** закрытие GAP-3 по реализации (C0.3 #3, C11/C12 gate) — provider configuration reference (`NOTIFICATION_PROVIDER`, `SMTP_*`), TLS policy + secret requirements, retry classification (2xx/4xx/5xx, auth permanent), Message-ID/idempotency + uncertainty window, sandbox validation procedure (`backend/scripts/validate_smtp_delivery.py`), STG-09 Go/No-Go criteria, GAP record. **GAP-3B (controlled validation) остаётся PENDING** — реальные SMTP endpoint + credentials в этом окружении недоступны.
> **Часть 6 — docs-only:** включение флагов, изменения кода/ADR, реальная отправка почты НЕ выполняются (scope guard, приложение I). Исключения — код-части GAP3a (adapter), GAP3b (composition/health/metrics) и GAP3c (integration tests + sandbox tool) в составе соответствующих коммитов.
>
> Источники фактов: `backend/infrastructure/automation/smtp_notification_provider.py` (GAP3a: `SMTPProviderConfig`/`validation_errors`/`log_safe`/`from_settings`/`is_production_ready`, `SMTPTLSMode`, `build_message_id`, `validate_smtp_recipient`, `classify_smtp_status`/`classify_smtp_exception`, `SMTPNotificationProvider.send`/`probe_connection`/`health_metadata`, `build_smtp_provider_from_settings`), `backend/config.py:97,111–132` (`NOTIFICATION_PROVIDER` bounded enum `stub|smtp` + 12 `SMTP_*` settings), `backend/infrastructure/automation/runtime_composition.py:374–430` (GAP3b: provider wiring, `delivery_gate_blocked` fail-safe, лог `notification_provider_wired`), `backend/scripts/validate_smtp_delivery.py` (GAP3c: sandbox CLI, exit codes 0/2/3/4), `backend/tests/unit/automation/test_smtp_notification_provider.py` (GAP3a) + `test_gap3b_smtp_composition.py` + `test_gap3c_smtp_delivery_integration.py` (GAP3b/GAP3c), `nd1-delivery-audit.md` (§1.5 idempotency, §5 provider contract, §8.3 classification, §12.2 receipts, §13 gate).

## G6.1 Статус GAP-3: GAP-3A CLOSED / GAP-3B PENDING / GAP-3C PENDING

| Коммит | Содержание |
|--------|-----------|
| **GAP3a** `09d9541` | `backend/infrastructure/automation/smtp_notification_provider.py` — production SMTP adapter: config model + centralized validation (`SMTPProviderConfigError` — construction-time only, никогда per-message failure), TLS policy (STARTTLS / implicit TLS, оба с CERT_REQUIRED + hostname check; plaintext только dev/test), secret handling (`password` `repr=False`, `log_safe()` без секретов), connection lifecycle (одно соединение на attempt, bounded timeouts, закрыто в `finally`), recipient/envelope hygiene (header-injection guard), SMTP error classification (`classify_smtp_status`/`classify_smtp_exception`), deterministic Message-ID (`notification-{id}@{domain}`), `is_production_ready` capability marker (отличает от stub БЕЗ class-name checks). Тесты: `test_smtp_notification_provider.py` |
| **GAP3b** `a5c4652` | Composition/health/metrics: `NOTIFICATION_PROVIDER` bounded enum (`stub`\|`smtp`; unknown → `stub` fail-safe — никогда production), `build_smtp_provider_from_settings` wire-ится в `runtime_composition.py` (SMTP wire-ится ТОЛЬКО при `NOTIFICATION_PROVIDER=smtp` + валидный `SMTP_*`; `StubNotificationProvider` НИКОГДА не wire-ится — `delivery_provider` остаётся `None`), `delivery_gate_blocked` fail-safe (любой delivery-флаг без production-провайдера → delivery forced OFF + warning `notification_delivery_configuration_error` + health `provider_configured=false`), `health_metadata()` (duck-typed, ND5 health builder: ТОЛЬКО provider_type/production_ready/tls_mode — без host/username/password/from_address). Тесты: `test_gap3b_smtp_composition.py` |
| **GAP3c** `ff57201` | Delivery integration tests (`test_gap3c_smtp_delivery_integration.py` — provider → runtime E2E на реальном стеке; gate-семантика при stub/smtp; default-конфигурация не ломает startup) + sandbox tool `backend/scripts/validate_smtp_delivery.py` (admin CLI: sanitized config report → connect/EHLO/STARTTLS/AUTH probe без отправки → опционально ONE test email; exit 0/2/3/4) |
| **GAP3d** (этот коммит) | ЧАСТЬ 6 (docs): provider configuration reference (G6.2), TLS/secret policy (G6.3), retry classification (G6.4), Message-ID/idempotency/uncertainty (G6.5), sandbox procedure (G6.6), STG-09 Go/No-Go (G6.7), GAP record (G6.8); runbook R-16/R-17/R-18 + алерт-маппинг A-9/A-10 (C15/C15.1); in-place sweep «GAP-3 OPEN / adapter missing» claims по всему документу; SMTP-секция в nd1-delivery-audit.md (§16) |

**Verdict:** GAP-3A (adapter implementation) **CLOSED**. GAP-3B (controlled validation — реальный SMTP endpoint + credentials: probe + controlled send) **PENDING** — требует окружение с реальными credentials. GAP-3C (production enablement — STG-09 флаги + `NOTIFICATION_PROVIDER=smtp`) **PENDING** — только после GAP-3B + C11/C12 gate + G6.7.

## G6.2 Provider configuration reference

Env-переменные (config.py:97,111–132; читаются `SMTPProviderConfig.from_settings`, duck-typed):

| Env | Default | Смысл |
|-----|---------|-------|
| `NOTIFICATION_PROVIDER` | `"stub"` | BOUNDED enum: `stub` \| `smtp`. `stub` = test/dev default, НИКОГДА production-capable (composition refuses: delivery-флаг ON + stub → `delivery_gate_blocked=True`). `smtp` = production email через `SMTPNotificationProvider`, wire-ится ТОЛЬКО при валидном `SMTP_*`; invalid/absent → gate blocked (fail-safe). Unknown value → `stub` (fail-safe, никогда production) |
| `SMTP_HOST` | `""` | пустой = провайдер НЕ сконфигурирован → email-канал unsupported, delivery gate blocked |
| `SMTP_PORT` | `587` | порт (STARTTLS); implicit TLS обычно 465 |
| `SMTP_USERNAME` | `""` | optional; обязан в паре с `SMTP_PASSWORD` (both or neither — validation) |
| `SMTP_PASSWORD` | `""` | **SECRET** — только env; никогда в logs/health/metrics/repr/SMTP-URL (G6.3) |
| `SMTP_FROM_ADDRESS` | `""` | обязателен при сконфигурированном SMTP (валидный email) |
| `SMTP_FROM_DISPLAY_NAME` | `""` | без CR/LF (header-injection guard) |
| `SMTP_TLS_MODE` | `"starttls"` | `starttls` \| `implicit_tls` \| `insecure_explicit_dev_only` |
| `SMTP_CONNECTION_TIMEOUT_SECONDS` | `10.0` | connect-таймаут (должен быть > 0) |
| `SMTP_SEND_TIMEOUT_SECONDS` | `30.0` | per-op send-таймаут (должен быть > 0) |
| `SMTP_EHLO_HOSTNAME` | `""` | EHLO hostname (пусто → server default) |
| `SMTP_MESSAGE_ID_DOMAIN` | `""` | домен Message-ID; default: SMTP host если валидный RFC-домен (не IP-литерал), иначе `localhost` |
| `SMTP_ALLOW_INSECURE_DEV_ONLY` | `False` | dev/test override для plaintext; **NEVER True in production**; plaintext никогда `is_production_ready` |

**Wiring (GAP3b, `runtime_composition.py`):** `build_smtp_provider_from_settings(settings)` — SMTP не сконфигурирован (пустой `SMTP_HOST`) → `None` (gate blocked, channel unsupported); сконфигурирован но INVALID → `SMTPProviderConfigError` (startup/readiness error, НЕ per-message failure, НЕ crash неотносящейся API-операции); валидный → production `SMTPNotificationProvider` (`delivery_provider` в runtime, лог `notification_provider_wired provider=smtp production_ready=…`). Любой `NOTIFICATION_DELIVERY_*` флаг без production-провайдера → `delivery_gate_blocked=True` + health `notifications.delivery` `blocked`/`provider_configured=false` (GAP1a §4 / GAP3b §1).

## G6.3 TLS policy + secret requirements

- **TLS:** STARTTLS (`smtplib.SMTP`, upgrade после EHLO) или implicit TLS (`smtplib.SMTP_SSL`, порт 465) — ОБА с верификацией сертификата (`ssl.create_default_context()` → `CERT_REQUIRED` + hostname check, GAP3a §4). Глобальная верификация НИКОГДА не отключается. Plaintext (`insecure_explicit_dev_only`) — ТОЛЬКО dev/test с явным `SMTP_ALLOW_INSECURE_DEV_ONLY=True`; конфигурация без override **REJECTED at construction**; plaintext никогда `is_production_ready` (даже с override).
- **Secret requirements:** `SMTP_PASSWORD` — SECRET: `repr=False` (dataclass), исключён из `log_safe()` и `health_metadata()`; SMTP URL с credentials НИКОГДА не строится/логируется. `log_safe()` (логи/health/CLI-репорт): host, port, tls_mode, from_address, `auth_configured` (**bool** — только наличие auth, не значение), таймауты, message_id_domain, `production_ready` (bool). `health_metadata()` (health view): ТОЛЬКО `provider_type`/`production_ready`/`tls_mode` (I28 — никаких host/username/password/from_address/raw error text).
- **Санкции:** пароль никогда не попадает в логи (`%s`-positional logging — S6 regression guard), метрики, health payload, события (ND1 §9); тест-гарды (no-leak паттерн GAP4a) + AST-guard.

## G6.4 Retry classification (SMTP → DeliveryFailureClassification, ND1 §8.3)

`classify_smtp_status` / `classify_smtp_exception` (GAP3a §9) — полный маппинг:

| SMTP сигнал | Retryable | Classification | error_code |
|-------------|:---------:|----------------|------------|
| 2xx (250 accept) | — | accepted + **sent** (sync accept+send; `delivered` НЕ ставится — ND1 §12.2/A5) | — |
| 421 (service unavailable) | ✅ | transient_dependency | service_unavailable |
| 429 (rate limit) | ✅ | rate_limited | rate_limited |
| 450/451/452 (temporary mailbox) | ✅ | transient_dependency | temporary_mailbox |
| прочие 4xx | ✅ | transient_dependency | smtp_4xx |
| 550/551/553 (mailbox unavailable / no such user) | ❌ | **invalid_destination** | recipient_rejected |
| прочие 5xx | ❌ | permanent_dependency_rejection | smtp_5xx |
| unexpected status | ❌ | permanent_dependency_rejection | unexpected_smtp_status |
| timeout (socket/asyncio) | ✅ | timeout | timeout |
| connection refused | ✅ | transient_dependency | connection_refused |
| DNS (gaierror) | ✅ | transient_dependency | dns_resolution_failed |
| SSL error | ✅ | transient_dependency | tls_error |
| **SMTPAuthenticationError** | ❌ | **permanent_dependency_rejection** | **auth_failed** |
| SMTPRecipientsRefused / SenderRefused / DataError | по коду | по коду | recipient/sender/data refused |
| SMTPHeloError | ❌ | permanent_dependency_rejection | helo_rejected |
| SMTPResponseException | по коду | по коду | smtp_error_response |
| ServerDisconnected / ConnectError | ✅ | transient_dependency | server_unreachable |
| SMTPNotSupportedError (нет AUTH и т.п.) | ❌ | permanent_dependency_rejection | not_supported |
| OSError | ✅ | transient_dependency | network_error |
| unknown exception | ✅ | transient_dependency | unexpected |

**Ключевые правила (GAP3a §9):**
- **Config-класс ошибок — PERMANENT**: `auth_failed` (SMTPAuthenticationError), `helo_rejected`, `not_supported` — ретрай тех же credentials/команд не может их починить («never retry invalid credentials forever»).
- Recipient-level 550/551/553 — permanent `invalid_destination` (retry не починит: malformed/unavailable mailbox).
- Всё transient (4xx/timeout/TLS/network) — **retryable** в рамках delivery-политики (max 3, backoff 1/5/15 мин, jitter seed = notification_id — delivery-домен, ОТДЕЛЬНО от S6, ND1 §8.4).
- Unknown — retryable fallback (никогда poison на неожиданном; executor catch транслирует так же).
- 2xx — стоп на `sent`/accepted; `delivered` НЕ фейкается (нет DSN/receipt в v1, ND1 §12.2).

## G6.5 Message-ID / idempotency / uncertainty window

- **Provider idempotency key** (`ProviderMessage.provider_idempotency_key`, ND1 §1.5/§5): детерминированный от notification id — повторный вызов той же попытки → тот же ключ. У SMTP **provider-стороннего dedup НЕТ** (в отличие от API-провайдеров) — честная гарантия at-least-once.
- **RFC Message-ID** (`build_message_id`): `notification-{notification_id}@{domain}` — детерминированный (GAP3a §10). Домен: `SMTP_MESSAGE_ID_DOMAIN` → иначе SMTP host если валидный RFC-домен (не IP-литерал) → иначе `localhost`. В envelope: `<…>` (RFC 5322 §3.6.5, `msg["Message-ID"]`); bare id = стабильный `provider_message_id` (attempt-строка, safe). **Тот же retry → тот же Message-ID** (mailbox-level dedup-friendly); другая notification → другой. Дополнительно `X-Notification-Id` (без утечки адреса). **Следствие: миграция НЕ требуется** — Message-ID детерминирован от существующего notification id (DB head остаётся 057).
- **Uncertainty window (accepted-then-crash, ND3 §5):** провайдер принял (250) → worker crash → ack не закоммичен → recovery re-claim → retry той же попытки (тот же Message-ID/ключ) **может доставить дубликат**. SMTP не имеет provider-side idempotency keys → **exactly-once НЕ заявляется; at-least-once — честная гарантия** (ND1 §1.5, C4.2). Stop-семантика: стоп на `sent`/accepted; `delivered` только при sync-подтверждении (в SMTP v1 — никогда, §12.2/A5).
- **Практическое следствие:** до enablement (GAP-3C) команда обязана понимать unknown-outcome семантику (C12 gate item 4); rollback при ack-loss без provider dedup — «НЕ безопасен» (C4.2): sent-строки не откатываются, claim-first rollback (`NOTIFICATION_DELIVERY_CLAIMING_ENABLED=0`).

## G6.6 Sandbox validation procedure — `backend/scripts/validate_smtp_delivery.py`

**Что делает (GAP3c §2):** загружает канонические `SMTP_*` settings (`SMTPProviderConfig.from_settings(settings)`), печатает **sanitized** конфиг (`log_safe()` — никакого password/username value), валидирует конфиг, **probe** (`probe_connection()`: connect → EHLO → STARTTLS → AUTH — **НИКАКОЙ почты не отправляется**), и — ТОЛЬКО при `--to` — **ОДНО** тестовое письмо оператору через реальный `SMTPNotificationProvider` (без delivery runtime: никаких claim/ack/ledger-строк; без публичного HTTP-эндпоинта — CLI только для операторов).

**Запуск:**
```
cd /home/xiag/real-estate-os
PYTHONPATH=. backend/.venv/bin/python backend/scripts/validate_smtp_delivery.py                           # config report + probe (no mail)
PYTHONPATH=. backend/.venv/bin/python backend/scripts/validate_smtp_delivery.py --to operator@example.com   # + ONE test email
PYTHONPATH=. backend/.venv/bin/python backend/scripts/validate_smtp_delivery.py --to o@example.com --subject "Sandbox check" --body "..."
```

**Exit codes:** **0** = ok · **2** = SMTP не сконфигурирован (пустой `SMTP_HOST`) или конфиг INVALID · **3** = connection/auth probe failed · **4** = test email rejected.

**Процедура (GAP-3B):**
1. Выставить `SMTP_*` в `.env` (credentials — только env, G6.3).
2. Прогнать probe (без `--to`) → exit **0**, `auth_checked=true` (endpoint reachable, TLS работает, credentials приняты).
3. Прогнать `--to <оператор>` → exit **0**, `message_id=notification-<id>@<domain>` (controlled send успешен; at-least-once — финальная доставка асинхронна).
4. Проверить отсутствие секретов в выводе (log_safe: `auth_configured` bool, никогда password/username value).
5. Зафиксировать evidence (вывод CLI) — вход для G6.7.

## G6.7 STG-09 Go/No-Go criteria (arm после C11 + GAP-3B)

| # | Критерий | Проверка | Статус |
|---|----------|----------|:------:|
| 1 | **SMTP production-ready** | `is_production_ready=true` (config valid ∧ TLS secure; plaintext никогда) | ⛔ (ждёт GAP-3B) |
| 2 | **TLS verified** | probe: STARTTLS/implicit TLS с верификацией сертификата (CERT_REQUIRED + hostname) — exit 0 | ⛔ |
| 3 | **Credentials valid** | probe: AUTH принят (`auth_checked=true`) | ⛔ |
| 4 | **Controlled send successful** | `--to` sandbox email ACCEPTED, `message_id` возвращён (exit 0) | ⛔ |
| 5 | **Retry classification validated** | 2xx/4xx/5xx маппинг подтверждён (unit `test_smtp_notification_provider.py`; поведение на реальном endpoint); auth failure → permanent `auth_failed` | ✅ (unit) / ⛔ (real endpoint) |
| 6 | **No secret leakage** | password/username value отсутствуют в logs/health/metrics/CLI-выводе (log_safe/health_metadata, no-leak guards) | ✅ (код-гарды) / ⛔ (прод-проверка в GAP-3B) |
| 7 | **Health green** | `GET /health/automation` → `notifications.delivery.provider_configured=true`, `gate_blocked=false`, `status=healthy` | ⛔ (после enablement) |
| 8 | **Prometheus delivery metrics visible** | `GET /metrics`: `notification_delivery_due_count`, `notification_backlog_age`, `notification_claimed_total`, `notification_sent_total`, `notification_provider_request_duration` scrape-ятся | ⛔ (после enablement) |
| 9 | **Backlog understood** | pending/backlog baseline перед enablement (due-index partial; provenance-routing: legacy-строки worker не берёт — ND1 §11) | ⚠️ (SQL-снимок до enablement) |
| 10 | **Rollback flag tested** | 3 delivery-флага → 0 → рестарт → строки копятся PENDING (C4.1 STG-09; claim-first: `NOTIFICATION_DELIVERY_CLAIMING_ENABLED=0` первым) | ⚠️ (прод-прогон при enablement) |

**Вердикт: STG-09 = NO-GO** до прохождения GAP-3B (реальные SMTP endpoint + credentials: критерии 1–4; 5–10 частично unit-доказаны). GAP-3C (enablement) включается только после полного прохождения таблицы + C12 gate (8 items) + C11 (11 items) + G5.6 STG-09 evidence.

## G6.8 GAP record (после acceptance этой части)

- **GAP-1 — CLOSED** (GAP1a `a0bf183` + GAP1b): runtime wiring в lifespan (C0.3 #1).
- **GAP-2 — CLOSED** (GAP2a `b9f5a20` + GAP2b): consumer readiness policy, fail-closed, queue-only (ЧАСТЬ 4).
- **GAP-4 — CLOSED** (GAP4a `c5e1eb5` + GAP4b `f7693b0` + GAP4c): health endpoint + Prometheus (ЧАСТЬ 5).
- **GAP-3A (adapter implementation) — CLOSED** (GAP3a `09d9541` + GAP3b `a5c4652` + GAP3c `ff57201`; docs — GAP3d, этот коммит): production `SMTPNotificationProvider` + composition/health/metrics wiring + integration tests + sandbox tool. **Ни одна стадия этим коммитом не включена** — прод остаётся на defaults (все automation-флаги OFF, `NOTIFICATION_PROVIDER=stub`, `.env` без `SMTP_*`); health/metrics активны (STG-00-эквивалентный baseline).
- **GAP-3B (controlled validation) — PENDING:** реальные SMTP endpoint + credentials недоступны в этом окружении; процедура готова (G6.6). Требует: SMTP endpoint (STARTTLS или implicit TLS, верифицируемый сертификат) + credentials в env.
- **GAP-3C (production enablement) — PENDING:** STG-09 флаги (`NOTIFICATION_DELIVERY_ENABLED`/`_CLAIMING_ENABLED`/`_RECOVERY_ENABLED`) + `NOTIFICATION_PROVIDER=smtp`; только после GAP-3B + C11/C12 gate + G6.7.
- **GAP-5 / GAP-6** (assignment wiring — 0 `assign_*` production callers; vestigial флаги 9/15) — без изменений (C0.3 #5/#6).
- **Миграции:** DB head остаётся **057** — Message-ID детерминирован от notification id (никакого нового поля/058), миграция НЕ требуется.

---

## Приложения (часть 6)

### I. Scope guard (часть 6)

Включение флагов (STG-09 enablement = GAP-3C), реальная отправка почты (GAP-3B), изменения кода/ADR, Alertmanager/Grafana/PagerDuty provisioning, часть 7 (post-rollout: удаление legacy-путей, `5055acf6`-констант, removal-условия G6/G7, membership swap wiring) — НЕ входят в эту часть. GAP3a/GAP3b/GAP3c код-части (adapter, composition/health/metrics, integration tests + sandbox tool) — исключение: входят в состав соответствующих коммитов как необходимое закрытие GAP-3A.
