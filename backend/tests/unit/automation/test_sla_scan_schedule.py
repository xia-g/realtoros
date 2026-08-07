"""P6b — system SLA scan schedule: S5 bootstrap/reconcile + S5c callback + S6 execution.

Proves the P6b runtime wiring over the REAL S5/S6 primitives (S5d harness
convention from ``test_scheduler_restart.py`` — file-backed SQLite, NullPool,
real SQLAlchemy adapters, real APScheduler, real claim/execute/recover):

- the ONE canonical system schedule row is bootstrapped idempotently
  (``schedule_key`` UNIQUE — never a duplicate row) and ACTIVE only when the
  scan flag AND the full S5/S6 dependency matrix are on (no partial
  enablement); an INACTIVE row is never scheduled by the S5b reconciler;
- the S5b reconciler restores the local APScheduler job from the canonical
  row (I21a) with the deterministic job id
  ``automation:schedule:system:sla_overdue_scan``;
- the allowlisted registry callback (``sla_overdue_scan``) persists ONE
  durable ``sla_overdue_scan`` execution occurrence per fire — deterministic
  occurrence key (plan §8 convention), org-less (O6), NEVER claims/executes
  inline (short callback, S5c);
- duplicate callbacks / restarts / rolling leader handoffs collapse onto ONE
  occurrence (ID2) and the S6 layer claims + executes the scan handler
  exactly once (per-SLA CAS makes re-scans idempotent);
- a crashed leader's expired claim is recovered (S8) and re-executed once;
- followers never reconcile/dispatch (S2);
- the legacy ``sla-overdue-checker`` path is inert by default (the scan flag
  defaults OFF — no dual scanning; retirement is P6c).

The scan handler itself is the REAL ``SLAOverdueScanHandler`` (P6a) over the
house in-memory reader/emitter fakes (same fakes as ``test_sla_overdue_scan.py``),
so "handler runs" is proven through the full S6 execution lifecycle.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from sqlalchemy import event, text
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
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
from backend.services.automation.dispatch import (  # noqa: E402
    ExecutionDispatchLoop,
    ExpiredClaimRecoveryLoop,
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
    WorkerId,
)
from backend.services.automation.observability import AutomationMetrics  # noqa: E402
from backend.services.automation.ports import AuditEntry, DealRef, UTCClock  # noqa: E402
from backend.services.automation.reconciliation import (  # noqa: E402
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
from backend.services.automation.sla.scan import (  # noqa: E402
    SLAScanCandidate,
    SLAScanCursor,
    SLAScanPage,
    SLAOverdueScanHandler,
)
from backend.services.automation.system_schedules import (  # noqa: E402
    SLA_SCAN_INTERVAL_SECONDS,
    SLA_SCAN_SCHEDULE_HANDLER,
    SLA_SCAN_SCHEDULE_KEY,
    SLA_SCAN_SCHEDULE_TYPE,
    SlaOverdueScanDispatcher,
    SlaScanBootstrapResult,
    SlaScanRuntimeFlags,
    bootstrap_sla_scan_schedule,
    evaluate_sla_scan_dependencies,
    wire_sla_scan_dispatch,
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

FIXED_NOW = datetime(2026, 8, 7, 12, 0, 0, tzinfo=timezone.utc)
LEASE_SECONDS = 1  # short lease → deterministic expiry without long waits
ZERO_DELAY = RetryPolicy(base_delay_seconds=0.0, jitter_seconds=0.0)

DEAL_A = uuid4()
ORG_A = uuid4()
SLA_A = uuid4()


def _past(seconds: int = 300) -> datetime:
    """A due instant in the REAL past — claim eligibility uses the DATABASE
    clock, so seeds must be due relative to wall-clock (S5d convention)."""
    return (datetime.now(timezone.utc) - timedelta(seconds=seconds)).replace(microsecond=0)


def _yesterday() -> date:
    """A due_date breached against the real UTC clock (I19)."""
    return (datetime.now(timezone.utc) - timedelta(days=1)).date()


class FixedClock:
    def __init__(self, now: datetime = FIXED_NOW) -> None:
        self._now = now

    def now(self) -> datetime:
        return self._now


# ---------------------------------------------------------------------------
# Test doubles
# ---------------------------------------------------------------------------


class _RecordingAudit:
    def __init__(self) -> None:
        self.entries: list[AuditEntry] = []

    async def write(self, entry: AuditEntry) -> None:
        self.entries.append(entry)


class _FakeLockState:
    def __init__(self) -> None:
        self.holder: str | None = None


class _FakeAdvisoryLock:
    def __init__(self, *, lock_key: int = 424242, state: _FakeLockState | None = None) -> None:
        self.lock_key = lock_key
        self.state = state or _FakeLockState()
        self.release_calls = 0

    async def ensure_connected(self) -> bool:
        return True

    async def try_acquire(self) -> bool:
        if self.state.holder is None:
            self.state.holder = "worker"
            return True
        return False

    async def check_health(self) -> bool:
        return True

    async def release(self) -> None:
        self.release_calls += 1
        self.state.holder = None

    async def close(self) -> None:
        pass


class FakeReader:
    """In-memory keyset candidate reader (house pattern from P6a tests)."""

    def __init__(self, candidates: list[SLAScanCandidate], *, filter_by_date: bool = True) -> None:
        self._store = sorted(candidates, key=lambda c: (c.due_date, c.sla_id))
        self._filter_by_date = filter_by_date
        self.calls: list[tuple[date, int, SLAScanCursor | None]] = []

    async def find_overdue_candidates(
        self, *, before: date, limit: int, cursor: SLAScanCursor | None = None
    ) -> SLAScanPage:
        self.calls.append((before, limit, cursor))
        open_cands = [c for c in self._store if c.status in ("pending", "active", "warning")]
        if self._filter_by_date:
            open_cands = [c for c in open_cands if c.due_date < before]
        if cursor is not None:
            open_cands = [
                c for c in open_cands if (c.due_date, c.sla_id) > (cursor.due_date, cursor.sla_id)
            ]
        page = open_cands[:limit]
        next_cursor = None
        if len(page) == limit and page:
            last = page[-1]
            next_cursor = SLAScanCursor(due_date=last.due_date, sla_id=last.sla_id)
        return SLAScanPage(candidates=tuple(page), next_cursor=next_cursor, malformed_skipped=0)

    def mark_breached(self, sla_id: UUID) -> None:
        """Mimics the canonical status CAS: the row leaves the open statuses."""
        for i, c in enumerate(self._store):
            if c.sla_id == sla_id:
                self._store[i] = SLAScanCandidate(
                    sla_id=c.sla_id,
                    deal_id=c.deal_id,
                    stage_key=c.stage_key,
                    sla_type=c.sla_type,
                    due_date=c.due_date,
                    status="breached",
                    progress=c.progress,
                )
                return


class FakeEmitter:
    def __init__(self) -> None:
        self.emitted: list[tuple[SLAScanCandidate, IdempotencyKey]] = []

    async def emit_breach(self, candidate: SLAScanCandidate, *, occurrence_key: IdempotencyKey) -> bool:
        self.emitted.append((candidate, occurrence_key))
        return True


class FakeDealGateway:
    def __init__(self, orgs: dict[UUID, UUID | None]) -> None:
        self._orgs = orgs

    async def get_deal(self, deal_id: UUID):
        if deal_id not in self._orgs:
            return None
        return DealRef(deal_id=deal_id, organization_id=self._orgs[deal_id], created_by=uuid4())


def make_scan_handler(
    reader: FakeReader,
    emitter: FakeEmitter,
    deals: FakeDealGateway,
    audit: _RecordingAudit,
) -> SLAOverdueScanHandler:
    return SLAOverdueScanHandler(
        candidate_reader=reader,
        breach_emitter=emitter,
        deal_gateway=deals,
        audit_writer=audit,
        clock=FixedClock(),
        batch_size=500,
        max_batches=10,
    )


def make_candidate(*, due_date: date, deal_id: UUID = DEAL_A, sla_id: UUID = SLA_A) -> SLAScanCandidate:
    return SLAScanCandidate(
        sla_id=sla_id,
        deal_id=deal_id,
        stage_key="stage",
        sla_type="stage",
        due_date=due_date,
        status="pending",
        progress=None,
    )


def make_scan_request(*, anchor: datetime | None = None) -> ScheduleFireRequest:
    return ScheduleFireRequest(
        schedule_key=SLA_SCAN_SCHEDULE_KEY,
        schedule_type=SLA_SCAN_SCHEDULE_TYPE,
        handler=SLA_SCAN_SCHEDULE_HANDLER,
        next_run_at=anchor,
        last_run_at=None,
    )


def _runtime_flags(**overrides: object) -> SlaScanRuntimeFlags:
    base: dict[str, object] = dict(
        scheduler_enabled=True,
        leader_election_enabled=True,
        reconciliation_enabled=True,
        claiming_enabled=True,
        execution_enabled=True,
        recovery_enabled=True,
        sla_scan_enabled=True,
        sla_breach_consumer_enabled=True,
    )
    base.update(overrides)
    return SlaScanRuntimeFlags(**base)


# ---------------------------------------------------------------------------
# Harness — file-backed multi-connection engine (real multi-process semantics)
# ---------------------------------------------------------------------------


@pytest_asyncio.fixture
async def scan_engine(tmp_path):
    automation_db = tmp_path / "automation_scan.db"
    eng = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path}/scan_main.db", poolclass=NullPool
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
    return AsyncSession(bind=eng, expire_on_commit=False)


async def seed_bootstrap(
    eng,
    *,
    flags: SlaScanRuntimeFlags | None = None,
    anchor: datetime | None = None,
) -> SlaScanBootstrapResult:
    """Bootstrap the canonical row through the REAL repository (commit)."""
    s = await new_session(eng)
    repo = SQLAlchemyAutomationScheduleRepository(s)
    result = await bootstrap_sla_scan_schedule(
        repo, flags=flags or _runtime_flags(), clock=FixedClock(anchor or _past())
    )
    await s.commit()
    await s.close()
    return result


async def schedule_row(eng) -> ScheduleRecord | None:
    s = await new_session(eng)
    try:
        return await SQLAlchemyAutomationScheduleRepository(s).get_by_key(SLA_SCAN_SCHEDULE_KEY)
    finally:
        await s.close()


async def all_executions(eng) -> list[dict]:
    s = await new_session(eng)
    try:
        result = await s.execute(
            text(
                "SELECT id, job_key, attempt, status, work_id, organization_id "
                "FROM automation.automation_job_executions ORDER BY job_key, attempt"
            )
        )
        return [dict(r._mapping) for r in result.all()]
    finally:
        await s.close()


async def stuck_claims(eng) -> list[dict]:
    s = await new_session(eng)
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


@dataclass
class Worker:
    label: str
    session: AsyncSession
    execution: AutomationExecutionService
    schedule_repo: SQLAlchemyAutomationScheduleRepository
    lock: object
    election: LeaderElection
    reconciler: ScheduleReconciler
    scheduler: AsyncIOScheduler
    runtime: AutomationSchedulerRuntime
    audit: _RecordingAudit
    reader: FakeReader
    emitter: FakeEmitter

    async def close(self) -> None:
        await self.session.close()


def _worker_id(label: str) -> WorkerId:
    return WorkerId(
        hostname="test", instance_id=label, process_id=1234, boot_id=f"boot-{label}"
    )


def make_worker(
    engine,
    *,
    label: str,
    lock: object,
    reader: FakeReader | None = None,
    audit: _RecordingAudit | None = None,
    flags: SchedulerFeatureFlags | None = None,
    scan_anchor: datetime | None = None,
) -> Worker:
    session = AsyncSession(bind=engine, expire_on_commit=False)
    tx = SQLAlchemyTransaction(session)
    clock = UTCClock()  # production clock (T5)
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

    reader = reader or FakeReader([])
    scan_emitter = FakeEmitter()
    scan_handler = make_scan_handler(reader, scan_emitter, FakeDealGateway({DEAL_A: ORG_A}), audit)

    execution = AutomationExecutionService(
        execution_repository=exec_repo,
        transaction=tx,
        event_emitter=emitter,
        audit_writer=audit,
        clock=clock,
        worker_id=f"worker:{label}",
        schedule_repository=schedule_repo,
        dead_letter_writer=recovery,
        # P6b: the production wiring path — the scan handler via handler_instances.
        handler_instances={WorkType.SLA_OVERDUE_SCAN: scan_handler},
        metrics=metrics,
        feature_flags=ExecutionFeatureFlags(execution_enabled=True, claiming_enabled=True),
    )

    election = LeaderElection(
        lock, lock_key=lock.lock_key, worker_id=_worker_id(label), clock=clock, audit=audit
    )

    dispatcher = SlaOverdueScanDispatcher(execution_service=execution, clock=clock, metrics=metrics)
    scheduler = AsyncIOScheduler()
    reconciler = ScheduleReconciler(
        repository=schedule_repo,
        scheduler=scheduler,
        clock=clock,
        # P6b: the allowlisted registry callback (also provable via
        # wire_sla_scan_dispatch — covered by test_wire_registers_callback).
        handler_registry={SLA_SCAN_SCHEDULE_HANDLER: dispatcher.dispatch},
    )
    dispatch = ExecutionDispatchLoop(
        execution_service=execution,
        batch_size=10,
        lease_seconds=LEASE_SECONDS,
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
        worker_id=_worker_id(label),
        flags=flags or _scheduler_flags(),
        reconciler=reconciler,
        dispatch_loop=dispatch,
        recovery_loop=recovery_loop,
        metrics=metrics,
    )
    return Worker(
        label=label,
        session=session,
        execution=execution,
        schedule_repo=schedule_repo,
        lock=lock,
        election=election,
        reconciler=reconciler,
        scheduler=scheduler,
        runtime=runtime,
        audit=audit,
        reader=reader,
        emitter=scan_emitter,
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
    return _FakeAdvisoryLock(lock_key=424242, state=state or _FakeLockState())


async def make_leader(worker: Worker) -> None:
    await worker.election.tick()
    assert worker.election.is_leader is True


async def fire_scheduled_job(worker: Worker) -> None:
    """Simulate an APScheduler fire of the restored local job (real callback)."""
    job = worker.scheduler.get_job(local_job_id(SLA_SCAN_SCHEDULE_KEY))
    assert job is not None, "the SLA scan local job was not restored"
    await job.func(*job.args)


# ---------------------------------------------------------------------------
# 1. Bootstrap — ONE canonical row, flag + dependency-matrix gated
# ---------------------------------------------------------------------------


class TestBootstrap:
    async def test_bootstrap_creates_single_canonical_row(self, scan_engine) -> None:
        result = await seed_bootstrap(scan_engine, anchor=FIXED_NOW)
        assert result.created is True and result.is_active is True

        row = await schedule_row(scan_engine)
        assert row is not None
        assert row.schedule_key == SLA_SCAN_SCHEDULE_KEY
        assert row.schedule_type == "INTERVAL"
        assert row.interval_seconds == SLA_SCAN_INTERVAL_SECONDS  # 15 min — legacy parity
        assert row.handler == SLA_SCAN_SCHEDULE_HANDLER
        # O6 strict-scope model: automation_schedules has NO organization_id
        # column/attribute at all — system-wide by construction.
        assert not hasattr(row, "organization_id")

        # Idempotent: a second pass never duplicates the row.
        again = await seed_bootstrap(scan_engine, anchor=FIXED_NOW)
        assert again.created is False and again.unchanged is True
        s = await new_session(scan_engine)
        try:
            total = (
                await s.execute(
                    text("SELECT COUNT(*) FROM automation.automation_schedules "
                         "WHERE schedule_key = :k"),
                    {"k": SLA_SCAN_SCHEDULE_KEY},
                )
            ).scalar()
        finally:
            await s.close()
        assert int(total) == 1

    async def test_flag_off_bootstraps_inactive_no_dual_scan(self, scan_engine) -> None:
        # Default-off semantics: flag OFF → the canonical row exists but is
        # INACTIVE — the reconciler never schedules it (no scan fires) and the
        # legacy checker is untouched (its retirement is P6c). No dual scanning.
        result = await seed_bootstrap(
            scan_engine, flags=_runtime_flags(sla_scan_enabled=False), anchor=FIXED_NOW
        )
        assert result.created is True and result.is_active is False

        row = await schedule_row(scan_engine)
        assert row is not None and row.is_active is False

        # A worker with the full runtime reconciles it → NO local job, no occurrence.
        state = _FakeLockState()
        w = make_worker(scan_engine, label="W", lock=make_lock("W", state))
        try:
            await make_leader(w)
            result = await w.runtime.reconcile_now()
            assert result is not None and result.added == 0
            assert w.scheduler.get_job(local_job_id(SLA_SCAN_SCHEDULE_KEY)) is None
            await w.runtime.dispatch_now()
            assert await all_executions(scan_engine) == []
        finally:
            await w.close()

    async def test_dependency_matrix_blocks_partial_enablement(self, scan_engine) -> None:
        # Scan flag ON but S6 claiming OFF → the row stays INACTIVE (blocked)
        # with the missing dependency named — partial enablement is impossible.
        partial = _runtime_flags(claiming_enabled=False)
        matrix = evaluate_sla_scan_dependencies(partial)
        assert matrix.ok is False
        assert "AUTOMATION_CLAIMING_ENABLED" in matrix.missing

        result = await seed_bootstrap(scan_engine, flags=partial, anchor=FIXED_NOW)
        assert result.created is True and result.blocked is True and result.is_active is False
        assert result.missing_dependencies == matrix.missing

        # Full matrix → the SAME bootstrap pass activates the row (CAS).
        full = _runtime_flags()
        assert evaluate_sla_scan_dependencies(full).ok is True
        result = await seed_bootstrap(scan_engine, flags=full, anchor=FIXED_NOW)
        assert result.activated is True and result.is_active is True
        row = await schedule_row(scan_engine)
        assert row is not None and row.is_active is True

        # Turning the scan flag back OFF deactivates (reactivation stays possible).
        result = await seed_bootstrap(
            scan_engine, flags=_runtime_flags(sla_scan_enabled=False), anchor=FIXED_NOW
        )
        assert result.deactivated is True and result.is_active is False


# ---------------------------------------------------------------------------
# 2. Reconciliation (S5b) — persisted row → local APScheduler job
# ---------------------------------------------------------------------------


class TestReconcile:
    async def test_persisted_system_schedule_reconciles_into_local_job(self, scan_engine) -> None:
        await seed_bootstrap(scan_engine, anchor=FIXED_NOW)
        state = _FakeLockState()
        w = make_worker(scan_engine, label="W", lock=make_lock("W", state))
        try:
            await make_leader(w)
            result = await w.runtime.reconcile_now()
            assert result is not None and result.added == 1 and result.rejected == 0

            job = w.scheduler.get_job(local_job_id(SLA_SCAN_SCHEDULE_KEY))
            assert job is not None
            assert job.name == f"schedule:{SLA_SCAN_SCHEDULE_KEY}"
            trigger = job.trigger
            assert getattr(trigger, "interval", None) == timedelta(seconds=SLA_SCAN_INTERVAL_SECONDS)
            request = job.args[0]
            assert request.schedule_key == SLA_SCAN_SCHEDULE_KEY
            assert request.handler == SLA_SCAN_SCHEDULE_HANDLER

            # Idempotent: a second pass adds nothing.
            again = await w.runtime.reconcile_now()
            assert again is not None and again.added == 0 and again.updated == 0
        finally:
            await w.close()

    async def test_follower_never_reconciles_or_dispatches(self, scan_engine) -> None:
        await seed_bootstrap(scan_engine, anchor=_past())
        state = _FakeLockState()
        state.holder = "other-worker"  # leadership is taken elsewhere
        w = make_worker(scan_engine, label="F", lock=make_lock("F", state))
        try:
            await w.election.tick()
            assert w.election.is_leader is False
            assert await w.runtime.reconcile_now() is None  # S2: follower no-op
            assert await w.runtime.dispatch_now() is None
            assert w.scheduler.get_job(local_job_id(SLA_SCAN_SCHEDULE_KEY)) is None
            assert await all_executions(scan_engine) == []  # nothing fired
        finally:
            await w.close()


# ---------------------------------------------------------------------------
# 3. Registry callback (S5c) — durable scan occurrence, no inline work
# ---------------------------------------------------------------------------


class TestDispatchCallback:
    async def test_leader_callback_creates_one_durable_scan_occurrence(self, scan_engine) -> None:
        await seed_bootstrap(scan_engine, anchor=FIXED_NOW)
        state = _FakeLockState()
        w = make_worker(scan_engine, label="W", lock=make_lock("W", state))
        try:
            await make_leader(w)
            await w.runtime.reconcile_now()
            await fire_scheduled_job(w)
            await w.session.commit()

            rows = await all_executions(scan_engine)
            assert len(rows) == 1
            row = rows[0]
            assert row["work_id"] == SLA_SCAN_SCHEDULE_KEY
            assert row["organization_id"] is None  # O6: system-wide occurrence
            # Plan §8 convention: schedule:{schedule_key}:{scheduled_for}.
            assert row["job_key"] == occurrence_job_key(SLA_SCAN_SCHEDULE_KEY, FIXED_NOW)
            assert row["status"] == ExecutionAttemptStatus.PENDING.value
        finally:
            await w.close()

    async def test_duplicate_callback_one_occurrence(self, scan_engine) -> None:
        # Same schedule + same anchor fired twice (e.g. duplicate delivery) →
        # ONE durable occurrence (ID2 UNIQUE(job_key, attempt)).
        await seed_bootstrap(scan_engine, anchor=FIXED_NOW)
        state = _FakeLockState()
        w = make_worker(scan_engine, label="W", lock=make_lock("W", state))
        try:
            await make_leader(w)
            await w.runtime.reconcile_now()
            await fire_scheduled_job(w)
            await fire_scheduled_job(w)  # duplicate callback
            await w.session.commit()

            rows = await all_executions(scan_engine)
            assert len(rows) == 1
        finally:
            await w.close()

    async def test_callback_never_claims_or_executes_inline(self, scan_engine) -> None:
        # S5c rule: callbacks are short — the durable occurrence is persisted,
        # the scan is NOT run inside the APScheduler callback.
        await seed_bootstrap(scan_engine, anchor=FIXED_NOW)
        state = _FakeLockState()
        w = make_worker(scan_engine, label="W", lock=make_lock("W", state))
        try:
            await make_leader(w)
            await w.runtime.reconcile_now()
            await fire_scheduled_job(w)
            await w.session.commit()

            rows = await all_executions(scan_engine)
            assert len(rows) == 1 and rows[0]["status"] == ExecutionAttemptStatus.PENDING.value
            assert await stuck_claims(scan_engine) == []  # never CLAIMED/RUNNING
            assert w.reader.calls == []  # the scan handler never ran in the callback
            assert w.emitter.emitted == []
        finally:
            await w.close()


# ---------------------------------------------------------------------------
# 4. S6 execution — claim → handler → outcome (real primitives)
# ---------------------------------------------------------------------------


class TestExecution:
    async def test_occurrence_claimed_and_scan_handler_runs(self, scan_engine) -> None:
        await seed_bootstrap(scan_engine, anchor=_past())
        state = _FakeLockState()
        w = make_worker(scan_engine, label="W", lock=make_lock("W", state), reader=FakeReader([]))
        try:
            await make_leader(w)
            await w.runtime.reconcile_now()
            await fire_scheduled_job(w)
            await w.session.commit()

            result = await w.runtime.dispatch_now()
            assert result is not None
            assert result.claimed == 1 and result.succeeded == 1

            rows = await all_executions(scan_engine)
            assert len(rows) == 1
            assert rows[0]["status"] == ExecutionAttemptStatus.SUCCEEDED.value
            assert w.reader.calls != []  # the REAL handler ran through S6
        finally:
            await w.close()

    async def test_full_chain_scan_emits_breach(self, scan_engine) -> None:
        # G5-shape e2e: schedule fires → durable occurrence → S6 claims →
        # SLAOverdueScanHandler emits the SLA-owned breach (per-SLA occurrence key).
        reader = FakeReader([make_candidate(due_date=_yesterday())])
        await seed_bootstrap(scan_engine, anchor=_past())
        state = _FakeLockState()
        w = make_worker(scan_engine, label="W", lock=make_lock("W", state), reader=reader)
        try:
            await make_leader(w)
            await w.runtime.reconcile_now()
            await fire_scheduled_job(w)
            await w.session.commit()
            result = await w.runtime.dispatch_now()
            assert result is not None and result.claimed == 1 and result.succeeded == 1

            assert len(w.emitter.emitted) == 1
            candidate, occurrence_key = w.emitter.emitted[0]
            assert candidate.sla_id == SLA_A
            assert occurrence_key.value.startswith("sla:breach:")  # P6a idempotency key
            assert await all_executions(scan_engine) != []
        finally:
            await w.close()


# ---------------------------------------------------------------------------
# 5. Restart / rolling handoff / recovery (persistence + idempotency)
# ---------------------------------------------------------------------------


class TestRestartAndRecovery:
    async def test_restart_coalesces_onto_one_occurrence(self, scan_engine) -> None:
        # Leader A fires the occurrence; the process restarts; leader B re-fires
        # the SAME anchor (restore from the canonical row, I21a) → still ONE
        # durable occurrence (ID2) — missed ticks coalesce, never a duplicate.
        await seed_bootstrap(scan_engine, anchor=FIXED_NOW)
        state = _FakeLockState()

        a = make_worker(scan_engine, label="A", lock=make_lock("A", state))
        try:
            await make_leader(a)
            await a.runtime.reconcile_now()
            await fire_scheduled_job(a)
            await a.session.commit()
        finally:
            await a.close()  # "restart"

        state.holder = None  # the dead leader's advisory lock is released (house pattern)

        b = make_worker(scan_engine, label="B", lock=make_lock("B", state))
        try:
            await make_leader(b)
            result = await b.runtime.reconcile_now()
            assert result is not None and result.added == 1  # restored from canonical
            await fire_scheduled_job(b)  # same anchor → idempotent create_attempt
            await b.session.commit()

            rows = await all_executions(scan_engine)
            assert len(rows) == 1  # coalesced — no duplicate occurrence
            assert b.scheduler.get_job(local_job_id(SLA_SCAN_SCHEDULE_KEY)) is not None
        finally:
            await b.close()

    async def test_rolling_leader_handoff_no_duplicate(self, scan_engine) -> None:
        # A persists the occurrence then dies; B (new version) acquires
        # leadership, restores, claims and executes — exactly one success.
        await seed_bootstrap(scan_engine, anchor=_past())
        state = _FakeLockState()

        a = make_worker(scan_engine, label="A", lock=make_lock("A", state))
        try:
            await make_leader(a)
            await a.runtime.reconcile_now()
            await fire_scheduled_job(a)
            await a.session.commit()
            state.holder = None  # A dies; the advisory lock is released
        finally:
            await a.close()

        b = make_worker(scan_engine, label="B", lock=make_lock("B", state))
        try:
            await make_leader(b)
            await b.runtime.reconcile_now()
            result = await b.runtime.dispatch_now()
            assert result is not None and result.claimed == 1 and result.succeeded == 1
            rows = await all_executions(scan_engine)
            assert len(rows) == 1
            assert rows[0]["status"] == ExecutionAttemptStatus.SUCCEEDED.value
            assert await stuck_claims(scan_engine) == []  # no stuck leases
        finally:
            await b.close()

    async def test_recovery_after_crash_reexecutes_once(self, scan_engine) -> None:
        # Leader A claims the occurrence then dies before executing; the lease
        # expires → S8 recovery re-queues (attempt+1) → the new leader executes
        # the scan EXACTLY once (per-SLA CAS makes the re-run idempotent).
        reader = FakeReader([make_candidate(due_date=_yesterday())])
        await seed_bootstrap(scan_engine, anchor=_past())
        state = _FakeLockState()

        a = make_worker(scan_engine, label="A", lock=make_lock("A", state), reader=reader)
        try:
            await make_leader(a)
            await a.runtime.reconcile_now()
            await fire_scheduled_job(a)
            await a.session.commit()
            # The claim commits, then the leader dies before mark_running/execute.
            claims = await a.execution.claim_due(batch_size=10, lease_seconds=LEASE_SECONDS)
            assert len(claims) == 1
            state.holder = None
        finally:
            await a.close()

        await asyncio.sleep(LEASE_SECONDS + 0.5)  # let the short lease expire

        b = make_worker(scan_engine, label="B", lock=make_lock("B", state), reader=reader)
        try:
            await make_leader(b)
            recovery = await b.runtime.recover_now()
            assert recovery is not None and recovery.recovered == 1
            # SQLite DB clock is second-precision — the retry row becomes due
            # after the next second boundary (S5d convention).
            await asyncio.sleep(1.1)
            dispatch = await b.runtime.dispatch_now()
            assert dispatch is not None and dispatch.claimed == 1 and dispatch.succeeded == 1

            rows = await all_executions(scan_engine)
            successes = [r for r in rows if r["status"] == ExecutionAttemptStatus.SUCCEEDED.value]
            assert len(successes) == 1  # exactly one execution
            assert len(b.emitter.emitted) == 1  # breach emitted once
            assert await stuck_claims(scan_engine) == []
        finally:
            await b.close()


# ---------------------------------------------------------------------------
# 6. Registry allowlist + AST logging guard
# ---------------------------------------------------------------------------


class TestRegistry:
    async def test_wire_registers_callback_in_allowlist(self) -> None:
        from backend.services.automation.reconciliation import SCHEDULE_HANDLER_REGISTRY

        class _Svc:
            async def create_attempt(self, work: ExecutionWork) -> JobExecutionRecord:
                return JobExecutionRecord(
                    job_key=work.idempotency_key.value,
                    attempt=1,
                    job_type=work.work_type.value,
                    organization_id=work.organization_id,
                    work_id=work.work_id,
                    status=ExecutionAttemptStatus.PENDING.value,
                    next_attempt_at=work.scheduled_for,
                )

        dispatcher = SlaOverdueScanDispatcher(execution_service=_Svc(), clock=FixedClock())
        wire_sla_scan_dispatch(dispatcher)
        try:
            assert SLA_SCAN_SCHEDULE_HANDLER in SCHEDULE_HANDLER_REGISTRY
            # The wired callback persists a scan occurrence through the allowlist.
            await SCHEDULE_HANDLER_REGISTRY[SLA_SCAN_SCHEDULE_HANDLER](
                make_scan_request(anchor=FIXED_NOW)
            )
        finally:
            SCHEDULE_HANDLER_REGISTRY.pop(SLA_SCAN_SCHEDULE_HANDLER, None)


def test_system_schedule_module_logging_never_uses_keyword_args() -> None:
    """S6 regression guard — stdlib logging raises TypeError on kwargs (AST)."""
    import ast
    from pathlib import Path

    path = Path("backend/services/automation/system_schedules.py")
    tree = ast.parse(path.read_text())
    offenders: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr in ("info", "warning", "error", "exception", "debug"):
                if any(kw.arg is not None for kw in node.keywords):
                    offenders.append(f"line {node.lineno}: logger.{node.func.attr}(**kwargs)")
    assert offenders == [], offenders
