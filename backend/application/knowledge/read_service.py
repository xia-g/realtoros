"""D2.3 — KnowledgeReadService: read-only оркестратор поверх D2.2 контрактов.

Read layer (D2.3) — ТОЛЬКО оркестрация (D2.1 §3.3, I15):

    Route (D2.5, тонкий адаптер)
      → KnowledgeReadService (D2.3, use case, этот файл)
        → KnowledgeQueryService.search / explain / get_entity (Program C Wave D)
        → GraphTraversalService.neighbors (Program C Wave C)
        → KnowledgeRevisionReader (knowledge_revisions, read-only проекция)

Сервис НЕ содержит SQL и НЕ выполняет traversal: он принимает D2.2 query-контракт,
делегирует существующим read-сервисам и оборачивает их результаты в D2.2 response
контракты (KnowledgeSearchResult / RelationResult / TimelineResult /
ExplanationResult / ProvenanceResult).

Правила (Freeze v4, D2.1):
- read-only (I15) — никаких записей, событий, consumer'ов; никаких обращений
  к write-side (KnowledgeEdgeWriter / graph_edges) — единственный источник
  данных — read-сервисы;
- organization scope обязателен (ADR-005) — пробрасывается в нижележащие
  сервисы как {organization_id} (single-org scope контракта D2.2);
- детерминированная сортировка — нижележащие сервисы уже сортируют
  (depth → node_id у neighbors, relevance → created_at → id у search);
- D1 SearchRequest/SearchResult НЕ расширяются — работаем только с D2.2
  контрактами (граница D1 vs D2, D2.1 §2);
- результаты — immutable frozen-контракты (Q8).

Возврат при отсутствии данных:
- search / relations / explain → None (контракт-элемент нельзя построить без
  найденной сущности);
- timeline / provenance → контракт с пустыми events (identity приходит из
  самого query — subject / entity_id).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional, Protocol, Sequence
from uuid import UUID, uuid4

from backend.application.knowledge.query import (
    DEFAULT_PAGE_SIZE,
    EntityReference,
    ExplainabilityQuery,
    ExplanationResult,
    KnowledgeSearchQuery,
    KnowledgeSearchResult,
    KnowledgeSubject,
    PartialResultMetadata,
    ProvenanceQuery,
    ProvenanceResult,
    RelationQuery,
    RelationResult,
    SortOrder,
    SubjectType,
    TemporalRange,
    TimelineQuery,
    TimelineResult,
)
from backend.services.knowledge.graph_traversal import GraphTraversalService
from backend.services.knowledge.knowledge_query import KnowledgeQueryService

# ═══════════════════════════════════════════════════════════════════
# Маппинг graph node_type → D2.2 SubjectType
# ═══════════════════════════════════════════════════════════════════

# GraphNode.node_type (Program C): client | property | deal | document |
# organization | workflow | lead | regulation | document_chunk.
# SubjectType (D2.2) покрывает только deal/document/organization/workflow +
# generic ENTITY — всё остальное маппится в ENTITY (generic-узел графа).
_NODE_TYPE_TO_SUBJECT: dict[str, SubjectType] = {
    "deal": SubjectType.DEAL,
    "document": SubjectType.DOCUMENT,
    "organization": SubjectType.ORGANIZATION,
    "workflow": SubjectType.WORKFLOW,
}

# Поля сортировки, поддерживаемые KnowledgeQueryService.search (SEARCH_SORTS).
_SORT_FIELD_TO_SEARCH: dict[str, str] = {
    "relevance": "relevance",
    "created_at": "created_at",
    "title": "title",
}


def subject_type_for_node_type(node_type: str) -> SubjectType:
    """D2.2 SubjectType для graph node_type (client/property → ENTITY)."""
    return _NODE_TYPE_TO_SUBJECT.get((node_type or "").lower(), SubjectType.ENTITY)


def _node_type_filter(subject: KnowledgeSubject) -> str | None:
    """node_type-фильтр для нижележащих сервисов.

    ENTITY = generic-узел графа → фильтра по типу нет (None = все типы);
    deal/document/organization/workflow маппятся 1:1 на node_type.
    """
    if subject.subject_type is SubjectType.ENTITY:
        return None
    return subject.subject_type.value


# ═══════════════════════════════════════════════════════════════════
# KnowledgeRevisionReader — read-only доступ к knowledge_revisions
# ═══════════════════════════════════════════════════════════════════


@dataclass(frozen=True)
class KnowledgeRevisionRecord:
    """Строка knowledge_revisions (read-only проекция, D2.1 §3.1).

    Поля соответствуют таблице knowledge_revisions
    (PostgreSQLKnowledgeRevisionRepository, services/accounting_binding):
    revision_id, revision_number, source_document_id, created_at, metadata.
    """

    revision_id: str
    revision_number: int
    source_document_id: str
    created_at: Optional[datetime] = None
    metadata: dict = field(default_factory=dict)


class KnowledgeRevisionReader(Protocol):
    """Read-only reader' knowledge_revisions (инжектируется, тестируется моком).

    Реализация (PostgreSQLKnowledgeRevisionRepository adapter) — DI/wiring
    (D2.5); сервис зависит только от этого протокола и не выполняет SQL.
    """

    async def list_for_entity(
        self,
        *,
        entity_id: UUID,
        organization_id: UUID,
        time_range: Optional[TemporalRange] = None,
        event_types: Sequence[str] = (),
        limit: int = 100,
    ) -> Sequence[KnowledgeRevisionRecord]: ...


# ═══════════════════════════════════════════════════════════════════
# KnowledgeReadService
# ═══════════════════════════════════════════════════════════════════


class KnowledgeReadService:
    """Read-only оркестратор Knowledge Intelligence (D2.3).

    Инъекция зависимостей (как UniversalSearchService, D1.3): можно передать
    готовые сервисы (моки в тестах) или session — тогда сервисы строятся
    из него. ``revisions_reader`` обязателен только для ``timeline``.
    """

    def __init__(
        self,
        session=None,
        knowledge_query: Optional[KnowledgeQueryService] = None,
        traversal: Optional[GraphTraversalService] = None,
        revisions_reader: Optional[KnowledgeRevisionReader] = None,
    ) -> None:
        self._session = session
        self._knowledge_query = knowledge_query or (
            KnowledgeQueryService(session) if session is not None else None
        )
        self._traversal = traversal or (
            GraphTraversalService(session) if session is not None else None
        )
        self._revisions = revisions_reader

    # ── Search (D2.1 §6.1) ───────────────────────────────────────

    async def search(
        self, query: KnowledgeSearchQuery
    ) -> Optional[KnowledgeSearchResult]:
        """Knowledge search: делегирует KnowledgeQueryService.search.

        - ``entity_type`` — из ``subject.subject_type`` (ENTITY → без фильтра);
        - ``min_confidence``/``date_from``/``date_to`` — из ``query.filters``;
        - org scope (ADR-005) — ``{query.organization_id}``;
        - page-based пагинация → limit/offset; cursor-query → offset 0
          (read-state токен не декодируется на этом слое — D2.5);
        - sort — первый ключ ``query.sort`` (relevance/created_at/title),
          остальные ключи и tie-breaker остаются нижележащему сервису (P8).

        Возвращает лучший хит (детерминированный порядок нижележащего
        сервиса) как ``KnowledgeSearchResult``; ``None`` при пустом результате.
        """
        page = query.page if query.page is not None else 1
        page_size = query.page_size if query.page_size is not None else DEFAULT_PAGE_SIZE

        min_confidence = query.filters.get("min_confidence")
        date_from = query.filters.get("date_from")
        date_to = query.filters.get("date_to")

        page_result = await self._require("knowledge_query").search(
            query.query,
            entity_type=_node_type_filter(query.subject),
            min_confidence=min_confidence,
            organization_ids={query.organization_id},
            date_from=date_from,
            date_to=date_to,
            limit=page_size,
            offset=(page - 1) * page_size,
            sort=_translate_sort(query.sort),
        )
        if not page_result.items:
            return None

        hit = page_result.items[0]
        has_more = _has_more(page, page_size, page_result.total)
        return KnowledgeSearchResult(
            entity_id=hit.entity_id,
            subject_type=subject_type_for_node_type(hit.entity_type),
            resolved_identity=str(hit.entity_id),
            confidence=hit.confidence,
            # SearchHit не несёт отдельного relevance score — используем
            # confidence как монотонную аппроксимацию ранжирования.
            relevance_score=hit.confidence,
            metadata=PartialResultMetadata(
                total_count=page_result.total,
                correlation_id=query.correlation_id,
                page=query.page,
                page_size=query.page_size,
                has_more=has_more,
                deterministic_ordering_key=_ordering_key(query.sort),
            ),
        )

    # ── Relations (D2.1 §6.1) ────────────────────────────────────

    async def relations(self, query: RelationQuery) -> Optional[RelationResult]:
        """Cross-document relations: делегирует GraphTraversalService.neighbors.

        - ``depth``/``edge_types``/org scope пробрасываются в traversal;
        - confidence-порог (``query.confidence.min_confidence``) применяется
          оркестратором к результату (traversal его не фильтрует);
        - детерминированный порядок neighbors (depth → node_id) сохраняется;
        - ``limit`` обрезает результат; ``total_count`` — до обрезки.

        Возвращает самую сильную (первую) связь; ``None``, если связей нет.
        """
        neighbors = await self._require("traversal").neighbors(
            query.source.entity_id,
            depth=query.depth,
            entity_type=_node_type_filter(query.source),
            edge_types=set(query.edge_types) or None,
            organization_ids={query.organization_id},
        )
        min_confidence = query.confidence.min_confidence
        eligible = [n for n in neighbors if n.confidence >= min_confidence]
        if not eligible:
            return None

        top = eligible[0]
        return RelationResult(
            source=_reference_from_subject(query.source),
            target=EntityReference(
                entity_id=top.entity_id,
                subject_type=subject_type_for_node_type(top.entity_type),
                resolved_identity=str(top.entity_id),
            ),
            edge_type=top.edge_type,
            confidence=top.confidence,
            occurred_at=None,  # GraphNeighbor не несёт timestamp
            metadata=PartialResultMetadata(
                total_count=len(eligible),
                correlation_id=_correlation_id(query),
                has_more=len(eligible) > query.limit,
            ),
        )

    # ── Timeline (D2.1 §6.1) ─────────────────────────────────────

    async def timeline(self, query: TimelineQuery) -> TimelineResult:
        """Timeline сущности: события из knowledge_revisions (read-only).

        Делегирует ``KnowledgeRevisionReader.list_for_entity`` (time_range /
        event_types / limit пробрасываются). Каждая ревизия маппится в событие
        ``{"type": "knowledge.revision", "at": ..., "revision_id": ...,
        "revision_number": ..., "source_document_id": ...}``.

        Identity приходит из query.subject → результат строится всегда
        (пустые events, если ревизий нет).
        """
        if self._revisions is None:
            raise RuntimeError(
                "KnowledgeReadService.timeline requires revisions_reader "
                "(KnowledgeRevisionReader adapter, DI)"
            )

        records = await self._revisions.list_for_entity(
            entity_id=query.subject.entity_id,
            organization_id=query.organization_id,
            time_range=query.time_range,
            event_types=query.event_types,
            limit=query.limit,
        )

        events = [
            {
                "type": "knowledge.revision",
                "at": record.created_at.isoformat() if record.created_at else None,
                "revision_id": record.revision_id,
                "revision_number": record.revision_number,
                "source_document_id": record.source_document_id,
            }
            for record in records
        ]
        return TimelineResult(
            entity_id=query.subject.entity_id,
            subject_type=query.subject.subject_type,
            resolved_identity=query.subject.resolved_identity or str(query.subject.entity_id),
            events=events,
            metadata=PartialResultMetadata(
                total_count=len(events),
                correlation_id=query.correlation_id,
                source_document_id=query.source_document_id,
                has_more=len(events) > query.limit,
                occurred_at=_latest_created_at(records),
            ),
        )

    # ── Explainability (D2.1 §9.2) ───────────────────────────────

    async def explain(
        self, query: ExplainabilityQuery
    ) -> Optional[ExplanationResult]:
        """Explain: кратчайший путь source→target + confidence рёбер.

        Делегирует KnowledgeQueryService.explain (C3 paths + edge confidence/
        provenance). Каждое ребро пути → reasoning_step
        ``{"step": edge_type, "source_node_id", "target_node_id", "edge_type",
        "confidence", "strategy", "source_event", "source_document_id",
        "evidence"}``; ``confidence`` результата = overall_confidence
        (слабейшее звено пути).

        ``None``, если target не задан, узел не найден или пути нет.
        """
        if query.target is None:
            return None

        result = await self._require("knowledge_query").explain(
            query.source.entity_id,
            query.target.entity_id,
            max_depth=query.max_depth,
            source_type=_node_type_filter(query.source),
            target_type=_node_type_filter(query.target),
            organization_ids={query.organization_id},
        )
        if result is None:
            return None

        steps = [
            {
                "step": edge.edge_type,
                "source_node_id": str(edge.source_node_id),
                "target_node_id": str(edge.target_node_id),
                "edge_type": edge.edge_type,
                "confidence": edge.confidence,
                "strategy": edge.strategy,
                "source_event": edge.source_event,
                "source_document_id": edge.source_document_id,
                "evidence": edge.evidence,
            }
            for edge in result.edges
        ]
        return ExplanationResult(
            source=_reference_from_subject(query.source),
            target=_reference_from_subject(query.target),
            reasoning_steps=steps,
            confidence=result.overall_confidence,
            metadata=PartialResultMetadata(
                total_count=len(steps),
                correlation_id=query.correlation_id,
                deterministic_ordering_key=f"length:{result.length}",
            ),
        )

    # ── Provenance (D2.1 §9.1) ───────────────────────────────────

    async def provenance(self, query: ProvenanceQuery) -> ProvenanceResult:
        """Provenance фактов о сущности: provenance из edge.meta.

        Делегирует KnowledgeQueryService.get_entity — provenance рёбер
        (strategy/source_event/source_document_id/evidence из edge.meta,
        confidence). Каждый элемент → событие ``{"edge_type", "confidence",
        "strategy", "source_event", "source_document_id", "evidence"}``.

        Identity приходит из query.entity_id → результат строится всегда
        (пустые events, если сущность не найдена или рёбер нет).
        """
        detail = await self._require("knowledge_query").get_entity(
            query.entity_id,
            organization_ids={query.organization_id},
        )
        provenance = detail.provenance if detail is not None else ()

        events = [
            {
                "edge_type": p.edge_type,
                "confidence": p.confidence,
                "strategy": p.strategy,
                "source_event": p.source_event,
                "source_document_id": p.source_document_id,
                "evidence": p.evidence,
            }
            for p in provenance
        ]
        return ProvenanceResult(
            entity_id=query.entity_id,
            events=events,
            metadata=PartialResultMetadata(
                total_count=len(events),
                correlation_id=query.correlation_id,
                provenance_reference={
                    "entity_id": str(query.entity_id),
                    "organization_id": str(query.organization_id),
                },
            ),
        )

    # ── Внутренние хелперы ───────────────────────────────────────

    def _require(self, name: str):
        service = getattr(self, f"_{name}")
        if service is None:
            raise RuntimeError(
                f"KnowledgeReadService.{name} requires an injected {name} service"
            )
        return service


def _reference_from_subject(subject: KnowledgeSubject) -> EntityReference:
    return EntityReference(
        entity_id=subject.entity_id,
        subject_type=subject.subject_type,
        resolved_identity=subject.resolved_identity or str(subject.entity_id),
    )


def _correlation_id(query) -> str:
    """correlation_id query-контракта (RelationQuery его не несёт)."""
    return getattr(query, "correlation_id", None) or f"knowledge-relations-{uuid4()}"


def _translate_sort(sort: Sequence[tuple[str, SortOrder]]) -> str:
    """Первый ключ сортировки → sort KnowledgeQueryService (relevance default)."""
    if not sort:
        return "relevance"
    return _SORT_FIELD_TO_SEARCH.get(sort[0][0], "relevance")


def _ordering_key(sort: Sequence[tuple[str, SortOrder]]) -> str | None:
    if not sort:
        return None
    return "|".join(f"{field}:{direction.value}" for field, direction in sort)


def _has_more(page: int, page_size: int, total: int) -> bool:
    return page * page_size < total


def _latest_created_at(
    records: Sequence[KnowledgeRevisionRecord],
) -> Optional[datetime]:
    timestamps = [r.created_at for r in records if r.created_at is not None]
    return max(timestamps) if timestamps else None
