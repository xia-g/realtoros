"""Integration test: Deal event → canonical outbox → GraphSyncConsumer → graph node.

Covers the fix-knowledge-sync deal slice. Chain under test:

    DealService._emit_deal_event()
        → DomainEvent → EventAdapter.to_integration
        → raw-SQL INSERT INTO outbox.outbox_events (same session — C2 transactional outbox)
    Publisher path: row → IntegrationEvent
    GraphSyncConsumer._process(event)
        → GraphLifecycleService.sync_entity
        → graph_nodes row (upsert semantics)

Runs on in-memory SQLite (aiosqlite + StaticPool). SQLite gets the canonical
schemas attached (public/app/outbox) so the schema-qualified ORM tables and the
canonical outbox writes compile; PG UUID columns are compiled to VARCHAR(36)
via the generic type (test harness only — production runs on PostgreSQL).

No production DB, no service, no flags touched.
"""

from __future__ import annotations

import json
import uuid as _uuid
from datetime import date, datetime, timezone
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from sqlalchemy import Column, MetaData, String, Table, event as sa_event, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import StaticPool

from backend.database import Base
from backend.models.deal import Deal
from backend.models.graph_node import GraphNode
from backend.services.deal_service import DealService

CANONICAL_OUTBOX_DDLS = [
    """
    CREATE TABLE outbox.aggregate_sequences (
        aggregate_id VARCHAR(255) NOT NULL PRIMARY KEY,
        last_seq     INTEGER NOT NULL DEFAULT 0,
        updated_at   DATETIME
    )
    """,
    """
    CREATE TABLE outbox.outbox_events (
        event_id        VARCHAR(36) NOT NULL,
        occurred_at     DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
        tenant_id       VARCHAR(36) NOT NULL,
        aggregate_type  VARCHAR(50) NOT NULL,
        aggregate_id    VARCHAR(255) NOT NULL,
        aggregate_seq   INTEGER NOT NULL,
        event_type      VARCHAR(100) NOT NULL,
        event_version   INTEGER NOT NULL DEFAULT 1,
        event_payload   TEXT NOT NULL,
        causation_id    VARCHAR(36),
        correlation_id  VARCHAR(36),
        status          VARCHAR(20) NOT NULL DEFAULT 'PENDING',
        attempts        INTEGER NOT NULL DEFAULT 0,
        next_attempt_at DATETIME,
        last_error      TEXT,
        PRIMARY KEY (event_id, occurred_at)
    )
    """,
]

# FK parents referenced by Deal that are NOT in Base.metadata under these keys.
_FK_STUBS = {
    "public.tenants": ("tenant_id",),
    "public.users": ("user_id",),
}


def _ensure_fk_stubs() -> list[Table]:
    stubs = []
    for key, cols in _FK_STUBS.items():
        if key in Base.metadata.tables:
            continue
        schema, name = key.split(".")
        stubs.append(
            Table(
                name,
                Base.metadata,
                *[Column(c, String(36), primary_key=True) for c in cols],
                schema=schema,
            )
        )
    return stubs


def _integration_event_from_outbox_row(row):
    """Rebuild the IntegrationEvent the publisher would build from an outbox row."""
    from backend.core.integration_event import IntegrationEvent

    payload = row["event_payload"]
    if isinstance(payload, str):
        payload = json.loads(payload)
    return IntegrationEvent(
        event_id=UUID(str(row["event_id"])),
        event_type=row["event_type"],
        aggregate_type=row["aggregate_type"],
        aggregate_id=str(row["aggregate_id"]),
        occurred_at=datetime.now(timezone.utc),
        payload=payload,
        metadata={
            "tenant_id": row["tenant_id"],
            "correlation_id": row.get("correlation_id"),
        },
    )


class _EngineSessionFactory:
    """Zero-arg factory producing REAL independent sessions on the same engine."""

    def __init__(self, engine):
        self._engine = engine

    def __call__(self):
        return _EngineSessionCtx(self._engine)


class _EngineSessionCtx:
    def __init__(self, engine):
        self._engine = engine
        self._session = None

    async def __aenter__(self) -> AsyncSession:
        self._session = AsyncSession(bind=self._engine, expire_on_commit=False)
        return self._session

    async def __aexit__(self, *exc) -> bool:
        await self._session.close()
        return False


@pytest_asyncio.fixture
async def engine():
    eng = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)

    # sqlite3.UUID adapter: raw SQL binds uuid.UUID objects — asyncpg accepts
    # them, sqlite3 needs a registered adapter (test-harness-only shim).
    __import__("sqlite3").register_adapter(_uuid.UUID, lambda u: str(u))

    @sa_event.listens_for(eng.sync_engine, "connect")
    def _configure_connection(dbapi_conn, _record):  # noqa: ARG001
        cur = dbapi_conn.cursor()
        cur.execute("ATTACH DATABASE ':memory:' AS public")
        cur.execute("ATTACH DATABASE ':memory:' AS app")
        cur.execute("ATTACH DATABASE ':memory:' AS outbox")
        cur.execute("ATTACH DATABASE ':memory:' AS knowledge")
        cur.close()
        # PostgreSQL clock helpers used by the canonical outbox writes.
        for fname in ("NOW", "clock_timestamp"):
            dbapi_conn.create_function(
                fname,
                0,
                lambda: datetime.now(timezone.utc).isoformat(sep=" "),
            )

    stubs = _ensure_fk_stubs()

    async with eng.begin() as conn:
        await conn.run_sync(
            lambda c: Base.metadata.create_all(
                c, tables=[*stubs, Deal.__table__, GraphNode.__table__]
            )
        )
        for ddl in CANONICAL_OUTBOX_DDLS:
            await conn.execute(text(ddl))
    yield eng
    await eng.dispose()


@pytest_asyncio.fixture
async def session(engine):
    async_session = AsyncSession(bind=engine, expire_on_commit=False)
    yield async_session
    await async_session.close()


class TestDealCreateToGraphSync:
    """CRM → canonical outbox → GraphSyncConsumer → observable graph state."""

    @pytest.mark.asyncio
    async def test_deal_event_enqueues_canonical_outbox_and_consumer_upserts_node(
        self, session, engine
    ):
        from backend.core.domain_events import EVENT_DEAL_CREATED
        from backend.infrastructure.consumers.graph_sync_consumer import (
            GraphSyncConsumer,
        )

        tenant_id, user_id, property_id = str(uuid4()), str(uuid4()), str(uuid4())

        # ── 1. CRM mutation: deal row + deal.created through the service ──
        # Raw insert (hex) + in-memory ORM object: keeps the test independent of
        # other suites' sqlite UUID type shims (PG UUID binds expect str there).
        deal_id = uuid4()
        await session.execute(
            text(
                "INSERT INTO app.deals (deal_id, tenant_id, deal_number, deal_stage,"
                " property_id, lead_agent_id, transaction_price, created_by,"
                " target_closing_date, version, created_at, updated_at)"
                " VALUES (:id, :tid, :num, :stage, :pid, :uid, :price, :uid,"
                " :tcd, 1, :now, :now)"
            ),
            {
                "id": deal_id.hex,
                "tid": tenant_id.replace("-", ""),
                "num": "DL-TEST-0001",
                "stage": "INITIATION",
                "pid": property_id.replace("-", ""),
                "uid": user_id.replace("-", ""),
                "price": 1_000_000,
                "tcd": date.today().isoformat(),
                "now": datetime.now(timezone.utc).isoformat(sep=" "),
            },
        )
        deal = Deal(
            id=deal_id,
            tenant_id=UUID(tenant_id),
            deal_number="DL-TEST-0001",
            deal_stage="INITIATION",
            property_id=UUID(property_id),
            lead_agent_id=UUID(user_id),
            transaction_price=1_000_000,
            created_by=UUID(user_id),
            target_closing_date=date.today(),
        )

        svc = DealService(session)
        await svc._emit_deal_event(
            event_type=EVENT_DEAL_CREATED,
            deal=deal,
            extra_payload={"participant_count": 1},
        )
        await session.commit()  # caller-side commit — the product path commits

        # ── 2. Canonical outbox received deal.created (same transaction) ──
        rows = (
            (
                await session.execute(
                    text(
                        "SELECT event_id, event_type, aggregate_type, aggregate_id, "
                        "tenant_id, event_payload, status FROM outbox.outbox_events "
                        "WHERE event_type = 'deal.created'"
                    )
                )
            )
            .mappings()
            .all()
        )
        assert len(rows) == 1, f"expected exactly 1 deal.created, got {len(rows)}"
        row = rows[0]
        assert row["aggregate_type"] == "Deal"
        assert row["aggregate_id"] == str(deal.id)
        assert row["tenant_id"] == tenant_id
        assert row["status"] == "PENDING"
        envelope = json.loads(row["event_payload"])
        assert envelope["deal_id"] == str(deal.id)

        # ── 3. Publisher path: rebuild IntegrationEvent from the row ──────
        event = _integration_event_from_outbox_row(row)
        assert event.event_type == "deal.created"
        assert event.aggregate_type == "Deal"
        assert str(event.aggregate_id) == str(deal.id)

        # ── 4. Consumer processes the event → node appears ────────────────
        consumer = GraphSyncConsumer(
            dsn="postgresql://test:test@localhost:5432/test",
            session_factory=_EngineSessionFactory(engine),
        )
        await consumer._process(event)

        # End the test session's read transaction so the consumer's committed
        # INSERT (independent session, shared StaticPool connection) is visible.
        await session.commit()

        node_rows = (
            (
                await session.execute(
                    text(
                        "SELECT node_type, entity_id, source_entity_type, "
                        "source_entity_id, title, deleted_at FROM knowledge.graph_nodes "
                        "WHERE source_entity_id = :eid"
                    ),
                    # GraphNode UUID columns store 32-hex on SQLite.
                    {"eid": str(deal.id).replace("-", "")},
                )
            )
            .mappings()
            .all()
        )
        assert len(node_rows) == 1, f"expected 1 graph node, got {len(node_rows)}"
        node = node_rows[0]
        assert node["node_type"] == "Deal"
        assert node["source_entity_type"] == "Deal"
        assert node["title"] == "deal"  # consumer titles by event_type prefix
        assert node["deleted_at"] is None

        # ── 5. Idempotency: reprocessing the SAME event → still ONE node ──
        await consumer._process(event)
        node_count = (
            await session.execute(
                text(
                    "SELECT count(*) FROM knowledge.graph_nodes WHERE source_entity_id = :eid"
                ),
                {"eid": str(deal.id).replace("-", "")},
            )
        ).scalar()
        assert node_count == 1, "duplicate graph node after reprocessing"

        # ── 6. Status change → deal.status_changed in the canonical outbox ─
        await svc._lifecycle._emit_status_changed_event(
            deal=deal,
            old_status="initiated",
            new_status="verification",
            old_stage="INITIATION",
            new_stage="VERIFICATION",
            actor="integration-test",
            reason="integration test",
        )
        await session.commit()
        status_rows = (
            await session.execute(
                text(
                    "SELECT count(*) FROM outbox.outbox_events "
                    "WHERE event_type = 'deal.status_changed'"
                )
            )
        ).scalar()
        assert status_rows == 1

        # ── 7. Exactly one deal.created for the one creation ──────────────
        created_rows = (
            await session.execute(
                text(
                    "SELECT count(*) FROM outbox.outbox_events "
                    "WHERE event_type = 'deal.created' AND aggregate_id = :aid"
                ),
                {"aid": str(deal.id)},
            )
        ).scalar()
        assert created_rows == 1
