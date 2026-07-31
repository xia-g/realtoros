"""B3 Phase 2: Checkpoint Repository — domain-level persistence for deal checkpoints.

Reads/writes the existing deal_checkpoints table via the DealCheckpoint ORM model.
Provides the interface the CheckpointService needs:
  - find_by_deal(deal_id)
  - find_by_deal_and_stage(deal_id, stage)
  - find_by_key(deal_id, checkpoint_key)
  - mark_completed(deal_id, checkpoint_key, evidence, completed_by)
  - create_batch(checkpoint_data)
"""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models.deal_checkpoint import DealCheckpoint


class CheckpointRepository:
    """Domain-level repository for DealCheckpoint persistence.

    Uses the existing deal_checkpoints table — no new migration needed.
    """

    def __init__(self, session: AsyncSession):
        self.session = session

    # ── Finders ─────────────────────────────────────────────────────

    async def find_by_deal(self, deal_id: UUID) -> list[DealCheckpoint]:
        """Return all checkpoints for a deal, ordered by sort_order."""
        result = await self.session.execute(
            select(DealCheckpoint)
            .where(DealCheckpoint.deal_id == deal_id)
            .order_by(DealCheckpoint.sort_order)
        )
        return list(result.scalars().all())

    async def find_by_deal_and_stage(
        self, deal_id: UUID, stage: str
    ) -> list[DealCheckpoint]:
        """Return checkpoints for a specific deal + stage."""
        result = await self.session.execute(
            select(DealCheckpoint)
            .where(
                DealCheckpoint.deal_id == deal_id,
                DealCheckpoint.stage == stage,
            )
            .order_by(DealCheckpoint.sort_order)
        )
        return list(result.scalars().all())

    async def find_by_key(
        self, deal_id: UUID, checkpoint_key: str
    ) -> DealCheckpoint | None:
        """Find a single checkpoint by deal_id + checkpoint_key (unique constraint)."""
        result = await self.session.execute(
            select(DealCheckpoint).where(
                DealCheckpoint.deal_id == deal_id,
                DealCheckpoint.checkpoint_key == checkpoint_key,
            )
        )
        return result.scalar_one_or_none()

    # ── Mutations ───────────────────────────────────────────────────

    async def mark_completed(
        self,
        deal_id: UUID,
        checkpoint_key: str,
        evidence: str | None = None,
        completed_by: UUID | None = None,
    ) -> DealCheckpoint | None:
        """Mark a checkpoint as completed and return the updated row.

        Uses UPDATE ... RETURNING so the caller gets the fresh state
        in a single round-trip.
        """
        result = await self.session.execute(
            update(DealCheckpoint)
            .where(
                DealCheckpoint.deal_id == deal_id,
                DealCheckpoint.checkpoint_key == checkpoint_key,
                DealCheckpoint.is_completed == False,  # noqa: E712 – intentional identity check
            )
            .values(
                is_completed=True,
                completed_at=datetime.now(timezone.utc),
                completed_by=completed_by,
                notes=evidence,
            )
            .returning(DealCheckpoint)
        )
        return result.scalar_one_or_none()

    async def create_batch(
        self, checkpoint_data: list[dict]
    ) -> list[DealCheckpoint]:
        """Bulk-insert DealCheckpoint rows from a list of field dicts.

        Each dict must contain: deal_id, stage, checkpoint_key, label,
        description, is_required, sort_order.

        Uses session.add_all + flush — callers own the outer commit.
        """
        records: list[DealCheckpoint] = []
        for data in checkpoint_data:
            record = DealCheckpoint(
                deal_id=data["deal_id"],
                stage=data["stage"],
                checkpoint_key=data["checkpoint_key"],
                label=data["label"],
                description=data.get("description"),
                is_required=data.get("is_required", True),
                sort_order=data.get("sort_order", 0),
                is_completed=False,
            )
            self.session.add(record)
            records.append(record)
        await self.session.flush()
        return records
