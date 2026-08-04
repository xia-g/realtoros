"""WorkflowApplicationService — application service for Deal Workflow operations.

B4 Phase 2: Provides get_workflow and advance_workflow for deals.
Wires DealLifecycleService + PlaybookService (PlaybookEngine) + CheckpointService.
All business logic is delegated to domain services.
No raw SQL (Freeze v2 I7).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.exceptions import InvalidTransitionError, NotFoundError
from backend.models.deal import Deal
from backend.services.deal_lifecycle_service import DealLifecycleService
from backend.services.playbook_repository import PlaybookRepository
from backend.services.playbook_service import PlaybookService
from backend.services.checkpoint_repository import CheckpointRepository
from backend.services.checkpoint_service import CheckpointService
from backend.services.sla_repository import SLARepository
from backend.services.sla_service import SLAService


# ═══════════════════════════════════════════════════════════════════
# Application DTOs
# ═══════════════════════════════════════════════════════════════════


@dataclass
class WorkflowStage:
    """A stage within a deal workflow."""

    key: str
    name: str
    sequence: int
    is_required: bool = True
    sla_days: int | None = None


@dataclass
class WorkflowCheckpoint:
    """A checkpoint within a workflow stage."""

    key: str
    label: str
    description: str | None = None
    is_required: bool = True
    is_completed: bool = False
    completed_at: str | None = None
    completed_by: str | None = None


@dataclass
class WorkflowSLA:
    """SLA information for a workflow stage."""

    due_date: str | None = None
    status: str = "pending"
    progress: float = 0.0
    is_overdue: bool = False
    remaining_hours: float | None = None


@dataclass
class WorkflowResponse:
    """Complete workflow snapshot for a deal."""

    deal_id: str
    status: str = ""
    lifecycle_stage: str = ""
    current_stage: WorkflowStage | None = None
    checkpoints: list[WorkflowCheckpoint] = field(default_factory=list)
    sla: WorkflowSLA | None = None
    next_stages: list[WorkflowStage] = field(default_factory=list)
    allowed_next_status: list[str] = field(default_factory=list)


@dataclass
class AdvanceWorkflowRequest:
    """Request to advance a deal's workflow to a target status/stage."""

    target: str
    actor: str = "api"
    reason: str = ""


# ═══════════════════════════════════════════════════════════════════
# WorkflowApplicationService
# ═══════════════════════════════════════════════════════════════════


class WorkflowApplicationService:
    """Application service for Deal Workflow — orchestrates domain services.

    Wires together:
    - DealLifecycleService — status transitions (canonical source of truth)
    - PlaybookService (PlaybookEngine) — stage/checkpoint/SLA definitions
    - CheckpointService — checkpoint completion tracking
    - SLAService — SLA tracking and overdue detection
    """

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._lifecycle = DealLifecycleService(session)
        self._playbook_repo = PlaybookRepository(session)
        self._playbook = PlaybookService(self._playbook_repo)
        self._checkpoint = CheckpointService(
            session=session,
            playbook_repo=self._playbook_repo,
            lifecycle_service=self._lifecycle,
            checkpoint_repo=CheckpointRepository(session),
        )
        self._sla = SLAService(
            session=session,
            playbook_repo=self._playbook_repo,
            sla_repo=SLARepository(session),
        )

    # ── Get workflow ───────────────────────────────────────────────

    async def get_workflow(self, deal_id: str) -> WorkflowResponse:
        """Get the complete workflow snapshot for a deal.

        Returns: current stage, checkpoints, SLA, next steps, allowed next statuses.
        """
        deal = await self._get_deal(deal_id)
        playbook = await self._playbook_repo.get_playbook(deal.id)

        response = WorkflowResponse(
            deal_id=deal_id,
            status=deal.status,
            lifecycle_stage=deal.lifecycle_stage,
        )

        # Current stage
        stage_key = await self._playbook_repo.get_current_stage_key(deal.id)
        if playbook and stage_key:
            stage = playbook.stage_map.get(stage_key)
            if stage:
                response.current_stage = WorkflowStage(
                    key=stage.key,
                    name=stage.name,
                    sequence=stage.sequence,
                    is_required=stage.is_required,
                    sla_days=stage.sla_days,
                )

                # Next stages
                for ns in playbook.next_stages(stage_key):
                    response.next_stages.append(
                        WorkflowStage(
                            key=ns.key,
                            name=ns.name,
                            sequence=ns.sequence,
                            is_required=ns.is_required,
                            sla_days=ns.sla_days,
                        )
                    )

        # Checkpoints (from DB, reflecting actual completion state)
        all_cps = await self._checkpoint._checkpoint_repo.find_by_deal(deal.id)
        response.checkpoints = [
            WorkflowCheckpoint(
                key=cp.checkpoint_key,
                label=cp.label,
                description=cp.description,
                is_required=cp.is_required,
                is_completed=cp.is_completed,
                completed_at=(
                    cp.completed_at.isoformat() if cp.completed_at else None
                ),
                completed_by=(
                    str(cp.completed_by) if getattr(cp, "completed_by", None) else None
                ),
            )
            for cp in all_cps
        ]

        # SLA
        active_sla = await self._sla.get_active_sla(deal)
        if active_sla:
            remaining = await self._sla.get_remaining_time(deal)
            response.sla = WorkflowSLA(
                due_date=active_sla.due_date.isoformat() if active_sla.due_date else None,
                status=active_sla.status,
                progress=active_sla.progress if hasattr(active_sla, "progress") else 0.0,
                is_overdue=await self._sla.check_overdue(deal),
                remaining_hours=(
                    remaining.total_seconds() / 3600.0 if remaining else None
                ),
            )

        # Allowed next statuses
        response.allowed_next_status = self._lifecycle.allowed_transitions(deal)

        return response

    # ── Advance workflow ───────────────────────────────────────────

    async def advance_workflow(
        self, deal_id: str, target: str, actor: str = "api"
    ) -> WorkflowResponse:
        """Advance a deal's workflow to the target status.

        Delegates to DealLifecycleService.transition() — the canonical source of truth.
        On success, commits the transaction and returns the updated workflow snapshot.

        Raises:
            NotFoundError: If the deal does not exist.
            InvalidTransitionError: If the transition is not allowed.
        """
        deal = await self._get_deal(deal_id)

        try:
            await self._lifecycle.transition(
                deal, target, actor=actor, reason=f"workflow_advance:{target}"
            )
        except InvalidTransitionError:
            raise

        await self._session.commit()

        return await self.get_workflow(deal_id)

    # ── Private helpers ────────────────────────────────────────────

    async def _get_deal(self, deal_id: str) -> Deal:
        """Get a deal by ID. Raises NotFoundError if not found."""
        deal = await self._session.get(Deal, uuid.UUID(deal_id))
        if deal is None:
            raise NotFoundError(message=f"Deal {deal_id} not found")
        return deal
