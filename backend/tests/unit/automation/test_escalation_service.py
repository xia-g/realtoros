"""Unit tests — EscalationService (B5 S3 EscalationService core).

Fake repository / notification gateway / emitter / audit / transaction — the
service owns the transaction boundary (commit/rollback; repositories flush
only). The fakes are two-phase (pending writes become visible ONLY on commit)
so one-command-one-transaction atomicity is observable at unit level: a
notification/outbox failure rolls back BOTH the escalation mutation and the
request/event.

Coverage (frozen surface — freeze §4.3/§5.2, plan §5.4):

- trigger: TRIGGERED create + notification request (stable boundary DTO,
  recipient = resolved escalated_to_user_id, never hardcoded) +
  escalation.triggered + audit — one tx; duplicate job_key → existing id, no
  second event/request/audit; org-less → SourceOrganizationMissing (I17);
  all emitted timestamps UTC (I18)
- resolve: TRIGGERED → RESOLVED CAS + escalation.resolved + audit; repeat →
  stable no-op (no second event); DISMISSED → rejected; stale concurrent
  claim (CAS conflict) → rejected + rollback; not found; invalid actor
- dismiss: TRIGGERED → DISMISSED CAS + escalation.resolved(DISMISSED) +
  audit; repeat → stable no-op; RESOLVED → rejected
- transaction: outbox failure rolls back mutation + request + event + audit
- audit: org/aggregate/actor/state/reason provenance
- frozen Protocol compat + NotificationRequest boundary DTO contract

NOT covered (deliberately absent from the frozen surface): cancel / obsolete /
retryable/permanent failure states and claim columns — EscalationStatus is
exactly TRIGGERED/RESOLVED/DISMISSED (freeze §4.3); no such events exist in
freeze §5.2.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest

from backend.services.automation.contracts import (
    EVENT_ESCALATION_RESOLVED,
    EVENT_ESCALATION_TRIGGERED,
    EscalationService as EscalationServiceProtocol,
)
from backend.services.automation.domain.enums import EscalationStatus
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
    SourceOrganizationMissing,
)
from backend.services.automation.escalation_service import (
    NOTIFICATION_TYPE_ESCALATION,
    RESOLUTION_TYPE_DISMISSED,
    EscalationService,
)
from backend.services.automation.ports import AuditEntry, NotificationRequest
from backend.services.automation.repositories import EscalationRecord


def utc_now_aware() -> datetime:
    return utc_now()


def asyncio_run(fn, *args, **kwargs):
    return asyncio.run(fn(*args, **kwargs))


# --------------------------------------------------------------------------- #
# fakes (two-phase: writes land in _pending, visible only on commit)          #
# --------------------------------------------------------------------------- #


class FakeEscalationRepository:
    """Two-phase AutomationEscalationRepository — mirrors the real adapter CAS."""

    def __init__(self) -> None:
        self._rows: dict[str, EscalationRecord] = {}
        self._pending: dict[str, EscalationRecord] = {}
        self.create_calls: list[EscalationRecord] = []
        self.resolve_calls: list[tuple[UUID, UUID]] = []
        self.dismiss_calls: list[tuple[UUID, UUID]] = []
        #: optional hook invoked INSIDE resolve() right before the CAS check —
        #: simulates a concurrent worker resolving the escalation mid-flight.
        self.on_resolve: object | None = None

    def seed(self, record: EscalationRecord) -> None:
        self._rows[str(record.id)] = record

    def force_resolved(self, escalation_id: UUID, *, at: datetime | None = None) -> None:
        """Simulate another worker committing RESOLVED behind our back (CAS race)."""
        row = self._rows[str(escalation_id)]
        self._rows[str(escalation_id)] = replace(
            row, status=EscalationStatus.RESOLVED.value, resolved_at=at or utc_now_aware()
        )

    def apply_pending(self) -> None:
        self._rows.update(self._pending)
        self._pending.clear()

    def discard_pending(self) -> None:
        self._pending.clear()

    async def get(self, organization_id: UUID, escalation_id: UUID) -> EscalationRecord | None:
        row = self._rows.get(str(escalation_id))
        if row is None or row.organization_id != organization_id:
            return None
        return row

    async def find_by_job_key(self, organization_id: UUID, job_key: str) -> EscalationRecord | None:
        for row in self._rows.values():
            if row.organization_id == organization_id and row.job_key == job_key:
                return row
        return None

    async def create(self, record: EscalationRecord) -> EscalationRecord:
        self.create_calls.append(record)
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

    async def resolve(
        self, organization_id: UUID, escalation_id: UUID, *, resolved_at: datetime
    ) -> EscalationRecord:
        self.resolve_calls.append((organization_id, escalation_id))
        if self.on_resolve is not None:
            self.on_resolve()  # type: ignore[operator]
        row = self._rows.get(str(escalation_id))
        if row is None or row.organization_id != organization_id:
            raise AutomationNotFound("automation_escalation", escalation_id)
        if row.status != EscalationStatus.TRIGGERED.value:
            raise InvalidLifecycleTransition(
                "automation_escalation", row.status, EscalationStatus.RESOLVED.value
            )
        updated = replace(
            row,
            status=EscalationStatus.RESOLVED.value,
            resolved_at=resolved_at,
            updated_at=utc_now_aware(),
        )
        self._pending[str(escalation_id)] = updated
        return updated

    async def dismiss(
        self, organization_id: UUID, escalation_id: UUID, *, resolved_at: datetime
    ) -> EscalationRecord:
        self.dismiss_calls.append((organization_id, escalation_id))
        row = self._rows.get(str(escalation_id))
        if row is None or row.organization_id != organization_id:
            raise AutomationNotFound("automation_escalation", escalation_id)
        if row.status != EscalationStatus.TRIGGERED.value:
            raise InvalidLifecycleTransition(
                "automation_escalation", row.status, EscalationStatus.DISMISSED.value
            )
        updated = replace(
            row,
            status=EscalationStatus.DISMISSED.value,
            resolved_at=resolved_at,
            updated_at=utc_now_aware(),
        )
        self._pending[str(escalation_id)] = updated
        return updated

    async def list(self, *args, **kwargs):  # pragma: no cover
        return None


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
    """Two-phase EscalationEventEmitter: outbox writes commit only with the tx."""

    raise_on_triggered: bool = False
    _pending_triggered: list = field(default_factory=list)
    _pending_resolved: list = field(default_factory=list)
    triggered: list = field(default_factory=list)
    resolved: list = field(default_factory=list)

    async def emit_triggered(self, event, *, causation_id=None):
        if self.raise_on_triggered:
            raise RuntimeError("outbox write failed")
        self._pending_triggered.append(event)

    async def emit_resolved(self, event, *, causation_id=None):
        self._pending_resolved.append(event)

    def apply_pending(self) -> None:
        self.triggered.extend(self._pending_triggered)
        self.resolved.extend(self._pending_resolved)
        self._pending_triggered.clear()
        self._pending_resolved.clear()

    def discard_pending(self) -> None:
        self._pending_triggered.clear()
        self._pending_resolved.clear()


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

    repo: FakeEscalationRepository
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
    repo: FakeEscalationRepository | None = None,
    gateway: FakeNotificationGateway | None = None,
    emitter: FakeEmitter | None = None,
    audit: FakeAudit | None = None,
    tx: FakeTransaction | None = None,
    now: datetime | None = None,
) -> EscalationService:
    """Build the service — when a ``tx`` is given, its fakes are the SAME
    objects the transaction applies (one-command-one-transaction observable)."""
    if tx is None:
        repo = repo or FakeEscalationRepository()
        gateway = gateway or FakeNotificationGateway()
        emitter = emitter or FakeEmitter()
        audit = audit or FakeAudit()
        tx = FakeTransaction(repo=repo, emitter=emitter, audit=audit, gateway=gateway)
    else:
        repo = repo or tx.repo
        gateway = gateway or tx.gateway
        emitter = emitter or tx.emitter
        audit = audit or tx.audit
    return EscalationService(
        escalation_repository=repo,
        notification_gateway=gateway,
        event_emitter=emitter,
        audit_writer=audit,
        transaction=tx,
        clock=_FixedClock(now),
    )


def make_trigger_kwargs(**overrides) -> dict:
    deal_id = uuid4()
    trigger_event_id = uuid4()
    base = dict(
        deal_id=deal_id,
        organization_id=OrganizationId(uuid4()),
        level=1,
        trigger_event_id=trigger_event_id,
        correlation_id=CorrelationId(uuid4()),
        causation_id=CausationId(uuid4()),
        escalated_to_user_id=uuid4(),
        job_key=IdempotencyKey.escalation(deal_id, "stage-a", 1, trigger_event_id),
    )
    base.update(overrides)
    return base


async def trigger(svc: EscalationService, *, kwargs: dict | None = None, **overrides) -> UUID:
    """Trigger an escalation — pass a captured ``kwargs`` dict (org UUID stability)."""
    if kwargs is None:
        kwargs = make_trigger_kwargs(**overrides)
    return await svc.trigger_escalation(**kwargs)


def _resolve_kwargs(escalation_id: UUID, org: UUID, **overrides) -> dict:
    base = dict(
        escalation_id=escalation_id,
        organization_id=org,
        resolution_type="RESOLVED",
        resolved_by=SourceIdentity.user(uuid4()),
        notes=None,
        job_key=IdempotencyKey(f"escalation:resolve:{escalation_id}"),
    )
    base.update(overrides)
    return base


def _dismiss_kwargs(escalation_id: UUID, org: UUID, **overrides) -> dict:
    base = dict(
        escalation_id=escalation_id,
        organization_id=org,
        dismissed_by=SourceIdentity.user(uuid4()),
        notes=None,
        job_key=IdempotencyKey(f"escalation:resolve:{escalation_id}"),
    )
    base.update(overrides)
    return base


# --------------------------------------------------------------------------- #
# protocol compat                                                             #
# --------------------------------------------------------------------------- #


class TestProtocolCompat:
    def test_service_satisfies_frozen_protocol(self) -> None:
        svc = make_service()
        assert isinstance(svc, EscalationServiceProtocol)


# --------------------------------------------------------------------------- #
# trigger                                                                     #
# --------------------------------------------------------------------------- #


class TestTrigger:
    def test_trigger_creates_triggered_escalation_with_event_request_audit(self) -> None:
        repo, gateway, audit = FakeEscalationRepository(), FakeNotificationGateway(), FakeAudit()
        tx = FakeTransaction(repo=repo, emitter=FakeEmitter(), audit=audit, gateway=gateway)
        svc = make_service(repo=repo, gateway=gateway, audit=audit, tx=tx)
        kwargs = make_trigger_kwargs()
        escalation_id = asyncio_run(trigger, svc, kwargs=kwargs)
        org = kwargs["organization_id"].value

        row = asyncio_run(repo.get, org, escalation_id)
        assert row is not None
        assert row.status == EscalationStatus.TRIGGERED.value
        assert row.level == 1
        assert row.deal_id == kwargs["deal_id"]
        assert row.escalated_to_user_id == kwargs["escalated_to_user_id"]
        assert row.triggered_at is not None  # I18
        # one notification request + one event + one audit + one commit
        assert len(gateway.committed) == 1
        assert len(tx.emitter.triggered) == 1
        assert tx.emitter.triggered[0].event_type == EVENT_ESCALATION_TRIGGERED
        assert len(audit.entries) == 1
        assert audit.entries[0].event_name == EVENT_ESCALATION_TRIGGERED
        assert tx.commits == 1
        assert tx.rollbacks == 0

    def test_trigger_duplicate_job_key_returns_existing_no_second_event(self) -> None:
        repo, gateway, audit = FakeEscalationRepository(), FakeNotificationGateway(), FakeAudit()
        tx = FakeTransaction(repo=repo, emitter=FakeEmitter(), audit=audit, gateway=gateway)
        svc = make_service(repo=repo, gateway=gateway, audit=audit, tx=tx)
        kwargs = make_trigger_kwargs()
        first = asyncio_run(trigger, svc, kwargs=kwargs)
        second = asyncio_run(trigger, svc, kwargs=kwargs)

        assert second == first
        assert len(repo.create_calls) == 1
        assert len(gateway.committed) == 1  # no duplicate request (N4)
        assert len(tx.emitter.triggered) == 1  # no second event
        assert len(audit.entries) == 1  # no second audit on duplicate

    def test_trigger_requires_org(self) -> None:
        repo = FakeEscalationRepository()
        svc = make_service(repo=repo)
        kwargs = make_trigger_kwargs(organization_id=None)
        with pytest.raises(SourceOrganizationMissing):
            asyncio_run(trigger, svc, kwargs=kwargs)
        assert len(repo.create_calls) == 0

    def test_trigger_notification_request_boundary_fields(self) -> None:
        repo, gateway, audit = FakeEscalationRepository(), FakeNotificationGateway(), FakeAudit()
        tx = FakeTransaction(repo=repo, emitter=FakeEmitter(), audit=audit, gateway=gateway)
        svc = make_service(repo=repo, gateway=gateway, audit=audit, tx=tx)
        kwargs = make_trigger_kwargs()
        escalation_id = asyncio_run(trigger, svc, kwargs=kwargs)
        org = kwargs["organization_id"].value

        req = gateway.committed[0]
        # org ALWAYS present; recipient = resolved user at creation, never hardcoded
        assert req.organization_id == org
        assert req.user_id == kwargs["escalated_to_user_id"]
        assert req.notification_type == NOTIFICATION_TYPE_ESCALATION
        # source aggregate refs
        assert req.source_aggregate_type == "escalation"
        assert req.source_aggregate_id == escalation_id
        assert req.deal_id == kwargs["deal_id"]
        assert req.task_id is None
        assert req.workflow_id is None  # reserved — no workflow linkage in v1 (W1)
        # template + payload
        assert req.template_key == "escalation.level1"
        assert req.payload["escalation_id"] == str(escalation_id)
        # stable dedup key (N4 = trigger job_key, ID1) + I4 traceability + UTC
        assert req.dedup_key == kwargs["job_key"].value
        assert req.causation_id == str(kwargs["causation_id"])
        assert req.correlation_id == str(kwargs["correlation_id"])
        assert req.requested_at is not None
        assert req.requested_at.tzinfo is not None  # I18

    def test_trigger_all_emitted_timestamps_utc(self) -> None:
        """I18: no naive datetimes anywhere — event/audit/request/record are
        all UTC-aware (the frozen trigger surface has no datetime input; the
        clock is the only time source)."""
        repo, gateway, audit = FakeEscalationRepository(), FakeNotificationGateway(), FakeAudit()
        tx = FakeTransaction(repo=repo, emitter=FakeEmitter(), audit=audit, gateway=gateway)
        svc = make_service(repo=repo, gateway=gateway, audit=audit, tx=tx)
        kwargs = make_trigger_kwargs()
        escalation_id = asyncio_run(trigger, svc, kwargs=kwargs)
        org = kwargs["organization_id"].value

        row = asyncio_run(repo.get, org, escalation_id)
        assert row is not None
        assert row.triggered_at.tzinfo is not None
        assert row.created_at.tzinfo is not None
        assert tx.emitter.triggered[0].occurred_at.tzinfo is not None
        assert audit.entries[0].occurred_at.tzinfo is not None
        assert gateway.committed[0].requested_at.tzinfo is not None
        assert gateway.committed[0].requested_at.utcoffset() == timezone.utc.utcoffset(None)

    def test_trigger_without_recipient_allowed_no_hardcoded_fallback(self) -> None:
        """N3: no resolved recipient → user_id stays None — no system-user
        inference in S4 (ADR-054 §2.9)."""
        repo, gateway = FakeEscalationRepository(), FakeNotificationGateway()
        tx = FakeTransaction(repo=repo, emitter=FakeEmitter(), audit=FakeAudit(), gateway=gateway)
        svc = make_service(repo=repo, gateway=gateway, tx=tx)
        kwargs = make_trigger_kwargs(escalated_to_user_id=None)
        escalation_id = asyncio_run(trigger, svc, kwargs=kwargs)

        assert escalation_id is not None
        assert gateway.committed[0].user_id is None  # no hardcoded recipient


# --------------------------------------------------------------------------- #
# resolve                                                                     #
# --------------------------------------------------------------------------- #


class TestResolve:
    def _triggered(self, repo, gateway, audit, tx):
        svc = make_service(repo=repo, gateway=gateway, audit=audit, tx=tx)
        kwargs = make_trigger_kwargs()
        escalation_id = asyncio_run(trigger, svc, kwargs=kwargs)
        return svc, kwargs, escalation_id

    def test_resolve_transitions_resolved_with_event_audit(self) -> None:
        repo, gateway, audit = FakeEscalationRepository(), FakeNotificationGateway(), FakeAudit()
        tx = FakeTransaction(repo=repo, emitter=FakeEmitter(), audit=audit, gateway=gateway)
        svc, kwargs, escalation_id = self._triggered(repo, gateway, audit, tx)
        org = kwargs["organization_id"].value
        actor = SourceIdentity.user(uuid4())

        asyncio_run(
            svc.resolve,
            **_resolve_kwargs(escalation_id, org, resolved_by=actor),
        )

        row = asyncio_run(repo.get, org, escalation_id)
        assert row is not None
        assert row.status == EscalationStatus.RESOLVED.value
        assert row.resolved_at is not None
        assert len(tx.emitter.resolved) == 1
        event = tx.emitter.resolved[0]
        assert event.event_type == EVENT_ESCALATION_RESOLVED
        assert event.resolution_type == "RESOLVED"
        assert event.resolved_by == str(actor.actor_id)
        assert len(audit.entries) == 2  # trigger + resolve
        assert audit.entries[1].event_name == EVENT_ESCALATION_RESOLVED

    def test_resolve_repeat_stable_noop(self) -> None:
        repo, gateway, audit = FakeEscalationRepository(), FakeNotificationGateway(), FakeAudit()
        tx = FakeTransaction(repo=repo, emitter=FakeEmitter(), audit=audit, gateway=gateway)
        svc, kwargs, escalation_id = self._triggered(repo, gateway, audit, tx)
        org = kwargs["organization_id"].value

        asyncio_run(svc.resolve, **_resolve_kwargs(escalation_id, org))
        asyncio_run(svc.resolve, **_resolve_kwargs(escalation_id, org))

        assert len(tx.emitter.resolved) == 1  # no second event
        assert len(repo.resolve_calls) == 1  # second resolve is a stable no-op

    def test_resolve_rejects_dismissed(self) -> None:
        repo, gateway, audit = FakeEscalationRepository(), FakeNotificationGateway(), FakeAudit()
        tx = FakeTransaction(repo=repo, emitter=FakeEmitter(), audit=audit, gateway=gateway)
        svc, kwargs, escalation_id = self._triggered(repo, gateway, audit, tx)
        org = kwargs["organization_id"].value

        asyncio_run(svc.dismiss, **_dismiss_kwargs(escalation_id, org))

        # a DISMISSED escalation cannot be resolved (frozen transitions, no reopen)
        with pytest.raises(InvalidLifecycleTransition):
            asyncio_run(svc.resolve, **_resolve_kwargs(escalation_id, org))
        assert len(tx.emitter.resolved) == 1  # only the dismiss event

    def test_resolve_stale_concurrent_claim_rejected(self) -> None:
        """The CAS resolve transition IS the claim (I23/S5) — a concurrent
        worker that already resolved the escalation rejects the stale attempt."""
        repo, gateway, audit = FakeEscalationRepository(), FakeNotificationGateway(), FakeAudit()
        tx = FakeTransaction(repo=repo, emitter=FakeEmitter(), audit=audit, gateway=gateway)
        svc, kwargs, escalation_id = self._triggered(repo, gateway, audit, tx)
        org = kwargs["organization_id"].value

        # simulate the race: another worker commits RESOLVED between our read and CAS
        repo.on_resolve = lambda: repo.force_resolved(escalation_id)

        with pytest.raises(InvalidLifecycleTransition):
            asyncio_run(svc.resolve, **_resolve_kwargs(escalation_id, org))
        # claim rejected → nothing committed, rollback
        assert len(tx.emitter.resolved) == 0
        assert tx.rollbacks == 1
        repo.on_resolve = None

    def test_resolve_not_found(self) -> None:
        svc = make_service()
        with pytest.raises(AutomationNotFound):
            asyncio_run(
                svc.resolve,
                **_resolve_kwargs(uuid4(), uuid4()),
            )

    def test_resolve_cross_org_not_found(self) -> None:
        """I28: org-scoped get-by-id — a caller from another org gets the same
        result as an unknown id (no cross-org exposure)."""
        repo, gateway, audit = FakeEscalationRepository(), FakeNotificationGateway(), FakeAudit()
        tx = FakeTransaction(repo=repo, emitter=FakeEmitter(), audit=audit, gateway=gateway)
        svc, kwargs, escalation_id = self._triggered(repo, gateway, audit, tx)
        other_org = uuid4()  # NOT the escalation's org

        with pytest.raises(AutomationNotFound):
            asyncio_run(svc.resolve, **_resolve_kwargs(escalation_id, other_org))
        assert tx.rollbacks == 1

    def test_resolve_rejects_invalid_actor(self) -> None:
        repo, gateway, audit = FakeEscalationRepository(), FakeNotificationGateway(), FakeAudit()
        tx = FakeTransaction(repo=repo, emitter=FakeEmitter(), audit=audit, gateway=gateway)
        svc, kwargs, escalation_id = self._triggered(repo, gateway, audit, tx)
        org = kwargs["organization_id"].value

        with pytest.raises(InvalidActorIdentity):
            asyncio_run(
                svc.resolve,
                **_resolve_kwargs(
                    escalation_id, org, resolved_by=SourceIdentity(actor_type="user", actor_id=None)
                ),
            )


# --------------------------------------------------------------------------- #
# dismiss                                                                     #
# --------------------------------------------------------------------------- #


class TestDismiss:
    def _triggered(self, repo, gateway, audit, tx):
        svc = make_service(repo=repo, gateway=gateway, audit=audit, tx=tx)
        kwargs = make_trigger_kwargs()
        escalation_id = asyncio_run(trigger, svc, kwargs=kwargs)
        return svc, kwargs, escalation_id

    def test_dismiss_transitions_dismissed_emits_resolved_dismissed(self) -> None:
        repo, gateway, audit = FakeEscalationRepository(), FakeNotificationGateway(), FakeAudit()
        tx = FakeTransaction(repo=repo, emitter=FakeEmitter(), audit=audit, gateway=gateway)
        svc, kwargs, escalation_id = self._triggered(repo, gateway, audit, tx)
        org = kwargs["organization_id"].value
        actor = SourceIdentity.user(uuid4())

        asyncio_run(
            svc.dismiss,
            **_dismiss_kwargs(escalation_id, org, dismissed_by=actor),
        )

        row = asyncio_run(repo.get, org, escalation_id)
        assert row is not None
        assert row.status == EscalationStatus.DISMISSED.value
        assert row.resolved_at is not None
        # plan §5.4: dismiss emits escalation.resolved(resolution_type=DISMISSED)
        assert len(tx.emitter.resolved) == 1
        event = tx.emitter.resolved[0]
        assert event.event_type == EVENT_ESCALATION_RESOLVED
        assert event.resolution_type == RESOLUTION_TYPE_DISMISSED
        assert event.resolved_by == str(actor.actor_id)
        assert audit.entries[-1].details["resolution_type"] == RESOLUTION_TYPE_DISMISSED

    def test_dismiss_repeat_stable_noop(self) -> None:
        repo, gateway, audit = FakeEscalationRepository(), FakeNotificationGateway(), FakeAudit()
        tx = FakeTransaction(repo=repo, emitter=FakeEmitter(), audit=audit, gateway=gateway)
        svc, kwargs, escalation_id = self._triggered(repo, gateway, audit, tx)
        org = kwargs["organization_id"].value

        asyncio_run(svc.dismiss, **_dismiss_kwargs(escalation_id, org))
        asyncio_run(svc.dismiss, **_dismiss_kwargs(escalation_id, org))

        assert len(tx.emitter.resolved) == 1  # no second event
        assert len(repo.dismiss_calls) == 1  # second dismiss is a stable no-op

    def test_dismiss_rejects_resolved(self) -> None:
        repo, gateway, audit = FakeEscalationRepository(), FakeNotificationGateway(), FakeAudit()
        tx = FakeTransaction(repo=repo, emitter=FakeEmitter(), audit=audit, gateway=gateway)
        svc, kwargs, escalation_id = self._triggered(repo, gateway, audit, tx)
        org = kwargs["organization_id"].value

        asyncio_run(svc.resolve, **_resolve_kwargs(escalation_id, org))

        # a RESOLVED escalation cannot be dismissed (frozen transitions)
        with pytest.raises(InvalidLifecycleTransition):
            asyncio_run(svc.dismiss, **_dismiss_kwargs(escalation_id, org))
        assert len(tx.emitter.resolved) == 1  # only the resolve event


# --------------------------------------------------------------------------- #
# transaction atomicity + audit provenance                                    #
# --------------------------------------------------------------------------- #


class TestTransactionAndAudit:
    def test_trigger_rollback_removes_mutation_request_event_audit(self) -> None:
        repo, gateway, audit = FakeEscalationRepository(), FakeNotificationGateway(), FakeAudit()
        emitter = FakeEmitter(raise_on_triggered=True)  # outbox write fails mid-command
        tx = FakeTransaction(repo=repo, emitter=emitter, audit=audit, gateway=gateway)
        svc = make_service(repo=repo, gateway=gateway, emitter=emitter, audit=audit, tx=tx)
        kwargs = make_trigger_kwargs()
        org = kwargs["organization_id"].value

        with pytest.raises(RuntimeError):
            asyncio_run(trigger, svc, kwargs=kwargs)

        # rollback removed the mutation + the notification request + the event
        assert asyncio_run(repo.find_by_job_key, org, kwargs["job_key"].value) is None
        assert len(gateway.committed) == 0  # request rolled back
        assert len(emitter.triggered) == 0  # event rolled back
        assert len(audit.entries) == 0  # audit rolled back
        assert tx.commits == 0
        assert tx.rollbacks == 1

    def test_audit_entry_carries_org_aggregate_actor_state_reason(self) -> None:
        repo, gateway, audit = FakeEscalationRepository(), FakeNotificationGateway(), FakeAudit()
        tx = FakeTransaction(repo=repo, emitter=FakeEmitter(), audit=audit, gateway=gateway)
        svc, kwargs, escalation_id = self._triggered(repo, gateway, audit, tx)
        org = kwargs["organization_id"].value
        actor = SourceIdentity.user(uuid4())

        asyncio_run(
            svc.resolve,
            **_resolve_kwargs(escalation_id, org, resolved_by=actor, notes="resolved by manager"),
        )

        entry = audit.entries[-1]
        assert entry.event_name == EVENT_ESCALATION_RESOLVED
        assert entry.organization_id == org  # org
        assert entry.details["escalation_id"] == str(escalation_id)  # aggregate
        assert entry.details["resolved_by"] == str(actor.actor_id)  # actor
        assert entry.details["resolution_type"] == "RESOLVED"  # state/result
        assert entry.details["notes"] == "resolved by manager"  # reason
        assert entry.occurred_at.tzinfo is not None  # I18

    def _triggered(self, repo, gateway, audit, tx):
        svc = make_service(repo=repo, gateway=gateway, audit=audit, tx=tx)
        kwargs = make_trigger_kwargs()
        escalation_id = asyncio_run(trigger, svc, kwargs=kwargs)
        return svc, kwargs, escalation_id


# --------------------------------------------------------------------------- #
# notification boundary DTO                                                   #
# --------------------------------------------------------------------------- #


class TestNotificationRequestBoundary:
    def test_dto_org_always_present_and_utc_requested_at(self) -> None:
        req = NotificationRequest(
            notification_type=NOTIFICATION_TYPE_ESCALATION,
            organization_id=uuid4(),
            user_id=uuid4(),
            dedup_key="escalation:deal:stage:1:event",
        )
        assert req.organization_id is not None
        assert req.requested_at is None  # optional — service always sets it

    def test_dto_rejects_naive_requested_at(self) -> None:
        with pytest.raises(UtcValidationError):
            NotificationRequest(
                notification_type=NOTIFICATION_TYPE_ESCALATION,
                organization_id=uuid4(),
                requested_at=datetime(2026, 8, 10),
            )
