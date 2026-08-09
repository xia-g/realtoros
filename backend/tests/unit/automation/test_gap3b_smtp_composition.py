"""B5 GAP3b — SMTP provider composition wiring: selection, fail-safe, health, metrics.

Covers the GAP3b continuation on ``backend/infrastructure/automation/
runtime_composition.py`` (``build_production_automation_runtime`` wiring the
GAP3a SMTP adapter by configuration), the provider surface of the ND5 health
snapshot, and the bounded label gate in ``metrics_export.py``:

Provider selection (GAP3b §1)
- NOTIFICATION_PROVIDER=smtp + valid SMTP_* config → the SMTP adapter is
  constructed via ``build_smtp_provider_from_settings`` and wired into the
  delivery service registry (CHANNEL_EMAIL); the delivery gate stays OPEN
  and ``production_ready=true``;
- NOTIFICATION_PROVIDER=smtp + INVALID SMTP config → ``SMTPProviderConfigError``
  is caught at composition time (startup readiness error, never a crash of an
  unrelated API operation) → provider NOT wired, gate blocked, error logged;
- NOTIFICATION_PROVIDER=smtp + SMTP not configured (empty SMTP_HOST) → no
  provider, gate blocked, error logged (fail-safe);
- default "stub" / unknown values resolve to ``NotificationProviderKind.STUB``
  — a value outside the bounded set can NEVER select a production provider;
  any delivery flag ON with stub → gate blocked, delivery forced OFF.

Delivery fail-safe
- delivery enabled + stub → the NON-PRODUCTION stub is never wired, the whole
  delivery domain is forced into the explicitly disabled state
  (``delivery_gate_blocked=True``; effective flags False);
- delivery enabled + smtp valid → provider constructed, gate open, effective
  delivery flags stay ON;
- startup purity: composition construction + ``acquire()`` perform ZERO
  provider calls — the provider boundary is reached only by a dispatch cycle.

Health (GAP3b §3) + metrics (GAP3b §2)
- the ND5 snapshot exposes ONLY the bounded provider dimensions: smtp →
  provider_configured=True / provider_type="smtp" / production_ready=True /
  tls_mode="starttls"; stub → configured=False / production_ready=False;
- ``validate_bounded_label`` gates provider/outcome label values; the
  collector rejects an unbounded allowlist; ``ALLOWED_LABELS`` may only
  contain bounded dimensions;
- defaults: no send, gate closed, ZERO warnings.

Harness: file-backed SQLite (aiosqlite + NullPool + ATTACH ``automation`` —
same convention as the GAP1b/ND4 delivery tests). ``build_leader_election``
and ``AsyncIOScheduler`` are replaced at the module seam (the composition's
two only external construction points); everything else is the REAL wiring.

Logging rule (S6 regression guard): every log call uses ONLY ``%s``
positional message args — never arbitrary keyword arguments.
"""

from __future__ import annotations

import asyncio
import logging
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
from backend.infrastructure.automation.metrics_export import (  # noqa: E402
    ALLOWED_LABELS,
    BOUNDED_LABEL_VALUES,
    AutomationMetricsCollector,
    CardinalityViolation,
    validate_bounded_label,
)
from backend.infrastructure.automation.runtime_composition import (  # noqa: E402
    NotificationProviderKind,
    ProductionAutomationConfig,
    ProductionAutomationRuntime,
    build_production_automation_runtime,
)
from backend.infrastructure.automation.smtp_notification_provider import (  # noqa: E402
    SMTPNotificationProvider,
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
from backend.services.automation.notification_provider import CHANNEL_EMAIL  # noqa: E402
from backend.services.automation.observability import AutomationMetrics  # noqa: E402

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
# as test_gap1_runtime_composition.py / test_notification_delivery_runtime.py).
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

TEST_DATABASE_URL = "postgresql+asyncpg://test:test@127.0.0.1:1/test"


# ---------------------------------------------------------------------------
# Harness (file-backed SQLite, real COMMIT semantics)
# ---------------------------------------------------------------------------


@pytest_asyncio.fixture
async def runtime_engine(tmp_path):
    automation_db = tmp_path / "gap3b_automation.db"
    eng = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path}/gap3b_main.db", poolclass=NullPool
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

    def get_jobs(self) -> list[object]:
        return list(self.jobs.values())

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
        self.start_calls += 1

    def shutdown(self, wait: bool = True) -> None:
        self.shutdown_calls.append(wait)


def _election_builder(state: _FakeLockState | None = None):
    """Replace ``runtime_composition.build_leader_election`` with a fake-lock
    builder (leadership deterministic — the fake lock has no real awaits)."""

    def _build(database_url, *, worker_id=None, settings=None, namespace=None):
        from backend.services.automation.leadership import LeaderElection, WorkerId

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


def _delivery_flags(**overrides) -> dict:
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


# ---------------------------------------------------------------------------
# Settings doubles (duck-typed — SMTPProviderConfig.from_settings reads the
# same attribute names off any object)
# ---------------------------------------------------------------------------


class _FakeSettings:
    """Valid, production-capable SMTP configuration (GAP3a §3 conventions)."""

    NOTIFICATION_PROVIDER = "smtp"
    SMTP_HOST = "smtp.example.com"
    SMTP_PORT = 587
    SMTP_USERNAME = ""
    SMTP_PASSWORD = ""
    SMTP_FROM_ADDRESS = "no-reply@example.com"
    SMTP_FROM_DISPLAY_NAME = ""
    SMTP_TLS_MODE = "starttls"
    SMTP_CONNECTION_TIMEOUT_SECONDS = 10.0
    SMTP_SEND_TIMEOUT_SECONDS = 30.0
    SMTP_EHLO_HOSTNAME = ""
    SMTP_MESSAGE_ID_DOMAIN = "example.com"
    SMTP_ALLOW_INSECURE_DEV_ONLY = False


VALID_SMTP_SETTINGS = _FakeSettings()


class _InvalidSmtpSettings(_FakeSettings):
    """Host set but no valid from_address → SMTPProviderConfigError."""

    SMTP_FROM_ADDRESS = ""


class _UnconfiguredSmtpSettings(_FakeSettings):
    """SMTP not configured at all (empty host) → provider None."""

    SMTP_HOST = ""


@asynccontextmanager
async def _build(eng, *, config: ProductionAutomationConfig, settings=None, close: bool = True):
    """Composition over a fresh session; yields (runtime, session)."""
    session = await new_session(eng)
    runtime = build_production_automation_runtime(session, config=config, settings=settings)
    try:
        yield runtime, session
    finally:
        if close:
            await session.close()


# ---------------------------------------------------------------------------
# Provider selection (GAP3b §1)
# ---------------------------------------------------------------------------


class TestProviderSelection:
    @pytest.mark.asyncio
    async def test_smtp_valid_selection_constructs_provider_and_wires_registry(
        self, runtime_engine, monkeypatch
    ) -> None:
        """NOTIFICATION_PROVIDER=smtp + valid SMTP_* config → the SMTP adapter
        is constructed via ``build_smtp_provider_from_settings`` and wired
        into the delivery service registry; the delivery gate stays OPEN."""
        _patch_election(monkeypatch)
        _patch_scheduler(monkeypatch)
        config = _config(**_delivery_flags(notification_provider="smtp"))
        async with _build(
            runtime_engine, config=config, settings=VALID_SMTP_SETTINGS
        ) as (runtime, _session):
            assert isinstance(runtime, ProductionAutomationRuntime)
            assert isinstance(runtime.delivery_provider, SMTPNotificationProvider)
            assert runtime.delivery_provider.is_production_ready is True
            # the runtime keeps the settings object it was built from
            assert runtime.settings is VALID_SMTP_SETTINGS
            # gate OPEN — the provider is wired into the delivery service
            assert runtime.delivery_gate_blocked is False
            service = runtime.delivery_stack.service
            assert service._provider_registry is not None
            assert (
                service._provider_registry.provider_for(CHANNEL_EMAIL)
                is runtime.delivery_provider
            )
            # effective delivery flags stay ON (nothing was forced off)
            assert runtime.delivery_stack.runtime.flags.delivery_enabled is True
            assert service.delivery_enabled is True

    @pytest.mark.asyncio
    async def test_smtp_invalid_config_gate_blocked(
        self, runtime_engine, monkeypatch, caplog
    ) -> None:
        """NOTIFICATION_PROVIDER=smtp with INVALID SMTP config → the
        SMTPProviderConfigError is caught at composition time (startup
        readiness error — never a crash), the provider is NOT wired and the
        delivery gate stays blocked."""
        _patch_election(monkeypatch)
        _patch_scheduler(monkeypatch)
        config = _config(**_delivery_flags(notification_provider="smtp"))
        with caplog.at_level(logging.WARNING, logger="automation.runtime_composition"):
            async with _build(
                runtime_engine, config=config, settings=_InvalidSmtpSettings
            ) as (runtime, _session):
                assert runtime.delivery_provider is None
                assert runtime.delivery_gate_blocked is True
                assert runtime.delivery_stack.service._provider_registry is None
                assert runtime.delivery_stack.runtime.flags.delivery_enabled is False
        assert any(
            "invalid SMTP provider configuration" in r.message for r in caplog.records
        ), "the invalid-SMTP configuration error must be logged (fail-safe, GAP3b §1)"

    @pytest.mark.asyncio
    async def test_smtp_unconfigured_gate_blocked(
        self, runtime_engine, monkeypatch, caplog
    ) -> None:
        """NOTIFICATION_PROVIDER=smtp but SMTP not configured (empty SMTP_HOST)
        → no provider is constructed (``build_smtp_provider_from_settings``
        returns None) and the delivery gate stays blocked."""
        _patch_election(monkeypatch)
        _patch_scheduler(monkeypatch)
        config = _config(**_delivery_flags(notification_provider="smtp"))
        with caplog.at_level(logging.WARNING, logger="automation.runtime_composition"):
            async with _build(
                runtime_engine, config=config, settings=_UnconfiguredSmtpSettings
            ) as (runtime, _session):
                assert runtime.delivery_provider is None
                assert runtime.delivery_gate_blocked is True
                assert runtime.delivery_stack.service._provider_registry is None
        assert any(
            "SMTP is not configured" in r.message for r in caplog.records
        ), "the unconfigured-SMTP error must be logged (fail-safe, GAP3b §1)"

    def test_unknown_provider_value_fails_safe_to_stub(self, monkeypatch) -> None:
        """A NOTIFICATION_PROVIDER value outside the BOUNDED set resolves to
        STUB — it can NEVER select a production provider (GAP3b §1)."""
        assert rc._resolve_provider_kind("smtp") is NotificationProviderKind.SMTP
        assert rc._resolve_provider_kind("stub") is NotificationProviderKind.STUB
        assert rc._resolve_provider_kind("slack") is NotificationProviderKind.STUB
        assert rc._resolve_provider_kind("") is NotificationProviderKind.STUB
        assert rc._resolve_provider_kind(None) is NotificationProviderKind.STUB
        assert rc._resolve_provider_kind("  SMTP  ") is NotificationProviderKind.SMTP


# ---------------------------------------------------------------------------
# Delivery fail-safe — stub never wired, startup never sends
# ---------------------------------------------------------------------------


class TestDeliveryFailSafe:
    @pytest.mark.asyncio
    async def test_delivery_enabled_stub_default_fails_safe(
        self, runtime_engine, monkeypatch, caplog
    ) -> None:
        """Delivery flags ON with the default stub provider → the NON-
        PRODUCTION stub is NEVER wired; the delivery domain is forced into
        the explicitly disabled state (gate blocked, effective flags OFF)."""
        _patch_election(monkeypatch)
        _patch_scheduler(monkeypatch)
        config = _config(**_delivery_flags(notification_provider="stub"))
        with caplog.at_level(logging.WARNING, logger="automation.runtime_composition"):
            async with _build(runtime_engine, config=config) as (runtime, _session):
                assert runtime.delivery_provider is None
                assert runtime.delivery_gate_blocked is True
                stack = runtime.delivery_stack
                assert stack.service._provider_registry is None
                assert stack.runtime.flags.delivery_enabled is False
                assert stack.runtime.flags.claiming_enabled is False
                assert stack.runtime.flags.recovery_enabled is False
                assert stack.service.delivery_enabled is False
                # ND5 health reflects the forced-disabled state explicitly
                health = await stack.health_builder.build()
                assert health.delivery_enabled is False
                assert health.provider_configured is False
        assert any(
            "notification_delivery_configuration_error" in r.message
            for r in caplog.records
        ), "the stub-with-delivery configuration error must be logged (GAP1a §4)"

    @pytest.mark.asyncio
    async def test_delivery_enabled_smtp_valid_gate_open_production_ready(
        self, runtime_engine, monkeypatch
    ) -> None:
        """Delivery flags ON + smtp valid → the production provider is wired,
        the gate stays OPEN and effective delivery stays enabled."""
        _patch_election(monkeypatch)
        _patch_scheduler(monkeypatch)
        config = _config(**_delivery_flags(notification_provider="smtp"))
        async with _build(
            runtime_engine, config=config, settings=VALID_SMTP_SETTINGS
        ) as (runtime, _session):
            assert runtime.delivery_gate_blocked is False
            assert runtime.delivery_provider is not None
            assert runtime.delivery_provider.is_production_ready is True
            assert runtime.delivery_stack.runtime.flags.delivery_enabled is True

    @pytest.mark.asyncio
    async def test_no_provider_send_on_startup(self, runtime_engine, monkeypatch) -> None:
        """Startup purity (GAP3b §1): composition construction + ``acquire()``
        perform ZERO provider calls — the provider boundary is reached ONLY by
        an explicit dispatch cycle with actual work."""
        _patch_election(monkeypatch)
        _patch_scheduler(monkeypatch)
        config = _config(**_delivery_flags(notification_provider="smtp"))
        async with _build(
            runtime_engine, config=config, settings=VALID_SMTP_SETTINGS
        ) as (runtime, _session):
            provider = runtime.delivery_provider
            assert provider is not None
            calls: list = []
            original_send = provider.send

            async def _counting_send(message, context):
                calls.append(message)
                return await original_send(message, context)

            provider.send = _counting_send  # instance attr shadows the method
            await runtime.delivery_stack.runtime.acquire()
            assert calls == []  # acquire() never touches the provider
            # an explicit cycle over an EMPTY ledger also sends nothing
            await runtime.delivery_stack.runtime.dispatch_now()
            assert calls == []
            await runtime.delivery_stack.runtime.release()


# ---------------------------------------------------------------------------
# Health provider surface (GAP3b §3) + bounded metrics label (GAP3b §2)
# ---------------------------------------------------------------------------


class TestHealthAndMetrics:
    @pytest.mark.asyncio
    async def test_health_smtp_configured_ready_stub_not_ready(
        self, runtime_engine, monkeypatch
    ) -> None:
        """The ND5 health snapshot exposes ONLY the bounded provider
        dimensions: smtp → configured/ready/type/tls_mode; the stub default →
        not configured, never production-ready (I28 — no credentials, no
        recipient data, no raw SMTP errors)."""
        _patch_election(monkeypatch)
        _patch_scheduler(monkeypatch)
        smtp_config = _config(**_delivery_flags(notification_provider="smtp"))
        async with _build(
            runtime_engine, config=smtp_config, settings=VALID_SMTP_SETTINGS
        ) as (runtime, _session):
            snap = await runtime.delivery_stack.health_builder.build()
            assert snap.delivery_enabled is True
            assert snap.provider_configured is True
            assert snap.provider_type == "smtp"
            assert snap.provider_production_ready is True
            assert snap.provider_tls_mode == "starttls"
            # empty ledger → no classification (bounded, never a raw error)
            assert snap.last_failure_classification is None

        stub_config = _config(**_delivery_flags(notification_provider="stub"))
        async with _build(runtime_engine, config=stub_config) as (runtime, _session):
            snap = await runtime.delivery_stack.health_builder.build()
            assert snap.delivery_enabled is False
            assert snap.provider_configured is False
            assert snap.provider_type is None
            assert snap.provider_production_ready is False
            assert snap.provider_tls_mode is None

    def test_metrics_provider_label_bounded(self) -> None:
        """GAP3b §2: the ONLY provider label values are the bounded set
        {smtp, stub}; outcome values are the bounded delivery terminal
        statuses; ALLOWED_LABELS may only contain bounded dimensions and the
        collector rejects an unbounded allowlist (fail loud, plan §11.2)."""
        # bounded values pass the single label gate
        assert validate_bounded_label("provider", "smtp") == "smtp"
        assert validate_bounded_label("provider", "stub") == "stub"
        assert validate_bounded_label("outcome", "sent") == "sent"
        assert validate_bounded_label("outcome", "permanently_failed") == "permanently_failed"
        # a provider value outside the bounded set fails LOUD
        for value in ("slack", "email", "push", "any-tenant-provider"):
            with pytest.raises(CardinalityViolation):
                validate_bounded_label("provider", value)
        with pytest.raises(CardinalityViolation):
            validate_bounded_label("outcome", "something_else")
        # an unknown label dimension is never bounded
        with pytest.raises(CardinalityViolation):
            validate_bounded_label("user_id", "u-1")
        # ALLOWED_LABELS may only contain bounded dimensions (GAP3b §2)
        assert ALLOWED_LABELS <= frozenset(BOUNDED_LABEL_VALUES)
        # the collector rejects an unbounded allowlist at construction
        with pytest.raises(CardinalityViolation):
            AutomationMetricsCollector(
                AutomationMetrics(), label_allowlist=frozenset({"user_id"})
            )
        # ... and accepts the bounded dimensions
        AutomationMetricsCollector(
            AutomationMetrics(), label_allowlist=frozenset({"provider", "outcome"})
        )

    @pytest.mark.asyncio
    async def test_defaults_no_send_gate_closed_zero_warnings(
        self, runtime_engine, monkeypatch, caplog
    ) -> None:
        """Default configuration (all flags OFF, provider=stub): nothing is
        wired, nothing can send, the production delivery gate is closed, the
        runtime stays constructed-but-inert, and ZERO warnings are emitted."""
        _patch_election(monkeypatch)
        _patch_scheduler(monkeypatch)
        config = _config()  # every flag OFF, provider defaults to stub
        with caplog.at_level(logging.WARNING, logger="automation.runtime_composition"):
            async with _build(runtime_engine, config=config) as (runtime, _session):
                # no provider wired → nothing can send
                assert runtime.delivery_provider is None
                assert runtime.delivery_stack.service._provider_registry is None
                # nothing requested → the gate is closed (not force-blocked);
                # the runtime stays constructed and inert
                assert runtime.delivery_gate_blocked is False
                assert runtime.delivery_stack.runtime.flags.delivery_enabled is False
                assert runtime.delivery_stack.runtime.started is False
                assert runtime.scheduler.start_calls == 0
                assert runtime.scheduler.get_jobs() == []
                health = await runtime.delivery_stack.health_builder.build()
                assert health.delivery_enabled is False
                assert health.provider_configured is False
                assert health.provider_production_ready is False
                assert health.provider_type is None
        # default wiring emits ZERO configuration warnings
        assert [
            r for r in caplog.records if r.name == "automation.runtime_composition"
        ] == []
