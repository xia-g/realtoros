"""Tests for KnowledgeQueryService — Program C Wave D (D1/D2/D3).

Covers:
- get_entity (D1): confidence = max incident edge confidence, provenance из
  edge.meta (strategy/source_event/source_document_id/evidence), изолированный
  узел → 1.0, entity_type disambiguation, org-scope (ADR-005/B2)
- search (D2): фильтры (entity_type, min_confidence EXISTS, org JSONB,
  date_from/date_to), пагинация B4 {items,total,limit,offset}, сортировки
  (relevance/created_at/title), read-only (Q5)
- explain (D3): кратчайший путь + рёбра с provenance, overall_confidence =
  min, нет пути/нет узла → None, org-scope пробрасывается в traversal
- Q8: результаты — immutable frozen dataclasses
- B2: _org_visible строгая граница (нет organization_id → невидим)

Mock session pattern: session.execute — AsyncMock с side_effect,
по одному результату на вызов (как test_graph_traversal.py).
"""
from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest
from sqlalchemy.dialects import postgresql

from backend.services.knowledge.graph_traversal import GraphPath, GraphTraversalService
from backend.services.knowledge.knowledge_query import (
    DEFAULT_CONFIDENCE,
    EdgeProvenance,
    EntityDetail,
    ExplainEdge,
    ExplainNode,
    ExplainResult,
    KnowledgeQueryService,
    SearchHit,
    SearchPage,
)


def _sql(stmt) -> str:
    return str(
        stmt.compile(
            dialect=postgresql.dialect(),
            compile_kwargs={"literal_binds": True},
        )
    )


@pytest.fixture
def mock_session():
    return AsyncMock()


@pytest.fixture
def svc(mock_session):
    return KnowledgeQueryService(mock_session)


def _node(node_id, node_type="client", entity_id=None, title="", meta=None, created_at=None):
    node = MagicMock()
    node.id = node_id
    node.node_type = node_type
    node.entity_id = entity_id or node_id
    node.title = title or f"node-{str(node_id)[:6]}"
    node.source_entity_type = node_type
    node.source_entity_id = entity_id or node_id
    node.deleted_at = None
    node.meta = meta
    node.created_at = created_at or datetime(2026, 8, 1, tzinfo=timezone.utc)
    return node


def _edge(edge_id, source_id, target_id, edge_type="REFERENCES", confidence=1.0, meta=None):
    edge = MagicMock()
    edge.id = edge_id
    edge.source_node_id = source_id
    edge.target_node_id = target_id
    edge.edge_type = edge_type
    edge.confidence = confidence
    edge.deleted_at = None
    edge.meta = meta
    return edge


def _result(*scalars, one=None, scalar=None, rows=None):
    """Mock результата session.execute(): scalars()/scalar_one_or_none()/scalar()/all()."""
    result = MagicMock()
    scalars_mock = MagicMock()
    scalars_mock.all.return_value = list(scalars)
    scalars_mock.first.return_value = scalars[0] if scalars else None
    result.scalars.return_value = scalars_mock
    result.scalar_one_or_none.return_value = one
    result.scalar.return_value = scalar
    result.all.return_value = rows if rows is not None else []
    return result


# ── D1. get_entity ─────────────────────────────────────────────

class TestGetEntity:
    @pytest.mark.asyncio
    async def test_entity_with_edges_confidence_and_provenance(self, svc):
        """confidence = max инцидентных рёбер; provenance отсортирован по убыванию."""
        nid, other = uuid4(), uuid4()
        node = _node(nid, node_type="client", title="Иван Петров")
        e1 = _edge(
            uuid4(), other, nid, edge_type="REFERENCES", confidence=0.9,
            meta={"strategy": "builder", "source_event": "document.ready",
                  "source_document_id": "doc-1", "evidence": {"shared": ["client"]}},
        )
        e2 = _edge(
            uuid4(), nid, other, edge_type="BELONGS_TO", confidence=0.95,
            meta={"strategy": "enrichment", "source_event": "entity.resolved"},
        )

        svc.session.execute = AsyncMock(
            side_effect=[
                _result(node),      # _find_node (or_ query, scalars().all())
                _result(e1, e2),    # _incident_edges
            ]
        )

        detail = await svc.get_entity(nid)

        assert isinstance(detail, EntityDetail)
        assert detail.node_id == nid
        assert detail.entity_type == "client"
        assert detail.confidence == pytest.approx(0.95)
        assert detail.edge_count == 2
        # Сортировка: (-confidence, str(id)) → e2 (0.95) первым
        assert detail.provenance[0].edge_type == "BELONGS_TO"
        assert detail.provenance[0].confidence == pytest.approx(0.95)
        p1 = detail.provenance[1]
        assert p1.strategy == "builder"
        assert p1.source_event == "document.ready"
        assert p1.source_document_id == "doc-1"
        assert p1.evidence == {"shared": ["client"]}

    @pytest.mark.asyncio
    async def test_isolated_node_default_confidence(self, svc):
        """Узел без рёбер → confidence 1.0, пустой provenance."""
        nid = uuid4()
        node = _node(nid, title="Одинокий узел")
        svc.session.execute = AsyncMock(
            side_effect=[_result(node), _result()]  # find node, no edges
        )
        detail = await svc.get_entity(nid)
        assert detail.confidence == DEFAULT_CONFIDENCE
        assert detail.edge_count == 0
        assert detail.provenance == ()

    @pytest.mark.asyncio
    async def test_entity_not_found(self, svc):
        svc.session.execute = AsyncMock(return_value=_result())
        assert await svc.get_entity(uuid4()) is None

    @pytest.mark.asyncio
    async def test_entity_type_disambiguation(self, svc):
        """entity_type → сначала source_entity ключ, затем node_type+entity_id."""
        nid = uuid4()
        node = _node(nid, node_type="property", title="Квартира")
        e = _edge(uuid4(), nid, uuid4(), confidence=0.8)
        svc.session.execute = AsyncMock(
            side_effect=[
                _result(one=node),  # source_entity_type + source_entity_id
                _result(e),
            ]
        )
        detail = await svc.get_entity(nid, entity_type="property")
        assert detail.entity_type == "property"
        stmts = [c[0][0] for c in svc.session.execute.call_args_list]
        assert "source_entity_type" in _sql(stmts[0])

    @pytest.mark.asyncio
    async def test_entity_type_fallback_to_node_type(self, svc):
        """source_entity промах → fallback по node_type + entity_id."""
        nid = uuid4()
        node = _node(nid, node_type="property", title="Дом")
        svc.session.execute = AsyncMock(
            side_effect=[
                _result(one=None),  # source key miss
                _result(one=node),  # node_type key hit
                _result(),          # edges — пусто
            ]
        )
        detail = await svc.get_entity(nid, entity_type="property")
        assert detail is not None
        assert detail.confidence == DEFAULT_CONFIDENCE

    @pytest.mark.asyncio
    async def test_org_scope_hides_node_without_org(self, svc):
        """Активный org-scope + узел без organization_id в meta → невидим."""
        nid, org = uuid4(), uuid4()
        node = _node(nid, meta=None)
        svc.session.execute = AsyncMock(return_value=_result(node))
        assert await svc.get_entity(nid, organization_ids={org}) is None

    @pytest.mark.asyncio
    async def test_org_scope_visible_node(self, svc):
        """meta.organization_id ∈ scope → узел виден."""
        nid, org = uuid4(), uuid4()
        node = _node(nid, meta={"organization_id": str(org)})
        e = _edge(uuid4(), nid, uuid4(), confidence=0.7)
        svc.session.execute = AsyncMock(
            side_effect=[_result(node), _result(e)]
        )
        detail = await svc.get_entity(nid, organization_ids={org})
        assert detail is not None
        assert detail.node_id == nid

    @pytest.mark.asyncio
    async def test_org_scope_excludes_other_org(self, svc):
        """meta.organization_id вне scope → невидим даже с рёбрами."""
        nid, org_a, org_b = uuid4(), uuid4(), uuid4()
        node = _node(nid, meta={"organization_id": str(org_a)})
        svc.session.execute = AsyncMock(return_value=_result(node))
        assert await svc.get_entity(nid, organization_ids={org_b}) is None


# ── D2. search ─────────────────────────────────────────────────

class TestSearch:
    @pytest.mark.asyncio
    async def test_search_basic(self, svc):
        """Поиск: items + total + confidence из инцидентных рёбер."""
        n1, n2 = uuid4(), uuid4()
        node1 = _node(n1, node_type="client", title="Иван")
        node2 = _node(n2, node_type="property", title="Квартира на Ленина")
        svc.session.execute = AsyncMock(
            side_effect=[
                _result(scalar=2),                       # count
                _result(node1, node2),                   # page
                _result(rows=[(n1, uuid4(), 0.9), (uuid4(), n2, 0.8)]),  # confidences
            ]
        )
        page = await svc.search("Иван")
        assert isinstance(page, SearchPage)
        assert page.total == 2
        assert page.limit == 20
        assert page.offset == 0
        assert len(page.items) == 2
        by_id = {h.node_id: h for h in page.items}
        assert by_id[n1].confidence == pytest.approx(0.9)
        assert by_id[n2].confidence == pytest.approx(0.8)
        assert isinstance(page.items[0], SearchHit)

    @pytest.mark.asyncio
    async def test_search_empty_result(self, svc):
        svc.session.execute = AsyncMock(
            side_effect=[_result(scalar=0), _result()]
        )
        page = await svc.search("ничего")
        assert page.total == 0
        assert page.items == ()
        assert svc.session.execute.call_count == 2  # count + page (confidences skip: [])

    @pytest.mark.asyncio
    async def test_search_entity_type_filter(self, svc):
        svc.session.execute = AsyncMock(
            side_effect=[_result(scalar=1), _result(_node(uuid4(), node_type="deal")), _result(rows=[])]
        )
        await svc.search("", entity_type="deal")
        stmts = [c[0][0] for c in svc.session.execute.call_args_list]
        assert "node_type =" in _sql(stmts[0])

    @pytest.mark.asyncio
    async def test_search_org_scope_filter(self, svc):
        """JSONB фильтр meta->>'organization_id' IN scope."""
        org1, org2 = uuid4(), uuid4()
        svc.session.execute = AsyncMock(
            side_effect=[_result(scalar=1), _result(_node(uuid4())), _result(rows=[])]
        )
        await svc.search("", organization_ids={org1, org2})
        stmts = [c[0][0] for c in svc.session.execute.call_args_list]
        sql = _sql(stmts[0])
        assert "organization_id" in sql
        assert str(org1) in sql and str(org2) in sql

    @pytest.mark.asyncio
    async def test_search_min_confidence_filter(self, svc):
        """min_confidence → EXISTS подзапрос по инцидентным рёбрам."""
        svc.session.execute = AsyncMock(
            side_effect=[_result(scalar=1), _result(_node(uuid4())), _result(rows=[])]
        )
        await svc.search("", min_confidence=0.8)
        stmts = [c[0][0] for c in svc.session.execute.call_args_list]
        sql = _sql(stmts[0])
        assert "EXISTS" in sql
        assert "confidence" in sql

    @pytest.mark.asyncio
    async def test_search_date_filters(self, svc):
        from datetime import date
        svc.session.execute = AsyncMock(
            side_effect=[_result(scalar=1), _result(_node(uuid4())), _result(rows=[])]
        )
        await svc.search("", date_from=date(2026, 7, 1), date_to=date(2026, 8, 1))
        stmts = [c[0][0] for c in svc.session.execute.call_args_list]
        sql = _sql(stmts[0])
        assert "created_at >=" in sql
        assert "created_at <=" in sql

    @pytest.mark.asyncio
    async def test_search_pagination(self, svc):
        svc.session.execute = AsyncMock(
            side_effect=[_result(scalar=50), _result(_node(uuid4())), _result(rows=[])]
        )
        page = await svc.search("", limit=5, offset=10)
        assert page.limit == 5
        assert page.offset == 10
        stmts = [c[0][0] for c in svc.session.execute.call_args_list]
        sql = _sql(stmts[1])
        assert "LIMIT 5" in sql
        assert "OFFSET 10" in sql

    @pytest.mark.asyncio
    async def test_search_sort_relevance_prefix(self, svc):
        """relevance с query: префикс title первым (ILIKE prefix DESC)."""
        svc.session.execute = AsyncMock(
            side_effect=[_result(scalar=1), _result(_node(uuid4())), _result(rows=[])]
        )
        await svc.search("Иван", sort="relevance")
        stmts = [c[0][0] for c in svc.session.execute.call_args_list]
        assert "ILIKE" in _sql(stmts[1])

    @pytest.mark.asyncio
    async def test_search_sort_created_at_and_title(self, svc):
        svc.session.execute = AsyncMock(
            side_effect=[_result(scalar=1), _result(_node(uuid4())), _result(rows=[])]
        )
        await svc.search("", sort="created_at")
        stmts = [c[0][0] for c in svc.session.execute.call_args_list]
        assert "created_at DESC" in _sql(stmts[1])

        svc.session.execute = AsyncMock(
            side_effect=[_result(scalar=1), _result(_node(uuid4())), _result(rows=[])]
        )
        await svc.search("", sort="title")
        stmts = [c[0][0] for c in svc.session.execute.call_args_list]
        assert "title ASC" in _sql(stmts[1])

    @pytest.mark.asyncio
    async def test_search_read_only(self, svc):
        """Q5: search только читает — все стейтменты SELECT."""
        svc.session.execute = AsyncMock(
            side_effect=[
                _result(scalar=3),
                _result(_node(uuid4()), _node(uuid4())),
                _result(rows=[]),
            ]
        )
        await svc.search("тест", min_confidence=0.5)
        assert svc.session.execute.call_count == 3
        for call in svc.session.execute.call_args_list:
            stmt = call[0][0]
            assert _sql(stmt).strip().startswith("SELECT"), f"got: {_sql(stmt)}"

    @pytest.mark.asyncio
    async def test_search_isolated_hits_default_confidence(self, svc):
        """Узлы без рёбер → confidence 1.0 (default), а не 0."""
        n1, n2 = uuid4(), uuid4()
        svc.session.execute = AsyncMock(
            side_effect=[
                _result(scalar=2),
                _result(_node(n1), _node(n2)),
                _result(rows=[]),  # рёбер нет
            ]
        )
        page = await svc.search("")
        assert all(h.confidence == DEFAULT_CONFIDENCE for h in page.items)


# ── D3. explain ────────────────────────────────────────────────

class TestExplain:
    @pytest.mark.asyncio
    async def test_explain_path_found(self, svc):
        """Путь source → mid → target: рёбра с provenance, overall = min."""
        s, m, t = uuid4(), uuid4(), uuid4()
        s_node = _node(s, node_type="client", title="Исток")
        m_node = _node(m, node_type="deal", title="Мост")
        t_node = _node(t, node_type="document", title="Цель")
        e1 = _edge(uuid4(), s, m, edge_type="REFERENCES", confidence=0.9,
                   meta={"strategy": "builder"})
        e2 = _edge(uuid4(), m, t, edge_type="PARTICIPATES_IN", confidence=0.7,
                   meta={"strategy": "enrichment", "source_event": "entity.resolved"})

        path = GraphPath(
            node_ids=(s, m, t), entity_ids=(s, m, t),
            edge_types=("REFERENCES", "PARTICIPATES_IN"), length=2,
        )
        with patch.object(GraphTraversalService, "paths", new=AsyncMock(return_value=[path])):
            svc.session.execute = AsyncMock(
                side_effect=[
                    _result(s_node),        # find source
                    _result(t_node),        # find target
                    _result(e1, e2),        # _edges_among
                    _result(s_node, m_node, t_node),  # _nodes_for
                ]
            )
            result = await svc.explain(s, t)

        assert isinstance(result, ExplainResult)
        assert result.source == s
        assert result.target == t
        assert result.length == 2
        assert result.path[0] == (str(s), str(m), str(t))
        assert result.overall_confidence == pytest.approx(0.7)  # слабейшее звено
        assert len(result.edges) == 2
        e_first = result.edges[0]
        assert isinstance(e_first, ExplainEdge)
        assert e_first.edge_type == "REFERENCES"
        assert e_first.strategy == "builder"
        assert result.edges[1].provenance["source_event"] == "entity.resolved"
        assert [n.node_id for n in result.nodes] == [s, m, t]
        assert isinstance(result.nodes[0], ExplainNode)

    @pytest.mark.asyncio
    async def test_explain_no_path(self, svc):
        s, t = uuid4(), uuid4()
        with patch.object(GraphTraversalService, "paths", new=AsyncMock(return_value=[])):
            svc.session.execute = AsyncMock(
                side_effect=[_result(_node(s)), _result(_node(t))]
            )
            assert await svc.explain(s, t) is None

    @pytest.mark.asyncio
    async def test_explain_source_missing(self, svc):
        s, t = uuid4(), uuid4()
        svc.session.execute = AsyncMock(
            side_effect=[_result(), _result(_node(t))]
        )
        assert await svc.explain(s, t) is None

    @pytest.mark.asyncio
    async def test_explain_target_missing(self, svc):
        s, t = uuid4(), uuid4()
        svc.session.execute = AsyncMock(
            side_effect=[_result(_node(s)), _result()]
        )
        assert await svc.explain(s, t) is None

    @pytest.mark.asyncio
    async def test_explain_forwards_org_scope(self, svc):
        """organization_ids пробрасывается в traversal.paths (B2)."""
        s, t, org = uuid4(), uuid4(), uuid4()
        path = GraphPath(node_ids=(s,), entity_ids=(s,), edge_types=(), length=0)
        # Узлы видимы в scope (meta.organization_id ∈ scope)
        s_node = _node(s, meta={"organization_id": str(org)})
        t_node = _node(t, meta={"organization_id": str(org)})
        with patch.object(GraphTraversalService, "paths", new=AsyncMock(return_value=[path])) as mock_paths:
            svc.session.execute = AsyncMock(
                side_effect=[_result(s_node), _result(t_node), _result(), _result(s_node)]
            )
            await svc.explain(s, t, organization_ids={org})

        assert mock_paths.await_args.kwargs["organization_ids"] == {org}

    @pytest.mark.asyncio
    async def test_explain_same_node(self, svc):
        """source == target → путь длины 0, overall_confidence 1.0."""
        s = uuid4()
        path = GraphPath(node_ids=(s,), entity_ids=(s,), edge_types=(), length=0)
        with patch.object(GraphTraversalService, "paths", new=AsyncMock(return_value=[path])):
            svc.session.execute = AsyncMock(
                side_effect=[_result(_node(s)), _result(_node(s)), _result(), _result(_node(s))]
            )
            result = await svc.explain(s, s)
        assert result is not None
        assert result.length == 0
        assert result.overall_confidence == DEFAULT_CONFIDENCE


# ── Q8: immutable results ──────────────────────────────────────

class TestImmutability:
    def test_entity_detail_frozen(self):
        with pytest.raises(Exception):
            EntityDetail(
                node_id=uuid4(), entity_type="client", entity_id=uuid4(),
                title="x", confidence=1.0,
            ).node_id = uuid4()

    def test_search_page_frozen(self):
        with pytest.raises(Exception):
            SearchPage().total = 5

    def test_explain_result_frozen(self):
        with pytest.raises(Exception):
            ExplainResult(source=uuid4(), target=uuid4(), path=(), length=0).length = 1

    def test_edge_provenance_frozen(self):
        p = EdgeProvenance(edge_type="REFERENCES", confidence=0.9)
        with pytest.raises(Exception):
            p.confidence = 0.1


# ── B2: org visibility boundary ────────────────────────────────

class TestOrgVisibility:
    def test_no_scope_always_visible(self, svc):
        node = _node(uuid4(), meta=None)
        assert svc._org_visible(node, None) is True
        assert svc._org_visible(node, set()) is True

    def test_missing_org_meta_invisible(self, svc):
        org = uuid4()
        assert svc._org_visible(_node(uuid4(), meta=None), {org}) is False
        assert svc._org_visible(_node(uuid4(), meta={}), {org}) is False

    def test_org_in_scope_visible(self, svc):
        org = uuid4()
        node = _node(uuid4(), meta={"organization_id": str(org)})
        assert svc._org_visible(node, {org}) is True

    def test_org_out_of_scope_invisible(self, svc):
        org_a, org_b = uuid4(), uuid4()
        node = _node(uuid4(), meta={"organization_id": str(org_a)})
        assert svc._org_visible(node, {org_b}) is False

    def test_invalid_org_uuid_invisible(self, svc):
        org = uuid4()
        node = _node(uuid4(), meta={"organization_id": "not-a-uuid"})
        assert svc._org_visible(node, {org}) is False

    def test_org_jsonb_filter_shape(self, svc):
        org = uuid4()
        expr = svc._org_jsonb_filter({org})
        sql = _sql(expr)
        assert "organization_id" in sql
        assert str(org) in sql
