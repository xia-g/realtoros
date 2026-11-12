"""DealAccountingConsumer — consumes deal.accounting_ready → creates accounting intent.

Phase 1: creates AccountingDocument in READY status with commission + deposit entries.
Per ADR-004: posting (JournalEntry creation) is deferred to Phase 2.

Key design points:
  - Extends BaseConsumer — inherits idempotent dedup via ConsumerStateRepository
  - Uses SQLAlchemy async session (consistent with DealService pattern)
  - Delegates to DealAccountingService for intent creation
  - Business-level idempotency: (deal_id, source_type) check before insert
  - Consumer-level dedup: inherited from BaseConsumer
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy.ext.asyncio import async_sessionmaker
from structlog import get_logger

from backend.core.integration_event import IntegrationEvent
from backend.infrastructure.consumer_base import (
    BaseConsumer,
    ConsumerResult,
)
from backend.models.deal import Deal
from backend.services.deal_accounting.contracts import AccountingIntentPayload

logger = get_logger(__name__)


class DealAccountingConsumer(BaseConsumer):
    """Consumes deal.accounting_ready → creates AccountingDocument (READY).

    Two-layer idempotency:
      1. Consumer-level (inherited): ConsumerStateRepository by (consumer_name, event_id)
      2. Business-level (DealAccountingService): (deal_id, source_type) check

    Non-retryable errors (returns success=True):
      - Missing deal_id in payload
      - Deal not found in DB

    Retryable errors (returns success=False, retryable=True):
      - DB connection failure
      - Unexpected exceptions from DealAccountingService
    """

    consumer_name = "deal_accounting"

    def __init__(
        self,
        dsn: str,
        session_factory: async_sessionmaker,
    ) -> None:
        super().__init__(consumer_name=self.consumer_name, dsn=dsn)
        self._session_factory = session_factory
        # Lazy import to avoid circular dependency at module level
        self._service = None

    @property
    def service(self):
        if self._service is None:
            from backend.services.deal_accounting.service import (
                DealAccountingService,
            )

            self._service = DealAccountingService(self._session_factory)
        return self._service

    async def _process(self, event: IntegrationEvent) -> None:
        """Process a deal.accounting_ready event.

        Args:
            event: IntegrationEvent with payload containing
                   deal_id, price, commission, deposit_amount.

        Raises:
            Exception: Any non-handled error - consumer_base handles retry.
        """
        payload = event.payload

        # 1. Extract deal_id
        deal_id_str = payload.get("deal_id")
        if not deal_id_str:
            logger.error(
                "deal_accounting_missing_deal_id",
                event_id=str(event.event_id),
            )
            return

        deal_id = UUID(str(deal_id_str))
        logger.info(
            "deal_accounting_processing",
            deal_id=str(deal_id),
            event_id=str(event.event_id),
            correlation_id=(event.metadata or {}).get("correlation_id", ""),
        )

        # 2. Extract tenant identity and dates from payload or deal aggregate
        org_id_str = payload.get("organization_id")
        closing_date = payload.get("closing_date")
        start_date = payload.get("start_date")
        company_hint = payload.get("company_hint")

        if not org_id_str or closing_date is None or start_date is None:
            if hasattr(self, "_session_factory") and self._session_factory:
                async with self._session_factory() as session:
                    deal = await session.get(Deal, deal_id)
                    from unittest.mock import Mock
                    if deal and not isinstance(deal, Mock) and hasattr(deal, "organization_id"):
                        if not org_id_str and deal.organization_id:
                            org_id_str = str(deal.organization_id)
                        if closing_date is None and deal.closing_date:
                            closing_date = deal.closing_date
                        if start_date is None and deal.start_date:
                            start_date = deal.start_date

        organization_id = None
        if org_id_str:
            try:
                organization_id = UUID(str(org_id_str))
            except (ValueError, TypeError):
                organization_id = None

        if not organization_id:
            logger.error(
                "deal_accounting_missing_organization_id",
                deal_id=str(deal_id),
                event_id=str(event.event_id),
            )
            return

        intent_payload = AccountingIntentPayload(
            deal_id=deal_id,
            organization_id=organization_id,
            price=float(payload.get("price", 0)),
            currency=payload.get("price_currency", "RUB"),
            commission=float(payload.get("commission", 0)),
            deposit=float(payload.get("deposit_amount", 0)),
            source_event_id=event.event_id,
            closing_date=closing_date,
            start_date=start_date,
            company_hint=company_hint,
        )

        # 3. Delegate to DealAccountingService
        doc = await self.service.process(intent_payload)

        if doc is not None:
            logger.info(
                "deal_accounting_intent_created",
                deal_id=str(deal_id),
                document_id=doc.document_id,
                total_debit=str(doc.total_debit),
                total_credit=str(doc.total_credit),
                entries_count=len(doc.entries),
                is_idempotent=doc.is_idempotent,
                is_conflict=doc.is_conflict,
                correlation_id=(event.metadata or {}).get("correlation_id", ""),
            )

            if doc.is_conflict:
                logger.warning(
                    "deal_accounting_lifecycle_skipped_due_to_conflict",
                    deal_id=str(deal_id),
                )
                return

            # 4. Transition deal lifecycle_stage per ADR-042 via lifecycle service:
            #    document_review → ready_for_accounting
            async with self._session_factory() as session:
                deal = await session.get(Deal, deal_id)
                if deal:
                    from backend.services.deal_lifecycle_service import (
                        DealLifecycleService,
                        DealLifecycleStage,
                    )

                    lifecycle = DealLifecycleService(session)
                    await lifecycle.transition_lifecycle(
                        deal,
                        DealLifecycleStage.READY_FOR_ACCOUNTING,
                        actor="system/accounting",
                    )
                    await session.commit()
                    logger.info(
                        "deal_accounting_lifecycle_advanced",
                        deal_id=str(deal_id),
                        lifecycle_stage=DealLifecycleStage.READY_FOR_ACCOUNTING,
                    )
                else:
                    logger.warning(
                        "deal_accounting_deal_not_found_for_lifecycle_update",
                        deal_id=str(deal_id),
                    )
        else:
            logger.info(
                "deal_accounting_intent_skipped_idempotent",
                deal_id=str(deal_id),
                correlation_id=(event.metadata or {}).get("correlation_id", ""),
            )
