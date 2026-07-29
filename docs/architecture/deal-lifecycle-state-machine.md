# Deal Lifecycle State Machine — Architecture Discovery

**Stream A, Phase A3**  
**Date:** 2026-07-29  
**Status:** Discovery — no code changes  
**Branch:** `epic3-stream-a-lifecycle-hardening`

---

## 1. Executive Summary

The RealtorOS Deal lifecycle spans **two distinct state systems** that operate in parallel with no formal integration:

1. **Deal Aggregate** (`deals.status` + implicit `lifecycle_stage`) — the core deal state
2. **Document Intake Lifecycle** (`document_intake.status`) — the document pipeline feeding into deals

Additionally, three **supporting state-tracked aggregates** exist with their own lifecycle semantics:
- `deal_workflows` (current_stage, status)
- `deal_document_packages` (status, requirement_status)
- `deal_slas` (status)

The two systems have **conflicting CHECK constraints** and **divergent status machines** in code vs. database.

---

## 2. Status Fields Inventory

### 2.1 `deals.status` — Core Deal Status

| Source | Values |
|--------|--------|
| Model default | `"negotiation"` |
| Initial CHECK (migration 001) | `negotiation, contract_signing, deposit, legal_check, payment, closed, cancelled` |
| Override CHECK (migration 024) | `initiated, verification, mortgage, registration, closing, completed, cancelled` |
| DealService transitions | `negotiation → offer_made/cancelled → under_review/cancelled → approved/cancelled → closed/cancelled` |
| promote_to_deal (actual usage) | Sets `status = 'initiated'` |

**Critical finding:** Two conflicting CHECK constraints exist simultaneously:
- `valid_deal_status` (migration 001): 7 values — old model
- `ck_deal_status` (migration 024): 7 values — new model, *completely different set*

Only `'cancelled'` appears in both. Migration 024 uses `BEGIN ... EXCEPTION WHEN OTHERS THEN NULL` — meaning the second constraint silently fails if it already exists under a different name, leaving *both* in place. This creates a situation where:
- `'initiated'` passes `ck_deal_status` but fails `valid_deal_status` → can't insert
- `'negotiation'` passes `valid_deal_status` but fails `ck_deal_status` → can't insert  
- Only `'cancelled'` is valid under both

**The promote_to_deal endpoint writes `'initiated'`**, which means either one constraint has been dropped manually or the application is silently failing on that CHECK.

### 2.2 `deals.lifecycle_stage` — Implicit Product-Layer Stage

| Source | Values |
|--------|--------|
| LifecycleStage enum (promote_to_deal.py) | `deal_candidate, document_review, ready_for_accounting, completed` |
| In code (deals.sql queries) | Read from `deals.lifecycle_stage` column |
| Model | **NOT present in Deal model** — column exists in DB but not in SQLAlchemy mapper |

This is an informal field added to the `deals` table outside of Alembic (no migration creates it). It is never validated and has no CHECK constraint.

### 2.3 `deal_workflows.current_stage` — Architectural Stage

| Source | Values |
|--------|--------|
| Model default | `"LEAD"` |
| Architecture doc (deal_lifecycle_platform.md) | `LEAD → PROPERTY_SELECTION → NEGOTIATION → ADVANCE_PAYMENT → DOCUMENT_COLLECTION → BANK_APPROVAL → SIGNING → REGISTRATION → TRANSFER → CLOSED` |
| Playbook seed (migration 020) | `lead, inspection, negotiation, preparation, signing, registration, closing` (SALE_APARTMENT) |
| Actual usage | No transition validation exists |

### 2.4 `deal_workflows.status` — Workflow Instance Status

| Source | Values |
|--------|--------|
| Model default | `"active"` |
| Valid states | Implicit: `active` → `completed` / `cancelled` |

### 2.5 `deal_document_packages` — Two Status Fields

#### 2.5.1 `status` (package-level)
| Default | `"missing"` |
| Used values | `missing, pending, attached` |

#### 2.5.2 `requirement_status` (requirement-level)
| Enum | `requested, uploaded, verified, rejected, waived` |

### 2.6 `document_intake.status` — Document Pipeline Lifecycle

| Source | Values |
|--------|--------|
| VALID_TRANSITIONS (document_lifecycle.py) | `UPLOADED, VALIDATED, ACCEPTED, PROCESSING, ANALYZED, READY, ROUTED, ARCHIVED, REJECTED, FAILED, NEEDS_REVIEW` |
| Terminal | `ARCHIVED, REJECTED` |

### 2.7 `public.documents.status` — Legacy Document Status

| Source | Values |
|--------|--------|
| Initial CHECK (migration 001) | `pending, received, verified, expired, rejected` |
| promote_to_deal usage | Creates with `status = 'received'` |

### 2.8 Supporting Status Fields

| Table | Field | Values |
|-------|-------|--------|
| `deal_risk_assessments` | `risk_level` | `LOW, MEDIUM, HIGH, CRITICAL` |
| `deal_slas` | `status` | `pending, completed, breached, cancelled` (CHECK constraint) |
| `deal_actions` | `status` | `pending` (default) |
| `deal_checkpoints` | `is_completed` | boolean |
| `stakeholders` | `status` | `pending` (default) |
| `document_validations` | `validation_status` | `pending, validated, failed` |

---

## 3. State Diagram — Current (as implemented)

### 3.1 Deal Aggregate — Actual Status Flow

```
                                ┌──────────────────────────────────────┐
                                │         promote_to_deal               │
                                │   POST /documents/{id}/promote        │
                                └──────────────┬───────────────────────┘
                                               │
                                               ▼
                                        ┌─────────────┐
                                        │  initiated   │  ← lifecycle_stage = deal_candidate
                                        └──────┬──────┘
                                               │
                         ┌─────────────────────┤
                         │                     │
                         ▼                     ▼
              ┌──────────────────┐   ┌─────────────────┐
              │ DealContextRes   │   │   Bind to deal  │
              │ Consumer         │   │ POST bind-to-   │
              │ (document.ready) │   │ deal/{deal_id}  │
              └────────┬─────────┘   └─────────────────┘
                       │
                       ▼
              ┌──────────────────┐
              │ deal.accounting  │
              │ _ready event     │
              └────────┬─────────┘
                       │
                       ▼
              ┌──────────────────┐
              │ DealAccounting   │
              │ Consumer         │
              │ (creates READY    │
              │  accounting doc) │
              └──────────────────┘

   [No further transitions defined. lifecycle_stage changes to completed?
    No code path found for this.]
```

### 3.2 Document Intake Lifecycle

```
UPLOADED ──→ VALIDATED ──→ ACCEPTED ──→ PROCESSING ──→ ANALYZED ──→ READY ──→ ROUTED ──→ ARCHIVED
    │            │             │             │               │           │          │
    └─→ REJECTED └─→ REJECTED  └─→ FAILED    ├─→ FAILED      └─→ NEEDS   └─→ NEEDS  │
                                             ├─→ NEEDS           REVIEW      REVIEW   │
                                             │    REVIEW                              │
                                             └───────────────────────────────────────┘

   FAILED ──→ PROCESSING (retry)
   NEEDS_REVIEW ──→ PROCESSING | READY | ARCHIVED

   Terminal: ARCHIVED, REJECTED
```

### 3.3 DealService (Legacy) Status Machine

```
negotiation ──→ offer_made ──→ under_review ──→ approved ──→ closed
     │               │               │               │
     └──→ cancelled  └──→ cancelled  └──→ cancelled  └──→ cancelled

   Terminal: closed, cancelled
```

**Note:** This machine in `backend/services/deal_service.py` uses status values from the *old* CHECK constraint. It is never called by any route or consumer found in the codebase — appears to be dead code.

---

## 4. Transition Table

### 4.1 Deal Core Status Transitions

| From | Allowed → | Service/Owner | Trigger |
|------|-----------|---------------|---------|
| `None` (new) | → `initiated` | `promote_to_deal.py` | `POST /documents/{id}/promote-to-deal` (confidence ≥ 0.70) |
| `None` (new) | → `negotiation` | `DealService.create_deal()` | `POST /deals` (direct create) |
| `initiated` | → (none defined) | — | — |
| `negotiation` | → `offer_made`, `cancelled` | `DealService.change_status()` | Explicit API call (no route found) |
| `offer_made` | → `under_review`, `cancelled` | `DealService.change_status()` | Explicit API call |
| `under_review` | → `approved`, `cancelled` | `DealService.change_status()` | Explicit API call |
| `approved` | → `closed`, `cancelled` | `DealService.change_status()` | Explicit API call |
| `closed` | → (terminal) | — | — |
| `cancelled` | → (terminal) | — | — |

### 4.2 Document Intake Lifecycle Transitions

| From | Allowed → | Service/Owner | Trigger |
|------|-----------|---------------|---------|
| `None` (new) | → `UPLOADED` | `document_lifecycle.py` / `documents.py` | `POST /documents/upload` |
| `UPLOADED` | → `VALIDATED`, `REJECTED` | `documents.py` (`transition_document`) | `POST /documents/{id}/transition` |
| `VALIDATED` | → `ACCEPTED`, `REJECTED` | `documents.py` | `POST /documents/{id}/transition` |
| `ACCEPTED` | → `PROCESSING`, `FAILED` | `processing.py` | `POST /processing/pipelines/start/{doc_id}` |
| `PROCESSING` | → `ANALYZED`, `FAILED`, `NEEDS_REVIEW` | `processing.py` (pipeline result) | Pipeline completion |
| `ANALYZED` | → `READY`, `NEEDS_REVIEW` | `documents.py` (`mark_document_ready`) / `routing.py` | `POST /documents/{id}/mark-ready` |
| `READY` | → `ROUTED` | `routing.py` (`evaluate_routing`) | `POST /routing/documents/{id}/route` |
| `ROUTED` | → `ARCHIVED`, `NEEDS_REVIEW` | No explicit endpoint found | — |
| `FAILED` | → `PROCESSING` | `processing.py` | `POST /processing/pipelines/{id}/retry` |
| `NEEDS_REVIEW` | → `PROCESSING`, `READY`, `ARCHIVED` | Various | Manual intervention |

### 4.3 Deal-Document Bridge Transitions

| Transition | Service/Owner | Trigger |
|-----------|---------------|---------|
| `promoted_deal_id` set on `document_intake` | `promote_to_deal.py` | Deal creation from document |
| `document.ready` event emitted | `promote_to_deal.py` / `processing.py` | After document reaches READY |
| `DealContextResolutionConsumer` resolves property/clients | `deal_context_resolution_consumer.py` | Consumes `document.ready` |
| `deal.accounting_ready` event emitted | `deal_context_resolution_consumer.py` | After context resolution |
| `DealAccountingConsumer` creates AccountingDocument(READY) | `deal_accounting_consumer.py` | Consumes `deal.accounting_ready` |

### 4.4 Document Package Status Transitions

| From | Allowed → | Service/Owner | Trigger |
|------|-----------|---------------|---------|
| `None` (new) | → `attached` | `promote_to_deal.py` | Initial doc attachment to deal |
| `None` (new) | → `pending` | `promote_to_deal.py` | Unfulfilled requirement slot |
| `pending` | → `attached` | `promote_to_deal.py` (`bind_to_deal`) | Document matched to requirement |
| Any | `requirement_status` → `verified` | Same paths | Document verified |

---

## 5. Ownership (Bounded Contexts)

| Bounded Context | Aggregate | Status Fields | Owning Service(s) |
|----------------|-----------|---------------|-------------------|
| **Deal Management** | `Deal` | `status`, `lifecycle_stage` | `deal_service.py`, `promote_to_deal.py` |
| **Deal Workflow** | `DealWorkflow` | `current_stage`, `status` | No active service |
| **Document Intake** | `Document` (Product Layer) | `status`, `pipeline_stage` | `document_lifecycle.py`, `documents.py` |
| **Document Processing** | `Pipeline` | `status` | `processing.py` |
| **Document Routing** | `RoutingDecision` | `status` | `routing.py` |
| **Deal Accounting** | `AccountingDocument` | `status` | `deal_accounting_consumer.py` |
| **Deal Context** | Resolution | — | `deal_context_resolution_consumer.py` |
| **Document Packages** | `DealDocumentPackage` | `status`, `requirement_status` | `promote_to_deal.py` |
| **Risk** | `DealRiskAssessment` | `risk_level` | No active service |
| **SLA** | `DealSLA` | `status` | `deal_operations_services.py` |
| **Compliance** | `DealCheckpoint` | `is_completed` | No active service |
| **Operations** | `DealAction` | `status` | `deal_operations_services.py` |
| **Health** | `DealHealthSnapshot` | `score` | `deal_operations_services.py` |

### Cross-Context Communication

```
Document Intake context                Deal Management context             Accounting context
         │                                    │                               │
         │ document.ready                      │                               │
         ├────────────────────────────────────►│                               │
         │                                    │                               │
         │                      DealContextResolutionConsumer                 │
         │                      resolves Property + Clients                   │
         │                      emits deal.accounting_ready                  │
         │                                    │                               │
         │                                    ├──────────────────────────────►│
         │                                    │         DealAccountingConsumer│
         │                                    │         creates AccountingDoc │
```

---

## 6. Invariants (from code, not assumptions)

### 6.1 Database-Level Invariants

| Invariant | Source | Enforcement |
|-----------|--------|-------------|
| `deals.status` ∈ {negotiation, contract_signing, deposit, legal_check, payment, closed, cancelled} | migration 001, line 303 | CHECK `valid_deal_status` |
| `deals.status` ∈ {initiated, verification, mortgage, registration, closing, completed, cancelled} | migration 024, line 22 | CHECK `ck_deal_status` |
| **CONFLICT:** Both constraints active simultaneously | — | — |
| `documents.status` ∈ {pending, received, verified, expired, rejected} | migration 001, line 327 | CHECK `valid_document_status` |
| `deal_slas.status` ∈ {pending, completed, breached, cancelled} | migration 024, line 23 | CHECK `ck_sla_status` |
| `deal_risk_assessments.risk_score` ∈ [0, 100] | migration 024, line 17 | CHECK `ck_deal_risk_assessments_score` |
| `deal_health_snapshots.score` ∈ [0, 100] | migration 024, line 20 | CHECK `ck_health_score` |
| `deal_document_packages` UNIQUE (deal_id, requirement_id) | migration 012, line 83 | `uq_deal_doc_requirement` |
| `deal_checkpoints` UNIQUE (deal_id, checkpoint_key) | migration 009, line 39 | `uq_deal_checkpoint_key` |
| `deal` FK cascade: workflows, checkpoints, document_packages, actions → CASCADE on delete | migration 025 | FK constraints |

### 6.2 Code-Level Invariants

| Invariant | Source | Enforcement |
|-----------|--------|-------------|
| Document cannot skip VALIDATED | `document_lifecycle.py:30` | `VALID_TRANSITIONS` dict |
| Document in terminal state cannot transition | `document_lifecycle.py:97-98` | `transition_document()` check |
| Document must be ACCEPTED to start pipeline | `processing.py:57-61` | Explicit guard |
| Document must be ANALYZED to be marked READY | `document_lifecycle.py:130-136` | `ALLOWED_PRECURSORS` |
| Document already READY → 409 Conflict | `documents.py:229` | Idempotency guard |
| Deal promoted_deal_id is idempotent | `promote_to_deal.py:216-226` | Existing deal check |
| Confidence < 0.70 → manual classification | `promote_to_deal.py:236-238` | ConfidenceGate |
| Confidence 0.70-0.90 → review required | `promote_to_deal.py:238` | ConfidenceGate |
| Deal creation requires at least 1 participant | `deal_service.py:42` | ValidationError |
| Pipeline only retryable from FAILED | `processing.py:216-217` | Explicit guard |
| Business-level idempotency for accounting: (deal_id, source_type) | `deal_accounting_consumer.py:10` | Comment — code delegates to service |

### 6.3 Consumer-Level Invariants

| Invariant | Source | Enforcement |
|-----------|--------|-------------|
| DealContextResolution: no promoted_deal_id → skip (success) | `deal_context_resolution_consumer.py:194-200` | Returns success=True |
| DealContextResolution: AMBIGUOUS → success (not retry) | `deal_context_resolution_consumer.py:11` | Comment |
| DealAccounting: missing deal_id → skip (non-retryable) | `deal_accounting_consumer.py:83-88` | Logger + return |
| ConsumerStateRepository: dedup by (consumer_name, event_id) | BaseConsumer inheritance | Inherited |

---

## 7. Gap Analysis

### 7.1 Critical Issues

| # | Issue | Severity | Evidence |
|---|-------|----------|----------|
| G1 | **Two conflicting CHECK constraints on `deals.status`** — migration 001 and 024 define disjoint value sets. Only `'cancelled'` is in both. This means almost NO status value can be inserted into `deals` without violating one constraint. | **CRITICAL** | migration 001:303, migration 024:22 |
| G2 | **`lifecycle_stage` has no model mapping, migration, or constraint** — used in production code (`promote_to_deal.py:280`, `deal_resolution.py:158`, `uploads.py:362`) but has no known CREATE/ALTER migration, no CHECK constraint, and no SQLAlchemy column definition. | **HIGH** | Code references vs. model definition |
| G3 | **DealService status machine is disconnected from reality** — `deal_service.py` defines transitions for `negotiation → offer_made → under_review → approved → closed`, but the promote_to_deal endpoint creates deals with `status='initiated'`, and no route calls `DealService.change_status()`. | **HIGH** | `deal_service.py:16-23` vs. `promote_to_deal.py:280` |
| G4 | **No transition out of `initiated` status** — once a deal is created via promote-to-deal with `status='initiated'`, there is no code path to change it to any other status. The only transitions happen via consumers (context resolution, accounting) which don't change `deals.status`. | **HIGH** | Full codebase search |
| G5 | **Document intake vs. public.documents — two status systems** — `document_intake` has the formal lifecycle (11 states), while `public.documents` has a legacy 5-state system. `promote_to_deal.py` creates `public.documents` rows with `status='received'` but manages lifecycle through `document_intake`. | **MEDIUM** | `promote_to_deal.py:354-359` vs. migration 001:327 |
| G6 | **No `lifecycle_stage` transitions defined** — the field is set to `deal_candidate` on creation but has no defined path to `document_review`, `ready_for_accounting`, or `completed`. | **HIGH** | `promote_to_deal.py:282` |
| G7 | **Deal workflow stages defined in architecture but never validated** — The 10-stage pipeline (LEAD → ... → CLOSED) exists in documentation and migration seeds, but no code enforces transitions through it. | **MEDIUM** | migration 020 seeds, `deal_lifecycle_platform.md:64-67` |

### 7.2 Design Inconsistencies

| # | Issue | Severity | Evidence |
|---|-------|----------|----------|
| D1 | **DealService defines its own private status machine** that matches neither CHECK constraint | **MEDIUM** | `deal_service.py:16-23` |
| D2 | **DealDocumentPackage has two overlapping status fields** — `status` (missing/pending/attached) and `requirement_status` (requested/uploaded/verified/rejected/waived) overlap in semantics | **LOW** | `deal_document_package.py:20` and queries |
| D3 | **ROUTED → ARCHIVED transition has no endpoint** — `VALID_TRANSITIONS` lists it but no API or service calls it | **LOW** | `document_lifecycle.py:37` |
| D4 | **`public.documents` created with `status='received'`** — this is NOT in the VALID_TRANSITIONS of document_intake; it's a different table with a different lifecycle | **LOW** | `promote_to_deal.py:356` |

### 7.3 Missing Validation

| # | Missing | Where it should be |
|---|---------|-------------------|
| V1 | No validation that `lifecycle_stage` transitions are valid | Deal aggregate |
| V2 | No validation that `deal_workflows.current_stage` transitions follow the architected pipeline | DealWorkflow aggregate |
| V3 | No validation that a document with `promoted_deal_id` is in an appropriate state | Promote endpoint |
| V4 | No validation that a deal can be promoted only once (document-level idempotency is present, but deal-level isn't) | Promote endpoint |
| V5 | `deal_document_packages.status` has no CHECK constraint | Migration |
| V6 | `deal_workflows.status` has no CHECK constraint | Migration |
| V7 | `deal_actions.status` has no CHECK constraint | Migration |
| V8 | `document_intake.status` has no CHECK constraint | Migration |
| V9 | `document_intake.pipeline_stage` has no validation | Migration |

---

## 8. Terminal States

### 8.1 Deal Aggregate

| State | Terminal? | Evidence |
|-------|-----------|----------|
| `closed` | Yes (DealService) | `_ALLOWED_DEAL_STATUS_TRANSITIONS`: `"closed": set()` |
| `cancelled` | Yes (DealService) | `_ALLOWED_DEAL_STATUS_TRANSITIONS`: `"cancelled": set()` |
| `completed` | Yes (by CHECK constraint name, but no code enforces) | migration 024 CHECK constraint lists it as valid, but no transition targets it |
| `initiated` | **De facto terminal** — no code transitions away from it | Full codebase search |

### 8.2 Document Intake

| State | Terminal? | Evidence |
|-------|-----------|----------|
| `ARCHIVED` | Yes | `TERMINAL_STATES = {"ARCHIVED", "REJECTED"}` |
| `REJECTED` | Yes | `TERMINAL_STATES = {"ARCHIVED", "REJECTED"}` |

### 8.3 Other Aggregates

| Aggregate | Terminal States |
|-----------|----------------|
| `deal_workflows` | `completed`, `cancelled` (inferred from `completed_at` pattern) |
| `deal_slas` | `completed`, `breached`, `cancelled` |
| `deal_actions` | `completed`, `cancelled` (standard action lifecycle) |
| `deal_document_packages` | `verified` (when requirement fulfilled) |

---

## 9. Recommendations

### 9.1 Immediate (Bug-Fix Priority)

1. **Resolve conflicting CHECK constraints on `deals.status`** (G1)
   - Drop the old `valid_deal_status` constraint (migration 001 value set)
   - Keep only `ck_deal_status` (migration 024 value set)
   - Verify all existing data is compatible with the surviving constraint
   - **This is a data-integrity emergency** — the table may be uninsertable

2. **Add `lifecycle_stage` to the Deal model and create a migration** (G2)
   - Define the column in `backend/models/deal.py`
   - Add a CHECK constraint: `lifecycle_stage IN ('deal_candidate', 'document_review', 'ready_for_accounting', 'completed')`
   - Backfill existing rows

3. **Define clear Deal status transitions** (G4, G6)
   - Map `deals.status` values to allowed transitions
   - Define when `initiated` → `verification` → `mortgage` → `registration` → `closing` → `completed`
   - Wire these transitions to actual triggers (consumer completion, manual action)

### 9.2 Short-Term (Architecture Alignment)

4. **Retire or reconcile DealService status machine** (D1, G3)
   - If the `negotiation → ... → closed` machine is dead code: remove it
   - If it represents a valid alternative path: reconcile with the `initiated → ... → completed` path
   - Add explicit API endpoints for status transitions

5. **Add database-level CHECK constraints for all status fields** (V5-V9)
   - `deal_workflows.status`, `deal_document_packages.status`, `deal_actions.status`
   - `document_intake.status`
   - `deal_workflows.current_stage`

6. **Clarify document_intake vs. public.documents relationship** (G5)
   - Decide which table is the canonical source for document status
   - Align or clearly separate the two status systems

### 9.3 Long-Term (Clean Architecture)

7. **Implement a formal State Machine abstraction**
   - Single source of truth for all state transitions in the Deal domain
   - Could be a simple `StateMachine` class or use a library like `transitions`
   - Validate transitions at the aggregate boundary, not scattered across endpoints

8. **Add event sourcing for state transitions**
   - Every state change should produce a `DealStatusChanged` event
   - Timeline already exists (`deal_timeline_events`) — just needs wiring

9. **Consolidate `deal_document_packages` status fields**
   - Single status field instead of the overlapping `status` + `requirement_status` pair

---

## 10. Appendix: File Inventory

| File | Role |
|------|------|
| `backend/models/deal.py` | Deal aggregate model — `status` default "negotiation" |
| `backend/models/deal_workflow.py` | Workflow model — `current_stage`, `status` |
| `backend/models/deal_document_package.py` | Document package — `status`, `requirement_status` |
| `backend/models/deal_checkpoint.py` | Checkpoint — `is_completed` |
| `backend/models/deal_sla.py` | SLA — `status` (pending/completed/breached/cancelled) |
| `backend/models/deal_action.py` | Action — `status` |
| `backend/models/deal_risk_assessment.py` | Risk — `risk_level` |
| `backend/models/deal_health_snapshot.py` | Health — `score` |
| `backend/models/deal_timeline_event.py` | Timeline — `event_type` |
| `backend/api/routes/promote_to_deal.py` | Main deal creation + lifecycle triggers |
| `backend/api/routes/documents.py` | Document intake lifecycle (upload, transition, mark-ready) |
| `backend/api/routes/processing.py` | Pipeline start → ANALYZED/FAILED/NEEDS_REVIEW |
| `backend/api/routes/routing.py` | Document routing (ANALYZED → ROUTED) |
| `backend/api/routes/deal_resolution.py` | Read-only resolution (no state change) |
| `backend/services/document_lifecycle.py` | `VALID_TRANSITIONS`, `TERMINAL_STATES`, `transition_document()` |
| `backend/services/deal_service.py` | `_ALLOWED_DEAL_STATUS_TRANSITIONS` (legacy) |
| `backend/infrastructure/consumers/deal_context_resolution_consumer.py` | Consumes `document.ready` → resolves context |
| `backend/infrastructure/consumers/deal_accounting_consumer.py` | Consumes `deal.accounting_ready` → accounting doc |
| `backend/migrations/versions/001_initial_schema.py` | Original CHECK constraints |
| `backend/migrations/versions/009_add_deal_checkpoints_and_doc_reqs.py` | Checkpoints + requirements |
| `backend/migrations/versions/012_add_deal_workflow_and_doc_packages.py` | Workflow + packages |
| `backend/migrations/versions/020_add_deal_operations.py` | Operations, SLA, timeline, health, actions |
| `backend/migrations/versions/024_add_check_constraints.py` | Override CHECK constraints (conflict source) |
| `backend/migrations/versions/025_fk_lifecycle_hardening.py` | FK cascade fixes |
| `backend/migrations/versions/040_add_promoted_deal_id_to_document_intake.py` | Document→Deal bridge |
| `docs/architecture/deal_lifecycle_platform.md` | Architecture doc — 10-stage pipeline definition |
