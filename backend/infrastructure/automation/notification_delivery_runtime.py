"""B5 ND4 — production wiring: session → notification delivery runtime stack.

``build_notification_delivery_runtime`` is the ONE-call production wiring
helper for the notification delivery runtime (mirror of
``build_sla_scan_schedule_stack`` in sla_scan.py — lazy infrastructure
imports, session-bound, no globals):

- repository (``SQLAlchemyNotificationDeliveryRepository``) — claiming / ack /
  recovery primitives over the caller's ``AsyncSession`` (ND2);
- service (``NotificationDeliveryService``) — the lifecycle core with the ND4
  outbox emitter (``SQLAlchemyNotificationDeliveryEventEmitter``,
  notification.claimed/sent/retry_scheduled/permanently_failed/cancelled,
  Transaction B semantics — the service owns the commit boundary);
- health (``NotificationDeliveryHealthBuilder``, ND5) — the org-less delivery
  health snapshot (due_count / stale_claim_count / backlog age / last
  success+failure) mirroring its gauges into the shared metrics;
- loops (``NotificationDeliveryDispatchLoop`` / ``NotificationDeliveryRecoveryLoop``)
  — bounded, leader + flag gated (ND4 runtime module);
- runtime (``NotificationDeliveryRuntime``) — the leader-gated facade with the
  APScheduler backstop jobs (``automation:internal:notification_delivery_*``).

The provider registry / contact reader stay OPTIONAL by design: there are ZERO
production providers in the repository (ND1 §6, gate G6/G7 open) — without
them the service reports an explicit ``not_wired`` result and claims nothing
(no silent drop). A real provider plugs in by configuration (ND5+), never by
code.

The caller owns the transaction boundary (the FastAPI ``get_session``
convention commits), the leader election (SHARED with the S5c scheduler
runtime — one leader per automation domain) and the APScheduler instance.
"""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from backend.services.automation.leadership import LeaderElection
from backend.services.automation.notification_delivery_runtime import (
    NotificationDeliveryDispatchLoop,
    NotificationDeliveryRecoveryLoop,
    NotificationDeliveryRuntime,
    NotificationDeliveryRuntimeFlags,
)
from backend.services.automation.notification_delivery_service import (
    NotificationDeliveryFeatureFlags,
    NotificationDeliveryService,
)
from backend.services.automation.observability import (
    AutomationMetrics,
    NotificationDeliveryHealthBuilder,
)


@dataclass(frozen=True, slots=True)
class NotificationDeliveryRuntimeStack:
    """One wired notification delivery runtime stack (B5 ND4).

    - ``service`` — the lifecycle core (claim/ack/recover/events) over the
      builder's ``AsyncSession``;
    - ``repository`` — the SQLAlchemy delivery ledger adapter (same session);
    - ``health_builder`` — the ND5 org-less delivery health observer
      (``NotificationDeliveryHealthSnapshot`` + gauge mirror, I28);
    - ``dispatch_loop`` / ``recovery_loop`` — bounded, leader + flag gated
      cycles (ND4 runtime module);
    - ``runtime`` — the leader-gated facade driving the loops (``dispatch_now``
      / ``recover_now`` + APScheduler backstops).
    """

    service: NotificationDeliveryService
    repository: object
    health_builder: NotificationDeliveryHealthBuilder
    dispatch_loop: NotificationDeliveryDispatchLoop
    recovery_loop: NotificationDeliveryRecoveryLoop
    runtime: NotificationDeliveryRuntime


def build_notification_delivery_runtime(
    session: AsyncSession,
    *,
    delivery_enabled: bool = False,
    claiming_enabled: bool = False,
    recovery_enabled: bool = False,
    worker_id: str = "worker:automation:notification-delivery",
    system_user_id: UUID | None = None,
    provider_registry=None,
    contact_reader=None,
    membership_reader=None,
    template_registry=None,
    leader_election: LeaderElection | None = None,
    scheduler=None,
    metrics: AutomationMetrics | None = None,
    batch_size: int = 50,
    lease_seconds: int = 300,
    dispatch_interval_seconds: float = 15.0,
    recovery_interval_seconds: float = 60.0,
    runtime_flags: NotificationDeliveryRuntimeFlags | None = None,
) -> NotificationDeliveryRuntimeStack:
    """Session → the full ND4 notification delivery runtime stack.

    Lazy infrastructure imports (house pattern, ``build_sla_breach_b5_adapter``
    convention). The caller owns: the transaction boundary, the (shared) leader
    election, the APScheduler instance and the startup wiring (``acquire()``
    after the election is started).

    ``delivery_enabled`` / ``claiming_enabled`` / ``recovery_enabled`` are the
    ``NOTIFICATION_DELIVERY_*`` flags (ND1 §10) feeding the service; the
    runtime facade's own flags (``runtime_flags``, default all-OFF) additionally
    carry the S5 scheduler-stack dependencies of the ND4 hard-dep matrix.
    """
    from backend.infrastructure.automation.adapters import (
        SQLAlchemyNotificationDeliveryEventEmitter,
    )
    from backend.infrastructure.automation.repositories.notification_delivery_repository import (
        SQLAlchemyNotificationDeliveryRepository,
    )

    repository = SQLAlchemyNotificationDeliveryRepository(session, metrics=metrics)
    service = NotificationDeliveryService(
        repository=repository,
        worker_id=worker_id,
        feature_flags=NotificationDeliveryFeatureFlags(
            delivery_enabled=delivery_enabled,
            claiming_enabled=claiming_enabled,
            recovery_enabled=recovery_enabled,
        ),
        provider_registry=provider_registry,
        contact_reader=contact_reader,
        membership_reader=membership_reader,
        template_registry=template_registry,
        system_user_id=system_user_id,
        event_emitter=SQLAlchemyNotificationDeliveryEventEmitter(session),
        # ND5: org-less counters/durations (ND1 §9.3) — never a decision input.
        metrics=metrics,
    )
    # ND5: the org-less delivery health observer (I28) — mirrors the gauges
    # (due_count / backlog_age) into the shared metrics for the alert source.
    health_builder = NotificationDeliveryHealthBuilder(
        repository=repository,
        delivery_enabled=delivery_enabled,
        provider_registry=provider_registry,
        metrics=metrics,
    )
    dispatch_loop = NotificationDeliveryDispatchLoop(
        delivery_service=service,
        batch_size=batch_size,
        lease_seconds=lease_seconds,
        worker_id=worker_id,
        metrics=metrics,
    )
    recovery_loop = NotificationDeliveryRecoveryLoop(
        delivery_service=service,
        batch_size=batch_size,
        worker_id=f"{worker_id}:recovery",
        metrics=metrics,
    )
    runtime = NotificationDeliveryRuntime(
        leader_election=leader_election,
        # When the election is shared, its WorkerId is the canonical identity
        # (metrics/logs attribute work to the same worker); otherwise the
        # runtime generates one.
        worker_id=leader_election.worker_id if leader_election is not None else None,
        flags=runtime_flags or NotificationDeliveryRuntimeFlags(
            delivery_enabled=delivery_enabled,
            claiming_enabled=claiming_enabled,
            recovery_enabled=recovery_enabled,
        ),
        dispatch_loop=dispatch_loop,
        recovery_loop=recovery_loop,
        scheduler=scheduler,
        dispatch_interval_seconds=dispatch_interval_seconds,
        recovery_interval_seconds=recovery_interval_seconds,
        metrics=metrics,
    )
    return NotificationDeliveryRuntimeStack(
        service=service,
        repository=repository,
        health_builder=health_builder,
        dispatch_loop=dispatch_loop,
        recovery_loop=recovery_loop,
        runtime=runtime,
    )
