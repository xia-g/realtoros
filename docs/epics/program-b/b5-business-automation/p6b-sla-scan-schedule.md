# P6b — SLA scan system schedule + S5/S6 runtime wiring

> Slice: **P6b** (2/4) — canonical `automation_schedules` row, registry callback, dependency-matrix gated bootstrap, production handler injection into the S6 runtime.
> Branch: `feature/b5-business-automation` · P6a (HEAD `738cce8` → 874 tests) → this slice.
> Scope guards: P6a (adapter + handler + idempotency) and P6c (legacy `sla-overdue-checker` retirement) and P6d (restart/misfire tests + docs + Gate G5) are NOT here. **No dual scan** — this schedule is the SINGLE trigger for the backup breach scan; the legacy `sla-overdue-checker` SystemJob mechanism is untouched here and retires in P6c. No migration (reuses `automation_schedules` 049 / `automation_job_executions` 055). `AUTOMATION_SLA_SCAN_ENABLED=False` (config.py) — the canonical row bootstraps INACTIVE until the operator turns the flag on (dependency-matrix gated, below).

---

## 1. Canonical schedule

| Field | Value | Notes |
|---|---|---|
| `schedule_key` | `sla_overdue_scan` | `SLA_SCAN_SCHEDULE_KEY` — UNIQUE, referenced by bootstrap, dispatcher, S5b reconciler job id |
| `schedule_type` | `INTERVAL` | DB CHECK: CRON/INTERVAL/ONCE |
| Cadence | **900 s (15 min)** | `SLA_SCAN_INTERVAL_SECONDS` — the legacy `sla-overdue-checker` cron intent (main.py B5 Phase 1), NOT an invented aggressive cadence. Max detection delay ≈ cadence + dispatch interval |
| `handler` | `sla_overdue_scan` | Allowlisted `SCHEDULE_HANDLER_REGISTRY` name (`SLA_SCAN_SCHEDULE_HANDLER`) |
| Scope | system-wide (O6) | `automation_schedules` has NO `organization_id` column — system-wide by construction; work carries `organization_id=None` |
| `next_run_at` | written ONLY on row creation (`= now`) | First reconcile anchors the local job immediately → backlog catch-up scan (plan §9 recompute semantics); bootstrap never rewrites existing rows — after creation the anchor is owned by the S5 tick + fire-time dispatcher advance (M8, §7) |

## 2. Registry callback — `SlaOverdueScanDispatcher`

On a schedule fire the callback persists **ONE durable `sla_overdue_scan` execution** through the S6 execution service (`create_attempt`, idempotent on `UNIQUE(job_key, attempt)` — ID2). It NEVER claims/executes inline and NEVER scans (callbacks are short; business logic is out of scope, S5c). The bounded, leader-gated `ExecutionDispatchLoop` owns claiming; the `SLAOverdueScanHandler` (P6a) owns the scan.

- Occurrence key: `schedule:{schedule_key}:{scheduled_for}` (frozen plan §8 convention) — same inputs → same key in every process; duplicate callbacks collapse onto one durable execution; a restart re-firing the same anchor is a no-op.
- Registered via `wire_sla_scan_dispatch(dispatcher)` (MUST run before `ScheduleReconciler` construction — the reconciler snapshots the registry; until wired, schedules naming `sla_overdue_scan` are REJECTED — the safe default).

## 3. Dependency matrix (plan §15) — NO partial enablement

`SlaScanRuntimeFlags` + `evaluate_sla_scan_dependencies` → `SlaScanDependencyMatrix`. The scan is not standalone: it only produces durable work when the whole S5/S6 runtime is on. The bootstrap refuses to ACTIVATE the canonical row until the matrix is satisfied — no silent "scan enabled but nothing ever fires".

**7 hard deps** (all must be ON; `missing` reports the env-var names):

| # | Flag attr | Env var |
|---|---|---|
| 1 | `scheduler_enabled` | `AUTOMATION_SCHEDULER_ENABLED` |
| 2 | `leader_election_enabled` | `AUTOMATION_SCHEDULER_LEADER_ELECTION_ENABLED` |
| 3 | `reconciliation_enabled` | `AUTOMATION_SCHEDULER_RECONCILIATION_ENABLED` |
| 4 | `claiming_enabled` | `AUTOMATION_CLAIMING_ENABLED` (S6) |
| 5 | `execution_enabled` | `AUTOMATION_EXECUTION_ENABLED` (S6) |
| 6 | `recovery_enabled` | `AUTOMATION_RECOVERY_ENABLED` (S8) |
| 7 | `sla_scan_enabled` | `AUTOMATION_SLA_SCAN_ENABLED` (P6b) |

**`full_b5_loop`** — additional documented requirement: `AUTOMATION_CONSUMER_SLA_BREACH_ENABLED` (S8a `sla_breach` B5 consumer flag). With it ON, the full B5 loop is complete (scan → `sla.breached` → B5 ESCALATION task → B5 notification). With it OFF the scan still runs and the emitted `sla.breached` events are still delivered by the legacy consumer path — declared explicitly, never a silent breach drop.

## 4. Bootstrap — `bootstrap_sla_scan_schedule`

Idempotent reconciliation of the ONE canonical row (`get_by_key` → create | `set_active` | no-op):

- ACTIVE only when `sla_scan_enabled` AND matrix `ok`; otherwise the row is created/deactivated INACTIVE (S5b reconciler never schedules it).
- Flag ON + matrix unsatisfied → `blocked=True` + `missing_dependencies` — operator sees exactly what to enable.
- Lost `set_active` CAS race (concurrent bootstrap) → swallowed, converges next pass.
- Result: `SlaScanBootstrapResult` (created/activated/deactivated/unchanged/blocked/missing_dependencies/is_active).

## 5. Production wiring — `build_sla_scan_schedule_stack`

`backend/infrastructure/automation/sla_scan.py` — one call returns `SlaScanScheduleStack`:

| Piece | Wiring |
|---|---|
| `handler` | `SLAOverdueScanHandler` (session-bound reader/emitter/deal-gateway) → `build_automation_composition(..., sla_scan_handler=…)` → `handler_instances={WorkType.SLA_OVERDUE_SCAN: …}` so S6 dispatches scan work to it |
| `dispatcher` | `SlaOverdueScanDispatcher` → `wire_sla_scan_dispatch` (or the reconciler's `handler_registry`) |
| `bootstrap` | `bootstrap_sla_scan_schedule` bound to the schedule repository — run at startup, before the scheduler runtime acquires leadership |

Scan bounding: batch **500** (`SLA_SCAN_BATCH_SIZE`), **max 10 batches per execution** (`SLA_SCAN_MAX_BATCHES`, plan §7.3) — one run is bounded; the backlog stays for the next execution (per-SLA status CAS keeps re-scans idempotent).

## 6. Tests

`backend/tests/unit/automation/test_sla_scan_schedule.py` — **30 tests (15 P6b + 15 P6d, §7)**: bootstrap creates a single canonical row + idempotent re-pass (count=1); flag-off → INACTIVE row, no dual scan, reconciler never fires it; dependency-matrix gating (each hard dep missing → `blocked`, `missing` names, INACTIVE); dispatcher persists exactly one durable occurrence per fire + duplicate callback → one row (ID2); registry wiring; full S6 chain (claim → real `SLAOverdueScanHandler` → breach emitted with `sla:breach:` occurrence key); restart coalesces onto one occurrence; rolling leader handoff; crash → lease expiry → S8 recovery re-executes exactly once; stuck-claim hygiene. P6d adds: misfire coalesce (1/N missed ticks → one scan), M8 anchor advance, restart after hours/days detects canonical state, duplicate restart callback, bounded backlog batches, crash after occurrence-creation / mid-batch, permanent failure → DLQ, invalid rows isolated, legacy checker not an active periodic path, `test_r5_closure_full_chain_walk`, repeated scan no duplicate breach, rollback flag safe.

**Run (P6b):** `PYTHONPATH=. backend/.venv/bin/python -m pytest backend/tests/unit/automation/ backend/tests/unit/consumers/ --asyncio-mode=auto -q` → **889 passed, 0 failed**. `PYTHONPATH=.:backend backend/.venv/bin/python -c "import main"` → OK. **Run (P6d):** → **917 passed, 0 failed** (902 baseline + 15 new; §7).

## 7. Remaining (P6c–P6d)

| Slice | Scope | Status |
|---|---|---|
| **P6c** | Legacy `sla-overdue-checker` retirement (main.py) behind flag / removal after G5 | ✅ **DONE** — see `p6-sla-audit.md` §11 (dual-scan guard + `AUTOMATION_LEGACY_SLA_CHECKER_ENABLED` default False; no dual scanning at any flag combination; 902 automation+consumers tests green) |
| **P6d** | Restart/misfire tests + docs + Gate G5 evaluation (heartbeat < 120 s + backup scan e2e — R5 closed) | ✅ **DONE** — 15 новых тестов → 30 всего (§6); **M8 anchor advance** (ниже); 917 automation+consumers green; R5 verdict: implementation CLOSED / enablement PENDING (флаги default False, §3) |

**M8 anchor advance (P6d):** после durable-персиста occurrence fire-колбэк сам двигает persisted `next_run_at` — `advance_schedule_anchor` (`max(persisted, now) + interval`, CAS на `expected_next_run_at`, `ConcurrencyConflict` → swallow, dispatch.py): следующий fire = НОВЫЙ occurrence key (не collapse на это окно); missed ticks не replay'ятся (`max` — no backfill; scan читает canonical state). Idempotent под duplicate callbacks (ID2 + один CAS-победитель). Coalesce: restart после N пропущенных тиков → ОДИН catch-up occurrence (не N).
