"""Integration test suite for concurrent worker claiming, lease renewals, and fencing tokens.

Verifies Phase 2B invariants against disposable PostgreSQL 17.10:
- TC-CLM-01: Concurrent recognition claiming exclusivity (SKIP LOCKED)
- TC-CLM-02: Concurrent decision claiming exclusivity (SKIP LOCKED)
- TC-CLM-03: Concurrent retry claiming exclusivity (SKIP LOCKED)
- TC-CLM-04: Stale lease reclamation and retry backoff
- TC-CLM-05: Stale worker completion rejected by fencing token (OBS-03)
- TC-CLM-06: Recalculate transaction rollback on stale fencing token
- TC-CLM-07: Historical quarantine boundary enforcement across all claims
- TC-CLM-08: Dedicated worker pool usage (zero calls to API pool)
- TC-CLM-09: Conditional lease renewal preserves version
- TC-CLM-10: Lease renewal rejection on expired lease
- TC-CLM-11: Lease renewal rejection on version mismatch
- TC-CLM-12: LeaseHeartbeat task cancellation on renewal failure
- TC-CLM-13: LeaseHeartbeat max renewals ceiling (15-min timeout guard)
- TC-CLM-14: Dead-letter queue quarantine at attempt 5
- TC-CLM-15: Fencing token validation in mark_failed_with_fence
- TC-CLM-16: End-to-end job_scheduler batch dispatching
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
import os
import uuid
import pytest
import asyncpg

from backend.accounting.orchestrator.db import get_worker_pool, release_worker_pool
from backend.accounting.orchestrator.event_dispatcher import (
    claim_decision_batch,
    claim_recognition_batch,
    claim_retry_batch,
    complete_recognition,
    mark_failed_with_fence,
    reclaim_stale_leases,
    renew_lease,
)
from backend.accounting.orchestrator.exceptions import StaleLeaseError
from backend.accounting.orchestrator.lease import LeaseHeartbeat
from backend.accounting.orchestrator import job_scheduler
from backend.accounting.orchestrator.workers import decision_worker, recognition_worker
from backend.accounting.replay.service import recalculate

DSN = os.getenv("REALTOROS_DISPOSABLE_DSN", "")
pytestmark = pytest.mark.skipif(
    not DSN, reason="REALTOROS_DISPOSABLE_DSN not set (disposable PostgreSQL required)"
)


@pytest.fixture(autouse=True)
async def cleanup_worker_pool():
    import backend.accounting.orchestrator.db as orch_db
    import backend.accounting.db.pool as api_pool
    from backend.accounting.replay.service import set_replay_pool
    from backend.accounting.orchestrator.db import get_worker_pool
    from backend.accounting.db.pool import set_pool_dsn

    # Override worker pool DSN to use disposable database
    orch_db.set_worker_pool_dsn(DSN)
    orch_db._lock = asyncio.Lock()
    
    # Override API pool DSN to use disposable database (for replay service)
    set_pool_dsn(DSN)
    
    # Override replay pool to use disposable database
    worker_pool = await get_worker_pool()
    set_replay_pool(worker_pool)
    
    yield
    await release_worker_pool()
    await api_pool.release_pool()
    # Reset DSN override
    orch_db.set_worker_pool_dsn(None)
    set_pool_dsn(None)
    set_replay_pool(None)
    orch_db._lock = asyncio.Lock()


@pytest.fixture
async def conn():
    connection = await asyncpg.connect(DSN)
    try:
        yield connection
    finally:
        await connection.close()


@pytest.fixture
async def test_batch(conn: asyncpg.Connection):
    """Create a temporary accounting batch for tests and cascade delete on cleanup."""
    # Find an existing company id
    company_id = await conn.fetchval(
        "SELECT id FROM compliance.company_organization_mapping LIMIT 1"
    )
    if not company_id:
        company_id = uuid.uuid4()

    batch_id = uuid.uuid4()
    await conn.execute(
        """
        INSERT INTO accounting.accounting_batch (id, company_id, source, started_at, status, created_at)
        VALUES ($1, $2, 'test_concurrency', statement_timestamp(), 'pending', statement_timestamp())
        """,
        batch_id,
        company_id,
    )

    yield {"batch_id": batch_id, "company_id": company_id}

    # Teardown: delete batch (cascades to events)
    await conn.execute("DELETE FROM accounting.accounting_batch WHERE id = $1", batch_id)


async def _insert_test_event(
    conn: asyncpg.Connection,
    company_id: uuid.UUID,
    batch_id: uuid.UUID,
    state: str = "new",
    version: int = 1,
    attempt_count: int = 0,
    next_retry_at: datetime | None = None,
    updated_at_offset_sec: float = 0.0,
    created_at_offset_sec: float = 0.0,
    event_date: datetime | None = None,
    is_synthetic: bool = False,
    canary_batch_id: uuid.UUID | None = None,
) -> uuid.UUID:
    event_id = uuid.uuid4()
    base_date = event_date or datetime.now(timezone.utc)
    # Anchor to 2026-11-14 00:01:00 UTC (satisfies >= 2026-11-14 boundary and orders before existing rows)
    base_created = datetime(2026, 11, 14, 0, 1, 0, tzinfo=timezone.utc)
    created_at = base_created + timedelta(seconds=created_at_offset_sec)
    updated_at = datetime.now(timezone.utc) + timedelta(seconds=updated_at_offset_sec)

    await conn.execute(
        """
        INSERT INTO accounting.accounting_event
            (id, company_id, batch_id, event_type, event_date, amount, currency,
             source_system, source_type, source_id, event_fingerprint,
             processing_state, decision_state, version, attempt_count, next_retry_at,
             created_at, updated_at, is_current,
             is_synthetic, canary_batch_id)
        VALUES
            ($1, $2, $3, 'client_payment', $4, $5, 'RUB',
             'bank', 'test', $6, $7,
             $8::accounting.processing_state, 'pending', $9, $10, $11,
             $12, $13, true,
             $14, $15)
        """,
        event_id,
        company_id,
        batch_id,
        base_date,
        Decimal("1000.00"),
        f"src-{event_id.hex[:8]}",
        f"fp-{event_id.hex[:12]}",
        state,
        version,
        attempt_count,
        next_retry_at,
        created_at,
        updated_at,
        is_synthetic,
        canary_batch_id,
    )
    return event_id


# -----------------------------------------------------------------------------
# TC-CLM-01: Concurrent Recognition Claiming Exclusivity
# -----------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_concurrent_recognition_claiming_exclusivity(conn, test_batch):
    batch_id = test_batch["batch_id"]
    company_id = test_batch["company_id"]

    # Seed 20 'new' events post-2026-11-14
    event_ids = []
    for i in range(20):
        eid = await _insert_test_event(conn, company_id, batch_id, state="new", created_at_offset_sec=float(i))
        event_ids.append(eid)

    # 4 concurrent workers, each claiming limit=5
    async def worker_claim():
        return await claim_recognition_batch(limit=5)

    results = await asyncio.gather(*[worker_claim() for _ in range(4)])

    claimed_ids = []
    for batch in results:
        assert len(batch) == 5
        for item in batch:
            claimed_ids.append(item["id"])
            assert item["version"] == 2

    # Verify zero duplicate claims across workers
    assert len(claimed_ids) == 20
    assert len(set(claimed_ids)) == 20
    assert set(claimed_ids) == set(event_ids)

    # Verify database state
    rows = await conn.fetch(
        "SELECT processing_state, version FROM accounting.accounting_event WHERE id = ANY($1)",
        event_ids,
    )
    assert all(r["processing_state"] == "recognizing" and r["version"] == 2 for r in rows)


# -----------------------------------------------------------------------------
# TC-CLM-02: Concurrent Decision Claiming Exclusivity
# -----------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_concurrent_decision_claiming_exclusivity(conn, test_batch):
    batch_id = test_batch["batch_id"]
    company_id = test_batch["company_id"]

    event_ids = []
    for _ in range(20):
        eid = await _insert_test_event(conn, company_id, batch_id, state="ready_for_decision", version=2)
        event_ids.append(eid)

    async def worker_claim():
        return await claim_decision_batch(limit=5)

    results = await asyncio.gather(*[worker_claim() for _ in range(4)])

    claimed_ids = []
    for batch in results:
        assert len(batch) == 5
        for item in batch:
            claimed_ids.append(item["id"])
            assert item["version"] == 3

    assert len(claimed_ids) == 20
    assert len(set(claimed_ids)) == 20
    assert set(claimed_ids) == set(event_ids)

    rows = await conn.fetch(
        "SELECT processing_state, version FROM accounting.accounting_event WHERE id = ANY($1)",
        event_ids,
    )
    assert all(r["processing_state"] == "deciding" and r["version"] == 3 for r in rows)


# -----------------------------------------------------------------------------
# TC-CLM-03: Concurrent Retry Claiming Exclusivity
# -----------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_concurrent_retry_claiming_exclusivity(conn, test_batch):
    batch_id = test_batch["batch_id"]
    company_id = test_batch["company_id"]

    now = datetime.now(timezone.utc)
    event_ids = []
    for _ in range(10):
        eid = await _insert_test_event(
            conn,
            company_id,
            batch_id,
            state="failed",
            version=3,
            attempt_count=0,
            next_retry_at=now - timedelta(days=1),
        )
        event_ids.append(eid)

    async def worker_claim():
        return await claim_retry_batch(limit=5)

    results = await asyncio.gather(worker_claim(), worker_claim())

    claimed_ids = []
    for batch in results:
        assert len(batch) == 5
        for item in batch:
            claimed_ids.append(item["id"])
            assert item["version"] == 4

    assert len(claimed_ids) == 10
    assert len(set(claimed_ids)) == 10

    rows = await conn.fetch(
        "SELECT processing_state, next_retry_at, last_error, version FROM accounting.accounting_event WHERE id = ANY($1)",
        event_ids,
    )
    assert all(
        r["processing_state"] == "new"
        and r["next_retry_at"] is None
        and r["last_error"] is None
        and r["version"] == 4
        for r in rows
    )


# -----------------------------------------------------------------------------
# TC-CLM-04: Stale Lease Reclamation and Backoff
# -----------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_stale_lease_reclamation(conn, test_batch):
    batch_id = test_batch["batch_id"]
    company_id = test_batch["company_id"]

    # 2 stale events (>300s old in recognizing)
    stale1 = await _insert_test_event(
        conn, company_id, batch_id, state="recognizing", version=2, updated_at_offset_sec=-310
    )
    stale2 = await _insert_test_event(
        conn, company_id, batch_id, state="deciding", version=2, updated_at_offset_sec=-350
    )
    # 1 active event (<300s old)
    active = await _insert_test_event(
        conn, company_id, batch_id, state="recognizing", version=2, updated_at_offset_sec=-30
    )

    reclaimed = await reclaim_stale_leases(lease_timeout_sec=300, limit=10)
    reclaimed_ids = [r["id"] for r in reclaimed]

    assert stale1 in reclaimed_ids
    assert stale2 in reclaimed_ids
    assert active not in reclaimed_ids

    # Verify stale events transitioned to failed with attempt_count=1 and version=3
    rows = await conn.fetch(
        "SELECT id, processing_state, attempt_count, version, next_retry_at, last_error FROM accounting.accounting_event WHERE id = ANY($1)",
        [stale1, stale2, active],
    )
    row_map = {r["id"]: r for r in rows}

    assert row_map[stale1]["processing_state"] == "failed"
    assert row_map[stale1]["attempt_count"] == 1
    assert row_map[stale1]["version"] == 3
    assert "Worker lease expired" in row_map[stale1]["last_error"]

    assert row_map[stale2]["processing_state"] == "failed"
    assert row_map[stale2]["attempt_count"] == 1
    assert row_map[stale2]["version"] == 3

    assert row_map[active]["processing_state"] == "recognizing"
    assert row_map[active]["version"] == 2


# -----------------------------------------------------------------------------
# TC-CLM-05: Stale Worker Completion Rejected by Fencing (OBS-03)
# -----------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_stale_worker_completion_rejected_by_fencing(conn, test_batch):
    batch_id = test_batch["batch_id"]
    company_id = test_batch["company_id"]

    event_id = await _insert_test_event(
        conn, company_id, batch_id, state="recognizing", version=2, updated_at_offset_sec=-310
    )

    # Worker A claimed at version=2, but lease expires and reclaimer runs
    reclaimed = await reclaim_stale_leases(lease_timeout_sec=300)
    assert any(r["id"] == event_id for r in reclaimed)

    # Reclaimer advanced version to 3 and marked state='failed'
    current_row = await conn.fetchrow(
        "SELECT version, processing_state FROM accounting.accounting_event WHERE id = $1",
        event_id,
    )
    assert current_row["version"] == 3
    assert current_row["processing_state"] == "failed"

    # Stale Worker A wakes up and attempts to complete with its stale fencing token (expected_version=2)
    with pytest.raises(StaleLeaseError) as exc_info:
        await complete_recognition(str(event_id), expected_version=2)

    assert "lease expired or version mismatch" in str(exc_info.value)

    # Confirm event state in DB was NOT corrupted
    unchanged_row = await conn.fetchrow(
        "SELECT version, processing_state FROM accounting.accounting_event WHERE id = $1",
        event_id,
    )
    assert unchanged_row["version"] == 3
    assert unchanged_row["processing_state"] == "failed"


# -----------------------------------------------------------------------------
# TC-CLM-06: Recalculate Transaction Rollback on Stale Fencing Token
# -----------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_recalculate_stale_lease_rollback(conn, test_batch):
    batch_id = test_batch["batch_id"]
    company_id = test_batch["company_id"]

    # Use a fixed event_date after the cutoff (2026-11-14) and in a valid partition
    event_date = datetime(2026, 11, 15, 12, 0, 0, tzinfo=timezone.utc)
    event_id = await _insert_test_event(
        conn, company_id, batch_id, state="deciding", version=2, event_date=event_date
    )

    # Seed snapshot
    snap_id = uuid.uuid4()
    inputs = {
        "event": {
            "id": str(event_id),
            "event_type": "client_payment",
            "event_date": event_date.isoformat(),
            "amount": 1000.0,
            "currency": "RUB",
            "source_system": "bank",
            "source_type": "test",
            "source_id": "src-1",
            "counterparty_id": None,
        },
        "documents": [],
        "transactions": [],
        "tax_regime": None,
        "tax_period": None,
        "snapshot_metadata": {"built_at": datetime.now(timezone.utc).isoformat()},
    }
    await conn.execute(
        """
        INSERT INTO accounting.recognition_snapshot (id, event_id, snapshot_version, inputs_json, created_at)
        VALUES ($1, $2, 1, $3::jsonb, now())
        """,
        snap_id,
        event_id,
        json.dumps(inputs),
    )

    # 1. First run a legitimate recalculate without fence to establish an initial decision
    res = await recalculate(str(event_id))
    init_decision_id = uuid.UUID(res.new_decision_id)

    init_dec_row = await conn.fetchrow(
        "SELECT superseded_at FROM accounting.accounting_decision WHERE id = $1",
        init_decision_id,
    )
    assert init_dec_row["superseded_at"] is None

    # Count decisions before failed recalculate
    dec_count_before = await conn.fetchval(
        "SELECT count(*) FROM accounting.accounting_decision WHERE event_id = $1",
        event_id,
    )

    # 2. Run recalculate with a stale expected_version (e.g. 999)
    with pytest.raises(StaleLeaseError) as exc_info:
        await recalculate(str(event_id), expected_version=999)

    assert "version mismatch" in str(exc_info.value)

    # Verify complete rollback:
    # - Decision count unchanged
    # - Initial decision remained NOT superseded
    dec_count_after = await conn.fetchval(
        "SELECT count(*) FROM accounting.accounting_decision WHERE event_id = $1",
        event_id,
    )
    assert dec_count_after == dec_count_before

    init_dec_check = await conn.fetchrow(
        "SELECT superseded_at FROM accounting.accounting_decision WHERE id = $1",
        init_decision_id,
    )
    assert init_dec_check["superseded_at"] is None


# -----------------------------------------------------------------------------
# TC-CLM-07: Historical Quarantine Boundary Enforcement
# -----------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_historical_quarantine_across_all_claims(conn):
    # Verify baseline count of historical events (< 2026-11-14)
    hist_new = await conn.fetchval(
        "SELECT count(*) FROM accounting.accounting_event WHERE created_at < '2026-11-14 00:00:00+00' AND processing_state = 'new'"
    )
    assert hist_new == 386

    # Execute all batch claim and reclamation queries with high limits
    await claim_recognition_batch(limit=500)
    await claim_decision_batch(limit=500)
    await claim_retry_batch(limit=500)
    await reclaim_stale_leases(lease_timeout_sec=1, limit=500)

    # Verify historical events remain strictly 386 and untouched
    hist_new_after = await conn.fetchval(
        "SELECT count(*) FROM accounting.accounting_event WHERE created_at < '2026-11-14 00:00:00+00' AND processing_state = 'new'"
    )
    assert hist_new_after == 386


# -----------------------------------------------------------------------------
# TC-CLM-08: Dedicated Worker Pool Usage (AC-05)
# -----------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_dedicated_worker_pool_usage(monkeypatch, test_batch, conn):
    batch_id = test_batch["batch_id"]
    company_id = test_batch["company_id"]

    event_id = await _insert_test_event(conn, company_id, batch_id, state="new")

    # Monkeypatch the API connection pool to raise an assertion if accessed
    import backend.accounting.db.pool as api_pool

    def forbidden_pool(*args, **kwargs):
        raise AssertionError("Forbidden: Worker operation attempted to acquire connection from API pool!")

    monkeypatch.setattr(api_pool, "get_pool", forbidden_pool)

    # Call claim and management functions; must not touch api_pool
    claimed = await claim_recognition_batch(limit=1)
    assert any(c["id"] == event_id for c in claimed)

    renewed = await renew_lease(str(event_id), expected_version=2)
    assert renewed is True

    completed = await complete_recognition(str(event_id), expected_version=2)
    assert completed is True


# -----------------------------------------------------------------------------
# TC-CLM-09: Conditional Lease Renewal Preserves Version
# -----------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_lease_renewal_success_and_preserves_version(conn, test_batch):
    batch_id = test_batch["batch_id"]
    company_id = test_batch["company_id"]

    event_id = await _insert_test_event(
        conn, company_id, batch_id, state="recognizing", version=2, updated_at_offset_sec=-100
    )

    before_row = await conn.fetchrow(
        "SELECT updated_at, version FROM accounting.accounting_event WHERE id = $1",
        event_id,
    )

    renewed = await renew_lease(str(event_id), expected_version=2, extension_sec=300)
    assert renewed is True

    after_row = await conn.fetchrow(
        "SELECT updated_at, version FROM accounting.accounting_event WHERE id = $1",
        event_id,
    )

    assert after_row["version"] == 2  # Fencing token preserved
    assert after_row["updated_at"] > before_row["updated_at"]  # Lease extended


# -----------------------------------------------------------------------------
# TC-CLM-10: Lease Renewal Rejection on Expired Lease
# -----------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_lease_renewal_rejected_when_expired(conn, test_batch):
    batch_id = test_batch["batch_id"]
    company_id = test_batch["company_id"]

    # Event updated 305 seconds ago (> 300s lease)
    event_id = await _insert_test_event(
        conn, company_id, batch_id, state="recognizing", version=2, updated_at_offset_sec=-305
    )

    renewed = await renew_lease(str(event_id), expected_version=2, extension_sec=300)
    assert renewed is False  # Cannot renew expired lease


# -----------------------------------------------------------------------------
# TC-CLM-11: Lease Renewal Rejection on Version Mismatch
# -----------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_lease_renewal_rejected_on_version_mismatch(conn, test_batch):
    batch_id = test_batch["batch_id"]
    company_id = test_batch["company_id"]

    event_id = await _insert_test_event(
        conn, company_id, batch_id, state="recognizing", version=5, updated_at_offset_sec=-20
    )

    # Stale version supplied
    renewed = await renew_lease(str(event_id), expected_version=4, extension_sec=300)
    assert renewed is False


# -----------------------------------------------------------------------------
# TC-CLM-12: LeaseHeartbeat Task Cancellation on Renewal Failure
# -----------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_lease_heartbeat_cancels_on_rejection(conn, test_batch):
    batch_id = test_batch["batch_id"]
    company_id = test_batch["company_id"]

    # Seed event that is already expired
    event_id = await _insert_test_event(
        conn, company_id, batch_id, state="recognizing", version=2, updated_at_offset_sec=-310
    )

    async def long_running_task():
        async with LeaseHeartbeat(
            str(event_id),
            expected_version=2,
            interval_sec=0.05,
            lease_duration_sec=300,
        ):
            await asyncio.sleep(1.0)

    with pytest.raises(StaleLeaseError) as exc_info:
        await long_running_task()

    assert "Lease renewal rejected" in str(exc_info.value)


# -----------------------------------------------------------------------------
# TC-CLM-13: LeaseHeartbeat Max Renewals Ceiling (Bounded Maximum Duration)
# -----------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_lease_heartbeat_max_renewals_ceiling(conn, test_batch):
    batch_id = test_batch["batch_id"]
    company_id = test_batch["company_id"]

    event_id = await _insert_test_event(
        conn, company_id, batch_id, state="recognizing", version=2, updated_at_offset_sec=0
    )

    async def excessive_duration_task():
        # Hard cap set to 2 renewals for testing speed
        async with LeaseHeartbeat(
            str(event_id),
            expected_version=2,
            interval_sec=0.02,
            max_renewals=2,
        ):
            await asyncio.sleep(0.5)

    with pytest.raises(StaleLeaseError) as exc_info:
        await excessive_duration_task()

    assert "exceeded maximum lease duration" in str(exc_info.value)


# -----------------------------------------------------------------------------
# TC-CLM-14: Dead-Letter Queue Quarantine at Attempt 5
# -----------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_dlq_quarantine_at_attempt_5(conn, test_batch):
    batch_id = test_batch["batch_id"]
    company_id = test_batch["company_id"]

    # 1. Event with attempt_count=5 should NOT be claimed for retry even if past retry time
    past = datetime.now(timezone.utc) - timedelta(seconds=10)
    dlq_event = await _insert_test_event(
        conn, company_id, batch_id, state="failed", version=5, attempt_count=5, next_retry_at=past
    )

    retry_claimed = await claim_retry_batch(limit=10)
    assert not any(c["id"] == dlq_event for c in retry_claimed)

    # 2. Reclaiming an event at attempt 4 pushes it to attempt 5, with next_retry_at = NULL (DLQ)
    expiring_event = await _insert_test_event(
        conn, company_id, batch_id, state="recognizing", version=4, attempt_count=4, updated_at_offset_sec=-310
    )
    reclaimed = await reclaim_stale_leases(lease_timeout_sec=300)
    rec_item = next((r for r in reclaimed if r["id"] == expiring_event), None)
    assert rec_item is not None
    assert rec_item["attempt_count"] == 5

    dlq_check = await conn.fetchrow(
        "SELECT next_retry_at, attempt_count, processing_state FROM accounting.accounting_event WHERE id = $1",
        expiring_event,
    )
    assert dlq_check["attempt_count"] == 5
    assert dlq_check["next_retry_at"] is None  # Quarantined in DLQ


# -----------------------------------------------------------------------------
# TC-CLM-15: Fencing Token Validation in mark_failed_with_fence
# -----------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_mark_failed_with_fence(conn, test_batch):
    batch_id = test_batch["batch_id"]
    company_id = test_batch["company_id"]

    event_id = await _insert_test_event(
        conn, company_id, batch_id, state="recognizing", version=2, attempt_count=0
    )

    # Mismatch attempt
    failed_mismatch = await mark_failed_with_fence(
        str(event_id), expected_version=99, error="Test error"
    )
    assert failed_mismatch is False

    row_unmodified = await conn.fetchrow(
        "SELECT processing_state, version FROM accounting.accounting_event WHERE id = $1",
        event_id,
    )
    assert row_unmodified["processing_state"] == "recognizing"
    assert row_unmodified["version"] == 2

    # Matching attempt
    failed_match = await mark_failed_with_fence(
        str(event_id), expected_version=2, error="Legitimate worker failure"
    )
    assert failed_match is True

    row_failed = await conn.fetchrow(
        "SELECT processing_state, version, attempt_count, last_error FROM accounting.accounting_event WHERE id = $1",
        event_id,
    )
    assert row_failed["processing_state"] == "failed"
    assert row_failed["version"] == 3
    assert row_failed["attempt_count"] == 1
    assert row_failed["last_error"] == "Legitimate worker failure"


# -----------------------------------------------------------------------------
# TC-CLM-16: End-to-End Job Scheduler Batch Dispatching
# -----------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_job_scheduler_dispatch_end_to_end(conn, test_batch):
    batch_id = test_batch["batch_id"]
    company_id = test_batch["company_id"]

    # 1. Test poll_recognition
    e1 = await _insert_test_event(conn, company_id, batch_id, state="new")
    rec_events = await job_scheduler.poll_recognition(limit=10)
    assert len(rec_events) >= 1

    e1_row = await conn.fetchrow(
        "SELECT processing_state FROM accounting.accounting_event WHERE id = $1",
        e1,
    )
    assert e1_row["processing_state"] == "ready_for_decision"

    # 2. Test poll_decision
    dec_events = await job_scheduler.poll_decision(limit=10)
    assert len(dec_events) >= 1

    e1_done = await conn.fetchrow(
        "SELECT processing_state, decision_state FROM accounting.accounting_event WHERE id = $1",
        e1,
    )
    assert e1_done["processing_state"] == "done"

    # 3. Test poll_retry
    e2 = await _insert_test_event(
        conn,
        company_id,
        batch_id,
        state="failed",
        version=2,
        attempt_count=0,
        next_retry_at=datetime.now(timezone.utc) - timedelta(days=1),
    )
    retry_events = await job_scheduler.poll_retry(limit=10)
    assert len(retry_events) >= 1

    e2_row = await conn.fetchrow(
        "SELECT processing_state, decision_state FROM accounting.accounting_event WHERE id = $1",
        e2,
    )
    assert e2_row["processing_state"] == "new"

    # 4. Test poll_stale_leases
    e3 = await _insert_test_event(
        conn, company_id, batch_id, state="recognizing", version=2, updated_at_offset_sec=-310
    )
    stale_events = await job_scheduler.poll_stale_leases(lease_timeout_sec=300, limit=10)
    assert len(stale_events) >= 1

    e3_row = await conn.fetchrow(
        "SELECT processing_state FROM accounting.accounting_event WHERE id = $1",
        e3,
    )
    assert e3_row["processing_state"] == "failed"
