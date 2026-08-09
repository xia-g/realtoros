"""Unit tests — ReminderService (B5 S3 ReminderService core).

Fake repository / notification gateway / emitter / audit / transaction — the
service owns the transaction boundary (commit/rollback; repositories flush
only). The fakes are two-phase (pending writes become visible ONLY on commit)
so one-command-one-transaction atomicity is observable at unit level: a
notification/outbox failure rolls back BOTH the reminder mutation and the
request/event.

Coverage:

- schedule: PENDING create (+audit, NO outbox event), duplicate job_key →
  existing id, no second event/audit; naive / non-UTC send_at rejected (I18);
  org-less → SourceOrganizationMissing (I17); cross-org task → OrganizationMismatch
- send: PENDING → SENT CAS + notification request (stable boundary DTO,
  dedup key = send job_key) + reminder.sent + audit — one tx; repeat →
  idempotent no-op (no duplicate request); CANCELLED → rejected; stale
  concurrent claim (CAS conflict) → rejected + rollback; not found
- acknowledge: PENDING → CANCELLED + reminder.acknowledged; repeat →
  stable no-op; SENT → rejected; invalid actor → InvalidActorIdentity
- cancel: PENDING → CANCELLED, audit-only (NO outbox event); repeat →
  stable no-op; SENT → rejected
- transaction: outbox failure rolls back mutation + request + event + audit
- audit: org/aggregate/actor/state/reason provenance
- frozen Protocol compat + NotificationRequest boundary DTO contract
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest

from backend.services.automation.contracts import (
    EVENT_REMINDER_ACKNOWLEDGED,
    EVENT_REMINDER_SENT,
    ReminderService as ReminderServiceProtocol,
)
from backend.services.automation.domain.enums import ReminderStatus
from backend.services.automation.domain.primitives import (
    CausationId,
    CorrelationId,
    IdempotencyKey,
    OrganizationId,
    SourceIdentity,
    UtcValidationError,
    utc_now,
)
from backend.services.automation.errors import (
    AutomationNotFound,
    DuplicateCommand,
    InvalidActorIdentity,
    InvalidLifecycleTransition,
    OrganizationMismatch,
    SourceOrganizationMissing,
)
from backend.services.automation.ports import AuditEntry, NotificationRequest
from backend.services.automation.reminder_service import (
    REMINDER_CANCELLED_AUDIT,
    REMINDER_SCHEDULED_AUDIT,
    ReminderService,
)
from backend.services.automation.repositories import ReminderRecord


def utc_now_aware() -> datetime:
    return utc_now()


def asyncio_run(fn, *args, **kwargs):
    return asyncio.run(fn(*args, **kwargs))


# --------------------------------------------------------------------------- #
# fakes (two-phase: writes land in _pending, visible only on commit)          #
# --------------------------------------------------------------------------- #


class FakeReminderRepository:
    """Two-phase AutomationReminderRepository — mirrors the real adapter CAS."""

    def __init__(self) -> None:
        self._rows: dict[str, ReminderRecord] = {}
        self._pending: dict[str, ReminderRecord] = {}
        #: task org snapshots for the parent-child org rule (plan §11.2).
        self._task_orgs: dict[UUID, UUID] = {}
        self.create_calls: list[ReminderRecord] = []
        self.send_calls: list[tuple[UUID, UUID]] = []
        self.cancel_calls: list[tuple[UUID, UUID]] = []
        #: optional hook invoked INSIDE send() right before the CAS check —
        #: simulates a concurrent worker claiming the reminder mid-flight.
        self.on_send: object | None = None

    def seed(self, record: ReminderRecord) -> None:
        self._rows[str(record.id)] = record

    def seed_task_org(self, task_id: UUID, organization_id: UUID) -> None:
        self._task_orgs[task_id] = organization_id

    def force_sent(self, reminder_id: UUID, *, at: datetime | None = None) -> None:
        """Simulate another worker committing SENT behind our back (CAS race)."""
        row = self._rows[str(reminder_id)]
        self._rows[str(reminder_id)] = replace(
            row, status=ReminderStatus.SENT.value, sent_at=at or utc_now_aware()
        )

    def apply_pending(self) -> None:
        self._rows.update(self._pending)
        self._pending.clear()

    def discard_pending(self) -> None:
        self._pending.clear()

    async def get(self, organization_id: UUID, reminder_id: UUID) -> ReminderRecord | None:
        row = self._rows.get(str(reminder_id))
        if row is None or row.organization_id != organization_id:
            return None
        return row

    async def find_by_job_key(self, organization_id: UUID, job_key: str) -> ReminderRecord | None:
        for row in self._rows.values():
            if row.organization_id == organization_id and row.job_key == job_key:
                return row
        return None

    async def create(self, record: ReminderRecord) -> ReminderRecord:
        self.create_calls.append(record)
        # Parent-child org rule (plan §11.2) — same as the real adapter.
        if record.task_id is not None:
            task_org = self._task_orgs.get(record.task_id)
            if task_org is None:
                raise AutomationNotFound("automation_task", record.task_id)
            if task_org != record.organization_id:
                raise OrganizationMismatch(
                    expected=record.organization_id,
                    actual=task_org,
                    details={"table": "automation_reminders", "task_id": str(record.task_id)},
                )
        existing = await self.find_by_job_key(record.organization_id, record.job_key)
        if existing is not None:
            raise DuplicateCommand(record.job_key)
        created = replace(
            record,
            id=record.id or uuid4(),
            created_at=utc_now_aware(),
            updated_at=utc_now_aware(),
        )
        self._pending[str(created.id)] = created
        return created

    async def send(self, organization_id: UUID, reminder_id: UUID, *, sent_at: datetime) -> ReminderRecord:
        self.send_calls.append((organization_id, reminder_id))
        if self.on_send is not None:
            self.on_send()  # type: ignore[operator]
        row = self._rows.get(str(reminder_id))
        if row is None or row.organization_id != organization_id:
            raise AutomationNotFound("automation_reminder", reminder_id)
        if row.status != ReminderStatus.PENDING.value or row.sent_at is not None:
            raise InvalidLifecycleTransition(
                "automation_reminder", row.status, ReminderStatus.SENT.value
            )
        updated = replace(
            row,
            status=ReminderStatus.SENT.value,
            sent_at=sent_at,
            updated_at=utc_now_aware(),
        )
        self._pending[str(reminder_id)] = updated
        return updated

    async def cancel(self, organization_id: UUID, reminder_id: UUID, *, cancelled_at: datetime) -> ReminderRecord:
        self.cancel_calls.append((organization_id, reminder_id))
        row = self._rows.get(str(reminder_id))
        if row is None or row.organization_id != organization_id:
            raise AutomationNotFound("automation_reminder", reminder_id)
        if row.status != ReminderStatus.PENDING.value:
            raise InvalidLifecycleTransition(
                "automation_reminder", row.status, ReminderStatus.CANCELLED.value
            )
        updated = replace(
            row,
            status=ReminderStatus.CANCELLED.value,
            cancelled_at=cancelled_at,
            updated_at=utc_now_aware(),
        )
        self._pending[str(reminder_id)] = updated
        return updated

    async def list(self, *args, **kwargs):  # pragma: no cover
        return None

    async def list_due(self, *args, **kwargs):  # pragma: no cover
        return []


@dataclass
class FakeNotificationGateway:
    """Two-phase NotificationGateway: requests commit only with the tx."""

    _pending: list = field(default_factory=list)
    committed: list = field(default_factory=list)

    async def create_request(self, request: NotificationRequest) -> UUID:
        self._pending.append(request)
        return uuid4()

    def apply_pending(self) -> None:
        self.committed.extend(self._pending)
        self._pending.clear()

    def discard_pending(self) -> None:
        self._pending.clear()


@dataclass
class FakeEmitter:
    """Two-phase ReminderEventEmitter: outbox writes commit only with the tx."""

    raise_on_sent: bool = False
    _pending_sent: list = field(default_factory=list)
    _pending_ack: list = field(default_factory=list)
    sent: list = field(default_factory=list)
    acknowledged: list = field(default_factory=list)
    causation: list = field(default_factory=list)

    async def emit_sent(self, event, *, causation_id=None):
        if self.raise_on_sent:
            raise RuntimeError("outbox write failed")
        self._pending_sent.append(event)
        self.causation.append(causation_id)

    async def emit_acknowledged(self, event, *, causation_id=None):
        self._pending_ack.append(event)

    def apply_pending(self) -> None:
        self.sent.extend(self._pending_sent)
        self.acknowledged.extend(self._pending_ack)
        self._pending_sent.clear()
        self._pending_ack.clear()

    def discard_pending(self) -> None:
        self._pending_sent.clear()
        self._pending_ack.clear()


@dataclass
class FakeAudit:
    """Two-phase AuditWriter: entries commit only with the tx."""

    _pending: list = field(default_factory=list)
    entries: list = field(default_factory=list)

    async def write(self, entry: AuditEntry) -> None:
        self._pending.append(entry)

    def apply_pending(self) -> None:
        self.entries.extend(self._pending)
        self._pending.clear()

    def discard_pending(self) -> None:
        self._pending.clear()


@dataclass
class FakeTransaction:
    """Two-phase boundary: commit applies ALL pending writes atomically."""

    repo: FakeReminderRepository
    emitter: FakeEmitter
    audit: FakeAudit
    gateway: FakeNotificationGateway
    commits: int = 0
    rollbacks: int = 0

    async def commit(self) -> None:
        self.commits += 1
        self.repo.apply_pending()
        self.emitter.apply_pending()
        self.audit.apply_pending()
        self.gateway.apply_pending()

    async def rollback(self) -> None:
        self.rollbacks += 1
        self.repo.discard_pending()
        self.emitter.discard_pending()
        self.audit.discard_pending()
        self.gateway.discard_pending()


class _FixedClock:
    def __init__(self, now: datetime | None = None) -> None:
        self._now = now or utc_now_aware()

    def now(self) -> datetime:
        return self._now


def make_service(
    *,
    repo: FakeReminderRepository | None = None,
    gateway: FakeNotificationGateway | None = None,
    emitter: FakeEmitter | None = None,
    audit: FakeAudit | None = None,
    tx: FakeTransaction | None = None,
    now: datetime | None = None,
) -> ReminderService:
    """Build the service — when a ``tx`` is given, its fakes are the SAME
    objects the transaction applies (one-command-one-transaction observable)."""
    if tx is None:
        repo = repo or FakeReminderRepository()
        gateway = gateway or FakeNotificationGateway()
        emitter = emitter or FakeEmitter()
        audit = audit or FakeAudit()
        tx = FakeTransaction(repo=repo, emitter=emitter, audit=audit, gateway=gateway)
    else:
        repo = repo or tx.repo
        gateway = gateway or tx.gateway
        emitter = emitter or tx.emitter
        audit = audit or tx.audit
    return ReminderService(
        reminder_repository=repo,
        notification_gateway=gateway,
        event_emitter=emitter,
        audit_writer=audit,
        transaction=tx,
        clock=_FixedClock(now),
    )


def make_schedule_kwargs(**overrides) -> dict:
    deal_id = uuid4()
    trigger_event_id = uuid4()
    base = dict(
        reminder_type="SLA_WARNING",
        deal_id=deal_id,
        organization_id=OrganizationId(uuid4()),
        recipient_user_id=uuid4(),
        send_at=utc_now_aware(),
        trigger_event_type="sla.warning",
        trigger_event_id=trigger_event_id,
        correlation_id=CorrelationId(uuid4()),
        causation_id=CausationId(uuid4()),
        job_key=IdempotencyKey.reminder("SLA_WARNING", deal_id, "stage-a", trigger_event_id),
        task_id=None,
    )
    base.update(overrides)
    return base


async def schedule(svc: ReminderService, *, kwargs: dict | None = None, **overrides) -> UUID:
    """Schedule a reminder — pass a captured ``kwargs`` dict (org UUID stability)."""
    if kwargs is None:
        kwargs = make_schedule_kwargs(**overrides)
    return await svc.schedule_reminder(**kwargs)


# --------------------------------------------------------------------------- #
# protocol compat                                                             #
# --------------------------------------------------------------------------- #


class TestProtocolCompat:
    def test_service_satisfies_frozen_protocol(self) -> None:
        svc = make_service()
        assert isinstance(svc, ReminderServiceProtocol)


# --------------------------------------------------------------------------- #
# schedule                                                                    #
# --------------------------------------------------------------------------- #


class TestSchedule:
    def test_schedule_creates_pending_reminder(self) -> None:
        repo, audit, tx = FakeReminderRepository(), FakeAudit(), None
        svc = make_service(repo=repo, audit=audit)
        kwargs = make_schedule_kwargs()
        reminder_id = asyncio_run(schedule, svc, kwargs=kwargs)

        row = asyncio_run(repo.get, kwargs["organization_id"].value, reminder_id)
        assert row is not None
        assert row.status == ReminderStatus.PENDING.value
        assert row.reminder_type == "SLA_WARNING"
        assert row.recipient_user_id == kwargs["recipient_user_id"]
        assert row.send_at.tzinfo is not None  # I18
        assert len(repo.create_calls) == 1
        # creation is audit-only — NO outbox event (plan §5.3)
        assert len(audit.entries) == 1
        assert audit.entries[0].event_name == REMINDER_SCHEDULED_AUDIT

    def test_schedule_duplicate_job_key_returns_existing_no_second_event(self) -> None:
        repo, audit = FakeReminderRepository(), FakeAudit()
        svc = make_service(repo=repo, audit=audit)
        kwargs = make_schedule_kwargs()
        first = asyncio_run(schedule, svc, kwargs=kwargs)
        second = asyncio_run(schedule, svc, kwargs=kwargs)

        assert second == first
        assert len(repo.create_calls) == 1
        assert len(audit.entries) == 1  # no second audit on duplicate

    def test_schedule_rejects_naive_send_at(self) -> None:
        svc = make_service()
        kwargs = make_schedule_kwargs(send_at=datetime(2026, 8, 10))
        with pytest.raises(UtcValidationError):
            asyncio_run(schedule, svc, kwargs=kwargs)

    def test_schedule_normalizes_non_utc_offset_send_at(self) -> None:
        """I18/T4: any aware datetime is NORMALIZED to UTC — never rejected
        as naive, never stored with a non-UTC offset."""
        repo = FakeReminderRepository()
        svc = make_service(repo=repo)
        kwargs = make_schedule_kwargs(
            send_at=datetime(2026, 8, 10, tzinfo=timezone(timedelta(hours=3)))
        )
        reminder_id = asyncio_run(schedule, svc, kwargs=kwargs)
        row = asyncio_run(repo.get, kwargs["organization_id"].value, reminder_id)
        assert row is not None
        assert row.send_at.utcoffset() == timedelta(0)
        assert row.send_at == datetime(2026, 8, 9, 21, 0, tzinfo=timezone.utc)

    def test_schedule_requires_org(self) -> None:
        repo, tx = FakeReminderRepository(), None
        svc = make_service(repo=repo)
        kwargs = make_schedule_kwargs(organization_id=None)
        with pytest.raises(SourceOrganizationMissing):
            asyncio_run(schedule, svc, kwargs=kwargs)
        assert len(repo.create_calls) == 0

    def test_schedule_cross_org_task_rejected(self) -> None:
        repo = FakeReminderRepository()
        tx = FakeTransaction(repo=repo, emitter=FakeEmitter(), audit=FakeAudit(), gateway=FakeNotificationGateway())
        svc = make_service(repo=repo, tx=tx)
        kwargs = make_schedule_kwargs()
        task_id = uuid4()
        repo.seed_task_org(task_id, uuid4())  # DIFFERENT org than the reminder
        with pytest.raises(OrganizationMismatch):
            asyncio_run(
                schedule, svc, kwargs=make_schedule_kwargs(task_id=task_id)
            )
        # org isolation: the cross-org linkage is rejected with no row created
        assert tx.rollbacks == 1
        assert asyncio_run(repo.find_by_job_key, kwargs["organization_id"].value, kwargs["job_key"].value) is None


# --------------------------------------------------------------------------- #
# send                                                                        #
# --------------------------------------------------------------------------- #


class TestSend:
    def _pending_reminder(self, repo, gateway, audit, tx):
        svc = make_service(repo=repo, gateway=gateway, audit=audit, tx=tx)
        kwargs = make_schedule_kwargs()
        reminder_id = asyncio_run(schedule, svc, kwargs=kwargs)
        return svc, kwargs, reminder_id

    def test_send_transitions_sent_with_request_event_audit(self) -> None:
        repo, gateway, audit = FakeReminderRepository(), FakeNotificationGateway(), FakeAudit()
        tx = FakeTransaction(repo=repo, emitter=FakeEmitter(), audit=audit, gateway=gateway)
        svc, kwargs, reminder_id = self._pending_reminder(repo, gateway, audit, tx)
        org = kwargs["organization_id"].value

        asyncio_run(svc.send_reminder, reminder_id=reminder_id, organization_id=org, job_key=kwargs["job_key"])

        row = asyncio_run(repo.get, org, reminder_id)
        assert row is not None
        assert row.status == ReminderStatus.SENT.value
        assert row.sent_at is not None
        # one notification request + one event + one audit + one commit
        assert len(gateway.committed) == 1
        assert len(tx.emitter.sent) == 1
        assert tx.emitter.sent[0].event_type == EVENT_REMINDER_SENT
        assert len(audit.entries) == 2  # schedule + send
        assert audit.entries[1].event_name == EVENT_REMINDER_SENT
        assert tx.commits == 2  # schedule + send
        assert tx.rollbacks == 0

    def test_send_notification_request_boundary_fields(self) -> None:
        repo, gateway, audit = FakeReminderRepository(), FakeNotificationGateway(), FakeAudit()
        tx = FakeTransaction(repo=repo, emitter=FakeEmitter(), audit=audit, gateway=gateway)
        svc, kwargs, reminder_id = self._pending_reminder(repo, gateway, audit, tx)
        org = kwargs["organization_id"].value

        asyncio_run(svc.send_reminder, reminder_id=reminder_id, organization_id=org, job_key=kwargs["job_key"])

        req = gateway.committed[0]
        # org ALWAYS present; recipient = resolved user, never hardcoded
        assert req.organization_id == org
        assert req.user_id == kwargs["recipient_user_id"]
        assert req.notification_type == "reminder"
        # source aggregate refs
        assert req.source_aggregate_type == "reminder"
        assert req.source_aggregate_id == reminder_id
        assert req.deal_id == kwargs["deal_id"]
        assert req.task_id is None
        assert req.workflow_id is None  # reserved — no workflow linkage in v1 (W1)
        # template + payload
        assert req.template_key == "reminder.sla_warning"
        assert req.payload == {
            "reminder_id": str(reminder_id),
            "reminder_type": "SLA_WARNING",
            "send_at": kwargs["send_at"].isoformat(),
        }
        # stable dedup key (N4) + I4 traceability + UTC requested_at
        assert req.dedup_key == kwargs["job_key"].value
        assert req.causation_id == kwargs["job_key"].value
        assert req.correlation_id == kwargs["job_key"].value
        assert req.requested_at is not None
        assert req.requested_at.tzinfo is not None

    def test_send_repeat_idempotent_no_duplicate_request(self) -> None:
        repo, gateway, audit = FakeReminderRepository(), FakeNotificationGateway(), FakeAudit()
        tx = FakeTransaction(repo=repo, emitter=FakeEmitter(), audit=audit, gateway=gateway)
        svc, kwargs, reminder_id = self._pending_reminder(repo, gateway, audit, tx)
        org = kwargs["organization_id"].value
        job_key = kwargs["job_key"]

        asyncio_run(svc.send_reminder, reminder_id=reminder_id, organization_id=org, job_key=job_key)
        asyncio_run(svc.send_reminder, reminder_id=reminder_id, organization_id=org, job_key=job_key)

        # N4: a repeated send does NOT duplicate the notification request/event
        assert len(gateway.committed) == 1
        assert len(tx.emitter.sent) == 1
        assert len(audit.entries) == 2  # schedule + first send only

    def test_send_rejects_cancelled(self) -> None:
        repo, gateway, audit = FakeReminderRepository(), FakeNotificationGateway(), FakeAudit()
        tx = FakeTransaction(repo=repo, emitter=FakeEmitter(), audit=audit, gateway=gateway)
        svc, kwargs, reminder_id = self._pending_reminder(repo, gateway, audit, tx)
        org = kwargs["organization_id"].value
        asyncio_run(svc.cancel_reminder, reminder_id=reminder_id, organization_id=org, reason="stale", job_key=kwargs["job_key"])

        # a suppressed/cancelled reminder is never sent
        with pytest.raises(InvalidLifecycleTransition):
            asyncio_run(svc.send_reminder, reminder_id=reminder_id, organization_id=org, job_key=kwargs["job_key"])
        assert len(gateway.committed) == 0
        assert len(tx.emitter.sent) == 0

    def test_send_stale_concurrent_claim_rejected(self) -> None:
        """The CAS send transition IS the claim (I23/S5) — a concurrent worker
        that already claimed the send (row now SENT) rejects the stale attempt."""
        repo, gateway, audit = FakeReminderRepository(), FakeNotificationGateway(), FakeAudit()
        tx = FakeTransaction(repo=repo, emitter=FakeEmitter(), audit=audit, gateway=gateway)
        svc, kwargs, reminder_id = self._pending_reminder(repo, gateway, audit, tx)
        org = kwargs["organization_id"].value

        # simulate the race: another worker commits SENT between our read and CAS
        repo.on_send = lambda: repo.force_sent(reminder_id)

        with pytest.raises(InvalidLifecycleTransition):
            asyncio_run(svc.send_reminder, reminder_id=reminder_id, organization_id=org, job_key=kwargs["job_key"])
        # claim rejected → nothing committed, rollback
        assert len(gateway.committed) == 0
        assert len(tx.emitter.sent) == 0
        assert tx.rollbacks == 1
        assert repo.on_send is not None
        repo.on_send = None

    def test_send_not_found(self) -> None:
        svc = make_service()
        with pytest.raises(AutomationNotFound):
            asyncio_run(
                svc.send_reminder,
                reminder_id=uuid4(),
                organization_id=OrganizationId(uuid4()),
                job_key=IdempotencyKey.reminder_send(uuid4()),
            )


# --------------------------------------------------------------------------- #
# acknowledge (suppress)                                                      #
# --------------------------------------------------------------------------- #


class TestAcknowledge:
    def test_acknowledge_suppresses_and_emits_event(self) -> None:
        repo, audit = FakeReminderRepository(), FakeAudit()
        tx = FakeTransaction(repo=repo, emitter=FakeEmitter(), audit=audit, gateway=FakeNotificationGateway())
        svc = make_service(repo=repo, audit=audit, tx=tx)
        kwargs = make_schedule_kwargs()
        reminder_id = asyncio_run(schedule, svc, kwargs=kwargs)
        org = kwargs["organization_id"].value
        actor = SourceIdentity.user(uuid4())

        asyncio_run(svc.acknowledge, reminder_id=reminder_id, organization_id=org, acknowledged_by=actor, job_key=kwargs["job_key"])

        row = asyncio_run(repo.get, org, reminder_id)
        assert row is not None
        assert row.status == ReminderStatus.CANCELLED.value  # suppress = terminal CANCELLED
        assert row.cancelled_at is not None
        assert len(tx.emitter.acknowledged) == 1
        assert tx.emitter.acknowledged[0].event_type == EVENT_REMINDER_ACKNOWLEDGED
        assert tx.emitter.acknowledged[0].acknowledged_by == str(actor.actor_id)

    def test_acknowledge_repeat_stable_noop(self) -> None:
        repo, audit = FakeReminderRepository(), FakeAudit()
        tx = FakeTransaction(repo=repo, emitter=FakeEmitter(), audit=audit, gateway=FakeNotificationGateway())
        svc = make_service(repo=repo, audit=audit, tx=tx)
        kwargs = make_schedule_kwargs()
        reminder_id = asyncio_run(schedule, svc, kwargs=kwargs)
        org = kwargs["organization_id"].value
        actor = SourceIdentity.user(uuid4())

        asyncio_run(svc.acknowledge, reminder_id=reminder_id, organization_id=org, acknowledged_by=actor, job_key=kwargs["job_key"])
        asyncio_run(svc.acknowledge, reminder_id=reminder_id, organization_id=org, acknowledged_by=actor, job_key=kwargs["job_key"])

        # repeated suppress: stable no-op — no second event
        assert len(tx.emitter.acknowledged) == 1
        assert len(repo.cancel_calls) == 1

    def test_acknowledge_rejects_sent(self) -> None:
        repo = FakeReminderRepository()
        tx = FakeTransaction(repo=repo, emitter=FakeEmitter(), audit=FakeAudit(), gateway=FakeNotificationGateway())
        svc = make_service(repo=repo, tx=tx)
        kwargs = make_schedule_kwargs()
        reminder_id = asyncio_run(schedule, svc, kwargs=kwargs)
        org = kwargs["organization_id"].value
        repo.force_sent(reminder_id)

        with pytest.raises(InvalidLifecycleTransition):
            asyncio_run(
                svc.acknowledge,
                reminder_id=reminder_id,
                organization_id=org,
                acknowledged_by=SourceIdentity.user(uuid4()),
                job_key=kwargs["job_key"],
            )

    def test_acknowledge_rejects_invalid_actor(self) -> None:
        svc = make_service()
        kwargs = make_schedule_kwargs()
        reminder_id = asyncio_run(schedule, svc, kwargs=kwargs)
        with pytest.raises(InvalidActorIdentity):
            asyncio_run(
                svc.acknowledge,
                reminder_id=reminder_id,
                organization_id=kwargs["organization_id"].value,
                acknowledged_by=SourceIdentity(actor_type="user", actor_id=None),
                job_key=kwargs["job_key"],
            )


# --------------------------------------------------------------------------- #
# cancel                                                                      #
# --------------------------------------------------------------------------- #


class TestCancel:
    def test_cancel_cancels_with_audit_no_outbox_event(self) -> None:
        repo, audit = FakeReminderRepository(), FakeAudit()
        tx = FakeTransaction(repo=repo, emitter=FakeEmitter(), audit=audit, gateway=FakeNotificationGateway())
        svc = make_service(repo=repo, audit=audit, tx=tx)
        kwargs = make_schedule_kwargs()
        reminder_id = asyncio_run(schedule, svc, kwargs=kwargs)
        org = kwargs["organization_id"].value

        asyncio_run(svc.cancel_reminder, reminder_id=reminder_id, organization_id=org, reason="deal advanced", job_key=kwargs["job_key"])

        row = asyncio_run(repo.get, org, reminder_id)
        assert row is not None
        assert row.status == ReminderStatus.CANCELLED.value
        assert row.cancelled_at is not None
        # plan §5.3: cancel + log — one tx; NO outbox event
        assert len(tx.emitter.sent) == 0
        assert len(tx.emitter.acknowledged) == 0
        assert audit.entries[-1].event_name == REMINDER_CANCELLED_AUDIT
        assert audit.entries[-1].details["reason"] == "deal advanced"

    def test_cancel_repeat_stable_noop(self) -> None:
        repo, audit = FakeReminderRepository(), FakeAudit()
        tx = FakeTransaction(repo=repo, emitter=FakeEmitter(), audit=audit, gateway=FakeNotificationGateway())
        svc = make_service(repo=repo, audit=audit, tx=tx)
        kwargs = make_schedule_kwargs()
        reminder_id = asyncio_run(schedule, svc, kwargs=kwargs)
        org = kwargs["organization_id"].value

        asyncio_run(svc.cancel_reminder, reminder_id=reminder_id, organization_id=org, reason="stale", job_key=kwargs["job_key"])
        asyncio_run(svc.cancel_reminder, reminder_id=reminder_id, organization_id=org, reason="stale", job_key=kwargs["job_key"])

        assert len(repo.cancel_calls) == 1  # second cancel is a stable no-op
        assert sum(1 for e in audit.entries if e.event_name == REMINDER_CANCELLED_AUDIT) == 1

    def test_cancel_rejects_sent(self) -> None:
        repo = FakeReminderRepository()
        tx = FakeTransaction(repo=repo, emitter=FakeEmitter(), audit=FakeAudit(), gateway=FakeNotificationGateway())
        svc = make_service(repo=repo, tx=tx)
        kwargs = make_schedule_kwargs()
        reminder_id = asyncio_run(schedule, svc, kwargs=kwargs)
        org = kwargs["organization_id"].value
        repo.force_sent(reminder_id)

        with pytest.raises(InvalidLifecycleTransition):
            asyncio_run(svc.cancel_reminder, reminder_id=reminder_id, organization_id=org, reason="stale", job_key=kwargs["job_key"])


# --------------------------------------------------------------------------- #
# transaction atomicity + audit provenance                                    #
# --------------------------------------------------------------------------- #


class TestTransactionAndAudit:
    def test_send_rollback_removes_mutation_request_event_audit(self) -> None:
        repo, gateway, audit = FakeReminderRepository(), FakeNotificationGateway(), FakeAudit()
        emitter = FakeEmitter(raise_on_sent=True)  # outbox write fails mid-command
        tx = FakeTransaction(repo=repo, emitter=emitter, audit=audit, gateway=gateway)
        svc = make_service(repo=repo, gateway=gateway, emitter=emitter, audit=audit, tx=tx)
        kwargs = make_schedule_kwargs()
        reminder_id = asyncio_run(schedule, svc, kwargs=kwargs)
        org = kwargs["organization_id"].value
        commits_before = tx.commits  # 1 (schedule)

        with pytest.raises(RuntimeError):
            asyncio_run(svc.send_reminder, reminder_id=reminder_id, organization_id=org, job_key=kwargs["job_key"])

        # rollback removed the mutation + the notification request + the event
        row = asyncio_run(repo.get, org, reminder_id)
        assert row is not None
        assert row.status == ReminderStatus.PENDING.value  # still PENDING
        assert row.sent_at is None
        assert len(gateway.committed) == 0  # request rolled back
        assert len(emitter.sent) == 0  # event rolled back
        assert len(audit.entries) == 1  # only the schedule audit survives
        assert tx.commits == commits_before
        assert tx.rollbacks == 1

    def test_audit_entry_carries_org_aggregate_actor_state_reason(self) -> None:
        repo, audit = FakeReminderRepository(), FakeAudit()
        tx = FakeTransaction(repo=repo, emitter=FakeEmitter(), audit=audit, gateway=FakeNotificationGateway())
        svc = make_service(repo=repo, audit=audit, tx=tx)
        kwargs = make_schedule_kwargs()
        reminder_id = asyncio_run(schedule, svc, kwargs=kwargs)
        org = kwargs["organization_id"].value
        actor = SourceIdentity.user(uuid4())

        asyncio_run(svc.acknowledge, reminder_id=reminder_id, organization_id=org, acknowledged_by=actor, job_key=kwargs["job_key"])

        entry = audit.entries[-1]
        assert entry.event_name == EVENT_REMINDER_ACKNOWLEDGED
        assert entry.organization_id == org
        assert entry.details["reminder_id"] == str(reminder_id)  # aggregate
        assert entry.details["acknowledged_by"] == str(actor.actor_id)  # actor
        assert entry.details["cancelled_at"] is not None  # state result
        assert entry.occurred_at.tzinfo is not None  # I18


# --------------------------------------------------------------------------- #
# notification boundary DTO                                                   #
# --------------------------------------------------------------------------- #


class TestNotificationRequestBoundary:
    def test_dto_org_always_present_and_utc_requested_at(self) -> None:
        req = NotificationRequest(
            notification_type="reminder",
            organization_id=uuid4(),
            user_id=uuid4(),
            dedup_key="reminder:send:abc",
        )
        assert req.organization_id is not None
        assert req.requested_at is None  # optional — service always sets it

    def test_dto_rejects_naive_requested_at(self) -> None:
        with pytest.raises(UtcValidationError):
            NotificationRequest(
                notification_type="reminder",
                organization_id=uuid4(),
                requested_at=datetime(2026, 8, 10),
            )
