"""Tests for Transactional Outbox Publisher: SKIP LOCKED claiming, delivery, backoff, and DLQ."""
from datetime import datetime, timezone
from uuid import uuid4
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, AsyncSession

from backend.platform.database.postgres_publisher import (
    OutboxEventNotVisibleError,
    PostgresOutboxPublisher,
)

@pytest.mark.asyncio
async def test_outbox_claim_batch_skip_locked(
    session_factory: async_sessionmaker[AsyncSession],
    seeded_tenants_and_users: dict,
):
    """Verify outbox.claim_batch non-blocking claim via FOR UPDATE SKIP LOCKED."""
    tenant_a = seeded_tenants_and_users["tenant_a"]
    user_a = seeded_tenants_and_users["user_a"]
    ev_id = uuid4()
    agg_id = uuid4()

    # Stage outbox event
    async with session_factory() as session:
        await session.execute(text("SELECT app.bind_session(:t, :u, 'SERVICE', 'test')"), {"t": str(tenant_a), "u": str(user_a)})
        await session.execute(text("""
            INSERT INTO outbox.outbox_events (
                event_id, occurred_at, tenant_id, aggregate_type, aggregate_id, aggregate_seq,
                event_type, event_version, event_payload, status, attempts, next_attempt_at
            ) VALUES (
                :ev, clock_timestamp(), :t, 'Deal', :agg, 1,
                'DealCreated', '1.0.0', '{"title": "Test Deal"}'::jsonb, 'PENDING', 0, clock_timestamp()
            );
        """), {"ev": str(ev_id), "t": str(tenant_a), "agg": str(agg_id)})
        await session.commit()

    publisher = PostgresOutboxPublisher(session_factory=session_factory, worker_id="worker-test-outbox")
    batch = await publisher.claim_batch(batch_size=100, lease_seconds=30)
    assert len(batch) >= 1
    claimed_ids = {row["event_id"] for row in batch}
    assert ev_id in claimed_ids

    # Claimed row must be markable as PUBLISHED
    claimed_ev = next(r for r in batch if r["event_id"] == ev_id)
    await publisher.mark_published(claimed_ev["event_id"], claimed_ev["occurred_at"])

    # Verify status in database
    async with session_factory() as session:
        await session.execute(
            text("SELECT app.bind_session(:t, :u, 'SERVICE', 'test')"),
            {"t": str(tenant_a), "u": str(user_a)},
        )
        status = (await session.execute(text("""
            SELECT status FROM outbox.outbox_events WHERE event_id = :id AND occurred_at = :occ;
        """), {"id": str(ev_id), "occ": claimed_ev["occurred_at"]})).scalar_one()
        assert status == "PUBLISHED"

@pytest.mark.asyncio
async def test_outbox_retry_and_dead_letter_quarantine(
    session_factory: async_sessionmaker[AsyncSession],
    seeded_tenants_and_users: dict,
):
    """Verify failed attempts increment retry count and eventually route to outbox_dead_letter."""
    tenant_a = seeded_tenants_and_users["tenant_a"]
    user_a = seeded_tenants_and_users["user_a"]
    ev_id = uuid4()
    agg_id = uuid4()

    # Stage an outbox event with 4 attempts (1 attempt away from DLQ limit of 5)
    async with session_factory() as session:
        await session.execute(text("SELECT app.bind_session(:t, :u, 'SERVICE', 'test')"), {"t": str(tenant_a), "u": str(user_a)})
        await session.execute(text("""
            INSERT INTO outbox.outbox_events (
                event_id, occurred_at, tenant_id, aggregate_type, aggregate_id, aggregate_seq,
                event_type, event_version, event_payload, status, attempts, next_attempt_at
            ) VALUES (
                :ev, clock_timestamp(), :t, 'Deal', :agg, 1,
                'PoisonPillEvent', '1.0.0', '{"bad": true}'::jsonb, 'PENDING', 4, clock_timestamp()
            );
        """), {"ev": str(ev_id), "t": str(tenant_a), "agg": str(agg_id)})
        await session.commit()

    publisher = PostgresOutboxPublisher(session_factory=session_factory, worker_id="worker-test-dlq")
    
    # Claim the event
    claimed = await publisher.claim_batch(batch_size=10, lease_seconds=30)
    ev_row = next((r for r in claimed if r["event_id"] == ev_id), None)
    assert ev_row is not None
    occ_at = ev_row["occurred_at"]

    # Mark failed -> this is attempt 5, exceeding MAX_ATTEMPTS -> DLQ
    await publisher.mark_failed(ev_id, occ_at, "Simulated unrecoverable broker connection error", tenant_id=tenant_a)

    # Verify moved to DEAD_LETTER and inserted in outbox.outbox_dead_letter
    async with session_factory() as session:
        await session.execute(
            text("SELECT app.bind_session(:t, :u, 'SERVICE', 'test')"),
            {"t": str(tenant_a), "u": str(user_a)},
        )
        row = (await session.execute(text("""
            SELECT status, attempts FROM outbox.outbox_events WHERE event_id = :id AND occurred_at = :occ;
        """), {"id": str(ev_id), "occ": occ_at})).mappings().one()
        assert row["status"] == "DEAD_LETTER"
        assert row["attempts"] == 5

        dlq_row = (await session.execute(text("""
            SELECT dead_letter_reason, last_error FROM outbox.outbox_dead_letter WHERE event_id = :id AND occurred_at = :occ;
        """), {"id": str(ev_id), "occ": occ_at})).mappings().first()
        assert dlq_row is not None
        assert dlq_row["dead_letter_reason"] == "MAX_ATTEMPTS"
        assert "broker connection error" in dlq_row["last_error"]


@pytest.mark.asyncio
async def test_mark_failed_rejects_missing_tenant_context(
    session_factory: async_sessionmaker[AsyncSession],
    seeded_tenants_and_users: dict,
):
    """A failure that was not written must not be reported as a state change.

    Without a tenant bound in the session the RLS policy hides the event and an
    UPDATE matches zero rows with no error. The publisher must raise instead of
    returning, and the event must stay bounded: PROCESSING only until its lease
    expires, then re-claimable.
    """
    tenant_a = seeded_tenants_and_users["tenant_a"]
    user_a = seeded_tenants_and_users["user_a"]
    ev_id = uuid4()

    async with session_factory() as session:
        await session.execute(text("SELECT app.bind_session(:t, :u, 'SERVICE', 'test')"), {"t": str(tenant_a), "u": str(user_a)})
        await session.execute(text("""
            INSERT INTO outbox.outbox_events (
                event_id, occurred_at, tenant_id, aggregate_type, aggregate_id, aggregate_seq,
                event_type, event_version, event_payload, status, attempts, next_attempt_at
            ) VALUES (
                :ev, clock_timestamp(), :t, 'Deal', :agg, 1,
                'NoTenantContextEvent', '1.0.0', '{}'::jsonb, 'PENDING', 0, clock_timestamp()
            );
        """), {"ev": str(ev_id), "t": str(tenant_a), "agg": str(uuid4())})
        await session.commit()

    publisher = PostgresOutboxPublisher(session_factory=session_factory, worker_id="worker-tenant-missing")
    claimed = await publisher.claim_batch(batch_size=10, lease_seconds=30)
    ev_row = next((r for r in claimed if r["event_id"] == ev_id), None)
    assert ev_row is not None
    occ_at = ev_row["occurred_at"]

    with pytest.raises(OutboxEventNotVisibleError) as excinfo:
        await publisher.mark_failed(ev_id, occ_at, "should never be recorded")
    assert "tenant" in str(excinfo.value)

    async with session_factory() as session:
        await session.execute(text("SELECT app.bind_session(:t, :u, 'SERVICE', 'test')"), {"t": str(tenant_a), "u": str(user_a)})
        row = (await session.execute(text("""
            SELECT status, attempts, last_error FROM outbox.outbox_events
            WHERE event_id = :id AND occurred_at = :occ;
        """), {"id": str(ev_id), "occ": occ_at})).mappings().one()
        assert row["status"] == "PROCESSING"
        assert row["attempts"] == 0
        assert row["last_error"] is None

        # The event is not left in PROCESSING indefinitely: once the lease lapses
        # claim_batch takes it again. The lease is expired explicitly rather than
        # waited out, so the test stays deterministic.
        await session.execute(text("""
            UPDATE outbox.outbox_events SET locked_until = clock_timestamp() - interval '1 second'
            WHERE event_id = :id AND occurred_at = :occ;
        """), {"id": str(ev_id), "occ": occ_at})
        await session.commit()

    reclaimed = await publisher.claim_batch(batch_size=10, lease_seconds=30)
    assert ev_id in {r["event_id"] for r in reclaimed}


@pytest.mark.rls
@pytest.mark.asyncio
async def test_mark_failed_rejects_foreign_tenant(
    session_factory: async_sessionmaker[AsyncSession],
    seeded_tenants_and_users: dict,
):
    """A wrong tenant sees nothing, so the transition is refused and nothing is written."""
    tenant_a = seeded_tenants_and_users["tenant_a"]
    tenant_b = seeded_tenants_and_users["tenant_b"]
    user_a = seeded_tenants_and_users["user_a"]
    ev_id = uuid4()

    async with session_factory() as session:
        await session.execute(text("SELECT app.bind_session(:t, :u, 'SERVICE', 'test')"), {"t": str(tenant_a), "u": str(user_a)})
        await session.execute(text("""
            INSERT INTO outbox.outbox_events (
                event_id, occurred_at, tenant_id, aggregate_type, aggregate_id, aggregate_seq,
                event_type, event_version, event_payload, status, attempts, next_attempt_at
            ) VALUES (
                :ev, clock_timestamp(), :t, 'Deal', :agg, 1,
                'ForeignTenantEvent', '1.0.0', '{}'::jsonb, 'PENDING', 0, clock_timestamp()
            );
        """), {"ev": str(ev_id), "t": str(tenant_a), "agg": str(uuid4())})
        await session.commit()

    publisher = PostgresOutboxPublisher(session_factory=session_factory, worker_id="worker-tenant-foreign")
    claimed = await publisher.claim_batch(batch_size=10, lease_seconds=30)
    ev_row = next((r for r in claimed if r["event_id"] == ev_id), None)
    assert ev_row is not None
    occ_at = ev_row["occurred_at"]

    with pytest.raises(OutboxEventNotVisibleError):
        await publisher.mark_failed(ev_id, occ_at, "wrong tenant", tenant_id=tenant_b)

    async with session_factory() as session:
        await session.execute(text("SELECT app.bind_session(:t, :u, 'SERVICE', 'test')"), {"t": str(tenant_a), "u": str(user_a)})
        row = (await session.execute(text("""
            SELECT status, attempts FROM outbox.outbox_events WHERE event_id = :id AND occurred_at = :occ;
        """), {"id": str(ev_id), "occ": occ_at})).mappings().one()
        assert row["status"] == "PROCESSING"
        assert row["attempts"] == 0

        dlq_count = (await session.execute(text("""
            SELECT count(*) FROM outbox.outbox_dead_letter WHERE event_id = :id AND occurred_at = :occ;
        """), {"id": str(ev_id), "occ": occ_at})).scalar_one()
        assert dlq_count == 0
