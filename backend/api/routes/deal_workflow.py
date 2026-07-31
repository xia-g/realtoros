"""API routes for Deal Workflow operations (B4 Phase 2).

Thin adapters: validate input → call WorkflowApplicationService → return response.
No business logic in routes (Freeze v2 I7).
All through domain services (DealLifecycleService, PlaybookService, CheckpointService).
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from backend.api.dependencies import get_session
from backend.application.workflow_application_service import (
    WorkflowApplicationService,
    WorkflowCheckpoint,
    WorkflowResponse,
    WorkflowSLA,
    WorkflowStage,
)
from backend.core.exceptions import InvalidTransitionError, NotFoundError

router = APIRouter(
    prefix="/deals/{deal_id}/workflow",
    tags=["Deal Workflow"],
)


# ═══════════════════════════════════════════════════════════════════
# Pydantic models for API
# ═══════════════════════════════════════════════════════════════════


class WorkflowStageModel(BaseModel):
    key: str
    name: str
    sequence: int
    is_required: bool = True
    sla_days: int | None = None

    class Config:
        from_attributes = True


class WorkflowCheckpointModel(BaseModel):
    key: str
    label: str
    description: str | None = None
    is_required: bool = True
    is_completed: bool = False
    completed_at: str | None = None
    completed_by: str | None = None

    class Config:
        from_attributes = True


class WorkflowSLAModel(BaseModel):
    due_date: str | None = None
    status: str = "pending"
    progress: float = 0.0
    is_overdue: bool = False
    remaining_hours: float | None = None

    class Config:
        from_attributes = True


class WorkflowResponseModel(BaseModel):
    deal_id: str
    current_stage: WorkflowStageModel | None = None
    checkpoints: list[WorkflowCheckpointModel] = []
    sla: WorkflowSLAModel | None = None
    next_stages: list[WorkflowStageModel] = []
    allowed_next_status: list[str] = []

    class Config:
        from_attributes = True


class AdvanceWorkflowRequestModel(BaseModel):
    """POST /deals/{id}/workflow/advance — request body."""

    target: str = Field(..., description="Target deal status")
    actor: str = "api"
    reason: str = ""


class AdvanceWorkflowResponseModel(BaseModel):
    deal_id: str
    status: str
    lifecycle_stage: str
    allowed_next: list[str] = []

    class Config:
        from_attributes = True


# ═══════════════════════════════════════════════════════════════════
# Dependency injection
# ═══════════════════════════════════════════════════════════════════


async def get_workflow_service(
    session: AsyncSession = Depends(get_session),
) -> WorkflowApplicationService:
    """FastAPI dependency — provides WorkflowApplicationService."""
    return WorkflowApplicationService(session)


# ═══════════════════════════════════════════════════════════════════
# Helpers
# ═══════════════════════════════════════════════════════════════════


def _to_response(r: WorkflowResponse) -> WorkflowResponseModel:
    """Convert application DTO to Pydantic response."""
    return WorkflowResponseModel(
        deal_id=r.deal_id,
        current_stage=(
            WorkflowStageModel(
                key=r.current_stage.key,
                name=r.current_stage.name,
                sequence=r.current_stage.sequence,
                is_required=r.current_stage.is_required,
                sla_days=r.current_stage.sla_days,
            )
            if r.current_stage
            else None
        ),
        checkpoints=[
            WorkflowCheckpointModel(
                key=cp.key,
                label=cp.label,
                description=cp.description,
                is_required=cp.is_required,
                is_completed=cp.is_completed,
                completed_at=cp.completed_at,
                completed_by=cp.completed_by,
            )
            for cp in r.checkpoints
        ],
        sla=(
            WorkflowSLAModel(
                due_date=r.sla.due_date,
                status=r.sla.status,
                progress=r.sla.progress,
                is_overdue=r.sla.is_overdue,
                remaining_hours=r.sla.remaining_hours,
            )
            if r.sla
            else None
        ),
        next_stages=[
            WorkflowStageModel(
                key=ns.key,
                name=ns.name,
                sequence=ns.sequence,
                is_required=ns.is_required,
                sla_days=ns.sla_days,
            )
            for ns in r.next_stages
        ],
        allowed_next_status=r.allowed_next_status,
    )


# ═══════════════════════════════════════════════════════════════════
# Routes
# ═══════════════════════════════════════════════════════════════════


@router.get("", response_model=WorkflowResponseModel)
async def get_workflow(
    deal_id: str,
    service: WorkflowApplicationService = Depends(get_workflow_service),
) -> WorkflowResponseModel:
    """Get the complete workflow snapshot for a deal.

    Returns: current stage, checkpoints, SLA, next steps, allowed next statuses.
    """
    try:
        workflow = await service.get_workflow(deal_id)
        return _to_response(workflow)
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.post("/advance", response_model=AdvanceWorkflowResponseModel)
async def advance_workflow(
    deal_id: str,
    body: AdvanceWorkflowRequestModel,
    service: WorkflowApplicationService = Depends(get_workflow_service),
) -> AdvanceWorkflowResponseModel:
    """Advance a deal's workflow to the target status.

    Uses DealLifecycleService.transition() — canonical source of truth
    for allowed transitions per ADR-042.
    """
    try:
        result = await service.advance_workflow(
            deal_id=deal_id,
            target=body.target,
            actor=body.actor,
        )
        return AdvanceWorkflowResponseModel(
            deal_id=result.deal_id,
            status=(
                result.current_stage.key
                if result.current_stage
                else body.target
            ),
            lifecycle_stage=(
                result.current_stage.name
                if result.current_stage
                else ""
            ),
            allowed_next=result.allowed_next_status,
        )
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except InvalidTransitionError as exc:
        raise HTTPException(
            status_code=422,
            detail=exc.to_dict(),
        )
