"""S5d — scheduler restart / rolling-deployment safety tests (real S6 primitives).

Proves that scheduler correctness after a restart comes from PERSISTENCE
(canonical ``automation_schedules`` + durable ``automation_job_executions``)
and IDEMPOTENCY (ID2 ``UNIQUE(job_key, attempt)``, ID3 SUCCESS-check, N4
business dedup), NOT from APScheduler in-memory state:

- leader dies before the callback → the NEW leader reconciles from the
  canonical table (I21a restore);
- duplicate callback (died mid-persist, re-fired after restart) → ONE durable
  occurrence (ID2);
- leader dies after the occurrence persisted but before the claim → the next
  leader's dispatch cycle claims and executes it;
- leader dies after the claim → S6 claim-expiry recovery re-queues (attempt+1)
  and the next dispatch executes exactly once;
- leader dies after handler success but before the ack → recovery re-executes,
  the business-idempotent handler produces NO second side effect (the
  ReminderService/N4 pattern);
- rolling deployment (A leader old version, B follower new version): graceful
  A shutdown → advisory lock released → B acquires → B reconciles → durable
  queued work intact → no duplicate occurrence, no stuck claims;
- split-brain overlap (both workers believe they are leader) → the durable
  claiming layer (S6 CAS) is the final protection — every row executes once;
- duplicate dispatch ticks never duplicate execution;
- leader DB connection loss → leadership false IMMEDIATELY, dispatch stops,
  reconnect → re-acquire (S5a state machine).

Multi-process simulation: two worker stacks, each with its own AsyncSession
(own connection — NullPool), own LeaderElection over a shared fake advisory
lock, own real APScheduler ``AsyncIOScheduler`` (fresh per worker — NO memory
carryover). All S6 primitives (claim_due / execute_claimed_work /
recover_expired_claims) are REAL, running over the real SQLAlchemy adapters on
a file-backed SQLite harness (the S6 multi-connection convention from
``test_execution_claiming.py``).

The lease is intentionally short (``lease_seconds=1``) and the recovery retry
policy uses zero delay so lease-expiry tests are deterministic without long
waits; the recovery worker's clock is real (UTCClock) like production (T5).
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
import pytest_asyncio
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from sqlalchemy import event, text
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.pool import NullPool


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

from backend.infrastructure.automation import (  # noqa: E402
    SQLAlchemyAutomationDeadLetterRepository,
    SQLAlchemyAutomationExecutionEventEmitter,
    SQLAlchemyAutomationJobExecutionRepository,
    SQLAlchemyAutomationScheduleRepository,
    SQLAlchemyTransaction,
)
from backend.services.automation.contracts import EVENT_EXECUTION_SUCCEEDED  # noqa: E402
from backend.services.automation.dispatch import (  # noqa: E402
    ExecutionDispatchLoop,
    ExpiredClaimRecoveryLoop,
    ScheduleFireDispatcher,
    occurrence_job_key,
)
from backend.services.automation.domain.enums import ExecutionAttemptStatus  # noqa: E402
from backend.services.automation.domain.execution import (  # noqa: E402
    ExecutionContext,
    ExecutionOutcome,
    ExecutionWork,
    WorkType,
)
from backend.services.automation.domain.primitives import IdempotencyKey  # noqa: E402
from backend.services.automation.domain.retry_policy import RetryPolicy  # noqa: E402
from backend.services.automation.execution_service import (  # noqa: E402
    AutomationExecutionService,
    ExecutionFeatureFlags,
)
from backend.services.automation.leadership import (  # noqa: E402
    LeaderElection,
    LeadershipState,
    WorkerId,
)
from backend.services.automation.observability import AutomationMetrics  # noqa: E402
from backend.services.automation.ports import AuditEntry, AuditWriter, UTCClock  # noqa: E402
from backend.services.automation.reconciliation import (  # noqa: E402
    ReconcileResult,
    ScheduleFireRequest,
    ScheduleReconciler,
    local_job_id,
)
from backend.services.automation.recovery_service import (  # noqa: E402
    AutomationRecoveryService,
    RecoveryFeatureFlags,
)
from backend.services.automation.repositories import (  # noqa: E402
    JobExecutionRecord,
    ScheduleRecord,
)
from backend.services.automation.scheduler import (  # noqa: E402
    AutomationSchedulerRuntime,
    SchedulerFeatureFlags,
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

#: Test-only side-effect table — stands in for the business aggregate the
#: handler mutates (the ReminderService pattern: side effect commits in its
#: OWN transaction, independently of the execution ack).
SIDE_EFFECT_DDL = """
CREATE TABLE side_effects (
    id          VARCHAR(36) NOT NULL UNIQUE,
    job_key     VARCHAR(255) NOT NULL UNIQUE,
    occurred_at DATETIME
)
"""

FIXED_NOW = datetime(2026, 8, 7, 12, 0, 0, tzinfo=timezone.utc)
LEASE_SECONDS = 1  # short lease → deterministic expiry without long waits
ZERO_DELAY = RetryPolicy(base_delay_seconds=0.0, jitter_seconds=0.0)

SCHEDULE_KEY = "restart.test.interval"
INTERVAL_SECONDS = 60


def _past(seconds: int = 300) -> datetime:
    """A due instant in the REAL past — claim eligibility uses the DATABASE
    clock (``_db_now``), so seeded rows must be due relative to wall-clock.
    Microseconds are truncated so DB round-trips compare equal."""
    return (datetime.now(timezone.utc) - timedelta(seconds=seconds)).replace(microsecond=0)


# ---------------------------------------------------------------------------
# Test doubles
# ---------------------------------------------------------------------------


class _RecordingAudit:
    """AuditWriter double — records entries; can simulate a lost ack (Tx B)."""

    def __init__(self, *, fail_on_event: str | None = None, fail_once: bool = False) -> None:
        self.entries: list[AuditEntry] = []
        self.fail_on_event = fail_on_event
        self.fail_once = fail_once
        self._armed = True

    async def write(self, entry: AuditEntry) -> None:
        if self.fail_on_event == entry.event_name and self._armed:
            if self.fail_once:
                self._armed = False
            raise RuntimeError(f"simulated audit failure: {entry.event_name}")
        self.entries.append(entry)


class _FakeLockState:
    """Shared advisory-lock state — one instance per test = one lock key."""

    def __init__(self) -> None:
        self.holder: str | None = None
        self.healthy = True  # DB reachable


class _FakeAdvisoryLock:
    """Non-blocking session advisory lock double (two instances share a state).

    ``close()`` releases the lock WITHOUT an explicit unlock — connection-death
    semantics (PG frees session locks on disconnect). ``check_health`` reflects
    ``state.healthy`` — a dead DB flips leadership immediately (S5a).
    """

    def __init__(self, *, lock_key: int, state: _FakeLockState, identity: str) -> None:
        self.lock_key = lock_key
        self.state = state
        self.identity = identity
        self.release_calls = 0
        self.close_calls = 0

    async def ensure_connected(self) -> bool:
        return self.state.healthy

    async def try_acquire(self) -> bool:
        if not self.state.healthy:
            return False
        if self.state.holder is None or self.state.holder == self.identity:
            self.state.holder = self.identity
            return True
        return False

    async def check_health(self) -> bool:
        return self.state.healthy

    async def release(self) -> None:
        self.release_calls += 1
        if self.state.holder == self.identity:
            self.state.holder = None

    async def close(self) -> None:
        self.close_calls += 1
        if self.state.holder == self.identity:
            self.state.holder = None


class _AlwaysGrantLock:
    """Split-brain lock: EVERY worker acquires — the worst-case overlap."""

    def __init__(self, *, lock_key: int) -> None:
        self.lock_key = lock_key

    async def ensure_connected(self) -> bool:
        return True

    async def try_acquire(self) -> bool:
        return True

    async def check_health(self) -> bool:
        return True

    async def release(self) -> None:
        pass

    async def close(self) -> None:
        pass


class _IdempotentSideEffectHandler:
    """Handler whose side effect COMMITS independently of the execution ack and
    is idempotent at the aggregate level (N4 dedup pattern — a repeated send
    for the same job_key is a no-op). Mirrors ReminderService.send_reminder."""

    def __init__(self, engine) -> None:
        self.engine = engine
        self.calls = 0

    async def execute(self, work: ExecutionWork, context: ExecutionContext) -> ExecutionOutcome:
        self.calls += 1
        s = AsyncSession(bind=self.engine, expire_on_commit=False)
        try:
            await s.execute(
                text("INSERT INTO side_effects (id, job_key, occurred_at) VALUES (:id, :key, :at)"),
                {"id": str(uuid4()), "key": work.idempotency_key.value, "at": FIXED_NOW},
            )
            await s.commit()
        except IntegrityError:  # N4: duplicate job_key → no second side effect
            await s.rollback()
        finally:
            await s.close()
        return ExecutionOutcome.succeeded()


# ---------------------------------------------------------------------------
# Harness — file-backed multi-connection engine (real multi-process semantics)
# ---------------------------------------------------------------------------


@pytest_asyncio.fixture
async def restart_engine(tmp_path):
    automation_db = tmp_path / "automation_restart.db"
    eng = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path}/restart_main.db", poolclass=NullPool
    )

    @event.listens_for(eng.sync_engine, "connect")
    def _attach_automation(dbapi_conn, _record):  # noqa: ARG001
        dbapi_conn.execute(f"ATTACH DATABASE '{automation_db}' AS automation")

    async with eng.begin() as conn:
        await conn.run_sync(lambda c: Base.metadata.create_all(c, tables=AUTOMATION_TABLES))
        await conn.execute(text(OUTBOX_DDL))
        await conn.execute(text(SIDE_EFFECT_DDL))
    yield eng
    await eng.dispose()


async def new_session(eng) -> AsyncSession:
    """Fresh session on its own connection (NullPool ⇒ multi-process semantics)."""
    return AsyncSession(bind=eng, expire_on_commit=False)


@dataclass
class Worker:
    label: str
    engine: object
    session: AsyncSession
    execution: AutomationExecutionService
    recovery: AutomationRecoveryService
    schedule_repo: SQLAlchemyAutomationScheduleRepository
    exec_repo: SQLAlchemyAutomationJobExecutionRepository
    lock: object
    election: LeaderElection
    reconciler: ScheduleReconciler
    scheduler: AsyncIOScheduler
    dispatch: ExecutionDispatchLoop
    recovery_loop: ExpiredClaimRecoveryLoop
    runtime: AutomationSchedulerRuntime
    metrics: AutomationMetrics
    audit: _RecordingAudit
    handler: _IdempotentSideEffectHandler | None = None

    async def close(self) -> None:
        await self.session.close()


def worker_id_for_test(label: str) -> WorkerId:
    return WorkerId(
        hostname="test",
        instance_id=label,
        process_id=1234,
        boot_id=f"boot-{label}",
    )


def make_worker(
    engine,
    *,
    label: str,
    lock: object,
    audit: _RecordingAudit | None = None,
    handler: _IdempotentSideEffectHandler | None = None,
    flags: SchedulerFeatureFlags | None = None,
    lease_seconds: int = LEASE_SECONDS,
) -> Worker:
    session = AsyncSession(bind=engine, expire_on_commit=False)
    tx = SQLAlchemyTransaction(session)
    clock = UTCClock()  # production clock (T5) — lease expiry uses real time
    audit = audit or _RecordingAudit()
    metrics = AutomationMetrics()

    exec_repo = SQLAlchemyAutomationJobExecutionRepository(session)
    schedule_repo = SQLAlchemyAutomationScheduleRepository(session)
    dlq_repo = SQLAlchemyAutomationDeadLetterRepository(session)
    emitter = SQLAlchemyAutomationExecutionEventEmitter(session)

    recovery = AutomationRecoveryService(
        dead_letter_repository=dlq_repo,
        execution_repository=exec_repo,
        transaction=tx,
        event_emitter=emitter,
        audit_writer=audit,
        clock=clock,
        worker_id=f"worker:{label}",
        retry_policy=ZERO_DELAY,
        metrics=metrics,
        feature_flags=RecoveryFeatureFlags(recovery_enabled=True),
    )

    execution = AutomationExecutionService(
        execution_repository=exec_repo,
        transaction=tx,
        event_emitter=emitter,
        audit_writer=audit,
        clock=clock,
        worker_id=f"worker:{label}",
        schedule_repository=schedule_repo,
        dead_letter_writer=recovery,
        handler_instances={WorkType.SCHEDULE_FIRE: handler} if handler is not None else None,
        metrics=metrics,
        feature_flags=ExecutionFeatureFlags(execution_enabled=True, claiming_enabled=True),
    )

    election = LeaderElection(
        lock,
        lock_key=lock.lock_key,
        worker_id=worker_id_for_test(label),
        clock=clock,
        audit=audit,
    )

    dispatcher = ScheduleFireDispatcher(execution_service=execution, clock=clock, metrics=metrics)
    # Fresh real APScheduler per worker — the new leader restores its local job
    # set from the canonical table, never from another worker's memory.
    scheduler = AsyncIOScheduler()
    reconciler = ScheduleReconciler(
        repository=schedule_repo,
        scheduler=scheduler,
        clock=clock,
        handler_registry={"dispatch": dispatcher.dispatch},
    )
    dispatch = ExecutionDispatchLoop(
        execution_service=execution,
        batch_size=10,
        lease_seconds=lease_seconds,
        worker_id=f"worker:{label}",
        clock=clock,
        metrics=metrics,
    )
    recovery_loop = ExpiredClaimRecoveryLoop(
        recovery_service=recovery,
        batch_size=10,
        worker_id=f"worker:{label}",
        clock=clock,
        metrics=metrics,
    )
    runtime = AutomationSchedulerRuntime(
        leader_election=election,
        worker_id=worker_id_for_test(label),
        flags=flags or _scheduler_flags(),
        reconciler=reconciler,
        dispatch_loop=dispatch,
        recovery_loop=recovery_loop,
        metrics=metrics,
    )
    return Worker(
        label=label,
        engine=engine,
        session=session,
        execution=execution,
        recovery=recovery,
        schedule_repo=schedule_repo,
        exec_repo=exec_repo,
        lock=lock,
        election=election,
        reconciler=reconciler,
        scheduler=scheduler,
        dispatch=dispatch,
        recovery_loop=recovery_loop,
        runtime=runtime,
        metrics=metrics,
        audit=audit,
        handler=handler,
    )


def _scheduler_flags(**overrides: object) -> SchedulerFeatureFlags:
    base: dict[str, object] = dict(
        scheduler_enabled=True,
        leader_election_enabled=True,
        reconciliation_enabled=True,
        execution_dispatch_enabled=True,
        recovery_dispatch_enabled=True,
    )
    base.update(overrides)
    return SchedulerFeatureFlags(**base)


def make_lock(identity: str, state: _FakeLockState | None = None) -> _FakeAdvisoryLock:
    return _FakeAdvisoryLock(lock_key=424242, state=state or _FakeLockState(), identity=identity)


async def make_leader(worker: Worker) -> None:
    """Deterministic single-step acquisition (manual-tick convention)."""
    await worker.election.tick()
    assert worker.election.is_leader is True


# ---------------------------------------------------------------------------
# DB helpers (fresh sessions — committed rows are visible to every worker)
# ---------------------------------------------------------------------------


async def seed_schedule(engine, *, schedule_key: str = SCHEDULE_KEY, next_run_at=None) -> ScheduleRecord:
    s = await new_session(engine)
    repo = SQLAlchemyAutomationScheduleRepository(s)
    record = await repo.create(
        ScheduleRecord(
            schedule_key=schedule_key,
            schedule_type="INTERVAL",
            handler="dispatch",
            interval_seconds=INTERVAL_SECONDS,
            next_run_at=next_run_at or _past(),
        )
    )
    await s.commit()
    await s.close()
    return record


async def seed_occurrence(
    engine, *, schedule_key: str = SCHEDULE_KEY, occurrence: datetime | None = None
) -> JobExecutionRecord:
    """Persist ONE durable occurrence via the REAL dispatcher (ID2 path).

    ``occurrence`` defaults to a REAL-past instant: the persisted row's
    ``next_attempt_at`` (scheduled_for) must be due against the DATABASE
    clock at claim time (Bug A). The lookup uses the plain occurrence key —
    ``get_by_key_attempt`` matches the stored ``job_key`` column, which
    carries NO ``#attempt`` suffix (Bug B).
    """
    occurrence = occurrence or _past()
    s = await new_session(engine)
    exec_repo = SQLAlchemyAutomationJobExecutionRepository(s)
    dispatcher = ScheduleFireDispatcher(
        execution_service=AutomationExecutionService(
            execution_repository=exec_repo,
            transaction=SQLAlchemyTransaction(s),
            event_emitter=SQLAlchemyAutomationExecutionEventEmitter(s),
            audit_writer=_RecordingAudit(),
            worker_id="worker:seed",
            feature_flags=ExecutionFeatureFlags(execution_enabled=True, claiming_enabled=True),
        ),
        clock=UTCClock(),
    )
    await dispatcher.dispatch(
        ScheduleFireRequest(
            schedule_key=schedule_key,
            schedule_type="INTERVAL",
            handler="dispatch",
            next_run_at=occurrence,
            last_run_at=None,
        )
    )
    await s.commit()
    await s.close()
    row = await execution_by_key(engine, occurrence_job_key(schedule_key, occurrence))
    assert row is not None, "durable occurrence was not persisted"
    return row


async def seed_pending_execution(engine, *, job_key: str | None = None, scheduled_for=None) -> JobExecutionRecord:
    s = await new_session(engine)
    repo = SQLAlchemyAutomationJobExecutionRepository(s)
    key = job_key or f"schedule:{SCHEDULE_KEY}:20260807T115500Z"
    record = await repo.create(
        JobExecutionRecord(
            job_key=key,
            attempt=1,
            job_type="schedule_fire",
            organization_id=None,
            work_id=SCHEDULE_KEY,
            status=ExecutionAttemptStatus.PENDING.value,
            next_attempt_at=scheduled_for or _past(),
        )
    )
    await s.commit()
    await s.close()
    return record


async def execution_by_key(engine, job_key: str, attempt: int = 1) -> JobExecutionRecord | None:
    s = await new_session(engine)
    try:
        repo = SQLAlchemyAutomationJobExecutionRepository(s)
        return await repo.get_by_key_attempt(job_key, attempt)
    finally:
        await s.close()


async def all_executions(engine) -> list[dict]:
    s = await new_session(engine)
    try:
        result = await s.execute(
            text(
                "SELECT id, job_key, attempt, status, work_id FROM automation.automation_job_executions "
                "ORDER BY job_key, attempt"
            )
        )
        return [dict(r._mapping) for r in result.all()]
    finally:
        await s.close()


async def stuck_claims(engine) -> list[dict]:
    """Rows still holding an active claim lease (CLAIMED/RUNNING)."""
    s = await new_session(engine)
    try:
        result = await s.execute(
            text(
                "SELECT id, job_key, attempt, status FROM automation.automation_job_executions "
                "WHERE status IN ('CLAIMED', 'RUNNING') ORDER BY job_key, attempt"
            )
        )
        return [dict(r._mapping) for r in result.all()]
    finally:
        await s.close()


async def side_effect_count(engine) -> int:
    s = await new_session(engine)
    try:
        result = await s.execute(text("SELECT COUNT(*) FROM side_effects"))
        return int(result.scalar() or 0)
    finally:
        await s.close()


async def succeeded_executions(engine) -> list[dict]:
    return [r for r in await all_executions(engine) if r["status"] == ExecutionAttemptStatus.SUCCEEDED.value]


# ---------------------------------------------------------------------------
# 1. Leader dies before the callback → new leader reconciles from canonical
# ---------------------------------------------------------------------------


class TestRestartReconcile:
    async def test_new_leader_reconciles_from_canonical_after_leader_death(self, restart_engine) -> None:
        seeded = await seed_schedule(restart_engine)

        # Worker A (old process): leader, reconciled once.
        state = _FakeLockState()
        a = make_worker(restart_engine, label="A", lock=make_lock("A", state))
        try:
            await make_leader(a)
            result = await a.runtime.reconcile_now()
            assert result is not None and result.added == 1
            jobs_a = a.scheduler.get_jobs()
            assert len(jobs_a) == 1
            assert jobs_a[0].id == local_job_id(SCHEDULE_KEY)
        finally:
            await a.close()

        # A dies WITHOUT releasing (crash — the connection dies with it).
        state.holder = None  # connection death frees the session lock (PG semantics)

        # Worker B (new process): fresh scheduler, NO memory of A.
        b = make_worker(restart_engine, label="B", lock=make_lock("B", state))
        try:
            await make_leader(b)
            result = await b.runtime.reconcile_now()
            assert result is not None and result.added == 1
            jobs_b = b.scheduler.get_jobs()
            assert len(jobs_b) == 1
            assert jobs_b[0].id == local_job_id(SCHEDULE_KEY)
            # I21a restore: the local job is anchored at the PERSISTED next_run_at.
            assert jobs_b[0].next_run_time == seeded.next_run_at
        finally:
            await b.close()

    async def test_reconcile_after_restart_is_idempotent_deterministic_job_ids(self, restart_engine) -> None:
        await seed_schedule(restart_engine)
        state = _FakeLockState()
        b = make_worker(restart_engine, label="B", lock=make_lock("B", state))
        try:
            await make_leader(b)
            first = await b.runtime.reconcile_now()
            assert first is not None and first.added == 1
            second = await b.runtime.reconcile_now()
            # Restart convergence is idempotent — never a second local job.
            assert second is not None and second.added == 0 and second.updated == 0
            assert [j.id for j in b.scheduler.get_jobs()] == [local_job_id(SCHEDULE_KEY)]
        finally:
            await b.close()


# ---------------------------------------------------------------------------
# 2. Duplicate callback / occurrence persistence (ID2)
# ---------------------------------------------------------------------------


class TestOccurrencePersistence:
    async def test_duplicate_callback_after_restart_single_durable_occurrence(self, restart_engine) -> None:
        # A fires the callback but dies mid-persist (the durable insert never
        # committed). After the restart B re-fires the SAME occurrence.
        request = ScheduleFireRequest(
            schedule_key=SCHEDULE_KEY,
            schedule_type="INTERVAL",
            handler="dispatch",
            next_run_at=FIXED_NOW - timedelta(minutes=5),
            last_run_at=None,
        )
        s1 = await new_session(restart_engine)
        svc1 = AutomationExecutionService(
            execution_repository=SQLAlchemyAutomationJobExecutionRepository(s1),
            transaction=SQLAlchemyTransaction(s1),
            event_emitter=SQLAlchemyAutomationExecutionEventEmitter(s1),
            audit_writer=_RecordingAudit(),
            worker_id="worker:pre-restart",
            feature_flags=ExecutionFeatureFlags(execution_enabled=True, claiming_enabled=True),
        )
        await ScheduleFireDispatcher(execution_service=svc1, clock=UTCClock()).dispatch(request)
        await s1.commit()
        await s1.close()

        # The restart: a fresh service fires the same occurrence again.
        s2 = await new_session(restart_engine)
        svc2 = AutomationExecutionService(
            execution_repository=SQLAlchemyAutomationJobExecutionRepository(s2),
            transaction=SQLAlchemyTransaction(s2),
            event_emitter=SQLAlchemyAutomationExecutionEventEmitter(s2),
            audit_writer=_RecordingAudit(),
            worker_id="worker:post-restart",
            feature_flags=ExecutionFeatureFlags(execution_enabled=True, claiming_enabled=True),
        )
        await ScheduleFireDispatcher(execution_service=svc2, clock=UTCClock()).dispatch(request)
        await s2.commit()
        await s2.close()

        rows = await all_executions(restart_engine)
        assert len(rows) == 1  # ID2: UNIQUE(job_key, attempt) — one durable occurrence
        assert rows[0]["status"] == ExecutionAttemptStatus.PENDING.value

    async def test_restart_does_not_lose_due_occurrence(self, restart_engine) -> None:
        # The occurrence was persisted before the restart; the old process
        # never claimed it. The new leader's dispatch must still execute it.
        await seed_occurrence(restart_engine)
        state = _FakeLockState()
        b = make_worker(restart_engine, label="B", lock=make_lock("B", state))
        try:
            await make_leader(b)
            result = await b.runtime.dispatch_now()
            assert result is not None and result.claimed == 1 and result.succeeded == 1
            successes = await succeeded_executions(restart_engine)
            assert len(successes) == 1
        finally:
            await b.close()


# ---------------------------------------------------------------------------
# 3. Durable claiming + recovery across restarts (S6 real primitives)
# ---------------------------------------------------------------------------


class TestClaimAndRecoveryAcrossRestart:
    async def test_leader_dies_after_claim_recovery_reattempts_once(self, restart_engine) -> None:
        """Claim made, leader dies before execution → recovery re-queues the
        work (attempt+1) and the new leader executes it EXACTLY once."""
        handler = _IdempotentSideEffectHandler(restart_engine)
        state = _FakeLockState()
        a = make_worker(restart_engine, label="A", lock=make_lock("A", state), handler=handler)
        try:
            await make_leader(a)
            await seed_pending_execution(restart_engine)
            # S6 claim primitive DIRECTLY: ``dispatch_now`` would claim AND
            # execute inline (the handler is wired) — the claim-then-crash
            # window is the S6 lease, so the raw claiming layer is the
            # faithful simulation of "claimed, died before executing".
            claims = await a.execution.claim_due(batch_size=10, lease_seconds=LEASE_SECONDS)
            assert len(claims) == 1
            # …and dies before executing (no ack, no mark_running).
            state.holder = None  # connection death
        finally:
            await a.close()

        import asyncio

        await asyncio.sleep(LEASE_SECONDS + 0.5)  # let the short lease expire

        b = make_worker(restart_engine, label="B", lock=make_lock("B", state), handler=handler)
        try:
            await make_leader(b)
            recovery = await b.runtime.recover_now()
            assert recovery is not None and recovery.recovered == 1
            # The recovered attempt+1 row is scheduled at ``retry_at = now``
            # (wall clock, microseconds) but claim eligibility uses the DB
            # clock — SQLite CURRENT_TIMESTAMP is second-precision — so the
            # row only becomes due after the next second boundary.
            await asyncio.sleep(1.1)
            dispatch = await b.runtime.dispatch_now()
            assert dispatch is not None and dispatch.claimed == 1 and dispatch.succeeded == 1
            successes = await succeeded_executions(restart_engine)
            assert len(successes) == 1  # exactly one execution
            assert await side_effect_count(restart_engine) == 1
            assert await stuck_claims(restart_engine) == []  # no stuck leases
        finally:
            await b.close()

    async def test_leader_dies_after_handler_success_before_ack_no_duplicate(self, restart_engine) -> None:
        """Documented failure window (plan §7.2): the handler side effect
        committed, the ack (Tx B) was lost → recovery re-executes and the
        business-idempotent handler produces NO second side effect."""
        handler = _IdempotentSideEffectHandler(restart_engine)
        audit = _RecordingAudit(fail_on_event=EVENT_EXECUTION_SUCCEEDED, fail_once=True)
        state = _FakeLockState()
        a = make_worker(restart_engine, label="A", lock=make_lock("A", state), handler=handler, audit=audit)
        try:
            await make_leader(a)
            await seed_pending_execution(restart_engine)
            result = await a.runtime.dispatch_now()  # handler commits, ack fails → A "crashes"
            assert result is not None and result.claimed == 1 and result.skipped == 1
            assert await side_effect_count(restart_engine) == 1  # side effect committed
            state.holder = None  # A dies
        finally:
            await a.close()

        import asyncio

        await asyncio.sleep(LEASE_SECONDS + 0.5)  # lease expired

        b = make_worker(restart_engine, label="B", lock=make_lock("B", state), handler=handler)
        try:
            await make_leader(b)
            recovery = await b.runtime.recover_now()
            assert recovery is not None and recovery.recovered == 1
            # retry_at is wall-clock now (microseconds); the DB clock
            # (CURRENT_TIMESTAMP) is second-precision → wait for the boundary.
            await asyncio.sleep(1.1)
            dispatch = await b.runtime.dispatch_now()
            assert dispatch is not None and dispatch.claimed == 1 and dispatch.succeeded == 1
            # STILL exactly one side effect — the repeat was a business no-op (N4).
            assert await side_effect_count(restart_engine) == 1
            successes = await succeeded_executions(restart_engine)
            assert len(successes) == 1
            assert await stuck_claims(restart_engine) == []
        finally:
            await b.close()


# ---------------------------------------------------------------------------
# 4. Duplicate ticks / duplicate dispatch never duplicate execution
# ---------------------------------------------------------------------------


class TestDuplicateTicks:
    async def test_duplicate_dispatch_ticks_no_duplicate_execution(self, restart_engine) -> None:
        handler = _IdempotentSideEffectHandler(restart_engine)
        state = _FakeLockState()
        a = make_worker(restart_engine, label="A", lock=make_lock("A", state), handler=handler)
        try:
            await make_leader(a)
            await seed_pending_execution(restart_engine)
            first = await a.runtime.dispatch_now()
            assert first is not None and first.claimed == 1 and first.succeeded == 1
            second = await a.runtime.dispatch_now()  # duplicate tick
            assert second is not None and second.claimed == 0 and second.executed == 0
            successes = await succeeded_executions(restart_engine)
            assert len(successes) == 1
            assert await side_effect_count(restart_engine) == 1
        finally:
            await a.close()

    async def test_duplicate_callback_before_restart_single_occurrence(self, restart_engine) -> None:
        """Two callback fires in the OLD process (duplicate tick) before the
        restart → still ONE durable occurrence for the new leader to claim."""
        occurrence = _past()
        await seed_occurrence(restart_engine, occurrence=occurrence)
        # Fire the same occurrence again through a fresh dispatcher (as a
        # duplicate tick would): ID2 collapses it.
        request = ScheduleFireRequest(
            schedule_key=SCHEDULE_KEY,
            schedule_type="INTERVAL",
            handler="dispatch",
            next_run_at=occurrence,
            last_run_at=None,
        )
        s = await new_session(restart_engine)
        svc = AutomationExecutionService(
            execution_repository=SQLAlchemyAutomationJobExecutionRepository(s),
            transaction=SQLAlchemyTransaction(s),
            event_emitter=SQLAlchemyAutomationExecutionEventEmitter(s),
            audit_writer=_RecordingAudit(),
            worker_id="worker:tick",
            feature_flags=ExecutionFeatureFlags(execution_enabled=True, claiming_enabled=True),
        )
        await ScheduleFireDispatcher(execution_service=svc, clock=UTCClock()).dispatch(request)
        await s.commit()
        await s.close()

        rows = await all_executions(restart_engine)
        assert len(rows) == 1
        assert rows[0]["attempt"] == 1


# ---------------------------------------------------------------------------
# 5. Rolling deployment — A (old) → B (new version)
# ---------------------------------------------------------------------------


class TestRollingDeployment:
    async def test_graceful_takeover_work_intact_no_duplicate_no_stuck(self, restart_engine) -> None:
        """A (old version) is leader with durable queued work; B (new version)
        is follower. A shuts down gracefully → lock released → B acquires →
        reconciles → dispatches the intact work ONCE. No duplicate occurrence,
        no stuck claims."""
        await seed_schedule(restart_engine)
        await seed_occurrence(restart_engine)  # durable queued work (PENDING, due)

        state = _FakeLockState()
        a = make_worker(restart_engine, label="A", lock=make_lock("A", state), handler=_IdempotentSideEffectHandler(restart_engine))
        b = make_worker(restart_engine, label="B", lock=make_lock("B", state), handler=_IdempotentSideEffectHandler(restart_engine))
        try:
            await make_leader(a)
            await b.election.tick()  # contended → FOLLOWER (new version, waiting)
            assert b.election.is_leader is False
            # B must never dispatch/reconcile while a follower (S2).
            assert await b.runtime.dispatch_now() is None
            assert await b.runtime.reconcile_now() is None

            # Old version shuts down: reconcile loop stops, APScheduler down,
            # advisory lock released explicitly.
            await a.runtime.release()
            assert a.election.is_leader is False
            assert state.holder is None

            # New version takes over.
            await b.election.tick()
            assert b.election.is_leader is True
            recon = await b.runtime.reconcile_now()
            assert recon is not None and recon.added == 1
            dispatch = await b.runtime.dispatch_now()
            assert dispatch is not None and dispatch.claimed == 1 and dispatch.succeeded == 1

            rows = await all_executions(restart_engine)
            # One durable occurrence + its single successful execution history.
            assert len(await succeeded_executions(restart_engine)) == 1
            assert len(rows) == 1 or all(
                r["status"] != ExecutionAttemptStatus.CLAIMED.value and r["status"] != ExecutionAttemptStatus.RUNNING.value
                for r in rows
            )
            assert await stuck_claims(restart_engine) == []
            assert await side_effect_count(restart_engine) == 1
        finally:
            await a.close()
            await b.close()

    async def test_crash_takeover_new_version_reconciles_and_dispatches(self, restart_engine) -> None:
        """A crashes (no graceful release — connection dies). B acquires and
        restores from persistence: reconcile → dispatch → executed once."""
        await seed_schedule(restart_engine)
        await seed_occurrence(restart_engine)
        handler = _IdempotentSideEffectHandler(restart_engine)
        state = _FakeLockState()
        a = make_worker(restart_engine, label="A", lock=make_lock("A", state), handler=handler)
        b = make_worker(restart_engine, label="B", lock=make_lock("B", state), handler=handler)
        try:
            await make_leader(a)
            await b.election.tick()  # follower
            state.holder = None  # A crashes — connection death releases the lock
            await b.election.tick()  # B acquires
            assert b.election.is_leader is True

            recon = await b.runtime.reconcile_now()
            assert recon is not None and recon.added == 1
            dispatch = await b.runtime.dispatch_now()
            assert dispatch is not None and dispatch.claimed == 1 and dispatch.succeeded == 1
            assert len(await succeeded_executions(restart_engine)) == 1
            assert await stuck_claims(restart_engine) == []
        finally:
            await a.close()
            await b.close()

    async def test_split_brain_both_leaders_durable_claim_is_final_protection(self, restart_engine) -> None:
        """Overlap window: BOTH workers believe they are leader (worst case).
        The durable claiming layer (S6 SKIP LOCKED + per-row CAS) is the final
        protection — every due row is executed exactly once."""
        handler = _IdempotentSideEffectHandler(restart_engine)
        a = make_worker(restart_engine, label="A", lock=_AlwaysGrantLock(lock_key=424242), handler=handler)
        b = make_worker(restart_engine, label="B", lock=_AlwaysGrantLock(lock_key=424242), handler=handler)
        try:
            for worker in (a, b):
                await make_leader(worker)
            for i in range(3):
                await seed_pending_execution(restart_engine, job_key=f"schedule:split.{i}:20260807T115500Z", scheduled_for=_past(seconds=(i + 1) * 60))

            # Interleaved cycles — both "leaders" dispatch over the same DB.
            first_a = await a.runtime.dispatch_now()
            first_b = await b.runtime.dispatch_now()
            second_a = await a.runtime.dispatch_now()
            second_b = await b.runtime.dispatch_now()

            total_claimed = (first_a.claimed if first_a else 0) + (first_b.claimed if first_b else 0) + (second_a.claimed if second_a else 0) + (second_b.claimed if second_b else 0)
            assert total_claimed == 3
            successes = await succeeded_executions(restart_engine)
            assert len(successes) == 3  # three rows, three executions — NO duplicates
            assert len({r["job_key"] for r in successes}) == 3
            assert await side_effect_count(restart_engine) == 3
            assert await stuck_claims(restart_engine) == []
        finally:
            await a.close()
            await b.close()


# ---------------------------------------------------------------------------
# 6. DB connection loss — leadership false immediately, dispatch stops, re-acquire
# ---------------------------------------------------------------------------


class TestDbConnectionLoss:
    async def test_connection_loss_stops_dispatch_and_reaquires(self, restart_engine) -> None:
        state = _FakeLockState()
        a = make_worker(restart_engine, label="A", lock=make_lock("A", state))
        try:
            await make_leader(a)
            await seed_pending_execution(restart_engine)

            # DB dies: the very next health tick flips leadership to False
            # (never dispatch on a stale in-memory flag).
            state.healthy = False
            await a.election.tick()
            assert a.election.is_leader is False
            assert a.election.snapshot().state is LeadershipState.DEGRADED
            assert await a.runtime.dispatch_now() is None  # dispatch stopped

            # DB recovers: reconnect → re-acquire → dispatch works again.
            state.healthy = True
            await a.election.tick()
            assert a.election.is_leader is True
            result = await a.runtime.dispatch_now()
            assert result is not None and result.claimed == 1 and result.succeeded == 1
        finally:
            await a.close()

    async def test_connection_loss_after_claim_no_stuck_claim_after_takeover(self, restart_engine) -> None:
        """A claimed the row, then its DB connection died (lease left behind).
        B takes over and recovery returns the expired claim to the queue —
        no stuck claim survives the restart."""
        handler = _IdempotentSideEffectHandler(restart_engine)
        state = _FakeLockState()
        a = make_worker(restart_engine, label="A", lock=make_lock("A", state), handler=handler)
        b = make_worker(restart_engine, label="B", lock=make_lock("B", state), handler=handler)
        try:
            await make_leader(a)
            await b.election.tick()  # follower
            await seed_pending_execution(restart_engine)
            # Raw S6 claim (not dispatch_now — that would execute inline and
            # leave no stuck lease to prove recovery).
            claims = await a.execution.claim_due(batch_size=10, lease_seconds=LEASE_SECONDS)
            assert len(claims) == 1
            assert len(await stuck_claims(restart_engine)) == 1  # A holds the lease

            # A's dedicated connection dies → the session lock is gone; A's
            # next health tick would flip leadership (S5a) — B takes over.
            state.healthy = False
            await a.election.tick()
            assert a.election.is_leader is False
            state.holder = None
            state.healthy = True
            await b.election.tick()
            assert b.election.is_leader is True

            import asyncio

            await asyncio.sleep(LEASE_SECONDS + 0.5)  # A's lease expired

            recovery = await b.runtime.recover_now()
            assert recovery is not None and recovery.recovered == 1
            # retry_at is wall-clock now (microseconds); the DB clock
            # (CURRENT_TIMESTAMP) is second-precision → wait for the boundary.
            await asyncio.sleep(1.1)
            dispatch = await b.runtime.dispatch_now()
            assert dispatch is not None and dispatch.claimed == 1 and dispatch.succeeded == 1
            assert await stuck_claims(restart_engine) == []  # nothing left behind
            assert len(await succeeded_executions(restart_engine)) == 1
            assert await side_effect_count(restart_engine) == 1
        finally:
            await a.close()
            await b.close()


# ---------------------------------------------------------------------------
# 7. Observability across restart (org-less health, I28)
# ---------------------------------------------------------------------------


class TestRestartObservability:
    async def test_new_leader_health_snapshot_reflects_restart(self, restart_engine) -> None:
        await seed_schedule(restart_engine)
        state = _FakeLockState()
        a = make_worker(restart_engine, label="A", lock=make_lock("A", state))
        b = make_worker(restart_engine, label="B", lock=make_lock("B", state))
        try:
            await make_leader(a)
            state.holder = None  # A dies
            await b.election.tick()
            await b.runtime.reconcile_now()

            snap = b.runtime.health_snapshot()
            assert snap.is_leader is True
            assert snap.leadership_state == LeadershipState.LEADER.value
            assert snap.leadership_acquired_at is not None
            assert snap.db_lock_healthy is True
            assert snap.runtime_started is False  # acquire() was never called — manual tick
            assert not any("org" in f for f in snap.__dataclass_fields__)  # I28

            # Leadership counters are org-less. The gauge syncs ONLY inside
            # ``_sync_leader_metrics()`` (runtime cycles — acquire/dispatch/
            # recover/lose). The manual-tick path used here (election.tick +
            # reconcile_now, no acquire) never syncs, so BOTH workers still
            # report 0.0 — the takeover is proven by the health snapshot
            # above, not by the gauge (Bug C).
            assert b.metrics.gauge("scheduler_leader") == 0.0
            assert a.metrics.gauge("scheduler_leader") == 0.0
        finally:
            await a.close()
            await b.close()
