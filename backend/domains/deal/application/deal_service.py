"""Deal application service managing real estate transaction lifecycle."""
from uuid import UUID
from typing import Optional
from backend.domains.deal.models import Deal, DealRepository, DealWorkflowInstance
from backend.domains.shared.models import DomainEvent
from backend.platform.database.uow import UnitOfWork
from backend.platform.session.context import TenantContext
from backend.platform.errors.base import EntityNotFoundError


class DealApplicationService:
    def __init__(self, deal_repo: DealRepository, uow: UnitOfWork):
        self._repo = deal_repo
        self._uow = uow

    async def create_deal(
        self,
        ctx: TenantContext,
        deal_number: str,
        agreed_price: float,
        property_id: Optional[UUID] = None
    ) -> Deal:
        async with self._uow:
            deal = Deal(
                tenant_id=ctx.tenant_id,
                deal_number=deal_number,
                agreed_price=agreed_price,
                property_id=property_id,
                status="active",
                workflow_instance=DealWorkflowInstance(current_stage="intake")
            )
            await self._repo.save(deal)

            event = DomainEvent(
                tenant_id=ctx.tenant_id,
                aggregate_type="Deal",
                aggregate_id=deal.id,
                event_type="DEAL_INITIALIZED",
                payload={"deal_id": str(deal.id), "deal_number": deal_number, "price": agreed_price}
            )
            self._uow.stage_event(event)
            await self._uow.commit()

        return deal

    async def advance_stage(
        self,
        ctx: TenantContext,
        deal_id: UUID,
        target_stage: str
    ) -> Deal:
        async with self._uow:
            deal = await self._repo.get_by_id(deal_id)
            if not deal:
                raise EntityNotFoundError("Deal", deal_id)

            deal.advance_stage(target_stage)
            await self._repo.save(deal)

            event = DomainEvent(
                tenant_id=ctx.tenant_id,
                aggregate_type="Deal",
                aggregate_id=deal.id,
                event_type="DEAL_STAGE_ADVANCED",
                payload={"deal_id": str(deal.id), "stage": target_stage}
            )
            self._uow.stage_event(event)
            await self._uow.commit()

        return deal
