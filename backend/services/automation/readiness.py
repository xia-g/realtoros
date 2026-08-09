"""B5 GAP2a — automation runtime readiness model + consumer fail-closed policy.

Closes GAP-2 (rollout plan C0.3 #2, C8.2): the production consumer builders
used to be wired WITHOUT the runtime execution flags, so enabling a consumer
routing flag (``AUTOMATION_CONSUMER_*_ENABLED``) silently produced WRITE-ONLY
durable work — tasks/attempts/reminders were persisted but the S5/S6/S7 chain
never executed them (``create_attempt`` is deliberately not flag-gated: it is
the durable-queue write; claim/execute are).

This module is the canonical runtime readiness model (stdlib-only, service
layer — same pattern as ``SlaScanRuntimeFlags`` /
``evaluate_sla_scan_dependencies`` in ``system_schedules.py``):

- ``AutomationRuntimeFlags`` — immutable snapshot of every setting the
  consumer readiness evaluation needs (duck-typed ``from_settings``, no env
  reads inside consumers/builders).
- ``AutomationRuntimeReadiness`` — evaluates the per-consumer dependency
  matrix and produces an immutable ``ConsumerRuntimePolicy`` per consumer:
  the composition root (``main.py`` lifespan) passes that policy into the
  consumer AND its builder. Consumers never parse configuration themselves.
- ``EnablementReport`` / ``validate_automation_enablement`` — central startup
  validator (GAP2a §7): non-fatal by design — safe disabled defaults never
  become startup errors.

Policy (GAP2a §4/§8 — fail closed, no silent write-only, no silent drop):

- routing flag OFF (default) → ``legacy``: the legacy consumer path is used,
  unchanged (M3 single-active-path coexistence).
- routing flag ON + required execution chain ON → ``b5`` / ``ready``: the B5
  path is activated AND the builder receives the REAL execution/claiming/
  recovery/notification-requests flags (GAP-2 fix).
- routing flag ON + missing chain + ``AUTOMATION_CONSUMER_QUEUE_ONLY_ENABLED``
  (explicit rollout control, default OFF) → ``b5`` / ``queue_only``: the
  write-only observation stage of the rollout plan (C8.2 Шаг A) — durable
  work is created, execution stays disabled, observable via metric + summary.
- routing flag ON + missing chain + queue-only OFF → ``blocked``: the
  consumer STAYS on the legacy path (never switches to B5, S8 coexistence /
  rollback), the blocked state is observable (metric + startup summary), and
  events are still handled by legacy — never silently accepted and dropped.

Dependency matrix (GAP2a §3):

- sla_breach: durable ESCALATION attempt → S6 execution → EscalationService →
  S7 NotificationRequest. Full loop needs the scheduler stack (dispatch
  driver), claiming+execution, the recovery safety net and the S7 writer
  (E4/E9 hard edge).
- compliance_check: CREATE_TASK only — the COMPLIANCE_REVIEW task IS the
  outcome; NO deferred work, NO notification. Immediate path only: the
  consumer flag is sufficient, no scheduler/execution deps (GAP2a §3).
- checkpoint_reminder: the STAGE_ENTRY reminder is written synchronously
  (write capability = consumer flag), but the later send (S3 → S7
  NotificationRequest, E13) requires the full execution chain + the S7
  writer. Write/execute/notify capabilities are separated accordingly.

Observability (GAP2a §9): per-consumer bounded metrics (consumer name is a
bounded label — no org ids):

- ``automation_consumer_routing_mode_<consumer>`` gauge: 0 legacy / 1 b5 /
  2 blocked
- ``automation_consumer_runtime_blocked_total_<consumer>`` counter
- ``automation_consumer_queue_only_total_<consumer>`` counter

Logging (GAP2a §10): the startup readiness summary is emitted by the
composition root with %s positional args only (S6 regression guard — no
arbitrary logger kwargs, no secrets).
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from backend.services.automation.observability import AutomationMetrics

__all__ = [
    "ConsumerName",
    "ConsumerRoutingMode",
    "ConsumerRuntimeReadiness",
    "ConsumerDependency",
    "AutomationRuntimeFlags",
    "ConsumerRuntimeStatus",
    "ConsumerRuntimePolicy",
    "EnablementWarning",
    "EnablementReport",
    "AutomationRuntimeReadiness",
    "validate_automation_enablement",
]

# ---------------------------------------------------------------------------
# Bounded identifiers
# ---------------------------------------------------------------------------


class ConsumerName(StrEnum):
    """The three S8 consumers (bounded set — the only label dimension)."""

    SLA_BREACH = "sla_breach"
    COMPLIANCE_CHECK = "compliance_check"
    CHECKPOINT_REMINDER = "checkpoint_reminder"


class ConsumerRoutingMode(StrEnum):
    """Effective routing of one consumer at startup (GAP2a §9)."""

    #: Routing flag OFF → the legacy notification path (unchanged default).
    LEGACY = "legacy"
    #: Routing flag ON → the B5 runtime path (ready or queue-only).
    B5 = "b5"
    #: Routing flag ON but the required runtime chain is missing and queue-only
    #: is not enabled → the consumer STAYS on legacy (fail closed, §8).
    BLOCKED = "blocked"


class ConsumerRuntimeReadiness(StrEnum):
    """Readiness of the B5 path when it is routed (GAP2a §9).

    ``None`` on the status when the consumer is routed to legacy.
    """

    #: Required execution chain enabled → the full B5 loop can run.
    READY = "ready"
    #: Explicit queue-only observation stage (rollout C8.2 Шаг A) — durable
    #: work is written, execution intentionally disabled.
    QUEUE_ONLY = "queue_only"
    #: Required execution chain missing and queue-only not enabled.
    BLOCKED = "blocked"


# ---------------------------------------------------------------------------
# Dependency matrix
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ConsumerDependency:
    """One required runtime dependency of a consumer's full B5 loop.

    - ``attr`` — attribute on ``AutomationRuntimeFlags``;
    - ``env`` — the operator-actionable env var (startup summary / report);
    - ``code`` — bounded machine code (metrics / logs, no free text).
    """

    attr: str
    env: str
    code: str


#: sla_breach / checkpoint_reminder: full-loop execution chain (plan §15
#: matrix; STG-05/STG-07 prerequisites include STG-02/03/04). The scheduler
#: stack is required because the S5c dispatch loop is the only claim→execute
#: driver; the S7 writer is required because the escalation/reminder send
#: paths write a NotificationRequest in the same transaction (E4/E13 hard
#: edge — without it the execution handler fails with
#: ``NotificationRequestsDisabled``).
_FULL_LOOP_CHAIN: tuple[ConsumerDependency, ...] = (
    ConsumerDependency("scheduler_enabled", "AUTOMATION_SCHEDULER_ENABLED", "SCHEDULER"),
    ConsumerDependency(
        "leader_election_enabled",
        "AUTOMATION_SCHEDULER_LEADER_ELECTION_ENABLED",
        "LEADER_ELECTION",
    ),
    ConsumerDependency(
        "execution_dispatch_enabled",
        "AUTOMATION_SCHEDULER_DISPATCH_ENABLED",
        "EXECUTION_DISPATCH",
    ),
    ConsumerDependency("claiming_enabled", "AUTOMATION_CLAIMING_ENABLED", "CLAIMING"),
    ConsumerDependency("execution_enabled", "AUTOMATION_EXECUTION_ENABLED", "EXECUTION"),
    ConsumerDependency(
        "recovery_dispatch_enabled",
        "AUTOMATION_SCHEDULER_RECOVERY_ENABLED",
        "RECOVERY_DISPATCH",
    ),
    ConsumerDependency("recovery_enabled", "AUTOMATION_RECOVERY_ENABLED", "RECOVERY"),
    ConsumerDependency(
        "notification_requests_enabled",
        "AUTOMATION_NOTIFICATION_REQUESTS_ENABLED",
        "NOTIFICATION_REQUESTS",
    ),
)

#: Per-consumer required chain (GAP2a §3). compliance_check has NO entry: the
#: CREATE_TASK-only path is synchronous and complete — the task IS the
#: outcome; no scheduler/execution deps for creating it.
_CONSUMER_DEPENDENCIES: dict[ConsumerName, tuple[ConsumerDependency, ...]] = {
    ConsumerName.SLA_BREACH: _FULL_LOOP_CHAIN,
    ConsumerName.COMPLIANCE_CHECK: (),
    ConsumerName.CHECKPOINT_REMINDER: _FULL_LOOP_CHAIN,
}

#: Routing flag attr on ``AutomationRuntimeFlags`` per consumer.
_ROUTING_FLAG_ATTR: dict[ConsumerName, str] = {
    ConsumerName.SLA_BREACH: "sla_breach_consumer_enabled",
    ConsumerName.COMPLIANCE_CHECK: "compliance_check_consumer_enabled",
    ConsumerName.CHECKPOINT_REMINDER: "checkpoint_reminder_consumer_enabled",
}

#: Routing mode → gauge value (0 legacy / 1 b5 / 2 blocked).
_ROUTING_MODE_GAUGE: dict[ConsumerRoutingMode, float] = {
    ConsumerRoutingMode.LEGACY: 0.0,
    ConsumerRoutingMode.B5: 1.0,
    ConsumerRoutingMode.BLOCKED: 2.0,
}


# ---------------------------------------------------------------------------
# Flags snapshot (canonical, duck-typed from Settings — no env reads below)
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class AutomationRuntimeFlags:
    """Every setting consumed by the consumer readiness evaluation.

    Attribute names mirror the plan §15 flag names; ``from_settings`` is a
    duck-typed convenience reading the matching attributes off
    ``backend.config.Settings`` (or any object with the same attribute
    names). All defaults are OFF (plan §15) — a default deployment evaluates
    to legacy routing for every consumer.
    """

    # S5 scheduler stack (flags 2–6)
    scheduler_enabled: bool = False
    leader_election_enabled: bool = False
    reconciliation_enabled: bool = True
    execution_dispatch_enabled: bool = False
    recovery_dispatch_enabled: bool = False

    # S6 execution stack (flags 10, 16–18)
    execution_enabled: bool = False
    claiming_enabled: bool = False
    recovery_enabled: bool = False
    notification_requests_enabled: bool = False

    # P6b SLA scan (flag 7)
    sla_scan_enabled: bool = False

    # S8 consumer routing flags (flags 19–21)
    sla_breach_consumer_enabled: bool = False
    compliance_check_consumer_enabled: bool = False
    checkpoint_reminder_consumer_enabled: bool = False

    # ND delivery domain (flags 11–13) — for the global picture only; the
    # delivery gate itself is provider-gated in the GAP1a composition.
    notification_delivery_enabled: bool = False
    notification_delivery_claiming_enabled: bool = False
    notification_delivery_recovery_enabled: bool = False
    #: B5 GAP3b — provider selection (BOUNDED enum: stub|smtp). "stub" is
    #: the test/development default and is NEVER production-capable: delivery
    #: flags ON with stub → the GAP1a composition forces the gate blocked
    #: (health delivery_enabled=false). "smtp" intends a production provider.
    notification_provider: str = "stub"

    @classmethod
    def from_settings(cls, settings: Any) -> "AutomationRuntimeFlags":
        """Build the flags snapshot from the application settings (duck-typed)."""
        return cls(
            scheduler_enabled=settings.AUTOMATION_SCHEDULER_ENABLED,
            leader_election_enabled=settings.AUTOMATION_SCHEDULER_LEADER_ELECTION_ENABLED,
            reconciliation_enabled=settings.AUTOMATION_SCHEDULER_RECONCILIATION_ENABLED,
            execution_dispatch_enabled=settings.AUTOMATION_SCHEDULER_DISPATCH_ENABLED,
            recovery_dispatch_enabled=settings.AUTOMATION_SCHEDULER_RECOVERY_ENABLED,
            execution_enabled=settings.AUTOMATION_EXECUTION_ENABLED,
            claiming_enabled=settings.AUTOMATION_CLAIMING_ENABLED,
            recovery_enabled=settings.AUTOMATION_RECOVERY_ENABLED,
            notification_requests_enabled=settings.AUTOMATION_NOTIFICATION_REQUESTS_ENABLED,
            sla_scan_enabled=settings.AUTOMATION_SLA_SCAN_ENABLED,
            sla_breach_consumer_enabled=settings.AUTOMATION_CONSUMER_SLA_BREACH_ENABLED,
            compliance_check_consumer_enabled=settings.AUTOMATION_CONSUMER_COMPLIANCE_CHECK_ENABLED,
            checkpoint_reminder_consumer_enabled=settings.AUTOMATION_CONSUMER_CHECKPOINT_REMINDER_ENABLED,
            notification_delivery_enabled=settings.NOTIFICATION_DELIVERY_ENABLED,
            notification_delivery_claiming_enabled=settings.NOTIFICATION_DELIVERY_CLAIMING_ENABLED,
            notification_delivery_recovery_enabled=settings.NOTIFICATION_DELIVERY_RECOVERY_ENABLED,
            notification_provider=(
                getattr(settings, "NOTIFICATION_PROVIDER", "stub") or "stub"
            ).strip().lower() or "stub",
        )


# ---------------------------------------------------------------------------
# Per-consumer status / policy
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ConsumerRuntimeStatus:
    """Bounded startup status of one consumer (GAP2a §9).

    - ``routing_mode`` — legacy / b5 / blocked;
    - ``runtime_readiness`` — ready / queue_only / blocked; ``None`` when the
      consumer is routed to legacy (the dimension does not apply);
    - ``effective_b5_enabled`` — the value the composition root MUST pass as
      ``b5_enabled`` (fail-closed: False for blocked);
    - ``missing_dependencies`` — operator-actionable env vars (empty when the
      chain is complete or the consumer has no runtime deps);
    - ``missing_codes`` — bounded machine codes of the same dependencies.
    """

    consumer: ConsumerName
    routing_mode: ConsumerRoutingMode
    runtime_readiness: ConsumerRuntimeReadiness | None
    effective_b5_enabled: bool
    missing_dependencies: tuple[str, ...] = ()
    missing_codes: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ConsumerRuntimePolicy:
    """Immutable policy handed to a consumer AND its builder (GAP2a §5).

    The composition root builds one policy per consumer from the readiness
    model; the consumer uses ``effective_b5_enabled`` (routing), the builder
    receives ``execution_enabled`` / ``claiming_enabled`` /
    ``recovery_enabled`` / ``notification_requests_enabled`` so the adapter
    composition is built with the REAL runtime flags — never the silent
    defaults (GAP-2). No env reads, no config parsing inside consumers.
    """

    consumer: ConsumerName
    status: ConsumerRuntimeStatus

    #: Raw runtime-chain flags passed into the adapter builder.
    execution_enabled: bool
    claiming_enabled: bool
    recovery_enabled: bool
    notification_requests_enabled: bool

    @property
    def effective_b5_enabled(self) -> bool:
        """Effective routing decision (fail-closed: False when blocked)."""
        return self.status.effective_b5_enabled


# ---------------------------------------------------------------------------
# Central startup validator / report (GAP2a §6/§7)
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class EnablementWarning:
    """A cross-cutting flag-combination classification (GAP2a §6).

    ``severity`` is ``"info"`` (documented-valid combination) or
    ``"warning"`` (degraded / blocked combination) — NEVER an error: safe
    disabled defaults must not become startup errors (§7/§11).
    """

    code: str
    severity: str
    classification: str
    detail: str


@dataclass(frozen=True, slots=True)
class EnablementReport:
    """Result of ``validate_automation_enablement`` (GAP2a §7).

    Non-fatal by design: blocked combinations are reported and observable,
    never raised at startup. Consumers in ``blocked`` state stay on the
    legacy path (S8 coexistence / rollback) — no silent write-only, no
    silent drop.
    """

    consumers: tuple[ConsumerRuntimeStatus, ...]
    warnings: tuple[EnablementWarning, ...]
    queue_only_enabled: bool

    @property
    def blocked_consumers(self) -> tuple[ConsumerRuntimeStatus, ...]:
        return tuple(
            s for s in self.consumers if s.routing_mode is ConsumerRoutingMode.BLOCKED
        )

    @property
    def queue_only_consumers(self) -> tuple[ConsumerRuntimeStatus, ...]:
        return tuple(
            s
            for s in self.consumers
            if s.runtime_readiness is ConsumerRuntimeReadiness.QUEUE_ONLY
        )

    @property
    def ready_consumers(self) -> tuple[ConsumerRuntimeStatus, ...]:
        return tuple(
            s for s in self.consumers if s.runtime_readiness is ConsumerRuntimeReadiness.READY
        )


# ---------------------------------------------------------------------------
# Readiness model
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class AutomationRuntimeReadiness:
    """Evaluated runtime readiness of the three S8 consumers (GAP2a §2/§3).

    Immutable value object: flags snapshot + the explicit queue-only control
    in, per-consumer status / policy out. Never raises for a disabled
    default — a default deployment is simply all-legacy.
    """

    flags: AutomationRuntimeFlags
    queue_only_enabled: bool = False

    @classmethod
    def from_settings(cls, settings: Any) -> "AutomationRuntimeReadiness":
        """Build the readiness model from the application settings (duck-typed)."""
        return cls(
            flags=AutomationRuntimeFlags.from_settings(settings),
            queue_only_enabled=bool(
                getattr(settings, "AUTOMATION_CONSUMER_QUEUE_ONLY_ENABLED", False)
            ),
        )

    # -- per-consumer evaluation ------------------------------------------ #

    def consumer_status(self, consumer: ConsumerName) -> ConsumerRuntimeStatus:
        """Evaluate one consumer: routing flag → required chain → status.

        Fail-closed rule (§4/§8): routing flag ON + missing chain + queue-only
        OFF → ``blocked`` (effective B5 disabled — the consumer stays on the
        legacy path; events are still handled, never silently dropped).
        """
        routing_enabled = bool(getattr(self.flags, _ROUTING_FLAG_ATTR[consumer]))
        if not routing_enabled:
            return ConsumerRuntimeStatus(
                consumer=consumer,
                routing_mode=ConsumerRoutingMode.LEGACY,
                runtime_readiness=None,
                effective_b5_enabled=False,
            )

        deps = _CONSUMER_DEPENDENCIES.get(consumer, ())
        missing = tuple(d for d in deps if not getattr(self.flags, d.attr))
        if not missing:
            return ConsumerRuntimeStatus(
                consumer=consumer,
                routing_mode=ConsumerRoutingMode.B5,
                runtime_readiness=ConsumerRuntimeReadiness.READY,
                effective_b5_enabled=True,
            )

        missing_envs = tuple(d.env for d in missing)
        missing_codes = tuple(d.code for d in missing)
        if self.queue_only_enabled:
            return ConsumerRuntimeStatus(
                consumer=consumer,
                routing_mode=ConsumerRoutingMode.B5,
                runtime_readiness=ConsumerRuntimeReadiness.QUEUE_ONLY,
                effective_b5_enabled=True,
                missing_dependencies=missing_envs,
                missing_codes=missing_codes,
            )
        return ConsumerRuntimeStatus(
            consumer=consumer,
            routing_mode=ConsumerRoutingMode.BLOCKED,
            runtime_readiness=ConsumerRuntimeReadiness.BLOCKED,
            effective_b5_enabled=False,
            missing_dependencies=missing_envs,
            missing_codes=missing_codes,
        )

    def consumer_statuses(self) -> tuple[ConsumerRuntimeStatus, ...]:
        """All three consumer statuses in a stable order (bounded set)."""
        return tuple(self.consumer_status(c) for c in ConsumerName)

    def consumer_policy(self, consumer: ConsumerName) -> ConsumerRuntimePolicy:
        """Immutable policy for the consumer + its builder (GAP2a §5)."""
        status = self.consumer_status(consumer)
        return ConsumerRuntimePolicy(
            consumer=consumer,
            status=status,
            execution_enabled=self.flags.execution_enabled,
            claiming_enabled=self.flags.claiming_enabled,
            recovery_enabled=self.flags.recovery_enabled,
            notification_requests_enabled=self.flags.notification_requests_enabled,
        )

    # -- global classification (GAP2a §6) --------------------------------- #

    def global_warnings(self) -> tuple[EnablementWarning, ...]:
        """Cross-cutting flag-combination classifications (GAP2a §6).

        Per-consumer combinations (consumer ON + chain OFF, checkpoint ON +
        requests OFF) are captured by ``consumer_status``; this function
        classifies the combinations that span flags/domains.
        """
        f = self.flags
        warnings: list[EnablementWarning] = []

        if f.execution_enabled and not f.claiming_enabled:
            warnings.append(
                EnablementWarning(
                    code="execution_without_claiming",
                    severity="warning",
                    classification="blocked",
                    detail=(
                        "AUTOMATION_EXECUTION_ENABLED=1 without "
                        "AUTOMATION_CLAIMING_ENABLED: the S5c dispatch loop is "
                        "disabled (claiming AND execution required) — no durable "
                        "work runs (STG-03 flags are inseparable)."
                    ),
                )
            )
        if f.execution_enabled and not f.recovery_enabled:
            warnings.append(
                EnablementWarning(
                    code="execution_without_recovery",
                    severity="warning",
                    classification="warning_degraded",
                    detail=(
                        "AUTOMATION_EXECUTION_ENABLED=1 without "
                        "AUTOMATION_RECOVERY_ENABLED: expired claims are never "
                        "recovered (stale claims accumulate until manual "
                        "intervention); poison acks still land in the DLQ "
                        "(the DLQ writer lives under execution)."
                    ),
                )
            )
        if f.scheduler_enabled and not f.execution_enabled:
            warnings.append(
                EnablementWarning(
                    code="scheduler_without_execution",
                    severity="info",
                    classification="valid",
                    detail=(
                        "Scheduler stack ON with execution OFF: scheduler-only "
                        "stage (STG-01) — the dispatch loop stays disabled until "
                        "claiming+execution are enabled; no work runs."
                    ),
                )
            )
        if f.notification_requests_enabled and not (
            f.notification_delivery_enabled
            or f.notification_delivery_claiming_enabled
            or f.notification_delivery_recovery_enabled
        ):
            warnings.append(
                EnablementWarning(
                    code="requests_without_delivery",
                    severity="info",
                    classification="valid_queue_only",
                    detail=(
                        "Notification-request writer ON with delivery OFF: "
                        "requests accumulate PENDING (documented STG-02 before "
                        "STG-09, C10.2); delivery additionally requires a "
                        "production provider (GAP-3)."
                    ),
                )
            )
        if (
            f.notification_delivery_enabled
            or f.notification_delivery_claiming_enabled
            or f.notification_delivery_recovery_enabled
        ) and f.notification_provider != "smtp":
            # GAP3b: the warning fires ONLY when the provider selection cannot
            # yield a production provider (stub default / unknown). Selecting
            # smtp intends a production provider — the actual SMTP config
            # validity is observed by the health delivery section, not by this
            # flag-level classification.
            warnings.append(
                EnablementWarning(
                    code="delivery_without_provider",
                    severity="warning",
                    classification="blocked",
                    detail=(
                        "Delivery flag(s) ON but no production provider is wired: "
                        "the GAP1a composition forces the delivery domain into "
                        "the explicitly disabled state (provider safety §4) — "
                        "delivery_gate_blocked=True, health delivery_enabled=False."
                    ),
                )
            )
        if f.sla_scan_enabled and not f.sla_breach_consumer_enabled:
            warnings.append(
                EnablementWarning(
                    code="sla_scan_without_b5_consumer",
                    severity="info",
                    classification="valid",
                    detail=(
                        "SLA scan ON with the sla_breach B5 consumer OFF: scan "
                        "events are delivered via the LEGACY consumer path "
                        "(full_b5_loop=False) — never a silent breach drop."
                    ),
                )
            )
        return tuple(warnings)

    # -- report (GAP2a §7) ------------------------------------------------ #

    def enablement_report(self) -> EnablementReport:
        """Central validator result — non-fatal, safe-disabled defaults."""
        return EnablementReport(
            consumers=self.consumer_statuses(),
            warnings=self.global_warnings(),
            queue_only_enabled=self.queue_only_enabled,
        )

    # -- observability (GAP2a §9) ----------------------------------------- #

    def record_startup_metrics(self, metrics: AutomationMetrics | None) -> None:
        """Record the per-consumer bounded startup metrics (no org ids).

        - ``automation_consumer_routing_mode_<consumer>`` gauge:
          0 legacy / 1 b5 / 2 blocked (set for every consumer);
        - ``automation_consumer_runtime_blocked_total_<consumer>`` counter —
          incremented once per startup when the consumer is blocked;
        - ``automation_consumer_queue_only_total_<consumer>`` counter —
          incremented once per startup in explicit queue-only mode.
        """
        if metrics is None:
            return
        for status in self.consumer_statuses():
            suffix = status.consumer.value
            metrics.set_gauge(
                f"automation_consumer_routing_mode_{suffix}",
                _ROUTING_MODE_GAUGE[status.routing_mode],
            )
            if status.runtime_readiness is ConsumerRuntimeReadiness.BLOCKED:
                metrics.increment(f"automation_consumer_runtime_blocked_total_{suffix}")
            elif status.runtime_readiness is ConsumerRuntimeReadiness.QUEUE_ONLY:
                metrics.increment(f"automation_consumer_queue_only_total_{suffix}")


def validate_automation_enablement(settings: Any) -> EnablementReport:
    """Central startup validator (GAP2a §7).

    Preferred over discovering missing dependencies after production events:
    the composition root calls this once at startup, logs the report
    (non-fatal), and the per-consumer policies drive fail-closed routing.
    """
    return AutomationRuntimeReadiness.from_settings(settings).enablement_report()
