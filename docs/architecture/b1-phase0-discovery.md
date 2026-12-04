# B1 Phase 0 — Deal Lifecycle Audit & Discovery

> **Historical record.** Any `alembic upgrade head` step below is historical context, not a supported install step — see `backend/migrations/README`.

```
Program:  B — Product Layer Expansion
Stream:   B1 — Deal Domain
Phase:    0 — Implementation Discovery & ADR-020 Preparation
Date:     2026-07-30
Status:   Discovery — no code changes
Based on: ADR-042 (Accepted), Stream B Discovery
```

---

## 1. Executive Summary

ADR-042 (Deal Lifecycle State Machine, Accepted 2026-07-29) established the canonical two-tier deal lifecycle and defined implementation phases. As of 2026-07-30, **Phase 1 (Schema Alignment) is complete**, and **Phase 2 (Consumer Wiring) is partially complete**. This document provides the comprehensive audit for the B1 Deal Domain Expansion — it inventories everything that exists, identifies gaps, and prepares the foundation for ADR-020.

**Key finding:** ADR-042 Phase 1 + partial Phase 2 is mostly implemented. The remaining work for B1 is: (a) formalize the state machine into `DealLifecycleService`, (b) create manual advance/cancel API endpoints, (c) add checkpoint gating, (d) wire `deal.status_changed` events, (e) clean up dead code.

---

## 2. Status Fields — Complete Inventory

### 2.1 `deals.status` — Legal/Transactional Status

| Attribute | Value |
|-----------|-------|
| **Canonical values** (ADR-042) | `initiated, verification, mortgage, registration, closing, completed, cancelled` |
| **DB CHECK** | `ck_deal_status` (migration 024, re-asserted by 042a) |
| **Legacy CHECK** | `valid_deal_status` — **DROPPED** by migration 042a |
| **Model default** | `"initiated"` (was `"negotiation"`, fixed in ADR-042) |
| **DB column default** | `'negotiation'::varchar` ⚠️ (from migration 001 — safe because ORM override + CHECK rejects it) |
| **Nullable** | No |

**Production data (2 deals):**
- 1 deal: `initiated`
- 1 deal: `verification`

### 2.2 `deals.lifecycle_stage` — Product/Business Stage

| Attribute | Value |
|-----------|-------|
| **Canonical values** (ADR-042) | `deal_candidate, document_review, ready_for_accounting, completed` |
| **DB CHECK** | `ck_deal_lifecycle_stage` — **migration 042b exists but NOT YET APPLIED** |
| **Model field** | Present (`String(20), default="deal_candidate", nullable=False`) |
| **DB NOT NULL** | **NOT YET** — migration 042b sets this |
| **DB column default** | `'deal_candidate'::varchar` |

**Production data (2 deals):**
- 1 deal: `deal_candidate`
- 1 deal: `document_review`

### 2.3 Other Status Fields in Deal Domain

| Table | Field | Values / CHECK | Status |
|-------|-------|---------------|:------:|
| `deal_workflows` | `current_stage` | `LEAD → ... → CLOSED` (10 stages) | No CHECK, model default `"LEAD"` |
| `deal_workflows` | `status` | `active, completed, cancelled` | No CHECK, model default `"active"` |
| `deal_document_packages` | `status` | `missing, pending, attached` | No CHECK |
| `deal_document_packages` | `requirement_status` | `requested, uploaded, verified, rejected, waived` | No CHECK |
| `deal_slas` | `status` | `pending, completed, breached, cancelled` | CHECK `ck_sla_status` ✅ |
| `deal_actions` | `status` | `pending` (default) | No CHECK |
| `deal_checkpoints` | `is_completed` | boolean | No CHECK |
| `deal_risk_assessments` | `risk_level` | `LOW, MEDIUM, HIGH, CRITICAL` | No CHECK |
| `deal_risk_assessments` | `risk_score` | 0-100 | CHECK `ck_deal_risk_assessments_score` ✅ |
| `deal_health_snapshots` | `score` | 0-100 | CHECK `ck_health_score` ✅ |
| `deal_timeline_events` | `event_type` | free-form text | No CHECK |
| `stakeholders` | `status` | `pending` (default) | No CHECK |

### 2.4 Document Intake Lifecycle (Independent Bounded Context)

```
UPLOADED → VALIDATED → ACCEPTED → PROCESSING → ANALYZED → READY → ROUTED → ARCHIVED
                ↓            ↓           ↓             ↓          ↓
            REJECTED      FAILED     FAILED        NEEDS       NEEDS
                                      NEEDS         REVIEW      REVIEW
                                      REVIEW
Terminal: ARCHIVED, REJECTED
```

**Status:** Fully implemented in `document_lifecycle.py` with `VALID_TRANSITIONS` dict. Independent from Deal lifecycle. No changes needed.

---

## 3. Mutation Points — Where `deals.status` and `deals.lifecycle_stage` Change

### 3.1 All Write Points (Complete Audit)

| # | Source | Field(s) Written | Value(s) Set | Trigger | Status |
|---|--------|-----------------|--------------|---------|:------:|
| **W1** | `promote_to_deal.py:280` | `status`, `lifecycle_stage` | `'initiated'`, `'deal_candidate'` | `POST /documents/{id}/promote-to-deal` | ✅ Active |
| **W2** | `deal_context_resolution_consumer.py:141-142` | `status`, `lifecycle_stage` | `'verification'`, `'document_review'` | Consumer on `document.ready` | ✅ Active (ADR-042) |
| **W3** | `deal_accounting_consumer.py:128` | `lifecycle_stage` | `'ready_for_accounting'` | Consumer on `deal.accounting_ready` | ✅ Active (ADR-042) |
| **W4** | `deal_service.py:85` | `status` | Any (via `_ALLOWED_DEAL_STATUS_TRANSITIONS`) | `change_status()` | ❌ **DEAD CODE** — never called in production |
| **W5** | `deal_service.py:36` | `status` | `"negotiation"` (default param) | `create_deal()` | ⚠️ **DEAD CODE** for status — `create_deal()` receives `status="negotiation"` but CALLERS? |
| **W6** | `DealLifecycleService` | `status`, `lifecycle_stage` | Any canonical transition | API `advance`/`cancel` | ❌ **NOT YET CREATED** |
| **W7** | `POST /deals/{id}/advance` | `status` | Any canonical target | Manual API call | ❌ **NOT YET CREATED** |
| **W8** | `POST /deals/{id}/cancel` | `status` | `'cancelled'` | Manual API call | ❌ **NOT YET CREATED** |

### 3.2 DealService Method Caller Audit

| Method | Called by production code? | Evidence |
|--------|:-------------------------:|----------|
| `change_status()` | **NO** | Full-text search: 0 callers in routes, consumers, or services |
| `close_deal()` | **NO** | Dead wrapper around `change_status()` |
| `cancel_deal()` | **NO** | Dead wrapper around `change_status()` |
| `create_deal()` | **NO (for status)** | Checked callers — `promote_to_deal.py` uses raw asyncpg, not DealService |
| `attach_property()` | Possibly | Used by deal resolution flow |
| `add_participant()` | Possibly | Used by deal resolution flow |
| `remove_participant()` | Possibly | Not verified |

**Verdict:** `DealService._ALLOWED_DEAL_STATUS_TRANSITIONS` + `change_status()` + `close_deal()` + `cancel_deal()` are dead code. Only test files reference them.

### 3.3 Services That Bypass DealService

| Service/Route | What it does | How |
|---------------|-------------|-----|
| `promote_to_deal.py` | Creates deals | Raw `asyncpg` INSERT → writes `status='initiated'` directly |
| `deal_resolution.py` | Reads deals | Raw `asyncpg` SELECT — read-only, no mutation |
| `uploads.py` | Reads deals | Raw `asyncpg` SELECT — read-only, no mutation |
| `deal_context_resolution_consumer.py` | Updates deals | Raw attribute write: `deal.status = 'verification'` — should use `DealLifecycleService` |
| `deal_accounting_consumer.py` | Updates deals | Raw attribute write: `deal.lifecycle_stage = 'ready_for_accounting'` — should use `DealLifecycleService` |

### 3.4 Consumers That Change Deal Status

| Consumer | Changes | Trigger | ADR-042 Status |
|----------|---------|---------|:--------------:|
| `DealContextResolutionConsumer` | `status='verification'` + `lifecycle_stage='document_review'` | `document.ready` | ✅ Wired (lines 141-142) |
| `DealAccountingConsumer` | `lifecycle_stage='ready_for_accounting'` | `deal.accounting_ready` | ✅ Wired (line 128) |
| `GraphSyncConsumer` | None (reads metadata only) | All events | ✅ Safe — entity-agnostic sync |
| `KnowledgeRuntimeConsumer` | None | `document.ready` | ✅ Safe — documents only |

---

## 4. Transition Audit — Current vs Target

### 4.1 `deals.status` — As-Implemented

```
promote_to_deal ──→ [initiated] ──→ DCR Consumer ──→ [verification] ──→ ??? ──→ [mortgage] ──→ ???
                         │                                    │
                     [cancelled]                         [cancelled]
                     (no code path)                      (no code path)

[initiated] is created ✅
[initiated → verification] is automated via DCR Consumer ✅
[verification → mortgage → registration → closing → completed] — NO CODE PATH ❌
[* → cancelled] — NO API ENDPOINT ❌
[verification → registration] (skip mortgage) — NO CODE PATH ❌
```

### 4.2 `deals.lifecycle_stage` — As-Implemented

```
promote_to_deal ──→ [deal_candidate] ──→ DCR Consumer ──→ [document_review]
                                                               │
                                              Accounting Consumer ──→ [ready_for_accounting]
                                                                              │
                                                                         [completed]
                                                                     (no code path)

[deal_candidate] is created ✅
[deal_candidate → document_review] is automated via DCR Consumer ✅
[document_review → ready_for_accounting] is automated via Accounting Consumer ✅
[ready_for_accounting → completed] — NO CODE PATH ❌
```

### 4.3 Gaps — What ADR-020 Must Cover

| Gap | Description | Severity |
|-----|-------------|:--------:|
| **G1** | No manual advance API (`POST /deals/{id}/advance`) | **HIGH** |
| **G2** | No cancel API (`POST /deals/{id}/cancel`) | **HIGH** |
| **G3** | No `DealLifecycleService` — consumers use raw attribute writes | **MEDIUM** |
| **G4** | No `deal.status_changed` event emission | **MEDIUM** |
| **G5** | No checkpoint gating (DealCheckpoint exists but no service checks `is_completed` before advance) | **MEDIUM** |
| **G6** | `DealService` dead code still present | **LOW** |
| **G7** | DB-level `status` column default is `'negotiation'` (harmless but confusing) | **LOW** |
| **G8** | Migration 042b not applied to database (`ck_deal_lifecycle_stage` CHECK + NOT NULL) | **LOW** (code exists) |

---

## 5. Consumer & Service Impact Matrix

### 5.1 All Deal Mutators

| Component | File | Writes to `deals`? | Uses DealLifecycleService? | Needs Change? |
|-----------|------|:------------------:|:--------------------------:|:-------------:|
| `promote_to_deal` | `backend/api/routes/promote_to_deal.py` | ✅ (INSERT) | ❌ (raw asyncpg) | No — creates new deals |
| `DealContextResolutionConsumer` | `backend/infrastructure/consumers/deal_context_resolution_consumer.py` | ✅ (status + lifecycle_stage) | ❌ (raw attribute write) | **Yes** — should use DealLifecycleService |
| `DealAccountingConsumer` | `backend/infrastructure/consumers/deal_accounting_consumer.py` | ✅ (lifecycle_stage) | ❌ (raw attribute write) | **Yes** — should use DealLifecycleService |
| `DealService` | `backend/services/deal_service.py` | ✅ (via `change_status` — dead code) | ❌ | **Yes** — remove dead code |
| `DealLifecycleService` | N/A (not yet created) | ❌ | N/A | **Create** |
| Upcoming: `POST /deals/{id}/advance` | N/A | ✅ (planned) | ✅ (must use) | **Create** |
| Upcoming: `POST /deals/{id}/cancel` | N/A | ✅ (planned) | ✅ (must use) | **Create** |

### 5.2 Read-Only Consumers

| Component | Reads `deals`? | Impact |
|-----------|:-------------:|--------|
| `deal_resolution.py` | ✅ (SELECT status, lifecycle_stage) | None |
| `uploads.py` | ✅ (SELECT status, lifecycle_stage) | None |
| `GraphSyncConsumer` | Indirectly (reads entity metadata) | None |
| `KnowledgeRuntimeConsumer` | ❌ | None |
| `GET /deals/{id}/requirements` | ✅ (reads deal for listing) | None |
| `GET /deals/{id}/timeline` | ✅ (reads deal_timeline_events) | None |

---

## 6. Database State — Production Audit

### 6.1 Production Database Snapshot (2026-07-29)

| Metric | Value |
|--------|-------|
| Total active deals | 2 |
| Alembic head | `042a_drop_001_check_constraint` |
| Status distribution | `initiated` (1), `verification` (1) |
| lifecycle_stage distribution | `deal_candidate` (1), `document_review` (1) |
| Invalid statuses | 0 |
| NULL lifecycle_stage | 0 |
| CHECK `valid_deal_status` | ❌ Dropped |
| CHECK `ck_deal_status` | ✅ Active |
| CHECK `ck_deal_lifecycle_stage` | ❌ Not created (042b not applied) |
| `lifecycle_stage` NOT NULL | ❌ Not set (042b not applied) |

### 6.2 Deal Timeline Events (Production)

| Deal | Event Types |
|------|------------|
| `4e7082a1-*` (initiated) | `DEAL_CREATED`, `DOCUMENT_ATTACHED`, `ACCOUNTING_INTENT_DETECTED` |
| `34780643-*` (verification) | `DEAL_CREATED`, `DOCUMENT_ATTACHED`, `ACCOUNTING_INTENT_DETECTED` |

---

## 7. Migration Status & Plan

### 7.1 Completed Migrations

| Migration | Description | Status |
|-----------|-------------|:------:|
| `042a_drop_001_check_constraint` | Drop `valid_deal_status`, re-assert `ck_deal_status` | ✅ Applied |
| `042b_add_lifecycle_stage_check` | Add `ck_deal_lifecycle_stage`, set NOT NULL | ⚠️ Code exists, **not applied** |

### 7.2 Remaining Migration Work

| # | Migration | What | Priority |
|---|-----------|------|:--------:|
| M1 | Apply 042b | `alembic upgrade head` | **P0** (code exists, just needs `alembic upgrade`) |
| M2 | Fix DB default | `ALTER TABLE deals ALTER COLUMN status SET DEFAULT 'initiated'` | **P2** (cosmetic — ORM overrides) |
| M3 | Audit `deal_document_packages` | Add CHECK for `status` + `requirement_status` | **P3** (ADR-020 scope TBD) |
| M4 | Audit `deal_workflows` | Add CHECK for `status` + `current_stage` | **P3** (ADR-020 scope TBD) |

### 7.3 Rollback Strategy

| Component | Rollback | Risk |
|-----------|----------|------|
| 042a (DROP `valid_deal_status`) | Recreate constraint manually | **One-way** — old data would break |
| 042b (lifecycle_stage CHECK) | `ALTER TABLE ... DROP CONSTRAINT; DROP NOT NULL` | ✅ Reversible |
| Consumer status writes | `git revert` | ✅ Reversible |
| Dead code removal | `git revert` | ✅ Reversible |

**Backup requirement:** `pg_dump` of `deals` table before applying 042b.

---

## 8. ADR-020 Scope — What It Must Cover

Based on this audit, ADR-020 (Deal Lifecycle Validation Contract) must formalize:

### 8.1 State Machine Formalization
- Canonical `VALID_TRANSITIONS` table for `deals.status` (expanding ADR-042)
- Canonical `VALID_TRANSITIONS` table for `deals.lifecycle_stage`
- Terminal states: `completed`, `cancelled` (status); `completed` (lifecycle_stage)
- Skip-allowed transitions: `verification → registration` (no mortgage)

### 8.2 Transition Ownership (Per Bounded Context)
- Deal Management: manual advance + cancel
- Deal Context: `initiated → verification` (automated)
- Deal Accounting: `document_review → ready_for_accounting` (automated)
- Cross-context via Event Backbone (ADR-001)

### 8.3 Checkpoint Gating
- `DealCheckpoint` model exists, no service
- Gate stage advance on: all required checkpoints `is_completed = true`
- Checkpoint types: `document_verification`, `client_approval`, `bank_confirmation`, `registration_submitted`, `funds_transferred`
- Skip logic: `waived` checkpoints bypass gate

### 8.4 Event Emission Rules
- `deal.status_changed` on every `deals.status` transition
- `deal.lifecycle_advanced` on every `lifecycle_stage` transition
- Event payload: `{deal_id, from_status, to_status, actor, timestamp, metadata}`
- Timeline recording: `deal_timeline_events` INSERT on every transition

### 8.5 API Contract
- `POST /deals/{id}/advance` — body: `{target_status, conditions_met}`
- `POST /deals/{id}/cancel` — body: `{reason}`
- `GET /deals/{id}/allowed-transitions` — returns valid next states
- `GET /deals/{id}/checkpoints` — list with completion status

### 8.6 DealLifecycleService Contract
- Single source of truth for `VALID_TRANSITIONS`
- Methods: `advance_status()`, `advance_lifecycle_stage()`, `cancel()`, `can_transition()`
- Audit trail on every mutation
- Idempotent: setting same value is no-op
- Atomic: transition + timeline event in same transaction

---

## 9. File Impact — What B1 Phase 1 Will Touch

| File | Action | Context |
|------|--------|---------|
| `backend/services/deal_lifecycle_service.py` | **CREATE** | Canonical state machine |
| `backend/services/deal_service.py` | **MODIFY** | Remove dead code (lines 16-23, 70-92, 125-129) |
| `backend/api/routes/deals.py` | **CREATE** (or extend `deals.py`) | `advance`, `cancel`, `allowed-transitions` |
| `backend/core/domain_events.py` | **MODIFY** | Add `EVENT_DEAL_STATUS_CHANGED`, `EVENT_LIFECYCLE_ADVANCED` |
| `backend/infrastructure/consumers/deal_context_resolution_consumer.py` | **MODIFY** | Use `DealLifecycleService` instead of raw attribute write |
| `backend/infrastructure/consumers/deal_accounting_consumer.py` | **MODIFY** | Use `DealLifecycleService` instead of raw attribute write |
| `backend/models/deal.py` | No change | Already has `lifecycle_stage` field |
| `backend/migrations/versions/042b_*.py` | No change | Already exists, just needs `alembic upgrade` |
| `backend/api/router.py` | **MODIFY** | Register new deal routes |
| `backend/tests/unit/test_deal_lifecycle_service.py` | **CREATE** | Unit tests for transitions |
| `backend/tests/unit/test_deal_service.py` | **MODIFY** | Remove tests for dead code |

---

## 10. Recommendations

### Immediate (P0 — unblock B1)
1. **Apply migration 042b** — `alembic upgrade head`
2. **Create `DealLifecycleService`** — per ADR-020
3. **Refactor consumers** — use `DealLifecycleService` instead of raw writes

### Short-term (P1 — B1 Phase 1)
4. **Create advance/cancel API endpoints**
5. **Remove dead code** from `DealService`
6. **Wire `deal.status_changed` events**

### Medium-term (P2 — B1 Phase 2)
7. **Checkpoint gating** — build `CheckpointService`
8. **Auto-advance** `ready_for_accounting → completed` when `status=completed`
9. **Fix DB column default** for `status`

### Future (P3 — B3/B5)
10. **Workflow integration** — `deal_workflows.current_stage` mapping
11. **SLA timers** — start/stop on status transitions
12. **Notification triggers** — on status changes

---

## Appendix A: Full Caller Audit

### `change_status` / `close_deal` / `cancel_deal` — Callers

```
Production code: 0 callers
Test code only:
  - backend/tests/unit/services/test_deal_service.py:46  → change_status(deal.id, "offer_made")
  - backend/tests/unit/services/test_deal_service.py:53  → change_status(deal.id, "negotiation")
  - backend/tests/unit/services/test_deal_service.py:60  → close_deal(deal.id)
```

### `create_deal` — Callers

```
Production code: 0 direct callers for deal creation
  (promote_to_deal.py uses raw asyncpg, not DealService)
```

### Raw `deal.status =` / `deal.lifecycle_stage =` — Writers

```
backend/infrastructure/consumers/deal_context_resolution_consumer.py:141-142
  deal.status = "verification"
  deal.lifecycle_stage = "document_review"

backend/infrastructure/consumers/deal_accounting_consumer.py:128
  deal.lifecycle_stage = "ready_for_accounting"

backend/services/deal_service.py:85
  deal.status = new_status  ← DEAD CODE (never called)
```

---

## Appendix B: Status Field Completeness Matrix

| Table | Field | CHECK? | NOT NULL? | Default? | Completeness |
|-------|-------|:------:|:---------:|:--------:|:------------:|
| `deals` | `status` | ✅ `ck_deal_status` | ✅ | `'initiated'` (model) / `'negotiation'` (db) | ✅ (042a) |
| `deals` | `lifecycle_stage` | ⚠️ Migration exists (042b) | ⚠️ Migration exists (042b) | `'deal_candidate'` | ⚠️ Need `alembic upgrade` |
| `deal_workflows` | `current_stage` | ❌ | ❌ | `'LEAD'` | ❌ No validation |
| `deal_workflows` | `status` | ❌ | ❌ | `'active'` | ❌ No validation |
| `deal_document_packages` | `status` | ❌ | ❌ | — | ❌ No validation |
| `deal_document_packages` | `requirement_status` | ❌ | ❌ | — | ❌ No validation |
| `deal_slas` | `status` | ✅ `ck_sla_status` | ✅ | — | ✅ |
| `deal_actions` | `status` | ❌ | ❌ | `'pending'` | ❌ No validation |
| `deal_risk_assessments` | `risk_score` | ✅ `ck_deal_risk_assessments_score` | ✅ | — | ✅ |
| `deal_risk_assessments` | `risk_level` | ❌ | ❌ | — | ❌ No validation |
| `deal_health_snapshots` | `score` | ✅ `ck_health_score` | ✅ | — | ✅ |
