"""Ошибки knowledge-query-модели (D2.2).

Невалидный knowledge-запрос → 422 (error-контракт B4, D1.1 §2.5).
KnowledgeQueryValidationError — AppError-подкласс, ловится глобальным
AppError handler'ом (backend/core/error_handlers.py). Код переиспользует
``QUERY_VALIDATION_ERROR`` (зарегистрирован в ``_http_status`` D1.4 → 422),
поэтому правка error_handlers.py не требуется.
"""

from __future__ import annotations

from typing import Any

from backend.core.exceptions import AppError


class KnowledgeQueryValidationError(AppError):
    """Невалидный knowledge-query-параметр → HTTP 422 (error-контракт B4).

    Поднимается моделью (query.py) при нарушении валидационных правил D2.2:
    пустой subject/query, выход depth/limit за жёсткие границы, cursor +
    page-based пагинация одновременно, невалидный временной диапазон,
    отсутствие organization scope, неподдерживаемый тип.
    """

    def __init__(
        self,
        message: str = "Invalid knowledge query parameter",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            message=message,
            code="QUERY_VALIDATION_ERROR",
            status_code=422,
            details=details,
        )
