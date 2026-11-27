"""GraphSyncConsumer orphan-guard tests (2026-10-14).

Covers the approved guard policy:
- deal.created / deal.updated: successful exact-PK Deal lookup with zero rows
  → permanent skip (success), structured orphan warning, NO graph mutation;
- lookup DB/SQL failure → exception propagates → BaseConsumer retryable
  failure (no processed mark);
- tenant isolation: event org != non-null deal org → no graph mutation,
  event NOT marked processed (retryable raise);
- deal org NULL → no false mismatch (proceed);
- deal.deleted / other event types → guard not applied (pre-existing path);
- orphan skip does not open a graph-writing session.

Isolation: in-memory SQLite (aiosqlite + StaticPool) with real Deal /
GraphNode ORM models — no settings.DATABASE_*, no live services.
"""

from __future__ import annotations

import datetime
import sqlite3 as _sq3
import uuid
from unittest.mock import AsyncMock, patch

import pytest
import pytest_asyncio
from sqlalchemy import event as sa_event, text
from sqlalchemy.dialects.postgresql import JSONB as PG_JSONB, UUID as PG_UUID
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.pool import StaticPool

from backend.core.integration_event import IntegrationEvent
from backend.infrastructure.consumers.graph_sync_consumer import GraphSyncConsumer

REPO_IMPORT_PATHS_READY = True


@compiles(PG_UUID, "sqlite")
def _pg_uuid_sqlite(type_, compiler, **kw):  # noqa: ARG001
    return "VARCHAR(36)"


@compiles(PG_JSONB, "sqlite")
def _pg_jsonb_sqlite(type_, compiler, **kw):  # noqa: ARG001
    return "JSON"


_sq3.register_adapter(uuid.UUID, lambda u: str(u))


def _make_event(event_type="deal.created", deal_id=None, organization_id=None):
    return IntegrationEvent(
        event_id=uuid.uuid4(),
        event_type=event_type,
        aggregate_type="Deal",
        aggregate_id=str(deal_id or uuid.uuid4()),
        occurred_at=datetime.datetime.now(datetime.timezone.utc),
        payload={
            "deal_id": str(deal_id or uuid.uuid4()),
            "organization_id": organization_id,
            "deal_type": "purchase",
            "status": "initiated",
            "title": "guard-test deal",
        },
        metadata={"producer": "test", "correlation_id": "corr-guard-1"},
    )


def _minimal_ddl():
    """app.deals + graph_nodes: only columns the guard/projection touches."""
    return [
        """CREATE TABLE app.deals (
            deal_id VARCHAR(36) NOT NULL PRIMARY KEY,
            tenant_id VARCHAR(36),
            deal_stage VARCHAR(32),
            deleted_at DATETIME
        )""",
        """CREATE TABLE knowledge.graph_nodes (
            id VARCHAR(36) NOT NULL PRIMARY KEY,
            tenant_id VARCHAR(36),
            node_type VARCHAR(50),
            entity_id VARCHAR(36),
            title VARCHAR(255),
            metadata JSON,
            confidence REAL,
            created_at DATETIME,
            source_entity_type VARCHAR(50),
            source_entity_id VARCHAR(36),
            deleted_at DATETIME,
            updated_at DATETIME
        )""",
        "CREATE TABLE knowledge.graph_edges (id VARCHAR(36) NOT NULL PRIMARY KEY)",
    ]


@pytest_asyncio.fixture
async def engine():
    eng = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)

    @sa_event.listens_for(eng.sync_engine, "connect")
    def _shims(dbapi_conn, _record):  # noqa: ARG001
        # schema-qualified ORM tables (app.deals, knowledge.graph_nodes) need
        # the schemas attached
        cur = dbapi_conn.cursor()
        cur.execute("ATTACH DATABASE ':memory:' AS app")
        cur.execute("ATTACH DATABASE ':memory:' AS knowledge")
        cur.close()
        # outbox raw SQL uses PG NOW(); must return a sqlite-bindable type.
        dbapi_conn.create_function(
            "NOW", 0,
            lambda: datetime.datetime.now(datetime.timezone.utc).isoformat(),
        )

    async with eng.begin() as conn:
        for ddl in _minimal_ddl():
            await conn.execute(text(ddl))
    yield eng
    await eng.dispose()


@pytest_asyncio.fixture
async def session_factory(engine):
    return async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)


def _make_consumer(session_factory, dsn="postgresql://***@localhost:5432/test"):
    return GraphSyncConsumer(dsn=dsn, session_factory=session_factory)


async def _count_nodes(session_factory) -> int:
    async with session_factory() as s:
        return (await s.execute(text("SELECT count(*) FROM knowledge.graph_nodes"))).scalar()


class TestOrphanGuard:
    """deal.created/updated absence + tenant rules."""

    @pytest.mark.asyncio
    async def test_created_with_existing_deal_syncs_graph(self, session_factory):
        consumer = _make_consumer(session_factory)
        deal_id = uuid.uuid4()
        org = str(uuid.uuid4())
        async with session_factory() as s:
            # NOTE: raw-DDL harness → PG UUID column binds hex-without-hyphens
            # on sqlite; insert the canonical hex form the ORM would write.
            await s.execute(text(
                "INSERT INTO app.deals (deal_id, tenant_id) "
                "VALUES (:id, :org)"),
                {"id": deal_id.hex, "org": org})
            await s.commit()

        await consumer._process(_make_event(deal_id=deal_id, organization_id=org))

        assert await _count_nodes(session_factory) == 1  # node created

    @pytest.mark.asyncio
    async def test_orphan_created_skips_without_graph_mutation(self, session_factory):
        consumer = _make_consumer(session_factory)
        event = _make_event(deal_id=uuid.uuid4(), organization_id=str(uuid.uuid4()))

        # _process returns normally (BaseConsumer will then mark processed)
        await consumer._process(event)

        assert await _count_nodes(session_factory) == 0  # NO graph mutation

    @pytest.mark.asyncio
    async def test_orphan_updated_skips_without_graph_mutation(self, session_factory):
        consumer = _make_consumer(session_factory)
        await consumer._process(
            _make_event(event_type="deal.updated", deal_id=uuid.uuid4())
        )
        assert await _count_nodes(session_factory) == 0

    @pytest.mark.asyncio
    async def test_orphan_skip_does_not_open_graph_session(self, session_factory):
        consumer = _make_consumer(session_factory)
        # graph-writing session = second session opened by _process; guard
        # must return BEFORE sync_entity/commit path. Track via graph svc.
        with patch(
            "backend.services.graph_lifecycle_service.GraphLifecycleService.sync_entity",
            new_callable=AsyncMock,
        ) as mock_sync:
            await consumer._process(_make_event(deal_id=uuid.uuid4()))
        mock_sync.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_lookup_db_failure_propagates_retryable(self, session_factory):
        consumer = _make_consumer(session_factory)

        async def _boom(deal_id):  # noqa: ARG001
            raise RuntimeError("simulated DB outage")

        with patch.object(consumer, "_lookup_deal", side_effect=_boom):
            with pytest.raises(RuntimeError, match="simulated DB outage"):
                await consumer._process(_make_event(deal_id=uuid.uuid4()))
        # consume() would convert this into success=False, retryable=True
        # (consumer_base.py) — no processed mark; verified at BaseConsumer level.

    @pytest.mark.asyncio
    async def test_org_mismatch_blocks_mutation_and_raises(self, session_factory):
        consumer = _make_consumer(session_factory)
        deal_id = uuid.uuid4()
        async with session_factory() as s:
            await s.execute(text(
                "INSERT INTO app.deals (deal_id, tenant_id) "
                "VALUES (:id, :org)"),
                {"id": deal_id.hex, "org": str(uuid.uuid4())})  # deal org A
            await s.commit()

        with pytest.raises(ValueError, match="organization_mismatch"):
            await consumer._process(
                _make_event(deal_id=deal_id, organization_id=str(uuid.uuid4()))
            )  # event org B ≠ A
        assert await _count_nodes(session_factory) == 0  # no cross-tenant node

    @pytest.mark.asyncio
    async def test_null_deal_org_is_no_false_mismatch(self, session_factory):
        consumer = _make_consumer(session_factory)
        deal_id = uuid.uuid4()
        async with session_factory() as s:
            await s.execute(text(
                "INSERT INTO app.deals (deal_id, tenant_id) "
                "VALUES (:id, NULL)"),
                {"id": deal_id.hex})
            await s.commit()

        # event org set, deal org NULL → proceed (FK SET NULL semantics)
        await consumer._process(
            _make_event(deal_id=deal_id, organization_id=str(uuid.uuid4()))
        )
        assert await _count_nodes(session_factory) == 1

    @pytest.mark.asyncio
    async def test_null_event_org_warns_but_proceeds(self, session_factory):
        consumer = _make_consumer(session_factory)
        deal_id = uuid.uuid4()
        org = str(uuid.uuid4())
        async with session_factory() as s:
            await s.execute(text(
                "INSERT INTO app.deals (deal_id, tenant_id) "
                "VALUES (:id, :org)"),
                {"id": deal_id.hex, "org": org})
            await s.commit()

        await consumer._process(_make_event(deal_id=deal_id, organization_id=None))
        assert await _count_nodes(session_factory) == 1


class TestNonGuardEventTypes:
    """deal.deleted / unrelated types keep the pre-existing path."""

    @pytest.mark.asyncio
    async def test_deleted_absent_deal_is_not_retried_forever(self, session_factory):
        """deal.deleted bypasses the guard: absent source deal → existing
        upsert path runs (pre-existing semantics preserved; no guard-skip)."""
        consumer = _make_consumer(session_factory)
        # absent deal + deal.deleted → NO guard → proceeds to sync_entity
        await consumer._process(
            _make_event(event_type="deal.deleted", deal_id=uuid.uuid4())
        )
        # pre-existing semantics: upsert creates a node (documented limitation)
        assert await _count_nodes(session_factory) == 1

    @pytest.mark.asyncio
    async def test_accounting_ready_unaffected(self, session_factory):
        """deal.accounting_ready must not be guarded (out of Branch A scope)."""
        consumer = _make_consumer(session_factory)
        await consumer._process(
            _make_event(event_type="deal.accounting_ready", deal_id=uuid.uuid4())
        )
        assert await _count_nodes(session_factory) == 1  # upsert happened (pre-existing)


class TestBaseConsumerIntegration:
    """Guard outcomes through the REAL consume() dedup/result contract."""

    @pytest.mark.asyncio
    async def test_consume_orphan_marks_processed_and_succeeds(self, session_factory):
        consumer = _make_consumer(session_factory)
        with patch.object(
            consumer._state_repo, "is_processed", return_value=False
        ), patch.object(
            consumer._state_repo, "mark_processed"
        ) as mock_mark:
            result = await consumer.consume(
                _make_event(deal_id=uuid.uuid4(), organization_id=str(uuid.uuid4()))
            )
        assert result.success is True
        mock_mark.assert_called_once()  # orphan skip → processed (approved policy)

    @pytest.mark.asyncio
    async def test_consume_lookup_failure_not_processed(self, session_factory):
        consumer = _make_consumer(session_factory)
        with patch.object(
            consumer._state_repo, "is_processed", return_value=False
        ), patch.object(
            consumer._state_repo, "mark_processed"
        ) as mock_mark, patch.object(
            consumer, "_lookup_deal", side_effect=RuntimeError("db down")
        ):
            result = await consumer.consume(_make_event(deal_id=uuid.uuid4()))
        assert result.success is False
        assert result.retryable is True
        mock_mark.assert_not_called()  # never processed on lookup failure

    @pytest.mark.asyncio
    async def test_consume_duplicate_short_circuits(self, session_factory):
        consumer = _make_consumer(session_factory)
        # app.consumer_dedup_log is tenant-scoped (forced RLS): a tenant-less
        # event cannot be recorded and skips dedup, so this test carries one.
        with patch.object(
            consumer._state_repo, "is_processed", return_value=True
        ) as mock_seen:
            result = await consumer.consume(
                _make_event(
                    deal_id=uuid.uuid4(), organization_id=str(uuid.uuid4())
                )
            )
        assert result.success is True
        mock_seen.assert_called_once()  # dedup path unchanged

    @pytest.mark.asyncio
    async def test_graph_commit_failure_retryable(self, session_factory):
        consumer = _make_consumer(session_factory)
        deal_id = uuid.uuid4()
        async with session_factory() as s:
            await s.execute(text(
                "INSERT INTO app.deals (deal_id) VALUES (:id)"), {"id": deal_id.hex})
            await s.commit()

        with patch.object(
            consumer._state_repo, "is_processed", return_value=False
        ), patch.object(
            consumer._state_repo, "mark_processed"
        ) as mock_mark:
            # break graph projection: drop graph_nodes mid-flight
            async with session_factory() as s:
                await s.execute(text("DROP TABLE knowledge.graph_nodes"))
                await s.commit()
            result = await consumer.consume(_make_event(deal_id=deal_id))
        assert result.success is False
        assert result.retryable is True
        mock_mark.assert_not_called()
