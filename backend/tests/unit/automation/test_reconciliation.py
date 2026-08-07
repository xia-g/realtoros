"""Schedule reconciliation unit tests (S5b) — canonical table → local APScheduler jobs.

Real (unstarted) ``AsyncIOScheduler`` instances + a fake repository port: no
database, no wall-clock scheduling. APScheduler's add/get/remove surface works
without starting the scheduler, and an explicit ``next_run_time`` is honored
immediately — so every assertion is deterministic.

Also covers the runtime integration (S5b): leadership-gated ``reconcile_now()``
and the periodic reconcile loop driven by ``AutomationSchedulerRuntime``.
"""

from __future__ import annotations

import asyncio
import ast
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import pytest
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.date import DateTrigger
from apscheduler.triggers.interval import IntervalTrigger

from backend.services.automation.leadership import LeaderElection
from backend.services.automation.reconciliation import (
    LOCAL_JOB_ID_PREFIX,
    JobScheduler,
    ReconcileResult,
    ScheduleFireRequest,
    ScheduleReconciler,
    SchedulerPolicy,
    is_local_job_id,
    local_job_id,
)
from backend.services.automation.repositories import (
    AutomationScheduleRepository,
    Page,
    ScheduleRecord,
)
from backend.services.automation.scheduler import (
    AutomationSchedulerRuntime,
    SchedulerFeatureFlags,
)

FIXED_NOW = datetime(2026, 8, 7, 12, 0, 0, tzinfo=timezone.utc)


class FixedClock:
    """Deterministic aware-UTC clock (I18)."""

    def __init__(self, now: datetime = FIXED_NOW) -> None:
        self._now = now

    def now(self) -> datetime:
        return self._now


# ---------------------------------------------------------------------------
# Fake repository port (write methods must NEVER be called by the reconciler)
# ---------------------------------------------------------------------------


class FakeScheduleRepository:
    """In-memory ``AutomationScheduleRepository`` double.

    Mirrors the adapter's ordering (created_at DESC, id ASC) and paging
    contract. Every WRITE method raises — reconciliation is read-only by
    design (APScheduler is execution only; next_run_at is owned by the tick).
    """

    def __init__(self, records: list[ScheduleRecord] | None = None) -> None:
        self._records = {r.schedule_key: r for r in (records or [])}
        self.write_calls: list[str] = []

    def _items(self, *, is_active: bool | None, schedule_type: str | None) -> list[ScheduleRecord]:
        items = [
            r
            for r in self._records.values()
            if (is_active is None or r.is_active == is_active)
            and (schedule_type is None or r.schedule_type == schedule_type)
        ]
        items.sort(
            key=lambda r: (r.created_at or datetime.min.replace(tzinfo=timezone.utc), str(r.id)),
            reverse=True,  # created_at DESC
        )
        return items

    async def list_system(
        self,
        *,
        is_active: bool | None = None,
        schedule_type: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Page[ScheduleRecord]:
        items = self._items(is_active=is_active, schedule_type=schedule_type)
        return Page(items=items[offset : offset + limit], total=len(items), limit=limit, offset=offset)

    async def get(self, schedule_id: object) -> ScheduleRecord | None:
        return next((r for r in self._records.values() if r.id == schedule_id), None)

    async def get_by_key(self, schedule_key: str) -> ScheduleRecord | None:
        return self._records.get(schedule_key)

    async def list_active_due(
        self, *, now: datetime, limit: int = 100
    ) -> list[ScheduleRecord]:
        return [
            r
            for r in self._records.values()
            if r.is_active and r.next_run_at is not None and r.next_run_at <= now
        ][:limit]

    async def _write(self, name: str) -> None:
        self.write_calls.append(name)
        raise AssertionError(f"ScheduleReconciler must never write ({name}): APScheduler is execution only")

    async def update_next_run_at(self, *a: object, **k: object) -> ScheduleRecord:
        await self._write("update_next_run_at")
        raise AssertionError  # pragma: no cover

    async def set_active(self, *a: object, **k: object) -> ScheduleRecord:
        await self._write("set_active")
        raise AssertionError  # pragma: no cover

    async def touch_heartbeat(self, *a: object, **k: object) -> ScheduleRecord:
        await self._write("touch_heartbeat")
        raise AssertionError  # pragma: no cover

    async def create(self, *a: object, **k: object) -> ScheduleRecord:
        await self._write("create")
        raise AssertionError  # pragma: no cover

    def set(self, record: ScheduleRecord) -> None:
        """Test seam: (re)place a canonical row."""
        self._records[record.schedule_key] = record

    def drop(self, schedule_key: str) -> None:
        """Test seam: delete a canonical row (manual delete — config rows are
        normally kept, but the reconciler must converge when one is gone)."""
        self._records.pop(schedule_key, None)


def make_record(**overrides: object) -> ScheduleRecord:
    base: dict[str, object] = dict(
        id=uuid4(),
        schedule_key="test.interval",
        schedule_type="INTERVAL",
        handler="test.handler",
        cron_expression=None,
        interval_seconds=300,
        next_run_at=datetime(2026, 8, 7, 13, 0, tzinfo=timezone.utc),
        last_run_at=None,
        is_active=True,
        created_at=datetime(2026, 8, 1, 0, 0, tzinfo=timezone.utc),
        updated_at=datetime(2026, 8, 1, 0, 0, tzinfo=timezone.utc),
    )
    base.update(overrides)
    return ScheduleRecord(**base)


async def _spy_handler(request: ScheduleFireRequest) -> None:  # replaced per-test
    pass


def _spy_registry(fired: list[str]) -> dict[str, object]:
    async def spy(request: ScheduleFireRequest) -> None:
        fired.append(request.schedule_key)

    return {"test.handler": spy}


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def scheduler() -> AsyncIOScheduler:  # noqa: ANN201 - pytest generator fixture
    sched = AsyncIOScheduler(timezone=timezone.utc)
    yield sched
    if sched.running:
        sched.shutdown(wait=False)


@pytest.fixture
def clock() -> FixedClock:
    return FixedClock()


def build_reconciler(
    *,
    records: list[ScheduleRecord] | None = None,
    scheduler: AsyncIOScheduler,
    clock: FixedClock | None = None,
    registry: dict[str, object] | None = None,
    policy: SchedulerPolicy | None = None,
) -> tuple[ScheduleReconciler, FakeScheduleRepository]:
    repo = FakeScheduleRepository(records)
    fired: list[str] = []
    reconciler = ScheduleReconciler(
        repository=repo,
        scheduler=scheduler,
        policy=policy,
        handler_registry=registry if registry is not None else _spy_registry(fired),
        clock=clock or FixedClock(),
    )
    return reconciler, repo


# ---------------------------------------------------------------------------
# Reconciler: registration / idempotency / convergence
# ---------------------------------------------------------------------------


async def test_empty_canonical_produces_no_local_jobs(scheduler: AsyncIOScheduler) -> None:
    reconciler, _repo = build_reconciler(scheduler=scheduler)
    result = await reconciler.reconcile()
    assert result == ReconcileResult(active_system_total=0)
    assert scheduler.get_jobs() == []


async def test_active_interval_schedule_registers_local_job(scheduler: AsyncIOScheduler) -> None:
    record = make_record(schedule_key="backup.daily", interval_seconds=300)
    reconciler, _repo = build_reconciler(records=[record], scheduler=scheduler)
    result = await reconciler.reconcile()

    assert result.added == 1 and result.active_system_total == 1
    job = scheduler.get_job(local_job_id("backup.daily"))
    assert job is not None
    assert job.id == f"{LOCAL_JOB_ID_PREFIX}:backup.daily"  # deterministic namespace
    assert isinstance(job.trigger, IntervalTrigger)
    assert job.trigger.interval == timedelta(seconds=300)
    assert job.next_run_time == record.next_run_at  # mirrored from the canonical row
    assert job.misfire_grace_time == 300
    assert job.coalesce is True
    assert job.max_instances == 1
    assert isinstance(job.args[0], ScheduleFireRequest)
    assert job.args[0].schedule_key == "backup.daily"
    assert job.args[0].next_run_at == record.next_run_at


async def test_active_cron_schedule_registers_crontrigger(scheduler: AsyncIOScheduler) -> None:
    record = make_record(
        schedule_key="report.daily",
        schedule_type="CRON",
        cron_expression="0 9 * * *",
        interval_seconds=None,
        next_run_at=datetime(2026, 8, 8, 9, 0, tzinfo=timezone.utc),
    )
    reconciler, _repo = build_reconciler(records=[record], scheduler=scheduler)
    await reconciler.reconcile()

    job = scheduler.get_job(local_job_id("report.daily"))
    assert job is not None
    assert isinstance(job.trigger, CronTrigger)
    assert job.next_run_time == datetime(2026, 8, 8, 9, 0, tzinfo=timezone.utc)


async def test_active_once_schedule_registers_datetrigger(scheduler: AsyncIOScheduler) -> None:
    run_at = datetime(2026, 8, 8, 9, 0, tzinfo=timezone.utc)
    record = make_record(
        schedule_key="oneoff.maintenance",
        schedule_type="ONCE",
        interval_seconds=None,
        next_run_at=run_at,
    )
    reconciler, _repo = build_reconciler(records=[record], scheduler=scheduler)
    await reconciler.reconcile()

    job = scheduler.get_job(local_job_id("oneoff.maintenance"))
    assert job is not None
    assert isinstance(job.trigger, DateTrigger)
    assert job.trigger.run_date == run_at
    assert job.next_run_time == run_at


async def test_repeated_reconciliation_is_idempotent(scheduler: AsyncIOScheduler) -> None:
    records = [
        make_record(schedule_key="a.interval", interval_seconds=300),
        make_record(schedule_key="b.cron", schedule_type="CRON", cron_expression="0 9 * * *", interval_seconds=None),
    ]
    reconciler, _repo = build_reconciler(records=records, scheduler=scheduler)

    first = await reconciler.reconcile()
    second = await reconciler.reconcile()

    assert first.added == 2
    assert second.added == 0 and second.updated == 0 and second.removed == 0
    assert len(scheduler.get_jobs()) == 2  # no duplicates


async def test_changed_interval_updates_local_job(scheduler: AsyncIOScheduler) -> None:
    record = make_record(schedule_key="backup.daily", interval_seconds=300)
    reconciler, repo = build_reconciler(records=[record], scheduler=scheduler)
    await reconciler.reconcile()
    existing = scheduler.get_job(local_job_id("backup.daily"))
    assert existing is not None
    assert existing.trigger.interval == timedelta(seconds=300)

    repo.set(make_record(schedule_key="backup.daily", interval_seconds=900, id=record.id))
    result = await reconciler.reconcile()

    assert result.updated == 1 and result.added == 0 and result.removed == 0
    job = scheduler.get_job(local_job_id("backup.daily"))
    assert job is not None
    assert job.trigger.interval == timedelta(seconds=900)
    assert len(scheduler.get_jobs()) == 1  # replaced, not duplicated


async def test_changed_next_run_at_updates_local_job(scheduler: AsyncIOScheduler) -> None:
    record = make_record(schedule_key="backup.daily", interval_seconds=300)
    reconciler, repo = build_reconciler(records=[record], scheduler=scheduler)
    await reconciler.reconcile()

    moved = make_record(
        schedule_key="backup.daily",
        interval_seconds=300,
        next_run_at=datetime(2026, 8, 7, 18, 0, tzinfo=timezone.utc),
        id=record.id,
    )
    repo.set(moved)
    result = await reconciler.reconcile()

    assert result.updated == 1
    job = scheduler.get_job(local_job_id("backup.daily"))
    assert job is not None
    assert job.next_run_time == moved.next_run_at


async def test_changed_cron_expression_updates_local_job(scheduler: AsyncIOScheduler) -> None:
    record = make_record(
        schedule_key="report.daily", schedule_type="CRON", cron_expression="0 9 * * *", interval_seconds=None
    )
    reconciler, repo = build_reconciler(records=[record], scheduler=scheduler)
    await reconciler.reconcile()

    repo.set(
        make_record(
            schedule_key="report.daily",
            schedule_type="CRON",
            cron_expression="30 10 * * *",
            interval_seconds=None,
            id=record.id,
        )
    )
    result = await reconciler.reconcile()
    assert result.updated == 1


async def test_paused_schedule_removes_local_job(scheduler: AsyncIOScheduler) -> None:
    record = make_record(schedule_key="backup.daily", interval_seconds=300)
    reconciler, repo = build_reconciler(records=[record], scheduler=scheduler)
    await reconciler.reconcile()
    assert len(scheduler.get_jobs()) == 1

    repo.set(make_record(schedule_key="backup.daily", interval_seconds=300, is_active=False, id=record.id))
    result = await reconciler.reconcile()

    assert result.removed == 1
    assert scheduler.get_job(local_job_id("backup.daily")) is None
    assert scheduler.get_jobs() == []


async def test_inactive_cancelled_schedule_removes_local_job(scheduler: AsyncIOScheduler) -> None:
    """Model reality: ACTIVE ↔ PAUSED/INACTIVE via is_active (no terminal
    CANCELLED state, freeze §4.6) — an inactive row is not in the active load
    set, so its local job is removed and never re-added."""
    record = make_record(schedule_key="legacy.scan", interval_seconds=300)
    reconciler, repo = build_reconciler(records=[record], scheduler=scheduler)
    await reconciler.reconcile()
    assert scheduler.get_job(local_job_id("legacy.scan")) is not None

    repo.set(
        make_record(
            schedule_key="legacy.scan", interval_seconds=300, is_active=False, next_run_at=None, id=record.id
        )
    )
    result = await reconciler.reconcile()

    assert result.removed == 1
    assert scheduler.get_job(local_job_id("legacy.scan")) is None
    again = await reconciler.reconcile()  # stays gone — idempotent
    assert again.removed == 0 and again.added == 0


async def test_missing_canonical_removes_stale_local_job(scheduler: AsyncIOScheduler) -> None:
    record = make_record(schedule_key="vanished.scan", interval_seconds=300)
    reconciler, repo = build_reconciler(records=[record], scheduler=scheduler)
    await reconciler.reconcile()
    assert scheduler.get_job(local_job_id("vanished.scan")) is not None

    repo.drop("vanished.scan")  # row deleted out-of-band
    result = await reconciler.reconcile()

    assert result.removed == 1
    assert scheduler.get_job(local_job_id("vanished.scan")) is None


async def test_once_exhausted_beyond_grace_skipped_and_removed(scheduler: AsyncIOScheduler) -> None:
    stale_run = FIXED_NOW - timedelta(hours=2)  # 2h ago >> 300 s grace
    record = make_record(
        schedule_key="oneoff.stale",
        schedule_type="ONCE",
        interval_seconds=None,
        next_run_at=stale_run,
    )
    reconciler, _repo = build_reconciler(records=[record], scheduler=scheduler)

    result = await reconciler.reconcile()
    assert result.skipped == 1 and result.added == 0
    assert scheduler.get_job(local_job_id("oneoff.stale")) is None


async def test_once_within_grace_is_registered(scheduler: AsyncIOScheduler) -> None:
    recent_run = FIXED_NOW - timedelta(seconds=60)  # within 300 s grace → late fire allowed
    record = make_record(
        schedule_key="oneoff.recent",
        schedule_type="ONCE",
        interval_seconds=None,
        next_run_at=recent_run,
    )
    reconciler, _repo = build_reconciler(records=[record], scheduler=scheduler)
    result = await reconciler.reconcile()
    assert result.added == 1
    job = scheduler.get_job(local_job_id("oneoff.recent"))
    assert job is not None
    assert job.next_run_time == recent_run


# ---------------------------------------------------------------------------
# Allowlist / scope
# ---------------------------------------------------------------------------


async def test_unknown_handler_rejected_not_scheduled(scheduler: AsyncIOScheduler) -> None:
    record = make_record(schedule_key="rogue.scan", handler="not.registered", interval_seconds=300)
    reconciler, _repo = build_reconciler(records=[record], scheduler=scheduler)

    result = await reconciler.reconcile()

    assert result.rejected == 1 and result.added == 0
    assert scheduler.get_job(local_job_id("rogue.scan")) is None
    assert result.problems == (("rogue.scan", result.problems[0][1]),)  # key recorded with a reason


async def test_handler_removed_from_allowlist_removes_local_job(scheduler: AsyncIOScheduler) -> None:
    record = make_record(schedule_key="deprecated.scan", interval_seconds=300)
    reconciler, _repo = build_reconciler(records=[record], scheduler=scheduler)
    await reconciler.reconcile()
    assert scheduler.get_job(local_job_id("deprecated.scan")) is not None

    reconciler._registry = {}  # simulate S5c wiring change: handler no longer allowed
    result = await reconciler.reconcile()

    assert result.rejected == 1 and result.removed == 1
    assert scheduler.get_job(local_job_id("deprecated.scan")) is None


async def test_system_scope_namespace_and_unrelated_jobs_untouched(scheduler: AsyncIOScheduler) -> None:
    record = make_record(schedule_key="system.scan", interval_seconds=300)
    reconciler, _repo = build_reconciler(records=[record], scheduler=scheduler)

    # A pre-existing job OUTSIDE the reconciler's namespace (e.g. legacy
    # SystemJob, future tenant scope) must never be removed or modified.
    async def other_handler(req: ScheduleFireRequest) -> None:
        pass

    scheduler.add_job(
        other_handler, IntervalTrigger(seconds=60, timezone=timezone.utc),
        id="system_job:legacy-1", args=["legacy"],
    )

    result = await reconciler.reconcile()

    assert scheduler.get_job("system_job:legacy-1") is not None
    assert scheduler.get_job(local_job_id("system.scan")) is not None
    assert result.removed == 0
    assert is_local_job_id(local_job_id("system.scan"))
    assert not is_local_job_id("system_job:legacy-1")
    # Deterministic id mapping
    assert local_job_id("x.y") == "automation:schedule:system:x.y"
    assert local_job_id("x.y") == local_job_id("x.y")


async def test_invalid_cron_expression_rejected_not_fatal(scheduler: AsyncIOScheduler) -> None:
    good = make_record(schedule_key="good.scan", interval_seconds=300)
    bad = make_record(
        schedule_key="bad.cron",
        schedule_type="CRON",
        cron_expression="not a cron",
        interval_seconds=None,
    )
    reconciler, _repo = build_reconciler(records=[good, bad], scheduler=scheduler)

    result = await reconciler.reconcile()

    assert result.added == 1  # the good schedule still lands
    assert result.rejected == 1
    assert scheduler.get_job(local_job_id("bad.cron")) is None
    assert scheduler.get_job(local_job_id("good.scan")) is not None


# ---------------------------------------------------------------------------
# next_run_at consistency / UTC / determinism
# ---------------------------------------------------------------------------


async def test_next_run_at_never_written_by_reconciler(scheduler: AsyncIOScheduler) -> None:
    record = make_record(schedule_key="backup.daily", interval_seconds=300)
    reconciler, repo = build_reconciler(records=[record], scheduler=scheduler)
    await reconciler.reconcile()
    await reconciler.reconcile()

    assert repo.write_calls == []  # no update_next_run_at / set_active / touch_heartbeat
    assert repo._records["backup.daily"].next_run_at == record.next_run_at


async def test_utc_enforced_everywhere() -> None:
    # Policy is UTC by documented default (I18).
    assert SchedulerPolicy().timezone == timezone.utc
    # A naive next_run_at cannot even enter the canonical read model.
    with pytest.raises(ValueError):
        make_record(next_run_at=datetime(2026, 8, 7, 13, 0))
    # The fire request re-validates awareness independently of the record.
    with pytest.raises(ValueError):
        ScheduleFireRequest(
            schedule_key="k", schedule_type="INTERVAL", handler="h",
            next_run_at=datetime(2026, 8, 7, 13, 0), last_run_at=None,
        )


async def test_reconcile_pages_through_all_active_schedules(scheduler: AsyncIOScheduler) -> None:
    # > MAX_PAGE_SIZE (200) active rows → the paged load must see every row,
    # not just the first page (a reconcile is a full restore, I21a).
    records = [
        make_record(schedule_key=f"bulk.{i:03d}", interval_seconds=300 + i)
        for i in range(250)
    ]
    reconciler, _repo = build_reconciler(records=records, scheduler=scheduler)

    result = await reconciler.reconcile()

    assert result.added == 250
    assert result.active_system_total == 250
    assert len(scheduler.get_jobs()) == 250


async def test_combined_reconcile_counts(scheduler: AsyncIOScheduler) -> None:
    a = make_record(schedule_key="a.interval", interval_seconds=300)
    b = make_record(
        schedule_key="b.cron", schedule_type="CRON", cron_expression="0 9 * * *", interval_seconds=None
    )
    c = make_record(
        schedule_key="c.once", schedule_type="ONCE", interval_seconds=None,
        next_run_at=FIXED_NOW + timedelta(days=1),
    )
    d = make_record(schedule_key="d.rogue", handler="not.registered", interval_seconds=300)
    e = make_record(
        schedule_key="e.stale", schedule_type="ONCE", interval_seconds=None,
        next_run_at=FIXED_NOW - timedelta(hours=1),
    )
    reconciler, repo = build_reconciler(records=[a, b, c, d, e], scheduler=scheduler)

    first = await reconciler.reconcile()
    assert (first.added, first.rejected, first.skipped) == (3, 1, 1)
    assert first.active_system_total == 5

    # a unchanged, b changed, c paused, d still rogue, e still stale
    repo.set(
        make_record(
            schedule_key="b.cron", schedule_type="CRON", cron_expression="30 10 * * *",
            interval_seconds=None, id=b.id,
        )
    )
    repo.set(make_record(schedule_key="c.once", schedule_type="ONCE", interval_seconds=None,
                         next_run_at=FIXED_NOW + timedelta(days=1), is_active=False, id=c.id))
    second = await reconciler.reconcile()

    assert (second.added, second.updated, second.removed, second.rejected, second.skipped) == (0, 1, 1, 1, 1)
    assert len(scheduler.get_jobs()) == 2  # a.interval + b.cron


# ---------------------------------------------------------------------------
# Port usage: repository protocol, no ORM
# ---------------------------------------------------------------------------


def test_repository_port_structural_compat() -> None:
    assert isinstance(FakeScheduleRepository(), AutomationScheduleRepository)


def test_reconciler_uses_repository_port_not_orm() -> None:
    """Grep-invariant: reconciliation.py imports NO SQLAlchemy / ORM models —
    the reconciler talks to the repository port only."""
    src = Path("backend/services/automation/reconciliation.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    imported: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.extend(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.append(node.module or "")
    assert not any("sqlalchemy" in m or m.startswith("backend.models") for m in imported)
    assert any("backend.services.automation.repositories" in m for m in imported)


def test_real_asyncscheduler_satisfies_job_scheduler_seam(scheduler: AsyncIOScheduler) -> None:
    assert isinstance(scheduler, JobScheduler)


# ---------------------------------------------------------------------------
# Runtime integration: leadership-gated reconciliation (S5b)
# ---------------------------------------------------------------------------


class _FakeLockState:
    def __init__(self) -> None:
        self.holder: str | None = None


class _FakeAdvisoryLock:
    """Minimal non-blocking advisory lock double (leader election S5a)."""

    def __init__(self, *, lock_key: int = 424242, state: _FakeLockState | None = None) -> None:
        self.lock_key = lock_key
        self.state = state or _FakeLockState()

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
        self.state.holder = None

    async def close(self) -> None:
        pass


def _leader_election(*, free: bool) -> LeaderElection:
    state = _FakeLockState()
    if not free:
        state.holder = "other-worker"
    return LeaderElection(_FakeAdvisoryLock(state=state), lock_key=424242)


async def test_reconcile_now_disabled_flags_noop(scheduler: AsyncIOScheduler) -> None:
    reconciler, _repo = build_reconciler(
        records=[make_record(schedule_key="x", interval_seconds=300)], scheduler=scheduler
    )
    runtime = AutomationSchedulerRuntime(reconciler=reconciler)  # default flags OFF
    assert await runtime.reconcile_now() is None
    assert scheduler.get_jobs() == []


async def test_reconcile_now_follower_noop(scheduler: AsyncIOScheduler) -> None:
    reconciler, _repo = build_reconciler(
        records=[make_record(schedule_key="x", interval_seconds=300)], scheduler=scheduler
    )
    election = _leader_election(free=False)
    runtime = AutomationSchedulerRuntime(
        leader_election=election,
        reconciler=reconciler,
        flags=SchedulerFeatureFlags(scheduler_enabled=True, leader_election_enabled=True),
    )
    await runtime.acquire()
    await election.tick()  # deterministic: contended → FOLLOWER
    assert runtime.is_leader is False
    assert await runtime.reconcile_now() is None
    assert scheduler.get_jobs() == []
    await runtime.release()


async def test_reconcile_now_leader_delegates(scheduler: AsyncIOScheduler) -> None:
    record = make_record(schedule_key="x", interval_seconds=300)
    reconciler, _repo = build_reconciler(records=[record], scheduler=scheduler)
    election = _leader_election(free=True)
    runtime = AutomationSchedulerRuntime(
        leader_election=election,
        reconciler=reconciler,
        flags=SchedulerFeatureFlags(scheduler_enabled=True, leader_election_enabled=True),
    )
    await runtime.acquire()
    await election.tick()  # free lock → LEADER
    assert runtime.is_leader is True

    result = await runtime.reconcile_now()

    assert result is not None and result.added == 1
    assert scheduler.get_job(local_job_id("x")) is not None
    await runtime.release()


async def test_reconcile_loop_runs_while_leader_and_stops_on_release(scheduler: AsyncIOScheduler) -> None:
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
    runtime = AutomationSchedulerRuntime(
        leader_election=election,
        reconciler=spy,  # type: ignore[arg-type]  # duck-typed spy
        flags=SchedulerFeatureFlags(scheduler_enabled=True, leader_election_enabled=True),
        reconcile_interval_seconds=0.02,
    )
    await runtime.acquire()
    await asyncio.wait_for(spy.first_call.wait(), timeout=2.0)  # leadership acquisition pass (I21a)
    assert spy.calls >= 1

    await runtime.release()
    assert runtime._reconcile_task is None  # loop stopped
    calls_at_release = spy.calls
    await asyncio.sleep(0.08)  # several intervals would have fired if the loop were alive
    assert spy.calls == calls_at_release


async def test_reconcile_loop_skips_when_follower(scheduler: AsyncIOScheduler) -> None:
    class SpyReconciler:
        def __init__(self) -> None:
            self.calls = 0

        async def reconcile(self) -> ReconcileResult:
            self.calls += 1
            return ReconcileResult()

    spy = SpyReconciler()
    election = _leader_election(free=False)  # lock held elsewhere
    runtime = AutomationSchedulerRuntime(
        leader_election=election,
        reconciler=spy,  # type: ignore[arg-type]
        flags=SchedulerFeatureFlags(scheduler_enabled=True, leader_election_enabled=True),
        reconcile_interval_seconds=0.02,
    )
    await runtime.acquire()
    await asyncio.sleep(0.08)  # several loop iterations, all follower
    assert spy.calls == 0  # never reconcile on a follower (S2)
    await runtime.release()
