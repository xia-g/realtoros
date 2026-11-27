"""D2.4 — Knowledge Query API: тонкий HTTP-слой (read-only, I15).

Поток (B4-конвенция, Freeze v4 §4.2):

    Route (этот файл)
      → query-params → D2.2 query-контракт (валидация в модели → 422)
      → KnowledgeReadService (D2.3, read-only оркестратор)
      → B4-ответ {items, total, limit, offset} / контракт to_dict()

Роуты НЕ содержат graph/SQL/ranking-логики: только парсинг query-params в
D2.2 модель и сериализация ответа (тонкие адаптеры, как D1.4 search.py).

Ошибки (error-контракт B4 через глобальный AppError handler):
- 422 ``KnowledgeQueryValidationError`` (код QUERY_VALIDATION_ERROR) —
  невалидные параметры (границы модели, org scope, sort, edge_types);
- 404 ``NotFoundError`` (код NOT_FOUND) — сущность не найдена
  (search/relations/explain: сервис вернул None; timeline/provenance:
  пустые events — нет knowledge-данных о сущности).

Organization scope (ADR-005): ``organization_id`` обязателен на всех
endpoint'ах — строгий boundary (D2.2 ``_require_org_scope`` → 422 при None).
Пробрасывается в KnowledgeReadService как ``{organization_id}``.

DI: ``KnowledgeReadService(session=session)`` строится лениво внутри
handler'а (как UniversalSearchService в D1.4). Для timeline (D2.5) в сервис
инжектируется реальный ``PostgreSQLKnowledgeRevisionRepository`` (read-only
адаптер knowledge_revisions, backend/infrastructure/knowledge_persistence);
в unit-тестах endpoint мокается на уровне класса.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Optional, Sequence, Tuple
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from backend.api.dependencies import get_session
from backend.application.knowledge.errors import KnowledgeQueryValidationError
from backend.application.knowledge.query import (
    MAX_PAGE,
    MAX_PAGE_SIZE,
    MAX_RESULT_LIMIT,
    MAX_TRAVERSAL_DEPTH,
    MIN_PAGE,
    MIN_PAGE_SIZE,
    MIN_RESULT_LIMIT,
    MIN_TRAVERSAL_DEPTH,
    ConfidenceThreshold,
    ExplainabilityQuery,
    KnowledgeSearchQuery,
    KnowledgeSubject,
    ProvenanceQuery,
    RelationQuery,
    SortOrder,
    SubjectType,
    TemporalRange,
    TimelineQuery,
)
from backend.application.knowledge.schemas import (
    ExplanationResultSchema,
    KnowledgeSearchPageSchema,
    ProvenanceResultSchema,
    RelationPageSchema,
    TimelinePageSchema,
)
from backend.core.exceptions import NotFoundError

router = APIRouter(prefix="/knowledge", tags=["Knowledge"])


async def _bind_org_scope(session: AsyncSession, organization_id: UUID) -> None:
    """Bind the request's organization as the RLS tenant for this session.

    ``knowledge.graph_nodes`` / ``knowledge.graph_edges`` are protected by
    tenant RLS. Without ``app.bind_session`` the policies see no tenant and
    every graph read returns an empty result.
    """
    from backend.platform.database.tenant_binding import (  # lazy
        ActorContext,
        bind_sqlalchemy_session,
    )

    await bind_sqlalchemy_session(
        session,
        ActorContext(
            tenant_id=organization_id,
            actor_type="SERVICE",
            service_id="knowledge-query",
        ),
    )

# Sort-поля knowledge-поиска (SEARCH_SORTS в KnowledgeQueryService).
_SEARCH_SORT_FIELDS = frozenset({"relevance", "created_at", "title"})


# ═══════════════════════════════════════════════════════════════════
# Парсинг query-params → D2.2 query-контракты (тонкая валидация)
# ═══════════════════════════════════════════════════════════════════


def _parse_sort(sort: Optional[str]) -> Tuple[Tuple[str, SortOrder], ...]:
    """Распарсить ``field[:direction]`` → D2.2 sort (direction default desc).

    Поле — из whitelist'а knowledge-поиска (relevance|created_at|title);
    направление — ``SortOrder``. Невалидное значение → 422
    (KnowledgeQueryValidationError, error-контракт B4).
    """
    if not sort:
        return ()
    field, _, direction = sort.partition(":")
    field = field.strip()
    if field not in _SEARCH_SORT_FIELDS:
        raise KnowledgeQueryValidationError(
            f"unknown sort field {field!r} (allowed: {sorted(_SEARCH_SORT_FIELDS)})",
            details={"sort": sort},
        )
    direction = (direction or "desc").strip()
    try:
        order = SortOrder(direction)
    except ValueError:
        raise KnowledgeQueryValidationError(
            f"unknown sort direction {direction!r} (allowed: asc, desc)",
            details={"sort": sort},
        ) from None
    return ((field, order),)


def _split_csv(value: Optional[str]) -> Tuple[str, ...]:
    """Comma-separated query param → tuple (edge_types / event_types)."""
    if not value:
        return ()
    return tuple(token.strip() for token in value.split(",") if token.strip())


def _time_range(date_from: Optional[datetime], date_to: Optional[datetime]) -> Optional[TemporalRange]:
    """date_from/date_to → TemporalRange (None, если ни одна граница не задана)."""
    if date_from is None and date_to is None:
        return None
    return TemporalRange(start=date_from, end=date_to)


# ═══════════════════════════════════════════════════════════════════
# GET /search — KnowledgeSearchQuery → KnowledgeReadService.search()
# ═══════════════════════════════════════════════════════════════════


@router.get(
    "/search",
    response_model=KnowledgeSearchPageSchema,
    summary="Knowledge search (D2.2 KnowledgeSearchQuery)",
    description=(
        "Семантический поиск по графу знаний: D2.2 контракт → "
        "KnowledgeReadService.search (D2.3). B4-пагинация {items, total, "
        "limit, offset}: items = лучший хит (детерминированный порядок "
        "нижележащего сервиса), total = полное число совпадений.\n\n"
        "organization_id обязателен (ADR-005, строгий boundary). "
        "404 — сущность не найдена (нет совпадений). "
        "422 — невалидный параметр (QUERY_VALIDATION_ERROR)."
    ),
)
async def knowledge_search(
    q: Optional[str] = Query(
        None,
        description="Поисковый текст (обязателен; пустой → 422)",
        examples=["иванов"],
    ),
    subject_id: Optional[str] = Query(
        None,
        description="UUID субъекта поиска (обязателен; не-UUID → 422)",
        examples=["550e8400-e29b-41d4-a716-446655440000"],
    ),
    subject_type: Optional[str] = Query(
        SubjectType.ENTITY.value,
        description="Тип субъекта: deal | document | organization | workflow | entity",
        examples=[SubjectType.ENTITY.value],
    ),
    organization_id: Optional[str] = Query(
        None,
        description="UUID организации — org scope (ADR-005), обязателен",
        examples=["550e8400-e29b-41d4-a716-446655440000"],
    ),
    page: Optional[int] = Query(
        None,
        description=f"Номер страницы ({MIN_PAGE}..{MAX_PAGE}); None → 1",
        examples=[1],
    ),
    page_size: Optional[int] = Query(
        None,
        description=f"Размер страницы ({MIN_PAGE_SIZE}..{MAX_PAGE_SIZE}); None → 20",
        examples=[20],
    ),
    min_confidence: Optional[float] = Query(
        None,
        ge=0.0,
        le=1.0,
        description="Минимальный confidence хита (0.0..1.0)",
        examples=[0.5],
    ),
    date_from: Optional[date] = Query(
        None,
        description="Нижняя граница created_at (ISO date)",
        examples=["2026-07-01"],
    ),
    date_to: Optional[date] = Query(
        None,
        description="Верхняя граница created_at (ISO date)",
        examples=["2026-08-01"],
    ),
    sort: Optional[str] = Query(
        None,
        description="Сортировка field[:direction], field ∈ {relevance, created_at, title}, direction ∈ {asc, desc}",
        examples=["created_at:desc"],
    ),
    resolved_identity: Optional[str] = Query(
        None,
        description="Разрешённая identity субъекта (ADR-051 read-state)",
        examples=["550e8400-e29b-41d4-a716-446655440000"],
    ),
    correlation_id: Optional[str] = Query(
        None,
        description="Идентификатор корреляции (генерируется при отсутствии)",
        examples=["knowledge-search-1"],
    ),
    session: AsyncSession = Depends(get_session),
):
    """Knowledge search: query-params → KnowledgeSearchQuery → search()."""
    filters: dict = {}
    if min_confidence is not None:
        filters["min_confidence"] = min_confidence
    if date_from is not None:
        filters["date_from"] = date_from
    if date_to is not None:
        filters["date_to"] = date_to

    query = KnowledgeSearchQuery(
        subject=KnowledgeSubject(
            entity_id=subject_id,
            subject_type=subject_type,
            resolved_identity=resolved_identity,
        ),
        query=q or "",
        organization_id=organization_id,
        filters=filters,
        sort=_parse_sort(sort),
        page=page,
        page_size=page_size,
        correlation_id=correlation_id,
    )
    await _bind_org_scope(session, organization_id)

    from backend.application.knowledge import KnowledgeReadService  # lazy

    service = KnowledgeReadService(session=session)
    result = await service.search(query)
    if result is None:
        raise NotFoundError("Сущность не найдена в knowledge graph")
    metadata = result.metadata
    offset = (query.page - 1) * query.page_size
    return {
        "items": [result.to_dict()],
        "total": metadata.total_count if metadata else 1,
        "limit": query.page_size,
        "offset": offset,
    }


# ═══════════════════════════════════════════════════════════════════
# GET /relations — RelationQuery → KnowledgeReadService.relations()
# ═══════════════════════════════════════════════════════════════════


@router.get(
    "/relations",
    response_model=RelationPageSchema,
    summary="Cross-document relations (D2.2 RelationQuery)",
    description=(
        "Связи сущности в графе знаний: D2.2 контракт → "
        "KnowledgeReadService.relations (D2.3, neighbors + confidence-порог). "
        "B4-пагинация {items, total, limit, offset}.\n\n"
        "organization_id обязателен (ADR-005). 404 — связей не найдено "
        "(сущность не найдена). 422 — невалидный параметр."
    ),
)
async def knowledge_relations(
    source_id: Optional[str] = Query(
        None,
        description="UUID исходной сущности (обязателен; не-UUID → 422)",
        examples=["550e8400-e29b-41d4-a716-446655440000"],
    ),
    source_type: Optional[str] = Query(
        SubjectType.ENTITY.value,
        description="Тип исходной сущности: deal | document | organization | workflow | entity",
        examples=[SubjectType.ENTITY.value],
    ),
    organization_id: Optional[str] = Query(
        None,
        description="UUID организации — org scope (ADR-005), обязателен",
        examples=["550e8400-e29b-41d4-a716-446655440000"],
    ),
    target_id: Optional[str] = Query(
        None,
        description="UUID целевой сущности (необязателен; не-UUID → 422)",
        examples=["550e8400-e29b-41d4-a716-446655440000"],
    ),
    target_type: Optional[str] = Query(
        None,
        description="Тип целевой сущности (default: entity)",
        examples=[SubjectType.ENTITY.value],
    ),
    depth: Optional[int] = Query(
        None,
        description=f"Глубина обхода ({MIN_TRAVERSAL_DEPTH}..{MAX_TRAVERSAL_DEPTH}); None → 1",
        examples=[1],
    ),
    edge_types: Optional[str] = Query(
        None,
        description="CSV типов рёбер: SAME_AS, BELONGS_TO, REFERENCES, MENTIONED_IN",
        examples=["REFERENCES,SAME_AS"],
    ),
    confidence: Optional[float] = Query(
        None,
        ge=0.0,
        le=1.0,
        description="Минимальный confidence связи (0.0..1.0); None → 0.5",
        examples=[0.5],
    ),
    limit: Optional[int] = Query(
        None,
        description=f"Максимум связей ({MIN_RESULT_LIMIT}..{MAX_RESULT_LIMIT}); None → 100",
        examples=[100],
    ),
    session: AsyncSession = Depends(get_session),
):
    """Cross-document relations: query-params → RelationQuery → relations()."""
    target = None
    if target_id:
        target = KnowledgeSubject(
            entity_id=target_id,
            subject_type=target_type or SubjectType.ENTITY.value,
        )

    # D2.2 __post_init__ type-checks depth/limit/confidence — None (default)
    # передаётся только отсутствующим ключом, чтобы сработал default модели.
    relation_kwargs: dict = {
        "source": KnowledgeSubject(entity_id=source_id, subject_type=source_type),
        "organization_id": organization_id,
        "target": target,
        "edge_types": _split_csv(edge_types),
    }
    if depth is not None:
        relation_kwargs["depth"] = depth
    if limit is not None:
        relation_kwargs["limit"] = limit
    if confidence is not None:
        relation_kwargs["confidence"] = ConfidenceThreshold(min_confidence=confidence)
    query = RelationQuery(**relation_kwargs)
    await _bind_org_scope(session, organization_id)

    from backend.application.knowledge import KnowledgeReadService  # lazy

    service = KnowledgeReadService(session=session)
    result = await service.relations(query)
    if result is None:
        raise NotFoundError("Связи не найдены (сущность не найдена в knowledge graph)")
    metadata = result.metadata
    return {
        "items": [result.to_dict()],
        "total": metadata.total_count if metadata else 1,
        "limit": query.limit,
        "offset": 0,
    }


# ═══════════════════════════════════════════════════════════════════
# GET /timeline/{subject_type}/{subject_id} — TimelineQuery → timeline()
# ═══════════════════════════════════════════════════════════════════


@router.get(
    "/timeline/{subject_type}/{subject_id}",
    response_model=TimelinePageSchema,
    summary="Entity timeline (D2.2 TimelineQuery)",
    description=(
        "Timeline сущности: события из knowledge_revisions (read-only, D2.3 "
        "KnowledgeRevisionReader). B4-пагинация {items, total, limit, offset} "
        "над событиями.\n\n"
        "organization_id обязателен (ADR-005). 404 — у сущности нет "
        "knowledge-данных (пустые events). 422 — невалидный параметр.\\n\\n"
        "Источник событий — knowledge_revisions через "
        "PostgreSQLKnowledgeRevisionRepository (D2.5 DI wiring)."
    ),
)
async def knowledge_timeline(
    subject_type: str,
    subject_id: str,
    organization_id: Optional[str] = Query(
        None,
        description="UUID организации — org scope (ADR-005), обязателен",
        examples=["550e8400-e29b-41d4-a716-446655440000"],
    ),
    date_from: Optional[datetime] = Query(
        None,
        description="Нижняя граница времени события (ISO datetime)",
        examples=["2026-07-01T00:00:00Z"],
    ),
    date_to: Optional[datetime] = Query(
        None,
        description="Верхняя граница времени события (ISO datetime)",
        examples=["2026-08-01T00:00:00Z"],
    ),
    event_types: Optional[str] = Query(
        None,
        description="CSV типов событий (открытое множество domain_events)",
        examples=["knowledge.revision"],
    ),
    limit: Optional[int] = Query(
        None,
        description=f"Максимум событий ({MIN_RESULT_LIMIT}..{MAX_RESULT_LIMIT}); None → 100",
        examples=[100],
    ),
    source_document_id: Optional[str] = Query(
        None,
        description="UUID документа-источника (необязателен; не-UUID → 422)",
        examples=["550e8400-e29b-41d4-a716-446655440000"],
    ),
    correlation_id: Optional[str] = Query(
        None,
        description="Идентификатор корреляции (генерируется при отсутствии)",
        examples=["knowledge-timeline-1"],
    ),
    session: AsyncSession = Depends(get_session),
):
    """Entity timeline: query-params → TimelineQuery → timeline()."""
    timeline_kwargs: dict = {
        "subject": KnowledgeSubject(entity_id=subject_id, subject_type=subject_type),
        "organization_id": organization_id,
        "time_range": _time_range(date_from, date_to),
        "event_types": _split_csv(event_types),
        "source_document_id": source_document_id,
        "correlation_id": correlation_id,
    }
    if limit is not None:
        timeline_kwargs["limit"] = limit
    query = TimelineQuery(**timeline_kwargs)
    await _bind_org_scope(session, organization_id)

    from backend.application.knowledge import KnowledgeReadService  # lazy
    from backend.infrastructure.knowledge_persistence import (  # lazy (D2.5)
        PostgreSQLKnowledgeRevisionRepository,
    )

    service = KnowledgeReadService(
        session=session,
        revisions_reader=PostgreSQLKnowledgeRevisionRepository(session=session),
    )
    result = await service.timeline(query)
    if not result.events:
        raise NotFoundError("Сущность не найдена в knowledge graph (нет timeline-данных)")
    metadata = result.metadata
    return {
        "items": list(result.events),
        "total": metadata.total_count if metadata else len(result.events),
        "limit": query.limit,
        "offset": 0,
    }


# ═══════════════════════════════════════════════════════════════════
# GET /explain — ExplainabilityQuery → KnowledgeReadService.explain()
# ═══════════════════════════════════════════════════════════════════


@router.get(
    "/explain",
    response_model=ExplanationResultSchema,
    summary="Explainability (D2.2 ExplainabilityQuery)",
    description=(
        "Почему source и target связаны: кратчайший путь в графе + confidence "
        "рёбер (D2.3 KnowledgeReadService.explain). Единичный результат — "
        "без B4-пагинации.\n\n"
        "organization_id обязателен (ADR-005). 404 — путь не найден (или "
        "сущность отсутствует). 422 — невалидный параметр."
    ),
)
async def knowledge_explain(
    source: Optional[str] = Query(
        None,
        description="UUID исходной сущности (обязателен; не-UUID → 422)",
        examples=["550e8400-e29b-41d4-a716-446655440000"],
    ),
    target: Optional[str] = Query(
        None,
        description="UUID целевой сущности (обязателен; не-UUID → 422)",
        examples=["550e8400-e29b-41d4-a716-446655440000"],
    ),
    organization_id: Optional[str] = Query(
        None,
        description="UUID организации — org scope (ADR-005), обязателен",
        examples=["550e8400-e29b-41d4-a716-446655440000"],
    ),
    source_type: Optional[str] = Query(
        SubjectType.ENTITY.value,
        description="Тип исходной сущности: deal | document | organization | workflow | entity",
        examples=[SubjectType.ENTITY.value],
    ),
    target_type: Optional[str] = Query(
        SubjectType.ENTITY.value,
        description="Тип целевой сущности: deal | document | organization | workflow | entity",
        examples=[SubjectType.ENTITY.value],
    ),
    max_depth: Optional[int] = Query(
        None,
        description=f"Максимальная глубина пути ({MIN_TRAVERSAL_DEPTH}..{MAX_TRAVERSAL_DEPTH}); None → 3",
        examples=[3],
    ),
    correlation_id: Optional[str] = Query(
        None,
        description="Идентификатор корреляции (генерируется при отсутствии)",
        examples=["knowledge-explain-1"],
    ),
    session: AsyncSession = Depends(get_session),
):
    """Explainability: query-params → ExplainabilityQuery → explain()."""
    explain_kwargs: dict = {
        "source": KnowledgeSubject(entity_id=source, subject_type=source_type),
        "organization_id": organization_id,
        "target": KnowledgeSubject(entity_id=target, subject_type=target_type),
        "correlation_id": correlation_id,
    }
    if max_depth is not None:
        explain_kwargs["max_depth"] = max_depth
    query = ExplainabilityQuery(**explain_kwargs)
    await _bind_org_scope(session, organization_id)

    from backend.application.knowledge import KnowledgeReadService  # lazy

    service = KnowledgeReadService(session=session)
    result = await service.explain(query)
    if result is None:
        raise NotFoundError("Путь не найден (или сущность отсутствует в knowledge graph)")
    return result.to_dict()


# ═══════════════════════════════════════════════════════════════════
# GET /provenance/{entity_id} — ProvenanceQuery → provenance()
# ═══════════════════════════════════════════════════════════════════


@router.get(
    "/provenance/{entity_id}",
    response_model=ProvenanceResultSchema,
    summary="Provenance (D2.2 ProvenanceQuery)",
    description=(
        "Источники фактов о сущности: provenance из edge.meta (D2.3 "
        "KnowledgeReadService.provenance). Единичный результат — без "
        "B4-пагинации.\n\n"
        "organization_id обязателен (ADR-005). 404 — у сущности нет "
        "knowledge-данных (пустые events). 422 — невалидный параметр."
    ),
)
async def knowledge_provenance(
    entity_id: str,
    organization_id: Optional[str] = Query(
        None,
        description="UUID организации — org scope (ADR-005), обязателен",
        examples=["550e8400-e29b-41d4-a716-446655440000"],
    ),
    event_types: Optional[str] = Query(
        None,
        description="CSV типов событий (открытое множество domain_events)",
        examples=["entity.resolved"],
    ),
    date_from: Optional[datetime] = Query(
        None,
        description="Нижняя граница времени события (ISO datetime)",
        examples=["2026-07-01T00:00:00Z"],
    ),
    date_to: Optional[datetime] = Query(
        None,
        description="Верхняя граница времени события (ISO datetime)",
        examples=["2026-08-01T00:00:00Z"],
    ),
    correlation_id: Optional[str] = Query(
        None,
        description="Идентификатор корреляции (генерируется при отсутствии)",
        examples=["knowledge-provenance-1"],
    ),
    session: AsyncSession = Depends(get_session),
):
    """Provenance: query-params → ProvenanceQuery → provenance()."""
    query = ProvenanceQuery(
        entity_id=entity_id,
        organization_id=organization_id,
        event_types=_split_csv(event_types),
        time_range=_time_range(date_from, date_to),
        correlation_id=correlation_id,
    )
    await _bind_org_scope(session, organization_id)

    from backend.application.knowledge import KnowledgeReadService  # lazy

    service = KnowledgeReadService(session=session)
    result = await service.provenance(query)
    if not result.events:
        raise NotFoundError("Сущность не найдена в knowledge graph (нет provenance-данных)")
    return result.to_dict()
