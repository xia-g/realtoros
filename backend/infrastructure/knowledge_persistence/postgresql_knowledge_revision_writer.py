"""D2.5-W — PostgreSQLKnowledgeRevisionWriter: write-side адаптер knowledge_revisions.

Выделен из PostgreSQLKnowledgeRevisionRepository (Branch B — C1 writer
separation, решение оператора: сохранить инвариант I15 и разделить
read/write ответственности).

- Reader (PostgreSQLKnowledgeRevisionRepository) — read-only (I15):
  только SELECT, никаких DML-операторов, никаких импортов write-side.
- Writer (этот модуль) — владелец write-path: строго append-only
  (INSERT … ON CONFLICT (revision_id) DO NOTHING) в provided AsyncSession.
  Записанная ревизия не меняется: runtime-роль не имеет UPDATE
  (096_knowledge_revisions_runtime_grants.sql).

Повторная запись того же revision_id: строка остаётся прежней, содержимое
сравнивается; расхождение → KnowledgeRevisionConflictError.

Tenant: запись идёт только под привязанным серверным контекстом
(``domain.knowledge_tenant_context.bind_tenant``); без него writer падает
до SQL (``resolve_write_tenant``).

Session ownership: сессия инжектируется (тот же AsyncSession, что и у
reader в caller'е); writer НЕ делает commit/rollback — транзакционные
границы остаются у вызывающего кода (как и до разделения).
"""

from __future__ import annotations

import enum
import json
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from domain.knowledge_tenant_context import resolve_write_tenant


class PostgreSQLKnowledgeRevisionWriter:
    """Write-side адаптер knowledge_revisions (append-only persistence).

    Принимает persistence-envelope (record с domain-объектом ``revision``,
    как в services/accounting_binding/application/knowledge_persistence/
    knowledge_revision_record.KnowledgeRevisionRecord) и инжектированную
    AsyncSession. Единственный метод — ``save``.
    """

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def save(self, record, *, tenant_id: str | None = None) -> None:
        """Persist a knowledge revision once; never update an existing one.

        Извлекает доменные поля (revision_id, revision_number.number,
        snapshot-графы) и выполняет INSERT … ON CONFLICT (revision_id)
        DO NOTHING. Если строка уже есть, её содержимое не меняется:
        идентичное содержимое → no-op, расхождение →
        KnowledgeRevisionConflictError. Без commit — границы транзакции у
        вызывающего.
        """
        tenant = resolve_write_tenant(tenant_id)

        rev = record.revision
        rev_id = str(rev.revision_id)
        rev_number = rev.revision_number.number
        doc_id = record.source_document_id
        created_at = (
            rev.metadata.created_at
            if hasattr(rev.metadata, "created_at")
            else None
        )
        # Колонка created_at — TIMESTAMP (naive, write-side DDL). Домен может
        # дать aware-UTC (шаг: datetime.now(timezone.utc)); asyncpg отклоняет
        # aware для naive-колонки. Нормализуем к naive UTC — зеркально
        # reader._naive_utc (обратная операция на чтении диапазонов).
        if created_at is not None and created_at.tzinfo is not None:
            created_at = created_at.astimezone(timezone.utc).replace(tzinfo=None)
        meta = _metadata_to_dict(rev.metadata)

        # Build snapshot JSONs from the domain snapshot.
        # Real domain dataclasses (KnowledgeGraph/KnowledgeProvenance/
        # GraphExplanation) have no .json(); stand-ins in tests may have.
        # _domain_to_json handles both plus None.
        snapshot = rev.snapshot
        snapshot_graph = _domain_to_json(snapshot.graph)
        snapshot_provenance = (
            "{}"
            if getattr(snapshot, "provenance", None) is None
            else _domain_to_json(snapshot.provenance)
        )
        snapshot_explanation = (
            "{}"
            if getattr(snapshot, "explanation", None) is None
            else _domain_to_json(snapshot.explanation)
        )

        explanation_json = (
            record.explanation
            if isinstance(record.explanation, str)
            else _domain_to_json(record.explanation)
        )

        params = {
            "tenant_id": str(tenant),
            "revision_id": rev_id,
            "revision_number": rev_number,
            "source_document_id": doc_id,
            "processing_job_id": getattr(record, "processing_job_id", None),
            "created_at": created_at,
            "snapshot_graph": snapshot_graph,
            "snapshot_provenance": snapshot_provenance,
            "snapshot_explanation": snapshot_explanation,
            "explanation": explanation_json,
            # JSON-колонка: сериализуем в валидный JSON (не python-repr).
            "metadata": _json_dumps(meta),
        }

        result = await self._session.execute(
            text(
                """
                INSERT INTO knowledge_revisions
                (tenant_id, revision_id, revision_number, source_document_id,
                 processing_job_id, created_at,
                 snapshot_graph, snapshot_provenance, snapshot_explanation,
                 explanation, metadata)
                VALUES
                (:tenant_id, :revision_id, :revision_number, :source_document_id,
                 :processing_job_id, :created_at,
                 :snapshot_graph, :snapshot_provenance, :snapshot_explanation,
                 :explanation, :metadata)
                ON CONFLICT (revision_id) DO NOTHING
                """
            ),
            params,
        )

        if result.rowcount:
            return

        # The row already existed: it keeps its stored content. Compare and
        # refuse a rewrite of a stored revision.
        stored = (
            await self._session.execute(
                text(
                    """
                    SELECT revision_number, source_document_id, processing_job_id,
                           snapshot_graph, snapshot_provenance, snapshot_explanation,
                           explanation, metadata
                    FROM knowledge_revisions
                    WHERE revision_id = :revision_id
                    """
                ),
                {"revision_id": rev_id},
            )
        ).mappings().first()

        if stored is None:
            raise _conflict_error()(
                f"Revision {rev_id} exists but is not visible in the bound tenant"
            )
        if not _same_content(stored, params):
            raise _conflict_error()(
                f"Revision {rev_id} already exists with different content"
            )


def _conflict_error():
    """The application-layer conflict error (single class for every writer)."""
    from application.knowledge_persistence.knowledge_revision_repository import (
        KnowledgeRevisionConflictError,
    )

    return KnowledgeRevisionConflictError


def _as_json(value) -> Any:
    """JSON-колонка → структура; строка парсится, уже-структура — как есть."""
    if value is None:
        return {}
    if isinstance(value, (str, bytes, bytearray)):
        try:
            return json.loads(value)
        except (TypeError, ValueError):
            return value
    return value


def _canonical_graph(value: Any) -> Any:
    graph = _as_json(value)
    if not isinstance(graph, dict):
        return graph
    def _sorted(items):
        if not isinstance(items, list):
            return items
        return sorted(items, key=lambda item: json.dumps(item, sort_keys=True, default=str))
    return {"nodes": _sorted(graph.get("nodes")), "edges": _sorted(graph.get("edges"))}


def _without_created_at(value: Any) -> Any:
    meta = _as_json(value)
    if isinstance(meta, dict):
        return {k: v for k, v in meta.items() if k != "created_at"}
    return meta


def _same_content(stored, params) -> bool:
    """Revision content comparison that ignores write-time timestamps."""
    return (
        stored["revision_number"] == params["revision_number"]
        and stored["source_document_id"] == params["source_document_id"]
        and stored["processing_job_id"] == params["processing_job_id"]
        and _canonical_graph(stored["snapshot_graph"])
        == _canonical_graph(params["snapshot_graph"])
        and _as_json(stored["snapshot_provenance"])
        == _as_json(params["snapshot_provenance"])
        and _as_json(stored["snapshot_explanation"])
        == _as_json(params["snapshot_explanation"])
        and _as_json(stored["explanation"]) == _as_json(params["explanation"])
        and _without_created_at(stored["metadata"])
        == _without_created_at(params["metadata"])
    )


def _json_dumps(value: dict) -> str:
    """dict → JSON-строка (datetime → ISO; не-сериализуемое → str-фолбэк)."""
    def _default(obj):
        if isinstance(obj, datetime):
            return obj.isoformat()
        if isinstance(obj, enum.Enum):
            return obj.value
        return str(obj)

    return json.dumps(value, default=_default)


def _domain_to_json(obj) -> str:
    """Domain-объект → JSON-строка для snapshot*/explanation колонок.

    Покрывает три контракта:
    - None → "{}" (колонки nullable/с default '{}');
    - str → как есть (пустая → "{}"): тестовые подделки и уже-сериализованное;
    - .json() → вызвать (совместимость со stand-in'ами тестов);
    - dataclass → dataclasses.asdict + _json_dumps (настоящие domain-объекты:
      KnowledgeGraph/KnowledgeProvenance/GraphExplanation — чистые frozen
      dataclasses без .json(); Enum → .value, datetime → ISO);
    - прочее → "{}" (не молча терять данные молча нельзя — но writer
      не должен падать на чужих подделках).
    """
    if obj is None:
        return "{}"
    if isinstance(obj, str):
        return obj if obj.strip() else "{}"
    if hasattr(obj, "json") and callable(getattr(obj, "json")):
        try:
            return obj.json()
        except Exception:
            pass
    if hasattr(obj, "__dataclass_fields__"):
        from dataclasses import asdict

        return _json_dumps(asdict(obj))
    return "{}"


def _metadata_to_dict(metadata) -> dict:
    if metadata is None:
        return {}
    if isinstance(metadata, dict):
        return dict(metadata)
    if hasattr(metadata, "__dataclass_fields__"):
        from dataclasses import asdict

        return asdict(metadata)
    try:
        return dict(metadata)
    except TypeError:
        return {}
