# B02-P1 Phase 4 / P4-05.2A — Execution Safety Discovery Report

**Date:** 2026-11-19  
**Baseline Commit:** `faabf30fe6fead08088f83ba971ba4d154b3e109` (master)  
**Parent Commit:** `5b1909dd6fe5c51f5750b4c11441f2f84dca3550`  
**Dirty Porcelain:** 142  
**Staged:** 0  
**Stash@{0}:** `4423c3122c2bab379320bbda2bbef3e6f0d3e0fa` (preserved)  
**Report Path:** `.gemini/antigravity-cli/brain/B02_P1_PHASE4_P4_05_2A_EXECUTION_SAFETY_DISCOVERY.md`

---

## A. Accepted Baseline Verification

```bash
$ git branch --show-current && git rev-parse HEAD HEAD^
master
faabf30fe6fead08088f83ba971ba4d154b3e109
5b1909dd6fe5c51f5750b4c11441f2f84dca3550
```

- **Branch:** `master` ✓
- **HEAD:** `faabf30fe6fead08088f83ba971ba4d154b3e109` ✓
- **Parent:** `5b1909dd6fe5c51f5750b4c11441f2f84dca3550` ✓
- **Dirty porcelain entries:** 142 ✓
- **Staged paths:** 0 ✓
- **stash@{0}:** `4423c3122c2bab379320bbda2bbef3e6f0d3e0fa` ✓ (reflog preserved)

**Verification:** Baseline matches authorized state exactly. No Git modifications performed.

---

## B. Previous DevOps Preflight Evidence (Historical Snapshot)

*Snapshot timestamp: 2026-11-19 13:38:54+03:00 — from `/tmp/p4052-db-preflight.json`*

| Metric | Value |
|--------|-------|
| Authorized staging PostgreSQL | Confirmed: PID 89917, socket `/tmp/hermes-p03-pg-GedB/sock`, port 55450, data dir `/tmp/hermes-p03-pg-GedB/data`, DB `realtoros_mig` |
| Eligible recognition events | 0 |
| Eligible decision events | 0 |
| Due retries (`next_retry_at <= now`) | 0 |
| Future retries (`next_retry_at > now`) | 0 |
| Stale leases (updated_at < now - 300s) | 0 |
| Active leases with future expiry | 0 |
| Historical pending events (pre-cutoff) | 386 — excluded by cutoff |
| Post-cutoff done (included/excluded/review) | 1245 / 223 / 34 |
| DLQ current (`failed` + `next_retry_at IS NULL`) | 120 — preserved |
| Retry exhausted (`attempt_count >= 5`) | 120 |
| DB writes / row-locks / synthetic submissions | 0 / 0 / 0 |

**Note:** This snapshot is a historical record. Current database state may differ; revalidation is required before any canary execution.

---

## C. Worker Entrypoint Analysis

### C.1 Supported Worker Entrypoint

**Documented production entrypoint:** `uvicorn backend.main:app --host 0.0.0.0 --port 8090`  
**Source:** `README.md:139–144`

**FastAPI lifespan hook:** `backend/main.py:839–843` (the `lifespan` async context manager)

**Accounting subsystem startup:** `backend/main.py:725–747`

```python
# backend/main.py:725–747
app.state.accounting_supervisor = None
if settings.ACCOUNTING_WORKERS_ENABLED:
    try:
        settings.validate_accounting_worker_config()
        from backend.accounting.orchestrator.db import get_worker_pool
        from backend.accounting.orchestrator.supervisor import WorkerSupervisor

        await get_worker_pool()  # probe/warm up dedicated worker pool
        supervisor = WorkerSupervisor(settings)
        app.state.accounting_supervisor = supervisor
        await supervisor.start()
    except Exception as e:
        logger.error("accounting_workers_start_failed", error=str(e))
        raise
else:
    logger.info("accounting_workers_disabled")
```

**WorkerSupervisor.start():** `backend/accounting/orchestrator/supervisor.py:226–246`

```python
async def start(self) -> None:
    if self._started:
        return
    self.stop_event.clear()
    self._tasks = [
        asyncio.create_task(loop.run(self.stop_event), name=f"accounting_worker_{name}")
        for name, loop in self.loops.items()
    ]
    self._started = True
    self._stopped = False
```

**Four independent polling loops** created at `supervisor.py:183–235`:
- `recognition` — `poll_recognition` → `claim_recognition_batch` → `recognition_worker.process`
- `decision` — `poll_decision` → `claim_decision_batch` → `decision_worker.process`
- `retry` — `poll_retry` → `claim_retry_batch`
- `stale_leases` — `poll_stale_leases` → `reclaim_stale_leases`

Each loop runs continuously with configurable poll interval and optional backlog drain.

### C.2 Standalone Worker CLI — **NOT FOUND**

- No `__main__` blocks in any `backend/accounting/orchestrator/` modules
- No CLI dispatch in `supervisor.py`, `event_dispatcher.py`, `job_scheduler.py`, or workers
- `job_scheduler.py:3–9` explicitly: "Callable functions only. Background loops and supervisor belong to Phase 2C."
- Tests instantiate `WorkerSupervisor` directly with disposable DSN (`test_accounting_worker_lifecycle.py:454–480`)

**Conclusion:** No supported standalone worker CLI exists. The only documented entrypoint launches the full FastAPI application with HTTP on `0.0.0.0`, executing DB health check, knowledge repositories, and other bootstrap before accounting workers.

### C.3 Concurrency & Batch Limits — Configuration vs. Enforcement

| Limit | Config Key | Default | Max Allowed | Enforcement |
|-------|------------|---------|-------------|-------------|
| Worker concurrency (process) | Topology validation | 1 | 1 | `config.py:246–284` rejects `WEB_CONCURRENCY>1`, `UVICORN_WORKERS>1`, `--workers N` |
| Batch size (per claim) | `ACCOUNTING_WORKERS_BATCH_SIZE` | 50 | 500 | `config.py:128–129,176–182` — **not enforced at runtime** |
| Worker pool size | `ACCOUNTING_WORKERS_DB_POOL_MAX_SIZE` | 10 | 50 | `config.py:208–214` validator allows up to 50 |
| Recognition worker pool | Shared pool `backend/accounting/db/pool.py` | 10 | 10 | Separate from dedicated worker pool |

**Critical findings:**
- Topology validation only checks env vars / CLI args for multi-worker *process* configuration. Does **not** enforce single worker instance across containers/Pods.
- Batch size default 50 (configurable to 500) — far above authorized canary max of 15.
- Continuous polling with backlog drain (`supervisor.py:95–122`) means a single poll limit does not bound total events processed.
- Recognition worker uses **shared pool** (`backend/accounting/db/pool.py`) with its own `max_size=10`, not the dedicated worker pool.

### C.4 Graceful Shutdown

**WorkerSupervisor.stop():** `backend/accounting/orchestrator/supervisor.py:248–276`
- Sets `stop_event`, awaits tasks with configurable timeout (default 10s from `ACCOUNTING_WORKERS_SHUTDOWN_TIMEOUT_SEC`)
- Cancels pending tasks on timeout
- Calls `release_worker_pool()` unconditionally
- Records shutdown duration metric

**Test coverage:** `test_accounting_worker_lifecycle.py:451–491` covers idle shutdown and timeout cancellation.

---

## D. Historical Cutoff Implementation Analysis

### D.1 Exact Implementation

**Cutoff timestamp:** `'2026-11-14 00:00:00+00'` (hardcoded constant)

**Applied in all claim queries:**
- Recognition claim: `event_dispatcher.py:212–214`
- Decision claim: `event_dispatcher.py:248–250`
- Retry claim: `event_dispatcher.py:286–288`
- Stale lease reclaim: `event_dispatcher.py:330–332`
- Backlog probe (health snapshot): `supervisor.py:338–352`

**Example (recognition claim):**
```sql
-- backend/accounting/orchestrator/event_dispatcher.py:208–225
WITH claimable AS (
    SELECT id, event_date
    FROM accounting.accounting_event
    WHERE processing_state = 'new'
      AND is_current = true
      AND created_at >= '2026-11-14 00:00:00+00'  -- HARDCODED CUTOFF
    ORDER BY created_at ASC
    LIMIT $1
    FOR UPDATE SKIP LOCKED
)
UPDATE accounting.accounting_event e
SET processing_state = 'recognizing', version = e.version + 1, updated_at = statement_timestamp()
FROM claimable c
WHERE e.id = c.id AND e.event_date = c.event_date
RETURNING e.id, e.company_id, e.event_type, e.version, e.event_date;
```

### D.2 Scope & Limitations

| Aspect | Status |
|--------|--------|
| Applied to all claim types | ✓ (recognition, decision, retry, stale) |
| Applied to health/backlog probe | ✓ (`supervisor.py:338–352`) |
| Applied to DLQ query | ⚠ `dead_letter.py:37–39` — **NO cutoff filter** on `get_dlq_events` |
| Applied to manual DLQ reprocess | ⚠ `dead_letter.py:47–57` — uses `transition_state` without cutoff |
| Configuration parameter | ✗ Hardcoded constant — not configurable |
| Race condition: new eligible rows after startup | ⚠ **No protection** — newly inserted events with `created_at >= cutoff` become immediately eligible |

**DLQ query (no cutoff):**
```python
# backend/accounting/orchestrator/dead_letter.py:34–43
rows = await conn.fetch("""
    SELECT id, company_id, event_type, last_error, attempt_count, created_at
    FROM accounting.accounting_event
    WHERE processing_state = 'failed'
      AND is_current = true
      AND next_retry_at IS NULL
    ORDER BY updated_at DESC
    LIMIT $1
""", limit)
```

### D.3 Classification

The cutoff is **C. A query-specific condition** — a hardcoded WHERE clause in claim queries. It is:
- Not a global processing safeguard (no enforcement at transaction/trigger level)
- Not a test-specific restriction (exists in production code)
- Not merely a snapshot observation (actively filters claims)

**Race condition:** A synthetic event inserted after worker startup with `created_at >= '2026-11-14'` would be immediately claimable. No existing mechanism restricts processing to a specific canary batch, company, or event identity.

---

## E. Synthetic Event Creation Discovery

### E.1 Supported Creation Paths

| Path | Function | File | Purpose |
|------|----------|------|---------|
| Bank import | `import_file()` | `backend/imports/bank/__init__.py:318–325` | CSV/statement import → events |
| Document bridge | `promote_document_to_event()` | `backend/accounting/services/document_event_bridge.py:190–446` | OCR document → accounting event |
| Deal accounting | `DealAccountingService.process()` | `backend/services/deal_accounting/service.py:98–...` | Deal intent → accounting events |
| Test fixtures | `_insert_event()` | `test_accounting_worker_lifecycle.py:101–175` | Disposable test events |

### E.2 Bank Import — `import_file()`

**Documentation:** `docs/accounting/integration/bank_import.md:19–30`
```python
await import_file(filename, content, company_id, confirm=True)
```

**Implementation:** `backend/imports/bank/__init__.py:318–412`
- Normalizes rows (amount, currency, direction)
- Computes deterministic **fingerprint**: `sha256(f"{amount:.2f}|{direction}|{date}|{description}|{counterparty}|{external_id}")`
- Deduplicates against existing fingerprints (`dedup()` at line 270–282)
- Creates batch + events with `processing_state='new'`
- **Not a synthetic/dry-run contract** — creates real inflow/outflow events mapped to SALE/PURCHASE
- Even `confirm=False` hits DB for dedup SELECT

### E.3 Document Bridge — `promote_document_to_event()`

**File:** `backend/accounting/services/document_event_bridge.py:190–446`

**Atomic transaction inserts:**
1. `accounting.accounting_batch`
2. `accounting.accounting_event` — with deterministic `event_fingerprint` (line 318–319):
   ```python
   fingerprint_raw = f"{company_id}:{event_type}:{amount}:{event_date.isoformat()}:{document_id}"
   event_fingerprint = hashlib.sha256(fingerprint_raw.encode("utf-8")).hexdigest()
   ```
3. `accounting.recognition_snapshot`
4. `accounting.event_document` (role='primary') — enforces `uq_ed_primary_doc`

**Idempotency check (line 235–250):** SELECTs existing primary link for document_id
**Unique constraint protection (line 432–438):** Catches `UniqueViolationError` on concurrent primary insert

**Not synthetic-safe:** Requires real `document_intake` row, real classification, confidence gating, amount/date extraction. Creates real financial events.

### E.4 Deal Accounting Service

**File:** `backend/services/deal_accounting/service.py`

Uses `pg_advisory_xact_lock` for serialization (`service.py:225`):
```sql
SELECT pg_advisory_xact_lock(hashtext(:key))
```

**Idempotency test:** `test_deal_accounting.py:276–319` — repeated identical payload returns `is_idempotent=True`, same `event_ids` and `batch_id`. Database verification confirms 0 new rows.

**Not staging submission API** — requires full deal/organization/company context.

### E.5 Test Fixtures — **NOT Staging-Safe**

`test_accounting_worker_lifecycle.py:101–175`:
- Requires disposable DSN (`REALTOROS_DISPOSABLE_DSN`)
- Creates new UUIDs, fingerprints, source_ids on each call
- **Repeated call ≠ duplicate same identity** — generates new event every time
- Cleanup deletes test batch (not suitable for canary verification)

---

## F. Duplicate / Idempotency Discovery

### F.1 Identity Keys

| Level | Key | Enforcement |
|-------|-----|-------------|
| Event fingerprint | `company_id + event_fingerprint + is_current` | Per-partition unique index `uq_event_fingerprint_YYYY_MM` (`migrations/028_accounting_indexes.py:121–122`) |
| Event source | `source_system + source_type + source_id + event_type + is_current` | Per-partition unique index `uq_event_source_active_YYYY_MM` (`migrations/028:122–123`) |
| Document primary link | `document_id + role='primary'` | Partial unique index `uq_ed_primary_doc` (`migrations/067_primary_event_document_unique.py:29`) |
| Decision version | `event_id + decision_version` | Primary key on `accounting_decision` |

**Fingerprint computation:** `backend/imports/bank/__init__.py:264–267` / `document_event_bridge.py:318–319`

### F.2 Duplicate Detection Points

1. **Bank import dedup** (`imports/bank/__init__.py:270–282`): In-memory set against provided/existing fingerprints — **NOT transactional**, no `ON CONFLICT`
2. **Document bridge primary link** (`document_event_bridge.py:432–438`): Catches `UniqueViolationError` on `uq_ed_primary_doc` — **transactional, concurrent-safe**
3. **Deal accounting** (`service.py:457–465`): `_find_existing` checks `source_id` + `company_id` before insert — uses advisory lock for serialization

### F.3 Decision Creation & Fencing

**Worker path (fenced):** `decision_worker.py:36–57` → `recalculate()` with `expected_version` → `LeaseHeartbeat` → version check on UPDATE (`replay/service.py:156–175`)

```python
# replay/service.py:156–175
if expected_version is not None:
    res = await conn.execute("""
        UPDATE accounting.accounting_event SET
            current_decision_id = $2, decision_state = $3,
            processing_state = 'done', version = version + 1, updated_at = statement_timestamp()
        WHERE id = $1 AND version = $4 AND is_current = true AND processing_state = 'deciding'
    """, event_id, new_decision_id, decision_state, expected_version)
    if res == "UPDATE 0":
        raise StaleLeaseError(...)
```

**Replay path (unfenced by default):** `recalculate()` called without `expected_version` → **creates new decision version**, supersedes old (`replay/service.py:118–140`)

**Critical finding:** Duplicate submission through worker path is protected by version fence. Replay/unfenced path **intentionally creates new decision version** — not idempotent.

### F.4 Test Coverage

| Test | File | What it proves |
|------|------|----------------|
| `test_scenario_02_exact_request_idempotency` | `test_deal_accounting.py:276–319` | Deal accounting: identical payload → same events, 0 new rows |
| `test_scenario_07_duplicate_promotion_is_idempotent` | `test_document_to_accounting_e2e.py:245–261` | Document bridge: re-promote → `already_processed`, same event_id |
| `test_scenario_08_database_constraint_blocks_duplicate_primary` | `test_document_to_accounting_e2e.py:264–292` | `uq_ed_primary_doc` blocks concurrent primary link |
| `test_concurrent_recognition_claiming_exclusivity` | `test_concurrent_worker_claiming.py:155–194` | `FOR UPDATE SKIP LOCKED` exclusivity |
| `test_stale_worker_completion_rejected_by_fencing` | `test_concurrent_worker_claiming.py:328–366` | Version fence rejects stale worker |
| `test_duplicate_event_skipped` | `test_stream3_event_backbone.py:471` | Event backbone dedup |

**Missing:** No test proves end-to-end canary duplicate submission (worker claim → decision → duplicate submit → no second decision) with synthetic isolation.

---

## G. Transaction & Database Integrity Analysis

### G.1 Transaction Boundaries

| Operation | Transaction | Isolation |
|-----------|-------------|-----------|
| `claim_recognition_batch` | Single UPDATE with CTE | `READ COMMITTED` (asyncpg default) |
| `claim_decision_batch` | Single UPDATE with CTE | `READ COMMITTED` |
| `claim_retry_batch` | Single UPDATE with CTE | `READ COMMITTED` |
| `reclaim_stale_leases` | Single UPDATE with CTE | `READ COMMITTED` |
| `complete_recognition` | Single UPDATE with version check | `READ COMMITTED` |
| `mark_failed_with_fence` | Single UPDATE with version check | `READ COMMITTED` |
| `transition_state` | Single UPDATE | `READ COMMITTED` |
| `recalculate` (replay) | Explicit `async with conn.transaction()` | `REPEATABLE READ` (set in test) |
| Document bridge promote | Explicit transaction (lines 311–414) | `READ COMMITTED` |
| Deal accounting process | Explicit transaction via `pg_advisory_xact_lock` | `READ COMMITTED` |

### G.2 Version Fencing

All worker transitions use optimistic locking via `version` column:
- Claim increments `version`
- Completion/transition validates `version = expected_version`
- Stale lease reclaim increments `version` (invalidates worker's fence)
- Replay with `expected_version` validates same

**No `SELECT FOR UPDATE` on event row during processing** — only at claim time. Worker holds lease via `updated_at` timestamp, not row lock.

### G.3 External Side Effects

| Path | External Effects |
|------|------------------|
| Bank import | None (internal DB only) |
| Document bridge | Updates `public.document_intake.pipeline_stage` (line 407–414) — **cross-schema write** |
| Deal accounting | Internal DB only |
| Replay | Internal DB only |
| Worker processing | Metrics emission (Prometheus), logging only |

**Cross-schema write:** `document_event_bridge.py:407–414` updates `public.document_intake` — may have downstream consumers.

---

## H. Safe Canary Execution Design

### H.1 Required Mechanisms (Existing vs Missing)

| Requirement | Existing Support | Gap |
|-------------|------------------|-----|
| Single worker process | Topology validation (env/CLI only) | No process singleton enforcement |
| No historical event processing | Hardcoded cutoff in claim queries | Not configurable; new post-cutoff rows eligible |
| One synthetic event | Document bridge / deal accounting | Require real context; no synthetic marker |
| Process through real pipeline | Worker loops exist | No canary-scoped claim filter |
| One decision verification | Decision worker + replay | No isolated verification API |
| Duplicate/idempotency test | Deal accounting proves idempotency | No worker-path duplicate test with synthetic event |
| Graceful shutdown | `WorkerSupervisor.stop()` | Tested in integration tests |
| No external side effects | Mostly internal | Document bridge writes `public.document_intake` |

### H.2 Minimal Future Design (Requires Implementation Changes)

**If authorized, minimum changes needed:**

1. **Canary claim filter** — Add optional `canary_batch_id` / `canary_company_id` parameter to claim functions, filter in CTE WHERE clause
2. **Synthetic event marker** — Add `is_synthetic` boolean column to `accounting_event` (migration) or use dedicated `source_type='canary'`
3. **Standalone worker entrypoint** — New CLI module: `python -m backend.accounting.orchestrator.run_worker --once --canary-batch-id=...`
4. **Configurable cutoff** — Move hardcoded `'2026-11-14'` to `Settings.ACCOUNTING_EVENT_CUTOFF`
5. **Batch size enforcement** — Add `max_total_events` to supervisor, stop after N
6. **Idempotency verification API** — Endpoint or function to verify decision exists for event_fingerprint

**Without changes (current code): UNSAFE** — Cannot guarantee synthetic-only processing.

### H.3 Exact Execution Sequence (With Required Changes)

```bash
# 1. Explicit staging DSN (validated pre-connection)
export DATABASE_URL="postgresql+asyncpg://postgres@/realtoros_mig?host=/tmp/hermes-p03-pg-GedB/sock&port=55450"
export DATABASE_SYNC_URL="postgresql://postgres@/realtoros_mig?host=/tmp/hermes-p03-pg-GedB/sock&port=55450"
export ACCOUNTING_WORKERS_ENABLED=True
export ACCOUNTING_WORKERS_BATCH_SIZE=1
export ACCOUNTING_WORKERS_DB_POOL_MAX_SIZE=2
export ACCOUNTING_WORKERS_DRAIN_ENABLED=False
export ACCOUNTING_EVENT_CUTOFF="2026-11-14 00:00:00+00"

# 2. Create synthetic event via dedicated API (returns event_id, fingerprint)
CANARY_EVENT=$(python -m backend.accounting.orchestrator.create_canary \
    --company-id=... --amount=1000 --event-type=bank_inflow \
    --source-type=canary --canary-batch-id=canary-20261119-001)

# 3. Start exactly one worker with canary scope
python -m backend.accounting.orchestrator.run_worker \
    --canary-batch-id=canary-20261119-001 \
    --max-events=1 \
    --shutdown-on-idle

# 4. Verify decision
python -m backend.accounting.orchestrator.verify_decision \
    --event-id=$CANARY_EVENT --expect-included

# 5. Duplicate test — resubmit same fingerprint
python -m backend.accounting.orchestrator.create_canary \
    --fingerprint=$FINGERPRINT --verify-only

# 6. Graceful shutdown (worker exits after --max-events)
```

---

## I. Existing vs Missing Safety Controls

| Stop Condition | Existing Protection | Source | Missing |
|----------------|---------------------|--------|---------|
| Unrelated event becomes eligible | Cutoff excludes pre-2026-11-14 | `event_dispatcher.py:212–214` et al. | **New post-cutoff rows eligible**; no canary scope |
| Historical event claimed | Cutoff in claim CTE | Same as above | None for pre-cutoff |
| More than one worker starts | Topology validation (env/CLI) | `config.py:246–284` | **No process singleton**; no leader election |
| Synthetic marker absent | N/A | — | **No `is_synthetic` column or source_type** |
| Duplicate decision created | Version fence (worker path) | `replay/service.py:156–175` | **Replay path creates new version**; no duplicate detection at submit |
| Lease failure | `LeaseHeartbeat` + `StaleLeaseError` | `lease.py`, `workers/*.py` | Metrics only; no auto-stop |
| Unexpected DLQ growth | Metrics `dlq_events_routed_total` | `event_dispatcher.py:357–359` | No threshold alert / auto-stop |
| External side effect | N/A | — | **Document bridge writes `public.document_intake`** |
| Worker cannot shut down | `stop()` with timeout + cancel | `supervisor.py:248–276` | No SIGTERM handling in standalone mode |

---

## J. Exact Source References

| Area | File | Lines |
|------|------|-------|
| Worker entrypoint (FastAPI lifespan) | `backend/main.py` | 725–747, 839–843 |
| WorkerSupervisor start/stop | `backend/accounting/orchestrator/supervisor.py` | 226–276 |
| Four polling loops | `backend/accounting/orchestrator/supervisor.py` | 183–235 |
| Claim recognition batch | `backend/accounting/orchestrator/event_dispatcher.py` | 199–232 |
| Claim decision batch | `backend/accounting/orchestrator/event_dispatcher.py` | 235–268 |
| Claim retry batch | `backend/accounting/orchestrator/event_dispatcher.py` | 271–312 |
| Reclaim stale leases | `backend/accounting/orchestrator/event_dispatcher.py` | 315–360 |
| Cutoff constant | `backend/accounting/orchestrator/event_dispatcher.py` | 171, 180, 191, 203, 214, 239, 250, 275, 287, 320, 332, 392, 406 |
| Health backlog probe | `backend/accounting/orchestrator/supervisor.py` | 338–352 |
| Topology validation | `backend/config.py` | 246–284 |
| Batch size config | `backend/config.py` | 128–129, 176–182 |
| Worker pool config | `backend/config.py` | 208–214 |
| Document bridge promote | `backend/accounting/services/document_event_bridge.py` | 190–446 |
| Fingerprint computation | `backend/accounting/services/document_event_bridge.py` | 318–319 |
| Bank import | `backend/imports/bank/__init__.py` | 264–282, 318–412 |
| Deal accounting service | `backend/services/deal_accounting/service.py` | 98–..., 225, 457–465 |
| Recalculate (replay) | `backend/accounting/replay/service.py` | 35–209 |
| Version fence (decision) | `backend/accounting/replay/service.py` | 156–175 |
| Version fence (recognition) | `backend/accounting/orchestrator/event_dispatcher.py` | 361–390 |
| Lease heartbeat | `backend/accounting/orchestrator/lease.py` | 16–123 |
| Recognition worker | `backend/accounting/orchestrator/workers/recognition_worker.py` | 23–79 |
| Decision worker | `backend/accounting/orchestrator/workers/decision_worker.py` | 23–95 |
| DLQ query (no cutoff) | `backend/accounting/orchestrator/dead_letter.py` | 34–43 |
| DLQ manual reprocess | `backend/accounting/orchestrator/dead_letter.py` | 47–57 |
| Unique indexes (partitioned) | `backend/migrations/versions/028_accounting_indexes.py` | 118–123 |
| Primary document index | `backend/migrations/versions/067_primary_event_document_unique.py` | 29 |
| Idempotency tests | `backend/tests/integration/test_deal_accounting.py` | 276–319 |
| Duplicate promotion test | `backend/tests/integration/test_document_to_accounting_e2e.py` | 245–292 |
| Concurrent claiming tests | `backend/tests/integration/accounting/test_concurrent_worker_claiming.py` | 155–366 |
| Worker lifecycle tests | `backend/tests/integration/accounting/test_accounting_worker_lifecycle.py` | 409–717 |

---

## K. Required Changes (Separate Future Authorization)

| # | Change | Type | Risk | Regression Evidence |
|---|--------|------|------|---------------------|
| 1 | Add `is_synthetic` column or `source_type='canary'` to `accounting_event` | Migration (DDL) | Low — additive column | Existing partitioned indexes cover new column |
| 2 | Add optional `canary_batch_id` / `company_id` filter to all 4 claim functions | Code (event_dispatcher.py) | Low — additive WHERE | Existing tests verify claim behavior; add canary-specific test |
| 3 | Create standalone worker CLI module | New file | Medium — new entrypoint | Model after `WorkerSupervisor` tests; reuse `job_scheduler.py` callables |
| 4 | Move hardcoded cutoff to `Settings.ACCOUNTING_EVENT_CUTOFF` | Config + code | Low — single constant | No behavior change at same value |
| 5 | Add `max_total_events` limit to supervisor | Code (supervisor.py) | Low — counter + stop | Existing drain logic pattern |
| 6 | Add idempotency verification function | Code (new or replay) | Low — read-only | Reuses existing decision query |
| 7 | Document bridge: make `public.document_intake` update optional | Code (document_event_bridge.py) | Low — flag parameter | Existing callers unaffected |

**All changes are additive, non-breaking. No existing accounting business logic modified.**

---

## L. Final Recommendation

### Verdict: **BLOCKED — MINIMAL IMPLEMENTATION CHANGES REQUIRED**

**Reasoning:**

The current implementation provides **strong foundations** but **insufficient isolation** for a safe staging canary:

✅ **Affirmative evidence exists for:**
- Single-worker topology validation (env/CLI)
- Hardcoded historical cutoff excluding 386 legacy events
- Version-fenced decision creation (worker path)
- Per-partition unique indexes on event fingerprint + source
- Deal accounting idempotency at service layer (advisory lock + dedup)
- Document bridge concurrent-safe primary link (unique constraint)
- Graceful shutdown with bounded timeout
- Comprehensive integration test coverage for claiming, fencing, leases

❌ **Critical gaps preventing PASS:**
1. **No synthetic event isolation** — claim queries filter only by state/cutoff, not canary identity. Any post-cutoff event becomes eligible.
2. **No standalone worker entrypoint** — only full FastAPI app with HTTP exposure.
3. **Batch size not enforced** — default 50, max 500; continuous polling with drain.
4. **No `is_synthetic` marker** — cannot distinguish canary from real events at DB or query level.
5. **DLQ queries lack cutoff** — `get_dlq_events()` and manual reprocess bypass historical guard.
6. **Duplicate submission not tested end-to-end** through worker path with synthetic event.
7. **Cross-schema write** in document bridge (`public.document_intake`) — uncontrolled side effect.

**Path to PASS:** Implement changes K.1–K.7 (7 additive changes, estimated 2–3 focused slices). Each change is independently verifiable and non-breaking. With those changes, the exact execution sequence in H.3 becomes feasible and auditable.

---

## SHA-256 of This Report

```bash
sha256sum .gemini/antigravity-cli/brain/B02_P1_PHASE4_P4_05_2A_EXECUTION_SAFETY_DISCOVERY.md
```

---

**Final Verdict:** `BLOCKED — MINIMAL IMPLEMENTATION CHANGES REQUIRED`