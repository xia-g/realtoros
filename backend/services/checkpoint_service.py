"""B3 Phase 2: Checkpoint Service — manages deal checkpoints from the playbook.

CheckpointService creates, completes, and queries checkpoints.
It never mutates Deal status directly — all status transitions go through
DealLifecycleService.transition().

Integration: when all required checkpoints for the current stage are
completed, the service calls DealLifecycleService.transition() to
advance the deal to the next legal status.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.domain_events import (
    DomainEvent,
    EVENT_CHECKPOINT_COMPLETED,
)
from backend.core.integration_event import EventAdapter
from backend.core.logging import get_logger
from backend.models.deal import Deal
from backend.models.deal_checkpoint import DealCheckpoint
from backend.services.checkpoint_repository import CheckpointRepository
from backend.services.deal_lifecycle_service import DealLifecycleService
from backend.services.playbook_repository import Playbook, PlaybookRepository

logger = get_logger(__name__)

# Stage key → canonical deal.status (per ADR-042 / DealWorkflow mapping)
STAGE_TO_STATUS: dict[str, str] = {
    "LEAD": "initiated",
    "PROPERTY_SELECTION": "initiated",
    "NEGOTIATION": "initiated",
    "ADVANCE_PAYMENT": "verification",
    "DOCUMENT_COLLECTION": "verification",
    "BANK_APPROVAL": "mortgage",
    "SIGNING": "registration",
    "REGISTRATION": "closing",
    "TRANSFER": "closing",
    "CLOSED": "completed",
}


class CheckpointService:
    """Manages deal checkpoints — creates from playbook, completes, queries.

    Read-only on Deal state.  All status mutations go through
    DealLifecycleService.transition().
    """

    def __init__(
        self,
        session: AsyncSession,
        playbook_repo: PlaybookRepository,
        lifecycle_service: DealLifecycleService,
        checkpoint_repo: CheckpointRepository | None = None,
    ):
        self.session = session
        self._playbook_repo = playbook_repo
        self._lifecycle = lifecycle_service
        self._checkpoint_repo = checkpoint_repo or CheckpointRepository(session)

    # ── Creation ────────────────────────────────────────────────────

    async def create_checkpoints(
        self, deal: Deal, playbook: Playbook
    ) -> list[DealCheckpoint]:
        """Create DealCheckpoint rows for every checkpoint in the playbook.

        Idempotent: skips checkpoint_keys that already exist for this deal
        (uq_deal_checkpoint_key).  Returns all checkpoints for the deal
        (pre-existing + newly created).
        """
        existing = await self._checkpoint_repo.find_by_deal(deal.id)
        existing_keys = {c.checkpoint_key for c in existing}

        to_create: list[dict] = []
        sort_idx = len(existing)

        for stage in playbook.stages:
            for cp in stage.checkpoints:
                if cp.key in existing_keys:
                    continue
                to_create.append(
                    {
                        "deal_id": deal.id,
                        "stage": stage.key,
                        "checkpoint_key": cp.key,
                        "label": cp.title,
                        "description": cp.description,
                        "is_required": cp.required,
                        "sort_order": sort_idx,
                    }
                )
                sort_idx += 1

        if to_create:
            created = await self._checkpoint_repo.create_batch(to_create)
            logger.info(
                "checkpoints_created",
                deal_id=str(deal.id),
                created_count=len(created),
            )
            existing.extend(created)

        return existing

    # ── Completion ──────────────────────────────────────────────────

    async def complete_checkpoint(
        self,
        deal: Deal,
        checkpoint_key: str,
        evidence: str | None = None,
        completed_by: UUID | None = None,
        actor: str = "system",
    ) -> DealCheckpoint | None:
        """Mark a single checkpoint as completed.

        If all required checkpoints for the current stage are now done,
        triggers a stage-advancement check via
        :meth:`_advance_stage_if_ready`.
        """
        checkpoint = await self._checkpoint_repo.mark_completed(
            deal_id=deal.id,
            checkpoint_key=checkpoint_key,
            evidence=evidence,
            completed_by=completed_by,
        )

        if checkpoint is None:
            logger.warning(
                "checkpoint_not_found_or_already_completed",
                deal_id=str(deal.id),
                checkpoint_key=checkpoint_key,
            )
            return None

        logger.info(
            "checkpoint_completed",
            deal_id=str(deal.id),
            checkpoint_key=checkpoint_key,
        )

        # Emit timeline event for checkpoint completion
        await self._emit_checkpoint_completed(deal, checkpoint, actor)

        # Emit integration event to event_outbox for automation consumers
        await self._emit_checkpoint_event(deal, checkpoint, evidence, completed_by)

        # Check if stage is now complete → advance if ready
        await self._advance_stage_if_ready(deal, actor)

        return checkpoint

    # ── Stage-level queries ─────────────────────────────────────────

    async def is_stage_complete(self, deal: Deal) -> bool:
        """Return True when all required checkpoints for the current stage are done."""
        required = await self.required_checkpoints(deal)
        if not required:
            return False
        return all(c.is_completed for c in required)

    async def missing_checkpoints(self, deal: Deal) -> list[DealCheckpoint]:
        """Return required checkpoints for the current stage that are NOT completed."""
        required = await self.required_checkpoints(deal)
        return [c for c in required if not c.is_completed]

    async def required_checkpoints(self, deal: Deal) -> list[DealCheckpoint]:
        """Return all required checkpoints for the deal's current stage.

        Resolves the current stage from the deal's active workflow via
        PlaybookRepository, then queries deal_checkpoints for that stage.
        """
        stage_key = await self._playbook_repo.get_current_stage_key(deal.id)
        if stage_key is None:
            return []

        all_cps = await self._checkpoint_repo.find_by_deal_and_stage(
            deal.id, stage_key
        )
        return [c for c in all_cps if c.is_required]

    # ── Private: stage advancement ──────────────────────────────────

    async def _advance_stage_if_ready(self, deal: Deal, actor: str) -> None:
        """If the current stage is fully complete, advance to the next stage.

        Stage advancement:
        1) Resolve current and next playbook stages.
        2) Map the next stage key to a deal.status via STAGE_TO_STATUS.
        3) If the mapped status differs from deal.status, call
           DealLifecycleService.transition().
        """
        missing = await self.missing_checkpoints(deal)
        if missing:
            return  # not ready yet

        current_key = await self._playbook_repo.get_current_stage_key(deal.id)
        playbook = await self._playbook_repo.get_playbook(deal.id)
        if playbook is None or current_key is None:
            return

        next_stages = playbook.next_stages(current_key)
        if not next_stages:
            return  # terminal stage — no further advancement

        next_stage = next_stages[0]
        new_status = STAGE_TO_STATUS.get(next_stage.key)

        if new_status and new_status != deal.status:
            await self._lifecycle.transition(
                deal,
                new_status,
                actor=actor,
                reason=f"checkpoints_completed:{current_key}→{next_stage.key}",
            )
            logger.info(
                "stage_advanced_via_lifecycle",
                deal_id=str(deal.id),
                from_stage=current_key,
                to_stage=next_stage.key,
                new_status=new_status,
            )

    # ── Private: timeline events ────────────────────────────────────

    async def _emit_checkpoint_completed(
        self, deal: Deal, checkpoint: DealCheckpoint, actor: str
    ) -> None:
        """Emit a timeline event for checkpoint completion.

        Inserts directly into deal_timeline_events.  This is NOT a
        deal.status_changed event — that is only emitted by
        DealLifecycleService.
        """
        await self.session.execute(
            text(
                """
                INSERT INTO deal_timeline_events (
                    id, deal_id, event_type, source_component,
                    actor_id, title, description, metadata, created_at
                ) VALUES (
                    gen_random_uuid(), :deal_id, :event_type, :source_component,
                    :actor_id, :title, :description, :metadata, :created_at
                )
                """
            ),
            {
                "deal_id": deal.id,
                "event_type": "checkpoint.completed",
                "source_component": "checkpoint-engine",
                "actor_id": actor if actor != "system" else None,
                "title": f"Чекпоинт: {checkpoint.label}",
                "description": checkpoint.notes,
                "metadata": {
                    "checkpoint_key": checkpoint.checkpoint_key,
                    "stage": checkpoint.stage,
                    "checkpoint_id": str(checkpoint.id),
                },
                "created_at": datetime.now(timezone.utc),
            },
        )

        logger.debug(
            "checkpoint_timeline_event_emitted",
            deal_id=str(deal.id),
            checkpoint_key=checkpoint.checkpoint_key,
        )

    async def _emit_checkpoint_event(
        self,
        deal: Deal,
        checkpoint: DealCheckpoint,
        evidence: str | None = None,
        completed_by: UUID | None = None,
    ) -> None:
        """Emit checkpoint.completed integration event to event_outbox.

        This is the integration event that automation consumers
        (CheckpointReminderConsumer) subscribe to.  Separate from the
        timeline event (which is purely for the audit trail).
        """
        payload = {
            "deal_id": str(deal.id),
            "organization_id": str(deal.organization_id) if deal.organization_id else None,
            "checkpoint_key": checkpoint.checkpoint_key,
            "stage": checkpoint.stage,
            "label": checkpoint.label,
            "description": checkpoint.notes,
            "is_required": checkpoint.is_required,
            "completed_by": str(completed_by) if completed_by else None,
            "evidence": evidence,
        }

        domain_event = DomainEvent(
            event_type=EVENT_CHECKPOINT_COMPLETED,
            entity_type="DealCheckpoint",
            entity_id=checkpoint.id,
            actor_id=str(completed_by) if completed_by else "system",
            payload=payload,
        )

        integration_event = EventAdapter.to_integration(
            domain_event,
            aggregate_type="Deal",
            metadata={
                "producer": "checkpoint-engine",
                "deal_id": str(deal.id),
            },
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
            "checkpoint_event_enqueued",
            event_type=EVENT_CHECKPOINT_COMPLETED,
            deal_id=str(deal.id),
            checkpoint_key=checkpoint.checkpoint_key,
            stage=checkpoint.stage,
            correlation_id=domain_event.correlation_id,
        )
