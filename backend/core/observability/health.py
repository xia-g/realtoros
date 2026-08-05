"""Health check framework with pluggable check providers.

Each check implements HealthCheckInterface.
HealthService.run_all() aggregates all registered checks.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from sqlalchemy import text

from backend.database import async_session_factory
from backend.core.logging import get_logger

logger = get_logger("app")


class HealthCheckInterface(ABC):
    """Interface for pluggable health checks."""

    @property
    @abstractmethod
    def name(self) -> str:
        """Unique check name used in health response."""
        ...

    @abstractmethod
    async def check(self) -> dict[str, Any]:
        """Run the check and return status information."""
        ...


class DatabaseHealthCheck(HealthCheckInterface):
    """Verifies database connectivity via a simple SELECT 1."""

    @property
    def name(self) -> str:
        return "database"

    async def check(self) -> dict[str, Any]:
        try:
            async with async_session_factory() as session:
                result = await session.execute(text("SELECT 1"))
                result.scalar_one()
                return {"status": "connected"}
        except Exception as exc:
            logger.error("database_health_check_failed", error=str(exc))
            return {"status": "disconnected", "error": str(exc)}


class AIHealthCheck(HealthCheckInterface):
    """Future: verify AI model availability."""

    @property
    def name(self) -> str:
        return "ai"

    async def check(self) -> dict[str, Any]:
        return {"status": "not_implemented"}


class EmbeddingHealthCheck(HealthCheckInterface):
    """Future: verify embedding service availability."""

    @property
    def name(self) -> str:
        return "embedding"

    async def check(self) -> dict[str, Any]:
        return {"status": "not_implemented"}


class OutboxMetricsHealthCheck(HealthCheckInterface):
    """Stream D Phase 3: event_outbox backlog metrics.

    Reports pending/failed/dead event counts and consumer lag.
    """

    @property
    def name(self) -> str:
        return "outbox_metrics"

    async def check(self) -> dict[str, Any]:
        try:
            async with async_session_factory() as session:
                # Pending events count
                pending_result = await session.execute(
                    text("SELECT COUNT(*) FROM event_outbox WHERE status = 'pending'")
                )
                pending_count = pending_result.scalar_one()

                # Failed events count (includes 'dead' status for full backlog picture)
                failed_result = await session.execute(
                    text(
                        "SELECT COUNT(*) FROM event_outbox "
                        "WHERE status IN ('failed', 'dead')"
                    )
                )
                failed_count = failed_result.scalar_one()

                # Dead events count
                dead_result = await session.execute(
                    text("SELECT COUNT(*) FROM event_outbox WHERE status = 'dead'")
                )
                dead_count = dead_result.scalar_one()

                # Consumer lag: age of oldest pending event (seconds)
                lag_result = await session.execute(
                    text(
                        "SELECT EXTRACT(EPOCH FROM (NOW() - MIN(created_at))) "
                        "FROM event_outbox WHERE status = 'pending'"
                    )
                )
                lag_seconds = lag_result.scalar_one()
                consumer_lag = float(lag_seconds) if lag_seconds is not None else 0.0

                return {
                    "status": "ok",
                    "event_outbox_pending_count": pending_count,
                    "consumer_lag_seconds": round(consumer_lag, 1),
                    "failed_events_count": failed_count,
                    "dead_events_count": dead_count,
                }
        except Exception as exc:
            logger.error("outbox_metrics_check_failed", error=str(exc))
            return {"status": "error", "error": str(exc)}


class TelegramHealthCheck(HealthCheckInterface):
    """Future: verify Telegram bot connectivity."""

    @property
    def name(self) -> str:
        return "telegram"

    async def check(self) -> dict[str, Any]:
        return {"status": "not_implemented"}


# Registry of all health checks
_REGISTERED_CHECKS: list[HealthCheckInterface] = [
    DatabaseHealthCheck(),
    AIHealthCheck(),
    EmbeddingHealthCheck(),
    TelegramHealthCheck(),
]


class HealthService:
    """Aggregates all registered health checks."""

    @staticmethod
    async def check_all() -> dict[str, Any]:
        results: dict[str, Any] = {"status": "ok", "checks": {}}
        all_ok = True

        for check in _REGISTERED_CHECKS:
            try:
                result = await check.check()
                results["checks"][check.name] = result
                if result.get("status") not in ("connected", "ok", "not_implemented"):
                    all_ok = False
            except Exception as exc:
                results["checks"][check.name] = {"status": "error", "error": str(exc)}
                all_ok = False

        results["status"] = "ok" if all_ok else "degraded"
        results["version"] = "0.2.0"
        return results
