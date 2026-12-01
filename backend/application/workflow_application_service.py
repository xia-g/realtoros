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

from sqlalchemy import select, text
from sqlalchemy.exc import ProgrammingError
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


def _stage_order() -> list[str]:
    from backend.domains.deal.models import APPROVED_STAGE_TRANSITIONS

    return list(APPROVED_STAGE_TRANSITIONS)


WORKING_STAGE_ORDER = _stage_order()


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
        self._legacy_store: bool | None = None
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

    async def get_workflow(self, deal_id: str, *, tenant_id: str) -> WorkflowResponse:
        """Get the complete workflow snapshot for a deal.

        ``tenant_id`` is the trusted request tenant; the lookup is tenant-scoped,
        so a foreign deal answers 404 like a missing one (P45-IR-03).

        Returns: current stage, checkpoints, SLA, next steps, allowed next statuses.
        """
        deal = await self._get_deal(deal_id, tenant_id=tenant_id)

        response = WorkflowResponse(
            deal_id=deal_id,
            status=deal.status,
            lifecycle_stage=deal.lifecycle_stage,
        )

        # The playbook/checkpoint/SLA stores are optional extras: canonical
        # ``app.deals`` has no ``deal_workflows`` table (DDL freeze), so when
        # that legacy store is absent the snapshot is built from the approved
        # stage graph alone instead of failing the request (P45-IR-02/03).
        playbook = None
        stage_key = None
        all_cps = []
        active_sla = None
        if await self._legacy_store_available():
            try:
                playbook = await self._playbook_repo.get_playbook(deal.id)
                stage_key = await self._playbook_repo.get_current_stage_key(deal.id)
                all_cps = await self._checkpoint._checkpoint_repo.find_by_deal(deal.id)
                active_sla = await self._sla.get_active_sla(deal)
            except ProgrammingError as exc:
                if "does not exist" not in str(exc):
                    raise

        # Current stage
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

        # No playbook row: report the canonical stage from ``app.deals`` so the
        # workflow is still observable on a canonical-only database.
        if response.current_stage is None:
            from backend.models.deal import DEAL_STATUS_TO_STAGE

            stage_name = DEAL_STATUS_TO_STAGE.get(deal.status, deal.status)
            response.current_stage = WorkflowStage(
                key=stage_name,
                name=stage_name.replace("_", " ").title(),
                sequence=WORKING_STAGE_ORDER.index(stage_name) + 1
                if stage_name in WORKING_STAGE_ORDER
                else len(WORKING_STAGE_ORDER),
            )

        # Checkpoints (from DB, reflecting actual completion state)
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
        self,
        deal_id: str,
        target: str,
        *,
        tenant_id: str,
        reason: str = "",
        actor_user_id: str | None = None,
    ) -> WorkflowResponse:
        """Advance a deal's workflow to the target status.

        There is one stage-change implementation: this method delegates to
        ``DealApplicationService.advance_status`` (approved graph, tenant-scoped
        lookup, row change + outbox event in the caller's transaction), so the
        workflow route cannot drift from ``PATCH /deals/{id}/status`` (P45-IR-02).
        The caller commits.

        Raises:
            NotFoundError: If the deal does not exist in this tenant.
            InvalidTransitionError: If the transition is not allowed.
        """
        from backend.application.deal_application_service import DealApplicationService

        await DealApplicationService(self._session).advance_status(
            deal_id=deal_id,
            target=target,
            tenant_id=tenant_id,
            reason=reason or f"workflow_advance:{target}",
            actor_user_id=actor_user_id,
        )

        return await self.get_workflow(deal_id, tenant_id=tenant_id)

    # ── Private helpers ────────────────────────────────────────────

    async def _legacy_store_available(self) -> bool:
        """Whether the non-canonical ``deal_workflows`` store exists.

        The playbook, checkpoint and SLA readers all query that table. Canonic-
        al bootstrap does not create it (DDL freeze), and a failed SELECT there
        aborts the caller's transaction — which would roll back an advance that
        shares the session. Probe once with ``to_regclass`` before touching it.
        """
        if self._legacy_store is None:
            self._legacy_store = bool(
                await self._session.scalar(
                    text("SELECT to_regclass('public.deal_workflows') IS NOT NULL")
                )
            )
        return self._legacy_store

    async def _get_deal(self, deal_id: str, *, tenant_id: str) -> Deal:
        """Get a deal by ID inside the trusted tenant, else NotFoundError."""
        if not str(tenant_id or "").strip():
            raise NotFoundError(message=f"Deal {deal_id} not found")
        deal = await self._session.scalar(
            select(Deal).where(
                Deal.id == uuid.UUID(deal_id),
                Deal.tenant_id == uuid.UUID(str(tenant_id)),
                Deal.deleted_at.is_(None),
            )
        )
        if deal is None:
            raise NotFoundError(message=f"Deal {deal_id} not found")
        return deal
