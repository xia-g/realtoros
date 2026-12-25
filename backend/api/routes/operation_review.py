"""API минизадач разбора операций и списка несозданных сделок.

Эндпоинты:
  GET  /api/v1/accounting/operations/review
  POST /api/v1/accounting/operations/review/{task_id}/answer
  GET  /api/v1/accounting/operations/uncreated-deals
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from backend.api.deals import get_bound_deal_session
from backend.api.dependencies import (
    TenantContext,
    get_active_tenant_context,
    require_tenant_id,
)
from backend.application.operation_review import OperationReviewService

router = APIRouter(prefix="/accounting/operations", tags=["Accounting Operations"])


class TaskAnswerRequest(BaseModel):
    contour: Literal["white", "grey"] | None = None
    deal_id: str | None = None
    status: Literal["needs_review", "pending_question", "resolved", "dismissed"] | None = None
    note: str | None = Field(default=None, max_length=1000)


@router.get("/review")
async def list_review_tasks(
    status: str | None = Query(default=None),
    contour: str | None = Query(default=None),
    question_code: str | None = Query(default=None),
    document_id: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_bound_deal_session),
    tenant: TenantContext = Depends(get_active_tenant_context),
):
    """Минизадачи разбора операций: что за операция, контур, сделка."""
    return await OperationReviewService(session).list_tasks(
        tenant_id=require_tenant_id(tenant),
        status=status,
        contour=contour,
        question_code=question_code,
        document_id=document_id,
        limit=limit,
        offset=offset,
    )


@router.post("/review/{task_id}/answer")
async def answer_review_task(
    task_id: str,
    payload: TaskAnswerRequest,
    session: AsyncSession = Depends(get_bound_deal_session),
    tenant: TenantContext = Depends(get_active_tenant_context),
):
    """Ответ пользователя: белая/серая бухгалтерия, привязка к сделке."""
    try:
        task = await OperationReviewService(session).answer_task(
            tenant_id=require_tenant_id(tenant),
            task_id=task_id,
            contour=payload.contour,
            deal_id=payload.deal_id,
            status=payload.status,
            actor_id=tenant.user_id,
            note=payload.note,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if task is None:
        raise HTTPException(status_code=404, detail="TASK_NOT_FOUND")
    return task


@router.get("/uncreated-deals")
async def list_uncreated_deals(
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_bound_deal_session),
    tenant: TenantContext = Depends(get_active_tenant_context),
):
    """Поступления без сделки — список не созданных сделок."""
    return await OperationReviewService(session).uncreated_deals(
        tenant_id=require_tenant_id(tenant),
        limit=limit,
        offset=offset,
    )
