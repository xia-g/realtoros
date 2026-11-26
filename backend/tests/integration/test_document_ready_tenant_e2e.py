"""Disposable-PostgreSQL integration test: document.ready tenant chain.

Runs only when ``REALTOROS_DISPOSABLE_DSN`` points at a *temporary unix-socket*
cluster (guarded below). It exercises real SQL through the projection layer:

    event (producer metadata + payload) → consumer payload contract
        → service._load_document(organization_id=...) → projection query

Graph sync and embedding are stubbed — they are different product surfaces and
need the full schema; the tenant boundary under test lives in the read path.
"""

from __future__ import annotations

import os
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

DSN = os.environ.get("REALTOROS_DISPOSABLE_DSN", "").strip()
pytestmark = pytest.mark.skipif(not DSN, reason="REALTOROS_DISPOSABLE_DSN is not set")

ORG_A = str(uuid.uuid4())
ORG_B = str(uuid.uuid4())
DOC_A = str(uuid.uuid4())
SHARED_CHECKSUM = "a" * 64  # identical bytes uploaded by two different tenants

REQUIRED_DDL = (
    """CREATE SCHEMA IF NOT EXISTS accounting""",
    """CREATE TABLE IF NOT EXISTS public.document_intake (
           document_id text PRIMARY KEY,
           organization_id text NOT NULL,
           checksum text,
           original_filename text,
           status text DEFAULT 'UPLOADED',
           document_type text
       )""",
    """CREATE TABLE IF NOT EXISTS accounting.document_intake (
           id uuid NOT NULL DEFAULT gen_random_uuid(),
           company_id uuid NOT NULL,
           original_filename varchar(255) NOT NULL,
           file_hash varchar(64) NOT NULL,
           file_size bigint NOT NULL DEFAULT 0,
           mime_type varchar(100) NOT NULL DEFAULT '',
           classification varchar(50) NOT NULL DEFAULT 'other',
           confidence real NOT NULL DEFAULT 0,
           extracted_text text NOT NULL DEFAULT '',
           extracted_fields jsonb NOT NULL DEFAULT '{}'::jsonb,
           events_created integer NOT NULL DEFAULT 0,
           obligations_created integer NOT NULL DEFAULT 0,
           warnings text[] NOT NULL DEFAULT '{}'::text[],
           status varchar(20) NOT NULL DEFAULT 'processed',
           created_at timestamptz NOT NULL DEFAULT now(),
           final_type varchar(50) NULL DEFAULT '',
           promoted_deal_id uuid NULL,
           confidence_auto_promoted boolean NULL DEFAULT false,
           CONSTRAINT pk_document_intake PRIMARY KEY (id)
       )""",
)


def _guard_dsn() -> None:
    """Refuse anything that is not an obvious throw-away cluster."""
    from urllib.parse import parse_qs, urlparse

    parsed = urlparse(DSN)
    host = (parse_qs(parsed.query).get("host") or [""])[0]
    data_dir = os.environ.get("REALTOROS_DISPOSABLE_DATA_DIR", "")
    assert host.startswith("/tmp/hermes-pg-"), f"not a temp socket: {host!r}"
    assert data_dir.startswith("/tmp/hermes-pg-"), f"not a temp data dir: {data_dir!r}"


@pytest.fixture(scope="module")
async def engine():
    _guard_dsn()
    eng = create_async_engine(DSN, poolclass=NullPool)
    async with eng.begin() as conn:
        for ddl in REQUIRED_DDL:
            await conn.execute(sa.text(ddl))
        await conn.execute(sa.text("DELETE FROM public.document_intake"))
        await conn.execute(sa.text("DELETE FROM accounting.document_intake"))
        # The same file content exists in two tenants (checksum collision).
        for org, doc_id in ((ORG_A, DOC_A), (ORG_B, str(uuid.uuid4()))):
            await conn.execute(
                sa.text(
                    "INSERT INTO public.document_intake (document_id, organization_id, checksum, original_filename) "
                    "VALUES (:d, :o, :c, 'contract.pdf')"
                ),
                {"d": doc_id, "o": org, "c": SHARED_CHECKSUM},
            )
            await conn.execute(
                sa.text(
                    "INSERT INTO accounting.document_intake (id, company_id, file_name, file_hash, classification) "
                    "VALUES (:i, :o, 'contract.pdf', :c, 'sale_contract')"
                ),
                {"i": str(uuid.uuid4()), "o": org, "c": SHARED_CHECKSUM},
            )
    yield eng
    await eng.dispose()


@pytest.fixture
async def session(engine):
    from sqlalchemy.ext.asyncio import async_sessionmaker

    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as s:
        yield s


class TestProjectionTenantScope:
    async def test_same_tenant_read_allowed(self, session):
        from backend.services.knowledge_runtime.document_projection_layer import (
            _load_document_from_intake,
        )

        doc = await _load_document_from_intake(session, uuid.UUID(DOC_A), organization_id=ORG_A)
        assert doc is not None, "own tenant must resolve the document"
        # The projection returns the accounting intake row; verify it is the row
        # that belongs to tenant A (not the same-checksum row of tenant B).
        expected = await session.execute(
            sa.text(
                "SELECT id::text FROM accounting.document_intake "
                "WHERE company_id = CAST(:o AS uuid)"
            ),
            {"o": ORG_A},
        )
        assert str(doc.id) == expected.scalar_one()

    async def test_cross_tenant_read_denied_despite_checksum_collision(self, session):
        from backend.services.knowledge_runtime.document_projection_layer import (
            _load_document_from_intake,
        )

        doc = await _load_document_from_intake(session, uuid.UUID(DOC_A), organization_id=ORG_B)
        assert doc is None, "tenant B must not read tenant A's document via a shared checksum"
        # And the foreign tenant's own row must not leak through the checksum join.
        foreign = await _load_document_from_intake(
            session, uuid.UUID(DOC_A), organization_id=str(uuid.uuid4())
        )
        assert foreign is None

    async def test_missing_tenant_raises_before_query(self):
        from backend.services.knowledge_runtime.document_projection_layer import (
            MissingTenantContextError,
            _load_document_from_intake,
        )

        with pytest.raises(MissingTenantContextError):
            await _load_document_from_intake(None, uuid.UUID(DOC_A), organization_id="")


class TestConsumerToProjection:
    def _event(self, metadata, payload=None):
        return SimpleNamespace(
            event_id=uuid.uuid4(),
            event_type="document.ready",
            aggregate_id=DOC_A,
            payload=payload if payload is not None else {"organization_id": ORG_A},
            metadata=metadata,
        )

    async def test_trusted_producer_reaches_projection_with_tenant(self, engine):
        from sqlalchemy.ext.asyncio import async_sessionmaker

        from backend.infrastructure.consumers.knowledge_runtime_consumer import (
            KnowledgeRuntimeConsumer,
        )
        from backend.services.knowledge_runtime.payload import DocumentReadyPayload
        from backend.services.knowledge_runtime.service import KnowledgeRuntimeService

        factory = async_sessionmaker(engine, expire_on_commit=False)
        consumer = object.__new__(KnowledgeRuntimeConsumer)
        consumer._service = KnowledgeRuntimeService(factory)
        captured = {}

        async def _load(self, session, document_id, *, organization_id):
            captured["org"] = organization_id
            from backend.services.knowledge_runtime.document_projection_layer import (
                _load_document_from_intake,
            )

            return await _load_document_from_intake(session, document_id, organization_id=organization_id)

        with patch.object(KnowledgeRuntimeService, "_load_document", _load), patch.object(
            KnowledgeRuntimeService, "_ensure_chunks", AsyncMock(return_value=[])
        ), patch.object(
            KnowledgeRuntimeService, "_sync_graph_node", AsyncMock()
        ), patch(
            "backend.services.knowledge_runtime.service.EmbeddingPipeline"
        ) as pipeline_cls:
            pipeline_cls.return_value.embed_chunks = AsyncMock(return_value=0)
            await consumer._process(self._event({"producer": "promote-to-deal", "organization_id": ORG_A}))

        assert captured.get("org") == ORG_A

    async def test_unknown_producer_is_rejected_without_read(self, engine):
        from sqlalchemy.ext.asyncio import async_sessionmaker

        from backend.infrastructure.consumers.knowledge_runtime_consumer import (
            KnowledgeRuntimeConsumer,
        )
        from backend.services.knowledge_runtime.service import KnowledgeRuntimeService

        factory = async_sessionmaker(engine, expire_on_commit=False)
        consumer = object.__new__(KnowledgeRuntimeConsumer)
        consumer._service = KnowledgeRuntimeService(factory)
        calls = []

        with patch.object(
            KnowledgeRuntimeService, "_load_document", AsyncMock(side_effect=lambda *a, **k: calls.append(1))
        ):
            await consumer._process(self._event({"producer": "rogue", "organization_id": ORG_A}))
        assert calls == []

    async def test_missing_tenant_is_not_read(self, engine):
        from sqlalchemy.ext.asyncio import async_sessionmaker

        from backend.infrastructure.consumers.knowledge_runtime_consumer import (
            KnowledgeRuntimeConsumer,
        )
        from backend.services.knowledge_runtime.service import KnowledgeRuntimeService

        factory = async_sessionmaker(engine, expire_on_commit=False)
        consumer = object.__new__(KnowledgeRuntimeConsumer)
        consumer._service = KnowledgeRuntimeService(factory)
        calls = []

        with patch.object(
            KnowledgeRuntimeService, "_load_document", AsyncMock(side_effect=lambda *a, **k: calls.append(1))
        ):
            await consumer._process(self._event({"producer": "promote-to-deal"}, payload={}))
        assert calls == []
