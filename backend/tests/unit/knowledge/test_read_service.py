"""D2.3 — KnowledgeReadService: unit tests (read-only оркестратор).

Проверяются (D2.3 contract):
- search: делегирование KnowledgeQueryService.search (filters, пагинация,
  org scope, ENTITY → без type-фильтра), обёртка лучшего хита;
- relations: делегирование GraphTraversalService.neighbors (depth, edge_types,
  org scope), confidence-порог, детерминированный порядок;
- timeline: делегирование KnowledgeRevisionReader (события из
  knowledge_revisions), маппинг ревизий в события;
- explain: делегирование KnowledgeQueryService.explain (C3 paths + edge
  confidence), reasoning_steps + overall confidence;
- provenance: provenance из edge.meta через get_entity;
- read-only инвариант (I15): AST-аудит (нет импортов write-side, нет SQL
  INSERT/UPDATE/DELETE) + поведенческий тест (ни один write-метод
  зависимостей не вызывается).

Mock pattern: реальные frozen-контракты (SearchHit/SearchPage/EntityDetail/
ExplainResult/GraphNeighbor/KnowledgeRevisionRecord) + AsyncMock на методах
инжектированных сервисов (как test_knowledge_query.py / test_query_model.py).
"""
from __future__ import annotations

import ast
import inspect
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from backend.application.knowledge import (
    ConfidenceThreshold,
    ExplainabilityQuery,
    KnowledgeCursor,
    KnowledgeReadService,
    KnowledgeRevisionRecord,
    KnowledgeSearchQuery,
    KnowledgeSubject,
    ProvenanceQuery,
    RelationQuery,
    SubjectType,
    TemporalRange,
    TimelineQuery,
)
from backend.services.knowledge.graph_traversal import GraphNeighbor
from backend.services.knowledge.knowledge_query import (
    EdgeProvenance,
    EntityDetail,
    ExplainEdge,
    ExplainResult,
    SearchHit,
    SearchPage,
)

ORG_ID = uuid4()
ENTITY_ID = uuid4()


def make_subject(subject_type: SubjectType = SubjectType.DEAL) -> KnowledgeSubject:
    return KnowledgeSubject(entity_id=ENTITY_ID, subject_type=subject_type)


def _hit(entity_id=None, node_type="deal", confidence=0.9) -> SearchHit:
    return SearchHit(
        node_id=uuid4(),
        entity_type=node_type,
        entity_id=entity_id or uuid4(),
        title="hit",
        confidence=confidence,
        created_at=datetime(2026, 8, 1, tzinfo=timezone.utc),
    )


def _neighbor(entity_id=None, edge_type="REFERENCES", confidence=0.8, depth=1) -> GraphNeighbor:
    return GraphNeighbor(
        node_id=uuid4(),
        entity_type="deal",
        entity_id=entity_id or uuid4(),
        title="neighbor",
        edge_type=edge_type,
        direction="outgoing",
        confidence=confidence,
        depth=depth,
    )


def _edge(edge_type="REFERENCES", confidence=0.7, meta=None) -> ExplainEdge:
    return ExplainEdge(
        source_node_id=uuid4(),
        target_node_id=uuid4(),
        edge_type=edge_type,
        confidence=confidence,
        **(meta or {}),
    )


def _provenance(edge_type="REFERENCES", confidence=0.9, **meta) -> EdgeProvenance:
    return EdgeProvenance(edge_type=edge_type, confidence=confidence, **meta)


@pytest.fixture
def knowledge_query():
    return AsyncMock()


@pytest.fixture
def traversal():
    return AsyncMock()


@pytest.fixture
def revisions():
    return AsyncMock()


@pytest.fixture
def svc(knowledge_query, traversal, revisions):
    return KnowledgeReadService(
        knowledge_query=knowledge_query,
        traversal=traversal,
        revisions_reader=revisions,
    )


# ═══════════════════════════════════════════════════════════════════
# Search
# ═══════════════════════════════════════════════════════════════════


class TestSearch:
    @pytest.mark.asyncio
    async def test_delegates_filters_pagination_and_org_scope(self, svc, knowledge_query):
        """Фильтры/pagination/org scope пробрасываются в KnowledgeQueryService.search."""
        knowledge_query.search.return_value = SearchPage(
            items=(_hit(entity_id=ENTITY_ID, node_type="deal", confidence=0.95),),
            total=7,
            limit=20,
            offset=0,
        )
        query = KnowledgeSearchQuery(
            subject=make_subject(),
            query="иванов",
            organization_id=ORG_ID,
            filters={"min_confidence": 0.6, "date_from": "2026-01-01"},
            sort=[("relevance", "desc")],
            page=1,
            page_size=20,
            correlation_id="s1",
        )

        result = await svc.search(query)

        knowledge_query.search.assert_awaited_once_with(
            "иванов",
            entity_type="deal",
            min_confidence=0.6,
            organization_ids={ORG_ID},
            date_from="2026-01-01",
            date_to=None,
            limit=20,
            offset=0,
            sort="relevance",
        )
        assert result is not None
        assert result.entity_id == ENTITY_ID
        assert result.subject_type is SubjectType.DEAL
        assert result.confidence == 0.95
        assert result.relevance_score == 0.95
        assert result.metadata is not None
        assert result.metadata.total_count == 7
        assert result.metadata.page == 1
        assert result.metadata.page_size == 20
        assert result.metadata.correlation_id == "s1"
        assert result.metadata.has_more is False  # 1*20 >= 7
        assert result.metadata.deterministic_ordering_key == "relevance:desc|entity_id:asc"

    @pytest.mark.asyncio
    async def test_entity_subject_passes_no_type_filter(self, svc, knowledge_query):
        """ENTITY (generic-узел графа) → entity_type=None (поиск по всем типам)."""
        knowledge_query.search.return_value = SearchPage(items=(_hit(node_type="client"),), total=1)
        query = KnowledgeSearchQuery(
            subject=make_subject(SubjectType.ENTITY),
            query="x",
            organization_id=ORG_ID,
            correlation_id="s2",
        )

        result = await svc.search(query)

        knowledge_query.search.assert_awaited_once()
        assert knowledge_query.search.await_args.kwargs["entity_type"] is None
        assert result is not None
        assert result.subject_type is SubjectType.ENTITY

    @pytest.mark.asyncio
    async def test_empty_results_returns_none(self, svc, knowledge_query):
        knowledge_query.search.return_value = SearchPage(items=(), total=0)
        query = KnowledgeSearchQuery(
            subject=make_subject(), query="x", organization_id=ORG_ID, correlation_id="s3"
        )
        assert await svc.search(query) is None

    @pytest.mark.asyncio
    async def test_cursor_query_uses_default_page_size_and_null_metadata_page(
        self, svc, knowledge_query
    ):
        """Cursor-query: read-state не декодируется — offset 0 + DEFAULT_PAGE_SIZE."""
        from backend.application.knowledge import DEFAULT_PAGE_SIZE

        knowledge_query.search.return_value = SearchPage(
            items=(_hit(),), total=3, limit=DEFAULT_PAGE_SIZE, offset=0
        )
        query = KnowledgeSearchQuery(
            subject=make_subject(),
            query="x",
            organization_id=ORG_ID,
            cursor=KnowledgeCursor(page_token="read-state:42"),
            correlation_id="s4",
        )

        result = await svc.search(query)

        assert knowledge_query.search.await_args.kwargs["limit"] == DEFAULT_PAGE_SIZE
        assert knowledge_query.search.await_args.kwargs["offset"] == 0
        assert result is not None
        assert result.metadata is not None
        assert result.metadata.page is None
        assert result.metadata.page_size is None
        assert result.metadata.has_more is False  # 1*20 >= 3 → страница полная

    @pytest.mark.asyncio
    async def test_sort_translated_to_known_search_sort(self, svc, knowledge_query):
        """Неизвестное поле сортировки → relevance (безопасный default)."""
        knowledge_query.search.return_value = SearchPage(items=(_hit(),), total=1)
        query = KnowledgeSearchQuery(
            subject=make_subject(),
            query="x",
            organization_id=ORG_ID,
            sort=[("confidence", "desc")],
            correlation_id="s5",
        )
        await svc.search(query)
        assert knowledge_query.search.await_args.kwargs["sort"] == "relevance"


# ═══════════════════════════════════════════════════════════════════
# Relations
# ═══════════════════════════════════════════════════════════════════


class TestRelations:
    @pytest.mark.asyncio
    async def test_delegates_to_traversal_with_depth_and_edge_types(self, svc, traversal):
        """depth/edge_types/org scope пробрасываются в neighbors; лучшая связь обёрнута."""
        traversal.neighbors.return_value = [
            _neighbor(entity_id=uuid4(), edge_type="SAME_AS", confidence=0.95, depth=1),
            _neighbor(entity_id=uuid4(), edge_type="REFERENCES", confidence=0.7, depth=2),
        ]
        query = RelationQuery(
            source=make_subject(),
            organization_id=ORG_ID,
            depth=2,
            edge_types=["SAME_AS", "REFERENCES"],
            confidence=ConfidenceThreshold(min_confidence=0.5),
            limit=100,
        )

        result = await svc.relations(query)

        traversal.neighbors.assert_awaited_once_with(
            ENTITY_ID,
            depth=2,
            entity_type="deal",
            edge_types={"SAME_AS", "REFERENCES"},
            organization_ids={ORG_ID},
        )
        assert result is not None
        assert result.source.entity_id == ENTITY_ID
        assert result.source.subject_type is SubjectType.DEAL
        assert result.edge_type == "SAME_AS"
        assert result.confidence == 0.95
        assert result.metadata is not None
        assert result.metadata.total_count == 2

    @pytest.mark.asyncio
    async def test_confidence_threshold_filters_low_confidence(self, svc, traversal):
        """Связи ниже порога отфильтрованы оркестратором (traversal не фильтрует)."""
        traversal.neighbors.return_value = [
            _neighbor(confidence=0.4),
            _neighbor(confidence=0.9),
        ]
        query = RelationQuery(
            source=make_subject(),
            organization_id=ORG_ID,
            depth=1,
            confidence=ConfidenceThreshold(min_confidence=0.8),
            limit=100,
        )

        result = await svc.relations(query)

        assert result is not None
        assert result.confidence == 0.9
        assert result.metadata is not None
        assert result.metadata.total_count == 1  # только связи ≥ 0.8

    @pytest.mark.asyncio
    async def test_no_eligible_neighbors_returns_none(self, svc, traversal):
        traversal.neighbors.return_value = [_neighbor(confidence=0.3)]
        query = RelationQuery(
            source=make_subject(),
            organization_id=ORG_ID,
            depth=1,
            confidence=ConfidenceThreshold(min_confidence=0.8),
            limit=100,
        )
        assert await svc.relations(query) is None


# ═══════════════════════════════════════════════════════════════════
# Timeline
# ═══════════════════════════════════════════════════════════════════


class TestTimeline:
    @pytest.mark.asyncio
    async def test_reads_revisions_and_maps_events(self, svc, revisions):
        """События из knowledge_revisions: ревизии → event-словари + metadata."""
        created = datetime(2026, 8, 1, 12, 0, 0, tzinfo=timezone.utc)
        revisions.list_for_entity.return_value = [
            KnowledgeRevisionRecord(
                revision_id="rev-1", revision_number=1, source_document_id="doc-1",
                created_at=created, metadata={"org": str(ORG_ID)},
            ),
            KnowledgeRevisionRecord(
                revision_id="rev-2", revision_number=2, source_document_id="doc-1",
                created_at=datetime(2026, 8, 2, tzinfo=timezone.utc),
            ),
        ]
        time_range = TemporalRange(start=datetime(2026, 1, 1))
        query = TimelineQuery(
            subject=make_subject(),
            organization_id=ORG_ID,
            time_range=time_range,
            event_types=["knowledge.revision"],
            limit=10,
            correlation_id="t1",
        )

        result = await svc.timeline(query)

        revisions.list_for_entity.assert_awaited_once_with(
            entity_id=ENTITY_ID,
            organization_id=ORG_ID,
            time_range=time_range,
            event_types=("knowledge.revision",),
            limit=10,
        )
        assert result.entity_id == ENTITY_ID
        assert result.subject_type is SubjectType.DEAL
        assert len(result.events) == 2
        assert result.events[0]["type"] == "knowledge.revision"
        assert result.events[0]["revision_id"] == "rev-1"
        assert result.events[0]["revision_number"] == 1
        assert result.events[0]["at"] == "2026-08-01T12:00:00+00:00"
        assert result.metadata is not None
        assert result.metadata.total_count == 2
        assert result.metadata.occurred_at == datetime(2026, 8, 2, tzinfo=timezone.utc)

    @pytest.mark.asyncio
    async def test_no_revisions_returns_empty_events(self, svc, revisions):
        revisions.list_for_entity.return_value = []
        query = TimelineQuery(
            subject=make_subject(), organization_id=ORG_ID, correlation_id="t2"
        )
        result = await svc.timeline(query)
        assert result.events == ()
        assert result.metadata is not None
        assert result.metadata.total_count == 0

    @pytest.mark.asyncio
    async def test_missing_reader_raises(self):
        svc = KnowledgeReadService(knowledge_query=AsyncMock(), traversal=AsyncMock())
        query = TimelineQuery(
            subject=make_subject(), organization_id=ORG_ID, correlation_id="t3"
        )
        with pytest.raises(RuntimeError, match="revisions_reader"):
            await svc.timeline(query)


# ═══════════════════════════════════════════════════════════════════
# Explain
# ═══════════════════════════════════════════════════════════════════


class TestExplain:
    @pytest.mark.asyncio
    async def test_delegates_path_and_wraps_reasoning_steps(self, svc, knowledge_query):
        """C3 paths + edge confidence → reasoning_steps; confidence = overall."""
        target_id = uuid4()
        knowledge_query.explain.return_value = ExplainResult(
            source=ENTITY_ID,
            target=target_id,
            path=(("a", "b"), ("1", "2"), ("REFERENCES",)),
            length=1,
            edges=(
                _edge(
                    edge_type="REFERENCES", confidence=0.75,
                    meta={"strategy": "builder", "source_event": "document.ready",
                          "source_document_id": "doc-9", "evidence": {"k": "v"}},
                ),
            ),
            overall_confidence=0.75,
        )
        query = ExplainabilityQuery(
            source=make_subject(),
            target=KnowledgeSubject(entity_id=target_id, subject_type=SubjectType.DOCUMENT),
            organization_id=ORG_ID,
            max_depth=3,
            correlation_id="e1",
        )

        result = await svc.explain(query)

        knowledge_query.explain.assert_awaited_once_with(
            ENTITY_ID,
            target_id,
            max_depth=3,
            source_type="deal",
            target_type="document",
            organization_ids={ORG_ID},
        )
        assert result is not None
        assert result.source.entity_id == ENTITY_ID
        assert result.target is not None
        assert result.target.entity_id == target_id
        assert result.confidence == 0.75
        assert len(result.reasoning_steps) == 1
        step = result.reasoning_steps[0]
        assert step["step"] == "REFERENCES"
        assert step["confidence"] == 0.75
        assert step["strategy"] == "builder"
        assert step["source_event"] == "document.ready"
        assert step["source_document_id"] == "doc-9"
        assert step["evidence"] == {"k": "v"}

    @pytest.mark.asyncio
    async def test_no_target_or_no_path_returns_none(self, svc, knowledge_query):
        query = ExplainabilityQuery(
            source=make_subject(), organization_id=ORG_ID, correlation_id="e2"
        )
        assert await svc.explain(query) is None  # target не задан — объяснять нечего

        knowledge_query.explain.return_value = None
        query_with_target = ExplainabilityQuery(
            source=make_subject(),
            target=KnowledgeSubject(entity_id=uuid4(), subject_type=SubjectType.DOCUMENT),
            organization_id=ORG_ID,
            correlation_id="e3",
        )
        assert await svc.explain(query_with_target) is None  # пути нет


# ═══════════════════════════════════════════════════════════════════
# Provenance
# ═══════════════════════════════════════════════════════════════════


class TestProvenance:
    @pytest.mark.asyncio
    async def test_events_from_edge_meta(self, svc, knowledge_query):
        """Provenance из edge.meta (strategy/source_event/source_document_id/evidence)."""
        knowledge_query.get_entity.return_value = EntityDetail(
            node_id=uuid4(),
            entity_type="deal",
            entity_id=ENTITY_ID,
            title="Сделка №1",
            confidence=0.95,
            provenance=(
                _provenance(
                    edge_type="REFERENCES", confidence=0.9,
                    strategy="builder", source_event="document.ready",
                    source_document_id="doc-1", evidence={"shared": ["client"]},
                ),
            ),
        )
        query = ProvenanceQuery(entity_id=ENTITY_ID, organization_id=ORG_ID, correlation_id="p1")

        result = await svc.provenance(query)

        knowledge_query.get_entity.assert_awaited_once_with(
            ENTITY_ID, organization_ids={ORG_ID}
        )
        assert result.entity_id == ENTITY_ID
        assert len(result.events) == 1
        event = result.events[0]
        assert event["edge_type"] == "REFERENCES"
        assert event["confidence"] == 0.9
        assert event["strategy"] == "builder"
        assert event["source_event"] == "document.ready"
        assert event["source_document_id"] == "doc-1"
        assert event["evidence"] == {"shared": ["client"]}
        assert result.metadata is not None
        assert result.metadata.total_count == 1
        assert result.metadata.provenance_reference == {
            "entity_id": str(ENTITY_ID),
            "organization_id": str(ORG_ID),
        }

    @pytest.mark.asyncio
    async def test_entity_not_found_returns_empty_events(self, svc, knowledge_query):
        knowledge_query.get_entity.return_value = None
        query = ProvenanceQuery(entity_id=ENTITY_ID, organization_id=ORG_ID, correlation_id="p2")
        result = await svc.provenance(query)
        assert result.entity_id == ENTITY_ID
        assert result.events == ()
        assert result.metadata is not None
        assert result.metadata.total_count == 0


# ═══════════════════════════════════════════════════════════════════
# Read-only инвариант (I15)
# ═══════════════════════════════════════════════════════════════════


class TestReadOnlyInvariant:
    def test_ast_no_write_imports_or_sql(self) -> None:
        """AST-аудит read_service.py: нет write-side импортов и SQL DML.

        - нет импортов graph_edge ORM / KnowledgeEdgeWriter;
        - нет INSERT/UPDATE/DELETE;
        - нет session.add/commit/flush/delete — сервис не трогает сессию.
        """
        module_file = Path(inspect.getfile(KnowledgeReadService))
        source = module_file.read_text(encoding="utf-8")
        tree = ast.parse(source)

        imported_modules: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported_modules.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                if node.module:
                    imported_modules.add(node.module)

        forbidden_imports = {
            name
            for name in imported_modules
            if "graph_edge" in name or "edge_writer" in name or "writer" in name
        }
        assert not forbidden_imports, f"write-side imports: {forbidden_imports}"

        upper = source.upper()
        for marker in ("INSERT INTO", "UPDATE ", "DELETE FROM", "UPSERT"):
            assert marker not in upper, f"SQL DML literal found: {marker!r}"
        for marker in (".ADD(", ".COMMIT(", ".FLUSH(", ".DELETE(", "SESSION.ADD"):
            assert marker not in upper, f"session write call found: {marker!r}"

    @pytest.mark.asyncio
    async def test_no_write_methods_called_on_dependencies(self, svc, knowledge_query, traversal, revisions):
        """Поведенческий тест: все 5 read-методов не вызывают write-методы."""
        # Заполняем read-ответы
        knowledge_query.search.return_value = SearchPage(items=(_hit(),), total=1)
        knowledge_query.explain.return_value = ExplainResult(
            source=ENTITY_ID, target=uuid4(), path=(), length=0, overall_confidence=1.0
        )
        knowledge_query.get_entity.return_value = EntityDetail(
            node_id=uuid4(), entity_type="deal", entity_id=ENTITY_ID,
            title="t", confidence=1.0,
        )
        traversal.neighbors.return_value = [_neighbor()]
        revisions.list_for_entity.return_value = [
            KnowledgeRevisionRecord(revision_id="r", revision_number=1, source_document_id="d")
        ]

        await svc.search(KnowledgeSearchQuery(
            subject=make_subject(), query="x", organization_id=ORG_ID, correlation_id="r1"))
        await svc.relations(RelationQuery(source=make_subject(), organization_id=ORG_ID))
        await svc.timeline(TimelineQuery(
            subject=make_subject(), organization_id=ORG_ID, correlation_id="r2"))
        await svc.explain(ExplainabilityQuery(
            source=make_subject(),
            target=KnowledgeSubject(entity_id=uuid4(), subject_type=SubjectType.DOCUMENT),
            organization_id=ORG_ID,
            correlation_id="r3"))
        await svc.provenance(ProvenanceQuery(entity_id=ENTITY_ID, organization_id=ORG_ID, correlation_id="r4"))

        write_methods = ("add", "add_all", "commit", "flush", "delete", "execute", "save", "upsert")
        for mock in (knowledge_query, traversal, revisions):
            for method in write_methods:
                attr = getattr(mock, method, None)
                if attr is not None:
                    attr.assert_not_awaited()
                    attr.assert_not_called()
