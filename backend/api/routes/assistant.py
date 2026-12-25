"""API внутреннего бухгалтерского помощника.

POST /api/v1/assistant/ask — вопрос по сделке, комиссиям, объекту, клиенту,
документу или операциям; ответ строится по каноническим данным организации
и внутренней LLM.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from backend.api.deals import get_bound_deal_session
from backend.api.dependencies import (
    TenantContext,
    get_active_tenant_context,
    require_tenant_id,
)
from backend.application.assistant.service import AssistantService

router = APIRouter(prefix="/assistant", tags=["Assistant"])


class AssistantAskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    date_from: str | None = None
    date_to: str | None = None


@router.post("/ask")
async def ask_assistant(
    payload: AssistantAskRequest,
    session: AsyncSession = Depends(get_bound_deal_session),
    tenant: TenantContext = Depends(get_active_tenant_context),
):
    service = AssistantService(
        session,
        tenant_id=require_tenant_id(tenant),
        organization_id=str(tenant.organization_id),
        user_id=tenant.user_id,
    )
    try:
        result = await service.ask(
            payload.question,
            date_from=payload.date_from,
            date_to=payload.date_to,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    await session.commit()
    return result
