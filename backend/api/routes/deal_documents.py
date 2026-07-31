"""API routes for Deal Document operations (B4 Phase 2).

Thin adapters: validate input → call DocumentApplicationService → return response.
No business logic in routes (Freeze v2 I7).
All through domain services — no raw SQL in routes.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from backend.api.dependencies import get_session
from backend.application.document_application_service import (
    DocumentApplicationService,
    DocumentResponse,
)
from backend.core.exceptions import NotFoundError, ValidationError

router = APIRouter(
    prefix="/deals/{deal_id}/documents",
    tags=["Deal Documents"],
)


# ═══════════════════════════════════════════════════════════════════
# Pydantic models for API
# ═══════════════════════════════════════════════════════════════════


class DocumentResponseModel(BaseModel):
    """Single document — API response."""

    id: str
    document_type: str
    title: str
    status: str
    file_name: str
    file_path: str = ""
    file_size: int = 0
    mime_type: str = ""
    deal_id: str | None = None
    document_role: str | None = None
    requirement_status: str | None = None
    package_id: str | None = None
    requirement_id: str | None = None
    requirement_label: str | None = None
    verified: bool = False
    attached_at: str | None = None
    created_at: str = ""
    updated_at: str = ""

    class Config:
        from_attributes = True


class AttachDocumentRequestModel(BaseModel):
    """POST /deals/{id}/documents/attach — request body."""

    document_id: str


# ═══════════════════════════════════════════════════════════════════
# Dependency injection
# ═══════════════════════════════════════════════════════════════════


async def get_document_service(
    session: AsyncSession = Depends(get_session),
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
# Routes
# ═══════════════════════════════════════════════════════════════════


@router.get("", response_model=list[DocumentResponseModel])
async def get_documents(
    deal_id: str,
    service: DocumentApplicationService = Depends(get_document_service),
) -> list[DocumentResponseModel]:
    """Get all documents attached to a deal."""
    try:
        docs = await service.get_documents(deal_id)
        return [_to_response(d) for d in docs]
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.post("/attach", response_model=DocumentResponseModel, status_code=201)
async def attach_document(
    deal_id: str,
    body: AttachDocumentRequestModel,
    service: DocumentApplicationService = Depends(get_document_service),
) -> DocumentResponseModel:
    """Attach a document to a deal."""
    try:
        doc = await service.attach_document(
            deal_id=deal_id,
            document_id=body.document_id,
        )
        return _to_response(doc)
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
