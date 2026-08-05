"""Pydantic-схемы API для Universal Query Model (D1.2).

Слой API: валидация входящих параметров (422 через FastAPI) и сериализация
``SearchResult`` в B4-формат ``{items, total, limit, offset}`` (Freeze v4 §4.2).

Конвертация в frozen dataclasses — на границе роута (D1.4):
``SearchRequestSchema.to_model()``.
"""

from __future__ import annotations

from typing import Any, Generic, TypeVar

from pydantic import BaseModel, ConfigDict, Field

from backend.application.query.models import (
    DEFAULT_LIMIT,
    DEFAULT_OFFSET,
    MAX_LIMIT,
    MIN_LIMIT,
    EntityType,
    FilterOperator,
    SearchRequest,
    SearchResult,
    SortDirection,
)

T = TypeVar("T")


class FilterSchema(BaseModel):
    """Один фильтр запроса: поле (whitelist сущности) + оператор + значение."""

    model_config = ConfigDict(extra="forbid")

    field: str = Field(
        ...,
        description="Имя поля из whitelist'а сущности",
        examples=["status"],
    )
    op: FilterOperator = Field(
        ...,
        description="Оператор фильтра: eq, ilike, in, gte, lte",
        examples=[FilterOperator.EQ],
    )
    value: Any = Field(
        ...,
        description="Значение фильтра",
        examples=["initiated"],
    )


class SortSchema(BaseModel):
    """Сортировка: whitelist-поле + направление.

    Детерминизм P8: любая сортировка дополняется tie-break по id.
    """

    model_config = ConfigDict(extra="forbid")

    field: str = Field(
        ...,
        description="Поле сортировки из whitelist'а сущности",
        examples=["created_at"],
    )
    direction: SortDirection = Field(
        default=SortDirection.DESC,
        description="Направление сортировки: asc | desc",
        examples=[SortDirection.DESC],
    )


class SearchRequestSchema(BaseModel):
    """Входящий запрос поиска — единый контракт для всех Product API (D1.1 §2.5).

    Параметры: ``q``, ``filters``, ``sort``, ``limit``, ``offset``, ``entity_type``.
    Невалидные значения → 422 (FastAPI-валидация; домен дополнительно
    проверяет whitelist'ы на уровне спецификаций).
    """

    model_config = ConfigDict(extra="forbid")

    q: str | None = Field(
        None,
        description="Текст поиска (ILIKE по whitelist-полям); пусто = list-режим",
        examples=["иванов"],
    )
    filters: list[FilterSchema] = Field(
        default_factory=list,
        description="AND-набор фильтров",
        examples=[],
    )
    sort: SortSchema | None = Field(
        None,
        description="Сортировка; None → default сущности",
        examples=None,
    )
    limit: int = Field(
        DEFAULT_LIMIT,
        ge=MIN_LIMIT,
        le=MAX_LIMIT,
        description="Размер страницы (1..100)",
        examples=[DEFAULT_LIMIT],
    )
    offset: int = Field(
        DEFAULT_OFFSET,
        ge=0,
        description="Смещение, 0-based",
        examples=[DEFAULT_OFFSET],
    )
    entity_type: EntityType | None = Field(
        None,
        description="Дискриминатор universal search: deal | organization | document | workflow",
        examples=[EntityType.DEAL],
    )

    def to_model(self) -> SearchRequest:
        """Конвертация в доменный frozen ``SearchRequest``.

        Выполняется на границе роута (D1.4). Валидация PageSpec/SortSpec
        (bounds, whitelist) — на уровне доменной модели (422).
        """
        from backend.application.query.models import Filter, FilterSet, PageSpec, SortSpec

        return SearchRequest(
            q=self.q,
            filters=FilterSet(tuple(Filter(f.field, f.op, f.value) for f in self.filters)),
            sort=SortSpec(self.sort.field, self.sort.direction) if self.sort else None,
            page=PageSpec(limit=self.limit, offset=self.offset),
            entity_type=self.entity_type,
        )


class SearchItemSchema(BaseModel):
    """Универсальный элемент результата (D1.1 §2.2, §3.2).

    Обязательный дискриминатор ``entity_type`` + сериализация агрегата в ``data``.
    ``from_attributes`` — приём frozen dataclass ``SearchItem`` (from_result).
    """

    model_config = ConfigDict(extra="forbid", from_attributes=True)

    entity_type: EntityType = Field(
        ...,
        description="Тип сущности — дискриминатор",
        examples=[EntityType.DEAL],
    )
    entity_id: str = Field(
        ...,
        description="UUID сущности",
        examples=["550e8400-e29b-41d4-a716-446655440000"],
    )
    title: str = Field(
        "",
        description="Заголовок для отображения",
        examples=["Купля-продажа квартиры"],
    )
    data: dict[str, Any] = Field(
        default_factory=dict,
        description="Сериализация доменного агрегата",
        examples=[{"status": "initiated"}],
    )


class SearchResultSchema(BaseModel, Generic[T]):
    """Единый ответ поиска — B4-формат (Freeze v4 §4.2).

    ``items`` — срез ``[offset : offset + limit]``; ``total`` — полное число
    совпадений ДО среза; ``limit``/``offset`` — запрошенные.
    """

    items: list[T] = Field(
        ...,
        description="Срез [offset : offset + limit]",
    )
    total: int = Field(
        ...,
        description="Полное число совпадений ДО среза",
        examples=[42],
    )
    limit: int = Field(
        ...,
        description="Запрошенный limit",
        examples=[DEFAULT_LIMIT],
    )
    offset: int = Field(
        ...,
        description="Запрошенный offset",
        examples=[DEFAULT_OFFSET],
    )

    @classmethod
    def from_result(cls, result: SearchResult[T]) -> SearchResultSchema[T]:
        """Сериализация доменного ``SearchResult`` в схему ответа."""
        return cls(
            items=list(result.items),
            total=result.total,
            limit=result.limit,
            offset=result.offset,
        )
