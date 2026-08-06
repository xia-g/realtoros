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
    EVENT_EXECUTION_PERMANENTLY_FAILED,
    EVENT_EXECUTION_RETRY_SCHEDULED,
    EVENT_EXECUTION_STARTED,
    EVENT_EXECUTION_SUCCEEDED,
    EVENT_TASK_ASSIGNED,
    ExecutionPermanentlyFailedEvent,
    ExecutionRetryScheduledEvent,
    ExecutionStartedEvent,
    ExecutionSucceededEvent,
    TaskAssignedEvent,
    TaskCancelledEvent,
    TaskCompletedEvent,
    TaskCreatedEvent,
    TaskExpiredEvent,
)
from backend.services.automation.execution_service import (
    ExecutionEventEmitter,
)
from backend.services.automation.ports import DealRef
from backend.services.automation.task_orchestrator import (
    PRODUCER,
    TASK_CANCELLED,
    TASK_COMPLETED,
    TASK_CREATED,
    TASK_EXPIRED,
    TaskEventEmitter,
    TransactionBoundary,
)

#: event_version for every task.* event (freeze §5.2: event_version=1; additive
#: fields only, version bump on breaking change — ADR-006 heritage).
EVENT_VERSION = 1

AGGREGATE_TYPE = "AutomationTask"


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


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
        ),
        *,
        causation_id: str | None,
        event_id: UUID | None,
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
                "aggregate_id": str(event.execution_id),
                "payload": json.dumps(envelope, sort_keys=True, default=str),
                "metadata": json.dumps(metadata, sort_keys=True, default=str),
            },
        )


class SQLAlchemyDealGateway:
    """Read-only deal snapshot for assignment (I24 sanctioned read path).

    SELECT only — never writes deals. ``None`` = unknown deal id (I28: no
    existence hint). Soft-deleted deals (``deleted_at`` set) are treated as
    unknown. The org snapshot is returned as-is (nullable); VALIDATION against
    the context org belongs to the AssignmentCandidateProvider.
    """

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_deal(self, deal_id: UUID) -> DealRef | None:
        result = await self._session.execute(
            text(
                """
                SELECT organization_id, created_by
                FROM deals
                WHERE id = :deal_id AND deleted_at IS NULL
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
            organization_id=UUID(org_raw) if org_raw is not None else None,
            created_by=UUID(created_by_raw) if created_by_raw is not None else None,
        )


class SQLAlchemyTransaction:
    """Transaction boundary over an AsyncSession (application services own the tx)."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def commit(self) -> None:
        await self._session.commit()

    async def rollback(self) -> None:
        await self._session.rollback()
