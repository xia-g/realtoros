"""S5c scheduler runtime unit tests — bounded dispatch/recovery + APScheduler bootstrap.

Covers ``AutomationSchedulerRuntime`` beyond the S5a/S5b skeleton (which
``test_leadership.py`` / ``test_reconciliation.py`` already pin):

- ``dispatch_now`` / ``recover_now`` — ONE bounded, leader + scheduler-flag
  gated cycle each; a cycle-level failure is logged + counted and NEVER
  raised into the APScheduler callback (``_dispatch_tick`` / ``_recovery_tick``
  are the absolute backstop);
- leadership bootstrap (``_bootstrap_leader_jobs``) — registers the internal
  jobs (``automation:internal:dispatch`` / ``automation:internal:recovery``)
  with the documented policy (UTC, coalesce=True, max_instances=1, misfire
  grace 300 s) and starts the scheduler; idempotent; flag-gated; never raises;
- graceful shutdown (``release``) — reconcile loop stopped first, APScheduler
  shut down with ``wait=False``, advisory lock released explicitly;
- org-less health snapshot (plan §17.3 subset) + org-less metrics.

All loops run against duck-typed fakes; the ``JobScheduler`` seam is a fake
recording ``add_job``/``start``/``shutdown`` (no wall-clock scheduling).
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from backend.services.automation.dispatch import (
    DispatchCycleResult,
    DispatchSkipReason,
    ExecutionDispatchLoop,
    ExpiredClaimRecoveryLoop,
    RecoveryCycleResult,
    RecoverySkipReason,
)
from backend.services.automation.execution_service import ExecutionRunResult, ExecutionRunStatus
from backend.services.automation.leadership import LeaderElection, LeadershipState
from backend.services.automation.observability import AutomationMetrics
from backend.services.automation.reconciliation import ReconcileResult
from backend.services.automation.recovery_service import RecoveryResult
from backend.services.automation.repositories import ClaimDescriptor
from backend.services.automation.scheduler import (
    INTERNAL_JOB_ID_DISPATCH,
    INTERNAL_JOB_ID_RECOVERY,
    AutomationSchedulerRuntime,
    SchedulerFeatureFlags,
    SchedulerHealthSnapshot,
)

FIXED_NOW = datetime(2026, 8, 7, 12, 0, 0, tzinfo=timezone.utc)


class _FakeLockState:
    def __init__(self) -> None:
        self.holder: str | None = None


class _FakeAdvisoryLock:
    """Minimal non-blocking advisory lock double (leader election S5a)."""

    def __init__(self, *, lock_key: int = 424242, state: _FakeLockState | None = None) -> None:
        self.lock_key = lock_key
        self.state = state or _FakeLockState()
        self.release_calls = 0

    async def ensure_connected(self) -> bool:
        return True

    async def try_acquire(self) -> bool:
        if self.state.holder is None:
            self.state.holder = "worker"
            return True
        return False

    async def check_health(self) -> bool:
        return True

    async def release(self) -> None:
        self.release_calls += 1
        self.state.holder = None

    async def close(self) -> None:
        pass


def _leader_election(*, free: bool) -> LeaderElection:
    state = _FakeLockState()
    if not free:
        state.holder = "other-worker"
    return LeaderElection(_FakeAdvisoryLock(state=state), lock_key=424242)


async def _make_leader(election: LeaderElection) -> None:
    """Deterministic single-step acquisition (manual-tick convention)."""
    await election.tick()
    assert election.is_leader is True


class FakeJobScheduler:
    """``JobScheduler`` seam double — records registrations + lifecycle."""

    def __init__(self) -> None:
        self.jobs: dict[str, dict] = {}
        self.start_calls = 0
        self.shutdown_calls: list[bool] = []  # recorded wait values
        self.raise_on_add: Exception | None = None
        self.raise_on_start: Exception | None = None

    def get_jobs(self) -> list[object]:
        return list(self.jobs.values())

    def get_job(self, job_id: str) -> object | None:
        return self.jobs.get(job_id)

    def add_job(
        self,
        func,
        trigger=None,
        *,
        id=None,
        name=None,
        args=None,
        next_run_time=None,
        misfire_grace_time=None,
        coalesce=None,
        max_instances=None,
        replace_existing=False,
        **kwargs,
    ) -> object:
        if self.raise_on_add is not None:
            raise self.raise_on_add
        record = dict(
            id=id,
            name=name,
            func=func,
            trigger=trigger,
            args=args,
            misfire_grace_time=misfire_grace_time,
            coalesce=coalesce,
            max_instances=max_instances,
        )
        self.jobs[id] = record
        return record

    def remove_job(self, job_id: str) -> None:
        self.jobs.pop(job_id, None)

    def start(self) -> None:
        if self.raise_on_start is not None:
            raise self.raise_on_start
        self.start_calls += 1

    def shutdown(self, wait: bool = True) -> None:
        self.shutdown_calls.append(wait)


class FakeExecutionService:
    """``AutomationExecutionService`` double — claiming + execution surface."""

    def __init__(
        self,
        *,
        claiming_enabled: bool = True,
        execution_enabled: bool = True,
        claims: list[ClaimDescriptor] | None = None,
    ) -> None:
        self.claiming_enabled = claiming_enabled
        self.execution_enabled = execution_enabled
        self.claims = claims or []
        self.claim_calls: list[tuple[int, int]] = []
        self.execute_calls: list[ClaimDescriptor] = []

    async def claim_due(
        self, batch_size: int, *, lease_seconds: int, now: datetime | None = None
    ) -> list[ClaimDescriptor]:
        self.claim_calls.append((batch_size, lease_seconds))
        return self.claims[:batch_size]

    async def execute_claimed_work(self, claim: ClaimDescriptor) -> ExecutionRunResult:
        self.execute_calls.append(claim)
        return ExecutionRunResult(
            status=ExecutionRunStatus.SUCCEEDED, execution_key=claim.execution_key
        )


class FakeRecoveryService:
    """``AutomationRecoveryService`` double — recovery surface."""

    def __init__(
        self, *, recovery_enabled: bool = True, result: RecoveryResult | None = None
    ) -> None:
        self.recovery_enabled = recovery_enabled
        self.result = result or RecoveryResult(recovered=1)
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


def make_claim(*, attempt: int = 1) -> ClaimDescriptor:
    return ClaimDescriptor(
        execution_id=uuid4(),
        execution_key=f"schedule:test.interval:20260807T130000Z#{attempt}",
        work_type="schedule_fire",
        work_id="test.interval",
        attempt=attempt,
        scheduled_for=FIXED_NOW,
        organization_id=None,
        claim_token=f"token-{attempt}",
        claimed_by="worker:automation-dispatch",
        claim_expires_at=FIXED_NOW + timedelta(seconds=120),
        claimed_at=FIXED_NOW,
    )


def dispatch_loop(
    *,
    claiming_enabled: bool = True,
    execution_enabled: bool = True,
    claims: list[ClaimDescriptor] | None = None,
) -> ExecutionDispatchLoop:
    svc = FakeExecutionService(
        claiming_enabled=claiming_enabled,
        execution_enabled=execution_enabled,
        claims=claims,
    )
    return ExecutionDispatchLoop(execution_service=svc, batch_size=10)


def recovery_loop(*, recovery_enabled: bool = True) -> ExpiredClaimRecoveryLoop:
    return ExpiredClaimRecoveryLoop(
        recovery_service=FakeRecoveryService(recovery_enabled=recovery_enabled)
    )


def runtime(
    *,
    election: LeaderElection | None = None,
    flags: SchedulerFeatureFlags | None = None,
    scheduler: FakeJobScheduler | None = None,
    dispatch: ExecutionDispatchLoop | None = None,
    recovery: ExpiredClaimRecoveryLoop | None = None,
    metrics: AutomationMetrics | None = None,
) -> AutomationSchedulerRuntime:
    return AutomationSchedulerRuntime(
        leader_election=election,
        flags=flags,
        scheduler=scheduler,
        dispatch_loop=dispatch,
        recovery_loop=recovery,
        metrics=metrics,
    )


def _dispatch_flags(**overrides: object) -> SchedulerFeatureFlags:
    base: dict[str, object] = dict(
        scheduler_enabled=True,
        leader_election_enabled=True,
        execution_dispatch_enabled=True,
        recovery_dispatch_enabled=True,
    )
    base.update(overrides)
    return SchedulerFeatureFlags(**base)


# ---------------------------------------------------------------------------
# dispatch_now — ONE bounded, leader + flag-gated cycle, failures swallowed
# ---------------------------------------------------------------------------


class TestDispatchNow:
    async def test_leader_delegates_and_updates_state(self) -> None:
        election = _leader_election(free=True)
        await _make_leader(election)
        metrics = AutomationMetrics()
        loop = dispatch_loop(claims=[make_claim()])
        rt = runtime(election=election, flags=_dispatch_flags(), dispatch=loop, metrics=metrics)

        result = await rt.dispatch_now()

        assert result is not None and result.claimed == 1 and result.succeeded == 1
        assert loop._execution.claim_calls == [(10, 120)]
        assert rt.health_snapshot().last_dispatch_at is not None
        assert metrics.gauge("last_success_timestamp") > 0
        assert metrics.gauge("scheduler_leader") == 1.0

    async def test_follower_noop(self) -> None:
        election = _leader_election(free=False)
        await election.tick()  # contended → FOLLOWER
        loop = dispatch_loop(claims=[make_claim()])
        rt = runtime(election=election, flags=_dispatch_flags(), dispatch=loop)

        assert await rt.dispatch_now() is None
        assert loop._execution.claim_calls == []  # never dispatch on a follower (S2)

    async def test_dispatch_flag_off_noop(self) -> None:
        election = _leader_election(free=True)
        await _make_leader(election)
        loop = dispatch_loop(claims=[make_claim()])
        rt = runtime(
            election=election,
            flags=_dispatch_flags(execution_dispatch_enabled=False),
            dispatch=loop,
        )

        assert await rt.dispatch_now() is None
        assert loop._execution.claim_calls == []

    async def test_loop_not_wired_noop(self) -> None:
        election = _leader_election(free=True)
        await _make_leader(election)
        rt = runtime(election=election, flags=_dispatch_flags(), dispatch=None)

        assert await rt.dispatch_now() is None

    async def test_scheduler_disabled_noop(self) -> None:
        election = _leader_election(free=True)
        await _make_leader(election)
        loop = dispatch_loop(claims=[make_claim()])
        rt = runtime(
            election=election,
            flags=_dispatch_flags(scheduler_enabled=False),
            dispatch=loop,
        )

        assert await rt.dispatch_now() is None
        assert loop._execution.claim_calls == []

    async def test_cycle_failure_swallowed_and_counted(self) -> None:
        election = _leader_election(free=True)
        await _make_leader(election)
        metrics = AutomationMetrics()

        class _BrokenLoop:
            async def run_once(self, *, is_leader: bool = True) -> DispatchCycleResult:
                raise RuntimeError("claim transaction failed")

        rt = runtime(election=election, flags=_dispatch_flags(), dispatch=_BrokenLoop(), metrics=metrics)  # type: ignore[arg-type]

        assert await rt.dispatch_now() is None  # never raised into the callback
        assert metrics.counter("dispatch_failures_total") == 1

    async def test_skipped_cycle_does_not_update_last_dispatch_at(self) -> None:
        election = _leader_election(free=True)
        await _make_leader(election)
        # Runtime flag ON, but the S6 dependency matrix OFF → the loop skips.
        loop = dispatch_loop(claiming_enabled=False)
        rt = runtime(election=election, flags=_dispatch_flags(), dispatch=loop)

        result = await rt.dispatch_now()

        assert result is not None and result.skipped_reason is DispatchSkipReason.CLAIMING_DISABLED
        assert rt.health_snapshot().last_dispatch_at is None  # no success → no timestamp


# ---------------------------------------------------------------------------
# recover_now — ONE bounded, leader + flag-gated cycle, failures swallowed
# ---------------------------------------------------------------------------


class TestRecoverNow:
    async def test_leader_delegates(self) -> None:
        election = _leader_election(free=True)
        await _make_leader(election)
        recovery = ExpiredClaimRecoveryLoop(
            recovery_service=FakeRecoveryService(result=RecoveryResult(recovered=2))
        )
        rt = runtime(election=election, flags=_dispatch_flags(), recovery=recovery)

        result = await rt.recover_now()

        assert result is not None and result.recovered == 2
        assert rt.health_snapshot().last_recovery_at is not None

    async def test_follower_noop(self) -> None:
        election = _leader_election(free=False)
        await election.tick()
        recovery = recovery_loop()
        rt = runtime(election=election, flags=_dispatch_flags(), recovery=recovery)

        assert await rt.recover_now() is None
        assert recovery._recovery.calls == []

    async def test_recovery_flag_off_noop(self) -> None:
        election = _leader_election(free=True)
        await _make_leader(election)
        recovery = recovery_loop()
        rt = runtime(
            election=election,
            flags=_dispatch_flags(recovery_dispatch_enabled=False),
            recovery=recovery,
        )

        assert await rt.recover_now() is None
        assert recovery._recovery.calls == []

    async def test_cycle_failure_swallowed_and_counted(self) -> None:
        election = _leader_election(free=True)
        await _make_leader(election)
        metrics = AutomationMetrics()

        class _BrokenRecovery:
            async def run_once(self, *, is_leader: bool = True) -> RecoveryCycleResult:
                raise RuntimeError("recovery scan failed")

        rt = runtime(
            election=election,
            flags=_dispatch_flags(),
            recovery=_BrokenRecovery(),  # type: ignore[arg-type]
            metrics=metrics,
        )

        assert await rt.recover_now() is None
        assert metrics.counter("recovery_failures_total") == 1


# ---------------------------------------------------------------------------
# APScheduler callbacks — the absolute backstop (never crash the loop/thread)
# ---------------------------------------------------------------------------


class TestInternalTicks:
    async def test_dispatch_tick_swallows_dispatch_now_failure(self, monkeypatch) -> None:
        election = _leader_election(free=True)
        await _make_leader(election)
        metrics = AutomationMetrics()
        rt = runtime(election=election, flags=_dispatch_flags(), metrics=metrics)

        async def _boom() -> DispatchCycleResult:
            raise RuntimeError("unexpected")

        monkeypatch.setattr(rt, "dispatch_now", _boom)
        await rt._dispatch_tick()  # must NOT raise
        assert metrics.counter("dispatch_failures_total") == 1

    async def test_recovery_tick_swallows_recover_now_failure(self, monkeypatch) -> None:
        election = _leader_election(free=True)
        await _make_leader(election)
        metrics = AutomationMetrics()
        rt = runtime(election=election, flags=_dispatch_flags(), metrics=metrics)

        async def _boom() -> RecoveryCycleResult:
            raise RuntimeError("unexpected")

        monkeypatch.setattr(rt, "recover_now", _boom)
        await rt._recovery_tick()  # must NOT raise
        assert metrics.counter("recovery_failures_total") == 1


# ---------------------------------------------------------------------------
# Leadership bootstrap — internal jobs + scheduler start (idempotent, gated)
# ---------------------------------------------------------------------------


class TestBootstrap:
    async def test_registers_internal_jobs_with_documented_policy(self) -> None:
        election = _leader_election(free=True)
        await _make_leader(election)
        sched = FakeJobScheduler()
        rt = runtime(
            election=election,
            flags=_dispatch_flags(),
            scheduler=sched,
            dispatch=dispatch_loop(),
            recovery=recovery_loop(),
        )

        rt._bootstrap_leader_jobs()

        assert set(sched.jobs) == {INTERNAL_JOB_ID_DISPATCH, INTERNAL_JOB_ID_RECOVERY}
        for job in sched.jobs.values():
            # M8 policy: coalesce missed ticks, no self-overlap, 300 s grace.
            assert job["coalesce"] is True
            assert job["max_instances"] == 1
            assert job["misfire_grace_time"] == 300
            assert job["trigger"].timezone is timezone.utc
        assert sched.start_calls == 1
        assert rt.health_snapshot().registered_jobs == 2

    async def test_bootstrap_idempotent_no_duplicate_jobs(self) -> None:
        election = _leader_election(free=True)
        await _make_leader(election)
        sched = FakeJobScheduler()
        rt = runtime(
            election=election,
            flags=_dispatch_flags(),
            scheduler=sched,
            dispatch=dispatch_loop(),
            recovery=recovery_loop(),
        )

        rt._bootstrap_leader_jobs()
        rt._bootstrap_leader_jobs()  # second leadership pass must be a no-op

        assert len(sched.jobs) == 2  # no duplicates
        assert sched.start_calls == 1  # started exactly once

    async def test_bootstrap_gated_by_flags(self) -> None:
        election = _leader_election(free=True)
        await _make_leader(election)
        sched = FakeJobScheduler()
        rt = runtime(
            election=election,
            flags=_dispatch_flags(execution_dispatch_enabled=False, recovery_dispatch_enabled=False),
            scheduler=sched,
            dispatch=dispatch_loop(),
            recovery=recovery_loop(),
        )

        rt._bootstrap_leader_jobs()

        assert sched.jobs == {}  # no internal jobs when both flags are off

    async def test_bootstrap_failure_never_raises_and_retries_next_pass(self) -> None:
        election = _leader_election(free=True)
        await _make_leader(election)
        sched = FakeJobScheduler()
        sched.raise_on_add = RuntimeError("scheduler offline")
        rt = runtime(
            election=election,
            flags=_dispatch_flags(),
            scheduler=sched,
            dispatch=dispatch_loop(),
        )

        rt._bootstrap_leader_jobs()  # must NOT raise

        assert rt._internal_jobs_registered is False  # retried next loop iteration
        assert sched.start_calls == 0


# ---------------------------------------------------------------------------
# Graceful shutdown — loop first, scheduler shutdown(wait=False), then unlock
# ---------------------------------------------------------------------------


class TestRelease:
    async def test_release_shuts_scheduler_and_releases_lock(self) -> None:
        election = _leader_election(free=True)
        await _make_leader(election)
        sched = FakeJobScheduler()
        metrics = AutomationMetrics()
        rt = runtime(
            election=election,
            flags=_dispatch_flags(),
            scheduler=sched,
            dispatch=dispatch_loop(),
            metrics=metrics,
        )
        rt._bootstrap_leader_jobs()
        assert sched.start_calls == 1

        await rt.release()

        assert sched.shutdown_calls == [False]  # shutdown(wait=False) — in-flight fires abandoned
        assert election._lock.release_calls == 1  # advisory lock released explicitly
        assert rt.started is False
        assert rt.is_leader is False
        assert metrics.gauge("scheduler_leader") == 0.0

    async def test_release_is_idempotent(self) -> None:
        election = _leader_election(free=True)
        await _make_leader(election)
        sched = FakeJobScheduler()
        rt = runtime(election=election, flags=_dispatch_flags(), scheduler=sched)
        rt._bootstrap_leader_jobs()

        await rt.release()
        await rt.release()

        assert sched.shutdown_calls == [False]  # second release is a no-op
        assert rt.started is False


# ---------------------------------------------------------------------------
# Health snapshot — org-less counts/booleans only (I28)
# ---------------------------------------------------------------------------


class TestHealthSnapshot:
    async def test_org_less_snapshot_fields(self) -> None:
        election = _leader_election(free=True)
        await _make_leader(election)
        sched = FakeJobScheduler()
        rt = runtime(
            election=election,
            flags=_dispatch_flags(),
            scheduler=sched,
            dispatch=dispatch_loop(),
            recovery=recovery_loop(),
        )
        rt._bootstrap_leader_jobs()

        snap: SchedulerHealthSnapshot = rt.health_snapshot()

        assert isinstance(snap, SchedulerHealthSnapshot)
        assert snap.scheduler_enabled is True
        assert snap.is_leader is True
        assert snap.runtime_started is False
        assert snap.leadership_state == LeadershipState.LEADER.value
        assert snap.registered_jobs == 2
        # I28: the health record is an org-less aggregate — no org dimension.
        assert not any("org" in f for f in snap.__dataclass_fields__)

    async def test_follower_snapshot(self) -> None:
        election = _leader_election(free=False)
        await election.tick()
        rt = runtime(election=election, flags=_dispatch_flags())

        snap = rt.health_snapshot()

        assert snap.is_leader is False
        assert snap.leadership_state == LeadershipState.FOLLOWER.value
        assert snap.registered_jobs == 0


# ---------------------------------------------------------------------------
# Leadership loop — bootstrap happens on the FIRST leader iteration (I21a)
# ---------------------------------------------------------------------------


class TestReconcileLoopBootstrap:
    async def test_loop_bootstraps_scheduler_on_leadership(self) -> None:
        class SpyReconciler:
            def __init__(self) -> None:
                self.calls = 0
                self.first_call = asyncio.Event()

            async def reconcile(self) -> ReconcileResult:
                self.calls += 1
                self.first_call.set()
                return ReconcileResult()

        spy = SpyReconciler()
        election = _leader_election(free=True)
        sched = FakeJobScheduler()
        rt = AutomationSchedulerRuntime(
            leader_election=election,
            reconciler=spy,  # type: ignore[arg-type]
            flags=_dispatch_flags(),
            scheduler=sched,
            dispatch_loop=dispatch_loop(),
            reconcile_interval_seconds=0.02,
        )
        await rt.acquire()
        await asyncio.wait_for(spy.first_call.wait(), timeout=2.0)

        assert sched.start_calls == 1  # leadership acquisition bootstrapped APScheduler
        assert INTERNAL_JOB_ID_DISPATCH in sched.jobs

        await rt.release()
        assert sched.shutdown_calls == [False]
