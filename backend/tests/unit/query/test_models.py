"""Unit-тесты Universal Query Model (D1.2): frozen dataclasses-контракт.

Покрывает: PageSpec (границы limit/offset, B4-нормализация page/page_size),
FilterSet (композиция, иммутабельность), SortSpec/SortContract/SORT_CONTRACTS
(whitelist по сущностям, default-сортировка), SearchRequest/SearchItem/
SearchResult (B4-формат, generic).
"""

from __future__ import annotations

import dataclasses

import pytest

from backend.application.query.errors import QueryValidationError
from backend.application.query.models import (
    DEFAULT_LIMIT,
    DEFAULT_OFFSET,
    MAX_LIMIT,
    MIN_LIMIT,
    SORT_CONTRACTS,
    EntityType,
    Filter,
    FilterOperator,
    FilterSet,
    PageSpec,
    SearchItem,
    SearchRequest,
    SearchResult,
    SortContract,
    SortDirection,
    SortSpec,
)


class TestPageSpec:
    def test_defaults(self):
        page = PageSpec()
        assert page.limit == DEFAULT_LIMIT == 20
        assert page.offset == DEFAULT_OFFSET == 0

    @pytest.mark.parametrize("limit", [0, -1, 101, 1000])
    def test_limit_out_of_bounds_raises_422(self, limit):
        with pytest.raises(QueryValidationError) as exc:
            PageSpec(limit=limit)
        assert exc.value.status_code == 422
        assert exc.value.code == "QUERY_VALIDATION_ERROR"
        assert exc.value.details["limit"] == limit

    def test_limit_bounds_inclusive(self):
        assert PageSpec(limit=MIN_LIMIT).limit == 1
        assert PageSpec(limit=MAX_LIMIT).limit == 100

    def test_negative_offset_raises_422(self):
        with pytest.raises(QueryValidationError):
            PageSpec(offset=-1)

    def test_from_page_size_first_page(self):
        page = PageSpec.from_page_size(page=1, page_size=20)
        assert (page.limit, page.offset) == (20, 0)

    def test_from_page_size_offset_formula(self):
        page = PageSpec.from_page_size(page=3, page_size=10)
        assert (page.limit, page.offset) == (10, 20)

    def test_from_page_size_invalid_page(self):
        with pytest.raises(QueryValidationError) as exc:
            PageSpec.from_page_size(page=0)
        assert exc.value.details["page"] == 0

    def test_frozen(self):
        page = PageSpec()
        with pytest.raises(dataclasses.FrozenInstanceError):
            page.limit = 50


class TestFilter:
    def test_fields(self):
        f = Filter("status", FilterOperator.EQ, "initiated")
        assert f.field == "status"
        assert f.op is FilterOperator.EQ
        assert f.value == "initiated"

    def test_frozen(self):
        f = Filter("status", FilterOperator.EQ, "initiated")
        with pytest.raises(dataclasses.FrozenInstanceError):
            f.value = "completed"


class TestFilterSet:
    def test_default_empty(self):
        fs = FilterSet()
        assert not fs
        assert len(fs) == 0
        assert list(fs) == []

    def test_bool_and_len_with_filters(self):
        fs = FilterSet((Filter("status", FilterOperator.EQ, "initiated"),))
        assert fs
        assert len(fs) == 1

    def test_normalizes_list_to_tuple(self):
        fs = FilterSet([Filter("status", FilterOperator.EQ, "initiated")])
        assert isinstance(fs.filters, tuple)

    def test_iteration_order_preserved(self):
        f1 = Filter("status", FilterOperator.EQ, "initiated")
        f2 = Filter("price", FilterOperator.GTE, 100)
        fs = FilterSet((f1, f2))
        assert list(fs) == [f1, f2]

    def test_frozen(self):
        fs = FilterSet()
        with pytest.raises(dataclasses.FrozenInstanceError):
            fs.filters = ()


class TestSortSpec:
    def test_default_direction_desc(self):
        assert SortSpec("created_at").direction is SortDirection.DESC

    def test_explicit_direction(self):
        assert SortSpec("created_at", SortDirection.ASC).direction is SortDirection.ASC

    def test_frozen(self):
        with pytest.raises(dataclasses.FrozenInstanceError):
            SortSpec("created_at").field = "price"


class TestSortContract:
    def test_validate_allowed_field(self):
        contract = SORT_CONTRACTS[EntityType.DEAL]
        contract.validate("created_at")  # не должен бросать
        contract.validate("price")

    def test_validate_unknown_field_raises_422(self):
        contract = SORT_CONTRACTS[EntityType.DEAL]
        with pytest.raises(QueryValidationError) as exc:
            contract.validate("bogus")
        assert exc.value.status_code == 422
        assert exc.value.details["field"] == "bogus"
        assert "created_at" in exc.value.details["allowed"]

    def test_all_entities_have_contract(self):
        assert set(SORT_CONTRACTS) == set(EntityType)

    def test_default_sort_is_created_at_desc(self):
        for entity in EntityType:
            default = SORT_CONTRACTS[entity].default
            assert default.field == "created_at"
            assert default.direction is SortDirection.DESC

    def test_deal_whitelist(self):
        assert SORT_CONTRACTS[EntityType.DEAL].allowed_fields == frozenset(
            {"created_at", "updated_at", "price", "status"}
        )

    def test_organization_whitelist(self):
        assert SORT_CONTRACTS[EntityType.ORGANIZATION].allowed_fields == frozenset(
            {"created_at", "name"}
        )

    def test_document_whitelist(self):
        assert SORT_CONTRACTS[EntityType.DOCUMENT].allowed_fields == frozenset(
            {"created_at", "document_type", "status"}
        )

    def test_workflow_whitelist(self):
        assert SORT_CONTRACTS[EntityType.WORKFLOW].allowed_fields == frozenset(
            {"created_at", "due_date", "stage"}
        )

    def test_contract_is_frozen(self):
        with pytest.raises(dataclasses.FrozenInstanceError):
            SORT_CONTRACTS[EntityType.DEAL].default = SortSpec("price")


class TestSearchRequest:
    def test_defaults(self):
        req = SearchRequest()
        assert req.q is None
        assert req.filters == FilterSet()
        assert req.sort is None
        assert req.page == PageSpec()
        assert req.entity_type is None

    def test_full_request(self):
        req = SearchRequest(
            q="иванов",
            filters=FilterSet((Filter("status", FilterOperator.EQ, "initiated"),)),
            sort=SortSpec("created_at"),
            page=PageSpec(limit=50, offset=100),
            entity_type=EntityType.DEAL,
        )
        assert req.q == "иванов"
        assert req.filters.filters[0].field == "status"
        assert req.sort.field == "created_at"
        assert req.page.limit == 50
        assert req.entity_type is EntityType.DEAL

    def test_frozen(self):
        with pytest.raises(dataclasses.FrozenInstanceError):
            SearchRequest().q = "x"


class TestSearchItem:
    def test_fields(self):
        item = SearchItem(
            entity_type=EntityType.DEAL,
            entity_id="abc-123",
            title="Дело",
            data={"status": "initiated"},
        )
        assert item.entity_type is EntityType.DEAL
        assert item.entity_id == "abc-123"
        assert item.data["status"] == "initiated"

    def test_defaults(self):
        item = SearchItem(entity_type=EntityType.DOCUMENT, entity_id="d1")
        assert item.title == ""
        assert item.data == {}

    def test_frozen(self):
        item = SearchItem(entity_type=EntityType.DEAL, entity_id="1")
        with pytest.raises(dataclasses.FrozenInstanceError):
            item.entity_id = "2"


class TestSearchResult:
    def test_b4_shape(self):
        result = SearchResult(items=[1, 2, 3], total=42, limit=20, offset=0)
        assert result.items == [1, 2, 3]
        assert result.total == 42
        assert result.limit == 20
        assert result.offset == 0

    def test_defaults(self):
        result = SearchResult()
        assert result.items == []
        assert result.total == 0
        assert result.limit == DEFAULT_LIMIT
        assert result.offset == DEFAULT_OFFSET

    def test_generic_items(self):
        result: SearchResult[SearchItem] = SearchResult(
            items=[SearchItem(entity_type=EntityType.DEAL, entity_id="1", title="t")],
            total=1,
            limit=20,
            offset=0,
        )
        assert isinstance(result.items[0], SearchItem)

    def test_frozen(self):
        with pytest.raises(dataclasses.FrozenInstanceError):
            SearchResult().total = 5
