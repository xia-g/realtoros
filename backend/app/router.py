"""FastAPI domain routes for Auth, CRM, Deals, Accounting, and AI.

Every persistence-facing route receives a per-request ``PostgresUnitOfWork``
from ``get_unit_of_work`` which binds the authenticated tenant/actor context via
``app.bind_session`` and releases the session afterwards. There is no in-memory
persistence path.
"""
from fastapi import APIRouter, Depends, HTTPException, status
from uuid import UUID

from backend.app.schemas import (
    TokenRequest, TokenResponse,
    CreateClientRequest, QualifyClientRequest, ClientResponse,
    CreateDealRequest, AdvanceDealStageRequest, DealResponse,
    RecordPostingRequest, PostingResponse,
    AIToolExecutionRequest, AIExecutionResponse,
)
from backend.platform.session.context import TenantContext
from backend.platform.session.dependencies import get_tenant_context
from backend.platform.auth.token import create_jwt_token
from backend.platform.database.postgres_repository import create_repository
from backend.platform.database.postgres_uow import PostgresUnitOfWork
from backend.platform.database.uow_dependency import get_unit_of_work
from backend.platform.audit.recorder import AuditRecorder
from backend.platform.ai_gateway.legal_registry import LegalGateRegistry
from backend.platform.ai_gateway.autonomy import AutonomyLevel
from backend.platform.ai_gateway.gates import ApprovalGateType
from backend.domains.crm.models import Client
from backend.domains.deal.models import Deal
from backend.infrastructure.accounting.ledger_repository import PostgresLedgerEntryRepository
from backend.platform.errors.base import DomainInvariantError
from sqlalchemy.exc import IntegrityError
from backend.domains.crm.application.client_service import ClientApplicationService
from backend.domains.deal.application.deal_service import DealApplicationService
from backend.domains.accounting.application.accounting_service import AccountingApplicationService
from backend.domains.ai_agents.application.ai_orchestration_service import AIOrchestrationService

# Singletons / adapters for application runtime (stateless, safe to share)
_legal_reg = LegalGateRegistry()
_audit_rec = AuditRecorder()
_ai_service = AIOrchestrationService(_legal_reg, _audit_rec)


# Routers
auth_router = APIRouter(prefix="/auth", tags=["Auth"])
client_router = APIRouter(prefix="/clients", tags=["CRM"])
deal_router = APIRouter(prefix="/deals", tags=["Deals"])
accounting_router = APIRouter(prefix="/accounting", tags=["Accounting"])
ai_router = APIRouter(prefix="/ai", tags=["AI"])


def _client_response(client: Client) -> ClientResponse:
    return ClientResponse(
        id=client.id,
        tenant_id=client.tenant_id,
        full_name=client.full_name,
        phone=client.phone,
        email=client.email,
        status=client.status,
        version=client.version,
    )


def _deal_response(deal: Deal) -> DealResponse:
    return DealResponse(
        id=deal.id,
        tenant_id=deal.tenant_id,
        deal_number=deal.deal_number,
        property_id=deal.property_id,
        lead_agent_id=deal.lead_agent_id,
        transaction_price=deal.transaction_price,
        deal_stage=deal.deal_stage,
        version=deal.version,
    )


# Auth Routes
@auth_router.post("/token", response_model=TokenResponse)
async def issue_token(req: TokenRequest):
    payload = {
        "tid": str(req.tenant_id),
        "actor_type": req.actor_type,
        "scopes": req.scopes,
    }
    if req.actor_type == "USER" and req.user_id:
        payload["sub"] = str(req.user_id)
    elif req.actor_type in ("SERVICE", "WORKER") and req.service_id:
        payload["service_id"] = req.service_id

    token = create_jwt_token(payload)
    return TokenResponse(access_token=token)


# Client Routes
@client_router.post("", response_model=ClientResponse, status_code=status.HTTP_201_CREATED)
async def create_client(
    req: CreateClientRequest,
    ctx: TenantContext = Depends(get_tenant_context),
    uow: PostgresUnitOfWork = Depends(get_unit_of_work),
):
    client_repo = create_repository(uow.session, Client, actor_id=ctx.user_id)
    client_service = ClientApplicationService(client_repo, uow)
    client = await client_service.create_lead(ctx, req.full_name, req.phone, req.email)
    return _client_response(client)


@client_router.post("/{client_id}/qualify", response_model=ClientResponse)
async def qualify_client(
    client_id: UUID,
    req: QualifyClientRequest,
    ctx: TenantContext = Depends(get_tenant_context),
    uow: PostgresUnitOfWork = Depends(get_unit_of_work),
):
    client_repo = create_repository(uow.session, Client, actor_id=ctx.user_id)
    client_service = ClientApplicationService(client_repo, uow)
    client = await client_service.qualify_client(
        ctx=ctx,
        client_id=client_id,
        assigned_realtor_id=req.assigned_realtor_id,
        budget_min=req.budget_min,
        budget_max=req.budget_max,
        property_type=req.property_type,
    )
    return _client_response(client)


# Deal Routes
@deal_router.post("", response_model=DealResponse, status_code=status.HTTP_201_CREATED)
async def create_deal(
    req: CreateDealRequest,
    ctx: TenantContext = Depends(get_tenant_context),
    uow: PostgresUnitOfWork = Depends(get_unit_of_work),
):
    deal_repo = create_repository(uow.session, Deal, actor_id=ctx.user_id)
    deal_service = DealApplicationService(deal_repo, uow)
    deal = await deal_service.create_deal(
        ctx,
        req.deal_number,
        transaction_price=req.transaction_price,
        property_id=req.property_id,
    )
    return _deal_response(deal)


@deal_router.post("/{deal_id}/advance-stage", response_model=DealResponse)
async def advance_deal_stage(
    deal_id: UUID,
    req: AdvanceDealStageRequest,
    ctx: TenantContext = Depends(get_tenant_context),
    uow: PostgresUnitOfWork = Depends(get_unit_of_work),
):
    """Legacy stage-change entry — refused.

    The only stage-change path is ``PATCH /deals/{id}/status`` through
    ``backend.api.deals`` and ``DealApplicationService``. This router is not
    mounted in the production runtime (``backend.main:app`` mounts
    ``backend.api.router``), so the handler fails closed instead of becoming a
    second transition graph if this factory is ever mounted again (P45-IR-02).
    """
    raise HTTPException(
        status_code=status.HTTP_405_METHOD_NOT_ALLOWED,
        detail="STAGE_CHANGE_ENTRY_RETIRED: use PATCH /deals/{deal_id}/status",
    )


# Accounting Routes
@accounting_router.post("/postings", response_model=PostingResponse, status_code=status.HTTP_201_CREATED)
async def record_posting(
    req: RecordPostingRequest,
    ctx: TenantContext = Depends(get_tenant_context),
    uow: PostgresUnitOfWork = Depends(get_unit_of_work),
):
    ledger_repo = PostgresLedgerEntryRepository(uow.session, actor_id=ctx.user_id)
    accounting_service = AccountingApplicationService(ledger_repo, uow)
    legs = [(item.account_number, item.debit_amount, item.credit_amount) for item in req.legs]
    try:
        entry = await accounting_service.record_transaction(ctx, req.description, legs, req.deal_id)
    except DomainInvariantError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"error": {"code": "POSTING_INCOMPLETE", "message": str(exc)}},
        ) from exc
    except IntegrityError as exc:
        pgcode = getattr(exc.orig, "pgcode", None)
        if pgcode == "23514":
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={"error": {"code": "POSTING_INCOMPLETE", "message": str(exc.orig)}},
            ) from exc
        if pgcode == "23503":
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={"error": {"code": "POSTING_REFERENCE_INVALID", "message": str(exc.orig)}},
            ) from exc
        raise
    tot_debit = sum(leg.debit_amount for leg in entry.legs)
    tot_credit = sum(leg.credit_amount for leg in entry.legs)
    return PostingResponse(
        id=entry.id,
        tenant_id=entry.tenant_id,
        description=entry.description,
        total_debit=tot_debit,
        total_credit=tot_credit,
    )


# AI Routes
@ai_router.post("/execute-tool", response_model=AIExecutionResponse)
async def execute_tool(req: AIToolExecutionRequest, ctx: TenantContext = Depends(get_tenant_context)):
    autonomy = AutonomyLevel(req.required_autonomy)
    gate = ApprovalGateType(req.required_gate) if req.required_gate else None
    result = await _ai_service.request_tool_execution(
        ctx=ctx,
        domain_id=req.domain_id,
        tool_name=req.tool_name,
        required_autonomy=autonomy,
        arguments=req.arguments,
        required_gate=gate,
    )
    return AIExecutionResponse(**result)


@ai_router.post("/approvals/{approval_id}/grant")
async def grant_approval(approval_id: str, ctx: TenantContext = Depends(get_tenant_context)):
    appr = _ai_service.grant_approval(approval_id, ctx)
    return {"status": "GRANTED", "approval_id": str(appr.id), "approved_by": str(appr.approved_by)}
