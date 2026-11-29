"""Deal application service managing real estate transaction lifecycle."""
from decimal import Decimal
from uuid import UUID
from typing import Optional
from backend.domains.deal.models import Deal, DealRepository
from backend.domains.shared.models import DomainEvent
from backend.platform.database.uow import UnitOfWork
from backend.platform.session.context import TenantContext
from backend.platform.errors.base import DomainInvariantError, EntityNotFoundError


class DealApplicationService:
    def __init__(self, deal_repo: DealRepository, uow: UnitOfWork):
        self._repo = deal_repo
        self._uow = uow

    async def create_deal(
        self,
        ctx: TenantContext,
        deal_number: str,
        transaction_price: object,
        property_id: UUID,
        lead_agent_id: Optional[UUID] = None,
    ) -> Deal:
        if ctx.user_id is None:
            raise DomainInvariantError(
                "Deal creation requires an authenticated USER actor: "
                "app.deals.lead_agent_id references public.users and cannot be NULL."
            )
        async with self._uow:
            deal = Deal(
                tenant_id=ctx.tenant_id,
                deal_number=deal_number,
                transaction_price=transaction_price,
                property_id=property_id,
                lead_agent_id=lead_agent_id or ctx.user_id,
            )
            await self._repo.save(deal)

            event = DomainEvent(
                tenant_id=ctx.tenant_id,
                aggregate_type="Deal",
                aggregate_id=deal.id,
                event_type="DEAL_INITIALIZED",
                payload={
                    "deal_id": str(deal.id),
                    "deal_number": deal.deal_number,
                    "deal_stage": deal.deal_stage,
                    "transaction_price": str(deal.transaction_price),
                },
            )
            self._uow.stage_event(event)
            await self._uow.commit()

        return deal

    async def advance_stage(
        self,
        ctx: TenantContext,
        deal_id: UUID,
        target_stage: str,
        cancellation_reason: Optional[str] = None,
    ) -> Deal:
        async with self._uow:
            deal = await self._repo.get_by_id(deal_id)
            if not deal:
                raise EntityNotFoundError("Deal", deal_id)

            deal.advance_stage(target_stage, cancellation_reason=cancellation_reason)
            await self._repo.save(deal)

            event = DomainEvent(
                tenant_id=ctx.tenant_id,
                aggregate_type="Deal",
                aggregate_id=deal.id,
                event_type="DEAL_STAGE_ADVANCED",
                payload={"deal_id": str(deal.id), "deal_stage": deal.deal_stage},
            )
            self._uow.stage_event(event)
            await self._uow.commit()

        return deal
