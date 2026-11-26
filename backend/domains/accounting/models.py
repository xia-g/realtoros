"""D13 Accounting domain: A-12 LedgerEntry and ChartOfAccounts."""
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import List, Optional
from uuid import UUID
from backend.domains.shared.models import AggregateRoot, Entity
from backend.domains.shared.repository import Repository
from backend.platform.errors.base import DomainInvariantError


@dataclass
class ChartOfAccounts(AggregateRoot):
    """Reference table versioned with VC-1 optimistic locking (app.chart_of_accounts)."""
    account_code: str = "51"  # Russian chart of accounts: 51 (Current account), 76 (Settlements)
    name_ru: str = "Расчетные счета"
    account_type: str = "asset"  # 'asset' | 'liability' | 'equity' | 'revenue' | 'expense'
    is_active: bool = True

    @property
    def account_number(self) -> str:
        """Alias retained for callers that use the domain vocabulary."""
        return self.account_code


@dataclass
class PostingLeg(Entity):
    """Immutable single side of double-entry posting leg (app.posting_legs)."""
    ledger_entry_id: UUID = field(default=None)
    account_number: str = ""
    debit_amount: float = 0.0
    credit_amount: float = 0.0


@dataclass
class LedgerEntry(AggregateRoot):
    """A-12 LedgerEntry aggregate root (app.ledger_entries).

    Append-only and immutable. No version column in database per VC-1.
    """
    entry_number: str = ""  # human-readable posting reference, NOT NULL in schema
    deal_id: Optional[UUID] = None
    description: str = ""
    posting_date: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    legs: List[PostingLeg] = field(default_factory=list)

    def validate_double_entry_balance(self) -> None:
        """Core accounting invariant: total debit must strictly equal total credit."""
        total_debit = sum(leg.debit_amount for leg in self.legs)
        total_credit = sum(leg.credit_amount for leg in self.legs)
        if round(total_debit, 2) != round(total_credit, 2):
            raise DomainInvariantError(
                f"Double-entry imbalance: total debit ({total_debit:.2f}) != total credit ({total_credit:.2f})."
            )

    def add_leg(self, account_number: str, debit: float, credit: float) -> PostingLeg:
        leg = PostingLeg(
            ledger_entry_id=self.id,
            account_number=account_number,
            debit_amount=debit,
            credit_amount=credit,
        )
        self.legs.append(leg)
        return leg


class LedgerEntryRepository(Repository[LedgerEntry]):
    """Repository protocol for LedgerEntry aggregate."""
    async def get_by_deal(self, tenant_id: UUID, deal_id: UUID) -> List[LedgerEntry]: ...


class ChartOfAccountsRepository(Repository[ChartOfAccounts]):
    """Repository protocol for ChartOfAccounts reference entity."""
    async def get_by_number(self, tenant_id: UUID, number: str) -> ChartOfAccounts: ...
