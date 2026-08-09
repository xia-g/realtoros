# B5 Production Rollout Plan — Part 1 (C0–C2)

> **Status:** Class C — операционное enablement-планирование (НЕ архитектура, НЕ код)
> **Branch:** `feature/b5-business-automation` · **HEAD:** `cccb246` · **DB head:** `057`
> **Scope:** C0 readiness audit · C1 dependency DAG · C2 rollout stages. Части 2–3 (C3–C18) — вне scope.
> **Дата:** 2026-08-09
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
