"""AI orchestration application service with fail-closed legal gates & approval routing."""
from typing import Dict, Any, Optional
from backend.platform.session.context import TenantContext
from backend.platform.ai_gateway.autonomy import AutonomyLevel, AutonomyEvaluator
from backend.platform.ai_gateway.gates import ApprovalGateType, AgentActionApproval
from backend.platform.ai_gateway.legal_registry import LegalGateRegistry
from backend.platform.audit.recorder import AuditRecorder


class AIOrchestrationService:
    def __init__(
        self,
        legal_registry: LegalGateRegistry,
        audit_recorder: AuditRecorder,
        default_max_autonomy: AutonomyLevel = AutonomyLevel.L4
    ):
        self._legal = legal_registry
        self._audit = audit_recorder
        self._max_autonomy = default_max_autonomy
        self._pending_approvals: Dict[str, AgentActionApproval] = {}

    async def request_tool_execution(
        self,
        ctx: TenantContext,
        domain_id: str,
        tool_name: str,
        required_autonomy: AutonomyLevel,
        arguments: Dict[str, Any],
        required_gate: Optional[ApprovalGateType] = None
    ) -> Dict[str, Any]:
        """Execute or gate AI tool execution.
        
        Execution pipeline:
        1. Fail-closed legal gates L-001..L-007: blocks D10 and D16 tools unless sign-off recorded.
        2. Policy evaluation: asserts autonomy level is permitted and NOT L5.
        3. Human-in-the-loop gating: if consequential action requires G1-G5, suspends and returns approval requirement.
        4. Audit trail recording with SERVICE attribution.
        """
        self._legal.assert_tool_executable(domain_id, tool_name, ctx.tenant_id)
        AutonomyEvaluator.assert_permitted(required_autonomy, self._max_autonomy)

        if required_gate is not None:
            approval = AgentActionApproval(
                tenant_id=ctx.tenant_id,
                agent_session_id=ctx.service_id or "anonymous-ai",
                gate_type=required_gate,
                tool_name=tool_name,
                arguments=arguments,
            )
            self._pending_approvals[str(approval.id)] = approval

            await self._audit.record_from_context(
                ctx=ctx,
                table_name="ai_actions",
                record_id=approval.id,
                action="INSERT",
                statement_metadata={
                    "business_action": f"AI_ACTION_SUSPENDED_{required_gate.value}",
                    "tool": tool_name,
                }
            )
            return {
                "status": "SUSPENDED",
                "approval_id": str(approval.id),
                "required_gate": required_gate.value,
                "message": f"Action suspended pending human approval under gate {required_gate.value}."
            }

        await self._audit.record_from_context(
            ctx=ctx,
            table_name="ai_actions",
            record_id=ctx.tenant_id,
            action="INSERT",
            statement_metadata={"business_action": f"AI_TOOL_EXECUTED_{tool_name}"}
        )

        return {
            "status": "EXECUTED",
            "tool": tool_name,
            "result": {"success": True, "output": f"Simulated output of {tool_name}"}
        }

    def grant_approval(self, approval_id: str, human_ctx: TenantContext) -> AgentActionApproval:
        """Grant pending action approval by authorized human user."""
        if approval_id not in self._pending_approvals:
            raise KeyError(f"Approval with id {approval_id} not found")
        approval = self._pending_approvals[approval_id]
        approval.grant(human_ctx)
        return approval
