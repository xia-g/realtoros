"""Accounting application service managing double-entry ledger postings."""
from uuid import UUID
from typing import List, Tuple, Optional
from backend.domains.accounting.models import LedgerEntry, LedgerEntryRepository
from backend.domains.shared.models import DomainEvent
from backend.platform.database.uow import UnitOfWork
from backend.platform.session.context import TenantContext


class AccountingApplicationService:
    def __init__(self, ledger_repo: LedgerEntryRepository, uow: UnitOfWork):
        self._repo = ledger_repo
        self._uow = uow

    async def record_transaction(
        self,
        ctx: TenantContext,
        description: str,
        legs_data: List[Tuple[str, float, float]],
        deal_id: Optional[UUID] = None,
    ) -> LedgerEntry:
        """Record double-entry transaction. Enforces total debit == total credit balance."""
        async with self._uow:
            entry = LedgerEntry(
                tenant_id=ctx.tenant_id,
                description=description,
                deal_id=deal_id,
            )
            for acc, debit, credit in legs_data:
                entry.add_leg(account_number=acc, debit=debit, credit=credit)

            entry.validate_double_entry_balance()
            await self._repo.save(entry)

            event = DomainEvent(
                tenant_id=ctx.tenant_id,
                aggregate_type="LedgerEntry",
                aggregate_id=entry.id,
                event_type="LEDGER_TRANSACTION_POSTED",
                payload={"entry_id": str(entry.id), "description": description}
            )
            self._uow.stage_event(event)
            await self._uow.commit()

        return entry
