"""Automated tests for AI Autonomy levels (L0-L5), Approval Gates (G1-G5), and Fail-Closed Legal Gates (L-001..L-007)."""
import pytest
from uuid import uuid4
from backend.platform.ai_gateway.autonomy import AutonomyLevel, AutonomyEvaluator
from backend.platform.ai_gateway.gates import ApprovalGateType
from backend.platform.ai_gateway.legal_registry import LegalGateRegistry, LEGAL_GATES
from backend.platform.errors.base import AutonomyPolicyViolationError, LegalGateBlockedError
from backend.platform.session.context import TenantContext
from backend.platform.audit.recorder import AuditRecorder
from backend.domains.ai_agents.application.ai_orchestration_service import AIOrchestrationService


def test_autonomy_evaluator_levels_and_l5_ban():
    """Verify L0-L4 permitted within policy and L5 unconditionally prohibited."""
    # Permitted levels
    for level in [AutonomyLevel.L0, AutonomyLevel.L1, AutonomyLevel.L2, AutonomyLevel.L3, AutonomyLevel.L4]:
        assert AutonomyEvaluator.is_permitted(level, max_permitted=AutonomyLevel.L4)

    # Exceeding policy max raises AutonomyPolicyViolationError
    with pytest.raises(AutonomyPolicyViolationError, match="allows maximum"):
        AutonomyEvaluator.assert_permitted(AutonomyLevel.L3, max_permitted=AutonomyLevel.L2)

    # L5 Full Autonomy is strictly prohibited under ALL policies
    assert not AutonomyEvaluator.is_permitted(AutonomyLevel.L5, max_permitted=AutonomyLevel.L5)
    with pytest.raises(AutonomyPolicyViolationError, match="is strictly prohibited"):
        AutonomyEvaluator.assert_permitted(AutonomyLevel.L5, max_permitted=AutonomyLevel.L5)


def test_legal_gates_fail_closed_on_d10_and_d16():
    """Verify legal gates L-001..L-007 block D10 and D16 tools unless specialist sign-off is recorded."""
    registry = LegalGateRegistry()
    tid = uuid4()

    # D10 (Russian Tax & Regulatory Support) blocked fail-closed
    with pytest.raises(LegalGateBlockedError) as exc_d10:
        registry.assert_tool_executable("D10", "calculate_tax_deduction", tid)
    assert "D10" in str(exc_d10.value)
    for gate_id in LEGAL_GATES:
        assert gate_id in str(exc_d10.value)

    # D16 (Risk Detection & Compliance) blocked fail-closed
    with pytest.raises(LegalGateBlockedError) as exc_d16:
        registry.assert_tool_executable("D16", "screen_rosfinmonitoring_aml", tid)
    assert "D16" in str(exc_d16.value)

    # Non-gated domain (D03 CRM, D07 Deal, D14 Knowledge) allowed
    registry.assert_tool_executable("D03", "search_client_preferences", tid)
    registry.assert_tool_executable("D07", "calculate_deal_commission", tid)

    # Sign-off recorded for tenant unblocks D10 for that tenant only
    registry.record_signoff("D10", tid)
    assert registry.is_signoff_recorded("D10", tid)
    registry.assert_tool_executable("D10", "calculate_tax_deduction", tid)

    # Other tenant remains blocked
    other_tid = uuid4()
    with pytest.raises(LegalGateBlockedError):
        registry.assert_tool_executable("D10", "calculate_tax_deduction", other_tid)


@pytest.mark.asyncio
async def test_ai_orchestration_human_approval_gates_g1_g5():
    """Verify consequential actions trigger G1-G5 suspension and require human authorization."""
    legal_reg = LegalGateRegistry()
    audit_rec = AuditRecorder()
    service = AIOrchestrationService(legal_reg, audit_rec)

    tid = uuid4()
    ai_ctx = TenantContext(tenant_id=tid, service_id="agent-copilot", actor_type="SERVICE")

    # Request tool with G3 gate
    result = await service.request_tool_execution(
        ctx=ai_ctx,
        domain_id="D07",
        tool_name="draft_binding_sales_contract",
        required_autonomy=AutonomyLevel.L2,
        arguments={"deal_id": str(uuid4()), "price": 25000000.0},
        required_gate=ApprovalGateType.G3,
    )

    assert result["status"] == "SUSPENDED"
    assert result["required_gate"] == "G3"
    approval_id = result["approval_id"]
    assert approval_id is not None

    # Service cannot self-approve
    with pytest.raises(ValueError, match="Human approval can only be granted by an authenticated user"):
        service.grant_approval(approval_id, ai_ctx)

    # Human user approves
    user_ctx = TenantContext(tenant_id=tid, user_id=uuid4(), actor_type="USER")
    approved_appr = service.grant_approval(approval_id, user_ctx)
    assert approved_appr.status == "GRANTED"
    assert approved_appr.approved_by == user_ctx.user_id
