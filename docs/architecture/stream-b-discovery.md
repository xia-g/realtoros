# Program B — Product Layer Expansion: Architecture Discovery

```
Epic:              3 — Integration & Event Backbone
Program:            B — Product Layer Expansion
Status:            Architecture Discovery
Predecessor:       Stream D (Operational Readiness) + Stream A (Lifecycle Hardening)
Branch:            (to be created)
Date:              2026-07-30
```

Program B comprises 5 independent streams:

```
Program B
├── B1 — Deal Domain
├── B2 — Organization Domain
├── B3 — Business Workflow
├── B4 — Product API
└── B5 — Automation
```

---

## 1. Current Product Model (As-Is)

### 1.1 Implemented Aggregates

#### Core Aggregates

| Aggregate | Model | Table | Status | Key Relationships |
|-----------|-------|-------|:------:|-------------------|
| **Deal** | `backend/models/deal.py` | `deals` | ✅ Partial | FK→Property, 1:N→DealParticipant, 1:N→DealWorkflow, 1:N→DealCheckpoint, 1:N→Document |
| **Property** | `backend/models/property.py` | `properties` | ✅ Full | FK→Client (owner), 1:N→Deal, 1:N→Document, 1:N→Task |
| **Client** | `backend/models/client.py` | `clients` | ✅ Full | 1:N→DealParticipant, 1:N→Property, 1:N→Document, 1:N→Communication, 1:N→Task |
| **Document** | `backend/models/document.py` | `documents` (legacy) | ✅ Partial | FK→Client/Property/Deal, dual-table (`public.documents` + `public.document_intake`) |
| **User** | `backend/models/user.py` | `users` | ✅ Full | FK→Role, 1:N→Deal, 1:N→Task, 1:N→Communication, 1:N→Document |
| **Lead** | `backend/models/lead.py` | `leads` | ✅ Full | 1:N→LeadEvent, FK→assigned user |

#### Deal Sub-Aggregates (Model exists, partial/no service wiring)

| Sub-Aggregate | Model | Table | Service | Status |
|---------------|-------|-------|---------|:------:|
| **DealWorkflow** | `deal_workflow.py` | `deal_workflows` | `WorkflowService` | ✅ Wired (10 stages, advance/rollback) |
| **DealStageTransition** | `deal_workflow.py` | `deal_stage_transitions` | `WorkflowService.advance_stage()` | ✅ Audit trail |
| **DealParticipant** | `deal_participant.py` | `deal_participants` | `DealService.add_participant()` | ✅ Wired |
| **DealCheckpoint** | `deal_checkpoint.py` | `deal_checkpoints` | No active service | ⚠️ Model only |
| **DealSLA** | `deal_sla.py` | `deal_slas` | `SLAService` (in-memory) | ⚠️ Not DB-wired |
| **DealTimelineEvent** | `deal_timeline_event.py` | `deal_timeline_events` | `TimelineService` (in-memory) | ⚠️ Not DB-wired |
| **DealPlaybook** | `deal_playbook.py` | `deal_playbooks` | `PlaybookService` (partial) | ⚠️ Seed data only |
| **DealPlaybookStage** | `deal_playbook.py` | `deal_playbook_stages` | — | ⚠️ Model only |
| **DealPlaybookCheckpoint** | `deal_playbook.py` | `deal_playbook_checkpoints` | — | ⚠️ Model only |
| **DealRiskAssessment** | `deal_risk_assessment.py` | `deal_risk_assessments` | `RiskAssessmentService` | ⚠️ Not DB-wired |
| **DealHealthSnapshot** | `deal_health_snapshot.py` | `deal_health_snapshots` | `DealHealthService` | ⚠️ Not DB-wired |
| **DealAction** | `deal_action.py` | `deal_actions` | `ActionEngineService` | ⚠️ Not DB-wired |
| **DealDocumentPackage** | `deal_document_package.py` | `deal_document_packages` | `promote_to_deal.py` | ⚠️ Dual status fields |
| **DocumentValidation** | `document_validation.py` | `document_validations` | `DocumentValidationService` | ⚠️ Not DB-wired |
| **Stakeholder** | `stakeholder.py` | `stakeholders` | `StakeholderService` (in-memory) | ⚠️ Not DB-wired |

#### Autonomous Operations (Scaffolding — `autonomous_services.py`)

| Service | Purpose | Status |
|---------|---------|:------:|
| `TaskOrchestrator` | Generate tasks from compliance/SLA | Hardcoded stubs |
| `AssignmentService` | Auto-assign tasks | Hardcoded stubs |
| `EscalationService` | Escalation chain (executor→team_lead→dept_head→executive) | Logic exists, not DB-wired |
| `DealRecoveryEngine` | Generate recovery plans | Hardcoded stubs |
| `OperationalHealthService` | Evaluate deal health | Hardcoded stubs |
| `ActionRecommendationService` | Recommend next actions | Hardcoded stubs |
| `ExecutiveActionCenter` | Approval/rejection of recovery plans | Hardcoded stubs |

#### Analytics (Scaffolding — `analytics_services.py`)

| Service | Purpose | Status |
|---------|---------|:------:|
| `BusinessMetricsService` | KPIs (leads, deals, revenue) | Hardcoded stubs |
| `FunnelAnalyticsService` | Funnel stages, conversion rates | Hardcoded stubs |
| `TeamPerformanceService` | Per-agent metrics | Hardcoded stubs |

#### Accounting Domain (Separate bounded context)

| Component | Location | Status |
|-----------|----------|:------:|
| Account/Entry/Ledger | `backend/services/accounting/` | ✅ Implemented |
| Posting Rules | `backend/accounting/ledger/posting/` | ✅ 5 rules |
| Tax Engine | `backend/accounting/tax/` | ✅ Optimizer + routes |
| Reconciliation | `backend/accounting/reconciliation/` | ✅ Engine + routes |
| Event Dispatcher | `backend/accounting/orchestrator/` | ✅ Workers + retry |
| Compliance Kernel | Epic 3 Streams 1-2 | ✅ (Org Profile + Rules Catalog) |

### 1.2 Current Workflows

#### ✅ Implemented & Verified E2E

| Workflow | Trigger | Flow |
|----------|---------|------|
| **Document Ingestion** | `POST /documents/upload` | UPLOADED → VALIDATED → ACCEPTED → PROCESSING → ANALYZED → READY |
| **Document→Deal Promotion** | `POST /documents/{id}/promote-to-deal` | Confidence gate → role determination → Deal create → link document → requirements → `document.ready` |
| **Deal Context Resolution** | `document.ready` event | DealContextResolutionConsumer: resolve Property + Clients → emit `deal.accounting_ready` |
| **Graph Sync** | All entity events | GraphSyncConsumer: entity → GraphNode |
| **Knowledge Runtime** | `document.ready` event | KnowledgeRuntimeConsumer: graph + embedding + search |

#### ⚠️ Model exists, not wired end-to-end

| Workflow | Gap |
|----------|-----|
| **Deal Lifecycle Progression** | No automated stage advancement — `lifecycle_stage` set to `deal_candidate` and stays there |
| **Deal→Accounting Chain** | `deal.accounting_ready` not verified E2E (Stream D blocker B1) |
| **SLA Enforcement** | `SLAService` exists in-memory; no scheduled job; no alert generation wired |
| **Document Validation** | `DocumentValidationService` exists in-memory; no pipeline integration |
| **Risk Assessment** | `RiskAssessmentService` exists in-memory; no trigger from deal creation |
| **Deal Health Calculation** | `DealHealthService` exists in-memory; weight-based scoring, but no snapshots taken |
| **Playbook-Driven Workflows** | `DealPlaybook` seed data exists; no service that reads playbook and enforces stages |

#### ❌ Missing Workflows

| Workflow | Why Needed |
|----------|-----------|
| **Deal Timeline Recording** | No events written to `deal_timeline_events` from actual deal flow — only stubs |
| **Deal Closing** | `DealService.close_deal()` exists but never called; no closing workflow |
| **Deal Cancellation** | `DealService.cancel_deal()` exists but never called |
| **Mortgage Workflow** | `MORTGAGE` playbook stages exist; no mortgage-specific flow implemented |
| **Registration Workflow** | `REGISTRATION` stage in playbook; no Rosreestr integration |
| **Participant Management** | `DealService.add/remove_participant` exists but only called at creation |
| **Task→Deal Linkage** | Tasks have `deal_id` FK; no task auto-generation from deal stages |
| **Notification Triggers** | `NotificationService` exists; no deal-stage→notification wiring |
| **Escalation on SLA Breach** | `EscalationService` logic exists; no trigger from `SLAService.find_overdue()` |
| **Deal Recovery** | `DealRecoveryEngine` stub; no real recovery logic |
| **Action Recommendations** | `ActionRecommendationService` stub; no data-driven recommendations |
| **Checkpoint Validation** | `DealCheckpoint` model exists; no service checks `is_completed` before stage advance |

### 1.3 Bounded Contexts — Current State

```
┌────────────────────────────────────────────────────────────────────┐
│                      PLATFORM LAYER (FROZEN)                       │
│  Users, Roles, Auth, Companies, Platform Settings                  │
└────────────────────────────────────────────────────────────────────┘

┌──────────────────────┐  ┌──────────────────────┐  ┌──────────────────────┐
│    DOCUMENT INTAKE   │  │    DEAL MANAGEMENT   │  │     ACCOUNTING       │
│   (Product Layer)    │  │   (Product Layer)    │  │   (Compliance)       │
│                      │  │                      │  │                      │
│ • DocumentLifecycle  │  │ • Deal aggregate     │  │ • Account/Entry      │
│   (VALID_TRANSITIONS)│  │ • DealService        │  │ • Ledger/Posting     │
│ • Pipeline           │  │   (status machine)   │  │ • Tax Engine         │
│   (OCR→Classify→     │  │ • DealWorkflow       │  │ • Reconciliation     │
│    Extract→Knowledge)│  │   (10-stage pipeline) │  │ • Org Profile (Ep3)  │
│ • promote_to_deal    │  │ • DealParticipant    │  │ • Rules Catalog(Ep3) │
│ • Document Resolution│  │ • DealCheckpoint     │  │ • ComplianceService  │
│                      │  │ • DealSLA            │  │ • RiskAssessment     │
│  → public.document_  │  │ • DealTimelineEvent  │  │                      │
│    intake (canonical)│  │ • DealPlaybook       │  │  → accounting.*      │
│                      │  │ • DealDocumentPackage│  │    schema            │
│                      │  │                      │  │                      │
│  Status: ✅ Core     │  │  Status: ⚠️ Partial  │  │  Status: ✅ Core     │
│  (ready for API)     │  │  (models + stubs)    │  │  (Epic3 complete)    │
└──────────┬───────────┘  └──────────┬───────────┘  └──────────────────────┘
           │                         │
           │   document.ready        │   deal.accounting_ready
           ├────────────────────────►├──────────────────────────►
           │                         │
           │                         │
┌──────────┴─────────────────────────┴──────────────────────────────────┐
│                         EVENT BACKBONE (FROZEN)                        │
│  Outbox → Publisher → Consumer Framework → Dedup → Retry → DeadLetter │
│  4 Consumers: GraphSync, DealContextResolution, KnowledgeRuntime,      │
│               DealAccounting                                          │
└───────────────────────────────────────────────────────────────────────┘

┌──────────────────────┐  ┌──────────────────────┐  ┌──────────────────────┐
│    KNOWLEDGE GRAPH   │  │   AUTONOMOUS OPS     │  │     ANALYTICS        │
│   (AI Layer)         │  │   (Scaffolding)      │  │   (Scaffolding)      │
│                      │  │                      │  │                      │
│ • GraphNodes/Edges   │  │ • TaskOrchestrator   │  │ • BusinessMetrics    │
│ • Embeddings (broken)│  │ • AssignmentService  │  │ • FunnelAnalytics    │
│ • Knowledge Sessions │  │ • EscalationService  │  │ • TeamPerformance   │
│ • Security (PII)     │  │ • DealRecoveryEngine │  │ • PortfolioAnalytics│
│                      │  │ • HealthService      │  │ • Predictions       │
│  Status: ✅ Core     │  │ • ActionRecommend.   │  │                      │
│  (Stream C target)   │  │ • ExecutiveCenter    │  │  Status: ⚠️ Stubs    │
│                      │  │                      │  │  (B5 target)         │
│                      │  │  Status: ⚠️ Stubs    │  │                      │
└──────────────────────┘  └──────────────────────┘  └──────────────────────┘
```

**Key Discovery:** The system has **7 models + 11 services with DB tables but no active wiring** — they exist as scaffolding that was seed-generated during sprints 6B/7A/8. The models are in `backend/models/` and have Alembic migrations, but the services (`autonomous_services.py`, `deal_operations_services.py`, `analytics_services.py`) contain hardcoded stubs that return mock data or operate in-memory only.

---

## 2. Target Model (To-Be) — 5 Independent Streams

### B1 — Deal Domain

**Goal:** Complete the Deal aggregate — finish what was started, wire existing models to real services.

#### Current vs Target

| Aspect | Current | Target |
|--------|---------|--------|
| **Status Machine** | 2 conflicting CHECK constraints, `negotiation` vs `initiated` value sets | Single unified state machine: `initiated → verification → mortgage → registration → closing → completed` (aligned with DB CHECK constraint 024) |
| **Lifecycle Stage** | Set to `deal_candidate`, never changes | Automated progression: `deal_candidate → document_review → ready_for_accounting → completed` |
| **DealCheckpoint** | Model only, no service | `CheckpointService`: create from Playbook, track completion, gate stage advance |
| **DealTimeline** | Model exists, no writes | Auto-record timeline events on: status change, participant add/remove, checkpoint complete, document attach, SLA breach |
| **Participant Refinement** | Buyer/Seller only at creation | Full participant lifecycle: add/remove post-creation, role changes, contact verification |
| **DealDocumentPackage** | Created by promote_to_deal, dual status fields | Single status field; requirement fulfillment tracking; auto-detect missing documents |

#### What needs to happen

| # | Change | Complexity | ADR? |
|---|--------|:----------:|:----:|
| B1.1 | Drop old CHECK constraint `valid_deal_status`, keep `ck_deal_status` | Low | No |
| B1.2 | Add `lifecycle_stage` column to Deal model + CHECK constraint | Low | No |
| B1.3 | Build `DealLifecycleService` with `VALID_TRANSITIONS` (like Document has) | Medium | **ADR-020** |
| B1.4 | Wire `TimelineService` to DB — auto-record on all deal mutations | Low | No |
| B1.5 | Build `CheckpointService` — create from Playbook, validate before stage advance (design note: part of Deal Lifecycle, covered by ADR-020) | Medium | No |
| B1.6 | Add `PATCH /deals/{id}/participants` API for post-creation management | Low | No |

---

### B2 — Organization Domain

**Goal:** The organization profile exists (Epic 3 Stream 1 — `backend/compliance/` package), but is disconnected from the Product Layer. Wire it as a real bounded context that the Deal domain depends on.

#### Current vs Target

| Aspect | Current | Target |
|--------|---------|--------|
| **Organization Profile** | Epic 3 Stream 1 proposal approved; implemented on a branch | Merged to master; active in Product Layer |
| **Deal↔Organization link** | No FK from Deal to Organization | `deal.organization_id` — FK to `organization_profiles` |
| **Identity** | `organization_id` exists on Compliance entities | Used as canonical ID across Deal, Accounting, and Compliance |
| **Multi-tenancy** | Not enforced at Deal level | All deals scoped to `organization_id` (ADR-005 boundary) |
| **Relationship Model** | None | Inter-organization relationships (branch↔parent, broker↔agency) |

#### What needs to happen

| # | Change | Complexity | ADR? |
|---|--------|:----------:|:----:|
| B2.1 | Merge Epic 3 Stream 1 (OrganizationProfile) to master | Medium | No (proposal already approved) |
| B2.2 | Add `deal.organization_id` FK → `organization_profiles` | Low | No |
| B2.3 | Backfill existing deals with default organization | Low | No |
| B2.4 | Organization relationship model: types, directional links | Medium | **ADR-022** |
| B2.5 | Organization search/listing API for deal creation | Low | No |

---

### B3 — Business Workflow

**Goal:** Activate the deal workflow pipeline — mortgage, registration, closing — with real service logic. Convert scaffolding into working services with DB persistence.

#### Current vs Target

| Aspect | Current | Target |
|--------|---------|--------|
| **DealPlaybook** | Seed data in DB; `PlaybookService` does in-memory lookup only | Playbook-driven workflow: read stages from playbook, enforce sequence, gate on checkpoints |
| **SLA Enforcement** | `SLAService` in-memory; no scheduled check | Background job: `find_overdue()` → alert generation → escalation |
| **Document Validation** | `DocumentValidationService` stub | Real validation: check expiry, verify signatures, cross-reference playbook requirements |
| **Risk Assessment** | `RiskAssessmentService` stub (weight-based scoring) | Trigger on deal creation + checkpoint; persist to `deal_risk_assessments` table |
| **Deal Health** | `DealHealthService` calculates but doesn't persist | Scheduled health snapshots → `deal_health_snapshots` table → action triggers |
| **Compliance Check** | `ComplianceService` exists with full logic (328 lines) | Wire to deal lifecycle: check on stage advance, emit compliance events |
| **Mortgage Workflow** | Playbook stages exist; no code | Mortgage-specific: bank approval tracking, income verification, insurance |
| **Registration Workflow** | Playbook stages exist; no code | Registration: Rosreestr submission tracking, document package generation |
| **Closing Workflow** | — | Closing: final document checklist, financial settlement, deal completion |

#### What needs to happen

| # | Change | Complexity | ADR? |
|---|--------|:----------:|:----:|
| B3.1 | `PlaybookService` → real DB read + stage sequence enforcement | Medium | No |
| B3.2 | `SLAService` → scheduled job (cron via `SystemJob`) + alert+escalation wiring | Medium | No |
| B3.3 | `DocumentValidationService` → real logic, persisted to `document_validations` | Medium | No |
| B3.4 | `RiskAssessmentService` → wire to deal creation + checkpoint completion | Low | No |
| B3.5 | `DealHealthService` → scheduled snapshots, wire to action generation | Medium | No |
| B3.6 | `ComplianceService` → gate on stage advance | Medium | No |
| B3.7 | Mortgage-specific workflow: bank_approval tracking, insurance verification | High | **ADR-023** |
| B3.8 | Registration workflow: Rosreestr submission state machine | High | **ADR-024** |
| B3.9 | Closing workflow: final checklist, settlement, deal completion | Medium | No |

---

### B4 — Product API

**Goal:** Expose the product layer through clean, versioned REST APIs. The current API surface is fragmented — some endpoints use asyncpg directly, some use SQLAlchemy, and key routes (timeline, workflow) have no HTTP exposure.

#### Current API Surface (Product Layer)

| Endpoint | Module | Method | Notes |
|----------|--------|--------|-------|
| `/api/v1/deals` | `backend/api/deals.py` | GET | Raw asyncpg, no filtering |
| `/api/v1/deals/{id}` | `backend/api/deals.py` | GET | Raw asyncpg |
| `/api/v1/deals/{id}/requirements` | `promote_to_deal.py` | GET | Requirements listing |
| `/api/v1/deals/{id}/timeline` | `promote_to_deal.py` | GET | Timeline (stub — not populated) |
| `/api/v1/documents/{id}/promote-to-deal` | `promote_to_deal.py` | POST | Main deal creation |
| `/api/v1/documents/{id}/resolve` | `deal_resolution.py` | POST | Read-only resolution |
| `/api/v1/tasks` | `backend/api/routes/tasks.py` | CRUD | Full CRUD |
| `/api/v1/notifications` | `routes/notifications.py` | GET/POST | Polling-based |

#### Missing API Endpoints

| Endpoint | Purpose | Stream |
|----------|---------|:------:|
| `GET /deals?status=&organization_id=&date_from=&date_to=` | Filtered listing | B4 |
| `PATCH /deals/{id}/status` | Status transition | B1 |
| `GET /deals/{id}/workflow` | Current workflow stage + transitions | B1 |
| `POST /deals/{id}/workflow/advance` | Advance to next stage | B1 |
| `GET /deals/{id}/checkpoints` | List checkpoints with status | B1 |
| `POST /deals/{id}/checkpoints/{key}/complete` | Mark checkpoint done | B1 |
| `GET /deals/{id}/sla` | SLA status for all stages | B3 |
| `GET /deals/{id}/health` | Current health snapshot | B3 |
| `GET /deals/{id}/risks` | Risk assessments | B3 |
| `GET /deals/{id}/documents` | Documents attached to deal | B4 |
| `POST /deals/{id}/documents/attach` | Attach document to deal | B4 |
| `GET /deals/{id}/participants` | Participants with roles | B1 |
| `GET /deals/search?q=&cadastral=&inn=&address=` | Full-text deal search | B4 |
| `GET /organizations` | Organization listing | B2 |
| `POST /organizations` | Create organization | B2 |
| `GET /playbooks` | List available playbooks | B3 |
| `POST /deals/{id}/close` | Close deal workflow | B3 |
| `POST /deals/{id}/cancel` | Cancel deal | B3 |

#### API Architecture Target

| Principle | Current | Target |
|-----------|---------|--------|
| **Consistency** | Mixed asyncpg/SQLAlchemy | All via SQLAlchemy services |
| **Versioning** | `/api/v1/` prefix | Keep `/api/v1/` |
| **Pagination** | Inconsistent (some raw, some via repo) | Cursor-based pagination |
| **Filtering** | None on deals listing | Query parameters: status, org, date range, type |
| **Error Schema** | Inconsistent (HTTPException vs Pydantic) | Standard `{"error": {"code": "...", "message": "..."}}` |
| **OpenAPI** | Auto-generated from FastAPI | Complete schema with examples |

#### What needs to happen

| # | Change | Complexity | ADR? |
|---|--------|:----------:|:----:|
| B4.1 | Refactor `deals.py` from raw asyncpg to DealService + repository | Medium | No |
| B4.2 | Add filtered deal listing: status, org, date range, type | Low | No |
| B4.3 | Add workflow/checkpoint/timeline/health/SLA APIs | Medium | No |
| B4.4 | Add deal search endpoint — implementation discovery (FTS + graph traversal) | High | No |
| B4.5 | Standardize error handling across all product APIs | Low | No |
| B4.6 | Add cursor-based pagination to all list endpoints | Low | No |
| B4.7 | Organization CRUD API | Medium | No |

---

### B5 — Automation

**Goal:** Convert autonomous services scaffolding into working, DB-persisted automation. Reminders, task generation, notifications, and escalations should fire automatically based on deal state.

#### Current vs Target — Autonomous Services

| Service | Current State | Target |
|---------|--------------|--------|
| **TaskOrchestrator** | Hardcoded stubs returning mock data | Real task generation from compliance gaps, SLA breaches, checkpoint completion; persisted to `tasks` table |
| **AssignmentService** | Hardcoded "LEAST_LOADED" returning mock assignees | Real load calculation from DB; round-robin/specialization strategies |
| **EscalationService** | In-memory chain (executor→team_lead→dept_head→executive) | Persisted escalations; notification triggers; circuit breaker on max escalations |
| **DealRecoveryEngine** | Hardcoded recovery plans | Data-driven: analyze deal state, suggest recovery actions |
| **OperationalHealthService** | Returns hardcoded 74.5 score | Real calculation from DB: compliance, risk, SLA, documents, activity |
| **ActionRecommendationService** | Hardcoded "Request EGRN" recommendations | Data-driven: analyze deal health → recommend next action with confidence |
| **ExecutiveActionCenter** | In-memory approval/rejection | DB-persisted approval workflow for recovery plans, deal cancellations |

#### Automation Triggers

| Trigger | What Happens | Stream |
|---------|-------------|:------:|
| **Deal created** | Generate checklist tasks from playbook; start SLA timers | B5 |
| **Stage advanced** | Record timeline; validate checkpoints; update SLA deadlines | B1 + B5 |
| **SLA breached** | Generate alert notification; create escalation; recommend action | B3 + B5 |
| **Checkpoint completed** | Evaluate stage completion; advance if all required checkpoints done | B1 + B5 |
| **Document attached** | Validate document; update requirement status; record timeline | B3 + B5 |
| **Risk score > threshold** | Generate risk-mitigation task; notify manager | B3 + B5 |
| **Health score < 70** | Alert; recommend recovery actions; escalate if critical | B3 + B5 |
| **Deal stalled (no activity 7d)** | Reminder notification to assignee; escalation if 14d | B5 |

#### Scheduled Jobs (New)

| Job | Schedule | Purpose |
|-----|----------|---------|
| `sla_monitor` | Every 6 hours | Find overdue SLAs → alert + escalate |
| `health_snapshot` | Daily | Calculate and persist deal health scores |
| `stall_detector` | Daily | Detect deals with no activity in 7/14 days |
| `reminder_job` | Every 30 min | Send pending reminders for upcoming deadlines |
| `task_cleanup` | Weekly | Archive completed tasks > 90d |
| `notification_cleanup` | Weekly | Archive read notifications > 30d |

#### Scheduled Job Infrastructure

Job scheduling is handled via `SystemJob` (see RFC: Automation Scheduling). The `SystemJob` pattern provides observability, idempotency, and failure recovery — no external cron dependency.

#### What needs to happen

| # | Change | Complexity | ADR? |
|---|--------|:----------:|:----:|
| B5.1 | `TaskOrchestrator` → real service, generate tasks from compliance/SLA, persist to `tasks` | Medium | No |
| B5.2 | `AssignmentService` → real load calculation, DB-backed | Low | No |
| B5.3 | `EscalationService` → persist escalations, wire notifications | Medium | No |
| B5.4 | `DealHealthService` → scheduled snapshots (cron-style SystemJob) | Medium | No |
| B5.5 | Reminder system: `Task.reminder` field → scheduled job → notification | Medium | No |
| B5.6 | Notification triggers: wire deal events → `NotificationService.create_notification()` | Low | No |
| B5.7 | Scheduled job infrastructure via SystemJob — RFC required | Medium | No |

---

## 3. Gap Analysis

### 3.1 Implementation Changes (No ADR Required)

These are straightforward wiring/refinement tasks under Architecture Freeze V1 exemption:

| # | Change | Stream | Complexity |
|---|--------|:------:|:----------:|
| I1 | Fix conflicting CHECK constraints on `deals.status` | B1 | Low |
| I2 | Add `lifecycle_stage` to Deal model + CHECK constraint | B1 | Low |
| I3 | Wire `TimelineService` to DB — auto-record on deal mutations | B1 | Low |
| I4 | Add participant management API (`PATCH /deals/{id}/participants`) | B1 | Low |
| I5 | Merge Epic 3 Stream 1 OrganizationProfile to master | B2 | Medium |
| I6 | Add `deal.organization_id` FK + backfill | B2 | Low |
| I7 | Organization search/listing API | B2 | Low |
| I8 | `PlaybookService` → real DB read + sequence enforcement | B3 | Medium |
| I9 | `SLAService` → scheduled job + alert wiring | B3 | Medium |
| I10 | `DocumentValidationService` → real logic + DB persist | B3 | Medium |
| I11 | `RiskAssessmentService` → wire to deal creation + checkpoints | B3 | Low |
| I12 | `DealHealthService` → scheduled snapshots | B3 | Medium |
| I13 | `ComplianceService` → gate on stage advance | B3 | Medium |
| I14 | Refactor `deals.py` from raw asyncpg to SQLAlchemy | B4 | Medium |
| I15 | Add filtered deal listing with query params | B4 | Low |
| I16 | Add workflow/checkpoint/timeline/health/SLA APIs | B4 | Medium |
| I17 | Standardize error handling + add cursor pagination | B4 | Low |
| I18 | `TaskOrchestrator` → real service, persist to DB | B5 | Medium |
| I19 | `AssignmentService` → real load calculation | B5 | Low |
| I20 | `EscalationService` → DB persistence + notifications | B5 | Medium |
| I21 | Reminder system: task reminders → scheduled job → notifications | B5 | Medium |
| I22 | Notification triggers: wire deal events → create notifications | B5 | Low |

**Total: 22 implementation changes across 5 streams.**

### 3.2 Architectural Changes (ADR Required)

#### Mandatory ADRs (4)

| # | ADR | Change | Stream | Cross-Cutting? |
|---|-----|--------|:------:|:--------------:|
| A1 | **ADR-020** | Deal Lifecycle Validation Contract — formal state machine with `VALID_TRANSITIONS`, checkpoint gating, stage progression rules. Changes the Deal aggregate. | B1 | No (Deal domain only) |
| A2 | **ADR-022** | Organization Relationship Model — inter-organization relationships (branch↔parent, broker↔agency), directional links, relationship types. New bounded context. | B2 | Yes (cross-context: Deal + Compliance) |
| A3 | **ADR-023** | Mortgage Workflow Architecture — bank approval tracking state machine, insurance verification, income confirmation, external integration boundaries. New domain. | B3 | Yes (new bounded context) |
| A4 | **ADR-024** | Registration Workflow Architecture — Rosreestr submission tracking, document package generation, external system boundaries. | B3 | Yes (external integrations) |

#### Reclassified (not ADRs)

| # | Former ADR | Topic | Reclassified As | Rationale |
|---|-----------|-------|-----------------|-----------|
| — | ~~ADR-021~~ | Checkpoint as First-Class Aggregate | **Design Note** | Part of Deal Lifecycle (ADR-020). Checkpoint gating semantics are covered by the Deal state machine; no separate ADR needed. |
| — | ~~ADR-025~~ | Product Search Architecture | **Implementation Discovery** | FTS + graph traversal is an implementation concern. Pattern explored during B4 development; no architectural boundary change. |
| — | ~~ADR-026~~ | Automation Scheduling Architecture | **RFC: SystemJob** | Scheduled job infrastructure already has a defined pattern (`SystemJob`). RFC to confirm reuse, not a new ADR. |

**Total: 4 mandatory ADRs. 3 former ADR candidates reclassified.**

### 3.3 Dependencies

```
Stream D (Operational Readiness)
    │
    ├── Blockers for B:
    │   ├── deal.accounting_ready not verified → B3 (Closing workflow) blocked
    │   ├── DealAccountingConsumer not active → B3 (Financial settlement) blocked
    │   ├── Consumer observability missing → ALL streams harder to debug
    │   └── embeddings table missing → B4 (Search) blocked
    │
    ▼
Stream A (Lifecycle Hardening)
    │
    ├── Blockers for B:
    │   ├── No formal Deal state machine → B1 (Lifecycle) must build it
    │   └── Dead-letter management not automated → B5 (Automation) needs reliability
    │
    ▼
Program B (Product Layer Expansion) ← WE ARE HERE
    │
    ├── B1 (Deal Domain) ─────────── foundation for all other B streams
    │   ├── B3 (Workflows) depends on B1 (lifecycle, checkpoints)
    │   └── B5 (Automation) depends on B1 (state change triggers)
    │
    ├── B2 (Organization) ────────── independent; prerequisite for multi-tenancy
    │
    ├── B3 (Workflows) ───────────── depends on B1; prerequisite for B5 triggers
    │
    ├── B4 (APIs) ────────────────── depends on B1+B2+B3 (exposes them)
    │
    └── B5 (Automation) ──────────── depends on B1+B3 (triggers from state)
```

**Critical path:** B1 → B3 → B5. B2 and B4 can overlap with B3.

---

## 4. Priority — Which Stream First?

### Recommendation: B1 → B2 ‖ B3 → B4 ‖ B5

```
Week 1-2:  B1 — Deal Domain (foundation)
Week 2-3:  B2 — Organization Domain ‖ B3 — Business Workflows (parallel)
Week 3-4:  B4 — Product API ‖ B5 — Automation (parallel)
```

### Rationale

| # | Stream | Priority | Rationale |
|---|--------|:--------:|-----------|
| 1 | **B1 — Deal Domain** | **P0** | Foundation for everything. Without a unified state machine, checkpoints, and timeline, no other stream can produce a coherent product. Fixes 2 CRITICAL bugs (conflicting CHECK constraints, no lifecycle progression). 1 ADR only. |
| 2 | **B3 — Business Workflows** | **P1** | Highest user-facing value after foundation. SLA enforcement, compliance gating, mortgage/registration workflows are what realtors actually do. Depends on B1 (needs lifecycle). |
| 3 | **B2 — Organization Domain** | **P1** | Enables multi-tenancy. Epic 3 already designed and approved — just needs merge + wiring. Can run parallel to B3 (independent). 1 ADR. |
| 4 | **B4 — Product API** | **P2** | Exposes B1+B2+B3 to frontend. Must come after core domain is stable. Search is implementation discovery (no ADR). |
| 5 | **B5 — Automation** | **P2** | Highest long-term value (AI-driven operations), but depends on B1 triggers + B3 data. Can run parallel to B4. |

### What NOT to start yet

- ❌ **Do not start B3 (Workflows) before B1** — mortgage/registration workflows need a stable deal lifecycle to attach to
- ❌ **Do not start B5 (Automation) before B1+B3** — automation triggers depend on deal state changes and SLA data
- ❌ **Do not start B4 (Search) before Stream D** — `embeddings` table must exist (Stream D blocker B4)
- ❌ **Do not pursue Stream C (Knowledge Graph) concurrently** — it competes for the same developer bandwidth and has lower immediate product value

### Effort Estimation

| Stream | Implementation Changes | ADRs | Est. Days | Risk |
|--------|:---------------------:|:----:|:---------:|:----:|
| B1 — Deal Domain | 5 | 1 | 5-7 | Medium (data migration) |
| B2 — Organization | 3 | 1 | 3-5 | Low (already designed) |
| B3 — Workflows | 7 | 2 | 8-12 | High (new bounded contexts) |
| B4 — APIs | 5 | 0 | 5-7 | Medium (search complexity) |
| B5 — Automation | 5 | 0 | 5-7 | Medium (scheduling infra) |
| **Total** | **25** | **4** | **26-38** | — |

---

## 5. Quick Wins (Week 1)

Before deep architectural work, these can be done immediately (no ADR, low risk):

1. **Merge OrganizationProfile to master** (I5) — review + merge existing branch, 1 day. Epic 3 Stream 1 already designed and approved — just needs merge + wiring. Unlocks multi-tenancy for all subsequent streams.

2. **Fix conflicting CHECK constraints** (I1) — drop old constraint `valid_deal_status`, keep `ck_deal_status`. 1 migration, 30 minutes. Resolves a CRITICAL bug blocking deal creation.

3. **Add `lifecycle_stage` to Deal model** (I2) — 1 migration + model update + CHECK constraint. 1 hour. Foundation for the lifecycle state machine (ADR-020).

4. **Wire TimelineService to DB** (I3) — wrap existing stubs, auto-record on deal mutations. 1 day. Delivers visible timeline data immediately.

5. **Add filtered deal listing** (I15) — query params (`status`, `organization_id`, `date_from`, `date_to`) on existing endpoint. 2 hours. First visible API improvement.

These 5 quick wins deliver visible progress while ADRs are being written for B1/B3.

---

## 6. Product Capability Matrix

| Capability | Status | Owner |
|---|---|---|
| Upload document | ✅ | Document Intake |
| OCR | ✅ | Intake |
| Classification | ✅ | Intake |
| Deal creation | ✅ | DCR |
| Deal lifecycle | 🟡 | Deal Domain |
| Timeline | ⚪ | B1 |
| Checkpoints | ⚪ | B1 |
| SLA | ⚪ | B3 |
| Mortgage | ⚪ | B3 |
| Registration | ⚪ | B3 |
| Closing | ⚪ | B3 |
| Notifications | 🟡 | B5 |
| Automation | ⚪ | B5 |
| Analytics | ⚪ | Future |

**Legend:**
- ✅ Complete — implemented, verified, in production
- 🟡 In Progress — partially implemented, active development
- ⚪ Planned — scoped for Program B, not yet started

---

## 7. Risks and Mitigations

| Risk | Severity | Mitigation |
|------|:--------:|------------|
| **Conflicting CHECK constraints break deal creation** | CRITICAL | Fix first (I1) — drop old constraint, test with existing data |
| **Dual document tables (`public.documents` vs `document_intake`)** | HIGH | Canonical Data Contract already enforced; `public.documents` is legacy — do not add new features to it |
| **Autonomous services scaffolding has no tests** | MEDIUM | Add unit tests alongside wiring; don't trust stub behavior |
| **OrganizationProfile merge conflicts with master** | MEDIUM | Review Epic 3 Stream 1 branch first; resolve conflicts before merge |
| **Mortgage/Registration workflows need external integrations** | HIGH | ADR-023/024 should define integration boundaries and mock-first strategy |
| **Scheduled jobs may conflict with existing SystemJob infrastructure** | MEDIUM | RFC to confirm SystemJob reuse; prefer SystemJob over external cron for observability |
| **Stream D/A not yet complete** | MEDIUM | B1/B2 can start independently; B3/B5 need Stream D for observability |

---

## 8. Architecture Freeze Boundaries

The following are **frozen** and require ADR for any changes:

| Boundary | Frozen Since | Change Procedure |
|----------|:------------:|------------------|
| Canonical Data Contract | Epic 3 | ADR required for changing `public.document_intake` ownership |
| Event Backbone topology | Epic 3 Freeze Record | New consumer → RFC; cross-consumer → ADR |
| Consumer ownership matrix | Epic 3 Freeze Record | Adding consumers → RFC; changing existing → ADR |
| Platform Layer (Users, Auth, Roles) | Architecture Freeze V1 | ADR required |
| Compliance Kernel (Epic 3 Streams 1-2) | Epic 3 Foundation | RFC within stream; ADR for cross-stream |
| `document.ready` payload contract | DCR ADR-005 / KR ADR-005 | ADR required |

**Program B operates in the Product Layer** — none of the proposed changes modify frozen Platform or Event Backbone contracts. The 4 ADRs are for new product-layer architectural decisions, not changes to frozen boundaries.

---

## 9. Appendix: Files Analyzed

| File/Directory | Purpose |
|----------------|---------|
| `backend/models/` | All 40+ SQLAlchemy models |
| `backend/services/` | All service layer code |
| `backend/api/` | All route modules + router |
| `backend/infrastructure/` | Event backbone (publisher, consumers) |
| `backend/accounting/` | Accounting domain |
| `docs/architecture/stream-a-discovery.md` | Lifecycle/Bounded Context analysis |
| `docs/architecture/stream-a-phase-a2-audit.md` | Retry policy audit |
| `docs/architecture/deal-lifecycle-state-machine.md` | Deal state machine analysis |
| `docs/architecture/architecture_assessment_post_epic3.md` | Post-Epic 3 assessment |
| `docs/architecture/epic3-freeze-record.md` | Freeze boundaries |
| `docs/architecture/canonical-data-contract.md` | Data contract |
| `docs/epics/epic3/STATUS.md` | Epic 3 status |
| `docs/epics/epic3/stream-01-organization-profile/proposal.md` | Organization profile design |
| `docs/architecture/stream-d-discovery.md` | Operational readiness discovery |

---

*End of Program B Architecture Discovery*
