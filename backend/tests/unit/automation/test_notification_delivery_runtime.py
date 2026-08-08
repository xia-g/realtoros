"""B5 ND4 — notification delivery runtime: gating, bounded loops, E2E flows.

Runs on FILE-BACKED SQLite (aiosqlite + NullPool + ATTACH ``automation``
schema — same harness as the S6 claiming / ND2 / ND3 delivery tests): commits
are real and visible to every session, so the E2E chains (claim → resolve →
provider send → ack; recovery re-queue) are proven.

Coverage (ND4 checklist):
- hard dependency matrix: partial enablement is impossible (missing env list)
- dispatch/recovery loop gating: not leader / delivery disabled / claiming
  disabled / recovery disabled → EXPLICIT skipped_reason, never a silent drop
- bounded cycle: one ``run_once`` = one batch (no loop, batch clamped >= 1)
- runtime facade gating: dispatch_now/recover_now → None when scheduler off /
  loop not wired / follower; leader + enabled → runs
- APScheduler bootstrap (internal jobs) + backstop ticks never raise
- acquire/release lifecycle (leader election start/stop, idempotent)
- E2E: reminder → request → delivery → sent (StubProvider, outbox events)
- E2E: escalation path (EscalationService → notification → delivery → sent)
- E2E: SLA breach path through SLABreachB5Adapter (sla.breached → S6
  ESCALATION execution → notification → delivery → sent)
- E2E: transient → retry → success (attempt 1 retryable, attempt 2 sent)
- E2E: permanent failure → terminal (no retry cycle)
- E2E: accepted-then-crash → retry reuses the SAME provider idempotency key →
  no duplicate send (stub provider-side dedup, sent_count stays 1)
- E2E: cancellation (cancel_notification CAS → notification.cancelled; the
  cancelled request is never claimable)
- E2E: delivery disabled → requests accumulate safely (pending, no attempts,
  no provider calls)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from sqlalchemy import event, select, text, update
from sqlalchemy.dialects.postgresql import JSONB, UUID as PG_UUID
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.pool import NullPool

# ---------------------------------------------------------------------------
# SQLite dialect overrides (test harness only)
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
from backend.models.automation_dead_letter import AutomationDeadLetter  # noqa: E402
from backend.models.automation_escalation import AutomationEscalation  # noqa: E402
from backend.models.automation_job_execution import AutomationJobExecution  # noqa: E402
from backend.models.automation_reminder import AutomationReminder  # noqa: E402
from backend.models.automation_schedule import AutomationSchedule  # noqa: E402
from backend.core.integration_event import IntegrationEvent  # noqa: E402
from backend.infrastructure.automation.adapters import (  # noqa: E402
    SQLAlchemyAutomationEscalationEventEmitter,
    SQLAlchemyNotificationDeliveryEventEmitter,
    SQLAlchemyTransaction,
)
from backend.infrastructure.automation.composition import (  # noqa: E402
    build_automation_composition,
)
from backend.infrastructure.automation.notification_gateway import (  # noqa: E402
    SQLAlchemyNotificationGateway,
)
from backend.infrastructure.automation.notification_providers import (  # noqa: E402
    StubNotificationProvider,
    StubProviderBehavior,
    make_stub_registry,
)
from backend.infrastructure.automation.repositories.escalation_repository import (  # noqa: E402
    SQLAlchemyAutomationEscalationRepository,
)
from backend.infrastructure.automation.repositories.notification_delivery_repository import (  # noqa: E402
    SQLAlchemyNotificationDeliveryRepository,
)
from backend.infrastructure.consumers.sla_breach_adapter import (  # noqa: E402
    SLABreachB5Adapter,
    SLABreachB5Status,
)
from backend.services.automation.domain.primitives import (  # noqa: E402
    CausationId,
    CorrelationId,
    IdempotencyKey,
    OrganizationId,
)
from backend.services.automation.dispatch import ExecutionDispatchLoop  # noqa: E402
from backend.services.automation.escalation_service import EscalationService  # noqa: E402
from backend.services.automation.leadership import LeaderElection  # noqa: E402
from backend.services.automation.notification_delivery_runtime import (  # noqa: E402
    INTERNAL_JOB_ID_DELIVERY_DISPATCH,
    INTERNAL_JOB_ID_DELIVERY_RECOVERY,
    NotificationDeliveryDependencyMatrix,
    NotificationDeliveryDispatchCycle,
    NotificationDeliveryDispatchLoop,
    NotificationDeliveryDispatchSkipReason,
    NotificationDeliveryRecoveryCycle,
    NotificationDeliveryRecoveryLoop,
    NotificationDeliveryRecoverySkipReason,
    NotificationDeliveryRuntime,
    NotificationDeliveryRuntimeFlags,
    evaluate_notification_delivery_dependencies,
)
from backend.services.automation.notification_delivery_service import (  # noqa: E402
    DeliveryExecutionResult,
    DeliveryRecoveryResult,
    NotificationDeliveryFeatureFlags,
    NotificationDeliveryService,
)
from backend.services.automation.notification_events import (  # noqa: E402
    EVENT_NOTIFICATION_CANCELLED,
    EVENT_NOTIFICATION_CLAIMED,
    EVENT_NOTIFICATION_SENT,
)
from backend.services.automation.observability import AutomationMetrics  # noqa: E402
from backend.services.automation.recipient_resolution import (  # noqa: E402
    RecipientContact,
)

E2E_TABLES = [
    Notification.__table__,
    NotificationDeliveryAttempt.__table__,
    AutomationJobExecution.__table__,
    AutomationDeadLetter.__table__,
    AutomationSchedule.__table__,
    AutomationEscalation.__table__,
    AutomationReminder.__table__,
]

# event_outbox is created with harness DDL (not create_all): the ORM model's
# ``created_at`` default is Python-side only, while the emitters INSERT raw
# SQL relying on the production server DEFAULT now() — the harness mirrors
# the frozen migration 035 shape with a NULLABLE created_at (same convention
# as test_recovery_service.py's OUTBOX_DDL).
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

ORG_A = uuid4()
ORG_B = uuid4()
USER = uuid4()
SYSTEM_USER_ID = uuid4()
DEAL_ID = UUID("11111111-1111-1111-1111-111111111111")
SLA_ID = UUID("22222222-2222-2222-2222-222222222222")
STAGE = "DOCUMENT_COLLECTION"
EMAIL = "agent@example.com"
PHONE = "+799****1122"
NOW = datetime(2026, 8, 7, 12, 0, 0, tzinfo=timezone.utc)


def utc(iso: str) -> datetime:
    return datetime.fromisoformat(iso).astimezone(timezone.utc)


def ensure_utc(dt: datetime | None) -> datetime | None:
    if dt is None or dt.tzinfo is not None:
        return dt
    return dt.replace(tzinfo=timezone.utc)


# ---------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------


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


class FakeAuditWriter:
    def __init__(self) -> None:
        self.entries: list = []

    async def write(self, entry) -> None:
        self.entries.append(entry)


class FakeTaskOrchestrator:
    """S1 double — idempotent create_task on job_key (ID5)."""

    def __init__(self) -> None:
        self.tasks: dict[str, UUID] = {}
        self.create_calls: list[dict] = []

    async def create_task(self, **kwargs) -> UUID:
        self.create_calls.append(kwargs)
        job_key = kwargs["job_key"].value
        existing = self.tasks.get(job_key)
        if existing is not None:
            return existing
        task_id = uuid4()
        self.tasks[job_key] = task_id
        return task_id


class FrozenClock:
    def __init__(self, now: datetime = NOW) -> None:
        self._now = now

    def now(self) -> datetime:
        return self._now


class FakeDeliveryService:
    """Delivery service double — records calls for gating/bounded tests."""

    def __init__(
        self,
        *,
        delivery_enabled: bool = True,
        claiming_enabled: bool = True,
        recovery_enabled: bool = True,
        raise_on_dispatch: Exception | None = None,
        raise_on_recovery: Exception | None = None,
    ) -> None:
        self.delivery_enabled = delivery_enabled
        self.claiming_enabled = claiming_enabled
        self.recovery_enabled = recovery_enabled
        self.raise_on_dispatch = raise_on_dispatch
        self.raise_on_recovery = raise_on_recovery
        self.dispatch_calls: list[int] = []
        self.recovery_calls: list[int] = []

    async def execute_due_notifications(
        self, batch_size, worker_id=None, *, lease_seconds=300, now=None
    ) -> DeliveryExecutionResult:
        self.dispatch_calls.append(batch_size)
        if self.raise_on_dispatch is not None:
            raise self.raise_on_dispatch
        return DeliveryExecutionResult(claimed=0)

    async def recover_expired(
        self, batch_size, recovery_worker_id=None, *, now=None
    ) -> DeliveryRecoveryResult:
        self.recovery_calls.append(batch_size)
        if self.raise_on_recovery is not None:
            raise self.raise_on_recovery
        return DeliveryRecoveryResult()


class _FakeLockState:
    def __init__(self) -> None:
        self.holder: str | None = None


class _FakeAdvisoryLock:
    """Minimal non-blocking advisory lock double (leader election S5a)."""

    def __init__(self, *, lock_key: int = 424242, state: _FakeLockState | None = None) -> None:
        self.lock_key = lock_key
        self.state = state or _FakeLockState()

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
        self.state.holder = None

    async def close(self) -> None:
        pass


def _make_election(*, leader: bool) -> LeaderElection:
    state = _FakeLockState()
    if not leader:
        state.holder = "other-worker"
    return LeaderElection(_FakeAdvisoryLock(state=state), lock_key=424242)


async def _make_leader(election: LeaderElection) -> None:
    """Deterministic single-step acquisition (manual-tick convention)."""
    await election.tick()
    assert election.is_leader is True


class FakeJobScheduler:
    """``JobScheduler`` seam double — records registrations + lifecycle."""

    def __init__(self) -> None:
        self.jobs: dict[str, dict] = {}
        self.start_calls = 0
        self.shutdown_calls: list[bool] = []

    def get_jobs(self) -> list[object]:
        return list(self.jobs.values())

    def add_job(self, func, trigger=None, *, id=None, name=None, args=None, **kwargs) -> object:  # noqa: A002
        record = dict(id=id, name=name, func=func, trigger=trigger, args=args, **kwargs)
        self.jobs[id] = record
        return record

    def remove_job(self, job_id: str) -> None:
        self.jobs.pop(job_id, None)

    def start(self) -> None:
        self.start_calls += 1

    def shutdown(self, wait: bool = True) -> None:
        self.shutdown_calls.append(wait)


# ---------------------------------------------------------------------------
# Harness (file-backed SQLite, real COMMIT semantics)
# ---------------------------------------------------------------------------


@pytest_asyncio.fixture
async def runtime_engine(tmp_path):
    automation_db = tmp_path / "nd4_automation.db"
    eng = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path}/nd4_main.db", poolclass=NullPool
    )

    @event.listens_for(eng.sync_engine, "connect")
    def _attach_automation(dbapi_conn, _record):  # noqa: ARG001
        dbapi_conn.execute(f"ATTACH DATABASE '{automation_db}' AS automation")

    async with eng.begin() as conn:
        await conn.run_sync(lambda c: Base.metadata.create_all(c, tables=E2E_TABLES))
        await conn.execute(text(OUTBOX_DDL))
    yield eng
    await eng.dispose()


async def new_session(eng) -> AsyncSession:
    return AsyncSession(bind=eng, expire_on_commit=False)


async def seed_notification(
    eng,
    *,
    org: UUID | None = ORG_A,
    user_id: UUID | None = USER,
    status: str = "pending",
    title: str = "t",
    body: str | None = "b",
    notification_type: str = "reminder.sla_warning",
    **overrides,
) -> UUID:
    s = await new_session(eng)
    n = Notification(
        organization_id=org,
        user_id=user_id,
        notification_type=notification_type,
        title=title,
        body=body,
        payload={"k": "v"},
        status=status,
        dedup_key=f"reminder:send:{uuid4()}",
        source_aggregate_type="reminder",
        source_aggregate_id=uuid4(),
        causation_id="cause-1",
        correlation_id="corr-1",
        requested_at=NOW,
        **overrides,
    )
    s.add(n)
    await s.commit()
    nid = n.id
    await s.close()
    return nid


def _delivery_service(
    session,
    *,
    provider: StubNotificationProvider | None = None,
    contact_reader=None,
    delivery: bool = True,
    claiming: bool = True,
    recovery: bool = True,
    system_user_id: UUID | None = SYSTEM_USER_ID,
) -> NotificationDeliveryService:
    stub = provider or StubNotificationProvider()
    return NotificationDeliveryService(
        repository=SQLAlchemyNotificationDeliveryRepository(session),
        feature_flags=NotificationDeliveryFeatureFlags(
            delivery_enabled=delivery,
            claiming_enabled=claiming,
            recovery_enabled=recovery,
        ),
        provider_registry=make_stub_registry(stub),
        contact_reader=contact_reader or contacts_reader(default_contact()),
        system_user_id=system_user_id,
        event_emitter=SQLAlchemyNotificationDeliveryEventEmitter(session),
    )


def _flags(
    *,
    scheduler: bool = True,
    delivery: bool = True,
    claiming: bool = True,
    recovery: bool = True,
) -> NotificationDeliveryRuntimeFlags:
    return NotificationDeliveryRuntimeFlags(
        scheduler_enabled=scheduler,
        leader_election_enabled=True,
        reconciliation_enabled=True,
        delivery_enabled=delivery,
        claiming_enabled=claiming,
        recovery_enabled=recovery,
    )


def _runtime(
    service,
    *,
    leader: bool = True,
    flags: NotificationDeliveryRuntimeFlags | None = None,
    dispatch_loop=None,
    recovery_loop=None,
    scheduler=None,
    leader_election=None,
) -> NotificationDeliveryRuntime:
    election = leader_election or _make_election(leader=leader)
    return NotificationDeliveryRuntime(
        leader_election=election,
        flags=flags or _flags(),
        dispatch_loop=dispatch_loop or NotificationDeliveryDispatchLoop(
            delivery_service=service, batch_size=10, worker_id="w:nd"
        ),
        recovery_loop=recovery_loop or NotificationDeliveryRecoveryLoop(
            delivery_service=service, batch_size=10, worker_id="w:nd:recovery"
        ),
        scheduler=scheduler,
        metrics=AutomationMetrics(),
    )


async def _run_dispatch(
    eng,
    *,
    provider: StubNotificationProvider | None = None,
    contact_reader=None,
    delivery: bool = True,
    claiming: bool = True,
    recovery: bool = True,
    leader: bool = True,
    flags: NotificationDeliveryRuntimeFlags | None = None,
):
    """One runtime dispatch pass over a fresh session; returns
    ``(cycle, service, stub)``. Everything is committed by the service."""
    stub = provider or StubNotificationProvider()
    s = await new_session(eng)
    try:
        service = _delivery_service(
            s,
            provider=stub,
            contact_reader=contact_reader,
            delivery=delivery,
            claiming=claiming,
            recovery=recovery,
        )
        runtime = _runtime(service, leader=leader, flags=flags)
        if leader:
            await _make_leader(runtime._election)
        cycle = await runtime.dispatch_now()
    finally:
        await s.close()
    return cycle, service, stub


async def get_parent(eng, nid: UUID) -> Notification | None:
    s = await new_session(eng)
    try:
        result = await s.execute(select(Notification).where(Notification.id == nid))
        return result.scalar_one_or_none()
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


async def count_attempts(eng, nid: UUID | None = None) -> int:
    s = await new_session(eng)
    try:
        stmt = select(NotificationDeliveryAttempt.id)
        if nid is not None:
            stmt = stmt.where(NotificationDeliveryAttempt.notification_id == nid)
        result = await s.execute(stmt)
        return len(result.all())
    finally:
        await s.close()


async def find_notification(eng, *, source_type: str) -> Notification | None:
    s = await new_session(eng)
    try:
        result = await s.execute(
            select(Notification).where(Notification.source_aggregate_type == source_type)
        )
        return result.scalars().first()
    finally:
        await s.close()


async def outbox_event_types(eng) -> list[str]:
    s = await new_session(eng)
    try:
        result = await s.execute(text("SELECT event_type FROM event_outbox"))
        return [str(r[0]) for r in result.all()]
    finally:
        await s.close()


async def advance_next_attempt(eng, nid: UUID, to: datetime | None = None) -> None:
    """Simulate the retry window elapsing (the parent becomes due again)."""
    s = await new_session(eng)
    try:
        await s.execute(
            update(Notification)
            .where(Notification.id == nid)
            .values(next_attempt_at=to or utc("2020-01-01T00:00:00Z"))
        )
        await s.commit()
    finally:
        await s.close()


# ---------------------------------------------------------------------------
# Dependency matrix + loop gating
# ---------------------------------------------------------------------------


class TestDependencyMatrix:
    def test_partial_enablement_blocked_with_missing_env_list(self) -> None:
        """Delivery flag ON without the S5 stack → matrix NOT ok, and the
        missing env vars are named explicitly (no silent partial enablement)."""
        partial = NotificationDeliveryRuntimeFlags(delivery_enabled=True)
        matrix = evaluate_notification_delivery_dependencies(partial)
        assert matrix.ok is False
        assert "AUTOMATION_SCHEDULER_ENABLED" in matrix.missing
        assert "NOTIFICATION_DELIVERY_CLAIMING_ENABLED" in matrix.missing
        assert "NOTIFICATION_DELIVERY_RECOVERY_ENABLED" in matrix.missing

    def test_full_stack_ok(self) -> None:
        flags = _flags()
        matrix = evaluate_notification_delivery_dependencies(flags)
        assert matrix.ok is True
        assert matrix.missing == ()
        assert isinstance(matrix, NotificationDeliveryDependencyMatrix)


class TestDispatchLoopGating:
    @pytest.mark.asyncio
    async def test_not_leader_skips_explicitly(self) -> None:
        fake = FakeDeliveryService()
        loop = NotificationDeliveryDispatchLoop(delivery_service=fake, batch_size=10)
        cycle = await loop.run_once(is_leader=False)
        assert cycle.skipped_reason is NotificationDeliveryDispatchSkipReason.NOT_LEADER
        assert cycle.claimed == 0
        assert fake.dispatch_calls == []  # never touched the service

    @pytest.mark.asyncio
    async def test_disabled_flags_skip_explicitly(self) -> None:
        fake_off = FakeDeliveryService(delivery_enabled=False)
        loop = NotificationDeliveryDispatchLoop(delivery_service=fake_off, batch_size=10)
        cycle = await loop.run_once(is_leader=True)
        assert cycle.skipped_reason is NotificationDeliveryDispatchSkipReason.DELIVERY_DISABLED

        fake_no_claim = FakeDeliveryService(delivery_enabled=True, claiming_enabled=False)
        loop2 = NotificationDeliveryDispatchLoop(delivery_service=fake_no_claim, batch_size=10)
        cycle2 = await loop2.run_once(is_leader=True)
        assert cycle2.skipped_reason is NotificationDeliveryDispatchSkipReason.CLAIMING_DISABLED
        assert fake_off.dispatch_calls == [] and fake_no_claim.dispatch_calls == []

    @pytest.mark.asyncio
    async def test_enabled_loop_runs_one_bounded_batch(self) -> None:
        """One run_once = ONE batch (no loop, no sleep); batch clamped >= 1."""
        fake = FakeDeliveryService()
        loop = NotificationDeliveryDispatchLoop(delivery_service=fake, batch_size=10)
        cycle = await loop.run_once(is_leader=True)
        assert cycle.skipped_reason is None
        assert fake.dispatch_calls == [10]  # exactly one call, batch 10

        tiny = FakeDeliveryService()
        loop_tiny = NotificationDeliveryDispatchLoop(delivery_service=tiny, batch_size=0)
        await loop_tiny.run_once(is_leader=True)
        assert tiny.dispatch_calls == [1]  # clamped to >= 1

        assert loop.enabled is True


class TestRecoveryLoopGating:
    @pytest.mark.asyncio
    async def test_gating_and_bounded(self) -> None:
        fake = FakeDeliveryService()
        loop = NotificationDeliveryDispatchLoop(delivery_service=fake, batch_size=10)
        recovery = NotificationDeliveryRecoveryLoop(delivery_service=fake, batch_size=10)

        # follower → explicit skip
        cycle = await recovery.run_once(is_leader=False)
        assert cycle.skipped_reason is NotificationDeliveryRecoverySkipReason.NOT_LEADER
        assert fake.recovery_calls == []

        # recovery flag off → explicit skip
        fake_off = FakeDeliveryService(recovery_enabled=False)
        recovery_off = NotificationDeliveryRecoveryLoop(delivery_service=fake_off, batch_size=10)
        cycle_off = await recovery_off.run_once(is_leader=True)
        assert cycle_off.skipped_reason is NotificationDeliveryRecoverySkipReason.RECOVERY_DISABLED

        # enabled → one bounded call
        fake_on = FakeDeliveryService()
        recovery_on = NotificationDeliveryRecoveryLoop(delivery_service=fake_on, batch_size=10)
        cycle_on = await recovery_on.run_once(is_leader=True)
        assert cycle_on.skipped_reason is None
        assert fake_on.recovery_calls == [10]

        # dispatch loop is untouched by recovery gating (loops are separate)
        assert loop.enabled is True
        assert recovery.enabled is True


# ---------------------------------------------------------------------------
# Runtime facade
# ---------------------------------------------------------------------------


class TestRuntimeFacade:
    @pytest.mark.asyncio
    async def test_dispatch_now_gating(self) -> None:
        # scheduler flag off → None (explicit empty, runtime inert)
        rt_off = NotificationDeliveryRuntime(flags=_flags(scheduler=False))
        assert await rt_off.dispatch_now() is None
        assert await rt_off.recover_now() is None

        # loop not wired → None even when leader + flags on
        election = _make_election(leader=True)
        await _make_leader(election)
        rt_no_loop = NotificationDeliveryRuntime(
            leader_election=election, flags=_flags()
        )
        assert await rt_no_loop.dispatch_now() is None
        assert await rt_no_loop.recover_now() is None

        # follower → None (never dispatch on a follower, S2)
        election_follower = _make_election(leader=False)
        await election_follower.tick()
        assert election_follower.is_leader is False
        fake = FakeDeliveryService()
        rt_follower = NotificationDeliveryRuntime(
            leader_election=election_follower,
            flags=_flags(),
            dispatch_loop=NotificationDeliveryDispatchLoop(
                delivery_service=fake, batch_size=10
            ),
            recovery_loop=NotificationDeliveryRecoveryLoop(
                delivery_service=fake, batch_size=10
            ),
        )
        assert await rt_follower.dispatch_now() is None
        assert await rt_follower.recover_now() is None
        assert fake.dispatch_calls == [] and fake.recovery_calls == []

        # leader + wired + enabled → runs both cycles
        election_leader = _make_election(leader=True)
        await _make_leader(election_leader)
        fake2 = FakeDeliveryService()
        rt = NotificationDeliveryRuntime(
            leader_election=election_leader,
            flags=_flags(),
            dispatch_loop=NotificationDeliveryDispatchLoop(
                delivery_service=fake2, batch_size=10
            ),
            recovery_loop=NotificationDeliveryRecoveryLoop(
                delivery_service=fake2, batch_size=10
            ),
            metrics=AutomationMetrics(),
        )
        cycle = await rt.dispatch_now()
        assert cycle is not None and cycle.skipped_reason is None
        assert fake2.dispatch_calls == [10]
        rec = await rt.recover_now()
        assert rec is not None and rec.skipped_reason is None
        assert fake2.recovery_calls == [10]
        assert rt.last_dispatch_at is not None
        assert rt.last_recovery_at is not None

    @pytest.mark.asyncio
    async def test_cycle_failure_swallowed_not_raised(self) -> None:
        """A cycle-level infra failure is logged + swallowed (the caller /
        APScheduler callback never sees it) — dispatch_now returns None."""
        election = _make_election(leader=True)
        await _make_leader(election)
        fake = FakeDeliveryService(raise_on_dispatch=RuntimeError("db down"))
        rt = NotificationDeliveryRuntime(
            leader_election=election,
            flags=_flags(),
            dispatch_loop=NotificationDeliveryDispatchLoop(
                delivery_service=fake, batch_size=10
            ),
            recovery_loop=NotificationDeliveryRecoveryLoop(
                delivery_service=fake, batch_size=10
            ),
            metrics=AutomationMetrics(),
        )
        assert await rt.dispatch_now() is None  # swallowed
        assert await rt.recover_now() is not None  # recovery unaffected

    @pytest.mark.asyncio
    async def test_backstop_ticks_never_raise(self) -> None:
        """The APScheduler backstops are the absolute guard: a raising loop is
        logged, counted and swallowed — never raised into the scheduler."""
        election = _make_election(leader=True)
        await _make_leader(election)
        fake = FakeDeliveryService(
            raise_on_dispatch=RuntimeError("boom"),
            raise_on_recovery=RuntimeError("boom"),
        )
        rt = NotificationDeliveryRuntime(
            leader_election=election,
            flags=_flags(),
            dispatch_loop=NotificationDeliveryDispatchLoop(
                delivery_service=fake, batch_size=10
            ),
            recovery_loop=NotificationDeliveryRecoveryLoop(
                delivery_service=fake, batch_size=10
            ),
            metrics=AutomationMetrics(),
        )
        await rt._dispatch_tick()  # must not raise
        await rt._recovery_tick()  # must not raise
        # The fake records the call (append) before raising, so the tick saw
        # the batch_size attempt; the raise was swallowed by the backstop.
        assert fake.dispatch_calls == [10]
        assert fake.recovery_calls == [10]

    @pytest.mark.asyncio
    async def test_bootstrap_registers_internal_jobs_and_starts(self) -> None:
        """Leadership bootstrap registers BOTH internal jobs (distinct ids,
        outside the reconciler namespace) and starts the APScheduler; a
        disabled loop is NOT registered (no silent registered-but-disabled
        state)."""
        election = _make_election(leader=True)
        await _make_leader(election)
        fake = FakeDeliveryService()
        scheduler = FakeJobScheduler()
        rt = NotificationDeliveryRuntime(
            leader_election=election,
            flags=_flags(),
            dispatch_loop=NotificationDeliveryDispatchLoop(
                delivery_service=fake, batch_size=10
            ),
            recovery_loop=NotificationDeliveryRecoveryLoop(
                delivery_service=fake, batch_size=10
            ),
            scheduler=scheduler,
            metrics=AutomationMetrics(),
        )
        rt._bootstrap_leader_jobs()
        assert INTERNAL_JOB_ID_DELIVERY_DISPATCH in scheduler.jobs
        assert INTERNAL_JOB_ID_DELIVERY_RECOVERY in scheduler.jobs
        assert scheduler.start_calls == 1
        # policy: coalesce + max_instances=1 (M8 — never a burst replay)
        assert scheduler.jobs[INTERNAL_JOB_ID_DELIVERY_DISPATCH]["coalesce"] is True
        assert scheduler.jobs[INTERNAL_JOB_ID_DELIVERY_DISPATCH]["max_instances"] == 1
        # idempotent: a second pass registers nothing new
        rt._bootstrap_leader_jobs()
        assert scheduler.start_calls == 1
        assert len(scheduler.jobs) == 2

        # disabled loops → no jobs at all
        election2 = _make_election(leader=True)
        await _make_leader(election2)
        fake_off = FakeDeliveryService(delivery_enabled=False, recovery_enabled=False)
        scheduler2 = FakeJobScheduler()
        rt_off = NotificationDeliveryRuntime(
            leader_election=election2,
            flags=_flags(delivery=False, claiming=False, recovery=False),
            dispatch_loop=NotificationDeliveryDispatchLoop(
                delivery_service=fake_off, batch_size=10
            ),
            recovery_loop=NotificationDeliveryRecoveryLoop(
                delivery_service=fake_off, batch_size=10
            ),
            scheduler=scheduler2,
        )
        rt_off._bootstrap_leader_jobs()
        assert scheduler2.jobs == {}

    @pytest.mark.asyncio
    async def test_acquire_release_lifecycle(self) -> None:
        # flags off → acquire() is a documented no-op
        rt_off = NotificationDeliveryRuntime(flags=_flags(scheduler=False))
        await rt_off.acquire()
        assert rt_off.started is False

        # flags on + election → acquire starts the election; release stops it
        election = _make_election(leader=True)
        rt = NotificationDeliveryRuntime(
            leader_election=election,
            flags=_flags(),
            metrics=AutomationMetrics(),
        )
        await rt.acquire()
        assert rt.started is True
        await rt.release()
        assert rt.started is False
        assert election.state.value == "stopped"
        # release is idempotent
        await rt.release()
        assert rt.started is False


# ---------------------------------------------------------------------------
# E2E — reminder → request → delivery → sent
# ---------------------------------------------------------------------------


class TestE2EReminderPath:
    @pytest.mark.asyncio
    async def test_reminder_request_delivery_sent(self, runtime_engine) -> None:
        """Full runtime path: a pending reminder-originated request is claimed,
        resolved, sent through the StubProvider and acked — parent sent,
        attempt SENT, outbox carries notification.claimed + notification.sent."""
        nid = await seed_notification(runtime_engine)
        cycle, service, stub = await _run_dispatch(runtime_engine)

        assert cycle.claimed == 1
        assert cycle.sent == 1
        assert cycle.executed == 1
        assert cycle.skipped_reason is None

        # provider got exactly ONE message with the contact-boundary destination
        assert len(stub.calls) == 1
        message, context = stub.calls[0]
        assert message.destination == EMAIL
        assert message.channel == "email"
        assert message.provider_idempotency_key == f"notification:{nid}"
        assert context.attempt_number == 1

        parent = await get_parent(runtime_engine, nid)
        assert parent.status == "sent"
        attempt = await get_attempt(runtime_engine, nid, 1)
        assert attempt.status == "SENT"
        assert attempt.provider_type == "stub"

        events = await outbox_event_types(runtime_engine)
        assert EVENT_NOTIFICATION_CLAIMED in events
        assert EVENT_NOTIFICATION_SENT in events

    @pytest.mark.asyncio
    async def test_recovery_reclaims_expired_claim(self, runtime_engine) -> None:
        """recover_now: an expired CLAIMED lease (crash trail) is requeued —
        parent retryable_failed + next_attempt_at; the provider is NEVER called
        from recovery."""
        nid = await seed_notification(runtime_engine)
        # claim the row directly (simulates a worker crash before ack)
        s = await new_session(runtime_engine)
        try:
            service = _delivery_service(s)
            claims = await service.claim_due(10, "w:crash", lease_seconds=300, now=NOW)
            assert len(claims) == 1
        finally:
            await s.close()
        # force the lease to expire
        s = await new_session(runtime_engine)
        try:
            await s.execute(
                update(NotificationDeliveryAttempt)
                .where(NotificationDeliveryAttempt.notification_id == nid)
                .values(claim_expires_at=utc("2020-01-01T00:00:00Z"))
            )
            await s.commit()
        finally:
            await s.close()

        # recovery pass
        s = await new_session(runtime_engine)
        try:
            service2 = _delivery_service(s, provider=StubNotificationProvider())
            runtime = _runtime(service2)
            await _make_leader(runtime._election)
            rec = await runtime.recover_now()
        finally:
            await s.close()

        assert rec is not None
        assert rec.recovered == 1
        parent = await get_parent(runtime_engine, nid)
        assert parent.status == "retryable_failed"
        assert parent.next_attempt_at is not None
        # the provider was never invoked by recovery (S8 semantics)
        assert len(service2._provider_registry.provider_for("email").calls) == 0


# ---------------------------------------------------------------------------
# E2E — escalation path
# ---------------------------------------------------------------------------


class TestE2EEscalationPath:
    @pytest.mark.asyncio
    async def test_escalation_trigger_to_delivery_sent(self, runtime_engine) -> None:
        """EscalationService.trigger_escalation → durable notification request
        (escalation provenance, RESOLVED recipient) → delivery runtime → sent."""
        s = await new_session(runtime_engine)
        try:
            escalations = EscalationService(
                escalation_repository=SQLAlchemyAutomationEscalationRepository(s),
                notification_gateway=SQLAlchemyNotificationGateway(
                    s, system_user_id=SYSTEM_USER_ID, enabled=True
                ),
                event_emitter=SQLAlchemyAutomationEscalationEventEmitter(s),
                audit_writer=FakeAuditWriter(),
                transaction=SQLAlchemyTransaction(s),
                clock=FrozenClock(NOW),
                system_user_id=SYSTEM_USER_ID,
            )
            event_id = uuid4()
            esc_id = await escalations.trigger_escalation(
                deal_id=DEAL_ID,
                organization_id=OrganizationId(ORG_A),
                level=2,
                trigger_event_id=event_id,
                correlation_id=CorrelationId(uuid4()),
                causation_id=CausationId(str(event_id)),
                escalated_to_user_id=USER,
                job_key=IdempotencyKey(f"escalation:{DEAL_ID}:stage:{2}:{event_id}"),
            )
            assert esc_id is not None
        finally:
            await s.close()

        request = await find_notification(runtime_engine, source_type="escalation")
        assert request is not None
        assert request.user_id == USER  # N3: resolved recipient never hardcoded
        assert request.status == "pending"

        cycle, service, stub = await _run_dispatch(runtime_engine)
        assert cycle.sent == 1

        parent = await get_parent(runtime_engine, request.id)
        assert parent.status == "sent"
        attempt = await get_attempt(runtime_engine, request.id, 1)
        assert attempt.status == "SENT"
        events = await outbox_event_types(runtime_engine)
        assert EVENT_NOTIFICATION_SENT in events


# ---------------------------------------------------------------------------
# E2E — SLA breach path (through SLABreachB5Adapter)
# ---------------------------------------------------------------------------


class TestE2ESLABreachPath:
    async def _seed_breach_and_execute(self, composition, session):
        """sla.breached → SLABreachB5Adapter → durable ESCALATION attempt →
        S6 dispatch executes it → escalation TRIGGERED + notification request.
        Returns the created escalation notification row (via a fresh read)."""
        adapter = SLABreachB5Adapter(
            task_orchestrator=FakeTaskOrchestrator(),
            execution_service=composition.execution_service,
            audit_writer=FakeAuditWriter(),
            clock=FrozenClock(NOW),
        )
        event = IntegrationEvent(
            event_id=uuid4(),
            event_type="sla.breached",
            aggregate_type="Deal",
            aggregate_id=str(DEAL_ID),
            occurred_at=NOW,
            payload={
                "sla_id": str(SLA_ID),
                "deal_id": str(DEAL_ID),
                "organization_id": str(ORG_A),
                "stage_key": STAGE,
                "due_date": "2026-07-31",
                "status": "breached",
                "progress": 45.0,
            },
            metadata={"producer": "sla-engine", "deal_id": str(DEAL_ID)},
        )
        outcome = await adapter.process(event)
        assert outcome.status == SLABreachB5Status.ENQUEUED
        await session.commit()

        # S6 dispatch executes the durable ESCALATION_TRIGGER work
        dispatch = ExecutionDispatchLoop(
            execution_service=composition.execution_service,
            batch_size=10,
            lease_seconds=300,
            worker_id="w:s6",
            metrics=AutomationMetrics(),
        )
        result = await dispatch.run_once(is_leader=True)
        assert result.succeeded == 1

    @pytest.mark.asyncio
    async def test_sla_breach_to_delivery_sent(self, runtime_engine) -> None:
        """Full B5 loop: sla.breached → SLABreachB5Adapter → S6 ESCALATION
        execution → EscalationService → notification request → delivery
        runtime → sent. The v1 escalation carries NO recipient
        (escalated_to_user_id=None) → the delivery worker correctly SKIPS the
        request (stays pending, ND1 §7.2); once a recipient is resolved (G6
        wiring lands) the next dispatch delivers."""
        stub = StubNotificationProvider()
        s = await new_session(runtime_engine)
        try:
            composition = build_automation_composition(
                s,
                execution_enabled=True,
                claiming_enabled=True,
                recovery_enabled=True,
                notification_requests_enabled=True,
                system_user_id=SYSTEM_USER_ID,
                notification_delivery_enabled=True,
                notification_delivery_claiming_enabled=True,
                notification_delivery_recovery_enabled=True,
                notification_delivery_provider_registry=make_stub_registry(stub),
                notification_delivery_contact_reader=contacts_reader(default_contact()),
            )
            await self._seed_breach_and_execute(composition, s)

            # The escalation notification exists (escalation provenance, NO
            # recipient — v1 SLA breach carries escalated_to_user_id=None).
            request = await find_notification(runtime_engine, source_type="escalation")
            assert request is not None
            assert request.user_id is None

            # Delivery dispatch #1: no recipient → SKIPPED, stays pending
            delivery_loop = NotificationDeliveryDispatchLoop(
                delivery_service=composition.notification_delivery_service,
                batch_size=10,
                worker_id="w:nd",
            )
            runtime = NotificationDeliveryRuntime(
                leader_election=_make_election(leader=True),
                flags=_flags(),
                dispatch_loop=delivery_loop,
                metrics=AutomationMetrics(),
            )
            await _make_leader(runtime._election)
            cycle = await runtime.dispatch_now()
            assert cycle is not None
            assert cycle.skipped == 1  # no recipient → stays pending (ND1 §7.2)
            assert stub.calls == []  # provider never invoked for a no-recipient row
            parent = await get_parent(runtime_engine, request.id)
            assert parent.status == "pending"

            # Recipient resolution lands (G6 wiring). The skip consumed the
            # claim (attempt 1 stays CLAIMED — frozen ND3 semantics: a skipped
            # execution is counted, no ack); the lease must elapse, recovery
            # requeues the request, and the retry window must pass before the
            # next dispatch can claim and deliver it.
            await s.execute(
                update(Notification)
                .where(Notification.id == request.id)
                .values(user_id=USER)
            )
            await s.commit()
            await s.execute(
                update(NotificationDeliveryAttempt)
                .where(NotificationDeliveryAttempt.notification_id == request.id)
                .values(claim_expires_at=utc("2020-01-01T00:00:00Z"))
            )
            await s.commit()
            await composition.notification_delivery_service.recover_expired(
                10, recovery_worker_id="w:nd:recovery"
            )
            await advance_next_attempt(runtime_engine, request.id)

            runtime2 = NotificationDeliveryRuntime(
                leader_election=_make_election(leader=True),
                flags=_flags(),
                dispatch_loop=NotificationDeliveryDispatchLoop(
                    delivery_service=composition.notification_delivery_service,
                    batch_size=10,
                    worker_id="w:nd",
                ),
                metrics=AutomationMetrics(),
            )
            await _make_leader(runtime2._election)
            cycle2 = await runtime2.dispatch_now()
            assert cycle2.sent == 1
            assert stub.sent_count == 1
            parent2 = await get_parent(runtime_engine, request.id)
            assert parent2.status == "sent"
            events = await outbox_event_types(runtime_engine)
            assert EVENT_NOTIFICATION_SENT in events
        finally:
            await s.close()


# ---------------------------------------------------------------------------
# E2E — retry / permanent / crash idempotency
# ---------------------------------------------------------------------------


class TestE2ERetryLifecycle:
    @pytest.mark.asyncio
    async def test_transient_retry_then_success(self, runtime_engine) -> None:
        """Transient provider failure → retryable_failed + next_attempt_at by
        policy; once due again the retry succeeds → sent (attempt 2)."""
        nid = await seed_notification(runtime_engine)
        stub_retry = StubNotificationProvider(behavior=StubProviderBehavior.RETRYABLE)
        cycle1, service1, _ = await _run_dispatch(
            runtime_engine, provider=stub_retry
        )
        assert cycle1.retryable_failed == 1
        parent = await get_parent(runtime_engine, nid)
        assert parent.status == "retryable_failed"
        assert parent.next_attempt_at is not None
        attempt1 = await get_attempt(runtime_engine, nid, 1)
        assert attempt1.status == "RETRYABLE_FAILED"

        # retry window elapses → the retry succeeds (fresh provider, new send)
        await advance_next_attempt(runtime_engine, nid)
        cycle2, service2, stub_ok = await _run_dispatch(runtime_engine)
        assert cycle2.sent == 1
        parent2 = await get_parent(runtime_engine, nid)
        assert parent2.status == "sent"
        attempt2 = await get_attempt(runtime_engine, nid, 2)
        assert attempt2.status == "SENT"
        assert len(stub_ok.calls) == 1

    @pytest.mark.asyncio
    async def test_permanent_failure_terminal(self, runtime_engine) -> None:
        """Provider permanent rejection → permanently_failed on the attempt AND
        the parent (terminal — never retried, no next_attempt_at)."""
        nid = await seed_notification(runtime_engine)
        stub = StubNotificationProvider(behavior=StubProviderBehavior.PERMANENT)
        cycle, service, _ = await _run_dispatch(runtime_engine, provider=stub)
        assert cycle.permanently_failed == 1
        assert cycle.retryable_failed == 0
        parent = await get_parent(runtime_engine, nid)
        assert parent.status == "permanently_failed"
        assert parent.next_attempt_at is None
        attempt = await get_attempt(runtime_engine, nid, 1)
        assert attempt.status == "PERMANENTLY_FAILED"
        assert attempt.failure_classification == "permanent_dependency_rejection"

        # a second dispatch claims nothing (terminal rows are invisible)
        cycle2, _, _ = await _run_dispatch(runtime_engine)
        assert cycle2.claimed == 0

    @pytest.mark.asyncio
    async def test_crash_after_accept_no_duplicate_send(self, runtime_engine) -> None:
        """Accepted-then-crash: the provider durably accepted (sent_count 1)
        before the worker 'died'. The retry reuses the SAME provider
        idempotency key → the key-supporting provider dedupes → the retry
        returns the ORIGINAL message id and does NOT send again."""
        nid = await seed_notification(runtime_engine)
        stub = StubNotificationProvider(behavior=StubProviderBehavior.ACCEPTED_THEN_CRASH)
        cycle1, service1, _ = await _run_dispatch(runtime_engine, provider=stub)
        # unknown outcome → retryable (never a silent drop)
        assert cycle1.retryable_failed == 1
        assert stub.sent_count == 1  # the durable accept was recorded once
        first_message_id = stub.seen_keys[f"notification:{nid}"]
        parent = await get_parent(runtime_engine, nid)
        assert parent.status == "retryable_failed"

        await advance_next_attempt(runtime_engine, nid)
        cycle2, service2, _ = await _run_dispatch(runtime_engine, provider=stub)
        assert cycle2.sent == 1
        # SAME idempotency key → provider dedup → NO second send
        assert stub.sent_count == 1
        attempt2 = await get_attempt(runtime_engine, nid, 2)
        assert attempt2.status == "SENT"
        assert attempt2.provider_message_id == first_message_id
        parent2 = await get_parent(runtime_engine, nid)
        assert parent2.status == "sent"


# ---------------------------------------------------------------------------
# E2E — cancellation + disabled mode
# ---------------------------------------------------------------------------


class TestE2ECancellation:
    @pytest.mark.asyncio
    async def test_cancel_before_delivery_never_claimable(self, runtime_engine) -> None:
        """cancel_notification (CAS) → notification.cancelled in the same tx;
        the cancelled request is invisible to the delivery worker — nothing is
        claimed, the provider is never called."""
        nid = await seed_notification(runtime_engine)
        s = await new_session(runtime_engine)
        try:
            service = _delivery_service(s)
            result = await service.cancel_notification(
                nid, organization_id=ORG_A, actor="ops"
            )
            assert result.cancelled is True
        finally:
            await s.close()

        events = await outbox_event_types(runtime_engine)
        assert EVENT_NOTIFICATION_CANCELLED in events

        cycle, service2, stub = await _run_dispatch(runtime_engine)
        assert cycle.claimed == 0
        assert stub.calls == []
        parent = await get_parent(runtime_engine, nid)
        assert parent.status == "cancelled"
        assert await count_attempts(runtime_engine) == 0


class TestE2EDisabledMode:
    @pytest.mark.asyncio
    async def test_delivery_disabled_requests_accumulate_safely(self, runtime_engine) -> None:
        """Delivery flag OFF → dispatch reports an EXPLICIT empty cycle
        (skipped_reason DELIVERY_DISABLED); requests accumulate pending, no
        attempt rows, no provider calls (rollback = disable)."""
        nid = await seed_notification(runtime_engine)
        stub = StubNotificationProvider()
        s = await new_session(runtime_engine)
        try:
            service = _delivery_service(
                s, provider=stub, delivery=False, claiming=False, recovery=False
            )
            runtime = _runtime(
                service,
                flags=_flags(delivery=False, claiming=False, recovery=False),
                recovery_loop=None,
            )
            await _make_leader(runtime._election)
            cycle = await runtime.dispatch_now()
        finally:
            await s.close()

        assert cycle is not None
        assert cycle.skipped_reason is NotificationDeliveryDispatchSkipReason.DELIVERY_DISABLED
        assert cycle.claimed == 0
        assert stub.calls == []
        parent = await get_parent(runtime_engine, nid)
        assert parent.status == "pending"  # accumulated safely
        assert await count_attempts(runtime_engine) == 0
