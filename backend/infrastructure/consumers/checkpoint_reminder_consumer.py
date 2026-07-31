"""CheckpointReminderConsumer — consumes checkpoint.completed → next reminder.

B5 Phase 1: When a checkpoint is completed, creates a reminder
notification indicating progress and suggesting next actions.

Design points:
  - Extends BaseConsumer — inherits idempotent dedup via ConsumerStateRepository
  - Uses SQLAlchemy async session for writing notifications
  - All data comes from the event payload (no direct DB reads for business data)

Payload fields (emitted by CheckpointService._emit_checkpoint_event):
  - deal_id: str                — the deal UUID
  - organization_id: str|null   — org UUID if available
  - checkpoint_key: str         — the completed checkpoint key
  - stage: str                  — the stage this checkpoint belongs to
  - label: str                  — human-readable checkpoint label
  - description: str|null       — checkpoint description
  - is_required: bool           — whether this checkpoint was required
  - completed_by: str|null      — who completed it
  - evidence: str|null          — completion evidence
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy.ext.asyncio import async_sessionmaker
from structlog import get_logger

from backend.core.integration_event import IntegrationEvent
from backend.infrastructure.consumer_base import BaseConsumer
from backend.models.notification import Notification

logger = get_logger(__name__)


class CheckpointReminderConsumer(BaseConsumer):
    """Consumes checkpoint.completed → creates reminder for next steps.

    When a checkpoint is completed, this consumer:
    1. Logs the checkpoint completion
    2. Creates a notification with a reminder about the next steps
    """

    consumer_name = "checkpoint_reminder"

    def __init__(
        self,
        dsn: str,
        session_factory: async_sessionmaker,
    ) -> None:
        super().__init__(consumer_name=self.consumer_name, dsn=dsn)
        self._session_factory = session_factory

    async def _process(self, event: IntegrationEvent) -> None:
        """Process a checkpoint.completed event — create reminder."""
        payload = event.payload
        metadata = event.metadata or {}
        correlation_id = metadata.get("correlation_id", "")

        deal_id_str = payload.get("deal_id")
        checkpoint_key = payload.get("checkpoint_key", "unknown")
        stage = payload.get("stage", "unknown")
        label = payload.get("label") or checkpoint_key
        is_required = payload.get("is_required", False)

        if not deal_id_str:
            logger.error(
                "checkpoint_reminder_missing_deal_id",
                event_id=str(event.event_id),
            )
            return

        deal_id = UUID(str(deal_id_str))

        title = f"✅ Checkpoint Completed: {label}"
        body = (
            f"Checkpoint '{label}' ({checkpoint_key}) in stage '{stage}' completed.\n"
            f"Deal: {deal_id_str}\n"
            f"Required: {'yes' if is_required else 'no'}\n"
            f"Review remaining checkpoints and proceed to the next stage when ready."
        )

        logger.info(
            "checkpoint_completed_reminder",
            deal_id=str(deal_id),
            checkpoint_key=checkpoint_key,
            stage=stage,
            is_required=is_required,
            correlation_id=correlation_id,
        )

        async with self._session_factory() as session:
            notification = Notification(
                user_id=UUID("5055acf6-e7f2-4b9a-82f7-f19eba6caff6"),  # system user as placeholder
                notification_type="checkpoint_completed",
                title=title,
                body=body,
                payload={
                    "deal_id": deal_id_str,
                    "organization_id": payload.get("organization_id"),
                    "checkpoint_key": checkpoint_key,
                    "stage": stage,
                    "label": label,
                    "is_required": is_required,
                    "completed_by": payload.get("completed_by"),
                    "source_event_id": str(event.event_id),
                },
                status="pending",
            )
            session.add(notification)
            await session.commit()

        logger.info(
            "checkpoint_reminder_notification_created",
            deal_id=str(deal_id),
            checkpoint_key=checkpoint_key,
            correlation_id=correlation_id,
        )
