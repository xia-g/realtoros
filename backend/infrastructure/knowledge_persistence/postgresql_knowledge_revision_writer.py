"""D2.5-W — PostgreSQLKnowledgeRevisionWriter: write-side адаптер knowledge_revisions.

Выделен из PostgreSQLKnowledgeRevisionRepository (Branch B — C1 writer
separation, решение оператора: сохранить инвариант I15 и разделить
read/write ответственности).

- Reader (PostgreSQLKnowledgeRevisionRepository) — read-only (I15):
  только SELECT, никаких DML-операторов, никаких импортов write-side.
- Writer (этот модуль) — владелец write-path: upsert (INSERT … ON
  CONFLICT (revision_id) DO UPDATE) в provided AsyncSession.

Session ownership: сессия инжектируется (тот же AsyncSession, что и у
reader в caller'е); writer НЕ делает commit/rollback — транзакционные
границы остаются у вызывающего кода (как и до разделения).
"""

from __future__ import annotations

import enum
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


class PostgreSQLKnowledgeRevisionWriter:
    """Write-side адаптер knowledge_revisions (upsert persistence).

    Принимает persistence-envelope (record с domain-объектом ``revision``,
    как в services/accounting_binding/application/knowledge_persistence/
    knowledge_revision_record.KnowledgeRevisionRecord) и инжектированную
    AsyncSession. Единственный метод — ``save`` (upsert).
    """

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def save(self, record) -> None:
        """Persist a knowledge revision (upsert by revision_id).

        Извлекает доменные поля (revision_id, revision_number.number,
        snapshot-графы) и выполняет INSERT … ON CONFLICT (revision_id)
        DO UPDATE. Без commit — границы транзакции у вызывающего.
        """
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

        await self._session.execute(
            text(
                """
                INSERT INTO knowledge_revisions
                (revision_id, revision_number, source_document_id, processing_job_id, created_at,
                 snapshot_graph, snapshot_provenance, snapshot_explanation, explanation, metadata)
                VALUES
                (:revision_id, :revision_number, :source_document_id, :processing_job_id, :created_at,
                 :snapshot_graph, :snapshot_provenance, :snapshot_explanation, :explanation, :metadata)
                ON CONFLICT (revision_id) DO UPDATE
                SET revision_number = EXCLUDED.revision_number,
                    source_document_id = EXCLUDED.source_document_id,
                    processing_job_id = EXCLUDED.processing_job_id,
                    created_at = EXCLUDED.created_at,
                    snapshot_graph = EXCLUDED.snapshot_graph,
                    snapshot_provenance = EXCLUDED.snapshot_provenance,
                    snapshot_explanation = EXCLUDED.snapshot_explanation,
                    explanation = EXCLUDED.explanation,
                    metadata = EXCLUDED.metadata
            """
            ),
            {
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
                # (Pre-existing upsert писал str(meta) — не-JSON; reader-сторона
                #  (_to_record) обязана json.loads — round-trip ломался.)
                "metadata": _json_dumps(meta),
            },
        )


def _json_dumps(value: dict) -> str:
    """dict → JSON-строка (datetime → ISO; не-сериализуемое → str-фолбэк)."""
    import json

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
