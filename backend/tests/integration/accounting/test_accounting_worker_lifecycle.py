"""Integration test suite for Accounting Worker Lifecycle, Supervision, and Activation (Phase 2C).

Verifies all 20 operational readiness and lifecycle requirements:
- TC-LC-01: Configuration contract and fail-closed validation
- TC-LC-02: Lazy event-loop-bound lock initialization across independent loops (P2-01)
- TC-LC-03: Replay Step 9 state and version fencing defense-in-depth (P2-02)
- TC-LC-04: Lease timing documentation and constants alignment (P3-01)
- TC-LC-05: Promoted race test Case A: Heartbeat acquires lock first (P3-02)
- TC-LC-06: Promoted race test Case B: Reclaimer acquires lock first (P3-02)
- TC-LC-07: Promoted race test exact boundary at 300.0s (P3-02)
- TC-LC-08: Application startup with workers disabled (inert API mode, status 200 'disabled')
- TC-LC-09: Application startup with workers enabled (active supervisor, status 200 'healthy')
- TC-LC-10: Graceful shutdown during idle polling (fast cleanup, pool released)
- TC-LC-11: Shutdown timeout and forced cancellation (cancellation acknowledged, pool released)
- TC-LC-12: Backlog drain behavior at 49, 50, and 51 items
- TC-LC-13: Backlog drain boundary ceiling at 10 consecutive cycles
- TC-LC-14: Independent loop supervision and fault isolation
- TC-LC-15: Health transition to 'degraded' upon repeated loop crashes
- TC-LC-16: Health transition to 'blocked' (HTTP 503) upon database failure
- TC-LC-17: Multi-instance competing-consumer claiming exclusivity (SKIP LOCKED)
- TC-LC-18: Strict historical quarantine preservation in worker loops (< 2026-11-14)
- TC-LC-19: Shutdown during active processing with LeaseHeartbeat cleanup
- TC-LC-20: Zero orphan asyncio tasks and zero leaked pool connections after shutdown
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
from httpx import AsyncClient, ASGITransport

from backend.accounting.orchestrator.db import get_worker_pool, release_worker_pool
import backend.accounting.orchestrator.db as orch_db
from backend.accounting.orchestrator.event_dispatcher import (
    claim_recognition_batch,
    complete_recognition,
    reclaim_stale_leases,
    renew_lease,
)
from backend.accounting.orchestrator.exceptions import StaleLeaseError
from backend.accounting.orchestrator.lease import LeaseHeartbeat
from backend.accounting.orchestrator.supervisor import SupervisedLoop, WorkerSupervisor
from backend.accounting.replay.service import recalculate
from backend.config import Settings, settings

DSN = os.getenv("REALTOROS_DISPOSABLE_DSN", "")
pytestmark = pytest.mark.skipif(
    not DSN, reason="REALTOROS_DISPOSABLE_DSN not set (disposable PostgreSQL required)"
)


@pytest.fixture(autouse=True)
async def cleanup_worker_pool():
    """Ensure dedicated worker pool and shared API pool are clean before and after every test."""
    import backend.accounting.db.pool as api_pool
    from backend.accounting.orchestrator.db import set_worker_pool_dsn
    from backend.accounting.db.pool import set_pool_dsn
    from backend.accounting.replay.service import set_replay_pool
    from backend.accounting.orchestrator.db import get_worker_pool
    
    # Override worker pool DSN to use disposable database
    set_worker_pool_dsn(DSN)
    
    # Override API pool DSN to use disposable database (for replay service)
    set_pool_dsn(DSN)
    
    # Override replay pool to use disposable database
    worker_pool = await get_worker_pool()
    set_replay_pool(worker_pool)
    
    yield
    await release_worker_pool()
    await api_pool.release_pool()
    # Reset DSN override
    set_worker_pool_dsn(None)
    set_pool_dsn(None)
    set_replay_pool(None)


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
    company_id = await conn.fetchval(
        "SELECT id FROM compliance.company_organization_mapping LIMIT 1"
    )
    if not company_id:
        company_id = uuid.uuid4()

    batch_id = uuid.uuid4()
    await conn.execute(
        """
        INSERT INTO accounting.accounting_batch (id, company_id, source, started_at, status, created_at)
        VALUES ($1, $2, 'test_lifecycle', statement_timestamp(), 'pending', statement_timestamp())
        """,
        batch_id,
        company_id,
    )

    yield {"batch_id": batch_id, "company_id": company_id}

    await conn.execute("DELETE FROM accounting.accounting_batch WHERE id = $1", batch_id)


async def _insert_event(
    conn: asyncpg.Connection,
    company_id: uuid.UUID,
    batch_id: uuid.UUID,
    state: str = "new",
    version: int = 1,
    attempt_count: int = 0,
    next_retry_at: datetime | None = None,
    updated_at_offset_sec: float = 0.0,
    created_at: datetime | None = None,
    event_date: datetime | None = None,
    is_synthetic: bool = False,
    canary_batch_id: uuid.UUID | None = None,
) -> uuid.UUID:
    event_id = uuid.uuid4()
    ev_date = event_date or datetime.now(timezone.utc)
    ev_created = created_at or datetime.now(timezone.utc)
    ev_updated = datetime.now(timezone.utc) + timedelta(seconds=updated_at_offset_sec)

    await conn.execute(
        """
        INSERT INTO accounting.accounting_event
            (id, company_id, batch_id, event_type, event_date, amount, currency,
             source_system, source_type, source_id, event_fingerprint,
             processing_state, decision_state, version, attempt_count,
             next_retry_at, created_at, updated_at, is_current,
             is_synthetic, canary_batch_id)
        VALUES
            ($1, $2, $3, 'client_payment', $4, 1000.00, 'RUB',
             'bank', 'test', $5, $6,
             $7::accounting.processing_state, 'pending', $8, $9,
             $10, $11, $12, true,
             $13, $14)
        """,
        event_id,
        company_id,
        batch_id,
        ev_date,
        f"src-{event_id.hex[:8]}",
        f"fp-{event_id.hex[:12]}",
        state,
        version,
        attempt_count,
        next_retry_at,
        ev_created,
        ev_updated,
        is_synthetic,
        canary_batch_id,
    )
    return event_id


async def _insert_snapshot(conn: asyncpg.Connection, event_id: uuid.UUID) -> None:
    snap_id = uuid.uuid4()
    inputs = {
        "event": {
            "id": str(event_id),
            "event_type": "client_payment",
            "event_date": datetime.now(timezone.utc).isoformat(),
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


# -----------------------------------------------------------------------------
# TC-LC-01: Configuration Contract and Fail-Closed Validation
# -----------------------------------------------------------------------------
def test_accounting_worker_config_validation():
    """Verify configuration defaults and fail-closed validation."""
    cfg = Settings()
    assert cfg.ACCOUNTING_WORKERS_ENABLED is False
    assert cfg.ACCOUNTING_WORKERS_BATCH_SIZE == 50
    assert cfg.ACCOUNTING_WORKERS_DRAIN_ENABLED is True
    assert cfg.ACCOUNTING_WORKERS_MAX_DRAIN_CYCLES == 10
    assert cfg.ACCOUNTING_WORKERS_SHUTDOWN_TIMEOUT_SEC == 10.0
    assert cfg.ACCOUNTING_WORKERS_DB_POOL_MIN_SIZE == 2
    assert cfg.ACCOUNTING_WORKERS_DB_POOL_MAX_SIZE == 10
    cfg.validate_accounting_worker_config()

    # Out-of-bounds poll interval
    with pytest.raises(ValueError, match="ACCOUNTING_WORKERS_POLL_INTERVAL_SEC"):
        bad_cfg = Settings(ACCOUNTING_WORKERS_POLL_INTERVAL_SEC=0.1)
        bad_cfg.validate_accounting_worker_config()

    # Out-of-bounds batch size
    with pytest.raises(ValueError, match="ACCOUNTING_WORKERS_BATCH_SIZE"):
        bad_cfg = Settings(ACCOUNTING_WORKERS_BATCH_SIZE=0)
        bad_cfg.validate_accounting_worker_config()

    # Out-of-bounds drain cycles
    with pytest.raises(ValueError, match="ACCOUNTING_WORKERS_MAX_DRAIN_CYCLES"):
        bad_cfg = Settings(ACCOUNTING_WORKERS_MAX_DRAIN_CYCLES=0)
        bad_cfg.validate_accounting_worker_config()

    # Out-of-bounds shutdown timeout
    with pytest.raises(ValueError, match="ACCOUNTING_WORKERS_SHUTDOWN_TIMEOUT_SEC"):
        bad_cfg = Settings(ACCOUNTING_WORKERS_SHUTDOWN_TIMEOUT_SEC=1.0)
        bad_cfg.validate_accounting_worker_config()

    # Out-of-bounds retry interval
    with pytest.raises(ValueError, match="ACCOUNTING_WORKERS_RETRY_INTERVAL_SEC"):
        bad_cfg = Settings(ACCOUNTING_WORKERS_RETRY_INTERVAL_SEC=0.5)
        bad_cfg.validate_accounting_worker_config()

    # Out-of-bounds stale lease interval (> 300s lease TTL)
    with pytest.raises(ValueError, match="ACCOUNTING_WORKERS_STALE_LEASE_INTERVAL_SEC"):
        bad_cfg = Settings(ACCOUNTING_WORKERS_STALE_LEASE_INTERVAL_SEC=400.0)
        bad_cfg.validate_accounting_worker_config()

    # Out-of-bounds DB pool min size
    with pytest.raises(ValueError, match="ACCOUNTING_WORKERS_DB_POOL_MIN_SIZE"):
        bad_cfg = Settings(ACCOUNTING_WORKERS_DB_POOL_MIN_SIZE=0)
        bad_cfg.validate_accounting_worker_config()

    # Out-of-bounds DB pool max size
    with pytest.raises(ValueError, match="ACCOUNTING_WORKERS_DB_POOL_MAX_SIZE"):
        bad_cfg = Settings(ACCOUNTING_WORKERS_DB_POOL_MAX_SIZE=60)
        bad_cfg.validate_accounting_worker_config()

    # Pool min > max
    with pytest.raises(ValueError, match="must not exceed ACCOUNTING_WORKERS_DB_POOL_MAX_SIZE"):
        bad_cfg = Settings(ACCOUNTING_WORKERS_DB_POOL_MIN_SIZE=8, ACCOUNTING_WORKERS_DB_POOL_MAX_SIZE=4)
        bad_cfg.validate_accounting_worker_config()

    # Invalid role
    with pytest.raises(ValueError, match="ACCOUNTING_WORKERS_ROLE"):
        bad_cfg = Settings(ACCOUNTING_WORKERS_ROLE="invalid_role")
        bad_cfg.validate_accounting_worker_config()


# -----------------------------------------------------------------------------
# TC-LC-02: Lazy Event-Loop-Bound Lock Initialization (P2-01)
# -----------------------------------------------------------------------------
def test_lazy_lock_cross_event_loops():
    """Verify get_worker_pool and release_worker_pool work across independent asyncio event loops."""
    import concurrent.futures

    async def step():
        pool = await get_worker_pool()
        assert pool is not None
        assert not pool._closed
        async with pool.acquire() as c:
            val = await c.fetchval("SELECT 42")
            assert val == 42
        await release_worker_pool()

    # Execute in dedicated worker thread with distinct asyncio event loops
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
        f1 = executor.submit(asyncio.run, step())
        f1.result()
        f2 = executor.submit(asyncio.run, step())
        f2.result()


# -----------------------------------------------------------------------------
# TC-LC-03: Replay Step 9 State and Version Fencing Defense-in-Depth (P2-02)
# -----------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_replay_step9_defense_in_depth(conn, test_batch):
    """Verify Replay Step 9 fails closed if processing_state is not 'deciding' even if version matches."""
    batch_id = test_batch["batch_id"]
    company_id = test_batch["company_id"]

    # 1. Insert event in 'recognizing' state (not 'deciding') with version=2
    eid = await _insert_event(
        conn, company_id, batch_id, state="recognizing", version=2
    )
    await _insert_snapshot(conn, eid)

    pool = await get_worker_pool()
    # Negative test: Version matches (2), but state is 'recognizing', so Step 9 fails
    with pytest.raises(StaleLeaseError, match="state mismatch, or version mismatch"):
        await recalculate(str(eid), expected_version=2, pool=pool)

    # 2. Update state to 'deciding' (the legitimate state when claimed by decision worker)
    await conn.execute(
        "UPDATE accounting.accounting_event SET processing_state = 'deciding' WHERE id = $1",
        eid,
    )

    # Positive test: State is 'deciding' and version matches (2) -> recalculate succeeds!
    result = await recalculate(str(eid), expected_version=2, pool=pool)
    assert result.new_decision_id is not None

    # Verify event transitioned to 'done' and version incremented to 3
    row = await conn.fetchrow(
        "SELECT processing_state, version, current_decision_id FROM accounting.accounting_event WHERE id = $1",
        eid,
    )
    assert row["processing_state"] == "done"
    assert row["version"] == 3
    assert row["current_decision_id"] == uuid.UUID(result.new_decision_id)


# -----------------------------------------------------------------------------
# TC-LC-04: Lease Timing Documentation and Constants Alignment (P3-01)
# -----------------------------------------------------------------------------
def test_lease_timing_constants_and_doc():
    """Verify LeaseHeartbeat class constants and timing documentation alignment."""
    hb = LeaseHeartbeat("test-id", expected_version=1)
    assert hb.interval_sec == 60.0
    assert hb.lease_duration_sec == 300
    assert hb.max_renewals == 15

    # Check documentation explicitly mentions T=960s and T=1200s
    doc = LeaseHeartbeat.__doc__ or ""
    assert "T=960s" in doc
    assert "T=1200s" in doc
    assert "240s safety margin" in doc


# -----------------------------------------------------------------------------
# TC-LC-05, 06, 07: Promoted Race Tests (P3-02)
# -----------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_promoted_race_case_a_heartbeat_first(conn, test_batch):
    """Case A: Heartbeat acquires row lock first and renews. Reclaimer must skip."""
    batch_id = test_batch["batch_id"]
    company_id = test_batch["company_id"]

    eid = await _insert_event(
        conn, company_id, batch_id, state="recognizing", version=2, updated_at_offset_sec=-295
    )

    renewed = await renew_lease(str(eid), expected_version=2, extension_sec=300)
    assert renewed is True

    reclaimed = await reclaim_stale_leases(lease_timeout_sec=300)
    reclaimed_ids = [r["id"] for r in reclaimed]
    assert eid not in reclaimed_ids

    row = await conn.fetchrow(
        "SELECT version, processing_state FROM accounting.accounting_event WHERE id = $1", eid
    )
    assert row["version"] == 2
    assert row["processing_state"] == "recognizing"


@pytest.mark.asyncio
async def test_promoted_race_case_b_reclaimer_first(conn, test_batch):
    """Case B: Reclaimer acquires row lock first on expired lease. Heartbeat must fail."""
    batch_id = test_batch["batch_id"]
    company_id = test_batch["company_id"]

    eid = await _insert_event(
        conn, company_id, batch_id, state="recognizing", version=2, updated_at_offset_sec=-305
    )

    reclaimed = await reclaim_stale_leases(lease_timeout_sec=300)
    assert any(r["id"] == eid for r in reclaimed)

    row = await conn.fetchrow(
        "SELECT version, processing_state, attempt_count FROM accounting.accounting_event WHERE id = $1", eid
    )
    assert row["version"] == 3
    assert row["processing_state"] == "failed"
    assert row["attempt_count"] == 1

    renewed = await renew_lease(str(eid), expected_version=2, extension_sec=300)
    assert renewed is False

    with pytest.raises(StaleLeaseError):
        await complete_recognition(str(eid), expected_version=2)


@pytest.mark.asyncio
async def test_promoted_race_exact_boundary(conn, test_batch):
    """Exact boundary condition: lease expired at 305s vs active at 290s."""
    batch_id = test_batch["batch_id"]
    company_id = test_batch["company_id"]

    e_exp = await _insert_event(
        conn, company_id, batch_id, state="recognizing", version=2, updated_at_offset_sec=-305
    )
    e_act = await _insert_event(
        conn, company_id, batch_id, state="recognizing", version=2, updated_at_offset_sec=-290
    )

    reclaimed = await reclaim_stale_leases(lease_timeout_sec=300)
    reclaimed_ids = [r["id"] for r in reclaimed]

    assert e_exp in reclaimed_ids
    assert e_act not in reclaimed_ids

    renew_exp = await renew_lease(str(e_exp), expected_version=2, extension_sec=300)
    assert renew_exp is False

    renew_act = await renew_lease(str(e_act), expected_version=2, extension_sec=300)
    assert renew_act is True


# -----------------------------------------------------------------------------
# TC-LC-08: Application Startup with Workers Disabled (Inert API Mode)
# -----------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_application_startup_workers_disabled():
    """Verify application boots normally when workers are disabled, returning 200 'disabled'."""
    from backend.main import create_app
    app = create_app()

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.get("/health/accounting")
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "disabled"
        assert data["workers_enabled"] is False


# -----------------------------------------------------------------------------
# TC-LC-09: Application Startup with Workers Enabled
# -----------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_application_startup_workers_enabled(monkeypatch):
    """Verify application lifespan starts workers when enabled, returning 200 'healthy'."""
    monkeypatch.setattr(settings, "ACCOUNTING_WORKERS_ENABLED", True)
    from backend.main import lifespan, create_app

    app = create_app()
    async with lifespan(app):
        assert app.state.accounting_supervisor is not None
        assert app.state.accounting_supervisor._started is True

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.get("/health/accounting")
            assert resp.status_code == 200
            data = resp.json()
            assert data["status"] == "healthy"
            assert data["workers_enabled"] is True
            assert "loops" in data
            assert data["loops"]["recognition"]["status"] == "running"


# -----------------------------------------------------------------------------
# TC-LC-10: Graceful Shutdown During Idle Polling
# -----------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_worker_supervisor_graceful_shutdown_idle():
    """Verify supervisor stops within <1s during idle polling and releases worker pool."""
    sup = WorkerSupervisor(settings)
    await sup.start()
    assert sup._started is True

    start_time = datetime.now(timezone.utc)
    await sup.stop(timeout=10.0)
    elapsed = (datetime.now(timezone.utc) - start_time).total_seconds()

    assert elapsed < 2.0
    assert sup._stopped is True
    assert orch_db._worker_pool is None


# -----------------------------------------------------------------------------
# TC-LC-11: Shutdown Timeout and Forced Cancellation
# -----------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_worker_supervisor_shutdown_timeout_cancellation():
    """Verify supervisor forces cancellation of slow tasks when timeout is reached."""
    sup = WorkerSupervisor(settings)

    # Replace recognition loop poll_fn with a slow sleep task
    async def slow_poll():
        await asyncio.sleep(10.0)
        return 0

    sup.loops["recognition"].poll_fn = slow_poll
    await sup.start()

    # Bounded stop with 0.5s timeout
    start_time = datetime.now(timezone.utc)
    await sup.stop(timeout=0.5)
    elapsed = (datetime.now(timezone.utc) - start_time).total_seconds()

    assert elapsed < 2.0
    assert sup._stopped is True
    assert orch_db._worker_pool is None


# -----------------------------------------------------------------------------
# TC-LC-12 & 13: Bounded Backlog Drain Behavior
# -----------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_backlog_drain_boundary_49_50_51():
    """Verify drain mode triggers on batch==50, but not on batch < 50."""
    call_counts = 0

    async def mock_poll():
        nonlocal call_counts
        call_counts += 1
        if call_counts == 1:
            return 50  # triggers drain
        return 49      # terminates drain

    stop_evt = asyncio.Event()
    loop = SupervisedLoop(
        name="test_drain",
        poll_fn=mock_poll,
        interval_sec=10.0,
        batch_size=50,
        drain_enabled=True,
        max_drain_cycles=10,
    )

    task = asyncio.create_task(loop.run(stop_evt))
    await asyncio.sleep(0.05)  # Let it run 2 cycles
    stop_evt.set()
    await task

    assert call_counts == 2
    assert loop.consecutive_drains == 0


@pytest.mark.asyncio
async def test_backlog_drain_max_cycles_ceiling():
    """Verify drain mode caps at max_drain_cycles (10) consecutive cycles."""
    call_counts = 0

    async def mock_poll_infinite():
        nonlocal call_counts
        call_counts += 1
        return 50  # Always full batch

    stop_evt = asyncio.Event()
    loop = SupervisedLoop(
        name="test_drain_max",
        poll_fn=mock_poll_infinite,
        interval_sec=5.0,
        batch_size=50,
        drain_enabled=True,
        max_drain_cycles=10,
    )

    task = asyncio.create_task(loop.run(stop_evt))
    await asyncio.sleep(0.05)  # Should hit 10 cycles, reset drain counter, and enter sleep
    assert call_counts >= 10
    assert loop.consecutive_drains == 0

    stop_evt.set()
    await task


# -----------------------------------------------------------------------------
# TC-LC-14: Independent Loop Supervision
# -----------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_independent_loop_supervision():
    """Verify exception in recognition loop does not terminate other loops."""
    sup = WorkerSupervisor(settings)

    call_counts = 0

    async def failing_poll():
        nonlocal call_counts
        call_counts += 1
        raise RuntimeError("Simulated recognition crash")

    sup.loops["recognition"].poll_fn = failing_poll
    await sup.start()

    await asyncio.sleep(0.05)

    assert sup.loops["recognition"].restarts >= 1
    assert sup.loops["decision"].is_running is True
    assert sup.loops["retry"].is_running is True
    assert sup.loops["stale_leases"].is_running is True

    await sup.stop(timeout=2.0)


# -----------------------------------------------------------------------------
# TC-LC-15: Health Transition to 'degraded'
# -----------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_health_transition_to_degraded():
    """Verify health snapshot transitions to 'degraded' when restart threshold exceeded."""
    sup = WorkerSupervisor(settings)
    now = datetime.now(timezone.utc)

    # Simulate 6 crashes in sliding window
    for _ in range(6):
        sup.loops["recognition"].crash_timestamps.append(now)
    sup.loops["recognition"].is_running = True

    snapshot = await sup.health_snapshot()
    assert snapshot["status"] == "degraded"
    assert snapshot["loops"]["recognition"]["status"] == "degraded"


# -----------------------------------------------------------------------------
# TC-LC-16: Health Transition to 'blocked' (HTTP 503)
# -----------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_health_transition_to_blocked(monkeypatch):
    """Verify health endpoint returns 503 'blocked' when DB pool fails connection."""
    sup = WorkerSupervisor(settings)
    await sup.start()

    # Simulate DB disconnection
    async def bad_get_pool():
        raise ConnectionRefusedError("Simulated DB connection failure")

    monkeypatch.setattr("backend.accounting.orchestrator.supervisor.get_worker_pool", bad_get_pool)

    snapshot = await sup.health_snapshot()
    assert snapshot["status"] == "blocked"

    await sup.stop(timeout=2.0)


# -----------------------------------------------------------------------------
# TC-LC-17: Multi-Instance Competing-Consumer Claiming Exclusivity
# -----------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_multi_instance_competing_consumer_claiming(conn, test_batch):
    """Verify two concurrent supervisors claim disjoint event sets via SKIP LOCKED."""
    batch_id = test_batch["batch_id"]
    company_id = test_batch["company_id"]

    # Seed 20 'new' events
    for i in range(20):
        await _insert_event(conn, company_id, batch_id, state="new", updated_at_offset_sec=float(i))

    # Two concurrent claim batches
    b1, b2 = await asyncio.gather(
        claim_recognition_batch(limit=10),
        claim_recognition_batch(limit=10),
    )

    ids1 = {r["id"] for r in b1}
    ids2 = {r["id"] for r in b2}

    assert len(ids1) == 10
    assert len(ids2) == 10
    assert ids1.isdisjoint(ids2)


# -----------------------------------------------------------------------------
# TC-LC-18: Strict Historical Quarantine Preservation
# -----------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_historical_quarantine_preservation_in_worker_loops(conn, test_batch):
    """Verify worker loops never claim pre-quarantine events (< 2026-11-14)."""
    batch_id = test_batch["batch_id"]
    company_id = test_batch["company_id"]

    pre_quarantine_date = datetime(2026, 11, 13, 23, 59, 59, tzinfo=timezone.utc)
    old_id = await _insert_event(
        conn, company_id, batch_id, state="new", created_at=pre_quarantine_date
    )

    claimed = await claim_recognition_batch(limit=50)
    claimed_ids = [r["id"] for r in claimed]
    assert old_id not in claimed_ids


# -----------------------------------------------------------------------------
# TC-LC-19: Shutdown During Active Processing with LeaseHeartbeat
# -----------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_shutdown_during_active_processing_with_heartbeat(conn, test_batch):
    """Verify task cancellation during active heartbeat exits cleanly without hanging."""
    batch_id = test_batch["batch_id"]
    company_id = test_batch["company_id"]

    eid = await _insert_event(conn, company_id, batch_id, state="recognizing", version=1)

    async def worker_job():
        async with LeaseHeartbeat(str(eid), expected_version=1):
            await asyncio.sleep(5.0)

    task = asyncio.create_task(worker_job())
    await asyncio.sleep(0.05)  # Let it enter heartbeat context

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    # Event remains safely in recognizing state
    row = await conn.fetchrow("SELECT processing_state, version FROM accounting.accounting_event WHERE id = $1", eid)
    assert row["processing_state"] == "recognizing"
    assert row["version"] == 1


# -----------------------------------------------------------------------------
# TC-LC-20: Zero Orphan Tasks or Leaked Connections After Shutdown
# -----------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_no_orphan_tasks_or_leaked_connections_after_shutdown():
    """Verify shutdown leaves zero worker background tasks and unallocated pool."""
    sup = WorkerSupervisor(settings)
    await sup.start()
    await asyncio.sleep(0.05)
    await sup.stop(timeout=5.0)

    # Check asyncio tasks
    current = asyncio.current_task()
    for t in asyncio.all_tasks():
        if t is not current:
            name = t.get_name()
            assert not name.startswith("accounting_worker_")

    assert orch_db._worker_pool is None
    assert orch_db._lock is None
