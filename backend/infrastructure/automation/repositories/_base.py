"""Shared SQLAlchemy adapter helpers for the automation repositories.

Conventions (plan §16 P2, freeze I23/I22):
- **flush, never commit** — application services own commit/rollback. The only
  rollback a repository may perform is none: duplicate inserts go through
  ``INSERT … ON CONFLICT DO NOTHING`` so the benign duplicate race never
  poisons the session.
- **CAS** — all transitions are ``UPDATE … WHERE id AND org AND <prev-state>``;
  adapters distinguish not-found (``AutomationNotFound``) from stale
  (``InvalidLifecycleTransition`` / ``ConcurrencyConflict``).
- **Dialect portability** — production is PostgreSQL; repository integration
  tests run on SQLite (aiosqlite + StaticPool + ATTACH 'automation'). The
  conflict-insert helper selects the dialect's ``insert`` so both work.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import datetime, timezone
from typing import Any, TypeVar
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from backend.services.automation.errors import (
    AutomationNotFound,
    ConcurrencyConflict,
    DuplicateCommand,
    InvalidLifecycleTransition,
)

ModelT = TypeVar("ModelT")


def utcnow() -> datetime:
    """I18: current time as timezone-aware UTC."""
    return datetime.now(timezone.utc)


def ensure_utc(value: datetime, *, what: str = "datetime") -> datetime:
    """Normalize a DB-read datetime to aware UTC (SQLite returns naive)."""
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _insert_cls(session: AsyncSession):
    dialect = session.get_bind().dialect.name
    if dialect == "sqlite":
        return sqlite_insert
    return pg_insert


async def insert_ignore(
    session: AsyncSession,
    model: type[ModelT],
    values: dict[str, Any],
    conflict_columns: Sequence[str],
    dup_key: str,
) -> None:
    """INSERT … ON CONFLICT DO NOTHING; conflict → ``DuplicateCommand``.

    The caller performs a deterministic lookup-first check; this is the
    race-proof backstop (UNIQUE constraint) that raises the same stable error
    WITHOUT poisoning the session (no failed flush, no rollback needed).
    """
    stmt = (
        _insert_cls(session)(model)
        .values(**values)
        .on_conflict_do_nothing(index_elements=list(conflict_columns))
    )
    result = await session.execute(stmt)
    if result.rowcount == 0:
        raise DuplicateCommand(dup_key)


async def cas_update(
    session: AsyncSession,
    model: type[ModelT],
    *,
    row_id: UUID,
    where_extra: Sequence[Any],
    values: dict[str, Any],
) -> int:
    """Atomic CAS UPDATE; returns affected-row count (0 = no match)."""
    stmt = update(model).where(model.id == row_id, *where_extra).values(**values)
    result = await session.execute(stmt)
    return int(result.rowcount or 0)


async def read_back(
    session: AsyncSession, model: type[ModelT], row_id: UUID
) -> ModelT | None:
    """Re-read a row by id (used to return fresh state after writes)."""
    result = await session.execute(select(model).where(model.id == row_id))
    return result.scalar_one_or_none()


async def cas_or_raise(
    session: AsyncSession,
    model: type[ModelT],
    *,
    row_id: UUID,
    where_extra: Sequence[Any],
    values: dict[str, Any],
    aggregate: str,
    target: str,
    status_attr: str = "status",
    read_where: Sequence[Any] = (),
    stale_factory: Callable[[str, UUID], Exception] | None = None,
) -> ModelT:
    """CAS UPDATE; rowcount 0 → distinguish not-found from stale and raise.

    - No row under the scope → ``AutomationNotFound`` (I28 — never reveal
      existence cross-org). ``read_where`` must carry the org filter for
      tenant tables so a row that exists in ANOTHER org reads back as absent.
    - Row exists under the scope but the prev-state guard failed →
      ``InvalidLifecycleTransition`` (default) or a custom ``stale_factory``
      (e.g. ``ConcurrencyConflict`` for schedule next_run_at double-advance).
    """
    rc = await cas_update(session, model, row_id=row_id, where_extra=where_extra, values=values)
    if rc == 1:
        row = await read_back(session, model, row_id)
        assert row is not None  # just updated
        return row
    row = await _read_back_where(session, model, row_id, read_where)
    if row is None:
        raise AutomationNotFound(aggregate=aggregate, aggregate_id=row_id)
    if stale_factory is not None:
        raise stale_factory(aggregate, row_id)
    current = getattr(row, status_attr)
    raise InvalidLifecycleTransition(aggregate=aggregate, current=str(current), target=target)


async def _read_back_where(
    session: AsyncSession, model: type[ModelT], row_id: UUID, where_extra: Sequence[Any]
) -> ModelT | None:
    """Org-scoped read-back: a row that exists under a different org reads back
    as absent (I28 — cross-org callers get not-found, never existence hints)."""
    stmt = select(model).where(model.id == row_id, *where_extra)
    result = await session.execute(stmt)
    return result.scalar_one_or_none()
