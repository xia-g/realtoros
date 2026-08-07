"""B5 ND2 — delivery recovery tests: ``recover_expired`` (expired-claim CAS).

Runs on FILE-BACKED SQLite (aiosqlite + NullPool — same harness as
test_notification_delivery_claiming.py): every session gets a fresh
connection, so the per-row COMMIT in recovery is real and visible to other
sessions — exactly what the two-recoverer disjointness proof needs. SQLite
has no ``FOR UPDATE SKIP LOCKED`` (SQLAlchemy omits it); the per-row CAS in
``recover_claim`` is the portable protection, and the committed-state
assertions below prove the disjoint property that SKIP LOCKED guarantees
on PostgreSQL (documented deviation, as in S6 part 3).

NO provider is involved anywhere (provider adapter is ND3): recovery only
returns expired work to the queue (attempt+1 scheduled) or terminates it
(exhaustion) — it never runs a provider inline.

Coverage (ND2 checklist):
- expired claim recovered → stale attempt finalized RETRYABLE_FAILED (history,
  never re-claimable) + parent requeued (retryable_failed + next_attempt_at
  by the retry policy, attempt 1 → now+60s)
- two recovery workers never recover the same row (committed-state
  disjointness; exactly one attempt+1 row per request)
- a success ack that lands between the scan and the recover CAS WINS → skipped
- repeated recovery idempotent (no duplicate attempt rows / parent flips)
- recovery exhaustion (attempt == max) → PERMANENTLY_FAILED + parent terminal
- recovery disabled (flag OFF) → explicit empty result, nothing mutated
- rollback atomicity: a commit failure rolls back BOTH the attempt CAS and
  the parent requeue (no half-recovered row)
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import JSONB, UUID as PG_UUID
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.pool import NullPool

# ---------------------------------------------------------------------------
# SQLite dialect overrides (test harness only) — PG UUID → VARCHAR(36),
# PG JSONB → JSON (SQLite would otherwise fail to compile the column type).
# ---------------------------------------------------------------------------


@compiles(PG_UUID, "sqlite")
def _pg_uuid_sqlite(type_, compiler, **kw):  # noqa: ARG001
    return "VARCHAR(36)"


@compiles(JSONB, "sqlite")
def _jsonb_sqlite(type_, compiler, **kw):  # noqa: ARG001
    return "JSON"


from backend.database import Base  # noqa: E402
import backend.models  # noqa: E402,F401,F403 — register all models
from backend.models.notification import Notification  # noqa: E402
from backend.models.notification_delivery_attempt import (  # noqa: E402
    NotificationDeliveryAttempt,
)
from backend.infrastructure.automation.repositories.notification_delivery_repository import (  # noqa: E402
    SQLAlchemyNotificationDeliveryRepository,
)
from backend.services.automation.notification_delivery_service import (  # noqa: E402
    NotificationDeliveryFeatureFlags,
    NotificationDeliveryService,
)

DELIVERY_TABLES = [
    Notification.__table__,
    NotificationDeliveryAttempt.__table__,
]

ORG_A = uuid4()
USER = uuid4()

#: Sentinel for ``seed_notification(dedup_key=...)`` — default auto-generates
#: a dedup_key (provenanced row); explicit ``None`` → truly NULL provenance.
_AUTO_DEDUP = object()


def utc(iso: str) -> datetime:
    return datetime.fromisoformat(iso).astimezone(timezone.utc)


def ensure_utc(dt: datetime | None) -> datetime | None:
    """SQLite returns naive datetimes — normalize before comparisons."""
    if dt is None or dt.tzinfo is not None:
        return dt
    return dt.replace(tzinfo=timezone.utc)


NOW = utc("2026-08-07T12:00:00Z")


@pytest_asyncio.fixture
async def delivery_engine(tmp_path):
    eng = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path}/delivery_recovery.db", poolclass=NullPool
    )
    async with eng.begin() as conn:
        await conn.run_sync(lambda c: Base.metadata.create_all(c, tables=DELIVERY_TABLES))
    yield eng
    await eng.dispose()


async def new_session(eng) -> AsyncSession:
    """Fresh session bound to the ENGINE (NullPool ⇒ new connection per
    session; commits are real and visible to every other session)."""
    return AsyncSession(bind=eng, expire_on_commit=False)


def _service(session, *, claiming=True, recovery=True) -> NotificationDeliveryService:
    return NotificationDeliveryService(
        repository=SQLAlchemyNotificationDeliveryRepository(session),
        feature_flags=NotificationDeliveryFeatureFlags(
            claiming_enabled=claiming, recovery_enabled=recovery
        ),
    )


async def seed_notification(
    eng,
    *,
    org: UUID | None = ORG_A,
    status: str = "pending",
    next_attempt_at: datetime | None = None,
    dedup_key: str | None | object = _AUTO_DEDUP,
    source_type: str | None = "reminder",
    **overrides,
) -> UUID:
    """Insert a parent request row, COMMIT, return its id."""
    s = await new_session(eng)
    n = Notification(
        organization_id=org,
        user_id=USER,
        notification_type="reminder.sla_warning",
        title="t",
        body="b",
        payload={"k": "v"},
        status=status,
        dedup_key=dedup_key if dedup_key is not _AUTO_DEDUP else f"reminder:send:{uuid4()}",
        source_aggregate_type=source_type,
        source_aggregate_id=uuid4(),
        causation_id="cause-1",
        correlation_id="corr-1",
        requested_at=NOW,
        next_attempt_at=next_attempt_at,
        **overrides,
    )
    s.add(n)
    await s.commit()
    nid = n.id
    await s.close()
    return nid


async def get_parent(eng, nid: UUID) -> Notification | None:
    s = await new_session(eng)
    try:
        result = await s.execute(select(Notification).where(Notification.id == nid))
        return result.scalar_one_or_none()
    finally:
        await s.close()


async def count_attempts(eng, nid: UUID) -> int:
    s = await new_session(eng)
    try:
        result = await s.execute(
            select(NotificationDeliveryAttempt).where(
                NotificationDeliveryAttempt.notification_id == nid
            )
        )
        return len(result.scalars().all())
    finally:
        await s.close()


async def get_attempt(eng, nid: UUID, attempt_number: int):
    s = await new_session(eng)
    try:
        result = await s.execute(
            select(NotificationDeliveryAttempt).where(
                NotificationDeliveryAttempt.notification_id == nid,
                NotificationDeliveryAttempt.attempt_number == attempt_number,
            )
        )
        return result.scalar_one_or_none()
    finally:
        await s.close()


async def force_expire_claim(eng, nid: UUID, attempt_number: int, before: datetime) -> None:
    """Backdate an attempt's lease (simulates a crashed/slow worker)."""
    s = await new_session(eng)
    await s.execute(
        update(NotificationDeliveryAttempt)
        .where(
            NotificationDeliveryAttempt.notification_id == nid,
            NotificationDeliveryAttempt.attempt_number == attempt_number,
        )
        .values(claim_expires_at=before)
    )
    await s.commit()
    await s.close()


async def claim_and_expire(
    eng, *, now: datetime = NOW, lease_seconds: int = 300
) -> tuple[UUID, str]:
    """Seed → claim (attempt 1) → expire the lease. Returns (nid, claim_token)."""
    nid = await seed_notification(eng)
    s = await new_session(eng)
    try:
        claims = await _service(s).claim_due(10, "worker:1", lease_seconds=lease_seconds, now=now)
    finally:
        await s.close()
    assert len(claims) == 1
    await force_expire_claim(eng, nid, 1, before=now - timedelta(seconds=1))
    return nid, claims[0].claim_token


# ===========================================================================
# Recovery
# ===========================================================================


class TestRecoverExpired:
    async def test_expired_claim_recovered_attempt_plus_one_parent_requeued(self, delivery_engine):
        """Expired claim → stale attempt finalized RETRYABLE_FAILED (history)
        + parent requeued at now+60 s (retry policy attempt 1) → attempt 2
        claimable when due."""
        nid, _ = await claim_and_expire(delivery_engine)
        s = await new_session(delivery_engine)
        try:
            svc = _service(s)
            result = await svc.recover_expired(10, "recoverer:1", now=NOW)
        finally:
            await s.close()
        assert result.scanned == 1 and result.recovered == 1 and result.skipped == 0
        # Stale attempt is history: RETRYABLE_FAILED, claim cleared, never
        # re-claimable (recovery scan only targets ACTIVE claim statuses).
        attempt = await get_attempt(delivery_engine, nid, 1)
        assert attempt.status == "RETRYABLE_FAILED"
        assert attempt.claim_token is None and attempt.claimed_by is None
        assert attempt.claim_expires_at is None and attempt.completed_at is not None
        # Parent requeued by the retry policy (attempt 1 → now+60 s + jitter).
        expected = svc.retry_policy.next_retry_at(NOW, 1, jitter_seed=str(nid))
        parent = await get_parent(delivery_engine, nid)
        assert parent.status == "retryable_failed"
        assert parent.next_attempt_at is not None
        assert abs((ensure_utc(parent.next_attempt_at) - expected).total_seconds()) < 1
        # The requeued parent is claimable when due → attempt 2.
        s2 = await new_session(delivery_engine)
        try:
            claims = await _service(s2).claim_due(
                10, "worker:1", lease_seconds=300, now=parent.next_attempt_at
            )
        finally:
            await s2.close()
        assert len(claims) == 1 and claims[0].attempt_number == 2
        assert await count_attempts(delivery_engine, nid) == 2

    async def test_two_recovery_workers_disjoint(self, delivery_engine):
        """Worker B's scan (fresh connection, committed state) sees no expired
        row — each request is recovered exactly once, one attempt+1 row."""
        nids = [await seed_notification(delivery_engine) for _ in range(2)]
        # ONE claiming pass — batch=10 takes BOTH nids (attempt 1 each); a
        # second pass would re-claim the already-expired first lease.
        s = await new_session(delivery_engine)
        try:
            claims = await _service(s).claim_due(10, "worker:1", lease_seconds=300, now=NOW)
        finally:
            await s.close()
        assert len(claims) == 2
        for nid in nids:
            await force_expire_claim(delivery_engine, nid, 1, before=NOW - timedelta(seconds=1))
        s_a = await new_session(delivery_engine)
        try:
            result_a = await _service(s_a).recover_expired(10, "recoverer:a", now=NOW)
        finally:
            await s_a.close()
        assert result_a.recovered == 2
        # Worker B — fresh session, committed state → nothing left to recover.
        s_b = await new_session(delivery_engine)
        try:
            result_b = await _service(s_b).recover_expired(10, "recoverer:b", now=NOW)
        finally:
            await s_b.close()
        assert result_b.scanned == 0 and result_b.recovered == 0
        # Exactly one attempt row per request (the stale history row; recovery
        # finalizes + requeues — it never duplicates or creates attempt rows).
        for nid in nids:
            assert await count_attempts(delivery_engine, nid) == 1
            parent = await get_parent(delivery_engine, nid)
            assert parent.status == "retryable_failed"

    async def test_success_ack_wins_over_recovery_cas(self, delivery_engine, monkeypatch):
        """A success ack landing between the scan and the recover CAS fails
        the CAS → skipped; the attempt stays SENT, the parent stays sent,
        no retry row."""
        nid, token = await claim_and_expire(delivery_engine)
        s = await new_session(delivery_engine)
        try:
            repo = SQLAlchemyNotificationDeliveryRepository(s)
            # Freeze the scan on the service's OWN repo instance: it returns
            # the stale snapshot even though the ack below commits first.
            stale_snapshot = await repo.list_expired_claims_locked(now=NOW, limit=10)
            assert len(stale_snapshot) == 1

            async def frozen_scan(now, limit):  # noqa: ARG001
                return stale_snapshot

            monkeypatch.setattr(repo, "list_expired_claims_locked", frozen_scan)
            svc = NotificationDeliveryService(
                repository=repo,  # the SAME instance the patch landed on
                feature_flags=NotificationDeliveryFeatureFlags(
                    claiming_enabled=True, recovery_enabled=True
                ),
            )
            # The worker's success ack COMMITS between scan and recover CAS.
            ack = await svc.acknowledge_success(
                nid, organization_id=ORG_A, claim_token=token, attempt_number=1, now=NOW
            )
            assert ack.attempt is not None and ack.attempt.status == "SENT"
            result = await svc.recover_expired(10, "recoverer:1", now=NOW)
            assert result.skipped == 1 and result.recovered == 0
        finally:
            await s.close()
        attempt = await get_attempt(delivery_engine, nid, 1)
        assert attempt.status == "SENT"  # the ack won, recovery lost
        parent = await get_parent(delivery_engine, nid)
        assert parent.status == "sent"
        assert await count_attempts(delivery_engine, nid) == 1

    async def test_repeated_recovery_idempotent(self, delivery_engine):
        """Recovering the same batch twice → second run scans nothing, the
        parent is requeued exactly once, no duplicate attempt rows."""
        nid, _ = await claim_and_expire(delivery_engine)
        s = await new_session(delivery_engine)
        try:
            svc = _service(s)
            first = await svc.recover_expired(10, "recoverer:1", now=NOW)
            assert first.recovered == 1
            second = await svc.recover_expired(10, "recoverer:1", now=NOW)
            assert second.scanned == 0 and second.recovered == 0
        finally:
            await s.close()
        assert await count_attempts(delivery_engine, nid) == 1
        parent = await get_parent(delivery_engine, nid)
        assert parent.status == "retryable_failed"
        assert parent.next_attempt_at is not None

    async def test_recovery_exhaustion_permanently_failed(self, delivery_engine):
        """Attempt == max (3) with an expired claim → the stale attempt is
        terminal PERMANENTLY_FAILED and the parent becomes permanently_failed
        (never a 4th attempt; not claimable anymore)."""
        nid = await seed_notification(delivery_engine)
        s = await new_session(delivery_engine)
        s.add(
            NotificationDeliveryAttempt(
                id=uuid4(),
                notification_id=nid,
                organization_id=ORG_A,
                attempt_number=3,
                status="CLAIMED",
                claim_token="tok-3",
                claimed_by="worker:1",
                claimed_at=NOW - timedelta(hours=1),
                claim_expires_at=NOW - timedelta(minutes=1),
                causation_id="cause-1",
                correlation_id="corr-1",
                created_at=NOW - timedelta(hours=1),
            )
        )
        await s.commit()
        await s.close()
        s2 = await new_session(delivery_engine)
        try:
            result = await _service(s2).recover_expired(10, "recoverer:1", now=NOW)
        finally:
            await s2.close()
        assert result.permanently_failed == 1 and result.recovered == 0
        attempt = await get_attempt(delivery_engine, nid, 3)
        assert attempt.status == "PERMANENTLY_FAILED"
        assert attempt.claim_token is None and attempt.claimed_by is None
        assert "exhausted" in (attempt.last_error or "")
        parent = await get_parent(delivery_engine, nid)
        assert parent.status == "permanently_failed"
        assert parent.next_attempt_at is None
        # Terminal parent → not claimable.
        s3 = await new_session(delivery_engine)
        try:
            claims = await _service(s3).claim_due(10, "worker:1", lease_seconds=300, now=NOW)
        finally:
            await s3.close()
        assert claims == []

    async def test_recovery_disabled_mutates_nothing(self, delivery_engine):
        """recovery_enabled OFF → explicit empty result, the stale claim
        keeps its lease, the parent stays pending (nothing mutated)."""
        nid, token = await claim_and_expire(delivery_engine)
        s = await new_session(delivery_engine)
        try:
            result = await _service(s, recovery=False).recover_expired(10, "recoverer:1", now=NOW)
        finally:
            await s.close()
        assert result.scanned == 0 and result.recovered == 0 and result.permanently_failed == 0
        attempt = await get_attempt(delivery_engine, nid, 1)
        assert attempt.status == "CLAIMED" and attempt.claim_token == token
        assert attempt.claim_expires_at is not None  # lease intact
        parent = await get_parent(delivery_engine, nid)
        assert parent.status == "pending"

    async def test_recovery_rollback_atomicity(self, delivery_engine, monkeypatch):
        """A commit failure rolls back BOTH the attempt CAS and the parent
        requeue — no half-recovered row (the attempt keeps its lease, the
        parent stays pending)."""
        nid, token = await claim_and_expire(delivery_engine)
        s = await new_session(delivery_engine)
        repo = SQLAlchemyNotificationDeliveryRepository(s)

        async def boom():  # noqa: ANN202
            raise RuntimeError("commit failed")

        monkeypatch.setattr(repo, "commit", boom)
        svc = NotificationDeliveryService(
            repository=repo,
            feature_flags=NotificationDeliveryFeatureFlags(
                claiming_enabled=True, recovery_enabled=True
            ),
        )
        with pytest.raises(RuntimeError, match="commit failed"):
            await svc.recover_expired(10, "recoverer:1", now=NOW)
        await s.rollback()
        await s.close()
        # Fresh session sees the pre-recovery committed state.
        attempt = await get_attempt(delivery_engine, nid, 1)
        assert attempt.status == "CLAIMED" and attempt.claim_token == token
        assert attempt.claim_expires_at is not None
        parent = await get_parent(delivery_engine, nid)
        assert parent.status == "pending" and parent.next_attempt_at is None
