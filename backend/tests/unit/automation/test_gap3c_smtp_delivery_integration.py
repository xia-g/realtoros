"""B5 GAP3c — SMTP delivery-runtime integration tests + sandbox validation.

Runs the REAL delivery runtime over the REAL SMTP provider (real ``smtplib``
client path) against an in-process scriptable fake SMTP server, with a
durable file-backed SQLite ledger (real COMMIT semantics). This is the
delivery integration layer: durable ``NotificationRequest`` → claim →
SMTP provider → accepted → ack, retries, recovery, the accepted-then-crash
uncertainty window, org isolation and the stub-safety regression.

Coverage (GAP3c §1):
- durable request → claim → SMTP provider → accepted → sent (full path,
  provider_message_id = deterministic Message-ID persisted)
- transient SMTP failure (450) → retry scheduled → later success (same
  deterministic idempotency key + same Message-ID on both attempts)
- permanent SMTP rejection (550) → permanent failure (terminal, no retry)
- claim recovery still works (recovery never runs a provider inline)
- repeated local execution creates NO new NotificationRequest
- provider retry reuses deterministic identity (Message-ID) on the wire
- crash-after-provider-acceptance uncertainty: ack not committed → retry
  sends the SAME Message-ID, NOT a new NotificationRequest (at-least-once)
- org isolation: a foreign-org request NEVER reaches the provider; the
  provider is called only after the org checks; no cross-org recipient;
  delivery status is correctly org-scoped (ack CAS)
- sandbox tooling: ``SMTPNotificationProvider.probe_connection`` (no mail
  sent, sanitized result) + the ``validate_smtp_delivery.py`` CLI probe/send
  paths
- stub-safety regression (composition-level): default stub / unconfigured
  SMTP / delivery-enabled-with-stub → delivery disabled / gate blocked,
  dispatch performs NO provider send, health ``production_ready=false``

Harness: two SQLite engines — a plain 2-table delivery engine (integration
paths) and the ATTACH-``automation`` composition engine (stub-safety
regression, same convention as GAP3b). The fake SMTP server is the GAP3a
in-process scriptable server (real smtplib wire, no external network).

Logging rule (S6 regression guard): every log call uses ONLY ``%s``
positional message args — never arbitrary keyword arguments.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from email import message_from_string
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from sqlalchemy import event, func, select, text, update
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
from backend.infrastructure.automation.repositories.notification_delivery_repository import (  # noqa: E402
    SQLAlchemyNotificationDeliveryRepository,
)
from backend.infrastructure.automation.runtime_composition import (  # noqa: E402
    ProductionAutomationConfig,
    build_production_automation_runtime,
)
from backend.infrastructure.automation.smtp_notification_provider import (  # noqa: E402
    SMTPNotificationProvider,
    SMTPProviderConfig,
    SMTPTLSMode,
    build_message_id,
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
from backend.services.automation.notification_delivery_service import (  # noqa: E402
    NotificationDeliveryFeatureFlags,
    NotificationDeliveryService,
)
from backend.services.automation.notification_provider import (  # noqa: E402
    CHANNEL_EMAIL,
    ChannelProviderRegistry,
    DeliveryContext,
    ProviderMessage,
    provider_idempotency_key,
)
from backend.services.automation.recipient_resolution import (  # noqa: E402
    RecipientContact,
)

DELIVERY_TABLES = [
    Notification.__table__,
    NotificationDeliveryAttempt.__table__,
]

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
# SQL relying on the production server DEFAULT now() — same convention as
# test_gap3b_smtp_composition.py.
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

ORG_A = uuid4()
ORG_B = uuid4()
USER_A = uuid4()
USER_B = uuid4()
EMAIL_A = "agent-a@example.test"
EMAIL_B = "agent-b@example.test"
EMAIL = EMAIL_A
MESSAGE_ID_DOMAIN = "example.test"


def utc(iso: str) -> datetime:
    return datetime.fromisoformat(iso).astimezone(timezone.utc)


NOW = utc("2026-08-07T12:00:00Z")


# ---------------------------------------------------------------------------
# In-process fake SMTP server (real smtplib client path, no external network)
# ---------------------------------------------------------------------------


class FakeSMTPServer:
    """Minimal scriptable SMTP server over asyncio streams (GAP3a harness).

    Speaks just enough SMTP for smtplib: banner, EHLO/HELO, MAIL FROM, RCPT TO,
    DATA (dot-terminated), QUIT. Per-command reply codes are scriptable so the
    tests can exercise 4xx/5xx paths deterministically.
    """

    def __init__(self) -> None:
        self.mail_response = 250
        self.recipient_response = 250
        self.data_initial = 354
        self.data_response = 250
        self.helo_delay = 0.0  # seconds to sleep before answering EHLO
        self.recipients: list[str] = []
        self.messages: list[str] = []
        self.connections = 0
        self._server: asyncio.AbstractServer | None = None

    @property
    def port(self) -> int:
        assert self._server is not None
        sock = self._server.sockets[0]
        return sock.getsockname()[1]

    async def start(self) -> None:
        self._server = await asyncio.start_server(self._handle, "127.0.0.1", 0)

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    async def _handle(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        self.connections += 1
        try:
            writer.write(b"220 fake.test ESMTP\r\n")
            await writer.drain()
            while True:
                line = await reader.readline()
                if not line:
                    break
                cmd = line.strip().decode("ascii", "replace")
                upper = cmd.upper()
                if upper.startswith("EHLO") or upper.startswith("HELO"):
                    writer.write(b"250-fake.test\r\n250 PIPELINING\r\n")
                elif upper.startswith("MAIL FROM"):
                    if self.mail_response >= 400:
                        writer.write(f"{self.mail_response} mail rejected\r\n".encode())
                    else:
                        writer.write(b"250 mail ok\r\n")
                elif upper.startswith("RCPT TO"):
                    self.recipients.append(cmd)
                    writer.write(f"{self.recipient_response} rcpt ok\r\n".encode())
                elif upper.startswith("DATA"):
                    if self.data_initial >= 400:
                        writer.write(f"{self.data_initial} data rejected\r\n".encode())
                    else:
                        writer.write(f"{self.data_initial} go ahead\r\n".encode())
                        await writer.drain()
                        data: list[bytes] = []
                        while True:
                            data_line = await reader.readline()
                            if not data_line or data_line == b".\r\n":
                                break
                            data.append(data_line)
                        self.messages.append(b"".join(data).decode("utf-8", "replace"))
                        writer.write(f"{self.data_response} data ok\r\n".encode())
                elif upper.startswith("QUIT"):
                    writer.write(b"221 bye\r\n")
                    await writer.drain()
                    break
                else:
                    writer.write(b"500 unknown command\r\n")
                await writer.drain()
        except (ConnectionResetError, asyncio.IncompleteReadError, OSError, TimeoutError):
            pass
        finally:
            try:
                writer.close()
            except Exception:  # noqa: BLE001
                pass


@pytest.fixture
async def smtp_server():
    server = FakeSMTPServer()
    await server.start()
    try:
        yield server
    finally:
        await server.stop()


def make_provider(server: FakeSMTPServer, **config_overrides) -> SMTPNotificationProvider:
    """SMTP provider against the fake server (plaintext dev/test mode)."""
    config = SMTPProviderConfig(
        host="127.0.0.1",
        port=server.port,
        from_address="no-reply@example.test",
        tls_mode=SMTPTLSMode.INSECURE_EXPLICIT_DEV_ONLY,
        allow_insecure_dev_only=True,
        message_id_domain=MESSAGE_ID_DOMAIN,
        connection_timeout_seconds=2.0,
        send_timeout_seconds=2.0,
        **config_overrides,
    )
    return SMTPNotificationProvider(config)


def wire_message_id(raw: str) -> str:
    """The Message-ID header (angle-bracket RFC form) of a captured message."""
    return str(message_from_string(raw)["Message-ID"])


# ---------------------------------------------------------------------------
# Delivery integration harness (plain 2-table SQLite, real COMMIT semantics)
# ---------------------------------------------------------------------------


@pytest_asyncio.fixture
async def delivery_engine(tmp_path):
    eng = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path}/gap3c_delivery.db", poolclass=NullPool
    )
    async with eng.begin() as conn:
        await conn.run_sync(lambda c: Base.metadata.create_all(c, tables=DELIVERY_TABLES))
    yield eng
    await eng.dispose()


async def new_session(eng) -> AsyncSession:
    return AsyncSession(bind=eng, expire_on_commit=False)


async def seed_notification(
    eng,
    *,
    org: UUID | None = ORG_A,
    user_id: UUID | None = USER_A,
    status: str = "pending",
    title: str = "t",
    body: str | None = "b",
    **overrides,
) -> UUID:
    s = await new_session(eng)
    n = Notification(
        organization_id=org,
        user_id=user_id,
        notification_type="reminder.sla_warning",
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


class FakeContactReader:
    def __init__(self, contacts=None) -> None:
        self._contacts: dict[tuple, RecipientContact] = dict(contacts or {})

    async def get_contact(self, organization_id, user_id):
        return self._contacts.get((organization_id, user_id))


def contacts_reader(*contacts: RecipientContact) -> FakeContactReader:
    return FakeContactReader({(c.organization_id, c.user_id): c for c in contacts})


def default_contact(**overrides) -> RecipientContact:
    params = dict(
        user_id=USER_A,
        organization_id=ORG_A,
        email=EMAIL_A,
        phone=None,
    )
    params.update(overrides)
    return RecipientContact(**params)


class FakeMembershipReader:
    """Per-org membership backstop (ND1 §7.1 defense-in-depth)."""

    def __init__(self, active: dict | None = None, default: bool = True) -> None:
        self._active = dict(active or {})
        self._default = default

    async def is_active_member(self, organization_id, user_id) -> bool:
        return self._active.get(organization_id, self._default)


def _service(
    session,
    *,
    provider: SMTPNotificationProvider,
    contact_reader=None,
    membership_reader=None,
    delivery: bool = True,
    claiming: bool = True,
    recovery: bool = True,
) -> NotificationDeliveryService:
    registry = ChannelProviderRegistry({CHANNEL_EMAIL: provider})
    return NotificationDeliveryService(
        repository=SQLAlchemyNotificationDeliveryRepository(session),
        feature_flags=NotificationDeliveryFeatureFlags(
            delivery_enabled=delivery,
            claiming_enabled=claiming,
            recovery_enabled=recovery,
        ),
        provider_registry=registry,
        contact_reader=contact_reader or FakeContactReader({}),
        membership_reader=membership_reader,
        system_user_id=None,
    )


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


async def count_notifications(eng) -> int:
    s = await new_session(eng)
    try:
        result = await s.execute(select(func.count()).select_from(Notification))
        return int(result.scalar_one())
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
# 1. Durable request → claim → SMTP provider → accepted → sent
# ---------------------------------------------------------------------------


class TestFullPathSMTP:
    @pytest.mark.asyncio
    async def test_durable_request_claim_smtp_accept_sent(self, delivery_engine, smtp_server):
        """A durable NotificationRequest is claimed, delivered through the REAL
        SMTP wire (fake server) and acked: attempt SENT, parent sent, the
        deterministic Message-ID persisted as provider_message_id, the wire
        carries the resolved recipient + Message-ID + X-Notification-Id."""
        nid = await seed_notification(delivery_engine, title="Hello", body="Body text")
        provider = make_provider(smtp_server)
        s = await new_session(delivery_engine)
        try:
            service = _service(
                s,
                provider=provider,
                contact_reader=contacts_reader(default_contact()),
            )
            result = await service.execute_due_notifications(10, now=NOW)
        finally:
            await s.close()

        assert result.claimed == 1
        assert result.sent == 1
        parent = await get_parent(delivery_engine, nid)
        assert parent.status == "sent"
        attempt = await get_attempt(delivery_engine, nid, 1)
        assert attempt.status == "SENT"
        assert attempt.provider_type == "smtp"
        expected_id = build_message_id(nid, MESSAGE_ID_DOMAIN)
        assert attempt.provider_message_id == expected_id

        # the real smtplib wire reached the server exactly once
        assert smtp_server.connections == 1
        assert len(smtp_server.messages) == 1
        parsed = message_from_string(smtp_server.messages[0])
        assert parsed["To"] == EMAIL_A
        assert parsed["Message-ID"] == f"<{expected_id}>"
        assert parsed["X-Notification-Id"] == str(nid)
        assert parsed["Subject"] == "Hello"
        assert "Body text" in parsed.get_payload()


# ---------------------------------------------------------------------------
# 2. Transient SMTP failure → retry scheduled → later success
# ---------------------------------------------------------------------------


class TestRetryLifecycle:
    @pytest.mark.asyncio
    async def test_transient_failure_retry_scheduled_then_success(
        self, delivery_engine, smtp_server
    ):
        """A transient SMTP rejection (450 temporary mailbox) acks retryable,
        schedules the retry by the delivery policy, and the SAME deterministic
        idempotency key is reused when the retry later succeeds."""
        nid = await seed_notification(delivery_engine)
        provider = make_provider(smtp_server)
        calls: list[tuple[str, int]] = []
        original_send = provider.send

        async def recording_send(message, context):
            calls.append(
                (message.provider_idempotency_key, context.attempt_number)
            )
            return await original_send(message, context)

        provider.send = recording_send  # instance attr shadows the method

        smtp_server.recipient_response = 450  # temporary mailbox failure
        s = await new_session(delivery_engine)
        try:
            service = _service(
                s, provider=provider, contact_reader=contacts_reader(default_contact())
            )
            result = await service.execute_due_notifications(10, now=NOW)
        finally:
            await s.close()

        assert result.retryable_failed == 1
        attempt1 = await get_attempt(delivery_engine, nid, 1)
        assert attempt1.status == "RETRYABLE_FAILED"
        assert attempt1.failure_classification == "transient_dependency"
        parent = await get_parent(delivery_engine, nid)
        assert parent.status == "retryable_failed"
        assert parent.next_attempt_at is not None and parent.next_attempt_at > NOW.replace(
            tzinfo=None
        )  # SQLite returns naive UTC datetimes

        # the retry window elapses → the request is due again
        await advance_next_attempt(delivery_engine, nid, to=NOW + timedelta(days=1))
        smtp_server.recipient_response = 250
        s2 = await new_session(delivery_engine)
        try:
            service2 = _service(
                s2, provider=provider, contact_reader=contacts_reader(default_contact())
            )
            result2 = await service2.execute_due_notifications(
                10, now=NOW + timedelta(days=2)
            )
        finally:
            await s2.close()

        assert result2.sent == 1
        attempt2 = await get_attempt(delivery_engine, nid, 2)
        assert attempt2.status == "SENT"
        assert attempt2.provider_message_id == build_message_id(nid, MESSAGE_ID_DOMAIN)
        # the deterministic idempotency key was reused across both attempts
        assert [c[0] for c in calls] == [
            f"notification:{nid}",
            f"notification:{nid}",
        ]
        assert [c[1] for c in calls] == [1, 2]
        assert smtp_server.connections == 2


# ---------------------------------------------------------------------------
# 3. Permanent SMTP rejection → permanent failure
# ---------------------------------------------------------------------------


class TestPermanentRejection:
    @pytest.mark.asyncio
    async def test_permanent_rejection_550_terminal(self, delivery_engine, smtp_server):
        """A permanent SMTP rejection (550 mailbox unavailable) acks permanent
        (invalid_destination) on the attempt AND the parent — no retry cycle."""
        nid = await seed_notification(delivery_engine)
        provider = make_provider(smtp_server)
        smtp_server.recipient_response = 550
        s = await new_session(delivery_engine)
        try:
            service = _service(
                s, provider=provider, contact_reader=contacts_reader(default_contact())
            )
            result = await service.execute_due_notifications(10, now=NOW)
        finally:
            await s.close()

        assert result.permanently_failed == 1
        attempt = await get_attempt(delivery_engine, nid, 1)
        assert attempt.status == "PERMANENTLY_FAILED"
        assert attempt.failure_classification == "invalid_destination"
        parent = await get_parent(delivery_engine, nid)
        assert parent.status == "permanently_failed"
        assert parent.next_attempt_at is None
        assert await count_attempts(delivery_engine, nid) == 1  # terminal
        assert smtp_server.connections == 1


# ---------------------------------------------------------------------------
# 4. Claim recovery still works (recovery never runs a provider inline)
# ---------------------------------------------------------------------------


class TestRecoveryIntegration:
    @pytest.mark.asyncio
    async def test_claim_recovery_requeues_then_delivers(self, delivery_engine, smtp_server):
        """A stranded claim (lease expired, never acked) is recovered by the
        recovery worker (no provider call), requeued, and delivered on the
        retry — attempt 2 SENT through the real SMTP wire."""
        nid = await seed_notification(delivery_engine)
        provider = make_provider(smtp_server)

        # claim only — the provider must NOT be touched by claiming
        s = await new_session(delivery_engine)
        try:
            service = _service(
                s, provider=provider, contact_reader=contacts_reader(default_contact())
            )
            claims = await service.claim_due(
                10, worker_id="w:gap3c", lease_seconds=1, now=NOW
            )
        finally:
            await s.close()
        assert len(claims) == 1
        assert smtp_server.connections == 0  # ND2 preserved: claiming never sends
        attempt1 = await get_attempt(delivery_engine, nid, 1)
        assert attempt1.status == "CLAIMED"

        # lease expired → recovery requeues (recovery never sends either)
        s2 = await new_session(delivery_engine)
        try:
            service2 = _service(
                s2, provider=provider, contact_reader=contacts_reader(default_contact())
            )
            recovered = await service2.recover_expired(
                10, recovery_worker_id="w:gap3c:recovery", now=NOW + timedelta(hours=1)
            )
        finally:
            await s2.close()
        assert recovered.recovered == 1
        assert smtp_server.connections == 0  # recovery runs NO provider inline
        attempt1b = await get_attempt(delivery_engine, nid, 1)
        assert attempt1b.status == "RETRYABLE_FAILED"
        parent = await get_parent(delivery_engine, nid)
        assert parent.status == "retryable_failed"
        assert parent.next_attempt_at is not None

        # the requeued request is delivered on the retry
        await advance_next_attempt(delivery_engine, nid, to=NOW + timedelta(days=1))
        s3 = await new_session(delivery_engine)
        try:
            service3 = _service(
                s3, provider=provider, contact_reader=contacts_reader(default_contact())
            )
            result = await service3.execute_due_notifications(
                10, now=NOW + timedelta(days=2)
            )
        finally:
            await s3.close()
        assert result.sent == 1
        attempt2 = await get_attempt(delivery_engine, nid, 2)
        assert attempt2.status == "SENT"
        assert smtp_server.connections == 1


# ---------------------------------------------------------------------------
# 5. Repeated local execution creates NO new NotificationRequest
# ---------------------------------------------------------------------------


class TestNoDuplicateRequests:
    @pytest.mark.asyncio
    async def test_repeated_local_execution_no_new_request(self, delivery_engine, smtp_server):
        """Executing the loop twice over the same ledger sends ONCE: the sent
        request is not claimable again, no new NotificationRequest row is ever
        created, and the SMTP wire is hit exactly once."""
        nid = await seed_notification(delivery_engine)
        provider = make_provider(smtp_server)
        s = await new_session(delivery_engine)
        try:
            service = _service(
                s, provider=provider, contact_reader=contacts_reader(default_contact())
            )
            first = await service.execute_due_notifications(10, now=NOW)
            second = await service.execute_due_notifications(10, now=NOW)
        finally:
            await s.close()

        assert first.sent == 1
        assert second.claimed == 0
        assert second.sent == 0
        assert await count_notifications(delivery_engine) == 1  # NO new request
        assert await count_attempts(delivery_engine, nid) == 1
        assert smtp_server.connections == 1


# ---------------------------------------------------------------------------
# 6. Provider retry reuses deterministic identity (Message-ID)
# ---------------------------------------------------------------------------


class TestDeterministicMessageId:
    @pytest.mark.asyncio
    async def test_retry_reuses_deterministic_message_id(self, smtp_server):
        """Retries of the SAME notification carry the SAME deterministic RFC
        Message-ID on the wire (mailbox-level dedup friendliness); a DIFFERENT
        notification produces a DIFFERENT Message-ID."""
        nid = uuid4()
        other = uuid4()
        provider = make_provider(smtp_server)

        async def send_once(target: UUID, attempt: int) -> None:
            message = ProviderMessage(
                notification_id=target,
                channel=CHANNEL_EMAIL,
                destination=EMAIL_A,
                subject="s",
                body="b",
                provider_idempotency_key=provider_idempotency_key(target),
                metadata={"template_key": None, "attempt": attempt},
            )
            context = DeliveryContext(
                notification_id=target, organization_id=ORG_A, attempt_number=attempt
            )
            result = await provider.send(message, context)
            assert result.accepted is True
            assert result.sent is True
            assert result.provider_message_id == build_message_id(
                target, MESSAGE_ID_DOMAIN
            )

        await send_once(nid, attempt=1)
        await send_once(nid, attempt=2)  # retry of the same notification
        await send_once(other, attempt=1)  # a different notification

        wire_ids = [wire_message_id(m) for m in smtp_server.messages]
        assert len(wire_ids) == 3
        assert wire_ids[0] == wire_ids[1]  # same notification → same Message-ID
        assert wire_ids[0] != wire_ids[2]  # different notification → different


# ---------------------------------------------------------------------------
# 7. Crash-after-provider-acceptance uncertainty window
# ---------------------------------------------------------------------------


class TestUncertaintyWindow:
    @pytest.mark.asyncio
    async def test_ack_not_committed_retry_same_message_id_no_new_request(
        self, delivery_engine, smtp_server
    ):
        """Documented uncertainty window (ND3 §5): the provider durably accepts,
        the worker 'crashes' BEFORE the ack commits → the attempt stays claimed,
        recovery requeues it, and the retry re-sends the SAME Message-ID
        (at-least-once — SMTP has no provider-side idempotency keys). NO new
        NotificationRequest is ever created."""
        nid = await seed_notification(delivery_engine)
        provider = make_provider(smtp_server)

        s = await new_session(delivery_engine)
        try:
            service = _service(
                s, provider=provider, contact_reader=contacts_reader(default_contact())
            )
            ack_attempted: list[bool] = []

            async def crashing_ack(*args, **kwargs):
                # Simulates the worker dying AFTER the provider accepted but
                # BEFORE the ack transaction committed.
                ack_attempted.append(True)
                raise RuntimeError("simulated crash after provider accept")

            service.acknowledge_success = crashing_ack
            with pytest.raises(RuntimeError, match="simulated crash"):
                await service.execute_due_notifications(10, now=NOW)
        finally:
            await s.close()  # the uncommitted ack is rolled back

        # the provider durably accepted BEFORE the crash; the ack was attempted
        assert ack_attempted == [True]
        assert smtp_server.connections == 1
        assert len(smtp_server.messages) == 1
        # the ack was NOT committed → the attempt still holds the claim
        attempt1 = await get_attempt(delivery_engine, nid, 1)
        assert attempt1.status == "CLAIMED"
        parent = await get_parent(delivery_engine, nid)
        assert parent.status == "pending"

        # the recovery worker re-queues the stranded claim
        s2 = await new_session(delivery_engine)
        try:
            service2 = _service(
                s2, provider=provider, contact_reader=contacts_reader(default_contact())
            )
            recovered = await service2.recover_expired(
                10, recovery_worker_id="w:gap3c:recovery", now=NOW + timedelta(hours=1)
            )
        finally:
            await s2.close()
        assert recovered.recovered == 1

        # the retry re-sends with the SAME deterministic Message-ID
        await advance_next_attempt(delivery_engine, nid, to=NOW + timedelta(days=1))
        s3 = await new_session(delivery_engine)
        try:
            service3 = _service(
                s3, provider=provider, contact_reader=contacts_reader(default_contact())
            )
            result = await service3.execute_due_notifications(
                10, now=NOW + timedelta(days=2)
            )
        finally:
            await s3.close()
        assert result.sent == 1
        assert smtp_server.connections == 2
        wire_ids = [wire_message_id(m) for m in smtp_server.messages]
        assert wire_ids[0] == wire_ids[1] == f"<{build_message_id(nid, MESSAGE_ID_DOMAIN)}>"
        attempt2 = await get_attempt(delivery_engine, nid, 2)
        assert attempt2.status == "SENT"
        assert attempt2.provider_message_id == build_message_id(nid, MESSAGE_ID_DOMAIN)
        # the crash + retry cycle created NO new NotificationRequest
        assert await count_notifications(delivery_engine) == 1
        assert await count_attempts(delivery_engine, nid) == 2


# ---------------------------------------------------------------------------
# 8. Org isolation: foreign org can't reach the provider; status scoped
# ---------------------------------------------------------------------------


class TestOrgIsolation:
    @pytest.mark.asyncio
    async def test_foreign_org_request_never_reaches_provider(
        self, delivery_engine, smtp_server
    ):
        """A foreign-org request is rejected by the membership backstop BEFORE
        the provider boundary (zero SMTP connections for it); the in-org
        request is delivered; NO recipient from the other org ever appears on
        the wire; delivery status is correctly org-scoped."""
        nid_a = await seed_notification(delivery_engine, org=ORG_A, user_id=USER_A)
        nid_b = await seed_notification(delivery_engine, org=ORG_B, user_id=USER_B)
        provider = make_provider(smtp_server)
        reader = contacts_reader(
            RecipientContact(
                user_id=USER_A, organization_id=ORG_A, email=EMAIL_A, phone=None
            ),
            RecipientContact(
                user_id=USER_B, organization_id=ORG_B, email=EMAIL_B, phone=None
            ),
        )
        membership = FakeMembershipReader(active={ORG_A: True, ORG_B: False})

        s = await new_session(delivery_engine)
        try:
            service = _service(
                s,
                provider=provider,
                contact_reader=reader,
                membership_reader=membership,
            )
            result = await service.execute_due_notifications(10, now=NOW)
        finally:
            await s.close()

        # the in-org request was delivered; the foreign-org one was rejected
        assert result.sent == 1
        assert result.permanently_failed == 1
        # the provider was called ONLY after the org checks passed (one send)
        assert smtp_server.connections == 1
        assert len(smtp_server.messages) == 1
        parsed = message_from_string(smtp_server.messages[0])
        assert parsed["To"] == EMAIL_A  # never the other org's recipient
        # delivery status is correctly scoped per org
        attempt_a = await get_attempt(delivery_engine, nid_a, 1)
        assert attempt_a.status == "SENT"
        assert attempt_a.organization_id == ORG_A
        parent_a = await get_parent(delivery_engine, nid_a)
        assert parent_a.status == "sent"
        attempt_b = await get_attempt(delivery_engine, nid_b, 1)
        assert attempt_b.status == "PERMANENTLY_FAILED"
        assert attempt_b.failure_classification == "invalid_destination"
        parent_b = await get_parent(delivery_engine, nid_b)
        assert parent_b.status == "permanently_failed"

    @pytest.mark.asyncio
    async def test_ack_cas_is_org_scoped(self, delivery_engine, smtp_server):
        """A delivery-status acknowledge with a FOREIGN org cannot finalize the
        attempt (CAS lost, nothing half-written) — status writes are
        org-scoped by the real repository."""
        nid = await seed_notification(delivery_engine, org=ORG_A)
        provider = make_provider(smtp_server)
        s = await new_session(delivery_engine)
        try:
            service = _service(
                s, provider=provider, contact_reader=contacts_reader(default_contact())
            )
            claims = await service.claim_due(10, lease_seconds=300, now=NOW)
        finally:
            await s.close()
        assert len(claims) == 1

        s2 = await new_session(delivery_engine)
        try:
            service2 = _service(
                s2, provider=provider, contact_reader=contacts_reader(default_contact())
            )
            ack = await service2.acknowledge_success(
                nid,
                organization_id=ORG_B,  # foreign org
                claim_token=claims[0].claim_token,
                attempt_number=1,
                provider_type="smtp",
                provider_message_id="m-1",
                now=NOW,
            )
        finally:
            await s2.close()

        assert ack.attempt is None
        assert ack.parent_updated is False
        attempt = await get_attempt(delivery_engine, nid, 1)
        assert attempt.status == "CLAIMED"  # a foreign-org ack cannot finalize
        assert smtp_server.connections == 0  # nothing reached the provider


# ---------------------------------------------------------------------------
# 9. Sandbox validation tooling: probe_connection + validate_smtp_delivery CLI
# ---------------------------------------------------------------------------


class TestSandboxTooling:
    @pytest.mark.asyncio
    async def test_probe_connection_ok_and_sanitized(self, smtp_server):
        """``probe_connection`` validates the endpoint WITHOUT sending mail and
        returns a sanitized result (no address/credentials/raw error text)."""
        provider = make_provider(smtp_server)
        result = await provider.probe_connection()
        assert result == {"ok": True, "auth_checked": False}
        assert smtp_server.connections == 1
        assert smtp_server.messages == []  # NO mail was sent

        # auth probe against a server with NO AUTH extension → bounded failure
        provider_auth = make_provider(
            smtp_server, username="svc", password="secret-123"
        )
        result_auth = await provider_auth.probe_connection()
        assert result_auth["ok"] is False
        assert result_auth["error_code"] == "not_supported"
        # sanitized: the secret and the address never leak
        serialized = json.dumps(result_auth)
        assert "secret-123" not in serialized
        assert "no-reply" not in serialized
        assert "fake.test" not in serialized

    @pytest.mark.asyncio
    async def test_validate_smtp_delivery_script_probe_and_send(
        self, smtp_server, capsys
    ):
        """The admin CLI's probe path exits 0 with a sanitized report; the
        ``--to`` path sends exactly ONE test email through the real provider
        and does NOT construct any delivery runtime."""
        from backend.scripts.validate_smtp_delivery import _run

        fake = _ScriptSettings(
            host="127.0.0.1",
            port=smtp_server.port,
            from_address="no-reply@example.test",
            message_id_domain=MESSAGE_ID_DOMAIN,
            tls_mode=SMTPTLSMode.INSECURE_EXPLICIT_DEV_ONLY.value,
            allow_insecure_dev_only=True,
            username="",
            password="",
        )
        args = argparse.Namespace(to=None, subject=None, body=None)
        code = await _run(args, settings_obj=fake)
        assert code == 0
        out = capsys.readouterr().out
        assert "probe OK" in out
        assert "secret" not in out

        # the send path: ONE test email to the explicitly named address
        send_args = argparse.Namespace(
            to=EMAIL_A, subject="Sandbox check", body="probe body"
        )
        code_send = await _run(send_args, settings_obj=fake)
        assert code_send == 0
        out_send = capsys.readouterr().out
        assert "ACCEPTED" in out_send
        # 3 connections total: run-1 probe, then run-2 probe (the CLI always
        # validates the connection before sending) + the single send
        assert smtp_server.connections == 3
        assert len(smtp_server.messages) == 1
        parsed = message_from_string(smtp_server.messages[0])
        assert parsed["To"] == EMAIL_A
        assert parsed["Subject"] == "Sandbox check"


class _ScriptSettings:
    """Duck-typed Settings double for the CLI (SMTP_* conventions)."""

    def __init__(
        self,
        *,
        host: str,
        port: int,
        from_address: str,
        message_id_domain: str,
        tls_mode: str,
        allow_insecure_dev_only: bool,
        username: str,
        password: str,
    ) -> None:
        self.SMTP_HOST = host
        self.SMTP_PORT = port
        self.SMTP_USERNAME = username
        self.SMTP_PASSWORD = password
        self.SMTP_FROM_ADDRESS = from_address
        self.SMTP_FROM_DISPLAY_NAME = ""
        self.SMTP_TLS_MODE = tls_mode
        self.SMTP_CONNECTION_TIMEOUT_SECONDS = 2.0
        self.SMTP_SEND_TIMEOUT_SECONDS = 2.0
        self.SMTP_EHLO_HOSTNAME = ""
        self.SMTP_MESSAGE_ID_DOMAIN = message_id_domain
        self.SMTP_ALLOW_INSECURE_DEV_ONLY = allow_insecure_dev_only


# ---------------------------------------------------------------------------
# 10. Stub-safety regression (composition level — GAP3c §1)
# ---------------------------------------------------------------------------
# The composition harness mirrors test_gap3b_smtp_composition.py: file-backed
# SQLite + ATTACH ``automation``, fake advisory lock + fake scheduler at the
# module seams. The regression: dispatching REAL pending work through the
# fail-safe-disabled stack claims NOTHING and sends NOTHING.


class _FakeLockState:
    def __init__(self) -> None:
        self.holder: str | None = None
        self.connected: bool = True
        self.acquire_raises: Exception | None = None


class _FakeAdvisoryLock:
    def __init__(self, *, state: _FakeLockState | None = None, lock_key: int = 424242) -> None:
        self.lock_key = lock_key
        self.state = state or _FakeLockState()
        self.release_calls = 0

    async def ensure_connected(self) -> bool:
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


class _FakeJobScheduler:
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


def _election_builder(state: _FakeLockState | None = None):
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
    monkeypatch.setattr(rc, "AsyncIOScheduler", _FakeJobScheduler)


def _config(**overrides) -> ProductionAutomationConfig:
    params: dict = {"database_url": TEST_DATABASE_URL}
    params.update(overrides)
    return ProductionAutomationConfig(**params)


def _delivery_flags(**overrides) -> dict:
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


class _UnconfiguredSmtpSettings:
    """SMTP not configured at all (empty host) → provider None."""

    NOTIFICATION_PROVIDER = "smtp"
    SMTP_HOST = ""
    SMTP_PORT = 587
    SMTP_USERNAME = ""
    SMTP_PASSWORD = ""
    SMTP_FROM_ADDRESS = ""
    SMTP_FROM_DISPLAY_NAME = ""
    SMTP_TLS_MODE = "starttls"
    SMTP_CONNECTION_TIMEOUT_SECONDS = 10.0
    SMTP_SEND_TIMEOUT_SECONDS = 30.0
    SMTP_EHLO_HOSTNAME = ""
    SMTP_MESSAGE_ID_DOMAIN = ""
    SMTP_ALLOW_INSECURE_DEV_ONLY = False


@pytest_asyncio.fixture
async def runtime_engine(tmp_path):
    automation_db = tmp_path / "gap3c_automation.db"
    eng = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path}/gap3c_main.db", poolclass=NullPool
    )

    @event.listens_for(eng.sync_engine, "connect")
    def _attach_automation(dbapi_conn, _record):  # noqa: ARG001
        dbapi_conn.execute(f"ATTACH DATABASE '{automation_db}' AS automation")

    async with eng.begin() as conn:
        await conn.run_sync(lambda c: Base.metadata.create_all(c, tables=E2E_TABLES))
        await conn.execute(text(OUTBOX_DDL))
    yield eng
    await eng.dispose()


@asynccontextmanager
async def _composition_build(eng, *, config, settings=None, close: bool = True):
    session = await new_session(eng)
    runtime = build_production_automation_runtime(session, config=config, settings=settings)
    try:
        yield runtime, session
    finally:
        if close:
            await session.close()


class TestStubSafetyRegression:
    @pytest.mark.asyncio
    async def test_default_stub_delivery_disabled_no_send(
        self, runtime_engine, monkeypatch
    ):
        """Default configuration (NOTIFICATION_PROVIDER=stub, every delivery
        flag OFF): the delivery domain is constructed but DISABLED — a
        dispatch over a real pending request claims nothing, sends nothing,
        and health reports production_ready=false."""
        _patch_election(monkeypatch)
        _patch_scheduler(monkeypatch)
        config = _config()
        async with _composition_build(runtime_engine, config=config) as (runtime, _session):
            nid = await seed_notification(runtime_engine)
            assert runtime.delivery_provider is None
            assert runtime.delivery_gate_blocked is False  # nothing requested
            result = await runtime.delivery_stack.service.execute_due_notifications(
                10, now=NOW
            )
            assert result.not_wired is True
            assert result.claimed == 0
            parent = await get_parent(runtime_engine, nid)
            assert parent.status == "pending"  # untouched, accumulating safely
            health = await runtime.delivery_stack.health_builder.build()
            assert health.delivery_enabled is False
            assert health.provider_configured is False
            assert health.provider_production_ready is False
            assert health.provider_type is None
        assert await count_attempts(runtime_engine) == 0

    @pytest.mark.asyncio
    async def test_smtp_unconfigured_gate_blocked_no_send(
        self, runtime_engine, monkeypatch, caplog
    ):
        """NOTIFICATION_PROVIDER=smtp but SMTP not configured (empty host):
        no provider, gate blocked (fail-safe), dispatch claims nothing."""
        _patch_election(monkeypatch)
        _patch_scheduler(monkeypatch)
        config = _config(**_delivery_flags(notification_provider="smtp"))
        with caplog.at_level(logging.WARNING, logger="automation.runtime_composition"):
            async with _composition_build(
                runtime_engine, config=config, settings=_UnconfiguredSmtpSettings
            ) as (runtime, _session):
                nid = await seed_notification(runtime_engine)
                assert runtime.delivery_provider is None
                assert runtime.delivery_gate_blocked is True
                result = await runtime.delivery_stack.service.execute_due_notifications(
                    10, now=NOW
                )
                assert result.not_wired is True
                parent = await get_parent(runtime_engine, nid)
                assert parent.status == "pending"
                health = await runtime.delivery_stack.health_builder.build()
                assert health.delivery_enabled is False
                assert health.provider_production_ready is False
        assert await count_attempts(runtime_engine) == 0

    @pytest.mark.asyncio
    async def test_delivery_enabled_stub_fails_safe_no_provider_send(
        self, runtime_engine, monkeypatch, caplog
    ):
        """Delivery flags ON with the default stub: the NON-PRODUCTION stub is
        NEVER wired, the gate is force-blocked, the effective flags are OFF
        and a dispatch over a real pending request performs NO provider send
        (nothing claimed, nothing attempted)."""
        _patch_election(monkeypatch)
        _patch_scheduler(monkeypatch)
        config = _config(**_delivery_flags(notification_provider="stub"))
        with caplog.at_level(logging.WARNING, logger="automation.runtime_composition"):
            async with _composition_build(runtime_engine, config=config) as (
                runtime,
                _session,
            ):
                nid = await seed_notification(runtime_engine)
                assert runtime.delivery_provider is None
                assert runtime.delivery_gate_blocked is True
                assert runtime.delivery_stack.service._provider_registry is None
                assert runtime.delivery_stack.runtime.flags.delivery_enabled is False
                result = await runtime.delivery_stack.service.execute_due_notifications(
                    10, now=NOW
                )
                assert result.not_wired is True
                parent = await get_parent(runtime_engine, nid)
                assert parent.status == "pending"
                health = await runtime.delivery_stack.health_builder.build()
                assert health.delivery_enabled is False
                assert health.provider_configured is False
                assert health.provider_production_ready is False
        assert await count_attempts(runtime_engine) == 0
