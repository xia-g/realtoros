"""Consumer Framework — base classes for event consumers.

Each consumer:
1. Checks dedup (app.consumer_dedup_log, RLS-bound to the event tenant)
   -> skip if already processed
2. Processes the event
3. Marks processed on success
4. On failure -> does NOT mark processed -> retry will pick it up

The canonical dedup table is tenant-scoped and enforced by forced RLS, so
dedup needs the event's tenant. An event that carries no tenant cannot be
recorded there; dedup is skipped (logged) and the event is processed — the
consumer's own idempotency must then hold on the data path.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Protocol
from uuid import UUID

from structlog import get_logger

from backend.core.integration_event import IntegrationEvent
from backend.repositories.consumer_state_repository import ConsumerStateRepository

logger = get_logger(__name__)


def _event_tenant_id(event: IntegrationEvent) -> "UUID | None":
    """Resolve the tenant of an event: metadata first, then payload.

    Uses the canonical ``tenant_id`` key, tolerating the legacy
    ``organization_id`` name still written by older producers.
    """
    sources = (event.metadata or {}, event.payload or {})
    for source in sources:
        for key in ("tenant_id", "organization_id"):
            value = source.get(key)
            if value:
                try:
                    return UUID(str(value))
                except (ValueError, AttributeError, TypeError):
                    continue
    return None


@dataclass(frozen=True)
class ConsumerResult:
    """Result of processing an event.

    Attributes:
        success: True if processing succeeded.
        error: Error message if failed.
        retryable: If False -> poison message -> dead letter.
    """

    success: bool
    error: str | None = None
    retryable: bool = True


class EventConsumer(Protocol):
    """Contract for event consumers.

    Each consumer MUST be idempotent.
    """

    async def consume(self, event: IntegrationEvent) -> ConsumerResult:
        """Process an integration event. Return success/failure."""
        ...


class BaseConsumer(ABC):
    """Base class for idempotent event consumers.

    Provides built-in dedup via ConsumerStateRepository.
    Subclasses implement _process() for actual business logic.
    """

    def __init__(self, consumer_name: str, dsn: str):
        self._consumer_name = consumer_name
        self._state_repo = ConsumerStateRepository(dsn)

    async def consume(self, event: IntegrationEvent) -> ConsumerResult:
        """Consume an event with idempotency guard.

        1. Check if already processed -> skip
        2. Process the event
        3. Mark processed on success
        4. On error -> don't mark processed -> retry picks it up
        """
        corr_id = (event.metadata or {}).get("correlation_id", "")
        document_id = str(event.aggregate_id) if event.aggregate_type == "document" else ""
        started_at = datetime.now(timezone.utc)
        tenant_id = _event_tenant_id(event)

        # 1. Dedup check
        if tenant_id is not None and self._state_repo.is_processed(
            self._consumer_name, event.event_id, tenant_id
        ):
            logger.debug(
                "consumer_duplicate_skipped",
                consumer=self._consumer_name,
                event_id=str(event.event_id),
                event_type=event.event_type,
                document_id=document_id,
                correlation_id=corr_id,
            )
            return ConsumerResult(success=True)

        # 2. Process
        try:
            await self._process(event)
            # 3. Mark processed
            if tenant_id is not None:
                self._state_repo.mark_processed(
                    self._consumer_name, event.event_id, tenant_id, event.event_type
                )
            else:
                logger.warning(
                    "consumer_dedup_skipped_no_tenant",
                    consumer=self._consumer_name,
                    event_id=str(event.event_id),
                    event_type=event.event_type,
                    reason="event_carries_no_tenant",
                )
            finished_at = datetime.now(timezone.utc)
            duration = (finished_at - started_at).total_seconds()
            logger.info(
                "consumer_processed",
                consumer=self._consumer_name,
                event_id=str(event.event_id),
                event_type=event.event_type,
                document_id=document_id,
                correlation_id=corr_id,
                started_at=started_at.isoformat(),
                finished_at=finished_at.isoformat(),
                duration=duration,
                result="success",
            )
            return ConsumerResult(success=True)
        except Exception as e:
            finished_at = datetime.now(timezone.utc)
            duration = (finished_at - started_at).total_seconds()
            logger.error(
                "consumer_failed",
                consumer=self._consumer_name,
                event_id=str(event.event_id),
                event_type=event.event_type,
                document_id=document_id,
                correlation_id=corr_id,
                started_at=started_at.isoformat(),
                finished_at=finished_at.isoformat(),
                duration=duration,
                result="failed",
                exception=str(e),
            )
            # 4. Error -> don't mark processed -> retry will pick it up
            return ConsumerResult(success=False, error=str(e), retryable=True)

    @abstractmethod
    async def _process(self, event: IntegrationEvent) -> None:
        """Actual business logic for processing the event.

        Subclasses implement this.
        If it raises, the event will be retried.
        """
        ...
