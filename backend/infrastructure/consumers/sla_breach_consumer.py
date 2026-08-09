"""SLABreachConsumer — consumes sla.breached → escalation notification.

B5 Phase 1: Reacts to SLA breach events by creating escalated
notifications (high-priority) for the responsible user.

Design points:
  - Extends BaseConsumer — inherits idempotent dedup via ConsumerStateRepository
  - Uses SQLAlchemy async session for writing notifications
  - No direct DB reads — all data comes from the event payload

S8a (B5 runtime rewire, per-consumer flag ``automation.consumer.sla-breach``,
env ``AUTOMATION_CONSUMER_SLA_BREACH_ENABLED``, default False):
  - flag OFF (default) → the legacy path below (unchanged, single-active-path);
  - flag ON → the B5 path (``SLABreachB5Adapter``): idempotent ESCALATION task
    (S1) + durable escalation attempt via S6 ``create_attempt``; the S6 runtime
    later triggers the escalation + durable NotificationRequest (S7) + outbox
    event. Rollback = disable the flag — no schema rollback (see
    docs/epics/program-b/b5-business-automation/s8-consumer-audit.md).
"""

from __future__ import annotations

from typing import Callable
from uuid import UUID

from sqlalchemy.ext.asyncio import async_sessionmaker
from structlog import get_logger

from backend.core.integration_event import IntegrationEvent
from backend.infrastructure.consumer_base import BaseConsumer
from backend.infrastructure.consumers.sla_breach_adapter import (
    SLABreachB5Adapter,
    SLABreachB5RuntimeBuilder,
)
from backend.models.notification import Notification
from backend.services.automation.readiness import ConsumerRuntimeStatus

logger = get_logger(__name__)


class SLABreachConsumer(BaseConsumer):
    """Consumes sla.breached → escalation notification.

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
        *,
        b5_enabled: bool = False,
        b5_runtime_builder: SLABreachB5RuntimeBuilder | None = None,
        runtime_status: ConsumerRuntimeStatus | None = None,
    ) -> None:
        super().__init__(consumer_name=self.consumer_name, dsn=dsn)
        self._session_factory = session_factory
        #: S8a flag — OFF = legacy path (production default), ON = B5 path.
        #: GAP2a: the composition root passes the EFFECTIVE value from the
        #: readiness policy (fail-closed: blocked → False, legacy unchanged).
        self._b5_enabled = b5_enabled
        #: Session → B5 adapter factory (production: build_sla_breach_b5_adapter).
        self._b5_runtime_builder = b5_runtime_builder
        #: GAP2a — immutable startup status (routing mode / readiness /
        #: missing deps) for inspection; the consumer never parses config.
        self._runtime_status = runtime_status

    @property
    def runtime_status(self) -> ConsumerRuntimeStatus | None:
        """The immutable startup readiness status (GAP2a §9), if provided."""
        return self._runtime_status

    async def _process(self, event: IntegrationEvent) -> None:
        """Route to exactly ONE path (M3 single-active-path, S8a)."""
        if self._b5_enabled:
            await self._process_b5(event)
            return
        await self._process_legacy(event)

    # ------------------------------------------------------------------ #
    # S8a B5 runtime path (flag ON)                                       #
    # ------------------------------------------------------------------ #

    async def _process_b5(self, event: IntegrationEvent) -> None:
        """B5 path: adapter → durable task + S6 escalation attempt, one session.

        The adapter resolves the org explicitly (I17; org-less → skip+audit),
        creates the idempotent ESCALATION task (S1) and persists the durable
        escalation attempt (S6 ``create_attempt``). The S6 runtime executes the
        escalation later (escalation + NotificationRequest + outbox event).
        """
        if self._b5_runtime_builder is None:
            # Misconfiguration must be visible, not silently legacy (explicit
            # disabled mode, S7 convention) — the event retries until fixed.
            raise RuntimeError(
                "sla_breach B5 path enabled but no b5_runtime_builder injected"
            )

        async with self._session_factory() as session:
            adapter = self._b5_runtime_builder(session)
            try:
                outcome = await adapter.process(event)
            except Exception:
                await session.rollback()
                raise
            # Persist the flushed attempt row (TaskOrchestrator commits its own
            # tx; the S6 attempt insert is flush-only — caller owns commit).
            await session.commit()

        logger.info(
            "sla_breach_b5_processed",
            event_id=str(event.event_id),
            deal_id=str(event.aggregate_id),
            status=outcome.status.value,
            job_key=outcome.job_key,
            organization_id=str(outcome.organization_id) if outcome.organization_id else None,
            correlation_id=(event.metadata or {}).get("correlation_id", ""),
        )

    # ------------------------------------------------------------------ #
    # Legacy path (flag OFF — unchanged production behavior)              #
    # ------------------------------------------------------------------ #

    async def _process_legacy(self, event: IntegrationEvent) -> None:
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
