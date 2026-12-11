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
from datetime import date, datetime, timezone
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
    TenantSpec,
)
from backend.config import settings
from backend.core.domain_events import DomainEvent, EVENT_DOCUMENT_READY
from backend.core.exceptions import InvalidTransitionError, NotFoundError, ValidationError
from backend.core.integration_event import EventAdapter
from backend.core.logging import get_logger
from backend.platform.errors.base import DomainInvariantError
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

    async def get_deal(self, deal_id: str, tenant_id: str) -> DealResponse:
        """Get a single deal by ID, scoped to the caller's tenant.

        A deal that exists in another tenant is indistinguishable from a
        missing one (NotFoundError → 404).
        """
        from uuid import UUID

        row = await self._deal_repo.find_by_id(
            self._session, UUID(deal_id), UUID(tenant_id)
        )
        if row is None:
            raise NotFoundError(message=f"Deal {deal_id} not found")
        return _row_to_deal_response(row)

    async def list_deals(
        self, filters: DealFilters, tenant_id: str
    ) -> PaginatedDealResponse:
        """List deals with optional filters (B4 Phase 3).

        Uses DealRepository with Specification pattern — no raw SQL.
        ``tenant_id`` is the trusted request tenant: it is always applied as a
        server-side spec, independent of and in addition to any client-sent
        ``organization_id`` filter.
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
        specs.append(TenantSpec(uuid.UUID(str(tenant_id))))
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
        tenant_id: str,
        reason: str = "",
        actor_user_id: str | None = None,
    ) -> StatusTransitionResponse:
        """Advance a deal's stage through the Owner-approved stage policy.

        The edges come from ``APPROVED_STAGE_TRANSITIONS`` (P-5): a single
        forward chain ``INITIATION -> VERIFICATION -> MORTGAGE -> REGISTRATION
        -> CLOSING -> COMPLETED -> ARCHIVED`` plus ``CANCELLED`` as an exit from
        any working stage. A skip, a backward move or any edge out of
        ``ARCHIVED`` is refused and persists nothing.

        ``tenant_id`` is the trusted request tenant: the lookup is
        tenant-scoped, so a foreign or soft-deleted deal answers 404 exactly
        like a missing one, even on a privileged connection.

        The caller owns the transaction: this method flushes the new row state
        (and keeps the session's tenant binding alive) instead of committing, so
        the deal update and the outbox event staged from the same session become
        visible together or not at all.
        """
        from backend.domains.deal.models import (
            DEAL_STAGES,
            assert_stage_transition_approved,
        )
        from backend.models.deal import DEAL_STAGE_TO_STATUS
        from backend.platform.database.tenant_binding import (
            stage_outbox_event_sqlalchemy,
        )

        deal = await self._deal_repo.find_entity_by_id(
            self._session, uuid.UUID(deal_id), uuid.UUID(str(tenant_id))
        )
        if deal is None:
            raise NotFoundError(message=f"Deal {deal_id} not found")

        target_stage = target.upper()
        if target_stage not in DEAL_STAGES:
            raise ValidationError(
                message=f"Unknown deal stage '{target}'. Canonical stages: {', '.join(DEAL_STAGES)}."
            )

        try:
            assert_stage_transition_approved(deal.deal_stage, target_stage)
        except DomainInvariantError as exc:
            raise InvalidTransitionError(
                message=exc.message,
                current=deal.deal_stage,
                target=target_stage,
            )

        deal.status = DEAL_STAGE_TO_STATUS[target_stage]
        deal.updated_at = datetime.now(timezone.utc)
        if target_stage == "COMPLETED":
            # Outcome marker: once the row is archived its stage no longer says
            # whether the deal closed or was cancelled, so the closing date
            # carries the result (dashboard outcome, P45-IR-05).
            deal.actual_closing_date = datetime.now(timezone.utc).date()
        if actor_user_id:
            deal.updated_by = uuid.UUID(str(actor_user_id))
        await self._session.flush()

        # Same transaction as the row change (P45-IR-01): the caller commits
        # both together, so a rejected event insert rolls the stage change back.
        await stage_outbox_event_sqlalchemy(
            self._session,
            aggregate_type="Deal",
            aggregate_id=deal.id,
            event_type="DEAL_STAGE_ADVANCED",
            payload={
                "deal_id": str(deal.id),
                "tenant_id": str(deal.tenant_id),
                "target_status": DEAL_STAGE_TO_STATUS[target_stage],
                "reason": reason,
            },
            tenant_id=deal.tenant_id,
            event_id=uuid.uuid4(),
            occurred_at=datetime.now(timezone.utc),
            causation_id=uuid.UUID(str(actor_user_id)) if actor_user_id else None,
        )

        from backend.domains.deal.models import APPROVED_STAGE_TRANSITIONS

        return StatusTransitionResponse(
            id=str(deal.id),
            status=deal.status,
            lifecycle_stage=deal.lifecycle_stage or "",
            allowed_next=[
                DEAL_STAGE_TO_STATUS[stage]
                for stage in APPROVED_STAGE_TRANSITIONS.get(target_stage, ())
            ],
        )

    # ── Timeline ──────────────────────────────────────────────────

    async def get_timeline(
        self, deal_id: str, *, organization_id: str
    ) -> list[TimelineEvent]:
        """Get timeline events for a deal the caller's tenant owns."""
        from backend.application.tenant_scope import ensure_tenant_owned

        deal = await self._session.get(Deal, uuid.UUID(deal_id))
        ensure_tenant_owned(
            getattr(deal, "tenant_id", None),
            organization_id=organization_id,
            ref=deal_id,
        )
        result = await self._session.execute(
            text(
                "SELECT id, event_type, title, description, metadata, created_at "
                "FROM app.deal_timeline_events WHERE deal_id = :deal_id "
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

    async def get_requirements(
        self, deal_id: str, *, organization_id: str
    ) -> list[RequirementResponse]:
        """Get document requirements for a deal the caller's tenant owns."""
        from backend.application.tenant_scope import ensure_tenant_owned

        deal = await self._session.get(Deal, uuid.UUID(deal_id))
        ensure_tenant_owned(
            getattr(deal, "tenant_id", None),
            organization_id=organization_id,
            ref=deal_id,
        )
        result = await self._session.execute(
            text(
                """SELECT dp.id, dp.requirement_id,
                          COALESCE(r.document_type, '') AS document_role,
                          dp.status AS requirement_status, dp.verified,
                          dp.document_id, dp.attached_at,
                          r.label, r.document_type, r.is_required, r.sort_order
                   FROM app.deal_document_packages dp
                   LEFT JOIN app.document_requirements r ON r.id = dp.requirement_id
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
        company_id: str | None = None,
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

        # 0. Serialise concurrent promotions of the same document. Without this row
        # lock both callers read "not promoted" and each creates a deal.
        await self._session.execute(
            text(
                "SELECT id FROM accounting.document_intake "
                "WHERE id = CAST(:doc AS uuid) FOR UPDATE"
            ),
            {"doc": document_id},
        )

        # 1. Read document intake
        intake = await self._read_document_intake(document_id)
        if intake is None:
            # NotFoundError is imported at module level; a local re-import would
            # shadow it for the whole function (UnboundLocalError on earlier raises).
            raise NotFoundError(message="Document intake not found")

        # 2. Authorisation and Gate D run FIRST: an idempotent re-promotion must not
        # become a way to reach another tenant's deal (or to bypass the unmapped gate).
        caller_company = str(company_id).strip() if company_id else ""
        intake_company = str(intake.get("company_id") or "").strip()
        company_id = caller_company or intake_company

        # Gate D first: an unmapped caller is refused without learning anything
        # about the document; only then do we compare tenants (404, no disclosure).
        organization_id = await self._resolve_organization_id(company_id)
        if not organization_id:
            raise ValidationError(message="ACCOUNTING_TENANT_UNMAPPED")
        if caller_company and intake_company and caller_company != intake_company:
            raise NotFoundError(message="Document intake not found")

        # 3. Idempotency check
        if intake.get("promoted_deal_id"):
            existing_deal = await self._find_existing_deal(intake["promoted_deal_id"])
            if existing_deal:
                # Re-emit document.ready — resolution and emission share the one
                # verified tenant identity resolved above (never the raw
                # company_id from the intake row, never a global checksum hit).
                verified_organization_id = str(organization_id)
                public_doc_id = await self._resolve_public_document_id(
                    intake, organization_id=verified_organization_id
                )
                if public_doc_id:
                    await self._emit_document_ready(
                        public_doc_id,
                        organization_id=verified_organization_id,
                    )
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
            # ValidationError is imported at module level; a local re-import here
            # made the name local to the whole function and broke earlier raises.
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

        # 4. Authorisation: the caller's tenant must own the document. Without
        # this, a caller could promote another tenant's intake row by id and the
        # Gate D check below would run against the *document's* company.
        # 5. Parse fields and parties
        fields, parties = self._parse_extracted_fields(intake.get("extracted_fields"))
        deal_type = DOC_TO_DEAL_TYPE.get(doc_type, "other")
        doc_role = DOC_TYPE_TO_ROLE.get(doc_type, "unknown")
        counterparty_inn = self._extract_counterparty_inn(fields)
        file_name = intake.get("file_name", "")

        # 6. Resolve parties and price
        counterparty, our_name = self._extract_parties(parties)
        price = self._extract_price(fields)

        deal_title = self._build_deal_title(deal_type, our_name, counterparty, file_name)
        now = datetime.utcnow()

        # 7. Resolve the property from the document profile. `deals.property_id` is
        # NOT NULL, so a deal cannot exist without it; the same PropertyResolver the
        # deal-context consumer uses is the single source of truth (cadastral →
        # address → create). No property is invented here.
        from backend.services.deal_context_resolution.property_resolver import (
            PropertyResolver,
        )

        profile_parsed = self._parse_profile(intake.get("profile"))
        property_data = (
            (profile_parsed.get("profile") or {}).get("sections") or {}
        ).get("property") or {}
        property_result = await PropertyResolver(self._session).resolve(
            cadastral_number=property_data.get("cadastral_number"),
            address=property_data.get("address"),
            property_type=property_data.get("property_type"),
            total_area=property_data.get("total_area"),
        )
        property_id = getattr(property_result, "entity_id", None)
        if not property_id:
            # Refuse before creating a deal, document, packages or events.
            raise ValidationError(message="PROPERTY_UNRESOLVED")

        # 8. Create deal via raw SQL with the resolved property
        deal_id_str = await self._create_deal_raw(
            deal_type=deal_type,
            deal_title=deal_title,
            file_name=file_name,
            price=price,
            organization_id=organization_id,
            system_user_id=uid,
            now=now,
            property_id=str(property_id),
        )
        # `_create_deal_raw` returns the id it inserted: re-reading by title was
        # race-prone (two promotions with the same title could swap ids).

        # Emit deal.created → Knowledge Graph sync (GraphSyncConsumer). The
        # raw-SQL INSERT above bypasses DealService, so the publisher lives
        # here; SAME-SESSION transactional outbox (atomic with the deal
        # INSERT and the :555 commit — rollback also rolls the event back).
        await self._emit_deal_created(
            deal_id=deal_id_str,
            deal_type=deal_type,
            title=deal_title,
            organization_id=str(organization_id) if organization_id else None,
        )

        # 8. Mark document as promoted in both schemas
        await self._mark_document_promoted(
            document_id,
            deal_id_str,
            auto_promoted=(conf_level == ConfidenceLevel.AUTO_PROMOTE),
        )

        # Resolve public document ID for downstream consumers
        public_document_id = await self._resolve_and_update_public_document(
            intake, deal_id_str, organization_id=organization_id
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
            await self._emit_document_ready(
                public_document_id,
                organization_id=str(organization_id or ""),
                payload_updates={
                    "extracted_fields": extracted,
                    "profile": profile_parsed,
                    "pipeline_stage": "ANALYZED",
                },
            )

        # 9. Create document record in public.documents
        doc_id = uuid.uuid4()
        doc = Document(
            id=doc_id,
            document_type=self._canonical_document_type(doc_type),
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

    async def attach_to_deal(
        self,
        document_id: str,
        deal_id: str,
        *,
        system_user_id: str | None = None,
        company_id: str | None = None,
    ) -> PromoteToDealResponse:
        """Attach an intake document to an EXISTING deal (no deal is created).

        Same guarantees as ``promote_to_deal``: row lock on the intake, tenant
        verification against the caller's company, confidence gate, idempotent
        re-attachment, ``document.ready`` emitted for the downstream chain
        (property/client resolution and the accounting intent).

        A document already attached to a different deal is refused — moving a
        document between deals stays an explicit operator action.
        """
        uid = system_user_id or settings.SYSTEM_USER_ID

        await self._session.execute(
            text(
                "SELECT id FROM accounting.document_intake "
                "WHERE id = CAST(:doc AS uuid) FOR UPDATE"
            ),
            {"doc": document_id},
        )

        intake = await self._read_document_intake(document_id)
        if intake is None:
            raise NotFoundError(message="Document intake not found")

        caller_company = str(company_id).strip() if company_id else ""
        intake_company = str(intake.get("company_id") or "").strip()
        company_id = caller_company or intake_company

        organization_id = await self._resolve_organization_id(company_id)
        if not organization_id:
            raise ValidationError(message="ACCOUNTING_TENANT_UNMAPPED")
        if caller_company and intake_company and caller_company != intake_company:
            raise NotFoundError(message="Document intake not found")

        deal = await self._find_existing_deal(deal_id)
        if deal is None or str(deal.get("organization_id") or "") != str(
            organization_id
        ):
            # No cross-tenant disclosure: unknown and foreign deals look alike.
            raise NotFoundError(message="Deal not found")

        promoted = intake.get("promoted_deal_id")
        if promoted:
            if str(promoted) == str(deal_id):
                public_doc_id = await self._resolve_public_document_id(
                    intake, organization_id=str(organization_id)
                )
                if public_doc_id:
                    await self._emit_document_ready(
                        public_doc_id, organization_id=str(organization_id)
                    )
                return PromoteToDealResponse(
                    deal_id=str(deal_id),
                    status="existing",
                    deal_stage=deal.get("lifecycle_stage") or "deal_candidate",
                    organization_id=str(organization_id),
                )
            raise ValidationError(message="DOCUMENT_ALREADY_ATTACHED")

        doc_type = intake.get("classification") or "unknown"
        confidence = float(intake.get("confidence") or 0)
        conf_level = ConfidenceGate.evaluate(confidence)
        if conf_level == ConfidenceLevel.MANUAL_CLASSIFICATION:
            raise ValidationError(message=f"Low confidence ({confidence:.2f})")
        if conf_level == ConfidenceLevel.REVIEW_REQUIRED:
            return PromoteToDealResponse(
                deal_id="",
                status="review_required",
                document_confidence=round(confidence, 2),
                document_type=doc_type,
            )

        fields, parties = self._parse_extracted_fields(intake.get("extracted_fields"))
        deal_type = deal.get("deal_type") or DOC_TO_DEAL_TYPE.get(doc_type, "other")
        doc_role = DOC_TYPE_TO_ROLE.get(doc_type, "unknown")
        counterparty_inn = self._extract_counterparty_inn(fields)
        counterparty, _ = self._extract_parties(parties)
        price = self._extract_price(fields)
        file_name = intake.get("file_name", "")
        deal_title = deal.get("title") or ""
        now = datetime.utcnow()

        await self._mark_document_promoted(
            document_id,
            str(deal_id),
            auto_promoted=(conf_level == ConfidenceLevel.AUTO_PROMOTE),
        )

        public_document_id = await self._resolve_and_update_public_document(
            intake, str(deal_id), organization_id=organization_id
        )
        if public_document_id:
            profile_parsed = self._parse_profile(intake.get("profile"))
            await self._emit_document_ready(
                public_document_id,
                organization_id=str(organization_id or ""),
                payload_updates={
                    "extracted_fields": fields,
                    "profile": profile_parsed,
                    "pipeline_stage": "ANALYZED",
                },
            )

        doc = Document(
            id=uuid.uuid4(),
            document_type=self._canonical_document_type(doc_type),
            status="received",
            title=file_name[:200],
            file_name=file_name,
            file_path=f"/intake/{document_id}",
            file_size=0,
            mime_type="application/octet-stream",
            uploaded_by=uuid.UUID(uid),
            deal_id=uuid.UUID(str(deal_id)),
            created_at=now,
            updated_at=now,
        )
        self._session.add(doc)
        await self._session.flush()

        requirement_results = await self._create_document_packages(
            deal_id_str=str(deal_id),
            doc_id=str(doc.id),
            deal_type=deal_type,
            doc_role=doc_role,
            counterparty_inn=counterparty_inn,
            now=now,
        )

        accounting_intent = AccountingIntentClassifier.classify(doc_type)
        await self._emit_timeline_events(
            deal_id_str=str(deal_id),
            deal_title=deal_title,
            doc_id=str(doc.id),
            doc_role=doc_role,
            file_name=file_name,
            organization_id=organization_id,
            deal_type=deal_type,
            doc_type=doc_type,
            accounting_intent=accounting_intent,
        )

        await self._session.commit()

        return PromoteToDealResponse(
            deal_id=str(deal_id),
            status="attached",
            deal_type=deal_type,
            deal_title=deal_title[:200],
            deal_stage=deal.get("lifecycle_stage") or "deal_candidate",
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
            missing_count=sum(
                1 for r in requirement_results if r.get("status") != "verified"
            ),
        )

    # ── Private helpers ───────────────────────────────────────────

    async def _read_document_intake(
        self, document_id: str, *, company_id: str | None = None
    ) -> dict | None:
        """Read document intake from accounting.document_intake (cross-schema).

        Resolution order (2026-10-15 checksum-fallback hardening):
        1. Canonical: accounting row JOINed to public.document_intake by
           ``p.document_id = a.id::text`` (identity + profile in one row).
        2. Fallback by checksum — ONLY when the accounting row was found by id
           but has no canonical public counterpart, and the public side yields
           EXACTLY ONE checksum match whose tenant identity is PROVABLE:
           public.organization_id must equal the accounting company's
           organization identity (organization profile mapping). Otherwise the
           fallback fails closed:
             - 0 public checksum rows → None → NotFound (existing contract);
             - >1 rows → ValidationError("ambiguous_document_checksum");
             - tenant identity not provable → ValidationError(
               "unverified_document_tenant").
        DB errors are never masked — they propagate to the caller.
        """
        # 1. Canonical path
        row = await self._session.execute(
            text(
                """SELECT a.id, a.company_id, a.file_name, a.classification, a.confidence,
                          a.extracted_fields, a.status, a.promoted_deal_id, a.final_type, a.file_hash,
                          p.profile
                   FROM accounting.document_intake a
                   JOIN public.document_intake p ON p.document_id = a.id::text
                   WHERE p.document_id = CAST(:doc_id AS text)
                     AND (CAST(:company_id AS uuid) IS NULL OR a.company_id = CAST(:company_id AS uuid))"""
            ),
            {"doc_id": document_id, "company_id": company_id},
        )
        result = row.mappings().first()

        if result is not None:
            return dict(result)

        # 2. Checksum fallback. Locate the accounting row by id FIRST — it is
        # the identity source; its file_hash drives the public-side match.
        acc_row = await self._session.execute(
            text(
                """SELECT id, company_id, file_name, classification, confidence,
                          extracted_fields, status, promoted_deal_id, final_type, file_hash
                   FROM accounting.document_intake WHERE id::text = CAST(:doc_id AS text)
                     AND (CAST(:company_id AS uuid) IS NULL OR company_id = CAST(:company_id AS uuid))"""
            ),
            {"doc_id": document_id, "company_id": company_id},
        )
        acc = acc_row.mappings().first()
        if acc is None:
            return None

        file_hash = acc.get("file_hash")
        if not file_hash:
            # Nothing to match on — preserve the NotFound contract.
            return None

        pub_rows = await self._session.execute(
            text(
                """SELECT document_id, organization_id, profile
                   FROM public.document_intake WHERE checksum = :hash"""
            ),
            {"hash": file_hash},
        )
        candidates = pub_rows.mappings().all()

        if len(candidates) > 1:
            raise ValidationError(
                message=(
                    f"ambiguous_document_checksum: {len(candidates)} public "
                    f"document_intake rows share checksum {file_hash[:12]}…"
                )
            )

        if not candidates:
            # No public counterpart — accounting row alone is not promotable
            # (promote contract needs the public profile); NotFound as before.
            return None

        # Tenant verification: the single public row must PROVABLY belong to
        # the same organization as the accounting company. Proof = a resolved
        # organization identity on BOTH sides that is equal. public rows with
        # NULL organization_id, or an org that does not map to the accounting
        # company, cannot be verified → fail closed.
        pub = candidates[0]
        pub_org = pub.get("organization_id")

        company_org = await self._resolve_company_organization(acc.get("company_id"))

        if (
            pub_org is None
            or company_org is None
            or str(pub_org).strip() == ""
            or str(pub_org) != str(company_org)
        ):
            raise ValidationError(
                message=(
                    "unverified_document_tenant: public.document_intake row "
                    f"{str(pub.get('document_id'))[:8]}… cannot be proven to "
                    "belong to the accounting document's organization "
                    "(missing or conflicting organization identity)"
                )
            )

        # Verified single match: identity/promoted state stays from the
        # accounting row; only the public-side profile is attached.
        merged = dict(acc)
        merged["profile"] = pub.get("profile")
        return merged

    # ── Phase 0.3: explicit tenant→company mapping ───────────────────
    # The mapping table is the ONLY link between an accounting company and a
    # SaaS tenant. No UUID-equality assumption, no auto-provisioning.

    async def _resolve_company_organization(
        self, company_id: str | None
    ) -> str | None:
        """Return the active tenant organization for an accounting company.

        Reads ``compliance.company_organization_mapping``: an active, non-revoked
        row from ``company_id`` to ``organization_id``. Returns ``None`` when the
        company is unmapped or its mapping was revoked — callers fail closed.
        """
        if not company_id:
            return None

        result = await self._session.execute(
            text(
                """SELECT m.organization_id::text
                   FROM compliance.company_organization_mapping m
                   WHERE m.company_id = CAST(:company_id AS uuid)
                     AND m.status = 'active'
                     AND (m.revoked_at IS NULL OR m.revoked_at > now())
                   LIMIT 1"""
            ),
            {"company_id": str(company_id)},
        )
        return result.scalar_one_or_none()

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

    async def _resolve_public_document_id(
        self, intake: dict, *, organization_id: str | None
    ) -> str | None:
        """Resolve public.document_intake for this intake — tenant-scoped, fail-closed.

        The row is addressed by primary identity first, then by checksum, and every
        query carries the verified organization predicate: an identical file
        (same SHA-256) uploaded by another tenant can never resolve. A missing
        organization identity returns None *before* any query is issued.
        """
        org = (organization_id or "").strip()
        if not org:
            return None

        # 1. Primary identity. The canonical intake join guarantees
        #    public.document_intake.document_id = accounting.document_intake.id::text,
        #    so `id` (or an explicit `document_id`) is the same key.
        doc_id = str(intake.get("document_id") or intake.get("id") or "").strip()
        if doc_id:
            hit = await self._session.execute(
                text(
                    """
                    SELECT document_id FROM public.document_intake
                     WHERE document_id = :doc_id AND organization_id = :org
                    """
                ),
                {"doc_id": doc_id, "org": org},
            )
            found = hit.mappings().first()
            if found:
                return str(found["document_id"])

        # 2. Checksum fallback — same tenant only, deterministic order.
        file_hash = intake.get("file_hash")
        if not file_hash:
            return None
        rows = await self._session.execute(
            text(
                """
                SELECT document_id, created_at FROM public.document_intake
                 WHERE checksum = :hash AND organization_id = :org
                 ORDER BY created_at ASC NULLS LAST, document_id ASC
                """
            ),
            {"hash": file_hash, "org": org},
        )
        results = rows.mappings().all()
        if not results:
            return None
        return str(results[0]["document_id"])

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

    #: CHECK valid_document_type allows only this vocabulary in public.documents;
    #: OCR classifications (sale_contract, cadastral_passport, …) must be mapped.
    _PUBLIC_DOCUMENT_TYPE = {
        "sale_contract": "contract",
        "purchase_contract": "contract",
        "contract": "contract",
        "ddu": "contract",
        "cadastral_passport": "extract",
        "egrn": "extract",
        "extract": "extract",
        "passport": "passport",
        "deed": "deed",
        "receipt": "receipt",
        "statement": "statement",
    }

    @classmethod
    def _canonical_document_type(cls, ocr_type: str | None) -> str:
        return cls._PUBLIC_DOCUMENT_TYPE.get(str(ocr_type or "").lower(), "other")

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
        property_id: str,
    ) -> str:
        """Create a deal record via raw SQL.

        ``property_id`` is required by the schema (NOT NULL) and comes from the
        PropertyResolver run immediately before this call.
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
                    :start_date, :source, :created_by,
                    :organization_id, :created_at, :created_at)"""
            ),
            {
                "id": deal_id,
                "deal_type": deal_type,
                "lifecycle_stage": LifecycleStage.DEAL_CANDIDATE.value,
                "property_id": property_id,
                "title": deal_title[:200],
                "description": f"Создан из: {file_name}",
                "price": price,
                "start_date": date.today(),
                # CHECK valid_deal_source allows referral|site|direct|other.
                # Document ingestion is not a marketing source; provenance is kept
                # in `description` ("Создан из: <file>").
                "source": "other",
                "created_by": created_by,
                "organization_id": org_id,
                "created_at": now,
            },
        )
        return deal_id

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
        self, intake: dict, deal_id: str, *, organization_id: str
    ) -> str | None:
        """Link public.document_intake to the deal, scoped by identity and tenant.

        Addresses the row by the shared identity (accounting id == public
        document_id) and the caller's organisation — a checksum lookup could hit
        another tenant's identical file.
        """
        doc_id = str(intake.get("id") or "")
        if not doc_id:
            return None
        result = await self._session.execute(
            text(
                "UPDATE public.document_intake SET promoted_deal_id = CAST(:deal_id AS uuid) "
                "WHERE document_id = :doc_id AND organization_id = :org "
                "RETURNING document_id"
            ),
            {"deal_id": deal_id, "doc_id": doc_id, "org": str(organization_id)},
        )
        row = result.first()
        return str(row[0]) if row else None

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
        """Resolve organization_id via the explicit tenant→company mapping.

        Delegates to ``_resolve_company_organization`` — the single Phase 0.3
        resolution point. An active mapping from ``company_id`` to
        ``organization_id`` is the sole source of truth; Gate D forbids
        auto-provisioning and never trusts a caller-supplied organization ID.
        """
        if not company_id:
            return None

        org_id = await self._resolve_company_organization(company_id)
        if org_id is None:
            # Gate D: no auto-provisioning. An unmapped company is rejected;
            # creating the mapping inside a business operation would forge a
            # tenant boundary.
            return None
        return str(org_id)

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
        if req is None:
            # requirement_id is NOT NULL with an FK: a random UUID would violate it
            # and leave a half-promoted deal. Refuse instead of inventing a row.
            raise ValidationError(
                message=f"REQUIREMENT_NOT_CONFIGURED:{deal_type}:{req_type_key or doc_role}"
            )
        req_id = str(req.id)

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

    async def _emit_document_ready(
        self,
        public_document_id: str,
        *,
        organization_id: str,
        payload_updates: dict | None = None,
    ) -> None:
        """Emit document.ready into the canonical outbox on the SAME async session.

        Writes outbox.outbox_events (C2 Transactional Outbox) instead of the
        legacy ``event_outbox`` table, so the row commits or rolls back with the
        calling transaction and the EventPublisher drains it.
        """
        from backend.platform.database.tenant_binding import (
            stage_outbox_event_sqlalchemy,
        )

        tenant = str(organization_id or "").strip()
        if not tenant:
            # Fail closed at the producer too: an event without a tenant would be
            # skipped downstream anyway, so do not enqueue it.
            logger.error(
                "document_ready_emit_missing_tenant",
                document_id=str(public_document_id),
            )
            return

        payload = {
            "document_id": str(public_document_id),
            "status": "READY",
            "tenant_id": tenant,
            "organization_id": tenant,
        }
        if payload_updates:
            payload.update(payload_updates)
        # Trusted producer identity, set last so payload_updates cannot spoof it.
        payload["producer"] = "promote-to-deal"

        await stage_outbox_event_sqlalchemy(
            self._session,
            aggregate_type="Document",
            aggregate_id=uuid.UUID(public_document_id),
            event_type=EVENT_DOCUMENT_READY,
            payload=payload,
            tenant_id=uuid.UUID(tenant),
        )

    async def _emit_deal_created(
        self,
        *,
        deal_id: str,
        deal_type: str,
        title: str,
        organization_id: str | None,
    ) -> None:
        """Emit deal.created into the canonical outbox on the SAME async session.

        Atomic with the promoted-deal INSERT (transactional outbox): the row
        commits (or rolls back) together with the deal mutation in
        promote_to_deal(). Contract identical to DealService._emit_deal_event
        and DealLifecycleService._emit_status_changed_event — DomainEvent →
        EventAdapter.to_integration → outbox.outbox_events, consumed by
        GraphSyncConsumer (registered for deal.created in backend/main.py) to
        upsert the Deal node in the Knowledge Graph.

        (2026-10-12 atomicity fix: previously routed through
        OutboxRepository.enqueue, which committed on its own psycopg2
        connection — a later failure in promote_to_deal could leave an
        outbox event for a rolled-back deal. 2026-11-27: switched from the
        non-existent legacy ``event_outbox`` table to outbox.outbox_events.)
        """
        from backend.platform.database.tenant_binding import (
            stage_outbox_event_sqlalchemy,
        )

        tenant = str(organization_id or "").strip()
        if not tenant:
            logger.error("deal_created_emit_missing_tenant", deal_id=deal_id)
            return

        payload = {
            "deal_id": deal_id,
            "tenant_id": tenant,
            "organization_id": tenant,
            "deal_type": deal_type,
            "status": "initiated",
            "title": title,
        }

        await stage_outbox_event_sqlalchemy(
            self._session,
            aggregate_type="Deal",
            aggregate_id=uuid.UUID(deal_id),
            event_type="deal.created",
            payload=payload,
            tenant_id=uuid.UUID(tenant),
        )

        logger.debug(
            "deal_created_enqueued",
            deal_id=deal_id,
            tenant_id=tenant,
        )


# ═══════════════════════════════════════════════════════════════════
# Internal helpers
# ═══════════════════════════════════════════════════════════════════


def _row_to_deal_response(row: dict) -> DealResponse:
    """Convert a canonical app.deals row to a DealResponse DTO.

    Canonical columns (Package C / C10 S7.16):
      deal_id, tenant_id, deal_number, deal_stage, property_id, lead_agent_id,
      transaction_price, deposit_amount, commission_expected, commission_agreed,
      target_closing_date, actual_closing_date, cancellation_reason, version,
      created_at, created_by, updated_at, updated_by, deleted_at.
    """
    return DealResponse(
        id=str(row["id"]),
        deal_type=row.get("deal_type", ""),
        deal_number=row.get("deal_number", ""),
        deal_stage=row.get("deal_stage", ""),
        status=row.get("deal_stage", ""),
        lifecycle_stage=row.get("deal_stage"),
        property_id=str(row["property_id"]) if row.get("property_id") else None,
        title=row.get("deal_number", ""),
        description=None,
        price=float(row["transaction_price"]) if row.get("transaction_price") is not None else None,
        price_currency=None,
        commission=(
            float(row["commission_expected"])
            if row.get("commission_expected") is not None
            else None
        ),
        commission_percent=None,
        deposit_amount=(
            float(row["deposit_amount"])
            if row.get("deposit_amount") is not None
            else None
        ),
        start_date=row["target_closing_date"].isoformat()
        if row.get("target_closing_date")
        else None,
        end_date=row["actual_closing_date"].isoformat()
        if row.get("actual_closing_date")
        else None,
        closing_date=row["actual_closing_date"].isoformat()
        if row.get("actual_closing_date")
        else None,
        source=None,
        notes=row.get("cancellation_reason"),
        created_by=str(row["created_by"]) if row.get("created_by") else None,
        organization_id=str(row["tenant_id"]) if row.get("tenant_id") else None,
        created_at=row["created_at"].isoformat() if row.get("created_at") else None,
        updated_at=row["updated_at"].isoformat() if row.get("updated_at") else None,
    )
