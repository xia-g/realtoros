"""Automated tests for domain aggregates, invariants, versioning, and repositories."""
import pytest
from uuid import uuid4
from backend.domains.identity.models import User
from backend.domains.organization.models import Organization, Tenant
from backend.domains.crm.models import Client, ClientPreference
from backend.domains.property.models import Property
from backend.domains.deal.models import Deal
from backend.domains.accounting.models import LedgerEntry, ChartOfAccounts
from backend.domains.shared.repository import InMemoryRepository
from backend.platform.errors.base import DomainInvariantError, ConcurrencyError, EntityNotFoundError


@pytest.mark.asyncio
async def test_aggregate_optimistic_concurrency_vc1():
    """Verify VC-1 optimistic concurrency control on aggregate roots."""
    repo = InMemoryRepository[Client]()
    tid = uuid4()
    
    client = Client(tenant_id=tid, full_name="Иван Иванов", phone="+79001234567")
    assert client.version == 1
    assert not client.is_deleted

    await repo.save(client)

    # Modify client properly (version incremented)
    client.full_name = "Иван П. Иванов"
    client.increment_version()
    assert client.version == 2
    await repo.save(client)

    # Attempt to save stale version -> ConcurrencyError
    stale_client = Client(id=client.id, tenant_id=tid, full_name="Конфликтный апдейт", version=1)
    with pytest.raises(ConcurrencyError) as exc_info:
        await repo.save(stale_client)
    assert "Concurrency conflict" in str(exc_info.value)


@pytest.mark.asyncio
async def test_soft_delete_semantics():
    """Verify soft-delete convention (deleted_at IS NULL filter)."""
    repo = InMemoryRepository[Property]()
    tid = uuid4()

    prop = Property(tenant_id=tid, address="Москва, ул. Тверская, д. 1")
    await repo.save(prop)

    fetched = await repo.get_by_id(prop.id)
    assert fetched is not None
    assert not fetched.is_deleted

    # Soft-delete
    await repo.delete(prop.id)

    # Default get_by_id filters out soft-deleted entity
    deleted_fetch = await repo.get_by_id(prop.id)
    assert deleted_fetch is None

    # Fetch with include_deleted=True retrieves soft-deleted entity
    raw_fetch = await repo.get_by_id(prop.id, include_deleted=True)
    assert raw_fetch is not None
    assert raw_fetch.is_deleted
    assert raw_fetch.deleted_at is not None


def test_deal_stage_transition_invariants():
    """Verify deal state machine transitions and invalid jump rejections."""
    tid = uuid4()
    deal = Deal(tenant_id=tid, deal_number="DEAL-2026-001", agreed_price=15000000.0)
    
    # Valid initial transition
    deal.advance_stage("verification")
    assert deal.workflow_instance.current_stage == "verification"
    assert deal.version == 2

    # Advance to escrow
    deal.advance_stage("escrow")
    assert deal.workflow_instance.current_stage == "escrow"

    # Invalid illegal transition (escrow -> closed directly, skipping registration)
    with pytest.raises(DomainInvariantError) as exc_info:
        deal.advance_stage("closed")
    assert "Invalid deal stage transition" in str(exc_info.value)


def test_double_entry_balance_invariant():
    """Verify double-entry ledger balance invariant (total debit == total credit)."""
    tid = uuid4()
    entry = LedgerEntry(tenant_id=tid, description="Commission payout")

    # Balanced legs: 50,000 debit, 50,000 credit
    entry.add_leg(account_number="51", debit=50000.0, credit=0.0)
    entry.add_leg(account_number="76", debit=0.0, credit=50000.0)
    
    # Should validate without error
    entry.validate_double_entry_balance()

    # Add unbalanced leg
    entry.add_leg(account_number="91", debit=1000.0, credit=0.0)
    with pytest.raises(DomainInvariantError) as exc_info:
        entry.validate_double_entry_balance()
    assert "Double-entry imbalance" in str(exc_info.value)
