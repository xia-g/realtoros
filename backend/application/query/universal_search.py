"""D1.3 — UniversalSearchService: оркестратор read-side поиска.

Поток (D1.1 §4.1, B4 конвенция):

    Route (тонкий адаптер, D1.4)
      → ApplicationService / UniversalSearchService (use case)
        → ProjectionRepository (SELECT + COUNT, read-only I15)
          → таблицы-проекции (D1.3 projections)

Сервис НЕ содержит SQL — только оркестрация: по ``entity_type`` выбирает
нужный ``ProjectionRepository`` и делегирует ``search(request)``
(D1.1 §4.2). Для universal-режима (``entity_type=None``) запускает все
4 проекции и объединяет результаты в единый ``SearchResult`` с
дискриминатором ``entity_type`` на каждом ``SearchItem``.

**Read-only (I15):** сервис ничего не пишет, не эмитит событий, не
добавляет consumers (D1.1 §3.4).
"""

from __future__ import annotations

from typing import Mapping

from sqlalchemy.ext.asyncio import AsyncSession

from backend.application.query.models import (
    EntityType,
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

# Фиксированный порядок сущностей для детерминированного объединения.
_ENTITY_ORDER: tuple[EntityType, ...] = (
    EntityType.DEAL,
    EntityType.ORGANIZATION,
    EntityType.DOCUMENT,
    EntityType.WORKFLOW,
)


def default_repositories(
    session: AsyncSession,
) -> dict[EntityType, ProjectionRepository]:
    """Реестр проекций по умолчанию: entity_type → ProjectionRepository."""
    return {
        EntityType.DEAL: DealProjectionRepository(session),
        EntityType.ORGANIZATION: OrganizationProjectionRepository(session),
        EntityType.DOCUMENT: DocumentProjectionRepository(session),
        EntityType.WORKFLOW: WorkflowProjectionRepository(session),
    }


class UniversalSearchService:
    """Оркестратор universal search: entity_type → нужный ProjectionRepository.

    Аргумент ``repositories`` позволяет инжектировать моки в тестах и
    переопределять реестр (D1.4 DI).
    """

    def __init__(
        self,
        session: AsyncSession,
        repositories: Mapping[EntityType, ProjectionRepository] | None = None,
    ) -> None:
        self._session = session
        self._repositories = repositories or default_repositories(session)

    async def search(self, request: SearchRequest) -> SearchResult[SearchItem]:
        """Выполнить поиск.

        - ``request.entity_type`` задан → делегирование в одну проекцию;
        - ``None`` → universal: все 4 проекции, результаты объединяются в
          фиксированном порядке ``_ENTITY_ORDER``, ``total`` суммируется.
        """
        if request.entity_type is not None:
            repo = self._repositories[request.entity_type]
            return await repo.search(request)

        combined_items: list[SearchItem] = []
        total = 0
        for entity_type in _ENTITY_ORDER:
            result = await self._repositories[entity_type].search(request)
            total += result.total
            combined_items.extend(result.items)

        return SearchResult(
            items=combined_items,
            total=total,
            limit=request.page.limit,
            offset=request.page.offset,
        )
