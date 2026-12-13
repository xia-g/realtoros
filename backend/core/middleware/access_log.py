"""One ``audit.access_log`` row per HTTP request.

Records every call that reaches the app — status, duration, path template,
authenticated actor and tenant, client IP and user agent — including 4xx/5xx and
anonymous attempts (those are the interesting ones for an access trail). The
actor is resolved by verifying the bearer token with the same secret and
algorithm the auth routes use; an invalid token is logged as ANONYMOUS with
``outcome='denied'`` and never trusted.

Writing is queued and batched (:mod:`backend.core.audit.access_log`), so the
middleware adds no measurable latency to the request.
"""

from __future__ import annotations

import time

import jwt
from jwt.exceptions import PyJWTError
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response
from starlette.types import ASGIApp

from backend.config import settings
from backend.core.audit.access_log import SKIP_PREFIXES, record_access
from backend.core.context.request_context import get_request_context


class AccessLogMiddleware(BaseHTTPMiddleware):
    """Write an access-log row after the response is produced."""

    def __init__(self, app: ASGIApp) -> None:
        super().__init__(app)

    async def dispatch(
        self, request: Request, call_next: RequestResponseEndpoint
    ) -> Response:
        path = request.url.path
        if path.startswith(SKIP_PREFIXES):
            return await call_next(request)

        started = time.perf_counter()
        status_code: int | None = None
        try:
            response = await call_next(request)
            status_code = response.status_code
            return response
        except Exception:
            status_code = 500
            raise
        finally:
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            route = request.scope.get("route")
            template = getattr(route, "path", None) or path
            ctx = get_request_context()
            # The API-key middleware runs inside this one and records the key's
            # identity in the request state; prefer it over the raw header.
            api_key = (request.scope.get("state") or {}).get("api_key")
            if api_key:
                actor_type = "SERVICE"
                actor_ref = api_key.get("key_name")
                actor_user_id = api_key.get("user_id")
                tenant_id = api_key.get("tenant_id")
                token_state = "api_key"
            else:
                actor_type, actor_user_id, tenant_id, token_valid = _actor(request)
                actor_ref = None
                token_state = "valid" if token_valid else ("invalid" if _has_bearer(request) else "absent")
            outcome = "ok"
            if status_code is not None and status_code >= 500:
                outcome = "error"
            elif status_code is not None and status_code in (401, 403):
                outcome = "denied"
            record_access(
                channel="api",
                event_type="api.request",
                actor_type=actor_type,
                actor_user_id=actor_user_id,
                actor_ref=actor_ref,
                tenant_id=tenant_id,
                http_method=request.method,
                path=template,
                http_status=status_code,
                duration_ms=elapsed_ms,
                request_id=ctx.request_id if ctx else None,
                correlation_id=ctx.correlation_id if ctx else None,
                ip_address=request.client.host if request.client else None,
                user_agent=request.headers.get("user-agent"),
                outcome=outcome,
                detail={
                    "raw_path": path,
                    "query": str(request.url.query)[:512] or None,
                    "token": token_state,
                },
            )


def _has_bearer(request: Request) -> bool:
    header = request.headers.get("authorization") or ""
    return header.lower().startswith("bearer ")


def _actor(request: Request) -> tuple[str, str | None, str | None, bool]:
    """(actor_type, user_id, tenant_id, token_valid) from the bearer token."""

    header = request.headers.get("authorization") or ""
    if not header.lower().startswith("bearer "):
        return "ANONYMOUS", None, None, False
    token = header[7:].strip()
    try:
        payload = jwt.decode(
            token,
            settings.SECRET_KEY,
            algorithms=[settings.JWT_ALGORITHM],
            options={"verify_exp": True},
        )
    except PyJWTError:
        return "ANONYMOUS", None, None, False
    user_id = payload.get("sub")
    if not user_id:
        return "ANONYMOUS", None, None, False
    return "USER", str(user_id), (str(payload["tid"]) if payload.get("tid") else None), True


__all__ = ["AccessLogMiddleware"]
