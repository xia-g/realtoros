"""RelationshipEnrichmentService — автоматическое построение связей (Program C Wave C).

C2. Relationship enrichment:
- BELONGS_TO  — принадлежность (deal → organization, client → organization)
- SAME_AS     — тождественность (entity ↔ entity, из resolution/дубликатов)
- REFERENCES  — ссылка (deal → property, document → entity)
- MENTIONED_IN — сущность упомянута в документе (извлечена из document.ready)

Правила (Freeze v2 / ADR-052):
- ВСЕ рёбра создаются ТОЛЬКО через KnowledgeEdgeWriter (sole writer).
- Узлы обеспечиваются через GraphLifecycleService.sync_entity() (идемпотентный
  upsert) — тот же путь, что GraphSyncConsumer/EntityResolvedConsumer.
- Confidence — по формуле ADR-051 (weighted signals): 1 - Π(1 - w_i).
- Provenance каждой связи записывается в metadata ребра:
  strategy, evidence, source_event, source_document_id.

Контракт вызова: сервис не коммитит сам — вызывающий код (consumer/route)
управляет транзакцией, как KnowledgeEdgeWriter.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from structlog import get_logger

from backend.services.knowledge_edge_writer import EdgeType, KnowledgeEdgeWriter
from backend.services.graph_lifecycle_service import GraphLifecycleService

logger = get_logger(__name__)


@dataclass(frozen=True)
class EnrichmentResult:
    """Результат одной enrichment-операции (immutable, invariant Q8)."""

    edge_type: str
    source_entity_type: str
    source_entity_id: UUID
    target_entity_type: str
    target_entity_id: UUID
    confidence: float
    strategy: str
    created: bool  # True — ребро вставлено, False — уже существовало/пропущено
    provenance: dict = field(default_factory=dict)


class RelationshipEnrichmentService:
    """Строит семантические связи поверх живого графа.

    Принимает session (SQLAlchemy async). Рёбра — только через
    KnowledgeEdgeWriter (ADR-052 sole writer). Узлы — через
    GraphLifecycleService.sync_entity().
    """

    def __init__(self, session):
        self.session = session
        self._writer = KnowledgeEdgeWriter(session=session)
        self._lifecycle = GraphLifecycleService(session=session)

    # ── Публичный API ──────────────────────────────────────────

    async def enrich_belongs_to(
        self,
        *,
        entity_type: str,
        entity_id: UUID,
        organization_id: UUID,
        strategy: str = "structural_fk",
        evidence: dict | None = None,
        confidence: float | None = None,
        source_event: str | None = None,
        source_document_id: UUID | None = None,
    ) -> EnrichmentResult:
        """BELONGS_TO: сущность (deal/client) → организация.

        Confidence по умолчанию: 0.95 (структурная FK-связь, EXACT по ADR-051).
        """
        conf = confidence if confidence is not None else 0.95
        provenance = self._provenance(
            strategy=strategy,
            evidence=evidence,
            source_event=source_event,
            source_document_id=source_document_id,
        )
        await self._lifecycle.sync_entity(
            entity_type="organization",
            entity_id=organization_id,
            title="organization",
        )
        created = await self._writer.create_edge_between_entities(
            source_entity_type=entity_type,
            source_entity_id=entity_id,
            target_entity_type="organization",
            target_entity_id=organization_id,
            edge_type=EdgeType.BELONGS_TO,
            confidence=conf,
            metadata=provenance,
        )
        return self._result(
            EdgeType.BELONGS_TO, entity_type, entity_id,
            "organization", organization_id, conf, strategy, created, provenance,
        )

    async def enrich_same_as(
        self,
        *,
        entity_type: str,
        source_entity_id: UUID,
        target_entity_id: UUID,
        confidence: float,
        strategy: str,
        evidence: dict | None = None,
        source_event: str | None = None,
        source_document_id: UUID | None = None,
    ) -> EnrichmentResult:
        """SAME_AS: тождественность двух сущностей (resolution / дубликаты).

        Confidence передаётся вызывающим кодом (ADR-051 taxonomy:
        EXACT 0.95-1.0, HIGH 0.80-0.94, MEDIUM 0.50-0.79).
        """
        provenance = self._provenance(
            strategy=strategy,
            evidence=evidence,
            source_event=source_event,
            source_document_id=source_document_id,
        )
        created = await self._writer.create_edge_between_entities(
            source_entity_type=entity_type,
            source_entity_id=source_entity_id,
            target_entity_type=entity_type,
            target_entity_id=target_entity_id,
            edge_type=EdgeType.SAME_AS,
            confidence=confidence,
            metadata=provenance,
        )
        return self._result(
            EdgeType.SAME_AS, entity_type, source_entity_id,
            entity_type, target_entity_id, confidence, strategy, created, provenance,
        )

    async def enrich_references(
        self,
        *,
        source_entity_type: str,
        source_entity_id: UUID,
        target_entity_type: str,
        target_entity_id: UUID,
        strategy: str = "extraction",
        evidence: dict | None = None,
        confidence: float | None = None,
        source_event: str | None = None,
        source_document_id: UUID | None = None,
    ) -> EnrichmentResult:
        """REFERENCES: ссылка deal → property, document → entity и т.п.

        Confidence по умолчанию: 0.9 (извлечённая/структурная связь, HIGH).
        """
        conf = confidence if confidence is not None else 0.9
        provenance = self._provenance(
            strategy=strategy,
            evidence=evidence,
            source_event=source_event,
            source_document_id=source_document_id,
        )
        created = await self._writer.create_edge_between_entities(
            source_entity_type=source_entity_type,
            source_entity_id=source_entity_id,
            target_entity_type=target_entity_type,
            target_entity_id=target_entity_id,
            edge_type=EdgeType.REFERENCES,
            confidence=conf,
            metadata=provenance,
        )
        return self._result(
            EdgeType.REFERENCES, source_entity_type, source_entity_id,
            target_entity_type, target_entity_id, conf, strategy, created, provenance,
        )

    async def enrich_mentioned_in(
        self,
        *,
        entity_type: str,
        entity_id: UUID,
        document_id: UUID,
        strategy: str = "document_extraction",
        evidence: dict | None = None,
        confidence: float | None = None,
        source_event: str = "document.ready",
    ) -> EnrichmentResult:
        """MENTIONED_IN: сущность → документ (извлечена из document.ready).

        Направление: entity → document (ADR-052 §2.2).
        Узел документа обеспечивается через sync_entity("document").
        """
        conf = confidence if confidence is not None else 0.9
        provenance = self._provenance(
            strategy=strategy,
            evidence=evidence,
            source_event=source_event,
            source_document_id=document_id,
        )
        await self._lifecycle.sync_entity(
            entity_type="document",
            entity_id=document_id,
            title="document",
        )
        created = await self._writer.create_edge_between_entities(
            source_entity_type=entity_type,
            source_entity_id=entity_id,
            target_entity_type="document",
            target_entity_id=document_id,
            edge_type=EdgeType.MENTIONED_IN,
            confidence=conf,
            metadata=provenance,
        )
        return self._result(
            EdgeType.MENTIONED_IN, entity_type, entity_id,
            "document", document_id, conf, strategy, created, provenance,
        )

    async def enrich_document_entities(
        self,
        *,
        document_id: UUID,
        extracted_entities: list[dict],
        source_event: str = "document.ready",
    ) -> list[EnrichmentResult]:
        """Пакетная обработка document.ready: все извлечённые сущности → MENTIONED_IN.

        extracted_entities: список dict {entity_type, entity_id, confidence, strategy, evidence}.

        Устойчиво к отсутствию узлов: KnowledgeEdgeWriter пропускает ребро
        с warning, если узел не найден (не создаёт узлы сам).
        """
        results: list[EnrichmentResult] = []
        for ent in extracted_entities:
            entity_type = ent.get("entity_type")
            entity_id = ent.get("entity_id")
            if not entity_type or not entity_id:
                logger.warning(
                    "enrich_document_entities_skip_incomplete",
                    document_id=str(document_id),
                    entity=ent,
                )
                continue
            try:
                entity_uuid = UUID(str(entity_id))
            except (ValueError, AttributeError):
                logger.warning(
                    "enrich_document_entities_invalid_uuid",
                    document_id=str(document_id),
                    entity_id=entity_id,
                )
                continue

            result = await self.enrich_mentioned_in(
                entity_type=entity_type,
                entity_id=entity_uuid,
                document_id=document_id,
                strategy=ent.get("strategy", "document_extraction"),
                evidence=ent.get("evidence"),
                confidence=ent.get("confidence"),
                source_event=source_event,
            )
            results.append(result)
        return results

    # ── Confidence scoring (ADR-051 weighted formula) ──────────

    @staticmethod
    def score_confidence(signals: dict[str, float], conflict: bool = False) -> float:
        """Weighted confidence: 1 - Π(1 - w_i) (ADR-051 §2.3).

        Args:
            signals: {signal_name: weight} — вес каждого совпавшего признака.
            conflict: если признаки указывают на разных кандидатов — × 0.7.

        Пример (ADR-051): ИНН exact (0.40) + ФИО fuzzy 0.85 (0.25×0.85=0.2125):
            1 - (0.60 × 0.7875) = 0.5275 → MEDIUM.
        """
        if not signals:
            return 0.0
        product = 1.0
        for weight in signals.values():
            product *= 1.0 - max(0.0, min(1.0, weight))
        combined = 1.0 - product
        if conflict:
            combined *= 0.7
        return round(max(0.0, min(1.0, combined)), 4)

    @staticmethod
    def confidence_level(confidence: float) -> str:
        """Дискретная таксономия ADR-051 §2.3."""
        if confidence >= 0.95:
            return "EXACT"
        if confidence >= 0.80:
            return "HIGH"
        if confidence >= 0.50:
            return "MEDIUM"
        if confidence >= 0.20:
            return "LOW"
        return "NONE"

    # ── Внутренние хелперы ─────────────────────────────────────

    @staticmethod
    def _provenance(
        *,
        strategy: str,
        evidence: dict | None,
        source_event: str | None,
        source_document_id: UUID | None,
    ) -> dict[str, Any]:
        """Provenance связи (C2): происхождение каждой связи.

        Сохраняется в metadata ребра — аудируемость «кто, когда, почему
        создал связь» (ADR-052 §2.3, ADR-030 append-only event log).
        """
        provenance: dict[str, Any] = {
            "strategy": strategy,
            "enrichment": "wave_c",
        }
        if evidence:
            provenance["evidence"] = evidence
        if source_event:
            provenance["source_event"] = source_event
        if source_document_id:
            provenance["source_document_id"] = str(source_document_id)
        return provenance

    @staticmethod
    def _result(
        edge_type: EdgeType,
        source_type: str,
        source_id: UUID,
        target_type: str,
        target_id: UUID,
        confidence: float,
        strategy: str,
        created: bool,
        provenance: dict,
    ) -> EnrichmentResult:
        if created:
            logger.info(
                "relationship_enriched",
                edge_type=str(edge_type),
                source_entity_type=source_type,
                source_entity_id=str(source_id),
                target_entity_type=target_type,
                target_entity_id=str(target_id),
                confidence=confidence,
                strategy=strategy,
            )
        else:
            logger.debug(
                "relationship_already_exists",
                edge_type=str(edge_type),
                source_entity_type=source_type,
                target_entity_type=target_type,
            )
        return EnrichmentResult(
            edge_type=str(edge_type),
            source_entity_type=source_type,
            source_entity_id=source_id,
            target_entity_type=target_type,
            target_entity_id=target_id,
            confidence=confidence,
            strategy=strategy,
            created=created,
            provenance=provenance,
        )
