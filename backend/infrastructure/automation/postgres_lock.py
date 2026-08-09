"""PostgreSQL session-level advisory lock adapter (S5a leader election).

Infrastructure layer (allowed to import SQLAlchemy). Implements the
``AdvisoryLock`` Protocol from ``backend/services/automation/leadership.py``
with REAL PostgreSQL semantics:

- **Dedicated long-lived connection** — a dedicated engine with ``NullPool``
  means ``connect()`` always yields a FRESH physical connection and closing it
  drops the PostgreSQL session. The application request pool
  (``backend.database.engine``) is NEVER used: scheduler leadership must not
  contend with request sessions, and request sessions must never accidentally
  hold the leader lock.
- **Session-level lock** (``pg_try_advisory_lock``), NOT transaction-scoped:
  the lock survives commit/rollback and is released only by explicit unlock
  (``pg_advisory_unlock``), connection close, or process death. This is the
  "persistent leadership" semantics the scheduler runtime needs (the per-tick
  ``pg_try_advisory_xact_lock`` from freeze S1 remains a separate layer).
- **Non-blocking acquire** (``pg_try_*``): a follower never blocks — it polls
  periodically with bounded backoff (orchestrated by ``LeaderElection``).
- **Connection health** = ``SELECT 1``: a dead connection means the session
  (and therefore the lock) is gone — PostgreSQL frees session-level advisory
  locks on disconnect automatically.

The engine runs in AUTOCOMMIT so no implicit transaction is ever left open on
the long-lived connection (session locks are unaffected by autocommit).
"""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine
from sqlalchemy.pool import NullPool

from backend.services.automation.leadership import (
    AdvisoryLock,
    ElectionSettings,
    LeaderElection,
    WorkerId,
    advisory_lock_key,
)


class PostgresSessionAdvisoryLock:
    """Session-level advisory lock on a dedicated long-lived PG connection.

    Args:
        url: async SQLAlchemy DSN (e.g. ``postgresql+asyncpg://…``).
        lock_key: stable bigint key (see ``advisory_lock_key``).
        connect_timeout_seconds: bound for one connection attempt (storm guard).
    """

    def __init__(self, url: str | URL, lock_key: int, *, connect_timeout_seconds: float = 5.0) -> None:
        self._url = url
        self._lock_key = lock_key
        self._engine = create_async_engine(
            url,
            poolclass=NullPool,
            isolation_level="AUTOCOMMIT",
            connect_args={"timeout": connect_timeout_seconds},
        )
        self._conn: AsyncConnection | None = None
        # Observability/counter for reconnect-storm assertions (S5a G4): the
        # number of physical connection attempts made by this adapter.
        self.connect_attempts = 0

    @property
    def lock_key(self) -> int:
        return self._lock_key

    async def ensure_connected(self) -> bool:
        """Open/reuse the dedicated connection. False on failure (no raise)."""
        if self._conn is not None and not self._conn.closed:
            return True
        self.connect_attempts += 1
        try:
            self._conn = await self._engine.connect()
            return True
        except Exception:
            self._conn = None
            return False

    async def try_acquire(self) -> bool:
        """Non-blocking session-level acquire (``pg_try_advisory_lock``)."""
        conn = await self._require_connected()
        result = await conn.execute(
            text("SELECT pg_try_advisory_lock(:lock_key)"), {"lock_key": self._lock_key}
        )
        return bool(result.scalar())

    async def check_health(self) -> bool:
        """Connection liveness (SELECT 1). False on failure (no raise)."""
        try:
            conn = await self._require_connected()
            result = await conn.execute(text("SELECT 1"))
            return result.scalar() == 1
        except Exception:
            return False

    async def release(self) -> None:
        """Explicit unlock + close the connection (graceful shutdown path)."""
        if self._conn is not None and not self._conn.closed:
            try:
                await self._conn.execute(
                    text("SELECT pg_advisory_unlock(:lock_key)"), {"lock_key": self._lock_key}
                )
            except Exception:
                pass  # connection already dead — nothing to unlock
        await self.close()

    async def close(self) -> None:
        """Close the dedicated connection (session ends → lock auto-released)."""
        if self._conn is not None:
            try:
                await self._conn.close()
            except Exception:
                pass
            self._conn = None

    async def dispose(self) -> None:
        """Full teardown: close connection + drop the dedicated engine."""
        await self.close()
        await self._engine.dispose()

    async def backend_pid(self) -> int | None:
        """Backend PID of the dedicated connection (test/ops observability)."""
        conn = await self._require_connected()
        pid = (await conn.execute(text("SELECT pg_backend_pid()"))).scalar()
        return int(pid) if pid is not None else None

    async def _require_connected(self) -> AsyncConnection:
        if self._conn is None or self._conn.closed:
            if not await self.ensure_connected():
                raise RuntimeError("dedicated advisory-lock connection unavailable")
        assert self._conn is not None
        return self._conn


def build_leader_election(
    database_url: str | URL,
    *,
    worker_id: WorkerId | None = None,
    settings: ElectionSettings | None = None,
    namespace: str | None = None,
) -> LeaderElection:
    """Compose the production leader election over a dedicated PG connection.

    The lock key is derived from the DSN's database name (``advisory_lock_key``)
    — advisory locks are cluster-wide in PostgreSQL, so the database scope
    prevents two databases on one cluster from contending.
    """
    parsed = make_url(database_url)
    key = advisory_lock_key(parsed.database, namespace=namespace) if namespace else advisory_lock_key(parsed.database)
    lock = PostgresSessionAdvisoryLock(database_url, key)
    return LeaderElection(lock, lock_key=key, worker_id=worker_id, settings=settings)


__all__ = ["PostgresSessionAdvisoryLock", "build_leader_election"]
