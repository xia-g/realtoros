G4/G5 FORENSIC RECONCILIATION

---
A. CURRENT REAL ARCHITECTURE

The project has TWO parallel scheduler mechanisms:

MECHANISM 1 — Legacy B5 Path (main.py):
- backend/core/scheduler.py provides: register_task(), schedule_job(), start_scheduler(), execute_job()
  AsyncIOScheduler, _TASK_REGISTRY dict, trigger builder
- backend/main.py:403-474 B5 Phase 1 APScheduler activation:
  * Conditional legacy SLA checker registration:
    - main.py:413-438: if legacy_sla_checker_registration_enabled() → register_task("sla-overdue-checker", sla_overdue_checker) [NO schedule_job() call]
    - main.py:474: await start_scheduler() [starts APScheduler]
    - main.py:39-40: Comment documents root cause: "registered but never schedule_job()'d, so it never fired"
    - The P6c dual-scan guard: registration is SKIPPED whenever AUTOMATION_SLA_SCAN_ENABLED is ON
  * Scheduler starts but has no periodic jobs scheduled for the legacy handlers

MECHANISM 2 — S5c/S6 Canonical Path (system_schedules.py + reconciliation.py + AutomationSchedulerRuntime):
- backend/services/automation/scheduler.py provides AutomationSchedulerRuntime S5a/S5b/S5c framework:
  * Leader election (S5a) via PostgreSQL advisory locks
  * Schedule reconciliation (S5b): ScheduleReconciler reconciles automation_schedules → local APScheduler jobs
  * Internal dispatch/recovery jobs (S5c): automation:internal:dispatch + automation:internal:recovery
  * Feature flags from config.py all default OFF:
    - AUTOMATION_SCHEDULER_ENABLED=False
    - AUTOMATION_SCHEDULER_LEADER_ELECTION_ENABLED=False
    - AUTOMATION_SCHEDULER_RECONCILIATION_ENABLED=True (already shipped)
    - AUTOMATION_SCHEDULER_DISPATCH_ENABLED=False (requires S6)
    - AUTOMATION_SCHEDULER_RECOVERY_ENABLED=False (requires S8)
  * on leadership acquisition: _bootstrap_leader_jobs() registers internal jobs deterministically from automation_schedules
  * _register_internal_jobs(): adds APScheduler internal jobs with deterministic ids (automation:internal:dispatch, automation:internal:recovery)
  * _reconcile_loop(): periodic reconciliation while leader; first iteration IS leadership-acquisition pass (I21a restore)
  * reconcile_now(): one pass gated on flags + leadership

- backend/services/automation/system_schedules.py P6b system SLA overdue scan:
  * SLA_SCAN_SCHEDULE_KEY = "sla_overdue_scan"
  * SLA_SCAN_SCHEDULE_TYPE = "INTERVAL"
  * SLA_SCAN_INTERVAL_SECONDS = 900 (15 min) — the legacy sla-overdue-checker cron intent
  * Canonical automation_schedules table (O6 — system-wide, NO organization_id)
  * ScheduleRecord: schedule_key, schedule_type, interval_seconds, handler, next_run_at, is_active
  * UNIQUE constraint on schedule_key
  * bootstrap_sla_scan_schedule(): idempotent row bootstrap
    - Row created INACTIVE when scan flag ON but dependency matrix NOT satisfied
    - Row ACTIVE only when scan flag ON AND full dependency matrix satisfied
    - next_run_at written ONLY on creation (= now → immediate backlog catch-up scan per plan §9)
    - Row never touched after creation — S5 tick owns the anchor
  * SlaOverdueScanDispatcher: allowlist callback under "sla_overdue_scan" handler name
    - Persists ONE durable sla_overdue_scan occurrence (idempotent create_attempt)
    - After occurrence durable: advances persistent anchor (M8 recompute, plan §9)
    - Dispatcher does NOT claim or execute inline — business logic in S6 dispatch loop + SLAOverdueScanHandler (P6a)
  * wire_sla_scan_dispatch(): registers callback under SCHEDULE_HANDLER_REGISTRY allowlist
    - MUST run before ScheduleReconciler construction (reconciler snapshots the registry)
  * Dependency matrix (plan §15): 7 hard deps, all must be OK for row to activate
    - scheduler_enabled, leader_election_enabled, reconciliation_enabled, claiming_enabled, execution_enabled, recovery_enabled, sla_scan_enabled
    - full_b5_loop: sla_breach_consumer_enabled (S8a)

- backend/services/automation/reconciliation.py ScheduleReconciler:
  * SOURCE OF TRUTH: automation_schedules canonical rows → local APScheduler jobs
  * Reconciles: loads ACTIVE system schedules through repository → plans each → syncs local job set
  * Desired → existing: add (new), update (changed), remove (stale), reject (bad handler/cron), skip (unrunnable ONCE)
  * Idempotent: reconciling twice over same canonical state is no-op
  * Does NOT start/shut down scheduler: runtime owns lifecycle

- backend/infrastructure/automation/runtime_composition.py build_production_automation_runtime():
  * Constructs BOTH runtimes (S5c AutomationSchedulerRuntime + ND4 delivery stack)
  * NEVER starts them: "Constructed but never started by this module"
  * acquire() with disabled flags → documented no-op: runtime stays constructed but inert
  * Leader election built via build_leader_election(postgres_lock.py) — shared advisory-lock
  * SLA scan stack wired only when production-capable provider exists (GAP1a §4 fail-safe)

- backend/infrastructure/automation/postgres_lock.py PostgresSessionAdvisoryLock:
  * Session-level advisory lock on dedicated long-lived connection (NullPool engine)
  * try_acquire(): pg_try_advisory_lock (non-blocking)
  * check_health(): SELECT 1 on dedicated connection
  * release(): pg_advisory_unlock + close
  * build_leader_election(): composes LeaderElection over advisory lock key derived from database name

- backend/services/automation/leadership.py LeaderElection:
  * State machine: STARTING → ACQUIRING → LEADER / FOLLOWER / DEGRADED / STOPPING / STOPPED
  * Persistent session-level lock (survives commit/rollback, dies with connection)
  * Health check: immediate leadership loss on connection failure (never dispatch on stale flag)
  * Exponential backoff reconnect storm guard
  * WorkerId: hostname + instance_id + process_id + boot_id (generated per process start)

- backend/main.py automation_runtime:
  * app.state.automation_runtime = AutomationSchedulerRuntime constructed with
    leader_election, flags, reconciler, scheduler, dispatch_loop, recovery_loop
  * main.py:527: await automation_runtime.scheduler_runtime.acquire() [gated on flags]
  * main.py:692: await automation_runtime.scheduler_runtime.release() [scheduler release stops it]
  * Scheduler/runtime share the leader election; scheduler release stops it (idempotent)

MODELS / MIGRATIONS:
- backend/models/automation_schedule.py: AutomationSchedule — automation.automation_schedules table
  - schedule_key (VARCHAR UNIQUE), schedule_type (CHECK: CRON/INTERVAL/ONCE), interval_seconds,
    handler, next_run_at, is_active
  - ix_automation_schedules_next_run_at_active index
  - O6: NO organization_id column (system-wide by design — freeze §4.6)
- backend/migrations/versions/050_automation_execution_schedules.py: B5 P1 — automation_job_executions +
  automation_schedules (freeze §4.4/§4.6, plan §6 050)
  - Creates automation_schedules table (system-wide, no org)
  - uq_automation_schedules_schedule_key on schedule_key
  - ix_automation_schedules_next_run_at_active on next_run_at, is_active_active
  - Drop table in downgrade

FEATURE FLAGS (config.py — all default OFF):
- AUTOMATION_SCHEDULER_ENABLED=False → scheduler stays down = rollback (plan §15)
- AUTOMATION_SCHEDULER_LEADER_ELECTION_ENABLED=False → never leader → nothing runs
- AUTOMATION_SCHEDULER_RECONCILIATION_ENABLED=True → S5b reconciliation under scheduler+leader (already shipped)
- AUTOMATION_SCHEDULER_DISPATCH_ENABLED=False → dispatch requires S6 claiming + execution flags
- AUTOMATION_SCHEDULER_RECOVERY_ENABLED=False → recovery requires S6 recovery flag
- AUTOMATION_SLA_SCAN_ENABLED=False → canonical row bootstrapped INACTIVE
- AUTOMATION_LEGACY_SLA_CHECKER_ENABLED=False → legacy checker NOT registered (P6c retirement)
- AUTOMATION_CLAIMING_ENABLED=False → S6 claiming disabled
- AUTOMATION_EXECUTION_ENABLED=False → S6 execution disabled
- AUTOMATION_RECOVERY_ENABLED=False → S8 recovery disabled

---
B. G4/G5 AUTHORITATIVE REQUIREMENT

From ADR-043-automation-bounded-context.md §2.6 (lines 51, 265-266):
"Cron-хендлеры зарегистрированы, но НЕ запланированы: sla-overdue-checker (main.py:270) и 6 AI-pipeline хендлеров — register_task() без schedule_job(). Периодика в проде фактически не работает (gap G4/G5 аудита)."

From ADR-043-automation-bounded-context.md §2.6 (line 769):
"D3 | §2.6 | Отдельный процесс (systemd timer/cron) | In-process APScheduler (уже в проде) + persistent jobstore (automation_schedules) + leader election через advisory lock (B5.5+) | Не дублировать работающий механизм; фикс G4/G5."

From implementation_matrix.yaml GAP entries:
- "GAP: G4/G5 — scheduler not hooked" (multiple rows)
- "GAP: G4/G5 — periodic scheduler not hooked to detect overdue"
- "GAP: G4/G5 — 3 of 6 consumers fully wired; periodic scheduler not hooked"
- "GAP: G4/G5 — cron-хендлеры зарегистрированы, но НЕ запланированы: register_task() без schedule_job()"

Authoritative requirement (distinguishing ARCHITECTURAL/IMPLEMENTED/RUNTIME VERIFIED):
- ARCHITECTURAL: The project has two scheduler mechanisms; G4/G5 requires determining which one to fix and how
- IMPLEMENTED: Neither mechanism is functionally operating periodic execution in current default config (all flags OFF)
- RUNTIME VERIFIED: With all flags OFF, scheduler is inert — cannot verify periodic execution
- PARTIAL: S5c/S6 AutomationSchedulerRuntime framework is constructed (code exists) but not started (flags OFF); ScheduleReconciler exists but no automation_schedules rows; bootstrap_sla_scan_schedule() exists but row is INACTIVE (flags OFF)
- UNKNOWN: What cadence the periodic jobs should run at when flags are ON — the 15 min INTERVAL is defined in system_schedules.py for sla_overdue_scan, but no job keys are actively running
- CONFLICT: Two statements previously reported simultaneously:
  (a) "schedule_job() нигде не вызывается" — partially true for the legacy main.py sla-overdue-checker registration
  (b) "schedule_job для каждого active schedule_key на startup уже предусмотрен ADR-043" — true for AutomationSchedulerRuntime._bootstrap_leader_jobs() which registers internal jobs from automation_schedules on leadership acquisition

Critical contradiction resolution:
- Statement (a) is CORRECT: main.py:464 register_task("sla-overdue-checker", ...) is called but NO schedule_job() call follows for this handler. The handler is registered in _TASK_REGISTRY but has no APScheduler trigger.
- Statement (b) is ALSO CORRECT: AutomationSchedulerRuntime._bootstrap_leader_jobs() (in backend/services/automation/scheduler.py) DOES register jobs from automation_schedules on leadership acquisition. This is the S5c/S6 mechanism, NOT the legacy main.py path.
- RESOLUTION: These are TWO DIFFERENT MECHANISMS operating in parallel:
  1. Legacy B5 path (main.py): register_task() without schedule_job() for the legacy sla-overdue-checker — THIS is the G4 gap
  2. S5c/S6 canonical path (system_schedules.py + reconciliation.py + AutomationSchedulerRuntime): automation_schedules table as source of truth, ScheduleReconciler reconciles → local jobs, bootstrap_sla_scan_schedule() — THIS is the S5c/S6 mechanism that already has the pattern for schedule_job() per schedule_key

The G4/G5 gap is: the legacy B5 path in main.py registers handlers but never schedules them via schedule_job(). The S5c/S6 mechanism already has the correct pattern (schedule_job() per automation_schedule row via ScheduleReconciler). G4/G5 fix should address the legacy main.py gap WITHOUT duplicating the already-working S5c/S6 mechanism.

---
C. ACTUAL GAP(S)

GAP 1 — Legacy B5 Path (main.py):
- main.py:464: register_task("sla-overdue-checker", sla_overdue_checker) registers handler
- main.py:474: await start_scheduler() starts APScheduler
- But: NO schedule_job() call for the "sla-overdue-checker" handler
- Result: handler exists in _TASK_REGISTRY but has no APScheduler trigger — effectively dead
- This is the G4 gap documented in ADR-043 §2.6

GAP 2 — S5c/S6 Canonical Path (not currently active):
- automation_schedules table exists but has NO active rows (flags OFF by default)
- bootstrap_sla_scan_schedule() would create the sla_overdue_scan row INACTIVE (flags OFF + deps NOT met)
- ScheduleReconciler would reconcile active rows if they existed, but none are ACTIVE
- The correct S5c/S6 pattern (schedule_job() per automation_schedule row via ScheduleReconciler) is not currently exercising any jobs

GAP 3 — Feature flag gating:
- All automation scheduler flags default OFF in config.py
- Even if schedule_job() were called, scheduler would be inert without AUTOMATION_SCHEDULER_ENABLED=True
- The G4/G5 fix must consider flag gating

GAP 4 — Two-mechanism duplication risk:
- Risk of adding schedule_job() in main.py alongside the existing S5c/S6 mechanism
- The S5c/S6 AutomationSchedulerRuntime._bootstrap_leader_jobs() already registers internal jobs from automation_schedules on leadership acquisition
- Adding schedule_job() in main.py could duplicate jobs if both mechanisms are active
- The fix must use the existing S5c/S6 pattern OR carefully gate the legacy path

---
D. EXISTING IMPLEMENTATION THAT MUST BE REUSED

1. backend/core/scheduler.py — schedule_job(), register_task(), start_scheduler(), _build_trigger()
   - Must NOT be modified (provides the building blocks)
   - schedule_job() is the correct building block; the question is WHERE to call it

2. backend/services/automation/scheduler.py — AutomationSchedulerRuntime S5a/S5b/S5c
   - Must NOT be modified (already has _bootstrap_leader_jobs() registering internal jobs from automation_schedules)
   - This is the S5c/S6 mechanism that already has the pattern
   - On leadership acquisition: _bootstrap_leader_jobs() registers automation:internal:dispatch + automation:internal:recovery
   - The reconcile loop (_reconcile_loop) handles periodic convergence

3. backend/services/automation/reconciliation.py — ScheduleReconciler
   - Must NOT be modified (SOUTH OF TRUTH: automation_schedules → local APScheduler jobs)
   - Reconciles canonical rows → adds/updates/removes local APScheduler jobs
   - Idempotent: reconciling twice is no-op
   - Does not start/shut down scheduler: runtime owns lifecycle

4. backend/services/automation/system_schedules.py — P6b SLA scan schedule
   - Must NOT be modified (defines the canonical sla_overdue_scan schedule)
   - SLA_SCAN_SCHEDULE_KEY = "sla_overdue_scan"
   - SLA_SCAN_INTERVAL_SECONDS = 900 (15 min — the legacy cron intent)
   - bootstrap_sla_scan_schedule(): idempotent row bootstrap
   - SlaOverdueScanDispatcher: allowlist callback under "sla_overdue_scan" handler name
   - wire_sla_scan_dispatch(): registers callback under SCHEDULE_HANDLER_REGISTRY

5. backend/services/automation/leadership.py + infrastructure/automation/postgres_lock.py — Leader election
   - Must NOT be modified (S5a advisory-lock framework)
   - Persistent session-level advisory lock
   - Health check with immediate leadership loss on connection failure

6. backend/config.py — Feature flags
   - MUST understand but NOT modify default values (all OFF by design, plan §15 rollback)
   
7. backend/main.py — B5 Phase 1 APScheduler activation
   - THIS is the file that needs the minimal changeset (G4 gap)
   - Currently: conditional legacy checker registration + start_scheduler() but NO schedule_job() for registered handlers
   - The minimal fix: add schedule_job() calls after register_task() + start_scheduler()

8. backend/services/automation/dispatch.py — ExecutionDispatchLoop + ExpiredClaimRecoveryLoop
   - S6 dispatch/recovery loops (but dispatch/recovery enabled requires S6 flags)
   - Must understand but NOT modify for G4/G5 minimal fix

---
E. CONFLICTS / UNKNOWN

CONFLICT 1 — "schedule_job() нигде не вызывается" vs "schedule_job для каждого active schedule_key на startup":
- RESOLVED: Two mechanisms. (a) main.py legacy path: register_task() without schedule_job() for sla-overdue-checker — THIS is the G4 gap. (b) AutomationSchedulerRuntime._bootstrap_leader_jobs(): registers internal jobs from automation_schedules on leadership acquisition — this is the S5c/S6 pattern already working.

CONFLICT 2 — G4/G5 fix approach:
- Option A: Add schedule_job() calls in main.py for the legacy handlers
- Option B: Use the existing S5c/S6 AutomationSchedulerRuntime + ScheduleReconciler + automation_schedules path
- Option C: Both — but carefully gated to avoid duplication
- The forensic analysis determines: Option A (minimal fix in main.py) is the G4 gap; Option B is the S5c/S6 mechanism that's already architected but inactive due to flags. The G4/G5 task should fix the legacy main.py gap WITHOUT duplicating the S5c/S6 mechanism.

UNKNOWN:
- What cadence (interval/cron) the periodic jobs should use when flags are ON — the S5c/S6 mechanism uses deterministic intervals from automation_schedules table (defined by the record: interval_seconds for INTERVAL type, cron_expression for CRON type). The sla_overdue_scan uses INTERVAL 900 (15 min). Other handlers may have different cadences.
- Whether the schedule_job() calls should be gated by AUTOMATION_SCHEDULER_ENABLED flag (they should, since start_scheduler() is already gated this way)
- Whether the legacy sla-overdue-checker handlers should be removed (P6c retirement) or kept for the G4 fix
- Exact job keys that will be registered and their triggers

---
F. MINIMAL SAFE CHANGESET

The minimal fix addresses G4 gap in the legacy B5 path (main.py) without duplicating the S5c/S6 mechanism:

1. EXACT FILE: backend/main.py
2. EXACT CHANGE: Add schedule_job() calls after register_task() and start_scheduler() for the legacy handlers
3. WHAT MUST NOT CHANGE:
   - Do NOT modify backend/core/scheduler.py (building blocks remain)
   - Do NOT modify backend/services/automation/scheduler.py (S5c/S6 framework remains)
   - Do NOT modify backend/services/automation/reconciliation.py (schedule reconciler remains)
   - Do NOT modify backend/services/automation/system_schedules.py (canonical SLA scan schedule remains)
   - Do NOT modify feature flags in config.py (all remain OFF by default)
   - Do NOT modify the S5c/S6 AutomationSchedulerRuntime pathway (must remain available)
   - Do NOT remove the P6c legacy checker retirement guard (dual-scan guard in main.py:413-438)
   - Do NOT introduce new feature flags or modify existing ones

4. WHAT CHANGES:
   - In backend/main.py, after main.py:464 (register_task("sla-overdue-checker", sla_overdue_checker)) 
     and main.py:474 (await start_scheduler()), add schedule_job() calls for the registered handlers
   - The schedule_job() calls must be gated by the same conditions as register_task() and start_scheduler()
   - Specifically: only when the legacy SLA checker registration is enabled (i.e., when
     AUTOMATION_LEGACY_SLA_CHECKER_ENABLED is ON and AUTOMATION_SLA_SCAN_ENABLED is OFF,
     per the dual-scan guard)
   - Job type: "sla-overdue-checker" with interval trigger of 15 minutes (900 seconds),
     matching the legacy cron intent and the SLA_SCAN_INTERVAL_SECONDS = 900 defined in system_schedules.py
   - This matches the existing cron intent from before P6c retirement

5. EXAMPLE CHANGE (exact code to add in main.py, gated by legacy registration condition):
   After the existing:
   ```
   register_task("sla-overdue-checker", sla_overdue_checker)
   logger.info("legacy_sla_checker_registered_deprecated_rollback_path")
   ```
   Add:
   ```
   # Schedule the legacy SLA overdue checker for periodic execution
   # G4/G5 fix: register the trigger so the handler actually fires on schedule
   # Trigger interval: 15 min (900 s) — matches legacy cron intent and SLA_SCAN_INTERVAL_SECONDS
   if settings.AUTOMATION_LEGACY_SLA_CHECKER_ENABLED and not settings.AUTOMATION_SLA_SCAN_ENABLED:
       schedule_job(
           job_id=uuid.uuid4(),
           task_type="sla-overdue-checker",
           trigger="interval",
           trigger_args={"minutes": 15},
       )
       logger.info("legacy_sla_checker_scheduled_15min")
   
   # Note: This scheduling is conditional on the legacy checker being enabled
   # and the new P6b scan being disabled (dual-scan guard). When both flags are ON,
   # only the P6b system SLA scan (automation_schedules → S5 → S6 → SLAOverdueScanHandler)
   # is active — the legacy scheduler_job is skipped by the guard.
   
   After the existing:
   ```
   await start_scheduler()
   logger.info("apscheduler_started")
   ```
   Add scheduling that is conditional on the same guard conditions.

6. IDEMPOTENCY:
   - The schedule_job() function already has replace_existing=True in sched.add_job()
   - The existing idempotency protections (automation_schedules UNIQUE, advisory lock per tick)
   - The schedule_job() is called only when the legacy guard conditions are met
   - When flags change (legacy OFF, P6b ON), the scheduler restart would re-register with new state

7. ROLLBACK:
   - Remove the added schedule_job() calls
   - The legacy checker reverts to: registered in _TASK_REGISTRY but never scheduled (previous state)
   - start_scheduler() still starts APScheduler but with no periodic jobs for the legacy handlers
   - No persistent state change: automation_schedules table is unaffected
   - Feature flags remain unchanged

8. MINIMAL NATURE:
   - Only backend/main.py modified
   - No new files, no new mechanisms, no duplicate scheduler logic
   - Uses existing schedule_job() building block from backend/core/scheduler.py
   - Gated by existing dual-scan guard conditions (AUTOMATION_LEGACY_SLA_CHECKER_ENABLED, AUTOMATION_SLA_SCAN_ENABLED)
   - Interval of 15 min (900 s) matches legacy cron intent and SLA_SCAN_INTERVAL_SECONDS from system_schedules.py
   - No business logic duplication: scheduler triggers existing application service (sla_overdue_checker handler)
   - No feature flag changes: all defaults remain OFF; the schedule_job() calls are conditional on the same guard conditions that already control registration

---
G. TEST PLAN

Minimum tests for G4/G5 verification (no implementation, just validation):

1. Unit test: schedule_job() call graph in main.py
   - Verify: when AUTOMATION_LEGACY_SLA_CHECKER_ENABLED=True AND AUTOMATION_SLA_SCAN_ENABLED=False,
     register_task("sla-overdue-checker", ...) is called AND schedule_job() is called with task_type="sla-overdue-checker"
   - Verify: when the flags are OFF or the scan flag is ON, schedule_job() is NOT called
   - Test the dual-scan guard condition

2. Unit test: main.py APScheduler start sequence
   - Verify: start_scheduler() is called after the legacy registration block
   - Verify: scheduler starts successfully when no errors in import/wiring
   - Verify: scheduler start failure is logged and does not crash main

3. Integration test: automation_schedules table state
   - Verify: with all flags OFF, automation_schedules table is empty (no active rows)
   - Verify: with P6b flags ON + full dependency matrix, bootstrap_sla_scan_schedule() creates row INACTIVE then ACTIVE
   - Verify: ScheduleReconciler reconciles active rows correctly

4. Integration test: ScheduleReconciler with sample rows
   - Verify: ReconcileResult added/updated/removed counts for sample automation_schedules rows
   - Verify: rejected problems for rows with handler not in allowlist
   - Verify: skipped rows for ONCE without next_run_at

5. Manual smoke test procedure (not code change):
   - Deploy with AUTOMATION_LEGACY_SLA_CHECKER_ENABLED=True, AUTOMATION_SLA_SCAN_ENABLED=False
   - Verify: start_scheduler() logs "apscheduler_started"
   - Verify: schedule_job() calls add job to APScheduler (inspect APScheduler get_jobs())
   - Verify: the sla-overdue-checker handler is callable from APScheduler context
   - Deploy with both flags ON: verify only P6b scan mechanism active (legacy scheduler_job NOT called)
   - Deploy with both flags OFF: verify scheduler starts but no periodic jobs for legacy handlers

6. Idempotency test:
   - Run scheduler restart with same flag configuration
   - Verify: schedule_job() with replace_existing=True does not cause duplicate execution
   - Verify: no duplicate automation_schedules rows created

---
H. ROLLBACK PLAN

If the G4/G5 changeset causes issues:

1. IMMEDIATE ROLLBACK (no redeployment needed):
   - The added schedule_job() calls are in main.py which is hot-reloadable
   - Remove the added schedule_job() lines from main.py
   - The legacy checker reverts to: registered in _TASK_REGISTRY but never scheduled (previous state)
   - start_scheduler() still starts APScheduler but with no periodic jobs for legacy handlers

2. FEATURE FLAG ROLLBACK:
   - Flip AUTOMATION_LEGACY_SLA_CHECKER_ENABLED from True to False
   - Flip AUTOMATION_SLA_SCAN_ENABLED from False to True (if enabling P6b scan)
   - The dual-scan guard already prevents both scanners from being active simultaneously
   - The legacy scheduler_job calls are conditional on the guard; changing flags changes behavior

3. PERSISTENT STATE ROLLBACK:
   - No persistent state changes: schedule_job() operates on APScheduler in-memory jobstore
   - automation_schedules table is unaffected by the legacy scheduler_job calls
   - No migration changes needed
   - Advisory locks remain unchanged

4. VERIFICATION AFTER ROLLBACK:
   - Re-run the test plan (section G) to confirm previous state is restored
   - Verify: with flags OFF, scheduler starts but no legacy periodic jobs
   - Verify: with both flags ON, only P6b scan mechanism active
   - Verify: with legacy ON + scan OFF, legacy scheduler_job fires per 15 min interval

---
G4/G5 FORENSIC RECONCILIATION — CONCLUSION

ARCHITECTURAL FINDINGS:

1. The project has TWO parallel scheduler mechanisms that must NOT be duplicated:
   a) Legacy B5 path (main.py): register_task() + start_scheduler() — GAP: missing schedule_job() for registered handlers
   b) S5c/S6 canonical path (system_schedules.py + reconciliation.py + AutomationSchedulerRuntime): automation_schedules table as source of truth + ScheduleReconciler + bootstrap_sla_scan_schedule() — already has the correct pattern

2. The G4/G5 gap is specifically in mechanism (a): the legacy handlers are registered but never scheduled for periodic execution via schedule_job().

3. The S5c/S6 mechanism (b) already has the correct pattern and should NOT be duplicated.

4. All feature flags default OFF by design (plan §15 rollback). The fix must be conditional on the same guard conditions.

5. The 15-minute interval (900 seconds) for the SLA overdue check is the authoritative cadence, defined in:
   - system_schedules.py: SLA_SCAN_INTERVAL_SECONDS = 900 (the legacy cron intent)
   - main.py: the original sla-overdue-checker cron before P6c retirement

6. The dual-scan guard in main.py (lines 413-438) is the critical coordination mechanism:
   - When AUTOMATION_LEGACY_SLA_CHECKER_ENABLED=True AND AUTOMATION_SLA_SCAN_ENABLED=False:
     → legacy checker registered, P6b scan disabled, legacy scheduler_job should fire
   - When AUTOMATION_SLA_SCAN_ENABLED=True (any value):
     → legacy checker registration SKIPPED (guard), only P6b system SLA scan active
   - When both flags False: neither mechanism active (scheduler inert)

7. The fix must add schedule_job() calls in main.py ONLY, gated by the dual-scan guard conditions,
   using the existing schedule_job() building block from backend/core/scheduler.py,
   with 15 min (900 s) interval matching the legacy cron intent and SLA_SCAN_INTERVAL_SECONDS.

The project can return to product development after this reconciliation, with the G4/G5 gap
formally identified and the minimal fixes documented. No new scheduler mechanisms should be created.