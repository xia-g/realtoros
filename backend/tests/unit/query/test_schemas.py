"""Unit-тесты Pydantic-схем Universal Query Model (D1.2).

Валидация входящих параметров (422 через FastAPI) + сериализация SearchResult
в B4-формат + конвертация в frozen dataclasses (to_model).
"""

from __future__ import annotations

import dataclasses

import pytest
from pydantic import ValidationError

from backend.application.query.models import (
    EntityType,
    Filter,
    FilterOperator,
    FilterSet,
    PageSpec,
    SearchItem,
    SearchRequest,
    SearchResult,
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


class TestSearchRequestSchema:
    def test_defaults(self):
        schema = SearchRequestSchema()
        assert schema.q is None
        assert schema.filters == []
        assert schema.sort is None
        assert schema.limit == 20
        assert schema.offset == 0
        assert schema.entity_type is None

    def test_coerces_enums_and_nested(self):
        schema = SearchRequestSchema.model_validate(
            {
                "q": "иванов",
                "filters": [{"field": "status", "op": "eq", "value": "initiated"}],
                "sort": {"field": "created_at", "direction": "desc"},
                "limit": 50,
                "offset": 10,
                "entity_type": "deal",
            }
        )
        assert schema.filters[0].field == "status"
        assert schema.filters[0].op is FilterOperator.EQ
        assert schema.filters[0].value == "initiated"
        assert schema.sort.field == "created_at"
        assert schema.sort.direction is SortDirection.DESC
        assert schema.entity_type is EntityType.DEAL

    @pytest.mark.parametrize("limit", [0, -5, 101, 1000])
    def test_limit_out_of_bounds(self, limit):
        with pytest.raises(ValidationError):
            SearchRequestSchema(limit=limit)

    def test_limit_bounds_inclusive(self):
        SearchRequestSchema(limit=1)
        SearchRequestSchema(limit=100)

    def test_negative_offset(self):
        with pytest.raises(ValidationError):
            SearchRequestSchema(offset=-1)

    def test_invalid_entity_type(self):
        with pytest.raises(ValidationError):
            SearchRequestSchema(entity_type="knowledge")

    def test_invalid_operator(self):
        with pytest.raises(ValidationError):
            SearchRequestSchema(
                filters=[{"field": "status", "op": "regex", "value": "x"}]
            )

    def test_invalid_sort_direction(self):
        with pytest.raises(ValidationError):
            SearchRequestSchema(sort={"field": "created_at", "direction": "sideways"})

    def test_extra_field_forbidden(self):
        with pytest.raises(ValidationError):
            SearchRequestSchema(bogus=1)

    def test_extra_filter_field_forbidden(self):
        with pytest.raises(ValidationError):
            SearchRequestSchema(
                filters=[{"field": "status", "op": "eq", "value": 1, "extra": True}]
            )

    def test_to_model(self):
        schema = SearchRequestSchema.model_validate(
            {
                "q": "иванов",
                "filters": [{"field": "status", "op": "eq", "value": "initiated"}],
                "sort": {"field": "created_at", "direction": "desc"},
                "limit": 30,
                "offset": 60,
                "entity_type": "deal",
            }
        )
        model = schema.to_model()
        assert isinstance(model, SearchRequest)
        assert dataclasses.is_dataclass(model)
        assert model.q == "иванов"
        assert model.filters == FilterSet(
            (Filter("status", FilterOperator.EQ, "initiated"),)
        )
        assert model.sort == SortSpec("created_at", SortDirection.DESC)
        assert model.page == PageSpec(limit=30, offset=60)
        assert model.entity_type is EntityType.DEAL

    def test_to_model_defaults(self):
        model = SearchRequestSchema().to_model()
        assert model.q is None
        assert model.filters == FilterSet()
        assert model.sort is None
        assert model.page == PageSpec()
        assert model.entity_type is None


class TestFilterSchema:
    def test_any_value_type(self):
        assert FilterSchema(field="price", op="gte", value=1000).value == 1000
        assert FilterSchema(field="id", op="in", value=[1, 2]).value == [1, 2]


class TestSortSchema:
    def test_default_direction(self):
        assert SortSchema(field="created_at").direction is SortDirection.DESC

    def test_asc(self):
        assert SortSchema(field="created_at", direction="asc").direction is SortDirection.ASC


class TestSearchResultSchema:
    def test_b4_format_roundtrip(self):
        result = SearchResult(
            items=[SearchItem(entity_type=EntityType.DEAL, entity_id="1", title="Дело")],
            total=1,
            limit=20,
            offset=0,
        )
        schema = SearchResultSchema[SearchItemSchema].from_result(result)
        assert schema.total == 1
        assert schema.limit == 20
        assert schema.offset == 0
        assert schema.items[0].entity_type is EntityType.DEAL
        assert schema.model_dump() == {
            "items": [
                {
                    "entity_type": "deal",
                    "entity_id": "1",
                    "title": "Дело",
                    "data": {},
                }
            ],
            "total": 1,
            "limit": 20,
            "offset": 0,
        }

    def test_generic_with_plain_values(self):
        schema = SearchResultSchema[int](items=[1, 2], total=2, limit=20, offset=0)
        assert schema.items == [1, 2]

    def test_validates_item_shape(self):
        with pytest.raises(ValidationError):
            SearchResultSchema[SearchItemSchema](
                items=[{"entity_type": "nope"}],
                total=1,
                limit=20,
                offset=0,
            )
