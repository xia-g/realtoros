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

High-cardinality rule (plan §11.2): NO org / work ids as metric labels —
labels are limited to stable bounded dimensions (status/job_type). The
aggregator itself stores plain counter names only; the health snapshot is an
org-less aggregate (counts, never rows) so it cannot leak tenant data (I28).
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


def utc_now() -> datetime:
    """I18: aware-UTC timestamp for observability events."""
    return datetime.now(timezone.utc)
