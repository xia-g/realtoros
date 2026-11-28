"""DocumentApplicationService — application service for Deal Document operations.

B4 Phase 2: Provides get_documents and attach_document for deals.
Reads the canonical model: app.documents, its latest app.document_versions row
for file metadata, and app.deal_document_packages / app.document_requirements
for completeness tracking.
Writes to app.documents.deal_id and app.deal_document_packages on attachment.
All through domain services — no raw SQL in routes (Freeze v2 I7).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.application.tenant_scope import ensure_tenant_owned  # noqa: F401 (re-export)
from backend.core.exceptions import ConflictError, NotFoundError, ValidationError
from backend.core.logging import get_logger
from backend.models.deal import Deal

logger = get_logger(__name__)


# ═══════════════════════════════════════════════════════════════════
# Application DTOs
# ═══════════════════════════════════════════════════════════════════


@dataclass
class DocumentResponse:
    """Document response from the application layer."""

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


@dataclass
class AttachDocumentRequest:
    """Request to attach a document to a deal."""

    document_id: str


# ═══════════════════════════════════════════════════════════════════
# Helpers
# ═══════════════════════════════════════════════════════════════════


def _row_to_response(
    row: dict,
    *,
    package_row: dict | None = None,
    requirement_row: dict | None = None,
) -> DocumentResponse:
    """Convert a document row + optional package/requirement row to a response."""
    return DocumentResponse(
        id=str(row["id"]),
        document_type=row.get("document_type") or "",
        title=row.get("title") or "",
        status=row.get("status") or "pending",
        file_name=row.get("file_name") or "",
        file_path=row.get("file_path") or "",
        file_size=row.get("file_size") or 0,
        mime_type=row.get("mime_type") or "",
        deal_id=str(row["deal_id"]) if row.get("deal_id") else None,
        document_role=(
            package_row.get("document_role") if package_row else None
        ),
        requirement_status=(
            package_row.get("requirement_status") if package_row else None
        ),
        package_id=str(package_row["id"]) if package_row else None,
        requirement_id=(
            str(package_row["requirement_id"]) if package_row and package_row.get("requirement_id") else None
        ),
        requirement_label=(
            requirement_row.get("label") if requirement_row else None
        ),
        verified=bool(package_row["verified"]) if package_row else False,
        attached_at=(
            str(package_row.get("attached_at")) if package_row and package_row.get("attached_at") else None
        ),
        created_at=str(row["created_at"]) if row.get("created_at") else "",
        updated_at=str(row["updated_at"]) if row.get("updated_at") else "",
    )


# ═══════════════════════════════════════════════════════════════════
# DocumentApplicationService
# ═══════════════════════════════════════════════════════════════════


def _as_uuid(value: str, field: str) -> uuid.UUID:
    """Parse a client-supplied identifier, rejecting malformed input at the boundary."""
    try:
        return uuid.UUID(str(value))
    except (ValueError, AttributeError, TypeError) as exc:
        raise ValidationError(
            message=f"{field} must be a UUID",
            details={"field": field},
        ) from exc


class DocumentApplicationService:
    """Application service for Deal Documents.

    Reads the canonical model: app.documents for the document row, its latest
    app.document_versions row for file metadata, and app.deal_document_packages
    joined to app.document_requirements for completeness tracking.
    """

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # ── Get documents ──────────────────────────────────────────────

    async def get_documents(
        self, deal_id: str, *, organization_id: str
    ) -> list[DocumentResponse]:
        """Get all documents attached to a deal.

        Reads the canonical model only: ``app.documents`` for the document
        itself, its latest ``app.document_versions`` row for file metadata
        (name, size, MIME, storage path), and ``app.deal_document_packages``
        joined to ``app.document_requirements`` for the requirement role,
        status and verification flags. Row security scopes every read to the
        tenant bound on the session; the tenant is also filtered explicitly.
        """
        # Verify deal exists AND belongs to the caller's tenant (fail closed).
        deal_uuid = _as_uuid(deal_id, "deal_id")
        deal = await self._session.get(Deal, deal_uuid)
        ensure_tenant_owned(
            getattr(deal, "tenant_id", None),
            organization_id=organization_id,
            ref=deal_id,
        )

        result = await self._session.execute(
            text(
                """
                SELECT
                    d.document_id AS id,
                    d.document_type,
                    d.title,
                    d.lifecycle_state AS status,
                    v.file_name AS file_name,
                    v.storage_path AS file_path,
                    v.file_size_bytes AS file_size,
                    v.mime_type AS mime_type,
                    d.deal_id,
                    d.created_at,
                    d.updated_at,
                    dp.id AS package_id,
                    dr.document_type AS document_role,
                    dp.status AS requirement_status,
                    dp.requirement_id,
                    dp.verified,
                    dp.attached_at,
                    dr.id AS req_id,
                    dr.label AS req_label,
                    dr.document_type AS req_document_type
                FROM app.documents d
                LEFT JOIN LATERAL (
                    SELECT dv.file_name, dv.storage_path, dv.file_size_bytes, dv.mime_type
                      FROM app.document_versions dv
                     WHERE dv.document_id = d.document_id
                     ORDER BY dv.version_number DESC
                     LIMIT 1
                ) v ON true
                LEFT JOIN app.deal_document_packages dp
                    ON dp.document_id = d.document_id
                   AND dp.deal_id = d.deal_id
                   AND dp.deleted_at IS NULL
                LEFT JOIN app.document_requirements dr
                    ON dr.id = dp.requirement_id
                   AND dr.deleted_at IS NULL
                WHERE d.deal_id = CAST(:deal_id AS uuid)
                  AND d.tenant_id = CAST(:organization_id AS uuid)
                  AND d.deleted_at IS NULL
                ORDER BY d.created_at DESC, d.document_id
                """
            ),
            {"deal_id": deal_uuid, "organization_id": organization_id},
        )
        rows = result.mappings().all()

        documents: list[DocumentResponse] = []
        for row in rows:
            row_dict = dict(row)
            package_row = None
            requirement_row = None
            if row_dict.get("package_id"):
                package_row = {
                    "id": row_dict["package_id"],
                    "document_role": row_dict["document_role"],
                    "requirement_status": row_dict["requirement_status"],
                    "requirement_id": row_dict["requirement_id"],
                    "verified": row_dict["verified"],
                    "attached_at": row_dict["attached_at"],
                }
            if row_dict.get("req_id"):
                requirement_row = {
                    "id": row_dict["req_id"],
                    "label": row_dict["req_label"],
                    "document_type": row_dict["req_document_type"],
                }
            documents.append(
                _row_to_response(row_dict, package_row=package_row, requirement_row=requirement_row)
            )

        return documents

    # ── Attach document ────────────────────────────────────────────

    async def attach_document(
        self,
        deal_id: str,
        document_id: str,
        *,
        organization_id: str,
    ) -> DocumentResponse:
        """Attach a canonical ``app.documents`` row to a deal.

        Links the document to the deal (``app.documents.deal_id``) and fills the
        matching ``app.deal_document_packages`` slot, chosen by document type
        from ``app.document_requirements``. Documents whose type has no catalog
        requirement are still linked to the deal but get no package row, so a
        requirement is never invented.
        """
        deal_uuid = _as_uuid(deal_id, "deal_id")
        document_uuid = _as_uuid(document_id, "document_id")

        # Verify deal exists AND belongs to the caller's tenant (fail closed).
        deal = await self._session.get(Deal, deal_uuid)
        ensure_tenant_owned(
            getattr(deal, "tenant_id", None),
            organization_id=organization_id,
            ref=deal_id,
        )

        # Document ownership is proven in SQL against the canonical table,
        # which carries its own tenant column (row security applies too).
        doc_result = await self._session.execute(
            text(
                """
                SELECT d.document_id, d.document_type, d.title, d.deal_id,
                       v.file_name AS file_name, v.storage_path AS file_path,
                       v.file_size_bytes AS file_size, v.mime_type AS mime_type
                  FROM app.documents d
                  LEFT JOIN LATERAL (
                      SELECT dv.file_name, dv.storage_path, dv.file_size_bytes, dv.mime_type
                        FROM app.document_versions dv
                       WHERE dv.document_id = d.document_id
                       ORDER BY dv.version_number DESC
                       LIMIT 1
                  ) v ON true
                 WHERE d.document_id = CAST(:doc_id AS uuid)
                   AND d.tenant_id = CAST(:organization_id AS uuid)
                   AND d.deleted_at IS NULL
                """
            ),
            {"doc_id": document_uuid, "organization_id": organization_id},
        )
        doc_row = doc_result.mappings().first()
        if doc_row is None:
            raise NotFoundError(message=f"Document {document_id} not found")

        # A document belongs to one deal: moving it silently would strip it
        # from the deal it was filed under.
        if doc_row["deal_id"] is not None and doc_row["deal_id"] != deal_uuid:
            raise ConflictError(
                message="Document is already attached to another deal",
                details={
                    "document_id": str(document_uuid),
                    "deal_id": str(doc_row["deal_id"]),
                },
            )

        doc_type = doc_row["document_type"] or ""
        doc_title = doc_row["title"] or ""
        doc_file_name = doc_row["file_name"] or ""
        doc_file_path = doc_row["file_path"] or ""
        doc_file_size = doc_row["file_size"] or 0
        doc_mime = doc_row["mime_type"] or ""

        # Check if already attached (idempotent)
        existing_pkg_result = await self._session.execute(
            text(
                """
                SELECT id, requirement_id, status, verified, attached_at
                  FROM app.deal_document_packages
                 WHERE deal_id = CAST(:deal_id AS uuid)
                   AND document_id = CAST(:doc_id AS uuid)
                   AND deleted_at IS NULL
                 LIMIT 1
                """
            ),
            {"deal_id": deal_uuid, "doc_id": document_uuid},
        )
        existing_pkg = existing_pkg_result.mappings().first()

        if existing_pkg is not None:
            return DocumentResponse(
                id=document_id,
                document_type=doc_type,
                title=doc_title,
                status="attached",
                file_name=doc_file_name,
                file_path=doc_file_path,
                file_size=doc_file_size,
                mime_type=doc_mime,
                deal_id=deal_id,
                requirement_status=existing_pkg["status"],
                package_id=str(existing_pkg["id"]),
                requirement_id=str(existing_pkg["requirement_id"]),
                verified=bool(existing_pkg["verified"]),
                attached_at=(
                    str(existing_pkg["attached_at"]) if existing_pkg["attached_at"] else None
                ),
            )

        # Link the document to the deal (no-op when it is already there).
        await self._session.execute(
            text(
                """
                UPDATE app.documents
                   SET deal_id = CAST(:deal_id AS uuid),
                       updated_at = clock_timestamp()
                 WHERE document_id = CAST(:doc_id AS uuid)
                   AND tenant_id = CAST(:organization_id AS uuid)
                   AND deal_id IS NULL
                """
            ),
            {
                "deal_id": deal_uuid,
                "doc_id": document_uuid,
                "organization_id": organization_id,
            },
        )

        # Find the matching catalog requirement for this document type.
        requirement = None
        if doc_type:
            req_result = await self._session.execute(
                text(
                    """
                    SELECT id, label, document_type
                      FROM app.document_requirements
                     WHERE lower(document_type) = lower(:doc_type)
                       AND is_required = true
                       AND deleted_at IS NULL
                     ORDER BY sort_order, deal_type
                     LIMIT 1
                    """
                ),
                {"doc_type": doc_type},
            )
            requirement = req_result.mappings().first()

        if requirement is None:
            logger.info(
                "document_linked_without_requirement",
                deal_id=deal_id,
                document_id=document_id,
                doc_type=doc_type,
            )
            return DocumentResponse(
                id=document_id,
                document_type=doc_type,
                title=doc_title,
                status="attached",
                file_name=doc_file_name,
                file_path=doc_file_path,
                file_size=doc_file_size,
                mime_type=doc_mime,
                deal_id=deal_id,
            )

        # Fill the package slot for that requirement (one row per deal+requirement).
        package_result = await self._session.execute(
            text(
                """
                INSERT INTO app.deal_document_packages
                    (tenant_id, deal_id, requirement_id, document_id, status, attached_at)
                VALUES (
                    CAST(:organization_id AS uuid),
                    CAST(:deal_id AS uuid),
                    CAST(:requirement_id AS uuid),
                    CAST(:doc_id AS uuid),
                    'uploaded',
                    clock_timestamp()
                )
                ON CONFLICT (deal_id, requirement_id) DO UPDATE
                   SET document_id = EXCLUDED.document_id,
                       status = 'uploaded',
                       attached_at = clock_timestamp(),
                       updated_at = clock_timestamp()
                 RETURNING id, attached_at, verified
                """
            ),
            {
                "organization_id": organization_id,
                "deal_id": deal_uuid,
                "requirement_id": requirement["id"],
                "doc_id": document_uuid,
            },
        )
        package_row = package_result.mappings().one()

        logger.info(
            "document_attached_to_deal",
            deal_id=deal_id,
            document_id=document_id,
            doc_type=doc_type,
            document_role=requirement["document_type"],
        )

        return DocumentResponse(
            id=document_id,
            document_type=doc_type,
            title=doc_title,
            status="attached",
            file_name=doc_file_name,
            file_path=doc_file_path,
            file_size=doc_file_size,
            mime_type=doc_mime,
            deal_id=deal_id,
            document_role=requirement["document_type"],
            requirement_status="uploaded",
            package_id=str(package_row["id"]),
            requirement_id=str(requirement["id"]),
            requirement_label=requirement["label"],
            verified=bool(package_row["verified"]),
            attached_at=(
                str(package_row["attached_at"]) if package_row["attached_at"] else None
            ),
        )
