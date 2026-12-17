"""Canonical document service — upload, retrieval, lifecycle, promote-to-deal.

P0.6-M5 vertical slice. This service is the single application-layer entry
point for the canonical document model approved in Package C:

    * ``app.documents``         — document metadata (tenant-scoped, RLS)
    * ``app.document_versions`` — stored binary reference (path, sha256, size,
                                  mime, uploader)

Design constraints (owner-approved target state, P0.6-M5):

* No duplicate document model: the legacy ``public.documents`` /
  ``document_intake`` models are NOT used here; those tables do not exist in
  the canonical database.
* No parallel storage mechanism: binaries are written through the existing
  storage composition root (``backend.infrastructure.storage``) — the S3
  adapter when S3 writes are enabled, otherwise the write-enabled local
  adapter with the same fail-closed path security.
* Tenant isolation: every query carries an explicit ``tenant_id`` predicate
  in addition to the FORCE-RLS policy that reads ``app.require_tenant_id()``.
  The caller is responsible for binding the session (``app.bind_session``)
  before invoking this service.
* Auditability: ``app.documents`` carries AFTER INSERT/UPDATE/DELETE audit
  triggers; the service additionally stages domain events in
  ``outbox.outbox_events`` atomically with each write.
* Lifecycle: transitions are restricted to the canonical CHECK constraint of
  ``app.documents.lifecycle_state``. Legacy-only states (REJECTED, FAILED,
  NEEDS_REVIEW) are intentionally not part of the canonical model.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.application.storage.reference import StorageReference
from backend.config import Settings, settings as default_settings
from backend.core.exceptions import ConflictError, NotFoundError, ValidationError
from backend.infrastructure.storage.service import (
    build_local_write_adapter,
    build_storage_adapter,
    local_upload_root,
)
from backend.platform.database.tenant_binding import stage_outbox_event_sqlalchemy

#: P2 (D6): structured storage_op logger (S3 write path only).
logger = structlog.get_logger(__name__)

# ── Validation policy ──────────────────────────────────────────────────
#: Hard upload ceiling. Rejected before any storage or DB write.
MAX_UPLOAD_BYTES = 25 * 1024 * 1024

#: Allowed extension -> canonical MIME type. Both the extension and the
#: declared/inferred MIME type must belong to this table.
ALLOWED_EXTENSION_MIME: dict[str, str] = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".doc": "application/msword",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xls": "application/vnd.ms-excel",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    # Текстовые документы: выписки и справки часто присылают файлом .txt/.csv.
    # Читаются как есть, без OCR (backend/core/native_text.py).
    ".txt": "text/plain",
    ".csv": "text/csv",
    ".md": "text/markdown",
    ".log": "text/plain",
}

#: Accepted MIME aliases that are equivalent to a canonical entry.
MIME_EQUIVALENTS: dict[str, str] = {
    "image/jpg": "image/jpeg",
    "image/pjpeg": "image/jpeg",
    "application/x-pdf": "application/pdf",
    # Браузеры и офисные программы называют одни и те же текстовые форматы
    # по-разному; без этих пар .txt и .csv отвергались бы как «не тот MIME».
    "text/x-markdown": "text/markdown",
    "text/x-log": "text/plain",
    "text/plain;charset=utf-8": "text/plain",
    "application/csv": "text/csv",
    "application/x-csv": "text/csv",
    "text/x-csv": "text/csv",
    "application/vnd.ms-excel.sheet.macroenabled.12": "application/vnd.ms-excel",
}

#: Magic-byte prefixes used as content sniffing (defence in depth).
_MAGIC_PREFIXES: dict[str, tuple[bytes, ...]] = {
    ".pdf": (b"%PDF-",),
    ".png": (b"\x89PNG\r\n\x1a\n",),
    ".jpg": (b"\xff\xd8\xff",),
    ".jpeg": (b"\xff\xd8\xff",),
    ".webp": (b"RIFF",),
    ".doc": (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1",),
    ".docx": (b"PK\x03\x04",),
    ".xls": (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1",),
    ".xlsx": (b"PK\x03\x04",),
}

#: Canonical lifecycle transitions — subset allowed by the DB CHECK constraint
#: ``ck_documents_lifecycle`` (UPLOADED, VALIDATED, ACCEPTED, PROCESSING,
#: ANALYZED, READY, ROUTED, ARCHIVED).
CANONICAL_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "UPLOADED": ("VALIDATED",),
    "VALIDATED": ("ACCEPTED",),
    "ACCEPTED": ("PROCESSING",),
    "PROCESSING": ("ANALYZED",),
    "ANALYZED": ("READY",),
    "READY": ("ROUTED",),
    "ROUTED": ("ARCHIVED",),
    "ARCHIVED": (),
}

_SAFE_NAME_RE = re.compile(r"[^\w.\- ()\[\]]+", re.UNICODE)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def safe_filename(raw: str | None) -> str:
    """Return a filesystem-safe display name (never used as a path)."""
    name = (raw or "").strip().replace("\\", "/").rsplit("/", 1)[-1]
    name = unicodedata.normalize("NFKC", name)
    name = "".join(ch for ch in name if ch.isprintable())
    name = _SAFE_NAME_RE.sub("_", name).strip(" .")
    if not name:
        raise ValidationError("File name is required", details={"code": "INVALID_FILE_NAME"})
    return name[:255]


def _canonical_mime(mime: str) -> str:
    normalized = (mime or "").split(";")[0].strip().lower()
    return MIME_EQUIVALENTS.get(normalized, normalized)


def validate_upload(
    content: bytes,
    filename: str | None,
    content_type: str | None,
) -> dict[str, Any]:
    """Validate an upload before any storage or DB write.

    Raises ``ValidationError`` (HTTP 400) for every deterministic rejection:
    empty file, oversize file, unsupported extension/MIME, MIME/extension
    mismatch, and content that does not match its declared type.
    """
    if not content:
        raise ValidationError("Empty file", details={"code": "EMPTY_FILE"})
    if len(content) > MAX_UPLOAD_BYTES:
        raise ValidationError(
            f"File exceeds the {MAX_UPLOAD_BYTES} byte limit",
            details={"code": "FILE_TOO_LARGE", "max_bytes": MAX_UPLOAD_BYTES},
        )

    name = safe_filename(filename)
    ext = Path(name).suffix.lower()
    expected_mime = ALLOWED_EXTENSION_MIME.get(ext)
    if expected_mime is None:
        raise ValidationError(
            "Unsupported file extension",
            details={"code": "UNSUPPORTED_FILE_EXTENSION", "extension": ext},
        )

    declared = _canonical_mime(content_type or "")
    if declared and declared not in set(ALLOWED_EXTENSION_MIME.values()):
        raise ValidationError(
            "Unsupported MIME type",
            details={"code": "UNSUPPORTED_MIME_TYPE", "mime_type": declared},
        )
    # ``.jpg`` and ``.jpeg`` legitimately declare image/jpeg.
    compatible = declared in ("", expected_mime) or (
        expected_mime == "image/jpeg" and declared == "image/jpeg"
    )
    if not compatible:
        raise ValidationError(
            "Declared MIME type does not match the file extension",
            details={
                "code": "MIME_EXTENSION_MISMATCH",
                "extension": ext,
                "mime_type": declared,
            },
        )

    prefixes = _MAGIC_PREFIXES.get(ext, ())
    if prefixes and not any(content.startswith(prefix) for prefix in prefixes):
        raise ValidationError(
            "File content does not match the declared type",
            details={"code": "FILE_CONTENT_MISMATCH", "extension": ext},
        )

    return {
        "file_name": name,
        "extension": ext,
        "mime_type": declared or expected_mime,
        "size_bytes": len(content),
        "sha256_hash": hashlib.sha256(content).hexdigest(),
    }


class DocumentService:
    """Application service for the canonical document vertical slice."""

    def __init__(self, session: AsyncSession, *, settings_obj: Settings | None = None) -> None:
        self._session = session
        self._settings = settings_obj or default_settings

    # ── Upload ──────────────────────────────────────────────────────

    async def upload_document(
        self,
        *,
        tenant_id: uuid.UUID,
        user_id: uuid.UUID,
        content: bytes,
        filename: str | None,
        content_type: str | None,
        document_type: str = "other",
        title: str | None = None,
        deal_id: str | None = None,
        property_id: str | None = None,
        client_id: str | None = None,
    ) -> dict[str, Any]:
        """Validate, store the binary, then persist metadata + version atomically."""
        meta = validate_upload(content, filename, content_type)

        if not (document_type or "").strip():
            raise ValidationError("document_type is required")
        if len(document_type) > 64:
            raise ValidationError("document_type exceeds 64 characters")

        deal_uuid = await self._assert_entity(
            "app.deals", "deal_id", deal_id, tenant_id
        )
        property_uuid = await self._assert_entity(
            "app.properties", "property_id", property_id, tenant_id
        )
        client_uuid = await self._assert_entity(
            "app.clients", "client_id", client_id, tenant_id
        )

        document_id = uuid.uuid4()
        stored = await self._store_binary(
            tenant_id=tenant_id,
            document_id=document_id,
            extension=meta["extension"],
            content=content,
            mime_type=meta["mime_type"],
            checksum=meta["sha256_hash"],
        )

        display_title = (title or "").strip() or Path(meta["file_name"]).stem
        if len(display_title) > 255:
            display_title = display_title[:255]

        # P2 (D6): structured storage_op events for the S3 write-path stages.
        # Org-scoped key_prefix ONLY — never a document id.
        s3_write = self._s3_write_path_enabled()
        key_prefix = f"organizations/{tenant_id}/documents/..."
        db_started = time.perf_counter()

        try:
            await self._insert_document(
                document_id=document_id,
                tenant_id=tenant_id,
                user_id=user_id,
                deal_id=deal_uuid,
                property_id=property_uuid,
                client_id=client_uuid,
                document_type=document_type.strip(),
                title=display_title,
            )
            await self._insert_version(
                document_id=document_id,
                tenant_id=tenant_id,
                user_id=user_id,
                storage_path=stored["storage_path"],
                meta=meta,
            )
            await stage_outbox_event_sqlalchemy(
                self._session,
                aggregate_type="Document",
                aggregate_id=document_id,
                event_type="DOCUMENT_UPLOADED",
                payload={
                    "document_id": str(document_id),
                    "tenant_id": str(tenant_id),
                    "document_type": document_type.strip(),
                    "deal_id": str(deal_uuid) if deal_uuid else None,
                    "property_id": str(property_uuid) if property_uuid else None,
                    "client_id": str(client_uuid) if client_uuid else None,
                    "storage_provider": stored["provider"],
                    "sha256_hash": meta["sha256_hash"],
                    "size_bytes": meta["size_bytes"],
                    "mime_type": meta["mime_type"],
                },
                tenant_id=tenant_id,
                event_id=uuid.uuid4(),
                occurred_at=_now(),
                causation_id=user_id,
            )
            # Flush so a DB failure (constraint / RLS) is raised inside the
            # try-block and the stored binary can be removed again.
            await self._session.flush()
        except Exception as exc:
            if s3_write:
                # Failure event emitted exactly once, before the original
                # exception is re-raised: org-scoped prefix, no document id.
                logger.error(
                    "storage_op",
                    outcome="db_write",
                    key_prefix=key_prefix,
                    duration_ms=round((time.perf_counter() - db_started) * 1000, 2),
                    error_type=type(exc).__name__,
                )
            # Best-effort compensation: never leave a binary behind whose
            # metadata write failed. The transaction itself is rolled back by
            # the request-scoped session dependency.
            await self._delete_binary(stored, tenant_id)
            raise

        if s3_write:
            db_write_ms = round((time.perf_counter() - db_started) * 1000, 2)
            logger.info(
                "storage_op",
                outcome="db_write",
                key_prefix=key_prefix,
                duration_ms=db_write_ms,
            )
            logger.info(
                "storage_op",
                outcome="pipeline_complete",
                key_prefix=key_prefix,
                duration_ms=db_write_ms,
            )

        return await self.get_document(tenant_id=tenant_id, document_id=document_id)

    # ── Reads ───────────────────────────────────────────────────────

    async def list_documents(
        self,
        *,
        tenant_id: uuid.UUID,
        deal_id: str | None = None,
        lifecycle_state: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        limit = max(1, min(int(limit), 200))
        offset = max(0, int(offset))

        where = ["d.tenant_id = CAST(:tenant_id AS uuid)", "d.deleted_at IS NULL"]
        params: dict[str, Any] = {
            "tenant_id": str(tenant_id),
            "limit": limit,
            "offset": offset,
        }
        if deal_id:
            params["deal_id"] = str(self._as_uuid(deal_id, "deal_id"))
            where.append("d.deal_id = CAST(:deal_id AS uuid)")
        if lifecycle_state:
            state = lifecycle_state.strip().upper()
            if state not in CANONICAL_TRANSITIONS:
                raise ValidationError(
                    "Unknown lifecycle_state filter",
                    details={"code": "INVALID_LIFECYCLE_STATE", "lifecycle_state": state},
                )
            params["lifecycle_state"] = state
            where.append("d.lifecycle_state = :lifecycle_state")

        where_sql = " AND ".join(where)

        total = await self._session.scalar(
            text(f"SELECT count(*) FROM app.documents d WHERE {where_sql}"),
            params,
        )
        rows = (
            await self._session.execute(
                text(
                    f"""
                    SELECT d.document_id, d.tenant_id, d.deal_id, d.property_id,
                           d.client_id, d.document_type, d.title, d.lifecycle_state,
                           d.is_confidential, d.version, d.created_at, d.updated_at,
                           v.file_name, v.file_size_bytes, v.mime_type,
                           v.sha256_hash, v.storage_path, v.uploaded_at
                      FROM app.documents d
                      LEFT JOIN LATERAL (
                           SELECT file_name, file_size_bytes, mime_type,
                                  sha256_hash, storage_path, uploaded_at
                             FROM app.document_versions
                            WHERE document_id = d.document_id
                            ORDER BY version_number DESC
                            LIMIT 1
                      ) v ON true
                     WHERE {where_sql}
                     ORDER BY d.created_at DESC, d.document_id
                     LIMIT :limit OFFSET :offset
                    """
                ),
                params,
            )
        ).mappings().all()

        return {
            "items": [self._row_to_dict(row) for row in rows],
            "total": int(total or 0),
            "limit": limit,
            "offset": offset,
        }

    async def get_document(
        self, *, tenant_id: uuid.UUID, document_id: str | uuid.UUID
    ) -> dict[str, Any]:
        doc_uuid = self._as_uuid(document_id, "document_id")
        row = (
            await self._session.execute(
                text(
                    """
                    SELECT d.document_id, d.tenant_id, d.deal_id, d.property_id,
                           d.client_id, d.document_type, d.title, d.lifecycle_state,
                           d.is_confidential, d.version, d.created_at, d.updated_at,
                           v.file_name, v.file_size_bytes, v.mime_type,
                           v.sha256_hash, v.storage_path, v.uploaded_at
                      FROM app.documents d
                      LEFT JOIN LATERAL (
                           SELECT file_name, file_size_bytes, mime_type,
                                  sha256_hash, storage_path, uploaded_at
                             FROM app.document_versions
                            WHERE document_id = d.document_id
                            ORDER BY version_number DESC
                            LIMIT 1
                      ) v ON true
                     WHERE d.document_id = CAST(:document_id AS uuid)
                       AND d.tenant_id = CAST(:tenant_id AS uuid)
                       AND d.deleted_at IS NULL
                    """
                ),
                {"document_id": str(doc_uuid), "tenant_id": str(tenant_id)},
            )
        ).mappings().first()

        if row is None:
            # Cross-tenant access is indistinguishable from absence.
            raise NotFoundError(f"Document {doc_uuid} not found")
        return self._row_to_dict(row)

    # ── Promote to deal ─────────────────────────────────────────────

    async def promote_to_deal(
        self,
        *,
        tenant_id: uuid.UUID,
        user_id: uuid.UUID,
        document_id: str | uuid.UUID,
        deal_id: str | uuid.UUID,
    ) -> dict[str, Any]:
        """Attach an eligible document to a tenant-owned deal (idempotent)."""
        doc_uuid = self._as_uuid(document_id, "document_id")
        deal_uuid = self._as_uuid(deal_id, "deal_id")

        row = (
            await self._session.execute(
                text(
                    """
                    SELECT document_id, deal_id, lifecycle_state
                      FROM app.documents
                     WHERE document_id = CAST(:document_id AS uuid)
                       AND tenant_id = CAST(:tenant_id AS uuid)
                       AND deleted_at IS NULL
                     FOR UPDATE
                    """
                ),
                {"document_id": str(doc_uuid), "tenant_id": str(tenant_id)},
            )
        ).mappings().first()

        if row is None:
            raise NotFoundError(f"Document {doc_uuid} not found")

        # Target deal must exist in the *same* tenant.
        await self._assert_deal(deal_uuid, tenant_id)

        versions = await self._session.scalar(
            text(
                "SELECT count(*) FROM app.document_versions "
                "WHERE document_id = CAST(:document_id AS uuid) "
                "  AND tenant_id = CAST(:tenant_id AS uuid)"
            ),
            {"document_id": str(doc_uuid), "tenant_id": str(tenant_id)},
        )
        if not versions:
            raise ConflictError(f"Document {doc_uuid} has no stored version")

        current_deal = row["deal_id"]
        if current_deal is not None:
            if str(current_deal) == str(deal_uuid):
                return {
                    "status": "already_promoted",
                    "document_id": str(doc_uuid),
                    "deal_id": str(deal_uuid),
                    "previous_deal_id": str(deal_uuid),
                    "lifecycle_state": row["lifecycle_state"],
                }
            raise ConflictError(
                f"Document {doc_uuid} is already linked to another deal"
            )

        if (row["lifecycle_state"] or "").upper() == "ARCHIVED":
            raise ConflictError(f"Document {doc_uuid} is archived and cannot be promoted")

        now = _now()
        await self._session.execute(
            text(
                """
                UPDATE app.documents
                   SET deal_id = CAST(:deal_id AS uuid),
                       updated_at = :now,
                       updated_by = CAST(:user_id AS uuid)
                 WHERE document_id = CAST(:document_id AS uuid)
                   AND tenant_id = CAST(:tenant_id AS uuid)
                """
            ),
            {
                "deal_id": str(deal_uuid),
                "document_id": str(doc_uuid),
                "tenant_id": str(tenant_id),
                "user_id": str(user_id),
                "now": now,
            },
        )
        await stage_outbox_event_sqlalchemy(
            self._session,
            aggregate_type="Document",
            aggregate_id=doc_uuid,
            event_type="DOCUMENT_PROMOTED_TO_DEAL",
            payload={
                "document_id": str(doc_uuid),
                "deal_id": str(deal_uuid),
                "tenant_id": str(tenant_id),
                "previous_deal_id": None,
            },
            tenant_id=tenant_id,
            event_id=uuid.uuid4(),
            occurred_at=now,
            causation_id=user_id,
        )
        await self._session.flush()

        return {
            "status": "promoted",
            "document_id": str(doc_uuid),
            "deal_id": str(deal_uuid),
            "previous_deal_id": None,
            "lifecycle_state": (row["lifecycle_state"] or "UPLOADED"),
        }

    # ── Lifecycle ───────────────────────────────────────────────────

    async def transition(
        self,
        *,
        tenant_id: uuid.UUID,
        user_id: uuid.UUID,
        document_id: str | uuid.UUID,
        target_state: str,
        event_type: str = "DOCUMENT_LIFECYCLE_CHANGED",
    ) -> dict[str, Any]:
        doc_uuid = self._as_uuid(document_id, "document_id")
        target = (target_state or "").strip().upper()
        if target not in CANONICAL_TRANSITIONS:
            raise ValidationError(
                "Unknown lifecycle state",
                details={"code": "INVALID_LIFECYCLE_STATE", "lifecycle_state": target},
            )

        row = (
            await self._session.execute(
                text(
                    """
                    SELECT lifecycle_state
                      FROM app.documents
                     WHERE document_id = CAST(:document_id AS uuid)
                       AND tenant_id = CAST(:tenant_id AS uuid)
                       AND deleted_at IS NULL
                     FOR UPDATE
                    """
                ),
                {"document_id": str(doc_uuid), "tenant_id": str(tenant_id)},
            )
        ).mappings().first()
        if row is None:
            raise NotFoundError(f"Document {doc_uuid} not found")

        current = (row["lifecycle_state"] or "").upper()
        if current == target:
            raise ConflictError(f"Document {doc_uuid} is already in {target}")
        if target not in CANONICAL_TRANSITIONS.get(current, ()):
            raise ValidationError(
                f"Transition {current} -> {target} is not allowed",
                details={"code": "INVALID_TRANSITION", "from": current, "to": target},
            )

        now = _now()
        await self._session.execute(
            text(
                """
                UPDATE app.documents
                   SET lifecycle_state = :target,
                       updated_at = :now,
                       updated_by = CAST(:user_id AS uuid)
                 WHERE document_id = CAST(:document_id AS uuid)
                   AND tenant_id = CAST(:tenant_id AS uuid)
                """
            ),
            {
                "target": target,
                "document_id": str(doc_uuid),
                "tenant_id": str(tenant_id),
                "user_id": str(user_id),
                "now": now,
            },
        )
        await stage_outbox_event_sqlalchemy(
            self._session,
            aggregate_type="Document",
            aggregate_id=doc_uuid,
            event_type=event_type,
            payload={
                "document_id": str(doc_uuid),
                "tenant_id": str(tenant_id),
                "from_state": current,
                "to_state": target,
            },
            tenant_id=tenant_id,
            event_id=uuid.uuid4(),
            occurred_at=now,
            causation_id=user_id,
        )
        await self._session.flush()

        return {
            "document_id": str(doc_uuid),
            "lifecycle_state": target,
            "previous_state": current,
            "allowed_transitions": list(CANONICAL_TRANSITIONS.get(target, ())),
        }

    # ── Internals ───────────────────────────────────────────────────

    @staticmethod
    def _as_uuid(value: str | uuid.UUID | None, field: str) -> uuid.UUID:
        if value is None or str(value).strip() == "":
            raise ValidationError(f"{field} is required", details={"code": "MISSING_FIELD", "field": field})
        try:
            return uuid.UUID(str(value))
        except (ValueError, AttributeError, TypeError):
            raise ValidationError(
                f"{field} is not a valid UUID",
                details={"code": "INVALID_UUID", "field": field},
            )

    async def _assert_deal(self, deal_id: uuid.UUID, tenant_id: uuid.UUID) -> uuid.UUID:
        found = await self._session.scalar(
            text(
                "SELECT 1 FROM app.deals "
                "WHERE deal_id = CAST(:deal_id AS uuid) "
                "  AND tenant_id = CAST(:tenant_id AS uuid) "
                "  AND deleted_at IS NULL"
            ),
            {"deal_id": str(deal_id), "tenant_id": str(tenant_id)},
        )
        if found is None:
            raise NotFoundError(f"Deal {deal_id} not found")
        return deal_id

    async def _assert_entity(
        self,
        table: str,
        pk_column: str,
        value: str | None,
        tenant_id: uuid.UUID,
    ) -> uuid.UUID | None:
        """Validate an optional association target belongs to the tenant."""
        if value is None or str(value).strip() == "":
            return None
        entity_id = self._as_uuid(value, pk_column)
        found = await self._session.scalar(
            text(
                f"SELECT 1 FROM {table} "
                f"WHERE {pk_column} = CAST(:entity_id AS uuid) "
                "  AND tenant_id = CAST(:tenant_id AS uuid) "
                "  AND deleted_at IS NULL"
            ),
            {"entity_id": str(entity_id), "tenant_id": str(tenant_id)},
        )
        if found is None:
            # Do not distinguish "foreign tenant" from "absent".
            raise NotFoundError(f"{pk_column} {entity_id} not found")
        return entity_id

    async def _insert_document(
        self,
        *,
        document_id: uuid.UUID,
        tenant_id: uuid.UUID,
        user_id: uuid.UUID,
        deal_id: uuid.UUID | None,
        property_id: uuid.UUID | None,
        client_id: uuid.UUID | None,
        document_type: str,
        title: str,
    ) -> None:
        await self._session.execute(
            text(
                """
                INSERT INTO app.documents (
                    document_id, tenant_id, deal_id, property_id, client_id,
                    document_type, title, lifecycle_state,
                    created_by, updated_by
                ) VALUES (
                    CAST(:document_id AS uuid), CAST(:tenant_id AS uuid),
                    CAST(:deal_id AS uuid), CAST(:property_id AS uuid),
                    CAST(:client_id AS uuid), :document_type, :title, 'UPLOADED',
                    CAST(:user_id AS uuid), CAST(:user_id AS uuid)
                )
                """
            ),
            {
                "document_id": str(document_id),
                "tenant_id": str(tenant_id),
                "deal_id": str(deal_id) if deal_id else None,
                "property_id": str(property_id) if property_id else None,
                "client_id": str(client_id) if client_id else None,
                "document_type": document_type,
                "title": title,
                "user_id": str(user_id),
            },
        )

    async def _insert_version(
        self,
        *,
        document_id: uuid.UUID,
        tenant_id: uuid.UUID,
        user_id: uuid.UUID,
        storage_path: str,
        meta: dict[str, Any],
    ) -> None:
        await self._session.execute(
            text(
                """
                INSERT INTO app.document_versions (
                    document_id, tenant_id, version_number, storage_path,
                    file_name, file_size_bytes, mime_type, sha256_hash, uploaded_by
                ) VALUES (
                    CAST(:document_id AS uuid), CAST(:tenant_id AS uuid), 1,
                    :storage_path, :file_name, :file_size_bytes,
                    :mime_type, :sha256_hash, CAST(:user_id AS uuid)
                )
                """
            ),
            {
                "document_id": str(document_id),
                "tenant_id": str(tenant_id),
                "storage_path": storage_path,
                "file_name": meta["file_name"],
                "file_size_bytes": meta["size_bytes"],
                "mime_type": meta["mime_type"],
                "sha256_hash": meta["sha256_hash"],
                "user_id": str(user_id),
            },
        )

    def _s3_write_path_enabled(self) -> bool:
        return bool(
            self._settings.STORAGE_BACKEND == "s3"
            and self._settings.STORAGE_S3_WRITES_ENABLED
        )

    async def _store_binary(
        self,
        *,
        tenant_id: uuid.UUID,
        document_id: uuid.UUID,
        extension: str,
        content: bytes,
        mime_type: str,
        checksum: str,
    ) -> dict[str, Any]:
        if self._s3_write_path_enabled():
            key = f"organizations/{tenant_id}/documents/{document_id}/original"
            ref = StorageReference.from_s3(
                bucket=self._settings.STORAGE_S3_BUCKET,
                key=key,
                checksum_sha256=checksum,
                size_bytes=len(content),
                mime_type=mime_type,
            )
            adapter = build_storage_adapter(self._settings)
            await adapter.put(ref, content, str(tenant_id))
            return {"provider": "s3", "storage_path": key, "ref": ref}

        root = Path(local_upload_root(self._settings))
        target = (
            root
            / "organizations"
            / str(tenant_id)
            / "documents"
            / str(document_id)
            / f"original{extension}"
        )
        ref = StorageReference.from_local(str(target))
        adapter = build_local_write_adapter(self._settings)
        await adapter.put(ref, content, str(tenant_id))
        return {"provider": "local", "storage_path": str(target), "ref": ref}

    async def _delete_binary(self, stored: dict[str, Any], tenant_id: uuid.UUID) -> None:
        """Best-effort compensating delete after a failed metadata write."""
        try:
            adapter = (
                build_storage_adapter(self._settings)
                if self._s3_write_path_enabled()
                else build_local_write_adapter(self._settings)
            )
            await adapter.delete(stored["ref"], str(tenant_id))
        except Exception:  # noqa: BLE001 — compensation must not mask the original error
            pass

    def _row_to_dict(self, row: Any) -> dict[str, Any]:
        data = dict(row)
        return {
            "document_id": str(data["document_id"]),
            "tenant_id": str(data["tenant_id"]),
            "deal_id": str(data["deal_id"]) if data.get("deal_id") else None,
            "property_id": str(data["property_id"]) if data.get("property_id") else None,
            "client_id": str(data["client_id"]) if data.get("client_id") else None,
            "document_type": data.get("document_type") or "",
            "title": data.get("title") or "",
            "lifecycle_state": data.get("lifecycle_state") or "",
            "is_confidential": bool(data.get("is_confidential", True)),
            "version": int(data.get("version") or 1),
            "created_at": _iso(data.get("created_at")),
            "updated_at": _iso(data.get("updated_at")),
            "file": {
                "file_name": data.get("file_name") or "",
                "file_size_bytes": int(data.get("file_size_bytes") or 0),
                "mime_type": data.get("mime_type") or "",
                "sha256_hash": data.get("sha256_hash") or "",
                "storage_path": data.get("storage_path") or "",
                "uploaded_at": _iso(data.get("uploaded_at")),
            },
        }


__all__ = [
    "ALLOWED_EXTENSION_MIME",
    "CANONICAL_TRANSITIONS",
    "DocumentService",
    "MAX_UPLOAD_BYTES",
    "safe_filename",
    "validate_upload",
]
