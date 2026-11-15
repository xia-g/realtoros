"""Prometheus metrics exporter and cardinality guard for accounting subsystem (Phase 3A).

Provides isolated CollectorRegistry, exposition generation for GET /metrics,
and compile/runtime guards preventing high-cardinality label and metric token leaks.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from prometheus_client import CollectorRegistry, generate_latest

if TYPE_CHECKING:
    from backend.accounting.metrics.collector import AccountingMetrics

__all__ = [
    "ALLOWED_LABELS",
    "BOUNDED_LABEL_VALUES",
    "CardinalityViolation",
    "FORBIDDEN_METRIC_TOKENS",
    "PROMETHEUS_CONTENT_TYPE",
    "PrometheusAccountingExporter",
    "validate_bounded_label",
    "validate_metric_name",
]

#: Canonical Prometheus text exposition content type (version 0.0.4).
PROMETHEUS_CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"

#: Forbidden tokens that must NEVER appear in metric names or label keys.
#: Prevents tenant, company, event, and PII leakage into Prometheus time-series.
FORBIDDEN_METRIC_TOKENS: frozenset[str] = frozenset(
    {
        "organization_id",
        "company_id",
        "event_id",
        "batch_id",
        "deal_id",
        "document_id",
        "user_id",
        "trace_id",
        "fingerprint",
        "account_number",
        "inn",
        "email",
        "amount",
        "address",
    }
)

#: Allowlisted label names for accounting metrics.
ALLOWED_LABELS: frozenset[str] = frozenset(
    {
        "loop",
        "stage",
        "status",
        "outcome",
        "reason",
        "queue",
        "state",
        "operation",
    }
)

#: Allowlisted bounded label values. Each dimension has an explicit closed vocabulary.
BOUNDED_LABEL_VALUES: dict[str, frozenset[str]] = {
    "loop": frozenset({"recognition", "decision", "retry", "stale_leases"}),
    "stage": frozenset(
        {
            "recognition",
            "decision",
            "retry",
            "stale_leases",
            "recognizing",
            "deciding",
        }
    ),
    "status": frozenset({"disabled", "healthy", "degraded", "blocked"}),
    "outcome": frozenset({"success", "expired", "fenced", "reclaimed", "skipped"}),
    "reason": frozenset(
        {
            "stale_lease",
            "rule_error",
            "validation_error",
            "fencing_mismatch",
            "expired",
            "fenced",
            "database_error",
            "other",
        }
    ),
    "queue": frozenset({"new", "ready_for_decision", "retry_eligible"}),
    "state": frozenset({"new", "done"}),
    "operation": frozenset(
        {
            "ping",
            "claim",
            "renew",
            "transition",
            "backlog_probe",
            "renew_lease",
            "complete_recognition",
            "recalculate_step9",
            "worker_complete",
        }
    ),
}

_INVALID_NAME_CHARS = re.compile(r"[^a-zA-Z0-9_:]")


class CardinalityViolation(Exception):
    """Raised when a metric or label violates cardinality or contains forbidden tokens."""


def validate_metric_name(name: str) -> None:
    """Validate that a metric name conforms to accounting conventions and safety rules."""
    if not name.startswith("accounting_"):
        raise CardinalityViolation(
            f"Metric name '{name}' must start with 'accounting_' prefix"
        )
    for token in FORBIDDEN_METRIC_TOKENS:
        if token in name.lower():
            raise CardinalityViolation(
                f"Metric name '{name}' contains forbidden high-cardinality token '{token}'"
            )


def validate_bounded_label(name: str, value: str) -> None:
    """Validate that a label name and value belong to the approved bounded allowlist."""
    if name not in ALLOWED_LABELS:
        raise CardinalityViolation(
            f"Label '{name}' is not in ALLOWED_LABELS ({sorted(ALLOWED_LABELS)})"
        )
    for token in FORBIDDEN_METRIC_TOKENS:
        if token in name.lower() or token in str(value).lower():
            raise CardinalityViolation(
                f"Label '{name}={value}' contains forbidden high-cardinality token '{token}'"
            )
    allowed_values = BOUNDED_LABEL_VALUES.get(name)
    if allowed_values is not None and value not in allowed_values:
        raise CardinalityViolation(
            f"Label value '{value}' for label '{name}' is not in bounded values ({sorted(allowed_values)})"
        )


class PrometheusAccountingExporter:
    """Exposes accounting metrics in Prometheus 0.0.4 text exposition format.

    Uses an isolated CollectorRegistry to guarantee zero cross-test state leakage.
    """

    def __init__(self, metrics_source: AccountingMetrics | None = None) -> None:
        if metrics_source is not None:
            self._registry = metrics_source.registry
            self._metrics = metrics_source
        else:
            self._registry = CollectorRegistry()
            self._metrics = None

    @property
    def registry(self) -> CollectorRegistry:
        """The exporter's isolated collector registry."""
        return self._registry

    def generate(self) -> bytes:
        """Generate canonical Prometheus text exposition bytes (version 0.0.4)."""
        return generate_latest(self._registry)

    def render(self) -> str:
        """Render exposition as a UTF-8 string for testing and inspection."""
        return self.generate().decode("utf-8")
