# Stream A — Lifecycle Hardening: Architecture Discovery

```
Epic:              3 — Integration & Event Backbone
Stream:            A — Lifecycle Hardening
Status:            Architecture Discovery
Predecessor:       Stream D — Operational Readiness (92ff6c7)
Branch:            epic3-stream-a-lifecycle-hardening
```

---

## 1. Retry Semantics

### 1.1 EventPublisher (`backend/infrastructure/event_publisher.py`)

**Architecture**: Single background task polling `event_outbox` table. At-least-once delivery.

| Parameter | Default | Description |
|:----------|:--------|:------------|
| `max_retries` | 3 | Max attempts before dead letter |
| `backoff_base` | 1.0s | Base for exponential backoff |
| `poll_interval` | 1.0s | Poll cycle interval |
| `batch_size` | 50 | Events per poll cycle |

**Retry flow**:
```
_poll_once():
  1. fetch_pending(status='pending') → process
  2. fetch_failed(attempts < max_retries) → backoff → process
```

**Backoff formula**: `delay = backoff_base * 2^(attempts - 1)`
- Attempt 1: 1s, Attempt 2: 2s, Attempt 3: 4s (but after 3rd failure → dead, so max observed delay is 2s)
- During backoff, shutdown signal is respected — backoff is interruptible via `asyncio.wait_for(shield(stop_event), timeout=delay)`

**Graceful shutdown**:
- `stop()` sets `_stop_event` → main loop exits after current batch
- In-flight events stay in outbox (not `mark_published`) → re-picked on restart
- Drain timeout: 10s for in-flight completion, then force-exit
- **NO data loss** on shutdown

**Dead letter**: After 3rd failed attempt → status='dead', logged as `event_dead_letter` (ERROR level)

### 1.2 OutboxRepository (`backend/repositories/outbox_repository.py`)

**`mark_failed()`**:
```sql
UPDATE event_outbox
SET attempts = attempts + 1,
    last_error = %s,
    status = CASE
        WHEN attempts + 1 >= 3 THEN 'dead'
        ELSE 'failed'
    END
WHERE id = %s
```

**⚠️ BUG: Hardcoded dead-letter threshold** — The SQL `CASE` uses hardcoded `>= 3`, NOT the `max_retries` parameter from EventPublisher. Currently they match (both 3), but if EventPublisher is configured with `max_retries=5`, events would still go to `dead` after 3 failures. The divergence:
- `fetch_failed(max_retries=N)` correctly filters by parameterized `N`
- `mark_failed()` always uses `>= 3` for dead-letter transition

**Severity**: Medium. Coincidental alignment today, fragile for configuration changes.

### 1.3 BaseConsumer (`backend/infrastructure/consumer_base.py`)

**No consumer-side retry logic**. The consumer is stateless regarding retries:
1. Dedup check (`is_processed`) → skip if already done
2. Process (`_process()`)
3. On success → `mark_processed()`
4. On exception → return `ConsumerResult(success=False, retryable=True)`

The `EventPublisher` handles all retry orchestration. Consumers simply report success/failure.

**Important**: `BaseConsumer` always returns `retryable=True` for exceptions. There's no mechanism for consumers to signal "this is a poison message, don't retry" (the `retryable` field exists on `ConsumerResult` but is never set to `False` by `BaseConsumer`).

### 1.4 Accounting Orchestrator Retry Policy (`backend/accounting/orchestrator/retry_policy.py`)

Separate retry policy for the accounting pipeline (NOT integrated with EventPublisher):
| Parameter | Value |
|:----------|:------|
| `max_attempts` | 5 |
| `initial_backoff_sec` | 10s |
| `backoff_multiplier` | 2.0 |
| `max_backoff_sec` | 1800s (30 min) |

**Status**: The `RetryPolicy` class exists but is NOT wired into the outbox-based delivery. It's a disconnected module. The accounting orchestrator's `event_dispatcher.py` may use it independently.

**Finding**: Two retry systems coexist — the outbox-based publisher retry and the accounting orchestrator retry. No unified retry policy.

---

## 2. Idempotency Audit

### 2.1 BaseConsumer Dedup Mechanism

Every consumer extending `BaseConsumer` gets automatic idempotency:

```
consume(event):
  1. is_processed(consumer_name, event.event_id) → skip (return success=True)
  2. _process(event)                          → business logic
  3. mark_processed(consumer_name, event.event_id) → record
  4. On exception → don't mark → retry will re-attempt
```

**`consumer_processed_events` table**:
```sql
CREATE TABLE consumer_processed_events (
    consumer_name VARCHAR(100),
    event_id UUID,
    processed_at TIMESTAMPTZ DEFAULT now(),
    PRIMARY KEY (consumer_name, event_id)
);
```

**`mark_processed()` SQL**:
```sql
INSERT INTO consumer_processed_events (consumer_name, event_id)
VALUES (%s, %s)
ON CONFLICT (consumer_name, event_id) DO NOTHING
```

✅ Correct: `ON CONFLICT DO NOTHING` handles race conditions between concurrent dedup check and mark.

### 2.2 Per-Consumer Idempotency Analysis

| Consumer | BaseConsumer | Business-level dedup | Status |
|:---------|:------------:|:---------------------|:------:|
| **GraphSyncConsumer** | ✅ | UPSERT in `GraphLifecycleService.sync_entity()` | ✅ Idempotent |
| **DealContextResolutionConsumer** | ✅ | Re-processing produces identical state | ✅ Idempotent |
| **KnowledgeRuntimeConsumer** | ✅ | Delegates to `KnowledgeRuntimeService` | ✅ Idempotent |
| **DealAccountingConsumer** | ✅ | `DealAccountingService`: (deal_id, source_type) check | ✅ Dual-layer |

**DealAccountingConsumer** has explicit two-layer idempotency:
- Layer 1: `BaseConsumer` → `ConsumerStateRepository` by `(consumer_name, event_id)`
- Layer 2: `DealAccountingService.process()` → checks `(deal_id, source_type)` before insert, returns `None` if already exists

### 2.3 Outbox Idempotency

**`OutboxRepository.enqueue()`**:
```sql
INSERT INTO event_outbox (...) VALUES (...)
ON CONFLICT (id) DO UPDATE
SET status = 'pending',
    metadata = EXCLUDED.metadata,
    created_at = NOW()
```

✅ Idempotent: re-enqueuing the same `event_id` refreshes status to 'pending' and updates metadata. This is safe for replay scenarios.

**`DocumentRepository.save()`**:
```sql
INSERT INTO document_intake (...) VALUES (...)
ON CONFLICT (document_id) DO UPDATE
SET status = EXCLUDED.status,
    pipeline_stage = EXCLUDED.pipeline_stage,
    metadata = EXCLUDED.metadata,
    profile = EXCLUDED.profile,
    updated_at = NOW()
```

✅ Idempotent: upsert by `document_id`.

### 2.4 Idempotency Gaps

**`ConsumerResult.retryable` never set to `False`**: The `ConsumerResult` dataclass has a `retryable: bool = True` field, but `BaseConsumer.consume()` always returns `retryable=True` on exceptions. There's no path for a consumer to signal "this event is permanently unprocessable — dead-letter it immediately". Subclasses would need to override `consume()` to set `retryable=False`.

**No idempotency for `DealContextResolutionConsumer` at business level**: The consumer asserts "re-processing produces identical state" but there's no explicit `ON CONFLICT` or UPSERT guard in the resolution logic. It relies on the resolver being deterministic. If the resolver logic changes between attempts (code deploy), re-processing could produce different results.

---

## 3. Event Replay

### 3.1 Admin API: `POST /admin/events/{event_id}/retry`

**Implementation** (`backend/api/routes/admin_events.py`):
```python
repo.retry(parsed_id)  # → outbox_repository.retry()
```

**`OutboxRepository.retry()`**:
```sql
UPDATE event_outbox
SET status = 'pending',
    last_error = NULL
WHERE id = %s
```

**What happens on retry**:
1. Event status reset to `pending`
2. `last_error` cleared
3. Publisher picks it up on next poll cycle
4. All registered consumers re-process the event
5. Consumers that already processed → `BaseConsumer.is_processed()` returns `True` → skip
6. Consumers that failed → re-process with fresh attempt

**⚠️ BUG: Attempts counter NOT reset** — `retry()` does `SET status='pending', last_error=NULL` but does NOT reset `attempts`. Consequences:
- Event with 2 prior failures → retry → attempts still = 2
- If fails once more → `mark_failed()` increments to 3 → `CASE WHEN 3 >= 3 THEN 'dead'`
- Result: retried event gets **only 1 additional attempt**, regardless of how many retries it had left

**Severity**: High. Makes retry unreliable — an event that failed due to transient DB outage gets effectively 1 retry instead of fresh 3.

### 3.2 Delivery Guarantees

**Current semantics: At-least-once with effective exactly-once per consumer**.

| Scenario | Behavior | Guarantee |
|:---------|:---------|:----------|
| Normal delivery | Publisher → all consumers succeed → mark_published | Exactly-once |
| Consumer exception | mark_failed → retry → eventually succeeds | At-least-once (idempotent) |
| Publisher crash mid-delivery | Event stays in outbox → re-picked on restart | At-least-once |
| Consumer crash after process, before mark_processed | Event retried → dedup check catches it | Exactly-once (dedup) |
| Partial consumer success (A ok, B fail) | Event marked failed → ALL consumers retry → A skips via dedup | Exactly-once per consumer |
| DB crash during mark_published | Rollback → event status unchanged → re-picked | At-least-once |

**Exactly-once guarantee**: Achieved through `consumer_processed_events` dedup table. No consumer processes the same `event_id` twice. The combination of at-least-once delivery + idempotent consumers = effective exactly-once.

**Caveat**: The `ConsumerResult.retryable` field is checked by `EventPublisher._process_outbox_row()` but the field is never set to `False` by `BaseConsumer`. If it were set to `False`, the current code in `_process_outbox_row()` doesn't check `result.retryable` — it only checks `result.success`. So the retryable flag is effectively dead code.

### 3.3 Safe Replay Scenarios

| Scenario | Safe? | Notes |
|:---------|:-----:|:------|
| Replay after DB transient error | ✅ | Consumer dedup ensures no duplicate side effects |
| Replay after code fix | ✅ | Deterministic consumers produce same result |
| Replay after schema change | ⚠️ | Depends on backward compat of consumer code |
| Replay while consumers are updated | ⚠️ | No versioning on consumer logic — old vs new behavior |
| Replay with partial prior success | ✅ | Successful consumers skip via dedup |

---

## 4. State Transitions

### 4.1 Document Lifecycle

**Source**: `backend/services/document_lifecycle.py`

```
                    ┌──────────┐
                    │ UPLOADED │
                    └────┬─────┘
                    ┌────┴─────┐
              ┌─────┤ VALIDATED ├─────┐
              ▼     └───────────┘     ▼
         ┌────────┐              ┌──────────┐
         │REJECTED│              │ ACCEPTED │
         └────────┘              └────┬─────┘
         (terminal)              ┌────┴─────┐
                           ┌─────┤PROCESSING├─────┐
                           ▼     └──────────┘     ▼
                      ┌───────┐              ┌─────────────┐
                      │ FAILED│              │  ANALYZED   │
                      └───┬───┘              └──────┬──────┘
                          │ (retry)           ┌─────┴─────┐
                          └──────────────────►│   READY   │
                                              └─────┬─────┘
                                                    │
                                              ┌─────┴─────┐
                                              │   ROUTED  │
                                              └─────┬─────┘
                                                    │
                                         ┌──────────┴──────────┐
                                         ▼                     ▼
                                    ┌──────────┐        ┌──────────┐
                                    │ ARCHIVED │        │ REJECTED │
                                    └──────────┘        └──────────┘
                                    (terminal)          (terminal)
```

**Valid transitions** (from `VALID_TRANSITIONS` dict):
```
UPLOADED    → [VALIDATED, REJECTED]
VALIDATED   → [ACCEPTED, REJECTED]
ACCEPTED    → [PROCESSING, FAILED]
PROCESSING  → [ANALYZED, FAILED, NEEDS_REVIEW]
ANALYZED    → [READY, NEEDS_REVIEW]
READY       → [ROUTED]
ROUTED      → [ARCHIVED, NEEDS_REVIEW]
ARCHIVED    → []               (terminal)
REJECTED    → []               (terminal)
FAILED      → [PROCESSING]     (retry)
NEEDS_REVIEW → [PROCESSING, READY, ARCHIVED]
```

**Guards**:
- `validate_transition(current, target)` — checks against `VALID_TRANSITIONS` dict
- `transition_document()` — also checks terminal state guard: no transitions from ARCHIVED or REJECTED
- `mark_document_ready()` — semantic guard: only ANALYZED or NEEDS_REVIEW → READY
- Same-state (current == target) is allowed as no-op

**Assessment**: ✅ Well-defined state machine with explicit transition table. Terminal states properly guarded. Retry from FAILED back to PROCESSING is supported. NEEDS_REVIEW is a flexible recovery state.

### 4.2 Deal Lifecycle

**Source**: `backend/api/routes/promote_to_deal.py`, `backend/models/deal.py`

The Deal has TWO separate status/lifecycle tracking mechanisms:

**1. `deals.status`** (string, default="negotiation"):
- `"initiated"` — set at deal creation
- `"negotiation"` — default
- No formal validation of transitions

**2. `deals.lifecycle_stage`** (string, from `LifecycleStage` enum):
```
deal_candidate → document_review → ready_for_accounting → completed
```

Set at creation: `LifecycleStage.DEAL_CANDIDATE`. Progression is manual — no automated stage advancement.

**DealWorkflow** (`backend/models/deal_workflow.py`) — separate tracking:
- `current_stage`: "LEAD" (default), but could be any string
- `status`: "active" (default)
- `DealStageTransition` records every stage change

**⚠️ ISSUES**:
1. **No formal state machine for Deal**: Unlike Document, Deal has no `VALID_TRANSITIONS` dict or `validate_transition()` function. Any code can set any status directly.
2. **Dual tracking**: `deals.status`, `deals.lifecycle_stage`, and `deal_workflows.current_stage` are three separate state fields with no coordination.
3. **No guard against invalid transitions**: E.g., `ready_for_accounting → deal_candidate` is not prevented.
4. **No integration with events**: Deal status changes don't emit events that consumer infrastructure can react to (beyond `deal.created`/`deal.updated` which are generic CRUD events).

**Severity**: Medium. In practice, only `promote_to_deal.py` writes deal states, and it follows the linear progression. But the lack of formal validation makes the system fragile to future code changes.

### 4.3 Cross-Aggregate State Consistency

**Document READY → Deal resolution chain**:
```
document.ready event
  → DealContextResolutionConsumer: resolve Property + Clients
    → on success: emit deal.accounting_ready
      → DealAccountingConsumer: create AccountingDocument
```

**Potential inconsistency**: If `DealContextResolutionConsumer` succeeds but `DealAccountingConsumer` fails:
- Deal is resolved (property, clients linked)
- Accounting document NOT created
- The `deal.accounting_ready` event will be retried by publisher
- `DealAccountingConsumer` has business-level idempotency → safe to retry

✅ Protected by: outbox retry + dual-layer idempotency in DealAccountingConsumer.

---

## 5. Failure Recovery

### 5.1 Consumer Failure Path (3 Crashes)

Complete lifecycle of a failing event:

```
Attempt 1: Publisher picks up event → consumer.process() → exception
           → BaseConsumer returns success=False
           → Publisher calls outbox.mark_failed() → status='failed', attempts=1

Attempt 2: Publisher.fetch_failed(attempts < 3) → backoff 1s → retry
           → consumer.process() → exception again
           → status='failed', attempts=2

Attempt 3: Publisher.fetch_failed(attempts < 3) → backoff 2s → retry
           → consumer.process() → exception again
           → status='dead', attempts=3  ← DEAD LETTER

Dead:     Logged as event_dead_letter (ERROR)
          Appears in GET /admin/events/dead
          NEVER re-polled by Publisher
```

### 5.2 Dead Letter Recovery

**Current path**:
1. `GET /admin/events/dead` → list dead events with last_error
2. Operator investigates root cause (fix code, restart service, etc.)
3. `POST /admin/events/{id}/retry` → resets to pending

**Gaps in recovery**:

| Gap | Severity | Impact |
|:----|:---------|:-------|
| `retry()` doesn't reset `attempts` | **High** | Event gets only 1 more attempt, then dead again |
| No bulk retry endpoint | Low | Must retry one-by-one |
| No dead-letter alerting | Medium | Dead events only visible on manual admin API check |
| No retry history | Low | Only `last_error` preserved, no full error timeline |

### 5.3 Data Loss Scenarios

| Scenario | Data Loss? | Mechanism |
|:---------|:----------:|:----------|
| Publisher crash during processing | **No** | In-flight events stay in outbox (`status` unchanged) |
| Consumer crash mid-process | **No** | Retry picks up same event; dedup prevents double-processing |
| DB crash during mark_published | **No** | Rollback → event stays in previous state |
| Multiple concurrent publishers | **No** | `FOR UPDATE SKIP LOCKED` prevents double-processing |
| Partial consumer success (A ok, B fail) | **No** | Event marked failed → ALL retry; A skips via dedup |
| DomainEventBus.emit() without outbox | **Yes** | `mark_document_ready()` still calls `loop.create_task(bus.emit(event))` — fire-and-forget, no persistence |
| Process kill during `mark_document_ready()` | **Conditional** | If outbox.enqueue() hasn't run yet → event lost. But `promote_to_deal` calls `_emit_document_ready()` which does outbox.enqueue() directly. |

### 5.4 Recovery Procedures Summary

| Situation | Recovery Action | Recovery Guarantee |
|:----------|:----------------|:-------------------|
| Consumer exception (transient) | Auto-retry (up to 3 attempts) | At-least-once, idempotent |
| Dead letter (3 failures) | `POST /admin/events/{id}/retry` | 1 more attempt (⚠️ attempts not reset) |
| Publisher crash | Restart app → auto-resumes polling | No data loss |
| All consumers stuck | Check DB, check consumer logs, restart | At-least-once on resume |
| Corrupted event payload | Manual DB intervention or code fix + retry | Manual |

---

## 6. Summary of Findings

### Critical Issues

| # | Issue | Severity | File | Fix |
|:--|:------|:---------|:-----|:----|
| A1 | `retry()` doesn't reset `attempts` counter | **High** | `outbox_repository.py:270` | Add `SET attempts = 0` to retry SQL |
| A2 | Dead-letter threshold hardcoded to 3 in SQL | **Medium** | `outbox_repository.py:172` | Parameterize with `max_retries` |

### Warnings

| # | Issue | Severity | Description |
|:--|:------|:---------|:------------|
| W1 | No formal Deal state machine | Medium | Deal status/lifecycle_stage strings have no transition validation |
| W2 | Dual retry systems | Medium | EventPublisher + Accounting RetryPolicy are disconnected |
| W3 | `ConsumerResult.retryable` never set to `False` | Low | No poison-message detection path for consumers |
| W4 | DomainEventBus fire-and-forget | Low | `mark_document_ready()` still emits via `create_task`, bypassing outbox durability |
| W5 | No dead-letter alerting | Low | Dead events only discoverable via manual API call |
| W6 | DealContextResolutionConsumer lacks business-level idempotency | Low | Relies on resolver determinism, no UPSERT guard |

### Strengths

| # | Strength | 
|:--|:---------|
| S1 | `FOR UPDATE SKIP LOCKED` enables safe concurrent publisher instances |
| S2 | `BaseConsumer` provides automatic, zero-config dedup for all consumers |
| S3 | Document lifecycle has comprehensive `VALID_TRANSITIONS` with terminal state guards |
| S4 | Graceful shutdown with drain timeout — no in-flight event loss |
| S5 | `ON CONFLICT DO NOTHING` in `consumer_processed_events` — race-condition safe |
| S6 | Effective exactly-once per consumer via at-least-once delivery + dedup |
| S7 | DealAccountingConsumer dual-layer idempotency (consumer + business) |
| S8 | Admin API for dead-letter inspection and retry |

### Recommended Stream A Action Items

1. **Fix retry() to reset attempts** (A1) — 1 line change
2. **Parameterize dead-letter threshold in SQL** (A2) — make `mark_failed()` accept `max_retries`
3. **Add Deal state machine** — formalize `VALID_TRANSITIONS` for `lifecycle_stage`
4. **Add poison-message support** — allow consumers to return `retryable=False` for truly unprocessable events
5. **Add dead-letter alerting/monitoring** — metric or log-based alert when events enter dead state
6. **Unify retry policies** — consolidate EventPublisher retry with Accounting RetryPolicy
7. **Remove DomainEventBus fire-and-forget** — ensure ALL event emission goes through outbox

---

## Appendix: Files Analyzed

| File | Purpose |
|:-----|:--------|
| `backend/infrastructure/event_publisher.py` | Outbox poller, retry orchestrator |
| `backend/infrastructure/consumer_base.py` | BaseConsumer with dedup |
| `backend/repositories/outbox_repository.py` | Outbox CRUD, retry, dead-letter SQL |
| `backend/repositories/consumer_state_repository.py` | Dedup table access |
| `backend/models/consumer_processed_events.py` | Dedup table model |
| `backend/models/event_outbox.py` | Outbox table model |
| `backend/accounting/orchestrator/retry_policy.py` | Accounting retry policy (disconnected) |
| `backend/infrastructure/consumers/graph_sync_consumer.py` | Graph sync consumer |
| `backend/infrastructure/consumers/deal_context_resolution_consumer.py` | Deal context resolution consumer |
| `backend/infrastructure/consumers/knowledge_runtime_consumer.py` | Knowledge runtime consumer |
| `backend/infrastructure/consumers/deal_accounting_consumer.py` | Deal accounting consumer (dual idempotency) |
| `backend/api/routes/admin_events.py` | Dead-letter admin API |
| `backend/api/routes/promote_to_deal.py` | Deal creation, lifecycle stages |
| `backend/services/document_lifecycle.py` | Document lifecycle state machine |
| `backend/models/deal.py` | Deal model (status, lifecycle_stage) |
| `backend/models/deal_workflow.py` | Deal workflow model |
| `backend/core/integration_event.py` | IntegrationEvent envelope |
| `backend/core/domain_events.py` | DomainEventBus (fire-and-forget) |
| `backend/main.py` | Publisher/consumer wiring |
| `docs/architecture/product-consumer-invariant.md` | Architecture invariant doc |
