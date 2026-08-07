"""Schedule reconciliation (S5b) — canonical ``automation_schedules`` → local APScheduler jobs.

The canonical table is the SOURCE OF TRUTH for periodic execution (freeze
I21/I21a); APScheduler's in-memory jobstore is EXECUTION ONLY, never truth.
``ScheduleReconciler`` restores the local job set from the canonical rows at
startup / leadership acquisition and keeps it converged while the worker is
leader (freeze S3/I21a, plan §5.5, plan P5):

- loads ACTIVE system schedules through the repository PORT
  (``AutomationScheduleRepository`` — never the ORM directly);
- registers missing local jobs with a DETERMINISTIC job id derived from the
  canonical ``schedule_key`` (``local_job_id``);
- updates changed jobs (trigger / ``next_run_at`` drift);
- removes local jobs whose canonical row is paused / inactive / missing
  (including exhausted one-shot schedules);
- REJECTS schedules whose ``handler`` is not in the allowlist registry and
  schedules whose trigger cannot be built (invalid cron, zero interval).

Idempotent by construction: reconciling twice over the same canonical state is
a no-op (added 0 / updated 0 / removed 0). ``next_run_at`` is NEVER written by
the reconciler — it is read from the persisted row and mirrored onto the local
job; the tick (S5c/S5d) owns recomputation (M8 coalesce).

System-only by construction (O6): ``automation_schedules`` has NO
``organization_id`` column, so tenant schedules are not representable and the
reconciler has no org dimension anywhere. When a future migration adds the
column, tenant support MUST arrive as a SEPARATE repository path
(``list_tenant``) AND a SEPARATE reconciler scope (job-id namespace
``automation:schedule:tenant:{org}:{key}``) — never a shared unscoped list
(strict-scope model, freeze §4.6 review ruling).

APScheduler runtime policy (documented; see ``SchedulerPolicy``):

- **Class** — ``AsyncIOScheduler`` (in-process, asyncio). The whole automation
  runtime is async end-to-end (async repository, async leader election, async
  dispatch); a threaded ``BackgroundScheduler`` would either block the event
  loop or require bridge plumbing. Same family as the legacy SystemJob
  scheduler (``backend/core/scheduler.py``).
- **Executor model** — a single default ``AsyncIOExecutor``; worker count 1
  (the event loop itself). Jobs run as asyncio tasks; concurrency is governed
  by the loop and ``max_instances`` (below) prevents self-overlap.
- **Timezone** — UTC (I18). Every datetime crossing the reconciler boundary is
  aware UTC; naive values are rejected (``require_utc_aware``).
- **misfire_grace_time** — 300 s (plan §9: kept at 300 for SystemJob
  compatibility; scan-based tick correctness does NOT depend on it).
- **coalesce** — True: a recurring schedule gets at most ONE catch-up run
  after downtime (plan §9); skipped intervals are never backfilled.
- **max_instances** — 1: a schedule never runs concurrently with itself.
  Duplicate-work prevention ACROSS workers is the claiming layer (I20), not
  this flag.
- **Startup phase** — jobs are registered (reconcile) with an explicit
  ``next_run_time`` taken from the canonical row (I21a restore); the
  scheduler's ``start()`` then begins firing from those anchors.
- **Shutdown behavior** — ``AutomationSchedulerRuntime.release()`` stops the
  reconcile loop and releases leadership FIRST, then the scheduler is shut
  down with ``shutdown(wait=False)`` (legacy ``core/scheduler.py``
  convention): in-flight fires are abandoned, and the next boot's restore is
  idempotent (jobs are re-registered from the canonical table, never resumed
  from a persisted jobstore).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone, tzinfo
from typing import Protocol, runtime_checkable

from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.date import DateTrigger
from apscheduler.triggers.interval import IntervalTrigger

from backend.services.automation.domain.primitives import require_utc_aware
from backend.services.automation.ports import Clock, UTCClock
from backend.services.automation.repositories import (
    MAX_PAGE_SIZE,
    AutomationScheduleRepository,
    Page,
    ScheduleRecord,
)

# ---------------------------------------------------------------------------
# Deterministic local job ids (I21a restore)
# ---------------------------------------------------------------------------

#: Local-job-id namespace for SYSTEM schedules (O6 — system-wide by design).
#: A future tenant scope gets its own namespace
#: (``automation:schedule:tenant:{org}:{key}``) — never a shared prefix.
LOCAL_JOB_ID_PREFIX = "automation:schedule:system"


def local_job_id(schedule_key: str) -> str:
    """Deterministic APScheduler job id for a canonical schedule (I21a).

    Identical inputs → identical id in every process (schedule_key is UNIQUE
    in the canonical table), so reconciliation is idempotent and a restart
    restores exactly the same local job set.
    """
    return f"{LOCAL_JOB_ID_PREFIX}:{schedule_key}"


def is_local_job_id(job_id: str) -> bool:
    """True when the APScheduler job id belongs to THIS reconciler's namespace."""
    return job_id.startswith(f"{LOCAL_JOB_ID_PREFIX}:")


# ---------------------------------------------------------------------------
# Handler registry (allowlist) — dispatch callbacks are wired in S5c
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ScheduleFireRequest:
    """Deterministic dispatch request handed to the registry handler on fire.

    Carries everything a handler needs to route the fire without re-reading
    the canonical row: the schedule identity, the trigger kind, the handler
    name, and the persisted ``next_run_at``/``last_run_at`` (I21b heartbeat
    read model). S5c wires the real dispatch callbacks; the request contract
    is frozen here so the reconciler and the dispatch layer evolve together.

    All datetimes are aware UTC (I18); naive values are rejected.
    """

    schedule_key: str
    schedule_type: str
    handler: str
    next_run_at: datetime | None
    last_run_at: datetime | None

    def __post_init__(self) -> None:
        for what in ("next_run_at", "last_run_at"):
            value = getattr(self, what)
            if value is not None:
                object.__setattr__(self, what, require_utc_aware(value, what=what))


#: A registered schedule handler: async callback receiving the fire request.
ScheduleHandler = Callable[[ScheduleFireRequest], Awaitable[None]]

#: Allowlist registry: handler name → fire callback. INTENTIONALLY EMPTY in
#: S5b — real dispatch callbacks are wired in S5c (and SLA scanning lands in
#: S5d/S6). Until a handler is registered, schedules naming it are REJECTED by
#: reconciliation (never scheduled against a callback that does not exist).
SCHEDULE_HANDLER_REGISTRY: dict[str, ScheduleHandler] = {}


# ---------------------------------------------------------------------------
# Documented APScheduler policy
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SchedulerPolicy:
    """The ONLY scheduler knobs reconciliation uses (documented in module docstring).

    Defaults are the frozen plan values: UTC (I18), misfire grace 300 s
    (plan §9), coalesce True for recurring schedules, max_instances 1.
    """

    timezone: tzinfo = timezone.utc
    misfire_grace_time: int = 300
    coalesce: bool = True
    max_instances: int = 1


# ---------------------------------------------------------------------------
# Result / scheduler seam
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ReconcileResult:
    """One reconciliation pass — deterministic, testable report."""

    added: int = 0  # local jobs created
    updated: int = 0  # local jobs rescheduled (trigger / next_run_at)
    removed: int = 0  # stale local jobs removed (paused/inactive/missing)
    rejected: int = 0  # canonical rows not schedulable (handler allowlist / bad trigger)
    skipped: int = 0  # unrunnable rows (ONCE without run time / exhausted)
    active_system_total: int = 0  # active system schedules seen (I21a restore scope)
    problems: tuple[tuple[str, str], ...] = ()  # (schedule_key, reason) for rejected rows


@runtime_checkable
class JobScheduler(Protocol):
    """Structural seam over APScheduler — the subset the scheduler layers use.

    The real ``AsyncIOScheduler`` satisfies this by construction (unit tests
    run against the real, unstarted scheduler). The reconciler uses only the
    read/add/remove surface and NEVER starts or shuts the scheduler down; the
    runtime (S5c) owns the lifecycle — ``start()`` (on leadership
    acquisition, after the first reconcile anchors the jobs) and
    ``shutdown(wait=False)`` (graceful stop; in-flight fires abandoned, the
    next boot restores from the canonical table).
    """

    def get_jobs(self) -> list[object]: ...
    def get_job(self, job_id: str) -> object | None: ...
    def add_job(
        self,
        func: Callable[..., Awaitable[None]],
        trigger: object | None = None,
        *,
        id: str | None = None,
        name: str | None = None,
        args: Sequence[object] | None = None,
        next_run_time: datetime | None = None,
        misfire_grace_time: int | None = None,
        coalesce: bool | None = None,
        max_instances: int | None = None,
        replace_existing: bool = False,
        **kwargs: object,
    ) -> object: ...
    def remove_job(self, job_id: str) -> None: ...
    def start(self) -> None: ...
    def shutdown(self, wait: bool = True) -> None: ...


# ---------------------------------------------------------------------------
# Trigger helpers
# ---------------------------------------------------------------------------


def _trigger_signature(trigger: object) -> tuple[object, ...]:
    """Deterministic comparable signature of an APScheduler trigger.

    Only the SEMANTIC parts are compared (never ``start_date``: APScheduler
    auto-stamps it with wall-clock now at construction, which would make two
    otherwise-identical triggers compare unequal across reconciles).
    """
    if isinstance(trigger, CronTrigger):
        # ``from_crontab`` expands to the same field set for the same
        # expression in every process — repr equality is deterministic.
        return ("cron", tuple(repr(f) for f in trigger.fields))
    if isinstance(trigger, IntervalTrigger):
        return ("interval", trigger.interval, str(trigger.timezone))
    if isinstance(trigger, DateTrigger):
        return ("date", trigger.run_date)
    return ("unknown", repr(trigger))


# ---------------------------------------------------------------------------
# Reconciler
# ---------------------------------------------------------------------------


class ScheduleReconciler:
    """Reconcile canonical ``automation_schedules`` into local APScheduler jobs.

    Args:
        repository: the ``AutomationScheduleRepository`` port (adapter is
            injected; the reconciler never touches the ORM directly).
        scheduler: the local ``JobScheduler`` seam (``AsyncIOScheduler``).
        policy: documented scheduler knobs (``SchedulerPolicy`` defaults).
        handler_registry: allowlist mapping handler name → async fire
            callback. Defaults to the module registry (empty until S5c wires
            dispatch).
        clock: aware-UTC clock (test seam); defaults to ``UTCClock``.
    """

    def __init__(
        self,
        *,
        repository: AutomationScheduleRepository,
        scheduler: JobScheduler,
        policy: SchedulerPolicy | None = None,
        handler_registry: Mapping[str, ScheduleHandler] | None = None,
        clock: Clock | None = None,
    ) -> None:
        self._repository = repository
        self._scheduler = scheduler
        self._policy = policy or SchedulerPolicy()
        self._registry = dict(handler_registry) if handler_registry is not None else dict(SCHEDULE_HANDLER_REGISTRY)
        self._clock = clock or UTCClock()

    @property
    def policy(self) -> SchedulerPolicy:
        return self._policy

    async def reconcile(self) -> ReconcileResult:
        """One full pass: canonical active set → converged local job set.

        Never raises for per-row problems (a bad schedule is reported in
        ``problems``, not fatal); only repository/scheduler-level failures
        propagate.
        """
        added = updated = removed = rejected = skipped = 0
        problems: list[tuple[str, str]] = []
        active_total = 0
        desired: dict[str, tuple[ScheduleHandler, object, datetime, ScheduleFireRequest]] = {}

        # 1) Load the FULL active canonical set through the repository port
        #    (paged — a reconcile must see every active row, not just page 1).
        offset = 0
        while True:
            page: Page[ScheduleRecord] = await self._repository.list_system(
                is_active=True, limit=MAX_PAGE_SIZE, offset=offset
            )
            if active_total == 0:
                active_total = page.total
            for record in page.items:
                try:
                    planned = self._plan(record)
                except ValueError as exc:
                    rejected += 1
                    problems.append((record.schedule_key, str(exc)))
                    continue
                if planned is None:
                    skipped += 1
                    continue
                job_id, handler, trigger, next_run, request = planned
                desired[job_id] = (handler, trigger, next_run, request)
            if not page.items or offset + len(page.items) >= active_total:
                break
            offset += len(page.items)

        # 2) Sync the local job set (our namespace only — other jobs are
        #    never touched).
        existing = {
            str(getattr(job, "id", "")): job
            for job in self._scheduler.get_jobs()
            if is_local_job_id(str(getattr(job, "id", "")))
        }
        for job_id, (handler, trigger, next_run, request) in desired.items():
            job = existing.pop(job_id, None)
            if job is None:
                self._add(job_id, handler, trigger, next_run, request)
                added += 1
            elif not self._matches(job, trigger, next_run):
                # remove-then-add: APScheduler DEFERS replace_existing for
                # pending jobs (stopped scheduler) and would queue a duplicate
                # instead of replacing — explicit remove first is correct in
                # both the stopped (startup restore) and running (periodic)
                # states.
                try:
                    self._scheduler.remove_job(job_id)
                except Exception:  # job already gone — add() below recreates it
                    pass
                self._add(job_id, handler, trigger, next_run, request)
                updated += 1
        for job_id in existing:
            try:
                self._scheduler.remove_job(job_id)
            except Exception:  # job already gone (fired & removed) — nothing to do
                pass
            removed += 1

        return ReconcileResult(
            added=added,
            updated=updated,
            removed=removed,
            rejected=rejected,
            skipped=skipped,
            active_system_total=active_total,
            problems=tuple(problems),
        )

    # ------------------------------------------------------------------ #
    # internals                                                          #
    # ------------------------------------------------------------------ #

    def _plan(
        self, record: ScheduleRecord
    ) -> tuple[str, ScheduleHandler, object, datetime, ScheduleFireRequest] | None:
        """Desired local job for one canonical row.

        Returns ``(job_id, handler, trigger, next_run_time, fire_request)``
        when the row is schedulable; ``None`` for unrunnable one-shots (ONCE
        without a run time, or exhausted beyond misfire grace); raises
        ``ValueError`` for allowlist / trigger-definition rejections (the
        caller records them as ``rejected`` and keeps going).
        """
        handler = self._registry.get(record.handler)
        if handler is None:
            raise ValueError(f"handler {record.handler!r} is not in the schedule handler allowlist (S5c wires dispatch)")

        now = self._clock.now()
        if record.schedule_type == "ONCE":
            run_date = record.next_run_at
            if run_date is None:
                return None  # nothing to schedule — no run time persisted
            if run_date < now - timedelta(seconds=self._policy.misfire_grace_time):
                return None  # exhausted — beyond misfire grace, never fire late
            trigger: object = DateTrigger(run_date=run_date, timezone=self._policy.timezone)
            next_run = run_date
        elif record.schedule_type == "CRON":
            trigger = CronTrigger.from_crontab(record.cron_expression, timezone=self._policy.timezone)
            next_run = record.next_run_at if record.next_run_at is not None else now
        elif record.schedule_type == "INTERVAL":
            trigger = IntervalTrigger(seconds=record.interval_seconds, timezone=self._policy.timezone)
            next_run = record.next_run_at if record.next_run_at is not None else now
        else:
            # Defensive — the DB CHECK + ScheduleRecord validation already
            # restrict schedule_type to CRON/INTERVAL/ONCE.
            raise ValueError(f"unsupported schedule_type {record.schedule_type!r}")

        request = ScheduleFireRequest(
            schedule_key=record.schedule_key,
            schedule_type=record.schedule_type,
            handler=record.handler,
            next_run_at=record.next_run_at,
            last_run_at=record.last_run_at,
        )
        return local_job_id(record.schedule_key), handler, trigger, next_run, request

    def _add(
        self,
        job_id: str,
        handler: ScheduleHandler,
        trigger: object,
        next_run: datetime,
        request: ScheduleFireRequest,
    ) -> None:
        self._scheduler.add_job(
            handler,
            trigger,
            id=job_id,
            name=f"schedule:{request.schedule_key}",
            args=[request],
            next_run_time=next_run,
            misfire_grace_time=self._policy.misfire_grace_time,
            coalesce=self._policy.coalesce,
            max_instances=self._policy.max_instances,
        )

    def _matches(self, job: object, trigger: object, next_run: datetime) -> bool:
        """True when the existing local job already matches the desired state."""
        return (
            getattr(job, "next_run_time", None) == next_run
            and _trigger_signature(getattr(job, "trigger", None)) == _trigger_signature(trigger)
        )
