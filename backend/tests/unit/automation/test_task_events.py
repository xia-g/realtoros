"""Integration tests — task.* outbox events + TaskOrchestrator over the real
SQLAlchemy repository and emitter (B5 assignment slice part 1).

Runs on SQLite (aiosqlite). Two harnesses:

- in-memory (StaticPool + ATTACH 'automation') for emitter envelope tests —
  the emitter writes into ``event_outbox`` in the caller's transaction.
- file-backed (NullPool — fresh connection per checkout) to PROVE the
  orchestrator owns commit/rollback: a second connection cannot see
  uncommitted rows, and CAN see committed ones.

Coverage:
- task.created / completed / cancelled / expired envelopes in event_outbox:
  event_type, correlation_id, causation_id (metadata), producer, payload
  mirroring the frozen DTOs (freeze §5.2)
- idempotent re-emission with the same event_id → exactly one outbox row
- orchestrator create → task row + outbox row COMMITTED atomically
- orchestrator duplicate job_key → same task id, still ONE outbox row
- orchestrator failure (emitter error) → ROLLBACK: no task row, no outbox row
- DealGateway: deal snapshot read (org + created_by), unknown id → None,
  soft-deleted deal → None
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest_asyncio
from sqlalchemy import event, text, Table, Column  # noqa: E402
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
from backend.infrastructure.automation import (  # noqa: E402
    SQLAlchemyAutomationTaskEventEmitter,
    SQLAlchemyAutomationTaskRepository,
    SQLAlchemyDealGateway,
    SQLAlchemyTransaction,
)
from backend.models.automation_task import AutomationTask  # noqa: E402
from backend.models.deal import Deal  # noqa: E402
from backend.services.automation.contracts import (  # noqa: E402
    TaskCancelledEvent,
    TaskCompletedEvent,
    TaskCreatedEvent,
    TaskExpiredEvent,
)
from backend.services.automation.domain.primitives import (  # noqa: E402
    CausationId,
    CorrelationId,
    IdempotencyKey,
    OrganizationId,
    SourceIdentity,
    utc_now,
)
from backend.services.automation.domain.enums import TaskPriority  # noqa: E402
from backend.services.automation.ports import AuditEntry  # noqa: E402
from backend.services.automation.task_orchestrator import (  # noqa: E402
    PRODUCER,
    TASK_CANCELLED,
    TASK_COMPLETED,
    TASK_CREATED,
    TASK_EXPIRED,
    TaskOrchestratorService,
)

AUTOMATION_TABLES = [AutomationTask.__table__, Deal.__table__]

_TENANTS_STUB_DDL = (
    "CREATE TABLE IF NOT EXISTS tenants (tenant_id VARCHAR(36) PRIMARY KEY)"
)

# Stub for the canonical ``app.organizations`` table (no ORM model): the deal
# gateway resolves the deal's organization through ``tenant_id``, so the org id
# must be readable from this table and must differ from the tenant id.
_ORGANIZATIONS_STUB_DDL = """
CREATE TABLE IF NOT EXISTS app.organizations (
    organization_id VARCHAR(36) PRIMARY KEY,
    tenant_id       VARCHAR(36) NOT NULL,
    deleted_at      DATETIME
)
"""

# Stub for the FK target `public.tenants` (no ORM model exists for it — the
# production table is managed by canonical bootstrap DDL). Declared in the same
# MetaData so `create_all` can resolve Deal.tenant_id's foreign key.
_TENANTS_STUB = Table(
    "tenants",
    Base.metadata,
    Column("tenant_id", PG_UUID(as_uuid=False), primary_key=True),
    schema="public",
)

# Deal.created_by -> public.users; same stub approach (ORM model lives outside
# the automation test scope).
_USERS_STUB = Table(
    "users",
    Base.metadata,
    Column("user_id", PG_UUID(as_uuid=False), primary_key=True),
    schema="public",
)

# NOTE: no stub for app.properties — the real ORM model (backend.models.property)
# is already registered via `import backend.models`; the fixture only needs the
# `app` schema attached (below) for create_all to place it there.
_APP_DB = None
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


NOW = utc("2026-08-06T10:00:00Z")


class _AuditSink:
    def __init__(self) -> None:
        self.entries: list[AuditEntry] = []

    async def write(self, entry: AuditEntry) -> None:
        self.entries.append(entry)


@pytest_asyncio.fixture
async def engine():
    """In-memory SQLite — shared connection (StaticPool) for emitter tests."""
    eng = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    async with eng.begin() as conn:
        await conn.execute(text("ATTACH DATABASE ':memory:' AS automation"))
        await conn.execute(text("ATTACH DATABASE ':memory:' AS public"))
        await conn.execute(text("ATTACH DATABASE ':memory:' AS app"))
        await conn.execute(text(_TENANTS_STUB_DDL.replace("tenants", "public.tenants", 1)))
        await conn.run_sync(lambda c: Base.metadata.create_all(c, tables=AUTOMATION_TABLES))
        await conn.execute(text(_ORGANIZATIONS_STUB_DDL))
        await conn.execute(text(OUTBOX_DDL))
    yield eng
    await eng.dispose()


@pytest_asyncio.fixture
async def session(engine):
    """Session over the shared in-memory connection — no commit, no outer tx."""
    s = AsyncSession(bind=engine, expire_on_commit=False)
    yield s
    await s.close()


@pytest_asyncio.fixture
async def file_engine(tmp_path):
    """File-backed SQLite, fresh connection per checkout (NullPool).

    ``automation`` is a FILE-backed attached schema (not ``:memory:``): every
    NullPool connection re-attaches the same file via the connect event, so a
    second connection sees committed rows and NOT uncommitted ones.
    """
    automation_db = tmp_path / "automation.db"
    tenants_db = tmp_path / "public_tenants.db"
    app_db = tmp_path / "app.db"
    eng = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path / 'task_orch_test.db'}", poolclass=NullPool
    )

    @event.listens_for(eng.sync_engine, "connect")
    def _attach_automation(dbapi_conn, _record):  # noqa: ARG001
        dbapi_conn.execute(f"ATTACH DATABASE '{automation_db}' AS automation")
        dbapi_conn.execute(f"ATTACH DATABASE '{tenants_db}' AS public")
        dbapi_conn.execute(f"ATTACH DATABASE '{app_db}' AS app")
        dbapi_conn.execute(
            "CREATE TABLE IF NOT EXISTS public.tenants (tenant_id VARCHAR(36) PRIMARY KEY)"
        )
        dbapi_conn.execute(
            "CREATE TABLE IF NOT EXISTS app.properties (property_id VARCHAR(36) PRIMARY KEY)"
        )

    async with eng.begin() as conn:
        await conn.run_sync(lambda c: Base.metadata.create_all(c, tables=AUTOMATION_TABLES))
        await conn.execute(text(OUTBOX_DDL))
    yield eng
    await eng.dispose()


async def _outbox_rows(session) -> list[dict]:
    result = await session.execute(
        text("SELECT id, event_type, aggregate_type, aggregate_id, payload, metadata, status FROM event_outbox ORDER BY event_type")
    )
    return [dict(r._mapping) for r in result.all()]


async def _task_rows(session) -> list[dict]:
    result = await session.execute(
        text("SELECT id, organization_id, job_key, status FROM automation.automation_tasks")
    )
    return [dict(r._mapping) for r in result.all()]


def _make_created_event(**overrides) -> TaskCreatedEvent:
    base = dict(
        event_type=TASK_CREATED,
        organization_id=uuid4(),
        correlation_id=str(uuid4()),
        occurred_at=NOW,
        task_id=uuid4(),
        task_type="REVIEW",
        priority="NORMAL",
        status="PENDING",
        deal_id=uuid4(),
        title="Review deal",
        description=None,
        assigned_to=None,
        assigned_role=None,
        due_date=None,
        trigger_event_type="document.ready",
        trigger_event_id=uuid4(),
        created_at=NOW,
    )
    base.update(overrides)
    return TaskCreatedEvent(**base)


class TestTaskEventEmitter:
    async def test_emit_created_writes_frozen_envelope(self, session) -> None:
        emitter = SQLAlchemyAutomationTaskEventEmitter(session)
        event = _make_created_event()
        causation = str(uuid4())
        await emitter.emit_created(event, causation_id=causation)

        rows = await _outbox_rows(session)
        assert len(rows) == 1
        row = rows[0]
        assert row["event_type"] == TASK_CREATED
        assert row["aggregate_type"] == "AutomationTask"
        assert row["aggregate_id"] == str(event.task_id)
        assert row["status"] == "pending"

        payload = json.loads(row["payload"])
        assert payload["event_type"] == TASK_CREATED
        assert payload["task_id"] == str(event.task_id)
        assert payload["organization_id"] == str(event.organization_id)
        assert payload["correlation_id"] == event.correlation_id
        assert payload["status"] == "PENDING"
        assert payload["trigger_event_id"] == str(event.trigger_event_id)
        assert payload["assigned_to"] is None  # S2 owns assignment fields

        metadata = json.loads(row["metadata"])
        assert metadata["producer"] == PRODUCER
        assert metadata["event_version"] == 1
        assert metadata["causation_id"] == causation
        assert metadata["correlation_id"] == event.correlation_id

    async def test_emit_all_task_event_types(self, session) -> None:
        emitter = SQLAlchemyAutomationTaskEventEmitter(session)
        task_id = uuid4()
        org = uuid4()
        now = NOW
        await emitter.emit_created(
            _make_created_event(task_id=task_id, organization_id=org)
        )
        await emitter.emit_completed(
            TaskCompletedEvent(
                event_type=TASK_COMPLETED,
                organization_id=org,
                correlation_id=str(uuid4()),
                occurred_at=now,
                task_id=task_id,
                completed_by="system",
                completed_at=now,
                notes=None,
            )
        )
        await emitter.emit_cancelled(
            TaskCancelledEvent(
                event_type=TASK_CANCELLED,
                organization_id=org,
                correlation_id=str(uuid4()),
                occurred_at=now,
                task_id=task_id,
                cancelled_by="user-x",
                reason="deal advanced",
            )
        )
        await emitter.emit_expired(
            TaskExpiredEvent(
                event_type=TASK_EXPIRED,
                organization_id=org,
                correlation_id=str(uuid4()),
                occurred_at=now,
                task_id=task_id,
                due_date=now,
            )
        )
        rows = await _outbox_rows(session)
        assert {r["event_type"] for r in rows} == {
            TASK_CREATED,
            TASK_COMPLETED,
            TASK_CANCELLED,
            TASK_EXPIRED,
        }

    async def test_reemit_same_event_id_idempotent(self, session) -> None:
        """ON CONFLICT (id) DO UPDATE — replay with the same event_id cannot
        duplicate the outbox row (replay-safe, I10)."""
        emitter = SQLAlchemyAutomationTaskEventEmitter(session)
        event = _make_created_event()
        eid = uuid4()
        await emitter.emit_created(event, event_id=eid)
        await emitter.emit_created(event, event_id=eid)
        rows = await _outbox_rows(session)
        assert len(rows) == 1
        assert rows[0]["id"] == str(eid)

    async def test_emitter_never_commits(self, file_engine) -> None:
        """A second connection cannot see the outbox row until commit."""
        async with AsyncSession(bind=file_engine) as s1:
            emitter = SQLAlchemyAutomationTaskEventEmitter(s1)
            await emitter.emit_created(_make_created_event())
        async with AsyncSession(bind=file_engine) as s2:
            rows = await _outbox_rows(s2)
            assert rows == []  # nothing committed by the emitter


class TestTaskOrchestratorIntegration:
    async def _orch(self, session, *, audit=None, assignment=None):
        return TaskOrchestratorService(
            task_repository=SQLAlchemyAutomationTaskRepository(session),
            event_emitter=SQLAlchemyAutomationTaskEventEmitter(session),
            audit_writer=audit or _AuditSink(),
            transaction=SQLAlchemyTransaction(session),
            assignment_service=assignment,
        )

    async def _create_kwargs(self, **overrides) -> dict:
        base = dict(
            task_type="REVIEW",
            deal_id=uuid4(),
            organization_id=OrganizationId(uuid4()),
            priority=TaskPriority.NORMAL,
            title="Integration review",
            description=None,
            trigger_event_type="document.ready",
            trigger_event_id=uuid4(),
            correlation_id=CorrelationId(uuid4()),
            causation_id=CausationId(uuid4()),
            due_date=utc_now(),
            job_key=IdempotencyKey.task("REVIEW", uuid4(), "stage-a", uuid4()),
        )
        base.update(overrides)
        return base

    async def test_create_commits_task_and_event(self, file_engine) -> None:
        async with AsyncSession(bind=file_engine) as s1:
            orch = await self._orch(s1)
            kwargs = await self._create_kwargs()
            task_id = await orch.create_task(**kwargs)
            assert task_id is not None
        # Second connection (NullPool) — sees ONLY committed rows.
        async with AsyncSession(bind=file_engine) as s2:
            tasks = await _task_rows(s2)
            assert len(tasks) == 1
            assert tasks[0]["status"] == "PENDING"
            outbox = await _outbox_rows(s2)
            assert len(outbox) == 1
            assert outbox[0]["event_type"] == TASK_CREATED
            payload = json.loads(outbox[0]["payload"])
            assert payload["task_id"] == str(task_id)
            assert payload["correlation_id"] == str(kwargs["correlation_id"])

    async def test_duplicate_job_key_single_outbox_row(self, file_engine) -> None:
        async with AsyncSession(bind=file_engine) as s1:
            orch = await self._orch(s1)
            kwargs = await self._create_kwargs()
            first = await orch.create_task(**kwargs)
            second = await orch.create_task(**kwargs)
            assert second == first
        async with AsyncSession(bind=file_engine) as s2:
            tasks = await _task_rows(s2)
            outbox = await _outbox_rows(s2)
            assert len(tasks) == 1
            assert len(outbox) == 1  # no second task.created event

    async def test_failure_rolls_back_atomically(self, file_engine) -> None:
        """Emitter failure AFTER the repo insert → rollback: no task row, no
        outbox row (one command = one transaction)."""
        async with AsyncSession(bind=file_engine) as s1:
            class _RaisingEmitter(SQLAlchemyAutomationTaskEventEmitter):
                async def emit_created(self, event, *, causation_id=None, event_id=None):
                    raise RuntimeError("outbox write failed")

            orch = TaskOrchestratorService(
                task_repository=SQLAlchemyAutomationTaskRepository(s1),
                event_emitter=_RaisingEmitter(s1),
                audit_writer=_AuditSink(),
                transaction=SQLAlchemyTransaction(s1),
            )
            kwargs = await self._create_kwargs()
            try:
                await orch.create_task(**kwargs)
                raise AssertionError("expected RuntimeError")
            except RuntimeError:
                pass
        async with AsyncSession(bind=file_engine) as s2:
            assert await _task_rows(s2) == []
            assert await _outbox_rows(s2) == []

    async def test_complete_emits_event_committed(self, file_engine) -> None:
        async with AsyncSession(bind=file_engine) as s1:
            orch = await self._orch(s1)
            kwargs = await self._create_kwargs()
            task_id = await orch.create_task(**kwargs)
            repo = SQLAlchemyAutomationTaskRepository(s1)
            await repo.claim(kwargs["organization_id"].value, task_id, claimed_at=utc_now())
            await orch.complete(
                task_id=task_id,
                organization_id=kwargs["organization_id"],
                completed_by=SourceIdentity.user(uuid4()),
                notes="done",
                job_key=IdempotencyKey(f"complete:{task_id}"),
            )
        async with AsyncSession(bind=file_engine) as s2:
            tasks = await _task_rows(s2)
            assert tasks[0]["status"] == "COMPLETED"
            outbox = await _outbox_rows(s2)
            assert {r["event_type"] for r in outbox} == {TASK_CREATED, TASK_COMPLETED}


class TestSQLAlchemyDealGateway:
    async def test_get_deal_snapshot(self, engine) -> None:
        deal_id, tenant, org, creator = uuid4(), uuid4(), uuid4(), uuid4()
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO app.organizations (organization_id, tenant_id) "
                    "VALUES (:org, :tenant)"
                ),
                {"org": str(org), "tenant": str(tenant)},
            )
            await conn.execute(
                text("INSERT INTO deals (deal_id, tenant_id, deal_number, deal_stage, property_id, lead_agent_id, transaction_price, target_closing_date, created_by, version, created_at, updated_at) VALUES (:id, :tenant, :number, 'INITIATION', :prop, :agent, 100, :start, :created_by, 1, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"),
                {
                    "id": str(deal_id),
                    "prop": str(uuid4()),
                    "agent": str(uuid4()),
                    "number": f"D-{deal_id.hex[:8]}",
                    "start": "2026-08-01",
                    "created_by": str(creator),
                    "tenant": str(tenant),
                },
            )
        async with AsyncSession(bind=engine) as s:
            gateway = SQLAlchemyDealGateway(s)
            ref = await gateway.get_deal(deal_id)
            assert ref is not None
            # The org comes from app.organizations, never from deals.tenant_id.
            assert ref.organization_id == org
            assert ref.organization_id != tenant
            assert ref.created_by == creator

    async def test_deal_without_active_organization(self, engine) -> None:
        """No active org row for the tenant → org-less snapshot (audited skip)."""
        deal_id, tenant = uuid4(), uuid4()
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO app.organizations (organization_id, tenant_id, deleted_at) "
                    "VALUES (:org, :tenant, :deleted)"
                ),
                {"org": str(uuid4()), "tenant": str(tenant), "deleted": "2026-08-01 00:00:00"},
            )
            await conn.execute(
                text("INSERT INTO deals (deal_id, tenant_id, deal_number, deal_stage, property_id, lead_agent_id, transaction_price, target_closing_date, version, created_at, updated_at) VALUES (:id, :tenant, :number, 'INITIATION', :prop, :agent, 100, :start, 1, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"),
                {
                    "id": str(deal_id),
                    "prop": str(uuid4()),
                    "agent": str(uuid4()),
                    "number": f"D-{deal_id.hex[:8]}",
                    "start": "2026-08-01",
                    "tenant": str(tenant),
                },
            )
        async with AsyncSession(bind=engine) as s:
            ref = await SQLAlchemyDealGateway(s).get_deal(deal_id)
            assert ref is not None
            assert ref.organization_id is None

    async def test_other_tenant_organization_is_not_used(self, engine) -> None:
        deal_id, tenant, other_tenant = uuid4(), uuid4(), uuid4()
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO app.organizations (organization_id, tenant_id) "
                    "VALUES (:org, :tenant)"
                ),
                {"org": str(uuid4()), "tenant": str(other_tenant)},
            )
            await conn.execute(
                text("INSERT INTO deals (deal_id, tenant_id, deal_number, deal_stage, property_id, lead_agent_id, transaction_price, target_closing_date, version, created_at, updated_at) VALUES (:id, :tenant, :number, 'INITIATION', :prop, :agent, 100, :start, 1, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"),
                {
                    "id": str(deal_id),
                    "prop": str(uuid4()),
                    "agent": str(uuid4()),
                    "number": f"D-{deal_id.hex[:8]}",
                    "start": "2026-08-01",
                    "tenant": str(tenant),
                },
            )
        async with AsyncSession(bind=engine) as s:
            ref = await SQLAlchemyDealGateway(s).get_deal(deal_id)
            assert ref is not None
            assert ref.organization_id is None

    async def test_unknown_deal_returns_none(self, engine) -> None:
        async with AsyncSession(bind=engine) as s:
            gateway = SQLAlchemyDealGateway(s)
            assert await gateway.get_deal(uuid4()) is None

    async def test_soft_deleted_deal_returns_none(self, engine) -> None:
        deal_id, creator = uuid4(), uuid4()
        async with engine.begin() as conn:
            await conn.execute(
                text("INSERT INTO deals (deal_id, tenant_id, deal_number, deal_stage, property_id, lead_agent_id, transaction_price, target_closing_date, created_by, deleted_at, version, created_at, updated_at) VALUES (:id, :org, :number, 'INITIATION', :prop, :agent, 100, :start, :created_by, :deleted, 1, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"),
                {
                    "id": str(deal_id),
                    "prop": str(uuid4()),
                    "agent": str(uuid4()),
                    "number": f"D-{deal_id.hex[:8]}",
                    "start": "2026-08-01",
                    "created_by": str(creator),
                    "org": str(uuid4()),
                    "deleted": "2026-08-02 12:00:00",
                },
            )
        async with AsyncSession(bind=engine) as s:
            gateway = SQLAlchemyDealGateway(s)
            assert await gateway.get_deal(deal_id) is None
