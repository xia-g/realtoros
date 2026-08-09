# B5 Production Rollout Plan — Part 1 (C0–C2) + Part 2 (C3–C7)

> **Status:** Class C — операционное enablement-планирование (НЕ архитектура, НЕ код)
> **Branch:** `feature/b5-business-automation` · **HEAD:** `27122c4` (part 1 commit) · **DB head:** `057`
> **Scope (part 1):** C0 readiness audit · C1 dependency DAG · C2 rollout stages (STG-00..10).
> **Scope (part 2, этот документ):** C3 safety gates · C4 rollback design · C5 legacy coexistence · C6 scheduler rollout · C7 execution rollout.
> **Часть 3 (C8–C18: DLQ-операции, runbooks, alerting, provider enablement, API rollout, membership swap) — вне scope.**
> **Дата:** 2026-08-09 (part 1) / 2026-08-09 (part 2)
>
> Опорные документы: `implementation-plan.md` §15 (flag matrix), §16 (test strategy), §17 (operational readiness);
> `implementation-tracker.md` §G8 (readiness A/B/C); `p6-sla-audit.md` §11 (P6c legacy retirement);
> `p6b-sla-scan-schedule.md` (dependency matrix); `nd1-delivery-audit.md` (delivery decisions);
> ADR-043 (accepted, Gate G8), ADR-054 (accepted).

---

## C0 — Production readiness audit

### C0.1 Инвентарь feature flags — **фактическое число: 21** (20 bool + 1 string)

**Проверено по `backend/config.py:79–104` на HEAD `cccb246`.** Из 20 булевых флагов **19 default OFF, 1 default ON** (`AUTOMATION_SCHEDULER_RECONCILIATION_ENABLED=True`), плюс 1 enum-строка (`AUTOMATION_ASSIGNMENT_STRATEGY="deal_scoped"`).
**Расхождение с tracker §G8:** там указано «17 runtime-флагов default OFF» — число устарело; фактически 21 setting (этот документ — источник истины).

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
| 16 | `AUTOMATION_EXECUTION_ENABLED` | `False` | `automation.execution` — S6 `execute_claimed_work` (handler run + row mutation) | `system_schedules.py` matrix, `composition.py` → `ExecutionFeatureFlags` (через consumer adapters; **в main.py передаётся False**) | — | `job_*` counters, `execution_due_count` | OFF → `DISABLED` result, no handler call | G4; execution loop operational | ✅ (без dispatch цикла инертен) |
| 17 | `AUTOMATION_CLAIMING_ENABLED` | `False` | `automation.claiming` — S6 `claim_due` (SKIP LOCKED) | те же | — | `claimed_total`, `claim_latency` | OFF → explicit empty batch | G4 | ✅ (без dispatch цикла инертен) |
| 18 | `AUTOMATION_RECOVERY_ENABLED` | `False` | `automation.recovery` — S8 expired-claim recovery + DLQ writer | `system_schedules.py` matrix, `recovery_service.py`, `composition.py` | — | `recovered_total`, `dead_lettered_total`, `stale_claim_count`, `dead_letter_backlog` | OFF → recovery никогда не мутирует строки; DLQ writer при этом живёт под execution (poison ack не глотается) | G7 | ✅ (без recovery цикла инертен) |
| 19 | `AUTOMATION_CONSUMER_SLA_BREACH_ENABLED` | `False` | `automation.consumer.sla-breach` — S8a: `sla.breached` → B5 runtime (idempotent ESCALATION task + durable attempt) | `main.py:167` (consumer `b5_enabled=`), consumer class docstring | execution stack (16,17,18) — для исполнения attempt; notification-requests (10) — для escalation-нотификации; **wiring caveat**: в main.py адаптер строится без execution-флагов → ON = write-only (task+attempt создаются, execution OFF) | task/attempt/audit логи, `automation_jobs_total` | OFF → legacy notification path (M3 coexistence), без schema rollback | G6 (consumers migrated) | ✅ (сам по себе безопасен: durable writes, ничего не исполняется) |
| 20 | `AUTOMATION_CONSUMER_COMPLIANCE_CHECK_ENABLED` | `False` | `automation.consumer.compliance-check` — S8b: `compliance.check_failed` → B5 runtime (COMPLIANCE_REVIEW task, CREATE_TASK only, **без notification**) | `main.py:181`, consumer docstring | execution stack (16,17,18) | те же | OFF → legacy path | G6 | ✅ |
| 21 | `AUTOMATION_CONSUMER_CHECKPOINT_REMINDER_ENABLED` | `False` | `automation.consumer.checkpoint-reminder` — S8c: `checkpoint.completed` → B5 runtime (STAGE_ENTRY reminder → S3 → S7 notification request; recipient per-deal N3) | `main.py:196`, consumer docstring | execution stack (16,17,18) + **notification-requests (10)** — send_reminder пишет NotificationRequest через gateway | те же + reminder метрики | OFF → legacy path | G6 | ✅ (write-only безопасен; но send потребует (10)) |

**План §15 vs конфиг — расхождения (зафиксированы):**
- Plan §15 `automation.api` — **флага `AUTOMATION_API_ENABLED` в config.py НЕТ**; API `/api/v1/automation/*` (P9) не реализован — backlog. Эта часть rollout'а API не включает.
- Plan §15 `automation.notify` в конфиге раздвоен: (9) `AUTOMATION_NOTIFICATION_DISPATCH_ENABLED` — vestigial, 0 readers; (10) `AUTOMATION_NOTIFICATION_REQUESTS_ENABLED` — реальный gate S7 N1 writer'а.
- Plan §15 `automation.consumers.<name>` — развёрнут в 3 per-consumer флага (19–21), каждый с независимым legacy-путем (M3 single-active-path).
- План §15 НЕ содержит scheduler-leader/dispatch/recovery, reconcile, legacy-sla-checker, delivery/claiming/recovery — добавлены в ходе реализации (S5a–S5c, P6c, ND1).

### C0.2 Инвентарь окружения

| Компонент | Состояние на HEAD `cccb246` (факт, проверено) | Примечания |
|-----------|-----------------------------------------------|-----------|
| **Migrations** | head **057** (единственный): 049–052 automation schema, 054 org members, 055 execution lifecycle, 056 notification request fields, 057 notification delivery | цепочка 056→057 подтверждена; 047 merge, 048 document intake |
| **Scheduler bootstrap** | В проде стартует **только legacy APScheduler** (`core/scheduler.py` → `main.py:357`); **B5 `AutomationSchedulerRuntime` НЕ wire-ится** (0 production callers `AutomationSchedulerRuntime(` / `.acquire()` вне тестов) | S5 runtime конструктивен и протестирован (unit), но в `lifespan` не запускается → флаги 2–6 инертны в проде до wiring |
| **Leader election** | `LeaderElection` + `PostgresAdvisoryLock` (`postgres_lock.py`) реализованы; **0 production wiring** | в составе конструктивного runtime |
| **Execution worker** | `AutomationExecutionService` + `ExecutionDispatchLoop`/`ExpiredClaimRecoveryLoop` реализованы; **0 production wiring** (только через consumer adapter composition при `b5_enabled`, с флагами False) | попытка создаётся durable (`create_attempt` не flag-gated), но claim/execute gated |
| **Recovery / DLQ writer** | `AutomationRecoveryService` — sole writer `automation_dead_letters`; встроен в composition; активируется флагом (18) | recovery цикл (S5c/S8) в проде не запущен |
| **SLA scan** | `build_sla_overdue_scan_handler` + `build_sla_scan_schedule_stack` + `bootstrap_sla_scan_schedule` реализованы (P6b); **0 production callers**; canonical row `sla_overdue_scan` миграциями НЕ сидится — создаётся только bootstrap'ом (tracker: INACTIVE) | до bootstrap + matrix row не существует/неактивна |
| **Consumer paths** | 3 B5 consumer'а wired в `main.py` (флаг-gated single-active-path M3): `sla_breach`, `compliance_check`, `checkpoint_reminder`; legacy пути нетронуты при OFF | **wiring caveat**: `b5_runtime_builder=lambda session: build_*_adapter(session, system_user_id=…)` — execution/claiming/recovery/notification-requests флаги НЕ передаются (default False) → consumer ON = durable write-only |
| **Notification request writer** | Production `SQLAlchemyNotificationGateway` (S7 N1, flush-only, same-tx) в composition; `enabled=notification_requests_enabled` — в main.py не передаётся → **False** → gateway raises `NotificationRequestsDisabled` (EXPLICIT disabled mode, не silent drop) | включение (10) необходимо до исполнения reminder/escalation work |
| **Delivery runtime** | `build_notification_delivery_runtime` (ND4) реализован; **0 production callers**; provider registry/contact reader optional → `not_wired` seam (health `provider_configured=false`, runtime `unsupported_channel`) | доставка в проде не запущена; строки копятся PENDING |
| **Provider adapter** | **ТОЛЬКО `StubNotificationProvider`** (non-production, deterministic fake, `provider_type="stub"`); production adapter **OPEN** (класс B enablement, G8-переклассификация) | «доставка проверена» (G6/G7 removal) недостижимо без production-провайдера |
| **systemd / deploy** | `deploy/realtoros-api.service`: uvicorn `--workers 1`, port 8090, `EnvironmentFile=.env`, `PYTHONPATH` (root + accounting_binding), `Restart=always`; `deploy/restart.sh`: build frontend → restart OCR/API/frontend → nginx reload → health checks (`:8090/health`, `:3000`, OCR `:8001`); nginx присутствует | **1 worker** — leader election между процессами не актуальна, но механика multi-worker уже тестирована (G4) |
| **Health checks** | `/health`, `/health/live`, `/health/ready`, `/health/metrics` (outbox backlog), `/version`. **НЕТ `/api/v1/automation/health`** (plan §17.3 контракт определён, endpoint P9 не зарегистрирован) | операционный heartbeat-мониторинг B5 недоступен публично |
| **Metrics** | `AutomationMetrics` — **in-memory aggregator** (stdlib, mirror accounting collector); НЕ Prometheus-экспорт, НЕ публичный endpoint; counters/gauges из plan §17.2 (включая ND5 delivery metrics: `notification_claimed_total`, `notification_sent_total`, `notification_delivery_due_count`, `notification_backlog_age`, …) | внешний сбор (Prometheus) отсутствует — наблюдение через логи/DB-запросы |
| **Logs** | structlog; event-инвентарь plan §17.1 (`task_created`, `job_*`, `claim_*`, `tick_*`, `dead_letter_*`, …); `StructlogAuditWriter` в composition | |
| **DLQ / recovery tooling** | `automation_dead_letters` + `AutomationRecoveryService` (resolve RETRY/IGNORE механика реализована на уровне сервиса); **API resolve RETRY НЕ зарегистрирован** (флаг 15 reserved); `admin_events.py` — Stream D event DLQ (другой домен, не automation) | операторский DLQ-разбор — SQL/логи до P9 |
| **Env (deploy)** | `.env` НЕ содержит ни одного `AUTOMATION_*` override → прод бежит на defaults: 19 OFF, reconcile ON (инертен), `deal_scoped` | |

### C0.3 Ключевые находки (gaps)

1. **GAP-1 — S5/S6/ND4 runtime не wire-ится в production.** `AutomationSchedulerRuntime`, `build_sla_scan_schedule_stack` (bootstrap), `build_notification_delivery_runtime` имеют 0 production callers. Флаги 2–6, 11–13, 7 без соответствующего startup-wiring **инертны**. Каждый соответствующий stage в C2 декларирует wiring как обязательный prerequisite (код-задача вне этой docs-only части).
2. **GAP-2 — consumer adapter'ы не пробрасывают execution-флаги.** `main.py` строит B5-адаптеры без execution/claiming/recovery/notification-requests → при включении consumer-флага (19–21) работает write-only режим (task+attempt создаются durable, не исполняются). Это безопасно, но «полный B5 loop» требует явной передачи флагов в builder при enablement execution-слоя.
3. **GAP-3 — production provider adapter отсутствует** (только stub) → ND delivery stage (STG-09) заблокирован до класс-B enablement.
4. **GAP-4 — нет публичного automation health + нет Prometheus-экспорта** → наблюдение стадий через логи, DB-запросы и существующие health-эндпоинты; `/api/v1/automation/health` — prerequisite для операционных стадий (P9).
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

**Сквозные prerequisites (все стадии):** head миграций = 057 (`alembic upgrade head` ДО рестарта, S6); `.env` без конфликтов; рестарт через `sudo systemctl restart realtoros-api` (или `deploy/restart.sh`); сбор наблюдения — логи (`journalctl -u realtoros-api`), SQL-запросы к automation-таблицам, существующие health-эндпоинты (GAP-4: `/api/v1/automation/health` и Prometheus отсутствуют).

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
| **Prerequisites** | STG-03 (исполнение attempts), STG-02 (E9: escalation → NotificationRequest), STG-04 (recovery/DLQ как страховка); **GAP-2 note**: до передачи execution-флагов в builder работает write-only (attempts копятся) — принять решение: (а) наблюдать write-only, затем (б) пробросить флаги и наблюдать исполнение |
| **Enable action** | выставить флаг → рестарт → спровоцировать (или дождаться) `sla.breached` событие |
| **Observation window** | 72 ч (реальные события + искусственный тест-событие при согласовании) |
| **Metrics to watch** | `automation_jobs_total{job_type=escalation}`, task/attempt логи, `task_created`/`job_succeeded`; `notification_requests_created_total` (после проброса флагов); дубль-проверка: 1 событие → 1 attempt (UNIQUE(job_key, attempt)) |
| **Expected behavior** | `sla.breached` → ESCALATION task + attempt; при write-only: attempt PENDING; при полном стеке: claim → execute → EscalationService.trigger → NotificationRequest (PENDING, без доставки) + outbox `escalation.triggered` |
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
| **Prerequisites** | STG-03 (+ STG-02 не критичен — notification не пишется, но включён ранее); GAP-2 note как в STG-05 |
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
| **Prerequisites** | STG-02 (E13: send_reminder пишет NotificationRequest — **hard**), STG-03, STG-04 |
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
| **Prerequisites** | STG-02 (writer), STG-01 (scheduler stack — ND4 hard-dep matrix), **GAP-1 wiring** `build_notification_delivery_runtime` в production; **GAP-3 production provider adapter — ОТСУТСТВУЕТ (только stub, `not_wired` seam)** → **STAGE BLOCKED до класс-B enablement**; provider registry + contact reader + membership reader + template registry должны быть wired |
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

Общий механизм: каждый gate — это **условие hard stop** стадии (при срабатывании: зафиксировать evidence, НЕ продолжать rollout, выполнить rollback по C4, разобрать DLQ/логи, вернуться в rollout только после root-cause). Наблюдение — логи (`journalctl -u realtoros-api`), SQL к automation-таблицам, in-memory `AutomationMetrics` counters/gauges (GAP-4: Prometheus и `/api/v1/automation/health` отсутствуют — все наблюдения через логи/DB; counters сбрасываются при рестарте worker'а).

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

> **Контекст:** `AutomationSchedulerRuntime` конструктивен и протестирован (unit), но **0 production callers** (GAP-1) — каждая стадия ниже требует startup-wiring в `lifespan` (`acquire()` после старта election; `release()` при shutdown) как код-задачу, вне этой docs-only части. Прод: **1 worker** (systemd, uvicorn `--workers 1`) — leader election между процессами не актуальна, механика multi-worker проверена тестами (G4).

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

**R5 distinction (обязательное):** реализация **CLOSED**, production enablement **PENDING** (p6-sla-audit.md §12). S-6 (SLA scan) **НЕ включается «просто потому что impl CLOSED»**: требуются (а) startup-wiring bootstrap`а ДО acquire (GAP-1), (б) полная 7-hard-dep матрица ON, (в) `AUTOMATION_SLA_SCAN_ENABLED=1`. Без матрицы bootstrap вернёт `blocked=True + missing_dependencies` и row останется INACTIVE — никакого «scan enabled but never fires» (это и есть R5 root cause — он не возвращается).

---

## C7 — Execution rollout

> **Принцип:** сначала **non-destructive/low-risk** (пустая система, write-only наблюдение), затем полный стек на реальном due-work с нарастающим риском сайд-эффектов. Никаких synthetic load numbers: ожидаемая пропускная способность на стадиях с реальной работой = **production event rate** (измеряется из legacy-логов/событий; везде, где нет исторического baseline — «calibrate»). Батчи и интервалы — кодовые константы (batch 50, lease 120 с, интервалы 10/30 с) — это НЕ прогноз нагрузки, а границы цикла.

| Stage | Expected throughput | Claim latency | Recovery behavior | Retry behavior | DLQ behavior |
|-------|--------------------|---------------|-------------------|----------------|--------------|
| **STG-03 (пустая система, execution ON, consumers OFF)** | **0** claims / 0 executions — ожидание по состоянию системы (due-work нет; это валидация здоровья цикла, не нагрузки) | n/a (нет claims); измерить длительность цикла (10 с cadence) и DB-нагрузку на цикл — **calibrate** | 0 recoveries (stale=0); цикл идёт каждые 30 с | 0 retries | пуст (контракт) |
| **STG-05a (sla_breach, write-only — GAP-2 до проброса execution-флагов)** | attempts создаются durable, НЕ исполняются; темп = event rate `sla.breached` из legacy-логов — **calibrate** (первый реальный baseline event-rate) | n/a (claims 0 — execution OFF) | n/a | n/a | пуст (ничего не исполняется) |
| **STG-05b (sla_breach, полный стек)** | per-cycle bound: ≤ batch 50 claims/цикл (10 с); фактический темп = event rate (из STG-05a baseline) — **calibrate** | lease-горизонт 120 с; claim→execute в одном цикле при здоровом handler'е; `claim_latency` baseline — **calibrate** | expired claim (crash/долгий handler) → attempt+1 с R1 backoff (1/5/15) или ABANDONED+DLQ после max 3; recovery никогда не запускает handler inline | retryable classification (allowlist R1) → attempt+1 `next_attempt_at=+60/300/900 с`; classification вне allowlist (R2) → permanent → DLQ | poison-ack/permanent → `automation_dead_letters` PENDING_REVIEW (в той же tx, ID7 UNIQUE(job_key)); healthy escalation: ожидание ≈ 0 — **calibrate** реальный уровень |
| **STG-06 (compliance_check)** | CREATE_TASK only — deferred S6 work НЕТ → нагрузка на execution ≈ 0 (только task creation в consumer-пути); темп = event rate `compliance.check_failed` — **calibrate** | n/a (нет S6 attempts) | n/a | n/a | пуст (нет исполняемой работы) |
| **STG-07 (checkpoint_reminder)** | STAGE_ENTRY reminder + send-работа появляется через **24 ч** (v1 send_at anchor); темп = event rate `checkpoint.completed`, send-волна = reminder send_at maturity — **calibrate** | claims появляются по мере maturity send_at; lease 120 с | как STG-05b; suppression (obsolete reminder → CANCELLED) сокращает send-работу | как STG-05b (default policy 1/5/15, max 3); `InvalidLifecycleTransition` (send на CANCELLED) → `obsolete()` terminal — НЕ retry | как STG-05b; ожидание ≈ 0 при здоровом recipient/org |

**Порядок включения исполняемой работы (low-risk → higher-risk):** (1) STG-03 — пустой цикл (non-destructive validation); (2) write-only наблюдение каждого consumer'а (STG-05a — side-effect-free: attempts копятся PENDING); (3) полный execution на compliance (STG-06 — наименьший side-effect: CREATE_TASK, без notification) → sla_breach (STG-05b — escalation → NotificationRequest) → checkpoint (STG-07 — reminder → NotificationRequest через 24 ч). Такой порядок даёт: сначала 0 сайд-эффектов, затем task-only, затем notification-writing work — каждая ступень добавляет ровно один класс внешних эффектов. (Порядок стадий в C2 сохранён: 05 → 06 → 07; это уточнение риск-профиля внутри execution-слоя, не перестановка.)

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
