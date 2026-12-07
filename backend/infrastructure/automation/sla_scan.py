"""SLA overdue scan — production SQLAlchemy reader + SLAService breach emitter (P6a).

Implements the ``SLAOverdueCandidateReader`` / ``SLABreachEmitter`` ports
(``services/automation/sla/scan.py``) over one ``AsyncSession``:

- ``SQLAlchemySLAOverdueCandidateReader`` — READ-ONLY keyset query over the
  canonical ``deal_slas`` table (owner: SLAService, I24). Never writes.
  Two INDEPENDENT filters, on different tables, both required:
  1. SLA row (``app.deal_slas ds``):
     ``ds.status IN (pending, active, warning)`` — the breach-eligible open
     statuses;
  2. canonical deal (``app.deals d``): ``d.deleted_at IS NULL`` and
     ``d.deal_stage NOT IN (COMPLETED, CANCELLED, ARCHIVED)`` — same closed-deal
     semantic as the legacy ``sla-overdue-checker``;
  3. tenant usability (``public.tenants t``): ``t.status = 'ACTIVE'`` — P0-C2
     (Owner decision W-2): a SUSPENDED/ARCHIVED/ONBOARDING tenant emits no new
     ``sla.breached`` events, so its outbox backlog stays untouched.
  Plus the DATE deadline strictly before the scan's UTC date (I19) and
  deterministic ``(due_date, sla_id)`` ordering with a portable keyset cursor.
  Malformed rows (unparseable ids) are ISOLATED: skipped + counted, never fail
  the scan.
- ``SLAServiceBreachEmitter`` — delegates the canonical breach transition to
  SLAService (the deal_slas owner): fresh reads (``populate_existing``),
  ``SLAService.emit_breach`` (status-guarded CAS + ``sla.breached`` outbox
  insert), then COMMITS — one durable transaction per SLA, so a mid-scan
  failure never loses already-emitted breaches and the idempotent retry
  re-scans safely (status guard skips the rest).

``build_sla_overdue_scan_handler`` is the production wiring helper for P6b
(scheduler wiring): session → fully-wired ``SLAOverdueScanHandler``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Callable
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.domains.deal.models import CLOSED_DEAL_STAGES
from backend.services.automation.execution_service import AutomationExecutionService
from backend.services.automation.observability import AutomationMetrics
from backend.services.automation.ports import Clock
from backend.services.automation.sla.scan import (
    SLAScanCandidate,
    SLAScanCursor,
    SLAScanPage,
    SLAOverdueScanHandler,
)
from backend.services.automation.system_schedules import (
    BootstrapCallable,
    SlaOverdueScanDispatcher,
    SlaScanBootstrapResult,
    SlaScanRuntimeFlags,
    SlaScanScheduleState,
    VerifyCallable,
    bootstrap_sla_scan_schedule,
    verify_sla_scan_schedule,
)

#: Closed-deal stages excluded from the scan — owned by the deal domain so the
#: dashboard cannot drift from it.
_CLOSED_DEAL_STAGES = CLOSED_DEAL_STAGES
#: Open SLA statuses eligible for breach detection.
_OPEN_SLA_STATUSES = ("pending", "active", "warning")

_OPEN_SLA_STATUS_PLACEHOLDERS = ", ".join(f":s{i}" for i in range(len(_OPEN_SLA_STATUSES)))
_CLOSED_DEAL_STATUS_PLACEHOLDERS = ", ".join(
    f":d{i}" for i in range(len(_CLOSED_DEAL_STAGES))
)


class SQLAlchemySLAOverdueCandidateReader:
    """Read-only bounded candidate query over ``deal_slas`` (I19/I24).

    Pure SELECT — the scan never writes; the canonical transition belongs to
    SLAService. Deterministic keyset pagination on ``(due_date, sla_id)``.
    """

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def find_overdue_candidates(
        self,
        *,
        before: date,
        limit: int,
        cursor: SLAScanCursor | None = None,
    ) -> SLAScanPage:
        params: dict = {
            "before": before,
            "limit": limit,
            "c_date": cursor.due_date if cursor else None,
            "c_id": cursor.sla_id if cursor else None,
            **{f"s{i}": s for i, s in enumerate(_OPEN_SLA_STATUSES)},
            **{f"d{i}": s for i, s in enumerate(_CLOSED_DEAL_STAGES)},
        }
        result = await self._session.execute(
            text(
                f"""
                SELECT ds.id, ds.deal_id, ds.stage_key, ds.sla_type,
                       ds.due_date, ds.status, ds.progress
                FROM app.deal_slas ds
                JOIN app.deals d ON d.deal_id = ds.deal_id AND d.deleted_at IS NULL
                JOIN public.tenants t ON t.tenant_id = ds.tenant_id
                WHERE ds.status IN ({_OPEN_SLA_STATUS_PLACEHOLDERS})
                  AND t.status = 'ACTIVE'
                  AND ds.due_date < CAST(:before AS date)
                  AND d.deal_stage NOT IN ({_CLOSED_DEAL_STATUS_PLACEHOLDERS})
                  AND (
                        CAST(:c_date AS date) IS NULL
                        OR ds.due_date > CAST(:c_date AS date)
                        OR (ds.due_date = CAST(:c_date AS date) AND ds.id > CAST(:c_id AS uuid))
                      )
                ORDER BY ds.due_date ASC, ds.id ASC
                LIMIT :limit
                """
            ),
            params,
        )
        rows = result.fetchall()

        candidates: list[SLAScanCandidate] = []
        malformed = 0
        for row in rows:
            try:
                candidates.append(
                    SLAScanCandidate(
                        sla_id=UUID(str(row[0])),
                        deal_id=UUID(str(row[1])),
                        stage_key=str(row[2]),
                        sla_type=str(row[3] or "stage"),
                        due_date=date.fromisoformat(str(row[4])),
                        status=str(row[5]),
                        progress=float(row[6]) if row[6] is not None else None,
                    )
                )
            except (ValueError, TypeError, AttributeError):
                # Isolated: one malformed row never fails the scan.
                malformed += 1

        next_cursor: SLAScanCursor | None = None
        if len(candidates) == limit and candidates:
            last = candidates[-1]
            next_cursor = SLAScanCursor(due_date=last.due_date, sla_id=last.sla_id)
        return SLAScanPage(
            candidates=tuple(candidates),
            next_cursor=next_cursor,
            malformed_skipped=malformed,
        )


class SLAServiceBreachEmitter:
    """Canonical breach emission — delegates to SLAService (the owner, I19/I24).

    One durable transaction per SLA: fresh canonical reads
    (``populate_existing`` — no stale identity-map rows), the status-guarded
    CAS transition + ``sla.breached`` outbox insert inside SLAService, then
    COMMIT. Returns True only when the breach event was emitted (first
    transition); False for missing canonical rows / already-breached /
    completed / concurrent CAS miss.
    """

    def __init__(self, session: AsyncSession, sla_service_factory: Callable | None = None) -> None:
        self._session = session
        self._sla_factory = sla_service_factory or _build_sla_service

    async def emit_breach(
        self,
        candidate: SLAScanCandidate,
        *,
        occurrence_key,
    ) -> bool:
        from backend.models.deal import Deal
        from backend.models.deal_sla import DealSLA

        deal = await self._session.get(Deal, candidate.deal_id, populate_existing=True)
        if deal is None:
            return False
        sla = await self._session.get(DealSLA, candidate.sla_id, populate_existing=True)
        if sla is None:
            return False

        service = self._sla_factory(self._session)
        emitted = await service.emit_breach(
            deal, sla, occurrence_key=occurrence_key.value
        )
        # Per-SLA transaction: the breach occurrence is durable on its own;
        # a mid-scan failure never loses already-emitted breaches and the
        # idempotent retry (status guard) skips the rest.
        await self._session.commit()
        return emitted


def _build_sla_service(session: AsyncSession):
    """Construct the canonical SLAService over the caller's session (lazy)."""
    from backend.services.playbook_repository import PlaybookRepository
    from backend.services.sla_repository import SLARepository
    from backend.services.sla_service import SLAService

    return SLAService(session, PlaybookRepository(session), SLARepository(session))


def build_sla_overdue_scan_handler(
    session: AsyncSession,
    *,
    audit_writer=None,
    batch_size: int = 500,
    max_batches: int = 10,
) -> SLAOverdueScanHandler:
    """Production wiring: session → fully-wired ``SLAOverdueScanHandler``.

    Lazy infrastructure imports (house pattern, ``build_sla_breach_b5_adapter``
    convention). P6b injects the result via ``handler_instances`` so the S6
    runtime dispatches ``sla_overdue_scan`` work to it.
    """
    from backend.infrastructure.automation.adapters import (
        SQLAlchemyDealGateway,
        StructlogAuditWriter,
    )

    writer = audit_writer or StructlogAuditWriter()
    return SLAOverdueScanHandler(
        candidate_reader=SQLAlchemySLAOverdueCandidateReader(session),
        breach_emitter=SLAServiceBreachEmitter(session),
        deal_gateway=SQLAlchemyDealGateway(session),
        audit_writer=writer,
        batch_size=batch_size,
        max_batches=max_batches,
    )


@dataclass(frozen=True, slots=True)
class SlaScanScheduleStack:
    """P6b production wiring — ONE call wires the system SLA scan schedule stack.

    - ``handler`` — fully-wired ``SLAOverdueScanHandler``: inject via
      ``handler_instances`` (``build_automation_composition(..., sla_scan_handler=…)``)
      so the S6 runtime dispatches ``sla_overdue_scan`` work to it.
    - ``dispatcher`` — the ``SCHEDULE_HANDLER_REGISTRY`` callback (allowlisted
      handler name ``sla_overdue_scan``): wire with ``wire_sla_scan_dispatch``
      or pass as the reconciler's ``handler_registry`` entry.
    - ``verify`` — read-only view of the ONE canonical ``automation_schedules``
      row: run at startup so a missing or mismatched row is reported without the
      runtime writing to a system table it does not own.
    - ``bootstrap`` — async callable reconciling the row (create / CAS
      activate): the admin-executor path
      (``python -m backend.scripts.apply_sla_scan_schedule``), never the runtime.
    """

    handler: SLAOverdueScanHandler
    dispatcher: SlaOverdueScanDispatcher
    bootstrap: BootstrapCallable
    verify: VerifyCallable


def build_sla_scan_schedule_stack(
    session: AsyncSession,
    *,
    execution_service: AutomationExecutionService,
    flags: SlaScanRuntimeFlags,
    clock: Clock | None = None,
    metrics: AutomationMetrics | None = None,
) -> SlaScanScheduleStack:
    """Session + execution service → the full P6b SLA scan schedule stack.

    Lazy infrastructure imports (house pattern, ``build_sla_breach_b5_adapter``
    convention). The caller owns runtime wiring: handler → ``handler_instances``,
    dispatcher → ``SCHEDULE_HANDLER_REGISTRY`` (or the reconciler's
    ``handler_registry``), bootstrap → startup lifespan (idempotent).
    """
    from backend.infrastructure.automation.repositories.schedule_repository import (
        SQLAlchemyAutomationScheduleRepository,
    )

    repository = SQLAlchemyAutomationScheduleRepository(session)
    handler = build_sla_overdue_scan_handler(session)
    dispatcher = SlaOverdueScanDispatcher(
        execution_service=execution_service,
        clock=clock,
        metrics=metrics,
        schedule_repository=repository,
    )

    async def _bootstrap() -> SlaScanBootstrapResult:
        return await bootstrap_sla_scan_schedule(repository, flags=flags, clock=clock)

    async def _verify() -> SlaScanScheduleState:
        return await verify_sla_scan_schedule(repository, flags=flags)

    return SlaScanScheduleStack(
        handler=handler,
        dispatcher=dispatcher,
        bootstrap=_bootstrap,
        verify=_verify,
    )
