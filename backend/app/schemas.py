"""Pydantic v2 API request and response schemas (extra='forbid')."""
from pydantic import BaseModel, ConfigDict, Field
from typing import Optional, List, Dict, Any
from uuid import UUID


class BaseSchema(BaseModel):
    model_config = ConfigDict(
        from_attributes=True,
        populate_by_name=True,
        extra="forbid",
    )


# Auth Schemas
class TokenRequest(BaseSchema):
    tenant_id: UUID
    user_id: Optional[UUID] = None
    actor_type: str = "USER"
    service_id: Optional[str] = None
    scopes: List[str] = Field(default_factory=lambda: ["*"])


class TokenResponse(BaseSchema):
    access_token: str
    token_type: str = "Bearer"
    expires_in: int = 3600


# Client Schemas
class CreateClientRequest(BaseSchema):
    full_name: str
    phone: str
    email: Optional[str] = None


class QualifyClientRequest(BaseSchema):
    assigned_realtor_id: UUID
    budget_min: float
    budget_max: float
    property_type: str = "apartment"


class ClientResponse(BaseSchema):
    id: UUID
    tenant_id: UUID
    full_name: str
    phone: str
    email: Optional[str] = None
    status: str
    version: int


# Deal Schemas
class CreateDealRequest(BaseSchema):
    deal_number: str
    transaction_price: float
    property_id: UUID


class AdvanceDealStageRequest(BaseSchema):
    target_stage: str
    cancellation_reason: Optional[str] = None


class DealResponse(BaseSchema):
    id: UUID
    tenant_id: UUID
    deal_number: str
    property_id: UUID
    lead_agent_id: UUID
    transaction_price: float
    deal_stage: str
    version: int


# Accounting Schemas
class PostingLegItem(BaseSchema):
    account_number: str
    debit_amount: float
    credit_amount: float


class RecordPostingRequest(BaseSchema):
    description: str
    legs: List[PostingLegItem]
    deal_id: Optional[UUID] = None


class PostingResponse(BaseSchema):
    id: UUID
    tenant_id: UUID
    description: str
    total_debit: float
    total_credit: float


# AI Schemas
class AIToolExecutionRequest(BaseSchema):
    domain_id: str
    tool_name: str
    required_autonomy: str  # 'L0'..'L5'
    arguments: Dict[str, Any]
    required_gate: Optional[str] = None  # 'G1'..'G5'


class AIExecutionResponse(BaseSchema):
    status: str
    tool: Optional[str] = None
    approval_id: Optional[str] = None
    required_gate: Optional[str] = None
    message: Optional[str] = None
    result: Optional[Dict[str, Any]] = None
