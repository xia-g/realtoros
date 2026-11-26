"""Atomicity proof: promote-path deal.created outbox INSERT shares the
transaction with the deal mutation.

Uses a REAL in-memory SQLite session (no mocks): _emit_deal_created writes
the outbox row through self._session; a rollback discards it together with
any other same-transaction mutation; a commit persists both. This is the
strongest local proof of the transactional-outbox contract without a
PostgreSQL instance.

Harness shims (test-only, production runs on PostgreSQL):
- PG UUID/JSONB compiled for sqlite;
- NOW() registered as a sqlite function (outbox raw SQL);
- uuid.UUID adapter for raw-SQL binds.
"""

from __future__ import annotations

import datetime
import json
import sqlite3 as _sqlite3
import uuid
from unittest.mock import patch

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

EVENT_OUTBOX_DDL = """
CREATE TABLE event_outbox (
    id VARCHAR(36) NOT NULL UNIQUE,
    event_type VARCHAR(100) NOT NULL,
    aggregate_type VARCHAR(50) NOT NULL,
    aggregate_id VARCHAR(255) NOT NULL,
    payload TEXT NOT NULL,
    metadata TEXT NOT NULL,
    created_at DATETIME,
    published_at DATETIME,
    attempts INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    status VARCHAR(20) NOT NULL DEFAULT 'pending'
)
"""


@pytest_asyncio.fixture
async def engine():
    eng = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)

    @sa_event_listens_for(eng)
    def _shims(dbapi_conn, _record):  # noqa: ARG001
        # NOTE: must return a sqlite-bindable type (str) — a raw datetime
        # object from a UDF raises "user-defined function raised exception".
        dbapi_conn.create_function(
            "NOW", 0, lambda: datetime.datetime.now(datetime.timezone.utc).isoformat()
        )

    async with eng.begin() as conn:
        await conn.execute(text(EVENT_OUTBOX_DDL))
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
            await service._emit_deal_created(
                deal_id=deal_id,
                deal_type="buy",
                title="Atomicity proof",
                organization_id=None,
            )
            await session.commit()

            rows = (
                await session.execute(
                    text("SELECT event_type, aggregate_id, status FROM event_outbox")
                )
            ).mappings().all()
            assert len(rows) == 1
            assert rows[0]["event_type"] == "deal.created"
            assert rows[0]["aggregate_id"] == deal_id
            assert rows[0]["status"] == "pending"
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
                await session.execute(text("SELECT count(*) FROM event_outbox"))
            ).scalar()
            assert rows == 0, "outbox row must NOT survive the rollback"

            # and the session remains usable (no aborted-transaction state)
            await service._emit_deal_created(
                deal_id=str(uuid.uuid4()),
                deal_type="buy",
                title="After rollback",
                organization_id=None,
            )
            await session.commit()
            rows = (
                await session.execute(text("SELECT count(*) FROM event_outbox"))
            ).scalar()
            assert rows == 1
        finally:
            await session.close()

    @pytest.mark.asyncio
    async def test_event_id_dedup_on_reemit(self, engine):
        """ON CONFLICT (id) dedup: re-emitting the same event_id refreshes,
        not duplicates (outbox convention preserved)."""
        from backend.application.deal_application_service import (
            DealApplicationService,
        )
        from backend.core.domain_events import DomainEvent
        from backend.core.integration_event import EventAdapter

        session = AsyncSession(bind=engine, expire_on_commit=False)
        try:
            service = DealApplicationService(session)
            deal_id = str(uuid.uuid4())

            # Build ONE integration event and enqueue it twice via the same
            # raw-SQL path the emitter uses (same event_id).
            domain_event = DomainEvent(
                event_type="deal.created",
                entity_type="Deal",
                entity_id=uuid.UUID(deal_id),
                payload={"deal_id": deal_id, "organization_id": None},
            )
            integration_event = EventAdapter.to_integration(
                domain_event,
                aggregate_type="Deal",
                metadata={"producer": "promote-to-deal"},
            )
            event_dict = integration_event.to_dict()
            bind = {
                "id": str(integration_event.event_id),
                "event_type": integration_event.event_type,
                "aggregate_type": integration_event.aggregate_type,
                "aggregate_id": integration_event.aggregate_id,
                "payload": json.dumps(event_dict, default=str),
                "metadata": json.dumps(integration_event.metadata or {}, default=str),
            }
            insert_sql = text(
                """
                INSERT INTO event_outbox (
                    id, event_type, aggregate_type, aggregate_id,
                    payload, metadata, status
                ) VALUES (
                    :id, :event_type, :aggregate_type, :aggregate_id,
                    :payload, :metadata, 'pending'
                )
                ON CONFLICT (id) DO UPDATE
                SET status = 'pending',
                    metadata = EXCLUDED.metadata,
                    created_at = NOW()
                """
            )
            await session.execute(insert_sql, bind)
            await session.execute(insert_sql, bind)
            await session.commit()

            rows = (
                await session.execute(text("SELECT count(*) FROM event_outbox"))
            ).scalar()
            assert rows == 1, "same event_id must dedup, not duplicate"
        finally:
            await session.close()
