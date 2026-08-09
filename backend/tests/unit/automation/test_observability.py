"""Automation observability tests (S6 part 3, plan §17) — metrics + health.

``AutomationMetrics`` (in-memory counters/durations/gauges, stdlib-only,
mirrors ``backend/accounting/metrics/collector.py``) and
``AutomationHealthBuilder`` (org-less aggregate snapshot, I28) are exercised
both directly and through the REAL S6/S8 stack (execution + recovery services
with the SQLAlchemy adapters), proving the metric hooks fire on committed
outcomes.

Coverage (S6 part 3 checklist):
- counters increment on real committed outcomes (claimed/started/succeeded/
  permanently_failed/dead_lettered/recovered)
- claim_conflict_total on a lost mark-running CAS
- durations recorded (execution_duration, claim_latency, retry_delay)
- health snapshot: flags + due count + stale claims + DLQ backlog + backlog age
- NO org / work ids as metric labels (high-cardinality rule, plan §11.2)
- health snapshot is an org-less aggregate (counts, never rows — I28)
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from sqlalchemy import event, insert, text, update
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.pool import NullPool, StaticPool

# ---------------------------------------------------------------------------
# SQLite dialect override for PG UUID columns (test harness only).
# ---------------------------------------------------------------------------


@compiles(PG_UUID, "sqlite")
def _pg_uuid_sqlite(type_, compiler, **kw):  # noqa: ARG001
    return "VARCHAR(36)"


from backend.database import Base  # noqa: E402
import backend.models  # noqa: E402,F401,F403 — register all models
from backend.models.automation_dead_letter import AutomationDeadLetter  # noqa: E402
from backend.models.automation_escalation import AutomationEscalation  # noqa: E402
from backend.models.automation_job_execution import AutomationJobExecution  # noqa: E402
from backend.models.automation_reminder import AutomationReminder  # noqa: E402
from backend.models.automation_schedule import AutomationSchedule  # noqa: E402
from backend.models.automation_task import AutomationTask  # noqa: E402
from backend.models.notification import Notification  # noqa: E402

from backend.infrastructure.automation import (  # noqa: E402
    SQLAlchemyNotificationRequestReader,
)
from backend.infrastructure.automation.adapters import (  # noqa: E402
    SQLAlchemyAutomationExecutionEventEmitter,
    SQLAlchemyTransaction,
)
from backend.infrastructure.automation.repositories.dead_letter_repository import (  # noqa: E402
    SQLAlchemyAutomationDeadLetterRepository,
)
from backend.infrastructure.automation.repositories.job_execution_repository import (  # noqa: E402
    SQLAlchemyAutomationJobExecutionRepository,
)
from backend.services.automation.domain.enums import ExecutionAttemptStatus  # noqa: E402
from backend.services.automation.domain.execution import (  # noqa: E402
    ExecutionOutcome,
    ExecutionOutcomeStatus,
    WorkType,
)
from backend.services.automation.domain.failure import FailureClassification  # noqa: E402
from backend.services.automation.execution_service import (  # noqa: E402
    AutomationExecutionService,
    ExecutionFeatureFlags,
    ExecutionRunStatus,
)
from backend.services.automation.observability import (  # noqa: E402
    NOTIFICATION_REQUEST_AGE,
    NOTIFICATION_REQUEST_FAILURES_TOTAL,
    NOTIFICATION_REQUESTS_CREATED_TOTAL,
    NOTIFICATION_REQUESTS_DEDUPLICATED_TOTAL,
    NOTIFICATION_REQUESTS_PENDING,
    AutomationHealthBuilder,
    AutomationHealthSnapshot,
    AutomationMetrics,
    NotificationHealthBuilder,
    NotificationHealthSnapshot,
)
from backend.services.automation.ports import AuditEntry  # noqa: E402
from backend.services.automation.recovery_service import (  # noqa: E402
    AutomationRecoveryService,
    RecoveryFeatureFlags,
)
from backend.services.automation.repositories import (  # noqa: E402
    DeadLetterRecord,
    JobExecutionRecord,
)

AUTOMATION_TABLES = [
    AutomationTask.__table__,
    AutomationReminder.__table__,
    AutomationEscalation.__table__,
    AutomationJobExecution.__table__,
    AutomationDeadLetter.__table__,
    AutomationSchedule.__table__,
]

OUTBOX_DDL = """
CREATE TABLE event_outbox (
    id              VARCHAR(36) NOT NULL UNIQUE,
    event_type      VARCHAR(100) NOT NULL,
    aggregate_type  VARCHAR(50) NOT NULL,
    aggregate_id    VARCHAR(255) NOT NULL,
    payload         TEXT NOT NULL,
    metadata        TEXT NOT NULL,
    created_at      DATETIME,
    published_at    DATETIME,
    attempts        INTEGER NOT NULL DEFAULT 0,
    last_error      TEXT,
    status          VARCHAR(20) NOT NULL DEFAULT 'pending'
)
"""

#: The bounded metric-name inventory (plan §17.2) — the ONLY names the
#: aggregator may hold (no org/work dimensions, plan §11.2). S7c adds the
#: notification-request names (recorded by the production gateway + health
#: builder).
COUNTER_NAMES = {
    "claimed_total",
    "started_total",
    "succeeded_total",
    "retryable_failed_total",
    "permanently_failed_total",
    "recovered_total",
    "dead_lettered_total",
    "claim_conflict_total",
    NOTIFICATION_REQUESTS_CREATED_TOTAL,
    NOTIFICATION_REQUESTS_DEDUPLICATED_TOTAL,
    NOTIFICATION_REQUEST_FAILURES_TOTAL,
}
DURATION_NAMES = {"claim_latency", "execution_duration", "retry_delay"}
GAUGE_NAMES = {
    "execution_due_count",
    "stale_claim_count",
    "dead_letter_backlog",
    "backlog_age",
    NOTIFICATION_REQUESTS_PENDING,
    NOTIFICATION_REQUEST_AGE,
}


def utc(iso: str) -> datetime:
    return datetime.fromisoformat(iso).astimezone(timezone.utc)


NOW = utc("2026-08-05T12:00:00Z")
WORKER = "worker:automation-execution"


class FrozenClock:
    def __init__(self, now: datetime) -> None:
        self._now = now

    def now(self) -> datetime:
        return self._now


class _RecordingAudit:
    def __init__(self) -> None:
        self.entries: list[AuditEntry] = []

    async def write(self, entry: AuditEntry) -> None:
        self.entries.append(entry)


class _OutcomeHandler:
    """Returns a preset outcome (success or permanent failure)."""

    def __init__(self, outcome: ExecutionOutcome) -> None:
        self.outcome = outcome

    async def execute(self, work, context):  # noqa: ARG002
        return self.outcome


@pytest_asyncio.fixture
async def obs_engine(tmp_path):
    automation_db = tmp_path / "automation_obs.db"
    eng = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/obs_main.db", poolclass=NullPool)

    @event.listens_for(eng.sync_engine, "connect")
    def _attach_automation(dbapi_conn, _record):  # noqa: ARG001
        dbapi_conn.execute(f"ATTACH DATABASE '{automation_db}' AS automation")

    async with eng.begin() as conn:
        await conn.run_sync(lambda c: Base.metadata.create_all(c, tables=AUTOMATION_TABLES))
        await conn.execute(text(OUTBOX_DDL))
    yield eng
    await eng.dispose()


async def new_session(eng) -> AsyncSession:
    return AsyncSession(bind=eng, expire_on_commit=False)


async def seed_execution(eng, record: JobExecutionRecord) -> JobExecutionRecord:
    s = await new_session(eng)
    repo = SQLAlchemyAutomationJobExecutionRepository(s)
    created = await repo.create(record)
    await s.commit()
    await s.close()
    return created


async def claim_one(eng, *, job_key: str, org: UUID | None, attempt: int = 1):
    """Create a due PENDING attempt and durably claim it (returns the descriptor)."""
    s = await new_session(eng)
    repo = SQLAlchemyAutomationJobExecutionRepository(s)
    await repo.create(
        JobExecutionRecord(
            job_key=job_key, attempt=attempt, job_type="reminder_trigger",
            organization_id=org, work_id="w-1", status="PENDING",
            next_attempt_at=NOW - timedelta(minutes=5),
        )
    )
    claims = await repo.claim_due_work(10, WORKER, lease_seconds=300, now=NOW)
    await s.close()
    assert len(claims) == 1
    return claims[0]


async def seed_due_job(eng, *, job_key: str, org: UUID | None, attempt: int = 1) -> None:
    """Create a due PENDING attempt (committed) and leave it UNCLAIMED.

    The claim is granted through ``ExecutionService.claim_due`` (not the repo
    primitive directly) so the ``claimed_total`` metric hook fires — the
    service is the only place that records it (execution_service.claim_due).
    """
    s = await new_session(eng)
    repo = SQLAlchemyAutomationJobExecutionRepository(s)
    await repo.create(
        JobExecutionRecord(
            job_key=job_key, attempt=attempt, job_type="reminder_trigger",
            organization_id=org, work_id="w-1", status="PENDING",
            next_attempt_at=NOW - timedelta(minutes=5),
        )
    )
    await s.commit()
    await s.close()


def build_observability_stack(
    eng,
    *,
    metrics: AutomationMetrics,
    claiming_enabled: bool = False,
    execution_enabled: bool = False,
    recovery_enabled: bool = False,
):
    """One stack: execution + recovery services sharing ONE metrics instance."""
    session = AsyncSession(bind=eng, expire_on_commit=False)
    tx = SQLAlchemyTransaction(session)
    emitter = SQLAlchemyAutomationExecutionEventEmitter(session)
    audit = _RecordingAudit()
    clock = FrozenClock(NOW)
    exec_repo = SQLAlchemyAutomationJobExecutionRepository(session)
    dlq_repo = SQLAlchemyAutomationDeadLetterRepository(session)

    recovery = AutomationRecoveryService(
        dead_letter_repository=dlq_repo,
        execution_repository=exec_repo,
        transaction=tx,
        event_emitter=emitter,
        audit_writer=audit,
        clock=clock,
        worker_id="worker:automation-recovery",
        metrics=metrics,
        feature_flags=RecoveryFeatureFlags(recovery_enabled=recovery_enabled),
    )
    execution = AutomationExecutionService(
        execution_repository=exec_repo,
        transaction=tx,
        event_emitter=emitter,
        audit_writer=audit,
        clock=clock,
        worker_id=WORKER,
        dead_letter_writer=recovery,
        feature_flags=ExecutionFeatureFlags(
            execution_enabled=execution_enabled, claiming_enabled=claiming_enabled
        ),
        metrics=metrics,
    )
    health = AutomationHealthBuilder(
        execution_repository=exec_repo,
        dead_letter_repository=dlq_repo,
        claiming_enabled=claiming_enabled,
        execution_enabled=execution_enabled,
        recovery_enabled=recovery_enabled,
        clock=clock,
        metrics=metrics,
    )
    return session, execution, recovery, health


async def expire_claim(eng, execution_id: UUID) -> None:
    s = await new_session(eng)
    await s.execute(
        update(AutomationJobExecution)
        .where(AutomationJobExecution.id == execution_id)
        .values(claim_expires_at=NOW - timedelta(minutes=1))
    )
    await s.commit()
    await s.close()


# ===========================================================================
# Metrics
# ===========================================================================


class TestAutomationMetrics:
    def test_increment_record_duration_set_gauge_and_snapshot(self) -> None:
        m = AutomationMetrics()
        m.increment("claimed_total", 2)
        m.increment("started_total")
        m.record_duration("execution_duration", 1.5)
        m.record_duration("execution_duration", 2.5)
        m.set_gauge("dead_letter_backlog", 3.0)

        assert m.counter("claimed_total") == 2
        assert m.counter("started_total") == 1
        assert m.counter("never_seen") == 0
        stats = m.duration_stats("execution_duration")
        assert stats == {"count": 2, "avg": 2.0, "min": 1.5, "max": 2.5}
        assert m.duration_stats("missing") == {"count": 0, "avg": 0.0, "min": 0.0, "max": 0.0}
        assert m.gauge("dead_letter_backlog") == 3.0
        snap = m.snapshot()
        assert snap["counters"]["claimed_total"] == 2
        assert snap["durations"]["execution_duration"]["count"] == 2

    @pytest.mark.asyncio
    async def test_full_stack_counters_increment_on_committed_outcomes(self, obs_engine):
        """claimed/started/succeeded increment on a success; permanently_failed +
        dead_lettered on a poison; recovered on recovery — all through the REAL
        services, so only committed outcomes count."""
        metrics = AutomationMetrics()
        session, execution, recovery, _ = build_observability_stack(
            obs_engine, metrics=metrics,
            claiming_enabled=True, execution_enabled=True, recovery_enabled=True,
        )
        try:
            # Success path.
            org = uuid4()
            await seed_due_job(obs_engine, job_key=f"sla:breach:{uuid4()}", org=org)
            [success_claim] = await execution.claim_due(1, lease_seconds=300, now=NOW)
            execution._handler_instances = {
                WorkType.REMINDER_TRIGGER: _OutcomeHandler(ExecutionOutcome.succeeded())
            }
            result = await execution.execute_claimed_work(success_claim)
            assert result.status == ExecutionRunStatus.SUCCEEDED

            # Poison path (permanent failure → DLQ).
            await seed_due_job(obs_engine, job_key=f"sla:breach:{uuid4()}", org=org)
            [poison_claim] = await execution.claim_due(1, lease_seconds=300, now=NOW)
            execution._handler_instances = {
                WorkType.REMINDER_TRIGGER: _OutcomeHandler(
                    ExecutionOutcome.failure(
                        FailureClassification.UNKNOWN, error_code="POISON",
                        error_summary="bad", error_type="PoisonError",
                    )
                )
            }
            result = await execution.execute_claimed_work(poison_claim)
            assert result.status == ExecutionRunStatus.PERMANENTLY_FAILED

            # Recovery path: expire the claim of a fresh job, then recover.
            await seed_due_job(obs_engine, job_key=f"sla:breach:{uuid4()}", org=org)
            [orphan] = await execution.claim_due(1, lease_seconds=300, now=NOW)
            await expire_claim(obs_engine, orphan.execution_id)
            rec = await recovery.recover_expired_claims(10, now=NOW)
            assert rec.recovered == 1

            assert metrics.counter("claimed_total") == 3
            assert metrics.counter("started_total") == 2
            assert metrics.counter("succeeded_total") == 1
            assert metrics.counter("permanently_failed_total") == 1
            assert metrics.counter("dead_lettered_total") == 1
            assert metrics.counter("recovered_total") == 1
            assert metrics.counter("claim_conflict_total") == 0
        finally:
            await session.close()

    @pytest.mark.asyncio
    async def test_claim_conflict_counter_on_lost_mark_running_cas(self, obs_engine):
        """A claim receipt whose row already left CLAIMED (same token, RUNNING —
        another executor) → CONFLICT + claim_conflict_total increments."""
        metrics = AutomationMetrics()
        session, execution, _, _ = build_observability_stack(
            obs_engine, metrics=metrics,
            claiming_enabled=True, execution_enabled=True,
        )
        try:
            claim = await claim_one(obs_engine, job_key=f"sla:breach:{uuid4()}", org=uuid4())
            execution._handler_instances = {
                WorkType.REMINDER_TRIGGER: _OutcomeHandler(ExecutionOutcome.succeeded())
            }
            first = await execution.execute_claimed_work(claim)
            assert first.status == ExecutionRunStatus.SUCCEEDED
            # Row is now SUCCEEDED; same token → idempotent success, NOT conflict.
            again = await execution.execute_claimed_work(claim)
            assert again.status == ExecutionRunStatus.NO_OP_IDEMPOTENT_SUCCESS
            assert metrics.counter("claim_conflict_total") == 0
            assert metrics.counter("succeeded_total") == 2  # incl. the no-op

            # Foreign token → conflict.
            from dataclasses import replace

            foreign = replace(claim, claim_token="someone-elses-token")
            conflict = await execution.execute_claimed_work(foreign)
            assert conflict.status == ExecutionRunStatus.CONFLICT
            assert metrics.counter("claim_conflict_total") == 1
        finally:
            await session.close()

    @pytest.mark.asyncio
    async def test_durations_recorded(self, obs_engine):
        """execution_duration + claim_latency on every ack; retry_delay on recovery."""
        metrics = AutomationMetrics()
        session, execution, recovery, _ = build_observability_stack(
            obs_engine, metrics=metrics,
            claiming_enabled=True, execution_enabled=True, recovery_enabled=True,
        )
        try:
            org = uuid4()
            claim = await claim_one(obs_engine, job_key=f"sla:breach:{uuid4()}", org=org)
            execution._handler_instances = {
                WorkType.REMINDER_TRIGGER: _OutcomeHandler(ExecutionOutcome.succeeded())
            }
            await execution.execute_claimed_work(claim)

            orphan = await claim_one(obs_engine, job_key=f"sla:breach:{uuid4()}", org=org)
            await expire_claim(obs_engine, orphan.execution_id)
            await recovery.recover_expired_claims(10, now=NOW)

            assert metrics.duration_stats("execution_duration")["count"] >= 1
            assert metrics.duration_stats("claim_latency")["count"] >= 1
            retry = metrics.duration_stats("retry_delay")
            assert retry["count"] == 1
            assert retry["min"] == 60.0  # R1 backoff attempt 1 (no jitter)
        finally:
            await session.close()

    @pytest.mark.asyncio
    async def test_no_org_or_work_labels(self, obs_engine):
        """High-cardinality rule (plan §11.2): after a full-stack run every
        metric name is from the bounded inventory — NO org/work ids anywhere."""
        metrics = AutomationMetrics()
        session, execution, recovery, health = build_observability_stack(
            obs_engine, metrics=metrics,
            claiming_enabled=True, execution_enabled=True, recovery_enabled=True,
        )
        try:
            org = uuid4()
            claim = await claim_one(obs_engine, job_key=f"sla:breach:{uuid4()}", org=org)
            execution._handler_instances = {
                WorkType.REMINDER_TRIGGER: _OutcomeHandler(
                    ExecutionOutcome.failure(
                        FailureClassification.UNKNOWN, error_code="POISON",
                        error_summary="bad", error_type="PoisonError",
                    )
                )
            }
            await execution.execute_claimed_work(claim)
            orphan = await claim_one(obs_engine, job_key=f"sla:breach:{uuid4()}", org=org)
            await expire_claim(obs_engine, orphan.execution_id)
            await recovery.recover_expired_claims(10, now=NOW)
            await health.build()

            snap = metrics.snapshot()
            all_names = (
                set(snap["counters"]) | set(snap["gauges"]) | set(snap["durations"])
            )
            assert all_names <= (COUNTER_NAMES | DURATION_NAMES | GAUGE_NAMES), all_names
            # No label dimension embeds an org/work identifier.
            joined = "|".join(sorted(all_names))
            assert str(org) not in joined and "w-1" not in joined
        finally:
            await session.close()


# ===========================================================================
# Health snapshot
# ===========================================================================


class TestAutomationHealthBuilder:
    @pytest.mark.asyncio
    async def test_health_snapshot_counts_and_flags(self, obs_engine):
        """Snapshot = flags + due count + stale claims + DLQ backlog + backlog age."""
        metrics = AutomationMetrics()
        session, _, _, health = build_observability_stack(
            obs_engine, metrics=metrics,
            claiming_enabled=True, execution_enabled=True, recovery_enabled=True,
        )
        try:
            # 2 claimable due PENDING rows (1 org, 1 system).
            await seed_execution(
                obs_engine,
                JobExecutionRecord(
                    job_key=f"sla:breach:{uuid4()}", attempt=1, job_type="SLA_BREACH",
                    organization_id=uuid4(), work_id="w-1", status="PENDING",
                    next_attempt_at=NOW - timedelta(minutes=10),
                ),
            )
            await seed_execution(
                obs_engine,
                JobExecutionRecord(
                    job_key=f"sla:breach:{uuid4()}", attempt=1, job_type="SLA_BREACH",
                    organization_id=None, work_id="w-2", status="PENDING",
                    next_attempt_at=NOW - timedelta(minutes=5),
                ),
            )
            # 1 expired CLAIMED lease (stale).
            stale = await seed_execution(
                obs_engine,
                JobExecutionRecord(
                    job_key=f"sla:breach:{uuid4()}", attempt=1, job_type="SLA_BREACH",
                    organization_id=uuid4(), work_id="w-3", status="CLAIMED",
                    claimed_by="worker:dead", claim_token="t",
                    claimed_at=NOW - timedelta(minutes=30),
                    claim_expires_at=NOW - timedelta(minutes=1),
                    next_attempt_at=NOW - timedelta(minutes=30),
                ),
            )
            # 1 PENDING_REVIEW DLQ row.
            s = await new_session(obs_engine)
            dlq_repo = SQLAlchemyAutomationDeadLetterRepository(s)
            await dlq_repo.create(
                DeadLetterRecord(
                    job_key=f"dlq:{uuid4()}", job_type="SLA_BREACH", status="PENDING_REVIEW"
                )
            )
            await s.commit()
            await s.close()

            snap = await health.build()

            assert isinstance(snap, AutomationHealthSnapshot)
            assert snap.claiming_enabled is True
            assert snap.execution_enabled is True
            assert snap.recovery_enabled is True
            assert snap.execution_due_count == 2
            assert snap.stale_claim_count == 1
            assert snap.dead_letter_backlog == 1
            assert snap.oldest_due_work_age_seconds == 10 * 60  # oldest due: 10 min ago

            # Gauges mirrored for the alert source (freeze R6).
            assert metrics.gauge("execution_due_count") == 2.0
            assert metrics.gauge("stale_claim_count") == 1.0
            assert metrics.gauge("dead_letter_backlog") == 1.0
            assert metrics.gauge("backlog_age") == 10 * 60
            assert stale.id is not None
        finally:
            await session.close()

    @pytest.mark.asyncio
    async def test_health_snapshot_org_less_and_empty_queue(self, obs_engine):
        """Snapshot carries counts only (I28 — no org/work rows leak out) and
        backlog_age is None when the due queue is empty."""
        metrics = AutomationMetrics()
        session, _, _, health = build_observability_stack(
            obs_engine, metrics=metrics, recovery_enabled=True,
        )
        try:
            snap = await health.build()
            assert snap.execution_due_count == 0
            assert snap.stale_claim_count == 0
            assert snap.dead_letter_backlog == 0
            assert snap.oldest_due_work_age_seconds is None
            # The snapshot dataclass has NO org/work field by construction.
            assert not hasattr(snap, "organization_id")
            assert not hasattr(snap, "work_id")
        finally:
            await session.close()


# ===========================================================================
# Notification-request health (S7c) — pending gauge + snapshot (org-less, I28)
# ===========================================================================


@pytest_asyncio.fixture
async def notif_engine():
    eng = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    async with eng.begin() as conn:
        await conn.run_sync(
            lambda c: Base.metadata.create_all(c, tables=[Notification.__table__])
        )
    yield eng
    await eng.dispose()


@pytest_asyncio.fixture
async def notif_session(notif_engine):
    async with notif_engine.connect() as conn:
        tx = await conn.begin()
        s = AsyncSession(bind=conn, expire_on_commit=False)
        yield s
        await tx.rollback()
        await s.close()


async def _seed_notification(
    session,
    *,
    org: UUID,
    dedup_key: str,
    requested_at: datetime,
    status: str = "pending",
) -> None:
    await session.execute(
        insert(Notification).values(
            id=uuid4(),
            notification_type="reminder.sla_warning",
            organization_id=org,
            user_id=uuid4(),
            title="t",
            body=None,
            payload=None,
            status=status,
            dedup_key=dedup_key,
            requested_at=requested_at,
        )
    )


def build_notification_health(
    session,
    *,
    metrics: AutomationMetrics,
    requests_enabled: bool = False,
    now: datetime = NOW,
):
    return NotificationHealthBuilder(
        notification_reader=SQLAlchemyNotificationRequestReader(session),
        requests_enabled=requests_enabled,
        clock=FrozenClock(now),
        metrics=metrics,
    )


class TestNotificationHealthBuilder:
    @pytest.mark.asyncio
    async def test_pending_gauge_reflects_state(self, notif_session):
        """Two pending requests → gauge 2; delivered rows do not count
        (status is the discriminator — the delivery backlog)."""
        metrics = AutomationMetrics()
        await _seed_notification(
            notif_session, org=uuid4(), dedup_key=f"a:{uuid4()}",
            requested_at=NOW - timedelta(hours=2),
        )
        await _seed_notification(
            notif_session, org=uuid4(), dedup_key=f"b:{uuid4()}",
            requested_at=NOW - timedelta(hours=1),
        )
        await _seed_notification(
            notif_session, org=uuid4(), dedup_key=f"c:{uuid4()}",
            requested_at=NOW - timedelta(hours=3), status="delivered",
        )
        builder = build_notification_health(notif_session, metrics=metrics, requests_enabled=True)
        snap = await builder.build()
        assert snap.pending_count == 2
        assert metrics.gauge(NOTIFICATION_REQUESTS_PENDING) == 2.0

    @pytest.mark.asyncio
    async def test_health_snapshot_flag_pending_age(self, notif_session):
        """Snapshot = S7 flag + pending count + oldest request age; the age
        gauge mirrors the oldest pending row (freeze R6 alert source)."""
        metrics = AutomationMetrics()
        await _seed_notification(
            notif_session, org=uuid4(), dedup_key=f"old:{uuid4()}",
            requested_at=NOW - timedelta(minutes=30),
        )
        await _seed_notification(
            notif_session, org=uuid4(), dedup_key=f"new:{uuid4()}",
            requested_at=NOW - timedelta(minutes=5),
        )
        builder = build_notification_health(notif_session, metrics=metrics, requests_enabled=False)
        snap = await builder.build()
        assert isinstance(snap, NotificationHealthSnapshot)
        assert snap.requests_enabled is False  # the S7 feature flag, reported as-is
        assert snap.pending_count == 2
        assert snap.oldest_request_age_seconds == 30 * 60
        assert metrics.gauge(NOTIFICATION_REQUESTS_PENDING) == 2.0
        assert metrics.gauge(NOTIFICATION_REQUEST_AGE) == 30 * 60
        # Org-less by construction (I28).
        assert not hasattr(snap, "organization_id")

    @pytest.mark.asyncio
    async def test_empty_queue_age_none(self, notif_session):
        """Empty pending queue → count 0, age None, gauge 0 (age never set)."""
        metrics = AutomationMetrics()
        builder = build_notification_health(notif_session, metrics=metrics, requests_enabled=True)
        snap = await builder.build()
        assert snap.requests_enabled is True
        assert snap.pending_count == 0
        assert snap.oldest_request_age_seconds is None
        assert metrics.gauge(NOTIFICATION_REQUESTS_PENDING) == 0.0
        assert metrics.gauge(NOTIFICATION_REQUEST_AGE) == 0.0
