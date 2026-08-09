"""B5 ND5 — notification-delivery observability tests (metrics + health).

Exercises the org-less delivery metrics (ND1 §9.3 / ND5) recorded by the
REAL ``NotificationDeliveryService`` + ``SQLAlchemyNotificationDeliveryRepository``
(metrics is a SIDE CHANNEL — never a lifecycle input) and the
``NotificationDeliveryHealthBuilder`` org-less aggregate snapshot (I28),
on FILE-BACKED SQLite (aiosqlite + NullPool — same harness as the ND2/ND3/ND4
delivery tests): commits are real and visible to every session.

Coverage (ND5 checklist):
- counters increment on durable outcomes: claimed / attempted / sent /
  retry / permanent_failure (provider terminal AND recovery exhaustion) /
  recovered; provider_request_duration histogram samples
- claim_conflict_total on a lost UNIQUE(notification_id, attempt_number)
  claim race (the exact branch ``claim_due_notifications`` uses)
- health snapshot: delivery_enabled / provider_configured / due_count /
  stale_claim_count / oldest_pending_age / last_success_at / last_failure_at
  + gauge mirror (notification_delivery_due_count / notification_backlog_age)
- provider_configured is NOT claimed when the registry has no provider behind
  any v1 channel (the ``not_wired`` seam, ND5)
- NO org / notification ids as metric names (high-cardinality rule, plan
  §11.2) — every name inside the bounded ND5 inventory
- AST guard: the ND modules are registered in test_dispatch's
  ``_AUTOMATION_MODULES`` and their ``logger.*`` calls use ONLY %s positional
  args
- metrics NEVER influence lifecycle (smoke: same ack with/without metrics →
  identical outcome)
"""

from __future__ import annotations

import ast
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID, uuid4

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
from backend.infrastructure.automation.notification_providers import (  # noqa: E402
    StubNotificationProvider,
    StubProviderBehavior,
    make_stub_registry,
)
from backend.infrastructure.automation.repositories.notification_delivery_repository import (  # noqa: E402
    SQLAlchemyNotificationDeliveryRepository,
)
from backend.services.automation.notification_delivery_service import (  # noqa: E402
    NotificationDeliveryFeatureFlags,
    NotificationDeliveryService,
)
from backend.services.automation.notification_provider import (  # noqa: E402
    ChannelProviderRegistry,
)
from backend.services.automation.observability import (  # noqa: E402
    NOTIFICATION_DELIVERY_ATTEMPTED_TOTAL,
    NOTIFICATION_DELIVERY_BACKLOG_AGE,
    NOTIFICATION_DELIVERY_CLAIM_CONFLICT_TOTAL,
    NOTIFICATION_DELIVERY_CLAIMED_TOTAL,
    NOTIFICATION_DELIVERY_DUE_COUNT,
    NOTIFICATION_DELIVERY_PERMANENT_FAILURE_TOTAL,
    NOTIFICATION_DELIVERY_PROVIDER_REQUEST_DURATION,
    NOTIFICATION_DELIVERY_RECOVERED_TOTAL,
    NOTIFICATION_DELIVERY_RETRY_TOTAL,
    NOTIFICATION_DELIVERY_SENT_TOTAL,
    AutomationMetrics,
    DELIVERY_COUNTER_NAMES,
    DELIVERY_DURATION_NAMES,
    DELIVERY_GAUGE_NAMES,
    NotificationDeliveryHealthBuilder,
)
from backend.services.automation.recipient_resolution import (  # noqa: E402
    RecipientContact,
)

DELIVERY_TABLES = [
    Notification.__table__,
    NotificationDeliveryAttempt.__table__,
]

ORG_A = uuid4()
USER = uuid4()
EMAIL = "agent@example.com"
PHONE = "+799****1122"

NOW = datetime(2026, 8, 7, 12, 0, 0, tzinfo=timezone.utc)


def utc(iso: str) -> datetime:
    return datetime.fromisoformat(iso).astimezone(timezone.utc)


def ensure_utc(dt: datetime | None) -> datetime | None:
    """SQLite returns naive datetimes — normalize before comparisons."""
    if dt is None or dt.tzinfo is not None:
        return dt
    return dt.replace(tzinfo=timezone.utc)


class FrozenClock:
    def __init__(self, now: datetime = NOW) -> None:
        self._now = now

    def now(self) -> datetime:
        return self._now


class FakeContactReader:
    def __init__(self, contacts=None) -> None:
        self._contacts: dict[tuple, RecipientContact] = dict(contacts or {})

    async def get_contact(self, organization_id, user_id):
        return self._contacts.get((organization_id, user_id))


def default_contact(**overrides) -> RecipientContact:
    params = dict(user_id=USER, organization_id=ORG_A, email=EMAIL, phone=PHONE)
    params.update(overrides)
    return RecipientContact(**params)


def contacts_reader(*contacts: RecipientContact) -> FakeContactReader:
    return FakeContactReader({(c.organization_id, c.user_id): c for c in contacts})


@pytest_asyncio.fixture
async def delivery_engine(tmp_path):
    eng = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path}/nd5_observability.db", poolclass=NullPool
    )
    async with eng.begin() as conn:
        await conn.run_sync(lambda c: Base.metadata.create_all(c, tables=DELIVERY_TABLES))
    yield eng
    await eng.dispose()


async def new_session(eng) -> AsyncSession:
    """Fresh session bound to the ENGINE (NullPool ⇒ new connection per
    session; commits are real and visible to every other session)."""
    return AsyncSession(bind=eng, expire_on_commit=False)


def _flags(*, delivery: bool = True, claiming: bool = True, recovery: bool = True):
    return NotificationDeliveryFeatureFlags(
        delivery_enabled=delivery,
        claiming_enabled=claiming,
        recovery_enabled=recovery,
    )


async def seed_notification(
    eng,
    *,
    org: UUID | None = ORG_A,
    status: str = "pending",
    next_attempt_at: datetime | None = None,
    requested_at: datetime | None = NOW,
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
        dedup_key=f"reminder:send:{uuid4()}",
        source_aggregate_type="reminder",
        source_aggregate_id=uuid4(),
        causation_id="cause-1",
        correlation_id="corr-1",
        requested_at=requested_at,
        next_attempt_at=next_attempt_at,
        **overrides,
    )
    s.add(n)
    await s.commit()
    nid = n.id
    await s.close()
    return nid


async def seed_attempt(
    eng,
    *,
    nid: UUID,
    attempt_number: int,
    status: str,
    completed_at: datetime | None = None,
    claim_expires_at: datetime | None = None,
    failure_classification: str | None = None,
) -> None:
    """Insert one attempt row directly (backfill / health-ledger seeding)."""
    s = await new_session(eng)
    s.add(
        NotificationDeliveryAttempt(
            id=uuid4(),
            notification_id=nid,
            organization_id=ORG_A,
            attempt_number=attempt_number,
            status=status,
            claimed_by="worker:nd5" if status in ("CLAIMED", "SENDING") else None,
            claim_expires_at=claim_expires_at,
            failure_classification=failure_classification,
            completed_at=completed_at,
            causation_id="cause-1",
            correlation_id="corr-1",
        )
    )
    await s.commit()
    await s.close()


async def get_parent(eng, nid: UUID) -> Notification | None:
    s = await new_session(eng)
    try:
        result = await s.execute(select(Notification).where(Notification.id == nid))
        return result.scalar_one_or_none()
    finally:
        await s.close()


async def expire_claim(eng, nid: UUID) -> None:
    """Expire every active lease of one parent (recovery target)."""
    s = await new_session(eng)
    await s.execute(
        update(NotificationDeliveryAttempt)
        .where(NotificationDeliveryAttempt.notification_id == nid)
        .values(claim_expires_at=NOW - timedelta(minutes=1))
    )
    await s.commit()
    await s.close()


# ---------------------------------------------------------------------------
# Metrics — counters on durable outcomes, org-less inventory, no lifecycle
# influence
# ---------------------------------------------------------------------------


class TestDeliveryMetrics:
    async def test_counters_increment_on_durable_outcomes(self, delivery_engine):
        """claimed/attempted/sent/retry/permanent_failure/recovered increment
        on COMMITTED outcomes only (metrics is a side channel, ND5); the
        provider_request_duration histogram samples every provider call."""
        metrics = AutomationMetrics()

        # Scenario A — success (SMTP-250 semantics): claim + send + ack sent.
        s = await new_session(delivery_engine)
        try:
            stub = StubNotificationProvider()
            svc = NotificationDeliveryService(
                repository=SQLAlchemyNotificationDeliveryRepository(s, metrics=metrics),
                feature_flags=_flags(),
                provider_registry=make_stub_registry(stub),
                contact_reader=contacts_reader(default_contact()),
                metrics=metrics,
            )
            nid = await seed_notification(delivery_engine)
            res = await svc.execute_due_notifications(1, "worker:nd5", lease_seconds=300, now=NOW)
            assert res.sent == 1 and res.claimed == 1
        finally:
            await s.close()

        # Scenario B — retryable provider failure → retry scheduled.
        s = await new_session(delivery_engine)
        try:
            svc = NotificationDeliveryService(
                repository=SQLAlchemyNotificationDeliveryRepository(s, metrics=metrics),
                feature_flags=_flags(),
                provider_registry=make_stub_registry(
                    StubNotificationProvider(behavior=StubProviderBehavior.RETRYABLE)
                ),
                contact_reader=contacts_reader(default_contact()),
                metrics=metrics,
            )
            nid = await seed_notification(delivery_engine)
            res = await svc.execute_due_notifications(1, "worker:nd5", lease_seconds=300, now=NOW)
            assert res.retryable_failed == 1
        finally:
            await s.close()

        # Scenario C — permanent provider rejection → terminal parent.
        s = await new_session(delivery_engine)
        try:
            svc = NotificationDeliveryService(
                repository=SQLAlchemyNotificationDeliveryRepository(s, metrics=metrics),
                feature_flags=_flags(),
                provider_registry=make_stub_registry(
                    StubNotificationProvider(behavior=StubProviderBehavior.PERMANENT)
                ),
                contact_reader=contacts_reader(default_contact()),
                metrics=metrics,
            )
            nid = await seed_notification(delivery_engine)
            res = await svc.execute_due_notifications(1, "worker:nd5", lease_seconds=300, now=NOW)
            assert res.permanently_failed == 1
        finally:
            await s.close()

        # Scenario D — recovery: expired claim with attempts left → requeued.
        s = await new_session(delivery_engine)
        try:
            svc = NotificationDeliveryService(
                repository=SQLAlchemyNotificationDeliveryRepository(s, metrics=metrics),
                feature_flags=_flags(),
                metrics=metrics,
            )
            nid = await seed_notification(delivery_engine)
            claims = await svc.claim_due(1, "worker:nd5", lease_seconds=300, now=NOW)
            assert len(claims) == 1
            await expire_claim(delivery_engine, nid)
            rec = await svc.recover_expired(10, now=NOW)
            assert rec.recovered == 1
        finally:
            await s.close()

        # Scenario E — recovery exhaustion: attempt 3 has no attempts left →
        # terminal permanent failure (counted by recovery, not by a provider).
        s = await new_session(delivery_engine)
        try:
            svc = NotificationDeliveryService(
                repository=SQLAlchemyNotificationDeliveryRepository(s, metrics=metrics),
                feature_flags=_flags(),
                metrics=metrics,
            )
            nid = await seed_notification(delivery_engine)
            await seed_attempt(delivery_engine, nid=nid, attempt_number=1,
                               status="RETRYABLE_FAILED", completed_at=NOW - timedelta(hours=2))
            await seed_attempt(delivery_engine, nid=nid, attempt_number=2,
                               status="RETRYABLE_FAILED", completed_at=NOW - timedelta(hours=1))
            claims = await svc.claim_due(1, "worker:nd5", lease_seconds=300, now=NOW)
            assert len(claims) == 1 and claims[0].attempt_number == 3
            await expire_claim(delivery_engine, nid)
            rec = await svc.recover_expired(10, now=NOW)
            assert rec.permanently_failed == 1
        finally:
            await s.close()

        # Totals — every counter incremented on its durable outcome.
        assert metrics.counter(NOTIFICATION_DELIVERY_CLAIMED_TOTAL) == 5  # A+B+C+D+E
        assert metrics.counter(NOTIFICATION_DELIVERY_ATTEMPTED_TOTAL) == 3  # A+B+C
        assert metrics.counter(NOTIFICATION_DELIVERY_SENT_TOTAL) == 1
        assert metrics.counter(NOTIFICATION_DELIVERY_RETRY_TOTAL) == 1
        assert metrics.counter(NOTIFICATION_DELIVERY_PERMANENT_FAILURE_TOTAL) == 2  # C+E
        assert metrics.counter(NOTIFICATION_DELIVERY_RECOVERED_TOTAL) == 1
        assert metrics.counter(NOTIFICATION_DELIVERY_CLAIM_CONFLICT_TOTAL) == 0
        # The duration histogram sampled every provider invocation (A+B+C).
        stats = metrics.duration_stats(NOTIFICATION_DELIVERY_PROVIDER_REQUEST_DURATION)
        assert stats["count"] == 3 and stats["min"] >= 0.0

    async def test_claim_conflict_total_on_lost_unique_race(self, delivery_engine):
        """Lost UNIQUE(notification_id, attempt_number) claim race → counted.

        On SQLite (no FOR UPDATE SKIP LOCKED) two workers can both pass the
        due-scan and compute the SAME attempt_number; the loser's INSERT is
        absorbed by ``ON CONFLICT DO NOTHING`` (never an error) and the
        conflict increments ``notification_claim_conflict_total`` (org-less,
        ND1 §9.3). The scan→insert window is not reproducible sequentially,
        so worker 2's ``_next_attempt_number`` is pinned to a STALE read
        (the race's second half) — the exact branch
        ``claim_due_notifications`` uses (``if not inserted`` — the helper
        returns bool, NOT None; ND5 fixed the dead branch)."""
        metrics = AutomationMetrics()
        s1 = await new_session(delivery_engine)
        s2 = await new_session(delivery_engine)
        try:
            repo1 = SQLAlchemyNotificationDeliveryRepository(s1, metrics=metrics)
            repo2 = SQLAlchemyNotificationDeliveryRepository(s2, metrics=metrics)
            nid = await seed_notification(delivery_engine)
            # Worker 1 claims normally → attempt row 1 committed.
            claims = await repo1.claim_due_notifications(
                10, "worker:1", lease_seconds=300, now=NOW
            )
            assert len(claims) == 1

            # Worker 1's lease expires while worker 2 is still mid-scan (slow
            # worker) → the parent is due again AND attempt row 1 exists.
            await expire_claim(delivery_engine, nid)

            # Worker 2's max(attempt_number)+1 read is stale (race) → it also
            # computes attempt 1 → its INSERT loses the UNIQUE constraint →
            # skipped (no partial state) + the conflict is counted.
            async def _stale_next_attempt_number(notification_id):  # noqa: ARG001
                return 1

            repo2._next_attempt_number = _stale_next_attempt_number  # type: ignore[attr-defined]
            claims2 = await repo2.claim_due_notifications(
                10, "worker:2", lease_seconds=300, now=NOW
            )
            assert claims2 == []
            assert metrics.counter(NOTIFICATION_DELIVERY_CLAIM_CONFLICT_TOTAL) == 1
            # No partial state: still exactly one attempt row (worker 1's).
            s3 = await new_session(delivery_engine)
            try:
                result = await s3.execute(
                    select(NotificationDeliveryAttempt).where(
                        NotificationDeliveryAttempt.notification_id == nid
                    )
                )
                assert len(list(result.scalars().all())) == 1
            finally:
                await s3.close()
        finally:
            await s1.close()
            await s2.close()

    async def test_metrics_never_influence_lifecycle(self, delivery_engine):
        """Smoke (ND5): metrics is a SIDE CHANNEL — the same ack with a wired
        metrics instance vs ``metrics=None`` returns an IDENTICAL lifecycle
        outcome (attempt status + parent transition)."""
        outcomes = []
        for wire_metrics in (False, True):
            metrics = AutomationMetrics()
            nid = await seed_notification(delivery_engine)
            s = await new_session(delivery_engine)
            try:
                svc = NotificationDeliveryService(
                    repository=SQLAlchemyNotificationDeliveryRepository(
                        s, metrics=metrics if wire_metrics else None
                    ),
                    feature_flags=_flags(),
                    metrics=metrics if wire_metrics else None,
                )
                claims = await svc.claim_due(1, "worker:nd5", lease_seconds=300, now=NOW)
                assert len(claims) == 1
                ack = await svc.acknowledge_success(
                    nid,
                    organization_id=claims[0].organization_id,
                    claim_token=claims[0].claim_token,
                    attempt_number=1,
                    provider_type="email",
                    provider_message_id="msg-1",
                    now=NOW,
                )
            finally:
                await s.close()
            parent = await get_parent(delivery_engine, nid)
            assert parent is not None
            outcomes.append((ack, parent))
            assert wire_metrics is False or metrics.counter(NOTIFICATION_DELIVERY_SENT_TOTAL) == 1

        (ack_plain, parent_plain), (ack_wired, parent_wired) = outcomes
        assert ack_plain.attempt is not None and ack_wired.attempt is not None
        assert ack_plain.attempt.status == ack_wired.attempt.status == "SENT"
        assert ack_plain.parent_updated == ack_wired.parent_updated is True
        assert parent_plain.status == parent_wired.status == "sent"
        assert ensure_utc(parent_plain.sent_at) == ensure_utc(parent_wired.sent_at) == NOW


# ---------------------------------------------------------------------------
# Health snapshot — org-less aggregate (I28)
# ---------------------------------------------------------------------------


class TestDeliveryHealthBuilder:
    async def test_health_snapshot_full(self, delivery_engine):
        """delivery_enabled / provider_configured / due_count /
        stale_claim_count / oldest_pending_age / last_success_at /
        last_failure_at + the gauge mirror (due_count / backlog_age)."""
        metrics = AutomationMetrics()

        # 2 due parents: one pending (requested 2h ago → oldest anchor),
        # one retryable_failed due now.
        await seed_notification(
            delivery_engine, requested_at=NOW - timedelta(hours=2)
        )
        await seed_notification(
            delivery_engine, status="retryable_failed",
            next_attempt_at=NOW - timedelta(minutes=5),
            requested_at=NOW - timedelta(hours=1),
        )
        # 1 stale claim (expired CLAIMED lease).
        stale_nid = await seed_notification(delivery_engine)
        await seed_attempt(
            delivery_engine, nid=stale_nid, attempt_number=1, status="CLAIMED",
            claim_expires_at=NOW - timedelta(minutes=1),
        )
        # Ledger: one terminal success + one terminal failure.
        ok_nid = await seed_notification(delivery_engine, status="sent")
        await seed_attempt(
            delivery_engine, nid=ok_nid, attempt_number=1, status="SENT",
            completed_at=NOW - timedelta(minutes=30),
        )
        fail_nid = await seed_notification(delivery_engine, status="permanently_failed")
        await seed_attempt(
            delivery_engine, nid=fail_nid, attempt_number=1,
            status="PERMANENTLY_FAILED", completed_at=NOW - timedelta(minutes=10),
            failure_classification="invalid_destination",
        )

        s = await new_session(delivery_engine)
        try:
            repo = SQLAlchemyNotificationDeliveryRepository(s, metrics=metrics)
            builder = NotificationDeliveryHealthBuilder(
                repository=repo,
                delivery_enabled=True,
                provider_registry=make_stub_registry(),
                clock=FrozenClock(NOW),
                metrics=metrics,
            )
            snap = await builder.build()
        finally:
            await s.close()

        assert snap.delivery_enabled is True
        assert snap.provider_configured is True  # stub wired behind v1 channels
        assert snap.due_count == 3  # 2 seeded due + the stale-claimed one (claim expired)
        assert snap.stale_claim_count == 1
        assert snap.oldest_pending_age_seconds == 7200.0  # requested 2h ago
        assert ensure_utc(snap.last_success_at) == NOW - timedelta(minutes=30)
        assert ensure_utc(snap.last_failure_at) == NOW - timedelta(minutes=10)
        # Gauge mirror (freeze R6 alert source).
        assert metrics.gauge(NOTIFICATION_DELIVERY_DUE_COUNT) == 3.0
        assert metrics.gauge(NOTIFICATION_DELIVERY_BACKLOG_AGE) == 7200.0

    async def test_health_provider_configured_false_when_not_wired(self, delivery_engine):
        """``provider_configured`` is NEVER claimed when the registry has no
        provider behind any v1 channel (or is None) — the runtime would fail
        ``unsupported_channel``/``not_wired`` on every send, so the health
        view must not report readiness (ND5)."""
        s = await new_session(delivery_engine)
        try:
            repo = SQLAlchemyNotificationDeliveryRepository(s)
            # Registry with channels but NO provider behind them.
            empty = ChannelProviderRegistry()
            snap_none = await NotificationDeliveryHealthBuilder(
                repository=repo, delivery_enabled=True, provider_registry=None,
                clock=FrozenClock(NOW),
            ).build()
            snap_empty = await NotificationDeliveryHealthBuilder(
                repository=repo, delivery_enabled=True, provider_registry=empty,
                clock=FrozenClock(NOW),
            ).build()
            snap_wired = await NotificationDeliveryHealthBuilder(
                repository=repo, delivery_enabled=True,
                provider_registry=make_stub_registry(), clock=FrozenClock(NOW),
            ).build()
        finally:
            await s.close()
        assert snap_none.provider_configured is False
        assert snap_empty.provider_configured is False
        assert snap_wired.provider_configured is True

    async def test_no_org_or_notification_ids_in_metric_names(self, delivery_engine):
        """High-cardinality rule (plan §11.2): after a mixed full-stack run
        every metric name sits inside the bounded ND5 inventory — NO org /
        notification ids anywhere in names (org-less by construction)."""
        org = uuid4()
        metrics = AutomationMetrics()
        s = await new_session(delivery_engine)
        try:
            stub = StubNotificationProvider(behavior=StubProviderBehavior.RETRYABLE)
            svc = NotificationDeliveryService(
                repository=SQLAlchemyNotificationDeliveryRepository(s, metrics=metrics),
                feature_flags=_flags(),
                provider_registry=make_stub_registry(stub),
                contact_reader=contacts_reader(default_contact(organization_id=org)),
                metrics=metrics,
            )
            nid = await seed_notification(delivery_engine, org=org)
            await svc.execute_due_notifications(1, "worker:nd5", lease_seconds=300, now=NOW)
            # Gauge mirror via the health builder over the same session.
            builder = NotificationDeliveryHealthBuilder(
                repository=SQLAlchemyNotificationDeliveryRepository(s, metrics=metrics),
                delivery_enabled=True,
                provider_registry=make_stub_registry(stub),
                clock=FrozenClock(NOW),
                metrics=metrics,
            )
            await builder.build()
        finally:
            await s.close()

        snap = metrics.snapshot()
        all_names = set(snap["counters"]) | set(snap["gauges"]) | set(snap["durations"])
        assert all_names <= (
            DELIVERY_COUNTER_NAMES | DELIVERY_DURATION_NAMES | DELIVERY_GAUGE_NAMES
        ), all_names
        joined = "|".join(sorted(all_names))
        assert str(org) not in joined and str(nid) not in joined
        assert "notification_id" not in joined and "organization_id" not in joined


# ---------------------------------------------------------------------------
# AST guard — the ND modules are registered in test_dispatch's tuple and
# their logger.* calls use ONLY %s positional args (same rule as S6/S7c).
# ---------------------------------------------------------------------------

#: Every ND module path that must be covered by the logging AST guard
#: (all exist — the walk is a no-op for modules that do not log yet).
ND_AUTOMATION_MODULES = (
    "backend/services/automation/notification_delivery_service.py",
    "backend/services/automation/notification_delivery_runtime.py",
    "backend/services/automation/notification_provider.py",
    "backend/services/automation/recipient_resolution.py",
    "backend/services/automation/template_registry.py",
    "backend/services/automation/notification_events.py",
    "backend/infrastructure/automation/notification_delivery_runtime.py",
    "backend/infrastructure/automation/notification_providers.py",
    "backend/infrastructure/automation/repositories/notification_delivery_repository.py",
    "backend/models/notification_delivery_attempt.py",
)

_LOG_METHODS = {"debug", "info", "warning", "warn", "error", "exception", "critical", "log"}


def _registered_automation_modules() -> set[str]:
    """String literals of test_dispatch's ``_AUTOMATION_MODULES`` tuple."""
    tree = ast.parse(
        Path("backend/tests/unit/automation/test_dispatch.py").read_text(encoding="utf-8")
    )
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "_AUTOMATION_MODULES" for t in node.targets
        ):
            if not isinstance(node.value, ast.Tuple):
                return set()
            return {
                c.value
                for c in node.value.elts
                if isinstance(c, ast.Constant) and isinstance(c.value, str)
            }
    return set()


def test_nd_modules_registered_in_ast_logging_guard():
    """Every ND module MUST be inside test_dispatch's ``_AUTOMATION_MODULES``
    so new ``logger.*`` calls in the delivery stack are guarded (S6 rule)."""
    registered = _registered_automation_modules()
    assert registered, "could not locate _AUTOMATION_MODULES in test_dispatch.py"
    for rel in ND_AUTOMATION_MODULES:
        assert rel in registered, f"{rel} missing from _AUTOMATION_MODULES"
        assert Path(rel).exists(), f"{rel} referenced but does not exist"


def test_nd_modules_logging_calls_never_use_keyword_args():
    """AST pin (mirror of test_dispatch): ``logging`` raises TypeError on
    unknown kwargs — every ``logger.<method>(...)`` call in the ND modules
    must pass the message and args positionally only (%s)."""
    offenders: list[str] = []
    for rel in ND_AUTOMATION_MODULES:
        tree = ast.parse(Path(rel).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if not isinstance(func, ast.Attribute):
                continue
            if not isinstance(func.value, ast.Name) or func.value.id != "logger":
                continue
            if func.attr not in _LOG_METHODS:
                continue
            if node.keywords:
                offenders.append(f"{rel}:{node.lineno}: logger.{func.attr}(**{node.keywords!r})")
    assert offenders == [], (
        "ND logging calls must use ONLY %s positional args:\n" + "\n".join(offenders)
    )
