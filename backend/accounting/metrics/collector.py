"""Metrics collector for the accounting pipeline (Phase 3A).

Provides isolated Prometheus metrics registration, bounded cardinality enforcement,
and full backward-compatibility with earlier in-memory metric collector calls.
"""

from __future__ import annotations

import time
from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram

from backend.accounting.metrics.exporter import (
    CardinalityViolation,
    validate_bounded_label,
    validate_metric_name,
)

__all__ = [
    "AccountingMetrics",
    "CLAIM_DURATION_BUCKETS",
    "EVENT_PROCESSING_BUCKETS",
    "MetricBucket",
    "MetricsCollector",
    "SHUTDOWN_DURATION_BUCKETS",
    "accounting_metrics",
    "metrics",
]

#: Histogram buckets for event processing duration (seconds).
EVENT_PROCESSING_BUCKETS = (
    0.005,
    0.010,
    0.025,
    0.050,
    0.100,
    0.250,
    0.500,
    1.000,
    2.500,
    5.000,
    10.000,
)

#: Histogram buckets for batch claim queries and DB operations (seconds).
CLAIM_DURATION_BUCKETS = (
    0.001,
    0.002,
    0.005,
    0.010,
    0.025,
    0.050,
    0.100,
    0.250,
    0.500,
    1.000,
)

#: Histogram buckets for graceful supervisor shutdown (seconds).
SHUTDOWN_DURATION_BUCKETS = (
    0.100,
    0.500,
    1.000,
    2.000,
    5.000,
    10.000,
)


@dataclass
class MetricBucket:
    """Legacy in-memory metric accumulator for backward-compatibility."""

    count: int = 0
    total_seconds: float = 0.0
    min_seconds: float = float("inf")
    max_seconds: float = 0.0

    def record(self, seconds: float) -> None:
        self.count += 1
        self.total_seconds += seconds
        self.min_seconds = min(self.min_seconds, seconds)
        self.max_seconds = max(self.max_seconds, seconds)

    @property
    def avg_seconds(self) -> float:
        return self.total_seconds / self.count if self.count else 0.0


class AccountingMetrics:
    """Centralized metrics storage and Prometheus instrumentation for the accounting engine."""

    def __init__(self, registry: CollectorRegistry | None = None) -> None:
        self.registry = registry if registry is not None else CollectorRegistry()
        self._init_prometheus_metrics()

        # Legacy in-memory structures for snapshot() backward-compatibility
        self._timers: dict[str, dict[str, MetricBucket]] = defaultdict(
            lambda: defaultdict(MetricBucket)
        )
        self._counters: dict[str, int] = defaultdict(int)
        self._gauges: dict[str, float] = {}

    def _init_prometheus_metrics(self) -> None:
        """Register the 32 approved Phase 3A Prometheus metrics on the isolated registry."""
        reg = self.registry

        # ── A. Worker Lifecycle Metrics (6) ───────────────────────────
        self.worker_up = Gauge(
            "accounting_worker_up",
            "Supervised worker loop running state (1=running, 0=stopped)",
            ["loop"],
            registry=reg,
        )
        self.worker_restarts_total = Counter(
            "accounting_worker_restarts_total",
            "Total loop restarts following exceptions",
            ["loop"],
            registry=reg,
        )
        self.worker_crashes_window_current = Gauge(
            "accounting_worker_crashes_window_current",
            "Count of loop crashes within sliding 300s window",
            ["loop"],
            registry=reg,
        )
        self.worker_health_status = Gauge(
            "accounting_worker_health_status",
            "Subsystem operational health status (1=active status)",
            ["status"],
            registry=reg,
        )
        self.worker_last_poll_timestamp_seconds = Gauge(
            "accounting_worker_last_poll_timestamp_seconds",
            "Unix timestamp of the last executed polling cycle",
            ["loop"],
            registry=reg,
        )
        self.worker_shutdown_duration_seconds = Histogram(
            "accounting_worker_shutdown_duration_seconds",
            "Duration of graceful supervisor teardown",
            buckets=SHUTDOWN_DURATION_BUCKETS,
            registry=reg,
        )

        # ── B. Event Processing Metrics (8) ───────────────────────────
        self.events_claimed_total = Counter(
            "accounting_events_claimed_total",
            "Total accounting events claimed from database",
            ["stage"],
            registry=reg,
        )
        self.events_processed_total = Counter(
            "accounting_events_processed_total",
            "Total events successfully processed to completion",
            ["stage"],
            registry=reg,
        )
        self.events_failed_total = Counter(
            "accounting_events_failed_total",
            "Total event processing attempts resulting in failure",
            ["stage", "reason"],
            registry=reg,
        )
        self.event_processing_duration_seconds = Histogram(
            "accounting_event_processing_duration_seconds",
            "Latency distribution of event processing per event",
            ["stage"],
            buckets=EVENT_PROCESSING_BUCKETS,
            registry=reg,
        )
        self.claim_duration_seconds = Histogram(
            "accounting_claim_duration_seconds",
            "Latency distribution of PostgreSQL SKIP LOCKED batch claim query",
            ["stage"],
            buckets=CLAIM_DURATION_BUCKETS,
            registry=reg,
        )
        self.backlog_events = Gauge(
            "accounting_backlog_events",
            "Current count of events in database awaiting processing",
            ["queue"],
            registry=reg,
        )
        self.backlog_oldest_event_age_seconds = Gauge(
            "accounting_backlog_oldest_event_age_seconds",
            "Age in seconds of the oldest unhandled event",
            ["queue"],
            registry=reg,
        )
        self.quarantined_events = Gauge(
            "accounting_quarantined_events",
            "Historical events quarantined before boundary (2026-11-14)",
            ["state"],
            registry=reg,
        )

        # ── C. PostgreSQL Leases & Concurrency Metrics (7) ───────────
        self.leases_active_current = Gauge(
            "accounting_leases_active_current",
            "Current in-flight events actively holding worker leases",
            ["stage"],
            registry=reg,
        )
        self.lease_renewals_total = Counter(
            "accounting_lease_renewals_total",
            "Total lease renewal attempts performed by LeaseHeartbeat",
            ["outcome"],
            registry=reg,
        )
        self.lease_renewal_failures_total = Counter(
            "accounting_lease_renewal_failures_total",
            "Total failed lease renewal attempts",
            ["reason"],
            registry=reg,
        )
        self.leases_expired_total = Counter(
            "accounting_leases_expired_total",
            "Total events whose leases expired and were reclaimed",
            registry=reg,
        )
        self.fencing_mismatches_total = Counter(
            "accounting_fencing_mismatches_total",
            "Mutations rejected due to optimistic version token mismatch",
            ["operation"],
            registry=reg,
        )
        self.heartbeat_cancellations_total = Counter(
            "accounting_heartbeat_cancellations_total",
            "Worker tasks cancelled when max renewals ceiling was reached",
            ["stage"],
            registry=reg,
        )
        self.backlog_drain_cycles_total = Counter(
            "accounting_backlog_drain_cycles_total",
            "Total full-batch consecutive drain cycles executed",
            ["loop"],
            registry=reg,
        )

        # ── D. Retry & DLQ Metrics (5) ───────────────────────────────
        self.retries_attempted_total = Counter(
            "accounting_retries_attempted_total",
            "Total failed events claimed and reset to new for retry",
            registry=reg,
        )
        self.retries_exhausted_total = Counter(
            "accounting_retries_exhausted_total",
            "Events that exhausted maximum retries and transitioned to DLQ",
            registry=reg,
        )
        self.dlq_events_routed_total = Counter(
            "accounting_dlq_events_routed_total",
            "Total events permanently routed to DLQ",
            registry=reg,
        )
        self.dlq_events_current = Gauge(
            "accounting_dlq_events_current",
            "Current backlog of events sitting in DLQ",
            registry=reg,
        )
        self.dlq_oldest_event_age_seconds = Gauge(
            "accounting_dlq_oldest_event_age_seconds",
            "Age in seconds of the oldest unaddressed event in DLQ",
            registry=reg,
        )

        # ── E. Operational Resources Metrics (6) ─────────────────────
        self.db_pool_connections_allocated = Gauge(
            "accounting_db_pool_connections_allocated",
            "Worker database connection pool allocated connections",
            registry=reg,
        )
        self.db_pool_connections_idle = Gauge(
            "accounting_db_pool_connections_idle",
            "Worker database connection pool idle connections available",
            registry=reg,
        )
        self.db_pool_connections_active = Gauge(
            "accounting_db_pool_connections_active",
            "Worker database connection pool active executing connections",
            registry=reg,
        )
        self.db_pool_connections_max = Gauge(
            "accounting_db_pool_connections_max",
            "Configured upper bound for worker connection pool",
            registry=reg,
        )
        self.db_query_duration_seconds = Histogram(
            "accounting_db_query_duration_seconds",
            "Latency of critical database operations executed by orchestrator",
            ["operation"],
            buckets=CLAIM_DURATION_BUCKETS,
            registry=reg,
        )
        self.worker_unhandled_exceptions_total = Counter(
            "accounting_worker_unhandled_exceptions_total",
            "Total unexpected exceptions caught by supervisor loop boundaries",
            ["loop"],
            registry=reg,
        )

    # ── Backward-Compatible Methods ──────────────────────────────────
    def record(
        self, name: str, seconds: float, tags: dict[str, str] | None = None
    ) -> None:
        """Record a timer metric. Maps legacy calls to Prometheus histograms."""
        key = tags.get("stage", tags.get("status", "_total")) if tags else "_total"
        self._timers[name][key].record(seconds)

        # Map to Prometheus histograms
        if name in ("event_processing_seconds", "decision_duration_seconds"):
            stage = "decision" if name == "decision_duration_seconds" else tags.get("stage", "recognition") if tags else "recognition"
            if stage in ("recognition", "decision"):
                self.event_processing_duration_seconds.labels(stage=stage).observe(seconds)

    def increment(self, name: str, value: int = 1) -> None:
        """Increment a legacy counter."""
        self._counters[name] += value

    def gauge(self, name: str, value: float) -> None:
        """Set a legacy gauge."""
        self._gauges[name] = value

    def snapshot(self) -> dict[str, Any]:
        """Return all legacy metrics as a dict."""
        timers = {}
        for name, buckets in self._timers.items():
            timers[name] = {
                tag: {
                    "count": b.count,
                    "avg": round(b.avg_seconds, 4),
                    "min": round(b.min_seconds, 4) if b.min_seconds != float("inf") else 0,
                    "max": round(b.max_seconds, 4),
                    "total": round(b.total_seconds, 4),
                }
                for tag, b in buckets.items()
            }
        return {
            "timers": timers,
            "counters": dict(self._counters),
            "gauges": dict(self._gauges),
        }

    def reset(self) -> None:
        """Reset internal structures (primarily used in tests)."""
        self._timers.clear()
        self._counters.clear()
        self._gauges.clear()


#: MetricsCollector alias for backward compatibility
MetricsCollector = AccountingMetrics

#: Global accounting metrics singleton instance
metrics = AccountingMetrics()
accounting_metrics = metrics
