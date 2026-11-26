## Remediation Task: Checksum Duplicate Bug + Production Router Missing Endpoints (disposable/test)

**Date:** 2026-08-28
**Environment:** Disposable test environment (НЕ production)
**Scope:** Independent defects — fix and verify separately

---

## Defect 1: Checksum Duplicate Bug

### Code-level fix
**File:** `backend/application/deal_application_service.py`
**Method:** `_resolve_public_document_id()` (Lines 626-638)

**Before:**
```python
row = await self._session.execute(
    text("SELECT document_id FROM public.document_intake WHERE checksum = :hash"),
    {"hash": file_hash},
)
result = row.scalar_one_or_none()  # Raises MultipleResultsFound on duplicates
return str(result) if result else None
```

**After (Option 1 — deterministic resolution by earliest created_at):**
```python
row = await self._session.execute(
    text("SELECT document_id FROM public.document_intake WHERE checksum = :hash"),
    {"hash": file_hash},
)
results = row.mappings().all()
if not results:
    return None
return str(min(results, key=lambda r: r["created_at"]))  # Prefer oldest version of same file
```

**Test:**
1. Insert 2+ rows with same `checksum` into `public.document_intake` in test DB
2. Call `POST /api/v1/documents/{doc_id}/promote-to-deal`
3. Verify: deal created successfully (не FAIL)
4. Verify: only one `promoted_deal_id` set (document promotion not duplicated)
5. Verify: `public.document_intake` cleaned of obsolete rows (deprecated duplicate deleted or updated)

### Ingress mitigation (optional second fix)
**File:** `backend/application/deal_application_service.py` within `deal_application_service.py::promote_to_deal()`

Add deduplication before `_resolve_public_document_id()`:
```python
# Remove stale duplicates before promotion
cleanup_q = text("""
    DELETE FROM public.document_intake
    WHERE checksum = :checksum
      AND promoted_deal_id IS NOT NULL
      AND promoted_deal_id != :deal_id
    RETURNING id, original_filename
""")
```

---

## Defect 2: Production Router Missing Endpoints

### Add missing endpoints to deal_workflow_router
**File:** `backend/api/routes/deal_workflow.py`

**Add after existing `start_workflow` route:**
```python
router.get("/checkpoint", tags=["Deal Workflow"])
async def get_checkpoint_status(deal_id: str):
    """
    Get checkpoint status for a deal.
    Returns list of incomplete checkpoints with due dates from SLA.
    """
    from backend.services.checkpoint_service import CheckpointService
    from backend.daos.checkpoint import CheckpointRepository

    checkpoint_repo = CheckpointRepository(session)
    checkpoint_service = CheckpointService(checkpoint_repo)

    incomplete = await checkpoint_service.missing_checkpoints(deal_id)

    checkpoints = []
    for cp in incomplete:
        checkpoints.append({
            "stage": cp.stage_key,
            "due_date": cp.due_date.isoformat() if cp.due_date else None,
            "status": cp.status if hasattr(cp, "status") else "pending",
        })

    return {"deal_id": deal_id, "checkpoints": checkpoints}

router.post("/check_overdue", tags=["Deal Workflow"])
async def trigger_checkpoint_deadline_check(deal_id: str, actor: str = "system"):
    """
    Trigger SLA scan for a deal.
    Emits sla.breached event if deadlines are breached.
    """
    from backend.services.sla_service import SLAService

    sla_service = SLAService(session)
    breach_occurred = await sla_service.check_overdue(deal_id, actor)

    if breach_occurred:
        return {"message": "SLA breach event emitted", "deal_id": deal_id}
    else:
        return {"message": "No breach detected", "deal_id": deal_id}
```

**Register in router.py** (optional: might be in same module):
```python
# backend/api/router.py
from .routes.deal_workflow import deal_workflow_router  # Ensure import of full router

api_router.include_router(deal_workflow_router, prefix="", tags=["Deal Workflow"])
```

### Test
1. Have deal with pending checkpoint in test DB
2. `GET /api/v1/deals/{deal_id}/workflow/checkpoint` → verify checkpoints list returned
3. `POST /api/v1/deals/{deal_id}/workflow/check_overdue?actor=test` → verify `sla.breached` event emitted
4. Verify: consumer receives event → automation.task created via B5 adapter (idempotent)

---

## Verifiable Acceptance Criteria (disposable/test)

### Defect 1 (Checksum Duplicate Bug)
✅ **CRITICAL:** Deal promotion с duplicate checksum no longer returns HTTP 500 (MultipleResultsFound)
✅ **CRITICAL:** When 2+ rows share same `checksum`, deal created successfully from earliest row by `created_at`
✅ **CRITICAL:** After successful promotion, only ONE `promoted_deal_id` set (no duplicate promotions from same document)
✅ **VERIFICATION:** `public.document_intake` cleaned of obsolete rows (deprecated document marked with `promoted_deal_id` set, redundant rows deleted or soft-deleted)

### Defect 2 (Router Missing Endpoints)
✅ **HIGHER:** `GET /api/v1/deals/{deal_id}/workflow/checkpoint` returns list of protocol checksums with due dates
✅ **HIGHER:** `POST /api/v1/deals/{deal_id}/workflow/check_overdue?actor=test` triggers `sla.breached` event emission
✅ **HIGHER:** SLA breach consumer (B5 adapter) receives event → automation.task created (idempotent) if breach occurs
✅ **VERIFICATION:** Event flow verified: `CheckpointService._emit_checkpoint_event()` → `event_outbox` → `checkpoint.completed` event → consumer processes → `automation.task` created

---

## Execution Plan (disposable/test gate)

1. **Setup disposable test environment:**
   - Create fresh DB `realtoros_test`
   - Apply migrations 060
   - Seed test data (users, deal_playbooks residuals)
   - Start API server on test port

2. **Fix Defect 1 (Checksum Duplicate Bug):**
   - Apply `scalar_one_or_none()` → `results[0]` deterministic fix
   - If tests fail, fallback to ingress mitigation (duplicate deletion before promotion)

3. **Verify Defect 1:**
   - Create test document with duplicate checksums in `document_intake`
   - Call `POST /api/v1/documents/{doc_id}/promote-to-deal`
   - Verify HTTP 200, deal created with `document_id` from earliest row
   - Verify only ONE `promoted_deal_id` set
   - Verify obsolete rows cleaned or updated

4. **Fix Defect 2 (Router Missing Endpoints):**
   - Add `GET /checkpoint` and `POST /check_overdue` routes to `deal_workflow_router`
   - Register routes in `router.py` if needed
   - Restart API server

5. **Verify Defect 2:**
   - Create test deal with pending checkpoints
   - `GET /api/v1/deals/{id}/workflow/checkpoint` → verify checkpoints list
   - `POST /api/v1/deals/{id}/workflow/check_overdue?actor=test` → verify response + event_outbox
   - Verify SLA breach consumer path: event → task creation (idempotent)

6. **End-to-end Pilot 01 sequence (optional):**
   - Upload ДКП (test doc)
   - Lifecycle transitions
   - Promote to deal (defect 1 verified)
   - Start workflow (defect 1 no longer blocks)
   - Trigger checkpoint/check_overdue (defect 2 verified)
   - Verify `sla.breached` event emitted
   - Verify consumer creates exactly ONE `automation.task`
   - Task API assignment + claim (if task API exists)

---

## Rollback Plan (disposable/test)
- Keep original `deal_application_service.py` backup
- Revert changes if non-critical: remove new routes, keep deleted docs backup

---

## Production Impact (dry-run evidence only, NO changes)
- Both fixes are **non-breaking**:
  - Fix with deterministic `created_at` resolution prefers existing version
  - New endpoints add capability without affecting existing routes
- No schema migrations needed (no constraint changes, no UNIQUE index on `checksum`)

**NOT applied to production** until defective fix passes disposable/test gate.

---

## Root Cause Summary (evidence-based)
1. **Checksums NOT unique**: `public.document_intake` schema allows duplicates (missing UNIQUE constraint)
2. **No duplicate handling**: `_resolve_public_document_id()` queries all duplicates with `scalar_one_or_none()` → MultipleResultsFound
3. **Router gap**: sprint5 router configured with conflicting paths; minimal adapter only re-exposes `/start` end when deployment interface outcomes.
4. **Missing consumer path**: `GET /checkpoint` and `POST /check_overdue` endpoints not registered in production router; consumers cannot reach emission path

---

## Status: DRAFT — submitted for approval before execution in disposable/test