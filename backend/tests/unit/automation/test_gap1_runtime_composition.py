"""B5 GAP1b — production runtime composition: lifecycle, import, failure, multi-process.

Covers ``backend/infrastructure/automation/runtime_composition.py``
(``ProductionAutomationConfig`` + ``build_production_automation_runtime``) as
wired by the ``main.py`` lifespan (GAP1a):

Composition
- constructs the S5c ``AutomationSchedulerRuntime`` with production
  dependencies (shared leader election, reconciler, dispatch/recovery loops,
  metrics — no test doubles inside the wiring);
- constructs the ND4 delivery stack (service + repository + health builder +
  bounded loops + leader-gated facade);
- wires NO test doubles: the only provider in the repository (the
  NON-PRODUCTION ``StubNotificationProvider``) is NOT wired —
  ``provider_registry`` / ``contact_reader`` / ``membership_reader`` /
  ``template_registry`` stay ``None``.

Default flags (all OFF — plan §15)
- app startup performs NO scheduler activity, NO delivery activity;
- clean shutdown; no runtime start on import (import safety);
- ``acquire()`` with disabled flags is a documented no-op.

Scheduler enabled
- ``acquire()`` starts the (shared) election exactly once; ``release()``
  stops it once; double startup prevented; shutdown idempotent
  (never-started tolerated).

Delivery enabled
- the valid production-provider path (a test double SIMULATES a production
  provider — passed explicitly to the factory, exactly like a future GAP-3
  production adapter would) delivers end-to-end;
- the Stub provider fails safe: any ``NOTIFICATION_DELIVERY_*`` flag without a
  production provider forces ``delivery_gate_blocked=True`` + delivery OFF;
- no provider call happens on startup itself.

Failure paths
- scheduler start failure / delivery start failure fail safe (never raise
  into the lifespan, never start the scheduler);
- partial startup cleanup is clean (delivery first, then scheduler —
  lifespan order; idempotent);
- DB unavailable → no connection attempt when disabled, DEGRADED (not leader)
  when enabled — never a crash;
- invalid provider configuration → gate_blocked + configuration error logged.

Multi-process
- the composition does NOT bypass the advisory-lock leader election: two
  compositions over one lock state → exactly ONE leader, the follower stays
  scheduler-idle.

Harness: file-backed SQLite (aiosqlite + NullPool + ATTACH ``automation`` —
same convention as the ND4/S6 delivery tests). ``build_leader_election`` and
``AsyncIOScheduler`` are replaced at the module seam (the composition's two
only external construction points) so leadership and APScheduler lifecycle
are deterministic; everything else is the REAL composition wiring.

Logging rule (S6 regression guard): every log call uses ONLY ``%s``
positional message args — never arbitrary keyword arguments.
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from sqlalchemy import event, text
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
from backend.infrastructure import automation as _automation_pkg  # noqa: E402,F401
from backend.infrastructure.automation import runtime_composition as rc  # noqa: E402
from backend.infrastructure.automation.notification_delivery_runtime import (  # noqa: E402
    NotificationDeliveryRuntimeStack,
    build_notification_delivery_runtime,
)
from backend.infrastructure.automation.notification_providers import (  # noqa: E402
    StubNotificationProvider,
    make_stub_registry,
)
from backend.infrastructure.automation.runtime_composition import (  # noqa: E402
    ProductionAutomationConfig,
    ProductionAutomationRuntime,
    build_production_automation_runtime,
)
from backend.models.automation_dead_letter import AutomationDeadLetter  # noqa: E402
from backend.models.automation_escalation import AutomationEscalation  # noqa: E402
from backend.models.automation_job_execution import AutomationJobExecution  # noqa: E402
from backend.models.automation_reminder import AutomationReminder  # noqa: E402
from backend.models.automation_schedule import AutomationSchedule  # noqa: E402
from backend.models.notification import Notification  # noqa: E402
from backend.models.notification_delivery_attempt import (  # noqa: E402
    NotificationDeliveryAttempt,
)
from backend.services.automation.dispatch import (  # noqa: E402
    ExecutionDispatchLoop,
    ExpiredClaimRecoveryLoop,
)
from backend.services.automation.leadership import (  # noqa: E402
    LeaderElection,
    LeadershipState,
    WorkerId,
)
from backend.services.automation.notification_delivery_runtime import (  # noqa: E402
    NotificationDeliveryDispatchSkipReason,
    NotificationDeliveryRuntime,
    NotificationDeliveryRuntimeFlags,
)
from backend.services.automation.observability import AutomationMetrics  # noqa: E402
from backend.services.automation.reconciliation import ScheduleReconciler  # noqa: E402
from backend.services.automation.scheduler import (  # noqa: E402
    AutomationSchedulerRuntime,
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
# as test_notification_delivery_runtime.py).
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
USER = uuid4()
SYSTEM_USER_ID = uuid4()
NOW = datetime(2026, 8, 9, 12, 0, 0, tzinfo=timezone.utc)

#: Placeholder production DSN — never connected: ``build_leader_election`` is
#: replaced at the module seam in every test (the fake lock controls
#: connectivity/leadership deterministically).
TEST_DATABASE_URL = "postgresql+asyncpg://test:test@127.0.0.1:1/test"


# ---------------------------------------------------------------------------
# Harness (file-backed SQLite, real COMMIT semantics)
# ---------------------------------------------------------------------------


@pytest_asyncio.fixture
async def runtime_engine(tmp_path):
    automation_db = tmp_path / "gap1b_automation.db"
    eng = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path}/gap1b_main.db", poolclass=NullPool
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


# ---------------------------------------------------------------------------
# Fakes (harness-level seams ONLY — never inside the composition wiring)
# ---------------------------------------------------------------------------


class _FakeLockState:
    """Shared lock state — one holder across all elections (advisory lock)."""

    def __init__(self) -> None:
        self.holder: str | None = None
        self.connected: bool = True
        self.acquire_raises: Exception | None = None


class _FakeAdvisoryLock:
    """Non-blocking advisory-lock double (S5a) with controllable failure."""

    def __init__(self, *, state: _FakeLockState | None = None, lock_key: int = 424242) -> None:
        self.lock_key = lock_key
        self.state = state or _FakeLockState()
        self.release_calls = 0
        self.connect_attempts = 0

    async def ensure_connected(self) -> bool:
        self.connect_attempts += 1
        return self.state.connected

    async def try_acquire(self) -> bool:
        if self.state.acquire_raises is not None:
            raise self.state.acquire_raises
        if self.state.holder is None:
            self.state.holder = "worker"
            return True
        return False

    async def check_health(self) -> bool:
        return self.state.connected

    async def release(self) -> None:
        self.release_calls += 1
        self.state.holder = None

    async def close(self) -> None:
        pass


class FakeJobScheduler:
    """``JobScheduler`` seam double — records registrations + lifecycle.

    Replaces ``AsyncIOScheduler`` ONLY at the composition module seam, so the
    APScheduler lifecycle (start/shutdown exactly once) is observable without
    wall-clock scheduling. Not part of the composition wiring.
    """

    def __init__(self) -> None:
        self.jobs: dict[str, dict] = {}
        self.start_calls = 0
        self.shutdown_calls: list[bool] = []
        self.raise_on_start: Exception | None = None

    def get_jobs(self) -> list[object]:
        return list(self.jobs.values())

    def get_job(self, job_id: str) -> object | None:
        return self.jobs.get(job_id)

    def add_job(
        self,
        func,
        trigger=None,
        *,
        id=None,
        name=None,
        args=None,
        next_run_time=None,
        misfire_grace_time=None,
        coalesce=None,
        max_instances=None,
        replace_existing=False,
        **kwargs,
    ) -> object:
        record = {
            "func": func,
            "trigger": trigger,
            "id": id,
            "name": name,
            "args": args,
            "next_run_time": next_run_time,
            "misfire_grace_time": misfire_grace_time,
            "coalesce": coalesce,
            "max_instances": max_instances,
            "replace_existing": replace_existing,
            **kwargs,
        }
        self.jobs[id] = record
        return record

    def start(self) -> None:
        if self.raise_on_start is not None:
            raise self.raise_on_start
        self.start_calls += 1

    def shutdown(self, wait: bool = True) -> None:
        self.shutdown_calls.append(wait)


def _election_builder(state: _FakeLockState | None = None):
    """Replace ``runtime_composition.build_leader_election`` with a fake-lock
    builder. A shared ``state`` simulates ONE advisory lock across processes;
    a fresh state per call simulates independent processes."""

    def _build(database_url, *, worker_id=None, settings=None, namespace=None):
        return LeaderElection(
            _FakeAdvisoryLock(state=state or _FakeLockState()),
            lock_key=424242,
            worker_id=worker_id or WorkerId.generate(),
        )

    return _build


def _patch_election(monkeypatch, state: _FakeLockState | None = None) -> None:
    monkeypatch.setattr(rc, "build_leader_election", _election_builder(state))


def _patch_scheduler(monkeypatch) -> None:
    monkeypatch.setattr(rc, "AsyncIOScheduler", FakeJobScheduler)


def _config(**overrides) -> ProductionAutomationConfig:
    params: dict = {"database_url": TEST_DATABASE_URL}
    params.update(overrides)
    return ProductionAutomationConfig(**params)


async def _wait_until(pred, *, timeout: float = 3.0, what: str = "condition") -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        if pred():
            return
        await asyncio.sleep(0.01)
    raise AssertionError(f"timed out waiting for {what}")


def _enabled_flags(**overrides) -> dict:
    """Scheduler + election ON (the minimal 'startable' configuration)."""
    params = {
        "scheduler_enabled": True,
        "leader_election_enabled": True,
    }
    params.update(overrides)
    return params


def _delivery_enabled_flags(**overrides) -> dict:
    """Full ND4 matrix: S5 stack + NOTIFICATION_DELIVERY_* flags ON (config
    field names — ``ProductionAutomationConfig``)."""
    params = {
        "scheduler_enabled": True,
        "leader_election_enabled": True,
        "reconciliation_enabled": True,
        "notification_delivery_enabled": True,
        "notification_delivery_claiming_enabled": True,
        "notification_delivery_recovery_enabled": True,
    }
    params.update(overrides)
    return params


def _delivery_runtime_flags(**overrides) -> dict:
    """Full ND4 runtime matrix (``NotificationDeliveryRuntimeFlags`` field
    names — the S5 stack + delivery/claiming/recovery)."""
    params = {
        "scheduler_enabled": True,
        "leader_election_enabled": True,
        "reconciliation_enabled": True,
        "delivery_enabled": True,
        "claiming_enabled": True,
        "recovery_enabled": True,
    }
    params.update(overrides)
    return params


@asynccontextmanager
async def _build(eng, *, config: ProductionAutomationConfig, close: bool = True):
    """Composition over a fresh session; yields (runtime, session)."""
    session = await new_session(eng)
    runtime = build_production_automation_runtime(session, config=config)
    try:
        yield runtime, session
    finally:
        if close:
            await session.close()


# ---------------------------------------------------------------------------
# Composition — construction + production dependencies (no test doubles wired)
# ---------------------------------------------------------------------------


class TestCompositionConstruction:
    @pytest.mark.asyncio
    async def test_constructs_scheduler_runtime_with_production_dependencies(
        self, runtime_engine, monkeypatch
    ) -> None:
        """ONE composition call wires the S5c scheduler runtime with its real
        production dependencies — never test doubles."""
        _patch_election(monkeypatch)
        async with _build(
            runtime_engine, config=_config()
        ) as (runtime, _session):
            assert isinstance(runtime, ProductionAutomationRuntime)
            scheduler_runtime = runtime.scheduler_runtime
            assert isinstance(scheduler_runtime, AutomationSchedulerRuntime)
            # production dependencies — same instances the composition built:
            assert runtime.election is scheduler_runtime._election
            assert isinstance(runtime.election, LeaderElection)
            assert isinstance(runtime.reconciler, ScheduleReconciler)
            assert runtime.reconciler is scheduler_runtime._reconciler
            assert isinstance(runtime.dispatch_loop, ExecutionDispatchLoop)
            assert runtime.dispatch_loop is scheduler_runtime._dispatch_loop
            assert isinstance(runtime.recovery_loop, ExpiredClaimRecoveryLoop)
            assert runtime.recovery_loop is scheduler_runtime._recovery_loop
            assert runtime.scheduler is scheduler_runtime._scheduler
            assert runtime.metrics is runtime.composition.metrics
            assert runtime.metrics is scheduler_runtime._metrics
            # P6b SLA scan stack wired with the composition's handler path
            assert runtime.sla_scan is not None
            assert runtime.sla_scan.dispatcher is not None
            assert callable(runtime.sla_scan.bootstrap)
            # defaults: constructed, NEVER started
            assert scheduler_runtime.health_snapshot().runtime_started is False

    @pytest.mark.asyncio
    async def test_constructs_delivery_runtime(self, runtime_engine, monkeypatch) -> None:
        """The ND4 delivery stack is always constructible (even with default
        flags OFF)."""
        _patch_election(monkeypatch)
        async with _build(
            runtime_engine, config=_config()
        ) as (runtime, _session):
            stack = runtime.delivery_stack
            assert isinstance(stack, NotificationDeliveryRuntimeStack)
            assert isinstance(stack.runtime, NotificationDeliveryRuntime)
            assert stack.service is not None
            assert stack.repository is not None
            assert stack.health_builder is not None
            assert isinstance(stack.dispatch_loop, object)
            assert stack.runtime.started is False
            # default flags OFF → matrix not ok (S5 stack off), delivery off
            assert stack.runtime.flags.delivery_enabled is False
            assert stack.runtime.matrix.ok is False

    @pytest.mark.asyncio
    async def test_no_test_doubles_wired(self, runtime_engine, monkeypatch) -> None:
        """The ONLY provider in the repository (NON-PRODUCTION stub) is NEVER
        wired: provider registry / contact / membership / template seams stay
        None → the service reports ``not_wired`` and claims nothing."""
        _patch_election(monkeypatch)
        async with _build(
            runtime_engine, config=_config()
        ) as (runtime, _session):
            stack = runtime.delivery_stack
            service = stack.service
            # deliberate: the stub is NOT wired (GAP1a §4)
            assert service._provider_registry is None
            assert service._contact_reader is None
            assert service._membership_reader is None
            assert service._template_registry is None
            assert stack.health_builder._provider_registry is None
            # no delivery flag requested → gate not blocked, everything OFF
            assert runtime.delivery_gate_blocked is False
            assert service.delivery_enabled is False
            assert service.claiming_enabled is False
            assert service.recovery_enabled is False


# ---------------------------------------------------------------------------
# Default flags (all OFF) — app startup is inert; clean shutdown; import safety
# ---------------------------------------------------------------------------


class TestDefaultFlagsInert:
    @pytest.mark.asyncio
    async def test_app_startup_no_scheduler_activity(self, runtime_engine, monkeypatch) -> None:
        """acquire() with default flags is a documented no-op: no election
        start, no scheduler bootstrap, every cycle entry point returns None."""
        _patch_election(monkeypatch)
        _patch_scheduler(monkeypatch)
        async with _build(
            runtime_engine, config=_config()
        ) as (runtime, _session):
            scheduler_runtime = runtime.scheduler_runtime
            snap_before = scheduler_runtime.health_snapshot()
            assert snap_before.runtime_started is False

            await scheduler_runtime.acquire()

            snap = scheduler_runtime.health_snapshot()
            assert snap.runtime_started is False  # disabled acquire = no-op
            assert snap.is_leader is False
            assert snap.registered_jobs == 0
            assert runtime.scheduler_runtime._started is False
            # election never started → no lock connection attempted
            assert runtime.election._lock.connect_attempts == 0
            assert runtime.scheduler.get_jobs() == []
            # every entry point is an explicit no-op while disabled
            assert await scheduler_runtime.reconcile_now() is None
            assert await scheduler_runtime.dispatch_now() is None
            assert await scheduler_runtime.recover_now() is None

    @pytest.mark.asyncio
    async def test_app_startup_no_delivery_activity(self, runtime_engine, monkeypatch) -> None:
        """Default startup: the delivery runtime stays constructed but inert —
        no claim/send activity is possible."""
        _patch_election(monkeypatch)
        _patch_scheduler(monkeypatch)
        async with _build(
            runtime_engine, config=_config()
        ) as (runtime, _session):
            delivery = runtime.delivery_stack.runtime
            await delivery.acquire()
            assert delivery.started is False  # disabled acquire = no-op
            assert await delivery.dispatch_now() is None
            assert await delivery.recover_now() is None
            assert delivery.matrix.ok is False

    @pytest.mark.asyncio
    async def test_clean_shutdown_default_flags(self, runtime_engine, monkeypatch) -> None:
        """acquire + release with default flags — clean, no exception, the
        shared election ends STOPPED."""
        _patch_election(monkeypatch)
        _patch_scheduler(monkeypatch)
        async with _build(
            runtime_engine, config=_config()
        ) as (runtime, _session):
            await runtime.scheduler_runtime.acquire()
            await runtime.delivery_stack.runtime.acquire()
            # lifespan shutdown order: delivery FIRST, then scheduler
            await runtime.delivery_stack.runtime.release()
            await runtime.scheduler_runtime.release()
            assert runtime.scheduler_runtime.health_snapshot().runtime_started is False
            assert runtime.election.state is LeadershipState.STOPPED
            # never-started scheduler → no shutdown recorded
            assert runtime.scheduler.shutdown_calls == []


# ---------------------------------------------------------------------------
# Scheduler enabled — lifecycle exactly-once semantics
# ---------------------------------------------------------------------------


class TestSchedulerEnabled:
    @pytest.mark.asyncio
    async def test_acquire_starts_election_once(self, runtime_engine, monkeypatch) -> None:
        """scheduler+leader ON → acquire() starts the shared election; the
        leader reconciles and bootstraps APScheduler exactly once."""
        _patch_election(monkeypatch)
        _patch_scheduler(monkeypatch)
        async with _build(
            runtime_engine,
            config=_config(**_enabled_flags()),
        ) as (runtime, _session):
            scheduler_runtime = runtime.scheduler_runtime
            await scheduler_runtime.acquire()
            assert scheduler_runtime.health_snapshot().runtime_started is True
            # leadership acquisition → internal jobs + scheduler start (S5c)
            await _wait_until(
                lambda: runtime.scheduler.start_calls >= 1,
                what="scheduler bootstrap after leadership acquisition",
            )
            assert runtime.scheduler_runtime.is_leader is True
            assert runtime.election.state is LeadershipState.LEADER
            assert runtime.scheduler.start_calls == 1
            # the shared election object is the SAME instance the delivery
            # runtime uses (one leader per domain)
            assert runtime.delivery_stack.runtime._election is runtime.election

    @pytest.mark.asyncio
    async def test_release_stops_once(self, runtime_engine, monkeypatch) -> None:
        """release() → reconcile loop stopped, APScheduler shutdown(wait=False)
        exactly once, advisory lock released."""
        _patch_election(monkeypatch)
        _patch_scheduler(monkeypatch)
        async with _build(
            runtime_engine,
            config=_config(**_enabled_flags()),
        ) as (runtime, _session):
            scheduler_runtime = runtime.scheduler_runtime
            await scheduler_runtime.acquire()
            await _wait_until(
                lambda: runtime.scheduler.start_calls >= 1,
                what="scheduler bootstrap",
            )
            await scheduler_runtime.release()
            assert runtime.scheduler.shutdown_calls == [False]
            assert runtime.scheduler.start_calls == 1
            assert scheduler_runtime.health_snapshot().runtime_started is False
            assert scheduler_runtime.is_leader is False
            assert runtime.election._lock.release_calls >= 1

    @pytest.mark.asyncio
    async def test_double_startup_prevented(self, runtime_engine, monkeypatch) -> None:
        """A second acquire() on the same composition is a no-op: the election
        start is idempotent, APScheduler boots once."""
        _patch_election(monkeypatch)
        _patch_scheduler(monkeypatch)
        async with _build(
            runtime_engine,
            config=_config(**_enabled_flags()),
        ) as (runtime, _session):
            scheduler_runtime = runtime.scheduler_runtime
            await scheduler_runtime.acquire()
            await _wait_until(
                lambda: runtime.scheduler.start_calls >= 1,
                what="scheduler bootstrap",
            )
            await scheduler_runtime.acquire()  # double startup attempt
            await asyncio.sleep(0.05)
            assert runtime.scheduler.start_calls == 1
            assert scheduler_runtime.health_snapshot().runtime_started is True

    @pytest.mark.asyncio
    async def test_shutdown_idempotent_never_started_tolerated(
        self, runtime_engine, monkeypatch
    ) -> None:
        """release() on a never-started runtime (default flags) and a second
        release() are both clean no-ops."""
        _patch_election(monkeypatch)
        _patch_scheduler(monkeypatch)
        async with _build(
            runtime_engine, config=_config()
        ) as (runtime, _session):
            scheduler_runtime = runtime.scheduler_runtime
            await scheduler_runtime.release()  # never acquired
            await scheduler_runtime.release()  # idempotent
            await runtime.delivery_stack.runtime.release()
            await runtime.delivery_stack.runtime.release()
            assert runtime.scheduler.shutdown_calls == []
            assert runtime.scheduler.start_calls == 0
            assert runtime.election.state is LeadershipState.STOPPED


# ---------------------------------------------------------------------------
# Delivery enabled — production-provider path, stub fail-safe, startup purity
# ---------------------------------------------------------------------------


async def _seed_notification(eng, *, user_id: UUID | None = USER) -> UUID:
    s = await new_session(eng)
    n = Notification(
        organization_id=ORG_A,
        user_id=user_id,
        notification_type="reminder.sla_warning",
        title="t",
        body="b",
        payload={"k": "v"},
        status="pending",
        dedup_key=f"reminder:send:{uuid4()}",
        source_aggregate_type="reminder",
        source_aggregate_id=uuid4(),
        causation_id="cause-1",
        correlation_id="corr-1",
        requested_at=NOW,
    )
    s.add(n)
    await s.commit()
    nid = n.id
    await s.close()
    return nid


class _FakeContactReader:
    def __init__(self, contact) -> None:
        self._contact = contact

    async def get_contact(self, organization_id, user_id):
        return self._contact


class TestDeliveryEnabled:
    @pytest.mark.asyncio
    async def test_valid_production_provider_path(self, runtime_engine, monkeypatch) -> None:
        """The valid production-provider path: a test double SIMULATES a
        production provider and is passed EXPLICITLY to the delivery factory
        (exactly how a future GAP-3 production adapter would plug in). The
        same factory the composition reuses delivers end-to-end: claim →
        provider send → ack."""
        from backend.services.automation.recipient_resolution import RecipientContact

        _patch_election(monkeypatch)
        stub = StubNotificationProvider()
        contact = RecipientContact(
            user_id=USER, organization_id=ORG_A, email="agent@example.com", phone="+7***"
        )
        nid = await _seed_notification(runtime_engine)
        assert nid is not None

        s = await new_session(runtime_engine)
        scheduler = FakeJobScheduler()
        try:
            stack = build_notification_delivery_runtime(
                s,
                delivery_enabled=True,
                claiming_enabled=True,
                recovery_enabled=True,
                worker_id="worker:notification-delivery",
                system_user_id=SYSTEM_USER_ID,
                provider_registry=make_stub_registry(stub),
                contact_reader=_FakeContactReader(contact),
                leader_election=LeaderElection(
                    _FakeAdvisoryLock(), lock_key=424242
                ),
                scheduler=scheduler,
                metrics=AutomationMetrics(),
                runtime_flags=NotificationDeliveryRuntimeFlags(
                    **_delivery_runtime_flags()
                ),
            )
            # startup itself performs NO provider call (provider boundary is
            # reached only by a dispatch cycle)
            await stack.runtime.acquire()
            assert stub.calls == []
            await _wait_until(
                lambda: scheduler.start_calls >= 1,
                what="delivery scheduler bootstrap",
            )
            cycle = await stack.runtime.dispatch_now()
            assert cycle is not None
            assert cycle.sent == 1
            assert len(stub.calls) == 1  # the simulated production provider ran
            await stack.runtime.release()
        finally:
            await s.close()

    @pytest.mark.asyncio
    async def test_stub_provider_fails_safe_gate_blocked(self, runtime_engine, monkeypatch) -> None:
        """Any NOTIFICATION_DELIVERY_* flag without a production provider →
        the delivery domain is FORCED OFF (gate_blocked) — the stub is never
        wired, real notifications can never be sent through it."""
        _patch_election(monkeypatch)
        _patch_scheduler(monkeypatch)
        config = _config(
            notification_delivery_enabled=True,
            notification_delivery_claiming_enabled=True,
            notification_delivery_recovery_enabled=True,
        )
        async with _build(runtime_engine, config=config) as (runtime, _session):
            assert runtime.delivery_gate_blocked is True
            stack = runtime.delivery_stack
            service = stack.service
            # the stub is NOT wired even when delivery is requested
            assert service._provider_registry is None
            # forced disabled — effective flags are False
            assert stack.runtime.flags.delivery_enabled is False
            assert stack.runtime.flags.claiming_enabled is False
            assert stack.runtime.flags.recovery_enabled is False
            assert service.delivery_enabled is False
            # ND5 health reflects the forced-disabled state explicitly
            health = await stack.health_builder.build()
            assert health.delivery_enabled is False
            assert health.provider_configured is False
            # no cycle can claim/send while forced OFF
            await stack.runtime.acquire()
            assert await stack.runtime.dispatch_now() is None
            await stack.runtime.release()

    @pytest.mark.asyncio
    async def test_no_provider_call_on_startup_itself(self, runtime_engine, monkeypatch) -> None:
        """Composition construction + acquire() never touch a provider — the
        provider boundary is reached ONLY by an explicit dispatch cycle."""
        _patch_election(monkeypatch)
        _patch_scheduler(monkeypatch)
        stub = StubNotificationProvider()
        async with _build(
            runtime_engine,
            config=_config(
                **_enabled_flags(
                    scheduler_enabled=True,
                    leader_election_enabled=True,
                )
            ),
        ) as (runtime, _session):
            assert runtime.delivery_gate_blocked is False
            await runtime.scheduler_runtime.acquire()
            await runtime.delivery_stack.runtime.acquire()
            await _wait_until(
                lambda: runtime.scheduler.start_calls >= 1,
                what="scheduler bootstrap",
            )
            # nothing wired → nothing to call; and no startup path invokes one
            assert runtime.delivery_stack.service._provider_registry is None
            assert stub.calls == []
            await runtime.delivery_stack.runtime.release()
            await runtime.scheduler_runtime.release()


# ---------------------------------------------------------------------------
# Failure paths — fail safe, never raise into the lifespan, cleanup is clean
# ---------------------------------------------------------------------------


class TestFailurePaths:
    @pytest.mark.asyncio
    async def test_scheduler_start_failure_fails_safe(self, runtime_engine, monkeypatch) -> None:
        """A lock failure on leadership acquisition never raises into the
        lifespan and never starts APScheduler — the worker stays non-leader."""
        _patch_election(monkeypatch)
        _patch_scheduler(monkeypatch)
        state = _FakeLockState()
        state.acquire_raises = RuntimeError("pg connection died")
        # rebuild the election over the failing lock
        monkeypatch.setattr(rc, "build_leader_election", _election_builder(state))
        async with _build(
            runtime_engine,
            config=_config(**_enabled_flags()),
        ) as (runtime, _session):
            scheduler_runtime = runtime.scheduler_runtime
            await scheduler_runtime.acquire()  # must NOT raise
            await asyncio.sleep(0.05)  # let the election tick once
            assert scheduler_runtime.is_leader is False
            assert runtime.scheduler.start_calls == 0  # never bootstrapped
            # clean shutdown still works
            await scheduler_runtime.release()
            assert runtime.scheduler.shutdown_calls == []

    @pytest.mark.asyncio
    async def test_delivery_start_failure_fails_safe(self, runtime_engine, monkeypatch) -> None:
        """A shared-election failure degrades the delivery runtime the same
        way: no raise, no scheduler start, cycles return None."""
        _patch_election(monkeypatch)
        _patch_scheduler(monkeypatch)
        state = _FakeLockState()
        state.acquire_raises = RuntimeError("pg connection died")
        monkeypatch.setattr(rc, "build_leader_election", _election_builder(state))
        async with _build(
            runtime_engine,
            config=_config(**_delivery_enabled_flags()),
        ) as (runtime, _session):
            delivery = runtime.delivery_stack.runtime
            # delivery flags requested but no production provider → forced OFF;
            # even so the start path must not raise on election failure
            assert runtime.delivery_gate_blocked is True
            await delivery.acquire()
            await asyncio.sleep(0.05)
            assert delivery.started is True  # election start attempted
            assert delivery.is_leader is False
            assert runtime.delivery_scheduler.start_calls == 0
            assert await delivery.dispatch_now() is None
            await delivery.release()

    @pytest.mark.asyncio
    async def test_partial_startup_cleanup(self, runtime_engine, monkeypatch) -> None:
        """Partial startup (scheduler leader + delivery forced OFF — the GAP1a
        norm without a production provider) shuts down cleanly in lifespan
        order: delivery first, then scheduler."""
        _patch_election(monkeypatch)
        _patch_scheduler(monkeypatch)
        async with _build(
            runtime_engine,
            config=_config(
                **_delivery_enabled_flags()  # delivery requested → gate blocked
            ),
        ) as (runtime, _session):
            await runtime.scheduler_runtime.acquire()
            await runtime.delivery_stack.runtime.acquire()
            await _wait_until(
                lambda: runtime.scheduler.start_calls >= 1,
                what="scheduler bootstrap",
            )
            # delivery domain forced OFF (no production provider): the facade
            # started the shared election, but the ND flags are all False →
            # an explicit DELIVERY_DISABLED skip, never a claim/send
            delivery = runtime.delivery_stack.runtime
            assert delivery.flags.delivery_enabled is False
            assert delivery.flags.claiming_enabled is False
            cycle = await delivery.dispatch_now()
            assert cycle is not None
            assert (
                cycle.skipped_reason
                is NotificationDeliveryDispatchSkipReason.DELIVERY_DISABLED
            )
            # lifespan shutdown: delivery first, then scheduler (both share
            # the election; the scheduler release stops it)
            await runtime.delivery_stack.runtime.release()
            await runtime.scheduler_runtime.release()
            assert runtime.scheduler.shutdown_calls == [False]
            assert runtime.scheduler_runtime.is_leader is False
            assert runtime.election.state is LeadershipState.STOPPED

    @pytest.mark.asyncio
    async def test_db_unavailable_behavior(self, runtime_engine, monkeypatch) -> None:
        """DB unavailable: disabled → acquire() never connects (no-op);
        enabled → the election degrades (never leader, no raise) and shutdown
        is clean."""
        _patch_scheduler(monkeypatch)
        state = _FakeLockState()
        state.connected = False
        monkeypatch.setattr(rc, "build_leader_election", _election_builder(state))
        async with _build(runtime_engine, config=_config()) as (runtime, _session):
            # disabled: the startup path performs NO connection attempt at all
            await runtime.scheduler_runtime.acquire()
            assert runtime.election._lock.connect_attempts == 0
            assert runtime.scheduler_runtime.is_leader is False
        async with _build(
            runtime_engine,
            config=_config(**_enabled_flags()),
        ) as (runtime2, _session2):
            # enabled: election degrades, never leader, never raises
            await runtime2.scheduler_runtime.acquire()
            assert runtime2.scheduler_runtime.health_snapshot().runtime_started is True
            await _wait_until(
                lambda: runtime2.election._lock.connect_attempts >= 1,
                what="degraded election connection attempt",
            )
            await _wait_until(
                lambda: runtime2.scheduler_runtime.is_leader is False,
                what="degraded election stays non-leader",
            )
            assert runtime2.scheduler.start_calls == 0
            await runtime2.scheduler_runtime.release()
            assert runtime2.scheduler_runtime.health_snapshot().runtime_started is False

    @pytest.mark.asyncio
    async def test_invalid_provider_configuration_logs_and_blocks(
        self, runtime_engine, monkeypatch, caplog
    ) -> None:
        """Enabling a delivery flag while only the NON-PRODUCTION stub exists
        is an explicit configuration error: logged, delivery forced OFF."""
        import logging

        _patch_election(monkeypatch)
        _patch_scheduler(monkeypatch)
        config = _config(notification_delivery_claiming_enabled=True)
        with caplog.at_level(logging.WARNING, logger="automation.runtime_composition"):
            async with _build(runtime_engine, config=config) as (runtime, _session):
                assert runtime.delivery_gate_blocked is True
                assert runtime.delivery_stack.runtime.flags.delivery_enabled is False
        assert any(
            "notification_delivery_configuration_error" in r.message
            for r in caplog.records
        ), "the configuration error must be logged (fail-safe, GAP1a §4)"


# ---------------------------------------------------------------------------
# Multi-process — the composition NEVER bypasses the advisory-lock design
# ---------------------------------------------------------------------------


class TestMultiProcessAdvisoryLock:
    @pytest.mark.asyncio
    async def test_two_compositions_one_leader_follower_idle(
        self, runtime_engine, monkeypatch
    ) -> None:
        """Two compositions over ONE advisory-lock state (two workers): exactly
        one leader; the follower stays scheduler-idle (never bootstraps)."""
        _patch_scheduler(monkeypatch)
        shared = _FakeLockState()  # ONE advisory lock across both processes
        monkeypatch.setattr(rc, "build_leader_election", _election_builder(shared))

        session_a = await new_session(runtime_engine)
        session_b = await new_session(runtime_engine)
        try:
            runtime_a = build_production_automation_runtime(
                session_a, config=_config(**_enabled_flags())
            )
            runtime_b = build_production_automation_runtime(
                session_b, config=_config(**_enabled_flags())
            )

            # A starts first and acquires leadership deterministically
            await runtime_a.scheduler_runtime.acquire()
            await _wait_until(
                lambda: runtime_a.scheduler.start_calls >= 1,
                what="leader A bootstrap",
            )
            assert runtime_a.scheduler_runtime.is_leader is True

            # B joins — the advisory lock is held → follower, scheduler-idle
            await runtime_b.scheduler_runtime.acquire()
            await asyncio.sleep(0.05)
            assert runtime_b.scheduler_runtime.is_leader is False
            assert runtime_b.scheduler.start_calls == 0  # never bootstrapped
            # follower entry points are explicit no-ops (S2)
            assert await runtime_b.scheduler_runtime.reconcile_now() is None
            assert await runtime_b.scheduler_runtime.dispatch_now() is None
            # exactly ONE leader per domain
            leaders = [
                runtime_a.scheduler_runtime.is_leader,
                runtime_b.scheduler_runtime.is_leader,
            ]
            assert leaders.count(True) == 1

            # clean shutdown both ways
            await runtime_b.scheduler_runtime.release()
            await runtime_a.scheduler_runtime.release()
            assert runtime_a.election.state is LeadershipState.STOPPED
            assert runtime_b.election.state is LeadershipState.STOPPED
        finally:
            await session_a.close()
            await session_b.close()


# ---------------------------------------------------------------------------
# Import safety — importing the module never starts any runtime
# ---------------------------------------------------------------------------


class TestImportSafety:
    def test_no_runtime_start_on_import(self) -> None:
        """Importing the composition module + building the default runtime in
        a FRESH interpreter starts nothing: acquire() with default flags is a
        no-op, delivery stays inert, shutdown is clean (exit 0)."""
        repo_root = Path(__file__).resolve().parents[4]
        code = """
import asyncio
from sqlalchemy.ext.asyncio import AsyncSession

from backend.infrastructure.automation.runtime_composition import (
    ProductionAutomationConfig,
    build_production_automation_runtime,
)

async def main() -> None:
    # unbound session: construction is lazy — nothing connects (flags OFF)
    session = AsyncSession()
    runtime = build_production_automation_runtime(
        session,
        config=ProductionAutomationConfig(
            database_url="sqlite+aiosqlite:///:memory:",
        ),
    )
    await runtime.scheduler_runtime.acquire()
    assert runtime.scheduler_runtime.health_snapshot().runtime_started is False
    assert runtime.scheduler_runtime.health_snapshot().registered_jobs == 0
    assert runtime.delivery_stack.runtime.started is False
    assert runtime.delivery_stack.runtime.matrix.ok is False
    await runtime.delivery_stack.runtime.release()
    await runtime.scheduler_runtime.release()
    print("IMPORT_SAFE_OK")

asyncio.run(main())
"""
        result = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            env={**os.environ, "PYTHONPATH": str(repo_root)},
            cwd=repo_root,
            timeout=120,
        )
        assert result.returncode == 0, result.stderr
        assert "IMPORT_SAFE_OK" in result.stdout
