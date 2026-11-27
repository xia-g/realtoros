"""D2.4 — Knowledge API: unit tests (TestClient + mock session).

Routes under test (backend/api/routes/knowledge_query.py, mounted at
/api/v1/knowledge):
- GET /search                    — KnowledgeSearchQuery → KnowledgeReadService.search()
- GET /relations                 — RelationQuery → relations()
- GET /timeline/{subject_type}/{subject_id} — TimelineQuery → timeline()
- GET /explain                   — ExplainabilityQuery → explain()
- GET /provenance/{entity_id}    — ProvenanceQuery → provenance()

Покрытие (D2.4 contract):
- каждый endpoint: 200 / 404 / 422;
- B4-пагинация {items, total, limit, offset} на search/relations/timeline;
- organization_id forwarding (org scope, ADR-005, строгий boundary);
- read-only (I15): AST-аудит routes-файла + поведенческая проверка
  (ни один write-метод session/сервиса не вызывается).

Pattern: create_app() + dependency_overrides[get_session] → AsyncMock;
сервис мокается на уровне класса (роут импортирует его лениво).
"""
from __future__ import annotations

import ast
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from backend.api.dependencies import get_session
from backend.application.knowledge import (
    EntityReference,
    ExplanationResult,
    KnowledgeReadService,
    KnowledgeSearchResult,
    KnowledgeSubject,
    PartialResultMetadata,
    ProvenanceResult,
    RelationResult,
    SubjectType,
    TimelineResult,
)
from backend.main import create_app

ORG_ID = uuid4()
ENTITY_ID = uuid4()


@pytest.fixture
def client():
    app = create_app()
    app.dependency_overrides[get_session] = lambda: AsyncMock()
    return TestClient(app)


@pytest.fixture
def client_with_session():
    """Client с общим session-mock — для поведенческой read-only проверки."""
    app = create_app()
    session = AsyncMock()
    app.dependency_overrides[get_session] = lambda: session
    return TestClient(app), session


def _subject(subject_type: SubjectType = SubjectType.ENTITY) -> KnowledgeSubject:
    return KnowledgeSubject(entity_id=ENTITY_ID, subject_type=subject_type)


def _ref(entity_id=None, subject_type=SubjectType.ENTITY) -> EntityReference:
    return EntityReference(
        entity_id=entity_id or ENTITY_ID,
        subject_type=subject_type,
        resolved_identity=str(entity_id or ENTITY_ID),
    )


def _metadata(total_count: int = 1, page: int | None = 1, page_size: int | None = 20) -> PartialResultMetadata:
    return PartialResultMetadata(
        total_count=total_count,
        correlation_id="corr-1",
        page=page,
        page_size=page_size,
    )


# ═══════════════════════════════════════════════════════════════════
# GET /search
# ═══════════════════════════════════════════════════════════════════


class TestSearchAPI:
    @patch.object(KnowledgeReadService, "search", new_callable=AsyncMock)
    def test_search_200_b4_pagination(self, mock_search, client):
        mock_search.return_value = KnowledgeSearchResult(
            entity_id=ENTITY_ID,
            subject_type=SubjectType.DEAL,
            resolved_identity=str(ENTITY_ID),
            confidence=0.95,
            relevance_score=0.9,
            metadata=_metadata(total_count=7, page=2, page_size=10),
        )
        resp = client.get(
            f"/api/v1/knowledge/search?subject_id={ENTITY_ID}&q=иван"
            f"&organization_id={ORG_ID}&page=2&page_size=10"
        )

        assert resp.status_code == 200
        data = resp.json()
        assert set(data) == {"items", "total", "limit", "offset"}
        assert data["total"] == 7
        assert data["limit"] == 10
        assert data["offset"] == 10  # (page-1) * page_size
        assert len(data["items"]) == 1
        item = data["items"][0]
        assert item["entity_id"] == str(ENTITY_ID)
        assert item["subject_type"] == "deal"
        assert item["confidence"] == pytest.approx(0.95)
        # контракт проброшен в сервис (query объект — единственный аргумент)
        query = mock_search.await_args.args[0]
        assert query.organization_id == ORG_ID
        assert query.page == 2
        assert query.page_size == 10

    @patch.object(KnowledgeReadService, "search", new_callable=AsyncMock)
    def test_search_404_not_found(self, mock_search, client):
        mock_search.return_value = None
        resp = client.get(
            f"/api/v1/knowledge/search?subject_id={ENTITY_ID}&q=иван"
            f"&organization_id={ORG_ID}"
        )
        assert resp.status_code == 404
        assert resp.json()["error"]["code"] == "NOT_FOUND"

    def test_search_422_org_scope_required(self, client):
        """organization_id обязателен (ADR-005) → 422 QUERY_VALIDATION_ERROR."""
        resp = client.get(f"/api/v1/knowledge/search?subject_id={ENTITY_ID}&q=иван")
        assert resp.status_code == 422
        assert resp.json()["error"]["code"] == "QUERY_VALIDATION_ERROR"

    def test_search_422_unknown_sort_field(self, client):
        resp = client.get(
            f"/api/v1/knowledge/search?subject_id={ENTITY_ID}&q=иван"
            f"&organization_id={ORG_ID}&sort=bogus"
        )
        assert resp.status_code == 422
        assert resp.json()["error"]["code"] == "QUERY_VALIDATION_ERROR"

    @patch.object(KnowledgeReadService, "search", new_callable=AsyncMock)
    def test_search_forwards_org_scope(self, mock_search, client):
        org = uuid4()
        mock_search.return_value = KnowledgeSearchResult(
            entity_id=ENTITY_ID,
            subject_type=SubjectType.ENTITY,
            resolved_identity=str(ENTITY_ID),
            confidence=0.8,
            relevance_score=0.8,
            metadata=_metadata(total_count=1),
        )
        client.get(
            f"/api/v1/knowledge/search?subject_id={ENTITY_ID}&q=иван&organization_id={org}"
        )
        assert mock_search.await_args.args[0].organization_id == org


# ═══════════════════════════════════════════════════════════════════
# GET /relations
# ═══════════════════════════════════════════════════════════════════


class TestRelationsAPI:
    @patch.object(KnowledgeReadService, "relations", new_callable=AsyncMock)
    def test_relations_200_b4_pagination(self, mock_relations, client):
        mock_relations.return_value = RelationResult(
            source=_ref(),
            target=_ref(entity_id=uuid4(), subject_type=SubjectType.DOCUMENT),
            edge_type="REFERENCES",
            confidence=0.85,
            metadata=_metadata(total_count=3),
        )
        resp = client.get(
            f"/api/v1/knowledge/relations?source_id={ENTITY_ID}"
            f"&organization_id={ORG_ID}&edge_types=REFERENCES,SAME_AS"
        )

        assert resp.status_code == 200
        data = resp.json()
        assert set(data) == {"items", "total", "limit", "offset"}
        assert data["total"] == 3
        assert data["limit"] == 100  # default limit
        assert data["offset"] == 0
        assert len(data["items"]) == 1
        assert data["items"][0]["edge_type"] == "REFERENCES"
        query = mock_relations.await_args.args[0]
        assert query.organization_id == ORG_ID
        assert query.edge_types == ("REFERENCES", "SAME_AS")

    @patch.object(KnowledgeReadService, "relations", new_callable=AsyncMock)
    def test_relations_404_not_found(self, mock_relations, client):
        mock_relations.return_value = None
        resp = client.get(
            f"/api/v1/knowledge/relations?source_id={ENTITY_ID}&organization_id={ORG_ID}"
        )
        assert resp.status_code == 404
        assert resp.json()["error"]["code"] == "NOT_FOUND"

    def test_relations_422_org_scope_required(self, client):
        resp = client.get(f"/api/v1/knowledge/relations?source_id={ENTITY_ID}")
        assert resp.status_code == 422
        assert resp.json()["error"]["code"] == "QUERY_VALIDATION_ERROR"

    def test_relations_422_unknown_edge_type(self, client):
        resp = client.get(
            f"/api/v1/knowledge/relations?source_id={ENTITY_ID}"
            f"&organization_id={ORG_ID}&edge_types=NOT_AN_EDGE"
        )
        assert resp.status_code == 422
        assert resp.json()["error"]["code"] == "QUERY_VALIDATION_ERROR"

    @patch.object(KnowledgeReadService, "relations", new_callable=AsyncMock)
    def test_relations_forwards_org_scope(self, mock_relations, client):
        org = uuid4()
        mock_relations.return_value = RelationResult(
            source=_ref(),
            target=_ref(entity_id=uuid4()),
            edge_type="SAME_AS",
            confidence=0.7,
            metadata=_metadata(total_count=1),
        )
        client.get(
            f"/api/v1/knowledge/relations?source_id={ENTITY_ID}&organization_id={org}"
        )
        assert mock_relations.await_args.args[0].organization_id == org


# ═══════════════════════════════════════════════════════════════════
# GET /timeline/{subject_type}/{subject_id}
# ═══════════════════════════════════════════════════════════════════


class TestTimelineAPI:
    @patch.object(KnowledgeReadService, "timeline", new_callable=AsyncMock)
    def test_timeline_200_b4_pagination(self, mock_timeline, client):
        mock_timeline.return_value = TimelineResult(
            entity_id=ENTITY_ID,
            subject_type=SubjectType.DEAL,
            resolved_identity=str(ENTITY_ID),
            events=(
                {
                    "type": "knowledge.revision",
                    "at": "2026-08-01T12:00:00+00:00",
                    "revision_id": "rev-1",
                    "revision_number": 1,
                    "source_document_id": "doc-1",
                },
                {
                    "type": "knowledge.revision",
                    "at": "2026-08-02T12:00:00+00:00",
                    "revision_id": "rev-2",
                    "revision_number": 2,
                    "source_document_id": "doc-2",
                },
            ),
            metadata=_metadata(total_count=2),
        )
        resp = client.get(
            f"/api/v1/knowledge/timeline/deal/{ENTITY_ID}?organization_id={ORG_ID}&limit=10"
        )

        assert resp.status_code == 200
        data = resp.json()
        assert set(data) == {"items", "total", "limit", "offset"}
        assert data["total"] == 2
        assert data["limit"] == 10
        assert data["offset"] == 0
        assert len(data["items"]) == 2
        assert data["items"][0]["revision_id"] == "rev-1"
        assert data["items"][0]["type"] == "knowledge.revision"
        query = mock_timeline.await_args.args[0]
        assert query.organization_id == ORG_ID
        assert query.subject.entity_id == ENTITY_ID
        assert query.subject.subject_type is SubjectType.DEAL

    @patch.object(KnowledgeReadService, "timeline", new_callable=AsyncMock)
    def test_timeline_404_no_events(self, mock_timeline, client):
        mock_timeline.return_value = TimelineResult(
            entity_id=ENTITY_ID,
            subject_type=SubjectType.DEAL,
            resolved_identity=str(ENTITY_ID),
            events=(),
            metadata=_metadata(total_count=0),
        )
        resp = client.get(
            f"/api/v1/knowledge/timeline/deal/{ENTITY_ID}?organization_id={ORG_ID}"
        )
        assert resp.status_code == 404
        assert resp.json()["error"]["code"] == "NOT_FOUND"

    def test_timeline_422_org_scope_required(self, client):
        resp = client.get(f"/api/v1/knowledge/timeline/deal/{ENTITY_ID}")
        assert resp.status_code == 422
        assert resp.json()["error"]["code"] == "QUERY_VALIDATION_ERROR"

    def test_timeline_422_invalid_subject_type(self, client):
        resp = client.get(
            f"/api/v1/knowledge/timeline/bogus/{ENTITY_ID}?organization_id={ORG_ID}"
        )
        assert resp.status_code == 422
        assert resp.json()["error"]["code"] == "QUERY_VALIDATION_ERROR"

    @patch.object(KnowledgeReadService, "timeline", new_callable=AsyncMock)
    def test_timeline_forwards_org_scope(self, mock_timeline, client):
        org = uuid4()
        mock_timeline.return_value = TimelineResult(
            entity_id=ENTITY_ID,
            subject_type=SubjectType.DEAL,
            resolved_identity=str(ENTITY_ID),
            events=({"type": "knowledge.revision", "revision_id": "r1", "revision_number": 1, "source_document_id": "d1"},),
            metadata=_metadata(total_count=1),
        )
        client.get(f"/api/v1/knowledge/timeline/deal/{ENTITY_ID}?organization_id={org}")
        assert mock_timeline.await_args.args[0].organization_id == org


# ═══════════════════════════════════════════════════════════════════
# GET /explain
# ═══════════════════════════════════════════════════════════════════


class TestExplainAPI:
    @patch.object(KnowledgeReadService, "explain", new_callable=AsyncMock)
    def test_explain_200(self, mock_explain, client):
        target_id = uuid4()
        mock_explain.return_value = ExplanationResult(
            source=_ref(),
            target=_ref(entity_id=target_id),
            reasoning_steps=(
                {
                    "step": "REFERENCES",
                    "source_node_id": str(ENTITY_ID),
                    "target_node_id": str(target_id),
                    "edge_type": "REFERENCES",
                    "confidence": 0.9,
                    "strategy": "builder",
                    "source_event": "entity.resolved",
                    "source_document_id": "doc-1",
                    "evidence": {"shared": ["client"]},
                },
            ),
            confidence=0.9,
            metadata=_metadata(total_count=1),
        )
        resp = client.get(
            f"/api/v1/knowledge/explain?source={ENTITY_ID}&target={target_id}"
            f"&organization_id={ORG_ID}"
        )

        assert resp.status_code == 200
        data = resp.json()
        assert data["source"]["entity_id"] == str(ENTITY_ID)
        assert data["target"]["entity_id"] == str(target_id)
        assert data["confidence"] == pytest.approx(0.9)
        assert len(data["reasoning_steps"]) == 1
        assert data["reasoning_steps"][0]["edge_type"] == "REFERENCES"
        query = mock_explain.await_args.args[0]
        assert query.organization_id == ORG_ID
        assert query.source.entity_id == ENTITY_ID
        assert query.target.entity_id == target_id

    @patch.object(KnowledgeReadService, "explain", new_callable=AsyncMock)
    def test_explain_404_no_path(self, mock_explain, client):
        mock_explain.return_value = None
        resp = client.get(
            f"/api/v1/knowledge/explain?source={ENTITY_ID}&target={uuid4()}"
            f"&organization_id={ORG_ID}"
        )
        assert resp.status_code == 404
        assert resp.json()["error"]["code"] == "NOT_FOUND"

    def test_explain_422_org_scope_required(self, client):
        resp = client.get(
            f"/api/v1/knowledge/explain?source={ENTITY_ID}&target={uuid4()}"
        )
        assert resp.status_code == 422
        assert resp.json()["error"]["code"] == "QUERY_VALIDATION_ERROR"

    @patch.object(KnowledgeReadService, "explain", new_callable=AsyncMock)
    def test_explain_forwards_org_scope(self, mock_explain, client):
        org = uuid4()
        mock_explain.return_value = ExplanationResult(
            source=_ref(),
            target=_ref(entity_id=uuid4()),
            reasoning_steps=(),
            confidence=0.5,
            metadata=_metadata(total_count=0),
        )
        client.get(
            f"/api/v1/knowledge/explain?source={ENTITY_ID}&target={uuid4()}&organization_id={org}"
        )
        assert mock_explain.await_args.args[0].organization_id == org


# ═══════════════════════════════════════════════════════════════════
# GET /provenance/{entity_id}
# ═══════════════════════════════════════════════════════════════════


class TestProvenanceAPI:
    @patch.object(KnowledgeReadService, "provenance", new_callable=AsyncMock)
    def test_provenance_200(self, mock_provenance, client):
        mock_provenance.return_value = ProvenanceResult(
            entity_id=ENTITY_ID,
            events=(
                {
                    "edge_type": "REFERENCES",
                    "confidence": 0.9,
                    "strategy": "builder",
                    "source_event": "entity.resolved",
                    "source_document_id": "doc-1",
                    "evidence": {"shared": ["organization"]},
                },
            ),
            metadata=_metadata(total_count=1),
        )
        resp = client.get(f"/api/v1/knowledge/provenance/{ENTITY_ID}?organization_id={ORG_ID}")

        assert resp.status_code == 200
        data = resp.json()
        assert data["entity_id"] == str(ENTITY_ID)
        assert len(data["events"]) == 1
        assert data["events"][0]["edge_type"] == "REFERENCES"
        query = mock_provenance.await_args.args[0]
        assert query.organization_id == ORG_ID
        assert query.entity_id == ENTITY_ID

    @patch.object(KnowledgeReadService, "provenance", new_callable=AsyncMock)
    def test_provenance_404_no_events(self, mock_provenance, client):
        mock_provenance.return_value = ProvenanceResult(
            entity_id=ENTITY_ID,
            events=(),
            metadata=_metadata(total_count=0),
        )
        resp = client.get(f"/api/v1/knowledge/provenance/{ENTITY_ID}?organization_id={ORG_ID}")
        assert resp.status_code == 404
        assert resp.json()["error"]["code"] == "NOT_FOUND"

    def test_provenance_422_org_scope_required(self, client):
        resp = client.get(f"/api/v1/knowledge/provenance/{ENTITY_ID}")
        assert resp.status_code == 422
        assert resp.json()["error"]["code"] == "QUERY_VALIDATION_ERROR"

    @patch.object(KnowledgeReadService, "provenance", new_callable=AsyncMock)
    def test_provenance_forwards_org_scope(self, mock_provenance, client):
        org = uuid4()
        mock_provenance.return_value = ProvenanceResult(
            entity_id=ENTITY_ID,
            events=({"edge_type": "SAME_AS", "confidence": 0.7},),
            metadata=_metadata(total_count=1),
        )
        client.get(f"/api/v1/knowledge/provenance/{ENTITY_ID}?organization_id={org}")
        assert mock_provenance.await_args.args[0].organization_id == org


# ═══════════════════════════════════════════════════════════════════
# Read-only (I15)
# ═══════════════════════════════════════════════════════════════════

_ROUTES_FILE = Path(__file__).resolve().parents[3] / "api" / "routes" / "knowledge_query.py"


def test_routes_source_is_read_only_ast():
    """AST-аудит: routes-файл не содержит write-side импортов и SQL DML."""
    source = _ROUTES_FILE.read_text(encoding="utf-8")
    tree = ast.parse(source)

    forbidden_imports = ("graph_edge", "edge_writer", "writer", "graph_lifecycle")
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            names = [a.name for a in node.names]
            joined = " ".join(names).lower()
            assert not any(f in joined for f in forbidden_imports), (
                f"write-side import in routes: {joined}"
            )

    for literal in ("INSERT INTO", "UPDATE ", "DELETE FROM", "UPSERT", "session.add", ".commit(", ".flush(", ".delete("):
        assert literal not in source, f"write SQL/effect literal in routes: {literal!r}"


class TestReadOnlyBehavior:
    @patch.object(KnowledgeReadService, "search", new_callable=AsyncMock)
    @patch.object(KnowledgeReadService, "relations", new_callable=AsyncMock)
    @patch.object(KnowledgeReadService, "timeline", new_callable=AsyncMock)
    @patch.object(KnowledgeReadService, "explain", new_callable=AsyncMock)
    @patch.object(KnowledgeReadService, "provenance", new_callable=AsyncMock)
    def test_all_endpoints_never_write(
        self,
        mock_provenance,
        mock_explain,
        mock_timeline,
        mock_relations,
        mock_search,
        client_with_session,
    ):
        client, session = client_with_session

        mock_search.return_value = KnowledgeSearchResult(
            entity_id=ENTITY_ID, subject_type=SubjectType.ENTITY,
            resolved_identity=str(ENTITY_ID), confidence=0.9, relevance_score=0.9,
            metadata=_metadata(total_count=1),
        )
        mock_relations.return_value = RelationResult(
            source=_ref(), target=_ref(entity_id=uuid4()),
            edge_type="REFERENCES", confidence=0.8, metadata=_metadata(total_count=1),
        )
        mock_timeline.return_value = TimelineResult(
            entity_id=ENTITY_ID, subject_type=SubjectType.ENTITY,
            resolved_identity=str(ENTITY_ID),
            events=({"type": "knowledge.revision", "revision_id": "r1", "revision_number": 1, "source_document_id": "d1"},),
            metadata=_metadata(total_count=1),
        )
        mock_explain.return_value = ExplanationResult(
            source=_ref(), target=_ref(entity_id=uuid4()),
            reasoning_steps=(), confidence=0.5, metadata=_metadata(total_count=0),
        )
        mock_provenance.return_value = ProvenanceResult(
            entity_id=ENTITY_ID,
            events=({"edge_type": "SAME_AS", "confidence": 0.7},),
            metadata=_metadata(total_count=1),
        )

        target_id = uuid4()
        assert client.get(
            f"/api/v1/knowledge/search?subject_id={ENTITY_ID}&q=иван&organization_id={ORG_ID}"
        ).status_code == 200
        assert client.get(
            f"/api/v1/knowledge/relations?source_id={ENTITY_ID}&organization_id={ORG_ID}"
        ).status_code == 200
        assert client.get(
            f"/api/v1/knowledge/timeline/entity/{ENTITY_ID}?organization_id={ORG_ID}"
        ).status_code == 200
        assert client.get(
            f"/api/v1/knowledge/explain?source={ENTITY_ID}&target={target_id}&organization_id={ORG_ID}"
        ).status_code == 200
        assert client.get(
            f"/api/v1/knowledge/provenance/{ENTITY_ID}?organization_id={ORG_ID}"
        ).status_code == 200

        # Ни один write-метод session (инжектированной в сервис) не вызван.
        for attr in ("add", "add_all", "commit", "flush", "delete"):
            method = getattr(session, attr)
            assert not method.called, f"session.{attr} called — routes must be read-only (I15)"

        # execute допустим только для read-only SQL. RLS-контекст привязан
        # через SELECT app.bind_session(...) — это не запись.
        for call in session.execute.call_args_list:
            sql = str(call.args[0]).strip().lstrip("(").upper()
            assert sql.startswith("SELECT"), (
                f"write SQL through session.execute — routes must be read-only "
                f"(I15): {sql[:80]}"
            )
