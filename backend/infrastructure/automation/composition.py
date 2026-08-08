"""Automation composition root (S6 part 3 + S7b) — session → runtime stack wiring.

Pure factory (no global singleton, no circular imports — same convention as
``backend/infrastructure/organization/__init__.py`` ``build_membership_read_ports``).
One ``build_automation_composition(session)`` call wires the runtime execution
stack over a session:

- ``AutomationRecoveryService`` — the REAL ``DeadLetterWriter`` (S8): poison
  acks and recovery exhaustion land in ``automation_dead_letters`` (R2, ID7),
  and it implements the expired-claim recovery batch primitive (plan §7.3).
- ``AutomationExecutionService`` — claim → run → ack lifecycle with the
  recovery service as its dead-letter writer and ``AutomationMetrics`` hooks.
- ``ReminderService`` / ``EscalationService`` (S3/S4) — the OWNER services the
  execution handlers delegate to, wired with the PRODUCTION
  ``SQLAlchemyNotificationGateway`` (S7 N1 writer → ``notifications``, flush-only,
  same session) and the production reminder/escalation outbox emitters. NO test
  double anywhere in this composition.
- ``AutomationMetrics`` + ``AutomationHealthBuilder`` — observability
  (plan §17.2/§17.3, org-less aggregates, I28).
- ``NotificationHealthBuilder`` (S7c) — notification-request health: pending
  count + oldest request age + the S7 flag, mirrored into the same metrics.
- ``NotificationDeliveryHealthBuilder`` (ND5) — notification-DELIVERY health:
  due count / stale claims / backlog age / last success+failure (org-less
  aggregates, I28), mirrored into the same metrics.
- ``StructlogAuditWriter`` — the production audit sink (structlog pipeline).

Feature flags default OFF (plan §15, env ``AUTOMATION_*`` in config.py):
``execution_enabled`` (automation.execution), ``claiming_enabled``
(automation.claiming), ``recovery_enabled`` (automation.recovery),
``notification_requests_enabled`` (S7: automation.notification-requests — the
production gateway raises ``NotificationRequestsDisabled`` while OFF: the
disabled mode is EXPLICIT, no silent notification drop). The composition does
NOT start the scheduler, register consumers, or touch the feature-flag
environment — it only wires what the caller asks for.

The wiring is session-bound: repositories/emitter/gateway/transaction share the
caller's ``AsyncSession``; the caller owns the transaction boundary (the
FastAPI ``get_session`` convention commits). The services are stateless aside
from injected dependencies, so one composition instance serves any number of
workers; the recovery service's ``worker_id`` is derived from the execution
worker id so crash-trails are attributable.
"""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from backend.infrastructure.automation.adapters import (
    SQLAlchemyAutomationEscalationEventEmitter,
    SQLAlchemyAutomationExecutionEventEmitter,
    SQLAlchemyAutomationReminderEventEmitter,
    SQLAlchemyNotificationDeliveryEventEmitter,
    SQLAlchemyTransaction,
    StructlogAuditWriter,
)
from backend.infrastructure.automation.notification_gateway import (
    SQLAlchemyNotificationGateway,
    SQLAlchemyNotificationRequestReader,
)
from backend.infrastructure.automation.repositories.dead_letter_repository import (
    SQLAlchemyAutomationDeadLetterRepository,
)
from backend.infrastructure.automation.repositories.escalation_repository import (
    SQLAlchemyAutomationEscalationRepository,
)
from backend.infrastructure.automation.repositories.job_execution_repository import (
    SQLAlchemyAutomationJobExecutionRepository,
)
from backend.infrastructure.automation.repositories.notification_delivery_repository import (
    SQLAlchemyNotificationDeliveryRepository,
)
from backend.infrastructure.automation.repositories.reminder_repository import (
    SQLAlchemyAutomationReminderRepository,
)
from backend.infrastructure.automation.repositories.schedule_repository import (
    SQLAlchemyAutomationScheduleRepository,
)
from backend.services.automation.escalation_service import EscalationService
from backend.services.automation.domain.execution import ExecutionHandler, WorkType
from backend.services.automation.execution_service import (
    AutomationExecutionService,
    ExecutionFeatureFlags,
)
from backend.services.automation.notification_delivery_service import (
    NotificationDeliveryFeatureFlags,
    NotificationDeliveryService,
)
from backend.services.automation.observability import (
    AutomationHealthBuilder,
    AutomationMetrics,
    NotificationDeliveryHealthBuilder,
    NotificationHealthBuilder,
)
from backend.services.automation.recovery_service import (
    AutomationRecoveryService,
    RecoveryFeatureFlags,
)
from backend.services.automation.reminder_service import ReminderService

__all__ = ["AutomationComposition", "build_automation_composition"]


@dataclass(frozen=True, slots=True)
class AutomationComposition:
    """One wired S6/S8 + S3/S4 stack — services, observability, repositories.

    All members share the composition's ``AsyncSession``; services are
    stateless and safe to share across workers within one session lifetime.
    """

    execution_service: AutomationExecutionService
    recovery_service: AutomationRecoveryService
    reminder_service: ReminderService
    escalation_service: EscalationService
    notification_gateway: SQLAlchemyNotificationGateway
    metrics: AutomationMetrics
    health_builder: AutomationHealthBuilder
    notification_health_builder: NotificationHealthBuilder
    execution_repository: SQLAlchemyAutomationJobExecutionRepository
    dead_letter_repository: SQLAlchemyAutomationDeadLetterRepository
    schedule_repository: SQLAlchemyAutomationScheduleRepository
    reminder_repository: SQLAlchemyAutomationReminderRepository
    escalation_repository: SQLAlchemyAutomationEscalationRepository
    # B5 ND4 — the notification delivery runtime core (claim/ack/recover +
    # ND4 events over the same session). Optional: None keeps the composition
    # exactly as pre-ND4 (the delivery worker is simply not wired).
    notification_delivery_service: NotificationDeliveryService | None = None
    # B5 ND5 — the org-less delivery health observer (I28) over the same
    # repository; None when the delivery runtime is not wired.
    notification_delivery_health_builder: NotificationDeliveryHealthBuilder | None = None


def build_automation_composition(
    session: AsyncSession,
    *,
    execution_enabled: bool = False,
    claiming_enabled: bool = False,
    recovery_enabled: bool = False,
    notification_requests_enabled: bool = False,
    worker_id: str = "worker:automation",
    system_user_id: UUID | None = None,
    sla_scan_handler: ExecutionHandler | None = None,
    # ── B5 ND4 — notification delivery runtime wiring ──
    notification_delivery_enabled: bool = False,
    notification_delivery_claiming_enabled: bool = False,
    notification_delivery_recovery_enabled: bool = False,
    notification_delivery_provider_registry=None,
    notification_delivery_contact_reader=None,
    notification_delivery_membership_reader=None,
    notification_delivery_template_registry=None,
) -> AutomationComposition:
    """Composition-root factory: ``session`` → the S6/S8 + S3/S4 runtime stack.

    Args:
        session: the caller's ``AsyncSession`` (repositories/emitter/gateway/
            transaction share it; the caller owns commit/rollback).
        execution_enabled: ``automation.execution`` flag (plan §15).
        claiming_enabled: ``automation.claiming`` flag.
        recovery_enabled: ``automation.recovery`` flag — gates
            ``recover_expired_claims`` ONLY; the DLQ writer is gated upstream
            by ``automation.execution`` (a poison ack must never be swallowed).
        notification_requests_enabled: S7 flag (plan §15) — the production
            ``NotificationGateway`` refuses explicitly while OFF (no silent
            notification drop). Reminder/escalation sends REQUIRE it: the
            notification request is part of the send transaction.
        worker_id: the execution worker identity (claim receipts CAS on it).
        system_user_id: ``settings.SYSTEM_USER_ID`` — the gateway rejects it as
            a tenant recipient (I28 / ADR-054 §2.9); the S3/S4 services use it
            as the actor-rejection constant.
        sla_scan_handler: P6b — a fully-wired ``SLAOverdueScanHandler`` instance
            (``build_sla_overdue_scan_handler`` / ``build_sla_scan_schedule_stack``).
            When provided it is injected via ``handler_instances`` so the S6
            runtime dispatches ``sla_overdue_scan`` work to it; None (default)
            keeps the pre-P6b behavior (the work type resolves to the registry
            class, which fails with a visible dependency rejection until wired).
        notification_delivery_enabled: B5 ND4 — ``automation.notification-delivery``
            (ND1 §10): the delivery worker (claim+send) active. OFF = rows
            accumulate pending (as today). Requires claiming for any work.
        notification_delivery_claiming_enabled: ND4 — ``automation.notification-claiming``:
            the claim/attempt lifecycle (without this the worker does not take rows).
        notification_delivery_recovery_enabled: ND4 — ``automation.notification-recovery``:
            expired-claim recovery + re-claim.
        notification_delivery_provider_registry / contact_reader /
            membership_reader / template_registry: ND3/ND4 wiring seams — all
            OPTIONAL. Without a provider registry + contact reader the delivery
            service reports an explicit ``not_wired`` result and claims nothing
            (the production delivery gate G6/G7 stays open; a real provider
            plugs in by configuration, ND5+).

    The gateway is wired WITHOUT a membership reader (S7 D5, G0-B): recipient
    validation is representation-level (org always present, resolved user_id,
    SYSTEM_USER_ID rejection); membership backstop wiring lands with G6 (the
    ``automation.assignment-strategy`` membership switch) via the gateway's
    ``membership_reader`` parameter.
    """
    execution_repository = SQLAlchemyAutomationJobExecutionRepository(session)
    dead_letter_repository = SQLAlchemyAutomationDeadLetterRepository(session)
    schedule_repository = SQLAlchemyAutomationScheduleRepository(session)
    reminder_repository = SQLAlchemyAutomationReminderRepository(session)
    escalation_repository = SQLAlchemyAutomationEscalationRepository(session)
    transaction = SQLAlchemyTransaction(session)
    emitter = SQLAlchemyAutomationExecutionEventEmitter(session)
    reminder_emitter = SQLAlchemyAutomationReminderEventEmitter(session)
    escalation_emitter = SQLAlchemyAutomationEscalationEventEmitter(session)

    metrics = AutomationMetrics()
    audit_writer = StructlogAuditWriter(metrics=metrics)

    # S7 N1 — production notification-request writer (flush-only, same tx).
    # S7c: wired with the shared metrics instance so created/deduplicated/
    # failures counters fire (org-less names, plan §11.2).
    notification_gateway = SQLAlchemyNotificationGateway(
        session,
        system_user_id=system_user_id,
        enabled=notification_requests_enabled,
        metrics=metrics,
    )

    # S3/S4 — owner services with the production gateway + outbox emitters
    # (the handlers delegate here; NO test double in this composition).
    reminder_service = ReminderService(
        reminder_repository=reminder_repository,
        notification_gateway=notification_gateway,
        event_emitter=reminder_emitter,
        audit_writer=audit_writer,
        transaction=transaction,
        system_user_id=system_user_id,
    )
    escalation_service = EscalationService(
        escalation_repository=escalation_repository,
        notification_gateway=notification_gateway,
        event_emitter=escalation_emitter,
        audit_writer=audit_writer,
        transaction=transaction,
        system_user_id=system_user_id,
    )

    # S8 — sole writer of automation_dead_letters; implements the
    # DeadLetterWriter seam consumed by the execution service (same tx).
    recovery_service = AutomationRecoveryService(
        dead_letter_repository=dead_letter_repository,
        execution_repository=execution_repository,
        transaction=transaction,
        event_emitter=emitter,
        audit_writer=audit_writer,
        worker_id=f"{worker_id}:recovery",
        metrics=metrics,
        feature_flags=RecoveryFeatureFlags(recovery_enabled=recovery_enabled),
    )

    execution_service = AutomationExecutionService(
        execution_repository=execution_repository,
        transaction=transaction,
        event_emitter=emitter,
        audit_writer=audit_writer,
        worker_id=worker_id,
        # P6b: the production SLA scan handler instance (session-bound reader /
        # emitter / deal gateway) — S6 dispatches sla_overdue_scan work to it.
        handler_instances=(
            {WorkType.SLA_OVERDUE_SCAN: sla_scan_handler}
            if sla_scan_handler is not None
            else None
        ),
        # S8 seam: the REAL writer — poison acks and recovery exhaustion both
        # land in automation_dead_letters in the caller's transaction.
        dead_letter_writer=recovery_service,
        schedule_repository=schedule_repository,
        # S3/S4 owner services — the execution handlers delegate to them
        # (ReminderExecutionHandler / EscalationExecutionHandler).
        reminder_service=reminder_service,
        escalation_service=escalation_service,
        feature_flags=ExecutionFeatureFlags(
            execution_enabled=execution_enabled,
            claiming_enabled=claiming_enabled,
            recovery_enabled=recovery_enabled,
        ),
        metrics=metrics,
    )

    health_builder = AutomationHealthBuilder(
        execution_repository=execution_repository,
        dead_letter_repository=dead_letter_repository,
        claiming_enabled=claiming_enabled,
        execution_enabled=execution_enabled,
        recovery_enabled=recovery_enabled,
        metrics=metrics,
    )

    # S7c — notification-request health (org-less aggregates, I28): pending
    # count + oldest request age + the S7 feature flag; mirrors the gauges.
    notification_health_builder = NotificationHealthBuilder(
        notification_reader=SQLAlchemyNotificationRequestReader(session),
        requests_enabled=notification_requests_enabled,
        metrics=metrics,
    )

    # B5 ND4 — the notification delivery runtime core (ND2/ND3/ND4): claim →
    # resolve → provider send → ack over the same session, with the ND4
    # outbox emitter (notification.claimed/sent/retry_scheduled/
    # permanently_failed/cancelled — Transaction B). Flags are the
    # NOTIFICATION_DELIVERY_* settings (ND1 §10); the provider registry /
    # contact reader stay OPTIONAL: without them ``execute_due_notifications``
    # reports an explicit ``not_wired`` result (the production delivery gate
    # G6/G7 stays open — a real provider plugs in by configuration, ND5+).
    # ND5: the repository + service share the composition's metrics (org-less
    # counters/durations, ND1 §9.3) and the delivery health builder mirrors
    # its gauges into the same instance (freeze R6 alert source).
    notification_delivery_repository = SQLAlchemyNotificationDeliveryRepository(
        session, metrics=metrics
    )
    notification_delivery_service = NotificationDeliveryService(
        repository=notification_delivery_repository,
        worker_id=f"{worker_id}:notification-delivery",
        feature_flags=NotificationDeliveryFeatureFlags(
            delivery_enabled=notification_delivery_enabled,
            claiming_enabled=notification_delivery_claiming_enabled,
            recovery_enabled=notification_delivery_recovery_enabled,
        ),
        provider_registry=notification_delivery_provider_registry,
        contact_reader=notification_delivery_contact_reader,
        membership_reader=notification_delivery_membership_reader,
        template_registry=notification_delivery_template_registry,
        system_user_id=system_user_id,
        event_emitter=SQLAlchemyNotificationDeliveryEventEmitter(session),
        metrics=metrics,
    )
    notification_delivery_health_builder = NotificationDeliveryHealthBuilder(
        repository=notification_delivery_repository,
        delivery_enabled=notification_delivery_enabled,
        provider_registry=notification_delivery_provider_registry,
        metrics=metrics,
    )

    return AutomationComposition(
        execution_service=execution_service,
        recovery_service=recovery_service,
        reminder_service=reminder_service,
        escalation_service=escalation_service,
        notification_gateway=notification_gateway,
        metrics=metrics,
        health_builder=health_builder,
        notification_health_builder=notification_health_builder,
        execution_repository=execution_repository,
        dead_letter_repository=dead_letter_repository,
        schedule_repository=schedule_repository,
        reminder_repository=reminder_repository,
        escalation_repository=escalation_repository,
        notification_delivery_service=notification_delivery_service,
        notification_delivery_health_builder=notification_delivery_health_builder,
    )
