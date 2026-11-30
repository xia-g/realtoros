"""Tests for Transactional Outbox Publisher: SKIP LOCKED claiming, delivery, backoff, and DLQ."""
from datetime import datetime, timezone
from uuid import uuid4
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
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
    await publisher.mark_published(
        claimed_ev["event_id"], claimed_ev["occurred_at"], tenant_id=claimed_ev["tenant_id"]
    )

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


@pytest.mark.asyncio
async def test_mark_failed_wrong_tenant_writes_nothing(
    session_factory: async_sessionmaker[AsyncSession],
    seeded_tenants_and_users: dict,
):
    """The tenant gate is a SQL predicate, not a reliance on RLS being enforced.

    This test is deliberately unmarked: in the privileged mode the session bypasses RLS
    entirely, so only the explicit ``tenant_id`` predicates in the publisher can stop a
    worker from reading or rewriting another tenant's event. The same assertions then
    hold in the unprivileged mode, where RLS is enforced as well.
    """
    tenant_a = seeded_tenants_and_users["tenant_a"]
    tenant_b = seeded_tenants_and_users["tenant_b"]
    user_a = seeded_tenants_and_users["user_a"]
    ev_id = uuid4()

    async with session_factory() as session:
        await session.execute(
            text("SELECT app.bind_session(:t, :u, 'SERVICE', 'test')"),
            {"t": str(tenant_a), "u": str(user_a)},
        )
        await session.execute(
            text("""
                INSERT INTO outbox.outbox_events (
                    event_id, occurred_at, tenant_id, aggregate_type, aggregate_id, aggregate_seq,
                    event_type, event_version, event_payload, status, attempts, next_attempt_at
                ) VALUES (
                    :ev, clock_timestamp(), :t, 'Deal', :agg, 1,
                    'WrongTenantFailureEvent', '1.0.0', '{}'::jsonb, 'PENDING', 0, clock_timestamp()
                );
            """),
            {"ev": str(ev_id), "t": str(tenant_a), "agg": str(uuid4())},
        )
        await session.commit()

    publisher = PostgresOutboxPublisher(
        session_factory=session_factory, worker_id="worker-wrong-tenant"
    )
    claimed = await publisher.claim_batch(batch_size=10, lease_seconds=30)
    ev_row = next(r for r in claimed if r["event_id"] == ev_id)
    occ_at = ev_row["occurred_at"]

    with pytest.raises(OutboxEventNotVisibleError):
        await publisher.mark_failed(
            ev_id, occ_at, "foreign tenant failure", tenant_id=tenant_b
        )

    async with session_factory() as session:
        await session.execute(
            text("SELECT app.bind_session(:t, :u, 'SERVICE', 'test')"),
            {"t": str(tenant_a), "u": str(user_a)},
        )
        row = (
            await session.execute(
                text("""
                    SELECT status, attempts, last_error, next_attempt_at
                    FROM outbox.outbox_events
                    WHERE event_id = :id AND occurred_at = :occ;
                """),
                {"id": str(ev_id), "occ": occ_at},
            )
        ).mappings().one()
        assert row["status"] == "PROCESSING"
        assert row["attempts"] == 0
        assert row["last_error"] is None

        dlq_count = (
            await session.execute(
                text("""
                    SELECT count(*) FROM outbox.outbox_dead_letter
                    WHERE event_id = :id AND occurred_at = :occ;
                """),
                {"id": str(ev_id), "occ": occ_at},
            )
        ).scalar_one()
        assert dlq_count == 0

    # The owner's failure is still recorded: the gate refuses the wrong tenant, not all.
    await publisher.mark_failed(ev_id, occ_at, "owner tenant failure", tenant_id=tenant_a)

    async with session_factory() as session:
        await session.execute(
            text("SELECT app.bind_session(:t, :u, 'SERVICE', 'test')"),
            {"t": str(tenant_a), "u": str(user_a)},
        )
        row = (
            await session.execute(
                text("""
                    SELECT status, attempts FROM outbox.outbox_events
                    WHERE event_id = :id AND occurred_at = :occ;
                """),
                {"id": str(ev_id), "occ": occ_at},
            )
        ).mappings().one()
        assert row["status"] == "PENDING"
        assert row["attempts"] == 1


@pytest.mark.asyncio
async def test_mark_published_requires_owner_tenant(
    session_factory: async_sessionmaker[AsyncSession],
    seeded_tenants_and_users: dict,
):
    """The definer acknowledgement has no tenant of its own, so the publisher gates it.

    ``outbox.mark_published()`` rewrites whatever (event_id, occurred_at) pair it is given,
    for whichever tenant owns the row. A worker must not acknowledge another tenant's event
    and must not acknowledge an event whose owner it does not know: both are refused and the
    row stays PROCESSING until the real owner (or its lease) decides otherwise.
    """
    tenant_a = seeded_tenants_and_users["tenant_a"]
    tenant_b = seeded_tenants_and_users["tenant_b"]
    user_a = seeded_tenants_and_users["user_a"]
    ev_id = uuid4()

    async with session_factory() as session:
        await session.execute(
            text("SELECT app.bind_session(:t, :u, 'SERVICE', 'test')"),
            {"t": str(tenant_a), "u": str(user_a)},
        )
        await session.execute(
            text("""
                INSERT INTO outbox.outbox_events (
                    event_id, occurred_at, tenant_id, aggregate_type, aggregate_id, aggregate_seq,
                    event_type, event_version, event_payload, status, attempts, next_attempt_at
                ) VALUES (
                    :ev, clock_timestamp(), :t, 'Deal', :agg, 1,
                    'ForeignAckEvent', '1.0.0', '{}'::jsonb, 'PENDING', 0, clock_timestamp()
                );
            """),
            {"ev": str(ev_id), "t": str(tenant_a), "agg": str(uuid4())},
        )
        await session.commit()

    publisher = PostgresOutboxPublisher(
        session_factory=session_factory, worker_id="worker-foreign-ack"
    )
    claimed = await publisher.claim_batch(batch_size=10, lease_seconds=30)
    ev_row = next(r for r in claimed if r["event_id"] == ev_id)
    occ_at = ev_row["occurred_at"]

    with pytest.raises(OutboxEventNotVisibleError):
        await publisher.mark_published(ev_id, occ_at, tenant_id=tenant_b)

    with pytest.raises(OutboxEventNotVisibleError):
        await publisher.mark_published(ev_id, occ_at)

    async with session_factory() as session:
        await session.execute(
            text("SELECT app.bind_session(:t, :u, 'SERVICE', 'test')"),
            {"t": str(tenant_a), "u": str(user_a)},
        )
        status = (
            await session.execute(
                text("""
                    SELECT status FROM outbox.outbox_events
                    WHERE event_id = :id AND occurred_at = :occ;
                """),
                {"id": str(ev_id), "occ": occ_at},
            )
        ).scalar_one()
        assert status == "PROCESSING"

    await publisher.mark_published(ev_id, occ_at, tenant_id=tenant_a)

    async with session_factory() as session:
        await session.execute(
            text("SELECT app.bind_session(:t, :u, 'SERVICE', 'test')"),
            {"t": str(tenant_a), "u": str(user_a)},
        )
        status = (
            await session.execute(
                text("""
                    SELECT status FROM outbox.outbox_events
                    WHERE event_id = :id AND occurred_at = :occ;
                """),
                {"id": str(ev_id), "occ": occ_at},
            )
        ).scalar_one()
        assert status == "PUBLISHED"


@pytest.mark.asyncio
async def test_mark_failed_after_expired_lease_retries_event(
    session_factory: async_sessionmaker[AsyncSession],
    seeded_tenants_and_users: dict,
):
    """An event whose lease expired is claimed again and then retried, not duplicated.

    Reprocessing path: the second claim must not add attempts (only a recorded failure
    does), the recorded failure moves the event to PENDING with attempts+1 and a
    next_attempt_at in the future, and the backoff — not luck — is what gates the
    next claim.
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
                'ExpiredLeaseEvent', '1.0.0', '{}'::jsonb, 'PENDING', 0, clock_timestamp()
            );
        """), {"ev": str(ev_id), "t": str(tenant_a), "agg": str(uuid4())})
        await session.commit()

    publisher = PostgresOutboxPublisher(session_factory=session_factory, worker_id="worker-expired-lease")

    first = await publisher.claim_batch(batch_size=10, lease_seconds=30)
    ev_row = next(r for r in first if r["event_id"] == ev_id)
    occ_at = ev_row["occurred_at"]

    # Let the lease expire, then claim again: same event, no extra attempts.
    async with session_factory() as session:
        await session.execute(text("SELECT app.bind_session(:t, :u, 'SERVICE', 'test')"), {"t": str(tenant_a), "u": str(user_a)})
        await session.execute(text("""
            UPDATE outbox.outbox_events SET locked_until = clock_timestamp() - interval '1 second'
            WHERE event_id = :id AND occurred_at = :occ;
        """), {"id": str(ev_id), "occ": occ_at})
        await session.commit()

    second = await publisher.claim_batch(batch_size=10, lease_seconds=30)
    assert ev_id in {r["event_id"] for r in second}

    async with session_factory() as session:
        await session.execute(text("SELECT app.bind_session(:t, :u, 'SERVICE', 'test')"), {"t": str(tenant_a), "u": str(user_a)})
        attempts = (await session.execute(text("""
            SELECT attempts FROM outbox.outbox_events WHERE event_id = :id AND occurred_at = :occ;
        """), {"id": str(ev_id), "occ": occ_at})).scalar_one()
    assert attempts == 0, "re-claiming after a lapsed lease must not consume an attempt"

    # Record one failure: retry path, not DLQ.
    await publisher.mark_failed(ev_id, occ_at, "transient broker error", tenant_id=tenant_a)

    async with session_factory() as session:
        await session.execute(text("SELECT app.bind_session(:t, :u, 'SERVICE', 'test')"), {"t": str(tenant_a), "u": str(user_a)})
        row = (await session.execute(text("""
            SELECT status, attempts, last_error, next_attempt_at,
                   (next_attempt_at > clock_timestamp()) AS in_future
            FROM outbox.outbox_events WHERE event_id = :id AND occurred_at = :occ;
        """), {"id": str(ev_id), "occ": occ_at})).mappings().one()
    assert row["status"] == "PENDING"
    assert row["attempts"] == 1
    assert row["in_future"] is True
    assert "transient broker error" in row["last_error"]

    # Backoff gates the next claim: not claimable before next_attempt_at.
    immediate = await publisher.claim_batch(batch_size=10, lease_seconds=30)
    assert ev_id not in {r["event_id"] for r in immediate}

    async with session_factory() as session:
        await session.execute(text("SELECT app.bind_session(:t, :u, 'SERVICE', 'test')"), {"t": str(tenant_a), "u": str(user_a)})
        await session.execute(text("""
            UPDATE outbox.outbox_events SET next_attempt_at = clock_timestamp() - interval '1 second'
            WHERE event_id = :id AND occurred_at = :occ;
        """), {"id": str(ev_id), "occ": occ_at})
        await session.commit()

    after_backoff = await publisher.claim_batch(batch_size=10, lease_seconds=30)
    assert ev_id in {r["event_id"] for r in after_backoff}


class _FailingUpdateSessionFactory:
    """Fault injection: the state UPDATE raises, everything else passes through."""

    def __init__(self, inner_factory):
        self._inner_factory = inner_factory

    def __call__(self):
        return _FailingUpdateSession(self._inner_factory())


class _FailingUpdateSession:
    def __init__(self, inner):
        self._inner = inner

    async def __aenter__(self):
        await self._inner.__aenter__()
        return self

    async def __aexit__(self, *args):
        return await self._inner.__aexit__(*args)

    async def execute(self, statement, params=None):
        if "outbox.mark_failed" in str(statement) or "UPDATE outbox.outbox_events" in str(statement):
            raise DBAPIError("outbox mark_failed write", params, Exception("simulated write failure"), False)
        return await self._inner.execute(statement, params)

    async def commit(self):
        return await self._inner.commit()

    def __getattr__(self, name):
        return getattr(self._inner, name)


@pytest.mark.asyncio
async def test_mark_failed_update_error_propagates_and_writes_nothing(
    session_factory: async_sessionmaker[AsyncSession],
    seeded_tenants_and_users: dict,
):
    """A failed UPDATE must surface to the caller and leave the row untouched.

    The transaction is never committed, so the event keeps its PROCESSING state and
    its attempt count: the caller cannot mistake a failed write for a recorded failure.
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
                'UpdateErrorEvent', '1.0.0', '{}'::jsonb, 'PENDING', 0, clock_timestamp()
            );
        """), {"ev": str(ev_id), "t": str(tenant_a), "agg": str(uuid4())})
        await session.commit()

    publisher = PostgresOutboxPublisher(session_factory=session_factory, worker_id="worker-update-error")
    claimed = await publisher.claim_batch(batch_size=10, lease_seconds=30)
    ev_row = next(r for r in claimed if r["event_id"] == ev_id)
    occ_at = ev_row["occurred_at"]

    failing_publisher = PostgresOutboxPublisher(
        session_factory=_FailingUpdateSessionFactory(session_factory),
        worker_id="worker-update-error",
    )
    with pytest.raises(DBAPIError):
        await failing_publisher.mark_failed(ev_id, occ_at, "write must not be pretended", tenant_id=tenant_a)

    async with session_factory() as session:
        await session.execute(text("SELECT app.bind_session(:t, :u, 'SERVICE', 'test')"), {"t": str(tenant_a), "u": str(user_a)})
        row = (await session.execute(text("""
            SELECT status, attempts, last_error FROM outbox.outbox_events
            WHERE event_id = :id AND occurred_at = :occ;
        """), {"id": str(ev_id), "occ": occ_at})).mappings().one()
        assert row["status"] == "PROCESSING"
        assert row["attempts"] == 0
        assert row["last_error"] is None
