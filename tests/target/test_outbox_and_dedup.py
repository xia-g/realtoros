"""Automated tests for Transactional Outbox, sequencing, backoff, and deduplication."""
import pytest
from uuid import uuid4
from datetime import datetime, timezone
from backend.platform.outbox.models import OutboxEvent, DeadLetterEvent
from backend.platform.outbox.producer import OutboxProducer
from backend.platform.outbox.publisher import OutboxPublisher
from backend.platform.outbox.consumer import InMemoryConsumerDedupStore


def test_outbox_event_composite_pk_and_partitioning():
    """Verify outbox event composite PK (occurred_at, event_id) and monthly partitioning."""
    eid = uuid4()
    now = datetime(2026, 11, 22, 12, 0, 0, tzinfo=timezone.utc)
    ev = OutboxEvent(
        event_id=eid,
        occurred_at=now,
        tenant_id=uuid4(),
        aggregate_type="Deal",
        aggregate_id=uuid4(),
        aggregate_seq=1,
        event_type="DEAL_STAGE_ADVANCED",
    )
    assert ev.event_id == eid
    assert ev.occurred_at == now
    assert ev.partition_name == "outbox.outbox_events_y2026m11"


def test_outbox_producer_gapless_sequencing_and_dedup():
    """Verify gapless consecutive per-aggregate sequence allocation and event dedup."""
    producer = OutboxProducer()
    tid = uuid4()
    agg_id_1 = uuid4()
    agg_id_2 = uuid4()

    # Stage events for aggregate 1
    ev1 = producer.stage_event(tid, "Deal", agg_id_1, "DEAL_CREATED", {"title": "Deal 1"})
    ev2 = producer.stage_event(tid, "Deal", agg_id_1, "DEAL_UPDATED", {"title": "Deal 1 updated"})
    assert ev1.aggregate_seq == 1
    assert ev2.aggregate_seq == 2

    # Stage event for aggregate 2 (independent sequence)
    ev3 = producer.stage_event(tid, "Deal", agg_id_2, "DEAL_CREATED", {"title": "Deal 2"})
    assert ev3.aggregate_seq == 1

    # Stage another for aggregate 1 (continues monotonic sequence)
    ev4 = producer.stage_event(tid, "Deal", agg_id_1, "STAGE_ADVANCED", {"stage": "ACTIVE"})
    assert ev4.aggregate_seq == 3

    # Duplicate event_id detection (simulates outbox.event_dedup PK)
    fixed_eid = uuid4()
    producer.stage_event(tid, "Client", uuid4(), "CLIENT_CREATED", {}, event_id=fixed_eid)
    with pytest.raises(ValueError, match="Duplicate event identity detected"):
        producer.stage_event(tid, "Client", uuid4(), "CLIENT_CREATED", {}, event_id=fixed_eid)


@pytest.mark.asyncio
async def test_outbox_publisher_exponential_backoff_and_dlq():
    """Verify truncated exponential backoff formula with jitter and DLQ triage."""
    publisher = OutboxPublisher()

    # Backoff formula checks (C08 §6.5): B=1.0, M=300.0
    # nominal = min(300, 1.0 * 2^attempts), jitter in [0, 0.5 * nominal]
    for attempt in range(0, 10):
        delay = publisher.calculate_backoff(attempt)
        nominal = min(300.0, 1.0 * (2 ** attempt))
        assert nominal <= delay <= nominal * 1.5

    # Successful publishing
    tid = uuid4()
    ev = OutboxEvent(
        tenant_id=tid,
        aggregate_type="Client",
        aggregate_id=uuid4(),
        event_type="CLIENT_CREATED",
    )
    published = await publisher.publish_batch([ev])
    assert len(published) == 1
    assert published[0].status == "PUBLISHED"

    # Failing sink triggering retry and DLQ triage
    async def failing_sink(event: OutboxEvent) -> bool:
        return False

    failing_publisher = OutboxPublisher(event_sink=failing_sink)
    poison_ev = OutboxEvent(
        tenant_id=tid,
        aggregate_type="Payment",
        aggregate_id=uuid4(),
        event_type="PAYMENT_PROCESSED",
        failed_attempts=0,
    )

    # 4 failed attempts should increment attempts
    current = poison_ev
    for i in range(1, 5):
        result = await failing_publisher.publish_batch([current])
        assert len(result) == 1
        assert result[0].failed_attempts == i
        assert result[0].status in ("PENDING", "CLAIMED")
        current = result[0]

    # 5th failed attempt must archive to DLQ
    await failing_publisher.publish_batch([current])
    assert len(failing_publisher._dead_letters) == 1
    assert failing_publisher._dead_letters[0].aggregate_type == "Payment"
    assert failing_publisher._dead_letters[0].failed_attempts == 5


@pytest.mark.asyncio
async def test_consumer_dedup_store_idempotency():
    """Verify consumer deduplication abstraction guarantees at-most-once processing."""
    store = InMemoryConsumerDedupStore()
    consumer_name = "accounting_worker"
    event_id = uuid4()

    # Initially not processed
    assert not await store.is_processed(consumer_name, event_id)

    # First record returns True (recorded)
    assert await store.record_processed(consumer_name, event_id)

    # Subsequent record returns False (already processed)
    assert not await store.record_processed(consumer_name, event_id)
    assert await store.is_processed(consumer_name, event_id)

    # Distinct consumer with same event is tracked independently
    other_consumer = "search_indexer"
    assert not await store.is_processed(other_consumer, event_id)
    assert await store.record_processed(other_consumer, event_id)
