"""API routes for Deal Document operations (B4 Phase 2).

Thin adapters: validate input → call DocumentApplicationService → return response.
No business logic in routes (Freeze v2 I7).
All through domain services — no raw SQL in routes.

B4 Phase 3: Routes raise AppError subclasses (NotFoundError, ValidationError)
handled by the global AppError handler — no local HTTPException wrapping.
"""

from __future__ import annotations

from typing import AsyncGenerator
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from backend.api.dependencies import (
    TenantContext,
    get_active_tenant_context,
    get_current_user_or_403,
    get_session,
)
from backend.application.document_application_service import (
    DocumentApplicationService,
    DocumentResponse,
)
from backend.core.exceptions import NotFoundError, ValidationError
from backend.platform.database.tenant_binding import (
    ActorContext,
    bind_sqlalchemy_session,
    clear_sqlalchemy_session,
)

router = APIRouter(
    prefix="/deals/{deal_id}/documents",
    tags=["Deal Documents"],
)


# ═══════════════════════════════════════════════════════════════════
# Pydantic models for API
# ═══════════════════════════════════════════════════════════════════


class DocumentResponseModel(BaseModel):
    """Single document — API response."""

    id: str = Field(..., description="Document UUID or document_intake ID")
    document_type: str = Field(..., description="Document type", examples=["contract", "passport", "egrn_extract"])
    title: str = Field(..., description="Document title / file name")
    status: str = Field(..., description="Document status", examples=["received", "attached", "verified"])
    file_name: str = Field("", description="Original file name")
    file_path: str = Field("", description="File path on disk")
    file_size: int = Field(0, description="File size in bytes")
    mime_type: str = Field("", description="MIME type", examples=["application/pdf"])
    deal_id: str | None = Field(None, description="Linked deal UUID")
    document_role: str | None = Field(None, description="Document role in the deal", examples=["sale_contract", "passport_seller"])
    requirement_status: str | None = Field(None, description="Requirement fulfilment status", examples=["requested", "uploaded", "verified"])
    package_id: str | None = Field(None, description="DealDocumentPackage UUID")
    requirement_id: str | None = Field(None, description="DocumentRequirement UUID")
    requirement_label: str | None = Field(None, description="Human-readable requirement label")
    verified: bool = Field(False, description="Whether the document is verified")
    attached_at: str | None = Field(None, description="ISO timestamp when document was attached")
    created_at: str = Field("", description="ISO creation timestamp")
    updated_at: str = Field("", description="ISO update timestamp")

    class Config:
        from_attributes = True


class AttachDocumentRequestModel(BaseModel):
    """POST /deals/{id}/documents/attach — request body."""

    document_id: str = Field(..., description="Document UUID to attach")


# ═══════════════════════════════════════════════════════════════════
# Dependency injection
# ═══════════════════════════════════════════════════════════════════


async def get_bound_document_session(
    session: AsyncSession = Depends(get_session),
    tenant: TenantContext = Depends(get_active_tenant_context),
    user_id: str = Depends(get_current_user_or_403),
) -> AsyncGenerator[AsyncSession, None]:
    """Yield a session with the tenant actor bound for row-level security.

    The canonical document tables are protected by RLS policies that read
    ``app.current_tenant_id``; without this binding every read returns nothing
    or raises. Commit/rollback stays with ``get_session``.
    """
    actor = ActorContext(
        tenant_id=tenant.organization_id,
        user_id=UUID(user_id),
        actor_type="USER",
    )
    await bind_sqlalchemy_session(session, actor)
    try:
        yield session
    finally:
        await clear_sqlalchemy_session(session)


async def get_document_service(
    session: AsyncSession = Depends(get_bound_document_session),
) -> DocumentApplicationService:
    """FastAPI dependency — provides DocumentApplicationService."""
    return DocumentApplicationService(session)


# ═══════════════════════════════════════════════════════════════════
# Helpers
# ═══════════════════════════════════════════════════════════════════


def _to_response(d: DocumentResponse) -> DocumentResponseModel:
    """Convert application DTO to Pydantic response."""
    return DocumentResponseModel(
        id=d.id,
        document_type=d.document_type,
        title=d.title,
        status=d.status,
        file_name=d.file_name,
        file_path=d.file_path,
        file_size=d.file_size,
        mime_type=d.mime_type,
        deal_id=d.deal_id,
        document_role=d.document_role,
        requirement_status=d.requirement_status,
        package_id=d.package_id,
        requirement_id=d.requirement_id,
        requirement_label=d.requirement_label,
        verified=d.verified,
        attached_at=d.attached_at,
        created_at=d.created_at,
        updated_at=d.updated_at,
    )


# ═══════════════════════════════════════════════════════════════════
# Routes — errors handled globally by AppError handler (B4 Phase 3)
# ═══════════════════════════════════════════════════════════════════


@router.get("", response_model=list[DocumentResponseModel])
async def get_documents(
    deal_id: str,
    service: DocumentApplicationService = Depends(get_document_service),
    tenant: TenantContext = Depends(get_active_tenant_context),
) -> list[DocumentResponseModel]:
    """Get all documents attached to a deal.

    Reads the canonical model: app.documents joined with the latest
    app.document_versions row for file metadata, and app.deal_document_packages
    joined to app.document_requirements for completeness.
    Raises NotFoundError if deal doesn't exist or belongs to another tenant.
    """
    docs = await service.get_documents(
        deal_id,
        organization_id=str(tenant.organization_id),
    )
    return [_to_response(d) for d in docs]


@router.post("/attach", response_model=DocumentResponseModel, status_code=201)
async def attach_document(
    deal_id: str,
    body: AttachDocumentRequestModel,
    service: DocumentApplicationService = Depends(get_document_service),
    tenant: TenantContext = Depends(get_active_tenant_context),
) -> DocumentResponseModel:
    """Attach a canonical document (app.documents) to a deal.

    Idempotent: if already attached, returns the existing entry.
    Fills the matching app.deal_document_packages slot.
    Raises NotFoundError/ValidationError — handled globally.
    """
    doc = await service.attach_document(
        deal_id=deal_id,
        document_id=body.document_id,
        organization_id=str(tenant.organization_id),
    )
    return _to_response(doc)
