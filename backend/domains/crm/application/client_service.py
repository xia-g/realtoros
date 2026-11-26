"""Client application service managing CRM workflows."""
from uuid import UUID
from typing import Optional
from backend.domains.crm.models import Client, ClientPreference, ClientRepository
from backend.domains.shared.models import DomainEvent
from backend.platform.database.uow import UnitOfWork
from backend.platform.session.context import TenantContext
from backend.platform.errors.base import EntityNotFoundError


class ClientApplicationService:
    def __init__(self, client_repo: ClientRepository, uow: UnitOfWork):
        self._repo = client_repo
        self._uow = uow

    async def create_lead(
        self,
        ctx: TenantContext,
        full_name: str,
        phone: str,
        email: Optional[str] = None
    ) -> Client:
        async with self._uow:
            client = Client(
                tenant_id=ctx.tenant_id,
                full_name=full_name,
                phone=phone,
                email=email,
                status="lead"
            )
            await self._repo.save(client)
            
            event = DomainEvent(
                tenant_id=ctx.tenant_id,
                aggregate_type="Client",
                aggregate_id=client.id,
                event_type="CLIENT_LEAD_CREATED",
                payload={"client_id": str(client.id), "phone": phone, "full_name": full_name}
            )
            self._uow.stage_event(event)
            await self._uow.commit()

        return client

    async def qualify_client(
        self,
        ctx: TenantContext,
        client_id: UUID,
        assigned_realtor_id: UUID,
        budget_min: float,
        budget_max: float,
        property_type: str = "apartment"
    ) -> Client:
        async with self._uow:
            client = await self._repo.get_by_id(client_id)
            if not client:
                raise EntityNotFoundError("Client", client_id)

            client.qualify(assigned_realtor_id)
            pref = ClientPreference(
                client_id=client.id,
                target_property_type=property_type,
                budget_min=budget_min,
                budget_max=budget_max
            )
            client.set_preferences(pref)

            await self._repo.save(client)
            
            event = DomainEvent(
                tenant_id=ctx.tenant_id,
                aggregate_type="Client",
                aggregate_id=client.id,
                event_type="CLIENT_QUALIFIED",
                payload={"client_id": str(client.id), "realtor_id": str(assigned_realtor_id)}
            )
            self._uow.stage_event(event)
            await self._uow.commit()

        return client
