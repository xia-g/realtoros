"""Tests for RelationshipEnrichmentService — Program C Wave C (C2).

Covers:
- enrich_belongs_to: sync_entity(organization) + BELONGS_TO ребро, confidence 0.95,
  provenance в metadata ребра
- enrich_same_as: SAME_AS с переданным confidence (таксономия ADR-051)
- enrich_references: REFERENCES с default confidence 0.9
- enrich_mentioned_in: sync_entity(document) + MENTIONED_IN (entity → document)
- enrich_document_entities: batch — пропуск неполных/невалидных записей
- created=False: ребро уже существовало → result.created False
- score_confidence: формула ADR-051 (1 - Π(1 - w_i)), conflict × 0.7
- confidence_level: дискретная таксономия EXACT/HIGH/MEDIUM/LOW/NONE

Mock session pattern (как test_knowledge_edge_writer.py): KnowledgeEdgeWriter и
GraphLifecycleService подменяются на уровне модуля (patch), их методы — AsyncMock.
"""
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest

from backend.services.knowledge.relationship_enrichment import (
    RelationshipEnrichmentService,
    EnrichmentResult,
)


@pytest.fixture
def mock_session():
    return AsyncMock()


@pytest.fixture
def svc(mock_session):
    """Сервис с подменёнными writer/lifecycle на уровне модуля."""
    with patch("backend.services.knowledge.relationship_enrichment.KnowledgeEdgeWriter") as mock_writer_cls, \
         patch("backend.services.knowledge.relationship_enrichment.GraphLifecycleService") as mock_lifecycle_cls:
        writer = mock_writer_cls.return_value
        writer.create_edge_between_entities = AsyncMock(return_value=True)
        lifecycle = mock_lifecycle_cls.return_value
        lifecycle.sync_entity = AsyncMock(return_value=MagicMock())
        service = RelationshipEnrichmentService(mock_session)
        service._writer = writer
        service._lifecycle = lifecycle
        yield service


# ── enrich_belongs_to ──────────────────────────────────────────

class TestBelongsTo:
    @pytest.mark.asyncio
    async def test_creates_belongs_to_edge(self, svc):
        """deal → organization: sync_entity + BELONGS_TO (confidence 0.95)."""
        deal_id, org_id = uuid4(), uuid4()

        result = await svc.enrich_belongs_to(
            entity_type="deal",
            entity_id=deal_id,
            organization_id=org_id,
            evidence={"fk": "deals.organization_id"},
            source_event="deal.created",
        )

        # Узел организации синхронизирован
        svc._lifecycle.sync_entity.assert_awaited_once_with(
            entity_type="organization",
            entity_id=org_id,
            title="organization",
        )
        # Ребро создано writer'ом
        svc._writer.create_edge_between_entities.assert_awaited_once()
        kwargs = svc._writer.create_edge_between_entities.await_args.kwargs
        assert kwargs["source_entity_type"] == "deal"
        assert kwargs["source_entity_id"] == deal_id
        assert kwargs["target_entity_type"] == "organization"
        assert kwargs["target_entity_id"] == org_id
        assert kwargs["edge_type"] == "BELONGS_TO"
        assert kwargs["confidence"] == 0.95
        # Provenance в metadata ребра
        assert kwargs["metadata"]["strategy"] == "structural_fk"
        assert kwargs["metadata"]["enrichment"] == "wave_c"
        assert kwargs["metadata"]["evidence"] == {"fk": "deals.organization_id"}
        assert kwargs["metadata"]["source_event"] == "deal.created"

        assert isinstance(result, EnrichmentResult)
        assert result.created is True
        assert result.edge_type == "BELONGS_TO"
        assert result.confidence == 0.95
        assert result.strategy == "structural_fk"

    @pytest.mark.asyncio
    async def test_custom_confidence(self, svc):
        """Явный confidence переопределяет дефолт."""
        await svc.enrich_belongs_to(
            entity_type="client",
            entity_id=uuid4(),
            organization_id=uuid4(),
            confidence=0.98,
        )
        kwargs = svc._writer.create_edge_between_entities.await_args.kwargs
        assert kwargs["confidence"] == 0.98

    @pytest.mark.asyncio
    async def test_already_exists_returns_created_false(self, svc):
        """Ребро уже существовало (writer вернул False) → created=False."""
        svc._writer.create_edge_between_entities = AsyncMock(return_value=False)
        result = await svc.enrich_belongs_to(
            entity_type="deal",
            entity_id=uuid4(),
            organization_id=uuid4(),
        )
        assert result.created is False


# ── enrich_same_as ─────────────────────────────────────────────

class TestSameAs:
    @pytest.mark.asyncio
    async def test_creates_same_as_edge(self, svc):
        """SAME_AS: source ↔ target с переданным confidence."""
        src, tgt = uuid4(), uuid4()

        result = await svc.enrich_same_as(
            entity_type="client",
            source_entity_id=src,
            target_entity_id=tgt,
            confidence=0.97,
            strategy="exact_inn",
            evidence={"inn": "770100045451234"},
        )

        kwargs = svc._writer.create_edge_between_entities.await_args.kwargs
        assert kwargs["edge_type"] == "SAME_AS"
        assert kwargs["source_entity_id"] == src
        assert kwargs["target_entity_id"] == tgt
        assert kwargs["confidence"] == 0.97
        assert kwargs["metadata"]["strategy"] == "exact_inn"
        assert result.edge_type == "SAME_AS"
        assert result.confidence == 0.97

    @pytest.mark.asyncio
    async def test_no_sync_entity_called(self, svc):
        """SAME_AS не синхронизирует узлы (резолюция не создаёт узлы)."""
        await svc.enrich_same_as(
            entity_type="client",
            source_entity_id=uuid4(),
            target_entity_id=uuid4(),
            confidence=0.9,
            strategy="fuzzy_name",
        )
        svc._lifecycle.sync_entity.assert_not_awaited()


# ── enrich_references ──────────────────────────────────────────

class TestReferences:
    @pytest.mark.asyncio
    async def test_creates_references_edge(self, svc):
        """REFERENCES: deal → property (default confidence 0.9)."""
        deal_id, prop_id = uuid4(), uuid4()

        result = await svc.enrich_references(
            source_entity_type="deal",
            source_entity_id=deal_id,
            target_entity_type="property",
            target_entity_id=prop_id,
            source_document_id=uuid4(),
        )

        kwargs = svc._writer.create_edge_between_entities.await_args.kwargs
        assert kwargs["edge_type"] == "REFERENCES"
        assert kwargs["confidence"] == 0.9
        assert kwargs["metadata"]["source_document_id"]
        assert result.edge_type == "REFERENCES"
        assert result.strategy == "extraction"


# ── enrich_mentioned_in ────────────────────────────────────────

class TestMentionedIn:
    @pytest.mark.asyncio
    async def test_creates_mentioned_in_edge(self, svc):
        """MENTIONED_IN: entity → document; узел документа синхронизируется."""
        ent_id, doc_id = uuid4(), uuid4()

        result = await svc.enrich_mentioned_in(
            entity_type="client",
            entity_id=ent_id,
            document_id=doc_id,
            strategy="document_extraction",
            confidence=0.85,
        )

        svc._lifecycle.sync_entity.assert_awaited_once_with(
            entity_type="document",
            entity_id=doc_id,
            title="document",
        )
        kwargs = svc._writer.create_edge_between_entities.await_args.kwargs
        assert kwargs["source_entity_type"] == "client"
        assert kwargs["source_entity_id"] == ent_id
        assert kwargs["target_entity_type"] == "document"
        assert kwargs["target_entity_id"] == doc_id
        assert kwargs["edge_type"] == "MENTIONED_IN"
        assert kwargs["confidence"] == 0.85
        assert kwargs["metadata"]["source_event"] == "document.ready"
        assert result.edge_type == "MENTIONED_IN"

    @pytest.mark.asyncio
    async def test_document_id_in_provenance(self, svc):
        """source_document_id попадает в provenance."""
        doc_id = uuid4()
        await svc.enrich_mentioned_in(
            entity_type="property",
            entity_id=uuid4(),
            document_id=doc_id,
        )
        kwargs = svc._writer.create_edge_between_entities.await_args.kwargs
        assert kwargs["metadata"]["source_document_id"] == str(doc_id)


# ── enrich_document_entities (batch) ───────────────────────────

class TestDocumentEntities:
    @pytest.mark.asyncio
    async def test_batch_creates_edges_for_valid_entities(self, svc):
        """Валидные сущности → по одному MENTIONED_IN результату на каждую."""
        doc_id = uuid4()
        e1, e2 = uuid4(), uuid4()
        entities = [
            {"entity_type": "client", "entity_id": str(e1), "confidence": 0.9},
            {"entity_type": "property", "entity_id": str(e2), "confidence": 0.8,
             "strategy": "ner", "evidence": {"span": "ул. Ленина"}},
        ]

        results = await svc.enrich_document_entities(
            document_id=doc_id,
            extracted_entities=entities,
        )

        assert len(results) == 2
        assert all(r.edge_type == "MENTIONED_IN" for r in results)
        assert svc._writer.create_edge_between_entities.await_count == 2
        # Второй вызов — с кастомной стратегией из записи
        second_kwargs = svc._writer.create_edge_between_entities.await_args_list[1].kwargs
        assert second_kwargs["metadata"]["strategy"] == "ner"
        assert second_kwargs["metadata"]["evidence"] == {"span": "ул. Ленина"}

    @pytest.mark.asyncio
    async def test_batch_skips_incomplete_and_invalid(self, svc):
        """Пропуск записей без entity_type/entity_id и с невалидным UUID."""
        doc_id = uuid4()
        entities = [
            {"entity_type": "client"},                       # нет entity_id
            {"entity_id": str(uuid4())},                     # нет entity_type
            {"entity_type": "client", "entity_id": "not-a-uuid"},  # битый UUID
            {"entity_type": "deal", "entity_id": str(uuid4())},    # валидная
        ]

        results = await svc.enrich_document_entities(
            document_id=doc_id,
            extracted_entities=entities,
        )

        assert len(results) == 1
        svc._writer.create_edge_between_entities.assert_awaited_once()
        kwargs = svc._writer.create_edge_between_entities.await_args.kwargs
        assert kwargs["target_entity_id"] == doc_id
        assert kwargs["edge_type"] == "MENTIONED_IN"

    @pytest.mark.asyncio
    async def test_empty_batch(self, svc):
        results = await svc.enrich_document_entities(
            document_id=uuid4(),
            extracted_entities=[],
        )
        assert results == []
        svc._writer.create_edge_between_entities.assert_not_awaited()


# ── Confidence scoring (ADR-051) ───────────────────────────────

class TestConfidence:
    def test_weighted_formula(self):
        """1 - Π(1 - w_i): ИНН 0.40 + ФИО 0.2125 → 0.5275 (пример ADR-051)."""
        score = RelationshipEnrichmentService.score_confidence(
            {"inn_exact": 0.40, "name_fuzzy": 0.2125}
        )
        assert score == pytest.approx(0.5275, abs=1e-4)

    def test_empty_signals(self):
        assert RelationshipEnrichmentService.score_confidence({}) == 0.0

    def test_conflict_penalty(self):
        """Конфликтующие признаки → × 0.7."""
        base = RelationshipEnrichmentService.score_confidence({"inn_exact": 0.5})
        conflicted = RelationshipEnrichmentService.score_confidence(
            {"inn_exact": 0.5}, conflict=True
        )
        assert conflicted == pytest.approx(base * 0.7, abs=1e-4)

    def test_clamped_weights(self):
        """Веса вне [0,1] зажимаются."""
        score = RelationshipEnrichmentService.score_confidence({"a": 2.0, "b": -1.0})
        assert score == pytest.approx(1.0, abs=1e-4)

    def test_confidence_levels(self):
        """Дискретная таксономия ADR-051 §2.3."""
        levels = RelationshipEnrichmentService.confidence_level
        assert levels(0.97) == "EXACT"
        assert levels(0.95) == "EXACT"
        assert levels(0.85) == "HIGH"
        assert levels(0.6) == "MEDIUM"
        assert levels(0.3) == "LOW"
        assert levels(0.1) == "NONE"


# ── EnrichmentResult invariants ────────────────────────────────

class TestResultImmutability:
    def test_result_is_frozen_dataclass(self):
        r = EnrichmentResult(
            edge_type="BELONGS_TO",
            source_entity_type="deal",
            source_entity_id=uuid4(),
            target_entity_type="organization",
            target_entity_id=uuid4(),
            confidence=0.95,
            strategy="structural_fk",
            created=True,
            provenance={"strategy": "structural_fk"},
        )
        with pytest.raises(Exception):
            r.created = False  # frozen → нельзя мутировать (invariant Q8)
