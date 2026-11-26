"""API routes for Deal Workflow operations (B4 Phase 2).

Thin adapters: validate input → call WorkflowApplicationService → return response.
No business logic in routes (Freeze v2 I7).
All through domain services (DealLifecycleService, PlaybookService, CheckpointService).

B4 Phase 3: Routes raise AppError subclasses (InvalidTransitionError, NotFoundError)
handled by the global AppError handler — no local HTTPException wrapping.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.api.dependencies import get_session
from backend.application.workflow_application_service import (
    WorkflowApplicationService,
    WorkflowCheckpoint,
    WorkflowResponse,
    WorkflowSLA,
    WorkflowStage,
)
from backend.core.exceptions.app_error import NotFoundError
from backend.models.deal import Deal
from backend.services.checkpoint_repository import CheckpointRepository
from backend.services.checkpoint_service import CheckpointService
from backend.services.deal_lifecycle_service import DealLifecycleService
from backend.services.playbook_repository import PlaybookRepository
from uuid import UUID

router = APIRouter(
    prefix="/deals/{deal_id}/workflow",
    tags=["Deal Workflow"],
)


# ═══════════════════════════════════════════════════════════════════
# Pydantic models for API (OpenAPI-annotated)
# ═══════════════════════════════════════════════════════════════════


class WorkflowStageModel(BaseModel):
    """A workflow stage from the playbook."""

    key: str = Field(..., description="Stage key", examples=["DOCUMENT_COLLECTION", "BANK_APPROVAL"])
    name: str = Field(..., description="Human-readable stage name", examples=["Сбор документов", "Одобрение банка"])
    sequence: int = Field(..., description="Stage order in the workflow")
    is_required: bool = Field(True, description="Whether this stage is mandatory")
    sla_days: int | None = Field(None, description="SLA deadline in days for this stage")

    class Config:
        from_attributes = True


class WorkflowCheckpointModel(BaseModel):
    """A checkpoint within a workflow stage."""

    key: str = Field(..., description="Checkpoint key", examples=["document_verification"])
    label: str = Field(..., description="Human-readable checkpoint label", examples=["Проверка документов"])
    description: str | None = Field(None, description="Checkpoint description")
    is_required: bool = Field(True, description="Whether this checkpoint is mandatory")
    is_completed: bool = Field(False, description="Whether this checkpoint is completed")
    completed_at: str | None = Field(None, description="ISO timestamp of completion")
    completed_by: str | None = Field(None, description="User who completed the checkpoint")

    class Config:
        from_attributes = True


class WorkflowSLAModel(BaseModel):
    """SLA tracking for the current workflow stage."""

    due_date: str | None = Field(None, description="ISO due date")
    status: str = Field("pending", description="SLA status", examples=["pending", "active", "warning", "breached", "completed"])
    progress: float = Field(0.0, description="Progress percentage (0-100)")
    is_overdue: bool = Field(False, description="Whether the SLA deadline has passed")
    remaining_hours: float | None = Field(None, description="Remaining hours until deadline")

    class Config:
        from_attributes = True


class WorkflowResponseModel(BaseModel):
    """Complete workflow snapshot for a deal."""

    deal_id: str = Field(..., description="Deal UUID")
    current_stage: WorkflowStageModel | None = Field(None, description="Current workflow stage")
    checkpoints: list[WorkflowCheckpointModel] = Field(default_factory=list, description="Checkpoints in the current stage")
    sla: WorkflowSLAModel | None = Field(None, description="SLA tracking for the current stage")
    next_stages: list[WorkflowStageModel] = Field(default_factory=list, description="Possible next stages")
    allowed_next_status: list[str] = Field(default_factory=list, description="Allowed next statuses from DealLifecycleService")

    class Config:
        from_attributes = True


class AdvanceWorkflowRequestModel(BaseModel):
    """POST /deals/{id}/workflow/advance — request body."""

    target: str = Field(..., description="Target deal status", examples=["verification", "mortgage"])
    actor: str = Field("api", description="Who initiated the advancement")
    reason: str = Field("", description="Reason for the advancement")


class AdvanceWorkflowResponseModel(BaseModel):
    """Response from advancing a workflow."""

    deal_id: str = Field(..., description="Deal UUID")
    status: str = Field(..., description="New deal status after advancement")
    lifecycle_stage: str = Field(..., description="Current lifecycle stage")
    allowed_next: list[str] = Field(default_factory=list, description="List of allowed next statuses")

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
# Routes — errors handled globally by AppError handler (B4 Phase 3)
# ═══════════════════════════════════════════════════════════════════


@router.get("", response_model=WorkflowResponseModel)
async def get_workflow(
    deal_id: str,
    service: WorkflowApplicationService = Depends(get_workflow_service),
) -> WorkflowResponseModel:
    """Get the complete workflow snapshot for a deal.

    Returns: current stage, checkpoints, SLA, next steps, allowed next statuses.
    Raises NotFoundError if deal doesn't exist — handled globally.
    """
    workflow = await service.get_workflow(deal_id)
    return _to_response(workflow)


@router.post("/advance", response_model=AdvanceWorkflowResponseModel)
async def advance_workflow(
    deal_id: str,
    body: AdvanceWorkflowRequestModel,
    service: WorkflowApplicationService = Depends(get_workflow_service),
) -> AdvanceWorkflowResponseModel:
    """Advance a deal's workflow to the target status.

    Uses DealLifecycleService.transition() — canonical source of truth
    for allowed transitions per ADR-042. Compliance gate is applied.
    Raises InvalidTransitionError, TransitionBlocked, NotFoundError — handled globally.
    """
    result = await service.advance_workflow(
        deal_id=deal_id,
        target=body.target,
        actor=body.actor,
    )
    return AdvanceWorkflowResponseModel(
        deal_id=result.deal_id,
        status=result.status,
        lifecycle_stage=result.lifecycle_stage,
        allowed_next=result.allowed_next_status,
    )


@router.get("/checkpoint", tags=["Deal Workflow"])
async def get_checkpoint_status(deal_id: str, session: AsyncSession = Depends(get_session)):
    """
    Get checkpoint status for a deal.
    Returns list of incomplete checkpoints with due dates from SLA.
    """
    from backend.services.checkpoint_repository import CheckpointRepository
    from backend.services.checkpoint_service import CheckpointService
    from backend.services.playbook_repository import PlaybookRepository
    from backend.services.deal_lifecycle_service import DealLifecycleService
    from backend.models.deal import Deal
    from uuid import UUID

    # Load the deal
    result = await session.execute(select(Deal).where(Deal.id == UUID(deal_id)))
    deal = result.scalar_one_or_none()
    if not deal:
        raise NotFoundError(f"Deal {deal_id} not found")

    checkpoint_repo = CheckpointRepository(session)
    playbook_repo = PlaybookRepository(session)
    lifecycle_service = DealLifecycleService(session)
    checkpoint_service = CheckpointService(session, playbook_repo, lifecycle_service, checkpoint_repo)

    incomplete = await checkpoint_service.missing_checkpoints(deal)

    checkpoints = []
    for cp in incomplete:
        checkpoints.append({
            "stage": cp.stage,
            "due_date": None,  # DealCheckpoint model doesn't have due_date directly
            "status": "completed" if cp.is_completed else "pending",
        })

    return {"deal_id": deal_id, "checkpoints": checkpoints}


@router.post("/check_overdue", tags=["Deal Workflow"])
async def trigger_checkpoint_deadline_check(deal_id: str, actor: str = "system", session: AsyncSession = Depends(get_session)):
    """
    Trigger SLA scan for a deal.
    Emits sla.breached event if deadlines are breached.
    """
    from backend.services.sla_service import SLAService
    from backend.services.playbook_repository import PlaybookRepository
    from backend.models.deal import Deal
    from uuid import UUID

    # Load the deal
    result = await session.execute(select(Deal).where(Deal.id == UUID(deal_id)))
    deal = result.scalar_one_or_none()
    if not deal:
        raise NotFoundError(f"Deal {deal_id} not found")

    playbook_repo = PlaybookRepository(session)
    sla_service = SLAService(session, playbook_repo)
    breach_occurred = await sla_service.check_overdue(deal)

    if breach_occurred:
        return {"message": "SLA breach event emitted", "deal_id": deal_id}
    else:
        return {"message": "No breach detected", "deal_id": deal_id}
