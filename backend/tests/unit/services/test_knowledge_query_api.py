"""API tests for Wave D Knowledge Query routes (D1 + pagination).

Routes under test (all in backend/api/routes/knowledge.py, mounted at
/api/v1/knowledge):
- GET /entities/{entity_id}            — entity detail (confidence + provenance)
- GET /related                         — C1 pagination (offset/total)
- GET /traverse/neighbors, /paths      — C3 pagination (offset/total)
- organization_id query param          — multi-tenant scope (ADR-005/B2)

Note: Wave D D2 (/search) and D3 (/explain) routes were superseded by the
D2.4 Knowledge API (backend/api/routes/knowledge_query.py, D2.2/D2.3
contracts) — see backend/tests/unit/knowledge/test_knowledge_api.py.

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
    KnowledgeQueryService,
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


