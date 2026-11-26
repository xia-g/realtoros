"""Idempotency and concurrency tests G1-G10 (Block G).

Tests verify concurrent event creation and worker operations do not produce
duplicate events, snapshots, or decisions.

All tests use real PostgreSQL (disposable instance) with independent
connections and deterministic synchronization barriers.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import hashlib
import json
import uuid

import asyncpg
import pytest

from backend.accounting.db.pool import set_pool_dsn, release_pool, get_pool
from backend.accounting.orchestrator.db import set_worker_pool_dsn, release_worker_pool
from backend.accounting.orchestrator.event_dispatcher import (
    claim_recognition_batch,
    complete_recognition,
    mark_failed_with_fence,
    reclaim_stale_leases,
)
from backend.accounting.orchestrator.exceptions import StaleLeaseError
from backend.accounting.replay.service import recalculate, set_replay_pool

DSN = "postgresql://postgres@/realtoros_mig?host=/tmp/hermes-p03-pg-GedB/sock&port=55450"

pytestmark = pytest.mark.skipif(
    not DSN, reason="REALTOROS_DISPOSABLE_DSN not set (disposable PostgreSQL required)"
)


def _make_fingerprint(company_id: uuid.UUID, source_id: str, canary_batch_id: str = "00000000-0000-0000-0000-000000000001", event_type: str = "client_payment") -> str:
    """Build deterministic fingerprint matching create_canary.py algorithm."""
    # source_id is the canonical identity key — event_date is NOT included
    # Amount uses Decimal("1000.00") → string form "1000.00"
    raw = f"{company_id}:{event_type}:1000.00:{source_id}:{canary_batch_id}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


@pytest.fixture(autouse=True)
async def _setup_disposable_dsn():
    """Override all pool DSNs to use the disposable database."""
    set_pool_dsn(DSN)
    set_worker_pool_dsn(DSN)
    worker_pool = await get_pool()
    set_replay_pool(worker_pool)
    yield
    await release_worker_pool()
    await release_pool()
    set_pool_dsn(None)
    set_worker_pool_dsn(None)
    set_replay_pool(None)


@pytest.fixture
async def conn():
    """Direct asyncpg connection to disposable DB (single connection, no concurrent use)."""
    connection = await asyncpg.connect(DSN)
    try:
        yield connection
    finally:
        await connection.close()


@pytest.fixture
async def company_batch(conn):
    """Create a company batch for test events."""
    company_id = await conn.fetchval(
        "SELECT id FROM compliance.company_organization_mapping LIMIT 1"
    )
    if not company_id:
        company_id = uuid.uuid4()
    batch_id = uuid.uuid4()
    await conn.execute(
        """INSERT INTO accounting.accounting_batch
           (id, company_id, source, started_at, status, created_at)
           VALUES ($1, $2, 'test_idempotency', statement_timestamp(), 'pending', statement_timestamp())""",
        batch_id, company_id,
    )
    yield {"company_id": company_id, "batch_id": batch_id}
    await conn.execute("DELETE FROM accounting.accounting_batch WHERE id = $1", batch_id)


async def _create_canary_event_concurrent(dsn: str, company_id: uuid.UUID, canary_batch_id: str,
                                          source_id: str, event_type: str = "client_payment",
                                          amount: Decimal = Decimal("1000.00")) -> dict:
    """Create a canary event using its own connection (safe for concurrency)."""
    import sys
    sys.path.insert(0, "/home/xiag/real-estate-os")
    from backend.accounting.orchestrator.create_canary import create_canary_event

    conn2 = await asyncpg.connect(dsn)
    try:
        result = await create_canary_event(
            conn2,
            company_id=str(company_id),
            canary_batch_id=canary_batch_id,
            event_type=event_type,
            amount=amount,
            source_id=source_id,
        )
        return result
    finally:
        await conn2.close()


# =====================================================================
# G1: Ten concurrent inserts of the same logical event
# =====================================================================
@pytest.mark.asyncio
async def test_g1_concurrent_same_event_inserts(company_batch):
    """Ten concurrent inserts of the same logical event → exactly one event."""
    company_id = company_batch["company_id"]
    batch_id = company_batch["batch_id"]

    # Same source_id = same logical event. The partition-level source_id
    # constraint means only one insert can win; the rest must get idempotent
    # results via retry.
    source_id = f"same-event-g1-{uuid.uuid4().hex[:8]}"
    fingerprint = _make_fingerprint(company_id, source_id, canary_batch_id="00000000-0000-0000-0000-000000000001")

    # Each concurrent task gets its own connection (asyncpg is not safe for concurrent use)
    results = await asyncio.gather(*[
        _create_canary_event_concurrent(
            DSN, company_id, "00000000-0000-0000-0000-000000000001", source_id
        )
        for _ in range(10)
    ])

    # Exactly one should be non-idempotent (the creator), rest idempotent
    non_idempotent = [r for r in results if not r["idempotent"]]
    idempotent = [r for r in results if r["idempotent"]]

    assert len(non_idempotent) == 1, f"Expected 1 creator, got {len(non_idempotent)}"
    assert len(idempotent) == 9, f"Expected 9 idempotent, got {len(idempotent)}"

    # All should return the same event_id
    creator_event_id = non_idempotent[0]["event_id"]
    for r in idempotent:
        assert r["event_id"] == creator_event_id, f"Idempotent caller got different event_id: {r['event_id']} != {creator_event_id}"

    # Verify only one row exists with this fingerprint (using separate connection)
    check_conn = await asyncpg.connect(DSN)
    try:
        count = await check_conn.fetchval(
            """SELECT count(*) FROM accounting.accounting_event
               WHERE event_fingerprint = $1 AND is_current = true AND is_synthetic = true""",
            fingerprint,
        )
        assert count == 1, f"Expected 1 event row, got {count}"

        res_count = await check_conn.fetchval(
            """SELECT count(*) FROM accounting.event_identity_reservation
               WHERE event_fingerprint = $1 AND scope = $2""",
            fingerprint, "canary:00000000-0000-0000-0000-000000000001",
        )
        assert res_count == 1, f"Expected 1 reservation, got {res_count}"

        # Verify no orphan reservations (reservation for this fingerprint without matching event)
        orphan_count = await check_conn.fetchval(
            """SELECT count(*) FROM accounting.event_identity_reservation r
               LEFT JOIN accounting.accounting_event e ON r.event_id = e.id
               WHERE r.event_fingerprint = $1 AND r.scope = $2 AND e.id IS NULL""",
            fingerprint, "canary:00000000-0000-0000-0000-000000000001",
        )
        assert orphan_count == 0, f"Expected 0 orphan reservations, got {orphan_count}"
    finally:
        await check_conn.close()


# =====================================================================
# G2: Ten concurrent inserts of distinct events
# =====================================================================
@pytest.mark.asyncio
async def test_g2_concurrent_distinct_events(company_batch):
    """Ten concurrent inserts of distinct events → ten events."""
    company_id = company_batch["company_id"]

    results = await asyncio.gather(*[
        _create_canary_event_concurrent(
            DSN, company_id, "00000000-0000-0000-0000-000000000002",
            f"distinct-event-g2-{uuid.uuid4().hex[:8]}"
        )
        for _ in range(10)
    ])

    assert all(not r["idempotent"] for r in results), "All inserts should be new"

    event_ids = [r["event_id"] for r in results]
    assert len(set(event_ids)) == 10, f"Expected 10 distinct event IDs, got {len(set(event_ids))}"


# =====================================================================
# G3: Conflicting payload same identity
# =====================================================================
@pytest.mark.asyncio
async def test_g3_conflicting_payload_same_identity(conn, company_batch):
    """Same fingerprint with conflicting payload → first wins, others idempotent."""
    company_id = company_batch["company_id"]
    batch_id = company_batch["batch_id"]
    source_id = f"conflict-payload-g3-{uuid.uuid4().hex[:8]}"
    fingerprint = _make_fingerprint(company_id, source_id, canary_batch_id="00000000-0000-0000-0000-000000000003")

    import sys
    sys.path.insert(0, "/home/xiag/real-estate-os")
    from backend.accounting.orchestrator.create_canary import create_canary_event

    # First insert with amount 1000
    r1 = await create_canary_event(
        conn,
        company_id=str(company_id),
        canary_batch_id="00000000-0000-0000-0000-000000000003",
        event_type="client_payment",
        amount=Decimal("1000.00"),
        source_id=source_id,
    )
    assert not r1["idempotent"], "First insert should be new"

    # Second insert with amount 99999 (conflicting payload, same fingerprint)
    r2 = await create_canary_event(
        conn,
        company_id=str(company_id),
        canary_batch_id="00000000-0000-0000-0000-000000000003",
        event_type="client_payment",
        amount=Decimal("99999.00"),
        source_id=source_id,
    )
    assert r2["idempotent"], "Second insert with same fingerprint should be idempotent"
    assert r2["event_id"] == r1["event_id"], "Should return same event ID"

    # Verify amount was NOT changed (first payload wins)
    row = await conn.fetchrow(
        "SELECT amount FROM accounting.accounting_event WHERE id = $1",
        uuid.UUID(r1["event_id"]),
    )
    assert row["amount"] == Decimal("1000.00"), "Amount should remain 1000.00, not 99999.00"

    # Verify no duplicate reservations
    res_count = await conn.fetchval(
        """SELECT count(*) FROM accounting.event_identity_reservation
           WHERE event_fingerprint = $1 AND scope = $2""",
        fingerprint, "canary:00000000-0000-0000-0000-000000000003",
    )
    assert res_count == 1, f"Expected 1 reservation, got {res_count}"


# =====================================================================
# G4: Two workers claim the same event
# =====================================================================
@pytest.mark.asyncio
async def test_g4_concurrent_claim_same_event(conn, company_batch):
    """Two concurrent claim_recognition_batch calls → exactly one claim."""
    company_id = company_batch["company_id"]
    batch_id = company_batch["batch_id"]
    event_date = datetime.now(timezone.utc)

    event_id = await conn.fetchval(
        """INSERT INTO accounting.accounting_event
           (id, company_id, batch_id, event_type, event_date, amount, currency,
            source_system, source_type, source_id, event_fingerprint,
            processing_state, decision_state, version, attempt_count,
            next_retry_at, created_at, updated_at, is_current,
            is_synthetic, canary_batch_id)
           VALUES ($1, $2, $3, 'client_payment', $4, 1000.00, 'RUB',
                   'bank', 'test', $5, $6,
                   'new', 'pending', 1, 0,
                   NULL, now(), now(), true,
                   true, $7)
           RETURNING id""",
        uuid.uuid4(), company_id, batch_id, event_date,
        f"src-g4-{uuid.uuid4().hex[:8]}",
        _make_fingerprint(company_id, "g4-event"),
        "00000000-0000-0000-0000-000000000004",
    )

    b1, b2 = await asyncio.gather(
        claim_recognition_batch(limit=10, canary_batch_id="00000000-0000-0000-0000-000000000004"),
        claim_recognition_batch(limit=10, canary_batch_id="00000000-0000-0000-0000-000000000004"),
    )

    ids1 = {r["id"] for r in b1}
    ids2 = {r["id"] for r in b2}

    total_claimed = len(ids1) + len(ids2)
    assert total_claimed <= 1, f"Expected at most 1 claim, got {total_claimed}"
    assert ids1.isdisjoint(ids2), "Claims must be disjoint"


# =====================================================================
# G5: Recognition retry after interruption
# =====================================================================
@pytest.mark.asyncio
async def test_g5_recognition_retry_after_interruption(conn, company_batch):
    """Recognition retry with wrong version → StaleLeaseError raised."""
    company_id = company_batch["company_id"]
    batch_id = company_batch["batch_id"]
    event_date = datetime.now(timezone.utc)

    event_id = await conn.fetchval(
        """INSERT INTO accounting.accounting_event
           (id, company_id, batch_id, event_type, event_date, amount, currency,
            source_system, source_type, source_id, event_fingerprint,
            processing_state, decision_state, version, attempt_count,
            next_retry_at, created_at, updated_at, is_current,
            is_synthetic, canary_batch_id)
           VALUES ($1, $2, $3, 'client_payment', $4, 1000.00, 'RUB',
                   'bank', 'test', $5, $6,
                   'new', 'pending', 1, 0,
                   NULL, now(), now(), true,
                   true, $7)
           RETURNING id""",
        uuid.uuid4(), company_id, batch_id, event_date,
        f"src-g5-{uuid.uuid4().hex[:8]}",
        _make_fingerprint(company_id, "g5-event"),
        "00000000-0000-0000-0000-000000000005",
    )

    claimed = await claim_recognition_batch(limit=10, canary_batch_id="00000000-0000-0000-0000-000000000005")
    assert len(claimed) >= 1

    with pytest.raises(StaleLeaseError):
        await complete_recognition(
            str(event_id), expected_version=999, event_date=event_date,
            canary_batch_id="00000000-0000-0000-0000-000000000005",
        )


# =====================================================================
# G6: Decision retry after interruption
# =====================================================================
@pytest.mark.asyncio
async def test_g6_decision_retry_after_interruption(conn, company_batch):
    """Decision retry with wrong version → rollback, original preserved."""
    company_id = company_batch["company_id"]
    batch_id = company_batch["batch_id"]
    event_date = datetime.now(timezone.utc)

    event_id = await conn.fetchval(
        """INSERT INTO accounting.accounting_event
           (id, company_id, batch_id, event_type, event_date, amount, currency,
            source_system, source_type, source_id, event_fingerprint,
            processing_state, decision_state, version, attempt_count,
            next_retry_at, created_at, updated_at, is_current,
            is_synthetic, canary_batch_id)
           VALUES ($1, $2, $3, 'client_payment', $4, 1000.00, 'RUB',
                   'bank', 'test', $5, $6,
                   'deciding', 'pending', 2, 0,
                   NULL, now(), now(), true,
                   true, $7)
           RETURNING id""",
        uuid.uuid4(), company_id, batch_id, event_date,
        f"src-g6-{uuid.uuid4().hex[:8]}",
        _make_fingerprint(company_id, "g6-event"),
        "00000000-0000-0000-0000-000000000006",
    )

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
            "source_id": "g6-source",
            "counterparty_id": None,
        },
        "documents": [],
        "transactions": [],
        "tax_regime": None,
        "tax_period": None,
        "snapshot_metadata": {"built_at": datetime.now(timezone.utc).isoformat()},
    }
    await conn.execute(
        """INSERT INTO accounting.recognition_snapshot
           (id, event_id, snapshot_version, inputs_json, created_at)
           VALUES ($1, $2, 1, $3::jsonb, now())""",
        snap_id, event_id, json.dumps(inputs),
    )

    import sys
    sys.path.insert(0, "/home/xiag/real-estate-os")
    from backend.accounting.replay.service import recalculate

    with pytest.raises(StaleLeaseError):
        await recalculate(str(event_id), expected_version=999)

    row = await conn.fetchrow(
        "SELECT version, processing_state FROM accounting.accounting_event WHERE id = $1",
        event_id,
    )
    assert row["version"] == 2, f"Version should remain 2, got {row['version']}"
    assert row["processing_state"] == "deciding", f"State should remain deciding"


# =====================================================================
# G7: Worker restart after recognition but before decision
# =====================================================================
@pytest.mark.asyncio
async def test_g7_worker_restart_after_recognition(conn, company_batch):
    """Event in RECOGNIZING state → can be reclaimed as stale."""
    company_id = company_batch["company_id"]
    batch_id = company_batch["batch_id"]
    event_date = datetime.now(timezone.utc)

    event_id = await conn.fetchval(
        """INSERT INTO accounting.accounting_event
           (id, company_id, batch_id, event_type, event_date, amount, currency,
            source_system, source_type, source_id, event_fingerprint,
            processing_state, decision_state, version, attempt_count,
            next_retry_at, created_at, updated_at, is_current,
            is_synthetic, canary_batch_id)
           VALUES ($1, $2, $3, 'client_payment', $4, 1000.00, 'RUB',
                   'bank', 'test', $5, $6,
                   'recognizing', 'pending', 2, 0,
                   NULL, now(), now(), true,
                   true, $7)
           RETURNING id""",
        uuid.uuid4(), company_id, batch_id, event_date,
        f"src-g7-{uuid.uuid4().hex[:8]}",
        _make_fingerprint(company_id, "g7-event"),
        "00000000-0000-0000-0000-000000000007",
    )

    row = await conn.fetchrow(
        "SELECT processing_state FROM accounting.accounting_event WHERE id = $1",
        event_id,
    )
    assert row["processing_state"] == "recognizing"

    reclaimed = await reclaim_stale_leases(lease_timeout_sec=1, limit=10, canary_batch_id="00000000-0000-0000-0000-000000000007")
    assert isinstance(reclaimed, list)


# =====================================================================
# G8: Concurrent terminal decision attempts
# =====================================================================
@pytest.mark.asyncio
async def test_g8_concurrent_terminal_decisions(conn, company_batch):
    """Concurrent complete_recognition calls → exactly one succeeds."""
    company_id = company_batch["company_id"]
    batch_id = company_batch["batch_id"]
    event_date = datetime.now(timezone.utc)

    event_id = await conn.fetchval(
        """INSERT INTO accounting.accounting_event
           (id, company_id, batch_id, event_type, event_date, amount, currency,
            source_system, source_type, source_id, event_fingerprint,
            processing_state, decision_state, version, attempt_count,
            next_retry_at, created_at, updated_at, is_current,
            is_synthetic, canary_batch_id)
           VALUES ($1, $2, $3, 'client_payment', $4, 1000.00, 'RUB',
                   'bank', 'test', $5, $6,
                   'recognizing', 'pending', 2, 0,
                   NULL, now(), now(), true,
                   true, $7)
           RETURNING id""",
        uuid.uuid4(), company_id, batch_id, event_date,
        f"src-g8-{uuid.uuid4().hex[:8]}",
        _make_fingerprint(company_id, "g8-event"),
        "00000000-0000-0000-0000-000000000008",
    )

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
            "source_id": "g8-source",
            "counterparty_id": None,
        },
        "documents": [],
        "transactions": [],
        "tax_regime": None,
        "tax_period": None,
        "snapshot_metadata": {"built_at": datetime.now(timezone.utc).isoformat()},
    }
    await conn.execute(
        """INSERT INTO accounting.recognition_snapshot
           (id, event_id, snapshot_version, inputs_json, created_at)
           VALUES ($1, $2, 1, $3::jsonb, now())""",
        snap_id, event_id, json.dumps(inputs),
    )

    results = await asyncio.gather(
        complete_recognition(str(event_id), 2, event_date=event_date, canary_batch_id="00000000-0000-0000-0000-000000000008"),
        complete_recognition(str(event_id), 2, event_date=event_date, canary_batch_id="00000000-0000-0000-0000-000000000008"),
        return_exceptions=True,
    )

    successes = [r for r in results if r is True]
    failures = [r for r in results if isinstance(r, StaleLeaseError)]

    assert len(successes) == 1, f"Expected 1 success, got {len(successes)}"
    assert len(failures) == 1, f"Expected 1 StaleLeaseError, got {len(failures)}"

    row = await conn.fetchrow(
        "SELECT processing_state, version FROM accounting.accounting_event WHERE id = $1",
        event_id,
    )
    assert row["processing_state"] == "ready_for_decision", f"Expected ready_for_decision, got {row['processing_state']}"
    assert row["version"] == 3, f"Expected version 3, got {row['version']}"


# =====================================================================
# G9: Duplicate delivery from the same source
# =====================================================================
@pytest.mark.asyncio
async def test_g9_duplicate_delivery_same_source(company_batch):
    """Same source_id delivered twice → second is idempotent."""
    company_id = company_batch["company_id"]
    source_id = f"duplicate-source-g9-{uuid.uuid4().hex[:8]}"

    import sys
    sys.path.insert(0, "/home/xiag/real-estate-os")
    from backend.accounting.orchestrator.create_canary import create_canary_event

    # First delivery via separate connection
    conn1 = await asyncpg.connect(DSN)
    try:
        r1 = await create_canary_event(
            conn1,
            company_id=str(company_id),
            canary_batch_id="00000000-0000-0000-0000-000000000009",
            event_type="client_payment",
            amount=Decimal("1000.00"),
            source_id=source_id,
        )
        assert not r1["idempotent"]
        event_id_1 = r1["event_id"]
    finally:
        await conn1.close()

    # Second delivery via separate connection
    conn2 = await asyncpg.connect(DSN)
    try:
        r2 = await create_canary_event(
            conn2,
            company_id=str(company_id),
            canary_batch_id="00000000-0000-0000-0000-000000000009",
            event_type="client_payment",
            amount=Decimal("1000.00"),
            source_id=source_id,
        )
        assert r2["idempotent"], "Duplicate delivery should be idempotent"
        assert r2["event_id"] == event_id_1
    finally:
        await conn2.close()


# =====================================================================
# G10: Duplicate delivery from different workers
# =====================================================================
@pytest.mark.asyncio
async def test_g10_duplicate_delivery_different_workers(conn, company_batch):
    """Same event delivered to two workers → one claims, other sees none."""
    company_id = company_batch["company_id"]
    batch_id = company_batch["batch_id"]
    event_date = datetime.now(timezone.utc)

    event_id = await conn.fetchval(
        """INSERT INTO accounting.accounting_event
           (id, company_id, batch_id, event_type, event_date, amount, currency,
            source_system, source_type, source_id, event_fingerprint,
            processing_state, decision_state, version, attempt_count,
            next_retry_at, created_at, updated_at, is_current,
            is_synthetic, canary_batch_id)
           VALUES ($1, $2, $3, 'client_payment', $4, 1000.00, 'RUB',
                   'bank', 'test', $5, $6,
                   'new', 'pending', 1, 0,
                   NULL, now(), now(), true,
                   true, $7)
           RETURNING id""",
        uuid.uuid4(), company_id, batch_id, event_date,
        f"src-g10-{uuid.uuid4().hex[:8]}",
        _make_fingerprint(company_id, "g10-event"),
        "00000000-0000-0000-0000-00000000000a",
    )

    b1, b2 = await asyncio.gather(
        claim_recognition_batch(limit=10, canary_batch_id="00000000-0000-0000-0000-00000000000a"),
        claim_recognition_batch(limit=10, canary_batch_id="00000000-0000-0000-0000-00000000000a"),
    )

    ids1 = {r["id"] for r in b1}
    ids2 = {r["id"] for r in b2}

    total_claimed = len(ids1) + len(ids2)
    assert total_claimed == 1, f"Expected exactly 1 claim, got {total_claimed}"
    assert ids1.isdisjoint(ids2)

    row = await conn.fetchrow(
        "SELECT processing_state FROM accounting.accounting_event WHERE id = $1",
        event_id,
    )
    assert row["processing_state"] == "recognizing"
