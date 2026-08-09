"""B5 GAP4a — public automation health aggregation (plan §17.3, P9 — endpoint part).

ONE aggregated, org-less automation health report built from the EXISTING
internal snapshots (GAP-1/GAP-2) — NO new runtime, NO second metrics stack, NO
Prometheus export (GAP-4b):

- S5c scheduler ``health_snapshot()`` (scheduler.py — in-memory, counts/booleans);
- S6 ``AutomationHealthBuilder`` (observability.py — bounded COUNT queries);
- S7c ``NotificationHealthBuilder`` (observability.py — bounded COUNT queries);
- ND5 ``NotificationDeliveryHealthBuilder`` + the ND4 delivery runtime matrix
  (observability.py / notification_delivery_runtime.py);
- GAP2a ``EnablementReport`` (readiness.py — consumer routing / blocked deps /
  queue-only / global flag-combination warnings, pure flag computation).

The aggregator is wired ONCE in the production lifespan (main.py) next to the
GAP-1 runtime it observes and exposed at ``GET /health/automation`` (health
router — same public access policy as the existing health routes).

Status taxonomy (top-level AND per-component, one enum):

- ``healthy``   — enabled + functioning;
- ``degraded``  — enabled but with backlog pressure / stale claims / a
  component snapshot that could not be retrieved (unknown → degraded);
- ``blocked``   — enabled but a HARD dependency is missing (e.g. scheduler
  without leader election, consumer flag ON without the execution chain and
  queue-only OFF, delivery flag ON without a production provider);
- ``disabled``  — intentionally off (safe default). NEVER unhealthy: a
  disabled component never degrades the top-level status and never fails
  liveness.

Aggregation rule: the top-level status is ``disabled`` when every automation
flag is off; otherwise it is the worst status among the NON-disabled
components (blocked > degraded > healthy). A follower worker is healthy —
non-leader state is normal, never degraded (multi-process view, below).

Rollout-aware (GAP2a): a consumer whose routing flag is ON but whose required
execution chain is missing is reported ``blocked`` (fail-closed to legacy,
never a silent drop); queue-only is a deliberate observation stage →
``degraded``, never ``blocked``. The delivery gate-blocked state (delivery
flag ON without a production provider — GAP1a §4 forces the domain into the
explicitly disabled state) is reported as ``blocked`` with
``delivery_enabled=false``: the operator's intent cannot be fulfilled.

Failure behavior: every component snapshot is gathered in its own
try/except — a throwing component degrades ONLY its section (status
``degraded`` + a bounded sanitized error code) and never crashes the whole
response. Exception text is NEVER serialized (it may carry sensitive values);
the real error is logged server-side by the caller.

Security (I28): the payload is an org-less aggregate — counts, booleans,
timestamps and bounded codes only. NO org/user ids, NO recipient addresses,
NO task/notification ids, NO payloads, NO provider credentials, NO DB URLs.

Multi-process: each API process reports its LOCAL scheduler/delivery state
(``is_leader`` / ``leadership_state`` / ``worker_id`` / ``runtime_started``).
DB-global gauges (due/stale/DLQ counts, backlog ages) are cluster-wide by
construction — the same values in every process (documented in ``scope``).
Followers report healthy follower state; only the leader runs cycles (S2).

Cost: the endpoint never triggers expensive scans per request. The DB-backed
sections run the SAME bounded COUNT/timestamp queries the internal health
builders already use (never row materialization), only when their flags are
enabled; a fully-disabled deployment performs ZERO database work. In-memory
counters (``sla_scan_occurrences_persisted_total``,
``last_success_timestamp``) come from the shared ``AutomationMetrics``.

Logging rule (S6 regression guard): every log call uses ONLY ``%s`` message
args — never arbitrary keyword arguments.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import StrEnum
from typing import Any

from backend.services.automation.observability import AutomationMetrics
from backend.services.automation.readiness import (
    AutomationRuntimeReadiness,
    ConsumerName,
    ConsumerRoutingMode,
)
from backend.services.automation.system_schedules import (
    SlaScanRuntimeFlags,
    evaluate_sla_scan_dependencies,
)

logger = logging.getLogger("automation.health")

__all__ = [
    "AutomationHealthStatus",
    "SchedulerHealthView",
    "ExecutionHealthView",
    "ConsumerHealthView",
    "ConsumersHealthView",
    "SlaHealthView",
    "NotificationRequestsHealthView",
    "DeliveryHealthView",
    "NotificationsHealthView",
    "AutomationHealthReport",
    "AutomationHealthAggregator",
]

# ---------------------------------------------------------------------------
# Bounded status taxonomy
# ---------------------------------------------------------------------------


class AutomationHealthStatus(StrEnum):
    """One status vocabulary for the top level AND every component.

    ``unknown`` is internal-only: a section whose snapshot could not be
    retrieved reports ``degraded`` to the caller with a sanitized error code —
    the raw value is never serialized.
    """

    HEALTHY = "healthy"
    DEGRADED = "degraded"
    BLOCKED = "blocked"
    DISABLED = "disabled"
    UNKNOWN = "unknown"  # internal — never serialized

    @property
    def serializable(self) -> "AutomationHealthStatus":
        """Map the internal UNKNOWN to the public DEGRADED view."""
        return self.DEGRADED if self is self.UNKNOWN else self

    @property
    def severity(self) -> int:
        """Order for top-level aggregation: disabled < healthy < degraded < blocked."""
        return {
            self.DISABLED: 0,
            self.HEALTHY: 1,
            self.DEGRADED: 2,
            self.BLOCKED: 3,
        }[self]


# ---------------------------------------------------------------------------
# Section views (frozen value objects — the stable public schema)
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SchedulerHealthView:
    """S5c scheduler view — LOCAL process state (multi-process, GAP4a §8)."""

    status: AutomationHealthStatus
    enabled: bool
    leader_election_enabled: bool
    runtime_started: bool
    leadership_state: str | None
    is_leader: bool
    lock_healthy: bool
    registered_jobs: int
    last_reconciliation_at: datetime | None
    last_dispatch_at: datetime | None
    last_recovery_at: datetime | None
    errors: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ExecutionHealthView:
    """S6 execution view — cluster-wide DB gauges (bounded COUNT queries)."""

    status: AutomationHealthStatus
    enabled: bool
    claiming_enabled: bool
    recovery_enabled: bool
    due_count: int
    stale_claim_count: int
    dead_letter_backlog: int
    oldest_due_age_seconds: float | None
    errors: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ConsumerHealthView:
    """One S8 consumer — routing / readiness / missing deps (GAP2a)."""

    consumer: str
    routing: str
    readiness: str | None
    effective_b5_enabled: bool
    missing_dependencies: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ConsumersHealthView:
    """The three S8 consumers (bounded set)."""

    status: AutomationHealthStatus
    items: tuple[ConsumerHealthView, ...]
    blocked_count: int = 0
    queue_only_count: int = 0
    errors: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class SlaHealthView:
    """P6b system SLA scan view — flag matrix + in-memory counters."""

    status: AutomationHealthStatus
    enabled: bool
    schedule_active: bool
    matrix_ok: bool
    missing_dependencies: tuple[str, ...] = ()
    full_b5_loop: bool = False
    occurrences_persisted_total: int = 0
    last_success_at: datetime | None = None
    errors: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class NotificationRequestsHealthView:
    """S7c notification-request writer view (org-less aggregate)."""

    status: AutomationHealthStatus
    enabled: bool
    pending_count: int
    oldest_request_age_seconds: float | None
    errors: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class DeliveryHealthView:
    """ND4/ND5 notification-delivery view — local state + cluster gauges.

    Provider surface (GAP3b §3): ``provider_type`` / ``provider_configured``
    / ``provider_production_ready`` / ``provider_tls_mode`` — the ONLY
    provider dimensions exposed. NEVER hostname, username, password,
    from_address or raw SMTP errors with recipients (I28). The TLS mode is
    a bounded enum value (starttls | implicit_tls | insecure_explicit_dev_only);
    the NON-PRODUCTION stub is never wired by the composition → stub state
    reports ``provider_configured=False`` / ``provider_production_ready=False``.
    ``last_failure_classification`` is the bounded frozen failure class
    (ND1 §8.3) — never a free-text error.
    """

    status: AutomationHealthStatus
    enabled: bool
    gate_blocked: bool
    provider_configured: bool
    matrix_ok: bool
    missing_dependencies: tuple[str, ...] = ()
    provider_type: str | None = None
    provider_production_ready: bool = False
    provider_tls_mode: str | None = None
    runtime_started: bool = False
    is_leader: bool = False
    due_count: int = 0
    stale_claim_count: int = 0
    oldest_pending_age_seconds: float | None = None
    last_success_at: datetime | None = None
    last_failure_at: datetime | None = None
    last_failure_classification: str | None = None
    last_dispatch_at: datetime | None = None
    last_recovery_at: datetime | None = None
    errors: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class NotificationsHealthView:
    """Requests + delivery under one section."""

    status: AutomationHealthStatus
    requests: NotificationRequestsHealthView
    delivery: DeliveryHealthView


@dataclass(frozen=True, slots=True)
class AutomationHealthReport:
    """The stable public report for ``GET /health/automation`` (GAP4a §5).

    Org-less by construction (I28): counts, booleans, ISO timestamps and
    bounded codes only — never rows, ids, addresses or secrets.
    """

    status: AutomationHealthStatus
    generated_at: datetime
    worker_id: str | None
    automation_enabled: bool
    configured: dict[str, bool]
    scheduler: SchedulerHealthView
    execution: ExecutionHealthView
    consumers: ConsumersHealthView
    sla: SlaHealthView
    notifications: NotificationsHealthView
    overall_readiness: str
    readiness_reason: str
    readiness_warnings: tuple[dict[str, str], ...]
    scope: dict[str, list[str]]
    errors: tuple[str, ...] = ()

    # -- serialization --------------------------------------------------- #

    def to_dict(self) -> dict[str, Any]:
        """Stable machine-readable payload (the /health/automation contract)."""
        return {
            "status": self.status.value,
            "generated_at": _iso(self.generated_at),
            "worker_id": self.worker_id,
            "automation": {
                "enabled": self.automation_enabled,
                "configured": dict(self.configured),
            },
            "scheduler": _scheduler_to_dict(self.scheduler),
            "execution": _execution_to_dict(self.execution),
            "consumers": _consumers_to_dict(self.consumers),
            "sla": _sla_to_dict(self.sla),
            "notifications": _notifications_to_dict(self.notifications),
            "readiness": {
                "overall": self.overall_readiness,
                "core_api": "independent",
                "reason": self.readiness_reason,
                "warnings": [dict(w) for w in self.readiness_warnings],
            },
            "scope": {k: list(v) for k, v in self.scope.items()},
            "errors": list(self.errors),
        }


# ---------------------------------------------------------------------------
# Serialization helpers (explicit — every field is part of the stable schema)
# ---------------------------------------------------------------------------


def _iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat()


def _age(seconds: float | None) -> float | None:
    return round(seconds, 2) if seconds is not None else None


def _scheduler_to_dict(v: SchedulerHealthView) -> dict[str, Any]:
    return {
        "status": v.status.serializable.value,
        "enabled": v.enabled,
        "leader_election_enabled": v.leader_election_enabled,
        "runtime_started": v.runtime_started,
        "leadership_state": v.leadership_state,
        "is_leader": v.is_leader,
        "lock_healthy": v.lock_healthy,
        "registered_jobs": v.registered_jobs,
        "last_reconciliation_at": _iso(v.last_reconciliation_at),
        "last_dispatch_at": _iso(v.last_dispatch_at),
        "last_recovery_at": _iso(v.last_recovery_at),
        "errors": list(v.errors),
    }


def _execution_to_dict(v: ExecutionHealthView) -> dict[str, Any]:
    return {
        "status": v.status.serializable.value,
        "enabled": v.enabled,
        "claiming_enabled": v.claiming_enabled,
        "recovery_enabled": v.recovery_enabled,
        "due_count": v.due_count,
        "oldest_due_age_seconds": _age(v.oldest_due_age_seconds),
        "stale_claim_count": v.stale_claim_count,
        "dead_letter_backlog": v.dead_letter_backlog,
        "errors": list(v.errors),
    }


def _consumers_to_dict(v: ConsumersHealthView) -> dict[str, Any]:
    return {
        "status": v.status.serializable.value,
        "items": [
            {
                "consumer": item.consumer,
                "routing": item.routing,
                "readiness": item.readiness,
                "effective_b5_enabled": item.effective_b5_enabled,
                "missing_dependencies": list(item.missing_dependencies),
            }
            for item in v.items
        ],
        "blocked_count": v.blocked_count,
        "queue_only_count": v.queue_only_count,
        "errors": list(v.errors),
    }


def _sla_to_dict(v: SlaHealthView) -> dict[str, Any]:
    return {
        "status": v.status.serializable.value,
        "enabled": v.enabled,
        "schedule_active": v.schedule_active,
        "matrix_ok": v.matrix_ok,
        "missing_dependencies": list(v.missing_dependencies),
        "full_b5_loop": v.full_b5_loop,
        "occurrences_persisted_total": v.occurrences_persisted_total,
        "last_success_at": _iso(v.last_success_at),
        "errors": list(v.errors),
    }


def _notifications_to_dict(v: NotificationsHealthView) -> dict[str, Any]:
    req = v.requests
    delivery = v.delivery
    return {
        "status": v.status.serializable.value,
        "requests": {
            "status": req.status.serializable.value,
            "enabled": req.enabled,
            "pending_count": req.pending_count,
            "oldest_request_age_seconds": _age(req.oldest_request_age_seconds),
            "errors": list(req.errors),
        },
        "delivery": {
            "status": delivery.status.serializable.value,
            "enabled": delivery.enabled,
            "gate_blocked": delivery.gate_blocked,
            "provider_configured": delivery.provider_configured,
            "provider_type": delivery.provider_type,
            "provider_production_ready": delivery.provider_production_ready,
            "provider_tls_mode": delivery.provider_tls_mode,
            "matrix_ok": delivery.matrix_ok,
            "missing_dependencies": list(delivery.missing_dependencies),
            "runtime_started": delivery.runtime_started,
            "is_leader": delivery.is_leader,
            "due_count": delivery.due_count,
            "stale_claim_count": delivery.stale_claim_count,
            "oldest_pending_age_seconds": _age(delivery.oldest_pending_age_seconds),
            "last_success_at": _iso(delivery.last_success_at),
            "last_failure_at": _iso(delivery.last_failure_at),
            "last_failure_classification": delivery.last_failure_classification,
            "last_dispatch_at": _iso(delivery.last_dispatch_at),
            "last_recovery_at": _iso(delivery.last_recovery_at),
            "errors": list(delivery.errors),
        },
    }


# ---------------------------------------------------------------------------
# Aggregator
# ---------------------------------------------------------------------------

#: Bounded sanitized error codes — NEVER exception text (GAP4a §6).
ERR_SCHEDULER_UNAVAILABLE = "SCHEDULER_HEALTH_UNAVAILABLE"
ERR_EXECUTION_UNAVAILABLE = "EXECUTION_HEALTH_UNAVAILABLE"
ERR_REQUESTS_UNAVAILABLE = "REQUESTS_HEALTH_UNAVAILABLE"
ERR_DELIVERY_UNAVAILABLE = "DELIVERY_HEALTH_UNAVAILABLE"
ERR_RUNTIME_NOT_WIRED = "AUTOMATION_RUNTIME_NOT_WIRED"

#: Local vs cluster documentation (GAP4a §8) — every process reports its own
#: scheduler/delivery runtime state; DB-derived gauges are cluster-wide.
_SCOPE = {
    "local_process": [
        "worker_id",
        "scheduler.runtime_started",
        "scheduler.leadership_state",
        "scheduler.is_leader",
        "scheduler.lock_healthy",
        "scheduler.last_*",
        "delivery.runtime_started",
        "delivery.is_leader",
        "delivery.last_*",
    ],
    "cluster_db": [
        "execution.due_count",
        "execution.stale_claim_count",
        "execution.dead_letter_backlog",
        "execution.oldest_due_age_seconds",
        "requests.pending_count",
        "requests.oldest_request_age_seconds",
        "delivery.due_count",
        "delivery.stale_claim_count",
        "delivery.oldest_pending_age_seconds",
    ],
}

#: Plan §15 attribute names (on ``AutomationRuntimeFlags``) that constitute an
#: ENABLED automation deployment — the top-level ``disabled`` gate.
_ENABLING_FLAGS: tuple[str, ...] = (
    "scheduler_enabled",
    "execution_enabled",
    "claiming_enabled",
    "recovery_enabled",
    "notification_requests_enabled",
    "sla_scan_enabled",
    "sla_breach_consumer_enabled",
    "compliance_check_consumer_enabled",
    "checkpoint_reminder_consumer_enabled",
    "notification_delivery_enabled",
    "notification_delivery_claiming_enabled",
    "notification_delivery_recovery_enabled",
)

#: Every flag surfaced in ``automation.configured`` (bounded booleans).
_CONFIGURED_FLAGS: tuple[str, ...] = (
    "scheduler_enabled",
    "leader_election_enabled",
    "reconciliation_enabled",
    "execution_dispatch_enabled",
    "recovery_dispatch_enabled",
    "execution_enabled",
    "claiming_enabled",
    "recovery_enabled",
    "notification_requests_enabled",
    "sla_scan_enabled",
    "consumer_sla_breach_enabled",
    "consumer_compliance_check_enabled",
    "consumer_checkpoint_reminder_enabled",
    "notification_delivery_enabled",
    "notification_delivery_claiming_enabled",
    "notification_delivery_recovery_enabled",
)


class AutomationHealthAggregator:
    """ONE aggregation point over the GAP-1 production runtime (duck-typed).

    Wired once in the lifespan (main.py) next to the runtime it observes —
    never a second runtime, never a second metrics stack. ``runtime`` may be
    ``None`` (runtime wiring failed): every runtime-backed section reports
    ``disabled`` + a sanitized error code and the endpoint still answers.

    DB-backed sections (execution / requests / delivery) run the SAME bounded
    COUNT queries the internal health builders use, ONLY when their flags are
    enabled, and are serialized under one asyncio.Lock so concurrent requests
    never interleave on the shared automation session.
    """

    def __init__(
        self,
        *,
        runtime: Any,
        readiness: AutomationRuntimeReadiness,
    ) -> None:
        self._runtime = runtime
        self._readiness = readiness
        self._metrics: AutomationMetrics | None = (
            runtime.metrics if runtime is not None else None
        )
        self._db_lock = asyncio.Lock()

    # -- public ----------------------------------------------------------- #

    async def build(self) -> AutomationHealthReport:
        """Gather every component snapshot (isolated) and aggregate status."""
        generated_at = datetime.now(timezone.utc)
        flags = self._readiness.flags

        scheduler = self._scheduler_view()
        execution = await self._execution_view()
        consumers = self._consumers_view()
        sla = self._sla_view()
        requests = await self._requests_view()
        delivery = await self._delivery_view()
        notifications = NotificationsHealthView(
            status=_max_status(delivery.status, requests.status),
            requests=requests,
            delivery=delivery,
        )

        sections = (scheduler, execution, consumers, sla, notifications)
        status = _aggregate_status(sections, flags)
        reason = _readiness_reason(status, sections)
        enabled = _automation_enabled(flags)

        report_errors: list[str] = []
        for section in sections:
            report_errors.extend(getattr(section, "errors", ()))
        report_errors.extend(notifications.requests.errors)
        report_errors.extend(notifications.delivery.errors)

        return AutomationHealthReport(
            status=status,
            generated_at=generated_at,
            worker_id=_worker_id(self._runtime),
            automation_enabled=enabled,
            configured=_configured_flags(flags),
            scheduler=scheduler,
            execution=execution,
            consumers=consumers,
            sla=sla,
            notifications=notifications,
            overall_readiness=status.value,
            readiness_reason=reason,
            readiness_warnings=_warning_dicts(self._readiness),
            scope=_SCOPE,
            errors=tuple(dict.fromkeys(report_errors)),
        )

    # -- scheduler (LOCAL, in-memory — never fails) ----------------------- #

    def _scheduler_view(self) -> SchedulerHealthView:
        runtime = self._runtime
        if runtime is None:
            return SchedulerHealthView(
                status=AutomationHealthStatus.DISABLED,
                enabled=False,
                leader_election_enabled=False,
                runtime_started=False,
                leadership_state=None,
                is_leader=False,
                lock_healthy=False,
                registered_jobs=0,
                last_reconciliation_at=None,
                last_dispatch_at=None,
                last_recovery_at=None,
                errors=(ERR_RUNTIME_NOT_WIRED,),
            )
        flags = self._readiness.flags
        try:
            snap = runtime.scheduler_runtime.health_snapshot()
        except Exception:
            logger.exception("automation_health_scheduler_unavailable")
            return SchedulerHealthView(
                status=AutomationHealthStatus.DEGRADED,
                enabled=flags.scheduler_enabled,
                leader_election_enabled=flags.leader_election_enabled,
                runtime_started=False,
                leadership_state=None,
                is_leader=False,
                lock_healthy=False,
                registered_jobs=0,
                last_reconciliation_at=None,
                last_dispatch_at=None,
                last_recovery_at=None,
                errors=(ERR_SCHEDULER_UNAVAILABLE,),
            )
        status = _scheduler_status(snap)
        return SchedulerHealthView(
            status=status,
            enabled=snap.scheduler_enabled,
            leader_election_enabled=snap.leader_election_enabled,
            runtime_started=snap.runtime_started,
            leadership_state=snap.leadership_state,
            is_leader=snap.is_leader,
            lock_healthy=snap.db_lock_healthy,
            registered_jobs=snap.registered_jobs,
            last_reconciliation_at=snap.last_reconciliation_at,
            last_dispatch_at=snap.last_dispatch_at,
            last_recovery_at=snap.last_recovery_at,
        )

    # -- execution / requests / delivery (bounded COUNT queries) ---------- #

    async def _execution_view(self) -> ExecutionHealthView:
        flags = self._readiness.flags
        enabled = bool(
            flags.execution_enabled or flags.claiming_enabled or flags.recovery_enabled
        )
        if self._runtime is None:
            return ExecutionHealthView(
                status=AutomationHealthStatus.DISABLED,
                enabled=False,
                claiming_enabled=flags.claiming_enabled,
                recovery_enabled=flags.recovery_enabled,
                due_count=0,
                stale_claim_count=0,
                dead_letter_backlog=0,
                oldest_due_age_seconds=None,
                errors=(ERR_RUNTIME_NOT_WIRED,),
            )
        if not enabled:
            # Disabled → zeroed counts, no DB work (GAP4a §5).
            return ExecutionHealthView(
                status=AutomationHealthStatus.DISABLED,
                enabled=False,
                claiming_enabled=flags.claiming_enabled,
                recovery_enabled=flags.recovery_enabled,
                due_count=0,
                stale_claim_count=0,
                dead_letter_backlog=0,
                oldest_due_age_seconds=None,
            )
        builder = self._runtime.composition.health_builder
        try:
            async with self._db_lock:
                snap = await builder.build()
        except Exception:
            logger.exception("automation_health_execution_unavailable")
            return ExecutionHealthView(
                status=AutomationHealthStatus.DEGRADED,
                enabled=True,
                claiming_enabled=flags.claiming_enabled,
                recovery_enabled=flags.recovery_enabled,
                due_count=0,
                stale_claim_count=0,
                dead_letter_backlog=0,
                oldest_due_age_seconds=None,
                errors=(ERR_EXECUTION_UNAVAILABLE,),
            )
        status = _execution_status(snap, flags)
        return ExecutionHealthView(
            status=status,
            enabled=True,
            claiming_enabled=snap.claiming_enabled,
            recovery_enabled=snap.recovery_enabled,
            due_count=snap.execution_due_count,
            stale_claim_count=snap.stale_claim_count,
            dead_letter_backlog=snap.dead_letter_backlog,
            oldest_due_age_seconds=snap.oldest_due_work_age_seconds,
        )

    async def _requests_view(self) -> NotificationRequestsHealthView:
        flags = self._readiness.flags
        if self._runtime is None:
            return NotificationRequestsHealthView(
                status=AutomationHealthStatus.DISABLED,
                enabled=False,
                pending_count=0,
                oldest_request_age_seconds=None,
                errors=(ERR_RUNTIME_NOT_WIRED,),
            )
        if not flags.notification_requests_enabled:
            return NotificationRequestsHealthView(
                status=AutomationHealthStatus.DISABLED,
                enabled=False,
                pending_count=0,
                oldest_request_age_seconds=None,
            )
        builder = self._runtime.composition.notification_health_builder
        try:
            async with self._db_lock:
                snap = await builder.build()
        except Exception:
            logger.exception("automation_health_requests_unavailable")
            return NotificationRequestsHealthView(
                status=AutomationHealthStatus.DEGRADED,
                enabled=True,
                pending_count=0,
                oldest_request_age_seconds=None,
                errors=(ERR_REQUESTS_UNAVAILABLE,),
            )
        return NotificationRequestsHealthView(
            status=AutomationHealthStatus.HEALTHY,
            enabled=snap.requests_enabled,
            pending_count=snap.pending_count,
            oldest_request_age_seconds=snap.oldest_request_age_seconds,
        )

    async def _delivery_view(self) -> DeliveryHealthView:
        flags = self._readiness.flags
        gate_blocked = bool(self._runtime is not None and self._runtime.delivery_gate_blocked)
        any_delivery_flag = bool(
            flags.notification_delivery_enabled
            or flags.notification_delivery_claiming_enabled
            or flags.notification_delivery_recovery_enabled
        )
        if self._runtime is None:
            return DeliveryHealthView(
                status=AutomationHealthStatus.DISABLED,
                enabled=False,
                gate_blocked=False,
                provider_configured=False,
                matrix_ok=False,
                errors=(ERR_RUNTIME_NOT_WIRED,),
            )
        stack = self._runtime.delivery_stack
        if gate_blocked:
            # GAP1a §4: delivery flags ON without a production provider → the
            # domain is FORCED into the explicitly disabled state. The operator
            # intent is unfulfillable → blocked (rollout-aware, GAP4a §4).
            return DeliveryHealthView(
                status=AutomationHealthStatus.BLOCKED,
                enabled=False,
                gate_blocked=True,
                provider_configured=False,
                matrix_ok=False,
                missing_dependencies=("NOTIFICATION_DELIVERY_PROVIDER",),
                errors=("DELIVERY_GATE_BLOCKED",),
            )
        if not any_delivery_flag:
            return DeliveryHealthView(
                status=AutomationHealthStatus.DISABLED,
                enabled=False,
                gate_blocked=False,
                provider_configured=False,
                matrix_ok=False,
            )
        if stack is None:
            # Delivery flags ON but the delivery stack is not wired (never in
            # the production composition — defensive, GAP4a §6).
            return DeliveryHealthView(
                status=AutomationHealthStatus.DEGRADED,
                enabled=True,
                gate_blocked=False,
                provider_configured=False,
                matrix_ok=False,
                errors=("DELIVERY_STACK_NOT_WIRED",),
            )
        matrix = stack.runtime.matrix
        try:
            async with self._db_lock:
                snap = await stack.health_builder.build()
        except Exception:
            logger.exception("automation_health_delivery_unavailable")
            return DeliveryHealthView(
                status=AutomationHealthStatus.DEGRADED,
                enabled=True,
                gate_blocked=False,
                provider_configured=False,
                matrix_ok=bool(matrix is not None and matrix.ok),
                missing_dependencies=matrix.missing if matrix is not None else (),
                runtime_started=stack.runtime.started,
                is_leader=stack.runtime.is_leader,
                due_count=0,
                stale_claim_count=0,
                oldest_pending_age_seconds=None,
                last_success_at=None,
                last_failure_at=None,
                last_dispatch_at=stack.runtime.last_dispatch_at,
                last_recovery_at=stack.runtime.last_recovery_at,
                errors=(ERR_DELIVERY_UNAVAILABLE,),
            )
        status = _delivery_status(snap, matrix)
        return DeliveryHealthView(
            status=status,
            enabled=snap.delivery_enabled,
            gate_blocked=False,
            provider_configured=snap.provider_configured,
            provider_type=snap.provider_type,
            provider_production_ready=snap.provider_production_ready,
            provider_tls_mode=snap.provider_tls_mode,
            matrix_ok=bool(matrix is not None and matrix.ok),
            missing_dependencies=matrix.missing if matrix is not None else (),
            runtime_started=stack.runtime.started,
            is_leader=stack.runtime.is_leader,
            due_count=snap.due_count,
            stale_claim_count=snap.stale_claim_count,
            oldest_pending_age_seconds=snap.oldest_pending_age_seconds,
            last_success_at=snap.last_success_at,
            last_failure_at=snap.last_failure_at,
            last_failure_classification=snap.last_failure_classification,
            last_dispatch_at=stack.runtime.last_dispatch_at,
            last_recovery_at=stack.runtime.last_recovery_at,
        )

    # -- consumers / SLA (pure flag computation — never DB) --------------- #

    def _consumers_view(self) -> ConsumersHealthView:
        report = self._readiness.enablement_report()
        items: list[ConsumerHealthView] = []
        for status in report.consumers:
            items.append(
                ConsumerHealthView(
                    consumer=status.consumer.value,
                    routing=status.routing_mode.value,
                    readiness=(
                        status.runtime_readiness.value
                        if status.runtime_readiness is not None
                        else None
                    ),
                    effective_b5_enabled=status.effective_b5_enabled,
                    missing_dependencies=status.missing_dependencies,
                )
            )
        blocked = report.blocked_consumers
        queue_only = report.queue_only_consumers
        if report.consumers and all(
            s.routing_mode is ConsumerRoutingMode.LEGACY for s in report.consumers
        ):
            status = AutomationHealthStatus.DISABLED
        elif blocked:
            status = AutomationHealthStatus.BLOCKED
        elif queue_only:
            status = AutomationHealthStatus.DEGRADED
        else:
            status = AutomationHealthStatus.HEALTHY
        return ConsumersHealthView(
            status=status,
            items=tuple(items),
            blocked_count=len(blocked),
            queue_only_count=len(queue_only),
        )

    def _sla_view(self) -> SlaHealthView:
        flags = self._readiness.flags
        scan_flags = SlaScanRuntimeFlags(
            scheduler_enabled=flags.scheduler_enabled,
            leader_election_enabled=flags.leader_election_enabled,
            reconciliation_enabled=flags.reconciliation_enabled,
            claiming_enabled=flags.claiming_enabled,
            execution_enabled=flags.execution_enabled,
            recovery_enabled=flags.recovery_enabled,
            sla_scan_enabled=flags.sla_scan_enabled,
            sla_breach_consumer_enabled=flags.sla_breach_consumer_enabled,
        )
        matrix = evaluate_sla_scan_dependencies(scan_flags)
        enabled = flags.sla_scan_enabled
        if not enabled:
            return SlaHealthView(
                status=AutomationHealthStatus.DISABLED,
                enabled=False,
                schedule_active=False,
                matrix_ok=matrix.ok,
                missing_dependencies=matrix.missing,
                full_b5_loop=matrix.full_b5_loop,
                occurrences_persisted_total=_counter(
                    self._metrics, "sla_scan_occurrences_persisted_total"
                ),
                last_success_at=_last_success(self._metrics),
            )
        if not matrix.ok:
            return SlaHealthView(
                status=AutomationHealthStatus.BLOCKED,
                enabled=True,
                schedule_active=False,
                matrix_ok=False,
                missing_dependencies=matrix.missing,
                full_b5_loop=matrix.full_b5_loop,
                occurrences_persisted_total=_counter(
                    self._metrics, "sla_scan_occurrences_persisted_total"
                ),
                last_success_at=_last_success(self._metrics),
            )
        return SlaHealthView(
            status=AutomationHealthStatus.HEALTHY,
            enabled=True,
            schedule_active=True,
            matrix_ok=True,
            missing_dependencies=(),
            full_b5_loop=matrix.full_b5_loop,
            occurrences_persisted_total=_counter(
                self._metrics, "sla_scan_occurrences_persisted_total"
            ),
            last_success_at=_last_success(self._metrics),
        )


# ---------------------------------------------------------------------------
# Status helpers
# ---------------------------------------------------------------------------


def _scheduler_status(snap) -> AutomationHealthStatus:
    """Scheduler: disabled → blocked (no election) → degraded → healthy.

    A follower worker is HEALTHY — non-leader state is normal (GAP4a §8).
    """
    if not snap.scheduler_enabled:
        return AutomationHealthStatus.DISABLED
    if not snap.leader_election_enabled:
        # Hard dep: without the election the runtime can never lead, so
        # reconciliation/dispatch/recovery can never run (S5c matrix).
        return AutomationHealthStatus.BLOCKED
    if not snap.runtime_started:
        return AutomationHealthStatus.DEGRADED
    if not snap.db_lock_healthy:
        return AutomationHealthStatus.DEGRADED
    return AutomationHealthStatus.HEALTHY


def _execution_status(snap, flags) -> AutomationHealthStatus:
    """Execution: blocked on the inseparable claiming↔execution pair (STG-03),
    degraded on stale claims / DLQ backlog, else healthy. A due queue is NORMAL
    work in progress — never degraded by itself."""
    if flags.execution_enabled and not flags.claiming_enabled:
        return AutomationHealthStatus.BLOCKED
    if flags.claiming_enabled and not flags.execution_enabled:
        # GAP-2: claiming without execution is silent write-only durable work.
        return AutomationHealthStatus.BLOCKED
    if snap.stale_claim_count > 0 or snap.dead_letter_backlog > 0:
        return AutomationHealthStatus.DEGRADED
    return AutomationHealthStatus.HEALTHY


def _delivery_status(snap, matrix) -> AutomationHealthStatus:
    if not snap.delivery_enabled:
        return AutomationHealthStatus.DISABLED
    if not snap.provider_configured:
        return AutomationHealthStatus.BLOCKED
    if not snap.provider_production_ready:
        # A wired provider that is NOT production-capable (the NON-PRODUCTION
        # stub / insecure dev-only SMTP) can never be used for real delivery
        # → the operator intent is unfulfillable (GAP3b §3).
        return AutomationHealthStatus.BLOCKED
    if matrix is not None and not matrix.ok:
        return AutomationHealthStatus.BLOCKED
    if snap.stale_claim_count > 0:
        return AutomationHealthStatus.DEGRADED
    return AutomationHealthStatus.HEALTHY


def _max_status(*statuses: AutomationHealthStatus) -> AutomationHealthStatus:
    """Worst status (blocked > degraded > healthy > disabled) — disabled never wins."""
    return max(statuses, key=lambda s: s.severity)


def _aggregate_status(
    sections: tuple[Any, ...], flags
) -> AutomationHealthStatus:
    """Top-level: disabled when nothing is enabled; else the worst status
    among the non-disabled components (GAP4a §3)."""
    if not _automation_enabled(flags):
        return AutomationHealthStatus.DISABLED
    active = [
        s.status
        for s in sections
        if s.status not in (AutomationHealthStatus.DISABLED, AutomationHealthStatus.UNKNOWN)
    ]
    if not active:
        return AutomationHealthStatus.DISABLED
    return _max_status(*active)


def _readiness_reason(status: AutomationHealthStatus, sections: tuple[Any, ...]) -> str:
    if status is AutomationHealthStatus.DISABLED:
        return "all_automation_flags_disabled"
    if status is AutomationHealthStatus.BLOCKED:
        blocked = [type(s).__name__ for s in sections if s.status is AutomationHealthStatus.BLOCKED]
        return f"blocked_components={','.join(blocked)}"
    if status is AutomationHealthStatus.DEGRADED:
        degraded = [type(s).__name__ for s in sections if s.status is AutomationHealthStatus.DEGRADED]
        return f"degraded_components={','.join(degraded)}"
    return "all_components_healthy"


def _automation_enabled(flags) -> bool:
    return any(bool(getattr(flags, attr)) for attr in _ENABLING_FLAGS)


def _configured_flags(flags) -> dict[str, bool]:
    return {
        name: bool(getattr(flags, name))
        for name in _CONFIGURED_FLAGS
        if hasattr(flags, name)
    }


def _worker_id(runtime) -> str | None:
    try:
        if runtime is None or runtime.scheduler_runtime is None:
            return None
        return runtime.scheduler_runtime.worker_id.value
    except Exception:
        return None


def _warning_dicts(readiness: AutomationRuntimeReadiness) -> tuple[dict[str, str], ...]:
    report = readiness.enablement_report()
    return tuple(
        {
            "code": w.code,
            "severity": w.severity,
            "classification": w.classification,
            "detail": w.detail,
        }
        for w in report.warnings
    )


def _counter(metrics: AutomationMetrics | None, name: str) -> int:
    return metrics.counter(name) if metrics is not None else 0


def _last_success(metrics: AutomationMetrics | None) -> datetime | None:
    """Last successful S5c dispatch cycle (``last_success_timestamp`` gauge).

    The SLA scan occurrence is persisted by the dispatcher and executed by
    that same dispatch cycle — this is the closest supported operational
    success signal (no per-work-type gauge exists; GAP4a §2, no new metrics).
    """
    if metrics is None:
        return None
    ts = metrics.gauge("last_success_timestamp")
    if not ts:
        return None
    try:
        return datetime.fromtimestamp(ts, tz=timezone.utc)
    except (OverflowError, OSError, ValueError):
        return None
