"""Integration test: Deal lifecycle → event_outbox → GraphSyncConsumer → graph node.

Covers the fix-knowledge-sync deal slice (2026-10-12). Chain under test:

    DealService.create_deal()
        → DomainEvent(deal.created) → EventAdapter.to_integration
        → raw-SQL INSERT INTO event_outbox (SAME session — transactional outbox)
    GraphSyncConsumer._process(event)
        → GraphLifecycleService.sync_entity
        → graph_nodes row (upsert semantics)

Runs on in-memory SQLite (aiosqlite + StaticPool) following the established
backend/tests/unit/organization/conftest.py pattern:
- minimal dependency tables (users/properties/clients) from raw DDL;
- deals/deal_participants/graph_nodes from ORM metadata;
- event_outbox from raw DDL (JSONB has no SQLite compile path, matching the
  project's raw-SQL outbox writes);
- PG UUID columns compiled to VARCHAR(36) via a dialect override
  (test harness only — production runs on PostgreSQL).

No production DB, no service, no flags touched.
"""

from __future__ import annotations

import json
from unittest.mock import patch
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.pool import StaticPool


@compiles(PG_UUID, "sqlite")
def _pg_uuid_sqlite(type_, compiler, **kw):  # noqa: ARG001
    return "VARCHAR(36)"


from sqlalchemy.dialects.postgresql import JSONB as PG_JSONB  # noqa: E402


@compiles(PG_JSONB, "sqlite")
def _pg_jsonb_sqlite(type_, compiler, **kw):  # noqa: ARG001
    return "JSON"


from backend.database import Base  # noqa: E402
import backend.models  # noqa: E402,F401,F403 — register all models
from backend.models.deal import Deal  # noqa: E402
from backend.models.deal_participant import DealParticipant  # noqa: E402
from backend.models.graph_node import GraphNode  # noqa: E402

EVENT_OUTBOX_DDL = """
CREATE TABLE event_outbox (
    id              VARCHAR(36) NOT NULL UNIQUE,
    event_type      VARCHAR(100) NOT NULL,
    aggregate_type  VARCHAR(50) NOT NULL,
    aggregate_id    VARCHAR(255) NOT NULL,
    payload         TEXT NOT NULL,
    metadata        TEXT NOT NULL,
    created_at      DATETIME,
    published_at    DATETIME,
    attempts        INTEGER NOT NULL DEFAULT 0,
    last_error      TEXT,
    status          VARCHAR(20) NOT NULL DEFAULT 'pending'
)
"""

# Minimal FK parents for deals (property_id/created_by) and participants
# (client_id) are NOT NULL. Raw DDL — only the columns the chain touches.
# document_requirements + deal_document_packages: the compliance gate's
# validate_documents() reads them during change_status (step 6).
DEALS_DEPENDENCY_DDLS = [
    "CREATE TABLE users (id VARCHAR(36) NOT NULL PRIMARY KEY)",
    "CREATE TABLE properties (id VARCHAR(36) NOT NULL PRIMARY KEY)",
    "CREATE TABLE clients (id VARCHAR(36) NOT NULL PRIMARY KEY)",
    """
    CREATE TABLE document_requirements (
        id VARCHAR(36) NOT NULL PRIMARY KEY,
        document_type VARCHAR(50) NOT NULL,
        deal_type VARCHAR(50) NOT NULL,
        is_required BOOLEAN NOT NULL DEFAULT 1,
        sort_order INTEGER NOT NULL DEFAULT 0
    )
    """,
    """
    CREATE TABLE deal_document_packages (
        id VARCHAR(36) NOT NULL PRIMARY KEY,
        requirement_id VARCHAR(36),
        deal_id VARCHAR(36),
        document_id VARCHAR(36),
        status VARCHAR(30)
    )
    """,
    """
    CREATE TABLE deal_slas (
        id VARCHAR(36) NOT NULL PRIMARY KEY,
        deal_id VARCHAR(36),
        stage_key VARCHAR(50),
        status VARCHAR(30) NOT NULL DEFAULT 'pending',
        due_date DATETIME,
        breached_at DATETIME,
        warned_at DATETIME
    )
    """,
]


async def _insert_fk_parents(session: AsyncSession) -> tuple[str, str, str]:
    user_id, property_id, client_id = str(uuid4()), str(uuid4()), str(uuid4())
    await session.execute(text("INSERT INTO users (id) VALUES (:i)"), {"i": user_id})
    await session.execute(
        text("INSERT INTO properties (id) VALUES (:i)"), {"i": property_id}
    )
    await session.execute(text("INSERT INTO clients (id) VALUES (:i)"), {"i": client_id})
    return user_id, property_id, client_id


def _make_integration_event_from_outbox_row(row):
    """Rebuild an IntegrationEvent from an event_outbox row (publisher path)."""
    from backend.core.integration_event import IntegrationEvent

    envelope = json.loads(row["payload"]) if isinstance(row["payload"], str) else row["payload"]
    return IntegrationEvent.from_dict(envelope)


class _EngineSessionFactory:
    """Zero-arg factory producing REAL independent sessions on the same engine.

    Mirrors GraphSyncConsumer's production contract: its own session and its
    own commit. SQLite StaticPool shares the single connection, so the
    consumer's commit lands in the same database the assertions read — but
    the session/transaction boundary matches production behavior.
    """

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


def _session_factory_for(engine):
    return _EngineSessionFactory(engine)


@pytest_asyncio.fixture
async def engine():
    eng = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)

    # The outbox raw SQL uses PostgreSQL NOW() (deal_lifecycle_service /
    # deal_service ON CONFLICT clause). Register a NOW() function on every
    # sqlite connection — test-harness-only shim, production runs on PG.
    # Also teach sqlite3 to bind uuid.UUID (compliance_service raw SQL binds
    # deal.id as a UUID object; asyncpg accepts it, sqlite3 does not).
    from sqlalchemy import event as sa_event
    import uuid as _uuid

    @sa_event.listens_for(eng.sync_engine, "connect")
    def _register_now(dbapi_conn, _record):  # noqa: ARG001
        dbapi_conn.create_function(
            "NOW", 0, lambda: __import__("datetime").datetime.now(
                __import__("datetime").timezone.utc
            ).isoformat()
        )

    # sqlite3.UUID adapter: compliance_service raw SQL binds uuid.UUID objects
    # (deal.id) — asyncpg accepts them, sqlite3 needs a registered adapter.
    sqlite3_mod = __import__("sqlite3")
    sqlite3_mod.register_adapter(_uuid.UUID, lambda u: str(u))

    async with eng.begin() as conn:
        for ddl in DEALS_DEPENDENCY_DDLS:
            await conn.execute(text(ddl))
        await conn.run_sync(
            lambda c: Base.metadata.create_all(
                c, tables=[Deal.__table__, DealParticipant.__table__, GraphNode.__table__]
            )
        )
        await conn.execute(text(EVENT_OUTBOX_DDL))
    yield eng
    await eng.dispose()


@pytest_asyncio.fixture
async def session(engine):
    async_session = AsyncSession(bind=engine, expire_on_commit=False)
    yield async_session
    await async_session.close()


class TestDealCreateToGraphSync:
    """CRM → outbox → GraphSyncConsumer → observable graph state."""

    @pytest.mark.asyncio
    async def test_create_deal_enqueues_outbox_and_consumer_upserts_node(
        self, session, engine
    ):
        from backend.services.deal_service import DealService
        from backend.infrastructure.consumers.graph_sync_consumer import (
            GraphSyncConsumer,
        )

        user_id, property_id, client_id = await _insert_fk_parents(session)

        # ── 1. CRM mutation through the supported service path ──────────
        # NOTE: lead_service.convert_lead (the only DealService.create_deal
        # caller) does not pass `title`, and the Deal model declares it
        # NOT NULL — that path is unexercised in production (all prod deals
        # come from promote-to-deal with explicit titles). The test passes
        # title via **extra exactly as the service contract allows.
        # _check_duplicate_transition (compliance gate) uses PostgreSQL-only
        # SQL (payload::text, NOW() - INTERVAL) — stubbed to no-duplicate on
        # the sqlite harness; prod engine unchanged.
        from backend.services import compliance_service as _cs

        async def _no_duplicate(deal, target_status, *_args, **_kwargs):  # noqa: ARG001
            return False

        svc = DealService(session)
        deal = None
        with patch.object(
            _cs.ComplianceService, "_check_duplicate_transition", _no_duplicate
        ):
            deal = await svc.create_deal(
                property_id=UUID(property_id),
                deal_type="buy",
                created_by=UUID(user_id),
                participants=[UUID(client_id)],
                title="Integration test deal",
                price=1000000,
                start_date=__import__("datetime").date.today(),
            )
        await session.commit()  # caller-side commit — the product path commits

        # ── 2. Outbox received deal.created (same transaction) ──────────
        rows = (
            await session.execute(
                text(
                    "SELECT id, event_type, aggregate_type, aggregate_id, "
                    "payload, metadata, status FROM event_outbox "
                    "WHERE event_type = 'deal.created'"
                )
            )
        ).mappings().all()
        assert len(rows) == 1, f"expected exactly 1 deal.created, got {len(rows)}"
        row = rows[0]
        assert row["aggregate_type"] == "Deal"
        assert row["aggregate_id"] == str(deal.id)
        assert row["status"] == "pending"
        envelope = json.loads(row["payload"])
        assert envelope["payload"]["deal_id"] == str(deal.id)

        # ── 3. Publisher path: rebuild IntegrationEvent from the row ────
        event = _make_integration_event_from_outbox_row(row)
        assert event.event_type == "deal.created"
        assert event.aggregate_type == "Deal"
        assert str(event.aggregate_id) == str(deal.id)

        # ── 4. Consumer processes the event → node appears ──────────────
        consumer = GraphSyncConsumer(
            dsn="postgresql://test:test@localhost:5432/test",
            session_factory=_session_factory_for(engine),
        )
        await consumer._process(event)

        # End the test session's read transaction (opened at step 2) so the
        # consumer's committed INSERT (independent session, shared StaticPool
        # connection) is visible to the next snapshot.
        await session.commit()

        node_rows = (
            await session.execute(
                text(
                    "SELECT node_type, entity_id, source_entity_type, "
                    "source_entity_id, title, deleted_at FROM graph_nodes "
                    "WHERE source_entity_id = :eid"
                ),
                # Generic SQLAlchemy Uuid type (GraphNode.entity_id/source_entity_id
                # declare Mapped[UUID] without an explicit PG UUID type) stores
                # 32-hex-char strings on SQLite — bind in the same canonical form.
                {"eid": str(deal.id).replace("-", "")},
            )
        ).mappings().all()
        assert len(node_rows) == 1, f"expected 1 graph node, got {len(node_rows)}"
        node = node_rows[0]
        assert node["node_type"] == "Deal"
        assert node["source_entity_type"] == "Deal"
        assert node["title"] == "deal"  # consumer titles by event_type prefix
        assert node["deleted_at"] is None

        # ── 5. Idempotency: reprocessing the SAME event → still ONE node ─
        await consumer._process(event)
        node_count = (
            await session.execute(
                text(
                    "SELECT count(*) FROM graph_nodes WHERE source_entity_id = :eid"
                ),
                {"eid": str(deal.id).replace("-", "")},
            )
        ).scalar()
        assert node_count == 1, "duplicate graph node after reprocessing"

        # ── 6. Status change → existing deal.status_changed publisher ────
        with patch.object(
            _cs.ComplianceService, "_check_duplicate_transition", _no_duplicate
        ):
            await svc.change_status(deal.id, "verification", actor="integration-test")
        await session.commit()
        status_rows = (
            await session.execute(
                text(
                    "SELECT count(*) FROM event_outbox "
                    "WHERE event_type = 'deal.status_changed'"
                )
            )
        ).scalar()
        assert status_rows == 1

        # ── 7. Exactly one deal.created for the one creation ─────────────
        created_rows = (
            await session.execute(
                text("SELECT count(*) FROM event_outbox WHERE event_type = 'deal.created'")
            )
        ).scalar()
        assert created_rows == 1
