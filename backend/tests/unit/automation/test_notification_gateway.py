"""S7b — production ``SQLAlchemyNotificationGateway`` (N1 writer into ``notifications``).

Unlike the S3 boundary proof (test-only ``notification_requests`` table in
``test_s3_integration.py``), this file drives the PRODUCTION gateway
(``backend/infrastructure/automation/notification_gateway.py``, migration 056
columns) on the SQLite harness:

- persistence: full request row round-trip (provenance, recipient, traceability)
- dedup (N4): idempotent duplicate → same id; conflicting duplicate →
  ``DuplicateCommand``; org-namespaced keys (org-local scope); DB UNIQUE
  backstop + the IntegrityError re-lookup race path
- validation: org always required (I5/I17), SYSTEM_USER_ID never a tenant
  recipient (I28), membership backstop (G0-B pass-through on unavailable),
  source-identity consistency
- transaction semantics: flush-only (never commits), caller's rollback removes
  the row, disabled flag raises ``NotificationRequestsDisabled`` (explicit OFF)
- integration: ReminderService / EscalationService wired with the PRODUCTION
  gateway + production outbox emitters — one durable request per trigger,
  no duplicates on repeat/retry, atomic rollback, org isolation

The partial UNIQUE index (056) renders as a full UNIQUE index on SQLite
(``postgresql_where`` is PG-only) — NULL dedup keys stay unconstrained, which
is the same observable contract as the PG partial index for these tests.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from sqlalchemy import insert, select, text
from sqlalchemy.dialects.postgresql import JSONB, UUID as PG_UUID
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.pool import NullPool, StaticPool

# ---------------------------------------------------------------------------
# SQLite dialect overrides (test harness only) — PG UUID → VARCHAR(36),
# PG JSONB → JSON (SQLite would otherwise fail to compile the column type).
# ---------------------------------------------------------------------------


@compiles(PG_UUID, "sqlite")
def _pg_uuid_sqlite(type_, compiler, **kw):  # noqa: ARG001
    return "VARCHAR(36)"


@compiles(JSONB, "sqlite")
def _jsonb_sqlite(type_, compiler, **kw):  # noqa: ARG001
    return "JSON"


from backend.database import Base  # noqa: E402
import backend.models  # noqa: E402,F401,F403 — register all models
from backend.models.automation_escalation import AutomationEscalation  # noqa: E402
from backend.models.automation_reminder import AutomationReminder  # noqa: E402
from backend.models.notification import Notification  # noqa: E402

from backend.infrastructure.automation import (  # noqa: E402
    SQLAlchemyAutomationEscalationEventEmitter,
    SQLAlchemyAutomationEscalationRepository,
    SQLAlchemyAutomationReminderEventEmitter,
    SQLAlchemyAutomationReminderRepository,
    SQLAlchemyNotificationGateway,
    SQLAlchemyTransaction,
)
from backend.services.automation.contracts import (  # noqa: E402
    EVENT_ESCALATION_TRIGGERED,
    EVENT_REMINDER_SENT,
    EscalationTriggeredEvent,
    ReminderSentEvent,
)
from backend.services.automation.domain.primitives import (  # noqa: E402
    CausationId,
    CorrelationId,
    IdempotencyKey,
    SourceIdentity,
)
from backend.services.automation.errors import (  # noqa: E402
    AutomationNotFound,
    DuplicateCommand,
    InvalidActorIdentity,
    InvalidLifecycleTransition,
    MembershipCapabilityUnavailable,
    NoEligibleCandidate,
    NotificationRequestsDisabled,
    SourceOrganizationMissing,
)
from backend.services.automation.escalation_service import EscalationService  # noqa: E402
from backend.services.automation.observability import (  # noqa: E402
    NOTIFICATION_REQUEST_FAILURES_TOTAL,
    NOTIFICATION_REQUESTS_CREATED_TOTAL,
    NOTIFICATION_REQUESTS_DEDUPLICATED_TOTAL,
    AutomationMetrics,
)
from backend.services.automation.ports import AuditEntry, NotificationRequest  # noqa: E402
from backend.services.automation.reminder_service import ReminderService  # noqa: E402
from backend.services.organization.domain.models import SYSTEM_USER_ID  # noqa: E402

SYSTEM_UUID = UUID(SYSTEM_USER_ID)

ORG_A = uuid4()
ORG_B = uuid4()
USER_RECIPIENT = uuid4()
NOW = datetime(2026, 8, 7, 12, 0, 0, tzinfo=timezone.utc)


# ---------------------------------------------------------------------------
# Request factory + membership fake
# ---------------------------------------------------------------------------


def _request(
    *,
    org: UUID | None = ORG_A,
    user: UUID | None = USER_RECIPIENT,
    dedup_key: str | None = "reminder:send:abc",
    title: str | None = "Reminder",
    body: str | None = "body",
    sid: UUID | None = None,
    deal: UUID | None = None,
    **overrides,
) -> NotificationRequest:
    """Factory with STABLE provenance ids per call-site: idempotent-retry tests
    pin ``sid``/``deal`` so only the field under test differs (a fresh
    source_aggregate_id would be a REAL fingerprint conflict, not a retry)."""
    kwargs = dict(
        notification_type="reminder.sla_warning",
        organization_id=org,
        user_id=user,
        title=title,
        body=body,
        payload={"k": "v"},
        source_aggregate_type="reminder",
        source_aggregate_id=sid if sid is not None else uuid4(),
        deal_id=deal if deal is not None else uuid4(),
        task_id=None,
        workflow_id=None,
        template_key="reminder.sla_warning",
        dedup_key=dedup_key,
        causation_id="cause-1",
        correlation_id="corr-1",
        requested_at=NOW,
    )
    kwargs.update(overrides)
    return NotificationRequest(**kwargs)


class FakeMembershipReader:
    """Minimal ``OrganizationMembershipReader`` for the recipient backstop."""

    def __init__(
        self,
        *,
        members: set[tuple[UUID, UUID]] | None = None,
        unavailable: bool = False,
    ) -> None:
        self._members = members or set()
        self._unavailable = unavailable

    async def is_active_member(self, organization_id: UUID, user_id: UUID) -> bool:
        if self._unavailable:
            raise MembershipCapabilityUnavailable(organization_id)
        return (organization_id, user_id) in self._members


# ---------------------------------------------------------------------------
# Harness A — in-memory (StaticPool), outer-tx rollback fixture (unit tests)
# ---------------------------------------------------------------------------


@pytest_asyncio.fixture
async def engine():
    eng = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    async with eng.begin() as conn:
        await conn.run_sync(
            lambda c: Base.metadata.create_all(c, tables=[Notification.__table__])
        )
    yield eng
    await eng.dispose()


@pytest_asyncio.fixture
async def session(engine):
    async with engine.connect() as conn:
        tx = await conn.begin()
        s = AsyncSession(bind=conn, expire_on_commit=False)
        yield s
        await tx.rollback()
        await s.close()


# ---------------------------------------------------------------------------
# Harness B — file-backed (NullPool): two independent sessions prove
# flush-only semantics + caller-owned rollback (harness gotcha #3).
# ---------------------------------------------------------------------------


@pytest_asyncio.fixture
async def file_engine(tmp_path):
    eng = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path}/notification_gateway.db",
        poolclass=NullPool,
        connect_args={"autocommit": False},  # Py3.12+ modern sqlite3 tx control:
        # legacy mode's implicit COMMIT before non-DML statements (RELEASE
        # SAVEPOINT) breaks caller-owned rollback — SQLAlchemy docs for 3.12+.
    )
    async with eng.begin() as conn:
        await conn.run_sync(
            lambda c: Base.metadata.create_all(c, tables=[Notification.__table__])
        )
    yield eng
    await eng.dispose()


@pytest_asyncio.fixture
async def file_sessions(file_engine):
    a = AsyncSession(bind=file_engine, expire_on_commit=False)
    b = AsyncSession(bind=file_engine, expire_on_commit=False)
    yield a, b
    await a.close()
    await b.close()


async def _rows(session) -> list[Notification]:
    return list((await session.execute(select(Notification))).scalars().all())


async def _count(session) -> int:
    return len((await session.execute(select(Notification.id))).scalars().all())


# ---------------------------------------------------------------------------
# Unit — persistence, dedup (N4), validation
# ---------------------------------------------------------------------------


class TestPersistence:
    async def test_create_request_persists_full_row(self, session) -> None:
        """Every request field lands in the 056-extended row (flush-visible)."""
        sid, deal = uuid4(), uuid4()
        gw = SQLAlchemyNotificationGateway(session)
        rid = await gw.create_request(
            _request(
                source_aggregate_id=sid,
                deal_id=deal,
                template_key="reminder.sla_warning",
            )
        )
        rows = await _rows(session)
        assert len(rows) == 1
        row = rows[0]
        assert row.id == rid
        assert row.notification_type == "reminder.sla_warning"
        assert row.organization_id == ORG_A
        assert row.user_id == USER_RECIPIENT
        assert row.title == "Reminder"
        assert row.body == "body"
        assert row.payload == {"k": "v"}
        assert row.status == "pending"
        assert row.dedup_key == f"{ORG_A}:reminder:send:abc"  # org-namespaced (N4)
        assert row.source_aggregate_type == "reminder"
        assert row.source_aggregate_id == sid
        assert row.deal_id == deal
        assert row.task_id is None
        assert row.workflow_id is None  # reserved (W1)
        assert row.template_key == "reminder.sla_warning"
        assert row.causation_id == "cause-1"
        assert row.correlation_id == "corr-1"
        assert row.requested_at is not None
        assert row.requested_at.year == NOW.year  # I18 UTC moment persisted

    async def test_recipient_stored_and_missing_recipient_null(self, session) -> None:
        """user_id is the RESOLVED recipient; None persists as NULL (N3)."""
        gw = SQLAlchemyNotificationGateway(session)
        await gw.create_request(_request(user=USER_RECIPIENT))
        await gw.create_request(_request(dedup_key="no-recipient", user=None))
        rows = await _rows(session)
        assert len(rows) == 2
        by_key = {r.dedup_key: r for r in rows}
        assert by_key[f"{ORG_A}:reminder:send:abc"].user_id == USER_RECIPIENT
        assert by_key[f"{ORG_A}:no-recipient"].user_id is None

    async def test_source_identity_stored(self, session) -> None:
        sid = uuid4()
        gw = SQLAlchemyNotificationGateway(session)
        await gw.create_request(_request(source_aggregate_id=sid))
        row = (await _rows(session))[0]
        assert row.source_aggregate_type == "reminder"
        assert row.source_aggregate_id == sid

    async def test_source_identity_consistency_rejected(self, session) -> None:
        """Both-or-none provenance: one-sided or blank type → InvalidActorIdentity."""
        gw = SQLAlchemyNotificationGateway(session)
        with pytest.raises(InvalidActorIdentity):
            await gw.create_request(
                _request(source_aggregate_type="reminder", source_aggregate_id=None)
            )
        with pytest.raises(InvalidActorIdentity):
            await gw.create_request(
                _request(source_aggregate_type=None, source_aggregate_id=uuid4())
            )
        with pytest.raises(InvalidActorIdentity):
            await gw.create_request(
                _request(source_aggregate_type="   ", source_aggregate_id=uuid4())
            )
        assert await _count(session) == 0

    async def test_causation_correlation_preserved(self, session) -> None:
        gw = SQLAlchemyNotificationGateway(session)
        await gw.create_request(_request(causation_id="cause-42", correlation_id="corr-42"))
        row = (await _rows(session))[0]
        assert row.causation_id == "cause-42"
        assert row.correlation_id == "corr-42"


class TestDedupN4:
    async def test_idempotent_duplicate_returns_same_id(self, session) -> None:
        gw = SQLAlchemyNotificationGateway(session)
        req = _request(dedup_key="reminder:send:r1")
        rid1 = await gw.create_request(req)
        rid2 = await gw.create_request(req)
        assert rid1 == rid2
        assert await _count(session) == 1

    async def test_conflicting_duplicate_raises_duplicate_command(self, session) -> None:
        """Same key + different request content → stable DuplicateCommand conflict."""
        gw = SQLAlchemyNotificationGateway(session)
        sid, deal = uuid4(), uuid4()
        await gw.create_request(_request(dedup_key="k", title="original", sid=sid, deal=deal))
        with pytest.raises(DuplicateCommand) as exc:
            await gw.create_request(_request(dedup_key="k", title="changed", sid=sid, deal=deal))
        assert exc.value.details["reason"] == "conflicting_duplicate"
        assert exc.value.details["field"] == "title"
        assert await _count(session) == 1

    async def test_title_none_vs_empty_not_conflicting(self, session) -> None:
        """S7b bug fix: the gateway stores ``title or ""`` — an idempotent
        retry carrying title=None must match the stored "" (same for body
        None vs NULL/"" and user_id None) instead of a false conflict."""
        gw = SQLAlchemyNotificationGateway(session)
        sid, deal = uuid4(), uuid4()
        rid1 = await gw.create_request(
            _request(dedup_key="k", title=None, body=None, user=None, sid=sid, deal=deal)
        )
        rid2 = await gw.create_request(
            _request(dedup_key="k", title="", body="", user=None, sid=sid, deal=deal)
        )
        assert rid1 == rid2
        assert await _count(session) == 1
        row = (await _rows(session))[0]
        assert row.title == ""
        assert row.body is None

    async def test_org_local_dedup_scope_no_collision(self, session) -> None:
        """Equivalent semantic keys in two orgs never collide: the STORED key is
        org-namespaced, so the global UNIQUE backstop sees distinct values."""
        gw = SQLAlchemyNotificationGateway(session)
        rid_a = await gw.create_request(_request(org=ORG_A, dedup_key="same:key"))
        rid_b = await gw.create_request(_request(org=ORG_B, dedup_key="same:key"))
        assert rid_a != rid_b
        rows = await _rows(session)
        assert len(rows) == 2
        assert sorted(r.dedup_key for r in rows) == sorted(
            [f"{ORG_A}:same:key", f"{ORG_B}:same:key"]
        )

    async def test_cross_org_request_lookup_impossible(self, session) -> None:
        """Org B cannot resolve org A's request: the same semantic key under
        org B creates a NEW row (cross-org lookup rejected by construction)."""
        gw = SQLAlchemyNotificationGateway(session)
        rid_a = await gw.create_request(_request(org=ORG_A, dedup_key="secret"))
        rid_b = await gw.create_request(_request(org=ORG_B, dedup_key="secret"))
        assert rid_a != rid_b
        assert await _count(session) == 2

    async def test_no_dedup_key_no_dedup(self, session) -> None:
        """No dedup intent (dedup_key None) → every command creates a row."""
        gw = SQLAlchemyNotificationGateway(session)
        await gw.create_request(_request(dedup_key=None))
        await gw.create_request(_request(dedup_key=None))
        assert await _count(session) == 2

    async def test_uniqueness_enforced_db_backstop(self, session) -> None:
        """The 056 partial UNIQUE backstop exists at the DB level: a second row
        with the same non-NULL scoped dedup_key is rejected (IntegrityError)."""
        gw = SQLAlchemyNotificationGateway(session)
        await gw.create_request(_request(dedup_key="uniq"))
        with pytest.raises(IntegrityError):
            async with session.begin_nested():
                await session.execute(
                    insert(Notification).values(
                        id=uuid4(),
                        notification_type="reminder.sla_warning",
                        organization_id=ORG_A,
                        user_id=USER_RECIPIENT,
                        title="",
                        body=None,
                        payload=None,
                        status="pending",
                        dedup_key=f"{ORG_A}:uniq",
                        requested_at=NOW,
                    )
                )
        assert await _count(session) == 1

    async def test_unique_violation_backstop_resolves_race(self, session) -> None:
        """Race path (S7b contract): lookup misses (concurrent tx), insert hits
        the UNIQUE backstop → SAVEPOINT rollback + re-lookup → stable existing id."""
        gw = SQLAlchemyNotificationGateway(session)
        req = _request(dedup_key="race-k")
        rid1 = await gw.create_request(req)

        real_lookup = gw._find_by_dedup
        missed = {"n": 0}

        async def racing_lookup(scoped: str) -> dict | None:
            if missed["n"] == 0:
                missed["n"] += 1
                return None  # the concurrent insert is not yet visible
            return await real_lookup(scoped)

        gw._find_by_dedup = racing_lookup  # type: ignore[method-assign]
        rid2 = await gw.create_request(req)
        assert rid2 == rid1
        assert await _count(session) == 1

    async def test_dedup_key_too_long_rejected(self, session) -> None:
        gw = SQLAlchemyNotificationGateway(session)
        with pytest.raises(InvalidActorIdentity):
            await gw.create_request(_request(dedup_key="x" * 300))
        assert await _count(session) == 0


class TestValidation:
    async def test_org_required(self, session) -> None:
        """I5/I17: an org-less automation notification is impossible."""
        gw = SQLAlchemyNotificationGateway(session)
        with pytest.raises(SourceOrganizationMissing) as exc:
            await gw.create_request(_request(org=None))
        assert exc.value.details["reason"] == "notification_request_without_org"
        assert await _count(session) == 0

    async def test_system_user_id_rejected_as_recipient(self, session) -> None:
        """I28 / ADR-054 §2.9: SYSTEM_USER_ID is never a tenant recipient."""
        gw = SQLAlchemyNotificationGateway(session, system_user_id=SYSTEM_UUID)
        with pytest.raises(InvalidActorIdentity):
            await gw.create_request(_request(user=SYSTEM_UUID))
        assert await _count(session) == 0

    async def test_missing_recipient_stable_idempotent(self, session) -> None:
        """user_id None is a STABLE outcome (N3): repeated commands with no
        recipient resolve to the same request — no conflict, no duplicate."""
        gw = SQLAlchemyNotificationGateway(session)
        sid, deal = uuid4(), uuid4()
        rid1 = await gw.create_request(
            _request(dedup_key="nr", user=None, sid=sid, deal=deal)
        )
        rid2 = await gw.create_request(
            _request(dedup_key="nr", user=None, sid=sid, deal=deal)
        )
        assert rid1 == rid2
        assert await _count(session) == 1

    async def test_disabled_flag_raises_notification_requests_disabled(
        self, session
    ) -> None:
        """enabled=False → EXPLICIT disabled mode (no silent notification drop)."""
        gw = SQLAlchemyNotificationGateway(session, enabled=False)
        with pytest.raises(NotificationRequestsDisabled):
            await gw.create_request(_request())
        assert await _count(session) == 0


class TestMembershipBackstop:
    async def test_valid_member_recipient_accepted(self, session) -> None:
        reader = FakeMembershipReader(members={(ORG_A, USER_RECIPIENT)})
        gw = SQLAlchemyNotificationGateway(session, membership_reader=reader)
        rid = await gw.create_request(_request())
        rows = await _rows(session)
        assert len(rows) == 1
        assert rows[0].id == rid

    async def test_foreign_org_recipient_rejected(self, session) -> None:
        reader = FakeMembershipReader(members={(ORG_A, USER_RECIPIENT)})
        gw = SQLAlchemyNotificationGateway(session, membership_reader=reader)
        with pytest.raises(NoEligibleCandidate):
            await gw.create_request(_request(user=uuid4()))
        assert await _count(session) == 0

    async def test_membership_capability_unavailable_skips_backstop(
        self, session
    ) -> None:
        """G0-B pass-through: capability not live → validation skipped (the S3/S4
        caller already resolved the recipient in-org); the row still persists."""
        reader = FakeMembershipReader(unavailable=True)
        gw = SQLAlchemyNotificationGateway(session, membership_reader=reader)
        rid = await gw.create_request(_request())
        assert len(await _rows(session)) == 1


class TestTransactionSemantics:
    async def test_transaction_rollback_removes_row(self, file_sessions) -> None:
        """Caller's rollback removes the request row — flush-only writer.

        The caller owns the transaction boundary (production: the service began
        its tx BEFORE calling the gateway); ``begin()`` here mirrors that —
        without it, the gateway's SAVEPOINT would auto-begin AND commit on exit.
        """
        a, b = file_sessions
        await a.begin()
        gw = SQLAlchemyNotificationGateway(a)
        await gw.create_request(_request(dedup_key="rb"))
        assert await _count(a) == 1
        assert await _count(b) == 0  # not committed
        await a.rollback()
        assert await _count(a) == 0
        assert await _count(b) == 0

    async def test_flush_only_until_caller_commits(self, file_sessions) -> None:
        """The gateway NEVER commits: uncommitted rows are invisible to a second
        connection; the caller's commit makes them durable (SQLAlchemyTransaction
        / FastAPI get_session own the boundary)."""
        a, b = file_sessions
        await a.begin()
        gw = SQLAlchemyNotificationGateway(a)
        rid = await gw.create_request(_request(dedup_key="flush"))
        assert await _count(a) == 1  # flushed — visible in-session
        assert await _count(b) == 0  # NOT committed — invisible cross-connection
        await b.rollback()  # end b's read snapshot: a lingering SHARED read lock
        # blocks the writer's COMMIT in SQLite rollback-journal mode (and a
        # stale read snapshot would hide the committed row) — PG MVCC has no
        # such coupling, so b probes in fresh short transactions.
        await a.commit()
        assert await _count(b) == 1
        assert (await _rows(b))[0].id == rid


# ---------------------------------------------------------------------------
# Integration — ReminderService / EscalationService + PRODUCTION gateway +
# production outbox emitters (S3/S4 flows on the real N1 writer).
# ---------------------------------------------------------------------------

AUTOMATION_TABLES = [
    Notification.__table__,
    AutomationReminder.__table__,
    AutomationEscalation.__table__,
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


@dataclass
class Stack:
    reminders: ReminderService
    escalations: EscalationService
    gateway: SQLAlchemyNotificationGateway
    reminder_emitter: SQLAlchemyAutomationReminderEventEmitter
    escalation_emitter: SQLAlchemyAutomationEscalationEventEmitter
    audit: _AuditSink
    session: AsyncSession


@pytest_asyncio.fixture
async def stack():
    eng = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    async with eng.begin() as conn:
        await conn.execute(text("ATTACH DATABASE ':memory:' AS automation"))
        await conn.run_sync(
            lambda c: Base.metadata.create_all(c, tables=AUTOMATION_TABLES)
        )
        await conn.execute(text(OUTBOX_DDL))
    session = AsyncSession(bind=eng, expire_on_commit=False)

    tx = SQLAlchemyTransaction(session)
    clock = FrozenClock(NOW)
    reminder_repo = SQLAlchemyAutomationReminderRepository(session)
    escalation_repo = SQLAlchemyAutomationEscalationRepository(session)
    reminder_emitter = SQLAlchemyAutomationReminderEventEmitter(session)
    escalation_emitter = SQLAlchemyAutomationEscalationEventEmitter(session)
    # Production gateway: same session, SYSTEM_USER_ID rejection constant,
    # enabled — NO membership reader (S7 D5, like the composition root).
    gateway = SQLAlchemyNotificationGateway(
        session, system_user_id=SYSTEM_UUID, enabled=True
    )
    audit = _AuditSink()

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
        reminders=reminders,
        escalations=escalations,
        gateway=gateway,
        reminder_emitter=reminder_emitter,
        escalation_emitter=escalation_emitter,
        audit=audit,
        session=session,
    )
    await session.close()
    await eng.dispose()


def _job(key: str) -> IdempotencyKey:
    return IdempotencyKey(key)


def _trigger_event() -> tuple[str, UUID]:
    return "document.ready", uuid4()


async def _notification_rows(session) -> list[dict]:
    result = await session.execute(
        text(
            "SELECT id, notification_type, organization_id, user_id, "
            "source_aggregate_type, source_aggregate_id, deal_id, task_id, "
            "workflow_id, template_key, dedup_key, causation_id, correlation_id, "
            "title, body, status FROM notifications ORDER BY dedup_key"
        )
    )
    rows = []
    for r in result.all():
        d = dict(r._mapping)
        for col in (
            "id",
            "organization_id",
            "user_id",
            "source_aggregate_id",
            "deal_id",
            "task_id",
            "workflow_id",
        ):
            if d[col] is not None:
                d[col] = UUID(d[col])
        rows.append(d)
    return rows


async def _outbox_events(session) -> list[dict]:
    result = await session.execute(
        text(
            "SELECT event_type, aggregate_type, aggregate_id, payload, status "
            "FROM event_outbox ORDER BY event_type"
        )
    )
    return [dict(r._mapping) for r in result.all()]


async def _reminder_status(session, reminder_id: UUID) -> str | None:
    result = await session.execute(
        text("SELECT status FROM automation.automation_reminders WHERE id = :id"),
        {"id": reminder_id.hex},
    )
    row = result.first()
    return row[0] if row is not None else None


async def _escalation_status(session, escalation_id: UUID) -> str | None:
    result = await session.execute(
        text("SELECT status FROM automation.automation_escalations WHERE id = :id"),
        {"id": escalation_id.hex},
    )
    row = result.first()
    return row[0] if row is not None else None


async def schedule_reminder(
    stack: Stack,
    *,
    org: UUID = ORG_A,
    recipient: UUID = USER_RECIPIENT,
    tag: str = "r",
) -> UUID:
    deal = uuid4()
    _, event_id = _trigger_event()
    return await stack.reminders.schedule_reminder(
        reminder_type="SLA_WARNING",
        deal_id=deal,
        organization_id=org,
        recipient_user_id=recipient,
        send_at=NOW + timedelta(hours=24),
        trigger_event_type="document.ready",
        trigger_event_id=event_id,
        correlation_id=CorrelationId(uuid4()),
        causation_id=CausationId(str(event_id)),
        job_key=_job(f"reminder:SLA_WARNING:{deal}:stage:{event_id}"),
        task_id=None,
    )


async def trigger_escalation(
    stack: Stack,
    *,
    org: UUID = ORG_A,
    deal: UUID | None = None,
    level: int = 2,
    recipient: UUID | None = USER_RECIPIENT,
    tag: str = "e",
    event_id: UUID | None = None,
) -> UUID:
    if deal is None:
        deal = uuid4()
    if event_id is None:
        _, event_id = _trigger_event()
    return await stack.escalations.trigger_escalation(
        deal_id=deal,
        organization_id=org,
        level=level,
        trigger_event_id=event_id,
        correlation_id=CorrelationId(uuid4()),
        causation_id=CausationId(str(event_id)),
        escalated_to_user_id=recipient,
        job_key=_job(f"escalation:{deal}:stage:{level}:{event_id}"),
    )


class TestReminderIntegration:
    async def test_reminder_send_durable_request_one_tx(self, stack) -> None:
        """Reminder trigger → exactly ONE durable NotificationRequest row in the
        SAME transaction (production gateway → notifications), plus the outbox."""
        reminder_id = await schedule_reminder(stack, tag="send")
        await stack.reminders.send_reminder(
            reminder_id=reminder_id,
            organization_id=ORG_A,
            job_key=_job(f"reminder:send:{reminder_id}"),
        )
        rows = await _notification_rows(stack.session)
        assert len(rows) == 1
        row = rows[0]
        assert row["organization_id"] == ORG_A
        assert row["user_id"] == USER_RECIPIENT  # resolved recipient (N3)
        assert row["source_aggregate_type"] == "reminder"
        assert row["dedup_key"] == f"{ORG_A}:reminder:send:{reminder_id}"
        assert row["status"] == "pending"
        assert row["workflow_id"] is None  # reserved (W1)
        outbox = await _outbox_events(stack.session)
        sent = [e for e in outbox if e["event_type"] == EVENT_REMINDER_SENT]
        assert len(sent) == 1
        assert json.loads(sent[0]["payload"])["reminder_id"] == str(reminder_id)

    async def test_repeated_execution_no_duplicate(self, stack) -> None:
        """Repeated send (execution retry after the first COMMITTED request):
        the SENT no-op path returns without a second request / outbox row."""
        reminder_id = await schedule_reminder(stack, tag="rep")
        send_key = _job(f"reminder:send:{reminder_id}")
        await stack.reminders.send_reminder(
            reminder_id=reminder_id, organization_id=ORG_A, job_key=send_key
        )
        await stack.reminders.send_reminder(
            reminder_id=reminder_id, organization_id=ORG_A, job_key=send_key
        )
        await stack.reminders.send_reminder(
            reminder_id=reminder_id,
            organization_id=ORG_A,
            job_key=_job(f"reminder:send:{reminder_id}:retry"),
        )
        assert len(await _notification_rows(stack.session)) == 1
        sent = [e for e in await _outbox_events(stack.session) if e["event_type"] == EVENT_REMINDER_SENT]
        assert len(sent) == 1

    async def test_rollback_removes_mutation_request_outbox(self, stack) -> None:
        """Mid-command outbox failure → rollback: reminder stays PENDING, the
        notification request row is GONE, no reminder.sent outbox (atomicity)."""
        reminder_id = await schedule_reminder(stack, tag="fail")
        orig_emit = stack.reminder_emitter.emit_sent

        async def failing_emit(event: ReminderSentEvent, *, causation_id: str | None = None) -> None:
            raise RuntimeError("simulated outbox write failure")

        stack.reminder_emitter.emit_sent = failing_emit  # type: ignore[method-assign]
        with pytest.raises(RuntimeError, match="simulated outbox write failure"):
            await stack.reminders.send_reminder(
                reminder_id=reminder_id,
                organization_id=ORG_A,
                job_key=_job(f"reminder:send:{reminder_id}"),
            )
        assert await _reminder_status(stack.session, reminder_id) == "PENDING"
        assert await _notification_rows(stack.session) == []
        assert [e for e in await _outbox_events(stack.session) if e["event_type"] == EVENT_REMINDER_SENT] == []
        stack.reminder_emitter.emit_sent = orig_emit

    async def test_cross_org_reminder_cannot_create_request(self, stack) -> None:
        """Org isolation (I28): org B sending org A's reminder → AutomationNotFound
        and NO request row is created."""
        reminder_id = await schedule_reminder(stack, org=ORG_A, tag="iso")
        with pytest.raises(AutomationNotFound):
            await stack.reminders.send_reminder(
                reminder_id=reminder_id,
                organization_id=ORG_B,
                job_key=_job(f"reminder:send:{reminder_id}:b"),
            )
        assert await _notification_rows(stack.session) == []
        assert await _reminder_status(stack.session, reminder_id) == "PENDING"

    async def test_suppressed_obsolete_reminder_no_request(self, stack) -> None:
        """CANCELLED == suppressed (freeze §4.2): a suppressed reminder is NEVER
        sent → InvalidLifecycleTransition, no request row."""
        reminder_id = await schedule_reminder(stack, tag="sup")
        await stack.reminders.acknowledge(
            reminder_id=reminder_id,
            organization_id=ORG_A,
            acknowledged_by=SourceIdentity.user(uuid4()),
            job_key=_job(f"reminder:ack:{reminder_id}"),
        )
        assert await _reminder_status(stack.session, reminder_id) == "CANCELLED"
        with pytest.raises(InvalidLifecycleTransition):
            await stack.reminders.send_reminder(
                reminder_id=reminder_id,
                organization_id=ORG_A,
                job_key=_job(f"reminder:send:{reminder_id}:late"),
            )
        assert await _notification_rows(stack.session) == []

    async def test_failure_before_request_commit_retryable(self, stack) -> None:
        """Failure before the request commit → the whole command rolls back and
        the retry succeeds with exactly one durable request (S6 retry contract)."""
        reminder_id = await schedule_reminder(stack, tag="retry")
        orig_emit = stack.reminder_emitter.emit_sent

        async def failing_emit(event: ReminderSentEvent, *, causation_id: str | None = None) -> None:
            raise RuntimeError("simulated outbox write failure")

        stack.reminder_emitter.emit_sent = failing_emit  # type: ignore[method-assign]
        with pytest.raises(RuntimeError):
            await stack.reminders.send_reminder(
                reminder_id=reminder_id,
                organization_id=ORG_A,
                job_key=_job(f"reminder:send:{reminder_id}"),
            )
        stack.reminder_emitter.emit_sent = orig_emit
        assert await _reminder_status(stack.session, reminder_id) == "PENDING"

        # Retry after the failure → succeeds, exactly one request.
        await stack.reminders.send_reminder(
            reminder_id=reminder_id,
            organization_id=ORG_A,
            job_key=_job(f"reminder:send:{reminder_id}"),
        )
        assert await _reminder_status(stack.session, reminder_id) == "SENT"
        rows = await _notification_rows(stack.session)
        assert len(rows) == 1
        assert rows[0]["dedup_key"] == f"{ORG_A}:reminder:send:{reminder_id}"

    async def test_ack_follows_persisted_request(self, stack) -> None:
        """'ack только после успешного persist request' — the send command
        returns only after the request row is persisted in the same tx: the
        audit's notification_request_id matches the durable row id."""
        reminder_id = await schedule_reminder(stack, tag="ack")
        await stack.reminders.send_reminder(
            reminder_id=reminder_id,
            organization_id=ORG_A,
            job_key=_job(f"reminder:send:{reminder_id}"),
        )
        sent_audits = [e for e in stack.audit.entries if e.event_name == EVENT_REMINDER_SENT]
        assert sent_audits
        req_id = UUID(sent_audits[-1].details["notification_request_id"])
        rows = await _notification_rows(stack.session)
        assert len(rows) == 1
        assert rows[0]["id"] == req_id


class TestEscalationIntegration:
    async def test_escalation_trigger_durable_request(self, stack) -> None:
        """Escalation trigger → one durable request; recipient=None → user_id
        NULL (N3 stable outcome, 056 dropped NOT NULL)."""
        esc_id = await trigger_escalation(stack, tag="e1")
        rows = await _notification_rows(stack.session)
        assert len(rows) == 1
        row = rows[0]
        assert row["organization_id"] == ORG_A
        assert row["user_id"] == USER_RECIPIENT
        assert row["source_aggregate_type"] == "escalation"
        assert row["template_key"] == "escalation.level2"
        assert row["workflow_id"] is None
        assert row["dedup_key"].startswith(f"{ORG_A}:escalation:")
        assert await _escalation_status(stack.session, esc_id) == "TRIGGERED"
        triggered = [e for e in await _outbox_events(stack.session) if e["event_type"] == EVENT_ESCALATION_TRIGGERED]
        assert len(triggered) == 1

        # Recipient-less escalation → NULL user_id, org still present.
        esc2 = await trigger_escalation(stack, recipient=None, tag="e2")
        rows = await _notification_rows(stack.session)
        assert len(rows) == 2
        by_type = [r for r in rows if r["user_id"] is None]
        assert len(by_type) == 1
        assert by_type[0]["organization_id"] == ORG_A
        assert await _escalation_status(stack.session, esc2) == "TRIGGERED"

    async def test_escalation_duplicate_job_key_no_second_request(self, stack) -> None:
        """Deterministic job_key replay → the SAME escalation id, NO second
        request / outbox row (ID5/N4). The deterministic key carries the deal id
        (ID1), so both commands must target the SAME deal."""
        _, event_id = _trigger_event()
        deal = uuid4()
        esc1 = await trigger_escalation(stack, tag="dup", event_id=event_id, deal=deal)
        esc2 = await trigger_escalation(stack, tag="dup", event_id=event_id, deal=deal)
        assert esc1 == esc2
        assert len(await _notification_rows(stack.session)) == 1
        triggered = [e for e in await _outbox_events(stack.session) if e["event_type"] == EVENT_ESCALATION_TRIGGERED]
        assert len(triggered) == 1

    async def test_escalation_cross_org_no_request(self, stack) -> None:
        """Org B triggering with org A's deterministic key cannot see or reuse
        org A's escalation → its own org-B request is created in org B's scope."""
        _, event_id = _trigger_event()
        esc_a = await trigger_escalation(stack, org=ORG_A, tag="x", event_id=event_id)
        esc_b = await trigger_escalation(stack, org=ORG_B, tag="x", event_id=event_id)
        assert esc_a != esc_b
        rows = await _notification_rows(stack.session)
        assert len(rows) == 2
        assert {r["organization_id"] for r in rows} == {ORG_A, ORG_B}


# ---------------------------------------------------------------------------
# S7c — observability hooks: created / deduplicated / failures counters fire
# on the REAL gateway outcomes (org-less metric names, plan §11.2).
# ---------------------------------------------------------------------------


class TestObservabilityHooks:
    async def test_created_counter_increments_on_create(self, session) -> None:
        metrics = AutomationMetrics()
        gw = SQLAlchemyNotificationGateway(session, metrics=metrics)
        await gw.create_request(_request(dedup_key="m1"))
        await gw.create_request(_request(dedup_key="m2"))
        assert metrics.counter(NOTIFICATION_REQUESTS_CREATED_TOTAL) == 2
        assert metrics.counter(NOTIFICATION_REQUESTS_DEDUPLICATED_TOTAL) == 0
        assert metrics.counter(NOTIFICATION_REQUEST_FAILURES_TOTAL) == 0

    async def test_deduplicated_counter_increments_on_idempotent_retry(
        self, session
    ) -> None:
        """N4 dedup hit (lookup-first) → deduplicated, NOT created."""
        metrics = AutomationMetrics()
        gw = SQLAlchemyNotificationGateway(session, metrics=metrics)
        req = _request(dedup_key="m-dup")
        rid1 = await gw.create_request(req)
        rid2 = await gw.create_request(req)
        assert rid1 == rid2
        assert metrics.counter(NOTIFICATION_REQUESTS_CREATED_TOTAL) == 1
        assert metrics.counter(NOTIFICATION_REQUESTS_DEDUPLICATED_TOTAL) == 1

    async def test_failures_counter_increments_on_rejected_request(
        self, session
    ) -> None:
        """Validation rejection (org-less request, I5/I17) → failures."""
        metrics = AutomationMetrics()
        gw = SQLAlchemyNotificationGateway(session, metrics=metrics)
        with pytest.raises(SourceOrganizationMissing):
            await gw.create_request(_request(org=None))
        assert metrics.counter(NOTIFICATION_REQUEST_FAILURES_TOTAL) == 1
        assert metrics.counter(NOTIFICATION_REQUESTS_CREATED_TOTAL) == 0

    async def test_failures_counter_increments_on_disabled_flag(self, session) -> None:
        """Explicit OFF (no silent drop) → failure, nothing created."""
        metrics = AutomationMetrics()
        gw = SQLAlchemyNotificationGateway(session, enabled=False, metrics=metrics)
        with pytest.raises(NotificationRequestsDisabled):
            await gw.create_request(_request())
        assert metrics.counter(NOTIFICATION_REQUEST_FAILURES_TOTAL) == 1
        assert metrics.counter(NOTIFICATION_REQUESTS_CREATED_TOTAL) == 0

    async def test_failures_counter_increments_on_org_mismatch(self, session) -> None:
        """Foreign-org recipient (membership backstop) → org mismatch failure."""
        metrics = AutomationMetrics()
        reader = FakeMembershipReader(members=set())  # nobody is a member
        gw = SQLAlchemyNotificationGateway(
            session, membership_reader=reader, metrics=metrics
        )
        with pytest.raises(NoEligibleCandidate):
            await gw.create_request(_request())
        assert metrics.counter(NOTIFICATION_REQUEST_FAILURES_TOTAL) == 1
        assert metrics.counter(NOTIFICATION_REQUESTS_CREATED_TOTAL) == 0

    async def test_conflicting_duplicate_counts_as_failure(self, session) -> None:
        """Conflicting duplicate (same key, different content) → failure."""
        metrics = AutomationMetrics()
        gw = SQLAlchemyNotificationGateway(session, metrics=metrics)
        sid, deal = uuid4(), uuid4()
        await gw.create_request(_request(dedup_key="c", title="a", sid=sid, deal=deal))
        with pytest.raises(DuplicateCommand):
            await gw.create_request(_request(dedup_key="c", title="b", sid=sid, deal=deal))
        assert metrics.counter(NOTIFICATION_REQUEST_FAILURES_TOTAL) == 1
        assert metrics.counter(NOTIFICATION_REQUESTS_DEDUPLICATED_TOTAL) == 0

    async def test_metric_names_never_embed_org_ids(self, session) -> None:
        """High-cardinality rule (plan §11.2): the metric NAMES are stable
        constants with no org/work dimension — a full run keeps the bounded
        inventory (asserted again in test_observability.py)."""
        metrics = AutomationMetrics()
        gw = SQLAlchemyNotificationGateway(session, metrics=metrics)
        org = uuid4()
        sid, deal = uuid4(), uuid4()  # pinned provenance: retry must be idempotent
        await gw.create_request(_request(org=org, dedup_key="labels", sid=sid, deal=deal))
        await gw.create_request(_request(org=org, dedup_key="labels", sid=sid, deal=deal))  # dedup
        with pytest.raises(SourceOrganizationMissing):
            await gw.create_request(_request(org=None))
        snap = metrics.snapshot()
        names = set(snap["counters"])
        assert names <= {
            NOTIFICATION_REQUESTS_CREATED_TOTAL,
            NOTIFICATION_REQUESTS_DEDUPLICATED_TOTAL,
            NOTIFICATION_REQUEST_FAILURES_TOTAL,
        }
        joined = "|".join(sorted(names))
        assert str(org) not in joined
