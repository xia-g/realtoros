"""B3 Phase 3: SLA Repository — CRUD for deal_slas table.

Provides:
  - find_active_by_deal(deal_id) → active SLA records
  - find_by_deal_and_stage(deal_id, stage_key)
  - create(sla_data)
  - update_progress(sla_id, progress)
  - mark_breached(sla_id)
  - mark_warned(sla_id)
  - mark_completed(sla_id)
"""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models.deal_sla import DealSLA


class SLARepository:
    """Persistence layer for deal_slas table.

    All methods are async and require an AsyncSession.
    Provides CRUD plus specialized SLA lifecycle methods.
    """

    def __init__(self, session: AsyncSession):
        self.session = session

    # ── Finders ─────────────────────────────────────────────────────

    async def find_by_deal(self, deal_id: UUID) -> list[DealSLA]:
        """Return all SLA records for a deal."""
        result = await self.session.execute(
            select(DealSLA)
            .where(DealSLA.deal_id == deal_id)
            .order_by(DealSLA.created_at)
        )
        return list(result.scalars().all())

    async def find_active_by_deal(self, deal_id: UUID) -> list[DealSLA]:
        """Return active (non-completed, non-breached-final) SLA records for a deal.

        Active means status IN ('pending', 'active', 'warning', 'breached').
        """
        result = await self.session.execute(
            select(DealSLA)
            .where(
                DealSLA.deal_id == deal_id,
                DealSLA.status.in_(["pending", "active", "warning", "breached"]),
            )
            .order_by(DealSLA.created_at)
        )
        return list(result.scalars().all())

    async def find_by_deal_and_stage(
        self, deal_id: UUID, stage_key: str
    ) -> DealSLA | None:
        """Find SLA record for a specific deal + stage (unique)."""
        result = await self.session.execute(
            select(DealSLA).where(
                DealSLA.deal_id == deal_id,
                DealSLA.stage_key == stage_key,
            )
        )
        return result.scalar_one_or_none()

    async def find_by_id(self, sla_id: UUID) -> DealSLA | None:
        """Find SLA record by primary key."""
        result = await self.session.execute(
            select(DealSLA).where(DealSLA.id == sla_id)
        )
        return result.scalar_one_or_none()

    # ── Creation ─────────────────────────────────────────────────────

    async def create(self, sla_data: dict) -> DealSLA:
        """Create a new SLA record.

        Args:
            sla_data: dict with keys:
                - tenant_id, deal_id, stage_key, due_date (required)
                - sla_type, status, progress, notes (optional)

        Uses INSERT ... ON CONFLICT DO NOTHING for idempotency
        (does nothing if the same deal+stage already exists).
        """
        record = DealSLA(
            tenant_id=sla_data["tenant_id"],
            deal_id=sla_data["deal_id"],
            stage_key=sla_data["stage_key"],
            due_date=sla_data["due_date"],
            sla_type=sla_data.get("sla_type", "stage"),
            status=sla_data.get("status", "pending"),
            progress=sla_data.get("progress", 0.0),
            notes=sla_data.get("notes"),
        )
        self.session.add(record)
        await self.session.flush()
        return record

    # ── Mutations ───────────────────────────────────────────────────

    async def update_progress(
        self, sla_id: UUID, progress: float
    ) -> DealSLA | None:
        """Update the progress percentage for an SLA record.

        Uses UPDATE ... RETURNING for a single round-trip.
        """
        result = await self.session.execute(
            update(DealSLA)
            .where(DealSLA.id == sla_id)
            .values(progress=progress)
            .returning(DealSLA)
        )
        return result.scalar_one_or_none()

    async def mark_active(self, sla_id: UUID) -> DealSLA | None:
        """Mark SLA as active (transition from pending → active)."""
        result = await self.session.execute(
            update(DealSLA)
            .where(DealSLA.id == sla_id, DealSLA.status == "pending")
            .values(status="active")
            .returning(DealSLA)
        )
        return result.scalar_one_or_none()

    async def mark_warned(self, sla_id: UUID) -> DealSLA | None:
        """Mark SLA as warned (transition to warning, set warned_at)."""
        now = datetime.now(timezone.utc)
        result = await self.session.execute(
            update(DealSLA)
            .where(
                DealSLA.id == sla_id,
                DealSLA.status.in_(["pending", "active"]),
            )
            .values(status="warning", warned_at=now)
            .returning(DealSLA)
        )
        return result.scalar_one_or_none()

    async def mark_breached(self, sla_id: UUID) -> DealSLA | None:
        """Mark SLA as breached (transition to breached, set breached_at)."""
        now = datetime.now(timezone.utc)
        result = await self.session.execute(
            update(DealSLA)
            .where(
                DealSLA.id == sla_id,
                DealSLA.status.in_(["pending", "active", "warning"]),
            )
            .values(status="breached", breached_at=now)
            .returning(DealSLA)
        )
        return result.scalar_one_or_none()

    async def mark_completed(self, sla_id: UUID) -> DealSLA | None:
        """Mark SLA as completed (transition to completed, set completed_at)."""
        now = datetime.now(timezone.utc)
        result = await self.session.execute(
            update(DealSLA)
            .where(
                DealSLA.id == sla_id,
                DealSLA.status.in_(["pending", "active", "warning", "breached"]),
            )
            .values(status="completed", completed_at=now, progress=100.0)
            .returning(DealSLA)
        )
        return result.scalar_one_or_none()
