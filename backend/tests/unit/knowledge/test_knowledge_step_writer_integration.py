"""Branch B — knowledge_step writer integration tests (SQLite harness).

Интеграция execute_knowledge_step с read-only
PostgreSQLKnowledgeRevisionRepository (I15) и выделенным
PostgreSQLKnowledgeRevisionWriter:

- persist-new-revision: ревизия сохраняется, видна ПОСЛЕ закрытия сессии
  (шаг сам делает commit — контракт вызывающего);
- read-existing-revisions: следующий номер = max(revision_number)+1 по
  плоской проекции reader'а (revision_number: int);
- doc-present path: профиль документа обновляется, save вызван один раз;
- doc-missing path: save НЕ вызван (восстановленный if-doc guard).

PostgreSQL НЕ используется — только SQLite-харнесс (aiosqlite).
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

REPO_ROOT = Path(__file__).resolve().parents[4]
AB_ROOT = REPO_ROOT / "services" / "accounting_binding"

# main.py:657-663 вставляет accounting_binding в sys.path[0] на время
# bootstrap'а — повторяем то же самое для импортов domain.* / application.*
# внутри execute_knowledge_step.
if str(AB_ROOT) not in sys.path:
    sys.path.insert(0, str(AB_ROOT))

from backend.infrastructure.knowledge_persistence.postgresql_knowledge_revision_repository import (  # noqa: E402
    PostgreSQLKnowledgeRevisionRepository,
    _knowledge_revisions,
)
from backend.infrastructure.knowledge_persistence.postgresql_knowledge_revision_writer import (  # noqa: E402
    PostgreSQLKnowledgeRevisionWriter,
)
from backend.services.processing.steps import knowledge_step  # noqa: E402


# ── fixtures: SQLite harness + monkeypatched session factory ────────────


@pytest_asyncio.fixture
async def session_factory(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite://", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(_knowledge_revisions.metadata.create_all)
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    # knowledge_step импортирует async_session_factory в момент вызова
    # (function-level import) — патчим атрибут модуля backend.database.
    import backend.database as db_module

    monkeypatch.setattr(db_module, "async_session_factory", maker)
    yield maker
    await engine.dispose()


@pytest.fixture
def stub_env(monkeypatch):
    """Stub'ы pipeline-окружения без реального PG: repo → extraction result;
    DocumentRepository заглушка (в module namespace knowledge_step)."""

    class _StubPipelineRepo:
        def get_steps(self, pipeline_id):
            return [
                SimpleNamespace(
                    step_type="extraction",
                    result={
                        "document_type": "dkp",
                        "fields": {"seller_name": "ООО Альфа", "total_price": "1000"},
                        "confidence": 0.9,
                    },
                ),
                SimpleNamespace(
                    step_type="classification",
                    result={"confidence": 0.8},
                ),
                SimpleNamespace(
                    step_type="ocr",
                    result={"ocr": {"confidence": 0.7}},
                ),
            ]

    pipeline = SimpleNamespace(pipeline_id="pl-1234567890", document_id="doc-step-1")
    step = SimpleNamespace(step_id="st-1", step_type="knowledge")

    monkeypatch.setattr(
        knowledge_step, "DocumentRepository", _StubDocRepoFactory, raising=True
    )
    return SimpleNamespace(repo=_StubPipelineRepo(), pipeline=pipeline, step=step)


class _StubDoc:
    def __init__(self, organization_id="org-stub"):
        self.organization_id = organization_id
        self.profile: dict = {}


class _StubDocRepoFactory:
    """Фабрика-подмена DocumentRepository: get → _StubDoc или None."""

    calls: list = []
    doc: object = None  # class-level: тест настраивает per-test

    def __init__(self, dsn=None):
        pass

    def get(self, document_id):
        return type(self).doc

    def save(self, doc):
        type(self).calls.append(doc)


# ── helpers ──────────────────────────────────────────────────────────────


def _reset_stub(doc=None):
    _StubDocRepoFactory.calls = []
    _StubDocRepoFactory.doc = doc


async def _all_rows(session_factory) -> list:
    async with session_factory() as s:
        rows = (
            await s.execute(select(_knowledge_revisions).order_by(_knowledge_revisions.c.revision_number.asc()))
        ).mappings().all()
    # JSON-колонки: типизированный select применяет json.loads на SQLite
    # (dict), на PG driver возвращает str — нормализуем к dict.
    out = []
    for r in rows:
        row = dict(r)
        for key in ("snapshot_graph", "snapshot_provenance", "snapshot_explanation", "explanation", "metadata"):
            if isinstance(row.get(key), str):
                row[key] = json.loads(row[key])
        out.append(row)
    return out


# ── tests ────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_persist_new_revision_via_writer(session_factory, stub_env):
    """Шаг сохраняет ревизию через writer; строка видна после закрытия
    сессии (commit на стороне шага); snapshot_graph — валидный JSON с
    domain_id (реальные domain-объекты сериализованы адаптером)."""
    _reset_stub(doc=_StubDoc("org-A"))

    ok, result = await knowledge_step.execute_knowledge_step(
        stub_env.pipeline, stub_env.step, stub_env.repo
    )

    assert ok is True
    assert isinstance(result, dict)
    assert result["revision_number"] == 1
    assert result["knowledge_revision_id"] == "pipeline-pl-1234567890"

    rows = await _all_rows(session_factory)
    assert len(rows) == 1
    row = rows[0]
    assert row["revision_id"] == "pipeline-pl-1234567890"
    assert row["source_document_id"] == "doc-step-1"
    assert row["revision_number"] == 1
    assert row["processing_job_id"] == "pl-1234567890"

    # snapshot_graph: JSON (нормализован к dict в _all_rows), узлы с domain_id
    graph = row["snapshot_graph"]
    assert isinstance(graph, dict)
    node_domain_ids = {n.get("domain_id") for n in graph.get("nodes", [])}
    assert "dkp" in node_domain_ids  # DOCUMENT node: domain_id=doc_type

    # explanation: валидный JSON (объект GraphExplanation сериализован)
    explanation = row["explanation"]
    assert isinstance(explanation, dict)

    # metadata: валидный JSON с created_by из шага
    metadata = row["metadata"]
    assert metadata.get("created_by") == "pipeline:document-processing"
    assert metadata.get("organization_id") == "org-A"

    # save на документе вызван один раз (profile update)
    assert len(_StubDocRepoFactory.calls) == 1


@pytest.mark.asyncio
async def test_read_existing_revisions_advances_revision_number(session_factory, stub_env):
    """Reader возвращает плоские проекции; шаг берёт max(revision_number)+1
    (а не r.revision.revision_number.number) и пишет новую ревизию."""
    _reset_stub(doc=_StubDoc("org-A"))

    # пред-вставка: revision_number 5 для того же документа
    async with session_factory() as s:
        w = PostgreSQLKnowledgeRevisionWriter(s)
        record = SimpleNamespace(
            revision=SimpleNamespace(
                revision_id=SimpleNamespace(value="seed-rev"),
                revision_number=SimpleNamespace(number=5),
                snapshot=SimpleNamespace(
                    graph=_JsonGraph('{"nodes": [{"domain_id": "dkp"}], "edges": []}'),
                    provenance=None,
                    explanation=None,
                ),
                metadata=SimpleNamespace(created_at=datetime(2026, 10, 1, tzinfo=timezone.utc)),
            ),
            explanation='{"why": "seed"}',
            source_document_id="doc-step-1",
        )
        from domain.knowledge_tenant_context import bind_tenant

        with bind_tenant("org-A"):
            await w.save(record)
        await s.commit()

    ok, result = await knowledge_step.execute_knowledge_step(
        stub_env.pipeline, stub_env.step, stub_env.repo
    )

    assert ok is True
    assert result["revision_number"] == 6

    rows = await _all_rows(session_factory)
    assert sorted(r["revision_number"] for r in rows) == [5, 6]


@pytest.mark.asyncio
async def test_doc_present_profile_updated_and_saved_once(session_factory, stub_env):
    """doc присутствует: профиль обновлён (confidence/document_type/
    knowledge_revision_id), save вызван ровно один раз."""
    _reset_stub(doc=_StubDoc("org-A"))

    ok, result = await knowledge_step.execute_knowledge_step(
        stub_env.pipeline, stub_env.step, stub_env.repo
    )

    assert ok is True
    doc = _StubDocRepoFactory.doc
    assert doc.profile["knowledge_revision_id"] == "pipeline-pl-1234567890"
    assert doc.profile["document_type"] == "dkp"
    assert doc.profile["confidence"] == round((0.7 + 0.8 + 0.9) / 3, 2)
    assert len(_StubDocRepoFactory.calls) == 1
    assert _StubDocRepoFactory.calls[0] is doc


# stand-in совместимость: у тестовых подделок .json() есть; у реального
# домена — нет (адаптер должен покрывать оба контракта).
class _JsonGraph:
    def __init__(self, payload: str):
        self._payload = payload

    def json(self) -> str:
        return self._payload


# _domain_to_json: прямой контракт-тест адаптера writer'а
def test_domain_to_json_handles_real_domain_objects():
    from backend.infrastructure.knowledge_persistence.postgresql_knowledge_revision_writer import (
        _domain_to_json,
    )

    assert _domain_to_json(None) == "{}"
    assert _domain_to_json("") == "{}"
    assert _domain_to_json('{"a": 1}') == '{"a": 1}'

    # реальный domain-объект (frozen dataclass без .json())
    from domain.business_relationship.kg_graph import KnowledgeGraph
    from domain.business_relationship.kg_node import GraphNode
    from domain.business_relationship.kg_edge import GraphEdge
    from domain.business_relationship.kg_enums import GraphNodeType, GraphEdgeType
    from domain.business_relationship.kg_identifiers import GraphNodeId, GraphEdgeId
    from domain.business_relationship.kg_attributes import GraphAttributes, GraphMetadata as GraphMeta

    node = GraphNode(
        node_id=GraphNodeId(value="doc-root"),
        node_type=GraphNodeType.DOCUMENT,
        domain_id="dkp",
        attributes=GraphAttributes(label="Document: doc-step-1"),
        metadata=GraphMeta(created_by="pipeline:knowledge-binding"),
    )
    edge = GraphEdge(
        edge_id=GraphEdgeId(value="edge-doc-x"),
        edge_type=GraphEdgeType.REFERENCES,
        source_node=node,
        target_node=node,
    )
    graph = KnowledgeGraph(nodes=(node,), edges=(edge,))
    payload = json.loads(_domain_to_json(graph))
    assert payload["nodes"][0]["domain_id"] == "dkp"
    assert payload["nodes"][0]["node_type"] == "document"  # enum → .value (lowercase)
    assert payload["edges"][0]["edge_type"] == "references"


# ── D4/D5: organization scope, retries, numbering ───────────────────────


@pytest.mark.asyncio
async def test_missing_document_is_rejected(session_factory, stub_env):
    _reset_stub(doc=None)
    ok, message = await knowledge_step.execute_knowledge_step(
        stub_env.pipeline, stub_env.step, stub_env.repo
    )
    assert ok is False and "Document not found" in message
    assert await _all_rows(session_factory) == []


@pytest.mark.asyncio
async def test_missing_organization_is_rejected(session_factory, stub_env):
    _reset_stub(doc=_StubDoc(""))
    ok, message = await knowledge_step.execute_knowledge_step(
        stub_env.pipeline, stub_env.step, stub_env.repo
    )
    assert ok is False and "organization_id is missing" in message
    assert await _all_rows(session_factory) == []


@pytest.mark.asyncio
async def test_retry_same_pipeline_keeps_one_revision_and_number(session_factory, stub_env):
    _reset_stub(doc=_StubDoc("org-A"))
    for _ in range(2):
        ok, result = await knowledge_step.execute_knowledge_step(
            stub_env.pipeline, stub_env.step, stub_env.repo
        )
        assert ok is True
        assert result["revision_number"] == 1

    rows = await _all_rows(session_factory)
    assert len(rows) == 1
    assert rows[0]["revision_number"] == 1
    assert rows[0]["revision_id"] == "pipeline-pl-1234567890"


@pytest.mark.asyncio
async def test_sequential_pipelines_get_consecutive_numbers(session_factory, stub_env):
    _reset_stub(doc=_StubDoc("org-A"))
    p1 = SimpleNamespace(pipeline_id="pl-1111111111", document_id="doc-step-1")
    p2 = SimpleNamespace(pipeline_id="pl-2222222222", document_id="doc-step-1")

    ok1, r1 = await knowledge_step.execute_knowledge_step(p1, stub_env.step, stub_env.repo)
    ok2, r2 = await knowledge_step.execute_knowledge_step(p2, stub_env.step, stub_env.repo)

    assert ok1 and ok2
    assert sorted([r1["revision_number"], r2["revision_number"]]) == [1, 2]
    rows = await _all_rows(session_factory)
    assert len({r["revision_id"] for r in rows}) == 2


@pytest.mark.asyncio
async def test_full_pipeline_ids_do_not_collide_on_prefix(session_factory, stub_env):
    _reset_stub(doc=_StubDoc("org-A"))
    p1 = SimpleNamespace(
        pipeline_id="aaaaaaaa-1111-4111-8111-111111111111", document_id="doc-step-1"
    )
    p2 = SimpleNamespace(
        pipeline_id="aaaaaaaa-2222-4222-8222-222222222222", document_id="doc-step-1"
    )

    await knowledge_step.execute_knowledge_step(p1, stub_env.step, stub_env.repo)
    await knowledge_step.execute_knowledge_step(p2, stub_env.step, stub_env.repo)

    rows = await _all_rows(session_factory)
    assert len(rows) == 2
    assert len({r["revision_id"] for r in rows}) == 2
    assert sorted(r["revision_number"] for r in rows) == [1, 2]


@pytest.mark.asyncio
async def test_organization_scoped_read_and_no_leak(session_factory, stub_env):
    doc_id = str(uuid4())
    org_a = str(uuid4())
    org_b = str(uuid4())
    _reset_stub(doc=_StubDoc(org_a))
    pipeline = SimpleNamespace(pipeline_id="pl-org-scope", document_id=doc_id)

    ok, _ = await knowledge_step.execute_knowledge_step(
        pipeline, stub_env.step, stub_env.repo
    )
    assert ok is True

    async with session_factory() as session:
        repo = PostgreSQLKnowledgeRevisionRepository(session=session)
        own = await repo.list_for_entity(
            entity_id=UUID(doc_id), organization_id=UUID(org_a)
        )
        foreign = await repo.list_for_entity(
            entity_id=UUID(doc_id), organization_id=UUID(org_b)
        )

    assert len(own) == 1
    assert own[0].source_document_id == doc_id
    assert list(foreign) == []


@pytest.mark.asyncio
async def test_writer_failure_rolls_back(session_factory, stub_env, monkeypatch):
    _reset_stub(doc=_StubDoc("org-A"))
    import backend.infrastructure.knowledge_persistence.postgresql_knowledge_revision_writer as writer_module

    async def boom(self, record):
        raise RuntimeError("writer boom")

    monkeypatch.setattr(writer_module.PostgreSQLKnowledgeRevisionWriter, "save", boom)

    with pytest.raises(RuntimeError, match="writer boom"):
        await knowledge_step.execute_knowledge_step(
            stub_env.pipeline, stub_env.step, stub_env.repo
        )

    assert await _all_rows(session_factory) == []


@pytest.mark.asyncio
async def test_integrity_conflict_retries_once(session_factory, stub_env, monkeypatch):
    _reset_stub(doc=_StubDoc("org-A"))
    from sqlalchemy.exc import IntegrityError
    import backend.infrastructure.knowledge_persistence.postgresql_knowledge_revision_writer as writer_module

    original = writer_module.PostgreSQLKnowledgeRevisionWriter.save
    calls = {"n": 0}

    async def flaky(self, record):
        calls["n"] += 1
        if calls["n"] == 1:
            raise IntegrityError("stmt", {}, Exception("duplicate"))
        return await original(self, record)

    monkeypatch.setattr(writer_module.PostgreSQLKnowledgeRevisionWriter, "save", flaky)

    ok, result = await knowledge_step.execute_knowledge_step(
        stub_env.pipeline, stub_env.step, stub_env.repo
    )
    assert ok is True
    assert calls["n"] == 2
    rows = await _all_rows(session_factory)
    assert len(rows) == 1 and rows[0]["revision_number"] == 1
