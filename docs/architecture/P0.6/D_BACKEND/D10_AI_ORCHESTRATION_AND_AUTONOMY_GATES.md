# D10 — AI Orchestration & Autonomy Gating Architecture

**Package:** P0.6-D — Backend Architecture  
**Artifact:** D10  
**Package ID:** `pkg-backend-002`  
**Phase:** P0.6-D  
**Status:** PROPOSED — ARCHITECTURE DESIGN COMPLETE (R1 RECONCILED)  
**Baseline:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Decision Alignment:** `ADR-P0.6-D-006`, `RP-012`, `RP-013`  
**Reconciliation Target:** `C14`, `ADR-P0.6-C-008` (Legal gates L-001..L-007 hard isolation; `ck_audit_actor_attribution` compliance)

---

## 1. Hybrid AI Autonomy Philosophy

REALTOROS is designed as an AI-native operating platform. However, in compliance with **RP-012 (Hybrid AI Autonomy)** and **RP-013 (Human Control and Accountability)**, AI is never granted unfettered authority over consequential, financial, or legal operations.

AI executes routine operations autonomously, but any action with legal, financial, or irreversible consequences is strictly gated by **Human-in-the-Loop (HITL) approval mechanisms**.

---

## 2. Autonomy Classification Model (L0–L5) & Legal Gates (D1-HIGH-05)

Every tool and capability available to LLM agents is tagged with an Autonomy Level:

```mermaid
flowchart TD
    subgraph AUTONOMY["AI Autonomy Levels (L0 - L5)"]
        L0["L0: Read-Only / Information Retrieval (Pure Search)"]
        L1["L1: Suggestion / Drafting (Drafts, Summaries)"]
        L2["L2: Reversible Routine Tasks (Auto-tagging)"]
        L3["L3: Semi-Autonomous with Tenant Policy (Viewing Booking)"]
        L4["L4: High Autonomy with Post-Audit (OCR Structuring)"]
        L5["L5: Fully Autonomous Unsupervised (FORBIDDEN for sensitive ops)"]
    end
    
    TOOL["AI Tool Request"] --> REG_CHECK{"Belongs to D10 or D16?"}
    REG_CHECK -->|"Yes"| LEGAL_GATE{"L-001..L-007 Legal Sign-Off Recorded?"}
    LEGAL_GATE -->|"No"| BLOCK["BLOCK: Legal Isolation Gate (ADR-P0.6-C-008)"]
    LEGAL_GATE -->|"Yes"| EVAL
    REG_CHECK -->|"No"| EVAL{"Evaluate Autonomy Level"}
    
    EVAL -->|"L0-L2"| EXEC["Direct Execution"]
    EVAL -->|"L3-L4"| GATE{"Human Gate (G1-G5) Needed?"}
    EVAL -->|"L5"| REJECT["Policy Denial"]
    
    GATE -->|"No"| EXEC
    GATE -->|"Yes"| APPROVAL["Suspend & Create Approval Request (G1-G5)"]
```

### 2.1 Hard Legal Validation Gates (L-001–L-007)
In accordance with `ADR-P0.6-C-008` and `C14`:
- **Unresolved Requirements:** L-001 (152-FZ PII), L-002 (115-FZ AML), L-003 (Rosreestr), L-004 (DKP contracts), L-005 (Electronic signatures), L-006 (Retention), and L-007 (Data localization) remain unresolved pending specialist legal review.
- **Enforcement in AI Gateway:** Any tool belonging to **D10 (Tax & Regulatory)** or **D16 (AML & Compliance)** is unconditionally blocked from autonomous execution. Even L3/L4 actions require pre-recorded specialist legal sign-off or route exclusively through Gate G5 (Compliance Override Gate).

---

## 3. Human Approval Gates (G1–G5)

| Gate | Name | Governed Actions | Authorized Human Approver |
|---|---|---|---|
| **G1** | Client Communication Gate | Sending non-templated messages or emails to clients | Assigned Realtor / Team Lead |
| **G2** | Legal & Signature Gate | Signing documents, submitting EGRN/Rosreestr filings | Legal Specialist / Broker Director |
| **G3** | Deal Stage Advancement Gate | Progressing deal past milestone (Deposit, Closing) | Senior Realtor / Deal Manager |
| **G4** | Financial & Ledger Gate | Initiating escrow releases, payments, commission payouts | Agency Chief Accountant |
| **G5** | Compliance Override Gate | Overriding AML/risk flags, L-001..L-007 gates | Compliance Officer |

---

## 4. AI vs. Human Identity & Actor Attribution (D1-LOW-03)

In strict compliance with `ck_audit_actor_attribution` in `audit.audit_records` and `C10`:
1. **AI Autonomous Execution:**
   - Runs under `TenantContext(actor_type = 'SERVICE', user_id = None, service_id = agent_session_id)`.
   - Generates audit logs with `actor_type = 'SERVICE'`, `actor_user_id = NULL`, and `actor_service_id = str(agent_session_id)`.
2. **Human Approval Action:**
   - Human operator reviews pending action via UI and approves via `POST /api/v1/approvals/{id}/grant`.
   - The approval command executes under `TenantContext(actor_type = 'USER', user_id = approver_user_id, service_id = None)`.
   - Generates audit logs with `actor_type = 'USER'`, `actor_user_id = approver_user_id`, and `actor_service_id = NULL`.
3. **Dual Accountability Audit Trail:**
   The resulting action references both the original proposal ID and the human grant ID in `statement_metadata`, establishing airtight non-repudiation.

---

## 5. Gateway Enforcement Code Contract

```python
class AIGateway:
    def __init__(self, approval_repo, audit_recorder, legal_registry):
        self._approval_repo = approval_repo
        self._audit = audit_recorder
        self._legal = legal_registry

    async def execute_tool(self, tool_call: ToolCall, ctx: TenantContext) -> ToolResult:
        # 1. Hard check on L-001..L-007 legal gates for D10 and D16 tools
        if tool_call.domain_id in ("D10", "D16"):
            if not await self._legal.is_signoff_recorded(tool_call.domain_id, ctx.tenant_id):
                raise LegalGateBlockedError(
                    f"Tool '{tool_call.tool_name}' blocked by legal gate L-001..L-007 pending legal sign-off"
                )

        # 2. Evaluate tool autonomy level and gating
        gate = self._get_required_gate(tool_call.tool_name)
        
        if gate is not None:
            # 3. Consequential action -> Suspend and register approval requirement
            approval = AgentActionApproval.create_pending(
                tenant_id=ctx.tenant_id,
                agent_session_id=tool_call.session_id,
                gate_type=gate,
                tool_name=tool_call.tool_name,
                arguments=tool_call.arguments
            )
            await self._approval_repo.save(approval)
            
            # 4. Log gating to audit trail respecting SERVICE attribution
            await self._audit.record_gated_action(approval, ctx)
            
            return ToolResult.suspended(approval_id=approval.id, gate=gate)

        # 5. Routine autonomous action -> Execute directly within tenant context
        return await self._dispatch_tool(tool_call, ctx)
```
