# Stream A Phase A2 — Retry Policy Audit

**Date:** 2026-07-29  
**Branch:** `epic3-stream-a-lifecycle-hardening`  
**Scope:** Event Backbone + Accounting + SystemJob + AI Providers + Processing Pipeline

---

## 1. Magic Numbers — Complete Inventory

Every hardcoded constant that governs retry behaviour, found across the codebase:

| # | Location | Value | Semantics |
|---|----------|-------|-----------|
| 1 | `backend/main.py:64` | `poll_interval=1.0` | Publisher poll interval (seconds) |
| 2 | `backend/main.py:65` | `batch_size=50` | Pending events per poll |
| 3 | `backend/main.py:66` | `max_retries=3` | Max failed attempts before dead-letter |
| 4 | `backend/main.py:67` | `backoff_base=1.0` | Exponential backoff base (1s→2s→4s) |
| 5 | `event_publisher.py:49-52` | `poll_interval=1.0, batch_size=50, max_retries=3, backoff_base=1.0` | Duplicate defaults in `__init__` |
| 6 | `event_publisher.py:115` | `time < 10` | Drain timeout on shutdown (seconds) |
| 7 | `event_publisher.py:116-117` | `sleep(0.1)` | Drain polling interval |
| 8 | `outbox_repository.py:157` | `max_retries=3` | `mark_failed()` default |
| 9 | `outbox_repository.py:191` | `max_retries=3, limit=100` | `fetch_failed()` defaults |
| 10 | `outbox_repository.py:229` | `limit=100` | `fetch_dead()` default |
| 11 | `admin_events.py:26` | `limit=100` (max 500) | Dead event listing |
| 12 | `retry_policy.py:13` | `max_attempts=5` | Accounting max attempts before DLQ |
| 13 | `retry_policy.py:14` | `initial_backoff_sec=10.0` | Accounting backoff start |
| 14 | `retry_policy.py:15` | `backoff_multiplier=2.0` | Accounting backoff multiplier |
| 15 | `retry_policy.py:16` | `max_backoff_sec=1800.0` | Accounting backoff ceiling (30 min) |
| 16 | `system_job.py:27` | `max_retries=3` | DB column default |
| 17 | `system_job.py:26` | `retry_count=0` | DB column default |
| 18 | `system_job_service.py:31` | `max_retries=3` | `create_job()` default |
| 19 | `openai_provider.py:19` | `MAX_RETRIES=1` | OpenAI retry count (2 total attempts) |
| 20 | `deepseek.py:21` | `MAX_RETRIES=2` | DeepSeek retry count (3 total attempts) |
| 21 | `deepseek.py:22` | `CIRCUIT_BREAKER_THRESHOLD=5` | Consecutive failures before open |
| 22 | `deepseek.py:23` | `CIRCUIT_BREAKER_TIMEOUT=60` | Circuit breaker cooldown (seconds) |
| 23 | `job_scheduler.py:15,23,31` | `limit=50` | Worker poll batch size |
| 24 | `dead_letter.py:30` | `limit=100` | DLQ event listing |

**Total: 24 hardcoded values across 11 files. Zero are sourced from `backend/config.py`.**

---

## 2. Duplication — Event Backbone vs Accounting

### 2.1 Retry Limit Duplication

Both systems maintain their own copy of "how many times do we retry" — with different values:

| Concept | Event Backbone | Accounting |
|---------|---------------|------------|
| **Max attempts/retries** | `max_retries=3` | `max_attempts=5` |
| **Semantics** | `attempts >= max_retries` → dead (3 failures = dead) | `attempt_count >= max_attempts` → DLQ (5 failures = DLQ) |
| **Naming** | `max_retries` | `max_attempts` |

### 2.2 Backoff Policy Duplication

| Parameter | Event Backbone | Accounting |
|-----------|---------------|------------|
| **Base delay** | `backoff_base=1.0` sec | `initial_backoff_sec=10.0` sec |
| **Multiplier** | `2.0` (hardcoded in expression) | `2.0` (in retry_policy.py) |
| **Max backoff** | No ceiling | `max_backoff_sec=1800.0` (30 min) |
| **Formula** | `base * (2 ** (attempts-1))` | `initial * (multiplier ** count)` |

### 2.3 Dead Letter Queue Duplication

| Aspect | Event Backbone (`event_outbox`) | Accounting (`accounting_event`) |
|--------|-------------------------------|--------------------------------|
| **DLQ mechanism** | SQL `CASE WHEN attempts+1 >= max_retries THEN 'dead'` | `send_to_dlq()` sets `processing_state='failed'`, `next_retry_at=NULL` |
| **DLQ detection** | `status = 'dead'` in `fetch_dead()` | `processing_state='failed' AND next_retry_at IS NULL` |
| **Manual retry** | `POST /admin/events/{id}/retry` → `repo.retry()` | `reprocess_manually()` → `transition_state(NEW)` |
| **Attempts reset** | `retry()` resets `attempts=0, last_error=NULL` | `reprocess_manually()` calls `transition_state` — does NOT reset `attempt_count` |

### 2.4 Duplicated but Different Repositories

Both Event Backbone and Accounting use separate database tables, separate repositories, separate connection pools, and separate state management:

- Event Backbone: `OutboxRepository` (psycopg2 sync) + `ConsumerStateRepository` (psycopg2 sync)
- Accounting: Direct `asyncpg` via `get_pool()`, `transition_state()`, `mark_failed()`

### 2.5 Shared Retry Pattern (Positive)

Both systems follow `status: pending → failed → retry → dead` — structurally consistent even though parameterised differently.

---

## 3. Implementation Inconsistencies

### INC-1: `config.py` has zero retry settings

Not a single retry-related value is configurable via environment variables. All 24 magic numbers must be changed in source code.

### INC-2: `DEFAULT_RETRY` imported but never consumed by workers

`recognition_worker.py` imports `DEFAULT_RETRY` from `retry_policy.py` (line 15) but **never uses it**. The worker calls `mark_failed(event_id, str(e))` directly without:
- Checking `should_dlq()`
- Computing `get_next_retry_at()`
- Setting `next_retry_at` on failure (it leaves it as `datetime.now()` in `transition_state()`)

The `DEFAULT_RETRY` policy exists in theory but is **orphaned** — no worker calls it.

### INC-3: `poll_retry()` ignores `next_retry_at` semantics

`job_scheduler.py:poll_retry()` calls `get_next_batch(ProcessingState.FAILED, ...)` which correctly filters `next_retry_at <= now()`, but then `poll_retry` immediately transitions to `NEW` without applying any backoff delay. In theory, the `next_retry_at` check delays retry; in practice, the `get_next_batch` SQL already handles it, but the policy is never referenced.

### INC-4: `transition_state` sets `next_retry_at=now()` on FAILED

```python
# event_dispatcher.py:59-66
await conn.execute(
    """UPDATE accounting.accounting_event SET
        processing_state = $2, last_error = $3, attempt_count = $4,
        next_retry_at = $5, updated_at = $6
       WHERE id = $1 AND is_current = true""",
    event_id, new_state.value, error, attempt + 1,
    now, now  # <-- next_retry_at = now(), NOT computed by RetryPolicy
)
```

This means FAILED events are immediately eligible for retry by `poll_retry()` (since `now() <= now()` is always true). The `RetryPolicy.get_next_retry_at()` is never called.

### INC-5: Backoff bases differ by 10x

Event Backbone starts backoff at **1 second**; Accounting at **10 seconds**. These are different subsystems with different latency characteristics, but a 10x gap with no documented rationale suggests accidental divergence.

### INC-6: SystemJob has no backoff at all

`SystemJobRepository.increment_retry()` immediately sets status back to `pending` — no delay, no exponential backoff. If a transient failure recurs, the job spins tight.

### INC-7: AI provider retries use different pattern

AI providers (`openai_provider.py`, `deepseek.py`) use `MAX_RETRIES` as a module-level constant (not parameterised), with inline `2 ** attempt` backoff. This is a completely separate retry pattern from everything else — no shared code, no shared config.

### INC-8: `outbox_repository.fetch_failed` limit differs from `fetch_pending`

`fetch_failed` defaults to `limit=100`, while the publisher passes `limit=self._batch_size=50`. The `fetch_failed` path can process twice as many retries as initial deliveries in a single poll.

### INC-9: Drain timeout not configurable

`event_publisher.py:115` uses hardcoded `time < 10` — if events take longer than 10 seconds to drain on shutdown, they are abandoned without configurability.

### INC-10: Accounting DLQ `reprocess_manually` doesn't reset attempt_count

Unlike Event Backbone's `retry()` which resets `attempts=0`, the Accounting `reprocess_manually()` transitions to `NEW` and clears the decision but does **not** reset `attempt_count`. A previously-failed event retried via the DLQ admin may immediately fail again if `attempt_count` is near `max_attempts`.

---

## 4. Retry Configuration Map

```
┌─────────────────────────────────────────────────────────────────────────┐
│                          RETRY CONFIGURATION MAP                         │
├──────────────────┬──────────┬──────────────┬──────────────┬─────────────┤
│ SYSTEM           │ MAX RETRY│ BACKOFF BASE │ BACKOFF MAX  │ DLQ SUPPORT │
├──────────────────┼──────────┼──────────────┼──────────────┼─────────────┤
│ Event Backbone   │ 3        │ 1.0s         │ none         │ Yes (dead)  │
│ Accounting Orch. │ 5        │ 10.0s        │ 1800s (30m)  │ Yes (DLQ)   │
│ SystemJob        │ 3        │ none         │ none         │ No (failed) │
│ OpenAI Provider  │ 1        │ 2^attempt    │ none         │ No          │
│ DeepSeek Prov.   │ 2        │ 2^attempt    │ none         │ No (CB)     │
│ Pipeline/OCR     │ none     │ none         │ none         │ No          │
├──────────────────┼──────────┼──────────────┼──────────────┼─────────────┤
│ CONFIG SOURCE    │ hardcode │ hardcode     │ hardcode     │ per system  │
│ ENV OVERRIDE     │ none     │ none         │ none         │ n/a         │
└──────────────────┴──────────┴──────────────┴──────────────┴─────────────┘
```

**Key for column meanings:**
- **MAX RETRY**: Maximum failed attempts/retries before the item is considered dead.
- **BACKOFF BASE**: Initial backoff delay or base constant for exponential backoff.
- **BACKOFF MAX**: Ceiling for calculated backoff delay.
- **DLQ SUPPORT**: Whether unretryable items are moved to a dedicated dead-letter queue/list.

### Event Backbone Detail

```
Status flow: pending → failed → dead
Backoff:      1s → 2s → 4s  (base=1.0, multiplier=2.0, ceiling=none)
Max retries:  3
Shutdown:     drain with 10s timeout, 0.1s poll interval
Files:        event_publisher.py + outbox_repository.py
```

### Accounting Orchestrator Detail

```
Status flow: NEW → FAILED → FAILED (next_retry_at=NULL) = DLQ
Backoff:     10s → 20s → 40s → ... → 1800s cap
Max attempts: 5
Files:        retry_policy.py, event_dispatcher.py, dead_letter.py, job_scheduler.py
Workers:      recognition_worker.py, decision_worker.py (workers don't use RetryPolicy!)
```

### SystemJob Detail

```
Retry:       immediate (no backoff), retry_count incremented
Max retries: 3
DLQ:         no — status='failed', no dead queue
Files:       system_job.py, system_job_service.py, system_job_repository.py
```

---

## 5. Minimal Implementation Plan (≤10 fixes)

### Fix 1: Add retry settings to `backend/config.py`
- Add `EVENT_PUBLISHER_MAX_RETRIES`, `EVENT_PUBLISHER_BACKOFF_BASE`, `EVENT_PUBLISHER_POLL_INTERVAL`, `EVENT_PUBLISHER_DRAIN_TIMEOUT`
- Add `ACCOUNTING_RETRY_MAX_ATTEMPTS`, `ACCOUNTING_RETRY_INITIAL_BACKOFF`, `ACCOUNTING_RETRY_MAX_BACKOFF`
- Dead-simple migration: no config server needed, just `.env` defaults matching current hardcoded values

### Fix 2: Wire `EventPublisher` parameters from `settings`
- In `main.py:62-68`, replace hardcoded values with `settings.EVENT_PUBLISHER_*`
- Existing behaviour preserved via identical default values

### Fix 3: Wire `RetryPolicy` defaults from `settings`
- In `retry_policy.py`, read `DEFAULT_RETRY` from `settings` instead of hardcoded `5, 10.0, 2.0, 1800.0`
- `DEFAULT_RETRY` stays as a module-level singleton — just sourced from config

### Fix 4: Fix `transition_state` to actually use `RetryPolicy.get_next_retry_at()`
- In `event_dispatcher.py:54-66`, replace `next_retry_at = now` with `next_retry_at = DEFAULT_RETRY.get_next_retry_at(attempt_count)`
- This is the one-line fix that makes the orphaned `DEFAULT_RETRY` policy actually govern retry timing

### Fix 5: Remove unused import of `DEFAULT_RETRY` in `recognition_worker.py`
- `recognition_worker.py:15` imports `DEFAULT_RETRY` but never uses it
- Clean up or document why it's there (e.g. for future use by `mark_failed`)

### Fix 6: Add `attempt_count` reset in Accounting `reprocess_manually()`
- `dead_letter.py:47-52` — after `transition_state(event_id, ProcessingState.NEW)`, add `attempt_count = 0` reset
- Parity with Event Backbone's `outbox_repository.retry()` which already resets attempts

### Fix 7: Align `outbox_repository.fetch_failed` default limit with publisher batch_size
- Change `fetch_failed(limit=100)` to `fetch_failed(limit=50)` to match `fetch_pending` and avoid disproportionate retry volume
- Or: add separate `retry_batch_size` config setting

### Fix 8: Document the 10x backoff gap rationale
- Add a comment in `retry_policy.py` or `event_publisher.py` explaining why Accounting backoff starts at 10s vs Event Backbone's 1s
- Even if the answer is "these are independent subsystems with different SLAs", document it

### Fix 9: Add optional backoff to `SystemJobRepository.increment_retry()`
- After incrementing retry_count and setting status='pending', add `scheduled_at = now + 2^retry_count seconds` so the next poll respects a backoff window
- Minimal change: one `timedelta` addition in the UPDATE statement

### Fix 10: Remove duplicate default values between `main.py` and `EventPublisher.__init__`
- `main.py:62-68` passes explicit kwargs that match `EventPublisher.__init__` defaults exactly
- Either: remove explicit kwargs from `main.py` (relying on `__init__` defaults), or: remove `__init__` defaults (requiring explicit kwargs). Prefer the former — single source of default.

---

## 6. Summary

| Metric | Count |
|--------|-------|
| Magic numbers found | 24 across 11 files |
| Duplication points | 4 (retry limit, backoff, DLQ, repository) |
| Inconsistencies | 10 |
| Zero-config values | 24/24 (none sourced from config.py) |
| Proposed fixes | 10 (≤10, all non-architectural) |
