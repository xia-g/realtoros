# Deal Lifecycle Remediation Proposal

**Stream A, Phase A4**  
**Date:** 2026-07-29  
**Status:** Proposal — design only, no code  
**Branch:** `epic3-stream-a-lifecycle-hardening`  
**Based on:** Phase A3 Discovery (`docs/architecture/deal-lifecycle-state-machine.md`)

---

## 1. Scope & Constraints

| Constraint | Rule |
|-----------|------|
| Canonical identity | `Deal.id` (UUID) — untouched |
| Event Backbone | `document.ready` + `deal.accounting_ready` — untouched |
| No code | Design-only proposal |
| No Event Sourcing | Keep mutable `deals.status`; timeline events for audit only |
| Bounded Context boundaries | Cross-context via events, not direct writes |

---

## 2. Decision: Canonical Lifecycle

### 2.1 Which lifecycle wins?

There are **three competing lifecycles** in the codebase:

| Lifecycle | Source | States | Status |
|-----------|--------|--------|--------|
| **A** — Legacy DealService | `deal_service.py:16-23` | `negotiation → offer_made → under_review → approved → closed` | **DEAD CODE** — no route calls `change_status()` |
| **B** — Migration 024 | `024_add_check_constraints.py:22` | `initiated → verification → mortgage → registration → closing → completed` (+ `cancelled`) | In the DB as CHECK `ck_deal_status`; but `initiated` is the only state ever written |
| **C** — Migration 001 | `001_initial_schema.py:303` | `negotiation, contract_signing, deposit, legal_check, payment, closed, cancelled` | In the DB as CHECK `valid_deal_status`; **conflicts with B** |

**Decision: Lifecycle B (migration 024) is canonical.** Rationale:

1. It is the *newer* constraint (024 > 001), representing the intended target state
2. It matches the *actual* code — `promote_to_deal.py:282` writes `status = 'initiated'`
3. Lifecycle A (`negotiation → ... → closed`) is dead code: `DealService.change_status()` is never called by any route or consumer
4. The 10-stage architectural pipeline in `deal_lifecycle_platform.md` (`LEAD → ... → CLOSED`) maps naturally onto B's states

### 2.2 Two-Tier Lifecycle: `status` + `lifecycle_stage`

The Deal aggregate uses **two orthogonal dimensions**:

| Dimension | Field | Purpose | Semantics |
|-----------|-------|---------|-----------|
| **Legal/Transactional** | `deals.status` | Where the deal is in the legal process | `initiated → verification → mortgage → registration → closing → completed` |
| **Product/Business** | `deals.lifecycle_stage` | Business readiness of the deal | `deal_candidate → document_review → ready_for_accounting → completed` |

They are independent but correlated — advancing one typically implies the other is ready to advance:

```
status dimension:          initiated ──→ verification ──→ mortgage ──→ registration ──→ closing ──→ completed
                                 │            │               │              │              │
lifecycle_stage dimension: deal_candidate ─→ document_review ────→ ready_for_accounting ────→ completed
```

The `DealWorkflow.current_stage` (10-stage pipeline) maps onto `status` clusters:

| Workflow Stage | Maps to `deals.status` |
|---------------|----------------------|
| LEAD, PROPERTY_SELECTION, NEGOTIATION | `initiated` |
| ADVANCE_PAYMENT, DOCUMENT_COLLECTION | `verification` |
| BANK_APPROVAL | `mortgage` |
| SIGNING | `registration` |
| REGISTRATION, TRANSFER | `closing` |
| CLOSED | `completed` |

---

## 3. Proposed Transition Graph

### 3.1 `deals.status` — Canonical Transitions

```
                    ┌──────────┐
                    │   None   │  (new deal creation)
                    └────┬─────┘
                         │
                         ▼
                    ┌──────────┐
              ┌────│initiated │──────────────────────┐
              │    └────┬─────┘                      │
              │         │ context resolved            │
              │         │ (DealContextResolution      │
              │         │  Consumer)                  │
              │         ▼                             │
              │    ┌──────────┐                      │
              │    │verification│                     │
              │    └────┬─────┘                      │
              │         │ all doc requirements        │
              │         │ verified / waived           │
              │         ▼                             │
              │    ┌──────────┐                      │
              │    │ mortgage  │                      │
              │    └────┬─────┘                      │
              │         │ bank approval (or skip      │
              │         │ if no mortgage)             │
              │         ▼                             │
              │    ┌──────────┐                      │
              │    │registration│                     │
              │    └────┬─────┘                      │
              │         │ registration complete       │
              │         ▼                             │
              │    ┌──────────┐                      │
              │    │ closing  │                      │
              │    └────┬─────┘                      │
              │         │ funds transferred,          │
              │         │ all parties settled         │
              │         ▼                             │
              │    ┌──────────┐                      │
              │    │completed │  ← terminal           │
              │    └──────────┘                      │
              │                                      │
              └────►  cancelled  ◄─── (from any) ────┘
                      (terminal)
```

**Allowed transitions (explicit):**

| From | To | Trigger |
|------|----|---------|
| `None` (new) | `initiated` | `promote_to_deal` or direct `POST /deals` |
| `initiated` | `verification` | DealContextResolutionConsumer success |
| `initiated` | `cancelled` | Manual cancel |
| `verification` | `mortgage` | All requirements verified/waived |
| `verification` | `cancelled` | Manual cancel |
| `mortgage` | `registration` | Bank approval received; SKIP if no mortgage needed |
| `mortgage` | `cancelled` | Manual cancel |
| `registration` | `closing` | Registration complete |
| `registration` | `cancelled` | Manual cancel |
| `closing` | `completed` | All funds settled; final step |
| `closing` | `cancelled` | Manual cancel |
| `completed` | — | TERMINAL |
| `cancelled` | — | TERMINAL |

**Skip-allowed transitions** (for deals that don't need certain stages):

| From | To | Condition |
|------|----|-----------|
| `verification` | `registration` | No mortgage involved (cash deal) |
| `mortgage` | `closing` | Registration not required (rare) |

### 3.2 `lifecycle_stage` — Product-Layer Transitions

```
deal_candidate ──→ document_review ──→ ready_for_accounting ──→ completed
```

| From | To | Trigger |
|------|----|---------|
| `None` (new) | `deal_candidate` | `promote_to_deal` |
| `deal_candidate` | `document_review` | DealContextResolutionConsumer success |
| `document_review` | `ready_for_accounting` | DealAccountingConsumer creates AccountingDocument in READY |
| `ready_for_accounting` | `completed` | `deals.status` reaches `completed` |

### 3.3 Document Intake Lifecycle — No Changes

The document intake lifecycle (`UPLOADED → VALIDATED → ACCEPTED → PROCESSING → ANALYZED → READY → ROUTED → ARCHIVED`) is well-defined, has `VALID_TRANSITIONS` enforced in code, and is independently owned by the Document Intake bounded context. It requires **no changes** for this remediation.

---

## 4. As-Is → To-Be Mapping

### 4.1 What Changes

| # | Item | As-Is | To-Be |
|---|------|-------|-------|
| 1 | CHECK constraints | Two conflicting CHECKs (`valid_deal_status` + `ck_deal_status`) | Single CHECK: `ck_deal_status` only. Drop `valid_deal_status`. |
| 2 | DealService state machine | `negotiation → offer_made → under_review → approved → closed` (dead code) | **Remove** `_ALLOWED_DEAL_STATUS_TRANSITIONS` and `change_status()`. Replace with `DealLifecycleService` owning canonical transitions. |
| 3 | `lifecycle_stage` column | No model mapping, no CHECK, no migration; used only in raw SQL | Add to Deal model. Add CHECK constraint. Add transition validation. |
| 4 | `initiated → *` transitions | None defined; `initiated` is de facto terminal | Defined transitions to `verification` (consumer-driven) and `cancelled` (manual) |
| 5 | Consumer status updates | Consumers don't update `deals.status` or `lifecycle_stage` | DealContextResolutionConsumer: sets `status=verification`, `lifecycle_stage=document_review` on success. DealAccountingConsumer: sets `lifecycle_stage=ready_for_accounting`. |
| 6 | `DealStageTransition` table | Exists but never written to | Write transitions on status change for audit trail |
| 7 | `DealWorkflow.current_stage` | Default "LEAD", no transitions enforced | Map to `deals.status` clusters; validate against allowed stages |
| 8 | DealStatusChanged event | Not emitted | Emit `deal.status_changed` on every `deals.status` transition via event bus |

### 4.2 What Stays the Same

| # | Item | Decision | Rationale |
|---|------|----------|-----------|
| 1 | Event Backbone | **Untouched** | `document.ready → document.ready` and `deal.accounting_ready` chain is correctly wired. Only consumers need to also update deal state (they already have the Deal reference). |
| 2 | Canonical identity (`Deal.id`) | **Untouched** | UUID, immutable |
| 3 | Document Intake lifecycle | **Untouched** | Independently valid; no conflicts |
| 4 | `deal_workflows.status` | **Untouched** | Simple `active → completed/cancelled` — works |
| 5 | `deal_slas.status` | **Untouched** | `pending → completed/breached/cancelled` — works |
| 6 | `deal_risk_assessments` | **Untouched** | `LOW/MEDIUM/HIGH/CRITICAL` — works |
| 7 | FK cascade policies (migration 025) | **Untouched** | Correctly wired |
| 8 | Business events table | **Untouched** | Append-only invariant preserved |

---

## 5. Bounded Context Transition Ownership

| Bounded Context | Owns Transition | Mechanism |
|----------------|----------------|-----------|
| **Deal Management** | `None → initiated` | `promote_to_deal` endpoint + `POST /deals` |
| **Deal Management** | `* → cancelled` | Manual cancel endpoint |
| **Deal Management** | `verification → mortgage`, `mortgage → registration`, `registration → closing`, `closing → completed` | Manual advance endpoints (for now; future: automated via workflow engine) |
| **Deal Context** | `initiated → verification` + `deal_candidate → document_review` | `DealContextResolutionConsumer` on `document.ready` |
| **Deal Accounting** | `document_review → ready_for_accounting` | `DealAccountingConsumer` on success |
| **Deal Management** | `ready_for_accounting → completed` (lifecycle_stage) | Triggered when `deals.status` reaches `completed` |
| **Deal Workflow** | `current_stage` mapping | Read-only projection from `deals.status` + manual stage advance |

### Cross-Context Communication (unchanged + additions in **bold**)

```
Document Intake                   Deal Management                  Deal Accounting
     │                                  │                               │
     │ document.ready                    │                               │
     ├─────────────────────────────────►│                               │
     │                                  │                               │
     │                    DealContextResolutionConsumer                  │
     │                    resolves Property + Clients                    │
     │                    **sets status=verification**                  │
     │                    **sets lifecycle_stage=document_review**      │
     │                    emits deal.accounting_ready                   │
     │                                  │                               │
     │                                  ├──────────────────────────────►│
     │                                  │         DealAccountingConsumer│
     │                                  │         creates AccountingDoc │
     │                                  │         **sets lifecycle_     │
     │                                  │          stage=ready_for_     │
     │                                  │          accounting**         │
     │                                  │                               │
     │                                  │  Manual advance (API):        │
     │                                  │  verification→mortgage→       │
     │                                  │  registration→closing→        │
     │                                  │  completed                    │
```

---

## 6. Minimal Set of Changes

### Phase 1: Database Integrity (Critical — P0)

| Change | Migration | Risk |
|--------|-----------|------|
| Drop `valid_deal_status` CHECK | New migration | **Verify existing data**: ensure no rows have old status values. If any `negotiation`/`contract_signing`/etc. exist, migrate them to `initiated` |
| Ensure `ck_deal_status` is active | Re-run constraint add if it was silently skipped | Idempotent `DO $$ BEGIN ... EXCEPTION` block |
| Add `lifecycle_stage` CHECK | New migration: `CHECK (lifecycle_stage IN ('deal_candidate', 'document_review', 'ready_for_accounting', 'completed'))` | Backfill existing rows: all deals currently have `deal_candidate` (from code) |

### Phase 2: Model & Service Alignment (P1)

| Change | Files | Notes |
|--------|-------|-------|
| Add `lifecycle_stage` to Deal model | `backend/models/deal.py` | `Mapped[str]` with `default='deal_candidate'` |
| Remove `_ALLOWED_DEAL_STATUS_TRANSITIONS` | `backend/services/deal_service.py` | Delete lines 16-23. Deleted `change_status()` method. |
| Create `DealLifecycleService` | New file: `backend/services/deal_lifecycle_service.py` | Single source of truth for allowed transitions. Methods: `advance_status(deal, new_status)`, `cancel(deal)`, `can_transition(deal, target) -> bool` |
| Add `deal.status_changed` event type | `backend/core/domain_events.py` | `EVENT_DEAL_STATUS_CHANGED = "deal.status_changed"` |
| Wire `deal.status_changed` → `deal_timeline_events` | `DealLifecycleService` | Append timeline event on every status change |

### Phase 3: Consumer Wiring (P1)

| Change | Files | Notes |
|--------|-------|-------|
| DealContextResolutionConsumer updates deal | `backend/infrastructure/consumers/deal_context_resolution_consumer.py` | After successful resolution: `deal.status = 'verification'`, `deal.lifecycle_stage = 'document_review'`, `await session.flush()` |
| DealAccountingConsumer updates deal | `backend/infrastructure/consumers/deal_accounting_consumer.py` | After successful AccountingDocument creation: `deal.lifecycle_stage = 'ready_for_accounting'`, `await session.flush()` |

### Phase 4: Manual Advance Endpoints (P2)

| Change | Files | Notes |
|--------|-------|-------|
| `POST /deals/{id}/advance` | `backend/api/deals.py` | Body: `{"target_status": "mortgage"}`. Validates via `DealLifecycleService.can_transition()`. |
| `POST /deals/{id}/cancel` | `backend/api/deals.py` | Sets status to `cancelled`. Validates deal is not already terminal. |

### Phase 5: DealWorkflow Integration (P3)

| Change | Files | Notes |
|--------|-------|-------|
| Map `deal_workflows.current_stage` to `deals.status` | New migration or service method | Each time `deals.status` changes, update corresponding `current_stage` if it falls into a new cluster |
| Write `DealStageTransition` rows | `DealLifecycleService` | Record `from_stage`, `to_stage`, `transitioned_by`, `conditions_met` |

### Summary Table

| Phase | Changes count | Files touched | Migrations |
|-------|--------------|---------------|------------|
| P0 — DB Integrity | 2 | 1 new migration | 1 |
| P1 — Model & Service | 4 | 3 (1 new, 2 modified) | 1 (lifecycle_stage column + CHECK) |
| P2 — Consumer Wiring | 2 | 2 modified | 0 |
| P3 — Manual Endpoints | 2 | 1 modified | 0 |
| P4 — Workflow Integration | 2 | 1 (1 new/modified) | 0 |
| **Total** | **12** | **~7 files** | **2 migrations** |

---

## 7. Backward Compatibility Assessment

### 7.1 Database Compatibility

| Concern | Impact | Mitigation |
|---------|--------|------------|
| Existing deals with old status values (`negotiation`, `contract_signing`, etc.) | **POTENTIALLY BLOCKING** | Pre-migration check: `SELECT COUNT(*) FROM deals WHERE status NOT IN ('initiated', 'verification', 'mortgage', 'registration', 'closing', 'completed', 'cancelled')`. If any found → map to `initiated` (old deals can be restarted). |
| `lifecycle_stage` NULL for existing rows | **BLOCKING** | Backfill to `'deal_candidate'` before adding NOT NULL + CHECK. All existing deals were created by `promote_to_deal` which writes `'deal_candidate'`. |
| `deal_workflows` with no `current_stage` | None | Has `default='LEAD'` |

### 7.2 API Compatibility

| Endpoint | As-Is | To-Be | Compatible? |
|----------|-------|-------|-------------|
| `POST /documents/{id}/promote-to-deal` | Returns `{"deal_stage": "deal_candidate"}` | Same | ✅ |
| `GET /deals/{id}` | Returns `status` + raw `lifecycle_stage` | Same | ✅ |
| `POST /documents/{id}/bind-to-deal/{deal_id}` | Binds document, no status check | Add guard: only if not terminal | ✅ additive |
| `GET /deals/{id}/timeline` | Returns timeline events | More events (status changes) | ✅ additive |
| `DealService.change_status()` | Exists but unused | Removed | ⚠️ Removing dead code — no callers |

### 7.3 Consumer Compatibility

| Consumer | As-Is | To-Be | Compatible? |
|----------|-------|-------|-------------|
| `DealContextResolutionConsumer` | Reads Deal, resolves, commits | Same + writes `status='verification'` | ✅ additive |
| `DealAccountingConsumer` | Creates AccountingDocument | Same + writes `lifecycle_stage='ready_for_accounting'` | ✅ additive |

### 7.4 Event Backbone Compatibility

| Event | As-Is | To-Be | Compatible? |
|-------|-------|-------|-------------|
| `document.ready` | Emitted by promote_to_deal | Same payload, same emitter | ✅ |
| `deal.accounting_ready` | Emitted by DealContextResolutionConsumer | Same payload, same emitter | ✅ |
| `deal.status_changed` | **Not emitted** | New event type | ✅ additive — no existing consumers |

**Overall backward compatibility verdict: COMPATIBLE with minimal risk.** All changes are additive or remove dead code. The only risk is existing data with old status values — a pre-migration audit handles this.

---

## 8. ADR Required?

### Answer: **YES — ADR is required.**

### Rationale:

1. **Architecture decision** — Choosing canonical lifecycle B over A and C is a decision that affects the Deal aggregate's fundamental state model. Per ADR-001, business events and state transitions are architecture-level decisions.

2. **Cross-context impact** — Changes affect at least 4 bounded contexts (Deal Management, Deal Context, Deal Accounting, Document Intake). The decision about which bounded context owns which transition needs formal documentation.

3. **Data migration** — Dropping `valid_deal_status` and adding `lifecycle_stage` with CHECK requires a data migration that could fail if existing data is incompatible. An ADR documents the migration strategy.

4. **Reversible decision?** — Partially. The CHECK constraint fix is one-way (can't undo without restoring old constraint). The status machine choice can be changed later, but downstream consumers will rely on the chosen status values.

5. **Precedent** — The project already has ADRs for Event Backbone (ADR-001), Rules (ADR-003), and multi-org isolation (ADR-005). A deal lifecycle decision is of comparable significance.

### Proposed ADR:

**ADR-NNN: Deal Lifecycle — Canonical Status Machine and Transition Ownership**

- **Status:** Proposed
- **Decision:** `deals.status` canonical values: `initiated, verification, mortgage, registration, closing, completed, cancelled`. Transitions owned by named bounded contexts. `lifecycle_stage` as orthogonal product-layer dimension.
- **Supersedes:** Implicit lifecycle from migration 001 (`valid_deal_status` CHECK) and dead code in `DealService._ALLOWED_DEAL_STATUS_TRANSITIONS`.
- **Consequences:** DealService legacy machine retired. New `DealLifecycleService` as single source of truth. Consumers become co-owners of transition logic.

---

## 9. Risks & Mitigations

| Risk | Likelihood | Impact | Mitigation |
|------|-----------|--------|------------|
| Existing data with old status values breaks new CHECK | Medium | High | Pre-migration audit query; map old → `initiated` |
| `lifecycle_stage` NULLs in existing rows | Low | Medium | All existing deals have `deal_candidate` (code writes it); verify before migration |
| Consumer writes to Deal aggregate violate DDD aggregate boundary | Low | Medium | Consumers use `DealLifecycleService.advance_status()` — not raw attribute writes |
| `mortgage` skip path creates orphaned workflow stages | Low | Low | Explicit `SKIP: no mortgage` condition in `conditions_met` flag |
| `DealService` dead code removal breaks undiscovered callers | Low | Medium | Code search confirms zero callers; if discovered, restore as thin wrapper over new service |

---

## 10. Design Principles Applied

| Principle | Application |
|-----------|-------------|
| **Event Backbone (ADR-001)** | `document.ready → deal.accounting_ready` chain preserved; new `deal.status_changed` added without modifying existing events |
| **Append-only audit** | `deal_timeline_events` + `DealStageTransition` rows on every status change |
| **Bounded Context ownership** | Each transition owned by exactly one context; cross-context via events |
| **Idempotency** | `deal.status_changed` event consumers use consumer-processed-events dedup; status transitions are idempotent (setting same status is a no-op) |
| **Fail-open on ambiguity** | DealContextResolutionConsumer already treats AMBIGUOUS as success; status advances on RESOLVED only |

---

## Appendix A: Transition Ownership Matrix

| Transition | Owner Context | Service | Trigger Type |
|-----------|--------------|---------|-------------|
| `None → initiated` | Deal Management | `promote_to_deal.py` / `DealLifecycleService` | API call |
| `initiated → verification` | Deal Context | `DealContextResolutionConsumer` | Event: `document.ready` |
| `deal_candidate → document_review` | Deal Context | `DealContextResolutionConsumer` | Event: `document.ready` |
| `document_review → ready_for_accounting` | Deal Accounting | `DealAccountingConsumer` | Event: `deal.accounting_ready` |
| `verification → mortgage` | Deal Management | `DealLifecycleService` | Manual API |
| `mortgage → registration` | Deal Management | `DealLifecycleService` | Manual API |
| `registration → closing` | Deal Management | `DealLifecycleService` | Manual API |
| `closing → completed` | Deal Management | `DealLifecycleService` | Manual API |
| `ready_for_accounting → completed` | Deal Management | `DealLifecycleService` | Auto on `deals.status = completed` |
| `* → cancelled` | Deal Management | `DealLifecycleService` | Manual API |
| `verification → registration` (skip) | Deal Management | `DealLifecycleService` | Manual API (with `skip_mortgage` flag) |

## Appendix B: File Impact Summary

| File | Action | Phase |
|------|--------|-------|
| `backend/models/deal.py` | Add `lifecycle_stage` column | P1 |
| `backend/services/deal_service.py` | Remove `_ALLOWED_DEAL_STATUS_TRANSITIONS` + `change_status()` | P1 |
| `backend/services/deal_lifecycle_service.py` | **NEW** — canonical transition validation | P1 |
| `backend/core/domain_events.py` | Add `EVENT_DEAL_STATUS_CHANGED` | P1 |
| `backend/infrastructure/consumers/deal_context_resolution_consumer.py` | Add status + lifecycle_stage updates | P2 |
| `backend/infrastructure/consumers/deal_accounting_consumer.py` | Add lifecycle_stage update | P2 |
| `backend/api/deals.py` | Add `advance` + `cancel` endpoints | P3 |
| New migration | Drop `valid_deal_status`, add `lifecycle_stage` CHECK | P0 |
| New migration | `lifecycle_stage` column + backfill | P1 |
| `docs/adr/ADR-NNN-deal-lifecycle-canonical.md` | **NEW ADR** | P0 |
