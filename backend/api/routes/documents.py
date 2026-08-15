"""Document management API endpoints.

Sync lifecycle operations via DocumentRepository (psycopg2).
Stream 3: outbox-based event delivery instead of fire-and-forget emit.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import time
import uuid
from datetime import datetime, timezone

import structlog
from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile

from backend.config import settings
from backend.services.document_lifecycle import (
    Document,
    DocumentRepository,
    mark_document_ready,
    transition_document,
    VALID_TRANSITIONS,
)
from backend.core.integration_event import EventAdapter
from backend.application.storage.reference import StorageReference
from backend.infrastructure.storage.metrics import storage_metrics

router = APIRouter()

# P2 (D6): module-scoped structlog logger for structured storage_op events.
logger = structlog.get_logger(__name__)

UPLOAD_DIR = os.path.join(settings.DATA_DIR, "uploads") if hasattr(settings, "DATA_DIR") else "/tmp/realtoros-uploads"
os.makedirs(UPLOAD_DIR, exist_ok=True)


@router.get("/list")
async def list_documents_sync(
    status: str = Query(None, description="Filter by lifecycle status"),
    limit: int = Query(50, ge=1, le=200),
):
    """List documents, optionally filtered by status."""
    repo = _get_repo()
    if status:
        docs = repo.list_by_status(status)
    else:
        import psycopg2
        import psycopg2.extras
        conn = repo._connect()
        try:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute("SELECT * FROM document_intake ORDER BY created_at DESC LIMIT %s", (limit,))
                rows = cur.fetchall()
        finally:
            conn.close()
        docs = [
            Document(
                document_id=str(r["document_id"]),
                organization_id=r.get("organization_id", ""),
                uploaded_by=r.get("uploaded_by", ""),
                uploaded_at=r.get("uploaded_at"),
                status=r.get("status", "UPLOADED"),
                pipeline_stage=r.get("pipeline_stage", ""),
                original_filename=r.get("original_filename", ""),
                mime_type=r.get("mime_type", ""),
                page_count=r.get("page_count", 0),
                size_bytes=r.get("size_bytes", 0),
                checksum=r.get("checksum", ""),
                metadata=r.get("metadata") or {},
                profile=r.get("profile") or {},
                created_at=r.get("created_at") or r.get("uploaded_at"),
                updated_at=r.get("updated_at") or r.get("uploaded_at"),
            )
            for r in rows
        ]

    return {
        "documents": [_serialize_doc(d) for d in docs],
        "total": len(docs),
    }


@router.get("/{doc_id}")
async def get_document(doc_id: str):
    """Get document details via sync DocumentRepository."""
    repo = _get_repo()
    doc = repo.get(doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="Document not found")
    return _serialize_doc(doc)


# ─── Sync lifecycle endpoints (psycopg2 DocumentRepository) ──────


def _get_repo() -> DocumentRepository:
    return DocumentRepository(dsn=settings.DATABASE_SYNC_URL)


def _serialize_doc(doc: Document) -> dict:
    return {
        "document_id": doc.document_id,
        "organization_id": doc.organization_id,
        "uploaded_by": doc.uploaded_by,
        "uploaded_at": doc.uploaded_at.isoformat() if doc.uploaded_at else None,
        "status": doc.status,
        "pipeline_stage": doc.pipeline_stage,
        "original_filename": doc.original_filename,
        "mime_type": doc.mime_type,
        "page_count": doc.page_count,
        "size_bytes": doc.size_bytes,
        "checksum": doc.checksum,
        "metadata": doc.metadata,
        "profile": doc.profile,
        "created_at": doc.created_at.isoformat() if doc.created_at else None,
        "updated_at": doc.updated_at.isoformat() if doc.updated_at else None,
    }


@router.post("/upload")
async def upload_document(
    request: Request,
    file: UploadFile = File(...),
    organization_id: str = Form(""),
):
    """Upload a document file, create Document record.

    Lifecycle: UPLOADED
    """
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="Empty file")

    doc_id = str(uuid.uuid4())
    checksum = hashlib.sha256(content).hexdigest()
    mime = file.content_type or "application/octet-stream"

    org_id = organization_id or ""

    # ── S3 write-path integration (S3-04, FD-02/FD-03/FD-05/FD-07) ──────────
    # S3 writes are gated behind STORAGE_S3_WRITES_ENABLED (default False).
    # When OFF (the default) the behavior is byte-for-byte the legacy local
    # write — zero runtime change.
    s3_writes = (
        settings.STORAGE_BACKEND == "s3"
        and settings.STORAGE_S3_WRITES_ENABLED
    )

    if s3_writes:
        # Deterministic key (FD-02): organizations/{org_id}/documents/{doc_id}/original
        key = f"organizations/{org_id}/documents/{doc_id}/original"
        ref = StorageReference.from_s3(
            bucket=settings.STORAGE_S3_BUCKET,
            key=key,
            checksum_sha256=checksum,
            size_bytes=len(content),
            mime_type=mime,
        )
        # Build the adapter only when needed (fail-closed startup already
        # verified S3 reachability + permissions — see infrastructure/storage/service.py).
        from backend.infrastructure.storage.service import build_storage_adapter

        adapter = build_storage_adapter(settings)
        # FD-03 order: S3 PUT → (checksum verify inside adapter) → DB COMMIT.
        # An S3 failure surfaces as UploadFailed/StorageUnavailable and is NOT
        # downgraded to a local write (FD-05). On DB failure after a successful
        # put the object is an ORPHAN CANDIDATE (reconciled out-of-band, NOT a
        # 2PC rollback here).
        try:
            put_ref = await adapter.put(ref, content, org_id)
        except Exception:
            # No local fallback (FD-05). Re-raise so the request fails cleanly.
            raise

        doc = Document(
            document_id=doc_id,
            organization_id=org_id,
            uploaded_by=str(uuid.UUID(int=0)),
            uploaded_at=datetime.now(timezone.utc),
            status="UPLOADED",
            pipeline_stage="intake",
            # FD-01: storage_uri is LEGACY-ONLY. For a new S3 object it is NOT
            # canonical and must not be an s3:// URI. Leave it empty (NULL).
            storage_uri="",
            storage_provider="s3",
            storage_bucket=put_ref.bucket,
            storage_key=put_ref.key,
            storage_version_id=put_ref.version_id,
            checksum_sha256=put_ref.checksum_sha256 or checksum,
            mime_type=mime,
            page_count=0,
            size_bytes=len(content),
            checksum=checksum,
            original_filename=file.filename or "unnamed",
            metadata={},
            profile={},
        )
    else:
        # ── Legacy / default local write-path (unchanged behavior) ──────────
        ext = os.path.splitext(file.filename or "unnamed")[1] or ""
        storage_path = os.path.join(UPLOAD_DIR, f"{doc_id}{ext}")
        with open(storage_path, "wb") as f:
            f.write(content)

        doc = Document(
            document_id=doc_id,
            organization_id=org_id,
            uploaded_by=str(uuid.UUID(int=0)),
            uploaded_at=datetime.now(timezone.utc),
            status="UPLOADED",
            pipeline_stage="intake",
            storage_uri=storage_path,
            mime_type=mime,
            page_count=0,
            size_bytes=len(content),
            checksum=checksum,
            original_filename=file.filename or "unnamed",
            metadata={},
            profile={},
        )

    repo = _get_repo()
    if s3_writes:
        # P1 metrics (S3-07C D1/D3): the S3 write path counts the DB commit
        # and the completed pipeline (the adapter.put already counted
        # storage_put_total + latency at the storage boundary — no double
        # count). The legacy local path is untouched and uncounted: writes OFF
        # ⇒ storage_* stay 0, which is expected and diagnostic.
        # P2 (D6): structured storage_op events for the S3 write-path stages.
        # Org-scoped key_prefix ONLY — never a document id.
        key_prefix = f"organizations/{org_id}/documents/..."
        start = time.perf_counter()
        try:
            repo.save(doc)
        except Exception:
            logger.error(
                "storage_op",
                outcome="db_write",
                key_prefix=key_prefix,
                duration_ms=round((time.perf_counter() - start) * 1000, 2),
                error_type=type(sys.exc_info()[1]).__name__,
            )
            raise
        db_write_ms = (time.perf_counter() - start) * 1000
        storage_metrics.record_db_write(time.perf_counter() - start)
        logger.info(
            "storage_op",
            outcome="db_write",
            key_prefix=key_prefix,
            duration_ms=round(db_write_ms, 2),
        )
        storage_metrics.record_pipeline_complete()
        logger.info(
            "storage_op",
            outcome="pipeline_complete",
            key_prefix=key_prefix,
            duration_ms=round(db_write_ms, 2),
        )
    else:
        repo.save(doc)

    return _serialize_doc(doc)


@router.get("/{document_id}/status")
async def get_document_status(document_id: str):
    """Get document lifecycle status and available transitions."""
    repo = _get_repo()
    doc = repo.get(document_id)
    if doc is None:
        raise HTTPException(status_code=404, detail=f"Document not found: {document_id}")

    allowed = VALID_TRANSITIONS.get(doc.status, [])

    return {
        "document_id": doc.document_id,
        "status": doc.status,
        "pipeline_stage": doc.pipeline_stage,
        "allowed_transitions": allowed,
        "is_terminal": doc.status in ("ARCHIVED", "REJECTED"),
    }


@router.post("/{document_id}/transition")
async def transition_document_status(
    document_id: str,
    body: dict,
):
    """Transition document to a new lifecycle state.

    Validates the transition. Returns updated document.
    JSON body: {"target_status": "...", "pipeline_stage": "..."}
    """
    target = body.get("target_status", "")
    stage = body.get("pipeline_stage", "")

    repo = _get_repo()
    doc = repo.get(document_id)
    if doc is None:
        raise HTTPException(status_code=404, detail=f"Document not found: {document_id}")

    err = transition_document(doc, target)
    if err:
        raise HTTPException(status_code=400, detail=err)

    doc.pipeline_stage = stage or doc.pipeline_stage
    repo.save(doc)

    return _serialize_doc(doc)


@router.post("/{document_id}/mark-ready")
async def mark_document_ready_endpoint(document_id: str, request: Request):
    """Mark a document as READY.

    Document must be in ANALYZED or NEEDS_REVIEW state.
    Stream 3: save + outbox enqueue + business_events append in one transaction.
    Returns updated document with event_id and event_type.
    """
    repo = _get_repo()
    doc = repo.get(document_id)
    if doc is None:
        raise HTTPException(status_code=404, detail=f"Document not found: {document_id}")

    from backend.core.context import get_request_context
    ctx = get_request_context()
    actor_id = ctx.user_id if ctx and ctx.user_id else "system"

    err, domain_event = mark_document_ready(doc, actor_id=actor_id)
    if err:
        # 409 Conflict for idempotency (already READY)
        if "already in READY" in err:
            raise HTTPException(status_code=409, detail=err)
        # 422 Unprocessable Entity for invalid transitions
        raise HTTPException(status_code=422, detail=err)

    # Build IntegrationEvent via EventAdapter (single creation point)
    integration_event = EventAdapter.to_integration(
        domain_event,
        aggregate_type="Document",
        metadata={"producer": "document-lifecycle"},
    )

    # Save document + enqueue outbox + append business_events in ONE transaction
    from backend.repositories.outbox_repository import OutboxRepository
    from backend.repositories.event_repository import EventRepository

    conn = repo._connect()
    try:
        repo.save(doc, conn=conn)
        outbox_repo = OutboxRepository(settings.DATABASE_SYNC_URL)
        outbox_repo.enqueue(integration_event, conn=conn)
        event_repo = EventRepository(settings.DATABASE_SYNC_URL)
        event_repo.append(integration_event, conn=conn)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    result = _serialize_doc(doc)
    result["event_id"] = str(integration_event.event_id)
    result["event_type"] = integration_event.event_type
    return result
