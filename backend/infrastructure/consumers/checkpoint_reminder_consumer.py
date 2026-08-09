"""CheckpointReminderConsumer — consumes checkpoint.completed → next reminder.

B5 Phase 1: When a checkpoint is completed, creates a reminder
notification indicating progress and suggesting next actions.

Design points:
  - Extends BaseConsumer — inherits idempotent dedup via ConsumerStateRepository
  - Uses SQLAlchemy async session for writing notifications
  - All data comes from the event payload (no direct DB reads for business data)

S8c (B5 runtime rewire, per-consumer flag ``automation.consumer.checkpoint-reminder``,
env ``AUTOMATION_CONSUMER_CHECKPOINT_REMINDER_ENABLED``, default False):
  - flag OFF (default) → the legacy path below (unchanged, single-active-path);
  - flag ON → the B5 path (``CheckpointReminderB5Adapter``): idempotent
    STAGE_ENTRY reminder (S3, frozen policy ``checkpoint.completed`` →
    ADVANCE_READY_HINT only — NO task). The recipient is resolved per deal
    (N3 — never hardcoded; the legacy 5055acf6 constant is NOT used on the
    B5 path). Rollback = disable the flag — no schema rollback (see
    docs/epics/program-b/b5-business-automation/s8-consumer-audit.md).
"""

from __future__ import annotations

from typing import Callable
from uuid import UUID

from sqlalchemy.ext.asyncio import async_sessionmaker
from structlog import get_logger

from backend.core.integration_event import IntegrationEvent
from backend.infrastructure.consumer_base import BaseConsumer
from backend.infrastructure.consumers.checkpoint_reminder_adapter import (
    CheckpointReminderB5Adapter,
    CheckpointReminderB5RuntimeBuilder,
)
from backend.models.notification import Notification
from backend.services.automation.readiness import ConsumerRuntimeStatus

logger = get_logger(__name__)


class CheckpointReminderConsumer(BaseConsumer):
    """Consumes checkpoint.completed → creates reminder for next steps.

    When a checkpoint is completed, this consumer:
    1. Logs the checkpoint completion
    2. Creates a notification with a reminder about the next steps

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

    consumer_name = "checkpoint_reminder"

    def __init__(
        self,
        dsn: str,
        session_factory: async_sessionmaker,
        *,
        b5_enabled: bool = False,
        b5_runtime_builder: CheckpointReminderB5RuntimeBuilder | None = None,
        runtime_status: ConsumerRuntimeStatus | None = None,
    ) -> None:
        super().__init__(consumer_name=self.consumer_name, dsn=dsn)
        self._session_factory = session_factory
        #: S8c flag — OFF = legacy path (production default), ON = B5 path.
        #: GAP2a: the composition root passes the EFFECTIVE value from the
        #: readiness policy (fail-closed: blocked → False, legacy unchanged).
        self._b5_enabled = b5_enabled
        #: Session → B5 adapter factory (production: build_checkpoint_reminder_b5_adapter).
        self._b5_runtime_builder = b5_runtime_builder
        #: GAP2a — immutable startup status (routing mode / readiness /
        #: missing deps) for inspection; the consumer never parses config.
        self._runtime_status = runtime_status

    @property
    def runtime_status(self) -> ConsumerRuntimeStatus | None:
        """The immutable startup readiness status (GAP2a §9), if provided."""
        return self._runtime_status

    async def _process(self, event: IntegrationEvent) -> None:
        """Route to exactly ONE path (M3 single-active-path, S8c)."""
        if self._b5_enabled:
            await self._process_b5(event)
            return
        await self._process_legacy(event)

    # ------------------------------------------------------------------ #
    # S8c B5 runtime path (flag ON)                                       #
    # ------------------------------------------------------------------ #

    async def _process_b5(self, event: IntegrationEvent) -> None:
        """B5 path: adapter → idempotent STAGE_ENTRY reminder, one session.

        The adapter resolves the org explicitly (I17; org-less → skip+audit),
        resolves the recipient per deal (N3 — never hardcoded), schedules the
        idempotent STAGE_ENTRY reminder (S3; frozen policy ADVANCE_READY_HINT
        only — no task). The notification itself is produced later by the
        S3/S7 send path (durable NotificationRequest, N1/N4).
        """
        if self._b5_runtime_builder is None:
            # Misconfiguration must be visible, not silently legacy (explicit
            # disabled mode, S7 convention) — the event retries until fixed.
            raise RuntimeError(
                "checkpoint_reminder B5 path enabled but no b5_runtime_builder injected"
            )

        async with self._session_factory() as session:
            adapter = self._b5_runtime_builder(session)
            try:
                outcome = await adapter.process(event)
            except Exception:
                await session.rollback()
                raise
            # ReminderService commits its own tx; nothing else is flushed
            # here — the outer commit keeps the session clean for replay.
            await session.commit()

        logger.info(
            "checkpoint_reminder_b5_processed",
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
