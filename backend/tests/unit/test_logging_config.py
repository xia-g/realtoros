"""P2 (D6) — structlog format tests.

Verifies:
1. ``_resolve_mode``: development when APP_DEBUG, production otherwise.
2. configure_logging("production") -> JSONRenderer chain (valid JSON output).
3. configure_logging("development") -> ConsoleRenderer chain (pretty text).
4. structlog contextvars (request_id/correlation_id bound by the middleware)
   merge into rendered JSON events.
"""

from __future__ import annotations

import json

import pytest
import structlog

from backend.core.logging.config import _resolve_mode, configure_logging

# Logger passed to processors during manual render (add_logger_name needs .name).
_TEST_LOGGER = structlog.get_logger("test.format")


@pytest.fixture
def restore_structlog_config():
    cfg = structlog.get_config()
    yield
    structlog.configure(**cfg)


@pytest.fixture
def cleanup_contextvars():
    yield
    structlog.contextvars.clear_contextvars()


def _render(processors, event: dict) -> str:
    """Run the processor chain on an event dict; returns the rendered output."""
    for proc in processors:
        event = proc(_TEST_LOGGER, "info", event)
    assert isinstance(event, str)
    return event


class TestResolveMode:
    def test_development_when_app_debug(self, monkeypatch):
        monkeypatch.setattr("backend.core.logging.config.settings.APP_DEBUG", True)
        assert _resolve_mode() == "development"

    def test_production_when_not_debug(self, monkeypatch):
        monkeypatch.setattr("backend.core.logging.config.settings.APP_DEBUG", False)
        assert _resolve_mode() == "production"

    def test_explicit_mode_wins(self, monkeypatch):
        monkeypatch.setattr("backend.core.logging.config.settings.APP_DEBUG", True)
        assert _resolve_mode("production") == "production"
        monkeypatch.setattr("backend.core.logging.config.settings.APP_DEBUG", False)
        assert _resolve_mode("development") == "development"


class TestRendererSelection:
    def test_production_uses_json_renderer(self, restore_structlog_config):
        configure_logging("production")
        processors = structlog.get_config()["processors"]
        assert any(
            isinstance(p, structlog.processors.JSONRenderer) for p in processors
        )

    def test_development_uses_console_renderer(self, restore_structlog_config):
        configure_logging("development")
        processors = structlog.get_config()["processors"]
        assert any(isinstance(p, structlog.dev.ConsoleRenderer) for p in processors)


class TestRendering:
    def test_production_renders_valid_json(self, restore_structlog_config):
        configure_logging("production")
        rendered = _render(
            structlog.get_config()["processors"],
            {"event": "storage_op", "operation": "put", "outcome": "success"},
        )
        parsed = json.loads(rendered)
        assert parsed["event"] == "storage_op"
        assert parsed["operation"] == "put"
        assert parsed["outcome"] == "success"
        assert parsed["level"] == "info"

    def test_development_renders_pretty_text(self, restore_structlog_config):
        configure_logging("development")
        rendered = _render(
            structlog.get_config()["processors"],
            {"event": "storage_op", "operation": "get", "outcome": "success"},
        )
        assert "storage_op" in rendered
        # Pretty console output is NOT valid JSON.
        with pytest.raises(json.JSONDecodeError):
            json.loads(rendered)

    def test_contextvars_merge_into_json_event(
        self, restore_structlog_config, cleanup_contextvars
    ):
        configure_logging("production")
        structlog.contextvars.bind_contextvars(
            request_id="rid-cv", correlation_id="cid-cv"
        )
        try:
            rendered = _render(
                structlog.get_config()["processors"],
                {"event": "storage_op", "operation": "put", "outcome": "success"},
            )
        finally:
            structlog.contextvars.clear_contextvars()
        parsed = json.loads(rendered)
        assert parsed["request_id"] == "rid-cv"
        assert parsed["correlation_id"] == "cid-cv"
