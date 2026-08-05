"""QuerySpecification — B4-style композируемые спецификации (D1.1 §2.3, §4.4).

Каждая спецификация добавляет WHERE-условия к SQLAlchemy ``Select``.
Никакого raw SQL — колонки резолвятся из whitelist-карты сущности
(per-entity, D1.3) через ``ColumnResolver``; неизвестное поле → 422.

Состав:
- ``QuerySpecification`` — ABC (apply(stmt) -> Select);
- ``FilterSpec`` — один фильтр ``Filter`` → SQL-выражение по оператору;
- ``TextSearchSpec`` — текстовый поиск q (ILIKE %q% по whitelist-полям);
- ``build_specs`` — сборка спецификаций из ``SearchRequest`` (filters + q);
- ``resolve_sort`` — whitelist-сортировка + обязательный id tie-break (P8).

Read-only (I15): спецификации только строят SELECT.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Callable, Mapping

from sqlalchemy import Select, or_
from sqlalchemy.sql.elements import ColumnElement

from backend.application.query.errors import QueryValidationError
from backend.application.query.models import (
    Filter,
    FilterOperator,
    FilterSet,
    SearchRequest,
    SortContract,
    SortDirection,
    SortSpec,
)

# Маппинг имени поля сущности → SQLAlchemy-колонка (whitelist, D1.3).
ColumnResolver = Callable[[str], ColumnElement[Any]]


class QuerySpecification(ABC):
    """Базовая спецификация query-слоя (B4).

    Каждый конкретный spec добавляет WHERE-условия к SELECT.
    Спецификации композируемы: ``apply`` возвращает новый statement.
    """

    @abstractmethod
    def apply(self, stmt: Select) -> Select:
        """Применить спецификацию к SELECT-запросу."""
        ...


class FilterSpec(QuerySpecification):
    """Один фильтр ``Filter`` → SQL-условие по оператору (D1.1 §2.3).

    Семантика операторов:
      eq    → column == value
      ilike → column ILIKE '%value%'   (value обязан быть str)
      in    → column IN (value)        (value — не-str iterable)
      gte   → column >= value
      lte   → column <= value

    Неподдерживаемый оператор / неверный тип значения → 422.
    """

    def __init__(self, filter_: Filter, column: ColumnElement[Any]) -> None:
        self._filter = filter_
        self._column = column

    def apply(self, stmt: Select) -> Select:
        return stmt.where(self._expression())

    def _expression(self) -> ColumnElement[Any]:
        f = self._filter
        value = f.value

        if f.op is FilterOperator.EQ:
            return self._column == value

        if f.op is FilterOperator.ILIKE:
            if not isinstance(value, str):
                raise QueryValidationError(
                    f"Filter {f.field!r}: ilike requires a string value",
                    details={"field": f.field, "op": f.op.value, "value_type": type(value).__name__},
                )
            return self._column.ilike(f"%{value}%")

        if f.op is FilterOperator.IN:
            if isinstance(value, (str, bytes)) or not isinstance(value, (list, tuple, set, frozenset)):
                raise QueryValidationError(
                    f"Filter {f.field!r}: in requires a non-string iterable value",
                    details={"field": f.field, "op": f.op.value, "value_type": type(value).__name__},
                )
            return self._column.in_(list(value))

        if f.op is FilterOperator.GTE:
            return self._column >= value

        if f.op is FilterOperator.LTE:
            return self._column <= value

        raise QueryValidationError(
            f"Unsupported filter operator {f.op.value!r}",
            details={"field": f.field, "op": f.op.value},
        )


class TextSearchSpec(QuerySpecification):
    """Текстовый поиск q: ILIKE %q% по whitelist-полям сущности (как B4 SearchSpec).

    OR по всем переданным полям. Пустой/whitespace-query → 422
    (list-режим обрабатывается на уровне ``build_specs``: пустой q = без spec).
    """

    def __init__(self, query: str, fields: tuple[ColumnElement[Any], ...]) -> None:
        self._query = query.strip()
        if not self._query:
            raise QueryValidationError(
                "q must not be empty",
                details={"q": query},
            )
        if not fields:
            raise QueryValidationError(
                "TextSearchSpec requires at least one searchable field",
                details={},
            )
        self._fields = fields

    def apply(self, stmt: Select) -> Select:
        pattern = f"%{self._query}%"
        return stmt.where(or_(*[col.ilike(pattern) for col in self._fields]))


def build_specs(
    request: SearchRequest,
    resolver: ColumnResolver,
    search_fields: tuple[str, ...] = (),
) -> list[QuerySpecification]:
    """Собрать список спецификаций из ``SearchRequest`` (D1.3 сервисы).

    - каждый фильтр ``FilterSet`` → ``FilterSpec`` (неизвестное поле → 422);
    - ``q`` непустой → ``TextSearchSpec`` по ``search_fields``;
      пустой/whitespace q → list-режим, без spec (D1.1 §2.1);
    - ``search_fields`` — whitelist поисковых полей сущности (D1.3).
    """
    specs: list[QuerySpecification] = []
    for filter_ in request.filters:
        column = resolver(filter_.field)  # QueryValidationError (422) на неизвестное поле
        specs.append(FilterSpec(filter_, column))

    if request.q and request.q.strip():
        if not search_fields:
            raise QueryValidationError(
                "q requires at least one searchable field",
                details={"q": request.q},
            )
        specs.append(
            TextSearchSpec(request.q, tuple(resolver(f) for f in search_fields))
        )

    return specs


def resolve_sort(
    sort: SortSpec | None,
    columns: Mapping[str, ColumnElement[Any]],
    id_column: ColumnElement[Any],
    contract: SortContract,
) -> list[tuple[ColumnElement[Any], bool]]:
    """Резолв сортировки в ``[(колонка, descending), ...]`` (D1.1 §2.4).

    - ``sort=None`` → default из контракта сущности;
    - неизвестное поле → ``QueryValidationError`` (422), не тихий fallback;
    - обязательный tie-break по ``id`` (ASC) после первичного sort —
      детерминизм P8 (как Wave D).
    """
    spec = sort if sort is not None else contract.default
    contract.validate(spec.field)

    try:
        column = columns[spec.field]
    except KeyError:
        raise QueryValidationError(
            f"Sort field {spec.field!r} has no column binding",
            details={"field": spec.field},
        ) from None

    descending = spec.direction is SortDirection.DESC
    return [(column, descending), (id_column, False)]
