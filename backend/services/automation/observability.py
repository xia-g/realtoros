"""Automation observability — metrics + health snapshot (plan §17, S6 part 3).

Stdlib-only, mirrors the accounting in-memory collector convention
(``backend/accounting/metrics/collector.py``): a simple internal aggregator —
NO public endpoint, NO Prometheus export in this slice. The snapshot model is
the contract for ``GET /api/v1/automation/health`` (plan §17.3, P9).

Metric inventory (plan §17.2 subset, executed by S6/S8 services):

Counters:
- ``claimed_total``          — claims granted by ``claim_due``
- ``started_total``          — executions that entered RUNNING (Tx A)
- ``succeeded_total``        — terminal SUCCEEDED acks (incl. ID3 no-op)
- ``retryable_failed_total`` — retry scheduled (attempt+1 row created)
- ``permanently_failed_total`` — poison / max-attempts finalize
- ``recovered_total``        — expired claims recovered (retryable path)
- ``dead_lettered_total``    — DLQ rows created
- ``claim_conflict_total``   — lost mark-running CAS → CONFLICT (stale token)

Durations (seconds):
- ``claim_latency``   — claim → ack (executor turn-around)
- ``execution_duration`` — started_at → ack
- ``retry_delay``     — scheduled backoff (retry_at − now)

Gauges (set by ``AutomationHealthBuilder``):
- ``execution_due_count`` — claimable due executions
- ``stale_claim_count``   — expired CLAIMED/RUNNING leases
- ``dead_letter_backlog`` — PENDING_REVIEW DLQ rows
- ``backlog_age``         — oldest claimable due work age in seconds

Notification-request metrics (S7c, recorded by the production
``SQLAlchemyNotificationGateway`` and mirrored by
``NotificationHealthBuilder``):

Counters:
- ``notification_requests_created_total``      — durable request rows created
- ``notification_requests_deduplicated_total`` — idempotent dedup hits (N4:
  existing row returned, no second row)
- ``notification_request_failures_total``      — rejected requests (disabled
  flag, validation, org-scope violations, conflicting duplicates, persistence)

Gauges (set by ``NotificationHealthBuilder``):
- ``notification_requests_pending`` — pending (requested) requests awaiting
  delivery — the delivery backlog
- ``notification_request_age``      — oldest pending request age in seconds

Notification-DELIVERY metrics (ND1 §9.3 / ND5, recorded by the ND2 delivery
service + the ND2 repository + the ``NotificationDeliveryHealthBuilder``):

Counters:
- ``notification_claimed_total``               — attempts claimed (attempt rows)
- ``notification_attempted_total``             — provider send invoked
- ``notification_sent_total``                  — provider accepted (durable acks)
- ``notification_retry_total``                 — retries scheduled
- ``notification_permanent_failure_total``     — terminal failures (acks AND
  recovery exhaustion)
- ``notification_recovered_total``             — expired claims recovered
- ``notification_claim_conflict_total``        — lost UNIQUE claim race (two
  workers on the same row)

Durations (seconds):
- ``notification_provider_request_duration``   — provider ``send`` wall time

Gauges (set by ``NotificationDeliveryHealthBuilder``):
- ``notification_delivery_due_count`` — claimable due parents
- ``notification_backlog_age``        — oldest due row anchor age in seconds

High-cardinality rule (plan §11.2): NO org / user / email / notification ids
as metric names or labels — labels are limited to stable bounded dimensions
(channel/provider/outcome) at export time. The aggregator itself stores plain
counter names only; the health snapshot is an org-less aggregate (counts and
timestamps, never rows) so it cannot leak tenant data (I28).
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from backend.services.automation.ports import Clock, NotificationRequestReader, UTCClock
from backend.services.automation.repositories import (
    AutomationDeadLetterRepository,
    AutomationJobExecutionRepository,
)


class AutomationMetrics:
    """Thread-safe in-memory counters / durations / gauges (plan §17.2 subset).

    Replaceable by a Prometheus exporter later without touching the services —
    services only call ``increment`` / ``record_duration`` / ``set_gauge``.
    """

    def __init__(self) -> None:
        # RLock: snapshot() calls duration_stats() while holding the lock.
        self._lock = threading.RLock()
        self._counters: dict[str, int] = {}
        self._durations: dict[str, list[float]] = {}
        self._gauges: dict[str, float] = {}

    # ------------------------------------------------------------------ #
    # recording                                                          #
    # ------------------------------------------------------------------ #

    def increment(self, name: str, value: int = 1) -> None:
        """Increment a counter (no label dimensions — org/work ids are banned)."""
        with self._lock:
            self._counters[name] = self._counters.get(name, 0) + value

    def record_duration(self, name: str, seconds: float) -> None:
        """Record one duration sample (histogram bucket kept in memory)."""
        with self._lock:
            self._durations.setdefault(name, []).append(max(0.0, seconds))

    def set_gauge(self, name: str, value: float) -> None:
        """Set a gauge (latest value wins)."""
        with self._lock:
            self._gauges[name] = value

    # ------------------------------------------------------------------ #
    # reads                                                              #
    # ------------------------------------------------------------------ #

    def counter(self, name: str) -> int:
        with self._lock:
            return self._counters.get(name, 0)

    def gauge(self, name: str) -> float:
        with self._lock:
            return self._gauges.get(name, 0.0)

    def duration_stats(self, name: str) -> dict[str, float]:
        """Summary stats for one duration metric (count/avg/min/max)."""
        with self._lock:
            samples = list(self._durations.get(name, ()))
        if not samples:
            return {"count": 0, "avg": 0.0, "min": 0.0, "max": 0.0}
        return {
            "count": len(samples),
            "avg": round(sum(samples) / len(samples), 4),
            "min": round(min(samples), 4),
            "max": round(max(samples), 4),
        }

    def duration_samples(self, name: str) -> list[float]:
        """Raw duration samples for one metric (GAP4b Prometheus summary).

        The Prometheus exporter needs the exact sample sum for a summary
        family (``duration_stats`` only carries the rounded average); the
        snapshot contract is unchanged — this is an additive read.
        """
        with self._lock:
            return list(self._durations.get(name, ()))

    def snapshot(self) -> dict[str, Any]:
        """Full in-memory snapshot (internal observability, NOT a public API)."""
        with self._lock:
            return {
                "counters": dict(self._counters),
                "gauges": dict(self._gauges),
                "durations": {
                    name: self.duration_stats(name) for name in sorted(self._durations)
                },
            }


# ---------------------------------------------------------------------------
# Notification-request metric names (S7c) — single source for the gateway
# (infrastructure) and the health builder, so the names can never drift.
# ---------------------------------------------------------------------------

NOTIFICATION_REQUESTS_CREATED_TOTAL = "notification_requests_created_total"
NOTIFICATION_REQUESTS_DEDUPLICATED_TOTAL = "notification_requests_deduplicated_total"
NOTIFICATION_REQUEST_FAILURES_TOTAL = "notification_request_failures_total"
NOTIFICATION_REQUESTS_PENDING = "notification_requests_pending"
NOTIFICATION_REQUEST_AGE = "notification_request_age"

# ---------------------------------------------------------------------------
# Notification-DELIVERY metric names (ND1 §9.3 / ND5) — single source for the
# delivery service (services layer), the delivery repository (infrastructure
# layer) and the delivery health builder, so the names can never drift.
# Names are org-less by construction (plan §11.2): no org / user / email /
# notification ids — a future exporter adds ONLY bounded labels (channel /
# provider / outcome) at export time.
# ---------------------------------------------------------------------------

NOTIFICATION_DELIVERY_DUE_COUNT = "notification_delivery_due_count"
NOTIFICATION_DELIVERY_CLAIMED_TOTAL = "notification_claimed_total"
NOTIFICATION_DELIVERY_ATTEMPTED_TOTAL = "notification_attempted_total"
NOTIFICATION_DELIVERY_SENT_TOTAL = "notification_sent_total"
NOTIFICATION_DELIVERY_RETRY_TOTAL = "notification_retry_total"
NOTIFICATION_DELIVERY_PERMANENT_FAILURE_TOTAL = "notification_permanent_failure_total"
NOTIFICATION_DELIVERY_RECOVERED_TOTAL = "notification_recovered_total"
NOTIFICATION_DELIVERY_CLAIM_CONFLICT_TOTAL = "notification_claim_conflict_total"
NOTIFICATION_DELIVERY_BACKLOG_AGE = "notification_backlog_age"
NOTIFICATION_DELIVERY_PROVIDER_REQUEST_DURATION = "notification_provider_request_duration"

#: The ND5 delivery counter inventory (bounded, org-less).
DELIVERY_COUNTER_NAMES: frozenset[str] = frozenset(
    {
        NOTIFICATION_DELIVERY_CLAIMED_TOTAL,
        NOTIFICATION_DELIVERY_ATTEMPTED_TOTAL,
        NOTIFICATION_DELIVERY_SENT_TOTAL,
        NOTIFICATION_DELIVERY_RETRY_TOTAL,
        NOTIFICATION_DELIVERY_PERMANENT_FAILURE_TOTAL,
        NOTIFICATION_DELIVERY_RECOVERED_TOTAL,
        NOTIFICATION_DELIVERY_CLAIM_CONFLICT_TOTAL,
    }
)
#: The ND5 delivery duration inventory.
DELIVERY_DURATION_NAMES: frozenset[str] = frozenset(
    {NOTIFICATION_DELIVERY_PROVIDER_REQUEST_DURATION}
)
#: The ND5 delivery gauge inventory.
DELIVERY_GAUGE_NAMES: frozenset[str] = frozenset(
    {NOTIFICATION_DELIVERY_DUE_COUNT, NOTIFICATION_DELIVERY_BACKLOG_AGE}
)

# ---------------------------------------------------------------------------
# Health snapshot model (plan §17.3 — the /health contract, org-less aggregate)
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class AutomationHealthSnapshot:
    """System-wide automation health (no org dimension — I28-safe aggregate).

    - ``oldest_due_work_age_seconds`` — age of the oldest claimable execution
      (None when the due queue is empty). Backlog pressure gauge.
    - ``stale_claim_count`` — expired CLAIMED/RUNNING leases awaiting recovery.
    - ``dead_letter_backlog`` — PENDING_REVIEW dead letters awaiting manual
      review (R4 — manual intervention, never an automatic retry loop).
    """

    claiming_enabled: bool
    execution_enabled: bool
    recovery_enabled: bool
    execution_due_count: int
    stale_claim_count: int
    dead_letter_backlog: int
    oldest_due_work_age_seconds: float | None = None


class AutomationHealthBuilder:
    """Read-only observer computing the health snapshot from repository reads.

    Never writes; aggregates counts only (no tenant rows leave the repo).
    Optionally mirrors the snapshot into the ``AutomationMetrics`` gauges
    (execution_due_count / stale_claim_count / dead_letter_backlog /
    backlog_age) so alerts (freeze R6) have a stable in-memory source.
    """

    def __init__(
        self,
        *,
        execution_repository: AutomationJobExecutionRepository,
        dead_letter_repository: AutomationDeadLetterRepository,
        claiming_enabled: bool = False,
        execution_enabled: bool = False,
        recovery_enabled: bool = False,
        clock: Clock | None = None,
        metrics: AutomationMetrics | None = None,
    ) -> None:
        self._executions = execution_repository
        self._dead_letters = dead_letter_repository
        self._claiming_enabled = claiming_enabled
        self._execution_enabled = execution_enabled
        self._recovery_enabled = recovery_enabled
        self._clock = clock or UTCClock()
        self._metrics = metrics

    async def build(self) -> AutomationHealthSnapshot:
        """Compute + (optionally) gauge-mirror the current health snapshot."""
        now = self._clock.now()
        due = await self._executions.count_claimable_due(now=now)
        stale = await self._executions.count_expired_claims(now=now)
        oldest = await self._executions.oldest_claimable_due_at(now=now)
        backlog = await self._dead_letters.count_pending_review()

        oldest_age: float | None = None
        if oldest is not None:
            oldest_age = max(0.0, (now - oldest).total_seconds())

        if self._metrics is not None:
            self._metrics.set_gauge("execution_due_count", float(due))
            self._metrics.set_gauge("stale_claim_count", float(stale))
            self._metrics.set_gauge("dead_letter_backlog", float(backlog))
            if oldest_age is not None:
                self._metrics.set_gauge("backlog_age", oldest_age)

        return AutomationHealthSnapshot(
            claiming_enabled=self._claiming_enabled,
            execution_enabled=self._execution_enabled,
            recovery_enabled=self._recovery_enabled,
            execution_due_count=due,
            stale_claim_count=stale,
            dead_letter_backlog=backlog,
            oldest_due_work_age_seconds=oldest_age,
        )


# ---------------------------------------------------------------------------
# Notification-request health (S7c, plan §17.3 extension) — org-less aggregate
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class NotificationHealthSnapshot:
    """Notification-request health — org-less aggregate (I28-safe).

    - ``requests_enabled`` — the S7 feature flag (``automation.notification-
      requests``): while OFF the production gateway raises
      ``NotificationRequestsDisabled`` (explicit disabled mode, no silent
      drop) — the health view reports the flag as-is so a disabled pipeline
      is never mistaken for an idle-but-enabled one.
    - ``pending_count`` — requests awaiting delivery (the ``pending`` /
      contract-``requested`` state). Backlog pressure gauge.
    - ``oldest_request_age_seconds`` — age of the oldest pending request
      (None when the pending queue is empty, or no automation row carries a
      ``requested_at`` — legacy rows have NULL).
    """

    requests_enabled: bool
    pending_count: int
    oldest_request_age_seconds: float | None = None


class NotificationHealthBuilder:
    """Read-only observer computing notification-request health (S7c).

    Reads org-less aggregates ONLY (counts + oldest timestamp — never rows,
    never org-scoped, I28) through the ``NotificationRequestReader`` port;
    mirrors the snapshot into the ``AutomationMetrics`` gauges
    (``notification_requests_pending`` / ``notification_request_age``) so
    alerts (freeze R6) have a stable in-memory source, exactly like
    ``AutomationHealthBuilder``. Never writes.
    """

    def __init__(
        self,
        *,
        notification_reader: NotificationRequestReader,
        requests_enabled: bool = False,
        clock: Clock | None = None,
        metrics: AutomationMetrics | None = None,
    ) -> None:
        self._reader = notification_reader
        self._requests_enabled = requests_enabled
        self._clock = clock or UTCClock()
        self._metrics = metrics

    async def build(self) -> NotificationHealthSnapshot:
        """Compute + (optionally) gauge-mirror the notification health."""
        now = self._clock.now()
        pending = await self._reader.count_pending()
        oldest = await self._reader.oldest_pending_requested_at()

        oldest_age: float | None = None
        if oldest is not None:
            oldest_age = max(0.0, (now - oldest).total_seconds())

        if self._metrics is not None:
            self._metrics.set_gauge(NOTIFICATION_REQUESTS_PENDING, float(pending))
            if oldest_age is not None:
                self._metrics.set_gauge(NOTIFICATION_REQUEST_AGE, oldest_age)

        return NotificationHealthSnapshot(
            requests_enabled=self._requests_enabled,
            pending_count=pending,
            oldest_request_age_seconds=oldest_age,
        )


# ---------------------------------------------------------------------------
# Notification-DELIVERY health (ND5, plan §17.3 extension) — org-less aggregate
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class NotificationDeliveryHealthSnapshot:
    """Notification-delivery health — org-less aggregate (I28-safe).

    - ``delivery_enabled`` — the ``automation.notification-delivery`` flag
      (ND1 §10); a disabled pipeline is reported as-is (explicit, never
      mistaken for an idle-but-enabled one).
    - ``provider_configured`` — at least one v1 channel maps to a provider
      in the wired registry. False while the production delivery gate is
      open (only the non-production stub exists) → the runtime would
      report ``not_wired`` on every cycle.
    - ``provider_type`` — the wired provider's type (``"smtp"``), None when
      nothing is wired (the NON-PRODUCTION stub is never wired by the
      production composition — GAP1a §4 / GAP3b).
    - ``provider_production_ready`` — the wired provider's capability
      marker (GAP3a §11): False for the stub / unwired / insecure-dev SMTP.
    - ``provider_tls_mode`` — the SMTP TLS mode (bounded, non-secret);
      None when no SMTP provider is wired. Never host/username/password.
    - ``due_count`` — claimable due parents (mirror of the claim-scan
      predicate: pending/retryable_failed, due, provenance-routed, no
      active unexpired claim). Backlog pressure gauge.
    - ``stale_claim_count`` — expired CLAIMED/SENDING leases awaiting the
      recovery worker.
    - ``oldest_pending_age_seconds`` — age of the oldest due row's anchor
      (``requested_at``, fallback ``created_at``); None when the due queue
      is empty.
    - ``last_success_at`` / ``last_failure_at`` — most recent terminal
      success (SENT/DELIVERED) / permanent-failure attempt timestamp
      (None when the ledger has none). Recent-outcome signal for ops.
    - ``last_failure_classification`` — bounded classification of the most
      recent terminal failure (frozen ``DeliveryFailureClassification``,
      ND1 §8.3) — never a free-text error (GAP3b health contract).
    """

    delivery_enabled: bool
    provider_configured: bool
    due_count: int
    stale_claim_count: int
    provider_type: str | None = None
    provider_production_ready: bool = False
    provider_tls_mode: str | None = None
    oldest_pending_age_seconds: float | None = None
    last_success_at: datetime | None = None
    last_failure_at: datetime | None = None
    last_failure_classification: str | None = None


class NotificationDeliveryHealthBuilder:
    """Read-only observer computing the notification-delivery health (ND5).

    Reads org-less aggregates ONLY (counts + timestamps — never rows, never
    org-scoped, I28) through the delivery repository (duck-typed, same
    convention as ``AutomationHealthBuilder``); mirrors the gauges
    (``notification_delivery_due_count`` / ``notification_backlog_age``) into
    the ``AutomationMetrics`` instance so alerts (freeze R6) have a stable
    in-memory source, exactly like the S6/S7c health builders. Never writes.
    """

    def __init__(
        self,
        *,
        repository,
        delivery_enabled: bool = False,
        provider_registry=None,
        clock: Clock | None = None,
        metrics: AutomationMetrics | None = None,
    ) -> None:
        self._repository = repository
        self._delivery_enabled = delivery_enabled
        self._provider_registry = provider_registry
        self._clock = clock or UTCClock()
        self._metrics = metrics

    async def build(self) -> NotificationDeliveryHealthSnapshot:
        """Compute + (optionally) gauge-mirror the delivery health snapshot."""
        now = self._clock.now()
        due = await self._repository.count_due_deliveries(now=now)
        stale = await self._repository.count_expired_claims(now=now)
        oldest = await self._repository.oldest_due_anchor(now=now)
        last_ok = await self._repository.last_delivery_success_at()
        last_fail = await self._repository.last_delivery_failure_at()
        last_fail_class = await self._repository.last_delivery_failure_classification()
        provider = _delivery_provider_metadata(self._provider_registry)

        oldest_age: float | None = None
        if oldest is not None:
            oldest_age = max(0.0, (now - oldest).total_seconds())

        if self._metrics is not None:
            self._metrics.set_gauge(NOTIFICATION_DELIVERY_DUE_COUNT, float(due))
            if oldest_age is not None:
                self._metrics.set_gauge(NOTIFICATION_DELIVERY_BACKLOG_AGE, oldest_age)

        return NotificationDeliveryHealthSnapshot(
            delivery_enabled=self._delivery_enabled,
            provider_configured=provider["configured"],
            provider_type=provider["provider_type"],
            provider_production_ready=provider["production_ready"],
            provider_tls_mode=provider["tls_mode"],
            due_count=due,
            stale_claim_count=stale,
            oldest_pending_age_seconds=oldest_age,
            last_success_at=last_ok,
            last_failure_at=last_fail,
            last_failure_classification=last_fail_class,
        )


def _delivery_provider_metadata(provider_registry) -> dict[str, Any]:
    """Bounded provider metadata for the health view (GAP3b §3).

    Returns the ONLY provider dimensions the health contract exposes:
    ``configured`` / ``provider_type`` / ``production_ready`` / ``tls_mode``
    (the TLS mode is a bounded enum value — never host, username, password
    or raw SMTP error text; I28). The first v1 channel with a provider wins
    (one channel → at most one provider, ND1 §10). Duck-typed: a provider
    with ``health_metadata()`` (the SMTP adapter, GAP3b) contributes the
    TLS mode; any other provider (e.g. the NON-PRODUCTION stub) falls back
    to ``provider_type`` + ``is_production_ready`` — the stub lacks the
    capability marker, so ``production_ready`` is False (GAP3a §11).
    """
    if provider_registry is None:
        return {
            "configured": False,
            "provider_type": None,
            "production_ready": False,
            "tls_mode": None,
        }
    from backend.services.automation.notification_provider import (
        SUPPORTED_CHANNELS_V1,
    )

    for channel in SUPPORTED_CHANNELS_V1:
        provider = provider_registry.provider_for(channel)
        if provider is None:
            continue
        meta = getattr(provider, "health_metadata", None)
        if callable(meta):
            try:
                info = meta()
                info = info if isinstance(info, dict) else {}
            except Exception:  # noqa: BLE001 — bounded fallback, never crash health
                info = {}
            return {
                "configured": True,
                "provider_type": info.get("provider_type"),
                "production_ready": bool(info.get("production_ready")),
                "tls_mode": info.get("tls_mode"),
            }
        return {
            "configured": True,
            "provider_type": getattr(provider, "provider_type", None),
            "production_ready": bool(
                getattr(provider, "is_production_ready", False)
            ),
            "tls_mode": None,
        }
    return {
        "configured": False,
        "provider_type": None,
        "production_ready": False,
        "tls_mode": None,
    }


def utc_now() -> datetime:
    """I18: aware-UTC timestamp for observability events."""
    return datetime.now(timezone.utc)
