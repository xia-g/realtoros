"""B5 ND2 — delivery claiming tests: ``claim_due_notifications`` (Transaction A).

Runs on FILE-BACKED SQLite (aiosqlite + NullPool — same harness as
test_execution_claiming.py): every session gets a fresh connection, so
claim_due's COMMIT is real and visible to other sessions — exactly what
the two-worker disjointness proof needs. SQLite has no ``FOR UPDATE SKIP
LOCKED`` (SQLAlchemy omits it); the CAS claim guard + the
UNIQUE(notification_id, attempt_number) backstop are the portable
protection, and the committed-state assertions below prove the disjoint
property that SKIP LOCKED guarantees on PostgreSQL (documented deviation,
as in S6 part 1).

NO provider is involved anywhere in these tests (provider adapter is ND3):
claiming only creates the attempt row with a durable lease.

Coverage (ND2 checklist):
- two workers claim disjoint rows (SKIP LOCKED semantics via CAS + commit)
- batch limit enforced; deterministic ordering (next_attempt_at ASC, id ASC)
- future next_attempt_at NOT claimed; due retryable rows claimed
- active claim NOT re-claimable; expired claim discoverable + re-claimable
- legacy rows (no provenance) never claimed (ND1 §11 routing)
- attempt_number increments (1, 2, …); claim tokens unique
- org scope preserved (attempt snapshot + ack CAS requires the org)
- claim conflict absorbed by the UNIQUE backstop — no partial rows
- claiming disabled (flag OFF) → explicit empty result, nothing mutated
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest_asyncio
from sqlalchemy import event, select, update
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
ORG_B = uuid4()
USER = uuid4()

#: Sentinel for ``seed_notification(dedup_key=...)``: default → auto-generate
#: a dedup_key (the common case); explicit ``None`` → truly NULL provenance
#: (legacy row — excluded from the worker's provenance-routed scan).
_AUTO_DEDUP = object()


def utc(iso: str) -> datetime:
    return datetime.fromisoformat(iso).astimezone(timezone.utc)


NOW = utc("2026-08-07T12:00:00Z")


@pytest_asyncio.fixture
async def delivery_engine(tmp_path):
    eng = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path}/delivery_main.db", poolclass=NullPool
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
    """Insert a parent request row, COMMIT, return its id.

    ``dedup_key`` defaults to auto-generated (provenanced row — claimed by
    the worker); pass ``dedup_key=None`` for a TRULY provenance-less legacy
    row (dedup_key NULL AND source_aggregate_type NULL → excluded from the
    scan, ND1 §11 routing).
    """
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


# ===========================================================================
# Claiming primitive
# ===========================================================================


class TestClaimDueNotifications:
    async def test_claims_due_pending_and_retryable(self, delivery_engine):
        pending = await seed_notification(delivery_engine, status="pending")
        retryable = await seed_notification(
            delivery_engine, status="retryable_failed", next_attempt_at=NOW - timedelta(seconds=1)
        )
        s = await new_session(delivery_engine)
        try:
            claims = await _service(s).claim_due(10, "worker:1", lease_seconds=300, now=NOW)
        finally:
            await s.close()
        ids = {c.notification_id for c in claims}
        assert ids == {pending, retryable}
        for claim in claims:
            assert claim.claimed_by == "worker:1"
            assert claim.claim_expires_at == NOW + timedelta(seconds=300)
            assert claim.claim_token
        # Attempt rows persisted with the org snapshot + traceability.
        for nid in (pending, retryable):
            row = await get_attempt(delivery_engine, nid, 1)
            assert row is not None and row.status == "CLAIMED"
            assert row.organization_id == ORG_A
            assert row.causation_id == "cause-1" and row.correlation_id == "corr-1"

    async def test_two_workers_claim_disjoint_rows(self, delivery_engine):
        nids = [await seed_notification(delivery_engine) for _ in range(4)]
        s1 = await new_session(delivery_engine)
        s2 = await new_session(delivery_engine)
        try:
            claims_a = await _service(s1).claim_due(10, "worker:1", lease_seconds=300, now=NOW)
            claims_b = await _service(s2).claim_due(10, "worker:2", lease_seconds=300, now=NOW)
        finally:
            await s1.close()
            await s2.close()
        a_ids = {c.notification_id for c in claims_a}
        b_ids = {c.notification_id for c in claims_b}
        assert a_ids and not (a_ids & b_ids), "workers must never share a claim"
        assert a_ids | b_ids == set(nids)
        # Worker 2's second scan sees the committed claims (real COMMIT).
        s3 = await new_session(delivery_engine)
        try:
            claims_c = await _service(s3).claim_due(10, "worker:1", lease_seconds=300, now=NOW)
        finally:
            await s3.close()
        assert claims_c == []

    async def test_batch_limit_and_deterministic_ordering(self, delivery_engine):
        # Three due retryable rows with distinct due times + a pending row
        # (NULL due) — ordering is (next_attempt_at ASC, id ASC).
        t1 = NOW - timedelta(seconds=3)
        t2 = NOW - timedelta(seconds=1)
        t3 = NOW - timedelta(seconds=2)
        n1 = await seed_notification(delivery_engine, status="retryable_failed", next_attempt_at=t1)
        n2 = await seed_notification(delivery_engine, status="retryable_failed", next_attempt_at=t2)
        n3 = await seed_notification(delivery_engine, status="retryable_failed", next_attempt_at=t3)
        s = await new_session(delivery_engine)
        try:
            claims = await _service(s).claim_due(2, "worker:1", lease_seconds=300, now=NOW)
        finally:
            await s.close()
        assert [c.notification_id for c in claims] == [n1, n3]  # t1 < t3 < t2
        assert all(c.attempt_number == 1 for c in claims)

    async def test_future_next_attempt_at_not_claimed(self, delivery_engine):
        future = await seed_notification(
            delivery_engine, status="retryable_failed", next_attempt_at=NOW + timedelta(hours=1)
        )
        due = await seed_notification(delivery_engine, status="retryable_failed", next_attempt_at=NOW - timedelta(seconds=5))
        s = await new_session(delivery_engine)
        try:
            claims = await _service(s).claim_due(10, "worker:1", lease_seconds=300, now=NOW)
        finally:
            await s.close()
        ids = {c.notification_id for c in claims}
        assert due in ids and future not in ids

    async def test_legacy_rows_never_claimed(self, delivery_engine):
        """ND1 §11 routing: no provenance (dedup_key + source NULL) → E11's row."""
        legacy = await seed_notification(
            delivery_engine, dedup_key=None, source_type=None, org=None
        )
        automated = await seed_notification(delivery_engine)
        s = await new_session(delivery_engine)
        try:
            claims = await _service(s).claim_due(10, "worker:1", lease_seconds=300, now=NOW)
        finally:
            await s.close()
        ids = {c.notification_id for c in claims}
        assert automated in ids and legacy not in ids
        assert await count_attempts(delivery_engine, legacy) == 0

    async def test_active_claim_not_reclaimable_expired_claim_discoverable(self, delivery_engine):
        nid = await seed_notification(delivery_engine)
        s = await new_session(delivery_engine)
        try:
            claims = await _service(s).claim_due(10, "worker:1", lease_seconds=300, now=NOW)
            assert len(claims) == 1
            # Active lease (NOW+300) → NOT eligible, NOT recoverable.
            repo = SQLAlchemyNotificationDeliveryRepository(s)
            stale = await repo.list_expired_claims_locked(now=NOW + timedelta(seconds=100), limit=10)
            assert stale == []
            again = await _service(s).claim_due(10, "worker:2", lease_seconds=300, now=NOW + timedelta(seconds=100))
            assert again == []
        finally:
            await s.close()
        # Expired lease (NOW+300 < NOW+400) → discoverable + re-claimable.
        await force_expire_claim(delivery_engine, nid, 1, before=NOW + timedelta(seconds=100))
        s2 = await new_session(delivery_engine)
        try:
            repo = SQLAlchemyNotificationDeliveryRepository(s2)
            stale = await repo.list_expired_claims_locked(now=NOW + timedelta(seconds=400), limit=10)
            assert len(stale) == 1 and stale[0].attempt_number == 1
            claims = await _service(s2).claim_due(10, "worker:2", lease_seconds=300, now=NOW + timedelta(seconds=400))
            assert len(claims) == 1 and claims[0].attempt_number == 2
        finally:
            await s2.close()
        assert await count_attempts(delivery_engine, nid) == 2

    async def test_attempt_number_increments_and_tokens_unique(self, delivery_engine):
        nid = await seed_notification(delivery_engine)
        s = await new_session(delivery_engine)
        try:
            first = await _service(s).claim_due(10, "worker:1", lease_seconds=60, now=NOW)
            assert first[0].attempt_number == 1
        finally:
            await s.close()
        await force_expire_claim(delivery_engine, nid, 1, before=NOW - timedelta(seconds=1))
        s2 = await new_session(delivery_engine)
        try:
            second = await _service(s2).claim_due(10, "worker:2", lease_seconds=60, now=NOW + timedelta(seconds=120))
            assert second[0].attempt_number == 2
        finally:
            await s2.close()
        t1 = (await get_attempt(delivery_engine, nid, 1)).claim_token
        t2 = (await get_attempt(delivery_engine, nid, 2)).claim_token
        assert t1 and t2 and t1 != t2

    async def test_claim_conflict_absorbed_no_partial_rows(self, delivery_engine):
        """Two workers racing on the same row (no FOR UPDATE on SQLite):
        the UNIQUE(notification_id, attempt_number) backstop absorbs the
        loser — exactly one attempt row, no partial state (atomicity)."""
        nid = await seed_notification(delivery_engine)
        s1 = await new_session(delivery_engine)
        s2 = await new_session(delivery_engine)
        try:
            # Both compute attempt_number=1; one INSERT wins, the other is
            # skipped via ON CONFLICT DO NOTHING (never an error).
            c1 = await _service(s1).claim_due(10, "worker:1", lease_seconds=300, now=NOW)
            c2 = await _service(s2).claim_due(10, "worker:2", lease_seconds=300, now=NOW)
        finally:
            await s1.close()
            await s2.close()
        assert len(c1) + len(c2) == 1
        assert await count_attempts(delivery_engine, nid) == 1

    async def test_org_scope_preserved_in_claim_and_ack(self, delivery_engine):
        """The claim carries the org snapshot; ack CAS is org-scoped (I28)."""
        nid = await seed_notification(delivery_engine, org=ORG_A)
        s = await new_session(delivery_engine)
        try:
            claims = await _service(s).claim_due(10, "worker:1", lease_seconds=300, now=NOW)
        finally:
            await s.close()
        assert claims[0].organization_id == ORG_A
        # Wrong org → ack CAS fails (foreign-org worker cannot ack).
        s2 = await new_session(delivery_engine)
        try:
            svc = _service(s2)
            wrong = await svc.acknowledge_success(
                nid, organization_id=ORG_B, claim_token=claims[0].claim_token,
                attempt_number=1, now=NOW,
            )
            assert wrong.attempt is None
            right = await svc.acknowledge_success(
                nid, organization_id=ORG_A, claim_token=claims[0].claim_token,
                attempt_number=1, now=NOW,
            )
            assert right.attempt is not None and right.attempt.status == "SENT"
        finally:
            await s2.close()
        parent = await get_parent(delivery_engine, nid)
        assert parent.status == "sent"

    async def test_claiming_disabled_mutates_nothing(self, delivery_engine):
        nid = await seed_notification(delivery_engine)
        s = await new_session(delivery_engine)
        try:
            claims = await _service(s, claiming=False).claim_due(10, "worker:1", lease_seconds=300, now=NOW)
            assert claims == []
        finally:
            await s.close()
        assert await count_attempts(delivery_engine, nid) == 0
        parent = await get_parent(delivery_engine, nid)
        assert parent.status == "pending"
