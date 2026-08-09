"""B5 ND2 — NotificationDeliveryService acknowledge tests (CAS + policy).

Runs on FILE-BACKED SQLite (aiosqlite + NullPool — same harness as
test_notification_delivery_claiming.py): every session gets a fresh
connection, so the ack transaction (attempt CAS + parent CAS commit
together — no lost-ack window) is real and visible to other sessions.

NO provider is involved anywhere (provider adapter is ND3): acknowledges
finalize the attempt ledger + parent state; the provider call is what ND3
plugs in between claim and ack.

Coverage (ND2 checklist):
- success ack → attempt SENT/DELIVERED + parent sent/delivered (+ sent_at /
  delivered_at; receipts stop at sent — delivered only on sync confirmation)
- retryable ack → next_attempt_at by the retry policy (attempt 1 → now+60 s)
- non-retryable classification escalates to the permanent path (R1 poison)
- retry exhaustion (attempt == max) escalates to permanent — never a 4th
- ack CAS lost (wrong token / foreign org) → None, parent untouched
- attempt_count increments across the claim → retryable → claim → success
  lifecycle (1, 2, …)
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest_asyncio
from sqlalchemy import select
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
    DeliveryFailureClassification,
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
        f"sqlite+aiosqlite:///{tmp_path}/delivery_service.db", poolclass=NullPool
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


async def list_attempts(eng, nid: UUID) -> list:
    s = await new_session(eng)
    try:
        result = await s.execute(
            select(NotificationDeliveryAttempt)
            .where(NotificationDeliveryAttempt.notification_id == nid)
            .order_by(NotificationDeliveryAttempt.attempt_number.asc())
        )
        return list(result.scalars().all())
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


async def claim_one(eng, *, now: datetime = NOW, worker: str = "worker:1"):
    """Seed + claim a fresh notification; returns (nid, claim)."""
    nid = await seed_notification(eng)
    s = await new_session(eng)
    try:
        claims = await _service(s).claim_due(10, worker, lease_seconds=300, now=now)
    finally:
        await s.close()
    assert len(claims) == 1
    return nid, claims[0]


# ===========================================================================
# Acknowledges
# ===========================================================================


class TestAcknowledge:
    async def test_ack_success_sent_and_delivered_parent(self, delivery_engine):
        """Receipts stop at sent (ND1 §12.2): plain ack → SENT/sent (+sent_at);
        delivered ONLY on a sync provider confirmation → DELIVERED/delivered
        (+delivered_at). Parent next_attempt_at cleared either way."""
        nid_sent, claim_sent = await claim_one(delivery_engine)
        s = await new_session(delivery_engine)
        try:
            svc = _service(s)
            result = await svc.acknowledge_success(
                nid_sent,
                organization_id=claim_sent.organization_id,
                claim_token=claim_sent.claim_token,
                attempt_number=1,
                provider_type="email",
                provider_message_id="msg-1",
                now=NOW,
            )
        finally:
            await s.close()
        assert result.attempt is not None and result.attempt.status == "SENT"
        assert result.attempt.provider_message_id == "msg-1"
        parent = await get_parent(delivery_engine, nid_sent)
        assert parent.status == "sent"
        assert ensure_utc(parent.sent_at) == NOW and parent.next_attempt_at is None

        # Sync confirmation → DELIVERED + delivered_at.
        nid_del, claim_del = await claim_one(delivery_engine)
        s2 = await new_session(delivery_engine)
        try:
            result = await _service(s2).acknowledge_success(
                nid_del,
                organization_id=claim_del.organization_id,
                claim_token=claim_del.claim_token,
                attempt_number=1,
                delivered=True,
                now=NOW,
            )
        finally:
            await s2.close()
        assert result.attempt is not None and result.attempt.status == "DELIVERED"
        parent = await get_parent(delivery_engine, nid_del)
        assert parent.status == "delivered"
        assert ensure_utc(parent.delivered_at) == NOW

    async def test_ack_retryable_schedules_next_attempt_at_by_policy(self, delivery_engine):
        """Retryable ack → attempt RETRYABLE_FAILED (history) + parent requeued
        at now+60 s (policy attempt 1) → claimable again when due (attempt 2)."""
        nid, claim = await claim_one(delivery_engine)
        s = await new_session(delivery_engine)
        try:
            svc = _service(s)
            result = await svc.acknowledge_retryable(
                nid,
                organization_id=claim.organization_id,
                claim_token=claim.claim_token,
                attempt_number=1,
                failure_classification=DeliveryFailureClassification.TRANSIENT_DATABASE,
                error_summary="db hiccup",
                now=NOW,
            )
            expected = svc.retry_policy.next_retry_at(NOW, 1, jitter_seed=str(nid))
        finally:
            await s.close()
        assert result.attempt is not None and result.attempt.status == "RETRYABLE_FAILED"
        assert result.attempt.failure_classification == "transient_database"
        parent = await get_parent(delivery_engine, nid)
        assert parent.status == "retryable_failed"
        assert parent.next_attempt_at is not None
        assert abs((ensure_utc(parent.next_attempt_at) - expected).total_seconds()) < 1
        # Due again → attempt 2 (attempt_count increments).
        s2 = await new_session(delivery_engine)
        try:
            claims = await _service(s2).claim_due(
                10, "worker:1", lease_seconds=300, now=parent.next_attempt_at
            )
        finally:
            await s2.close()
        assert len(claims) == 1 and claims[0].attempt_number == 2

    async def test_non_retryable_class_escalates_to_permanent(self, delivery_engine):
        """R1 poison rule (ND1 §8.3): a classification NOT on the retryable
        allowlist (delivery-specific classes are permanent by construction)
        escalates to the permanent path — no retry scheduled."""
        nid, claim = await claim_one(delivery_engine)
        s = await new_session(delivery_engine)
        try:
            result = await _service(s).acknowledge_retryable(
                nid,
                organization_id=claim.organization_id,
                claim_token=claim.claim_token,
                attempt_number=1,
                failure_classification=DeliveryFailureClassification.INVALID_DESTINATION,
                error_summary="no email address",
                now=NOW,
            )
        finally:
            await s.close()
        assert result.attempt is not None and result.attempt.status == "PERMANENTLY_FAILED"
        assert result.attempt.failure_classification == "invalid_destination"
        parent = await get_parent(delivery_engine, nid)
        assert parent.status == "permanently_failed"
        assert parent.next_attempt_at is None
        assert await list_attempts(delivery_engine, nid)  # exactly 1 attempt row

    async def test_exhaustion_escalates_to_permanent(self, delivery_engine):
        """Attempt == max (3) with a retryable classification → exhausted →
        escalated to permanent (UNKNOWN + 'exhausted' error) — never a 4th."""
        nid, claim = await claim_one(delivery_engine)
        # Simulate attempts 2+3 already having happened: backfill history rows
        # and put the parent at the claimable state for the 3rd claim.
        s = await new_session(delivery_engine)
        s.add(
            NotificationDeliveryAttempt(
                id=uuid4(),
                notification_id=nid,
                organization_id=ORG_A,
                attempt_number=2,
                status="RETRYABLE_FAILED",
                failure_classification="transient_database",
                completed_at=NOW - timedelta(minutes=10),
                causation_id="cause-1",
                correlation_id="corr-1",
                created_at=NOW - timedelta(minutes=20),
            )
        )
        await s.commit()
        await s.close()
        s2 = await new_session(delivery_engine)
        try:
            await _service(s2).acknowledge_retryable(
                nid,
                organization_id=ORG_A,
                claim_token=claim.claim_token,
                attempt_number=1,
                failure_classification=DeliveryFailureClassification.TRANSIENT_DATABASE,
                error_summary="flaky",
                now=NOW,
            )
        finally:
            await s2.close()
        # attempt 1 → retryable; parent requeued at NOW+60 s (attempt 2 is
        # already in history) → the next claim lands on attempt 3 (== max).
        parent = await get_parent(delivery_engine, nid)
        assert parent.status == "retryable_failed" and parent.next_attempt_at is not None
        s3 = await new_session(delivery_engine)
        try:
            claims = await _service(s3).claim_due(
                10, "worker:1", lease_seconds=300, now=parent.next_attempt_at
            )
        finally:
            await s3.close()
        assert len(claims) == 1 and claims[0].attempt_number == 3
        s4 = await new_session(delivery_engine)
        try:
            result = await _service(s4).acknowledge_retryable(
                nid,
                organization_id=claims[0].organization_id,
                claim_token=claims[0].claim_token,
                attempt_number=3,
                failure_classification=DeliveryFailureClassification.TRANSIENT_DATABASE,
                error_summary=None,  # → the service writes the 'exhausted' message
                now=parent.next_attempt_at,
            )
        finally:
            await s4.close()
        assert result.attempt is not None and result.attempt.status == "PERMANENTLY_FAILED"
        assert result.attempt.failure_classification == "unknown"
        assert "exhausted" in (result.attempt.last_error or "")
        parent = await get_parent(delivery_engine, nid)
        assert parent.status == "permanently_failed"
        assert parent.next_attempt_at is None
        assert len(await list_attempts(delivery_engine, nid)) == 3

    async def test_ack_cas_lost_returns_none(self, delivery_engine):
        """Wrong claim token or foreign org → the CAS fails → None, the parent
        stays pending (never an error; I28 org scope)."""
        nid, claim = await claim_one(delivery_engine)
        s = await new_session(delivery_engine)
        try:
            svc = _service(s)
            wrong_token = await svc.acknowledge_success(
                nid,
                organization_id=claim.organization_id,
                claim_token="not-the-token",
                attempt_number=1,
                now=NOW,
            )
            assert wrong_token.attempt is None and wrong_token.parent_updated is False
            wrong_org = await svc.acknowledge_success(
                nid,
                organization_id=ORG_B,
                claim_token=claim.claim_token,
                attempt_number=1,
                now=NOW,
            )
            assert wrong_org.attempt is None and wrong_org.parent_updated is False
        finally:
            await s.close()
        parent = await get_parent(delivery_engine, nid)
        assert parent.status == "pending"
        attempt = await get_attempt(delivery_engine, nid, 1)
        assert attempt.status == "CLAIMED"  # still active; worker may retry

    async def test_attempt_count_increments_across_lifecycle(self, delivery_engine):
        """Full lifecycle: claim (1) → retryable ack → claim (2) → success ack.
        Attempt numbers increment 1, 2; the parent lands sent."""
        nid, claim1 = await claim_one(delivery_engine)
        s = await new_session(delivery_engine)
        try:
            svc = _service(s)
            retry = await svc.acknowledge_retryable(
                nid,
                organization_id=claim1.organization_id,
                claim_token=claim1.claim_token,
                attempt_number=1,
                failure_classification=DeliveryFailureClassification.RATE_LIMITED,
                error_summary="429",
                now=NOW,
            )
            assert retry.attempt is not None and retry.attempt.status == "RETRYABLE_FAILED"
        finally:
            await s.close()
        parent = await get_parent(delivery_engine, nid)
        assert parent.status == "retryable_failed"
        s2 = await new_session(delivery_engine)
        try:
            claims2 = await _service(s2).claim_due(
                10, "worker:1", lease_seconds=300, now=parent.next_attempt_at
            )
        finally:
            await s2.close()
        assert len(claims2) == 1 and claims2[0].attempt_number == 2
        s3 = await new_session(delivery_engine)
        try:
            done = await _service(s3).acknowledge_success(
                nid,
                organization_id=claims2[0].organization_id,
                claim_token=claims2[0].claim_token,
                attempt_number=2,
                now=parent.next_attempt_at,
            )
        finally:
            await s3.close()
        assert done.attempt is not None and done.attempt.status == "SENT"
        attempts = await list_attempts(delivery_engine, nid)
        assert [a.attempt_number for a in attempts] == [1, 2]
        assert attempts[0].status == "RETRYABLE_FAILED" and attempts[1].status == "SENT"
        parent = await get_parent(delivery_engine, nid)
        assert parent.status == "sent"
