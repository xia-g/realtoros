"""D1.3 — Unit-тесты UniversalSearchService (оркестратор).

Покрывает: маршрутизацию entity_type → нужный ProjectionRepository,
universal-режим (entity_type=None → все 4 проекции, детерминированный
порядок, суммарный total, дискриминатор entity_type на каждом item),
инжекцию реестра (моки), read-only (I15: никаких записей).
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from backend.application.query.models import (
    EntityType,
    PageSpec,
    SearchItem,
    SearchRequest,
    SearchResult,
)
from backend.application.query.projection_repository import (
    DealProjectionRepository,
    DocumentProjectionRepository,
    OrganizationProjectionRepository,
    ProjectionRepository,
    WorkflowProjectionRepository,
)
from backend.application.query.universal_search import (
    UniversalSearchService,
    default_repositories,
)


def _item(entity_type: EntityType, title: str) -> SearchItem:
    return SearchItem(
        entity_type=entity_type,
        entity_id=str(uuid4()),
        title=title,
        data={},
    )


def _result(*items, total: int) -> SearchResult[SearchItem]:
    return SearchResult(items=list(items), total=total, limit=20, offset=0)


class FakeRepo(ProjectionRepository):
    """Тестовая проекция — считается за ProjectionRepository (ABC-контракт)."""

    def __init__(self, result: SearchResult[SearchItem]) -> None:
        self._result = result
        self.calls: list[SearchRequest] = []

    async def search(self, request: SearchRequest) -> SearchResult[SearchItem]:
        self.calls.append(request)
        return self._result


class TestEntityRouting:
    @pytest.mark.asyncio
    async def test_routes_to_deal_repo(self):
        deal_repo = FakeRepo(_result(_item(EntityType.DEAL, "Deal"), total=1))
        repos = {
            EntityType.DEAL: deal_repo,
            EntityType.ORGANIZATION: FakeRepo(_result(total=0)),
            EntityType.DOCUMENT: FakeRepo(_result(total=0)),
            EntityType.WORKFLOW: FakeRepo(_result(total=0)),
        }
        service = UniversalSearchService(session=AsyncMock(), repositories=repos)
        result = await service.search(
            SearchRequest(entity_type=EntityType.DEAL, q="квартира")
        )
        assert result.total == 1
        assert [i.entity_type for i in result.items] == [EntityType.DEAL]
        # Только deal-репозиторий получил запрос
        assert len(deal_repo.calls) == 1
        for et, repo in repos.items():
            if et is not EntityType.DEAL:
                assert repo.calls == []

    @pytest.mark.asyncio
    async def test_unknown_entity_type_raises_keyerror(self):
        service = UniversalSearchService(session=AsyncMock())
        with pytest.raises(KeyError):
            await service.search(SearchRequest(entity_type="bogus"))  # type: ignore[arg-type]


class TestUniversalMode:
    @pytest.mark.asyncio
    async def test_merges_all_entities_deterministic_order(self):
        repos = {
            EntityType.DEAL: FakeRepo(_result(_item(EntityType.DEAL, "D"), total=2)),
            EntityType.ORGANIZATION: FakeRepo(
                _result(_item(EntityType.ORGANIZATION, "O"), total=1)
            ),
            EntityType.DOCUMENT: FakeRepo(
                _result(_item(EntityType.DOCUMENT, "Doc"), total=3)
            ),
            EntityType.WORKFLOW: FakeRepo(
                _result(_item(EntityType.WORKFLOW, "W"), total=4)
            ),
        }
        service = UniversalSearchService(session=AsyncMock(), repositories=repos)
        result = await service.search(SearchRequest())

        # Суммарный total + фиксированный порядок сущностей
        assert result.total == 2 + 1 + 3 + 4
        assert [i.entity_type for i in result.items] == [
            EntityType.DEAL,
            EntityType.ORGANIZATION,
            EntityType.DOCUMENT,
            EntityType.WORKFLOW,
        ]

    @pytest.mark.asyncio
    async def test_universal_passes_same_request_to_all(self):
        request = SearchRequest(q="test", page=PageSpec(limit=5, offset=10))
        repos = {et: FakeRepo(_result(total=0)) for et in EntityType}
        service = UniversalSearchService(session=AsyncMock(), repositories=repos)
        await service.search(request)
        for et, repo in repos.items():
            assert len(repo.calls) == 1
            assert repo.calls[0] is request

    @pytest.mark.asyncio
    async def test_items_have_entity_type_discriminator(self):
        repos = {
            EntityType.DEAL: FakeRepo(_result(_item(EntityType.DEAL, "D"), total=1)),
            EntityType.ORGANIZATION: FakeRepo(_result(total=0)),
            EntityType.DOCUMENT: FakeRepo(_result(total=0)),
            EntityType.WORKFLOW: FakeRepo(_result(total=0)),
        }
        service = UniversalSearchService(session=AsyncMock(), repositories=repos)
        result = await service.search(SearchRequest())
        assert all(i.entity_type is not None for i in result.items)
        assert result.items[0].entity_type is EntityType.DEAL


class TestDefaultRegistry:
    def test_default_repositories_all_entities(self):
        session = AsyncMock()
        repos = default_repositories(session)
        assert set(repos) == set(EntityType)
        assert isinstance(repos[EntityType.DEAL], DealProjectionRepository)
        assert isinstance(repos[EntityType.ORGANIZATION], OrganizationProjectionRepository)
        assert isinstance(repos[EntityType.DOCUMENT], DocumentProjectionRepository)
        assert isinstance(repos[EntityType.WORKFLOW], WorkflowProjectionRepository)

    def test_all_repos_are_projection_repositories(self):
        session = AsyncMock()
        repos = default_repositories(session)
        for repo in repos.values():
            assert isinstance(repo, ProjectionRepository)

    def test_no_sql_in_service(self):
        """Оркестратор не содержит SQL — только делегирование (D1.1 §4.2)."""
        import inspect

        from backend.application.query import universal_search as module

        source = inspect.getsource(module)
        assert "text(" not in source
        assert "select(" not in source
