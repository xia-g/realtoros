"""GraphSyncConsumer — синхронизирует CRM-сущности с Knowledge Graph.

Получает IntegrationEvent через Publisher, использует dedup по event_id.
Наследует BaseConsumer — встроенная идемпотентность через ConsumerStateRepository.

Orphan guard (2026-10-14): для deal.created/deal.updated событие применяется
к графу только если сделка существует (exact-PK lookup). Несуществующая
сделка → skip-as-success (событие закрывается без мутации графа, structured
warning); ошибка lookup'а → исключение → retryable-путь BaseConsumer.
deal.deleted и прочие типы событий идут прежним путём (без guard'а).

Backward compatibility: старый graph_sync_handler (DomainEventBus) продолжает
работать параллельно. После подтверждения миграции — удалить.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import Row, select
from sqlalchemy.ext.asyncio import async_sessionmaker
from structlog import get_logger

from backend.core.integration_event import IntegrationEvent
from backend.infrastructure.consumer_base import (
    BaseConsumer,
    ConsumerResult,
)

logger = get_logger(__name__)


class GraphSyncConsumer(BaseConsumer):
    """GraphSync consumer — синхронизирует CRM-сущности с Knowledge Graph.

    Получает IntegrationEvent через Publisher, использует dedup по event_id
    через ConsumerStateRepository (унаследован от BaseConsumer).
    """

    consumer_name = "graph_sync"

    def __init__(self, dsn: str, session_factory: async_sessionmaker):
        super().__init__(consumer_name=self.consumer_name, dsn=dsn)
        self._session_factory = session_factory

    async def _lookup_deal(
        self, deal_id: UUID
    ) -> "tuple[bool, Row[tuple[UUID, UUID | None]] | None]":
        """Exact-PK Deal lookup on a short read-only session.

        Returns (found, row) where row is a 2-tuple (id, organization_id) with
        row.organization_id available (row is None when not found). Raises on
        database errors — caller must not convert that into a skip.

        Uses its own session from the same factory (short transaction, closed
        before any graph mutation). This lookup does NOT commit — pure SELECT.

        Bind note: the PK is compared with the UUID object bound against the
        column's native PG UUID type — PostgreSQL compares natively; sqlite
        test harnesses hex-encode the bind AND ORM-inserted rows identically
        (hex-without-hyphens), so the comparison stays dialect-consistent.
        Raw-DDL fixtures must insert the same canonical form (uuid.hex).
        """
        from backend.models.deal import Deal

        async with self._session_factory() as session:
            result = await session.execute(
                select(Deal.id, Deal.tenant_id).where(Deal.id == deal_id)
            )
            row: Row[tuple[UUID, UUID | None]] | None = result.first()
            return (row is not None, row)

    async def _process(self, event: IntegrationEvent) -> None:
        """Process an integration event by syncing the entity to the graph.

        Extracts entity_type and entity_id from the IntegrationEvent envelope,
        applies the orphan guard for deal.created/deal.updated, and delegates
        to GraphLifecycleService.sync_entity().
        """
        from backend.services.graph_lifecycle_service import GraphLifecycleService

        entity_type = event.aggregate_type
        entity_id = event.aggregate_id
        corr_id = (event.metadata or {}).get("correlation_id", "")
        # Use the event_type prefix as a human-readable title/description
        source_label = event.event_type.split(".")[0]

        logger.info(
            "graph_sync_consumer_start",
            event_id=str(event.event_id),
            event_type=event.event_type,
            aggregate_id=event.aggregate_id,
            correlation_id=corr_id,
        )

        try:
            entity_id_uuid = UUID(str(entity_id))
        except (ValueError, AttributeError):
            entity_id_uuid = entity_id

        # Tenant for the graph write: the deal's own tenant when the guard ran,
        # otherwise the envelope tenant (or the session GUC in sync_entity).
        sync_tenant: UUID | None = None
        if event.payload:
            envelope_tenant = event.payload.get("tenant_id") or event.payload.get(
                "organization_id"
            )
            if envelope_tenant:
                try:
                    sync_tenant = UUID(str(envelope_tenant))
                except (ValueError, AttributeError, TypeError):
                    sync_tenant = None

        # ── Orphan guard (deal.created / deal.updated only) ────────────────
        # Policy (approved 2026-10-14): a SUCCESSFUL exact-PK lookup with zero
        # matching rows means the source deal no longer exists — skip the
        # graph mutation permanently (success return closes the event; the
        # publisher then marks it published). A FAILED lookup (DB/SQL/
        # connectivity error) propagates as an exception → BaseConsumer
        # returns retryable failure → publisher retries, never processed.
        if event.event_type in ("deal.created", "deal.updated") and isinstance(
            entity_id_uuid, UUID
        ):
            # Lookup errors intentionally NOT caught here: an exception from
            # _lookup_deal propagates out of _process → consume() converts it
            # to ConsumerResult(success=False, retryable=True) — no processed
            # mark, publisher retries.
            found, deal_row = await self._lookup_deal(entity_id_uuid)

            if not found:
                # Confirmed orphan: permanent skip, explicit in logs.
                # Deals can be removed only out-of-band today (no DELETE API),
                # so a missing row means the deal never committed or was
                # cleaned up — retrying would dead-letter a permanent state.
                event_org = (event.payload or {}).get("organization_id")
                logger.warning(
                    "orphan_deal_skipped",
                    event_id=str(event.event_id),
                    event_type=event.event_type,
                    aggregate_id=event.aggregate_id,
                    event_organization_id=event_org,
                    reason="deal_not_found",
                    correlation_id=corr_id,
                )
                return

            # Tenant isolation: never mutate the graph across organizations.
            # Both organizations may be None (nullable FK, ondelete=SET NULL):
            # None vs None is not a mismatch; None vs X is ambiguous — warn,
            # proceed (preserves existing semantics; no false mismatch).
            event_org = (event.payload or {}).get("tenant_id") or (
                event.payload or {}
            ).get("organization_id")

            def _norm_org(value) -> str | None:
                """Normalize a tenant/org identifier for comparison.

                Drivers differ in what they hand back (uuid.UUID vs 32-hex str),
                so compare canonical UUID text when possible.
                """
                if value is None:
                    return None
                try:
                    return str(UUID(str(value)))
                except (ValueError, AttributeError, TypeError):
                    return str(value)

            deal_org = _norm_org(deal_row.tenant_id)
            # The deal's own tenant is authoritative; the envelope tenant is the
            # fallback when the projection did not surface it (some harnesses
            # return none for the tenant column).
            sync_tenant = UUID(str(deal_org or event_org)) if (deal_org or event_org) else None
            if (
                event_org is not None
                and deal_org is not None
                and _norm_org(event_org) != deal_org
            ):
                logger.error(
                    "orphan_deal_organization_mismatch",
                    event_id=str(event.event_id),
                    event_type=event.event_type,
                    aggregate_id=event.aggregate_id,
                    event_organization_id=event_org,
                    deal_organization_id=deal_org,
                    reason="organization_mismatch",
                    correlation_id=corr_id,
                )
                # Do not proceed silently across tenants: fail retryable so
                # the event is NOT marked processed/published and an operator
                # can resolve the conflict.
                raise ValueError(
                    f"organization_mismatch: event org={event_org} "
                    f"!= deal org={deal_org} for deal {entity_id_uuid}"
                )

            if event_org is None and deal_org is not None:
                logger.warning(
                    "graph_sync_organization_ambiguous",
                    event_id=str(event.event_id),
                    event_type=event.event_type,
                    aggregate_id=event.aggregate_id,
                    deal_organization_id=deal_org,
                    reason="event_organization_missing",
                    correlation_id=corr_id,
                )
            # event_org set + deal_org None → proceed (FK SET NULL semantics;
            # ambiguity logged above only in the reverse case).

        async with self._session_factory() as session:
            svc = GraphLifecycleService(session=session)
            await svc.sync_entity(
                entity_type=entity_type,
                entity_id=entity_id_uuid,
                title=source_label,
                metadata=event.payload,
                tenant_id=sync_tenant,
            )
            await session.commit()

        logger.info(
            "graph_sync_consumer_completed",
            event_id=str(event.event_id),
            event_type=event.event_type,
            aggregate_id=event.aggregate_id,
            correlation_id=corr_id,
        )
