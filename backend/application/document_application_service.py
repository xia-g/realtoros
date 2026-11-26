"""DocumentApplicationService — application service for Deal Document operations.

B4 Phase 2: Provides get_documents and attach_document for deals.
Reads from public.document_intake (canonical) and public.documents.
Writes to deal_document_packages for document attachment.
All through domain services — no raw SQL in routes (Freeze v2 I7).
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.exceptions import NotFoundError, ValidationError
from backend.core.logging import get_logger
from backend.models.deal import Deal
from backend.models.deal_document_package import DealDocumentPackage
from backend.models.document import Document
from backend.models.document_requirement import DocumentRequirement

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
        document_type=row.get("document_type", ""),
        title=row.get("title", ""),
        status=row.get("status", "pending"),
        file_name=row.get("file_name", ""),
        file_path=row.get("file_path", ""),
        file_size=row.get("file_size") or 0,
        mime_type=row.get("mime_type", ""),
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


from backend.application.tenant_scope import ensure_tenant_owned  # noqa: F401 (re-export)


class DocumentApplicationService:
    """Application service for Deal Documents.

    Reads from public.documents (not legacy document_intake directly — the
    promote-to-deal flow already creates public.documents records).
    Uses deal_document_packages for the deal↔document relationship.
    """

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # ── Get documents ──────────────────────────────────────────────

    async def get_documents(
        self, deal_id: str, *, company_id: str, organization_id: str
    ) -> list[DocumentResponse]:
        """Get all documents attached to a deal.

        Reads from public.documents joined with deal_document_packages
        to get the document role and requirement status.
        Also reads from accounting.document_intake for documents
        promoted to this deal that don't yet have a public.documents entry.
        """
        # Verify deal exists AND belongs to the caller's tenant (fail closed).
        deal = await self._session.get(Deal, uuid.UUID(deal_id))
        ensure_tenant_owned(
            getattr(deal, "organization_id", None),
            organization_id=organization_id,
            ref=deal_id,
        )

        documents: list[DocumentResponse] = []

        # 1. Documents from public.documents (attached via deal_document_packages)
        result = await self._session.execute(
            text(
                """
                SELECT
                    d.id, d.document_type, d.title, d.status,
                    d.file_name, d.file_path, d.file_size, d.mime_type,
                    d.deal_id, d.created_at, d.updated_at,
                    dp.id AS package_id,
                    dr.document_type AS document_role,
                    dp.status AS requirement_status,
                    dp.requirement_id,
                    dp.verified,
                    dp.attached_at,
                    dr.id AS req_id,
                    dr.label AS req_label,
                    dr.document_type AS req_document_type
                FROM documents d
                LEFT JOIN deal_document_packages dp
                    ON dp.document_id = d.id AND dp.deleted_at IS NULL
                LEFT JOIN document_requirements dr
                    ON dr.id = dp.requirement_id
                WHERE d.deal_id = CAST(:deal_id AS uuid)
                  AND d.deleted_at IS NULL
                ORDER BY d.created_at DESC
                """
            ),
            {"deal_id": uuid.UUID(deal_id)},
        )
        rows = result.mappings().all()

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

        # 2. Documents from accounting.document_intake (promoted to this deal)
        intake_result = await self._session.execute(
            text(
                """
                SELECT
                    id AS id,
                    classification AS document_type,
                    COALESCE(file_name, id::text) AS title,
                    'ANALYZED' AS status,
                    COALESCE(file_name, '') AS file_name,
                    '' AS file_path,
                    0 AS file_size,
                    'application/octet-stream' AS mime_type,
                    CAST(:deal_id_str AS text) AS deal_id,
                    created_at,
                    created_at AS updated_at
                FROM accounting.document_intake
                WHERE promoted_deal_id = CAST(:deal_id_str AS uuid)
                  AND company_id = CAST(:company_id AS uuid)
                  AND id::text NOT IN (
                      SELECT COALESCE(dp.document_id::text, '')
                      FROM deal_document_packages dp
                      WHERE dp.deal_id = CAST(:deal_id AS uuid) AND dp.deleted_at IS NULL
                  )
                ORDER BY created_at DESC
                """
            ),
            {
                "deal_id": uuid.UUID(deal_id),
                "deal_id_str": deal_id,
                "company_id": company_id,
            },
        )
        intake_rows = intake_result.mappings().all()

        for row in intake_rows:
            row_dict = dict(row)
            doc_id = str(row_dict["id"])
            # Check if already in the list (dedup)
            if any(d.id == doc_id for d in documents):
                continue
            documents.append(_row_to_response(row_dict))

        return documents

    # ── Attach document ────────────────────────────────────────────

    async def attach_document(
        self,
        deal_id: str,
        document_id: str,
        *,
        company_id: str,
        organization_id: str,
    ) -> DocumentResponse:
        """Attach a document to a deal.

        Creates a deal_document_packages entry linking the document to the deal.
        Queries document_requirements to find a matching requirement by document type.
        Uses canonical public.document_intake for document metadata.
        """
        # Verify deal exists AND belongs to the caller's tenant (fail closed).
        deal = await self._session.get(Deal, uuid.UUID(deal_id))
        ensure_tenant_owned(
            getattr(deal, "organization_id", None),
            organization_id=organization_id,
            ref=deal_id,
        )

        # Document ownership is proven in SQL before the ORM row is touched:
        # public.documents carries no tenant column, the intake tables do.
        owned = await self._session.execute(
            text(
                """
                SELECT 1 FROM public.document_intake
                 WHERE document_id = :doc_id AND organization_id = :org
                UNION ALL
                SELECT 1 FROM accounting.document_intake
                 WHERE id::text = :doc_id AND company_id = :company
                LIMIT 1
                """
            ),
            {"doc_id": document_id, "org": organization_id, "company": company_id},
        )
        if owned.first() is None:
            raise NotFoundError(message=f"Document {document_id} not found")

        # Find the document — try public.documents first, then accounting.document_intake
        doc = await self._session.get(Document, uuid.UUID(document_id))

        doc_type = ""
        doc_title = ""
        doc_file_name = ""

        if doc is not None:
            doc_type = doc.document_type
            doc_title = doc.title
            doc_file_name = doc.file_name

            # Update deal_id on the document if not already set
            if doc.deal_id != uuid.UUID(deal_id):
                doc.deal_id = uuid.UUID(deal_id)
                await self._session.flush()
        else:
            # Try document_intake
            intake_result = await self._session.execute(
                text(
                    "SELECT classification, file_name FROM accounting.document_intake "
                    "WHERE id = CAST(:doc_id AS uuid) AND company_id = CAST(:company_id AS uuid)"
                ),
                {"doc_id": document_id, "company_id": company_id},
            )
            intake_row = intake_result.mappings().first()
            if intake_row is None:
                raise NotFoundError(message=f"Document {document_id} not found")

            doc_type = intake_row["classification"] or "unknown"
            doc_file_name = intake_row["file_name"] or ""
            doc_title = doc_file_name

        # Check if already attached (idempotent)
        existing_pkg_result = await self._session.execute(
            select(DealDocumentPackage).where(
                DealDocumentPackage.deal_id == uuid.UUID(deal_id),
                DealDocumentPackage.document_id == uuid.UUID(document_id),
                DealDocumentPackage.deleted_at.is_(None),
            )
        )
        existing_pkg = existing_pkg_result.scalar_one_or_none()

        if existing_pkg is not None:
            # Already attached — return existing document info
            pkg = existing_pkg
            now = datetime.utcnow()
            return DocumentResponse(
                id=document_id,
                document_type=doc_type,
                title=doc_title,
                status="attached",
                file_name=doc_file_name,
                deal_id=deal_id,
                document_role=getattr(pkg, "document_role", None),
                requirement_status=getattr(pkg, "requirement_status", "uploaded"),
                package_id=str(pkg.id) if pkg else None,
                verified=bool(getattr(pkg, "verified", False)),
                attached_at=str(getattr(pkg, "attached_at", now)),
                created_at="",
                updated_at="",
            )

        # Find matching document requirement
        requirement_id = None
        doc_role = ""
        req_label = ""
        if doc_type:
            req_result = await self._session.execute(
                text(
                    "SELECT id, label, document_type FROM document_requirements "
                    "WHERE document_type = :doc_type AND is_required = true "
                    "ORDER BY sort_order LIMIT 1"
                ),
                {"doc_type": doc_type},
            )
            req_row = req_result.mappings().first()
            if req_row:
                requirement_id = req_row["id"]
                doc_role = req_row["document_type"]
                req_label = req_row["label"]

        # Create deal_document_packages entry
        now = datetime.utcnow()
        pkg = DealDocumentPackage(
            deal_id=uuid.UUID(deal_id),
            requirement_id=requirement_id or uuid.uuid4(),
            document_id=uuid.UUID(document_id),
            document_role=doc_role,
            requirement_status="uploaded",
            status="uploaded",
            attached_at=now,
            verified=False,
        )
        self._session.add(pkg)
        await self._session.flush()

        logger.info(
            "document_attached_to_deal",
            deal_id=deal_id,
            document_id=document_id,
            doc_type=doc_type,
            doc_role=doc_role,
        )

        return DocumentResponse(
            id=document_id,
            document_type=doc_type,
            title=doc_title,
            status="attached",
            file_name=doc_file_name,
            deal_id=deal_id,
            document_role=doc_role,
            requirement_status="uploaded",
            package_id=str(pkg.id) if pkg else None,
            requirement_id=str(requirement_id) if requirement_id else None,
            requirement_label=req_label,
            verified=False,
            attached_at=str(now),
            created_at="",
            updated_at="",
        )
