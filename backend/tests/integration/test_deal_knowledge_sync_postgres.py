"""Real-PostgreSQL E2E: deal event → canonical outbox → publisher → graph.

Chain under test (no storage doubles):

    stage_outbox_event_sqlalchemy()   real app.deals row + real outbox row
      → CanonicalOutboxRepository.fetch_pending()   outbox.claim_batch()
      → EventPublisher._poll_once()                real dispatch, mark_published
      → GraphSyncConsumer.consume()                real lookup, dedup, graph write
      → graph_nodes row in the Knowledge Graph

Tenant isolation is part of the assertions: the chain runs as a dedicated
NON-superuser, NOBYPASSRLS role with ``app.current_tenant_id`` bound per
session, so the forced RLS on ``app.deals`` / ``app.consumer_dedup_log``
really applies. A negative control proves an unbound session sees nothing.

Skipped unless the canonical schema is reachable through ``REALTOROS_E2E_DSN``
(falls back to ``settings.DATABASE_URL``).

``graph_nodes`` / ``graph_edges`` live in the dedicated ``knowledge`` schema
(C03 EX-5 keeps graph edges out of the governed ``app`` schema), created by the
canonical bootstrap's knowledge section.
"""

from __future__ import annotations

import os
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from backend.infrastructure.canonical_outbox_repository import CanonicalOutboxRepository

# Registers every mapped table so Deal's FKs (User, Property, Tenant) resolve.
import backend.models  # noqa: E402,F401
from backend.infrastructure.consumers.graph_sync_consumer import GraphSyncConsumer
from backend.infrastructure.event_publisher import EventPublisher
from backend.models.deal import Deal
from backend.platform.database.postgres_publisher import PostgresOutboxPublisher
from backend.platform.database.tenant_binding import stage_outbox_event_sqlalchemy

pytestmark = pytest.mark.asyncio

GRAPH_SCHEMA = "knowledge"
TEST_ROLE = "realtoros_e2e_rls"


def _async_dsn() -> str | None:
    """DSN to use, preferring the explicit E2E variable."""
    raw = os.environ.get("REALTOROS_E2E_DSN")
    if not raw:
        from backend.config import settings

        # Seeding public.tenants is admin-only (P0B); falling back to the
        # runtime DSN here turned a missing admin DSN into "permission denied
        # for table tenants" instead of a clear skip.
        raw = getattr(settings, "DATABASE_ADMIN_URL", "")
    if not raw.startswith("postgresql"):
        return None
    return raw


def _sync(dsn: str) -> str:
    return dsn.replace("postgresql+asyncpg://", "postgresql://", 1)


def _with_password(dsn: str, user: str, password: str) -> str:
    from urllib.parse import quote, urlsplit, urlunsplit

    parts = urlsplit(dsn)
    host = parts.hostname or "localhost"
    port = parts.port or 5432
    netloc = f"{user}:{quote(password, safe='')}@{host}:{port}"
    return urlunsplit((parts.scheme, netloc, parts.path, parts.query, ""))


def _to_async(dsn: str) -> str:
    if "+asyncpg" in dsn:
        return dsn
    return dsn.replace("postgresql://", "postgresql+asyncpg://", 1)


class _BoundSessionFactory:
    """Async session factory that binds ``app.current_tenant_id`` per session."""

    def __init__(self, maker: async_sessionmaker, tenant_id=None):
        self._maker = maker
        self._tenant_id = tenant_id

    def __call__(self):
        return _BoundSessionCtx(self._maker, self._tenant_id)


class _BoundSessionCtx:
    def __init__(self, maker: async_sessionmaker, tenant_id):
        self._maker = maker
        self._tenant_id = tenant_id
        self._session = None

    async def __aenter__(self):
        self._session = self._maker()
        session = await self._session.__aenter__()
        if self._tenant_id is not None:
            await session.execute(
                text(
                    "SELECT app.bind_session(CAST(:t AS uuid), NULL, 'SERVICE', 'e2e-graph-sync')"
                ),
                {"t": str(self._tenant_id)},
            )
        return session

    async def __aexit__(self, *exc_info):
        return await self._session.__aexit__(*exc_info)


@pytest.fixture(scope="function")
def pg_dsn():
    raw = _async_dsn()
    if not raw:
        pytest.skip("no PostgreSQL DSN (set REALTOROS_E2E_DSN)")
    dsn = _sync(raw)
    try:
        import psycopg2

        conn = psycopg2.connect(dsn)
    except Exception as exc:  # pragma: no cover - environment dependent
        pytest.skip(f"PostgreSQL not reachable: {exc}")
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT to_regclass('app.deals'), to_regclass('outbox.outbox_events'), "
                "to_regclass('app.consumer_dedup_log')"
            )
            if any(entry is None for entry in cur.fetchone()):
                pytest.skip("canonical schema not present in this database")
    finally:
        conn.close()
    return dsn


@pytest.fixture
def seeded(pg_dsn):
    """Seed tenant/property/user, graph schema and a restricted RLS role."""
    import psycopg2

    tenant_id = uuid.uuid4()
    user_id = uuid.uuid4()
    property_id = uuid.uuid4()
    password = uuid.uuid4().hex

    admin = psycopg2.connect(pg_dsn)
    admin.autocommit = True
    try:
        with admin.cursor() as cur:
            # Cluster-level provisioning the baseline cannot do itself: the two
            # outbox publisher functions must be owned by a BYPASSRLS role or
            # FORCE RLS + the restrictive tenant policy make them no-ops.
            cur.execute(
                "DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles "
                "WHERE rolname = 'outbox_definer') THEN "
                "CREATE ROLE outbox_definer NOLOGIN NOINHERIT BYPASSRLS; "
                "END IF; END $$"
            )
            # Ownership is resolved through pg_proc so the fixture survives the
            # 091 signature change (4-arg mark_published is dropped, mark_failed
            # is added) and never depends on one hardcoded overload.
            cur.execute(
                "DO $$ DECLARE r record; BEGIN "
                "FOR r IN SELECT p.oid::regprocedure AS sig FROM pg_proc p "
                "JOIN pg_namespace n ON n.oid = p.pronamespace "
                "WHERE n.nspname = 'outbox' "
                "AND p.proname IN ('claim_batch', 'mark_published', 'mark_failed') "
                "LOOP EXECUTE format('ALTER FUNCTION %s OWNER TO outbox_definer', r.sig); "
                "END LOOP; END $$"
            )
            cur.execute("GRANT USAGE ON SCHEMA outbox TO outbox_definer")
            cur.execute(
                "GRANT SELECT, UPDATE ON outbox.outbox_events TO outbox_definer"
            )
            cur.execute(
                "GRANT INSERT ON outbox.outbox_dead_letter TO outbox_definer"
            )
            cur.execute(
                "INSERT INTO public.tenants (tenant_id, name, tenant_type, status) "
                "VALUES (%s, 'E2E Graph Sync Tenant', 'AGENCY', 'ACTIVE')",
                (str(tenant_id),),
            )
            cur.execute(
                "INSERT INTO public.users (user_id, email, first_name, last_name) "
                "VALUES (%s, %s, 'E2E', 'Agent')",
                (str(user_id), f"e2e-{user_id.hex[:8]}@example.test"),
            )
            cur.execute(
                "INSERT INTO app.properties (property_id, tenant_id, property_type, "
                "address_raw, address_parsed, total_area) "
                "VALUES (%s, %s, 'APARTMENT', 'Test street 1', '{}'::jsonb, 64.0)",
                (str(property_id), str(tenant_id)),
            )
            # Never DROP here: this fixture may run against a shared dev database
            # that holds real graph data. The schema/tables are created when the
            # canonical bootstrap does not ship them yet, and teardown removes
            # only this test's rows.
            cur.execute(f"CREATE SCHEMA IF NOT EXISTS {GRAPH_SCHEMA}")
            cur.execute(
                f"""
                CREATE TABLE IF NOT EXISTS {GRAPH_SCHEMA}.graph_nodes (
                    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
                    tenant_id uuid NOT NULL,
                    node_type varchar(50) NOT NULL,
                    entity_id uuid NOT NULL,
                    source_entity_type varchar(50),
                    source_entity_id uuid,
                    title varchar(255) NOT NULL,
                    metadata jsonb,
                    deleted_at timestamptz,
                    created_at timestamptz NOT NULL DEFAULT now(),
                    updated_at timestamptz NOT NULL DEFAULT now()
                )
                """
            )
            cur.execute(
                f"""
                CREATE TABLE IF NOT EXISTS {GRAPH_SCHEMA}.graph_edges (
                    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
                    tenant_id uuid NOT NULL,
                    source_node_id uuid NOT NULL REFERENCES {GRAPH_SCHEMA}.graph_nodes(id)
                        ON DELETE CASCADE,
                    target_node_id uuid NOT NULL REFERENCES {GRAPH_SCHEMA}.graph_nodes(id)
                        ON DELETE CASCADE,
                    edge_type varchar(50) NOT NULL,
                    confidence double precision NOT NULL DEFAULT 1.0,
                    metadata jsonb,
                    deleted_at timestamptz,
                    created_at timestamptz NOT NULL DEFAULT now()
                )
                """
            )
            # A previous aborted run can leave the role holding grants; DROP ROLE
            # then fails with DependentObjectsStillExist. DROP OWNED clears them,
            # and is skipped when the role does not exist (it would raise).
            cur.execute(
                "DO $$ BEGIN "
                f"IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{TEST_ROLE}') THEN "
                f"EXECUTE 'DROP OWNED BY {TEST_ROLE}'; "
                "END IF; END $$"
            )
            cur.execute(f"DROP ROLE IF EXISTS {TEST_ROLE}")
            cur.execute(
                f"CREATE ROLE {TEST_ROLE} LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD '{password}'"
            )
            cur.execute(f"GRANT USAGE ON SCHEMA app, outbox, audit, {GRAPH_SCHEMA} TO {TEST_ROLE}")
            cur.execute(
                f"GRANT SELECT, INSERT ON app.deals, outbox.outbox_events TO {TEST_ROLE}"
            )
            # The writer allocates aggregate_seq itself (no definer helper in the
            # canonical DDL), and ON CONFLICT DO UPDATE needs UPDATE privilege.
            # Scoped to the counter table only: outbox_events lifecycle columns
            # stay unwritable by the request path.
            cur.execute(
                f"GRANT SELECT, INSERT, UPDATE ON outbox.aggregate_sequences TO {TEST_ROLE}"
            )
            # C04 §10.2: the audit trigger runs SECURITY INVOKER (it must see the
            # writer's tenant under RLS), so the writer needs INSERT here. Without
            # it every app.deals write fails with "permission denied for schema
            # audit" — the trigger, not the DML, is the blocker.
            cur.execute(f"GRANT SELECT, INSERT ON audit.audit_records TO {TEST_ROLE}")
            cur.execute(f"GRANT SELECT ON public.users, public.tenants TO {TEST_ROLE}")
            cur.execute(f"GRANT SELECT, INSERT, UPDATE ON app.consumer_dedup_log TO {TEST_ROLE}")
            cur.execute(
                f"GRANT SELECT, INSERT, UPDATE ON "
                f"{GRAPH_SCHEMA}.graph_nodes, {GRAPH_SCHEMA}.graph_edges TO {TEST_ROLE}"
            )
    finally:
        admin.close()

    yield {
        "admin_dsn": pg_dsn,
        "role_dsn": _to_async(_with_password(pg_dsn, TEST_ROLE, password)),
        "tenant_id": tenant_id,
        "user_id": user_id,
        "property_id": property_id,
    }

    admin = psycopg2.connect(pg_dsn)
    admin.autocommit = True
    try:
        with admin.cursor() as cur:
            # Teardown DELETEs fire the audit trigger, which requires actor +
            # tenant context; autocommit means session-level set_config.
            cur.execute(
                "SELECT set_config('app.current_tenant_id', %s, false)", (str(tenant_id),)
            )
            cur.execute("SELECT set_config('app.current_actor_type', 'SERVICE', false)")
            cur.execute(
                "SELECT set_config('app.current_service_id', 'e2e-teardown', false)"
            )
            cur.execute(
                f"DELETE FROM {GRAPH_SCHEMA}.graph_edges WHERE tenant_id = %s",
                (str(tenant_id),),
            )
            cur.execute(
                f"DELETE FROM {GRAPH_SCHEMA}.graph_nodes WHERE tenant_id = %s",
                (str(tenant_id),),
            )
            cur.execute("DELETE FROM app.consumer_dedup_log WHERE tenant_id = %s", (str(tenant_id),))
            # outbox_events FK-references tenants and only the publisher's
            # definer path can mark rows; cleanup must remove them explicitly.
            cur.execute("DELETE FROM outbox.outbox_events WHERE tenant_id = %s", (str(tenant_id),))
            cur.execute(
                "DELETE FROM outbox.aggregate_sequences WHERE aggregate_id::text IN "
                "(SELECT deal_id::text FROM app.deals WHERE tenant_id = %s)",
                (str(tenant_id),),
            )
            cur.execute("DELETE FROM app.deals WHERE tenant_id = %s", (str(tenant_id),))
            cur.execute("DELETE FROM app.properties WHERE tenant_id = %s", (str(tenant_id),))
            cur.execute("DELETE FROM public.users WHERE user_id = %s", (str(user_id),))
            cur.execute("DELETE FROM public.tenants WHERE tenant_id = %s", (str(tenant_id),))
            cur.execute(f"DROP OWNED BY {TEST_ROLE}")
            cur.execute(f"DROP ROLE IF EXISTS {TEST_ROLE}")
    finally:
        admin.close()


async def test_deal_event_reaches_knowledge_graph_under_rls(seeded):
    tenant_id = seeded["tenant_id"]
    role_dsn = seeded["role_dsn"]

    engine = create_async_engine(
        role_dsn,
        connect_args={"server_settings": {"search_path": f"{GRAPH_SCHEMA},public"}},
    )
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        # ── 1. Real write: deal row + outbox event, one transaction ────
        deal_id = uuid.uuid4()
        event_id = uuid.uuid4()
        async with _BoundSessionFactory(factory, tenant_id)() as session:
            session.add(
                Deal(
                    id=deal_id,
                    tenant_id=tenant_id,
                    property_id=seeded["property_id"],
                    lead_agent_id=seeded["user_id"],
                    deal_number=f"E2E-{deal_id.hex[:8]}",
                    transaction_price=250000,
                )
            )
            await session.flush()
            await stage_outbox_event_sqlalchemy(
                session,
                aggregate_type="Deal",
                aggregate_id=deal_id,
                event_type="deal.created",
                payload={"tenant_id": str(tenant_id), "deal_id": str(deal_id)},
                tenant_id=tenant_id,
                event_id=event_id,
            )
            await session.commit()

        # ── 2. Publisher + consumer over the real outbox ───────────────
        outbox_repo = CanonicalOutboxRepository(session_factory=factory)
        graph_consumer = GraphSyncConsumer(
            dsn=_sync(role_dsn),
            session_factory=_BoundSessionFactory(factory, tenant_id),
        )
        publisher = EventPublisher(
            dsn=_sync(role_dsn), repo=outbox_repo, batch_size=50, max_retries=3
        )
        publisher.register_consumer("deal.created", graph_consumer.consume)

        await publisher._poll_once()

        # ── 3. Assert the Knowledge Graph node + event bookkeeping ─────
        async with _BoundSessionFactory(factory, tenant_id)() as session:
            nodes = (
                (
                    await session.execute(
                        text(
                            f"SELECT node_type, title, tenant_id FROM {GRAPH_SCHEMA}.graph_nodes "
                            "WHERE source_entity_id = :deal_id AND deleted_at IS NULL"
                        ),
                        {"deal_id": str(deal_id)},
                    )
                )
                .mappings()
                .all()
            )
            outbox_row = (
                (
                    await session.execute(
                        text(
                            "SELECT status, attempts FROM outbox.outbox_events "
                            "WHERE event_id = :event_id"
                        ),
                        {"event_id": str(event_id)},
                    )
                )
                .mappings()
                .first()
            )
            dedup_row = (
                (
                    await session.execute(
                        text(
                            "SELECT event_type FROM app.consumer_dedup_log "
                            "WHERE event_id = :event_id AND tenant_id = :t"
                        ),
                        {"event_id": str(event_id), "t": str(tenant_id)},
                    )
                )
                .mappings()
                .first()
            )

        assert len(nodes) == 1, f"expected exactly one graph node, got {nodes}"
        assert nodes[0]["node_type"] == "Deal"
        assert str(nodes[0]["tenant_id"]) == str(tenant_id)
        assert outbox_row is not None, "outbox event disappeared"
        assert outbox_row["status"] == "PUBLISHED", f"event not published: {dict(outbox_row)}"
        assert dedup_row is not None, "consumer did not record dedup"
        assert dedup_row["event_type"] == "deal.created"

        # ── 4. Negative control: unbound session sees no tenant data ───
        import psycopg2

        conn = psycopg2.connect(_sync(role_dsn))
        try:
            conn.autocommit = True
            with conn.cursor() as cur:
                cur.execute("SELECT count(*) FROM app.deals")
                assert cur.fetchone()[0] == 0, "RLS leaked deals without a bound tenant"
                cur.execute("SELECT count(*) FROM app.consumer_dedup_log")
                assert cur.fetchone()[0] == 0, "RLS leaked dedup rows without a bound tenant"
        finally:
            conn.close()
    finally:
        await engine.dispose()


async def test_document_ready_reaches_runtime_with_trusted_producer_under_rls(seeded):
    """document.ready → canonical outbox → publisher → KnowledgeRuntimeConsumer.

    The consumer gates on ``event.metadata["producer"]``; outbox_events has no
    metadata column, so the producer travels inside the payload and the
    canonical adapter lifts it. Without that lift every document.ready would be
    rejected as untrusted, so this chain is asserted end to end on real
    PostgreSQL: real producer write, real claim_batch, real dedup under RLS.
    """
    tenant_id = seeded["tenant_id"]
    role_dsn = seeded["role_dsn"]

    engine = create_async_engine(
        role_dsn,
        connect_args={"server_settings": {"search_path": f"{GRAPH_SCHEMA},public"}},
    )
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        from backend.application.deal_application_service import DealApplicationService
        from backend.infrastructure.consumers.knowledge_runtime_consumer import (
            KnowledgeRuntimeConsumer,
        )

        document_id = uuid.uuid4()

        # ── 1. Real producer write on a tenant-bound session ──────────
        async with _BoundSessionFactory(factory, tenant_id)() as session:
            svc = object.__new__(DealApplicationService)
            svc._session = session
            await svc._emit_document_ready(
                str(document_id),
                organization_id=str(tenant_id),
                payload_updates={"profile": {"address": "1 RLS Way"}},
            )
            await session.commit()

        # ── 2. Real publisher → real consumer gate ────────────────────
        processed: list = []

        class _RecordingService:
            async def process(self, payload):
                processed.append(payload)

        knowledge_consumer = KnowledgeRuntimeConsumer(
            dsn=_sync(role_dsn),
            session_factory=_BoundSessionFactory(factory, tenant_id),
        )
        knowledge_consumer._service = _RecordingService()

        outbox_repo = CanonicalOutboxRepository(session_factory=factory)
        publisher = EventPublisher(
            dsn=_sync(role_dsn), repo=outbox_repo, batch_size=50, max_retries=3
        )
        publisher.register_consumer("document.ready", knowledge_consumer.consume)
        await publisher._poll_once()

        # ── 3. Assert the runtime saw it with the trusted tenant ──────
        assert len(processed) == 1, (
            "document.ready did not reach the knowledge runtime "
            "(untrusted/missing producer or dedup failure)"
        )
        assert processed[0].document_id == document_id
        assert str(processed[0].organization_id) == str(tenant_id)

        async with _BoundSessionFactory(factory, tenant_id)() as session:
            outbox_row = (
                (
                    await session.execute(
                        text(
                            "SELECT status FROM outbox.outbox_events "
                            "WHERE aggregate_id = :d AND event_type = 'document.ready'"
                        ),
                        {"d": str(document_id)},
                    )
                )
                .mappings()
                .first()
            )
            dedup_row = (
                (
                    await session.execute(
                        text(
                            "SELECT event_type FROM app.consumer_dedup_log "
                            "WHERE event_type = 'document.ready' AND tenant_id = :t"
                        ),
                        {"t": str(tenant_id)},
                    )
                )
                .mappings()
                .first()
            )

        assert outbox_row is not None and outbox_row["status"] == "PUBLISHED"
        assert dedup_row is not None, "consumer did not record dedup under RLS"
    finally:
        await engine.dispose()
