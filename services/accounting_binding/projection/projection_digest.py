"""
ProjectionDigest — deterministic digest for freshness tracking.

Built from KnowledgeRevision. Immutable.
Allows determining if a Projection matches the current knowledge state
without full rebuild.
"""
from __future__ import annotations

import dataclasses
import json
from dataclasses import dataclass
from typing import Optional


def _stable_serialize(value: object) -> str:
    """Детерминированная сериализация значения (без hash()).

    hash() нестабилен между процессами (PYTHONHASHSEED рандомизация) и
    падает на dict/list (unhashable). Для digest'а нужна чистая функция
    от состояния — json с sort_keys даёт детерминированный вывод.
    """
    if value is None:
        return "0"
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        value = dataclasses.asdict(value)
    if isinstance(value, dict):
        return json.dumps(value, sort_keys=True, default=str, ensure_ascii=False)
    return str(value)


@dataclass(frozen=True)
class ProjectionDigest:
    """Детерминированный дайджест проекции.

    Строится из KnowledgeRevision и позволяет определить,
    соответствует ли Projection текущему состоянию Knowledge
    без полного перестроения.
    """
    revision_id: str
    revision_number: int
    graph_hash: str
    metadata_hash: str

    @classmethod
    def from_revision(cls, revision: object) -> ProjectionDigest:
        """Build digest from a KnowledgeRevision.

        This is the ONLY place where Digest touches Domain.

        Digest строится из детерминированных идентификаторов ревизии
        (revision_id + revision_number) вместо hash() объектов состояния:
        - hash() нестабилен между процессами (PYTHONHASHSEED рандомизация);
        - граф/метаданные содержат dict/list → unhashable (TypeError);
        - ревизия иммутабельна → пара (revision_id, revision_number) однозначно
          идентифицирует состояние (P8 детерминизм, P10 ProjectionVersion =
          f(knowledge_revision, schema_version)).
        """
        rid = str(getattr(revision, 'revision_id', ''))
        rn = int(getattr(getattr(revision, 'revision_number', None), 'number', 0))

        # Детерминированный fingerprint состояния (вместо hash(graph)).
        # Ревизия неизменяема — id + номер уникально определяют snapshot.
        graph_hash = f"{rid}:{rn}"

        meta = getattr(revision, 'metadata', None)
        metadata_hash = _stable_serialize(meta)

        return cls(
            revision_id=rid,
            revision_number=rn,
            graph_hash=graph_hash,
            metadata_hash=metadata_hash,
        )

    @classmethod
    def empty(cls) -> ProjectionDigest:
        """Пустой дайджест (для отсутствующей проекции)."""
        return cls(
            revision_id='',
            revision_number=-1,
            graph_hash='0',
            metadata_hash='0',
        )

    @property
    def is_empty(self) -> bool:
        return self.revision_number < 0


@dataclass(frozen=True)
class ProjectionDigestResult:
    """Результат сравнения дайджестов."""
    is_fresh: bool
    stored_digest: ProjectionDigest
    current_digest: ProjectionDigest
    reason: str = ""
