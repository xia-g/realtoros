"""DealContextResolutionConsumer — consumes document.ready → resolves deal context.

Consumes document.ready events, resolves Property and Client entities
from document profile data, and updates the Deal aggregate.

Key design points:
  - Extends BaseConsumer — inherits idempotent dedup via ConsumerStateRepository
  - Uses SQLAlchemy async session (consistent with DealService pattern)
  - Delegates resolution to DealContextResolver
  - AMBIGUOUS → ConsumerResult(success=True) — NOT a retry condition
  - All DB operations within a single transaction
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker
from structlog import get_logger

from backend.core.integration_event import IntegrationEvent
from backend.infrastructure.consumer_base import (
    BaseConsumer,
    ConsumerResult,
)
from backend.models.deal import Deal
from backend.services.deal_context_resolution.models import (
    DealResolutionContext,
    ResolutionStatus,
)
from backend.services.deal_context_resolution.resolver import (
    DealContextResolver,
)

logger = get_logger(__name__)


class DealContextResolutionConsumer(BaseConsumer):
    """Consumes document.ready → resolves deal context → updates Deal.

    Responsibilities:
      1. Find the target Deal via document_id from event payload
      2. Resolve Property (cadastral → address → create)
      3. Resolve Clients (INN → name → create)
      4. Create DealParticipant rows (buyer + seller)
      5. Update Deal (property_id)
      6. Log resolution_attempt
      7. Emit deal.updated event (via DomainEventBus)

    Idempotent: re-processing the same event produces identical state.
    AMBIGUOUS is NOT an error — always returns ConsumerResult(success=True).
    """

    consumer_name = "deal_context_resolution"

    def __init__(
        self,
        dsn: str,
        session_factory: async_sessionmaker,
    ) -> None:
        super().__init__(consumer_name=self.consumer_name, dsn=dsn)
        self._session_factory = session_factory

    async def _process(self, event: IntegrationEvent) -> None:
        """Process a document.ready event.

        Args:
            event: IntegrationEvent with payload containing
                   document_id and profile data.
        """
        payload = event.payload
        document_id_str = payload.get("document_id")
        if not document_id_str:
            logger.error(
                "deal_context_resolution_missing_document_id",
                event_id=str(event.event_id),
            )
            return

        document_id = UUID(str(document_id_str))
        profile = payload.get("profile", {})

        logger.info(
            "deal_context_resolution_start",
            document_id=str(document_id),
            correlation_id=(event.metadata or {}).get("correlation_id", ""),
        )

        async with self._session_factory() as session:
            try:
                # 1. Find the target Deal via promoted_deal_id
                deal = await self._find_deal_by_document(
                    session, document_id
                )
                if deal is None:
                    # Already logged in _find_deal_by_document
                    logger.info(
                        "deal_context_resolution_no_deal_found",
                        event_id=str(event.event_id),
                        document_id=str(document_id),
                        correlation_id=(event.metadata or {}).get("correlation_id", ""),
                    )
                    return ConsumerResult(success=True)  # Not an error — no deal yet

                logger.info(
                    "deal_context_resolution_deal_found",
                    deal_id=str(deal.id),
                    correlation_id=(event.metadata or {}).get("correlation_id", ""),
                )

                # 2. Resolve Property, buyer, seller
                resolver = DealContextResolver(session)
                result = await resolver.resolve(deal, profile)

                logger.info(
                    "deal_context_resolution_resolved",
                    event_id=str(event.event_id),
                    deal_id=str(deal.id),
                    correlation_id=(event.metadata or {}).get("correlation_id", ""),
                    property_status=result.property_result.status.value if result.property_result else None,
                    buyer_status=result.buyer_result.status.value if result.buyer_result else None,
                    seller_status=result.seller_result.status.value if result.seller_result else None,
                )

                # 3. Log resolution for audit trail
                await self._log_all_attempts(
                    session=session,
                    event=event,
                    deal=deal,
                    result=result,
                    profile=profile,
                )

                # 4. Apply resolution
                await resolver.apply(deal, result)

                # 4a. Transition deal status per ADR-042 via lifecycle service:
                #     initiated → verification (status)
                #     deal_candidate → document_review (lifecycle_stage)
                from backend.services.deal_lifecycle_service import (
                    DealLifecycleService,
                    DealStatus,
                    DealLifecycleStage,
                )

                lifecycle = DealLifecycleService(session)
                await lifecycle.transition(
                    deal,
                    DealStatus.VERIFICATION,
                    actor="system/dcr",
                    reason="document.ready event resolved",
                )
                await lifecycle.transition_lifecycle(
                    deal,
                    DealLifecycleStage.DOCUMENT_REVIEW,
                    actor="system/dcr",
                )

                # 5. Commit the transaction
                await session.commit()

                # Determine overall status for logging
                all_resolved = all(
                    r.status == ResolutionStatus.RESOLVED
                    for r in [
                        result.property_result,
                        result.buyer_result,
                        result.seller_result,
                    ]
                    if r
                )
                status = "complete" if all_resolved else "partial"
                logger.info(
                    "deal_context_resolution_completed",
                    event_id=str(event.event_id),
                    deal_id=str(deal.id),
                    correlation_id=(event.metadata or {}).get("correlation_id", ""),
                    status=status,
                )

                # Emit deal.accounting_ready for accounting event integration
                await self._emit_accounting_ready(deal, event)
            except Exception:
                await session.rollback()
                raise

    async def _find_deal_by_document(
        self,
        session,
        document_id: UUID,
    ) -> Deal | None:
        """Find the Deal associated with a document.

        Looks up the Deal via document_intake.promoted_deal_id.
        The document_intake table bridges document_id -> promoted_deal_id -> deals.id.
        The promoted_deal_id is set during promote-to-deal flow.

        Returns None if promoted_deal_id is missing (document not yet promoted)
        or if the referenced Deal no longer exists. Both cases are logged as
        warnings — they are not retry errors.
        """
        from sqlalchemy import text

        # Find promoted_deal_id from document_intake
        row = await session.execute(
            text(
                "SELECT promoted_deal_id FROM document_intake "
                "WHERE document_id = :doc_id",
            ),
            {"doc_id": str(document_id)},
        )
        promoted_deal_id: UUID | None = row.scalar_one_or_none()

        # If promoted_deal_id is NULL — document hasn't been promoted yet
        if promoted_deal_id is None:
            logger.warning(
                "deal_context_resolution_no_promoted_deal_id",
                document_id=str(document_id),
                message="No promoted_deal_id found for document. Skipping Deal Context Resolution.",
            )
            return None

        # Load the Deal by promoted_deal_id
        deal = await session.get(Deal, promoted_deal_id)
        if deal is None:
            logger.warning(
                "deal_context_resolution_deal_not_found",
                document_id=str(document_id),
                promoted_deal_id=str(promoted_deal_id),
                message="Deal referenced by promoted_deal_id not found in database.",
            )
        return deal

    async def _log_all_attempts(
        self,
        session,
        event: IntegrationEvent,
        deal: Deal,
        result: DealResolutionContext,
        profile: dict,
    ) -> None:
        """Log all resolution attempts for audit trail."""
        from backend.services.deal_context_resolution.application_service import (
            DealApplicationService,
        )

        app_service = DealApplicationService(session)
        document_id_str = event.payload.get("document_id", "")
        document_id = (
            UUID(str(document_id_str)) if document_id_str else deal.id
        )

        # Log property resolution
        if result.property_result:
            await app_service.create_resolution_attempt(
                event_id=event.event_id,
                document_id=document_id,
                deal_id=deal.id,
                resolver_type="property",
                resolution_status=result.property_result.status.value,
                confidence=result.property_result.confidence,
                resolved_entity_id=result.property_result.entity_id,
                evidence={"evidence": result.property_result.evidence},
                candidate_ids=[str(c) for c in result.property_result.candidate_ids],
                document_payload_snapshot=profile,
            )

        # Log buyer resolution
        if result.buyer_result:
            await app_service.create_resolution_attempt(
                event_id=event.event_id,
                document_id=document_id,
                deal_id=deal.id,
                resolver_type="buyer",
                resolution_status=result.buyer_result.status.value,
                confidence=result.buyer_result.confidence,
                resolved_entity_id=result.buyer_result.entity_id,
                evidence={"evidence": result.buyer_result.evidence},
                candidate_ids=[str(c) for c in result.buyer_result.candidate_ids],
                document_payload_snapshot=profile,
            )

        # Log seller resolution
        if result.seller_result:
            await app_service.create_resolution_attempt(
                event_id=event.event_id,
                document_id=document_id,
                deal_id=deal.id,
                resolver_type="seller",
                resolution_status=result.seller_result.status.value,
                confidence=result.seller_result.confidence,
                resolved_entity_id=result.seller_result.entity_id,
                evidence={"evidence": result.seller_result.evidence},
                candidate_ids=[str(c) for c in result.seller_result.candidate_ids],
                document_payload_snapshot=profile,
            )

    async def _emit_accounting_ready(
        self,
        deal: Deal,
        event: IntegrationEvent,
    ) -> None:
        """Emit deal.accounting_ready event for accounting event integration.

        Writes directly to event_outbox via EventAdapter → OutboxRepository.enqueue()
        (same pattern as _emit_document_ready in promote_to_deal.py).
        DomainEventBus is NOT used here because no handler bridges
        deal.accounting_ready to the outbox.

        Args:
            deal: The resolved Deal with price/commission/deposit data.
            event: The original document.ready IntegrationEvent (provides correlation_id).
        """
        from backend.config import settings
        from backend.core.domain_events import (
            DomainEvent,
            EVENT_DEAL_ACCOUNTING_READY,
        )
        from backend.core.integration_event import EventAdapter
        from backend.repositories.outbox_repository import OutboxRepository

        payload = {
            "deal_id": str(deal.id),
            "price": float(deal.price),
            "price_currency": deal.price_currency,
            "commission": float(deal.commission or 0),
            "deposit_amount": float(deal.deposit_amount or 0),
            "original_event_id": str(event.event_id),
            "original_event_type": event.event_type,
        }

        domain_event = DomainEvent(
            event_type=EVENT_DEAL_ACCOUNTING_READY,
            entity_type="Deal",
            entity_id=deal.id,
            correlation_id=str(event.event_id),
            payload=payload,
        )

        integration_event = EventAdapter.to_integration(
            domain_event,
            aggregate_type="Deal",
            metadata={
                "producer": "dcr-consumer",
                "correlation_id": str(event.event_id),
            },
        )

        outbox_repo = OutboxRepository(settings.DATABASE_SYNC_URL)
        outbox_repo.enqueue(integration_event)
        logger.info(
            "deal_accounting_ready_enqueued",
            deal_id=str(deal.id),
            accounting_event_id=str(integration_event.event_id),
            original_event_id=str(event.event_id),
            correlation_id=str(event.event_id),
        )
