"""C1 writer separation tests (Branch B, 2026-10-18).

- PostgreSQLKnowledgeRevisionWriter: append-only persistence on the SQLite
  harness (same table schema as the repository tests). A stored revision is
  never rewritten: INSERT … ON CONFLICT DO NOTHING, then a content check.
- Writer requires a bound tenant context (verified server identity).
- Reader invariants: PostgreSQLKnowledgeRevisionRepository has no save(),
  I15 AST-audit passes, writer file is the only DML holder.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import insert, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from backend.infrastructure.knowledge_persistence.postgresql_knowledge_revision_repository import (
    PostgreSQLKnowledgeRevisionRepository,
    _knowledge_revisions,
)
from backend.infrastructure.knowledge_persistence.postgresql_knowledge_revision_writer import (
    PostgreSQLKnowledgeRevisionWriter,
    _metadata_to_dict,
)

REPO_ROOT = Path(__file__).resolve().parents[4]
READER_FILE = (
    REPO_ROOT
    / "backend"
    / "infrastructure"
    / "knowledge_persistence"
    / "postgresql_knowledge_revision_repository.py"
)
WRITER_FILE = (
    REPO_ROOT
    / "backend"
    / "infrastructure"
    / "knowledge_persistence"
    / "postgresql_knowledge_revision_writer.py"
)

ORG_A = uuid4()


@pytest.fixture(autouse=True)
def bound_tenant():
    """Every write runs under a bound tenant, as in the request/worker path."""
    from domain.knowledge_tenant_context import bind_tenant

    with bind_tenant(str(ORG_A)):
        yield


@pytest_asyncio.fixture
async def session() -> AsyncSession:
    engine = create_async_engine("sqlite+aiosqlite://", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(_knowledge_revisions.metadata.create_all)
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with maker() as s:
        yield s
    await engine.dispose()


# ── domain stand-ins (frozen dataclasses mirroring accounting_binding API) ──


@dataclass(frozen=True)
class _Meta:
    created_at: datetime = field(default_factory=datetime.utcnow)


@dataclass(frozen=True)
class _Num:
    number: int


@dataclass(frozen=True)
class _Id:
    value: str

    def __str__(self) -> str:
        return self.value  # mirrors accounting_binding KnowledgeRevisionId


@dataclass(frozen=True)
class _Graph:
    payload: str = "{}"

    def json(self) -> str:
        return self.payload


@dataclass(frozen=True)
class _Snap:
    graph: _Graph
    provenance: _Graph | None = None
    explanation: _Graph | None = None


@dataclass(frozen=True)
class _Rev:
    revision_id: _Id
    revision_number: _Num
    snapshot: _Snap
    metadata: _Meta


def _record(rev_id: str, number: int, doc_id: str, created_at: datetime | None = None):
    return SimpleNamespace(
        revision=_Rev(
            revision_id=_Id(rev_id),
            revision_number=_Num(number),
            snapshot=_Snap(graph=_Graph('{"nodes": [], "edges": []}')),
            metadata=_Meta(created_at=created_at or datetime(2026, 8, 1, tzinfo=timezone.utc)),
        ),
        explanation='{"why": "test"}',
        source_document_id=doc_id,
    )


# ── writer persistence (SQLite harness — не PG integration) ──


@pytest.mark.asyncio
async def test_writer_persists_revision(session: AsyncSession):
    writer = PostgreSQLKnowledgeRevisionWriter(session)
    await writer.save(_record("w-rev-1", 1, "doc-w"))

    row = (
        await session.execute(
            select(_knowledge_revisions).where(
                _knowledge_revisions.c.revision_id == "w-rev-1"
            )
        )
    ).mappings().first()
    assert row is not None
    assert row["revision_number"] == 1
    assert row["source_document_id"] == "doc-w"
    # explanation хранится в JSONB/json-колонке → драйвер возвращает dict
    assert row["explanation"] == {"why": "test"}


@pytest.mark.asyncio
async def test_writer_never_rewrites_a_stored_revision(session: AsyncSession):
    """Same revision_id with different content → conflict; the row is unchanged."""
    from application.knowledge_persistence.knowledge_revision_repository import (
        KnowledgeRevisionConflictError,
    )

    writer = PostgreSQLKnowledgeRevisionWriter(session)
    await writer.save(_record("w-rev-1", 1, "doc-w"))
    with pytest.raises(KnowledgeRevisionConflictError):
        await writer.save(_record("w-rev-1", 2, "doc-w"))  # same PK, new content

    rows = (
        await session.execute(
            select(_knowledge_revisions).where(
                _knowledge_revisions.c.revision_id == "w-rev-1"
            )
        )
    ).mappings().all()
    assert len(rows) == 1
    assert rows[0]["revision_number"] == 1, "a stored revision was rewritten"


@pytest.mark.asyncio
async def test_writer_repeat_save_is_idempotent(session: AsyncSession):
    """Identical content for an existing revision_id is a no-op, not an UPDATE."""
    writer = PostgreSQLKnowledgeRevisionWriter(session)
    await writer.save(_record("w-rev-same", 1, "doc-same"))
    await writer.save(_record("w-rev-same", 1, "doc-same"))

    rows = (
        await session.execute(
            select(_knowledge_revisions).where(
                _knowledge_revisions.c.revision_id == "w-rev-same"
            )
        )
    ).mappings().all()
    assert len(rows) == 1
    assert rows[0]["revision_number"] == 1


@pytest.mark.asyncio
async def test_writer_requires_bound_tenant(session: AsyncSession):
    """Without a bound context the writer refuses before any SQL."""
    from domain.knowledge_tenant_context import bind_tenant

    writer = PostgreSQLKnowledgeRevisionWriter(session)
    with bind_tenant(None):
        with pytest.raises(PermissionError):
            await writer.save(_record("w-rev-unbound", 1, "doc-x"))
        with pytest.raises(PermissionError):
            await writer.save(_record("w-rev-unbound", 1, "doc-x"), tenant_id=str(ORG_A))

    rows = (
        await session.execute(select(_knowledge_revisions))
    ).mappings().all()
    assert rows == [], "an unbounded write created a row"


@pytest.mark.asyncio
async def test_writer_visible_through_reader(session: AsyncSession):
    """Write via writer → read via reader (round-trip, same session)."""
    writer = PostgreSQLKnowledgeRevisionWriter(session)
    await writer.save(_record("w-rev-2", 3, "doc-w2"))

    reader = PostgreSQLKnowledgeRevisionRepository(session)
    record = await reader.get_by_id("w-rev-2")
    assert record is not None
    assert record.revision_number == 3
    assert record.source_document_id == "doc-w2"

    docs = await reader.get_by_document_id("doc-w2")
    assert [r.revision_id for r in docs] == ["w-rev-2"]


@pytest.mark.asyncio
async def test_writer_does_not_commit(session: AsyncSession):
    """Writer не делает commit — транзакция у вызывающего (contract)."""
    writer = PostgreSQLKnowledgeRevisionWriter(session)
    await writer.save(_record("w-rev-3", 1, "doc-w3"))

    # в той же сессии видно (flush happened), но отдельное соединение не увидит
    engine = create_async_engine("sqlite+aiosqlite://")
    # (повторно использовать ту же in-memory БД нельзя — проверяем отсутствие
    # commit через исходник)
    await engine.dispose()
    src = WRITER_FILE.read_text(encoding="utf-8")
    save_block = src[src.index("async def save") : src.index("def _metadata_to_dict")]
    assert ".commit(" not in save_block
    assert ".rollback(" not in save_block


def test_metadata_to_dict_guards():
    """Frozen dataclass metadata → asdict; dict → copy; None → {}."""
    assert _metadata_to_dict(None) == {}
    assert _metadata_to_dict({"a": 1}) == {"a": 1}
    assert _metadata_to_dict(_Meta())["created_at"] is not None

    class NotIterable:
        pass

    assert _metadata_to_dict(NotIterable()) == {}


# ── reader invariants (I15) ──


def test_reader_has_no_save_method():
    """Reader-класс не имеет save() после C1 separation."""
    assert not hasattr(PostgreSQLKnowledgeRevisionRepository, "save")


def test_reader_source_has_no_dml():
    """I15 AST-audit: в reader-файле нет DML-литералов."""
    src = READER_FILE.read_text(encoding="utf-8")
    for dml in ("INSERT INTO", "UPDATE ", "DELETE FROM", "UPSERT"):
        assert dml not in src, f"DML literal {dml!r} in reader"


def test_writer_is_sole_dml_holder():
    """Writer-файл содержит append-only INSERT; UPDATE-пути нет (096)."""
    wsrc = WRITER_FILE.read_text(encoding="utf-8")
    assert "INSERT INTO knowledge_revisions" in wsrc
    assert "ON CONFLICT (revision_id) DO NOTHING" in wsrc
    assert "DO UPDATE" not in wsrc, "writer must never rewrite a stored revision"
    rsrc = READER_FILE.read_text(encoding="utf-8")
    assert "INSERT INTO" not in rsrc


def test_writer_separation_note_in_reader():
    """Reader-файл содержит навигационный комментарий к writer'у."""
    src = READER_FILE.read_text(encoding="utf-8")
    assert "PostgreSQLKnowledgeRevisionWriter" in src
