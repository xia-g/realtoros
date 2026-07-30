"""TimelineConsumer — consumes deal.status_changed → deal_timeline_events.

B1 Phase 1.5: Records every status change as a timeline event
for the deal's audit trail.

Key design points:
  - Extends BaseConsumer — inherits idempotent dedup via ConsumerStateRepository
  - Uses SQLAlchemy async session (consistent with DealService pattern)
  - Writes DealTimelineEvent rows with old_status/new_status/reason/actor in metadata JSONB
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy.ext.asyncio import async_sessionmaker
from structlog import get_logger

from backend.core.integration_event import IntegrationEvent
from backend.infrastructure.consumer_base import BaseConsumer
from backend.models.deal_timeline_event import DealTimelineEvent

logger = get_logger(__name__)


class DealTimelineConsumer(BaseConsumer):
    """Consumes deal.status_changed → records to deal_timeline_events.

    Fields recorded:
      - deal_id → deal_timeline_events.deal_id
      - event_type → "status_changed"
      - source_component → "timeline_consumer"
      - title → "Status changed: {old} → {new}"
      - description → human-readable reason
      - metadata → {old_status, new_status, old_stage, new_stage, reason, actor}
    """

    consumer_name = "deal_timeline"

    def __init__(
        self,
        dsn: str,
        session_factory: async_sessionmaker,
    ) -> None:
        super().__init__(consumer_name=self.consumer_name, dsn=dsn)
        self._session_factory = session_factory

    async def _process(self, event: IntegrationEvent) -> None:
        """Process a deal.status_changed event.

        Args:
            event: IntegrationEvent with payload containing
                   deal_id, old_status, new_status, old_stage,
                   new_stage, reason, actor, timestamp.
        """
        payload = event.payload

        # 1. Extract deal_id
        deal_id_str = payload.get("deal_id")
        if not deal_id_str:
            logger.error(
                "deal_timeline_missing_deal_id",
                event_id=str(event.event_id),
            )
            return

        deal_id = UUID(str(deal_id_str))
        old_status = payload.get("old_status", "unknown")
        new_status = payload.get("new_status", "unknown")
        old_stage = payload.get("old_stage")
        new_stage = payload.get("new_stage")
        reason = payload.get("reason", "")
        actor = payload.get("actor", "system")

        logger.info(
            "deal_timeline_processing",
            deal_id=str(deal_id),
            old_status=old_status,
            new_status=new_status,
            actor=actor,
            correlation_id=(event.metadata or {}).get("correlation_id", ""),
        )

        # 2. Create timeline event
        title = f"Status changed: {old_status} → {new_status}"
        description = reason if reason else f"Deal status changed from {old_status} to {new_status} by {actor}"

        async with self._session_factory() as session:
            timeline_event = DealTimelineEvent(
                deal_id=deal_id,
                event_type="status_changed",
                source_component="timeline_consumer",
                actor_id=None,  # actor is a string like "system/dcr", not a UUID
                title=title,
                description=description,
                metadata={
                    "old_status": old_status,
                    "new_status": new_status,
                    "old_stage": old_stage,
                    "new_stage": new_stage,
                    "reason": reason,
                    "actor": actor,
                    "source_event_id": str(event.event_id),
                },
            )
            session.add(timeline_event)
            await session.commit()

        logger.info(
            "deal_timeline_recorded",
            deal_id=str(deal_id),
            old_status=old_status,
            new_status=new_status,
            title=title,
            correlation_id=(event.metadata or {}).get("correlation_id", ""),
        )
