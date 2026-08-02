"""Universal Query Model — frozen dataclasses (D1.2).

Единый контракт запросов/ответов для всех search-эндпоинтов Product API
(per-entity и universal), D1.1 §2:

- ``SearchRequest`` — универсальный запрос (q, filters, sort, page, entity_type);
- ``SearchResult`` — ответ в B4-формате ``{items, total, limit, offset}`` (Freeze v4 §4.2);
- ``Filter`` / ``FilterSet`` — типизированные фильтры (B4-style, композируемые);
- ``SortSpec`` / ``SortContract`` — whitelist-сортировка с id tie-break (P8);
- ``PageSpec`` — пагинация limit/offset (B4), с нормализацией ``page/page_size``.

Модуль — доменный слой: 0 framework-зависимостей (только stdlib).
SQL-применение — в ``specifications.py``; API-схемы — в ``schemas.py``.
Read-only (I15): модель ничего не пишет.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import TYPE_CHECKING, Any, Generic, Iterator, TypeVar

if TYPE_CHECKING:
    from backend.application.query.specifications import ColumnResolver, QuerySpecification

# ═══════════════════════════════════════════════════════════════════
# Константы пагинации (D1.1 §2.4)
# ═══════════════════════════════════════════════════════════════════

MIN_LIMIT = 1
MAX_LIMIT = 100
DEFAULT_LIMIT = 20
DEFAULT_OFFSET = 0


# ═══════════════════════════════════════════════════════════════════
# Enum'ы
# ═══════════════════════════════════════════════════════════════════


class EntityType(StrEnum):
    """Искомая сущность — дискриминатор universal search (D1.1 §2.1).

    Для per-entity эндпоинтов тип фиксирован; для ``GET /api/v1/search``
    — опционален (None = все типы).
    """

    DEAL = "deal"
    ORGANIZATION = "organization"
    DOCUMENT = "document"
    WORKFLOW = "workflow"


class FilterOperator(StrEnum):
    """Операторы фильтров (D1.1 §2.3): eq, ilike, in, gte, lte."""

    EQ = "eq"
    ILIKE = "ilike"
    IN = "in"
    GTE = "gte"
    LTE = "lte"


class SortDirection(StrEnum):
    """Направление сортировки."""

    ASC = "asc"
    DESC = "desc"


# ═══════════════════════════════════════════════════════════════════
# Фильтры
# ═══════════════════════════════════════════════════════════════════


@dataclass(frozen=True)
class Filter:
    """Один фильтр: поле (whitelist сущности) + оператор + значение.

    Поле резолвится в SQLAlchemy-колонку на этапе построения спецификаций
    (``FilterSet.to_specs`` / ``build_specs``); неизвестное поле → 422
    (``QueryValidationError``, не тихий fallback).
    """

    field: str
    op: FilterOperator
    value: Any


@dataclass(frozen=True)
class FilterSet:
    """Набор фильтров — композируемый, иммутабельный (B4-style, D1.1 §2.3).

    Семантика: AND по всем фильтрам. Пустой набор = «нет фильтров».
    """

    filters: tuple[Filter, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        # Нормализация list → tuple для иммутабельности frozen-контракта.
        if isinstance(self.filters, list):
            object.__setattr__(self, "filters", tuple(self.filters))

    def __bool__(self) -> bool:
        return bool(self.filters)

    def __len__(self) -> int:
        return len(self.filters)

    def __iter__(self) -> Iterator[Filter]:
        return iter(self.filters)

    def to_specs(self, resolver: ColumnResolver) -> list[QuerySpecification]:
        """Преобразовать набор фильтров в список спецификаций (B4 FilterSet.to_specs).

        ``resolver`` — маппинг имени поля → SQLAlchemy-колонка; неизвестное
        поле → ``QueryValidationError`` (422). Колонки поставляются per-entity
        (D1.3), т.к. whitelist полей принадлежит сущности.
        """
        from backend.application.query.specifications import FilterSpec

        return [FilterSpec(f, resolver(f.field)) for f in self.filters]


# ═══════════════════════════════════════════════════════════════════
# Сортировка
# ═══════════════════════════════════════════════════════════════════


@dataclass(frozen=True)
class SortSpec:
    """Сортировка: whitelist-поле + направление (D1.1 §2.4).

    Любая сортировка дополняется tie-break по ``id`` (детерминизм P8) —
    на этапе ``resolve_sort`` (specifications.py).
    """

    field: str
    direction: SortDirection = SortDirection.DESC


@dataclass(frozen=True)
class SortContract:
    """Контракт сортировки сущности: whitelist полей + default-сортировка.

    Неизвестное поле сортировки → ``QueryValidationError`` (422),
    не тихий fallback (D1.1 §2.4).
    """

    allowed_fields: frozenset[str]
    default: SortSpec

    def validate(self, field: str) -> None:
        """Проверить поле против whitelist'а; невалидное → 422."""
        from backend.application.query.errors import QueryValidationError

        if field not in self.allowed_fields:
            raise QueryValidationError(
                f"Unknown sort field {field!r}",
                details={"field": field, "allowed": sorted(self.allowed_fields)},
            )


# Whitelist-контракты сортировки по сущностям (D1.1 §2.4).
# Default у всех сущностей: created_at DESC + id (tie-break на этапе resolve).
SORT_CONTRACTS: dict[EntityType, SortContract] = {
    EntityType.DEAL: SortContract(
        allowed_fields=frozenset({"created_at", "updated_at", "price", "status"}),
        default=SortSpec(field="created_at", direction=SortDirection.DESC),
    ),
    EntityType.ORGANIZATION: SortContract(
        allowed_fields=frozenset({"created_at", "name"}),
        default=SortSpec(field="created_at", direction=SortDirection.DESC),
    ),
    EntityType.DOCUMENT: SortContract(
        allowed_fields=frozenset({"created_at", "document_type", "status"}),
        default=SortSpec(field="created_at", direction=SortDirection.DESC),
    ),
    EntityType.WORKFLOW: SortContract(
        allowed_fields=frozenset({"created_at", "due_date", "stage"}),
        default=SortSpec(field="created_at", direction=SortDirection.DESC),
    ),
}


# ═══════════════════════════════════════════════════════════════════
# Пагинация
# ═══════════════════════════════════════════════════════════════════


@dataclass(frozen=True)
class PageSpec:
    """Пагинация — B4: limit (1..100, default 20) + offset (>=0, default 0).

    ``total`` всегда считает полное число совпадений ДО среза
    (COUNT + SELECT, без N+1 — D1.1 §2.4).
    """

    limit: int = DEFAULT_LIMIT
    offset: int = DEFAULT_OFFSET

    def __post_init__(self) -> None:
        from backend.application.query.errors import QueryValidationError

        if not MIN_LIMIT <= self.limit <= MAX_LIMIT:
            raise QueryValidationError(
                f"limit must be in [{MIN_LIMIT}..{MAX_LIMIT}]",
                details={"limit": self.limit, "min": MIN_LIMIT, "max": MAX_LIMIT},
            )
        if self.offset < 0:
            raise QueryValidationError(
                "offset must be >= 0",
                details={"offset": self.offset},
            )

    @classmethod
    def from_page_size(cls, page: int = 1, page_size: int = DEFAULT_LIMIT) -> PageSpec:
        """Нормализация B4-входа ``page``/``page_size``: offset = (page - 1) * page_size.

        Ответ всегда в формате ``{items, total, limit, offset}`` (D1.1 §2.4).
        """
        from backend.application.query.errors import QueryValidationError

        if page < 1:
            raise QueryValidationError(
                "page must be >= 1",
                details={"page": page},
            )
        return cls(limit=page_size, offset=(page - 1) * page_size)


# ═══════════════════════════════════════════════════════════════════
# Запрос / Результат
# ═══════════════════════════════════════════════════════════════════

T = TypeVar("T")


@dataclass(frozen=True)
class SearchItem:
    """Один элемент результата: дискриминатор + данные агрегата (D1.1 §2.2, §3.2).

    ``data`` — сериализация доменного агрегата (DealAggregate,
    OrganizationProfile, DocumentAggregate, WorkflowSummary) — наполняется
    per-entity сервисами (D1.3).
    """

    entity_type: EntityType
    entity_id: str
    title: str = ""
    data: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class SearchRequest:
    """Универсальный запрос поиска (D1.1 §2.1). Все поля опциональны.

    - ``q`` — текст поиска (ILIKE по whitelist-полям); пустая строка =
      «все записи» (list-режим);
    - ``filters`` — типизированный AND-набор фильтров;
    - ``sort`` — whitelist-поле + направление; None → default сущности;
    - ``page`` — B4-пагинация limit/offset;
    - ``entity_type`` — только для universal search; для per-entity
      эндпоинтов фиксирован (None).
    """

    q: str | None = None
    filters: FilterSet = field(default_factory=FilterSet)
    sort: SortSpec | None = None
    page: PageSpec = field(default_factory=PageSpec)
    entity_type: EntityType | None = None


@dataclass(frozen=True)
class SearchResult(Generic[T]):
    """Единый ответ поиска — B4-формат (Freeze v4 §4.2).

    ``items`` — срез ``[offset : offset + limit]``;
    ``total`` — полное число совпадений ДО среза;
    ``limit``/``offset`` — запрошенные.

    Generic: universal search использует ``SearchResult[SearchItem]``,
    per-entity эндпоинты — ``SearchResult[<EntityResponse>]`` (D1.4).
    """

    items: list[T] = field(default_factory=list)
    total: int = 0
    limit: int = DEFAULT_LIMIT
    offset: int = DEFAULT_OFFSET
