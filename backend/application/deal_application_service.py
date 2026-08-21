"""DealApplicationService — application service for Deal operations.

B4 Phase 1: Centeralizes all deal business logic.
API routes are thin adapters — they validate input, call this service, return response.
No business logic lives in API routes (Freeze v2 I7).

Operations:
- promote_to_deal: Full document→deal promotion flow (7 tables)
- get_deal / list_deals: Deal queries
- advance_status: Status transitions via DealLifecycleService
- get_timeline / get_checkpoints: Read-only timeline/checkpoint queries
"""

from __future__ import annotations

import json
import os
import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.application.dto import (
    AccountingIntent,
    CheckpointResponse,
    ConfidenceLevel,
    DealFilters,
    DealResponse,
    DocumentRole,
    LifecycleStage,
    PromoteToDealResponse,
    RequirementResponse,
    RequirementStatus,
    StatusTransitionResponse,
    TimelineEvent,
    PaginatedDealResponse,
)
from backend.application.deal_repository import (
    DealFilterParams,
    DealRepository,
    SQLAlchemyDealRepository,
)
from backend.config import settings
from backend.core.domain_events import DomainEvent, EVENT_DOCUMENT_READY
from backend.core.exceptions import InvalidTransitionError, NotFoundError
from backend.core.integration_event import EventAdapter
from backend.core.logging import get_logger
from backend.models.deal import Deal
from backend.models.deal_document_package import DealDocumentPackage
from backend.models.deal_timeline_event import DealTimelineEvent
from backend.models.document import Document
from backend.models.document_requirement import DocumentRequirement
from backend.services.deal_lifecycle_service import (
    DealLifecycleService,
    DealStatus,
)
from backend.services.compliance_service import ComplianceService

logger = get_logger(__name__)

# ═══════════════════════════════════════════════════════════════════
# Classification / confidence maps (business logic, not config)
# ═══════════════════════════════════════════════════════════════════

DOC_TYPE_TO_ROLE: dict[str, str] = {
    "contract": "sale_contract",
    "municipal_contract": "sale_contract",
    "invoice": "invoice",
    "receipt": "receipt",
    "act": "transfer_act",
    "payment_order": "payment_order",
    "property_doc": "egrn_extract",
    "bank_statement": "reconciliation",
}

DOC_ROLE_TO_REQ: dict[str, str] = {
    "sale_contract": "dkp",
    "transfer_act": "acceptance_act",
    "egrn_extract": "egrn_extract",
    "payment_order": "payment_order",
    "invoice": "invoice",
    "receipt": "receipt",
    "passport": "passport_seller",
    "certificate": "certificate",
    "cadastral": "cadastral_passport",
    "reconciliation": "reconciliation_act",
}

DOC_TO_DEAL_TYPE: dict[str, str] = {
    "contract": "purchase",
    "municipal_contract": "purchase",
    "invoice": "payment",
    "receipt": "expense",
    "act": "purchase",
    "payment_order": "payment",
    "property_doc": "registration",
    "bank_statement": "payment",
}

POSTABLE_TYPES = {"payment_order", "invoice", "receipt"}


# ═══════════════════════════════════════════════════════════════════
# Confidence / intent classifiers
# ═══════════════════════════════════════════════════════════════════


class ConfidenceGate:
    """Business rule: confidence thresholds for auto-promotion."""

    @staticmethod
    def evaluate(confidence: float) -> ConfidenceLevel:
        if confidence >= 0.90:
            return ConfidenceLevel.AUTO_PROMOTE
        elif confidence >= 0.70:
            return ConfidenceLevel.REVIEW_REQUIRED
        return ConfidenceLevel.MANUAL_CLASSIFICATION


class AccountingIntentClassifier:
    """Business rule: determine accounting intent from document type."""

    @staticmethod
    def classify(doc_type: str) -> AccountingIntent:
        return (
            AccountingIntent.POSTABLE
            if doc_type.lower() in POSTABLE_TYPES
            else AccountingIntent.NON_POSTABLE
        )


# ═══════════════════════════════════════════════════════════════════
# DealApplicationService
# ═══════════════════════════════════════════════════════════════════


class DealApplicationService:
    """Application service for Deal — the canonical entry point for deal operations.

    All business logic for deal management lives here.
    API routes are thin adapters: validate input → call service → return response.

    Uses SQLAlchemy async session for domain entity operations.
    Uses raw SQL (via session.execute(text(...))) ONLY for cross-schema reads
    where no SQLAlchemy model exists (e.g., accounting.document_intake).

    B4 Phase 3: list_deals and get_deal now use DealRepository (Specification pattern)
    instead of raw SQL queries. Pagination returns total count.
    """

    def __init__(
        self,
        session: AsyncSession,
        deal_repo: DealRepository | None = None,
    ) -> None:
        self._session = session
        self._lifecycle = DealLifecycleService(session)
        self._deal_repo = deal_repo or SQLAlchemyDealRepository()

    # ── Deal queries ──────────────────────────────────────────────

    async def get_deal(self, deal_id: str) -> DealResponse:
        """Get a single deal by ID."""
        from uuid import UUID

        row = await self._deal_repo.find_by_id(self._session, UUID(deal_id))
        if row is None:
            raise NotFoundError(message=f"Deal {deal_id} not found")
        return _row_to_deal_response(row)

    async def list_deals(self, filters: DealFilters) -> PaginatedDealResponse:
        """List deals with optional filters (B4 Phase 3).

        Uses DealRepository with Specification pattern — no raw SQL.
        Returns PaginatedDealResponse with items, total, limit, offset.
        """
        params = DealFilterParams(
            status=filters.status,
            lifecycle_stage=filters.lifecycle_stage,
            deal_type=filters.deal_type,
            organization_id=filters.organization_id,
            property_id=filters.property_id,
            date_from=filters.date_from,
            date_to=filters.date_to,
            search=filters.search,
            page=filters.page,
            page_size=filters.page_size,
        )

        specs = params.to_specs()
        offset = max(0, (filters.page - 1) * filters.page_size)

        result = await self._deal_repo.find_all(
            self._session,
            specs,
            limit=filters.page_size,
            offset=offset,
            sort_by="created_at",
            sort_desc=True,
        )

        return PaginatedDealResponse(
            items=[_row_to_deal_response(r) for r in result.items],
            total=result.total,
            limit=result.limit,
            offset=result.offset,
        )

    # ── Status transitions ────────────────────────────────────────

    async def advance_status(
        self,
        deal_id: str,
        target: str,
        actor: str = "api",
        reason: str = "",
    ) -> StatusTransitionResponse:
        """Advance a deal's status via the lifecycle state machine.

        Delegates to DealLifecycleService.transition() — the canonical source of truth.
        Compliance gate is applied before the transition.
        """
        deal = await self._session.get(Deal, uuid.UUID(deal_id))
        if deal is None:
            raise NotFoundError(message=f"Deal {deal_id} not found")

        compliance = ComplianceService(self._session)
        result = await compliance.check_transition(deal, target)
        if not result.is_allowed:
            from backend.core.exceptions import TransitionBlocked

            raise TransitionBlocked(
                reasons=result.reasons,
                current=deal.status,
                target=target,
            )

        try:
            await self._lifecycle.transition(deal, target, actor=actor, reason=reason)
        except InvalidTransitionError as exc:
            raise InvalidTransitionError(
                message=exc.message,
                current=exc.details.get("current", ""),
                target=exc.details.get("target", ""),
            )

        await self._session.commit()

        return StatusTransitionResponse(
            id=str(deal.id),
            status=deal.status,
            lifecycle_stage=deal.lifecycle_stage or "",
            allowed_next=self._lifecycle.allowed_transitions(deal),
        )

    # ── Timeline ──────────────────────────────────────────────────

    async def get_timeline(self, deal_id: str) -> list[TimelineEvent]:
        """Get timeline events for a deal."""
        result = await self._session.execute(
            text(
                "SELECT id, event_type, title, description, metadata, created_at "
                "FROM deal_timeline_events WHERE deal_id = :deal_id "
                "ORDER BY created_at DESC LIMIT 50"
            ),
            {"deal_id": deal_id},
        )
        rows = result.mappings().all()
        return [
            TimelineEvent(
                event_id=str(r["id"]),
                event_type=r["event_type"],
                title=r["title"],
                description=r.get("description"),
                metadata=(
                    json.loads(r["metadata"])
                    if isinstance(r.get("metadata"), str)
                    else r.get("metadata")
                ),
                created_at=str(r["created_at"]) if r.get("created_at") else None,
            )
            for r in rows
        ]

    # ── Checkpoints ───────────────────────────────────────────────

    async def get_checkpoints(self, deal_id: str) -> list[CheckpointResponse]:
        """Get checkpoints for a deal."""
        from backend.models.deal_checkpoint import DealCheckpoint
        from sqlalchemy import select

        result = await self._session.execute(
            select(DealCheckpoint)
            .where(DealCheckpoint.deal_id == uuid.UUID(deal_id))
            .order_by(DealCheckpoint.sort_order)
        )
        checkpoints = result.scalars().all()
        return [
            CheckpointResponse(
                id=str(c.id),
                deal_id=str(c.deal_id),
                stage=c.stage,
                checkpoint_key=c.checkpoint_key,
                label=c.label,
                description=c.description,
                is_required=c.is_required,
                is_completed=c.is_completed,
                sort_order=c.sort_order,
                completed_at=str(c.completed_at) if c.completed_at else None,
                completed_by=str(c.completed_by) if getattr(c, "completed_by", None) else None,
            )
            for c in checkpoints
        ]

    # ── Requirements ──────────────────────────────────────────────

    async def get_requirements(self, deal_id: str) -> list[RequirementResponse]:
        """Get document requirements for a deal."""
        result = await self._session.execute(
            text(
                """SELECT dp.id, dp.requirement_id, dp.document_role,
                          dp.requirement_status, dp.verified,
                          dp.document_id, dp.attached_at,
                          r.label, r.document_type, r.is_required, r.sort_order
                   FROM deal_document_packages dp
                   LEFT JOIN document_requirements r ON r.id = dp.requirement_id
                   WHERE dp.deal_id = :deal_id AND dp.deleted_at IS NULL
                   ORDER BY r.sort_order"""
            ),
            {"deal_id": deal_id},
        )
        rows = result.mappings().all()
        return [
            RequirementResponse(
                package_id=str(r["id"]),
                requirement_id=str(r["requirement_id"]) if r["requirement_id"] else "",
                document_role=r["document_role"] or "",
                status=r["requirement_status"] or "",
                verified=bool(r["verified"]),
                document_id=str(r["document_id"]) if r["document_id"] else "",
                label=r["label"] or "",
                document_type=r["document_type"] or "",
                is_required=bool(r["is_required"]),
                attached_at=str(r["attached_at"]) if r.get("attached_at") else None,
            )
            for r in rows
        ]

    # ── Promote to Deal (core business operation) ─────────────────

    async def promote_to_deal(
        self,
        document_id: str,
        *,
        system_user_id: str | None = None,
    ) -> PromoteToDealResponse:
        """Promote an OCR document to a Deal.

        This is the canonical entry point for the document→deal promotion flow.
        Idempotent: calling twice returns the same deal.
        Confidence-gated: low-confidence docs are rejected.

        Business logic:
        1. Read document intake from accounting.document_intake (cross-schema)
        2. Idempotency check — if already promoted, return existing deal
        3. Confidence gate — reject low-confidence docs
        4. Parse parties and fields from extracted_fields JSON
        5. Resolve organization_id from company_id
        6. Create deal record
        7. Mark document as promoted
        8. Create document record in public.documents
        9. Create deal_document_packages (document link + requirements)
        10. Emit timeline events
        11. Emit document.ready event for downstream consumers

        Uses SQLAlchemy models for all domain tables.
        Only accounting.document_intake is accessed via raw SQL (no model).
        """
        uid = system_user_id or settings.SYSTEM_USER_ID

        # 1. Read document intake
        intake = await self._read_document_intake(document_id)
        if intake is None:
            from backend.core.exceptions import NotFoundError

            raise NotFoundError(message="Document intake not found")

        # 2. Idempotency check
        if intake.get("promoted_deal_id"):
            existing_deal = await self._find_existing_deal(intake["promoted_deal_id"])
            if existing_deal:
                # Re-emit document.ready
                public_doc_id = await self._resolve_public_document_id(intake)
                if public_doc_id:
                    self._emit_document_ready(public_doc_id)
                return PromoteToDealResponse(
                    deal_id=str(existing_deal["id"]),
                    status="existing",
                    deal_stage=(
                        existing_deal.get("lifecycle_stage") or "deal_candidate"
                    ),
                    organization_id=(
                        str(existing_deal["organization_id"])
                        if existing_deal.get("organization_id")
                        else None
                    ),
                )

        # 3. Confidence gate
        doc_type = intake.get("classification") or "unknown"
        confidence = float(intake.get("confidence") or 0)
        conf_level = ConfidenceGate.evaluate(confidence)
        if conf_level == ConfidenceLevel.MANUAL_CLASSIFICATION:
            from backend.core.exceptions import ValidationError

            raise ValidationError(
                message=f"Low confidence ({confidence:.2f})",
            )
        if conf_level == ConfidenceLevel.REVIEW_REQUIRED:
            return PromoteToDealResponse(
                deal_id="",
                status="review_required",
                document_confidence=round(confidence, 2),
                document_type=doc_type,
            )

        # 4. Parse fields and parties
        fields, parties = self._parse_extracted_fields(intake.get("extracted_fields"))
        deal_type = DOC_TO_DEAL_TYPE.get(doc_type, "other")
        doc_role = DOC_TYPE_TO_ROLE.get(doc_type, "unknown")
        counterparty_inn = self._extract_counterparty_inn(fields)
        company_id = intake.get("company_id")
        file_name = intake.get("file_name", "")

        # 5. Resolve organization
        organization_id = await self._resolve_organization_id(company_id)

        # 6. Resolve parties and price
        counterparty, our_name = self._extract_parties(parties)
        price = self._extract_price(fields)

        deal_title = self._build_deal_title(deal_type, our_name, counterparty, file_name)
        now = datetime.utcnow()

        # 7. Create deal via raw SQL (preserving legacy behavior with nullable property_id)
        await self._create_deal_raw(
            deal_type=deal_type,
            deal_title=deal_title,
            file_name=file_name,
            price=price,
            organization_id=organization_id,
            system_user_id=uid,
            now=now,
        )

        # Read back the generated UUID
        deal_row = await self._session.execute(
            text(
                "SELECT id FROM deals WHERE title = :title "
                "AND created_at = :created_at ORDER BY created_at DESC LIMIT 1"
            ),
            {"title": deal_title[:200], "created_at": now},
        )
        deal_result = deal_row.mappings().first()
        if not deal_result:
            raise ValidationError(message="Failed to create deal")
        deal_id_str = str(deal_result["id"])

        # 8. Mark document as promoted in both schemas
        await self._mark_document_promoted(
            document_id,
            deal_id_str,
            auto_promoted=(conf_level == ConfidenceLevel.AUTO_PROMOTE),
        )

        # Resolve public document ID for downstream consumers
        public_document_id = await self._resolve_and_update_public_document(
            intake, deal_id_str
        )

        # Emit document.ready for downstream consumers
        if public_document_id:
            extracted = intake.get("extracted_fields") or {}
            if isinstance(extracted, str):
                try:
                    extracted = json.loads(extracted)
                except json.JSONDecodeError:
                    extracted = {}
            profile_parsed = self._parse_profile(intake.get("profile"))
            self._emit_document_ready(
                public_document_id,
                {
                    "extracted_fields": extracted,
                    "profile": profile_parsed,
                    "pipeline_stage": "ANALYZED",
                },
            )

        # 9. Create document record in public.documents
        doc_id = uuid.uuid4()
        doc = Document(
            id=doc_id,
            document_type=doc_type,
            status="received",
            title=file_name[:200],
            file_name=file_name,
            file_path=f"/intake/{document_id}",
            file_size=0,
            mime_type="application/octet-stream",
            uploaded_by=uuid.UUID(uid),
            deal_id=uuid.UUID(deal_id_str),
            created_at=now,
            updated_at=now,
        )
        self._session.add(doc)
        await self._session.flush()

        # 10. Create deal_document_packages
        requirement_results = await self._create_document_packages(
            deal_id_str=deal_id_str,
            doc_id=str(doc.id),
            deal_type=deal_type,
            doc_role=doc_role,
            counterparty_inn=counterparty_inn,
            now=now,
        )

        # 11. Emit timeline events
        accounting_intent = AccountingIntentClassifier.classify(doc_type)
        await self._emit_timeline_events(
            deal_id_str=deal_id_str,
            deal_title=deal_title,
            doc_id=str(doc.id),
            doc_role=doc_role,
            file_name=file_name,
            organization_id=organization_id,
            deal_type=deal_type,
            doc_type=doc_type,
            accounting_intent=accounting_intent,
        )

        # Commit the transaction
        await self._session.commit()

        missing_count = sum(
            1 for r in requirement_results if r.get("status") != "verified"
        )

        return PromoteToDealResponse(
            deal_id=deal_id_str,
            status="created",
            deal_type=deal_type,
            deal_title=deal_title[:200],
            deal_stage=LifecycleStage.DEAL_CANDIDATE.value,
            document_type=doc_type,
            document_role=doc_role,
            document_confidence=round(confidence, 2),
            confidence_level=conf_level.value,
            accounting_intent=accounting_intent.value,
            auto_promoted=(conf_level == ConfidenceLevel.AUTO_PROMOTE),
            price=price,
            counterparty=counterparty,
            parties=parties,
            organization_id=organization_id,
            document_requirements=requirement_results,
            missing_count=missing_count,
        )

    # ── Private helpers ───────────────────────────────────────────

    async def _read_document_intake(self, document_id: str) -> dict | None:
        """Read document intake from accounting.document_intake (cross-schema).

        Fallback: if not found by id, look up by checksum via public.document_intake,
        then match accounting.document_intake by file_hash (= checksum).
        """
        row = await self._session.execute(
            text(
                """SELECT a.id, a.company_id, a.file_name, a.classification, a.confidence,
                          a.extracted_fields, a.status, a.promoted_deal_id, a.final_type, a.file_hash,
                          p.profile
                   FROM accounting.document_intake a
                   JOIN public.document_intake p ON p.document_id = a.id::text
                   WHERE p.document_id = :doc_id"""
            ),
            {"doc_id": document_id},
        )
        result = row.mappings().first()

        if result is None:
            # Fallback: search by file_hash
            checksum_row = await self._session.execute(
                text(
                    "SELECT checksum FROM document_intake WHERE document_id = :doc_id"
                ),
                {"doc_id": document_id},
            )
            checksum = checksum_row.scalar_one_or_none()
            if checksum:
                fallback_row = await self._session.execute(
                    text(
                        """SELECT id, company_id, file_name, classification, confidence,
                                  extracted_fields, status, promoted_deal_id, final_type, file_hash
                           FROM accounting.document_intake WHERE file_hash = :hash"""
                    ),
                    {"hash": checksum},
                )
                result = fallback_row.mappings().first()

        return dict(result) if result else None

    async def _find_existing_deal(self, deal_id: str) -> dict | None:
        """Find an existing deal by ID (raw query for cross-schema compatibility)."""
        row = await self._session.execute(
            text(
                "SELECT id, status, lifecycle_stage, organization_id "
                "FROM public.deals WHERE id = :id"
            ),
            {"id": deal_id},
        )
        result = row.mappings().first()
        return dict(result) if result else None

    async def _resolve_public_document_id(self, intake: dict) -> str | None:
        """Resolve the public.document_intake document_id from checksum."""
        file_hash = intake.get("file_hash")
        if not file_hash:
            return None
        row = await self._session.execute(
            text(
                "SELECT document_id FROM public.document_intake WHERE checksum = :hash"
            ),
            {"hash": file_hash},
        )
        result = row.scalar_one_or_none()
        return str(result) if result else None

    @staticmethod
    def _parse_extracted_fields(raw: Any) -> tuple[dict, list]:
        """Parse extracted_fields JSON into fields dict and parties list."""
        if not raw:
            return {}, []
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except json.JSONDecodeError:
                return {}, []
        if isinstance(raw, dict):
            parties = raw.get("parties", []) or raw.get("party", []) or []
            return raw, parties
        return {}, []

    @staticmethod
    def _extract_counterparty_inn(fields: dict) -> str:
        """Extract counterparty INN from fields."""
        for key in ("vat_number", "inn", "INN"):
            val = fields.get(key)
            if isinstance(val, list) and val:
                return val[0]
            if isinstance(val, str) and val:
                return val
        return ""

    @staticmethod
    def _extract_parties(parties: list) -> tuple[str, str]:
        """Extract counterparty and our_side names from parties."""
        counterparty = ""
        our_name = ""
        for p in parties:
            rel = p.get("relation", {}) if isinstance(p, dict) else {}
            if rel.get("role") == "counterparty":
                counterparty = (
                    p.get("identity", {}).get("name", "")
                    if isinstance(p, dict)
                    else ""
                )
            if rel.get("role") == "our_side":
                our_name = (
                    p.get("identity", {}).get("name", "")
                    if isinstance(p, dict)
                    else ""
                )
        return counterparty, our_name

    @staticmethod
    def _extract_price(fields: dict) -> float:
        """Extract max price from amounts field."""
        amounts = fields.get("amounts")
        if not amounts:
            return 0.0
        try:
            return max(float(a) for a in amounts)
        except (ValueError, TypeError):
            return 0.0

    @staticmethod
    def _build_deal_title(
        deal_type: str, our_name: str, counterparty: str, file_name: str
    ) -> str:
        """Build a human-readable deal title."""
        prefix = f"{our_name} - " if our_name else ""
        action = "Покупка" if deal_type == "purchase" else "Платёж"
        subject = counterparty[:100] if counterparty else file_name[:80]
        return f"{prefix}{action} - {subject}"

    async def _create_deal_raw(
        self,
        *,
        deal_type: str,
        deal_title: str,
        file_name: str,
        price: float,
        organization_id: str | None,
        system_user_id: str,
        now: datetime,
    ) -> None:
        """Create a deal record via raw SQL.

        Uses raw SQL because property_id is nullable in practice (set later
        by DealContextResolutionConsumer), even though the SQLAlchemy model
        declares it as non-nullable. This preserves the legacy behavior.
        """
        deal_id = str(uuid.uuid4())
        org_id = organization_id
        created_by = system_user_id

        await self._session.execute(
            text(
                """INSERT INTO public.deals (id, deal_type, status, lifecycle_stage,
                    property_id, title, description,
                    price, price_currency, commission, deposit_amount,
                    start_date, source, created_by,
                    organization_id, created_at, updated_at)
                   VALUES (:id, :deal_type, 'initiated', :lifecycle_stage,
                    :property_id, :title, :description,
                    :price, 'RUB', 0.0, 0.0,
                    :start_date, 'ocr_ingestion', :created_by,
                    :organization_id, :created_at, :created_at)"""
            ),
            {
                "id": deal_id,
                "deal_type": deal_type,
                "lifecycle_stage": LifecycleStage.DEAL_CANDIDATE.value,
                "property_id": None,
                "title": deal_title[:200],
                "description": f"Создан из: {file_name}",
                "price": price,
                "start_date": date.today(),
                "created_by": created_by,
                "organization_id": org_id,
                "created_at": now,
            },
        )

    async def _mark_document_promoted(
        self,
        document_id: str,
        deal_id: str,
        auto_promoted: bool,
    ) -> None:
        """Mark accounting.document_intake as promoted."""
        await self._session.execute(
            text(
                "UPDATE accounting.document_intake "
                "SET promoted_deal_id = :deal_id, confidence_auto_promoted = :auto "
                "WHERE id = :doc_id"
            ),
            {
                "deal_id": deal_id,
                "auto": auto_promoted,
                "doc_id": document_id,
            },
        )

    async def _resolve_and_update_public_document(
        self, intake: dict, deal_id: str
    ) -> str | None:
        """Update public.document_intake.promoted_deal_id and return the document_id."""
        file_hash = intake.get("file_hash")
        if not file_hash:
            return None

        result = await self._session.execute(
            text(
                "SELECT document_id FROM public.document_intake WHERE checksum = :hash"
            ),
            {"hash": file_hash},
        )
        row = result.mappings().first()
        if row:
            public_doc_id = str(row["document_id"])
            await self._session.execute(
                text(
                    "UPDATE public.document_intake "
                    "SET promoted_deal_id = :deal_id "
                    "WHERE document_id = :doc_id"
                ),
                {"deal_id": deal_id, "doc_id": public_doc_id},
            )
            return public_doc_id
        return None

    @staticmethod
    def _parse_profile(raw_profile: Any) -> dict:
        """Parse the document profile JSON."""
        if raw_profile is None:
            return {}
        if isinstance(raw_profile, str):
            try:
                return json.loads(raw_profile)
            except json.JSONDecodeError:
                logger.warning("unparseable profile JSON")
                return {}
        if isinstance(raw_profile, dict):
            return raw_profile
        return {}

    async def _resolve_organization_id(
        self, company_id: str | None
    ) -> str | None:
        """Resolve organization_id from company_id via compliance.organization_profiles.

        If company_id doesn't exist in compliance.organization_profiles,
        looks up the company from public.companies and creates a profile.
        Uses the OrganizationProfileTable model — not raw SQL.
        """
        if not company_id:
            return None

        # Check if OrganizationProfile already exists
        from backend.compliance.infrastructure.persistence.tables import (
            OrganizationProfileTable,
        )

        existing = await self._session.get(OrganizationProfileTable, company_id)
        if existing:
            return company_id

        # Look up company from public.companies
        comp_row = await self._session.execute(
            text(
                "SELECT id, name, inn, tax_regime FROM public.companies WHERE id = :id"
            ),
            {"id": company_id},
        )
        company = comp_row.mappings().first()
        if not company:
            return None

        inn = company.get("inn") or ""
        entity_type = "individual" if len(inn) == 12 else "legal"

        now = datetime.utcnow()
        try:
            profile = OrganizationProfileTable(
                organization_id=uuid.UUID(company_id),
                name=company.get("name") or "",
                entity_type=entity_type,
                inn=inn,
                tax_regime=company.get("tax_regime") or "usn_income",
                has_employees=False,
                has_vat=False,
                region_code="",
                region_system="okato",
                reporting_period="yearly",
                settings={},
                version=1,
                status="active",
                created_at=now,
                updated_at=now,
                created_by="promote_to_deal",
                updated_by="promote_to_deal",
                source="import",
                archived_at=None,
            )
            self._session.add(profile)
            await self._session.flush()
            return company_id
        except Exception:
            return None

    async def _create_document_packages(
        self,
        *,
        deal_id_str: str,
        doc_id: str,
        deal_type: str,
        doc_role: str,
        counterparty_inn: str,
        now: datetime,
    ) -> list[dict]:
        """Create deal_document_packages — document link + requirements.

        Returns requirement results for the response.
        Uses ORM models DealDocumentPackage and DocumentRequirement.
        """
        from sqlalchemy import select as sa_select

        # Find matching requirement
        req_type_key = DOC_ROLE_TO_REQ.get(doc_role, "")
        req_result = await self._session.execute(
            sa_select(DocumentRequirement).where(
                DocumentRequirement.deal_type == deal_type,
                DocumentRequirement.document_type == req_type_key,
                DocumentRequirement.deleted_at.is_(None),
            ).limit(1)
        )
        req = req_result.scalar_one_or_none()
        req_id = str(req.id) if req else str(uuid.uuid4())

        # Create package for the attached document
        pkg = DealDocumentPackage(
            id=uuid.uuid4(),
            deal_id=uuid.UUID(deal_id_str),
            requirement_id=uuid.UUID(req_id),
            document_id=uuid.UUID(doc_id),
            status="attached",
            verified=True,
            attached_at=now,
            created_at=now,
            updated_at=now,
        )
        self._session.add(pkg)

        # Create requirements for remaining docs
        skip_passport = bool(counterparty_inn) and len(counterparty_inn) >= 10
        all_reqs = await self._session.execute(
            sa_select(DocumentRequirement)
            .where(
                DocumentRequirement.deal_type == deal_type,
                DocumentRequirement.deleted_at.is_(None),
            )
            .order_by(DocumentRequirement.sort_order)
        )
        requirements = all_reqs.scalars().all()

        requirement_results: list[dict] = []
        for req_item in requirements:
            if req_item.document_type == "passport_seller" and skip_passport:
                continue

            # Check if this requirement matches the attached document
            is_fulfilled = False
            for d_role_key, req_type in DOC_ROLE_TO_REQ.items():
                if req_type == req_item.document_type and d_role_key == doc_role:
                    is_fulfilled = True
                    break

            status = (
                "verified" if is_fulfilled else RequirementStatus.REQUESTED.value
            )
            if not is_fulfilled:
                req_role_val = DOC_ROLE_TO_REQ.get(doc_role, doc_role)
                pending_pkg = DealDocumentPackage(
                    id=uuid.uuid4(),
                    deal_id=uuid.UUID(deal_id_str),
                    requirement_id=req_item.id,
                    document_id=None,
                    status="pending",
                    verified=False,
                    created_at=now,
                    updated_at=now,
                )
                self._session.add(pending_pkg)

            requirement_results.append({
                "requirement_id": str(req_item.id),
                "document_type": req_item.document_type,
                "label": req_item.label,
                "is_required": req_item.is_required,
                "status": status,
                "document_role": doc_role,
            })

        await self._session.flush()
        return requirement_results

    async def _emit_timeline_events(
        self,
        *,
        deal_id_str: str,
        deal_title: str,
        doc_id: str,
        doc_role: str,
        file_name: str,
        organization_id: str | None,
        deal_type: str,
        doc_type: str,
        accounting_intent: AccountingIntent,
    ) -> None:
        """Emit timeline events for deal creation, document attachment, and accounting intent.

        Uses DealTimelineEvent ORM model — not raw SQL.
        """
        now = datetime.utcnow()

        # DEAL_CREATED
        event_meta = {
            "organization_id": organization_id,
            "deal_type": deal_type,
            "doc_type": doc_type,
        }
        self._session.add(
            DealTimelineEvent(
                id=uuid.uuid4(),
                deal_id=uuid.UUID(deal_id_str),
                event_type="DEAL_CREATED",
                source_component="document_pipeline",
                title=f"Сделка: {deal_title[:60]}",
                description=f"Сделка: {deal_title[:60]}",
                meta=event_meta,
                created_at=now,
            )
        )

        # DOCUMENT_ATTACHED
        self._session.add(
            DealTimelineEvent(
                id=uuid.uuid4(),
                deal_id=uuid.UUID(deal_id_str),
                event_type="DOCUMENT_ATTACHED",
                source_component="document_pipeline",
                title=f"Документ: {file_name[:60]}",
                description=f"Документ: {file_name[:60]}",
                meta={"doc_id": doc_id, "doc_role": doc_role},
                created_at=now,
            )
        )

        # ACCOUNTING_INTENT_DETECTED
        self._session.add(
            DealTimelineEvent(
                id=uuid.uuid4(),
                deal_id=uuid.UUID(deal_id_str),
                event_type="ACCOUNTING_INTENT_DETECTED",
                source_component="document_pipeline",
                title=f"Назначение: {accounting_intent.value}",
                description=f"Назначение: {accounting_intent.value}",
                meta={"intent": accounting_intent.value},
                created_at=now,
            )
        )

        await self._session.flush()

    @staticmethod
    def _emit_document_ready(
        public_document_id: str, payload_updates: dict | None = None
    ) -> None:
        """Emit document.ready via EventAdapter → OutboxRepository.

        Uses its own psycopg2 connection (OutboxRepository is sync),
        independent of the SQLAlchemy session.
        """
        from backend.repositories.outbox_repository import OutboxRepository

        base_payload = {
            "document_id": str(public_document_id),
            "status": "READY",
        }
        if payload_updates:
            base_payload.update(payload_updates)

        domain_event = DomainEvent(
            event_type=EVENT_DOCUMENT_READY,
            entity_type="document",
            entity_id=uuid.UUID(public_document_id),
            actor_id="system",
            payload=base_payload,
        )

        integration_event = EventAdapter.to_integration(
            domain_event,
            aggregate_type="Document",
            metadata={"producer": "promote-to-deal"},
        )

        outbox_repo = OutboxRepository(settings.DATABASE_SYNC_URL)
        outbox_repo.enqueue(integration_event)


# ═══════════════════════════════════════════════════════════════════
# Internal helpers
# ═══════════════════════════════════════════════════════════════════


def _row_to_deal_response(row: dict) -> DealResponse:
    """Convert a raw DB row to a DealResponse DTO."""
    return DealResponse(
        id=str(row["id"]),
        deal_type=row.get("deal_type", ""),
        status=row.get("status", ""),
        lifecycle_stage=row.get("lifecycle_stage"),
        property_id=str(row["property_id"]) if row.get("property_id") else None,
        title=row.get("title", ""),
        description=row.get("description"),
        price=float(row["price"]) if row.get("price") is not None else None,
        price_currency=row.get("price_currency"),
        commission=float(row["commission"]) if row.get("commission") is not None else None,
        commission_percent=(
            float(row["commission_percent"])
            if row.get("commission_percent") is not None
            else None
        ),
        deposit_amount=(
            float(row["deposit_amount"])
            if row.get("deposit_amount") is not None
            else None
        ),
        start_date=row["start_date"].isoformat() if row.get("start_date") else None,
        end_date=row["end_date"].isoformat() if row.get("end_date") else None,
        closing_date=row["closing_date"].isoformat() if row.get("closing_date") else None,
        source=row.get("source"),
        notes=row.get("notes"),
        created_by=str(row["created_by"]) if row.get("created_by") else None,
        organization_id=str(row["organization_id"]) if row.get("organization_id") else None,
        created_at=row["created_at"].isoformat() if row.get("created_at") else None,
        updated_at=row["updated_at"].isoformat() if row.get("updated_at") else None,
    )
