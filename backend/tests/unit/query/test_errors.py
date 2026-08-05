"""Unit-тесты ошибок query-слоя (D1.2): QueryValidationError → 422 (B4 error-контракт)."""

from __future__ import annotations

from backend.application.query.errors import QueryValidationError
from backend.core.exceptions import AppError


class TestQueryValidationError:
    def test_is_app_error(self):
        assert issubclass(QueryValidationError, AppError)

    def test_422_contract(self):
        err = QueryValidationError("Bad sort field", details={"field": "bogus"})
        assert err.code == "QUERY_VALIDATION_ERROR"
        assert err.status_code == 422
        assert err.message == "Bad sort field"
        assert err.details == {"field": "bogus"}

    def test_defaults(self):
        err = QueryValidationError()
        assert err.code == "QUERY_VALIDATION_ERROR"
        assert err.status_code == 422
        assert err.message == "Invalid query parameter"
        assert err.details == {}

    def test_serializable(self):
        err = QueryValidationError("Bad limit", details={"limit": 0})
        assert err.to_dict() == {
            "error": "QUERY_VALIDATION_ERROR",
            "message": "Bad limit",
            "details": {"limit": 0},
        }

    def test_http_status_mapping(self):
        # error_handlers._http_status маппит неизвестные коды в 500 —
        # QueryValidationError несёт status_code=422 напрямую (AppError-контракт).
        assert QueryValidationError().status_code == 422
