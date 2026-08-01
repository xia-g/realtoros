"""Tests for KnowledgeEdgeWriter — ADR-052 Single Edge Writer.

Covers:
- create_edge: insert + ON CONFLICT DO NOTHING (идемпотентность на уровне SQL)
- create_edge idempotency: duplicate insert returns False
- create_edge_between_entities: node resolution by source_entity, fallback node_type
- create_edge_between_entities: missing node → skip (writer не создаёт узлы)
- handle_entity_resolved: entity.resolved payload → SAME_AS edge
- handle_entity_resolved: incomplete payload / invalid UUID → skip
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest

from backend.services.knowledge_edge_writer import EdgeType, KnowledgeEdgeWriter


@pytest.fixture
def mock_session():
    session = AsyncMock()
    return session


@pytest.fixture
def writer(mock_session):
    return KnowledgeEdgeWriter(mock_session)


def _node(node_id, node_type="client", entity_id=None, source_type=None, source_id=None):
    node = MagicMock()
    node.id = node_id
    node.node_type = node_type
    node.entity_id = entity_id or node_id
    node.source_entity_type = source_type
    node.source_entity_id = source_id
    return node


def _exec_result(rowcount=1, scalar=None):
    """Mock для результата session.execute()."""
    result = MagicMock()
    result.rowcount = rowcount
    result.scalar_one_or_none = MagicMock(return_value=scalar)
    return result


class TestCreateEdge:
    @pytest.mark.asyncio
    async def test_create_edge_inserts_with_on_conflict(self, writer):
        """Ребро вставляется с ON CONFLICT DO NOTHING по (source, target, edge_type)."""
        source_id, target_id = uuid4(), uuid4()
        writer.session.execute = AsyncMock(return_value=_exec_result(rowcount=1))

        created = await writer.create_edge(
            source_node_id=source_id,
            target_node_id=target_id,
            edge_type=EdgeType.SAME_AS,
            confidence=0.97,
            metadata={"strategy": "exact_inn"},
        )

        assert created is True
        stmt = writer.session.execute.call_args[0][0]
        compiled = stmt.compile()
        assert compiled.params["source_node_id"] == source_id
        assert compiled.params["target_node_id"] == target_id
        assert compiled.params["edge_type"] == "SAME_AS"
        assert compiled.params["confidence"] == 0.97
        assert compiled.params["metadata"] == {"strategy": "exact_inn"}
        assert "ON CONFLICT (source_node_id, target_node_id, edge_type) DO NOTHING" in str(compiled)

    @pytest.mark.asyncio
    async def test_create_edge_idempotent_duplicate(self, writer):
        """Повторная вставка (rowcount=0) → False, ребро не задваивается."""
        writer.session.execute = AsyncMock(return_value=_exec_result(rowcount=0))

        created = await writer.create_edge(
            source_node_id=uuid4(),
            target_node_id=uuid4(),
            edge_type=EdgeType.SAME_AS,
        )

        assert created is False

    @pytest.mark.asyncio
    async def test_create_edge_accepts_string_edge_type(self, writer):
        """edge_type можно передать строкой (str enum совместим)."""
        writer.session.execute = AsyncMock(return_value=_exec_result(rowcount=1))

        created = await writer.create_edge(
            source_node_id=uuid4(),
            target_node_id=uuid4(),
            edge_type="RELATED_TO",
        )

        assert created is True
        compiled = writer.session.execute.call_args[0][0].compile()
        assert compiled.params["edge_type"] == "RELATED_TO"


class TestCreateEdgeBetweenEntities:
    @pytest.mark.asyncio
    async def test_resolves_nodes_and_creates_edge(self, writer):
        """Находит узлы по source_entity и создаёт ребро между ними."""
        src, tgt = uuid4(), uuid4()
        src_node = _node(src, source_type="client", source_id=src)
        tgt_node = _node(tgt, source_type="client", source_id=tgt)
        writer.session.execute = AsyncMock(
            side_effect=[
                _exec_result(scalar=src_node),
                _exec_result(scalar=tgt_node),
                _exec_result(rowcount=1),
            ]
        )

        created = await writer.create_edge_between_entities(
            source_entity_type="client",
            source_entity_id=src,
            target_entity_type="client",
            target_entity_id=tgt,
            edge_type=EdgeType.SAME_AS,
        )

        assert created is True
        stmt = writer.session.execute.call_args_list[2][0][0]
        compiled = stmt.compile()
        assert compiled.params["source_node_id"] == src
        assert compiled.params["target_node_id"] == tgt
        assert compiled.params["edge_type"] == "SAME_AS"

    @pytest.mark.asyncio
    async def test_falls_back_to_node_type_lookup(self, writer):
        """Узлы KnowledgeGraphBuilder (source_entity_* = NULL) находятся по node_type."""
        src, tgt = uuid4(), uuid4()
        src_node = _node(src, node_type="client", entity_id=src)
        tgt_node = _node(tgt, node_type="client", entity_id=tgt)
        writer.session.execute = AsyncMock(
            side_effect=[
                _exec_result(scalar=None),   # source_entity lookup miss
                _exec_result(scalar=src_node),  # node_type fallback hit
                _exec_result(scalar=None),   # target_entity lookup miss
                _exec_result(scalar=tgt_node),  # node_type fallback hit
                _exec_result(rowcount=1),
            ]
        )

        created = await writer.create_edge_between_entities(
            source_entity_type="client",
            source_entity_id=src,
            target_entity_type="client",
            target_entity_id=tgt,
            edge_type=EdgeType.SAME_AS,
        )

        assert created is True
        stmt = writer.session.execute.call_args_list[4][0][0]
        assert stmt.compile().params["source_node_id"] == src

    @pytest.mark.asyncio
    async def test_missing_node_skips_with_warning(self, writer):
        """Нет узла → warning, ребро не создаётся (writer не создаёт узлы)."""
        src, tgt = uuid4(), uuid4()
        src_node = _node(src, source_type="client", source_id=src)
        writer.session.execute = AsyncMock(
            side_effect=[
                _exec_result(scalar=src_node),
                _exec_result(scalar=None),
                _exec_result(scalar=None),
            ]
        )

        with patch("backend.services.knowledge_edge_writer.logger") as mock_log:
            created = await writer.create_edge_between_entities(
                source_entity_type="client",
                source_entity_id=src,
                target_entity_type="client",
                target_entity_id=tgt,
                edge_type=EdgeType.SAME_AS,
            )

        assert created is False
        mock_log.warning.assert_called_once()
        # Никакого INSERT не было — только 3 SELECT:
        # source (hit), target source_entity (miss), target node_type (miss)
        assert len(writer.session.execute.call_args_list) == 3


class TestHandleEntityResolved:
    @pytest.mark.asyncio
    async def test_creates_same_as_edge(self, writer):
        """Полный payload entity.resolved → SAME_AS ребро с metadata аудита."""
        src, tgt = uuid4(), uuid4()
        src_node = _node(src, source_type="client", source_id=src)
        tgt_node = _node(tgt, source_type="client", source_id=tgt)
        writer.session.execute = AsyncMock(
            side_effect=[
                _exec_result(scalar=src_node),
                _exec_result(scalar=tgt_node),
                _exec_result(rowcount=1),
            ]
        )

        created = await writer.handle_entity_resolved(
            {
                "entity_type": "client",
                "status": "RESOLVED",
                "source_entity_id": str(src),
                "target_entity_id": str(tgt),
                "confidence": 0.97,
                "strategy": "exact_inn",
                "evidence": {"inn": "770100045451234"},
            }
        )

        assert created is True
        stmt = writer.session.execute.call_args_list[2][0][0]
        params = stmt.compile().params
        assert params["source_node_id"] == src
        assert params["target_node_id"] == tgt
        assert params["edge_type"] == "SAME_AS"
        assert params["confidence"] == 0.97
        assert params["metadata"]["strategy"] == "exact_inn"
        assert params["metadata"]["evidence"] == {"inn": "770100045451234"}
        assert params["metadata"]["resolution_status"] == "RESOLVED"

    @pytest.mark.asyncio
    async def test_incomplete_payload_skips(self, writer):
        """Нет target_entity_id (AMBIGUOUS/CREATED) → пропуск без insert."""
        created = await writer.handle_entity_resolved(
            {
                "entity_type": "client",
                "status": "CREATED",
                "source_entity_id": str(uuid4()),
                # target_entity_id отсутствует
            }
        )

        assert created is False
        writer.session.execute.assert_not_called()

    @pytest.mark.asyncio
    async def test_invalid_uuid_skips(self, writer):
        """Некорректный UUID → пропуск."""
        created = await writer.handle_entity_resolved(
            {
                "entity_type": "client",
                "source_entity_id": "not-a-uuid",
                "target_entity_id": str(uuid4()),
            }
        )

        assert created is False
        writer.session.execute.assert_not_called()

    @pytest.mark.asyncio
    async def test_bad_confidence_defaults_to_1(self, writer):
        """Нечисловой confidence → default 1.0."""
        src, tgt = uuid4(), uuid4()
        src_node = _node(src, source_type="client", source_id=src)
        tgt_node = _node(tgt, source_type="client", source_id=tgt)
        writer.session.execute = AsyncMock(
            side_effect=[
                _exec_result(scalar=src_node),
                _exec_result(scalar=tgt_node),
                _exec_result(rowcount=1),
            ]
        )

        created = await writer.handle_entity_resolved(
            {
                "entity_type": "client",
                "source_entity_id": str(src),
                "target_entity_id": str(tgt),
                "confidence": "high",
            }
        )

        assert created is True
        params = writer.session.execute.call_args_list[2][0][0].compile().params
        assert params["confidence"] == 1.0


class TestEdgeTypeEnum:
    def test_edge_types_are_strings(self):
        """EdgeType — str enum; значения совпадают с CHECK-ограничением."""
        assert EdgeType.SAME_AS == "SAME_AS"
        assert str(EdgeType.BELONGS_TO) == "BELONGS_TO"
        values = {t.value for t in EdgeType}
        expected = {
            "BELONGS_TO", "REFERENCES", "SAME_AS", "RELATED_TO",
            "OWNS", "PARTICIPATES_IN", "GENERATED_FROM", "CONVERTS_TO",
            "MENTIONED_IN",
        }
        assert values == expected
