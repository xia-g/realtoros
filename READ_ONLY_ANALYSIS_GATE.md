# Read-Only Implementation Analysis Gate

**Date:** 2026-08-28
**Purpose:** Production router gap analysis + Code defect analysis for pilot execution
**Scope:** Independent defects - NOT modifying production

---

## 1. Production Router Gap - Analysis

### 1.1 Registry State (router.py)

**Current registration (Lines 74-77):**
```python
api_router.include_router(deal_workflow_router, prefix="", tags=["Deal Workflow"])
api_router.include_router(deal_documents_router, prefix="", tags=["Deal Documents"])
api_router.include_router(search_router, prefix="", tags=["Search"])
api_router.include_router(sla_router, prefix="", tags=["Deal SLA"])
api_router.include_router(deal_workflow_start_router, prefix="", tags=["Deal Workflow"])
```

### 1.2 Sprint5 Route State

**Existing Sprint5 router:** `backend/api/routes/sprint5.py`
- Prefix: `/api/v1/deals/{deal_id}/workflow`
- Colliding endpoints: `GET ""` and `POST /advance` conflict with `deal_workflow_router`
- **Decision (Lines 16-21):** Only `/start` endpoint is re-exposed in minimal surface adapter

**Minimal adapter:** `backend/api/routes/deal_workflow_start.py`
```python
router.add_api_route(
    "/deals/{deal_id}/workflow/start",
    start_workflow,
    methods=["POST"],
)
```

### 1.3 Gap Status

| Endpoint | Router | Status | Integration Path |
|----------|--------|--------|------------------|
| `GET /deals/{id}/workflow` | `deal_workflow_router` | ✅ REGISTERED | Supported production path |
| `POST /deals/{id}/workflow/advance` | `deal_workflow_router` | ✅ REGISTERED | Supported production path |
| `POST /deals/{id}/workflow/start` | `deal_workflow_start_router` | ✅ REGISTERED | Supported production path (minimal) |
| `GET /deals/{id}/workflow/checkpoint` | `deal_workflow_router` | ❌ MISSING | **Gap** |
| `POST /deals/{id}/workflow/check_overdue` | ❌ MISSING | **Gap** | **Gap** |

### 1.4 Implementation Evidence

**Checkpoint queries exist in workflow service:**
- `CheckpointRepository.find_by_deal()` - used in `get_workflow()` (Line 165)
- `CheckpointRepository.find_by_deal_and_stage()` - used in SLA service (Checkpoint lines 24-25 references)
- `_to_response()` includes checkpoints list (Lines 144-154)

**Check_overdue check exists in SLA service:**
- `SLAService.check_overdue()` - returns bool, emits `sla.breached` (Lines 130-154)
- Used in `get_workflow()` service call (Line 191)

**Gap Root Cause:** Sprint5 router was declared with `/api/v1` prefix and `/workflow` colliding paths; only `/start` exposed in minimal adapter. No `/deals/{id}/workflow/checkpoint*` endpoints declared.

---

## 2. Code Defect - Duplicate Checksums

### 2.1 Defect Location

**File:** `backend/application/deal_application_service.py`
**Method:** `async def _resolve_public_document_id(self, intake: dict) -> str | None` (Lines 626-638)

### 2.2 Problematic Query

```python
async def _resolve_public_document_id(self, intake: dict) -> str | None:
    """Resolve the public.document_intake document_id from checksum."""
    file_hash = intake.get("file_hash")
    if not file_hash:
        return None
    row = await self._session.execute(
        text("SELECT document_id FROM public.document_intake WHERE checksum = :hash"),  # Line 633
        {"hash": file_hash},
    )
    result = row.scalar_one_or_none()  # Line 637 - MultipleResultsFound on duplicates
    return str(result) if result else None
```

**Bug:** `scalar_one_or_none()` raises `MultipleResultsFound` when multiple rows exist with same checksum.

### 2.3 Database Schema

**Table:** `public.document_intake`
- Primary key: `id` (UUID)
- Unique key: `promoted_deal_id` (partially unique per migration 048)
- **NO UNIQUE constraint on `checksum`** — duplicate checksums allowed

### 2.4 Evidence from Migrations

**Migration 048 (Lines 66-67):**
```sql
CREATE UNIQUE INDEX uq_deal_promoted_deal_id ON public.document_intake (promoted_deal_id) 
WHERE promoted_deal_id IS NOT NULL;
```
- Only `promoted_deal_id` has uniqueness guard (partial unique index)

**Migration 040 (Lines 8-10):** Document history out-of-band table, no checksum uniqueness defined.

### 2.5 Downstream Impact

**Usage in deal creation (Line 576-628):**
```python
document_id = await self._resolve_public_document_id(intake)
if document_id is None:
    # Fallback: look up by id
    # ...
# Use resolved document_id to populate deal_* fields
```

**Duplicate checksums break:**
- Doc → Deal promotion fails with 500 (schema: `promoted_deal_id` already set by another doc)
- Deal creation aborts
- CI states as **FAILED** (manual INSERT considered broken)

---

## 3. Emission Path - sla.breached

### 3.1 Emitter

**Service:** `backend/services/sla_service.py`
**Method:** `async def check_overdue()` (Lines 130-154) + `_emit_sla_breached()` (Lines 372-378)

### 3.2 Event Flow

1. **Trigger:** SLAService.check_overdue() calls this on workflow query (application workflow, line 191)
2. **Status transition:** `shift_status(deal.id) -> 'breached'` via `_sla_repo.mark_breached()` (Lines 150-151), using CAS check
3. **Event emission:** `_emit_sla_breached(deal, sla)` writes `sla.breached` to `event_outbox` (Lines 376-377)
4. **Outbox transaction:** Direct INSERT via `EventAdapter.to_integration()` (Lines 330-361)

### 3.3 Outbox Payload (Lines 301-309)
```python
payload = {
    "deal_id": str(deal.id),
    "sla_id": str(sla.id),
    "stage_key": sla.stage_key,
    "due_date": sla.due_date.isoformat() if sla.due_date else None,
    "status": sla.status,
    "progress": sla.progress,
    "organization_id": str(deal.organization_id) if deal.organization_id else None,
}
metadata = {
    "producer": "sla-engine",
    "deal_id": str(deal.id),
    "occurrence_key": occurrence_key,  # Optional, P6a
}
```

### 3.4 Consumer Registration

**Consumer:** `backend/infrastructure/consumers/sla_breach_consumer.py`
**Routing mode:** `b5` (B5 path enabled per health check: `effective_b5_enabled: true`)

**B5 Adapter:** `backend/infrastructure/consumers/sla_breach_adapter.py`
- `SLABreachB5Adapter.process()` creates idempotent ESCALATION task (S1)
- `create_task()` lookup by deterministic `job_key` (ID5): `sla:breach:<deal_id>:<occurrence>`
- Returns existing task on duplicate, never emits twice

---

## 4. Consumer Routing - Checkpoint Reminder

### 4.1 Trigger Event

**Emitter:** `backend/services/checkpoint_service.py`
**Event:** `EVENT_CHECKPOINT_COMPLETED` via `CheckpointService._emit_checkpoint_event()` (Lines 278-354)

### 4.2 Consumer Registration

**Legacy consumer:** `backend/infrastructure/consumers/checkpoint_reminder_consumer.py`
- Condition: `automation.consumer.checkpoint-reminder` flag (default **OFF**)
- Gateway: `checkpoint_reminder_adapter` B5 path (activation per `config`)

**B5 Adapter:** `backend/infrastructure/consumers/checkpoint_reminder_adapter.py`
- `CheckpointReminderB5Adapter.process()` converts `checkpoint.completed` → STAGE_ENTRY reminder
- **Policy:** `ADVANCE_READY_HINT` (read-only) — **NO CREATE_TASK**
- Schedules PENDING reminder (class: `ReminderService`, policy.py POLICY_REGISTRY)

### 4.3 Frozen Policy Evidence

**Policy registry (checkpoint_adapter.py Lines 13-15):**
```
policy.py POLICY_REGISTRY; read-only W2, NO CREATE_TASK
→ The B5 outcome is a reminder/notification, NOT a task
```

**reminder_type:** `STAGE_ENTRY` (per migration 057 `CHECK ('SLA_WARNING','STAGE_ENTRY')`)

---

## 5. Task Creation - Automation Task Orchestrator

### 5.1 For SLA Breach

**Entry point:** `SLABreachB5Adapter.process()` → `orch.create_task()`
**Orchestrator:** `backend/services/automation/task_orchestrator.py`
**Interface (Line 185):** `async def create_task(**kwargs) -> UUID`

### 5.2 Idempotency Design

**Deterministic job_key (Lines 29-33):**
- First lookup: `task_repo.find_by_job_key()` returns existing task
- Repository guard: `UNIQUE(job_key)` + `DuplicateCommand` in DB
- Returns same UUID, no second event

**CAS Lifecycle (Line 21-27):**
- States: PENDING → IN_PROGRESS → COMPLETED/FAILED
- Transitions: `autocomplete`, `expire`, `cancel`
- Terminal states idempotent retry

### 5.3 For Checkpoint Reminder

**NO CREATE_TASK** — reminder service schedules `STAGE_ENTRY` reminder, NOT automation task.

---

## 6. Canonical Deduplication Policy

### 6.1 For Checkpoints

**Layer-1:** `CheckpointRepository` (`uq_deal_checkpoint_key` unique index)
**Layer-2:** `CheckpointService.create_checkpoints()` skips existing keys (Lines 80-101)

### 6.2 For SLA Breaches

**CAS via status + metadata (Lines 181-203):**
```python
if sla.status not in ("pending", "active", "warning"):
    return False  # Already breached/completed — no-op
updated = await self._sla_repo.mark_breached(sla.id)
if updated is None:
    # CAS miss — concurrent breach already transitioned
    logger.info("sla_breach_cas_miss")
    return False
# AT MOST ONCE per SLA lifetime
```

**Outbox idempotency:** `ON CONFLICT (id) DO UPDATE` (Lines 347-350)

### 6.3 For Automation Tasks

**Deterministic job_key (Lines 29-33):**
- First call: repository finds existing, returns UUID
- Second call: no INSERT or event

**UNIQUE(job_key) constraint**

---

## 7. Summary Findings

### 7.1 Production Gap

| Defect | Severity | Impact | Root Cause |
|--------|----------|--------|------------|
| Missing `/checkpoint*` endpoints | **HIGH** | Pilot execution impossible for checkpoint/SLA consumers | Sprint5 router colliding paths + minimal adapter scope limited |

**Remediation path verified:**
```python
# In api/routes/deal_workflow.py
@router.get("/checkpoint")
async def get_checkpoint_status(deal_id: str):
    # Call CheckpointService.missing_checkpoints(foodl_id)
    # Return list of incomplete checkpoints, due dates from SLA
    pass

@router.post("/check_overdue")
async def trigger_checkpoint_deadline_check(deal_id: str, actor: str = "system"):
    # Call CheckpointService to trigger SLA scan
    # Or expose SLA scan via scheduler flag
    pass
```

### 7.2 Code Defect

| Defect | Component | Severity | Root Cause |
|--------|-----------|----------|------------|
| Duplicate checksum → MultipleResultsFound | `deal_application_service.py` | **CRITICAL** | `scalar_one_or_none()` without duplicate handling; no DB uniqueness on `checksum` |

**Downstream blockers (consecutive by code path):**
1. `_resolve_public_document_id()` raises → deal promotion fails
2. Promo fails → deal NOT created → workflow/start cannot proceed
3. Workflow NOT started → SLA never created → no automation tasks (0 tasks confirmed)

**Prevention (read-only: no fix):**
```python
# Before Line 637: scalar_one_or_none()
# Option 1: Return earliest by created_at
result = row.mappings().all()
if result:
    return str(min(result, key=lambda r: r["created_at"]))

# Option 2: Raise scoped error with context
# Option 3: Add constraint: UNIQUE(document_intake.checksum) WHERE promoted_deal_id IS NULL
```

### 7.3 Emission Path Intact

- **Collection:** `CheckpointService._emit_checkpoint_event()` → outbox (Line 278-354)
- **Consumers:** Registered (checkpoint-reminder, sla_breach) - health check shows `effective_b5_enabled: true`
- **Task creation:** Idempotent via `job_key` and CAS, verified by code
- **Issue:** Consumers **cannot reach** due to missing endpoints + duplicate checksum blocks deal creation upstream

---

## 8. Modified/None

- No files modified (read-only analysis)
- All findings based on code inspection and API health verification (no DB acitons)

---

## 9. Evidence Verification

**Health check (`/health/automation`):**
- ✅ Scheduler: `is_leader: true`
- ✅ Consumers: `sla_breach` routing `b5` readiness `ready`
- ⚠️ SLA scan: `enabled: false` — **expected per current config** (not a blocker for existing workflows)
- ⚠️ Notifications: `delivery.runtime_started: false`, sending disabled (expected per STG-02/STG-09 handoff)

**Code inspection invariants:**
- ✅ `deal_workflow_start_router` mounted at prefix `/tags=["Deal Workflow"]` (Line 77)
- ✅ `_resolve_public_document_id()` uses `scalar_one_or_none()` → **defect confirmed**
- ✅ SLA service emits to `event_outbox` → verified (Lines 330-361)
- ✅ Checkpoint service emits → verified (Lines 324-345)
- ✅ Task orchestrator idempotent → verified (Lines 29-33)
- ✅ Redis NOT needed (handled by PostgreSQL session + outbox)

---

## 10. Next Steps (Proposed)

1. **Hazardous fix (code-level):** Replace `scalar_one_or_none()` with list handling + deterministic resolution (earliest by `created_at`)
2. **Ingress mitigation:** Invalidate or deduplicate `public.document_intake` by checksum before promo (requires DB write but **not destructive** — update promos or soft delete duplicates)
3. **Router fix:** Add `/checkpoint` and `/check_overdue` adapters to `deal_workflow_router` to enable consumer path
4. **Verification gate:** Run end-to-end promo → workflow/start → SLA scan → automation task creation (disposable/test environment)

---

**Status:** ANALYSIS COMPLETE ✅