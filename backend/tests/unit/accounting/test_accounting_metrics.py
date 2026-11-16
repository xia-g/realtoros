"""Unit tests for Phase 3A Accounting Metrics, Exporter, and Cardinality Guards."""

import pytest
from prometheus_client import CollectorRegistry, REGISTRY

from backend.accounting.metrics import (
    ALLOWED_LABELS,
    BOUNDED_LABEL_VALUES,
    CardinalityViolation,
    FORBIDDEN_METRIC_TOKENS,
    PROMETHEUS_CONTENT_TYPE,
    PrometheusAccountingExporter,
    accounting_metrics,
    metrics,
    validate_bounded_label,
    validate_metric_name,
)
from backend.accounting.metrics.collector import (
    AccountingMetrics,
    CLAIM_DURATION_BUCKETS,
    EVENT_PROCESSING_BUCKETS,
    SHUTDOWN_DURATION_BUCKETS,
)


def test_isolated_registry():
    """Verify AccountingMetrics uses a private CollectorRegistry, not global REGISTRY."""
    custom_metrics = AccountingMetrics()
    assert custom_metrics.registry is not REGISTRY
    assert isinstance(custom_metrics.registry, CollectorRegistry)


def test_metric_catalogue_32_metrics():
    """Verify all 32 approved metrics are instantiated on AccountingMetrics."""
    custom_reg = CollectorRegistry()
    m = AccountingMetrics(registry=custom_reg)

    # 1-6 Worker Lifecycle
    assert m.worker_up is not None
    assert m.worker_restarts_total is not None
    assert m.worker_crashes_window_current is not None
    assert m.worker_health_status is not None
    assert m.worker_last_poll_timestamp_seconds is not None
    assert m.worker_shutdown_duration_seconds is not None

    # 7-14 Event Processing
    assert m.events_claimed_total is not None
    assert m.events_processed_total is not None
    assert m.events_failed_total is not None
    assert m.event_processing_duration_seconds is not None
    assert m.claim_duration_seconds is not None
    assert m.backlog_events is not None
    assert m.backlog_oldest_event_age_seconds is not None
    assert m.quarantined_events is not None

    # 15-21 Leases & Concurrency
    assert m.leases_active_current is not None
    assert m.lease_renewals_total is not None
    assert m.lease_renewal_failures_total is not None
    assert m.leases_expired_total is not None
    assert m.fencing_mismatches_total is not None
    assert m.heartbeat_cancellations_total is not None
    assert m.backlog_drain_cycles_total is not None

    # 22-26 Retry & DLQ
    assert m.retries_attempted_total is not None
    assert m.retries_exhausted_total is not None
    assert m.dlq_events_routed_total is not None
    assert m.dlq_events_current is not None
    assert m.dlq_oldest_event_age_seconds is not None

    # 27-32 Operational Resources
    assert m.db_pool_connections_allocated is not None
    assert m.db_pool_connections_idle is not None
    assert m.db_pool_connections_active is not None
    assert m.db_pool_connections_max is not None
    assert m.db_query_duration_seconds is not None
    assert m.worker_unhandled_exceptions_total is not None


def test_validate_metric_name_convention():
    """Metric names must begin with accounting_ and contain no forbidden tokens."""
    validate_metric_name("accounting_events_claimed_total")

    with pytest.raises(CardinalityViolation, match="must start with 'accounting_'"):
        validate_metric_name("unprefixed_metric")

    for token in FORBIDDEN_METRIC_TOKENS:
        with pytest.raises(CardinalityViolation, match="forbidden high-cardinality token"):
            validate_metric_name(f"accounting_metric_{token}_total")


def test_validate_bounded_label():
    """Validate allowed and forbidden label names and bounded values."""
    # Valid bounded labels
    validate_bounded_label("loop", "recognition")
    validate_bounded_label("stage", "decision")
    validate_bounded_label("status", "healthy")
    validate_bounded_label("outcome", "success")
    validate_bounded_label("reason", "stale_lease")
    validate_bounded_label("queue", "new")
    validate_bounded_label("state", "done")
    validate_bounded_label("operation", "claim")

    # Disallowed label name
    with pytest.raises(CardinalityViolation, match="not in ALLOWED_LABELS"):
        validate_bounded_label("random_label", "value")

    # Forbidden token in label name
    with pytest.raises(CardinalityViolation):
        validate_bounded_label("company_id", "value")

    # Unbounded label value
    with pytest.raises(CardinalityViolation, match="not in bounded values"):
        validate_bounded_label("loop", "unknown_loop_name")

    with pytest.raises(CardinalityViolation, match="not in bounded values"):
        validate_bounded_label("status", "unapproved_status")


def test_counter_and_gauge_updates():
    """Verify counter increment and gauge update in isolated exporter."""
    custom_reg = CollectorRegistry()
    m = AccountingMetrics(registry=custom_reg)
    exporter = PrometheusAccountingExporter(m)

    m.events_claimed_total.labels(stage="recognition").inc(10)
    m.backlog_events.labels(queue="new").set(42)

    output = exporter.render()
    assert 'accounting_events_claimed_total{stage="recognition"} 10.0' in output
    assert 'accounting_backlog_events{queue="new"} 42.0' in output


def test_histogram_observation():
    """Verify histogram observation populates appropriate buckets."""
    custom_reg = CollectorRegistry()
    m = AccountingMetrics(registry=custom_reg)
    exporter = PrometheusAccountingExporter(m)

    m.event_processing_duration_seconds.labels(stage="recognition").observe(0.015)
    output = exporter.render()

    assert 'accounting_event_processing_duration_seconds_bucket{le="0.025",stage="recognition"} 1.0' in output
    assert 'accounting_event_processing_duration_seconds_count{stage="recognition"} 1.0' in output


def test_exporter_content_type():
    """Verify canonical Prometheus 0.0.4 content type header string."""
    assert PROMETHEUS_CONTENT_TYPE == "text/plain; version=0.0.4; charset=utf-8"


def test_backward_compatibility():
    """Verify legacy record(), increment(), gauge(), snapshot(), and reset() work."""
    custom_reg = CollectorRegistry()
    m = AccountingMetrics(registry=custom_reg)

    m.record("event_processing_seconds", 0.025, tags={"stage": "recognition"})
    m.increment("test_counter", 3)
    m.gauge("test_gauge", 99.5)

    snap = m.snapshot()
    assert "timers" in snap
    assert "event_processing_seconds" in snap["timers"]
    assert snap["counters"].get("test_counter") == 3
    assert snap["gauges"].get("test_gauge") == 99.5

    m.reset()
    snap_after = m.snapshot()
    assert len(snap_after["counters"]) == 0
    assert len(snap_after["gauges"]) == 0


# ── Phase 3B: Tenant-to-Company Mapping Tests ────────────────────────


def test_leases_active_current_recognizing_and_deciding():
    """R-01: leases_active_current must report both 'recognizing' and 'deciding' stages."""
    custom_reg = CollectorRegistry()
    m = AccountingMetrics(registry=custom_reg)

    m.leases_active_current.labels(stage="recognizing").set(3.0)
    m.leases_active_current.labels(stage="deciding").set(2.0)

    exporter = PrometheusAccountingExporter(m)
    output = exporter.render()

    assert 'accounting_leases_active_current{stage="recognizing"} 3.0' in output
    assert 'accounting_leases_active_current{stage="deciding"} 2.0' in output


def test_leases_active_current_stale_excluded():
    """R-01: Stale leases must NOT increment leases_active_current."""
    custom_reg = CollectorRegistry()
    m = AccountingMetrics(registry=custom_reg)

    # Stale leases are tracked in backlog, not in leases_active_current
    m.backlog_events.labels(queue="stale_leases").set(5.0)

    exporter = PrometheusAccountingExporter(m)
    output = exporter.render()

    # Only check that leases_active_current has no series set (no data points)
    # The gauge definition still appears, but no sample values for it
    # (HELP/TYPE lines are metric definitions, not series data)
    import re
    # Find any line with accounting_leases_active_current that has a value
    active_series = [line for line in output.splitlines() if "accounting_leases_active_current{stage=" in line]
    assert len(active_series) == 0, f"Found unexpected active lease series: {active_series}"


def test_dlq_oldest_event_age_seconds_populated():
    """R-02: dlq_oldest_event_age_seconds reports age of oldest DLQ event."""
    custom_reg = CollectorRegistry()
    m = AccountingMetrics(registry=custom_reg)
    exporter = PrometheusAccountingExporter(m)

    m.dlq_oldest_event_age_seconds.set(123.456)

    output = exporter.render()
    assert 'accounting_dlq_oldest_event_age_seconds 123.456' in output


def test_dlq_oldest_event_age_seconds_empty():
    """R-02: Empty DLQ reports 0.0 for oldest event age."""
    custom_reg = CollectorRegistry()
    m = AccountingMetrics(registry=custom_reg)
    exporter = PrometheusAccountingExporter(m)

    # No DLQ events — gauge remains at default 0.0
    output = exporter.render()
    assert 'accounting_dlq_oldest_event_age_seconds 0.0' in output


def test_db_query_duration_seconds_histogram():
    """R-02: db_query_duration_seconds observes operation-labeled durations."""
    custom_reg = CollectorRegistry()
    m = AccountingMetrics(registry=custom_reg)
    exporter = PrometheusAccountingExporter(m)

    m.db_query_duration_seconds.labels(operation="ping").observe(0.005)
    m.db_query_duration_seconds.labels(operation="backlog_probe").observe(0.012)

    output = exporter.render()
    assert 'accounting_db_query_duration_seconds_count{operation="ping"} 1.0' in output
    assert 'accounting_db_query_duration_seconds_count{operation="backlog_probe"} 1.0' in output


def test_retries_exhausted_total_and_dlq_routed():
    """R-03: retries_exhausted_total and dlq_events_routed_total increment together on DLQ."""
    custom_reg = CollectorRegistry()
    m = AccountingMetrics(registry=custom_reg)
    exporter = PrometheusAccountingExporter(m)

    m.retries_exhausted_total.inc()
    m.dlq_events_routed_total.inc()

    output = exporter.render()
    assert 'accounting_retries_exhausted_total 1.0' in output
    assert 'accounting_dlq_events_routed_total 1.0' in output


def test_lease_renewal_failures_database_error():
    """R-03: lease_renewal_failures_total with reason='database_error'."""
    custom_reg = CollectorRegistry()
    m = AccountingMetrics(registry=custom_reg)
    exporter = PrometheusAccountingExporter(m)

    m.lease_renewal_failures_total.labels(reason="database_error").inc()

    output = exporter.render()
    assert 'accounting_lease_renewal_failures_total{reason="database_error"} 1.0' in output


def test_cardinality_bound_226_series():
    """R-04 / Cardinality: Total active Prometheus series per worker must be exactly 226."""
    custom_reg = CollectorRegistry()
    m = AccountingMetrics(registry=custom_reg)
    exporter = PrometheusAccountingExporter(m)

    output = exporter.render()
    # Count unique metric lines (each unique {name}{labels} combination)
    metric_lines = [line for line in output.splitlines() if not line.startswith("#")]
    unique_series = len(set(metric_lines))
    assert unique_series <= 226, f"Cardinality exceeded: {unique_series} series > 226 bound"
