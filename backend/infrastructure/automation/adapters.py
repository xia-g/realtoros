"""SQLAlchemy adapters — Automation outbox event emitter, DealGateway, transaction.

Infrastructure layer (allowed to import SQLAlchemy). Implements the stdlib-only
seams consumed by the application services:

- ``SQLAlchemyAutomationTaskEventEmitter`` — the ``TaskEventEmitter`` Protocol
  (``task_orchestrator.py``): writes task.* payloads into ``event_outbox`` via
  raw SQL in the CALLER's transaction (Transactional Outbox, I10). The INSERT
  is idempotent per event_id (``ON CONFLICT (id) DO UPDATE``) — a retried
  emission cannot duplicate a row (replay-safe). Never commits.
- ``SQLAlchemyDealGateway`` — the ``DealGateway`` port (``ports.py``): read-only
  deal snapshot (org + created_by) for assignment resolution (I24 sanctioned
  read path; SELECT only, no writes).
- ``SQLAlchemyTransaction`` — the ``TransactionBoundary`` Protocol: commit /
  rollback on the AsyncSession (application services own the tx, repositories
  flush only).

Envelope (freeze §5.2): event_id, event_type, occurred_at, organization_id,
correlation_id (+ causation_id in metadata), producer, event_version. Payload
mirrors the frozen event DTOs (contracts.py) with deterministic serialization
(``sort_keys=True``).
"""

from __future__ import annotations

import json
from dataclasses import asdict
from datetime import datetime, timezone
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.services.automation.contracts import (
    EVENT_DEAD_LETTER_CREATED,
    EVENT_ESCALATION_RESOLVED,
    EVENT_ESCALATION_TRIGGERED,
    EVENT_EXECUTION_PERMANENTLY_FAILED,
    EVENT_EXECUTION_RECOVERED,
    EVENT_EXECUTION_RETRY_SCHEDULED,
    EVENT_EXECUTION_STARTED,
    EVENT_EXECUTION_SUCCEEDED,
    EVENT_REMINDER_ACKNOWLEDGED,
    EVENT_REMINDER_SENT,
    EVENT_TASK_ASSIGNED,
    DeadLetterCreatedEvent,
    EscalationResolvedEvent,
    EscalationTriggeredEvent,
    ExecutionPermanentlyFailedEvent,
    ExecutionRecoveredEvent,
    ExecutionRetryScheduledEvent,
    ExecutionStartedEvent,
    ExecutionSucceededEvent,
    ReminderAcknowledgedEvent,
    ReminderSentEvent,
    TaskAssignedEvent,
    TaskCancelledEvent,
    TaskCompletedEvent,
    TaskCreatedEvent,
    TaskExpiredEvent,
)
from backend.services.automation.execution_service import (
    ExecutionEventEmitter,
)
from backend.services.automation.notification_events import (
    EVENT_NOTIFICATION_CANCELLED,
    EVENT_NOTIFICATION_CLAIMED,
    EVENT_NOTIFICATION_PERMANENTLY_FAILED,
    EVENT_NOTIFICATION_RETRY_SCHEDULED,
    EVENT_NOTIFICATION_SENT,
    NOTIFICATION_EVENT_VERSION,
    NotificationCancelledEvent,
    NotificationClaimedEvent,
    NotificationPermanentlyFailedEvent,
    NotificationRetryScheduledEvent,
    NotificationSentEvent,
)
from backend.services.automation.ports import AuditEntry, DealRef
from backend.services.automation.task_orchestrator import (
    PRODUCER,
    TASK_CANCELLED,
    TASK_COMPLETED,
    TASK_CREATED,
    TASK_EXPIRED,
    TaskEventEmitter,
    TransactionBoundary,
)
from structlog import get_logger

#: event_version for every task.* event (freeze §5.2: event_version=1; additive
#: fields only, version bump on breaking change — ADR-006 heritage).
EVENT_VERSION = 1

AGGREGATE_TYPE = "AutomationTask"


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _as_uuid(value) -> UUID | None:
    """Coerce driver output to ``UUID`` (asyncpg returns its own UUID type)."""
    if value is None or isinstance(value, UUID):
        return value
    return UUID(str(value))


class SQLAlchemyAutomationTaskEventEmitter:
    """Writes task.* events into ``event_outbox`` (I10) — flush only, never commits."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def emit_created(
        self,
        event: TaskCreatedEvent,
        *,
        causation_id: str | None = None,
        event_id: UUID | None = None,
    ) -> None:
        await self._emit(TASK_CREATED, event, causation_id=causation_id, event_id=event_id)

    async def emit_completed(
        self,
        event: TaskCompletedEvent,
        *,
        causation_id: str | None = None,
        event_id: UUID | None = None,
    ) -> None:
        await self._emit(TASK_COMPLETED, event, causation_id=causation_id, event_id=event_id)

    async def emit_cancelled(
        self,
        event: TaskCancelledEvent,
        *,
        causation_id: str | None = None,
        event_id: UUID | None = None,
    ) -> None:
        await self._emit(TASK_CANCELLED, event, causation_id=causation_id, event_id=event_id)

    async def emit_expired(
        self,
        event: TaskExpiredEvent,
        *,
        causation_id: str | None = None,
        event_id: UUID | None = None,
    ) -> None:
        await self._emit(TASK_EXPIRED, event, causation_id=causation_id, event_id=event_id)

    async def emit_assigned(
        self,
        event: TaskAssignedEvent,
        *,
        causation_id: str | None = None,
        event_id: UUID | None = None,
    ) -> None:
        """Write ``task.assigned`` (S2 AssignmentService) into the same outbox.

        Idempotent per event_id (``ON CONFLICT (id) DO UPDATE``) — a retried
        emission cannot duplicate a row (replay-safe).
        """
        await self._emit(
            EVENT_TASK_ASSIGNED, event, causation_id=causation_id, event_id=event_id
        )

    # ------------------------------------------------------------------ #
    # internals                                                          #
    # ------------------------------------------------------------------ #

    async def _emit(
        self,
        event_type: str,
        event: (
            TaskCreatedEvent
            | TaskCompletedEvent
            | TaskCancelledEvent
            | TaskExpiredEvent
            | TaskAssignedEvent
        ),
        *,
        causation_id: str | None,
        event_id: UUID | None,
    ) -> None:
        occurred_at = _now_utc()
        # event_id is caller-supplied ONLY for replay (idempotent re-emission);
        # normal emissions mint a fresh id.
        eid = event_id or uuid4()
        envelope = asdict(event)
        metadata = {
            "event_version": EVENT_VERSION,
            "producer": PRODUCER,
            "aggregate_type": AGGREGATE_TYPE,
            "correlation_id": event.correlation_id,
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
                "aggregate_type": AGGREGATE_TYPE,
                "aggregate_id": str(event.task_id),
                "payload": json.dumps(envelope, sort_keys=True, default=str),
                "metadata": json.dumps(metadata, sort_keys=True, default=str),
            },
        )


class StructlogAuditWriter:
    """Production ``AuditWriter`` (plan §11.2): audit = structlog event + metric.

    No dedicated audit table — the structlog pipeline (JSON to stdout) is the
    sink. Entry fields are bound as event kwargs; the metric name mirrors the
    event_name (``automation.audit.<event_name>`` style, flat counter) when a
    metrics collector is wired. Never raises: a logging failure must not abort
    the caller's transaction (audit is best-effort observability).
    """

    def __init__(self, metrics: object | None = None) -> None:
        self._logger = get_logger("automation.audit")
        self._metrics = metrics

    async def write(self, entry: AuditEntry) -> None:
        try:
            self._logger.info(
                entry.event_name,
                occurred_at=entry.occurred_at.isoformat(),
                organization_id=str(entry.organization_id) if entry.organization_id else None,
                deal_id=str(entry.deal_id) if entry.deal_id else None,
                trigger_event_id=str(entry.trigger_event_id) if entry.trigger_event_id else None,
                **(entry.details or {}),
            )
            if self._metrics is not None and hasattr(self._metrics, "increment"):
                self._metrics.increment(f"audit.{entry.event_name}")
        except Exception:  # noqa: BLE001 — audit must never break the caller's tx
            self._logger.exception("audit_write_failed", event_name=entry.event_name)


class SQLAlchemyAutomationExecutionEventEmitter:
    """Writes ``execution.*`` lifecycle events into ``event_outbox`` (I10, S6 part 2).

    Flush-only, never commits — the AutomationExecutionService owns the
    transaction boundary (the finalize + event + audit commit atomically).
    Idempotent per event_id (``ON CONFLICT (id) DO UPDATE``) — a retried
    emission cannot duplicate a row (replay-safe, event_id preservation).
    """

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def emit_started(
        self,
        event: ExecutionStartedEvent,
        *,
        causation_id: str | None = None,
        event_id: UUID | None = None,
    ) -> None:
        await self._emit(EVENT_EXECUTION_STARTED, event, causation_id=causation_id, event_id=event_id)

    async def emit_succeeded(
        self,
        event: ExecutionSucceededEvent,
        *,
        causation_id: str | None = None,
        event_id: UUID | None = None,
    ) -> None:
        await self._emit(EVENT_EXECUTION_SUCCEEDED, event, causation_id=causation_id, event_id=event_id)

    async def emit_retry_scheduled(
        self,
        event: ExecutionRetryScheduledEvent,
        *,
        causation_id: str | None = None,
        event_id: UUID | None = None,
    ) -> None:
        await self._emit(EVENT_EXECUTION_RETRY_SCHEDULED, event, causation_id=causation_id, event_id=event_id)

    async def emit_permanently_failed(
        self,
        event: ExecutionPermanentlyFailedEvent,
        *,
        causation_id: str | None = None,
        event_id: UUID | None = None,
    ) -> None:
        await self._emit(EVENT_EXECUTION_PERMANENTLY_FAILED, event, causation_id=causation_id, event_id=event_id)

    async def emit_recovered(
        self,
        event: ExecutionRecoveredEvent,
        *,
        causation_id: str | None = None,
        event_id: UUID | None = None,
    ) -> None:
        """Write ``execution.recovered`` (S8 recovery) into the same outbox."""
        await self._emit(EVENT_EXECUTION_RECOVERED, event, causation_id=causation_id, event_id=event_id)

    async def emit_dead_letter_created(
        self,
        event: DeadLetterCreatedEvent,
        *,
        causation_id: str | None = None,
        event_id: UUID | None = None,
    ) -> None:
        """Write ``dead_letter.created`` (S8 R2) into the same outbox.

        The outbox ``aggregate_id`` is the DEAD LETTER row (the event's own
        aggregate); ``event.execution_id`` may be the sentinel ``UUID(int=0)``
        when the writer had no execution row (system/other producers) and is
        NOT a stable aggregate id.
        """
        await self._emit(
            EVENT_DEAD_LETTER_CREATED,
            event,
            causation_id=causation_id,
            event_id=event_id,
            aggregate_id=event.dead_letter_id,
        )

    # ------------------------------------------------------------------ #
    # internals                                                          #
    # ------------------------------------------------------------------ #

    async def _emit(
        self,
        event_type: str,
        event: (
            ExecutionStartedEvent
            | ExecutionSucceededEvent
            | ExecutionRetryScheduledEvent
            | ExecutionPermanentlyFailedEvent
            | ExecutionRecoveredEvent
            | DeadLetterCreatedEvent
        ),
        *,
        causation_id: str | None,
        event_id: UUID | None,
        aggregate_id: UUID | None = None,
    ) -> None:
        eid = event_id or uuid4()
        envelope = asdict(event)
        metadata = {
            "event_version": EVENT_VERSION,
            "producer": PRODUCER,
            "aggregate_type": "AutomationJobExecution",
            "correlation_id": event.correlation_id,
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
                "aggregate_type": "AutomationJobExecution",
                "aggregate_id": str(aggregate_id or event.execution_id),
                "payload": json.dumps(envelope, sort_keys=True, default=str),
                "metadata": json.dumps(metadata, sort_keys=True, default=str),
            },
        )


class SQLAlchemyAutomationReminderEventEmitter:
    """Writes ``reminder.sent`` / ``reminder.acknowledged`` into ``event_outbox``
    (I10, S3) in the CALLER's transaction — flush-only, never commits.

    Implements the frozen ``ReminderEventEmitter`` seam (reminder_service.py):
    the ReminderService owns the transaction boundary (send/acknowledge +
    event + audit commit atomically). ``causation_id`` is the immediate cause
    (send/acknowledge job key) preserved in outbox metadata (I4). Idempotency
    for repeated commands lives at the SERVICE level (SENT/CANCELLED stable
    no-op) — a transition emits its event exactly once.
    """

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def emit_sent(
        self, event: ReminderSentEvent, *, causation_id: str | None = None
    ) -> None:
        await self._emit(
            EVENT_REMINDER_SENT,
            event,
            causation_id=causation_id,
            aggregate_id=event.reminder_id,
        )

    async def emit_acknowledged(
        self, event: ReminderAcknowledgedEvent, *, causation_id: str | None = None
    ) -> None:
        await self._emit(
            EVENT_REMINDER_ACKNOWLEDGED,
            event,
            causation_id=causation_id,
            aggregate_id=event.reminder_id,
        )

    # ------------------------------------------------------------------ #
    # internals                                                          #
    # ------------------------------------------------------------------ #

    async def _emit(
        self,
        event_type: str,
        event: ReminderSentEvent | ReminderAcknowledgedEvent,
        *,
        causation_id: str | None,
        aggregate_id: UUID,
    ) -> None:
        metadata = {
            "event_version": EVENT_VERSION,
            "producer": PRODUCER,
            "aggregate_type": "AutomationReminder",
            "correlation_id": event.correlation_id,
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
                "id": str(uuid4()),
                "event_type": event_type,
                "aggregate_type": "AutomationReminder",
                "aggregate_id": str(aggregate_id),
                "payload": json.dumps(asdict(event), sort_keys=True, default=str),
                "metadata": json.dumps(metadata, sort_keys=True, default=str),
            },
        )


class SQLAlchemyAutomationEscalationEventEmitter:
    """Writes ``escalation.triggered`` / ``escalation.resolved`` into
    ``event_outbox`` (I10, S4) in the CALLER's transaction — flush-only.

    Implements the frozen ``EscalationEventEmitter`` seam
    (escalation_service.py); the EscalationService owns the transaction
    boundary. ``causation_id`` is the immediate cause (I4). Idempotency for
    repeated commands lives at the SERVICE level (job_key duplicate / terminal
    state stable no-op).
    """

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def emit_triggered(
        self, event: EscalationTriggeredEvent, *, causation_id: str | None = None
    ) -> None:
        await self._emit(
            EVENT_ESCALATION_TRIGGERED,
            event,
            causation_id=causation_id,
            aggregate_id=event.escalation_id,
        )

    async def emit_resolved(
        self, event: EscalationResolvedEvent, *, causation_id: str | None = None
    ) -> None:
        await self._emit(
            EVENT_ESCALATION_RESOLVED,
            event,
            causation_id=causation_id,
            aggregate_id=event.escalation_id,
        )

    # ------------------------------------------------------------------ #
    # internals                                                          #
    # ------------------------------------------------------------------ #

    async def _emit(
        self,
        event_type: str,
        event: EscalationTriggeredEvent | EscalationResolvedEvent,
        *,
        causation_id: str | None,
        aggregate_id: UUID,
    ) -> None:
        metadata = {
            "event_version": EVENT_VERSION,
            "producer": PRODUCER,
            "aggregate_type": "AutomationEscalation",
            "correlation_id": event.correlation_id,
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
                "id": str(uuid4()),
                "event_type": event_type,
                "aggregate_type": "AutomationEscalation",
                "aggregate_id": str(aggregate_id),
                "payload": json.dumps(asdict(event), sort_keys=True, default=str),
                "metadata": json.dumps(metadata, sort_keys=True, default=str),
            },
        )


class SQLAlchemyNotificationDeliveryEventEmitter:
    """Writes ``notification.*`` delivery events into ``event_outbox`` (I10, ND4).

    Flush-only, never commits — the ``NotificationDeliveryService`` owns the
    transaction boundary (ack events + attempt CAS + parent CAS commit
    atomically; the claimed event commits in the service's short second
    transaction). Implements the frozen ``NotificationDeliveryEventEmitter``
    seam (notification_events.py). Idempotent per event_id
    (``ON CONFLICT (id) DO UPDATE``) — a retried emission cannot duplicate a
    row (replay-safe). ``aggregate_type`` is ``Notification`` (the delivery
    request is the aggregate); ``aggregate_id`` is the notification id.
    event_version=1 (freeze §5.2 — additive fields only).
    """

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def emit_claimed(
        self, event: NotificationClaimedEvent, *, causation_id: str | None = None
    ) -> None:
        await self._emit(
            EVENT_NOTIFICATION_CLAIMED, event, causation_id=causation_id
        )

    async def emit_sent(
        self, event: NotificationSentEvent, *, causation_id: str | None = None
    ) -> None:
        await self._emit(EVENT_NOTIFICATION_SENT, event, causation_id=causation_id)

    async def emit_retry_scheduled(
        self,
        event: NotificationRetryScheduledEvent,
        *,
        causation_id: str | None = None,
    ) -> None:
        await self._emit(
            EVENT_NOTIFICATION_RETRY_SCHEDULED, event, causation_id=causation_id
        )

    async def emit_permanently_failed(
        self,
        event: NotificationPermanentlyFailedEvent,
        *,
        causation_id: str | None = None,
    ) -> None:
        await self._emit(
            EVENT_NOTIFICATION_PERMANENTLY_FAILED, event, causation_id=causation_id
        )

    async def emit_cancelled(
        self, event: NotificationCancelledEvent, *, causation_id: str | None = None
    ) -> None:
        await self._emit(
            EVENT_NOTIFICATION_CANCELLED, event, causation_id=causation_id
        )

    # ------------------------------------------------------------------ #
    # internals                                                          #
    # ------------------------------------------------------------------ #

    async def _emit(
        self,
        event_type: str,
        event: (
            NotificationClaimedEvent
            | NotificationSentEvent
            | NotificationRetryScheduledEvent
            | NotificationPermanentlyFailedEvent
            | NotificationCancelledEvent
        ),
        *,
        causation_id: str | None,
    ) -> None:
        metadata = {
            "event_version": NOTIFICATION_EVENT_VERSION,
            "producer": PRODUCER,
            "aggregate_type": "Notification",
            "correlation_id": event.correlation_id,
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
                "id": str(event.event_id),
                "event_type": event_type,
                "aggregate_type": "Notification",
                "aggregate_id": str(event.notification_id),
                "payload": json.dumps(asdict(event), sort_keys=True, default=str),
                "metadata": json.dumps(metadata, sort_keys=True, default=str),
            },
        )


class SQLAlchemyDealGateway:
    """Read-only deal snapshot for assignment (I24 sanctioned read path).

    SELECT only — never writes deals. ``None`` = unknown deal id (I28: no
    existence hint). Soft-deleted deals (``deleted_at`` set) are treated as
    unknown. The org snapshot is returned as-is (nullable); VALIDATION against
    the context org belongs to the AssignmentCandidateProvider.

    Canonical ``app.deals`` carries ``tenant_id`` (NOT NULL) and no
    ``organization_id``; the organization is read from ``app.organizations``
    through ``tenant_id`` — the two UUID spaces are distinct, so a tenant id is
    never substituted for an organization id. ``uq_organizations_tenant``
    (unique per tenant where ``deleted_at IS NULL``) makes the join at most one
    row. ``NULL`` therefore means "the tenant has no active organization yet",
    which is the only org-less deal state the canonical schema allows.
    """

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_deal(self, deal_id: UUID) -> DealRef | None:
        result = await self._session.execute(
            text(
                """
                SELECT o.organization_id, d.created_by
                FROM app.deals d
                LEFT JOIN app.organizations o
                       ON o.tenant_id = d.tenant_id
                      AND o.deleted_at IS NULL
                WHERE d.deal_id = :deal_id
                  AND d.deleted_at IS NULL
                """
            ),
            {"deal_id": str(deal_id)},
        )
        row = result.first()
        if row is None:
            return None
        org_raw, created_by_raw = row
        return DealRef(
            deal_id=deal_id,
            organization_id=_as_uuid(org_raw),
            created_by=_as_uuid(created_by_raw),
        )


class SQLAlchemyTransaction:
    """Transaction boundary over an AsyncSession (application services own the tx)."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def commit(self) -> None:
        await self._session.commit()

    async def rollback(self) -> None:
        await self._session.rollback()
