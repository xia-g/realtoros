"""B5 GAP1a — production automation runtime composition (S5c + P6b + ND4).

ONE call wires the two constructible-but-inert B5 runtimes with their
production dependencies, reusing the existing composition factories — no
runtime internals are re-implemented here:

- ``build_leader_election`` (postgres_lock.py) — the SHARED advisory-lock
  leader election (one leader per automation domain, S5a);
- ``build_automation_composition`` (composition.py) — the S6/S8/S3/S4
  session services stack (execution / recovery / reminder / escalation +
  repositories + metrics + health builders);
- ``build_sla_overdue_scan_handler`` + ``build_sla_scan_schedule_stack``
  (sla_scan.py) — P6b: the ``sla_overdue_scan`` handler injected via
  ``handler_instances``, the allowlisted dispatcher registry callback and
  the idempotent canonical-row bootstrap;
- ``build_notification_delivery_runtime`` (notification_delivery_runtime.py)
  — ND4: repository + service + bounded loops + the leader-gated runtime
  facade.

Lifecycle contract (GAP1a):

- BOTH runtimes are CONSTRUCTED but NEVER STARTED by this module: nothing
  acquires the advisory lock, starts APScheduler, claims work or sends until
  the lifespan calls ``acquire()`` with the scheduler + election flags ON
  (``acquire()`` with disabled flags is a documented no-op). All feature
  flags default OFF (plan §15) — a default deployment constructs the whole
  stack and stays inert.
- Shutdown order is the caller's responsibility (lifespan): delivery runtime
  ``release()`` FIRST, then the scheduler runtime ``release()`` (both share
  the election; the scheduler release stops it — idempotent).
- The composition is session-bound: the caller owns the long-lived
  ``AsyncSession`` and closes it after the runtimes are released.

Provider safety (GAP1a §4 + GAP3b §1):

- The ONLY other provider in the repository is the NON-PRODUCTION
  ``StubNotificationProvider`` (ND1 §6, gate G6/G7 OPEN). This composition
  NEVER wires it: the provider registry is wired ONLY when the BOUNDED
  provider selection (``NotificationProviderKind``) yields a production-
  capable provider — the SMTP adapter (GAP3a), selected by
  ``NOTIFICATION_PROVIDER=smtp`` and constructed only when the ``SMTP_*``
  configuration is valid (``build_smtp_provider_from_settings``).
- If the environment enables ANY ``NOTIFICATION_DELIVERY_*`` flag while no
  production-capable provider is available (stub default / unknown value /
  invalid or absent SMTP config), the wiring FAILS SAFE: it logs a
  configuration error and forces the whole delivery domain into an
  explicitly disabled state (``delivery_gate_blocked=True``; health snapshot
  ``delivery_enabled=False`` / ``provider_configured=False``). Real
  notifications can never be sent through the stub, and the production
  delivery gate stays open (a real provider plugs in by configuration).
- Construction NEVER sends: the provider boundary is reached ONLY by an
  explicit dispatch cycle after the runtime is ``acquire()``d.

Logging rule (S6 regression guard): every log call uses ONLY ``%s``
positional message args — never arbitrary keyword arguments.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from enum import StrEnum
from typing import Any
from uuid import UUID

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from sqlalchemy.ext.asyncio import AsyncSession

from backend.infrastructure.automation.composition import (
    AutomationComposition,
    build_automation_composition,
)
from backend.infrastructure.automation.notification_delivery_runtime import (
    NotificationDeliveryRuntimeStack,
    build_notification_delivery_runtime,
)
from backend.infrastructure.automation.postgres_lock import build_leader_election
from backend.infrastructure.automation.sla_scan import (
    SlaScanScheduleStack,
    build_sla_overdue_scan_handler,
    build_sla_scan_schedule_stack,
)
from backend.infrastructure.automation.smtp_notification_provider import (
    SMTPProviderConfigError,
    build_smtp_provider_from_settings,
)
from backend.services.automation.dispatch import (
    ExecutionDispatchLoop,
    ExpiredClaimRecoveryLoop,
)
from backend.services.automation.leadership import LeaderElection, WorkerId
from backend.services.automation.notification_delivery_runtime import (
    NotificationDeliveryRuntimeFlags,
)
from backend.services.automation.notification_provider import (
    CHANNEL_EMAIL,
    ChannelProviderRegistry,
)
from backend.services.automation.observability import AutomationMetrics
from backend.services.automation.reconciliation import ScheduleReconciler
from backend.services.automation.scheduler import (
    AutomationSchedulerRuntime,
    SchedulerFeatureFlags,
)
from backend.services.automation.system_schedules import (
    SLA_SCAN_SCHEDULE_HANDLER,
    SlaScanRuntimeFlags,
)

logger = logging.getLogger("automation.runtime_composition")

__all__ = [
    "NotificationProviderKind",
    "ProductionAutomationConfig",
    "ProductionAutomationRuntime",
    "build_production_automation_runtime",
]


class NotificationProviderKind(StrEnum):
    """BOUNDED provider selection (GAP3b §1) — the only two choices.

    ``STUB`` is the test/development default and is NEVER production-capable:
    the composition refuses to wire it, so any delivery flag ON with stub
    forces the delivery gate blocked (fail-safe). ``SMTP`` is the production
    email provider, wired ONLY when the SMTP_* configuration is valid
    (``build_smtp_provider_from_settings``, GAP3a); invalid/absent SMTP
    config → the gate stays blocked. An unknown ``NOTIFICATION_PROVIDER``
    value resolves to ``STUB`` (never a production provider) with a
    configuration error logged.
    """

    STUB = "stub"
    SMTP = "smtp"


def _resolve_provider_kind(raw: str | None) -> NotificationProviderKind:
    """Map the ``NOTIFICATION_PROVIDER`` string to the bounded enum.

    Unknown values FAIL SAFE to ``STUB`` — a value outside the bounded set
    can never select a production provider (GAP3b §1).
    """
    try:
        return NotificationProviderKind((raw or "stub").strip().lower() or "stub")
    except ValueError:
        return NotificationProviderKind.STUB


@dataclass(frozen=True, slots=True)
class ProductionAutomationConfig:
    """Every setting consumed by the production automation runtime wiring.

    All flags default OFF (plan §15 — rollback = disable). ``from_settings``
    is a duck-typed convenience: it reads the matching attributes off the
    ``backend.config.Settings`` instance (or any object with the same
    attribute names).
    """

    database_url: str
    system_user_id: UUID | None = None
    worker_id: str = "worker:automation"
    #: Ops-policy instance label for ``WorkerId`` (hostname already included);
    #: empty → ``WorkerId.generate`` falls back to "default".
    worker_instance: str = ""

    # S5 scheduler stack (plan §15 flags 2–6)
    scheduler_enabled: bool = False
    leader_election_enabled: bool = False
    reconciliation_enabled: bool = True
    execution_dispatch_enabled: bool = False
    recovery_dispatch_enabled: bool = False

    # S6 execution stack (flags 16–18)
    execution_enabled: bool = False
    claiming_enabled: bool = False
    recovery_enabled: bool = False
    notification_requests_enabled: bool = False

    # P6b SLA scan (flag 7) + S8a consumer (flag 19, full-B5-loop matrix)
    sla_scan_enabled: bool = False
    sla_breach_consumer_enabled: bool = False

    # ND1 §10 delivery domain (flags 11–13) — provider-gated (GAP1a §4)
    notification_delivery_enabled: bool = False
    notification_delivery_claiming_enabled: bool = False
    notification_delivery_recovery_enabled: bool = False
    #: B5 GAP3b §1 — provider selection (BOUNDED enum: stub|smtp). Default
    #: "stub" is NEVER production-capable: delivery enablement requested
    #: with stub → the gate stays blocked. "smtp" is production-capable and
    #: is wired only when the SMTP_* configuration is valid.
    notification_provider: str = "stub"

    @classmethod
    def from_settings(cls, settings: Any) -> "ProductionAutomationConfig":
        """Build the config from the application settings object (duck-typed)."""
        return cls(
            database_url=settings.DATABASE_URL,
            system_user_id=(
                UUID(str(settings.SYSTEM_USER_ID)) if settings.SYSTEM_USER_ID else None
            ),
            worker_instance=settings.AUTOMATION_WORKER_INSTANCE or "",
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
            notification_delivery_enabled=settings.NOTIFICATION_DELIVERY_ENABLED,
            notification_delivery_claiming_enabled=settings.NOTIFICATION_DELIVERY_CLAIMING_ENABLED,
            notification_delivery_recovery_enabled=settings.NOTIFICATION_DELIVERY_RECOVERY_ENABLED,
            notification_provider=(
                getattr(settings, "NOTIFICATION_PROVIDER", "stub") or "stub"
            ).strip().lower() or "stub",
        )


@dataclass(frozen=True, slots=True)
class ProductionAutomationRuntime:
    """The wired production automation runtime — constructed, NEVER started.

    Health objects are available to the composition layer here (GAP1a §7):
    the scheduler runtime's ``health_snapshot()``, the delivery stack's
    ``health_builder.build()`` + ``runtime.matrix``, and the composition's
    health builders — NO HTTP endpoint (GAP-4).
    """

    #: The S6/S8/S3/S4 services stack over the caller's session.
    composition: AutomationComposition
    #: The shared advisory-lock leader election (one leader per domain).
    election: LeaderElection
    #: S5c scheduler runtime facade (constructed; acquire() is the only start).
    scheduler_runtime: AutomationSchedulerRuntime
    #: The scheduler runtime's own APScheduler instance (internal jobs).
    scheduler: AsyncIOScheduler
    #: The reconcile-loop reconciler (canonical rows → local jobs).
    reconciler: ScheduleReconciler
    #: The bounded S6 dispatch cycle (leader + flag gated).
    dispatch_loop: ExecutionDispatchLoop
    #: The bounded S8 recovery cycle (leader + flag gated).
    recovery_loop: ExpiredClaimRecoveryLoop
    #: P6b SLA scan wiring (handler injected into the composition, dispatcher
    #: registered on the reconciler, idempotent bootstrap for the lifespan).
    sla_scan: SlaScanScheduleStack | None
    #: ND4 delivery stack (service + loops + facade); None when the delivery
    #: runtime could not be wired (never in practice — always constructible).
    delivery_stack: NotificationDeliveryRuntimeStack | None
    #: The delivery runtime's own APScheduler instance (internal jobs).
    delivery_scheduler: AsyncIOScheduler | None
    #: Provider-safety state (GAP1a §4 / GAP3b §1): True when the environment
    #: enabled a delivery flag but no PRODUCTION-CAPABLE provider could be
    #: wired (stub default / unknown value / invalid or absent SMTP config)
    #: → the delivery domain was forced into the explicitly disabled state.
    #: A valid SMTP provider (or no delivery request) keeps it False.
    delivery_gate_blocked: bool
    #: The single in-memory metrics aggregator for the automation domain.
    metrics: AutomationMetrics
    #: The application settings object the composition was built from (the
    #: ``SMTP_*`` source for the provider wiring, GAP3b); None when not passed.
    settings: Any | None = None
    #: The wired production notification provider (GAP3b §1): the SMTP adapter
    #: when ``NOTIFICATION_PROVIDER=smtp`` and the ``SMTP_*`` configuration is
    #: valid; None otherwise (stub default / unknown value / invalid or absent
    #: SMTP config) — the NON-PRODUCTION stub is NEVER wired here.
    delivery_provider: Any | None = None


def build_production_automation_runtime(
    session: AsyncSession,
    *,
    config: ProductionAutomationConfig,
    settings: Any | None = None,
) -> ProductionAutomationRuntime:
    """Session + config → the wired production automation runtime stack.

    Constructs BOTH runtimes with their production dependencies and reuses
    the existing composition factories. Nothing starts here: leadership
    acquisition, APScheduler bootstrap and claiming happen only when the
    lifespan calls ``acquire()`` with the scheduler + election flags on.

    Provider wiring (GAP1a §4 + GAP3b §1): the BOUNDED provider selection
    (``NotificationProviderKind``) resolves to the SMTP adapter ONLY when
    ``NOTIFICATION_PROVIDER=smtp`` AND the ``SMTP_*`` configuration is valid
    (``build_smtp_provider_from_settings`` — needs the ``settings`` object);
    the NON-PRODUCTION stub is NEVER wired. When the environment enables any
    ``NOTIFICATION_DELIVERY_*`` flag without a production-capable provider,
    the delivery domain is forced into the explicitly disabled state and a
    configuration error is logged (fail-safe). Construction never sends: the
    provider boundary is reached only by an explicit dispatch cycle.
    """
    worker = WorkerId.generate(instance_id=config.worker_instance or None)
    election = build_leader_election(config.database_url, worker_id=worker)

    # P6b: the SLA scan handler is built FIRST so it can be injected into the
    # S6 composition via ``handler_instances`` (the S6 runtime dispatches
    # ``sla_overdue_scan`` work to it). The sla stack below reuses the same
    # session for its dispatcher + bootstrap.
    sla_handler = build_sla_overdue_scan_handler(session)

    composition = build_automation_composition(
        session,
        execution_enabled=config.execution_enabled,
        claiming_enabled=config.claiming_enabled,
        recovery_enabled=config.recovery_enabled,
        notification_requests_enabled=config.notification_requests_enabled,
        worker_id=config.worker_id,
        system_user_id=config.system_user_id,
        sla_scan_handler=sla_handler,
    )
    metrics = composition.metrics

    # P6b SLA scan stack — dispatcher (allowlisted registry callback) +
    # idempotent bootstrap. The stack's own handler instance is equivalent to
    # ``sla_handler`` over the same session; the composition drives
    # ``sla_handler`` via ``handler_instances``.
    sla_stack = build_sla_scan_schedule_stack(
        session,
        execution_service=composition.execution_service,
        flags=SlaScanRuntimeFlags(
            scheduler_enabled=config.scheduler_enabled,
            leader_election_enabled=config.leader_election_enabled,
            reconciliation_enabled=config.reconciliation_enabled,
            claiming_enabled=config.claiming_enabled,
            execution_enabled=config.execution_enabled,
            recovery_enabled=config.recovery_enabled,
            sla_scan_enabled=config.sla_scan_enabled,
            sla_breach_consumer_enabled=config.sla_breach_consumer_enabled,
        ),
        metrics=metrics,
    )

    # S5c scheduler runtime — own APScheduler instance, the shared election,
    # the reconciler wired with the allowlisted SLA scan callback.
    scheduler = AsyncIOScheduler()
    reconciler = ScheduleReconciler(
        repository=composition.schedule_repository,
        scheduler=scheduler,
        handler_registry={SLA_SCAN_SCHEDULE_HANDLER: sla_stack.dispatcher.dispatch},
    )
    dispatch_loop = ExecutionDispatchLoop(
        execution_service=composition.execution_service,
        batch_size=50,
        lease_seconds=300,
        worker_id=config.worker_id,
        metrics=metrics,
    )
    recovery_loop = ExpiredClaimRecoveryLoop(
        recovery_service=composition.recovery_service,
        batch_size=50,
        worker_id=f"{config.worker_id}:recovery",
        metrics=metrics,
    )
    scheduler_runtime = AutomationSchedulerRuntime(
        leader_election=election,
        worker_id=election.worker_id,
        flags=SchedulerFeatureFlags(
            scheduler_enabled=config.scheduler_enabled,
            leader_election_enabled=config.leader_election_enabled,
            reconciliation_enabled=config.reconciliation_enabled,
            execution_dispatch_enabled=config.execution_dispatch_enabled,
            recovery_dispatch_enabled=config.recovery_dispatch_enabled,
        ),
        reconciler=reconciler,
        scheduler=scheduler,
        dispatch_loop=dispatch_loop,
        recovery_loop=recovery_loop,
        metrics=metrics,
    )

    # ── Provider wiring (GAP1a §4 + GAP3b §1) ────────────────────────
    # The BOUNDED provider selection maps to the SMTP adapter ONLY when
    # NOTIFICATION_PROVIDER=smtp AND the SMTP_* configuration is valid
    # (build_smtp_provider_from_settings — needs the settings object). The
    # NON-PRODUCTION StubNotificationProvider (ND1 §6) is NEVER wired here:
    # the provider registry stays None unless a production-capable provider
    # exists (GAP3b §1 — the stub is the test/development default).
    provider_kind = _resolve_provider_kind(config.notification_provider)
    delivery_provider = None
    provider_config_error: str | None = None
    if provider_kind is NotificationProviderKind.SMTP:
        if settings is None:
            provider_config_error = (
                "NOTIFICATION_PROVIDER=smtp but the application settings "
                "object was not passed to the composition (SMTP_* config "
                "unavailable)"
            )
        else:
            try:
                delivery_provider = build_smtp_provider_from_settings(settings)
            except SMTPProviderConfigError as exc:
                # Invalid SMTP config is a startup/readiness error, never a
                # crash of an unrelated API operation (GAP3a §12).
                provider_config_error = (
                    f"invalid SMTP provider configuration ({exc})"
                )
            if delivery_provider is None and provider_config_error is None:
                # SMTP selected but not configured (empty SMTP_HOST) → the
                # gate stays blocked; no provider is constructed (GAP3a §12).
                provider_config_error = (
                    "NOTIFICATION_PROVIDER=smtp but SMTP is not configured "
                    "(SMTP_HOST empty)"
                )
    if delivery_provider is not None:
        logger.info(
            "notification_provider_wired provider=%s worker_id=%s "
            "production_ready=%s",
            provider_kind.value,
            worker.value,
            "yes" if delivery_provider.is_production_ready else "no",
        )

    delivery_requested = bool(
        config.notification_delivery_enabled
        or config.notification_delivery_claiming_enabled
        or config.notification_delivery_recovery_enabled
    )
    # GAP1a §4 + GAP3b: any delivery flag WITHOUT a production-capable
    # provider (stub default / unknown value / invalid or absent SMTP config)
    # FAILS SAFE → the whole delivery domain is forced into the explicitly
    # disabled state (health: delivery_enabled=False / provider_configured=False).
    # The production delivery gate G6/G7 stays OPEN.
    delivery_gate_blocked = delivery_requested and delivery_provider is None
    if delivery_gate_blocked:
        logger.warning(
            "notification_delivery_configuration_error reason=%s "
            "forced_disabled=yes worker_id=%s provider=%s",
            provider_config_error
            or (
                "no production notification provider wired (only the "
                "NON-PRODUCTION StubNotificationProvider exists); delivery "
                "stays explicitly disabled (gate G6/G7 open)"
            ),
            worker.value,
            provider_kind.value,
        )
    elif provider_config_error is not None:
        # The provider selection itself is broken, but no delivery flag is ON
        # → the app keeps running (delivery is disabled anyway); the operator
        # still sees the misconfiguration at startup.
        logger.warning(
            "notification_delivery_configuration_error reason=%s "
            "forced_disabled=no worker_id=%s provider=%s",
            provider_config_error,
            worker.value,
            provider_kind.value,
        )
    delivery_enabled_effective = (
        False if delivery_gate_blocked else config.notification_delivery_enabled
    )

    delivery_scheduler = AsyncIOScheduler()
    delivery_stack = build_notification_delivery_runtime(
        session,
        delivery_enabled=delivery_enabled_effective,
        claiming_enabled=delivery_enabled_effective,
        recovery_enabled=delivery_enabled_effective,
        worker_id=f"{config.worker_id}:notification-delivery",
        system_user_id=config.system_user_id,
        # GAP3b: the provider registry is wired ONLY when a production-capable
        # provider was constructed; otherwise the seams stay None so the
        # service reports ``not_wired`` and claims nothing (GAP1a §4).
        provider_registry=(
            ChannelProviderRegistry({CHANNEL_EMAIL: delivery_provider})
            if delivery_provider is not None
            else None
        ),
        contact_reader=None,
        membership_reader=None,
        template_registry=None,
        leader_election=election,
        scheduler=delivery_scheduler,
        metrics=metrics,
        runtime_flags=NotificationDeliveryRuntimeFlags(
            scheduler_enabled=config.scheduler_enabled,
            leader_election_enabled=config.leader_election_enabled,
            reconciliation_enabled=config.reconciliation_enabled,
            delivery_enabled=delivery_enabled_effective,
            claiming_enabled=delivery_enabled_effective,
            recovery_enabled=delivery_enabled_effective,
        ),
    )

    return ProductionAutomationRuntime(
        composition=composition,
        election=election,
        scheduler_runtime=scheduler_runtime,
        scheduler=scheduler,
        reconciler=reconciler,
        dispatch_loop=dispatch_loop,
        recovery_loop=recovery_loop,
        sla_scan=sla_stack,
        delivery_stack=delivery_stack,
        delivery_scheduler=delivery_scheduler,
        delivery_gate_blocked=delivery_gate_blocked,
        metrics=metrics,
        settings=settings,
        delivery_provider=delivery_provider,
    )
