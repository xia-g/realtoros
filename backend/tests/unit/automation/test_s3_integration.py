"""S3 integration tests — ReminderService + EscalationService on REAL SQLAlchemy repos.

B5 S3 slice 3/3. Unlike the unit suites (fake two-phase repos), this file wires
the real repository adapters + the real outbox task emitter +
``SQLAlchemyTransaction`` onto an in-memory SQLite harness (same convention as
``test_automation_repositories.py`` / ``test_task_events.py``) and drives the
application services end-to-end:

- task → reminder creation (TaskOrchestrator creates the task row + outbox
  event; ReminderService schedules a reminder linked to it — the parent-child
  org rule is enforced by the REAL reminder repository reading the task row)
- task → escalation creation (same deal/org across TaskOrchestrator and
  EscalationService; escalation is deal-scoped, no task linkage in v1)
- reminder trigger → notification request + outbox event atomically (one tx)
- escalation trigger → notification request + outbox event atomically
- notification request boundary: organization_id ALWAYS present (I5/I17), the
  recipient is the RESOLVED user id (never hardcoded, no system-user inference,
  N3), stable dedup_key (N4) — a repeated trigger does NOT duplicate a request
- atomicity: a mid-command outbox failure rolls back the aggregate mutation AND
  the notification request row (real DB rows, not fake counters)
- org isolation across the whole S3 stack (cross-org get/send/resolve → NotFound)
- CAS claim semantics at the repo level (stale send rejected; repeat send on
  SENT is an idempotent no-op — no duplicate request/event)

The notification request boundary is a TEST-ONLY ``notification_requests``
table (raw DDL in this file): the production N1 writer (plan §14, S9) will
write into ``notifications`` — the boundary DTO and its transactional semantics
are what S3 owns and what this file proves.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.pool import StaticPool

# ---------------------------------------------------------------------------
# SQLite dialect override for PG UUID columns (test harness only).
# ---------------------------------------------------------------------------


@compiles(PG_UUID, "sqlite")
def _pg_uuid_sqlite(type_, compiler, **kw):  # noqa: ARG001
    return "VARCHAR(36)"


from backend.database import Base  # noqa: E402
import backend.models  # noqa: E402,F401,F403 — register all models
from backend.models.automation_escalation import AutomationEscalation  # noqa: E402
from backend.models.automation_reminder import AutomationReminder  # noqa: E402
from backend.models.automation_task import AutomationTask  # noqa: E402

from backend.infrastructure.automation import (  # noqa: E402
    SQLAlchemyAutomationEscalationRepository,
    SQLAlchemyAutomationReminderRepository,
    SQLAlchemyAutomationTaskEventEmitter,
    SQLAlchemyAutomationTaskRepository,
    SQLAlchemyTransaction,
)
from backend.services.automation.contracts import (  # noqa: E402
    EVENT_ESCALATION_RESOLVED,
    EVENT_ESCALATION_TRIGGERED,
    EVENT_REMINDER_ACKNOWLEDGED,
    EVENT_REMINDER_SENT,
    EscalationResolvedEvent,
    EscalationTriggeredEvent,
    ReminderAcknowledgedEvent,
    ReminderSentEvent,
)
from backend.services.automation.domain.enums import (  # noqa: E402
    EscalationStatus,
    ReminderStatus,
    TaskPriority,
    TaskStatus,
)
from backend.services.automation.domain.primitives import (  # noqa: E402
    CausationId,
    CorrelationId,
    IdempotencyKey,
    SourceIdentity,
)
from backend.services.automation.errors import (  # noqa: E402
    AutomationNotFound,
    InvalidLifecycleTransition,
    OrganizationMismatch,
)
from backend.services.automation.escalation_service import EscalationService  # noqa: E402
from backend.services.automation.ports import AuditEntry, NotificationRequest  # noqa: E402
from backend.services.automation.reminder_service import (  # noqa: E402
    REMINDER_CANCELLED_AUDIT,
    REMINDER_SCHEDULED_AUDIT,
    ReminderService,
)
from backend.services.automation.task_orchestrator import TaskOrchestratorService  # noqa: E402
from backend.services.organization.domain.models import SYSTEM_USER_ID  # noqa: E402

SYSTEM_UUID = UUID(SYSTEM_USER_ID)

AUTOMATION_TABLES = [
    AutomationTask.__table__,
    AutomationReminder.__table__,
    AutomationEscalation.__table__,
]

#: event_outbox DDL — mirrors backend/models/event_outbox.py (payload/metadata
#: are TEXT on SQLite; ``id`` UNIQUE so ON CONFLICT (id) is honored — SQLite
#: treats PRIMARY KEY as not-conflict-eligible, harness gotcha #1).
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

#: TEST-ONLY notification-request boundary table — stands in for the N1 writer
#: (plan §14, S9) so the S3 boundary (org, recipient, dedup, provenance) is
#: observable in a REAL transactional row, not just an in-memory DTO.
NOTIFICATION_REQUESTS_DDL = """
CREATE TABLE notification_requests (
    id                    VARCHAR(36) NOT NULL UNIQUE,
    notification_type     VARCHAR(50) NOT NULL,
    organization_id       VARCHAR(36),
    user_id               VARCHAR(36),
    source_aggregate_type VARCHAR(50),
    source_aggregate_id   VARCHAR(36),
    deal_id               VARCHAR(36),
    task_id               VARCHAR(36),
    workflow_id           VARCHAR(36),
    template_key          VARCHAR(100),
    dedup_key             VARCHAR(255),
    causation_id          VARCHAR(255),
    correlation_id        VARCHAR(255),
    requested_at          DATETIME,
    created_at            DATETIME
)
"""


def utc(iso: str) -> datetime:
    return datetime.fromisoformat(iso).astimezone(timezone.utc)


NOW = utc("2026-08-06T12:00:00Z")


class FrozenClock:
    def __init__(self, now: datetime) -> None:
        self._now = now

    def now(self) -> datetime:
        return self._now


@dataclass
class _AuditSink:
    entries: list[AuditEntry] = field(default_factory=list)

    async def write(self, entry: AuditEntry) -> None:
        self.entries.append(entry)


# ---------------------------------------------------------------------------
# In-test outbox emitters (reminder / escalation events) — raw-SQL inserts in
# the CALLER's transaction, idempotent per event id (same pattern as the real
# SQLAlchemyAutomationTaskEventEmitter). ``fail`` simulates an outbox write
# failure to prove one-command-one-transaction atomicity on real DB rows.
# ---------------------------------------------------------------------------


class _SqlAlchemyOutboxEmitter:
    producer = "automation-test"

    def __init__(self, session: AsyncSession, *, aggregate_type: str) -> None:
        self._session = session
        self._aggregate_type = aggregate_type
        self.fail = False

    async def _emit(
        self,
        event_type: str,
        event: object,
        *,
        causation_id: str | None,
        aggregate_id: UUID,
    ) -> None:
        if self.fail:
            raise RuntimeError("simulated outbox write failure")
        eid = uuid4()
        envelope = asdict(event)
        metadata = {
            "event_version": 1,
            "producer": self.producer,
            "aggregate_type": self._aggregate_type,
            "correlation_id": getattr(event, "correlation_id", None),
            "causation_id": causation_id,
        }
        await self._session.execute(
            text(
                """
                INSERT INTO event_outbox (
                    id, event_type, aggregate_type, aggregate_id,
                    payload, metadata, status
                ) VALUES (
                    :id, :event_type, :aggregate_type, :aggregate_id,
                    :payload, :metadata, 'pending'
                )
                ON CONFLICT (id) DO UPDATE
                SET status = 'pending',
                    payload = EXCLUDED.payload,
                    metadata = EXCLUDED.metadata
                """
            ),
            {
                "id": str(eid),
                "event_type": event_type,
                "aggregate_type": self._aggregate_type,
                "aggregate_id": str(aggregate_id),
                "payload": json.dumps(envelope, sort_keys=True, default=str),
                "metadata": json.dumps(metadata, sort_keys=True, default=str),
            },
        )


class ReminderOutboxEmitter(_SqlAlchemyOutboxEmitter):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, aggregate_type="AutomationReminder")

    async def emit_sent(
        self, event: ReminderSentEvent, *, causation_id: str | None = None
    ) -> None:
        await self._emit(EVENT_REMINDER_SENT, event, causation_id=causation_id, aggregate_id=event.reminder_id)

    async def emit_acknowledged(
        self, event: ReminderAcknowledgedEvent, *, causation_id: str | None = None
    ) -> None:
        await self._emit(EVENT_REMINDER_ACKNOWLEDGED, event, causation_id=causation_id, aggregate_id=event.reminder_id)


class EscalationOutboxEmitter(_SqlAlchemyOutboxEmitter):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, aggregate_type="AutomationEscalation")

    async def emit_triggered(
        self, event: EscalationTriggeredEvent, *, causation_id: str | None = None
    ) -> None:
        await self._emit(EVENT_ESCALATION_TRIGGERED, event, causation_id=causation_id, aggregate_id=event.escalation_id)

    async def emit_resolved(
        self, event: EscalationResolvedEvent, *, causation_id: str | None = None
    ) -> None:
        await self._emit(EVENT_ESCALATION_RESOLVED, event, causation_id=causation_id, aggregate_id=event.escalation_id)


class SqlAlchemyNotificationGateway:
    """NotificationGateway over a real transactional ``notification_requests`` row.

    Flush-only (never commits) — the caller's service owns the transaction, so
    a rolled-back command removes the row: atomicity is observable in the DB.
    """

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self.requests: list[NotificationRequest] = []

    async def create_request(self, request: NotificationRequest) -> UUID:
        rid = uuid4()
        self.requests.append(request)
        await self._session.execute(
            text(
                """
                INSERT INTO notification_requests (
                    id, notification_type, organization_id, user_id,
                    source_aggregate_type, source_aggregate_id, deal_id, task_id,
                    workflow_id, template_key, dedup_key, causation_id,
                    correlation_id, requested_at, created_at
                ) VALUES (
                    :id, :notification_type, :organization_id, :user_id,
                    :source_aggregate_type, :source_aggregate_id, :deal_id, :task_id,
                    :workflow_id, :template_key, :dedup_key, :causation_id,
                    :correlation_id, :requested_at, :created_at
                )
                """
            ),
            {
                "id": str(rid),
                "notification_type": request.notification_type,
                "organization_id": str(request.organization_id) if request.organization_id else None,
                "user_id": str(request.user_id) if request.user_id else None,
                "source_aggregate_type": request.source_aggregate_type,
                "source_aggregate_id": str(request.source_aggregate_id) if request.source_aggregate_id else None,
                "deal_id": str(request.deal_id) if request.deal_id else None,
                "task_id": str(request.task_id) if request.task_id else None,
                "workflow_id": str(request.workflow_id) if request.workflow_id else None,
                "template_key": request.template_key,
                "dedup_key": request.dedup_key,
                "causation_id": request.causation_id,
                "correlation_id": request.correlation_id,
                "requested_at": request.requested_at.isoformat() if request.requested_at else None,
                "created_at": NOW.isoformat(),
            },
        )
        return rid


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest_asyncio.fixture
async def engine():
    eng = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    async with eng.begin() as conn:
        await conn.execute(text("ATTACH DATABASE ':memory:' AS automation"))
        await conn.run_sync(lambda c: Base.metadata.create_all(c, tables=AUTOMATION_TABLES))
        await conn.execute(text(OUTBOX_DDL))
        await conn.execute(text(NOTIFICATION_REQUESTS_DDL))
    yield eng
    await eng.dispose()


@pytest_asyncio.fixture
async def session(engine):
    """Shared-connection session — service commits are directly observable."""
    s = AsyncSession(bind=engine, expire_on_commit=False)
    yield s
    await s.close()


@dataclass
class Stack:
    """Fully-wired S3 stack over one session (real repos + real outbox emitter)."""

    orchestrator: TaskOrchestratorService
    reminders: ReminderService
    escalations: EscalationService
    gateway: SqlAlchemyNotificationGateway
    reminder_emitter: ReminderOutboxEmitter
    escalation_emitter: EscalationOutboxEmitter
    audit: _AuditSink
    session: AsyncSession


@pytest_asyncio.fixture
async def stack(session):
    tx = SQLAlchemyTransaction(session)
    clock = FrozenClock(NOW)

    task_repo = SQLAlchemyAutomationTaskRepository(session)
    reminder_repo = SQLAlchemyAutomationReminderRepository(session)
    escalation_repo = SQLAlchemyAutomationEscalationRepository(session)
    task_emitter = SQLAlchemyAutomationTaskEventEmitter(session)
    reminder_emitter = ReminderOutboxEmitter(session)
    escalation_emitter = EscalationOutboxEmitter(session)
    gateway = SqlAlchemyNotificationGateway(session)
    audit = _AuditSink()

    orchestrator = TaskOrchestratorService(
        task_repository=task_repo,
        event_emitter=task_emitter,
        audit_writer=audit,
        transaction=tx,
        clock=clock,
        system_user_id=SYSTEM_UUID,
    )
    reminders = ReminderService(
        reminder_repository=reminder_repo,
        notification_gateway=gateway,
        event_emitter=reminder_emitter,
        audit_writer=audit,
        transaction=tx,
        clock=clock,
        system_user_id=SYSTEM_UUID,
    )
    escalations = EscalationService(
        escalation_repository=escalation_repo,
        notification_gateway=gateway,
        event_emitter=escalation_emitter,
        audit_writer=audit,
        transaction=tx,
        clock=clock,
        system_user_id=SYSTEM_UUID,
    )
    yield Stack(
        orchestrator=orchestrator,
        reminders=reminders,
        escalations=escalations,
        gateway=gateway,
        reminder_emitter=reminder_emitter,
        escalation_emitter=escalation_emitter,
        audit=audit,
        session=session,
    )


# ---------------------------------------------------------------------------
# Query helpers
# ---------------------------------------------------------------------------


async def _outbox_events(session) -> list[dict]:
    result = await session.execute(
        text("SELECT event_type, aggregate_type, aggregate_id, payload, status FROM event_outbox ORDER BY event_type")
    )
    return [dict(r._mapping) for r in result.all()]


async def _notification_rows(session) -> list[dict]:
    result = await session.execute(
        text(
            "SELECT notification_type, organization_id, user_id, source_aggregate_type, "
            "source_aggregate_id, deal_id, task_id, workflow_id, template_key, dedup_key, "
            "causation_id, correlation_id, requested_at FROM notification_requests ORDER BY dedup_key"
        )
    )
    return [dict(r._mapping) for r in result.all()]


async def _reminder_status(session, reminder_id: UUID) -> str | None:
    result = await session.execute(
        text(
            "SELECT status FROM automation.automation_reminders WHERE id = :id"
        ),
        {"id": reminder_id.hex},
    )
    row = result.first()
    return row[0] if row is not None else None


async def _escalation_status(session, escalation_id: UUID) -> str | None:
    result = await session.execute(
        text(
            "SELECT status FROM automation.automation_escalations WHERE id = :id"
        ),
        {"id": escalation_id.hex},
    )
    row = result.first()
    return row[0] if row is not None else None


async def _task_status(session, task_id: UUID) -> str | None:
    result = await session.execute(
        text("SELECT status FROM automation.automation_tasks WHERE id = :id"),
        {"id": task_id.hex},
    )
    row = result.first()
    return row[0] if row is not None else None


# ---------------------------------------------------------------------------
# Command helpers
# ---------------------------------------------------------------------------

ORG_A = uuid4()
ORG_B = uuid4()
DEAL_1 = uuid4()
DEAL_2 = uuid4()
USER_RECIPIENT = uuid4()  # resolved recipient for reminders/escalations
USER_ACTOR = uuid4()  # human actor for ack/resolve


def _job(key: str) -> IdempotencyKey:
    return IdempotencyKey(key)


def _trigger_event() -> tuple[str, UUID]:
    return "document.ready", uuid4()


async def create_task(stack: Stack, *, org: UUID = ORG_A, deal: UUID = DEAL_1, tag: str = "t1") -> UUID:
    event_type, event_id = _trigger_event()
    task_id = await stack.orchestrator.create_task(
        task_type="REVIEW",
        deal_id=deal,
        organization_id=org,
        priority=TaskPriority.NORMAL,
        title="Review deal documents",
        description=None,
        trigger_event_type=event_type,
        trigger_event_id=event_id,
        correlation_id=CorrelationId(uuid4()),
        causation_id=CausationId(str(event_id)),
        job_key=_job(f"task:review:{deal}:stage:{event_id}"),
    )
    return task_id


async def schedule_reminder(
    stack: Stack,
    *,
    task_id: UUID | None,
    org: UUID = ORG_A,
    deal: UUID = DEAL_1,
    recipient: UUID = USER_RECIPIENT,
    tag: str = "r1",
) -> UUID:
    event_type, event_id = _trigger_event()
    reminder_id = await stack.reminders.schedule_reminder(
        reminder_type="SLA_WARNING",
        deal_id=deal,
        organization_id=org,
        recipient_user_id=recipient,
        send_at=NOW + timedelta(hours=24),
        trigger_event_type=event_type,
        trigger_event_id=event_id,
        correlation_id=CorrelationId(uuid4()),
        causation_id=CausationId(str(event_id)),
        job_key=_job(f"reminder:SLA_WARNING:{deal}:stage:{event_id}"),
        task_id=task_id,
    )
    return reminder_id


async def trigger_escalation(
    stack: Stack,
    *,
    org: UUID = ORG_A,
    deal: UUID = DEAL_1,
    level: int = 2,
    recipient: UUID | None = USER_RECIPIENT,
    tag: str = "e1",
    event_id: UUID | None = None,
) -> UUID:
    if event_id is None:
        _, event_id = _trigger_event()
    escalation_id = await stack.escalations.trigger_escalation(
        deal_id=deal,
        organization_id=org,
        level=level,
        trigger_event_id=event_id,
        correlation_id=CorrelationId(uuid4()),
        causation_id=CausationId(str(event_id)),
        escalated_to_user_id=recipient,
        job_key=_job(f"escalation:{deal}:stage:{level}:{event_id}"),
    )
    return escalation_id


# ---------------------------------------------------------------------------
# Tests — task → reminder / escalation creation
# ---------------------------------------------------------------------------


class TestTaskToReminderIntegration:
    async def test_task_create_then_reminder_schedule_same_org(self, stack) -> None:
        """TaskOrchestrator creates the task (+ task.created outbox); ReminderService
        schedules a reminder linked to it — parent-child org rule passes on the REAL
        repo (reads the task row). Scheduling is audit-only: NO outbox event."""
        task_id = await create_task(stack)
        assert await _task_status(stack.session, task_id) == TaskStatus.PENDING.value

        reminder_id = await schedule_reminder(stack, task_id=task_id)
        assert await _reminder_status(stack.session, reminder_id) == ReminderStatus.PENDING.value

        result = await stack.session.execute(
            text(
                "SELECT organization_id, task_id, deal_id, recipient_user_id, job_key "
                "FROM automation.automation_reminders WHERE id = :id"
            ),
            {"id": reminder_id.hex},
        )
        row = result.first()
        assert row is not None
        assert UUID(row[0]) == ORG_A  # org snapshot matches the task org (I17/O1)
        assert UUID(row[1]) == task_id  # task linkage preserved
        assert UUID(row[2]) == DEAL_1
        assert UUID(row[3]) == USER_RECIPIENT  # resolved recipient at creation (N3)
        assert row[4].startswith("reminder:SLA_WARNING:")

        outbox = await _outbox_events(stack.session)
        types = sorted(r["event_type"] for r in outbox)
        assert types == ["task.created"]  # reminder scheduling emits NO outbox event
        assert all(r["status"] == "pending" for r in outbox)

        audit_names = [e.event_name for e in stack.audit.entries]
        assert REMINDER_SCHEDULED_AUDIT in audit_names

    async def test_reminder_schedule_cross_org_task_rejected_atomic(self, stack) -> None:
        """Task in org A; reminder org B with the SAME task_id → OrganizationMismatch
        from the real repo; rollback leaves no reminder row and no outbox/request
        residue (one command = one transaction)."""
        task_id = await create_task(stack, org=ORG_A, deal=DEAL_1, tag="cross")
        outbox_before = len(await _outbox_events(stack.session))

        with pytest.raises(OrganizationMismatch):
            await schedule_reminder(stack, task_id=task_id, org=ORG_B, deal=DEAL_1, tag="cross-r")

        result = await stack.session.execute(
            text("SELECT COUNT(*) FROM automation.automation_reminders")
        )
        assert result.scalar_one() == 0
        assert len(await _outbox_events(stack.session)) == outbox_before  # no reminder event
        assert await _notification_rows(stack.session) == []  # no request row

    async def test_task_then_escalation_same_deal_org(self, stack) -> None:
        """Task created for deal/org; escalation triggered for the SAME deal/org —
        both S3 services operate consistently on one deal (escalation is deal-scoped
        in v1: no task linkage)."""
        task_id = await create_task(stack, tag="escal")
        escalation_id = await trigger_escalation(stack, tag="escal")

        assert await _task_status(stack.session, task_id) == TaskStatus.PENDING.value
        assert await _escalation_status(stack.session, escalation_id) == EscalationStatus.TRIGGERED.value

        outbox = await _outbox_events(stack.session)
        types = sorted(r["event_type"] for r in outbox)
        assert types == ["escalation.triggered", "task.created"]

        rows = await _notification_rows(stack.session)
        assert len(rows) == 1
        assert rows[0]["organization_id"] == str(ORG_A)
        assert rows[0]["user_id"] == str(USER_RECIPIENT)
        assert rows[0]["source_aggregate_type"] == "escalation"


class TestReminderTriggerBoundary:
    async def test_reminder_send_notification_and_outbox_atomic(self, stack) -> None:
        """send_reminder: PENDING → SENT + notification request + reminder.sent outbox
        in ONE committed transaction; repeat send is an idempotent no-op — still
        exactly ONE request and ONE outbox row (dedup N4)."""
        reminder_id = await schedule_reminder(stack, task_id=None, tag="send")
        send_key = _job(f"reminder:send:{reminder_id}")

        await stack.reminders.send_reminder(
            reminder_id=reminder_id, organization_id=ORG_A, job_key=send_key
        )
        assert await _reminder_status(stack.session, reminder_id) == ReminderStatus.SENT.value

        rows = await _notification_rows(stack.session)
        assert len(rows) == 1
        assert rows[0]["organization_id"] == str(ORG_A)
        assert rows[0]["user_id"] == str(USER_RECIPIENT)
        assert rows[0]["dedup_key"] == send_key.value
        assert rows[0]["source_aggregate_type"] == "reminder"

        outbox = await _outbox_events(stack.session)
        sent = [r for r in outbox if r["event_type"] == EVENT_REMINDER_SENT]
        assert len(sent) == 1
        payload = json.loads(sent[0]["payload"])
        assert payload["reminder_id"] == str(reminder_id)
        assert payload["recipient_user_id"] == str(USER_RECIPIENT)
        assert payload["organization_id"] == str(ORG_A)

        # Idempotent retry (N4): no second request / event / write.
        await stack.reminders.send_reminder(
            reminder_id=reminder_id, organization_id=ORG_A, job_key=send_key
        )
        assert len(await _notification_rows(stack.session)) == 1
        assert len([r for r in await _outbox_events(stack.session) if r["event_type"] == EVENT_REMINDER_SENT]) == 1

    async def test_reminder_send_outbox_failure_rolls_back_atomic(self, stack) -> None:
        """Outbox write failure mid-send → rollback: reminder stays PENDING, the
        notification request row is GONE and no reminder.sent row exists — the
        notification request is written in the SAME transaction as the mutation."""
        reminder_id = await schedule_reminder(stack, task_id=None, tag="fail")
        stack.reminder_emitter.fail = True

        with pytest.raises(RuntimeError, match="simulated outbox write failure"):
            await stack.reminders.send_reminder(
                reminder_id=reminder_id, organization_id=ORG_A,
                job_key=_job(f"reminder:send:{reminder_id}"),
            )

        assert await _reminder_status(stack.session, reminder_id) == ReminderStatus.PENDING.value
        assert await _notification_rows(stack.session) == []  # rolled back with the tx
        outbox = await _outbox_events(stack.session)
        assert [r for r in outbox if r["event_type"] == EVENT_REMINDER_SENT] == []

    async def test_reminder_send_after_ack_rejected_no_duplicate(self, stack) -> None:
        """CANCELLED (acknowledged) reminder cannot be sent: deterministic
        InvalidLifecycleTransition + rollback — no request row is created."""
        reminder_id = await schedule_reminder(stack, task_id=None, tag="ack-send")
        await stack.reminders.acknowledge(
            reminder_id=reminder_id,
            organization_id=ORG_A,
            acknowledged_by=SourceIdentity.user(USER_ACTOR),
            job_key=_job(f"reminder:ack:{reminder_id}"),
        )
        assert await _reminder_status(stack.session, reminder_id) == ReminderStatus.CANCELLED.value

        with pytest.raises(InvalidLifecycleTransition):
            await stack.reminders.send_reminder(
                reminder_id=reminder_id, organization_id=ORG_A,
                job_key=_job(f"reminder:send:{reminder_id}:retry"),
            )
        assert await _notification_rows(stack.session) == []

    async def test_reminder_acknowledge_cancel_lifecycle_outbox(self, stack) -> None:
        """acknowledge → CANCELLED + reminder.acknowledged outbox; repeated ack →
        stable no-op (still one event); cancel after ack → stable no-op; manual
        cancel on PENDING is audit-only (no outbox event)."""
        reminder_id = await schedule_reminder(stack, task_id=None, tag="life")
        await stack.reminders.acknowledge(
            reminder_id=reminder_id,
            organization_id=ORG_A,
            acknowledged_by=SourceIdentity.user(USER_ACTOR),
            job_key=_job(f"reminder:ack:{reminder_id}"),
        )
        await stack.reminders.acknowledge(  # repeat → no-op
            reminder_id=reminder_id,
            organization_id=ORG_A,
            acknowledged_by=SourceIdentity.user(USER_ACTOR),
            job_key=_job(f"reminder:ack:{reminder_id}:retry"),
        )
        assert await _reminder_status(stack.session, reminder_id) == ReminderStatus.CANCELLED.value
        outbox = await _outbox_events(stack.session)
        acked = [r for r in outbox if r["event_type"] == EVENT_REMINDER_ACKNOWLEDGED]
        assert len(acked) == 1

        # Cancel on a CANCELLED reminder → idempotent no-op (audit-only anyway).
        await stack.reminders.cancel_reminder(
            reminder_id=reminder_id, organization_id=ORG_A,
            reason="no longer relevant", job_key=_job(f"reminder:cancel:{reminder_id}"),
        )
        assert len(await _outbox_events(stack.session)) == len(outbox)  # no new rows

        # Manual cancel of a PENDING reminder: audit-only, NO outbox event.
        r2 = await schedule_reminder(stack, task_id=None, tag="life2")
        await stack.reminders.cancel_reminder(
            reminder_id=r2, organization_id=ORG_A,
            reason="deal advanced", job_key=_job(f"reminder:cancel:{r2}"),
        )
        assert await _reminder_status(stack.session, r2) == ReminderStatus.CANCELLED.value
        types = sorted(r["event_type"] for r in await _outbox_events(stack.session))
        assert EVENT_REMINDER_SENT not in types
        audit_names = [e.event_name for e in stack.audit.entries]
        assert REMINDER_CANCELLED_AUDIT in audit_names


class TestEscalationTriggerBoundary:
    async def test_escalation_trigger_notification_and_outbox_atomic(self, stack) -> None:
        """trigger_escalation: TRIGGERED row + notification request + escalation.triggered
        outbox in ONE transaction; duplicate job_key → SAME escalation id with no
        second request/event (ID5/N4)."""
        _, event_id = _trigger_event()
        esc1 = await trigger_escalation(stack, tag="dup", event_id=event_id)
        assert await _escalation_status(stack.session, esc1) == EscalationStatus.TRIGGERED.value

        rows = await _notification_rows(stack.session)
        assert len(rows) == 1
        assert rows[0]["organization_id"] == str(ORG_A)
        assert rows[0]["user_id"] == str(USER_RECIPIENT)
        assert rows[0]["source_aggregate_type"] == "escalation"
        assert rows[0]["workflow_id"] is None  # reserved, no workflow linkage (W1)

        outbox = await _outbox_events(stack.session)
        triggered = [r for r in outbox if r["event_type"] == EVENT_ESCALATION_TRIGGERED]
        assert len(triggered) == 1

        # Deterministic job_key replay: SAME event_id → SAME job_key → SAME
        # escalation id, no duplicate request/event (ID5/N4).
        esc2 = await trigger_escalation(stack, tag="dup", event_id=event_id)
        assert esc2 == esc1
        assert len(await _notification_rows(stack.session)) == 1
        assert len([r for r in await _outbox_events(stack.session) if r["event_type"] == EVENT_ESCALATION_TRIGGERED]) == 1

    async def test_escalation_trigger_without_recipient_no_system_inference(self, stack) -> None:
        """escalated_to_user_id=None → request row with NULL user_id, org STILL
        present — no hardcoded recipient, no system-user fallback (N3)."""
        esc_id = await trigger_escalation(stack, recipient=None, tag="norec")
        assert await _escalation_status(stack.session, esc_id) == EscalationStatus.TRIGGERED.value
        rows = await _notification_rows(stack.session)
        assert len(rows) == 1
        assert rows[0]["organization_id"] == str(ORG_A)
        assert rows[0]["user_id"] is None
        assert rows[0]["dedup_key"].startswith("escalation:")

    async def test_escalation_resolve_dismiss_cas(self, stack) -> None:
        """TRIGGERED → RESOLVED (CAS) emits escalation.resolved; repeat resolve →
        idempotent no-op (still one event); dismiss after RESOLVED → frozen-invalid
        transition rejected (CAS, no write)."""
        esc_id = await trigger_escalation(stack, tag="resolve")
        await stack.escalations.resolve(
            escalation_id=esc_id,
            organization_id=ORG_A,
            resolution_type="MANUAL",
            resolved_by=SourceIdentity.user(USER_ACTOR),
            notes="handled by agent",
            job_key=_job(f"escalation:resolve:{esc_id}"),
        )
        assert await _escalation_status(stack.session, esc_id) == EscalationStatus.RESOLVED.value
        resolved = [r for r in await _outbox_events(stack.session) if r["event_type"] == EVENT_ESCALATION_RESOLVED]
        assert len(resolved) == 1
        payload = json.loads(resolved[0]["payload"])
        assert payload["resolution_type"] == "MANUAL"

        await stack.escalations.resolve(  # idempotent retry
            escalation_id=esc_id,
            organization_id=ORG_A,
            resolution_type="MANUAL",
            resolved_by=SourceIdentity.user(USER_ACTOR),
            job_key=_job(f"escalation:resolve:{esc_id}:retry"),
        )
        assert len([r for r in await _outbox_events(stack.session) if r["event_type"] == EVENT_ESCALATION_RESOLVED]) == 1

        with pytest.raises(InvalidLifecycleTransition):  # RESOLVED → DISMISSED invalid
            await stack.escalations.dismiss(
                escalation_id=esc_id,
                organization_id=ORG_A,
                dismissed_by=SourceIdentity.user(USER_ACTOR),
                job_key=_job(f"escalation:dismiss:{esc_id}"),
            )
        assert await _escalation_status(stack.session, esc_id) == EscalationStatus.RESOLVED.value


class TestNotificationBoundaryContract:
    async def test_notification_request_boundary_org_recipient_dedup(self, stack) -> None:
        """Boundary contract (plan §14 N1–N4): organization_id ALWAYS present,
        user_id = the RESOLVED recipient (NOT hardcoded, NOT the system user),
        stable dedup_key, UTC requested_at, no workflow linkage."""
        reminder_id = await schedule_reminder(stack, task_id=None, tag="bound")
        await stack.reminders.send_reminder(
            reminder_id=reminder_id, organization_id=ORG_A,
            job_key=_job(f"reminder:send:{reminder_id}"),
        )
        await trigger_escalation(stack, tag="bound")

        rows = await _notification_rows(stack.session)
        assert len(rows) == 2
        for row in rows:
            # I5/I17: every automation-originated request carries the org.
            assert row["organization_id"] == str(ORG_A)
            # N3: resolved recipient only — never the system user, never NULL here.
            assert row["user_id"] == str(USER_RECIPIENT)
            assert row["user_id"] != str(SYSTEM_UUID)
            # W1: no workflow linkage in v1.
            assert row["workflow_id"] is None
            # I18: requested_at is a UTC-aware timestamp.
            assert row["requested_at"] is not None
            assert row["requested_at"].endswith("+00:00")
            assert row["dedup_key"] is not None

        by_type = {r["source_aggregate_type"]: r for r in rows}
        assert set(by_type) == {"reminder", "escalation"}
        assert by_type["reminder"]["task_id"] is None  # reminder scheduled without task
        assert by_type["reminder"]["template_key"] == "reminder.sla_warning"
        assert by_type["escalation"]["template_key"] == "escalation.level2"

    async def test_no_hardcoded_recipient_any_request(self, stack) -> None:
        """None of the recorded NotificationRequest DTOs contains a hardcoded
        recipient: user_id equals the resolved recipient or is None — never a
        constant/system fallback."""
        reminder_id = await schedule_reminder(stack, task_id=None, tag="nh")
        await stack.reminders.send_reminder(
            reminder_id=reminder_id, organization_id=ORG_A,
            job_key=_job(f"reminder:send:{reminder_id}"),
        )
        await trigger_escalation(stack, recipient=None, tag="nh")

        for req in stack.gateway.requests:
            if req.user_id is not None:
                assert req.user_id == USER_RECIPIENT
                assert req.user_id != SYSTEM_UUID
            assert req.organization_id == ORG_A


class TestOrgIsolation:
    async def test_cross_org_operations_not_found_full_stack(self, stack) -> None:
        """Org isolation (I28): org B cannot see or mutate org A's task / reminder /
        escalation — cross-org get/send/resolve all raise AutomationNotFound."""
        task_id = await create_task(stack, org=ORG_A, tag="iso")
        reminder_id = await schedule_reminder(stack, task_id=task_id, org=ORG_A, tag="iso")
        esc_id = await trigger_escalation(stack, org=ORG_A, tag="iso")

        with pytest.raises(AutomationNotFound):
            await stack.orchestrator.complete(
                task_id=task_id, organization_id=ORG_B,
                completed_by=SourceIdentity.user(USER_ACTOR),
                job_key=_job(f"task:complete:{task_id}"),
            )
        with pytest.raises(AutomationNotFound):
            await stack.reminders.send_reminder(
                reminder_id=reminder_id, organization_id=ORG_B,
                job_key=_job(f"reminder:send:{reminder_id}:b"),
            )
        with pytest.raises(AutomationNotFound):
            await stack.escalations.resolve(
                escalation_id=esc_id, organization_id=ORG_B,
                resolution_type="MANUAL",
                resolved_by=SourceIdentity.user(USER_ACTOR),
                job_key=_job(f"escalation:resolve:{esc_id}:b"),
            )

        # Org A state untouched by the failed cross-org attempts.
        assert await _task_status(stack.session, task_id) == TaskStatus.PENDING.value
        assert await _reminder_status(stack.session, reminder_id) == ReminderStatus.PENDING.value
        assert await _escalation_status(stack.session, esc_id) == EscalationStatus.TRIGGERED.value
        assert len(await _notification_rows(stack.session)) == 1  # only the escalation trigger request

    async def test_second_org_isolated_workflow(self, stack) -> None:
        """Org B runs its own task+reminder+escalation flow; no cross-contamination
        between org A and org B rows (each org's aggregates carry its own snapshot)."""
        task_a = await create_task(stack, org=ORG_A, deal=DEAL_1, tag="a")
        esc_a = await trigger_escalation(stack, org=ORG_A, deal=DEAL_1, tag="a")
        task_b = await create_task(stack, org=ORG_B, deal=DEAL_2, tag="b")
        reminder_b = await schedule_reminder(stack, task_id=task_b, org=ORG_B, deal=DEAL_2, tag="b")
        esc_b = await trigger_escalation(stack, org=ORG_B, deal=DEAL_2, tag="b")

        result = await stack.session.execute(
            text(
                "SELECT organization_id FROM automation.automation_tasks WHERE id IN (:a, :b)"
            ),
            {"a": task_a.hex, "b": task_b.hex},
        )
        orgs = {UUID(row[0]) for row in result.all()}
        assert orgs == {ORG_A, ORG_B}

        result = await stack.session.execute(
            text(
                "SELECT organization_id FROM automation.automation_reminders WHERE id = :id"
            ),
            {"id": reminder_b.hex},
        )
        assert UUID(result.scalar_one()) == ORG_B
        assert await _escalation_status(stack.session, esc_b) == EscalationStatus.TRIGGERED.value

        rows = await _notification_rows(stack.session)
        assert {r["organization_id"] for r in rows} == {str(ORG_A), str(ORG_B)}


class TestTaskOrchestratorIntegration:
    async def test_task_create_idempotent_no_duplicate_outbox(self, stack) -> None:
        """Duplicate task job_key → same task id, NO second task.created outbox row
        (real emitter: idempotent creation + idempotent outbox)."""
        event_type, event_id = _trigger_event()
        kwargs = dict(
            task_type="REVIEW",
            deal_id=DEAL_1,
            organization_id=ORG_A,
            priority=TaskPriority.NORMAL,
            title="Review deal documents",
            description=None,
            trigger_event_type=event_type,
            trigger_event_id=event_id,
            correlation_id=CorrelationId(uuid4()),
            causation_id=CausationId(str(event_id)),
            job_key=_job(f"task:review:{DEAL_1}:stage:{event_id}"),
        )
        t1 = await stack.orchestrator.create_task(**kwargs)
        t2 = await stack.orchestrator.create_task(**kwargs)
        assert t1 == t2
        assert await _task_status(stack.session, t1) == TaskStatus.PENDING.value

        outbox = await _outbox_events(stack.session)
        created = [r for r in outbox if r["event_type"] == "task.created"]
        assert len(created) == 1
        assert json.loads(created[0]["payload"])["task_id"] == str(t1)
