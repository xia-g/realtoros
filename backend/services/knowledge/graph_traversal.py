"""GraphTraversalService — traversal по живому Knowledge Graph (Program C Wave C).

C3. Graph traversal services:
- neighbors(entity_id, depth)          — соседние сущности (1..N hop)
- paths(source, target, max_depth)     — поиск путей (BFS, кратчайшие)
- impact_analysis(entity_id, depth)    — что затронет изменение сущности
- dependency_traversal(entity_id)      — зависимые сущности (обратные рёбра)

Правила (Freeze v2):
- Сервис ТОЛЬКО читает (read-only). Q5: query never mutates Domain.
- Q11: сервис знает графовую семантику (neighbors/paths), а не алгоритмы.
- Идемпотентность/детерминизм: результат зависит только от состояния графа.
- Cycle protection: visited set по graph_node.id (H3 fix — entity_id и
  graph_node.id — разные пространства UUID).

Терминология:
- entity_id — CRM-сущность (client/property/deal/document/organization id).
- graph node — внутренний узел graph_nodes (UUID).
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from uuid import UUID

from sqlalchemy import or_, select
from structlog import get_logger

from backend.models.graph_node import GraphNode
from backend.models.graph_edge import GraphEdge

logger = get_logger(__name__)

MAX_TRAVERSAL_DEPTH = 6
MAX_PATHS = 10


@dataclass(frozen=True)
class GraphNeighbor:
    """Соседняя сущность (C3 neighbors)."""

    node_id: UUID
    entity_type: str
    entity_id: UUID
    title: str
    edge_type: str
    direction: str  # "outgoing" | "incoming"
    confidence: float
    depth: int


@dataclass(frozen=True)
class GraphPath:
    """Найденный путь между двумя сущностями (C3 paths)."""

    node_ids: tuple[UUID, ...]  # graph node ids: source → ... → target
    entity_ids: tuple[UUID, ...]  # entity ids вдоль пути
    edge_types: tuple[str, ...]  # типы рёбер между шагами
    length: int  # количество рёбер


@dataclass(frozen=True)
class ImpactAnalysis:
    """Результат impact_analysis: что затронет изменение сущности (C3).

    change_root — сама изменяемая сущность;
    affected_nodes — все узлы, достижимые из root (включая root);
    affected_edges — все рёбра внутри затронутого подграфа;
    max_depth — глубина анализа.
    """

    change_root: GraphNeighbor
    affected_nodes: tuple[dict, ...] = field(default_factory=tuple)
    affected_edges: tuple[dict, ...] = field(default_factory=tuple)
    max_depth: int = 1

    @property
    def node_count(self) -> int:
        return len(self.affected_nodes)

    @property
    def edge_count(self) -> int:
        return len(self.affected_edges)


@dataclass(frozen=True)
class DependencyResult:
    """Результат dependency_traversal: зависимые сущности (C3).

    Зависимые = сущности, у которых есть ребро В сторону entity_id
    (incoming edges): изменение entity_id влияет на них.
    """

    entity_id: UUID
    dependents: tuple[GraphNeighbor, ...] = field(default_factory=tuple)
    max_depth: int = 1

    @property
    def count(self) -> int:
        return len(self.dependents)


class GraphTraversalService:
    """Traversal по graph_nodes/graph_edges. Read-only."""

    def __init__(self, session):
        self.session = session

    # ── C3a. neighbors ─────────────────────────────────────────

    async def neighbors(
        self,
        entity_id: UUID,
        depth: int = 1,
        *,
        entity_type: str | None = None,
        edge_types: set[str] | None = None,
        organization_ids: set[UUID] | None = None,
    ) -> list[GraphNeighbor]:
        """Соседние сущности на глубину `depth` (BFS, cycle-safe).

        entity_id — CRM entity id (или graph node id, если совпадает).
        entity_type — уточнение типа (для неоднозначных entity_id).
        edge_types — фильтр типов рёбер (например {"SAME_AS"}).
        organization_ids — multi-tenant scope (Wave D): при активном scope
        видны только узлы с meta.organization_id из набора (ADR-005).
        """
        if depth < 1:
            return []
        depth = min(depth, MAX_TRAVERSAL_DEPTH)

        root_node = await self._find_node(entity_id, entity_type, organization_ids)
        if root_node is None:
            logger.warning("graph_traversal_node_not_found", entity_id=str(entity_id))
            return []

        visited: set[UUID] = {root_node.id}
        queue: deque[tuple[GraphNode, int]] = deque([(root_node, 0)])
        neighbors: list[GraphNeighbor] = []

        while queue:
            node, node_depth = queue.popleft()
            if node_depth >= depth:
                continue

            edges = await self._get_edges(node.id)
            for edge in edges:
                if edge_types and edge.edge_type not in edge_types:
                    continue
                if edge.source_node_id == node.id:
                    neighbor_id, direction = edge.target_node_id, "outgoing"
                else:
                    neighbor_id, direction = edge.source_node_id, "incoming"

                if neighbor_id in visited:
                    continue
                visited.add(neighbor_id)

                neighbor_node = await self._get_node_by_id(
                    neighbor_id, organization_ids=organization_ids
                )
                if neighbor_node is None:
                    continue

                neighbors.append(
                    GraphNeighbor(
                        node_id=neighbor_node.id,
                        entity_type=neighbor_node.node_type,
                        entity_id=neighbor_node.entity_id,
                        title=neighbor_node.title,
                        edge_type=edge.edge_type,
                        direction=direction,
                        confidence=edge.confidence,
                        depth=node_depth + 1,
                    )
                )
                queue.append((neighbor_node, node_depth + 1))

        # Детерминированный порядок: depth → node_id
        neighbors.sort(key=lambda n: (n.depth, str(n.node_id)))
        return neighbors

    # ── C3b. paths ──────────────────────────────────────────────

    async def paths(
        self,
        source: UUID,
        target: UUID,
        max_depth: int = MAX_TRAVERSAL_DEPTH,
        *,
        source_type: str | None = None,
        target_type: str | None = None,
        organization_ids: set[UUID] | None = None,
    ) -> list[GraphPath]:
        """Кратчайшие пути между двумя сущностями (BFS, cycle-safe).

        Возвращает до MAX_PATHS путей минимальной длины. Пути строятся
        от source к target по направлению рёбер (и в обратную сторону —
        рёбра ненаправленные в смысле достижимости).

        organization_ids — multi-tenant scope (Wave D): узлы вне scope
        невидимы и исключаются из путей (ADR-005).
        """
        if max_depth < 1:
            return []
        max_depth = min(max_depth, MAX_TRAVERSAL_DEPTH)

        source_node = await self._find_node(source, source_type, organization_ids)
        target_node = await self._find_node(target, target_type, organization_ids)
        if source_node is None or target_node is None:
            return []
        if source_node.id == target_node.id:
            return [
                GraphPath(
                    node_ids=(source_node.id,),
                    entity_ids=(source_node.entity_id,),
                    edge_types=(),
                    length=0,
                )
            ]

        # BFS: храним (node_id, path_so_far, edge_types_so_far)
        visited: set[UUID] = {source_node.id}
        queue: deque[tuple[GraphNode, tuple[UUID, ...], tuple[str, ...]]] = deque(
            [(source_node, (source_node.id,), ())]
        )
        found: list[GraphPath] = []
        shortest: int | None = None

        while queue and (shortest is None or len(found) < MAX_PATHS):
            node, node_path, edge_path = queue.popleft()
            if shortest is not None and len(node_path) - 1 >= shortest:
                continue

            edges = await self._get_edges(node.id)
            for edge in edges:
                if edge.source_node_id == node.id:
                    next_id = edge.target_node_id
                else:
                    next_id = edge.source_node_id

                if next_id in visited and next_id != target_node.id:
                    continue
                visited.add(next_id)

                next_node = await self._get_node_by_id(
                    next_id, organization_ids=organization_ids
                )
                if next_node is None:
                    continue

                new_path = node_path + (next_node.id,)
                new_edges = edge_path + (edge.edge_type,)

                if next_node.id == target_node.id:
                    if shortest is None:
                        shortest = len(new_edges)
                    found.append(
                        GraphPath(
                            node_ids=new_path,
                            entity_ids=tuple(
                                n.entity_id for n in (await self._nodes_for_path(new_path))
                            ),
                            edge_types=new_edges,
                            length=len(new_edges),
                        )
                    )
                    continue

                if len(new_edges) < max_depth:
                    queue.append((next_node, new_path, new_edges))

        # Детерминированный порядок: длина → node_ids
        found.sort(key=lambda p: (p.length, [str(n) for n in p.node_ids]))
        return found[:MAX_PATHS]

    # ── C3c. impact_analysis ───────────────────────────────────

    async def impact_analysis(
        self,
        entity_id: UUID,
        depth: int = 2,
        *,
        entity_type: str | None = None,
        organization_ids: set[UUID] | None = None,
    ) -> ImpactAnalysis | None:
        """Что затронет изменение сущности.

        Возвращает достижимый подграф (все узлы + все рёбра внутри него).
        None, если сущность не найдена в графе.

        organization_ids — multi-tenant scope (Wave D, ADR-005).
        """
        if depth < 1:
            return None
        depth = min(depth, MAX_TRAVERSAL_DEPTH)

        root_node = await self._find_node(entity_id, entity_type, organization_ids)
        if root_node is None:
            logger.warning("graph_impact_node_not_found", entity_id=str(entity_id))
            return None

        visited: set[UUID] = {root_node.id}
        queue: deque[tuple[GraphNode, int]] = deque([(root_node, 0)])
        nodes: dict[UUID, dict] = {}
        edges: list[dict] = []
        seen_edges: set[tuple[UUID, UUID, str]] = set()

        nodes[root_node.id] = self._node_dict(root_node, depth=0)

        while queue:
            node, node_depth = queue.popleft()
            if node_depth >= depth:
                continue

            node_edges = await self._get_edges(node.id)
            for edge in node_edges:
                key = (edge.source_node_id, edge.target_node_id, edge.edge_type)
                if key in seen_edges:
                    continue
                seen_edges.add(key)
                edges.append(
                    {
                        "source": str(edge.source_node_id),
                        "target": str(edge.target_node_id),
                        "edge_type": edge.edge_type,
                        "confidence": edge.confidence,
                    }
                )

                if edge.source_node_id == node.id:
                    next_id = edge.target_node_id
                else:
                    next_id = edge.source_node_id

                if next_id in visited:
                    continue
                visited.add(next_id)

                next_node = await self._get_node_by_id(
                    next_id, organization_ids=organization_ids
                )
                if next_node is None:
                    continue
                nodes[next_node.id] = self._node_dict(next_node, depth=node_depth + 1)
                queue.append((next_node, node_depth + 1))

        return ImpactAnalysis(
            change_root=GraphNeighbor(
                node_id=root_node.id,
                entity_type=root_node.node_type,
                entity_id=root_node.entity_id,
                title=root_node.title,
                edge_type="",
                direction="self",
                confidence=1.0,
                depth=0,
            ),
            affected_nodes=tuple(
                nodes[k] for k in sorted(nodes, key=lambda k: str(k))
            ),
            affected_edges=tuple(edges),
            max_depth=depth,
        )

    # ── C3d. dependency_traversal ──────────────────────────────

    async def dependency_traversal(
        self,
        entity_id: UUID,
        depth: int = 2,
        *,
        entity_type: str | None = None,
        organization_ids: set[UUID] | None = None,
    ) -> DependencyResult:
        """Зависимые сущности: incoming-рёбра (кто ссылается на entity_id).

        Изменение entity_id влияет на зависимые сущности (документы →
        сделки → участники). Обходит incoming-рёбра рекурсивно.

        organization_ids — multi-tenant scope (Wave D, ADR-005).
        """
        if depth < 1:
            return DependencyResult(entity_id=entity_id)
        depth = min(depth, MAX_TRAVERSAL_DEPTH)

        root_node = await self._find_node(entity_id, entity_type, organization_ids)
        if root_node is None:
            return DependencyResult(entity_id=entity_id)

        visited: set[UUID] = {root_node.id}
        queue: deque[tuple[GraphNode, int]] = deque([(root_node, 0)])
        dependents: list[GraphNeighbor] = []

        while queue:
            node, node_depth = queue.popleft()
            if node_depth >= depth:
                continue

            incoming = await self._get_incoming_edges(node.id)
            for edge in incoming:
                if edge.source_node_id in visited:
                    continue
                visited.add(edge.source_node_id)

                dep_node = await self._get_node_by_id(
                    edge.source_node_id, organization_ids=organization_ids
                )
                if dep_node is None:
                    continue

                dependents.append(
                    GraphNeighbor(
                        node_id=dep_node.id,
                        entity_type=dep_node.node_type,
                        entity_id=dep_node.entity_id,
                        title=dep_node.title,
                        edge_type=edge.edge_type,
                        direction="incoming",
                        confidence=edge.confidence,
                        depth=node_depth + 1,
                    )
                )
                queue.append((dep_node, node_depth + 1))

        dependents.sort(key=lambda n: (n.depth, str(n.node_id)))
        return DependencyResult(
            entity_id=entity_id,
            dependents=tuple(dependents),
            max_depth=depth,
        )

    # ── Внутренние хелперы ─────────────────────────────────────

    async def _find_node(
        self,
        entity_id: UUID,
        entity_type: str | None,
        organization_ids: set[UUID] | None = None,
    ) -> GraphNode | None:
        """Найти graph-узел по entity_id (с уточнением по типу при наличии).

        Сначала ищет по source_entity (GraphSyncConsumer узлы), затем по
        node_type+entity_id (KnowledgeGraphBuilder узлы). Если entity_type
        не указан — первый активный узел с таким entity_id.

        organization_ids — multi-tenant scope (Wave D): узел виден, только
        если meta.organization_id ∈ scope (ADR-005); узлы без organization_id
        в meta при активном scope невидимы.
        """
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

        # Без типа: попробовать оба ключа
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

    async def _get_node_by_id(
        self,
        node_id: UUID,
        organization_ids: set[UUID] | None = None,
    ) -> GraphNode | None:
        result = await self.session.execute(
            select(GraphNode).where(GraphNode.id == node_id, GraphNode.deleted_at.is_(None))
        )
        node = result.scalar_one_or_none()
        if node is None:
            return None
        return node if self._org_visible(node, organization_ids) else None

    @staticmethod
    def _org_visible(node: GraphNode, organization_ids: set[UUID] | None) -> bool:
        """Узел виден, если org-scope не задан или meta.organization_id ∈ scope."""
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

    async def _get_edges(self, node_id: UUID) -> list[GraphEdge]:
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

    async def _get_incoming_edges(self, node_id: UUID) -> list[GraphEdge]:
        result = await self.session.execute(
            select(GraphEdge).where(
                GraphEdge.target_node_id == node_id,
                GraphEdge.deleted_at.is_(None),
            )
        )
        return list(result.scalars().all())

    async def _nodes_for_path(self, node_ids: tuple[UUID, ...]) -> list[GraphNode]:
        nodes: list[GraphNode] = []
        for nid in node_ids:
            node = await self._get_node_by_id(nid)
            if node is not None:
                nodes.append(node)
        return nodes

    @staticmethod
    def _node_dict(node: GraphNode, depth: int) -> dict:
        return {
            "id": str(node.id),
            "entity_type": node.node_type,
            "entity_id": str(node.entity_id),
            "title": node.title,
            "depth": depth,
        }
