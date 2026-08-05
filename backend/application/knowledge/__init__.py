"""D2.2 — Knowledge Query Model (application layer).

Frozen-dataclass контракты Knowledge Intelligence (D2.1 §6):
5 типов запросов (``KnowledgeSearchQuery`` / ``RelationQuery`` /
``TimelineQuery`` / ``ExplainabilityQuery`` / ``ProvenanceQuery``),
value objects (``KnowledgeSubject``, ``EntityReference``,
``SourceReference``, ``TemporalRange``, ``TraversalLimit``,
``KnowledgeCursor``, ``ConfidenceThreshold``, ``SortOrder``,
``SubjectType``) и response contracts (``KnowledgeSearchResult`` /
``RelationResult`` / ``TimelineResult`` / ``ExplanationResult`` /
``ProvenanceResult`` / ``PartialResultMetadata``).

Правила (D2.1, Freeze v4):
- read-only (I15) — модель не выполняет SQL/traversal/resolution;
- immutable — frozen dataclasses;
- organization scope обязателен (ADR-005);
- детерминированная сортировка с tie-breaker (P8);
- cursor-пагинация несовместима с page-based;
- D1 SearchRequest/SearchResult НЕ расширяются (граница D1 vs D2).
"""

from backend.application.knowledge.errors import KnowledgeQueryValidationError
from backend.application.knowledge.query import (
    # Жёсткие границы
    DEFAULT_PAGE_SIZE,
    DEFAULT_TRAVERSAL_DEPTH,
    KNOWN_EDGE_TYPES,
    MAX_PAGE,
    MAX_PAGE_SIZE,
    MAX_RESULT_LIMIT,
    MAX_TRAVERSAL_DEPTH,
    MIN_PAGE,
    MIN_PAGE_SIZE,
    MIN_RESULT_LIMIT,
    MIN_TRAVERSAL_DEPTH,
    TIE_BREAK_FIELD,
    # Enum'ы
    SortOrder,
    SubjectType,
    # Value objects
    ConfidenceThreshold,
    EntityReference,
    KnowledgeCursor,
    KnowledgeSubject,
    SourceReference,
    TemporalRange,
    TraversalLimit,
    # Query types
    ExplainabilityQuery,
    KnowledgeSearchQuery,
    ProvenanceQuery,
    RelationQuery,
    TimelineQuery,
    # Response contracts
    ExplanationResult,
    KnowledgeSearchResult,
    PartialResultMetadata,
    ProvenanceResult,
    RelationResult,
    TimelineResult,
    # Helpers
    validate_query_object,
    with_tie_breaker,
)
from backend.application.knowledge.read_service import (
    KnowledgeReadService,
    KnowledgeRevisionReader,
    KnowledgeRevisionRecord,
    subject_type_for_node_type,
)

__all__ = [
    # Errors
    "KnowledgeQueryValidationError",
    # Жёсткие границы
    "MIN_PAGE",
    "MAX_PAGE",
    "MIN_PAGE_SIZE",
    "MAX_PAGE_SIZE",
    "DEFAULT_PAGE_SIZE",
    "MIN_TRAVERSAL_DEPTH",
    "MAX_TRAVERSAL_DEPTH",
    "DEFAULT_TRAVERSAL_DEPTH",
    "MIN_RESULT_LIMIT",
    "MAX_RESULT_LIMIT",
    "KNOWN_EDGE_TYPES",
    "TIE_BREAK_FIELD",
    # Enum'ы
    "SubjectType",
    "SortOrder",
    # Value objects
    "KnowledgeSubject",
    "EntityReference",
    "SourceReference",
    "TemporalRange",
    "TraversalLimit",
    "KnowledgeCursor",
    "ConfidenceThreshold",
    # Query types
    "KnowledgeSearchQuery",
    "RelationQuery",
    "TimelineQuery",
    "ExplainabilityQuery",
    "ProvenanceQuery",
    # Response contracts
    "KnowledgeSearchResult",
    "RelationResult",
    "TimelineResult",
    "ExplanationResult",
    "ProvenanceResult",
    "PartialResultMetadata",
    # Helpers
    "validate_query_object",
    "with_tie_breaker",
    # D2.3 Knowledge Read Layer
    "KnowledgeReadService",
    "KnowledgeRevisionReader",
    "KnowledgeRevisionRecord",
    "subject_type_for_node_type",
]
