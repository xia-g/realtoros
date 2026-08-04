"""Pydantic-схемы ответов Knowledge API (D2.4).

Transport DTO'ы поверх D2.2 response-контрактов (frozen dataclasses):
- B4-пагинация ``{items, total, limit, offset}`` (Freeze v4 §4.2) для
  search / relations / timeline;
- контрактные dict'ы (``to_dict()``) для explain / provenance.

Схемы — только сериализация (OpenAPI-документация), валидация выполняется
D2.2 моделью (query.py) на входе и KnowledgeReadService (D2.3) на выходе.
Read-only (I15): ни одна схема не содержит write-полей.

Паттерн — по образцу D1.2 ``backend/application/query/schemas.py``.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field

from backend.application.knowledge.query import SubjectType


# ═══════════════════════════════════════════════════════════════════
# Value-object схемы
# ═══════════════════════════════════════════════════════════════════


class EntityReferenceSchema(BaseModel):
    """Ссылка на сущность knowledge-графа (D2.2 EntityReference)."""

    model_config = ConfigDict(extra="allow")

    entity_id: str = Field(..., description="UUID сущности графа", examples=["550e8400-e29b-41d4-a716-446655440000"])
    subject_type: SubjectType = Field(
        ..., description="Тип субъекта: deal | document | organization | workflow | entity"
    )
    resolved_identity: Optional[str] = Field(
        None, description="Разрешённая identity (ADR-051 Entity Resolution)"
    )


class SourceReferenceSchema(BaseModel):
    """Ссылка на источник факта (D2.2 SourceReference)."""

    model_config = ConfigDict(extra="allow")

    source_document_id: Optional[str] = Field(None, description="UUID документа-источника")
    source_event_id: Optional[str] = Field(None, description="UUID события-источника")
    source_name: Optional[str] = Field(None, description="Человекочитаемое имя источника")


class PartialResultMetadataSchema(BaseModel):
    """Метаданные (возможно частичного) результата (D2.1 §11.2)."""

    model_config = ConfigDict(extra="allow")

    total_count: int = Field(..., description="Полное число совпадений до среза")
    correlation_id: str = Field(..., description="Идентификатор корреляции запроса")
    page: Optional[int] = Field(None, description="Номер страницы (page-based пагинация)")
    page_size: Optional[int] = Field(None, description="Размер страницы")
    has_more: bool = Field(False, description="Есть ли следующие страницы")
    knowledge_revision_id: Optional[str] = Field(None, description="UUID knowledge-ревизии")
    source_document_id: Optional[str] = Field(None, description="UUID документа-источника")
    occurred_at: Optional[str] = Field(None, description="Время события (ISO 8601)")
    observed_at: Optional[str] = Field(None, description="Время наблюдения (ISO 8601)")
    provenance_reference: Optional[Dict[str, Any]] = Field(
        None, description="Ссылка на provenance (entity_id + organization_id)"
    )
    deterministic_ordering_key: Optional[str] = Field(
        None, description="Ключ детерминированной сортировки (P8)"
    )


# ═══════════════════════════════════════════════════════════════════
# Search (B4-пагинация)
# ═══════════════════════════════════════════════════════════════════


class KnowledgeSearchItemSchema(BaseModel):
    """Элемент результата knowledge-поиска (D2.2 KnowledgeSearchResult)."""

    model_config = ConfigDict(extra="allow")

    entity_id: str = Field(..., description="UUID найденной сущности", examples=["550e8400-e29b-41d4-a716-446655440000"])
    subject_type: SubjectType = Field(
        ..., description="Тип субъекта: deal | document | organization | workflow | entity"
    )
    resolved_identity: str = Field(..., description="Разрешённая identity (ADR-051)")
    confidence: float = Field(..., description="Уверенность совпадения (0.0..1.0)", examples=[0.95])
    relevance_score: float = Field(..., description="Оценка релевантности (0.0..1.0)", examples=[0.95])
    source_references: List[SourceReferenceSchema] = Field(
        default_factory=list, description="Источники факта (документы/события)"
    )
    metadata: Optional[PartialResultMetadataSchema] = Field(None, description="Метаданные результата")


class KnowledgeSearchPageSchema(BaseModel):
    """B4-страница knowledge-поиска: {items, total, limit, offset}."""

    items: List[KnowledgeSearchItemSchema] = Field(..., description="Срез результатов [offset:offset+limit]")
    total: int = Field(..., description="Полное число совпадений до среза")
    limit: int = Field(..., description="Запрошенный размер страницы")
    offset: int = Field(..., description="Смещение, 0-based")


# ═══════════════════════════════════════════════════════════════════
# Relations (B4-пагинация)
# ═══════════════════════════════════════════════════════════════════


class RelationItemSchema(BaseModel):
    """Связь source→target с confidence (D2.2 RelationResult)."""

    model_config = ConfigDict(extra="allow")

    source: EntityReferenceSchema = Field(..., description="Исходная сущность")
    target: EntityReferenceSchema = Field(..., description="Целевая сущность")
    edge_type: str = Field(
        ..., description="Тип ребра: SAME_AS | BELONGS_TO | REFERENCES | MENTIONED_IN", examples=["REFERENCES"]
    )
    confidence: float = Field(..., description="Уверенность связи (0.0..1.0)", examples=[0.8])
    occurred_at: Optional[str] = Field(None, description="Время связи (ISO 8601)")
    metadata: Optional[PartialResultMetadataSchema] = Field(None, description="Метаданные результата")


class RelationPageSchema(BaseModel):
    """B4-страница связей: {items, total, limit, offset}."""

    items: List[RelationItemSchema] = Field(..., description="Срез связей [offset:offset+limit]")
    total: int = Field(..., description="Число связей до среза (с учётом confidence-порога)")
    limit: int = Field(..., description="Запрошенный limit")
    offset: int = Field(..., description="Смещение, 0-based")


# ═══════════════════════════════════════════════════════════════════
# Timeline (B4-пагинация)
# ═══════════════════════════════════════════════════════════════════


class TimelineEventSchema(BaseModel):
    """Событие timeline сущности (knowledge.revision, D2.3)."""

    model_config = ConfigDict(extra="allow")

    type: str = Field(..., description="Тип события (knowledge.revision)", examples=["knowledge.revision"])
    at: Optional[str] = Field(None, description="Время события (ISO 8601)")
    revision_id: str = Field(..., description="UUID knowledge-ревизии")
    revision_number: int = Field(..., description="Номер ревизии")
    source_document_id: str = Field(..., description="UUID документа-источника")


class TimelinePageSchema(BaseModel):
    """B4-страница timeline: {items, total, limit, offset}."""

    items: List[TimelineEventSchema] = Field(..., description="Срез событий [offset:offset+limit]")
    total: int = Field(..., description="Полное число событий")
    limit: int = Field(..., description="Запрошенный limit")
    offset: int = Field(..., description="Смещение, 0-based")


# ═══════════════════════════════════════════════════════════════════
# Explain (без пагинации — единичный результат)
# ═══════════════════════════════════════════════════════════════════


class ReasoningStepSchema(BaseModel):
    """Шаг цепочки рассуждений (D2.3 explain, из edge.meta)."""

    model_config = ConfigDict(extra="allow")

    step: str = Field(..., description="Тип шага (edge_type)", examples=["REFERENCES"])
    source_node_id: str = Field(..., description="UUID исходного узла графа")
    target_node_id: str = Field(..., description="UUID целевого узла графа")
    edge_type: str = Field(..., description="Тип ребра")
    confidence: float = Field(..., description="Уверенность шага (0.0..1.0)")
    strategy: Optional[str] = Field(None, description="Стратегия создания ребра (builder/enrichment)")
    source_event: Optional[str] = Field(None, description="Событие-источник")
    source_document_id: Optional[str] = Field(None, description="UUID документа-источника")
    evidence: Optional[Dict[str, Any]] = Field(None, description="Дополнительные улики")


class ExplanationResultSchema(BaseModel):
    """Объяснение связи source→target (D2.2 ExplanationResult)."""

    model_config = ConfigDict(extra="allow")

    source: EntityReferenceSchema = Field(..., description="Исходная сущность")
    target: Optional[EntityReferenceSchema] = Field(None, description="Целевая сущность")
    reasoning_steps: List[ReasoningStepSchema] = Field(
        default_factory=list, description="Цепочка рассуждений (кратчайший путь)"
    )
    confidence: float = Field(..., description="Общая уверенность (слабейшее звено пути, 0.0..1.0)")
    metadata: Optional[PartialResultMetadataSchema] = Field(None, description="Метаданные результата")


# ═══════════════════════════════════════════════════════════════════
# Provenance (без пагинации — единичный результат)
# ═══════════════════════════════════════════════════════════════════


class ProvenanceEventSchema(BaseModel):
    """Событие-источник факта о сущности (D2.3 provenance, из edge.meta)."""

    model_config = ConfigDict(extra="allow")

    edge_type: str = Field(..., description="Тип ребра-источника", examples=["REFERENCES"])
    confidence: float = Field(..., description="Уверенность факта (0.0..1.0)")
    strategy: Optional[str] = Field(None, description="Стратегия создания ребра")
    source_event: Optional[str] = Field(None, description="Событие-источник")
    source_document_id: Optional[str] = Field(None, description="UUID документа-источника")
    evidence: Optional[Dict[str, Any]] = Field(None, description="Дополнительные улики")


class ProvenanceResultSchema(BaseModel):
    """Provenance фактов о сущности (D2.2 ProvenanceResult)."""

    model_config = ConfigDict(extra="allow")

    entity_id: str = Field(..., description="UUID сущности", examples=["550e8400-e29b-41d4-a716-446655440000"])
    events: List[ProvenanceEventSchema] = Field(default_factory=list, description="События-источники фактов")
    metadata: Optional[PartialResultMetadataSchema] = Field(None, description="Метаданные результата")
