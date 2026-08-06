"""AutomationRecoveryService tests (S6 part 3, plan §7.3/§8) — recovery + DLQ.

Runs on FILE-BACKED SQLite (aiosqlite + NullPool + ATTACH 'automation' via a
connect listener — same harness as test_execution_claiming.py): every session
gets a fresh connection, so the recovery service's per-row COMMIT is real and
visible to other sessions — exactly what the two-worker disjointness proof and
the full-stack DLQ tests need. SQLite has no ``FOR UPDATE SKIP LOCKED``
(SQLAlchemy omits it); the per-row CAS in ``recover_claim`` is the portable
protection, and the committed-state assertions below prove the same property
SKIP LOCKED guarantees on PostgreSQL (documented deviation, as in part 1).

Coverage (S6 part 3 checklist):

Recovery:
- expired claim recovered → attempt+1 scheduled (R1 backoff, retry_at = now+60s)
- two recovery workers never recover the same row (committed-state disjointness)
- a success ack that lands between scan and recover WINS the CAS → skipped
- crash after claim (CLAIMED, lease expired) → recovered
- crash after running (RUNNING, lease expired) → recovered (recovered_from=RUNNING)
- retry count increments (attempt+1 row; history row never re-claimable)
- recovery exhaustion (attempt == max) → ABANDONED + DLQ row, same tx
- repeated recovery idempotent (no duplicate attempt rows / DLQ rows)
- recovery disabled (automation.recovery OFF) mutates nothing

DLQ (real AutomationRecoveryService as the execution service's DeadLetterWriter):
- poison ack → PERMANENTLY_FAILED + dead letter atomically (same tx)
- retry exhaustion → dead letter
- duplicate permanent ack idempotent (UNIQUE(job_key)) — one DLQ row
- org preserved (O6); system/tenant DLQ rows on separate scope paths
- atomicity: emitter failure rolls back BOTH the execution transition and the
  DLQ row (execution path and recovery-abandon path)
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from sqlalchemy import event, text, update
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.pool import NullPool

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
from backend.services.automation.contracts import (  # noqa: E402
    EVENT_DEAD_LETTER_CREATED,
    EVENT_EXECUTION_RECOVERED,
)
from backend.services.automation.domain.enums import ExecutionAttemptStatus  # noqa: E402
from backend.services.automation.domain.execution import (  # noqa: E402
    ExecutionOutcome,
    ExecutionOutcomeStatus,
    WorkType,
)
from backend.services.automation.domain.failure import (  # noqa: E402
    FailureClassification,
)
from backend.services.automation.domain.primitives import IdempotencyKey  # noqa: E402
from backend.services.automation.execution_service import (  # noqa: E402
    AutomationExecutionService,
    ExecutionFeatureFlags,
    ExecutionRunStatus,
)
from backend.services.automation.observability import AutomationMetrics  # noqa: E402
from backend.services.automation.ports import AuditEntry  # noqa: E402
from backend.services.automation.recovery_service import (  # noqa: E402
    AutomationRecoveryService,
    RecoveryFeatureFlags,
    RecoveryResult,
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


def utc(iso: str) -> datetime:
    return datetime.fromisoformat(iso).astimezone(timezone.utc)


NOW = utc("2026-08-05T12:00:00Z")
WORKER = "worker:automation-execution"
#: Default R1 backoff: attempt 1 → 60 s, attempt 2 → 300 s (no jitter).
RETRY_AFTER_ATTEMPT_1 = timedelta(seconds=60)
RETRY_AFTER_ATTEMPT_2 = timedelta(seconds=300)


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


class _FailingEmitter:
    """ExecutionEventEmitter fake that raises on a chosen emission kind."""

    def __init__(self, raise_on: str) -> None:
        self.raise_on = raise_on
        self.events: list[tuple[str, object]] = []

    async def _maybe_fail(self, kind: str) -> None:
        if kind == self.raise_on:
            raise RuntimeError(f"simulated emit failure: {kind}")

    async def emit_started(self, event, *, causation_id=None, event_id=None):
        await self._maybe_fail("started")
        self.events.append(("started", event))

    async def emit_succeeded(self, event, *, causation_id=None, event_id=None):
        await self._maybe_fail("succeeded")
        self.events.append(("succeeded", event))

    async def emit_retry_scheduled(self, event, *, causation_id=None, event_id=None):
        await self._maybe_fail("retry_scheduled")
        self.events.append(("retry_scheduled", event))

    async def emit_permanently_failed(self, event, *, causation_id=None, event_id=None):
        await self._maybe_fail("permanently_failed")
        self.events.append(("permanently_failed", event))

    async def emit_recovered(self, event, *, causation_id=None, event_id=None):
        await self._maybe_fail("recovered")
        self.events.append(("recovered", event))

    async def emit_dead_letter_created(self, event, *, causation_id=None, event_id=None):
        await self._maybe_fail("dead_letter_created")
        self.events.append(("dead_letter_created", event))


class _PoisonHandler:
    """Handler that always fails permanently (UNKNOWN = poison, R2)."""

    async def execute(self, work, context):  # noqa: ARG002
        return ExecutionOutcome.failure(
            FailureClassification.UNKNOWN,
            error_code="POISON",
            error_summary="poisoned payload",
            error_type="PoisonError",
        )


class _RetryableHandler:
    """Handler that fails with a retryable classification (transient db)."""

    async def execute(self, work, context):  # noqa: ARG002
        return ExecutionOutcome.failure(
            FailureClassification.TRANSIENT_DATABASE,
            error_code="DB_DOWN",
            error_summary="db down",
            error_type="OperationalError",
        )


# ---------------------------------------------------------------------------
# File-backed multi-connection engine (real COMMIT semantics)
# ---------------------------------------------------------------------------


@pytest_asyncio.fixture
async def rec_engine(tmp_path):
    automation_db = tmp_path / "automation_recovery.db"
    eng = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path}/recovery_main.db", poolclass=NullPool
    )

    @event.listens_for(eng.sync_engine, "connect")
    def _attach_automation(dbapi_conn, _record):  # noqa: ARG001
        dbapi_conn.execute(f"ATTACH DATABASE '{automation_db}' AS automation")

    async with eng.begin() as conn:
        await conn.run_sync(lambda c: Base.metadata.create_all(c, tables=AUTOMATION_TABLES))
        await conn.execute(text(OUTBOX_DDL))
    yield eng
    await eng.dispose()


async def new_session(eng) -> AsyncSession:
    """Fresh session bound to the ENGINE (NullPool ⇒ new connection per session)."""
    return AsyncSession(bind=eng, expire_on_commit=False)


async def seed(eng, records: list[JobExecutionRecord]) -> list[JobExecutionRecord]:
    """Insert seed rows, COMMIT, and return the created records (with ids)."""
    s = await new_session(eng)
    repo = SQLAlchemyAutomationJobExecutionRepository(s)
    created = []
    for rec in records:
        created.append(await repo.create(rec))
    await s.commit()
    await s.close()
    return created


async def force_update(eng, row_id: UUID, **values) -> None:
    """Direct state change on a fresh connection (simulates ack/recovery races)."""
    s = await new_session(eng)
    await s.execute(
        update(AutomationJobExecution)
        .where(AutomationJobExecution.id == row_id)
        .values(**values)
    )
    await s.commit()
    await s.close()


async def get_record(eng, org: UUID | None, row_id: UUID) -> JobExecutionRecord | None:
    s = await new_session(eng)
    try:
        repo = SQLAlchemyAutomationJobExecutionRepository(s)
        return await (repo.get(org, row_id) if org is not None else repo.get_system(row_id))
    finally:
        await s.close()


async def dlq_rows(eng) -> list[DeadLetterRecord]:
    """ALL dead-letter rows (scope-agnostic read for assertions)."""
    s = await new_session(eng)
    try:
        repo = SQLAlchemyAutomationDeadLetterRepository(s)
        result = []
        page = await repo.list_system(limit=200)
        result.extend(page.items)
        # Tenant rows via a synthetic org list is impossible (unknown orgs) —
        # read the table directly instead (test-only).
        from sqlalchemy import select

        res = await s.execute(select(AutomationDeadLetter).order_by(AutomationDeadLetter.created_at))
        return [repo._to_record(r) for r in res.scalars().all()]
    finally:
        await s.close()


async def outbox_events(eng) -> list[dict]:
    s = await new_session(eng)
    try:
        res = await s.execute(
            text("SELECT event_type, aggregate_id FROM event_outbox ORDER BY event_type")
        )
        return [dict(r._mapping) for r in res.all()]
    finally:
        await s.close()


def make_expired_claim(
    *,
    job_key: str | None = None,
    attempt: int = 1,
    status: str = ExecutionAttemptStatus.CLAIMED.value,
    org: UUID | None = None,
    job_type: str = "SLA_BREACH",
    work_id: str | None = None,
) -> JobExecutionRecord:
    """A CLAIMED/RUNNING row whose lease expired BEFORE ``NOW`` (recoverable)."""
    return JobExecutionRecord(
        job_key=job_key or f"sla:breach:{uuid4()}",
        attempt=attempt,
        job_type=job_type,
        organization_id=org,
        work_id=work_id or f"w-{uuid4()}",
        status=status,
        started_at=NOW - timedelta(minutes=10) if status == ExecutionAttemptStatus.RUNNING.value else None,
        next_attempt_at=NOW - timedelta(minutes=5),
        claimed_by="worker:dead-executor",
        claimed_at=NOW - timedelta(minutes=10),
        claim_expires_at=NOW - timedelta(minutes=1),  # expired
        claim_token="stale-token",
    )


@dataclass
class RecoveryStack:
    engine: object
    session: AsyncSession
    recovery: AutomationRecoveryService
    execution: AutomationExecutionService
    metrics: AutomationMetrics
    audit: _RecordingAudit
    clock: FrozenClock


def build_recovery_service(
    session: AsyncSession,
    *,
    clock: FrozenClock,
    audit: _RecordingAudit,
    metrics: AutomationMetrics,
    emitter=None,
    recovery_enabled: bool = True,
    worker_id: str = "worker:automation-recovery",
) -> AutomationRecoveryService:
    tx = SQLAlchemyTransaction(session)
    emitter = emitter or SQLAlchemyAutomationExecutionEventEmitter(session)
    return AutomationRecoveryService(
        dead_letter_repository=SQLAlchemyAutomationDeadLetterRepository(session),
        execution_repository=SQLAlchemyAutomationJobExecutionRepository(session),
        transaction=tx,
        event_emitter=emitter,
        audit_writer=audit,
        clock=clock,
        worker_id=worker_id,
        metrics=metrics,
        feature_flags=RecoveryFeatureFlags(recovery_enabled=recovery_enabled),
    )


def build_execution_service(
    session: AsyncSession,
    *,
    clock: FrozenClock,
    audit: _RecordingAudit,
    metrics: AutomationMetrics,
    dead_letter_writer,
    handler,
    worker_id: str = WORKER,
) -> AutomationExecutionService:
    return AutomationExecutionService(
        execution_repository=SQLAlchemyAutomationJobExecutionRepository(session),
        transaction=SQLAlchemyTransaction(session),
        event_emitter=SQLAlchemyAutomationExecutionEventEmitter(session),
        audit_writer=audit,
        clock=clock,
        worker_id=worker_id,
        handler_instances={WorkType.REMINDER_TRIGGER: handler},
        dead_letter_writer=dead_letter_writer,
        feature_flags=ExecutionFeatureFlags(execution_enabled=True),
        metrics=metrics,
    )


@pytest_asyncio.fixture
async def stack(rec_engine) -> RecoveryStack:
    session = await new_session(rec_engine)
    clock = FrozenClock(NOW)
    audit = _RecordingAudit()
    metrics = AutomationMetrics()
    recovery = build_recovery_service(
        session, clock=clock, audit=audit, metrics=metrics, worker_id="worker:automation-recovery"
    )
    execution = build_execution_service(
        session,
        clock=clock,
        audit=audit,
        metrics=metrics,
        dead_letter_writer=recovery,
        handler=_PoisonHandler(),
    )
    yield RecoveryStack(
        engine=rec_engine,
        session=session,
        recovery=recovery,
        execution=execution,
        metrics=metrics,
        audit=audit,
        clock=clock,
    )
    await session.close()


# ===========================================================================
# Recovery
# ===========================================================================


class TestRecoverExpiredClaims:
    @pytest.mark.asyncio
    async def test_expired_claim_recovered_to_retry(self, rec_engine, stack):
        """CLAIMED + expired lease → history RETRYABLE_FAILED + attempt+1 PENDING
        (retry_at = now + R1 backoff), execution.recovered + audit, same tx."""
        org = uuid4()
        [row] = await seed(rec_engine, [make_expired_claim(org=org)])

        result = await stack.recovery.recover_expired_claims(10, now=NOW)

        assert result == RecoveryResult(scanned=1, recovered=1)
        history = await get_record(rec_engine, org, row.id)
        assert history.status == ExecutionAttemptStatus.RETRYABLE_FAILED.value
        assert history.next_attempt_at is None  # history row — never re-claimable
        assert history.claim_token is None and history.claimed_by is None
        assert history.claim_expires_at is None
        assert history.error_type == "CLAIM_EXPIRED"
        assert "expired claim recovered" in history.error_message

        # attempt+1 PENDING row scheduled with R1 backoff (attempt 1 → 60 s).
        s = await new_session(rec_engine)
        repo = SQLAlchemyAutomationJobExecutionRepository(s)
        retry = await repo.get_by_key_attempt(row.job_key, 2)
        await s.close()
        assert retry is not None
        assert retry.status == ExecutionAttemptStatus.PENDING.value
        assert retry.next_attempt_at == NOW + RETRY_AFTER_ATTEMPT_1
        assert retry.organization_id == org

        # execution.recovered emitted + audited; dead_letter NOT created.
        events = await outbox_events(rec_engine)
        assert [e["event_type"] for e in events] == [EVENT_EXECUTION_RECOVERED]
        assert any(e.event_name == EVENT_EXECUTION_RECOVERED for e in stack.audit.entries)
        assert await dlq_rows(rec_engine) == []

    @pytest.mark.asyncio
    async def test_two_recovery_workers_never_recover_same_row(self, rec_engine, stack):
        """Worker B's scan (fresh connection, committed state) sees no expired row —
        the row is recovered exactly once, one attempt+1 row (SKIP LOCKED
        semantics proven via committed state + CAS on SQLite)."""
        org = uuid4()
        [row] = await seed(rec_engine, [make_expired_claim(org=org)])

        result_a = await stack.recovery.recover_expired_claims(10, now=NOW)
        assert result_a.recovered == 1

        # Worker B — fresh session, fresh recovery service, same engine.
        sb = await new_session(rec_engine)
        recovery_b = build_recovery_service(
            sb,
            clock=FrozenClock(NOW),
            audit=_RecordingAudit(),
            metrics=AutomationMetrics(),
            worker_id="worker:automation-recovery-b",
        )
        result_b = await recovery_b.recover_expired_claims(10, now=NOW)
        await sb.close()

        assert result_b.scanned == 0 and result_b.recovered == 0
        s = await new_session(rec_engine)
        repo = SQLAlchemyAutomationJobExecutionRepository(s)
        assert await repo.get_by_key_attempt(row.job_key, 1) is not None
        assert await repo.get_by_key_attempt(row.job_key, 2) is not None
        assert await repo.get_by_key_attempt(row.job_key, 3) is None  # exactly one retry
        await s.close()

    @pytest.mark.asyncio
    async def test_success_ack_wins_over_recovery_cas(self, rec_engine, stack, monkeypatch):
        """A success ack landing between scan and recover fails the CAS → skipped,
        row stays SUCCEEDED, no retry row, no events."""
        org = uuid4()
        [row] = await seed(rec_engine, [make_expired_claim(org=org)])
        stale_snapshot = [row]

        async def frozen_scan(now, limit):  # noqa: ARG001
            return stale_snapshot

        # Freeze the scan on the recovery service's OWN repo instance (a fresh
        # repo on the same session is a different object — an instance patch
        # there would not affect the service).
        monkeypatch.setattr(
            stack.recovery._executions, "list_expired_claims_locked", frozen_scan
        )
        # The executor's success ack COMMITS between the scan and the recover CAS.
        await force_update(rec_engine, row.id, status=ExecutionAttemptStatus.SUCCEEDED.value)

        result = await stack.recovery.recover_expired_claims(10, now=NOW)

        assert result.skipped == 1 and result.recovered == 0 and result.abandoned == 0
        final = await get_record(rec_engine, org, row.id)
        assert final.status == ExecutionAttemptStatus.SUCCEEDED.value
        s = await new_session(rec_engine)
        repo2 = SQLAlchemyAutomationJobExecutionRepository(s)
        assert await repo2.get_by_key_attempt(row.job_key, 2) is None
        await s.close()
        assert await outbox_events(rec_engine) == []

    @pytest.mark.asyncio
    async def test_crash_after_claim_recovered(self, rec_engine, stack):
        """Crash window 1: worker died after claiming (CLAIMED, lease expired)."""
        org = uuid4()
        [row] = await seed(rec_engine, [make_expired_claim(org=org)])
        result = await stack.recovery.recover_expired_claims(10, now=NOW)
        assert result.recovered == 1
        history = await get_record(rec_engine, org, row.id)
        assert history.status == ExecutionAttemptStatus.RETRYABLE_FAILED.value
        # recovered_from = CLAIMED in the audit trail.
        rec_audit = [e for e in stack.audit.entries if e.event_name == EVENT_EXECUTION_RECOVERED]
        assert rec_audit and rec_audit[0].details["recovered_from"] == "CLAIMED"

    @pytest.mark.asyncio
    async def test_crash_after_running_recovered(self, rec_engine, stack):
        """Crash window 2: worker died while RUNNING (RUNNING, lease expired)."""
        org = uuid4()
        [row] = await seed(
            rec_engine, [make_expired_claim(org=org, status=ExecutionAttemptStatus.RUNNING.value)]
        )
        result = await stack.recovery.recover_expired_claims(10, now=NOW)
        assert result.recovered == 1
        history = await get_record(rec_engine, org, row.id)
        assert history.status == ExecutionAttemptStatus.RETRYABLE_FAILED.value
        rec_audit = [e for e in stack.audit.entries if e.event_name == EVENT_EXECUTION_RECOVERED]
        assert rec_audit and rec_audit[0].details["recovered_from"] == "RUNNING"

    @pytest.mark.asyncio
    async def test_retry_count_increments_and_backoff_grows(self, rec_engine, stack):
        """Attempt 2 recovered → attempt 3 scheduled at now+300 s (R1 ×5)."""
        org = uuid4()
        [row] = await seed(
            rec_engine, [make_expired_claim(org=org, attempt=2)]
        )
        result = await stack.recovery.recover_expired_claims(10, now=NOW)
        assert result.recovered == 1
        s = await new_session(rec_engine)
        repo = SQLAlchemyAutomationJobExecutionRepository(s)
        retry = await repo.get_by_key_attempt(row.job_key, 3)
        await s.close()
        assert retry is not None
        assert retry.attempt == 3
        assert retry.next_attempt_at == NOW + RETRY_AFTER_ATTEMPT_2

    @pytest.mark.asyncio
    async def test_recovery_exhaustion_abandons_and_dead_letters(self, rec_engine, stack):
        """attempt == max (3) + expired lease → ABANDONED terminal + DLQ row,
        both committed in ONE transaction."""
        org = uuid4()
        [row] = await seed(rec_engine, [make_expired_claim(org=org, attempt=3)])

        result = await stack.recovery.recover_expired_claims(10, now=NOW)

        assert result.abandoned == 1 and result.dead_lettered == 1
        final = await get_record(rec_engine, org, row.id)
        assert final.status == ExecutionAttemptStatus.ABANDONED.value
        assert final.claim_token is None  # stale token released atomically

        dlqs = await dlq_rows(rec_engine)
        assert len(dlqs) == 1
        assert dlqs[0].job_key == row.job_key
        assert dlqs[0].organization_id == org
        assert dlqs[0].status == "PENDING_REVIEW"
        assert dlqs[0].last_error_type == "RECOVERY_EXHAUSTED"

        events = await outbox_events(rec_engine)
        assert sorted(e["event_type"] for e in events) == [
            EVENT_DEAD_LETTER_CREATED,
            EVENT_EXECUTION_RECOVERED,
        ]

    @pytest.mark.asyncio
    async def test_repeated_recovery_idempotent(self, rec_engine, stack):
        """Second recovery pass sees nothing: no duplicate attempt rows, no
        duplicate DLQ rows; move_to_dead_letter returns the existing id."""
        org = uuid4()
        [row] = await seed(rec_engine, [make_expired_claim(org=org)])

        first = await stack.recovery.recover_expired_claims(10, now=NOW)
        second = await stack.recovery.recover_expired_claims(10, now=NOW)
        assert first.recovered == 1
        assert second.scanned == 0 and second.recovered == 0

        # Direct DLQ writer idempotency: same job_key → same row id, one row.
        dlq_id = await stack.recovery.move_to_dead_letter(
            job_key=IdempotencyKey(row.job_key),
            job_type=row.job_type,
            last_error="x",
            last_error_type="UNKNOWN",
            max_attempts=3,
            organization_id=org,
        )
        dlq_id2 = await stack.recovery.move_to_dead_letter(
            job_key=IdempotencyKey(row.job_key),
            job_type=row.job_type,
            last_error="x",
            last_error_type="UNKNOWN",
            max_attempts=3,
            organization_id=org,
        )
        assert dlq_id == dlq_id2
        # move_to_dead_letter is flush-only (the caller owns the boundary) —
        # commit before reading from a fresh connection.
        await stack.session.commit()
        assert len(await dlq_rows(rec_engine)) == 1

    @pytest.mark.asyncio
    async def test_recovery_disabled_mutates_nothing(self, rec_engine, stack):
        """automation.recovery OFF → explicit empty result; row untouched, no
        attempt+1, no events."""
        org = uuid4()
        [row] = await seed(rec_engine, [make_expired_claim(org=org)])
        sb = await new_session(rec_engine)
        disabled = build_recovery_service(
            sb,
            clock=FrozenClock(NOW),
            audit=_RecordingAudit(),
            metrics=AutomationMetrics(),
            recovery_enabled=False,
        )
        result = await disabled.recover_expired_claims(10, now=NOW)
        await sb.close()

        assert result == RecoveryResult()
        unchanged = await get_record(rec_engine, org, row.id)
        assert unchanged.status == ExecutionAttemptStatus.CLAIMED.value
        assert unchanged.claim_token == "stale-token"
        assert unchanged.claim_expires_at == NOW - timedelta(minutes=1)
        s = await new_session(rec_engine)
        repo = SQLAlchemyAutomationJobExecutionRepository(s)
        assert await repo.get_by_key_attempt(row.job_key, 2) is None
        await s.close()
        assert await outbox_events(rec_engine) == []

    @pytest.mark.asyncio
    async def test_recover_row_failure_rolls_back_only_that_row(self, rec_engine, stack):
        """Emitter failure mid-recovery → that row's tx rolls back (still
        CLAIMED, no attempt+1, no DLQ) and the error propagates."""
        org = uuid4()
        [row] = await seed(rec_engine, [make_expired_claim(org=org)])
        failing_emitter = _FailingEmitter("recovered")
        sb = await new_session(rec_engine)
        svc = build_recovery_service(
            sb,
            clock=FrozenClock(NOW),
            audit=_RecordingAudit(),
            metrics=AutomationMetrics(),
            emitter=failing_emitter,
        )
        with pytest.raises(RuntimeError, match="simulated emit failure: recovered"):
            await svc.recover_expired_claims(10, now=NOW)
        await sb.close()

        unchanged = await get_record(rec_engine, org, row.id)
        assert unchanged.status == ExecutionAttemptStatus.CLAIMED.value
        assert unchanged.claim_token == "stale-token"
        s = await new_session(rec_engine)
        repo = SQLAlchemyAutomationJobExecutionRepository(s)
        assert await repo.get_by_key_attempt(row.job_key, 2) is None
        await s.close()
        assert await dlq_rows(rec_engine) == []
        assert await outbox_events(rec_engine) == []


# ===========================================================================
# DLQ — real AutomationRecoveryService wired as the DeadLetterWriter
# ===========================================================================


class TestDeadLetterWriter:
    @pytest.mark.asyncio
    async def test_poison_ack_creates_dead_letter_atomically(self, rec_engine, stack):
        """Full stack: poison ack commits PERMANENTLY_FAILED + DLQ row in the
        SAME tx; dead_letter.created event emitted with the DLQ aggregate id."""
        org = uuid4()
        job_key = f"sla:breach:{uuid4()}"
        s = await new_session(rec_engine)
        repo = SQLAlchemyAutomationJobExecutionRepository(s)
        await repo.create(
            JobExecutionRecord(
                job_key=job_key, attempt=1, job_type="reminder_trigger",
                organization_id=org, work_id="w-1", status="PENDING",
                next_attempt_at=NOW - timedelta(minutes=5),
            )
        )
        [claim] = await repo.claim_due_work(10, WORKER, lease_seconds=300, now=NOW)
        await s.close()

        result = await stack.execution.execute_claimed_work(claim)

        assert result.status == ExecutionRunStatus.PERMANENTLY_FAILED
        row = await get_record(rec_engine, org, claim.execution_id)
        assert row.status == ExecutionAttemptStatus.PERMANENTLY_FAILED.value
        assert row.error_type == FailureClassification.UNKNOWN.value

        dlqs = await dlq_rows(rec_engine)
        assert len(dlqs) == 1
        assert dlqs[0].job_key == job_key
        assert dlqs[0].organization_id == org
        assert dlqs[0].job_type == "reminder_trigger"
        assert dlqs[0].status == "PENDING_REVIEW"
        assert dlqs[0].last_error_type == FailureClassification.UNKNOWN.value
        assert dlqs[0].last_error == "poisoned payload"

        events = await outbox_events(rec_engine)
        types = sorted(e["event_type"] for e in events)
        assert types == [
            EVENT_DEAD_LETTER_CREATED,
            "execution.permanently_failed",
            "execution.started",
        ]
        dlq_event = next(e for e in events if e["event_type"] == EVENT_DEAD_LETTER_CREATED)
        assert dlq_event["aggregate_id"] == str(dlqs[0].id)  # DLQ row is the aggregate

    @pytest.mark.asyncio
    async def test_retry_exhaustion_creates_dead_letter(self, rec_engine, stack):
        """attempt == max with a RETRYABLE classification → poison (R2) + DLQ."""
        org = uuid4()
        job_key = f"reminder:SLA_WARNING:{uuid4()}:stage:x"
        s = await new_session(rec_engine)
        repo = SQLAlchemyAutomationJobExecutionRepository(s)
        await repo.create(
            JobExecutionRecord(
                job_key=job_key, attempt=3, job_type="reminder_trigger",
                organization_id=org, work_id="w-1", status="PENDING",
                next_attempt_at=NOW - timedelta(minutes=5),
            )
        )
        [claim] = await repo.claim_due_work(10, WORKER, lease_seconds=300, now=NOW)
        await s.close()

        sb = await new_session(rec_engine)
        # DLQ writer + execution MUST share ONE session (the writer is
        # flush-only and runs in the caller's tx — a second connection to the
        # attached SQLite DB would hit a cross-connection write lock).
        recovery_sb = build_recovery_service(
            sb,
            clock=FrozenClock(NOW),
            audit=_RecordingAudit(),
            metrics=AutomationMetrics(),
        )
        execution = build_execution_service(
            sb,
            clock=FrozenClock(NOW),
            audit=_RecordingAudit(),
            metrics=AutomationMetrics(),
            dead_letter_writer=recovery_sb,
            handler=_RetryableHandler(),
        )
        result = await execution.execute_claimed_work(claim)
        await sb.close()

        assert result.status == ExecutionRunStatus.PERMANENTLY_FAILED
        dlqs = await dlq_rows(rec_engine)
        assert len(dlqs) == 1
        assert dlqs[0].job_key == job_key
        assert dlqs[0].last_error_type == FailureClassification.TRANSIENT_DATABASE.value

    @pytest.mark.asyncio
    async def test_duplicate_permanent_ack_idempotent_single_dlq_row(self, rec_engine, stack):
        """Repeat execution of the same claim: idempotent PERMANENTLY_FAILED
        result, ONE DLQ row (UNIQUE(job_key) + lookup-first, ID7)."""
        org = uuid4()
        job_key = f"sla:breach:{uuid4()}"
        s = await new_session(rec_engine)
        repo = SQLAlchemyAutomationJobExecutionRepository(s)
        await repo.create(
            JobExecutionRecord(
                job_key=job_key, attempt=1, job_type="SLA_BREACH",
                organization_id=org, work_id="w-1", status="PENDING",
                next_attempt_at=NOW - timedelta(minutes=5),
            )
        )
        [claim] = await repo.claim_due_work(10, WORKER, lease_seconds=300, now=NOW)
        await s.close()

        first = await stack.execution.execute_claimed_work(claim)
        assert first.status == ExecutionRunStatus.PERMANENTLY_FAILED
        assert len(await dlq_rows(rec_engine)) == 1

        # Repeat delivery of the same claim receipt → idempotent, no new DLQ row.
        second = await stack.execution.execute_claimed_work(claim)
        assert second.status == ExecutionRunStatus.PERMANENTLY_FAILED
        assert len(await dlq_rows(rec_engine)) == 1
        assert len(await outbox_events(rec_engine)) == 3  # started + pf + dlq — no dupes

    @pytest.mark.asyncio
    async def test_dlq_org_preserved_and_system_tenant_separate(self, rec_engine, stack):
        """O6: tenant DLQ row carries org; system row NULL; the two scopes are
        reachable only through their own paths."""
        org = uuid4()
        for job_key, org_id in (
            (f"sla:breach:{uuid4()}", org),
            (f"sla:breach:{uuid4()}", None),
        ):
            s = await new_session(rec_engine)
            repo = SQLAlchemyAutomationJobExecutionRepository(s)
            await repo.create(
                JobExecutionRecord(
                    job_key=job_key, attempt=1, job_type="SLA_BREACH",
                    organization_id=org_id, work_id="w-1", status="PENDING",
                    next_attempt_at=NOW - timedelta(minutes=5),
                )
            )
            [claim] = await repo.claim_due_work(10, WORKER, lease_seconds=300, now=NOW)
            await s.close()
            result = await stack.execution.execute_claimed_work(claim)
            assert result.status == ExecutionRunStatus.PERMANENTLY_FAILED

        dlqs = await dlq_rows(rec_engine)
        assert len(dlqs) == 2
        by_key = {d.job_key: d for d in dlqs}
        tenant_dlq = next(d for d in dlqs if d.organization_id == org)
        system_dlq = next(d for d in dlqs if d.organization_id is None)

        s = await new_session(rec_engine)
        repo = SQLAlchemyAutomationDeadLetterRepository(s)
        # System row reachable via system scope; tenant row NOT system-visible.
        assert await repo.get_system(system_dlq.id) is not None
        assert await repo.get_system(tenant_dlq.id) is None
        # Tenant row reachable via org scope; system row NOT org-visible.
        assert await repo.get(org, tenant_dlq.id) is not None
        assert await repo.get(org, system_dlq.id) is None
        tenant_page = await repo.list(org, limit=50)
        assert {d.id for d in tenant_page.items} == {tenant_dlq.id}
        system_page = await repo.list_system(limit=50)
        assert {d.id for d in system_page.items} == {system_dlq.id}
        await s.close()
        assert by_key

    @pytest.mark.asyncio
    async def test_dlq_abandon_atomicity_rollback_removes_both(self, rec_engine, stack):
        """Recovery-abandon path: emitter failure rolls back BOTH the ABANDONED
        finalize and the DLQ row — one transaction, all-or-nothing."""
        org = uuid4()
        [row] = await seed(rec_engine, [make_expired_claim(org=org, attempt=3)])
        failing_emitter = _FailingEmitter("dead_letter_created")
        sb = await new_session(rec_engine)
        svc = build_recovery_service(
            sb,
            clock=FrozenClock(NOW),
            audit=_RecordingAudit(),
            metrics=AutomationMetrics(),
            emitter=failing_emitter,
        )
        with pytest.raises(RuntimeError, match="simulated emit failure: dead_letter_created"):
            await svc.recover_expired_claims(10, now=NOW)
        await sb.close()

        # The CAS finalize happened in the same tx as the failed emission →
        # rollback restored the row AND removed the DLQ row.
        unchanged = await get_record(rec_engine, org, row.id)
        assert unchanged.status == ExecutionAttemptStatus.CLAIMED.value
        assert unchanged.claim_token == "stale-token"
        assert await dlq_rows(rec_engine) == []
        assert await outbox_events(rec_engine) == []

    @pytest.mark.asyncio
    async def test_execution_ack_atomicity_rollback_removes_dlq(self, rec_engine, stack):
        """Execution poison path: emit_permanently_failed failure rolls back the
        PERMANENTLY_FAILED finalize AND the DLQ row (same tx) — row stays
        RUNNING, no DLQ, no outbox residue."""
        org = uuid4()
        job_key = f"sla:breach:{uuid4()}"
        s = await new_session(rec_engine)
        repo = SQLAlchemyAutomationJobExecutionRepository(s)
        await repo.create(
            JobExecutionRecord(
                job_key=job_key, attempt=1, job_type="SLA_BREACH",
                organization_id=org, work_id="w-1", status="PENDING",
                next_attempt_at=NOW - timedelta(minutes=5),
            )
        )
        [claim] = await repo.claim_due_work(10, WORKER, lease_seconds=300, now=NOW)
        await s.close()

        failing_emitter = _FailingEmitter("permanently_failed")
        sb = await new_session(rec_engine)
        execution = AutomationExecutionService(
            execution_repository=SQLAlchemyAutomationJobExecutionRepository(sb),
            transaction=SQLAlchemyTransaction(sb),
            event_emitter=failing_emitter,
            audit_writer=_RecordingAudit(),
            clock=FrozenClock(NOW),
            worker_id=WORKER,
            handler_instances={WorkType.REMINDER_TRIGGER: _PoisonHandler()},
            dead_letter_writer=stack.recovery,
            feature_flags=ExecutionFeatureFlags(execution_enabled=True),
        )
        with pytest.raises(RuntimeError, match="simulated emit failure: permanently_failed"):
            await execution.execute_claimed_work(claim)
        await sb.close()

        row = await get_record(rec_engine, org, claim.execution_id)
        assert row.status == ExecutionAttemptStatus.RUNNING.value  # Tx A stayed
        assert await dlq_rows(rec_engine) == []
        # Tx A's execution.started was emitted (the FAKE emitter records it in
        # memory — it never writes the outbox table).
        assert [kind for kind, _ in failing_emitter.events] == ["started"]
