"""EntityResolvedConsumer — entity.resolved → SAME_AS ребро (ADR-052).

Получает IntegrationEvent через Publisher, использует dedup по event_id
(унаследован от BaseConsumer через ConsumerStateRepository).

Поток (ADR-052 §2.3):
1. Извлечь entity_type, source_entity_id, target_entity_id
   (payload → fallback на aggregate_type/aggregate_id)
2. Обеспечить существование узлов: GraphLifecycleService.sync_entity()
   для source и target (идемпотентный upsert) — завершает real-time граф
3. KnowledgeEdgeWriter.create_edge_between_entities(...) → SAME_AS
4. commit

GraphSyncConsumer + KnowledgeEdgeWriter = полный real-time граф:
- узлы: GraphSyncConsumer / KnowledgeRuntimeConsumer (существующие)
- рёбра: EntityResolvedConsumer → KnowledgeEdgeWriter (новый)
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

logger = get_logger(__name__)


class EntityResolvedConsumer(BaseConsumer):
    """Consumer события entity.resolved — создаёт SAME_AS ребро в графе."""

    consumer_name = "entity_resolved"

    def __init__(self, dsn: str, session_factory: async_sessionmaker):
        super().__init__(consumer_name=self.consumer_name, dsn=dsn)
        self._session_factory = session_factory

    async def _process(self, event: IntegrationEvent) -> None:
        """Обработать entity.resolved: sync узлов + создать SAME_AS ребро."""
        from backend.services.graph_lifecycle_service import GraphLifecycleService
        from backend.services.knowledge_edge_writer import KnowledgeEdgeWriter

        payload = event.payload or {}
        corr_id = (event.metadata or {}).get("correlation_id", "")

        # 1. Извлечь контекст: payload → fallback на envelope
        entity_type = payload.get("entity_type") or (event.aggregate_type or "").lower()
        tenant_id = payload.get("tenant_id") or payload.get("organization_id")
        source_id = (
            payload.get("source_entity_id")
            or payload.get("source_id")
            or event.aggregate_id
        )
        target_id = payload.get("target_entity_id") or payload.get("target_id")

        if not entity_type or not source_id or not target_id:
            logger.warning(
                "entity_resolved_consumer_skip_incomplete",
                event_id=str(event.event_id),
                event_type=event.event_type,
                entity_type=entity_type,
                has_source=bool(source_id),
                has_target=bool(target_id),
            )
            return

        logger.info(
            "entity_resolved_consumer_start",
            event_id=str(event.event_id),
            entity_type=entity_type,
            source_id=str(source_id),
            target_id=str(target_id),
            correlation_id=corr_id,
        )

        try:
            source_uuid = UUID(str(source_id))
            target_uuid = UUID(str(target_id))
        except (ValueError, AttributeError):
            logger.warning(
                "entity_resolved_consumer_invalid_uuid",
                event_id=str(event.event_id),
                source_id=source_id,
                target_id=target_id,
            )
            return

        async with self._session_factory() as session:
            # 2. Обеспечить узлы (идемпотентный upsert) — тот же путь, что GraphSyncConsumer
            lifecycle = GraphLifecycleService(session=session)
            await lifecycle.sync_entity(
                entity_type=entity_type,
                entity_id=source_uuid,
                title=payload.get("source_title") or entity_type,
                metadata=payload.get("source_metadata"),
                tenant_id=tenant_id,
            )
            await lifecycle.sync_entity(
                entity_type=entity_type,
                entity_id=target_uuid,
                title=payload.get("target_title") or entity_type,
                metadata=payload.get("target_metadata"),
                tenant_id=tenant_id,
            )

            # 3. Создать SAME_AS ребро через единственного writer рёбер
            writer = KnowledgeEdgeWriter(session=session)
            created = await writer.handle_entity_resolved(
                payload,
                default_entity_type=entity_type,
                default_source_id=str(source_uuid),
            )
            await session.commit()

        logger.info(
            "entity_resolved_consumer_completed",
            event_id=str(event.event_id),
            entity_type=entity_type,
            source_id=str(source_uuid),
            target_id=str(target_uuid),
            edge_type="SAME_AS",
            edge_created=created,
            correlation_id=corr_id,
        )
