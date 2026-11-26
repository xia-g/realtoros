"""Human approval gates (G1-G5) and pending action lifecycle."""
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Optional, Dict, Any
from uuid import UUID, uuid4
from backend.platform.session.context import TenantContext


class ApprovalGateType(str, Enum):
    """Governed human approval gates per D10 §3."""
    G1 = "G1"  # Client Communication Gate (non-templated messages)
    G2 = "G2"  # Legal & Signature Gate (filings, e-signatures)
    G3 = "G3"  # Deal Stage Advancement Gate (financial milestones)
    G4 = "G4"  # Financial & Ledger Gate (escrow releases, payouts)
    G5 = "G5"  # Compliance Override Gate (AML/risk overrides, L-001..L-007)


@dataclass
class AgentActionApproval:
    """Represents a pending consequential action requiring human approval."""
    id: UUID = field(default_factory=uuid4)
    tenant_id: UUID = field(default=None)
    agent_session_id: str = ""
    gate_type: ApprovalGateType = ApprovalGateType.G1
    tool_name: str = ""
    arguments: Dict[str, Any] = field(default_factory=dict)
    status: str = "PENDING"  # 'PENDING' | 'GRANTED' | 'REJECTED'
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    approved_by: Optional[UUID] = None
    decided_at: Optional[datetime] = None

    def grant(self, user_ctx: TenantContext) -> None:
        """Grant approval by authorized human user (actor_type USER)."""
        if user_ctx.actor_type != "USER" or not user_ctx.user_id:
            raise ValueError("Human approval can only be granted by an authenticated user (actor_type USER).")
        self.status = "GRANTED"
        self.approved_by = user_ctx.user_id
        self.decided_at = datetime.now(timezone.utc)

    def reject(self, user_ctx: TenantContext) -> None:
        """Reject approval by human operator."""
        if user_ctx.actor_type != "USER":
            raise ValueError("Rejections must be performed by authenticated user.")
        self.status = "REJECTED"
        self.approved_by = user_ctx.user_id
        self.decided_at = datetime.now(timezone.utc)
