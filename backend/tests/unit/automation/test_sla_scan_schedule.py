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
from backend.services.automation.domain.failure import (  # noqa: E402
    FailureClassification,
    HandlerFailure,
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
    SLAOverdueCandidateReader,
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


class CasEmitter(FakeEmitter):
    """Models the canonical status CAS (SLAService.emit_breach): a successful
    emit marks the reader row ``breached``, so a repeated scan never re-emits
    — the idempotency anchor (I19, at most one breach per SLA lifetime)."""

    def __init__(self, reader: FakeReader) -> None:
        super().__init__()
        self._reader = reader

    async def emit_breach(self, candidate: SLAScanCandidate, *, occurrence_key: IdempotencyKey) -> bool:
        self._reader.mark_breached(candidate.sla_id)
        return await super().emit_breach(candidate, occurrence_key=occurrence_key)


class FailAfterEmitter(FakeEmitter):
    """Emits ``fail_after`` breaches (each committed via the CAS-marking
    reader), then raises a TRANSIENT failure ONCE — models a crash / DB
    failure mid-batch AFTER some per-SLA breaches were already committed.
    The retry execution runs clean: the already-emitted rows drop out of the
    reader (status CAS), the rest are picked up.
    """

    def __init__(self, reader: FakeReader, *, fail_after: int = 1) -> None:
        super().__init__()
        self._reader = reader
        self._fail_after = fail_after
        self._calls = 0
        self._failed = False

    async def emit_breach(self, candidate: SLAScanCandidate, *, occurrence_key: IdempotencyKey) -> bool:
        self._calls += 1
        if not self._failed and self._calls > self._fail_after:
            self._failed = True  # crash once — the retry run proceeds cleanly
            raise TimeoutError("simulated transient failure mid-scan")
        self._reader.mark_breached(candidate.sla_id)
        return await super().emit_breach(candidate, occurrence_key=occurrence_key)


class PoisonReader:
    """Candidate reader that fails with a PERMANENT dependency rejection —
    models scan infrastructure that can never succeed on retry (R2 poison)."""

    def __init__(self) -> None:
        self.calls = 0

    async def find_overdue_candidates(
        self, *, before: date, limit: int, cursor: SLAScanCursor | None = None
    ) -> SLAScanPage:
        self.calls += 1
        raise HandlerFailure(
            classification=FailureClassification.PERMANENT_DEPENDENCY_REJECTION,
            error_code="SLA_SCAN_INFRA_FAILURE",
            summary="scan infrastructure permanently unavailable",
        )


def make_scan_handler(
    reader: SLAOverdueCandidateReader,
    emitter: FakeEmitter,
    deals: FakeDealGateway,
    audit: _RecordingAudit,
    *,
    batch_size: int = 500,
    max_batches: int = 10,
) -> SLAOverdueScanHandler:
    return SLAOverdueScanHandler(
        candidate_reader=reader,
        breach_emitter=emitter,
        deal_gateway=deals,
        audit_writer=audit,
        clock=FixedClock(),
        batch_size=batch_size,
        max_batches=max_batches,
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


async def all_dead_letters(eng) -> list[dict]:
    s = await new_session(eng)
    try:
        result = await s.execute(
            text(
                "SELECT id, job_key, job_type, status, last_error_type, organization_id "
                "FROM automation.automation_dead_letters ORDER BY job_key"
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
    reader: FakeReader | PoisonReader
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
    reader: FakeReader | PoisonReader | None = None,
    scan_emitter_override: FakeEmitter | None = None,
    deals: FakeDealGateway | None = None,
    audit: _RecordingAudit | None = None,
    flags: SchedulerFeatureFlags | None = None,
    scan_anchor: datetime | None = None,
    scan_batch_size: int = 500,
    scan_max_batches: int = 10,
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
    scan_emitter = scan_emitter_override or FakeEmitter()
    scan_handler = make_scan_handler(
        reader,
        scan_emitter,
        deals or FakeDealGateway({DEAL_A: ORG_A}),
        audit,
        batch_size=scan_batch_size,
        max_batches=scan_max_batches,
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
        # P6b: the production wiring path — the scan handler via handler_instances.
        handler_instances={WorkType.SLA_OVERDUE_SCAN: scan_handler},
        metrics=metrics,
        feature_flags=ExecutionFeatureFlags(execution_enabled=True, claiming_enabled=True),
    )

    election = LeaderElection(
        lock, lock_key=lock.lock_key, worker_id=_worker_id(label), clock=clock, audit=audit
    )

    dispatcher = SlaOverdueScanDispatcher(
        execution_service=execution,
        clock=clock,
        metrics=metrics,
        schedule_repository=schedule_repo,  # M8 live: advance the anchor per fire
    )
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
            # M8 live: A's fire auto-advanced the persisted anchor to the next
            # interval window (plan §9). Re-anchor BACK to the original window
            # so B's restore mirrors the SAME anchor → the duplicate fire is
            # deduped (ID2) — the coalesce contract under test.
            row = await schedule_row(scan_engine)
            assert row is not None and row.next_run_at is not None
            await b.schedule_repo.update_next_run_at(
                SLA_SCAN_SCHEDULE_KEY,
                expected_next_run_at=row.next_run_at,
                next_run_at=FIXED_NOW,
            )
            await b.session.commit()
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


# ---------------------------------------------------------------------------
# 7. M8 misfire / restart (P6d) — scan-based coalesce from canonical state
# ---------------------------------------------------------------------------


class TestMisfireAndRestart:
    """M8 misfire policy (freeze §6.1, plan §9): the SLA scan is scan-based
    (T6 recompute from ``deal_slas.due_date`` at scan time, NEVER from
    ``next_run_at``/tick history), so ALL missed ticks coalesce onto ONE
    catch-up scan after restart. Correctness is a function of the canonical
    read model at scan time — not of how many ticks were missed."""

    async def test_one_missed_tick_one_coalesced_scan_after_restart(self, scan_engine) -> None:
        # Scheduler "down" for ~30 s (a misfire — any downtime ≥ 1 tick).
        # The restart produces ONE coalesced scan that covers the missed tick
        # and re-discovers overdue SLAs from the canonical state.
        reader = FakeReader([make_candidate(due_date=_yesterday())])
        await seed_bootstrap(scan_engine, anchor=_past(30))
        state = _FakeLockState()

        b = make_worker(scan_engine, label="B", lock=make_lock("B", state), reader=reader)
        try:
            await make_leader(b)
            result = await b.runtime.reconcile_now()
            assert result is not None and result.added == 1  # restored from canonical
            await fire_scheduled_job(b)  # ONE coalesced catch-up fire
            await b.session.commit()

            rows = await all_executions(scan_engine)
            assert len(rows) == 1  # one scan, not one per missed tick
            assert rows[0]["status"] == ExecutionAttemptStatus.PENDING.value

            dispatch = await b.runtime.dispatch_now()
            assert dispatch is not None and dispatch.claimed == 1 and dispatch.succeeded == 1
            assert b.reader.calls != []  # the coalesced scan actually ran
            assert len(b.emitter.emitted) == 1  # and detected the overdue SLA
        finally:
            await b.close()

    async def test_many_missed_ticks_coalesce_into_one_scan(self, scan_engine) -> None:
        # Hours of downtime (dozens of missed 15-min ticks) → the restart
        # yields EXACTLY ONE durable occurrence (ID2 on the persisted
        # anchor), never one execution per missed tick.
        await seed_bootstrap(scan_engine, anchor=_past(60 * 60 * 5))
        state = _FakeLockState()

        b = make_worker(scan_engine, label="B", lock=make_lock("B", state))
        try:
            await make_leader(b)
            assert await b.runtime.reconcile_now() is not None
            await fire_scheduled_job(b)
            await b.session.commit()
            rows = await all_executions(scan_engine)
            assert len(rows) == 1
        finally:
            await b.close()

    async def test_restart_after_hours_detects_canonical_state(self, scan_engine) -> None:
        # Hours of downtime → restart → the catch-up scan detects EVERY
        # overdue SLA present in the canonical read model (reader), regardless
        # of how many ticks were missed.
        second_sla = uuid4()
        reader = FakeReader(
            [
                make_candidate(due_date=_yesterday(), sla_id=SLA_A),
                make_candidate(due_date=_yesterday(), sla_id=second_sla),
            ]
        )
        await seed_bootstrap(scan_engine, anchor=_past(60 * 60 * 5))
        state = _FakeLockState()
        w = make_worker(scan_engine, label="W", lock=make_lock("W", state), reader=reader)
        try:
            await make_leader(w)
            await w.runtime.reconcile_now()
            await fire_scheduled_job(w)
            await w.session.commit()
            dispatch = await w.runtime.dispatch_now()
            assert dispatch is not None and dispatch.claimed == 1 and dispatch.succeeded == 1
            assert len(w.emitter.emitted) == 2
        finally:
            await w.close()

    async def test_restart_after_days_detects_canonical_state(self, scan_engine) -> None:
        # Days of downtime → restart → still detected: the scan recomputes
        # from canonical state, it never "runs out" of catch-up window (M8:
        # no window for scan-based recompute).
        reader = FakeReader([make_candidate(due_date=_yesterday())])
        await seed_bootstrap(scan_engine, anchor=_past(60 * 60 * 24 * 3))
        state = _FakeLockState()
        w = make_worker(scan_engine, label="W", lock=make_lock("W", state), reader=reader)
        try:
            await make_leader(w)
            await w.runtime.reconcile_now()
            await fire_scheduled_job(w)
            await w.session.commit()
            dispatch = await w.runtime.dispatch_now()
            assert dispatch is not None and dispatch.succeeded == 1
            assert len(w.emitter.emitted) == 1
        finally:
            await w.close()

    async def test_correctness_from_canonical_state_not_tick_history(self, scan_engine) -> None:
        # T6: breach recompute comes from deal_slas at scan time, NEVER from
        # next_run_at. A STALE persisted anchor (stuck tick) still detects —
        # the occurrence key may be stale, the DETECTION is not.
        reader = FakeReader([make_candidate(due_date=_yesterday())])
        await seed_bootstrap(scan_engine, anchor=FIXED_NOW)
        stale = FIXED_NOW - timedelta(days=2)
        s = await new_session(scan_engine)
        try:
            await SQLAlchemyAutomationScheduleRepository(s).update_next_run_at(
                SLA_SCAN_SCHEDULE_KEY, expected_next_run_at=FIXED_NOW, next_run_at=stale
            )
            await s.commit()
        finally:
            await s.close()

        state = _FakeLockState()
        w = make_worker(scan_engine, label="W", lock=make_lock("W", state), reader=reader)
        try:
            await make_leader(w)
            await w.runtime.reconcile_now()
            await fire_scheduled_job(w)
            await w.session.commit()
            rows = await all_executions(scan_engine)
            assert len(rows) == 1
            # The occurrence WAS anchored at the stale next_run_at…
            assert stale.strftime("%Y%m%dT%H%M%SZ") in rows[0]["job_key"]
            # …yet the scan still detects the overdue SLA (canonical state).
            dispatch = await w.runtime.dispatch_now()
            assert dispatch is not None and dispatch.succeeded == 1
            assert len(w.emitter.emitted) == 1
        finally:
            await w.close()

    async def test_duplicate_restart_callback_still_one_occurrence(self, scan_engine) -> None:
        # A restart that re-delivers the same fire twice (APScheduler
        # coalesce + duplicate callback) → exactly ONE durable occurrence
        # (ID2 UNIQUE(job_key, attempt)).
        await seed_bootstrap(scan_engine, anchor=FIXED_NOW)
        state = _FakeLockState()
        w = make_worker(scan_engine, label="W", lock=make_lock("W", state))
        try:
            await make_leader(w)
            await w.runtime.reconcile_now()
            await fire_scheduled_job(w)
            await fire_scheduled_job(w)  # duplicate delivery after restart
            await w.session.commit()
            assert len(await all_executions(scan_engine)) == 1
        finally:
            await w.close()

    async def test_large_backlog_bounded_batches_across_executions(self, scan_engine) -> None:
        # A huge overdue backlog is processed in BOUNDED batches per
        # execution (plan §7.3: batch × max_batches caps one run); the rest
        # stays for the NEXT scan execution (S5 tick advances the canonical
        # anchor — M8 recompute — so the next fire is a NEW occurrence).
        # No unbounded run, no duplicates across executions.
        candidates = [make_candidate(due_date=_yesterday(), sla_id=uuid4()) for _ in range(8)]
        reader = FakeReader(candidates)
        emitter = CasEmitter(reader)
        anchor1 = _past()
        await seed_bootstrap(scan_engine, anchor=anchor1)
        state = _FakeLockState()
        w = make_worker(
            scan_engine,
            label="W",
            lock=make_lock("W", state),
            reader=reader,
            scan_emitter_override=emitter,
            scan_batch_size=2,
            scan_max_batches=3,
        )
        try:
            await make_leader(w)
            await w.runtime.reconcile_now()
            await fire_scheduled_job(w)
            await w.session.commit()
            first = await w.runtime.dispatch_now()
            assert first is not None and first.succeeded == 1
            assert len(emitter.emitted) == 6  # bounded: 3 batches × 2 in run 1

            # M8 live: the dispatcher auto-advanced the persisted anchor to
            # the next interval window after the first fire (plan §9). Assert
            # the advance, then re-anchor into the PAST so the next fire is a
            # NEW, immediately-claimable occurrence (a future anchor would be
            # persisted but not claimable — claimed=0).
            row = await schedule_row(scan_engine)
            assert row is not None and row.next_run_at is not None
            assert row.next_run_at >= anchor1 + timedelta(
                seconds=SLA_SCAN_INTERVAL_SECONDS
            )  # auto-advanced per interval
            await w.schedule_repo.update_next_run_at(
                SLA_SCAN_SCHEDULE_KEY,
                expected_next_run_at=row.next_run_at,
                next_run_at=_past(30),  # distinct past instant → new occurrence key
            )
            await w.session.commit()
            assert await w.runtime.reconcile_now() is not None  # re-anchor local job
            await fire_scheduled_job(w)
            await w.session.commit()
            second = await w.runtime.dispatch_now()
            assert second is not None and second.succeeded == 1

            assert len(emitter.emitted) == 8  # drained, no duplicates
            rows = await all_executions(scan_engine)
            assert len(rows) == 2  # two distinct occurrences
        finally:
            await w.close()


# ---------------------------------------------------------------------------
# 8. Recovery (S6) — crash points + per-item isolation + DLQ (P6d)
# ---------------------------------------------------------------------------


class TestRecoveryAndIsolation:
    async def test_crash_after_occurrence_creation_next_leader_dispatch_claims(
        self, scan_engine
    ) -> None:
        # A persists the durable occurrence then dies BEFORE claiming. The
        # next leader restores the schedule (I21a), claims and executes the
        # PENDING occurrence — exactly one success, no stuck claims.
        await seed_bootstrap(scan_engine, anchor=_past())
        state = _FakeLockState()

        a = make_worker(scan_engine, label="A", lock=make_lock("A", state))
        try:
            await make_leader(a)
            await a.runtime.reconcile_now()
            await fire_scheduled_job(a)
            await a.session.commit()
            state.holder = None  # crash before claim — the advisory lock dies
        finally:
            await a.close()

        # The occurrence was persisted but never claimed.
        rows = await all_executions(scan_engine)
        assert len(rows) == 1
        assert rows[0]["status"] == ExecutionAttemptStatus.PENDING.value

        b = make_worker(scan_engine, label="B", lock=make_lock("B", state))
        try:
            await make_leader(b)
            await b.runtime.reconcile_now()
            dispatch = await b.runtime.dispatch_now()
            assert dispatch is not None and dispatch.claimed == 1 and dispatch.succeeded == 1
            rows = await all_executions(scan_engine)
            assert len(rows) == 1
            assert rows[0]["status"] == ExecutionAttemptStatus.SUCCEEDED.value
            assert await stuck_claims(scan_engine) == []
        finally:
            await b.close()

    async def test_crash_mid_batch_idempotent_next_scan_picks_up_rest(self, scan_engine) -> None:
        # The scan commits per-SLA breaches (CAS-marking reader) and then
        # CRASHES mid-batch (transient failure on the 2nd emit). The S6
        # boundary classifies it retryable → attempt+1 → the next execution
        # re-scans: already-created breaches are idempotent (status CAS),
        # unprocessed SLA rows are picked up. 3 distinct breaches total.
        candidates = [
            make_candidate(due_date=_yesterday(), sla_id=uuid4()),
            make_candidate(due_date=_yesterday(), sla_id=uuid4()),
            make_candidate(due_date=_yesterday(), sla_id=uuid4()),
        ]
        reader = FakeReader(candidates)
        emitter = FailAfterEmitter(reader, fail_after=1)
        await seed_bootstrap(scan_engine, anchor=_past())
        state = _FakeLockState()
        w = make_worker(
            scan_engine, label="W", lock=make_lock("W", state), reader=reader, scan_emitter_override=emitter
        )
        try:
            await make_leader(w)
            await w.runtime.reconcile_now()
            await fire_scheduled_job(w)
            await w.session.commit()

            first = await w.runtime.dispatch_now()
            assert first is not None and first.retryable_failed == 1  # crash mid-batch
            assert len(emitter.emitted) == 1  # first breach committed before the crash
            rows = await all_executions(scan_engine)
            assert rows[0]["status"] == ExecutionAttemptStatus.RETRYABLE_FAILED.value
            assert len(rows) == 2  # history row + attempt+1 (same tx)

            # Harness fix: the attempt+1 row carries the DEFAULT R1 backoff
            # (60 s — the execution service resolves the policy from the
            # work's retry_policy_key, which the scan work never sets).
            # Re-date the retry row into the past (ZERO_DELAY equivalent)
            # so the follow-up dispatch claims it immediately.
            s = await new_session(scan_engine)
            await s.execute(
                text(
                    "UPDATE automation.automation_job_executions SET next_attempt_at = :due "
                    "WHERE status = :pending"
                ),
                {"due": _past(30), "pending": ExecutionAttemptStatus.PENDING.value},
            )
            await s.commit()
            await s.close()

            await asyncio.sleep(1.1)  # SQLite second-precision claim boundary

            second = await w.runtime.dispatch_now()
            assert second is not None and second.succeeded == 1
            # Idempotent re-scan: c1 skipped (already breached), c2+c3 new.
            assert len(emitter.emitted) == 3
            assert len({c.sla_id for c, _ in emitter.emitted}) == 3  # distinct breaches
            rows = await all_executions(scan_engine)
            successes = [r for r in rows if r["status"] == ExecutionAttemptStatus.SUCCEEDED.value]
            assert len(successes) == 1
            assert await stuck_claims(scan_engine) == []
        finally:
            await w.close()

    async def test_permanent_scan_infrastructure_failure_goes_to_dlq(self, scan_engine) -> None:
        # A scan infrastructure failure that can NEVER succeed on retry
        # (PERMANENT_DEPENDENCY_REJECTION) → PERMANENTLY_FAILED + one DLQ row
        # (ID7 UNIQUE(job_key)) — no retry loop, visible poison (R2).
        reader = PoisonReader()
        await seed_bootstrap(scan_engine, anchor=_past())
        state = _FakeLockState()
        w = make_worker(scan_engine, label="W", lock=make_lock("W", state), reader=reader)
        try:
            await make_leader(w)
            await w.runtime.reconcile_now()
            await fire_scheduled_job(w)
            await w.session.commit()
            dispatch = await w.runtime.dispatch_now()
            assert dispatch is not None and dispatch.permanently_failed == 1

            rows = await all_executions(scan_engine)
            assert rows[0]["status"] == ExecutionAttemptStatus.PERMANENTLY_FAILED.value
            dlq = await all_dead_letters(scan_engine)
            assert len(dlq) == 1
            assert dlq[0]["job_key"] == rows[0]["job_key"]
            assert dlq[0]["job_type"] == WorkType.SLA_OVERDUE_SCAN.value
            assert dlq[0]["last_error_type"] == FailureClassification.PERMANENT_DEPENDENCY_REJECTION.value
            assert dlq[0]["organization_id"] is None  # O6: system-wide occurrence
            assert await stuck_claims(scan_engine) == []
        finally:
            await w.close()

    async def test_invalid_sla_and_deal_records_do_not_fail_batch(self, scan_engine) -> None:
        # Per-item isolation: one invalid/unsatisfiable SLA row never fails
        # the whole scan. Mixed batch: valid overdue → emitted; org-less deal
        # (DealRef(org=None) → scan.py O2 branch) → skip + audit; missing
        # deal → skip + audit; completed SLA → skip; future-due (I19 defense)
        # → skip. The scan SUCCEEDS.
        valid_id = SLA_A
        orgless_deal_id = uuid4()  # EXISTS in the gateway with org=None (O2)
        orgless_id = uuid4()
        missing_deal_id = uuid4()
        completed_id = uuid4()
        future_id = uuid4()
        today = datetime.now(timezone.utc).date()
        candidates = [
            make_candidate(due_date=_yesterday(), sla_id=valid_id, deal_id=DEAL_A),
            SLAScanCandidate(
                sla_id=orgless_id, deal_id=orgless_deal_id, stage_key="stage", sla_type="stage",
                due_date=_yesterday(), status="pending",
            ),
            SLAScanCandidate(
                sla_id=missing_deal_id, deal_id=uuid4(), stage_key="stage", sla_type="stage",
                due_date=_yesterday(), status="pending",
            ),
            SLAScanCandidate(
                sla_id=completed_id, deal_id=DEAL_A, stage_key="stage", sla_type="stage",
                due_date=_yesterday(), status="completed",
            ),
            SLAScanCandidate(
                sla_id=future_id, deal_id=DEAL_A, stage_key="stage", sla_type="stage",
                due_date=today, status="pending",  # not breached (I19: due_date < today)
            ),
        ]
        reader = FakeReader(candidates, filter_by_date=False)  # let the handler-level I19 defense do its job
        await seed_bootstrap(scan_engine, anchor=_past())
        state = _FakeLockState()
        w = make_worker(
            scan_engine, label="W", lock=make_lock("W", state), reader=reader,
            deals=FakeDealGateway({DEAL_A: ORG_A, orgless_deal_id: None}),
        )
        try:
            await make_leader(w)
            await w.runtime.reconcile_now()
            await fire_scheduled_job(w)
            await w.session.commit()
            dispatch = await w.runtime.dispatch_now()
            assert dispatch is not None and dispatch.claimed == 1 and dispatch.succeeded == 1

            assert len(w.emitter.emitted) == 1
            assert w.emitter.emitted[0][0].sla_id == valid_id
            events = {e.event_name for e in w.audit.entries}
            assert "automation_skip_no_org" in events  # org-less deal audited
            assert "sla_scan_skip_no_deal" in events  # missing deal audited
            assert "sla_scan_completed" in events
        finally:
            await w.close()


# ---------------------------------------------------------------------------
# 9. R5 closure (P6d) — Gate G5 evidence walk + idempotency + rollback
# ---------------------------------------------------------------------------


class TestR5Closure:
    async def test_legacy_checker_is_not_an_active_periodic_path(self) -> None:
        # R5 root cause recap: the legacy checker was REGISTERED but never
        # scheduled. P6c retired the registration behind the guard; the guard
        # truth table proves the legacy path can never compete with the scan.
        import importlib
        import sys
        from pathlib import Path

        repo_root = Path(__file__).resolve().parents[4]
        for p in (str(repo_root), str(repo_root / "backend")):
            if p not in sys.path:
                sys.path.insert(0, p)
        main = importlib.import_module("main")
        guard = main.legacy_sla_checker_registration_enabled
        # Default (both flags OFF): nothing registered — R5 stays open until
        # the scan is turned on (no silent behavior change).
        assert guard(legacy_checker_enabled=False, sla_scan_enabled=False) is False
        # Rollback path (pre-retirement): legacy ON, scan OFF.
        assert guard(legacy_checker_enabled=True, sla_scan_enabled=False) is True
        # New path authoritative: legacy NEVER registers while the scan is ON.
        assert guard(legacy_checker_enabled=True, sla_scan_enabled=True) is False
        assert guard(legacy_checker_enabled=False, sla_scan_enabled=True) is False

    async def test_r5_closure_full_chain_walk(self, scan_engine) -> None:
        # Gate G5 shape (plan §18): persisted canonical schedule → S5 leader
        # reconciliation → leader fire → durable occurrence → S6 execution →
        # overdue SLA detected → breach work created → RESTART still detects
        # → no duplicate on repeated scan.
        reader = FakeReader([make_candidate(due_date=_yesterday())])
        emitter = CasEmitter(reader)
        anchor1 = _past()
        await seed_bootstrap(scan_engine, anchor=anchor1)
        state = _FakeLockState()

        a = make_worker(scan_engine, label="A", lock=make_lock("A", state), reader=reader, scan_emitter_override=emitter)
        try:
            await make_leader(a)
            row = await schedule_row(scan_engine)
            assert row is not None and row.is_active is True  # canonical persisted schedule
            result = await a.runtime.reconcile_now()
            assert result is not None and result.added == 1  # reconciles into APScheduler
            assert a.scheduler.get_job(local_job_id(SLA_SCAN_SCHEDULE_KEY)) is not None
            await fire_scheduled_job(a)  # leader fires occurrence
            await a.session.commit()
            rows = await all_executions(scan_engine)
            assert len(rows) == 1 and rows[0]["status"] == ExecutionAttemptStatus.PENDING.value
            dispatch = await a.runtime.dispatch_now()  # S6 execution path runs
            assert dispatch is not None and dispatch.claimed == 1 and dispatch.succeeded == 1
            assert len(emitter.emitted) == 1  # overdue SLA detected
            rows = await all_executions(scan_engine)
            assert rows[0]["status"] == ExecutionAttemptStatus.SUCCEEDED.value  # breach work created
            assert rows[0]["work_id"] == SLA_SCAN_SCHEDULE_KEY
            state.holder = None  # restart
        finally:
            await a.close()

        # RESTART: a NEW overdue SLA goes rotten during downtime → the
        # restarted leader's catch-up scan still detects it (canonical state).
        second = uuid4()
        reader._store.append(
            SLAScanCandidate(
                sla_id=second, deal_id=DEAL_A, stage_key="stage", sla_type="stage",
                due_date=_yesterday(), status="pending",
            )
        )
        b = make_worker(scan_engine, label="B", lock=make_lock("B", state), reader=reader, scan_emitter_override=emitter)
        try:
            await make_leader(b)
            # M8 live: A's fire auto-advanced the persisted anchor to the next
            # interval window (plan §9) — assert the advance, then re-anchor
            # into the PAST so the restarted leader's catch-up fire is a NEW,
            # immediately-claimable occurrence.
            row = await schedule_row(scan_engine)
            assert row is not None and row.next_run_at is not None
            assert row.next_run_at >= anchor1 + timedelta(
                seconds=SLA_SCAN_INTERVAL_SECONDS
            )  # auto-advanced per interval
            await b.schedule_repo.update_next_run_at(
                SLA_SCAN_SCHEDULE_KEY,
                expected_next_run_at=row.next_run_at,
                next_run_at=_past(30),  # distinct past instant → new occurrence key
            )
            await b.session.commit()
            assert await b.runtime.reconcile_now() is not None  # restored from canonical
            await fire_scheduled_job(b)
            await b.session.commit()
            dispatch = await b.runtime.dispatch_now()
            assert dispatch is not None and dispatch.succeeded == 1
            # Exactly ONE new breach — the previously-emitted one is not
            # re-emitted (status CAS, idempotent repeated scan).
            assert len(emitter.emitted) == 2
            assert {c.sla_id for c, _ in emitter.emitted} == {SLA_A, second}
        finally:
            await b.close()

    async def test_repeated_scan_no_duplicate_breach(self, scan_engine) -> None:
        # Two full scan executions over the same overdue SLA → exactly ONE
        # breach (per-SLA status CAS: at most once per SLA lifetime).
        reader = FakeReader([make_candidate(due_date=_yesterday())])
        emitter = CasEmitter(reader)
        anchor1 = _past()
        await seed_bootstrap(scan_engine, anchor=anchor1)
        state = _FakeLockState()
        w = make_worker(scan_engine, label="W", lock=make_lock("W", state), reader=reader, scan_emitter_override=emitter)
        try:
            await make_leader(w)
            await w.runtime.reconcile_now()
            await fire_scheduled_job(w)
            await w.session.commit()
            first = await w.runtime.dispatch_now()
            assert first is not None and first.succeeded == 1
            assert len(emitter.emitted) == 1

            # M8 live: the dispatcher auto-advanced the persisted anchor to
            # the next interval window after the first fire (plan §9). Assert
            # the advance, then re-anchor into the PAST so the second scan is
            # a NEW, immediately-claimable occurrence.
            row = await schedule_row(scan_engine)
            assert row is not None and row.next_run_at is not None
            assert row.next_run_at >= anchor1 + timedelta(
                seconds=SLA_SCAN_INTERVAL_SECONDS
            )  # auto-advanced per interval
            await w.schedule_repo.update_next_run_at(
                SLA_SCAN_SCHEDULE_KEY,
                expected_next_run_at=row.next_run_at,
                next_run_at=_past(30),  # distinct past instant → new occurrence key
            )
            await w.session.commit()
            await w.runtime.reconcile_now()
            await fire_scheduled_job(w)
            await w.session.commit()
            second = await w.runtime.dispatch_now()
            assert second is not None and second.succeeded == 1
            assert len(emitter.emitted) == 1  # NO duplicate on repeated scan
        finally:
            await w.close()

    async def test_rollback_flag_disables_new_scan_safely(self, scan_engine) -> None:
        # Rollback: turn the scan flag OFF → the canonical row deactivates →
        # the reconciler schedules NOTHING and the dispatch loop claims
        # NOTHING (no silent scanning). Re-enabling reactivates (CAS) — the
        # same safe flow as the forward enablement.
        await seed_bootstrap(
            scan_engine, flags=_runtime_flags(sla_scan_enabled=False), anchor=_past()
        )
        row = await schedule_row(scan_engine)
        assert row is not None and row.is_active is False

        state = _FakeLockState()
        w = make_worker(scan_engine, label="W", lock=make_lock("W", state), reader=FakeReader([make_candidate(due_date=_yesterday())]))
        try:
            await make_leader(w)
            result = await w.runtime.reconcile_now()
            assert result is not None and result.added == 0
            assert w.scheduler.get_job(local_job_id(SLA_SCAN_SCHEDULE_KEY)) is None
            assert await w.runtime.dispatch_now() is not None
            assert await all_executions(scan_engine) == []  # nothing fired

            # Re-enable (operator turns the flag back on) → reactivates.
            activated = await seed_bootstrap(
                scan_engine, flags=_runtime_flags(), anchor=_past()
            )
            assert activated.activated is True and activated.is_active is True
            await w.runtime.reconcile_now()
            assert w.scheduler.get_job(local_job_id(SLA_SCAN_SCHEDULE_KEY)) is not None
        finally:
            await w.close()
