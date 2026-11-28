"""B3 Phase 3: SLA Service — create, track, overdue detection, events.

SLAService manages operational deadlines for deal stages:
  - create_sla(deal, playbook) — create SLA records for all stages
  - get_active_sla(deal) — get the current stage's active SLA
  - check_overdue(deal) — check if the current stage SLA is overdue
  - get_remaining_time(deal) — time remaining until due date

Integration with checkpoint completion:
  - update_progress_on_checkpoint(deal, stage_key) — recompute progress when a checkpoint completes
  - On breach → emits sla.breached event to event_outbox
  - On warning (< 24h remaining) → emits sla.warning event to event_outbox

Never mutates Deal state. DealLifecycleService is the sole writer.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.domain_events import (
    DomainEvent,
    EVENT_SLA_BREACHED,
    EVENT_SLA_WARNING,
)
from backend.core.integration_event import EventAdapter
from backend.core.logging import get_logger
from backend.models.deal import Deal
from backend.services.playbook_repository import Playbook, PlaybookRepository
from backend.services.sla_repository import SLARepository

logger = get_logger(__name__)

# Remaining time threshold for warning (< 24 hours)
WARNING_THRESHOLD_HOURS = 24


class SLAService:
    """Manages SLA records — creates, tracks progress, detects overdue.

    Read-only on Deal state.  All status mutations go through
    DealLifecycleService.
    """

    def __init__(
        self,
        session: AsyncSession,
        playbook_repo: PlaybookRepository,
        sla_repo: SLARepository | None = None,
    ):
        self.session = session
        self._playbook_repo = playbook_repo
        self._sla_repo = sla_repo or SLARepository(session)

    # ── Creation ────────────────────────────────────────────────────

    async def create_sla(
        self,
        deal: Deal,
        playbook: Playbook,
    ) -> list:
        """Create SLA records for every stage in the playbook with sla_days.

        Idempotent: skips stages that already have an SLA record.
        Returns all SLA records for the deal.
        """
        existing = await self._sla_repo.find_by_deal(deal.id)
        existing_stages = {s.stage_key for s in existing}

        created: list = []
        today = date.today()

        for stage in playbook.stages:
            if stage.key in existing_stages:
                continue
            if stage.sla_days is None:
                continue

            due_date = today + timedelta(days=stage.sla_days)
            sla_record = await self._sla_repo.create(
                {
                    "tenant_id": deal.tenant_id,
                    "deal_id": deal.id,
                    "stage_key": stage.key,
                    "due_date": due_date,
                    "sla_type": "stage",
                    "status": "pending",
                    "progress": 0.0,
                }
            )
            created.append(sla_record)
            logger.info(
                "sla_created",
                deal_id=str(deal.id),
                stage_key=stage.key,
                due_date=str(due_date),
            )

        if created:
            logger.info(
                "slas_created",
                deal_id=str(deal.id),
                count=len(created),
            )

        return existing + created

    # ── Active SLA ──────────────────────────────────────────────────

    async def get_active_sla(self, deal: Deal):
        """Return the active SLA record for the deal's current stage.

        Returns None if there is no active workflow or no SLA for
        the current stage.
        """
        stage_key = await self._playbook_repo.get_current_stage_key(deal.id)
        if stage_key is None:
            return None

        return await self._sla_repo.find_by_deal_and_stage(
            deal.id, stage_key
        )

    # ── Overdue detection ───────────────────────────────────────────

    async def check_overdue(self, deal: Deal) -> bool:
        """Check if the deal's current stage SLA is overdue.

        Returns True when:
        1. There is an active SLA for the current stage
        2. The due_date has passed
        3. The SLA is not already completed

        If overdue → emits sla.breached event to event_outbox.
        """
        sla = await self.get_active_sla(deal)
        if sla is None:
            return False

        if sla.status == "completed":
            return False

        if sla.due_date < date.today():
            # Emit breach event if not already breached
            if sla.status != "breached":
                await self._sla_repo.mark_breached(sla.id)
                await self._emit_sla_breached(deal, sla)
            return True

        return False

    async def emit_breach(
        self,
        deal: Deal,
        sla,
        *,
        occurrence_key: str | None = None,
    ) -> bool:
        """I19 SLA-level breach — mark breached (once) + enqueue ``sla.breached``.

        Canonical occurrence marker = the status transition (pending/active/
        warning → breached) via ``mark_breached``'s CAS (``WHERE status IN
        (pending, active, warning)``): an already-breached/completed SLA — or a
        concurrent breach (e.g. the reactive path won) — is a no-op returning
        False. The event is therefore emitted AT MOST ONCE per SLA lifetime;
        this is the dedup anchor across repeated scans, restarts, multiple
        leaders, event replay and S6 retries (task P6a §5).

        The I19 boundary (``now >= next_day_start_utc(due_date)``) is the
        CALLER's decision (scan / adapter boundary, plan §10.1 T2) — this
        method performs the owner transition + event emission only. The
        optional ``occurrence_key`` (semantic ``sla:breach:...`` key, P6a) is
        carried into the event metadata for replay/observability.

        Returns True when the breach event was emitted (first transition).
        """
        if sla.status not in ("pending", "active", "warning"):
            # Already breached/completed — idempotent no-op (never re-emit).
            return False
        updated = await self._sla_repo.mark_breached(sla.id)
        if updated is None:
            # CAS miss — concurrent breach already transitioned this SLA
            # (the winner emitted the event). Never double-emit.
            logger.info(
                "sla_breach_cas_miss",
                deal_id=str(deal.id),
                sla_id=str(sla.id),
                stage_key=sla.stage_key,
            )
            return False
        await self._emit_sla_breached(deal, sla, occurrence_key=occurrence_key)
        logger.info(
            "sla_breach_emitted",
            deal_id=str(deal.id),
            sla_id=str(sla.id),
            stage_key=sla.stage_key,
            occurrence_key=occurrence_key,
        )
        return True

    async def get_remaining_time(self, deal: Deal) -> timedelta | None:
        """Return the remaining time until the current stage SLA's due date.

        Returns None if there is no active SLA or it's already completed.
        Returns a negative timedelta if the SLA is overdue.
        """
        sla = await self.get_active_sla(deal)
        if sla is None or sla.status == "completed":
            return None

        now = date.today()
        return sla.due_date - now

    # ── Warning detection ──────────────────────────────────────────

    async def check_warning(self, deal: Deal) -> bool:
        """Check if the deal's current stage SLA is within the warning threshold.

        Returns True when:
        1. There is an active SLA for the current stage
        2. Remaining time is < WARNING_THRESHOLD_HOURS but not yet breached
        3. Warning has not already been emitted

        If warning needed → emits sla.warning event to event_outbox.
        """
        remaining = await self.get_remaining_time(deal)
        if remaining is None:
            return False

        sla = await self.get_active_sla(deal)
        if sla is None:
            return False

        # Warning: due within 24h but not yet breached (positive remaining time)
        if timedelta(0) <= remaining < timedelta(hours=WARNING_THRESHOLD_HOURS):
            if sla.status not in ("warning", "breached"):
                await self._sla_repo.mark_warned(sla.id)
                await self._emit_sla_warning(deal, sla, remaining)
                return True

        return False

    # ── Progress tracking ───────────────────────────────────────────

    async def update_progress_on_checkpoint(
        self, deal: Deal, stage_key: str, completed_count: int, total_count: int
    ) -> None:
        """Update SLA progress when a checkpoint is completed.

        Args:
            deal: The deal whose SLA to update.
            stage_key: The stage whose progress to recompute.
            completed_count: Number of completed required checkpoints.
            total_count: Total number of required checkpoints.
        """
        sla = await self._sla_repo.find_by_deal_and_stage(deal.id, stage_key)
        if sla is None:
            return

        progress = (completed_count / total_count * 100.0) if total_count > 0 else 0.0
        progress = min(progress, 100.0)

        await self._sla_repo.update_progress(sla.id, progress)

        # Activate SLA on first progress (transition from pending → active)
        if sla.status == "pending" and progress > 0:
            await self._sla_repo.mark_active(sla.id)

        # Complete SLA when all checkpoints done
        if total_count > 0 and completed_count >= total_count:
            await self._sla_repo.mark_completed(sla.id)
            logger.info(
                "sla_completed",
                deal_id=str(deal.id),
                stage_key=stage_key,
                progress=100.0,
            )
        else:
            logger.debug(
                "sla_progress_updated",
                deal_id=str(deal.id),
                stage_key=stage_key,
                progress=progress,
            )

    # ── Private: event emission ─────────────────────────────────────

    async def _emit_sla_event(
        self,
        deal: Deal,
        sla,
        event_type: str,
        extra_payload: dict | None = None,
        occurrence_key: str | None = None,
    ) -> None:
        """Emit an SLA event via DomainEvent → EventAdapter → INSERT into event_outbox."""
        payload = {
            "deal_id": str(deal.id),
            "sla_id": str(sla.id),
            "stage_key": sla.stage_key,
            "due_date": sla.due_date.isoformat() if sla.due_date else None,
            "status": sla.status,
            "progress": sla.progress,
            "organization_id": str(deal.organization_id) if deal.organization_id else None,
        }
        if extra_payload:
            payload.update(extra_payload)

        domain_event = DomainEvent(
            event_type=event_type,
            entity_type="DealSLA",
            entity_id=sla.id,
            actor_id="system",
            payload=payload,
        )

        metadata = {
            "producer": "sla-engine",
            "deal_id": str(deal.id),
        }
        if occurrence_key is not None:
            # P6a: stable semantic occurrence identity (deadline-inclusive) for
            # scan-originated breaches — replay/observability/dedup analysis.
            metadata["occurrence_key"] = occurrence_key

        integration_event = EventAdapter.to_integration(
            domain_event,
            aggregate_type="Deal",
            metadata=metadata,
        )

        event_dict = integration_event.to_dict()
        await self.session.execute(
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
                    metadata = EXCLUDED.metadata,
                    created_at = NOW()
                """
            ),
            {
                "id": str(integration_event.event_id),
                "event_type": integration_event.event_type,
                "aggregate_type": integration_event.aggregate_type,
                "aggregate_id": integration_event.aggregate_id,
                "payload": json.dumps(event_dict, default=str),
                "metadata": json.dumps(integration_event.metadata or {}, default=str),
            },
        )

        logger.info(
            "sla_event_enqueued",
            event_type=event_type,
            deal_id=str(deal.id),
            sla_id=str(sla.id),
            stage_key=sla.stage_key,
            correlation_id=domain_event.correlation_id,
        )

    async def _emit_sla_breached(
        self, deal: Deal, sla, *, occurrence_key: str | None = None
    ) -> None:
        """Emit sla.breached event to event_outbox."""
        await self._emit_sla_event(
            deal, sla, EVENT_SLA_BREACHED, occurrence_key=occurrence_key
        )

    async def _emit_sla_warning(
        self, deal: Deal, sla, remaining: timedelta
    ) -> None:
        """Emit sla.warning event to event_outbox."""
        await self._emit_sla_event(
            deal,
            sla,
            EVENT_SLA_WARNING,
            extra_payload={
                "remaining_hours": remaining.total_seconds() / 3600.0,
                "threshold_hours": WARNING_THRESHOLD_HOURS,
            },
        )

    # ── Combined check (overdue + warning) ──────────────────────────

    async def check_and_emit(self, deal: Deal) -> dict[str, bool]:
        """Run both checks (overdue + warning) and emit appropriate events.

        Returns a dict with results:
            {'overdue': bool, 'warning': bool}
        """
        overdue = await self.check_overdue(deal)
        warning = await self.check_warning(deal)
        return {"overdue": overdue, "warning": warning}
