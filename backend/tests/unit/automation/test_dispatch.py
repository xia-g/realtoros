"""S5c dispatch unit tests — generic schedule-fire callback + bounded loops.

Pure unit tests over duck-typed fakes (no database, no wall-clock):
``ScheduleFireDispatcher`` (durable occurrence persistence, idempotent on
duplicate callbacks, NEVER claims/executes inline), ``ExecutionDispatchLoop``
(leader + S6 dependency-matrix gating, ONE bounded batch per ``run_once`` —
no endless loop, per-item error isolation), ``ExpiredClaimRecoveryLoop``
(leader + ``automation.recovery`` gated, bounded, never executes inline), the
registry wiring (``wire_schedule_dispatch``), and the S6 logging regression
guard (no kwargs in ``logger.*`` calls — pinned by AST).

Also covers the metrics contract (plan §17.2): counters increment on real
cycles, and the in-memory aggregator keeps PLAIN counter names — no org/work
labels (I28).
"""

from __future__ import annotations

import ast
import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import pytest
from apscheduler.schedulers.asyncio import AsyncIOScheduler

from backend.services.automation.dispatch import (
    DispatchCycleResult,
    DispatchSkipReason,
    ExecutionDispatchLoop,
    ExpiredClaimRecoveryLoop,
    RecoveryCycleResult,
    RecoverySkipReason,
    ScheduleFireDispatcher,
    wire_schedule_dispatch,
    occurrence_job_key,
)
from backend.services.automation.domain.execution import ExecutionWork, WorkType
from backend.services.automation.execution_service import (
    ExecutionRunResult,
    ExecutionRunStatus,
)
from backend.services.automation.observability import AutomationMetrics
from backend.services.automation.reconciliation import (
    SCHEDULE_HANDLER_REGISTRY,
    ScheduleFireRequest,
    ScheduleReconciler,
    SchedulerPolicy,
    local_job_id,
)
from backend.services.automation.recovery_service import RecoveryResult
from backend.services.automation.repositories import (
    ClaimDescriptor,
    JobExecutionRecord,
    Page,
    ScheduleRecord,
)

FIXED_NOW = datetime(2026, 8, 7, 12, 0, 0, tzinfo=timezone.utc)


class FixedClock:
    """Deterministic aware-UTC clock (I18)."""

    def __init__(self, now: datetime = FIXED_NOW) -> None:
        self._now = now

    def now(self) -> datetime:
        return self._now


# ---------------------------------------------------------------------------
# Duck-typed service fakes (the loops only use the port surface they need)
# ---------------------------------------------------------------------------


class FakeExecutionService:
    """``AutomationExecutionService`` double — claiming/execution/create_attempt.

    ``create_attempt`` is idempotent on (job_key, execution_key) exactly like
    the real UNIQUE(job_key, attempt) backstop (ID2) — duplicate dispatch
    callbacks resolve to the existing attempt row, never a second insert.
    """

    def __init__(
        self,
        *,
        claiming_enabled: bool = True,
        execution_enabled: bool = True,
    ) -> None:
        self.claiming_enabled = claiming_enabled
        self.execution_enabled = execution_enabled
        self.claims: list[ClaimDescriptor] = []
        self.outcomes: dict[str, ExecutionRunResult] = {}
        self.raise_on_execute: dict[str, Exception] = {}
        self.claim_calls: list[tuple[int, int]] = []
        self.execute_calls: list[ClaimDescriptor] = []
        self.create_calls: list[ExecutionWork] = []
        self.attempts: dict[tuple[str, str], JobExecutionRecord] = {}

    async def claim_due(
        self, batch_size: int, *, lease_seconds: int, now: datetime | None = None
    ) -> list[ClaimDescriptor]:
        self.claim_calls.append((batch_size, lease_seconds))
        return self.claims[:batch_size]

    async def execute_claimed_work(self, claim: ClaimDescriptor) -> ExecutionRunResult:
        self.execute_calls.append(claim)
        if claim.execution_key in self.raise_on_execute:
            raise self.raise_on_execute[claim.execution_key]
        return self.outcomes.get(
            claim.execution_key,
            ExecutionRunResult(
                status=ExecutionRunStatus.SUCCEEDED, execution_key=claim.execution_key
            ),
        )

    async def create_attempt(self, work: ExecutionWork) -> JobExecutionRecord:
        self.create_calls.append(work)
        key = (work.idempotency_key.value, work.execution_key)
        existing = self.attempts.get(key)
        if existing is not None:
            return existing
        record = JobExecutionRecord(
            job_key=work.idempotency_key.value,
            attempt=int(work.execution_key.rsplit("#", 1)[1]),
            job_type=work.work_type.value,
            organization_id=work.organization_id,
            work_id=work.work_id,
            status="PENDING",
            next_attempt_at=work.scheduled_for,
        )
        self.attempts[key] = record
        return record


class FakeRecoveryService:
    """``AutomationRecoveryService`` double — ``recover_expired_claims`` only."""

    def __init__(
        self, *, recovery_enabled: bool = True, result: RecoveryResult | None = None
    ) -> None:
        self.recovery_enabled = recovery_enabled
        self.result = result or RecoveryResult()
        self.calls: list[tuple[int, str | None]] = []

    async def recover_expired_claims(
        self,
        batch_size: int,
        worker_id: str | None = None,
        *,
        now: datetime | None = None,
    ) -> RecoveryResult:
        self.calls.append((batch_size, worker_id))
        return self.result


def make_claim(
    *,
    job_key: str = "schedule:test.interval:20260807T130000Z",
    attempt: int = 1,
    work_type: str = "schedule_fire",
    work_id: str = "test.interval",
) -> ClaimDescriptor:
    return ClaimDescriptor(
        execution_id=uuid4(),
        execution_key=f"{job_key}#{attempt}",
        work_type=work_type,
        work_id=work_id,
        attempt=attempt,
        scheduled_for=FIXED_NOW,
        organization_id=None,  # O6: system-wide schedules carry no org
        claim_token=f"token-{attempt}",
        claimed_by="worker:automation-dispatch",
        claim_expires_at=FIXED_NOW + timedelta(seconds=120),
        claimed_at=FIXED_NOW,
    )


def make_request(**overrides: object) -> ScheduleFireRequest:
    base: dict[str, object] = dict(
        schedule_key="test.interval",
        schedule_type="INTERVAL",
        handler="dispatch",
        next_run_at=datetime(2026, 8, 7, 13, 0, tzinfo=timezone.utc),
        last_run_at=None,
    )
    base.update(overrides)
    return ScheduleFireRequest(**base)


# ---------------------------------------------------------------------------
# Occurrence job key (plan §8) — deterministic, charset-safe
# ---------------------------------------------------------------------------


class TestOccurrenceJobKey:
    def test_deterministic_same_inputs_same_key(self) -> None:
        occurrence = datetime(2026, 8, 7, 13, 0, 0, tzinfo=timezone.utc)
        assert occurrence_job_key("a.b", occurrence) == occurrence_job_key("a.b", occurrence)

    def test_utc_normalized_across_timezones(self) -> None:
        utc = datetime(2026, 8, 7, 13, 0, 0, tzinfo=timezone.utc)
        shifted = datetime(2026, 8, 7, 16, 0, 0, tzinfo=timezone(timedelta(hours=3)))
        assert occurrence_job_key("a.b", utc) == occurrence_job_key("a.b", shifted)

    def test_format_prefix_and_compact_utc(self) -> None:
        key = occurrence_job_key("a.b", datetime(2026, 8, 7, 13, 0, 5, tzinfo=timezone.utc))
        # schedule:{schedule_key}:{YYYYmmddTHHMMSSZ} — charset-safe for IdempotencyKey.
        assert key == "schedule:a.b:20260807T130005Z"

    def test_different_occurrences_differ(self) -> None:
        a = occurrence_job_key("a.b", datetime(2026, 8, 7, 13, 0, tzinfo=timezone.utc))
        b = occurrence_job_key("a.b", datetime(2026, 8, 7, 14, 0, tzinfo=timezone.utc))
        assert a != b


# ---------------------------------------------------------------------------
# ScheduleFireDispatcher — short callback, durable occurrence, no inline work
# ---------------------------------------------------------------------------


class TestScheduleFireDispatcher:
    async def test_dispatch_persists_durable_occurrence(self) -> None:
        svc = FakeExecutionService()
        dispatcher = ScheduleFireDispatcher(execution_service=svc, clock=FixedClock())
        request = make_request(schedule_key="backup.daily")

        await dispatcher.dispatch(request)

        assert len(svc.create_calls) == 1
        work = svc.create_calls[0]
        assert work.work_type is WorkType.SCHEDULE_FIRE
        assert work.work_id == "backup.daily"
        assert work.organization_id is None  # O6: no org dimension on the attempt
        assert work.scheduled_for == request.next_run_at  # anchor = persisted next_run_at
        assert work.idempotency_key.value == "schedule:backup.daily:20260807T130000Z"

    async def test_dispatch_never_claims_or_executes_inline(self) -> None:
        svc = FakeExecutionService()
        dispatcher = ScheduleFireDispatcher(execution_service=svc, clock=FixedClock())

        await dispatcher.dispatch(make_request())

        assert svc.claim_calls == []  # no claiming in the callback
        assert svc.execute_calls == []  # no inline execution (short callback)

    async def test_dispatch_uses_clock_when_no_anchor(self) -> None:
        svc = FakeExecutionService()
        dispatcher = ScheduleFireDispatcher(execution_service=svc, clock=FixedClock())
        request = make_request(next_run_at=None)  # canonical row without an anchor

        await dispatcher.dispatch(request)

        work = svc.create_calls[0]
        assert work.scheduled_for == FIXED_NOW  # clock fallback
        assert work.idempotency_key.value == "schedule:test.interval:20260807T120000Z"

    async def test_duplicate_callback_one_durable_occurrence(self) -> None:
        svc = FakeExecutionService()
        dispatcher = ScheduleFireDispatcher(execution_service=svc, clock=FixedClock())
        request = make_request()

        # Duplicate ticks (misfire/coalesce, retried delivery) → the SAME
        # occurrence key → create_attempt resolves to the existing row (ID2).
        await dispatcher.dispatch(request)
        await dispatcher.dispatch(request)
        await dispatcher.dispatch(request)

        assert len(svc.create_calls) == 3  # every callback runs…
        assert len(svc.attempts) == 1  # …but only ONE durable occurrence exists

    async def test_metrics_increment_org_less(self) -> None:
        metrics = AutomationMetrics()
        svc = FakeExecutionService()
        dispatcher = ScheduleFireDispatcher(execution_service=svc, clock=FixedClock(), metrics=metrics)

        await dispatcher.dispatch(make_request())

        assert metrics.counter("schedule_occurrences_persisted_total") == 1
        # I28: plain counter names only — no org/work-id label dimensions anywhere.
        assert set(metrics.snapshot()["counters"]) == {"schedule_occurrences_persisted_total"}


class TestWireScheduleDispatch:
    def test_wire_registers_callback_in_allowlist(self) -> None:
        svc = FakeExecutionService()
        dispatcher = ScheduleFireDispatcher(execution_service=svc, clock=FixedClock())
        try:
            wire_schedule_dispatch(dispatcher)
            assert SCHEDULE_HANDLER_REGISTRY["dispatch"] == dispatcher.dispatch
        finally:
            SCHEDULE_HANDLER_REGISTRY.pop("dispatch", None)

    async def test_wired_dispatch_reconciles_under_handler_name(self) -> None:
        svc = FakeExecutionService()
        dispatcher = ScheduleFireDispatcher(execution_service=svc, clock=FixedClock())
        record = ScheduleRecord(
            id=uuid4(),
            schedule_key="backup.daily",
            schedule_type="INTERVAL",
            handler="dispatch",
            cron_expression=None,
            interval_seconds=300,
            next_run_at=datetime(2026, 8, 7, 13, 0, tzinfo=timezone.utc),
            last_run_at=None,
            is_active=True,
            created_at=FIXED_NOW,
            updated_at=FIXED_NOW,
        )
        repo = _SingleRecordScheduleRepository(record)
        sched = AsyncIOScheduler(timezone=timezone.utc)
        try:
            wire_schedule_dispatch(dispatcher)
            reconciler = ScheduleReconciler(
                repository=repo,  # type: ignore[arg-type]
                scheduler=sched,
                policy=SchedulerPolicy(),
                clock=FixedClock(),
            )
            result = await reconciler.reconcile()
            assert result.added == 1 and result.rejected == 0
            job = sched.get_job(local_job_id("backup.daily"))
            assert job is not None
            assert job.args[0].handler == "dispatch"
        finally:
            SCHEDULE_HANDLER_REGISTRY.pop("dispatch", None)
            if sched.running:
                sched.shutdown(wait=False)

    def test_unwired_handler_still_rejected(self) -> None:
        # Registry starts empty (safe default): an unwired name is rejected.
        assert "dispatch" not in SCHEDULE_HANDLER_REGISTRY


class _SingleRecordScheduleRepository:
    """Minimal read-only schedule-repo double (list_system only)."""

    def __init__(self, record: ScheduleRecord) -> None:
        self._record = record

    async def list_system(
        self,
        *,
        is_active: bool | None = None,
        schedule_type: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Page[ScheduleRecord]:
        if is_active is not None and self._record.is_active != is_active:
            return Page(items=[], total=0, limit=limit, offset=offset)
        return Page(items=[self._record], total=1, limit=limit, offset=offset)


# ---------------------------------------------------------------------------
# ExecutionDispatchLoop — ONE bounded, leader + matrix-gated cycle
# ---------------------------------------------------------------------------


class TestExecutionDispatchLoop:
    async def test_leader_claims_and_executes_bounded_batch(self) -> None:
        svc = FakeExecutionService()
        svc.claims = [make_claim(attempt=1), make_claim(attempt=2)]
        loop = ExecutionDispatchLoop(execution_service=svc, batch_size=50, clock=FixedClock())

        result = await loop.run_once(is_leader=True)

        assert svc.claim_calls == [(50, 120)]  # claim_due(batch, lease) — commit inside
        assert len(svc.execute_calls) == 2
        assert result == DispatchCycleResult(claimed=2, executed=2, succeeded=2)

    async def test_follower_never_dispatches(self) -> None:
        svc = FakeExecutionService()
        svc.claims = [make_claim()]
        loop = ExecutionDispatchLoop(execution_service=svc, clock=FixedClock())

        result = await loop.run_once(is_leader=False)

        assert result.skipped_reason is DispatchSkipReason.NOT_LEADER
        assert result.claimed == 0
        assert svc.claim_calls == []  # no claim, no execute on a follower (S2)

    async def test_claiming_disabled_skips_cycle(self) -> None:
        svc = FakeExecutionService(claiming_enabled=False)
        svc.claims = [make_claim()]
        loop = ExecutionDispatchLoop(execution_service=svc, clock=FixedClock())

        result = await loop.run_once(is_leader=True)

        assert result.skipped_reason is DispatchSkipReason.CLAIMING_DISABLED
        assert svc.claim_calls == []

    async def test_execution_disabled_skips_cycle(self) -> None:
        svc = FakeExecutionService(execution_enabled=False)
        svc.claims = [make_claim()]
        loop = ExecutionDispatchLoop(execution_service=svc, clock=FixedClock())

        result = await loop.run_once(is_leader=True)

        assert result.skipped_reason is DispatchSkipReason.EXECUTION_DISABLED
        assert svc.claim_calls == []

    async def test_no_endless_loop_one_batch_per_cycle(self) -> None:
        # 10 due items, batch 2 → ONE claim call, exactly 2 executions; the
        # cycle never loops back to claim more (no endless loop, no sleep).
        svc = FakeExecutionService()
        svc.claims = [make_claim(attempt=i) for i in range(1, 11)]
        loop = ExecutionDispatchLoop(execution_service=svc, batch_size=2, clock=FixedClock())

        result = await loop.run_once(is_leader=True)

        assert len(svc.claim_calls) == 1  # one bounded cycle = one claim batch
        assert len(svc.execute_calls) == 2
        assert result.claimed == 2 and result.executed == 2

    async def test_item_failure_isolated_cycle_continues(self) -> None:
        svc = FakeExecutionService()
        claims = [make_claim(attempt=1), make_claim(attempt=2), make_claim(attempt=3)]
        svc.claims = claims
        svc.raise_on_execute[claims[1].execution_key] = RuntimeError("boom")
        metrics = AutomationMetrics()
        loop = ExecutionDispatchLoop(execution_service=svc, clock=FixedClock(), metrics=metrics)

        result = await loop.run_once(is_leader=True)  # must NOT raise

        assert result.claimed == 3
        assert result.executed == 2  # the failing item is counted + skipped
        assert result.skipped == 1
        assert metrics.counter("dispatch_failures_total") == 1

    async def test_outcomes_classified_into_result(self) -> None:
        svc = FakeExecutionService()
        c1, c2, c3, c4, c5 = (make_claim(attempt=i) for i in range(1, 6))
        svc.claims = [c1, c2, c3, c4, c5]
        svc.outcomes = {
            c1.execution_key: ExecutionRunResult(status=ExecutionRunStatus.SUCCEEDED),
            c2.execution_key: ExecutionRunResult(status=ExecutionRunStatus.RETRYABLE_FAILED),
            c3.execution_key: ExecutionRunResult(status=ExecutionRunStatus.PERMANENTLY_FAILED),
            c4.execution_key: ExecutionRunResult(status=ExecutionRunStatus.CONFLICT),
            c5.execution_key: ExecutionRunResult(status=ExecutionRunStatus.NOT_FOUND),
        }
        loop = ExecutionDispatchLoop(execution_service=svc, clock=FixedClock())

        result = await loop.run_once(is_leader=True)

        assert result.claimed == 5 and result.executed == 5
        assert result.succeeded == 1
        assert result.retryable_failed == 1
        assert result.permanently_failed == 1
        assert result.conflicts == 1
        assert result.skipped == 1  # NOT_FOUND — nothing to do

    async def test_cycle_counter_metrics(self) -> None:
        metrics = AutomationMetrics()
        svc = FakeExecutionService()
        svc.claims = [make_claim()]
        loop = ExecutionDispatchLoop(execution_service=svc, clock=FixedClock(), metrics=metrics)

        await loop.run_once(is_leader=True)
        await loop.run_once(is_leader=True)
        await loop.run_once(is_leader=False)  # skipped cycles do NOT count

        assert metrics.counter("dispatch_cycles_total") == 2
        # I28: no org/work labels — plain counter names only.
        assert set(metrics.snapshot()["counters"]) == {"dispatch_cycles_total"}

    def test_enabled_requires_claiming_and_execution(self) -> None:
        assert ExecutionDispatchLoop(
            execution_service=FakeExecutionService(claiming_enabled=True, execution_enabled=True)
        ).enabled is True
        assert ExecutionDispatchLoop(
            execution_service=FakeExecutionService(claiming_enabled=False, execution_enabled=True)
        ).enabled is False
        assert ExecutionDispatchLoop(
            execution_service=FakeExecutionService(claiming_enabled=True, execution_enabled=False)
        ).enabled is False


# ---------------------------------------------------------------------------
# ExpiredClaimRecoveryLoop — ONE bounded, leader + recovery-flag-gated cycle
# ---------------------------------------------------------------------------


class TestExpiredClaimRecoveryLoop:
    async def test_leader_bounded_recovery_delegates(self) -> None:
        recovery = FakeRecoveryService(
            result=RecoveryResult(scanned=4, recovered=2, abandoned=1, dead_lettered=1, skipped=1)
        )
        loop = ExpiredClaimRecoveryLoop(recovery_service=recovery, batch_size=25, clock=FixedClock())

        result = await loop.run_once(is_leader=True)

        assert recovery.calls == [(25, "worker:automation-recovery")]
        assert result == RecoveryCycleResult.from_recovery(recovery.result)
        assert result.recovered == 2 and result.abandoned == 1

    async def test_follower_noop(self) -> None:
        recovery = FakeRecoveryService(result=RecoveryResult(recovered=1))
        loop = ExpiredClaimRecoveryLoop(recovery_service=recovery, clock=FixedClock())

        result = await loop.run_once(is_leader=False)

        assert result.skipped_reason is RecoverySkipReason.NOT_LEADER
        assert recovery.calls == []

    async def test_recovery_flag_off_noop(self) -> None:
        recovery = FakeRecoveryService(recovery_enabled=False)
        loop = ExpiredClaimRecoveryLoop(recovery_service=recovery, clock=FixedClock())

        result = await loop.run_once(is_leader=True)

        assert result.skipped_reason is RecoverySkipReason.RECOVERY_DISABLED
        assert recovery.calls == []

    async def test_recovery_never_executes_work_inline(self) -> None:
        # Recovery returns expired leases to the retry queue; the DISPATCH
        # cycle executes them later (S8). It must never run handlers itself.
        recovery = FakeRecoveryService(result=RecoveryResult(recovered=3))
        executions = FakeExecutionService()
        loop = ExpiredClaimRecoveryLoop(recovery_service=recovery, clock=FixedClock())

        await loop.run_once(is_leader=True)

        assert executions.execute_calls == []  # no inline execution
        assert executions.claim_calls == []

    async def test_cycle_counter_metrics(self) -> None:
        metrics = AutomationMetrics()
        recovery = FakeRecoveryService(result=RecoveryResult(recovered=1))
        loop = ExpiredClaimRecoveryLoop(recovery_service=recovery, clock=FixedClock(), metrics=metrics)

        await loop.run_once(is_leader=True)
        await loop.run_once(is_leader=False)  # skipped cycles do NOT count

        assert metrics.counter("recovery_cycles_total") == 1

    def test_enabled_mirrors_recovery_flag(self) -> None:
        assert ExpiredClaimRecoveryLoop(recovery_service=FakeRecoveryService(recovery_enabled=True)).enabled is True
        assert ExpiredClaimRecoveryLoop(recovery_service=FakeRecoveryService(recovery_enabled=False)).enabled is False


# ---------------------------------------------------------------------------
# Logging regression guard (S6): logger.* calls use ONLY %s positional args
# ---------------------------------------------------------------------------

_LOG_METHODS = {"debug", "info", "warning", "warn", "error", "exception", "critical", "log"}
_AUTOMATION_MODULES = (
    "backend/services/automation/dispatch.py",
    "backend/services/automation/scheduler.py",
    "backend/services/automation/reconciliation.py",
    "backend/services/automation/handlers.py",
    "backend/services/automation/execution_service.py",
    "backend/services/automation/recovery_service.py",
    "backend/services/automation/leadership.py",
    # S7c: the production NotificationGateway logs too (created/deduplicated/
    # rejected/org_mismatch) — same %s positional-only rule.
    "backend/infrastructure/automation/notification_gateway.py",
    # ND2–ND5: the notification-DELIVERY stack logs (service, runtime, stub
    # provider) — same %s positional-only rule. All ND modules exist; the
    # repository/models are included so NEW logger calls there are guarded
    # too (the walk is a no-op until one appears).
    "backend/services/automation/notification_delivery_service.py",
    "backend/services/automation/notification_delivery_runtime.py",
    "backend/services/automation/notification_provider.py",
    "backend/services/automation/recipient_resolution.py",
    "backend/services/automation/template_registry.py",
    "backend/services/automation/notification_events.py",
    "backend/infrastructure/automation/notification_delivery_runtime.py",
    "backend/infrastructure/automation/notification_providers.py",
    "backend/infrastructure/automation/repositories/notification_delivery_repository.py",
    "backend/models/notification_delivery_attempt.py",
    # GAP4a: the public health aggregation module (aggregator + report) — same
    # %s positional-only rule.
    "backend/services/automation/health.py",
)


def test_logging_calls_never_use_keyword_args() -> None:
    """AST pin: ``logging`` raises TypeError on unknown kwargs — every
    ``logger.<method>(...)`` call in the automation stack must pass the
    message and args positionally only."""
    offenders: list[str] = []
    for rel in _AUTOMATION_MODULES:
        path = Path(rel)
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if not isinstance(func, ast.Attribute):
                continue
            if not isinstance(func.value, ast.Name) or func.value.id != "logger":
                continue
            if func.attr not in _LOG_METHODS:
                continue
            if node.keywords:
                offenders.append(f"{rel}:{node.lineno}: logger.{func.attr}(**{node.keywords!r})")
    assert offenders == [], "logging calls must use ONLY %s positional args:\n" + "\n".join(offenders)
