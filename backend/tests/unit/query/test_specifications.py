"""Unit-тесты спецификаций query-слоя (D1.2): FilterSpec, TextSearchSpec, sort (P8).

SQL-утверждения компилируются в PostgreSQL-диалект с подстановкой значений
(literal_binds) — реальная БД не требуется.
"""

from __future__ import annotations

import pytest
from sqlalchemy import column, select
from sqlalchemy.dialects import postgresql

from backend.application.query.errors import QueryValidationError
from backend.application.query.models import (
    SORT_CONTRACTS,
    EntityType,
    Filter,
    FilterOperator,
    FilterSet,
    SearchRequest,
    SortDirection,
    SortSpec,
)
from backend.application.query.specifications import (
    FilterSpec,
    QuerySpecification,
    TextSearchSpec,
    build_specs,
    resolve_sort,
)


def _sql(stmt) -> str:
    """Скомпилировать SELECT в PostgreSQL-диалект с подстановкой значений."""
    return str(
        stmt.compile(
            dialect=postgresql.dialect(),
            compile_kwargs={"literal_binds": True},
        )
    )


class TestFilterSpec:
    def test_is_query_specification(self):
        spec = FilterSpec(Filter("status", FilterOperator.EQ, "x"), column("status"))
        assert isinstance(spec, QuerySpecification)

    def test_eq(self):
        spec = FilterSpec(Filter("status", FilterOperator.EQ, "initiated"), column("status"))
        sql = _sql(spec.apply(select(column("id"))))
        assert "status = 'initiated'" in sql

    def test_ilike(self):
        spec = FilterSpec(Filter("title", FilterOperator.ILIKE, "иванов"), column("title"))
        sql = _sql(spec.apply(select(column("id"))))
        assert "ILIKE" in sql
        # literal_binds экранирует % как %% (psycopg2-стиль) — на исполнении это '%иванов%'
        assert "'%%иванов%%'" in sql

    def test_ilike_requires_string_value(self):
        spec = FilterSpec(Filter("price", FilterOperator.ILIKE, 100), column("price"))
        with pytest.raises(QueryValidationError) as exc:
            spec.apply(select(column("id")))
        assert exc.value.status_code == 422
        assert exc.value.details["field"] == "price"

    def test_in(self):
        spec = FilterSpec(Filter("id", FilterOperator.IN, [1, 2, 3]), column("id"))
        sql = _sql(spec.apply(select(column("id"))))
        assert "IN (1, 2, 3)" in sql

    def test_in_accepts_tuple(self):
        spec = FilterSpec(Filter("id", FilterOperator.IN, (1, 2)), column("id"))
        sql = _sql(spec.apply(select(column("id"))))
        assert "IN (1, 2)" in sql

    def test_in_rejects_string(self):
        spec = FilterSpec(Filter("status", FilterOperator.IN, "initiated"), column("status"))
        with pytest.raises(QueryValidationError):
            spec.apply(select(column("id")))

    def test_gte_lte_compose(self):
        gte = FilterSpec(Filter("price", FilterOperator.GTE, 1000), column("price"))
        lte = FilterSpec(Filter("price", FilterOperator.LTE, 5000), column("price"))
        sql = _sql(gte.apply(lte.apply(select(column("id")))))
        assert "price >= 1000" in sql
        assert "price <= 5000" in sql


class TestFilterSetToSpecs:
    def test_resolves_columns(self):
        fs = FilterSet((Filter("status", FilterOperator.EQ, "initiated"),))
        specs = fs.to_specs(lambda f: column(f))
        assert len(specs) == 1
        sql = _sql(specs[0].apply(select(column("id"))))
        assert "status = 'initiated'" in sql

    def test_unknown_field_raises_422(self):
        fs = FilterSet((Filter("bogus", FilterOperator.EQ, 1),))

        def resolver(field: str):
            if field != "status":
                raise QueryValidationError(
                    f"Unknown filter field {field!r}",
                    details={"field": field},
                )
            return column(field)

        with pytest.raises(QueryValidationError) as exc:
            fs.to_specs(resolver)
        assert exc.value.status_code == 422
        assert exc.value.details["field"] == "bogus"

    def test_empty_set_yields_no_specs(self):
        assert FilterSet().to_specs(lambda f: column(f)) == []


class TestTextSearchSpec:
    def test_ilike_or_over_fields(self):
        spec = TextSearchSpec("иванов", (column("title"), column("description")))
        sql = _sql(spec.apply(select(column("id"))))
        assert sql.count("ILIKE") == 2
        # literal_binds экранирует % как %% (psycopg2-стиль) — на исполнении это '%иванов%'
        assert "'%%иванов%%'" in sql
        assert "OR" in sql

    def test_strips_query(self):
        spec = TextSearchSpec("  иванов  ", (column("title"),))
        sql = _sql(spec.apply(select(column("id"))))
        assert "'%%иванов%%'" in sql

    def test_empty_query_rejected(self):
        with pytest.raises(QueryValidationError):
            TextSearchSpec("   ", (column("title"),))

    def test_no_fields_rejected(self):
        with pytest.raises(QueryValidationError):
            TextSearchSpec("x", ())


class TestBuildSpecs:
    def test_empty_q_is_list_mode(self):
        req = SearchRequest(q="")
        assert build_specs(req, lambda f: column(f), search_fields=("title",)) == []

    def test_whitespace_q_is_list_mode(self):
        req = SearchRequest(q="   ")
        assert build_specs(req, lambda f: column(f), search_fields=("title",)) == []

    def test_none_q_is_list_mode(self):
        req = SearchRequest(q=None)
        assert build_specs(req, lambda f: column(f), search_fields=("title",)) == []

    def test_filters_and_q_compose(self):
        req = SearchRequest(
            q="иванов",
            filters=FilterSet((Filter("status", FilterOperator.EQ, "initiated"),)),
        )
        specs = build_specs(req, lambda f: column(f), search_fields=("title",))
        assert len(specs) == 2
        assert isinstance(specs[0], FilterSpec)
        assert isinstance(specs[1], TextSearchSpec)
        sql = _sql(specs[0].apply(specs[1].apply(select(column("id")))))
        assert "status = 'initiated'" in sql
        assert "ILIKE" in sql

    def test_unknown_filter_field_raises_422(self):
        req = SearchRequest(filters=FilterSet((Filter("bogus", FilterOperator.EQ, 1),)))

        def resolver(field: str):
            if field != "status":
                raise QueryValidationError(
                    f"Unknown filter field {field!r}",
                    details={"field": field},
                )
            return column(field)

        with pytest.raises(QueryValidationError) as exc:
            build_specs(req, resolver, search_fields=("title",))
        assert exc.value.details["field"] == "bogus"

    def test_q_without_search_fields_rejected(self):
        req = SearchRequest(q="иванов")
        with pytest.raises(QueryValidationError):
            build_specs(req, lambda f: column(f), search_fields=())


class TestResolveSort:
    def test_default_sort(self):
        contract = SORT_CONTRACTS[EntityType.DEAL]
        columns = {"created_at": column("created_at"), "price": column("price")}
        resolved = resolve_sort(None, columns, column("id"), contract)
        assert [(c.name, desc) for c, desc in resolved] == [
            ("created_at", True),
            ("id", False),
        ]

    def test_explicit_sort_asc(self):
        contract = SORT_CONTRACTS[EntityType.DEAL]
        columns = {"created_at": column("created_at"), "price": column("price")}
        resolved = resolve_sort(
            SortSpec("price", SortDirection.ASC), columns, column("id"), contract
        )
        assert [(c.name, desc) for c, desc in resolved] == [
            ("price", False),
            ("id", False),
        ]

    def test_unknown_field_raises_422(self):
        contract = SORT_CONTRACTS[EntityType.DEAL]
        with pytest.raises(QueryValidationError) as exc:
            resolve_sort(
                SortSpec("bogus"),
                {"created_at": column("created_at")},
                column("id"),
                contract,
            )
        assert exc.value.status_code == 422
        assert exc.value.details["field"] == "bogus"

    def test_id_tie_break_always_present(self):
        contract = SORT_CONTRACTS[EntityType.DEAL]
        columns = {"created_at": column("created_at"), "status": column("status")}
        id_col = column("id")
        for sort in (None, SortSpec("status")):
            resolved = resolve_sort(sort, columns, id_col, contract)
            assert (resolved[-1][0].name, resolved[-1][1]) == ("id", False)

    def test_deterministic_same_input_same_output(self):
        contract = SORT_CONTRACTS[EntityType.DEAL]
        columns = {"created_at": column("created_at"), "price": column("price")}
        id_col = column("id")
        first = resolve_sort(SortSpec("price", SortDirection.DESC), columns, id_col, contract)
        second = resolve_sort(SortSpec("price", SortDirection.DESC), columns, id_col, contract)
        assert [(c.name, d) for c, d in first] == [(c.name, d) for c, d in second]

    def test_with_real_deal_model_columns(self):
        from backend.models.deal import Deal

        contract = SORT_CONTRACTS[EntityType.DEAL]
        columns = {
            "created_at": Deal.created_at,
            "updated_at": Deal.updated_at,
            "price": Deal.transaction_price,
            "status": Deal.status,
        }
        resolved = resolve_sort(None, columns, Deal.id, contract)
        order_by = [c.desc() if desc else c.asc() for c, desc in resolved]
        sql = _sql(select(Deal.id).order_by(*order_by))
        assert "ORDER BY app.deals.created_at DESC, app.deals.deal_id ASC" in sql
