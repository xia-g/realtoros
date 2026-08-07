# P6 — SLA overdue scan audit + R5 root cause (P6a)

> Slice: **P6a** (1/4) — SLA audit, I19 boundary, backup breach scan (adapter + handler), event-vs-direct-command decision, idempotency, org-less handling, migration decision.
> Branch: `feature/b5-business-automation` · HEAD `738cce8` (S8d closed, DB head 056, 841 automation+consumers tests) → this slice.
> Scope guards: P6b (system schedule + S5/S6 runtime integration) — DONE (this doc §10 updated), P6c (legacy `sla-overdue-checker` retirement) — DONE (this doc §11), P6d (restart/misfire tests + docs + Gate G5) NOT here. No migration 057. Legacy code NOT deleted — retired behind `AUTOMATION_LEGACY_SLA_CHECKER_ENABLED` (default False, §11). `AUTOMATION_SLA_SCAN_ENABLED=False` (config.py) — the scan is code-complete and scheduled via the canonical `automation_schedules` row (P6b) but INACTIVE by default until the operator turns the flag on (dependency-matrix gated).

---

## 1. SLA audit — canonical model and ownership

| Aspect | Finding |
|---|---|
| Canonical SLA row | `deal_slas` — `DealSLA` (`backend/models/deal_sla.py`): `deal_id`, `stage_key`, `sla_type`, `due_date` (**DATE**), `status` (`pending`/`active`/`warning`/`breached`/`completed`), `progress` |
| Owner | **SLAService** (`backend/services/sla_service.py`) — the ONLY writer: `get_active_sla`, `check_overdue` (reactive path), `emit_breach` (CAS transition + `sla.breached` outbox), `check_warning`, progress updates |
| Reactive path (primary) | `SLAService.check_overdue(deal)` on deal flows: `due_date < date.today()` → `mark_breached` + `_emit_sla_breached` → `sla.breached` outbox → S8 consumer |
| Read contract (I24) | Automation NEVER writes `deal_slas`; the scan reads through the `SLAOverdueCandidateReader` port only (read-only keyset SELECT, `infrastructure/automation/sla_scan.py`) |
| Deadline granularity | DATE (unchanged, I31); conversion to aware-UTC instants happens ONLY at the `SlaDeadline` boundary (T2) |
| Breach recompute | Recomputed from `due_date`, never from a stale `next_run_at` (T6) |

## 2. R5 root cause — CONFIRMED

**R5 (production risk): `sla-overdue-checker` is registered but never scheduled → periodic breach detection does not run; only the reactive path detects breaches.**

Evidence:
- `main.py:308` — `register_task("sla-overdue-checker", sla_overdue_checker)` (cron, every 15 min intent). The task is a callable registered with the scheduler registry.
- **`schedule_job()` exists in production code ONLY at `api/routes/system_jobs.py:29`** (the `POST /api/v1/system-jobs` API endpoint). No startup/bootstrap path calls `schedule_job("sla-overdue-checker", …)` — plan E4 grep audit.
- Consequence: no trigger → the checker never fires → a failed/skipped reactive path leaves an SLA silently "rotten" (deadline passed, no breach emitted, no escalation, no notification). Exposure window: since the B5 Phase 1 slice deployed (2026-07-31+), continuous.
- Temporary operational mitigation (documented in `b5-3-conditions.md` §8): an operator creates a SystemJob manually via `POST /api/v1/system-jobs` with `trigger=interval 15 min`, `task_type=sla-overdue-checker` — works today, but is manual.
- **P6a does NOT close R5** (no real trigger yet). The scan handler + wiring helper are ready; P6b schedules it via `automation_schedules` / S6 runtime and closes R5 at Gate G5 (heartbeat < 120 s + backup scan e2e).

## 3. I19 rule — ONE implementation of the boundary

Freeze T3/I19 + plan §10.1: canonical SLA deadline = `deal_slas.due_date` (DATE); breach anchor = **exclusive next-day UTC boundary**.

`backend/services/automation/sla/deadline.py` — `SlaDeadline` (frozen dataclass) + `RuntimeSlaDeadlineAdapter` (clock-injectable, UTC-only, T4/T5):

- `next_day_start_utc(d) = datetime.combine(d + 1 day, time.min, tzinfo=utc)` — preferred over `23:59:59.999999` (no fractional-second ambiguity; exactly matches legacy `due_date < date.today()` semantics).
- **Breach: `now_utc >= next_day_start_utc(due_date)`** (inclusive) AND status NOT IN (`breached`, `completed`).
- Warning reminder: `send_at = next_day_start_utc(due_date) − warning_offset`.
- Naive datetime input → `UtcValidationError` (I18 guard, `require_utc_aware`).
- Plan §10.2 test set implemented in `test_deadline.py` (boundary inclusive/exclusive, leap day, UTC midnight, DST-none, naive rejection).

**Single-implementation rule:** the boundary lives ONLY in `SlaDeadline`; the scan (handler-level defense) and the reader (`due_date < :before` where `before = now_utc.date()`) both derive from it — no duplicated date math in services.

## 4. Scan architecture (backup breach detector)

`backend/services/automation/sla/scan.py` — `SLAOverdueScanHandler` + ports (`SLAOverdueCandidateReader`, `SLABreachEmitter`); production impl in `backend/infrastructure/automation/sla_scan.py` (`SQLAlchemySLAOverdueCandidateReader`, `SLAServiceBreachEmitter`, `build_sla_overdue_scan_handler`).

| Aspect | Decision |
|---|---|
| Role | BACKUP breach detector: re-discovers overdue SLAs from `deal_slas` so a failed/skipped reactive path never silently rots (R5 remediation vehicle) |
| Work type | `WorkType.SLA_OVERDUE_SCAN = "sla_overdue_scan"` (execution.py) — **system-wide** (O6): `work.organization_id` MUST be None; org-scoped scan work → `ORGANIZATION_MISMATCH` (`SLA_SCAN_WORK_WITH_ORG`) |
| Registry | `handlers.py:293` — `registry[WorkType.SLA_OVERDUE_SCAN] = SLAOverdueScanHandler` (S6 dispatch in P6b via `handler_instances`) |
| Bounding | Batch size **500** (`SCAN_BATCH_SIZE_DEFAULT`, plan §7.3), **max 10 batches per execution** (`SCAN_MAX_BATCHES_DEFAULT`) — one run is bounded; the backlog stays for the next scan execution |
| Ordering / cursor | Deterministic keyset `(due_date ASC, sla_id ASC)`; portable cursor `(due_date, sla_id)` — no OFFSET drift, stable across executions |
| Reader filters | Open statuses (`pending`/`active`/`warning`), `due_date < before` (I19), canonical deal exists (`deleted_at IS NULL`) and not closed (`completed`/`cancelled`/`archived` — legacy checker parity) |
| Malformed rows | ISOLATED: unparseable row → skipped + counted (`malformed_skipped`), scan succeeds (one bad row never fails the scan) |
| Emission | Per-candidate `SLABreachEmitter.emit_breach` → `SLAService.emit_breach` (status-guarded CAS + `sla.breached` outbox) → **COMMIT per SLA** — one durable transaction per breach; a mid-scan failure never loses already-emitted breaches and the idempotent retry re-scans safely |
| Outcomes (S6) | Deps not wired → `PERMANENT_DEPENDENCY_REJECTION` (`SLA_SCAN_DEPS_NOT_WIRED`, visible poison); transient DB/emitter failure → propagates → `classify_failure` → retryable (`TRANSIENT_DATABASE`); success → `SUCCEEDED` |
| Audit | `sla_scan_breach_emitted`, `sla_scan_skip_no_deal`, `automation_skip_no_org` (FROZEN plan §11.2 name), `sla_scan_completed` (counters: batches/scanned/emitted/skips) |

## 5. Event vs direct-command — decision A (event), with rationale

| Option | Description | Verdict |
|---|---|---|
| **A — event (CHOSEN)** | The scan emits the SLA-owned **`sla.breached` event** through `SLAService.emit_breach` (owner's CAS + outbox). The already-migrated **S8 `sla_breach` consumer B5 path** (S8a) picks it up → ESCALATION task (S1) → durable S6 attempt → escalation chain → NotificationRequest (S7 N1). The scan itself creates NO tasks, NO notifications, NO escalations | ✅ chosen |
| B — direct command | The scan calls `TaskOrchestrator`/escalation services directly | ❌ rejected |

Rationale for A:
1. **SLAService owns the breach fact** (I19/I24): the status-guarded CAS transition (`WHERE status IN (pending, active, warning)` → `breached`, once per SLA lifetime) is the canonical idempotency anchor. A direct command would bypass it and duplicate the transition logic.
2. **One consumer path**: the S8a adapter already translates `sla.breached` → ESCALATION task with org resolve, cross-org guard, frozen keys, correlation chain. Direct command = second caller of the same logic (duplication, drift risk, plan §5.3 "no duplicate TaskOrchestrator logic").
3. **No recursive loop**: the scan only ever *produces* `sla.breached`; it never consumes events and the S8 path never re-triggers the scan. The `sla.breached` event is already in the publisher `EVENT_TYPES` set with a single registered consumer (main.py:194) — no new event type, no loop topology. Verified by the S8d no-recursive-loop fleet test (§12.1, `EVENT_*` not in publisher `EVENT_TYPES` for B5 outbox).
4. **Layered dedup for free**: status CAS (once per SLA lifetime) + consumer `event_id` dedup (E12) + B5 adapter `UNIQUE(job_key, attempt)` (ID2) — repeated scans / restarts / multiple leaders / event replay / S6 retries are duplicate-free.

## 6. Idempotency key — deadline-inclusive semantic occurrence

`IdempotencyKey.sla_breach_occurrence(deal_id, sla_type, deadline)` (primitives.py:186–208):

```
sla:breach:{deal_id}:{sla_type}:{deadline}        # e.g. sla:breach:<deal>:stage:2026-08-06
```

- Extends the frozen `sla:breach:` prefix (`IdempotencyKey.sla_breach(sla_id)`); the frozen `sla:breach:{sla_id}` key REMAINS the consumer-level key (s8-consumer-audit.md §6).
- **Deadline is part of the key** (P6a §5): a CHANGED deadline is a NEW semantic occurrence — never deduplicated against the old one. `sla_id` alone cannot express that (a deadline extension would re-use the old key and suppress the new breach).
- Validation: `sla_type` segment validity + `deadline` must be a `datetime.date` (not datetime).
- Carried into the `sla.breached` event metadata via `emit_breach(occurrence_key=…)` for replay/observability; the durable dedup anchor remains the status CAS (the event is emitted at most once per SLA lifetime).

## 7. Org-less handling

| Case | Handling |
|---|---|
| Scan work itself | System-wide (O6) — `work.organization_id = None`; org-scoped work → `ORGANIZATION_MISMATCH` rejection (caller bug) |
| Per-candidate org | Resolved EXPLICITLY per deal via `DealGateway.get_deal` (I17) — never inferred; snapshot carried into the S8 path |
| Org-less deal | **skip + audit** — frozen event name `automation_skip_no_org` (plan §11.2), reason `org_less_deal`; NO work created (O2) |
| Unknown/missing deal | **skip + audit** — `sla_scan_skip_no_deal`, reason `canonical_deal_missing` (I28) |

## 8. Migration decision — NO migration (057 NOT needed)

**Decision: no schema change in P6a; `057` is NOT created. Alembic head stays `056_notification_request_fields`.**

Justification:
1. The scan is **read-only** over the existing canonical `deal_slas` (unchanged columns, unchanged DATE granularity — I31). No new column/index required for the keyset query (`ORDER BY due_date, id` — both indexed in the existing schema).
2. The breach transition reuses **`SLAService.emit_breach`** — the existing owner method; no new column (e.g. `breached_at` is derived from the event, plan §10.1), no status enum change (`breached` already exists).
3. The event path reuses the existing **`event_outbox`** and the S8 consumer machinery — all B5 tables already exist from 049–056 (M1/M2).
4. Frozen-schema guard (S8 scope guard, checkpoint path precedent): any DDL in P6 would violate the freeze; the scan is an application-layer addition, not a schema one.
5. If P6b's schedule wiring needs persistence, it uses the existing `automation_schedules`/`automation_job_executions` tables (049/055) — still no new migration.

## 9. Tests (P6a)

`backend/tests/unit/automation/test_sla_overdue_scan.py` — **20 tests** (port-level fakes: in-memory keyset reader with status mutation, idempotent emitter recorder, deal-gateway org map, collecting audit writer, FixedClock):

- zero candidates / one overdue emitted (occurrence key asserted) / future (today) ignored / completed ignored (reader-level AND handler-level defense)
- multiple overdue → deterministic `(due_date, sla_id)` order; bounded batch respects `max_batches`; **backlog across multiple scan executions** (no re-emission, one distinct occurrence per SLA)
- org-less deal → skip + frozen `automation_skip_no_org` audit; missing deal → skip + `sla_scan_skip_no_deal`
- duplicate scan → no duplicate breach (reader state mutation models the CAS); concurrent emitter CAS miss (False) → not counted/audited; **deadline change → new semantic occurrence key**
- transient reader/emitter failure → propagates (retryable via `classify_failure`); malformed row → isolated, scan succeeds; deps not wired → `PERMANENT_DEPENDENCY_REJECTION`; org-scoped work → `ORGANIZATION_MISMATCH`; naive clock → `UtcValidationError` (I18)

Plus additions to `test_deadline.py` (plan §10.2 set), `test_primitives.py` (`sla_breach_occurrence` validation), `test_execution_work.py` / `test_handlers.py` (`WorkType.SLA_OVERDUE_SCAN` + registry).

**Run:** `PYTHONPATH=. backend/.venv/bin/python -m pytest backend/tests/unit/automation/ backend/tests/unit/consumers/ --asyncio-mode=auto -q` → **874 passed, 0 failed** (841 baseline + 33 new). `PYTHONPATH=.:backend python -c "import main"` → OK. Alembic head: `056_notification_request_fields` (single head).

## 10. Remaining (P6b–P6d)

| Slice | Scope | Status |
|---|---|---|
| **P6b** | System schedule + S5/S6 runtime integration: `build_sla_overdue_scan_handler` injected via `handler_instances`, real trigger in `automation_schedules` (replaces the manual SystemJob mitigation), R5 CLOSED at Gate G5 (heartbeat < 120 s + backup scan e2e) | ✅ **DONE** — see `p6b-sla-scan-schedule.md` (canonical row `sla_overdue_scan`, 900 s legacy intent, batch 500/10, 7-hard-dep matrix + `full_b5_loop` requirement, no dual scan; 889 automation+consumers tests green) |
| **P6c** | Legacy `sla-overdue-checker` retirement (main.py) behind flag / removal after G5 | ✅ **DONE** — see §11 (dual-scan guard + `AUTOMATION_LEGACY_SLA_CHECKER_ENABLED` default False; no dual scanning at any flag combination; 902 automation+consumers tests green) |
| **P6d** | Restart/misfire tests + docs + Gate G5 evaluation | ✅ **DONE** — см. §12 (M8 anchor advance; R5 verdict: implementation CLOSED / enablement PENDING) |

---

## 11. P6c — legacy `sla-overdue-checker` retirement + rollout flags (DONE)

> Slice: **P6c** (3/4) — retire the legacy `main.py` `register_task("sla-overdue-checker", …)` registration behind an explicit rollback flag; document the rollout flag matrix; prove NO dual scanning at any flag combination.
> Branch: `feature/b5-business-automation` · P6b (HEAD `d9efcf6` → 889 tests) → this slice.

### 11.1 Legacy registration — status: DEPRECATED, flag-guarded (retired by default)

| Aspect | Finding |
|---|---|
| Registration site | `main.py` lifespan, "Activate APScheduler (B5 Phase 1)" — `register_task("sla-overdue-checker", sla_overdue_checker)` (was main.py:266–308) |
| R5 root cause (recap) | registered via `register_task` but NEVER `schedule_job()`'d (the only production `schedule_job()` is `api/routes/system_jobs.py:29`, the POST API) → no trigger → periodic breach detection never ran (§2) |
| P6c decision | **retire, do NOT delete** (rollback needed until full rollout). The registration is now guarded by the pure helper `main.legacy_sla_checker_registration_enabled(legacy_checker_enabled=…, sla_scan_enabled=…)`; the checker body is unchanged (deprecated docstring added) |
| New flag | `AUTOMATION_LEGACY_SLA_CHECKER_ENABLED` (config.py, **default False**) — the deprecated checker registers ONLY when this is ON **and** the new scan is OFF |
| Default after retirement | legacy checker NOT registered; new scan also OFF → both paths inert (R5 stays OPEN until the scan flag is turned on — no silent behavior change) |
| Rollback (pre-full-rollout) | `AUTOMATION_LEGACY_SLA_CHECKER_ENABLED=1` + `AUTOMATION_SLA_SCAN_ENABLED=0` → exactly the pre-retirement registration behavior |
| Operator SystemJob note | after retirement, a manual `POST /api/v1/system-jobs` with `task_type=sla-overdue-checker` → `execute_job` logs `no_handler_for_task` (task not registered). The rollback flag re-enables it |

### 11.2 Rollout flags matrix (plan §15)

| Flag | Default | Meaning |
|---|---|---|
| `AUTOMATION_SLA_SCAN_ENABLED` | False | P6b system SLA scan — canonical `automation_schedules` row activates only with the full S5/S6 matrix (§10 / p6b doc §3) |
| `AUTOMATION_LEGACY_SLA_CHECKER_ENABLED` | **False** | P6c deprecated `sla-overdue-checker` rollback registration |
| `AUTOMATION_CONSUMER_SLA_BREACH_ENABLED` | False | S8a `sla.breached` consumer B5 path — `full_b5_loop` requirement (p6b doc §3) |
| `AUTOMATION_SCHEDULER_ENABLED` | False | S5 scheduler tick (S5a) |
| `AUTOMATION_SCHEDULER_LEADER_ELECTION_ENABLED` | False | S5a session advisory-lock leader election |
| `AUTOMATION_SCHEDULER_RECONCILIATION_ENABLED` | True | S5b reconcile loop + I21a restore |
| `AUTOMATION_SCHEDULER_DISPATCH_ENABLED` | False | S5c bounded execution dispatch cycle |
| `AUTOMATION_SCHEDULER_RECOVERY_ENABLED` | False | S5c expired-claim recovery cycle |
| `AUTOMATION_CLAIMING_ENABLED` | False | S6 durable claiming |
| `AUTOMATION_EXECUTION_ENABLED` | False | S6 execution |
| `AUTOMATION_RECOVERY_ENABLED` | False | S8 recovery + DLQ |

**Dependency matrix:** scan activation requires scheduler + leader election + reconciliation + claiming + execution + recovery + scan flag (7 hard deps, `evaluate_sla_scan_dependencies`); `full_b5_loop` additionally requires `AUTOMATION_CONSUMER_SLA_BREACH_ENABLED`. **Rollback:** disable the new scan (`AUTOMATION_SLA_SCAN_ENABLED=0`) → legacy can be re-enabled by its flag.

**No dual scanning at ANY flag combination** — guard truth table (tested):

| Legacy flag | Scan flag | Legacy registered? | Effect |
|---|---|---|---|
| OFF | OFF | NO | both inert (default; R5 open until scan ON) |
| ON | OFF | YES | rollback path (pre-retirement behavior) |
| OFF | ON | NO | new scan only (single trigger) |
| ON | ON | **NO** | guard blocks legacy — never both scanners |

### 11.3 Tests (P6c)

`backend/tests/unit/automation/test_legacy_sla_checker_retirement.py` — **13 tests**: full 2×2 guard matrix (default inert / rollback registers / new-path-only / dual-scan blocked + exhaustive matrix), config defaults (both flags False; flag declared in config source with P6c doc comment), scheduler registry empty of `sla-overdue-checker` after a plain `import main`, app import safe, AST guard (the single `register_task("sla-overdue-checker", …)` call sits inside an `if` referencing the P6c guard), lifespan references both settings flags, guard helper is pure (no registry side effects).

**Run:** `PYTHONPATH=. backend/.venv/bin/python -m pytest backend/tests/unit/automation/ backend/tests/unit/consumers/ --asyncio-mode=auto -q` → **902 passed, 0 failed** (889 baseline + 13 new). `PYTHONPATH=.:backend backend/.venv/bin/python -c "import main"` → OK.

## 12. P6d — R5 gate evidence (implementation CLOSED / enablement PENDING)

> Slice: **P6d** (4/4) — restart/misfire tests (M8), M8 anchor advance, docs, Gate G5/R5 evaluation.
> Branch: `feature/b5-business-automation` · P6c (HEAD `897648f` → 902 tests) → this slice.

### R5 gate verdict: **implementation CLOSED / enablement PENDING**

| Dimension | Статус | Evidence |
|---|---|---|
| Root cause устранён | ✅ | legacy `sla-overdue-checker` retired (P6c, flag-guarded, dual-scan guard); новый путь полностью wired: schedule → occurrence → S6 → handler → `sla.breached` → S8 B5 consumer (§2 before/after) |
| Code path полный | ✅ | 30/30 `test_sla_scan_schedule.py` (15 P6b + 15 P6d: misfire coalesce, anchor advance, crash/recovery idempotency, DLQ, rollback flag, `test_r5_closure_full_chain_walk`); automation + consumers **917 passed** (902 + 15, 0 новых failures); `import main` OK |
| Heartbeat < 120 s (Gate G5) | ✅ | S5b reconcile якорит local job; leader election + bounded dispatch cycle (S5); `test_leader_callback_creates_one_durable_scan_occurrence`, rolling leader handoff |
| Backup scan e2e (Gate G5) | ✅ | `test_full_chain_scan_emits_breach`, `test_r5_closure_full_chain_walk` — scan → `sla.breached` → S8 consumer path, breach emit ≤ 1 (status CAS) |
| Enablement | ⏳ **PENDING** | все runtime-флаги default **False** (`AUTOMATION_SLA_SCAN_ENABLED` + 7 hard deps + `AUTOMATION_CONSUMER_SLA_BREACH_ENABLED` `full_b5_loop`, §11.2) — оператор включает матрицу при rollout; до этого R5 остаётся PENDING (не silent behavior change) |

**M8 anchor advance (P6d):** после durable-персиста occurrence fire-колбэк двигает persisted `next_run_at` (`advance_schedule_anchor` — `max(persisted, now) + interval`, CAS на `expected_next_run_at`, `ConcurrencyConflict` → swallow): следующий fire = НОВЫЙ occurrence key; missed ticks не replay'ятся (scan читает canonical state); idempotent под duplicate callbacks. Coalesce: restart после N пропущенных тиков → ОДИН catch-up occurrence (не N).

**Run (P6d):** `PYTHONPATH=. backend/.venv/bin/python -m pytest backend/tests/unit/automation/ backend/tests/unit/consumers/ --asyncio-mode=auto -q` → **917 passed, 0 failed** (902 baseline + 15 new). `PYTHONPATH=.:backend backend/.venv/bin/python -c "import main"` → OK. Alembic head: `056_notification_request_fields` (single head; миграций нет).
