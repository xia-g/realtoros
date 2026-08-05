"""D1.4 — API-тесты Universal Search: GET /api/v1/search (TestClient).

Паттерн (как unit/services/test_knowledge_query_api.py): create_app() +
dependency_overrides[get_session] → AsyncMock; сервис мокается на уровне
класса (роут импортирует его лениво).

Покрывает: entity_type=deal (маршрутизация + B4-формат ответа), 422 на
плохой sort (B4 error-контракт), пагинацию (limit/offset в запросе и ответе).
"""

from __future__ import annotations

from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from backend.api.dependencies import get_session
from backend.application.query.models import EntityType, SearchItem, SearchResult
from backend.application.query.universal_search import UniversalSearchService
from backend.main import create_app


@pytest.fixture
def client():
    app = create_app()
    app.dependency_overrides[get_session] = lambda: AsyncMock()
    return TestClient(app)


class TestUniversalSearchAPI:
    @patch.object(UniversalSearchService, "search", new_callable=AsyncMock)
    def test_entity_type_deal_200(self, mock_search, client):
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
        assert data["total"] == 1
        assert data["limit"] == 20
        assert data["offset"] == 0
        assert data["items"][0]["entity_type"] == "deal"
        assert data["items"][0]["entity_id"] == deal_id
        assert data["items"][0]["title"] == "Купля-продажа квартиры"
        assert data["items"][0]["data"] == {"status": "initiated"}

        # Сервис получил доменный SearchRequest с дискриминатором + q
        request = mock_search.await_args.args[0]
        assert request.entity_type is EntityType.DEAL
        assert request.q == "квартира"

    def test_bad_sort_422(self, client):
        resp = client.get("/api/v1/search?entity_type=deal&sort=bogus:desc")

        assert resp.status_code == 422
        body = resp.json()
        assert body["error"]["code"] == "QUERY_VALIDATION_ERROR"
        assert body["error"]["details"]["field"] == "bogus"

    @patch.object(UniversalSearchService, "search", new_callable=AsyncMock)
    def test_pagination_forwarded(self, mock_search, client):
        mock_search.return_value = SearchResult(items=[], total=42, limit=5, offset=10)
        resp = client.get("/api/v1/search?entity_type=deal&limit=5&offset=10")

        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] == 42
        assert data["limit"] == 5
        assert data["offset"] == 10
        assert data["items"] == []

        # Пагинация проброшена в PageSpec доменного запроса
        request = mock_search.await_args.args[0]
        assert request.page.limit == 5
        assert request.page.offset == 10
