"""B5 GAP4b — canonical Prometheus export for the automation metrics (plan §17.2).

Reads the EXISTING in-memory ``AutomationMetrics`` aggregators (the GAP-1
composition metrics + the GAP2a consumer metrics) and re-exports their names
through the classic Prometheus text exposition format at ``GET /metrics``.
NO duplicate counters, NO second metrics stack (GAP4b §2): the exporter is a
read-only view over the SAME aggregators the services already increment.

Merging rule (two aggregator instances can legitimately share a family, e.g.
``audit.*`` counters recorded by both the composition and the consumer
adapters): counters SUM across sources, gauges take the last source that set
them (each family is owned by exactly one aggregator in practice), duration
samples are concatenated. One family per internal name — a repeated scrape or
a second exporter over the same sources never duplicates a series.

Cardinality guard (GAP4b §3 — HARD, plan §11.2): the exporter emits NO labels
at all (``ALLOWED_LABELS`` is intentionally empty — bounded by construction).
The only remaining leak vector is the metric NAME itself, so every exported
name is validated against ``FORBIDDEN_METRIC_TOKENS`` (org/user/task/deal/
execution/notification ids, correlation ids, recipient addresses). A
violation raises ``CardinalityViolation`` — fail loud, never silently export
a tenant id. The AST tests in ``test_prometheus_export.py`` additionally
prove the recording modules can never introduce such a name. Bounded-label
gate (GAP3b §2): a label may be allowlisted into ``ALLOWED_LABELS`` ONLY
when it has a bounded value set in ``BOUNDED_LABEL_VALUES`` (provider /
outcome) — ``validate_bounded_label`` is the single gate for label values,
and the collector rejects an unbounded allowlist at construction.

Naming: existing registry naming is kept as-is (``scheduler_leader``,
``claimed_total``, … — snake_case, no prefix). The ONLY internal name that is
not a valid Prometheus name is the ``audit.<event>`` dotted form
(``StructlogAuditWriter``) → sanitized to ``audit_<event>``.

Security (GAP4b §4): the endpoint follows the existing deployment security
model (same public access policy as the other operational health routes — no
auth redesign here). The exposition contains counts, gauges and duration
aggregates only — never rows, never org-scoped values (I28).
"""

from __future__ import annotations

import re
from typing import Iterable

from prometheus_client import CollectorRegistry, generate_latest
from prometheus_client.metrics_core import (
    CounterMetricFamily,
    GaugeMetricFamily,
    SummaryMetricFamily,
)

from backend.services.automation.observability import AutomationMetrics

__all__ = [
    "ALLOWED_LABELS",
    "BOUNDED_LABEL_VALUES",
    "AutomationMetricsCollector",
    "CardinalityViolation",
    "FORBIDDEN_METRIC_TOKENS",
    "PROMETHEUS_CONTENT_TYPE",
    "PrometheusAutomationExporter",
    "sanitize_metric_name",
    "validate_bounded_label",
]

#: Canonical Prometheus text exposition content type (GAP4b §4). The library's
#: ``CONTENT_TYPE_LATEST`` drifted to OpenMetrics (version 1.0.0) while
#: ``generate_latest`` still emits the classic 0.0.4 body — we pin the header
#: to the canonical 0.0.4 type explicitly.
PROMETHEUS_CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"

#: High-cardinality guard (plan §11.2 / GAP4b §3 — HARD): these tokens must
#: NEVER appear in a metric name. They are the tenant/instance identifiers a
#: Prometheus label or name would turn into unbounded series.
FORBIDDEN_METRIC_TOKENS: frozenset[str] = frozenset(
    {
        "organization_id",
        "user_id",
        "task_id",
        "deal_id",
        "execution_id",
        "notification_id",
        "correlation_id",
        "email",
        "address",
    }
)

#: Labels the exporter is ALLOWED to emit — intentionally EMPTY. If a bounded
#: dimension (consumer name, state, outcome, provider type, channel, work
#: type) ever needs to become a label, it MUST be allowlisted here first; the
#: AST guard tests fail when this set is non-empty without updating them.
#: GAP3b §2 constraint: ALLOWED_LABELS may only contain labels that have a
#: bounded value set in ``BOUNDED_LABEL_VALUES`` (provider / outcome) — a
#: label without a bounded value set is unbounded cardinality by construction.
ALLOWED_LABELS: frozenset[str] = frozenset()

#: BOUNDED label dimensions (GAP3b §2) — the ONLY labels that may ever be
#: allowlisted into ``ALLOWED_LABELS``. Each dimension carries its FULL
#: bounded value set: a label value outside the set (or a label without a
#: set) is unbounded series cardinality (plan §11.2 — fail loud, never
#: silently export a tenant/instance id). ``validate_bounded_label`` is the
#: single gate for every label value that ever reaches the exposition.
BOUNDED_LABEL_VALUES: dict[str, frozenset[str]] = {
    #: Provider selection (GAP3b §1) — the ONLY two providers that can ever
    #: exist in the composition: the production SMTP adapter ("smtp") and the
    #: NON-PRODUCTION stub ("stub", test/development default). A provider
    #: value outside this set cannot exist by construction.
    "provider": frozenset({"smtp", "stub"}),
    #: Delivery attempt terminal outcomes (ND1 §8.1 parent statuses) — the
    #: bounded outcome vocabulary of the delivery ledger.
    "outcome": frozenset(
        {"sent", "delivered", "retryable_failed", "permanently_failed"}
    ),
}

_INVALID_NAME_CHARS = re.compile(r"[^a-zA-Z0-9_:]")


class CardinalityViolation(Exception):
    """A metric name embeds a forbidden high-cardinality token (GAP4b §3)."""


def sanitize_metric_name(name: str) -> str:
    """Map an internal snake_case name to a valid Prometheus metric name.

    Internal names are already snake_case (``scheduler_leader``,
    ``claimed_total``); the only invalid character seen in the inventory is
    the audit ``.`` separator (``audit.sla_scan_completed``) → ``_``. Any
    other invalid character is replaced with ``_`` as a last-resort
    normalization (Prometheus names: ``[a-zA-Z_:][a-zA-Z0-9_:]*``).
    """
    return _INVALID_NAME_CHARS.sub("_", name)


def validate_bounded_label(label: str, value: str) -> str:
    """Validate a label value against its bounded set (GAP3b §2).

    A label may be allowlisted into ``ALLOWED_LABELS`` ONLY when it has a
    bounded value set in ``BOUNDED_LABEL_VALUES`` (provider / outcome); every
    value emitted for such a label must belong to that set. An unknown label
    dimension or an out-of-set value raises ``CardinalityViolation`` (fail
    loud — plan §11.2): a label value outside the bounded set is unbounded
    series cardinality (e.g. a tenant/instance id) and is never silently
    exported. Returns the value unchanged on success.
    """
    allowed = BOUNDED_LABEL_VALUES.get(label)
    if allowed is None:
        raise CardinalityViolation(
            f"label {label!r} is not a bounded label dimension "
            f"(bounded dimensions: {sorted(BOUNDED_LABEL_VALUES)})"
        )
    if value not in allowed:
        raise CardinalityViolation(
            f"label value {value!r} for {label!r} is outside the bounded "
            f"set {sorted(allowed)} (plan §11.2 — unbounded label cardinality)"
        )
    return value


class AutomationMetricsCollector:
    """Prometheus ``collect()`` view over one or more ``AutomationMetrics``.

    Implements the collector protocol (``collect`` / ``describe``) so it can
    be registered on a ``CollectorRegistry`` and re-read on every scrape —
    the aggregators stay the single source of truth; nothing is duplicated.
    """

    def __init__(
        self,
        *sources: AutomationMetrics | None,
        label_allowlist: frozenset[str] = ALLOWED_LABELS,
    ) -> None:
        # GAP3b §2: the allowlist may only contain labels with a bounded
        # value set — an unbounded label dimension is rejected at
        # construction (fail loud, never silently emit a tenant id).
        unknown = set(label_allowlist) - set(BOUNDED_LABEL_VALUES)
        if unknown:
            raise CardinalityViolation(
                f"label(s) {sorted(unknown)} are not bounded label dimensions "
                "(ALLOWED_LABELS may only contain labels with a bounded "
                "value set in BOUNDED_LABEL_VALUES — GAP3b §2)"
            )
        self._sources = tuple(src for src in sources if src is not None)
        self._label_allowlist = label_allowlist

    # -- collector protocol ------------------------------------------------ #

    def describe(self) -> Iterable:
        """No fixed families (names are dynamic) — collect() yields them."""
        return ()

    def collect(self):
        """Yield one MetricFamily per internal metric name (no labels)."""
        counters, gauges, duration_names = self._merged_snapshot()
        seen_families: set[str] = set()
        for name in sorted(counters):
            family = CounterMetricFamily(
                sanitize_metric_name(name),
                _help("counter"),
                labels=sorted(self._label_allowlist),
            )
            family.add_metric([], float(counters[name]))
            yield from self._yield_unique(family, name, seen_families)
        for name in sorted(gauges):
            family = GaugeMetricFamily(
                sanitize_metric_name(name),
                _help("gauge"),
                labels=sorted(self._label_allowlist),
            )
            family.add_metric([], float(gauges[name]))
            yield from self._yield_unique(family, name, seen_families)
        for name in sorted(duration_names):
            samples = self._duration_samples(name)
            family = SummaryMetricFamily(
                sanitize_metric_name(name),
                _help("duration"),
                labels=sorted(self._label_allowlist),
            )
            family.add_metric([], len(samples), sum(samples))
            yield from self._yield_unique(family, name, seen_families)

    def _yield_unique(self, family, name: str, seen: set[str]):
        """Emit the family; an emitted-name collision is a bug, not a dup.

        The collision key is the name the exposition ACTUALLY emits, not the
        sanitized internal name: prometheus_client >= 0.21 canonicalizes
        counter families to the ``_total`` suffix (``CounterMetricFamily``
        strips a trailing ``_total`` and re-appends it on the sample), so
        internal names ``foo`` and ``foo_total`` would collide in the output
        even though their sanitized forms differ. Fail loud either way.
        """
        self._validate_name(name)
        emitted = self._emitted_name(name, family)
        if emitted in seen:
            raise CardinalityViolation(
                f"metric name collision after exposition: {name!r} → {emitted!r}"
            )
        seen.add(emitted)
        yield family

    @staticmethod
    def _emitted_name(name: str, family) -> str:
        """The family name as ``generate_latest`` will actually emit it."""
        emitted = sanitize_metric_name(name)
        if isinstance(family, CounterMetricFamily) and not emitted.endswith("_total"):
            emitted += "_total"
        return emitted

    # -- snapshot merging --------------------------------------------------- #

    def _merged_snapshot(self) -> tuple[dict[str, int], dict[str, float], set[str]]:
        counters: dict[str, int] = {}
        gauges: dict[str, float] = {}
        duration_names: set[str] = set()
        for src in self._sources:
            snap = src.snapshot()
            for name, value in snap["counters"].items():
                counters[name] = counters.get(name, 0) + int(value)
            # Gauges: last source wins (families are owned by one aggregator).
            gauges.update(snap["gauges"])
            duration_names.update(snap["durations"].keys())
        return counters, gauges, duration_names

    def _duration_samples(self, name: str) -> list[float]:
        samples: list[float] = []
        for src in self._sources:
            samples.extend(src.duration_samples(name))
        return samples

    # -- cardinality guard -------------------------------------------------- #

    def _validate_name(self, name: str) -> None:
        lowered = name.lower()
        for token in FORBIDDEN_METRIC_TOKENS:
            if token in lowered:
                raise CardinalityViolation(
                    f"high-cardinality token {token!r} in metric name {name!r} "
                    "(plan §11.2 — org/user/task/deal/execution/notification ids "
                    "and recipient addresses are banned from metric names)"
                )


def _help(kind: str) -> str:
    return {
        "counter": "B5 automation counter (org-less, plan §11.2)",
        "gauge": "B5 automation gauge (org-less, plan §11.2)",
        "duration": "B5 automation duration in seconds (org-less, plan §11.2)",
    }[kind]


class PrometheusAutomationExporter:
    """Canonical ``/metrics`` exporter — one registry, one collector.

    ``register()`` is idempotent: registering the collector twice (or asking
    for the exposition twice) never duplicates a series — the registry is a
    dict keyed by collector and ``collect()`` merges by name. Each exporter
    owns a FRESH ``CollectorRegistry`` (never the global default) so tests
    and multiple app instances cannot pollute each other.
    """

    def __init__(self, *sources: AutomationMetrics | None) -> None:
        self._registry = CollectorRegistry()
        self._collector = AutomationMetricsCollector(*sources)
        self._registered = False
        self.register()

    @property
    def registry(self) -> CollectorRegistry:
        """The exporter's dedicated registry (scrape source for the route)."""
        return self._registry

    def register(self) -> None:
        """Register the collector exactly once (idempotent — GAP4b §5)."""
        if self._registered:
            return
        self._registry.register(self._collector)
        self._registered = True

    def generate(self) -> bytes:
        """Current text exposition (classic Prometheus 0.0.4 body)."""
        return generate_latest(self._registry)

    def render(self) -> str:
        """UTF-8 exposition string (tests / debugging)."""
        return self.generate().decode("utf-8")
