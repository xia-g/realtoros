"""API tests for Wave D Knowledge Query routes (D1/D2/D3 + pagination).

Routes under test (all in backend/api/routes/knowledge.py, mounted at
/api/v1/knowledge):
- GET /entities/{entity_id}            — entity detail (confidence + provenance)
- GET /search                          — graph search (B4 pagination format)
- GET /related                         — C1 pagination (offset/total)
- GET /traverse/neighbors, /paths      — C3 pagination (offset/total)
- GET /explain                         — why two entities are connected
- organization_id query param          — multi-tenant scope (ADR-005/B2)

Pattern: TestClient + app.dependency_overrides[get_session] → AsyncMock;
service methods patched at class level (routes import them lazily).
"""
from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from backend.api.dependencies import get_session
from backend.main import create_app
from backend.services.knowledge.cross_document_intelligence import (
    CrossDocumentIntelligenceService,
    DuplicateDocument,
    RelatedDeal,
    RelatedDocument,
)
from backend.services.knowledge.graph_traversal import (
    GraphNeighbor,
    GraphPath,
    GraphTraversalService,
)
from backend.services.knowledge.knowledge_query import (
    EdgeProvenance,
    EntityDetail,
    ExplainEdge,
    ExplainNode,
    ExplainResult,
    KnowledgeQueryService,
    SearchHit,
    SearchPage,
)


@pytest.fixture
def client():
    app = create_app()
    app.dependency_overrides[get_session] = lambda: AsyncMock()
    return TestClient(app)


def _detail() -> EntityDetail:
    return EntityDetail(
        node_id=uuid4(),
        entity_type="client",
        entity_id=uuid4(),
        title="Иван Петров",
        confidence=0.95,
        provenance=(
            EdgeProvenance(
                edge_type="BELONGS_TO",
                confidence=0.95,
                strategy="enrichment",
                source_event="entity.resolved",
                source_document_id="doc-1",
                evidence={"shared": ["organization"]},
            ),
            EdgeProvenance(
                edge_type="REFERENCES",
                confidence=0.9,
                strategy="builder",
                source_event=None,
                source_document_id=None,
                evidence=None,
            ),
        ),
        created_at=datetime(2026, 8, 1, tzinfo=timezone.utc),
    )


# ── D1: GET /entities/{entity_id} ──────────────────────────────

class TestEntityDetailAPI:
    @patch.object(KnowledgeQueryService, "get_entity", new_callable=AsyncMock)
    def test_get_entity_200(self, mock_get_entity, client):
        detail = _detail()
        mock_get_entity.return_value = detail
        resp = client.get(f"/api/v1/knowledge/entities/{detail.entity_id}")

        assert resp.status_code == 200
        data = resp.json()
        assert data["node_id"] == str(detail.node_id)
        assert data["entity_type"] == "client"
        assert data["title"] == "Иван Петров"
        assert data["confidence"] == pytest.approx(0.95)
        assert data["edge_count"] == 2
        assert data["created_at"] is not None
        assert len(data["provenance"]) == 2
        p0 = data["provenance"][0]
        assert p0["edge_type"] == "BELONGS_TO"
        assert p0["strategy"] == "enrichment"
        assert p0["source_event"] == "entity.resolved"
        assert p0["source_document_id"] == "doc-1"

    @patch.object(KnowledgeQueryService, "get_entity", new_callable=AsyncMock)
    def test_get_entity_404(self, mock_get_entity, client):
        mock_get_entity.return_value = None
        resp = client.get(f"/api/v1/knowledge/entities/{uuid4()}")
        assert resp.status_code == 404

    @patch.object(KnowledgeQueryService, "get_entity", new_callable=AsyncMock)
    def test_get_entity_forwards_org_scope(self, mock_get_entity, client):
        detail = _detail()
        mock_get_entity.return_value = detail
        org = uuid4()
        resp = client.get(
            f"/api/v1/knowledge/entities/{detail.entity_id}?organization_id={org}"
        )
        assert resp.status_code == 200
        assert mock_get_entity.await_args.kwargs["organization_ids"] == {org}

    @patch.object(KnowledgeQueryService, "get_entity", new_callable=AsyncMock)
    def test_get_entity_forwards_entity_type(self, mock_get_entity, client):
        detail = _detail()
        mock_get_entity.return_value = detail
        client.get(
            f"/api/v1/knowledge/entities/{detail.entity_id}?entity_type=client"
        )
        assert mock_get_entity.await_args.kwargs["entity_type"] == "client"

    def test_get_entity_invalid_org_scope_422(self, client):
        resp = client.get(
            f"/api/v1/knowledge/entities/{uuid4()}?organization_id=not-a-uuid"
        )
        assert resp.status_code == 422
        assert "Invalid organization_id" in resp.json()["detail"]


# ── D2: GET /search ────────────────────────────────────────────

class TestSearchAPI:
    @patch.object(KnowledgeQueryService, "search", new_callable=AsyncMock)
    def test_search_200(self, mock_search, client):
        nid, eid = uuid4(), uuid4()
        mock_search.return_value = SearchPage(
            items=(
                SearchHit(
                    node_id=nid, entity_type="client", entity_id=eid,
                    title="Иван Петров", confidence=0.9,
                    created_at=datetime(2026, 8, 1, tzinfo=timezone.utc),
                ),
            ),
            total=1,
            limit=20,
            offset=0,
        )
        resp = client.get("/api/v1/knowledge/search?q=Иван")

        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] == 1
        assert data["limit"] == 20
        assert data["offset"] == 0
        assert data["items"][0]["node_id"] == str(nid)
        assert data["items"][0]["confidence"] == pytest.approx(0.9)

    @patch.object(KnowledgeQueryService, "search", new_callable=AsyncMock)
    def test_search_forwards_filters(self, mock_search, client):
        mock_search.return_value = SearchPage()
        org = uuid4()
        resp = client.get(
            "/api/v1/knowledge/search"
            f"?q=квартира&type=property&min_confidence=0.8&organization_id={org}"
            "&date_from=2026-07-01&date_to=2026-08-01&limit=5&offset=10&sort=title"
        )
        assert resp.status_code == 200
        kwargs = mock_search.await_args.kwargs
        assert mock_search.await_args.args[0] == "квартира"  # query — positional
        assert kwargs["entity_type"] == "property"
        assert kwargs["min_confidence"] == pytest.approx(0.8)
        assert kwargs["organization_ids"] == {org}
        assert str(kwargs["date_from"]) == "2026-07-01"
        assert str(kwargs["date_to"]) == "2026-08-01"
        assert kwargs["limit"] == 5
        assert kwargs["offset"] == 10
        assert kwargs["sort"] == "title"

    def test_search_invalid_sort_422(self, client):
        resp = client.get("/api/v1/knowledge/search?q=x&sort=bogus")
        assert resp.status_code == 422

    def test_search_limit_validation_422(self, client):
        resp = client.get("/api/v1/knowledge/search?q=x&limit=500")
        assert resp.status_code == 422

    def test_search_min_confidence_validation_422(self, client):
        resp = client.get("/api/v1/knowledge/search?q=x&min_confidence=1.5")
        assert resp.status_code == 422


# ── C1 /related pagination ─────────────────────────────────────

class TestRelatedPaginationAPI:
    @patch.object(CrossDocumentIntelligenceService, "related_documents", new_callable=AsyncMock)
    @patch.object(CrossDocumentIntelligenceService, "duplicate_documents", new_callable=AsyncMock)
    def test_related_pagination(self, mock_duplicates, mock_related, client):
        doc_id = uuid4()
        related = [
            RelatedDocument(document_id=uuid4(), title=f"Doc {i}",
                            document_type="contract", shared_via=("client",),
                            strength=1.0)
            for i in range(3)
        ]
        duplicates = [
            DuplicateDocument(document_id=uuid4(), title="Dup",
                              document_type="contract", match_type="file_hash",
                              confidence=1.0)
        ]
        mock_related.return_value = related
        mock_duplicates.return_value = duplicates

        resp = client.get(f"/api/v1/knowledge/related?entity_id={doc_id}&limit=2&offset=1")

        assert resp.status_code == 200
        data = resp.json()
        # offset=1 → только 2-й и 3-й related (после среза)
        assert len(data["related_documents"]) == 2
        assert data["related_total"] == 3
        assert data["duplicates_total"] == 1
        assert data["total"] == 3
        assert data["limit"] == 2
        assert data["offset"] == 1
        # Сервис получает limit + offset (страница за срезом)
        assert mock_related.await_args.args[1] == 3
        assert mock_duplicates.await_args.args[1] == 3

    @patch.object(CrossDocumentIntelligenceService, "related_deals", new_callable=AsyncMock)
    def test_related_deals_pagination(self, mock_deals, client):
        deal_id = uuid4()
        deals = [
            RelatedDeal(deal_id=uuid4(), title=f"Deal {i}",
                        shared_via=("client",), strength=1.5)
            for i in range(3)
        ]
        mock_deals.return_value = deals

        resp = client.get(
            f"/api/v1/knowledge/related?entity_id={deal_id}"
            "&entity_type=client&limit=1&offset=2"
        )

        assert resp.status_code == 200
        data = resp.json()
        assert data["entity_type"] == "client"
        assert len(data["related_deals"]) == 1
        assert data["total"] == 3
        assert data["offset"] == 2
        # related_deals(entity_type, entity_id, limit=limit+offset)
        assert mock_deals.await_args.args[0] == "client"
        assert mock_deals.await_args.args[2] == 3


# ── C3 traverse pagination ─────────────────────────────────────

class TestTraversePaginationAPI:
    @patch.object(GraphTraversalService, "neighbors", new_callable=AsyncMock)
    def test_neighbors_pagination(self, mock_neighbors, client):
        eid = uuid4()
        neighbors = [
            GraphNeighbor(node_id=uuid4(), entity_type="client", entity_id=uuid4(),
                          title=f"N{i}", edge_type="REFERENCES", direction="outgoing",
                          confidence=0.9, depth=1)
            for i in range(4)
        ]
        mock_neighbors.return_value = neighbors

        resp = client.get(
            f"/api/v1/knowledge/traverse/neighbors?entity_id={eid}&limit=2&offset=1"
        )

        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] == 4
        assert data["limit"] == 2
        assert data["offset"] == 1
        assert len(data["neighbors"]) == 2

    @patch.object(GraphTraversalService, "neighbors", new_callable=AsyncMock)
    def test_neighbors_forwards_org_scope(self, mock_neighbors, client):
        eid, org = uuid4(), uuid4()
        mock_neighbors.return_value = []
        client.get(
            f"/api/v1/knowledge/traverse/neighbors?entity_id={eid}&organization_id={org}"
        )
        assert mock_neighbors.await_args.kwargs["organization_ids"] == {org}

    @patch.object(GraphTraversalService, "paths", new_callable=AsyncMock)
    def test_paths_pagination(self, mock_paths, client):
        s, t = uuid4(), uuid4()
        paths = [
            GraphPath(node_ids=(s, uuid4(), t), entity_ids=(s, uuid4(), t),
                      edge_types=("REFERENCES",), length=2)
            for _ in range(3)
        ]
        mock_paths.return_value = paths

        resp = client.get(
            f"/api/v1/knowledge/traverse/paths?source={s}&target={t}&limit=1&offset=1"
        )

        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] == 3
        assert data["limit"] == 1
        assert data["offset"] == 1
        assert len(data["paths"]) == 1

    def test_traverse_neighbors_validation_422(self, client):
        resp = client.get(
            f"/api/v1/knowledge/traverse/neighbors?entity_id={uuid4()}&depth=9"
        )
        assert resp.status_code == 422


# ── D3: GET /explain ───────────────────────────────────────────

class TestExplainAPI:
    @patch.object(KnowledgeQueryService, "explain", new_callable=AsyncMock)
    def test_explain_200(self, mock_explain, client):
        s, m, t = uuid4(), uuid4(), uuid4()
        mock_explain.return_value = ExplainResult(
            source=s,
            target=t,
            path=((str(s), str(m), str(t)), (str(s), str(m), str(t)),
                  ("REFERENCES", "PARTICIPATES_IN")),
            length=2,
            edges=(
                ExplainEdge(source_node_id=s, target_node_id=m,
                            edge_type="REFERENCES", confidence=0.9,
                            strategy="builder"),
                ExplainEdge(source_node_id=m, target_node_id=t,
                            edge_type="PARTICIPATES_IN", confidence=0.7,
                            strategy="enrichment", source_event="entity.resolved"),
            ),
            nodes=(
                ExplainNode(node_id=s, entity_type="client", entity_id=s,
                            title="Исток"),
            ),
            overall_confidence=0.7,
        )
        resp = client.get(f"/api/v1/knowledge/explain?source={s}&target={t}")

        assert resp.status_code == 200
        data = resp.json()
        assert data["source"] == str(s)
        assert data["target"] == str(t)
        assert data["length"] == 2
        assert data["overall_confidence"] == pytest.approx(0.7)
        assert data["path"]["node_ids"] == [str(s), str(m), str(t)]
        assert len(data["edges"]) == 2
        assert data["edges"][1]["provenance"]["source_event"] == "entity.resolved"
        assert data["nodes"][0]["title"] == "Исток"

    @patch.object(KnowledgeQueryService, "explain", new_callable=AsyncMock)
    def test_explain_404_no_path(self, mock_explain, client):
        mock_explain.return_value = None
        resp = client.get(
            f"/api/v1/knowledge/explain?source={uuid4()}&target={uuid4()}"
        )
        assert resp.status_code == 404

    @patch.object(KnowledgeQueryService, "explain", new_callable=AsyncMock)
    def test_explain_requires_params(self, mock_explain, client):
        resp = client.get("/api/v1/knowledge/explain")
        assert resp.status_code == 422
        mock_explain.assert_not_awaited()
