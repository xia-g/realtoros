"""D1.2 — Universal Query Model: единый контракт для всех Product API search.

Frozen dataclasses (``SearchRequest`` / ``SearchResult`` / ``FilterSet`` /
``SortSpec`` / ``PageSpec``), B4-style спецификации
(``QuerySpecification.apply(stmt)``) и Pydantic-схемы API.

Правила (D1.1, Freeze v4):
- read-only (I15) — модель ничего не пишет;
- B4-пагинация ``{items, total, limit, offset}``;
- детерминированная сортировка с id tie-break (P8);
- невалидный filter/sort/limit/offset → 422 (error-контракт B4).
"""

from backend.application.query.errors import QueryValidationError
from backend.application.query.models import (
    DEFAULT_LIMIT,
    DEFAULT_OFFSET,
    MAX_LIMIT,
    MIN_LIMIT,
    EntityType,
    Filter,
    FilterOperator,
    FilterSet,
    PageSpec,
    SORT_CONTRACTS,
    SearchItem,
    SearchRequest,
    SearchResult,
    SortContract,
    SortDirection,
    SortSpec,
)
from backend.application.query.schemas import (
    FilterSchema,
    SearchItemSchema,
    SearchRequestSchema,
    SearchResultSchema,
    SortSchema,
)
from backend.application.query.specifications import (
    FilterSpec,
    QuerySpecification,
    TextSearchSpec,
    build_specs,
    resolve_sort,
)

__all__ = [
    # Errors
    "QueryValidationError",
    # Model (frozen dataclasses)
    "EntityType",
    "FilterOperator",
    "SortDirection",
    "Filter",
    "FilterSet",
    "SortSpec",
    "SortContract",
    "SORT_CONTRACTS",
    "PageSpec",
    "SearchItem",
    "SearchRequest",
    "SearchResult",
    # Pagination constants
    "MIN_LIMIT",
    "MAX_LIMIT",
    "DEFAULT_LIMIT",
    "DEFAULT_OFFSET",
    # Specifications
    "QuerySpecification",
    "FilterSpec",
    "TextSearchSpec",
    "build_specs",
    "resolve_sort",
    # API schemas
    "FilterSchema",
    "SortSchema",
    "SearchRequestSchema",
    "SearchItemSchema",
    "SearchResultSchema",
]
