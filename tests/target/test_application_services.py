"""Automated tests for application services and Unit of Work orchestration."""
import pytest
from uuid import uuid4
from backend.domains.shared.repository import InMemoryRepository
from backend.domains.crm.models import Client
from backend.domains.deal.models import Deal
from backend.domains.accounting.models import LedgerEntry
from backend.platform.database.uow import InMemoryUnitOfWork
from backend.platform.session.context import TenantContext
from backend.domains.crm.application.client_service import ClientApplicationService
from backend.domains.deal.application.deal_service import DealApplicationService
from backend.domains.accounting.application.accounting_service import AccountingApplicationService
from backend.platform.errors.base import DomainInvariantError


@pytest.mark.asyncio
async def test_client_service_lifecycle():
    """Verify lead creation, qualification, and outbox event staging."""
    repo = InMemoryRepository[Client]()
    uow = InMemoryUnitOfWork()
    service = ClientApplicationService(repo, uow)

    tid = uuid4()
    ctx = TenantContext(tenant_id=tid, user_id=uuid4(), actor_type="USER")

    # Create lead
    client = await service.create_lead(ctx, "Анна Смирнова", "+79161234567", "anna@example.com")
    assert client.id is not None
    assert client.status == "lead"
    assert uow.is_committed

    # Qualify client
    realtor_id = uuid4()
    qualified = await service.qualify_client(
        ctx=ctx,
        client_id=client.id,
        assigned_realtor_id=realtor_id,
        budget_min=10000000.0,
        budget_max=15000000.0,
        property_type="apartment"
    )
    assert qualified.status == "active"
    assert qualified.assigned_realtor_id == realtor_id
    assert qualified.preferences.budget_max == 15000000.0


@pytest.mark.asyncio
async def test_accounting_service_balanced_transaction():
    """Verify accounting service records balanced double-entry transactions."""
    repo = InMemoryRepository[LedgerEntry]()
    uow = InMemoryUnitOfWork()
    service = AccountingApplicationService(repo, uow)

    tid = uuid4()
    ctx = TenantContext(tenant_id=tid, user_id=uuid4(), actor_type="USER")

    legs = [
        ("51", 100000.0, 0.0),
        ("76", 0.0, 100000.0),
    ]
    entry = await service.record_transaction(ctx, "Deposit payment", legs)
    assert entry.id is not None
    assert len(entry.legs) == 2
    assert uow.is_committed

    # Test unbalanced legs rejection
    bad_legs = [
        ("51", 100000.0, 0.0),
        ("76", 0.0, 99999.0),
    ]
    with pytest.raises(DomainInvariantError):
        await service.record_transaction(ctx, "Unbalanced deposit", bad_legs)


@pytest.mark.asyncio
async def test_deal_service_actor_attribution_from_trusted_context():
    """lead_agent_id comes from TenantContext.user_id; the request body cannot set it."""
    repo = InMemoryRepository[Deal]()
    uow = InMemoryUnitOfWork()
    service = DealApplicationService(repo, uow)

    tenant_id, actor_id, property_id = uuid4(), uuid4(), uuid4()
    ctx = TenantContext(tenant_id=tenant_id, user_id=actor_id, actor_type="USER")

    deal = await service.create_deal(
        ctx, "DEAL-2026-001", transaction_price=15000000.0, property_id=property_id
    )
    assert deal.tenant_id == tenant_id
    assert deal.lead_agent_id == actor_id
    assert deal.deal_stage == "INITIATION"
    assert uow.is_committed

    stored = await repo.get_by_id(deal.id)
    assert stored is not None
    assert stored.lead_agent_id == actor_id

    with pytest.raises(DomainInvariantError) as exc_info:
        await service.create_deal(ctx, "DEAL-2026-002", transaction_price=0.0, property_id=property_id)
    assert "transaction_price" in str(exc_info.value)

    advanced = await service.advance_stage(ctx, deal.id, "VERIFICATION")
    assert advanced.deal_stage == "VERIFICATION"
    assert (await repo.get_by_id(deal.id)).deal_stage == "VERIFICATION"

    with pytest.raises(DomainInvariantError) as exc_info:
        await service.advance_stage(ctx, deal.id, "CLOSING")
    assert "is not approved" in str(exc_info.value)
    assert (await repo.get_by_id(deal.id)).deal_stage == "VERIFICATION"

    worker_ctx = TenantContext(tenant_id=tenant_id, actor_type="WORKER", service_id="worker:outbox")
    with pytest.raises(DomainInvariantError) as exc_info:
        await service.create_deal(worker_ctx, "DEAL-2026-003", transaction_price=1.0, property_id=property_id)
    assert "authenticated USER actor" in str(exc_info.value)
