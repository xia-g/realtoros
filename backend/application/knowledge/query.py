"""D2.2 — Knowledge Query Model (application layer).

Контракты запросов/ответов Knowledge Intelligence (D2.1 §6):
5 типов запросов (search / relation / timeline / explainability / provenance),
value objects и response contracts. Модель — read-only (I15), не выполняет
SQL, graph traversal или entity resolution — только валидация и сериализация.

Boundary rules (D2.1 §2, Freeze v4):
- D1 ``SearchRequest``/``SearchResult`` НЕ расширяются — knowledge-контракты
  живут отдельно (граница D1 vs D2);
- нет зависимостей от HTTP/FastAPI — роутеры лишь транслируют transport DTO
  в эти модели;
- Entity Resolution (ADR-051) — отдельная read-граница: ``KnowledgeSubject``
  несёт уже разрешённую identity, сам её не вычисляет;
- ``KnowledgeEdgeWriter`` остаётся sole writer рёбер (I13 / ADR-052).

Правила модели (D2.2):
- immutable — все классы ``@dataclass(frozen=True)``;
- organization scope обязателен (ADR-005) — ``organization_id`` required;
- depth/result limits — жёсткие границы (traversal ≤ 6, limit ≤ 1000);
- cursor-пагинация несовместима с page-based пагинацией;
- временной диапазон валидируется (start ≤ end);
- неподдерживаемый тип (subject_type / edge_type / sort direction) → 422;
- детерминированная сортировка: стабильный порядок + tie-breaker (entity_id);
- cursor кодирует read-state (не параметры запроса).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from enum import StrEnum
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union
from uuid import UUID, uuid4

from backend.application.knowledge.errors import KnowledgeQueryValidationError

# ═══════════════════════════════════════════════════════════════════
# Жёсткие границы (D2.1 §8, §10)
# ═══════════════════════════════════════════════════════════════════

MIN_PAGE = 1
MAX_PAGE = 1000
MIN_PAGE_SIZE = 1
MAX_PAGE_SIZE = 100
DEFAULT_PAGE_SIZE = 20

MIN_TRAVERSAL_DEPTH = 0
# Согласовано с GraphTraversalService.MAX_TRAVERSAL_DEPTH (Wave C) и D2.1 §10.1.
MAX_TRAVERSAL_DEPTH = 6
DEFAULT_TRAVERSAL_DEPTH = 3

MIN_RESULT_LIMIT = 1
MAX_RESULT_LIMIT = 1000  # D2.1 §10.1: result limit 1000 items max

# D2.1 §10.2: разрешённые типы рёбер.
KNOWN_EDGE_TYPES = frozenset({"SAME_AS", "BELONGS_TO", "REFERENCES", "MENTIONED_IN"})

# P8 tie-breaker: стабильная сортировка всегда завершается (entity_id, ASC).
TIE_BREAK_FIELD = "entity_id"


# ═══════════════════════════════════════════════════════════════════
# Enum'ы
# ═══════════════════════════════════════════════════════════════════


class SubjectType(StrEnum):
    """Канонические типы субъектов Knowledge Intelligence (D2.2).

    Отличается от D1 ``EntityType`` наличием ``ENTITY`` — generic-узла
    графа (D2.1 §2: knowledge-граница оперирует сущностями графа).
    """

    DEAL = "deal"
    DOCUMENT = "document"
    ORGANIZATION = "organization"
    WORKFLOW = "workflow"
    ENTITY = "entity"


class SortOrder(StrEnum):
    """Направление сортировки (P8, D1.1 §2.4)."""

    ASC = "asc"
    DESC = "desc"


# ═══════════════════════════════════════════════════════════════════
# Value Objects
# ═══════════════════════════════════════════════════════════════════


@dataclass(frozen=True)
class KnowledgeSubject:
    """Разрешённая identity субъекта knowledge-запроса (ADR-051).

    ``resolved_identity`` — результат Entity Resolution, несётся в запросе
    как read-state; модель НЕ выполняет resolution (D2.1 §5).
    """

    entity_id: UUID
    subject_type: SubjectType
    resolved_identity: Optional[str] = None

    def __post_init__(self) -> None:
        if self.entity_id is None:
            raise KnowledgeQueryValidationError("subject.entity_id cannot be empty")
        if not isinstance(self.entity_id, UUID):
            object.__setattr__(self, "entity_id", _coerce_uuid(self.entity_id, "subject.entity_id"))
        if not isinstance(self.subject_type, SubjectType):
            object.__setattr__(
                self, "subject_type", _coerce_enum(self.subject_type, SubjectType, "subject.subject_type")
            )
        if not self.resolved_identity:
            object.__setattr__(self, "resolved_identity", str(self.entity_id))

    def to_dict(self) -> Dict[str, Any]:
        return {
            "entity_id": str(self.entity_id),
            "subject_type": self.subject_type.value,
            "resolved_identity": self.resolved_identity,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "KnowledgeSubject":
        return cls(
            entity_id=data["entity_id"],
            subject_type=data["subject_type"],
            resolved_identity=data.get("resolved_identity"),
        )


@dataclass(frozen=True)
class EntityReference:
    """Ссылка на сущность в knowledge-графе (используется в результатах)."""

    entity_id: UUID
    subject_type: SubjectType
    resolved_identity: Optional[str] = None

    def __post_init__(self) -> None:
        if self.entity_id is None:
            raise KnowledgeQueryValidationError("reference.entity_id cannot be empty")
        if not isinstance(self.entity_id, UUID):
            object.__setattr__(self, "entity_id", _coerce_uuid(self.entity_id, "reference.entity_id"))
        if not isinstance(self.subject_type, SubjectType):
            object.__setattr__(
                self, "subject_type", _coerce_enum(self.subject_type, SubjectType, "reference.subject_type")
            )
        if not self.resolved_identity:
            object.__setattr__(self, "resolved_identity", str(self.entity_id))

    def to_dict(self) -> Dict[str, Any]:
        return {
            "entity_id": str(self.entity_id),
            "subject_type": self.subject_type.value,
            "resolved_identity": self.resolved_identity,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "EntityReference":
        return cls(
            entity_id=data["entity_id"],
            subject_type=data["subject_type"],
            resolved_identity=data.get("resolved_identity"),
        )


@dataclass(frozen=True)
class SourceReference:
    """Ссылка на источник (документ и/или событие) для provenance-цепочки."""

    source_document_id: Optional[UUID] = None
    source_event_id: Optional[UUID] = None
    source_name: Optional[str] = None

    def __post_init__(self) -> None:
        for attr in ("source_document_id", "source_event_id"):
            value = getattr(self, attr)
            if value is not None and not isinstance(value, UUID):
                object.__setattr__(self, attr, _coerce_uuid(value, f"source.{attr}"))

    def to_dict(self) -> Dict[str, Any]:
        return {
            "source_document_id": str(self.source_document_id) if self.source_document_id else None,
            "source_event_id": str(self.source_event_id) if self.source_event_id else None,
            "source_name": self.source_name,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "SourceReference":
        return cls(
            source_document_id=data.get("source_document_id"),
            source_event_id=data.get("source_event_id"),
            source_name=data.get("source_name"),
        )


@dataclass(frozen=True)
class TemporalRange:
    """Валидированный временной диапазон (start ≤ end, date→datetime)."""

    start: Optional[datetime] = None
    end: Optional[datetime] = None
    inclusive_start: bool = True
    inclusive_end: bool = True

    def __post_init__(self) -> None:
        if isinstance(self.start, str):
            object.__setattr__(self, "start", _coerce_datetime(self.start, "range.start"))
        if isinstance(self.end, str):
            object.__setattr__(self, "end", _coerce_datetime(self.end, "range.end"))
        # date → datetime нормализация
        if isinstance(self.start, date) and not isinstance(self.start, datetime):
            object.__setattr__(self, "start", datetime.combine(self.start, datetime.min.time()))
        if isinstance(self.end, date) and not isinstance(self.end, datetime):
            object.__setattr__(self, "end", datetime.combine(self.end, datetime.max.time()))
        if self.start is not None and self.end is not None and self.start > self.end:
            raise KnowledgeQueryValidationError(
                f"time range start {self.start.isoformat()} cannot be after end {self.end.isoformat()}"
            )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "start": self.start.isoformat() if self.start else None,
            "end": self.end.isoformat() if self.end else None,
            "inclusive_start": self.inclusive_start,
            "inclusive_end": self.inclusive_end,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "TemporalRange":
        return cls(
            start=data.get("start"),
            end=data.get("end"),
            inclusive_start=data.get("inclusive_start", True),
            inclusive_end=data.get("inclusive_end", True),
        )


@dataclass(frozen=True)
class TraversalLimit:
    """Лимиты обхода графа — жёсткие границы (D2.1 §10.1, depth ≤ 6)."""

    max_depth: int = DEFAULT_TRAVERSAL_DEPTH
    default_depth: int = 1

    def __post_init__(self) -> None:
        if not isinstance(self.max_depth, int) or isinstance(self.max_depth, bool):
            raise KnowledgeQueryValidationError(f"max_depth must be an int, got {self.max_depth!r}")
        if not MIN_TRAVERSAL_DEPTH <= self.max_depth <= MAX_TRAVERSAL_DEPTH:
            raise KnowledgeQueryValidationError(
                f"max_depth must be between {MIN_TRAVERSAL_DEPTH} and {MAX_TRAVERSAL_DEPTH}, "
                f"got {self.max_depth}"
            )
        if not MIN_TRAVERSAL_DEPTH <= self.default_depth <= self.max_depth:
            raise KnowledgeQueryValidationError(
                f"default_depth must be between {MIN_TRAVERSAL_DEPTH} and max_depth "
                f"({self.max_depth}), got {self.default_depth}"
            )

    def to_dict(self) -> Dict[str, Any]:
        return {"max_depth": self.max_depth, "default_depth": self.default_depth}

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "TraversalLimit":
        return cls(
            max_depth=data.get("max_depth", DEFAULT_TRAVERSAL_DEPTH),
            default_depth=data.get("default_depth", 1),
        )


@dataclass(frozen=True)
class KnowledgeCursor:
    """Cursor для server-side пагинации.

    Кодирует read-state (позицию чтения), НЕ параметры запроса:
    ``cursor_id`` — идентификатор read-сессии, ``page_token`` — непрозрачный
    токен позиции. Несовместим с page-based пагинацией (валидируется в
    ``KnowledgeSearchQuery``).
    """

    cursor_id: UUID = field(default_factory=uuid4)
    page_token: Optional[str] = None

    def __post_init__(self) -> None:
        if self.cursor_id is None:
            raise KnowledgeQueryValidationError("cursor.cursor_id cannot be empty")
        if not isinstance(self.cursor_id, UUID):
            object.__setattr__(self, "cursor_id", _coerce_uuid(self.cursor_id, "cursor.cursor_id"))
        if self.page_token is not None and not self.page_token.strip():
            raise KnowledgeQueryValidationError("cursor.page_token cannot be empty")

    def to_dict(self) -> Dict[str, Any]:
        return {"cursor_id": str(self.cursor_id), "page_token": self.page_token}

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "KnowledgeCursor":
        return cls(cursor_id=data["cursor_id"], page_token=data.get("page_token"))


@dataclass(frozen=True)
class ConfidenceThreshold:
    """Порог уверенности (0.0–1.0) для relation/поисковых запросов."""

    min_confidence: float = 0.5

    def __post_init__(self) -> None:
        if isinstance(self.min_confidence, bool) or not isinstance(self.min_confidence, (int, float)):
            raise KnowledgeQueryValidationError(
                f"min_confidence must be a number, got {self.min_confidence!r}"
            )
        value = float(self.min_confidence)
        if not 0.0 <= value <= 1.0:
            raise KnowledgeQueryValidationError(
                f"min_confidence must be between 0.0 and 1.0, got {value}"
            )
        object.__setattr__(self, "min_confidence", value)

    def to_dict(self) -> Dict[str, Any]:
        return {"min_confidence": self.min_confidence}

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ConfidenceThreshold":
        return cls(min_confidence=data.get("min_confidence", 0.5))


SortKey = Tuple[str, SortOrder]


def with_tie_breaker(
    sort: Sequence[SortKey], tie_break_field: str = TIE_BREAK_FIELD
) -> Tuple[SortKey, ...]:
    """Стабильная сортировка + tie-breaker (P8).

    Возвращает кортеж ключей сортировки, всегда завершающийся
    ``(tie_break_field, ASC)`` — если он ещё не присутствует. Гарантирует
    детерминированный порядок результатов (D2.1 §8.2).
    """
    keys = list(sort)
    if not any(field == tie_break_field for field, _ in keys):
        keys.append((tie_break_field, SortOrder.ASC))
    return tuple(keys)


# ═══════════════════════════════════════════════════════════════════
# Query Types
# ═══════════════════════════════════════════════════════════════════


@dataclass(frozen=True)
class KnowledgeSearchQuery:
    """Knowledge Search (D2.1 §6.1): семантический поиск по графу знаний.

    Граница D1 vs D2 (D2.1 §2): НЕ расширяет D1 ``SearchRequest`` —
    отдельный контракт с графовой структурой, confidence и provenance.
    """

    subject: KnowledgeSubject
    query: str
    organization_id: UUID
    filters: Dict[str, Any] = field(default_factory=dict)
    sort: Sequence[SortKey] = field(default_factory=tuple)
    cursor: Optional[KnowledgeCursor] = None
    page: Optional[int] = None
    page_size: Optional[int] = None
    knowledge_revision_id: Optional[UUID] = None
    source_document_id: Optional[UUID] = None
    correlation_id: Optional[str] = None
    deterministic_ordering: bool = True

    def __post_init__(self) -> None:
        # --- subject ---
        if self.subject is None:
            raise KnowledgeQueryValidationError("subject cannot be empty")
        if not isinstance(self.subject, KnowledgeSubject):
            if isinstance(self.subject, dict):
                object.__setattr__(self, "subject", KnowledgeSubject.from_dict(self.subject))
            else:
                raise KnowledgeQueryValidationError("subject must be a KnowledgeSubject")

        # --- query ---
        if not self.query or not self.query.strip():
            raise KnowledgeQueryValidationError("query cannot be empty")
        object.__setattr__(self, "query", self.query.strip())

        # --- filters ---
        if self.filters is None:
            object.__setattr__(self, "filters", {})

        # --- organization scope (обязателен, ADR-005) ---
        object.__setattr__(self, "organization_id", _require_org_scope(self.organization_id))

        # --- пагинация: cursor XOR page-based ---
        if self.cursor is not None and (self.page is not None or self.page_size is not None):
            raise KnowledgeQueryValidationError(
                "cursor pagination is incompatible with page-based pagination (page/page_size)"
            )
        if self.cursor is not None:
            if not isinstance(self.cursor, KnowledgeCursor):
                if isinstance(self.cursor, dict):
                    object.__setattr__(self, "cursor", KnowledgeCursor.from_dict(self.cursor))
                else:
                    raise KnowledgeQueryValidationError("cursor must be a KnowledgeCursor")
        else:
            page = self.page if self.page is not None else MIN_PAGE
            page_size = self.page_size if self.page_size is not None else DEFAULT_PAGE_SIZE
            if not MIN_PAGE <= page <= MAX_PAGE:
                raise KnowledgeQueryValidationError(
                    f"page must be between {MIN_PAGE} and {MAX_PAGE}, got {page}"
                )
            if not MIN_PAGE_SIZE <= page_size <= MAX_PAGE_SIZE:
                raise KnowledgeQueryValidationError(
                    f"page_size must be between {MIN_PAGE_SIZE} and {MAX_PAGE_SIZE}, got {page_size}"
                )
            object.__setattr__(self, "page", page)
            object.__setattr__(self, "page_size", page_size)

        # --- sort: нормализация + tie-breaker (P8) ---
        object.__setattr__(self, "sort", _normalize_sort(self.sort, "sort"))
        if self.deterministic_ordering:
            object.__setattr__(self, "sort", with_tie_breaker(self.sort))

        # --- UUID-поля ---
        if self.knowledge_revision_id is not None and not isinstance(self.knowledge_revision_id, UUID):
            object.__setattr__(
                self, "knowledge_revision_id", _coerce_uuid(self.knowledge_revision_id, "knowledge_revision_id")
            )
        if self.source_document_id is not None and not isinstance(self.source_document_id, UUID):
            object.__setattr__(self, "source_document_id", _coerce_uuid(self.source_document_id, "source_document_id"))

        # --- correlation_id ---
        if not self.correlation_id:
            object.__setattr__(self, "correlation_id", f"knowledge-search-{uuid4()}")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "subject": self.subject.to_dict(),
            "query": self.query,
            "organization_id": str(self.organization_id),
            "filters": self.filters,
            "sort": [[field, direction.value] for field, direction in self.sort],
            "cursor": self.cursor.to_dict() if self.cursor else None,
            "page": self.page,
            "page_size": self.page_size,
            "knowledge_revision_id": str(self.knowledge_revision_id) if self.knowledge_revision_id else None,
            "source_document_id": str(self.source_document_id) if self.source_document_id else None,
            "correlation_id": self.correlation_id,
            "deterministic_ordering": self.deterministic_ordering,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "KnowledgeSearchQuery":
        return cls(
            subject=data["subject"],
            query=data["query"],
            organization_id=data["organization_id"],
            filters=data.get("filters"),
            sort=data.get("sort"),
            cursor=data.get("cursor"),
            page=data.get("page"),
            page_size=data.get("page_size"),
            knowledge_revision_id=data.get("knowledge_revision_id"),
            source_document_id=data.get("source_document_id"),
            correlation_id=data.get("correlation_id"),
            deterministic_ordering=data.get("deterministic_ordering", True),
        )


@dataclass(frozen=True)
class RelationQuery:
    """Cross-document / graph relation query (D2.1 §6.1, traverse paths).

    ``depth`` — жёсткая граница обхода (≤ 6), ``edge_types`` валидируются
    по ``KNOWN_EDGE_TYPES`` (D2.1 §10.2), ``confidence`` — порог ADR-051.
    """

    source: KnowledgeSubject
    organization_id: UUID
    target: Optional[KnowledgeSubject] = None
    depth: int = 1
    edge_types: Sequence[str] = field(default_factory=tuple)
    confidence: Union[ConfidenceThreshold, float] = field(
        default_factory=lambda: ConfidenceThreshold(min_confidence=0.5)
    )
    limit: int = 100
    source_reference: Optional[SourceReference] = None

    def __post_init__(self) -> None:
        if self.source is None:
            raise KnowledgeQueryValidationError("source cannot be empty")
        if not isinstance(self.source, KnowledgeSubject):
            if isinstance(self.source, dict):
                object.__setattr__(self, "source", KnowledgeSubject.from_dict(self.source))
            else:
                raise KnowledgeQueryValidationError("source must be a KnowledgeSubject")

        object.__setattr__(self, "organization_id", _require_org_scope(self.organization_id))

        if self.target is not None and not isinstance(self.target, KnowledgeSubject):
            if isinstance(self.target, dict):
                object.__setattr__(self, "target", KnowledgeSubject.from_dict(self.target))
            else:
                raise KnowledgeQueryValidationError("target must be a KnowledgeSubject")

        if not isinstance(self.depth, int) or isinstance(self.depth, bool):
            raise KnowledgeQueryValidationError(f"depth must be an int, got {self.depth!r}")
        if not MIN_TRAVERSAL_DEPTH <= self.depth <= MAX_TRAVERSAL_DEPTH:
            raise KnowledgeQueryValidationError(
                f"depth must be between {MIN_TRAVERSAL_DEPTH} and {MAX_TRAVERSAL_DEPTH}, got {self.depth}"
            )

        # edge_types: валидация по разрешённым типам рёбер
        normalized_types: List[str] = []
        for edge_type in (self.edge_types or ()):
            if not isinstance(edge_type, str) or not edge_type.strip():
                raise KnowledgeQueryValidationError(f"edge_type must be a non-empty string, got {edge_type!r}")
            canonical = edge_type.strip().upper()
            if canonical not in KNOWN_EDGE_TYPES:
                raise KnowledgeQueryValidationError(
                    f"unsupported edge_type: {edge_type!r} (allowed: {sorted(KNOWN_EDGE_TYPES)})"
                )
            normalized_types.append(canonical)
        object.__setattr__(self, "edge_types", tuple(normalized_types))

        # confidence: float → ConfidenceThreshold
        if isinstance(self.confidence, (int, float)) and not isinstance(self.confidence, bool):
            object.__setattr__(self, "confidence", ConfidenceThreshold(min_confidence=float(self.confidence)))
        elif not isinstance(self.confidence, ConfidenceThreshold):
            if isinstance(self.confidence, dict):
                object.__setattr__(self, "confidence", ConfidenceThreshold.from_dict(self.confidence))
            else:
                raise KnowledgeQueryValidationError("confidence must be a ConfidenceThreshold or float")

        if not isinstance(self.limit, int) or isinstance(self.limit, bool):
            raise KnowledgeQueryValidationError(f"limit must be an int, got {self.limit!r}")
        if not MIN_RESULT_LIMIT <= self.limit <= MAX_RESULT_LIMIT:
            raise KnowledgeQueryValidationError(
                f"limit must be between {MIN_RESULT_LIMIT} and {MAX_RESULT_LIMIT}, got {self.limit}"
            )

        if self.source_reference is not None and not isinstance(self.source_reference, SourceReference):
            if isinstance(self.source_reference, dict):
                object.__setattr__(self, "source_reference", SourceReference.from_dict(self.source_reference))
            else:
                raise KnowledgeQueryValidationError("source_reference must be a SourceReference")

    def to_dict(self) -> Dict[str, Any]:
        confidence = self.confidence
        if not isinstance(confidence, ConfidenceThreshold):
            confidence = ConfidenceThreshold(min_confidence=float(confidence))
        return {
            "source": self.source.to_dict(),
            "organization_id": str(self.organization_id),
            "target": self.target.to_dict() if self.target else None,
            "depth": self.depth,
            "edge_types": list(self.edge_types),
            "confidence": confidence.to_dict(),
            "limit": self.limit,
            "source_reference": self.source_reference.to_dict() if self.source_reference else None,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "RelationQuery":
        return cls(
            source=data["source"],
            organization_id=data["organization_id"],
            target=data.get("target"),
            depth=data.get("depth", 1),
            edge_types=data.get("edge_types"),
            confidence=data.get("confidence", ConfidenceThreshold(min_confidence=0.5)),
            limit=data.get("limit", 100),
            source_reference=data.get("source_reference"),
        )


@dataclass(frozen=True)
class TimelineQuery:
    """Timeline query (D2.1 §6.1): события сущности/сделки/организации."""

    subject: KnowledgeSubject
    organization_id: UUID
    time_range: Optional[TemporalRange] = None
    event_types: Sequence[str] = field(default_factory=tuple)
    filters: Dict[str, Any] = field(default_factory=dict)
    limit: int = 100
    source_document_id: Optional[UUID] = None
    correlation_id: Optional[str] = None

    def __post_init__(self) -> None:
        if self.subject is None:
            raise KnowledgeQueryValidationError("subject cannot be empty")
        if not isinstance(self.subject, KnowledgeSubject):
            if isinstance(self.subject, dict):
                object.__setattr__(self, "subject", KnowledgeSubject.from_dict(self.subject))
            else:
                raise KnowledgeQueryValidationError("subject must be a KnowledgeSubject")

        object.__setattr__(self, "organization_id", _require_org_scope(self.organization_id))

        if self.filters is None:
            object.__setattr__(self, "filters", {})

        if self.time_range is not None and not isinstance(self.time_range, TemporalRange):
            if isinstance(self.time_range, dict):
                object.__setattr__(self, "time_range", TemporalRange.from_dict(self.time_range))
            else:
                raise KnowledgeQueryValidationError("time_range must be a TemporalRange")

        # event_types: непустые строки (события — открытое множество domain_events)
        normalized_types: List[str] = []
        for event_type in (self.event_types or ()):
            if not isinstance(event_type, str) or not event_type.strip():
                raise KnowledgeQueryValidationError(
                    f"event_type must be a non-empty string, got {event_type!r}"
                )
            normalized_types.append(event_type.strip())
        object.__setattr__(self, "event_types", tuple(normalized_types))

        if not isinstance(self.limit, int) or isinstance(self.limit, bool):
            raise KnowledgeQueryValidationError(f"limit must be an int, got {self.limit!r}")
        if not MIN_RESULT_LIMIT <= self.limit <= MAX_RESULT_LIMIT:
            raise KnowledgeQueryValidationError(
                f"limit must be between {MIN_RESULT_LIMIT} and {MAX_RESULT_LIMIT}, got {self.limit}"
            )

        if self.source_document_id is not None and not isinstance(self.source_document_id, UUID):
            object.__setattr__(self, "source_document_id", _coerce_uuid(self.source_document_id, "source_document_id"))

        if not self.correlation_id:
            object.__setattr__(self, "correlation_id", f"knowledge-timeline-{uuid4()}")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "subject": self.subject.to_dict(),
            "organization_id": str(self.organization_id),
            "time_range": self.time_range.to_dict() if self.time_range else None,
            "event_types": list(self.event_types),
            "filters": self.filters,
            "limit": self.limit,
            "source_document_id": str(self.source_document_id) if self.source_document_id else None,
            "correlation_id": self.correlation_id,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "TimelineQuery":
        return cls(
            subject=data["subject"],
            organization_id=data["organization_id"],
            time_range=data.get("time_range"),
            event_types=data.get("event_types"),
            filters=data.get("filters"),
            limit=data.get("limit", 100),
            source_document_id=data.get("source_document_id"),
            correlation_id=data.get("correlation_id"),
        )


@dataclass(frozen=True)
class ExplainabilityQuery:
    """Explainability query (D2.1 §6.1): путь source→target + confidence."""

    source: KnowledgeSubject
    organization_id: UUID
    target: Optional[KnowledgeSubject] = None
    max_depth: int = DEFAULT_TRAVERSAL_DEPTH
    source_reference: Optional[SourceReference] = None
    correlation_id: Optional[str] = None

    def __post_init__(self) -> None:
        if self.source is None:
            raise KnowledgeQueryValidationError("source cannot be empty")
        if not isinstance(self.source, KnowledgeSubject):
            if isinstance(self.source, dict):
                object.__setattr__(self, "source", KnowledgeSubject.from_dict(self.source))
            else:
                raise KnowledgeQueryValidationError("source must be a KnowledgeSubject")

        object.__setattr__(self, "organization_id", _require_org_scope(self.organization_id))

        if self.target is not None and not isinstance(self.target, KnowledgeSubject):
            if isinstance(self.target, dict):
                object.__setattr__(self, "target", KnowledgeSubject.from_dict(self.target))
            else:
                raise KnowledgeQueryValidationError("target must be a KnowledgeSubject")

        if not isinstance(self.max_depth, int) or isinstance(self.max_depth, bool):
            raise KnowledgeQueryValidationError(f"max_depth must be an int, got {self.max_depth!r}")
        if not MIN_TRAVERSAL_DEPTH <= self.max_depth <= MAX_TRAVERSAL_DEPTH:
            raise KnowledgeQueryValidationError(
                f"max_depth must be between {MIN_TRAVERSAL_DEPTH} and {MAX_TRAVERSAL_DEPTH}, "
                f"got {self.max_depth}"
            )

        if self.source_reference is not None and not isinstance(self.source_reference, SourceReference):
            if isinstance(self.source_reference, dict):
                object.__setattr__(self, "source_reference", SourceReference.from_dict(self.source_reference))
            else:
                raise KnowledgeQueryValidationError("source_reference must be a SourceReference")

        if not self.correlation_id:
            object.__setattr__(self, "correlation_id", f"knowledge-explain-{uuid4()}")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "source": self.source.to_dict(),
            "organization_id": str(self.organization_id),
            "target": self.target.to_dict() if self.target else None,
            "max_depth": self.max_depth,
            "source_reference": self.source_reference.to_dict() if self.source_reference else None,
            "correlation_id": self.correlation_id,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ExplainabilityQuery":
        return cls(
            source=data["source"],
            organization_id=data["organization_id"],
            target=data.get("target"),
            max_depth=data.get("max_depth", DEFAULT_TRAVERSAL_DEPTH),
            source_reference=data.get("source_reference"),
            correlation_id=data.get("correlation_id"),
        )


@dataclass(frozen=True)
class ProvenanceQuery:
    """Provenance query (D2.1 §6.1): источники фактов о сущности."""

    entity_id: UUID
    organization_id: UUID
    event_types: Sequence[str] = field(default_factory=tuple)
    time_range: Optional[TemporalRange] = None
    correlation_id: Optional[str] = None

    def __post_init__(self) -> None:
        if self.entity_id is None:
            raise KnowledgeQueryValidationError("entity_id cannot be empty")
        if not isinstance(self.entity_id, UUID):
            object.__setattr__(self, "entity_id", _coerce_uuid(self.entity_id, "entity_id"))

        object.__setattr__(self, "organization_id", _require_org_scope(self.organization_id))

        if self.time_range is not None and not isinstance(self.time_range, TemporalRange):
            if isinstance(self.time_range, dict):
                object.__setattr__(self, "time_range", TemporalRange.from_dict(self.time_range))
            else:
                raise KnowledgeQueryValidationError("time_range must be a TemporalRange")

        normalized_types: List[str] = []
        for event_type in (self.event_types or ()):
            if not isinstance(event_type, str) or not event_type.strip():
                raise KnowledgeQueryValidationError(
                    f"event_type must be a non-empty string, got {event_type!r}"
                )
            normalized_types.append(event_type.strip())
        object.__setattr__(self, "event_types", tuple(normalized_types))

        if not self.correlation_id:
            object.__setattr__(self, "correlation_id", f"knowledge-provenance-{uuid4()}")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "entity_id": str(self.entity_id),
            "organization_id": str(self.organization_id),
            "event_types": list(self.event_types),
            "time_range": self.time_range.to_dict() if self.time_range else None,
            "correlation_id": self.correlation_id,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ProvenanceQuery":
        return cls(
            entity_id=data["entity_id"],
            organization_id=data["organization_id"],
            event_types=data.get("event_types"),
            time_range=data.get("time_range"),
            correlation_id=data.get("correlation_id"),
        )


# ═══════════════════════════════════════════════════════════════════
# Response Contracts (immutable, frozen dataclasses)
# ═══════════════════════════════════════════════════════════════════


@dataclass(frozen=True)
class PartialResultMetadata:
    """Метаданные (возможно частичного) результата (D2.1 §11.2).

    ``deterministic_ordering_key`` — ключ стабильной сортировки (P8);
    ``occurred_at``/``observed_at`` — времена события и наблюдения.
    """

    total_count: int
    correlation_id: str
    page: Optional[int] = None
    page_size: Optional[int] = None
    has_more: bool = False
    knowledge_revision_id: Optional[UUID] = None
    source_document_id: Optional[UUID] = None
    occurred_at: Optional[datetime] = None
    observed_at: Optional[datetime] = None
    provenance_reference: Optional[Dict[str, Any]] = None
    deterministic_ordering_key: Optional[str] = None

    def __post_init__(self) -> None:
        if not isinstance(self.total_count, int) or isinstance(self.total_count, bool) or self.total_count < 0:
            raise KnowledgeQueryValidationError(
                f"total_count must be a non-negative int, got {self.total_count!r}"
            )
        if not self.correlation_id:
            raise KnowledgeQueryValidationError("correlation_id cannot be empty")
        if (self.page is None) != (self.page_size is None):
            raise KnowledgeQueryValidationError("page and page_size must be set together")
        # UUID / datetime нормализация (round-trip из dict)
        for attr in ("knowledge_revision_id", "source_document_id"):
            value = getattr(self, attr)
            if value is not None and not isinstance(value, UUID):
                object.__setattr__(self, attr, _coerce_uuid(value, f"metadata.{attr}"))
        for attr in ("occurred_at", "observed_at"):
            value = getattr(self, attr)
            if value is not None and not isinstance(value, datetime):
                object.__setattr__(self, attr, _coerce_datetime(value, f"metadata.{attr}"))

    def to_dict(self) -> Dict[str, Any]:
        return {
            "total_count": self.total_count,
            "correlation_id": self.correlation_id,
            "page": self.page,
            "page_size": self.page_size,
            "has_more": self.has_more,
            "knowledge_revision_id": str(self.knowledge_revision_id) if self.knowledge_revision_id else None,
            "source_document_id": str(self.source_document_id) if self.source_document_id else None,
            "occurred_at": self.occurred_at.isoformat() if self.occurred_at else None,
            "observed_at": self.observed_at.isoformat() if self.observed_at else None,
            "provenance_reference": self.provenance_reference,
            "deterministic_ordering_key": self.deterministic_ordering_key,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "PartialResultMetadata":
        return cls(
            total_count=data["total_count"],
            correlation_id=data["correlation_id"],
            page=data.get("page"),
            page_size=data.get("page_size"),
            has_more=data.get("has_more", False),
            knowledge_revision_id=data.get("knowledge_revision_id"),
            source_document_id=data.get("source_document_id"),
            occurred_at=data.get("occurred_at"),
            observed_at=data.get("observed_at"),
            provenance_reference=data.get("provenance_reference"),
            deterministic_ordering_key=data.get("deterministic_ordering_key"),
        )


def _validate_confidence(value: float, field: str = "confidence") -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise KnowledgeQueryValidationError(f"{field} must be a number, got {value!r}")
    number = float(value)
    if not 0.0 <= number <= 1.0:
        raise KnowledgeQueryValidationError(f"{field} must be between 0.0 and 1.0, got {number}")


@dataclass(frozen=True)
class KnowledgeSearchResult:
    """Элемент результата knowledge-поиска (D2.1 §6.2)."""

    entity_id: UUID
    subject_type: SubjectType
    resolved_identity: str
    confidence: float
    relevance_score: float
    source_references: Sequence[SourceReference] = field(default_factory=tuple)
    metadata: Optional[PartialResultMetadata] = None

    def __post_init__(self) -> None:
        if self.entity_id is None:
            raise KnowledgeQueryValidationError("result.entity_id cannot be empty")
        if not isinstance(self.entity_id, UUID):
            object.__setattr__(self, "entity_id", _coerce_uuid(self.entity_id, "result.entity_id"))
        if not isinstance(self.subject_type, SubjectType):
            object.__setattr__(
                self, "subject_type", _coerce_enum(self.subject_type, SubjectType, "result.subject_type")
            )
        if not self.resolved_identity:
            raise KnowledgeQueryValidationError("result.resolved_identity cannot be empty")
        _validate_confidence(self.confidence, "result.confidence")
        _validate_confidence(self.relevance_score, "result.relevance_score")
        refs: List[SourceReference] = []
        for ref in (self.source_references or ()):
            if not isinstance(ref, SourceReference):
                if isinstance(ref, dict):
                    ref = SourceReference.from_dict(ref)
                else:
                    raise KnowledgeQueryValidationError("source_references must be SourceReference items")
            refs.append(ref)
        object.__setattr__(self, "source_references", tuple(refs))

    def to_dict(self) -> Dict[str, Any]:
        return {
            "entity_id": str(self.entity_id),
            "subject_type": self.subject_type.value,
            "resolved_identity": self.resolved_identity,
            "confidence": self.confidence,
            "relevance_score": self.relevance_score,
            "source_references": [r.to_dict() for r in self.source_references],
            "metadata": self.metadata.to_dict() if self.metadata else None,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "KnowledgeSearchResult":
        return cls(
            entity_id=data["entity_id"],
            subject_type=data["subject_type"],
            resolved_identity=data["resolved_identity"],
            confidence=data["confidence"],
            relevance_score=data["relevance_score"],
            source_references=data.get("source_references"),
            metadata=PartialResultMetadata.from_dict(data["metadata"]) if data.get("metadata") else None,
        )


@dataclass(frozen=True)
class RelationResult:
    """Результат relation-запроса: ребро source→target с confidence."""

    source: EntityReference
    target: EntityReference
    edge_type: str
    confidence: float
    occurred_at: Optional[datetime] = None
    metadata: Optional[PartialResultMetadata] = None

    def __post_init__(self) -> None:
        for attr in ("source", "target"):
            value = getattr(self, attr)
            if not isinstance(value, EntityReference):
                if isinstance(value, dict):
                    object.__setattr__(self, attr, EntityReference.from_dict(value))
                else:
                    raise KnowledgeQueryValidationError(f"{attr} must be an EntityReference")
        if not isinstance(self.edge_type, str) or not self.edge_type.strip():
            raise KnowledgeQueryValidationError(f"edge_type must be a non-empty string, got {self.edge_type!r}")
        canonical = self.edge_type.strip().upper()
        if canonical not in KNOWN_EDGE_TYPES:
            raise KnowledgeQueryValidationError(
                f"unsupported edge_type: {self.edge_type!r} (allowed: {sorted(KNOWN_EDGE_TYPES)})"
            )
        object.__setattr__(self, "edge_type", canonical)
        _validate_confidence(self.confidence, "result.confidence")
        if isinstance(self.occurred_at, str):
            object.__setattr__(self, "occurred_at", _coerce_datetime(self.occurred_at, "occurred_at"))

    def to_dict(self) -> Dict[str, Any]:
        return {
            "source": self.source.to_dict(),
            "target": self.target.to_dict(),
            "edge_type": self.edge_type,
            "confidence": self.confidence,
            "occurred_at": self.occurred_at.isoformat() if self.occurred_at else None,
            "metadata": self.metadata.to_dict() if self.metadata else None,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "RelationResult":
        return cls(
            source=data["source"],
            target=data["target"],
            edge_type=data["edge_type"],
            confidence=data["confidence"],
            occurred_at=data.get("occurred_at"),
            metadata=PartialResultMetadata.from_dict(data["metadata"]) if data.get("metadata") else None,
        )


@dataclass(frozen=True)
class TimelineResult:
    """Результат timeline-запроса: события сущности."""

    entity_id: UUID
    subject_type: SubjectType
    resolved_identity: str
    events: Sequence[Dict[str, Any]] = field(default_factory=tuple)
    metadata: Optional[PartialResultMetadata] = None

    def __post_init__(self) -> None:
        if self.entity_id is None:
            raise KnowledgeQueryValidationError("result.entity_id cannot be empty")
        if not isinstance(self.entity_id, UUID):
            object.__setattr__(self, "entity_id", _coerce_uuid(self.entity_id, "result.entity_id"))
        if not isinstance(self.subject_type, SubjectType):
            object.__setattr__(
                self, "subject_type", _coerce_enum(self.subject_type, SubjectType, "result.subject_type")
            )
        if not self.resolved_identity:
            raise KnowledgeQueryValidationError("result.resolved_identity cannot be empty")
        object.__setattr__(self, "events", tuple(self.events or ()))

    def to_dict(self) -> Dict[str, Any]:
        return {
            "entity_id": str(self.entity_id),
            "subject_type": self.subject_type.value,
            "resolved_identity": self.resolved_identity,
            "events": list(self.events),
            "metadata": self.metadata.to_dict() if self.metadata else None,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "TimelineResult":
        return cls(
            entity_id=data["entity_id"],
            subject_type=data["subject_type"],
            resolved_identity=data["resolved_identity"],
            events=data.get("events"),
            metadata=PartialResultMetadata.from_dict(data["metadata"]) if data.get("metadata") else None,
        )


@dataclass(frozen=True)
class ExplanationResult:
    """Результат explainability-запроса: цепочка рассуждений (D2.1 §9.2)."""

    source: EntityReference
    target: Optional[EntityReference] = None
    reasoning_steps: Sequence[Dict[str, Any]] = field(default_factory=tuple)
    confidence: float = 0.0
    metadata: Optional[PartialResultMetadata] = None

    def __post_init__(self) -> None:
        if not isinstance(self.source, EntityReference):
            if isinstance(self.source, dict):
                object.__setattr__(self, "source", EntityReference.from_dict(self.source))
            else:
                raise KnowledgeQueryValidationError("source must be an EntityReference")
        if self.target is not None and not isinstance(self.target, EntityReference):
            if isinstance(self.target, dict):
                object.__setattr__(self, "target", EntityReference.from_dict(self.target))
            else:
                raise KnowledgeQueryValidationError("target must be an EntityReference")
        _validate_confidence(self.confidence, "result.confidence")
        object.__setattr__(self, "reasoning_steps", tuple(self.reasoning_steps or ()))

    def to_dict(self) -> Dict[str, Any]:
        return {
            "source": self.source.to_dict(),
            "target": self.target.to_dict() if self.target else None,
            "reasoning_steps": list(self.reasoning_steps),
            "confidence": self.confidence,
            "metadata": self.metadata.to_dict() if self.metadata else None,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ExplanationResult":
        return cls(
            source=data["source"],
            target=data.get("target"),
            reasoning_steps=data.get("reasoning_steps"),
            confidence=data.get("confidence", 0.0),
            metadata=PartialResultMetadata.from_dict(data["metadata"]) if data.get("metadata") else None,
        )


@dataclass(frozen=True)
class ProvenanceResult:
    """Результат provenance-запроса: события-источники фактов."""

    entity_id: UUID
    events: Sequence[Dict[str, Any]] = field(default_factory=tuple)
    metadata: Optional[PartialResultMetadata] = None

    def __post_init__(self) -> None:
        if self.entity_id is None:
            raise KnowledgeQueryValidationError("result.entity_id cannot be empty")
        if not isinstance(self.entity_id, UUID):
            object.__setattr__(self, "entity_id", _coerce_uuid(self.entity_id, "result.entity_id"))
        object.__setattr__(self, "events", tuple(self.events or ()))

    def to_dict(self) -> Dict[str, Any]:
        return {
            "entity_id": str(self.entity_id),
            "events": list(self.events),
            "metadata": self.metadata.to_dict() if self.metadata else None,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ProvenanceResult":
        return cls(
            entity_id=data["entity_id"],
            events=data.get("events"),
            metadata=PartialResultMetadata.from_dict(data["metadata"]) if data.get("metadata") else None,
        )


# ═══════════════════════════════════════════════════════════════════
# Helpers
# ═══════════════════════════════════════════════════════════════════

_QUERY_TYPES = (
    KnowledgeSearchQuery,
    RelationQuery,
    TimelineQuery,
    ExplainabilityQuery,
    ProvenanceQuery,
)


def validate_query_object(query: object) -> bool:
    """True, если объект — экземпляр одного из 5 knowledge-query контрактов."""
    return isinstance(query, _QUERY_TYPES)


def _coerce_uuid(value: Any, field: str) -> UUID:
    if isinstance(value, str):
        try:
            return UUID(value)
        except ValueError:
            raise KnowledgeQueryValidationError(f"{field} is not a valid UUID: {value!r}")
    raise KnowledgeQueryValidationError(
        f"{field} must be a UUID or str, got {type(value).__name__}"
    )


def _coerce_enum(value: Any, enum_cls: type, field: str):
    if isinstance(value, str):
        try:
            return enum_cls(value)
        except ValueError:
            allowed = ", ".join(member.value for member in enum_cls.__members__.values())
            raise KnowledgeQueryValidationError(f"unsupported {field}: {value!r} (allowed: {allowed})")
    raise KnowledgeQueryValidationError(
        f"{field} must be a {enum_cls.__name__} or str, got {type(value).__name__}"
    )


def _coerce_datetime(value: Any, field: str) -> datetime:
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            raise KnowledgeQueryValidationError(f"{field} is not a valid ISO datetime: {value!r}")
    raise KnowledgeQueryValidationError(f"{field} must be a datetime or str, got {type(value).__name__}")


def _require_org_scope(organization_id: Any) -> UUID:
    """Organization scope обязателен (ADR-005, D2.1 §7): None → 422."""
    if organization_id is None:
        raise KnowledgeQueryValidationError("organization_id (organization scope) is required")
    if not isinstance(organization_id, UUID):
        return _coerce_uuid(organization_id, "organization_id")
    return organization_id


def _normalize_sort(sort: Any, field: str = "sort") -> Tuple[SortKey, ...]:
    """Нормализация sort: dict {field: direction} или sequence (field, direction).

    Направление валидируется по ``SortOrder``; неизвестное направление → 422.
    """
    if sort is None:
        return ()
    if isinstance(sort, dict):
        items = sort.items()
    else:
        items = sort
    keys: List[SortKey] = []
    for item in items:
        if isinstance(item, (tuple, list)) and len(item) == 2:
            sort_field, direction = item
        else:
            raise KnowledgeQueryValidationError(
                f"{field} items must be (field, direction) pairs or {{field: direction}}, got {item!r}"
            )
        if not isinstance(sort_field, str) or not sort_field.strip():
            raise KnowledgeQueryValidationError(f"{field} field must be a non-empty string, got {sort_field!r}")
        if not isinstance(direction, SortOrder):
            if isinstance(direction, str):
                direction = _coerce_enum(direction, SortOrder, f"{field}.direction")
            else:
                raise KnowledgeQueryValidationError(
                    f"{field} direction must be a SortOrder or str, got {type(direction).__name__}"
                )
        keys.append((sort_field.strip(), direction))
    return tuple(keys)
