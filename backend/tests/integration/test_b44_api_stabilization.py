"""B4.4 — API Stabilization integration tests.

Covers three verified bugs found in the B4.4 audit:

1. documents.py route ordering — ``GET /{doc_id}`` shadowed ``GET /list``
   (``/api/v1/documents/list`` returned 404 "Document not found").
2. organizations_v2.py pagination — list returned ``{organizations, total,
   page, page_size}`` instead of the frozen B4 contract
   ``{items, total, limit, offset}`` (freeze v4 §4.2).
3. deal_workflow.py advance mapping — ``status``/``lifecycle_stage`` were
   mapped from the playbook stage key/name instead of the canonical
   ``deal.status`` / ``deal.lifecycle_stage``.

Pattern (as test_knowledge_query_api.py): create_app() + dependency
overrides → AsyncMock; service methods patched at class level.
Document routes use a fake sync repository injected via
``backend.api.routes.documents._get_repo``.
"""
from __future__ import annotations

import time
from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from backend.api.deals import get_deal_service as deals_get_deal_service
from backend.api.dependencies import get_session
from backend.api.routes.organizations_v2 import get_org_service as orgs_get_org_service
from backend.application.deal_application_service import DealApplicationService
from backend.application.dto import DealResponse, PaginatedDealResponse
from backend.application.organization_application_service import (
    OrganizationApplicationService,
    OrganizationResponse,
)
from backend.application.query.models import EntityType, SearchItem, SearchResult
from backend.application.query.universal_search import UniversalSearchService
from backend.application.workflow_application_service import (
    WorkflowApplicationService,
    WorkflowCheckpoint,
    WorkflowResponse,
    WorkflowSLA,
    WorkflowStage,
)
from backend.core.exceptions import NotFoundError
from backend.main import create_app
from backend.services.document_lifecycle import Document


# ═══════════════════════════════════════════════════════════════════
# Fixtures & helpers
# ═══════════════════════════════════════════════════════════════════


@pytest.fixture
def client():
    app = create_app()
    app.dependency_overrides[get_session] = lambda: AsyncMock()
    # Deal routes fall back to the real legacy session unless the whole
    # dependency is overridden (AsyncMock is not an AsyncSession).
    app.dependency_overrides[deals_get_deal_service] = lambda: DealApplicationService(
        session=AsyncMock()
    )
    # Org routes lazily import compliance.api.di at request time, which
    # re-executes compliance tables under a second module identity and
    # collides with backend/models/__init__ registration (InvalidRequestError).
    # Override the dependency to keep requests free of the dual import.
    app.dependency_overrides[orgs_get_org_service] = lambda: OrganizationApplicationService(
        repo=AsyncMock()
    )
    return TestClient(app)


def _deal_response() -> DealResponse:
    return DealResponse(
        id=str(uuid4()),
        deal_type="purchase",
        status="initiated",
        lifecycle_stage="deal_candidate",
        title="Покупка квартиры",
        price=5000000.0,
        price_currency="RUB",
        organization_id=str(uuid4()),
    )


def _org_response() -> OrganizationResponse:
    return OrganizationResponse(
        organization_id=str(uuid4()),
        name="ООО Ромашка",
        entity_type="legal",
        inn="7701234567",
        tax_regime="osn",
        has_employees=False,
        has_vat=False,
        region_code="77",
        region_system="okato",
        reporting_period="yearly",
        version=1,
        status="active",
    )


def _workflow_response() -> WorkflowResponse:
    return WorkflowResponse(
        deal_id=str(uuid4()),
        status="verification",  # canonical deal.status after advancement
        lifecycle_stage="document_review",  # canonical deal.lifecycle_stage
        current_stage=WorkflowStage(
            key="DOCUMENT_COLLECTION", name="Сбор документов", sequence=1
        ),
        checkpoints=[
            WorkflowCheckpoint(
                key="document_verification",
                label="Проверка документов",
                is_completed=True,
            )
        ],
        sla=WorkflowSLA(
            due_date="2026-08-10T00:00:00+00:00",
            status="active",
            progress=50.0,
        ),
        next_stages=[
            WorkflowStage(key="BANK_APPROVAL", name="Одобрение банка", sequence=2)
        ],
        allowed_next_status=["mortgage", "registration"],
    )


def _doc(doc_id: str | None = None, status: str = "UPLOADED") -> Document:
    return Document(
        document_id=doc_id or str(uuid4()),
        organization_id="org-1",
        uploaded_by="user-1",
        uploaded_at=datetime(2026, 8, 1, tzinfo=timezone.utc),
        status=status,
        pipeline_stage="intake",
        original_filename="test.pdf",
        mime_type="application/pdf",
        page_count=1,
        size_bytes=10,
        checksum="abc123",
        metadata={},
        profile={},
    )


class _FakeDocCursor:
    def __init__(self, rows):
        self._rows = rows

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        pass

    def fetchall(self):
        return self._rows


class _FakeDocConn:
    def __init__(self, rows):
        self._rows = rows

    def cursor(self, cursor_factory=None):
        return _FakeDocCursor(self._rows)

    def close(self):
        pass

    def commit(self):
        pass

    def rollback(self):
        pass


class _FakeDocRepo:
    """Minimal stand-in for DocumentRepository (routes call _get_repo())."""

    def __init__(self, docs=(), rows=()):
        self._docs = list(docs)
        self._rows = list(rows)
        self.saved = []

    def get(self, doc_id):
        return next((d for d in self._docs if d.document_id == doc_id), None)

    def list_by_status(self, status):
        return [d for d in self._docs if d.status == status]

    def save(self, doc, conn=None):
        self.saved.append(doc)

    def _connect(self):
        return _FakeDocConn(self._rows)


def _row(doc: Document) -> dict:
    """RealDictCursor-style row for the raw-SQL /list path."""
    return {
        "document_id": doc.document_id,
        "organization_id": doc.organization_id,
        "uploaded_by": doc.uploaded_by,
        "uploaded_at": doc.uploaded_at,
        "status": doc.status,
        "pipeline_stage": doc.pipeline_stage,
        "original_filename": doc.original_filename,
        "mime_type": doc.mime_type,
        "page_count": doc.page_count,
        "size_bytes": doc.size_bytes,
        "checksum": doc.checksum,
        "metadata": doc.metadata,
        "profile": doc.profile,
        "created_at": doc.uploaded_at,
        "updated_at": doc.uploaded_at,
    }


# ═══════════════════════════════════════════════════════════════════
# Deals — list / get / 404
# ═══════════════════════════════════════════════════════════════════


class TestDealsAPI:
    @patch.object(DealApplicationService, "list_deals", new_callable=AsyncMock)
    def test_list_deals_200_b4_format(self, mock_list, client):
        deal = _deal_response()
        mock_list.return_value = PaginatedDealResponse(
            items=[deal], total=1, limit=20, offset=0
        )

        resp = client.get("/api/v1/deals")

        assert resp.status_code == 200
        data = resp.json()
        assert set(data) == {"items", "total", "limit", "offset"}
        assert data["total"] == 1
        assert data["limit"] == 20
        assert data["offset"] == 0
        assert data["items"][0]["id"] == deal.id
        assert data["items"][0]["status"] == "initiated"
        assert data["items"][0]["lifecycle_stage"] == "deal_candidate"

    @patch.object(DealApplicationService, "get_deal", new_callable=AsyncMock)
    def test_get_deal_200(self, mock_get, client):
        deal = _deal_response()
        mock_get.return_value = deal

        resp = client.get(f"/api/v1/deals/{deal.id}")

        assert resp.status_code == 200
        data = resp.json()
        assert data["id"] == deal.id
        assert data["deal_type"] == "purchase"
        assert data["price"] == 5000000.0

    @patch.object(DealApplicationService, "get_deal", new_callable=AsyncMock)
    def test_get_deal_404(self, mock_get, client):
        mock_get.side_effect = NotFoundError(message="Deal not found")

        resp = client.get(f"/api/v1/deals/{uuid4()}")

        assert resp.status_code == 404
        assert resp.json()["error"]["code"] == "NOT_FOUND"


# ═══════════════════════════════════════════════════════════════════
# Organizations — B4 pagination {items, total, limit, offset}
# ═══════════════════════════════════════════════════════════════════


class TestOrganizationsAPI:
    @patch.object(
        OrganizationApplicationService, "list_organizations", new_callable=AsyncMock
    )
    def test_list_b4_format(self, mock_list, client):
        org = _org_response()
        mock_list.return_value = [org]

        resp = client.get("/api/v1/organizations")

        assert resp.status_code == 200
        data = resp.json()
        # B4 contract — no legacy keys
        assert set(data) == {"items", "total", "limit", "offset"}
        assert data["total"] == 1
        assert data["limit"] == 100
        assert data["offset"] == 0
        assert data["items"][0]["organization_id"] == org.organization_id
        assert data["items"][0]["name"] == "ООО Ромашка"
        assert "organizations" not in data
        assert "page" not in data
        assert "page_size" not in data

    @patch.object(
        OrganizationApplicationService, "list_organizations", new_callable=AsyncMock
    )
    def test_pagination_forwarded_and_computed(self, mock_list, client):
        mock_list.return_value = [_org_response() for _ in range(5)]

        resp = client.get("/api/v1/organizations?page=2&page_size=5")

        assert resp.status_code == 200
        filters = mock_list.await_args.args[0]
        assert filters.page == 2
        assert filters.page_size == 5
        data = resp.json()
        assert data["limit"] == 5
        assert data["offset"] == 5
        assert len(data["items"]) == 5

    @patch.object(
        OrganizationApplicationService, "list_organizations", new_callable=AsyncMock
    )
    def test_large_page_size_ok(self, mock_list, client):
        mock_list.return_value = []

        resp = client.get("/api/v1/organizations?page_size=500")

        assert resp.status_code == 200
        assert resp.json()["items"] == []


# ═══════════════════════════════════════════════════════════════════
# Documents — /list (regression), 404, upload
# ═══════════════════════════════════════════════════════════════════


class TestDocumentsAPI:
    def test_list_200_after_route_order_fix(self, client):
        """Regression: GET /list was shadowed by GET /{doc_id} → 404."""
        docs = [_doc(), _doc()]

        with patch(
            "backend.api.routes.documents._get_repo",
            return_value=_FakeDocRepo(docs=docs, rows=[_row(d) for d in docs]),
        ):
            resp = client.get("/api/v1/documents/list")

        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] == 2
        assert len(data["documents"]) == 2

    def test_list_with_status_filter(self, client):
        docs = [_doc(status="READY"), _doc(status="UPLOADED")]

        with patch(
            "backend.api.routes.documents._get_repo", return_value=_FakeDocRepo(docs=docs)
        ):
            resp = client.get("/api/v1/documents/list?status=READY")

        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] == 1
        assert data["documents"][0]["status"] == "READY"

    def test_list_no_status_uses_raw_query_path(self, client):
        """Without status filter the route reads rows via repo._connect()."""
        doc = _doc()
        repo = _FakeDocRepo(rows=[_row(doc)])

        with patch("backend.api.routes.documents._get_repo", return_value=repo):
            resp = client.get("/api/v1/documents/list?limit=200")

        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] == 1
        assert data["documents"][0]["document_id"] == doc.document_id

    def test_get_document_200(self, client):
        doc = _doc()

        with patch(
            "backend.api.routes.documents._get_repo", return_value=_FakeDocRepo(docs=[doc])
        ):
            resp = client.get(f"/api/v1/documents/{doc.document_id}")

        assert resp.status_code == 200
        assert resp.json()["document_id"] == doc.document_id

    def test_get_document_404(self, client):
        with patch("backend.api.routes.documents._get_repo", return_value=_FakeDocRepo()):
            resp = client.get(f"/api/v1/documents/{uuid4()}")

        assert resp.status_code == 404
        assert "Document not found" in resp.json()["detail"]

    def test_upload_200(self, client):
        repo = _FakeDocRepo()

        with patch("backend.api.routes.documents._get_repo", return_value=repo):
            resp = client.post(
                "/api/v1/documents/upload",
                files={"file": ("test.pdf", b"pdf-content", "application/pdf")},
                data={"organization_id": "org-1"},
            )

        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "UPLOADED"
        assert data["pipeline_stage"] == "intake"
        assert data["organization_id"] == "org-1"
        assert data["original_filename"] == "test.pdf"
        assert len(repo.saved) == 1


# ═══════════════════════════════════════════════════════════════════
# Deal Workflow — get/advance 404, advance mapping contract
# ═══════════════════════════════════════════════════════════════════


class TestWorkflowAPI:
    @patch.object(WorkflowApplicationService, "get_workflow", new_callable=AsyncMock)
    def test_get_workflow_200(self, mock_get, client):
        wf = _workflow_response()
        mock_get.return_value = wf

        resp = client.get(f"/api/v1/deals/{wf.deal_id}/workflow")

        assert resp.status_code == 200
        data = resp.json()
        assert data["deal_id"] == wf.deal_id
        assert data["current_stage"]["key"] == "DOCUMENT_COLLECTION"
        assert data["current_stage"]["name"] == "Сбор документов"
        assert data["checkpoints"][0]["key"] == "document_verification"
        assert data["sla"]["status"] == "active"
        assert data["next_stages"][0]["key"] == "BANK_APPROVAL"
        assert data["allowed_next_status"] == ["mortgage", "registration"]

    @patch.object(WorkflowApplicationService, "get_workflow", new_callable=AsyncMock)
    def test_get_workflow_404(self, mock_get, client):
        mock_get.side_effect = NotFoundError(message="Deal 00000000-0000-0000-0000-000000000000 not found")

        resp = client.get(f"/api/v1/deals/{uuid4()}/workflow")

        assert resp.status_code == 404
        assert resp.json()["error"]["code"] == "NOT_FOUND"

    @patch.object(WorkflowApplicationService, "advance_workflow", new_callable=AsyncMock)
    def test_advance_404(self, mock_advance, client):
        mock_advance.side_effect = NotFoundError(message="Deal 00000000-0000-0000-0000-000000000000 not found")

        resp = client.post(
            f"/api/v1/deals/{uuid4()}/workflow/advance", json={"target": "verification"}
        )

        assert resp.status_code == 404
        assert resp.json()["error"]["code"] == "NOT_FOUND"

    @patch.object(WorkflowApplicationService, "advance_workflow", new_callable=AsyncMock)
    def test_advance_maps_deal_status_not_stage_key(self, mock_advance, client):
        """status/lifecycle_stage must be canonical deal fields, NOT the
        playbook stage key/name (B4.4 bug 3 regression)."""
        wf = _workflow_response()  # status="verification", lifecycle_stage="document_review"
        mock_advance.return_value = wf

        resp = client.post(
            f"/api/v1/deals/{wf.deal_id}/workflow/advance",
            json={"target": "verification", "actor": "test"},
        )

        assert resp.status_code == 200
        data = resp.json()
        assert data["deal_id"] == wf.deal_id
        # Canonical deal.status — NOT the stage key "DOCUMENT_COLLECTION"
        assert data["status"] == "verification"
        # Canonical deal.lifecycle_stage — NOT the stage name "Сбор документов"
        assert data["lifecycle_stage"] == "document_review"
        assert data["allowed_next"] == ["mortgage", "registration"]
        # The service must have been called with the deal id + target
        assert mock_advance.await_args.kwargs["deal_id"] == wf.deal_id
        assert mock_advance.await_args.kwargs["target"] == "verification"


# ═══════════════════════════════════════════════════════════════════
# Search — 200 / 422
# ═══════════════════════════════════════════════════════════════════


class TestSearchAPI:
    @patch.object(UniversalSearchService, "search", new_callable=AsyncMock)
    def test_search_200(self, mock_search, client):
        deal_id = str(uuid4())
        mock_search.return_value = SearchResult(
            items=[
                SearchItem(
                    entity_type=EntityType.DEAL,
                    entity_id=deal_id,
                    title="Купля-продажа квартиры",
                    data={"status": "initiated"},
                )
            ],
            total=1,
            limit=20,
            offset=0,
        )

        resp = client.get("/api/v1/search?entity_type=deal&q=квартира")

        assert resp.status_code == 200
        data = resp.json()
        assert set(data) == {"items", "total", "limit", "offset"}
        assert data["total"] == 1
        assert data["items"][0]["entity_type"] == "deal"
        assert data["items"][0]["entity_id"] == deal_id

    def test_search_bad_sort_422(self, client):
        resp = client.get("/api/v1/search?entity_type=deal&sort=bogus:desc")

        assert resp.status_code == 422
        assert resp.json()["error"]["code"] == "QUERY_VALIDATION_ERROR"


# ═══════════════════════════════════════════════════════════════════
# Smoke — latency on empty DB, large limits don't crash
# ═══════════════════════════════════════════════════════════════════


class TestSmoke:
    @patch.object(
        OrganizationApplicationService, "list_organizations", new_callable=AsyncMock
    )
    def test_empty_db_response_under_500ms(self, mock_list, client):
        mock_list.return_value = []

        start = time.perf_counter()
        resp = client.get("/api/v1/organizations")
        elapsed = time.perf_counter() - start

        assert resp.status_code == 200
        assert resp.json()["items"] == []
        assert elapsed < 0.5, f"mocked list took {elapsed:.3f}s (>500ms)"

    def test_documents_large_limit_ok(self, client):
        with patch("backend.api.routes.documents._get_repo", return_value=_FakeDocRepo()):
            resp = client.get("/api/v1/documents/list?limit=200")

        assert resp.status_code == 200
        assert resp.json()["total"] == 0
