"""Unit tests — CheckpointReminderB5Adapter (S8c: checkpoint.completed → reminder).

Covers (docs/epics/program-b/b5-business-automation/s8-consumer-audit.md §10):
- checkpoint.completed → STAGE_ENTRY reminder (S3) under the payload org (I17)
- explicit org resolution (I17) — org present → reminder scheduled under that org
- org-less event → skip + audit (never org-less automation work)
- cross-org mismatch on a pre-existing reminder (same job_key, different org) →
  skip + audit BEFORE any write (global UNIQUE(job_key), ID5)
- missing deal_id → skip + audit (legacy parity)
- recipient resolution (N3 — never hardcoded): resolved per deal; unresolvable
  → skip + audit (no recipient-less work)
- deterministic frozen job_key (ID1): ``checkpoint:{checkpoint_id}:1:v1``
  (checkpoint_id = the event aggregate — the checkpoint UUID)
- duplicate event → existing reminder id returned (ID5), no second row
- replay stability (same event_id → same keys, same reminder row)
- out-of-order events → each scheduled independently, no clobbering
- completed checkpoint → obsolete reminder suppressed (S3 CAS cancel +
  InvalidLifecycleTransition on send → never fires, no NotificationRequest)
- NotificationRequest path (N1/N4): send_reminder writes the S7 request once,
  dedup on job_key; repeated send is a stable no-op
- NO workflow writes (I24): the adapter only schedules via ReminderService —
  no task/escalation/notification rows at schedule time (creation is
  INSERT + audit only, plan §5.3)
- correlation chain (I4): inbound correlation_id propagated, uuid5 fallback

Fakes (house pattern, fake-repo-and-factory-patterns.md): in-memory
ReminderService (idempotent on job_key with REAL CAS semantics — cancel marks
CANCELLED, send on a non-PENDING reminder raises InvalidLifecycleTransition),
recipient/org resolver fakes, collecting AuditWriter, FixedClock. No ORM, no
DB — pure port-level fakes.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest

from backend.core.integration_event import IntegrationEvent
from backend.infrastructure.consumers.checkpoint_reminder_adapter import (
    AUDIT_ENQUEUED,
    AUDIT_SKIP_NO_DEAL,
    AUDIT_SKIP_NO_ORG,
    AUDIT_SKIP_NO_RECIPIENT,
    AUDIT_SKIP_ORG_MISMATCH,
    CHECKPOINT_REMINDER_HANDLER_VERSION,
    CHECKPOINT_REMINDER_OCCURRENCE,
    CHECKPOINT_REMINDER_SEND_DELAY,
    CHECKPOINT_REMINDER_TYPE,
    CheckpointReminderB5Adapter,
    CheckpointReminderB5Status,
)
from backend.services.automation.domain.primitives import (
    CorrelationId,
    IdempotencyKey,
    OrganizationId,
)
from backend.services.automation.errors import InvalidLifecycleTransition
from backend.services.automation.ports import AuditEntry

DEAL_ID = UUID("11111111-1111-1111-1111-111111111111")
ORG_ID = UUID("33333333-3333-3333-3333-333333333333")
OTHER_ORG = UUID("44444444-4444-4444-4444-444444444444")
CHECKPOINT_ID = UUID("55555555-5555-5555-5555-555555555555")
RECIPIENT_ID = UUID("66666666-6666-6666-6666-666666666666")
FIXED_NOW = datetime(2026, 8, 7, 12, 0, 0, tzinfo=timezone.utc)


class FixedClock:
    """I18: time source returning a fixed UTC-aware timestamp."""

    def __init__(self, now: datetime = FIXED_NOW) -> None:
        self._now = now

    def now(self) -> datetime:
        return self._now


@dataclass
class FakeReminderRecord:
    """In-memory automation_reminders row (S3)."""

    id: UUID
    job_key: str
    reminder_type: str
    deal_id: UUID
    organization_id: UUID
    recipient_user_id: UUID
    send_at: datetime
    status: str = "PENDING"


class FakeReminderService:
    """S3 double — mirrors the REAL ReminderService CAS semantics.

    - schedule_reminder: org-scoped lookup-first on job_key (ID5) — a
      duplicate returns the EXISTING reminder id, never a second row.
    - cancel_reminder: CAS PENDING → CANCELLED (M8); a non-PENDING reminder
      raises InvalidLifecycleTransition (I23).
    - send_reminder: CAS PENDING → SENT; on a non-PENDING (suppressed)
      reminder raises InvalidLifecycleTransition (a suppressed reminder is
      NEVER sent, freeze §4.2); on success writes exactly ONE NotificationRequest
      row (S7 N1) deduped on the send job_key (N4).
    """

    def __init__(self) -> None:
        self.reminders: dict[str, FakeReminderRecord] = {}  # job_key → record
        self.notification_requests: dict[str, dict] = {}  # dedup_key → request
        self.schedule_calls: list[dict] = []
        self.cancel_calls: list[dict] = []
        self.send_calls: list[dict] = []

    async def schedule_reminder(self, **kwargs) -> UUID:
        self.schedule_calls.append(kwargs)
        job_key = kwargs["job_key"].value
        org = kwargs["organization_id"]
        existing = next(
            (r for r in self.reminders.values() if r.job_key == job_key), None
        )
        if existing is not None:
            return existing.id
        reminder_id = uuid4()
        self.reminders[job_key] = FakeReminderRecord(
            id=reminder_id,
            job_key=job_key,
            reminder_type=kwargs["reminder_type"],
            deal_id=kwargs["deal_id"],
            organization_id=org.value if isinstance(org, OrganizationId) else org,
            recipient_user_id=kwargs["recipient_user_id"],
            send_at=kwargs["send_at"],
        )
        return reminder_id

    def _get(self, reminder_id: UUID) -> FakeReminderRecord:
        for record in self.reminders.values():
            if record.id == reminder_id:
                return record
        raise KeyError(reminder_id)

    async def cancel_reminder(self, **kwargs) -> None:
        self.cancel_calls.append(kwargs)
        record = self._get(kwargs["reminder_id"])
        if record.status != "PENDING":
            raise InvalidLifecycleTransition(
                "reminder", record.status, "PENDING",
                details={"reason": "cancel_on_non_pending"},
            )
        record.status = "CANCELLED"

    async def send_reminder(self, **kwargs) -> None:
        self.send_calls.append(kwargs)
        record = self._get(kwargs["reminder_id"])
        if record.status != "PENDING":
            # Freeze §4.2: CANCELLED == suppressed — never sent. The S6
            # ReminderExecutionHandler translates this into obsolete().
            raise InvalidLifecycleTransition(
                "reminder", record.status, "PENDING",
                details={"reason": "send_on_non_pending"},
            )
        record.status = "SENT"
        # S7 N1 writer: one NotificationRequest per send, deduped on the key.
        self.notification_requests.setdefault(
            kwargs["job_key"].value,
            {
                "reminder_id": kwargs["reminder_id"],
                "organization_id": record.organization_id,
                "recipient_user_id": record.recipient_user_id,
            },
        )


class FakeRecipientResolver:
    """N3 double — deal → recipient mapping; None = unresolvable."""

    def __init__(self) -> None:
        self.recipients: dict[UUID, UUID | None] = {}
        self.calls: list[dict] = []

    def seed(self, *, deal_id: UUID, recipient: UUID | None) -> None:
        self.recipients[deal_id] = recipient

    async def resolve_recipient(self, *, deal_id: UUID, organization_id: UUID) -> UUID | None:
        self.calls.append({"deal_id": deal_id, "organization_id": organization_id})
        return self.recipients.get(deal_id)


class FakeReminderOrgResolver:
    """Cross-org job_key lookup double (UNIQUE(job_key) guard, ID5)."""

    def __init__(self) -> None:
        self.orgs: dict[str, UUID] = {}

    def seed(self, *, job_key: str, organization_id: UUID) -> None:
        self.orgs[job_key] = organization_id

    async def reminder_org_by_job_key(self, job_key: str) -> UUID | None:
        return self.orgs.get(job_key)


class FakeAuditWriter:
    """Collecting AuditWriter — every entry recorded in order."""

    def __init__(self) -> None:
        self.entries: list[AuditEntry] = []

    async def write(self, entry: AuditEntry) -> None:
        self.entries.append(entry)


def make_event(
    *,
    event_id: UUID | None = None,
    event_type: str = "checkpoint.completed",
    deal_id: UUID = DEAL_ID,
    organization_id: UUID | None = ORG_ID,
    aggregate_id: str | None = str(CHECKPOINT_ID),
    checkpoint_key: str = "verify_passport",
    stage: str = "DOCUMENT_COLLECTION",
    label: str = "Проверить паспортные данные",
    is_required: bool = True,
    correlation_id: str | None = None,
    omit_deal: bool = False,
) -> IntegrationEvent:
    payload: dict = {
        "checkpoint_key": checkpoint_key,
        "stage": stage,
        "label": label,
        "description": "Проверить паспорт продавца и покупателя",
        "is_required": is_required,
        "completed_by": "44444444-4444-4444-4444-444444444444",
        "evidence": "Паспорта проверены, данные совпадают",
    }
    if not omit_deal:
        payload["deal_id"] = str(deal_id)
    payload["organization_id"] = (
        str(organization_id) if organization_id is not None else None
    )
    metadata: dict = {"producer": "checkpoint-engine", "deal_id": str(deal_id)}
    if correlation_id is not None:
        metadata["correlation_id"] = correlation_id
    return IntegrationEvent(
        event_id=event_id or uuid4(),
        event_type=event_type,
        aggregate_type="Checkpoint",
        aggregate_id=aggregate_id or str(uuid4()),
        occurred_at=datetime.now(timezone.utc),
        payload=payload,
        metadata=metadata,
    )


def make_adapter(
    *,
    reminders: FakeReminderService | None = None,
    recipients: FakeRecipientResolver | None = None,
    audit: FakeAuditWriter | None = None,
    resolver: FakeReminderOrgResolver | None = None,
) -> CheckpointReminderB5Adapter:
    return CheckpointReminderB5Adapter(
        reminder_service=reminders or FakeReminderService(),
        recipient_resolver=recipients or FakeRecipientResolver(),
        audit_writer=audit,
        clock=FixedClock(),
        reminder_org_resolver=resolver,
    )


class TestReminderScheduling:
    """Happy path — checkpoint.completed → STAGE_ENTRY reminder (S3)."""

    @pytest.mark.asyncio
    async def test_checkpoint_completed_schedules_stage_entry_reminder(self) -> None:
        """ENQUEUED; STAGE_ENTRY reminder under the payload org, resolved
        recipient, deterministic v1 send_at anchor (now + 24 h), frozen
        trigger identity (event type/id) + correlation chain (I4)."""
        reminders, recipients, audit = (
            FakeReminderService(),
            FakeRecipientResolver(),
            FakeAuditWriter(),
        )
        recipients.seed(deal_id=DEAL_ID, recipient=RECIPIENT_ID)
        adapter = make_adapter(reminders=reminders, recipients=recipients, audit=audit)
        event = make_event()

        outcome = await adapter.process(event)

        assert outcome.status == CheckpointReminderB5Status.ENQUEUED
        assert outcome.organization_id == ORG_ID
        assert outcome.reminder_id is not None

        assert len(reminders.schedule_calls) == 1
        call = reminders.schedule_calls[0]
        assert call["reminder_type"] == CHECKPOINT_REMINDER_TYPE  # STAGE_ENTRY
        assert call["deal_id"] == DEAL_ID
        assert call["organization_id"] == OrganizationId(ORG_ID)  # org snapshot (I17)
        assert call["recipient_user_id"] == RECIPIENT_ID  # resolved, never hardcoded (N3)
        assert call["trigger_event_type"] == "checkpoint.completed"
        assert call["trigger_event_id"] == event.event_id
        assert call["causation_id"].value == event.event_id
        # v1 send_at anchor: deterministic now + offset (documented choice).
        assert call["send_at"] == FIXED_NOW + CHECKPOINT_REMINDER_SEND_DELAY
        assert call["send_at"].utcoffset() is not None  # I18 UTC-aware

        # One audit entry, enqueued.
        assert [e.event_name for e in audit.entries] == [AUDIT_ENQUEUED]
        assert audit.entries[0].organization_id == ORG_ID
        assert audit.entries[0].trigger_event_id == event.event_id

    @pytest.mark.asyncio
    async def test_frozen_job_key_format(self) -> None:
        """ID1 — the FROZEN key format: ``checkpoint:{checkpoint_id}:1:v1``
        (checkpoint_id = the event aggregate — the checkpoint UUID; the key is
        deterministic and replay-stable)."""
        reminders, recipients = FakeReminderService(), FakeRecipientResolver()
        recipients.seed(deal_id=DEAL_ID, recipient=RECIPIENT_ID)
        adapter = make_adapter(reminders=reminders, recipients=recipients)
        event = make_event()

        outcome = await adapter.process(event)

        expected = (
            f"checkpoint:{CHECKPOINT_ID}:"
            f"{CHECKPOINT_REMINDER_OCCURRENCE}:{CHECKPOINT_REMINDER_HANDLER_VERSION}"
        )
        assert outcome.job_key == expected
        assert reminders.schedule_calls[0]["job_key"].value == expected
        # The key validates as an IdempotencyKey (frozen surface).
        assert IdempotencyKey(expected).value == expected

    @pytest.mark.asyncio
    async def test_duplicate_event_no_duplicate_reminder(self) -> None:
        """Same event processed twice → the SAME reminder id (ID5), one row."""
        reminders, recipients = FakeReminderService(), FakeRecipientResolver()
        recipients.seed(deal_id=DEAL_ID, recipient=RECIPIENT_ID)
        adapter = make_adapter(reminders=reminders, recipients=recipients)
        event = make_event()

        first = await adapter.process(event)
        second = await adapter.process(event)

        assert first.status == second.status == CheckpointReminderB5Status.ENQUEUED
        assert first.job_key == second.job_key
        assert first.reminder_id == second.reminder_id  # existing reminder returned (ID5)
        assert len(reminders.reminders) == 1  # one reminder row for the job_key

    @pytest.mark.asyncio
    async def test_replay_stable_same_outcome(self) -> None:
        """Replay (fresh adapter over the SAME fakes, same immutable event) →
        identical outcome: deterministic key (aggregate/event ids immutable
        across redeliveries), the same reminder row (ID5)."""
        reminders, recipients = FakeReminderService(), FakeRecipientResolver()
        recipients.seed(deal_id=DEAL_ID, recipient=RECIPIENT_ID)
        event = make_event()  # SAME event_id, payload unchanged

        first = await make_adapter(reminders=reminders, recipients=recipients).process(event)
        replay = await make_adapter(reminders=reminders, recipients=recipients).process(event)

        assert first.status == replay.status == CheckpointReminderB5Status.ENQUEUED
        assert first.job_key == replay.job_key  # deterministic frozen key
        assert first.reminder_id == replay.reminder_id  # existing row returned (ID5)
        assert first.organization_id == replay.organization_id == ORG_ID
        assert len(reminders.reminders) == 1

    @pytest.mark.asyncio
    async def test_out_of_order_events_both_scheduled(self) -> None:
        """Out-of-order checkpoint events (different checkpoint ids, same deal)
        → each schedules its own deterministic reminder; no clobbering."""
        reminders, recipients = FakeReminderService(), FakeRecipientResolver()
        recipients.seed(deal_id=DEAL_ID, recipient=RECIPIENT_ID)
        adapter = make_adapter(reminders=reminders, recipients=recipients)
        # Checkpoint B completed BEFORE checkpoint A (out-of-order arrivals).
        event_b = make_event(aggregate_id=str(CHECKPOINT_ID))
        event_a = make_event(aggregate_id="aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa")

        b_outcome = await adapter.process(event_b)
        a_outcome = await adapter.process(event_a)

        assert b_outcome.status == a_outcome.status == CheckpointReminderB5Status.ENQUEUED
        assert b_outcome.job_key != a_outcome.job_key  # distinct frozen keys
        assert b_outcome.reminder_id != a_outcome.reminder_id
        assert len(reminders.reminders) == 2  # both scheduled, neither clobbered


class TestObsoleteSuppression:
    """Completed checkpoint ⇒ stage progress ⇒ the old stage reminder is
    obsolete and must never fire (S3 CAS cancel + InvalidLifecycleTransition)."""

    @pytest.mark.asyncio
    async def test_cancelled_reminder_never_sends_no_notification_request(self) -> None:
        """Schedule → deal advanced (checkpoint completed) → cancel (M8, CAS)
        → send on the CANCELLED reminder raises InvalidLifecycleTransition
        (freeze §4.2: CANCELLED == suppressed; the S6 ReminderExecutionHandler
        translates it to obsolete()) and NO NotificationRequest is written —
        the obsolete reminder never produces a notification."""
        reminders, recipients = FakeReminderService(), FakeRecipientResolver()
        recipients.seed(deal_id=DEAL_ID, recipient=RECIPIENT_ID)
        adapter = make_adapter(reminders=reminders, recipients=recipients)
        event = make_event()

        outcome = await adapter.process(event)
        assert outcome.status == CheckpointReminderB5Status.ENQUEUED

        # Deal advanced past the stage → the pending reminder is cancelled
        # (CAS, idempotent — a second cancel on the same reminder is rejected).
        reminder_id = outcome.reminder_id
        send_key = IdempotencyKey(f"reminder:send:{reminder_id}")
        await reminders.cancel_reminder(
            reminder_id=reminder_id,
            organization_id=OrganizationId(ORG_ID),
            reason="deal_advanced_checkpoint_completed",
            job_key=send_key,
        )
        with pytest.raises(InvalidLifecycleTransition):
            await reminders.send_reminder(
                reminder_id=reminder_id,
                organization_id=OrganizationId(ORG_ID),
                job_key=send_key,
            )

        assert reminders.notification_requests == {}  # suppressed → never written (N1/N4)
        assert reminders.reminders[outcome.job_key].status == "CANCELLED"

    @pytest.mark.asyncio
    async def test_duplicate_event_after_cancel_returns_same_reminder(self) -> None:
        """A duplicate delivery AFTER the reminder was cancelled resolves to
        the SAME reminder id (ID5) — no second row, no resurrection."""
        reminders, recipients = FakeReminderService(), FakeRecipientResolver()
        recipients.seed(deal_id=DEAL_ID, recipient=RECIPIENT_ID)
        adapter = make_adapter(reminders=reminders, recipients=recipients)
        event = make_event()

        first = await adapter.process(event)
        await reminders.cancel_reminder(
            reminder_id=first.reminder_id,
            organization_id=OrganizationId(ORG_ID),
            reason="deal_advanced_checkpoint_completed",
            job_key=IdempotencyKey(f"reminder:send:{first.reminder_id}"),
        )

        replay = await adapter.process(event)

        assert replay.reminder_id == first.reminder_id  # existing row (ID5)
        assert len(reminders.reminders) == 1  # never a second row


class TestNotificationRequestPath:
    """S3 send → S7 NotificationRequest (N1), dedup on the send key (N4)."""

    @pytest.mark.asyncio
    async def test_send_writes_notification_request_once(self) -> None:
        """Schedule → send (S3 CAS PENDING → SENT) → exactly ONE S7
        NotificationRequest written; a repeated send is a stable no-op (N4
        dedup — the request row is keyed on the reminder send job_key)."""
        reminders, recipients = FakeReminderService(), FakeRecipientResolver()
        recipients.seed(deal_id=DEAL_ID, recipient=RECIPIENT_ID)
        adapter = make_adapter(reminders=reminders, recipients=recipients)
        event = make_event()

        outcome = await adapter.process(event)
        send_key = IdempotencyKey(f"reminder:send:{outcome.reminder_id}")
        await reminders.send_reminder(
            reminder_id=outcome.reminder_id,
            organization_id=OrganizationId(ORG_ID),
            job_key=send_key,
        )

        assert len(reminders.notification_requests) == 1
        request = reminders.notification_requests[send_key.value]
        assert request["recipient_user_id"] == RECIPIENT_ID  # resolved recipient (N3)
        assert request["organization_id"] == ORG_ID  # org namespace (I17)
        # Idempotent re-send: already-SENT is a stable no-op — the service
        # rejects it deterministically, no second request (N4).
        with pytest.raises(InvalidLifecycleTransition):
            await reminders.send_reminder(
                reminder_id=outcome.reminder_id,
                organization_id=OrganizationId(ORG_ID),
                job_key=send_key,
            )
        assert len(reminders.notification_requests) == 1


class TestNoWorkflowWrites:
    """I24 — the adapter schedules through ReminderService ONLY; no workflow
    table is ever written on this path."""

    @pytest.mark.asyncio
    async def test_schedule_is_insert_and_audit_only(self) -> None:
        """At schedule time NOTHING is written to notifications /
        NotificationRequest / tasks / escalations — creation is INSERT + audit
        only (plan §5.3); the S7 request appears only at SEND (see
        TestNotificationRequestPath). The adapter holds no workflow port."""
        reminders, recipients = FakeReminderService(), FakeRecipientResolver()
        recipients.seed(deal_id=DEAL_ID, recipient=RECIPIENT_ID)
        adapter = make_adapter(reminders=reminders, recipients=recipients)
        event = make_event()

        await adapter.process(event)

        assert len(reminders.schedule_calls) == 1  # the ONLY service interaction
        assert reminders.notification_requests == {}  # no S7 request at schedule
        assert reminders.cancel_calls == [] and reminders.send_calls == []


class TestOrgAndRecipientRules:
    """I17 / N3 — skip + audit before ANY work."""

    @pytest.mark.asyncio
    async def test_org_less_skip_and_audit(self) -> None:
        """Org-less event → skip + audit (I17) — NO work of any kind."""
        reminders, recipients, audit = (
            FakeReminderService(),
            FakeRecipientResolver(),
            FakeAuditWriter(),
        )
        recipients.seed(deal_id=DEAL_ID, recipient=RECIPIENT_ID)
        adapter = make_adapter(reminders=reminders, recipients=recipients, audit=audit)
        event = make_event(organization_id=None)

        outcome = await adapter.process(event)

        assert outcome.status == CheckpointReminderB5Status.ORG_MISSING_SKIPPED
        assert outcome.reminder_id is None and outcome.job_key is None
        assert reminders.schedule_calls == []  # no reminder
        assert [e.event_name for e in audit.entries] == [AUDIT_SKIP_NO_ORG]
        assert audit.entries[0].details == {"reason": "payload_org_missing_or_invalid"}

    @pytest.mark.asyncio
    async def test_cross_org_mismatch_skip_and_audit(self) -> None:
        """A pre-existing reminder for the same job_key under a DIFFERENT org →
        skip + audit; the cross-org check happens BEFORE scheduling (never work
        under the wrong org; global UNIQUE(job_key), ID5)."""
        reminders, recipients, audit, resolver = (
            FakeReminderService(),
            FakeRecipientResolver(),
            FakeAuditWriter(),
            FakeReminderOrgResolver(),
        )
        recipients.seed(deal_id=DEAL_ID, recipient=RECIPIENT_ID)
        event = make_event()
        reminder_key = (
            f"checkpoint:{CHECKPOINT_ID}:"
            f"{CHECKPOINT_REMINDER_OCCURRENCE}:{CHECKPOINT_REMINDER_HANDLER_VERSION}"
        )
        resolver.seed(job_key=reminder_key, organization_id=OTHER_ORG)
        adapter = make_adapter(
            reminders=reminders, recipients=recipients, audit=audit, resolver=resolver
        )

        outcome = await adapter.process(event)

        assert outcome.status == CheckpointReminderB5Status.ORG_MISMATCH_SKIPPED
        assert outcome.organization_id == ORG_ID
        assert reminders.schedule_calls == []  # never create work under the wrong org
        assert [e.event_name for e in audit.entries] == [AUDIT_SKIP_ORG_MISMATCH]
        assert audit.entries[0].details == {"stored_org": str(OTHER_ORG)}

    @pytest.mark.asyncio
    async def test_missing_deal_id_skip_and_audit(self) -> None:
        """Missing deal_id → skip + audit (legacy parity), no work."""
        reminders, audit = FakeReminderService(), FakeAuditWriter()
        adapter = make_adapter(reminders=reminders, audit=audit)
        event = make_event(omit_deal=True)

        outcome = await adapter.process(event)

        assert outcome.status == CheckpointReminderB5Status.INVALID_DEAL_SKIPPED
        assert reminders.schedule_calls == []
        assert [e.event_name for e in audit.entries] == [AUDIT_SKIP_NO_DEAL]

    @pytest.mark.asyncio
    async def test_recipient_unresolvable_skip_and_audit(self) -> None:
        """Recipient unresolvable (unknown deal / no creator) → skip + audit
        (N3 — a reminder is NEVER scheduled with a hardcoded or missing
        recipient)."""
        reminders, recipients, audit = (
            FakeReminderService(),
            FakeRecipientResolver(),
            FakeAuditWriter(),
        )
        recipients.seed(deal_id=DEAL_ID, recipient=None)  # unresolvable
        adapter = make_adapter(reminders=reminders, recipients=recipients, audit=audit)
        event = make_event()

        outcome = await adapter.process(event)

        assert outcome.status == CheckpointReminderB5Status.RECIPIENT_MISSING_SKIPPED
        assert outcome.organization_id == ORG_ID
        assert reminders.schedule_calls == []
        assert [e.event_name for e in audit.entries] == [AUDIT_SKIP_NO_RECIPIENT]


class TestTraceabilityAndAudit:
    """I4 correlation chain + audit writer behavior."""

    @pytest.mark.asyncio
    async def test_correlation_id_propagated(self) -> None:
        """UUID-shaped inbound correlation_id propagates into the reminder (I4)."""
        reminders, recipients = FakeReminderService(), FakeRecipientResolver()
        recipients.seed(deal_id=DEAL_ID, recipient=RECIPIENT_ID)
        adapter = make_adapter(reminders=reminders, recipients=recipients)
        correlation_id = str(uuid4())
        event = make_event(correlation_id=correlation_id)

        await adapter.process(event)

        assert reminders.schedule_calls[0]["correlation_id"].value == UUID(correlation_id)
        assert reminders.schedule_calls[0]["causation_id"].value == event.event_id

    @pytest.mark.asyncio
    async def test_correlation_id_uuid5_fallback_deterministic(self) -> None:
        """Non-UUID correlation_id → deterministic uuid5 fallback — stable
        across replays (I4)."""
        reminders, recipients = FakeReminderService(), FakeRecipientResolver()
        recipients.seed(deal_id=DEAL_ID, recipient=RECIPIENT_ID)
        adapter = make_adapter(reminders=reminders, recipients=recipients)
        event = make_event(correlation_id="not-a-uuid")

        await adapter.process(event)

        expected = CorrelationId(
            uuid.uuid5(
                uuid.NAMESPACE_URL,
                f"automation:checkpoint_reminder:{event.event_id}",
            )
        )
        assert reminders.schedule_calls[0]["correlation_id"].value == expected.value

    @pytest.mark.asyncio
    async def test_audit_writer_optional(self) -> None:
        """AuditWriter is optional — process succeeds without one."""
        recipients = FakeRecipientResolver()
        recipients.seed(deal_id=DEAL_ID, recipient=RECIPIENT_ID)
        adapter = make_adapter(recipients=recipients)  # audit=None
        outcome = await adapter.process(make_event())
        assert outcome.status == CheckpointReminderB5Status.ENQUEUED

    @pytest.mark.asyncio
    async def test_audit_entry_utc_aware(self) -> None:
        """Audit entries carry a UTC-aware occurred_at (I18/T4)."""
        reminders, recipients, audit = (
            FakeReminderService(),
            FakeRecipientResolver(),
            FakeAuditWriter(),
        )
        recipients.seed(deal_id=DEAL_ID, recipient=RECIPIENT_ID)
        adapter = make_adapter(reminders=reminders, recipients=recipients, audit=audit)
        await adapter.process(make_event())
        assert audit.entries[0].occurred_at == FIXED_NOW
        assert audit.entries[0].occurred_at.utcoffset() is not None
