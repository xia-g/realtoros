"""ComplianceCheckConsumer — consumes compliance.check_failed → notification.

B5 Phase 1: Reacts to compliance check failures by creating
notifications alerting users that a transition was blocked.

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


class ComplianceCheckConsumer(BaseConsumer):
    """Consumes compliance.check_failed → creates notification.

    Also handles compliance.check_passed (logged but no action).

    Payload fields (from ComplianceService._emit_compliance_event):
      - deal_id: str                  — the deal UUID
      - organization_id: str|null     — org UUID if available
      - current_status: str           — current deal.status
      - target_status: str            — attempted target status
      - lifecycle_stage: str|null     — current lifecycle stage
      - timestamp: str                — ISO datetime
      - reasons: list[str]|null       — reasons for denial (only on check_failed)
    """

    consumer_name = "compliance_check"

    def __init__(
        self,
        dsn: str,
        session_factory: async_sessionmaker,
    ) -> None:
        super().__init__(consumer_name=self.consumer_name, dsn=dsn)
        self._session_factory = session_factory

    async def _process(self, event: IntegrationEvent) -> None:
        """Process a compliance.check_failed event — create notification."""
        payload = event.payload
        metadata = event.metadata or {}
        correlation_id = metadata.get("correlation_id", "")

        deal_id_str = payload.get("deal_id")
        current_status = payload.get("current_status", "unknown")
        target_status = payload.get("target_status", "unknown")
        reasons = payload.get("reasons", [])

        if not deal_id_str:
            logger.error(
                "compliance_check_missing_deal_id",
                event_id=str(event.event_id),
            )
            return

        deal_id = UUID(str(deal_id_str))

        reasons_text = "\n".join(f"  • {r}" for r in reasons) if reasons else "No reasons provided"
        title = f"❌ Compliance Check Failed: {current_status} → {target_status}"
        body = (
            f"Transition from '{current_status}' to '{target_status}' was denied.\n"
            f"Deal: {deal_id_str}\n"
            f"Reasons:\n{reasons_text}"
        )

        logger.warning(
            "compliance_check_failed_notification",
            deal_id=str(deal_id),
            current_status=current_status,
            target_status=target_status,
            reasons_count=len(reasons),
            correlation_id=correlation_id,
        )

        async with self._session_factory() as session:
            notification = Notification(
                user_id=UUID("5055acf6-e7f2-4b9a-82f7-f19eba6caff6"),  # system user as placeholder
                notification_type="compliance_check_failed",
                title=title,
                body=body,
                payload={
                    "deal_id": deal_id_str,
                    "organization_id": payload.get("organization_id"),
                    "current_status": current_status,
                    "target_status": target_status,
                    "lifecycle_stage": payload.get("lifecycle_stage"),
                    "reasons": reasons,
                    "source_event_id": str(event.event_id),
                },
                status="pending",
            )
            session.add(notification)
            await session.commit()

        logger.info(
            "compliance_check_notification_created",
            deal_id=str(deal_id),
            current=current_status,
            target=target_status,
            correlation_id=correlation_id,
        )
