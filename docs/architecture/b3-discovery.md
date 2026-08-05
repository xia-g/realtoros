# B3 Phase 0 — Architecture Discovery: Business Workflows

**Date:** 2026-07-31  
**Status:** Complete  
**Baseline:** B1+B2 complete, B3 readiness GO  
**Context:** Program B Stream 3 — первый стрим создающий продуктовую функциональность на основе Deal Lifecycle (B1) и Organization Domain (B2).

> **Note:** Код не пишется. Это чисто архитектурный анализ текущего состояния и контрактов для B3.

---

## 1. Executive Summary

B3 активирует три бизнес-воркфлоу: **Mortgage** (ипотека), **Registration** (регистрация), **Closing** (закрытие сделки). Фундамент уже существует:

- **DealLifecycleService** — каноническая машина состояний `deals.status` (`initiated → verification → mortgage → registration → closing → completed`)
- **DealWorkflow** — 10-стадийный пайплайн (`LEAD → ... → CLOSED`)
- **DealCheckpoint** — чекпоинты с уникальным ключом на стадию
- **DealSLA** — SLA-дедлайны с CHECK constraint `(pending, completed, breached, cancelled)`
- **DealPlaybook / DealPlaybookStage / DealPlaybookCheckpoint** — формализованные процессы по типам сделок
- **Event Backbone** — `deal.status_changed` эмитится через `DealLifecycleService`, потребляется `DealTimelineConsumer`
- **ComplianceService** — full logic (328 строк), статические карты чекпоинтов и документов для `SALE_APARTMENT`, `MORTGAGE`, `RENT`

Что нужно построить в B3:

| Workflow | Что уже есть | Что нужно |
|----------|-------------|-----------|
| **Mortgage** | Playbook stages (`BANK_APPROVAL`), ComplianceService.MORTGAGE карта, SLA infrastructure, DealLifecycleService.`mortgage` статус | Bank approval tracking, income verification, insurance, mortgage-specific state machine |
| **Registration** | Playbook stages (`REGISTRATION`), ComplianceService.REGISTRATION гейт, `check_registration_readiness()`, SLA infrastructure, DealLifecycleService.`registration` статус | Rosreestr submission tracking, document package generation, external integration boundaries |
| **Closing** | DealLifecycleService.`closing` → `completed` transition, `REQUIRED_CHECKPOINTS[closing→completed] = ["funds_transferred"]`, SLA infrastructure | Final checklist, financial settlement, deal completion workflow |

---

## 2. Workflow Ownership Matrix

### 2.1 Mortgage Workflow

| Dimension | Value |
|-----------|-------|
| **Bounded Context** | Deal Management (Product Layer) |
| **Owning Aggregate** | `Deal` (status = `mortgage`) + `DealWorkflow` (current_stage = `BANK_APPROVAL`) |
| **Owning Service** | `DealLifecycleService` (status transitions), `WorkflowService` (stage advance), `ComplianceService` (gating) |

**Input Events:**

| Event | Source | Purpose |
|-------|--------|---------|
| `deal.status_changed` (→ `mortgage`) | `DealLifecycleService.transition()` | Triggers mortgage workflow activation |
| `document.ready` | Document Intake → Event Backbone | Bank approval documents, income proof, insurance policy |
| `checkpoint.completed` (bank_documents) | `CheckpointService` (to build) | Pre-condition for BANK_APPROVAL → SIGNING |

**Output Events:**

| Event | Target | Purpose |
|-------|--------|---------|
| `deal.status_changed` (`mortgage` → `registration`) | Event Backbone → `DealTimelineConsumer` | Mortgage phase complete, registration starts |
| `deal.mortgage_approved` | Event Backbone (new) | Bank approval confirmed — triggers downstream registration readiness |
| `sla.breached` | Event Backbone (new) | Mortgage deadlines exceeded → escalation trigger |

**State Transitions (deal.status):**

```
initiated → verification → mortgage → registration → closing → completed
                              ↑
                         [mortgage phase]
                         ├── bank_approval_pending
                         ├── income_verified
                         ├── insurance_obtained
                         └── mortgage_approved → registration
```

**DealWorkflow.current_stage path:**

```
... → DOCUMENT_COLLECTION → BANK_APPROVAL → SIGNING → ...
                              ↑
                         [mortgage workflow]
```

**Checkpoints required:**

| From → To | Checkpoint | Service |
|-----------|-----------|---------|
| `verification` → `mortgage` | `document_verification` | `CheckpointService` |
| `mortgage` → `registration` | `bank_confirmation` | `CheckpointService` |

**Persistence:**

| Entity | Table | Status |
|--------|-------|:------:|
| Deal status | `deals.status` | ✅ Exists |
| Workflow stage | `deal_workflows.current_stage` | ✅ Exists |
| Stage transitions | `deal_stage_transitions` | ✅ Audit trail |
| SLA deadlines | `deal_slas` (stage_key=`BANK_APPROVAL`, sla_type=`stage`) | ✅ Model exists |
| Mortgage-specific checkpoints | `deal_checkpoints` (checkpoint_key=`bank_confirmation`, `income_confirmed`, `insurance_obtained`) | ✅ Model exists, ⚠️ Not created from playbook |
| Playbook definition | `deal_playbooks` (code=`SALE_MORTGAGE`), `deal_playbook_stages`, `deal_playbook_checkpoints` | ✅ Seed data exists |

---

### 2.2 Registration Workflow

| Dimension | Value |
|-----------|-------|
| **Bounded Context** | Deal Management (Product Layer) + Registration (new sub-context) |
| **Owning Aggregate** | `Deal` (status = `registration`) + `DealWorkflow` (current_stage = `REGISTRATION`) |
| **Owning Service** | `DealLifecycleService`, `WorkflowService`, `ComplianceService.check_registration_readiness()` |

**Input Events:**

| Event | Source | Purpose |
|-------|--------|---------|
| `deal.status_changed` (→ `registration`) | `DealLifecycleService.transition()` | Triggers registration workflow |
| `document.ready` (EGRN extract, consent forms) | Document Intake → Event Backbone | Required documents for Rosreestr submission |
| `checkpoint.completed` (registration_submitted) | `CheckpointService` (to build) | Rosreestr application filed |

**Output Events:**

| Event | Target | Purpose |
|-------|--------|---------|
| `deal.status_changed` (`registration` → `closing`) | Event Backbone → `DealTimelineConsumer` | Registration complete, closing starts |
| `deal.registration_submitted` | Event Backbone (new) | Rosreestr application filed — triggers monitoring |
| `sla.breached` | Event Backbone (new) | Registration deadlines exceeded |

**State Transitions (deal.status):**

```
mortgage → registration → closing → completed
              ↑
         [registration phase]
         ├── documents_collected
         ├── submitted_to_rosreestr
         ├── under_review
         └── registered → closing
```

**DealWorkflow.current_stage path:**

```
... → SIGNING → REGISTRATION → TRANSFER → CLOSED
                   ↑
              [registration workflow]
```

**Checkpoints required:**

| From → To | Checkpoint | Service |
|-----------|-----------|---------|
| `registration` → `closing` | `registration_submitted` | `CheckpointService` |

**Persistence:**

| Entity | Table | Status |
|--------|-------|:------:|
| Deal status | `deals.status` | ✅ Exists |
| Registration checkpoints | `deal_checkpoints` (checkpoint_key=`rosreestr_submitted`, `registration_completed`) | ✅ Model exists |
| SLA deadlines | `deal_slas` (stage_key=`REGISTRATION`, sla_days from playbook) | ✅ Model exists |
| Compliance readiness | `ComplianceService.check_registration_readiness()` checks contract + passports + EGRN | ✅ Logic exists (static) |
| Playbook definition | `deal_playbooks` (code=`SALE_APARTMENT`), stages=`REGISTRATION` with checkpoints | ✅ Seed data exists |

---

### 2.3 Closing Workflow

| Dimension | Value |
|-----------|-------|
| **Bounded Context** | Deal Management (Product Layer) + Accounting (cross-context) |
| **Owning Aggregate** | `Deal` (status = `closing`) + `DealWorkflow` (current_stage = `TRANSFER` or terminal) |
| **Owning Service** | `DealLifecycleService`, `WorkflowService`, `DealAccountingConsumer` |

**Input Events:**

| Event | Source | Purpose |
|-------|--------|---------|
| `deal.status_changed` (→ `closing`) | `DealLifecycleService.transition()` | Triggers closing workflow |
| `deal.accounting_ready` | DCR Consumer → Event Backbone | Financial data confirmed, triggers accounting |
| `checkpoint.completed` (funds_transferred) | `CheckpointService` (to build) | Final financial settlement verified |
| `deal.updated` | DCR Consumer | Context updates post-resolution |

**Output Events:**

| Event | Target | Purpose |
|-------|--------|---------|
| `deal.status_changed` (`closing` → `completed`) | Event Backbone → `DealTimelineConsumer` | Deal finalized |
| `deal.completed` | Event Backbone (new) | Terminal event for analytics/archiving |

**State Transitions (deal.status):**

```
registration → closing → completed (terminal)
                  ↑
             [closing phase]
             ├── funds_transferred
             ├── documents_verified
             └── completed
```

**DealWorkflow.current_stage path:**

```
... → REGISTRATION → TRANSFER → CLOSED
                       ↑          ↑
                  [closing starts, ends here]
```

**Checkpoints required:**

| From → To | Checkpoint | Service |
|-----------|-----------|---------|
| `closing` → `completed` | `funds_transferred` | `CheckpointService` |

**Persistence:**

| Entity | Table | Status |
|--------|-------|:------:|
| Deal status (terminal) | `deals.status` ∈ {completed, cancelled} | ✅ Model + constraint |
| Timeline events | `deal_timeline_events` | ✅ `DealTimelineConsumer` records status changes |
| Final checklist | `deal_checkpoints` (checkpoint_key=`funds_transferred`) | ✅ Model exists |
| Accounting documents | `accounting.documents` (via DealAccountingConsumer) | ✅ `accounting_ready` flow exists |
| Workflow completion | `deal_workflows.completed_at` + `status='completed'` | ✅ Set by `WorkflowService.advance_stage()` |

---

## 3. Capability Matrix

| Workflow | Checkpoints | SLA | Compliance Gate | Status |
|----------|:-----------:|:---:|:---------------:|:------:|
| **Mortgage** | 🟡 Model exists, not wired from playbook | 🟡 `SLAService.create_sla` exists, not triggered on `deal.status_changed→mortgage` | 🟡 `ComplianceService.MORTGAGE` static map exists, not gating transitions | **Planned** |
| **Registration** | 🟡 `rosreestr_submitted`, `registration_completed` defined in ComplianceService, not wired | 🟡 SLA model exists, not auto-created | 🟡 `check_registration_readiness()` logic exists, not gating `mortgage→registration` | **Planned** |
| **Closing** | 🟡 `funds_transferred` in `REQUIRED_CHECKPOINTS`, not checked on transition | ⚪ No SLA defined | 🟡 No compliance gate yet | **Planned** |

**Legend:**
- ✅ Ready — implemented, verified, wired
- 🟡 Partial — model/logic exists, not wired end-to-end
- ⚪ Not Started — needs design + implementation
- 🔴 Blocked — blocked by upstream dependency

### Required Actions per Workflow

| # | Action | Workflow | Complexity |
|---|--------|----------|:----------:|
| C1 | Wire `CheckpointService` to create checkpoints from `DealPlaybookCheckpoint` on workflow start | All | Low |
| C2 | Create SLA entries on `deal.status_changed` → respective stage from playbook's `sla_days` | All | Low |
| C3 | Gate `DealLifecycleService.transition()` on checkpoint completion via `REQUIRED_CHECKPOINTS` | All | Medium |
| C4 | Gate `DealLifecycleService.transition()` on compliance via `ComplianceService.check_stage_compliance()` | All | Medium |
| C5 | Emit `sla.breached` when `SLAService.find_overdue()` detects overdue → scheduled job | All | Medium |
| C6 | Mortgage-specific: bank approval tracking state machine | Mortgage | High (ADR-023) |
| C7 | Registration-specific: Rosreestr submission tracking | Registration | High (ADR-024) |
| C8 | Closing-specific: final checklist + financial settlement workflow | Closing | Medium |

---

## 4. Event Matrix

### 4.1 Core Triggers (Input Events)

| Event | Emitted By | Triggers | Status |
|-------|-----------|----------|:------:|
| `deal.status_changed` (`→ mortgage`) | `DealLifecycleService.transition()` | Mortgage workflow: create checkpoints from playbook, start SLA, trigger bank approval tracking | ✅ Emits correctly |
| `deal.status_changed` (`→ registration`) | `DealLifecycleService.transition()` | Registration workflow: create checkpoints, start SLA, compliance gate check | ✅ Emits correctly |
| `deal.status_changed` (`→ closing`) | `DealLifecycleService.transition()` | Closing workflow: final checklist, trigger funds_transferred checkpoint | ✅ Emits correctly |
| `deal.status_changed` (`→ completed`) | `DealLifecycleService.transition()` | Terminal: close workflow, mark SLA complete, archive | ✅ Emits correctly |
| `document.ready` | Document Intake | Documents attached to deal → update requirement status, trigger validation | ✅ Emits correctly |
| `deal.accounting_ready` | DCR Consumer | Financial data confirmed → enables closing payment verification | ⚠️ Missing `organization_id` |

### 4.2 Workflow Output Events (To Build)

| Event | Emitted By | Consumed By | Purpose |
|-------|-----------|-------------|---------|
| `deal.mortgage_approved` | Mortgage workflow state machine (new) | Registration readiness check, Timeline | Bank approval confirmed |
| `deal.registration_submitted` | Registration workflow (new) | Timeline, Compliance audit | Rosreestr submission filed |
| `deal.completed` | `DealLifecycleService` (when `→ completed`) | Analytics, Archival | Terminal business event |

### 4.3 Event Flow Chains

```
Chain 1: deal.status_changed → Mortgage Activation
─────────────────────────────────────────────────
deal.status_changed (→ mortgage)
  ├── DealTimelineConsumer → deal_timeline_events
  ├── [B3] CheckpointService.create_from_playbook("MORTGAGE", "BANK_APPROVAL")
  ├── [B3] SLAService.create_sla(deal_id, "BANK_APPROVAL", playbook.sla_days)
  ├── [B3] ComplianceService.check_stage_compliance(deal_id, "MORTGAGE", "BANK_APPROVAL")
  └── [B3] Notify responsible user: "Ипотека: начать сбор документов"

Chain 2: document.ready → Checkpoint Completion
─────────────────────────────────────────────────
document.ready
  ├── DealContextResolutionConsumer → resolve context
  ├── GraphSyncConsumer → topology sync
  ├── KnowledgeRuntimeConsumer → graph + embedding + search
  └── [B3 — if doc matches deal requirement]
      └── CheckpointService.complete(deal_id, checkpoint_key)
          └── If all stage checkpoints done → allow stage advance

Chain 3: SLA Duration Exceeded → Alert
─────────────────────────────────────────────────
[Scheduled Job: sla_monitor (every 6h)]
  SLAService.find_overdue()
    ├── For each overdue SLA:
    │   ├── SLAService.generate_alerts()
    │   ├── [B3] Emit sla.breached event
    │   └── [B5] EscalationService.create_escalation()
    └── DealHealthService → score recalculation
```

---

## 5. Integration Boundaries

### 5.1 Current Integration Map

```
┌──────────────────────────────────────────────────────────────────────┐
│                        EVENT BACKBONE (FROZEN)                        │
│  Outbox → Publisher → Consumer Framework → Dedup → Retry → DeadLetter│
└──────────────────────────────────────────────────────────────────────┘
          │                    │                    │
          ▼                    ▼                    ▼
┌──────────────────┐ ┌──────────────────┐ ┌──────────────────┐
│  DEAL LIFECYCLE  │ │   DEAL WORKFLOW  │ │    COMPLIANCE    │
│    SERVICE       │ │     SERVICE      │ │     SERVICE      │
│                  │ │                  │ │                  │
│ VALID_TRANSITIONS│ │ DEAL_STAGES[10]  │ │ DEAL_STAGES[3]   │
│ REQUIRED_CHECKPTS│ │ STAGE_CHECKPTS   │ │ DEAL_DOCUMENTS   │
│ VALID_LIFECYCLE  │ │ advance/rollback │ │ evaluate_deal()  │
│                  │ │ validate_trans.  │ │ check_reg_ready()│
└──────┬───────────┘ └────────┬─────────┘ └────────┬─────────┘
       │                      │                    │
       │  deal.status_changed │                    │
       ▼                      ▼                    ▼
┌──────────────────┐ ┌──────────────────┐ ┌──────────────────┐
│    TIMELINE      │ │    PLAYBOOK      │ │      SLA         │
│    CONSUMER      │ │    SERVICE       │ │    SERVICE       │
│                  │ │                  │ │                  │
│ Records every    │ │ get_playbook()   │ │ create_sla()     │
│ status change    │ │ get_stage()      │ │ find_overdue()   │
│ deal_timeline_   │ │ get_next_stage() │ │ generate_alerts()│
│ events table     │ │                  │ │                  │
└──────────────────┘ └──────────────────┘ └──────────────────┘
```

### 5.2 Integration Contracts (To Build in B3)

#### 5.2.1 PlaybookService → DealLifecycleService → deal.status_changed

```
PlaybookService.get_playbook("SALE_MORTGAGE")
  → stages with SLA days + checkpoints
  → CheckpointService.create_from_playbook(deal_id, stage, checkpoints)
  → SLAService.create_sla(deal_id, stage_key, sla_days)

DealLifecycleService.transition(deal, "mortgage")  ← triggered by workflow advance
  → emits deal.status_changed(to_status="mortgage")
```

**What exists:** `PlaybookService.get_playbook()` reads DB (with `session`). `DealLifecycleService.transition()` validates and emits.
**What's missing:** Bridge — playbook stage selection is not connected to `DealLifecycleService` transition path. The workflow service must read playbook stages, validate checkpoint completion, then call `DealLifecycleService.transition()`.

#### 5.2.2 CheckpointService → PlaybookService → Transition Gate

```
CheckpointService (new)
  ├── create_from_playbook(deal_id, stage)
  │     → reads DealPlaybookCheckpoint for stage
  │     → creates DealCheckpoint rows
  ├── complete(deal_id, checkpoint_key, user_id)
  │     → sets is_completed=True, completed_at=now()
  │     → emits checkpoint.completed event
  └── are_all_required_completed(deal_id, stage) → bool

DealLifecycleService.transition()  ← enhanced in B3
  ├── Check CR: REQUIRED_CHECKPOINTS.get((current, target))
  ├── IF checkpoints required AND not all completed → RAISE CheckpointNotMet
  └── ELSE proceed with transition
```

**What exists:** `DealCheckpoint` model with `is_completed`. `REQUIRED_CHECKPOINTS` dict in `DealLifecycleService` defines required checkpoints for each transition. `WorkflowService.STAGE_CHECKPOINTS` maps stages to checkpoint keys.
**What's missing:** `CheckpointService` class — all logic (create from playbook, complete, verify). The `REQUIRED_CHECKPOINTS` dict in `DealLifecycleService` has the rules but no enforcement in `transition()`.

#### 5.2.3 SLAService → Checkpoint → Alerts

```
SLAService (enhanced in B3)
  ├── create_sla(deal_id, stage_key, sla_days)  ✅ exists (model only)
  ├── find_overdue() → list[dict]                ✅ exists (DB query)
  ├── generate_alerts() → list[dict]             ✅ exists (but in-memory return, no event)
  └── [B3] emit sla.breached event              ⚪ Not implemented

Scheduled Job: sla_monitor (every 6h)
  → SLAService.find_overdue()
  → For each overdue:
      → emit sla.breached (via EventAdapter → event_outbox)
      → create notification (via NotificationService)
      → recalculate DealHealth
```

**What exists:** `SLAService` with `find_overdue()` (DB query), `generate_alerts()` (dict builder), `create_sla()` (creates row). CHECK constraint `ck_sla_status` with `(pending, completed, breached, cancelled)`.
**What's missing:** Scheduled job wiring. Event emission for breaches. Auto-status update from `pending` to `breached`.

#### 5.2.4 ComplianceService → Transition → ALLOW/DENY

```
ComplianceService (static logic exists, needs DB wiring)
  ├── check_stage_compliance(deal_id, deal_type, stage)   ✅ exists (static map)
  │     → compares completed_checkpoints vs required
  │     → returns score and blocking issues
  ├── evaluate_deal(deal_id, deal_type, ...)               ✅ exists (static map)
  └── [B3] gate_stage_advance(deal_id, from_stage, to_stage) → ALLOW | DENY + reasons

DealLifecycleService.transition()  ← enhanced
  ├── Validate transition (existing)
  ├── [B3] Check compliance gate:
  │     compliance_result = ComplianceService.gate_stage_advance(...)
  │     IF compliance_result.status == "blocked" → RAISE ComplianceBlockError
  └── Execute transition
```

**What exists:** `ComplianceService` with full static maps for 3 deal types (SALE_APARTMENT, MORTGAGE, RENT) — stages, checkpoints, documents. Methods: `evaluate_deal()`, `check_deal_completeness()`, `validate_document_package()`, `check_registration_readiness()`, `check_stage_compliance()`, `generate_compliance_report()`. All operate on passed-in lists (no DB integration).
**What's missing:** DB integration — `ComplianceService` does not read from `deal_checkpoints` or `deal_document_packages`. No gating integration with `DealLifecycleService`. No compliance event emission.

---

## 6. Architecture Freeze Boundaries

The following are **frozen** per the Epic 3 Architecture Freeze Record:

| Boundary | Status | Impact on B3 |
|----------|:------:|-------------|
| Event Backbone topology | FROZEN | New events (`deal.mortgage_approved`, `sla.breached`) require RFC — no ADR needed |
| Canonical Data Contract | FROZEN | No new canonical sources. B3 operates on existing aggregates. |
| `deal.status_changed` payload contract | FROZEN | Already includes `organization_id`, `old_status`, `new_status`, `actor` — sufficient |
| Consumer ownership matrix | FROZEN | New consumers (mortgage-specific, registration-specific) require RFC |
| Platform Layer (Users, Auth) | FROZEN | Not affected |
| Compliance Kernel (Epic 3 Streams 1-2) | FROZEN | B3 uses ComplianceService (static logic) — no kernel changes |

**ADR Required:** ADR-023 (Mortgage Workflow Architecture), ADR-024 (Registration Workflow Architecture).

---

## 7. Dependency Chain

```
B1 (Deal Domain — status machine, lifecycle, timeline)
  │
  ├── DealLifecycleService ✅  (canonical state machine)
  ├── VALID_STATUS_TRANSITIONS ✅
  ├── REQUIRED_CHECKPOINTS ✅  (defined but not enforced)
  ├── DealTimelineConsumer ✅  (consumes deal.status_changed)
  └── Deal.__setattr__ guard ✅
  │
  ▼
B2 (Organization Domain — multi-tenancy)
  │
  ├── organization_id FK on deals ✅
  ├── Compliance infrastructure ✅  (compliance/ package)
  └── Organization search/listing ✅
  │
  ▼
B3 (Business Workflows) ← WE ARE HERE
  │
  ├── CheckpointService (create/complete/gate)
  ├── SLAService wiring (scheduled job + alerts)
  ├── ComplianceService gating (transition gate)
  ├── Mortgage workflow (ADR-023)
  ├── Registration workflow (ADR-024)
  └── Closing workflow
  │
  ▼
B5 (Automation) — depends on B3 triggers
  ├── EscalationService (SLA breaches → escalations)
  ├── NotificationService (deal events → notifications)
  └── DealHealthService (scheduled snapshots)
```

---

## 8. Current State Summary

### 8.1 What's Ready (No Changes Needed)

| Component | Status |
|-----------|:------:|
| **DealLifecycleService** — canonical transitions + event emission | ✅ |
| **DealWorkflow model + WorkflowService** — 10-stage pipeline, advance/rollback | ✅ |
| **DealCheckpoint model** — per-stage checkpoints with `is_completed` + unique constraint | ✅ |
| **DealSLA model** — stage-keyed SLA with status CHECK constraint | ✅ |
| **DealPlaybook tri-model** — playbook → stages → checkpoints with seed data | ✅ |
| **ComplianceService** — full logic for 3 deal types (328 lines) | ✅ |
| **SLAService** — create, find_overdue, generate_alerts (DB-aware) | ✅ |
| **PlaybookService** — get_playbook, get_stage, get_next_stage (DB-aware) | ✅ |
| **Event Backbone** — outbox + publisher + consumer + dedup + retry | ✅ |
| **DealTimelineConsumer** — records every `deal.status_changed` to timeline | ✅ |

### 8.2 What Needs to be Built in B3

| # | Component | Description | Priority |
|---|-----------|-------------|:--------:|
| **B3.1** | `CheckpointService` | Create checkpoints from playbook, complete, verify gating | **P0** |
| **B3.2** | Transition gate in `DealLifecycleService` | Enforce `REQUIRED_CHECKPOINTS` before allowing transition | **P0** |
| **B3.3** | SLA auto-creation | On `deal.status_changed`, create SLA entries from playbook's `sla_days` | **P0** |
| **B3.4** | `sla_monitor` scheduled job | `find_overdue()` → emit `sla.breached` → update status → notifications | **P1** |
| **B3.5** | Compliance gate in `DealLifecycleService` | `ComplianceService.check_stage_compliance()` → ALLOW/DENY | **P1** |
| **B3.6** | Mortgage workflow state machine | Bank approval tracking, income verification, insurance (ADR-023) | **P1** |
| **B3.7** | Registration workflow state machine | Rosreestr submission tracking, document package gen (ADR-024) | **P1** |
| **B3.8** | Closing workflow | Final checklist, `funds_transferred` verification, deal completion | **P2** |
| **B3.9** | New events (`deal.mortgage_approved`, `deal.registration_submitted`, `deal.completed`, `sla.breached`) | Event emission via EventAdapter → outbox | **P2** |

---

## 9. Files Referenced

| File | Content |
|------|---------|
| `backend/services/deal_lifecycle_service.py` | Canonical status machine: `VALID_STATUS_TRANSITIONS`, `REQUIRED_CHECKPOINTS`, `transition()` |
| `backend/services/workflow_service.py` | 10-stage pipeline: `advance_stage()`, `rollback_stage()`, `STAGE_CHECKPOINTS` |
| `backend/services/deal_operations_services.py` | `PlaybookService`, `SLAService`, `TimelineService`, `DocumentValidationService`, `DealHealthService`, `ActionEngineService` |
| `backend/services/compliance_service.py` | Static compliance maps for SALE_APARTMENT, MORTGAGE, RENT — `check_stage_compliance()`, `evaluate_deal()` |
| `backend/core/domain_events.py` | Event type constants: `EVENT_DEAL_STATUS_CHANGED`, `EVENT_DOCUMENT_READY`, `EVENT_DEAL_ACCOUNTING_READY` |
| `backend/models/deal_workflow.py` | `DealWorkflow`, `DealStageTransition` models |
| `backend/models/deal_checkpoint.py` | `DealCheckpoint` — `is_completed`, `checkpoint_key`, `stage` |
| `backend/models/deal_sla.py` | `DealSLA` — `stage_key`, `due_date`, `status` |
| `backend/models/deal_playbook.py` | `DealPlaybook`, `DealPlaybookStage`, `DealPlaybookCheckpoint` |
| `backend/models/deal_risk_assessment.py` | `DealRiskAssessment` — `risk_level`, `risk_score`, `factors` |
| `backend/infrastructure/consumers/deal_timeline_consumer.py` | Consumes `deal.status_changed` → `deal_timeline_events` |
| `backend/main.py` | Consumer registration: `DealTimelineConsumer` registered for `deal.status_changed` |
| `docs/architecture/b3-readiness-review.md` | B3 readiness GO with P0 conditions |
| `docs/architecture/stream-b-discovery.md` | Program B discovery: B3 scope, gap analysis, dependencies |
| `docs/architecture/epic3-freeze-record.md` | Frozen boundaries: Event Backbone, consumer matrix, canonical contract |
| `docs/architecture/deal-lifecycle-state-machine.md` | Full lifecycle audit: status fields, transitions, gaps |
| `docs/architecture/canonical-data-contract.md` | Canonical document identity and profile contract |
| `docs/architecture/stream-d-discovery.md` | Operational readiness: correlation gaps, observability |

---

## 10. Next Steps

1. **ADR-023 (Mortgage Workflow Architecture)** — define bank approval state machine, external integration boundaries, mock-first strategy
2. **ADR-024 (Registration Workflow Architecture)** — Rosreestr submission tracking, document package generation, external system boundaries
3. **Build `CheckpointService`** (B3.1-B3.2) — create from playbook, complete, gate transitions
4. **Wire SLA to `deal.status_changed`** (B3.3) — auto-create entries with playbook's `sla_days`
5. **Implement compliance gating** (B3.5) — `ComplianceService → ALLOW/DENY` on `DealLifecycleService.transition()`

*End of B3 Phase 0 Architecture Discovery*
