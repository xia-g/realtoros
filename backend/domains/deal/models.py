"""D07 Deal domain: A-8 Deal aggregate."""
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import List, Optional
from uuid import UUID
from backend.domains.shared.models import AggregateRoot, Entity
from backend.domains.shared.repository import Repository
from backend.platform.errors.base import DomainInvariantError


@dataclass
class DealParty(Entity):
    deal_id: UUID = field(default=None)
    party_type: str = "buyer"  # 'buyer' | 'seller' | 'realtor' | 'escrow_agent'
    client_id: Optional[UUID] = None
    counterparty_id: Optional[UUID] = None
    role_description: str = ""


@dataclass
class DealWorkflowInstance(Entity):
    """1:1 state holder for Deal workflow progression (app.deal_workflow_instances)."""
    deal_id: UUID = field(default=None)
    current_stage: str = "intake"  # 'intake' | 'verification' | 'escrow' | 'registration' | 'closed'
    stage_entered_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


@dataclass
class Deal(AggregateRoot):
    """A-8 Deal aggregate root (app.deals)."""

    __table_args__ = {"schema": "app"}

    deal_number: str = ""
    agreed_price: float = 0.0
    status: str = "active"  # 'active' | 'completed' | 'cancelled'
    parties: List[DealParty] = field(default_factory=list)
    workflow_instance: Optional[DealWorkflowInstance] = None

    def add_party(self, party_type: str, client_id: UUID = None, counterparty_id: UUID = None) -> DealParty:
        party = DealParty(
            deal_id=self.id,
            party_type=party_type,
            client_id=client_id,
            counterparty_id=counterparty_id,
        )
        self.parties.append(party)
        self.increment_version()
        return party

    def advance_stage(self, target_stage: str) -> None:
        """Advance deal stage in accordance with business invariants."""
        if not self.workflow_instance:
            self.workflow_instance = DealWorkflowInstance(deal_id=self.id, current_stage="intake")

        allowed_transitions = {
            "intake": ["verification", "cancelled"],
            "verification": ["escrow", "cancelled"],
            "escrow": ["registration", "cancelled"],
            "registration": ["closed", "cancelled"],
            "closed": [],
            "cancelled": [],
        }

        current = self.workflow_instance.current_stage
        if target_stage not in allowed_transitions.get(current, []):
            raise DomainInvariantError(
                f"Invalid deal stage transition: cannot move from '{current}' to '{target_stage}'."
            )

        self.workflow_instance.current_stage = target_stage
        self.workflow_instance.stage_entered_at = datetime.now(timezone.utc)
        if target_stage == "closed":
            self.status = "completed"
        elif target_stage == "cancelled":
            self.status = "cancelled"
        self.increment_version()


class DealRepository(Repository[Deal]):
    """Repository protocol for Deal aggregate."""
    async def get_by_deal_number(self, tenant_id: UUID, deal_number: str) -> Optional[Deal]: ...
