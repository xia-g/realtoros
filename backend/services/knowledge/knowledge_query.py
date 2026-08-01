"""KnowledgeQueryService — стабильный consumable query API поверх живого графа (Program C Wave D).

D1. Entity detail:
- get_entity(entity_id, entity_type) — сущность с confidence (max инцидентных рёбер)
  и provenance (strategy/source_event/source_document_id из metadata рёбер).

D2. Search:
- search(q, entity_type, min_confidence, organization_ids, date_from, date_to,
        limit, offset, sort) — поиск по graph_nodes (title ILIKE + фильтры),
  пагинация в формате B4: {items, total, limit, offset}.

D3. Explain:
- explain(source, target, max_depth) — почему связаны: кратчайший путь + confidence
  и provenance каждого ребра пути. Схема ответа: path, edges[], nodes[].

Правила (Freeze v2 / ADR-052):
- Сервис ТОЛЬКО читает (read-only, Q5). Никаких записей в graph_nodes/graph_edges.
- KnowledgeEdgeWriter остаётся единственным writer'ом рёбер.
- Результаты — immutable dataclasses (Q8).
- Visibility: organization_id в meta узла (multi-tenant boundary, ADR-005/B2).
  При активном org-scope видны только узлы с meta.organization_id из scope.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from uuid import UUID

from sqlalchemy import func, or_, select
from structlog import get_logger

from backend.models.graph_node import GraphNode
from backend.models.graph_edge import GraphEdge
from backend.services.knowledge.graph_traversal import GraphTraversalService

logger = get_logger(__name__)

SEARCH_SORTS = {"relevance", "created_at", "title"}
DEFAULT_CONFIDENCE = 1.0


# ── Immutable result contracts (Q8) ─────────────────────────────


@dataclass(frozen=True)
class EdgeProvenance:
    """Provenance одного ребра (D1/D3)."""

    edge_type: str
    confidence: float
    strategy: str | None = None
    source_event: str | None = None
    source_document_id: str | None = None
    evidence: dict | None = None


@dataclass(frozen=True)
class EntityDetail:
    """Сущность с confidence и provenance (D1)."""

    node_id: UUID
    entity_type: str
    entity_id: UUID
    title: str
    confidence: float
    provenance: tuple[EdgeProvenance, ...] = field(default_factory=tuple)
    created_at: datetime | None = None

    @property
    def edge_count(self) -> int:
        return len(self.provenance)


@dataclass(frozen=True)
class SearchHit:
    """Один результат поиска по графу (D2)."""

    node_id: UUID
    entity_type: str
    entity_id: UUID
    title: str
    confidence: float
    created_at: datetime | None = None


@dataclass(frozen=True)
class SearchPage:
    """Пагинированный результат поиска — формат B4 (items/total/limit/offset)."""

    items: tuple[SearchHit, ...] = field(default_factory=tuple)
    total: int = 0
    limit: int = 20
    offset: int = 0


@dataclass(frozen=True)
class ExplainEdge:
    """Ребро пути explain с confidence и provenance (D3)."""

    source_node_id: UUID
    target_node_id: UUID
    edge_type: str
    confidence: float
    strategy: str | None = None
    source_event: str | None = None
    source_document_id: str | None = None
    evidence: dict | None = None

    @property
    def provenance(self) -> dict:
        return {
            "strategy": self.strategy,
            "source_event": self.source_event,
            "source_document_id": (
                str(self.source_document_id) if self.source_document_id else None
            ),
            "evidence": self.evidence,
        }


@dataclass(frozen=True)
class ExplainNode:
    """Узел пути explain (D3)."""

    node_id: UUID
    entity_type: str
    entity_id: UUID
    title: str


@dataclass(frozen=True)
class ExplainResult:
    """Почему связаны: path + edges[] + nodes[] (D3).

    path — node_ids/entity_ids/edge_types/length (как GraphPath из C3);
    edges — рёбра пути с confidence и provenance;
    nodes — узлы пути с титулами;
    overall_confidence — слабейшее звено (min confidence рёбер пути).
    """

    source: UUID
    target: UUID
    path: tuple  # (node_ids, entity_ids, edge_types) — сериализуемый tuple
    length: int
    edges: tuple[ExplainEdge, ...] = field(default_factory=tuple)
    nodes: tuple[ExplainNode, ...] = field(default_factory=tuple)
    overall_confidence: float = DEFAULT_CONFIDENCE


# ── Сервис ──────────────────────────────────────────────────────


class KnowledgeQueryService:
    """Read-only query layer поверх живого графа (Program C Wave D)."""

    def __init__(self, session):
        self.session = session
        self._traversal = GraphTraversalService(session)

    # ── D1. Entity detail ────────────────────────────────────────

    async def get_entity(
        self,
        entity_id: UUID,
        *,
        entity_type: str | None = None,
        organization_ids: set[UUID] | None = None,
    ) -> EntityDetail | None:
        """Сущность с confidence и provenance.

        confidence = max(confidence инцидентных рёбер); 1.0 для изолированного узла.
        provenance = по одному EdgeProvenance на инцидентное ребро
        (strategy/source_event/source_document_id из edge.meta).
        None, если узел не найден или не виден в org-scope.
        """
        node = await self._find_node(entity_id, entity_type, organization_ids)
        if node is None:
            logger.warning("knowledge_query_entity_not_found", entity_id=str(entity_id))
            return None

        edges = await self._incident_edges(node.id)
        if not edges:
            return EntityDetail(
                node_id=node.id,
                entity_type=node.node_type,
                entity_id=node.entity_id,
                title=node.title,
                confidence=DEFAULT_CONFIDENCE,
                created_at=node.created_at,
            )

        provenance = tuple(
            EdgeProvenance(
                edge_type=e.edge_type,
                confidence=e.confidence,
                strategy=self._meta_get(e, "strategy"),
                source_event=self._meta_get(e, "source_event"),
                source_document_id=self._meta_get(e, "source_document_id"),
                evidence=self._meta_get_dict(e, "evidence"),
            )
            for e in sorted(edges, key=lambda x: (-x.confidence, str(x.id)))
        )
        return EntityDetail(
            node_id=node.id,
            entity_type=node.node_type,
            entity_id=node.entity_id,
            title=node.title,
            confidence=max(e.confidence for e in edges),
            provenance=provenance,
            created_at=node.created_at,
        )

    # ── D2. Search ───────────────────────────────────────────────

    async def search(
        self,
        query: str,
        *,
        entity_type: str | None = None,
        min_confidence: float | None = None,
        organization_ids: set[UUID] | None = None,
        date_from: date | None = None,
        date_to: date | None = None,
        limit: int = 20,
        offset: int = 0,
        sort: str = "relevance",
    ) -> SearchPage:
        """Поиск по графу (graph_nodes) с фильтрами и пагинацией.

        Фильтры:
        - entity_type — node_type узла
        - min_confidence — EXISTS-подзапрос: у узла есть инцидентное ребро
          с confidence >= min_confidence
        - organization_ids — meta->>'organization_id' IN scope (JSONB)
        - date_from/date_to — created_at диапазон
        Сортировка: relevance (префикс title первым, затем created_at DESC),
        created_at (DESC), title (ASC). Детерминированный порядок — + node id.
        """
        filters = [GraphNode.deleted_at.is_(None)]
        if query:
            filters.append(GraphNode.title.ilike(f"%{query}%"))
        if entity_type:
            filters.append(GraphNode.node_type == entity_type)
        if organization_ids:
            filters.append(self._org_jsonb_filter(organization_ids))
        if date_from is not None:
            filters.append(GraphNode.created_at >= date_from)
        if date_to is not None:
            filters.append(GraphNode.created_at <= date_to)
        if min_confidence is not None:
            filters.append(self._has_edge_confidence(min_confidence))

        total = await self._count(filters)
        nodes = await self._search_page(filters, limit, offset, query, sort)
        confidences = await self._confidences_for([n.id for n in nodes])

        items = tuple(
            SearchHit(
                node_id=n.id,
                entity_type=n.node_type,
                entity_id=n.entity_id,
                title=n.title,
                confidence=confidences.get(n.id, DEFAULT_CONFIDENCE),
                created_at=n.created_at,
            )
            for n in nodes
        )
        return SearchPage(items=items, total=total, limit=limit, offset=offset)

    # ── D3. Explain ──────────────────────────────────────────────

    async def explain(
        self,
        source: UUID,
        target: UUID,
        *,
        max_depth: int = 6,
        source_type: str | None = None,
        target_type: str | None = None,
        organization_ids: set[UUID] | None = None,
    ) -> ExplainResult | None:
        """Почему связаны source и target.

        Использует C3 GraphTraversalService.paths (BFS, кратчайшие пути) с
        org-scope. Берёт первый (кратчайший) путь, подтягивает рёбра пути
        (confidence + provenance из metadata) и узлы пути. overall_confidence =
        min(confidence рёбер пути) — слабейшее звено. None, если хотя бы одна
        сущность не найдена или пути нет.
        """
        source_node = await self._find_node(source, source_type, organization_ids)
        target_node = await self._find_node(target, target_type, organization_ids)
        if source_node is None or target_node is None:
            logger.warning(
                "knowledge_query_explain_node_missing",
                source=str(source),
                target=str(target),
            )
            return None

        paths = await self._traversal.paths(
            source,
            target,
            max_depth,
            source_type=source_type,
            target_type=target_type,
            organization_ids=organization_ids,
        )
        if not paths:
            logger.info(
                "knowledge_query_explain_no_path",
                source=str(source),
                target=str(target),
                max_depth=max_depth,
            )
            return None

        path = paths[0]  # кратчайший путь (C3 сортирует по length → node_ids)
        node_ids = list(path.node_ids)

        # Все рёбра инцидентные узлам пути — один запрос, матчинг в Python
        incident = await self._edges_among(node_ids)
        edges = self._match_path_edges(path.edge_types, node_ids, incident)
        nodes = await self._nodes_for(node_ids)

        return ExplainResult(
            source=source,
            target=target,
            path=(tuple(str(n) for n in path.node_ids),
                  tuple(str(e) for e in path.entity_ids),
                  tuple(path.edge_types)),
            length=path.length,
            edges=edges,
            nodes=tuple(
                ExplainNode(
                    node_id=n.id,
                    entity_type=n.node_type,
                    entity_id=n.entity_id,
                    title=n.title,
                )
                for n in nodes
            ),
            overall_confidence=(
                min(e.confidence for e in edges) if edges else DEFAULT_CONFIDENCE
            ),
        )

    # ── Внутренние хелперы ──────────────────────────────────────

    async def _find_node(
        self,
        entity_id: UUID,
        entity_type: str | None,
        organization_ids: set[UUID] | None,
    ) -> GraphNode | None:
        """Найти активный узел по entity_id (с уточнением типа) + org-visible."""
        if entity_type:
            result = await self.session.execute(
                select(GraphNode).where(
                    GraphNode.source_entity_type == entity_type,
                    GraphNode.source_entity_id == entity_id,
                    GraphNode.deleted_at.is_(None),
                )
            )
            node = result.scalar_one_or_none()
            if node is not None:
                return node if self._org_visible(node, organization_ids) else None

            result = await self.session.execute(
                select(GraphNode).where(
                    GraphNode.node_type == entity_type,
                    GraphNode.entity_id == entity_id,
                    GraphNode.deleted_at.is_(None),
                )
            )
            node = result.scalar_one_or_none()
            if node is not None:
                return node if self._org_visible(node, organization_ids) else None
            return None

        result = await self.session.execute(
            select(GraphNode).where(
                or_(
                    GraphNode.source_entity_id == entity_id,
                    GraphNode.entity_id == entity_id,
                ),
                GraphNode.deleted_at.is_(None),
            )
        )
        for node in result.scalars().all():
            if self._org_visible(node, organization_ids):
                return node
        return None

    async def _incident_edges(self, node_id: UUID) -> list[GraphEdge]:
        result = await self.session.execute(
            select(GraphEdge).where(
                or_(
                    GraphEdge.source_node_id == node_id,
                    GraphEdge.target_node_id == node_id,
                ),
                GraphEdge.deleted_at.is_(None),
            )
        )
        return list(result.scalars().all())

    async def _edges_among(self, node_ids: list[UUID]) -> list[GraphEdge]:
        """Все активные рёбра, инцидентные хотя бы одному узлу из node_ids."""
        result = await self.session.execute(
            select(GraphEdge).where(
                or_(
                    GraphEdge.source_node_id.in_(node_ids),
                    GraphEdge.target_node_id.in_(node_ids),
                ),
                GraphEdge.deleted_at.is_(None),
            )
        )
        return list(result.scalars().all())

    async def _nodes_for(self, node_ids: list[UUID]) -> list[GraphNode]:
        result = await self.session.execute(
            select(GraphNode).where(
                GraphNode.id.in_(node_ids),
                GraphNode.deleted_at.is_(None),
            )
        )
        return list(result.scalars().all())

    async def _count(self, filters: list) -> int:
        result = await self.session.execute(
            select(func.count(GraphNode.id)).where(*filters)
        )
        return int(result.scalar() or 0)

    async def _search_page(
        self,
        filters: list,
        limit: int,
        offset: int,
        query: str,
        sort: str,
    ) -> list[GraphNode]:
        stmt = select(GraphNode).where(*filters)
        if sort == "title":
            stmt = stmt.order_by(GraphNode.title.asc(), GraphNode.id)
        elif sort == "created_at":
            stmt = stmt.order_by(GraphNode.created_at.desc(), GraphNode.id)
        else:  # relevance — префикс title первым, затем свежесть
            if query:
                stmt = stmt.order_by(
                    GraphNode.title.ilike(f"{query}%").desc(),
                    GraphNode.created_at.desc(),
                    GraphNode.id,
                )
            else:
                stmt = stmt.order_by(GraphNode.created_at.desc(), GraphNode.id)
        stmt = stmt.limit(limit).offset(offset)
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def _confidences_for(self, node_ids: list[UUID]) -> dict[UUID, float]:
        """max confidence инцидентных рёбер на узел (1 запрос на страницу)."""
        if not node_ids:
            return {}
        result = await self.session.execute(
            select(
                GraphEdge.source_node_id,
                GraphEdge.target_node_id,
                GraphEdge.confidence,
            ).where(
                or_(
                    GraphEdge.source_node_id.in_(node_ids),
                    GraphEdge.target_node_id.in_(node_ids),
                ),
                GraphEdge.deleted_at.is_(None),
            )
        )
        confidences: dict[UUID, float] = {}
        for src, tgt, conf in result.all():
            if src in node_ids:
                confidences[src] = max(confidences.get(src, 0.0), conf)
            if tgt in node_ids:
                confidences[tgt] = max(confidences.get(tgt, 0.0), conf)
        return confidences

    @staticmethod
    def _match_path_edges(
        edge_types: tuple[str, ...],
        node_ids: list[UUID],
        incident: list[GraphEdge],
    ) -> tuple[ExplainEdge, ...]:
        """Сопоставить рёбра пути: для каждого шага (a→b, тип) найти ребро."""
        by_key: dict[tuple[UUID, UUID, str], GraphEdge] = {}
        for e in incident:
            by_key[(e.source_node_id, e.target_node_id, e.edge_type)] = e
            by_key[(e.target_node_id, e.source_node_id, e.edge_type)] = e

        edges: list[ExplainEdge] = []
        for i, edge_type in enumerate(edge_types):
            a, b = node_ids[i], node_ids[i + 1]
            edge = by_key.get((a, b, edge_type))
            if edge is None:
                continue
            edges.append(
                ExplainEdge(
                    source_node_id=edge.source_node_id,
                    target_node_id=edge.target_node_id,
                    edge_type=edge.edge_type,
                    confidence=edge.confidence,
                    strategy=edge.meta.get("strategy") if edge.meta else None,
                    source_event=(
                        edge.meta.get("source_event") if edge.meta else None
                    ),
                    source_document_id=(
                        edge.meta.get("source_document_id") if edge.meta else None
                    ),
                    evidence=edge.meta.get("evidence") if edge.meta else None,
                )
            )
        return tuple(edges)

    # ── Visibility (multi-tenant boundary, ADR-005 / B2) ─────────

    @staticmethod
    def _org_visible(node: GraphNode, organization_ids: set[UUID] | None) -> bool:
        """Узел виден, если org-scope не задан или meta.organization_id ∈ scope.

        Узлы без organization_id в meta не видны при активном scope —
        строгая граница, исключает cross-org leak (ADR-005).
        """
        if not organization_ids:
            return True
        meta = getattr(node, "meta", None) or {}
        raw = meta.get("organization_id")
        if raw is None:
            return False
        try:
            return UUID(str(raw)) in organization_ids
        except (ValueError, TypeError):
            return False

    @staticmethod
    def _org_jsonb_filter(organization_ids: set[UUID]):
        """SQL-фильтр meta->>'organization_id' IN scope (JSONB, PostgreSQL)."""
        return GraphNode.meta["organization_id"].astext.in_(
            [str(o) for o in sorted(organization_ids, key=str)]
        )

    @staticmethod
    def _has_edge_confidence(min_confidence: float):
        """EXISTS: у узла есть инцидентное активное ребро с confidence >= X."""
        return (
            select(GraphEdge.id)
            .where(
                or_(
                    GraphEdge.source_node_id == GraphNode.id,
                    GraphEdge.target_node_id == GraphNode.id,
                ),
                GraphEdge.deleted_at.is_(None),
                GraphEdge.confidence >= min_confidence,
            )
            .exists()
        )

    @staticmethod
    def _meta_get(edge: GraphEdge, key: str):
        if not edge.meta:
            return None
        value = edge.meta.get(key)
        if value is not None and key == "source_document_id":
            return str(value)
        return value

    @staticmethod
    def _meta_get_dict(edge: GraphEdge, key: str) -> dict | None:
        if not edge.meta:
            return None
        value = edge.meta.get(key)
        return value if isinstance(value, dict) else None
