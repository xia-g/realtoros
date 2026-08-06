"""ReminderService — S3 application service owning ``automation_reminders``.

Stdlib-only application service (contracts.py S3). Implements the frozen
``ReminderService`` Protocol (``schedule_reminder`` / ``send_reminder`` /
``acknowledge`` / ``cancel_reminder``) — freeze §4.2 lifecycle
(PENDING → SENT / CANCELLED, CAS I23), plan §5.3.

Design rules (mirroring TaskOrchestratorService / AssignmentService, freeze
§2/§3):

- Dependencies are PORTS (repositories.py ``AutomationReminderRepository`` /
  ports.py ``NotificationGateway`` / ``AuditWriter`` / ``Clock``) plus the
  local ``ReminderEventEmitter`` seam (writes ``reminder.sent`` /
  ``reminder.acknowledged`` into the Transactional Outbox, I10, in the SAME
  transaction). No infra/config imports; commit/rollback owned HERE
  (repositories flush only).
- One command = one transaction: reminder mutation + outbox event + audit
  (+ notification request on send) commit atomically; any failure rolls back
  and propagates.
- Idempotency (ID5/N4): a duplicate ``job_key`` schedule returns the EXISTING
  reminder id with no second event/audit; a repeated send/acknowledge/cancel
  against the terminal state is a stable no-op (commit, no event, no write).
- Claim semantics (I23/S5): the frozen schema (freeze §4.2) has NO claim
  columns — the atomic send transition ``CAS status='PENDING' AND sent_at IS
  NULL`` IS the claim (rowcount=1 = claim acquired). There is no
  prepare/mark-triggered split in v1: a worker that crashes mid-send rolls
  back its transaction and the row stays PENDING, so the next tick
  re-claims it (deferred-claim behavior is documented, not implemented).
  Stale/concurrent send attempts (status already SENT/CANCELLED) are
  rejected deterministically via ``InvalidLifecycleTransition``.
- Notification boundary (plan §14, N1–N4): ``send_reminder`` builds a
  ``NotificationRequest`` (ports.py) with the resolved recipient
  (``recipient_user_id`` — never hardcoded), the reminder as the source
  aggregate, deal/task refs, ``template_key`` derived from ``reminder_type``,
  a stable ``dedup_key`` (``reminder:send:{reminder_id}``) and I4
  causation/correlation — written by ``NotificationGateway.create_request``
  in the SAME transaction as the PENDING → SENT transition. A repeated send
  command does NOT create a duplicate request.
- Events: ONLY the frozen contracts.py events — ``reminder.sent`` and
  ``reminder.acknowledged`` (freeze §5.2). Scheduling emits no outbox event
  (plan §5.3: creation is audit-only); cancel is audit-only
  (``reminder.acknowledged`` is the suppress event).
- Validation: actor identity (ADR-054 §2.9 — USER actors carry users.id,
  SYSTEM_USER_ID is never an actor), UTC-only datetimes (I18), org snapshot
  required (I17).
"""

from __future__ import annotations

from datetime import datetime
from typing import Protocol, runtime_checkable
from uuid import UUID

from backend.services.automation.contracts import (
    EVENT_REMINDER_ACKNOWLEDGED,
    EVENT_REMINDER_SENT,
    ReminderAcknowledgedEvent,
    ReminderSentEvent,
)
from backend.services.automation.domain.enums import ReminderStatus
from backend.services.automation.domain.primitives import (
    ActorType,
    CausationId,
    CorrelationId,
    IdempotencyKey,
    OrganizationId,
    SourceIdentity,
    require_utc_aware,
)
from backend.services.automation.errors import (
    AutomationNotFound,
    InvalidActorIdentity,
    InvalidLifecycleTransition,
    SourceOrganizationMissing,
)
from backend.services.automation.ports import (
    AuditEntry,
    AuditWriter,
    Clock,
    NotificationGateway,
    NotificationRequest,
    UTCClock,
)
from backend.services.automation.repositories import (
    AutomationReminderRepository,
    ReminderRecord,
)
from backend.services.automation.task_orchestrator import TransactionBoundary

#: Audit-only event name for reminder scheduling — creation emits NO outbox
#: event (plan §5.3: creation is audit + INSERT only).
REMINDER_SCHEDULED_AUDIT = "reminder.scheduled"

#: Audit-only event name for manual cancel — cancel is a log-only transition
#: (plan §5.3); suppress/acknowledge is the evented path.
REMINDER_CANCELLED_AUDIT = "reminder.cancelled"

#: Notification ``notification_type`` for reminder sends (delivery channels
#: are outside Automation, B5.6+; template selection via ``template_key``).
NOTIFICATION_TYPE_REMINDER = "reminder"


@runtime_checkable
class ReminderEventEmitter(Protocol):
    """Writes ``reminder.sent`` / ``reminder.acknowledged`` into ``event_outbox``
    (Transactional Outbox, I10).

    The emitter INSERTs in the caller's transaction — it never commits; the
    ReminderService owns the transaction boundary. ``causation_id`` is the
    immediate cause (trigger event id / job key) preserved in outbox metadata
    (I4).
    """

    async def emit_sent(
        self, event: ReminderSentEvent, *, causation_id: str | None = None
    ) -> None: ...

    async def emit_acknowledged(
        self, event: ReminderAcknowledgedEvent, *, causation_id: str | None = None
    ) -> None: ...


def _org_uuid(organization_id: OrganizationId | UUID | None) -> UUID | None:
    """Normalize the org snapshot value object to a plain UUID."""
    if organization_id is None:
        return None
    if isinstance(organization_id, OrganizationId):
        return organization_id.value
    return organization_id


class ReminderService:
    """S3 ``ReminderService`` — application entry point for ``automation_reminders``.

    Implements the frozen contracts.py ``ReminderService`` Protocol. Sole
    writer of the reminder lifecycle (freeze §3 S3). One command = one
    transaction.
    """

    def __init__(
        self,
        *,
        reminder_repository: AutomationReminderRepository,
        notification_gateway: NotificationGateway,
        event_emitter: ReminderEventEmitter,
        audit_writer: AuditWriter,
        transaction: TransactionBoundary,
        clock: Clock | None = None,
        system_user_id: UUID | None = None,
    ) -> None:
        self._reminders = reminder_repository
        self._notifications = notification_gateway
        self._emitter = event_emitter
        self._audit = audit_writer
        self._tx = transaction
        self._clock = clock or UTCClock()
        self._system_user_id = system_user_id

    # ------------------------------------------------------------------ #
    # S3 — schedule (None → PENDING)                                      #
    # ------------------------------------------------------------------ #

    async def schedule_reminder(
        self,
        *,
        reminder_type: str,
        deal_id: UUID,
        organization_id: OrganizationId,
        recipient_user_id: UUID,
        send_at: datetime,
        trigger_event_type: str,
        trigger_event_id: UUID,
        correlation_id: CorrelationId,
        causation_id: CausationId,
        job_key: IdempotencyKey,
        task_id: UUID | None = None,
    ) -> UUID:
        """Create a PENDING reminder (org snapshot I17; job_key UNIQUE ID5).

        Idempotent: a duplicate ``job_key`` returns the EXISTING reminder id
        with no second event / audit / write (stable duplicate result, ID5).
        No outbox event on creation (plan §5.3) — audit-only.

        Raises:
            SourceOrganizationMissing: no organization snapshot (I17).
            UtcValidationError: ``send_at`` is naive (I18).
            OrganizationMismatch: the referenced task belongs to a different
                org than the reminder org (parent-child org rule, plan §11.2;
                enforced by the repository).
            DuplicateCommand: repository UNIQUE(job_key) backstop (ID5).
        """
        try:
            org = _org_uuid(organization_id)
            if org is None:
                raise SourceOrganizationMissing(
                    details={"reason": "schedule_reminder_without_org"}
                )
            # I18: naive datetimes are rejected — UTC enforced.
            send_at = require_utc_aware(send_at, what="send_at")

            # ID5: deterministic job_key — duplicate returns the existing reminder.
            existing = await self._reminders.find_by_job_key(org, job_key.value)
            if existing is not None and existing.id is not None:
                await self._tx.commit()
                return existing.id

            record = ReminderRecord(
                organization_id=org,
                job_key=job_key.value,
                reminder_type=reminder_type,
                deal_id=deal_id,
                task_id=task_id,
                recipient_user_id=recipient_user_id,
                send_at=send_at,
                status=ReminderStatus.PENDING.value,
            )
            created = await self._reminders.create(record)
            now = self._clock.now()
            await self._audit.write(
                AuditEntry(
                    event_name=REMINDER_SCHEDULED_AUDIT,
                    occurred_at=now,
                    deal_id=deal_id,
                    organization_id=org,
                    details={
                        "reminder_id": str(created.id),
                        "job_key": job_key.value,
                        "reminder_type": reminder_type,
                        "recipient_user_id": str(recipient_user_id),
                        "send_at": created.send_at.isoformat(),
                        "task_id": str(task_id) if task_id is not None else None,
                        "trigger_event_type": trigger_event_type,
                        "trigger_event_id": str(trigger_event_id),
                        "correlation_id": str(correlation_id),
                        "causation_id": str(causation_id),
                    },
                )
            )
            await self._tx.commit()
            assert created.id is not None
            return created.id
        except Exception:
            await self._tx.rollback()
            raise

    # ------------------------------------------------------------------ #
    # S3 — send (PENDING → SENT; the atomic claim)                        #
    # ------------------------------------------------------------------ #

    async def send_reminder(
        self,
        *,
        reminder_id: UUID,
        organization_id: OrganizationId,
        job_key: IdempotencyKey,
    ) -> None:
        """PENDING → SENT (CAS ``status='PENDING' AND sent_at IS NULL``, I23).

        The CAS transition IS the claim (plan §5.3/S5): rowcount=1 = this
        command acquired the send; a concurrent/stale send on an already
        SENT/CANCELLED reminder is rejected deterministically. In the SAME
        transaction: the send transition + the notification request
        (``NotificationGateway``, dedup key = ``job_key``) + ``reminder.sent``
        + audit. Idempotent: an already-SENT reminder is a stable no-op (no
        second request / event / write).

        Raises:
            AutomationNotFound: reminder not found under the org (I28).
            InvalidLifecycleTransition: reminder is not PENDING (already
                sent, cancelled/acknowledged — a suppressed reminder is never
                sent).
        """
        try:
            org = _org_uuid(organization_id)
            assert org is not None
            current = await self._reminders.get(org, reminder_id)
            if current is None:
                raise AutomationNotFound("automation_reminder", reminder_id)
            if current.status == ReminderStatus.SENT.value:
                # Idempotent retry (N4): no second request, event, or write.
                await self._tx.commit()
                return
            if current.status != ReminderStatus.PENDING.value:
                raise InvalidLifecycleTransition(
                    "automation_reminder",
                    current.status,
                    ReminderStatus.SENT.value,
                )
            now = self._clock.now()
            updated = await self._reminders.send(org, reminder_id, sent_at=now)
            # S3 contract guarantees a resolved recipient at creation (frozen
            # Protocol requires recipient_user_id; N3) — never re-resolved or
            # hardcoded at send time.
            assert current.recipient_user_id is not None
            notification_request_id = await self._notifications.create_request(
                self._build_notification_request(
                    current,
                    job_key=job_key,
                    now=now,
                )
            )
            await self._emitter.emit_sent(
                ReminderSentEvent(
                    event_type=EVENT_REMINDER_SENT,
                    organization_id=org,
                    correlation_id=str(job_key),
                    occurred_at=now,
                    reminder_id=reminder_id,
                    deal_id=current.deal_id,
                    channel=None,
                    recipient_user_id=current.recipient_user_id,
                    sent_at=now,
                ),
                causation_id=str(job_key),
            )
            await self._audit.write(
                AuditEntry(
                    event_name=EVENT_REMINDER_SENT,
                    occurred_at=now,
                    deal_id=current.deal_id,
                    organization_id=org,
                    details={
                        "reminder_id": str(reminder_id),
                        "job_key": job_key.value,
                        "reminder_type": current.reminder_type,
                        "recipient_user_id": str(current.recipient_user_id)
                        if current.recipient_user_id is not None
                        else None,
                        "sent_at": updated.sent_at.isoformat() if updated.sent_at else None,
                        "notification_request_id": str(notification_request_id),
                        "dedup_key": job_key.value,
                    },
                )
            )
            await self._tx.commit()
        except Exception:
            await self._tx.rollback()
            raise

    # ------------------------------------------------------------------ #
    # S3 — acknowledge / suppress (PENDING → CANCELLED + event)           #
    # ------------------------------------------------------------------ #

    async def acknowledge(
        self,
        *,
        reminder_id: UUID,
        organization_id: OrganizationId,
        acknowledged_by: SourceIdentity,
        job_key: IdempotencyKey,
    ) -> None:
        """Suppress/acknowledge a PENDING reminder (CAS; emits ``reminder.acknowledged``).

        The frozen lifecycle has no separate SUPPRESSED state (freeze §4.2) —
        acknowledge moves PENDING → CANCELLED (the terminal suppressed state)
        with the ``reminder.acknowledged`` outbox event (freeze §13 suppress
        reminder → ``reminder.acknowledged``). Idempotent: an already
        CANCELLED reminder is a stable no-op (no second event).

        Raises:
            AutomationNotFound: reminder not found under the org (I28).
            InvalidActorIdentity: ``acknowledged_by`` is not a valid identity
                (ADR-054 §2.9).
            InvalidLifecycleTransition: reminder is not PENDING (an already
                SENT reminder cannot be suppressed).
        """
        try:
            org = _org_uuid(organization_id)
            assert org is not None
            current = await self._reminders.get(org, reminder_id)
            if current is None:
                raise AutomationNotFound("automation_reminder", reminder_id)
            self._validate_actor(acknowledged_by)
            if current.status == ReminderStatus.CANCELLED.value:
                # Idempotent retry: repeated suppress is a stable no-op.
                await self._tx.commit()
                return
            if current.status != ReminderStatus.PENDING.value:
                raise InvalidLifecycleTransition(
                    "automation_reminder",
                    current.status,
                    ReminderStatus.CANCELLED.value,
                )
            now = self._clock.now()
            updated = await self._reminders.cancel(org, reminder_id, cancelled_at=now)
            acknowledged_by_str = (
                str(acknowledged_by.actor_id)
                if acknowledged_by.actor_id is not None
                else acknowledged_by.source
            )
            await self._emitter.emit_acknowledged(
                ReminderAcknowledgedEvent(
                    event_type=EVENT_REMINDER_ACKNOWLEDGED,
                    organization_id=org,
                    correlation_id=str(job_key),
                    occurred_at=now,
                    reminder_id=reminder_id,
                    acknowledged_by=acknowledged_by_str,
                    at=now,
                ),
                causation_id=str(job_key),
            )
            await self._audit.write(
                AuditEntry(
                    event_name=EVENT_REMINDER_ACKNOWLEDGED,
                    occurred_at=now,
                    deal_id=current.deal_id,
                    organization_id=org,
                    details={
                        "reminder_id": str(reminder_id),
                        "job_key": job_key.value,
                        "acknowledged_by": acknowledged_by_str,
                        "cancelled_at": updated.cancelled_at.isoformat()
                        if updated.cancelled_at
                        else None,
                    },
                )
            )
            await self._tx.commit()
        except Exception:
            await self._tx.rollback()
            raise

    # ------------------------------------------------------------------ #
    # S3 — cancel (PENDING → CANCELLED, log-only)                         #
    # ------------------------------------------------------------------ #

    async def cancel_reminder(
        self,
        *,
        reminder_id: UUID,
        organization_id: OrganizationId,
        reason: str,
        job_key: IdempotencyKey,
    ) -> None:
        """PENDING → CANCELLED (CAS; deal advanced or stale > grace 24h, M8).

        Log-only transition (plan §5.3: cancel + лог — one tx; NO outbox
        event — ``reminder.acknowledged`` is the suppress event). Idempotent:
        an already CANCELLED reminder is a stable no-op.

        Raises:
            AutomationNotFound: reminder not found under the org (I28).
            InvalidLifecycleTransition: reminder is not PENDING (an already
                SENT reminder cannot be cancelled).
        """
        try:
            org = _org_uuid(organization_id)
            assert org is not None
            current = await self._reminders.get(org, reminder_id)
            if current is None:
                raise AutomationNotFound("automation_reminder", reminder_id)
            if current.status == ReminderStatus.CANCELLED.value:
                # Idempotent retry: repeated cancel is a stable no-op.
                await self._tx.commit()
                return
            if current.status != ReminderStatus.PENDING.value:
                raise InvalidLifecycleTransition(
                    "automation_reminder",
                    current.status,
                    ReminderStatus.CANCELLED.value,
                )
            now = self._clock.now()
            updated = await self._reminders.cancel(org, reminder_id, cancelled_at=now)
            await self._audit.write(
                AuditEntry(
                    event_name=REMINDER_CANCELLED_AUDIT,
                    occurred_at=now,
                    deal_id=current.deal_id,
                    organization_id=org,
                    details={
                        "reminder_id": str(reminder_id),
                        "job_key": job_key.value,
                        "reminder_type": current.reminder_type,
                        "reason": reason,
                        "cancelled_at": updated.cancelled_at.isoformat()
                        if updated.cancelled_at
                        else None,
                    },
                )
            )
            await self._tx.commit()
        except Exception:
            await self._tx.rollback()
            raise

    # ------------------------------------------------------------------ #
    # helpers                                                             #
    # ------------------------------------------------------------------ #

    def _build_notification_request(
        self,
        record: ReminderRecord,
        *,
        job_key: IdempotencyKey,
        now: datetime,
    ) -> NotificationRequest:
        """Build the stable notification boundary DTO (plan §14, N1–N4).

        Recipient = the reminder's RESOLVED ``recipient_user_id`` (N3) — never
        hardcoded, never re-resolved at send time. ``dedup_key`` = the send
        job_key (``reminder:send:{reminder_id}``, ID1/N4) so a repeated send
        command cannot produce a duplicate request. ``correlation_id`` /
        ``causation_id`` propagate from the send job key (I4).
        """
        return NotificationRequest(
            notification_type=NOTIFICATION_TYPE_REMINDER,
            organization_id=record.organization_id,
            user_id=record.recipient_user_id,
            title=f"Reminder: {record.reminder_type}",
            body=None,
            payload={
                "reminder_id": str(record.id) if record.id is not None else None,
                "reminder_type": record.reminder_type,
                "send_at": record.send_at.isoformat(),
            },
            source_aggregate_type="reminder",
            source_aggregate_id=record.id,
            deal_id=record.deal_id,
            task_id=record.task_id,
            workflow_id=None,  # reserved — no workflow linkage in v1 (freeze W1)
            template_key=f"reminder.{record.reminder_type.lower()}",
            dedup_key=job_key.value,
            causation_id=str(job_key),
            correlation_id=str(job_key),
            requested_at=now,
        )

    def _validate_actor(self, identity: SourceIdentity) -> None:
        """ADR-054 §2.9: USER actors carry users.id; SYSTEM_USER_ID is never an
        actor identity (no fake membership/actor rows)."""
        if identity.actor_type == ActorType.USER and identity.actor_id is None:
            raise InvalidActorIdentity(
                "USER actor requires actor_id (users.id)"
            )
        if (
            identity.actor_id is not None
            and identity.actor_id == self._system_user_id
        ):
            raise InvalidActorIdentity(
                "SYSTEM_USER_ID is never an actor identity (ADR-054 §2.9)"
            )
