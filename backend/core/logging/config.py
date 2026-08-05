"""Structured logging configuration using structlog.

Loggers: app, audit, lead, knowledge, integration, ai, security.
Environment modes: development (pretty), production (JSON).

Stream D Phase 3: logging is configured in two stages:
  1. _configure_structlog() — called at import time (before uvicorn)
  2. _attach_stream_handler() — called in lifespan startup (after uvicorn)
     This ensures our handler survives uvicorn's logging reconfiguration.
"""

from __future__ import annotations

import logging
import sys
from typing import Literal

import structlog

from backend.config import settings


def _resolve_mode(mode: Literal["development", "production"] | None = None) -> str:
    if mode is None:
        return "development" if settings.APP_DEBUG else "production"
    return mode


def _configure_structlog(mode: str) -> None:
    """Configure structlog processor chain (safe to call before uvicorn).

    This sets up structlog's internals but does NOT touch stdlib handlers.
    Uvicorn will later reconfigure stdlib logging — our StreamHandler
    is added afterwards by _attach_stream_handler().
    """
    timestamper = structlog.processors.TimeStamper(fmt="iso", utc=True)

    shared_processors: list[structlog.types.Processor] = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_log_level,
        structlog.stdlib.add_logger_name,
        timestamper,
        structlog.processors.StackInfoRenderer(),
        structlog.processors.UnicodeDecoder(),
    ]

    if mode == "development":
        processors = shared_processors + [
            structlog.dev.ConsoleRenderer(colors=True, sort_keys=False),
        ]
    else:
        processors = shared_processors + [
            structlog.processors.format_exc_info,
            structlog.processors.JSONRenderer(),
        ]

    structlog.configure(
        processors=processors,
        wrapper_class=structlog.stdlib.BoundLogger,
        context_class=dict,
        logger_factory=structlog.stdlib.LoggerFactory(),
        cache_logger_on_first_use=True,
    )


def _attach_stream_handler(mode: str) -> None:
    """Attach structlog-aware StreamHandler to root logger.

    Must be called AFTER uvicorn's logging initialization, otherwise
    uvicorn may replace our handler. Call from lifespan startup.

    In production mode → JSON to stdout → systemd journal picks it up.
    In development mode → pretty console output.
    """
    root_logger = logging.getLogger()
    root_logger.setLevel(logging.DEBUG if mode == "development" else logging.INFO)

    # Suppress noisy third-party loggers (after uvicorn may have reset them)
    for logger_name in ("uvicorn.access", "uvicorn.error", "sqlalchemy.engine"):
        logging.getLogger(logger_name).setLevel(logging.WARNING)

    # Remove any pre-existing StreamHandlers to avoid duplicates on reload
    for h in list(root_logger.handlers):
        if isinstance(h, logging.StreamHandler) and h.stream in (sys.stdout, sys.stderr):
            root_logger.removeHandler(h)

    handler = logging.StreamHandler(sys.stdout)
    handler.setLevel(logging.DEBUG if mode == "development" else logging.INFO)
    handler.setFormatter(
        structlog.stdlib.ProcessorFormatter(
            processor=structlog.dev.ConsoleRenderer()
            if mode == "development"
            else structlog.processors.JSONRenderer(),
        )
    )
    root_logger.addHandler(handler)


def configure_logging(
    mode: Literal["development", "production"] | None = None,
) -> None:
    """Configure structlog and standard library logging.

    Args:
        mode: Logging mode. Defaults to 'development' when APP_DEBUG is True,
              'production' otherwise.
    """
    resolved = _resolve_mode(mode)
    _configure_structlog(resolved)


def reattach_logging_handler(
    mode: Literal["development", "production"] | None = None,
) -> None:
    """Re-attach StreamHandler after uvicorn's logging init (call from lifespan).

    Structlog processors are already configured by configure_logging().
    This attaches the StreamHandler that uvicorn may have displaced.
    """
    resolved = _resolve_mode(mode)
    _attach_stream_handler(resolved)


_LOG_NAMES = frozenset({
    "app", "audit", "lead", "knowledge",
    "integration", "ai", "security",
    "backend", "backend.infrastructure", "backend.infrastructure.consumers",
})


def get_logger(name: str) -> structlog.stdlib.BoundLogger:
    """Get a named structlog logger.

    Args:
        name: One of: app, audit, lead, knowledge, integration, ai, security.

    Returns:
        A structlog BoundLogger scoped to 'real_estate_os.{name}'.
    """
    if name not in _LOG_NAMES:
        name = "app"
    return structlog.get_logger(f"real_estate_os.{name}")


# Pre-created loggers for convenience
app_logger = get_logger("app")
audit_logger = get_logger("audit")
lead_logger = get_logger("lead")
knowledge_logger = get_logger("knowledge")
integration_logger = get_logger("integration")
ai_logger = get_logger("ai")
security_logger = get_logger("security")
