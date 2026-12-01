"""Automated tests for domain aggregates, invariants, versioning, and repositories."""
import pytest
from uuid import uuid4
from backend.domains.identity.models import User
from backend.domains.organization.models import Organization, Tenant
from backend.domains.crm.models import Client, ClientPreference
from backend.domains.property.models import Property
from backend.domains.deal.models import DEAL_STAGES, Deal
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


def _deal(**overrides):
    kwargs = dict(
        tenant_id=uuid4(),
        deal_number="DEAL-2026-001",
        property_id=uuid4(),
        lead_agent_id=uuid4(),
        transaction_price=15000000.0,
    )
    kwargs.update(overrides)
    return Deal(**kwargs)


def test_deal_mirrors_canonical_app_deals_columns():
    """The aggregate speaks the canonical column vocabulary, nothing else."""
    deal = _deal()

    assert deal.deal_stage == "INITIATION"
    assert str(deal.transaction_price) == "15000000.0"
    assert not hasattr(deal, "status"), "app.deals has no status column"
    assert not hasattr(deal, "agreed_price"), "canonical column is transaction_price"
    assert not hasattr(deal, "organization_id"), "deals are scoped by tenant_id"


@pytest.mark.parametrize("missing", ["tenant_id", "property_id", "lead_agent_id"])
def test_deal_requires_canonical_not_null_fields(missing):
    """property_id and lead_agent_id are NOT NULL in app.deals and cannot be defaulted."""
    with pytest.raises(DomainInvariantError) as exc_info:
        _deal(**{missing: None})
    assert missing in str(exc_info.value)


@pytest.mark.parametrize(
    "invalid",
    [
        {"deal_number": "   "},
        {"transaction_price": 0.0},
        {"transaction_price": -1.0},
        {"deal_stage": "ESCROW"},
        {"deal_stage": "initiation"},
    ],
)
def test_deal_rejects_values_outside_canonical_ddl(invalid):
    """Blank number, non-positive price and non-canonical stages are refused."""
    with pytest.raises(DomainInvariantError):
        _deal(**invalid)


def _walk(*stages):
    """A deal that has walked the given approved edges from INITIATION."""
    deal = _deal()
    for stage in stages:
        deal.advance_stage(stage)
    return deal


def test_deal_stage_transitions_follow_the_approved_graph():
    """P-5: the Owner-approved graph is one forward chain plus two exits.

    ``INITIATION -> VERIFICATION -> MORTGAGE -> REGISTRATION -> CLOSING ->
    COMPLETED -> ARCHIVED`` walks cleanly, and ``CANCELLED`` exits from any
    working stage. Everything else — a skip, a backward move, anything out of
    a final stage — is refused and leaves the deal untouched.
    """
    deal = _deal()

    for stage in ("VERIFICATION", "MORTGAGE", "REGISTRATION", "CLOSING", "COMPLETED", "ARCHIVED"):
        deal.advance_stage(stage)
        assert deal.deal_stage == stage
    assert deal.version == 7

    cancelled = _deal()
    cancelled.advance_stage("CANCELLED", cancellation_reason="client withdrew")
    assert cancelled.deal_stage == "CANCELLED"
    assert cancelled.cancellation_reason == "client withdrew"
    cancelled.advance_stage("ARCHIVED")
    assert cancelled.deal_stage == "ARCHIVED"

    refused = (
        (_walk(), "CLOSING"),                        # skip
        (_walk(), "COMPLETED"),                      # skip
        (_walk("VERIFICATION"), "INITIATION"),       # backward
        (_walk("CANCELLED"), "COMPLETED"),           # out of an exit
        (_walk("VERIFICATION", "MORTGAGE", "REGISTRATION", "CLOSING", "COMPLETED", "ARCHIVED"),
         "INITIATION"),                              # out of the final stage
    )
    for current_deal, target in refused:
        stage_before = current_deal.deal_stage
        version_before = current_deal.version
        with pytest.raises(DomainInvariantError) as exc_info:
            current_deal.advance_stage(target)
        assert "is not approved" in str(exc_info.value)
        assert current_deal.deal_stage == stage_before
        assert current_deal.version == version_before

    with pytest.raises(DomainInvariantError) as exc_info:
        deal.advance_stage("ESCROW")
    assert "Unknown deal stage" in str(exc_info.value)


def test_canonical_stage_vocabulary_is_exactly_eight_values():
    """The stage tuple matches the CHECK constraint on app.deals.deal_stage."""
    assert set(DEAL_STAGES) == {
        "INITIATION",
        "VERIFICATION",
        "MORTGAGE",
        "REGISTRATION",
        "CLOSING",
        "COMPLETED",
        "CANCELLED",
        "ARCHIVED",
    }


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
