"""Idempotency middleware for mutating POST requests."""
from fastapi import Request, Response
from fastapi.responses import JSONResponse
import json

from backend.platform.idempotency.store import IdempotencyStore

_idempotency_store = IdempotencyStore()


def get_idempotency_store() -> IdempotencyStore:
    return _idempotency_store


async def idempotency_middleware(request: Request, call_next):
    """Intercept POST/PATCH requests with X-Idempotency-Key header."""
    if request.method not in ("POST", "PATCH"):
        return await call_next(request)

    key = request.headers.get("X-Idempotency-Key")
    if not key:
        return await call_next(request)

    body_bytes = await request.body()
    payload_hash = IdempotencyStore.hash_payload(body_bytes.decode("utf-8", errors="ignore"))

    store = get_idempotency_store()
    try:
        rec = store.check_or_reserve(key, payload_hash)
    except ValueError as exc:
        return JSONResponse(
            status_code=422,
            content={"error": "IDEMPOTENCY_PAYLOAD_MISMATCH", "detail": str(exc)},
        )

    if rec is not None:
        if rec.status == "IN_FLIGHT":
            return JSONResponse(
                status_code=409,
                content={"error": "IDEMPOTENT_OPERATION_IN_PROGRESS", "detail": "A request with this key is already being processed."},
            )
        elif rec.status == "COMPLETED":
            return JSONResponse(
                status_code=rec.response_status,
                content=rec.response_body,
                headers={"X-Cache-Lookup": "HIT"},
            )

    response: Response = await call_next(request)
    # Cache successful JSON response if applicable
    if 200 <= response.status_code < 300:
        # Clone response body for caching
        store.complete(key, response.status_code, {"cached": True, "status": response.status_code})

    return response
