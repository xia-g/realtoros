"""Automation composition root (S6 part 3) — session → S6/S8 stack wiring.

Pure factory (no global singleton, no circular imports — same convention as
``backend/infrastructure/organization/__init__.py`` ``build_membership_read_ports``).
One ``build_automation_composition(session)`` call wires the runtime execution
stack over a session:

- ``AutomationRecoveryService`` — the REAL ``DeadLetterWriter`` (S8): poison
  acks and recovery exhaustion land in ``automation_dead_letters`` (R2, ID7),
  and it implements the expired-claim recovery batch primitive (plan §7.3).
- ``AutomationExecutionService`` — claim → run → ack lifecycle with the
  recovery service as its dead-letter writer and ``AutomationMetrics`` hooks.
- ``AutomationMetrics`` + ``AutomationHealthBuilder`` — observability
  (plan §17.2/§17.3, org-less aggregates, I28).
- ``StructlogAuditWriter`` — the production audit sink (structlog pipeline).

Feature flags default OFF (plan §15, env ``AUTOMATION_*`` in config.py):
``execution_enabled`` (automation.execution), ``claiming_enabled``
(automation.claiming), ``recovery_enabled`` (automation.recovery). The
composition does NOT start the scheduler, register consumers, or touch the
feature-flag environment — it only wires what the caller asks for.

The wiring is session-bound: repositories/emitter/transaction share the
caller's ``AsyncSession``; the caller owns the transaction boundary (the
FastAPI ``get_session`` convention commits). The services are stateless aside
from injected dependencies, so one composition instance serves any number of
workers; the recovery service's ``worker_id`` is derived from the execution
worker id so crash-trails are attributable.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from backend.infrastructure.automation.adapters import (
    SQLAlchemyAutomationExecutionEventEmitter,
    SQLAlchemyTransaction,
    StructlogAuditWriter,
)
from backend.infrastructure.automation.repositories.dead_letter_repository import (
    SQLAlchemyAutomationDeadLetterRepository,
)
from backend.infrastructure.automation.repositories.job_execution_repository import (
    SQLAlchemyAutomationJobExecutionRepository,
)
from backend.infrastructure.automation.repositories.schedule_repository import (
    SQLAlchemyAutomationScheduleRepository,
)
from backend.services.automation.execution_service import (
    AutomationExecutionService,
    ExecutionFeatureFlags,
)
from backend.services.automation.observability import (
    AutomationHealthBuilder,
    AutomationMetrics,
)
from backend.services.automation.recovery_service import (
    AutomationRecoveryService,
    RecoveryFeatureFlags,
)

__all__ = ["AutomationComposition", "build_automation_composition"]


@dataclass(frozen=True, slots=True)
class AutomationComposition:
    """One wired S6/S8 stack — services, observability, and their repositories.

    All members share the composition's ``AsyncSession``; services are
    stateless and safe to share across workers within one session lifetime.
    """

    execution_service: AutomationExecutionService
    recovery_service: AutomationRecoveryService
    metrics: AutomationMetrics
    health_builder: AutomationHealthBuilder
    execution_repository: SQLAlchemyAutomationJobExecutionRepository
    dead_letter_repository: SQLAlchemyAutomationDeadLetterRepository
    schedule_repository: SQLAlchemyAutomationScheduleRepository


def build_automation_composition(
    session: AsyncSession,
    *,
    execution_enabled: bool = False,
    claiming_enabled: bool = False,
    recovery_enabled: bool = False,
    worker_id: str = "worker:automation",
) -> AutomationComposition:
    """Composition-root factory: ``session`` → the S6/S8 execution stack.

    Args:
        session: the caller's ``AsyncSession`` (repositories/emitter/transaction
            share it; the caller owns commit/rollback).
        execution_enabled: ``automation.execution`` flag (plan §15).
        claiming_enabled: ``automation.claiming`` flag.
        recovery_enabled: ``automation.recovery`` flag — gates
            ``recover_expired_claims`` ONLY; the DLQ writer is gated upstream
            by ``automation.execution`` (a poison ack must never be swallowed).
        worker_id: the execution worker identity (claim receipts CAS on it).
    """
    execution_repository = SQLAlchemyAutomationJobExecutionRepository(session)
    dead_letter_repository = SQLAlchemyAutomationDeadLetterRepository(session)
    schedule_repository = SQLAlchemyAutomationScheduleRepository(session)
    transaction = SQLAlchemyTransaction(session)
    emitter = SQLAlchemyAutomationExecutionEventEmitter(session)

    metrics = AutomationMetrics()
    audit_writer = StructlogAuditWriter(metrics=metrics)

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
        # S8 seam: the REAL writer — poison acks + recovery exhaustion both
        # land in automation_dead_letters in the caller's transaction.
        dead_letter_writer=recovery_service,
        schedule_repository=schedule_repository,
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

    return AutomationComposition(
        execution_service=execution_service,
        recovery_service=recovery_service,
        metrics=metrics,
        health_builder=health_builder,
        execution_repository=execution_repository,
        dead_letter_repository=dead_letter_repository,
        schedule_repository=schedule_repository,
    )
