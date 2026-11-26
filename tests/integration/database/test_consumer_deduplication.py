"""Tests for Persistent Consumer Deduplication Store backed by app.consumer_dedup_log."""
from uuid import uuid4
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, AsyncSession

from backend.platform.database.postgres_dedup import PostgresConsumerDedupStore

@pytest.mark.asyncio
async def test_consumer_deduplication_idempotency(
    session_factory: async_sessionmaker[AsyncSession],
    seeded_tenants_and_users: dict,
):
    """Verify consumer deduplication prevents duplicate event processing across consumers."""
    tenant_a = seeded_tenants_and_users["tenant_a"]
    store = PostgresConsumerDedupStore(session_factory=session_factory, tenant_id=tenant_a)
    
    event_id = uuid4()
    consumer = "crm_sync_engine"

    # Initially event is not processed
    assert not await store.is_processed(consumer, event_id)

    # First record returns True
    first_record = await store.record_processed(consumer, event_id, "DealClosedEvent")
    assert first_record is True

    # Now marked as processed
    assert await store.is_processed(consumer, event_id) is True

    # Duplicate record returns False
    duplicate_record = await store.record_processed(consumer, event_id, "DealClosedEvent")
    assert duplicate_record is False

@pytest.mark.asyncio
async def test_consumer_deduplication_isolation_across_consumers(
    session_factory: async_sessionmaker[AsyncSession],
    seeded_tenants_and_users: dict,
):
    """Verify different consumers independently process the same event."""
    tenant_a = seeded_tenants_and_users["tenant_a"]
    store = PostgresConsumerDedupStore(session_factory=session_factory, tenant_id=tenant_a)

    event_id = uuid4()
    consumer_1 = "accounting_ledger_consumer"
    consumer_2 = "analytics_pipeline_consumer"

    # Record for consumer 1
    assert await store.record_processed(consumer_1, event_id, "PaymentReceived") is True
    assert await store.is_processed(consumer_1, event_id) is True

    # Consumer 2 has NOT processed it yet
    assert await store.is_processed(consumer_2, event_id) is False
    assert await store.record_processed(consumer_2, event_id, "PaymentReceived") is True
    assert await store.is_processed(consumer_2, event_id) is True
