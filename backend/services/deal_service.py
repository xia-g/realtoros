"""Deal service — lifecycle management, participants, and status machine.

Transactional status mutations are delegated to DealLifecycleService (ADR-020/ADR-042).
"""

from __future__ import annotations

import json
from uuid import UUID

from backend.core.domain_events import (
    EVENT_DEAL_CREATED,
    EVENT_DEAL_UPDATED,
    DomainEvent,
)
from backend.core.exceptions import InvalidTransitionError, NotFoundError, TransitionBlocked, ValidationError
from backend.core.integration_event import EventAdapter
from backend.core.logging import get_logger
from backend.models.deal import Deal
from backend.models.deal_participant import DealParticipant
from backend.repositories import DealRepository
from backend.services.compliance_service import ComplianceService
from backend.services.deal_lifecycle_service import DealLifecycleService, DealStatus

logger = get_logger("app")


class DealService:
    def __init__(self, session, deal_repository: DealRepository | None = None):
        self.session = session
        self.repo = deal_repository or DealRepository(session)
        compliance = ComplianceService(session)
        self._lifecycle = DealLifecycleService(session, compliance_service=compliance)

    # ── Transactional-outbox emission (mirrors DealLifecycleService) ────────

    async def _emit_deal_event(
        self,
        *,
        event_type: str,
        deal: Deal,
        extra_payload: dict | None = None,
    ) -> None:
        """Enqueue a deal lifecycle event into event_outbox on the SAME session.

        Contract identical to DealLifecycleService._emit_status_changed_event:
        DomainEvent → EventAdapter.to_integration → raw SQL INSERT into the
        canonical Transactional Outbox (outbox.outbox_events, status='PENDING'),
        committed atomically with the deal mutation by the caller's transaction.
        The GraphSyncConsumer (wired in backend/main.py for deal.created/updated/
        deleted) upserts the corresponding Knowledge Graph node from these events.
        """
        from sqlalchemy import text

        payload = {
            "deal_id": str(deal.id),
            "tenant_id": str(deal.tenant_id),
            "organization_id": str(deal.tenant_id),
            "deal_number": deal.deal_number,
            "status": getattr(deal, "status", None),
            "deal_stage": deal.deal_stage,
            "property_id": str(deal.property_id) if deal.property_id else None,
        }
        if extra_payload:
            payload.update(extra_payload)

        domain_event = DomainEvent(
            event_type=event_type,
            entity_type="Deal",
            entity_id=deal.id if isinstance(deal.id, UUID) else UUID(str(deal.id)),
            payload=payload,
        )

        integration_event = EventAdapter.to_integration(
            domain_event,
            aggregate_type="Deal",
            metadata={"producer": "deal-service"},
        )

        aggregate_id = str(integration_event.aggregate_id)
        seq = await self.session.scalar(
            text(
                """
                INSERT INTO outbox.aggregate_sequences (aggregate_id, last_seq, updated_at)
                VALUES (:aggregate_id, 1, clock_timestamp())
                ON CONFLICT (aggregate_id)
                DO UPDATE SET last_seq = outbox.aggregate_sequences.last_seq + 1,
                              updated_at = clock_timestamp()
                RETURNING last_seq
                """
            ),
            {"aggregate_id": aggregate_id},
        )

        await self.session.execute(
            text(
                """
                INSERT INTO outbox.outbox_events (
                    event_id, occurred_at, tenant_id, aggregate_type, aggregate_id,
                    aggregate_seq, event_type, event_version, event_payload,
                    causation_id, correlation_id, status, attempts, next_attempt_at
                ) VALUES (
                    :event_id, clock_timestamp(), :tenant_id, :aggregate_type,
                    :aggregate_id, :aggregate_seq, :event_type, :event_version,
                    :event_payload, :causation_id, :correlation_id, 'PENDING', 0,
                    clock_timestamp()
                )
                ON CONFLICT (event_id, occurred_at) DO NOTHING
                """
            ),
            {
                "event_id": str(integration_event.event_id),
                "tenant_id": str(deal.tenant_id),
                "aggregate_type": integration_event.aggregate_type,
                "aggregate_id": aggregate_id,
                "aggregate_seq": seq or 1,
                "event_type": integration_event.event_type,
                "event_version": getattr(integration_event, "event_version", 1) or 1,
                "event_payload": json.dumps(payload, default=str),
                "causation_id": None,
                "correlation_id": str(domain_event.correlation_id)
                if domain_event.correlation_id
                else None,
            },
        )

        logger.debug(
            "deal_lifecycle_event_enqueued",
            event_type=event_type,
            deal_id=str(deal.id),
            event_id=str(integration_event.event_id),
            correlation_id=domain_event.correlation_id,
        )

    # ── CRUD ────────────────────────────────────────────────────────────────

    async def create_deal(
        self,
        *,
        property_id: UUID | None = None,
        deal_type: str = "buy",
        status: str = DealStatus.INITIATED,
        created_by: UUID | None = None,
        participants: list[UUID] | None = None,
        **extra,
    ) -> Deal:
        if not participants:
            raise ValidationError(message="At least one participant is required")

        deal = await self.repo.create(
            property_id=property_id,
            deal_type=deal_type,
            status=status,
            created_by=created_by,
            **extra,
        )

        # Add participants
        for client_id in participants:
            participant = DealParticipant(
                deal_id=deal.id,
                client_id=client_id,
                role="buyer" if deal_type in ("buy", "rent_long") else "seller",
            )
            self.session.add(participant)

        await self.session.flush()

        await self._emit_deal_event(
            event_type=EVENT_DEAL_CREATED,
            deal=deal,
            extra_payload={"participant_count": len(participants)},
        )

        logger.info(
            "deal_created",
            deal_id=str(deal.id),
            deal_type=deal_type,
            participants=len(participants),
        )
        return deal

    async def change_status(
        self,
        deal_id: UUID,
        new_status: str,
        actor: str = "api",
        reason: str = "",
    ) -> Deal:
        """Transition a deal to a new status via the lifecycle state machine.

        Delegates to DealLifecycleService.transition() for validation and execution.
        Supports both ADR-042 statuses and legacy status names (mapped transparently).
        """
        deal = await self.repo.get(deal_id)
        if deal is None:
            raise NotFoundError(message=f"Deal {deal_id} not found")

        # Map legacy statuses to ADR-042 for backward compatibility
        new_status = _map_legacy_status(new_status)

        if new_status == deal.status:
            return deal

        try:
            await self._lifecycle.transition(
                deal,
                new_status,
                actor=actor,
                reason=reason or f"Status changed to {new_status}",
            )
        except InvalidTransitionError:
            raise ValidationError(
                message=f"Cannot transition deal from {deal.status} to {new_status}",
                details={"current": deal.status, "target": new_status},
            )
        except TransitionBlocked as exc:
            raise ValidationError(
                message=f"Compliance gate blocked transition: {'; '.join(exc.details.get('reasons', []))}",
                details=exc.details,
            )

        await self.session.flush()
        logger.info(
            "deal_status_changed",
            deal_id=str(deal_id),
            to_status=new_status,
        )
        return deal

    async def attach_property(self, deal_id: UUID, property_id: UUID) -> Deal:
        deal = await self.repo.update(deal_id, property_id=property_id)
        if deal is None:
            raise NotFoundError(message=f"Deal {deal_id} not found")
        await self._emit_deal_event(
            event_type=EVENT_DEAL_UPDATED,
            deal=deal,
            extra_payload={"property_id": str(property_id)},
        )
        logger.info("deal_property_attached", deal_id=str(deal_id), property_id=str(property_id))
        return deal

    async def add_participant(self, deal_id: UUID, client_id: UUID, role: str = "buyer") -> DealParticipant:
        deal = await self.repo.get(deal_id)
        if deal is None:
            raise NotFoundError(message=f"Deal {deal_id} not found")
        participant = DealParticipant(deal_id=deal_id, client_id=client_id, role=role)
        self.session.add(participant)
        await self.session.flush()
        await self._emit_deal_event(
            event_type=EVENT_DEAL_UPDATED,
            deal=deal,
            extra_payload={"participant_added": str(client_id), "role": role},
        )
        return participant

    async def remove_participant(self, deal_id: UUID, client_id: UUID) -> None:
        from sqlalchemy import select
        stmt = select(DealParticipant).where(
            DealParticipant.deal_id == deal_id,
            DealParticipant.client_id == client_id,
        )
        result = await self.session.execute(stmt)
        participant = result.scalar_one_or_none()
        if participant is None:
            raise NotFoundError(
                message=f"Client {client_id} is not a participant in deal {deal_id}"
            )
        await self.session.delete(participant)
        await self.session.flush()
        await self._emit_deal_event(
            event_type=EVENT_DEAL_UPDATED,
            deal=await self.repo.get(deal_id),
            extra_payload={"participant_removed": str(client_id)},
        )

    async def close_deal(self, deal_id: UUID) -> Deal:
        return await self.change_status(deal_id, DealStatus.COMPLETED, actor="api")

    async def cancel_deal(self, deal_id: UUID) -> Deal:
        return await self.change_status(deal_id, DealStatus.CANCELLED, actor="api")


# ═══════════════════════════════════════════════════════════════════
# Legacy status mapping — backward compatibility bridge
# ═══════════════════════════════════════════════════════════════════

_LEGACY_STATUS_MAP: dict[str, str] = {
    "negotiation": DealStatus.INITIATED,
    "offer_made": DealStatus.VERIFICATION,
    "under_review": DealStatus.VERIFICATION,
    "approved": DealStatus.CLOSING,
    "closed": DealStatus.COMPLETED,
}


def _map_legacy_status(status: str) -> str:
    """Map legacy status names to ADR-042 DealStatus values.

    No-op if the status is already an ADR-042 value.
    """
    # Already ADR-042 (StrEnum value check)
    if status in {e.value for e in DealStatus}:
        return status
    # Legacy status mapping
    mapped = _LEGACY_STATUS_MAP.get(status)
    if mapped is not None:
        logger.info(
            "legacy_status_mapped",
            legacy=status,
            adr042=mapped,
        )
        return mapped
    return status
