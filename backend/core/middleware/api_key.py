"""API-key authentication for agent/integration callers (DDL 117).

The key travels in ``X-API-Key`` (``Authorization: ApiKey <key>`` is accepted
too). A valid key is exchanged for a short-lived internal JWT with the same
claims the login endpoint issues; the request then continues through the normal
Bearer-based authorization stack, so routes, tenant binding and RLS are
unchanged. The raw key is never forwarded downstream.
"""

from __future__ import annotations

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse

from backend.core.auth.api_keys import (
    API_KEY_HEADER,
    mint_access_token,
    resolve_api_key,
)
from backend.core.logging import get_logger

logger = get_logger("api_key_auth")


class APIKeyAuthMiddleware(BaseHTTPMiddleware):
    """Turn a valid API key into a Bearer token before routing runs."""

    async def dispatch(self, request: Request, call_next):
        raw_key = request.headers.get(API_KEY_HEADER)
        if not raw_key:
            authorization = request.headers.get("authorization", "")
            scheme, _, value = authorization.partition(" ")
            if scheme.lower() == "apikey" and value.strip():
                raw_key = value.strip()
        if not raw_key:
            return await call_next(request)

        try:
            principal = await resolve_api_key(raw_key)
        except Exception:  # noqa: BLE001 — auth must fail closed, never 500
            logger.exception("api_key_resolve_failed")
            return _error_response(request, 503, "API_KEY_AUTH_UNAVAILABLE",
                                   "API key verification is temporarily unavailable.")

        if principal is None:
            logger.warning("api_key_rejected", path=request.url.path)
            return _error_response(request, 401, "INVALID_API_KEY",
                                   "API key is invalid, revoked or expired.")

        token = mint_access_token(principal)
        request.scope["headers"] = [
            (name, value)
            for name, value in request.scope["headers"]
            if name.lower() != b"authorization"
        ]
        request.scope["headers"].append(
            (b"authorization", f"Bearer {token}".encode("latin-1"))
        )
        request.scope.setdefault("state", {})["api_key"] = principal.as_scope_state()
        logger.info(
            "api_key_authenticated",
            path=request.url.path,
            key_id=str(principal.key_id),
            key_name=principal.key_name,
        )
        return await call_next(request)


def _error_response(request: Request, status_code: int, code: str, message: str) -> JSONResponse:
    state = request.scope.get("state") or {}
    error = {"code": code, "message": message}
    request_id = state.get("request_id")
    if request_id:
        error["request_id"] = str(request_id)
    return JSONResponse(status_code=status_code, content={"error": error})
