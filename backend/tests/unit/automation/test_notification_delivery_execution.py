"""B5 ND3 — delivery execution loop: claim → resolve → send → ack.

Runs on FILE-BACKED SQLite (aiosqlite + NullPool — same harness as the ND2
delivery tests): commits are real and visible to every session, so the ack
transaction (attempt CAS + parent CAS commit together) is proven.

Coverage (ND3 checklist):
- full path: claim → resolve destination/template → provider send (outside
  tx) → ack success (provider_message_id + provider_type persisted)
- async semantics: accepted-but-not-sent stops at sent (never faked delivered)
- retryable failure → retry_scheduled (attempt+1, next_attempt_at by policy);
  timeout classification is retryable
- permanent failure → permanently_failed + parent terminal
- recipient failures (missing contact / inactive / foreign org / system user)
  → permanent, NO provider call
- unsupported channel → permanent, NO provider call
- template_missing (configured allowlist) → permanent, NO provider call;
  empty registry (v1 hint mode) → plain body passthrough
- duplicate idempotency key (simulated provider dedup) → local suppression:
  retry reuses the SAME key, no duplicate send
- accepted-then-crash → retry reuses the same provider idempotency key
- claim_token mismatch → CAS lost, nothing half-written (rollback atomicity);
  parent cancelled while sending → attempt history still recorded
- org scope preserved (ack CAS requires the claim's org)
- claiming-only pass NEVER invokes the provider (ND2 preserved)
- not wired / delivery disabled → explicit empty result
"""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from sqlalchemy import select, update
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
from backend.infrastructure.automation.repositories.notification_delivery_repository import (  # noqa: E402
    SQLAlchemyNotificationDeliveryRepository,
)
from backend.infrastructure.automation.notification_providers import (  # noqa: E402
    StubNotificationProvider,
    StubProviderBehavior,
    make_stub_registry,
)
from backend.services.automation.notification_delivery_service import (  # noqa: E402
    DeliveryFailureClassification,
    NotificationDeliveryFeatureFlags,
    NotificationDeliveryService,
)
from backend.services.automation.notification_provider import (  # noqa: E402
    ChannelProviderRegistry,
)
from backend.services.automation.recipient_resolution import (  # noqa: E402
    RecipientContact,
)
from backend.services.automation.template_registry import (  # noqa: E402
    EmptyTemplateRegistry,
    RenderedTemplate,
    TemplateRenderResult,
)

DELIVERY_TABLES = [
    Notification.__table__,
    NotificationDeliveryAttempt.__table__,
]

ORG_A = uuid4()
ORG_B = uuid4()
USER = uuid4()
SYSTEM_USER_ID = uuid4()
EMAIL = "agent@example.com"
PHONE = "+79990001122"

_AUTO_DEDUP = object()


def utc(iso: str) -> datetime:
    return datetime.fromisoformat(iso).astimezone(timezone.utc)


def ensure_utc(dt: datetime | None) -> datetime | None:
    if dt is None or dt.tzinfo is not None:
        return dt
    return dt.replace(tzinfo=timezone.utc)


NOW = utc("2026-08-07T12:00:00Z")


# ---------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------


class FakeContactReader:
    def __init__(self, contacts=None) -> None:
        self._contacts: dict[tuple, RecipientContact] = dict(contacts or {})

    async def get_contact(self, organization_id, user_id):
        return self._contacts.get((organization_id, user_id))


class FakeMembershipReader:
    def __init__(self, *, active: bool = True) -> None:
        self._active = active

    async def is_active_member(self, organization_id, user_id) -> bool:
        return self._active


class FakeConfiguredTemplateRegistry:
    """Strict allowlist registry (``configured=True``) for template_missing."""

    configured = True

    def __init__(self, known_keys=(), rendered: RenderedTemplate | None = None) -> None:
        self._known = set(known_keys)
        self._rendered = rendered or RenderedTemplate(subject="Rendered S", body="Rendered B")
        self.render_calls: list[tuple] = []

    async def render(self, template_key, payload, *, locale=None):
        self.render_calls.append((template_key, payload, locale))
        if template_key not in self._known:
            return TemplateRenderResult(known=False)
        return TemplateRenderResult(known=True, rendered=self._rendered)


def default_contact(**overrides) -> RecipientContact:
    params = dict(
        user_id=USER,
        organization_id=ORG_A,
        email=EMAIL,
        phone=PHONE,
    )
    params.update(overrides)
    return RecipientContact(**params)


# ---------------------------------------------------------------------------
# Harness (mirrors the ND2 delivery tests)
# ---------------------------------------------------------------------------


@pytest_asyncio.fixture
async def delivery_engine(tmp_path):
    eng = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path}/delivery_execution.db", poolclass=NullPool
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
    user_id: UUID | None = USER,
    status: str = "pending",
    template_key: str | None = None,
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
        template_key=template_key,
        **overrides,
    )
    s.add(n)
    await s.commit()
    nid = n.id
    await s.close()
    return nid


def _exec_service(
    session,
    *,
    provider: StubNotificationProvider | None = None,
    registry=None,
    contact_reader=None,
    membership_reader=None,
    template_registry=None,
    system_user_id=None,
    delivery: bool = True,
    claiming: bool = True,
) -> NotificationDeliveryService:
    stub = provider or StubNotificationProvider()
    reg = registry or make_stub_registry(stub)
    return NotificationDeliveryService(
        repository=SQLAlchemyNotificationDeliveryRepository(session),
        feature_flags=NotificationDeliveryFeatureFlags(
            delivery_enabled=delivery,
            claiming_enabled=claiming,
            recovery_enabled=True,
        ),
        provider_registry=reg,
        contact_reader=contact_reader or FakeContactReader({}),
        membership_reader=membership_reader,
        template_registry=template_registry,
        system_user_id=system_user_id,
    )


def contacts_reader(*contacts: RecipientContact) -> FakeContactReader:
    return FakeContactReader({(c.organization_id, c.user_id): c for c in contacts})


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


async def cancel_parent(eng, nid: UUID) -> None:
    """Move the parent to cancelled (simulates a concurrent cancellation)."""
    s = await new_session(eng)
    try:
        await s.execute(
            update(Notification)
            .where(Notification.id == nid)
            .values(status="cancelled")
        )
        await s.commit()
    finally:
        await s.close()


# ---------------------------------------------------------------------------
# Full path + success
# ---------------------------------------------------------------------------


class TestFullPath:
    @pytest.mark.asyncio
    async def test_claim_resolve_send_ack_success(self, delivery_engine):
        nid = await seed_notification(delivery_engine)
        reader = contacts_reader(default_contact())
        stub = StubNotificationProvider()
        s = await new_session(delivery_engine)
        try:
            service = _exec_service(s, provider=stub, contact_reader=reader)
            result = await service.execute_due_notifications(10, now=NOW)
        finally:
            await s.close()

        assert result.claimed == 1
        assert result.sent == 1
        assert result.executed == 1

        # Provider got ONE message with the resolved destination + content.
        assert len(stub.calls) == 1
        message, context = stub.calls[0]
        assert message.destination == EMAIL  # contact boundary ONLY
        assert message.channel == "email"
        assert message.subject == "t"
        assert message.body == "b"
        assert message.provider_idempotency_key == f"notification:{nid}"
        assert message.metadata["attempt"] == 1
        assert context.attempt_number == 1
        assert context.causation_id == "cause-1"
        assert context.correlation_id == "corr-1"

        # Parent + attempt persisted with the provider response id.
        parent = await get_parent(delivery_engine, nid)
        assert parent.status == "sent"
        assert ensure_utc(parent.sent_at) == NOW
        attempt = await get_attempt(delivery_engine, nid, 1)
        assert attempt.status == "SENT"
        assert attempt.provider_type == "stub"
        assert attempt.provider_message_id == stub.seen_keys[f"notification:{nid}"]
        assert attempt.organization_id == ORG_A

    @pytest.mark.asyncio
    async def test_duplicate_success_ack_is_idempotent(self, delivery_engine):
        # A worker crash AFTER the ack commit (before returning) → ND4 retry
        # acks again → the CAS is lost → explicit None, no error, no change.
        nid = await seed_notification(delivery_engine)
        s = await new_session(delivery_engine)
        try:
            service = _exec_service(s, contact_reader=contacts_reader(default_contact()))
            result = await service.execute_due_notifications(10, now=NOW)
            assert result.sent == 1
            claim = (await service.claim_due(10, "w", lease_seconds=300, now=NOW))
            # The notification is already sent — nothing more to claim.
            assert claim == []
            second = await service.acknowledge_success(
                nid,
                organization_id=ORG_A,
                claim_token="stale-token",
                attempt_number=1,
                now=NOW,
            )
            assert second.attempt is None
            assert second.parent_updated is False
        finally:
            await s.close()
        parent = await get_parent(delivery_engine, nid)
        assert parent.status == "sent"

    @pytest.mark.asyncio
    async def test_delayed_async_accept_stops_at_sent(self, delivery_engine):
        # accepted=True + sent=False → async semantics: the runtime stops at
        # accepted (parent sent, NEVER faked delivered).
        nid = await seed_notification(delivery_engine)
        stub = StubNotificationProvider(behavior=StubProviderBehavior.DELAYED)
        s = await new_session(delivery_engine)
        try:
            service = _exec_service(s, provider=stub, contact_reader=contacts_reader(default_contact()))
            result = await service.execute_due_notifications(10, now=NOW)
        finally:
            await s.close()
        assert result.sent == 1
        parent = await get_parent(delivery_engine, nid)
        assert parent.status == "sent"
        assert parent.delivered_at is None
        attempt = await get_attempt(delivery_engine, nid, 1)
        assert attempt.status == "SENT"


# ---------------------------------------------------------------------------
# Retry classification
# ---------------------------------------------------------------------------


class TestRetry:
    @pytest.mark.asyncio
    async def test_retryable_failure_schedules_retry(self, delivery_engine):
        nid = await seed_notification(delivery_engine)
        stub = StubNotificationProvider(behavior=StubProviderBehavior.RETRYABLE)
        s = await new_session(delivery_engine)
        try:
            service = _exec_service(s, provider=stub, contact_reader=contacts_reader(default_contact()))
            result = await service.execute_due_notifications(10, now=NOW)
        finally:
            await s.close()

        assert result.retryable_failed == 1
        parent = await get_parent(delivery_engine, nid)
        assert parent.status == "retryable_failed"
        assert parent.next_attempt_at is not None
        # next_attempt_at comes from the SAME policy instance (deterministic
        # jitter seeded by the notification id) — ND2 convention.
        expected = service.retry_policy.next_retry_at(
            NOW, 1, jitter_seed=str(nid)
        )
        assert abs((ensure_utc(parent.next_attempt_at) - expected).total_seconds()) < 1
        attempt = await get_attempt(delivery_engine, nid, 1)
        assert attempt.status == "RETRYABLE_FAILED"
        assert (
            attempt.failure_classification
            == DeliveryFailureClassification.TRANSIENT_DEPENDENCY.value
        )

        # The retry is claimable at next_attempt_at → attempt 2 happens.
        s2 = await new_session(delivery_engine)
        try:
            service2 = _exec_service(s2, provider=stub, contact_reader=contacts_reader(default_contact()))
            claims = await service2.claim_due(10, "w", lease_seconds=300, now=ensure_utc(parent.next_attempt_at))
        finally:
            await s2.close()
        assert len(claims) == 1
        assert claims[0].attempt_number == 2

    @pytest.mark.asyncio
    async def test_timeout_is_retryable(self, delivery_engine):
        nid = await seed_notification(delivery_engine)
        stub = StubNotificationProvider(behavior=StubProviderBehavior.TIMEOUT)
        s = await new_session(delivery_engine)
        try:
            service = _exec_service(s, provider=stub, contact_reader=contacts_reader(default_contact()))
            result = await service.execute_due_notifications(10, now=NOW)
        finally:
            await s.close()
        assert result.retryable_failed == 1
        attempt = await get_attempt(delivery_engine, nid, 1)
        assert attempt.status == "RETRYABLE_FAILED"
        assert attempt.failure_classification == DeliveryFailureClassification.TIMEOUT.value

    @pytest.mark.asyncio
    async def test_permanent_failure_terminates_parent(self, delivery_engine):
        nid = await seed_notification(delivery_engine)
        stub = StubNotificationProvider(behavior=StubProviderBehavior.PERMANENT)
        s = await new_session(delivery_engine)
        try:
            service = _exec_service(s, provider=stub, contact_reader=contacts_reader(default_contact()))
            result = await service.execute_due_notifications(10, now=NOW)
        finally:
            await s.close()
        assert result.permanently_failed == 1
        parent = await get_parent(delivery_engine, nid)
        assert parent.status == "permanently_failed"
        assert parent.next_attempt_at is None  # terminal — no retry
        attempt = await get_attempt(delivery_engine, nid, 1)
        assert attempt.status == "PERMANENTLY_FAILED"
        assert (
            attempt.failure_classification
            == DeliveryFailureClassification.PERMANENT_DEPENDENCY_REJECTION.value
        )


# ---------------------------------------------------------------------------
# Recipient failures — permanent, provider never called
# ---------------------------------------------------------------------------


class TestRecipientFailures:
    @pytest.mark.asyncio
    async def test_missing_contact_is_permanent_no_provider_call(self, delivery_engine):
        nid = await seed_notification(delivery_engine)
        stub = StubNotificationProvider()
        s = await new_session(delivery_engine)
        try:
            service = _exec_service(
                s,
                provider=stub,
                contact_reader=FakeContactReader({}),  # unknown user
            )
            result = await service.execute_due_notifications(10, now=NOW)
        finally:
            await s.close()
        assert result.permanently_failed == 1
        assert stub.calls == []  # never reached the provider
        parent = await get_parent(delivery_engine, nid)
        assert parent.status == "permanently_failed"
        assert parent.failure_classification == "missing_contact"

    @pytest.mark.asyncio
    async def test_inactive_user_is_policy_specific(self, delivery_engine):
        nid = await seed_notification(delivery_engine)
        stub = StubNotificationProvider()
        s = await new_session(delivery_engine)
        try:
            service = _exec_service(
                s,
                provider=stub,
                contact_reader=contacts_reader(default_contact(status="disabled")),
            )
            result = await service.execute_due_notifications(10, now=NOW)
        finally:
            await s.close()
        assert result.permanently_failed == 1
        assert stub.calls == []
        attempt = await get_attempt(delivery_engine, nid, 1)
        assert attempt.failure_classification == "policy_specific"

    @pytest.mark.asyncio
    async def test_foreign_org_is_invalid_destination(self, delivery_engine):
        nid = await seed_notification(delivery_engine)
        stub = StubNotificationProvider()
        s = await new_session(delivery_engine)
        try:
            service = _exec_service(
                s,
                provider=stub,
                contact_reader=contacts_reader(default_contact()),
                membership_reader=FakeMembershipReader(active=False),
            )
            result = await service.execute_due_notifications(10, now=NOW)
        finally:
            await s.close()
        assert result.permanently_failed == 1
        assert stub.calls == []
        attempt = await get_attempt(delivery_engine, nid, 1)
        assert attempt.failure_classification == "invalid_destination"

    @pytest.mark.asyncio
    async def test_system_user_never_delivered(self, delivery_engine):
        nid = await seed_notification(
            delivery_engine, user_id=SYSTEM_USER_ID
        )
        stub = StubNotificationProvider()
        s = await new_session(delivery_engine)
        try:
            service = _exec_service(
                s,
                provider=stub,
                contact_reader=contacts_reader(default_contact()),
                system_user_id=SYSTEM_USER_ID,
            )
            result = await service.execute_due_notifications(10, now=NOW)
        finally:
            await s.close()
        assert result.permanently_failed == 1
        assert stub.calls == []
        attempt = await get_attempt(delivery_engine, nid, 1)
        assert attempt.failure_classification == "policy_specific"

    @pytest.mark.asyncio
    async def test_no_recipient_stays_pending_skipped(self, delivery_engine):
        # user_id None (escalation without a recipient) — NOT a failure:
        # the request stays pending (ND1 §7.2), the attempt stays CLAIMED
        # (the claim consumed it; a skipped execution is counted, no ack).
        nid = await seed_notification(delivery_engine, user_id=None)
        stub = StubNotificationProvider()
        s = await new_session(delivery_engine)
        try:
            service = _exec_service(s, provider=stub, contact_reader=contacts_reader(default_contact()))
            result = await service.execute_due_notifications(10, now=NOW)
        finally:
            await s.close()
        assert result.skipped == 1
        assert stub.calls == []
        parent = await get_parent(delivery_engine, nid)
        assert parent.status == "pending"  # stays pending


# ---------------------------------------------------------------------------
# Channel + template decisions (before the provider call)
# ---------------------------------------------------------------------------


class TestChannelAndTemplate:
    @pytest.mark.asyncio
    async def test_unsupported_channel_is_permanent(self, delivery_engine):
        # Contact has only a phone; the registry has NO sms provider → the
        # channel is unsupported → permanent, provider never called.
        nid = await seed_notification(delivery_engine)
        stub = StubNotificationProvider()
        registry = ChannelProviderRegistry()
        registry.register("email", stub)  # no sms entry
        s = await new_session(delivery_engine)
        try:
            service = _exec_service(
                s,
                provider=stub,
                registry=registry,
                contact_reader=contacts_reader(default_contact(email=None)),
            )
            result = await service.execute_due_notifications(10, now=NOW)
        finally:
            await s.close()
        assert result.permanently_failed == 1
        assert stub.calls == []
        attempt = await get_attempt(delivery_engine, nid, 1)
        assert attempt.failure_classification == "unsupported_channel"

    @pytest.mark.asyncio
    async def test_template_missing_is_permanent_config_failure(self, delivery_engine):
        nid = await seed_notification(
            delivery_engine, template_key="reminder.sla_warning"
        )
        stub = StubNotificationProvider()
        registry = FakeConfiguredTemplateRegistry(known_keys=())  # key NOT allowed
        s = await new_session(delivery_engine)
        try:
            service = _exec_service(
                s,
                provider=stub,
                contact_reader=contacts_reader(default_contact()),
                template_registry=registry,
            )
            result = await service.execute_due_notifications(10, now=NOW)
        finally:
            await s.close()
        assert result.permanently_failed == 1
        assert stub.calls == []  # decided BEFORE any provider call
        attempt = await get_attempt(delivery_engine, nid, 1)
        assert attempt.failure_classification == "template_missing"

    @pytest.mark.asyncio
    async def test_configured_template_renders_deterministically(self, delivery_engine):
        nid = await seed_notification(
            delivery_engine, template_key="reminder.sla_warning"
        )
        stub = StubNotificationProvider()
        registry = FakeConfiguredTemplateRegistry(
            known_keys=("reminder.sla_warning",),
            rendered=RenderedTemplate(subject="S", body="B"),
        )
        s = await new_session(delivery_engine)
        try:
            service = _exec_service(
                s,
                provider=stub,
                contact_reader=contacts_reader(default_contact()),
                template_registry=registry,
            )
            result = await service.execute_due_notifications(10, now=NOW)
        finally:
            await s.close()
        assert result.sent == 1
        message, _ = stub.calls[0]
        assert message.subject == "S"
        assert message.body == "B"
        assert registry.render_calls == [("reminder.sla_warning", {"k": "v"}, None)]

    @pytest.mark.asyncio
    async def test_empty_registry_hint_mode_passes_plain_body(self, delivery_engine):
        # v1: NO template system → rendering DEFERRED; template_key is a
        # hint and the plain request body passes through verbatim.
        nid = await seed_notification(
            delivery_engine, template_key="reminder.sla_warning"
        )
        stub = StubNotificationProvider()
        s = await new_session(delivery_engine)
        try:
            service = _exec_service(
                s,
                provider=stub,
                contact_reader=contacts_reader(default_contact()),
                template_registry=EmptyTemplateRegistry(),
            )
            result = await service.execute_due_notifications(10, now=NOW)
        finally:
            await s.close()
        assert result.sent == 1
        message, _ = stub.calls[0]
        assert message.subject == "t"
        assert message.body == "b"


# ---------------------------------------------------------------------------
# Provider-send idempotency (accepted-then-crash / duplicate key)
# ---------------------------------------------------------------------------


class TestIdempotency:
    async def _crash_then_retry(self, eng):
        """Attempt 1 crashes after accept → retryable; attempt 2 dedupes."""
        nid = await seed_notification(eng)
        stub = StubNotificationProvider(
            behavior=StubProviderBehavior.ACCEPTED_THEN_CRASH
        )
        s = await new_session(eng)
        try:
            service = _exec_service(s, provider=stub, contact_reader=contacts_reader(default_contact()))
            first = await service.execute_due_notifications(10, now=NOW)
            assert first.retryable_failed == 1
        finally:
            await s.close()

        parent = await get_parent(eng, nid)
        assert parent.status == "retryable_failed"
        retry_at = ensure_utc(parent.next_attempt_at)

        s2 = await new_session(eng)
        try:
            service2 = _exec_service(s2, provider=stub, contact_reader=contacts_reader(default_contact()))
            second = await service2.execute_due_notifications(10, now=retry_at)
        finally:
            await s2.close()
        assert second.claimed == 1
        assert second.sent == 1
        return nid, stub

    @pytest.mark.asyncio
    async def test_retry_reuses_same_idempotency_key(self, delivery_engine):
        nid, stub = await self._crash_then_retry(delivery_engine)
        key = f"notification:{nid}"
        assert len(stub.calls) == 2
        # Both attempts used the SAME provider idempotency key.
        assert {c[0].provider_idempotency_key for c in stub.calls} == {key}
        assert [c[1].attempt_number for c in stub.calls] == [1, 2]

    @pytest.mark.asyncio
    async def test_duplicate_idempotency_key_local_suppression(self, delivery_engine):
        nid, stub = await self._crash_then_retry(delivery_engine)
        key = f"notification:{nid}"
        # Provider-side dedup: the retry did NOT re-send — one real send,
        # one suppressed duplicate (same message id on both attempts).
        assert stub.sent_count == 1
        assert len(stub.seen_keys) == 1
        attempt1 = await get_attempt(delivery_engine, nid, 1)
        attempt2 = await get_attempt(delivery_engine, nid, 2)
        assert attempt1.status == "RETRYABLE_FAILED"  # crash → unknown outcome
        assert attempt2.status == "SENT"
        assert attempt2.provider_message_id == stub.seen_keys[key]
        parent = await get_parent(delivery_engine, nid)
        assert parent.status == "sent"


# ---------------------------------------------------------------------------
# CAS / atomicity / org scope
# ---------------------------------------------------------------------------


class TestCasAndAtomicity:
    @pytest.mark.asyncio
    async def test_claim_token_mismatch_cas_lost_nothing_half_written(self, delivery_engine):
        nid = await seed_notification(delivery_engine)
        s = await new_session(delivery_engine)
        try:
            service = _exec_service(s, contact_reader=contacts_reader(default_contact()))
            claims = await service.claim_due(10, "w", lease_seconds=300, now=NOW)
            assert len(claims) == 1
            ack = await service.acknowledge_success(
                nid,
                organization_id=ORG_A,
                claim_token="WRONG-TOKEN",
                attempt_number=1,
                provider_message_id="m-1",
                now=NOW,
            )
            assert ack.attempt is None
            assert ack.parent_updated is False
        finally:
            await s.close()
        # Rollback atomicity: NOTHING was half-written — the attempt stays
        # CLAIMED with its original token, no provider fields, parent intact.
        attempt = await get_attempt(delivery_engine, nid, 1)
        assert attempt.status == "CLAIMED"
        assert attempt.claim_token != "WRONG-TOKEN"
        assert attempt.provider_message_id is None
        assert attempt.completed_at is None
        parent = await get_parent(delivery_engine, nid)
        assert parent.status == "pending"

    @pytest.mark.asyncio
    async def test_org_scope_preserved_foreign_org_ack_fails(self, delivery_engine):
        nid = await seed_notification(delivery_engine, org=ORG_A)
        s = await new_session(delivery_engine)
        try:
            service = _exec_service(s, contact_reader=contacts_reader(default_contact()))
            claims = await service.claim_due(10, "w", lease_seconds=300, now=NOW)
            assert len(claims) == 1
            token = claims[0].claim_token
            # Foreign-org ack with the RIGHT token → CAS still fails (I28:
            # org is part of the CAS; a foreign org cannot finalize).
            foreign = await service.acknowledge_success(
                nid,
                organization_id=ORG_B,
                claim_token=token,
                attempt_number=1,
                now=NOW,
            )
            assert foreign.attempt is None
        finally:
            await s.close()
        attempt = await get_attempt(delivery_engine, nid, 1)
        assert attempt.status == "CLAIMED"  # untouched
        assert attempt.organization_id == ORG_A

    @pytest.mark.asyncio
    async def test_parent_cancelled_while_sending_history_still_recorded(self, delivery_engine):
        # Rollback atomicity (no lost-ack window): the attempt finalize and
        # the parent update commit together; when the PARENT moved (cancelled
        # while the provider call was in flight) the parent CAS fails but the
        # attempt history still records the outcome (parent_updated=False).
        nid = await seed_notification(delivery_engine)
        s = await new_session(delivery_engine)
        try:
            service = _exec_service(s, contact_reader=contacts_reader(default_contact()))
            claims = await service.claim_due(10, "w", lease_seconds=300, now=NOW)
            assert len(claims) == 1
            token = claims[0].claim_token
        finally:
            await s.close()

        await cancel_parent(delivery_engine, nid)

        s2 = await new_session(delivery_engine)
        try:
            service2 = _exec_service(s2, contact_reader=contacts_reader(default_contact()))
            ack = await service2.acknowledge_success(
                nid,
                organization_id=ORG_A,
                claim_token=token,
                attempt_number=1,
                provider_message_id="m-1",
                now=NOW,
            )
            assert ack.attempt is not None
            assert ack.attempt.status == "SENT"
            assert ack.parent_updated is False
        finally:
            await s2.close()
        parent = await get_parent(delivery_engine, nid)
        assert parent.status == "cancelled"  # not resurrected
        attempt = await get_attempt(delivery_engine, nid, 1)
        assert attempt.status == "SENT"  # history kept

    @pytest.mark.asyncio
    async def test_batch_org_scope_two_orgs_one_pass(self, delivery_engine):
        nid_a = await seed_notification(delivery_engine, org=ORG_A, user_id=USER)
        nid_b = await seed_notification(delivery_engine, org=ORG_B, user_id=USER)
        reader = FakeContactReader(
            {
                (ORG_A, USER): RecipientContact(
                    user_id=USER, organization_id=ORG_A, email="a@example.com"
                ),
                (ORG_B, USER): RecipientContact(
                    user_id=USER, organization_id=ORG_B, email="b@example.com"
                ),
            }
        )
        stub = StubNotificationProvider()
        s = await new_session(delivery_engine)
        try:
            service = _exec_service(s, provider=stub, contact_reader=reader)
            result = await service.execute_due_notifications(10, now=NOW)
        finally:
            await s.close()
        assert result.claimed == 2
        assert result.sent == 2
        assert {c[0].destination for c in stub.calls} == {"a@example.com", "b@example.com"}
        for nid, org in ((nid_a, ORG_A), (nid_b, ORG_B)):
            attempt = await get_attempt(delivery_engine, nid, 1)
            assert attempt.organization_id == org
            parent = await get_parent(delivery_engine, nid)
            assert parent.status == "sent"


# ---------------------------------------------------------------------------
# Gating / wiring / claiming-only
# ---------------------------------------------------------------------------


class TestGating:
    @pytest.mark.asyncio
    async def test_claiming_only_never_calls_provider(self, delivery_engine):
        # ND2 preserved: a bare claim pass (Transaction A) does NOT touch
        # the provider even when one is wired.
        nid = await seed_notification(delivery_engine)
        stub = StubNotificationProvider()
        s = await new_session(delivery_engine)
        try:
            service = _exec_service(s, provider=stub, contact_reader=contacts_reader(default_contact()))
            claims = await service.claim_due(10, "w", lease_seconds=300, now=NOW)
            assert len(claims) == 1
            assert claims[0].user_id == USER  # content snapshot on the claim
            assert claims[0].title == "t"
            assert claims[0].body == "b"
        finally:
            await s.close()
        assert stub.calls == []
        assert stub.sent_count == 0

    @pytest.mark.asyncio
    async def test_not_wired_returns_empty_without_claiming(self, delivery_engine):
        nid = await seed_notification(delivery_engine)
        s = await new_session(delivery_engine)
        try:
            service = NotificationDeliveryService(
                repository=SQLAlchemyNotificationDeliveryRepository(s),
                feature_flags=NotificationDeliveryFeatureFlags(
                    delivery_enabled=True, claiming_enabled=True
                ),
                # no provider_registry, no contact_reader
            )
            result = await service.execute_due_notifications(10, now=NOW)
        finally:
            await s.close()
        assert result.not_wired is True
        assert result.claimed == 0
        assert await count_attempts(delivery_engine) == 0  # nothing claimed

    @pytest.mark.asyncio
    async def test_delivery_disabled_returns_not_wired(self, delivery_engine):
        nid = await seed_notification(delivery_engine)
        s = await new_session(delivery_engine)
        try:
            service = _exec_service(
                s,
                contact_reader=contacts_reader(default_contact()),
                delivery=False,
            )
            result = await service.execute_due_notifications(10, now=NOW)
        finally:
            await s.close()
        assert result.not_wired is True
        assert result.claimed == 0
        parent = await get_parent(delivery_engine, nid)
        assert parent.status == "pending"  # durable rows accumulate safely
