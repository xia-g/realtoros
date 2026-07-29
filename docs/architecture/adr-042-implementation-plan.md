# ADR-042 Implementation Plan: Deal Lifecycle State Machine

**Date:** 2026-07-29
**Status:** Implementation Plan (ADR-042 Accepted)
**Branch:** `epic3-stream-a-lifecycle-hardening`
**Based on:** ADR-042 (`docs/adr/ADR-042-deal-lifecycle-state-machine.md`) — Accepted

---

## Overview

This document is the **code-level implementation plan** for ADR-042. It translates the architectural decisions into specific file-level actions, migration recipes, consumer wiring, data migration scripts, and verification checklists. **No code is written** — this is the blueprint.

**Canonical lifecycle (from ADR-042):**
```
status:           initiated → verification → mortgage → registration → closing → completed
lifecycle_stage:  deal_candidate → document_review → ready_for_accounting → completed
```

**Transition ownership:**

| Transition | Owner | Trigger |
|-----------|-------|---------|
| `None → initiated` | Deal Management | `promote_to_deal.py` / API |
| `initiated → verification` (status) + `deal_candidate → document_review` (lifecycle) | Deal Context | `DealContextResolutionConsumer` on `document.ready` |
| `document_review → ready_for_accounting` (lifecycle) | Deal Accounting | `DealAccountingConsumer` on `deal.accounting_ready` |
| `verification → mortgage → registration → closing → completed` | Deal Management | Manual API (`DealLifecycleService.advance_status()`) |
| `* → cancelled` | Deal Management | Manual API (`DealLifecycleService.cancel()`) |

---

## Phase 1 — Schema Alignment

### Objective
Fix the conflicting CHECK constraints on `deals.status`, add `lifecycle_stage` to the Deal model with validation, and audit all status fields in the `deals` table.

### 1.1 Migration: Drop `valid_deal_status`, Preserve `ck_deal_status`

**Current state (CRITICAL):**
- Migration 001 (`2026_06_07_001_001_initial_schema.py:300-304`) created CHECK `valid_deal_status` with values: `negotiation, contract_signing, deposit, legal_check, payment, closed, cancelled`
- Migration 024 (`024_add_check_constraints.py:22`) attempted to add CHECK `ck_deal_status` with values: `initiated, verification, mortgage, registration, closing, completed, cancelled`
- Migration 024 uses `EXCEPTION WHEN OTHERS THEN NULL` — if the constraint name already exists, it silently skips. But since 001 uses a **different name** (`valid_deal_status`), both constraints are **simultaneously active**
- Only `'cancelled'` is in both sets → almost all status values fail at least one CHECK

**Action: New migration `042_drop_001_check_constraint.py`**

```sql
-- Upgrade: drop old CHECK, re-assert canonical CHECK
ALTER TABLE deals DROP CONSTRAINT IF EXISTS valid_deal_status;

-- Ensure ck_deal_status exists (idempotent — re-create if it never took effect)
DO $$ BEGIN
    ALTER TABLE deals ADD CONSTRAINT ck_deal_status
        CHECK (status IN ('initiated', 'verification', 'mortgage', 'registration', 'closing', 'completed', 'cancelled'));
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;
```

**Pre-migration audit query (MUST run before migration):**
```sql
-- Check for rows with status values that won't survive the new CHECK
SELECT status, COUNT(*) FROM deals
WHERE status NOT IN ('initiated', 'verification', 'mortgage', 'registration', 'closing', 'completed', 'cancelled')
GROUP BY status;
```
Expected: 0 rows. If rows found → Phase 3 data migration needed first.

### 1.2 Migration: Add `lifecycle_stage` CHECK Constraint

**Current state:**
- Column `deals.lifecycle_stage` exists in the database but was added **outside Alembic** (no migration)
- **Not present in SQLAlchemy `Deal` model** (`backend/models/deal.py`)
- No CHECK constraint — any value is accepted
- `promote_to_deal.py:282` writes `LifecycleStage.DEAL_CANDIDATE.value` (`'deal_candidate'`)

**Action: New migration `042_add_lifecycle_stage_check.py`**

```sql
-- Backfill any NULL lifecycle_stage values
UPDATE deals SET lifecycle_stage = 'deal_candidate' WHERE lifecycle_stage IS NULL;

-- Add CHECK constraint
ALTER TABLE deals ADD CONSTRAINT ck_deal_lifecycle_stage
    CHECK (lifecycle_stage IN ('deal_candidate', 'document_review', 'ready_for_accounting', 'completed'));

-- Optional: add NOT NULL constraint (only if backfill confirmed all non-NULL)
ALTER TABLE deals ALTER COLUMN lifecycle_stage SET NOT NULL;

-- Add default
ALTER TABLE deals ALTER COLUMN lifecycle_stage SET DEFAULT 'deal_candidate';
```

**Pre-migration audit:**
```sql
-- Check for NULLs
SELECT COUNT(*) FROM deals WHERE lifecycle_stage IS NULL;

-- Check for invalid values
SELECT lifecycle_stage, COUNT(*) FROM deals
WHERE lifecycle_stage NOT IN ('deal_candidate', 'document_review', 'ready_for_accounting', 'completed')
GROUP BY lifecycle_stage;
```

### 1.3 Deal Model: Add `lifecycle_stage` Column

**File:** `backend/models/deal.py` (currently 40 lines)

**Current state:**
- `status` on line 16: `Mapped[str] = mapped_column(String(20), default="negotiation", nullable=False)`
- `lifecycle_stage` is **missing entirely**

**Action — add after `status` line:**

```python
lifecycle_stage: Mapped[str] = mapped_column(
    String(20), default="deal_candidate", nullable=False
)
```

**Note:** The existing `status` default `"negotiation"` is part of the legacy lifecycle A. After migration 042, `"negotiation"` will fail the CHECK constraint. The model default should be updated to `"initiated"`:

```python
status: Mapped[str] = mapped_column(String(20), default="initiated", nullable=False)
```

### 1.4 Audit of All Status Fields in `deals` Table

| Field | Current CHECK(s) | After Phase 1 | Notes |
|-------|-----------------|---------------|-------|
| `status` | `valid_deal_status` (001) + `ck_deal_status` (024) | `ck_deal_status` only | 001 dropped |
| `lifecycle_stage` | None | `ck_deal_lifecycle_stage` (new) | Column exists but unvalidated |
| `deal_type` | No CHECK | No CHECK | String(20), free-form. Scope: out of ADR-042. |
| `source` | `valid_deal_source` (001): `referral, site, direct, other` | Same | No change |
| `price_currency` | No CHECK | No CHECK | String(3), default 'RUB' |

### Phase 1 — File Impact Summary

| File | Action | Lines |
|------|--------|-------|
| `backend/migrations/versions/042a_drop_001_check_constraint.py` | **NEW** — drop `valid_deal_status`, assert `ck_deal_status` | ~40 |
| `backend/migrations/versions/042b_add_lifecycle_stage_check.py` | **NEW** — backfill + CHECK + NOT NULL on `lifecycle_stage` | ~40 |
| `backend/models/deal.py` | Add `lifecycle_stage` column, fix `status` default | +3, ~1 changed |

---

## Phase 2 — Transition Implementation

### Objective
Implement the canonical transition graph: wire consumers to update deal state, create `DealLifecycleService`, and provide manual API endpoints.

### 2.1 DCR Consumer: `initiated → verification` (status) + `deal_candidate → document_review` (lifecycle)

**File:** `backend/infrastructure/consumers/deal_context_resolution_consumer.py` (322 lines)

**Current state:**
- `_process()` (line 65): 1. Find Deal, 2. Resolve Property + Clients, 3. Log attempts, 4. Apply resolution (`resolver.apply()`), 5. Commit, 6. Emit `deal.accounting_ready`
- Does NOT update `deals.status` or `deals.lifecycle_stage`

**Action — add between "Apply resolution" (step 4) and "Commit" (step 5):**

```python
# After resolver.apply(deal, result) — line 137
# Advance Deal lifecycle state (ADR-042)
from backend.services.deal_lifecycle_service import DealLifecycleService
lifecycle = DealLifecycleService(session)
await lifecycle.advance_status(deal, "verification")
await lifecycle.advance_lifecycle_stage(deal, "document_review")
```

**Important design choices:**
- Use `DealLifecycleService` (not raw attribute writes) to comply with ADR-042's bounded context boundary
- The `advance_status()` / `advance_lifecycle_stage()` methods validate the transition before applying
- If transition is invalid (deal already past this stage), silently skip (idempotent)
- Both updates happen in the same transaction as the resolution → atomic

**When to advance:**
- Advance only when resolution is **RESOLVED** (not AMBIGUOUS, not UNRESOLVED)
- Check `result.property_result.status == ResolutionStatus.RESOLVED` (at minimum property must be resolved)

### 2.2 Accounting Consumer: `document_review → ready_for_accounting` (lifecycle)

**File:** `backend/infrastructure/consumers/deal_accounting_consumer.py` (126 lines)

**Current state:**
- `_process()` (line 69): 1. Extract deal_id, 2. Map to `AccountingIntentPayload`, 3. Delegate to `DealAccountingService.process()`
- Does NOT update `deals.lifecycle_stage`
- Uses its own session factory, but the accounting service internally opens a session

**Action — add after successful `DealAccountingService.process()` (after line 109):**

```python
# After doc = await self.service.process(intent_payload) — line 109
if doc is not None:
    # Advance Deal lifecycle stage (ADR-042)
    from backend.services.deal_lifecycle_service import DealLifecycleService
    async with self._session_factory() as session:
        from backend.models.deal import Deal
        deal = await session.get(Deal, deal_id)
        if deal:
            lifecycle = DealLifecycleService(session)
            await lifecycle.advance_lifecycle_stage(deal, "ready_for_accounting")
            await session.commit()
```

**Important design choices:**
- Uses a separate session from the accounting service's session (different transaction boundary)
- This is acceptable because: (a) the accounting document is already committed, (b) lifecycle stage update is idempotent, (c) if the lifecycle update fails, the consumer retries (idempotency of accounting document creation protects against duplicates)
- Alternative: could use the same session — requires refactoring `DealAccountingService` to accept an external session. Deferred to future optimisation.

### 2.3 `DealLifecycleService` — Single Source of Truth

**File:** `backend/services/deal_lifecycle_service.py` (NEW)

**Purpose:** Single place that defines allowed transitions for both `status` and `lifecycle_stage`. All consumers and API endpoints use this service — never raw attribute writes.

**Design (not code):**

```python
class DealLifecycleService:
    """Canonical deal lifecycle state machine (ADR-042)."""

    _ALLOWED_STATUS_TRANSITIONS = {
        None: {"initiated"},
        "initiated": {"verification", "cancelled"},
        "verification": {"mortgage", "registration", "cancelled"},
        "mortgage": {"registration", "cancelled"},
        "registration": {"closing", "cancelled"},
        "closing": {"completed", "cancelled"},
        "completed": set(),    # terminal
        "cancelled": set(),    # terminal
    }

    _ALLOWED_LIFECYCLE_TRANSITIONS = {
        None: {"deal_candidate"},
        "deal_candidate": {"document_review"},
        "document_review": {"ready_for_accounting"},
        "ready_for_accounting": {"completed"},
        "completed": set(),    # terminal
    }

    # Methods:
    # - can_advance_status(deal, target) -> bool
    # - advance_status(deal, target) -> Deal  (validates, sets, records audit)
    # - can_advance_lifecycle(deal, target) -> bool
    # - advance_lifecycle_stage(deal, target) -> Deal
    # - cancel(deal) -> Deal  (shortcut: * -> cancelled)
    # - _record_audit_trail(deal, from_val, to_val, field)
```

**Audit trail on every transition:**
- Write to `deal_timeline_events`:
  ```sql
  INSERT INTO deal_timeline_events (id, deal_id, event_type, source_component, title, description, metadata, created_at)
  VALUES (gen_random_uuid(), $deal_id, 'STATUS_CHANGED', 'deal_lifecycle_service',
          'Status: $from → $to', 'Deal status advanced', '{"from": "$from", "to": "$to", "field": "status"}', now())
  ```
- Optionally: also update `DealStageTransition` (currently tracking `deal_workflows.current_stage`, not `deals.status`). Out of scope for Phase 2; can be added later.

### 2.4 Manual API Endpoints

**File:** `backend/api/routes/deals.py` (NEW, or extend existing)

#### `POST /api/v1/deals/{deal_id}/advance`

```json
// Request body
{"target_status": "mortgage"}
// or: {"target_status": "registration", "skip_mortgage": true}
```

- Validates via `DealLifecycleService.can_advance_status()`
- If valid → `advance_status()` → returns updated deal
- If target is `completed` → also advances `lifecycle_stage` to `completed`
- Emits `deal.status_changed` event via `DomainEventBus`

#### `POST /api/v1/deals/{deal_id}/cancel`

- Shortcut: `* → cancelled`
- Validates deal is not already terminal
- Calls `DealLifecycleService.cancel()`

### 2.5 DealService Cleanup

**File:** `backend/services/deal_service.py` (129 lines)

**Remove dead code:**
- Lines 16-23: `_ALLOWED_DEAL_STATUS_TRANSITIONS` (dead dictionary)
- Lines 70-92: `change_status()` method (never called)
- Lines 125-129: `close_deal()` and `cancel_deal()` methods (dead, nobody calls)

**Keep:**
- `create_deal()` — may still be used by direct deal creation (verify callers)
- `attach_property()`, `add_participant()`, `remove_participant()` — independent of lifecycle

**Action — search for callers before removal:**
```bash
rg "change_status|close_deal|cancel_deal" backend/ --type py
```
Expected: 0 results (confirmed by ADR-042 discovery)

### Phase 2 — File Impact Summary

| File | Action | Lines Changed |
|------|--------|---------------|
| `backend/services/deal_lifecycle_service.py` | **NEW** — canonical transition validation | ~120 |
| `backend/services/deal_service.py` | Remove dead code (lines 16-23, 70-92, 125-129) | -40 |
| `backend/infrastructure/consumers/deal_context_resolution_consumer.py` | Add status + lifecycle updates after resolution | +15 |
| `backend/infrastructure/consumers/deal_accounting_consumer.py` | Add lifecycle_stage update after accounting | +15 |
| `backend/core/domain_events.py` | Add `EVENT_DEAL_STATUS_CHANGED` | +1 |
| `backend/api/routes/deals.py` | **NEW** — `advance` + `cancel` endpoints | ~80 |

---

## Phase 3 — Data Migration

### Objective
Audit existing deals in the database, plan migration of invalid states, and define rollback strategy.

### 3.1 Pre-Migration Audit Queries

Run on **production database before any migration**:

```sql
-- 1. All status values currently in deals
SELECT status, COUNT(*) AS cnt, COUNT(*) * 100.0 / SUM(COUNT(*)) OVER() AS pct
FROM deals
WHERE deleted_at IS NULL
GROUP BY status
ORDER BY cnt DESC;

-- 2. Invalid statuses (won't survive ck_deal_status)
SELECT id, status, lifecycle_stage, deal_type, created_at
FROM deals
WHERE deleted_at IS NULL
  AND status NOT IN ('initiated', 'verification', 'mortgage', 'registration', 'closing', 'completed', 'cancelled');

-- 3. lifecycle_stage distribution
SELECT lifecycle_stage, COUNT(*) AS cnt
FROM deals
WHERE deleted_at IS NULL
GROUP BY lifecycle_stage
ORDER BY cnt DESC;

-- 4. NULL lifecycle_stage
SELECT id, status, lifecycle_stage, created_at
FROM deals
WHERE deleted_at IS NULL AND lifecycle_stage IS NULL;

-- 5. Deals with 'initiated' status (the only status written by code)
SELECT id, lifecycle_stage, created_at
FROM deals
WHERE deleted_at IS NULL AND status = 'initiated';

-- 6. Total deal count
SELECT COUNT(*) FROM deals WHERE deleted_at IS NULL;
```

### 3.2 Invalid State Migration Plan

**Expected findings (based on code analysis):**

| Status Value | Likely Count | Migration Action |
|-------------|-------------|------------------|
| `initiated` | All/most deals | No migration needed (canonical value) |
| `negotiation` | Possibly 0 (model default, but code writes `'initiated'`) | Map to `initiated` |
| `contract_signing` | Possibly 0 | Map to `initiated` |
| `deposit` | Possibly 0 | Map to `initiated` |
| `legal_check` | Possibly 0 | Map to `initiated` |
| `payment` | Possibly 0 | Map to `initiated` |
| `closed` | Possibly 0 | Map to `completed` |
| `cancelled` | Possibly some | No migration needed (valid in both) |

**Migration query (only if audit finds invalid rows):**
```sql
-- Map all old statuses to canonical equivalents
UPDATE deals SET
    status = CASE status
        WHEN 'negotiation' THEN 'initiated'
        WHEN 'contract_signing' THEN 'initiated'
        WHEN 'deposit' THEN 'initiated'
        WHEN 'legal_check' THEN 'initiated'
        WHEN 'payment' THEN 'initiated'
        WHEN 'closed' THEN 'completed'
        ELSE status
    END,
    lifecycle_stage = COALESCE(lifecycle_stage, 'deal_candidate')
WHERE status NOT IN ('initiated', 'verification', 'mortgage', 'registration', 'closing', 'completed', 'cancelled');
```

### 3.3 Rollback Strategy

**Scenario 1: Migration fails due to unexpected data**
1. Stop migration immediately
2. Run audit query to identify problematic rows
3. Fix data manually or via targeted UPDATE
4. Re-run migration

**Scenario 2: Need to roll back after migration applied**
- **Phase 1 (DROP constraint):** One-way — the old `valid_deal_status` constraint is dropped permanently. Cannot restore without recreating from migration 001. Mitigation: take a database backup before running migration.
- **Phase 2 (code changes):** Revert via `git revert`. Consumers added status writes → rollback removes them. Status values already written remain in DB (they are canonical values anyway).
- **Phase 3 (data migration):** One-way — old statuses mapped to `initiated`/`completed`. Cannot reverse without backup. Mitigation: if old values matter, record them in `deal_timeline_events` before migration:
  ```sql
  INSERT INTO deal_timeline_events (id, deal_id, event_type, source_component, title, description, metadata, created_at)
  SELECT gen_random_uuid(), id, 'STATUS_MIGRATED', 'migration_042',
         'Status migrated: ' || status || ' → initiated',
         'Pre-migration audit snapshot',
         jsonb_build_object('old_status', status, 'old_lifecycle_stage', lifecycle_stage),
         now()
  FROM deals
  WHERE status NOT IN ('initiated', 'verification', 'mortgage', 'registration', 'closing', 'completed', 'cancelled');
  ```

**Backup checklist:**
1. `pg_dump` of `deals` table before any migration
2. Record migration number (042) in deployment log
3. Document expected row counts before/after

### 3.4 Verification Queries (Post-Migration)

```sql
-- Confirm no invalid statuses
SELECT COUNT(*) AS invalid_rows
FROM deals
WHERE status NOT IN ('initiated', 'verification', 'mortgage', 'registration', 'closing', 'completed', 'cancelled');
-- Expected: 0

-- Confirm all lifecycle_stages valid
SELECT COUNT(*) AS invalid_rows
FROM deals
WHERE lifecycle_stage NOT IN ('deal_candidate', 'document_review', 'ready_for_accounting', 'completed');
-- Expected: 0

-- Confirm no NULL lifecycle_stage
SELECT COUNT(*) AS null_lifecycle
FROM deals
WHERE lifecycle_stage IS NULL;
-- Expected: 0

-- Confirm only ck_deal_status CHECK exists (not valid_deal_status)
SELECT conname FROM pg_constraint
WHERE conrelid = 'deals'::regclass AND contype = 'c' AND conname LIKE '%deal_status%';
-- Expected: only 'ck_deal_status'
```

---

## Phase 4 — Consumer Verification

### Objective
Verify all consumers that interact with the `deals` table are unaffected or properly adapted. Regression test plan.

### 4.1 Consumer Inventory

| # | Consumer | File | Consumes | Interacts with `deals`? | ADR-042 Impact |
|---|----------|------|----------|------------------------|----------------|
| 1 | `DealContextResolutionConsumer` | `backend/infrastructure/consumers/deal_context_resolution_consumer.py` | `document.ready` | **YES** — reads Deal, resolves, now also **writes status + lifecycle** | ✅ MODIFIED (Phase 2) |
| 2 | `DealAccountingConsumer` | `backend/infrastructure/consumers/deal_accounting_consumer.py` | `deal.accounting_ready` | **YES** — now also **writes lifecycle_stage** | ✅ MODIFIED (Phase 2) |
| 3 | `GraphSyncConsumer` | `backend/infrastructure/consumers/graph_sync_consumer.py` | All integration events | **Indirectly** — syncs entities to Knowledge Graph; if `deal.status_changed` event is emitted, it will attempt to sync Deal | ⚠️ TEST |
| 4 | `KnowledgeRuntimeConsumer` | `backend/infrastructure/consumers/knowledge_runtime_consumer.py` | `document.ready` | **No** — operates on documents only | ✅ UNAFFECTED |

**Note:** There is no dedicated Notification consumer. `NotificationService` (`backend/services/notification_service.py`) is a synchronous service called from API routes — not an event consumer. If deal status changes should generate notifications, a new consumer for `deal.status_changed` would need to be created. **Out of scope for ADR-042.**

### 4.2 Consumer-by-Consumer Impact Analysis

#### Consumer 1: DealContextResolutionConsumer

**Changes:**
- Added `deal.status = 'verification'` after successful resolution
- Added `deal.lifecycle_stage = 'document_review'` after successful resolution

**Verification:**
1. **Transaction boundary:** Both status updates happen in the same transaction as resolution → atomic. If resolution succeeds, status advances. If status advance fails, resolution is rolled back.
2. **Idempotency:** Re-processing the same `document.ready` event → resolution is idempotent (dedup via `ConsumerStateRepository`) → status already `'verification'` → `DealLifecycleService.advance_status()` is a no-op.
3. **Partial resolution:** If only property is resolved (buyer/seller ambiguous), should status still advance? **Decision:** Advance only when at minimum property is `RESOLVED`. This is the gate for `initiated → verification`.
4. **Existing deals:** If a deal is already past `verification`, the `advance_status()` call silently skips (transition not in allowed set).

**Regression test cases:**
- `test_dcr_advances_status_on_full_resolution` — property + buyer + seller all RESOLVED → status = 'verification', lifecycle_stage = 'document_review'
- `test_dcr_advances_status_on_property_only` — only property RESOLVED → status = 'verification'
- `test_dcr_does_not_advance_on_ambiguous` — AMBIGUOUS → status unchanged
- `test_dcr_idempotent_status_advance` — re-process same event → status still 'verification'
- `test_dcr_rolls_back_on_status_advance_failure` — if DealLifecycleService raises → resolution rolled back

#### Consumer 2: DealAccountingConsumer

**Changes:**
- Added `deal.lifecycle_stage = 'ready_for_accounting'` after successful `AccountingDocument(READY)` creation

**Verification:**
1. **Separate transaction:** Accounting document is committed before lifecycle update. If lifecycle update fails, consumer retries → accounting service's business-level idempotency (by `deal_id, source_type`) prevents duplicate `AccountingDocument`.
2. **Idempotency:** Re-processing same `deal.accounting_ready` event → accounting document already exists → `process()` returns `None` → lifecycle update is skipped.
3. **Deal not found:** If deal was deleted between accounting document creation and lifecycle update, `session.get(Deal, deal_id)` returns `None` → gracefully skip.

**Regression test cases:**
- `test_accounting_consumer_advances_lifecycle` — successful accounting → lifecycle_stage = 'ready_for_accounting'
- `test_accounting_consumer_idempotent` — re-process → accounting doc skipped, lifecycle stays
- `test_accounting_consumer_graceful_missing_deal` — deal gone → no crash

#### Consumer 3: GraphSyncConsumer

**Possible impact:**
- GraphSyncConsumer subscribes to **all** integration events (not filtered by event type in this file — the filtering happens at the publisher level)
- If `deal.status_changed` events are published via EventAdapter → OutboxRepository, they may reach GraphSyncConsumer
- GraphSyncConsumer extracts `entity_type` and `entity_id` from the event envelope and calls `GraphLifecycleService.sync_entity()`
- This is **safe**: syncing a Deal to the Knowledge Graph is idempotent; the graph node metadata will reflect the new status

**Verification:**
1. Check publisher configuration — is GraphSyncConsumer subscribed to `deal.status_changed` events?
2. If yes → verify `sync_entity()` handles Deal updates correctly (it already does — `GraphLifecycleService.sync_entity()` is entity-type-agnostic)
3. If no → no impact

**Regression test cases:**
- `test_graph_sync_handles_deal_status_changed` — emit `deal.status_changed` → graph node updated with new status metadata

#### Consumer 4: KnowledgeRuntimeConsumer

**No impact.** This consumer only processes `document.ready` events and delegates to `KnowledgeRuntimeService` for semantic indexing. It never touches the `deals` table.

### 4.3 Event Backbone Verification

| Event | Producer | How Status Change Affects It | Compatible? |
|-------|----------|------------------------------|-------------|
| `document.ready` | `promote_to_deal.py` | **No change** — same payload, same emitter | ✅ |
| `deal.accounting_ready` | `DealContextResolutionConsumer._emit_accounting_ready()` | **No change** — same payload (deal_id, price, commission, deposit) | ✅ |
| `deal.status_changed` | **NEW** — `DealLifecycleService` | New event type. Payload: `{deal_id, from_status, to_status, field, transitioned_by, timestamp}` | ✅ additive |

### 4.4 Integration Test Scenarios

**End-to-end flow test (Phase 4 verification script):**

```
1. Create document → OCR processing → READY
2. POST /documents/{id}/promote-to-deal
   Assert: deal.status = 'initiated', deal.lifecycle_stage = 'deal_candidate'
3. Emit document.ready event
4. DealContextResolutionConsumer processes:
   Assert: deal.status = 'verification', deal.lifecycle_stage = 'document_review'
5. DealAccountingConsumer processes deal.accounting_ready:
   Assert: AccountingDocument created, deal.lifecycle_stage = 'ready_for_accounting'
6. POST /deals/{id}/advance {"target_status": "mortgage"}
   Assert: deal.status = 'mortgage'
7. POST /deals/{id}/advance {"target_status": "registration"}
   Assert: deal.status = 'registration'
8. POST /deals/{id}/advance {"target_status": "closing"}
   Assert: deal.status = 'closing'
9. POST /deals/{id}/advance {"target_status": "completed"}
   Assert: deal.status = 'completed', deal.lifecycle_stage = 'completed'
```

**Edge case tests:**

- `test_cancel_from_initiated` — cancel early → status = 'cancelled'
- `test_cancel_from_closing` — cancel late → status = 'cancelled'
- `test_cancel_from_completed` — attempt to cancel terminal → 400 error
- `test_skip_mortgage_advance` — verification → registration with `skip_mortgage: true`
- `test_invalid_advance` — initiated → mortgage (skip verification) → 400 error
- `test_advance_to_same_status` — verification → verification (no-op, 200 with message)
- `test_advance_backward` — mortgage → verification → 400 error

### 4.5 Consumer Verification Checklist

| # | Check | Consumer | Method |
|---|-------|----------|--------|
| 1 | Consumer correctly advances status | DCR | Unit test: `test_dcr_advances_status` |
| 2 | Consumer correctly advances lifecycle_stage | DCR | Unit test: `test_dcr_advances_lifecycle` |
| 3 | Status advance is idempotent | DCR | Unit test: `test_dcr_idempotent` |
| 4 | Partial resolution still advances (property-only) | DCR | Unit test: `test_dcr_property_only` |
| 5 | AMBIGUOUS resolution does not advance | DCR | Unit test: `test_dcr_ambiguous_no_advance` |
| 6 | Consumer advances lifecycle_stage | Accounting | Unit test: `test_accounting_advances_lifecycle` |
| 7 | Accounting consumer is idempotent | Accounting | Unit test: `test_accounting_idempotent` |
| 8 | Accounting consumer handles missing deal | Accounting | Unit test: `test_accounting_missing_deal` |
| 9 | GraphSync handles deal.status_changed | GraphSync | Integration test: `test_graph_sync_deal_status` |
| 10 | KnowledgeRuntime unaffected | KnowledgeRuntime | Existing tests still pass |
| 11 | Full end-to-end flow | All | Integration test: `test_deal_lifecycle_e2e` |
| 12 | All existing tests still pass | All | Run full test suite |

---

## Implementation Order & Dependencies

```
Phase 1 (Schema)
├── 1.1 Pre-migration audit queries (run on DB first)
├── 1.2 Migration: drop valid_deal_status
├── 1.3 Migration: backfill + CHECK lifecycle_stage
└── 1.4 Model: add lifecycle_stage to Deal model
        │
Phase 2 (Transitions)  ← depends on Phase 1
├── 2.1 DealLifecycleService (NEW)
├── 2.2 DealService cleanup (remove dead code)
├── 2.3 DCR consumer: add status + lifecycle updates
├── 2.4 Accounting consumer: add lifecycle update
├── 2.5 Domain events: add EVENT_DEAL_STATUS_CHANGED
└── 2.6 Manual API endpoints (advance, cancel)
        │
Phase 3 (Data Migration)  ← depends on Phase 1 audit
├── 3.1 Run audit queries
├── 3.2 Map invalid states (if any)
├── 3.3 Record pre-migration snapshots
└── 3.4 Post-migration verification
        │
Phase 4 (Verification)
├── 4.1 Consumer unit tests (DCR, Accounting)
├── 4.2 Integration tests (GraphSync, full flow)
├── 4.3 Regression: run existing test suite
└── 4.4 Manual production smoke test
```

**Can run in parallel:**
- Phase 1 (schema) can run in parallel with Phase 2 code changes (different files)
- Phase 3 (data) runs on production DB independently of code
- Phase 4 (tests) can start as soon as Phase 2 code is ready

---

## Risk Register

| # | Risk | Likelihood | Impact | Mitigation |
|---|------|-----------|--------|------------|
| R1 | Production DB has old status values breaking migration | Medium | High | Pre-migration audit (Phase 3.1); map to `initiated` (Phase 3.2) |
| R2 | `lifecycle_stage` has NULLs in production | Low | Medium | Backfill before adding NOT NULL (Phase 1.2) |
| R3 | Accounting consumer's separate transaction causes inconsistency | Low | Medium | Idempotency prevents duplicates; retry handles failures |
| R4 | GraphSync consumer chokes on `deal.status_changed` event | Low | Low | GraphLifecycleService handles all entity types; test in Phase 4 |
| R5 | DCR consumer advances status on AMBIGUOUS resolution | Low | Medium | Gate: advance only on RESOLVED (Phase 2.1 design) |
| R6 | `DealService.change_status()` has undiscovered callers | Very Low | Low | Code search confirmed zero callers; if found, wrap in new service |
| R7 | `property_id` foreign key constraint blocks deal creation | Medium | High | Current code sets `property_id=None` and defers resolution to DCR consumer. Verify migration doesn't add NOT NULL to `property_id`. |

---

## Rollback Plan

### Per-Phase Rollback

**Phase 1 (Schema):**
- Cannot rollback `DROP CONSTRAINT valid_deal_status` without restoring from backup
- Can recreate CHECK from migration 001 if needed (but why would you?)
- **Critical:** Take `pg_dump deals` before Phase 1 migration

**Phase 2 (Code):**
- `git revert` the commit
- Consumer status writes are additive — reverting stops new writes; existing canonical values are correct
- `DealLifecycleService` removal → restore `DealService.change_status()` (it's dead code anyway)

**Phase 3 (Data):**
- Cannot rollback data migration without database backup
- Mitigation: record pre-migration snapshots in `deal_timeline_events` (Phase 3.3)

**Phase 4 (Verification):**
- No rollback needed (tests only)

### Full Rollback (Emergency)
1. Restore `deals` table from backup
2. `git revert` Phase 2 commit
3. Re-run migrations in reverse (recreate `valid_deal_status` if needed)
4. Verify: `SELECT status, COUNT(*) FROM deals GROUP BY status`

---

## Appendix A: Migration Numbering

| Migration ID | File | Purpose |
|-------------|------|---------|
| `042a` | `042a_drop_001_check_constraint.py` | Drop `valid_deal_status`, assert `ck_deal_status` |
| `042b` | `042b_add_lifecycle_stage_check.py` | Backfill + CHECK + NOT NULL on `lifecycle_stage` |

Both depend on `down_revision` pointing to the latest migration in the chain (currently 041).

---

## Appendix B: Files Touched (Complete)

| # | File | Phase | Action |
|---|------|-------|--------|
| 1 | `backend/migrations/versions/042a_drop_001_check_constraint.py` | P1 | NEW |
| 2 | `backend/migrations/versions/042b_add_lifecycle_stage_check.py` | P1 | NEW |
| 3 | `backend/models/deal.py` | P1 | ADD `lifecycle_stage` column, fix `status` default |
| 4 | `backend/services/deal_lifecycle_service.py` | P2 | NEW |
| 5 | `backend/services/deal_service.py` | P2 | REMOVE dead code |
| 6 | `backend/infrastructure/consumers/deal_context_resolution_consumer.py` | P2 | ADD status + lifecycle updates |
| 7 | `backend/infrastructure/consumers/deal_accounting_consumer.py` | P2 | ADD lifecycle update |
| 8 | `backend/core/domain_events.py` | P2 | ADD `EVENT_DEAL_STATUS_CHANGED` |
| 9 | `backend/api/routes/deals.py` | P2 | NEW endpoints |
| 10 | `backend/tests/unit/test_deal_lifecycle.py` | P4 | NEW tests |
| 11 | `backend/tests/integration/test_deal_lifecycle_e2e.py` | P4 | NEW tests |
| 12 | `backend/tests/integration/test_deal_accounting.py` | P4 | EXTEND existing |
| 13 | `backend/tests/integration/test_deal_context_resolution.py` | P4 | EXTEND existing |

**Total:** 13 files (6 new, 7 modified). 2 migrations. ~0 lines of code written (this is the plan).
