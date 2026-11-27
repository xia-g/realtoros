"""Tests for EntityResolvedConsumer — ADR-052 entity.resolved → SAME_AS edge.

Covers:
- entity.resolved event → sync_entity (узлы) + KnowledgeEdgeWriter → SAME_AS
- Missing target_entity_id → graceful skip
- Invalid UUID → graceful skip
- Idempotency via BaseConsumer dedup (replay-safe)
- Fallback на aggregate_type/aggregate_id из envelope
"""

from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest

from backend.core.integration_event import IntegrationEvent


def _resolved_event(payload: dict, aggregate_type="Client", aggregate_id=None) -> IntegrationEvent:
    return IntegrationEvent(
        event_id=uuid4(),
        event_type="entity.resolved",
        aggregate_type=aggregate_type,
        aggregate_id=aggregate_id or payload.get("source_entity_id", str(uuid4())),
        occurred_at=datetime.now(timezone.utc),
        payload=payload,
        metadata={
            "producer": "entity-resolution",
            "correlation_id": "corr-1",
            # tenant-scoped dedup log requires the envelope tenant
            "tenant_id": "33333333-3333-3333-3333-333333333333",
        },
    )


def _node(node_id):
    node = MagicMock()
    node.id = node_id
    return node


def _exec_result(rowcount=None, scalar=None):
    """Результат session.execute(): rowcount (insert) или scalar_one_or_none (select)."""
    result = MagicMock()
    result.rowcount = rowcount
    result.scalar_one_or_none = MagicMock(return_value=scalar)
    return result


def _graph_edge_inserts(session):
    """Все INSERT-ы в graph_edges из истории session.execute."""
    inserts = []
    for call in session.execute.call_args_list:
        stmt = call[0][0]
        table = getattr(stmt, "table", None)
        if table is not None and getattr(table, "name", None) == "graph_edges":
            inserts.append(stmt)
    return inserts


@pytest.fixture
def consumer():
    from backend.infrastructure.consumers.entity_resolved_consumer import (
        EntityResolvedConsumer,
    )

    session_factory = MagicMock()
    session = AsyncMock()
    # session.add — синхронный вызов в SQLAlchemy; MagicMock вместо AsyncMock,
    # чтобы не порождать "coroutine was never awaited" в GraphLifecycleService
    session.add = MagicMock()
    session_factory.return_value.__aenter__.return_value = session

    consumer = EntityResolvedConsumer(
        dsn="postgresql://test:***@localhost/test",
        session_factory=session_factory,
    )
    return consumer


class TestEntityResolvedConsumer:
    @pytest.mark.asyncio
    async def test_process_creates_same_as_edge(self, consumer):
        """Happy path: entity.resolved → узлы синхронизированы + SAME_AS ребро."""
        src, tgt = uuid4(), uuid4()
        event = _resolved_event(
            {
                "entity_type": "client",
                "status": "RESOLVED",
                "source_entity_id": str(src),
                "target_entity_id": str(tgt),
                "confidence": 0.97,
                "strategy": "exact_inn",
            }
        )

        session = consumer._session_factory.return_value.__aenter__.return_value
        # sync_entity(source) → нет узла; sync_entity(target) → нет узла;
        # _find_node(source) → узел; _find_node(target) → узел; INSERT edge → rowcount 1
        session.execute = AsyncMock(
            side_effect=[
                _exec_result(scalar=None),
                _exec_result(scalar=None),
                _exec_result(scalar=_node(src)),
                _exec_result(scalar=_node(tgt)),
                _exec_result(rowcount=1),
            ]
        )

        with patch.object(consumer._state_repo, "is_processed", return_value=False):
            with patch.object(consumer._state_repo, "mark_processed"):
                result = await consumer.consume(event)

        assert result.success, f"Expected success, got: {result.error}"
        session.commit.assert_awaited_once()

        inserts = _graph_edge_inserts(session)
        assert len(inserts) == 1
        params = inserts[0].compile().params
        assert params["edge_type"] == "SAME_AS"
        assert params["source_node_id"] == src
        assert params["target_node_id"] == tgt
        assert params["confidence"] == 0.97
        assert params["metadata"]["strategy"] == "exact_inn"

    @pytest.mark.asyncio
    async def test_process_missing_target_skips_gracefully(self, consumer):
        """Нет target_entity_id (CREATED/AMBIGUOUS) → нет insert, успех."""
        event = _resolved_event(
            {
                "entity_type": "client",
                "status": "CREATED",
                "source_entity_id": str(uuid4()),
                # target отсутствует
            }
        )

        with patch.object(consumer._state_repo, "is_processed", return_value=False):
            with patch.object(consumer._state_repo, "mark_processed"):
                result = await consumer.consume(event)

        assert result.success
        session = consumer._session_factory.return_value.__aenter__.return_value
        session.execute.assert_not_called()

    @pytest.mark.asyncio
    async def test_process_invalid_uuid_skips_gracefully(self, consumer):
        """Некорректный UUID → skip без insert."""
        event = _resolved_event(
            {
                "entity_type": "client",
                "source_entity_id": "not-a-uuid",
                "target_entity_id": str(uuid4()),
            }
        )

        with patch.object(consumer._state_repo, "is_processed", return_value=False):
            with patch.object(consumer._state_repo, "mark_processed"):
                result = await consumer.consume(event)

        assert result.success
        session = consumer._session_factory.return_value.__aenter__.return_value
        session.execute.assert_not_called()

    @pytest.mark.asyncio
    async def test_duplicate_event_is_idempotent(self, consumer):
        """Replay: событие уже обработано → BaseConsumer dedup, ничего не делаем."""
        src, tgt = uuid4(), uuid4()
        event = _resolved_event(
            {
                "entity_type": "client",
                "source_entity_id": str(src),
                "target_entity_id": str(tgt),
            }
        )

        with patch.object(consumer._state_repo, "is_processed", return_value=True):
            with patch.object(consumer._state_repo, "mark_processed") as mock_mark:
                result = await consumer.consume(event)

        assert result.success
        mock_mark.assert_not_called()
        session = consumer._session_factory.return_value.__aenter__.return_value
        session.execute.assert_not_called()

    @pytest.mark.asyncio
    async def test_falls_back_to_envelope_aggregate(self, consumer):
        """Payload без entity_type/source_entity_id → fallback на envelope."""
        src, tgt = uuid4(), uuid4()
        event = _resolved_event(
            {
                # только target — остальное из envelope
                "target_entity_id": str(tgt),
                "confidence": 0.8,
            },
            aggregate_type="Client",
            aggregate_id=str(src),
        )

        session = consumer._session_factory.return_value.__aenter__.return_value
        session.execute = AsyncMock(
            side_effect=[
                _exec_result(scalar=None),
                _exec_result(scalar=None),
                _exec_result(scalar=_node(src)),
                _exec_result(scalar=_node(tgt)),
                _exec_result(rowcount=1),
            ]
        )

        with patch.object(consumer._state_repo, "is_processed", return_value=False):
            with patch.object(consumer._state_repo, "mark_processed"):
                result = await consumer.consume(event)

        assert result.success
        inserts = _graph_edge_inserts(session)
        assert len(inserts) == 1
        params = inserts[0].compile().params
        assert params["source_node_id"] == src
        assert params["target_node_id"] == tgt
        assert params["edge_type"] == "SAME_AS"

    def test_consumer_name(self, consumer):
        """consumer_name = 'entity_resolved' (ключ dedup)."""
        assert consumer._consumer_name == "entity_resolved"
