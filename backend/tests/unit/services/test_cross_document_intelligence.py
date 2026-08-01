"""Tests for CrossDocumentIntelligenceService — Program C Wave C (C1).

Covers:
- related_documents: общие client/property/deal/organization измерения
- related_documents: сортировка по силе связи, limit, пустой контекст
- duplicate_documents: file_hash / title+client / title+property стратегии
- duplicate_documents: дедупликация кандидатов (seen)
- related_deals: client (через participants), property, organization
- related_deals: неподдерживаемый entity_type → []

Mock session pattern (как test_knowledge_edge_writer.py): session.execute
подменяется AsyncMock с side_effect — по одному результату на вызов.
"""
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest

from backend.services.knowledge.cross_document_intelligence import (
    CrossDocumentIntelligenceService,
    RelatedDocument,
    DuplicateDocument,
    RelatedDeal,
)


@pytest.fixture
def mock_session():
    return AsyncMock()


@pytest.fixture
def svc(mock_session):
    return CrossDocumentIntelligenceService(mock_session)


def _doc(doc_id, *, title="Договор", document_type="contract",
         client_id=None, property_id=None, deal_id=None, file_hash=None):
    doc = MagicMock()
    doc.id = doc_id
    doc.title = title
    doc.document_type = document_type
    doc.client_id = client_id
    doc.property_id = property_id
    doc.deal_id = deal_id
    doc.file_hash = file_hash
    doc.deleted_at = None
    return doc


def _deal(deal_id, *, title="Сделка", organization_id=None, property_id=None):
    deal = MagicMock()
    deal.id = deal_id
    deal.title = title
    deal.organization_id = organization_id
    deal.property_id = property_id
    deal.deleted_at = None
    return deal


def _participant(deal_id, client_id, role="buyer"):
    part = MagicMock()
    part.deal_id = deal_id
    part.client_id = client_id
    part.role = role
    part.deleted_at = None
    return part


def _result(*scalars, one=None):
    """Mock результата session.execute(): scalars().all() / scalar_one_or_none()."""
    result = MagicMock()
    scalars_mock = MagicMock()
    scalars_mock.all.return_value = list(scalars)
    scalars_mock.first.return_value = scalars[0] if scalars else None
    result.scalars.return_value = scalars_mock
    result.scalar_one_or_none.return_value = one
    return result


# ── related_documents ──────────────────────────────────────────

class TestRelatedDocuments:
    @pytest.mark.asyncio
    async def test_shared_client_and_property(self, svc):
        """Документы связаны через общий client_id и property_id."""
        src_id, c1, p1 = uuid4(), uuid4(), uuid4()
        d2_id, d3_id, d4_id = uuid4(), uuid4(), uuid4()
        src = _doc(src_id, client_id=c1, property_id=p1)
        d2 = _doc(d2_id, title="Д2", client_id=c1, property_id=None)
        d3 = _doc(d3_id, title="Д3", client_id=None, property_id=p1)
        d4 = _doc(d4_id, title="Д4", client_id=None, property_id=None)

        svc.session.execute = AsyncMock(
            side_effect=[_result(one=src), _result(d2, d3, d4)]
        )

        related = await svc.related_documents(src_id)

        assert len(related) == 2
        ids = {r.document_id for r in related}
        assert ids == {d2_id, d3_id}
        by_id = {r.document_id: r for r in related}
        assert by_id[d2_id].shared_via == ("client",)
        assert by_id[d2_id].strength == 1.0
        assert by_id[d3_id].shared_via == ("property",)
        assert by_id[d3_id].strength == 1.0

    @pytest.mark.asyncio
    async def test_organization_dimension_via_deal(self, svc):
        """Документы связаны через организацию сделки (deal.organization_id)."""
        src_id, c1, d1, d2, o1 = uuid4(), uuid4(), uuid4(), uuid4(), uuid4()
        src = _doc(src_id, client_id=c1, deal_id=d1)
        deal1 = _deal(d1, organization_id=o1)
        cand = _doc(uuid4(), title="Д2", client_id=c1, deal_id=d2)
        deal2 = _deal(d2, organization_id=o1)

        svc.session.execute = AsyncMock(
            side_effect=[
                _result(one=src),     # source document
                _result(one=deal1),   # org source deal
                _result(cand),        # candidates
                _result(one=deal2),   # org candidate deal
            ]
        )

        related = await svc.related_documents(src_id)

        assert len(related) == 1
        r = related[0]
        # client + organization = 2 измерения → strength 1.25 (формула 1+0.5*(1-1/n))
        assert set(r.shared_via) == {"client", "organization"}
        assert r.strength == pytest.approx(1.25)

    @pytest.mark.asyncio
    async def test_sorted_by_shared_dimensions(self, svc):
        """Сильнейшие связи первыми (по количеству измерений)."""
        src_id, c1, p1 = uuid4(), uuid4(), uuid4()
        src = _doc(src_id, client_id=c1, property_id=p1)
        weak = _doc(uuid4(), title="слаб", client_id=c1, property_id=None)
        strong = _doc(uuid4(), title="сильн", client_id=c1, property_id=p1)

        svc.session.execute = AsyncMock(
            side_effect=[_result(one=src), _result(weak, strong)]
        )

        related = await svc.related_documents(src_id)

        assert [r.title for r in related] == ["сильн", "слаб"]
        assert related[0].shared_dimensions == 2
        assert related[0].strength == pytest.approx(1.25)

    @pytest.mark.asyncio
    async def test_source_not_found_returns_empty(self, svc):
        """Нет исходного документа → пустой список, warning."""
        svc.session.execute = AsyncMock(return_value=_result(one=None))
        with patch("backend.services.knowledge.cross_document_intelligence.logger") as mock_log:
            related = await svc.related_documents(uuid4())
        assert related == []
        mock_log.warning.assert_called_once()

    @pytest.mark.asyncio
    async def test_no_context_returns_empty(self, svc):
        """Документ без client/property/deal → нет измерений → пусто."""
        src = _doc(uuid4(), client_id=None, property_id=None, deal_id=None)
        svc.session.execute = AsyncMock(return_value=_result(one=src))
        related = await svc.related_documents(src.id)
        assert related == []
        # Только один запрос — исходный документ; поиск кандидатов не запускался
        assert len(svc.session.execute.call_args_list) == 1


# ── duplicate_documents ────────────────────────────────────────

class TestDuplicateDocuments:
    @pytest.mark.asyncio
    async def test_all_strategies_sorted(self, svc):
        """file_hash → title_client → title_property (по убыванию уверенности)."""
        src_id, c1, p1 = uuid4(), uuid4(), uuid4()
        src = _doc(src_id, file_hash="abc123", client_id=c1, property_id=p1)
        by_hash = _doc(uuid4(), title="Х", file_hash="abc123", client_id=None)
        by_title_client = _doc(uuid4(), title=src.title, client_id=c1)
        by_title_property = _doc(uuid4(), title=src.title, property_id=p1)

        svc.session.execute = AsyncMock(
            side_effect=[
                _result(one=src),
                _result(by_hash),
                _result(by_title_client),
                _result(by_title_property),
            ]
        )

        dups = await svc.duplicate_documents(src_id)

        assert [d.match_type for d in dups] == ["file_hash", "title_client", "title_property"]
        assert dups[0].confidence == 1.0
        assert dups[1].confidence == 0.85
        assert dups[2].confidence == 0.80

    @pytest.mark.asyncio
    async def test_candidate_deduplication(self, svc):
        """Один кандидат из нескольких стратегий — только один раз (seen)."""
        src_id, c1 = uuid4(), uuid4()
        src = _doc(src_id, file_hash="abc", client_id=c1)
        same = _doc(uuid4(), title="Т", file_hash="abc", client_id=c1)

        svc.session.execute = AsyncMock(
            side_effect=[
                _result(one=src),
                _result(same),   # file_hash hit
                _result(same),   # title+client hit (тот же документ)
            ]
        )

        dups = await svc.duplicate_documents(src_id)

        assert len(dups) == 1
        assert dups[0].match_type == "file_hash"  # первая стратегия победила

    @pytest.mark.asyncio
    async def test_no_file_hash_skips_strategy(self, svc):
        """Без file_hash — стратегия file_hash не запускается."""
        src_id, c1 = uuid4(), uuid4()
        src = _doc(src_id, file_hash=None, client_id=c1)
        cand = _doc(uuid4(), title=src.title, client_id=c1)

        svc.session.execute = AsyncMock(
            side_effect=[_result(one=src), _result(cand)]
        )

        dups = await svc.duplicate_documents(src_id)

        assert len(dups) == 1
        assert dups[0].match_type == "title_client"
        # 2 запроса: source + title+client (file_hash-запрос не делался)
        assert len(svc.session.execute.call_args_list) == 2

    @pytest.mark.asyncio
    async def test_source_not_found(self, svc):
        svc.session.execute = AsyncMock(return_value=_result(one=None))
        dups = await svc.duplicate_documents(uuid4())
        assert dups == []
        svc.session.execute.assert_called_once()


# ── related_deals ──────────────────────────────────────────────

class TestRelatedDeals:
    @pytest.mark.asyncio
    async def test_deals_by_client(self, svc):
        """client → сделки через deal_participants (роль в shared_via)."""
        client_id, d1_id, d2_id = uuid4(), uuid4(), uuid4()
        part1 = _participant(d1_id, client_id, role="buyer")
        part2 = _participant(d2_id, client_id, role="seller")
        deal1 = _deal(d1_id, title="Сделка 1")
        deal2 = _deal(d2_id, title="Сделка 2")

        svc.session.execute = AsyncMock(
            side_effect=[
                _result(part1, part2),
                _result(one=deal1),
                _result(one=deal2),
            ]
        )

        deals = await svc.related_deals("client", client_id)

        assert len(deals) == 2
        by_id = {d.deal_id: d for d in deals}
        assert by_id[d1_id].shared_via == ("participant:buyer",)
        assert by_id[d2_id].shared_via == ("participant:seller",)
        assert by_id[d1_id].strength == 1.0

    @pytest.mark.asyncio
    async def test_deals_by_property(self, svc):
        """property → сделки через deals.property_id."""
        prop_id = uuid4()
        d1 = _deal(uuid4(), title="С1", property_id=prop_id)
        d2 = _deal(uuid4(), title="С2", property_id=prop_id)

        svc.session.execute = AsyncMock(side_effect=[_result(d1, d2)])

        deals = await svc.related_deals("property", prop_id)

        assert len(deals) == 2
        assert deals[0].shared_via == ("property",)

    @pytest.mark.asyncio
    async def test_deals_by_organization(self, svc):
        """organization → сделки через deals.organization_id."""
        org_id = uuid4()
        d1 = _deal(uuid4(), title="С1", organization_id=org_id)

        svc.session.execute = AsyncMock(side_effect=[_result(d1)])

        deals = await svc.related_deals("organization", org_id)

        assert len(deals) == 1
        assert deals[0].shared_via == ("organization",)

    @pytest.mark.asyncio
    async def test_unsupported_entity_type(self, svc):
        """Неизвестный entity_type → пусто, без запросов к БД."""
        deals = await svc.related_deals("regulation", uuid4())
        assert deals == []
        svc.session.execute.assert_not_called()

    @pytest.mark.asyncio
    async def test_participant_without_deal_skipped(self, svc):
        """Участник без сделки (deal удалена) → пропуск."""
        client_id, d1_id = uuid4(), uuid4()
        part = _participant(d1_id, client_id)
        svc.session.execute = AsyncMock(
            side_effect=[_result(part), _result(one=None)]
        )
        deals = await svc.related_deals("client", client_id)
        assert deals == []


# ── strength helper ────────────────────────────────────────────

class TestStrength:
    def test_strength_formula(self):
        """Формула 1 + 0.5 * (1 - 1/n): 1→1.0, 2→1.25, 3→1.333…"""
        assert CrossDocumentIntelligenceService._strength(1) == 1.0
        assert CrossDocumentIntelligenceService._strength(2) == pytest.approx(1.25)
        assert CrossDocumentIntelligenceService._strength(3) == pytest.approx(1.0 + 0.5 * (1 - 1 / 3))
        assert CrossDocumentIntelligenceService._strength(4) == pytest.approx(1.0 + 0.5 * (1 - 1 / 4))
