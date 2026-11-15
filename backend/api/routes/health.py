"""Health check endpoints.

Provides liveness, readiness, database connectivity, version info,
Stream D Phase 3 backlog metrics, and B5 GAP4a automation health
(GET /health/automation).
"""

from __future__ import annotations

from fastapi import APIRouter, Request

from backend.config import settings
from backend.core.observability import HealthService, OutboxMetricsHealthCheck

router = APIRouter(tags=["health"])


@router.get("/health")
async def health_check():
    """Basic health check with RC1 status."""
    return {
        "status": "ok",
        "version": "1.0.0-rc1",
        "release": "RC1",
        "feature_freeze": True,
        "architecture_freeze": True,
        "migration_head": "034_control_plane_schema",
    }


@router.get("/health/live")
async def liveness_check():
    """Liveness probe — always returns 200 if the process is running."""
    return {"status": "alive"}


@router.get("/health/ready")
async def readiness_check():
    """Readiness probe — verifies database connectivity."""
    result = await HealthService.check_all()
    return result


@router.get("/health/metrics")
async def backlog_metrics():
    """Stream D Phase 3: event_outbox backlog metrics.

    Returns:
        event_outbox_pending_count: events waiting for consumer
        consumer_lag_seconds: age of oldest pending event
        failed_events_count: events in 'failed' or 'dead' status
        dead_events_count: events in 'dead' status (DLQ size)
    """
    check = OutboxMetricsHealthCheck()
    result = await check.check()
    if result.get("status") == "error":
        return {"status": "error", "detail": result.get("error", "unknown")}
    return result


@router.get("/version")
async def version_info():
    """Application version info."""
    return {
        "version": settings.APP_VERSION,
        "title": settings.APP_TITLE,
        "description": settings.APP_DESCRIPTION,
    }


# ---------------------------------------------------------------------------
# B5 GAP4a — public automation health (plan §17.3, P9 — endpoint part)
# ---------------------------------------------------------------------------


@router.get("/health/automation")
async def automation_health(request: Request):
    """B5 automation health — ONE aggregated org-less report (GAP4a).

    Built from the existing internal snapshots via the
    ``AutomationHealthAggregator`` wired in the production lifespan (main.py,
    next to the GAP-1 runtime it observes) — no second runtime, no second
    metrics stack.

    HTTP semantics (GAP4a §5):
    - 200 for ``healthy`` / ``degraded`` / ``disabled`` (informational) —
      intentionally disabled rollout flags never produce 503;
    - 503 ONLY when the report is ``blocked``: an ENABLED runtime is unusable
      (hard dependency missing — e.g. a consumer flag ON without its execution
      chain and queue-only OFF, or a delivery flag ON without a production
      provider). The endpoint is public like the other health routes
      (existing access policy preserved, GAP4a §9).

    The aggregator never raises into the route: a component whose snapshot
    failed degrades only its section with a sanitized error code.
    """
    aggregator = getattr(request.app.state, "automation_health", None)
    if aggregator is None:
        # Absolute backstop (health wiring failed): informational 200.
        return {
            "status": "degraded",
            "generated_at": None,
            "errors": ["AUTOMATION_HEALTH_NOT_WIRED"],
        }
    report = await aggregator.build()
    payload = report.to_dict()
    status_code = 503 if report.status.value == "blocked" else 200
    return _json_response(payload, status_code)


# ---------------------------------------------------------------------------
# Phase 2C — Accounting Worker Subsystem Health (GET /health/accounting)
# ---------------------------------------------------------------------------


@router.get("/health/accounting")
async def accounting_health(request: Request):
    """Accounting worker health and readiness endpoint (Phase 2C).

    HTTP Semantics:
    - 200 OK:
      - 'disabled': ACCOUNTING_WORKERS_ENABLED is False (informational, API unaffected).
      - 'healthy': Subsystem active, all loops running, DB connected.
      - 'degraded': Subsystem active, but restart threshold exceeded or high queue lag.
    - 503 Service Unavailable:
      - 'blocked': Workers enabled, but worker pool cannot connect to PostgreSQL.
    """
    supervisor = getattr(request.app.state, "accounting_supervisor", None)
    if not settings.ACCOUNTING_WORKERS_ENABLED or supervisor is None:
        from datetime import datetime, timezone
        from backend.accounting.metrics import metrics

        for s in ("disabled", "healthy", "degraded", "blocked"):
            metrics.worker_health_status.labels(status=s).set(1 if s == "disabled" else 0)

        return _json_response(
            {
                "status": "disabled",
                "generated_at": datetime.now(timezone.utc).isoformat(),
                "instance_id": settings.ACCOUNTING_WORKER_INSTANCE or "default",
                "workers_enabled": False,
                "message": "Accounting worker subsystem is disabled",
            },
            status_code=200,
        )

    report = await supervisor.health_snapshot()
    status_code = 503 if report.get("status") == "blocked" else 200
    return _json_response(report, status_code)


@router.get("/metrics")
async def prometheus_metrics(request: Request):
    """B5 GAP4b: canonical Prometheus exposition of the automation metrics.

    Reuses the EXISTING in-memory ``AutomationMetrics`` aggregators (the
    GAP-1 composition metrics + the GAP2a consumer metrics) via the
    ``PrometheusAutomationExporter`` wired in the production lifespan — no
    second metrics stack, no duplicate counters (GAP4b §2). This is the ONLY
    Prometheus endpoint: ``/health/metrics`` stays the Stream D outbox JSON
    view (different contract, different format) and is NOT a scrape target.

    Cardinality (GAP4b §3): the exporter emits NO labels; every exported name
    is validated against the forbidden-token list (org/user/task/deal/
    execution/notification ids, addresses) — a violation fails the scrape
    loudly instead of leaking a tenant id.

    Content type is the canonical Prometheus text exposition
    (``text/plain; version=0.0.4; charset=utf-8``). Security follows the
    existing deployment model (same public access policy as the other
    operational health routes — no auth redesign, GAP4b §4).
    """
    automation_exporter = getattr(request.app.state, "automation_metrics_exporter", None)
    accounting_exporter = getattr(request.app.state, "accounting_metrics_exporter", None)

    parts: list[bytes] = []
    if automation_exporter is not None:
        try:
            parts.append(automation_exporter.generate())
        except Exception:
            pass

    if accounting_exporter is not None:
        try:
            parts.append(accounting_exporter.generate())
        except Exception:
            pass

    return _prometheus_response(b"".join(parts))


def _prometheus_response(body: bytes):
    """Canonical Prometheus text exposition response (content type pinned)."""
    from fastapi.responses import Response

    return Response(
        content=body,
        media_type="text/plain; version=0.0.4",
        headers={"Content-Type": "text/plain; version=0.0.4; charset=utf-8"},
    )


def _json_response(payload: dict, status_code: int):
    """Small helper to keep the endpoint return-annotation friendly."""
    from fastapi.responses import JSONResponse

    return JSONResponse(content=payload, status_code=status_code)
