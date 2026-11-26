"""D12 Settlement domain: A-11 FinancialIntent aggregate."""
from dataclasses import dataclass, field
from typing import Optional
from uuid import UUID
from backend.domains.shared.models import AggregateRoot
from backend.domains.shared.repository import Repository


@dataclass
class FinancialIntent(AggregateRoot):
    """A-11 FinancialIntent aggregate root (app.financial_intents)."""
    deal_id: UUID = field(default=None)
    intent_type: str = "escrow_deposit"  # 'escrow_deposit' | 'commission_payout' | 'refund'
    amount: float = 0.0
    currency: str = "RUB"
    status: str = "pending"  # 'pending' | 'authorized' | 'settled' | 'cancelled'
    payer_client_id: Optional[UUID] = None
    recipient_counterparty_id: Optional[UUID] = None

    def authorize(self) -> None:
        self.status = "authorized"
        self.increment_version()

    def settle(self) -> None:
        self.status = "settled"
        self.increment_version()


class FinancialIntentRepository(Repository[FinancialIntent]):
    """Repository protocol for FinancialIntent aggregate."""
    async def get_by_deal(self, tenant_id: UUID, deal_id: UUID) -> FinancialIntent: ...
