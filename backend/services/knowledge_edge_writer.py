"""KnowledgeEdgeWriter — единственный создатель рёбер Knowledge Graph (ADR-052).

Правило sole writer:
- Production-поток создаёт рёбра (graph_edges) ТОЛЬКО через этот сервис.
- KnowledgeGraphBuilder (batch rebuild) — только bootstrap/восстановление.
- Ни один другой сервис (Workflow, Deal, SLA, Compliance) не пишет в graph_edges.

Идемпотентность: INSERT ... ON CONFLICT (source_node_id, target_node_id, edge_type)
DO NOTHING — требует UNIQUE index uq_graph_edges_source_target_type (миграция 046).
"""

from __future__ import annotations

from enum import Enum
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from structlog import get_logger

from backend.models.graph_edge import GraphEdge
from backend.models.graph_node import GraphNode

logger = get_logger(__name__)


class EdgeType(str, Enum):
    """Канонический набор типов рёбер Knowledge Graph (ADR-052 §2.2).

    Закреплён CHECK-ограничением ck_graph_edges_edge_type (миграция 046).
    """

    OWNS = "OWNS"                        # client → property
    PARTICIPATES_IN = "PARTICIPATES_IN"  # client → deal
    REFERENCES = "REFERENCES"            # deal → property, document → entity
    GENERATED_FROM = "GENERATED_FROM"    # deal → document
    CONVERTS_TO = "CONVERTS_TO"          # lead → client
    SAME_AS = "SAME_AS"                  # entity ↔ entity (entity.resolved)
    BELONGS_TO = "BELONGS_TO"            # deal/client → organization
    RELATED_TO = "RELATED_TO"            # generic semantic relation
    MENTIONED_IN = "MENTIONED_IN"        # entity → document (extracted)

    def __str__(self) -> str:  # noqa: D105
        return self.value


class KnowledgeEdgeWriter:
    """Единственный создатель рёбер графа.

    Принимает session (SQLAlchemy async). Не коммитит сам — вызывающий код
    (consumer) управляет транзакцией, что позволяет атомарно сочетать
    sync_entity (узлы) + create_edge (ребро) в одной транзакции.
    """

    def __init__(self, session):
        self.session = session

    # ── Основной API ──────────────────────────────────────────────

    async def create_edge(
        self,
        *,
        source_node_id: UUID,
        target_node_id: UUID,
        edge_type: str | EdgeType,
        confidence: float = 1.0,
        metadata: dict | None = None,
    ) -> bool:
        """Создать ребро между существующими узлами. Идемпотентно.

        Returns:
            True, если ребро вставлено; False, если уже существовало
            (ON CONFLICT DO NOTHING) или не вставлено по другой причине.
        """
        stmt = (
            pg_insert(GraphEdge)
            .values(
                source_node_id=source_node_id,
                target_node_id=target_node_id,
                edge_type=str(edge_type),
                confidence=confidence,
                # NOTE: ключ 'meta' (mapped attr), а не 'metadata' — 'metadata'
                # резервируется declarative MetaData и ломает ORM-insert
                meta=metadata,
            )
            .on_conflict_do_nothing(
                index_elements=["source_node_id", "target_node_id", "edge_type"]
            )
        )
        result = await self.session.execute(stmt)
        inserted = (result.rowcount or 0) > 0
        if inserted:
            logger.info(
                "graph_edge_created",
                source_node_id=str(source_node_id),
                target_node_id=str(target_node_id),
                edge_type=str(edge_type),
                confidence=confidence,
            )
        else:
            logger.debug(
                "graph_edge_already_exists",
                source_node_id=str(source_node_id),
                target_node_id=str(target_node_id),
                edge_type=str(edge_type),
            )
        return inserted

    async def create_edge_between_entities(
        self,
        *,
        source_entity_type: str,
        source_entity_id: UUID,
        target_entity_type: str,
        target_entity_id: UUID,
        edge_type: str | EdgeType,
        confidence: float = 1.0,
        metadata: dict | None = None,
    ) -> bool:
        """Создать ребро по CRM-сущностям (source_entity_type + entity_id).

        Находит graph-узлы по (source_entity_type, source_entity_id) с fallback
        на (node_type, entity_id) — покрывает узлы, созданные и
        GraphSyncConsumer, и KnowledgeGraphBuilder (у которого source_* NULL).

        Если хотя бы один узел не найден — warning и пропуск:
        KnowledgeEdgeWriter НЕ создаёт узлы (это GraphLifecycleService).
        """
        source_node = await self._find_node(source_entity_type, source_entity_id)
        target_node = await self._find_node(target_entity_type, target_entity_id)

        if source_node is None or target_node is None:
            logger.warning(
                "graph_edge_target_missing",
                source_entity_type=source_entity_type,
                source_entity_id=str(source_entity_id),
                target_entity_type=target_entity_type,
                target_entity_id=str(target_entity_id),
                edge_type=str(edge_type),
                source_node_found=source_node is not None,
                target_node_found=target_node is not None,
            )
            return False

        return await self.create_edge(
            source_node_id=source_node.id,
            target_node_id=target_node.id,
            edge_type=edge_type,
            confidence=confidence,
            metadata=metadata,
        )

    # ── Обработчики событий (ADR-052 §2.3) ───────────────────────

    async def handle_entity_resolved(
        self,
        payload: dict,
        *,
        default_entity_type: str | None = None,
        default_source_id: str | None = None,
    ) -> bool:
        """Обработать payload события entity.resolved → SAME_AS ребро.

        Контракт payload (ADR-051 ResolutionResult):
            entity_type, status, source_entity_id, target_entity_id,
            confidence, strategy, evidence

        Правила:
        - Нет target_entity_id (статус AMBIGUOUS/CREATED) → пропуск (False).
        - strategy/evidence сохраняются в metadata ребра (аудит решения).
        """
        entity_type = payload.get("entity_type") or default_entity_type
        source_id = payload.get("source_entity_id") or payload.get("source_id") or default_source_id
        target_id = payload.get("target_entity_id") or payload.get("target_id")

        if not entity_type or not source_id or not target_id:
            logger.warning(
                "entity_resolved_incomplete_payload",
                entity_type=entity_type,
                has_source=bool(source_id),
                has_target=bool(target_id),
            )
            return False

        try:
            source_uuid = UUID(str(source_id))
            target_uuid = UUID(str(target_id))
        except (ValueError, AttributeError):
            logger.warning(
                "entity_resolved_invalid_uuid",
                source_id=source_id,
                target_id=target_id,
            )
            return False

        try:
            confidence = float(payload.get("confidence", 1.0))
        except (TypeError, ValueError):
            confidence = 1.0

        metadata = {
            "strategy": payload.get("strategy"),
            "evidence": payload.get("evidence"),
            "resolution_status": payload.get("status"),
        }

        return await self.create_edge_between_entities(
            source_entity_type=entity_type,
            source_entity_id=source_uuid,
            target_entity_type=entity_type,
            target_entity_id=target_uuid,
            edge_type=EdgeType.SAME_AS,
            confidence=confidence,
            metadata=metadata,
        )

    # ── Внутренние хелперы ───────────────────────────────────────

    async def _find_node(self, entity_type: str, entity_id: UUID) -> GraphNode | None:
        """Найти активный graph-узел по source_entity, затем по node_type."""
        result = await self.session.execute(
            select(GraphNode).where(
                GraphNode.source_entity_type == entity_type,
                GraphNode.source_entity_id == entity_id,
                GraphNode.deleted_at.is_(None),
            )
        )
        node = result.scalar_one_or_none()
        if node is not None:
            return node

        # Fallback: узлы KnowledgeGraphBuilder (source_entity_* = NULL)
        result = await self.session.execute(
            select(GraphNode).where(
                GraphNode.node_type == entity_type,
                GraphNode.entity_id == entity_id,
                GraphNode.deleted_at.is_(None),
            )
        )
        return result.scalar_one_or_none()
