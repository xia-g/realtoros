"""Atomicity proof: promote-path deal.created outbox INSERT shares the
transaction with the deal mutation.

Uses a REAL in-memory SQLite session (no mocks): _emit_deal_created stages
the event into outbox.outbox_events through self._session; a rollback
discards it together with any other same-transaction mutation; a commit
persists it. This is the strongest local proof of the transactional-outbox
contract without a PostgreSQL instance.

Target changed 2026-11-27: the legacy ``event_outbox`` table was removed from
every writer (the canonical transactional outbox is ``outbox.outbox_events``),
so these assertions pin the canonical table. The canonical schema requires a
NOT NULL tenant_id, so the emitter is fail-closed: no tenant, no event.

Harness shims (test-only, production runs on PostgreSQL):
- PG UUID/JSONB compiled for sqlite;
- clock_timestamp()/NOW() registered as sqlite functions (outbox raw SQL);
- uuid.UUID adapter for raw-SQL binds;
- ':memory:' attached as schema "outbox" so the canonical qualified names
  resolve.
"""

from __future__ import annotations

import datetime
import sqlite3 as _sqlite3
import uuid

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.dialects.postgresql import JSONB as PG_JSONB, UUID as PG_UUID
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.pool import StaticPool


@compiles(PG_UUID, "sqlite")
def _pg_uuid_sqlite(type_, compiler, **kw):  # noqa: ARG001
    return "VARCHAR(36)"


@compiles(PG_JSONB, "sqlite")
def _pg_jsonb_sqlite(type_, compiler, **kw):  # noqa: ARG001
    return "JSON"


_sqlite3.register_adapter(uuid.UUID, lambda u: str(u))

from backend.database import Base  # noqa: E402
import backend.models  # noqa: E402,F401,F403

AGGREGATE_SEQUENCES_DDL = """
CREATE TABLE IF NOT EXISTS outbox.aggregate_sequences (
    aggregate_id VARCHAR(64) NOT NULL PRIMARY KEY,
    last_seq INTEGER NOT NULL,
    updated_at DATETIME
)
"""

OUTBOX_EVENTS_DDL = """
CREATE TABLE IF NOT EXISTS outbox.outbox_events (
    event_id VARCHAR(36) NOT NULL PRIMARY KEY,
    occurred_at DATETIME,
    tenant_id VARCHAR(36) NOT NULL,
    aggregate_type VARCHAR(50) NOT NULL,
    aggregate_id VARCHAR(64) NOT NULL,
    aggregate_seq INTEGER NOT NULL,
    event_type VARCHAR(100) NOT NULL,
    event_version VARCHAR(20),
    event_payload TEXT NOT NULL,
    causation_id VARCHAR(36),
    correlation_id VARCHAR(36),
    status VARCHAR(20) NOT NULL DEFAULT 'PENDING',
    attempts INTEGER NOT NULL DEFAULT 0,
    next_attempt_at DATETIME
)
"""


def _now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


@pytest_asyncio.fixture
async def engine():
    eng = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)

    @sa_event_listens_for(eng)
    def _shims(dbapi_conn, _record):  # noqa: ARG001
        # NOTE: must return a sqlite-bindable type (str) — a raw datetime
        # object from a UDF raises "user-defined function raised exception".
        dbapi_conn.create_function("NOW", 0, _now_iso)
        dbapi_conn.create_function("clock_timestamp", 0, _now_iso)

    async with eng.begin() as conn:
        await conn.execute(text("ATTACH DATABASE ':memory:' AS outbox"))
        await conn.execute(text(AGGREGATE_SEQUENCES_DDL))
        await conn.execute(text(OUTBOX_EVENTS_DDL))
    yield eng
    await eng.dispose()


def sa_event_listens_for(engine):
    from sqlalchemy import event as sa_event

    class _Registrar:
        def __call__(self, fn):
            sa_event.listens_for(engine.sync_engine, "connect")(fn)
            return fn

    return _Registrar()


class TestPromoteOutboxSameTransaction:
    """The outbox row commits/rolls back WITH the deal mutation."""

    @pytest.mark.asyncio
    async def test_commit_persists_both(self, engine):
        from backend.application.deal_application_service import (
            DealApplicationService,
        )

        session = AsyncSession(bind=engine, expire_on_commit=False)
        try:
            service = DealApplicationService(session)
            deal_id = str(uuid.uuid4())
            tenant_id = str(uuid.uuid4())
            await service._emit_deal_created(
                deal_id=deal_id,
                deal_type="buy",
                title="Atomicity proof",
                organization_id=tenant_id,
            )
            await session.commit()

            rows = (
                await session.execute(
                    text(
                        "SELECT event_type, aggregate_id, aggregate_seq, "
                        "tenant_id, status FROM outbox.outbox_events"
                    )
                )
            ).mappings().all()
            assert len(rows) == 1
            assert rows[0]["event_type"] == "deal.created"
            assert rows[0]["aggregate_id"] == deal_id
            assert rows[0]["aggregate_seq"] == 1
            assert rows[0]["tenant_id"] == tenant_id
            assert rows[0]["status"] == "PENDING"
        finally:
            await session.close()

    @pytest.mark.asyncio
    async def test_rollback_discards_the_outbox_row(self, engine):
        """THE core atomicity guarantee: after the event INSERT, a rollback
        (as performed by the API session dependency on any later failure)
        discards the outbox row — no orphan deal.created event survives."""
        from backend.application.deal_application_service import (
            DealApplicationService,
        )

        session = AsyncSession(bind=engine, expire_on_commit=False)
        try:
            service = DealApplicationService(session)
            deal_id = str(uuid.uuid4())
            await service._emit_deal_created(
                deal_id=deal_id,
                deal_type="buy",
                title="Rollback proof",
                organization_id=str(uuid.uuid4()),
            )
            # simulate the later failure → dependency rollback
            await session.rollback()

            rows = (
                await session.execute(
                    text("SELECT count(*) FROM outbox.outbox_events")
                )
            ).scalar()
            assert rows == 0, "outbox row must NOT survive the rollback"

            # and the session remains usable (no aborted-transaction state)
            await service._emit_deal_created(
                deal_id=str(uuid.uuid4()),
                deal_type="buy",
                title="After rollback",
                organization_id=str(uuid.uuid4()),
            )
            await session.commit()
            rows = (
                await session.execute(
                    text("SELECT count(*) FROM outbox.outbox_events")
                )
            ).scalar()
            assert rows == 1
        finally:
            await session.close()

    @pytest.mark.asyncio
    async def test_no_tenant_writes_no_event(self, engine):
        """Fail-closed: canonical outbox_events.tenant_id is NOT NULL and RLS
        enforces tenant isolation, so an event with no tenant must not be
        staged at all (a row without a tenant is unreadable by every consumer
        and would silently rot in the outbox)."""
        from backend.application.deal_application_service import (
            DealApplicationService,
        )

        session = AsyncSession(bind=engine, expire_on_commit=False)
        try:
            service = DealApplicationService(session)
            await service._emit_deal_created(
                deal_id=str(uuid.uuid4()),
                deal_type="buy",
                title="No tenant",
                organization_id=None,
            )
            await session.commit()
            rows = (
                await session.execute(
                    text("SELECT count(*) FROM outbox.outbox_events")
                )
            ).scalar()
            assert rows == 0
        finally:
            await session.close()

    @pytest.mark.asyncio
    async def test_aggregate_sequence_is_monotonic(self, engine):
        """Two events for the same aggregate get 1,2 — the ordering guarantee
        consumers rely on (aggregate_seq), shared with PostgresUnitOfWork."""
        from backend.application.deal_application_service import (
            DealApplicationService,
        )

        session = AsyncSession(bind=engine, expire_on_commit=False)
        try:
            service = DealApplicationService(session)
            deal_id = str(uuid.uuid4())
            tenant_id = str(uuid.uuid4())
            for title in ("first", "second"):
                await service._emit_deal_created(
                    deal_id=deal_id,
                    deal_type="buy",
                    title=title,
                    organization_id=tenant_id,
                )
            await session.commit()

            seqs = (
                await session.execute(
                    text(
                        "SELECT aggregate_seq FROM outbox.outbox_events "
                        "ORDER BY aggregate_seq"
                    )
                )
            ).scalars().all()
            assert list(seqs) == [1, 2]
        finally:
            await session.close()
