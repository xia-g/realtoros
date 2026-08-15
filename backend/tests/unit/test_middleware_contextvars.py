"""P2 (D6) — RequestContextMiddleware structlog contextvars bind/unbind tests.

Verifies that during request handling the structlog contextvars carry
request_id/correlation_id (so every log event emitted in the request merges
them via merge_contextvars), and that they are ALWAYS unbound afterwards —
on BOTH the success and the exception path — while the existing
request_completed event and request-context reset behavior are preserved.
"""

from __future__ import annotations

import pytest
import structlog
from httpx import ASGITransport, AsyncClient
from starlette.responses import JSONResponse
from structlog.testing import capture_logs

from backend.core.context.request_context import get_request_context
from backend.core.middleware.request_context import RequestContextMiddleware


def _make_app(capture: dict) -> RequestContextMiddleware:
    """Minimal ASGI app that snapshots contextvars + request context."""

    async def inner(scope, receive, send):
        capture["contextvars"] = dict(structlog.contextvars.get_contextvars())
        capture["request_ctx"] = get_request_context()
        response = JSONResponse({"ok": True})
        await response(scope, receive, send)

    return RequestContextMiddleware(inner)


class TestMiddlewareContextvarsBind:
    @pytest.mark.asyncio
    async def test_binds_ids_during_request(self):
        capture: dict = {}
        app = _make_app(capture)
        transport = ASGITransport(app=app)
        headers = {"X-Request-ID": "rid-123", "X-Correlation-ID": "cid-456"}
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            await client.get("/health", headers=headers)
        assert capture["contextvars"]["request_id"] == "rid-123"
        assert capture["contextvars"]["correlation_id"] == "cid-456"
        # RequestContext itself is still set inside the handler.
        assert capture["request_ctx"] is not None
        assert capture["request_ctx"].request_id == "rid-123"

    @pytest.mark.asyncio
    async def test_generated_ids_bound_when_headers_absent(self):
        capture: dict = {}
        app = _make_app(capture)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get("/health")
        assert len(capture["contextvars"]["request_id"]) == 16
        assert len(capture["contextvars"]["correlation_id"]) == 16
        # Response headers echo the same ids that were bound.
        assert response.headers["X-Request-ID"] == capture["contextvars"]["request_id"]
        assert response.headers["X-Correlation-ID"] == capture["contextvars"][
            "correlation_id"
        ]

    @pytest.mark.asyncio
    async def test_unbinds_after_success(self):
        capture: dict = {}
        app = _make_app(capture)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            await client.get("/health")
        # After the response, contextvars are empty in the caller context.
        assert structlog.contextvars.get_contextvars() == {}
        assert get_request_context() is None

    @pytest.mark.asyncio
    async def test_unbinds_after_exception(self):
        async def inner(scope, receive, send):
            raise RuntimeError("boom")

        app = RequestContextMiddleware(inner)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            with pytest.raises(RuntimeError):
                await client.get("/health")
        # The exception path must also unbind (finally) and reset context.
        assert structlog.contextvars.get_contextvars() == {}
        assert get_request_context() is None

    @pytest.mark.asyncio
    async def test_request_completed_event_keeps_ids(self, monkeypatch):
        # Patch the middleware's module logger directly instead of using
        # structlog capture_logs: in the full suite other tests reconfigure
        # structlog globally, which makes capture_logs flaky. Patching the
        # concrete logger object is immune to that global state.
        import backend.core.middleware.request_context as rc_mod
        from unittest.mock import MagicMock

        fake_logger = MagicMock()
        monkeypatch.setattr(rc_mod, "logger", fake_logger)

        capture: dict = {}
        app = _make_app(capture)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            await client.get(
                "/health",
                headers={"X-Request-ID": "rid-999", "X-Correlation-ID": "cid-888"},
            )

        info_calls = fake_logger.info.call_args_list
        completed = [c for c in info_calls if c.args and c.args[0] == "request_completed"]
        assert len(completed) == 1
        kwargs = completed[0].kwargs
        assert kwargs["request_id"] == "rid-999"
        assert kwargs["correlation_id"] == "cid-888"
        assert kwargs["path"] == "/health"
