# REALTOROS — P0.6-D2 AI Gateway Review

**Task:** `p0-6-d2-ar1`  
**Package:** `pkg-backend-002`  
**Date:** 2026-11-23  
**Role:** Antigravity — Independent Acceptance Authority

---

## 1. EXECUTIVE SUMMARY

AI gateway — autonomy levels (L0–L5), approval gates (G1–G5), legal gates (L-001–L-007), and fail-closed D10/D16 behavior — is **correctly implemented at the application boundary** and enforced in actual execution paths. L5 is unconditionally prohibited. Legal gates block D10/D16 tools unless specialist sign-off is recorded. However, all enforcement is in-memory; no database persistence of sign-offs, pending approvals, or audit records exists.

---

## 2. AUTONOMY LEVELS (L0–L5)

**File:** `backend/platform/ai_gateway/autonomy.py`

| Level | Meaning | Permitted by Default? |
|-------|---------|----------------------|
| L0 | Read-Only / Information Retrieval | YES |
| L1 | Suggestion / Drafting (no side effects) | YES |
| L2 | Reversible Routine Tasks | YES |
| L3 | Semi-Autonomous with Tenant Policy | YES |
| L4 | High Autonomy with Post-Audit | YES |
| L5 | Fully Autonomous Unsupervised | NO — PROHIBITED |

### Enforcement (`autonomy.py:20-43`)

```python
@staticmethod
def is_permitted(tool_level, max_permitted=AutonomyLevel.L4) -> bool:
    if tool_level == AutonomyLevel.L5:
        return False
    ...

@staticmethod
def assert_permitted(tool_level, max_permitted=AutonomyLevel.L4) -> None:
    if tool_level == AutonomyLevel.L5:
        raise AutonomyPolicyViolationError("...strictly prohibited...")
```

**Verification:** L5 returns `False` even when `max_permitted=AutonomyLevel.L5` (line 24: `assert not AutonomyEvaluator.is_permitted(AutonomyLevel.L5, max_permitted=AutonomyLevel.L5)`). L5 is prohibited under ALL policies.

---

## 3. APPROVAL GATES (G1–G5)

**File:** `backend/platform/ai_gateway/gates.py`

| Gate | Meaning |
|------|---------|
| G1 | Client Communication Gate (non-templated messages) |
| G2 | Legal & Signature Gate (filings, e-signatures) |
| G3 | Deal Stage Advancement Gate (financial milestones) |
| G4 | Financial & Ledger Gate (escrow releases, payouts) |
| G5 | Compliance Override Gate (AML/risk overrides, L-001–L-007) |

### AgentActionApproval (`gates.py:19-47`)

| Field | Purpose |
|-------|---------|
| id | UUID |
| tenant_id | Tenant ownership |
| agent_session_id | Service identity |
| gate_type | G1–G5 |
| tool_name | Tool being gated |
| arguments | Tool arguments |
| status | PENDING | GRANTED | REJECTED |
| created_at | Timestamp |
| approved_by | User UUID (only USER can approve) |
| decided_at | Decision timestamp |

### Human Approval Enforcement

| Rule | Status | Evidence |
|------|--------|----------|
| `grant()` requires actor_type == USER | IMPLEMENTED | gates.py:35-36 |
| `grant()` requires user_id | IMPLEMENTED | gates.py:35 |
| `reject()` requires actor_type == USER | IMPLEMENTED | gates.py:43 |
| Service cannot self-approve | IMPLEMENTED | gates.py:35-36, 43; test line 87-88 |
| Pending approval stored in-memory | IMPLEMENTED | ai_orchestration_service.py:20 (`_pending_approvals: Dict`) |

---

## 4. LEGAL GATES (L-001–L-007)

**File:** `backend/platform/ai_gateway/legal_registry.py`

| Gate | Regulation |
|------|------------|
| L-001 | 152-FZ Personal Data Protection |
| L-002 | 115-FZ AML / Rosfinmonitoring |
| L-003 | Rosreestr Electronic Registration |
| L-004 | DKP Contract Standard Templates |
| L-005 | Electronic Signature Validity |
| L-006 | Document Retention Periods |
| L-007 | Data Localization Compliance |

### Gated Domains

| Domain | Reason |
|--------|--------|
| D10 | Tax & Regulatory |
| D16 | Compliance |

### Fail-Closed Enforcement (`legal_registry.py:40-49`)

```python
def assert_tool_executable(self, domain_id, tool_name, tenant_id):
    if domain_id in LEGAL_GATED_DOMAINS:
        if not self.is_signoff_recorded(domain_id, tenant_id):
            raise LegalGateBlockedError(...)
```

**Verification:** D10 and D16 tools are blocked fail-closed unless `record_signoff(domain_id, tenant_id)` has been called. Sign-off is per-tenant (one tenant's sign-off does not unblock another).

---

## 5. EXECUTION PIPELINE (`ai_orchestration_service.py`)

**File:** `backend/domains/ai_agents/application/ai_orchestration_service.py:22-81`

The `request_tool_execution` method enforces gates in this order:

1. **Fail-closed legal gates** (line 39): `self._legal.assert_tool_executable(domain_id, tool_name, ctx.tenant_id)` — blocks D10/D16 without sign-off
2. **Autonomy policy** (line 40): `AutonomyEvaluator.assert_permitted(required_autonomy, self._max_autonomy)` — blocks L5 and over-policy levels
3. **Human-in-the-loop gating** (lines 42-67): If `required_gate` is set, suspends and returns approval requirement; records audit entry
4. **Audit trail recording** (lines 52-61 or 69-75): Records SERVICE-attributed audit entry

**Order is security-critical:** Legal gates are checked FIRST, before any autonomy or execution logic. No bypass path exists within this method.

---

## 6. BYPASS PATH ANALYSIS

| Potential Bypass | Status | Evidence |
|------------------|--------|----------|
| Alternate service calling tool directly | NO alternate service exists in D2 scope | Single `AIOrchestrationService` is the only entry point |
| Direct tool execution circumventing `request_tool_execution` | NOT POSSIBLE | No other public method executes tools |
| Missing context (no TenantContext) | BLOCKED | `get_tenant_context` dependency required on all routes; `TenantContext` is a required parameter |
| Exception handling swallowing gate errors | NO | `assert_tool_executable` and `assert_permitted` raise exceptions that propagate |
| L5 with max_permitted=L5 | BLOCKED | `is_permitted(L5, L5)` returns False |
| D10/D16 without sign-off | BLOCKED | `assert_tool_executable` raises `LegalGateBlockedError` |
| Service self-approving | BLOCKED | `grant()` requires actor_type == USER |

**Finding:** Legal gating is enforced at the actual execution boundary (`AIOrchestrationService.request_tool_execution`), not only in documentation or a standalone evaluator. No bypass paths identified in the application code.

---

## 7. D10 AND D16 FAIL-CLOSED BEHAVIOR

**Verified by test:** `test_ai_autonomy_and_legal_gates.py::test_legal_gates_fail_closed_on_d10_and_d16`

| Scenario | Result |
|----------|--------|
| D10 tool without sign-off → `LegalGateBlockedError` | PASS |
| D10 tool error message contains all L-001..L-007 gate refs | PASS |
| D16 tool without sign-off → `LegalGateBlockedError` | PASS |
| Non-gated domain (D03, D07, D14) allowed | PASS |
| Sign-off recorded for tenant D10 unblocks that tenant only | PASS |
| Other tenant remains blocked for D10 | PASS |

---

## 8. SERVICE IDENTITY AND AUDIT ATTRIBUTION

| Aspect | Status | Evidence |
|--------|--------|----------|
| Service identity from `ctx.service_id` | IMPLEMENTED | ai_orchestration_service.py:45 |
| Audit recorded with SERVICE attribution | IMPLEMENTED | ai_orchestration_service.py:52-61 |
| Audit `record_from_context` uses actor_type from ctx | IMPLEMENTED | audit/recorder.py:55-57 |
| Pending approval `agent_session_id` = `ctx.service_id` | IMPLEMENTED | gates.py:45, ai_orchestration_service.py:45 |

---

## 9. LIMITATIONS

| Limitation | Details |
|------------|---------|
| Sign-offs stored in-memory (Python `set`) | Not persisted to database; lost on restart |
| Pending approvals stored in-memory (Python `dict`) | Not persisted; lost on restart |
| Audit records stored in-memory (Python `list`) | Not persisted; lost on restart |
| Legal gate enforcement is application-side only | No database-level enforcement |

These limitations are outside P0.6-D2 scope (no database execution permitted).

---

## 10. CONCLUSION

AI gateway is correctly implemented:
- L0–L4 permitted, L5 unconditionally prohibited under all policies
- G1–G5 approval gates require human USER authorization
- L-001–L-007 legal gates block D10/D16 fail-closed
- Enforcement occurs at actual execution boundary, in correct order
- No bypass paths identified

All enforcement is in-memory and requires Phase P0.6-E for database persistence.
