"""B5 GAP4b — canonical Prometheus export tests (plan §17.2, GAP4b §2–§5).

Covers ``backend/infrastructure/automation/metrics_export.py``
(``PrometheusAutomationExporter`` / ``AutomationMetricsCollector``, the
read-only Prometheus view over the EXISTING in-memory ``AutomationMetrics``
aggregators) and the ``GET /metrics`` route (``backend/api/routes/health.py``):

Canonical exposition (GAP4b §4)
- the endpoint answers with the canonical content type
  (``text/plain; version=0.0.4; charset=utf-8``) — never OpenMetrics;
- an UNWIRED exporter still answers a valid EMPTY exposition (a scrape target
  never 500s/404s on boot races);
- scheduler / execution / consumer (GAP2a) / SLA / notification families are
  all exported from the SAME aggregators the services increment — no second
  metrics stack, no duplicate counters (GAP4b §2).

Merging / idempotency (GAP4b §2, §5)
- counters SUM across sources, summaries carry exact count/sum, gauges are
  single-owner; repeated scrapes never mutate the aggregators and never
  duplicate a series; ``register()`` is idempotent (the underlying registry
  rejects a second register of the same collector — the guard exists for a
  reason); every exporter owns a FRESH registry.

Cardinality guard (GAP4b §3 — HARD, plan §11.2)
- ``ALLOWED_LABELS`` is intentionally EMPTY; the exposition carries NO labels;
- every exported name is validated against ``FORBIDDEN_METRIC_TOKENS`` (org /
  user / task / deal / execution / notification ids, correlation ids,
  addresses) — a violation raises ``CardinalityViolation`` (fail loud);
- AST guard: the 11 metric-RECORDING modules (services/infrastructure that
  call ``increment`` / ``record_duration`` / ``set_gauge`` with a metric
  name) can never introduce such a name; the aggregator-definition module
  (``observability.py``) is guarded via its exported constant inventory;
- the ``audit.<event>`` dotted form is sanitized to ``audit_<event>``.

Run: ``PYTHONPATH=. backend/.venv/bin/python -m pytest backend/tests/unit/automation/ backend/tests/unit/consumers/ --asyncio-mode=auto -q``
"""

from __future__ import annotations

import ast
import importlib
import re
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from prometheus_client import CollectorRegistry

from backend.api.routes.health import router as health_router
from backend.infrastructure.automation.metrics_export import (
    ALLOWED_LABELS,
    FORBIDDEN_METRIC_TOKENS,
    PROMETHEUS_CONTENT_TYPE,
    AutomationMetricsCollector,
    CardinalityViolation,
    PrometheusAutomationExporter,
    sanitize_metric_name,
)
from backend.services.automation.observability import (
    DELIVERY_COUNTER_NAMES,
    DELIVERY_DURATION_NAMES,
    DELIVERY_GAUGE_NAMES,
    NOTIFICATION_DELIVERY_DUE_COUNT,
    NOTIFICATION_DELIVERY_PROVIDER_REQUEST_DURATION,
    NOTIFICATION_DELIVERY_SENT_TOTAL,
    NOTIFICATION_REQUEST_AGE,
    NOTIFICATION_REQUEST_FAILURES_TOTAL,
    NOTIFICATION_REQUESTS_CREATED_TOTAL,
    NOTIFICATION_REQUESTS_DEDUPLICATED_TOTAL,
    NOTIFICATION_REQUESTS_PENDING,
    AutomationMetrics,
)

REPO_ROOT = Path(__file__).resolve().parents[4]


# ---------------------------------------------------------------------------
# Helpers — exporter wiring + exposition parsing
# ---------------------------------------------------------------------------


def make_app(exporter) -> FastAPI:
    """Pattern from test_gap4a_health_aggregation: minimal app with the real
    health router and the exporter wired exactly like the production lifespan."""
    app = FastAPI()
    app.state.automation_metrics_exporter = exporter
    app.include_router(health_router)
    return app


def parse_exposition(text: str) -> tuple[dict[str, str], dict[str, str]]:
    """Return (family→kind from ``# TYPE`` lines, sample-name→raw line)."""
    types: dict[str, str] = {}
    samples: dict[str, str] = {}
    for line in text.splitlines():
        if line.startswith("# TYPE "):
            parts = line.split()
            types[parts[2]] = parts[3]
        elif line and not line.startswith("#"):
            samples[line.split()[0]] = line
    return types, samples


def value_of(samples: dict[str, str], name: str) -> float:
    return float(samples[name].split()[1])


def _runtime_metrics() -> AutomationMetrics:
    """GAP-1 composition metrics — scheduler + execution + SLA + notification
    request/delivery families (the aggregators main.py wires)."""
    m = AutomationMetrics()
    # scheduler
    m.set_gauge("scheduler_leader", 1.0)
    m.increment("dispatch_cycles_total", 5)
    # execution
    m.increment("claimed_total", 3)
    m.increment("started_total", 2)
    m.record_duration("execution_duration", 1.5)
    m.record_duration("execution_duration", 2.5)
    # SLA scan (S5 system_schedules)
    m.increment("sla_scan_occurrences_persisted_total")
    # notification requests (S7c gateway)
    m.increment(NOTIFICATION_REQUESTS_CREATED_TOTAL, 2)
    # notification delivery (ND)
    m.increment(NOTIFICATION_DELIVERY_SENT_TOTAL)
    m.record_duration(NOTIFICATION_DELIVERY_PROVIDER_REQUEST_DURATION, 0.25)
    return m


def _consumer_metrics() -> AutomationMetrics:
    """GAP2a consumer readiness metrics (readiness.py inventory)."""
    m = AutomationMetrics()
    m.set_gauge("automation_consumer_routing_mode_sla_breach", 1.0)
    m.increment("automation_consumer_runtime_blocked_total_sla_breach")
    m.increment("automation_consumer_queue_only_total_checkpoint_reminder")
    return m


def _forbidden_hit(name: str) -> str | None:
    lowered = name.lower()
    for token in FORBIDDEN_METRIC_TOKENS:
        if token in lowered:
            return token
    return None


# ---------------------------------------------------------------------------
# Endpoint (GAP4b §4 — canonical exposition, HTTP semantics)
# ---------------------------------------------------------------------------


def test_metrics_endpoint_canonical_content_type():
    """GET /metrics → 200 with the canonical Prometheus text exposition
    content type (text/plain; version=0.0.4) — never OpenMetrics."""
    exporter = PrometheusAutomationExporter(_runtime_metrics())
    app = make_app(exporter)
    with TestClient(app) as client:
        resp = client.get("/metrics")
    assert resp.status_code == 200
    assert resp.headers["content-type"] == PROMETHEUS_CONTENT_TYPE
    assert resp.headers["content-type"] == "text/plain; version=0.0.4; charset=utf-8"
    assert b"claimed_total" in resp.content
    assert resp.content.startswith(b"# HELP")


def test_metrics_endpoint_unwired_answers_valid_empty_exposition():
    """Exporter not wired (startup wiring failed) → 200 with an EMPTY but
    valid exposition — a scrape target must never 500/404 on boot races."""
    app = make_app(None)
    with TestClient(app) as client:
        resp = client.get("/metrics")
    assert resp.status_code == 200
    assert resp.headers["content-type"] == PROMETHEUS_CONTENT_TYPE
    assert resp.content == b""


def test_metrics_endpoint_repeated_scrape_stable():
    """Two HTTP scrapes → identical bodies (read-only view, no mutation)."""
    exporter = PrometheusAutomationExporter(_runtime_metrics(), _consumer_metrics())
    app = make_app(exporter)
    with TestClient(app) as client:
        first = client.get("/metrics")
        second = client.get("/metrics")
    assert first.status_code == second.status_code == 200
    assert first.content == second.content


# ---------------------------------------------------------------------------
# Family export (GAP4b §2 — one family per internal name, no duplicates)
# ---------------------------------------------------------------------------


def test_scheduler_execution_consumer_sla_notification_families_exported():
    """All five automation areas surface in ONE exposition from the SAME
    aggregators the services increment — no second metrics stack."""
    exporter = PrometheusAutomationExporter(_runtime_metrics(), _consumer_metrics())
    types, samples = parse_exposition(exporter.render())

    # scheduler
    assert types["scheduler_leader"] == "gauge"
    assert value_of(samples, "scheduler_leader") == 1.0
    assert types["dispatch_cycles_total"] == "counter"
    assert value_of(samples, "dispatch_cycles_total") == 5.0
    # execution
    assert types["claimed_total"] == "counter"
    assert value_of(samples, "claimed_total") == 3.0
    assert types["started_total"] == "counter"
    assert value_of(samples, "started_total") == 2.0
    assert types["execution_duration"] == "summary"
    assert value_of(samples, "execution_duration_count") == 2.0
    assert value_of(samples, "execution_duration_sum") == 4.0
    # consumer (GAP2a) — counters are canonicalized to the ``_total`` suffix
    # by prometheus_client >= 0.21 (internal name ``...blocked_total_sla_breach``
    # is NOT already suffixed → emitted as ``..._sla_breach_total``)
    assert types["automation_consumer_routing_mode_sla_breach"] == "gauge"
    assert value_of(samples, "automation_consumer_routing_mode_sla_breach") == 1.0
    assert types["automation_consumer_runtime_blocked_total_sla_breach_total"] == "counter"
    assert (
        value_of(samples, "automation_consumer_runtime_blocked_total_sla_breach_total")
        == 1.0
    )
    assert (
        value_of(samples, "automation_consumer_queue_only_total_checkpoint_reminder_total")
        == 1.0
    )
    # SLA
    assert types["sla_scan_occurrences_persisted_total"] == "counter"
    assert value_of(samples, "sla_scan_occurrences_persisted_total") == 1.0
    # notifications
    assert types[NOTIFICATION_REQUESTS_CREATED_TOTAL] == "counter"
    assert value_of(samples, NOTIFICATION_REQUESTS_CREATED_TOTAL) == 2.0
    assert types[NOTIFICATION_DELIVERY_SENT_TOTAL] == "counter"
    assert value_of(samples, NOTIFICATION_DELIVERY_SENT_TOTAL) == 1.0
    assert types[NOTIFICATION_DELIVERY_PROVIDER_REQUEST_DURATION] == "summary"
    assert value_of(samples, f"{NOTIFICATION_DELIVERY_PROVIDER_REQUEST_DURATION}_count") == 1.0
    assert value_of(samples, f"{NOTIFICATION_DELIVERY_PROVIDER_REQUEST_DURATION}_sum") == 0.25


def test_multi_source_counter_merge():
    """Two aggregator instances sharing a family (e.g. audit counters recorded
    by both the composition and the consumer adapters) SUM across sources —
    a repeated scrape or a second exporter never duplicates a series."""
    a, b = AutomationMetrics(), AutomationMetrics()
    a.increment("claimed_total", 2)
    b.increment("claimed_total", 3)
    a.increment("recovered_total")
    exporter = PrometheusAutomationExporter(a, b)
    types, samples = parse_exposition(exporter.render())
    assert value_of(samples, "claimed_total") == 5.0
    assert value_of(samples, "recovered_total") == 1.0
    # exactly one data line per family
    assert len([n for n in samples if n == "claimed_total"]) == 1


def test_summary_count_and_sum_across_sources():
    """Duration samples concatenate across sources → exact count/sum."""
    a, b = AutomationMetrics(), AutomationMetrics()
    a.record_duration("execution_duration", 1.5)
    a.record_duration("execution_duration", 2.5)
    b.record_duration("execution_duration", 3.5)
    exporter = PrometheusAutomationExporter(a, b)
    types, samples = parse_exposition(exporter.render())
    assert types["execution_duration"] == "summary"
    assert value_of(samples, "execution_duration_count") == 3.0
    assert value_of(samples, "execution_duration_sum") == 7.5


def test_audit_dotted_name_sanitized():
    """The ONLY invalid internal name (``audit.<event>`` from
    StructlogAuditWriter) maps to ``audit_<event>`` (+ the canonical ``_total``
    suffix) — no dotted family survives."""
    m = AutomationMetrics()
    m.increment("audit.sla_scan_completed")
    m.increment("audit.sla_breach_escalated")
    exporter = PrometheusAutomationExporter(m)
    types, samples = parse_exposition(exporter.render())
    assert types["audit_sla_scan_completed_total"] == "counter"
    assert value_of(samples, "audit_sla_scan_completed_total") == 1.0
    assert value_of(samples, "audit_sla_breach_escalated_total") == 1.0
    assert all("." not in name for name in types)


# ---------------------------------------------------------------------------
# Registration idempotency + idempotent scrape (GAP4b §5)
# ---------------------------------------------------------------------------


def test_double_register_keeps_single_collector():
    """prometheus_client >= 0.21 silently dedupes a second register() of the
    same collector (registry dict keyed by collector) — the exporter's
    idempotent ``_registered`` guard makes the guarantee explicit and
    version-independent."""
    m = AutomationMetrics()
    m.increment("claimed_total")
    registry = CollectorRegistry()
    collector = AutomationMetricsCollector(m)
    registry.register(collector)
    registry.register(collector)  # no raise, no duplicate series
    assert len(registry._collector_to_names) == 1


def test_register_is_idempotent():
    """``register()`` twice → exactly one collector, one series per family."""
    m = AutomationMetrics()
    m.increment("claimed_total")
    exporter = PrometheusAutomationExporter(m)
    assert exporter._registered is True
    exporter.register()
    exporter.register()  # no raise, no duplicate series
    assert exporter._registered is True
    assert len(exporter.registry._collector_to_names) == 1
    text = exporter.render()
    assert sum(1 for l in text.splitlines() if l.startswith("# TYPE claimed_total")) == 1
    types, samples = parse_exposition(text)
    assert len([n for n in samples if n == "claimed_total"]) == 1
    assert value_of(samples, "claimed_total") == 1.0


def test_separate_exporters_do_not_share_state():
    """Each exporter owns a FRESH registry — two exporters over the same
    source never pollute each other (tests + app instances)."""
    m = AutomationMetrics()
    m.increment("claimed_total", 2)
    one = PrometheusAutomationExporter(m)
    two = PrometheusAutomationExporter(m)
    assert one.registry is not two.registry
    _, one_samples = parse_exposition(one.render())
    _, two_samples = parse_exposition(two.render())
    assert value_of(one_samples, "claimed_total") == 2.0
    assert value_of(two_samples, "claimed_total") == 2.0


def test_repeated_scrape_does_not_mutate_counters():
    """Scraping is a read-only collect: identical bytes, aggregator untouched."""
    m = AutomationMetrics()
    m.increment("claimed_total", 3)
    m.set_gauge("scheduler_leader", 1.0)
    exporter = PrometheusAutomationExporter(m)
    first = exporter.generate()
    second = exporter.generate()
    assert first == second
    assert m.counter("claimed_total") == 3  # scrape never increments
    types, samples = parse_exposition(second.decode("utf-8"))
    assert value_of(samples, "claimed_total") == 3.0


# ---------------------------------------------------------------------------
# Cardinality guard (GAP4b §3 — HARD, plan §11.2): no labels, no id names
# ---------------------------------------------------------------------------


def test_allowed_labels_empty_by_construction():
    """The exporter emits NO labels at all — bounded by construction."""
    assert ALLOWED_LABELS == frozenset()


def test_exposition_emits_no_labels():
    """Every data line is a bare ``name value`` — zero label dimensions."""
    exporter = PrometheusAutomationExporter(_runtime_metrics(), _consumer_metrics())
    for line in exporter.render().splitlines():
        if line and not line.startswith("#"):
            assert "{" not in line, line
            name = line.split()[0]
            assert re.fullmatch(r"[a-zA-Z_:][a-zA-Z0-9_:]*", name), name


def test_cardinality_violation_on_execution_id_name():
    """An ``execution_id_*`` name fails the scrape LOUDLY — never silently
    exported (a tenant/instance id as a series name = unbounded cardinality)."""
    m = AutomationMetrics()
    m.increment("execution_id_3f9a2b")
    exporter = PrometheusAutomationExporter(m)
    with pytest.raises(CardinalityViolation):
        exporter.generate()


def test_cardinality_violation_on_every_forbidden_token():
    """Each forbidden token individually trips the guard (fail closed)."""
    for token in sorted(FORBIDDEN_METRIC_TOKENS):
        m = AutomationMetrics()
        m.increment(f"{token}_value")
        exporter = PrometheusAutomationExporter(m)
        with pytest.raises(CardinalityViolation):
            exporter.generate()


def test_counter_total_suffix_collision_detected():
    """Internal names ``foo`` and ``foo_total`` both emit ``foo_total``
    (prometheus_client >= 0.21 canonical suffix) — the collision guard is
    effective-name aware and fails loud instead of duplicating a series."""
    m = AutomationMetrics()
    m.increment("execution_dispatch_cycles")
    m.increment("execution_dispatch_cycles_total")
    exporter = PrometheusAutomationExporter(m)
    with pytest.raises(CardinalityViolation):
        exporter.generate()


def test_sanitize_metric_name():
    assert sanitize_metric_name("claimed_total") == "claimed_total"
    assert sanitize_metric_name("audit.sla_scan_completed") == "audit_sla_scan_completed"
    assert sanitize_metric_name("weird name!") == "weird_name_"


# ---------------------------------------------------------------------------
# AST / inventory guards — the recording modules can never leak an id name
# ---------------------------------------------------------------------------

_METRIC_RECORDING_METHODS = {"increment", "record_duration", "set_gauge"}

#: The 11 metric-RECORDING modules (services/infrastructure that call the
#: recording methods with a metric name). The aggregator-definition module
#: (``observability.py``) is deliberately NOT in the allowlist — its metric
#: names are the exported constant inventory, guarded by
#: ``test_metric_inventory_constants_org_less`` below.
_AUTOMATION_METRIC_MODULES = (
    "backend/infrastructure/automation/adapters.py",
    "backend/infrastructure/automation/notification_gateway.py",
    "backend/infrastructure/automation/repositories/notification_delivery_repository.py",
    "backend/services/automation/dispatch.py",
    "backend/services/automation/execution_service.py",
    "backend/services/automation/notification_delivery_runtime.py",
    "backend/services/automation/notification_delivery_service.py",
    "backend/services/automation/readiness.py",
    "backend/services/automation/recovery_service.py",
    "backend/services/automation/scheduler.py",
    "backend/services/automation/system_schedules.py",
)

#: The exported metric-name constants defined in observability.py (S7c + ND
#: inventories) — every one must stay org-less and a valid Prometheus name.
_INVENTORY_CONSTANT_NAMES = (
    "NOTIFICATION_REQUESTS_CREATED_TOTAL",
    "NOTIFICATION_REQUESTS_DEDUPLICATED_TOTAL",
    "NOTIFICATION_REQUEST_FAILURES_TOTAL",
    "NOTIFICATION_REQUESTS_PENDING",
    "NOTIFICATION_REQUEST_AGE",
    "NOTIFICATION_DELIVERY_DUE_COUNT",
    "NOTIFICATION_DELIVERY_CLAIMED_TOTAL",
    "NOTIFICATION_DELIVERY_ATTEMPTED_TOTAL",
    "NOTIFICATION_DELIVERY_SENT_TOTAL",
    "NOTIFICATION_DELIVERY_RETRY_TOTAL",
    "NOTIFICATION_DELIVERY_PERMANENT_FAILURE_TOTAL",
    "NOTIFICATION_DELIVERY_RECOVERED_TOTAL",
    "NOTIFICATION_DELIVERY_CLAIM_CONFLICT_TOTAL",
    "NOTIFICATION_DELIVERY_BACKLOG_AGE",
    "NOTIFICATION_DELIVERY_PROVIDER_REQUEST_DURATION",
)


def _literal_parts(node: ast.AST) -> list[str]:
    """Static string parts of a metric-name argument (Constant value, or the
    literal segments of an f-string — interpolated values are bounded
    dimensions, e.g. consumer name suffix / audit event name)."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value]
    if isinstance(node, ast.JoinedStr):
        return [
            v.value
            for v in node.values
            if isinstance(v, ast.Constant) and isinstance(v.value, str)
        ]
    return []


def test_recording_module_allowlist_is_eleven_modules():
    """The AST allowlist pins the 11 recording modules — all must exist."""
    assert len(_AUTOMATION_METRIC_MODULES) == 11
    for rel in _AUTOMATION_METRIC_MODULES:
        assert (REPO_ROOT / rel).is_file(), f"missing recording module: {rel}"


def test_ast_guard_no_forbidden_tokens_in_metric_names():
    """AST pin: no metric name literal in any recording module contains a
    forbidden high-cardinality token (org/user/task/deal/execution/
    notification ids, correlation ids, addresses)."""
    offenders: list[str] = []
    for rel in _AUTOMATION_METRIC_MODULES:
        tree = ast.parse((REPO_ROOT / rel).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if not isinstance(func, ast.Attribute):
                continue
            if func.attr not in _METRIC_RECORDING_METHODS:
                continue
            receiver = func.value
            is_metrics_receiver = (
                isinstance(receiver, ast.Attribute) and receiver.attr == "_metrics"
            ) or (
                isinstance(receiver, ast.Name) and receiver.id.endswith("metrics")
            )
            if not is_metrics_receiver or not node.args:
                continue
            for part in _literal_parts(node.args[0]):
                hit = _forbidden_hit(part)
                if hit is not None:
                    offenders.append(
                        f"{rel}:{node.lineno}: {func.attr}({part!r}) contains {hit!r}"
                    )
    assert offenders == [], (
        "high-cardinality tokens in metric names (plan §11.2):\n"
        + "\n".join(offenders)
    )


def test_metric_inventory_constants_org_less():
    """Every exported inventory constant + frozen-set value stays org-less
    and a valid Prometheus name (guards the aggregator-definition module)."""
    import backend.services.automation.observability as obs

    names = [getattr(obs, n) for n in _INVENTORY_CONSTANT_NAMES]
    names += sorted(DELIVERY_COUNTER_NAMES | DELIVERY_DURATION_NAMES | DELIVERY_GAUGE_NAMES)
    for name in names:
        assert _forbidden_hit(name) is None, f"forbidden token in {name!r}"
        assert re.fullmatch(r"[a-zA-Z_:][a-zA-Z0-9_:]*", name), name


def test_full_inventory_export_is_org_less():
    """End-to-end: the complete S7c + ND inventory exported through the real
    exporter — every family name passes the forbidden-token check and keeps
    its Prometheus kind."""
    m = AutomationMetrics()
    for name in DELIVERY_COUNTER_NAMES:
        m.increment(name)
    for name in DELIVERY_GAUGE_NAMES:
        m.set_gauge(name, 1.0)
    for name in DELIVERY_DURATION_NAMES:
        m.record_duration(name, 0.5)
    m.increment(NOTIFICATION_REQUESTS_CREATED_TOTAL)
    m.increment(NOTIFICATION_REQUESTS_DEDUPLICATED_TOTAL)
    m.increment(NOTIFICATION_REQUEST_FAILURES_TOTAL)
    m.set_gauge(NOTIFICATION_REQUESTS_PENDING, 1.0)
    m.set_gauge(NOTIFICATION_REQUEST_AGE, 1.0)

    exporter = PrometheusAutomationExporter(m)
    types, samples = parse_exposition(exporter.render())
    for name in types:
        assert _forbidden_hit(name) is None, f"forbidden token in exported {name!r}"
    for name in DELIVERY_COUNTER_NAMES:
        assert types[name] == "counter", name
    assert types[NOTIFICATION_DELIVERY_DUE_COUNT] == "gauge"
    assert types[NOTIFICATION_DELIVERY_PROVIDER_REQUEST_DURATION] == "summary"
    assert value_of(samples, NOTIFICATION_REQUESTS_PENDING) == 1.0


# ---------------------------------------------------------------------------
# App import safety (composition root)
# ---------------------------------------------------------------------------


def _ensure_import_paths() -> None:
    """Make ``main`` (backend/main.py) importable — S8d §11 convention."""
    for p in (str(REPO_ROOT), str(REPO_ROOT / "backend")):
        if p not in sys.path:
            sys.path.insert(0, p)


def _import_main():
    _ensure_import_paths()
    return importlib.import_module("main")


def test_app_import_safe():
    """``import main`` stays safe with the GAP4b wiring (defensive — an
    unwired exporter only makes /metrics answer an empty exposition)."""
    main = _import_main()
    assert main is not None
    assert hasattr(main, "app")
    # Newer FastAPI defers router inclusion (lazy _IncludedRouter entries) —
    # the OpenAPI schema resolves the full route table.
    paths = set(main.app.openapi()["paths"])
    assert "/metrics" in paths
    assert "/health/automation" in paths
    # state defaults are None until the lifespan wires them
    assert getattr(main.app.state, "automation_metrics_exporter", None) is None
