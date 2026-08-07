"""AutomationSchedulerRuntime skeleton (S5a) — constructible WITHOUT starting.

This slice deliberately does NOT bootstrap APScheduler, register jobs, or
dispatch anything — those land in S5b (job registry / tick) and S5c (APScheduler
integration). Here the runtime only exposes the leadership surface
(``acquire`` / ``observe`` / ``lose`` / ``release``) behind feature flags:

- ``scheduler_enabled``          — ``AUTOMATION_SCHEDULER_ENABLED`` (plan §15,
                                  exists since S1; False by default)
- ``leader_election_enabled``    — ``AUTOMATION_SCHEDULER_LEADER_ELECTION_ENABLED``
                                  (new in S5a; False by default)

Rules:
- The runtime is ALWAYS constructible without starting (production wiring,
  tests, disabled deployments).
- Leader election does NOT start unless BOTH flags are on.
- ``acquire()`` with disabled flags is a documented no-op (the scheduler stays
  down — rollback = flip the flag, per plan §15).
"""

from __future__ import annotations

from dataclasses import dataclass

from backend.services.automation.leadership import (
    LeaderElection,
    LeadershipSnapshot,
    WorkerId,
)


@dataclass(frozen=True, slots=True)
class SchedulerFeatureFlags:
    """Plan §15 scheduler flags — all defaults OFF (safe)."""

    scheduler_enabled: bool = False
    leader_election_enabled: bool = False


class AutomationSchedulerRuntime:
    """Minimal scheduler runtime facade (S5a skeleton).

    Constructed without side effects; nothing starts until ``acquire()`` is
    called with both feature flags enabled. S5b will attach job registration
    and tick dispatch to this runtime; S5c will bootstrap APScheduler here.
    """

    def __init__(
        self,
        *,
        leader_election: LeaderElection | None = None,
        worker_id: WorkerId | None = None,
        flags: SchedulerFeatureFlags | None = None,
    ) -> None:
        self._election = leader_election
        self._worker_id = worker_id or WorkerId.generate()
        self._flags = flags or SchedulerFeatureFlags()
        self._started = False

    # ------------------------------------------------------------------ #
    # leadership surface (S5a)                                          #
    # ------------------------------------------------------------------ #

    async def acquire(self) -> None:
        """Start leader election — ONLY if scheduler AND election flags are on.

        Disabled flags → documented no-op: the runtime stays constructed but
        inert (the scheduler is off; flip the env flag to enable, plan §15).
        """
        if not self._flags.scheduler_enabled or not self._flags.leader_election_enabled:
            return
        if self._election is None:
            raise RuntimeError("leader election enabled but no LeaderElection wired")
        await self._election.start()
        self._started = True

    def observe(self) -> LeadershipSnapshot | None:
        """Current leadership record (None when no election is wired)."""
        return self._election.snapshot() if self._election is not None else None

    async def lose(self) -> None:
        """Force leadership loss (ops): release the lock, re-contend."""
        if self._election is not None:
            await self._election.lose()

    async def release(self) -> None:
        """Graceful shutdown: explicit unlock, STOPPED. Idempotent."""
        if self._election is not None:
            await self._election.stop()
        self._started = False

    # ------------------------------------------------------------------ #
    # read-only state                                                   #
    # ------------------------------------------------------------------ #

    @property
    def is_leader(self) -> bool:
        return bool(self._election is not None and self._election.is_leader)

    @property
    def started(self) -> bool:
        return self._started

    @property
    def worker_id(self) -> WorkerId:
        return self._worker_id

    @property
    def flags(self) -> SchedulerFeatureFlags:
        return self._flags
