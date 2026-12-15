"""Canonical Document API — upload, retrieval, lifecycle, promote-to-deal.

P0.6-M5 vertical slice against the approved Package C canonical model:

    POST   /api/v1/documents/upload                     — upload + metadata
    GET    /api/v1/documents                            — tenant-scoped list
    GET    /api/v1/documents/list                       — legacy path alias
    GET    /api/v1/documents/{document_id}              — detail + latest version
    GET    /api/v1/documents/{document_id}/status       — lifecycle state
    POST   /api/v1/documents/{document_id}/transition   — lifecycle transition
    POST   /api/v1/documents/{document_id}/mark-ready   — transition to READY
    POST   /api/v1/documents/{document_id}/promote-to-deal — attach to a deal

All endpoints require an authenticated user with an active organization
membership. Tenant context is bound to the SQLAlchemy session via
``app.bind_session`` before any query, so PostgreSQL FORCE RLS
(``tenant_id = app.require_tenant_id()``) enforces isolation in addition to
the explicit ``tenant_id`` predicates in every statement.

Storage: binaries go through the existing storage composition root
(``backend.infrastructure.storage``) — S3 when the S3 write path is enabled,
otherwise the write-enabled local adapter with the same path-safety rules.

This module replaces the legacy intake-based implementation
(``public.document_intake`` / ``public.documents``) that does not exist in the
canonical database. No legacy document model is duplicated here.
"""

from __future__ import annotations

from typing import AsyncGenerator, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import text
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from backend.api.dependencies import (
    get_active_tenant_context,
    get_current_user_or_403,
    get_session,
    TenantContext,
)
from backend.application.document_service import (
    CANONICAL_TRANSITIONS,
    MAX_UPLOAD_BYTES,
    DocumentService,
)
from backend.core.exceptions import ValidationError
from backend.platform.database.tenant_binding import (
    ActorContext,
    bind_sqlalchemy_session,
    clear_sqlalchemy_session,
)

router = APIRouter()


# ── Response / request models ──────────────────────────────────────────


class DocumentFileModel(BaseModel):
    file_name: str = ""
    file_size_bytes: int = 0
    mime_type: str = ""
    sha256_hash: str = ""
    storage_path: str = ""
    uploaded_at: str | None = None


class DocumentResponseModel(BaseModel):
    document_id: str
    tenant_id: str
    deal_id: str | None = None
    property_id: str | None = None
    client_id: str | None = None
    document_type: str = ""
    title: str = ""
    lifecycle_state: str = ""
    is_confidential: bool = True
    version: int = 1
    created_at: str | None = None
    updated_at: str | None = None
    recognition_job_id: str | None = None
    file: DocumentFileModel = Field(default_factory=DocumentFileModel)


class DocumentListResponseModel(BaseModel):
    items: list[DocumentResponseModel]
    total: int
    limit: int
    offset: int


class DocumentStatusModel(BaseModel):
    document_id: str
    lifecycle_state: str
    allowed_transitions: list[str]
    is_terminal: bool


class TransitionRequestModel(BaseModel):
    target_state: str | None = Field(None, description="Target canonical lifecycle state")
    target_status: str | None = Field(None, description="Alias of target_state (legacy clients)")


class TransitionResultModel(BaseModel):
    document_id: str
    lifecycle_state: str
    previous_state: str
    allowed_transitions: list[str]


class PromoteToDealRequestModel(BaseModel):
    deal_id: str | None = Field(None, description="Target deal UUID (tenant-owned)")


class PromoteToDealResultModel(BaseModel):
    status: str = Field(..., examples=["promoted", "already_promoted"])
    document_id: str
    deal_id: str
    previous_deal_id: str | None = None
    lifecycle_state: str


# ── Dependencies ───────────────────────────────────────────────────────


async def get_bound_document_session(
    session: AsyncSession = Depends(get_session),
    tenant: TenantContext = Depends(get_active_tenant_context),
    user_id: str = Depends(get_current_user_or_403),
) -> AsyncGenerator[AsyncSession, None]:
    """Session with tenant + actor context bound (commit owned by get_session)."""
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


def get_document_service(
    session: AsyncSession = Depends(get_bound_document_session),
) -> DocumentService:
    return DocumentService(session)


# ── Upload ─────────────────────────────────────────────────────────────


@router.post("/upload", response_model=DocumentResponseModel, status_code=201)
async def upload_document(
    file: UploadFile = File(...),
    document_type: str = Form("other"),
    title: str = Form(""),
    deal_id: str = Form(""),
    property_id: str = Form(""),
    client_id: str = Form(""),
    tenant: TenantContext = Depends(get_active_tenant_context),
    user_id: str = Depends(get_current_user_or_403),
    service: DocumentService = Depends(get_document_service),
) -> DocumentResponseModel:
    """Upload a document: validate → store binary → persist metadata + version.

    The binary is written before the metadata transaction; a failed metadata
    write removes the stored object again (compensation), so a document row is
    never published without its file and vice versa.
    """
    # Read at most one byte past the ceiling so oversized input is rejected
    # deterministically instead of being buffered entirely.
    content = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(content) > MAX_UPLOAD_BYTES:
        raise ValidationError(
            f"File exceeds the {MAX_UPLOAD_BYTES} byte limit",
            details={"code": "FILE_TOO_LARGE", "max_bytes": MAX_UPLOAD_BYTES},
        )

    result = await service.upload_document(
        tenant_id=tenant.organization_id,
        user_id=UUID(user_id),
        content=content,
        filename=file.filename,
        content_type=file.content_type,
        document_type=document_type,
        title=title or None,
        deal_id=deal_id or None,
        property_id=property_id or None,
        client_id=client_id or None,
    )
    return DocumentResponseModel(**result)


# ── Reads ──────────────────────────────────────────────────────────────


@router.get("", response_model=DocumentListResponseModel)
@router.get("/list", response_model=DocumentListResponseModel)
async def list_documents(
    deal_id: str | None = Query(None, description="Filter by deal UUID"),
    lifecycle_state: str | None = Query(
        None, description="Filter by canonical lifecycle state"
    ),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    tenant: TenantContext = Depends(get_active_tenant_context),
    service: DocumentService = Depends(get_document_service),
    session: AsyncSession = Depends(get_bound_document_session),
) -> DocumentListResponseModel:
    """List the caller's tenant documents (newest first)."""
    result = await service.list_documents(
        tenant_id=tenant.organization_id,
        deal_id=deal_id,
        lifecycle_state=lifecycle_state,
        limit=limit,
        offset=offset,
    )
    # Карточка документа ведёт обратно в мастер пост-OCR: отдаём job рядом со
    # списком, иначе ссылка «Открыть мастер» не рендерится.
    docs = result.get("items") or result.get("documents") or []
    job_ids = await _intake_job_ids(
        session,
        [d["document_id"] for d in docs if d.get("document_id")],
        tenant.organization_id,
    )
    for doc in docs:
        doc["recognition_job_id"] = job_ids.get(str(doc.get("document_id")))
    return DocumentListResponseModel(**result)


@router.get("/{document_id}", response_model=DocumentResponseModel)
async def get_document(
    document_id: str,
    tenant: TenantContext = Depends(get_active_tenant_context),
    service: DocumentService = Depends(get_document_service),
    session: AsyncSession = Depends(get_bound_document_session),
) -> DocumentResponseModel:
    """Get one document by id. Cross-tenant ids resolve as 404."""
    result = await service.get_document(
        tenant_id=tenant.organization_id, document_id=document_id
    )
    job_id = await _intake_job_id(session, document_id, tenant.organization_id)
    return DocumentResponseModel(**result, recognition_job_id=job_id)


@router.get("/{document_id}/status", response_model=DocumentStatusModel)
async def get_document_status(
    document_id: str,
    tenant: TenantContext = Depends(get_active_tenant_context),
    service: DocumentService = Depends(get_document_service),
) -> DocumentStatusModel:
    """Return the document's lifecycle state and allowed transitions."""
    doc = await service.get_document(
        tenant_id=tenant.organization_id, document_id=document_id
    )
    state = (doc["lifecycle_state"] or "").upper()
    return DocumentStatusModel(
        document_id=doc["document_id"],
        lifecycle_state=state,
        allowed_transitions=list(CANONICAL_TRANSITIONS.get(state, ())),
        is_terminal=state == "ARCHIVED",
    )


# ── Lifecycle ──────────────────────────────────────────────────────────


@router.post("/{document_id}/transition", response_model=TransitionResultModel)
async def transition_document(
    document_id: str,
    body: TransitionRequestModel,
    tenant: TenantContext = Depends(get_active_tenant_context),
    user_id: str = Depends(get_current_user_or_403),
    service: DocumentService = Depends(get_document_service),
) -> TransitionResultModel:
    """Advance a document along the canonical lifecycle."""
    target: Optional[str] = body.target_state or body.target_status
    result = await service.transition(
        tenant_id=tenant.organization_id,
        user_id=UUID(user_id),
        document_id=document_id,
        target_state=target or "",
    )
    return TransitionResultModel(**result)


@router.post("/{document_id}/mark-ready", response_model=TransitionResultModel)
async def mark_document_ready(
    document_id: str,
    tenant: TenantContext = Depends(get_active_tenant_context),
    user_id: str = Depends(get_current_user_or_403),
    service: DocumentService = Depends(get_document_service),
) -> TransitionResultModel:
    """Transition a document to READY (requires ANALYZED)."""
    result = await service.transition(
        tenant_id=tenant.organization_id,
        user_id=UUID(user_id),
        document_id=document_id,
        target_state="READY",
        event_type="DOCUMENT_READY",
    )
    return TransitionResultModel(**result)


# ── Promote to deal ────────────────────────────────────────────────────


@router.post(
    "/{document_id}/promote-to-deal", response_model=PromoteToDealResultModel
)
async def promote_document_to_deal(
    document_id: str,
    body: PromoteToDealRequestModel | None = None,
    deal_id: str | None = Query(None, description="Target deal UUID (alternative to body)"),
    tenant: TenantContext = Depends(get_active_tenant_context),
    user_id: str = Depends(get_current_user_or_403),
    service: DocumentService = Depends(get_document_service),
) -> PromoteToDealResultModel:
    """Attach an eligible tenant document to a tenant-owned deal.

    Idempotent for the same target deal (``already_promoted``); a document
    already linked to a *different* deal is refused with 409. Cross-tenant
    document or deal ids resolve as 404 (no existence hints).
    """
    target_deal = (body.deal_id if body else None) or deal_id
    if not target_deal:
        raise ValidationError(
            "deal_id is required to promote a document",
            details={"code": "MISSING_FIELD", "field": "deal_id"},
        )
    result = await service.promote_to_deal(
        tenant_id=tenant.organization_id,
        user_id=UUID(user_id),
        document_id=document_id,
        deal_id=target_deal,
    )
    return PromoteToDealResultModel(**result)


@router.post(
    "/{document_id}/bind-to-deal/{deal_id}", response_model=PromoteToDealResultModel
)
async def bind_document_to_deal(
    document_id: str,
    deal_id: str,
    tenant: TenantContext = Depends(get_active_tenant_context),
    user_id: str = Depends(get_current_user_or_403),
    service: DocumentService = Depends(get_document_service),
) -> PromoteToDealResultModel:
    """Path-parameter form of ``promote-to-deal`` (same canonical semantics)."""
    result = await service.promote_to_deal(
        tenant_id=tenant.organization_id,
        user_id=UUID(user_id),
        document_id=document_id,
        deal_id=deal_id,
    )
    return PromoteToDealResultModel(**result)


__all__ = ["router", "get_bound_document_session", "get_document_service"]


# ── Operator actions on a recognised document ──────────────────────────


async def _intake_job_ids(
    session: AsyncSession, document_ids: list[str], tenant_id: UUID
) -> dict[str, str]:
    """Batch variant of :func:`_intake_job_id` for the documents list."""
    if not document_ids:
        return {}
    rows = (
        await session.execute(
            text(
                """
                SELECT CAST(canonical_document_id AS text) AS document_id,
                       CAST(id AS text) AS job_id
                  FROM accounting.document_intake
                 WHERE canonical_document_id = ANY(CAST(:ids AS uuid[]))
                """
            ),
            {"ids": document_ids},
        )
    ).mappings().all()
    return {row["document_id"]: row["job_id"] for row in rows}


async def _intake_job_id(session: AsyncSession, document_id: str, tenant_id: UUID) -> str | None:
    """The intake job behind a canonical document (both id shapes are accepted)."""
    row = (
        await session.execute(
            text(
                """
                SELECT CAST(i.id AS text) AS job_id
                  FROM accounting.document_intake i
                 WHERE i.canonical_document_id = CAST(:document_id AS uuid)
                 LIMIT 1
                """
            ),
            {"document_id": document_id},
        )
    ).mappings().first()
    if row:
        return row["job_id"]
    raw = document_id.replace("-", "")
    if len(raw) == 32:
        row = (
            await session.execute(
                text(
                    "SELECT CAST(document_id AS text) AS job_id FROM public.document_intake "
                    "WHERE document_id = :document_id AND organization_id = :tenant_id"
                ),
                {"document_id": document_id, "tenant_id": str(tenant_id)},
            )
        ).mappings().first()
        if row:
            return row["job_id"]
    return None


@router.post("/{document_id}/create-deal")
async def create_deal_from_document(
    document_id: str,
    session: AsyncSession = Depends(get_bound_document_session),
    tenant: TenantContext = Depends(get_active_tenant_context),
    user_id: str = Depends(get_current_user_or_403),
) -> dict:
    """Create a deal from the recognised data — the operator pressed the button.

    The import wizard shows every extracted field and then asks; this endpoint is
    the same decision reached from the documents list, so both go through
    ``apply_manual_decision`` (which overrides the auto-flags for this call).
    """
    from backend.api.routes.uploads import apply_manual_decision
    from backend.api.tenant_accounting import AccountingTenant

    job_id = await _intake_job_id(session, document_id, tenant.organization_id)
    if job_id is None:
        raise HTTPException(status_code=404, detail="DOCUMENT_HAS_NO_RECOGNITION")

    accounting_tenant = AccountingTenant(
        user_id=str(user_id),
        organization_id=tenant.organization_id,
        company_id="",
        role_code=tenant.role_code,
        membership_id=tenant.membership_id,
    )
    return await apply_manual_decision(
        job_id=job_id, tenant=accounting_tenant, action="create_deal"
    )


@router.get("/{document_id}/source")
async def download_document_source(
    document_id: str,
    session: AsyncSession = Depends(get_bound_document_session),
    tenant: TenantContext = Depends(get_active_tenant_context),
):
    """The original file the document was recognised from.

    The wizard stores the binary in object storage and the canonical version row
    points at the same key, so the link opens exactly what OCR read.
    """
    import os
    from pathlib import Path as _Path

    from backend.application.storage.reference import StorageReference
    from backend.config import settings as app_settings
    from backend.infrastructure.storage.service import (
        build_local_write_adapter,
        build_storage_adapter,
    )

    row = (
        await session.execute(
            text(
                """
                SELECT v.storage_path, v.file_name, v.mime_type
                  FROM app.document_versions v
                 WHERE v.document_id = CAST(:document_id AS uuid)
                   AND v.tenant_id = CAST(:tenant_id AS uuid)
                 ORDER BY v.version_number DESC
                 LIMIT 1
                """
            ),
            {"document_id": document_id, "tenant_id": str(tenant.organization_id)},
        )
    ).mappings().first()

    storage_path = file_name = mime_type = None
    if row:
        storage_path, file_name, mime_type = row["storage_path"], row["file_name"], row["mime_type"]
    else:
        # No canonical version yet — fall back to the intake row of the same job.
        job_id = await _intake_job_id(session, document_id, tenant.organization_id)
        if job_id:
            intake = (
                await session.execute(
                    text(
                        "SELECT storage_uri, original_filename, mime_type FROM public.document_intake "
                        "WHERE document_id = :document_id"
                    ),
                    {"document_id": job_id},
                )
            ).mappings().first()
            if intake:
                storage_path = intake["storage_uri"]
                file_name = intake["original_filename"]
                mime_type = intake["mime_type"]

    if not storage_path:
        raise HTTPException(status_code=404, detail="SOURCE_NOT_STORED")

    if str(storage_path).startswith("organizations/"):
        ref = StorageReference.from_s3(
            bucket=app_settings.STORAGE_S3_BUCKET,
            key=str(storage_path),
        )
        adapter = build_storage_adapter(app_settings)
    else:
        if not os.path.exists(str(storage_path)):
            raise HTTPException(status_code=404, detail="SOURCE_MISSING_ON_DISK")
        ref = StorageReference.from_local(str(storage_path))
        adapter = build_local_write_adapter(app_settings)

    try:
        local = await adapter.get_to_temp(ref, str(tenant.organization_id))
    except Exception as e:  # noqa: BLE001 — surface a readable reason to the panel
        raise HTTPException(status_code=502, detail=f"SOURCE_UNAVAILABLE: {e}") from e

    return FileResponse(
        path=_Path(local),
        filename=file_name or f"{document_id}.pdf",
        media_type=mime_type or "application/pdf",
    )


@router.delete("/{document_id}")
async def delete_document(
    document_id: str,
    session: AsyncSession = Depends(get_bound_document_session),
    tenant: TenantContext = Depends(get_active_tenant_context),
) -> dict:
    """Soft-delete a document; the binary and the audit trail stay for recovery."""
    # No RETURNING: the soft-delete read policy (``tenant_read_not_deleted``) is a
    # SELECT policy, and returning the freshly deleted row makes PostgreSQL apply it
    # to the new row — the statement then fails with an RLS violation.
    result = await session.execute(
        text(
            """
            UPDATE app.documents
               SET deleted_at = now(), updated_at = now(), deal_id = NULL
             WHERE document_id = CAST(:document_id AS uuid)
               AND tenant_id = CAST(:tenant_id AS uuid)
               AND deleted_at IS NULL
            """
        ),
        {"document_id": document_id, "tenant_id": str(tenant.organization_id)},
    )
    if result.rowcount == 0:
        raise HTTPException(status_code=404, detail="DOCUMENT_NOT_FOUND")
    await session.commit()
    return {"status": "deleted", "document_id": document_id}
