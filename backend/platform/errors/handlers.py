"""FastAPI exception handlers mapping domain/platform errors to RFC 7807 responses."""
from fastapi import Request
from fastapi.responses import JSONResponse
import logging

from backend.platform.errors.base import RealtorOSError, MissingTenantContextError
from backend.platform.errors.problem_details import ProblemDetails

logger = logging.getLogger("backend.platform.errors")


async def realtoros_exception_handler(request: Request, exc: RealtorOSError) -> JSONResponse:
    """Format RealtorOSError into RFC 7807 JSON response."""
    correlation_id = getattr(request.state, "correlation_id", "unknown") if hasattr(request, "state") else "unknown"
    
    if isinstance(exc, MissingTenantContextError) or exc.status_code >= 500:
        logger.critical(
            "CRITICAL SERVER ERROR: code=%s, status=%s, path=%s, correlation=%s, error=%s",
            exc.code, exc.status_code, request.url.path, correlation_id, exc.message
        )
    else:
        logger.warning(
            "Application error: code=%s, status=%s, path=%s, correlation=%s, error=%s",
            exc.code, exc.status_code, request.url.path, correlation_id, exc.message
        )

    problem = ProblemDetails(
        type=f"https://errors.realtoros.ru/errors/{exc.code.lower().replace('_', '-')}",
        title=exc.code.replace("_", " ").title(),
        status=exc.status_code,
        detail=exc.message if exc.status_code < 500 else "An internal server context error occurred.",
        code=exc.code,
        correlation_id=correlation_id,
        invalid_params=exc.details if exc.status_code < 500 else None,
    )

    return JSONResponse(
        status_code=exc.status_code,
        content=problem.model_dump(exclude_none=True),
        headers={"Content-Type": "application/problem+json"},
    )
