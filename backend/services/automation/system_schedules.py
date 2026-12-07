"""P6b — system SLA overdue scan schedule: canonical row, registry callback, bootstrap.

One system-wide (O6) schedule in ``automation_schedules`` drives the backup
SLA breach scan through the S5/S6 runtime — the R5 remediation trigger. Three
pieces, one module (all stdlib + automation ports only):

1. **``SlaOverdueScanDispatcher``** — the ``SCHEDULE_HANDLER_REGISTRY``
   callback under the allowlisted handler name ``sla_overdue_scan``. On a
   schedule fire it ONLY persists ONE durable ``sla_overdue_scan`` execution
   occurrence through the S6 execution service (``create_attempt``, idempotent
   on UNIQUE(job_key, attempt), ID2) — it NEVER claims or executes inline and
   NEVER scans (callbacks are short; business logic is out of scope, S5c).
   The bounded, leader-gated ``ExecutionDispatchLoop`` owns claiming and the
   ``SLAOverdueScanHandler`` (P6a) owns the scan itself.

   Occurrence key follows the frozen plan §8 convention (``dispatch.py``):
   ``schedule:{schedule_key}:{scheduled_for}`` with the timestamp in compact
   UTC form — same inputs → same key in every process, so duplicate callbacks
   for the same occurrence collapse onto one durable execution (ID2 backstop)
   and a restart re-firing the same anchor is a no-op. After the occurrence
   is durable, the dispatcher ALSO advances the persisted anchor (M8
   recompute, plan §9 — ``advance_schedule_anchor``): the next fire is a NEW
   occurrence key instead of collapsing onto this window, and missed ticks
   are never replayed (``max(persisted, now) + interval``) — the scan reads
   canonical state, so nothing overdue is ever missed.

2. **Dependency matrix (plan §15)** — ``SlaScanRuntimeFlags`` +
   ``evaluate_sla_scan_dependencies``. The scan is NOT a standalone feature:
   it only produces durable work when the whole S5/S6 runtime is on
   (scheduler + leader election + reconciliation + S6 claiming + S6 execution
   + S8 recovery + the scan flag itself). Partial enablement is impossible:
   the bootstrap refuses to activate the canonical row until the matrix is
   satisfied (no silent "scan enabled but nothing ever fires" state). The S8a
   ``sla_breach`` B5 consumer flag (``automation_consumer_sla_breach_enabled``)
   is a DOCUMENTED requirement for the full B5 breach loop (scan → B5
   ESCALATION); with it OFF the scan still runs and the legacy consumer path
   delivers the emitted ``sla.breached`` events — never a silent drop.

3. **``bootstrap_sla_scan_schedule``** — idempotent reconciliation of the ONE
   canonical row (``schedule_key`` UNIQUE — never a duplicate row). The row is
   ACTIVE only when the scan flag is on AND the dependency matrix is
   satisfied; otherwise it is created/deactivated INACTIVE, which the S5b
   reconciler never schedules. ``next_run_at`` is written ONLY on row
   creation (``= now`` → the first reconcile fires an immediate backlog
   catch-up scan, plan §9 scan-based recompute semantics); after that the
   anchor is owned by the fire-time tick — the dispatcher advances it per
   interval window (M8, ``advance_schedule_anchor``), never the bootstrap.

Cadence: INTERVAL 900 s (15 min) — the legacy ``sla-overdue-checker`` cron
intent (``main.py`` B5 Phase 1 registration), NOT an invented aggressive
cadence. Max detection delay ≈ cadence + dispatch interval; the scan is
bounded (batch 500, max 10 batches per execution, plan §7.3) and the backlog
stays for the next scan execution (per-SLA status CAS makes re-scans
idempotent). Full operational parameters are documented in
``docs/epics/program-b/b5-business-automation/p6b-sla-scan-schedule.md``.

Logging rule (S6 regression guard): every log call uses ONLY ``%s`` message
args — never arbitrary keyword arguments.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime

from backend.services.automation.dispatch import advance_schedule_anchor, occurrence_job_key
from backend.services.automation.domain.execution import ExecutionWork, WorkType
from backend.services.automation.domain.primitives import IdempotencyKey
from backend.services.automation.errors import ConcurrencyConflict
from backend.services.automation.execution_service import AutomationExecutionService
from backend.services.automation.observability import AutomationMetrics
from backend.services.automation.ports import Clock, UTCClock
from backend.services.automation.reconciliation import (
    SCHEDULE_HANDLER_REGISTRY,
    ScheduleFireRequest,
)
from backend.services.automation.repositories import (
    AutomationScheduleRepository,
    ScheduleRecord,
)

logger = logging.getLogger("automation.scheduler")

# ---------------------------------------------------------------------------
# Canonical system schedule definition (O6 — system-wide, NO organization_id)
# ---------------------------------------------------------------------------

#: Canonical ``automation_schedules.schedule_key`` — stable, UNIQUE, referenced
#: by the bootstrap, the dispatcher and the S5b reconciler job id.
SLA_SCAN_SCHEDULE_KEY = "sla_overdue_scan"
#: Allowlisted schedule_type (DB CHECK: CRON/INTERVAL/ONCE).
SLA_SCAN_SCHEDULE_TYPE = "INTERVAL"
#: 15 min — the legacy ``sla-overdue-checker`` cron intent (main.py B5 Phase 1),
#: the smallest operationally reasonable existing cadence. NOT invented.
SLA_SCAN_INTERVAL_SECONDS = 900
#: ``automation_schedules.handler`` — the SCHEDULE_HANDLER_REGISTRY allowlist
#: name for this schedule (wired by ``wire_sla_scan_dispatch``).
SLA_SCAN_SCHEDULE_HANDLER = "sla_overdue_scan"
#: Scan bounding (plan §7.3 — same defaults as SLAOverdueScanHandler).
SLA_SCAN_BATCH_SIZE = 500
SLA_SCAN_MAX_BATCHES = 10

#: Hard dependency (attr, env-var) pairs of the plan §15 matrix — every one
#: must be ON for the scan schedule to activate (no partial enablement).
_HARD_DEPS: tuple[tuple[str, str], ...] = (
    ("scheduler_enabled", "AUTOMATION_SCHEDULER_ENABLED"),
    ("leader_election_enabled", "AUTOMATION_SCHEDULER_LEADER_ELECTION_ENABLED"),
    ("reconciliation_enabled", "AUTOMATION_SCHEDULER_RECONCILIATION_ENABLED"),
    ("claiming_enabled", "AUTOMATION_CLAIMING_ENABLED"),
    ("execution_enabled", "AUTOMATION_EXECUTION_ENABLED"),
    ("recovery_enabled", "AUTOMATION_RECOVERY_ENABLED"),
    ("sla_scan_enabled", "AUTOMATION_SLA_SCAN_ENABLED"),
)


# ---------------------------------------------------------------------------
# Dependency matrix (plan §15)
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SlaScanRuntimeFlags:
    """Every setting gating the system SLA scan schedule (plan §15 matrix).

    Attribute names match the plan §15 flag names; the env vars are the
    ``AUTOMATION_*`` settings in config.py:

    - ``scheduler_enabled``           — AUTOMATION_SCHEDULER_ENABLED
    - ``leader_election_enabled``     — AUTOMATION_SCHEDULER_LEADER_ELECTION_ENABLED
    - ``reconciliation_enabled``      — AUTOMATION_SCHEDULER_RECONCILIATION_ENABLED
    - ``claiming_enabled``            — AUTOMATION_CLAIMING_ENABLED (S6)
    - ``execution_enabled``           — AUTOMATION_EXECUTION_ENABLED (S6)
    - ``recovery_enabled``            — AUTOMATION_RECOVERY_ENABLED (S8)
    - ``sla_scan_enabled``            — AUTOMATION_SLA_SCAN_ENABLED (P6b)
    - ``sla_breach_consumer_enabled`` — AUTOMATION_CONSUMER_SLA_BREACH_ENABLED
      (S8a) — documented requirement for the full B5 breach loop; see
      ``SlaScanDependencyMatrix.full_b5_loop``.
    """

    scheduler_enabled: bool
    leader_election_enabled: bool
    reconciliation_enabled: bool
    claiming_enabled: bool
    execution_enabled: bool
    recovery_enabled: bool
    sla_scan_enabled: bool
    sla_breach_consumer_enabled: bool = False


@dataclass(frozen=True, slots=True)
class SlaScanDependencyMatrix:
    """Evaluated plan §15 dependency matrix for the system SLA scan schedule.

    - ``ok`` — False when ANY hard dependency is missing. The bootstrap only
      activates the canonical row when ``ok`` is True: partial enablement
      (scan flag on without the S5/S6 runtime) never silently "starts" a scan
      that cannot run.
    - ``missing`` — the env-var names of the unsatisfied hard dependencies, so
      an operator sees exactly what to enable.
    - ``full_b5_loop`` — False when the S8a ``sla_breach`` B5 consumer flag is
      OFF: the scan still runs and its ``sla.breached`` events are still
      delivered (the legacy consumer path), but the B5 runtime loop (scan →
      B5 ESCALATION task → B5 notification) is not complete. Declared
      explicitly per P6b — never a silent breach drop.
    """

    ok: bool
    missing: tuple[str, ...]
    full_b5_loop: bool


def evaluate_sla_scan_dependencies(flags: SlaScanRuntimeFlags) -> SlaScanDependencyMatrix:
    """Evaluate the hard dependency matrix (plan §15) + the B5-loop requirement."""
    missing = tuple(env for attr, env in _HARD_DEPS if not getattr(flags, attr))
    return SlaScanDependencyMatrix(
        ok=not missing,
        missing=missing,
        full_b5_loop=flags.sla_breach_consumer_enabled,
    )


# ---------------------------------------------------------------------------
# Registry callback — schedule fire → ONE durable scan occurrence
# ---------------------------------------------------------------------------


class SlaOverdueScanDispatcher:
    """Allowlist callback: SLA scan schedule fire → one durable scan occurrence.

    Mirrors ``ScheduleFireDispatcher`` (dispatch.py) EXACTLY — short by design:
    persist the durable occurrence (idempotent ``create_attempt``), never claim
    or execute inline, no business logic in the callback. The ONLY difference
    is the persisted work type: ``sla_overdue_scan`` instead of ``schedule_fire``,
    so the S6 dispatch loop runs the ``SLAOverdueScanHandler`` (P6a) — NOT the
    scheduler-heartbeat handler. After the occurrence is durable, the persisted
    anchor is advanced (M8 recompute — ``advance_schedule_anchor``) so the next
    fire is a NEW occurrence key instead of collapsing onto this window.
    """

    def __init__(
        self,
        *,
        execution_service: AutomationExecutionService,
        clock: Clock | None = None,
        metrics: AutomationMetrics | None = None,
        schedule_repository: AutomationScheduleRepository | None = None,
    ) -> None:
        self._execution = execution_service
        self._clock = clock or UTCClock()
        self._metrics = metrics
        self._schedule_repository = schedule_repository

    async def dispatch(self, request: ScheduleFireRequest) -> None:
        """Persist ONE durable ``sla_overdue_scan`` occurrence for the fire.

        Idempotent: a duplicate callback (same schedule + same anchor) resolves
        to the existing attempt row — never a second insert (ID2). System-wide
        (O6): ``organization_id`` is None. After the occurrence is durable the
        persisted anchor is advanced (M8 recompute, plan §9) so the next fire
        is a NEW occurrence — see ``advance_schedule_anchor``.
        """
        occurrence = (
            request.next_run_at if request.next_run_at is not None else self._clock.now()
        )
        job_key = IdempotencyKey(occurrence_job_key(request.schedule_key, occurrence))
        work = ExecutionWork(
            work_type=WorkType.SLA_OVERDUE_SCAN,
            work_id=request.schedule_key,
            organization_id=None,  # O6: system-wide schedules carry no org
            scheduled_for=occurrence,
            idempotency_key=job_key,
        )
        await self._execution.create_attempt(work)
        # M8 anchor advance (plan §9): once the occurrence is durably persisted,
        # move the persisted anchor to the next interval window — the next fire
        # becomes a NEW occurrence instead of collapsing onto this one.
        # Best-effort and idempotent (CAS + conflict-swallow).
        if self._schedule_repository is not None:
            await advance_schedule_anchor(
                self._schedule_repository,
                schedule_key=request.schedule_key,
                now=self._clock.now(),
            )
        if self._metrics is not None:
            self._metrics.increment("sla_scan_occurrences_persisted_total")
        logger.info(
            "sla_scan_occurrence_persisted schedule_key=%s schedule_type=%s job_key=%s",
            request.schedule_key,
            request.schedule_type,
            job_key.value,
        )


def wire_sla_scan_dispatch(dispatcher: SlaOverdueScanDispatcher) -> None:
    """Register the SLA scan callback under the allowlisted handler name.

    MUST run before the ``ScheduleReconciler`` is constructed (the reconciler
    snapshots the registry at construction), or pass ``handler_registry`` to
    the reconciler explicitly. Until this runs, schedules naming
    ``sla_overdue_scan`` are REJECTED by reconciliation — the safe default.
    """
    SCHEDULE_HANDLER_REGISTRY[SLA_SCAN_SCHEDULE_HANDLER] = dispatcher.dispatch


# ---------------------------------------------------------------------------
# Idempotent canonical-row bootstrap
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SlaScanBootstrapResult:
    """One idempotent bootstrap pass over the canonical SLA scan schedule row."""

    schedule_key: str = SLA_SCAN_SCHEDULE_KEY
    created: bool = False  # row did not exist → inserted
    activated: bool = False  # existed inactive → CAS to active
    deactivated: bool = False  # existed active → CAS to inactive
    unchanged: bool = False  # exists and already matches the desired state
    blocked: bool = False  # scan flag ON but dependency matrix not satisfied
    missing_dependencies: tuple[str, ...] = ()
    is_active: bool = False  # final persisted state (reconciler only schedules ACTIVE)


async def bootstrap_sla_scan_schedule(
    repository: AutomationScheduleRepository,
    *,
    flags: SlaScanRuntimeFlags,
    clock: Clock | None = None,
) -> SlaScanBootstrapResult:
    """Idempotently reconcile the ONE canonical SLA scan schedule row (P6b).

    Rules:
    - NEVER duplicates the row: lookup-first on the UNIQUE ``schedule_key``
      (get_by_key → create | set_active | no-op).
    - ACTIVE only when the scan flag is ON AND the full dependency matrix is
      satisfied — partial enablement is impossible; otherwise the row is
      INACTIVE (created inactive or CAS-deactivated), and the S5b reconciler
      never schedules an inactive row (no scan fires, no legacy mechanism is
      revived).
    - ``next_run_at`` is written ONLY on creation (``= now`` → the first
      reconcile anchors the local job immediately and fires a backlog
      catch-up scan, plan §9 recompute semantics). Existing rows are never
      touched — the S5 tick owns the anchor (S5d scope).
    - A lost ``set_active`` CAS race (another process bootstrapped
      concurrently) is swallowed: the row converges on the next pass.
    """
    now = clock.now() if clock is not None else UTCClock().now()
    matrix = evaluate_sla_scan_dependencies(flags)
    desired_active = flags.sla_scan_enabled and matrix.ok
    blocked = flags.sla_scan_enabled and not matrix.ok

    existing = await repository.get_by_key(SLA_SCAN_SCHEDULE_KEY)
    if existing is None:
        await repository.create(
            ScheduleRecord(
                schedule_key=SLA_SCAN_SCHEDULE_KEY,
                schedule_type=SLA_SCAN_SCHEDULE_TYPE,
                interval_seconds=SLA_SCAN_INTERVAL_SECONDS,
                handler=SLA_SCAN_SCHEDULE_HANDLER,
                next_run_at=now,
                is_active=desired_active,
            )
        )
        result = SlaScanBootstrapResult(
            created=True,
            blocked=blocked,
            missing_dependencies=matrix.missing,
            is_active=desired_active,
        )
    elif existing.is_active != desired_active:
        try:
            await repository.set_active(
                SLA_SCAN_SCHEDULE_KEY,
                expected=existing.is_active,
                is_active=desired_active,
            )
        except ConcurrencyConflict:
            # Concurrent bootstrap won the CAS — the row converges next pass.
            return SlaScanBootstrapResult(
                unchanged=True,
                blocked=blocked,
                missing_dependencies=matrix.missing,
                is_active=existing.is_active,
            )
        result = SlaScanBootstrapResult(
            activated=desired_active and not existing.is_active,
            deactivated=not desired_active and existing.is_active,
            blocked=blocked,
            missing_dependencies=matrix.missing,
            is_active=desired_active,
        )
    else:
        result = SlaScanBootstrapResult(
            unchanged=True,
            blocked=blocked,
            missing_dependencies=matrix.missing,
            is_active=existing.is_active,
        )

    logger.info(
        "sla_scan_schedule_bootstrapped created=%s activated=%s deactivated=%s "
        "unchanged=%s blocked=%s is_active=%s missing=%s",
        result.created,
        result.activated,
        result.deactivated,
        result.unchanged,
        result.blocked,
        result.is_active,
        ",".join(result.missing_dependencies) or "-",
    )
    return result


#: Re-exported for infra wiring helpers (``Callable[[], Awaitable[...]]``).
BootstrapCallable = Callable[[], Awaitable[SlaScanBootstrapResult]]


@dataclass(frozen=True, slots=True)
class SlaScanScheduleState:
    """Read-only view of the canonical SLA scan row (runtime role, no writes).

    ``automation.automation_schedules`` is a system table maintained by the
    admin-executor, not by the runtime role. The runtime path only reads the
    row and reports whether an administrative pass is still owed.
    """

    schedule_key: str = SLA_SCAN_SCHEDULE_KEY
    exists: bool = False
    is_active: bool = False
    desired_active: bool = False
    blocked: bool = False
    missing_dependencies: tuple[str, ...] = ()

    @property
    def admin_action_required(self) -> bool:
        """True when the admin-executor must create or re-activate the row."""
        return not self.exists or self.is_active != self.desired_active


async def verify_sla_scan_schedule(
    repository: AutomationScheduleRepository,
    *,
    flags: SlaScanRuntimeFlags,
) -> SlaScanScheduleState:
    """Read the canonical row and compare it with the desired state (no writes).

    The startup lifespan runs this under the runtime role: USAGE on schema
    ``automation`` and SELECT on ``automation.automation_schedules`` are the
    whole grant. Creating or flipping the row is the admin-executor's job
    (``python -m backend.scripts.apply_sla_scan_schedule``).
    """
    matrix = evaluate_sla_scan_dependencies(flags)
    desired_active = flags.sla_scan_enabled and matrix.ok
    blocked = flags.sla_scan_enabled and not matrix.ok

    existing = await repository.get_by_key(SLA_SCAN_SCHEDULE_KEY)
    return SlaScanScheduleState(
        exists=existing is not None,
        is_active=bool(existing is not None and existing.is_active),
        desired_active=desired_active,
        blocked=blocked,
        missing_dependencies=matrix.missing,
    )


#: Read-only verification callable (runtime wiring).
VerifyCallable = Callable[[], Awaitable[SlaScanScheduleState]]
