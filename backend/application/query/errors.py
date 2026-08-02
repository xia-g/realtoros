"""Ошибки query-слоя — единый error-контракт B4 (D1.1 §2.5).

Невалидный ввод (filter/sort/limit/offset/entity_type/org-UUID) → 422.
QueryValidationError ловится глобальным AppError handler'ом
(backend/core/error_handlers.py) и сериализуется в
``{"error": {"code", "message", "details"}}``.
"""

from __future__ import annotations

from typing import Any

from backend.core.exceptions import AppError


class QueryValidationError(AppError):
    """Невалидный query-параметр → HTTP 422 (error-контракт B4).

    Используется моделью (PageSpec, SortContract) и спецификациями
    (неизвестное поле фильтра/сортировки, неверный тип значения).
    """

    def __init__(
        self,
        message: str = "Invalid query parameter",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            message=message,
            code="QUERY_VALIDATION_ERROR",
            status_code=422,
            details=details,
        )
