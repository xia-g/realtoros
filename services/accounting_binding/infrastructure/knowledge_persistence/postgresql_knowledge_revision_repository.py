"""
v2.3 — PostgreSQL implementation of KnowledgeRevisionRepository.

Implements the KnowledgeRevisionRepository Protocol using psycopg2.
Stores revision data as JSONB columns for flexibility.

Table: knowledge_revisions (migration 096_knowledge_revisions.sql)

  revision_id          TEXT PRIMARY KEY (UUID)
  revision_number      INTEGER NOT NULL
  tenant_id            UUID NOT NULL  (RLS isolation key, app.require_tenant_id())
  source_document_id   TEXT NOT NULL
  processing_job_id    TEXT
  created_at           TIMESTAMP NOT NULL
  snapshot_graph       JSONB
  snapshot_provenance  JSONB
  snapshot_explanation JSONB
  explanation          JSONB
  metadata             JSONB

The runtime role holds DML privileges only; the schema belongs to the migration.
"""
from __future__ import annotations

import contextlib
import json
from datetime import datetime
from typing import Optional

import psycopg2
import psycopg2.extras

from domain.knowledge_tenant_context import resolve_tenant, resolve_write_tenant
from domain.business_relationship.knowledge_revision_id import KnowledgeRevisionId
from domain.business_relationship.knowledge_revision_number import KnowledgeRevisionNumber
from domain.business_relationship.knowledge_revision import KnowledgeRevision
from domain.business_relationship.knowledge_snapshot import KnowledgeSnapshot
from domain.business_relationship.kg_graph import KnowledgeGraph
from domain.business_relationship.kg_provenance import KnowledgeProvenance
from domain.business_relationship.ke_explanation import GraphExplanation

from application.knowledge_persistence.knowledge_revision_record import KnowledgeRevisionRecord
from application.knowledge_persistence.knowledge_revision_repository import (
    KnowledgeRevisionConflictError,
)

from infrastructure.knowledge_persistence.postgresql_codec import (
    serialise_snapshot,
    deserialise_snapshot,
    serialise_metadata,
    deserialise_metadata,
    _ser_explanation,
    _deser_explanation,
    _dt_to_str,
    _str_to_dt,
)

# Schema is migration-managed (backend/migrations/ddl/096_knowledge_revisions.sql).
# The runtime role holds DML privileges only: a missing table is a configuration
# error and must surface as "relation does not exist", never be created here.


class PostgreSQLKnowledgeRevisionRepository:
    """PostgreSQL implementation of KnowledgeRevisionRepository.

    Semantics (same as MemoryKnowledgeRevisionRepository):
    - save() with same revision_id and identical record → idempotent success (UPSERT)
    - save() with same revision_id but different content → KnowledgeRevisionConflictError
    - get() returns None for missing revision
    - get_by_document_id() returns all revisions for a document (sorted by created_at)

    Connection management:
    - Accepts either a DSN string or an existing psycopg2 connection
    - If DSN is provided, creates a new connection per operation
    - If connection is provided, uses it directly
    """

    def __init__(
        self,
        dsn: str = "",
        connection=None,
        tenant_id: str | None = None,
    ) -> None:
        self._dsn = dsn
        self._connection = connection
        self._tenant_id = tenant_id

    # ── Connection helpers ─────────────────────────────────────

    def _resolved_tenant(self, tenant_id: str | None) -> str | None:
        """Effective tenant, taken only from the confirmed server context.

        A value passed in (call argument or constructor) may confirm the
        request-bound tenant but never override or widen it; a mismatch raises.
        """
        explicit = tenant_id if tenant_id is not None else self._tenant_id
        return resolve_tenant(explicit)

    def _bind(self, cur, tenant_id: str | None) -> None:
        """Bind the tenant prologue for this transaction.

        Without a tenant the session stays unbound: RLS policies see no tenant,
        reads return nothing and writes fail closed on
        ``tenant_id = app.require_tenant_id()``. The tenant is never derived
        from the revision or the document here — it comes from the caller's
        confirmed context.
        """
        tid = self._resolved_tenant(tenant_id)
        if tid is None:
            return
        cur.execute(
            "SELECT app.bind_session(%s::uuid, NULL, 'WORKER', %s)",
            (str(tid), "knowledge-revisions"),
        )

    @contextlib.contextmanager
    def _cursor(self, tenant_id: str | None = None, *, dict_rows: bool = False):
        """Open a cursor with the tenant bound, committing owned connections.

        A connection passed in by the caller keeps its own commit boundary; the
        binding is transaction-local, so such a caller must stay inside one
        transaction for the operation.
        """
        own_conn = self._connection is None
        if own_conn:
            if not self._dsn:
                raise RuntimeError(
                    "PostgreSQLKnowledgeRevisionRepository: no DSN or connection provided"
                )
            conn = psycopg2.connect(self._dsn)
            conn.autocommit = False
        else:
            conn = self._connection
        factory = psycopg2.extras.RealDictCursor if dict_rows else None
        try:
            with conn.cursor(cursor_factory=factory) as cur:
                self._bind(cur, tenant_id)
                yield cur
            if own_conn:
                conn.commit()
        except Exception:
            if own_conn:
                conn.rollback()
            raise
        finally:
            if own_conn:
                conn.close()

    def list_recent(
        self,
        limit: int = 200,
        *,
        tenant_id: str | None = None,
    ) -> list[dict]:
        """Recent revisions visible to the bound tenant (read-only view).

        Not part of the KnowledgeRevisionRepository protocol: it serves the
        explorer listing, which needs a projection over the store.
        """
        with self._cursor(tenant_id, dict_rows=True) as cur:
            cur.execute(
                "SELECT revision_id, revision_number, source_document_id, "
                "       created_at, metadata "
                "FROM knowledge_revisions "
                "ORDER BY created_at DESC LIMIT %s",
                (int(limit),),
            )
            return list(cur.fetchall())

    # ── Serialisation ─────────────────────────────────────────

    @staticmethod
    def _row_to_record(row: dict) -> KnowledgeRevisionRecord:
        """Convert a database row dict to KnowledgeRevisionRecord."""
        snapshot = deserialise_snapshot({
            "graph": row.get("snapshot_graph") or {},
            "provenance": row.get("snapshot_provenance"),
            "explanation": row.get("snapshot_explanation"),
        })
        explanation_data = row.get("explanation")
        explanation = _deser_explanation(explanation_data) if explanation_data else snapshot.explanation
        meta = deserialise_metadata(row.get("metadata"))
        created_at = row.get("created_at")
        if isinstance(created_at, datetime):
            dt = created_at
        else:
            dt = _str_to_dt(created_at)
        revision = KnowledgeRevision(
            revision_id=KnowledgeRevisionId(value=row["revision_id"]),
            revision_number=KnowledgeRevisionNumber(number=row["revision_number"]),
            snapshot=snapshot,
            metadata=meta,
        )
        return KnowledgeRevisionRecord(
            revision=revision,
            explanation=explanation,
            source_document_id=row["source_document_id"],
            processing_job_id=row.get("processing_job_id"),
            created_at=dt,
        )

    @staticmethod
    def _record_to_row(record: KnowledgeRevisionRecord) -> dict:
        """Convert KnowledgeRevisionRecord to database row dict."""
        rev = record.revision
        snap = serialise_snapshot(rev.snapshot)
        return {
            "revision_id": rev.revision_id.value,
            "revision_number": rev.revision_number.number,
            "source_document_id": record.source_document_id,
            "processing_job_id": record.processing_job_id,
            "created_at": record.created_at if record.created_at != datetime.min else rev.metadata.created_at,
            "snapshot_graph": json.dumps(snap["graph"] if snap else {}),
            "snapshot_provenance": json.dumps(snap["provenance"]) if snap and snap.get("provenance") else None,
            "snapshot_explanation": json.dumps(snap["explanation"]) if snap and snap.get("explanation") else None,
            "explanation": json.dumps(_ser_explanation(record.explanation)),
            "metadata": json.dumps(serialise_metadata(rev.metadata)),
        }

    # ── Repository API ────────────────────────────────────────

    def save(
        self,
        record: KnowledgeRevisionRecord,
        *,
        tenant_id: str | None = None,
    ) -> None:
        """Persist a revision record: INSERT once, never UPDATE.

        The tenant must be bound from verified server identity
        (``bind_tenant``); an explicit value only confirms it. Without a bound
        context the write is rejected before any SQL runs, even when
        ``tenant_id`` is passed (``resolve_write_tenant``).

        If revision_id already exists:
          - identical content → idempotent (ON CONFLICT DO NOTHING, no-op)
          - different content → KnowledgeRevisionConflictError
        A stored revision is never modified: the runtime role has no UPDATE.
        """
        rev_id = record.revision.revision_id.value
        row = self._record_to_row(record)
        effective_tenant = tenant_id if tenant_id is not None else self._tenant_id
        row["tenant_id"] = resolve_write_tenant(effective_tenant)

        with self._cursor(row["tenant_id"], dict_rows=True) as cur:
            cur.execute(
                "SELECT revision_id, snapshot_graph, source_document_id "
                "FROM knowledge_revisions WHERE revision_id = %s",
                (rev_id,),
            )
            existing = cur.fetchone()

            if existing:
                # Conflict detection: compare canonical content
                # (graph nodes/edges structure, source doc — skip timestamps)
                existing_graph = existing["snapshot_graph"]
                existing_nodes = sorted(existing_graph.get("nodes", []), key=lambda n: n.get("node_id", ""))
                existing_edges = sorted(existing_graph.get("edges", []), key=lambda e: e.get("edge_id", ""))
                new_graph = json.loads(row["snapshot_graph"])
                new_nodes = sorted(new_graph.get("nodes", []), key=lambda n: n.get("node_id", ""))
                new_edges = sorted(new_graph.get("edges", []), key=lambda e: e.get("edge_id", ""))

                def _strip_meta(items: list[dict]) -> list[dict]:
                    """Remove metadata timestamps for comparison."""
                    result = []
                    for item in items:
                        cleaned = {k: v for k, v in item.items() if k != "metadata"}
                        if "metadata" in item and isinstance(item["metadata"], dict):
                            cleaned["metadata"] = {
                                k: v for k, v in item["metadata"].items()
                                if k != "created_at"
                            }
                        result.append(cleaned)
                    return result

                if (_strip_meta(existing_nodes) != _strip_meta(new_nodes)
                        or _strip_meta(existing_edges) != _strip_meta(new_edges)
                        or existing["source_document_id"] != row["source_document_id"]):
                    raise KnowledgeRevisionConflictError(
                        f"Revision {rev_id} already exists with different content"
                    )
                # Idempotent: same content → no-op
                return

            # INSERT: the tenant comes from the verified bound context; the
            # default app.require_tenant_id() remains as a second fail-closed
            # net for callers that skip this repository.
            cur.execute(
                """INSERT INTO knowledge_revisions
                   (tenant_id, revision_id, revision_number, source_document_id,
                    processing_job_id, created_at,
                    snapshot_graph, snapshot_provenance, snapshot_explanation,
                    explanation, metadata)
                   VALUES (%(tenant_id)s::uuid,
                           %(revision_id)s, %(revision_number)s, %(source_document_id)s,
                           %(processing_job_id)s, %(created_at)s,
                           %(snapshot_graph)s::jsonb, %(snapshot_provenance)s::jsonb,
                           %(snapshot_explanation)s::jsonb,
                           %(explanation)s::jsonb, %(metadata)s::jsonb)
                   ON CONFLICT (revision_id) DO NOTHING""",
                row,
            )

    def get(
        self,
        revision_id: KnowledgeRevisionId,
        *,
        tenant_id: str | None = None,
    ) -> KnowledgeRevisionRecord | None:
        """Retrieve a revision record by its ID inside the tenant context."""
        with self._cursor(tenant_id, dict_rows=True) as cur:
            cur.execute(
                "SELECT * FROM knowledge_revisions WHERE revision_id = %s",
                (revision_id.value,),
            )
            row = cur.fetchone()
            if row is None:
                return None
            return self._row_to_record(row)

    def get_by_document_id(
        self,
        source_document_id: str,
        *,
        tenant_id: str | None = None,
    ) -> tuple[KnowledgeRevisionRecord, ...]:
        """Retrieve all revision records for a given source document,
        ordered by revision_number ascending, inside the tenant context."""
        with self._cursor(tenant_id, dict_rows=True) as cur:
            cur.execute(
                "SELECT * FROM knowledge_revisions WHERE source_document_id = %s "
                "ORDER BY revision_number ASC",
                (source_document_id,),
            )
            rows = cur.fetchall()
            return tuple(self._row_to_record(r) for r in rows)

    def exists(
        self,
        revision_id: KnowledgeRevisionId | str,
        *,
        tenant_id: str | None = None,
    ) -> bool:
        """Check if a revision exists by ID.
        
        Accepts both str and KnowledgeRevisionId for convenience.
        """
        rid = revision_id.value if isinstance(revision_id, KnowledgeRevisionId) else revision_id
        with self._cursor(tenant_id) as cur:
            cur.execute(
                "SELECT 1 FROM knowledge_revisions WHERE revision_id = %s",
                (rid,),
            )
            return cur.fetchone() is not None

    def __len__(self) -> int:
        """Return the number of revisions visible in the bound tenant."""
        with self._cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM knowledge_revisions")
            return cur.fetchone()[0]
