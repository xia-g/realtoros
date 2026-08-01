"""Tests for GraphTraversalService — Program C Wave C (C3).

Covers:
- neighbors: BFS по глубине, направление (outgoing/incoming), depth-сортировка
- neighbors: depth < 1 / узел не найден → []
- neighbors: фильтр edge_types, cycle protection (visited)
- paths: кратчайший путь (BFS), source == target, узел не найден → []
- impact_analysis: достижимый подграф (узлы + рёбра)
- dependency_traversal: incoming-рёбра (зависимые сущности)
- read-only: сервис только читает (invariant Q5) — ни одного INSERT/UPDATE

Mock session pattern: session.execute — AsyncMock с side_effect,
по одному результату на вызов (как test_knowledge_edge_writer.py).
"""
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from backend.services.knowledge.graph_traversal import (
    GraphTraversalService,
    GraphNeighbor,
    GraphPath,
    ImpactAnalysis,
    DependencyResult,
    MAX_TRAVERSAL_DEPTH,
)


@pytest.fixture
def mock_session():
    return AsyncMock()


@pytest.fixture
def svc(mock_session):
    return GraphTraversalService(mock_session)


def _node(node_id, node_type="client", entity_id=None, title=""):
    node = MagicMock()
    node.id = node_id
    node.node_type = node_type
    node.entity_id = entity_id or node_id
    node.title = title or f"node-{str(node_id)[:6]}"
    node.source_entity_type = node_type
    node.source_entity_id = entity_id or node_id
    node.deleted_at = None
    return node


def _edge(edge_id, source_id, target_id, edge_type="REFERENCES", confidence=1.0):
    edge = MagicMock()
    edge.id = edge_id
    edge.source_node_id = source_id
    edge.target_node_id = target_id
    edge.edge_type = edge_type
    edge.confidence = confidence
    edge.deleted_at = None
    return edge


def _result(*scalars, one=None):
    """Mock результата session.execute(): scalars().all() / .first() / scalar_one_or_none()."""
    result = MagicMock()
    scalars_mock = MagicMock()
    scalars_mock.all.return_value = list(scalars)
    scalars_mock.first.return_value = scalars[0] if scalars else None
    result.scalars.return_value = scalars_mock
    result.scalar_one_or_none.return_value = one
    return result


# ── neighbors ──────────────────────────────────────────────────

class TestNeighbors:
    @pytest.mark.asyncio
    async def test_one_hop_neighbors(self, svc):
        """Глубина 1: прямые соседи с направлением и типом ребра."""
        root, n2, n3 = uuid4(), uuid4(), uuid4()
        root_node = _node(root, node_type="deal", title="Сделка")
        n2_node = _node(n2, node_type="client", title="Клиент 1")
        n3_node = _node(n3, node_type="property", title="Объект 1")
        e1 = _edge(uuid4(), root, n2, edge_type="PARTICIPATES_IN", confidence=0.95)
        e2 = _edge(uuid4(), root, n3, edge_type="REFERENCES", confidence=0.9)

        # _find_node → scalars().first(); _get_edges → scalars().all();
        # _get_node_by_id → scalar_one_or_none()
        svc.session.execute = AsyncMock(
            side_effect=[
                _result(root_node),      # find root
                _result(e1, e2),         # edges of root
                _result(one=n2_node),    # node n2
                _result(one=n3_node),    # node n3
                _result(),               # edges of n2 (depth reached)
                _result(),               # edges of n3 (depth reached)
            ]
        )

        neighbors = await svc.neighbors(root)

        assert len(neighbors) == 2
        by_id = {n.entity_id: n for n in neighbors}
        assert by_id[n2].edge_type == "PARTICIPATES_IN"
        assert by_id[n2].direction == "outgoing"
        assert by_id[n2].depth == 1
        assert by_id[n3].edge_type == "REFERENCES"
        assert by_id[n3].depth == 1
        # Детерминированная сортировка по depth → node_id
        assert neighbors == sorted(neighbors, key=lambda n: (n.depth, str(n.node_id)))

    @pytest.mark.asyncio
    async def test_depth_two_traversal(self, svc):
        """Глубина 2: цепочка root → n2 → n3."""
        root, n2, n3 = uuid4(), uuid4(), uuid4()
        root_node = _node(root)
        n2_node = _node(n2, node_type="deal")
        n3_node = _node(n3, node_type="document")
        e1 = _edge(uuid4(), root, n2, edge_type="GENERATED_FROM")
        e2 = _edge(uuid4(), n2, n3, edge_type="MENTIONED_IN")

        svc.session.execute = AsyncMock(
            side_effect=[
                _result(root_node),   # find root
                _result(e1),          # edges root
                _result(one=n2_node), # node n2
                _result(e2),          # edges n2 (depth 1 < 2)
                _result(one=n3_node), # node n3
                _result(),            # edges n3 (depth 2 reached)
            ]
        )

        neighbors = await svc.neighbors(root, depth=2)

        depths = {n.entity_id: n.depth for n in neighbors}
        assert depths[n2] == 1
        assert depths[n3] == 2
        assert len(neighbors) == 2

    @pytest.mark.asyncio
    async def test_cycle_protection(self, svc):
        """Цикл root → n2 → root: n2 посещается один раз."""
        root, n2 = uuid4(), uuid4()
        root_node = _node(root)
        n2_node = _node(n2, node_type="deal")
        e1 = _edge(uuid4(), root, n2)
        e2 = _edge(uuid4(), n2, root)  # обратное ребро — цикл

        svc.session.execute = AsyncMock(
            side_effect=[
                _result(root_node),   # find root
                _result(e1),          # edges root
                _result(one=n2_node), # node n2
                _result(e2),          # edges n2
                _result(),            # edges n2 → root уже в visited
            ]
        )

        neighbors = await svc.neighbors(root, depth=2)

        assert len(neighbors) == 1
        assert neighbors[0].entity_id == n2

    @pytest.mark.asyncio
    async def test_incoming_edge_direction(self, svc):
        """Ребро target→root даёт direction=incoming."""
        root, src = uuid4(), uuid4()
        root_node = _node(root)
        src_node = _node(src, node_type="document")
        e = _edge(uuid4(), src, root, edge_type="REFERENCES")

        svc.session.execute = AsyncMock(
            side_effect=[
                _result(root_node),   # find root
                _result(e),           # edges root (root — target ребра)
                _result(one=src_node),
                _result(),
            ]
        )

        neighbors = await svc.neighbors(root)

        assert len(neighbors) == 1
        assert neighbors[0].direction == "incoming"
        assert neighbors[0].entity_id == src

    @pytest.mark.asyncio
    async def test_edge_types_filter(self, svc):
        """Фильтр edge_types оставляет только нужные рёбра."""
        root, n2, n3 = uuid4(), uuid4(), uuid4()
        root_node = _node(root)
        n2_node = _node(n2, node_type="client")
        n3_node = _node(n3, node_type="deal")
        e1 = _edge(uuid4(), root, n2, edge_type="SAME_AS")
        e2 = _edge(uuid4(), root, n3, edge_type="REFERENCES")

        svc.session.execute = AsyncMock(
            side_effect=[
                _result(root_node),
                _result(e1, e2),
                _result(one=n2_node),
                _result(one=n3_node),
                _result(),
                _result(),
            ]
        )

        neighbors = await svc.neighbors(root, edge_types={"SAME_AS"})

        assert len(neighbors) == 1
        assert neighbors[0].entity_id == n2

    @pytest.mark.asyncio
    async def test_depth_less_than_one(self, svc):
        assert await svc.neighbors(uuid4(), depth=0) == []
        svc.session.execute.assert_not_called()

    @pytest.mark.asyncio
    async def test_node_not_found(self, svc):
        svc.session.execute = AsyncMock(return_value=_result())
        assert await svc.neighbors(uuid4()) == []


# ── paths ──────────────────────────────────────────────────────

class TestPaths:
    @pytest.mark.asyncio
    async def test_shortest_path(self, svc):
        """Путь source → mid → target (2 ребра)."""
        s, m, t = uuid4(), uuid4(), uuid4()
        s_node = _node(s, node_type="client", title="Исток")
        m_node = _node(m, node_type="deal", title="Мост")
        t_node = _node(t, node_type="document", title="Цель")
        e1 = _edge(uuid4(), s, m, edge_type="PARTICIPATES_IN")
        e2 = _edge(uuid4(), m, t, edge_type="GENERATED_FROM")

        svc.session.execute = AsyncMock(
            side_effect=[
                _result(s_node),   # find source
                _result(t_node),   # find target
                _result(e1),       # edges s
                _result(one=m_node),  # node m
                _result(e2),       # edges m
                _result(one=t_node),  # node t (target hit)
                _result(one=s_node),  # nodes_for_path: s
                _result(one=m_node),  # nodes_for_path: m
                _result(one=t_node),  # nodes_for_path: t
            ]
        )

        paths = await svc.paths(s, t)

        assert len(paths) == 1
        p = paths[0]
        assert p.length == 2
        assert p.node_ids == (s, m, t)
        assert p.edge_types == ("PARTICIPATES_IN", "GENERATED_FROM")
        assert p.entity_ids == (s, m, t)
        assert isinstance(p, GraphPath)

    @pytest.mark.asyncio
    async def test_source_equals_target(self, svc):
        """source == target → путь длины 0 без запросов рёбер."""
        s = uuid4()
        s_node = _node(s)
        svc.session.execute = AsyncMock(
            side_effect=[_result(s_node), _result(s_node)]
        )
        paths = await svc.paths(s, s)
        assert len(paths) == 1
        assert paths[0].length == 0
        assert paths[0].node_ids == (s,)
        assert len(svc.session.execute.call_args_list) == 2

    @pytest.mark.asyncio
    async def test_missing_node_returns_empty(self, svc):
        """Нет исходного или целевого узла → []."""
        svc.session.execute = AsyncMock(
            side_effect=[_result(), _result(_node(uuid4()))]
        )
        assert await svc.paths(uuid4(), uuid4()) == []

    @pytest.mark.asyncio
    async def test_no_path_returns_empty(self, svc):
        """Нет связи между узлами → []."""
        s, t = uuid4(), uuid4()
        s_node, t_node = _node(s), _node(t)
        svc.session.execute = AsyncMock(
            side_effect=[
                _result(s_node),  # find source
                _result(t_node),  # find target
                _result(),        # edges s — пусто
            ]
        )
        assert await svc.paths(s, t) == []

    @pytest.mark.asyncio
    async def test_max_depth_respected(self, svc):
        """Путь длиннее max_depth не возвращается."""
        s, m, t = uuid4(), uuid4(), uuid4()
        s_node, m_node, t_node = _node(s), _node(m), _node(t)
        e1 = _edge(uuid4(), s, m)
        e2 = _edge(uuid4(), m, t)

        svc.session.execute = AsyncMock(
            side_effect=[
                _result(s_node),  # find source
                _result(t_node),  # find target
                _result(e1),      # edges s
                _result(one=m_node),
                _result(e2),      # edges m — но len(new_edges)=2 >= max_depth=1
            ]
        )

        paths = await svc.paths(s, t, max_depth=1)
        assert paths == []


# ── impact_analysis ────────────────────────────────────────────

class TestImpactAnalysis:
    @pytest.mark.asyncio
    async def test_impact_subgraph(self, svc):
        """Изменение сущности затрагивает достижимый подграф."""
        root, n2, n3 = uuid4(), uuid4(), uuid4()
        root_node = _node(root, node_type="deal", title="Сделка")
        n2_node = _node(n2, node_type="client")
        n3_node = _node(n3, node_type="document")
        e1 = _edge(uuid4(), root, n2, edge_type="PARTICIPATES_IN")
        e2 = _edge(uuid4(), root, n3, edge_type="GENERATED_FROM")

        svc.session.execute = AsyncMock(
            side_effect=[
                _result(root_node),   # find root
                _result(e1, e2),      # edges root
                _result(one=n2_node),
                _result(one=n3_node),
            ]
        )

        impact = await svc.impact_analysis(root, depth=1)

        assert isinstance(impact, ImpactAnalysis)
        assert impact is not None
        assert impact.change_root.entity_id == root
        assert impact.change_root.direction == "self"
        assert impact.node_count == 3
        assert impact.edge_count == 2
        assert impact.max_depth == 1
        entity_types = {n["entity_type"] for n in impact.affected_nodes}
        assert entity_types == {"deal", "client", "document"}

    @pytest.mark.asyncio
    async def test_node_not_found_returns_none(self, svc):
        svc.session.execute = AsyncMock(return_value=_result())
        assert await svc.impact_analysis(uuid4()) is None

    @pytest.mark.asyncio
    async def test_depth_less_than_one(self, svc):
        assert await svc.impact_analysis(uuid4(), depth=0) is None
        svc.session.execute.assert_not_called()


# ── dependency_traversal ───────────────────────────────────────

class TestDependencyTraversal:
    @pytest.mark.asyncio
    async def test_incoming_dependents(self, svc):
        """Зависимые = сущности с ребром В сторону entity (incoming)."""
        target, dep1, dep2 = uuid4(), uuid4(), uuid4()
        target_node = _node(target, node_type="deal")
        dep1_node = _node(dep1, node_type="document")
        dep2_node = _node(dep2, node_type="client")
        e1 = _edge(uuid4(), dep1, target, edge_type="GENERATED_FROM")
        e2 = _edge(uuid4(), dep2, target, edge_type="PARTICIPATES_IN")

        svc.session.execute = AsyncMock(
            side_effect=[
                _result(target_node),  # find root
                _result(e1, e2),       # incoming edges
                _result(one=dep1_node),
                _result(one=dep2_node),
            ]
        )

        result = await svc.dependency_traversal(target, depth=1)

        assert isinstance(result, DependencyResult)
        assert result.entity_id == target
        assert result.count == 2
        by_id = {d.entity_id: d for d in result.dependents}
        assert by_id[dep1].direction == "incoming"
        assert by_id[dep1].edge_type == "GENERATED_FROM"
        assert by_id[dep2].edge_type == "PARTICIPATES_IN"

    @pytest.mark.asyncio
    async def test_node_not_found(self, svc):
        svc.session.execute = AsyncMock(return_value=_result())
        result = await svc.dependency_traversal(uuid4())
        assert result.count == 0


# ── read-only invariant ────────────────────────────────────────

class TestReadOnly:
    @pytest.mark.asyncio
    async def test_no_write_operations(self, svc):
        """Q5: traversal только читает — ни одного INSERT/UPDATE/DELETE."""
        root, n2 = uuid4(), uuid4()
        root_node = _node(root)
        n2_node = _node(n2)
        e = _edge(uuid4(), root, n2)

        svc.session.execute = AsyncMock(
            side_effect=[
                _result(root_node),
                _result(e),
                _result(one=n2_node),
                _result(),
            ]
        )

        await svc.neighbors(root)

        # Все вызовы — SELECT (text начинается с SELECT)
        # 3 вызова: find root, edges root, node n2 (глубина 1 — n2 не раскрывается)
        assert svc.session.execute.call_count == 3
        for call in svc.session.execute.call_args_list:
            stmt = call[0][0]
            sql = str(stmt.compile()).strip()
            assert sql.startswith("SELECT"), f"Expected SELECT only, got: {sql}"

    @pytest.mark.asyncio
    async def test_max_depth_constant(self):
        assert MAX_TRAVERSAL_DEPTH >= 2
