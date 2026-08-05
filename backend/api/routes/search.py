"""D1.4 — Universal Search API: GET /api/v1/search (тонкий route-адаптер).

Поток (D1.1 §4.1, B4 конвенция):

    Route (этот файл)
      → SearchRequestSchema.to_model()   — валидация query-параметров (D1.2)
      → UniversalSearchService.search()  — оркестратор read-side (D1.3)
      → SearchResultSchema               — B4-ответ {items, total, limit, offset}

Роут не содержит SQL и бизнес-логики: только парсинг query-параметров в
доменный ``SearchRequest`` и сериализация результата. Read-only (I15).

Ошибки: ``QueryValidationError`` (невалидный sort / limit / offset /
organization_id) → 422 в B4 error-контракте ``{error: {code, message,
details}}`` через глобальный AppError handler.
"""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from backend.api.dependencies import get_session
from backend.application.query.errors import QueryValidationError
from backend.application.query.models import (
    DEFAULT_LIMIT,
    DEFAULT_OFFSET,
    MAX_LIMIT,
    MIN_LIMIT,
    SORT_CONTRACTS,
    EntityType,
    SortDirection,
)
from backend.application.query.schemas import (
    SearchItemSchema,
    SearchRequestSchema,
    SearchResultSchema,
    SortSchema,
)

router = APIRouter(prefix="/search", tags=["Search"])


def _parse_sort(sort: str | None, entity_type: EntityType | None) -> SortSchema | None:
    """Распарсить ``field[:direction]`` → SortSchema (direction default desc).

    Невалидное направление или поле вне whitelist'а сущности →
    ``QueryValidationError`` (422). Для universal-режима (``entity_type=None``)
    общего whitelist'а нет — поле проверяют сами проекции (D1.3).
    """
    if not sort:
        return None
    field, _, direction = sort.partition(":")
    direction = direction or SortDirection.DESC.value
    try:
        direction_enum = SortDirection(direction)
    except ValueError:
        raise QueryValidationError(
            f"Unknown sort direction {direction!r}",
            details={"sort": sort, "direction": direction},
        ) from None
    schema = SortSchema(field=field, direction=direction_enum)
    if entity_type is not None:
        SORT_CONTRACTS[entity_type].validate(field)
    return schema


def _validate_organization_id(value: str | None) -> None:
    """Проверить формат organization_id (UUID) → QueryValidationError (422)."""
    if value is None:
        return
    try:
        UUID(value)
    except ValueError:
        raise QueryValidationError(
            "Invalid organization_id: must be a UUID",
            details={"organization_id": value},
        ) from None


@router.get("")
async def universal_search(
    q: str | None = Query(
        None,
        description="Текст поиска (ILIKE по whitelist-полям); пусто = list-режим",
        examples=["иванов"],
    ),
    entity_type: EntityType | None = Query(
        None,
        description="Дискриминатор: deal | document | organization | workflow; None = все типы",
        examples=[EntityType.DEAL],
    ),
    limit: int = Query(
        DEFAULT_LIMIT,
        ge=MIN_LIMIT,
        le=MAX_LIMIT,
        description="Размер страницы (1..100)",
        examples=[DEFAULT_LIMIT],
    ),
    offset: int = Query(
        DEFAULT_OFFSET,
        ge=0,
        description="Смещение, 0-based",
        examples=[DEFAULT_OFFSET],
    ),
    sort: str | None = Query(
        None,
        description="Сортировка field[:direction], direction = asc|desc (default desc)",
        examples=["created_at:desc"],
    ),
    organization_id: str | None = Query(
        None,
        description="UUID организации (org scope; D1.3 проекции org-scope ещё не пробрасывают)",
        examples=["550e8400-e29b-41d4-a716-446655440000"],
    ),
    session: AsyncSession = Depends(get_session),
):
    """Universal search по всем сущностям (или одной) — B4-формат ответа.

    Шаги:
    1. ``SearchRequestSchema`` (валидация параметров, D1.2) → ``to_model()``;
    2. ``UniversalSearchService.search(request)`` — делегирование в проекции (D1.3);
    3. Ответ ``{items, total, limit, offset}`` через ``SearchResultSchema``.
    """
    _validate_organization_id(organization_id)

    request = SearchRequestSchema(
        q=q,
        entity_type=entity_type,
        limit=limit,
        offset=offset,
        sort=_parse_sort(sort, entity_type),
    ).to_model()

    from backend.application.query.universal_search import UniversalSearchService  # lazy

    service = UniversalSearchService(session=session)
    result = await service.search(request)
    return SearchResultSchema[SearchItemSchema].from_result(result)
