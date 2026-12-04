"""D2.5 — PostgreSQLKnowledgeRevisionRepository: read-only адаптер knowledge_revisions.

Реализует протокол D2.3 ``KnowledgeRevisionReader``
(backend/application/knowledge/read_service.py) поверх реальной таблицы
``knowledge_revisions`` (write-side: services/accounting_binding, psycopg2).

Правила (Freeze v4, D2.1 §3.3, D2.3):
- read-only (I15) — только SELECT; никаких DML-операторов;
- organization scope (ADR-005, строгий boundary) — строка видима только если
  ``metadata ->> 'organization_id'`` == запрошенной организации; строки без
  org в metadata невидимы при активном scope (no org → no access);
- entity-фильтр — ревизия относится к сущности, если:
  (a) ``source_document_id`` == entity_id (документная timeline), ИЛИ
  (b) ``snapshot_graph -> 'nodes'`` содержит узел с ``domain_id`` == entity_id
      (сущность присутствует в состоянии графа ревизии);
- detерминированный порядок — created_at ASC, revision_number ASC
  (хронологическая история, как get_by_document_id в accounting_binding);
- все ревизии — события типа ``knowledge.revision``: фильтр ``event_types``
  пропускает строки только если запрошен этот тип (иной тип → пусто).

Диалект: PostgreSQL — production (``->>``, ``jsonb_array_elements``);
SQLite — тестовый харнесс (``json_extract``, ``json_each``, JSON1). Выбор по
``session.bind.dialect.name`` внутри запроса.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional, Sequence
from uuid import UUID

from sqlalchemy import (
    JSON,
    Column,
    DateTime,
    Integer,
    MetaData,
    Table,
    Text,
    UniqueConstraint,
    func,
    literal,
    literal_column,
    or_,
    select,
)
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import text

from backend.application.knowledge.query import TemporalRange
from backend.application.knowledge.read_service import KnowledgeRevisionRecord

# Тип события, в который маппятся ревизии (D2.3 timeline: events).
REVISION_EVENT_TYPE = "knowledge.revision"

# Лёгкое read-only отображение knowledge_revisions (схема — write-side,
# services/accounting_binding; I13 — backend не владеет таблицей).
_knowledge_revisions = Table(
    "knowledge_revisions",
    MetaData(),
    Column("revision_id", Text, primary_key=True),
    Column("tenant_id", Text),
    Column("revision_number", Integer),
    Column("source_document_id", Text),
    Column("processing_job_id", Text),
    Column("created_at", DateTime),
    Column("snapshot_graph", JSON),
    Column("snapshot_provenance", JSON),
    Column("snapshot_explanation", JSON),
    Column("explanation", JSON),
    Column("metadata", JSON),
    UniqueConstraint(
        "tenant_id",
        "source_document_id",
        "revision_number",
        name="uq_knowledge_revisions_tenant_source_revision",
    ),
)


class PostgreSQLKnowledgeRevisionRepository:
    """PostgreSQL-адаптер ``KnowledgeRevisionReader`` (read-only, I15).

    Инжектируется в ``KnowledgeReadService`` (DI, D2.5) для ``timeline``:
    принимает тот же ``AsyncSession``, что и остальные read-сервисы.
    """

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # ── KnowledgeRevisionReader ─────────────────────────────────

    async def list_for_entity(
        self,
        *,
        entity_id: UUID,
        organization_id: UUID,
        time_range: Optional[TemporalRange] = None,
        event_types: Sequence[str] = (),
        limit: int = 100,
    ) -> Sequence[KnowledgeRevisionRecord]:
        """Ревизии сущности в org-scope (только SELECT).

        - ``entity_id`` — source_document_id ИЛИ узел графа ревизии
          (domain_id), см. docstring пакета;
        - ``organization_id`` — строгий org scope (ADR-005): фильтр по
          ``metadata ->> 'organization_id'``;
        - ``time_range`` — фильтр по created_at (inclusive-границы);
        - ``event_types`` — пусто = все; иначе только если запрошен
          ``knowledge.revision`` (ревизии и есть события этого типа);
        - ``limit`` — максимум строк (>= 1).
        """
        if event_types and REVISION_EVENT_TYPE not in set(event_types):
            # Запрошены только другие типы событий — ревизий среди них нет.
            return ()

        dialect = self._dialect_name()
        entity_clause, org_clause = self._scope_clauses(
            dialect, entity_id=entity_id, organization_id=organization_id
        )

        stmt = select(_knowledge_revisions).where(entity_clause, org_clause)

        if time_range is not None:
            from operator import ge, gt, le, lt

            created_at = _knowledge_revisions.c.created_at
            start = self._naive_utc(time_range.start)
            end = self._naive_utc(time_range.end)
            if start is not None:
                op = ge if time_range.inclusive_start else gt
                stmt = stmt.where(op(created_at, start))
            if end is not None:
                op = le if time_range.inclusive_end else lt
                stmt = stmt.where(op(created_at, end))

        stmt = stmt.order_by(
            _knowledge_revisions.c.created_at.asc(),
            _knowledge_revisions.c.revision_number.asc(),
        ).limit(max(1, int(limit)))

        result = await self._session.execute(stmt)
        return tuple(self._to_record(row) for row in result.mappings().all())

    # NOTE (C1 writer separation, 2026-10-18): save()/upsert moved to
    # PostgreSQLKnowledgeRevisionWriter (postgresql_knowledge_revision_writer.py).
    # This class remains the read-only (I15) KnowledgeRevisionReader adapter.

    async def get_by_id(self, revision_id: str) -> Optional[KnowledgeRevisionRecord]:
        """Get a single revision by its revision_id (read-by-ID semantics).

        Returns the KnowledgeRevisionRecord if found, or None if no matching
        revision exists. This is a pure read — no upsert/ON CONFLICT logic
        applies here (upsert/ON CONFLICT belongs to
        PostgreSQLKnowledgeRevisionWriter's write path).
        """
        stmt = select(_knowledge_revisions).where(
            _knowledge_revisions.c.revision_id == revision_id
        )
        result = await self._session.execute(stmt)
        row = result.mappings().first()
        if row is None:
            return None
        return self._to_record(row)

    async def get_by_document_id(self, document_id: str) -> list[KnowledgeRevisionRecord]:
        """All revisions for a document, ordered by revision_number (ascending).

        Mirrors the MemoryKnowledgeRevisionRepository.get_by_document_id
        contract (flat KnowledgeRevisionRecord list filtered by
        ``source_document_id``).  Used by the pipeline knowledge_step to
        derive the next revision number for a document.
        """
        stmt = (
            select(_knowledge_revisions)
            .where(_knowledge_revisions.c.source_document_id == document_id)
            .order_by(_knowledge_revisions.c.revision_number.asc())
        )
        result = await self._session.execute(stmt)
        return [self._to_record(row) for row in result.mappings().all()]

    # ── Внутренние хелперы ─────────────────────────────────────

    @staticmethod
    def _naive_utc(value: Optional[datetime]) -> Optional[datetime]:
        """tz-aware граница → naive UTC (колонка created_at — naive timestamp).

        Write-side пишет ``datetime.utcnow()`` (naive UTC); колонка в PG —
        ``timestamp without time zone``. asyncpg отклоняет tz-aware datetime
        для naive-колонки (DataError "can't subtract offset-naive and
        offset-aware datetimes") — FastAPI парсит ``2026-08-05T00:00:00Z`` в
        aware (TzInfo(0)), поэтому границы диапазона нормализуются к naive
        UTC перед связыванием. Naive-вход — no-op.
        """
        if value is None or value.tzinfo is None:
            return value
        return value.astimezone(timezone.utc).replace(tzinfo=None)

    def _dialect_name(self) -> str:
        """Имя диалекта bind'а (sqlite — тестовый харнесс, иначе postgresql)."""
        bind = getattr(self._session, "bind", None)
        dialect = getattr(bind, "dialect", None)
        if dialect is not None and getattr(dialect, "name", None) == "sqlite":
            return "sqlite"
        return "postgresql"

    def _scope_clauses(self, dialect: str, *, entity_id: UUID, organization_id: UUID):
        """(entity_clause, org_clause) — JSON-выражения по диалекту."""
        entity_str = str(entity_id)
        org_str = str(organization_id)
        metadata_col = _knowledge_revisions.c.metadata
        graph_col = _knowledge_revisions.c.snapshot_graph

        if dialect == "sqlite":
            org_clause = (
                func.json_extract(metadata_col, "$.organization_id") == org_str
            )
            node_values = func.json_each(graph_col, "$.nodes").table_valued("value")
            node_match = (
                select(literal(1))
                .select_from(node_values)
                .where(
                    func.json_extract(node_values.c.value, "$.domain_id")
                    == entity_str
                )
                .exists()
            )
        else:
            # jsonb_extract_path_text — как ->>, но без кавычек JSON (jsonb -> 
            # вернул бы '"uuid"' при CAST в TEXT); симметрично sqlite json_extract.
            org_clause = (
                func.jsonb_extract_path_text(metadata_col, "organization_id")
                == org_str
            )
            node_alias = func.jsonb_array_elements(graph_col["nodes"]).alias("n")
            node_match = (
                select(literal(1))
                .select_from(node_alias)
                .where(literal_column("n.value ->> 'domain_id'") == entity_str)
                .exists()
            )

        entity_clause = or_(
            _knowledge_revisions.c.source_document_id == entity_str,
            node_match,
        )
        return entity_clause, org_clause

    @staticmethod
    def _to_record(row) -> KnowledgeRevisionRecord:
        """RowMapping → D2.3 KnowledgeRevisionRecord (read-only проекция).

        PostgreSQL returns JSON columns as strings; normalize to dict.
        """
        import json as _json

        created_at = row["created_at"]
        metadata_raw = row["metadata"]
        if isinstance(metadata_raw, str):
            try:
                metadata = _json.loads(metadata_raw)
            except _json.JSONDecodeError:
                metadata = {}
        elif isinstance(metadata_raw, dict):
            metadata = metadata_raw
        else:
            metadata = dict(metadata_raw) if metadata_raw else {}

        return KnowledgeRevisionRecord(
            revision_id=str(row["revision_id"]),
            revision_number=int(row["revision_number"]),
            source_document_id=str(row["source_document_id"]),
            created_at=created_at if isinstance(created_at, datetime) else None,
            metadata=metadata,
        )
