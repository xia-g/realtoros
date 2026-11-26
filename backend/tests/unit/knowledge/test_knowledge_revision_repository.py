"""D2.5 — PostgreSQLKnowledgeRevisionRepository: тесты без mock (реальный SQL).

Проверяется production-адаптер D2.3 ``KnowledgeRevisionReader`` на реальном
SQLAlchemy-стеке (SQLite in-memory, aiosqlite — схема knowledge_revisions
совместима: text/int/timestamp/json; JSON-выражения через JSON1 json_extract /
json_each, как jsonb ``->>``/``jsonb_array_elements`` в PostgreSQL):

- entity-фильтр: source_document_id == entity_id ИЛИ узел графа ревизии
  (snapshot_graph -> nodes -> domain_id == entity_id);
- organization scope (ADR-005, строгий boundary): видимы только строки с
  ``metadata.organization_id`` == запрошенной организации (нет утечки);
- time_range / event_types / limit;
- read-only (I15): AST-аудит (нет DML, нет write-side импортов) +
  поведенческая проверка (выполняются только SELECT, таблица не меняется);
- DI wiring: timeline-route инжектирует реальный
  PostgreSQLKnowledgeRevisionRepository (проверка вызова list_for_entity с
  entity_id + organization_id). Полный real-Postgres прогон route → reader →
  БД — в backend/tests/integration/test_knowledge_timeline_api.py (smoke).

Invocation (как весь application-слой, cascade):
    PYTHONPATH=/home/xiag/real-estate-os:/home/xiag/real-estate-os/backend \
    python -m pytest backend/tests/unit/knowledge/test_knowledge_revision_repository.py -q
"""
from __future__ import annotations

import ast
from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
import pytest_asyncio
from fastapi.testclient import TestClient
from sqlalchemy import func, insert, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from backend.api.dependencies import get_session
from backend.application.knowledge import (
    KnowledgeReadService,
    KnowledgeRevisionRecord,
    KnowledgeSubject,
    SubjectType,
    TemporalRange,
    TimelineResult,
)
from backend.infrastructure.knowledge_persistence.postgresql_knowledge_revision_repository import (
    REVISION_EVENT_TYPE,
    PostgreSQLKnowledgeRevisionRepository,
    _knowledge_revisions,
)
from backend.main import create_app

_REPO_FILE = Path(
    __file__).resolve().parents[3] / "infrastructure" / "knowledge_persistence" / (
    "postgresql_knowledge_revision_repository.py"
)

ORG_A = uuid4()
ORG_B = uuid4()
ENTITY = uuid4()


def _row(
    revision_id: str,
    number: int,
    doc_id: str,
    *,
    org=None,
    created_at=None,
    entity_in_graph=None,
    extra_meta: dict | None = None,
) -> dict:
    """Строка knowledge_revisions (тестовые данные — INSERT только в тесте)."""
    metadata = dict(extra_meta or {})
    if org is not None:
        metadata["organization_id"] = str(org)
    graph: dict = {"nodes": [], "edges": []}
    if entity_in_graph is not None:
        graph["nodes"].append(
            {
                "node_id": f"node-{entity_in_graph}",
                "node_type": "deal",
                "domain_id": str(entity_in_graph),
                "attributes": {},
                "metadata": {},
            }
        )
    return {
        "revision_id": revision_id,
        "revision_number": number,
        "source_document_id": doc_id,
        "created_at": created_at,
        "snapshot_graph": graph,
        "metadata": metadata,
    }


@pytest_asyncio.fixture
async def session() -> AsyncSession:
    """Свежая SQLite in-memory БД со схемой knowledge_revisions (как
    compliance/tests/test_repository.py)."""
    engine = create_async_engine("sqlite+aiosqlite://", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(_knowledge_revisions.metadata.create_all)
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with maker() as s:
        yield s
    await engine.dispose()


@pytest_asyncio.fixture
async def repo(session: AsyncSession) -> PostgreSQLKnowledgeRevisionRepository:
    return PostgreSQLKnowledgeRevisionRepository(session)


async def _seed(session: AsyncSession, *rows: dict) -> None:
    await session.execute(insert(_knowledge_revisions), list(rows))
    await session.commit()


async def _count(session: AsyncSession) -> int:
    result = await session.execute(
        select(func.count()).select_from(_knowledge_revisions)
    )
    return int(result.scalar_one())


# ═══════════════════════════════════════════════════════════════════
# entity-фильтр
# ═══════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
async def test_returns_revisions_for_document_entity(repo, session):
    """entity_id == source_document_id → ревизии документа (org-скоуп)."""
    await _seed(
        session,
        _row("rev-1", 1, str(ENTITY), org=ORG_A, created_at=datetime(2026, 8, 1)),
        _row("rev-2", 2, str(ENTITY), org=ORG_A, created_at=datetime(2026, 8, 2)),
        _row("rev-3", 1, str(uuid4()), org=ORG_A, created_at=datetime(2026, 8, 3)),
    )
    records = await repo.list_for_entity(entity_id=ENTITY, organization_id=ORG_A)

    assert [r.revision_id for r in records] == ["rev-1", "rev-2"]  # хронологический порядок
    assert records[0].revision_number == 1
    assert records[0].source_document_id == str(ENTITY)
    assert records[0].created_at == datetime(2026, 8, 1)
    assert records[0].metadata["organization_id"] == str(ORG_A)


@pytest.mark.asyncio
async def test_matches_entity_present_in_graph_snapshot(repo, session):
    """entity найден через snapshot_graph -> nodes -> domain_id."""
    await _seed(
        session,
        _row("rev-1", 1, "doc-other", org=ORG_A, entity_in_graph=ENTITY),
        _row("rev-2", 2, "doc-other", org=ORG_A, entity_in_graph=uuid4()),
    )
    records = await repo.list_for_entity(entity_id=ENTITY, organization_id=ORG_A)
    assert [r.revision_id for r in records] == ["rev-1"]


@pytest.mark.asyncio
async def test_entity_not_found_returns_empty(repo, session):
    await _seed(
        session,
        _row("rev-1", 1, str(uuid4()), org=ORG_A, entity_in_graph=uuid4()),
    )
    records = await repo.list_for_entity(entity_id=ENTITY, organization_id=ORG_A)
    assert records == ()


# ═══════════════════════════════════════════════════════════════════
# organization scope (ADR-005, строгий boundary)
# ═══════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
async def test_org_scope_strict_no_leak(repo, session):
    """Только строки с metadata.organization_id == запрошенной организации."""
    await _seed(
        session,
        _row("rev-1", 1, str(ENTITY), org=ORG_A),
        _row("rev-2", 2, str(ENTITY), org=ORG_B),       # другая организация
        _row("rev-3", 3, str(ENTITY), org=None),        # без org — невидима
        _row("rev-4", 4, str(ENTITY), org=ORG_A),
    )
    records = await repo.list_for_entity(entity_id=ENTITY, organization_id=ORG_A)
    assert [r.revision_id for r in records] == ["rev-1", "rev-4"]

    records_b = await repo.list_for_entity(entity_id=ENTITY, organization_id=ORG_B)
    assert [r.revision_id for r in records_b] == ["rev-2"]


# ═══════════════════════════════════════════════════════════════════
# time_range / event_types / limit
# ═══════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
async def test_time_range_inclusive_bounds(repo, session):
    await _seed(
        session,
        _row("rev-1", 1, str(ENTITY), org=ORG_A, created_at=datetime(2026, 8, 1)),
        _row("rev-2", 2, str(ENTITY), org=ORG_A, created_at=datetime(2026, 8, 2)),
        _row("rev-3", 3, str(ENTITY), org=ORG_A, created_at=datetime(2026, 8, 3)),
    )
    records = await repo.list_for_entity(
        entity_id=ENTITY,
        organization_id=ORG_A,
        time_range=TemporalRange(
            start=datetime(2026, 8, 1), end=datetime(2026, 8, 2)
        ),
    )
    assert [r.revision_id for r in records] == ["rev-1", "rev-2"]


@pytest.mark.asyncio
async def test_time_range_exclusive_end(repo, session):
    await _seed(
        session,
        _row("rev-1", 1, str(ENTITY), org=ORG_A, created_at=datetime(2026, 8, 1)),
        _row("rev-2", 2, str(ENTITY), org=ORG_A, created_at=datetime(2026, 8, 2)),
    )
    records = await repo.list_for_entity(
        entity_id=ENTITY,
        organization_id=ORG_A,
        time_range=TemporalRange(
            start=datetime(2026, 8, 1),
            end=datetime(2026, 8, 2),
            inclusive_end=False,
        ),
    )
    assert [r.revision_id for r in records] == ["rev-1"]


@pytest.mark.asyncio
async def test_event_types_filter(repo, session):
    await _seed(
        session,
        _row("rev-1", 1, str(ENTITY), org=ORG_A),
        _row("rev-2", 2, str(ENTITY), org=ORG_A),
    )
    # Ревизии — события knowledge.revision: запрошен этот тип → все.
    all_records = await repo.list_for_entity(
        entity_id=ENTITY, organization_id=ORG_A, event_types=(REVISION_EVENT_TYPE,)
    )
    assert len(all_records) == 2
    # Запрошены только другие типы → пусто (ревизий среди них нет).
    none_records = await repo.list_for_entity(
        entity_id=ENTITY, organization_id=ORG_A, event_types=("deal.status_changed",)
    )
    assert none_records == ()


@pytest.mark.asyncio
async def test_limit_applied(repo, session):
    await _seed(
        session,
        _row("rev-1", 1, str(ENTITY), org=ORG_A, created_at=datetime(2026, 8, 1)),
        _row("rev-2", 2, str(ENTITY), org=ORG_A, created_at=datetime(2026, 8, 2)),
        _row("rev-3", 3, str(ENTITY), org=ORG_A, created_at=datetime(2026, 8, 3)),
    )
    records = await repo.list_for_entity(
        entity_id=ENTITY, organization_id=ORG_A, limit=2
    )
    assert [r.revision_id for r in records] == ["rev-1", "rev-2"]


# ═══════════════════════════════════════════════════════════════════
# get_by_document_id (Branch B — MCP closeout, blocker B fix)
# ═══════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
async def test_get_by_document_id_returns_matching_records_ordered(repo, session):
    """Все ревизии документа, упорядоченные по revision_number (ascending)."""
    await _seed(
        session,
        _row("doc-rev-2", 2, "doc-abc", org=ORG_A, created_at=datetime(2026, 8, 2)),
        _row("doc-rev-1", 1, "doc-abc", org=ORG_A, created_at=datetime(2026, 8, 1)),
        _row("other-rev", 1, "doc-other", org=ORG_A, created_at=datetime(2026, 8, 3)),
    )
    records = await repo.get_by_document_id("doc-abc")

    assert [r.revision_id for r in records] == ["doc-rev-1", "doc-rev-2"]
    assert [r.revision_number for r in records] == [1, 2]
    assert all(r.source_document_id == "doc-abc" for r in records)


@pytest.mark.asyncio
async def test_get_by_document_id_empty_when_no_records(repo, session):
    """Нет ревизий документа → пустой список (не ошибка)."""
    await _seed(
        session,
        _row("rev-1", 1, "doc-other", org=ORG_A),
    )
    records = await repo.get_by_document_id("doc-missing")
    assert records == []


@pytest.mark.asyncio
async def test_get_by_document_id_record_mapping_flat_contract(repo, session):
    """Маппинг: flat KnowledgeRevisionRecord (read_service), как memory-repo."""
    await _seed(
        session,
        _row(
            "doc-rev-1",
            1,
            "doc-abc",
            org=ORG_A,
            created_at=datetime(2026, 8, 1),
            extra_meta={"slice": "4c.1"},
        ),
    )
    records = await repo.get_by_document_id("doc-abc")

    assert len(records) == 1
    r = records[0]
    assert r.revision_id == "doc-rev-1"
    assert r.revision_number == 1
    assert r.source_document_id == "doc-abc"
    assert r.created_at == datetime(2026, 8, 1)
    assert r.metadata["organization_id"] == str(ORG_A)
    assert r.metadata["slice"] == "4c.1"


# ═══════════════════════════════════════════════════════════════════
# read-only (I15)
# ═══════════════════════════════════════════════════════════════════


def test_read_only_ast_audit():
    """Статический аудит: нет SQL DML, нет write-side импортов (I15)."""
    source = _REPO_FILE.read_text(encoding="utf-8")
    for dml in ("INSERT INTO", "UPDATE ", "DELETE FROM", "UPSERT"):
        assert dml not in source, f"DML literal {dml!r} found in repository"
    for call in (".add(", ".add_all(", ".commit(", ".flush(", ".delete(", "session.execute(text("):
        assert call not in source, f"write-call {call!r} found in repository"

    tree = ast.parse(source)
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            imported.add(node.module or "")
    for forbidden in ("edge_writer", "writer", "accounting_binding", "psycopg2"):
        assert not any(forbidden in name for name in imported), (
            f"write-side import {forbidden!r} found: {sorted(imported)}"
        )


@pytest.mark.asyncio
async def test_read_only_only_select_statements_and_no_mutation(repo, session):
    """Поведенчески: выполняются только SELECT; таблица не меняется."""
    await _seed(
        session,
        _row("rev-1", 1, str(ENTITY), org=ORG_A),
        _row("rev-2", 2, str(ENTITY), org=ORG_B),
    )
    before = await _count(session)

    real_execute = session.execute
    executed: list[str] = []

    async def spy(stmt, *args, **kwargs):
        compiled = str(stmt)
        executed.append(compiled)
        return await real_execute(stmt, *args, **kwargs)

    session.execute = spy  # type: ignore[method-assign]
    try:
        await repo.list_for_entity(entity_id=ENTITY, organization_id=ORG_A)
    finally:
        session.execute = real_execute  # type: ignore[method-assign]

    assert executed, "repository performed no SQL at all"
    assert all(sql.lstrip().upper().startswith("SELECT") for sql in executed), executed
    assert await _count(session) == before  # никаких DML-эффектов


# ═══════════════════════════════════════════════════════════════════
# DI wiring: timeline-route инжектирует реальный reader (D2.5)
# ═══════════════════════════════════════════════════════════════════


@pytest.fixture
def client():
    app = create_app()
    app.dependency_overrides[get_session] = lambda: AsyncMock()
    return TestClient(app)


@patch.object(
    PostgreSQLKnowledgeRevisionRepository, "list_for_entity", new_callable=AsyncMock
)
def test_timeline_route_injects_real_reader(mock_list_for_entity, client):
    """Route → KnowledgeReadService → PostgreSQLKnowledgeRevisionRepository.

    Классовый патч реального reader'а (как D2.4 мокает сервис на уровне
    класса): роут должен вызвать ``list_for_entity`` с entity_id +
    organization_id из query-контракта и сериализовать результат.
    """
    record = KnowledgeRevisionRecord(
        revision_id="rev-1",
        revision_number=1,
        source_document_id=str(ENTITY),
        created_at=datetime(2026, 8, 1),
        metadata={"organization_id": str(ORG_A)},
    )
    mock_list_for_entity.return_value = [record]

    resp = client.get(
        f"/api/v1/knowledge/timeline/deal/{ENTITY}?organization_id={ORG_A}&limit=10"
    )

    assert resp.status_code == 200
    body = resp.json()
    assert set(body) == {"items", "total", "limit", "offset"}
    assert body["total"] == 1
    assert body["items"][0]["revision_id"] == "rev-1"
    assert body["items"][0]["type"] == "knowledge.revision"

    mock_list_for_entity.assert_awaited_once()
    kwargs = mock_list_for_entity.await_args.kwargs
    assert str(kwargs["entity_id"]) == str(ENTITY)
    assert str(kwargs["organization_id"]) == str(ORG_A)
    assert kwargs["limit"] == 10


def test_read_service_timeline_with_real_reader_returns_events():
    """KnowledgeReadService.timeline + реальный reader (SQLite) → события.

    Проверка связки сервис ↔ reader без моков на реальной БД (same-loop).
    """
    import asyncio

    engine = create_async_engine("sqlite+aiosqlite://", echo=False)

    async def _run() -> TimelineResult:
        async with engine.begin() as conn:
            await conn.run_sync(_knowledge_revisions.metadata.create_all)
        maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
        async with maker() as s:
            await s.execute(
                insert(_knowledge_revisions),
                [
                    _row("rev-1", 1, str(ENTITY), org=ORG_A,
                         created_at=datetime(2026, 8, 1)),
                ],
            )
            await s.commit()
            service = KnowledgeReadService(
                session=s,
                revisions_reader=PostgreSQLKnowledgeRevisionRepository(session=s),
            )
            from backend.application.knowledge import TimelineQuery

            result = await service.timeline(
                TimelineQuery(
                    subject=KnowledgeSubject(
                        entity_id=ENTITY, subject_type=SubjectType.DEAL
                    ),
                    organization_id=ORG_A,
                )
            )
        return result

    try:
        result = asyncio.run(_run())
    finally:
        asyncio.run(engine.dispose())

    assert result.events[0]["type"] == "knowledge.revision"
    assert result.events[0]["revision_id"] == "rev-1"
    assert result.events[0]["source_document_id"] == str(ENTITY)
    assert result.metadata.total_count == 1


def test_naive_utc_normalizes_aware_bounds():
    """_naive_utc: tz-aware → naive UTC; naive/None — no-op (D2.6).

    Колонка created_at — naive timestamp (write-side пишет datetime.utcnow());
    asyncpg отклоняет tz-aware datetime для naive-колонки. FastAPI парсит
    ``2026-08-05T00:00:00Z`` в aware (TzInfo(0)) → reader нормализует границы.
    """
    from datetime import timezone

    repo = PostgreSQLKnowledgeRevisionRepository(session=AsyncMock())

    assert repo._naive_utc(None) is None
    assert repo._naive_utc(datetime(2026, 8, 5)) == datetime(2026, 8, 5)

    aware = datetime(2026, 8, 5, tzinfo=timezone.utc)
    assert repo._naive_utc(aware) == datetime(2026, 8, 5)
    assert repo._naive_utc(aware).tzinfo is None

    aware_plus3 = datetime(2026, 8, 5, 0, 0, tzinfo=timezone.utc)
    # 2026-08-05T03:00+03:00 == 2026-08-05T00:00Z
    from datetime import timedelta

    tz3 = timezone(timedelta(hours=3))
    assert repo._naive_utc(
        datetime(2026, 8, 5, 3, 0, tzinfo=tz3)
    ) == aware_plus3.replace(tzinfo=None)


def test_list_for_entity_time_range_aware_bounds_ok():
    """tz-aware date_from/date_to (как из FastAPI ``...Z``) не падает.

    Поведенческая проверка на SQLite: границы диапазона нормализуются
    _naive_utc, фильтр по created_at режет корректно (D2.6 регрессия на
    asyncpg DataError из real-PG smoke).
    """
    import asyncio
    from datetime import timezone

    engine = create_async_engine("sqlite+aiosqlite://", echo=False)

    async def _run() -> int:
        async with engine.begin() as conn:
            await conn.run_sync(_knowledge_revisions.metadata.create_all)
        maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
        async with maker() as s:
            await s.execute(
                insert(_knowledge_revisions),
                [
                    _row("tz-1", 1, str(ENTITY), org=ORG_A,
                         created_at=datetime(2026, 8, 1, 10, 0, 0)),
                    _row("tz-2", 2, str(ENTITY), org=ORG_A,
                         created_at=datetime(2026, 8, 10, 10, 0, 0)),
                ],
            )
            await s.commit()
            repo = PostgreSQLKnowledgeRevisionRepository(session=s)
            rows = await repo.list_for_entity(
                entity_id=ENTITY,
                organization_id=ORG_A,
                time_range=TemporalRange(
                    start=datetime(2026, 8, 5, tzinfo=timezone.utc),
                    end=datetime(2026, 8, 12, tzinfo=timezone.utc),
                ),
            )
            return len(rows)

    try:
        count = asyncio.run(_run())
    finally:
        asyncio.run(engine.dispose())

    assert count == 1
