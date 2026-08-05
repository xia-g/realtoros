"""SLABreachConsumer — consumes sla.breached → escalation notification.

B5 Phase 1: Reacts to SLA breach events by creating escalated
notifications (high-priority) for the responsible user.

Design points:
  - Extends BaseConsumer — inherits idempotent dedup via ConsumerStateRepository
  - Uses SQLAlchemy async session for writing notifications
  - No direct DB reads — all data comes from the event payload
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy.ext.asyncio import async_sessionmaker
from structlog import get_logger

from backend.core.integration_event import IntegrationEvent
from backend.infrastructure.consumer_base import BaseConsumer
from backend.models.notification import Notification

logger = get_logger(__name__)


class SLABreachConsumer(BaseConsumer):
    """Consumes sla.breached → creates escalation notification.

    Payload fields (from SLAService._emit_sla_event):
      - deal_id: str            — the deal UUID
      - sla_id: str             — the SLA record UUID
      - stage_key: str          — the breached stage key
      - due_date: str           — ISO date when SLA was due
      - status: "breached"      — always "breached" for this event
      - progress: float         — progress at time of breach
      - organization_id: str|null — org UUID if available
    """

    consumer_name = "sla_breach"

    def __init__(
        self,
        dsn: str,
        session_factory: async_sessionmaker,
    ) -> None:
        super().__init__(consumer_name=self.consumer_name, dsn=dsn)
        self._session_factory = session_factory

    async def _process(self, event: IntegrationEvent) -> None:
        """Process an sla.breached event — create escalation notification."""
        payload = event.payload
        metadata = event.metadata or {}
        correlation_id = metadata.get("correlation_id", "")

        deal_id_str = payload.get("deal_id")
        stage_key = payload.get("stage_key", "unknown")
        due_date = payload.get("due_date", "unknown")
        progress = payload.get("progress", 0.0)

        if not deal_id_str:
            logger.error(
                "sla_breach_missing_deal_id",
                event_id=str(event.event_id),
            )
            return

        deal_id = UUID(str(deal_id_str))

        title = f"⚠️ SLA Breached: Stage {stage_key}"
        body = (
            f"SLA for stage '{stage_key}' was breached.\n"
            f"Deal: {deal_id_str}\n"
            f"Due date: {due_date}\n"
            f"Progress at breach: {progress:.0f}%\n"
            f"Action required: escalate immediately."
        )

        logger.warning(
            "sla_breach_escalation",
            deal_id=str(deal_id),
            stage_key=stage_key,
            due_date=due_date,
            progress=progress,
            correlation_id=correlation_id,
        )

        async with self._session_factory() as session:
            notification = Notification(
                user_id=UUID("5055acf6-e7f2-4b9a-82f7-f19eba6caff6"),  # system user as placeholder
                notification_type="sla_breach",
                title=title,
                body=body,
                payload={
                    "deal_id": deal_id_str,
                    "sla_id": payload.get("sla_id"),
                    "stage_key": stage_key,
                    "due_date": due_date,
                    "status": "breached",
                    "progress": progress,
                    "organization_id": payload.get("organization_id"),
                    "escalation_level": 1,
                    "source_event_id": str(event.event_id),
                },
                status="pending",
            )
            session.add(notification)
            await session.commit()

        logger.info(
            "sla_breach_notification_created",
            deal_id=str(deal_id),
            stage_key=stage_key,
            correlation_id=correlation_id,
        )
