"""CrossDocumentIntelligenceService — cross-document intelligence (Program C Wave C).

C1. Cross-document intelligence:
- related_documents(document_id) — документы, связанные через общих участников
  (client), property, organization (через deal).
- duplicate_documents(document_id) — обнаружение дубликатов документов
  (file_hash exact, title+client match).
- related_deals(entity_type, entity_id) — сделки, связанные с сущностью
  через общего участника (client), объект (property) или организацию.

Правила (Freeze v2):
- Сервис ТОЛЬКО читает (read-only). Никаких записей в graph_edges.
- Рёбра/узлы создаёт KnowledgeEdgeWriter / GraphLifecycleService (ADR-052).
- Идентичность сущностей — по контракту ADR-051 (entity_type + entity_id).

Результаты — immutable dataclasses (invariant Q8: query result immutable).
"""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import or_, select
from structlog import get_logger

from backend.models.document import Document
from backend.models.deal import Deal
from backend.models.deal_participant import DealParticipant

logger = get_logger(__name__)


@dataclass(frozen=True)
class RelatedDocument:
    """Связанный документ (C1)."""

    document_id: UUID
    title: str
    document_type: str
    shared_via: tuple[str, ...]  # ("client", "property", "deal", "organization")
    strength: float  # 1.0 / количество общих измерений (нормированная сила связи)

    @property
    def shared_dimensions(self) -> int:
        return len(self.shared_via)


@dataclass(frozen=True)
class DuplicateDocument:
    """Потенциальный дубликат документа (C1)."""

    document_id: UUID
    title: str
    document_type: str
    match_type: str  # "file_hash" | "title_client" | "title_property"
    confidence: float


@dataclass(frozen=True)
class RelatedDeal:
    """Сделка, связанная с сущностью (C1)."""

    deal_id: UUID
    title: str
    shared_via: tuple[str, ...]
    strength: float


# ── Поддерживаемые типы сущностей для related_deals (ADR-051) ──
DEAL_LINK_CLIENT = "client"
DEAL_LINK_PROPERTY = "property"
DEAL_LINK_ORGANIZATION = "organization"

_SUPPORTED_DEAL_ENTITY_TYPES = {
    DEAL_LINK_CLIENT,
    DEAL_LINK_PROPERTY,
    DEAL_LINK_ORGANIZATION,
}


class CrossDocumentIntelligenceService:
    """Поиск связей между документами, дубликатов и связанных сделок.

    Read-only. Принимает SQLAlchemy async session.
    """

    def __init__(self, session):
        self.session = session

    # ── C1a. Related documents ──────────────────────────────────

    async def related_documents(
        self,
        document_id: UUID,
        limit: int = 20,
    ) -> list[RelatedDocument]:
        """Найти документы, связанные через общие сущности.

        Измерения связи (shared_via):
        - client: общий client_id (прямая ссылка на документе)
        - property: общий property_id
        - deal: общий deal_id
        - organization: организация сделки (через deal.organization_id)

        Сначала загружается исходный документ; если его нет — пустой список.
        """
        doc = await self._get_document(document_id)
        if doc is None:
            logger.warning("cross_doc_source_not_found", document_id=str(document_id))
            return []

        # Контекст исходного документа
        client_id = doc.client_id
        property_id = doc.property_id
        deal_id = doc.deal_id
        organization_id = None
        if deal_id is not None:
            organization_id = await self._deal_organization_id(deal_id)

        if not any([client_id, property_id, deal_id, organization_id]):
            return []

        # Документы, разделяющие хотя бы одно измерение
        filters = []
        if client_id is not None:
            filters.append(Document.client_id == client_id)
        if property_id is not None:
            filters.append(Document.property_id == property_id)
        if deal_id is not None:
            filters.append(Document.deal_id == deal_id)

        related: list[RelatedDocument] = []
        if filters:
            stmt = (
                select(Document)
                .where(
                    or_(*filters),
                    Document.id != document_id,
                    Document.deleted_at.is_(None),
                )
                .limit(limit * 2)  # запас — организация фильтруется ниже
            )
            result = await self.session.execute(stmt)
            for cand in result.scalars().all():
                shared: list[str] = []
                if client_id is not None and cand.client_id == client_id:
                    shared.append(DEAL_LINK_CLIENT)
                if property_id is not None and cand.property_id == property_id:
                    shared.append(DEAL_LINK_PROPERTY)
                if deal_id is not None and cand.deal_id == deal_id:
                    shared.append("deal")

                # Организация: документ связан со сделкой, чья организация совпадает
                if organization_id is not None and cand.deal_id is not None:
                    cand_org = await self._deal_organization_id(cand.deal_id)
                    if cand_org == organization_id:
                        shared.append(DEAL_LINK_ORGANIZATION)

                if shared:
                    related.append(
                        RelatedDocument(
                            document_id=cand.id,
                            title=cand.title,
                            document_type=cand.document_type,
                            shared_via=tuple(dict.fromkeys(shared)),
                            strength=self._strength(len(set(shared))),
                        )
                    )

        # Сильнейшие связи первыми
        related.sort(key=lambda r: (-r.shared_dimensions, r.document_id))
        return related[:limit]

    # ── C1b. Duplicate documents ────────────────────────────────

    async def duplicate_documents(
        self,
        document_id: UUID,
        limit: int = 20,
    ) -> list[DuplicateDocument]:
        """Найти потенциальные дубликаты документа.

        Стратегии (по убыванию надёжности):
        1. file_hash exact (EXACT, confidence 1.0) — бинарно идентичный файл
        2. title + client_id exact (HIGH, confidence 0.85) — тот же клиент,
           то же название (перезаливка/двойная загрузка)
        3. title + property_id exact (HIGH, confidence 0.80) — тот же объект,
           то же название
        """
        doc = await self._get_document(document_id)
        if doc is None:
            return []

        duplicates: list[DuplicateDocument] = []
        seen: set[UUID] = set()

        # 1. file_hash
        if doc.file_hash:
            stmt = (
                select(Document)
                .where(
                    Document.file_hash == doc.file_hash,
                    Document.id != document_id,
                    Document.deleted_at.is_(None),
                )
                .limit(limit)
            )
            result = await self.session.execute(stmt)
            for cand in result.scalars().all():
                if cand.id in seen:
                    continue
                seen.add(cand.id)
                duplicates.append(
                    DuplicateDocument(
                        document_id=cand.id,
                        title=cand.title,
                        document_type=cand.document_type,
                        match_type="file_hash",
                        confidence=1.0,
                    )
                )

        # 2. title + client_id
        if doc.client_id is not None:
            stmt = (
                select(Document)
                .where(
                    Document.title == doc.title,
                    Document.client_id == doc.client_id,
                    Document.id != document_id,
                    Document.deleted_at.is_(None),
                )
                .limit(limit)
            )
            result = await self.session.execute(stmt)
            for cand in result.scalars().all():
                if cand.id in seen:
                    continue
                seen.add(cand.id)
                duplicates.append(
                    DuplicateDocument(
                        document_id=cand.id,
                        title=cand.title,
                        document_type=cand.document_type,
                        match_type="title_client",
                        confidence=0.85,
                    )
                )

        # 3. title + property_id
        if doc.property_id is not None:
            stmt = (
                select(Document)
                .where(
                    Document.title == doc.title,
                    Document.property_id == doc.property_id,
                    Document.id != document_id,
                    Document.deleted_at.is_(None),
                )
                .limit(limit)
            )
            result = await self.session.execute(stmt)
            for cand in result.scalars().all():
                if cand.id in seen:
                    continue
                seen.add(cand.id)
                duplicates.append(
                    DuplicateDocument(
                        document_id=cand.id,
                        title=cand.title,
                        document_type=cand.document_type,
                        match_type="title_property",
                        confidence=0.80,
                    )
                )

        # file_hash дубликаты первыми (самая высокая уверенность)
        order = {"file_hash": 0, "title_client": 1, "title_property": 2}
        duplicates.sort(key=lambda d: (order[d.match_type], d.document_id))
        return duplicates[:limit]

    # ── C1c. Related deals ──────────────────────────────────────

    async def related_deals(
        self,
        entity_type: str,
        entity_id: UUID,
        limit: int = 20,
    ) -> list[RelatedDeal]:
        """Найти сделки, связанные с сущностью (client/property/organization).

        - client: через deal_participants.client_id
        - property: через deals.property_id
        - organization: через deals.organization_id

        Возвращает immutable RelatedDeal со списком измерений shared_via
        (для client — роль участия, для остальных — тип связи).
        """
        if entity_type not in _SUPPORTED_DEAL_ENTITY_TYPES:
            logger.warning(
                "cross_doc_related_deals_unsupported_type",
                entity_type=entity_type,
            )
            return []

        if entity_type == DEAL_LINK_CLIENT:
            return await self._deals_by_client(entity_id, limit)
        if entity_type == DEAL_LINK_PROPERTY:
            return await self._deals_by_property(entity_id, limit)
        return await self._deals_by_organization(entity_id, limit)

    async def _deals_by_client(self, client_id: UUID, limit: int) -> list[RelatedDeal]:
        stmt = (
            select(DealParticipant)
            .where(
                DealParticipant.client_id == client_id,
                DealParticipant.deleted_at.is_(None),
            )
            .limit(limit)
        )
        result = await self.session.execute(stmt)
        deals: list[RelatedDeal] = []
        for part in result.scalars().all():
            deal = await self._get_deal(part.deal_id)
            if deal is None:
                continue
            deals.append(
                RelatedDeal(
                    deal_id=deal.id,
                    title=deal.title,
                    shared_via=(f"participant:{part.role}",),
                    strength=1.0,
                )
            )
        return deals

    async def _deals_by_property(self, property_id: UUID, limit: int) -> list[RelatedDeal]:
        stmt = (
            select(Deal)
            .where(
                Deal.property_id == property_id,
                Deal.deleted_at.is_(None),
            )
            .limit(limit)
        )
        result = await self.session.execute(stmt)
        return [
            RelatedDeal(
                deal_id=d.id,
                title=d.deal_number,
                shared_via=("property",),
                strength=1.0,
            )
            for d in result.scalars().all()
        ]

    async def _deals_by_organization(
        self, organization_id: UUID, limit: int
    ) -> list[RelatedDeal]:
        stmt = (
            select(Deal)
            .where(
                Deal.tenant_id == organization_id,
                Deal.deleted_at.is_(None),
            )
            .limit(limit)
        )
        result = await self.session.execute(stmt)
        return [
            RelatedDeal(
                deal_id=d.id,
                title=d.deal_number,
                shared_via=(DEAL_LINK_ORGANIZATION,),
                strength=1.0,
            )
            for d in result.scalars().all()
        ]

    # ── Хелперы ────────────────────────────────────────────────

    async def _get_document(self, document_id: UUID) -> Document | None:
        result = await self.session.execute(
            select(Document).where(
                Document.id == document_id,
                Document.deleted_at.is_(None),
            )
        )
        return result.scalar_one_or_none()

    async def _get_deal(self, deal_id: UUID) -> Deal | None:
        result = await self.session.execute(
            select(Deal).where(Deal.id == deal_id, Deal.deleted_at.is_(None))
        )
        return result.scalar_one_or_none()

    async def _deal_organization_id(self, deal_id: UUID) -> UUID | None:
        deal = await self._get_deal(deal_id)
        return deal.tenant_id if deal is not None else None

    @staticmethod
    def _strength(dimensions: int) -> float:
        """Нормированная сила связи: 1 измерение = 1.0, 2 = 1.5, 3 = 1.75..."""
        if dimensions <= 1:
            return 1.0
        return 1.0 + 0.5 * (1 - 1.0 / dimensions)
