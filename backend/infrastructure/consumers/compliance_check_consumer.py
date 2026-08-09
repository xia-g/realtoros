"""ComplianceCheckConsumer — consumes compliance.check_failed → notification.

B5 Phase 1: Reacts to compliance check failures by creating
notifications alerting users that a transition was blocked.

Design points:
  - Extends BaseConsumer — inherits idempotent dedup via ConsumerStateRepository
  - Uses SQLAlchemy async session for writing notifications
  - No direct DB reads — all data comes from the event payload

S8b (B5 runtime rewire, per-consumer flag ``automation.consumer.compliance-check``,
env ``AUTOMATION_CONSUMER_COMPLIANCE_CHECK_ENABLED``, default False):
  - flag OFF (default) → the legacy path below (unchanged, single-active-path);
  - flag ON → the B5 path (``ComplianceCheckB5Adapter``): idempotent
    COMPLIANCE_REVIEW task (S1, HIGH — frozen policy ``compliance.check_failed``,
    CREATE_TASK only). No notification is written on the B5 path and no
    recipient is hardcoded (I28/ADR-054 §2.9). ``compliance.check_passed``
    stays a no-action event (policy has no entry). Rollback = disable the flag
    — no schema rollback (see
    docs/epics/program-b/b5-business-automation/s8-consumer-audit.md).
"""

from __future__ import annotations

from typing import Callable
from uuid import UUID

from sqlalchemy.ext.asyncio import async_sessionmaker
from structlog import get_logger

from backend.core.integration_event import IntegrationEvent
from backend.infrastructure.consumer_base import BaseConsumer
from backend.infrastructure.consumers.compliance_check_adapter import (
    ComplianceCheckB5Adapter,
    ComplianceCheckB5RuntimeBuilder,
)
from backend.models.notification import Notification
from backend.services.automation.readiness import ConsumerRuntimeStatus

logger = get_logger(__name__)


class ComplianceCheckConsumer(BaseConsumer):
    """Consumes compliance.check_failed → notification.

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
        *,
        b5_enabled: bool = False,
        b5_runtime_builder: ComplianceCheckB5RuntimeBuilder | None = None,
        runtime_status: ConsumerRuntimeStatus | None = None,
    ) -> None:
        super().__init__(consumer_name=self.consumer_name, dsn=dsn)
        self._session_factory = session_factory
        #: S8b flag — OFF = legacy path (production default), ON = B5 path.
        #: GAP2a: the composition root passes the EFFECTIVE value from the
        #: readiness policy (fail-closed: blocked → False, legacy unchanged).
        self._b5_enabled = b5_enabled
        #: Session → B5 adapter factory (production: build_compliance_check_b5_adapter).
        self._b5_runtime_builder = b5_runtime_builder
        #: GAP2a — immutable startup status (routing mode / readiness /
        #: missing deps) for inspection; the consumer never parses config.
        self._runtime_status = runtime_status

    @property
    def runtime_status(self) -> ConsumerRuntimeStatus | None:
        """The immutable startup readiness status (GAP2a §9), if provided."""
        return self._runtime_status

    async def _process(self, event: IntegrationEvent) -> None:
        """Route to exactly ONE path (M3 single-active-path, S8b)."""
        if self._b5_enabled:
            await self._process_b5(event)
            return
        await self._process_legacy(event)

    # ------------------------------------------------------------------ #
    # S8b B5 runtime path (flag ON)                                       #
    # ------------------------------------------------------------------ #

    async def _process_b5(self, event: IntegrationEvent) -> None:
        """B5 path: adapter → idempotent COMPLIANCE_REVIEW task, one session.

        The adapter resolves the org explicitly (I17; org-less → skip+audit),
        creates the idempotent COMPLIANCE_REVIEW task (S1, HIGH — frozen policy
        CREATE_TASK only). No notification, no escalation, no reminder — the
        task IS the automation outcome (execute-once semantics, plan §10).
        """
        if self._b5_runtime_builder is None:
            # Misconfiguration must be visible, not silently legacy (explicit
            # disabled mode, S7 convention) — the event retries until fixed.
            raise RuntimeError(
                "compliance_check B5 path enabled but no b5_runtime_builder injected"
            )

        async with self._session_factory() as session:
            adapter = self._b5_runtime_builder(session)
            try:
                outcome = await adapter.process(event)
            except Exception:
                await session.rollback()
                raise
            # TaskOrchestrator commits its own tx; nothing else is flushed
            # here — the outer commit keeps the session clean for replay.
            await session.commit()

        logger.info(
            "compliance_check_b5_processed",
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
